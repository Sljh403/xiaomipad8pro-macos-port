# Xiaomi Pad 8 Pro (`piano`) Native macOS 27.3 (`26C62`) Port — Scripts & Patches

本仓库整理了在 **Xiaomi Pad 8 Pro (`piano`, 12 GB RAM + 256 GB UFS, SM8750 / SM8750P, BOE 面板 `gpio100=1`, `3200×2136`, NT36532E FW `v0x13`)** 上运行原生 **macOS 27.3 (`26C62`)**（非虚拟机，与 ColorOS + KernelSU「Piano 多系统」+ WOA Windows 三系统共存）的完整适配脚本、驱动编译/补丁脚本、头文件、配置清单与详细刷入教程。

> **详细刷入与从零复现教程**：请直接阅读 **[docs/FLASHING_GUIDE.md](docs/FLASHING_GUIDE.md)**（涵盖必做备份、**单系统从零 `sgdisk` 手动改分区刷 Android + macOS 双系统**、三系统分区、`SHNGDATA` 系统盘刷写、源码构建、RAM 验证、Fastboot / Recovery 安全刷写 `MACOS_ESP`、多系统切换、COM3/COM5 调试与还原回单系统）。
>
> **重要声明**：本仓库**不包含**任何专有二进制文件、Apple macOS 镜像、高通固件、`boot` 镜像、ESP 镜像或个人设备密钥/备份，仅包含构建/打包/验证脚本、增量补丁、干净头文件、配置模板与文档。

---

## 当前进展总览（2027-01-01）

- **当前最新验证版本**：**`v6-liquid-glass-v1.1.0`（含 PD 9V 快充 + `AppleSMC` 功耗 + 5 秒同步遥测修复）**
  - 已通过 RAM 启动实机全项验收（含 USB 5V / PD 9V 满流实测），最新 `esp-piano-macos-v6.simg` 与 `manifest-v6.json` 已生成就绪；因 3.15 MiB `boot-piano-macos-v6-esp-v4.img`（SHA-256 `031904e8...`）未变动，已部署「Piano 多系统」的用户升级时**仅需重刷 `MACOS_ESP`**。
- **上游同步基线**：
  - `yzddmr6/onepluspad-2pro-macos` **`v1.1.0`** (`7e6ee045`)
  - `yzddmr6/TurnipMetal` **`39d81f482b9b9487c342f113470ca6cd59a47a90`**
  - `lenzhang/UniXNU-xiaomipad8pro` **`db63836`**
  - 全部 **25 个原生 kext**（KernelCollection 124 条目）与 **20 个 TrustCache 签名用户态/驱动切片**已编译链接并通过离线门禁，保持原机 `p39 macos` (`26C62`) 不重装，且已开启 **Liquid Glass（液态玻璃）** 与免密自动登录。

### 1. 已修复并经真机实测可用（`v6-liquid-glass-v1.1.0`）
- **Adreno 830 Metal 4 GPU 加速与 Liquid Glass 液态玻璃**：
  - 完整升级至 `TurnipMetal` `39d81f48` + `v1.1.0` `Sm8750Gpu`：支持 **Metal 4、硬件光线追踪（Ray Tracing）、Mesh Shaders、8×8 SIMD 矩阵加速（MLX / PyTorch / llama.cpp）、WebGPU、OpenGL / OpenCL**、按页绑定显存、公平调度与 Hang Recovery。
  - 开启 macOS 27.3 原生 **Liquid Glass（液态玻璃）** 渲染与动效（`reduce_transparency=False`, `reduce_motion=False`）。
  - 保留活动监视器 GPU 历史曲线、进程 `% GPU` / `GPU Time` 与系统信息 `Qualcomm Adreno 830` (`sgx`) 识别。
- **显示 DPU 120 Hz + 原彩/夜览色温 + 旋转过渡动画**：
  - `Sm8750Dpu` + `NativeGopDisplay`（`v1.1.0`）：锁定 BOE `3200×2136` 120 Hz 零拷贝送显、支持 **Night Shift / PCC 线性光色温校准**（`sm8750-dpu-pcc=1`、`native-gop-display-night-shift=1`）、10-bit 压缩帧、`rotshot` 配合定制 `sm8750-rotated` 实现 **120 Hz 四向自动旋转过渡动画**。
- **USB-C OTG / 扩展坞与热拔插重连**：
  - 完整移植 **`Sm8750UsbHost`**（DIO4485 SBU/USB 开关 + 方向 GPIO 61 + `PianoPower` UCSI/PAN 桥接 + SC8541 反向 5V 供电租约 + 427-slot `Sm8750XhciHost` ABI 校验）与 **`Sm8750Dwc3`** 适配。
  - 修复 `ReverseVbus` 拔插后无法二次上电识别的问题：有线/2.4G 键鼠、U 盘、Type-C 扩展坞热拔插均稳定可用。
- **前后双摄像头（CMIO SystemExtension）**：
  - 移植 **`PianoCamera`**（前摄 `OV32D40` + 后摄 `S5KJN1` + CSIPHY v2.4）与 DER 签名 **`PianoCameraExtension.systemextension`**。
  - 修复左右镜像、清晰度、Photo Booth 黑屏以及前置默认输入设备属性（默认前摄，可在菜单/视频软件内自由切换前/后摄，Photo Booth 与微信视频通话实测正常）。
- **PD 9V 快充、`AppleSMC` 待机功耗与 5 秒同步电池遥测（已实机修复验证）**：
  - **`AppleSMC` 桥接（消除 `PerfPowerServices` 100% CPU 空转）**：从上游 `onepluspad-2pro-macos` 移植解耦版 `AppleSMCBridge` 到 `PianoPower` 并发布 `AppleSMC` 服务；`PerfPowerServices` CPU 占用从 **`100%` 降至 `0.0%`**，CPU 温度从 **`77–101°C` 降至 `~34–40°C`**，亮屏待机整机功耗从 **`6.5–14.7 W` 降至 `~2.1–2.3 W`**（息屏 `~0.7–0.9 W`）。
  - **PD 9V 快充与满电流修复**：开启 `-DPIANO_CHARGE_IMAGE_BUCK=1`、默认 `piano-power-hv=2`（9V PPS + 9V Fixed），修复无私有 `mipps-keys.bin` 时的 `mippsRequired` 死锁；`PianoMcaScan_v2.h` 增补 `raw_type == 12`（`PD_VERIFY`）；修复 UCSI 5 秒轮询触发 `notify_hold() -> cancelQueued()` 误删 `0x2005 (FCC) = 3200 mA` 写入的共振死锁（并补充 ASan+UBSan 宿主回归测试）。真机实测普通 Fixed 9V PD 头稳态 **`8.87 V × 1.594 A = 14.1 W`**（跑满小米 ADSP 对 Fixed 9V 签发的 `1.6 A / 14.4 W` 合约，电池净充 **`+10.3 ~ +10.4 W / +2370 mA`**、整机功耗 `~2.2 W`），支持 PPS 9V/11V 的快充头最高可拉至 **`9V / 2.5 A (22.5 W)`**。
  - **USB 5V 起坡加速与 5 秒同步电量计采样**：缩短 5V/9V 下 HyperOS 4 无效 `0x2012` 观察窗（`10 s → 2 s`）并优化 5V 步进（`200 mA / 4 s`）；在 `PianoPower::stepPolicy()` 每次 5 秒策略周期同步读取双电芯电量计（`PackAgeMs` 从 `26 s` 降至 **`20–44 ms`**），彻底消除 `PowerTelemetryData` 混合 5 秒实时输入与 30 秒冻结电池数据导致状态栏 `SystemLoad` 虚涨、净功率“一会有一会没有”的现象。
- **内置四扬声器与双麦克风**：
  - `PianoAudio`（4× FS19xx 扬声器 `piano-audio-spk=0` + VA DMIC 双麦）+ `PianoPower`（ADSP 启动、HyperOS 4 MCA ABI 自动扫描适配 `PianoMcaScan_v2.h`、`AppleSMC` 桥接、`PowerTelemetryData` 实时遥测）。
- **触控、屏幕键盘、双 IC 背光、温控与实体按键**：
  - `PianoTouch`（NT36532E 多点触控）+ `v1.1.0` 统一版 **`ErhaiTouchKeyboard.app`**（点输入框自动弹出）+ `system-settings`。
  - `PianoBacklight`（2× KTZ8866）、`Sm8750Thermal`（小米板级 8 路 PMIC ADC + 虚拟皮温 + `v1.1.0` **Thermal HID**）、`ErhaiButtons`（`v1.1.0` 支持 **电源键 + 音量下 截图组合键** 与随屏旋转自适应音量键）、`Sm8750Policy` + `piano-display-sleep` + `native-gop-display-vbl=1`（电源键秒息屏秒唤醒）。
- **无线、安全与系统工具**：
  - Wi-Fi 7 & 蓝牙 5.4（WCN7860 `Sm8750Wifi` + `Sm8750Bluetooth` v1.1.0 秒开修复）、Iris VPU 3.5（`Sm8750Video`）、`EndpointSecurity` / XProtect、`ErhaiStatus` 状态栏工具、硬件 RTC（`sm8750-rtc-sdam-offset=0x72`）、USB 调试串口（`COM5` 内核日志 / `COM3` root shell / `COM4` HID / `en1` NCM）。

### 2. 已知未修复 / 搁置项
- **Wi-Fi 吞吐偏低**（可连接日常上网，高速率与特定路由器稳定性待进一步优化）。
- **USB-C 外接显示器（DP Alt-Mode）**：当前 `SM8750_DPU_EXTERNAL=0`，尚未移植小米 DP Alt-Mode 切路。
- **90 Hz / 144 Hz 刷新率动态切换**：当前安全锁定 BOE 120 Hz。
- **原装手写笔**、**原装 Pogo 磁吸键盘盖/触控板**、**后置手电筒**、**指纹 / Touch ID**。

---

## 目录结构

```text
.
├── configs/
│   └── unixnu.toml                         # 最新 v6 (v1.1.0) MACOS_ESP 启动配置（timeout = 0）
├── docs/
│   ├── FLASHING_GUIDE.md                   # 【推荐】完整刷入、构建、验收、多系统与排错教程
│   ├── USAGE.md                            # 快速使用与构建索引
│   ├── HANDOFF_REPORT.md                   # 项目最新交接与里程碑报告（截至 v6 / v1.1.0）
│   └── piano-12g-256g-triple-boot-plan.md  # 三系统分区与部署方案
├── manifests/
│   ├── manifest-v6.json                    # v6-liquid-glass-v1.1.0 持久化启动包 SHA-256 清单（当前 ESP）
│   ├── manifest-v5e.json                   # v5e 持久化清单（历史留档）
│   ├── manifest-v4h.json                   # v4h 持久化清单（历史留档）
│   ├── manifest-v4g.json                   # v4g 持久化清单（历史留档）
│   ├── stage1-build-report.json            # Stage 1 构建报告
│   ├── stage2-build-report.json            # Stage 2 构建报告
│   └── SHA256SUMS.txt                      # 早期阶段校验和
├── patches/
│   ├── darwinboot/
│   │   ├── 0006-DarwinBoot-relax-cpusubtype-flags.patch
│   │   └── 0007-DarwinBoot-allow-project-ramdisk.patch
│   └── unixnu/
│       └── 0013-UniXNULib-bootguard-bypass-opt-out.patch
├── vendor-headers/
│   └── PianoMcaScan_v2.h                   # HyperOS 3/4 MCA ABI 自动探测、+1 偏移映射与安全守卫头文件
├── scripts/
│   ├── compile_sm8750_gpu_v110.py          # v1.1.0 Sm8750Gpu + TurnipMetal 39d81f48（Metal 4/RT/Mesh/MLX/OpenGL）
│   ├── compile_piano_dpu_v110.py           # v1.1.0 Sm8750Dpu + NativeGopDisplay（BOE 120Hz/Night Shift PCC/rotshot）
│   ├── compile_piano_buttons_v110.py       # v1.1.0 ErhaiButtons（电源+音量下截图组合键 + 旋转自适应音量键）
│   ├── compile-piano-thermal.py            # v1.1.0 Sm8750Thermal（8 路小米 PMIC ADC + 虚拟皮温 + Thermal HID）
│   ├── compile-piano-power-audio.py        # PianoPower（OS4 MCA ABI + AppleSMC 桥接 + PD 9V 满流 + 5s 同步遥测 + ReverseVbus 修复）+ PianoAudio
│   ├── compile-piano-usbhost.py            # Sm8750UsbHost（DIO4485 + 反向 5V 供电 + 427-slot xHCI ABI 校验）
│   ├── compile-piano-dwc3.py               # Sm8750Dwc3（USB 调试设备端 + 非 Device 角色冷启动恢复）
│   ├── compile-piano-camera.py             # PianoCamera（OV32D40 前摄 + S5KJN1 后摄 + CSIPHY v2.4）
│   ├── compile-piano-camera-extension.py   # PianoCameraExtension（CMIO 系统扩展 + DER/CodeDirectory 签名）
│   ├── compile-piano-touch-backlight.py    # PianoTouch + PianoBacklight
│   ├── compile-policy-and-daemon.py        # Sm8750Policy + piano-display-sleep
│   ├── compile-piano-sensors.py            # PianoSensors（ADSP SSC 传感器）
│   ├── compile-sm8750-rotated.py           # 定制 sm8750-rotated（120 Hz 四向旋转过渡动画）
│   ├── build-stage2-full-piano.py          # 构建 v6 (v1.1.0) 完整 25-kext RAM 镜像与 ESP 目录树
│   ├── build-v6-boot-and-esp.py            # 生成 v6 精简 v4/v2 UEFI boot + 1 GiB 4K FAT32 ESP + Sparse
│   ├── build-stage2-piano.py               # 构建 macOS 27.3 (26C62) APFS 系统卷（含 Liquid Glass + 自动登录）
│   ├── compile_sm8750_gpu_v016.py          # 历史版本留档 (v0.16.0 / v0.15.0 / v5e / v4h / v4g ...)
│   ├── ...
│   └── host/
│       ├── write_esp_v6_via_adb.py         # Recovery ADB 安全写入 v6 MACOS_ESP（邻近分区哈希 + 1 GiB 冷读校验）
│       ├── write_esp_v5e_via_adb.py        # Recovery ADB 写入 v5e MACOS_ESP（留档）
│       ├── verify_esp_boot_v4g.py          # fastboot boot 验证从 ESP 启动
│       ├── com3_run.py                     # Windows USB CDC (COM3) 远程命令执行工具
│       ├── piano-usb-control.py            # USB 串口/控制辅助工具
│       └── diag_issues.py                  # Windows 串口诊断封装（WinSerial）
├── NOTICE.md                               # 上游引用、致谢与免责声明
└── README.md
```

---

## 引用与致谢（References & Credits）

本项目基于并引用了以下优秀开源项目的成果（详见 [NOTICE.md](NOTICE.md)）：

1. **[UniXNU-xiaomipad8pro](https://github.com/lenzhang/UniXNU-xiaomipad8pro)**（commit `db63836`）
   - 提供 Xiaomi Pad 8 Pro (`piano`) 的 UniXNU 框架、UEFI 引导、内核补丁，以及 `PianoTouch`、`PianoBacklight`、`PianoPower`、`PianoAudio`、`PianoSensors`、`PianoCamera` 板级驱动基础。
2. **[onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos)**（已同步至 tag **`v1.1.0` / commit `7e6ee045`**）
   - 提供 SM8750 XNU 内核与预构建组件、`Sm8750Gpu`、`Sm8750Dpu`、`NativeGopDisplay`、`Sm8750Policy`、`Sm8750Wifi`/`Bluetooth`/`Video`/`Thermal`/`Dwc3`/`UsbHost`、`ErhaiButtons`、`ErhaiTouchKeyboard`、`ErhaiStatus` 与 `system-settings`。
3. **[TurnipMetal](https://github.com/yzddmr6/TurnipMetal)**（commit **`39d81f48`**）
   - 提供 Adreno 830 原生 Metal 4 / Ray Tracing / Mesh Shaders / 8×8 SIMD / OpenGL / OpenCL / WebGPU 图形驱动。
4. **Project Silicium / Mu-Silicium**
   - 提供高通 SM8750 平台的 EDK II UEFI 固件构建基础。

---

## 风险提示

刷写分区与修改引导存在变砖或数据丢失风险。执行任何写盘或 `fastboot` 操作前，请务必：
- 完整备份原机 `boot_a/b`、`vendor_boot_a/b`、`init_boot_a/b` 与 GPT 分区表。
- 严格核对 `product: piano`、`is-userspace: no`、目标分区名/大小（`MACOS_ESP` = `0x40000000` / 1.00 GiB）与本地 SHA-256。
- **切勿误动** `boot_a/b`、Windows 分区（`ESP`/`MSR`/`OS`）、Android `userdata` 及 macOS APFS 数据分区（`p39 macos`）。
