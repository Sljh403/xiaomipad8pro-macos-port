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
- **分区约定**：仅刷写 **`p38 MACOS_ESP`**（1.00 GiB 4K FAT32，LBA `52633344..52895487`）；保留 `p39 macos`（43 GiB APFS `26C62`）不重装；**绝不触碰 `p1–p37` 与 `boot_a/b`**。

---

## 2. 源码构建速查顺序（WSL2 / Linux）

将 `scripts/*.py` 与 `vendor-headers/PianoMcaScan_v2.h` 放入 `~/unixnu-work/piano-port/`，并准备好 `v1.1.0` 预构建软链（`prebuilt-kernel` / `prebuilt-userland` / `prebuilt-host-tools`）后依次执行：

```bash
cd ~/unixnu-work/piano-port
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

### 3.2 固化刷入 `MACOS_ESP`（推荐 Fastboot Sparse）
```powershell
fastboot getvar partition-size:MACOS_ESP   # 必须 0x40000000 (1 GiB)
Get-FileHash D:\macos\out\v6-persistent\esp-piano-macos-v6.simg -Algorithm SHA256
fastboot flash MACOS_ESP D:\macos\out\v6-persistent\esp-piano-macos-v6.simg
fastboot reboot
```
> 或进入 OrangeFox Recovery 运行 `python scripts/host/write_esp_v6_via_adb.py`（自动校验邻近分区哈希与 1 GiB 冷读 SHA-256）。

### 3.3 多系统引导与串口调试
- **多系统切换**：在 ColorOS KernelSU「Piano 多系统」中导入 3.15 MiB 的 `boot-piano-macos-v6-esp-v4.img`（此后只要更新 `MACOS_ESP`，无需重复更换此 boot 镜像）。
- **USB 串口**：`COM5` 为只读内核日志，`COM3` 为 root shell（PowerShell 打开必须启用 `DtrEnable=$true; RtsEnable=$true`，或使用 `python scripts/host/com3_run.py "<cmd>"`）。

更多细节（分区表、首次安装 `p39 macos`、开启液态玻璃、前后摄切换、OTG 排错与回退救砖）请见 **[docs/FLASHING_GUIDE.md](FLASHING_GUIDE.md)**。
