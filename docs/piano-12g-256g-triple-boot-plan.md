# 小米平板 8 Pro（`piano`，12GB + 256GB）三系统移植与构建清单

> **⚠️ 历史规划文档（已废弃）**：本文记录的是 2026-12-21 早期方案规划。实际落地方案与最新刷入步骤请一律以 **[docs/FLASHING_GUIDE.md](FLASHING_GUIDE.md)** 为准（特别是 **`MACOS_ESP` 实际为 `1.00 GiB / 0x40000000`**，非下文的 `2.00 GB`；且 `macos` 分区名必须**全小写**）。

本清单基于 **2026-12-21** 对本机平板的只读实测数据，以及 `UniXNU/UniXNU` 与 `lenzhang/UniXNU-xiaomipad8pro` 本地源码核查整理。

> **当前安全状态**：平板现有 **ColorOS + KSU「Piano 多系统」+ WOA Windows** 双系统 **完全未改动**。在拿到可引导的 macOS 镜像并通过 `fastboot boot` 无损验证之前，**不要缩小 Windows 分区 `37 OS`**。

---

## 一、真机实测档案（已完成）

| 项目 | 实测值 |
| --- | --- |
| 设备代号 / 型号 | `piano` / Xiaomi Pad 8 Pro |
| 序列号 | `<REDACTED>` |
| Bootloader | `unlocked: yes` |
| 当前槽位 | `a`（双槽位 `a/b`） |
| Android 内核 | `6.6.118-android15-8-gf72a02f47f4b-abogki551678766-4k` |
| RAM SKU 校验 | `ram_profiles.py --dt-reg` → **`12g`**（已验证） |
| DDR 顶端（`/memory/reg`） | **`0xb00000000`**（连续 DRAM 9 GiB，XNU 窗口 `9212 MiB`，`/pram 0xaffe00000`，GPU 上限 `6144 MiB`） |
| 存储（`/dev/block/sda`，LUN 0） | `244.78 GB`（4096 字节扇区，37 个分区，`LastUsable = 64167930`） |
| 救砖逃生方式 | **ABL 从不被写入**；任意状态长按 **电源键 + 音量减 15–20 秒** 可强制回 `fastboot` |

---

## 二、已完成的备份（全部本地校验通过）

所有备份均位于 `c:\antigravity work space\macos\backups\`：

1. **Windows `ESP`（`E:\`）完整文件**：`backups\esp-E-backup\`（`125` 个文件，`34.41 MB`）
2. **启动分区镜像 + GPT 表头**（`backups\boot-images\`，**20 个 `.img`/`.bin` 已生成 SHA-256 清单 `sha256.txt`**）：
   - `boot_a.img` / `boot_b.img`（96.00 MB × 2）
   - `init_boot_a.img` / `init_boot_b.img`（8.00 MB × 2，含 KSU 相关内容）
   - `vendor_boot_a.img` / `vendor_boot_b.img`（96.00 MB × 2）
   - `recovery_a.img` / `recovery_b.img`（100.00 MB × 2）
   - `dtbo_a.img` / `dtbo_b.img`（24.00 MB × 2）
   - `vbmeta_a.img` / `vbmeta_b.img` / `vbmeta_system_a.img` / `vbmeta_system_b.img`（128 KB × 4）
   - `uefi_a.img` / `uefi_b.img`（5.00 MB × 2）
   - `uefivarstore.img`（512 KB）
   - `sda-gpt-head-1m.bin` / `sde-gpt-head-1m.bin`（1.00 MB × 2）
   - `memory-reg.bin`（272 字节）
3. **元数据快照**：`fastboot-getvar.txt`、`disk2-partitions.csv`、`sda-gpt-parsed.txt`、`by-name.txt`、`proc-partitions.txt`、`device-props.txt`、`ram-<SERIAL>.json`。

---

## 三、三系统分区规划（保留 ColorOS + Windows，给 macOS `45 GB`）

> **严禁直接运行 `UniXNU-xiaomipad8pro` 的官方写盘脚本**（其默认布局针对 512 GB 单系统，会重划 `userdata` 并覆盖 `boot_a`）。

| 分区号 | 名称 | 当前大小 | 规划后大小 | 说明 |
| --- | --- | --- | --- | --- |
| 1 – 32 | Android/高通基础 | ~876 MB | **不变** | 绝不修改 |
| 33 | `super` | 13.00 GB | **不变** | ColorOS 系统 |
| 34 | `userdata` | 115.00 GB | **不变** | ColorOS 数据（**完整保留 KSU 与「Piano 多系统」模块**） |
| 35 | `ESP` (`E:`) | 300 MB | **不变** | Windows 专用 ESP（剩 ~260 MB，不混用） |
| 36 | `MSR` (`F:`) | 16 MB | **不变** | Windows 保留分区 |
| 37 | `OS` (`G:`) | 115.62 GB（剩 73.09 GB） | **~70.62 GB**（剩 ~28 GB） | 从末尾无损缩小 **45 GB** |
| **新建 38** | **`MACOS_ESP`** | — | **1.00 GiB**（4K FAT32，`0x40000000`） | UniXNU / macOS 专用 ESP（与 Windows 隔离） |
| **新建 39** | **`macos`** | — | **43.00 GiB** | macOS 系统与 Data 池（高于文档最低要求 `16 GiB`） |

**三系统切换策略**：
- **ColorOS ↔ Windows**：继续使用现有的 KSU「Piano 多系统」模块；
- **macOS**：测试期用 `fastboot boot <boot-image>.img` 从内存临时引导（零写入）；稳定后再单独保存 UniXNU boot 镜像作为第三个切换项。

---

## 四、本地仓库与构建输入（已克隆并完成 dry-run）

- 上游框架：`c:\antigravity work space\macos\repos\UniXNU`（含 `scripts/linux/` 纯 Linux XNU 编译工具链）
- 下游设备：`c:\antigravity work space\macos\repos\UniXNU-xiaomipad8pro`（含 `piano` 全部配置、补丁、`12g` RAM 配置）
- **目标 IPSW（已通过 `fetch-ipsw.py --dry-run` 校验）**：
  - `UniversalMac_27.3_26C5035r_Restore.ipsw`（选择性下载约 `14.0 GB`，解包后占用 `31.5 GB`）
  - 需 macOS 侧工具：`ipsw`（取 AEA 密钥）、`aea`（解密）、`compression_tool`（LZFSE 解压）
- **构建必须补齐的 4 项输入（G1–G4）**：
  1. **G1**：KDK 头文件、`ld-classic`（需 Apple 开发者账号）及 4 组原生 kext 头文件（目前无公开下载/生成脚本）
  2. **G2**：`K273_BASE_TRUST` + `K273_BASE_TRUST_SHA256`（可自建）
  3. **G3**：`K273_SEED` + `K273_SEED_SHA256`（可自建干净种子）
  4. **G4**：A830 Metal/Turnip 开源输入（见 `tooling/metal/UPSTREAM`；可独立拉取并应用补丁）

---

## 五、拿到 Apple Silicon Mac 环境后的执行顺序

1. 在 Apple Silicon Mac（macOS 27.2.1+、Xcode 27.2、≥90 GiB 可用空间）中同步 `UniXNU-xiaomipad8pro`，导出 `UNIXNU_RESEARCH="$PWD/out/unixnu-research"`。
2. 执行 `python3 scripts/fetch-pins.py` 与 `bash tooling/repro/check-host.sh`（确认 `0 FAIL`）。
3. 执行 `python3 -I tooling/repro/fetch-ipsw.py --remove-aea` 拉取并校验 IPSW 成员。
4. 补齐 G1–G4 输入后，指定 **`PIANO_RAM_PROFILE=12g`** 构建内核、ADT（`piano-k27-12g.adt`）与 RAM 启动镜像。
5. 传回本机 Windows，先跑 **零写入 `fastboot boot`** 验证 `12g` 内存窗口能否正常启动：
   - 若成功点亮，再按本文第三节把 `37 OS`（`G:`）无损缩小 **45 GB**，创建 `MACOS_ESP`（2 GB）与 `MACOS`（~43 GB）并手动接入写入。
   - 若遇异常，长按 **电源键 + 音量减 15–20 秒** 回 `fastboot`，或用 `backups\boot-images\` 与 `backups\esp-E-backup\` 恢复。
