# SDK producer source metadata

The operator-only preparation modules under `scripts/producer-qualification/`
retain public upstream metadata as inert bytes. They do not initialize an AI
client, run a project, evaluate upstream Python or JavaScript, import a DEPS file,
run Git hooks, install packages, or reproduce a producer build.

`emsdk-producer-metadata.v1.json` enumerates the permitted fixed source revisions,
exact HTTPS roles, limits, selected local archive members and references to
previously retained original artifacts. `validateCatalog` verifies the complete
catalog value before copying it; a later helper or source URL requires a new
reviewed catalog revision. The original-artifact references are expected
identities, not evidence that this collector rehashed those files or closed their
signer and producer-build chains.

The HTTPS transport is dormant on import and construction. The collector requires
an explicit transport function; its synthetic tests inject responses without
sockets. Operator review of the catalog and invocation is required before a live
transport is called. The direct adapter uses an isolated HTTPS agent, an empty
proxy environment, explicit bundled certificate authorities and TLS verification.
It sends no authentication headers, follows no redirects, and performs no retry.
The global and request deadlines, stream and disk limits, private output ownership,
exclusive file creation and no-overwrite manifest publication are enforced during
collection. Failed responses and incomplete receipts remain separate from admitted
source bytes. Crossing a bound fails preparation; it does not produce passing
evidence.

A Gitiles commit response names its tree, and the collector recomputes that tree
from every observed entry before admitting a selected blob by its Git object
hash. The commit response remains a publication claim: the raw commit object,
commit signature, real checkout, index and history have not been verified. The
complete selected LICENSE blob is retained without rewriting. For an admitted
Binaryen `.gitmodules` blob, a bounded passive parser binds each exact root
Gitlink path and recorded commit to its declared canonical HTTPS repository URL.
The association retains the Git blob identity and a SHA-256 digest of the original
configuration bytes. It does not resolve Git URL rewriting or authorize a fetch.

The parser accepts quoted submodule headers, explicit assignments, plain or
wholly quoted single-line values, LF/CRLF and comments. Duplicate sections, keys
or paths, overlapping paths, malformed mappings, unsupported URL forms and
foreign/include sections fail preparation. Other submodule settings remain inert
strings. No Git configuration, interpolation or update command runs.

Nested declarations are retained only beneath an admitted root directory entry.
They remain unverified with no recorded nested commit; a parent tree identity
cannot supply it. Complete nested-source, notice and producer-build closure remain
open. An optional `.gitmodules` file is considered absent only when the admitted
root tree does not declare it; absence leaves root URL bindings unverified.
Synthetic tests cover the parser and collector. The
[December 7 evidence record](measurements/emsdk4015-source-metadata-2026-12-07.json)
records the actual frozen-role collection, Emscripten source metadata and exact
nested Binaryen Gitlink bindings. Original build and complete notice
qualification remain open.

A separate passive nested-binding checker accepts the original admitted
`.gitmodules` bytes, the expected root tree identity and bounded raw child-tree
responses. It recomputes every Git tree and joins each child to its exact admitted
parent directory entry before reading a final Gitlink commit. Supplied responses
must be proper ancestors of declared modules; duplicate, disconnected, foreign or
mismatched trees fail qualification. Missing unsupplied trees retain explicit
unverified declarations and their expected next tree identity. A known parent
with an absent or wrong-type final entry is a mismatch.

The sibling
[Binaryen submodule metadata catalog](../scripts/producer-qualification/emsdk-binaryen-submodule-metadata.v1.json)
selects only `third_party`, `test` and `test/spec` at the same fixed source commit.
It preserves the original catalog as a separate prerequisite; it does not expand
that catalog's request roles. Operator review remains required before acquiring
these additional metadata responses. Tree-byte digests, parent identities and
final commit associations are retained separately. URL bindings are complete
only for a nonempty declaration set with every association verified. Submodule
source bodies, original notices, raw commit authentication and producer-build
closure remain unqualified.

When an explicit local archive input is supplied, the reader checks the original
compressed archive size and SHA-256 before reading selected Emscripten metadata.
It validates tar checksums, paths, types, PAX overrides, member counts, inflated
bytes and deadlines. It retains the selected original bytes and LICENSE without
extracting archive members or following links. The archive and physical output
verification share a bounded file reader: capped chunks consume at most the
expected byte count plus one overflow sentinel, with deadline checks during reads
and stable file identity checks before acceptance. Missing, duplicate, linked,
growing, truncated or oversized files fail preparation. Supplying no archive
leaves that collection step explicitly incomplete.

The V8 clang updater and its actual helper closure must be resolved from admitted
fixed DEPS and tree metadata. The historical depot_tools revision, real Git
history and original tagged-DEPS transition are unresolved. The original native,
cross compilation, test and publisher recipes require separate preparation and
qualification. A source metadata manifest closes none of those build obligations
and never declares Gate A complete.
