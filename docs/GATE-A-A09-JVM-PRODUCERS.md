# Gate A A09: Scala, JDK, JLine, ASM and component producers

Status **open.** This is the A09 work package of the
[Gate A closure plan](GATE-A-CLOSURE-PLAN.md#3-ordered-work-ledger) for the JVM rows
J1–J8 of the [A02 reconciliation](GATE-A-A02-RECONCILIATION.md#jvm). All four
carriers ran. The retained outcomes cover the Scala, scala-asm and JLine JARs
and 11 native JLine targets. ZIP packaging, the native retry and the remaining
notices and component inputs keep A09 open.

## Rows and their paths

| Row | Producer                   | Path to closure                                                        | State after this change                                                                                                                                                                                                                            |
| --- | -------------------------- | ---------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| J1  | Scala 2.13.18              | Original release recipe in the `scala` carrier profile                 | The [original job](https://github.com/stsepelin/checktrail/actions/runs/47780107242) produced three byte-equal core JARs and the byte-equal Maven `scala-dist` and `scalap` JARs. The separate ZIP packaging run stays open.                       |
| J2  | scala-asm 9.9.0-scala-1    | Original `sbt` packaging in the `scala-asm` profile                    | The [original job](https://github.com/stsepelin/checktrail/actions/runs/47778052079) produced the publisher-identical JAR. The remaining producer inputs and notices stay open.                                                                    |
| J3  | java-diff-utils 4.16       | Unchanged: scoped Temurin 8 facet, Zulu matrix open (R-JV3)            | Not touched by A09.                                                                                                                                                                                                                                |
| J4  | JLine 3.29.0 `jdk8` bundle | Original release build plus upstream CI tests in the `jline` profile   | The [original job](https://github.com/stsepelin/checktrail/actions/runs/47778499759) produced byte-equal JLine and JLine Native JARs. Upstream tests reported 435 passed and six skipped. The remaining producer inputs and notices stay open.     |
| J5  | JLine native, 15 libraries | Original `native/Makefile` targets in the `jline-native` profile       | The [first run](https://github.com/stsepelin/checktrail/actions/runs/47779230870) matched 11 targets and missed four dockcross outputs. After the reviewed Docker repair merges, the bounded retry runs the full 15-target `jline-native` profile. |
| J6  | Scala bundled fonts        | Data-only binding and attribution                                      | All 27 members classified, none unbound ([record](measurements/scala-font-attribution-2026-12-03.json)). The 2026-12-07 evidence below reconciles the Source Code Pro notice reference.                                                            |
| J7  | Temurin 8u504-b01          | Retained source build; consumed binary joined by publisher signature   | R-JV2 join verified ([record](TEMURIN-PUBLISHER-ATTESTATION.md)). Notice reconciliation and child edges stay open.                                                                                                                                 |
| J8  | Temurin 25.0.4+7 Alpine    | Retained source build; consumed binaries joined by publisher signature | R-JV8 archive pinned, R-JV2 join verified, `legal/` inventoried, work volume disposed. Notice reconciliation and child edges stay open.                                                                                                            |

## Section 2a decision for the JDKs

Temurin 8 and Temurin 25 are not eligible for the section 2a `publisher-attested`
classification. No hosted attempt measured budget exhaustion, no operator exception
names them, and both already have retained source builds (J7 in 504 s, J8 in
1,948 s), which section 2a keeps counting as source-built evidence. Their
classification stays **source-built (scoped)**.

Ruling R-JV2 still holds: a source build does not stand in for the binary a
consumer actually used. Temurin signs every release archive with a detached
OpenPGP signature, so the consumed binaries are joined to their publisher by that
signature. [TEMURIN-PUBLISHER-ATTESTATION.md](TEMURIN-PUBLISHER-ATTESTATION.md)
records the join with an operator `acquire`/`verify` pair and a data-only
`check-record`, in the style of A04 and A05. The record says
`classification: "source-built"`, `consumedBinaryJoin: "publisher-signature"` and
`publisherAttestedClassificationClaimed: false`.

The carriers apply the same rule to the JDKs they consume: each JDK archive is
pinned by size and SHA-256 and must verify against the pinned Adoptium primary key
`3B04D753C9050D9A5D343F39843C48A565F8F04B` before it is unpacked.

## The carrier

One manual workflow, [upstream-jvm-a09.yml](../.github/workflows/upstream-jvm-a09.yml),
runs one producer profile per dispatch from
[profiles.json](../.github/jvm-a09-producer/profiles.json). The controller is
[controller.py](../.github/jvm-a09-producer/controller.py). It reuses the
owned-lifecycle primitive `cleanup_owned` byte for byte from the Tree-sitter
carrier (`reused/common.py`), and the workflow installs the controller as
root-owned data only when its cohort matches the hash pinned in the workflow.
[jvm-a09-cohort.py](../scripts/producer-qualification/jvm-a09-cohort.py)
regenerates that pin.

The job runs on `ubuntu-24.04`, the Ubuntu release behind the original recipes'
`ubuntu-latest` and Travis `noble`. Every other workflow keeps the Ubuntu 26.04
labels; the exception covers this one job only.

### Budget alignment

The whole job is limited to 300 minutes, the section 2a budget. The controller
declares its numbers before the original command starts and retains them in
`WINDOW.json`:

- A pre-step allowance of 300 s for job setup before the first step records the
  start time.
- A finalization reserve of 1,620 s: 120 s for teardown after a cutoff, and the
  10, 5 and 10 minute step limits of the finalize, cleanup and upload steps.
  Tests assert the workflow step limits equal these values.
- The original-command window: 18,000 s minus the allowance, the measured
  preparation time and the reserve. The observe step's own limit, 270 minutes,
  covers the longest possible window plus teardown, so the controller, not
  GitHub, stops a command that is still running.

A required command still running at the end of its window is stopped and recorded
as `measuredBudgetExhaustion`. A stop for any other reason, such as the log bound,
is a controller stop, not exhaustion. A command first seen finished after the
deadline is a late observation: neither a completion nor exhaustion, because it
may have exited on either side of the cutoff. A command that finishes is a source build
only when its required outputs are also present. Publisher byte equality is
recorded for every output and never required.

### What each run does

1. `prepare` downloads every pinned tool, checks its size and SHA-256, verifies
   each JDK's publisher signature, fetches the selected commit and its annotated
   tag, and refuses unless commit, tree and tag object all equal their pins. It
   creates a fresh build user. Its preparation time is measured from the first
   step.
2. `observe` copies the pristine source for the build user and runs each stage
   with an explicit environment: no runner variable, token or host `HOME` reaches
   the build. Each stage runs in its own process group; afterwards the group is
   torn down with `cleanup_owned`, every remaining process of the build user is
   killed, and containers created during the stage are removed. The build user
   owns only the stage copies. Its stdout and stderr go to pipes the controller
   reads and writes into `logs/`, which the controller owns and no other account
   can write, so the build never holds a log file and cannot rename, replace or
   remove one. Each log keeps the per-stream bound, and the bytes received are
   counted past it. A stream still open after teardown means a writer survived,
   and the stage is `teardown-incomplete`.
3. `finalize` records every stage's exit code, times and log hashes, the output
   identities and their comparison with the published bytes, test report totals
   with failing case names, and any tool identity the recipe downloaded itself.
4. `cleanup` removes the work root, the build user, its temporary files, new
   containers and pulled images, then proves each absent. Its receipt goes into
   the capture before the upload.

The selected build code runs with network access, and the JLine native profile
runs with Docker group membership, which is root-equivalent on the runner. This
is execution under operator trust, not a sandbox.

### Profiles

**scala-asm (J2).** Recipe: scala/scala-asm `release.yml` at tag `v9.9.0-scala-1`
(`e8ac5559`): Temurin 8, `sbt/setup-sbt@v1`, `sbt ci-release`. The carrier runs
`sbt -batch clean package packageSrc` with Temurin 8u472-b08 and sbt 1.11.7, and
compares the JAR (`75ac366e…`) and the source JAR (`c4a40287…`). The JDK is
inferred, not observed: 8u472-b08 is the newest Temurin 8 GA before the tag, so
R-JV1 stays open for this artifact.

**jline (J4).** Recipe: jline/jline3 `release.yml` at `jline-3.29.0`
(`c095db83`): Temurin 22 and Maven 3.9.8 by default, `mvn -B release:prepare
release:perform -Darguments="-DskipTests"`, release profiles
`bundle,javadoc,format-check,sign`, goal `deploy`. The published JARs state
`Build-Jdk-Spec: 22`, and 22.0.2+9 is the last Temurin 22. The carrier runs
`mvn -B -Pbundle,javadoc,format-check -DskipTests clean verify` at the tagged
commit: no signing key and no upload. The original release skipped tests, so
the test outcomes come from a second stage: the upstream CI command
`./mvnw --no-transfer-progress verify` with Temurin 23.0.2+7, on a fresh copy.
Its outcomes are recorded as they are, failures included, and are not credited
to the release build. The Maven 3.9.6 the wrapper downloads is compared with the
official distribution.

**jline-native (J5).** Recipe: `native/Makefile` `native-all` at the same commit.
`make download-includes` runs first. The three JNI headers it downloads must equal
the jdk-11+28 pins in
[jline-native-source-bindings.json](measurements/artifact-identities-2026-10-21/jline-native-source-bindings.json),
or no target runs. Each of the 8 declared containers is pulled by its digest
before its targets and removed after them. A dockcross wrapper names its image by
tag, so the controller tags the pinned digest with that name, which makes the
wrapper run the declared image, and records the tag's current registry digest.
Each of the 15 targets runs as `make <target>` under `script`, because the
recipe's `docker run -it` needs a terminal. Outputs are compared with the 15
members of the published JAR.

**scala (J1).** Recipe: scala/scala `.travis.yml` at `98f40d00`, job
`publish (bootstrapped) to scala-integration or sonatype`: Travis `noble`,
`ADOPTOPENJDK=8` through scala/scala-dev `travis/default.yml` (`da07fd61`), the
`bootstrap_fun` sequence `determineScalaVersion`, `removeExistingBuilds`,
`buildLocker`, `buildQuick`, `triggerScalaDist`. A release sets `SCALA_VER_BASE`,
so `buildQuick` runs `setupBootstrapPublish` with `clean publishSigned sonaUpload`.
The published manifests state `Created-By: 1.8.0_472 (Temurin)`, which settles
R-JV1 for the Scala JARs. The carrier sources the original scripts and runs the
same sequence. It runs `publish`, which writes the unsigned artifacts to sbt's
local staging directory, instead of `publishSigned sonaUpload`. It skips
`removeExistingBuilds`, which deletes remote artifacts with credentials, and
`triggerScalaDist`, which does nothing for a release. `admin/init.sh` runs
unchanged and exits before any key setup. The sbt runner the recipe fetched from
the sbt/sbt `1.6.x` branch no longer exists; the runner from tag `v1.6.2` on that
line is used and recorded as a substitute. The launcher it downloads is compared
with the sbt-launch 1.11.7 pin.

The distribution ZIP (`9c90562f…`) is built by scala/scala-dist, a separate
producer this carrier does not cover; J1 keeps it as an open child edge.

### Scala ZIP input and notice evidence (2026-12-07)

The [new record](measurements/scala-distribution-and-source-code-pro-2026-12-07.json)
identifies the tagged `scala/scala-dist` recipe and the signed Maven inputs
selected by `Universal / packageBin`. All 33 files contributed by the Maven
`scala-dist` JAR match the published ZIP. Its six library members are mapped
separately. The Scala compiler, reflect and library members also match the
three core outputs of the original Scala job. Two additional JARs in its
verified artifact, `scala-dist` and `scalap`, equal their signed Maven inputs.
The Scala producer now joins both of those packaging inputs. The complete ZIP
packaging run stays open.

The original Adobe Source Code Pro 1.017 release identifies the license for the
six bound Scala members. Its Bold and Regular fonts carry the same embedded
vendor URL and exact face/version names seen in the selected payloads. The
Adobe source and binary release license files match the retained OFL body.

### Dispatch order and expected durations

The table preserves the initial scheduling order and estimates. Each carrier
ran once. The JLine native retry and a future ZIP packaging run each require a
producer slot under plan section 5.2.

| Order | Input `producer` | Expected job time | Basis                                                                                                                                                                                                                                                      |
| ----- | ---------------- | ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1     | `scala-asm`      | 10–20 min         | The upstream `release.yml` runs for later tags, which also sign and upload, took 12 min (`v9.10.1`, run 32265941462) and 21 min (`v9.11.1`, run 39253674428).                                                                                              |
| 2     | `jline`          | 20–40 min         | Upstream `master-build` `compile` jobs (`mvnw verify` with tests, warm Maven cache) take 2–4 min. The carrier runs two builds with a cold cache, javadoc and two JDK downloads.                                                                            |
| 3     | `jline-native`   | 30–75 min         | No upstream timing exists: the Makefile is run by hand. Compilation is seconds per target; pulling the 8 cross-compilation images dominates.                                                                                                               |
| 4     | `scala`          | 45–120 min        | Upstream merge CI on 2.13.x (run 46821170330) took 4.5 min for `publishLocal` without docs and 30 min for tests, with a warm sbt cache. A release builds locker and quick with the optimizer and scaladoc, from a cold cache. No release timing is public. |

Each run uploads `a09-jvm-<producer>-<run>-<attempt>` with 3-day retention:
`RESULT.json`, `CLEANUP.json`, the stage logs, outputs, captured files and test
reports. The run record that closes or classifies a row is written afterwards
from that capture, bound by hash, with the GitHub job times checked against the
declared window.

## Temurin 25 work volume

The retained work volume of the 2026-11-17 Temurin 25 build was disposed of on
2026-12-03 under the operator's authorization (R-JV11).
[temurin25-work-volume-disposal-2026-12-03.json](measurements/temurin25-work-volume-disposal-2026-12-03.json)
records it:

- The volume `checktrail-temurin25-fad0e5b5…` was bound to the record before
  anything was deleted. It was created one second before the record's first
  phase. Read through a read-only mount, its produced JDK (`b3116190…`,
  139,138,858 B) and SBOM (`bc83e25e…`) equal the record's, and its 439,728
  entries equal the record's 439,727 captured members plus the root.
- No container referenced it. `docker volume rm` removed exactly that volume.
  `inspect` then reports "no such volume", and a second listing confirms it. The
  one other checktrail volume, which belongs to a different producer, was left in
  place.

The 2026-11-17 record is unchanged. The new record resolves its open cleanup
obligation. J8 stays open for its notice reconciliation and child edges.

## Scala fonts (J6)

[scala-font-attribution-2026-12-03.json](measurements/scala-font-attribution-2026-12-03.json),
checked by
[scala-font-attribution.py](../scripts/producer-qualification/scala-font-attribution.py),
classifies all 27 font members of `scala-compiler-2.13.18.jar`; none is unbound.

- 6 are exact-source bindings: the 3 Material Icons fonts, and 3 Open Sans TTFs
  byte-identical to `google/fonts@4e24bf18` `apache/opensans`.
- 8 are exact hosted payloads: the earlier 5, plus the Open Sans regular `.eot`
  and `.woff` and the Source Code Pro regular `.woff`.
- 7 are derived containers. Three are WOFFs whose decoded tables equal a bound
  member. Four are MicroType Express EOTs, decoded with a data-only LZCOMP port
  to MTX block 1: their 14 stored tables equal a bound member's. The tables MTX
  rewrites (`glyf`, `loca`, `cvt`, `hdmx`) are not compared and not claimed.
- 6 Open Sans members produced by FontForge are attributed from their own
  embedded Apache-2.0 name records.

The Apache-2.0 text and the Lato and Source Code Pro OFL texts are retained by
hash. The 2026-12-07 evidence binds the embedded Adobe URL to the OFL text in
the original 1.017 release. Font conversion and subsetting remain unmeasured.

## What closes each row

- **J1, J2, J4, J5:** the dispatched run's record shows the original commands
  completed inside the window with the required outputs, or a measured
  exhaustion makes the producer eligible for section 2a attestation. Notices of
  each output still need reconciling. J1 also needs the scala-dist ZIP edge, and
  J5 the macOS SDK and toolchain edges inside the containers.
- **J7, J8:** reconcile each archive's notice inventory with the notices of its
  source release, and record the build child edges.
