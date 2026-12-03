"""Generate the WASI SDK 34 producer pins, cohort and workflow hashes.

`python3 -I -S -B generate-pins.py` rewrites inputs.json, PUBLIC-COHORT.json
and the two hashes the workflow pins; `--check` regenerates in memory and
fails when any committed byte differs. No network access and no upstream code.
Every constant below names the evidence it was taken from.
"""
import argparse, hashlib, json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parent.parent
WORKFLOW = REPOSITORY / '.github/workflows/wasi-sdk34-producer.yml'
OBSERVATIONS = REPOSITORY / 'docs/measurements/artifact-identities-2026-10-21/wasm-notice-observations.json'
RETAINED = OBSERVATIONS.parent / 'wasm-tool-notices'
LOCK = 'wasm-component-ld.lock'
EVIDENCE = 'cargo-resolution.json'
GITHUB = 'https://github.com/'

UPSTREAM = {
    # WebAssembly/wasi-sdk tag wasi-sdk-34 (annotated tag object 86e11644).
    'repository': GITHUB + 'WebAssembly/wasi-sdk.git', 'tag': 'wasi-sdk-34',
    'tagObject': '86e11644f8d69d78e4103c6c0abecb5e364c063f', 'commit': '5a0bf653a1a06e1c18867567c5937006d3394a69',
    'tree': 'f7a82a8dca45bd644de95e2a418c172ec8a05304', 'describe': 'wasi-sdk-34-0-g5a0bf653a1a0',
    # Run 32770691650 (push of the tag). Build arm64-macos ran on macos-14;
    # Finalize wasi-sdk artifacts ran on ubuntu-24.04 and uploaded the asset.
    'run': 32770691650, 'buildJob': 97570129091, 'buildStarted': '2026-08-24T19:52:56Z', 'buildCompleted': '2026-08-24T21:26:57Z',
    'finalizeJob': 97632594481, 'finalizeStarted': '2026-08-24T23:50:00Z', 'finalizeCompleted': '2026-08-25T00:04:52Z',
    'jobLogsAvailable': False,
    'recipe': ['.github/workflows/main.yml:46-53,69-113,143-149,212-232', 'ci/build.sh', 'ci/merge-artifacts.sh',
               '.github/actions/checkout/action.yml', '.github/actions/install-deps/action.yml', 'cmake/wasi-sdk-toolchain.cmake:129-160,183-200,269-287'],
}
SUBMODULES = [
    {'path': 'src/llvm-project', 'url': GITHUB + 'llvm/llvm-project', 'commit': '895aa2c896ada719451be2e3673c83da8ddf1141', 'tree': '0203ecc961365a2738daa379bb2d133dabc69f8d'},
    {'path': 'src/wasi-libc', 'url': GITHUB + 'WebAssembly/wasi-libc', 'commit': '2e6fb9d8ee0cdf9e431fbcabe8af3115de000a13', 'tree': '942952969dcc0188dfd28f342cb5176047c02a8c'},
    # The GNU config gitlink; Savannah serves it, and its tree is not pinned separately.
    {'path': 'src/config', 'url': 'https://git.savannah.gnu.org/git/config.git', 'commit': 'f992bcc08219edb283d2ab31dd3871a4a0e8220e'},
]
SOURCE_ARCHIVES = [
    # The completed source materialization (wasm-notice-observations.json); each
    # reproduces its commit tree once the pinned gitlinks are added.
    {'id': 'wasi-sdk-source', 'url': 'https://codeload.github.com/WebAssembly/wasi-sdk/tar.gz/refs/tags/wasi-sdk-34', 'bytes': 48831,
     'sha256': '3d7bc84a88b1a90a6cec5a6797e744c958bb7b357781797003a0ca2a8beaa2c9', 'archivePrefix': 'wasi-sdk-wasi-sdk-34',
     'gitTree': UPSTREAM['tree'], 'gitlinks': {s['path']: s['commit'] for s in SUBMODULES}},
    {'id': 'wasi-libc-source', 'url': 'https://codeload.github.com/WebAssembly/wasi-libc/tar.gz/2e6fb9d8ee0cdf9e431fbcabe8af3115de000a13',
     'bytes': 2670964, 'sha256': 'f25ccd526235f7b351f9b49451b75fdd8e23250b9ad8fc9f8f2a19f517a4892f',
     'archivePrefix': 'wasi-libc-2e6fb9d8ee0cdf9e431fbcabe8af3115de000a13', 'gitTree': '942952969dcc0188dfd28f342cb5176047c02a8c',
     # Not initialized by the original non-recursive submodule update.
     'gitlinks': {'tools/wasi-headers/WASI': '59cbe140561db52fc505555e859de884e0ee7f00'}},
]
RUST = 'https://static.rust-lang.org/dist/2026-05-28/'
TOOLS = [
    # Rust 1.96.0: the original image's toolchain; hashes from the signed
    # channel-rust-1.96.0.toml (key 108F66205EAEB0AAA8DD5E1C85AB96E6FA1BE5FE).
    {'id': 'rustc', 'url': RUST + 'rustc-1.96.0-aarch64-apple-darwin.tar.xz', 'bytes': 67773712,
     'sha256': '1bb7b0bad1d2a42fc4173ede6dd460de2774fc1858a8369329d3e081e4e3426c', 'archivePrefix': 'rustc-1.96.0-aarch64-apple-darwin',
     'materialization': {'kind': 'tar', 'destination': 'rust', 'strip': 2, 'component': 'rustc'}},
    {'id': 'cargo', 'url': RUST + 'cargo-1.96.0-aarch64-apple-darwin.tar.xz', 'bytes': 8865716,
     'sha256': 'c042858192b7b6d66fe59b3bbbbd0f6e3cac6e8a478dc4cc091cde9eddea3c8b', 'archivePrefix': 'cargo-1.96.0-aarch64-apple-darwin',
     'materialization': {'kind': 'tar', 'destination': 'rust', 'strip': 2, 'component': 'cargo'}},
    {'id': 'rust-std', 'url': RUST + 'rust-std-1.96.0-aarch64-apple-darwin.tar.xz', 'bytes': 27477148,
     'sha256': '439c4f71060b913e00db3a2e01340b2da0aa49978b843e36871f3250267c63f8', 'archivePrefix': 'rust-std-1.96.0-aarch64-apple-darwin',
     'materialization': {'kind': 'tar', 'destination': 'rust', 'strip': 2, 'component': 'rust-std-aarch64-apple-darwin'}},
    # CMake 4.3.4 and Ninja 1.13.2: the original image's versions.
    {'id': 'cmake', 'url': GITHUB + 'Kitware/CMake/releases/download/v4.3.4/cmake-4.3.4-macos-universal.tar.gz', 'bytes': 87477171,
     'sha256': 'bf6647c78ac295c54dbe0a094d4428f495be93c1f810fd8bde57374e8b548523', 'archivePrefix': 'cmake-4.3.4-macos-universal',
     'materialization': {'kind': 'tar', 'destination': 'cmake', 'strip': 1}},
    {'id': 'ninja', 'url': GITHUB + 'ninja-build/ninja/releases/download/v1.13.2/ninja-mac.zip', 'bytes': 314051,
     'sha256': 'c99048673aa765960a99cf10c6ddb9f1fad506099ff0a0e137ad8960a88f321b', 'materialization': {'kind': 'zip', 'destination': 'ninja'}},
    # ccache 4.14: the Homebrew formula's version when the job ran (homebrew-core cb561057).
    {'id': 'ccache', 'url': GITHUB + 'ccache/ccache/releases/download/v4.14/ccache-4.14-darwin.tar.gz', 'bytes': 2203957,
     'sha256': '353a81ea8680d93387102cfde288ebed381a54272cfdc18224f241add6332b39', 'archivePrefix': 'ccache-4.14-darwin',
     'materialization': {'kind': 'tar', 'destination': 'ccache', 'strip': 1}},
    # Wasmtime 46.0.1: the test runner install-deps sets up for ctest.
    {'id': 'wasmtime-46.0.1', 'url': GITHUB + 'bytecodealliance/wasmtime/releases/download/v46.0.1/wasmtime-v46.0.1-aarch64-macos.tar.xz',
     'bytes': 10138192, 'sha256': 'acee50be70dbe90b0ab2ac7db1321fc44715153a1b1cc58291c97b6d7cffc558',
     'archivePrefix': 'wasmtime-v46.0.1-aarch64-macos', 'materialization': {'kind': 'tar', 'destination': 'wasmtime', 'strip': 1}},
]
TOOL_PATH = ['rust/bin', 'cmake/CMake.app/Contents/bin', 'ninja', 'ccache', 'wasmtime']
EXTERNAL = [
    # ExternalProject URL and URL_HASH in cmake/wasi-sdk-toolchain.cmake; the
    # copies are seeded where ExternalProject keeps its download.
    {'id': 'libedit', 'url': 'https://thrysoee.dk/editline/libedit-20251016-3.1.tar.gz', 'bytes': 549005,
     'sha256': '21362b00653bbfc1c71f71a7578da66b5b5203559d43134d2dd7719e313ce041', 'archivePrefix': 'libedit-20251016-3.1',
     'seedPath': 'build/toolchain/libedit-prefix/src/libedit-20251016-3.1.tar.gz'},
    {'id': 'libxml2', 'url': 'https://download.gnome.org/sources/libxml2/2.15/libxml2-2.15.2.tar.xz', 'bytes': 3148720,
     'sha256': 'c8b9bc81f8b590c33af8cc6c336dbff2f53409973588a351c95f1c621b13d09d', 'archivePrefix': 'libxml2-2.15.2',
     'seedPath': 'build/toolchain/libxml2-prefix/src/libxml2-2.15.2.tar.xz'},
]
SELECTED = {
    # docs/measurements/artifact-identities-2026-10-21/wasm-toolchain.json:19-21;
    # GitHub asset digest equal, uploaded 2026-08-25T00:04:23Z by the finalize job.
    'url': GITHUB + 'WebAssembly/wasi-sdk/releases/download/wasi-sdk-34/wasi-sdk-34.0-arm64-macos.tar.gz',
    'bytes': 180322002, 'sha256': '9c59398106b417f8f14913380fdf0097a8cc0ff4af9eb3ce0065a859e88d49e9',
    'members': 18244, 'version': '34.0\nwasi-libc: 2e6fb9d8ee0c\nllvm: 895aa2c896ad\nllvm-version: 23.1.0\nconfig: f992bcc08219\n',
    'root': 'wasi-sdk-34.0-arm64-macos',
    # Essential members of the published archive as the publisher ships them:
    # executable files stay executable and links keep their targets. A completed
    # build must produce each of them usable; byte equality is not required.
    'requiredMembers': [{'path': p, 'type': 'file', 'executable': x} for p, x in [
        ('VERSION', False), ('bin/clang-23', True), ('bin/lld', True), ('bin/wasm-component-ld', True), ('bin/lldb', True),
        ('bin/llvm-ar', True), ('lib/libLLVM.23.1-wasi-sdk.dylib', True), ('lib/libclang-cpp.23.1-wasi-sdk.dylib', True),
        ('lib/liblldb.23.1.0-wasi-sdk.dylib', True), ('lib/libedit.0.dylib', True), ('lib/libxml2.16.1.2.dylib', True),
        ('lib/clang/23/lib/wasm32-unknown-wasip1/libclang_rt.builtins.a', False), ('share/cmake/wasi-sdk-p1.cmake', False),
        ('share/misc/config.sub', True), ('share/misc/config.guess', True), ('share/wasi-sysroot/include/wasm32-wasip1/stdio.h', False),
        ('share/wasi-sysroot/lib/wasm32-wasip1/libc.a', False), ('share/wasi-sysroot/lib/wasm32-wasip2/libc.a', False)]]
    + [{'path': 'bin/clang', 'type': 'symlink', 'target': 'clang-23'}, {'path': 'bin/wasm-ld', 'type': 'symlink', 'target': 'lld'}],
}
# Crate source directories embedded in the published bin/wasm-component-ld, read
# as data from the pinned archive: a partial direct observation of the original
# resolution, which the reconstruction must contain.
EMBEDDED = ['anstream-1.0.0', 'anstyle-1.0.14', 'anyhow-1.0.104', 'bumpalo-3.20.3', 'clap_builder-4.6.6', 'clap_lex-1.1.0',
            'hashbrown-0.17.1', 'indexmap-2.14.0', 'lexopt-0.3.2', 'semver-1.0.28', 'serde_core-1.0.229', 'serde_json-1.0.151',
            'strsim-0.11.1', 'unicode-width-0.2.2', 'wasm-component-ld-0.5.30', 'wasm-encoder-0.257.1', 'wasm-encoder-0.258.0',
            'wasm-metadata-0.257.1', 'wasmparser-0.257.1', 'wast-258.0.0', 'wat-1.258.0', 'wit-component-0.257.1', 'wit-parser-0.257.1']
ENVIRONMENT = {
    # main.yml:46-53 (matrix env) and :97-106 (cmake_args for this entry).
    'WASI_SDK_CI_TOOLCHAIN_CMAKE_ARGS': '-DWASI_SDK_ARTIFACT=arm64-macos -DRUST_TARGET=aarch64-apple-darwin',
    'WASI_SDK_CI_TOOLCHAIN_LLVM_CMAKE_ARGS': '-DCMAKE_OSX_DEPLOYMENT_TARGET=10.12 -DCMAKE_OSX_ARCHITECTURES=arm64',
}
HOST = {
    'runsOn': 'macos-15', 'developerDir': '/Applications/Xcode_16.4.app/Contents/Developer', 'minimumFreeBytes': 40 * 1024 ** 3,
    # actions/runner-images macos-14-arm64/20260629.0180 was the newest image
    # released before the job (the next, 20260831.0302, published 2026-09-01).
    'original': {'label': 'macos-14', 'imageInferred': 'macos-14-arm64/20260629.0180', 'imageObserved': False, 'defaultXcode': '15.4',
                 'rust': '1.96.0', 'cmake': '4.3.4', 'ninja': '1.13.2', 'git': '2.54.0'},
}
HOST_TOOLS = ['git', 'python3', 'pkg-config', 'gtar']
# The finalize substitution rests on GNU tar 1.35, the version ubuntu-24.04 ships;
# the other host tools are identified and recorded, not pinned.
HOST_TOOL_VERSIONS = {'gtar': 'tar (GNU tar) 1.35'}
BUDGET = {
    'jobMinutes': 300, 'setupAllowanceSeconds': 180, 'preparationCeilingSeconds': 3600, 'minimumWindowSeconds': 3600,
    'reserveSeconds': {'capture': 300, 'upload': 300, 'cleanup': 600, 'jobCompletion': 300}, 'finalizationReserveSeconds': 1500,
}
DEVIATIONS = [
    'macos-14 is retired; the job runs on macos-15 with the selected Xcode 16.4 (SDK 15.5) instead of the original default Xcode 15.4.',
    'The original job restored a ccache from earlier runs; this job starts with an empty ccache.',
    'ccache 4.14 is the upstream darwin release, not the Homebrew bottle; both are version 4.14.',
    'Rust 1.96.0, CMake 4.3.4 and Ninja 1.13.2 come from publisher archives, not the image installs.',
    'cargo resolves offline against the reconstructed crate set, so the unlocked command reproduces the reconstructed graph.',
    'The finalize step runs in this job with only its own dist-arm64-macos input; GNU tar 1.35 stands in for ubuntu-24.04 tar 1.35.',
]
DISCOVER = [
    {'root': 'wasi-sdk', 'glob': 'src/config'}, {'root': 'libedit', 'glob': '.'}, {'root': 'libxml2', 'glob': '.'}, {'root': 'vendor', 'glob': '*'},
]
WINDOW_RE = re.compile(r"(--sha256 )([0-9a-f]{64})")
COHORT_RE = re.compile(r"(COHORT_SHA256=')([0-9a-f]{64})(')")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def notices():
    observed = json.loads(OBSERVATIONS.read_bytes())
    rows = []
    for row in observed['retainedNoticeInputs']:
        name = row['file'].split('/')[-1]
        body = (RETAINED / name).read_bytes()
        if len(body) != row['bytes'] or sha256(body) != row['sha256']:
            raise SystemExit('Retained notice differs from its observation record: ' + name)
        source = row['source']
        if 'WebAssembly/binaryen/' in source:
            rows.append({'file': name, 'bytes': row['bytes'], 'sha256': row['sha256'], 'owner': 'B1'})
            continue
        if 'thrysoee.dk' in source:
            root, member = 'libedit', row['sourceMember']
        elif 'WebAssembly/wasi-libc/' in source:
            root, member = 'wasi-sdk', 'src/wasi-libc/' + row['sourceMember']
        elif 'llvm/llvm-project/' in source:
            root, member = 'wasi-sdk', 'src/llvm-project/' + row['sourceMember']
        elif 'WebAssembly/wasi-sdk/' in source:
            root, member = 'wasi-sdk', row['sourceMember']
        else:
            raise SystemExit('Unmapped retained notice: ' + name)
        rows.append({'file': name, 'bytes': row['bytes'], 'sha256': row['sha256'], 'owner': 'A08', 'root': root, 'member': member})
    return rows


def inputs():
    evidence = json.loads((HERE / EVIDENCE).read_bytes())
    lock = (HERE / LOCK).read_bytes()
    if evidence['resolvedLockSHA256'] != sha256(lock):
        raise SystemExit('Resolution evidence and committed lock differ')
    crates = []
    for row in evidence['selected']:
        crates.append({'name': row['name'], 'version': row['version'], 'checksum': row['checksum'], 'bytes': row['bytes'],
                       'url': 'https://static.crates.io/crates/' + row['name'] + '/' + row['name'] + '-' + row['version'] + '.crate'})
    root = evidence['rootCrate']
    value = {
        'schemaVersion': 1, 'selection': 'wasi-sdk-34.0-arm64-macos', 'upstream': UPSTREAM, 'submodules': SUBMODULES,
        'sourceArchives': SOURCE_ARCHIVES, 'tools': TOOLS, 'toolPath': TOOL_PATH, 'externalProjectArchives': EXTERNAL,
        'selectedArtifact': SELECTED,
        'cargo': {'command': evidence['command'], 'commandSource': evidence['commandSource'], 'lockFile': LOCK, 'lockSHA256': sha256(lock),
                  'resolutionEvidence': EVIDENCE, 'resolutionEvidenceSHA256': sha256((HERE / EVIDENCE).read_bytes()),
                  'root': {'name': root['name'], 'version': root['version'], 'sha256': root['sha256']},
                  'crates': sorted(crates, key=lambda c: (c['name'], c['version'])), 'embeddedInPublisherBinary': EMBEDDED},
        'environment': ENVIRONMENT, 'host': HOST, 'hostTools': HOST_TOOLS, 'hostToolVersions': HOST_TOOL_VERSIONS, 'budget': BUDGET,
        'notices': {'retained': notices(), 'discoverIn': DISCOVER}, 'deviations': DEVIATIONS,
        'sourceBuildClaimed': False, 'gateAComplete': False,
    }
    return (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()


def cohort(files):
    rows = [{'file': name, 'bytes': len(body), 'sha256': sha256(body)} for name, body in sorted(files.items())]
    return (json.dumps(rows, indent=2) + '\n').encode()


def generate():
    files = {}
    for path in sorted(HERE.rglob('*')):
        relative = path.relative_to(HERE).as_posix()
        if path.is_dir() or '__pycache__' in relative or relative == 'PUBLIC-COHORT.json':
            continue
        files[relative] = path.read_bytes()
    files['inputs.json'] = inputs()
    cohort_bytes = cohort(files)
    workflow = WORKFLOW.read_text()
    if len(WINDOW_RE.findall(workflow)) != 1 or len(COHORT_RE.findall(workflow)) != 2:
        raise SystemExit('Workflow pin anchors not found exactly once/twice')
    workflow = WINDOW_RE.sub(lambda m: m.group(1) + sha256(files['inputs.json']), workflow)
    workflow = COHORT_RE.sub(lambda m: m.group(1) + sha256(cohort_bytes) + m.group(3), workflow)
    return {HERE / 'inputs.json': files['inputs.json'], HERE / 'PUBLIC-COHORT.json': cohort_bytes, WORKFLOW: workflow.encode()}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    outputs = generate()
    stale = [str(p.relative_to(REPOSITORY)) for p, body in outputs.items() if not p.exists() or p.read_bytes() != body]
    if args.check:
        print(json.dumps({'stale': stale}))
        return 1 if stale else 0
    for path, body in outputs.items():
        path.write_bytes(body)
    print(json.dumps({'written': stale}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
