# NOTICE & Attributions

This repository contains adaptation scripts, incremental patches, configuration templates, build manifests, and documentation created for bringing up native macOS 27.3 (`26C62`) on Xiaomi Pad 8 Pro (`piano`).

No proprietary binaries, Apple macOS files, Qualcomm firmware blobs, sensor calibration packs, raw boot/ESP images, or personal device backups are redistributed here.

## Upstream Projects Cited

1. **UniXNU-xiaomipad8pro**
   - Repository: https://github.com/lenzhang/UniXNU-xiaomipad8pro
   - Referenced commit: `db63836`
   - Usage: Base UniXNU board port, UEFI loader patches, kernel/prelink toolchain, and Xiaomi `piano` board drivers (`PianoTouch`, `PianoBacklight`, `PianoPower`, `PianoAudio`, `PianoSensors`).

2. **onepluspad-2pro-macos**
   - Repository: https://github.com/yzddmr6/onepluspad-2pro-macos
   - Referenced tag / commit: `v0.16.0` (`99d7077f`) (historical milestones: `f28ed30`, `v0.15.0`)
   - Usage: SM8750 XNU kernel and driver/userland foundation (`Sm8750Gpu`, `TurnipMetal`, `Sm8750Dpu`, `NativeGopDisplay`, `Sm8750Policy`, `Sm8750Wifi`, `Sm8750Bluetooth`, `Sm8750Video`, `Sm8750Thermal`, `Sm8750Dwc3`, `ErhaiButtons`, `sm8750-rotated`, `ErhaiTouchKeyboard`, `ErhaiStatus`). Root-cause analysis for the 5-second backlight hold (`native-gop-display-vbl=1`) referenced `NativeGopDisplay.cpp`, `GopRefresh.h`, and `SwapChainTimeline.h`.

3. **Project Silicium / Mu-Silicium**
   - Usage: EDK II UEFI firmware build environment for Qualcomm Snapdragon platforms (`Mu-Silicium-piano`).

All rights for upstream projects belong to their respective authors and remain under their original licenses.
