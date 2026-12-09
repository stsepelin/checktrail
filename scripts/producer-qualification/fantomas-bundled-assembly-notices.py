"""Offline replay of the direct third-party DLLs and original notices in Fantomas 8.0.7."""
import argparse
import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
spec = importlib.util.spec_from_file_location('fantomas_selection', HERE / 'fantomas-sdk11-selection.py')
if spec is None or spec.loader is None:
    raise ImportError('Fantomas selection verifier unavailable')
selection = importlib.util.module_from_spec(spec)
spec.loader.exec_module(selection)
notices = selection.A05
require = selection.require
identity = notices.identity
MEASUREMENTS = Path('docs/measurements')
RUN_RECORD = MEASUREMENTS / 'fantomas-default-pipeline-2026-12-07.json'
RECORD = MEASUREMENTS / 'fantomas-bundled-assembly-notices.json'
ORIGINALS = MEASUREMENTS / 'fantomas-bundled-assembly-notices'
MSBUILD_LICENSE = MEASUREMENTS / 'artifact-identities-2026-10-21/fantomas-generator-inputs/msbuild-LICENSE.txt'
ARTIFACT_SHA256 = 'e6c2c1cacaee035fb6681cd2eb5e7d46bd83dd31475d09288857d4b31ca853ca'
# canonical_digest of derive() on the authenticated ZIP, published tool, restored NuGets and pinned Git sources.
REPLAY_SHA256 = 'd55b40672144ec1b94e510ef8b8c2575f204a49d377175249f5c787a4fc19c58'
TOOL = 'fantomas.8.0.7.nupkg'
PREFIX = 'tools/net10.0/any/'
DEPS = PREFIX + 'fantomas.deps.json'
CORE = 'FSharp.Core/10.1.203'
PROJECTS = {'fantomas', 'Fantomas.Client', 'Fantomas.Core', 'Fantomas.EditorConfig', 'Fantomas.FCS'}
SEMVER = 'SemanticVersioning/3.0.0'
SEMVER_TAG_COMMIT = 'cbd74616bb01348f596715d6d22479106d04dda7'
GENERATED = {'Microsoft.VisualStudio.Threading.Only/17.14.15': 'NuGetSbom.targets',
             'Microsoft.VisualStudio.Validation/17.13.22': 'NuGetSbom.targets',
             'StreamJsonRpc/2.25.29': 'NuGetSbom.props'}


def archive(raw):
    z = zipfile.ZipFile(io.BytesIO(raw))
    require(len(z.infolist()) == len(set(z.namelist())), 'Duplicate ZIP member')
    return z


def git(repo, *args):
    require(repo.is_dir(), 'Missing source repository: ' + repo.name)
    # Read the object database only, including in a partial clone. No worktree code or remote fetch.
    result = subprocess.run(['git', '--no-replace-objects', '-c', 'protocol.allow=never', '-C', str(repo), *args],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    require(result.returncode == 0, 'Missing Git evidence in ' + repo.name + ': ' + ' '.join(args))
    return result.stdout


def run_input(artifact, published, run):
    raw = artifact.read_bytes()
    require(run['artifact']['id'] == 16044720475 and run['artifact']['digest'] == 'sha256:' + ARTIFACT_SHA256
            and notices.sha256(raw) == ARTIFACT_SHA256, 'Authenticated capture digest differs')
    d = run['derived']
    with archive(raw) as z:
        receipt = z.read('receipt.json')
        require(notices.sha256(receipt) == d['capture']['receiptSha256'], 'Run receipt differs')
        receipt = json.loads(receipt)
        built = z.read('packages/' + TOOL)
        snapshot = next(p['outputsAfter'] for p in d['phases'] if p['name'] == 'default-pipeline')
        snapshot_raw = z.read(snapshot['file'])
        require(identity(snapshot_raw) == {k: snapshot[k] for k in ('bytes', 'sha256')}, 'Build snapshot differs')
        require({'path': 'release/' + TOOL, **identity(built)} in json.loads(snapshot_raw)['package']
                and {'file': TOOL, **identity(built)} in receipt['builtPackages'], 'Build did not retain the selected tool')
    publisher = published.read_bytes()
    comparison = d['packages']['comparison']
    require(identity(built) == comparison['builtFile'] and identity(publisher) == comparison['publishedFile'],
            'Built or published Fantomas package differs')
    return built, publisher, receipt['nugetInputs']


def retained_path(label):
    return str(ORIGINALS / (re.sub(r'\.(?:md|txt)$', '', label, flags=re.I) + '.txt'))


def add_body(bodies, raw, filename):
    digest = notices.sha256(raw)
    if digest not in bodies:
        bodies[digest] = (filename, raw)
    return digest


def read_source(sources, slug, revision, tag, bodies):
    repo = sources / slug
    if tag:
        require(git(repo, 'rev-parse', 'refs/tags/3.0.0^{commit}').decode().strip() == revision,
                'SemanticVersioning comparison tag differs')
    root_tree = git(repo, 'rev-parse', revision + '^{tree}').decode().strip()
    originals = {}
    for entry in git(repo, 'ls-tree', '-z', root_tree).split(b'\0'):
        if not entry:
            continue
        meta, name = entry.decode().split('\t', 1)
        mode, kind, oid = meta.split()
        if kind != 'blob' or not notices.is_notice_name(name):
            continue
        require(mode in ('100644', '100755'), 'Notice is not a regular Git blob: ' + name)
        raw = git(repo, 'cat-file', 'blob', oid)
        require(selection.git_blob_sha1(raw) == oid, 'Notice blob differs: ' + name)
        filename = retained_path(slug.replace('/', '--') + '--' + name)
        if slug == 'dotnet/msbuild' and name == 'LICENSE':
            filename = str(MSBUILD_LICENSE)
        originals[name] = {'gitBlob': oid, 'original': add_body(bodies, raw, filename)}
    require(originals, 'No original source notice: ' + slug)
    return {'commit': revision, 'tree': root_tree, 'notices': originals,
            'selectedBy': 'license comparison at refs/tags/3.0.0' if tag else 'NuGet repository commit'}


def section_count(body):
    return sum(bool(section.strip()) for section in re.split(rb'(?m)^-{50,}\r?\n', body)[1:])


def generated_notice(repo, revision, import_name, body):
    # Reuse the carrier follow-up's three exact recipe joins: scan, generate, then pack obj/NOTICE.
    selected = {'azure-pipelines/microbuild.before.yml': (b'ComponentGovernanceComponentDetection@0', b'task: notice@0',
                                                          b'$(System.DefaultWorkingDirectory)/obj/NOTICE'),
                'Directory.Build.props': (b'$(RepoRootPath)obj/NOTICE', b'Pack="true" PackagePath=""'),
                'azure-pipelines/' + import_name: (b'<GenerateSBOMThisProject>true</GenerateSBOMThisProject>',)}
    recipe = {}
    for path, markers in selected.items():
        raw = git(repo, 'cat-file', 'blob', revision + ':' + path)
        require(all(marker in raw for marker in markers), 'Notice recipe differs: ' + path)
        recipe[path] = selection.git_blob_sha1(raw)
    count = section_count(body)
    require(count > 0, 'Generated NOTICE contains no sections')
    return {'sections': count, 'recipeBlobs': recipe, 'historicalScanInputGraphVerified': False}


def package_row(key, runtime, built, published, library, receipt, packages, sources, roots, bodies):
    package, version = key.split('/')
    file = package.lower() + '.' + version + '.nupkg'
    raw = (packages / file).read_bytes()
    digest = base64.b64encode(hashlib.sha512(raw).digest()).decode()
    require(digest == receipt['sha512File'] and library['sha512'] == 'sha512-' + receipt['contentHash'],
            'Package archive or restore content hash differs: ' + key)
    require(len(runtime) == 1, 'Expected one runtime DLL: ' + key)
    member, details = next(iter(runtime.items()))
    name = details['localPath']
    require(PurePosixPath(member).name == name and name.endswith('.dll'), 'Unexpected runtime file: ' + member)
    tool_path = PREFIX + name
    with archive(raw) as z:
        dll = z.read(member)
        require(dll == built.read(tool_path) == published.read(tool_path), 'Bundled DLL differs: ' + member)
        specs = [entry for entry in z.namelist() if entry.endswith('.nuspec')]
        require(len(specs) == 1, 'Ambiguous nuspec: ' + key)
        spec_raw = z.read(specs[0])
        meta = ET.fromstring(spec_raw).find('{*}metadata')
        if meta is None:
            raise ValueError('Missing nuspec metadata: ' + key)
        require(meta.findtext('{*}id', '').lower() == package.lower() and
                meta.findtext('{*}version', '').split('+')[0] == version, 'Nuspec coordinate differs: ' + key)
        source = meta.findall('{*}repository')
        require(len(source) == 1 and source[0].get('type') == 'git', 'Missing nuspec repository: ' + key)
        url = source[0].get('url', '').removesuffix('.git')
        match = re.fullmatch(r'https://github\.com/([\w.-]+/[\w.-]+)', url)
        if not match:
            raise ValueError('Unexpected source repository: ' + url)
        slug = match[1]
        commit = source[0].get('commit')
        tagged = key == SEMVER
        if tagged:
            require(commit is None and slug == 'adamreeve/semver.net', 'SemanticVersioning source declaration changed')
        revision = SEMVER_TAG_COMMIT if tagged else commit
        require(isinstance(revision, str) and re.fullmatch('[0-9a-f]{40}', revision), 'Missing source commit: ' + key)
        if slug not in roots:
            roots[slug] = read_source(sources, slug, revision, tagged, bodies)
        root = roots[slug]
        require(root['commit'] == revision, 'Inconsistent shared source revision: ' + key)
        licenses = meta.findall('{*}license')
        declarations = [{'type': node.attrib['type'], 'value': node.text} for node in licenses]
        filenames = {entry for entry in z.namelist() if not entry.endswith('/') and notices.is_notice_name(entry)}
        for node in licenses:
            if node.attrib.get('type') == 'file':
                if not node.text:
                    raise ValueError('Missing declared license filename: ' + key)
                filenames.add(node.text)
        package_notices = {}
        for path in sorted(filenames):
            body = z.read(path)
            kept = add_body(bodies, body, retained_path(file[:-6] + '--' + path.replace('/', '--')))
            matches = {}
            for source_path, origin in root['notices'].items():
                relation = notices.origin_comparison(body, bodies[origin['original']][1])
                if relation != 'different':
                    matches[source_path] = relation
            package_notices[path] = {'original': kept, 'sourceComparisons': matches}
        if tagged:
            require(package_notices['LICENSE']['sourceComparisons'] == {'LICENSE': 'byte-identical'}, 'Tag license differs')
        row = {'package': key, 'packageFile': file,
               'packageUrl': f'https://api.nuget.org/v3-flatcontainer/{package.lower()}/{version}/{file}',
               'restoreFeed': receipt['source'], 'archive': identity(raw), 'restoreSha512': digest,
               'depsContentHash': library['sha512'], 'nuspec': {'path': specs[0], **identity(spec_raw)},
               'packageMember': member, 'toolMember': tool_path, 'dll': identity(dll), 'repository': slug,
               'nuspecCommit': commit, 'licenseDeclarations': declarations, 'licenseUrl': meta.findtext('{*}licenseUrl'),
               'packagedNotices': package_notices}
        if key in GENERATED:
            row['generatedNotice'] = generated_notice(sources / slug, revision, GENERATED[key], z.read('NOTICE'))
        return name, row


def derive(artifact, published, packages, sources, run):
    built_raw, published_raw, restore = run_input(artifact, published, run)
    bodies, roots, assemblies, projects = {}, {}, {}, {}
    with archive(built_raw) as built, archive(published_raw) as publisher:
        core = built.read(PREFIX + 'FSharp.Core.dll')
        require(core == publisher.read(PREFIX + 'FSharp.Core.dll'), 'FSharp.Core facet differs')
        deps_raw = built.read(DEPS)
        require(deps_raw == publisher.read(DEPS), 'Runtime manifests differ')
        deps = json.loads(deps_raw)
        selected = deps['targets'][deps['runtimeTarget']['name']]
        require(set(selected) == set(deps['libraries']), 'Dependency target inventory differs')
        for key, library in sorted(deps['libraries'].items()):
            package, version = key.split('/')
            runtime = selected[key]['runtime']
            if library['type'] == 'project':
                require(package in PROJECTS and set(runtime) == {package + '.dll'}, 'Unexpected project: ' + key)
                projects[package + '.dll'] = key
                continue
            require(library['type'] == 'package', 'Unknown dependency kind: ' + key)
            if key == CORE:
                member = selection.FSHARP_CORE['member']
                require(set(runtime) == {member}, 'Unexpected FSharp.Core runtime selection')
                continue
            receipts = [row for row in restore if (row['id'].lower(), row['version']) == (package.lower(), version)]
            require(len(receipts) == 1, 'Missing or ambiguous restored package: ' + key)
            name, row = package_row(key, runtime, built, publisher, library, receipts[0], packages, sources, roots, bodies)
            require(name not in assemblies, 'Repeated assembly: ' + name)
            assemblies[name] = row
        require(CORE in selected and len(projects) == 5 and len(assemblies) == 21, 'Incomplete runtime selection')
        inventory = {PREFIX + name for name in set(projects) | set(assemblies) | {'FSharp.Core.dll'}}
        require(len(inventory) == 27 and all({p for p in z.namelist() if p.lower().endswith('.dll')} == inventory
                                             for z in (built, publisher)), 'Unaccounted DLL in tool package')
    record = {'schemaVersion': 1, 'run': run['run'], 'attempt': run['attempt'], 'carrierHead': run['head'],
              'artifactId': run['artifact']['id'], 'artifactDigest': run['artifact']['digest'],
              'builtTool': identity(built_raw), 'publishedTool': identity(published_raw), 'deps': identity(deps_raw),
              'separateFacets': {'projectDlls': projects, 'fsharpCore': {'package': CORE, 'dll': identity(core)}},
              'assemblies': assemblies, 'sources': roots,
              'originals': {key: {'retained': path, 'bytes': len(body)} for key, (path, body) in bodies.items()},
              'historicalDependencyBuildsVerified': False, 'completeNoticeClosureVerified': False}
    return record, bodies


def check_previous_joins(rows, roots):
    # Independent projection of the retained 2026-12-07 assembly measurement (SHA-256 616ab651…).
    # Its SemanticVersioning row has a packaged license and no declared source commit.
    joins = {}
    for row in rows.values():
        source_notices = roots[row['repository']]['notices'] if row['nuspecCommit'] else {}
        joins[row['package']] = [
            row['archive']['bytes'], row['archive']['sha256'], row['nuspec']['path'], row['nuspec']['sha256'],
            row['packageMember'], row['toolMember'], row['dll']['bytes'], row['dll']['sha256'],
            row['repository'], row['nuspecCommit'],
            {path: n['original'] for path, n in row['packagedNotices'].items()},
            {path: n['original'] for path, n in source_notices.items()},
        ]
    require(notices.canonical_digest(joins) == 'c58711ea3deffe353dcd69671700a89bb69205b2c8c0ad561ebae5ee1bfaa979',
            'Direct assembly joins differ from the retained package measurement')


def check_originals(record, run, repository):
    require(record['schemaVersion'] == 1 and (record['run'], record['attempt'], record['carrierHead']) ==
            (run['run'], run['attempt'], run['head']) and record['artifactId'] == run['artifact']['id'] == 16044720475 and
            record['artifactDigest'] == run['artifact']['digest'] == 'sha256:' + ARTIFACT_SHA256, 'Build record identity differs')
    comparison = run['derived']['packages']['comparison']
    require(record['builtTool'] == comparison['builtFile'] and record['publishedTool'] == comparison['publishedFile'],
            'Tool package identity differs')
    rows, roots, originals = record['assemblies'], record['sources'], record['originals']
    require(len(rows) == 21 and len({row['package'] for row in rows.values()}) == 21 and
            {row['repository'] for row in rows.values()} == set(roots), 'Incomplete assembly/source inventory')
    require(record['historicalDependencyBuildsVerified'] is False and record['completeNoticeClosureVerified'] is False,
            'Unsupported producer or notice closure')
    used = set()
    for name, row in rows.items():
        root = roots[row['repository']]
        require(row['toolMember'] == PREFIX + name and PurePosixPath(row['packageMember']).name == name, 'DLL path differs')
        require(root['notices'], 'Missing source notices: ' + name)
        used.update(n['original'] for n in root['notices'].values())
        used.update(n['original'] for n in row['packagedNotices'].values())
        for declaration in row['licenseDeclarations']:
            if declaration['type'] == 'file':
                require(declaration['value'] in row['packagedNotices'], 'Missing declared package license: ' + name)
        require(('generatedNotice' in row) == (row['package'] in GENERATED), 'Generated notice inventory differs')
        if 'generatedNotice' in row:
            require(row['generatedNotice']['historicalScanInputGraphVerified'] is False, 'Unsupported historical scan claim')
        if row['package'] == SEMVER:
            require(root['selectedBy'] == 'license comparison at refs/tags/3.0.0' and
                    row['nuspecCommit'] is None and root['commit'] == SEMVER_TAG_COMMIT, 'Unsupported producer commit')
        else:
            require(root['selectedBy'] == 'NuGet repository commit' and row['nuspecCommit'] == root['commit'], 'Package/source revision differs: ' + name)
    require(used == set(originals), 'Missing or unused original notice')
    retained, contents = set(), {}
    for digest, original in originals.items():
        path = Path(original['retained'])
        require((path.parent == ORIGINALS or path == MSBUILD_LICENSE) and path not in retained, 'Invalid original notice path')
        raw = (repository / path).read_bytes()
        require(identity(raw) == {'sha256': digest, 'bytes': original['bytes']}, 'Original notice bytes differ: ' + str(path))
        retained.add(path)
        contents[digest] = raw
    require(set((repository / ORIGINALS).iterdir()) == {repository / p for p in retained if p.parent == ORIGINALS},
            'Original notice directory differs from its inventory')
    for root in roots.values():
        for path, origin in root['notices'].items():
            require(selection.git_blob_sha1(contents[origin['original']]) == origin['gitBlob'], 'Source blob differs: ' + path)
    for row in rows.values():
        for entry in row['packagedNotices'].values():
            matches = {}
            for path, origin in roots[row['repository']]['notices'].items():
                relation = notices.origin_comparison(contents[entry['original']], contents[origin['original']])
                if relation != 'different':
                    matches[path] = relation
            require(matches == entry['sourceComparisons'], 'Package/source notice comparison differs: ' + row['package'])
        if row['package'] == SEMVER:
            require(row['packagedNotices']['LICENSE']['sourceComparisons'] == {'LICENSE': 'byte-identical'}, 'Tag license differs')
        if row['package'] in GENERATED:
            body = contents[row['packagedNotices']['NOTICE']['original']]
            require(row['generatedNotice']['sections'] == section_count(body), 'Generated section count differs')
    check_previous_joins(rows, roots)
    # The checkout lacks the nuspec XML and Git trees. Bind their entire projection, including the
    # tag-only comparison and each recipe's paths and blob IDs, to the independently replayed inputs.
    require(notices.canonical_digest(record) == REPLAY_SHA256, 'Notice record differs from verified artifact replay')



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    replay = commands.add_parser('replay', help='recompute every row from the retained inputs')
    for key in ('artifact', 'published', 'packages', 'sources'):
        replay.add_argument('--' + key, type=Path, required=True)
    commands.add_parser('check-originals', help='check the committed notice bodies and their public references')
    args = parser.parse_args()
    run = json.loads((ROOT / RUN_RECORD).read_bytes())
    record = json.loads((ROOT / RECORD).read_bytes())
    check_originals(record, run, ROOT)
    if args.command == 'replay':
        derived, _ = derive(args.artifact, args.published, args.packages, args.sources, run)
        require(derived == record, 'Replayed assembly notice record differs')
    print(json.dumps({'check': args.command, 'assemblies': len(record['assemblies']), 'originals': len(record['originals']),
                      'completeNoticeClosureVerified': False}))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, notices.Refused) as exc:
        sys.exit('refused: ' + str(exc))
