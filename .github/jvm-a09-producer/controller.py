"""Gate A A09 JVM producer carrier: one original recipe per hosted job.

The operator dispatches this controller from a manual workflow. ``prepare``
acquires and verifies the pinned inputs, ``observe`` runs the selected
original commands as a dedicated build user inside a budget-aligned window,
``finalize`` indexes outputs and test reports into a bounded capture,
``cleanup`` removes everything the job created and proves it absent.

The selected upstream build code runs with network access and, for the JLine
native profile, with Docker group membership, which is root-equivalent on the
runner. Nothing here is a sandbox. Importing this module runs no project code.
"""
import argparse, fnmatch, hashlib, importlib.util, json, os, pathlib, pwd, grp, re, shutil, signal, subprocess, sys, tarfile, time, urllib.request
import xml.etree.ElementTree as ElementTree
from base64 import b64decode

HERE = pathlib.Path(__file__).resolve().parent
BUILD_USER = 'ct-a09-build'
PRODUCERS = ('scala-asm', 'jline', 'jline-native', 'scala')
SAFE_ENV = {'TRAVIS', 'ADOPTOPENJDK', 'SCALA_VER_BASE', 'SCALA_VER_SUFFIX'}
UA = 'checktrail-a09-carrier'


class Refusal(RuntimeError):
    pass


def need(value, message):
    if not value:
        raise Refusal(message)


def load_common():
    spec = importlib.util.spec_from_file_location('a09_reused_common', HERE / 'reused' / 'common.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def file_identity(path, limit=None):
    h = hashlib.sha256(); n = 0
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            n += len(block)
            need(limit is None or n <= limit, 'file exceeds its byte bound: ' + str(path))
            h.update(block)
    return {'bytes': n, 'sha256': h.hexdigest()}


def write_json(path, value, mode=0o644):
    path = pathlib.Path(path); tmp = path.with_name(path.name + '.next')
    tmp.write_text(json.dumps(value, sort_keys=True, indent=2) + '\n'); tmp.chmod(mode); os.replace(tmp, path)


def utc(epoch):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(epoch))


# ---------------------------------------------------------------- profiles

HEX40 = re.compile('[0-9a-f]{40}')
HEX64 = re.compile('[0-9a-f]{64}')


def validate_profiles(value):
    """Refuse a profile set that could weaken a pin or the budget."""
    need(value.get('schemaVersion') == 1 and value.get('workPackage') == 'A09', 'profile schema')
    budget = value['budget']
    need(budget['budgetSeconds'] == 18000, 'Gate A single-job budget is five hours')
    reserve = budget['finalizationReserveJustification']
    need(budget['finalizationReserveSeconds'] == sum(reserve.values()) > 0, 'reserve must equal its bounded finalization steps')
    need(budget['jobTimeoutMinutes'] * 60 <= budget['budgetSeconds'], 'job limit exceeds the budget')
    need(budget['setupAllowanceSeconds'] > 0, 'setup allowance must be declared')
    need('observeTeardownSeconds' in reserve, 'the reserve covers teardown after a cutoff')
    longest = budget['budgetSeconds'] - budget['setupAllowanceSeconds'] - budget['finalizationReserveSeconds']
    need(budget['observeStepTimeoutMinutes'] * 60 >= longest + reserve['observeTeardownSeconds'],
         'observe step limit shorter than the controller window would make a cutoff unmeasured')
    need(HEX40.fullmatch(value['publisherKey']['primaryFingerprint'].lower()) is not None, 'publisher fingerprint')
    for name, tool in value['tools'].items():
        need(tool['kind'] in ('jdk', 'archive', 'script'), 'tool kind ' + name)
        need(tool['url'].startswith('https://') and HEX64.fullmatch(tool['sha256']) and type(tool['bytes']) is int and tool['bytes'] > 0, 'tool pin ' + name)
        if tool['kind'] == 'jdk':
            need(tool['signatureUrl'] == tool['url'] + '.sig' and HEX64.fullmatch(tool['signatureSha256']), 'JDK archives are verified by their publisher signature: ' + name)
    need(sorted(value['producers']) == sorted(PRODUCERS), 'exactly the selected producers')
    for name, producer in value['producers'].items():
        source = producer['source']
        need(HEX40.fullmatch(source['commit']) and HEX40.fullmatch(source['tree']) and HEX40.fullmatch(source['tagObject']), 'source pins ' + name)
        need(source['repository'].startswith('https://github.com/'), 'source repository ' + name)
        need(set(producer['tools']) <= set(value['tools']), 'unknown tool in ' + name)
        need(set(producer.get('environment', {})) <= SAFE_ENV, 'environment allowlist ' + name)
        need(producer['stages'] and all(s['copy'] in ('fresh', 'same') for s in producer['stages']), 'stages ' + name)
        need(producer['stages'][0]['copy'] == 'fresh', 'first stage needs a fresh copy ' + name)
        need(len({s['name'] for s in producer['stages']}) == len(producer['stages']), 'stage names unique ' + name)
        need(producer['outputs'] and all(HEX64.fullmatch(o['publishedSha256']) for o in producer['outputs']), 'outputs ' + name)
        need(producer['deviations'], 'every carrier states its deviations from the original recipe: ' + name)
        for o in producer['outputs']:
            safe_relative(o['path'])
        if name == 'jline-native':
            targets = [t for image in producer['images'] for t in image['targets']]
            need(len(targets) == len(set(targets)) == 15, 'native-all has 15 targets')
            need(sorted(targets) == sorted(o['target'] for o in producer['outputs']), 'each target has exactly one output')
            need(all(re.fullmatch('[a-z0-9-]+(/[a-z0-9-]+)?@sha256:[0-9a-f]{64}', i['reference']) for i in producer['images']), 'images are pinned by digest')
            need(len(producer['headers']) == 3 and all(HEX64.fullmatch(h['sha256']) for h in producer['headers']), 'JNI header pins')
    return value


def safe_relative(name):
    need(type(name) is str and name and not name.startswith('/') and '\0' not in name, 'relative path')
    need(all(part not in ('', '.', '..') for part in name.split('/')), 'path boundary')
    return name


def load_profiles(path=HERE / 'profiles.json'):
    return validate_profiles(json.loads(pathlib.Path(path).read_text()))


def expand(entry, roots):
    def repl(match):
        need(match.group(2) in roots, 'unresolved tool ' + match.group(2))
        return roots[match.group(2)]
    return re.sub(r'\$\{(jdk|tool):([^}]+)\}', repl, entry)


def stage_settings(profile, stage):
    return {
        'javaHome': stage.get('javaHome', profile.get('javaHome')),
        'path': stage.get('path', profile.get('path', [])),
    }


def build_environment(profile, stage, roots, home):
    settings = stage_settings(profile, stage)
    path = [expand(p, roots) for p in settings['path']] + ['/usr/local/bin', '/usr/bin', '/bin']
    env = {'HOME': str(home), 'PATH': ':'.join(path), 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'USER': BUILD_USER, 'LOGNAME': BUILD_USER, 'TERM': 'xterm'}
    if settings['javaHome']:
        env['JAVA_HOME'] = roots[settings['javaHome']]
    for key, val in profile.get('environment', {}).items():
        need(key in SAFE_ENV and type(val) is str, 'environment allowlist')
        env[key] = val
    return env


# ---------------------------------------------------------------- budget

def window_seconds(budget, started, now):
    """Original-command window: the five-hour budget minus measured
    preparation, the declared pre-step allowance and the finalization reserve."""
    preparation = now - started
    need(preparation >= 0, 'clock moved backwards')
    window = budget['budgetSeconds'] - budget['setupAllowanceSeconds'] - preparation - budget['finalizationReserveSeconds']
    need(window > 0, 'no original-command window remains')
    return {'preparationSeconds': preparation, 'windowSeconds': window,
            'setupAllowanceSeconds': budget['setupAllowanceSeconds'],
            'finalizationReserveSeconds': budget['finalizationReserveSeconds'],
            'budgetSeconds': budget['budgetSeconds']}


# ---------------------------------------------------------------- OpenPGP

def dearmor(text):
    lines = text.replace('\r\n', '\n').split('\n')
    need(lines[0] == '-----BEGIN PGP PUBLIC KEY BLOCK-----', 'armored public key block')
    i = 1
    while i < len(lines) and lines[i].strip():
        i += 1
    body = []
    for line in lines[i + 1:]:
        if line.startswith('-----END PGP PUBLIC KEY BLOCK-----'):
            break
        if line.startswith('='):
            continue
        body.append(line.strip())
    return b64decode(''.join(body), validate=True)


def primary_fingerprint(raw):
    """V4 fingerprint of the first public-key packet of a binary key block."""
    need(len(raw) > 3 and raw[0] & 0x80, 'OpenPGP packet')
    if raw[0] & 0x40:
        tag = raw[0] & 0x3f; first = raw[1]
        need(first < 192, 'short new-format public key length')
        length, start = first, 2
        if first >= 192:
            length, start = ((first - 192) << 8) + raw[2] + 192, 3
    else:
        tag = (raw[0] >> 2) & 0x0f; kind = raw[0] & 3
        need(kind in (0, 1), 'definite old-format length')
        size = 1 if kind == 0 else 2
        length, start = int.from_bytes(raw[1:1 + size], 'big'), 1 + size
    need(tag == 6, 'first packet is a public key')
    body = raw[start:start + length]
    need(len(body) == length and body[0] == 4, 'version 4 public key')
    return hashlib.sha1(b'\x99' + length.to_bytes(2, 'big') + body).hexdigest().upper()


def parse_gpgv(status, returncode, fingerprint):
    """Accept only a good, valid signature by the pinned primary key."""
    rows = [line.split() for line in status.splitlines() if line.startswith('[GNUPG:] ')]
    kinds = [r[1] for r in rows if len(r) > 1]
    for bad in ('BADSIG', 'ERRSIG', 'EXPSIG', 'EXPKEYSIG', 'REVKEYSIG', 'NO_PUBKEY', 'NODATA'):
        need(bad not in kinds, 'gpgv reported ' + bad)
    valid = [r for r in rows if len(r) > 2 and r[1] == 'VALIDSIG']
    need(returncode == 0 and kinds.count('GOODSIG') == 1 and len(valid) == 1, 'exactly one good signature and gpgv exit 0')
    primary = valid[0][-1].upper()
    need(primary == fingerprint.upper(), 'signature primary key differs from the pinned publisher key')
    return {'validsigFingerprint': valid[0][2].upper(), 'primaryFingerprint': primary, 'created': valid[0][3], 'gpgvExit': returncode}


# ---------------------------------------------------------------- data helpers

def match_globs(root, patterns, limit_entries):
    """Relative regular files under root matching any pattern; no link is followed."""
    root = pathlib.Path(root); found = []; seen = 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        rel_folder = pathlib.Path(folder).relative_to(root).as_posix()
        for name in files:
            seen += 1
            need(seen <= limit_entries, 'walk bound')
            rel = name if rel_folder == '.' else rel_folder + '/' + name
            full = pathlib.Path(folder) / name
            if full.is_symlink() or not full.is_file():
                continue
            if any(glob_match(rel, p) for p in patterns):
                found.append(rel)
    return sorted(found)


def glob_match(rel, pattern):
    if pattern.endswith('/**'):
        return rel.startswith(pattern[:-3] + '/')
    return len(rel.split('/')) == len(pattern.split('/')) and all(fnmatch.fnmatchcase(a, b) for a, b in zip(rel.split('/'), pattern.split('/')))


def find_named(root, name, limit_entries, skip=('.git',)):
    root = pathlib.Path(root); found = []; seen = 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in skip]
        for f in files:
            seen += 1
            need(seen <= limit_entries, 'walk bound')
            full = pathlib.Path(folder) / f
            if f == name and full.is_file() and not full.is_symlink():
                found.append(full.relative_to(root).as_posix())
    return sorted(found)


def locate_output(root, declared, limit_entries):
    """The declared path, or else the single same-named file in the copy; several are ambiguous."""
    root = pathlib.Path(root); target = root / declared
    if target.is_file() and not target.is_symlink():
        return {'path': declared, 'candidates': [declared]}
    candidates = find_named(root, declared.split('/')[-1], limit_entries)
    return {'path': candidates[0] if len(candidates) == 1 else None, 'candidates': candidates}


def junit_summary(paths_and_bodies):
    """Totals from surefire XML; failed, errored and skipped cases are kept as counts and names."""
    totals = {'suites': 0, 'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
    failing = []
    for rel, body in paths_and_bodies:
        need(b'<!DOCTYPE' not in body and b'<!ENTITY' not in body, 'report declares a DTD or entity: ' + rel)
        root = ElementTree.fromstring(body)
        suites = [root] if root.tag == 'testsuite' else list(root.iter('testsuite'))
        need(suites, 'no testsuite element: ' + rel)
        for suite in suites:
            totals['suites'] += 1
            for key in ('tests', 'failures', 'errors', 'skipped'):
                totals[key] += int(suite.get(key, '0'))
            for case in suite.iter('testcase'):
                for kind in ('failure', 'error'):
                    if case.find(kind) is not None and len(failing) < 500:
                        failing.append({'suite': suite.get('name'), 'case': case.get('name'), 'kind': kind})
    totals['passed'] = totals['tests'] - totals['failures'] - totals['errors'] - totals['skipped']
    need(totals['passed'] >= 0, 'inconsistent report totals')
    totals['failingCases'] = failing
    return totals


def wrapper_image(text):
    """The image a generated dockcross wrapper runs by default."""
    names = re.findall(r'^DEFAULT_DOCKCROSS_IMAGE=([^\s#]+)\s*$', text, re.M)
    need(len(names) == 1, 'wrapper names exactly one default image')
    name = names[0].strip('"\'')
    need(re.fullmatch('[a-z0-9./-]+(:[A-Za-z0-9._-]+)?', name) is not None, 'wrapper image name')
    return name


def classify_outputs(rows):
    """Required outputs must exist; publisher equality is recorded, never required."""
    missing = [r['path'] for r in rows if r['required'] and not r['present']]
    return {'requiredOutputsPresent': not missing, 'missingRequiredOutputs': missing,
            'publisherByteEqualOutputs': sorted(r['path'] for r in rows if r.get('publisherByteEqual')),
            'publisherByteDifferentOutputs': sorted(r['path'] for r in rows if r['present'] and not r.get('publisherByteEqual'))}


def facet_outcomes(stages, outputs, window):
    stopped = [s['name'] for s in stages if s['stopReason'] == 'window-exhausted' and s['required']]
    controller = [s['name'] for s in stages if s['stopReason'] not in (None, 'window-exhausted')]
    required_ok = all(s['exitCode'] == 0 and s['stopReason'] is None for s in stages if s['required'])
    source_build = required_ok and not stopped and not controller and outputs['requiredOutputsPresent']
    return {
        'originalCommandsCompleted': required_ok and not stopped and not controller,
        'sourceBuildFacet': source_build,
        'measuredBudgetExhaustion': bool(stopped) and not controller,
        'exhaustedStages': stopped,
        'exhaustedOptionalStages': [s['name'] for s in stages if s['stopReason'] == 'window-exhausted' and not s['required']],
        'controllerStoppedStages': controller,
        'budgetAligned': window['budgetSeconds'] == 18000 and window['windowSeconds'] > 0,
        'publisherAttestationClaimed': False,
        'historicalByteEqualityRequired': False,
        'gateAComplete': False,
    }


# ---------------------------------------------------------------- runner context

def run_context(env):
    need(os.geteuid() == 0, 'controller runs as root on the hosted runner')
    need(env.get('GITHUB_ACTIONS') == 'true' and env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and env.get('RUNNER_ENVIRONMENT') == 'github-hosted', 'operator dispatch on a GitHub-hosted runner')
    need(env.get('GITHUB_REPOSITORY') == 'stsepelin/checktrail' and HEX40.fullmatch(env.get('GITHUB_SHA', '')), 'repository and head binding')
    for key in ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT'):
        need(re.fullmatch('[0-9]+', env.get(key, '')), 'numeric ' + key)
    return {'run': env['GITHUB_RUN_ID'], 'attempt': env['GITHUB_RUN_ATTEMPT'], 'head': env['GITHUB_SHA']}


def work_root(ctx):
    return pathlib.Path('/opt') / ('checktrail-a09-' + ctx['run'] + '-' + ctx['attempt'])


def quick(argv, timeout=120, check=True, **kw):
    r = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, **kw)
    if check:
        need(r.returncode == 0, 'command failed: ' + ' '.join(argv[:3]) + ' exit ' + str(r.returncode))
    return r


def download(url, target, limit):
    request = urllib.request.Request(url, headers={'User-Agent': UA})
    n = 0
    with urllib.request.urlopen(request, timeout=120) as response, open(target, 'xb') as out:
        for block in iter(lambda: response.read(1 << 20), b''):
            n += len(block); need(n <= limit, 'download exceeds its bound')
            out.write(block)
    return n


def check_members(members, top):
    for member in members:
        safe_relative(member.name.rstrip('/'))
        need(member.name.rstrip('/') == top or member.name.startswith(top + '/'), 'archive member outside its top directory')
        need(not (member.isdev() or member.isfifo()), 'device member')
        if member.islnk():
            need(member.linkname.startswith(top + '/') and '..' not in member.linkname.split('/'), 'hard link outside the top directory')


def extract(archive, destination, top):
    """Extract a signature- or hash-verified archive below one declared top directory."""
    need(hasattr(tarfile, 'data_filter'), 'extraction filters required')
    with tarfile.open(archive, 'r:gz') as tar:
        check_members(tar.getmembers(), top)
        # The data filter also refuses absolute names and symbolic links that leave the destination.
        tar.extractall(destination, filter='data')
    root = pathlib.Path(destination) / top
    need(root.is_dir(), 'declared top directory missing')
    return str(root)


# ---------------------------------------------------------------- prepare

def prepare(args):
    ctx = run_context(os.environ)
    profiles = load_profiles(); profile = profiles['producers'][args.producer]
    started = float(pathlib.Path(args.started).read_text().strip())
    work = work_root(ctx); need(not os.path.lexists(work), 'fresh work root required')
    for sub in ('control', 'downloads', 'tools', 'pristine', 'copies', 'logs'):
        (work / sub).mkdir(parents=True, mode=0o755)
    work.chmod(0o755)
    key = (HERE / profiles['publisherKey']['file']).read_text()
    raw_key = dearmor(key)
    need(primary_fingerprint(raw_key) == profiles['publisherKey']['primaryFingerprint'], 'committed key is not the pinned publisher key')
    keyring = work / 'control' / 'publisher.gpg'; keyring.write_bytes(raw_key)
    inputs = []; roots = {}
    for name in profile['tools']:
        tool = profiles['tools'][name]
        archive = work / 'downloads' / (name + '.download')
        n = download(tool['url'], archive, profiles['budget']['downloadBytes'])
        identity = file_identity(archive)
        need(identity == {'bytes': tool['bytes'], 'sha256': tool['sha256']}, 'tool pin differs: ' + name)
        row = {'name': name, 'url': tool['url'], **identity}
        if tool['kind'] == 'jdk':
            sig = work / 'downloads' / (name + '.sig')
            download(tool['signatureUrl'], sig, 65536)
            need(file_identity(sig)['sha256'] == tool['signatureSha256'], 'signature pin differs: ' + name)
            r = quick(['gpgv', '--status-fd', '1', '--keyring', str(keyring), str(sig), str(archive)], check=False)
            row['signature'] = parse_gpgv(r.stdout.decode('utf-8', 'replace'), r.returncode, profiles['publisherKey']['primaryFingerprint'])
        destination = work / 'tools' / name; destination.mkdir(mode=0o755)
        if tool['kind'] == 'script':
            installed = destination / tool['installAs']; installed.parent.mkdir(parents=True)
            shutil.copyfile(archive, installed); installed.chmod(0o755); roots[name] = str(destination)
        else:
            roots[name] = extract(archive, destination, tool['topDirectory'])
        inputs.append(row)
    source = profile['source']; pristine = work / 'pristine' / 'source'; pristine.mkdir()
    git = ['git', '-C', str(pristine)]
    quick(git + ['init', '-q']); quick(git + ['config', 'advice.detachedHead', 'false'])
    quick(git + ['fetch', '-q', '--depth', '1', '--no-tags', source['repository'] + '.git', source['commit']], timeout=1200)
    quick(git + ['fetch', '-q', '--depth', '1', '--no-tags', source['repository'] + '.git', 'refs/tags/' + source['tag'] + ':refs/tags/' + source['tag']], timeout=1200)
    quick(git + ['checkout', '-q', '--detach', source['commit']], timeout=600)
    observed = {
        'head': quick(git + ['rev-parse', 'HEAD']).stdout.decode().strip(),
        'tree': quick(git + ['rev-parse', 'HEAD^{tree}']).stdout.decode().strip(),
        'tagObject': quick(git + ['rev-parse', 'refs/tags/' + source['tag']]).stdout.decode().strip(),
        'tagCommit': quick(git + ['rev-parse', 'refs/tags/' + source['tag'] + '^{commit}']).stdout.decode().strip(),
        'tagType': quick(git + ['cat-file', '-t', 'refs/tags/' + source['tag']]).stdout.decode().strip(),
        'status': quick(git + ['status', '--porcelain']).stdout.decode(),
    }
    need(observed == {'head': source['commit'], 'tree': source['tree'], 'tagObject': source['tagObject'], 'tagCommit': source['commit'], 'tagType': 'tag', 'status': ''}, 'source identity differs from its pins')
    quick(['useradd', '--home-dir', str(work / 'home'), '--create-home', '--shell', '/bin/bash', '--user-group', BUILD_USER])
    if profile['dockerGroup']:
        quick(['usermod', '-aG', 'docker', BUILD_USER])
    account = pwd.getpwnam(BUILD_USER)
    for sub in ('copies', 'logs'):
        os.chown(work / sub, account.pw_uid, account.pw_gid)
    need(not [r for r in process_rows() if r['uid'] == account.pw_uid], 'new build user already has processes')
    host = host_facts(profile)
    marker = {'producer': args.producer, 'runId': ctx['run'], 'attempt': ctx['attempt'], 'head': ctx['head'],
              'work': str(work), 'buildUser': BUILD_USER, 'buildUid': account.pw_uid, 'buildGid': account.pw_gid,
              'dockerGid': grp.getgrnam('docker').gr_gid if profile['dockerGroup'] else None,
              'startedEpoch': started, 'preparedEpoch': time.time(), 'inputs': inputs, 'toolRoots': roots,
              'source': observed, 'host': host, 'baselineContainers': containers() if shutil.which('docker') else []}
    write_json(work / 'control' / 'OWNERSHIP.json', marker)
    print(json.dumps({'prepared': args.producer, 'preparationSeconds': round(marker['preparedEpoch'] - started, 1)}))


def host_facts(profile):
    def text(argv):
        r = quick(argv, check=False)
        return r.stdout.decode('utf-8', 'replace').strip()[:4000] if r.returncode == 0 else None
    usage = shutil.disk_usage('/')
    facts = {'osRelease': pathlib.Path('/etc/os-release').read_text()[:4000], 'kernel': os.uname().release,
             'machine': os.uname().machine, 'cpus': os.cpu_count(), 'rootFreeBytes': usage.free,
             'memTotalKiB': int(re.search(r'MemTotal:\s+(\d+)', pathlib.Path('/proc/meminfo').read_text()).group(1)),
             'git': text(['git', '--version']), 'make': text(['make', '--version']), 'script': text(['script', '--version']),
             'wget': text(['wget', '--version']), 'gpgv': text(['gpgv', '--version']),
             'imageOS': os.environ.get('ImageOS'), 'imageVersion': os.environ.get('ImageVersion')}
    if profile['dockerGroup']:
        facts['docker'] = text(['docker', 'version', '--format', '{{json .}}'])
    return facts


# ---------------------------------------------------------------- processes and containers

def process_rows():
    r = quick(['/bin/ps', '-axo', 'pid=,uid=,pgid=,stat='], timeout=10)
    rows = []
    for line in r.stdout.decode().splitlines():
        f = line.split()
        if len(f) == 4:
            rows.append({'pid': int(f[0]), 'uid': int(f[1]), 'pgid': int(f[2]), 'state': f[3]})
    return rows


def reap_build_user(uid, seconds=10):
    """The build user is created by this job, so every process it owns is this job's."""
    killed = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        live = [r for r in process_rows() if r['uid'] == uid and not r['state'].startswith('Z')]
        if not live:
            return {'killed': killed, 'remaining': 0}
        for r in live:
            try:
                os.kill(r['pid'], signal.SIGKILL); killed.append(r['pid'])
            except ProcessLookupError:
                pass
        time.sleep(0.2)
    return {'killed': killed, 'remaining': len([r for r in process_rows() if r['uid'] == uid and not r['state'].startswith('Z')])}


def remove_owned_temporary(uid, roots=('/tmp', '/var/tmp', '/dev/shm')):
    removed = []
    for root in roots:
        for entry in sorted(pathlib.Path(root).iterdir()) if os.path.isdir(root) else []:
            if entry.lstat().st_uid == uid:
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
                removed.append(str(entry))
    return {'removed': len(removed), 'remaining': [str(e) for r in roots if os.path.isdir(r) for e in pathlib.Path(r).iterdir() if e.lstat().st_uid == uid]}


def containers():
    r = quick(['docker', 'ps', '-aq', '--no-trunc'], timeout=60)
    return sorted(r.stdout.decode().split())


def remove_new_containers(baseline):
    created = [c for c in containers() if c not in baseline]
    for c in created:
        quick(['docker', 'rm', '-f', c], timeout=120, check=False)
    return {'created': created, 'remaining': [c for c in containers() if c not in baseline]}


# ---------------------------------------------------------------- observe

def run_stage(common, marker, stage, argv, cwd, env, deadline, logs, budget, extra_groups=None, identity=None, reap=None):
    out = logs / (stage + '.stdout'); err = logs / (stage + '.stderr')
    row = {'name': stage, 'argv': argv, 'cwd': str(pathlib.Path(cwd).relative_to(marker['work'])), 'started': False,
           'exitCode': None, 'stopReason': None}
    if time.monotonic() >= deadline:
        row['stopReason'] = 'window-exhausted'; row['startedAt'] = None
        return row
    start = time.time(); mono = time.monotonic()
    with open(out, 'xb') as so, open(err, 'xb') as se:
        account = {'user': marker['buildUid'], 'group': marker['buildGid'], 'extra_groups': list(extra_groups or [])} if identity is None else identity
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=so, stderr=se, start_new_session=True, **account)
        row['started'] = True
        while p.poll() is None:
            if time.monotonic() >= deadline:
                row['stopReason'] = 'window-exhausted'; break
            if out.stat().st_size > budget['logBytesPerStream'] or err.stat().st_size > budget['logBytesPerStream']:
                row['stopReason'] = 'log-bound'; break
            time.sleep(1)
        row['cutoffAt'] = utc(time.time()) if row['stopReason'] else None
        row['ownedProcessCleanup'] = common.cleanup_owned(p, {marker['buildUid']}, seconds=30)
    row['exitCode'] = p.returncode
    row['reapedBuildUser'] = (reap or reap_build_user)(marker['buildUid'])
    if marker.get('dockerGid') is not None:
        row['containers'] = remove_new_containers(marker['baselineContainers'])
    row.update(startedAt=utc(start), finishedAt=utc(time.time()), elapsedSeconds=round(time.monotonic() - mono, 3),
               stdout=file_identity(out), stderr=file_identity(err))
    return row


def make_copy(marker, name):
    copy = pathlib.Path(marker['work']) / 'copies' / name
    need(not copy.exists(), 'stage copy exists')
    quick(['cp', '-a', str(pathlib.Path(marker['work']) / 'pristine' / 'source'), str(copy)], timeout=900)
    quick(['chown', '-R', '%d:%d' % (marker['buildUid'], marker['buildGid']), str(copy)], timeout=900)
    return copy


def observe(args):
    ctx = run_context(os.environ); common = load_common()
    profiles = load_profiles(); budget = profiles['budget']
    work = work_root(ctx); marker = json.loads((work / 'control' / 'OWNERSHIP.json').read_text())
    need(marker['producer'] == args.producer and marker['runId'] == ctx['run'] and marker['attempt'] == ctx['attempt'] and marker['head'] == ctx['head'], 'ownership marker differs')
    profile = profiles['producers'][args.producer]
    window = window_seconds(budget, marker['startedEpoch'], time.time())
    deadline = time.monotonic() + window['windowSeconds']
    window['windowStartedAt'] = utc(time.time()); window['windowEndsAt'] = utc(time.time() + window['windowSeconds'])
    write_json(work / 'control' / 'WINDOW.json', window)
    logs = work / 'logs'; home = work / 'home'; stages = []; copies = {}; headers = []
    try:
        run_profile(common, marker, profile, args.producer, deadline, logs, home, budget, stages, copies, headers)
    finally:
        write_json(work / 'control' / 'OBSERVATION.json', {'window': window, 'stages': stages, 'copies': copies, 'headers': headers})
    print(json.dumps({'stages': [(s['name'], s['exitCode'], s['stopReason']) for s in stages]}))


def run_profile(common, marker, profile, producer, deadline, logs, home, budget, stages, copies, headers):
    """Append each stage row as it completes, so a later failure keeps the earlier rows."""
    copy = None
    groups = [marker['dockerGid']] if marker.get('dockerGid') is not None else []
    for stage in profile['stages']:
        if stage['copy'] == 'fresh':
            copy = make_copy(marker, stage['name'])
        copies[stage['name']] = copy.name
        env = build_environment(profile, stage, marker['toolRoots'], home)
        row = run_stage(common, marker, stage['name'], stage['argv'], copy / stage['cwd'], env, deadline, logs, budget, groups)
        row['required'] = stage['required']; row['copy'] = copy.name; stages.append(row)
        if row['stopReason'] == 'window-exhausted':
            break
        if stage['required'] and row['exitCode'] != 0 and any(s['copy'] == 'same' for s in profile['stages'][len(stages):]):
            break
    if producer != 'jline-native':
        return
    reason = None
    if stages[-1]['exitCode'] != 0 or stages[-1]['stopReason'] is not None:
        reason = 'download-includes did not complete'
    else:
        for h in profile['headers']:
            path = copy / h['path']
            found = file_identity(path) if path.is_file() and not path.is_symlink() else None
            headers.append({'path': h['path'], 'observed': found, 'matchesPin': found == {'bytes': h['bytes'], 'sha256': h['sha256']}})
        if not all(h['matchesPin'] for h in headers):
            reason = 'JNI header differs from its jdk-11+28 pin'
    if reason:
        stages += not_run_targets(profile, reason)
    else:
        stages += native_targets(common, marker, profile, copy, deadline, logs, budget, groups, home, copies)


def not_run_targets(profile, reason):
    """Every selected target stays a required row, so an unrun target cannot read as complete."""
    return [{'name': 'target-' + t, 'target': t, 'started': False, 'exitCode': None, 'stopReason': None, 'required': True, 'notRunReason': reason}
            for image in profile['images'] for t in image['targets']]


def native_targets(common, marker, profile, copy, deadline, logs, budget, groups, home, copies):
    rows = []
    env = build_environment(profile, {}, marker['toolRoots'], home)
    for image in profile['images']:
        if time.monotonic() >= deadline:
            for target in image['targets']:
                rows.append({'name': 'target-' + target, 'target': target, 'started': False, 'exitCode': None, 'stopReason': 'window-exhausted', 'required': True})
            continue
        pull = run_stage(common, marker, 'pull-' + image['variable'], ['docker', 'pull', image['reference']], copy / 'native', env, deadline, logs, budget, groups)
        pull['required'] = False; pull['image'] = image['reference']; rows.append(pull)
        inspect = quick(['docker', 'image', 'inspect', '--format', '{{json .RepoDigests}} {{.Id}}', image['reference']], check=False)
        pull['imageId'] = inspect.stdout.decode().strip() if inspect.returncode == 0 else None
        pull['digestPresent'] = inspect.returncode == 0 and image['reference'] in inspect.stdout.decode()
        tags = []
        if pull['digestPresent'] and image.get('wrapper'):
            gen = run_stage(common, marker, 'wrapper-' + image['variable'], ['make', image['wrapper']], copy / 'native', env, deadline, logs, budget, groups)
            gen['required'] = False; rows.append(gen)
            wrapper = copy / 'native' / image['wrapper']
            if gen['exitCode'] == 0 and wrapper.is_file() and not wrapper.is_symlink():
                name = wrapper_image(wrapper.read_text(errors='replace'))
                registry = quick(['docker', 'buildx', 'imagetools', 'inspect', '--format', '{{json .Manifest.Digest}}', name], timeout=120, check=False)
                quick(['docker', 'tag', image['reference'], name])
                tags.append(name)
                gen['wrapperImage'] = {'name': name, 'boundToDeclaredDigest': image['reference'],
                                       'registryDigestOfName': registry.stdout.decode().strip().strip('"') if registry.returncode == 0 else None}
        for target in image['targets']:
            if not pull['digestPresent']:
                rows.append({'name': 'target-' + target, 'target': target, 'started': False, 'exitCode': None, 'stopReason': None, 'required': True, 'notRunReason': 'declared image unavailable'})
                continue
            row = run_stage(common, marker, 'target-' + target, ['script', '-qefc', 'make ' + target, '/dev/null'], copy / 'native', env, deadline, logs, budget, groups)
            row['required'] = True; row['target'] = target; rows.append(row)
        for name in tags + [image['reference']]:
            quick(['docker', 'image', 'rm', '-f', name], timeout=300, check=False)
        copies.update({r['name']: copy.name for r in rows})
    return rows


# ---------------------------------------------------------------- finalize

def finalize(args):
    ctx = run_context(os.environ)
    profiles = load_profiles(); budget = profiles['budget']; profile = profiles['producers'][args.producer]
    work = work_root(ctx); marker = json.loads((work / 'control' / 'OWNERSHIP.json').read_text())
    need(marker['producer'] == args.producer, 'ownership marker differs')
    capture = pathlib.Path(args.capture); need(not os.path.lexists(capture), 'fresh capture directory'); capture.mkdir(mode=0o755)
    observation_path = work / 'control' / 'OBSERVATION.json'
    observation = json.loads(observation_path.read_text()) if observation_path.exists() else {'stages': [], 'copies': {}, 'window': None, 'headers': []}
    stages = observation['stages']; copies = observation['copies']
    total = [0, 0]

    def keep(source, relative):
        size = source.stat().st_size
        total[0] += size; total[1] += 1
        need(total[0] <= budget['captureBytes'] and total[1] <= budget['captureFiles'], 'capture bound')
        target = capture / 'files' / relative; target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target); target.chmod(0o644)

    for log in sorted((work / 'logs').iterdir()):
        need(log.is_file() and not log.is_symlink(), 'log is a regular file')
        keep(log, 'logs/' + log.name)
    outputs = []
    for o in profile['outputs']:
        stage = o.get('stage') or ('target-' + o['target'] if 'target' in o else profile['stages'][-1]['name'])
        copy_name = copies.get(stage)
        located = locate_output(work / 'copies' / copy_name, o['path'], budget['walkEntries']) if copy_name else {'path': None, 'candidates': []}
        present = located['path'] is not None
        path = work / 'copies' / copy_name / located['path'] if present else None
        row = {'path': o['path'], 'stage': stage, 'required': o['required'], 'present': present,
               'foundAt': located['path'], 'foundAtDeclaredPath': located['path'] == o['path'], 'candidates': located['candidates']}
        if present:
            row.update(file_identity(path))
            row['publisherByteEqual'] = row['sha256'] == o['publishedSha256'] and row['bytes'] == o.get('publishedBytes', row['bytes'])
            keep(path, 'outputs/' + copy_name + '/' + o['path'])
        outputs.append(row)
    found_elsewhere = []
    for copy_name in sorted(set(copies.values())):
        root = work / 'copies' / copy_name
        for rel in match_globs(root, profile['captureGlobs'] + profile['testReportGlobs'], budget['walkEntries']):
            keep(root / rel, 'captured/' + copy_name + '/' + rel)
        names = set(profile.get('outputSearchNames', []))
        if names:
            for folder, dirs, files in os.walk(root, followlinks=False):
                for name in files:
                    if name in names:
                        full = pathlib.Path(folder) / name
                        found_elsewhere.append({'copy': copy_name, 'path': full.relative_to(root).as_posix(), **file_identity(full)})
    tests = []
    for stage in profile['stages']:
        if stage.get('testReports') and stage['name'] in copies:
            root = work / 'copies' / copies[stage['name']]
            reports = match_globs(root, profile['testReportGlobs'], budget['walkEntries'])
            tests.append({'stage': stage['name'], 'reports': len(reports),
                          'summary': junit_summary([(r, (root / r).read_bytes()) for r in reports]) if reports else None,
                          'emptyIsNotPassing': True})
    observed_tools = []
    for t in profile.get('observedToolIdentities', []):
        hits = find_named(work / t['under'], t['name'], budget['walkEntries']) if (work / t['under']).is_dir() else []
        rows = [{'path': (pathlib.Path(t['under']) / h).as_posix(), **file_identity(work / t['under'] / h)} for h in hits]
        observed_tools.append({'role': t['role'], 'matches': rows, 'equalsPin': bool(rows) and all(r['sha256'] == t['sha256'] for r in rows)})
    summary = classify_outputs(outputs)
    window = observation['window']
    result = {'schemaVersion': 1, 'workPackage': 'A09', 'producer': args.producer, 'row': profile['row'],
              'runId': ctx['run'], 'attempt': ctx['attempt'], 'head': ctx['head'],
              'originalRecipe': profile['originalRecipe'], 'deviations': profile['deviations'],
              'selectionNotes': profile['selectionNotes'], 'inputs': marker['inputs'], 'source': marker['source'],
              'host': marker['host'], 'window': window, 'stages': stages, 'headers': observation['headers'],
              'outputs': outputs, 'outputSummary': summary, 'outputsFoundByName': found_elsewhere,
              'testOutcomes': tests, 'observedToolIdentities': observed_tools,
              'facetOutcomes': facet_outcomes(stages, summary, window) if window else {'originalCommandsCompleted': False, 'sourceBuildFacet': False, 'measuredBudgetExhaustion': False, 'reason': 'no observation window was opened'},
              'finalizedAt': utc(time.time()), 'captureFiles': total[1], 'captureBytes': total[0],
              'sandboxClaimed': False}
    write_json(capture / 'RESULT.json', result)
    print(json.dumps({'facetOutcomes': result['facetOutcomes'], 'outputs': summary}))


# ---------------------------------------------------------------- cleanup

def cleanup(args):
    ctx = run_context(os.environ)
    work = work_root(ctx); capture = pathlib.Path(args.capture)
    record = {'work': str(work), 'workExisted': os.path.lexists(work)}
    if record['workExisted']:
        marker = json.loads((work / 'control' / 'OWNERSHIP.json').read_text())
        need(marker['runId'] == ctx['run'] and marker['attempt'] == ctx['attempt'] and marker['head'] == ctx['head'], 'foreign work root')
        record['reapedBuildUser'] = reap_build_user(marker['buildUid'])
        if marker.get('dockerGid') is not None:
            record['containers'] = remove_new_containers(marker['baselineContainers'])
            profile = load_profiles()['producers'][marker['producer']]
            for image in profile['images']:
                quick(['docker', 'image', 'rm', '-f', image['reference']], timeout=300, check=False)
            record['declaredImagesAbsent'] = all(quick(['docker', 'image', 'inspect', i['reference']], check=False).returncode != 0 for i in profile['images'])
        record['temporaryEntriesRemoved'] = remove_owned_temporary(marker['buildUid'])
        quick(['userdel', BUILD_USER], check=False)
        shutil.rmtree(work)
    else:
        try:
            pwd.getpwnam(BUILD_USER)
            quick(['userdel', BUILD_USER], check=False)
        except KeyError:
            pass
    try:
        pwd.getpwnam(BUILD_USER); user_absent = False
    except KeyError:
        user_absent = True
    record.update(workAbsent=not os.path.lexists(work), buildUserAbsent=user_absent, cleanedAt=utc(time.time()))
    record['complete'] = record['workAbsent'] and record['buildUserAbsent'] and record.get('reapedBuildUser', {'remaining': 0})['remaining'] == 0 \
        and not record.get('temporaryEntriesRemoved', {'remaining': []})['remaining'] \
        and not record.get('containers', {'remaining': []})['remaining'] and record.get('declaredImagesAbsent', True)
    if capture.is_dir():
        write_json(capture / 'CLEANUP.json', record)
    print(json.dumps(record))
    need(record['complete'], 'cleanup incomplete; receipt retained')


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'observe', 'finalize', 'cleanup'):
        p = sub.add_parser(name)
        p.add_argument('--producer', choices=PRODUCERS, required=name != 'cleanup')
        if name == 'prepare':
            p.add_argument('--started', required=True)
        if name in ('finalize', 'cleanup'):
            p.add_argument('--capture', required=True)
    args = parser.parse_args(argv)
    try:
        {'prepare': prepare, 'observe': observe, 'finalize': finalize, 'cleanup': cleanup}[args.command](args)
    except Refusal as error:
        print('refused: ' + str(error), file=sys.stderr)
        return 3
    return 0


if __name__ == '__main__':
    sys.exit(main())
