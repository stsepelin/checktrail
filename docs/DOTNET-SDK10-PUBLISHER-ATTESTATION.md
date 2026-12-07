# .NET SDK 10.0.401 publisher attestation (A05)

This is the evidence collection for work package A05 of the
[Gate A closure plan](GATE-A-CLOSURE-PLAN.md). It treats the official .NET SDK
10.0.401 archives as a publisher-attested producer under the
[producer budget revision](GATE-A-CLOSURE-PLAN.md#2a-producer-budget-revision-2026-11-24).
The record is
[dotnet-sdk10-publisher-attestation.v1.json](../scripts/producer-qualification/dotnet-sdk10-publisher-attestation.v1.json)
and the verifier is
[dotnet-sdk10-attestation.py](../scripts/producer-qualification/dotnet-sdk10-attestation.py).

**Outcome: A05 is closed** (2026-12-07). The record lists no unresolved
input, every requirement is verified and `a05Closed` is `true`. Both halves of
the publisher attestation are verified, every archive notice is reconciled,
and A02, on which A05 closure depends, is closed in the plan ledger:

- **Source.** The `dotnet/dotnet` `v10.0.401` source release is signed by the
  pinned .NET release key, and it is identical to the commit archive the
  repository already pins. Its shared components come from the `v10.0.112`
  source release of the same .NET release. That release is signed by the same
  key, and the signed `v10.0.401` source names its commit.
- **Binary.** The SDK archives consumers use are pinned, and every repository
  pin of an SDK file matches them. The publisher's CMS signatures of
  `release.json` and `releases.json` verify over the exact bytes served, with
  the signer certificate and the trust root pinned, and both files list the
  SHA-512 of each selected archive.
- **Notices.** Every notice-named member of both archives is byte-identical,
  or identical after line-ending conversion, to a notice file of one of the
  two signed source releases. The two third-party notice files are identical
  to the files the publisher's build ships under their names.

- **A02.** The A02 row of the plan's
  [ordered work ledger](GATE-A-CLOSURE-PLAN.md#3-ordered-work-ledger) is
  Closed (2026-12-03), and row N8 of the
  [A02 reconciliation record](GATE-A-A02-RECONCILIATION.md), the SDK 10.0.401
  row, cites this record. The verifier reads both; it does not assume them.

The record was regenerated from a new acquisition on 2026-12-07. Apart from
the A02 requirement, the closure flags, the verifier identity and the three
observation times, it is identical to the record made on 2026-12-03 from the
earlier acquisition. Every download that record used had the same bytes again,
except the two GitHub release API responses, whose recorded fields are
unchanged. So the notice reconciliation was derived again from the archive and
source bytes, not carried over.

The OpenPGP route for the binaries stays broken (reported upstream as
[dotnet/core#10730](https://github.com/dotnet/core/issues/10730), open with no
replies when observed), but the CMS route does not depend on it.

`classification: "publisher-attested"` names the path this producer is on.
`classificationAttained` equals `a05Closed`, so the attestation is attained.
The record claims no source build, reproduction or historical byte equality,
and `gateAComplete` is `false`. The signed release metadata expires on
2027-02-08 (below), so a re-run of `verify` after that date leaves the binary
half blocked unless the publisher re-signs; the committed record and
`check-record` are not affected.

## What is verified

1. **Release key.** <https://dot.net/release-key-2023> (1662 bytes,
   `17aebc40…`) holds exactly one primary key,
   `A30E1CAFB4BBD279FEC7E47CFDBF53C24DB4872E` (RSA 4096, created 2023-09-20,
   user ID `onnxcoredev@microsoft.com` as published). The fingerprint is
   asserted, not just recorded. Its key id
   `FDBF53C24DB4872E` is the issuer of every OpenPGP signature below.
2. **Signed source release.** `dotnet-10.0.401.tar.gz.sig` is an asset of the
   `dotnet/dotnet` `v10.0.401` GitHub release, which was published on
   2026-09-08. The signature was created on 2026-08-24. It verifies over
   <https://github.com/dotnet/dotnet/archive/refs/tags/v10.0.401.tar.gz>
   (292630695 bytes, `3119efad…`) with `VALIDSIG` for the pinned key and gpgv
   exit 0. The signature's SHA-256 equals the digest GitHub reports for the
   release asset. As a control, a copy with its last byte changed is refused
   with `BADSIG` and exit 1, and the unchanged archive then verifies again. The
   signed archive's pax header names commit
   `e34a38d2ae1fc26406a317517196e55c68ff83ab`. The tag ref also resolves to
   that commit, but the tag ref is not authenticated.
3. **Equality with the pinned commit.** The codeload archive pinned by
   [scripts/producer-sdk10/profile.json](../scripts/producer-sdk10/profile.json)
   (292872198 bytes, `a0fdca94…`) has the same 95234 entries below its
   top-level directory (14146 directories, 81087 files, 1 symlink). Path,
   type, mode, size, SHA-256 and link target all agree, with 0 differences.
   Only the top-level directory name and the gzip bytes differ.
4. **Shared-component source release.** The 10.0.4xx source release holds
   only the SDK-band repositories (`arcade`, `diagnostics`, `fsharp`,
   `msbuild`, `nuget-client`, `roslyn`, `scenario-tests`, `sdk`,
   `source-build-assets`, `sourcelink`, `templating`, `vstest`). The runtime,
   host, ASP.NET Core and Windows Desktop files in the SDK archive are the
   10.0.12 shared components.
   - The signed `v10.0.401` archive's `src/sdk/eng/Version.Details.xml`
     (32336 bytes, `0a342a9f…`) names commit
     `95017c711e6afc1085133d440e42b4bd78155701` for
     `Microsoft.NETCore.App.Ref`, `Microsoft.AspNetCore.App.Ref` and
     `Microsoft.WindowsDesktop.App.Ref` 10.0.12, and for
     `Microsoft.NET.Sdk.WindowsDesktop` 10.0.12-servicing.26422.108. The
     manifest gives the internal mirror as the URI; the commit is the binding.
     The record must carry exactly these four rows (name, version, URI and
     commit) from the pinned manifest.
   - `dotnet-10.0.112.tar.gz.sig`, an asset of the `v10.0.112` release
     (published 2026-09-09), was created on 2026-08-22. It verifies over
     <https://github.com/dotnet/dotnet/archive/refs/tags/v10.0.112.tar.gz>
     (487631268 bytes, `0107a6a9…`) with `VALIDSIG` for the pinned key and
     gpgv exit 0. A copy with its last byte changed gives `BADSIG` and exit
     1, and the unchanged archive then verifies again.
   - The signed archive's pax header names commit `95017c71…`, the commit the
     signed `v10.0.401` source names. The tag ref resolves to it too, but is
     not authenticated.
5. **Recipe reference.** The signed archive ships `build.sh` (14265 bytes,
   `181ff980…`) and the official pipeline `eng/pipelines/official.yml` (10209
   bytes, `9a349631…`). The record also binds the `buildArgv` of the withdrawn
   source-build profile. Nothing is run.
6. **Selected archives.** Two archives are selected, each pinned by size,
   SHA-256 and SHA-512:
   - `dotnet-sdk-10.0.401-linux-musl-arm64.tar.gz` (232549940 bytes,
     `830d3b4b…`): the arm64 selection already retained in the
     [Fantomas artifact identities](measurements/artifact-identities-2026-10-21/fantomas.json).
   - `dotnet-sdk-10.0.401-linux-musl-x64.tar.gz` (240124697 bytes,
     `17db2731…`): the amd64 consumers' archive.

   The SHA-512 values listed by `releases.json`, `release.json`, the
   `10.0.12-sha.txt` checksum file and the per-archive `.sha512` files all
   match. Only the two JSON listings are authenticated (step 9). The checksum
   file and the `.sha512` files are unsigned, so they are transport
   cross-checks only.

7. **amd64 identity.** The five .NET consumer Dockerfiles (.NET tools, C#
   context, F# context, F# format and Visual Basic context) use
   `mcr.microsoft.com/dotnet/sdk@sha256:3cc3bbbb…`. Its index names the amd64
   manifest `ea518e19…` and the arm64 manifest `f85daf49…`. Each layer is
   checked against its digest and its config `diff_id`. The layers are then
   applied in order, with whiteouts, as data. In both variants, every one of
   the 4907 regular files of the matching archive is byte-identical under
   `/usr/share/dotnet`, and the image holds no other file there. The amd64
   consumers (the CI `ubuntu-26.04` jobs) therefore use the musl-x64 archive.
8. **Consumed SDK files.** Every repository pin of an SDK member matches the
   musl-arm64 archive:
   - the 1219 formatter, analyzer and MSBuild components in
     `src/dotnet-formatter-pins.ts`;
   - the 368 runtime and compiler files in `src/fsharp-format-pins.ts`;
   - the F# context's `sdk/10.0.401/FSharp/FSharp.Core.dll`;
   - the three NuGet verifier and trust-root files from the Fantomas record,
     and the same three in the live F# NuGet verification policy
     (`fsharpNugetPolicy.verifierPins`). `check-record --repository`
     refuses the record when the two lists differ. The pins are read only as
     a literal array property of the exported `fsharpNugetPolicy` object; a
     commented-out, repeated, nested or non-literal property is refused, and so is
     an object that spreads another value into itself.
9. **Binary half, through CMS.** `releases-index.json`, `releases.json` and
   `release.json` each name a detached CMS (PKCS#7) signature
   (`*.20261110162603.p7s`). `openssl cms -verify -binary` checks each one over
   the exact bytes served:
   - The only trust anchor is the pinned DigiCert Trusted Root G4 (certificate
     SHA-256 `552f7bdc…`, fetched from `cacerts.digicert.com`). There is no
     CA path, no system store and no configuration file.
   - The `codesign` purpose is required.
   - The signer must be the pinned certificate
     `OU=.NET Release, CN=Microsoft Corporation` (SHA-256 `da5e0590…`, valid
     2026-02-16 to 2027-02-15), issued by
     `DigiCert Trusted G4 Code Signing RSA4096 SHA384 2021 CA1`.

   All three verify (exit 0). Three controls must each be refused for their
   own reason:
   - one changed content byte gives a bad signature;
   - the signature's embedded certificates used as the only anchor give
     "unable to get issuer certificate";
   - the `smimesign` purpose gives "unsuitable certificate purpose".

   The signer has no signed attributes, so the signature covers the content
   digest directly. The only `messageDigest` in each file belongs to its
   RFC 3161 timestamp token (2026-11-10 16:31 UTC). `release.json` and
   `releases.json` list the SHA-512 of both selected archives, so each archive
   is covered by two verifying publisher signatures. `releases-index.json`
   verifies too, but lists no archive hash.

   The metadata carries its own signed `expiration` (2027-02-08 16:26 UTC). A
   signature verified at or after it does not count, so a re-run after that
   date stays blocked unless the publisher re-signs. Certificate validity is
   checked at the time of verification.

   Not checked: certificate revocation, and the timestamp token's own
   signature.

## OpenPGP route (blocked)

No OpenPGP signature by the pinned key covers either SDK archive:

| Publisher file                                  | Signature                   | Outcome               |
| ----------------------------------------------- | --------------------------- | --------------------- |
| `Sdk/10.0.401/dotnet-sdk-…-linux-musl-*.tar.gz` | `.sig`, `.asc`              | 404                   |
| `release-metadata/releases-index.json`          | `.sig` (created 2026-03-25) | `BADSIG`, gpgv exit 1 |
| `release-metadata/10.0/releases.json`           | `.sig` (created 2026-03-25) | `BADSIG`, gpgv exit 1 |
| `release-metadata/10.0/10.0.12/release.json`    | `.sig`                      | 404                   |
| `checksums/10.0.12-sha.txt`                     | `.sig`                      | 404                   |
| GitHub release asset `release.json`             | `.sig`                      | 404                   |

Both metadata signatures were created on 2026-03-25, more than five months
before 10.0.401 was released. The `.sig` files were uploaded on 2026-10-22,
and the JSON files were last modified on 2026-11-10. So even a signature that
verified against some earlier version of these files could not attest a
listing of 10.0.401. Re-encoded copies (BOM
added, LF to CRLF, trailing newline added) also give `BADSIG`. The record
keeps each outcome with gpgv's exit code and the signature's own creation time
and issuer, read as packet data.

This route is recorded beside the CMS route; it is not needed for the binary
half. The record still pins the blocked snapshot, so a change in any of these
outcomes makes `verify` refuse until the verifier is extended.

## Notices

| Archive member                                                                            | Matches                                                                                           | Shipped by                                                      |
| ----------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- | --------------------------------------------------------------- |
| `ThirdPartyNotices.txt` (77436 bytes, `2dc8f8c5…`)                                        | byte-identical to `v10.0.112:src/runtime/src/installer/pkg/THIRD-PARTY-NOTICES.TXT`               | `src/runtime/src/installer/pkg/sfx/installers/dotnet-host.proj` |
| `sdk/10.0.401/Sdks/Microsoft.NET.Sdk.WindowsDesktop/THIRD-PARTY-NOTICES.TXT` (2765 bytes) | identical after CRLF to LF conversion to `v10.0.112:src/wpf/THIRD-PARTY-NOTICES.TXT` (2703 bytes) | `src/wpf/packaging/Directory.Build.props`                       |
| `LICENSE.txt`                                                                             | byte-identical to `v10.0.401:src/sdk/LICENSE.TXT` and others                                      | not pinned                                                      |
| the six SourceLink and Build.Tasks.Git `LICENSE.txt` files                                | byte-identical to `v10.0.401:LICENSE.TXT` and others                                              | not pinned                                                      |
| `sdk/10.0.401/Sdks/Microsoft.NET.Sdk.WindowsDesktop/LICENSE.TXT`                          | identical after line-ending conversion to `v10.0.401:LICENSE.TXT` and others                      | not pinned                                                      |

The record pins how the two third-party notice files are produced. Each one
counts as reconciled only by identity with the file its build step ships:

- `dotnet-host.proj` has
  `<FilesToPublish Include="$(InstallerProjectRoot)pkg\THIRD-PARTY-NOTICES.TXT" Destination="$(OutputPath)ThirdPartyNotices.txt" />`.
  The host package installs the file at the root of the dotnet directory.
- WPF's `packaging/Directory.Build.props` adds
  `$(RepoRoot)THIRD-PARTY-NOTICES.TXT` at the package root of every
  `.ArchNeutral` project.
  `Microsoft.NET.Sdk.WindowsDesktop.ArchNeutral.csproj` is one of them.

For these two files, a section-level match against another notice file does
not count, and neither does identity with any other file.

### How `ThirdPartyNotices.txt` is generated

Nothing concatenates notices at build time. The runtime installer's
`THIRD-PARTY-NOTICES.TXT` is a committed file, and the build copies it
unchanged. The publisher maintains it with
`src/runtime/eng/regenerate-third-party-notices.proj`, which runs the
`RegenerateThirdPartyNotices` task in
`src/runtime/src/tasks/installer.tasks/StaticFileRegeneration`. That task:

- fetches the notice file of seven repositories from their `main` branches:
  `dotnet/runtime`, `dotnet/aspnetcore`, `dotnet/installer`,
  `dotnet/roslyn-analyzers`, `dotnet/templating`, `dotnet/winforms` and
  `dotnet/wpf`;
- keeps every section already in the file, with its text;
- appends each fetched section whose header name the file does not already
  have.

A section's text is therefore the text from when it was first imported, and
its upstream can have changed since. The fetches are not pinned.

The verifier splits notice files into sections with a port of that task's
own grammar (`TpnSectionHeader` and `TpnDocument`). A header is one of:

- underlined: the run of lines above a rule of three or more `-` or `=`,
  where the rule has a blank line below it;
- separated: the lines below such a rule, where the rule also has a blank
  line above it;
- numbered: a lone `N.<tab>name` line.

Rules are dropped from section content. Under this grammar,
`ThirdPartyNotices.txt` has 61 sections, counting its opening text. The
record keeps one row per section, with its line, body size, digest and the
regenerator input that holds it. The inputs are each repository's notice file
as it is in the signed `v10.0.112` release:

- 47 sections are identical to a section of an input: 32 from
  `dotnet/runtime`, 14 from `dotnet/aspnetcore` and 1 from `dotnet/winforms`
  (Ookie.Dialogs).
- 5 more have their body lines, in order, in an input.
- 8 sections with text are in no input as it is today: Unicode data, xxHash,
  LZMA SDK, Nuget.Client, MSBuild Locator, NuGet.Client, Roslyn Clr Heap
  Allocation Analyzer and StyleCop Analyzers. `dotnet/installer` and
  `dotnet/roslyn-analyzers` are not part of the release, and the regenerator
  never rewrites a section it already has.
- "License notice for West Wind Live Reload ASP.NET Core Middleware" has no
  text of its own under the grammar. Its rule is followed by a blank line,
  `---` and another blank line, so its text is read as two separated
  sections, `lz4net` and `MIT License`. Both are identical to
  `dotnet/aspnetcore`'s.

`check-record --repository` re-derives each row's title, line, body size and
digest, and the heading-only lines, from the retained archive copy of the
file. These rows record provenance; they do not decide reconciliation. The whole
file is byte-identical to the committed file the build ships, so the text of
every section is authenticated, including the 9 above.

**The two empty "License notice for corefx" headings** (lines 946 and 1299)
are not section headers under the publisher's grammar. The record lists them
as heading-only lines. Each is the last line of a "License notice for Angular
v8.0" section:

- In `dotnet/aspnetcore`'s notice file, "License notice for corefx" is
  followed by a blank line and a rule.
- The grammar reads the lines after that rule as a separated section named
  "The MIT License (MIT)".
- The regenerator imported that section separately. It is the file's last
  section (line 1427), and it is identical to aspnetcore's.

The heading is empty in the signed source file too, since the archive file is
byte-identical to it.

Line 584, "License for Berkeley SoftFloat Release 3e", is also a heading-only
line, inside the SoftFloat section. "Third party notice for W3C" (line 172)
is a section of its own.

## Method and trust boundary

`acquire` and `verify` run only as explicit operator steps with
`--operator-trust-execution`. Project data and MCP tool arguments cannot grant
this. `gpgv` and `openssl` are the only programs run. `gpgv` gets a new empty
home directory and a keyring holding only the dearmored release key. `openssl`
(3.2 or later, for the `codesign` purpose; LibreSSL is refused) gets an empty
configuration and the pinned root as its only CA file. No `dotnet`, build
script or project code runs, and nothing is extracted to disk. Archives and image layers
are streamed and read as data. This is not described as a sandbox.

Notice reconciliation compares each notice-named archive member with the
notice-named files of both signed source archives (93 in `v10.0.401`, 198 in
`v10.0.112`), named `tag:path`, in this order:

1. byte identity;
2. identity after line-ending conversion: CRLF and CR changed to LF, and
   nothing else (no BOM, whitespace or blank-line changes);
3. for third-party notice files only, section by section, with the publisher's
   TPN grammar above. Any text before the first header counts as a section of
   its own. A section matches a section with identical text, or a source
   notice file that contains its body lines in order, with whitespace runs
   collapsed and separator rules dropped. A section without body text never
   matches. The per-section rows are kept, and `check-record` derives the
   counts, the unmatched titles and the digest from them. A standalone
   license is reconciled only as a whole file.

A notice with a pinned origin is also compared with its origin file alone.
It counts only when the bytes are equal or differ only in line endings (CRLF
or CR changed to LF; no other normalisation), when the build statement that
ships it was found, and, for the Windows Desktop notice, when the
`.ArchNeutral` project is present.

The record keeps the inventory of both releases' notice files, each with its
size, SHA-256, LF-converted SHA-256 and normalised-text SHA-256.
`check-record` refuses a matched source member that is not in the inventory,
and a claimed identity that the inventory contradicts. Each release's
complete inventory is pinned by digest in the verifier, so an inventory from
another scan is refused even with its own count and digest. The provenance
rows and heading-only lines of the generated notice are pinned the same way.
`check-record` also derives the recorded verification route from the kinds
of match used.

The notice-named members of each archive are pinned as a list of ten, so a
dropped row is refused. A notice too large to read is recorded as unread and
stays unresolved.

`check-record` is data-only and runs in ordinary validation without network
access. It re-checks:

- the pinned key, tag, commit, archive, recipe and image identities,
  including each variant's config and ordered layer chain;
- the fields the source comparison covers (path, type, mode, size, SHA-256
  and link target);
- the shared-component release: its tag, commit and archive, a `VALIDSIG` by
  the pinned key at the packet's time, the release asset digest, the mutation
  control, the pax commit, and the dependency manifest that binds it;
- the gpgv outcomes and their exit codes, and the mutation control;
- that the signature time gpgv reports equals the hashed creation time in
  the signature packet;
- that a binary half marked verified is covered, for every selected archive,
  by a verified signature on metadata of a format that lists archive hashes
  (`releases.json`, `release.json` or the checksum file). That is either a
  CMS signature or an OpenPGP `VALIDSIG` from the pinned key made after the
  release.
- for a CMS signature marked verified:
  - openssl's exit 0;
  - the pinned signer among the signature's own certificates;
  - the pinned root and the `codesign` purpose;
  - a detached, downloaded signature;
  - each of the three controls refused for its expected reason;
- that each archive's coverage list is exactly the verified listing
  signatures, and that the verifying route is named correctly;
- that the OpenPGP route matches the blocked snapshot its reason describes,
  and that no re-encoded metadata copy verifies;
- that no archive signature is published that it does not evaluate;
- the pin, image and notice outcome counts, and that each image comparison
  covers every member of its archive, whose inventory is pinned;
- the notice origins, the regenerator (its statement found and its seven
  repositories observed) and its inputs against their pins and the inventory.
  Every matched source member must be in one of the two signed releases, and
  no section without body text may be matched;
- that the unresolved inputs are exactly the failed checks, each listed once.

It derives each requirement's state and the closure flag from that evidence.
The A02 requirement is one of exactly two values. It is verified, with the
ledger row and the reconciliation row as its evidence, or not verified with
`a02` as an unresolved input. Which of the two holds is a repository fact,
checked with `--repository` (below).

For the OpenPGP route, `verify` records only the blocked snapshot. If any
OpenPGP outcome changes, or a re-encoded metadata copy verifies, or an archive
signature is published, it refuses to write a record until the verifier is
extended for that observation. CMS outcomes are recorded as observed; a CMS
signature that fails, or that has another signer, leaves the binary half
blocked. Redirect locations are kept without their query strings, which carry
short-lived signed grants.
With `--repository`, it also binds the record to:

- the plan ledger. `verify` and `check-record` derive the A02 requirement from
  the A02 row of the [ordered work ledger](GATE-A-CLOSURE-PLAN.md#3-ordered-work-ledger),
  and refuse a record that states another one. Only that row of the one
  section headed exactly `## 3. Ordered work ledger` counts, as rendered:
  rows in HTML comments or fenced blocks are ignored, and an unterminated
  comment or fence is refused. Its state is the first bold span of its work
  cell outside code spans, so an open row that says when it will be closed
  stays open. A closed A02 counts only when the
  [A02 reconciliation record](GATE-A-A02-RECONCILIATION.md) has exactly one
  rendered N8 row, its producer cell is `SDK 10.0.401`, and it cites this
  record as a code span holding its repository path or its `PQ/` form;
  otherwise the record is refused. The rows are matched by their leading
  cell; the parser does not check that they sit inside a table.
  A ledger that lists A05 as closed is refused unless the record closes it;
- the SDK 10 producer profile;
- the retained arm64 archive selection and its notice copies;
- the current pin sets;
- the consumer Dockerfiles. Every `scripts/*.Dockerfile` that names the
  pinned index must be listed. The Ruby context Dockerfile uses the image
  only as a build stage for `git` and must copy nothing from
  `/usr/share/dotnet`.

It also refuses a record produced by a different verifier revision. `verify`
also refuses to run from a copy that differs from the repository's verifier.

```sh
python3 -I scripts/producer-qualification/dotnet-sdk10-attestation.py acquire --operator-trust-execution --output NEW_DIRECTORY
python3 -I scripts/producer-qualification/dotnet-sdk10-attestation.py verify --operator-trust-execution --downloads NEW_DIRECTORY --scratch NEW_SCRATCH --record NEW_RECORD.json --repository . --openssl PATH_TO_OPENSSL_3
python3 -I scripts/producer-qualification/dotnet-sdk10-attestation.py check-record scripts/producer-qualification/dotnet-sdk10-publisher-attestation.v1.json --repository .
```

The downloads are about 2 GB: two copies of the `v10.0.401` source, the
`v10.0.112` source, two SDK archives and both image variants. No binary body is kept in Git.
