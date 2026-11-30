# GCC 12 publisher attestation (A04)

This is the evidence collection for work package A04 of the
[Gate A closure plan](GATE-A-CLOSURE-PLAN.md): it treats Debian bookworm's GCC
12 (`gcc-12` 12.2.0-14+deb12u1) as a publisher-attested producer. It follows the
"GCC 12 selection for A04" rule proposed in pull request #223, which was not yet
merged when this record was made. The record is
[gcc12-publisher-attestation.v1.json](../scripts/producer-qualification/gcc12-publisher-attestation.v1.json)
and the verifier is
[gcc12-attestation.py](../scripts/producer-qualification/gcc12-attestation.py).

**Outcome: A04 stays open.** The signed indexes, the archive key identities,
the source package, the notices of every authenticated archive, and every
consumed file the retained records name are all verified. The record still
lists 59 unresolved inputs, and A02 is still open, so `a04Closed` is `false`.
`classification: "publisher-attested"` names the path this producer is on.
`classificationAttained` equals `a04Closed`, so the attestation is not yet
attained. The record claims no source build, reproduction or historical byte
equality, and `gateAComplete` is `false`.

## Method

1. **Signed release.** The bookworm `InRelease` already pinned by the binutils
   and C producer records (151075 bytes, `77737fa4…`, dated 11 July 2026) is
   checked by the pinned image's own `gpgv` against the image's
   `debian-archive-keyring.gpg` (55918 bytes, `506b815c…`). The exact
   signatures are asserted, not just recorded:

   | Signing key                                | Primary key                                | Key                                         |
   | ------------------------------------------ | ------------------------------------------ | ------------------------------------------- |
   | `4CB50190207B4758A3F73A796ED0E7B82643E131` | `B8B80B5B623EAB6AD8775C45B7C5D7D6350947F8` | Archive Automatic Signing Key (12/bookworm) |
   | `B8E5F13176D2A7A75220028078DBA3BC47EF2265` | `04B54C3CDCA79751B16BC6B5225629DF75B188BD` | Archive Automatic Signing Key (13/trixie)   |
   | `4D64FEC119C2029067D6E791F8D2585B8783D481` | same                                       | Stable Release Key (12/bookworm)            |

   The subkey-to-primary relations and user IDs are also read from the keyring
   as OpenPGP packet data. A copy with `Origin: Debian` changed to
   `Origin: Xebian` must be refused by `gpgv` itself, with exit 1 and a `BADSIG`
   status. A container failure does not count. The unchanged file must then
   verify again.

2. **Indexes.** `main/binary-amd64/Packages.xz` and `main/source/Sources.xz` are
   fetched by hash. Both the compressed and decompressed forms must appear in
   the authenticated `InRelease` `SHA256` list.
3. **Archives.** Each `.deb` must match its signed `Packages` stanza: package,
   version, architecture, filename, size and SHA-256. Its control file must
   agree with the stanza. A stanza is hashed as its bytes plus one newline,
   which reproduces the existing `packageRecordSha256` pins. The `.dsc` is
   authenticated through the signed `Sources` stanza, not its developer
   signature. The `orig` and `debian` tarballs must match the `.dsc` checksums
   before any member is read.
4. **Consumers.** The exported image layers are verified from the manifest
   digest through the config to each layer `diff_id`, then merged with whiteouts
   applied. Ownership comes from `/var/lib/dpkg/status` and `info/*.list`, read
   as data. Each named entry point is resolved through its symlinks. Its loader
   and `DT_NEEDED` closure, including the library symlinks on the way, are read
   from the ELF files. Each gcc-12-owned file is compared with its member in the
   authenticated `.deb`. For each of the 17 gcc-12 packages installed in the
   image, the archive members and the dpkg list must agree in both directions,
   and every regular file and symlink is compared.
   The only absent paths are those removed by the slim base image's
   `path-exclude` rules, and that dpkg configuration is recorded.
5. **Notices.** For each package, `copyright` is read from its archive, following
   `/usr/share/doc/<package>` links to `gcc-12-base`, whose archive is
   authenticated the same way. From the source, the record takes
   `debian/copyright`, `debian/copyright.in` and every top-level upstream `COPYING*` file from the
   nested tarballs in the `orig` archive. These include `COPYING.RUNTIME` and
   `COPYING3`. Notice texts are recorded by size and hash.

## Trust boundary

`acquire` and `verify` run only as explicit operator steps with
`--operator-trust-execution`. Project data and MCP tool arguments cannot grant
this. The only program run inside a container is `/usr/bin/gpgv` from the
pinned image, with network none, a read-only root and read-only inputs. That
container is not a sandbox. No package is installed, no maintainer script
runs, and no GCC or project code executes. Ownership is derived without running
the image.

`check-record` is data-only and runs in ordinary validation. It re-checks stanza
hashes and fields, the index lines and URLs, the key identities and subkey
relations, the image identity, the source checksums, the notice link chains and
the byte-match outcomes. It reconciles the fixed consumer list with its entry
points, consumed files, child edges and unresolved inputs in both directions,
and derives the closure flag from them. With `--repository`, it also binds the
record to the pins it reuses: the C producer catalog and its captured notices,
the image manifest layers, the glibc transaction, and the Node profile tool
hashes, which must match the consumed files. It refuses a record produced by a
different verifier revision.

```sh
python3 -I scripts/producer-qualification/gcc12-attestation.py acquire --operator-trust-execution --image-archive IMAGE.tar --output NEW_DIRECTORY
python3 -I scripts/producer-qualification/gcc12-attestation.py verify --operator-trust-execution --image-archive IMAGE.tar --downloads NEW_DIRECTORY --scratch NEW_SCRATCH --record NEW_RECORD.json --repository .
python3 -I scripts/producer-qualification/gcc12-attestation.py check-record scripts/producer-qualification/gcc12-publisher-attestation.v1.json --repository .
```

`IMAGE.tar` is `docker save` of the pinned image by digest.

## Selection and edges

- **Selected packages** (they own a consumed file): `gcc-12` (driver,
  `gcc-12` link, `collect2`), `cpp-12` (`cc1`) and `g++-12` (driver, `g++-12`
  link, `cc1plus`). Each consumed file is byte-identical to its archive member,
  and the five Node profile tool pins match the image. The consumer edges come
  from the Node, Go and OCaml/Fiat consumers.
- **Child edges** for other producers: the `gcc`/`g++` links (`gcc-defaults`),
  `as`/`ld` and their libraries (`binutils` 2.40-2), the loader, `libc` and
  `libm` (`glibc` 2.36-9+deb12u13), and `isl`, `mpclib3`, `mpfr4`, `gmp`,
  `zlib` and `libzstd`, with their library symlinks. The unowned `/lib` and
  `/lib64` merged-usr aliases are also recorded. Binding to the binutils and
  glibc-u13 producer records is by source and version only.
- **Candidate only:** the web-tree-sitter build's `cc` lookup is resolved
  through `/etc/alternatives/cc` to the gcc-12 driver. It creates no consumer
  edge, because no retained record observed which linker cargo ran.
- **Source-built inputs** of the OCaml/Fiat consumer (`/work/install/bin/ocamlc`,
  `ocamlopt`, `/work/gmp-install/lib`) are bound to their own follow-up records.

## What stays unresolved

No retained record establishes the GCC headers any consumer read, or the
startup objects and libraries any linker selected. No record lists driver
subprograms beyond the named tools, such as `lto-wrapper` or
`liblto_plugin.so`. The gaps per consumer:

- **binutils, glibc and glibc-u13 builds:** the executed compiler itself is not
  named. These builds run `debian/rules`, and the logs are retained only as
  hashes.
- **OCaml/Fiat:** only its `gcc --version` preflight is named.
- **web-tree-sitter host build:** cargo's linker choice is not recorded, so
  `cc` stays a candidate. The `/usr/local` overlay is retained only as a
  manifest hash.

Thirteen installed gcc-12 packages are authenticated and fully compared but not
consumed according to any record, among them `libgcc-12-dev`, `libstdc++-12-dev`,
`libgcc-s1` and `libstdc++6`. So are the 22 multilib packages of the glibc
transaction. Each is listed as unresolved rather than dropped. Closing A04
needs retained per-consumer evidence of headers read and objects linked, for
example dependency files or linker traces. A02 must also close.
