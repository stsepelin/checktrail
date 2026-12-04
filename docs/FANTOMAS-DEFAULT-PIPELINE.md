# Fantomas 8.0.7 default pipeline and .NET 11 inputs (A10)

This is the carrier and pre-run evidence for work package A10 of the
[Gate A closure plan](GATE-A-CLOSURE-PLAN.md): Fantomas and the selected .NET 11
producer/input graph, rows N1–N5 and N7 of the
[A02 reconciliation](GATE-A-A02-RECONCILIATION.md#net). N6 and N8 belong to A05.

**A10 stays open.** This change adds a dispatchable carrier and a verified SDK
selection. No Fantomas build has run yet. Nothing here claims a source build,
a reproduction or historical byte equality.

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

The public record then binds that capture by hash.

## What a run can close, and what it cannot

- **N1.** A run records the default pipeline's genuine outcome. Compile and Pack
  facets are recorded separately: when the pipeline stops before Pack,
  `separate-pack` is labelled as outside the pipeline. The publisher's own
  release run stays unobserved, and the author signature stays uncovered.
- **N2/N3.** These are observed outputs of that build. The `deps/` capture binds
  the vendored FCS inputs. Byte equality with the published DLLs is recorded
  either way and is not required.
- **N5.** It closes by observation for the two Fantomas documents if MSBuild
  writes the projected bytes. The FSharp.Core document joins only through N4.
- **N4.** It is now bound to the FSharp.Core 10.1.203 package member. The build
  of that package stays open.
- **N7.** The tag join is authenticated through the signed source release. The
  seed edge and upstream tests stay open.

Ledger states are unchanged until the run's evidence is retained.
