"""Replay the selected R1/R2 archive-member joins against retained original inputs."""
import argparse
import gzip
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CARRIER = ROOT / ".github/native-rust198"
sys.path.insert(0, str(CARRIER))
import carrier

TERMINAL_RECORD = ROOT / "docs/measurements/rust198-original-producer-2026-12-07.json"
STAGING_RECORD = ROOT / "docs/measurements/rust1980-1971-publisher-staging-2026-12-07.json"
GENERATED_RECORD = ROOT / "docs/measurements/rust-generated-copyright-replay-2026-12-09.json"
TARGET = "aarch64-apple-darwin"
STAGING = STAGING_RECORD.stem
GENERATED = GENERATED_RECORD.stem
DIST_CONFIG = "src/bootstrap/src/core/build_steps/dist.rs"
TARBALL = "src/bootstrap/src/utils/tarball.rs"
RUST_FILES = ("COPYRIGHT", "LICENSE-APACHE", "LICENSE-MIT", "README.md")
CARGO_FILES = ("LICENSE-APACHE", "LICENSE-MIT", "LICENSE-THIRD-PARTY", "README.md")
LICENSES = "rustc/share/doc/rust/licenses/"
HTML = "rustc/share/doc/rust/"


def equal(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label} differs")


def identity(body):
    return {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}


def load_record(path):
    return json.loads(path.read_bytes())


def package_members(path, pin, names, directory=None):
    """Authenticate the compressed input before reading selected regular members."""
    result = {}
    prefix = path.name[:-len(".tar.xz")] + "/"
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        equal({"bytes": stream.tell(), "sha256": digest.hexdigest()}, pin, path.name)
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r|xz") as archive:
            for member in archive:
                if not member.name.startswith(prefix):
                    continue
                key = member.name[len(prefix):]
                if key not in names and not (directory and key.startswith(directory)):
                    continue
                if not member.isfile() or key in result:
                    raise ValueError(f"Invalid or duplicate regular member {member.name}")
                result[key] = archive.extractfile(member).read()
    if names - result.keys():
        raise ValueError(f"Missing members in {path.name}: {sorted(names - result.keys())}")
    return result


def cutoff_configuration(custody):
    record = load_record(TERMINAL_RECORD)
    receipts = record["receipts"]
    pin = receipts["artifact"]
    directory = custody / "run-47777785353/terminal"
    log = (directory / "producer.log").read_bytes()
    equal(identity(log), receipts["originalJobLog"], "job log")
    path = directory / (pin["name"] + ".zip")
    with path.open("rb") as stream, zipfile.ZipFile(stream) as archive:
        stream.seek(0)
        equal(identity(stream.read()), {k: pin[k] for k in ("bytes", "sha256")}, path.name)
        manifest = json.loads(archive.read("MANIFEST.json"))
        for name, binding in receipts["boundFiles"].items():
            equal(identity(archive.read(name)), binding, name)
        equal(sorted(archive.namelist()), sorted(["MANIFEST.json"] + [
            row["uploadedAs"] for row in manifest["files"]
        ]), "receipt inventory")
        for row in manifest["files"]:
            body = archive.read(row["uploadedAs"])
            if row["uploadedAs"].endswith(".gz"):
                body = gzip.decompress(body)
            equal(identity(body), {k: row[k] for k in ("bytes", "sha256")}, row["file"])
        build = json.loads(archive.read("BUILD.json"))
        prep = json.loads(archive.read("PREPARE.json"))
        profile = carrier.validate_profile(json.loads((CARRIER / "profile.json").read_bytes()))
        equal(prep["verification"]["inputs"], record["source"]["verifiedInputs"], "hosted inputs")
        equal(build["context"], prep["context"], "run context")
        equal(build["context"]["GITHUB_SHA"], record["run"]["head"], "run head")
        window = build["window"]
        equal(window, carrier.window(profile["budget"], prep["jobStartEpoch"],
                                     window["windowStartEpoch"]), "budget window")
        dist, = [phase for phase in build["phases"] if phase["phase"] == "original-dist"]
        equal(dist["argv"], profile["dist"], "original command")
        equal(dist["deadlineEpoch"], window["windowEndEpoch"], "dist deadline")
        equal(dist["startEpoch"] < dist["deadlineEpoch"] <= dist["stopEpoch"], True, "dist cutoff")
        equal(carrier.classify(build), "budget-exhausted", "original attempt classification")
        cleanup, = [json.loads(line.split(" ", 1)[1]) for line in log.decode().splitlines()
                    if re.match(r'^\S+ \{"buildAccountStop":', line)]
        equal(cleanup["context"], build["context"], "cleanup context")
        equal(cleanup["namespaceRemoved"], True, "namespace removal")
        equal(len(cleanup["volumeRemoval"]["deleted"]), 1, "removed volumes")
        equal(cleanup["buildAccountStop"]["quiescent"], True, "cleanup census")
        equal(dist["endEpoch"] <= cleanup["endEpoch"] <= window["latestJobEndEpoch"], True,
              "cleanup inside budget")
        return archive.read("build-files/bootstrap.toml")


def verify_signatures(custody, staging):
    directory = custody / STAGING
    with tempfile.TemporaryDirectory() as temporary:
        keyring = Path(temporary) / "rust.gpg"
        key = (CARRIER / "rust-release-key.asc").read_bytes()
        equal(hashlib.sha256(key).hexdigest(), carrier.RUST_KEY_SHA256, "Rust release key")
        subprocess.run(["gpg", "--homedir", temporary, "--batch", "--dearmor", "--output",
                        str(keyring)], input=key, check=True)
        for version, release in staging["releaseRecords"].items():
            manifest = directory / f"channel-rust-{version}.toml"
            equal(identity(manifest.read_bytes()), release["signedManifest"], manifest.name)
            source = directory / f"rustc-{version}-src.tar.xz"
            signed = [(path, directory / (path.name + ".asc")) for path in (manifest, source)]
            components = ("cargo", "rust-std", "rustc")
            rows = carrier.manifest_hashes(manifest.read_text(), components)
            for component in components:
                name = f"{component}-{version}-{TARGET}.tar.xz"
                row, = [r for r in staging["archives"] if r["name"] == name]
                equal(rows[component]["xz_url"], row["releaseUrl"], name + " URL")
                equal(rows[component]["xz_hash"], row["releaseArchive"]["sha256"], name)
                if version == "1.97.1":
                    signed.append((directory / "published" / name,
                                   custody / "downloads/stage0" / (name + ".asc")))
            for archive, signature in signed:
                check = subprocess.run(["gpgv", "--homedir", temporary, "--keyring", str(keyring),
                                        "--status-fd", "1", str(signature), str(archive)],
                                       capture_output=True, check=True, text=True)
                carrier.parse_gpg_status(check.stdout)


def release_joins(custody, staging, version, rendered, hosted_config):
    directory = custody / STAGING
    source_path = directory / f"rustc-{version}-src.tar.xz"
    source_names = set(RUST_FILES) | {"src/tools/cargo/" + key for key in CARGO_FILES}
    recipe_names = (DIST_CONFIG, TARBALL)
    source = package_members(source_path, staging["releaseRecords"][version]["signedSourceArchive"],
                             source_names.union(recipe_names), "LICENSES/")
    licenses = {k[len("LICENSES/"):] for k in source if k.startswith("LICENSES/")}
    if not licenses:
        raise ValueError("Empty signed source license directory")
    records = {}
    configs = {}
    for component in ("cargo", "rust-std", "rustc"):
        name = f"{component}-{version}-{TARGET}.tar.xz"
        row, = [r for r in staging["archives"] if r["name"] == name]
        if component == "cargo":
            joins = {k: "src/tools/cargo/" + k for k in CARGO_FILES}
            joins.update({"cargo/share/doc/cargo/" + k: v for k, v in list(joins.items())})
        else:
            joins = {key: key for key in RUST_FILES}
        extra = set()
        if component == "rustc":
            joins[HTML + "README.md"] = "README.md"
            joins.update({LICENSES + k: "LICENSES/" + k for k in licenses})
            extra = {HTML + k for k in rendered}
        members = package_members(directory / "published" / name, row["releaseArchive"],
                                  set(joins) | extra | {"builder-config"},
                                  LICENSES if component == "rustc" else None)
        equal(set(members), set(joins) | extra | {"builder-config"}, name + " selected paths")
        configs[component] = members["builder-config"]
        for key, original in joins.items():
            equal(members[key], source[original], name + "/" + key)
        for key in extra:
            equal(members[key], rendered[key[len(HTML):]], name + "/" + key)
        records[component] = {key: {"sourceMember": original, **identity(members[key])}
                              for key, original in sorted(joins.items())}
    for component, config in configs.items():
        equal(config, configs["rustc"], f"{version} {component} builder-config")
    if version == "1.98.0":
        equal(configs["rustc"], hosted_config, "1.98.0 hosted bootstrap.toml")
    return {"builderConfig": identity(configs["rustc"]),
            "matchedHostedConfiguration": configs["rustc"] == hosted_config,
            "packagingRecipe": {key: identity(source[key]) for key in recipe_names},
            "sourceMemberJoins": records, "retainedGeneratorOutputs": {
                key: identity(body) for key, body in sorted(rendered.items())}}


def measure(custody):
    staging = load_record(STAGING_RECORD)
    verify_signatures(custody, staging)
    generated = load_record(GENERATED_RECORD)
    hosted = cutoff_configuration(custody)
    result = {}
    for version, key in (("1.98.0", "rust198"), ("1.97.1", "rust1971")):
        folder = custody / GENERATED / "generator" / (key + "-native-render")
        rendered = {}
        for name in ("COPYRIGHT.html", "COPYRIGHT-library.html"):
            pin = generated["releases"][version]["reports"][name]
            body = (folder / name).read_bytes()
            equal(identity(body), {k: pin[k] for k in ("bytes", "sha256")}, str(name))
            rendered[name] = body
        result[version] = release_joins(custody, staging, version, rendered, hosted)
    return {"target": TARGET, "releases": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("custody", type=Path, help="directory holding the retained A06 bundles")
    print(json.dumps(measure(parser.parse_args().custody), indent=2))
