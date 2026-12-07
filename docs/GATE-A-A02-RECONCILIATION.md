# Gate A A02 producer-facet reconciliation

Status: **closed** (2026-12-03), after a completeness pass at `main`
`c712f59536d5b9a770f6fb0019b8dffc659b872b` with the plan revision of #234.
This record is the A02 deliverable in the
[Gate A closure plan](GATE-A-CLOSURE-PLAN.md#3-ordered-work-ledger): every family
in [section 4](GATE-A-CLOSURE-PLAN.md#4-producer-coverage-checklist) has rows for
its selected producers and inputs, and each facet is separated into retained
evidence, open notices and open input edges. The rows were first written at
`8774627585e52027ae0ad29d94351f2126fb6434` (2026-12-01). Two review passes then
each found missing inputs or evidence, so the
[completeness pass](#completeness-pass) enumerated, mechanically, every producer
and input identity the selection sources name, and mapped each one to a row or
to a cited exclusion. The pass added rows G9 and T9, corrected the rows listed
there, and left no identity unmapped. A02 closes on that basis.

Reconciling a group does not close it. **No producer row and no notice facet
closes here.** Only the scoped build, output and identity facets listed in
[Facets closed by this record](#facets-closed-by-this-record) close, each within
the scope its record states. Every other facet keeps the exact remaining action
in its row. A12 joins the rows; A04–A11 own the producer work named in them.
Closing A02 closes the reconciliation only. No producer row, notice facet or
other ledger item changes state with it.

## How to read the rows

Each row carries the section 4 fields: selection source, pinned input, build
facet, output facet, original-notice facet, required child edges, evidence
identity and exact remaining action. Each facet has one state:

| State                | Meaning                                                                                                                                    |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `verified-in-repo`   | The record is in Git, its bytes match the hash that cites it, and its fields agree with each other and with the cited GitHub run metadata. |
| `retained-elsewhere` | Evidence exists outside Git (a private receipt cited by hash, a job log, an unmerged branch). It is cited, not claimed verified.           |
| `missing`            | No evidence exists, or only a label, a green job or a prepared workflow.                                                                   |
| `blocked`            | An exact prerequisite, authorization or infrastructure limit prevents the next action.                                                     |

A row whose selection source reads **removed: no selection source** keeps its
ID for traceability. An explicit plan revision withdrew its entry after a cited
search found nothing selecting it, so its facets are not applicable and it is
neither open nor closed.

"Scoped" means the facet holds only for the environment and command its record
names. A green CI job, a version label, a prepared workflow, decoded-cache
cleanup, class-payload byte equality and historical publisher byte equality are
not build facets. Genuine failed, empty and skipped outcomes are preserved.

Path abbreviations:

| Short  | Path                                                         |
| ------ | ------------------------------------------------------------ |
| `M`    | `docs/measurements/`                                         |
| `AI`   | `docs/measurements/artifact-identities-2026-10-21/`          |
| `PQ`   | `scripts/producer-qualification/`                            |
| `P`    | `docs/gate-a-profiles.v1.json`                               |
| `PLAN` | `docs/GATE-A-CLOSURE-PLAN.md`                                |
| `RP`   | `.github/native-rust198/profile.json`                        |
| `TSB`  | `.github/treesitter027-producer/` on `main` (merged in #228) |
| `WSB`  | `.github/wasi-sdk34-producer/` on `main` (merged in #237)    |
| `BYB`  | `.github/binaryen-producer/` on `main` (merged in #240)      |

## Verification performed for this record

Nothing was rebuilt and no project code ran. The checks were:

- Every in-repo record cited as `verified-in-repo` was re-hashed and matches the
  hash that cites it, including `M/temurin8-original-producer-2026-11-17.json`
  (`1b638af2…`), `M/temurin25-original-producer-2026-11-17.json` (`4ab30f4b…`),
  `M/dotnet-sdk11-original-producer-2026-11-16.json` (`0d5e575a…`),
  `M/diff-utils-original-producer-2026-11-16.json` (`64a94388…`),
  `AI/provider-independent-rebuild.json` (`3e522a00…`),
  `AI/wasm-independent-rebuild.json` (`3ab57aff…`) and `AI/fantomas.json`
  (`b74992fe…`). All 255 files of `AI/artifact-evidence-index.v1.json` and its 17
  repository inputs match their sizes and SHA-256 values.
- Decisive fields were read back: Temurin 8 `facetOutcomes.originalSourceBuild`
  true with every phase exit 0; Temurin 25 `originalSourceBuild` true,
  `cleanupComplete` false; SDK 11 `originalPinnedSourceProducerCommandCompleted`
  true; binutils and glibc-u13 `originalCommand.exitCode` 0.
- Cited hosted runs were compared with GitHub metadata (head SHA, conclusion and
  job times): binutils 41156027164 / job 124402896114 (`78a37bda`, 01:34:56→03:53:22);
  glibc-u13 44013052436 / job 133804370001 (`fe6461e3`); web runtime 41164549501 and
  41164549450 (`4fa62f60`); Node 22.16 41281232556 (`c5b7d394`); Go C-root
  41169132974 (`0ef52d40`). The Binaryen attempts 44111203429 and 44117534756 end
  with their `producer` job cancelled with no runner assigned; 44103960579 and
  44108730405 end with their `producer` job failed.
- The random-provider `SHA256SUMS` signature was verified offline with `gpgv`
  (`GOODSIG`, signing key `374EC75B485913604A831CC7C820C6D5CD27AB87`, primary
  `C874011F0AB405110D02105534365D9472D7468F`).
- The Rust 1.98.0 upstream `src/ci/github-actions/jobs.yml` at `88d9e12a` hashes
  to `RP` `upstreamJobSHA256` `ea1842b7…`.

## Completeness pass

[`scripts/gate-a-a02-identities.mjs`](../scripts/gate-a-a02-identities.mjs)
reads the selection sources as text and JSON and lists every producer and input
identity they name, with each source line. Nothing is executed or fetched. The
sources are directory trees, so a file added under them later is read without a
code change:

- `docs/gate-a-profiles.v1.json`;
- every JSON file under `scripts/producer-qualification/`, `.github/` and
  `scripts/producer-sdk10/`, which includes `RP`, the SDK 10 profile and `TSB`;
- the JSON files directly under `docs/measurements/artifact-identities-2026-10-21/`;
- the workflows under `.github/workflows/`;
- the Dockerfiles under `scripts/`.

An identity is any of:

- a URL, including any `${…}` template in it;
- a container image reference with a digest, or a `FROM` image;
- an archive file name, alone or at the end of a relative path, including a
  Debian name with an encoded epoch (`%3a`);
- a Git repository at a commit, including attestation source digests and OCI
  revision labels, and a commit pinned without a repository beside it, such as
  `cargoCommit`;
- a content pin: an artifact's name or URL together with its declared SHA-256,
  so different bytes under the same name are a different identity;
- a JSON object with a name (or npm `expectedName`) and a version, or an entry
  of a `versions` table;
- a profile tool version, Node runtime, runner or operating system;
- a workflow action, runner or `setup-*` version, including one a matrix
  supplies as a scalar, a flow sequence or a block sequence;
- an `apk` pin or an Xcode path.

JSON members are located by token, so the line numbers do not depend on
formatting. At `c712f595` this gives 6,428 identities from 141 files.

[`docs/gate-a-a02-identity-map.v1.json`](gate-a-a02-identity-map.v1.json) maps
each identity to one or more rows of this record, or to an exclusion that cites
a ruling below (R-SH14, R-SH15, R-SH16, R-SH18, R-TS19 or R-WA6). A content pin takes the
rule of the name or URL it pins. Each rule states how many identities
it matches and the SHA-256 of their sorted keys, so a new or replaced selected
identity fails the check even when an existing pattern would cover it.
`test/gate-a-a02-identities.test.ts` runs the enumeration over the repository,
and the CI impact planner runs it for every affected pull request, including
one that changes only this record. It fails on an unmapped identity, on a rule
whose matched set changed, on a rule without a nonempty row list or an
exclusion, and on a rule naming a row or ruling this record lacks. At
`c712f595`, 234 rules map 6,302 identities to 74 rows and exclude 126.
The identities added by the content pins, unpaired commits, epoch archive
names, npm names and matrix sequences all map to existing rows or rulings;
they add no row.

#237 then merged the A08 carrier `WSB`, whose two selection files add 170
identities. Three already matched existing rules and grew them: the Wasmtime
46.0.1 archive URL and its content pin, and the libedit content pin. The other
167 were unmapped, and each maps to a WASI row: the 63
crates of the reconstructed `wasm-component-ld` 0.5.30 resolution, its root and
its crates.io index to W5 (the adapter crate to W5 and W11); the WASI SDK
repository and submodule commits to W2, W3, W4 and W9; libxml2 to W8; and the
libedit archive name to S1. The crate archives that Tree-sitter also selects
keep T3 or T5 and gain W5. Wasmtime 46.0.1, the `ctest` runner, is excluded
under R-WA6. Rust 1.96.0 and the CMake, Ninja and ccache archives the carrier
pins had no row, so this record adds W12 and W13. The macOS 15 runner and
Xcode 16.4 stay with T9; W1 lists them among its child edges. At the mapping
commit, 248 rules map 6,470 of 6,598 identities from 148 files to 80 rows and
exclude 128.

The Gate A integration then merged #236 (A06), #238 (A09), #240 (A07), #241
(A05), #242 (A10) and #252 (A04), which add 128 identities. #236, #241 and #252
mapped theirs on their own branches. The A07, A09 and A10 carriers predate the
guard; their 108 identities map as follows, and none needs a new row:

- **A07.** #240 brings the Binaryen carrier to `main`:
  `BYB/selection.json:4-101` holds the 8-root selection. The main-root commit
  and the 7 Gitlink roots, with their archive URLs, map to B1. The row's "not on
  `main`" predates the merge; its facets are unchanged.
- **A09.** The Adoptium key's package-repository URL and its two keyserver
  copies, the 8u504-b01 and 25.0.4+7 Alpine archives with their signatures,
  `lib/src.zip`, the `jdk8u` and `jdk25u` source commits and the `temurin-build`
  recipe map to J7 and J8 as `PQ/temurin-publisher-attestation.v1.json` assigns
  them. In `.github/jvm-a09-producer/profiles.json`, Temurin 8u472-b08 maps to J1
  and J2: the JDK the Scala manifests name, and the one the scala-asm carrier
  infers. Temurin 22.0.2+9 and 23.0.2+7, Maven 3.9.8 and the wrapper's Maven
  3.9.6 map to J4, as child edges, not a Maven row (R-JV4). sbt 1.11.7 maps to
  J2; the v1.6.2 sbt runner and sbt-launch 1.11.7 map to J1, with the
  scala-library and scala-reflect outputs. `jline-native-3.29.0.jar`, an output
  of J4's release build, grows the J4 rule. The 8 containers J5's Makefile
  declares map to J5; their digests equal those in
  `AI/jline-native-source-bindings.json`. The carrier's `ubuntu-24.04` runner
  grows the R-SH16 exclusion, since no producer pins its toolchain.
- **A10.** The Fantomas 8.0.7 package and its `LICENSE.md` map to N1.
  FSharp.Core 10.1.203, which Fantomas pins and whose member N4 is, maps to N1
  and N4. Its nuspec repository commit `c23858a6` maps to N4: it names
  `dotnet/dotnet`, not this repository, so R-SH18 does not apply. Its
  `License.txt` and `ThirdPartyNotices.txt` at `c23858a6` grow the N4 rule, and
  the FCS notices at `dotnet/fsharp@5e9647f1` map to N3. The publisher SDK 11
  archive and the two CMS-signed metadata files that list it map to N7, as the
  consumed Temurin archives map to J7 and J8; N7's source build does not stand in
  for that binary (R-NT7). The signed `v11.0.100-rc.1.26425.128` source release
  and commit `3551975b` map to N7.

Some of these first matched rules for other rows: the Adoptium keyserver URLs
matched GR7's and J1's key-server rules, Temurin 8u472-b08 matched J7's Temurin 8
rule, the FSharp.Core package matched N1's NuGet rule, its repository commit
matched the R-SH18 exclusion, and the SDK 11 metadata and the source release's
signature download matched N8's rules. Each now has its own rule ahead of those,
which keep their reviewed sets. At the integration commit,
277 rules map 6,594 of 6,726 identities from 158 files to 82 rows and exclude 132.

The pass found these omissions and changes:

- **New rows.** G9, the shared libraries the GCC 12 candidate entry points
  load, which the A04 record lists. T9, the Xcode 16.4 / macOS SDK 15.5 host
  toolchain and the host tools that T1's original stages run. W8–W11, the
  WASI SDK's libxml2, GNU config files, sysroot runtime patches and component
  adapter. The A08 work in #237 reported them, and this record checked each
  against upstream wasi-sdk `5a0bf653`. That check also corrected W5 from
  `wasm-component-ld` 0.5.21 to 0.5.30.
- **Merged since the first pass.** #228 brought the Tree-sitter carrier to
  `main`: `TSB` now names the `main` directory, and `native-inputs.json` there is
  byte-identical to the branch head `f8d6306a`. Rows E2, E11, T1, T5, T7 and W6
  now cite `main`. #229 verified both halves of the .NET SDK 10.0.401 publisher
  attestation (N8). #227 hardened the A04 checker, which moved the A04 record's
  line numbers that GR6, G3, G4 and G8 cite. #231 made the Rust retention step
  require the tar end marker; no Rust attempt has run, so no facet changes (R1).
  #234 removed the emsdk 3 and Rust 1.90 entries (E9, E10) and recorded the
  2026-12-03 operator authorization in the rows it affects. With emsdk 3 gone,
  R-EM18 rules that emsdk 4's libc++ and libc++abi need no row of their own.
- **Corrected rows.** G1, whose image binaries the GCC 12 consumers load. G2
  and G8, which gain the Docker seccomp profile of the glibc builds. G8, whose
  build-dependency set is the same as G2's. E6, which gains the inputs of its
  Node source build. GR4 and R7, which gain the Docker images that carry the
  selected Go and Rust tools; R7's image consumers run the aarch64 toolchain.
  R7 and T8, whose publisher signatures the acquisition controller checks but
  whose proofs are not retained. T7, which gains the npm its carrier pins.

Some rows match no enumerated identity, because their selection is cited
elsewhere: O7 and R5 (image and host-tool selections), R6 (upstream recipe),
W7 and W10 (upstream recipe files), S3 and S4 (copied headers and notice unions),
T6 (grammar manifest) and, until A10's selection record (below), N7 (the SDK 11
measurement record). E9 and E10 have no
selection source.

The enumeration does not read controller code (`*.py`, `*.mjs`) or the other
measurement records under `docs/measurements/`. Pins that appear only there are
reached through the rows that cite those records, not through the guard.

## Go/random

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| GR1 | terraform-provider-random 3.9.1 linux/arm64 release | `P:93`, `P:2341-2344`, `P:3199`; `src/terraform-extensions-contract.ts:8-12` | ZIP 5,964,673 B `7c7fbb88…`; executable 17,039,522 B `0dbc7f4e…`; source `b59b1791…` (`AI/random-provider.json:28-48,126-133`) | **verified-in-repo (scoped)**: offline independent source build of the exact executable with official Go 1.26.8 (`AI/provider-independent-rebuild.json:53,135`) and a source→executable→ZIP build with source-built Go (`AI/provider-source-built-complete-rebuild.json:1526,1708`). The original publisher command (release action `dd7ca5a3` on ubuntu-24.04) was not re-run (`AI/provider-original-producer-binding.json:73-87`) | **verified-in-repo**: rebuilt executable and ZIP equal the pinned bytes; signed `SHA256SUMS` verified | **missing** (partial): LICENSE and per-module named notices retained (`AI/provider-notice-inventory.json`); inline, copied/generated, Go runtime/stdlib and BoringSSL inclusion open (`AI/provider-notice-inventory.json:4102`; `AI/random-provider.json:179-190`) | Publisher producer: GR2, GR3, GR5; publisher release action and runner (R-GO1). Inputs of the credited rebuilds, which are not GR2/GR3: the linux/arm64 Go SDK `211ffced…` (`AI/provider-independent-rebuild.json:58`) and the darwin/arm64 host tools and packager (`AI/provider-source-built-complete-rebuild.json:1443-1475`); rows GR10 and GR11 | `AI/random-provider.json`, `AI/provider-independent-rebuild.json`, `AI/provider-independent-zip-repack.json`, `AI/provider-source-built-complete-rebuild.json`, `AI/provider-original-producer-binding.json`, `AI/provider-notice-inventory.json` | Complete the notice reconciliation; keep the publisher-action edge open per R-GO1; join in A12 |
| GR2 | Go 1.26.8 linux/amd64 (provider compiler) | `AI/provider-original-producer-binding.json:73-87` (`providerCompiler`) | `go1.26.8.linux-amd64.tar.gz` 66,897,291 B `d0f743b3…`; source 34,150,120 B `4e39b98e…`; the go.dev index has no publisher signature | **verified-in-repo (scoped)**: source build on darwin/arm64 from the prebuilt go1.27.1 darwin seed; `bootstrapBuildProvenanceReproduced:false` (`AI/provider-compiler-source-rebuilds.json:8`) | **verified-in-repo**: the complete official archive reproduced byte for byte (`AI/provider-compiler-source-rebuilds.json:4,100`) | **missing** (partial): named notices `AI/provider-compiler-inputs/go1.26.8-original-notices.txt`; inline and copied open (`AI/provider-compiler-source-git-binding.json:12311`) | GR6 (C-root ancestry); GR7; GR8; GR9; BoringCrypto objects and compiled fixtures (R-GO2) | as cited | Join to GR6 or record the seed scope; close the copied-payload edges; inline notices |
| GR3 | Go 1.24.13 linux/amd64 (packaging compiler) | `AI/provider-original-producer-binding.json:73-87` (`packagingCompiler`); `AI/random-provider.json:191-197` | `go1.24.13.linux-amd64.tar.gz` 78,709,986 B `1fc94b57…`; source `639a6204…` | **verified-in-repo (scoped)**: as GR2; ZIP repack with Go 1.24.13 (`AI/provider-independent-zip-repack.json:105`, limits `:218`) | **verified-in-repo**: whole archive equal | **missing** (partial): named notices retained; inline open | tz 2025a; FIPS v1.0.0-c2097c7c; BoringCrypto; bootstrap (GR6) | as cited | As GR2 |
| GR4 | Go 1.27.1 SDK (selected `go` tool and darwin seed) | `P:63`, `P:1600-1603`; `.github/workflows/ci.yml:93` (version label only); the `golang` image of 15 tool Dockerfiles under `scripts/` and `.github/workflows/ci.yml` | selected slot `native-linux-arm64-node22` (`P:1600-1605`): `go1.27.1.linux-arm64.tar.gz` 67,009,954 B `3450b45a…` (`M/go-workspaces-2026-10-08.json:782-787`); other slots unpinned (R-GO3); image `docker.io/library/golang@sha256:ae5a2316…`, not bound to an archive pin; darwin seed `go1.27.1.darwin-arm64.tar.gz` in `AI/provider-bootstrap-sdk-rebuild.json`; source `4e408aba…` (`PQ/go-bootstrap.v1.json:1360`) | **verified-in-repo (scoped)**: darwin source build descending from the same prebuilt seed, so circular (`AI/provider-bootstrap-sdk-rebuild.json:45,7092`); linux/amd64 from the C root is GR6 | **verified-in-repo (normalized only)**: 15,639 regular members equal after signature normalization; the signed archive differs (`AI/provider-bootstrap-sdk-rebuild.json:6903`) | **missing** (partial): named notices retained; inline open | tz 2026c (`AI/provider-bootstrap-timezone-rebuild.json:80`); FIPS; GR6 | as cited | Confirm the current go-extensions consumer still uses the pinned linux-arm64 bytes; pin any other selected slot (R-GO3); bind the `golang` image's Go SDK to a pinned archive; join to GR6 |
| GR5 | Linked Go modules and SDK-vendored modules | `AI/provider-notice-inventory.json` (27 module metadata, 3 vendored); `AI/provider-rebuild-inputs.json:1139,1721` | 58 module ZIPs match `go.sum`; 27 match the binary metadata | n/a (compiled into GR1) | n/a | **missing** (partial): named module notices retained; inline and copied open | none | as cited | Notice reconciliation in A12 |
| GR6 | Go C-root chain from `go1.4-bootstrap-20171003` (the supported C bootstrap). Predecessors (`stages[].predecessor`): 1.17.2 and 1.17.13 from the C bootstrap; 1.20.14 from 1.17.13; 1.22.12 from 1.20.14; 1.24.13 from 1.22.12; 1.26.8 and 1.27.1 from 1.24.13 | `PLAN:172-174`; `PQ/go-bootstrap.v1.json:5-14,17`; `docs/UPSTREAM-GO-BOOTSTRAP.md:3-8` | `go1.4-bootstrap-20171003.tar.gz` 11,009,739 B `f4ff5b5e…`; 7 source archives; catalog `1ef7849a…` (unchanged on `main`); image `coqorg/coq@sha256:1f69b922…` | **verified-in-repo (hosted, single job)**: [run 41169132974](https://github.com/stsepelin/checktrail/actions/runs/41169132974), job 124443077288, `0ef52d40`, linux x64, 04:34:38→04:57:18; 8 stages, 30 original commands, every exit 0; owned containers cleaned (`M/go-c-root-hosted-2026-10-31/observation.json`). Also a local emulated replay (`AI/provider-c-root-sdk-and-generator-replays.json:5,11685-11691`). Historical Go 1.4.2 builds stay failed (`:11671`) | **verified-in-repo (seals only)**: per-stage SDK manifest seals and `historicalRegularOutputComparison: match` ×8 in the retained receipt; the SDK payloads are not retained (artifact 13030528427 expired) | **missing**: named `recognizedOriginalNoticeFiles` per stage only; embedded and inline open (`docs/UPSTREAM-GO-BOOTSTRAP.md:91-93`) | GCC 12 via `CC=gcc` (**blocked** on A04; `PQ/gcc12-publisher-attestation.v1.json:3734`); glibc-u13; gcc-defaults (G4); image ancestry (Shared) | `M/go-c-root-hosted-2026-10-31/observation.json` (aggregate record binding the receipt and job log by hash; both are detailed records retained outside Git) | Join the A04 compiler edge; complete notices |
| GR7 | Copied tz archives 2025a, 2025c, 2026c | `AI/provider-compiler-timezone-rebuilds.json:100`; `AI/provider-bootstrap-timezone-rebuild.json:80` | 406,409 B `58b3770b…`; 408,125 B `8f55634d…`; 408,467 B `b2d18a7c…`; IANA signer `7E3792A9…7E34` (`AI/provider-timezone-source-signatures.json:20`) | **verified-in-repo (scoped)**: exact ZIP reconstruction with mutation and restoration | **verified-in-repo** | **missing** (partial): tzcode/tzdata LICENSE retained; inline open | Original producer of the copied ZIPs (R-GO4) | as cited | Keep the original-producer edge open per R-GO4 |
| GR8 | FIPS snapshots v1.0.0-c2097c7c and v1.26.0 | `AI/provider-compiler-fips-snapshot-rebuilds.json:4` | `daf3614e…` / `9b28f847…` | **verified-in-repo**: byte-exact rebuild with the original `mkzip` (`:3802`) | **verified-in-repo** | **missing** (partial): LICENSE/README retained; inline open | Generated arithmetic (O3) and assembly; compilers (`:4288`) | as cited | Close the generated-code edges |
| GR9 | Source generators: fiat wrapper/inversion, addchain v0.4.0, Pigeon parser, Unicode class file | `AI/provider-compiler-inputs/go1.24.13-fiat-generate.go.txt:91-92,120,129` | addchain v0.4.0; pigeon `v1.0.1-0.20200224192238-18953b277063` (`1330cb42…`) | **verified-in-repo (scoped)**: 12 wrapper and 12 inversion members (`AI/provider-fiat-wrapper-source-rebuilds.json:186,749`), Pigeon and Unicode (`:3920`); whole generators re-run, 36 files match (`:5584-6903`) | **verified-in-repo** | **missing** (partial): named LICENSEs in `AI/provider-compiler-inputs/fiat-producer-chain-original-notices.txt:1-267`; inline open | Historical Go 1.17.2 patch and builder image (`:2003-2007`); dependency Git bindings; O3 | as cited | Dependency Git bindings; historical compiler identity; notices |
| GR10 | Go 1.26.8 linux/arm64 SDK (compiler of GR1's independent rebuild) | `AI/provider-independent-rebuild.json:58` | `211ffced…` | **verified-in-repo (scoped)**: source cross-build on darwin/arm64 (`AI/provider-arm64-compiler-sdk-rebuild.json`) | **verified-in-repo**: `earlierCompilerArchiveInputMatchesExactly` and `wholeOfficialSdkArchiveBytesEqual` true | **missing** (partial): named notices match source and the retained bundle; inline open | bootstrap seed (as GR2); copied payloads | `AI/provider-arm64-compiler-sdk-rebuild.json` | Bootstrap and copied-payload edges; notices |
| GR11 | Go 1.24.13 darwin/arm64 SDK (packager of GR1's source-built complete rebuild) | `AI/provider-source-built-complete-rebuild.json:1443-1475` | official darwin/arm64 1.24.13 archive | **verified-in-repo (scoped)**: native darwin/arm64 source build (`AI/provider-native-packager-sdk-rebuild.json`) | **verified-in-repo (normalized only)**: every regular member matches after the pinned signature normalization; `wholeSignedArchiveByteEquality:false` | **missing** | bootstrap and copied inputs (open per the record's scope) | `AI/provider-native-packager-sdk-rebuild.json` | Bootstrap and copied-input closure; notices |
<!-- prettier-ignore-end -->

## Emscripten/tooling

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | emsdk 4.0.15 Linux x64 prebuilt SDK (emscripten-releases `b412b630…`) | `PQ/web-runtime.v1.json:25-29`; `PQ/emsdk-producer-metadata.v1.json:5,136-141` | `wasm-binaries.tar.xz` 353,229,388 B `c0ed25c3…`; 6 tool bodies hashed (`PQ/web-runtime.v1.json:301-338`) | **missing**: `producerBuildReproduced:false` (`PQ/emsdk-producer-metadata.v1.json:221`) | **missing**: consumed only | **blocked**: the metadata catalog awaits operator review before any live fetch (`docs/SDK-PRODUCER-METADATA.md:16-19,64-66`) | E3–E8; V8 clang updater, Binaryen nested Gitlinks, depot_tools (`PQ/emsdk-producer-metadata.v1.json:200-215`) | catalog state `source-only-metadata-catalog-pending-network-review` (`:3`) | Operator review of the catalog; then acquire metadata. Closure path per R-EM3 |
| E2 | emsdk 4.0.15 macOS arm64 prebuilt and emsdk tool source `389a68bc` | `TSB/native-inputs.json:7536-7586` | 295,804,600 B `1669390c…` | **missing** | **missing** | **missing** | As E1; E11 | selection on `main` (#228); no build or output evidence | As E1 (R-EM3) |
| E3 | emsdk 4 LLVM `3388d406…` | `PQ/web-runtime.v1.json:49-53`; `PQ/emsdk-producer-metadata.v1.json:163-169` | source 249,946,873 B `155db3c7…` | **missing** | **missing** | **missing** | E12 (bootstrap clang); E13 (Debian stretch sysroot); E7 (CMake); E8 (Ninja) | identity only | Closure path per R-EM3 |
| E4 | emsdk 4 Binaryen `cf756c92…` (not Binaryen 132) | `PQ/web-runtime.v1.json:43-47`; `PQ/emsdk-producer-metadata.v1.json:13-16,156-162` | 5,635,344 B `ae68318b…` | **missing** | **missing** | **missing**: `binaryen-license` role not acquired (`:65-73`) | Nested Gitlinks (`:206-209`) | identity only | As E3 |
| E5 | Emscripten source `09f52557…` | `PQ/web-runtime.v1.json:37-41`; `PQ/emsdk-producer-metadata.v1.json:98-111` | 34,344,232 B `f34167d7…` | **missing** | **missing** | **missing**: the selected LICENSE was never read | npm `package-lock.json` (`:107`) | identity only | Read the LICENSE and lock as data; then as E3 |
| E6 | Node SDK in emsdk: `node-v22.16.0-linux-x64` | `PQ/web-runtime.v1.json:55-59`; `PQ/emsdk-producer-metadata.v1.json:170-176`; the source build's profile `PQ/node-original.v1.json` | 30,425,588 B `f4cb75bb…`; the source build's inputs: `node-v22.16.0.tar.xz` and 144 npm packages of its documentation cache (`PQ/node-original.v1.json`, `source`, `docCache`) | **retained-elsewhere**: Node 22.16.0 source build, [run 41281232556](https://github.com/stsepelin/checktrail/actions/runs/41281232556) (success, `c5b7d394`); no in-repo record | **missing**: the join from that build to the emsdk-shipped binary is not established (`docs/NODE-ORIGINAL-PRODUCER.md:64-65`) | **missing** | GCC 12 via the coq image (A04); the source archive and documentation-cache packages named in the pinned-input cell | run URL only | Add an in-repo record of run 41281232556; join per R-EM13 |
| E7 | CMake 3.21.3 (emsdk bootstrap) | `PQ/web-runtime.v1.json:61-65`; `PQ/emsdk-producer-metadata.v1.json:177-183` | 44,689,957 B `a19aa9fc…` | **missing** | **missing** | **missing** | none recorded | identity only | As E3 |
| E8 | Ninja `1.12.1.chromium.4` (emsdk bootstrap) | `PQ/web-runtime.v1.json:73-77`; `PQ/emsdk-producer-metadata.v1.json:191-197` | 182,403 B `3f1f1cc0…` | **missing** | **missing** | **missing** | none recorded | identity only | As E3 |
| E9 | emsdk 3 LLVM/Ninja, Binaryen, libc++/c++abi, Emscripten, Node SDK and CMake producers | **removed: no selection source** (2026-12-03, [`PLAN` section 4 revision](GATE-A-CLOSURE-PLAN.md#4-producer-coverage-checklist)). `git log c712f595 -S'emsdk 3'` finds only the plan commit `706f59b4` and this record's `f8a217ca`, and `--all` finds no other selection source; every emsdk selection is 4.0.15 (`PQ/web-runtime.v1.json:4`; `.github/treesitter027-producer/native-inputs.json:7605`; `M/web-runtime-original-builds-2026-11-16.json:7`) | none | not applicable | not applicable | not applicable | none | search evidence only | None while no selection source exists; emsdk 4 components stay in E1–E8 and E11–E13 (R-EM1) |
| E10 | Rust 1.90 producer | **removed: no selection source** (2026-12-03, as E9). `git log c712f595 -S'Rust 1.90'` finds only `706f59b4` and `f8a217ca`, and `-S'1.90.0'` only `d048430c`, which added the synthetic fixture `PQ/web-runtime-controller.test.mjs:68`; `--all` finds no other selection source. `PQ/web-runtime-controller.mjs:213-214` sets a minor-version floor of 90, which selects nothing; the selected web-runtime Rust is 1.98.1 (`PQ/web-runtime-acquisition.v1.json:76`) | none | not applicable | not applicable | not applicable | none | search evidence only | As E9. The A06 guard "Earlier Rust 1.90 evidence does not substitute" stays in `PLAN` (R-EM1) |
| E11 | Node 22.16.0 darwin-arm64 and Python 3.13.3 macOS arm64 bundled with emsdk 4.0.15 mac | `TSB/native-inputs.json:7552-7571` (`primary`) | Node 47,716,750 B `1d7f34ec…`; Python 44,280,478 B `2b0899d7…` (emscripten-releases deps) | **missing** | **missing** | **missing** | none recorded | selection on `main` (#228); no build or output evidence | Producer path under R-EM3 |
| E12 | Bootstrap clang `llvmorg-22-init-6852-g2384a6a2-1` Linux x64 | `PQ/web-runtime.v1.json:31-35` | 55,581,368 B `50e91dcf…` | **missing** | **missing** | **missing** | none recorded | identity only | As E3 |
| E13 | Debian stretch amd64 sysroot v2 | `PQ/web-runtime.v1.json:67-71` | 57,245,972 B `01cffcc3…` | **missing** | **missing** | **missing** | Debian packages inside the sysroot | identity only | As E3 |
<!-- prettier-ignore-end -->

## GNU/C

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| G1 | binutils 2.40-2 (Debian) | `PQ/binutils.v1.json:3,12`; `docs/UPSTREAM-PRODUCER-BUILDS.md:7-13` | `.dsc` `cd75da78…` and the full catalog; image digest | **verified-in-repo**: hosted [run 41156027164](https://github.com/stsepelin/checktrail/actions/runs/41156027164), one job, 2 h 18 m, `78a37bda`; `dpkg-buildpackage -b -us -uc --jobs=4` exit 0 (`M/binutils-original-producer-2026-11-16.json:124-135`); configured outcomes kept with their failures (FAIL 70, XPASS 7, ERROR 275; `:136,236-239,306`) | **missing**: no output package identities; log and transport cited by hash only (`:15-20`); the 1-day artifact is gone. The outputs are required: the GCC 12 consumers' candidate `as` and `ld` load the image's `binutils`, `binutils-x86-64-linux-gnu`, `libbinutils` and `libctf0` 2.40-2 (`PQ/gcc12-publisher-attestation.v1.json:2666`, `candidateEntryPoints`) | **missing** (partial): 338/338 build-dependency archive notices matched (`M/c-original-notice-coverage-2026-11-16.json:6-48`); binutils source notices absent (`:50-108`) | GCC 12 (**blocked** on A04; the executed compiler is not named); glibc-u13; G7 | as cited | Capture binutils `debian/copyright` and upstream `COPYING*` from the authenticated source; record the output package identities and join them to the image packages the consumers load |
| G2 | glibc 2.36-9+deb12u13 | `PQ/c-producer-profiles.v1.json:7046`; `docs/UPSTREAM-PRODUCER-BUILDS.md:386-392` | descriptor and Debian source from the catalog; 161 pins; source signature checked (`M/glibc-u13-original-producer-2026-11-17.json:22`) | **verified-in-repo**: [run 44013052436](https://github.com/stsepelin/checktrail/actions/runs/44013052436), job 133804370001, 59 min, `fe6461e3`, exit 0 (`:88-95`); the earlier failure (run 43851418265, `nptl/tst-cancel4`) is kept (`:96-103`); 13 empty reports and 20 XPASS kept as failed evidence (`:104-168`); `completeConfigurationInventoryAssessed:false` (`:169-180`) | **retained-elsewhere**: 24 non-empty packages, manifest `6d0b7f0f…`; payloads not replayed (`:74-87,181`) | **retained-elsewhere** (partial): 6 source notice documents by hash; 149/149 dependency archives matched; inline selection open (`:129`) | GCC 12 (**blocked** on A04); binutils; u14 bootstrap transaction; 22 multilib packages (A04 unresolved); the container's seccomp profile, Docker 28.0.4's default with two additions (`PQ/glibc-seccomp.v1.json`; moby `6430e49a`, tag signature not verified), a run configuration that is not copied into outputs | as cited | Assess the configuration inventory; inline notices; retain or reference the notice texts |
| G3 | GCC 12.2.0-14+deb12u1 | `PLAN:176-206`; `PQ/c-producer-profiles.v1.json:58` | Debian bookworm `InRelease`, `.deb` and `.dsc` per the A04 record | **blocked**: withdrawn by the section 2a operator exception; earlier `.github/workflows/upstream-gcc.yml` failures stay historical | publisher-attested path only: `PQ/gcc12-publisher-attestation.v1.json` with `a04Closed:false`, `classificationAttained:false`, 61 unresolved | **missing** (partial): archive and source notices including `COPYING.RUNTIME` verified; source-header reconciliation open (`docs/GCC12-PUBLISHER-ATTESTATION.md:80-90`) | G4; G9; glibc-u13 | `PQ/gcc12-publisher-attestation.v1.json`, re-checked by the hardened checker of #227 | A04. The record's A02 requirement was observed while A02 was open, and the verifier writes it as not verified whatever the plan says |
| G4 | gcc-defaults 1.203 (`gcc`/`g++` 4:12.2.0-3 driver links) | `PQ/gcc12-publisher-attestation.v1.json:5011,5033` (child edges); added to section 4 by this record | package name and version only | **missing** | **missing** | **missing** | none recorded | none | Authenticate through the signed Debian index as in A04; add output and notice evidence |
| G5 | libtool 2.4.7-7~deb12u1 | `AI/provider-fiat-wrapper-source-rebuilds.json:10303` (prerequisite for the GMP reconstruction) | `.dsc` `4285486d…`; orig `dd637e27…`; debian `c9e5cb0a…` | **verified-in-repo (scoped)**: upstream `./configure`, `make`, `make install` exit 0, kept from an otherwise failed driver (`:10340,10667`); Debian patches, `debian/rules` and tests not run | **missing**: not recorded | **missing** (partial): named notices `AI/provider-compiler-inputs/fiat-producer-chain-original-notices.txt:13227-13783,14220`; inline open | GCC 12; image autotools | as cited | Establish the selected identity (R-GC5) |
| G6 | GMP 2:6.2.1+dfsg1-1.1 | `AI/provider-fiat-wrapper-source-rebuilds.json:10267` | `.dsc` `2831ed4f…`; orig `471b9e46…`; debian `4e3e324d…` (signer trust not verified) | **verified-in-repo (scoped)**: 2 Debian patches, autoreconf, configure, make, `make check` passed, install (`:10340`); not the Debian recipe and not a byte reproduction | **verified-in-repo (scoped)**: runtime manifest in the C-root record (`libgmp.a` `a52bece3…`) | **missing** (partial): named notices at `AI/provider-compiler-inputs/fiat-producer-chain-original-notices.txt:11259-12551,14124`; inline open | GCC 12; G5; image autotools | as cited | Establish the selected GMP producer (R-GC6) |
| G7 | C build-dependency transactions (binutils 338, gcc-12 229, glibc-u13 149; 583 distinct archives) | `AI/provider-c-root-sdk-and-generator-replays.json:11693`; `M/c-original-notice-coverage-2026-11-16.json:6-48` | signed APT indexes; source descriptors verified offline | n/a | n/a | **verified-in-repo (documentary)**: notice bytes retained and matched; the literal `GPL-2.0` reference is unresolved (`AI/README.md:250-256`) | each archive's producer (R-GC7) | as cited | Identify archives whose bytes are copied into selected outputs (R-GC7) |
| G8 | glibc 2.36-9+deb12u14 | `PQ/c-producer-profiles.v1.json:4173`; A04 lists a u14 consumer (`PQ/gcc12-publisher-attestation.v1.json:4647`) | catalog | **missing**: [run 41169132895](https://github.com/stsepelin/checktrail/actions/runs/41169132895) succeeded but left no record; a green job is not a facet | **missing** | **missing** | GCC 12 (A04); the same 149 build-dependency archives as G2 (the `glibc` and `glibc-u13` profiles pin identical `apt-archives` sets); the seccomp profile as in G2 | none | Record what the u14 build produced and consumed, or rule u14 unselected (R-GC8) |
| G9 | Shared libraries the GCC 12 candidate entry points load: isl 0.25-1.1 (`libisl23`), mpclib3 1.3.1-1 (`libmpc3`), mpfr4 4.2.0-1 (`libmpfr6`), zlib 1:1.2.13.dfsg-1 (`zlib1g`), libzstd 1.5.4+dfsg2-5 (`libzstd1`) and jansson 2.14-2 (`libjansson4`); gmp's `libgmp10` (G6) and binutils' libraries (G1) load the same way | `PQ/gcc12-publisher-attestation.v1.json:2666` and the other `consumers[].candidateEntryPoints[].loadedLibraries`; added to section 4 by this record | image file paths and hashes in the A04 record; no archive pin | **missing** | **missing** | **missing** | none recorded | identity only | These are candidates: A04 records `cc1`, `cc1plus`, `as` and `ld` as candidate entry points, which create no consumer edge until a recipe is shown to run them (`docs/GCC12-PUBLISHER-ATTESTATION.md:64-71`). When A04's consumer inventory establishes that one ran, authenticate the owning packages through the signed Debian index as in A04 and add their notices; otherwise record them as unused |
| G10 | Linux kernel UAPI headers 6.1.164-1 (`linux-libc-dev`) that `cc1` read in the traced Go C-root build | `PQ/gcc12-publisher-attestation.v1.json` `childEdges` (traced, opened by `cc1`); added to section 4 by this record | image file paths and hashes in the A04 record; no archive pin | **missing** | **missing** | **missing** | none recorded | identity only | A child edge of A04's traced consumption: A04 does not compare it with its archive. Authenticate the owning package through the signed Debian index as in A04 and add its notices |
<!-- prettier-ignore-end -->

In rows G5 and G6, a `:` line reference without a file is in
`AI/provider-fiat-wrapper-source-rebuilds.json`. In every other row it refers to
the file most recently named in the same cell or row.

## OCaml/Coq

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| O1 | OCaml 4.07.1+flambda compiler and stdlib | image opam metadata `ocaml-variants.4.07.1+flambda` `c46ba1ef…` (`AI/provider-fiat-wrapper-source-rebuilds.json:10115`) | ocaml/ocaml `9803cf37…`; flexdll `7f565ef8…`; 2 image-declared patches (`:6918,6957`) | **verified-in-repo (scoped, source-built reconstruction)**: patches, configure, `make world`, `make world.opt`, install: 8 commands exit 0 (`:7077`); host not recorded (R-OC12) | **verified-in-repo (scoped)**: `ocamlc` `a3c0bc48…`, `ocamlopt` `ced49cd9…` (`:10340`) | **missing** (partial): named LICENSE and COPYING (`AI/provider-compiler-inputs/fiat-producer-chain-original-notices.txt:9908-10500`); inline open | release bootstrap bytecode; GCC 12 (**blocked** on A04); binutils; glibc | as cited | Bind to the image toolchain actually used (O7, R-OC9) |
| O2 | Coq 8.13.2 | image tag `coqorg/coq:8.13.2`, digest `1f69b922…` (`:4871`) | `coq-8.13.2.tar.gz` 6,952,855 B `1e7793d8…`; commit `34da65af…` | **verified-in-repo (scoped)**: `configure -coqide no -native-compiler no`, `make coq`, install exit 0 (`:4929,4963`); IDE and docs excluded; the frozen recipe omitted `SOURCE_DATE_EPOCH` (`:5073`) | **verified-in-repo (scoped)**: `coqc` `c76dbbfc…` | **missing** (partial): CREDITS and LICENSE (`:5075`); inline open | O7; GCC 12 | as cited | R-OC9, R-OC10 |
| O3 | Fiat Cryptography standalone OCaml targets | `AI/provider-compiler-inputs/go1.24.13-fiat-generate.go.txt:91-92`; the SDK Dockerfile is attributed by hash only | fiat-crypto `23d2dbc4…` with 10 submodules, 2,115 files (`:2593,5182`) | **missing**: `make -j4 standalone-ocaml SKIP_BEDROCK2=1` succeeded only with a 64 MiB stack; the default-stack build failed and is kept (`:5287,5462,5549-5583`); the original recipe is not retained (R-OC10) | **verified-in-repo (scoped)**: 6 executables; `word_by_word_montgomery` `17e864ff…`; 36/36 Go files match (`:6900-6903,7467`) | **missing** (partial): fiat-crypto and submodule notices; inline open | O2; O7; image GMP; GCC 12 | as cited | Retain the original Go SDK Dockerfile bytes and select the targets (R-OC10, R-OC11) |
| O4 | findlib (ocamlfind 1.9.1) | image opam `8192b004…` (`:10115`) | ocaml/ocamlfind `678148e5…` | **verified-in-repo (scoped)**: configure, all, opt, install, query exit 0 (`:10340`) | **verified-in-repo (scoped, local)**: `bin/ocamlfind` `b2eb4759…` and `lib/findlib/findlib.cmxa` `9d250a44…` (`:12149-12159`); not bound to the image toolchain (O7) | **missing** (partial): LICENSE (`AI/provider-compiler-inputs/fiat-producer-chain-original-notices.txt:10502`); inline open | O1 | as cited | R-OC9; notices |
| O5 | num 1.5-1 | image opam `51a23e26…` | ocaml/num `6138255c…` plus image patch `f9388003…` | **verified-in-repo (scoped)**: build and `make test` exit 0; the original `findlib-install` exit 2 is kept as a failure; manifest install of 60 files (`:10918-11552`) | **verified-in-repo (scoped)**: 60-file install plan | **missing** (partial): LICENSE and LICENSE-findlib (`AI/provider-compiler-inputs/fiat-producer-chain-original-notices.txt:10526,10732`); inline open | O1, O4 | as cited | R-OC9; notices |
| O6 | zarith 1.14 | image opam `d6b1ce7a…` | ocaml/Zarith `667d7429…` | **verified-in-repo (scoped, build only)**: configure and build exit 0; **original `make tests` exit 2, kept as failed**; the Bytes-compat profile also failed (opcode 0x18); install exit 0 (`:11553-12179`) | **verified-in-repo (scoped)**: `zarith.cma` `5f9a512b…` (`:12030`) | **missing** (partial): LICENSE (`AI/provider-compiler-inputs/fiat-producer-chain-original-notices.txt:10756`); inline open | O1, G6 | as cited | Keep the failed tests failed; R-OC9; notices |
| O7 | Image-prebuilt opam toolchain (OCaml, findlib, zarith, num) used by the O2 and O3 builds | O2/O3 recipes `OPAMSWITCH=4.07.1+flambda` (`:5287`) | image digest and opam metadata (`:10115`) | **missing**: no byte binding to O1, O4, O5 or O6 | **missing** | **missing** | image ancestry | none | R-OC9 |
<!-- prettier-ignore-end -->

In the OCaml/Coq table, a `:` line reference without a file is in
`AI/provider-fiat-wrapper-source-rebuilds.json`.

## JVM

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| J1 | Scala 2.13.18 distribution and compiler (`scala-compiler`, `scala-library`, `scala-reflect`, ZIP) | `P:77`, `P:1885-1888`, `P:3199`; `src/scala2-artifacts.ts:1-43`; `scripts/scala-extensions-tools.Dockerfile:7` | ZIP 22,720,670 B `9c90562f…`; five lib JARs (`src/scala2-artifacts.ts:5-38`); source `scala/scala@98f40d00` (`AI/scala-component-inventory.json:65-77`) | **missing**: `independentCompilerRebuildPerformed:false` (`AI/scala-component-inventory.json:1049`); the source-tree match is attribution, not a build | **verified-in-repo (delivery only)**: three JARs GOODSIG/VALIDSIG under `2A5E8B33…` (`AI/scala2.json:115-196`) with tamper/restore controls; the ZIP is unsigned (`:198`) | **missing** (partial): root LICENSE, NOTICE and `doc/licenses/*` retained (`AI/scala2.json:64-107`); completeness not claimed (`:244`) | J2–J6; the JDK that built it (unknown) | `AI/scala2.json`; `AI/scala-component-inventory.json` | Identify the original 2.13.18 release recipe; one measured single-job hosted attempt (section 2a); notices for J6 |
| J2 | scala-asm 9.9.0-scala-1 (117 classes in `scala-compiler.jar`) | `AI/scala-component-inventory.json:88-91,7692-7719` | tag `v9.9.0-scala-1` = `e8ac5559`; JAR `75ac366e…`; source JAR `c4a40287…` | **missing**: the original recipe is `sbt ci-release` on Temurin 8 (`AI/scala-asm-inputs/release.workflow.txt:12-17`); an independent `javac` matched 117/117 classes but `wholeJarPackagingReproduced:false` (`AI/scala-asm-independent-class-build.json:20-26,2166-2167`); A09 says class-payload matches alone do not close | **verified-in-repo (payload only)**: mutation 116/117 then restore 117/117 (`:739-740,1453-1454`) | **missing** (partial): ASM header and fork license retained; 104/105 members carry the BSD preamble (`AI/scala-asm-source-bindings.json:1031-1040`) | J7 (compiler); sbt and plugins (unpinned); generated `MANIFEST.MF` (`:1041`) | as cited | One measured attempt of the original `sbt` package step producing the whole JAR |
| J3 | java-diff-utils 4.16 | `src/scala2-artifacts.ts:12-18`; `AI/scala-component-inventory.json:91` | JAR 78,743 B `62040303…` (`M/diff-utils-original-producer-2026-11-16.json:289-293`); source `637cb7b6` | **verified-in-repo (scoped)**: `mvn -B package` exit 0 (`:154-165`); 142 passed, 3 skipped (not credited), `LR*` excluded (`:238-249`); local Temurin 8 / Maven 3.10.0 linux/arm64 profile substituting for the original Zulu 8/11/17 matrix (`:144-150`, R-JV3) | **verified-in-repo (local)**: 42/42 classes identical; whole-JAR equality false and kept (`:275-295`) | **missing** (partial): root LICENSE retained; 171 dependency texts retained privately (`:166-235`) | J7; Maven 3.10.0; 303 plugin and dependency JARs; Spotless 2.30.0 (`:5-17`) | `M/diff-utils-original-producer-2026-11-16.json`; raw log `4edd0536…` retained elsewhere | Dependency and plugin producer edges; notices; the original Zulu matrix stays open (R-JV3) |
| J4 | JLine 3.29.0 Java bundle (`jline-3.29.0-jdk8.jar`) | `src/scala2-artifacts.ts:33-38`; `AI/scala-component-inventory.json:1660-1756` | JAR `ed268048…`; source `jline/jline3@c095db83` (`:79-84`) | **missing**: SourceFile attributes do not establish a build (`:7522`) | **missing**: hash only, no signature (`docs/SCALA-EXTENSIONS.md:78-79`) | **missing** (partial): root BSD and `bsd_jline` retained; components not mapped | J5; the producing JDK and Maven (unknown); jansi/ffm/jna/jni components (`:1662-1750`) | `AI/scala-component-inventory.json` | One measured attempt of the original Maven build of the `jdk8` bundle, with original test outcomes |
| J5 | JLine native (`libjlinenative` ×15) | `AI/scala-component-inventory.json:1757-,7521` | 15 members equal to the committed prebuilt files; declared Makefiles, C sources and JNI headers `jdk-11+28` (`AI/jline-native-source-bindings.json:5-193`) | **missing**: no Makefile, compiler or native payload executed (`:4`); `actualProducerBuildInputsVerified:false` (`:332`) | **missing**: in-tree prebuilt binaries | **missing** (partial): 5 `retainedNotices` (`:237-331`); the declared JNI headers are inputs, not notice payloads (`originalByteControls`) | 8 `declaredContainerDigestVariables` (`:195-236`); declared JNI headers (`declaredJniHeaders`); macOS SDK | `AI/jline-native-source-bindings.json` | One measured hosted attempt of the original native Makefile, or a per-producer section 2a classification; join containers and headers |
| J6 | Scala bundled resources (27 fonts, 2 minified jQuery files) | `AI/scala-component-inventory.json:1051,7572` | 3 Material Icons fonts bound to `google/material-design-icons@f63ad8dc`; 5 to host bytes; jQuery from WebJar 3.7.1 | **missing** | **missing**: 19 of 27 fonts unbound (`AI/scala-primary-font-payload-bindings.json`); 2/2 jQuery bound | **missing** (partial): CC-BY-4.0 and jQuery MIT retained; other fonts unattributed | J1 build (`project/ScaladocSettings.scala`) | `AI/scala-material-font-bindings.json`; `AI/scala-primary-font-payload-bindings.json`; `AI/scala-jquery-resource-bindings.json` | Bind or attribute the 19 fonts |
| J7 | Temurin JDK 8u504-b01 linux/aarch64 | used as the compiler of J2/J3 (`AI/scala-asm-independent-class-build.json:3-6`); scala-asm release workflow (`AI/scala-asm-inputs/release.workflow.txt:12-15`, minor version unpinned); see R-JV1 | publisher archive 102,617,391 B `57b7ed8a…` (checksum matched, publisher signature not verified); source tag `jdk8u504-b01_adopt` = `1358e1b2`; recipe `temurin-build@e6ba7dec` | **verified-in-repo (scoped)**: `original-temurin-build` exit 0 after 504 s, 13 phases exit 0, cleanup verified, tracked source unchanged (`M/temurin8-original-producer-2026-11-17.json:137-144,505-517,568-585`) | **verified-in-repo (local)**: new archive `eaa5c924…`; **not equal** to the publisher archive (`:198-241`) | **missing** (partial): 4 root notices byte-equal in publisher and source-built archives (`:242-284`); `wholeNoticeClosureClaimed:false` | boot JDK 1.7.0_261; GCC 7.5.0; generator JDK 1.8.0_412; 13 external JARs; ALSA (`:117-136,308-342`); the publisher binary actually consumed (R-JV2) | `M/temurin8-original-producer-2026-11-17.json`; snapshot `3983c61a…` retained elsewhere | Join the consumed publisher archive by publisher signature or byte equality (R-JV2); child edges; notices |
| J8 | Temurin JDK 25.0.4+7 (Alpine linux/aarch64) | `P:72`; `src/jvm-toolchain-pins.ts:1-23`; `scripts/scala-extensions-tools.Dockerfile:1` | **missing** archive pin: 4 member pins and the image digest only (R-JV8); source `jdk-25.0.4+7_adopt` = `a2ce02c3` | **verified-in-repo (scoped, build only)**: exit 0 after 1,948 s (`M/temurin25-original-producer-2026-11-17.json:680-691`); the original final capture failed and is kept (`:705-714`) | **verified-in-repo (local)**: new archive `b3116190…`; publisher equality false (`:252`); the launcher equals the selected pin | **missing**: 3 metadata-only occurrences; the `legal/` inventory is absent (`:288-311`) | boot JDK 24.0.2 (signature verified, `:391-397`); GCC 10.3.1 musl; generator JDK; Ant 1.10.15; external JARs; carrier image (`:2-152`) | `M/temurin25-original-producer-2026-11-17.json` | **missing** for row closure: the retained work volume (`:159-164`) was disposed of on 2026-12-03 and its absence verified (`M/temurin25-work-volume-disposal-2026-12-03.json`, R-JV11); the archive pin and `legal/` inventory are recorded under A09 (see below). Reconcile notices; record child edges |
<!-- prettier-ignore-end -->

### A09 update (2026-12-03)

The rows above are the A02 reconciliation and are not rewritten. A09 adds the
following evidence; [GATE-A-A09-JVM-PRODUCERS.md](GATE-A-A09-JVM-PRODUCERS.md)
has the detail. No JVM row closes.

- **J1, J2, J4, J5:** manual budget-aligned carriers for the original recipes are
  ready to dispatch (`.github/workflows/upstream-jvm-a09.yml`). Their build facets
  stay **missing** until a run is recorded. The published Scala manifests state
  `Created-By: 1.8.0_472 (Temurin)`, which answers R-JV1 for the Scala JARs; the
  scala-asm JDK stays inferred. The J1 ZIP is produced by scala/scala-dist, an
  open child edge.
- **J6:** `M/scala-font-attribution-2026-12-03.json` classifies all 27 font
  members, none unbound: 6 exact-source, 8 exact hosted payloads, 7 derived
  containers (4 of them MTX EOTs bound by their 14 stored tables only) and 6
  attributed from embedded Apache-2.0 records. The Source Code Pro license
  reference stays open, so the notice facet stays **missing** (partial).
- **J7, J8:** the consumed publisher archives are joined by Adoptium's detached
  signatures under the pinned key (`scripts/producer-qualification/temurin-publisher-attestation.v1.json`),
  which answers R-JV2 for both rows. The classification stays source-built; it is
  not section 2a publisher attestation. J8's selected archives are pinned (R-JV8):
  the arm64 and amd64 Alpine archives, each byte-equal to the image's
  `/opt/java/openjdk` apart from `lib/src.zip`, which the image build deletes.
  J8's `legal/` inventory is recorded.
- **J8 cleanup:** the retained work volume was disposed of under the operator's
  authorization and its absence verified
  (`M/temurin25-work-volume-disposal-2026-12-03.json`, R-JV11). J8 is no longer
  blocked on cleanup; notice reconciliation and child edges keep it open.

## .NET

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| N1 | Fantomas 8.0.7 NuGet package | `P:82`, `P:2056-2059`; `src/fsharp-format-pins.ts:3-7` | nupkg 7,093,840 B `cbf317a4…`; source `fsprojects/fantomas@13099e46` (`AI/fantomas-source-observations.json:5-21`) | **missing**: no default pipeline or Pack observed (`AI/fantomas-source-observations.json:3016`; `AI/fantomas.json:438`; R-NT6) | **verified-in-repo (delivery only)**: NuGet repository signature with refusal controls (`AI/fantomas.json:59-67,350-430`), re-verified (`M/fsharp-format-signature-native-2026-11-16.json:56-70`) | **missing** (partial): `fantomas-LICENSE.txt` retained; `noticeToSelectedComponentMappingComplete:false` (`AI/fantomas.json:349`) | N7 (build SDK); FsLexYacc 13.0.0; FSharp.Core 10.1.203 (N4). N2, N3 and N5 are outputs observed by this row's pipeline, not prerequisites | `AI/fantomas.json` | A10: run the original default pipeline on the declared SDK 11, record outcomes and Pack, or classify per section 2a |
| N2 | Fantomas.Core.dll | `src/fsharp-format-pins.ts:16-18` | 1,951,232 B `69738cba…` | **missing** | **verified-in-repo (identity)**: of its 36 debug documents, 33 match Fantomas source, 1 has a verified embedded checksum, 1 is unresolved and 1 lacks a checksum (`AI/fantomas-source-observations.json:1812-1817`); the 192/217 figure (`AI/README.md:38`) is the package-level total | **missing** | none beyond N1's inputs; produced by N1's pipeline | `AI/fantomas-source-observations.json` | Covered by N1 |
| N3 | Fantomas.FCS.dll | `src/fsharp-format-pins.ts:21-23` | `0274b668…`; upstream `dotnet/fsharp@5e9647f1` | **missing** | **verified-in-repo (identity)** | **missing** (partial): FCS LICENSE and ThirdPartyNotices retained | `dotnet/fsharp@5e9647f1`; vendored `.deps` absent from the archive | as N2 | Covered by N1; bind the `.deps` inputs |
| N4 | FSharp.Core.dll bundled in the package | `src/fsharp-format-pins.ts:11-13` | `4a626d62…` | **missing** | **verified-in-repo (identity)** | **missing**: no FSharp.Core-specific notice retained | observed source attribution: SourceLink `dotnet/dotnet@c23858a6…` (`AI/fantomas-source-observations.json:1029-1036`); its build is unverified. The .NET Standard 2.1 `AssemblyAttributes.fs` document (N5) belongs here | as N2 | Own producer row (R-NT9) |
| N5 | SDK-generated `AssemblyAttributes.fs` | `AI/fantomas-sdk-generated-documents.json:26-63` | 3 documents, 2 contents, projected from pinned templates | **missing**: `nativeMsbuildGeneratorExecuted:false` (`:95-99`) | **verified-in-repo (projection only)**: controls fail as expected and restore (`:65-94`) | **missing** (partial): MSBuild LICENSE retained | `Microsoft.FSharp.Targets` templates. By producing assembly (`:26-63`): the .NET Standard 2.1 document belongs to FSharp.Core (N4); the two .NET Standard 2.0 documents belong to Fantomas.Core and Fantomas.FCS (N1) | `AI/fantomas-sdk-generated-documents.json` | The two Fantomas documents join when N1's pipeline runs; the FSharp.Core document joins only through N4 |
| N6 | `Microsoft.NETCore.App.Ref` 10.0.12 and host files | `src/fsharp-format-pins.ts:27-` | members of the musl SDK archive; 368/368 match (`AI/fantomas.json:91-103`) | **blocked**: as N8 | **verified-in-repo (identity)**; the glibc archive is a non-matching control (`:104-310`) | **missing** | none: a member of the N8 archive, owned by A05 | `AI/fantomas.json` | Closes with A05 (R-NT10) |
| N7 | SDK 11 `11.0.100-rc.1.26425.128` via VMR source build | `AI/fantomas-source-observations.json:41-45` (`buildSdkActuallyObserved:false`) | VMR `dotnet/dotnet@3551975b`; seed SDK `11.0.100-rc.1.26420.103`; PrivateSourceBuiltArtifacts `b5975790…` (`M/dotnet-sdk11-original-producer-2026-11-16.json:313-350`) | **verified-in-repo (scoped)**: bootstrap, prep and `./build.sh -sb --clean-while-building` exit 0 in 1,174 s (`:69-140,280-310`); cleanup and snapshot verified (`:330-345`); one pre-execution failure kept; post-build immutability not verified | **verified-in-repo (local)**: SDK `e2d010a6…` (`11.0.100-dev`), archive `071032e6…` (`:15-54`); not equal to the publisher SDK (`:60-67`) | **retained-elsewhere** (partial): the local SDK observation held 306 notice occurrences. All ten named seed SDK notice files match their pinned source blobs, including the root installer notice. All 15 selected ARM64 replacement package notices match source. Ten match exactly and five match after CRLF-to-LF conversion. | The SDK seed and companion source-built bundle match the original build input hashes and name the same source commit. All 15 ARM64 replacements match and verify with the Microsoft author signature. The public Ubuntu ARM64 companion declares seed build 20260820.3 and the same VMR commit. The prerequisite image belongs to the measured local linux-arm64 build. The signed release source archive names `3551975b` in its pax header. The observed Git tag also points to that commit. The selected Fantomas win-x64 SDK is bound separately by the SHA-512 listed in both CMS-verified release metadata files (`PQ/fantomas-sdk11-selection.v1.json`). | `M/dotnet-sdk11-original-producer-2026-11-16.json`, [`dotnet-sdk11-seed-inputs-2026-12-07.json`](measurements/dotnet-sdk11-seed-inputs-2026-12-07.json), [seed license and runtime payload reconciliation](measurements/dotnet-sdk11-seed-notice-source-2026-12-07.json); [TestHost transport and Ubuntu ARM64 companion](measurements/dotnet-sdk11-seed-testhost-transport-2026-12-07.json) | Qualify the original seed producer execution and reconcile remaining component notices. Upstream tests remain unobserved. |
| N8 | SDK 10.0.401 | `P:80-81`; `scripts/fsharp-format-tools.Dockerfile:2`; `AI/fantomas.json:91-103`; `PQ/dotnet-sdk10-publisher-attestation.v1.json` | musl arm64 archive 232,549,940 B `830d3b4b…` and the other selected archives of the A05 record; prepared source `e34a38d2` and seed retained unused (`scripts/producer-sdk10/profile.json:141-202`) | **blocked**: withdrawn by the section 2a operator exception | **verified-in-repo (publisher attestation, 6 of 7 requirements)**: the `dotnet/dotnet` `v10.0.401` source release verifies with the pinned release key and equals the pinned commit; the `v10.0.112` source release of the 10.0.12 shared components verifies with the same key at commit `95017c71`, the commit the signed `v10.0.401` source names (#241); the CMS signatures of `release.json` and `releases.json` verify with the pinned signer and trust root, and both list the SHA-512 of each selected archive (#229; `docs/DOTNET-SDK10-PUBLISHER-ATTESTATION.md:12-30`). The OpenPGP route stays broken ([dotnet/core#10730](https://github.com/dotnet/core/issues/10730)). `a05Closed:false` | **verified-in-repo (publisher attestation)**: every notice-named member of both archives is byte-identical, or identical after line-ending conversion, to a notice file of one of the two signed source releases, and the two third-party notice files equal the files the publisher's build ships under their names (#241; `PQ/dotnet-sdk10-publisher-attestation.v1.json` `notices`) | runtime 10.0.12 (shared-component source `v10.0.112`); Roslyn 5.9.0; image layers (Shared). N6 is a member of this archive, not a prerequisite | `PQ/dotnet-sdk10-publisher-attestation.v1.json`, checked by `PQ/dotnet-sdk10-attestation.py check-record` | A05: regenerate the record once the verifier reads A02's state from the plan ledger. The record's `a02` input was observed while A02 was open, and the verifier requires it to stay not verified |
<!-- prettier-ignore-end -->

The N7 seed evidence in [`dotnet-sdk11-seed-inputs-2026-12-07.json`](measurements/dotnet-sdk11-seed-inputs-2026-12-07.json) is pinned at SHA-256 `4e7e061ce8d568c04e8ef4e12589dc1084d42054035797010164fbf6ba6b71ad`.

### .NET 11 seed SDK notices

The [seed notice measurement](measurements/dotnet-sdk11-seed-notice-source-2026-12-07.json)
reconciles `11.0.100-rc.1.26420.103` Linux ARM64 at its embedded VMR commit
`1d599674e31ad86ca9e6e1dad7055b531e4d58e4`. The replay checks the raw Git commit hash,
reconstructs selected source trees and verifies the license and notice blobs.
Each of the three SDK and shared framework `.version` files names that commit.

All ten named notice files in the SDK tarball match exact source blobs, including
the root license, the WindowsDesktop files and the SourceLink licenses. The
runtime installer commits the complete root notice at
`src/runtime/src/installer/pkg/THIRD-PARTY-NOTICES.TXT`. The pinned
`dotnet-host.proj` copies that file to `ThirdPartyNotices.txt`, and the SDK
member matches all 78,151 bytes.

A same-length one-byte change in the root notice fails the whole-file source
check and leaves all nine other matches intact. Source attribution for the
individual components and their transitive notices remains open.

The 13 replacement NuGets whose exact archive identities and Microsoft author
signatures are bound by the [previous seed record](measurements/dotnet-sdk11-seed-inputs-2026-12-07.json)
all carry a third-party notice matching the pinned runtime or ASP.NET Core
source. Nine match byte for byte and four match after CRLF-to-LF conversion.
In the SDK tarball, 198 files match the signed .NET runtime pack and 134 files
match the signed ASP.NET Core runtime pack. The `libhostfxr.so` match is under
`host/fxr`; the other matches are under the corresponding shared framework.
The transport record below joins the two remaining replacements. The original
seed producer execution stays open.

The operator retains the source trees and program under
`sdk11-seed-notice-source-2026-12-07`. Verify `replay.py` and the custody manifest
against the recorded hashes. Set `CUSTODY` to the verified physical bundle
path and `SEED_INPUTS` to the prior
`sdk11-seed-inputs-2026-12-07` bundle. Run from a checkout containing both
measurements with Python 3.9 or newer and `jq` on `PATH`. Use a private
`RESULTS_ROOT` for the fresh replay files.

```sh
RECORD=docs/measurements/dotnet-sdk11-seed-notice-source-2026-12-07.json
RESULTS=$(mktemp -d "$RESULTS_ROOT/sdk11-seed.XXXXXXXX") &&
  CUSTODY_SHA256=$(jq -er .custodyManifestSha256 "$RECORD") &&
  PROGRAM_SHA256=$(shasum -a 256 "$CUSTODY/replay.py" | cut -d' ' -f1) &&
  test "$PROGRAM_SHA256" = "$(jq -er .replayProgramSha256 "$RECORD")" &&
  python3 -I "$CUSTODY/replay.py" "$CUSTODY" \
    "$SEED_INPUTS/dotnet-sdk-11.0.100-rc.1.26420.103-linux-arm64.tar.gz" \
    docs/measurements/dotnet-sdk11-seed-inputs-2026-12-07.json \
    "$SEED_INPUTS/replacements" "$CUSTODY_SHA256" > "$RESULTS/replay.json" &&
  REPLAY_SHA256=$(shasum -a 256 "$RESULTS/replay.json" | cut -d' ' -f1) &&
  test "$REPLAY_SHA256" = "$(jq -er .replaySha256 "$RECORD")" &&
  jq -S 'del(.replaySha256, .replayProgramSha256, .custodyManifestSha256)' \
    "$RECORD" > "$RESULTS/published.json" &&
  jq -S . "$RESULTS/replay.json" > "$RESULTS/measured.json" &&
  cmp "$RESULTS/published.json" "$RESULTS/measured.json"
```

### .NET 11 TestHost replacements and ARM64 source-build companion

The [TestHost transport record](measurements/dotnet-sdk11-seed-testhost-transport-2026-12-07.json)
verifies both exact packages from Microsoft's public `dotnet11-transport`
feed. Both archive sizes and SHA-256 hashes match the replacement pins. The
pinned Linux ARM64 .NET verifier accepted both Microsoft author signatures
with networking disabled and certificate revocation set to offline. Both
signed manifests name the SDK seed's VMR commit. The native package notice
matches the runtime source byte for byte. The neutral notice matches after
CRLF-to-LF conversion. A valid ZIP changing one notice byte failed with
`NU3008`, and the two original packages passed when restored.

Together with the previous measurements, all 15 selected replacements now
have exact archive identities, verified author signatures and corresponding
source notice bodies. Ten notice bodies match exactly and five match after
CRLF-to-LF conversion.

Microsoft's public Ubuntu 24.04 ARM64 source-build companion contains 373
NuGet packages. Its `.version` and `VerticalManifest.xml` identify the same VMR
commit and declare the Ubuntu ARM64 build vertical in build `20260820.3`.
Both TestHost packages named by that manifest are present. The companion's
Ubuntu `corerun` and the signed transport feed's Linux `corerun` have different
sizes and hashes. Both companion TestHost notices match the runtime source.
Original build command receipts and full component-level notice attribution
remain open.

The operator retains the exact packages, source-built companion, runtime
notice and replay under `sdk11-seed-testhost-transport-2026-12-07`. Set
`CUSTODY` to the verified physical bundle and `RESULTS_ROOT` to a private
directory. The replay uses the recorded installed Linux ARM64 Docker image,
Python 3.9 or newer and `jq`.

```sh
RECORD=docs/measurements/dotnet-sdk11-seed-testhost-transport-2026-12-07.json
RESULTS=$(mktemp -d "$RESULTS_ROOT/sdk11-testhost.XXXXXXXX") &&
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

## Rust/bootstrap

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R1 | rustc 1.98.0 original `dist` for aarch64-apple-darwin | `RP:149-153`; `.github/native-rust198/profile_constants.py:2-4` | `rustc-1.98.0-src.tar.xz` 244,440,040 B `271fa73d…` (`RP:80-86`); source `88d9e12a`; 37 configure arguments and the dist command (`RP:23-76`) | **missing**: no original command has run. Attempt 1 ([run 47463487296](https://github.com/stsepelin/checktrail/actions/runs/47463487296), `58878623`, 2026-12-05) was a setup failure after 29 s of preparation. On the hosted runner it verified all four inputs and the stage0 manifest under the pinned Rust release key, then refused the Rosetta sccache check, and its receipt did not keep the probe's output. Diagnostic run 47463935632 showed Rosetta present and working, and `nobody` starting sccache from `/` but not from a directory it cannot enter. The probable cause is the inherited runner workspace directory, which was not tested directly. This is not a section 2a measurement, and a causal repair is pending (`M/rust198-original-producer-2026-12-05.json`; [RUST198-PRODUCER.md](RUST198-PRODUCER.md)) | **missing**: required outputs named only (`RP:113-118`) | **missing**: no licence bodies retained yet; collection authorized on 2026-12-03 | R2–R5; cargo `797e8a9b` (`RP:22`) | `.github/native-rust198/PUBLIC-COHORT.json` (retention now requires the tar end marker, #231); readiness diagnostics only | One fresh dispatch of the repaired carrier: the measured, budget-aligned attempt (see budget assessment) |
| R2 | Stage0 rustc / cargo / rust-std 1.97.1 aarch64-apple-darwin | `RP:87-110` | `6076cad3…`, `2d84a74e…`, `a4895f5c…` | n/a | n/a | **missing** | Rust release key and manifest signature (R-RS11): checked before every carrier build. Each archive's `.asc` and the signed dated `channel-rust-1.97.1.toml` (`03569b18…`) must verify under primary key `108F…E5FE`, and the manifest's `xz_hash` and the source's `src/stage0` must equal the pins. Also verified once outside a workflow on 2026-12-03 ([RUST198-PRODUCER.md](RUST198-PRODUCER.md#input-verification)) | `.github/native-rust198/carrier.py` (`acquire`) | Notices |
| R3 | sccache 0.10.0 x86_64-apple-darwin | `RP:122-129` | 15,340,648 B `0925fe78…` (project hash pin; the mirror has no publisher signature). The bytes equal the binary in mozilla/sccache `v0.10.0`'s `x86_64-apple-darwin` release archive (`6d4a7780…`) | n/a | n/a | **missing** | Rosetta (observed by the carrier before each build) | `RP` `originalSccache` | Notices |
| R4 | Xcode 26.2 / macOS SDK (`DEVELOPER_DIR`) | `RP:67`; `.github/native-rust198-notices/notice_custody.py:27-40` | observed build `17C52`; no byte pin | n/a | n/a | **retained-elsewhere**: the three selected bodies of Xcode 26.2 (17C52) were sealed by the `xcode-notices` job of run 47463487296, then authenticated and recovered with the operator's recipient key. They are `License.rtf` (174,787 B, `73f9e70b…`), `License.pdf` (186,137 B, `8570d48a…`) and `Acknowledgments.pdf` (1,278,722 B, `836d79b2…`), retained privately and bound by hash (`M/rust198-original-producer-2026-12-05.json`). Whether these three are the complete SDK notice set is not assessed | none | `M/rust198-original-producer-2026-12-05.json` | Assess whether the three selectors cover the SDK's notice obligations (A12) |
| R5 | Host native tools: the complete `TOOLS` set (python3, git, make, cmake, ninja, clang, clang++, ar, ranlib, ld, strip, xar, pkgbuild, hdiutil) | `.github/native-rust198/admission.py:6` | runner-provided; hashed at runtime | n/a | n/a | **missing** | none | none | Bound in the host receipt of the R1 attempt |
| R6 | Upstream recipe identity (`src/ci/github-actions/jobs.yml`) | `RP:130-135` | `upstreamJobSHA256` `ea1842b7…` | n/a | n/a | n/a | none | **verified-in-repo**: the upstream file at `88d9e12a` hashes to the pin | none |
| R7 | Rust 1.98.1 prebuilt: the x86_64-linux archives consumed by the retained web-tree-sitter 0.27.1 build, and the `rust` image of the Rust tool images | `P:71`; `scripts/producer-qualification/web-runtime-acquisition.v1.json:76`; `docker.io/library/rust@sha256:c913be57…` in 3 tool Dockerfiles under `scripts/` and `.github/workflows/ci.yml:2696` | x86_64-linux rustc, cargo and rust-std archives pinned in the acquisition profile (`components`); the image by its index digest only. Its consumers run on `ubuntu-26.04-arm` (`.github/workflows/ci.yml:2670-2673`), so they use the image's aarch64 toolchain, which the x86_64 pins cannot identify; the aarch64 rustc archive is pinned in `M/rust-extensions-2026-10-09.json:1720-1721` | **missing**: R1 builds 1.98.0 darwin and does not cover 1.98.1 (R-RS2) | **missing**: the acquisition controller refuses unless `gpg` reports `VALIDSIG` from the pinned Rust signer `108F6620…` over `channel-rust-1.98.1.toml` and each component's URL and hash appear in it (`PQ/web-runtime-inputs.mjs:293-336`), and T3's runs passed that step, but no proof is retained or cited | **missing** | Rust 1.98.1 source and bootstrap | none | Retain the publisher-signature proof for the x86_64 archives as delivery evidence; bind the `rust` image's aarch64 toolchain to the aarch64 archives; producer path for 1.98.1 (R-RS2) |
<!-- prettier-ignore-end -->

## WASI

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W1 | WASI SDK 34.0 arm64-macos release | `AI/wasm-toolchain.json:19-21`; `docs/CONTEXT-GRAMMARS.md:71-73` | 180,322,002 B `9c593981…` | **missing**: the carrier `WSB` and `.github/workflows/wasi-sdk34-producer.yml` (merged in #237) select it (`WSB/inputs.json:654-763`), with no attempt | **missing**: the grammar rebuild consumes it byte-exactly; that is consumer evidence | **missing** (partial): of the 11 retained notice files (`AI/wasm-notice-observations.json:45-144`), 7 are WASI-side (WASI SDK, wasi-libc, wasi-headers, libedit, LLVM); the other 4 (`:55-89`) belong to Binaryen (B1). The release ships no notices (`:53,153`) | W2–W6; W8–W13; libedit (S1); macOS SDK/Xcode 16.4 on `macos-15`, the host toolchain T9 also covers (`WSB/inputs.json:527-541`) | `AI/wasm-toolchain.json`; `AI/wasm-notice-observations.json` | One measured attempt of the `WSB` carrier in an assigned producer slot; R-WA5, R-WA6, R-WA7 |
| W2 | WASI SDK source `5a0bf653` (tag `wasi-sdk-34`) | `AI/wasm-notice-observations.json:5-12`; `WSB/inputs.json:766-778` (source archive), `:905-928` (upstream commit and repository) | 48,831 B `3d7bc84a…` | **missing** | n/a | **verified-in-repo (input bytes only)**: root LICENSE (`:47-53`) | none | as cited | Part of W1 |
| W3 | wasi-libc `2e6fb9d8` | `AI/wasm-notice-observations.json:22-27,31-32`; `WSB/inputs.json:779-789` (source archive), `:799-804` (submodule) | 2,670,964 B `f25ccd52…` | **missing** | **verified-in-repo (scoped)**: 25 of 35 selected headers byte-match archive members (`AI/wasm-sdk-header-sources.json`) | **missing** (partial): LICENSE, musl COPYRIGHT, cloudlibc, wasi-headers retained (`:91-126`) | none | as cited | Part of W1 |
| W4 | LLVM `895aa2c8` (WASI SDK compiler graph) | `AI/wasm-notice-observations.json:31`; `WSB/inputs.json:793-798` (submodule) | **missing**: no source archive pin; LICENSE and 8 headers fetched by raw URL (`:137-144`) | **missing** | **verified-in-repo (scoped)**: 8 headers byte-match | **missing** (partial): root LICENSE only | none | as cited | Pin the source archive |
| W5 | wasm-component-ld 0.5.30 | upstream unlocked `cargo install wasm-component-ld@0.5.30` (wasi-sdk `5a0bf653` `cmake/wasi-sdk-toolchain.cmake:272-287`). The `0.5.21` that upstream CI's `build-only-sysroot` job installs (`.github/workflows/main.yml:175,192`) contributes nothing to the selected archive. The published binary embeds `wasm-component-ld-0.5.30` (`WSB/inputs.json:461-486`). The reconstructed resolution of the original unlocked install (`PLAN` "Decisions (2026-12-03): A08 WASI SDK 34"): its 63 crates (`WSB/inputs.json:18-460`, root `:490-494`; `WSB/cargo-resolution.json:36-806`) and the crates.io index it filters (`WSB/cargo-resolution.json:18-21`) | lock `WSB/wasm-component-ld.lock` `00e5c92c…` (`WSB/inputs.json:487`), 63 packages; resolution record `7ae17cfd…` (`:489`); each crate by its registry checksum | **missing** | **missing** | **missing** | Rust 1.96.0 (W12); the crates.io resolution at build time, including W11 | `WSB/cargo-resolution.json` (a reconstruction, not the original job's log) | Build in W1's attempt, which checks the offline resolution against the lock; notices of the 63 crates |
| W6 | Wasmtime 48.0.1 | #237 rules that the selected Wasmtime is 48.0.1, the version the repository's consumers use (R-WA6). Selected as Tree-sitter inputs: the 48.0.1 C API (`TSB/native-inputs.json:7504-7513`) and 48.0.1 crates (`TSB/native-inputs.json:1995-2007`) for T1, and 48.0.5 crates for T3 (`scripts/producer-qualification/web-runtime-acquisition.v1.json:4622-4637`) | 48.0.1 C API 12,858,876 B `9e3c636e…` | **missing** | **missing** | **missing** | none | selection identities only | Producer facet for the 48.0.1 C API, which #237's carrier does not cover (R-WA6); the T1 and T3 Wasmtime inputs join in A12 |
| W7 | wasi-libc `161b3195` for Tree-sitter's generated `wasm-stdlib` | upstream Tree-sitter `crates/xtask/src/build_wasm.rs:55-56` | none | **missing** | **missing** | **missing** | WASI SDK 34 | none | Own row (R-WA7) |
| W8 | libxml2 2.15.2, built inside the SDK for LLDB and shipped in it as `lib/libxml2.16.1.2.dylib` (`WSB/inputs.json:708-711`) | wasi-sdk `5a0bf653` `cmake/wasi-sdk-toolchain.cmake:184-185` (`WASI_SDK_LIBXML2` is on by default); added to section 4 by this record; `WSB/inputs.json:517-524` | `download.gnome.org/sources/libxml2/2.15/libxml2-2.15.2.tar.xz` 3,148,720 B `c8b9bc81…` | **missing** | **missing** | **missing** | none recorded | selection on `main` (#237) | Part of W1's build; notices |
| W9 | GNU config `f992bcc0` (the wasi-sdk `src/config` submodule), which supplies `share/misc/config.sub` and `config.guess` | wasi-sdk `5a0bf653` `cmake/wasi-sdk-toolchain.cmake:303-304`; submodule `src/config` at `f992bcc0`; added to section 4 by this record; `WSB/inputs.json:805-809` | submodule commit only | n/a (copied files) | **missing** | **missing** | none | none on `main` | Bind the copied files to the submodule commit; notices |
| W10 | Three LLVM patches applied to the sysroot runtimes: `llvm-pr-168449.patch`, `llvm-pr-186054.patch`, `llvm-undo-part-of-194317.patch` | wasi-sdk `5a0bf653` `cmake/wasi-sdk-sysroot.cmake:337-341`; blobs `f5b87384…`, `61ffe2ef…`, `a5c74c03…` in `src/`; added to section 4 by this record | Git blob identities only | n/a (part of W1's build) | n/a | **missing** | W4 | none on `main` | Retain the patch bytes with W1's build |
| W11 | `wasi-preview1-component-adapter-provider` 46.0.3, a Wasmtime-project adapter embedded in `wasm-component-ld` | crates.io: `wasm-component-ld` 0.5.30 requires `^46.0.1`; the reconstructed lock selects 46.0.3 (`WSB/inputs.json:355-361`); added to section 4 by this record | registry checksum in the lock, as W5 | **missing** | **missing** | **missing** | none recorded | as W5 | Part of W5's resolution; notices |
| W12 | Rust 1.96.0 aarch64-apple-darwin (rustc, cargo, rust-std; dist 2026-05-28), which builds W5 and resolves its crates | `WSB/inputs.json:819-857`; the Rust of the inferred original image (`:534-538`), with publisher archives standing in for the image install (`:500`); `WSB/cargo-resolution.json:35`; added to section 4 by this record | rustc 67,773,712 B `1bb7b0ba…`, cargo 8,865,716 B `c0428581…`, rust-std 27,477,148 B `439c4f71…` | n/a (publisher) | n/a | **missing** | Rust release key and manifest signature, as R2 | selection on `main` (#237) | Publisher-signature verification of the three archives; notices |
| W13 | W1's carrier build tools: CMake 4.3.4 macos-universal, Ninja 1.13.2 mac and ccache 4.14 darwin, with the runner's `git`, `python3`, `pkg-config` and GNU tar 1.35 | `WSB/inputs.json:858-891` (archives), `:542-550` (host tools); the CMake and Ninja of the inferred original image (`:530-537`); ccache is upstream's darwin release, not the image's Homebrew bottle (`:499`); added to section 4 by this record | CMake 87,477,171 B `bf6647c7…`, Ninja 314,051 B `c9904867…`, ccache 2,203,957 B `353a81ea…`; the host tools are runner-provided | n/a (publisher) | n/a | **missing** | none recorded | selection on `main` (#237) | Publisher verification of the three archives; bind the host tools in W1's attempt receipt |
<!-- prettier-ignore-end -->

## Binaryen

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B1 | Binaryen 132 original ARM64 configure / build-install / strip / package | `docs/HOSTED-PRODUCER-PLAN.md:86-87,95-105`; the 8-root selection exists only on `BYB/selection.json:6-103` | main tag archive 7,089,501 B `ede5e20f…`; 7 Gitlink/nested roots (`BYB/selection.json:18-101`) | **blocked**: no attempt reached the build. Run 44103960579 stopped early (selected CMake module tree missing); 44108730405 refused on sudo policy; 44111203429 and 44117534756 had their `producer` job cancelled with no runner assigned. These are early stops, not measurements (`PLAN:120-124`); the carrier is not on `main` | **missing** | **missing** (partial): 4 notices retained (`AI/wasm-notice-observations.json:55-89`); the 7 Gitlink roots' notices are not retained | Xcode 16.4 / SDK 15.5 on `macos-15`; runner CMake and Ninja; Gitlinks | run 44108730405 log (`eight-root-custody-verified-not-producer-complete`); no artifacts remain | Merge and repair the carrier (`BYB`), then one attempt in an assigned producer slot; retain the Gitlink notices. Publisher attestation is unavailable (R-BY4) |
| B2 | Binaryen 132 arm64-macos release (consumed by the grammar build) | `AI/wasm-toolchain.json:23-27` | 7,640,117 B `98aad827…` | n/a (publisher binary) | **verified-in-repo (identity)**: consumed byte-exactly by the grammar rebuild | as B1 | B1 | `AI/wasm-toolchain.json` | Closes through B1 |
<!-- prettier-ignore-end -->

## Tree-sitter/WASM

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | Tree-sitter 0.27.0 original native stages (source `6070dbfe`) | `PLAN:252`; `TSB/native-inputs.json`; stage list `TSB/original-stage-driver.py:22-35`; workflow `.github/workflows/native-tree027-producer.yml` | source tar `ae938ad4…`; Rust 1.98.0 darwin; Node 24.18.0; Wasmtime C API 48.0.1; emsdk 4.0.15 mac | **blocked**: never run; the carrier and its process-lifecycle repair are on `main` (#228), but `nativeProducerAdmissionGranted:false` (`TSB/native-inputs.json:2363`); native execution and export were authorized on 2026-12-03 (`PLAN` "Current effect dependencies"), but producer admission is not granted | **missing** | **missing** (partial): MIT, Unicode and conditional musl notices retained (`AI/wasm-toolchain.json:55-77`); `conditionalMuslOutputMembershipVerified:false` (`:78`) | Rust 1.98.0 aarch64-apple-darwin publisher archives pinned on `TSB` (rustc `287edbc2…` from static.rust-lang.org), whose producer is R1; Node 24.18.0 darwin (T7); E2; W6; W7; the Xcode 16.4 host compiler and SDK (T9). T1 executes with the pinned archives and does not wait for R1 | carrier on `main` (#228); no attempt | Admission; one attempt in an assigned producer slot (A11) |
| T2 | Tree-sitter 0.27.0 CLI builder and `web-tree-sitter.tar.gz` 0.27.0 | `AI/wasm-toolchain.json:28-41`; `docs/CONTEXT-GRAMMARS.md:52-54` | `70f7573b…`, `161512bf…` | n/a (publisher) | **verified-in-repo (identity and Sigstore attestation)**: `AI/wasm-toolchain.json:84-190`; bundle, root and controls files re-hashed | as T1 | T1 | as cited | Build closure goes through T1; not eligible for publisher attestation without a section 2a measurement |
| T3 | web-tree-sitter **0.27.1** runtime (shipped) | runtime manifest; `M/context-runtime-0.27.1-2026-10-30/observation.json:7-24` | source tar `71bbc0a7…`; release `0a1c8c6a…` | **verified-in-repo (scoped to ubuntu-24.04)**: both original recipes succeeded, [run 41164549501](https://github.com/stsepelin/checktrail/actions/runs/41164549501) and run 41164549450, at `4fa62f60` (`M/web-runtime-original-builds-2026-11-16.json:73-157`); receipt bodies are private (`:8-15`); the workflow now targets ubuntu-26.04 | **verified-in-repo (scoped)**: 27 and 16 catalog outputs match (`:110-111,154-155`); the shipped JS/WASM hashes are in both recipes' expected outputs | **missing** (partial): `completeOriginalNoticeClosureVerified:false` (`:165`) | emsdk 4.0.15 Linux (E1); Rust 1.98.1 (R7); Node 24.22.2 / npm 11.19.1 (T8); coq image and GCC 12 (A04); 253 npm and 291 cargo entries | `M/web-runtime-original-builds-2026-11-16.json`; all 11 producer inputs unchanged on `main` | Child edges and notices in A12. This build does not substitute for T1 (A11) |
| T4 | 16 grammar WASM outputs (15 grammar repositories) | `P:172-278`; `M/context-grammar-build-2026-10-08.json` | per-grammar source pins; tools as above | **verified-in-repo (scoped)**: independent byte-exact consumer rebuild on macOS 27, `qualifiesSelectedMacos26:false` (`AI/wasm-independent-rebuild.json`) | **verified-in-repo**: 16/16 shipped `assets/context-grammars/*.wasm` match | **missing** (partial): 16 grammar notices retained; compiler and optimizer transitive notices open (`AI/wasm-toolchain.json:229-231`) | W1, B2, T2; Swift generated parser and patch | `AI/wasm-independent-rebuild.json` | Join the tool producers in A12 |
| T5 | Locked registry inputs for 0.27.0 (npm 245, cargo 288) | `TSB/native-inputs.json:2,8` | `Cargo.lock` `bf232390…`; `package-lock.json` `79e6bf76…` | n/a | n/a | **missing** | none | selection on `main` (#228) | Notices of the locked packages; join in A12 |
| T6 | web-tree-sitter 0.27.0 grammar build-time runtime | `assets/context-grammars/manifest.json` (`runtime` 0.27.0) | as T2 | n/a | **verified-in-repo (identity)**: as T2 | as T1 | T1 | as T2 | Required output while the manifest records it (R-TS8) |
| T7 | Node 24.18.0 darwin-arm64 and its npm 11.16.0 (T1 carrier input) | `TSB/native-inputs.json:7492-7501` (`primary`), `:7608-7609` (`versions`: `node`, `npm`) | 27,052,608 B `4477b9f7…`; the controller requires npm 11.16.0 (`TSB/native-controller.py:153-156`) | **missing** | **missing** | **missing** | none recorded | selection on `main` (#228) | Publisher verification or producer path for the Node archive |
| T8 | Node 24.22.2 linux-x64 and npm 11.19.1 (T3 build input) | `scripts/producer-qualification/web-runtime-acquisition.v1.json:6-12,73-77` | 32,039,312 B `48cc0e21…` | **missing** | **missing**: the acquisition controller refuses unless `gpg` reports `VALIDSIG` from the pinned Node signer `5BE8A3F6…` over `SHASUMS256.txt` and the archive hash is listed there (`PQ/web-runtime-inputs.mjs:293-327`), and T3's runs passed that step, but no proof is retained or cited | **missing** | none recorded | as cited | Retain the publisher-signature proof as delivery evidence; producer path for the Node archive; join to T3 in A12 |
| T9 | T1's host toolchain on `macos-15`: Xcode 16.4 (build 16F6), macOS SDK 15.5 and Apple clang 17.0.0, and the nine host tools the original stages run (`cmake`, `git`, `python3`, `jq`, `gzip`, `zip`, `make`, `gcc`, `ar`), resolved from `/opt/homebrew/bin` or the system paths. The host `cmake` is not E7's Linux bootstrap | `.github/workflows/native-tree027-producer.yml:16,21`; `.github/treesitter027-producer/admit.py:20-28,265`; `.github/treesitter027-producer/native-controller.py:72-77`; stages `TSB/original-stage-driver.py:24-29`; added to section 4 by this record | five Xcode file pins, including `usr/bin/clang` `4c458256…` and `SDKSettings.json` `58a13373…`; the host tools are hashed at run time only; runner-provided, no archive pin | n/a (runner-provided) | n/a | **missing**: no notice bodies retained; their collection was authorized on 2026-12-03, as for R4 | none | admission pins only; no run | Bind the observed host to the pins in T1's admission receipt and record the host tools' identities from it; collect and retain the Xcode 16.4 notice set (S4) and the host tools' notices |
<!-- prettier-ignore-end -->

## Shared notices/runtime inputs

<!-- prettier-ignore-start -->
| Row | Producer / input | Selection source | Pinned input | Build facet | Output facet | Notice facet | Required child edges | Evidence identity | Remaining action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S1 | libedit 20251016-3.1 (`wasi-sdk/lib/libedit.0.dylib`) | `AI/wasm-notice-observations.json:34-44`; `AI/wasm-host-components.json:244-264` | upstream archive 549,005 B `21362b00…`; dylib `5be31ba8…` | **missing**: `independentLibeditBuildVerified:false` (`AI/wasm-notice-observations.json:43`) | **missing** | **verified-in-repo (input bytes only)**: COPYING (`:127-135`) | libncurses (host) | as cited | Joins the A08 build |
| S2 | Container `docker.io/coqorg/coq@sha256:1f69b922…` | `PQ/binutils-image-identity.v1.json:3`; `.github/workflows/upstream-web-runtime.yml:57` | raw manifest 1,790 B; config `1800d215…` 11,240 B | n/a: `compilerBuildExecuted:false` | **verified-in-repo (identity)**: embedded manifest and config re-hashed | **missing**: image notices; GCC 12 files go to A04 | 7 layers; Debian packages | `PQ/binutils-image-identity.v1.json:3-17` | Notices for consumed packages other than GCC |
| S3 | Declared copied/generated dependencies: 35 SDK headers, Swift generated parser and patch, Tree-sitter generated `wasm-stdlib` | `AI/wasm-sdk-header-sources.json`; `docs/CONTEXT-GRAMMARS.md:75-80` | header hashes | **missing**: generator controls only; `actualProducerConfigurationIndependentlyObserved:false` | **verified-in-repo (scoped)**: 35/35 headers mapped | **missing**: `completeInlineNoticeCoverageVerified:false` (`AI/wasm-notice-observations.json:146-150`) | W7 | `AI/wasm-sdk-header-sources.json` | Close in A12 |
| S4 | Finite SDK notice unions: WASI SDK (7 retained files; the other 4 of the 11 are Binaryen's, B1), Xcode 26.2 (3), Xcode 16.4 (T9, not inventoried), emsdk SDK4 fork | `AI/wasm-notice-observations.json:45-144`; `.github/native-rust198-notices/notice_custody.py:36-40` | — | n/a | n/a | WASI **missing** (partial); Xcode 26.2 **retained-elsewhere** (the three selected bodies, R4; set completeness not assessed); Xcode 16.4 **missing** (authorized on 2026-12-03; bodies not yet retained); emsdk SDK4 fork union **verified-in-repo (documentary)**: 106 associations and 52 original texts retained and rehashed (`M/sdk4-fork-original-notice-preservation-2026-11-17.json`; `docs/UPSTREAM-PRODUCER-BUILDS.md:367-384`); historical consumption and whole-SDK coverage open | — | as cited | WASI and Xcode unions as their producers close; for emsdk, the consumption and whole-SDK coverage work only |
<!-- prettier-ignore-end -->

Host operating-system loader libraries (libSystem, libc++, libncurses, AppKit) are
not rows; see R-SH10.

## Facets closed by this record

Each facet closes only within its stated scope. No producer row closes.

1. **GR1** output facet, and its build facet scoped to the retained independent
   source builds.
2. **GR2, GR3, GR10** build and output facets and the **GR11** build facet
   (normalized member equality only): complete official linux/amd64 archives
   reproduced from the prebuilt-seed scope.
3. **GR6** build facet: the hosted single-job C-root chain, bound by the
   aggregate record `docs/measurements/go-c-root-hosted-2026-10-31/observation.json`.
4. **GR7, GR8** copied-payload reconstruction facets; **GR9** generator
   reproduction facets.
5. **G1** binutils build and configured-outcome facets, failures kept.
6. **G2** glibc-u13 build facet, with its earlier failure and failed test evidence
   kept.
7. **G7** documentary build-dependency notice facet and the **S4** emsdk SDK4
   fork notice-preservation facet.
8. **O1, O2, O4, O5, G6** scoped source-built reconstruction facets (with the
   O4 local output identities) and **O6**
   build-only facet (its tests failed and stay failed). None binds to the selected
   image toolchain (O7).
9. **J7** Temurin 8 build and local-output facets; **J8** Temurin 25 build facet
   only; **J3** diff-utils build and local-output facets scoped to the local
   Temurin 8 profile.
10. **N7** SDK 11 VMR build and local-output facets.
11. **T3** web-tree-sitter 0.27.1 build and output facets scoped to ubuntu-24.04;
    **T4** grammar output facet scoped to macOS 27.
12. Identity and signature facets: GR1 signed sums, T2 Sigstore attestations, J1
    JAR signatures and N1 repository signature (delivery facets, not producer
    closure), W3/W4/S3 header mappings, S2 container identity and R6 recipe
    identity.

Not closed: every notice facet in every family; every producer row; G3/G4/G8/G9,
O3/O7, J1/J2/J4/J5/J6, N1–N6/N8, E1–E8 and E11–E13, R1–R5/R7, W1/W2/W5–W11, B1,
T1/T5/T7/T8/T9. N8's publisher-attestation output facet is recorded, not closed:
A05 owns it.

## Budget assessment for the section 2a single-job rule

| Task                   | Measurement                                                      | Assessment                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| ---------------------- | ---------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A06 Rust 1.98          | None; `nativeBuildFitMeasured:false` (readiness run 44253737310) | **Doubtful.** The carrier is now budget-aligned: a 300 min job, a 1,800 s finalization reserve equal to its post-build step limits, and an original window of at most 15,900 s, less the measured preparation ([RUST198-PRODUCER.md](RUST198-PRODUCER.md#budget-alignment-plan-section-2a)). A cutoff there counts as a measurement. The recipe builds full LLVM, stage 2, tools and enzyme with thin LTO and `codegen-units=1` (`RP:23-61`) on a 3 CPU / 7.5 GB host. |
| A07 Binaryen 132       | None of ours reached the build                                   | **Plausible.** Upstream's `build (macos-14)` release job built, stripped and packaged both architectures in 13 min (WebAssembly/binaryen run 31644589921). External indication only.                                                                                                                                                                                                                                                                                   |
| A08 WASI SDK 34        | None                                                             | **Unknown.** Upstream `Build arm64-macos` took 1 h 34 min (wasi-sdk run 32770691650), but the selected archive is assembled by a separate `finalize` job (R-WA5).                                                                                                                                                                                                                                                                                                      |
| A11 Tree-sitter 0.27.0 | None                                                             | **Plausible.** Carrier limits are 84 min for the job and 61 min for the native step (`TSB` workflow), shorter than the budget, so a cutoff would not count as exhaustion. The nearest retained analogue, the 0.27.1 builds, took 8–10 min.                                                                                                                                                                                                                             |

## Open questions and rulings

Rulings apply the conservative reading: no facet is credited on an assumption.
Where a ruling needs the operator's private evidence or an authorization, the row
stays open and the ruling names what is needed.

| ID     | Question                                                                                                                                                       | Ruling                                                                                                                                                                                                                                                                                                                                                                                                  |
| ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| R-GO1  | Is the random provider's publisher release action and runner a required child edge?                                                                            | Yes. GR1's build facet is credited only within the independent rebuild; the publisher command stays an open edge.                                                                                                                                                                                                                                                                                       |
| R-GO2  | Are BoringCrypto objects and compiled fixtures copied into the Go SDKs producer edges?                                                                         | Yes, open edges of GR2/GR3 until their producers are recorded.                                                                                                                                                                                                                                                                                                                                          |
| R-GO3  | Are the per-slot Go 1.27.1 archives used by go-extensions selected producers?                                                                                  | Yes: the profile selects Go 1.27.1 on `native-linux-arm64-node22` (`P:1600-1605`). That slot's archive is already pinned (`M/go-workspaces-2026-10-08.json:782-787`); what remains is confirming the current consumer uses those bytes. Any other selected slot needs its own pin.                                                                                                                      |
| R-GO4  | Are the tz rebuild host's compiler and packager producer edges?                                                                                                | They are reproduction inputs. The original producer of the copied ZIPs stays an open edge; GR7 is credited as a reconstruction only.                                                                                                                                                                                                                                                                    |
| R-GC5  | Is libtool required, and which identity is selected?                                                                                                           | For the recorded GMP reconstruction consumer, the source-built `libtoolize` was selected for autoreconf (`AI/provider-fiat-wrapper-source-rebuilds.json:10657`). That binds G5 to the reconstruction only. For the original image toolchain (O7), the selection is not established and G5 does not stand for it.                                                                                        |
| R-GC6  | Which GMP is selected: the image's Debian `libgmp10` or the source build?                                                                                      | Per consumer. The reconstructed zarith resolved source-built GMP (link probe, `AI/provider-fiat-wrapper-source-rebuilds.json:12131-12147`), and the C-root generator replay names source-built GMP (`AI/provider-c-root-sdk-and-generator-replays.json:11659`); G6 is their input. The original image zarith used by O2/O3 (O7) is not bound to G6, so for those consumers the selected GMP stays open. |
| R-GC7  | Does each of the 583 build-dependency archives need its own row?                                                                                               | No per-archive rows: section 4 excludes universal OS ancestry. Any archive whose bytes are copied into a selected output does need a row; A12 identifies them.                                                                                                                                                                                                                                          |
| R-GC8  | Is glibc u14 selected?                                                                                                                                         | Treated as selected because A04 lists a u14 consumer. G8 stays open with its build missing; a green run without a record is not a facet.                                                                                                                                                                                                                                                                |
| R-OC9  | Do the source builds O1/O4–O6 stand for the image toolchain O2 and O3 actually used?                                                                           | No. They close only as reconstructions. O7 stays open until the image binaries are bound. The C-root replay's Fiat producer `4eebc317…` (`AI/provider-c-root-sdk-and-generator-replays.json:10446`) has no build record and is part of O3.                                                                                                                                                              |
| R-OC10 | Do the Fiat and Coq configurations match the original recipe?                                                                                                  | Not established: the original Go SDK Dockerfile bytes are not retained. O3's build facet stays missing until they are.                                                                                                                                                                                                                                                                                  |
| R-OC11 | Which Fiat standalone targets are selected?                                                                                                                    | Only those the retained original recipe invokes. Until the recipe is retained, the selection is open.                                                                                                                                                                                                                                                                                                   |
| R-OC12 | The OCaml/Coq reconstructions do not record their execution host.                                                                                              | Credit stays scoped to the recorded records; the host identity is an open field.                                                                                                                                                                                                                                                                                                                        |
| R-JV1  | Is Temurin 8u504-b01 the selected JDK 8?                                                                                                                       | It is the compiler of the J2/J3 reconstructions. The JDK that produced the published artifacts is not established and stays open.                                                                                                                                                                                                                                                                       |
| R-JV2  | Does a source-built JDK join the consumer's input edge?                                                                                                        | No. J7 and J8 do not substitute for the consumed publisher binaries; those need publisher-signature verification or byte equality.                                                                                                                                                                                                                                                                      |
| R-JV3  | Is the Temurin 8 environment admissible for diff-utils' original command?                                                                                      | As a scoped facet only. The original Zulu 8/11/17 matrix stays open.                                                                                                                                                                                                                                                                                                                                    |
| R-JV4  | Are Maven's bundled JLine 3.30.17 components in the JVM row?                                                                                                   | No; Maven is outside section 4. Any requirement belongs to A12/A15 through its own selection.                                                                                                                                                                                                                                                                                                           |
| R-JV5  | Are Scala 3, Kotlin, Maven, Gradle, SpotBugs and detekt in scope?                                                                                              | Not in A02: section 4 does not name them. Adding them needs an explicit plan revision.                                                                                                                                                                                                                                                                                                                  |
| R-NT6  | Are there observed Fantomas compilation or Pack facets?                                                                                                        | None in the repository. Private evidence counts only after it is retained here.                                                                                                                                                                                                                                                                                                                         |
| R-NT7  | Does the SDK 11 VMR build count as the producer of the SDK Fantomas declares?                                                                                  | As a scoped build of the commit behind the declared tag only. The seed is a separate open edge, and Fantomas's actual build SDK is unobserved.                                                                                                                                                                                                                                                          |
| R-JV8  | Which JDK 25 variant is selected?                                                                                                                              | Unpinned; the selected archive must be pinned.                                                                                                                                                                                                                                                                                                                                                          |
| R-NT9  | Is FSharp.Core a separate producer row?                                                                                                                        | Yes (N4).                                                                                                                                                                                                                                                                                                                                                                                               |
| R-NT10 | Which task owns the reference pack?                                                                                                                            | A05, as a member of the SDK 10 archive.                                                                                                                                                                                                                                                                                                                                                                 |
| R-JV11 | Who authorizes disposal of the Temurin 25 work volume?                                                                                                         | The operator, who authorized it on 2026-12-03 (`PLAN` "Current effect dependencies"). The volume was disposed of and its absence verified the same day (`M/temurin25-work-volume-disposal-2026-12-03.json`).                                                                                                                                                                                            |
| R-EM1  | "emsdk 3 … producers" and "Rust 1.90 producer" have no selection source.                                                                                       | Removed by the explicit `PLAN` section 4 revision of 2026-12-03 after a cited search found no selection source; E9/E10 read "removed: no selection source". A selection source found later restores them by another plan update.                                                                                                                                                                        |
| R-RS2  | Who owns Rust 1.98.1?                                                                                                                                          | R7, open. R1 (1.98.0 darwin) does not cover it.                                                                                                                                                                                                                                                                                                                                                         |
| R-EM3  | What is the closure path for emsdk 4 and its components?                                                                                                       | Open under A12. emscripten-releases artifacts carry no publisher signature, so publisher attestation is unavailable.                                                                                                                                                                                                                                                                                    |
| R-BY4  | Can Binaryen 132 be publisher-attested?                                                                                                                        | No: releases ship only an unsigned `.sha256`. A07 must be a source build.                                                                                                                                                                                                                                                                                                                               |
| R-WA5  | The WASI SDK archive is assembled across jobs. How does the single-job rule apply?                                                                             | #237 rules one hosted job running upstream `ci/build.sh` then `ci/merge-artifacts.sh` faithful for `arm64-macos`, which builds its own sysroot and compiler-rt. W1 stays open until an attempt runs.                                                                                                                                                                                                    |
| R-WA6  | Which Wasmtime is selected for A08?                                                                                                                            | 48.0.1, per #237: T1 links the 48.0.1 C API and compiles 48.0.1 crates; the 48.0.5 crates are 0.27.1 lock entries the web runtime build does not compile. W6 stays open. Wasmtime 46.0.1 runs upstream's tests only (`tests/CMakeLists.txt:24`, `install-deps/action.yml:7-10`); no row.                                                                                                                |
| R-WA7  | Is the `wasm-stdlib` wasi-libc a separate row?                                                                                                                 | Yes (W7).                                                                                                                                                                                                                                                                                                                                                                                               |
| R-TS8  | Is web-tree-sitter 0.27.0 still a required output?                                                                                                             | Yes, while the manifest records it (T6).                                                                                                                                                                                                                                                                                                                                                                |
| R-TS9  | The 0.27.1 build ran on ubuntu-24.04; the workflow now says 26.04.                                                                                             | T3 is credited scoped to ubuntu-24.04.                                                                                                                                                                                                                                                                                                                                                                  |
| R-SH10 | Are host OS loader libraries required rows?                                                                                                                    | No: section 4 excludes universal OS ancestry. Libraries shipped inside a selected output, such as libedit (S1), are rows.                                                                                                                                                                                                                                                                               |
| R-RS11 | Are stage0 1.97.1 and sccache required child edges?                                                                                                            | Yes. Stage0 needs publisher-signature verification and sccache a hash pin.                                                                                                                                                                                                                                                                                                                              |
| R-TS12 | The Tree-sitter lifecycle integration and the Binaryen carrier exist only on unmerged branches; `TSB` commit `f8d6306a` marks A02 reconciled without evidence. | #228 merged the lifecycle integration without that plan edit, so `TSB` now names `main`; A11's admission and attempt stay open. The Binaryen carrier, first only on branch `diagnostic/binaryen132-original-arm64-1117`, reached `main` in #240. This record, not `f8d6306a`, is the A02 evidence.                                                                                                      |
| R-TS19 | Are the other platform ZIPs named in T2's signed release statement selected inputs?                                                                            | No. The statement attests every subject of the release; T2 consumes only the macOS arm64 builder and `web-tree-sitter.tar.gz` (`AI/wasm-toolchain.json:28-41`).                                                                                                                                                                                                                                         |
| R-EM13 | Who owns the join from the Node 22.16.0 source build to the emsdk-shipped binary?                                                                              | A12, through E6. The run needs an in-repository record first.                                                                                                                                                                                                                                                                                                                                           |
| R-SH14 | Do reference URLs in the records, such as licence links, documentation pages and issue links, name selected inputs?                                            | No. A URL that a record quotes as a reference, or that appears inside retained notice or header text, names no acquired producer or input. The identity map excludes each such URL by an exact pattern and count.                                                                                                                                                                                       |
| R-SH15 | Are the profile tool versions, Node runtimes, `setup-*` versions, `apk` pins and tool base images outside the section 4 families rows here?                    | No, as R-JV4 and R-JV5 rule: section 4 does not name them, including the controllers' Node runtime. Whether another Gate A item needs their producers needs its own selection or a plan revision. Section 4 tools map to rows: Go (GR4), Rust (R7), Java 25 (J8), Scala 2 (J1), .NET (N8, N6), Fantomas (N1), the random provider (GR1), Tree-sitter (T1, T2).                                          |
| R-SH16 | Are GitHub Actions, runner labels and profile operating-system families producer inputs?                                                                       | No. Section 4 adds no universal operating-system ancestry, and the actions run CI, not producers. The exception is a runner whose toolchain a producer pins: `macos-15` maps to T9.                                                                                                                                                                                                                     |
| R-SH17 | Are reconstruction host images (the Debian images of GR9, the `golang` image of J2's class build, the SDK image of GR1's rebuild) producer inputs?             | They are reproduction inputs of the row whose facet they support, as R-GO4 rules for the tz rebuild. They scope that facet; they produce no selected output.                                                                                                                                                                                                                                            |
| R-SH18 | Are commits that name this repository's own revisions, such as a record's `baseCommit` or the profile's `sourceCommit`, selected inputs?                       | No. They say where a record or profile was bound, not what it selects.                                                                                                                                                                                                                                                                                                                                  |
| R-EM18 | With emsdk 3 removed, do emsdk 4.0.15's libc++ and libc++abi need their own row?                                                                               | No, on the selection evidence: no selection source names them. The only `libc++` in the enumerated sources is the macOS loader library of grammar host tools (`AI/wasm-host-components.json`, R-SH10). T1 and T3 compile Tree-sitter's C library. The sources ship in the selected Emscripten source and SDK (E1, E2, E5); a selected output found to link them gets its own row.                       |
