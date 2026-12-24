# Xiaomi Pad 8 Pro (`piano`) Native macOS 27.3 (`26C62`) Port — Scripts & Patches

本仓库整理了在 **Xiaomi Pad 8 Pro (`piano`, 12 GB RAM + 256 GB UFS, SM8750 / SM8750P, BOE 面板 `gpio100=1`, NT36532E FW `v0x13`)** 上运行原生 **macOS 27.3 (`26C62`)**（非虚拟机，与 ColorOS + WOA Windows 三系统共存）过程中的适配脚本、固件补丁、配置清单与交接文档。

> **重要声明**：本仓库**不包含**任何专有二进制文件、Apple macOS 镜像、高通固件、`boot` 镜像、ESP 镜像或个人设备备份，仅包含构建/打包/验证脚本、增量补丁、配置模板与文档。

---

## 当前验证状态（基线 `v4g`）

- **17 个原生驱动/功能已真机验证**：
  - Adreno 830 Metal GPU (`3200×2136` 120 Hz 正立显示)
  - WCN7860 Wi-Fi 7 (`en0`)、蓝牙 5.4、Iris VPU 3.5 HEVC 4K 10-bit 硬解
  - 硬件 RTC (`sm8750-rtc-sdam-offset=0x72`)
  - USB-C Gadget (`COM5` 日志、`COM3` root shell、`COM4` HID、`en1` NCM)
  - 物理按键（针对 `piano` 交换音量 +/-）、温控与空闲降耗
  - 原生双 IC 背光（`PianoBacklight`，2× KTZ8866）
  - 原生触控（`PianoTouch`，NT36532E，单指/双指滚动捏合旋转/三指调度中心）
- **电源键息屏/亮屏 + 5 秒背光滞留修复（`v4f -> v4g`）**：
  - 适配 `Sm8750Policy` (`sm8750-policy-powerkey-action=1`) + 零轮询 LaunchDaemon `piano-display-sleep`。
  - 在启动参数中加入 **`native-gop-display-vbl=1`**，解决 `NativeGopDisplay` 在 `piano` 无 `Sm8750Dpu` 硬件 vsync 时触发 `IOMobileFramebufferSwapWait` 5.03 秒超时的问题；实测 `setEnabled:0 -> display off` 从 **5,031 ms 降至 27 ms**。
- **持久化精简启动包与 `38 MACOS_ESP`**：
  - 生成了 3.15 MiB 的 Android boot v4 镜像（兼容原机 96 MiB `boot` 分区格式）与 3.29 MiB 的 v2 镜像，以及 1.00 GiB 4K 扇区 FAT32 `MACOS_ESP` 镜像（含 Sparse 格式）并通过真机启动验证。

---

## 目录结构

```text
.
├── configs/
│   └── unixnu.toml                         # macOS_ESP 使用的 UniXNU 启动配置
├── docs/
│   ├── HANDOFF_REPORT.md                   # 项目完整交接报告
│   ├── USAGE.md                            # 使用、构建、刷写与排错教程
│   └── piano-12g-256g-triple-boot-plan.md  # 三系统分区与部署方案
├── manifests/
│   ├── manifest-v4g.json                   # v4g 持久化启动包 SHA-256 与分区几何清单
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
│   ├── compile-policy-and-daemon.py        # 编译 Sm8750Policy 与 piano-display-sleep
│   ├── compile-piano-touch-backlight.py    # 编译 PianoTouch 与 PianoBacklight
│   ├── build-stage2-full-piano.py          # 构建完整 RAM 镜像与 ESP 目录树（含 vbl=1 修复）
│   ├── build-stage2-gpu-piano.py           # Stage 2 GPU 阶段构建脚本
│   ├── build-stage2-piano.py               # Stage 2 UFS 阶段构建脚本
│   ├── build-v4g-boot-and-esp.py           # 生成精简 v4/v2 boot 镜像 + 1 GiB 4K FAT32 ESP + Sparse
│   ├── link-stage1-kc.py                   # Stage 1 Kernel Collection 链接脚本
│   ├── pack-stage1-ram-image.py            # Stage 1 RAM 启动镜像打包
│   ├── pack-stage2-ram-image.py            # Stage 2 RAM 启动镜像打包
│   ├── piano-state-diag.pl                 # 设备状态诊断脚本
│   └── host/
│       ├── write_esp_via_adb.py            # Recovery ADB 写入 MACOS_ESP（带 GPT 与冷读校验）
│       ├── verify_esp_boot_v4g.py          # fastboot boot 验证从 ESP 启动
│       ├── piano-usb-control.py            # USB 串口/控制辅助工具
│       └── diag_issues.py                  # Windows 串口诊断封装（WinSerial）
├── NOTICE.md                               # 上游引用、致谢与免责声明
└── README.md
```

---

## 关于 Windows 启动菜单的说明

`piano-uefi-A-bundled.fd` 虽已包含上游的 `0011-UniXNULib-windows-tile.patch`（会自动扫描并显示 `Windows` 图标），但当前 `Mu-Silicium-piano` 编译配置注释掉了 `AcpiTableDxe` / `AcpiPlatformDxe` 及全部 ACPI 表（`FACP`、`MADT`、`GTDT`、`MCFG` 均不存在），因此**暂不支持直接从该图标链式启动 WOA Windows**。推荐在 Android 侧使用 KernelSU「Piano 多系统」模块分别为 Android、WOA Windows 与 macOS 配置独立 `boot` 镜像切换。

---

## 引用与致谢（References & Credits）

本项目基于并引用了以下优秀开源项目的成果（详见 [NOTICE.md](NOTICE.md)）：

1. **[UniXNU-xiaomipad8pro](https://github.com/lenzhang/UniXNU-xiaomipad8pro)**（commit `db63836`）
   - 提供 Xiaomi Pad 8 Pro (`piano`) 的 UniXNU 框架、UEFI 引导、内核补丁与基础驱动工程。
2. **[onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos)**（commit `f28ed30`）
   - 提供 SM8750 平台适配参考、`NativeGopDisplay`、`Sm8750Policy` 及预编译参考组件思路。
   - 本项目中 `native-gop-display-vbl=1` 的根因定位参考了其 `NativeGopDisplay.cpp`、`GopRefresh.h` 与 `SwapChainTimeline.h` 实现。
3. **Project Silicium / Mu-Silicium**
   - 提供高通 SM8750 平台的 EDK II UEFI 固件构建基础。

---

## 风险提示

刷写分区与修改引导存在变砖或数据丢失风险。执行任何写盘或 `fastboot` 操作前，请务必：
- 完整备份原机 `boot_a/b`、`vendor_boot_a/b`、`init_boot_a/b` 与 GPT 分区表。
- 严格核对目标分区名、LBA 起始地址、扇区大小（4096 B）与写入后冷读 SHA-256。
- **切勿误动** Windows 分区（`ESP`/`MSR`/`OS`）及用户数据分区。
