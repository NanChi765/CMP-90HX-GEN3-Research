#!/usr/bin/env python3
"""Read-only BAR0 PLM and fuse-shadow diagnostic for NVIDIA CMP 90HX (10de:220d) on Windows.

Uses official nvlddmkm RM escape transports (NvAdminDevice / D3DKMTEscape) without loading
any third-party kernel driver. Performs strictly read-only queries (regOp = READ_32 = 0).
Note: gpuValidateRegOffset_IMPL in nvlddmkm requires Administrator privileges (osIsAdministrator)
to read non-profiler BAR0 offsets; non-elevated calls return regStatus = 0x04 (INVALID_OFFSET).
"""

import ctypes
from ctypes import wintypes
from pathlib import Path
import struct
import sys

NVL_ESC_SIGNATURE = 0x4E564441       # "NVDA"
NVL_ESC_VERSION_12 = 0x00010002      # v1.2
NVL_ESC_CLIENT_SIG = 0x4E562A2A      # "NV**"
NVL_ESC_HEADER_BYTES = 0x30
NV_ADMIN_HEADER_BYTES = 0x0C

IOCTL_NV_ADMIN_ENUM_ADAPTERS = 0x08DE0004
IOCTL_NV_ADMIN_ESCAPE = 0x08DE0008

ESC_RM_ALLOC_NVOS21 = 0x05000003
ESC_RM_FREE = 0x0500000C
ESC_RM_CONTROL_NVOS54 = 0x05000024
ESC_RM_ALLOC_INLINE = 0x0500002A
ESC_RM_CONTROL_INLINE = 0x0500002B

NV01_ROOT_CLIENT = 0x00000041
NV01_DEVICE_0 = 0x00000080
NV20_SUBDEVICE_0 = 0x00002080

CMP90_PCI_DEVID = 0x220D10DE

NV0000_CTRL_CMD_GPU_GET_ATTACHED_IDS = 0x00000201
NV0000_CTRL_CMD_GPU_GET_ID_INFO = 0x00000202
NV0000_CTRL_CMD_GPU_ATTACH_IDS = 0x00000215
NV0000_CTRL_CMD_GPU_GET_PCI_INFO = 0x0000021B

NV2080_CTRL_CMD_BUS_GET_PCI_INFO = 0x20801801
NV2080_CTRL_CMD_BUS_GET_PCI_BAR_INFO = 0x20801803
NV2080_CTRL_CMD_BUS_GET_INFO_V2 = 0x20801823
NV2080_CTRL_CMD_GPU_EXEC_REG_OPS = 0x20800122
NV2080_CTRL_CMD_GPU_EXEC_REG_OPS_NOPTRS = 0x2080019D

NV2080_CTRL_GPU_REG_OP_READ_32 = 0x00
NV2080_CTRL_GPU_REG_OP_TYPE_GLOBAL = 0x00

LOG_PATH = Path(__file__).resolve().parent / "bar0_snapshot.txt"

REGISTERS = [
    ("PMC_BOOT_0", 0x00000000),
    ("SEC2_SCP_CTL_STAT", 0x00840408),
    ("GSP_SCP_CTL_STAT", 0x00110408),

    # Compute / Render / Quadro (RT Cores) Feature Overrides & PLMs
    ("FEAT_OVR_ECC_PLM", 0x00823800),
    ("FEAT_OVR_PLM (Compute/Quadro gate)", 0x00823804),
    ("FEAT_OVR_REMAPPER_PLM", 0x00823B00),
    ("GFX_SPEED_SELECT_PLM (Render gate)", 0x00823B04),
    ("FEAT_OVR_QUADRO (SM_TTU / RT Cores)", 0x00823808),
    ("FEAT_OVR_ECC", 0x0082380C),
    ("FEAT_OVR_ECC_1", 0x00823810),
    ("FEAT_READOUT (effective Quadro/TTU)", 0x00823814),
    ("FEAT_READOUT_1", 0x00823818),
    ("FEAT_OVR_SM_SPEED_SELECT (SS0)", 0x0082381C),
    ("FEAT_OVR_SM_SPEED_SELECT_1 (SS1)", 0x00823820),
    ("FEAT_READOUT_2", 0x00823828),
    ("FEAT_OVR_ECC_2", 0x0082382C),
    ("FEAT_OVR_GFX_SPEED_SELECT", 0x00823830),
    ("FEAT_READOUT_3", 0x00823834),

    # Fuse Controller & OPTB PLMs
    ("NV_FUSE_FUSECTRL", 0x00820000),
    ("NV_FUSE_FUSEWDATA", 0x0082000C),
    ("NV_FUSE_FUSETIME_RD1", 0x00820010),
    ("NV_FUSE_FUSETIME_RD2", 0x00820014),
    ("NV_FUSE_EN_SW_OVERRIDE", 0x00820040),
    ("NV_FUSE_DEBUGCTRL", 0x00820060),
    ("NV_FUSE_CRC_STATUS", 0x00820070),
    ("NV_FUSE_ENABLE_FUSE_PROGRAM_STATUS", 0x00820078),
    ("NV_FUSE_DISABLE_SW_OVERRIDE_STATUS (DSOV)", 0x00820084),
    ("PLM_CLAMP_EN_RESET (OPTB+0x00)", 0x008200D0),
    ("PLM_RECONFIG (OPTB+0x08)", 0x008200D8),
    ("PLM_PCIE_LANE (OPTB+0x0C)", 0x008200DC),
    ("PLM_DEBUGCTRL (OPTB+0x10) [KEY]", 0x008200E0),
    ("PLM_FUSETIME (OPTB+0x14) [KEY]", 0x008200E4),
    ("PLM_FUSEWDATA (OPTB+0x24)", 0x008200F4),
    ("PLM_FUSECTRL", 0x008200F8),
    ("PLM_OPT", 0x008200FC),

    # Fuse Shadows
    ("OPT_SM_TTU_EN (RT Cores)", 0x00820168),
    ("OPT_DISABLE_GEN3_SPEED", 0x00820250),
    ("OPT_SECURED_BURN_FEATURE_ENABLE (SBFE)", 0x00820314),
    ("OPT_PRIV_SEC_EN", 0x00820434),
    ("OPT_SECURE_FUSE_WDATA_WR_SECURE", 0x0082048C),
    ("OPT_PCIE_MAGIC_BITS_D", 0x00820520),
    ("OPT_PCIE_BOOT_GEN23_DISABLE", 0x0082057C),
    ("OPT_PCIE_BOOT_GEN3_DISABLE", 0x00820580),
    ("OPT_SECURE_GSP_DEBUG_DIS", 0x0082074C),
    ("OPT_SECURE_FUSE_DEBUGCTRL_WR_SECURE", 0x00820B7C),
    ("OPT_SECURE_FUSE_RESENSE_DISABLE", 0x00821058),
    ("OPT_XVE_10B_TAG_REQUESTER_DISABLE", 0x00821068),

    # PCIe XVE / XP_PL / XP3G / ReBAR / All 9 NVPermissive PCIe PLMs
    ("NV_PTOP_FS4", 0x0002241C),
    ("XVE_LINK_CAP", 0x00088084),
    ("XVE_LINK_CTRL_STATUS", 0x00088088),
    ("XVE_LINK_CAP2", 0x000880A4),
    ("XVE_LINK_CTRL2", 0x000880A8),
    ("XVE_WIDTH_CTRL_88150", 0x00088150),
    ("NV_XVE_PRIV_MISC_1", 0x0008841C),
    ("NV_XVE_VSEC_DEVICE", 0x0008860C),
    ("NV_XVE_VSEC_HIERARCHY", 0x00088610),
    ("XVE_CYA_2 (ReBAR CYA)", 0x00088724),
    ("NV_XVE_FUSE_OVERRIDE", 0x0008872C),
    ("XVE_B_PLM (missing from NVPerm table!)", 0x00088AB4),
    ("XVE_REBAR_CTRL_88BBC", 0x00088BBC),
    ("XVE_REBAR_CAP_88DCC", 0x00088DCC),
    ("NV_XVE_PROTECT_OTHER_PLM", 0x00088FE8),
    ("NV_XVE_PROTECT_CYA_PLM", 0x00088FEC),
    ("NV_XVE_PROTECT_NON_CYA_PLM", 0x00088FF0),
    ("XP_WIDTH_CTRL_8B980", 0x0008B980),
    ("NV_XP_PL_LINK_CONFIG_0", 0x0008C040),
    ("NV_XP_PL_LCTRL_2", 0x0008C1C0),
    ("NV_XP_PL_CYA_0", 0x0008C2C0),
    ("NV_XP_PL_CYA_1", 0x0008C300),
    ("XP3G_STATUS0", 0x0008E100),
    ("XP3G_OVR0", 0x0008E110),
    ("XP3G_OVR1", 0x0008E114),
    ("XP3G_OVR2", 0x0008E118),
    ("XP3G_OVR3", 0x0008E11C),
    ("XP3G_VAL0", 0x0008E120),
    ("XP3G_VAL1", 0x0008E124),
    ("XP3G_VAL2", 0x0008E128),
    ("XP3G_VAL3", 0x0008E12C),
    ("NV_XP_PEX_PAD_PLM (XP3G_PLM0)", 0x0008E1B0),
    ("NV_XP_PROTECT_OTHER_PLM", 0x0008E1B4),
    ("NV_XP_PROTECT_CYA_PLM", 0x0008E1B8),
    ("NV_XP_PROTECT_NON_CYA_PLM", 0x0008E1BC),
    ("NV_XP_PROTECT_PL_LINK_CFG_PLM", 0x0008E1F0),
]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
    wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE
]
kernel32.CreateFileW.restype = wintypes.HANDLE

kernel32.DeviceIoControl.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
    wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID
]
kernel32.DeviceIoControl.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


class TeeLogger:
    def __init__(self, path: Path):
        self.path = path
        self.lines = []

    def log(self, msg: str = "") -> None:
        print(msg)
        self.lines.append(msg)

    def flush_to_disk(self) -> None:
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


class D3DKMT_ADAPTERINFO(ctypes.Structure):
    _fields_ = [
        ("hAdapter", wintypes.UINT),
        ("AdapterLuidLow", wintypes.DWORD),
        ("AdapterLuidHigh", wintypes.LONG),
        ("NumOfSources", wintypes.UINT),
        ("bPresentMoveRegionsPreferred", wintypes.INT),
    ]


class D3DKMT_ENUMADAPTERS2(ctypes.Structure):
    _fields_ = [
        ("NumAdapters", wintypes.UINT),
        ("_pad", wintypes.UINT),
        ("pAdapters", ctypes.c_void_p),
    ]


class D3DKMT_ESCAPE(ctypes.Structure):
    _fields_ = [
        ("hAdapter", wintypes.UINT),
        ("hDevice", wintypes.UINT),
        ("Type", wintypes.UINT),
        ("Flags", wintypes.UINT),
        ("pPrivateDriverData", ctypes.c_void_p),
        ("PrivateDriverDataSize", wintypes.UINT),
        ("hContext", wintypes.UINT),
    ]


class D3DKMT_CLOSEADAPTER(ctypes.Structure):
    _fields_ = [("hAdapter", wintypes.UINT)]


def write_nvl_header(buf: bytearray, escape_id: int) -> None:
    struct.pack_into(
        "<IIIII", buf, 0,
        NVL_ESC_SIGNATURE, NVL_ESC_VERSION_12, len(buf),
        NVL_ESC_CLIENT_SIG, escape_id
    )


def read_nvl_result(buf: bytearray) -> int:
    return struct.unpack_from("<i", buf, 0x2C)[0]


class NvAdminTransport:
    def __init__(self, handle: int, adapter_id: int):
        self.handle = handle
        self.adapter_id = adapter_id

    def name(self) -> str:
        return f"NvAdminDevice(adapter=0x{self.adapter_id:x})"

    def escape(self, buf: bytearray) -> None:
        wrapped = bytearray(NV_ADMIN_HEADER_BYTES + len(buf))
        struct.pack_into("<III", wrapped, 0, self.adapter_id, 0, len(buf))
        wrapped[NV_ADMIN_HEADER_BYTES:] = buf
        arr = (ctypes.c_ubyte * len(wrapped)).from_buffer(wrapped)
        returned = wintypes.DWORD(0)
        ok = kernel32.DeviceIoControl(
            self.handle, IOCTL_NV_ADMIN_ESCAPE,
            ctypes.addressof(arr), len(wrapped),
            ctypes.addressof(arr), len(wrapped),
            ctypes.byref(returned), None
        )
        if not ok:
            err = ctypes.get_last_error()
            raise OSError(f"DeviceIoControl(NvAdminEscape) failed: winerr={err}")
        buf[:] = wrapped[NV_ADMIN_HEADER_BYTES:]


class D3DKMTTransport:
    def __init__(self, h_adapter: int):
        self.h_adapter = h_adapter

    def name(self) -> str:
        return f"D3DKMTEscape(adapter=0x{self.h_adapter:x})"

    def escape(self, buf: bytearray) -> None:
        arr = (ctypes.c_ubyte * len(buf)).from_buffer(buf)
        req = D3DKMT_ESCAPE(
            hAdapter=self.h_adapter,
            hDevice=0,
            Type=0,
            Flags=0,
            pPrivateDriverData=ctypes.addressof(arr),
            PrivateDriverDataSize=len(buf),
            hContext=0,
        )
        st = gdi32.D3DKMTEscape(ctypes.byref(req))
        if st < 0 or (st & 0x80000000):
            raise OSError(f"D3DKMTEscape failed: NTSTATUS=0x{st & 0xFFFFFFFF:08x}")


class RmSession:
    def __init__(self, tr, use_ptr: bool = False):
        self.tr = tr
        self.use_ptr = use_ptr
        self.h_client = 0

    def alloc(self, h_root: int, h_parent: int, h_new: int, cls: int, params: bytearray):
        if not self.use_ptr:
            pkt = bytearray(NVL_ESC_HEADER_BYTES + 24 + len(params))
            write_nvl_header(pkt, ESC_RM_ALLOC_INLINE)
            struct.pack_into("<IIIIII", pkt, NVL_ESC_HEADER_BYTES,
                             h_root, h_parent, h_new, cls, len(params), 0)
            pkt[NVL_ESC_HEADER_BYTES + 24:] = params
            self.tr.escape(pkt)
            esc_res = read_nvl_result(pkt)
            if esc_res < 1:
                raise RuntimeError(f"RM_ALLOC_INLINE rejected (escResult={esc_res})")
            out_h = struct.unpack_from("<I", pkt, NVL_ESC_HEADER_BYTES + 8)[0]
            st = struct.unpack_from("<I", pkt, NVL_ESC_HEADER_BYTES + 20)[0]
            params[:] = pkt[NVL_ESC_HEADER_BYTES + 24:]
            if out_h == 0 and cls == NV01_ROOT_CLIENT and len(params) >= 4:
                out_h = struct.unpack_from("<I", params, 0)[0]
            return out_h, st

        arr = (ctypes.c_ubyte * max(1, len(params))).from_buffer(params) if len(params) > 0 else None
        ptr = ctypes.addressof(arr) if arr is not None else 0
        pkt = bytearray(NVL_ESC_HEADER_BYTES + 32)
        write_nvl_header(pkt, ESC_RM_ALLOC_NVOS21)
        struct.pack_into("<IIIIQII", pkt, NVL_ESC_HEADER_BYTES,
                         h_root, h_parent, h_new, cls, ptr, 0, 0)
        self.tr.escape(pkt)
        esc_res = read_nvl_result(pkt)
        if esc_res < 1:
            raise RuntimeError(f"RM_ALLOC_NVOS21 rejected (escResult={esc_res})")
        out_h = struct.unpack_from("<I", pkt, NVL_ESC_HEADER_BYTES + 8)[0]
        st = struct.unpack_from("<I", pkt, NVL_ESC_HEADER_BYTES + 24)[0]
        if out_h == 0 and cls == NV01_ROOT_CLIENT and len(params) >= 4:
            out_h = struct.unpack_from("<I", params, 0)[0]
        return out_h, st

    def control_inline(self, h_obj: int, cmd: int, params: bytearray) -> int:
        pkt = bytearray(NVL_ESC_HEADER_BYTES + 20 + len(params))
        write_nvl_header(pkt, ESC_RM_CONTROL_INLINE)
        struct.pack_into("<IIIII", pkt, NVL_ESC_HEADER_BYTES,
                         self.h_client, h_obj, cmd, len(params), 0)
        pkt[NVL_ESC_HEADER_BYTES + 20:] = params
        self.tr.escape(pkt)
        esc_res = read_nvl_result(pkt)
        if esc_res < 1:
            raise RuntimeError(f"RM_CONTROL_INLINE(0x{cmd:x}) rejected (escResult={esc_res})")
        st = struct.unpack_from("<I", pkt, NVL_ESC_HEADER_BYTES + 16)[0]
        params[:] = pkt[NVL_ESC_HEADER_BYTES + 20:]
        return st

    def control_ptr(self, h_obj: int, cmd: int, params: bytearray) -> int:
        arr = (ctypes.c_ubyte * max(1, len(params))).from_buffer(params) if len(params) > 0 else None
        ptr = ctypes.addressof(arr) if arr is not None else 0
        pkt = bytearray(NVL_ESC_HEADER_BYTES + 32)
        write_nvl_header(pkt, ESC_RM_CONTROL_NVOS54)
        struct.pack_into("<IIIIQII", pkt, NVL_ESC_HEADER_BYTES,
                         self.h_client, h_obj, cmd, 0, ptr, len(params), 0)
        self.tr.escape(pkt)
        esc_res = read_nvl_result(pkt)
        if esc_res < 1:
            raise RuntimeError(f"RM_CONTROL_NVOS54(0x{cmd:x}) rejected (escResult={esc_res})")
        return struct.unpack_from("<I", pkt, NVL_ESC_HEADER_BYTES + 28)[0]

    def control(self, h_obj: int, cmd: int, params: bytearray) -> int:
        if not self.use_ptr:
            return self.control_inline(h_obj, cmd, params)
        return self.control_ptr(h_obj, cmd, params)

    def free(self, h_parent: int, h_obj: int) -> None:
        if self.h_client == 0 or h_obj == 0:
            return
        pkt = bytearray(NVL_ESC_HEADER_BYTES + 16)
        write_nvl_header(pkt, ESC_RM_FREE)
        struct.pack_into("<IIII", pkt, NVL_ESC_HEADER_BYTES, self.h_client, h_parent, h_obj, 0)
        try:
            self.tr.escape(pkt)
        except Exception:
            pass


def open_session(tr, allow_ptr_fallback: bool = True) -> RmSession:
    s = RmSession(tr, use_ptr=False)
    root_p = bytearray(4)
    try:
        h_client, st = s.alloc(0, 0, 0, NV01_ROOT_CLIENT, root_p)
    except Exception:
        if not allow_ptr_fallback:
            raise
        s = RmSession(tr, use_ptr=True)
        root_p = bytearray(4)
        h_client, st = s.alloc(0, 0, 0, NV01_ROOT_CLIENT, root_p)
    if st != 0 or h_client == 0:
        raise RuntimeError(f"NV01_ROOT_CLIENT failed: st=0x{st:x} h=0x{h_client:x}")
    s.h_client = h_client
    return s


def try_open_nvadmin():
    h = kernel32.CreateFileW(
        r"\\.\NvAdminDevice",
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None, OPEN_EXISTING, 0, None
    )
    if h == INVALID_HANDLE_VALUE or h == 0:
        return None, []
    ids = []
    seen = set()
    for mode in (1, 2):
        buf = bytearray(0x88)
        struct.pack_into("<I", buf, 0, mode)
        arr = (ctypes.c_ubyte * len(buf)).from_buffer(buf)
        ret = wintypes.DWORD(0)
        if kernel32.DeviceIoControl(
            h, IOCTL_NV_ADMIN_ENUM_ADAPTERS,
            ctypes.addressof(arr), len(buf),
            ctypes.addressof(arr), len(buf),
            ctypes.byref(ret), None
        ):
            cnt = min(32, struct.unpack_from("<I", buf, 4)[0])
            for i in range(cnt):
                aid = struct.unpack_from("<I", buf, 8 + i * 4)[0]
                if aid and aid not in seen:
                    seen.add(aid)
                    ids.append(aid)
    if not ids:
        kernel32.CloseHandle(h)
        return None, []
    return h, ids


def enum_d3dkmt():
    q = D3DKMT_ENUMADAPTERS2()
    st = gdi32.D3DKMTEnumAdapters2(ctypes.byref(q))
    if st < 0 or q.NumAdapters == 0:
        return []
    arr = (D3DKMT_ADAPTERINFO * q.NumAdapters)()
    q.pAdapters = ctypes.addressof(arr)
    st = gdi32.D3DKMTEnumAdapters2(ctypes.byref(q))
    if st < 0:
        return []
    return [arr[i].hAdapter for i in range(q.NumAdapters) if arr[i].hAdapter != 0]


def close_d3dkmt(handles):
    for h in handles:
        c = D3DKMT_CLOSEADAPTER(hAdapter=h)
        gdi32.D3DKMTCloseAdapter(ctypes.byref(c))


def decode_plm_note(name: str, val: int, rst: int) -> str:
    if rst != 0:
        return "BLOCKED_BY_RM_NON_ADMIN" if rst == 0x04 else f"RM_REG_ERR_0x{rst:02X}"
    if (val & 0xFFFF0000) == 0xBADF0000:
        return "PRI_ERROR / BADF"
    if "PLM" in name:
        wprot = (val >> 4) & 0xF
        l0_w = bool(wprot & 0x1)
        l3_w = bool(wprot & 0x8)
        if val == 0xFFFFFFFF:
            return "OPEN (L0 RW enabled!)"
        if l0_w:
            return f"L0-WRITABLE (wprot=0x{wprot:x})"
        return f"CLOSED to L0 (wprot=0x{wprot:x}, L3={'Y' if l3_w else 'N'})"
    return ""


def read_registers(s: RmSession, h_sub: int):
    count = len(REGISTERS)
    assert count <= 100

    # Pointer-based EXEC_REG_OPS (0x20800122) via NVOS54
    ops_buf = bytearray(count * 32)
    for idx, (_, off) in enumerate(REGISTERS):
        base = idx * 32
        struct.pack_into("<BBBBIIIIIII", ops_buf, base,
                         NV2080_CTRL_GPU_REG_OP_READ_32,
                         NV2080_CTRL_GPU_REG_OP_TYPE_GLOBAL,
                         0, 0, 0, 0, off, 0, 0, 0, 0)
    ops_arr = (ctypes.c_ubyte * len(ops_buf)).from_buffer(ops_buf)
    params = bytearray(48)
    struct.pack_into("<IIIIIIQ", params, 0, 0, 0, 1, 0, 0, count, ctypes.addressof(ops_arr))

    errs = []
    for mode_name, fn in (("NVOS54 ptr", s.control_ptr), ("NVOS63 inline+ptr", s.control_inline)):
        try:
            p_copy = bytearray(params)
            st2 = fn(h_sub, NV2080_CTRL_CMD_GPU_EXEC_REG_OPS, p_copy)
            if st2 == 0:
                results = []
                for idx, (name, off) in enumerate(REGISTERS):
                    base = idx * 32
                    reg_st = ops_buf[base + 2]
                    val_lo = struct.unpack_from("<I", ops_buf, base + 20)[0]
                    results.append((name, off, reg_st, val_lo))
                return f"EXEC_REG_OPS ({mode_name} 0x20800122)", st2, results
            errs.append(f"{mode_name}: st=0x{st2:x}")
        except Exception as e:
            errs.append(f"{mode_name}: {e}")

    # Fallback: NOPTRS inline command (0x2080019D)
    noptrs = bytearray(24 + 100 * 32 + 16)
    struct.pack_into("<IIIIII", noptrs, 0, 0, 0, 1, 0, 0, count)
    for idx, (_, off) in enumerate(REGISTERS):
        base = 24 + idx * 32
        struct.pack_into("<BBBBIIIIIII", noptrs, base,
                         NV2080_CTRL_GPU_REG_OP_READ_32,
                         NV2080_CTRL_GPU_REG_OP_TYPE_GLOBAL,
                         0, 0, 0, 0, off, 0, 0, 0, 0)
    st = s.control_inline(h_sub, NV2080_CTRL_CMD_GPU_EXEC_REG_OPS_NOPTRS, noptrs)
    if st == 0:
        results = []
        for idx, (name, off) in enumerate(REGISTERS):
            base = 24 + idx * 32
            reg_st = noptrs[base + 2]
            val_lo = struct.unpack_from("<I", noptrs, base + 20)[0]
            results.append((name, off, reg_st, val_lo))
        return "EXEC_REG_OPS_NOPTRS (inline 0x2080019d)", st, results

    raise RuntimeError(f"All EXEC_REG_OPS variants failed ({' | '.join(errs)} | noptrs=0x{st:x})")


def inspect_session(s: RmSession, logger: TeeLogger, is_admin: bool) -> bool:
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

        found_90hx = False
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
            _, st_d = s.alloc(s.h_client, s.h_client, h_dev, NV01_DEVICE_0, dev_p)
            if st_d != 0:
                continue
            sub_p = bytearray(4)
            struct.pack_into("<I", sub_p, 0, sub_inst)
            _, st_s = s.alloc(s.h_client, h_dev, h_sub, NV20_SUBDEVICE_0, sub_p)
            if st_s != 0:
                s.free(s.h_client, h_dev)
                continue

            try:
                dev_pci = bytearray(16)
                if s.control(h_sub, NV2080_CTRL_CMD_BUS_GET_PCI_INFO, dev_pci) != 0:
                    continue
                dev_id, subsys_id, rev_id, ext_id = struct.unpack_from("<IIII", dev_pci, 0)
                if dev_id != CMP90_PCI_DEVID:
                    continue

                found_90hx = True
                logger.log(f"Admin Elevated: {'YES' if is_admin else 'NO (EXEC_REG_OPS will return ERR 0x04 until run as Administrator)'}")
                logger.log(f"=== Found CMP 90HX @ {domain:04x}:{bus:02x}:{slot:02x}.0 "
                           f"(gpu_id=0x{gid:x}, dev_id=0x{dev_id:08x}, subsys=0x{subsys_id:08x}) "
                           f"via {s.tr.name()} (use_ptr={s.use_ptr}) ===")

                bus_v2 = bytearray(4 + 0x34 * 8)
                struct.pack_into("<IIIIIII", bus_v2, 0, 3, 0x03, 0, 0x07, 0, 0x2D, 0)
                if s.control(h_sub, NV2080_CTRL_CMD_BUS_GET_INFO_V2, bus_v2) == 0:
                    caps = struct.unpack_from("<I", bus_v2, 8)[0]
                    sta = struct.unpack_from("<I", bus_v2, 16)[0]
                    gen = struct.unpack_from("<I", bus_v2, 24)[0]
                    logger.log(
                        f"RM BusInfoV2: LnkCap_raw=0x{caps:08x} (Max=Gen{caps & 0xF} x{(caps >> 4) & 0x3F}) | "
                        f"LnkSta_raw=0x{sta:08x} (Cur=Gen{(sta >> 16) & 0xF} x{(sta >> 20) & 0x3F}) | "
                        f"GenInfo=0x{gen:08x} (cap=Gen{((gen >> 12) & 0xF) + 1} cur=Gen{((gen >> 16) & 0xF) + 1} gpu=Gen{((gen >> 20) & 0xF) + 1})"
                    )

                bar_info = bytearray(8 + 8 * 24)
                if s.control(h_sub, NV2080_CTRL_CMD_BUS_GET_PCI_BAR_INFO, bar_info) == 0:
                    b_cnt = struct.unpack_from("<I", bar_info, 0)[0]
                    for bi in range(min(b_cnt, 4)):
                        boff = 8 + bi * 24
                        flags, sz_mb, sz_bytes, phys = struct.unpack_from("<IIQQ", bar_info, boff)
                        logger.log(f"  BAR[{bi}]: size={sz_bytes >> 20} MiB (sz_mb={sz_mb}), phys=0x{phys:012x}, flags=0x{flags:x}")

                method, reg_ctrl_st, regs = read_registers(s, h_sub)
                logger.log(f"\n--- BAR0 Read-Only Snapshot via {method} (ctrl_st=0x{reg_ctrl_st:x}) ---")
                by_off = {}
                ok_count = 0
                for name, off, rst, val in regs:
                    if rst == 0:
                        ok_count += 1
                        by_off[off] = val
                    note = decode_plm_note(name, val, rst)
                    st_str = "OK" if rst == 0 else f"ERR(0x{rst:02x})"
                    extra = f"  [{note}]" if note else ""
                    logger.log(f"  0x{off:06X}  {name:<42} = 0x{val:08X}  ({st_str}){extra}")

                logger.log("\n--- Summary ---")
                if ok_count == 0:
                    logger.log("  BAR0 reads blocked by nvlddmkm allowlist (process is not Administrator, or RM regops filter active).")
                else:
                    dbg_plm = by_off.get(0x8200E0, 0)
                    ft_plm = by_off.get(0x8200E4, 0)
                    xve_b_plm = by_off.get(0x088AB4, 0)
                    dsov = by_off.get(0x820084, 1)
                    resense_dis = by_off.get(0x821058, 1)
                    quadro = by_off.get(0x823808, 0)
                    readout = by_off.get(0x823814, 0)
                    vsec_dev = by_off.get(0x08860C, 0)
                    vsec_hier = by_off.get(0x088610, 0)
                    xve_fovr = by_off.get(0x08872C, 0)
                    lctrl2 = by_off.get(0x08C1C0, 0)
                    logger.log(f"  Readable BAR0 registers : {ok_count}/{len(REGISTERS)}")
                    logger.log(f"  PLM_DEBUGCTRL (0x8200E0): 0x{dbg_plm:08X} ({'OPEN' if (dbg_plm & 0x10) else 'CLOSED'})")
                    logger.log(f"  PLM_FUSETIME  (0x8200E4): 0x{ft_plm:08X} ({'OPEN' if (ft_plm & 0x10) else 'CLOSED'})")
                    logger.log(f"  XVE_B_PLM     (0x088AB4): 0x{xve_b_plm:08X} ({'OPEN' if (xve_b_plm & 0x10) else 'CLOSED'})")
                    logger.log(f"  DSOV          (0x820084): 0x{dsov:08X} | RESENSE_DIS (0x821058): 0x{resense_dis:08X}")
                    logger.log(
                        f"  QUADRO_OVR    (0x823808): 0x{quadro:08X} "
                        f"(SM_TTU={(quadro >> 24) & 1}, TTU_OVR={(quadro >> 25) & 1}, "
                        f"QuadroMatch={(quadro & 0x03900BBB) == 0x03900888}) | READOUT=0x{readout:08X}"
                    )
                    logger.log(
                        f"  VSEC_DEVICE   (0x08860C): 0x{vsec_dev:08X} "
                        f"(consumer={vsec_dev & 1}, GEN2={(vsec_dev >> 11) & 1}, GEN3={(vsec_dev >> 12) & 1}) | "
                        f"VSEC_HIER (0x088610)=0x{vsec_hier:08X} (gen3_bit12={(vsec_hier >> 12) & 1})"
                    )
                    logger.log(
                        f"  XVE_FUSE_OVR  (0x08872C): 0x{xve_fovr:08X} | "
                        f"LCTRL_2 (0x08C1C0)=0x{lctrl2:08X} (local={(lctrl2 >> 16) & 0xF}, remote={(lctrl2 >> 20) & 0xF})"
                    )
                logger.log(f"Saved report to: {LOG_PATH}")
            finally:
                s.free(h_dev, h_sub)
                s.free(s.h_client, h_dev)
        return found_90hx
    finally:
        s.free(s.h_client, s.h_client)


def main() -> int:
    is_admin = bool(shell32.IsUserAnAdmin())
    logger = TeeLogger(LOG_PATH)

    h_admin, admin_ids = try_open_nvadmin()
    if h_admin:
        try:
            for aid in admin_ids:
                tr = NvAdminTransport(h_admin, aid)
                try:
                    s = open_session(tr, allow_ptr_fallback=True)
                    if inspect_session(s, logger, is_admin):
                        logger.flush_to_disk()
                        return 0
                except Exception as e:
                    print(f"[warn] {tr.name()}: {e}", file=sys.stderr)
        finally:
            kernel32.CloseHandle(h_admin)

    d3d_handles = enum_d3dkmt()
    try:
        for h_ad in d3d_handles:
            tr = D3DKMTTransport(h_ad)
            try:
                s = open_session(tr, allow_ptr_fallback=True)
                if inspect_session(s, logger, is_admin):
                    logger.flush_to_disk()
                    return 0
            except Exception as e:
                print(f"[warn] {tr.name()}: {e}", file=sys.stderr)
    finally:
        close_d3dkmt(d3d_handles)

    logger.log("ERROR: Could not query CMP 90HX via NvAdminDevice or D3DKMTEscape.")
    logger.flush_to_disk()
    return 1


if __name__ == "__main__":
    rc = main()
    if "--pause" in sys.argv:
        input("\nPress Enter to close...")
    sys.exit(rc)
