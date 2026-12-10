"""Small synthetic archives exercise semantic checks after the compressed hash matches."""
import io
import runpy
import tarfile
import tempfile
import unittest
from pathlib import Path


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
        self.version = "1.98.0"
        self.hosted = b"actual hosted configuration"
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
        pin = pack(self.directory / "rustc-1.98.0-src.tar.xz", source)
        self.staging = {"releaseRecords": {self.version: {"signedSourceArchive": pin}}, "archives": []}
        self.members = {
            "cargo": {**cargo, **{"cargo/share/doc/cargo/" + k: v for k, v in cargo.items()}},
            "rust-std": rust.copy(),
            "rustc": {**rust, "rustc/share/doc/rust/README.md": rust["README.md"],
                      "rustc/share/doc/rust/licenses/MIT.txt": source["LICENSES/MIT.txt"],
                      **{"rustc/share/doc/rust/" + k: v for k, v in self.rendered.items()}},
        }
        for component, members in self.members.items():
            members["builder-config"] = self.hosted
            self.staging["archives"].append(self.write_package(component))

    def write_package(self, component):
        name = f"{component}-{self.version}-aarch64-apple-darwin.tar.xz"
        return {"name": name, "releaseArchive": pack(self.directory / "published" / name,
                                                    self.members[component])}

    def run_joins(self):
        return replay["release_joins"](self.root, self.staging, self.version, self.rendered, self.hosted)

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
