# Xiaomi Pad 8 Pro (`piano`) 原生 macOS 27.3 移植项目交接报告

> **更新时间**：2026-12-31  
> **目标设备**：Xiaomi Pad 8 Pro (`piano`) / SM8750 (SM8750P) / 12 GB RAM + 256 GB UFS / BOE 屏幕 (`gpio100=1`, `3200×2136`, NT36532E FW `v0x13`)  
> **系统布局**：ColorOS (port) + KernelSU（「Piano 多系统」模块）+ WOA Windows + 原生 macOS 27.3 (`26C62` + Liquid Glass + 自动登录) 三系统共存

---

## 1. 当前总体状态与里程碑演进

| 版本 | 状态 | 核心里程碑 |
| :--- | :--- | :--- |
| **`v4g` / `v4h`** | 早期持久化基线 | 触控、双 IC 背光、电源键秒息屏秒唤醒（`native-gop-display-vbl=1`）、`PianoPower` + `PianoAudio` 四扬声器与双麦 |
| **`v5e` / `v5f-r2`** | 中期稳定基线 | Adreno 830 零拷贝送显、活动监视器 GPU 统计、`PianoSensors` 四向自动旋转 + 120 Hz 过渡动画、`timeout = 0` |
| **`v6 (v0.16.0)`** | 过渡里程碑 | 同步上游 `v0.16.0`、开启 Liquid Glass 液态玻璃、适配 HyperOS 4 MCA ABI 扫描、移植 USB-C OTG（含热拔插修复）与前后双摄像头（`PianoCamera` + `PianoCameraExtension`） |
| **`v6-liquid-glass-v1.1.0`** | **当前持久化主力版本（已刷入 `p38 MACOS_ESP` 并实机验收通过）** | 完整同步上游 `onepluspad-2pro-macos` **`v1.1.0` (`7e6ee045`)** + **`TurnipMetal` (`39d81f48`)**：Metal 4 / Ray Tracing / Mesh Shaders / 8×8 SIMD MLX / WebGPU / OpenGL/CL、Night Shift PCC 色温、Thermal HID、电源+音量下截图、`EndpointSecurity`/XProtect、统一 `ErhaiTouchKeyboard`、`system-settings`，并完整保留全部 Xiaomi Pad 8 Pro 修复（Liquid Glass、OTG 热拔插、前后双摄、120 Hz 旋转过渡动画、四扬声器+双麦） |

---

## 2. 关键分区表（LUN 0 / `/dev/block/sda`，4096 B 扇区）

| 分区 | 名称 | LBA 范围 (4K) | 容量 | 用途 / 约束 |
| :--- | :--- | :--- | :--- | :--- |
| `p34` | `userdata` | `3632128..33778687` | 115 GiB | Android 数据（**禁动**） |
| `p35` | `ESP` | `33778688..33855487` | 300 MiB | Windows EFI 分区（**禁动**） |
| `p36` | `MSR` | `33855488..33859583` | 16 MiB | Windows MSR（**禁动**） |
| `p37` | `OS` | `33859584..52633343` | 71.62 GiB | Windows NTFS（**禁动**） |
| **`p38`** | **`MACOS_ESP`** | **`52633344..52895487`** | **1.00 GiB** | **macOS 专属 ESP（当前为 `v6-liquid-glass-v1.1.0` 4K FAT32，标签 `PIANOESP`）** |
| **`p39`** | **`macos`** | **`52895488..64167679`** | **43.00 GiB** | **macOS 27.3 (`26C62` + Liquid Glass) APFS 系统与用户数据（禁动）** |

---

## 3. `v6-liquid-glass-v1.1.0` 技术摘要与验收结果

1. **上游对齐与驱动清单（25 个原生 kext / 124 KC 条目）**：
   - **`Sm8750Gpu` (`compile_sm8750_gpu_v110.py`) + `TurnipMetal@39d81f48`**：从非合并 `objects.json` 替换 7 个 `piano` TU + `VendorFirmware.piano.o` 后执行 `coalesce-weak.py`（52 个目标文件合并 11 个弱符号）；`TurnipMetal` 3 处二进制补丁 + ad-hoc 重签；严格校验 `AGXAccelerator sizeof == 0x88`、`GpuDevice::started_ == 0x2a4`。
   - **`Sm8750Dpu` / `NativeGopDisplay` (`compile_piano_dpu_v110.py`)**：BOE 120 Hz + Night Shift/PCC（`sm8750-dpu-pcc=1`、`native-gop-display-night-shift=1`）+ `rotshot` + `gColdConfigured=0`。
   - **`ErhaiButtons` (`compile_piano_buttons_v110.py`)**：兼容小米键位（与一加相反）、支持 `v1.1.0` 电源+音量下组合截图与随屏旋转自适应音量键。
   - **`Sm8750Thermal` (`compile-piano-thermal.py`)**：整合小米 8 路 PMIC ADC 板级温度 + 虚拟皮温 + `v1.1.0` `Sm8750ThermalHidService`（326-slot vtable 校验）。
   - **`PianoPower` / `PianoAudio` (`compile-piano-power-audio.py`)**：HyperOS 3/4 MCA ABI 自动扫描（`PianoMcaScan_v2.h`）、`v1.1.0` 4 参数 `UsbcPresence::next` 适配、`ReverseVbus` 隔离态拔插重武装修复、`PowerTelemetryData` 发布。
   - **`Sm8750UsbHost` / `Sm8750Dwc3` (`compile-piano-usbhost.py` / `compile-piano-dwc3.py`)**：DIO4485 切路 + SC8541 反向 5V 供电租约 + `Sm8750XhciHost` 427-slot ABI 校验 + 15 路 IR0 中断路由。
   - **`PianoCamera` / `PianoCameraExtension` (`compile-piano-camera.py` / `compile-piano-camera-extension.py`)**：`OV32D40` 前摄（默认输入设备）+ `S5KJN1` 后摄（可切换），DER/CodeDirectory 签名校验通过。
2. **离线门禁与真机验收**：
   - `KC VERIFY OK`（124 条目 / 25 原生 kext / 109.56 MiB / 11 vtable 0 异常 / 505 段 0 重叠）、TrustCache 20 Mach-O 0 未签名、`DarwinBoot 0007 PASS`、`check-ram-window.py PASS`、Sparse 往返 SHA-256 校验通过。
   - RAM 启动实机验证全项通过后，仅刷入 `p38 MACOS_ESP`（`esp-piano-macos-v6.simg`，SHA-256 `4da296e0...`），同步交付 3.15 MiB `boot-piano-macos-v6-esp-v4.img` 供「Piano 多系统」使用。

---

## 4. 待修问题备忘（当前搁置）

### PD 快充停留在 5V、电流爬升慢且净充约 1.8W
- **代码层已定位 2 个确凿根因**：
  1. `ChargeImageDefaults.h` 默认 `mipps = 1` 且 `PianoPower.cpp` 设置 `o.mippsRequired = gArgs.mipps || gArgs.cpAuto`，但当前无小米私有 `mipps-keys.bin`（`PIANO_POWER_MIPPS_FILE = 0`，`gMippsKeys.count = 0`），`serviceMipps()` 直接返回，既不置位 `PIANO_CHG_IN_PD_AUTH` 也不置位 `PIANO_CHG_IN_PD_STANDARD`，导致 `ChargePolicy.c` `strict_hv()` 每次均命中 `PIANO_CHG_FALLBACK_AUTH`，永久锁死 5V。
  2. 停留在 5V PD 后触发 `source_icl()`：起步压回 500 mA，尝试硬件 AICL（`0x2012=1`）超时/失败后退入 `ramp(..., fine=1)`，每 10~15 秒仅涨 100 mA。
- **后续恢复排查动作**：插 PD 充电器 20–30 秒后通过 COM3 抓取 `ioreg -rn PianoPower -w0`、`AppleSmartBattery`、`Sm8750Thermal` 与 `dmesg`，确认 `Fallback` / `FVRaw` / `AppliedFCC` / `Pack0MA+Pack1MA` / `McaScanAbi`，修复 `o.mippsRequired = (gArgs.mipps && gMippsKeys.count > 0)` 并根据现场数据一并解决 1.8W 净充限制与 9V PD/PPS 策略。

---

## 5. 安全边界与不可破坏约束

1. **严禁使用虚拟机**运行 macOS。
2. **严禁未经确认修改** `p1–p37`、`p39 macos`、`boot_a/b`、ABL 或 KSU 配置；升级仅刷 `p38 MACOS_ESP`。
3. 执行 `fastboot` 前必须核验 `is-userspace: no`、`product: piano`、`partition-size:MACOS_ESP: 0x40000000` 及本地 SHA-256；改版必先 `fastboot boot` RAM 验证。
4. **严禁向公开仓库提交**任何专有二进制、固件、Apple 文件、传感器校准包、磁盘/启动镜像、真实设备序列号/MAC 或个人凭证。
