# CMP 90HX (`GA102-100`) Hardware Research & Full 16 GiB Resizable BAR

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Target](https://img.shields.io/badge/Target-NVIDIA%20CMP%2090HX%20(GA102%2010de:220d)-76b900)](docs/02-full-16gb-rebar-unlock.md)
[![Platform](https://img.shields.io/badge/Platform-UEFI%20x64%20%2B%20Windows%2011-0078d4)](efi/NvReBar90HX/nv_rebar_90hx.c)

针对 **NVIDIA CMP 90HX (`GA102-100`, `PCI 10de:220d`, 50 SM / 10 GB GDDR6X)** 的纯易失性硬件寄存器研究、**16 GiB 满血 Resizable BAR (ReBAR) 独立 UEFI 工具 (`NvReBar90HX.efi`)**、**50 颗物理硬件光追 (`SM_TTU` / `D3D12_RAYTRACING_TIER_1_2`) 验证**，以及 **GA102 PCIe Gen3 物理熔丝硬墙的实机取证与证伪**。

> **English Summary**: Hardware research, real-silicon register evidence, zero-BYOVD Windows RM diagnostics, and a freestanding x86_64 C UEFI application (`NvReBar90HX.efi`) for unlocking **Full 16 GiB Resizable BAR** on the **NVIDIA CMP 90HX (`GA102-100`, `10de:220d`)** alongside empirical verification of **50 hardware RT Cores (`D3D12_RAYTRACING_TIER_1_2`)** and proof of **GA102's silicon-fused PCIe Gen3 hard-gate**.
>
> **Zero SPI VBIOS Flash · Zero OTP Fuse Writes (`FUSE_WDATA = 0`) · Zero Third-Party Vulnerable Drivers (Zero-BYOVD) · Source-Only Repository (No Proprietary Blobs)**

---

## 核心成果总览 (Verified Silicon Results)

测试平台：ASUS ROG STRIX B460-F GAMING (Intel Comet Lake-S, 39-bit PA) · NVIDIA CMP 90HX (`10de:220d`, `SUBSYS 1555:10de`, `PMC_BOOT_0 = 0xb72000a1`, 50 SM / 10 GB GDDR6X) · Windows 11 + RainCandy `616.92` (`32.0.16.1692`)

| 研究项目 | 实机验证状态 | 关键寄存器 / API 实测结果 | 详细文档 |
| :--- | :---: | :--- | :--- |
| **16 GiB 满血 Resizable BAR** | ✅ **实机通过** | `BAR1` 由 `256 MiB` 扩容至 **`16384 MiB (16.0 GiB)` @ `0x006400000000`**；`ExtCap 0x0015` `0x088BC0 = 0x00000E01` (`size_idx=14`)；Root Port `0 Master-Abort`；Windows NVML 与 GPU-Z 均显示 `Enabled` | [02-full-16gb-rebar-unlock.md](docs/02-full-16gb-rebar-unlock.md) |
| **50 颗物理硬件光追 (RT Cores)** | ✅ **实机通过** | `FEAT_OVR_QUADRO (0x823808) = 0x03900888` (`SM_TTU=1, TTU_OVR=1`)、`0x823814 = 0x00000300`；DirectX 12 API 实测返回最高级 **`D3D12_RAYTRACING_TIER_1_2`** | [03-raytracing-and-vbios-notes.md](docs/03-raytracing-and-vbios-notes.md) |
| **PCIe Gen2 x16 + 满血算力** | ✅ **实机通过** | 稳定握手 `LnkSta = 0x1102` (`5.0 GT/s x16`)；`SS0 = 0x88888888`, `SS1 = 0x8`, `GFX_SPEED_SELECT = 0x4` | [01-gen3-silicon-hard-wall.md](docs/01-gen3-silicon-hard-wall.md) |
| **纯软件解锁 PCIe Gen3** | ❌ **硅片级证伪** | 即使开齐 XVE/XP/Fuse PLM、保住物理层 `0x08C1C0 = 0x00130000 (local=3)` 并发起 Gen3 重训，`VSEC (0x08860C)` 仍为 `0x00000801 (gen3_bit12=0)`、`XVE_LINK_CAP` 硬只读 `0x00453D02`、GA102 LTSSM 硬件钳位于 `0x1102 (Gen2)`；`DSOV (0x820084) = 1` 由 `OPT_SECURE_FUSE_RESENSE_DISABLE=1` 焊死 | [01-gen3-silicon-hard-wall.md](docs/01-gen3-silicon-hard-wall.md) |
| **纯软开显示接口 / NVENC / NVDEC** | ❌ **受限（无物理口 + `DSOV=1`）** | 公版 `PG132` PCB 无物理显示输出电路；`0x820xxx` 熔丝影子受 `DSOV=1` 硬件封锁 | [03-raytracing-and-vbios-notes.md](docs/03-raytracing-and-vbios-notes.md) |

---

## 实机验证截图 (Hardware Evidence)

### 1. UEFI 阶段 16 GiB Resizable BAR 重映射成功与 0 Master-Abort 校验
![NvReBar90HX 16 GiB UEFI Success](assets/rebar16_uefi_success.jpg)

### 2. Windows 11 GPU-Z 确认 `Resizable BAR: Enabled`（同时 NVML / RM 读回 `BAR1 = 16384 MiB`）
![GPU-Z Resizable BAR Enabled](assets/rebar16_gpuz_enabled.png)

### 3. GA102 PCIe Gen3 物理层熔丝硬门控实测证伪（`local=3` 重训仍被 LTSSM 钳位至 Gen2 `0x1102`，同时激活 `SM_TTU=1` 光追）
![GA102 Gen3 LTSSM Clamp & SM_TTU=1](assets/gen3b_v2_ltssm_clamp.jpg)

---

## 仓库目录结构 (Repository Layout)

```text
cmp90hx-research/
├── README.md                              # 项目总览与快速上手
├── LICENSE                                # MIT 开源协议
├── assets/                                # 实机 UEFI 与 Windows 验证截图
├── docs/
│   ├── 01-gen3-silicon-hard-wall.md       # GA102 PCIe Gen3 硬熔丝门控与 DEBUGCTRL 实测取证
│   ├── 02-full-16gb-rebar-unlock.md       # GA102 16 GiB ReBAR 原理、桥窗口重映射与验收全记录
│   └── 03-raytracing-and-vbios-notes.md   # 50 颗硬件光追验证、90HX Studio 核版本审计与注册表调优思路
├── efi/
│   ├── NvReBar90HX/
│   │   ├── nv_rebar_90hx.c                # 零依赖独立 C 语言 UEFI PE32+ 应用源码（支持 inspect / 8g / 16g）
│   │   └── build_efi.py                   # 纯 MSVC 一键编译与 PE CheckSum 校验脚本
│   └── shell-scripts/                     # UEFI Shell 组合引导脚本模板 (.nsh)
├── tools/
│   ├── read_90hx_bar0.py                  # 零第三方驱动（Zero-BYOVD）纯只读 BAR0 / PLM / ReBAR / RT 快照工具
│   └── probe_90hx_gen3_windows.py         # 零第三方驱动 Windows RM 状态与非 OTP 寄存器探测工具
└── evidence/
    ├── bar0_snapshot.txt                  # 脱敏后的 58 项 GA102 BAR0 只读实测快照
    └── gen3_probe_log.txt                 # 脱敏后的全过程对比日志（256 MiB -> 16384 MiB ReBAR + SM_TTU=1 + DEBUGCTRL 探测）
```

---

## 快速编译与使用 (Quick Start)

### 1. 编译 `NvReBar90HX.efi`（无需安装 EDK2 / gnu-efi）

环境要求：Windows + Python 3.10+ + Visual Studio 2022 C++ Build Tools (x64) + Windows 10/11 SDK (`ucrt`)。

```powershell
python .\efi\NvReBar90HX\build_efi.py
```

脚本会自动定位 `cl.exe` / `link.exe`、以 `/GS- /Zl /W4 /WX /SUBSYSTEM:EFI_APPLICATION /NODEFAULTLIB /ENTRY:efi_main` 编译零导入表、带完整 `.reloc` 重定位表的 PE32+ EFI 程序，并输出至 `build/NvReBar90HX.efi` 及其 SHA-256。

### 2. UEFI Shell 下启用 16 GiB ReBAR

> **前置条件**：
> 1. 主板 BIOS 需启用 **Above 4G Decoding**，关闭 CSM（纯 UEFI 启动）。
> 2. `NvReBar90HX.efi` 仅负责标准 PCIe/XVE ReBAR 扩容与安全窗口重映射，**不包含**第三方 Booter 解锁逻辑；请自行准备上游 `NVPermissive`（建议使用 2026-10-15 及以后支持 `SM_TTU` 的版本，先打开 XVE PLM `0x088AB4 / 0x088FE8 / 0x088FEC`）。

在 UEFI Shell 中按顺序执行（或参考 [efi/shell-scripts/rebar16.nsh](efi/shell-scripts/rebar16.nsh)）：

```text
Shell> connect -r
Shell> NVPermissiveEFI.efi pcie-gen2
Shell> NvReBar90HX.efi inspect        # 先只读检查平台 64-bit 窗口与空闲空间（零写入）
Shell> NvReBar90HX.efi 16g            # 事务式扩容至 16 GiB BAR1（失败自动 100% 回滚）
Shell> bootwin                        # 链式引导 Windows Boot Manager
```

支持的 CLI 参数：`inspect`（只读）、`16g`（默认，CMP 90HX 10 GB 推荐）、`8g`、`4g`。

### 3. Windows 下零漏驱只读核验 (Zero-BYOVD)

无需加载任何第三方内核驱动，直接通过官方 `nvlddmkm.sys` 的 `\\.\NvAdminDevice` / `D3DKMTEscape` 只读核验 BAR1 大小、PLM 与 `SM_TTU` 状态（需管理员权限以读取完整 BAR0 寄存器）：

```powershell
python .\tools\read_90hx_bar0.py
python .\tools\probe_90hx_gen3_windows.py --status
```

---

## 安全与合规声明 (Safety & Repository Policy)

- **零持久硬件修改**：本仓库全部代码与脚本严格禁止写入物理 OTP 熔丝寄存器（`NV_FUSE_FUSEWDATA 0x82000C`、`NV_FUSE_FUSEADDR 0x820008`、`NV_FUSE_FUSECTRL 0x820000` 均在代码中硬编码屏蔽），不刷写 SPI VBIOS；任何测试均可通过断电重启 100% 恢复出厂状态。
- **不含任何专有或第三方二进制文件**：本仓库不包含 NVIDIA / ASUS / RainCandy 专有驱动、VBIOS ROM、微码切片或第三方已编译 EFI 二进制，仅发布原创 C/Python 源码与脱敏实测文档。

---

## 致谢与上游参考 (Credits & References)

- **NVPermissive** (`GreenDamTan` / `RainCandyTech`) — GA102 算力/图形/光追与 PCIe Gen2 预启动基础研究
- **[Cyridd/cmpunlocker](https://github.com/Cyridd/cmpunlocker)** — Turing 易失熔丝影子与 Windows RM 控制接口参考
- **[cat3399/cmp40hx-display-unlock](https://github.com/cat3399/cmp40hx-display-unlock)** — 40HX 显示解锁与 Windows 注册表 `vbios` 软件覆盖思路参考
