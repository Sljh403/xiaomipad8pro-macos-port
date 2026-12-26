# Xiaomi Pad 8 Pro (`piano`) 原生 macOS 27.3 使用与复现教程

本教程面向已解锁 Bootloader、并具备基础 Linux/WSL 与 `fastboot`/`adb` 操作经验的用户，说明如何基于本仓库的脚本与补丁构建、部署、日常使用及排查 **Xiaomi Pad 8 Pro (`piano`, 12 GB + 256 GB, BOE 面板)** 的原生 macOS 27.3 (`26C62`) 系统。

> **风险提示**：本仓库不包含任何专有二进制、Apple 镜像、高通固件或设备备份。操作前请务必完整备份原机 `boot_a/b`、`vendor_boot_a/b`、`init_boot_a/b` 与 GPT 分区表，**严禁误动** Windows 分区（`ESP` / `MSR` / `OS`）、Android `userdata` 与已装好的 macOS `p39 macos` 分区。

---

## 1. 硬件与分区前提

- **目标机型**：Xiaomi Pad 8 Pro (`piano`)，SM8750 / SM8750P，12 GB RAM + 256 GB UFS（4096 B 扇区）
- **面板与触控**：BOE (`gpio100=1`)，`3200×2136` 120 Hz，NT36532E 触控固件 `v0x13`
- **参考三系统分区布局（LUN 0 / `/dev/block/sda`，4096 B 扇区）**：

| 分区 | 名称 | LBA 范围 (4K) | 容量 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `p34` | `userdata` | `3632128..33778687` | 115 GiB | Android 数据（禁动） |
| `p35` | `ESP` | `33778688..33855487` | 300 MiB | Windows EFI 分区（禁动） |
| `p36` | `MSR` | `33855488..33859583` | 16 MiB | Windows MSR（禁动） |
| `p37` | `OS` | `33859584..52633343` | 71.62 GiB | Windows NTFS（禁动） |
| **`p38`** | **`MACOS_ESP`** | **`52633344..52895487`** | **1.00 GiB** | **macOS 专属 ESP（4K FAT32，标签 `PIANOESP`）** |
| **`p39`** | **`macos`** | **`52895488..64167679`** | **43.00 GiB** | **macOS APFS 系统与用户数据（保留 `26C62`，禁动）** |

---

## 2. 环境与上游仓库准备

### 2.1 主机工具
- **Windows**：`platform-tools`（`adb.exe`、`fastboot.exe`）、Python 3
- **WSL2 / Linux**：Python 3、`mtools`（`mformat`、`mcopy`、`minfo`）、`clang`/`llvm`、`lld`、`zstd` 与上游构建依赖

### 2.2 上游源码与预构建包
```bash
mkdir -p ~/unixnu-work && cd ~/unixnu-work
git clone https://github.com/lenzhang/UniXNU-xiaomipad8pro.git
git -C UniXNU-xiaomipad8pro checkout db63836

git clone https://github.com/yzddmr6/onepluspad-2pro-macos.git
git -C onepluspad-2pro-macos checkout v0.16.0
```

从上游 `v0.16.0` Release 下载 `erhai-prebuilt-kernel.tar.zst` 与 `erhai-prebuilt-userland.tar.zst`，校验 SHA-256 后解压至 `~/unixnu-work/piano-port/work/prebuilt-kernel-v0.16.0` 与 `prebuilt-userland-v0.16.0`，并建立软链：
```bash
ln -sfn prebuilt-kernel-v0.16.0 ~/unixnu-work/piano-port/work/prebuilt-kernel
ln -sfn prebuilt-userland-v0.16.0 ~/unixnu-work/piano-port/work/prebuilt-userland
```

将本仓库的增量补丁应用到 `UniXNU-xiaomipad8pro/firmware/patches/`：
- `patches/darwinboot/0006-DarwinBoot-relax-cpusubtype-flags.patch`
- `patches/darwinboot/0007-DarwinBoot-allow-project-ramdisk.patch`
- `patches/unixnu/0013-UniXNULib-bootguard-bypass-opt-out.patch`

> **禁止直接改脏上游仓库**：所有针对 `piano` 的补丁均在 `~/unixnu-work/piano-port/work/kext-build/` 临时副本内执行，上游仓库保持干净 tag。

---

## 3. 构建流程概览（`v6` / 上游 `v0.16.0` 同步版）

将 `scripts/*.py` 放入 `~/unixnu-work/piano-port/` 后，按以下顺序构建各驱动与完整镜像：

1. **编译 `PianoPower` 与 `PianoAudio`**（ADSP 电源/电池 + 4× FS19xx 扬声器 + VA DMIC 麦克风）：
   ```bash
   python3 ~/unixnu-work/piano-port/compile-piano-power-audio.py
   ```
2. **编译 `PianoSensors`**（ADSP SSC 传感器，用于自动旋转与光感）：
   ```bash
   python3 ~/unixnu-work/piano-port/compile-piano-sensors.py
   ```
3. **编译 `PianoTouch` 与 `PianoBacklight`**（含 `v0.16.0` 服务名 `sm8750-touch` / `sm8750-backlight`）：
   ```bash
   python3 ~/unixnu-work/piano-port/compile-piano-touch-backlight.py
   ```
4. **编译 `Sm8750Policy` 与 `piano-display-sleep`**（电源键秒息屏/秒唤醒 + `v0.16.0` 定时唤醒）：
   ```bash
   python3 ~/unixnu-work/piano-port/compile-policy-and-daemon.py
   ```
5. **编译 `Sm8750Gpu`（`v0.16.0` 适配版）**（双队列 + OpenGL/OpenCL `GpuWindows` + `AGXAccelerator.PerformanceStatistics` + `IOGPUDeviceUserClient` + `sgx` + `PianoPower` 兼容桩）：
   ```bash
   python3 ~/unixnu-work/piano-port/compile_sm8750_gpu_v016.py
   ```
6. **编译 `Sm8750Dpu` 与 `NativeGopDisplay`（`v0.16.0` 适配版）**（锁定 BOE 120 Hz、`SM8750_DPU_EXTERNAL=0`、`gColdConfigured=0`、`rotshot` 旋转截图）：
   ```bash
   python3 ~/unixnu-work/piano-port/compile_piano_dpu_v016.py
   ```
7. **编译定制 `sm8750-rotated`**（支持 120 Hz 四向旋转过渡动画）：
   ```bash
   python3 ~/unixnu-work/piano-port/compile-sm8750-rotated.py
   ```
8. **构建完整 `v6` RAM 测试镜像与 ESP 目录树**（链接全部 21 个原生 kext、补丁重签 `TurnipMetal.bundle` v0.16.0 与小米固件、生成 Project TrustCache 并离线校验）：
   ```bash
   python3 ~/unixnu-work/piano-port/build-stage2-full-piano.py
   ```
9. **（实机验收通过后）生成持久化精简 UEFI `boot` 镜像（v4/v2）与 1.00 GiB `MACOS_ESP` 镜像**：
   - 当前持久化稳定版为 **`v5e`**（`build-v5e-boot-and-esp.py`），生成：
     - `boot-piano-macos-v5e-esp-v4.img`（**3.15 MiB**，Android boot v4，供 KSU「Piano 多系统」使用）
     - `boot-piano-macos-v5e-esp-v2.img`（**3.29 MiB**，Android boot v2，适合 `fastboot boot`）
     - `esp-piano-macos-v5e.img`（**1.00 GiB**，4K 扇区 FAT32 原始镜像）
     - `esp-piano-macos-v5e.simg`（Android Sparse v1.0 格式，用于 Recovery 快速刷写）

---

## 4. 先用 `fastboot boot` 做非破坏性验证

每次新版本（如 `v6`）必须先走 RAM 启动验收，**确认稳定后再持久化写入 `38 MACOS_ESP`**：

```powershell
fastboot devices
fastboot getvar is-userspace   # 必须返回 no
fastboot getvar product        # 必须返回 piano
fastboot boot out\boot-piano-macos-26c62-full-ram.img
```

---

## 5. 刷写 `MACOS_ESP` 分区（安全方式）

推荐通过 **OrangeFox Recovery ADB** 刷写（仅写入 `/dev/block/sda38`，约 2 秒完成，自动校验邻近分区哈希不变与 1 GiB 冷读 SHA-256）：

1. 平板重启进入 OrangeFox Recovery 并连接电脑，确认 `adb devices` 可见设备。
2. 运行安全刷写脚本（可通过环境变量覆盖 `DEVICE_SERIAL` / `V5E_OUT_DIR`）：
   ```powershell
   python scripts/host/write_esp_v5e_via_adb.py
   ```
3. 确认输出包含：
   - `/dev/block/by-name/MACOS_ESP -> /dev/block/sda38`
   - 1 GiB 冷读 SHA-256 与本地 `esp-piano-macos-v5e.img` 完全一致
   - GPT 头、`sda35`、`sda37`（Windows `OS`）、`sda39`（macOS APFS）哈希前后完全一致

---

## 6. 日常三系统切换与调试

- **三系统切换**：`configs/unixnu.toml` 已设 `timeout = 0`（开机直接进 macOS）。由于当前 `piano-uefi-A-bundled.fd` 未编译 ACPI 表，不能从 UniXNU 菜单直接启动 WOA Windows，请使用 Android 侧 KernelSU「Piano 多系统」在 ColorOS (`boot_a`)、WOA Windows 与 macOS (`boot-piano-macos-v5e-esp-v4.img`) 之间切换。
- **仅更新内核/驱动/用户态时**：只需重刷 `38 MACOS_ESP`，**无需重刷 3.15 MiB 的 UEFI `boot` 镜像**。
- **USB 串口与调试通道**：
  - `COM5`：内核调试日志输出（**只读**）
  - `COM3`：macOS root 交互式 Shell，可用 `python scripts/host/com3_run.py "uname -a"` 一键执行命令
  - `COM4`：USB HID；`en1`：USB NCM 调试网卡

---

## 7. 常见问题排查（FAQ）

1. **按电源键黑屏后背光滞留 5 秒才灭？**
   - 检查 `configs/unixnu.toml` 与 ADT 中是否保留 `native-gop-display-vbl=1` 与 `sm8750-dpu-cold=0`。
2. **`v6` 首次启动若因 LLCC 提前复位或异常？**
   - `v6` 开启了 `sm8750-llcc-early=1`；若实机异常，只需将 `build-stage2-full-piano.py` 中该参数改回 `sm8750-llcc-early=0` 重新打包即可回退。
3. **为什么不直接把系统升到上游 `v0.16.0` 的 macOS 27.3.1 (`26C91`)？**
   - 上游平板端换卷更新需要两份连续 24 GiB 空间，本机 `p39 macos` 总计 45.09 GB（剩余 14.71 GB），直接沿用现有 `26C62` 经逐项 ABI 审计完全兼容，无需重装系统。
4. **改坏了如何快速回退？**
   - 保留已验证的黄金 RAM 启动镜像备份（如 `boot-piano-macos-26c62-full-v5f-backup.img`）及原机 `boot_a.img`、`sda-gpt-post-create.bin`，随时可通过 `fastboot boot` 恢复或从 Recovery 刷回 `esp-piano-macos-v5e.simg`。
