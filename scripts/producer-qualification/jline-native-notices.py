"""Replay the J5 notice join from the original archives and a private compiler probe capture."""
import argparse
import hashlib
import io
import json
import posixpath
import re
import shutil
import shlex
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

BUILD = "a8cf29a3fbf08931a4d433b920c6501187f77781"
SOURCE_ARCHIVE_SHA = "71a73dacbc73176a63be310ba9946feb255bba9a814b7ae715bc7847c1e2c3e5"
JLINE = "c095db83dd4948a670a14294f042e105f59a2465"
ATTEMPTS = (
    (47779230870, "9b55b99e17348107ef91986d2c9e7bdd7eb3c7e6", "a0ad53437c0a27f08b1c88a5bf196ac2cf42e00745a2c0475d4acd4c28860e49"),
    (48379181622, "bae97312f7cd94dbe2892e433ac0530249e24890", "6251a510d99817bc94c9605e489cf2da541460f701cdfddcf2dee3ca99280d78"),
    (48503940407, BUILD, "695666996ffa9db98ad69d59724dd52e438ab885047d8809eee8957f2f34cb92"),
)
MEASUREMENTS = Path("docs/measurements")
STATIC = MEASUREMENTS / "artifact-identities-2026-10-21/jline-native-source-bindings.json"
RECORD = MEASUREMENTS / "jline-native-48503940407.json"
OBJECTS = ("jlinenative", "clibrary", "kernel32")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def exact(body, digest, label):
    require(sha(body) == digest, f"SHA-256 differs: {label}")
    return body


def git_id(kind, body):
    return hashlib.sha1(f"{kind} {len(body)}\0".encode() + body).hexdigest()


def archive(path, digest):
    return zipfile.ZipFile(io.BytesIO(exact(path.read_bytes(), digest, path.name)))


def publisher(ev, outputs):
    dist = ev / "distribution-2.13.18/scala-2.13.18.zip"
    with archive(dist, "9c90562f29b0a316e269474d6752bc8ec45b1cabf61d5401d7ca50407b3a9d2b") as z:
        jar = z.read("scala-2.13.18/lib/jline-3.29.0.jar")
        shipped_notice = z.read("scala-2.13.18/doc/licenses/bsd_jline.txt")
        require(shipped_notice == (STATIC.parent / "scala-doc-licenses-bsd_jline.txt").read_bytes(), "distributed JLine notice differs")
    j4 = ev / "jline-47778499759-1/a09-jvm-jline-47778499759-1.zip"
    with archive(j4, "69e2c43970cd53bcd2b32ba7e4926c1e0e55c436b67b07bb040ab68ac6dd8e91") as z:
        child = z.read("files/outputs/original-release-build/native/target/jline-native-3.29.0.jar")
        require(jar == z.read("files/outputs/original-release-build/jline/target/jline-3.29.0-jdk8.jar"), "J4 original JAR differs")
    exact(jar, "ed2680487642df95379f220c09c0f77e25095713387e2bc00c2d6581bb79c804", "publisher JAR")
    members = {}
    source = ev / "jline329-scala-bundle-2026-12-08/jline3.tar.gz"
    packed = exact(source.read_bytes(), SOURCE_ARCHIVE_SHA, source.name)
    with zipfile.ZipFile(io.BytesIO(jar)) as z, zipfile.ZipFile(io.BytesIO(child)) as native, tarfile.open(fileobj=io.BytesIO(packed)) as tar:
        for out in outputs:
            name = out["path"].split("/resources/")[1]
            members[name] = z.read(name)
            prebuilt = tar.extractfile("jline3-" + JLINE + "/" + out["path"]).read()
            require(members[name] == native.read(name) == prebuilt, f"source and native child JAR join: {name}")
    return members, {"bundleSha256": sha(jar), "nativeChildSha256": sha(child), "scalaDistributedNoticeSha256": sha(shipped_notice)}


def declarations(ev, materials):
    static = json.loads(exact(STATIC.read_bytes(), "28970e155f0a3ac0670aa1a7d89d36ef2c48b391eb79d076160b2883033c2e56", STATIC.name))
    path = ev / "jline329-scala-bundle-2026-12-08/jline3.tar.gz"
    packed = exact(path.read_bytes(), SOURCE_ARCHIVE_SHA, path.name)
    prefix = "jline3-" + static["jlineSource"]["sourceCommit"] + "/"
    notices = {}
    with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
        for item in static["nativeBuildInputs"] + static["declaredJniHeaders"]["headers"] + static["retainedNotices"]:
            name = item["sourcePath"]
            ref = item.get("retainedInput")
            text = (STATIC.parent / ref["file"]).read_bytes() if ref else None
            if ref:
                exact(text, ref["sha256"], name)
                require(len(text) == ref["bytes"], name)
                notices[name] = ref["sha256"]
            if name.startswith("src/java.base/"):
                rel = name.split("/native/include/")[1]
                if rel == "jni_md.h":
                    rel = name.split("/")[2] + "/" + rel
                body = (materials / "headers" / rel).read_bytes()
            elif item.get("repository") == static["declaredJniHeaders"]["repository"]:
                body = text
            else:
                body = tar.extractfile(prefix + name).read()
            require(git_id("blob", body) == item["gitBlobSha1"], f"original blob differs: {name}")
            if ref and "noticeByteRange" not in item:
                require(text == body, f"original full notice differs: {name}")
            if "sha256" in item:
                exact(body, item["sha256"], name)
            if "noticeByteRange" in item:
                span = item["noticeByteRange"]
                require(text == body[span["start"]:span["endExclusive"]], f"original notice differs: {name}")
    # v1.2.2 is a lightweight tag. The clone command is logged, its resolved commit is not.
    commit = (materials / "ducible.commit").read_bytes()
    tree = (materials / "ducible.tree").read_bytes()
    license_body = (materials / "ducible-LICENSE").read_bytes()
    require(git_id("commit", commit) == "b7810415529f801d98203cba00db969a6ef88a14" and
            commit.startswith(f"tree {git_id('tree', tree)}\n".encode()) and
            b"100644 LICENSE\0" + bytes.fromhex(git_id("blob", license_body)) in tree, "ducible LICENSE source join")
    notices["ducible/v1.2.2/LICENSE"] = sha(license_body)
    jni = static["declaredJniHeaders"]
    return {"byOriginalPath": notices,
            "linkedTranslationUnits": static["declaredLinkedObjectSources"],
            "jniRepository": jni["repository"], "jniCommit": jni["sourceCommit"],
            "ducibleTag": "v1.2.2", "ducibleReferenceCommit": git_id("commit", commit),
            "ducibleHostedCommitRecorded": False}


def observed_target(z, stages, image, target, out, materials):
    name = "target-" + target
    stage = stages[name]
    log = z.read("files/logs/" + name + ".stdout")
    exact(log, stage["stdout"]["sha256"], name)
    lines = log.decode().splitlines()
    objects = {}
    for stem in OBJECTS:
        source = "src/main/native/" + stem + ".c"
        command, = [shlex.split(line[9:]) for line in lines if line.startswith("running: ") and " -c " + source + " " in line]
        if stem == "jlinenative":
            compiler = command[0]
            includes = [arg[2:] for arg in command if arg.startswith("-I")]
        require(command[0] == compiler and [arg[2:] for arg in command if arg.startswith("-I")] == includes, name + " flags")
        obj = command[command.index("-o") + 1]
        objects[stem] = obj
        data = z.read("files/captured/download-includes/native/" + obj)
        family = {"jlinenative": "JLineLibrary", "clibrary": "CLibrary", "kernel32": "Kernel32"}[stem]
        active = stem == "jlinenative" or ((stem == "kernel32") == target.startswith("win-"))
        require((("Java_org_jline_nativ_" + family + "_").encode() in data) == active, name + " object JNI names")
    output = " " + " ".join(objects.values()) + " "
    require(any(output in line and " -o " in line for line in lines), name + " link inputs")
    windows = target.startswith("win-")
    helper = "target/ducible/ducible " + str(Path(objects["jlinenative"]).parent / "jlinenative.dll")
    require((helper in lines) == windows, name + " ducible invocation")
    if windows:
        require(stages["prepare-ducible-" + target]["exitCode"] == 0 and
                any("git clone --branch v1.2.2 https://github.com/jasonwhite/ducible.git" in line for line in lines), name + " helper checkout")

    # The private traces are local -E -H replays. Preserve the ordered inclusion tree,
    # including depth, without compiler banners or temporary filenames.
    trace = (materials / "traces" / (target + ".txt")).read_bytes()
    entries = [line.split(" ", 1) for line in trace.decode().splitlines()]
    headers = [path for _, path in entries if Path(path).name in ("jni.h", "jni_md.h")]
    platform = "windows" if windows else "unix"
    require(headers == ["target/inc/jni.h", f"target/inc/{platform}/jni_md.h"], name + " compiler JNI selection")
    require([".", "src/main/native/jlinenative.h"] in entries and ["..", headers[0]] in entries and
            ["...", headers[1]] in entries, name + " nested JNI selection")
    sdk = {}
    direct_sdk = {}
    for depth, path in entries:
        if ".sdk/" in path:
            rel = path.split("/SDK/")[1]
            require(not Path(rel).is_absolute() and ".." not in Path(rel).parts, "unexpected SDK trace path")
            sdk[rel] = sha((materials / "sdk" / rel).read_bytes())
            if depth == "..":
                direct_sdk[rel] = sdk[rel]
    if target == "mac-arm64":
        framework = includes[1]
        require(f'ignoring nonexistent directory "{framework}"' in lines and
                "#include <...> search starts here:\n " + includes[0] + "\n target/inc\n target/inc/unix\n" in "\n".join(lines),
                "hosted arm64 effective search order")
    return dict(member=out["path"].split("/resources/")[1], bytes=out["publishedBytes"], sha256=out["publishedSha256"],
                image=image["variable"], compiler=compiler, includeOrder=includes, selectedJni=headers,
                platformImplementation=objects["kernel32" if windows else "clibrary"], ducible=windows,
                includeTreeSha256=sha(trace), directSdkHeaders=direct_sdk, sdkHeaders=sdk)


def replay(ev, materials):
    profile_data = subprocess.check_output(["git", "show", BUILD + ":.github/jvm-a09-producer/profiles.json"])
    profile = json.loads(profile_data)["producers"]["jline-native"]
    notices = declarations(ev, materials)
    members, packaging = publisher(ev, profile["outputs"])
    outputs = {o["target"]: o for o in profile["outputs"]}
    results, attempts, sdk_counts = {}, [], {}
    for run, head, digest in ATTEMPTS:
        key = f"jline-native-{run}-1"
        with archive(ev / key / ("a09-jvm-" + key + ".zip"), digest) as z:
            r = json.loads(z.read("RESULT.json"))
            require((int(r["runId"]), int(r["attempt"]), r["head"], r["producer"], r["source"]["head"]) ==
                    (run, 1, head, "jline-native", profile["source"]["commit"]), "run binding")
            stages = {s["name"]: s for s in r["stages"]}
            require(len(stages) == len(r["stages"]), "duplicate stage")
            failed = []
            for image in profile["images"]:
                pull = stages["pull-" + image["variable"]]
                require(pull["image"] == image["reference"] and pull["digestPresent"], "pulled image digest")
                for target in image["targets"]:
                    out = outputs[target]
                    stage = stages["target-" + target]
                    path = "files/outputs/download-includes/" + out["path"]
                    if stage["exitCode"] != 0:
                        require(stage["exitCode"] == 2 and path not in z.namelist(), "historical disposition")
                        failed.append(target)
                        continue
                    member = out["path"].split("/resources/")[1]
                    data = z.read(path)
                    require(data == members[member] and len(data) == out["publishedBytes"] and sha(data) == out["publishedSha256"], member)
                    if head == BUILD:
                        require(stage["started"] and stage["exitObservedInWindow"] and stage["stopReason"] is None and
                                stage["prebuiltRemovedBeforeRun"] == [out["path"]], target + " original execution")
                        row = observed_target(z, stages, image, target, out, materials)
                        headers = row.pop("sdkHeaders")
                        if headers:
                            signature = sha(json.dumps(headers, sort_keys=True).encode())
                            sdk_counts[signature] = len(headers)
                            row["sdkHeaderSet"] = signature
                        results[target] = row
            attempts.append(dict(run=run, attempt=1, head=head, archiveSha256=digest, failedTargets=failed))
            if head == BUILD:
                require(r["facetOutcomes"]["sourceBuildFacet"] and json.loads(z.read("CLEANUP.json"))["complete"], "accepted build or cleanup")
                require(r["headers"] == [dict(matchesPin=True, observed={k: h[k] for k in ("bytes", "sha256")}, path=h["path"])
                                         for h in profile["headers"]], "staged header pins")
    require(set(results) == set(outputs) and len(results) == 15, "target inventory")
    return dict(buildHead=BUILD, sourceBuildFacet=True, componentNoticeClosure=False, upstreamSource=profile["source"], attempts=attempts, packaging=packaging,
                originalNotices=notices, stagedHeaders=profile["headers"],
                images={i["variable"]: i["reference"] for i in profile["images"]},
                targets=results, sdkHeaderSetCounts=sdk_counts)


def probe(ev, materials):
    """Regenerate private traces and SDK originals using locally available, digest-addressed Linux images."""
    run, _, digest = ATTEMPTS[-1]
    key = f"jline-native-{run}-1"
    directory = ev / "jline329-scala-bundle-2026-12-08"
    packed = exact((directory / "jline3.tar.gz").read_bytes(),
                   SOURCE_ARCHIVE_SHA, "JLine source")
    declarations(ev, materials)
    profile = json.loads(subprocess.check_output(["git", "show", BUILD + ":.github/jvm-a09-producer/profiles.json"]))["producers"]["jline-native"]
    docker = ["docker", "run", "--rm", "--pull=never", "--platform=linux/amd64", "--network=none",
              "--cap-drop=ALL", "--security-opt=no-new-privileges"]
    with tempfile.TemporaryDirectory() as tmp, archive(ev / key / ("a09-jvm-" + key + ".zip"), digest) as z:
        work = Path(tmp).resolve()
        src = work / "src/main/native"
        src.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
            for name in [s + ".c" for s in OBJECTS] + ["jlinenative.h"]:
                member = "jline3-" + profile["source"]["commit"] + "/native/src/main/native/" + name
                (src / name).write_bytes(tar.extractfile(member).read())
        for h in profile["headers"]:
            rel = h["path"].split("native/target/inc/")[1]
            dest = work / "target/inc" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(exact((materials / "headers" / rel).read_bytes(), h["sha256"], rel))
        traces = materials / "traces"
        traces.mkdir(exist_ok=True)
        for im in profile["images"]:
            ref = im["reference"]
            for target in im["targets"]:
                lines = z.read("files/logs/target-" + target + ".stdout").decode().splitlines()
                cmd, = [shlex.split(line[9:]) for line in lines if line.startswith("running: ") and " -c src/main/native/jlinenative.c " in line]
                mount = "/work" if "wrapper" in im else "/src" if target == "mac-arm64" else "/workdir"
                (work / Path(cmd[cmd.index("-o") + 1]).parent).mkdir(exist_ok=True)
                env = re.findall(r"-e ((?:CROSS_TRIPLE|TARGET)=[\w.-]+)", "\n".join(lines))
                args = docker + ["-v", f"{work}:{mount}:ro", "-w", mount]
                for assignment in env:
                    args += ["-e", assignment]
                if target == "linux-x86":
                    # The local emulator cannot set linux32 personality. Preserve the image
                    # entrypoint it delegates to, the hosted -m32 flag and original compiler.
                    args += ["--entrypoint", "/dockcross/entrypoint.sh"]
                args += [ref] + cmd[:cmd.index("-c")] + ["-E", "-H", "src/main/native/jlinenative.c", "-o", "/dev/null"]
                trace = subprocess.check_output(args, stderr=subprocess.STDOUT, timeout=120).decode()
                entries = [line for line in trace.splitlines() if re.fullmatch(r"\.+ .+", line)]
                (traces / (target + ".txt")).write_text("\n".join(entries) + "\n")
                # Copy the original SDK bytes privately. Only digests enter the public record.
                paths = sorted({posixpath.normpath(line.split(" ", 1)[1]).lstrip("/") for line in entries if ".sdk/" in line})
                if paths:
                    raw = subprocess.check_output(docker + ["--entrypoint", "tar", ref, "-C", "/", "-chf", "-", "--", *paths])
                    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
                        for path in paths:
                            dst = materials / "sdk" / path.split("/SDK/")[1]
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            data = tar.extractfile(path).read()
                            require(not dst.exists() or dst.read_bytes() == data, "conflicting SDK bytes")
                            dst.write_bytes(data)


def controls(ev, materials, expected):
    def rejected(label, action, reason):
        try:
            action()
        except ValueError as exc:
            require(str(exc) == reason, f"{label}: unexpected failure: {exc}")
            print(f"Refused {label}")
        else:
            raise ValueError(f"{label} was accepted")

    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "materials"
        shutil.copytree(materials, copy)

        def altered(relative, transform, reason):
            path = copy / relative
            original = path.read_bytes()
            try:
                path.write_bytes(transform(original))
                rejected(relative, lambda: verify(ev, copy, expected), reason)
            finally:
                path.write_bytes(original)

        altered("headers/unix/jni_md.h", lambda b: b + b"\n",
                "original blob differs: src/java.base/unix/native/include/jni_md.h")
        altered("ducible-LICENSE", lambda b: b[:-1], "ducible LICENSE source join")
        altered("traces/mac-x86_64.txt", lambda b: b.replace(b".. target/inc/jni.h\n", b".. SDK/JavaVM.framework/Headers/jni.h\n"),
                "target-mac-x86_64 compiler JNI selection")
        altered("traces/win-arm64.txt", lambda b: b.replace(b"inc/windows/jni_md.h", b"inc/unix/jni_md.h"),
                "target-win-arm64 compiler JNI selection")
        altered("sdk/MacOSX11.3.sdk/usr/include/util.h", lambda b: b + b"\n", "replayed mapping differs from the accepted record")
        # Present a genuine earlier archive as the accepted build.
        shadow = Path(tmp) / "evidence"
        shadow.mkdir()
        key = "jline-native-48503940407-1"
        for name in ("distribution-2.13.18", "jline329-scala-bundle-2026-12-08", "jline-47778499759-1",
                     "jline-native-47779230870-1", "jline-native-48379181622-1"):
            (shadow / name).symlink_to((ev / name).resolve())
        (shadow / key).mkdir()
        filename = "a09-jvm-" + key + ".zip"
        (shadow / key / filename).symlink_to((ev / "jline-native-48379181622-1/a09-jvm-jline-native-48379181622-1.zip").resolve())
        rejected("substituted genuine attempt", lambda: verify(shadow, copy, expected), f"SHA-256 differs: {filename}")
        wrong = json.loads(json.dumps(expected))
        wrong["targets"]["win-x86_64"]["sha256"] = wrong["targets"]["win-x86"]["sha256"]
        rejected("substituted DLL digest", lambda: verify(ev, copy, wrong), "replayed mapping differs from the accepted record")


def verify(ev, materials, expected):
    require(replay(ev, materials) == expected, "replayed mapping differs from the accepted record")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("materials", type=Path)
    parser.add_argument("--probe", action="store_true", help="regenerate local include traces with the eight pinned images")
    parser.add_argument("--controls", action="store_true", help="exercise authentic and altered inputs in temporary copies")
    args = parser.parse_args()
    if args.probe:
        probe(args.evidence, args.materials)
    expected = json.loads(RECORD.read_bytes())
    verify(args.evidence, args.materials, expected)
    if args.controls:
        controls(args.evidence, args.materials, expected)
    print("Verified three attempts, 15 original outputs, compiler header selections and notice bindings.")
