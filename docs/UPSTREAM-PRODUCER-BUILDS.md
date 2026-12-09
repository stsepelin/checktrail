# Original upstream producer builds

Gate A retains complete upstream compiler, SDK, bootstrap and original-notice
closure. An authenticated release, a successful source build, matching delivered
bytes, passing upstream tests and complete notices are separate evidence.

The initial development controller selects one finite producer: the original
Debian binutils 2.40-2 binary-package build. It preserves the source descriptor,
source archives, pinned image, complete selected dependency transaction, source
keyring and original command. It does not acquire inputs or execute from
discovery, planning, the published CLI or MCP. It is an explicit trusted-operator
repository maintenance command. Upstream package code executes with the supplied
container privileges and mounts; this is not a security sandbox for that code.

The [hosted producer plan](HOSTED-PRODUCER-PLAN.md) binds remaining work to
standard public GitHub-hosted runners. It records the GCC continuation work and
corrects the additional historical Apple SDK replay assumption without claiming
that either producer is already qualified.

## Input preparation

[scripts/producer-qualification/binutils.v1.json](../scripts/producer-qualification/binutils.v1.json)
lists every required relative filename, byte count and SHA-256. Arrange those
exact public inputs beneath a separate bundle directory. Source download URLs
are recorded for the original source descriptor and archives. Dependency files
and signed APT metadata retain their exact selected filenames and hashes. The
recipe also records explicit public download locations for the dependency archives,
canonical Packages payloads checked against the pinned InRelease files, and the
original developer source-signing keyring package and member. The developer
keyring is distinct from the image-provided APT archive keyring. Empty generated
lock files are classified separately from downloaded archives.

Run `node scripts/verify-binutils-retention-observer.mjs --check-inputs` to
check the committed controller file sizes and hashes before native preparation.
The upstream Binutils, GCC and GLIBC workflows run this check before their first
Docker call. It requires no Docker access or native host permissions and does
not establish the separate Linux permission proof. A changed controller requires
reviewing and updating its pins; CI never regenerates them automatically. The
native `--output` mode still validates the same controller inputs before running
its permission controls.

The retained [APT preparation record](../scripts/producer-qualification/binutils-apt-index-preparation.v1.json)
binds fresh content-addressed Packages downloads to the signed canonical payloads
and exactly reconstructs the retained compressed indexes through the original
image-provided APT store method. It retains the exact control bytes and original
archive-keyring identities. Original release signatures verify with that archive
keyring; changed signed text fails and the unchanged original verifies again. An
earlier helper-based compression attempt did not reproduce every pinned compressed
file and remains a failed attempt. No compiler build ran and no pin was replaced.

The retained [input reacquisition record](../scripts/producer-qualification/binutils-input-reacquisition.v1.json)
records a fresh download of every required public object through the official
Debian Snapshot file API, followed by exact index regeneration, bounded regular
keyring-member extraction and an independent full bundle check. Each recipe
download records its immutable Snapshot location. SHA-1 selects the server object;
the frozen SHA-256, byte count and original signatures remain the integrity checks.
The two empty locks are generated locally. Downloaded-object and final-bundle
partitions are recorded separately because compressed index inputs and the
developer-keyring package become different final files.

Availability was observed at that record's timestamp; future execution still
requires all exact pinned bytes. The controller does not replace an expired or missing
snapshot with current packages,
disable authentication/freshness, or install on the host. Changed pins require a
reviewable recipe revision. Extra bundle files are not staged or executed.

Print the exact input operations before arranging the bundle:

```sh
node scripts/producer-qualification/binutils-acquisition-plan.mjs --plan-only
```

The planner hashes its acquisition sources, including the downloader and data-transform
helper, before and after planning and records their relative names and identities.
It leaves native build-controller validation explicitly unperformed; the original
build profile keeps its separate pinned-controller admission. The frozen Snapshot
downloads, original APT transformations, fixed keyring member, empty locks, transform
image and retained preparation record remain bound to the complete input partition.
It reports declaration coverage and local integrity; remote availability, produced
files and compiler builds require later execution evidence.

The separate explicit input utility performs that plan:

```sh
node scripts/acquire-binutils-inputs.mjs --output /absolute/new-input-attempt \
  --operator-trust-execution
```

It requires a POSIX host and the exact selected image already acquired locally.
[Raw registry metadata](../scripts/producer-qualification/binutils-image-identity.v1.json)
binds the selected manifest to its config and filesystem layers. Admission accepts
the manifest-ID and config-ID forms observed from Docker only with that same
pinned filesystem and exact repository reference. The older preparation record's
local image ID remains a historical observation, not a portable ID assertion.
Four workers download fixed Snapshot objects with exact SHA-256 and byte counts;
a failed or interrupted download cannot publish its final file. A file whose
connection is reset, cut mid-body or times out at the socket, or that receives
HTTP 429 or 5xx, is requested again from the same pinned Snapshot URL: at most
four attempts, waiting 2, 6 and 18 seconds, or longer when `Retry-After` asks
for up to 60 seconds. After two interrupted HTTP 200 transfers leave partial
files, a remaining attempt can start again at byte zero in 256 KiB ranges.
Each partial response must identify the exact interval and total size. A server
that answers the first range with HTTP 200 can supply the complete object within
the same attempt deadline. Every attempt is verified against the same byte count and
SHA-256. A redirect is answered but not followed. A wrong hash, size, length
header, encoding or other status is final and never retried, and so are a `Retry-After` beyond 60 seconds and a failure
that arrives after its attempt's three-minute deadline. One file's
retries do not interrupt its siblings; the batch stops only when a file fails
for good, and the siblings it interrupts are recorded as cancelled, not failed.
The receipt lists every attempt of every file with its outcome, its wait, and
for a failed attempt its error, cause chain and the HTTP status of any response
received. It also records the retry policy and the number of files that were
requested more than once. A retried attempt's partial bytes stay beside the download as
`<file>.attempt-<n>.part`. No other origin is consulted. The original
image's APT store method regenerates the indexes without network access or package
installation. Original archive and developer signatures, canonical payloads and
rejected signature mutations are checked independently. Every original bundle file
is rehashed before the complete bundle is published. Failed attempts retain their
receipts and bounded private partial files.

The data transform has one CPU, 512 MiB, 64 PIDs and a two-minute deadline. Input
acquisition has a thirty-minute cancellation signal and per-attempt deadlines. Final
hashing and owned cleanup also run before publication. A monitored retained-byte
ceiling is distinct from a filesystem quota; no quota is claimed. These operations
compile no source and do not close producer or notice ancestry.

Use a managed foreground lease for every agent invocation. Preparation can run on
other hosts and only inspects data:

```sh
dev-env run --ttl 7200 TASK -- node scripts/qualify-binutils-producer.mjs \
  --inputs /absolute/public-input-bundle --output /absolute/new-result-directory \
  --prepare-only
```

Preparation validates all pinned inputs and the new destination, prints its plan
and creates no output directory. A missing, changed, linked or nonphysical input
fails before execution or publication. Input and output roots cannot overlap;
existing output directories are refused. The destination parent must already
exist. No executable, image, build-command or remote-Docker override is accepted.

## Explicit build

Actual execution additionally requires observed Linux/x64 Node, an x86_64 kernel,
a local Linux/AMD64 Docker daemon at `/var/run/docker.sock`, the already available
pinned image, a case-sensitive output parent and sufficient declared retention
capacity. These observations are not hardware attestation or independent emulator
qualification. The source tree is extracted in the container's Linux filesystem;
the original `Elf.h`/`elf.h` case distinction is verified before the build.

Omit `--prepare-only` to run the fixed command. The controller stages verified
copies, mounts source/keyring/controller inputs read-only, retains the original
APT/source authentication checks and runs:

```sh
dpkg-buildpackage -b -us -uc --jobs=4
```

Default targets and tests remain enabled. Only local output signing is disabled,
as in the selected original recipe. Docker runs in the foreground with no network,
fixed CPU/memory/PID bounds and an internal deadline as well as the host observer.
There is no detached child session. Cancellation, timeout, output exhaustion and
retention failures stop the owned container, with exact owner-label checks before
cleanup. The direct `dpkg-buildpackage` exit, wrapper/Docker exit and observer stop reason
are retained separately. The final receipt is replaced atomically after signal handling and
cleanup; an interrupted or stale `running` receipt cannot qualify a build.
A hard crash may prevent a terminal receipt, so retained ownership/receipt data
must be inspected rather than inferred to indicate success.

The retained-byte monitor covers staged inputs and produced files using a separate
foreground observer in the pinned immutable image. Its three mounts are read-only;
network access is disabled and its only added capability is `DAC_READ_SEARCH`, so
APT's private directories can be counted without changing their ownership or mode.
The observer has separate 0.25 CPU, 128 MiB and 16 PID bounds; each complete scan
has a 30-second deadline and finite entry/depth limits. Missing, unreadable, linked,
nonregular, stale or incomplete observations stop the original producer. Complete
request/response logs and exact owner-checked cleanup are required for a successful
build observation. A native Linux synthetic preflight first demonstrates actual
host permission denial and accurate counting of a private UID42 directory.
The selected recipe does **not** enforce a native container-filesystem disk quota;
that limitation stays explicit. Cleanup failures stay failures. Do not run these long
compiler builds alongside the timing-sensitive local native test suite.

## Reading the receipt

The private result directory retains `receipt.json`, bounded original process
output, exact output-package identities, the original case-preserving build tree
and per-file DejaGNU `.sum` and Automake `.trs` identities/counts. Associated
logs are retained and byte-bound separately; an Automake result requires its log.
Result files are limited to 1 MiB each and logs to 8 MiB each, beneath the aggregate
retention bound. Directory links below a physical build configuration are recorded as
bounded original link bytes and never traversed. Their targets remain unexamined;
even passing physical reports produce unavailable test evidence while such links
exist. Original failed physical reports remain failed. Linked report files,
report-named directories and top-level build configurations are still refused.
The complete upstream report inventory remains open; this metadata does not
establish which linked targets contain reports. The reader independently rederives all status/metadata fields
from physical bytes, including Automake skip, unexpected-pass and error outcomes.
A passed report cannot cover for another report with no executed non-skipped test.
Repeated configurations are not pooled into independent tests. Missing/empty
reports, contradictory metadata and unexpected outcomes cannot count as passing
evidence. Complete PGO/Automake phase selection remains separately unassessed. The report collector records observed generated
`builddir-*` configurations; it does not assert an independently complete
configuration inventory.

The separate [2026-11-16 selected Binutils reconciliation](measurements/binutils-original-producer-2026-11-16.json)
closes the original package-build and retained configured-outcome requirement for
the recorded native attempt. Its 115 summaries partition into 109 final DejaGNU
reports and six superseded PGO training summaries; the seven outcome partitions
close independently. Three Automake reports are accounted separately. The 30
recorded directory links normalize inside their original build configurations;
their targets were not traversed and unseen report absence is not claimed.
Original failures remain failed, and four empty gprofng reports remain unproven
with an unknown reason. This does not change the historical controller receipt,
qualify every upstream test, or close bootstrap and original notice requirements.

The [2026-11-16 original diff-utils package build](measurements/diff-utils-original-producer-2026-11-16.json)
completes the unchanged upstream `mvn -B package --file pom.xml` lifecycle in its
documented local Temurin8/Maven profile. Its observed test outcomes retain three
authored skips without passing credit. All selected class files match the release;
the complete JAR differs in its manifest and Maven properties. The original source
remains unchanged after its authored Spotless phase. Compiler/SDK bootstrap builds,
dependency producer builds and complete original-notice attribution remain open.

The [2026-11-16 original .NET SDK source build](measurements/dotnet-sdk11-original-producer-2026-11-16.json)
completes the pinned VMR source-build command on native Linux ARM64. The original
ARM bootstrap and default preparation precede the offline build; the produced
SDK identifies version `11.0.100-dev` and the selected source commit. New SDK and
package outputs are distinguished from retained bootstrap inputs. The stopped
snapshot passes round-trip verification and owned runtime cleanup is verified.
The original workflow changes or removes some tracked inputs; full post-build
source-byte immutability is not established. Historical publisher binary equality,
unrun upstream tests and full compiler/bootstrap/original-notice closure remain open.

The [2026-11-17 original Temurin 8 source build](measurements/temurin8-original-producer-2026-11-17.json)
completes the pinned upstream recipe on native Linux ARM64 and produces a new JDK
archive. The original source and recipe, Boot JDK 7, generator JDK 8, GCC 7.5 and
recorded build arguments are preserved. The original command repeats its public
ALSA acquisition with normal TLS validation using an explicitly recorded CA bundle;
this is not an offline build. The independently observed output identifies
`1.8.0_504-b01`, and the tracked regular source baseline retains its bytes and
full modes. The stopped work capture passes round-trip verification and owned
runtime cleanup is verified. Publisher byte equality, unrun upstream tests,
compiler/bootstrap producer builds and complete original-notice closure remain open.

The [2026-11-16 original notice coverage](measurements/c-original-notice-coverage-2026-11-16.json)
reconciles the exact selected C binary dependency archive identities with retained
original notices. It also records the complete original texts of the eight selected
GCC and GLIBC source notice documents, including `copyright.in` and the previously
missing GLIBC copyright and Unicode notices. This is documentary availability;
exhaustive inline-source notice selection and compiler/bootstrap closure remain
separate requirements. The original Pango reference spelling is preserved alongside
the exact complete GPL-2 text, without inventing a filesystem alias.

New C-profile controller receipts use schema 3 and explicitly record each
resource-observation intervention. Before scanning, the controller verifies the
exact owned producer container and pauses a running writer; it always attempts
to resume that writer afterward. Initial and final scans require positive
pre-admission absence and post-terminal stopped-writer evidence. Every complete
counter row is bound to its raw observer sequence and recorded pause/resume or
absence actions, and checked against the same frozen work allowance. A scan, ownership, cancellation, or cleanup failure cannot count
as a complete observation. The original command, numeric resource bounds and
running deadline stay unchanged; recorded pauses can affect wall-clock behavior,
so these observations do not establish uninterrupted upstream runtime. Historical
schema 1 and 2 receipts keep their original meanings. Qualification binds those
epochs to exact known public historical controller hashes through verified startup
source pins; unknown controller sources require schema 3. Evidence archives cannot
supply or extend the trusted historical index. Go, Node and the legacy
Binutils observer contracts are unchanged.

GLIBC failed-test diagnostics have a separate version-1 companion manifest,
`failed-test-diagnostics.json`, beside each original-trap or post-stop report
manifest. The existing report schema and historical replay contracts are unchanged.
Exact `FAIL`, `ERROR` and `UNRESOLVED` identifiers in retained `.sum` files select
only the corresponding `.out` and `.test-result` bytes under the same
`build-tree/<configuration>` directory. Repeated overall/subdirectory references
share one output pair; different configurations remain separate. Passing outcomes,
expected failures and similarly prefixed names do not select diagnostic files.
The collector never executes diagnostic content.

Diagnostic retention is limited to 512 selected tests, 4,096 failure records,
16 MiB of decoded summary input, 1 MiB per output and 16 MiB of original output
bytes per family. Every source ancestor is opened without following links;
linked, nonregular, changing and oversized files are refused. The companion binds
original-byte hashes, selection origins, missing/refused outputs and copy custody
to the exact report manifest. Export and replay preserve its independent namespace
and verify the original selection and bytes. Missing diagnostics and historical
attempts without a companion remain unavailable or incomplete. These states do
not change the original build exit status, test outcomes or qualification result.

Preparation exits zero on successful data validation. Actual execution currently
returns a nonzero, explicitly incomplete qualification status even when the
original package command succeeds: the independent expected configuration/test
inventory is not yet closed. That limitation cannot be converted to passing
qualification by an observed report list alone. Original Debian rules can complete
the package build while retaining upstream test failures or skips. The receipt
preserves those test outcomes separately from package-command completion; it does
not turn them into passing tests or impose a different upstream test policy.

A completed original package command is distinct from publisher binary equality,
which is not assessed by this controller. Compiler/bootstrap/base-image ancestry
and complete original embedded/dependency notices remain open. All full-closure,
Gate A, inference and field-evaluation flags remain false. Synthetic controller
regressions demonstrate refusal, cancellation and accounting behavior only; they
are not native producer qualification.

The retained original Debian rules supply a static expected build-configuration
set and minimum explicit package-check report paths in
`binutils-expectations.v1.json`. Missing configurations or mandatory reports fail
even if the wrapper exits zero. Those minimums do not replace the still-open
complete PGO/Automake test inventory. The original rules retain their complete
upstream copyright and permission text.

The [dedicated upstream workflow](../.github/workflows/upstream-binutils.yml)
selects this one original producer on a Linux x86-64 hosted runner. It runs only
through an explicit dispatch or a push to `pr/upstream-producer/binutils-*`; ordinary pull
requests retain their existing validation jobs. Image acquisition, exact public
input preparation, the original package defaults and physical receipt reconciliation
remain separate stages. The frozen original command, native resource limits,
authentication and default upstream checks are preserved.

Standard [hosted-runner storage](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
is smaller than this producer's frozen work-retention ceiling. This dedicated job
reclaims a fixed list of unrelated preinstalled SDK directories only when measured
capacity is insufficient, and only after checking
that it runs on a disposable GitHub-hosted Linux x64 VM. It refuses linked roots
and does not prune shared Docker storage. The original producer still checks
actual available capacity before starting; its resource and retention limits are
unchanged.

The development producer controller deliberately exits with incomplete
qualification status even after the original package command succeeds. The
separate observation verifier requires that exact exit, the original command's
successful terminal result, native host identities, retained binaries, complete
minimum source obligations and independently reread physical reports and logs.
A successful build-observation job means that the package build and its evidence
collection completed. Original failed, skipped or unavailable upstream outcomes
remain visible and do not become passing tests. Full compiler/SDK/bootstrap,
complete test-configuration and original-notice qualification remain incomplete.

The workflow retains a bounded archive of original metadata, test reports and
associated logs for one day, including failed attempts. Input-admission and
producer-controller diagnostics are retained even when a preflight refusal
occurs before either result directory exists. Its manifest records each
raw file's length and SHA-256. The collector rereads the actual ZIP members before
publication. Native worktree archives and binary packages are hashed by the build
controller and retained during the job; they are not uploaded in this bounded
observation archive. A receipt does not promise indefinite artifact availability.

The workflow is prepared for native acceptance; its existence is not a successful
producer-build observation. Gate A remains open until the required original builds
and all other outstanding acceptance and closure obligations have evidence.

The separate [original web runtime controller](WEB-RUNTIME-PRODUCER.md) prepares
the pinned GitHub and npm publisher recipes through its own operator-only native
workflow. Its native acceptance, SDK/bootstrap ancestry and complete notice
closure remain pending; no existing producer completion flag is changed.

The separate [original Node source profile](NODE-ORIGINAL-PRODUCER.md) prepares
the pinned official Node source archive and unchanged configure/build/test-only
sequence through its own opt-in hosted workflow. This is a prospective producer
profile; generated controls do not establish native build or ancestry closure.

## Selected Temurin 25 source observation

The [2026-11-17 original Temurin 25 source build](measurements/temurin25-original-producer-2026-11-17.json)
completes the pinned Alpine Linux ARM64 recipe with its original 19 arguments,
GCC 10.3.1, generator JDK `1.8.0_342-beta` and read-only Boot JDK 24. The new
`25.0.4+7` archive has verified source and release identities; all 69,947 tracked
regular source files and all 450 bootstrap paths retain their bytes, full modes and
applicable link targets. The generated SBOM matches all 15 physical JAR identities.
The original command repeats public ALSA acquisition with normal TLS verification
under an explicit read-only transport bundle that preserves the original 141
certificates and adds one verified public root.

The initial stopped-work capture refused five zero-byte GPG sockets. A separate
capture-only recovery verifies all regular bytes, modes and symlink targets and
retains the five exact socket identities as typed metadata, without opening or
recreating sockets or rerunning the source build. The original work volume remains
retained pending authorized disposal, so cleanup and the overall facet remain
incomplete. The local archive differs from the retained publisher archive; unrun
upstream tests, compiler/bootstrap producer builds and full original-notice closure
remain open.

## Finite SDK4 fork original notices

The [finite SDK4 fork notice-preservation measurement](measurements/sdk4-fork-original-notice-preservation-2026-11-17.json)
accounts for all 106 original-notice associations across 89 component names and
52 unique original texts (69,517 bytes). The association partition is 103 complete
separate notice files, two complete archive README grant sections and one complete
pinned publisher README grant section. The independent audit rehashes every text,
reconciles every candidate/archive/notice binding across the frozen records, and
finds no missing, truncated or modified expected text. It also verifies 22 retained
prior copies and the exact declared notice members of 30 retained recovery archives.

This closes original-text preservation for the frozen finite candidate union.
All version alternatives remain retained. Historical bundle-version consumption,
source-transform attribution and exclusion of unobserved components remain
unproven; the earlier source-result JSON custody remains unrecovered. The selected
recipe consumes a prebuilt fork archive. This documentary result makes no legal
compliance or permissions conclusion and leaves whole SDK notice coverage,
producer/compiler/bootstrap closure and Gate A completion separate.

## Selected u13 GLIBC source variant

The closed producer key `glibc-u13` selects Debian GLIBC
`2.36-9+deb12u13`. Its source package and APT archive directory remain
`glibc`; the existing `glibc` key continues to select u14. The u13
catalog preserves 159 existing bootstrap and metadata input rows and replaces
the descriptor and Debian source archive with their exact u13 pins. The original
upstream source archive is shared by byte identity. Reused u14 bootstrap package
identities remain explicit; this is not an exact historical private-input replay.

Default u13 data preparation uses the previously observed fixed Debian source
URLs with the same pinned download/verification flow as the other profiles.
Those old observations do not establish current URL availability or independent
signer trust. An optional `--source-inputs DIRECTORY` reuses the three exact
catalogued source basenames from an operator-selected offline cache. All three
hashes are checked before output or network admission and again afterward; no
arbitrary descriptor can be selected. An admitted local source is copied with
exclusive publication and has no silent network fallback. Existing GCC and u14
preparation arguments are unchanged.

The selected native verifier records a successful fresh source-signature result
from the original `dpkg-source --require-valid-signature
--require-strong-checksums` check, together with the offline build-dependency check.
This result does not independently establish whole-publisher signer trust.
Original unexpected-pass and unavailable test outcomes remain separate from
package-command completion.

The dedicated [u13 workflow](../.github/workflows/upstream-glibc-u13.yml) fixes
every producer, startup, acquisition, export and replay selector to `glibc-u13`.
Its push namespace is `pr/upstream-producer/glibc-u13-*`; the u14 workflow
excludes that namespace. The u13 concurrency group does not cancel an existing
original observation. Its job and step budgets preserve the u14 carrier's
original four-hour command and bounded export/replay envelope. This prepared
workflow definition alone is not evidence of a successful native u13 observation.

The [2026-11-17 original u13 GLIBC observation](measurements/glibc-u13-original-producer-2026-11-17.json)
completed the unchanged `dpkg-buildpackage -b -us -uc --jobs=4` command and
wrapper with exit 0. The selected observation recorded 26 physical outputs,
including 24 nonempty binary packages. Its independent data-only replay
reconciles the retained carrier, input pins, source frame, image and native
custody metadata; package payloads were not independently replayed. The original
observation step took 55m21s, which is not asserted to be command-only duration.

Build completion remains separate from upstream test acceptance. The 114 retained
reports include 13 empty reports. Their 12,948 outcome lines include 20 `XPASS`
lines, so the verifier retains failed test evidence. These counts are outcome
lines, not unique tests; unsupported, expected-failure, unexpected-pass and empty
outcomes are not credited as passing. The earlier run's native
`nptl/tst-cancel4` failure remains preserved without an inferred cause or an
erasure by the later success. Full compiler/SDK/bootstrap builds, original notices,
historical consumption and final Gate A acceptance remain open.
