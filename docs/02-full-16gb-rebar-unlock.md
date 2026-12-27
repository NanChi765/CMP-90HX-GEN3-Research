# 02 · CMP 90HX (`GA102`) 16 GiB 满血 Resizable BAR 原理与实机验证

## 1. 为什么 CMP 90HX 默认只有 `256 MiB` BAR1？

虽然 CMP 90HX 物理板载 **10 GB GDDR6X** 显存，但其矿卡 VBIOS 出厂默认将 `BAR1` 窗口限制在 **`256 MiB`**（`size_idx = 8`），并由 `NV_XVE_CYA_2` 与受 PLM 保护的 `XVE` 配置寄存器阻断了系统固件在枚举期将其扩展至 16 GiB。

在 **AI 本地大模型推理、高吞吐显存拷贝与高画质 3D 游戏** 场景中，开启 **16 GiB 满血 Resizable BAR** 可让 CPU 通过单次大窗口直接寻址全部 10 GB 显存，避免 `256 MiB` 滑动窗口的频繁重映射开销。

---

## 2. `NvReBar90HX.efi` 核心工作原理

源码位于 [efi/NvReBar90HX/nv_rebar_90hx.c](../efi/NvReBar90HX/nv_rebar_90hx.c)（1,516 行零外部 SDK 依赖纯 C 语言独立 UEFI 应用），在预启动 PLM 解锁完成后执行以下 5 步安全事务：

### 步骤 1：身份与 PLM 前置检查
- 自动枚举 PCIe 拓扑，定位 `10de:220d`（CMP 90HX）及其直连上游 Root Port 桥（如 `00:01.0`）；
- 验证 `XVE_B_PLM (0x088AB4)`、`NV_XVE_PROTECT_OTHER_PLM (0x088FE8)` 与 `NV_XVE_PROTECT_CYA_PLM (0x088FEC)` 均已处于 L0 可写态（`0xFFFFFFFF`）。

### 步骤 2：解锁 GA102 XVE ReBAR 能力通告与 `ExtCap 0x0015` 锁存
- 向 `NV_XVE_CYA_2 (0x088724)` 写入 `0x30`（打开 ReBAR CYA 位）；
- 核对 `NV_XVE_REBAR_CFG (0x088DCC) = 0x80000008`（`EN=1`, `sel=8 -> 16384 MiB`）；
- 遍历 PCIe Extended Capability 链表找到 **`ExtCap 0x0015` (Physical Resizable BAR)**（本机位于配置空间 `0xBB0`）：
  - `entry[0]` (`BAR0`): `CAP@0xBB4 = 0x00000100`, `CTL@0xBB8 = 0x00000460` (`size_idx=4 -> 16 MiB`)
  - **`entry[1]` (`BAR1`)**: `CAP@0xBBC = 0x0007FC00`, `CTL@0xBC0` 写入 **`0x00000E01`**（`size_idx = 14 -> 16384 MiB`；亦支持 `8g` -> `size_idx = 13` / `4g` -> `size_idx = 12`）
  - `entry[2]` (`BAR3`): `CAP@0xBC4 = 0x00000200`, `CTL@0xBC8 = 0x00000503` (`size_idx=5 -> 32 MiB`)

### 步骤 3：物理地址宽度与无冲突 64-bit 窗口规划
- 通过 `CPUID(0x80000008)` 动态读取 CPU 真实物理地址宽度（如 Intel Comet Lake-S 为 **39-bit = `0x7F_FFFF_FFFF`**），绝不越界分配；
- 读取 UEFI `GetMemoryMap()` 与全部其他 PCI 设备/桥的 BAR 与窗口，在主板 Root Complex 活跃的 64-bit 预取 MMIO 解码池（`PNP0A08` 256 GiB 窗口）内寻找自然对齐、零重叠的新基址；
- 本机规划结果：
  - `BAR1`：`256 MiB @ 0x006000000000` → **`16384 MiB (16 GiB) @ 0x006400000000`**
  - `BAR3`：`32 MiB @ 0x006010000000` → **`32 MiB @ 0x006800000000`**

### 步骤 4：事务式桥窗口与 BAR 重编程
- 短暂关闭 GPU `MSE/BME` 与上游桥 `MSE`；
- 写全 1 探针核验硬件 `BAR1` 地址掩码确已扩展至 **`16384 MiB`**；
- 更新上游 Root Port 的 64-bit Prefetchable Memory Base/Limit 及 GPU `BAR1` / `BAR3` 64-bit 寄存器，重新开启解码。

### 步骤 5：CR3 页表保护见证读与自动回滚
- 沿当前 UEFI `CR3` 页表确认新地址映射安全后，对 `BAR1[+0]`, `BAR1[+256M]`, `BAR1[+8192M]` 及 `BAR3[+0]` 发起真实 MMIO 读操作，并检查 Root Port 的 `PriSts` / `SecSts` 确认 **0 Master-Abort（TLP 已被 GPU 硬件正常认领）**；
- 任何一步校验未通过时，自动 100% 回滚全部桥窗口、BAR 与 `ExtCap 0x0015` 寄存器，确保不黑屏、不卡死。

---

## 3. 实机验收证据

### 3.1 UEFI Shell 实测输出（2026-12-26 01:31）
![NvReBar90HX UEFI Success](../assets/rebar16_uefi_success.jpg)

关键读回：
- `BAR0 mirror CTL readback: 0x00000e01 (latched_idx=14)`
- `Hardware BAR1 mask probe: 16384 MiB (want 16384 MiB)`
- `MMIO Witness: BAR1[+0]=0x00000000 BAR1[+256M]=0x00000000 BAR1[+8192M]=0x00000000 BAR3[+0]=0x00000000`
- `RootPort PCIe Status: PriSts=0x0010 SecSts=0x0000 (0 Master-Abort -> TLP CLAIMED BY GPU!)`
- `BAR1 Aperture : 16384 MiB (16 GiB) @ 0x006400000000`

### 3.2 Windows 11 驱动层与 GPU-Z 实测输出（2026-12-26 01:34）

见 [evidence/gen3_probe_log.txt](../evidence/gen3_probe_log.txt#L180-L220) 与 GPU-Z 截图：

```text
BAR0 (MMIO)  :    16 MiB @ 0x000080000000
BAR1 (VRAM)  : 16384 MiB @ 0x006400000000 [16.0 GiB FULL ReBAR ON!]
BAR3 (INST)  :    32 MiB @ 0x006800000000
0x088724  NV_XVE_CYA_2_REBAR  = 0x00000030 [ReBAR CYA OPEN (0x30)]
0x088BC0  XVE_REBAR_CTL0      = 0x00000E01 [BAR1, size_idx=14 -> 16384 MiB]
0x088DCC  NV_XVE_REBAR_CFG    = 0x80000008 [EN=1, sel=8 -> 16384 MiB]
```

![GPU-Z Resizable BAR Enabled](../assets/rebar16_gpuz_enabled.png)

> **关于 GPU-Z "Resizable BAR: Enabled" 的重要辨析**：部分仅通过驱动层改表的工具也能让 GPU-Z 标出 `Enabled` 状态，但实际 `BAR1` 可能仍停留在 `256 MiB`。判断是否真正开启满血 ReBAR，请务必以 `NV2080_CTRL_CMD_BUS_GET_PCI_BAR_INFO` / `nvidia-smi -q` 中的 **`BAR1 Memory Usage Total = 16384 MiB`**（或运行 [tools/read_90hx_bar0.py](../tools/read_90hx_bar0.py) 读取 `BAR1: 16384 MiB` 与 `0x088BC0 = 0x00000E01`）为准。
