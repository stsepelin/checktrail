"""Run public checks, or append ARTIFACT PUBLISHED PACKAGES SOURCES to exercise the retained inputs too."""
import copy
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('assemblies', ROOT / 'scripts/producer-qualification/fantomas-bundled-assembly-notices.py')
if spec is None or spec.loader is None:
    raise ImportError('Missing Fantomas notice reader')
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)
RUN = json.loads((ROOT / reader.RUN_RECORD).read_bytes())
RECORD = json.loads((ROOT / reader.RECORD).read_bytes())
REFUSED = reader.notices.Refused


class Originals(unittest.TestCase):
    def test_public_originals_and_shared_sources(self):
        reader.check_originals(RECORD, RUN, ROOT)
        rows = RECORD['assemblies']
        for names in (('MessagePack', 'MessagePack.Annotations'), ('Spectre.Console', 'Spectre.Console.Ansi'),
                      ('System.IO.Abstractions', 'TestableIO.System.IO.Abstractions', 'TestableIO.System.IO.Abstractions.Wrappers')):
            self.assertEqual(len({rows[name + '.dll']['repository'] for name in names}), 1)
        msbuild = rows['Microsoft.NET.StringTools.dll']['packagedNotices']['notices/THIRDPARTYNOTICES.txt']
        self.assertEqual(msbuild['sourceComparisons'], {'THIRDPARTYNOTICES.txt': 'identical-after-line-ending-conversion'})
        self.assertEqual(RECORD['separateFacets']['fsharpCore']['package'], 'FSharp.Core/10.1.203')
        self.assertNotIn('FSharp.Core.dll', rows)
        self.assertEqual({name: row['generatedNotice']['sections'] for name, row in rows.items() if 'generatedNotice' in row},
                         {'StreamJsonRpc.dll': 157, 'Microsoft.VisualStudio.Threading.dll': 109, 'Microsoft.VisualStudio.Validation.dll': 26})

    def test_missing_assembly_and_unsupported_source_or_scan_claims(self):
        for change, message in (
                (lambda r: r['assemblies'].pop('MessagePack.Annotations.dll'), 'assembly/source inventory'),
                (lambda r: r['assemblies']['EditorConfig.Core.dll']['packagedNotices'].clear(), 'Direct assembly joins'),
                (lambda r: r['assemblies']['Serilog.dll']['dll'].update(sha256='0' * 64), 'Direct assembly joins'),
                (lambda r: r['assemblies']['SemanticVersioning.dll'].update(nuspecCommit=reader.SEMVER_TAG_COMMIT), 'producer commit'),
                (lambda r: r['assemblies']['StreamJsonRpc.dll']['generatedNotice'].update(historicalScanInputGraphVerified=True),
                 'historical scan'),
                (lambda r: r['assemblies']['Microsoft.NET.StringTools.dll']['packagedNotices']['notices/THIRDPARTYNOTICES.txt']
                 .update(sourceComparisons={'THIRDPARTYNOTICES.txt': 'byte-identical'}), 'notice comparison')):
            with self.subTest(message=message):
                record = copy.deepcopy(RECORD)
                change(record)
                with self.assertRaisesRegex(REFUSED, message):
                    reader.check_originals(record, RUN, ROOT)

    def test_missing_or_changed_shared_original_refused_and_restored(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            shutil.copytree(ROOT / reader.ORIGINALS, repo / reader.ORIGINALS)
            (repo / reader.MSBUILD_LICENSE).parent.mkdir(parents=True)
            shutil.copyfile(ROOT / reader.MSBUILD_LICENSE, repo / reader.MSBUILD_LICENSE)
            origin = RECORD['sources']['MessagePack-CSharp/MessagePack-CSharp']['notices']['LICENSE']['original']
            path = repo / RECORD['originals'][origin]['retained']
            original = path.read_bytes()
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                reader.check_originals(RECORD, RUN, repo)
            path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
            with self.assertRaisesRegex(REFUSED, 'Original notice bytes differ'):
                reader.check_originals(RECORD, RUN, repo)
            path.write_bytes(original)
            reader.check_originals(RECORD, RUN, repo)


class CheckoutReplay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.script = self.repo / 'scripts/producer-qualification/fantomas-bundled-assembly-notices.py'
        self.script.parent.mkdir(parents=True)
        for script in (self.script.name, 'fantomas-sdk11-selection.py', 'dotnet-sdk10-attestation.py'):
            shutil.copyfile(reader.HERE / script, self.script.parent / script)
        shutil.copytree(ROOT / reader.ORIGINALS, self.repo / reader.ORIGINALS)
        (self.repo / reader.MSBUILD_LICENSE).parent.mkdir(parents=True)
        shutil.copyfile(ROOT / reader.MSBUILD_LICENSE, self.repo / reader.MSBUILD_LICENSE)
        shutil.copyfile(ROOT / reader.RUN_RECORD, self.repo / reader.RUN_RECORD)

    def check_cli(self, record, *, genuine=False):
        (self.repo / reader.RECORD).write_text(json.dumps(record))
        result = subprocess.run([sys.executable, '-I', '-S', '-B', self.script, 'check-originals'],
                                capture_output=True, text=True, timeout=15)
        if genuine:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {'check': 'check-originals', 'assemblies': 21, 'originals': 25,
                                                        'completeNoticeClosureVerified': False})
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('differs from verified artifact replay', result.stderr)

    def test_tag_and_commit_source_notice_paths_and_tree(self):
        foreign = RECORD['sources']['dotnet/msbuild']['notices']['THIRDPARTYNOTICES.txt']
        record = copy.deepcopy(RECORD)
        record['sources']['adamreeve/semver.net']['notices']['THIRDPARTYNOTICES.txt'] = foreign
        self.check_cli(record)
        for slug in ('adamreeve/semver.net', 'dotnet/msbuild'):
            with self.subTest(slug=slug):
                record = copy.deepcopy(RECORD)
                record['sources'][slug]['tree'] = RECORD['sources']['JamesNK/Newtonsoft.Json']['tree']
                self.check_cli(record)
        self.check_cli(RECORD, genuine=True)

    def test_nuspec_license_declarations(self):
        for name, declarations in (
                ('Spectre.Console', [{'type': 'expression', 'value': 'Apache-2.0'}]),
                ('Spectre.Console.Ansi', [{'type': 'url', 'value': 'MIT'}]),
                ('Serilog', [{'type': 'expression', 'value': 'MIT'}]),
                ('Ignore', [{'type': 'expression', 'value': 'MIT'}]),
                ('SemanticVersioning', [])):
            with self.subTest(name=name):
                record = copy.deepcopy(RECORD)
                record['assemblies'][name + '.dll']['licenseDeclarations'] = declarations
                self.check_cli(record)
        record = copy.deepcopy(RECORD)
        record['assemblies']['Ignore.dll']['licenseUrl'] = 'https://licenses.nuget.org/MIT'
        self.check_cli(record)
        self.check_cli(RECORD, genuine=True)

    def test_generated_notice_recipe_blobs(self):
        for name in ('Microsoft.VisualStudio.Threading.dll', 'Microsoft.VisualStudio.Validation.dll', 'StreamJsonRpc.dll'):
            for change in ('omit map', 'drop scan path', 'rename import', 'substitute blob'):
                with self.subTest(name=name, change=change):
                    record = copy.deepcopy(RECORD)
                    generated = record['assemblies'][name]['generatedNotice']
                    blobs = generated['recipeBlobs']
                    if change == 'omit map':
                        del generated['recipeBlobs']
                    elif change == 'drop scan path':
                        del blobs['azure-pipelines/microbuild.before.yml']
                    elif change == 'rename import':
                        path, = [p for p in blobs if 'NuGetSbom' in p]
                        blobs[path.replace('NuGetSbom', 'Sbom')] = blobs.pop(path)
                    else:
                        blobs['Directory.Build.props'] = blobs['azure-pipelines/microbuild.before.yml']
                    self.check_cli(record)
        self.check_cli(RECORD, genuine=True)


class RealInputs(unittest.TestCase):
    inputs: tuple[Path, ...]

    def test_complete_replay_and_missing_or_changed_evidence(self):
        artifact, published, packages, sources = self.inputs
        def replay(a=artifact, p=published, n=packages, s=sources):
            return reader.derive(a, p, n, s, RUN)[0]
        self.assertEqual(replay(), RECORD)
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            wrong = tmp / 'different.zip'
            wrong.write_bytes(published.read_bytes())
            with self.assertRaisesRegex(REFUSED, 'Authenticated capture digest'):
                replay(a=wrong)
            with self.assertRaisesRegex(REFUSED, 'published Fantomas package differs'):
                replay(p=artifact)
            with self.assertRaisesRegex(REFUSED, 'Missing source repository'):
                replay(s=tmp)
            rows = RECORD['assemblies'].values()
            for row in rows:
                if row['package'] != 'editorconfig/0.18.0':
                    (tmp / row['packageFile']).symlink_to(packages / row['packageFile'])
            missing = tmp / RECORD['assemblies']['EditorConfig.Core.dll']['packageFile']
            with self.assertRaises(FileNotFoundError) as fault:
                replay(n=tmp)
            self.assertEqual(Path(fault.exception.filename), missing)
            # Repack the real upstream NuGet after changing its declared license. The ZIP remains readable.
            with zipfile.ZipFile(packages / missing.name) as src, zipfile.ZipFile(missing, 'w') as dst:
                for item in src.infolist():
                    raw = src.read(item)
                    dst.writestr(item, raw + b'!' if item.filename == 'LICENSE/LICENSE' else raw)
            with zipfile.ZipFile(missing) as changed:
                self.assertIsNone(changed.testzip())
            with self.assertRaisesRegex(REFUSED, 'Package archive or restore content hash differs: editorconfig'):
                replay(n=tmp)
            missing.unlink()
            missing.symlink_to(packages / missing.name)
            self.assertEqual(replay(n=tmp), RECORD)

    def test_dll_join_checks_the_member_beyond_the_package_hash(self):
        artifact, published, packages, sources = self.inputs
        built_raw, pub_raw, receipts = reader.run_input(artifact, published, RUN)
        key = 'editorconfig/0.18.0'
        receipt, = [r for r in receipts if (r['id'].lower(), r['version']) == tuple(key.split('/'))]
        with reader.archive(built_raw) as built, reader.archive(pub_raw) as publisher:
            deps = json.loads(built.read(reader.DEPS))
            target = deps['targets'][deps['runtimeTarget']['name']][key]['runtime']
            def read(z):
                return reader.package_row(key, target, z, publisher, deps['libraries'][key], receipt, packages, sources, {}, {})[1]
            self.assertEqual(read(built)['dll'], RECORD['assemblies']['EditorConfig.Core.dll']['dll'])
            path = RECORD['assemblies']['EditorConfig.Core.dll']['toolMember']
            with io.BytesIO() as raw:
                with zipfile.ZipFile(raw, 'w') as changed:
                    changed.writestr(path, built.read(path)[:-1])
                with reader.archive(raw.getvalue()) as changed:
                    with self.assertRaisesRegex(REFUSED, 'Bundled DLL differs'):
                        read(changed)


if __name__ == '__main__':
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromTestCase(Originals)
    suite.addTests(loader.loadTestsFromTestCase(CheckoutReplay))
    if len(sys.argv) > 1:
        if len(sys.argv) != 5:
            sys.exit(__doc__)
        RealInputs.inputs = tuple(map(Path, sys.argv[1:]))
        suite.addTests(loader.loadTestsFromTestCase(RealInputs))
    sys.exit(0 if unittest.TextTestRunner().run(suite).wasSuccessful() else 1)
