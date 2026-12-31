# NOTICE & Attributions

This repository contains adaptation scripts, incremental patches, clean-room vendor headers, configuration templates, build manifests, and documentation created for bringing up native macOS 27.3 (`26C62`) on Xiaomi Pad 8 Pro (`piano`).

No proprietary binaries, Apple macOS files, Qualcomm firmware blobs, sensor calibration packs, raw boot/ESP images, or personal device backups/credentials are redistributed here.

## Upstream Projects Cited

1. **UniXNU-xiaomipad8pro**
   - Repository: https://github.com/lenzhang/UniXNU-xiaomipad8pro
   - Referenced commit: `db63836`
   - Usage: Base UniXNU board port, UEFI loader patches, kernel/prelink toolchain, and Xiaomi `piano` board drivers (`PianoTouch`, `PianoBacklight`, `PianoPower`, `PianoAudio`, `PianoSensors`, `PianoCamera`).

2. **onepluspad-2pro-macos**
   - Repository: https://github.com/yzddmr6/onepluspad-2pro-macos
   - Referenced tag / commit: `v1.1.0` (`7e6ee045`) (historical milestones: `f28ed30`, `v0.15.0`, `v0.16.0`)
   - Usage: SM8750 XNU kernel and driver/userland foundation (`Sm8750Gpu`, `Sm8750Dpu`, `NativeGopDisplay`, `Sm8750Policy`, `Sm8750Wifi`, `Sm8750Bluetooth`, `Sm8750Video`, `Sm8750Thermal`, `Sm8750Dwc3`, `Sm8750UsbHost`, `ErhaiButtons`, `sm8750-rotated`, `ErhaiTouchKeyboard`, `ErhaiStatus`, `system-settings`).

3. **TurnipMetal**
   - Repository: https://github.com/yzddmr6/TurnipMetal
   - Referenced commit: `39d81f482b9b9487c342f113470ca6cd59a47a90`
   - Usage: Qualcomm Adreno 830 Metal 4 / Ray Tracing / Mesh Shaders / 8×8 SIMD / OpenGL / OpenCL / WebGPU graphics stack.

4. **Project Silicium / Mu-Silicium**
   - Usage: EDK II UEFI firmware build environment for Qualcomm Snapdragon platforms (`Mu-Silicium-piano`).

All rights for upstream projects belong to their respective authors and remain under their original licenses.
