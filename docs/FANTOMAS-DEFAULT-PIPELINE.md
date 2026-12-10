# Fantomas 8.0.7 default pipeline and .NET 11 inputs (A10)

This is the carrier and pre-run evidence for work package A10 of the
[Gate A closure plan](GATE-A-CLOSURE-PLAN.md): Fantomas and the selected .NET 11
producer/input graph, rows N1–N5 and N7 of the
[A02 reconciliation](GATE-A-A02-RECONCILIATION.md#net). N6 and N8 belong to A05.

**A10 stays open.** The carrier and the verified SDK selection are on `main`, and
[attempt 1](#run-47783297742-source-built) is a source build of the original
default pipeline. Nothing here claims a reproduction of the publisher's own
release run or historical byte equality.

## What the original producer does

Read from `fsprojects/fantomas@13099e46` as data (tree `e8193700…`, 6263
tracked files):

- `global.json` declares SDK `11.0.100-rc.1.26425.128` with `rollForward`
  `latestMinor`.
- `.github/workflows/release.yml` runs on `windows-latest`. It runs
  `actions/setup-dotnet`, then `dotnet fsi build.fsx -p Init`, then
  `dotnet fsi build.fsx -p Release`. The `Release` pipeline builds, tests and
  packs, then pushes to NuGet and creates a GitHub release.
- `.github/workflows/main.yml` runs the same `Init`, then the default pipeline
  `dotnet fsi build.fsx`, on Ubuntu, Windows and macOS. The default `Build`
  pipeline's stages are RestoreTools, Clean, CheckFormat, BuildDebug,
  CheckScripts, Build, CheckDocScripts, UnitTests, Pack and Docs.
- `Init` downloads 91 FCS source files from `dotnet/fsharp` at the
  `FCSCommitHash` (`5e9647f1`) into `.deps/`, then rewrites their namespaces.
  These are the vendored `.deps` inputs of N3.

The SDK-generated `AssemblyAttributes.fs` projection (N5) uses CRLF line
endings. That matches a Windows producer, so the carrier runs on Windows.

## SDK selection

**Selected: the publisher's `dotnet-sdk-11.0.100-rc.1.26425.128-win-x64.zip`**
(333,079,505 bytes, SHA-256 `0354c2be…`). The record is
[fantomas-sdk11-selection.v1.json](../scripts/producer-qualification/fantomas-sdk11-selection.v1.json)
and the verifier is
[fantomas-sdk11-selection.py](../scripts/producer-qualification/fantomas-sdk11-selection.py).
The verifier imports the A05 verifier's CMS and OpenPGP routines unchanged.

The reasons for the choice:

1. Fantomas declares exactly this SDK. `actions/setup-dotnet` on
   `windows-latest` installs it from the publisher's archive.
2. That publisher binary is the declared producer SDK. Which SDK the
   publisher's release job actually resolved stays unobserved. The local VMR
   build (N7) is a different binary: `11.0.100-dev`, linux-arm64. Under the
   conservative rulings R-JV2 and R-NT7, a source build does not stand in for
   the publisher binary.
3. The publisher binary is verifiable. `releases.json` for 11.0 and
   `release.json` for 11.0.0-rc.1 each name a detached CMS signature. Both
   signatures verify through the A05 route:
   - the only trust anchor is the pinned DigiCert Trusted Root G4;
   - the `codesign` purpose is required;
   - the signer is the pinned `.NET Release` certificate `da5e0590…`;
   - the three refusal controls fail for their own reasons.

   Both files list the archive's SHA-512, and the archive matches it.

`rollForward: latestMinor` would accept a later 11.0 SDK. The carrier installs
only the selected SDK into an isolated root and replaces every other SDK
location variable and `PATH` entry. It then checks two things before any build:
`dotnet --list-sdks` lists only the selected SDK, and `dotnet --version` in the
Fantomas checkout resolves it. Which SDK the publisher's own release job
actually resolved stays unobserved.

### N7 tag join

The `dotnet/dotnet` `v11.0.100-rc.1.26425.128` source release archive is
verified by `gpgv` with `VALIDSIG` for the pinned .NET release key
`A30E1CAF…`. A copy with its last byte changed gives `BADSIG`. The signed
archive's pax header names commit `3551975b`, which is the commit the local VMR
build used. This authenticates the tag → commit join that N7 was missing; the
tag ref itself is not authenticated.

### FSharp.Core (N4)

The `FSharp.Core.dll` bundled in the Fantomas package (`4a626d62…`) is
byte-identical to `lib/netstandard2.1/FSharp.Core.dll` of the FSharp.Core
10.1.203 NuGet package (3,058,847 bytes, `b8ecba5c…`). That is the
`FSharp.Core` version Fantomas pins in `Directory.Packages.props`. The
package's nuspec names repository commit `dotnet/dotnet@c23858a6`, which is
the commit the debug documents' SourceLink names. The package declares the
license expression `MIT` and ships no license file. N4 is therefore a copied
package member. Its own producer (the FSharp.Core build) stays an open edge.

## Notices

Each notice body below was fetched at its pinned commit. The record checks it
against the copy the repository already retains:

| Component            | Notice                                                                    | Retained copy                                 |
| -------------------- | ------------------------------------------------------------------------- | --------------------------------------------- |
| Fantomas 8.0.7       | `LICENSE.md` at `13099e46`                                                | `fantomas-LICENSE.txt`                        |
| Fantomas.FCS         | `License.txt` at `dotnet/fsharp@5e9647f1`                                 | `fantomas-fcs-upstream-LICENSE.txt`           |
| Fantomas.FCS         | `setup/resources/ThirdPartyNotices.txt` at `5e9647f1`                     | `fantomas-fcs-upstream-ThirdPartyNotices.txt` |
| FSharp.Core 10.1.203 | `src/fsharp/License.txt` at `dotnet/dotnet@c23858a6`                      | `fantomas-fcs-upstream-LICENSE.txt`           |
| FSharp.Core 10.1.203 | `src/fsharp/setup/resources/ThirdPartyNotices.txt` at `c23858a6`          | `fantomas-fcs-upstream-ThirdPartyNotices.txt` |
| SDK 11 rc.1 archive  | `LICENSE.txt`, `ThirdPartyNotices.txt` (hashed in the record, not copied) | —                                             |

The FSharp.Core notices are byte-identical to the FCS notices. The carrier also
hashes `LICENSE.md` in the Windows checkout and every notice-named member of
the packages it builds. Notice reconciliation with the SDK 11 source release
is not done here.

## The carrier

[`.github/workflows/fantomas-default-pipeline.yml`](../.github/workflows/fantomas-default-pipeline.yml)
is `workflow_dispatch` only. It runs one `windows-2025` job, the explicit label
for the release workflow's `windows-latest`. The controller is
[`.github/fantomas-producer/controller.py`](../.github/fantomas-producer/controller.py),
configured by [`profile.json`](../.github/fantomas-producer/profile.json).

1. `actions/checkout` (the release workflow's own action and version) checks
   out `fsprojects/fantomas` at `13099e46` without credentials. The runner's
   own Git line-ending configuration applies, as it did for the publisher.
2. The first-party controls run, including four Windows job-object controls
   that can only run on Windows.
3. `prepare` checks the checkout: the commit, the tree, 6263 tracked files, and
   that it is clean. It downloads and verifies the SDK zip (size, SHA-256,
   SHA-512) and the published nupkg (`cbf317a4…`), then extracts the SDK as
   data into an isolated root.

   `setup-dotnet` installs the SDK beside the image's own runtimes, and the
   `net10.0` tests and tools run on a .NET 10 runtime there. So `prepare` copies
   the runner image's `shared/` and `packs/` versions below major 11 into the
   root. It never copies an SDK, a host or an 11.x runtime. Each copied version
   is recorded by a content digest. These are runner-image inputs: recorded,
   not pinned. `prepare` refuses to continue unless a .NET 10 runtime is
   listed.

4. `run` runs these phases in one shared window. Each phase runs inside a
   kill-on-close Windows job:

   | Phase                | Kind           | Command                                                                     |
   | -------------------- | -------------- | --------------------------------------------------------------------------- |
   | `init`               | original       | `dotnet fsi build.fsx -p Init`                                              |
   | `default-pipeline`   | original       | `dotnet fsi build.fsx`                                                      |
   | `separate-pack`      | separate facet | `dotnet pack -c Release`, only when the default pipeline left no package    |
   | `package-signatures` | observation    | `dotnet nuget verify --all` on the published nupkg and restored FSharp.Core |

   The `Release` pipeline is not run: its last stage publishes, and the job
   holds no credentials. As in the original workflows, the default pipeline
   runs only after `Init` succeeds. A failed `Init` is recorded, and the
   pipeline and fallback Pack are skipped as `init-failed`. The signature
   observation runs only on packages whose identities equal the selected pins.
   A phase's own failure is an outcome, not a controller failure. `run.json`
   is rewritten after every phase. `run` exits non-zero when required evidence
   is missing, which is listed in `requiredEvidenceMissing`: an unobserved
   phase, an absent or different input, or a window used up before a phase
   could start. Processes still running when a phase ends, such as MSBuild nodes,
   are recorded by image name and then terminated.

   After each build phase, the identities of `artifacts/bin`,
   `artifacts/package` and every generated `AssemblyAttributes.fs` are
   snapshotted. A file the fallback Pack produced therefore cannot pass as an
   output of the default pipeline. A log over its bound stops its phase while
   it runs. `run` refuses a profile or checkout that differs from what
   `prepare` verified.

5. `capture` runs even when an earlier step failed. It records:
   - every phase log, with parsed `dotnet test` summaries (an unparsed log
     records no outcome, never a pass);
   - every `AssemblyAttributes.fs` MSBuild wrote, compared with the N5
     projection `a6210cd5…` for Fantomas.Core and Fantomas.FCS;
   - the `artifacts/bin` catalog and the built packages;
   - a member-level comparison of the built `fantomas.8.0.7.nupkg` with the
     published one;
   - the `.deps/` files `Init` downloaded;
   - the per-phase output snapshots;
   - the NuGet package inputs with their content hashes;
   - notices.

   A missing part is recorded as an error rather than an empty success. The
   capture is built in a `.partial` directory and only renamed for upload once
   it is within its file and byte bounds, manifest included.
   `verify-capture` recomputes the generated-document matches from the
   retained files rather than trusting the receipt.

6. The capture is uploaded as an artifact kept for 7 days, with hidden files
   included, because the generated documents' names start with a dot. Then the work
   directory and checkout are removed.

The job object bounds process lifetime. It is not a sandbox, and the executed
project code is not described as sandboxed.

### Budget and expected duration

| Part                                             | Minutes                                  |
| ------------------------------------------------ | ---------------------------------------- |
| Preparation (two checkouts, controls, `prepare`) | 30                                       |
| Run step (`run`)                                 | 235, of which 231 is the original window |
| Finalization reserve (capture, upload, cleanup)  | 30                                       |
| Job setup and post-step overhead                 | 5                                        |
| Job limit                                        | 300                                      |

The window is the five-hour budget minus the declared preparation and reserve,
and minus 4 minutes for the run step's own job teardown. A command still running
at the window end is stopped and marked `stoppedAtWindowEnd`; that stop is the
measured exhaustion, but only for the original `init` and `default-pipeline`
commands (`originalCommandExhausted`). The stop counts only once it is
confirmed: the command's exit was observed, its job emptied and its output
snapshot taken. A stop that
cannot be confirmed keeps its timeout and errors, is marked
`windowEndStopUnconfirmed`, and credits no exhaustion; the phases after it are
missing evidence. The fallback Pack or an observation phase
that runs out of time is recorded as timed out and is never counted as
exhaustion.

Expected duration: roughly 50–80 minutes in total, with `prepare` taking about
10 of them. `Init` takes a minute or two.
The default pipeline on a hosted Windows runner is expected to take 30–60
minutes, mostly the release build of Fantomas.FCS, the four test projects and
the `fsdocs` Docs stage. This is an estimate, not a measurement.

### After the run

Download the artifact into `~/.local/share/checktrail-evidence/ct-gate-a-a10/`,
then run
`python3 -I -S -B .github/fantomas-producer/controller.py verify-capture --profile .github/fantomas-producer/profile.json --capture DIR`.
It re-hashes every member against the capture manifest and summarizes:

- each phase's exit code and duration;
- lingering processes;
- test parsing;
- the generated-document match;
- the package comparison.

The public record binds the capture by hash and lists its phase logs and snapshots. Each executed phase retains its
SDK executable basename, argument vector (including logical package placeholders),
start and end, elapsed command time, allotted timeout, stop flags and error
categories. Build phases also retain the identity of their verified output
snapshot. To credit exhaustion, both the timeout and the observed command exit
must reach the shared deadline with five seconds of clock tolerance. The
carrier allows up to 60 more seconds for a terminated process to exit. The verifier measures that
deadline from Init and includes time spent between phases. It checks each job
step against its declared limit and the interval from the end of the run step
through cleanup against the 30-minute finalization reserve.

Schema 2 requires timestamps for every job step, command arguments and detailed
phase clocks for each executed phase. Each observed build phase must retain
its snapshot path, size and digest, with the path present in the capture inventory. Earlier schema 1 records can still
support a completed build. When step timestamps are absent, the verifier charges
any unattributed job time to finalization. To credit a cutoff from a legacy run,
use `derive` on its retained raw capture and job metadata to verify which
original command reached the deadline. The verifier checks completed stage and pipeline durations against the
command with the same five-second tolerance. Older records without argument vectors
report `phaseCommandsVerified: false`. With `--repository`, command and budget
checks use the profile committed at the run head. Data-only replay requires a
local profile matching the recorded digest.

## What a run can close, and what it cannot

- **N1.** A run records the default pipeline's genuine outcome. Compile and Pack
  facets are recorded separately: when the pipeline stops before Pack,
  `separate-pack` is labelled as outside the pipeline. The publisher's own
  release run stays unobserved, and the author signature stays uncovered.
- **N2/N3.** These are observed outputs of that build. The `.deps/` capture binds
  the vendored FCS inputs. Byte equality with the published DLLs is recorded
  either way and is not required.
- **N5.** It closes by observation for the two Fantomas documents if MSBuild
  writes the projected bytes. The FSharp.Core document joins only through N4.
- **N4.** It is now bound to the FSharp.Core 10.1.203 package member. The build
  of that package stays open.
- **N7.** The tag join is authenticated through the signed source release. The
  seed edge and upstream tests stay open.

## Run 47783297742: source-built

The run was dispatched from `main` at `5fd7610f`: attempt 1, a single
`windows-2025` job on image `win25-vs2026` 20261129.326.1, completed with
conclusion `success`. The public record is
[fantomas-default-pipeline-2026-12-07.json](measurements/fantomas-default-pipeline-2026-12-07.json).
Its `derived` field is what
[fantomas-default-pipeline-evidence.py](../scripts/producer-qualification/fantomas-default-pipeline-evidence.py)
`derive` prints for the retained capture, together with the job metadata, the
pinned published package and a checkout of the FCS source commit. The capture
itself is retained privately and bound by its manifest and receipt hashes.

| Step                        | Seconds |
| --------------------------- | ------- |
| Both checkouts              | 18      |
| First-party controls        | 28      |
| `prepare`                   | 152     |
| `run` (window 13,860 s)     | 314     |
| Capture, upload and cleanup | 29      |
| Whole job                   | 554     |

- **Controls.** All 64 controls passed, including the four Windows job-object
  controls, which ran here for the first time.
- **Original commands.** `Init` finished its one stage in 0.4 s. The default
  pipeline finished all ten stages in 297 s with exit 0:

  | Stage           | Seconds |
  | --------------- | ------- |
  | RestoreTools    | 6.6     |
  | Clean           | 0.0     |
  | CheckFormat     | 2.6     |
  | BuildDebug      | 68.5    |
  | CheckScripts    | 16.1    |
  | Build           | 81.8    |
  | CheckDocScripts | 6.5     |
  | UnitTests       | 68.6    |
  | Pack            | 3.6     |
  | Docs            | 43.1    |

  MSBuild nodes still running when each phase ended were recorded and
  terminated, and each phase's job emptied.

- **Tests.** 4,198 passed, 0 failed and 9 skipped, across five assemblies:
  Fantomas.Core.Tests, Fantomas.Core.SnapshotTests, Fantomas.Client.Tests,
  Fantomas.Analyzers.Tests and Fantomas.Tests. The tests ran on the runner
  image's .NET 10 runtimes, which were admitted beside the selected SDK.
- **Pack.** The pipeline created `fantomas`, `Fantomas.Core`, `Fantomas.FCS` and
  `Fantomas.Client` packages, so the separate Pack facet was not needed.
- **Package comparison.** Against the pinned `cbf317a4…`, 33 of 38 substantive
  members are identical, including the bundled `FSharp.Core.dll`. The five
  Fantomas-built assemblies differ:
  - `fantomas.dll`
  - `Fantomas.Core.dll`
  - `Fantomas.FCS.dll`
  - `Fantomas.Client.dll`
  - `Fantomas.EditorConfig.dll`

  The published package also carries its repository signature.

- **N5 by observation.** Every `.NETStandard,Version=v2.0.AssemblyAttributes.fs`
  MSBuild wrote for Fantomas.Core and Fantomas.FCS equals the projection
  `a6210cd5…`. This observes N5's two Fantomas documents; its .NET Standard
  2.1 FSharp.Core document joins only through N4.
- **N3 inputs.** Each of the 91 `.deps` files equals Fantomas's `updateFileRaw`
  applied to the upstream blob at `dotnet/fsharp@5e9647f1` (tree `bfbc8602`).
  As controls, neither the untransformed blobs nor the transform with LF line
  endings match any file.
- **Signatures.** `dotnet nuget verify --all` verified the published Fantomas
  package (repository signature only) and the restored FSharp.Core 10.1.203
  (author and repository signatures), whose bytes equal the selected pin.
- **Notices.** The checkout's `LICENSE.md` is the retained Fantomas license
  with CRLF line endings.

A10 stays open for:

- the SemanticVersioning producer revision and the historical scan inputs for three generated notices (see below);
- the FsLexYacc 13.0.0 edge;
- the producer of FSharp.Core (N4);
- the SDK 11 seed edge (N7).

## Direct notices in the retained tool package

The [assembly record](measurements/fantomas-bundled-assembly-notices.json) accounts for all 27 DLLs in both tool archives. Five are Fantomas project outputs. FSharp.Core 10.1.203 has its own N4 record. Each of the remaining 21 DLLs matches the exact runtime member of a distinct upstream NuGet, byte for byte in both archives. The run receipt supplies the restored archive SHA-512. The common `fantomas.deps.json` selects the member and corroborates the separate NuGet content hash. The default pipeline's output snapshot identifies the built tool nupkg.

Each assembly row gives the tool path, package coordinate, archive and DLL hashes, nuspec identity, source and packaged notices. Follow its `repository` into `sources` for the license paths and Git blob IDs. Each `original` digest resolves to a byte-preserved file in the record's `originals` table. The 25 distinct bodies include nine packaged notice members and the applicable source-root texts. The MSBuild license reuses the existing retained original. [Original notices](measurements/fantomas-bundled-assembly-notices/)

MessagePack and MessagePack.Annotations share the same source license, including its lz4net notice. Both Spectre.Console assemblies share a license. System.IO.Abstractions and the two TestableIO assemblies share another. The replay keeps both byte forms where line endings differ between source and package.

| Dependency                                     | Verified notice evidence                                                                                           | Open producer evidence                                                                                                                                                     |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| SemanticVersioning 3.0.0                       | The packaged 1,049-byte LICENSE equals the blob at tag `3.0.0`, commit `cbd74616bb01348f596715d6d22479106d04dda7`. | Its nuspec names the repository and omits the commit. The tag comparison establishes license identity. The revision and execution that produced the DLL remain unverified. |
| Microsoft.VisualStudio.Threading.Only 17.14.15 | Source LICENSE, full packaged NOTICE with 109 sections, and generation and packing recipe at `a6094b6f`.           | The original Component Governance scan graph and inputs to `notice@0` that emitted `obj/NOTICE`.                                                                           |
| Microsoft.VisualStudio.Validation 17.13.22     | Source LICENSE, full packaged NOTICE with 26 sections, and recipe at `fd7027e2`.                                   | The same scan and generation inputs for this package revision.                                                                                                             |
| StreamJsonRpc 2.25.29                          | Source LICENSE, full packaged NOTICE with 157 sections, and recipe at `332cc170`.                                  | The same scan and generation inputs for this package revision.                                                                                                             |

A separate replay of the retained section index (`section-reconciled-joins.json`, SHA-256 `662de5268ceea9b31e0615dff079ecfa0161e7eed25951049a303b656a88684a`) matched complete package or source notice text in 34 Threading, five Validation and 79 StreamJsonRpc sections. The direct record preserves the full three NOTICE files, including sections still lacking that match.

Twenty NuGets name commits across 16 repositories. Those pins bind source notice bytes. The captured restore and Pack establish delivery of the selected binaries. Historical builds of those dependencies and complete attribution of the generated notices remain open.

### Offline replay

Set `ARTIFACT` to the original ZIP for artifact `16044720475`, `PUBLISHED` to the pinned published Fantomas nupkg, and `PACKAGES` to the directory of restored nupkgs named by `packageFile` in the record. Each row includes the public package URL. Under `SOURCES`, provide Git repositories at `OWNER/REPOSITORY` with the recorded commits and blobs locally available. For `adamreeve/semver.net`, retain the `3.0.0` tag ref as well. Bare clones work.

```sh
python3 -I -S -B scripts/producer-qualification/fantomas-bundled-assembly-notices.py replay \
  --artifact "$ARTIFACT" --published "$PUBLISHED" --packages "$PACKAGES" --sources "$SOURCES"
python3 -I -S -B test/fantomas-bundled-assembly-notices-cases.py "$ARTIFACT" "$PUBLISHED" "$PACKAGES" "$SOURCES"
```

The first command recomputes the record and checks the committed original bodies. The second runs missing, changed and restored input controls on private copies. With only this checkout, `check-originals` checks the direct joins against the earlier retained package measurement and validates the original notice bytes and package/source comparisons. It also compares the canonical SHA-256 of the entire record with the digest obtained by replaying the authenticated ZIP, the published tool, the restored NuGets and the pinned Git sources. This binds each source notice path and blob, nuspec license declaration and generated-notice recipe to that replay. The SemanticVersioning tag establishes the license comparison only. The three historical scan graphs remain unverified.
