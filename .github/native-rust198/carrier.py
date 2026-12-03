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
import argparse,gzip,hashlib,json,os,platform,plistlib,pwd,re,selectors,shutil,signal,stat,subprocess,sys,time
HERE=Path(__file__).resolve().parent;sys.path.insert(0,str(HERE))
from admission import case_probe,read_once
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
SAMPLE_SECONDS=60
MINIMUM_WINDOW_SECONDS=3600
FINALIZATION_STEPS=('Finalize the bounded receipts','Upload the receipts','Upload the original dist outputs','Remove only this run\'s volume, processes and controller')
STEP_PREFIXES=('Building ','Dist ','Assembling ','Documenting ','Uplifting ','Copying ','Installing ','Compiling stage','Testing ','Generating ','Tarball ','  finished in ','Build completed','Configure ','configure: ','Updating only ','Downloading ','Extracting ')

class BudgetWindowExhausted(Exception):
 """The original command was still running when the budget window closed."""
class PhaseTimeout(Exception):
 """A configure or prepare attempt reached the original per-command limit."""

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
 r=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,env=env or {'PATH':'/usr/bin:/bin:/usr/sbin:/sbin'},user=user,group=user,extra_groups=[] if user else None,check=False)
 need(len(r.stdout)+len(r.stderr)<=4*1024**2,'Bounded host query output')
 return r

def context():
 c={k:os.environ.get(k,'') for k in ['GITHUB_RUN_ID','GITHUB_RUN_ATTEMPT','GITHUB_SHA','GITHUB_REF','GITHUB_EVENT_NAME','GITHUB_REPOSITORY','GITHUB_WORKFLOW_REF']}
 need(re.fullmatch('[1-9][0-9]{0,19}',c['GITHUB_RUN_ID']) and re.fullmatch('[1-9][0-9]{0,4}',c['GITHUB_RUN_ATTEMPT']) and re.fullmatch('[0-9a-f]{40}',c['GITHUB_SHA']),'Actual run context')
 need(c['GITHUB_EVENT_NAME']=='workflow_dispatch' and c['GITHUB_REF']=='refs/heads/main' and c['GITHUB_REPOSITORY']==REPOSITORY and c['GITHUB_WORKFLOW_REF'].startswith(REPOSITORY+'/'+WORKFLOW+'@refs/heads/main'),'Operator dispatch of the reviewed workflow on main')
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
 return parse_gpg_status(r.stdout.decode(errors='replace'))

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

def rosetta(sccache):
 r=quick(['/usr/bin/arch','-x86_64',str(sccache),'--version'],timeout=120,user='nobody')
 need(r.returncode==0 and r.stdout.decode().strip()=='sccache 0.10.0','Original x86_64 sccache runs under Rosetta as the build account')
 return {'stockRosettaRuntimeObserved':True,'version':r.stdout.decode().strip()}

def container_of(path):
 info=plistlib.loads(quick(['/usr/sbin/diskutil','info','-plist',str(path)]).stdout);need(info.get('FilesystemType')=='apfs','Host APFS volume');return info['APFSContainerReference'],info.get('FilesystemName')

def create_volume(root,c):
 """A case-sensitive APFS volume, so all original source members can coexist."""
 mount=root/'case-work';mount.mkdir(mode=0o755);name='rust198-'+c['GITHUB_RUN_ID']+'-'+c['GITHUB_RUN_ATTEMPT']
 container,_=container_of('/System/Volumes/Data');state={'kind':'apfs-volume','container':container,'name':name,'mount':str(mount)}
 write_json(root/'VOLUME.json',{**state,'stage':'requested'})
 r=quick(['/usr/sbin/diskutil','apfs','addVolume',container,'APFSX',name,'-mountpoint',str(mount)],timeout=300)
 if r.returncode!=0:
  # A host that refuses another volume in its container gets an owned sparse image.
  image=root/'case-work.sparseimage';state={'kind':'sparse-image','image':str(image),'name':name,'mount':str(mount),'addVolumeRefusal':r.stderr.decode(errors='replace')[:500]};write_json(root/'VOLUME.json',{**state,'stage':'requested'})
  need(quick(['/usr/bin/hdiutil','create','-type','SPARSE','-size','120g','-fs','Case-sensitive APFS','-volname',name,str(image)],timeout=300).returncode==0,'Owned sparse image creation')
  need(quick(['/usr/bin/hdiutil','attach','-nobrowse','-owners','on','-mountpoint',str(mount),str(image)],timeout=300).returncode==0,'Owned sparse image attach')
 info=plistlib.loads(quick(['/usr/sbin/diskutil','info','-plist',str(mount)]).stdout);need(info.get('MountPoint')==str(mount) and info.get('VolumeName')==name,'Exact owned volume mounted')
 state.update(device=info['DeviceIdentifier'],filesystem=info.get('FilesystemName'),stage='mounted');write_json(root/'VOLUME.json',state)
 quick(['/usr/sbin/diskutil','enableOwnership',str(mount)])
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
  record['rosetta']=rosetta(sccache);mark('sccache-rosetta')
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

def build_environment(mount,host,sccache):
 state=Path(mount)/'state';tools=XCODE['app']+'/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin'
 return {'PATH':':'.join([tools,str(Path(sccache).parent),'/opt/homebrew/bin','/usr/local/bin','/usr/bin','/bin','/usr/sbin','/sbin']),'HOME':str(state/'home'),'TMPDIR':str(state/'tmp')+'/','CARGO_HOME':str(state/'cargo'),'SCCACHE_DIR':str(state/'sccache'),'SCCACHE_IDLE_TIMEOUT':'0','CARGO_NET_OFFLINE':'true','CARGO_REGISTRIES_CRATES_IO_PROTOCOL':'sparse','RUST_BACKTRACE':'1','GIT_CONFIG_NOSYSTEM':'1','GIT_TERMINAL_PROMPT':'0','DEVELOPER_DIR':host['developerDir'],'SDKROOT':host['sdkPath'],'MACOSX_DEPLOYMENT_TARGET':'11.0','MACOSX_STD_DEPLOYMENT_TARGET':'11.0','DIST_REQUIRE_ALL_TOOLS':'1','CODEGEN_BACKENDS':'llvm,cranelift','LANG':'en_US.UTF-8','LC_ALL':'en_US.UTF-8','CI':'true'}

def phase_name(argv,profile,counter):
 if argv==profile['configure']:return 'configure'
 if argv==profile['prepare']:counter['prepare']+=1;return 'prepare-attempt-'+str(counter['prepare'])
 if argv==profile['dist']:return 'original-dist'
 if len(argv)==2 and argv[1]=='--stop-server':return 'sccache-stop'
 raise ValueError('Unknown original command')

class Logs:
 """Bounded per-phase logs, a rolling tail and the bootstrap step lines."""
 def __init__(self,folder):self.folder=folder;self.spent=0;self.tail=b'';self.steps=[];self.stepsOmitted=0;self.last=b''
 def feed(self,stream,body):
  room=LOG_BYTES-self.spent
  if room>0:stream.write(body[:room])
  self.spent+=len(body);self.tail=(self.tail+body)[-TAIL_BYTES:]
  for line in (self.last+body).split(b'\n')[:-1]:
   text=line.decode('utf-8','replace').rstrip('\r')
   if text.startswith(STEP_PREFIXES):
    if len(self.steps)<STEP_LINES:self.steps.append({'t':round(time.time(),3),'line':text[:400]})
    else:self.stepsOmitted+=1
  self.last=(self.last+body).rsplit(b'\n',1)[-1][-65536:]
 def last_line(self):
  lines=[l for l in self.tail.decode('utf-8','replace').splitlines() if l.strip()];return lines[-1][:200] if lines else ''

def build_rows(uid,baseline=()):
 r=quick(['/bin/ps','-axo','pid=,pgid=,uid=,rss=,command='],timeout=30);rows=[]
 for line in r.stdout.decode(errors='replace').splitlines():
  parts=line.split(None,4)
  if len(parts)>=4 and (int(parts[2])&0xffffffff)==(uid&0xffffffff) and int(parts[0]) not in baseline:rows.append({'pid':int(parts[0]),'pgid':int(parts[1]),'rssKiB':int(parts[3])})
 return rows

def stop_build_account(uid,baseline,seconds=60):
 """Stop every build-account process this run started; a survivor is recorded, not hidden.
 It never signals the controller's own account, whose other processes it cannot tell apart."""
 need(uid&0xffffffff!=os.getuid()&0xffffffff,'Refusing to stop the controller account');started=time.monotonic();signals=[]
 for sig,wait in ((signal.SIGTERM,15),(signal.SIGKILL,seconds-15)):
  rows=build_rows(uid,baseline)
  if not rows:break
  for row in rows:
   try:os.kill(row['pid'],sig);signals.append({'pid':row['pid'],'signal':int(sig)})
   except ProcessLookupError:pass
  until=time.monotonic()+wait
  while time.monotonic()<until and build_rows(uid,baseline):time.sleep(0.5)
 survivors=build_rows(uid,baseline)
 return {'signalsSent':len(signals),'survivors':survivors,'quiescent':not survivors,'seconds':time.monotonic()-started}

def sample(volume,uid,baseline):
 swap=quick(['/usr/sbin/sysctl','-n','vm.swapusage'],timeout=10).stdout.decode().strip();load=quick(['/usr/sbin/sysctl','-n','vm.loadavg'],timeout=10).stdout.decode().strip()
 rows=build_rows(uid,baseline);return {'t':round(time.time(),1),'volumeFreeBytes':shutil.disk_usage(volume).free,'buildRssBytes':sum(r['rssKiB'] for r in rows)*1024,'buildProcesses':len(rows),'swap':swap[:120],'load':load[:60]}

def make_runner(env,account,logs,folder,window_end,state,stopper):
 counter={'prepare':0};baseline=state['baseline']
 # Root switches to the build account; a caller already running as it keeps its identity.
 identity={'user':account.pw_uid,'group':account.pw_gid,'extra_groups':[]} if account.pw_uid!=os.getuid() else {}
 def run(argv,cwd,seconds):
  name=phase_name(argv,state['profile'],counter);started=time.time();limit=min(started+seconds,window_end);row={'phase':name,'argv':argv,'startEpoch':started,'secondsLimit':seconds}
  state['phase']=name;state['phases'].append(row)
  process=subprocess.Popen(argv,cwd=str(cwd),env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True,**identity)
  selector=selectors.DefaultSelector();selector.register(process.stdout,selectors.EVENT_READ);stop=None;exited=None
  with open(folder/(name+'.log'),'xb') as stream:
   while True:
    now=time.time()
    # The sequence gives the dist command the rest of the window, less its own
    # 30 second report reserve, so reaching that limit is the window closing.
    if now>=limit:stop='window' if name=='original-dist' or limit>=window_end else 'phase-limit';break
    if now>=state['nextSample']:
     state['nextSample']=now+SAMPLE_SECONDS
     try:
      if len(state['timeline'])<TIMELINE_ROWS:state['timeline'].append({**sample(state['volume'],account.pw_uid,baseline),'phase':name})
     except Exception as error:state['sampleErrors']+=1;state['lastSampleError']=type(error).__name__
    if now>=state['nextHeartbeat']:
     state['nextHeartbeat']=now+HEARTBEAT_SECONDS;print(json.dumps({'phase':name,'phaseSeconds':round(now-started),'windowRemainingSeconds':round(window_end-now),'logBytes':logs.spent,'last':logs.last_line()}),flush=True)
    events=selector.select(timeout=1)
    for key,_ in events:
     body=os.read(key.fileobj.fileno(),65536)
     if body:logs.feed(stream,body)
     else:selector.unregister(key.fileobj)
    if process.poll() is not None:
     # A daemon the command started (the cache server) may keep the pipe open.
     exited=exited or time.time()
     if not selector.get_map() or time.time()-exited>=10:break
  selector.close();process.stdout.close()
  if stop:
   row['stopEpoch']=time.time();row['stoppedBy']=stop;row['stop']=stopper(account.pw_uid,baseline)
   try:process.wait(timeout=10)
   except subprocess.TimeoutExpired:pass
   row.update(exitCode=process.returncode,endEpoch=time.time(),seconds=time.time()-started)
   if stop=='window':raise BudgetWindowExhausted('Original command still running at the budget window end: '+name)
   raise PhaseTimeout('Original per-command limit reached: '+name)
  code=process.wait(timeout=30);row.update(exitCode=code,endEpoch=time.time(),seconds=time.time()-started);return code
 return run

def progress(source):
 """Which major original products exist at the end; existence only, no pass credit."""
 b=Path(source)/'build'/TARGET;paths={'llvmFinished':b/'llvm/llvm-finished-building','stage1Rustc':b/'stage1/bin/rustc','stage2Rustc':b/'stage2/bin/rustc','stage2ToolsBin':b/'stage2-tools-bin','lldFinished':b/'lld/lld-finished-building','enzymeBuild':b/'enzyme','distDirectory':Path(source)/'build/dist'}
 return {k:os.path.lexists(v) for k,v in paths.items()}

def catalog(folder):
 rows=[]
 for p in sorted(folder.rglob('*')):
  s=p.lstat()
  if stat.S_ISREG(s.st_mode):n,h=digest_file(p);rows.append({'file':p.relative_to(folder).as_posix(),'bytes':n,'sha256':h})
  elif not stat.S_ISDIR(s.st_mode):rows.append({'file':p.relative_to(folder).as_posix(),'type':'non-regular'})
 return rows

def copy_bounded(src,dst,limit):
 if not src.is_file() or src.is_symlink():return None
 body=src.read_bytes()[:limit+1];need(len(body)<=limit,'Bounded copied build receipt: '+src.name);dst.write_bytes(body);return {'bytes':len(body),'sha256':sha256(body)}

def classify(result):
 failure=result['sequence'].get('failure') or {}
 if result['sequence'].get('originalCommandsComplete') is True and result.get('distComplete') is True and result['quiescence']['quiescent'] and result['finishedBeforeWindowEnd']:return 'source-built'
 if failure.get('type')=='BudgetWindowExhausted':
  done=[r['phase'] for r in result['sequence'].get('phases',[]) if r.get('exitCode')==0]
  if 'configure' in done and any(n.startswith('prepare-attempt-') for n in done):return 'budget-exhausted'
 if any(r.get('exitCode') not in (0,None) for r in result['sequence'].get('phases',[])):return 'original-command-failed'
 return 'controller-or-infrastructure-defect'

def build(args):
 import sequence as S
 c=context();p=validate_profile(read_json(HERE/'profile.json'));root=root_for(c);prep=read_json(root/'receipts/PREPARE.json');need(prep['complete'] is True and prep['context']==c,'Complete same-run preparation')
 job_start=read_job_clock(args.job_clock);need(job_start==prep['jobStartEpoch'],'Same job first-step clock');w=window(p['budget'],job_start,time.time())
 account=build_account();source=Path(prep['materialization']['source']);sccache=root/'tools/sccache';env=build_environment(prep['volume']['mount'],prep['host'],sccache)
 folder=root/'receipts/logs';folder.mkdir(mode=0o755);logs=Logs(folder);baseline=frozenset(r['pid'] for r in build_rows(account.pw_uid))
 state={'profile':p,'phases':[],'phase':None,'timeline':[],'volume':prep['volume']['mount'],'nextSample':0,'nextHeartbeat':time.time()+HEARTBEAT_SECONDS,'sampleErrors':0,'baseline':baseline}
 run=make_runner(env,account,logs,folder,w['windowEndEpoch'],state,stop_build_account)
 print(json.dumps({'window':w}),flush=True)
 profile={**p,'bounds':{**p['bounds'],'nativeSeconds':w['windowSeconds']}};report=root/'receipts/original-phases.json'
 sequence=None;error=None
 try:sequence=S.run_sequence(profile,source,str(sccache),report,run)
 except BaseException as e:error={'type':type(e).__name__,'reason':str(e)[:1024]}
 end=time.time();quiet=stop_build_account(account.pw_uid,baseline)
 result={'context':c,'window':w,'sequence':sequence or {'failure':error,'phases':[]},'controllerFailure':error,'phases':state['phases'],'buildEndEpoch':end,'finishedBeforeWindowEnd':end<w['windowEndEpoch'],'quiescence':quiet,'timeline':state['timeline'],'sampleErrors':state['sampleErrors'],'logBytes':logs.spent,'logBytesRetainedPerPhaseCap':LOG_BYTES,'stepLines':logs.steps,'stepLinesOmitted':logs.stepsOmitted,'progress':progress(source),'environment':env,'buildAccount':prep['buildAccount']}
 (folder/'TAIL.log').write_bytes(logs.tail)
 copies=root/'receipts/build-files';copies.mkdir(mode=0o755)
 result['buildMetrics']=copy_bounded(source/'build/metrics.json',copies/'metrics.json',METRICS_BYTES)
 result['generatedConfiguration']=copy_bounded(source/'bootstrap.toml',copies/'bootstrap.toml',1024**2) or copy_bounded(source/'config.toml',copies/'config.toml',1024**2)
 dist=source/'build/dist'
 if quiet['quiescent'] and dist.is_dir():
  # The controller (root) takes the quiescent outputs from the build account before hashing.
  chown_tree(dist,os.getuid(),os.getgid());result['distInventory']=catalog(dist);names={r['file'] for r in result['distInventory']}
  result['distComplete']=bool(sequence and sequence.get('originalCommandsComplete')) and all(n in names for n in p['minimumSDKArtifactNames'])
 else:result['distInventory']=None;result['distComplete']=False
 result['classification']=classify(result);result['sourceBuildHistoricalPublisherEqualityClaimed']=False
 write_json(root/'receipts/BUILD.json',result)
 print(json.dumps({'classification':result['classification'],'phases':[{k:r.get(k) for k in ['phase','exitCode','seconds','stoppedBy']} for r in state['phases']],'progress':result['progress'],'quiescent':quiet['quiescent']}),flush=True)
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
 build_receipt=receipts/'BUILD.json';dist_upload=root/'dist-upload';classification=None
 if build_receipt.is_file():
  value=read_json(build_receipt,512*1024**2);classification=value['classification']
  if classification=='source-built':
   dist=Path(read_json(receipts/'PREPARE.json')['materialization']['source'])/'build/dist';dist_upload.mkdir(mode=0o755)
   for row in value['distInventory']:
    target=dist_upload/row['file'];target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(dist/row['file'],target);need(digest_file(target)==(row['bytes'],row['sha256']),'Uploaded dist copy equals its catalog row')
 manifest={'context':c,'files':rows,'classification':classification,'finalizeSeconds':time.time()-started,'finalizeEndEpoch':time.time()}
 print(json.dumps({'manifestSHA256':write_json(upload/'MANIFEST.json',manifest),'classification':classification,'files':len(rows)}),flush=True);return 0

def cleanup(args):
 c=context();root=root_for(c);result={'context':c,'startEpoch':time.time()}
 if not root.exists():print(json.dumps({**result,'namespaceAbsent':True}));return 0
 need(root==root.resolve(strict=True) and root.lstat().st_uid==0,'Root-owned run namespace')
 account=build_account();result['buildAccountStop']=stop_build_account(account.pw_uid,frozenset())
 v=root/'VOLUME.json';ok=True
 if v.is_file():
  volume=read_json(v);need(volume['name']=='rust198-'+c['GITHUB_RUN_ID']+'-'+c['GITHUB_RUN_ATTEMPT'],'This run\'s own volume')
  if volume.get('device'):
   info=plistlib.loads(quick(['/usr/sbin/diskutil','info','-plist',volume['device']]).stdout or plistlib.dumps({}))
   if info.get('VolumeName')==volume['name']:
    argv=['/usr/sbin/diskutil','apfs','deleteVolume',volume['device']] if volume['kind']=='apfs-volume' else ['/usr/bin/hdiutil','detach','-force',volume['mount']]
    r=quick(argv,timeout=240);result['volumeRemoval']={'argv':argv,'exitCode':r.returncode};ok=ok and r.returncode==0
   else:result['volumeRemoval']={'skipped':'device no longer names this run\'s volume'}
  else:result['volumeRemoval']={'skipped':'volume never mounted','stage':volume.get('stage')};ok=volume.get('stage')=='requested' and volume.get('kind')=='apfs-volume'
 if ok and result['buildAccountStop']['quiescent']:
  shutil.rmtree(root);result['namespaceRemoved']=not root.exists()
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
