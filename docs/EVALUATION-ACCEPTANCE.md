# Independent evaluation setup acceptance

The `independent-evaluation-protocol` profile exercises a connected operator
pipeline with original synthetic declarations, source, captures, judgments,
common-defect mappings and usage observations. It validates protocol handling
and receipt reconciliation. Actual review-host independence, label authority,
configuration authenticity, billing and review quality require later evidence.

The library exposes bounded protocol/capture/metering inspection, private
physical artifact storage, capture sealing, anonymous judgment packets,
independent mapping and paired scoring. Judging preparation lists judge IDs,
and each matching packet lists its reviews, sorted by those salted IDs rather
than by case, repetition or role. Without the private book salt a position
reveals none of them; scoring recovers roles from the private judging book.
Judging books record this as `packetOrder: "keyed-id-v1"`; matching and scoring
refuse a book without it, whose IDs may have been listed in role order.
A judge packet holds one review; delivering each packet to a separate judge
session is the operator's responsibility. Operator scripts accept bounded input
through stdin. Private identities and configuration bytes remain in operator
storage; public protocol declarations retain opaque identities and digests.
The comparison baseline is plain Codex/Claude review with repository instructions.

## Declared thresholds

Paired scoring also applies the protocol's `scoring.thresholds`
(`declared-threshold-noninferiority-v1`). The pure assessor reads no artifacts.
It refuses a protocol without every declared threshold, and refuses thresholds
whose protocol digest differs from the supplied scored-protocol digest. Sealed
scoring takes that digest from the frozen judging book, so thresholds changed
after scoring cannot be applied there. A standalone caller supplies the digest
itself; the paired summaries' own digest does not cover thresholds. Each paired
summary must carry the digest of the multi-claim protocol derived from the
declaration: the selected trials, their clusters, seed, purpose, resample count
and confidence level. A summary whose repeated fractions, paired differences and
interval states disagree is refused, as is a non-boolean binding-completeness
flag. The assessor trusts the remaining summary counters and the comparison
roles. Sealed scoring produces both summaries from retained inputs it has just
recomputed; summaries assembled elsewhere carry no such guarantee.

Each comparison (baseline and reference, each against the verifier) returns
`pass`, `fail` or `inconclusive` with its reasons and every criterion:

- Minimum supported-claim precision and material-defect recall, and maximum
  valid and near-miss false-alarm rates, apply to the verifier's point estimate.
  No per-arm confidence bound is computed for these.
- Recall and precision non-inferiority use the paired verifier-minus-comparator
  interval. The lower bound of the two-sided interval at the declared confidence
  level is a one-sided bound at `(1 + confidenceLevel) / 2`. The criterion passes
  when that lower bound is at or above `-margin` and fails only when the whole
  interval lies below `-margin`. An interval spanning `-margin` is inconclusive.
  An interval straddling zero inside the margin passes non-inferiority; it does
  not show superiority.
- Thresholds are inclusive: a minimum means at least and a maximum means at
  most, so an interval bound exactly at the margin passes. A value within `1e-9`
  of a threshold counts as at it, absorbing binary rounding such as `49/50 - 1`
  evaluating to `-0.020000000000000018`.

A comparison is inconclusive, whatever its other criteria say, when scoring
bindings are incomplete, its clusters fall below `minimumClusters`, or either
arm's completed coverage is below `minimumCompletedCoverage` or unknown. With
those satisfied, any failing criterion makes the comparison fail. Otherwise an
undefined point, an unavailable or degenerate interval, or an interval spanning
the margin makes it inconclusive; only then does it pass. The verdict describes
the supplied, unverified labels and judgments: `qualityAssessed`,
`labelsVerified` and `claimTruthVerified` stay `false`. Thresholds apply to the
pooled cohort; no severity strata or weights are applied.

The whole synthetic profile covers broken, repaired and valid adjacent programs,
prerequisite refusal, source freshness, empty evidence, privacy and lifecycle
controls. Source and fresh offline installation each require every callback to
pass without skips. The installed harness and external MCP test client remain
outside the production installation. Compiled engine, harness, runtime, package
and lock bindings accompany the observation. Missing, duplicated, skipped,
changed or foreign receipts fail admission.

Runtime admission also pins the acceptance test file before and after execution
and reconciles each required case with its passed terminal event, file identity
and sequence. Matching callback names and totals alone cannot admit a foreign
file ledger. Source and installed receipts use the same validator. The hosted
core lanes run the evaluation cohort once per selected slot; the separate
consumer-only Windows lane does not duplicate it.

Run the synthetic source profile after building:

```sh
node scripts/verify-required-native-tests.mjs independent-evaluation-protocol
```

`verify-evaluation-runtime.mjs SLOT` binds source and installed execution to a
selected runtime. Hosted Tasks jobs and the pinned native ARM64 controller are
wired to collect those receipts. Windows additionally requires literal private
ACL batch controls; the production batch inspector reads permissions without
repairing them. Changed source/runtime combinations require their own observation.

[The development observation](measurements/evaluation-protocol-development-2026-10-29.json)
records complete source and installed synthetic cohorts on the current Mac.
Its runtime slot is unselected.

[The historical selected-runtime observation](measurements/evaluation-runtime-2026-11-10.json)
reconciles all eight recorded slots at `c28083a`. It retains its original source
and engine identity. The [main-source observation](measurements/evaluation-runtime-2026-11-16.json)
separately revalidates the same nine source and nine fresh offline installed
callbacks per slot at `6809bf39c3aba1f1b582742c741051667461754e` in run
`43635572499`. The recorded source, compiled engine, selected harness inputs,
acceptance-file identity, installed package and runtime bindings match the
original strict validators. Changed-record controls on every slot reject skipped
or missing cases, foreign file identity, runtime substitution and engine
substitution.

The original receipts come from job-log JSON; the consumer-specific ZIP upload
does not include this separate cohort. The ordinary Windows core lane supplies
its cohort; the consumer-only Windows lane supplies no evaluation acceptance.
These observations qualify their recorded sources only. They do not rebind a
private prospective policy to a different implementation. Public synthetic
fixtures are inspected development material and cannot become held-out cases
through renaming. No model or field trial ran.

The prerequisite callback also exercises the operator-only
[configuration-byte inspector](EVALUATION-CONFIGURATION.md) against explicit
synthetic configuration/procedure files, and refuses a changed baseline. The
same callback runs from source and a fresh offline installed package. This
checks file-byte binding. Prospective configuration/procedure policy selection
is privately frozen; effective authenticated host behavior and case-specific
experiment admission remain separate. Full upstream artifact/build/license
closure and Gate A remain open.

## Operator scripts

The protocol, capture, metering, judging and matching scripts are repository
setup tooling. They import the built `dist/src`, so run them from a checkout
after `npm run build`. They are not in the published package, the installed CLI
or the MCP tool catalogue, and an MCP argument cannot select their inputs. None
starts a model, review host or project command.

Steps that take input read strict UTF-8 JSON from stdin, bounded to 1 MiB for
the protocol check and 4 MiB otherwise. Each writes one JSON line to stdout.
Exit 0 means success and that the completeness flags named below hold, 2 means
valid but incomplete input whose report still prints, and 1 means invalid
arguments or input, an exceeded bound, a changed pinned digest or unavailable
private storage. On exit 1 stdout is empty and stderr is one fixed sentence
without input values, paths or identities. Reports carry digests, counts and
explicitly false unverified claims; the declaration and metadata checks also
list issue codes.

In protocol order:

1. `check-evaluation-protocol.mjs` checks the `{ protocol, cohort }` declaration
   and prints the `protocolSha256` that later steps pin.
2. The [configuration-byte and matched-pair checks](EVALUATION-CONFIGURATION.md)
   bind the declared configurations.
3. `initializeReviewEvaluationStorage(projectRoot, storageRoot)` creates the
   private storage directory. This and capture sealing are library calls
   without a script.
4. `evaluation-matching.mjs freeze` freezes the common-defect inventory
   before any capture is sealed.
5. Reviews run outside Checktrail. Judging can use only a review output that
   matches `reviewEvaluationReviewOutputSchema` (`independent-review-output-v1`)
   with citations present in the source; any other output becomes an invalid
   review without claims. `check-evaluation-metering.mjs` and
   `check-evaluation-captures.mjs` reconcile the declared metadata.
6. The operator places every capture record, attempt record, review output and
   retained stdout/stderr file in `STORE/blobs/SHA256.blob`.
   `sealReviewEvaluationCaptures` then retains those bytes and returns the
   `archiveSha256` used by judging. A missing file is recorded as missing in
   the write-once archive and cannot be added later; a digest alone does not
   mean `physicalArtifactsVerified` is true.
7. `evaluation-judgments.mjs` prepares, discloses, seals and replays judgments.
8. `evaluation-matching.mjs` prepares, discloses, seals and replays mappings,
   then scores.

### Declaration and metadata checks

```sh
node scripts/check-evaluation-protocol.mjs [--expected-protocol-sha256 HASH] < declaration.json
node scripts/check-evaluation-metering.mjs < metering-input.json
node scripts/check-evaluation-captures.mjs < capture-input.json
```

`check-evaluation-protocol.mjs` accepts no argument or exactly the pinned digest
option; stdin is `{ protocol, cohort }` up to 1 MiB with at most 256 cases. It
prints a projection of the declaration report with counts and issue codes; the
balanced schedule and case and cluster identifiers are omitted. Exit 0 requires
`declarationComplete`. A different pinned digest exits 1.

`check-evaluation-metering.mjs` takes no arguments. Stdin is `{ declaration,
expectedProtocolSha256, metering }` up to 4 MiB, with at most 1536 slots and
16 attempts per slot. Exit 0 requires `measurementAccountingComplete`. Output
aggregates statuses, measurement sources, totals and unknown values per role; it
omits case and session identifiers, attempt record hashes and the collector
configuration hash.

`check-evaluation-captures.mjs` takes no arguments. Stdin is the metering input
plus `captures`, up to 4 MiB. Exit 0 requires `captureInventoryComplete`,
`declaredOutputsComplete` and `measurementAccountingComplete`. It reads no
captured file, so `physicalArtifactsVerified` stays false. Output contains
counts per role and the metering report, without case identifiers, capture or
source archive hashes or session identifiers.

### Private storage

The judging and matching scripts take `COMMAND PROJECT STORE DIGEST`, where
`STORE` is an absolute directory outside `PROJECT`. On POSIX it must be an
operator-owned 0700 directory and every file read must be an operator-owned
0600 regular file with a single link that stays unchanged while it is read.
Windows requires a current private ACL observation. Inspection refuses wrong
permissions and does not repair them. Each step writes its record once,
including an incomplete `seal` that exits 2; a second `prepare`, `seal` or
`freeze` into the same directory exits 1. Response files are read from
`blobs/SHA256.blob`.

| Step                           | Record                       |
| ------------------------------ | ---------------------------- |
| `sealReviewEvaluationCaptures` | `captures.sealed.json`       |
| judgments `prepare`            | `judging.book.json`          |
| judgments `seal`               | `judgments.sealed.json`      |
| matching `freeze`              | `common-defects.frozen.json` |
| matching `prepare`             | `matching.book.json`         |
| matching `seal`                | `mappings.sealed.json`       |

`packet` is the only subcommand that prints source. It requires a literal final
`--allow-source`; without it the script exits 1 and prints nothing. Other
subcommands print digests, salted blind identifiers and counts, without source,
case identifiers, labels, citation quotes or the project and storage paths.

### Independent judgments

```sh
node scripts/evaluation-judgments.mjs prepare PROJECT STORE ARCHIVE_SHA256 < sources.json
node scripts/evaluation-judgments.mjs packet PROJECT STORE BOOK_SHA256 JUDGE_ID --allow-source
node scripts/evaluation-judgments.mjs seal PROJECT STORE BOOK_SHA256 < submissions.json
node scripts/evaluation-judgments.mjs inspect PROJECT STORE JUDGMENTS_SHA256
```

`prepare` reads the sealed capture archive and an array of up to 256
`{ caseId, base64 }` source packets, one per selected case, each hashing to the
case's declared content digest. It writes a book with a fresh salt and prints
`bookSha256` and one `judge-` identifier per case, repetition and role. The
identifiers are listed in assignment order, baseline, verifier and reference
for each repetition, so give a judge only its own packet, never this list.

`packet` prints one anonymous packet: the source, the retained claims without
probabilities, the review status, fixed instructions and `packetSha256`. It
omits role, case, repetition, labels, sessions and peer outputs.

`seal` reads up to 1536 `{ blindId, responseSha256 }` submissions, retains each
response file up to 1 MiB, and prints counts and `judgmentsSha256`. `inspect`
replays that archive from its retained bytes. Both exit 0 only when every
planned judgment is accepted, capture evidence is complete, no record is
foreign and no claim judgment is unresolved; otherwise 2. `prepare` and
`packet` exit 0 on success.

### Common-defect matching and scoring

```sh
node scripts/evaluation-matching.mjs freeze PROJECT STORE PROTOCOL_SHA256 < common-defects.json
node scripts/evaluation-matching.mjs prepare PROJECT STORE JUDGMENTS_SHA256 INVENTORY_SHA256
node scripts/evaluation-matching.mjs packet PROJECT STORE BOOK_SHA256 MATCHING_ID --allow-source
node scripts/evaluation-matching.mjs seal PROJECT STORE BOOK_SHA256 < submissions.json
node scripts/evaluation-matching.mjs inspect PROJECT STORE MAPPINGS_SHA256
node scripts/evaluation-matching.mjs score PROJECT STORE MAPPINGS_SHA256
```

`freeze` takes exactly `{ declaration, inventory }`. The declaration must be
complete under the pinned digest and the inventory must cover exactly the
selected cases, with defects for each defect label and none otherwise. It
refuses once `captures.sealed.json` exists; that ordering is a local file
check, not verified chronology. It prints `inventorySha256` and case and defect
counts.

`prepare` binds the sealed judgments and frozen inventory and prints
`bookSha256` with one `matching-` identifier per selected case. `packet` prints
that case's source, label and defect inventory and every review's retained
claims by `judge-` identifier, without a role field or probabilities. Reviews
are listed in assignment order, baseline, verifier and reference for each
repetition, so their position reveals the role; the matching packet is not
role-blind.

`seal` reads up to 512 submissions and prints counts and `mappingsSha256`;
`inspect` replays it. Both exit 0 only when every mapping is accepted with no
foreign record and the judgments are resolved; otherwise 2. `score` prints
descriptive baseline-versus-verifier and reference-versus-verifier summaries
without per-trial input. It exits 0 only when `scoringBindingsComplete` holds,
meaning resolved judgments, complete mappings and no unresolved label. It
reports `measurementAccountingComplete` without using it for the exit code.
`freeze`, `prepare` and `packet` exit 0 on success.

### Installed acceptance harness

`verify-evaluation-protocol-package.mjs` belongs to acceptance, not to a live
evaluation. It packs the checkout with `npm pack --offline --ignore-scripts`,
installs the tarball into a fresh temporary consumer offline without lifecycle
scripts, and runs one required profile from `scripts/required-native-tests.json`
in a harness outside the installed package, whose `dist/src` links to the
installed engine. Every listed case must pass once without skips. Harness
inputs, compiled engine and Node executable digests must not change. It uses
only repository fixtures, reads no operator storage and removes its temporary
directory.

| Option        | Profile                            |
| ------------- | ---------------------------------- |
| none          | `evaluation-protocol-declarations` |
| `--metering`  | `evaluation-protocol-metering`     |
| `--captures`  | `evaluation-capture-declarations`  |
| `--artifacts` | `evaluation-physical-captures`     |
| `--judging`   | `evaluation-independent-judging`   |
| `--matching`  | `evaluation-common-matching`       |
| `--whole`     | `independent-evaluation-protocol`  |

The manifest defines each profile's cases. The harness requires a build,
installed development dependencies and an npm cache holding the production
dependencies in the lockfile, because the consumer install runs offline. Exit 0
prints one receipt with the profile, runtime, tarball, harness, compiled engine
and production lock digests, the test ledger and false Gate A and inference
claims. Any other argument, failed installation or failed check exits 1 with an
unfiltered npm error or assertion on stderr; there is no exit 2. The protocol,
capture, artifact, judging, matching and whole-profile source tests call it,
and the full CI lane runs `--metering`. When the runtime verifier
`verify-evaluation-runtime.mjs` runs, `--whole` also records installed runtime
evidence.
