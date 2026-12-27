# 03 · 50 颗物理硬件光追 (`SM_TTU`) 验证、软件 VBIOS 思路与跨架构对照

## 1. 50 颗物理硬件 RT Cores (`SM_TTU`) 激活与实机验证

### 1.1 为什么部分旧版工具显示“支持光追”但硬件光追实际未开？
在审计旧版 `NVPermissive` / 封装工具套件时发现，其内置的引导模块为 **`2026-09-06` 编译的旧版 `core d06e49d`**；而 GA102 的硬件光追使能位 **`SM_TTU`（`FEAT_OVR_QUADRO 0x823808 = 0x03900888`）** 是在 **`2026-10-15`（`core 4c32b72` 及后续 `f187900`）** 才加入的新特性。

因此，使用旧版引导时即使 Windows 已安装支持光追的驱动，实测寄存器仍为：
- `0x823808 (FEAT_OVR_QUADRO) = 0x00000381`（`SM_TTU = 0, TTU_OVR = 0`）
- `0x823814 (FEAT_READOUT) = 0x00000033`

升级至包含 `SM_TTU` 写入的 `2026-10-15+` 核心后，实测寄存器变为（见 [evidence/gen3_probe_log.txt](../evidence/gen3_probe_log.txt)）：
- **`0x823808 (FEAT_OVR_QUADRO) = 0x03900888`**（`SM_TTU = 1, TTU_OVR = 1`）
- **`0x823814 (FEAT_READOUT) = 0x00000300`**

### 1.2 DirectX 12 API 实测验证
在 Windows 11 上通过 DirectX 12 `CheckFeatureSupport(D3D12_FEATURE_D3D12_OPTIONS5)` 对 CMP 90HX 实测查询，返回最高硬件光线追踪等级：
- **`D3D12_RAYTRACING_TIER_1_2`（`RaytracingTier = 12`）**

> **注（物理规模核正）**：CMP 90HX 为 `GA102-100` 精简核心，物理启用 **50 组 SM**（6,400 CUDA 核心 + 200 Tensor 核心 + **50 颗物理硬件 RT Cores**），并非消费级满血 RTX 3080 的 68 组 SM。

---

## 2. 跨架构对照：为何 Turing (`30HX/40HX/50HX`) 与 Ampere (`70HX/90HX`) 能力边界不同？

结合对 [cat3399/cmp40hx-display-unlock](https://github.com/cat3399/cmp40hx-display-unlock) 与 [Cyridd/cmpunlocker](https://github.com/Cyridd/cmpunlocker) 的对比研究，两代架构的本质分界线在于 **Fuse Row 0/1 Resense 防篡改熔丝**：

| 维度 | Turing 矿卡 (`CMP 30HX / 40HX / 50HX`) | Ampere 矿卡 (`CMP 70HX / 90HX`) |
| :--- | :--- | :--- |
| **Row 0/1 熔丝重感应** | 未被物理熔丝封死，可软件覆盖 `0x021xxx` 熔丝影子 | 物理烧断 `OPT_SECURE_FUSE_RESENSE_DISABLE=1`，`DSOV=1` 锁死 `0x820xxx` |
| **PCIe Gen3 软解** | ✅ 硬件层面可行（40HX / 30HX 均已实机实现 Gen3 x16） | ❌ GA102 LTSSM 熔丝门控硬钳位，纯软封顶 **Gen2 x16** |
| **硬件光追 (RT Cores)** | 需走易失熔丝影子路径（40HX 已实现） | ✅ 通过 `0x823808 (SM_TTU)` 特征覆盖旁路直接开启（90HX 实测 `Tier 1.2`） |
| **Resizable BAR** | ✅ 40HX / 30HX 可扩至 8 GiB | ✅ 90HX 可通过 [NvReBar90HX](../efi/NvReBar90HX/nv_rebar_90hx.c) 扩至 **16 GiB** |
| **物理显示输出 / 编解码** | 带完整物理电路的特定板型（如华硕 `CG161P` 40HX）可纯软点亮；30HX/40HX 可开 NVDEC/NVENC | 公版 `PG132` 90HX 无物理显示口，且 `OPT_DISPLAY` / `NVENC` / `NVDEC` 均受 `DSOV=1` 阻断 |

---

## 3. 可迁移至 90HX 的零刷机调优思路：Windows 注册表 `vbios` 覆盖

从 `cmp40hx-display-unlock` 中值得迁移到 CMP 90HX 的另一项零风险特性是 **Windows `nvlddmkm.sys` 原生注册表 `vbios` (`REG_BINARY`) 覆盖机制**：
- 虽然无法借此绕过开机早期硬件已执行的 PCIe Gen3 熔丝门控，但驱动初始化时会优先加载显示类键下的 `vbios` 注册表二进制表；
- 这意味着无需使用 `nvflash` 冒刷砖风险动物理 SPI ROM 芯片，即可纯软件自定义 90HX 的 **功耗上限（Power Limit）、风扇温控曲线与频率/电压表**，随时删除注册表键值重启即可复原。
