# Xiaomi Pad 8 Pro (`piano`) 原生 macOS 27.3 使用与复现教程

本教程面向已解锁 Bootloader、并具备基础 Linux/WSL 与 `fastboot`/`adb` 操作经验的用户，说明如何基于本仓库的脚本与补丁构建、部署、日常使用及排查 **Xiaomi Pad 8 Pro (`piano`, 12 GB + 256 GB, BOE 面板)** 的原生 macOS 27.3 (`26C62`) 系统。

> **风险提示**：本仓库不包含任何专有二进制、Apple 镜像、高通固件或设备备份。操作前请务必完整备份原机 `boot_a/b`、`vendor_boot_a/b`、`init_boot_a/b` 与 GPT 分区表，**严禁误动** Windows 分区（`ESP` / `MSR` / `OS`）与 Android `userdata`。

---

## 1. 硬件与分区前提

- **目标机型**：Xiaomi Pad 8 Pro (`piano`)，SM8750 / SM8750P，12 GB RAM + 256 GB UFS（4096 B 扇区）
- **面板与触控**：BOE (`gpio100=1`)，NT36532E 触控固件 `v0x13`
- **参考三系统分区布局（LUN 0 / `/dev/block/sda`，4096 B 扇区）**：

| 分区 | 名称 | LBA 范围 (4K) | 容量 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `p34` | `userdata` | `3632128..33778687` | 115 GiB | Android 数据（禁动） |
| `p35` | `ESP` | `33778688..33855487` | 300 MiB | Windows EFI 分区（禁动） |
| `p36` | `MSR` | `33855488..33859583` | 16 MiB | Windows MSR（禁动） |
| `p37` | `OS` | `33859584..52633343` | 71.62 GiB | Windows NTFS（禁动） |
| **`p38`** | **`MACOS_ESP`** | **`52633344..52895487`** | **1.00 GiB** | **macOS 专属 ESP（4K FAT32，标签 `PIANOESP`）** |
| **`p39`** | **`macos`** | **`52895488..64167679`** | **43.00 GiB** | **macOS APFS 系统与用户数据** |

---

## 2. 环境与上游仓库准备

### 2.1 主机工具
- **Windows**：`platform-tools`（`adb.exe`、`fastboot.exe`）、Python 3（串口调试需 `pyserial`）
- **WSL2 / Linux**：Python 3、`mtools`（`mformat`、`mcopy`、`minfo`）、clang/llvm 与上游构建依赖

### 2.2 上游源码
```bash
mkdir -p ~/unixnu-work && cd ~/unixnu-work
git clone https://github.com/lenzhang/UniXNU-xiaomipad8pro.git
git -C UniXNU-xiaomipad8pro checkout db63836

git clone https://github.com/yzddmr6/onepluspad-2pro-macos.git
git -C onepluspad-2pro-macos checkout f28ed30
```

将本仓库的增量补丁应用到 `UniXNU-xiaomipad8pro/firmware/patches/`：
- `patches/darwinboot/0006-DarwinBoot-relax-cpusubtype-flags.patch`
- `patches/darwinboot/0007-DarwinBoot-allow-project-ramdisk.patch`
- `patches/unixnu/0013-UniXNULib-bootguard-bypass-opt-out.patch`

---

## 3. 构建流程概览（`v4g` 基线）

将 `scripts/*.py` 放入 `~/unixnu-work/piano-port/` 后，核心构建顺序如下：

1. **编译 `Sm8750Policy` 与 `piano-display-sleep` 守护进程**（电源键息屏/亮屏）：
   ```bash
   python3 ~/unixnu-work/piano-port/compile-policy-and-daemon.py
   ```
2. **编译 `PianoTouch` 与 `PianoBacklight`**（原生触控与双 KTZ8866 背光）：
   ```bash
   python3 ~/unixnu-work/piano-port/compile-piano-touch-backlight.py
   ```
3. **打包完整 RAM 启动镜像与 ESP 目录树**（包含 `native-gop-display-vbl=1` 修复）：
   ```bash
   python3 ~/unixnu-work/piano-port/build-stage2-full-piano.py
   ```
   > **注意**：`piano` 缺少 OnePlus 的 `Sm8750Dpu` 硬件 vsync，务必保留启动参数 **`native-gop-display-vbl=1`**，否则息屏时 `IOMobileFramebufferSwapWait` 会超时 5.03 秒，导致黑屏后背光滞留 5 秒。
4. **生成精简 UEFI `boot` 镜像（v4 + v2）与 1.00 GiB 4K FAT32 `MACOS_ESP` 镜像（含 Sparse）**：
   ```bash
   python3 ~/unixnu-work/piano-port/build-v4g-boot-and-esp.py
   ```
   生成产物（位于 `out/v4g-persistent/`）：
   - `boot-piano-macos-v4g-esp-v4.img`（**3.15 MiB**，Android boot v4，匹配原机 `boot_a.img` 格式，供 KSU「Piano 多系统」使用）
   - `boot-piano-macos-v4g-esp-v2.img`（**3.29 MiB**，Android boot v2，适合 `fastboot boot` RAM 测试）
   - `esp-piano-macos-v4g.img`（**1.00 GiB**，4K 扇区 FAT32 原始镜像）
   - `esp-piano-macos-v4g.simg`（**108.08 MiB**，Android Sparse v1.0 格式，用于 Recovery 快速刷写）

---

## 4. 刷写 `MACOS_ESP` 分区（安全方式）

推荐通过 **OrangeFox Recovery ADB** 刷写（仅写入 `/dev/block/sda38`，约 2 秒完成，自动校对 GPT 不变性与冷读 SHA-256）：

1. 平板重启进入 OrangeFox Recovery 并连接电脑，确认 `adb devices` 可见设备 `12998395`。
2. 运行安全刷写脚本（执行前请核对脚本内的镜像路径与目标 SHA-256）：
   ```powershell
   python scripts/host/write_esp_via_adb.py
   ```
3. 确认输出包含：
   - `/dev/block/by-name/MACOS_ESP -> /dev/block/sda38`
   - 冷读 SHA-256 与本地 `esp-piano-macos-v4g.img` 完全一致
   - GPT 头、`sda37`（Windows `OS`）、`sda39`（macOS APFS）哈希前后完全一致

---

## 5. 启动与日常三系统切换

### 5.1 先用 `fastboot boot` 做非破坏性验证
进入 ABL fastboot 后，先确认 `is-userspace: no` 与 `product: piano`：
```powershell
fastboot devices
fastboot getvar is-userspace
fastboot getvar product
fastboot boot out\v4g-persistent\boot-piano-macos-v4g-esp-v2.img
```
UEFI 会自动跳过 Windows 的 `35 ESP`，读取 `38 MACOS_ESP` 中的 `EFI/UniXNU/unixnu.toml`，倒计时 3 秒后进入 macOS 27.3 桌面（实测约 55.5 秒）。

### 5.2 在 KSU「Piano 多系统」中切换三系统
由于当前 `piano-uefi-A-bundled.fd` 未包含 ACPI 表（仅支持 DeviceTree/ADT 的 macOS/Linux，**不能直接用菜单里的 Windows 图标启动 WOA Windows**），建议继续使用 KernelSU「Piano 多系统」分别切换：
- **Android (ColorOS)**：原机 `boot_a`
- **Windows (WOA)**：原本带完整 ACPI 表的 WOA 专用 UEFI 镜像
- **macOS 27.3**：导入 **`boot-piano-macos-v4g-esp-v4.img`**（3.15 MiB；若多系统模块不识别 v4 头，再换用 **`boot-piano-macos-v4g-esp-v2.img`**）

---

## 6. 后续更新与日常调试

- **只改 macOS 内核参数 / kext / 用户态时**：只需重新生成并刷写 `38 MACOS_ESP`（`esp-piano-macos-v4g.simg`），通常**不需要**重刷 3.15 MiB 的 UEFI `boot` 镜像。
- **USB 串口与调试通道**：
  - `COM5`：内核调试日志输出（**只读，不是交互式 Shell**）
  - `COM3`：macOS root 交互式 Shell
  - `COM4`：USB HID
  - `en1`：USB NCM 调试网卡
- **辅助工具**：
  - `scripts/host/verify_esp_boot_v4g.py`：验证从 `MACOS_ESP` 启动并读取 `COM3` 关键状态
  - `scripts/host/piano-usb-control.py` / `scripts/host/diag_issues.py`：Windows 侧串口与诊断封装
  - `scripts/piano-state-diag.pl`：macOS 侧状态诊断

---

## 7. 常见问题排查（FAQ）

1. **按电源键黑屏后背光要亮 5 秒才灭？**
   - 检查 `configs/unixnu.toml` 与生成的 ADT 中是否保留了 `native-gop-display-vbl=1`。
2. **启动菜单里看到了 Windows 图标，但点了进不去 / 蓝屏？**
   - 正常现象。`piano-uefi-A-bundled.fd` 已内置 `0011-UniXNULib-windows-tile.patch` 会自动扫描 `bootmgfw.efi`，但固件本身未编译 ACPI 表（无 `FACP` / `MADT` / `GTDT` / `MCFG`）。请通过 KSU「Piano 多系统」切换到 WOA 专用镜像进入 Windows。
3. **修改前想回退怎么办？**
   - 始终保留上一版已验证的黄金 RAM 启动镜像备份（如 `boot-piano-macos-26c62-full-v4g-backup.img`）及原机 `boot_a.img`、`sda-gpt-post-create.bin`。
