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
import argparse, fnmatch, hashlib, importlib.util, json, os, pathlib, pwd, grp, re, selectors, shlex, shutil, signal, stat, subprocess, sys, tarfile, time, urllib.request
import xml.etree.ElementTree as ElementTree
from base64 import b64decode

HERE = pathlib.Path(__file__).resolve().parent
BUILD_USER = 'ct-a09-build'
PRODUCERS = ('scala-asm', 'jline', 'jline-native', 'scala')
SAFE_ENV = {'TRAVIS', 'ADOPTOPENJDK', 'SCALA_VER_BASE', 'SCALA_VER_SUFFIX', 'OCI_EXE'}
# Only the JLine native profile selects a container engine, and only Docker holds
# the digest-bound images its dockcross wrappers must run.
ENGINE_ENV = {'jline-native': {'OCI_EXE': 'docker'}}
UA = 'checktrail-a09-carrier'
# Only the stage copies are the build user's. Logs, control files and downloads stay the
# controller's, so the build cannot rename, replace or remove the evidence of its own run.
BUILD_OWNED_DIRECTORIES = ('copies',)
# How long a stage's output is read after its teardown before a still-open stream counts as a surviving writer.
OUTPUT_DRAIN_SECONDS = 10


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
    need(0 < budget['logKeepBytes'] <= budget['logBytesPerStream'], 'kept log prefix within the stream bound')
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
        engine = {k: v for k, v in producer.get('environment', {}).items() if k == 'OCI_EXE'}
        need(engine == ENGINE_ENV.get(name, {}), 'container engine selection is jline-native OCI_EXE=docker only: ' + name)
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
            for i in producer['images']:
                dockcross = i['reference'].startswith('dockcross/')
                need(dockcross == bool(i.get('wrapper')), 'a dockcross image runs through its generated wrapper, and only a dockcross image has one: ' + i['variable'])
                need(not dockcross or HEX64.fullmatch(i.get('wrapperSha256', '')), 'every dockcross wrapper is pinned to its reviewed bytes')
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


def copy_root(work, name):
    """The build copy, only if neither it nor `copies/` has been replaced by a link.

    The build user owns `copies/`, so it could swap its copy for a link to
    anything; such a copy is not read at all."""
    parent = pathlib.Path(work) / 'copies'; root = parent / safe_relative(name)
    if '/' in name or parent.is_symlink() or not parent.is_dir() or root.is_symlink() or not root.is_dir():
        return None
    return root


def contained_regular(root, relative):
    """A regular file under root reached without any symbolic link on its path."""
    root = pathlib.Path(root); current = root
    if root.is_symlink():
        return False
    for part in safe_relative(relative).split('/'):
        current = current / part
        if current.is_symlink():
            return False
    return current.is_file() and current.resolve().is_relative_to(root.resolve())


def locate_output(root, declared, limit_entries, exact=False):
    """The declared path, or else the single same-named file in the copy; several are ambiguous.

    An exact output, such as a native library whose prebuilt copy is checked in, is
    accepted only at its declared path."""
    if contained_regular(root, declared):
        return {'path': declared, 'candidates': [declared]}
    if exact:
        return {'path': None, 'candidates': []}
    candidates = [c for c in find_named(root, declared.split('/')[-1], limit_entries) if contained_regular(root, c)]
    return {'path': candidates[0] if len(candidates) == 1 else None, 'candidates': candidates}


def bounded_reports(root, reports, budget):
    """Parse reports one at a time within per-file and aggregate bounds.

    A report that does not parse, such as one cut short when its test stage was
    stopped, is listed and leaves the summary incomplete; it never discards the run."""
    bodies = []; total = 0; skipped = []; unparsed = []
    for rel in reports:
        size = (pathlib.Path(root) / rel).stat().st_size
        if size > budget['reportBytes'] or total + size > budget['reportTotalBytes']:
            skipped.append(rel); continue
        total += size; body = (pathlib.Path(root) / rel).read_bytes()
        try:
            junit_summary([(rel, body)])
        except (ElementTree.ParseError, Refusal, ValueError) as error:
            unparsed.append({'report': rel, 'error': type(error).__name__}); continue
        bodies.append((rel, body))
    return {'summary': junit_summary(bodies) if bodies else None, 'reportsOverBound': skipped,
            'reportsUnparsed': unparsed, 'summaryComplete': not skipped and not unparsed and bool(bodies)}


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


def wrapper_engine(text, env, which):
    """The container engine a generated dockcross wrapper will run.

    A preset OCI_EXE wins only when the wrapper honors it; otherwise the wrapper
    takes the first engine of its own search order that is on PATH."""
    honors = re.search(r'^if \[ -z "\$OCI_EXE" \]; then$', text, re.M) is not None
    if honors and env.get('OCI_EXE'):
        return env['OCI_EXE']
    for engine in re.findall(r'^\s*(?:el)?if which (podman|docker) >/dev/null', text, re.M):
        if which(engine):
            return engine
    return None


def wrapper_blocked(body, pin, env, which):
    """Run a wrapper target only for the reviewed wrapper bytes and only with Docker.

    The engine selection is read from wrapper text, so it is trusted only for the
    exact wrapper each pinned image generated when it was reviewed."""
    if sha256_bytes(body) != pin:
        return 'wrapper differs from its reviewed bytes'
    return engine_blocked(wrapper_engine(body.decode('utf-8', 'replace'), env, which))


def engine_blocked(engine):
    """Refuse a wrapper target unless it will run Docker, where the digest-bound image is."""
    return None if engine == 'docker' else 'wrapper would run ' + str(engine) + ', not Docker, which holds the digest-bound image'


def wrapper_image(text):
    """The image a generated dockcross wrapper runs by default."""
    names = re.findall(r'^DEFAULT_DOCKCROSS_IMAGE=([^\s#]+)\s*$', text, re.M)
    need(len(names) == 1, 'wrapper names exactly one default image')
    name = names[0].strip('"\'')
    need(re.fullmatch('[a-z0-9./-]+(:[A-Za-z0-9._-]+)?', name) is not None, 'wrapper image name')
    return name


def classify_outputs(rows):
    """Required outputs must exist, be nonempty and be retained in the capture;
    publisher equality is recorded, never required."""
    missing = [r['path'] for r in rows if r['required'] and not (r['present'] and r.get('bytes', 0) > 0 and r.get('retained'))]
    return {'requiredOutputsPresent': not missing, 'missingRequiredOutputs': missing,
            'publisherByteEqualOutputs': sorted(r['path'] for r in rows if r.get('publisherByteEqual')),
            'publisherByteDifferentOutputs': sorted(r['path'] for r in rows if r['present'] and not r.get('publisherByteEqual'))}


def output_creditable(output, stage_row):
    """A native library counts only when its target ran after its checked-in copy was removed."""
    if 'target' not in output:
        return True
    return bool(stage_row and stage_row.get('started') and output['path'] in stage_row.get('prebuiltRemovedBeforeRun', []))


def expected_required(profile):
    names = [s['name'] for s in profile['stages'] if s['required']]
    if 'images' in profile:
        names += ['target-' + t for image in profile['images'] for t in image['targets']]
    return names


def confirmed_make_cutoff(row):
    proof = row.get('makeCutoff', {})
    if not isinstance(proof, dict):
        return False
    argv = proof.get('argv')
    if not isinstance(argv, list) or not all(isinstance(arg, str) for arg in argv):
        return False
    times = [proof.get(k) for k in ('liveBeforeMonotonic', 'deadlineMonotonic', 'liveAfterMonotonic')]
    return (proof.get('state') == 'active-at-deadline' and proof.get('executable') == '/usr/bin/make'
            and all(type(proof.get(k)) == int and proof[k] > 0 for k in ('wrapperPid', 'makePid', 'startTicks'))
            and proof['makePid'] != proof['wrapperPid'] and type(proof.get('buildUid')) == int and proof['buildUid'] >= 0
            and argv[:1] == ['make'] and argv[-1] == row['name'][len('target-'):]
            and row.get('argv') == ['script', '-qefc', shlex.join(['exec'] + argv), '/dev/null']
            and all(type(t) in (float, int) for t in times) and times[0] < times[1] <= times[2])


def facet_outcomes(stages, outputs, window, expected):
    """Completion needs a successful row for every expected required stage.

    Exhaustion is only a required original command that was running when the
    window ended; a stage the window prevented from starting is not one."""
    stopped = [s['name'] for s in stages if s['stopReason'] == 'window-exhausted' and s['required'] and s['started']
               and (not s['name'].startswith('target-') or confirmed_make_cutoff(s))]
    # A late observation on an optional stage leaves only that stage's outcome
    # inconclusive; on a required stage it credits neither completion nor exhaustion.
    inconclusive = [s['name'] for s in stages if s['stopReason'] == 'late-observation' and not s['required']]
    controller = [s['name'] for s in stages if s['stopReason'] not in (None, 'window-exhausted') and s['name'] not in inconclusive]
    # Without proven teardown neither completion nor a cutoff is credited.
    unisolated = [s['name'] for s in stages if s.get('teardownIncomplete')]
    rows = {s['name']: s for s in stages}
    required_ok = bool(expected) and all(n in rows and rows[n]['exitCode'] == 0 and rows[n]['stopReason'] is None for n in expected)
    source_build = required_ok and not stopped and not controller and not unisolated and outputs['requiredOutputsPresent']
    return {
        'originalCommandsCompleted': required_ok and not stopped and not controller and not unisolated,
        'sourceBuildFacet': source_build,
        'measuredBudgetExhaustion': bool(stopped) and not controller and not unisolated,
        'teardownIncompleteStages': unisolated,
        'exhaustedStages': stopped,
        'unstartedAtWindowEnd': [s['name'] for s in stages if s['stopReason'] == 'window-exhausted' and not s['started']],
        'missingExpectedStages': [n for n in expected if n not in rows],
        'exhaustedOptionalStages': [s['name'] for s in stages if s['stopReason'] == 'window-exhausted' and not s['required']],
        'controllerStoppedStages': controller,
        'inconclusiveOptionalStages': inconclusive,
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
        (work / sub).mkdir(parents=True, mode=0o755); (work / sub).chmod(0o755)
    work.chmod(0o755)
    # Ownership is recorded from the first allocation, so cleanup can recover a failed preparation.
    marker = {'producer': args.producer, 'runId': ctx['run'], 'attempt': ctx['attempt'], 'head': ctx['head'],
              'work': str(work), 'buildUser': None, 'state': 'preparing'}
    write_json(work / 'control' / 'OWNERSHIP.json', marker)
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
    need_absent_user()
    marker['buildUser'] = BUILD_USER; write_json(work / 'control' / 'OWNERSHIP.json', marker)
    quick(['useradd', '--home-dir', str(work / 'home'), '--create-home', '--shell', '/bin/bash', '--user-group', BUILD_USER])
    if profile['dockerGroup']:
        quick(['usermod', '-aG', 'docker', BUILD_USER])
    account = pwd.getpwnam(BUILD_USER)
    for sub in BUILD_OWNED_DIRECTORIES:
        os.chown(work / sub, account.pw_uid, account.pw_gid)
    need(not [r for r in process_rows() if r['uid'] == account.pw_uid], 'new build user already has processes')
    host = host_facts(profile)
    marker.update({'state': 'prepared', 'buildUid': account.pw_uid, 'buildGid': account.pw_gid,
              'dockerGid': grp.getgrnam('docker').gr_gid if profile['dockerGroup'] else None,
              'startedEpoch': started, 'preparedEpoch': time.time(), 'inputs': inputs, 'toolRoots': roots,
              'source': observed, 'host': host, 'baselineContainers': containers() if shutil.which('docker') else []})
    write_json(work / 'control' / 'OWNERSHIP.json', marker)
    print(json.dumps({'prepared': args.producer, 'preparationSeconds': round(marker['preparedEpoch'] - started, 1)}))


def need_absent_user():
    try:
        pwd.getpwnam(BUILD_USER)
    except KeyError:
        return
    raise Refusal('build user already exists on this runner')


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

def deadline_outcome(still_running):
    """Only a command seen still running at the deadline was cut off by the budget.

    One first seen finished after the deadline may have exited before or after it,
    so it is neither a completion nor a measured exhaustion."""
    return 'window-exhausted' if still_running else 'late-observation'


def controller_directory(path):
    """Refuse a directory that anyone but the controller could add to, rename in or remove from."""
    info = os.lstat(path)
    need(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o022,
         'log directory is not controller-owned and closed to other writers: ' + str(path))


class StageOutput:
    """A stage's stdout and stderr, read by the controller from pipes it opened.

    The controller alone writes the logs, in a directory only it can change, so
    the build never holds a descriptor of a log file and cannot rename, replace
    or remove one. Each log keeps at most the per-stream bound; the bytes
    received are counted beyond it."""

    def __init__(self, logs, stage, bound):
        self.bound = bound; self.rows = {}; self.writers = {}; self.selector = selectors.DefaultSelector()
        self.paths = {name: logs / (stage + '.' + name) for name in ('stdout', 'stderr')}
        try:
            for name, path in self.paths.items():
                self.rows[name] = {'log': os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644),
                                   'received': 0, 'written': 0}
                read, self.writers[name] = os.pipe()
                os.set_blocking(read, False)
                self.selector.register(read, selectors.EVENT_READ, name)
        except BaseException:
            self.close(); raise

    def spawned(self):
        """The child holds its own copies of the write ends; the controller keeps none, so the streams end with their writers."""
        for fd in self.writers.values():
            os.close(fd)
        self.writers = {}

    def pump(self, timeout):
        for key, _ in self.selector.select(max(0.0, timeout)):
            try:
                chunk = os.read(key.fd, 1 << 16)
            except BlockingIOError:
                continue
            if not chunk:
                self.selector.unregister(key.fd); os.close(key.fd); continue
            row = self.rows[key.data]
            view = memoryview(chunk[:max(0, self.bound - row['written'])])
            row['written'] += len(view); row['received'] += len(chunk)
            while view:
                view = view[os.write(row['log'], view):]

    def open_streams(self):
        return len(self.selector.get_map())

    def over_bound(self):
        return any(row['received'] > self.bound for row in self.rows.values())

    def drain(self, seconds):
        """Read until every stream ends or the time runs out; return how many streams are still open."""
        until = time.monotonic() + seconds
        while self.open_streams() and time.monotonic() < until:
            self.pump(min(0.5, until - time.monotonic()))
        return self.open_streams()

    def close(self):
        self.spawned()
        for key in list(self.selector.get_map().values()):
            self.selector.unregister(key.fd); os.close(key.fd)
        self.selector.close()
        for row in self.rows.values():
            os.close(row['log'])
        self.rows = {name: {k: v for k, v in row.items() if k != 'log'} for name, row in self.rows.items()}


class PtyMakeCutoff:
    """Observe script's direct exec'd Make child. A pinned proc directory never follows PID reuse."""
    def __init__(self, command, uid, deadline):
        self.argv = shlex.split(command)[1:]  # The PTY shell runs "exec make ...".
        self.uid = uid
        self.fd = None
        self.record = {'argv': self.argv, 'deadlineMonotonic': deadline, 'state': 'unconfirmed'}

    def close(self):
        if self.fd is not None:
            os.close(self.fd)

    def sample(self, wrapper, deadline, clock):
        if self.record['state'] in ('active-at-deadline', 'exited-before-deadline'):
            return
        began = clock()
        after = began >= deadline
        try:
            if self.fd is None:
                if after or not os.path.samefile('/proc/%d/exe' % wrapper, '/usr/bin/script'):
                    return
                children = pathlib.Path('/proc/%d/task/%d/children' % (wrapper, wrapper)).read_text().split()
                if len(children) != 1:
                    return
                self.pid = int(children[0])
                self.fd = os.open('/proc/%d' % self.pid, os.O_RDONLY | os.O_DIRECTORY)
            proc = pathlib.Path('/proc/self/fd') / str(self.fd)
            try:
                fields = (proc / 'stat').read_bytes().rsplit(b') ', 1)[1].split()
            except (FileNotFoundError, ProcessLookupError):
                fields = []
            ended = clock()
            if not fields or fields[0] in (b'Z', b'X'):
                if 'liveBeforeMonotonic' in self.record:
                    self.record['exitObservedMonotonic'] = ended
                    self.record['state'] = 'exited-before-deadline' if ended < deadline else 'exit-time-unconfirmed'
                    if fields and fields[0] == b'Z':
                        self.record['makeExitCode'] = os.waitstatus_to_exitcode(int(fields[49]))
                return
            if (int(fields[1]) != wrapper or int(fields[3]) != self.pid or os.fstat(self.fd).st_uid != self.uid
                    or fields[0] not in (b'R', b'S', b'D') or not os.path.samefile(proc / 'exe', '/usr/bin/make')):
                return
            expected = b'\0'.join(os.fsencode(arg) for arg in self.argv) + b'\0'
            with (proc / 'cmdline').open('rb') as f:
                if f.read(len(expected) + 1) != expected:
                    return
            ended = clock()
            if ended < deadline:
                self.record.update(wrapperPid=wrapper, makePid=self.pid, buildUid=self.uid, executable='/usr/bin/make',
                                   startTicks=int(fields[19]), liveBeforeMonotonic=ended)
            elif after and 'liveBeforeMonotonic' in self.record:
                self.record.update(state='active-at-deadline', liveAfterMonotonic=began)
        except (OSError, ValueError, IndexError) as error:
            self.record['observationError'] = type(error).__name__


def run_stage(common, marker, stage, argv, cwd, env, deadline, logs, budget, extra_groups=None, identity=None, reap=None, clock=time.monotonic):
    row = {'name': stage, 'argv': argv, 'cwd': str(pathlib.Path(cwd).relative_to(marker['work'])), 'started': False,
           'exitCode': None, 'stopReason': None}
    if clock() >= deadline:
        row['stopReason'] = 'window-exhausted'; row['startedAt'] = None
        return row
    controller_directory(logs)
    output = StageOutput(logs, stage, budget['logBytesPerStream'])
    start = time.time(); mono = time.monotonic()
    make = (PtyMakeCutoff(argv[2], marker['buildUid'], deadline)
            if stage.startswith('target-') and argv[:2] == ['script', '-qefc'] and argv[2].startswith('exec make ') else None)
    try:
        account = {'user': marker['buildUid'], 'group': marker['buildGid'], 'extra_groups': list(extra_groups or [])} if identity is None else identity
        try:
            p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output.writers['stdout'],
                                 stderr=output.writers['stderr'], start_new_session=True, **account)
        finally:
            output.spawned()
        row['started'] = True
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                row['stopReason'] = deadline_outcome(p.poll() is None)
                break
            wait = min(1.0, remaining)
            if make:
                make.sample(p.pid, deadline, clock)
                # Resolve startup and the cutoff closely; keep the usual cadence during a long build.
                if time.monotonic() - mono < 0.25 or remaining <= 0.25:
                    wait = min(wait, 0.01)
                else:
                    wait = min(wait, remaining - 0.25)
            if output.open_streams():
                output.pump(wait); exited = p.poll() is not None
            else:
                try:
                    p.wait(timeout=wait); exited = True
                except subprocess.TimeoutExpired:
                    exited = False
            if exited:
                row['exitObservedInWindow'] = clock() < deadline
                if not row['exitObservedInWindow']:
                    row['stopReason'] = deadline_outcome(False)
                break
            if output.over_bound():
                row['stopReason'] = 'log-bound'; break
        if make and row['stopReason'] in ('window-exhausted', 'late-observation'):
            make.sample(p.pid, deadline, clock)
            make.record['wrapperRunningAtObservation'] = row['stopReason'] == 'window-exhausted'
            row['makeCutoff'] = make.record
            row['stopReason'] = 'window-exhausted' if confirmed_make_cutoff(row) else 'make-cutoff-unproven'
        row['cutoffAt'] = utc(time.time()) if row['stopReason'] else None

        def observe_cleanup(field, query, *args, **kwargs):
            # One failed query leaves this observation unknown. Still attempt the other cleanup operations.
            try:
                return query(*args, **kwargs)
            except (OSError, subprocess.SubprocessError, ValueError, Refusal, common.Refusal) as error:
                failure = {'operation': field, 'type': type(error).__name__}
                if isinstance(error, subprocess.TimeoutExpired):
                    failure.update(argv=error.cmd, timeoutSeconds=error.timeout)
                elif isinstance(error, OSError):
                    failure['errno'] = error.errno
                row.setdefault('teardownErrors', []).append(failure)
                return None

        row['ownedProcessCleanup'] = observe_cleanup('ownedProcessCleanup', common.cleanup_owned, p, {marker['buildUid']}, seconds=30)
        row['exitCode'] = p.returncode
        row['reapedBuildUser'] = observe_cleanup('reapedBuildUser', reap or reap_build_user, marker['buildUid'])
        if marker.get('dockerGid') is not None:
            row['containers'] = observe_cleanup('containers', remove_new_containers, marker['baselineContainers'])
        frame = observe_cleanup('groupAfterTeardown', common.owned_group_frame, p.pid)
        row['groupAfterTeardown'] = frame['members'] if frame is not None else None
        # A stream still open after teardown has a writer that the teardown left running.
        row['outputStreamsOpen'] = observe_cleanup('outputStreamsOpen', output.drain, OUTPUT_DRAIN_SECONDS)
    finally:
        if make:
            make.close()
        output.close()
    if row['stopReason'] is None and output.over_bound():
        row['stopReason'] = 'log-bound'
    if (row.get('teardownErrors') or not row['ownedProcessCleanup']['complete'] or row['reapedBuildUser']['remaining']
            or row.get('containers', {}).get('remaining') or row['groupAfterTeardown'] or row['outputStreamsOpen']):
        row['teardownIncomplete'] = True
        if row['stopReason'] is None:
            row['stopReason'] = 'teardown-incomplete'
    row.update(startedAt=utc(start), finishedAt=utc(time.time()), elapsedSeconds=round(time.monotonic() - mono, 3),
               stdout=file_identity(output.paths['stdout']), stderr=file_identity(output.paths['stderr']),
               receivedBytes={name: value['received'] for name, value in output.rows.items()})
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
        stop = stage_stop(row)
        if stop:
            if producer == 'jline-native':
                targets = [t for image in profile['images'] for t in image['targets']]
                stages += targets_after_stop(targets, row, stop)
            return
        if stage['required'] and row['exitCode'] != 0 and any(s['copy'] == 'same' for s in profile['stages'][len(stages):]):
            return
    if producer != 'jline-native':
        return
    reason = None
    if stages[-1]['exitCode'] != 0 or stages[-1]['stopReason'] is not None:
        reason = 'download-includes did not complete'
    else:
        for h in profile['headers']:
            path = copy / h['path']
            found = file_identity(path) if contained_regular(copy, h['path']) else None
            headers.append({'path': h['path'], 'observed': found, 'matchesPin': found == {'bytes': h['bytes'], 'sha256': h['sha256']}})
        if not all(h['matchesPin'] for h in headers):
            reason = 'JNI header differs from its jdk-11+28 pin'
    if reason:
        stages += not_run_targets([t for image in profile['images'] for t in image['targets']], reason)
    else:
        native_targets(common, marker, profile, copy, deadline, logs, budget, groups, home, copies, stages)


def remaining_targets(profile, image, after=None):
    """This image's targets (those after `after`, if given) and every later image's."""
    own = image['targets'][image['targets'].index(after) + 1:] if after else image['targets']
    return own + [t for later in profile['images'][profile['images'].index(image) + 1:] for t in later['targets']]


def not_run_targets(targets, reason, stop='not-run'):
    """Every selected target stays a required row, so an unrun target cannot read as complete.

    A target the controller did not run is a controller stop, so a later cutoff in the
    same run cannot make it a measured exhaustion; only the window's end is not."""
    return [{'name': 'target-' + t, 'target': t, 'started': False, 'exitCode': None, 'stopReason': stop, 'required': True, 'notRunReason': reason}
            for t in targets]


def stage_stop(row):
    # A primary cutoff (including log-bound) can coexist with a surviving process.
    if row.get('teardownIncomplete'):
        return 'teardown-incomplete'
    if row['stopReason'] in ('window-exhausted', 'make-cutoff-unproven', 'late-observation', 'teardown-incomplete'):
        return row['stopReason']
    return None


def targets_after_stop(targets, row, stop):
    return not_run_targets(targets, row['name'] + ': ' + stop,
                           'window-exhausted' if stop in ('window-exhausted', 'make-cutoff-unproven') else 'not-run')


def record_image(work, name):
    """Remember every image reference and tag this job created, for cleanup to prove absent."""
    path = pathlib.Path(work) / 'control' / 'IMAGES.json'
    names = json.loads(path.read_text()) if path.exists() else []
    if name not in names:
        write_json(path, names + [name])


def remove_prebuilt(copy, profile, target):
    """Delete the checked-in library a target must recreate, so only a new file counts."""
    removed = []
    for o in profile['outputs']:
        if o.get('target') == target and contained_regular(copy, o['path']):
            (copy / o['path']).unlink(); removed.append(o['path'])
    return removed


def native_targets(common, marker, profile, copy, deadline, logs, budget, groups, home, copies, stages):
    env = build_environment(profile, {}, marker['toolRoots'], home)
    for image in profile['images']:
        copies.update({'target-' + t: copy.name for t in image['targets']})
        if time.monotonic() >= deadline:
            stages += not_run_targets(image['targets'], 'the window ended before its image was pulled', 'window-exhausted')
            continue
        # Only references this job adds are recorded for removal; one already on the runner is left alone.
        before = image_names(); created = []
        if image['reference'] not in before:
            record_image(marker['work'], image['reference']); created.append(image['reference'])
        pull = run_stage(common, marker, 'pull-' + image['variable'], ['docker', 'pull', image['reference']], copy / 'native', env, deadline, logs, budget, groups)
        pull['required'] = False; pull['image'] = image['reference']; stages.append(pull)
        stop = stage_stop(pull)
        if stop:
            stages += targets_after_stop(remaining_targets(profile, image), pull, stop)
            return
        inspect = quick(['docker', 'image', 'inspect', '--format', '{{json .RepoDigests}} {{.Id}}', image['reference']], check=False)
        pull['imageId'] = inspect.stdout.decode().strip() if inspect.returncode == 0 else None
        pull['digestPresent'] = inspect.returncode == 0 and image['reference'] in inspect.stdout.decode()
        blocked = None if pull['digestPresent'] else 'declared image unavailable'
        if blocked is None and image.get('wrapper'):
            gen = run_stage(common, marker, 'wrapper-' + image['variable'], ['make', image['wrapper']], copy / 'native', env, deadline, logs, budget, groups)
            gen['required'] = False; stages.append(gen)
            stop = stage_stop(gen)
            if stop:
                stages += targets_after_stop(remaining_targets(profile, image), gen, stop)
                return
            blocked = 'wrapper image not bound to the declared digest'
            body = (copy / 'native' / image['wrapper']).read_bytes() if contained_regular(copy / 'native', image['wrapper']) else None
            if body is not None:
                gen['wrapperIdentity'] = {'bytes': len(body), 'sha256': sha256_bytes(body)}
            if body is not None and sha256_bytes(body) != image['wrapperSha256']:
                # Unreviewed wrapper bytes are neither parsed nor bound to an image.
                blocked = 'wrapper differs from its reviewed bytes'
            elif gen['exitCode'] == 0 and gen['stopReason'] is None and body is not None:
                try:
                    name = wrapper_image(body.decode('utf-8', 'replace'))
                except Refusal:
                    name = None; blocked = 'reviewed wrapper names no single image'
            else:
                name = None
            if blocked == 'wrapper image not bound to the declared digest' and body is not None and name:
                registry = quick(['docker', 'buildx', 'imagetools', 'inspect', '--format', '{{json .Manifest.Digest}}', name], timeout=120, check=False)
                if name in image_names():
                    tagged = subprocess.CompletedProcess([], 1)
                    gen['wrapperTagPreexisting'] = True
                else:
                    record_image(marker['work'], name); created.append(name)
                    tagged = quick(['docker', 'tag', image['reference'], name], check=False)
                gen['wrapperImage'] = {'name': name, 'boundToDeclaredDigest': image['reference'], 'tagExit': tagged.returncode,
                                       'registryDigestOfName': registry.stdout.decode().strip().strip('"') if registry.returncode == 0 else None}
                gen['wrapperEngine'] = wrapper_engine(body.decode('utf-8', 'replace'), env, lambda name: shutil.which(name, path=env['PATH']))
                if tagged.returncode == 0:
                    blocked = wrapper_blocked(body, image['wrapperSha256'], env, lambda name: shutil.which(name, path=env['PATH']))
        for target in image['targets']:
            if blocked:
                stages += not_run_targets([target], blocked)
                continue
            if target in ('win-x86', 'win-x86_64', 'win-arm64'):
                # Upstream builds the helper and objects in this checkout. Only Make is an original command.
                isolate = ('test ! -L target && if [ -d target/ducible ]; then '
                           'previous=$(mktemp -d target/ducible.previous.XXXXXXXX) && '
                           'mv target/ducible "$previous/"; fi')
                prep = run_stage(common, marker, 'prepare-ducible-' + target, ['/bin/sh', '-c', isolate],
                                 copy / 'native', env, deadline, logs, budget, groups)
                prep['required'] = False; stages.append(prep)
                stop = stage_stop(prep)
                if stop:
                    stages += targets_after_stop([target] + remaining_targets(profile, image, after=target), prep, stop)
                    return
                if prep['exitCode'] != 0 or prep['stopReason']:
                    stages += not_run_targets([target], prep['name'] + ' did not complete successfully')
                    continue
            removed = remove_prebuilt(copy, profile, target)
            make = ['make']
            if image.get('wrapper'):
                # Keep the checked prerequisite and bypass the wrapper's per-user image override.
                make += ['-o', image['wrapper'], 'DOCKCROSS_CONFIG=/dev/null']
            row = run_stage(common, marker, 'target-' + target, ['script', '-qefc', shlex.join(['exec'] + make + [target]), '/dev/null'], copy / 'native', env, deadline, logs, budget, groups)
            row['required'] = True; row['target'] = target; row['prebuiltRemovedBeforeRun'] = removed; stages.append(row)
            stop = stage_stop(row)
            if stop:
                stages += targets_after_stop(remaining_targets(profile, image, after=target), row, stop)
                return
        for name in created:
            quick(['docker', 'image', 'rm', '-f', name], timeout=300, check=False)


# ---------------------------------------------------------------- finalize

def finalize(args):
    ctx = run_context(os.environ)
    profiles = load_profiles(); budget = profiles['budget']; profile = profiles['producers'][args.producer]
    work = work_root(ctx)
    marker_path = work / 'control' / 'OWNERSHIP.json'
    marker = json.loads(marker_path.read_text()) if marker_path.is_file() and not marker_path.is_symlink() else {'producer': args.producer, 'state': 'no marker written'}
    need(marker['producer'] == args.producer, 'ownership marker differs')
    capture = pathlib.Path(args.capture); need(not os.path.lexists(capture), 'fresh capture directory'); capture.mkdir(mode=0o755)
    observation_path = work / 'control' / 'OBSERVATION.json'
    observation = json.loads(observation_path.read_text()) if observation_path.exists() else {'stages': [], 'copies': {}, 'window': None, 'headers': []}
    stages = observation['stages']; copies = observation['copies']
    total = [0, 0]

    omitted = []

    def keep(source, relative, prefix=None):
        size = source.stat().st_size if prefix is None else min(prefix, source.stat().st_size)
        if total[0] + size > budget['captureBytes'] or total[1] + 1 > budget['captureFiles']:
            # The result is still written; an omitted file keeps its identity in the record.
            omitted.append({'relative': relative, **file_identity(source)}); return False
        total[0] += size; total[1] += 1
        target = capture / 'files' / relative; target.parent.mkdir(parents=True, exist_ok=True)
        with open(source, 'rb') as src, open(target, 'xb') as dst:
            remaining = size
            while remaining:
                block = src.read(min(remaining, 1 << 20))
                need(block, 'file shrank while copied')
                dst.write(block); remaining -= len(block)
        target.chmod(0o644)
        return True

    outputs = []; rejected_copies = set()
    for o in profile['outputs']:
        stage = o.get('stage') or ('target-' + o['target'] if 'target' in o else profile['stages'][-1]['name'])
        copy_name = copies.get(stage)
        root = copy_root(work, copy_name) if copy_name else None
        if copy_name and root is None:
            rejected_copies.add(copy_name)
        located = locate_output(root, o['path'], budget['walkEntries'], exact='target' in o) if root else {'path': None, 'candidates': []}
        present = located['path'] is not None and output_creditable(o, {r['name']: r for r in stages}.get(stage))
        path = root / located['path'] if present else None
        row = {'path': o['path'], 'stage': stage, 'required': o['required'], 'present': present,
               'foundAt': located['path'], 'foundAtDeclaredPath': located['path'] == o['path'], 'candidates': located['candidates']}
        if present:
            row.update(file_identity(path))
            row['publisherByteEqual'] = row['sha256'] == o['publishedSha256'] and row['bytes'] == o.get('publishedBytes', row['bytes'])
            row['retained'] = keep(path, 'outputs/' + copy_name + '/' + o['path'])
        outputs.append(row)
    truncated = []
    for log in sorted((work / 'logs').iterdir()) if (work / 'logs').is_dir() else []:
        need(log.is_file() and not log.is_symlink(), 'log is a regular file')
        if log.stat().st_size > budget['logKeepBytes']:
            truncated.append({'log': log.name, **file_identity(log), 'keptBytes': budget['logKeepBytes']})
        keep(log, 'logs/' + log.name, budget['logKeepBytes'])
    found_elsewhere = []
    for copy_name in sorted(set(copies.values())):
        root = copy_root(work, copy_name)
        if root is None:
            rejected_copies.add(copy_name); continue
        for rel in match_globs(root, profile['captureGlobs'] + profile['testReportGlobs'], budget['walkEntries']):
            keep(root / rel, 'captured/' + copy_name + '/' + rel)
        names = set(profile.get('outputSearchNames', []))
        if names:
            for folder, dirs, files in os.walk(root, followlinks=False):
                dirs[:] = [d for d in dirs if d != '.git']
                for name in files:
                    full = pathlib.Path(folder) / name
                    if name in names and contained_regular(root, full.relative_to(root).as_posix()):
                        found_elsewhere.append({'copy': copy_name, 'path': full.relative_to(root).as_posix(), **file_identity(full)})
    tests = []
    for stage in profile['stages']:
        if stage.get('testReports') and stage['name'] in copies:
            root = copy_root(work, copies[stage['name']])
            if root is None:
                rejected_copies.add(copies[stage['name']])
                tests.append({'stage': stage['name'], 'reports': 0, 'summary': None, 'summaryComplete': False, 'copyRejected': True}); continue
            reports = match_globs(root, profile['testReportGlobs'], budget['walkEntries'])
            tests.append({'stage': stage['name'], 'reports': len(reports), 'emptyIsNotPassing': True,
                          **bounded_reports(root, reports, budget)})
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
              'selectionNotes': profile['selectionNotes'], 'preparationState': marker.get('state'),
              'inputs': marker.get('inputs'), 'source': marker.get('source'), 'host': marker.get('host'), 'window': window, 'stages': stages, 'headers': observation['headers'],
              'outputs': outputs, 'outputSummary': summary, 'outputsFoundByName': found_elsewhere,
              'testOutcomes': tests, 'observedToolIdentities': observed_tools,
              'truncatedLogs': truncated, 'omittedFromCapture': omitted, 'rejectedCopies': sorted(rejected_copies), 'expectedRequiredStages': expected_required(profile),
              'facetOutcomes': facet_outcomes(stages, summary, window, expected_required(profile)) if window else {'originalCommandsCompleted': False, 'sourceBuildFacet': False, 'measuredBudgetExhaustion': False, 'reason': 'no observation window was opened'},
              'finalizedAt': utc(time.time()), 'captureFiles': total[1], 'captureBytes': total[0],
              'sandboxClaimed': False}
    write_json(capture / 'RESULT.json', result)
    print(json.dumps({'facetOutcomes': result['facetOutcomes'], 'outputs': summary}))


# ---------------------------------------------------------------- cleanup

def image_names():
    """Every local repository@digest and repository:tag, from a listing that must succeed."""
    r = quick(['docker', 'image', 'ls', '--all', '--digests', '--no-trunc', '--format', '{{.Repository}}@{{.Digest}} {{.Repository}}:{{.Tag}}'], timeout=120)
    return set(r.stdout.decode().split())


def present_images(names, listing):
    return sorted(n for n in names if n in listing)


def cleanup(args):
    ctx = run_context(os.environ)
    work = work_root(ctx); capture = pathlib.Path(args.capture)
    record = {'work': str(work), 'workExisted': os.path.lexists(work)}
    marker = {}
    if record['workExisted']:
        path = work / 'control' / 'OWNERSHIP.json'
        if path.is_file() and not path.is_symlink():
            marker = json.loads(path.read_text())
            need(marker['runId'] == ctx['run'] and marker['attempt'] == ctx['attempt'] and marker['head'] == ctx['head'], 'foreign work root')
        record['preparationState'] = marker.get('state', 'no marker written')
    try:
        uid = pwd.getpwnam(BUILD_USER).pw_uid if marker.get('buildUser') else None
    except KeyError:
        uid = None
    if uid is not None:
        record['reapedBuildUser'] = reap_build_user(uid)
        record['temporaryEntriesRemoved'] = remove_owned_temporary(uid)
    if 'baselineContainers' in marker and marker.get('dockerGid') is not None:
        record['containers'] = remove_new_containers(marker['baselineContainers'])
    images_path = work / 'control' / 'IMAGES.json'
    created = json.loads(images_path.read_text()) if images_path.is_file() else []
    if created:
        for name in created:
            quick(['docker', 'image', 'rm', '-f', name], timeout=300, check=False)
        record['createdImages'] = created
        record['createdImagesPresent'] = present_images(created, image_names())
    if marker.get('buildUser'):
        quick(['userdel', BUILD_USER], check=False)
    if record['workExisted']:
        shutil.rmtree(work)
    try:
        pwd.getpwnam(BUILD_USER); user_absent = False
    except KeyError:
        user_absent = True
    record.update(workAbsent=not os.path.lexists(work), buildUserAbsent=user_absent, cleanedAt=utc(time.time()))
    record['complete'] = cleanup_complete(record)
    if capture.is_dir():
        write_json(capture / 'CLEANUP.json', record)
    print(json.dumps(record))
    need(record['complete'], 'cleanup incomplete; receipt retained')


def cleanup_complete(record):
    return (record['workAbsent'] and record['buildUserAbsent']
            and record.get('reapedBuildUser', {'remaining': 0})['remaining'] == 0
            and not record.get('temporaryEntriesRemoved', {'remaining': []})['remaining']
            and not record.get('containers', {'remaining': []})['remaining']
            and not record.get('createdImagesPresent', []))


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
