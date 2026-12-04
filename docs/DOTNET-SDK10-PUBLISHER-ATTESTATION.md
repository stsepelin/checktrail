# .NET SDK 10.0.401 publisher attestation (A05)

This is the evidence collection for work package A05 of the
[Gate A closure plan](GATE-A-CLOSURE-PLAN.md). It treats the official .NET SDK
10.0.401 archives as a publisher-attested producer under the
[producer budget revision](GATE-A-CLOSURE-PLAN.md#2a-producer-budget-revision-2026-11-24).
The record is
[dotnet-sdk10-publisher-attestation.v1.json](../scripts/producer-qualification/dotnet-sdk10-publisher-attestation.v1.json)
and the verifier is
[dotnet-sdk10-attestation.py](../scripts/producer-qualification/dotnet-sdk10-attestation.py).

**Outcome: A05 stays open.** Both halves of the publisher attestation are
verified:

- **Source.** The `dotnet/dotnet` `v10.0.401` source release is signed by the
  pinned .NET release key, and it is identical to the commit archive the
  repository already pins.
- **Binary.** The SDK archives consumers use are pinned, and every repository
  pin of an SDK file matches them. The publisher's CMS signatures of
  `release.json` and `releases.json` verify over the exact bytes served, with
  the signer certificate and the trust root pinned, and both files list the
  SHA-512 of each selected archive.

The OpenPGP route for the binaries stays broken (reported upstream as
[dotnet/core#10730](https://github.com/dotnet/core/issues/10730), open with no
replies when observed), but the CMS route does not depend on it. Some archive
notices are not reconciled with the source, and the record lists A02 as open,
as it was when the record was made. The record lists 5 unresolved inputs, so
`a05Closed` is `false`. A02 closed on 2026-12-03, but the verifier still writes
and requires the A02 requirement as not verified, so it cannot record that
closure until it reads A02's state from the plan ledger.

`classification: "publisher-attested"` names the path this producer is on.
`classificationAttained` equals `a05Closed`, so the attestation is not yet
attained. The record claims no source build, reproduction or historical byte
equality, and `gateAComplete` is `false`.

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
4. **Recipe reference.** The signed archive ships `build.sh` (14265 bytes,
   `181ff980…`) and the official pipeline `eng/pipelines/official.yml` (10209
   bytes, `9a349631…`). The record also binds the `buildArgv` of the withdrawn
   source-build profile. Nothing is run.
5. **Selected archives.** Two archives are selected, each pinned by size,
   SHA-256 and SHA-512:
   - `dotnet-sdk-10.0.401-linux-musl-arm64.tar.gz` (232549940 bytes,
     `830d3b4b…`): the arm64 selection already retained in the
     [Fantomas artifact identities](measurements/artifact-identities-2026-10-21/fantomas.json).
   - `dotnet-sdk-10.0.401-linux-musl-x64.tar.gz` (240124697 bytes,
     `17db2731…`): the amd64 consumers' archive.

   The SHA-512 values listed by `releases.json`, `release.json`, the
   `10.0.12-sha.txt` checksum file and the per-archive `.sha512` files all
   match. Only the two JSON listings are authenticated (step 8). The checksum
   file and the `.sha512` files are unsigned, so they are transport
   cross-checks only.

6. **amd64 identity.** The five .NET consumer Dockerfiles (.NET tools, C#
   context, F# context, F# format and Visual Basic context) use
   `mcr.microsoft.com/dotnet/sdk@sha256:3cc3bbbb…`. Its index names the amd64
   manifest `ea518e19…` and the arm64 manifest `f85daf49…`. Each layer is
   checked against its digest and its config `diff_id`. The layers are then
   applied in order, with whiteouts, as data. In both variants, every one of
   the 4907 regular files of the matching archive is byte-identical under
   `/usr/share/dotnet`, and the image holds no other file there. The amd64
   consumers (the CI `ubuntu-26.04` jobs) therefore use the musl-x64 archive.
7. **Consumed SDK files.** Every repository pin of an SDK member matches the
   musl-arm64 archive:
   - the 1219 formatter, analyzer and MSBuild components in
     `src/dotnet-formatter-pins.ts`;
   - the 368 runtime and compiler files in `src/fsharp-format-pins.ts`;
   - the F# context's `sdk/10.0.401/FSharp/FSharp.Core.dll`;
   - the three NuGet verifier and trust-root files from the Fantomas record.
8. **Binary half, through CMS.** `releases-index.json`, `releases.json` and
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

## What stays unresolved

- Notices, for each archive:
  - `ThirdPartyNotices.txt` (77436 bytes, identical in both archives) has 60
    sections, counting its opening text. 46 are identical to a section of a
    source notice file, and 4 more have their text contained in one. Ten are
    not found in the notice files of the signed source release:
    - LZMA SDK, Nuget.Client, NuGet.Client, Ookie.Dialogs, MSBuild Locator,
      Roslyn Clr Heap Allocation Analyzer and StyleCop Analyzers;
    - West Wind Live Reload, which differs from the source text;
    - two `License notice for corefx` headings with no text.
  - `sdk/10.0.401/Sdks/Microsoft.NET.Sdk.WindowsDesktop/THIRD-PARTY-NOTICES.TXT`
    has opening text that matches the source and one zlib notice that is not
    in the source release.

  The other notices are reconciled. `LICENSE.txt` is byte-identical to the
  source's `src/sdk/LICENSE.TXT` (and to the retained
  `dotnet-sdk-LICENSE.txt`). The six SourceLink and Build.Tasks.Git
  `LICENSE.txt` files are byte-identical to the root `LICENSE.TXT`. The
  WindowsDesktop `LICENSE.TXT` matches after line-ending normalisation.

- `a02`: A05 closure depends on A02, which was open when the record was made
  (it closed on 2026-12-03).

Closing A05 needs the remaining notice sections traced to the source
release, and a record whose A02 requirement reflects A02's closure.

## Method and trust boundary

`acquire` and `verify` run only as explicit operator steps with
`--operator-trust-execution`. Project data and MCP tool arguments cannot grant
this. `gpgv` and `openssl` are the only programs run. `gpgv` gets a new empty
home directory and a keyring holding only the dearmored release key. `openssl`
(3.2 or later, for the `codesign` purpose; LibreSSL is refused) gets an empty
configuration and the pinned root as its only CA file. No `dotnet`, build
script or project code runs, and nothing is extracted to disk. Archives and image layers
are streamed and read as data. This is not described as a sandbox.

Notice reconciliation compares each notice-named archive member with the 93
notice-named files of the signed source archive, in this order:

1. byte identity;
2. text identity after line-ending normalisation;
3. for third-party notice files, section by section. Any text before the
   first heading counts as a section of its own. A section matches a section
   with identical text, or a source notice file that contains its body lines
   in order, with whitespace runs collapsed and separator rules dropped. A
   section without body text never matches.

The notice-named members of each archive are pinned as a list of ten, so a
dropped row is refused. A notice too large to read is recorded as unread and
stays unresolved.

`check-record` is data-only and runs in ordinary validation without network
access. It re-checks:

- the pinned key, tag, commit, archive, recipe and image identities,
  including each variant's config and ordered layer chain;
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
- that the unresolved inputs are exactly the failed checks, each listed once.

It derives each requirement's state and the closure flag from that evidence.
This profile holds no A02 closure evidence, so a record that reports A02
closed is refused.

For the OpenPGP route, `verify` records only the blocked snapshot. If any
OpenPGP outcome changes, or a re-encoded metadata copy verifies, or an archive
signature is published, it refuses to write a record until the verifier is
extended for that observation. CMS outcomes are recorded as observed; a CMS
signature that fails, or that has another signer, leaves the binary half
blocked. Redirect locations are kept without their query strings, which carry
short-lived signed grants.
With `--repository`, it also binds the record to:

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

The downloads are about 1.5 GB: two copies of the source, two SDK archives and
both image variants. No binary body is kept in Git.
