# Rust 1.98.0 original dist producer (A06)

This is the carrier for Gate A row R1: the original Rust 1.98.0
`aarch64-apple-darwin` dist, built from the official source release with the
upstream `dist-aarch64-apple` recipe recorded in
[`profile.json`](../.github/native-rust198/profile.json). It runs as one job on a
standard `macos-15` hosted runner, started only by a manual dispatch of
[`native-rust198-producer.yml`](../.github/workflows/native-rust198-producer.yml)
on `main`. The operator's dispatch is the execution authority. Both jobs are
gated on `refs/heads/main` and on the first run attempt, and the carrier refuses
anything else again. A repaired retry is a new reviewed dispatch, not a rerun. A model
or MCP argument cannot start it.

The build is upstream code running with the privileges of the build account
(`nobody`). Account separation keeps the build from rewriting the root-owned
controller and receipts, but it is not a sandbox.

## Budget alignment (plan section 2a)

The whole job, including preparation, upload and cleanup, must finish inside
five hours. The workflow and the profile's `budget` block encode it this way:

| Quantity                | Value               | Source                                                       |
| ----------------------- | ------------------- | ------------------------------------------------------------ |
| Job limit               | 300 min (18,000 s)  | `jobs.producer.timeout-minutes`, `budget.jobSeconds`         |
| Setup allowance         | 120 s               | Runner setup before the first step's clock                   |
| Preparation limit       | 1,800 s             | Sum of the step limits up to the build step (1+3+2+24 min)   |
| Finalization reserve    | 1,800 s             | Sum of the four post-build step limits (10+5+10+5 min)       |
| Stop margin             | 180 s               | Stopping the build account and writing the build receipt     |
| Largest original window | 15,900 s (4 h 25 m) | `bounds.nativeSeconds`, before the measured preparation time |

The first step writes the job clock. The build step closes the original command
window at:

```
jobStart - setupAllowance + jobSeconds - finalizationReserve - stopMargin
```

The window length is that end minus the moment the build step starts, so the
recorded preparation time is subtracted from it. The dist command is supervised
to exactly this end, which is also the end the receipt records. A command that
has already exited is never reported as stopped, even while a daemon it started
still holds its output pipe. All four post-build steps run
under `if: always()`, so the reserve is exactly their limits: it can only be
exceeded by a step overrunning its own limit, which section 2a classifies as a
controller defect and not as exhaustion.

Ordinary validation pins this arithmetic in
[`test_carrier.py`](../.github/native-rust198/test_carrier.py) and
[`rust198-producer-workflow.test.ts`](../test/rust198-producer-workflow.test.ts).
The earlier carrier limits of `nativeSeconds` 18,000 and `wholeSeconds` 21,000
are refused.

The build receipt records the job clock, the preparation seconds, the window
start and end, every phase's start, end and exit, the bootstrap step-timing
lines, a per-minute resource timeline (free space, build RSS, swap, load) and
the stopping cause. Preparation also records each selected host tool
(`admission.TOOLS`) that the build's search path resolves, with its bytes and
SHA-256. The GitHub job and step timestamps are retrieved separately after the
run.

## Outcomes

`carrier.py build` classifies the attempt:

- `source-built`: configure, prepare and dist exited 0, the cache server stopped,
  no new build-account process remains, the selected rustc, cargo and rust-std
  dist archives exist and are nonempty, and dist exited before the window end.
  The output tree must contain only real directories and single-link regular
  files, inside the profile's capture limits. It is checked before the controller
  takes ownership of it. The step exits 0. The whole `build/dist` directory is
  copied, verified against its catalog and only then exposed for upload.
- `budget-exhausted`: the dist command itself was still running when the window
  closed. The carrier stopped it and observed none of the run's processes left,
  and after the cache shutdown no new build-account process remained; that stop
  is the measured exhaustion. The step exits 2. An original command due to
  start at or after the window end is never launched, so it cannot be stopped
  there: a prepare that exits just before the window end, with its output still
  draining, leaves dist unstarted (`notStarted`), and that is not a
  measurement. Only the cache shutdown still runs then, on its own limit.
- `original-command-failed`: the sequence ended on an original command's nonzero
  exit. A prepare attempt that a later retry recovered does not count. This is a
  defect to repair under plan section 5.5.
- `controller-or-infrastructure-defect`: anything else, such as a stop before
  prepare passed, a dist the window closed on before it started, a late finish,
  a surviving build process or an unavailable process listing, or free space
  falling below the 3 GiB receipt reserve on either disk the run writes. This
  is neither a build nor a measurement.

The build account is the shared `nobody`, so being one of its processes does not
make a process the run's. Each original command leads a new session, and the
run owns exactly the processes in those sessions. A build tool may move a child
into its own process group (ninja does) without leaving the session. A session
id can be reused only once the session is empty, so a session stays the run's
while its leader lives with its recorded start time, or while a member
confirmed at the previous listing is still alive; each listing confirms the
current members. The carrier lists them before every stop and at each sample.
A leaderless session with no confirmed member left is ambiguous, since its id
may have been reused, and its members are not the run's. The carrier rewrites
`PROCESS-OWNERSHIP.json` as each command starts, after each sample and stop,
and when the build ends: the sessions' leaders and confirmed members with their
start times, and the processes already present when the build began, by pid
and start time, so a reused pid is still told apart. Only
owned processes are ever signalled. A new build-account process outside those
sessions, such as a daemon that left its session or a service of the shared
account, is reported as unattributed. It is never signalled, but it could still
write the build tree, so the final check waits within its limit for it to end
and is not quiescent while it remains. Cleanup reads the same file and stops
only owned processes; an unattributed one is reported and does not keep the
namespace. An owned process that survives the stop, or a stop that cannot tell,
keeps both the volume and the namespace, since that process may still be using
them. Cleanup records the refusal (`volumeRemoval.refused`, `creditWithheld`)
and exits 1. Such a run is not credited, whatever its build classification: its
cleanup did not complete. When no build started, cleanup signals nothing. It
finds this run's volume by its unique name, whatever stage the journal reached.
If the volume's outcome is unknown, it keeps the namespace rather than
recursively deleting a possible live mount.

## Input verification

Preparation downloads every input fresh and refuses any difference before the
source is materialized.

- **Rust release key.** [`rust-release-key.asc`](../.github/native-rust198/rust-release-key.asc),
  5,326 bytes, SHA-256 `e54b09a4…fbc6b`, primary fingerprint
  `108F 6620 5EAE B0AA A8DD 5E1C 85AB 96E6 FA1B E5FE`. It is imported into an
  empty keyring, and that keyring must hold only this primary key.
- **Source.** `rustc-1.98.0-src.tar.xz` (244,440,040 B, `271fa73d…`) and its
  detached `.asc`. GnuPG status output must contain exactly one `GOODSIG` and
  one `VALIDSIG` whose primary key is the pinned fingerprint. Any `BADSIG`,
  `ERRSIG`, expired or revoked key status refuses the input.
- **Stage0 1.97.1** (rustc, cargo, rust-std): each archive's own `.asc`. They are
  also checked against the signed dated channel manifest
  `dist/2026-07-16/channel-rust-1.97.1.toml` (845,916 B, `03569b18…`): each
  package's `aarch64-apple-darwin` table must name the pinned URL and `xz_hash`.
  After materialization, the source's own `src/stage0` must name the same
  compiler date, version and hashes.
- **sccache 0.10.0.** This is the exact mirror file that upstream
  `src/ci/scripts/install-sccache.sh` fetches: 15,340,648 B, SHA-256
  `0925fe78…78568`, a thin x86_64 Mach-O. The mirror has no publisher signature,
  so this pin is a project hash. Its bytes equal the `sccache` member of
  mozilla/sccache's `v0.10.0` `x86_64-apple-darwin` release archive, whose
  published SHA-256 is `6d4a7780…0fce4`. Before the build, preparation records
  two probes, each with exit code and bounded output: the host's x86_64
  translation (`arch -x86_64 /usr/bin/true`), and the build account starting the
  original sccache (`sccache --version`). The refusal names which one failed.
  Every host query starts at `/`, because the build account cannot enter the
  runner's workspace directory that the controller would otherwise pass down.

The signature and manifest checks were also run on 2026-12-03 against the same
publisher files, outside a workflow. All five signatures verified with primary
key `108F…E5FE` (signature dates 2026-08-20 for the source and 2026-07-16 for
stage0 and the manifest). A stage0 signature checked against a different
archive was refused as `BADSIG`.

## Workspace and build account

The source has 328,363 members and 3,489,030,681 regular bytes. Eight of its
paths differ only in case: the `rustfmt` `reorder_modules` test fixtures. They
are materialized into a fresh case-sensitive APFS volume added to the runner's
own container. If the host refuses that, an owned case-sensitive sparse image is
used instead. The existing two-pass materializer extracts the archive and places
the stage0 archives unchanged in `build/cache/2026-07-16`. Locally it took 151 s.
The tree is then owned by `nobody`, which runs every original command with an
empty environment plus the recorded build variables.

Differences from upstream `src/ci/run.sh`, all recorded in the receipt:

- The build runs as `nobody` on the case-sensitive volume, not as the runner user
  on the boot volume.
- `SDKROOT` and `DEVELOPER_DIR` are set explicitly to Xcode 26.2, as upstream's
  `SELECT_XCODE` does for the selected Xcode.
- `CARGO_NET_OFFLINE=true`: the vendored source and the cached stage0 make
  network access unnecessary.
- `SCCACHE_IDLE_TIMEOUT=0` replaces upstream's explicit
  `sccache --start-server` with a 10,800 s idle timeout. The cache server
  therefore stays alive for the reviewed `sccache --stop-server` shutdown that
  ends the sequence. A server that timed out during a long Rust-only phase would
  make that shutdown fail.

The configure arguments, `make prepare` with five attempts and the dist command
are the reviewed `sequence.py` and profile constants, unchanged.

## Xcode notice bodies

A separate short `xcode-notices` job seals the three selected Xcode 26.2
(17C52) notice bodies with the existing
[`notice_custody.py`](../.github/native-rust198-notices/notice_custody.py). Those
bodies are `License.rtf`, `License.pdf` and `Acknowledgments.pdf`. They are
encrypted to the operator's public recipient
[`recipient-public.json`](../.github/native-rust198-notices/recipient-public.json)
and uploaded only as ciphertext. The operator authorized acquiring and retaining
these bodies on 2026-12-03. The recipient was replaced on 2026-12-03. The
earlier recipient's private key was not in operator custody, so nothing sealed to
it could ever have been opened. The new recipient (SHA-256 `301ac863…0d21`) has
its private key in the operator's custody, outside the repository. A synthetic
round trip through `seal_container` and `recover_container` was checked: the
plaintext came back identical, and a different RSA-3072 key was refused. That job sits outside the producer budget
and does not affect the measurement.

## Earlier controller

`producer.py`, `launch.py`, `host_probe.py` and the modules they import remain
as diagnostic tooling with their synthetic controls. Their admission requires
qualifications nothing produces: an operator network profile, sccache notice
closure and a root SLA review. So they never reached a build. Their profile
limits now equal the budget-aligned window. The carrier reuses only
`sequence.py`, `materializer.py` with its reviewed `reused-inventory` primitives,
`admission.case_probe`/`read_once` and the profile constants.

## Not claimed

The carrier does not claim historical byte equality with the published 1.98.0
archives, upstream test results, or complete default-component coverage. A
cutoff is not a source build, and a source build is not a reproduction.

## Attempts

| Run                                                                                                                             | Head       | Outcome                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| ------------------------------------------------------------------------------------------------------------------------------- | ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [47463487296](https://github.com/stsepelin/checktrail/actions/runs/47463487296), attempt 1, 2026-12-05                          | `58878623` | Setup failure after 29 s of preparation; not a measurement. All four inputs and the stage0 manifest verified under the pinned key on the hosted runner. The Rosetta sccache check then refused, and its receipt did not keep the probe's output. Diagnostic run 47463935632 showed Rosetta present and working, and `nobody` starting sccache from `/` but not from a directory it cannot enter. The probable cause is the inherited runner workspace directory, which was not tested directly. The `xcode-notices` job sealed the three Xcode notice bodies; they were recovered and are retained privately. Record: [`rust198-original-producer-2026-12-05.json`](measurements/rust198-original-producer-2026-12-05.json). |
| [47777785353](https://github.com/stsepelin/checktrail/actions/runs/47777785353), Gate A attempt 2, GitHub attempt 1, 2026-12-07 | `aadf3347` | Budget exhausted. Configure and prepare completed. The original `dist` was stopped at 12:34:34 UTC after 15,569 seconds. The carrier retained and uploaded its ten receipt entries, then verified process quiescence and removed the run volume and namespace. The job completed at 12:35:04 UTC. The [terminal record](measurements/rust198-original-producer-2026-12-07.json) binds the outcome, the exact receipt archive and the original job log.                                                                                                                                                                                                                                                                       |

### Publisher inputs and remaining work

The terminal result qualifies R1 for publisher attestation under section 2a.
The original `dist` produced no completed distribution. Rust's signed dated
manifest covers the three published macOS arm64 archives selected by Tree-sitter.
Twelve of the 14 named notice occurrences in those archives match members of the
signed source release, including all nine archive-root notices. The same
12 of 14 count applies to the selected 1.97.1 bootstrap archives and their own
signed source release. The
[copyright report comparison](measurements/rust-copyright-source-joins-2026-12-07.json)
at SHA-256 `24e9e215f4a6cd3ab0b3a91e44ecf5fc1a5187778727be992c000f9b362946bc` associates both generated reports for each release with the signed source. All 2,950
Rust 1.98.0 vendor notice occurrences match, including 54 equal after the
generator's line-ending normalization. All 2,706 occurrences in the 1.97.1
reports match, including 51 after normalization. The in-tree path inventory
resolves against the source archive and the release's GCC source Gitlink.
The report's named SPDX texts are retained from the signed source. A data-only
comparison also matched every in-tree path, SPDX expression and copyright line
in both reports to `license-metadata.json` inside the corresponding signed
source archive. The source-level REUSE inputs, remaining inline and copied
notices, and SDK, tool and bootstrap obligations keep A06 open.

### Recorded Homebrew inputs

The [Homebrew host tool comparison](measurements/rust198-host-homebrew-2026-12-07.json)
starts from `PREPARE.json` in the exact retained receipt ZIP for run `47777785353`,
attempt 1. It compares four of the original 14 host-tool identities with the
`arm64_sequoia` bottles for the versions observed in the runner's Cellar. The
operator verified the four bottle digests and the corresponding hosted Homebrew
`publish-commit-bottles.yml` Sigstore bundles offline with the pinned trust root.

| Tool          | Recorded executable comparison                                                                  | Packaged notice source joins                                                                                   |
| ------------- | ----------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| CMake 4.5.1   | Byte-identical to the signed bottle member.                                                     | Ten named bodies match the Kitware-signed source archive, including the copied top-level license.              |
| Ninja 1.13.2  | Byte-identical to the signed bottle member.                                                     | `COPYING` matches the exact source archive pinned by the signed bottle's formula.                              |
| Python 3.15.2 | Byte-identical after replaying placeholder relocation and ad-hoc signing with ruby-macho 7.0.0. | Three named bodies match the formula's CPython source archive, and 41 match its pip 26.2.2 source archive.     |
| Git 2.56.1    | Equal size with different executable hashes before and after the tested relocation.             | The candidate bottle carries two named bodies. The original executable and its notice attribution remain open. |

Relocating the Python launcher to `/opt/homebrex` leaves its size unchanged and
fails the original SHA-256 comparison. Replaying `/opt/homebrew` restores the
match. These comparisons bind the recorded tool identities. The remaining host
tool and dependency notices, the complete copied or generated notice inventory,
and actual transitive use remain open.

The operator retains the four bottles, original source archives and replay under
`rust198-host-homebrew-2026-12-07`. Verify the SHA-256 of `replay.sh` and
`custody-manifest.json` against the record. Set `CUSTODY` to the verified physical
bundle path and `RECEIPT_ZIP` to the retained original Rust receipt ZIP. Set `RESULTS_ROOT` to a private directory, use the
pinned repository Sigstore root at `TRUSTED_ROOT`, the Ruby 4.0.7 executable at
`RUBY_BIN` and the ruby-macho 7.0.0 library directory at `RUBY_MACHO`. The replay
also uses GitHub CLI, GnuPG, `jq` and Python 3.9 or newer on `PATH`.

Run the replay and its digest and field comparisons together in a fresh directory.

```sh
RECORD=docs/measurements/rust198-host-homebrew-2026-12-07.json
RESULTS=$(mktemp -d "$RESULTS_ROOT/rust-r5.XXXXXXXX") &&
  CUSTODY_SHA256=$(jq -er .custodyManifestSha256 "$RECORD") &&
  bash "$CUSTODY/replay.sh" "$CUSTODY" "$CUSTODY_SHA256" "$RECEIPT_ZIP" \
    "$TRUSTED_ROOT" "$RUBY_BIN" "$RUBY_MACHO" "$RESULTS" &&
  REPLAY_SHA256=$(shasum -a 256 "$RESULTS/measurement.json" | cut -d' ' -f1) &&
  test "$REPLAY_SHA256" = "$(jq -er .replaySha256 "$RECORD")" &&
  jq -S 'del(.replaySha256, .replayProgramSha256, .custodyManifestSha256, .relocationEnvironment)' \
    "$RECORD" > "$RESULTS/published.json" &&
  jq -S . "$RESULTS/measurement.json" > "$RESULTS/measured.json" &&
  cmp "$RESULTS/published.json" "$RESULTS/measured.json"
```

### sccache release library inputs

The [sccache input comparison](measurements/sccache-r3-embedded-inputs-2026-12-07.json)
reads the Intel macOS sccache 0.10.0 binary that the Rust carrier selects. The
binary matches the publisher's archive member. The binary contains source
paths for 127 crate name and version pairs. Each pair matches an exact registry
entry in the tagged `Cargo.lock`. The replay checks every crate archive
against that entry's SHA-256 and retains 236 named notices by path and digest.
A changed gzip header preserves the decoded archive and fails the same
checksum comparison used for the original. The inventory includes the
`security-framework` package's `THIRD_PARTY` body, which contains Apple
documentation attribution and the Apple Public Source License 2.0.

Five crate archives do not ship any files selected by the notice inventory.
The package's VCS metadata identifies the exact source commit for each.
All 55 packaged `src/` files from those five crates match their source
commits. Four source trees provide five named notice bodies. The
`crc32c` 0.6.8 README matches across the package and source and declares
Apache-2.0 or MIT. Its `src/combine.rs` matches across both archives and
retains Mark Adler's copyright attribution for a translation of zlib's
`crc32.c`, with distribution terms referenced in `zlib.h`. The standalone
license body, exact zlib source release and inclusion of the translated
routine in the sccache binary remain open.

The binary's standard-library paths contain the Rust source commit
`9fc6b43126469e3858e2fe86cafb4f0fd5068869` for Rust 1.84.0. All 46 selected
paths occur both in signed Rust source and in the x86-64 macOS standard-library
`rlib` files authenticated by the signed release manifest. Three named
standard-library notice bodies match files in that source. Twelve separate
`/rust/deps/` path occurrences identify five toolchain crate pairs. Those
pairs also occur in the signed standard-library archives and signed
`library/Cargo.lock`. The signed source contains ten named notices for the
five vendored crates. The original compiler invocation, linked inputs and
complete notices remain open.

The operator retains the exact publisher and mirror artifacts, crate and
source archives, and replay under `sccache-r3-embedded-inputs-2026-12-07`.
Set `CUSTODY` to its verified physical path and `RESULTS_ROOT` to a private
directory. Run from the Checktrail checkout with its installed
`smol-toml` dependency, Node.js, Python 3.9 or newer, GnuPG and `jq`.

```sh
RECORD=docs/measurements/sccache-r3-embedded-inputs-2026-12-07.json
RESULTS=$(mktemp -d "$RESULTS_ROOT/sccache-r3.XXXXXXXX") &&
  CUSTODY_SHA256=$(jq -er .custodyManifestSha256 "$RECORD") &&
  PROGRAM_SHA256=$(shasum -a 256 "$CUSTODY/replay.sh" | cut -d' ' -f1) &&
  test "$PROGRAM_SHA256" = "$(jq -er .replayProgramSha256 "$RECORD")" &&
  bash "$CUSTODY/replay.sh" "$CUSTODY" "$CUSTODY_SHA256" "$RESULTS" &&
  REPLAY_SHA256=$(shasum -a 256 "$RESULTS/measurement.json" | cut -d' ' -f1) &&
  test "$REPLAY_SHA256" = "$(jq -er .replaySha256 "$RECORD")" &&
  jq -S 'del(.replaySha256, .replayProgramSha256, .custodyManifestSha256)' \
    "$RECORD" > "$RESULTS/published.json" &&
  jq -S . "$RESULTS/measurement.json" > "$RESULTS/measured.json" &&
  cmp "$RESULTS/published.json" "$RESULTS/measured.json"
```

### Rust 1.98.0 release and Rust 1.97.1 bootstrap staging

The [publisher staging comparison](measurements/rust1980-1971-publisher-staging-2026-12-07.json)
binds the signed Rust 1.98.0 and 1.97.1 source commits to their original public
[1.98.0 CI run](https://github.com/rust-lang/rust/actions/runs/32179683844) and
[1.97.1 CI run](https://github.com/rust-lang/rust/actions/runs/29344366245).
The signed Rust 1.98.0 source matches the hash in Checktrail's Rust carrier.
Its `src/stage0` pins the same 1.97.1 manifest and three macOS arm64 archives
as that carrier.

The three selected 1.98.0 macOS arm64 release archives match the Checktrail
Tree-sitter carrier's size, SHA-256 and URL pins. The nine 1.97.1 archives cover
the three macOS stage0 inputs and the same six Linux stage0 candidates evaluated
for R7. The signed release manifest authenticates each compressed archive.
The publisher's commit-keyed staging object for each archive decompresses to
the same entire tar stream as the release, including its member metadata.
All 12 pairs have different compressed hashes. The comparison rejects a
one-byte change to an actual Cargo license member and accepts the original.

The 1.98.0 macOS job declares `macos-15` in signed source and recorded
successful build and upload steps in its retained job metadata. The 1.97.1
job metadata records three successful target jobs and has empty step lists.
All four raw job-log endpoints returned HTTP 410. The target recipes identify
the expected jobs. The commit-keyed staging URLs leave attempt-specific
archive attribution open. This adds publisher evidence to R1 and the R2/R7
bootstrap inputs. The measured Checktrail cutoff, complete notice coverage,
and the remaining tool and producer qualification obligations retain their
recorded states.

The operator retains the four signed inputs, staged and published archives
and replay under `rust1980-1971-publisher-staging-2026-12-07`. Set `CUSTODY`
to its verified physical path and `RESULTS_ROOT` to a private directory. Use GnuPG, `jq` and Python 3.9 or
newer.

```sh
RECORD=docs/measurements/rust1980-1971-publisher-staging-2026-12-07.json
RESULTS=$(mktemp -d "$RESULTS_ROOT/rust-predecessors.XXXXXXXX") &&
  CUSTODY_SHA256=$(jq -er .custodyManifestSha256 "$RECORD") &&
  PROGRAM_SHA256=$(shasum -a 256 "$CUSTODY/replay.sh" | cut -d' ' -f1) &&
  test "$PROGRAM_SHA256" = "$(jq -er .replayProgramSha256 "$RECORD")" &&
  bash "$CUSTODY/replay.sh" "$CUSTODY" "$CUSTODY_SHA256" "$RESULTS" &&
  REPLAY_SHA256=$(shasum -a 256 "$RESULTS/measurement.json" | cut -d' ' -f1) &&
  test "$REPLAY_SHA256" = "$(jq -er .replaySha256 "$RECORD")" &&
  jq -S 'del(.replaySha256, .replayProgramSha256, .custodyManifestSha256)' \
    "$RECORD" > "$RESULTS/published.json" &&
  jq -S . "$RESULTS/measurement.json" > "$RESULTS/measured.json" &&
  cmp "$RESULTS/published.json" "$RESULTS/measured.json"
```

### Rust 1.98.1 delivery and original producer

The signed 1.98.1 manifest covers the three x86-64 Linux archives selected by
the web Tree-sitter profile. The pinned Rust container's arm64 platform uses
the musl target. All 165 files named in its three signed component install
manifests match the container toolchain layer by path and bytes. The separately
measured GNU toolchain is recorded in the Rust extensions measurement.

The [Rust 1.98.1 producer record](measurements/rust1981-original-publisher-ci-2026-12-07.json)
joins signed source at `48a229ceaefd4985c50990b14116b6d856af0985`, the
publisher's [original CI run](https://github.com/rust-lang/rust/actions/runs/33479775149)
and the selected signed release archives. Four jobs in attempt 1 recorded
successful `run the build` and `upload artifacts to S3` steps. The signed
source contains the job definitions and four target-specific Dockerfiles, which
match the files retrieved at the exact commit. The x86-64 GNU/Linux recipe
declares a 36-core CodeBuild runner and the arm64 GNU/Linux recipe declares an
8-core hosted runner. Qualification under Gate A section 2a remains open.

The publisher's staging bucket still served 12 selected archives at that
commit. The signed releases have different compressed hashes. All 12 pairs
decompress to the same full tar streams, including their member metadata.
The job associated with each archive is inferred from the signed target recipe.
The commit-keyed object URL and successful upload step identify the commit and
publish operation. An attempt-specific file or digest receipt remains missing.
The selection covers `rustc`, `cargo` and `rust-std` on x86-64 GNU/Linux and on
arm64 GNU/Linux and musl, plus arm64 GNU/Linux Clippy and Rustfmt and the
`wasm32-unknown-unknown` standard library. The replay rejects a one-byte
change to a staged Rustfmt license body in a valid tar stream. The original
stream passes again. Of 53 named notice occurrences, 47 match a named file in
the signed source. The other six are copies of two generated copyright
reports. Both report hashes match the reports in the earlier Rust 1.98.0
[copyright report comparison](measurements/rust-copyright-source-joins-2026-12-07.json).
Common license texts can match multiple source paths. The source path in
each record is one byte-equal example.

The signed source's `src/stage0` pins the July 16, 2026 Rust 1.97.1 manifest
and six Linux bootstrap archive candidates for `rustc`, `cargo` and `rust-std`.
The two GNU/Linux host triples come from the selected build recipes. The
record compares the six downloaded archive hashes against the stage0 pins and
the separately verified signed manifest. Of 28 named notice occurrences,
24 match files in the signed 1.97.1 source. The other four are two copies each
of `COPYRIGHT.html` and `COPYRIGHT-library.html`. Their hashes match the
macOS 1.97.1 reports in the earlier comparison.

The four original job-log endpoints returned HTTP 410. Step timings and
conclusions come from retained GitHub job metadata. Actual transitive tool
consumption, complete notice coverage and the original bootstrap producer
remain open. The [Rust CI guide](https://rustc-dev-guide.rust-lang.org/tests/ci.html#ci-jobs)
describes the publication flow from CI builds to the signed release.

The operator retains the source archives, original staging and release
archives, and replay under `rust1981-original-publisher-ci-2026-12-07`.
Verify the SHA-256 of `replay.sh` and `custody-manifest.json` against the record.
Set `CUSTODY` to the verified physical bundle path and `RESULTS_ROOT` to
a private directory. The replay
uses GnuPG, `jq` and Python 3.9 or newer.

```sh
RECORD=docs/measurements/rust1981-original-publisher-ci-2026-12-07.json
RESULTS=$(mktemp -d "$RESULTS_ROOT/rust-r7.XXXXXXXX") &&
  CUSTODY_SHA256=$(jq -er .custodyManifestSha256 "$RECORD") &&
  PROGRAM_SHA256=$(shasum -a 256 "$CUSTODY/replay.sh" | cut -d' ' -f1) &&
  test "$PROGRAM_SHA256" = "$(jq -er .replayProgramSha256 "$RECORD")" &&
  bash "$CUSTODY/replay.sh" "$CUSTODY" "$CUSTODY_SHA256" "$RESULTS" &&
  REPLAY_SHA256=$(shasum -a 256 "$RESULTS/measurement.json" | cut -d' ' -f1) &&
  test "$REPLAY_SHA256" = "$(jq -er .replaySha256 "$RECORD")" &&
  jq -S 'del(.replaySha256, .replayProgramSha256, .custodyManifestSha256)' \
    "$RECORD" > "$RESULTS/published.json" &&
  jq -S . "$RESULTS/measurement.json" > "$RESULTS/measured.json" &&
  cmp "$RESULTS/published.json" "$RESULTS/measured.json"
```
