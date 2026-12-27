#!/usr/bin/env python3
"""Standalone MSVC build script for NvReBar90HX.efi (freestanding x86_64 UEFI PE32+).

Compiles nv_rebar_90hx.c directly with MSVC cl.exe + link.exe (zero EDK2/gnu-efi SDK required),
clears IMAGE_FILE_DLL to match EDK2 GenFw UEFI executable characteristics, verifies zero PE
imports and valid .reloc relocations, and updates the PE32+ CheckSum via Windows imagehlp.dll.
"""

import ctypes
from ctypes import wintypes
import hashlib
from pathlib import Path
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SRC_C = HERE / "nv_rebar_90hx.c"
BUILD_DIR = HERE.parent.parent / "build"


def find_msvc_and_ucrt() -> tuple[Path, Path, Path, Path]:
    vswhere = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe")
    vc_tools_root = None
    if vswhere.exists():
        res = subprocess.run(
            [
                str(vswhere),
                "-latest",
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-property",
                "installationPath",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        inst = res.stdout.strip()
        if inst:
            msvc_base = Path(inst) / "VC" / "Tools" / "MSVC"
            if msvc_base.exists():
                versions = sorted(msvc_base.iterdir())
                if versions:
                    vc_tools_root = versions[-1]

    if vc_tools_root is None:
        for base in [
            Path(r"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Tools\MSVC"),
            Path(r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Tools\MSVC"),
            Path(r"C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Tools\MSVC"),
            Path(r"C:\Program Files\Microsoft Visual Studio\2022\Enterprise\VC\Tools\MSVC"),
        ]:
            if base.exists():
                versions = sorted(base.iterdir())
                if versions:
                    vc_tools_root = versions[-1]
                    break

    if vc_tools_root is None:
        raise FileNotFoundError(
            "Visual Studio 2022 C++ Build Tools (x64) not found. "
            "Install 'Desktop development with C++' or 'C++ build tools'."
        )

    cl_exe = vc_tools_root / "bin" / "Hostx64" / "x64" / "cl.exe"
    link_exe = vc_tools_root / "bin" / "Hostx64" / "x64" / "link.exe"
    if not (cl_exe.exists() and link_exe.exists()):
        raise FileNotFoundError(f"Missing cl.exe or link.exe under {vc_tools_root}")

    ucrt_root = Path(r"C:\Program Files (x86)\Windows Kits\10\Include")
    ucrt_candidates = sorted(ucrt_root.glob("*/ucrt"))
    if not ucrt_candidates:
        raise FileNotFoundError(f"Windows 10/11 SDK ucrt headers not found under {ucrt_root}")

    return vc_tools_root, cl_exe, link_exe, ucrt_candidates[-1]


def update_pe_checksum(pe_buf: bytearray) -> int:
    e_lfanew = struct.unpack_from("<I", pe_buf, 0x3C)[0]
    csum_off = e_lfanew + 24 + 64
    imagehlp = ctypes.WinDLL("imagehlp")
    imagehlp.CheckSumMappedFile.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    imagehlp.CheckSumMappedFile.restype = ctypes.c_void_p
    arr = (ctypes.c_ubyte * len(pe_buf)).from_buffer(pe_buf)
    hdr_sum = wintypes.DWORD(0)
    calc_sum = wintypes.DWORD(0)
    imagehlp.CheckSumMappedFile(
        ctypes.addressof(arr),
        len(pe_buf),
        ctypes.byref(hdr_sum),
        ctypes.byref(calc_sum),
    )
    struct.pack_into("<I", pe_buf, csum_off, calc_sum.value)

    hdr_sum2 = wintypes.DWORD(0)
    calc_sum2 = wintypes.DWORD(0)
    imagehlp.CheckSumMappedFile(
        ctypes.addressof(arr),
        len(pe_buf),
        ctypes.byref(hdr_sum2),
        ctypes.byref(calc_sum2),
    )
    if hdr_sum2.value != calc_sum2.value:
        raise RuntimeError(f"PE CheckSum verification failed: {hdr_sum2.value:#x} != {calc_sum2.value:#x}")
    return calc_sum2.value


def main() -> int:
    vc_root, cl_exe, link_exe, ucrt_inc = find_msvc_and_ucrt()
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    obj_path = BUILD_DIR / "_nv_rebar_90hx.obj"
    raw_efi = BUILD_DIR / "_nv_rebar_90hx_raw.efi"
    out_efi = BUILD_DIR / "NvReBar90HX.efi"

    print(f"Using MSVC: {vc_root}")
    print(f"Using UCRT: {ucrt_inc}")

    subprocess.run(
        [
            str(cl_exe),
            "/nologo",
            "/c",
            "/O2",
            "/GS-",
            "/Zl",
            "/Gy",
            "/W4",
            "/WX",
            f"/I{vc_root / 'include'}",
            f"/I{ucrt_inc}",
            str(SRC_C),
            f"/Fo{obj_path}",
        ],
        cwd=str(BUILD_DIR),
        check=True,
    )
    subprocess.run(
        [
            str(link_exe),
            "/nologo",
            "/SUBSYSTEM:EFI_APPLICATION",
            "/NODEFAULTLIB",
            "/ENTRY:efi_main",
            "/MACHINE:X64",
            "/BASE:0x10000000",
            "/FIXED:NO",
            "/DEBUG:NONE",
            "/OPT:REF",
            "/OPT:ICF",
            str(obj_path),
            f"/OUT:{raw_efi}",
        ],
        cwd=str(BUILD_DIR),
        check=True,
    )

    pe_buf = bytearray(raw_efi.read_bytes())
    obj_path.unlink(missing_ok=True)
    raw_efi.unlink(missing_ok=True)

    # Clear IMAGE_FILE_DLL (0x2000) to match EDK2 GenFw EFI_APPLICATION image characteristics
    e_lfanew = struct.unpack_from("<I", pe_buf, 0x3C)[0]
    chars_off = e_lfanew + 4 + 18
    chars = struct.unpack_from("<H", pe_buf, chars_off)[0]
    struct.pack_into("<H", pe_buf, chars_off, chars & ~0x2000)

    opt_off = e_lfanew + 24
    magic = struct.unpack_from("<H", pe_buf, opt_off)[0]
    if magic != 0x20B:
        raise RuntimeError(f"Expected PE32+ magic 0x20B, got {magic:#x}")
    imp_rva, imp_sz = struct.unpack_from("<II", pe_buf, opt_off + 112 + 1 * 8)
    rel_rva, rel_sz = struct.unpack_from("<II", pe_buf, opt_off + 112 + 5 * 8)
    if imp_rva != 0 or imp_sz != 0:
        raise RuntimeError(f"Unexpected PE imports in freestanding EFI: {imp_rva:#x}/{imp_sz:#x}")
    if rel_rva == 0 or rel_sz < 8:
        raise RuntimeError(f"Missing .reloc Base Relocation Directory: {rel_rva:#x}/{rel_sz:#x}")

    csum = update_pe_checksum(pe_buf)
    out_efi.write_bytes(pe_buf)
    sha = hashlib.sha256(pe_buf).hexdigest()
    print(f"Built   : {out_efi}")
    print(f"Size    : {len(pe_buf):,} bytes (.reloc={rel_sz} bytes @ RVA 0x{rel_rva:x}, checksum=0x{csum:08x})")
    print(f"SHA-256 : {sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
