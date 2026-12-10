"""Verify direct notice membership for the twelve outputs of the original A11 run."""

import argparse
import hashlib
import importlib.util
import io
import json
import re
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTROLLER = ROOT / ".github/treesitter027-producer"
RECORD = ROOT / "docs/measurements/treesitter027-direct-notices-2026-12-09.json"
BLOBS = ROOT / "docs/measurements/artifact-identities-2026-10-21"
SOURCE = "6070dbfefd326bd735e5683eb128cc1b57dad0c0"
RUN = 48322679372
HEAD = "7d8a15d286cd1a9095a2fdf319b0cf5f86653100"
SOURCE_ARCHIVE = "ae938ad46922cecb97eb3f1ec315aa39d9f4443ed3af62a24bd244a93e9321c9"
INDEX = "fdba22ab81aaef1d2539caeb6f894d86bb563786a5b40ee240862dc58e609eb2"
RECEIPT = "707263a834e0adcde3718d2b42f5b757c2e72242b8325e72e66c6f6043b3aae9"
# Sorted projection of (sourcePath, bytes, sha256) from authenticated OUTPUTS.json.
IDENTITIES = "13e6ffc73fc86925fddda5b5e5239a4b46263eecbab2f65491d2cce4a225b456"
WEB = "lib/binding_web/"
CLI = "target/aarch64-apple-darwin/release/tree-sitter"
MIT = "LICENSE"
ICU = "lib/src/unicode/LICENSE"
MUSL = "lib/src/wasm-stdlib/libc/LICENSE"
STDLIB = "lib/src/wasm-stdlib/"
WITNESS_PROJECTION = "1475a50c6359fd1c9f64e7be8946dfc81022d1ddad065a35a7b2e154be08456e"
WITNESSES = ("icuLead3", "icuLead4", "scannerModule", "muslAlphaTable")
# The ESM phases write the last release/debug Wasm to each shared format destination.
ROUTES = {
    CLI: ("rust-cli", "original-rust-cli"),
    "libtree-sitter.a": ("make-library", "original-c-make"),
    "libtree-sitter.dylib": ("make-library", "original-c-make"),
    "tree-sitter.pc": ("pkg-config", "original-c-make"),
    "build/static/libtree-sitter.a": ("cmake-library", "original-cmake-static-build"),
    "build/shared/libtree-sitter.dylib": (
        "cmake-library",
        "original-cmake-shared-build",
    ),
}
for directory, mode in [("", "release"), ("debug/", "debug")]:
    for ext, fmt, route in [
        ("js", "esm", "js-wrapper"),
        ("cjs", "cjs", "js-wrapper"),
        ("wasm", "esm", "browser-wasm"),
    ]:
        ROUTES[f"{WEB}{directory}web-tree-sitter.{ext}"] = (
            route,
            f"original-{fmt}-{mode}",
        )


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def projection_hash(value):
    return sha(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def read(path):
    return json.loads(path.read_bytes())


def original_notices():
    inventory = read(BLOBS / "wasm-toolchain.json")["observations"][
        "retainedNoticeInputs"
    ]
    notices = {}
    for entry in inventory:
        source = entry["sourceMember"]
        body = (BLOBS / entry["file"]).read_bytes()
        need(
            entry["source"]
            == f"https://github.com/tree-sitter/tree-sitter/blob/{SOURCE}/{source}"
            and len(body) == entry["bytes"]
            and sha(body) == entry["sha256"],
            "Original notice identity differs",
        )
        notices[source] = {k: entry[k] for k in ("file", "bytes", "sha256")}
    need(
        len(inventory) == 3 and set(notices) == {MIT, ICU, MUSL},
        "Original notice partition",
    )
    return notices


def check_record(record):
    need(
        record["capture"]
        == {
            "run": RUN,
            "attempt": 1,
            "head": HEAD,
            "indexSHA256": INDEX,
            "recoveryReceiptSHA256": RECEIPT,
        }
        and record["source"] == {"commit": SOURCE, "archiveSHA256": SOURCE_ARCHIVE},
        "Original source or capture identity differs",
    )
    need(record["noticeBlobs"] == original_notices(), "Original notice binding differs")
    rows = record["outputs"]
    need(
        len(rows) == len(ROUTES) and {r["sourcePath"] for r in rows} == set(ROUTES),
        "Missing, duplicate or unexpected output",
    )
    identities = [
        {k: r[k] for k in ("sourcePath", "bytes", "sha256")}
        for r in sorted(rows, key=lambda x: x["sourcePath"])
    ]
    need(projection_hash(identities) == IDENTITIES, "Captured output identity differs")
    for row in rows:
        route, phase = ROUTES[row["sourcePath"]]
        need(
            (row["route"], row["phase"]) == (route, phase), "Wrong build path or writer"
        )
        unicode = route in ("rust-cli", "cmake-library", "make-library", "browser-wasm")
        scanner = route in ("rust-cli", "cmake-library")
        expected = [MIT] + ([ICU] if unicode else []) + ([MUSL] if scanner else [])
        need(row["directNoticeSources"] == expected, "Wrong direct notice association")
        offsets = row["firstByteOffsets"]
        need(set(offsets) == set(WITNESSES), "Missing byte witness")
        for key, present in zip(
            WITNESSES, (unicode, unicode, scanner, scanner or route == "browser-wasm")
        ):
            pos = offsets[key]
            need(
                (type(pos) is int and 0 <= pos < row["bytes"])
                if present
                else pos is None,
                "Byte witness disagrees with source route",
            )

    offsets_by_path = {r["sourcePath"]: r["firstByteOffsets"] for r in rows}
    need(
        projection_hash([record["byteWitnesses"], offsets_by_path])
        == WITNESS_PROJECTION,
        "Published byte witnesses differ from original replay",
    )


def capture_rows(received):
    cap = received / "capture"
    need(
        sha((received / "RECOVERY.json").read_bytes()) == RECEIPT
        and sha((cap / "CAPTURE-INDEX.json").read_bytes()) == INDEX,
        "Wrong original recovery",
    )
    spec = importlib.util.spec_from_file_location(
        "tree_capture", CONTROLLER / "validate-capture.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError("Original capture validator unavailable")
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    proof = validator.validate(
        cap, read(CONTROLLER / "native-inputs.json"), str(RUN), "1", HEAD
    )
    need(
        proof == read(received / "RECOVERY.json")["producerObservation"]
        and proof.get("acceptedOriginalProducerObservation") is True,
        "Capture validation differs",
    )
    return cap, read(cap / "OUTPUTS.json")["records"]


def source_witnesses(archive, notices):
    with archive.open("rb") as stream:
        compressed = stream.read(1020822 + 1)
    need(sha(compressed) == SOURCE_ARCHIVE, "Wrong original source archive")
    with tarfile.open(fileobj=io.BytesIO(compressed), mode="r:gz") as tar:

        def body(name):
            member = tar.getmember(f"tree-sitter-{SOURCE}/{name}")
            need(member.isfile(), "Expected source file")
            stream = tar.extractfile(member)
            if stream is None:
                raise ValueError("Unreadable source member")
            with stream:
                return stream.read()

        for name, entry in notices.items():
            need(
                body(name) == (BLOBS / entry["file"]).read_bytes(),
                "Notice differs from source",
            )
        utf = body("lib/src/unicode/utf8.h")
        tables = []
        for width in (3, 4):
            pattern = rb'^#define U8_LEAD%d_T1_BITS "((?:\\x[0-9A-Fa-f]{2})+)"$' % width
            (literal,) = re.findall(pattern, utf, re.MULTILINE)
            tables.append(bytes.fromhex(literal.replace(b"\\x", b"").decode()))
        header = body(STDLIB + "external_scanner_stdlib.h")
        array = re.fullmatch(
            rb"unsigned char STDLIB_WASM\[\] = \{([\s\S]+?)\};\s*"
            rb"unsigned int STDLIB_WASM_LEN = (\d+);\s*",
            header,
        )
        if array is None:
            raise ValueError("Missing generated scanner module")
        module = bytes(int(x.strip(), 16) for x in array[1].strip().split(b","))
        need(
            len(module) == int(array[2]) and module.startswith(b"\0asm\x01\0\0\0"),
            "Generated scanner module framing",
        )
        alpha = bytes(
            int(x)
            for x in body(STDLIB + "libc/ctype/alpha.h")
            .strip()
            .rstrip(b",")
            .split(b",")
        )
        need(
            alpha in module
            and b'"alpha.h"' in body(STDLIB + "libc/ctype/iswalpha.c")
            and b'"./libc/ctype/iswalpha.c"' in body(STDLIB + "libc.c"),
            "Vendored table inclusion",
        )
        return (
            dict(zip(WITNESSES, [*tables, module, alpha])),
            body("lib/tree-sitter.pc.in"),
            body("docs/src/assets/js/playground.js"),
        )


def check_build_paths(cap, outputs, template, playground):
    phases = {x["phase"]: x for x in read(cap / "PHASES.json")}
    for phase in (
        "original-c-make",
        "original-cmake-static-build",
        "original-cmake-shared-build",
    ):
        log = (cap / (phase + ".log")).read_text()
        for member in ("lexer.c", "query.c", "wasm_store.c"):
            lines = [
                line
                for line in log.splitlines()
                if " -c " in line and "lib/src/" + member in line
            ]
            need(
                lines
                and all(
                    ("-DTREE_SITTER_FEATURE_WASM" in line) == ("cmake" in phase)
                    for line in lines
                ),
                "Native compile feature evidence differs",
            )
    need(
        "--features=wasm" in phases["original-rust-cli"]["argv"],
        "CLI Wasm feature missing",
    )
    for phase in (
        "original-cjs-release",
        "original-cjs-debug",
        "original-esm-release",
        "original-esm-debug",
    ):
        log = (cap / (phase + ".log")).read_text()
        need(
            "cargo xtask build-wasm" in log
            and "node script/build.js" in log
            and ("CJS=true" in phases[phase]["argv"]) == ("-cjs-" in phase),
            "Web build path differs",
        )
    substitutions = {
        "CMAKE_INSTALL_PREFIX": "/usr/local",
        "CMAKE_INSTALL_LIBDIR": "lib",
        "CMAKE_INSTALL_INCLUDEDIR": "include",
        "PROJECT_VERSION": "0.27.0",
        "PROJECT_DESCRIPTION": "An incremental parsing system for programming tools",
        "PROJECT_HOMEPAGE_URL": "https://tree-sitter.github.io/tree-sitter/",
    }
    for key, value in substitutions.items():
        template = template.replace(f"@{key}@".encode(), value.encode())
    need(template == outputs["tree-sitter.pc"], "pkg-config template differs")
    embedded = read(cap / "EMBEDDED-INPUTS.json")["conditionalEmbeddedInputs"]
    resources = {"docs/src/assets/js/playground.js": playground}
    for ext in ("js", "wasm"):
        name = WEB + "web-tree-sitter." + ext
        resources[name] = outputs[name]
    for name, data in resources.items():
        (entry,) = [e for e in embedded if e["path"] == name]
        need(
            entry["exists"] and sha(data) == entry["sha256"] and data in outputs[CLI],
            "CLI playground resource differs",
        )
    for name, data in outputs.items():
        if ROUTES[name][0] == "js-wrapper":
            wasm = outputs[name.rsplit(".", 1)[0] + ".wasm"]
            need(
                b"web-tree-sitter.wasm" in data and wasm not in data,
                "Expected external Wasm",
            )
    need(
        b"/emscripten/system/lib/libc/musl/src/ctype/iswalpha.c"
        in outputs[WEB + "debug/web-tree-sitter.wasm"],
        "Missing debug Emscripten libc source evidence",
    )


def replay(received, archive):
    cap, rows = capture_rows(received)
    notices = original_notices()
    witnesses, template, playground = source_witnesses(archive, notices)
    outputs = {
        r["sourcePath"]: (cap / "outputs" / r["sourcePath"]).read_bytes() for r in rows
    }
    check_build_paths(cap, outputs, template, playground)
    evidence = []
    for r in rows:
        name = r["sourcePath"]
        data = outputs[name]
        need(
            len(data) == r["bytes"] and sha(data) == r["sha256"],
            "Output changed during replay",
        )
        offsets = {k: data.find(v) for k, v in witnesses.items()}
        sources = [MIT]
        if offsets["icuLead3"] >= 0 and offsets["icuLead4"] >= 0:
            sources.append(ICU)
        if offsets["scannerModule"] >= 0:
            sources.append(MUSL)
        route, phase = ROUTES[name]
        evidence.append(
            {
                **{k: r[k] for k in ("sourcePath", "bytes", "sha256")},
                "phase": phase,
                "route": route,
                "directNoticeSources": sources,
                "firstByteOffsets": {
                    k: None if pos < 0 else pos for k, pos in offsets.items()
                },
            }
        )
    record = {
        "source": {"commit": SOURCE, "archiveSHA256": SOURCE_ARCHIVE},
        "capture": {
            "head": HEAD,
            "run": RUN,
            "attempt": 1,
            "indexSHA256": INDEX,
            "recoveryReceiptSHA256": RECEIPT,
        },
        "noticeBlobs": notices,
        "byteWitnesses": {
            k: {"bytes": len(v), "sha256": sha(v)} for k, v in witnesses.items()
        },
        "outputs": evidence,
    }
    check_record(record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path, default=RECORD)
    parser.add_argument(
        "--replay", nargs=2, type=Path, metavar=("RECEIVED", "SOURCE_TAR_GZ")
    )
    parser.add_argument(
        "--emit", action="store_true", help="print the aggregate replay record"
    )
    args = parser.parse_args()
    if args.emit and not args.replay:
        parser.error("--emit requires --replay")
    if args.replay:
        observed = replay(*args.replay)
        if args.emit:
            print(json.dumps(observed, indent=2))
            return
        need(observed == read(args.record), "Record differs from authenticated replay")
    else:
        check_record(read(args.record))
    print(
        "Verified direct notices for 12 outputs"
        + (" against authenticated capture" if args.replay else " (public record)")
    )


if __name__ == "__main__":
    main()
