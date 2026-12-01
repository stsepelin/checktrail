# Independent evaluation setup acceptance

The `independent-evaluation-protocol` profile exercises a connected operator
pipeline with original synthetic declarations, source, captures, judgments,
common-defect mappings and usage observations. It validates protocol handling
and receipt reconciliation. Actual review-host independence, label authority,
configuration authenticity, billing and review quality require later evidence.

The library exposes bounded protocol/capture/metering inspection, private
physical artifact storage, capture sealing, anonymous judgment packets,
independent mapping and paired scoring. Operator scripts accept bounded input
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
