# Xiaomi Pad 8 Pro (`piano`) 原生 macOS 27.3 移植项目交接报告

> **更新时间**：2026-12-26  
> **目标设备**：Xiaomi Pad 8 Pro (`piano`) / SM8750 (SM8750P) / 12 GB RAM + 256 GB UFS / BOE 屏幕 (`gpio100=1`, `3200×2136`, NT36532E FW `v0x13`)  
> **系统布局**：ColorOS (port) + KernelSU（「Piano 多系统」模块）+ WOA Windows + 原生 macOS 27.3 (`26C62`) 三系统共存

---

## 1. 当前总体状态与里程碑演进

| 版本 | 状态 | 核心里程碑 |
| :--- | :--- | :--- |
| **`v4g`** | 早期持久化基线 | 触控（`PianoTouch`）、双 IC 背光（`PianoBacklight`）、物理按键、电源键秒息屏/秒亮屏（`native-gop-display-vbl=1` 修复 5 s 滞留）、精简 3.15 MiB UEFI boot + `38 MACOS_ESP` |
| **`v4h`** | 持久化实机验证 | 适配 `PianoPower` + `PianoAudio`（`piano-audio-spk=0`），修复内置四扬声器与双麦克风；修复意外重启问题 |
| **`v5a–v5d`** | RAM 实机验证 | 同步上游 `v0.15.0` GPU/DPU 栈：修复窗口拖拽锯齿、`Sm8750Dpu` 零拷贝送显、活动监视器 GPU 历史曲线与每进程 `% GPU`、系统信息 `Qualcomm Adreno 830` |
| **`v5e`** | **当前持久化稳定基线（位于 `38 MACOS_ESP`）** | 适配 `PianoSensors`（ADSP SSC）四向自动旋转、`ErhaiStatus` 状态栏工具、开机直进 macOS（`timeout = 0`） |
| **`v5f-r2`** | **RAM 实机验证（黄金备份）** | 新增 `NativeGopDisplay` (`rotshot`) + 定制 `sm8750-rotated`，实现 120 Hz 四向自动旋转过渡动画 |
| **`v6`** | **已完成构建与离线校验，待真机 RAM 测试** | 完整同步上游 `onepluspad-2pro-macos` **`v0.16.0` (`99d7077f`)**：双队列 GPU、OpenGL/OpenCL、虚幻 `sgx`、`TurnipMetal` v0.16.0、开启 LLCC 缓存（`sm8750-llcc-early=1`）、`ErhaiTouchKeyboard.app`、`ErhaiStatus` v1.1.0、蓝牙秒开、定时唤醒、补齐 7 个 Apple kext；保持原机 `26C62` 不重装 |

---

## 2. 关键分区表（LUN 0 / `/dev/block/sda`，4096 B 扇区）

| 分区 | 名称 | LBA 范围 (4K) | 容量 | 用途 / 约束 |
| :--- | :--- | :--- | :--- | :--- |
| `p34` | `userdata` | `3632128..33778687` | 115 GiB | Android 数据（**禁动**） |
| `p35` | `ESP` | `33778688..33855487` | 300 MiB | Windows EFI 分区（**禁动**） |
| `p36` | `MSR` | `33855488..33859583` | 16 MiB | Windows MSR（**禁动**） |
| `p37` | `OS` | `33859584..52633343` | 71.62 GiB | Windows NTFS（**禁动**） |
| **`p38`** | **`MACOS_ESP`** | **`52633344..52895487`** | **1.00 GiB** | **macOS 专属 ESP（当前为 `v5e` 4K FAT32，标签 `PIANOESP`）** |
| **`p39`** | **`macos`** | **`52895488..64167679`** | **43.00 GiB** | **macOS 27.3 (`26C62`) APFS 系统与用户数据（禁动，剩余 14.71 GB）** |

---

## 3. `v6`（上游 `v0.16.0` 同步）技术摘要与离线门禁

1. **上游版本与 ABI 审计**：
   - `onepluspad-2pro-macos` 切换至干净 tag `v0.16.0` (`99d7077f`)；`UniXNU-xiaomipad8pro` 仍为最新 `db63836`。
   - 审计确认 `26C62` 与 `26C91` 的 XNU (`xnu-12377.121.6`)、`IO80211Family`/`IOSkywalkFamily`、`KeyStoreStandIn`、`OriginalAESABI` 与 7 个新增保留 Apple kext ABI 完全一致。
2. **驱动适配要点**：
   - **`PianoTouch` / `PianoBacklight`**：在桥接对象补充 `setName("sm8750-touch")` 与 `setName("sm8750-backlight")`，同时兼容类名与 `v0.16.0` 服务名匹配（5 项宿主单测全过）。
   - **`Sm8750Policy`**：保留 `v0.16.0` `sm8750_sleep_alarm` + 键盘服务名，叠加 `piano` 的 `sm8750-policy-powerkey-action=1` 与 `piano-display-sleep`（11,516 项宿主检查全过）。
   - **`Sm8750Gpu` (`compile_sm8750_gpu_v016.py`)**：保留双硬件队列、`GpuWindows` (OpenGL/OpenCL)、`AppleARMIODevice` + `sgx`；重新叠加 `PerformanceStatistics`、`IOGPUDeviceUserClient` + 双队列 `AppUsage`、`Qualcomm Adreno 830`、`gpu-core-count=12` 及 `PianoPower` 兼容空桩；强制校验 `GpuDevice::started_ == 0x3204`（与 stock `v0.16.0` 严格一致）。
   - **`Sm8750Dpu` / `NativeGopDisplay` (`compile_piano_dpu_v016.py`)**：按 `v0.16.0` 同步，安全锁定 BOE 120 Hz、`SM8750_DPU_EXTERNAL = 0`、`gColdConfigured = 0`，保留 `IOMobileFramebufferShim`、线性帧缓冲与 `rotShotSysctl`（更新为 `kSm8750DpuPanel`）。
   - **`TurnipMetal.bundle` v0.16.0**：更新 WindowServer `cbz -> nop` 补丁偏移至 `0x24a64` + UBWC 检查 `0x33cfc` 并重新签名 CodeDirectory。
   - **离线门禁全绿**：`KC VERIFY OK`（115 条目 / 21 原生 kext / 109.36 MiB / 0 vtable 异常）、Project TrustCache 19 个 Mach-O 零未签名、ADT `CommandLine head = 893 B < 896 B`、`PASS [DarwinBoot 0007]`、`VERIFY PASS`。

---

## 4. 关键产物与备份清单（仅本地保留，不上传仓库）

- **`v6` 待测 RAM 镜像**：`out/boot-piano-macos-26c62-full-ram.img`（145.29 MiB，SHA-256 `2600d2b502134041...`）
- **`v5f-r2` 黄金 RAM 备份**：`out/boot-piano-macos-26c62-full-v5f-backup.img`（SHA-256 `D3EB177CF6C1253F...`）
- **`v5e` 持久化包**（`out/v5e-persistent/`，清单见 `manifests/manifest-v5e.json`）：
  - `boot-piano-macos-v5e-esp-v4.img`（3.15 MiB，KSU 多系统主力镜像）
  - `boot-piano-macos-v5e-esp-v2.img`（3.29 MiB，`fastboot boot` 镜像）
  - `esp-piano-macos-v5e.img`（1.00 GiB，已刷入 `sda38`）及 `esp-piano-macos-v5e.simg`（82.49 MiB）
- **原机分区与 GPT 备份**：`backups/boot-images/`（`boot_a/b`、`vendor_boot`、`init_boot`、`sda-gpt-*.bin` 等）

---

## 5. 安全边界与不可破坏约束

1. **严禁使用虚拟机**运行 macOS。
2. **严禁未经用户明确确认修改** `p1–p36`、`p35 ESP`、`p36 MSR`、`p37 OS`、`p39 macos`、`boot_a/b`、ABL 或 KSU 配置。
3. 执行 `fastboot` 前必须核验 `is-userspace: no` 与 `product: piano`；未经确认不执行刷写或重启。
4. **必须长期保留的关键开关与约束**：`native-gop-display-vbl=1`、`piano-audio-spk=0`、`sm8750-policy-powerkey-action=1`、`sm8750-dpu-cold=0`、`timeout = 0`、`GpuDevice::started_ == 0x3204`（v0.16.0）、`sm8750-backlight`/`sm8750-touch` 服务名、`piano-sensors-persist=1`。
5. **严禁向公开仓库提交**任何专有二进制、固件、Apple 文件、传感器校准包、磁盘/启动镜像或个人凭证。

---

## 6. 下一步计划

1. **实机 RAM 验证 `v6`**：平板进入 ABL Fastboot 后执行 `fastboot boot out\boot-piano-macos-26c62-full-ram.img`，通过 `COM3` 与真机交互逐项验收 `v0.16.0` 新特性（LLCC 缓存、双队列 GPU、OpenGL/OpenCL、`ErhaiTouchKeyboard`、`ErhaiStatus` v1.1.0、蓝牙秒开、VPU 硬件编解码等）。若 `sm8750-llcc-early=1` 触发早期异常，回退为 `0` 重打即可。
2. **综合真机测试结果，整理待修复/待移植优先级列表**（如 Wi-Fi 吞吐、USB-C Host/DP Alt-Mode、144 Hz BOE DCS 切换、摄像头、手写笔/键盘盖等）。
3. **验证通过后打包持久化 `v6`**：生成 `build-v6-boot-and-esp.py` 与 `manifest-v6.json`，在 Recovery 下安全更新 `38 MACOS_ESP`。
