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
| [47777785353](https://github.com/stsepelin/checktrail/actions/runs/47777785353), Gate A attempt 2, GitHub attempt 1, 2026-12-07 | `aadf3347` | On standard `macos-15`, configure and prepare passed. The original `dist` reached the declared cutoff after 15,568.984 s and exited on SIGTERM. Receipt upload and cleanup completed. The job ended at 12:35:04 UTC. [Terminal record](measurements/rust198-original-producer-2026-12-07.json).                                                                                                                                                                                                                                                                                                                                                                                                                              |

### macOS arm64 release and stage0 disposition

**R1 is eligible for publisher attestation.** The five-hour budget included 120 s for setup, 270.121 s measured preparation from the first-step clock, 180 s stop margin and 1,800 s finalization reserve. The 15,629.879 s original command window ended at 12:34:34 UTC. The pinned 99,657-byte receipt ZIP contains ten manifest entries and the manifest. The original job log binds the uploaded digest and records the final quiescent process census, volume deletion and namespace removal. The attempt produced no completed distribution. [Receipt and window](measurements/rust198-original-producer-2026-12-07.json) · [Hosted job](https://github.com/stsepelin/checktrail/actions/runs/47777785353/job/146489109480)

| Component             | Publisher evidence                                                                                                                                                                                                                                                                                                                                                                                                                                    | Outstanding                                                                                                                                                                                                                                                              |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| R1 Rust 1.98.0        | Rust's signed dated manifest authenticates the selected Cargo, rustc and rust-std packages. The signed source identifies commit `88d9e12ae178fab0fb5cc050a94da85685d449ea`. The original macOS CI job records successful build and upload steps. All three commit-keyed staging objects expand to the full signed release tar streams. All three packaged `builder-config` files match the 7,511 bytes of `bootstrap.toml` in the Checktrail receipt. | Complete inline and copied notices, including binary-linked inputs, and the selected SDK and tool dependencies. The commit-keyed staging objects establish no attempt-specific upload identity.                                                                          |
| R2 Rust 1.97.1 stage0 | The signed 1.98.0 source pins the dated manifest and its three selected macOS arm64 inputs. Their detached signatures verify under Rust's release key. Their tar streams match original staging at signed source commit `8bab26f4f68e0e26f0bb7960be334d5b520ea452`. The three packages contain the same 7,199-byte configuration. The publisher records a successful macOS target job.                                                                | The job metadata omits individual steps and the raw log endpoint returned HTTP 410. The original stage0 build, its Rust 1.96.0 bootstrap inputs and transitive tool use, and remaining inline and copied notices are open. R1's measured eligibility applies only to R1. |

The signer for both manifests and both source archives is the Rust release primary key `108F66205EAEB0AAA8DD5E1C85AB96E6FA1BE5FE`. The published measurements pin compressed sizes and hashes, the source recipe members, upstream run and job identities, and the complete decompressed staging streams. Each manifest marks its `reproducible-artifacts` package unavailable for this target. The retained records establish no separate publisher SBOM or independent rebuild attestation for these six packages. [Publisher staging and recipe evidence](measurements/rust1980-1971-publisher-staging-2026-12-07.json)

For each release, 29 packaged files match their corresponding signed source members byte for byte. Cargo contributes eight, the root and installed copies of its README and three licenses. Both READMEs credit OpenSSL and identify libgit2's GPLv2 linking exception. The standard library contributes four root files. The compiler contributes four root files, its installed README and the complete 12-file license directory copied by the signed packaging recipe. These are **29 occurrences per release**, including the 12 direct named-notice matches already recorded. The two generated compiler and library HTML reports per release separately match retained outputs of the original generator. The original replay also compared the tracked root assignments and the shipped submodule SPDX sections. [Member and recipe hashes](measurements/rust-macos-release-joins-2026-12-10.json) · [Named notice comparisons](measurements/rust-copyright-source-joins-2026-12-07.json) · [Generator and REUSE results](measurements/rust-generated-copyright-replay-2026-12-09.json)

**A06 remains open.** The package comparison covers copied documentation and the two generated reports. Cargo's README supplies the publisher's OpenSSL and libgit2 attribution. The exact linked inputs and their complete source notices still need reconciliation. The Xcode 26.2 and SDK notice inventory remains open beyond the three recovered originals. The original sccache producer toolchain, its remaining linked inputs and the remaining host-tool dependency notices also need verification. The separate 1.98.1 producer has its own R7 obligations.

### Offline replay

Set `A06_CUSTODY` to the retained A06 directory. Python 3.9 or newer, Bash, GnuPG, jq and shasum are required. The first command compares the original receipt entries, all six packages, their authenticated inputs and the four retained generator outputs. The second comparison replays the original publisher staging evidence, including the accepted archive and one-byte refusal. Both write results under a fresh temporary directory.

```sh
(
  set -eu
  results=$(mktemp -d)
  measured=docs/measurements
  python3 -IB scripts/producer-qualification/rust-macos-release-joins.py "$A06_CUSTODY" > "$results/joins.json"
  cmp "$measured/rust-macos-release-joins-2026-12-10.json" "$results/joins.json"
  python3 -IB test/rust-macos-release-joins-cases.py -v

  bundle="$A06_CUSTODY/rust1980-1971-publisher-staging-2026-12-07"
  record="$measured/rust1980-1971-publisher-staging-2026-12-07.json"
  test "$(shasum -a 256 "$bundle/replay.sh" | cut -d' ' -f1)" = "$(jq -er .replayProgramSha256 "$record")"
  bash "$bundle/replay.sh" "$bundle" "$(jq -er .custodyManifestSha256 "$record")" "$results/staging"
  test "$(shasum -a 256 "$results/staging/measurement.json" | cut -d' ' -f1)" = "$(jq -er .replaySha256 "$record")"
  jq -S 'del(.custodyManifestSha256,.replaySha256,.replayProgramSha256)' "$record" > "$results/expected.json"
  jq -S . "$results/staging/measurement.json" > "$results/actual.json"
  cmp "$results/expected.json" "$results/actual.json"
)
```

The terminal, staging and named notice records retain the bytes from `68bc41e1`. The generator and REUSE record retains the bytes from `347ea8f5`. The December 10 member comparison adds the package-to-source paths and the archive-to-receipt configuration comparison.
