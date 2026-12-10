"""Small synthetic archives exercise semantic checks after the compressed hash matches."""
import io
import json
import runpy
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE = Path(__file__).resolve().parents[1] / "scripts/producer-qualification/rust-macos-release-joins.py"
replay = runpy.run_path(str(MODULE))


def pack(path, members):
    with tarfile.open(path, "w:xz") as archive:
        for name, body in members.items():
            entry = tarfile.TarInfo(path.name[:-7] + "/" + name)
            entry.size = len(body)
            archive.addfile(entry, io.BytesIO(body))
    return replay["identity"](path.read_bytes())


class OriginalInputs(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / replay["STAGING"]
        (self.directory / "published").mkdir(parents=True)
        self.hosted = b"actual hosted configuration"
        self.prepare_release("1.98.0", self.hosted)

    def prepare_release(self, version, config):
        self.version = version
        self.rendered = {"COPYRIGHT.html": b"compiler", "COPYRIGHT-library.html": b"library"}
        source = {
            "LICENSES/MIT.txt": b"original license",
            replay["DIST_CONFIG"]: b"dist recipe",
            replay["TARBALL"]: b"overlay recipe",
        }
        cargo = {key: ("cargo " + key).encode() for key in replay["CARGO_FILES"]}
        rust = {key: ("rust " + key).encode() for key in replay["RUST_FILES"]}
        source.update(rust)
        source.update({"src/tools/cargo/" + key: body for key, body in cargo.items()})
        pin = pack(self.directory / f"rustc-{version}-src.tar.xz", source)
        self.staging = {"releaseRecords": {self.version: {"signedSourceArchive": pin}}, "archives": []}
        self.members = {
            "cargo": {**cargo, **{"cargo/share/doc/cargo/" + k: v for k, v in cargo.items()}},
            "rust-std": rust.copy(),
            "rustc": {**rust, "rustc/share/doc/rust/README.md": rust["README.md"],
                      "rustc/share/doc/rust/licenses/MIT.txt": source["LICENSES/MIT.txt"],
                      **{"rustc/share/doc/rust/" + k: v for k, v in self.rendered.items()}},
        }
        for component, members in self.members.items():
            members["builder-config"] = config
            self.staging["archives"].append(self.write_package(component))

    def write_package(self, component):
        name = f"{component}-{self.version}-aarch64-apple-darwin.tar.xz"
        return {"name": name, "releaseArchive": pack(self.directory / "published" / name,
                                                    self.members[component])}

    def run_joins(self):
        return replay["release_joins"](self.root, self.staging, self.version, self.rendered, self.hosted)

    def test_stage0_accepts_its_own_configuration(self):
        stage0 = b"earlier bootstrap configuration"
        self.prepare_release("1.97.1", stage0)
        result = self.run_joins()
        self.assertFalse(result["matchedHostedConfiguration"])
        self.assertEqual(result["builderConfig"], replay["identity"](stage0))

    def test_measure_refuses_a_foreign_signer_for_each_detached_signature(self):
        # Supply GnuPG status at the process boundary. The manifest parser,
        # archive/signature pairing, signer check and measure entry point are real.
        staging = {"releaseRecords": {}, "archives": []}
        signatures = {}
        for version in ("1.98.0", "1.97.1"):
            manifest = self.directory / f"channel-rust-{version}.toml"
            source = self.directory / f"rustc-{version}-src.tar.xz"
            for path in (manifest, source):
                signatures[path] = path.with_name(path.name + ".asc")
            tables = []
            for component in ("cargo", "rust-std", "rustc"):
                target = "aarch64-apple-darwin"
                name = f"{component}-{version}-{target}.tar.xz"
                url = "https://example.invalid/dist/" + name
                pin = replay["identity"](name.encode())
                staging["archives"].append({"name": name, "releaseUrl": url, "releaseArchive": pin})
                tables.append(f'[pkg.{component}.target.{target}]\navailable = true\n'
                              f'xz_url = "{url}"\nxz_hash = "{pin["sha256"]}"\n')
                if version == "1.97.1":
                    signatures[self.directory / "published" / name] = self.root / "downloads/stage0" / (name + ".asc")
            manifest.write_text("\n".join(tables))
            staging["releaseRecords"][version] = {"signedManifest": replay["identity"](manifest.read_bytes())}

        record = self.root / "staging.json"
        record.write_text(json.dumps(staging))
        measure = replay["measure"]
        trusted = replay["carrier"].RUST_KEY_FINGERPRINT
        for altered in signatures:
            with self.subTest(archive=altered.name):
                def verify(command, **options):
                    self.assertTrue(options["check"])
                    if command[0] == "gpg":
                        return subprocess.CompletedProcess(command, 0)
                    self.assertEqual(command[0], "gpgv")
                    signature, archive = map(Path, command[-2:])
                    self.assertEqual(signature, signatures[archive])
                    signer = "A" * 40 if archive == altered else trusted
                    status = (f"[GNUPG:] GOODSIG {signer[-16:]} Fixture\n"
                              f"[GNUPG:] VALIDSIG {signer} 2026-01-01 1 0 4 0 1 10 00 {signer}\n")
                    return subprocess.CompletedProcess(command, 0, stdout=status)

                with patch.dict(measure.__globals__, STAGING_RECORD=record,
                                cutoff_configuration=lambda _: self.fail("Unauthenticated input reached the receipt")), \
                     patch.object(subprocess, "run", side_effect=verify), \
                     self.assertRaisesRegex(ValueError, "Signature primary key is the pinned Rust release key"):
                    measure(self.root)

    def test_selected_originals(self):
        result = self.run_joins()
        self.assertTrue(result["matchedHostedConfiguration"])
        self.assertEqual(result["sourceMemberJoins"]["cargo"]["cargo/share/doc/cargo/README.md"],
                         {"sourceMember": "src/tools/cargo/README.md", **replay["identity"](b"cargo README.md")})

    def test_changed_notice_fails_outer_pin_then_member_comparison(self):
        self.members["cargo"]["cargo/share/doc/cargo/README.md"] = b"Cargo README.md"
        altered = self.write_package("cargo")
        with self.assertRaisesRegex(ValueError, r"tar\.xz differs"):
            self.run_joins()
        self.staging["archives"][0] = altered
        with self.assertRaisesRegex(ValueError, r"cargo/share/doc/cargo/README\.md differs"):
            self.run_joins()

    def test_extra_packaged_license(self):
        self.members["rustc"]["rustc/share/doc/rust/licenses/extra.txt"] = b"extra"
        self.staging["archives"][2] = self.write_package("rustc")
        with self.assertRaisesRegex(ValueError, "selected paths differs"):
            self.run_joins()

    def test_missing_source_license_in_distribution(self):
        del self.members["rustc"]["rustc/share/doc/rust/licenses/MIT.txt"]
        self.staging["archives"][2] = self.write_package("rustc")
        with self.assertRaisesRegex(ValueError, "Missing members .*MIT.txt"):
            self.run_joins()

    def test_changed_bootstrap_configuration(self):
        self.hosted += b"!"
        with self.assertRaisesRegex(ValueError, "hosted bootstrap.toml differs"):
            self.run_joins()

    def test_one_archive_has_a_different_configuration(self):
        self.members["rust-std"]["builder-config"] += b"!"
        self.staging["archives"][1] = self.write_package("rust-std")
        with self.assertRaisesRegex(ValueError, "rust-std builder-config differs"):
            self.run_joins()

    def test_changed_rendered_report(self):
        self.rendered["COPYRIGHT-library.html"] += b"!"
        with self.assertRaisesRegex(ValueError, "COPYRIGHT-library.html differs"):
            self.run_joins()


if __name__ == "__main__":
    unittest.main()
