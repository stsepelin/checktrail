"""Regenerate the A09 JVM carrier cohort and its workflow pin.

Usage: python3 -I jvm-a09-cohort.py REPOSITORY [--check]

The cohort lists every controller file with its size and SHA-256. The
workflow installs the controller only when COHORT.json hashes to the value
pinned in its install step. ``--check`` reports drift without writing.
"""
import hashlib, json, pathlib, re, sys

FOLDER = '.github/jvm-a09-producer'
WORKFLOW = '.github/workflows/upstream-jvm-a09.yml'
PIN = re.compile(r"EXPECTED_COHORT_SHA256 = '([0-9a-f]{64})'")


def rows(root):
    folder = root / FOLDER
    files = sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file() and p.name != 'COHORT.json')
    out = []
    for name in files:
        body = (folder / name).read_bytes()
        out.append({'file': name, 'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()})
    return out


def main(argv):
    root = pathlib.Path(argv[1]).resolve(); check = '--check' in argv[2:]
    cohort = (json.dumps(rows(root), indent=2) + '\n').encode()
    digest = hashlib.sha256(cohort).hexdigest()
    workflow = (root / WORKFLOW).read_text()
    pins = PIN.findall(workflow)
    if len(pins) != 1:
        print('workflow must pin the cohort exactly once', file=sys.stderr); return 2
    current = (root / FOLDER / 'COHORT.json').read_bytes() if (root / FOLDER / 'COHORT.json').exists() else b''
    if check:
        drift = current != cohort or pins[0] != digest
        print(json.dumps({'cohortSHA256': digest, 'drift': drift}))
        return 1 if drift else 0
    (root / FOLDER / 'COHORT.json').write_bytes(cohort)
    (root / WORKFLOW).write_text(PIN.sub("EXPECTED_COHORT_SHA256 = '" + digest + "'", workflow))
    print(json.dumps({'cohortSHA256': digest, 'files': len(json.loads(cohort))}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
