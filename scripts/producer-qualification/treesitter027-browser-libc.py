"""Offline A12 replay against the original A11 recovery and Emscripten source tarball."""

import argparse
import base64
import gzip
import importlib.util
import io
import json
import posixpath
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "a11_notices", HERE / "treesitter027-direct-notices.py"
)
if spec is None or spec.loader is None:
    raise ImportError("A11 capture validator unavailable")
A11 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A11)
RECORD = A11.BLOBS / "wasm-toolchain.json"
REV = "09f52557f0d48b65b8c724853ed8f4e8bf80e669"
SOURCE_SHA = "f34167d75a3ae556d0a8cf4803c4e78c347e6f39d3afcc93cb201201afa3e2e3"
LIBC = "system/lib/libc/"
MUSL = LIBC + "musl/"
ALLOC = "system/lib/dlmalloc.c"
RELEASE = A11.WEB + "web-tree-sitter.wasm"
DEBUG = A11.WEB + "debug/web-tree-sitter.wasm"
DIRECT_HEADERS = (
    MUSL + "src/stdio/putc.h",
    MUSL + "src/internal/pthread_impl.h",
    MUSL + "include/math.h",
)
ATOMIC = "sysroot/include/atomic_arch.h"
ATOMIC_SOURCE = MUSL + "arch/emscripten/atomic_arch.h"
MEMBERS = ("emscripten-mac-arm64", "emsdk-source", "source")
sha = A11.sha
need = A11.need


def installed_sources(cap, archive):
    with archive.open("rb") as f:
        compressed = f.read(34344232 + 1)
    need(sha(compressed) == SOURCE_SHA, "Unknown Emscripten source archive")
    catalog = A11.read(cap / "EMSDK-INSTALLED-IDENTITIES.json")["catalog"]
    prefix = "upstream/emscripten/"
    installed = {
        r["path"][len(prefix) :]: r
        for r in catalog["entries"]
        if r["type"] == "file" and r["path"].startswith(prefix)
    }

    def match(name, data):
        row = installed[name]
        need(
            (len(data), sha(data)) == (row["bytes"], row["sha256"]),
            "Installed source differs: " + name,
        )

    match("emscripten-revision.txt", (REV + "\n").encode())
    match("emscripten-version.txt", b'"4.0.15"\n')
    extra = {
        "emcc.py",
        "tools/system_libs.py",
        "tools/link.py",
        "LICENSE",
        "AUTHORS",
        ALLOC,
    }
    source = {}
    with tarfile.open(fileobj=io.BytesIO(compressed), mode="r:gz") as t:
        for member in t:
            root, _, name = member.name.partition("/")
            need(root == "emscripten-" + REV, "Unknown source root")
            if member.isfile() and (name.startswith(LIBC) or name in extra):
                need(name not in source, "Duplicate source member")
                stream = t.extractfile(member)
                if stream is None:
                    raise ValueError("Unreadable source member")
                with stream:
                    data = stream.read()
                match(name, data)
                source[name] = data
    need(
        set(source) == extra | {n for n in installed if n.startswith(LIBC)},
        "SDK libc source inventory differs",
    )
    match("cache/" + ATOMIC, source[ATOMIC_SOURCE])
    rows = [
        [n, len(b), sha(b)] for n, b in sorted(source.items()) if n.startswith(LIBC)
    ]
    return source, {
        "catalogSHA256": catalog["catalogSHA256"],
        "libcFiles": len(rows),
        "sortedPathSizeDigestSHA256": A11.projection_hash(rows),
        "muslVersion": source[MUSL + "VERSION"].decode().strip(),
        "emccSHA256": sha(source["emcc.py"]),
        "systemLibsSHA256": sha(source["tools/system_libs.py"]),
        "linkDriverSHA256": sha(source["tools/link.py"]),
    }


def uleb(data, pos):
    value = 0
    for shift in range(0, 35, 7):
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, pos
    raise ValueError("Invalid Wasm u32")


def wasm_sections(body):
    need(body[:8] == b"\0asm\x01\0\0\0", "Expected WebAssembly v1")
    pos = 8
    sections = {}
    while pos < len(body):
        kind = body[pos]
        size, start = uleb(body, pos + 1)
        pos = start + size
        need(pos <= len(body), "Truncated Wasm section")
        if kind:
            need(kind not in sections, "Duplicate Wasm section")
            sections[kind] = (start, pos)
    return sections


def browser_output(body, source):
    sections = wasm_sections(body)
    start, end = sections[11]
    offsets = {}
    for table, unit in [("alpha", "iswalpha"), ("punct", "iswpunct")]:
        key = MUSL + "src/ctype/"
        need(
            f'#include "{table}.h"'.encode() in source[key + unit + ".c"],
            "Missing musl table include",
        )
        binary = bytes(
            int(x) for x in source[key + table + ".h"].strip().rstrip(b",").split(b",")
        )
        pos = body.find(binary, start, end)
        need(pos >= 0, "Entire musl table absent from Wasm data section")
        offsets[table] = {"bytes": len(binary), "sha256": sha(binary), "offset": pos}
    start, end = sections[7]
    count, pos = uleb(body, start)
    names = set()
    for _ in range(count):
        size, pos = uleb(body, pos)
        name = body[pos : pos + size].decode()
        pos += size
        kind = body[pos]
        _, pos = uleb(body, pos + 1)
        if kind == 0:
            names.add(name)
    selected = ["calloc", "free", "iswalpha", "iswpunct", "malloc", "realloc"]
    need(
        pos == end and set(selected) <= names,
        "Missing selected browser function exports",
    )
    return {"muslDataTables": offsets, "observedFunctionExports": selected}


def live_header_rows(table, spans, selected):
    """Select positive-width line rows in the owning CU's live code ranges."""
    dirs = {0: "/emsdk/emscripten"}
    for index, name in re.findall(
        r'include_directories\[\s*(\d+)\] = "([^"]+)"', table
    ):
        dirs[int(index)] = posixpath.join(dirs[0], name)
    files = {}
    for index, name, directory in re.findall(
        r'file_names\[\s*(\d+)\]:\s+name: "([^"]+)"\s+dir_index: (\d+)', table
    ):
        path = posixpath.normpath(posixpath.join(dirs[int(directory)], name))
        if path in selected:
            files[int(index)] = selected[path]
    rows = re.findall(
        r"^(0x[0-9a-f]+)\s+(\d+)\s+(\d+)\s+(\d+) ([^\n]*)$", table, re.MULTILINE
    )
    for position in range(len(rows) - 1):
        address, line, column, index, flags = rows[position]
        start, stop = int(address, 16), int(rows[position + 1][0], 16)
        header = files.get(int(index))
        if header is None or int(line) == 0 or "end_sequence" in flags or stop <= start:
            continue
        for low, high in spans:
            if low <= start < high:
                yield (
                    header,
                    (start, min(stop, high), int(line), int(column), low, high),
                )
                break


def header_evidence(observed, source):
    headers = []
    for path in (*DIRECT_HEADERS, "EM_CACHE/" + ATOMIC):
        per_unit = observed[path]
        need(bool(per_unit), "Missing live debug header rows: " + path)
        entry = {"lineTablePath": path, "units": []}
        all_rows = []
        for unit, rows in sorted(per_unit.items()):
            ordered = sorted(rows)
            address, end, line, column, low, high = ordered[0]
            entry["units"].append(
                {
                    "unit": unit,
                    "rowCount": len(rows),
                    "firstRow": {
                        "address": address,
                        "endExclusive": end,
                        "line": line,
                        "column": column,
                        "unitRange": [low, high],
                    },
                }
            )
            all_rows.extend([unit, *r] for r in ordered)
        entry["rowsSHA256"] = A11.projection_hash(all_rows)
        member = path if path in DIRECT_HEADERS else ATOMIC_SOURCE
        identity = {
            "member": member,
            "bytes": len(source[member]),
            "sha256": sha(source[member]),
        }
        entry["source"] = identity if path in DIRECT_HEADERS else None
        if entry["source"] is None:
            entry["installedCacheSeed"] = {
                "path": "upstream/emscripten/cache/" + ATOMIC,
                "matchingSource": identity,
            }
        headers.append(entry)
    return headers


def debug_units(tool, module, code_bytes, source, cache):
    # Limit the dump to compilation-unit DIEs; retain project-relative names only.
    text = subprocess.check_output(
        [tool, "--debug-info", "--recurse-depth=0", str(module)], text=True, timeout=60
    )
    dump = subprocess.check_output(
        [tool, "--debug-line", str(module)], text=True, timeout=60
    )
    parts = re.split(r"^debug_line\[(0x[0-9a-f]+)\]$", dump, flags=re.MULTILINE)
    tables = {int(offset, 16): body for offset, body in zip(parts[1::2], parts[2::2])}
    selected = {"/emsdk/emscripten/" + h: h for h in DIRECT_HEADERS}
    selected[posixpath.join(cache, ATOMIC)] = "EM_CACHE/" + ATOMIC
    observed = {path: {} for path in selected.values()}
    with_code, other = [], []
    for unit in text.split("DW_TAG_compile_unit")[1:]:
        name = re.search(r'DW_AT_name\s+\("/emsdk/emscripten/([^"]+)"\)', unit)
        if name is None or not (name[1].startswith(LIBC) or name[1] == ALLOC):
            continue
        need(name[1] in source, "Unknown SDK compilation unit")
        spans = re.findall(r"\[(0x[0-9a-f]+), (0x[0-9a-f]+)\)", unit)
        low = re.search(r"DW_AT_low_pc\s+\((0x[0-9a-f]+)\)", unit)
        high = re.search(r"DW_AT_high_pc\s+\((0x[0-9a-f]+)\)", unit)
        if low and high:
            spans.append((low[1], high[1]))
        live = [
            (int(a, 16), int(b, 16))
            for a, b in spans
            if 1 < int(a, 16) < int(b, 16) <= code_bytes
        ]
        (with_code if live else other).append(name[1])
        if live:
            stmt = re.search(r"DW_AT_stmt_list\s+\((0x[0-9a-f]+)\)", unit)
            if stmt is None or not re.search(
                r'DW_AT_comp_dir\s+\("/emsdk/emscripten"\)', unit
            ):
                raise ValueError("Unknown debug line context")
            for path, row in live_header_rows(tables[int(stmt[1], 16)], live, selected):
                observed[path].setdefault(name[1], []).append(row)
    need(
        ALLOC in with_code
        and MUSL + "src/ctype/iswalpha.c" in with_code
        and MUSL + "src/ctype/iswpunct.c" in with_code,
        "Missing live allocator or musl debug ranges",
    )
    return {
        "withCodeRange": sorted(with_code),
        "withoutObservedCodeRange": sorted(other),
    }, header_evidence(observed, source)


def phase_inputs(cap):
    phases = A11.read(cap / "PHASES.json")
    web = [
        p
        for p in phases
        if p["phase"]
        in (
            "original-cjs-release",
            "original-cjs-debug",
            "original-esm-release",
            "original-esm-debug",
        )
    ]
    need(
        [p["phase"] for p in web]
        == [
            "original-cjs-release",
            "original-cjs-debug",
            "original-esm-release",
            "original-esm-debug",
        ],
        "Unknown phase order",
    )
    contexts = set()
    for phase in web:
        context = [phase["cwd"]]
        for key in ("EMSDK", "EM_CACHE"):
            values = [
                arg[len(key) + 1 :]
                for arg in phase["argv"]
                if arg.startswith(key + "=")
            ]
            need(
                len(values) == 1 and Path(values[0]).is_absolute(),
                "Missing SDK or cache in browser phase",
            )
            context.append(values[0])
        contexts.add(tuple(context))
    need(
        len(contexts) == 1, "Browser phases used different build roots, SDKs or caches"
    )
    records = []
    for p in web:
        name = p["phase"]
        log = (cap / (name + ".log")).read_bytes()
        debug = name.endswith("-debug")
        need(
            p["success"]
            and sha(log) == p["log"]["sha256"]
            and ("CJS=true" in p["argv"]) == name.startswith("original-cjs-")
            and p["argv"][-3:] == ["npm", "run", "build:debug" if debug else "build"]
            and b"cargo xtask build-wasm" in log
            and b"emcc: warning:" in log,
            "Unknown web build",
        )
        found = re.findall(
            rb"generating system library: (sysroot/lib/wasm32-emscripten/pic/"
            rb"(?:libc|libdlmalloc)(?:-debug)?\.a)\.\.\.[^\n]*\n"
            rb"system_libs:INFO: compiled (\d+) inputs[^\n]*\ncache:INFO:  - ok",
            log,
        )
        prefix = "sysroot/lib/wasm32-emscripten/pic/"
        suffix = "-debug.a" if debug else ".a"
        expected = [
            [prefix + n + suffix, count]
            for n, count in [("libc", 1046), ("libdlmalloc", 2)]
        ]
        measured = [[a.decode(), int(i)] for a, i in found]
        need(
            measured == (expected if name.startswith("original-cjs-") else []),
            "Unknown generated archives",
        )
        records.append(
            {"phase": name, "logSHA256": sha(log), "generatedArchives": measured}
        )
    return records, contexts.pop()[2]


def notices(source, units):
    original = {"LICENSE": source["LICENSE"], "AUTHORS": source["AUTHORS"]}
    for name in units["withCodeRange"] + units["withoutObservedCodeRange"]:
        if name.startswith(LIBC):
            blocks = [
                b
                for b in re.findall(rb"/\*.*?\*/", source[name], re.DOTALL)
                if re.search(
                    rb"copyright|licen[cs]e|public domain|permission to use",
                    b,
                    re.IGNORECASE,
                )
            ]
            if blocks:
                need(len(blocks) == 1, "Ambiguous inline notice: " + name)
                original[name] = blocks[0]
    start = source[ALLOC].index(b" This is a version (aka dlmalloc)")
    end = source[ALLOC].index(b"dl@cs.oswego.edu\n", start) + len(b"dl@cs.oswego.edu\n")
    original[ALLOC] = source[ALLOC][start:end]
    return original


def evidence(received, archive, tool):
    cap, rows = A11.capture_rows(received)
    source, sdk = installed_sources(cap, archive)
    pins = {
        row["id"]: row
        for row in A11.read(A11.CONTROLLER / "native-inputs.json")["primary"]
    }
    acquired = {r["id"]: r for r in A11.read(cap / "CURATOR-RESULT.json")["records"]}
    inputs = []
    for name in MEMBERS:
        p = pins[name]
        r = acquired[name]
        need(
            (p["bytes"], p["sha256"], p["url"])
            == (r["bytes"], r["sha256"], r["originalURL"]),
            "Unknown input",
        )
        inputs.append({k: p[k] for k in ("id", "url", "bytes", "sha256")})
    outputs = []
    bodies = {}
    for name, writer in [
        (RELEASE, "original-esm-release"),
        (DEBUG, "original-esm-debug"),
        (A11.CLI, "original-rust-cli"),
    ]:
        (row,) = [r for r in rows if r["sourcePath"] == name]
        body = (cap / "outputs" / name).read_bytes()
        need(len(body) == row["bytes"] and sha(body) == row["sha256"], "Unknown output")
        bodies[name] = body
        entry = {"path": name, "phase": writer, "bytes": len(body), "sha256": sha(body)}
        if name == A11.CLI:
            need(
                body.count(bodies[RELEASE]) == 1 and bodies[DEBUG] not in body,
                "Unknown CLI embedding",
            )
            entry.update(
                embeddedReleaseOffset=body.index(bodies[RELEASE]),
                embeddedReleaseSHA256=sha(bodies[RELEASE]),
            )
        else:
            entry.update(browser_output(body, source))
        outputs.append(entry)
    # Check every selected container for further complete embedded copies.
    for row in rows:
        path = row["sourcePath"]
        if path not in bodies:
            data = (cap / "outputs" / path).read_bytes()
            need(
                all(bodies[n] not in data for n in (RELEASE, DEBUG)),
                "Unaccounted browser embedding",
            )
    need(
        bodies[RELEASE] not in bodies[DEBUG],
        "Unaccounted release embedding in debug Wasm",
    )
    start, end = wasm_sections(bodies[DEBUG])[10]
    phases, cache = phase_inputs(cap)
    units, headers = debug_units(
        tool, cap / "outputs" / DEBUG, end - start, source, cache
    )
    musl = MUSL + "COPYRIGHT"
    retained = A11.original_notices()[A11.MUSL]
    need(
        source[musl] == (A11.BLOBS / retained["file"]).read_bytes(),
        "Original musl COPYRIGHT differs",
    )
    original = notices(source, units)
    for output in outputs:
        output["noticeSourceMembers"] = ["LICENSE", "AUTHORS", musl]
        if output["path"] == DEBUG:
            output["debugHeaders"] = headers
            output["noticeSourceMembers"].extend(
                n for n in units["withCodeRange"] if n in original
            )
    report = {
        "run": A11.RUN,
        "attempt": 1,
        "head": A11.HEAD,
        "captureIndexSHA256": A11.INDEX,
        "sourceCommit": REV,
        "sourceArchiveSHA256": SOURCE_SHA,
        "version": "4.0.15",
        "acquiredInputs": inputs,
        "installed": sdk,
        "buildPhases": phases,
        "outputs": outputs,
        "debugCompilationUnits": units,
        "retainedNotices": [dict(sourceMember=musl, **retained)],
        "releaseMemberMapObserved": False,
        "sdkProducerBuildClaimed": False,
    }
    return report, original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("received", type=Path)
    parser.add_argument("source_archive", type=Path)
    parser.add_argument(
        "--dwarfdump", default=shutil.which("llvm-dwarfdump") or "dwarfdump"
    )
    parser.add_argument("--record", default=RECORD, type=Path)
    parser.add_argument(
        "--emit", action="store_true", help="print the aggregate follow-up observation"
    )
    args = parser.parse_args()
    report, original = evidence(args.received, args.source_archive, args.dwarfdump)
    if args.emit:
        packed = {}
        for name, data in original.items():
            entry = {"bytes": len(data), "sha256": sha(data)}
            if len(data) > 1024:
                gz = gzip.compress(data, mtime=0)
                entry.update(
                    gzipBytes=len(gz),
                    gzipSha256=sha(gz),
                    originalBytesGzipBase64=base64.b64encode(gz).decode(),
                )
            else:
                entry["originalBytesBase64"] = base64.b64encode(data).decode()
            packed[name] = entry
        print(json.dumps(dict(**report, originalNotices=packed), indent=2))
        return
    saved = A11.read(args.record)["browserLibc20261209"]
    packed = saved.pop("originalNotices")
    need(
        saved == report and set(packed) == set(original),
        "Browser libc association differs",
    )
    for name, data in original.items():
        entry = packed[name]
        fields = {"bytes", "sha256"}
        need(
            set(entry)
            in (
                fields | {"originalBytesBase64"},
                fields | {"gzipBytes", "gzipSha256", "originalBytesGzipBase64"},
            ),
            "Unknown notice encoding",
        )
        if "originalBytesGzipBase64" in entry:
            gz = base64.b64decode(entry["originalBytesGzipBase64"], validate=True)
            need(
                len(gz) == entry["gzipBytes"] and sha(gz) == entry["gzipSha256"],
                "Notice storage differs",
            )
            with gzip.GzipFile(fileobj=io.BytesIO(gz)) as f:
                decoded = f.read(len(data) + 1)
        else:
            decoded = base64.b64decode(entry["originalBytesBase64"], validate=True)
        need(
            decoded == data
            and entry["bytes"] == len(data)
            and entry["sha256"] == sha(data),
            "Original notice differs",
        )
    print("Verified original SDK libc, browser outputs, CLI embedding and notice bytes")


if __name__ == "__main__":
    main()
