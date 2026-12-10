# Debian GCC 12 inputs for glibc 2.36-9+deb12u14

On 2026-12-10 the u14 consumer remained unresolved at PR #273 revision
`33ef9b41a456bfffb8f330d6a74f3a7bc9d10106`. The available evidence authenticates
the package and source bytes below. It contains no u14 run with both a native
receipt and a complete calibrated consumer trace.

## Original runs and retained archives

| Profile    | Run / attempt                                                                                        | Source head                                | Evidence                                                                                                                                                        |
| ---------- | ---------------------------------------------------------------------------------------------------- | ------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| u14 native | [41169132895 / 1](https://github.com/stsepelin/checktrail/actions/runs/41169132895/job/124443077308) | `0ef52d40d40a4bcbb8437538ecf1aa9c0467686e` | Native observation, independent replay and upload succeeded. The job had no consumer trace step. The run's artifact listing returned zero entries.              |
| u14 native | [41164549295 / 1](https://github.com/stsepelin/checktrail/actions/runs/41164549295/job/124429191937) | `4fa62f60ec15f8943e4b7c97ba496c4b834033e4` | Native observation and independent replay failed. The artifact listing returned zero entries.                                                                   |
| u14 native | [41152407382 / 1](https://github.com/stsepelin/checktrail/actions/runs/41152407382/job/124391682275) | `05182dca303e4fc94bd021e39014f1ae54fe73df` | Native observation and independent replay failed. The artifact listing returned zero entries.                                                                   |
| u13 trace  | [47264742844 / 1 and 2](https://github.com/stsepelin/checktrail/actions/runs/47264742844)            | `206f814f663e48e02f180c46f6f356eeeceebd8f` | Each attempt retained a distinct trace and native diagnostic archive. Both skipped calibration and native observation, and failed native replay.                |
| u13 trace  | [47809418955 / 1](https://github.com/stsepelin/checktrail/actions/runs/47809418955/job/146595682792) | `a6313d31093601fc46b3488d627cc0dde790da25` | Calibration and native observation were skipped. Native replay failed. Both original upload digests matched the locally retained archives.                      |
| u13 native | [44013052436 / 1](https://github.com/stsepelin/checktrail/actions/runs/44013052436/job/133804370001) | `fe6461e3da07959bc040dba14134dc102885a0ef` | Successful original u13 build on a different run and head from every retained trace above.                                                                      |
| Go C-root  | [47259205887 / 1](https://github.com/stsepelin/checktrail/actions/runs/47259205887/job/144794182998) | `206f814f663e48e02f180c46f6f356eeeceebd8f` | Both archive digests matched. The Go receipt records a completed build at this head. Replaying calibration, footer and raw trace reproduced the Go observation. |

The Actions inventory from December 1 through inspection contained no run of
`consumer-trace-glibc-u14.yml`. The u14 workflow was added December 7. The
three runs listed on the PR branch used `ci.yml`. The local u14 transport and PR
verification bundles contained integration checks and CI records. The A04
custody inventory, u14 worktrees and local scratch inventory yielded no original
u14 trace ZIP or native build ZIP.

For the three u13 trace attempts, the raw rows reproduced each uploaded summary
and complete footer. Each trace ZIP lacked the calibration receipt, and each
inner native ZIP lacked `result/receipt.json`. The Go trace's 14 GCC member
observations matched their authenticated package members. They describe the Go
build alone. The custody replay records both ZIP digests, raw trace digest,
attempt and head for each of the four pairs.

## Signed package and member joins

Host `gpgv` verified the three expected signing fingerprints on the pinned
Bookworm `InRelease`, SHA-256
`77737fa4b34f2693e982cc9ee35736816c35a7778fc2d326cc1bbf5b301fe1aa`.
Changing one byte of the signed origin produced `BADSIG`. Restoring it
reproduced the verified cleartext. Both compressed and uncompressed Packages
and Sources indexes matched that signed cleartext.

For GCC `12.2.0-14+deb12u1` on amd64, the replay checked each archive's size,
SHA-256, control fields, and complete list of regular member paths, sizes and
hashes. The 39 filenames, sizes and hashes also matched the Debian GCC
`.buildinfo` output list, SHA-256
`776cf664f5bc85f8664ef9ee6433632d2d53214cb017134a09fd190ba8676917`.
The Packages index authenticates those archive identities. The buildinfo
signer's certificate remains unverified.

| Existing selection in the GCC record                 | Packages | Regular members checked |
| ---------------------------------------------------- | -------: | ----------------------: |
| Selected by existing consumer evidence               |        5 |                     195 |
| Image packages with unresolved consumption           |       11 |                     827 |
| Image package holding the shared notice              |        1 |                       4 |
| u14 transaction packages with unresolved consumption |       22 |                     126 |
| Total                                                |       39 |                   1,152 |

All 22 transaction package names, filenames, sizes, archive digests and signed
stanza hashes matched the u14 profile. The 32-bit and x32 `crtbegin.o` objects
illustrate why package presence alone leaves the selection open. The
`lib32gcc-12-dev` member was 1,720 bytes, SHA-256
`1c3d657d7e89ae8ad797e5e4ec8b39c34e59711689918f2bbf65f1214eabcf5c`.
The `libx32gcc-12-dev` member was 1,756 bytes, SHA-256
`71cd41b4057db103fc79d2e0aa2e8b0d2e6ed8815b43c8a8f93c54a2a7790e0e`.
The available receipts establish neither use nor exclusion of either object by
the u14 build.

## Original notices and recipe

The GCC Sources stanza authenticated the descriptor, which agreed with both
source archive hashes. Re-reading the archives reproduced the 50 recorded
source notices and the pinned GCC `debian/rules`. All 39 package documentation
paths resolved in the authenticated archives to the 68,194-byte
`gcc-12-base/copyright`, SHA-256
`da8191658b3452ce9caf31638ba61dab31a38c619fa39df119812e050f592fd3`.
The Debian GCC source archive's `debian/copyright` matched those bytes.

The signed Sources index also matched the u14 glibc descriptor, SHA-256
`cfe1f0b8dc1fa211ce5a45b3725cc38b29f88667f1140ebdca6de35cf9c6f1fd`.
The pinned developer keyring verified its signing fingerprint
`52BC8695BE34F90AD7D40CB81388C0F899E8336B`. Its checksums matched the
original and Debian source archives. Re-reading them reproduced the 48 files
listed under `originalProducerRules` and all five `capturedOriginalNotices`.
The original archive also contains `glibc-2.36/LICENSES`, 18,943 bytes,
SHA-256 `b33d0bd9f685b46853548814893a6135e74430d12f6d94ab3eba42fc591f83bc`.
It collects third-party copying notices and is additional to the five recorded
members. Their inclusion in any particular u14 build output remains open.

## Receipt required for admission

One authorized u14 observation must retain the original native ZIP and trace
ZIP from the same run, attempt and head. The carrier keeps the native upload
for one day and the trace for seven. Preserve the attempt's job steps, artifact
IDs and digests before expiry. Replay the native archive, verify the original
source, command and installed transaction, then bind the observer sources,
calibration, footer, summary, opens and executions to the native build
container. Resolve relevant symlink hops before excluding any package. The
historical native job, the signed package inventory and the other consumers'
traces leave these requirements open.

The local replay outputs `package-joins.json` and `receipt-joins.json` have
SHA-256 `d8f13425e3ff3e07fd8a368ab0fa5e32aa1de61c4ec083656466a1fb9553b2b2`
and `4b900adbb58208ca8e22fd435769ed7d72bdbde6295b7a945677d0168e799336`,
respectively. The original trace transports and detailed replay inputs remain
in operator custody.
