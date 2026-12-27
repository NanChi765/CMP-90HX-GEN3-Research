# 01 · CMP 90HX (`GA102`) PCIe Gen3 硅片硬墙实机取证与证伪

## 1. 研究目标与背景

在 Turing 架构矿卡（CMP 40HX `TU106`、CMP 30HX `TU116`）通过 **Fuse Row 0/1 Resense (`FUSE_DEBUGCTRL`)** 改写易失熔丝影子成功实现 PCIe Gen3 x16 后，本文档记录在 **Ampere 架构 CMP 90HX (`GA102-100`, `10de:220d`)** 上对纯软件/固件解锁 PCIe Gen3 所做的全路径实机取证。

**最终结论**：在不破坏芯片物理 OTP 熔丝的前提下，**CMP 90HX (`GA102`) 纯软件/固件解锁 PCIe Gen3 的所有路径均已碰壁并完成硅片级证伪**，链路速率硬件封顶 **PCIe Gen2 x16 (`5.0 GT/s`)**。

---

## 2. GA102 关键熔丝与保护状态基线（58 项 BAR0 实测）

完整只读快照见 [evidence/bar0_snapshot.txt](../evidence/bar0_snapshot.txt)（通过官方 `nvlddmkm` `EXEC_REG_OPS` 读取，58/58 可读）：

| BAR0 偏移 | 寄存器名称 | 实测值 | 硬件含义 |
| :--- | :--- | :--- | :--- |
| `0x000000` | `PMC_BOOT_0` | `0xB72000A1` | GA102 Ampere A1（CMP 90HX） |
| `0x820040` | `NV_FUSE_EN_SW_OVERRIDE` | `0x00000001` | 软件覆盖总开关已置位 |
| `0x820084` | `NV_FUSE_DISABLE_SW_OVERRIDE_STATUS (DSOV)` | **`0x00000001`** | **关键锁死**：禁用 `0x820xxx` 熔丝影子软件写回 |
| `0x820B7C` | `OPT_SECURE_FUSE_DEBUGCTRL_WR_SECURE` | **`0x00000001`** | 熔丝级启用 `DEBUGCTRL` 写保护 |
| `0x821058` | `OPT_SECURE_FUSE_RESENSE_DISABLE` | **`0x00000001`** | **关键熔丝**：物理烧断禁用安全熔丝重感应（封死 Turing 同款 Row 0/1 Resense 漏洞） |
| `0x820250` | `OPT_DISABLE_GEN3_SPEED` | `0x00000001` | Gen3 禁用熔丝已烧断 |
| `0x82057C` | `OPT_PCIE_BOOT_GEN23_DISABLE` | `0x00000001` | 启动期 Gen2/3 禁用熔丝已烧断 |
| `0x820580` | `OPT_PCIE_BOOT_GEN3_DISABLE` | `0x00000001` | 启动期 Gen3 禁用熔丝已烧断 |
| `0x088084` | `XVE_LINK_CAP` | `0x00453D02` | 配置空间最大速度钳死在 Gen2 (`0x2`) |
| `0x08860C` | `XVE_VSEC_DEVICE` | `0x00000801` | bit 11 (Gen2)=1，**bit 12 (Gen3)=0** |

---

## 3. 三重独立验证：确认 GA102 存在硬件级 Gen3 硬门控

### 验证一：`VSEC_DEVICE` 与 `XVE_LINK_CAP` 硬件只读钳位
![GA102 VSEC Hard Gate](../assets/gen3a_vsec_hard_gate.jpg)

在预启动阶段打开包含 `XVE_B_PLM (0x088AB4)`、`XP3G_PLM0 (0x08E1B0)` 及 `PLM_DEBUGCTRL (0x8200E0)` 在内的 **13 个 PLM 保护门（全部读回 `0xFFFFFFFF`）** 后，执行 `XP3G` 覆盖写入（`0x08E12C/11C/110`）、`VSEC_HIERARCHY (0x088610 = 0x1001)`、`XVE_FUSE_OVERRIDE (0x08872C = 0x0E)` 与直写 `XVE_LINK_CAP (0x088084 = 0x00453D03)`：
- `NV_XVE_VSEC_DEVICE (0x08860C)` 始终保持 `0x00000801`（`gen3_bit12 = 0`）；
- `NV_XVE_LINK_CAP (0x088084)` 写入 `0x00453D03` 后立即读回 `0x00453D02`，证实其低 4 位在 GA102 上由熔丝组合逻辑硬连线钳位。

### 验证二：跳过 GPU `LnkCtl2` 写入、保留物理层 `local = 3 (8.0 GT/s)` 实机重训练
![GA102 Gen3B v2 LTSSM Clamp](../assets/gen3b_v2_ltssm_clamp.jpg)

为排除“配置空间 `0x0880A8` 反冲物理层 `0x08C1C0`”的干扰，在实测中保住 BAR0 物理层 `NV_XP_PL_LINK_CONFIG_0 (0x08C040) = 0x80045800`（8.0 GT/s）与 `NV_XP_PL_LCTRL_2 (0x08C1C0) = 0x00130000`（`local = 3`）不被覆盖（GPU `LnkCtl2 = 0x0001`），仅将主板 Root Port `LnkCtl2` 设为 `0x0043`（`TLS = 3`）并触发 `Retrain Link`：
- **惊人实测现象**：尽管 GPU 配置空间 `LnkCtl2` 仍是 Gen1 (`0x0001`)，链路仍在 `round=1 attempt=0` 直接从 `0x1101` (Gen1) 跳升至 **`SUCCESS GPU=0x1102` (Gen2 x16, `RP=0xd102`)**！
- **结论闭环**：这直接证明：① 物理层 TS1/TS2 速率通告确实受 `0x08C1C0` 驱动；② **在 GA102 的 XP 物理层 LTSSM 硬件逻辑内部，`local = 3` 被烧断的 `OPT_DISABLE_GEN3_SPEED` / `OPT_PCIE_BOOT_GEN3_DISABLE` 熔丝门控强制降级钳位到了 `5.0 GT/s`（Gen2）**。

### 验证三：`PLM_DEBUGCTRL (0x8200E0) = 0xFFFFFFFF` 下的 `NV_FUSE_DEBUGCTRL (0x820060)` 非 OTP 探测

见 [evidence/gen3_probe_log.txt](../evidence/gen3_probe_log.txt)（2026-12-26 00:48:48 实测）：
- 逐位测试 `0x820060` bit 0..4（读-改-写并立即复原，绝不触碰 OTP 写寄存器）：
  - bit 0 / 2 / 3 / 4 均可成功锁存并恢复；bit 1 被硬件阻止（`POST=0x0`）；
  - 全程 **`NV_FUSE_DSOV (0x820084)` 纹丝不动，始终为 `0x00000001`**。
- 实锤 `OPT_SECURE_FUSE_RESENSE_DISABLE = 1` 在硅片层彻底封死了通过 `DEBUGCTRL` 清除 `DSOV` 的路径。

---

## 4. 附：实测芯片拓扑与 SM 熔丝分布（只读 `CmpFuseScan`）

同一张 CMP 90HX (`10de:220d`) 的只读熔丝拓扑摘要如下（供后续硬件研究者参考）：
- **物理阵列**：`GA102` 7 GPC × 6 TPC = 42 TPC = 84 SM；6 FBP / 12 LTC（5 active FBP = 10 GB GDDR6X）
- **出厂启用**：25 TPC = **50 SM**（6,400 CUDA / 200 Tensor / 50 RT Cores）
- **物理标坏 (`DEFECTIVE`)**：10 TPC = 20 SM（GPC1 整组 6 TPC 全坏 + GPC0/2/5/6 各坏 1 TPC）
- **被屏蔽但未标坏的余量**：7 TPC = 14 SM（其中现役 GPC3/GPC4 内各 1 TPC = +4 SM，停用 GPC0 内 5 TPC = +10 SM）——但因 `DSOV = 1` 焊死，纯软件无法改写 `0x820xxx` 熔丝影子解锁这些单元。
- **媒体 / 显示熔丝**：`NVENC DISABLE=1 (DEF=0)`、`NVDEC DISABLE=3 (DEF=0)`、`OFA DISABLE=1 (DEF=0)`、`DISPLAY DISABLE=1 (DEF=0)`，同样受 `DSOV = 1` 保护无法纯软覆写。
