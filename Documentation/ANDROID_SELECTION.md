# Android selection · ADR-02, W-06, W-10

**Selected development userspace:** AOSP Android 16 / API 36, standard ARM64 product with a narrow automotive service. Manifest branch `android16-qpr2-release` resolved to `ee1f70e8abb9a6ef756469c3bbdea490e0a656cd`; release-tag alternative `android-16.0.0_r4` resolved to `15128c9e27cfa599c48d294babd39286ee8f1426`. A manifest repository commit is not a resolved multi-repository source lock. Obtain all project revisions and tool prebuilds before a platform build; do not present an inferred lunch target as tested.

|Choice|Fit and decision|
|---|---|
|15 / API 35|6.6 ACK is a good experiment for the Yocto donor. Shorter runway and no evidence it restores a level-4 vendor stack. Use API 35 minimum for the portable module.|
|16 / API 36|Verified matching GKI branch, accessible manifest, relevant third-party userspace claims and close DDK leads. Preferred first port.|
|17 / API 37|Modern 6.18 path, longer support horizon; check product requirements, 32-bit dependencies, page size, FCM, vendor symbols and sustained memory/latency before migration.|
|AAOS|VHAL, car audio and vehicle policy helpful if genuine vehicle property mappings exist. Do not expose guessed properties as real vehicle data. Prefer standard AOSP initially; isolate an optional VHAL adapter.|

Inventory includes both 32- and 64-bit ELF. A 64-bit-only target is suitable for clean services, not proof of original app compatibility. Inventory bundled native ABIs, Binder descriptors, exported symbols, hidden APIs, VNDK namespaces, signatures, file contexts, policies and SELinux domains. Evaluate a multilib variant or replace essential 32-bit-only services. Enforce least privilege. Do not base production on permissive policy, broad device permissions or disabling verification. Do not confuse VINTF level 4 with a supported Android 16 vendor contract. Validate current FCM, stable AIDL interfaces, CTS/VTS and restart behavior.

## carOS as a reference, not a source base

Public project documentation describes an Android 16 TrebleDroid generic system on the original 4.14.133 kernel and vendor partition. Its published kernel-side repository mentions a separately built Mali r27p0 module. Earlier K706 evidence reports r21p0. This difference is a binary compatibility question, not permission to mix versions. Public specs advertise radio AM/FM/RDS and DAB+, audio, Bluetooth phone/music, GPS/A-GPS, steering controls, cameras and standby. The exact modifications to QF services, MCU transport, GPS/BT routing, graphics, audio policy, privileged libraries and legacy HAL shims are not established as reusable code. No carOS packages were installed or treated as licensed source. Transfer behavioral tests, not a retained 4.14 product strategy.

## Actual build boundary

`Scripts/android.py` compiles the portable Java module and memory test using the installed Studio JBR and Java 11 language target, checks the five frames, then uses D8 with API 35 stubs. The DEX is kept inside the private log. `Automotive/Android.bp` is a proposed non-installable library module for a later source tree; Soong and ART have not run. No Android guest, ADB, Android image, boot-complete or graphical session. The GKI PID 1 is a custom diagnostic, not Android init.

## Build environment / ADR-04

Detected Windows 11 Enterprise 64-bit build 26300, i7-1355U 10 cores/12 threads, 31.64 GiB physical memory. Roughly 5.22 GiB initially available, subsequently about 1 GiB. Initial C: free 227.6 GiB. RTX A500 Laptop GPU and Intel UHD reported. GPU telemetry denied; no elevation. PowerShell 5.1, CPython 3.11.9, Git 2.56.1, 7-Zip 26.06, Android emulator 37.3.10, SDK build tools 36.0.0, JBR 25.0.4.1. WSL 3.0.5, only stopped docker-desktop v2 registered. Docker CLI 29.10.1 could not reach the local Desktop engine pipe. Hypervisor reported present; VMHost query permission denied. A hypervisor can mask virtualization flags. No feature change, WSL install or VM provisioning. The SDK emulator frontend did not accept standalone `-machine`; portable QEMU used instead.

Use the existing PC for analysis and serial, emulator and regression work. Official AOSP guidance calls for at least 400 GB free and 64 GB RAM. This host falls below both, before extra output trees. Prefer a dedicated Linux x86-64 builder with 64+ GB RAM, 500–700 GB free SSD, supported Linux userspace and a separate runtime if needed. WSL2 or a Linux VM here would not add those resources. Remote work requires authorization; no original binaries, identifiers, calibration or extracted artifacts should leave the machine. Next choose a matching Cuttlefish ARM64 virtual vendor and module set, provision a clean product, fix manifest revisions and then verify image, release, Binder, graphics, storage, networking, audio and virtual-only debug link. No multi-gigabyte sync was started.


## Session 2 · W-09, W-10, W-23

The same Java codec now passes a controlled boot, version, volume and mute exchange on the host JVM with the original application in Unicorn. The second serial port of the diagnostic Linux guest was demonstrated independently. Neither result is a running Android framework.

First evaluate the official ARM64 Cuttlefish product `aosp_cf_arm64_only_phone` and its matching host package from the [same build](https://source.android.com/docs/devices/cuttlefish/get-started). The 4 KiB page profile here is a deliberate test choice. Check the actual build ID, API 36, image/host hashes, device and host architectures, boot and vendor ramdisks, VINTF and [GKI module compatibility](https://source.android.com/docs/devices/cuttlefish/kernel-dev). Do not assume the pinned diagnostic kernel is a replacement for the supplied kernel. A GSI by itself is not a virtual vendor implementation.

For the local preflight place an authorized `aosp_cf_arm64_only_phone-img-<build_id>.zip`, `cvd-host_package.tar.gz` and `provenance.json` in the excluded `Local/Cuttlefish` directory. The metadata must supply the matching decimal string fields `build_id` and `host_build_id`, `product`, integer `sdk` 36, integer `page_size` 4096, `host_arch` (`aarch64` or `x86_64`), and independently verified lowercase `device_sha256` and `host_sha256`. Structural checks alone return at most PARTIAL. The current measured result is BLOCKED, not a compatibility failure: the pair has not been staged.

A proposed dedicated builder profile is Linux x86-64 Ubuntu 24.04 LTS, 32 physical CPU cores, 128 GiB RAM and 1 TiB free local NVMe on a case-sensitive filesystem. Record the exact source manifest, Repo client revision, source-provided JDK/Clang and kernel Kleaf tools; do not substitute the Windows diagnostic toolchain. A builder is not an ARM64 KVM runtime. No server was provisioned or contacted for compilation.
