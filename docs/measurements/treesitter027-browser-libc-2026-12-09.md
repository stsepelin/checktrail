# Emscripten libc in the Tree-sitter 0.27.0 browser outputs

The accepted Tree-sitter run built release and debug WebAssembly modules. Both contain source-identifiable data from Emscripten's musl. The native CLI embeds the entire release module once. The dated `browserLibc20261209` record contains the input and output digests, byte offsets, debug source paths and original notice texts. Its source is run 48322679372, attempt 1, at Checktrail commit `7d8a15d286cd1a9095a2fdf319b0cf5f86653100`. [Hosted run](https://github.com/stsepelin/checktrail/actions/runs/48322679372) · [Machine-readable join](artifact-identities-2026-10-21/wasm-toolchain.json) · [Direct Tree-sitter notices](treesitter027-direct-notices-2026-12-09.md)

| Affected output                                   |    Bytes | SHA-256                                                            | Evidence of inclusion                                                                                                                                                                                                                                                 |
| ------------------------------------------------- | -------: | ------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `lib/binding_web/web-tree-sitter.wasm`            |   209613 | `c03bccdc3b448a32848f5ae327e209c982bbb0840d43eec8bc2d5759544a1ed3` | The data section contains the entire musl `alpha.h` and `punct.h` tables. The module exports `iswalpha` and `iswpunct`.                                                                                                                                               |
| `lib/binding_web/debug/web-tree-sitter.wasm`      |   844827 | `4addf98814d6b2da04ca59d5adfc097b7dde0dd6af85d92a38a58e2e486d80fc` | The same two complete tables occur in the data section. DWARF also identifies 53 libc or allocator compilation units with in-bounds code ranges, including both table consumers and `dlmalloc.c`. Eleven further units are named without an observed live code range. |
| `target/aarch64-apple-darwin/release/tree-sitter` | 22119888 | `c69de5a5f433c5423bcf20a0b2793db3c44d48df6d58cf70d4876dad3e95583e` | At byte 11967030 the CLI contains one complete, byte-identical release module. Its browser libc association follows that copy.                                                                                                                                        |

Across the twelve captured outputs the complete debug module occurs only in its standalone file. The only other output containing either complete module is the CLI. This byte comparison covers whole modules. The direct A11 record covers Tree-sitter's own generated wasm-stdlib and links within the native outputs.

## SDK and cache evidence

The curator acquired Tree-sitter `6070dbfefd326bd735e5683eb128cc1b57dad0c0`, emsdk `389a68bc35dcff7ebae4614e1615099dafda00d1` and the generation-pinned macOS ARM64 `wasm-binaries-arm64.tar.xz` from emscripten-releases `b412b6307e541b93dd93f01b61181e15c17302ec`. The latter was 295804600 bytes, SHA-256 `1669390cc812bdebc234f3ce7e5c2f90076e5b6ca52a0822be52d5638b15a380`. The installed SDK's revision and version files identify Emscripten `09f52557f0d48b65b8c724853ed8f4e8bf80e669`, version 4.0.15. All 1667 regular files in its installed `system/lib/libc/` inventory match the retained source tarball by relative path, byte count and SHA-256. The tarball digest is `f34167d75a3ae556d0a8cf4803c4e78c347e6f39d3afcc93cb201201afa3e2e3`. Its musl version file reads `1.2.5`. The replay also matches the installed allocator source, emcc driver, linker driver, system-library builder, license and authors file. [Exact Emscripten source](https://github.com/emscripten-core/emscripten/tree/09f52557f0d48b65b8c724853ed8f4e8bf80e669)

The four successful upstream browser phases share their working directory, installed SDK and cache. The release and debug CommonJS phase logs show compilation of 1046 inputs each for the PIC archives `libc.a` and `libc-debug.a` and two inputs each for `libdlmalloc.a` and `libdlmalloc-debug.a`. For both logged allocator variants, the installed system-library builder selects exactly `system/lib/dlmalloc.c` and `system/lib/libc/sbrk.c`. Their retained notices consequently apply at the allocator archive input stage in both modes. [Allocator source selection](https://github.com/emscripten-core/emscripten/blob/09f52557f0d48b65b8c724853ed8f4e8bf80e669/tools/system_libs.py#L1783-L1790)

The subsequent release and debug ESM phases ran the corresponding builds against that cache and wrote the selected Wasm files. Their logs contain no regeneration of these archives. The run did not retain the cache archive bytes, an extracted-member list or a release link map. It establishes archive generation and the observed contributions above. It leaves the complete release object and header attribution open, including release allocator attribution. This record supplies no independent build of the prebuilt SDK.

## Four headers observed in the debug module

The replay joins each live compilation unit's `DW_AT_stmt_list` to its own line table. It resolves file and directory indices and counts rows with a positive-width address interval starting inside a live unit range. End-of-sequence markers supply no instructions. Addresses below are relative to the Wasm code section. The indexed debug output retains each first interval and containing range, plus a digest of every selected row.

| Line-table path                                    | Compilation unit | Rows | First address | Source line |
| -------------------------------------------------- | ---------------- | ---: | ------------: | ----------: |
| `system/lib/libc/musl/src/stdio/putc.h`            | `fputc.c`        |   31 |     `0x46676` |          18 |
| `system/lib/libc/musl/src/internal/pthread_impl.h` | `fputc.c`        |    3 |     `0x467b5` |         222 |
| `system/lib/libc/musl/include/math.h`              | `vfprintf.c`     |    2 |     `0x48f2f` |          65 |
| `EM_CACHE/sysroot/include/atomic_arch.h`           | `fputc.c`        |    5 |     `0x4677f` |          54 |

For the three source-tree paths, the installed file at each resolved path matches the corresponding member of the pinned Emscripten source archive by size and SHA-256. These files fall under the existing musl notice association. For `atomic_arch.h`, the observed path belongs to the build's writable Emscripten cache. The frozen SDK seed at `upstream/emscripten/cache/sysroot/include/atomic_arch.h` independently matches the upstream `system/lib/libc/musl/arch/emscripten/atomic_arch.h` (2,547 bytes, SHA-256 `8d580c6a437be6e55d7481bae8cbeca0405da95a9ed31037c4f2e6ca380458d9`). The controller copied the seed cache before building. The capture has no compile-time digest for the writable copy, so its upstream identity remains unresolved. [Original cache copy](https://github.com/stsepelin/checktrail/blob/7d8a15d286cd1a9095a2fdf319b0cf5f86653100/.github/treesitter027-producer/native-controller.py#L169-L180)

These observations apply to the standalone debug Wasm. Header coverage for the release Wasm and its embedded CLI copy, and a complete list of headers for either build, remain open.

## Original texts and their scope

- Both Wasm files and the CLI's embedded copy use the installed Emscripten musl tables. The exact upstream `system/lib/libc/musl/COPYRIGHT` is byte-identical to the already retained composite musl notice, SHA-256 `f9bc4423732350eb0b3f7ed7e91d530298476f8fec0c6c427a1c04ade22655af`. The record reuses that file. [Original musl text](artifact-identities-2026-10-21/tree-sitter-conditional-musl-LICENSE.txt)
- The SDK-level sources are accompanied by the complete Emscripten `LICENSE` (MIT and University of Illinois/NCSA alternatives) and its referenced `AUTHORS`. The record retains both byte-for-byte, including the complete scope wording.
- In the debug module, compilation units with observed code ranges identify `emscripten_get_heap_size.c`, `emscripten_syscall_stubs.c`, `sbrk.c` and `wasi-helpers.c`. The record retains their original notice comments. The live `system/lib/dlmalloc.c` compilation unit joins the debug module to Doug Lea's original public-domain/CC0 dedication in that file. An allocator export alone cannot identify its implementation in the release module or CLI.
- The named debug units and complete source matches leave possible further header and transitive contributions open. Full release and debug per-object and included-header evidence would be needed for exhaustive attribution. Other toolchain libraries, independent producer qualification and broader A12 notice closure remain open.

## Offline replay

Set `RECEIVED` to the authenticated local recovery directory containing `RECOVERY.json` and `capture/`, and `EMSCRIPTEN_SOURCE_TAR_GZ` to the original source archive at the digest above. Use LLVM's `llvm-dwarfdump` or Apple's `dwarfdump` for the debug compilation-unit evidence. The verifier validates the original capture index and producer observation before deriving the association. It compares all selected notice bytes to their sources. The public audit checks the indexed association and original texts using the packaged helper and needs neither private input.

```sh
python3 -I -S -B scripts/producer-qualification/treesitter027-browser-libc.py \
  "$RECEIVED" "$EMSCRIPTEN_SOURCE_TAR_GZ"
node scripts/audit-selected-artifact-evidence.mjs .
node --test dist/test/artifact-evidence.test.js
python3 -I -S -B test/treesitter027-browser-header-cases.py
```

The same audit can run from an offline installed package with the path to the checkout as its argument. Its refusal controls change and reindex the SDK, selected output, embedding, notice and release-map claim, and remove the association. The private capture and original A11 observation remain bound to the producer head above.
