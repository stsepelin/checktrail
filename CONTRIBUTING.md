# Contributing

Read `docs/ARCHITECTURE.md` and `docs/LANGUAGES.md` before changing engine contracts.
Use Node 22+ and install the development and qualified fixture graphs:

```sh
npm ci --ignore-scripts
node scripts/prepare-javascript-tools.mjs
npm ci --prefix .checktrail/javascript-tools --ignore-scripts --no-audit --no-fund
node scripts/prepare-playwright-tools.mjs
npm ci --prefix .checktrail/playwright-tools --ignore-scripts --no-audit --no-fund
```

Preparation refuses to replace an existing fixture directory; keep these installs
separate from root development dependencies. See [native toolchain setup](docs/NATIVE-CI.md)
when intentionally changing a qualified graph.

Run `npm run check` and
`npm run format:check`; invoke the binaries in `node_modules/.bin` directly if a
package-manager wrapper cannot start. The local HTTPS distribution tests require
`openssl` to generate ephemeral test certificates. Report which native toolchains
were exercised. Run the corresponding [required native profile](docs/NATIVE-CI.md)
when its tools are prepared. Review the profile manifest when renaming or replacing
a required regression; skipped or missing native tests cannot satisfy CI.

Create test temporary directories with `temporaryDirectory(t, prefix)` from
`test/helpers.ts`. It removes the exact directory after every test outcome,
including a timeout, and at process exit. Scripts remove theirs in `finally`.
`npm test` runs the suite with its own private `TMPDIR`, fails when a
`checktrail-*` or `ct-*` entry is left there, and removes that directory even
when interrupted by SIGINT, SIGTERM or SIGHUP. `CHECKTRAIL_KEEP_TEST_TMPDIR=1`
keeps it and prints its path.

## Rules and adapters

Propose the failure mechanism, applicability and expected evidence before adding
a matcher. Include broken/fixed/near-miss fixtures. Check normalized identifiers,
boundary values and unsupported output. Never let parse failures fall back to pass.
Document tool versions and platform coverage. Do not infer semantic support from
a manifest or extension. Update the language matrix and implementation status.

Keep native commands as argument arrays and use the shared runner. Do not execute
repository code during discovery. Treat plugins as executable code, not passive
configuration. Preserve operator-controlled trust and output settings.
The executable extension protocol and original example are documented in
`docs/EXTERNAL-ADAPTERS.md`; bundled files require explicit digests and license
review. A protocol-conforming adapter still needs native regression evidence.

## Fixture processes

A test run that is interrupted cannot clean up the processes it started, and many
lifecycle fixtures deliberately escape into their own group or session. Every
fixture process must therefore end on its own, using `test/fixture-bounds.ts`:

- A holder expires (`nodeHolder()`, or a deadline in other languages) well after
  the product bound its test exercises. A bare `setInterval(()=>{},N)` is refused
  by `test/fixture-bounds.test.ts`.
- A writer stops after a lifetime and `FIXTURE_WRITE_LIMIT_BYTES`, and writes an
  exhausted marker when it ends by itself or its stream closes. A test that proves
  the product stops a runaway asserts that marker is absent, or asserts a signal,
  so a fixture that merely ran out of budget never reads as stopped.
- A loop without a condition fails the same guard until it is bounded or listed
  there with what ends it.
- A test that starts a detached or own-session child records it with
  `captureFixtureProcesses()` as soon as it observes it, and passes the result
  to `killFixtureProcesses()` in `finally` or `t.after()`. Captured processes are
  also reaped when the test process exits or receives SIGTERM, SIGINT or SIGHUP,
  and only while their PID still names the captured process.

There is no post-suite count of orphaned processes. Orphans reparent to PID 1 with
nothing tying them to the run that started them: products clear the environment of
the commands they run, so a per-run marker does not reach them, concurrent suites in
other worktrees on one machine start identical fixtures, and tool daemons (Gradle,
Kotlin, .NET build servers) legitimately outlive a suite. Such a census would fail
for reasons unrelated to the change under test. The self-bounding rule above is
what keeps an interrupted run from leaving a process behind for long.

## Public examples

Write small fictional examples from scratch. Do not copy private source and rename
identifiers. Do not submit credentials, internal hostnames, paths, incident reports,
customer data or proprietary repository snapshots. Verify fixture licensing and
provenance. Keep raw private test reports out of issues and pull requests.

## Scope and review

Separate behavior changes from dependency updates. Explain what a passing result
proves and what remains unverified. A test that merely matches the implementation
is insufficient: identify the regression it prevents. Changes to result semantics,
configuration schemas or protocol behavior require migration notes and tests.

The maintainer controls releases. Do not publish packages, register remote services
or create release tags as a side effect of development automation.
