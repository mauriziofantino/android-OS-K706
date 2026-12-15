# Firmware inventory · private artifacts, public findings

## V3 / preservation

All 47 top-level images matched both manifest columns and sizes: 45 named GPT partitions and two hardware boot images. The two hardware boot images match. Both U-Boot copies match. Both GPT headers and arrays passed CRC and mirror, range, overlap, name and size checks. The 46th named partition, userdata, was intentionally not acquired. No RPMB contents were acquired or synthesized. This is not an all-state clone or a validated restore.

The historical 5,368-entry checksum list verifies 5,367 files in place. The Android OTA is absent from its old archive path but byte-identical under development history 2026. No file was moved back. The initial and subsequent V3, test and pre-existing development file checks include sizes, times and hashes. No modem edits.

## Original platform and update comparison

Android 10, SDK 29, build QF001.20261016.192119, fingerprint `ROCO/K706/K706:10/QP1A.190711.020/55446:user/release-keys`, declared patch 2020-06-05. Stock ABIs arm64-v8a, armeabi-v7a and armeabi. Android build time is not patch currency. Linux 4.14.133 raw ARM64 Image. Boot and recovery are Android v2, 2048-byte pages, same reported kernel length 18,546,700, individual gzip ramdisks and 162,219-byte DTBs. Boot CPIO: 12 entries. Recovery CPIO: 432. Recovery has a 2,876-byte overlay image. Physical DTBO table has one entry. Sources stay read-only.

Historical OTA comparison: all 16 compared destinations are exact or complete-prefix matches (4 exact, 12 prefix). The 2023 archive contains SPL; 2026 omits it. Main VBMeta and OTA certificates match. The user reports supported official downgrades, not unsigned-image acceptance. DHTB/boot history and AVB text in the pre-existing development directories are preserved.

Historical AVB report: 8 distinct public key fingerprints, inspected rollback values zero; 10 of 11 tested images passed. **l_modem.img** has a valid embedded VBMeta signature but a descriptor/payload hash disagreement. This is independent of backup SHA-256 integrity. Do not repair, normalize, repack or deploy it. Runtime advertises green, locked and AVB version 1.1; the main VBMeta header requires 1.0. Distinguish libavb versioning from legacy Android Verified Boot branding. No proof of installability. SELinux was owner-reported permissive; competing boot flags do not verify live enforcement.

## Extraction evidence

Local/Firmware.zip is an immutable local ZIP64 container of stored members. `report.json` holds member SHA-256 digests, CPIO offsets, LP maps, slot and transfer counts. Verified both LP geometry blocks, SHA-256 of headers and tables, slot backups, ranges and non-overlap. The two slots are different. Only slot 0 gives the complete 2026 resize geometry; slot 1 is not used or treated as 2023. `socko` and `odmko` are physical ext4 images, not members of super. `odmko` is not a full-block payload of these OTAs. The regular-file inventory finds no module there.

Full v4 block OTA processing only: Brotli-decompress in transfer order; reject patch operations, incomplete streams, bad bounds and overlap. One sidecar byte per 4 KiB block: 0 undefined, 1 new, 2 explicitly zero, 3 erased. Erased/undefined are represented by zeros in reconstructed files but excluded from defined equality. No mismatch in a changed 2023 payload is automatically corruption.

|OTA|Image|Defined same|Defined different|No RAW block|Erased|RAW-only blocks|
|---|---|---:|---:|---:|---:|---:|
|2026|product|296288|0|0|0|0|
|2026|vendor|76372|0|0|0|0|
|2026|system|672030|0|0|1003|0|
|2026|socko|14515|0|0|4685|0|
|2023|product|416|282905|0|0|12967|
|2023|vendor|22|76350|25190|0|0|
|2023|system|979|585953|0|730|85371|
|2023|socko|2146|12634|0|4420|0|

**2026: 1,059,205 defined blocks match; 5,688 erased blocks are not part of this claim.** 2023 was compared by logical offsets only. No assumed identity of the devices over time.

|Private member|SHA-256|
|---|---|
|`raw/product.img`|`116cd600146a3c2aa7899c2cf5a12eaf196ee5e8ccdfdd772fa82e577ae3225b`|
|`raw/vendor.img`|`af96d05f970f128886a833d05dfe7baaf541ae301a519c9373c915bfe6cbb15b`|
|`raw/system.img`|`3afb64602b138885989e223e67fb89c43dd7f58e28df4960e85595f7b5cedb8d`|
|`raw/socko.img`|`d88fb35c4717a6a472a2135374ca75895e04e4612d24499ccc8ffe0781fcb994`|
|`raw/odmko.img`|`4ba3761dd4bf6136470edf88bc98c09d9b6ddb07a56a37dbeed947369ec51ee6`|
|`2026/product.img`|`116cd600146a3c2aa7899c2cf5a12eaf196ee5e8ccdfdd772fa82e577ae3225b`|
|`2026/vendor.img`|`af96d05f970f128886a833d05dfe7baaf541ae301a519c9373c915bfe6cbb15b`|
|`2026/system.img`|`3afb64602b138885989e223e67fb89c43dd7f58e28df4960e85595f7b5cedb8d`|
|`2026/socko.img`|`d88fb35c4717a6a472a2135374ca75895e04e4612d24499ccc8ffe0781fcb994`|
|`2023/product.img`|`648ae51d4903490369ccd01efe5ea0d9cbc594256bcd4c8cc4aed7cce7e03d71`|
|`2023/vendor.img`|`8110ea3d1f8af243122a3b51faa88bbb1580b35a492bb5137f4b4981f21421ee`|
|`2023/system.img`|`da0a73a25b83409c200eb38f43892da98770d331cc07520471ca88d25eeb4d24`|
|`2023/socko.img`|`e30f931f67cb7464ae6eca06aecb55cd6aa927a4209eb7931ba78cf51545e3ea`|

## Private software catalog

Static extent walk: 6,335 paths across the five installed images; 210 unique APK package names, including 37 QF-named files, 17 kernel modules, 2,629 ELF paths. ELF class 32: 1,155 including 1,149 ARM; class 64: 1,474 including 1,472 AArch64. 1,077 ELF shared-library filenames at 32 bits and 1,057 at 64 bits. No parser exceptions in the completed catalog. 62 XML HAL declarations across scopes (56 explicitly HIDL), 188 init service declarations from 129 files; not proof of running endpoints. Prior vendor-only totals (48 declarations, 94 init services, 680 vendor ELF) have a different scope. No live Binder list or general ioctl inventory.

Local/Inventory.zip contains `catalog.json`: paths, modes, regular-file hashes, APK manifests, native names, ELF DT_NEEDED, init service lines, HAL descriptors, module metadata, selected device path references. Private ABI classification covers 2,839 ELF/APK rows under Session.zip → prior. A filename match is not symbol resolution: hidden APIs, ELF namespaces, Binder versioning, signatures, file-context policy, SELinux and ioctl compatibility remain to test. The input includes policy and permission files and boot init metadata, not a live effective policy.

For diagnostics use `getfile(key,catalog)` in Scripts/inventory.py to read a named regular file from the stored image into memory and verify its hash. No mount, extraction into system paths or OEM binary execution. Excluded from Git: all proprietary material and the local archive indexes.
