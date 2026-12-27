#!/usr/bin/env python3
"""Windows RM diagnostic and staged PCIe Gen3 / PLM probe for NVIDIA CMP 90HX (10de:220d).

Default mode (--status) is strictly READ-ONLY.
Experimental write probes require Administrator privileges and explicit CLI flags,
and are intended to be run ONLY after booting with the All-PLM Opener / Gen3 SBR EFI on USB.

Safety Invariant:
  Physical OTP fuse programming registers (NV_FUSE_FUSEWDATA 0x82000C and
  NV_FUSE_FUSECTRL 0x820000 CMD_WRITE=2) are permanently blocked in code.
"""

import argparse
import ctypes
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
import struct
import sys
import time
import winreg

from read_90hx_bar0 import (
    CMP90_PCI_DEVID,
    D3DKMTTransport,
    NV0000_CTRL_CMD_GPU_ATTACH_IDS,
    NV0000_CTRL_CMD_GPU_GET_ATTACHED_IDS,
    NV0000_CTRL_CMD_GPU_GET_ID_INFO,
    NV0000_CTRL_CMD_GPU_GET_PCI_INFO,
    NV01_DEVICE_0,
    NV2080_CTRL_CMD_BUS_GET_INFO_V2,
    NV2080_CTRL_CMD_BUS_GET_PCI_BAR_INFO,
    NV2080_CTRL_CMD_BUS_GET_PCI_INFO,
    NV2080_CTRL_CMD_GPU_EXEC_REG_OPS,
    NV2080_CTRL_CMD_GPU_EXEC_REG_OPS_NOPTRS,
    NV2080_CTRL_GPU_REG_OP_READ_32,
    NV2080_CTRL_GPU_REG_OP_TYPE_GLOBAL,
    NV20_SUBDEVICE_0,
    NvAdminTransport,
    RmSession,
    TeeLogger,
    close_d3dkmt,
    enum_d3dkmt,
    kernel32,
    open_session,
    shell32,
    try_open_nvadmin,
)

NV2080_CTRL_GPU_REG_OP_WRITE_32 = 0x01
NV2080_CTRL_CMD_BUS_SET_PCIE_SPEED = 0x20801805

DISPLAY_CLASS_GUID_KEY = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
RM_PCIE_LINK_SPEED_NAME = "RMPcieLinkSpeed"
RM_PCIE_LINK_SPEED_GEN3 = 0x5

FORBIDDEN_WRITE_OFFSETS = {
    0x0082000C,  # NV_FUSE_FUSEWDATA (OTP fuse write data - NEVER TOUCH)
    0x00820008,  # NV_FUSE_FUSEADDR  (OTP fuse address - NEVER TOUCH)
    0x00820000,  # NV_FUSE_FUSECTRL  (blocked completely from write ops here)
}

LOG_PATH = Path(__file__).resolve().parent / "gen3_probe_log.txt"

PROBE_REGISTERS = [
    ("XVE_B_PLM", 0x00088AB4),
    ("NV_XVE_PROTECT_OTHER_PLM", 0x00088FE8),
    ("NV_XVE_PROTECT_CYA_PLM", 0x00088FEC),
    ("NV_XVE_PROTECT_NON_CYA_PLM", 0x00088FF0),
    ("NV_XP_PEX_PAD_PLM", 0x0008E1B0),
    ("NV_XP_PROTECT_OTHER_PLM", 0x0008E1B4),
    ("NV_XP_PROTECT_CYA_PLM", 0x0008E1B8),
    ("NV_XP_PROTECT_NON_CYA_PLM", 0x0008E1BC),
    ("NV_XP_PROTECT_PL_LINK_CFG_PLM", 0x0008E1F0),
    ("PLM_DEBUGCTRL", 0x008200E0),
    ("PLM_FUSETIME", 0x008200E4),
    ("FEAT_OVR_ECC_PLM", 0x00823800),
    ("FEAT_OVR_PLM", 0x00823804),
    ("XVE_LINK_CAP", 0x00088084),
    ("XVE_LINK_CTRL_STATUS", 0x00088088),
    ("XVE_LINK_CAP2", 0x000880A4),
    ("XVE_LINK_CTRL2", 0x000880A8),
    ("NV_XVE_PRIV_MISC_1", 0x0008841C),
    ("NV_XVE_VSEC_DEVICE", 0x0008860C),
    ("NV_XVE_VSEC_HIERARCHY", 0x00088610),
    ("NV_XVE_CYA_2_REBAR", 0x00088724),
    ("NV_XVE_FUSE_OVERRIDE", 0x0008872C),
    ("XVE_REBAR_ECAP_HDR", 0x00088BB8),
    ("XVE_REBAR_CAP0", 0x00088BBC),
    ("XVE_REBAR_CTL0", 0x00088BC0),
    ("NV_XVE_REBAR_CFG", 0x00088DCC),
    ("NV_XP_PL_LINK_CONFIG_0", 0x0008C040),
    ("NV_XP_PL_LCTRL_2", 0x0008C1C0),
    ("NV_XP_PL_CYA_0", 0x0008C2C0),
    ("XP3G_OVR0", 0x0008E110),
    ("XP3G_OVR3", 0x0008E11C),
    ("XP3G_VAL3", 0x0008E12C),
    ("NV_FUSE_EN_SW_OVERRIDE", 0x00820040),
    ("NV_FUSE_DEBUGCTRL", 0x00820060),
    ("NV_FUSE_DSOV", 0x00820084),
    ("FEAT_OVR_QUADRO", 0x00823808),
    ("FEAT_READOUT", 0x00823814),
]


def assert_safe_write_target(offset: int) -> None:
    if offset in FORBIDDEN_WRITE_OFFSETS:
        raise PermissionError(f"SAFETY BLOCK: Refusing write to protected fuse controller offset 0x{offset:06X}")


def exec_reg_ops(s: RmSession, h_sub: int, ops_spec: list[tuple[int, int, int, int]]):
    """Execute a batch of NV2080_CTRL_GPU_REG_OP items.

    Each item in ops_spec is (reg_op, offset, value_lo, and_n_mask_lo).
    For WRITE_32, nvlddmkm computes: new_val = (cur_val & ~and_n_mask_lo) | value_lo.
    Returns list of (reg_status, val_lo).
    """
    for reg_op, off, _, _ in ops_spec:
        if reg_op != NV2080_CTRL_GPU_REG_OP_READ_32:
            assert_safe_write_target(off)

    count = len(ops_spec)
    ops_buf = bytearray(count * 32)
    for idx, (reg_op, off, val_lo, and_n_mask_lo) in enumerate(ops_spec):
        base = idx * 32
        struct.pack_into(
            "<BBBBIIIIIII",
            ops_buf,
            base,
            reg_op,
            NV2080_CTRL_GPU_REG_OP_TYPE_GLOBAL,
            0,
            0,
            0,
            0,
            off,
            0,
            val_lo & 0xFFFFFFFF,
            0,
            and_n_mask_lo & 0xFFFFFFFF,
        )

    ops_arr = (ctypes.c_ubyte * len(ops_buf)).from_buffer(ops_buf)
    params = bytearray(48)
    struct.pack_into("<IIIIIIQ", params, 0, 0, 0, 1, 0, 0, count, ctypes.addressof(ops_arr))

    for _, fn in (("NVOS54 ptr", s.control_ptr), ("NVOS63 inline+ptr", s.control_inline)):
        try:
            p_copy = bytearray(params)
            st = fn(h_sub, NV2080_CTRL_CMD_GPU_EXEC_REG_OPS, p_copy)
            if st == 0:
                out = []
                for idx in range(count):
                    base = idx * 32
                    out.append((ops_buf[base + 2], struct.unpack_from("<I", ops_buf, base + 20)[0]))
                return out
        except Exception:
            pass

    noptrs = bytearray(24 + 100 * 32 + 16)
    struct.pack_into("<IIIIII", noptrs, 0, 0, 0, 1, 0, 0, count)
    noptrs[24 : 24 + len(ops_buf)] = ops_buf
    st = s.control_inline(h_sub, NV2080_CTRL_CMD_GPU_EXEC_REG_OPS_NOPTRS, noptrs)
    if st != 0:
        raise RuntimeError(f"EXEC_REG_OPS failed with RM status 0x{st:08x}")
    out = []
    for idx in range(count):
        base = 24 + idx * 32
        out.append((noptrs[base + 2], struct.unpack_from("<I", noptrs, base + 20)[0]))
    return out


def read_reg32(s: RmSession, h_sub: int, offset: int) -> tuple[int, int]:
    return exec_reg_ops(s, h_sub, [(NV2080_CTRL_GPU_REG_OP_READ_32, offset, 0, 0)])[0]


def rmw_reg32(
    s: RmSession,
    h_sub: int,
    offset: int,
    clear_mask: int,
    set_bits: int,
    label: str,
    logger: TeeLogger,
) -> tuple[int, int, int]:
    assert_safe_write_target(offset)
    st_pre, pre = read_reg32(s, h_sub, offset)
    if st_pre != 0:
        logger.log(f"  [RMW] {label} (0x{offset:06X}): PRE read failed regStatus=0x{st_pre:02X}")
        return st_pre, pre, pre
    expected = (pre & (~clear_mask & 0xFFFFFFFF)) | (set_bits & 0xFFFFFFFF)
    res_w = exec_reg_ops(
        s,
        h_sub,
        [(NV2080_CTRL_GPU_REG_OP_WRITE_32, offset, set_bits & 0xFFFFFFFF, clear_mask & 0xFFFFFFFF)],
    )[0]
    st_post, post = read_reg32(s, h_sub, offset)
    verdict = "LATCHED" if (st_post == 0 and post == expected) else "BLOCKED/PARTIAL"
    logger.log(
        f"  [RMW] {label:<26} (0x{offset:06X}): PRE=0x{pre:08X} -> WANT=0x{expected:08X} "
        f"-> POST=0x{post:08X} (wr_st=0x{res_w[0]:02X}, {verdict})"
    )
    return res_w[0], pre, post


def query_bus_info(s: RmSession, h_sub: int) -> dict:
    bus_v2 = bytearray(4 + 0x34 * 8)
    struct.pack_into("<IIIIIII", bus_v2, 0, 3, 0x03, 0, 0x07, 0, 0x2D, 0)
    st = s.control(h_sub, NV2080_CTRL_CMD_BUS_GET_INFO_V2, bus_v2)
    if st != 0:
        return {"ok": False, "status": st}
    caps = struct.unpack_from("<I", bus_v2, 8)[0]
    sta = struct.unpack_from("<I", bus_v2, 16)[0]
    gen = struct.unpack_from("<I", bus_v2, 24)[0]
    return {
        "ok": True,
        "caps_raw": caps,
        "sta_raw": sta,
        "gen_raw": gen,
        "max_speed": caps & 0xF,
        "max_width": (caps >> 4) & 0x3F,
        "cur_speed": (sta >> 16) & 0xF,
        "cur_width": (sta >> 20) & 0x3F,
        "cap_gen": ((gen >> 12) & 0xF) + 1,
        "cur_gen": ((gen >> 16) & 0xF) + 1,
        "gpu_gen": ((gen >> 20) & 0xF) + 1,
    }


def find_90hx_class_key() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, DISPLAY_CLASS_GUID_KEY, 0, winreg.KEY_READ) as root:
            idx = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break
                if not sub.isdigit():
                    continue
                sub_path = f"{DISPLAY_CLASS_GUID_KEY}\\{sub}"
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub_path, 0, winreg.KEY_READ) as sk:
                        mid, _ = winreg.QueryValueEx(sk, "MatchingDeviceId")
                        if "ven_10de&dev_220d" in str(mid).lower():
                            return sub_path
                except OSError:
                    continue
    except OSError:
        return None
    return None


def inspect_or_set_registry(mode: str, logger: TeeLogger) -> None:
    sub_path = find_90hx_class_key()
    if not sub_path:
        logger.log("Registry: CMP 90HX Display Class key (VEN_10DE&DEV_220D) not found.")
        return

    if mode == "enable":
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, sub_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
        ) as sk:
            winreg.SetValueEx(sk, RM_PCIE_LINK_SPEED_NAME, 0, winreg.REG_DWORD, RM_PCIE_LINK_SPEED_GEN3)
            val, _ = winreg.QueryValueEx(sk, RM_PCIE_LINK_SPEED_NAME)
            logger.log(
                f"Registry: Set HKLM\\{sub_path}\\{RM_PCIE_LINK_SPEED_NAME} = 0x{val:X} "
                "(takes full effect on next driver reload / reboot)."
            )
    elif mode == "disable":
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, sub_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
        ) as sk:
            try:
                winreg.DeleteValue(sk, RM_PCIE_LINK_SPEED_NAME)
                logger.log(f"Registry: Removed HKLM\\{sub_path}\\{RM_PCIE_LINK_SPEED_NAME}.")
            except FileNotFoundError:
                logger.log(f"Registry: {RM_PCIE_LINK_SPEED_NAME} was already absent on HKLM\\{sub_path}.")

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub_path, 0, winreg.KEY_READ) as sk:
        try:
            rm_spd, _ = winreg.QueryValueEx(sk, RM_PCIE_LINK_SPEED_NAME)
            rm_spd_str = f"0x{rm_spd:X}"
        except OSError:
            rm_spd_str = "<not set>"
        try:
            desc, _ = winreg.QueryValueEx(sk, "DriverDesc")
        except OSError:
            desc = "<unknown>"
        logger.log(f"Registry: HKLM\\{sub_path} | DriverDesc='{desc}' | {RM_PCIE_LINK_SPEED_NAME}={rm_spd_str}")


def dump_status(s: RmSession, h_sub: int, logger: TeeLogger) -> dict[int, int]:
    bi = query_bus_info(s, h_sub)
    if bi.get("ok"):
        logger.log(
            f"RM BusInfoV2 : Max=Gen{bi['max_speed']} x{bi['max_width']} (0x{bi['caps_raw']:08X}) | "
            f"Cur=Gen{bi['cur_speed']} x{bi['cur_width']} (0x{bi['sta_raw']:08X}) | "
            f"GenInfo=0x{bi['gen_raw']:08X} (cap=Gen{bi['cap_gen']} cur=Gen{bi['cur_gen']} gpu=Gen{bi['gpu_gen']})"
        )
    else:
        logger.log(f"RM BusInfoV2 : query failed (status=0x{bi.get('status', 0):08X})")

    bar_info = bytearray(8 + 8 * 24)
    if s.control(h_sub, NV2080_CTRL_CMD_BUS_GET_PCI_BAR_INFO, bar_info) == 0:
        b_cnt = struct.unpack_from("<I", bar_info, 0)[0]
        bar_names = ("BAR0 (MMIO)", "BAR1 (VRAM)", "BAR3 (INST)")
        for b_idx in range(min(b_cnt, 3)):
            _, sz_mb, sz_bytes, phys_addr = struct.unpack_from("<IIQQ", bar_info, 8 + b_idx * 24)
            bar_mib = (sz_bytes >> 20) if sz_bytes else sz_mb
            extra = ""
            if b_idx == 1:
                extra = f" [{bar_mib / 1024:.1f} GiB FULL ReBAR ON!]" if bar_mib >= 8192 else " [256 MiB stock]"
            logger.log(f"{bar_names[b_idx]:<13}: {bar_mib:>5} MiB @ 0x{phys_addr:012X}{extra}")

    ops = [(NV2080_CTRL_GPU_REG_OP_READ_32, off, 0, 0) for _, off in PROBE_REGISTERS]
    res = exec_reg_ops(s, h_sub, ops)
    by_off: dict[int, int] = {}
    logger.log("\n--- Key PCIe Gen3 / PLM / Quadro Registers ---")
    for (name, off), (rst, val) in zip(PROBE_REGISTERS, res):
        if rst == 0:
            by_off[off] = val
            tag = ""
            if "PLM" in name:
                tag = " [OPEN]" if (val & 0x10) else " [CLOSED to L0]"
            elif off == 0x08860C:
                tag = f" [consumer={val & 1}, GEN2={(val >> 11) & 1}, GEN3_BIT12={(val >> 12) & 1}]"
            elif off == 0x088084:
                tag = f" [MaxSpeed=Gen{val & 0xF}, MaxWidth=x{(val >> 4) & 0x3F}]"
            elif off == 0x088088:
                tag = f" [CurSpeed=Gen{(val >> 16) & 0xF}, CurWidth=x{(val >> 20) & 0x3F}]"
            elif off == 0x088724:
                tag = " [ReBAR CYA OPEN (0x30)]" if (val & 0x30) == 0x30 else " [ReBAR CYA LOCKED]"
            elif off == 0x088BC0:
                sidx = (val >> 8) & 0x1F
                tag = f" [BAR{val & 0x7}, size_idx={sidx} -> {1 << sidx} MiB]"
            elif off == 0x088DCC:
                sel = val & 0xF
                tag = f" [EN={(val >> 31) & 1}, sel={sel} -> {64 << sel} MiB]"
            elif off == 0x823808:
                tag = f" [SM_TTU={(val >> 24) & 1}, TTU_OVR={(val >> 25) & 1}]"
            logger.log(f"  0x{off:06X}  {name:<30} = 0x{val:08X}{tag}")
        else:
            logger.log(f"  0x{off:06X}  {name:<30} = ERR(0x{rst:02X}) [Run as Administrator]")
    return by_off


def run_rm_set_gen3(s: RmSession, h_sub: int, logger: TeeLogger, force: bool) -> None:
    logger.log("\n=== Running NV2080_CTRL_CMD_BUS_SET_PCIE_SPEED (2 -> 3) ===")
    bi = query_bus_info(s, h_sub)
    if bi.get("ok") and bi["max_speed"] < 3 and bi["cap_gen"] < 3 and not force:
        logger.log(
            f"  Note: RM currently reports MaxSpeed=Gen{bi['max_speed']}, CapGen=Gen{bi['cap_gen']}. "
            "Proceeding with diagnostic SET_PCIE_SPEED(2 -> 3) call to record RM status code..."
        )
    for step_idx, target_speed in enumerate((2, 3)):
        sp = bytearray(4)
        struct.pack_into("<I", sp, 0, target_speed)
        st = s.control(h_sub, NV2080_CTRL_CMD_BUS_SET_PCIE_SPEED, sp)
        logger.log(f"  SET_PCIE_SPEED({target_speed}) -> RM status = 0x{st:08X}")
        if step_idx == 0:
            time.sleep(0.20)
    time.sleep(0.15)
    after = query_bus_info(s, h_sub)
    if after.get("ok"):
        logger.log(
            f"  Post-call BusInfoV2: Cur=Gen{after['cur_speed']} x{after['cur_width']} | "
            f"Max=Gen{after['max_speed']} x{after['max_width']} | "
            f"GenInfo(cap=Gen{after['cap_gen']} cur=Gen{after['cur_gen']} gpu=Gen{after['gpu_gen']})"
        )


def run_probe_xve_xp(s: RmSession, h_sub: int, by_off: dict[int, int], logger: TeeLogger) -> None:
    logger.log("\n=== Running Live XVE / XP_PL / XP3G Gen3 Register Latch Probe ===")
    xve_b_plm = by_off.get(0x088AB4, 0)
    pex_pad_plm = by_off.get(0x08E1B0, 0)
    logger.log(f"  Gate check: XVE_B_PLM(0x088AB4)=0x{xve_b_plm:08X}, PEX_PAD_PLM(0x08E1B0)=0x{pex_pad_plm:08X}")
    if not (xve_b_plm & 0x10):
        logger.log("  WARNING: 0x088AB4 (XVE_B_PLM) is NOT open yet! Boot USB NVPermOpenPLM.efi / NVPermGen3A.efi first.")

    # 1. XP3G fuse override group (from tu10x Gen3 check: OVR0=1, OVR3=4, VAL3=0x200000)
    rmw_reg32(s, h_sub, 0x08E12C, 0xFFFFFFFF, 0x00200000, "XP3G_VAL3", logger)
    rmw_reg32(s, h_sub, 0x08E11C, 0xFFFFFFFF, 0x00000004, "XP3G_OVR3", logger)
    rmw_reg32(s, h_sub, 0x08E110, 0xFFFFFFFF, 0x00000001, "XP3G_OVR0", logger)

    # 2. GA102 core f187900 gen=3 pre-reset register group
    rmw_reg32(s, h_sub, 0x088610, 0x00000000, 0x00001001, "NV_XVE_VSEC_HIERARCHY", logger)
    rmw_reg32(s, h_sub, 0x08872C, 0x00000005, 0x0000000A, "NV_XVE_FUSE_OVR (0xA)", logger)
    _, vsec_a = read_reg32(s, h_sub, 0x08860C)
    _, lcap_a = read_reg32(s, h_sub, 0x088084)
    logger.log(f"    -> Readback after 0x8872C=0xA: VSEC_DEVICE=0x{vsec_a:08X} (bit12={(vsec_a>>12)&1}), LINK_CAP=0x{lcap_a:08X}")

    rmw_reg32(s, h_sub, 0x08872C, 0x00000001, 0x0000000E, "NV_XVE_FUSE_OVR (0xE)", logger)
    rmw_reg32(s, h_sub, 0x08841C, 0x80015000, 0x4000A800, "NV_XVE_PRIV_MISC_1 (Gen3)", logger)
    rmw_reg32(s, h_sub, 0x08C2C0, 0x00800005, 0x00000000, "NV_XP_PL_CYA_0 (Gen3)", logger)
    rmw_reg32(s, h_sub, 0x08C040, 0x000C0000, 0x00040000, "NV_XP_PL_LINK_CONFIG_0", logger)
    rmw_reg32(s, h_sub, 0x08C1C0, 0x000F0000, 0x00030000, "NV_XP_PL_LCTRL_2 (Gen3)", logger)

    # 3. Test direct XVE_LINK_CAP (0x088084) & XVE_LINK_CTRL2 (0x0880A8) write-latch (cmpunlocker-3.1.0 method)
    rmw_reg32(s, h_sub, 0x088084, 0x0000000F, 0x00000003, "XVE_LINK_CAP (MLS=3)", logger)
    rmw_reg32(s, h_sub, 0x0880A8, 0x0000000F, 0x00000003, "XVE_LINK_CTRL2 (TLS=3)", logger)

    _, vsec_post = read_reg32(s, h_sub, 0x08860C)
    _, lcap_post = read_reg32(s, h_sub, 0x088084)
    _, lcap2_post = read_reg32(s, h_sub, 0x0880A4)
    logger.log(
        f"  [Post-Probe Summary] LINK_CAP=0x{lcap_post:08X} (Max=Gen{lcap_post & 0xF}), "
        f"LINK_CAP2=0x{lcap2_post:08X}, VSEC_DEVICE=0x{vsec_post:08X} (gen3_bit12={(vsec_post >> 12) & 1})"
    )


def run_probe_debugctrl(s: RmSession, h_sub: int, by_off: dict[int, int], logger: TeeLogger) -> None:
    logger.log("\n=== Running Safe Non-OTP NV_FUSE_DEBUGCTRL (0x820060) Probe ===")
    plm = by_off.get(0x8200E0, 0)
    if not (plm & 0x10):
        logger.log(
            f"  ABORT: PLM_DEBUGCTRL (0x8200E0) = 0x{plm:08X} is CLOSED to L0. "
            "Boot USB NVPermOpenPLM.efi first so Booter Reload opens 0x8200E0."
        )
        return
    _, orig_dbg = read_reg32(s, h_sub, 0x820060)
    _, orig_dsov = read_reg32(s, h_sub, 0x820084)
    logger.log(f"  Initial DEBUGCTRL(0x820060)=0x{orig_dbg:08X}, DSOV(0x820084)=0x{orig_dsov:08X}")
    for bit in (0, 1, 2, 3, 4):
        mask = 1 << bit
        rmw_reg32(s, h_sub, 0x820060, mask, (~orig_dbg) & mask, f"DEBUGCTRL toggle bit {bit}", logger)
        _, dsov_now = read_reg32(s, h_sub, 0x820084)
        _, swovr_now = read_reg32(s, h_sub, 0x820040)
        logger.log(f"    -> DSOV(0x820084)=0x{dsov_now:08X}, EN_SW_OVERRIDE(0x820040)=0x{swovr_now:08X}")
        rmw_reg32(s, h_sub, 0x820060, 0xFFFFFFFF, orig_dbg, "DEBUGCTRL restore", logger)


def run_probe_quadro_ttu(s: RmSession, h_sub: int, by_off: dict[int, int], logger: TeeLogger) -> None:
    logger.log("\n=== Running NV_FUSE_FEATURE_OVERRIDE_QUADRO (0x823808 / SM_TTU RT Cores) Probe ===")
    plm = by_off.get(0x823804, 0)
    if not (plm & 0x10):
        logger.log(f"  ABORT: FEAT_OVR_PLM (0x823804) = 0x{plm:08X} is CLOSED to L0.")
        return
    rmw_reg32(s, h_sub, 0x823808, 0x03900BBB, 0x03900888, "FEAT_OVR_QUADRO (SM_TTU)", logger)
    _, readout = read_reg32(s, h_sub, 0x823814)
    logger.log(
        f"  Effective FEAT_READOUT (0x823814) = 0x{readout:08X} "
        f"(SM_TTU bit24={(readout >> 24) & 1})"
    )


def run_on_90hx(args, logger: TeeLogger) -> int:
    is_admin = bool(shell32.IsUserAnAdmin())
    logger.log(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] CMP 90HX Gen3 Windows Probe | Admin={is_admin}")

    reg_mode = "enable" if args.enable_reg_gen3 else ("disable" if args.disable_reg_gen3 else "inspect")
    if reg_mode != "inspect" and not is_admin:
        logger.log("ERROR: Modifying RMPcieLinkSpeed requires Administrator privileges.")
        return 1
    inspect_or_set_registry(reg_mode, logger)

    def handle_session(s: RmSession) -> bool:
        try:
            attached = bytearray(128)
            st = s.control(s.h_client, NV0000_CTRL_CMD_GPU_GET_ATTACHED_IDS, attached)
            ids = [struct.unpack_from("<I", attached, i * 4)[0] for i in range(32)]
            ids = [x for x in ids if x not in (0, 0xFFFFFFFF)]
            if st != 0 or not ids:
                att = bytearray(132)
                struct.pack_into("<II", att, 0, 0xFFFF, 0xFFFFFFFF)
                s.control(s.h_client, NV0000_CTRL_CMD_GPU_ATTACH_IDS, att)
                attached = bytearray(128)
                if s.control(s.h_client, NV0000_CTRL_CMD_GPU_GET_ATTACHED_IDS, attached) != 0:
                    return False
                ids = [struct.unpack_from("<I", attached, i * 4)[0] for i in range(32)]
                ids = [x for x in ids if x not in (0, 0xFFFFFFFF)]

            for idx, gid in enumerate(ids):
                pci_buf = bytearray(12)
                struct.pack_into("<I", pci_buf, 0, gid)
                domain, bus, slot = 0, 0, 0
                if s.control(s.h_client, NV0000_CTRL_CMD_GPU_GET_PCI_INFO, pci_buf) == 0:
                    domain, bus, slot = struct.unpack_from("<IHH", pci_buf, 4)

                id_buf = bytearray(40)
                struct.pack_into("<I", id_buf, 0, gid)
                if s.control(s.h_client, NV0000_CTRL_CMD_GPU_GET_ID_INFO, id_buf) != 0:
                    continue
                dev_inst, sub_inst = struct.unpack_from("<II", id_buf, 8)
                h_dev = 0x10000001 + idx
                h_sub = 0x20000001 + idx
                dev_p = bytearray(56)
                struct.pack_into("<II", dev_p, 0, dev_inst, s.h_client)
                if s.alloc(s.h_client, s.h_client, h_dev, NV01_DEVICE_0, dev_p)[1] != 0:
                    continue
                sub_p = bytearray(4)
                struct.pack_into("<I", sub_p, 0, sub_inst)
                if s.alloc(s.h_client, h_dev, h_sub, NV20_SUBDEVICE_0, sub_p)[1] != 0:
                    s.free(s.h_client, h_dev)
                    continue
                try:
                    dev_pci = bytearray(16)
                    if s.control(h_sub, NV2080_CTRL_CMD_BUS_GET_PCI_INFO, dev_pci) != 0:
                        continue
                    dev_id, subsys_id, _, _ = struct.unpack_from("<IIII", dev_pci, 0)
                    if dev_id != CMP90_PCI_DEVID:
                        continue

                    logger.log(
                        f"GPU Target   : CMP 90HX @ {domain:04x}:{bus:02x}:{slot:02x}.0 "
                        f"(gpu_id=0x{gid:x}, subsys=0x{subsys_id:08X}) via {s.tr.name()}"
                    )
                    by_off = dump_status(s, h_sub, logger)

                    if any((args.probe_xve_xp, args.probe_debugctrl, args.probe_quadro_ttu, args.rm_set_gen3)):
                        if not is_admin:
                            logger.log("\nERROR: Experimental write/speed probes require Administrator elevation.")
                            return True
                        if args.probe_quadro_ttu:
                            run_probe_quadro_ttu(s, h_sub, by_off, logger)
                        if args.probe_xve_xp:
                            run_probe_xve_xp(s, h_sub, by_off, logger)
                        if args.probe_debugctrl:
                            run_probe_debugctrl(s, h_sub, by_off, logger)
                        if args.rm_set_gen3:
                            run_rm_set_gen3(s, h_sub, logger, args.force_rm_speed)
                    return True
                finally:
                    s.free(h_dev, h_sub)
                    s.free(s.h_client, h_dev)
            return False
        finally:
            s.free(s.h_client, s.h_client)

    h_admin, admin_ids = try_open_nvadmin()
    if h_admin:
        try:
            for aid in admin_ids:
                try:
                    s = open_session(NvAdminTransport(h_admin, aid), allow_ptr_fallback=True)
                    if handle_session(s):
                        return 0
                except Exception:
                    pass
        finally:
            kernel32.CloseHandle(h_admin)

    d3d_handles = enum_d3dkmt()
    try:
        for h_ad in d3d_handles:
            try:
                s = open_session(D3DKMTTransport(h_ad), allow_ptr_fallback=True)
                if handle_session(s):
                    return 0
            except Exception:
                pass
    finally:
        close_d3dkmt(d3d_handles)

    logger.log("ERROR: CMP 90HX adapter not found via NvAdminDevice or D3DKMTEscape.")
    return 1


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="CMP 90HX Windows PCIe Gen3 & PLM Diagnostic / Staged Probe")
    p.add_argument("--status", action="store_true", help="Read-only status check (default)")
    p.add_argument("--enable-reg-gen3", action="store_true", help="Set RMPcieLinkSpeed=0x5 on 90HX Display Class key")
    p.add_argument("--disable-reg-gen3", action="store_true", help="Remove RMPcieLinkSpeed from 90HX Display Class key")
    p.add_argument("--rm-set-gen3", action="store_true", help="Request PCIe Gen3 (2 -> 3) via RM BUS_SET_PCIE_SPEED")
    p.add_argument("--force-rm-speed", action="store_true", help="Call BUS_SET_PCIE_SPEED(3) even if MaxSpeed < 3")
    p.add_argument("--probe-xve-xp", action="store_true", help="Test XVE/XP_PL/XP3G/LINK_CAP Gen3 writes (requires open PLMs)")
    p.add_argument("--probe-debugctrl", action="store_true", help="Test non-OTP DEBUGCTRL (0x820060) toggle (requires 0x8200E0 open)")
    p.add_argument("--probe-quadro-ttu", action="store_true", help="Enable/verify 0x823808 Quadro / SM_TTU (RT Cores) override")
    p.add_argument("--pause", action="store_true", help="Wait for Enter before exiting")
    return p


class AppendTeeLogger(TeeLogger):
    def flush_to_disk(self) -> None:
        sep = "=" * 76
        chunk = f"\n{sep}\n" + "\n".join(self.lines) + "\n"
        with self.path.open("a", encoding="utf-8") as f:
            f.write(chunk)


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()
    logger = AppendTeeLogger(LOG_PATH)
    rc = run_on_90hx(args, logger)
    logger.log(f"\nLog written to: {LOG_PATH}")
    logger.flush_to_disk()
    if args.pause:
        input("\nPress Enter to close...")
    return rc


if __name__ == "__main__":
    sys.exit(main())
