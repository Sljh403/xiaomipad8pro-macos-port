# Xiaomi Pad 8 Pro (`piano`) 原生 macOS 27.3 (`v6 / v1.1.0`) 详细刷入与复现教程

本教程完整记录了在 **Xiaomi Pad 8 Pro (`piano`, 12 GB RAM + 256 GB / 512 GB UFS, SM8750, BOE NT36532E `3200×2136` 120 Hz 面板)** 上，从 **单系统（原厂 Android / HyperOS）手动改分区安装双系统** 或 **三系统升级** 的全流程：包含环境准备、必做备份、`sgdisk` 手动改分区、`SHNGDATA` 系统盘刷入、源码编译打包、非破坏性 RAM 启动验收、安全固化写入 **`MACOS_ESP`** 与多系统切换配置。

> **安全红线（操作前必读）**
> 1. **禁止使用 `fastboot flash boot_a` / `fastboot flash boot_b` 刷入 macOS 镜像**！原生 macOS 通过独立分区 `MACOS_ESP`（双系统 `p35` / 三系统 `p38`，**精确 1.00 GiB / `0x40000000`**）+ 3.15 MiB 精简 UEFI `boot` 镜像引导，绝不覆盖 Android 主槽。
> 2. **严禁改动无关分区**：单系统手动改分区时**严禁碰 `p1–p33`（含 `super`）**；三系统或已有 macOS 升级时，切勿误碰 `p1–p37` 以及已装好系统的 `macos` 分区（升级内核/驱动只需重刷 `MACOS_ESP`）。
> 3. **先 RAM 验证，再固化刷盘**：任何新构建必须先用 `fastboot boot`（纯内存临时启动，断电即恢复）完整验收后，才能写入 `MACOS_ESP`。
> 4. **本仓库不含专有二进制**：不包含 Apple macOS 镜像、高通固件、`boot` 镜像、ESP 镜像或个人设备密钥/校准文件，需按第 2–3 章的私有输入清单自行提取/编译生成。
> 5. **开发态安全默认提示**：默认配置 `configs/unixnu.toml` 启用了 `rootauth=0`、`sm8750-usb-shell=1` 并配合免密自动登录（`piano/piano`），相当于**插 USB 线即拥有 root shell**。日常使用建议在确认稳定后改回 `rootauth=1`、`sm8750-usb-shell=0` 并设置登录密码。

---

## 1. 硬件、固件前提与必做备份

### 1.1 目标设备与软件前提
- **机型**：Xiaomi Pad 8 Pro (`piano`)，12 GB RAM + 256 GB UFS（4096 B 逻辑扇区），已解锁 Bootloader。
- **屏幕/触控**：BOE 面板（`gpio100=1`）或 CSOT 面板（驱动内置两套 NT36532E 固件 `boe` / `csot` 并按硬件 ID 自动选择），`3200×2136` 120 Hz，NT36532E 触控固件 `v0x13`。
- **ADSP 固件**：设备 `modem_a` 分区为 HyperOS 4（如 `OS4.0.5.0.XPYCNXM`）ADSP 固件（已通过 `PianoMcaScan_v2.h` 自动探测 HyperOS 3/4 MCA 协议偏移）。
- **宿主机工具与路线说明**：
  - **Windows**：Android `platform-tools`（`adb.exe`、`fastboot.exe`）、Python 3、USB 驱动。
  - **WSL2 (Ubuntu) / Linux（推荐驱动编译路线）**：Python 3、`clang-21` / `llvm` / `lld`、`mtools`（`mformat`、`mcopy`、`mtype`）、`zstd`、`git`。**仅基于 `v1.1.0` 预构建内核编译并链接 kext / ESP 时，不需要 Apple Silicon Mac、Xcode 或 KDK (`G1`)**。
  - **Apple Silicon Mac（仅从零重建系统盘/内核时需要）**：若要重新从 Apple IPSW 解包 `26C62` 的三个 DMG 并重建 APFS 系统卷，或自行编译 XNU/KDK，才需要 Mac（`ipsw` / `aea` 工具）。

### 1.2 必做原机备份（进入 OrangeFox Recovery 后执行）
在动手创建分区或刷写任何镜像之前，请先在 Recovery 下通过 ADB 将原机关键分区与**完整 GPT 表（含末尾备份头）**直接流式备份到电脑（**二进制重定向必须在 `cmd.exe` 中执行**；PowerShell 5.1 的 `>` 会把二进制转成 UTF-16LE 损坏镜像！）：

```bat
:: 1. 在 cmd.exe（命令提示符，不是 PowerShell！）中流式备份 6 个关键分区
set BAK=D:\macos\backups\device-bak
mkdir "%BAK%" 2>nul
for %p in (boot_a boot_b vendor_boot_a vendor_boot_b init_boot_a init_boot_b) do ^
  adb exec-out "dd if=/dev/block/by-name/%p bs=4M status=none" > "%BAK%\%p.img"
```

```powershell
# 2. 以下 GPT 备份与完整性校验可在 PowerShell 中执行
$BAK = "D:\macos\backups\device-bak"
adb shell "set -e; sgdisk --backup=/tmp/gpt-full.bin /dev/block/sda; sgdisk -p /dev/block/sda > /tmp/sda-gpt-orig.txt"
adb pull /tmp/gpt-full.bin "$BAK\gpt-full.bin"
adb pull /tmp/sda-gpt-orig.txt "$BAK\sda-gpt-orig.txt"
adb shell "rm -f /tmp/gpt-full.bin /tmp/sda-gpt-orig.txt"

# 3. 逐个核对文件字节数与设备分区完全一致（防止截断或编码损坏）
foreach ($p in @('boot_a','boot_b','vendor_boot_a','vendor_boot_b','init_boot_a','init_boot_b')) {
  $dev  = [int64](adb shell "blockdev --getsize64 /dev/block/by-name/$p").Trim()
  $file = (Get-Item "$BAK\$p.img").Length
  if ($dev -ne $file) { Write-Error "$p 大小不符: 设备 $dev / 文件 $file"; exit 1 }
}
Write-Host "OK: 6 个分区备份大小全部匹配"

# 4. 生成标准 UTF-8 SHA-256 清单（Get-FileHash 不支持通配符，须配合 Get-ChildItem）
Get-ChildItem $BAK -Filter *.img | Get-FileHash -Algorithm SHA256 |
  ForEach-Object { "{0}  {1}" -f $_.Hash.ToLower(), (Split-Path $_.Path -Leaf) } |
  Out-File -Encoding utf8 "$BAK\SHA256SUMS.txt"
```

---

## 2. 分区布局、手动改分区与部署路径

无论你是从 **单系统（原厂 Android / HyperOS）起步做 Android + macOS 双系统**，还是 **已有三系统直接升级**，请先明确以下两条源码级机制：
- **分区号完全通用**：`NativeUfs` 驱动和 UniXNU UEFI 均按 **GPT 分区名与类型 GUID** 扫描 LUN 0 (`/dev/block/sda`)，**不依赖固定分区号**。双系统新建的 `p35 MACOS_ESP` / `p36 macos` 与三系统的 `p38 MACOS_ESP` / `p39 macos` 使用同一套内核与 UEFI 镜像。
- **`macos` 分区硬性要求**（`drivers/soc/ufs/RootLayout.h` 强制校验）：
  - 分区名必须是**精确全小写 `macos`**（区分大小写，`MACOS` 或 `macOS` 会报 `no macos partition`）；
  - GPT 类型 GUID 必须是 Apple APFS：**`7C3457EF-0000-11AA-AA11-00306543ECAC`**（`sgdisk` 代码 **`AF0A`**，不可用 `parted` 默认类型）。

---

### 2.1 场景 A：从单系统（原厂 Android / HyperOS）手动改分区 → Android + macOS 双系统

> **高危须知**：原厂 Android `userdata` (`p34`) 使用 **F2FS + 文件级加密（FBE v2 + `metadata` 加密）**，**无法无损缩容**。改分区会清空 Android 全部个人数据，请务必先导出个人文件并完成第 1.2 节的原机备份！

#### 步骤 1：在 Recovery 下核对本机原厂分区与 4K 扇区参数
进入 OrangeFox / TWRP Recovery 并连接电脑，执行：
```powershell
adb shell "sgdisk -p /dev/block/sda | head -n 15; echo '---'; sgdisk -p /dev/block/sda | tail -n 8"
```
**必须亲眼确认以下 4 项**：
- `Sector size (logical)`：为 **`4096 bytes`**（即 **`1 MiB = 256` 扇区**，**`1 GiB = 262144` 扇区**）
- `Last usable sector`：256 GB 机型实测为 **`64167930`**（512 GB 机型以本机实测输出为准）
- `33 super`：结束扇区为 **`3632127`**（严禁触碰 `p1–p33`）
- `34 userdata`：起始扇区为 **`3632128`**，原类型为 **`8300`**（`0FC63DAF-8483-4772-8E79-3D69D8477DE4`）

> 若提示 `sgdisk: not found`，请更换内置 `sgdisk` 的 OrangeFox Recovery 或推送静态 `arm64` 版 `sgdisk` 到 `/tmp/sgdisk`；不要直接用 `parted` 替代（`parted` 难以直接写入 APFS 类型 GUID `AF0A`）。

#### 步骤 2：规划 1 MiB 对齐的精确 LBA（256 GB 现成方案 + 512 GB/自定义通用公式）
为了保证所有新建分区严格按 `1 MiB`（`256` 个 4K 扇区）对齐，对齐后的末尾可用扇区为：
`END = floor((LastUsable + 1) / 256) * 256 - 1`

- **256 GB 机型实测现成方案**（`LastUsable = 64167930` → `END = 64167679`，`p34` 起可用约 `230.92 GiB`）：

| 方案（256 GB） | `p34 userdata` (Android) | `p35 MACOS_ESP` (1.00 GiB) | `p36 macos` (APFS) | `build-stage2-piano.py` 的 `MACOS_PART_MIB` |
| :--- | :--- | :--- | :--- | :--- |
| **省心默认（43 GiB macOS）** | `3632128..52633343` (`186.92 GiB`) | `52633344..52895487` | `52895488..64167679` (`43.00 GiB`) | **`44032`**（无需改脚本） |
| **均衡推荐（64 GiB macOS）** | `3632128..47128319` (`165.92 GiB`) | `47128320..47390463` | `47390464..64167679` (`64.00 GiB`) | **`65536`** |
| **大空间（80 GiB macOS）** | `3632128..42934015` (`149.92 GiB`) | `42934016..43196159` | `43196160..64167679` (`80.00 GiB`) | **`81920`** |

- **512 GB 机型或自定义 macOS 容量 `M` GiB 通用计算公式**（建议 `M >= 64`，最低不小于 `43`）：
  - `END = floor((LastUsable + 1) / 256) * 256 - 1`
  - `MACOS_START = END - (M * 262144) + 1` → `p36 macos`：`MACOS_START .. END`（同步将 `MACOS_PART_MIB` 设为 `M * 1024`）
  - `ESP_END = MACOS_START - 1`，`ESP_START = ESP_END - 262144 + 1` → `p35 MACOS_ESP`：`ESP_START .. ESP_END`（精确 `1.00 GiB`）
  - `USERDATA_END = ESP_START - 1` → `p34 userdata`：`3632128 .. USERDATA_END`

#### 步骤 3：使用 `sgdisk` 执行改分区（以 256 GB「均衡推荐 64 GiB」为例）
先卸载 `/data`，再一次性重划 `p34` 并新建 `p35 MACOS_ESP` 与 `p36 macos`：
```powershell
adb shell "umount /data /sdcard 2>/dev/null || true"

adb shell "sgdisk \
  -d 34 \
  -n 34:3632128:47128319  -t 34:8300 -c 34:userdata \
  -n 35:47128320:47390463 -t 35:EF00 -c 35:MACOS_ESP \
  -n 36:47390464:64167679 -t 36:AF0A -c 36:macos \
  /dev/block/sda"
```
> 若选「43 GiB 省心默认方案」，将上面三组扇区范围替换为表中第一行即可。

#### 步骤 4：五项严格核验（全通方可继续）
```powershell
adb shell "sgdisk -v /dev/block/sda"
adb shell "sgdisk -p /dev/block/sda | tail -n 8"
adb shell "sgdisk -i 35 /dev/block/sda; sgdisk -i 36 /dev/block/sda"
```
逐项确认：
1. `sgdisk -v` 输出 **`No problems found.`**（主/备 GPT 头与 CRC32 均完好）；
2. `33 super` 起始/结束扇区丝毫未变；
3. `34 userdata` 起始扇区仍为 **`3632128`**，类型为 `8300`；
4. `35 MACOS_ESP` 类型 GUID 为 **`C12A7328-F81F-11D2-BA4B-00A0C93EC93B`**（`EF00`），容量恰好 **`1.0 GiB`**；
5. `36 macos` 类型 GUID 为 **`7C3457EF-0000-11AA-AA11-00306543ECAC`**（`AF0A`），分区名为**全小写 `macos`**。

#### 步骤 5：格式化缩小后的 `userdata` 并验证 Android 正常开机
1. 在 Recovery 界面执行 **清除（Wipe）→ 格式化 Data（Format Data）→ 输入 `yes` 确认**（不要只做双清，必须 Format Data 以匹配新的 `p34` 大小并重建 FBE 密钥）。
2. 清空旧加密元数据（`metadata` 在 Android 上为 **ext4**，切勿对其执行 `make_f2fs`）：
   - 进入 **ABL Fastboot** 后执行 `fastboot erase metadata`；
   - **切勿执行 `fastboot format userdata`**（`fastboot format` 默认按 ext4 格式化，会导致本机 fstab 要求 f2fs 的 Android 挂载失败或开机循环），请务必使用上一步 Recovery 的 **Format Data**！
3. 重启进入 Android 桌面，检查「设置 → 存储空间」已变为缩容后的容量。确认单系统 Android 稳定后，再执行第 2.3 节写入 macOS 系统盘。

---

### 2.2 场景 B：三系统共存参考分区表（LUN 0 / `/dev/block/sda`，4096 B 扇区）

若设备已存在 ColorOS + WOA Windows 双系统，只需从 Windows `OS` 分区末尾缩出 `44 GiB` 新建 `p38 MACOS_ESP`（`1 GiB`）与 `p39 macos`（`43 GiB`）：

| 分区 | 分区名 | 起始–结束 LBA (4K) | 容量 | 文件系统 / 用途 | 升级 macOS 时是否触碰 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `p34` | `userdata` | `3632128..33778687` | 115 GiB | Android 数据 | **严禁触碰** |
| `p35` | `ESP` | `33778688..33855487` | 300 MiB | WOA Windows EFI | **严禁触碰** |
| `p36` | `MSR` | `33855488..33859583` | 16 MiB | WOA Windows MSR | **严禁触碰** |
| `p37` | `OS` | `33859584..52633343` | 71.62 GiB | WOA Windows NTFS | **严禁触碰** |
| **`p38`** | **`MACOS_ESP`** | **`52633344..52895487`** | **1.00 GiB** | **macOS 专属 ESP（4K FAT32，卷标 `PIANOESP`）** | **仅刷此分区** |
| **`p39`** | **`macos`** | **`52895488..64167679`** | **43.00 GiB** | **macOS 27.3 (`26C62`) APFS 系统与用户卷** | **首次安装写入；升级时保留不重装** |

**三系统创建 `p38` / `p39` 的可执行步骤（不动 `p37`，仅占用尾部空区）**：
1. 先在 Windows 侧磁盘管理或 PowerShell（`Resize-Partition`）中把 `p37 OS`（NTFS）末尾无损缩出至少 **44 GiB** 未分配空间；
2. 重启进入 OrangeFox Recovery，用 `sgdisk -p /dev/block/sda` 读出 `p37` 的**实际结束扇区**（记为 `END`，不要手抄表中的数字，也**不要删除重建 `p37`**），然后在空闲区直接新建 `p38` / `p39`：
   ```bash
   # 假设从 sgdisk -p 读出的 p37 结束扇区为 END（示例 52633343）
   END=52633343
   ESP_START=$((END + 1))
   ESP_END=$((END + 262144))      # 精确 1.00 GiB (0x40000000)
   MAC_START=$((ESP_END + 1))
   adb shell "sgdisk \
     -n 38:${ESP_START}:${ESP_END} -t 38:EF00 -c 38:MACOS_ESP \
     -n 39:${MAC_START}:64167679   -t 39:AF0A -c 39:macos \
     /dev/block/sda && sgdisk -v /dev/block/sda"
   ```
   （`p38` 必须精确为 **262144 扇区 = 1.00 GiB / `0x40000000`**。）
3. **修改分区表后必须重启一次进 Recovery（或 Fastboot）再进行后续写盘/格式化操作**，否则内核尚未重读 GPT，`/dev/block/sda38` / `/dev/block/sda39` 等新分区节点不会出现。

> 历史三系统规划背景见 [docs/piano-12g-256g-triple-boot-plan.md](piano-12g-256g-triple-boot-plan.md)（其中旧的 `2.00 GB` 规划已废弃，**一律以本文 `1.00 GiB` 为准**）。

---

### 2.3 首次生成并刷入 `macos` 系统盘（`SHNGDATA` 稀疏格式 `body` + `head`）

> **注意**：`macos` 分区存放的是 `PersistOverlay` 的 **`SHNGDATA` store**（块 0 提交头 + 位图 + 数据页），**不要直接 `dd` 原始 `disk.img`**，必须转换为两份 Android Sparse 镜像先后刷入！

1. 先按第 3.1 节拉取上游仓库并解压预构建主机工具，将 Apple `26C62` 三个 DMG（`141-78788-086.dmg`、`141-78703-088.dmg`、`141-78526-089.dmg`）放到 `~/unixnu-work/piano-port/apple-cache/26C62/`。
2. **先复制脚本并设置环境变量**：将本仓库 `scripts/*.py` 复制到 `$UNIXNU_WORK_ROOT/piano-port/`，并通过 `UNIXNU_WORK_ROOT` / `PIANO_WIN_ROOT` 覆盖路径（无需手动全局替换；详见第 3.1 节「路径说明」）：
   ```bash
   export UNIXNU_WORK_ROOT="$HOME/unixnu-work"
   export PIANO_WIN_ROOT="/mnt/c/antigravity work space/macos"   # 按本机实际路径修改
   cp -r scripts/*.py "$UNIXNU_WORK_ROOT/piano-port/"
   ```
   随后按你给 `macos` 分区划定的实际大小调整 `scripts/build-stage2-piano.py` 中的 `MACOS_PART_MIB`（43 GiB 为默认 `44032`；64 GiB 改为 `65536`；80 GiB 改为 `81920`），运行脚本生成 APFS 系统盘（默认已开启 **Liquid Glass 液态玻璃**、简体中文 `zh-Hans`、自动登录 `piano/piano` 与辅助屏幕键盘）：
   ```bash
   python3 ~/unixnu-work/piano-port/build-stage2-piano.py
   ```
3. 将 `work/stage2/volumes/disk.img` 转换为两份 Sparse 镜像（`macos-store-body.simg` + `macos-store-head.simg`）：
   ```bash
   python3 - <<'PY'
   import os, sys
   from pathlib import Path

   work_root = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
   sys.path.insert(0, str(work_root / 'onepluspad-2pro-macos/image'))
   import system_disk

   MACOS_PART_MIB = 44032  # 必须与你的 macos 分区容量一致（64 GiB 改 65536，80 GiB 改 81920）
   part_bytes = MACOS_PART_MIB << 20
   disk_img = work_root / 'piano-port/work/stage2/volumes/disk.img'
   out_dir = Path(os.environ.get('PIANO_OUT_DIR', '/mnt/d/macos/out')) / 'stage2-store'
   out_dir.mkdir(parents=True, exist_ok=True)
   body = out_dir / 'macos-store-body.simg'
   head = out_dir / 'macos-store-head.simg'
   for p in (body, head):
       if p.exists():
           p.unlink()

   pages, present, digest = system_disk.store_image(disk_img, body, part_bytes)
   system_disk.store_header_image(head, part_bytes, pages, present)
   print(f'OK: pages={pages} present={present} meta_sha256={digest}')
   PY
   ```
4. 平板进入 **ABL Fastboot**（长按电源键 + 音量下），先核验再**按顺序**刷入 `macos` 分区（双系统 `p36` 与三系统 `p39` 命令完全一致，均按 GPT 分区名 `macos` 定位）：
   ```powershell
   fastboot devices
   fastboot getvar product              # 必须返回: piano
   fastboot getvar is-userspace         # 必须返回: no
   fastboot getvar partition-size:macos # 核对容量（43 GiB=0xac0000000; 64 GiB=0x1000000000; 80 GiB=0x1400000000）

   # 1. 先刷数据体与位图（块 0 写零，即使中途断电也不会留下残缺头）
   fastboot flash macos D:\macos\out\stage2-store\macos-store-body.simg
   # 2. 再刷 SHNGDATA 提交头（仅写块 0，其余 DONT_CARE，约 1 秒完成）
   fastboot flash macos D:\macos\out\stage2-store\macos-store-head.simg
   ```

### 2.4 已有 `26C62` 系统盘的升级路径（保留数据不重装）
如果你已经装好 `26C62` 系统盘，只需升级内核、驱动或 `TurnipMetal` 到 **`v6 / v1.1.0`**，**直接跳过本节全部写盘步骤**，完全保留 `macos` 分区数据，从第 3 章开始构建并仅更新 `MACOS_ESP` 即可。

---

## 3. 从源码完整构建 `v6 (v1.1.0)` 驱动、RAM 镜像与 ESP 镜像

### 3.1 拉取上游仓库与预构建组件（WSL2 / Linux）

> **原则**：严禁修改任何上游 git 仓库；本仓库所有编译脚本均在 `~/unixnu-work/piano-port/work/` 暂存目录内打补丁并编译。

```bash
mkdir -p ~/unixnu-work/piano-port/work && cd ~/unixnu-work

# 1. 小米 Pad 8 Pro UniXNU 板级驱动基线
git clone https://github.com/lenzhang/UniXNU-xiaomipad8pro.git
git -C UniXNU-xiaomipad8pro checkout db63836

# 2. 一加 Pad 2 Pro SM8750 macOS 上游（v1.1.0）
git clone https://github.com/yzddmr6/onepluspad-2pro-macos.git
git -C onepluspad-2pro-macos checkout v1.1.0   # commit 7e6ee045

# 3. TurnipMetal GPU 驱动源码（与 v1.1.0 对齐的精确 commit）
git clone https://github.com/yzddmr6/TurnipMetal.git
git -C TurnipMetal checkout 39d81f482b9b9487c342f113470ca6cd59a47a90
```

从 `yzddmr6/onepluspad-2pro-macos` 的 **`v1.1.0` Release** 下载并校验解压以下三个预构建包，然后建立软链：
- `erhai-prebuilt-kernel.tar.zst` → `~/unixnu-work/piano-port/work/prebuilt-kernel-v1.1.0`
- `erhai-prebuilt-userland.tar.zst` → `~/unixnu-work/piano-port/work/prebuilt-userland-v1.1.0`
- `erhai-prebuilt-host-tools.tar.zst` → `~/unixnu-work/piano-port/work/prebuilt-host-tools-v1.1.0`

```bash
cd ~/unixnu-work/piano-port/work
ln -sfn prebuilt-kernel-v1.1.0 prebuilt-kernel
ln -sfn prebuilt-userland-v1.1.0 prebuilt-userland
ln -sfn prebuilt-host-tools-v1.1.0 prebuilt-host-tools
```

将本仓库的文件复制到工作目录：
- `scripts/*.py` → `~/unixnu-work/piano-port/`
- `vendor-headers/PianoMcaScan_v2.h` → `~/unixnu-work/piano-port/vendor-headers/`
- `patches/darwinboot/*.patch` 与 `patches/unixnu/*.patch` → 仅用于自行重建 `piano-uefi-A-bundled.fd` 时在**独立构建副本**中应用（切勿直接改动原版上游 git 仓库工作区）。

> **路径说明**：本仓库主要构建脚本已支持通过 `UNIXNU_WORK_ROOT`（Linux/WSL 侧，默认 `~/unixnu-work`）与 `PIANO_WIN_ROOT`（Windows 挂载侧，默认 `/mnt/c/antigravity work space/macos`）覆盖路径；并注意本教程约定的三类输出目录：
> - `out/`：RAM 测试镜像（`boot-piano-macos-26c62-full-ram.img`）
> - `out/v6-persistent/`：持久化 UEFI `boot` 镜像、`esp-piano-macos-v6.simg` 与 `manifest-v6.json`
> - `out/stage2-store/`：首次刷入 `macos` 分区用的 `SHNGDATA` 稀疏镜像（`body` / `head`）
>
> **关于 `26C62` 与 `26C5035r` 版本号**：早期 `compile-*.py` 引用的 XNU 头文件树路径仍保留 `macos-27.3-26C5035r` 名称；实际系统卷 build 以你放入 `apple-cache/` 的 Apple DMG 为准（可用 `sw_vers -buildVersion` 确认）。

### 3.1.1 私有输入获取清单（本仓库不含任何专有二进制）

在运行第 3.2 节编译脚本前，请确保以下私有输入已按**脚本实际读取路径**就绪：

| # | 必需输入 | 脚本实际读取路径 | 变量名 / 校验提示 |
| :-- | :--- | :--- | :--- |
| 1 | 触控固件 `novatek_nt36532_piano_fw_boe.bin` / `..._csot.bin` | `~/unixnu-work/piano-port/work/touch-firmware/` | `FW_DIR`（各 245760 B；`boe` `b7999389...4c6b`，`csot` `14b30bb7...fa7a`） |
| 2 | Adreno 830 GPU 固件 | `<PIANO_WIN_ROOT>/piano-gpu-fw/` | `PIANO_GPU_FW_DIR`（从 `vendor_a:/vendor/firmware/` 提取 `gen80000_*`） |
| 3 | WCN7860 Wi-Fi 固件 | `<PIANO_WIN_ROOT>/piano-wifi-fw/` | `PIANO_WIFI_FW_DIR`（从 `modem_a` / `vendor_a` 提取） |
| 4 | Iris VPU 视频固件 | `<PIANO_WIN_ROOT>/piano-video-fw/` | `PIANO_VIDEO_FW_DIR`（从 `vendor_a:/vendor/firmware/` 提取） |
| 5 | 音频固件 `fs19xx.fsm`、`spk-prot.bin`、`spk-re25.bin` | `~/unixnu-work/piano-port/work/audio-fw-stage/` | 可选（目录存在时打包；`fs19xx.fsm` `ab060b84...b90e`） |
| 6 | `piano-uefi-A-bundled.fd` | `~/unixnu-work/UniXNU-xiaomipad8pro/out/fd/` | 按上游说明构建或从对应 Release 获取 |
| 7 | `piano-boot.dtb` | `~/unixnu-work/piano-port/work/inputs/piano-boot.dtb` | 按上游说明准备 |
| 8 | Apple macOS 三个 DMG（`141-78788-086.dmg` / `141-78703-088.dmg` / `141-78526-089.dmg`） | `~/unixnu-work/piano-port/apple-cache/26C62/` | 仅首次生成 APFS 系统盘时需要；需从官方 IPSW 用 `ipsw` / `aea` 解包提取（建议在 Mac 上完成） |

### 3.2 按顺序编译全部 `piano` 定制内核驱动与用户态

每个脚本都会先运行 **宿主端单元测试（ASan + UBSan）或 ABI / 栈深 / 符号一致性自检**，全部通过后才输出 `arm64e` 目标文件：

```bash
cd ~/unixnu-work/piano-port

# 1. 触控 (NT36532E) + 双 IC 背光 (2x KTZ8866) + 公共适配头文件 (adapter-inc)
python3 compile-piano-touch-backlight.py

# 2. 温控与板级热敏电阻 (Sm8750Thermal + Thermal HID + 虚拟皮温 + PianoBoardTemps ABI)
python3 compile-piano-thermal.py

# 3. 电源/电池 (PianoPower: HyperOS 4 MCA ABI + AppleSMC 桥接消除 PerfPowerServices 满载
#    + PD 9V 满电流修复 + 5s 同步电量计遥测 + ReverseVbus 拔插修复) 与 音频 (PianoAudio: 4x FS19xx + 双麦)
#    注: 需先完成 3.1 节拉取 onepluspad-2pro-macos v1.1.0，脚本会自动暂存 AppleSMCBridge 源码并跑 ASan+UBSan 单测
python3 compile-piano-power-audio.py

# 4. 传感器 (PianoSensors: ADSP SSC 自动旋转 + 光感)
python3 compile-piano-sensors.py

# 5. 电源键策略与息屏守护进程 (Sm8750Policy + piano-display-sleep)
python3 compile-policy-and-daemon.py

# 6. USB Device 调试控制器 (Sm8750Dwc3: 修复非 Device 角色冷启动恢复)
python3 compile-piano-dwc3.py

# 7. USB-C Host / OTG 控制器 (Sm8750UsbHost: DIO4485 切路 + SC8541 反向 5V + 427-slot xHCI ABI 校验)
python3 compile-piano-usbhost.py

# 8. 前后双摄像头驱动与系统扩展 (PianoCamera: OV32D40 前摄 + S5KJN1 后摄; PianoCameraExtension: CMIO DER 签名)
python3 compile-piano-camera.py
python3 compile-piano-camera-extension.py

# 9. v1.1.0 实体按键 (含 电源+音量下 截图组合键)、显示 DPU (BOE 120Hz + Night Shift PCC + rotshot) 与 Adreno 830 GPU (Metal 4 / RT / Mesh / MLX / OpenGL/CL)
python3 compile_piano_buttons_v110.py
python3 compile_piano_dpu_v110.py
python3 compile_sm8750_gpu_v110.py

# 10. 定制 120 Hz 四向自动旋转过渡动画守护进程
python3 compile-sm8750-rotated.py
```

### 3.3 链接完整 KernelCollection 并打包 RAM 验证镜像

> 如果你是为自己的设备构建，请通过环境变量传入本机芯片 ID 与序列号：

```bash
export DEVICE_SERIAL="<你的8位设备序列号>"
export DEVICE_CHIP_ID="00000000${DEVICE_SERIAL}"

python3 ~/unixnu-work/piano-port/build-stage2-full-piano.py
```

**必须确认的离线门禁输出（全绿方可继续）**：
- `kernelcollection-piano-full.bin`：124 条目（含 25 个原生 kext），11 项 vtable 检查 **0 problem slots**，505 段 **0 overlaps**，15 路 xHCI IR0 中断路由就绪。
- `TurnipMetal.bundle` v1.1.0 三处二进制补丁与 ad-hoc 重签通过，Project APFS TrustCache 20 个 Mach-O 切片 **0 unsigned**（含 `TurnipMetal`、`libAdrenoCompiler.dylib`、`PianoCameraExtension`、`ErhaiTouchKeyboard`、`ErhaiStatus`、`sm8750-rotated`）。
- `DarwinBoot 0007 PASS` 与 `check-ram-window.py PASS`（`0x8c0004000..0xaffc04000`，9212 MiB）。
- 生成 RAM 测试镜像：`out/boot-piano-macos-26c62-full-ram.img`（约 148.29 MiB）。

### 3.4 生成持久化 UEFI `boot` 镜像与 `MACOS_ESP` 镜像

```bash
python3 ~/unixnu-work/piano-port/build-v6-boot-and-esp.py
```

该脚本完全离线，直接从上一步生成的 RAM 镜像中提取全部 8 个载荷并完成往返校验，在 `out/v6-persistent/` 下产出 5 个文件：

| 文件 | 大小 | 用途 |
| :--- | :--- | :--- |
| `boot-piano-macos-v6-esp-v4.img` | **3.15 MiB** | **Android Boot v4 精简 UEFI 引导镜像（供 ColorOS KernelSU「Piano 多系统」使用）** |
| `boot-piano-macos-v6-esp-v2.img` | **3.29 MiB** | Android Boot v2 精简 UEFI 镜像（附 DTB，供 `fastboot boot` 验证 ESP 启动） |
| `esp-piano-macos-v6.img` | **1.00 GiB** | 4K 扇区 FAT32 原始 ESP 镜像（标签 `PIANOESP`，校验基准） |
| `esp-piano-macos-v6.simg` | **~87.6 MiB** | **Android Sparse 格式 ESP 镜像（实际刷入 `MACOS_ESP` 用）** |
| `manifest-v6.json` | ~2 KB | 全部 8 个内部文件与 4 个产出镜像的精确 SHA-256 清单 |

---

## 4. 第一步：非破坏性 RAM 启动验证（必做）

**绝对不要跳过这一步！** 先纯内存启动确认真机一切正常，再决定是否写入 `MACOS_ESP`。

### 4.1 进入 ABL Fastboot 并执行严格 Preflight
将平板关机后按住 **音量下 + 电源键**（或通过重启选单）进入 Fastboot，用数据线连接电脑，在 Windows PowerShell 中执行：

```powershell
# 1. 确认设备已识别
fastboot devices

# 2. 严格三项前置检查（任一项不符立即停止！）
fastboot getvar product        # 必须返回: product: piano
fastboot getvar is-userspace   # 必须返回: is-userspace: no  (严禁在 fastbootd 下操作)

# 3. 纯内存临时启动 RAM 验证镜像（不写任何分区！）
fastboot boot D:\macos\out\boot-piano-macos-26c62-full-ram.img
```

### 4.2 真机验收清单（全部确认正常再进入第 5 章）
进入 macOS 桌面后逐项测试：
1. **显示与 GPU**：`3200×2136` 120 Hz 流畅、Liquid Glass 液态玻璃透明动效正常、活动监视器 GPU 历史与进程 `% GPU` 正常、系统信息显示 `Qualcomm Adreno 830`、原彩/夜览色温可调。
2. **触控、屏幕键盘与按键**：单/双/三指触控正常、点击输入框弹出 `ErhaiTouchKeyboard`、音量 +/- 随横竖屏自适应、**电源键 + 音量下** 截图正常、按电源键秒息屏秒唤醒（无 5 秒背光滞留）。
3. **自动旋转**：四向旋转触发 120 Hz 过渡动画，`ErhaiStatus` 状态栏快捷开关可用。
4. **音频与无线**：四扬声器外放 + 双麦录音正常；Wi-Fi 与蓝牙可连接。
5. **USB-C OTG / 扩展坞**：插入 Type-C 扩展坞后键鼠（有线/2.4G）与 U 盘均能识别，且**拔下重插后仍能稳定二次识别**。
6. **前后双摄**：打开 Photo Booth / 微信视频，默认前置摄像头画面方向与清晰度正常，且可在应用「摄像头」菜单中自由切换前/后摄。
7. **充电、待机功耗与状态栏遥测**：
   - 打开「活动监视器」确认 `PerfPowerServices` CPU 占用为 **`~0%`**（不再 100% 空转），亮屏静置时 `ErhaiStatus` 状态栏整机功耗约 **`2.0–2.5 W`**；
   - **USB 5V**：插电脑 USB 约 40 秒内爬升至端口上限，输入功率、电池净充功率与整机功耗每 **5 秒** 同步刷新（不再出现 30 秒卡住不动导致整机功耗随输入虚涨）；
   - **PD 9V 快充**：插 PD 充电器约 **5–10 秒** 升至 `~9 V` 并拉满电流（普通 Fixed 9V 约 **`14 W` / 净充 `~10.4 W`**；PPS 9V/11V 最高 **`22.5 W`**）。

---

## 5. 第二步：安全固化刷入 `MACOS_ESP`（双系统 `p35` / 三系统 `p38` 通用）

确认 RAM 镜像验收全部通过后，将 `esp-piano-macos-v6.simg` 固化刷入 **`MACOS_ESP`**。以下提供两种安全方案（**推荐方案 1**，按分区名刷写，**双系统 `p35` 与三系统 `p38` 完全通用**且仅需 ~2.5 秒；**方案 2** 适用于三系统 `sda38` 且希望写入前后自动校验所有邻近分区哈希的保守用户）。

### 方案 1（推荐）：ABL Fastboot 直接刷入 `MACOS_ESP`（约 2.5 秒）

1. 将平板重新进入 ABL Fastboot 并连接电脑。
2. **严格 Preflight 核验（逐条核对无误再执行 flash）**：
   ```powershell
   # 1. 核对设备序列号与模式
   fastboot devices
   fastboot getvar product                  # 必须返回: piano
   fastboot getvar is-userspace             # 必须返回: no
   fastboot getvar partition-size:MACOS_ESP # 必须返回: 0x40000000 (即 1.00 GiB)

   # 2. 核对本地 sparse 镜像 SHA-256 与 manifest-v6.json 完全一致
   Get-FileHash D:\macos\out\v6-persistent\esp-piano-macos-v6.simg -Algorithm SHA256
   Get-Content  D:\macos\out\v6-persistent\manifest-v6.json
   ```
3. **仅刷写 `MACOS_ESP` 分区**（绝不碰 `boot_a` / `boot_b` / 其他任何分区）：
   ```powershell
   fastboot flash MACOS_ESP D:\macos\out\v6-persistent\esp-piano-macos-v6.simg
   ```
   预期输出：
   ```text
   Sending sparse 'MACOS_ESP' 1/1 (89709 KB)          OKAY [  ~1.9s]
   Writing 'MACOS_ESP'                                OKAY [  ~0.5s]
   Finished. Total time: ~2.4s
   ```
4. 可先用精简 `v2` UEFI 镜像测试冷启动 `MACOS_ESP`，或直接重启：
   ```powershell
   # 可选：立即用精简 UEFI 镜像验证刚刚刷入的 MACOS_ESP 是否可独立冷启
   fastboot boot D:\macos\out\v6-persistent\boot-piano-macos-v6-esp-v2.img

   # 或直接重启回 Android（再通过多系统选单进 macOS）
   fastboot reboot
   ```

### 方案 2（仅限三系统 `sda38` 布局）：OrangeFox Recovery ADB 写入 + 1 GiB 冷读校验

> 双系统用户（`MACOS_ESP` 位于 `sda35`）请直接使用上面的 **方案 1（`fastboot flash MACOS_ESP`）**，无需修改脚本。

1. 平板重启进入 **OrangeFox Recovery** 并连接电脑，确认 `adb devices` 显示设备。
2. 运行本仓库自带的安全刷写脚本（会自动检查 `/dev/block/by-name/MACOS_ESP -> /dev/block/sda38`、记录 GPT/`sda35`/`sda37`/`sda39` 前置哈希、`simg2img` 还原校验、`dd conv=fsync` 仅写 `sda38`、清缓存冷读 1 GiB 校验 SHA-256，最后验证邻近分区零变化）：
   ```powershell
   $env:V6_OUT_DIR = "D:\macos\out\v6-persistent"
   # 若连接了多台设备，再设置 $env:DEVICE_SERIAL = "<你的设备序列号>"
   python scripts/host/write_esp_v6_via_adb.py
   ```
3. 看到 `MACOS_ESP (sda38) V6 (v1.1.0) WRITE & FULL 1 GiB COLD READ-BACK VERIFICATION PASSED!` 即全部成功。

---

## 6. 第三步：双系统 / 三系统日常引导与切换配置

因为全程未覆盖原厂 `boot_a/b`，你可以根据自己是否 Root 选择最合适的日常切系统方案：

### 方案 A（免电脑平板端一键切换，推荐）
1. 在 Android（HyperOS / ColorOS）侧使用 **KernelSU / Magisk** 修补 `init_boot_a` 获取 Root（**不动 `boot_a`**）。
2. 将 **`out/v6-persistent/boot-piano-macos-v6-esp-v4.img`**（**3.15 MiB**，Android Boot v4 格式）拷贝到平板 Android 内部存储。
3. 在 KernelSU 中安装并打开 **「Piano 多系统」模块**，将 macOS 入口指向该 3.15 MiB `boot-piano-macos-v6-esp-v4.img`。
4. 之后每次从「Piano 多系统」选择 macOS 启动：
   - ABL 加载 3.15 MiB 的 UEFI 引导器；
   - UEFI 自动挂载 `MACOS_ESP`（卷标 `PIANOESP`），读取 `EFI/UniXNU/unixnu.toml`（`timeout = 0` 直进 macOS）；
   - 加载 `Payloads/kernel.macho` / `.adt` / `.trustcache` / `scratch-data.img` 与音频固件，直接进入 `macos` 桌面。
5. **后续升级极简**：只要 UEFI 引导器本身没有变更，未来升级内核、驱动或 `TurnipMetal` 时，**只需要重刷 `MACOS_ESP`**，完全无需重新替换多系统模块里的 3.15 MiB `boot` 镜像！

### 方案 B（零 Root、最保守，适合单系统新手临时体验）
- 平板 Android 侧完全保持未 Root 原厂状态，平时正常开关机直接进 Android；
- 需要启动 macOS 时，重启进 ABL Fastboot 接电脑执行一行（仅 3.29 MiB，约 0.5 秒传完即冷启 `MACOS_ESP` → `macos`，重启又自动回 Android）：
  ```powershell
  fastboot boot D:\macos\out\v6-persistent\boot-piano-macos-v6-esp-v2.img
  ```

> **为什么 `unixnu.toml` 设置 `timeout = 0` 而不是用 UniXNU 菜单切换 Windows / Android？**  
> 当前 `piano-uefi-A-bundled.fd` 未编译 ACPI 表（`FACP`/`MADT`/`GTDT`/`MCFG`），无法从 UniXNU 菜单直接链式启动 WOA Windows。因此设为 `timeout = 0` 开机秒进 macOS，统一使用 Android 侧「Piano 多系统」或 Fastboot 切换系统。

---

## 7. USB 串口调试（COM3 / COM5）与排查技巧

macOS 启动后，通过数据线连接电脑会枚举 3 个 USB CDC 串口与 1 个 NCM 网卡：
- **`COM5`**：XNU 内核启动与运行日志（**只读**）
- **`COM3`**：macOS `root` 交互式 Shell（`sm8750-usb-shell`）
- **`COM4`**：USB HID / 辅助通道；`en1`：USB NCM 调试网卡

### 7.1 Windows PowerShell 连接 `COM3` 的关键注意事项
使用 .NET `System.IO.Ports.SerialPort` 打开 `COM3` / `COM5` 时，**必须显式开启 `DtrEnable = $true` 和 `RtsEnable = $true`**，否则串口读取永远返回空！

示例（在 PowerShell 中向平板发送命令并拿回输出）：
```powershell
$sp = New-Object System.IO.Ports.SerialPort 'COM3', 115200, 'None', 8, 'One'
$sp.DtrEnable = $true
$sp.RtsEnable = $true
$sp.ReadTimeout = 1000
$sp.Open()
$sp.Write("`r")
Start-Sleep -Milliseconds 200
$sp.DiscardInBuffer()
$sp.Write("uname -a; ioreg -rn PianoPower -w0 | head -n 40`r")
Start-Sleep -Milliseconds 800
Write-Output $sp.ReadExisting()
$sp.Close()
```
也可以直接使用仓库自带的 `python scripts/host/com3_run.py "uname -a"`。

### 7.2 常见问题与快速排错
1. **如何切换前/后摄像头？**
   - 系统默认输入设备为前置摄像头（`OV32D40`），后置为 `S5KJN1`。在 Photo Booth 顶部菜单栏点击「摄像头」或在微信视频设置中直接切换即可（Photo Booth 预览窗口本身可能因应用层逻辑不显示悬浮切镜按钮，属 macOS 原生应用特性，从菜单栏切换完全正常）。
2. **USB-C 扩展坞热拔插失灵？**
   - 本 `v6 (v1.1.0)` 已内置 `ReverseVbus.h` + `PianoPower.cpp` 的隔离态重武装补丁，拔下重插即可重新上电识别；若个别高功耗扩展坞触发保护，拔出等待 2 秒后重插即可。
3. **PD 快充功率、USB 冷启动初期与电量计遥测说明**
   - **Fixed 9V（~14 W）与 PPS 9V（最高 22.5 W）区别**：当前已默认开启 `piano-power-hv=2` 并解除 `mippsRequired` 与 UCSI 轮询取消 `FCC=3200 mA` 的死锁。对仅广播固定 9V PDO 的普通 PD 充电器，小米 ADSP 固件按 `1.6 A` 签发合约（实测稳态 `8.87 V × 1.594 A = 14.1 W`，电池净充 `~10.4 W`）；使用支持 **PD PPS 9V/11V** 的快充头最高可拉至 `9V / 2.5 A (22.5 W)`。
   - **USB 5V 冷启动前 ~2 分钟**：刚冷启动进入 macOS 时，系统后台初始化功耗偏高且小米 PMIC 存在硬件冷启动充电锁存（电池电流暂为 `0 mA`），开机约 2 分钟后 `PianoPower` 会自动触发 `kick`（`0x2003 = 0 → 1`）解锁恢复正常快充；电量超过 85%（5V 浮充 `4.40 V`，9V 浮充 `4.48 V`）后进入恒压涓流段属锂电池正常保护。
   - **COM3 一键核验充电与功耗**：可通过 `COM3` 执行以下短命令核对 `AppleSMC`、5 秒电量计同步（`PackAgeMs` 应 `< 5000 ms`）与实时功率；查看历史内核日志时务必加上 `processID == 0` 过滤（切勿直接无过滤运行 `log show`，否则扫描用户态日志会卡住串口）：
     ```bash
     ioreg -rn AppleSMC | head -n 10
     ioreg -rn AppleSmartBattery -w0 | grep -E "PowerTelemetryData|InstantAmperage|Voltage|AdapterDetails"
     ioreg -rn PianoPower -w0 | grep -oE '"PackAgeMs"=[0-9]+|"AppliedFCC"=[0-9]+|"AppliedICL"=[0-9]+'
     log show --last 5m --style compact --predicate 'processID == 0 AND eventMessage CONTAINS "PianoPower:"' | grep -E "charging:|mca: write"
     ```
4. **刷坏 / 无法启动 / 想撤销改分区回到单系统 Android 如何救砖？**
   - **仅 macOS 引导异常**：因为从未动过 `boot_a/b` 与 Android / Windows / `macos` 数据盘，系统底层完全安全。重启进 Fastboot，用黄金 RAM 镜像执行 `fastboot boot <黄金备份>.img` 即可临时进桌面；或直接重刷上一版验证过的 `esp-piano-macos-*.simg` 到 `MACOS_ESP` 即瞬间恢复。
   - **彻底撤销手动改分区，恢复原厂单系统 Android 分区布局**：在 OrangeFox Recovery 中把第 1.2 节备份的完整 GPT 备份文件 `gpt-full.bin` 推回平板并恢复，再执行 Format Data：
     ```powershell
     adb push D:\macos\backups\device-bak\gpt-full.bin /tmp/
     adb shell "sgdisk --load-backup=/tmp/gpt-full.bin /dev/block/sda && sgdisk -v /dev/block/sda"
     ```
     之后在 Recovery 执行 **Format Data (`yes`)** 并进入 Fastboot 执行 `fastboot erase metadata`，即可完整回到出厂满容量的单系统 Android。
