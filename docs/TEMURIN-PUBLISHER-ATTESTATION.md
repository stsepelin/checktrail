# Temurin consumed-binary publisher signatures (A09, rows J7 and J8)

This is part of work package A09 of the
[Gate A closure plan](GATE-A-CLOSURE-PLAN.md). It joins the Temurin binaries
that consumers actually used to their publisher, as ruling R-JV2 of the
[A02 reconciliation](GATE-A-A02-RECONCILIATION.md#open-questions-and-rulings)
requires. The record is
[temurin-publisher-attestation.v1.json](../scripts/producer-qualification/temurin-publisher-attestation.v1.json)
and the verifier is
[temurin-attestation.py](../scripts/producer-qualification/temurin-attestation.py).

**Outcome: the consumed-binary edges are joined.** All three consumed archives
verify with Adoptium's pinned key, every consumed-file pin matches, and both
`eclipse-temurin` image variants hold exactly the signed archive's files.
`consumedBinaryEdgesJoined` is `true` and the record lists no unresolved
input. Rows J7 and J8 still stay open for the obligations listed
[below](#what-stays-open).

## Classification

Temurin 8u504-b01 and 25.0.4+7 keep the **source-built** classification.
Section 2a of the plan admits `publisher-attested` only after a measured budget
exhaustion or an explicit operator exception. Neither exists for these two
JDKs, and both already have retained source-built facets: J7 built in 504 s and
J8 in 1,948 s, as recorded in
[temurin8-original-producer-2026-11-17.json](measurements/temurin8-original-producer-2026-11-17.json)
and
[temurin25-original-producer-2026-11-17.json](measurements/temurin25-original-producer-2026-11-17.json).

A source build does not stand in for the binary a consumer used (R-JV2), so
that edge needs the publisher's signature or byte equality. This record supplies
the publisher signature. The record states:

- `classification: "source-built"` and `consumedBinaryJoin: "publisher-signature"`;
- `publisherAttestedClassificationClaimed: false`;
- `newSourceBuildClaimed`, `reproductionClaimed` and
  `historicalByteEqualityClaimed` all `false`;
- `gateAComplete: false`.

The existing source-build records are bound by size and SHA-256. Their claims
are not restated.

## What is verified

1. **Key.** The publisher key comes from Adoptium's package repository:
   <https://packages.adoptium.net/artifactory/api/gpg/key/public> (1793 bytes,
   `a46d5d3a…`). It holds exactly one primary key,
   `3B04D753C9050D9A5D343F39843C48A565F8F04B` (created 2021-11-16), with one
   subkey, `45B0F08FF61F64C1C1F61E173F4A517504A9CD61`. Both fingerprints are
   asserted, not just recorded. The same primary key verified the Boot JDK 24
   in the J8 build record. Two keyserver copies (keys.openpgp.org and
   keyserver.ubuntu.com) name the same primary key and subkey. They are
   compared only and are never used as the keyring.
2. **Selected archives**, each pinned by size and SHA-256:

   | Archive                                                       | Row | Bytes       | SHA-256     | Consumer                                     |
   | ------------------------------------------------------------- | --- | ----------- | ----------- | -------------------------------------------- |
   | `OpenJDK8U-jdk_aarch64_linux_hotspot_8u504b01.tar.gz`         | J7  | 102,617,391 | `57b7ed8a…` | scala-asm and diff-utils reconstructions     |
   | `OpenJDK25U-jdk_aarch64_alpine-linux_hotspot_25.0.4_7.tar.gz` | J8  | 139,141,228 | `3d1c5c78…` | arm64 variant of the `eclipse-temurin` image |
   | `OpenJDK25U-jdk_x64_alpine-linux_hotspot_25.0.4_7.tar.gz`     | J8  | 140,331,098 | `c6f3e9f9…` | amd64 variant of the `eclipse-temurin` image |

   Each SHA-256 equals the digest GitHub reports for the release asset. The
   unsigned `.sha256.txt` files agree, but they are a transport cross-check
   only.

3. **Signatures.** Each archive's detached `.sig` release asset is verified
   with `gpgv`, using a fresh home directory and the pinned key as the only
   keyring. All three give `VALIDSIG` with exit 0, made by the primary key
   itself. The signatures were created on:
   - 2026-08-19 15:57:39 UTC for JDK 8;
   - 2026-07-22 07:17:24 UTC for JDK 25 aarch64;
   - 2026-07-22 00:45:36 UTC for JDK 25 x64.

   The issuer in each signature packet and the time `gpgv` reports agree with
   the verifying key. As a control, a copy of each archive with its last byte
   changed is refused with `BADSIG` and exit 1, and the unchanged archive then
   verifies again.

4. **Source and recipe.** The record checks each signed archive's own `release`
   file:
   - `BUILD_SOURCE` must be `git:e6ba7dec…`, the `temurin-build` recipe commit.
   - `SOURCE` must begin with the source commit: `1358e1b273e2` for
     `jdk8u504-b01_adopt` and `a2ce02c38bc9` for `jdk-25.0.4+7_adopt`.

   The JDK 8 publisher archive's `SOURCE` carries a trailing `+`. It is
   recorded as data; this record does not interpret it. Both values must also
   match the tag, commit and recipe that the bound build records name.

   The J8 build record already names the arm64 archive's publisher build
   metadata (`229c0598…`), and the cross-check requires that it is this
   archive's metadata. The three records that name the JDK 8 archive must still
   name it:
   - `scala-asm-independent-class-build.json`;
   - `jdk8-release.sha256.txt`;
   - the diff-utils record.

5. **Image identity.** 14 tool Dockerfiles copy `/opt/java/openjdk` from
   `docker.io/library/eclipse-temurin@sha256:541729c2…`, and the cross-check
   refuses an unlisted one. The image index names two variants:
   - amd64, manifest `bdc24637…`;
   - arm64, manifest `683dab10…`.

   Both are verified because CI builds these images on `ubuntu-26.04` (amd64)
   and `ubuntu-26.04-arm` runners, and the local consumers run arm64. The
   verifier then works through each variant as data:
   - It parses the index only after its raw bytes match the pinned digest.
   - It checks every layer against its digest and its config `diff_id`. The
     config digest and the ordered layer chain (digest, size and `diff_id` of
     each of the 5 layers) are pinned, so `check-record` refuses a variant
     whose layer list is empty, truncated, reordered or changed.
   - It applies the layers in order, with whiteouts.
   - It compares the `/opt/java/openjdk` view with the signed archive, with the
     top directory stripped.

   In both variants every archive file and symlink is byte-identical: 396 of
   397 on amd64 and 395 of 396 on arm64. The image holds nothing else there.
   The one missing member is `lib/src.zip`. The image's own build step deletes
   it (`rm -f /tmp/openjdk.tar.gz ${JAVA_HOME}/lib/src.zip`), and the record
   requires that the step is present and that the same step names the
   archive's URL and SHA-256. Each image sets `JAVA_VERSION=jdk-25.0.4+7`.

6. **Consumed-file pins.** All pins match the signed archives:
   - the 4 pins in `src/jvm-toolchain-pins.ts`: `bin/java`, `bin/javac`,
     `bin/jar` and `lib/modules`, against the arm64 archive;
   - the 6 `selectedSdkFiles` of the scala-asm reconstruction, against the
     JDK 8 archive.

7. **Notice inventory.** Every notice entry of each archive is recorded:
   - Regular files are pinned by path, size and SHA-256.
   - Symbolic links are recorded with their targets.
   - The root `release` file is included.

   The JDK 8 archive has 8 entries: `LICENSE`, `ASSEMBLY_EXCEPTION`,
   `THIRD_PARTY_README` and `NOTICE` at the root, three copies under `jre/`,
   and `release`. Each JDK 25 archive has 256 entries: `NOTICE`, `release`
   and 254 under `legal/`, of which 205 are links. This fills the `legal/`
   inventory that the J8 build record lacked.

   The verifier pins each archive's complete entry summary and the digest and
   count of its complete notice inventory. `verify` recomputes both from the
   full archive member list, which is also retained privately. `check-record`
   refuses an inventory that is truncated or has a changed file identity or
   link target, even when the required notices remain.

8. **SBOMs.** Adoptium publishes a CycloneDX SBOM per archive with its own
   `.sig`. All three SBOM signatures verify with the same key. They are
   recorded as such and are not required. A signature recorded as `VALIDSIG`,
   for an archive or an SBOM, must still name the pinned key.

Full `gpgv` status output, the image views, the archive member lists and the
acquisition log are retained privately. The record binds them by SHA-256 in
`privateReceipts`, exactly one identity for each of the four files. `verify`
runs `check-record` and the repository cross-check on the finished record and
writes it only if both accept it.

## What stays open

The [shipped notice reconciliation](measurements/temurin-shipped-notices-2026-12-07.json)
(SHA-256 `45f0929dd0123e0113e7faedf6f3e74fcf7b9e4b4685e552dc3626bb6e072360`) joins each signed archive's full retained
notice inventory to the pinned source and Temurin build recipe.

- Temurin 8u504 gives seven physical notice files across the JDK and its
  bundled JRE.
- Each Temurin 25.0.4+7 Alpine archive gives 50 physical notice files and 205
  notice symlinks. Each link resolves within that archive to a matched
  regular notice file. All notice and link rows agree across both platforms.
- The root `NOTICE` of all three archives matches `sbin/NOTICE.template` in
  the build recipe. The original `sbin/build.sh` copies it to the JDK root.
  The separately counted `release` member carries build and source metadata.

The original build child edges remain open, including boot JDKs, compilers,
generator JDKs and external JARs. Source-only and child-component notice
obligations still follow their own input edges. For R-JV1, the published
Scala JAR manifests identify Temurin 8u472. The scala-asm producer JDK
identity remains inferred.

## Running it

```sh
python3 -I scripts/producer-qualification/temurin-attestation.py check-record \
  scripts/producer-qualification/temurin-publisher-attestation.v1.json --repository .
```

`check-record` is data-only and runs in ordinary validation through
`test/temurin-attestation.test.ts`. The test file also runs the synthetic
controls in `test/temurin-attestation-cases.py` and independently checks the
shipped-notice inventory against the committed publisher record. It compares
each physical notice's size and hash, checks every notice link's resolution and
accounts for the `release` member separately.

`acquire` and `verify` require `--operator-trust-execution` and exit 2 without
it. `acquire` downloads the key, archives, signatures, metadata, SBOMs and image
layers. `verify` runs `gpgv` and reads every archive and layer as a stream.
Nothing is extracted to disk and no `java` or project code runs; `gpgv` is the
only program run, and it is not a sandbox.

The verifier loads the OpenPGP, tar and layer helpers from
[dotnet-sdk10-attestation.py](../scripts/producer-qualification/dotnet-sdk10-attestation.py).
The record binds that helper by SHA-256 as well as its own verifier, so a
change to either needs a regenerated record. `verify` hashes the verifier and
helper that actually ran. Before any other work, it refuses to continue unless
they equal the copies in the repository named by `--repository`.
