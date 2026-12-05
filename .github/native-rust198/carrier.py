"""Budget-aligned single-job carrier for the original Rust 1.98.0 aarch64-apple-darwin dist.

Only the reviewed manual workflow calls the root modes, after an operator dispatch on
main. Nothing runs at import. Upstream source executes with the unprivileged build
account's own privileges; that account separation is not a sandbox.

Budget (plan section 2a): the whole job, including preparation, upload and cleanup,
ends within jobSeconds of the job's start. The original command window closes at
  jobStart - setupAllowance + jobSeconds - finalizationReserve - stopMargin
where jobStart is the first step's clock, setupAllowance bounds the runner's own setup
before that step, finalizationReserve is the sum of the post-build step limits in the
workflow, and stopMargin bounds stopping the build and writing its receipt. A command
still running when the window closes is stopped; that stop is the measured exhaustion.
"""
from pathlib import Path
import argparse,collections,gzip,hashlib,json,os,platform,plistlib,pwd,re,selectors,shutil,signal,stat,subprocess,sys,time
HERE=Path(__file__).resolve().parent;sys.path.insert(0,str(HERE))
from admission import TOOLS,case_probe,read_once
from profile_constants import EXPECTED_CONFIGURE,EXPECTED_DIST,EXPECTED_INPUTS

WORKFLOW='.github/workflows/native-rust198-producer.yml'
REPOSITORY='stsepelin/checktrail'
RUST_KEY_FILE='rust-release-key.asc'
RUST_KEY_BYTES=5326
RUST_KEY_SHA256='e54b09a439647e006b4831eec9785cbaaf3e07ab371c3a6ee6a68e1bdb9fbc6b'
RUST_KEY_FINGERPRINT='108F66205EAEB0AAA8DD5E1C85AB96E6FA1BE5FE'
# The dated copy of the signed stage0 channel manifest; its own bytes are also pinned.
CHANNEL={'url':'https://static.rust-lang.org/dist/2026-07-16/channel-rust-1.97.1.toml','bytes':845916,'sha256':'03569b1886ceb5c05276b50c8431ab111de944cd6140fe1fa7d821dd8e0f29cf'}
STAGE0_PACKAGES={'stage0-rustc1971':'rustc','stage0-cargo1971':'cargo','stage0-std1971':'rust-std'}
TARGET='aarch64-apple-darwin'
XCODE={'app':'/Applications/Xcode_26.2.app','version':'26.2','build':'17C52'}
MACHO_X86_64=b'\xcf\xfa\xed\xfe\x07\x00\x00\x01'
SIGNATURE_BYTES=4096
GIB=1024**3
LOG_BYTES=GIB
TAIL_BYTES=4*1024**2
STEP_LINES=40000
TIMELINE_ROWS=600
METRICS_BYTES=64*1024**2
HEARTBEAT_SECONDS=300
DISK_RESERVE_BYTES=3*GIB
# The account that owns the run namespace: the controller runs as root.
NAMESPACE_UID=0
SAMPLE_SECONDS=60
MINIMUM_WINDOW_SECONDS=3600
FINALIZATION_STEPS=('Finalize the bounded receipts','Upload the receipts','Upload the original dist outputs','Remove only this run\'s volume, processes and controller')
STEP_PREFIXES=('Building ','Dist ','Assembling ','Documenting ','Uplifting ','Copying ','Installing ','Compiling stage','Testing ','Generating ','Tarball ','  finished in ','Build completed','Configure ','configure: ','Updating only ','Downloading ','Extracting ')

class BudgetWindowExhausted(Exception):
 """The original command was still running when the budget window closed."""
class DiskReserveReached(Exception):
 """Free space fell below the receipt reserve; an infrastructure stop, not exhaustion."""
class PhaseTimeout(Exception):
 """A configure or prepare attempt reached the original per-command limit."""
class WindowClosedBeforeStart(Exception):
 """An original command was due to start after the budget window had closed; it was never launched."""

def need(value,message):
 if not value:raise ValueError(message)

def sha256(body):return hashlib.sha256(body).hexdigest()

def write_json(path,value,mode=0o644):
 body=(json.dumps(value,sort_keys=True,indent=2)+'\n').encode();part=path.with_name(path.name+'.next')
 fd=os.open(part,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
 with os.fdopen(fd,'wb') as stream:stream.write(body);stream.flush();os.fsync(stream.fileno())
 os.chmod(part,mode);os.replace(part,path);return sha256(body)

def read_json(path,limit=16*1024**2):return json.loads(read_once(Path(path),limit,'Bounded carrier JSON '+Path(path).name)[0])

# ---- budget -------------------------------------------------------------------

def validate_budget(p):
 b=p['budget'];need(set(b)=={'jobSeconds','setupAllowanceSeconds','finalizationReserveSeconds','stopMarginSeconds','finalizationStepMinutes','preparationLimitSeconds'},'Exact carrier budget fields')
 need(all(type(b[k]) is int and b[k]>0 for k in ['jobSeconds','setupAllowanceSeconds','finalizationReserveSeconds','stopMarginSeconds','preparationLimitSeconds']),'Positive integer budget fields')
 need(b['jobSeconds']==5*3600,'Section 2a five-hour single-job budget')
 steps=b['finalizationStepMinutes'];need(type(steps) is dict and list(steps)==list(FINALIZATION_STEPS) and all(type(v) is int and v>0 for v in steps.values()),'Exact ordered finalization step limits')
 # The reserve is justified only by the workflow's own post-build step limits.
 need(b['finalizationReserveSeconds']==60*sum(steps.values()),'Reserve equals the post-build step limits')
 window=b['jobSeconds']-b['setupAllowanceSeconds']-b['finalizationReserveSeconds']-b['stopMarginSeconds']
 need(p['bounds']['nativeSeconds']==window and p['bounds']['wholeSeconds']==window+b['stopMarginSeconds'],'Profile bounds equal the budget-aligned window')
 need(b['preparationLimitSeconds']+MINIMUM_WINDOW_SECONDS<=window,'Preparation limit leaves a usable window')
 return b

def window(budget,job_start,now):
 """The original command window for this job, from its first-step clock."""
 need(type(job_start) in (int,float) and job_start<=now+5,'Job clock not after now')
 end=job_start-budget['setupAllowanceSeconds']+budget['jobSeconds']-budget['finalizationReserveSeconds']-budget['stopMarginSeconds']
 preparation=now-job_start;need(preparation<=budget['preparationLimitSeconds'],'Preparation overran its declared limit: controller defect, not exhaustion')
 seconds=end-now;need(seconds>=MINIMUM_WINDOW_SECONDS,'Original command window too short: controller defect, not exhaustion')
 return {'jobStartEpoch':job_start,'windowStartEpoch':now,'windowEndEpoch':end,'windowSeconds':seconds,'preparationSecondsSinceFirstStep':preparation,'setupAllowanceSeconds':budget['setupAllowanceSeconds'],'finalizationReserveSeconds':budget['finalizationReserveSeconds'],'stopMarginSeconds':budget['stopMarginSeconds'],'latestJobEndEpoch':job_start-budget['setupAllowanceSeconds']+budget['jobSeconds']}

def validate_profile(p):
 need(p['selection']=='rust-1.98.0-original-aarch64-apple-darwin' and p['sourceVersion']=='1.98.0' and p['sourceCommit']=='88d9e12ae178fab0fb5cc050a94da85685d449ea','Exact original 1.98.0 selection')
 need(p['configure']==EXPECTED_CONFIGURE and p['dist']==EXPECTED_DIST and p['prepare']==['make','prepare'] and p['prepareAttempts']==5 and p['prepareBackoffSeconds']==[1,2,3,4],'Original configure/prepare/dist commands')
 need({r['id']:(r['bytes'],r['sha256'],r['prefix']) for r in p['inputs']}==EXPECTED_INPUTS and len(p['inputs'])==4,'Exact source and stage0 inputs')
 need(p['originalFeaturesTargetsOrDefaultComponentsReduced'] is False and p['host']==p['target']==TARGET,'No reduced original features')
 s=p['originalSccache'];need(s['version']=='0.10.0' and s['bytes']==15340648 and re.fullmatch('[0-9a-f]{64}',s.get('sha256') or '') and s['url'].startswith('https://ci-mirrors.rust-lang.org/rustc/'),'Pinned original sccache')
 validate_budget(p);return p

# ---- publisher verification ---------------------------------------------------

def parse_gpg_status(text,fingerprint=RUST_KEY_FINGERPRINT):
 """Accept exactly one good signature whose primary key is the pinned fingerprint."""
 rows=[line.split(' ') for line in text.splitlines() if line.startswith('[GNUPG:] ')]
 bad=[r[1] for r in rows if len(r)>1 and r[1] in ('BADSIG','ERRSIG','EXPSIG','EXPKEYSIG','REVKEYSIG','NO_PUBKEY','FAILURE')]
 need(not bad,'Publisher signature refused: '+','.join(sorted(set(bad))))
 valid=[r for r in rows if len(r)>1 and r[1]=='VALIDSIG'];good=[r for r in rows if len(r)>1 and r[1]=='GOODSIG']
 need(len(valid)==1 and len(good)==1,'Exactly one good publisher signature')
 v=valid[0];need(len(v)>=12 and v[-1]==fingerprint,'Signature primary key is the pinned Rust release key')
 return {'signingKeyFingerprint':v[2],'primaryKeyFingerprint':v[-1],'signatureCreated':v[3],'signatureTimestamp':v[4]}

def manifest_hashes(text,packages,target=TARGET):
 """xz_url/xz_hash of each package's target table in a Rust channel manifest."""
 result={};section=None
 for line in text.splitlines():
  if line.startswith('['):section=line.strip();continue
  for name in packages:
   if section=='[pkg.'+name+'.target.'+target+']':
    m=re.fullmatch(r'(xz_url|xz_hash|available) = (.+)',line.strip())
    if m:
     row=result.setdefault(name,{});need(m.group(1) not in row,'Duplicate manifest key');row[m.group(1)]=json.loads(m.group(2))
 need(set(result)==set(packages),'Every stage0 package has a target table')
 for name,row in result.items():need(set(row)=={'xz_url','xz_hash','available'} and row['available'] is True,'Complete available stage0 manifest row: '+name)
 return result

def check_stage0_manifest(text,inputs):
 table=manifest_hashes(text,sorted(STAGE0_PACKAGES.values()));rows=[]
 for pin in inputs:
  if pin['id'] not in STAGE0_PACKAGES:continue
  row=table[STAGE0_PACKAGES[pin['id']]];need(row['xz_url']==pin['url'] and row['xz_hash']==pin['sha256'],'Signed channel manifest names the pinned stage0 archive: '+pin['id'])
  rows.append({'id':pin['id'],'xzURL':row['xz_url'],'xzHash':row['xz_hash']})
 need(len(rows)==len(STAGE0_PACKAGES),'Every stage0 archive cross-checked');return rows

def check_source_stage0(text,inputs):
 """The source's own src/stage0 names the same stage0 compiler and hashes."""
 lines=dict(l.split('=',1) for l in text.splitlines() if '=' in l and not l.startswith('#'))
 need(lines.get('compiler_version')=='1.97.1' and lines.get('compiler_date')=='2026-07-16' and lines.get('dist_server')=='https://static.rust-lang.org','Source stage0 compiler selection')
 for pin in inputs:
  if pin['id'] in STAGE0_PACKAGES:
   key=pin['url'].split('https://static.rust-lang.org/',1)[1];need(lines.get(key)==pin['sha256'],'Source stage0 hash for '+pin['id'])
 return True

def macho_x86_64(head):
 need(head[:8]==MACHO_X86_64,'Original sccache is a thin x86_64 Mach-O executable');return 'x86_64'

# ---- host -------------------------------------------------------------------

def quick(argv,env=None,timeout=60,user=None):
 # Root runs from the runner's workspace, which another account cannot enter; queries start at /.
 r=subprocess.run(argv,cwd='/',stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,env=env or {'PATH':'/usr/bin:/bin:/usr/sbin:/sbin'},user=user,group=user,extra_groups=[] if user else None,check=False)
 need(len(r.stdout)+len(r.stderr)<=4*1024**2,'Bounded host query output')
 return r

def context():
 c={k:os.environ.get(k,'') for k in ['GITHUB_RUN_ID','GITHUB_RUN_ATTEMPT','GITHUB_SHA','GITHUB_REF','GITHUB_EVENT_NAME','GITHUB_REPOSITORY','GITHUB_WORKFLOW_REF']}
 need(re.fullmatch('[1-9][0-9]{0,19}',c['GITHUB_RUN_ID']) and re.fullmatch('[1-9][0-9]{0,4}',c['GITHUB_RUN_ATTEMPT']) and re.fullmatch('[0-9a-f]{40}',c['GITHUB_SHA']),'Actual run context')
 need(c['GITHUB_EVENT_NAME']=='workflow_dispatch' and c['GITHUB_REF']=='refs/heads/main' and c['GITHUB_REPOSITORY']==REPOSITORY and c['GITHUB_WORKFLOW_REF'].startswith(REPOSITORY+'/'+WORKFLOW+'@refs/heads/main'),'Operator dispatch of the reviewed workflow on main')
 # One measured attempt per dispatch: a repaired retry is a new reviewed dispatch, not a rerun.
 need(c['GITHUB_RUN_ATTEMPT']=='1','First attempt of a fresh dispatch')
 need(os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('RUNNER_ARCH')=='ARM64','Standard GitHub-hosted arm64 runner')
 return c

def root_for(c):return Path('/private/tmp')/('checktrail-rust198-'+c['GITHUB_RUN_ID']+'-'+c['GITHUB_RUN_ATTEMPT'])

def host_facts(root):
 info=plistlib.loads(read_once(Path(XCODE['app'])/'Contents/Info.plist',1024**2,'Xcode Info.plist')[0]);version=plistlib.loads(read_once(Path(XCODE['app'])/'Contents/version.plist',1024**2,'Xcode version.plist')[0])
 need(info.get('CFBundleShortVersionString')==XCODE['version'] and version.get('ProductBuildVersion')==XCODE['build'],'Selected Xcode 26.2 (17C52)')
 sdk=(Path(XCODE['app'])/'Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk').resolve(strict=True)
 macos=quick(['/usr/bin/sw_vers','-productVersion']).stdout.decode().strip();need(platform.system()=='Darwin' and platform.machine()=='arm64' and macos.split('.')[0]=='15','Standard macOS 15 arm64 host')
 cpus=int(quick(['/usr/sbin/sysctl','-n','hw.logicalcpu']).stdout);ram=int(quick(['/usr/sbin/sysctl','-n','hw.memsize']).stdout)
 return {'macOS':macos,'imageVersion':os.environ.get('ImageVersion',''),'CPUs':cpus,'RAMBytes':ram,'freeBytesAtPreparation':shutil.disk_usage(root).free,'xcodeVersion':XCODE['version'],'xcodeBuild':XCODE['build'],'developerDir':XCODE['app']+'/Contents/Developer','sdkPath':str(sdk)}

def tool(name):
 for folder in [XCODE['app']+'/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin','/opt/homebrew/bin','/usr/local/bin','/usr/bin','/bin']:
  p=Path(folder)/name
  if p.is_file() and os.access(p,os.X_OK):return str(p.resolve())
 raise ValueError('Required host tool absent: '+name)

def digest_file(path):
 h=hashlib.sha256();n=0
 with open(path,'rb') as f:
  for b in iter(lambda:f.read(1024**2),b''):n+=len(b);h.update(b)
 return n,h.hexdigest()

# ---- preparation --------------------------------------------------------------

def download(url,out,limit):
 need(url.startswith('https://') and not os.path.lexists(out),'Fresh HTTPS download')
 started=time.monotonic();r=quick(['/usr/bin/curl','--fail','--silent','--show-error','--location','--proto','=https','--proto-redir','=https','--tlsv1.2','--max-filesize',str(limit),'--retry','3','--connect-timeout','30','--output',str(out),url],timeout=900)
 need(r.returncode==0,'Download failed: '+url+': '+r.stderr.decode(errors='replace')[:300]);return time.monotonic()-started

def gpg_verify(gpg,home,file,signature):
 r=quick([gpg,'--homedir',str(home),'--batch','--no-autostart','--no-tty','--status-fd','1','--verify',str(signature),str(file)],timeout=300)
 value=parse_gpg_status(r.stdout.decode(errors='replace'));need(r.returncode==0,'GnuPG verification exited '+str(r.returncode));return value

def import_key(gpg,home,key):
 home.mkdir(mode=0o700);body=read_once(key,RUST_KEY_BYTES,'Pinned Rust release key')[0];need(len(body)==RUST_KEY_BYTES and sha256(body)==RUST_KEY_SHA256,'Pinned Rust release key bytes')
 need(quick([gpg,'--homedir',str(home),'--batch','--no-autostart','--import',str(key)],timeout=60).returncode==0,'Rust release key import')
 listing=quick([gpg,'--homedir',str(home),'--batch','--no-autostart','--with-colons','--fingerprint'],timeout=60).stdout.decode()
 primaries=[l.split(':')[9] for i,l in enumerate(listing.splitlines()) if l.startswith('fpr:') and i>0 and listing.splitlines()[i-1].startswith('pub:')]
 need(primaries==[RUST_KEY_FINGERPRINT],'Keyring holds only the pinned Rust release key')
 return {'file':RUST_KEY_FILE,'bytes':len(body),'sha256':RUST_KEY_SHA256,'primaryFingerprint':RUST_KEY_FINGERPRINT}

def acquire(p,downloads,gpg,home):
 rows=[];timer={}
 key=import_key(gpg,home,HERE/RUST_KEY_FILE)
 for pin in p['inputs']:
  name=pin['url'].rsplit('/',1)[1];file=downloads/name;sig=downloads/(name+'.asc')
  timer[name]=download(pin['url'],file,pin['bytes']);download(pin['url']+'.asc',sig,SIGNATURE_BYTES)
  need(digest_file(file)==(pin['bytes'],pin['sha256']),'Pinned input bytes: '+pin['id'])
  rows.append({'id':pin['id'],'url':pin['url'],'bytes':pin['bytes'],'sha256':pin['sha256'],'signature':{'bytes':sig.stat().st_size,'sha256':digest_file(sig)[1],**gpg_verify(gpg,home,file,sig)}})
 manifest=downloads/'channel-rust-1.97.1.toml';download(CHANNEL['url'],manifest,CHANNEL['bytes']);download(CHANNEL['url']+'.asc',downloads/'channel-rust-1.97.1.toml.asc',SIGNATURE_BYTES)
 need(digest_file(manifest)==(CHANNEL['bytes'],CHANNEL['sha256']),'Pinned stage0 channel manifest bytes')
 signed=gpg_verify(gpg,home,manifest,downloads/'channel-rust-1.97.1.toml.asc');cross=check_stage0_manifest(manifest.read_text(),p['inputs'])
 s=p['originalSccache'];cache=downloads/'sccache';download(s['url'],cache,s['bytes']);need(digest_file(cache)==(s['bytes'],s['sha256']),'Pinned original sccache bytes')
 with open(cache,'rb') as f:arch=macho_x86_64(f.read(8))
 return {'releaseKey':key,'inputs':rows,'stage0ChannelManifest':{**CHANNEL,'signature':signed,'crossChecked':cross},'sccache':{'url':s['url'],'bytes':s['bytes'],'sha256':s['sha256'],'MachOArchitecture':arch,'publisherSignatureAvailable':False},'downloadSeconds':timer}

def install_sccache(root,downloads):
 tools=root/'tools';tools.mkdir(mode=0o755);out=tools/'sccache';shutil.copyfile(downloads/'sccache',out);os.chmod(out,0o555);os.chmod(tools,0o555);return out

def build_account():
 a=pwd.getpwnam('nobody');need(a.pw_uid not in (0,os.getuid()) and a.pw_uid&0xffffffff==0xfffffffe,'Distinct unprivileged nobody build account');return a

ROSETTA_RUNTIME=Path('/Library/Apple/usr/libexec/oah/libRosettaRuntime')
OUTPUT_EXCERPT_BYTES=2048
def command_record(r):
 return {'argv':[str(a) for a in r.args],'exitCode':r.returncode,'stdout':r.stdout[:OUTPUT_EXCERPT_BYTES].decode('utf-8','replace'),'stderr':r.stderr[:OUTPUT_EXCERPT_BYTES].decode('utf-8','replace')}

def observe(argv,expected_stdout=None,**options):
 """One probe's outcome as data, whether it exited, timed out, could not start or overflowed,
 so a later probe's failure never discards an earlier probe's evidence."""
 try:r=quick(argv,**options)
 except subprocess.TimeoutExpired as e:
  return {'argv':[str(a) for a in argv],'exitCode':None,'timedOut':True,'stdout':(e.stdout or b'')[:OUTPUT_EXCERPT_BYTES].decode('utf-8','replace'),'stderr':(e.stderr or b'')[:OUTPUT_EXCERPT_BYTES].decode('utf-8','replace'),'stdoutMatchesExpected':False}
 except (OSError,ValueError) as e:
  return {'argv':[str(a) for a in argv],'exitCode':None,'launchError':{'type':type(e).__name__,'errno':getattr(e,'errno',None),'reason':str(e)[:300]},'stdoutMatchesExpected':False}
 row=command_record(r)
 # The match is decided on the whole output; the receipt keeps only a bounded excerpt.
 row['stdoutMatchesExpected']=expected_stdout is not None and r.stdout.strip()==expected_stdout
 return row

def rosetta(sccache):
 """Observe the host's x86_64 translation separately from the build account running sccache,
 so a refusal names which of the two is missing. Nothing here installs or changes Rosetta."""
 host=observe(['/usr/bin/arch','-x86_64','/usr/bin/true'],timeout=120)
 build=observe(['/usr/bin/arch','-x86_64',str(sccache),'--version'],b'sccache 0.10.0',timeout=120,user='nobody')
 return {'runtimePresent':ROSETTA_RUNTIME.is_file(),'hostTranslation':host,'buildAccountSccache':build}

def require_rosetta(observed):
 need(observed['runtimePresent'] is True and observed['hostTranslation']['exitCode']==0,'Rosetta is not available on this host')
 need(observed['buildAccountSccache']['exitCode']==0,'Original x86_64 sccache does not start as the build account')
 need(observed['buildAccountSccache']['stdoutMatchesExpected'] is True,'Original sccache reports a different version')
 return {'stockRosettaRuntimeObserved':True,'version':'sccache 0.10.0'}

def container_of(path):
 info=plistlib.loads(quick(['/usr/sbin/diskutil','info','-plist',str(path)]).stdout);need(info.get('FilesystemType')=='apfs','Host APFS volume');return info['APFSContainerReference'],info.get('FilesystemName')

def create_volume(root,c):
 """A case-sensitive APFS volume, so all original source members can coexist."""
 mount=root/'case-work';mount.mkdir(mode=0o755);name='rust198-'+c['GITHUB_RUN_ID']+'-'+c['GITHUB_RUN_ATTEMPT']
 container,_=container_of('/System/Volumes/Data');state={'kind':'apfs-volume','container':container,'name':name,'mount':str(mount)}
 write_json(root/'VOLUME.json',{**state,'stage':'requested'})
 r=quick(['/usr/sbin/diskutil','apfs','addVolume',container,'APFSX',name,'-mountpoint',str(mount)],timeout=300)
 if r.returncode!=0:
  # A refusal is not proof that nothing was created: a named volume left behind stays this run's APFS volume.
  need(not apfs_volumes(name),'APFS volume creation failed after creating a volume: cleanup removes it by name')
  # A host that refuses another volume in its container gets an owned sparse image.
  image=root/'case-work.sparseimage';state={'kind':'sparse-image','image':str(image),'name':name,'mount':str(mount),'addVolumeRefusal':r.stderr.decode(errors='replace')[:500]};write_json(root/'VOLUME.json',{**state,'stage':'requested'})
  need(quick(['/usr/bin/hdiutil','create','-type','SPARSE','-size','120g','-fs','Case-sensitive APFS','-volname',name,str(image)],timeout=300).returncode==0,'Owned sparse image creation')
  need(quick(['/usr/bin/hdiutil','attach','-nobrowse','-owners','on','-mountpoint',str(mount),str(image)],timeout=300).returncode==0,'Owned sparse image attach')
 info=plistlib.loads(quick(['/usr/sbin/diskutil','info','-plist',str(mount)]).stdout);need(info.get('MountPoint')==str(mount) and info.get('VolumeName')==name,'Exact owned volume mounted')
 state.update(device=info['DeviceIdentifier'],filesystem=info.get('FilesystemName'),stage='mounted');write_json(root/'VOLUME.json',state)
 # The build account's separation rests on ownership, which a non-boot volume may ignore.
 need(quick(['/usr/sbin/diskutil','enableOwnership',str(mount)]).returncode==0,'Volume ownership enabled')
 need(plistlib.loads(quick(['/usr/sbin/diskutil','info','-plist',str(mount)]).stdout).get('GlobalPermissionsEnabled') is True,'Volume enforces ownership')
 probe=case_probe(mount);need(probe['caseSensitive'] is True,'Case-sensitive workspace');state['caseProbe']=probe;write_json(root/'VOLUME.json',state);return state

def chown_tree(top,uid,gid):
 n=0
 for folder,dirs,files in os.walk(top,followlinks=False):
  os.lchown(folder,uid,gid);n+=1
  for name in dirs+files:os.lchown(os.path.join(folder,name),uid,gid);n+=1
 return n

def prepare(args):
 c=context();p=validate_profile(read_json(HERE/'profile.json'));job_start=read_job_clock(args.job_clock)
 root=root_for(c);need(os.getuid()==0 and not os.path.lexists(root),'Fresh root-owned run namespace');root.mkdir(mode=0o755);receipts=root/'receipts';receipts.mkdir(mode=0o755);downloads=root/'downloads';downloads.mkdir(mode=0o755)
 stages={};t=time.time()
 def mark(name):
  nonlocal t;now=time.time();stages[name]=round(now-t,3);t=now
 record={'context':c,'jobStartEpoch':job_start,'preparationStartEpoch':t,'stages':stages,'complete':False}
 try:
  record['host']=host_facts(root);mark('host')
  gpg=tool('gpg');record['gpg']={'path':gpg,'version':quick([gpg,'--version']).stdout.decode().splitlines()[0]}
  record['verification']=acquire(p,downloads,gpg,root/'gnupg');mark('acquire-and-verify')
  sccache=install_sccache(root,downloads);account=build_account();record['buildAccount']={'name':'nobody','uid':account.pw_uid,'gid':account.pw_gid}
  record['rosettaObservation']=rosetta(sccache);record['rosetta']=require_rosetta(record['rosettaObservation']);record['toolIdentities']=tool_identities(build_path(sccache));mark('sccache-rosetta-tools')
  volume=create_volume(root,c);record['volume']=volume;mark('volume')
  import materializer as M
  archives={pin['id']:downloads/pin['url'].rsplit('/',1)[1] for pin in p['inputs']}
  mount=Path(volume['mount']);record['materialization']=M.materialize(p['inputs'][0],p['inputs'][1:],archives,mount/'payload',p['bounds']);mark('materialize')
  source=Path(record['materialization']['source']);check_source_stage0((source/'src/stage0').read_text(),p['inputs'])
  # The materializer leaves its root-owned parents private; the build account must traverse them.
  for folder in (mount,source.parent):os.chmod(folder,0o755)
  state=mount/'state';state.mkdir(mode=0o755)
  for name in ['home','tmp','cargo','sccache']:(state/name).mkdir(mode=0o700)
  record['buildAccountOwnedEntries']=chown_tree(source,account.pw_uid,account.pw_gid)+chown_tree(state,account.pw_uid,account.pw_gid);mark('build-account-ownership')
  record.update(complete=True,preparationEndEpoch=time.time())
 except BaseException as error:
  record['failure']={'type':type(error).__name__,'reason':str(error)[:1024]};raise
 finally:
  record['preparationSeconds']=time.time()-record['preparationStartEpoch'];write_json(receipts/'PREPARE.json',record)
  print(json.dumps({k:record.get(k) for k in ['complete','stages','preparationSeconds','failure']},sort_keys=True),flush=True)
 return 0

def read_job_clock(path):
 body=read_once(Path(path),64,'Job first-step clock')[0];value=float(body.decode().strip());need(time.time()-36000<value<=time.time()+5,'Plausible job first-step clock');return value

# ---- original commands ----------------------------------------------------------

def build_path(sccache):
 return ':'.join([XCODE['app']+'/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin',str(Path(sccache).parent),'/opt/homebrew/bin','/usr/local/bin','/usr/bin','/bin','/usr/sbin','/sbin'])

def tool_identities(path):
 """The selected host tools the build's search path resolves, bound by their bytes."""
 rows={}
 for name in TOOLS:
  found=shutil.which(name,path=path)
  if not found:rows[name]=None;continue
  real=Path(found).resolve(strict=True);n,h=digest_file(real);rows[name]={'path':found,'resolved':str(real),'bytes':n,'sha256':h}
 return rows

def build_environment(mount,host,sccache):
 state=Path(mount)/'state'
 return {'PATH':build_path(sccache),'HOME':str(state/'home'),'TMPDIR':str(state/'tmp')+'/','CARGO_HOME':str(state/'cargo'),'SCCACHE_DIR':str(state/'sccache'),'SCCACHE_IDLE_TIMEOUT':'0','CARGO_NET_OFFLINE':'true','CARGO_REGISTRIES_CRATES_IO_PROTOCOL':'sparse','RUST_BACKTRACE':'1','GIT_CONFIG_NOSYSTEM':'1','GIT_TERMINAL_PROMPT':'0','DEVELOPER_DIR':host['developerDir'],'SDKROOT':host['sdkPath'],'MACOSX_DEPLOYMENT_TARGET':'11.0','MACOSX_STD_DEPLOYMENT_TARGET':'11.0','DIST_REQUIRE_ALL_TOOLS':'1','CODEGEN_BACKENDS':'llvm,cranelift','LANG':'en_US.UTF-8','LC_ALL':'en_US.UTF-8','CI':'true'}

def phase_name(argv,profile,counter):
 if argv==profile['configure']:return 'configure'
 if argv==profile['prepare']:counter['prepare']+=1;return 'prepare-attempt-'+str(counter['prepare'])
 if argv==profile['dist']:return 'original-dist'
 if len(argv)==2 and argv[1]=='--stop-server':return 'sccache-stop'
 raise ValueError('Unknown original command')

class Logs:
 """Bounded per-phase logs, a rolling tail and the bootstrap step lines."""
 def __init__(self,folder):self.folder=folder;self.spent=0;self.chunks=collections.deque();self.held=0;self.steps=[];self.stepsOmitted=0;self.last=b''
 @property
 def tail(self):return b''.join(self.chunks)[-TAIL_BYTES:]
 def feed(self,stream,body):
  room=LOG_BYTES-self.spent
  if room>0:stream.write(body[:room])
  self.spent+=len(body);self.chunks.append(body);self.held+=len(body)
  # Whole chunks leave only while the rest still covers the tail, so no read copies the tail.
  while self.held-len(self.chunks[0])>=TAIL_BYTES:self.held-=len(self.chunks.popleft())
  for line in (self.last+body).split(b'\n')[:-1]:
   text=line.decode('utf-8','replace').rstrip('\r')
   if text.startswith(STEP_PREFIXES):
    if len(self.steps)<STEP_LINES:self.steps.append({'t':round(time.time(),3),'line':text[:400]})
    else:self.stepsOmitted+=1
  self.last=(self.last+body).rsplit(b'\n',1)[-1][-65536:]
 def last_line(self):
  recent=b''.join(list(self.chunks)[-64:])[-65536:];lines=[l for l in recent.decode('utf-8','replace').splitlines() if l.strip()];return lines[-1][:200] if lines else ''

LSTART=re.compile('[A-Z][a-z]{2} [A-Z][a-z]{2} [0-9]{1,2} [0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4}')
def process_rows(uid):
 """Live processes of uid with their session, and every listed pid's start time, which a reused pid does not share."""
 r=quick(['/bin/ps','-axo','pid=,pgid=,uid=,rss=,stat=,lstart=,command='],timeout=30);text=r.stdout.decode(errors='replace')
 # An empty or failed listing is not evidence that no build process remains.
 need(r.returncode==0 and text.strip(),'Process inventory unavailable');rows=[];starts={}
 for line in text.splitlines():
  parts=line.split(None,10);need(len(parts)>=10 and all(re.fullmatch('-?[0-9]+',v) for v in parts[:4]),'Malformed process inventory row')
  start=' '.join(parts[5:10]);need(LSTART.fullmatch(start) is not None,'Malformed process start time');starts[int(parts[0])]=start
  # A zombie runs nothing and writes nothing; it only waits for its parent to reap it.
  if (int(parts[2])&0xffffffff)==(uid&0xffffffff) and not parts[4].startswith('Z'):
   try:sid=os.getsid(int(parts[0]))
   except ProcessLookupError:continue
   rows.append({'pid':int(parts[0]),'pgid':int(parts[1]),'sid':sid,'start':start,'rssKiB':int(parts[3])})
 return rows,starts

def process_start(pid):
 """The start time of one process, or None when it cannot be read."""
 try:r=quick(['/bin/ps','-o','lstart=','-p',str(pid)],timeout=30)
 except (OSError,ValueError,subprocess.SubprocessError):return None
 start=' '.join(r.stdout.decode(errors='replace').split())
 return start if r.returncode==0 and LSTART.fullmatch(start) else None

def attribute(rows,starts,ownership):
 """Mark each row owned when it is a member of a session the run still holds.
 Each original command leads a new session. Build tools may move children into their own
 process groups, but not out of the session. A session id is free for reuse only once the
 session is empty, so the session is still the run's while its leader lives with its
 recorded start time, or while a member confirmed at the previous listing (same pid and
 start time) is still alive. Its current members are then confirmed for the next listing.
 Otherwise the members are ambiguous, such as those of a reused session whose leader has
 exited, and stay unattributed."""
 for sid,leader in ownership['sessions'].items():
  current={(r['pid'],r['start']) for r in rows if r['sid']==sid}
  alive=starts.get(sid)
  confirmed=ownership['members'].get(sid,frozenset())
  held=(leader is not None and alive==leader) or (alive is None and bool(confirmed&current))
  ownership['members'][sid]=frozenset(current) if held else frozenset()
 for row in rows:row['owned']=(row['pid'],row['start']) in ownership['members'].get(row['sid'],frozenset())

def build_rows(uid,ownership=None):
 """The build account's processes; with an ownership record, only those absent from its
 baseline (by pid and start time), each marked owned or not."""
 rows,starts=process_rows(uid)
 if ownership is None:return rows
 rows=[r for r in rows if (r['pid'],r['start']) not in ownership['baseline']]
 attribute(rows,starts,ownership)
 return rows

def stop_build_account(uid,ownership,seconds=60,settle=False):
 """Stop every process the run owns; a survivor is recorded, not hidden.
 A new build-account process outside the run's sessions, such as a daemon that left its
 session, or a service of the shared account, is never signalled. It is reported as
 unattributed, and it keeps the account from being quiescent: it could still write the
 build tree. With settle, the stop waits within its limit for such processes to end.
 It never signals the controller's own account, whose other processes it cannot tell apart."""
 need(uid&0xffffffff!=os.getuid()&0xffffffff,'Refusing to stop the controller account');started=time.monotonic();signals=[]
 def pending():return [r for r in build_rows(uid,ownership) if settle or r['owned']]
 for sig,wait in ((signal.SIGTERM,15),(signal.SIGKILL,seconds-15)):
  rows=pending()
  if not rows:break
  for row in rows:
   if not row['owned']:continue
   try:os.kill(row['pid'],sig);signals.append({'pid':row['pid'],'signal':int(sig)})
   except ProcessLookupError:pass
  until=time.monotonic()+wait
  while time.monotonic()<until and pending():time.sleep(0.5)
 rows=build_rows(uid,ownership);survivors=[r for r in rows if r['owned']];unattributed=[r for r in rows if not r['owned']]
 return {'signalsSent':len(signals),'survivors':survivors,'unattributed':unattributed,'ownedQuiescent':not survivors,'quiescent':not survivors and not unattributed,'seconds':time.monotonic()-started}

def guarded_stop(stopper,uid,ownership,**options):
 try:return stopper(uid,ownership,**options)
 except Exception as error:return {'quiescent':False,'ownedQuiescent':False,'error':{'type':type(error).__name__,'reason':str(error)[:512]}}

def ownership_record(uid,ownership):
 return {'uid':uid,'baseline':sorted([pid,start] for pid,start in ownership['baseline']),'sessions':sorted(([sid,start] for sid,start in ownership['sessions'].items()),key=lambda row:row[0]),
         'members':sorted([sid,pid,start] for sid,rows in ownership['members'].items() for pid,start in rows)}

def new_ownership(baseline):return {'baseline':frozenset(baseline),'sessions':{},'members':{}}

def read_ownership(value):
 ownership=new_ownership((pid,start) for pid,start in value['baseline']);ownership['sessions']={sid:start for sid,start in value['sessions']}
 for sid,pid,start in value['members']:ownership['members'][sid]=ownership['members'].get(sid,frozenset())|{(pid,start)}
 return ownership

def sample(volume,uid,ownership):
 swap=quick(['/usr/sbin/sysctl','-n','vm.swapusage'],timeout=10).stdout.decode().strip();load=quick(['/usr/sbin/sysctl','-n','vm.loadavg'],timeout=10).stdout.decode().strip()
 rows=build_rows(uid,ownership);owned=[r for r in rows if r['owned']]
 return {'t':round(time.time(),1),'volumeFreeBytes':shutil.disk_usage(volume).free,'buildRssBytes':sum(r['rssKiB'] for r in owned)*1024,'buildProcesses':len(owned),'unattributedProcesses':len(rows)-len(owned),'swap':swap[:120],'load':load[:60]}

def phase_limit(name,started,seconds,window_end):
 """The deadline that supervises a phase, and whether reaching it is the window closing.
 Dist always runs to the window end itself; the cache shutdown keeps its own short limit."""
 if name=='original-dist':return window_end,True
 if name=='sccache-stop':return started+seconds,False
 limit=min(started+seconds,window_end);return limit,limit==window_end

def make_runner(env,account,logs,folder,window_end,state,stopper):
 counter={'prepare':0};ownership=state['ownership']
 # Root switches to the build account; a caller already running as it keeps its identity.
 identity={'user':account.pw_uid,'group':account.pw_gid,'extra_groups':[]} if account.pw_uid!=os.getuid() else {}
 def run(argv,cwd,seconds):
  name=phase_name(argv,state['profile'],counter);started=time.time();limit,closes=phase_limit(name,started,seconds,window_end);row={'phase':name,'argv':argv,'startEpoch':started,'deadlineEpoch':limit,'deadlineIsWindowEnd':closes}
  state['phase']=name;state['phases'].append(row)
  # Only a command already running when the window closes is a measured stop; one that
  # would start after it (say, once a finished prepare's pipe has drained) never starts.
  if name!='sccache-stop' and started>=window_end:
   row.update(notStarted=True,endEpoch=started,seconds=0.0)
   raise WindowClosedBeforeStart('Budget window closed before '+name+' started')
  process=subprocess.Popen(argv,cwd=str(cwd),env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True,**identity)
  # The command leads a new session; every process in it is the run's to stop.
  ownership['sessions'][process.pid]=row['sessionStart']=process_start(process.pid)
  if state.get('persistOwnership'):state['persistOwnership']()
  selector=selectors.DefaultSelector();selector.register(process.stdout,selectors.EVENT_READ);stop=None;exited=None
  with open(folder/(name+'.log'),'xb') as stream:
   while True:
    now=time.time()
    if exited is None and process.poll() is not None:exited=now;row['exitEpoch']=now
    if exited is not None:
     # The command has ended; a daemon it started (the cache server) may still hold
     # the pipe, so drain briefly. A deadline here can no longer stop the command.
     if not selector.get_map() or now-exited>=10:break
    elif now>=limit:stop='window' if closes else 'phase-limit';break
    if now>=state['nextSample']:
     state['nextSample']=now+SAMPLE_SECONDS
     try:
      if len(state['timeline'])<TIMELINE_ROWS:state['timeline'].append({**sample(state['volume'],account.pw_uid,ownership),'phase':name})
      if state.get('persistOwnership'):state['persistOwnership']()
     except Exception as error:state['sampleErrors']+=1;state['lastSampleError']=type(error).__name__
     # Keep room to write the receipts and stage the upload; a full disk would lose why the run ended.
     if exited is None and min(shutil.disk_usage(p).free for p in state['reserveRoots'])<DISK_RESERVE_BYTES:stop='disk-reserve';break
    if now>=state['nextHeartbeat']:
     state['nextHeartbeat']=now+HEARTBEAT_SECONDS;print(json.dumps({'phase':name,'phaseSeconds':round(now-started),'windowRemainingSeconds':round(window_end-now),'logBytes':logs.spent,'last':logs.last_line()}),flush=True)
    for key,_ in selector.select(timeout=0.2 if exited is not None else 1):
     body=os.read(key.fileobj.fileno(),65536)
     if body:logs.feed(stream,body)
     else:selector.unregister(key.fileobj)
  selector.close();process.stdout.close()
  if stop:
   row['stopEpoch']=time.time();row['stoppedBy']=stop
   # Confirm the session's members while its leader still lives, so the stop can still claim them once it has exited.
   try:build_rows(account.pw_uid,ownership)
   except Exception as error:row['memberListingError']=type(error).__name__
   try:os.killpg(process.pid,signal.SIGTERM)
   except (ProcessLookupError,PermissionError):pass
   try:process.wait(timeout=15)
   except subprocess.TimeoutExpired:pass
   row['stop']=guarded_stop(stopper,account.pw_uid,ownership)
   if state.get('persistOwnership'):state['persistOwnership']()
   try:process.wait(timeout=10)
   except subprocess.TimeoutExpired:pass
   row.update(exitCode=process.returncode,endEpoch=time.time(),seconds=time.time()-started)
   if stop=='window':raise BudgetWindowExhausted('Original command still running at the budget window end: '+name)
   if stop=='disk-reserve':raise DiskReserveReached('Backing disk reserve reached during '+name)
   raise PhaseTimeout('Original per-command limit reached: '+name)
  code=process.wait(timeout=30);row.update(exitCode=code,endEpoch=row['exitEpoch'],seconds=row['exitEpoch']-started);return code
 return run

def progress(source):
 """Which major original products exist at the end; existence only, no pass credit."""
 b=Path(source)/'build'/TARGET;paths={'llvmFinished':b/'llvm/llvm-finished-building','stage1Rustc':b/'stage1/bin/rustc','stage2Rustc':b/'stage2/bin/rustc','stage2ToolsBin':b/'stage2-tools-bin','lldFinished':b/'lld/lld-finished-building','enzymeBuild':b/'enzyme','distDirectory':Path(source)/'build/dist'}
 return {k:os.path.lexists(v) for k,v in paths.items()}

def physical_tree(source,folder,limits,deadline):
 """Every entry under a quiescent build-account output: real directories and single-link
 regular files only, inside the profile's capture limits, before root changes anything."""
 q=source;need(stat.S_ISDIR(os.lstat(q).st_mode),'Output path component is a real directory')
 for part in folder.relative_to(source).parts:q=q/part;need(stat.S_ISDIR(os.lstat(q).st_mode),'Output path component is a real directory: '+part)
 rows=[];total=0
 def refuse(error):raise ValueError('Output traversal failed: '+type(error).__name__)
 for top,dirs,files in os.walk(folder,followlinks=False,onerror=refuse):
  for name in dirs:need(stat.S_ISDIR(os.lstat(os.path.join(top,name)).st_mode),'Linked output directory refused')
  for name in files:
   p=Path(top)/name;s=os.lstat(p);need(stat.S_ISREG(s.st_mode) and s.st_nlink==1,'Unsupported output member: '+p.relative_to(folder).as_posix())
   total+=s.st_size;need(total<=limits['captureBytes'] and len(rows)<limits['captureFiles'] and time.time()<deadline,'Output capture limits')
   rows.append({'file':p.relative_to(folder).as_posix(),'bytes':s.st_size})
 return rows

def catalog(folder,rows,deadline):
 for row in rows:need(time.time()<deadline,'Output catalog deadline');row['bytes'],row['sha256']=digest_file(folder/row['file'])
 return rows

def physical_components(source,relative):
 """Each directory between the source root and a build-authored file is a real directory."""
 q=source;need(stat.S_ISDIR(os.lstat(q).st_mode),'Receipt path component is a real directory')
 for part in Path(relative).parts[:-1]:q=q/part;need(stat.S_ISDIR(os.lstat(q).st_mode),'Receipt path component is a real directory: '+part)
 return source/relative

def copy_bounded(src,dst,limit):
 if not os.path.lexists(src):return None
 try:body=read_once(src,limit,'Bounded copied build receipt')[0]
 except (OSError,ValueError) as error:return {'refused':str(error)[:200]}
 dst.write_bytes(body);return {'bytes':len(body),'sha256':sha256(body)}

COMMAND_FAILURES=frozenset(['Original configure failed','Original prepare attempts exhausted','Original full default dist failed'])
def classify(result):
 sequence=result['sequence'];failure=sequence.get('failure') or {};quiet=result['quiescence'].get('quiescent') is True
 dist=[r for r in result['phases'] if r['phase']=='original-dist']
 if sequence.get('originalCommandsComplete') is True and result.get('distComplete') is True and quiet and result['finishedBeforeWindowEnd']:return 'source-built'
 # Measurement credit needs the dist command itself stopped at the window end, its exit recorded
 # (a dist that outlived both waits proves no stop, even if it ends before the final check), and
 # nothing left running.
 if (failure.get('type')=='BudgetWindowExhausted' and dist and dist[-1].get('stoppedBy')=='window' and dist[-1].get('exitCode') is not None
     and dist[-1]['stop'].get('ownedQuiescent') is True and quiet):return 'budget-exhausted'
 if failure.get('type')=='ValueError' and failure.get('reason') in COMMAND_FAILURES:return 'original-command-failed'
 return 'controller-or-infrastructure-defect'

def build(args):
 import sequence as S
 c=context();p=validate_profile(read_json(HERE/'profile.json'));root=root_for(c);prep=read_json(root/'receipts/PREPARE.json');need(prep['complete'] is True and prep['context']==c,'Complete same-run preparation')
 job_start=read_job_clock(args.job_clock);need(job_start==prep['jobStartEpoch'],'Same job first-step clock');w=window(p['budget'],job_start,time.time())
 account=build_account();source=Path(prep['materialization']['source']);sccache=root/'tools/sccache';env=build_environment(prep['volume']['mount'],prep['host'],sccache)
 folder=root/'receipts/logs';folder.mkdir(mode=0o755);logs=Logs(folder)
 ownership=new_ownership((r['pid'],r['start']) for r in build_rows(account.pw_uid))
 # Cleanup reads this to stop only the sessions the run started; it is rewritten as each command
 # starts, after each sample and stop, and when the build ends.
 def persist():write_json(root/'receipts/PROCESS-OWNERSHIP.json',{**ownership_record(account.pw_uid,ownership),'epoch':time.time()})
 persist()
 state={'profile':p,'phases':[],'phase':None,'timeline':[],'volume':prep['volume']['mount'],'nextSample':0,'nextHeartbeat':time.time()+HEARTBEAT_SECONDS,'sampleErrors':0,'ownership':ownership,'persistOwnership':persist,'reserveRoots':[prep['volume']['mount'],str(root)]}
 run=make_runner(env,account,logs,folder,w['windowEndEpoch'],state,stop_build_account)
 print(json.dumps({'window':w}),flush=True)
 # The runner supervises every deadline; the sequence's own deadline sits past the window.
 profile={**p,'bounds':{**p['bounds'],'nativeSeconds':w['windowEndEpoch']-time.time()+120}};report=root/'receipts/original-phases.json'
 sequence=None;error=None
 try:sequence=S.run_sequence(profile,source,str(sccache),report,run,clock=time.time)
 except BaseException as e:error={'type':type(e).__name__,'reason':str(e)[:1024]}
 end=time.time();quiet=guarded_stop(stop_build_account,account.pw_uid,ownership,settle=True);persist()
 dist_rows=[r for r in state['phases'] if r['phase']=='original-dist' and r.get('exitCode')==0 and 'stoppedBy' not in r]
 result={'context':c,'window':w,'sequence':sequence or {'failure':error,'phases':[]},'controllerFailure':error,'phases':state['phases'],'buildEndEpoch':end,'finishedBeforeWindowEnd':bool(dist_rows) and dist_rows[-1]['exitEpoch']<w['windowEndEpoch'],'quiescence':quiet,'timeline':state['timeline'],'sampleErrors':state['sampleErrors'],'logBytes':logs.spent,'logBytesRetainedCap':LOG_BYTES,'stepLines':logs.steps,'stepLinesOmitted':logs.stepsOmitted,'progress':progress(source),'environment':env,'buildAccount':prep['buildAccount']}
 (folder/'TAIL.log').write_bytes(logs.tail)
 copies=root/'receipts/build-files';copies.mkdir(mode=0o755)
 result.update(distInventory=None,distComplete=False,buildMetrics=None,generatedConfiguration=None)
 # Build-authored files are read only once nothing of the build account can still change them.
 if quiet.get('quiescent') is True:
  def collect(relative,name,limit):
   try:return copy_bounded(physical_components(source,relative),copies/name,limit)
   except (OSError,ValueError) as e:return {'refused':str(e)[:200]}
  result['buildMetrics']=collect('build/metrics.json','metrics.json',METRICS_BYTES)
  result['generatedConfiguration']=collect('bootstrap.toml','bootstrap.toml',1024**2) or collect('config.toml','config.toml',1024**2)
 if quiet.get('quiescent') is True and sequence and sequence.get('originalCommandsComplete') is True:
  dist=source/'build/dist';deadline=w['windowEndEpoch']+p['budget']['stopMarginSeconds']-30
  try:
   rows=physical_tree(source,dist,p['bounds'],deadline)
   # The controller (root) takes the validated quiescent outputs before hashing them.
   for top,dirs,files in os.walk(dist,followlinks=False):
    for name in [top,*[os.path.join(top,n) for n in dirs+files]]:os.lchown(name,os.getuid(),os.getgid())
   result['distInventory']=catalog(dist,rows,deadline);sizes={r['file']:r['bytes'] for r in rows}
   result['distComplete']=all(sizes.get(n,0)>0 for n in p['minimumSDKArtifactNames'])
  except (OSError,ValueError) as e:result['distRefusal']={'type':type(e).__name__,'reason':str(e)[:512]}
 result['classification']=classify(result);result['sourceBuildHistoricalPublisherEqualityClaimed']=False
 write_json(root/'receipts/BUILD.json',result)
 print(json.dumps({'classification':result['classification'],'phases':[{k:r.get(k) for k in ['phase','exitCode','seconds','stoppedBy']} for r in state['phases']],'progress':result['progress'],'quiescent':quiet.get('quiescent')}),flush=True)
 # Only a source build ends the step green; a measured exhaustion is retained, not passed.
 return {'source-built':0,'budget-exhausted':2}.get(result['classification'],1)

# ---- finalization -----------------------------------------------------------

def finalize(args):
 c=context();root=root_for(c);need(root.is_dir(),'Run namespace');upload=root/'upload';need(not os.path.lexists(upload),'Fresh upload folder');upload.mkdir(mode=0o755);rows=[];started=time.time()
 receipts=root/'receipts'
 for p in sorted(receipts.rglob('*')) if receipts.is_dir() else []:
  if p.is_file() and not p.is_symlink():
   relative=p.relative_to(receipts).as_posix();out=upload/(relative+('.gz' if p.suffix=='.log' else ''));out.parent.mkdir(parents=True,exist_ok=True,mode=0o755)
   if p.suffix=='.log':
    with open(p,'rb') as src,open(out,'xb') as sink,gzip.GzipFile(filename='',fileobj=sink,mode='wb',mtime=0) as z:shutil.copyfileobj(src,z,1024**2)
   else:shutil.copyfile(p,out)
   n,h=digest_file(p);rows.append({'file':relative,'bytes':n,'sha256':h,'uploadedAs':out.relative_to(upload).as_posix()})
 build_receipt=receipts/'BUILD.json';classification=None;dist_published=False
 if build_receipt.is_file():
  value=read_json(build_receipt,512*1024**2);classification=value['classification']
  if classification=='source-built':
   # The copy must fit beside the receipts; a refusal here keeps the catalog and leaves nothing half-published.
   need(shutil.disk_usage(root).free>=sum(r['bytes'] for r in value['distInventory'])+DISK_RESERVE_BYTES,'Free space for the verified dist copy')
   dist=Path(read_json(receipts/'PREPARE.json')['materialization']['source'])/'build/dist';staging=root/'dist-staging';staging.mkdir(mode=0o755)
   # Staging sits on the case-insensitive host volume, where case-only name pairs would collide.
   folded=[r['file'].casefold() for r in value['distInventory']];need(len(set(folded))==len(folded),'Dist names that differ only in case cannot be staged')
   for row in value['distInventory']:
    target=staging/row['file'];target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(dist/row['file'],target,follow_symlinks=False);need(digest_file(target)==(row['bytes'],row['sha256']),'Uploaded dist copy equals its catalog row')
   staged=sorted(p.relative_to(staging).as_posix() for p in staging.rglob('*') if p.is_file());need(staged==sorted(r['file'] for r in value['distInventory']),'Staged dist equals its catalog')
   # Only a completely verified copy appears at the uploaded path.
   os.rename(staging,root/'dist-upload');dist_published=True
 manifest={'context':c,'files':rows,'classification':classification,'distPublished':dist_published,'finalizeSeconds':time.time()-started,'finalizeEndEpoch':time.time()}
 print(json.dumps({'manifestSHA256':write_json(upload/'MANIFEST.json',manifest),'classification':classification,'files':len(rows),'distPublished':dist_published}),flush=True);return 0

def apfs_volumes(name):
 r=quick(['/usr/sbin/diskutil','apfs','list','-plist'],timeout=120);need(r.returncode==0 and r.stdout,'APFS volume inventory unavailable')
 return [v['DeviceIdentifier'] for c in plistlib.loads(r.stdout).get('Containers',[]) for v in c.get('Volumes',[]) if v.get('Name')==name]

def remove_volume(volume,name):
 """Remove this run's volume found by its unique name, whatever stage the journal reached."""
 mount=volume['mount']
 if volume['kind']=='sparse-image':
  if os.path.ismount(mount):
   info=plistlib.loads(quick(['/usr/sbin/diskutil','info','-plist',mount]).stdout);need(info.get('VolumeName')==name,'Mounted volume is this run\'s image')
   need(quick(['/usr/bin/hdiutil','detach','-force',mount],timeout=240).returncode==0,'Owned image detach')
  need(not os.path.ismount(mount),'Owned image still mounted');return {'kind':'sparse-image','detached':True}
 devices=apfs_volumes(name);need(len(devices)<=1,'Ambiguous volume name')
 for device in devices:need(quick(['/usr/sbin/diskutil','apfs','deleteVolume',device],timeout=240).returncode==0,'Owned APFS volume deletion')
 need(not apfs_volumes(name) and not os.path.ismount(mount),'Owned APFS volume still present');return {'kind':'apfs-volume','deleted':devices}

def cleanup(args):
 c=context();root=root_for(c);result={'context':c,'startEpoch':time.time()}
 if not root.exists():print(json.dumps({**result,'namespaceAbsent':True}));return 0
 need(root==root.resolve(strict=True) and root.lstat().st_uid==NAMESPACE_UID,'Root-owned run namespace')
 account=build_account();ownership_file=root/'receipts/PROCESS-OWNERSHIP.json';ok=True
 if ownership_file.is_file():
  value=read_json(ownership_file);need(value['uid']==account.pw_uid,'Process ownership for the build account')
  result['buildAccountStop']=guarded_stop(stop_build_account,account.pw_uid,read_ownership(value))
 else:
  # No original command was launched, so no build-account process belongs to this run.
  try:result['buildAccountStop']={'signalsSent':0,'unattributedProcesses':build_rows(account.pw_uid),'quiescent':None}
  except ValueError as error:result['buildAccountStop']={'quiescent':False,'error':str(error)[:200]}
 # A process outside the run's sessions is reported, not stopped, and does not hold the namespace.
 # An owned process that survives the stop, or a stop that could not tell, keeps both the volume and
 # the namespace: the process may still be using them. Such a run's cleanup is incomplete, so it is not credited.
 survivors=ownership_file.is_file() and result['buildAccountStop'].get('ownedQuiescent') is not True
 if survivors:ok=False;result['creditWithheld']='owned build processes survive cleanup'
 v=root/'VOLUME.json'
 if v.is_file():
  volume=read_json(v);name='rust198-'+c['GITHUB_RUN_ID']+'-'+c['GITHUB_RUN_ATTEMPT'];need(volume['name']==name,'This run\'s own volume')
  if survivors:result['volumeRemoval']={'refused':'owned build processes survive; the volume is kept','survivors':len(result['buildAccountStop'].get('survivors') or [])}
  else:
   try:result['volumeRemoval']=remove_volume(volume,name)
   except (OSError,ValueError,plistlib.InvalidFileException) as error:result['volumeRemoval']={'failure':str(error)[:300]};ok=False
 # An unknown volume outcome keeps the namespace: removing it could descend into a live mount.
 if ok and not os.path.ismount(root/'case-work'):shutil.rmtree(root);result['namespaceRemoved']=not root.exists()
 else:result['namespaceRemoved']=False
 result['endEpoch']=time.time();print(json.dumps(result,sort_keys=True),flush=True);return 0 if result['namespaceRemoved'] else 1

# ---- cohort -----------------------------------------------------------------

COHORT_EXCLUDED=frozenset(['PUBLIC-COHORT.json'])
def cohort_rows(folder=HERE):
 rows=[]
 for p in sorted(folder.rglob('*'),key=lambda q:q.relative_to(folder).as_posix()):
  if p.is_file() and not p.is_symlink() and '__pycache__' not in p.parts and p.name not in COHORT_EXCLUDED:
   body=p.read_bytes();rows.append({'bytes':len(body),'file':p.relative_to(folder).as_posix(),'sha256':sha256(body)})
 return rows
def cohort_body(rows):return (json.dumps(rows,indent=2,sort_keys=True)+'\n').encode()

def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('mode',choices=['plan','prepare','build','finalize','cleanup','write-cohort']);parser.add_argument('--job-clock')
 args=parser.parse_args()
 if args.mode=='plan':
  p=validate_profile(read_json(HERE/'profile.json'));b=p['budget'];print(json.dumps({'budget':b,'maximumWindowSeconds':p['bounds']['nativeSeconds'],'originalCommands':[p['configure'],p['prepare'],p['dist']],'anySourceExecuted':False},sort_keys=True));return 0
 if args.mode=='write-cohort':(HERE/'PUBLIC-COHORT.json').write_bytes(cohort_body(cohort_rows()));return 0
 need(os.getuid()==0,'Root carrier mode')
 if args.mode in ('prepare','build'):need(args.job_clock,'Job first-step clock required')
 return {'prepare':prepare,'build':build,'finalize':finalize,'cleanup':cleanup}[args.mode](args)

if __name__=='__main__':raise SystemExit(main())
