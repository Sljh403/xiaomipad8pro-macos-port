# NOTICE & Attributions

This repository contains adaptation scripts, incremental patches, configuration templates, build manifests, and documentation created for bringing up native macOS 27.3 (`26C62`) on Xiaomi Pad 8 Pro (`piano`).

No proprietary binaries, Apple macOS files, Qualcomm firmware blobs, raw boot/ESP images, or personal device backups are redistributed here.

## Upstream Projects Cited

1. **UniXNU-xiaomipad8pro**
   - Repository: https://github.com/lenzhang/UniXNU-xiaomipad8pro
   - Referenced commit: `db63836`
   - Usage: Base UniXNU board port, UEFI loader patches, kernel/prelink toolchain, and `piano` hardware documentation.

2. **onepluspad-2pro-macos**
   - Repository: https://github.com/yzddmr6/onepluspad-2pro-macos
   - Referenced commit: `f28ed30`
   - Usage: SM8750 driver/policy reference (`NativeGopDisplay`, `Sm8750Policy`, `ErhaiButtons`/`ErhaiBacklight` patterns). Root-cause analysis for the 5-second backlight hold (`native-gop-display-vbl=1`) referenced `NativeGopDisplay.cpp`, `GopRefresh.h`, and `SwapChainTimeline.h`.

3. **Project Silicium / Mu-Silicium**
   - Usage: EDK II UEFI firmware build environment for Qualcomm Snapdragon platforms (`Mu-Silicium-piano`).

All rights for upstream projects belong to their respective authors and remain under their original licenses.
