# Xiaomi Pad 8 Pro (`piano`) Native macOS 27.3 (`26C62`) Port — Scripts & Patches

本仓库整理了在 **Xiaomi Pad 8 Pro (`piano`, 12 GB RAM + 256 GB UFS, SM8750 / SM8750P, BOE 面板 `gpio100=1`, `3200×2136`, NT36532E FW `v0x13`)** 上运行原生 **macOS 27.3 (`26C62`)**（非虚拟机，与 ColorOS + KernelSU + WOA Windows 三系统共存）过程中的适配脚本、驱动编译/补丁脚本、配置清单与交接文档。

> **重要声明**：本仓库**不包含**任何专有二进制文件、Apple macOS 镜像、高通固件、`boot` 镜像、ESP 镜像或个人设备备份，仅包含构建/打包/验证脚本、增量补丁、配置模板与文档。

---

## 当前进展总览（2026-12-26）

- **已持久化真机稳定基线**：**`v5e`**（已刷入 `38 MACOS_ESP` 并冷读验证，开机直进 macOS `timeout = 0`）
- **RAM 真机验证增强版**：**`v5f-r2`**（新增 120 Hz 四向自动旋转过渡动画，已真机验证并保留黄金备份）
- **最新同步版本（待真机实测）**：**`v6`**（已同步上游 `yzddmr6/onepluspad-2pro-macos` **`v0.16.0` / `99d7077f`**，全部 21 个原生 kext 与用户态已完成编译、链接与离线校验，保持原机 `26C62` 系统盘不重装）

### 1. 已修复并经真机实测可用（`v5e` / `v5f-r2`）
- **Adreno 830 Metal GPU 硬件加速与系统识别**：`Sm8750Gpu` + `TurnipMetal.bundle` + `Sm8750Dpu` 零拷贝送显（`3200×2136` 120 Hz），修复窗口拖拽锯齿；活动监视器 GPU 历史曲线与进程 `% GPU`、系统信息「图形卡/显示器」均正确显示 `Qualcomm Adreno 830`
- **内置扬声器与麦克风**：`PianoAudio`（4× FS19xx 扬声器 `piano-audio-spk=0` + VA DMIC 双麦克风）+ `PianoPower`（ADSP 电源/电池）
- **四向自动旋转与 120 Hz 过渡动画**：`PianoSensors`（ADSP SSC 传感器）+ `NativeGopDisplay` (`rotshot`) + 定制 `sm8750-rotated`（`v5f-r2` 实机验证）
- **状态栏工具**：`ErhaiStatus`（硬件参数、自动旋转开关、保持唤醒等）
- **Wi-Fi 7 & 蓝牙 5.4**：WCN7860（`Sm8750Wifi` `en0` + `Sm8750Bluetooth`）
- **原生多点触控**：`PianoTouch`（NT36532E，单指/双指滚动捏合旋转/三指调度中心）
- **原生双 IC 背光与实体按键**：`PianoBacklight`（2× KTZ8866）、`ErhaiButtons`（交换音量 +/-）、`Sm8750Policy`（`sm8750-policy-powerkey-action=1`）+ `piano-display-sleep` + `native-gop-display-vbl=1`（电源键秒息屏秒唤醒，彻底消除 5 秒背光滞留）
- **硬件 RTC、USB-C Gadget 与精简持久化 ESP**：`sm8750-rtc-sdam-offset=0x72`；`COM5` 内核日志 / `COM3` root shell / `COM4` HID / `en1` NCM；3.15 MiB 精简 UEFI `boot`（v4/v2）+ 1.00 GiB 4K FAT32 `38 MACOS_ESP`

### 2. 已同步上游 `v0.16.0` 并通过离线校验（`v6`，待实机验收）
- **双硬件队列 GPU 与 OpenGL/OpenCL 加速**：`Sm8750Gpu` (`A830Rings` High/Low + `GpuWindows` + `IOGLBundleName=AppleMetalOpenGLRenderer` + 虚幻引擎 `sgx` 识别) + `TurnipMetal.bundle` v0.16.0 补丁重签
- **内存与存储提速**：开启芯片 LLCC 系统缓存（`sm8750-llcc-early=1`）
- **屏幕键盘与新版状态栏**：`ErhaiTouchKeyboard.app`（点输入框自动弹出）、`ErhaiStatus` v1.1.0（已修复配置中文 UTF-8 编码）、`PianoTouch` / `PianoBacklight` 适配 `sm8750-touch` / `sm8750-backlight` 服务名
- **蓝牙秒开、定时唤醒与系统补齐**：`Sm8750Bluetooth` v0.16.0（开关约 1 秒、修复 BLE 鼠标断连）、`Sm8750Policy` (`sm8750_sleep_alarm`)、补齐 7 个 Apple kext（手柄/WebDAV/ISO/UDF/L2TP/PPPoE）、`Sm8750Video`（Iris VPU 3.5 小米 `vpu35_4v.mbn` 硬解/硬编待实测）

### 3. 已知未修复 / 尚未移植
- **Wi-Fi 吞吐偏低**（可连接与通信，高速率与多路由器稳定性待后续深查）
- **USB-C 外接显示器（DP Alt-Mode）**与 **USB-C 外设/扩展坞/USB 3 OTG**（需适配小米 PD/SBU/DP Mux 与 USB Host 控制器，当前 `SM8750_DPU_EXTERNAL=0` 且仅启 Device 调试模式 `Sm8750Dwc3`）
- **90 Hz / 144 Hz 刷新率切换**（小米 BOE NT36532E 需 DCS `0xB2/0xB3` 帧率组命令，当前安全锁定 120 Hz）
- **原装手写笔**、**原装 Pogo 磁吸键盘盖/触控板**、**前后摄像头**、**后置手电筒**、**电荷泵主动快充控制**
- **指纹 / Touch ID**（上游亦暂不支持）

---

## 目录结构

```text
.
├── configs/
│   └── unixnu.toml                         # 最新 v6 (v0.16.0) MACOS_ESP 启动配置（timeout = 0）
├── docs/
│   ├── HANDOFF_REPORT.md                   # 项目最新交接与里程碑报告（截至 v6）
│   ├── USAGE.md                            # 使用、构建、刷写与排错教程
│   └── piano-12g-256g-triple-boot-plan.md  # 三系统分区与部署方案
├── manifests/
│   ├── manifest-v5e.json                   # v5e 持久化启动包 SHA-256 与分区清单（当前 ESP）
│   ├── manifest-v4h.json                   # v4h 持久化启动包清单（内置音频基线）
│   ├── manifest-v4g.json                   # v4g 持久化启动包清单（息屏修复基线）
│   ├── stage1-build-report.json            # Stage 1 构建报告
│   ├── stage2-build-report.json            # Stage 2 构建报告
│   └── SHA256SUMS.txt                      # 早期阶段校验和
├── patches/
│   ├── darwinboot/
│   │   ├── 0006-DarwinBoot-relax-cpusubtype-flags.patch
│   │   └── 0007-DarwinBoot-allow-project-ramdisk.patch
│   └── unixnu/
│       └── 0013-UniXNULib-bootguard-bypass-opt-out.patch
├── scripts/
│   ├── compile_sm8750_gpu_v016.py          # 编译 v0.16.0 Sm8750Gpu（双队列/OpenGL/统计/sgx）
│   ├── compile_piano_dpu_v016.py           # 编译 v0.16.0 Sm8750Dpu + NativeGopDisplay（含 rotshot）
│   ├── compile-piano-touch-backlight.py    # 编译 PianoTouch + PianoBacklight（含 v0.16.0 服务名）
│   ├── compile-policy-and-daemon.py        # 编译 v0.16.0 Sm8750Policy + piano-display-sleep
│   ├── compile-piano-power-audio.py        # 编译 PianoPower + PianoAudio（4x FS19xx + VA DMIC）
│   ├── compile-piano-sensors.py            # 编译 PianoSensors（ADSP SSC 自动旋转/光感）
│   ├── compile-sm8750-rotated.py           # 编译定制 sm8750-rotated（120 Hz 旋转过渡动画）
│   ├── build-stage2-full-piano.py          # 构建 v6 (v0.16.0) 完整 RAM 镜像与 ESP 目录树
│   ├── build-v5e-boot-and-esp.py           # 生成 v5e 精简 v4/v2 boot + 1 GiB 4K FAT32 ESP + Sparse
│   ├── build-v4h-boot-and-esp.py           # 生成 v4h 精简 boot + ESP（音频基线）
│   ├── build-v4g-boot-and-esp.py           # 生成 v4g 精简 boot + ESP（早期基线）
│   ├── compile_sm8750_gpu_v015.py          # v0.15.0 Sm8750Gpu 编译脚本（留档）
│   ├── compile_piano_dpu_v015.py           # v0.15.0 Sm8750Dpu 编译脚本（留档）
│   ├── build-stage2-gpu-piano.py           # Stage 2 GPU 阶段构建脚本（留档）
│   ├── build-stage2-piano.py               # Stage 2 UFS 阶段构建脚本（留档）
│   ├── link-stage1-kc.py                   # Stage 1 Kernel Collection 链接脚本
│   ├── pack-stage1-ram-image.py            # Stage 1 RAM 启动镜像打包
│   ├── pack-stage2-ram-image.py            # Stage 2 RAM 启动镜像打包
│   ├── piano-state-diag.pl                 # 设备状态诊断脚本
│   └── host/
│       ├── write_esp_v5e_via_adb.py        # Recovery ADB 安全写入 v5e MACOS_ESP（GPT+冷读校验）
│       ├── write_esp_via_adb.py            # Recovery ADB 写入 v4g MACOS_ESP（留档）
│       ├── verify_esp_boot_v4g.py          # fastboot boot 验证从 ESP 启动
│       ├── com3_run.py                     # Windows USB CDC (COM3) 远程命令执行工具
│       ├── piano-usb-control.py            # USB 串口/控制辅助工具
│       └── diag_issues.py                  # Windows 串口诊断封装（WinSerial）
├── NOTICE.md                               # 上游引用、致谢与免责声明
└── README.md
```

---

## 关于 Windows 启动菜单的说明

`piano-uefi-A-bundled.fd` 虽已包含上游的 `0011-UniXNULib-windows-tile.patch`（会自动扫描并显示 `Windows` 图标），但当前 `Mu-Silicium-piano` 编译配置未启用 ACPI 表（`FACP`、`MADT`、`GTDT`、`MCFG` 均不存在），因此**暂不支持直接从该图标链式启动 WOA Windows**。当前默认配置 `timeout = 0` 直进 macOS，推荐在 Android 侧通过 KernelSU「Piano 多系统」模块在 Android、WOA Windows 与 macOS 之间切换。

---

## 引用与致谢（References & Credits）

本项目基于并引用了以下优秀开源项目的成果（详见 [NOTICE.md](NOTICE.md)）：

1. **[UniXNU-xiaomipad8pro](https://github.com/lenzhang/UniXNU-xiaomipad8pro)**（commit `db63836`）
   - 提供 Xiaomi Pad 8 Pro (`piano`) 的 UniXNU 框架、UEFI 引导、内核补丁，以及 `PianoTouch`、`PianoBacklight`、`PianoPower`、`PianoAudio`、`PianoSensors` 板级驱动基础。
2. **[onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos)**（已同步至 tag **`v0.16.0` / commit `99d7077f`**，历史参考 `f28ed30`、`v0.15.0`）
   - 提供 SM8750 XNU 内核与预构建组件、Adreno 830 `Sm8750Gpu` + `TurnipMetal`、`Sm8750Dpu`、`NativeGopDisplay`、`Sm8750Policy`、`Sm8750Wifi`/`Bluetooth`/`Video`、`ErhaiTouchKeyboard` 与 `ErhaiStatus`。
3. **Project Silicium / Mu-Silicium**
   - 提供高通 SM8750 平台的 EDK II UEFI 固件构建基础。

---

## 风险提示

刷写分区与修改引导存在变砖或数据丢失风险。执行任何写盘或 `fastboot` 操作前，请务必：
- 完整备份原机 `boot_a/b`、`vendor_boot_a/b`、`init_boot_a/b` 与 GPT 分区表。
- 严格核对目标分区名、LBA 起始地址、扇区大小（4096 B）与写入后冷读 SHA-256。
- **切勿误动** Windows 分区（`ESP`/`MSR`/`OS`）、Android `userdata` 及 macOS APFS 数据分区（`p39 macos`）。
