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
the source package, the notices of every authenticated archive, every gcc-12
file reached by a recipe-invoked compiler driver, and every gcc-12 file a
traced consumer run opened are all verified. The record still lists
unresolved inputs (`check-record` reports how many), so `a04Closed` is
`false`. Its A02 dependency is derived from the A02 row of the closure plan's
ordered work ledger, which lists A02 as Closed, and `check-record --repository`
refuses a record whose A02 state differs from that row.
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
   the authenticated `InRelease` `SHA256` list. The indexes, archives and
   source files are fetched from `deb.debian.org`. If one is no longer served there,
   `acquire` falls back to the same path in the snapshot.debian.org archive at
   `20260711T103542Z`, where the pinned `InRelease` was first seen. Bytes from
   either place must match the same signed pin, and a mismatch is refused
   rather than retried elsewhere. A transfer that fails, including a body
   shorter than its declared length, moves on to the snapshot. The record names the archive URL and, as
   `acquiredFrom`, which of the two was requested. Redirects are followed, so
   that is not necessarily the host that served the bytes. `check-record`
   accepts only these two places.
3. **Archives.** Each `.deb` must match its signed `Packages` stanza: package,
   version, architecture, filename, size and SHA-256. Its control file must
   agree with the stanza. A stanza is hashed as its bytes plus one newline,
   which reproduces the existing `packageRecordSha256` pins. The `.dsc` is
   authenticated through the signed `Sources` stanza, not its developer
   signature. The `orig` and `debian` tarballs must match the `.dsc` checksums
   before any member is read.
4. **Consumers.** The exported image layers are verified from the manifest
   digest through the config to each layer `diff_id`, then merged with whiteouts
   applied. A whiteout or opaque marker hides only entries of lower layers,
   wherever it sits in its layer tar. Ownership comes from `/var/lib/dpkg/status` and `info/*.list`, read
   as data. Each layer is streamed to a scratch file rather than held in
   memory. An entry point counts as executed only when a recipe invokes it.
   Tools a profile merely hashes or lists, such as the Node profile's `cc1`,
   `cc1plus`, `collect2`, `as` and `ld` pins, are resolved and recorded as
   candidates without creating a consumer edge. Each executed entry point is
   resolved through its symlinks, and its loader and `DT_NEEDED` closure,
   including the library symlinks on the way, are read from the ELF files.
   Each loaded library records the path it was looked up at. Each
   gcc-12-owned file is compared with its member in the authenticated `.deb`.
   The 17 gcc-12 packages installed in the image are pinned as an inventory. For
   each, the archive members and the dpkg list must agree in both directions,
   and every regular file and symlink is compared.
   The only absent paths are those removed by the slim base image's
   `path-exclude` rules. The text of that dpkg configuration is recorded, so
   the rules can be derived again.
5. **Notices.** For each package, `copyright` is read from its archive, following
   `/usr/share/doc/<package>` links to `gcc-12-base`, whose archive is
   authenticated the same way. From the source, the record takes
   `debian/copyright` and `debian/copyright.in`. It also takes every file named
   `COPYING*`, `COPYRIGHT*`, `LICENSE*`, `LICENCE*` or `NOTICE*`, at any depth,
   in the nested gcc, newlib and gm2 tarballs of the `orig` archive. That is 48
   upstream files, including `COPYING.RUNTIME`, `COPYING3`,
   `libsanitizer/LICENSE.TXT`, `libffi/LICENSE` and
   `libstdc++-v3/include/pstl/LICENSE.txt`. License text inside source file
   headers is not reconciled with them, and that gap is an unresolved input.
   Notice texts are recorded by size and hash. The verifier pins, for each of
   the gcc, newlib and gm2 tarballs, its hash, its notice file names and a hash
   over their sizes and hashes.

## Trust boundary

`acquire` and `verify` run only as explicit operator steps with
`--operator-trust-execution`. Project data and MCP tool arguments cannot grant
this. The only program run inside a container is `/usr/bin/gpgv` from the
pinned image, with network none, a read-only root and read-only inputs. That
container is not a sandbox. No package is installed, no maintainer script
runs, and no GCC or project code executes. Ownership is derived without running
the image.

`check-record` is data-only and runs in ordinary validation. It re-checks:

- stanza hashes and fields, and the index lines and URLs;
- the key identities and subkey relations, and the image identity;
- the source checksums, the notice link chains and the byte-match outcomes;
- the package inventory against the pinned image and transaction lists, with
  each package's role and outcomes.

It reconciles the fixed consumer list and its references with the entry points,
consumed files, child edges and unresolved inputs. That covers file identities,
owners and link targets, in both directions. It also checks that:

- each entry point and each loaded library resolves through its own recorded
  symlink hops to the file it names, without passing over a symlink the record
  states elsewhere. A library is looked up in the first system directory where
  the recorded links and files show it;
- every observation of one executable, executed or candidate, states the same
  identity, owner and loader closure;
- entry-point owners match the consumed file or child edge by package, source
  and version, and one installed package has one source identity;
- each executed driver's closure includes the loader and `libc.so.6` from
  glibc;
- every package row is a `gcc-12` 12.2.0-14+deb12u1 `amd64` binary;
- each transaction package's consumer edges are the consumers whose
  transaction installs it;
- the source notices match the per-component manifest;
- every claimed absence is a canonical path excluded by rules derived again
  from the recorded dpkg configuration text, whose files and hashes are pinned
  in the verifier;
- notices are reported verified only while no notice or package-selection gap
  is open.

It derives the closure flag from the result.

With `--repository`, it also binds the record to the pins it reuses:

- the C producer catalog and its captured notices;
- the image manifest layers and the config's ordered `diff_id`s;
- the independently retained bookworm Packages binding;
- each glibc consumer's transaction, against that consumer's own C producer
  profile and the catalog's image;
- the Node profile tool hashes, including `as`, `ld` and the loader. They must
  match the image files that the record's entry points and loaded libraries
  resolve to;
- each referenced consumer and child producer record's identity fields, such as
  its profile, image, source package and version. A child producer record must
  name the source and version of the package that owns the edge.

The repository verifier must match the running verifier. Newly generated
records use that verifier's identity, and `verify` runs the same repository
check before it writes. The exact historical snapshot retains its original
verifier identity.

No independent copy of the Sources binding exists in the repository. Without
the InRelease, ordinary validation can check that binding only for internal
consistency. `--in-release FILE` re-derives both index bindings from the
hash-pinned InRelease itself.

```sh
python3 -I scripts/producer-qualification/gcc12-attestation.py acquire --operator-trust-execution --image-archive IMAGE.tar --output NEW_DIRECTORY
python3 -I scripts/producer-qualification/gcc12-attestation.py verify --operator-trust-execution --image-archive IMAGE.tar --downloads NEW_DIRECTORY --scratch NEW_SCRATCH --record NEW_RECORD.json --repository .
python3 -I scripts/producer-qualification/gcc12-attestation.py check-record scripts/producer-qualification/gcc12-publisher-attestation.v1.json --repository . [--in-release NEW_DIRECTORY/InRelease]
```

`IMAGE.tar` is `docker save` of the pinned image by digest.

## Selection and edges

- **Selected packages** own a file a consumer executed or opened. The record
  lists, per package, each consumed file and the consumers that consumed it:
  - `gcc-12` (the driver and the `gcc-12` link): Node (default `gcc` lookup),
    Go C-root (`CC=gcc`, and traced) and OCaml/Fiat (`gcc --version`). The Go
    trace adds `collect2` and `liblto_plugin.so`.
  - `g++-12` (the driver and the `g++-12` link): Node (default `g++` lookup).
  - `cpp-12` (`cc1`), `libgcc-12-dev` (`crtbeginS.o`, `crtendS.o`,
    `libgcc.a`, `libgcc_s.so` and the GCC headers `cc1` read) and
    `libgcc-s1` (`libgcc_s.so.1`): Go C-root, from its trace.

  Each consumed file is byte-identical to its archive member; a traced one was
  also hashed in the consumer's container to the same bytes.

- **Child edges** for other producers: the `gcc` and `g++` links
  (`gcc-defaults`), the loader and `libc` (`glibc` 2.36-9+deb12u13), the
  unowned `/lib` and `/lib64` merged-usr aliases, and every file of another
  package that the toolchain opened or executed in a traced run: `as` and
  `ld` (binutils), the startup objects and libraries `ld` opened, the C
  library and kernel headers `cc1` read, and the libraries of `cc1` and `ld`.
  A04 does not compare these files with their archives; each edge records
  that this belongs to its own producer. The glibc edge binds to the
  glibc-u13 producer record by source and version only.
- **Candidates only:**
  - The Node profile's and the Go worker's inventories of `cc1`, `cc1plus`,
    `collect2`, `as` and `ld`. The Node tool pins for these five, and for the
    loader, match these image files. For Go, the trace records which of them
    ran: `cc1` and `collect2` as consumed files, `as` and `ld` as child edges.
  - The web-tree-sitter build's `cc`, which resolves through
    `/etc/alternatives/cc` to the gcc-12 driver.

  An inventory creates no consumer edge; only a recipe-invoked entry point or
  a trace does.

- **Source-built inputs** of the OCaml/Fiat consumer (`/work/install/bin/ocamlc`,
  `ocamlopt`, `/work/gmp-install/lib`) are bound to their own follow-up records.

## Consumer tracing

The unresolved consumer inputs need an observation of what each consumer's
original build ran and read. A compiler flag such as `-H` or `-MD` would
change the recipe, so the observation is made from outside the build:
[consumer-trace.py](../scripts/producer-qualification/consumer-trace.py)
runs [consumer-trace.bt](../scripts/producer-qualification/consumer-trace.bt)
with the runner host's own `bpftrace` (Ubuntu 26.04 package), as root on the
host. No build container gets a new argument, mount, capability, environment
variable or file, and no process in it is ptraced.

- **Scope.** Processes in cgroups created after attachment under a path
  containing `docker`, that is, every container started while the observer
  runs. Opens are taken where `security_file_open` permits them. That covers
  ordinary opens, the kernel's open of an executable and of its ELF
  interpreter, and opens made by `ld.so`. A row is a permitted open, not
  proof that a byte was read, so a consumption set built from it can only
  over-include. Only files on overlay filesystems (the container root) whose
  resolved container-relative path starts with `/usr/` are recorded. Package
  files outside `/usr`, such as configuration under `/etc`, are not
  observed, so a missing row is evidence of non-use only for a `/usr` path.
  Build trees, bind mounts, `/tmp` and pseudo filesystems are out of scope.
  Paths are the kernel's `d_path` of the opened file, so symlinks are already
  resolved. Each distinct opened inode is kept, so a path that a package
  transaction replaces during the build appears once per version.
  Successful execs are recorded with the name they were invoked by.
- **Attribution.** Each open records the opener's executable by device and
  inode, and each exec-open records the path of the executable it opened, so
  a header is attributed to `cc1` and `crtbeginS.o` to `ld`, not to the
  container as a whole. Whether a file was opened for reading, writing or
  execution is kept separately.
- **Content.** Every file opened with read access or for execution is hashed
  once per container and inode, at the first open the kernel reports,
  through that container's `/proc/PID/root`, walking every component without
  following a symlink, and only when the file reached is the device and
  inode the kernel reported. If the opening process is gone, the other
  processes in its cgroup are tried; a file still unreachable is recorded as
  unavailable with the reason, and is retried only if a later open of the
  same inode produces a new kernel key. It is never hashed from elsewhere.
  An inode the same container also opened for writing is flagged, because
  its bytes may have changed after the hash.
- **Completeness.** The kernel prints each distinct key once and reports the
  distinct counts when the observer stops. The trace is complete only when
  those counts equal the distinct events received, bpftrace attached all five
  probes and exited cleanly, every container Docker reported as started has
  a traced cgroup, and there were no lost events, helper errors, unparsed
  lines, in-scope opens whose path the kernel could not resolve (bpftrace
  reports these as `d_path` helper errors), names that
  may have been cut at 511 bytes, or exceeded limits. A key printed twice by
  two CPUs at once is kept once. Docker rows already written when the
  observer is stopped are drained before the footer. `summarize` reconciles the
  observer and kernel counts with the retained events. It checks the exit
  code, kernel end marker, unresolved paths, error counters, truncation,
  hash results and Docker starts even when the footer declares success.
  An unavailable hash leaves that inode's content unverified. A discarded
  duplicate notification can occur in a complete capture.
- **Control.** Before the consumer's native step, a control container from
  the pinned image runs `/usr/bin/cat /usr/lib/os-release /etc/debian_version`.
  The image must be this record's pinned image. The trace must show `cat`
  executed, the ELF interpreter opened for execution and `libc.so.6` read by
  `cat`, with the loader and libc hashes pinned in this record, and must not
  show `/etc/debian_version`.

The traced carriers are
[consumer-trace-go-bootstrap.yml](../.github/workflows/consumer-trace-go-bootstrap.yml),
[consumer-trace-glibc-u13.yml](../.github/workflows/consumer-trace-glibc-u13.yml)
and
[consumer-trace-glibc-u14.yml](../.github/workflows/consumer-trace-glibc-u14.yml).

Retain both the u14 trace ZIP and the original build ZIP from the same GitHub
run and attempt. The original build export expires after one day. Run the
[data-only u14 intake](../scripts/producer-qualification/consumer-trace-original-build.py)
with the untouched trace ZIP, the artifact listing and the
original build ZIP. Use `gh run view RUN --repo stsepelin/checktrail --json
databaseId,url,attempt,event,headSha,headBranch,workflowName,status,conclusion,jobs`
for `--run` and `gh api repos/stsepelin/checktrail/actions/runs/RUN` for
`--run-api`. For `--repository` use a clean worktree checked out at the run's
exact SHA, and provide the workflow file at that head. `--help` lists the required paths. The intake
checks both transport identities and original repository ownership before
replaying the inner C build export. It joins the native build container from
the C receipt to the trace's container name and cgroups, and checks both
observer source blobs against the Git objects at the run head.

For private replay, retain
`trace.zip`, `original.zip`, `run.json`, `run-api.json` and `artifacts.json`
in the same directory. For a rerun, save the metadata for the exact attempt
using `gh run view --attempt N` and the Actions `runs/RUN/attempts/N` endpoint.
Pass that directory as `--u14-intake` to the GCC verifier. If the record lives
at a later revision, pass the clean checkout of the run head as `--u14-source`.
Run the verifier from its own revision. The capture workflow, observer and BPF
program are checked against the Git objects from the capture head. This
includes the observer shipped at `ea901cb1`.
The u14 carrier provisions the Linux/amd64 Engine from the SHA-256-pinned
Docker CE 28.0.4 Noble package before attaching the observer on Ubuntu 26.04.
Docker's signed Noble index supplies that exact package. The stock CLI and
containerd stay installed. The temporary daemon uses the system socket, a fresh
overlay2 data root and separate containerd namespaces. Setup checks the live
server build, Engine component and builtin seccomp metadata. The native
controller repeats its original runtime checks and syscall probes. After the
uploads, cleanup checks the restored stock daemon identity and version.
The older workflow at `ea901cb1` remains eligible for offline replay under
its original step contract.

Private verification
replays both ZIPs, requires successful calibration before the native step, and
compares the rebuilt observation with the submitted one. Public
`check-record --repository` reports the private check as unavailable until
the corresponding bundle is supplied.

The original command receipt proves that `dpkg-buildpackage -b -us -uc --jobs=4`
succeeded. The installed manifest is checked against the GCC transaction pins.
The trace identifies permitted opens, executions and package-manager writes
in that container. A u14 row sets `containerTraceComplete` only when the
bound container opened an authenticated GCC member and its member
observations passed the size, digest and write checks. An empty cgroup,
an unrelated process or a package-manager write alone supplies no member-use
evidence. Dependency setup runs there before the original command.
The observer deduplicates events across both phases and records no command
ancestry, read completion, linker selection or symlink traversal. The record
retains these container observations and leaves command-specific consumption
and package exclusions open.

Each runs its original carrier's steps unchanged, timeouts included, and a
test compares the two step lists. The observer steps add 13 declared
minutes, so a carrier that used every declared minute would reach the
360-minute job limit first. These are trace runs, not budget measurements;
the original runs took 23 minutes (Go C-root) and 59 minutes (u13 GLIBC).
[consumer-trace-calibration.yml](../.github/workflows/consumer-trace-calibration.yml)
runs only the observer and the control container, with no compiler.

The u14 carrier prepares the original glibc build and retains its trace and
producer archive. Qualifying that trace for the attestation requires binding
the observer and recipe inputs to the retained run. Package selection also
needs evidence for any relevant symlink hops beyond the traced regular files.

The [u14 receipt and signed-package reconciliation](measurements/gcc12-glibc-u14-reconciliation-2026-12-10.md)
records which native jobs and trace archives were available, which package
members and original notices replayed, and what still requires a u14 observation.

`summarize` reduces a finished trace to one set per container: the programs
it executed, the `/usr` files it opened with read access or for execution,
each with its inode, openers and hash, and the paths it opened only for
writing.

### Binding traced runs into this record

`consumer-trace.py bind` turns a downloaded trace artifact into a public
observation under `docs/measurements/consumer-trace-*/observation.json`. It
derives the summary and the control result again from the raw `trace.jsonl`
and refuses an artifact whose uploaded summary, footer or control differs.
It records the run, the job's steps, the workflow file's hash at the run's
head, and the hashes of the artifact zip and of the raw trace. The raw trace
and the carrier's own artifact are retained outside Git.

A rerun keeps its run ID and head, and GitHub's artifact record names no
attempt, so `bind` ties the artifact to the attempt whose metadata it was
given in two ways. The artifact name must be the one the trace workflow
uploads for that run and attempt (`consumer-trace-NAME-RUN-ATTEMPT`, after
the workflow file `consumer-trace-NAME.yml`). And GitHub's upload time must
fall within that attempt's job. Attempt 1's artifact therefore cannot be
bound to attempt 2's job and steps.

The workflow file's hash is that of the file at the run's exact head, read
from the repository's Git objects (`--repository`, with `git cat-file`; no
hook, filter, replacement or fetch runs). `bind` refuses a `--workflow-at-head`
copy that differs from it. It records the raw objects from the head commit
through each tree to the file's blob (`workflowFileObjectsAtRun`). Each object
must hash to the ID its parent names, starting from the head SHA itself, and
each path component must be a directory entry and the file a regular one.
`verify` and `check-record` check that chain and the recorded hash again, so
they need no repository that holds the run's head, and a shallow checkout is
enough.

`verify --consumer-trace CONSUMER=OBSERVATION` maps each observation to this
record:

- An observation counts only when it comes from that consumer's own trace
  workflow and job, its native step succeeded, its trace and summary are
  complete, and a GCC 12 program executed outside the control container.
  `bind` also requires the artifact zip whose hash it records to hold the
  bytes it read. An observation whose recorded workflow hash is not that of
  the file the chain from its run head proves is refused.
- Every authenticated archive records its regular member files
  (`memberFiles`), with each member's physical path in the image (for
  example `/lib32/...` resolves to `/usr/lib32/...`) and its size and hash.
  The verifier pins a hash of each package's listing
  (`MEMBER_LISTING_SHA256`, generated by `verify --print-member-listings`),
  so a record cannot drop a member to hide an open.
- A consumer's filesystem is the image's gcc-12 packages plus that
  consumer's transaction packages. In the legacy carriers, every opened or executed file of the
  traced run, in every container except the observer's control container,
  that is a member file of a package in that filesystem becomes a consumed
  file of that consumer (`traced-opened` or `traced-executed`). Directory
  opens are not consumed files.
- A traced member must have been hashed in the consumer's container, to the
  authenticated member's size and hash, and must not have a possibly
  truncated path. The only write-capable open of the same inode in that
  container may be dpkg's own, extracting the member to `PATH.dpkg-new`
  before renaming it; any other is a problem, because the kernel prints a
  repeated write by the same program once and its timing is not known.
  Each problem is an unresolved `traced-content:` input. A transaction
  member, which the image does not hold, is compared through its observed
  hash.
- A file of another source package that a GCC 12 program opened or
  executed in the traced run, such as `as`, `ld`, the loader, the C library
  headers `cc1` read, or `cc1`'s own libraries, becomes a child edge for its
  own producer. One that the image package database does not own, because
  the consumer transaction installed it, is an unresolved `traced-owner:`
  input. A child file whose traced bytes differ from its owner's image file
  is an unresolved `traced-child-content:` input. So is one whose inode the
  consumer also opened for writing in that container, other than dpkg
  extracting it to `PATH.dpkg-new`: the trace hashes an inode when a program
  first opens it, so bytes read after a write are not hashed, and the child
  then has no established bytes.
- A trace that counts and has no problem resolves the consumer's header,
  linker, driver and executed-compiler inputs. It does not resolve an
  installed transaction manifest, which a trace of opened files cannot
  reconstruct.
- Each package records the traces that count, of consumers whose filesystem
  holds it, that opened none of its files (`tracedNotOpenedBy`). A package
  leaves the unresolved list only by being selected; exclusion needs every
  consumer whose filesystem holds it to have such a trace.

`check-record` reconciles traced files with consumed files, use kinds and
member files, and traced child files with child edges, in both directions.
It refuses a resolution that the trace's completeness, native step,
executions or problems do not support, and recomputes `tracedNotOpenedBy`.
With `--repository` it reads each bound observation, checks its hash, and
derives the traced consumption again from the observation and the recorded
member files.

A trace shows the file the kernel opened, after every symlink was resolved,
so it does not show which symlinks were traversed on the way. The invoked
names it does show are kept (`tracedExecutions`); for example the Go C-root
build invoked the driver both as `/usr/bin/gcc` and as `/usr/bin/cc`, which
reaches it through `/etc/alternatives/cc`.

## What stays unresolved

The Go C-root build is traced: its headers, linker inputs and driver
subprograms are resolved by its bound observation. It invoked the driver
also as `/usr/bin/cc`, through `/etc/alternatives/cc`, a chain no entry point
records, so that invocation stays an unresolved input.

The u13 GLIBC build is not traced yet. Two attempts of its trace run
(47264742844, attempts 1 and 2 on 2026-12-04) stopped in the original
carrier's input preparation, before any build: the binutils input download
from `snapshot.debian.org` was cut off mid-transfer on the hosted runner
(`TypeError: terminated`), and the carrier refuses an incomplete batch. The
observer's traces of both attempts are complete but cover only preparation
containers, and a trace counts only with a successful native step, so none
is bound.

The other consumers have no trace yet, and their gaps stand:

- **Node:** no retained record of the headers read, the objects linked or
  the programs the drivers ran; its profile only hashes some of them.
- **binutils, glibc-u14 and glibc-u13 builds:** the executed compiler itself
  is not named. These builds run `debian/rules`, and the logs are retained
  only as hashes. Their installed transaction manifests are retained only as
  hashes, which a trace of opened files does not replace.
- **OCaml/Fiat:** only its `gcc --version` preflight is named.
- **web-tree-sitter host build:** cargo's linker choice is not recorded, so
  `cc` stays a candidate. The `/usr/local` overlay is retained only as a
  manifest hash.

A gcc-12 package that no consumer is known to have used stays an unresolved
input until every consumer whose filesystem holds it has a trace that counts
(`tracedNotOpenedBy` lists the traced consumers that opened none of its
files). The image packages are in every consumer's filesystem; the 22
multilib packages of the glibc transaction are in both glibc builds'. So is
the reconciliation of source notices with license headers.

Closing A04 needs a trace, or equivalent retained evidence, of every
remaining consumer's original build.
