# Xiaomi Pad 8 Pro (`piano`) 原生 macOS 27.3 (`v6 / v1.1.0`) 快速使用与复现索引

> **正在寻找从零备份、源码构建到安全刷入的保姆级完整步骤？**  
> 请直接阅读 **[docs/FLASHING_GUIDE.md](FLASHING_GUIDE.md)**，本页作为精简版操作速查表保留。

---

## 1. 当前主力版本信息（`v6-liquid-glass-v1.1.0`）

- **目标机型**：Xiaomi Pad 8 Pro (`piano`)，SM8750，12 GB RAM + 256 GB UFS（4K 扇区），BOE NT36532E `3200×2136` 120 Hz。
- **上游版本**：
  - `yzddmr6/onepluspad-2pro-macos` **`v1.1.0`** (`7e6ee045`)
  - `yzddmr6/TurnipMetal` **`39d81f482b9b9487c342f113470ca6cd59a47a90`**
  - `lenzhang/UniXNU-xiaomipad8pro` **`db63836`**
- **分区约定**：支持单系统手动改分区双系统（`p35 MACOS_ESP` + `p36 macos`）或三系统（`p38 MACOS_ESP` + `p39 macos`）；升级驱动仅刷写 **`MACOS_ESP`**（1.00 GiB 4K FAT32），保留 `macos` APFS 系统卷不重装，**绝不触碰无关分区与 `boot_a/b`**。
- **最新功能亮点（2027-01-01）**：已内置 `AppleSMC` 功耗修复（`PerfPowerServices` `0% CPU`、待机 `~2.2 W`）、PD 9V 快充满电流修复（Fixed 9V `14.1 W` / 净充 `+10.4 W`，PPS 最高 `22.5 W`）及 5 秒同步电池遥测。

---

## 2. 源码构建速查顺序（WSL2 / Linux）

先准备好私有输入清单（见 [docs/FLASHING_GUIDE.md §3.1.1](FLASHING_GUIDE.md)），将 `scripts/*.py` 与 `vendor-headers/PianoMcaScan_v2.h` 放入 `$UNIXNU_WORK_ROOT/piano-port/`（默认 `~/unixnu-work/piano-port/`），并准备好 `v1.1.0` 预构建软链（`prebuilt-kernel` / `prebuilt-userland` / `prebuilt-host-tools`）后依次执行：

```bash
export UNIXNU_WORK_ROOT="$HOME/unixnu-work"
export PIANO_WIN_ROOT="/mnt/c/antigravity work space/macos"   # Windows 挂载侧固件/输出根目录，按本机修改
cd "$UNIXNU_WORK_ROOT/piano-port"
python3 compile-piano-touch-backlight.py
python3 compile-piano-thermal.py
python3 compile-piano-power-audio.py
python3 compile-piano-sensors.py
python3 compile-policy-and-daemon.py
python3 compile-piano-dwc3.py
python3 compile-piano-usbhost.py
python3 compile-piano-camera.py
python3 compile-piano-camera-extension.py
python3 compile_piano_buttons_v110.py
python3 compile_piano_dpu_v110.py
python3 compile_sm8750_gpu_v110.py
python3 compile-sm8750-rotated.py

export DEVICE_SERIAL="<你的8位设备序列号>"
export DEVICE_CHIP_ID="00000000${DEVICE_SERIAL}"
python3 build-stage2-full-piano.py
python3 build-v6-boot-and-esp.py
```

---

## 3. 验证与刷入速查

### 3.1 非破坏性 RAM 启动验证（必做）
```powershell
fastboot devices
fastboot getvar product        # 必须 piano
fastboot getvar is-userspace   # 必须 no
fastboot boot D:\macos\out\boot-piano-macos-26c62-full-ram.img
```
> 进桌面后请依次核验显示/Liquid Glass、触控/按键/旋转、音频/Wi-Fi/蓝牙、OTG 热拔插、前后双摄，以及 **PD 9V 快充 + 状态栏 5 秒同步功耗（`PerfPowerServices` `~0% CPU`）**。

### 3.2 固化刷入 `MACOS_ESP`（推荐 Fastboot Sparse）
```powershell
fastboot getvar partition-size:MACOS_ESP   # 必须 0x40000000 (1 GiB)
Get-FileHash D:\macos\out\v6-persistent\esp-piano-macos-v6.simg -Algorithm SHA256
fastboot flash MACOS_ESP D:\macos\out\v6-persistent\esp-piano-macos-v6.simg
fastboot reboot
```
> **仅限三系统 `sda38` 布局**：若你的 `MACOS_ESP` 位于 `sda38`，也可进入 OrangeFox Recovery 运行 `python scripts/host/write_esp_v6_via_adb.py`（自动校验邻近分区哈希与 1 GiB 冷读 SHA-256）。**双系统用户（`sda35`）请直接使用上面的 `fastboot flash MACOS_ESP`**。

> **安全提醒**：默认 `configs/unixnu.toml` 开启了 `rootauth=0`、`sm8750-usb-shell=1` 并配合自动登录 `piano/piano`（插线即 root shell），日常稳定后建议关闭并设置密码。

### 3.3 多系统引导与串口调试
- **多系统切换**：在 ColorOS KernelSU「Piano 多系统」中导入 3.15 MiB 的 `boot-piano-macos-v6-esp-v4.img`（此后只要更新 `MACOS_ESP`，无需重复更换此 boot 镜像）。
- **USB 串口**：`COM5` 为只读内核日志，`COM3` 为 root shell（PowerShell 打开必须启用 `DtrEnable=$true; RtsEnable=$true`，或使用 `python scripts/host/com3_run.py "<cmd>"`）。

更多细节（分区表、首次安装 `p39 macos`、开启液态玻璃、前后摄切换、OTG 排错与回退救砖）请见 **[docs/FLASHING_GUIDE.md](FLASHING_GUIDE.md)**。
