# Xiaomi Pad 8 Pro (`piano`) 原生 macOS 27.3 移植项目交接报告

> **生成时间**：2026-12-24  
> **目标设备**：Xiaomi Pad 8 Pro (`piano`) / SM8750 (SM8750P) / 12 GB RAM + 256 GB UFS / 序列号 `12998395` / BOE 屏幕 (`gpio100=1`, NT36532E FW `v0x13`)  
> **系统布局**：ColorOS (port) + KernelSU（「Piano 多系统」模块）+ WOA Windows + 原生 macOS 27.3 (`26C62`) 三系统共存

---

## 1. 当前总体状态

项目已进入 **可用桌面 + 持久化独立 ESP 启动完成** 阶段，当前基线版本为 **`v4g`**（已真机实测通过）：

- **17 个原生驱动/功能已全部就绪并真机验证**：
  - Adreno 830 Metal GPU (`3200×2136` 120 Hz 正立显示)
  - WCN7860 Wi-Fi 7 (`en0`)、蓝牙 5.4、Iris VPU 3.5 HEVC 4K 10-bit 硬解
  - 硬件 RTC (`sm8750-rtc-sdam-offset=0x72`，北京时间准确流动)
  - USB-C Gadget (`COM5` 内核串口日志、`COM3` root shell、`COM4` HID、`en1` NCM)
  - 物理按键（`ErhaiButtons` 已针对 `piano` 交换音量+/-）、温控与空闲降频降耗
  - 原生双 IC 背光（`PianoBacklight`，2× KTZ8866 + `ErhaiBacklight` 代理，`PianoBacklightNativeV1`）
  - 原生触控（`PianoTouch`，NT36532E，单指/双指滚动捏合旋转/三指调度中心均正常）
- **Bug #1（电源键息屏/亮屏 + 5 秒背光滞留）已彻底修复并经用户实测确认**：
  - `v4f` 适配 `Sm8750Policy` (`sm8750-policy-powerkey-action=1`) + 零轮询 arm64 守护进程 `/opt/erhai/libexec/piano-display-sleep` (`org.erhai.piano-display-sleep.plist`)。
  - `v4g` 定位并修复黑屏后背光滞留 5 秒的根因：`NativeGopDisplay` 默认 `native-gop-display-vbl=2` (`fVblIdleStop=true`)，在 `piano` 无 `Sm8750Dpu` 硬件 vsync 时导致 `IOMobileFramebufferSwapWait` 超时 5.03 秒；改为 **`native-gop-display-vbl=1`** 后，`setEnabled:0 -> display off` 从 **5,031 ms 降至 27 ms**（松手到背光灭共 137 ms），亮屏 1 ms。
- **`v4g` 持久化精简启动包与 `38 MACOS_ESP` 分区已刷入并真机启动验证**：
  - 精简 UEFI `boot` 镜像（仅 ~3.2 MiB，远小于 96 MiB `boot` 分区）+ 1.00 GiB FAT32 `MACOS_ESP`（4096 B 扇区）已写入 `/dev/block/sda38` 并通过冷读 SHA-256 校验与 `fastboot boot` 端到端启动验证（55.5 s 进桌面）。
  - `boot_a/b`、Windows 分区（`35 ESP`、`36 MSR`、`37 OS`）以及 macOS 用户数据分区（`39 macos`）全程未修改，GPT 哈希前后完全一致。

---

## 2. 关键分区表（LUN 0 / `/dev/block/sda`，4096 B 扇区）

| 分区 | 名称 | LBA 范围 (4K) | 容量 | 用途 / 约束 |
| :--- | :--- | :--- | :--- | :--- |
| `p34` | `userdata` | `3632128..33778687` | 115 GiB | Android 数据（**禁动**） |
| `p35` | `ESP` | `33778688..33855487` | 300 MiB | Windows EFI 分区（**禁动**） |
| `p36` | `MSR` | `33855488..33859583` | 16 MiB | Windows MSR（**禁动**） |
| `p37` | `OS` | `33859584..52633343` | 71.62 GiB | Windows NTFS（**禁动**） |
| **`p38`** | **`MACOS_ESP`** | **`52633344..52895487`** | **1.00 GiB** | **macOS 专属 ESP（已刷入 `v4g` 4K FAT32，标签 `PIANOESP`）** |
| **`p39`** | **`macos`** | **`52895488..64167679`** | **43.00 GiB** | **macOS APFS 系统与用户数据（禁动）** |

---

## 3. 核心产物与备份清单

### A. `v4g` 持久化启动包（`c:\antigravity work space\macos\out\v4g-persistent\`）

| 文件名 | 大小 | 说明 | SHA-256（前 16 位） |
| :--- | :--- | :--- | :--- |
| `boot-piano-macos-v4g-esp-v4.img` | 3.15 MiB (`3,301,376 B`) | **主力 `boot` 镜像**（Android boot v4，匹配原机 `boot_a.img`：`header_size=1584`, `pagesize=4096`, `ramdisk_size=0`, `signature_size=0`, `os_version=0x0`），供 KSU「Piano 多系统」使用 | `031904e801e4bee9` |
| `boot-piano-macos-v4g-esp-v2.img` | 3.29 MiB (`3,452,928 B`) | Android boot v2 镜像（4096 B 空 ramdisk + `piano-boot.dtb`），已验证 `fastboot boot` 从 ESP 启动 | `983f8e7aaeacbf35` |
| `esp-piano-macos-v4g.img` | 1.00 GiB (`1,073,741,824 B`) | 4K 扇区 FAT32 原始镜像（已刷入 `sda38` 并冷读校验一致） | `a7038bc3645f8088` |
| `esp-piano-macos-v4g.simg` | 108.08 MiB (`113,329,128 B`) | 上述 ESP 镜像的 Android Sparse v1.0 格式（用于 Recovery 快速写入） | `26c1edb01f35cfa9` |
| `manifest-v4g.json` | 1.7 KB | 完整 SHA-256 与分区几何清单 | — |

### B. 黄金 RAM 启动镜像备份（`c:\antigravity work space\macos\out\`）

- `boot-piano-macos-26c62-full-v4g-backup.img`（174.29 MiB，最新已验证 `v4g`，SHA-256 `f7d77ce299d18668...`）
- `boot-piano-macos-26c62-full-v4d-backup.img`（174.29 MiB，回退备份）
- `boot-piano-macos-26c62-full-v3-backup.img`（174.29 MiB，回退备份）
- `boot-piano-macos-26c62-stage2-gpu-ram.img`（165.29 MiB，早期可用基线）
- `boot-piano-macos-26c62-full-ram.img`（174.29 MiB，当前工作副本，与 `v4g-backup` 相同）

### C. 原机分区与 GPT 备份（`c:\antigravity work space\macos\backups\boot-images\`）

- `boot_a.img` / `boot_b.img` (96 MiB)、`vendor_boot_a/b.img`、`init_boot_a/b.img`、`recovery_a/b.img`、`dtbo_a/b.img`、`uefi_a/b.img`、`vbmeta*.img`
- `sda-gpt-head-1m.bin`（原始 GPT）、`sda-gpt-post-shrink.bin`、`sda-gpt-post-create.bin`（当前最新 GPT）

---

## 4. 关键构建与运维脚本

### WSL 侧（`/home/SLJH0403/unixnu-work/`）
- 上游仓库：`UniXNU-xiaomipad8pro`
  - 已编译 UEFI FD：`out/fd/piano-uefi-A-bundled.fd`
- 移植脚本目录：`piano-port/`
  - `compile-policy-and-daemon.py`：编译 `Sm8750Policy` + `piano-display-sleep`
  - `compile-piano-touch-backlight.py`：编译 `PianoTouch` + `PianoBacklight`
  - `build-stage2-full-piano.py`：生成完整 RAM 启动镜像与 `stage2-macos-esp-full/` 目录（**务必保留 `native-gop-display-vbl=1`**）
  - `build-v4g-boot-and-esp.py`：从黄金 `v4g` 镜像构建精简 v4/v2 boot 镜像 + 1 GiB 4K FAT32 ESP + Sparse 镜像

### Windows 侧
- Scratch 目录：`C:\Users\13524\.gemini\antigravity\brain\46d2ff76-3d3c-4560-9a36-ef29a4cbc9f8\scratch\`
  - `build-v4g-boot-and-esp.py`（与 WSL 同步）
  - `write_esp_via_adb.py`：通过 OrangeFox Recovery `adb -s 12998395` 将 sparse ESP 写入 `/dev/block/sda38` 并做 GPT 不变性 + 冷读 SHA-256 校验（~2 秒完成）
  - `verify_esp_boot_v4g.py`：验证 `fastboot boot` 从 `MACOS_ESP` 启动并检查 `COM3` 状态
  - `diag_issues.py`：`WinSerial` 串口工具封装
- 工具路径：`C:\Program Files\platform-tools\fastboot.exe`、`adb.exe`（设备序列号 `12998395`）

---

## 5. 已知重要结论：关于 `v2` / `v4` 的 Windows 启动菜单

- `boot-piano-macos-v4g-esp-v2.img` 与 `boot-piano-macos-v4g-esp-v4.img` 内嵌的是**同一个** `piano-uefi-A-bundled.fd`。
- 固件已包含 `0011-UniXNULib-windows-tile.patch`，开机时会自动扫描 FAT 分区中的 `\EFI\Microsoft\Boot\bootmgfw.efi`，因此菜单上会**自动显示 Windows 图标**。
- **重要限制**：经核对 `Mu-Silicium-piano` 的 `piano.fdf` 与解压校验 FD 内容，该 UEFI **注释掉了 `AcpiTableDxe` / `AcpiPlatformDxe` 及全部 ACPI 表**（无 `FACP` / `MADT` / `GTDT` / `MCFG`），专为 DeviceTree/ADT 的 macOS/Linux 编译。从该磁贴直接链式启动 WOA Windows 大概率会蓝屏/重启。
- **推荐三系统切换方式**：继续在 KSU「Piano 多系统」中为 ColorOS (`boot_a`)、WOA Windows（原带完整 ACPI 的 UEFI 镜像）、macOS 27.3 (`boot-piano-macos-v4g-esp-v4.img`) 分别配置独立镜像切换。

---

## 6. 安全边界与新对话操作规范

1. **严禁使用虚拟机**在平板上跑 macOS。
2. **严禁未经用户明确确认修改**以下分区：`p1–p36`、`p35 ESP` (Windows)、`p36 MSR`、`p37 OS` (Windows)、`p39 macos` (APFS 用户数据)、`boot_a/b`、ABL、KSU 配置。
3. 执行任何 `fastboot` 命令前，先跑 `fastboot devices` 并确认 `is-userspace: no` 和 `product: piano`；未经用户明确同意不得执行 `fastboot flash boot`。
4. **必须保留 `native-gop-display-vbl=1`**，否则息屏会重新出现 5 秒背光滞留。
5. 后续只修改 macOS kext / boot-args / 用户态时，**只需要更新 `38 MACOS_ESP`**（通过 OrangeFox Recovery `adb` + `write_esp_via_adb.py` 只需 2 秒），通常**不需要重刷 3.15 MiB 的 UEFI `boot` 镜像**。
6. **不要混用** OnePlus `erhai` 专用板级驱动到 `piano` 上。
7. `COM5` 仅内核调试日志输出，不是交互式 Shell；交互式命令走 `COM3`，进入 fastboot 走 `adb reboot bootloader` 或物理按键。

---

## 7. 新对话可直接接手的下一步

新开对话后，只需把本文件（`c:\antigravity work space\macos\HANDOFF_REPORT.md`）提供给助手，即可直接推进以下任一事项：

1. **测试 KSU「Piano 多系统」独立三启**：
   - 将 `out\v4g-persistent\boot-piano-macos-v4g-esp-v4.img`（3.15 MiB）导入「Piano 多系统」测试；若工具不识别 v4 头，再换用 `boot-piano-macos-v4g-esp-v2.img`（3.29 MiB）。
2. **继续逐个修复 macOS 剩余 Bug（Bug #2+）**：
   - 保持 `v4g` 备份不变，新版本按 `v4h`、`v4i`…递增，先 `fastboot boot` RAM 测试验证，确认后再同步更新 `38 MACOS_ESP`。
3. **（可选）探索真正的单 UEFI 双启 macOS + WOA Windows**：
   - 如需在同一个启动菜单里直接进 WOA Windows，需单独评估为 `piano-uefi` 补齐 ACPI 表或基于现有 WOA UEFI 链式整合。
