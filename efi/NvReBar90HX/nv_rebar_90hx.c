/*
 * NvReBar90HX.efi - Standalone Post-Unlock UEFI Resizable BAR Relocator for NVIDIA CMP 90HX (GA102)
 *
 * Designed to run right after NVPermOpenPLM.efi (which unlocks GA102 Booter PLMs 0x088AB4/FE8/FEC/FF0,
 * Compute SS0/SS1, 3D Graphics GFX_SPEED_SELECT, 50 Hardware RT Cores SM_TTU=1, and PCIe Gen2 x16).
 *
 * Responsibilities:
 *   1. Verify target NVIDIA GPU (10de:220d GA102-100, or any GA10x/TU10x display/3D endpoint) and its
 *      immediate upstream PCI-to-PCI Root Port bridge (00:01.0).
 *   2. Verify XVE PLMs (0x088AB4, 0x088FE8, 0x088FEC) are open for L0 writes.
 *   3. Enable XVE ReBAR capability advertisement (0x088724 = 0x30, 0x088DCC = 0x80000000 | selector,
 *      with optional 0x088610 FB-size override fallback if CAP does not yet advertise size_idx),
 *      locate PCIe Extended Capability 0x0015 (Physical Resizable BAR) entry for BAR1 (index=1),
 *      and latch BAR1 size_idx (14 = 16 GiB for 10 GB CMP 90HX; 13 = 8 GiB fallback).
 *   4. Discover a collision-free, naturally aligned 64-bit MMIO window strictly within the CPU's
 *      CPUID(0x80000008) physical address width (39-bit = 0x7F_FFFF_FFFF on Intel Comet Lake-S) and
 *      the Root Complex's active 64-bit PCI MMIO aperture, avoiding all EFI Memory Map ranges and all
 *      other PCI devices/bridges without writing to any non-target device.
 *   5. Transactionally disable MSE/BME on GPU and MSE on upstream bridge, verify the resized hardware
 *      BAR1 address mask, reprogram the upstream bridge 64-bit prefetchable window and GPU BAR1 + BAR3,
 *      re-enable decoding, and verify BAR0 identity + PCIe Master-Abort-free BAR1/BAR3 witness reads
 *      (guarded by UEFI CR3 page-table walk). Automatically rolls back 100% of changes on any failure.
 */

#include <stdint.h>
#include <stddef.h>
#include <intrin.h>

typedef uint8_t   UINT8;
typedef uint16_t  UINT16;
typedef uint32_t  UINT32;
typedef uint64_t  UINT64;
typedef uint64_t  UINTN;
typedef uint16_t  CHAR16;
typedef void      VOID;
typedef VOID     *EFI_HANDLE;
typedef UINTN     EFI_STATUS;

#define EFIAPI __cdecl

#define EFI_SUCCESS               0ULL
#define EFI_LOAD_ERROR            (0x8000000000000001ULL)
#define EFI_INVALID_PARAMETER     (0x8000000000000002ULL)
#define EFI_UNSUPPORTED           (0x8000000000000003ULL)
#define EFI_BUFFER_TOO_SMALL      (0x8000000000000005ULL)
#define EFI_DEVICE_ERROR          (0x8000000000000007ULL)
#define EFI_OUT_OF_RESOURCES      (0x8000000000000009ULL)
#define EFI_NOT_FOUND             (0x800000000000000EULL)
#define EFI_ACCESS_DENIED         (0x800000000000000FULL)
#define EFI_ALREADY_STARTED       (0x8000000000000014ULL)

#define EFI_ERROR(st)             (((st) & 0x8000000000000000ULL) != 0ULL)

typedef struct {
    UINT32 Data1;
    UINT16 Data2;
    UINT16 Data3;
    UINT8  Data4[8];
} EFI_GUID;

typedef struct {
    UINT64 Signature;
    UINT32 Revision;
    UINT32 HeaderSize;
    UINT32 CRC32;
    UINT32 Reserved;
} EFI_TABLE_HEADER;

typedef struct _EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL;
struct _EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL {
    VOID *Reset;
    EFI_STATUS (EFIAPI *OutputString)(EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *This, CHAR16 *String);
    VOID *TestString;
    VOID *QueryMode;
    VOID *SetMode;
    VOID *SetAttribute;
    VOID *ClearScreen;
    VOID *SetCursorPosition;
    VOID *EnableCursor;
    VOID *Mode;
};

typedef struct {
    UINT32 Type;
    UINT32 Pad;
    UINT64 PhysicalStart;
    UINT64 VirtualStart;
    UINT64 NumberOfPages;
    UINT64 Attribute;
} EFI_MEMORY_DESCRIPTOR;

typedef enum {
    AllHandles = 0,
    ByRegisterNotify = 1,
    ByProtocol = 2
} EFI_LOCATE_SEARCH_TYPE;

typedef struct {
    EFI_TABLE_HEADER Hdr;
    VOID *RaiseTPL;
    VOID *RestoreTPL;
    VOID *AllocatePages;
    VOID *FreePages;
    EFI_STATUS (EFIAPI *GetMemoryMap)(
        UINTN *MemoryMapSize,
        EFI_MEMORY_DESCRIPTOR *MemoryMap,
        UINTN *MapKey,
        UINTN *DescriptorSize,
        UINT32 *DescriptorVersion
    );
    EFI_STATUS (EFIAPI *AllocatePool)(UINT32 PoolType, UINTN Size, VOID **Buffer);
    EFI_STATUS (EFIAPI *FreePool)(VOID *Buffer);
    VOID *CreateEvent;
    VOID *SetTimer;
    VOID *WaitForEvent;
    VOID *SignalEvent;
    VOID *CloseEvent;
    VOID *CheckEvent;
    VOID *InstallProtocolInterface;
    VOID *ReinstallProtocolInterface;
    VOID *UninstallProtocolInterface;
    EFI_STATUS (EFIAPI *HandleProtocol)(EFI_HANDLE Handle, EFI_GUID *Protocol, VOID **Interface);
    VOID *Reserved;
    VOID *RegisterProtocolNotify;
    VOID *LocateHandle;
    VOID *LocateDevicePath;
    VOID *InstallConfigurationTable;
    VOID *LoadImage;
    VOID *StartImage;
    VOID *Exit;
    VOID *UnloadImage;
    VOID *ExitBootServices;
    VOID *GetNextMonotonicCount;
    EFI_STATUS (EFIAPI *Stall)(UINTN Microseconds);
    VOID *SetWatchdogTimer;
    VOID *ConnectController;
    VOID *DisconnectController;
    VOID *OpenProtocol;
    VOID *CloseProtocol;
    VOID *OpenProtocolInformation;
    VOID *ProtocolsPerHandle;
    EFI_STATUS (EFIAPI *LocateHandleBuffer)(
        EFI_LOCATE_SEARCH_TYPE SearchType,
        EFI_GUID *Protocol,
        VOID *SearchKey,
        UINTN *NoHandles,
        EFI_HANDLE **Buffer
    );
    VOID *LocateProtocol;
} EFI_BOOT_SERVICES;

typedef struct {
    EFI_TABLE_HEADER Hdr;
    CHAR16 *FirmwareVendor;
    UINT32 FirmwareRevision;
    UINT32 Pad0;
    EFI_HANDLE ConsoleInHandle;
    VOID *ConIn;
    EFI_HANDLE ConsoleOutHandle;
    EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *ConOut;
    EFI_HANDLE StandardErrorHandle;
    EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *StdErr;
    VOID *RuntimeServices;
    EFI_BOOT_SERVICES *BootServices;
    UINTN NumberOfTableEntries;
    VOID *ConfigurationTable;
} EFI_SYSTEM_TABLE;

typedef struct {
    UINT32 Revision;
    UINT32 Pad0;
    EFI_HANDLE ParentHandle;
    EFI_SYSTEM_TABLE *SystemTable;
    EFI_HANDLE DeviceHandle;
    VOID *FilePath;
    VOID *Reserved;
    UINT32 LoadOptionsSize;
    UINT32 Pad1;
    VOID *LoadOptions;
    VOID *ImageBase;
    UINT64 ImageSize;
    UINT32 ImageCodeType;
    UINT32 ImageDataType;
    VOID *Unload;
} EFI_LOADED_IMAGE_PROTOCOL;

typedef enum {
    EfiPciIoWidthUint8  = 0,
    EfiPciIoWidthUint16 = 1,
    EfiPciIoWidthUint32 = 2,
    EfiPciIoWidthUint64 = 3
} EFI_PCI_IO_PROTOCOL_WIDTH;

typedef struct _EFI_PCI_IO_PROTOCOL EFI_PCI_IO_PROTOCOL;

typedef EFI_STATUS (EFIAPI *EFI_PCI_IO_PROTOCOL_CONFIG)(
    EFI_PCI_IO_PROTOCOL *This,
    EFI_PCI_IO_PROTOCOL_WIDTH Width,
    UINT32 Offset,
    UINTN Count,
    VOID *Buffer
);

typedef struct {
    EFI_PCI_IO_PROTOCOL_CONFIG Read;
    EFI_PCI_IO_PROTOCOL_CONFIG Write;
} EFI_PCI_IO_PROTOCOL_CONFIG_ACCESS;

typedef struct {
    VOID *Read;
    VOID *Write;
} EFI_PCI_IO_PROTOCOL_ACCESS;

struct _EFI_PCI_IO_PROTOCOL {
    VOID *PollMem;
    VOID *PollIo;
    EFI_PCI_IO_PROTOCOL_ACCESS Mem;
    EFI_PCI_IO_PROTOCOL_ACCESS Io;
    EFI_PCI_IO_PROTOCOL_CONFIG_ACCESS Pci;
    VOID *CopyMem;
    VOID *Map;
    VOID *Unmap;
    VOID *AllocateBuffer;
    VOID *FreeBuffer;
    VOID *Flush;
    EFI_STATUS (EFIAPI *GetLocation)(
        EFI_PCI_IO_PROTOCOL *This,
        UINTN *SegmentNumber,
        UINTN *BusNumber,
        UINTN *DeviceNumber,
        UINTN *FunctionNumber
    );
    VOID *Attributes;
    VOID *GetBarAttributes;
    VOID *SetBarAttributes;
    UINT64 RomSize;
    VOID *RomImage;
};

/* Compile-time UEFI x64 ABI offset checks */
typedef char abi_check_bs_mmap   [(offsetof(EFI_BOOT_SERVICES, GetMemoryMap)       == 0x38)  ? 1 : -1];
typedef char abi_check_bs_handle [(offsetof(EFI_BOOT_SERVICES, HandleProtocol)     == 0x98)  ? 1 : -1];
typedef char abi_check_bs_stall  [(offsetof(EFI_BOOT_SERVICES, Stall)              == 0xF8)  ? 1 : -1];
typedef char abi_check_bs_locbuf [(offsetof(EFI_BOOT_SERVICES, LocateHandleBuffer) == 0x138) ? 1 : -1];
typedef char abi_check_st_conout [(offsetof(EFI_SYSTEM_TABLE,  ConOut)             == 0x40)  ? 1 : -1];
typedef char abi_check_st_bs     [(offsetof(EFI_SYSTEM_TABLE,  BootServices)       == 0x60)  ? 1 : -1];
typedef char abi_check_li_opts   [(offsetof(EFI_LOADED_IMAGE_PROTOCOL, LoadOptions)== 0x38)  ? 1 : -1];
typedef char abi_check_pci_read  [(offsetof(EFI_PCI_IO_PROTOCOL, Pci)              == 0x30)  ? 1 : -1];
typedef char abi_check_pci_loc   [(offsetof(EFI_PCI_IO_PROTOCOL, GetLocation)      == 0x70)  ? 1 : -1];

/* Freestanding memory primitives (in case MSVC optimizer emits memset/memcpy) */
#pragma function(memset)
void *memset(void *dst, int c, size_t n) {
    unsigned char *p = (unsigned char *)dst;
    while (n--) {
        *p++ = (unsigned char)c;
    }
    return dst;
}

#pragma function(memcpy)
void *memcpy(void *dst, const void *src, size_t n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    while (n--) {
        *d++ = *s++;
    }
    return dst;
}

static EFI_GUID gEfiLoadedImageProtocolGuid = {
    0x5B1B31A1U, 0x9562U, 0x11D2U, { 0x8EU, 0x3FU, 0x00U, 0xA0U, 0xC9U, 0x69U, 0x72U, 0x3BU }
};

static EFI_GUID gEfiPciIoProtocolGuid = {
    0x4CF5B200U, 0x68B8U, 0x4CA5U, { 0x9EU, 0xECU, 0xB2U, 0x3EU, 0x3FU, 0x50U, 0x02U, 0x9AU }
};

static EFI_SYSTEM_TABLE *gST = NULL;
static EFI_BOOT_SERVICES *gBS = NULL;
/* Anchor absolute pointer in .data so MSVC link.exe always emits a valid .reloc directory */
void * volatile g_efi_reloc_anchor = (void *)(UINTN)&gEfiPciIoProtocolGuid;

/* Console formatting helpers */
static void con_puts_w(CHAR16 *ws) {
    if (gST && gST->ConOut && ws) {
        gST->ConOut->OutputString(gST->ConOut, ws);
    }
}

static void con_puts(const char *s) {
    CHAR16 buf[256];
    UINTN idx = 0;
    if (!s) return;
    while (*s) {
        char c = *s++;
        if (c == '\n') {
            if (idx >= 252) {
                buf[idx] = 0;
                con_puts_w(buf);
                idx = 0;
            }
            buf[idx++] = L'\r';
            buf[idx++] = L'\n';
        } else {
            if (idx >= 254) {
                buf[idx] = 0;
                con_puts_w(buf);
                idx = 0;
            }
            buf[idx++] = (CHAR16)(UINT8)c;
        }
    }
    if (idx > 0) {
        buf[idx] = 0;
        con_puts_w(buf);
    }
}

static void con_hex(UINT64 val, int width) {
    static const char hx[] = "0123456789abcdef";
    char tmp[32];
    int pos = 0;
    int started = 0;
    for (int i = 15; i >= 0; --i) {
        int nib = (int)((val >> (i * 4)) & 0xFULL);
        if (nib != 0 || started || i < width || i == 0) {
            tmp[pos++] = hx[nib];
            started = 1;
        }
    }
    tmp[pos] = 0;
    con_puts(tmp);
}

static void con_hex_0x(UINT64 val, int width) {
    con_puts("0x");
    con_hex(val, width);
}

static void con_dec(UINT64 val) {
    char rev[24];
    char out[24];
    int n = 0;
    if (val == 0) {
        con_puts("0");
        return;
    }
    while (val > 0) {
        rev[n++] = (char)('0' + (val % 10ULL));
        val /= 10ULL;
    }
    for (int i = 0; i < n; ++i) {
        out[i] = rev[n - 1 - i];
    }
    out[n] = 0;
    con_puts(out);
}

static void con_bdf(UINTN seg, UINTN bus, UINTN dev, UINTN fn) {
    con_hex(seg, 4);
    con_puts(":");
    con_hex(bus, 2);
    con_puts(":");
    con_hex(dev, 2);
    con_puts(".");
    con_dec(fn);
}

/* Volatile MMIO accessors */
static UINT32 mmio_read32(UINT64 addr) {
    _ReadWriteBarrier();
    return *(volatile UINT32 *)(UINTN)addr;
}

static void mmio_write32(UINT64 addr, UINT32 val) {
    _ReadWriteBarrier();
    *(volatile UINT32 *)(UINTN)addr = val;
    _ReadWriteBarrier();
}

/* PCI Config space helpers */
static EFI_STATUS pci_read32(EFI_PCI_IO_PROTOCOL *pci, UINT32 off, UINT32 *out) {
    return pci->Pci.Read(pci, EfiPciIoWidthUint32, off, 1, out);
}

static EFI_STATUS pci_write32(EFI_PCI_IO_PROTOCOL *pci, UINT32 off, UINT32 val) {
    return pci->Pci.Write(pci, EfiPciIoWidthUint32, off, 1, &val);
}

static EFI_STATUS pci_read16(EFI_PCI_IO_PROTOCOL *pci, UINT32 off, UINT16 *out) {
    return pci->Pci.Read(pci, EfiPciIoWidthUint16, off, 1, out);
}

static EFI_STATUS pci_write16(EFI_PCI_IO_PROTOCOL *pci, UINT32 off, UINT16 val) {
    return pci->Pci.Write(pci, EfiPciIoWidthUint16, off, 1, &val);
}

static EFI_STATUS pci_read8(EFI_PCI_IO_PROTOCOL *pci, UINT32 off, UINT8 *out) {
    return pci->Pci.Read(pci, EfiPciIoWidthUint8, off, 1, out);
}

/* CPU physical address width & UEFI CR3 identity page-table walker */
static UINT32 query_cpu_phys_bits(void) {
    int info[4] = { 0, 0, 0, 0 };
    __cpuid(info, (int)0x80000000U);
    if ((UINT32)info[0] >= 0x80000008U) {
        __cpuid(info, (int)0x80000008U);
        UINT32 bits = (UINT32)info[0] & 0xFFU;
        if (bits >= 36U && bits <= 52U) {
            return bits;
        }
    }
    return 39U;
}

static int uefi_va_is_mapped(UINT64 va) {
    UINT64 cr3 = __readcr3() & 0x000FFFFFFFFFF000ULL;
    if (cr3 == 0) return 0;
    const UINT64 *pml4 = (const UINT64 *)(UINTN)cr3;
    UINT64 pml4e = pml4[(va >> 39) & 0x1FFULL];
    if (!(pml4e & 1ULL)) return 0;

    const UINT64 *pdpt = (const UINT64 *)(UINTN)(pml4e & 0x000FFFFFFFFFF000ULL);
    UINT64 pdpte = pdpt[(va >> 30) & 0x1FFULL];
    if (!(pdpte & 1ULL)) return 0;
    if (pdpte & 0x80ULL) return 1; /* 1 GiB huge page */

    const UINT64 *pd = (const UINT64 *)(UINTN)(pdpte & 0x000FFFFFFFFFF000ULL);
    UINT64 pde = pd[(va >> 21) & 0x1FFULL];
    if (!(pde & 1ULL)) return 0;
    if (pde & 0x80ULL) return 1; /* 2 MiB large page */

    const UINT64 *pt = (const UINT64 *)(UINTN)(pde & 0x000FFFFFFFFFF000ULL);
    UINT64 pte = pt[(va >> 12) & 0x1FFULL];
    return (pte & 1ULL) ? 1 : 0;
}

/* Occupied 64-bit physical address interval table (stored in BSS to keep stack tiny) */
#define MAX_INTERVALS 1024

typedef struct {
    UINT64 start;
    UINT64 end_inclusive;
    const char *tag;
} ADDR_INTERVAL;

static ADDR_INTERVAL g_intervals[MAX_INTERVALS];
static UINTN g_interval_count = 0;

static void add_interval(UINT64 start, UINT64 end_inclusive, const char *tag) {
    if (end_inclusive < start) return;
    if (end_inclusive < 0x100000000ULL) return; /* only above-4G matters for 64-bit ReBAR placement */
    if (start < 0x100000000ULL) start = 0x100000000ULL;
    if (g_interval_count < MAX_INTERVALS) {
        g_intervals[g_interval_count].start = start;
        g_intervals[g_interval_count].end_inclusive = end_inclusive;
        g_intervals[g_interval_count].tag = tag;
        g_interval_count++;
    }
}

static int intervals_overlap(UINT64 a_start, UINT64 a_end, UINT64 b_start, UINT64 b_end) {
    return (a_start <= b_end && b_start <= a_end) ? 1 : 0;
}

static int window_is_free(UINT64 cand_start, UINT64 cand_end, UINT64 *conflict_start, UINT64 *conflict_end, const char **conflict_tag) {
    for (UINTN i = 0; i < g_interval_count; ++i) {
        if (intervals_overlap(cand_start, cand_end, g_intervals[i].start, g_intervals[i].end_inclusive)) {
            if (conflict_start) *conflict_start = g_intervals[i].start;
            if (conflict_end)   *conflict_end   = g_intervals[i].end_inclusive;
            if (conflict_tag)   *conflict_tag   = g_intervals[i].tag;
            return 0;
        }
    }
    return 1;
}

static UINT64 align_up_u64(UINT64 v, UINT64 align) {
    return (v + (align - 1ULL)) & ~(align - 1ULL);
}

/* Decode Type-1 bridge 64-bit prefetchable window read-only */
static int decode_bridge_pref_window(EFI_PCI_IO_PROTOCOL *br_pci, UINT64 *out_base, UINT64 *out_end, int *out_is64) {
    UINT32 w24 = 0, base_hi = 0, lim_hi = 0;
    if (EFI_ERROR(pci_read32(br_pci, 0x24, &w24))) return 0;
    if (EFI_ERROR(pci_read32(br_pci, 0x28, &base_hi))) return 0;
    if (EFI_ERROR(pci_read32(br_pci, 0x2C, &lim_hi))) return 0;

    UINT16 base16 = (UINT16)(w24 & 0xFFFFU);
    UINT16 lim16  = (UINT16)((w24 >> 16) & 0xFFFFU);
    int is64 = ((base16 & 0xFU) == 0x1U) && ((lim16 & 0xFU) == 0x1U);
    if (out_is64) *out_is64 = is64;

    UINT64 base = (((UINT64)(is64 ? base_hi : 0U)) << 32) | (((UINT64)(base16 & 0xFFF0U)) << 16);
    UINT64 end  = (((UINT64)(is64 ? lim_hi  : 0U)) << 32) | (((UINT64)(lim16  & 0xFFF0U)) << 16) | 0xFFFFFULL;
    if (out_base) *out_base = base;
    if (out_end)  *out_end  = end;
    return (base <= end) ? 1 : 0;
}

static void write_bridge_pref_window(EFI_PCI_IO_PROTOCOL *br_pci, UINT64 win_base, UINT64 win_end_inclusive) {
    /* Disable-first dance: set base > limit so no transient bogus window ever decodes */
    pci_write32(br_pci, 0x28, 0xFFFFFFFFU);
    pci_write32(br_pci, 0x2C, 0x00000000U);
    pci_write32(br_pci, 0x24, 0x0000FFF0U);

    UINT16 base16 = (UINT16)((win_base >> 16) & 0xFFF0U);
    UINT16 lim16  = (UINT16)((win_end_inclusive >> 16) & 0xFFF0U);
    UINT32 w24    = (((UINT32)lim16) << 16) | (UINT32)base16;
    pci_write32(br_pci, 0x24, w24);
    pci_write32(br_pci, 0x28, (UINT32)(win_base >> 32));
    pci_write32(br_pci, 0x2C, (UINT32)(win_end_inclusive >> 32));
}

/* Probe 64-bit BAR size while endpoint MSE is ALREADY disabled by caller */
static int probe_bar64_size_mse_off(EFI_PCI_IO_PROTOCOL *pci, UINT32 off_lo, UINT64 *out_base, UINT64 *out_size, UINT32 *out_orig_lo, UINT32 *out_orig_hi) {
    UINT32 orig_lo = 0, orig_hi = 0;
    UINT32 mask_lo = 0, mask_hi = 0;
    if (EFI_ERROR(pci_read32(pci, off_lo, &orig_lo))) return 0;
    if (EFI_ERROR(pci_read32(pci, off_lo + 4U, &orig_hi))) return 0;
    if ((orig_lo & 0x7U) != 0x4U) {
        return 0; /* Not a 64-bit memory BAR */
    }

    pci_write32(pci, off_lo, 0xFFFFFFFFU);
    pci_write32(pci, off_lo + 4U, 0xFFFFFFFFU);
    pci_read32(pci, off_lo, &mask_lo);
    pci_read32(pci, off_lo + 4U, &mask_hi);
    /* Restore original BAR immediately */
    pci_write32(pci, off_lo, orig_lo);
    pci_write32(pci, off_lo + 4U, orig_hi);

    UINT64 mask64 = (((UINT64)mask_hi) << 32) | ((UINT64)(mask_lo & ~0xFULL));
    if (mask64 == 0ULL || (mask_lo & ~0xFULL) == 0xFFFFFFF0U) {
        return 0;
    }
    /* Lowest set bit of mask64 yields exact power-of-two BAR size even if upper BAR bits < 64 */
    UINT64 sz = mask64 & (~mask64 + 1ULL);
    if (sz < 0x1000ULL || (sz & (sz - 1ULL)) != 0ULL) {
        return 0;
    }

    if (out_base)    *out_base    = (((UINT64)orig_hi) << 32) | ((UINT64)(orig_lo & ~0xFULL));
    if (out_size)    *out_size    = sz;
    if (out_orig_lo) *out_orig_lo = orig_lo;
    if (out_orig_hi) *out_orig_hi = orig_hi;
    return 1;
}

/* Locate PCIe Extended Capability 0x0015 (Physical Resizable BAR) entry for BAR1 via BAR0+0x088000 mirror */
typedef struct {
    int    found_ecap;
    UINT32 ecap_off;
    UINT32 num_entries;
    int    found_bar1;
    UINT32 bar1_cap_off;
    UINT32 bar1_ctl_off;
    UINT32 bar1_cap_val;
    UINT32 bar1_ctl_val;
} REBAR_ECAP_INFO;

static void scan_rebar_ecap(UINT64 bar0, int verbose, REBAR_ECAP_INFO *out) {
    memset(out, 0, sizeof(*out));
    UINT32 off = 0x100U;
    UINT32 guard = 0;

    while (off >= 0x100U && off <= 0xFFCU && guard < 64U) {
        guard++;
        UINT32 hdr = mmio_read32(bar0 + 0x088000ULL + (UINT64)off);
        if (hdr == 0U || hdr == 0xFFFFFFFFU) {
            break;
        }
        UINT32 cap_id  = hdr & 0xFFFFU;
        UINT32 cap_ver = (hdr >> 16) & 0xFU;
        UINT32 nxt     = (hdr >> 20) & 0xFFCU;

        if (verbose) {
            con_puts("  [ecap] cfg ");
            con_hex_0x(off, 3);
            con_puts(" id=");
            con_hex_0x(cap_id, 4);
            con_puts(" v");
            con_dec(cap_ver);
            con_puts(" next=");
            con_hex_0x(nxt, 3);
            if (cap_id == 0x0015U) con_puts(" (Physical Resizable BAR)");
            if (cap_id == 0x0024U) con_puts(" (VF Resizable BAR)");
            con_puts("\n");
        }

        if (cap_id == 0x0015U) {
            out->found_ecap = 1;
            out->ecap_off = off;
            UINT32 ctl0 = mmio_read32(bar0 + 0x088000ULL + (UINT64)off + 8ULL);
            UINT32 nbars = (ctl0 >> 5) & 0x7U;
            if (nbars == 0U || nbars > 6U) nbars = 1U;
            out->num_entries = nbars;

            for (UINT32 e = 0; e < nbars; ++e) {
                UINT32 c_off = off + 4U + e * 8U;
                UINT32 l_off = off + 8U + e * 8U;
                UINT32 c_val = mmio_read32(bar0 + 0x088000ULL + (UINT64)c_off);
                UINT32 l_val = mmio_read32(bar0 + 0x088000ULL + (UINT64)l_off);
                UINT32 bidx  = l_val & 0x7U;
                UINT32 sidx  = (l_val >> 8) & 0x1FU;
                if (verbose) {
                    con_puts("         entry[");
                    con_dec(e);
                    con_puts("] BAR");
                    con_dec(bidx);
                    con_puts(" CAP@");
                    con_hex_0x(c_off, 3);
                    con_puts("=");
                    con_hex_0x(c_val, 8);
                    con_puts(" CTL@");
                    con_hex_0x(l_off, 3);
                    con_puts("=");
                    con_hex_0x(l_val, 8);
                    con_puts(" (cur_idx=");
                    con_dec(sidx);
                    con_puts(" -> ");
                    con_dec(1ULL << sidx);
                    con_puts(" MiB)\n");
                }
                if (bidx == 1U && !out->found_bar1) {
                    out->found_bar1   = 1;
                    out->bar1_cap_off = c_off;
                    out->bar1_ctl_off = l_off;
                    out->bar1_cap_val = c_val;
                    out->bar1_ctl_val = l_val;
                }
            }
        }

        if (nxt == 0U || nxt == off) break;
        off = nxt;
    }

    /* Fallback direct probe at NVIDIA standard XVE offset 0xBB8 if unlinked */
    if (!out->found_ecap) {
        UINT32 hdr_bb8 = mmio_read32(bar0 + 0x088BB8ULL);
        if ((hdr_bb8 & 0xFFFFU) == 0x0015U) {
            out->found_ecap = 1;
            out->ecap_off   = 0xBB8U;
            UINT32 c_val = mmio_read32(bar0 + 0x088BBCULL);
            UINT32 l_val = mmio_read32(bar0 + 0x088BC0ULL);
            out->num_entries = 1U;
            if ((l_val & 0x7U) == 1U) {
                out->found_bar1   = 1;
                out->bar1_cap_off = 0xBBCU;
                out->bar1_ctl_off = 0xBC0U;
                out->bar1_cap_val = c_val;
                out->bar1_ctl_val = l_val;
            }
        }
    }
}

/* Command-line parsing */
typedef enum {
    MODE_16G = 0,
    MODE_AUTO,
    MODE_8G,
    MODE_4G,
    MODE_2G,
    MODE_1G,
    MODE_INSPECT
} RUN_MODE;

static int ascii_icontains(const CHAR16 *opt, UINTN max_chars, const char *needle) {
    if (!opt || !needle || !*needle) return 0;
    for (UINTN i = 0; i < max_chars && opt[i] != 0; ++i) {
        UINTN j = 0;
        while (needle[j] != 0 && (i + j) < max_chars && opt[i + j] != 0) {
            char a = (char)(opt[i + j] & 0xFFU);
            char b = needle[j];
            if (a >= 'A' && a <= 'Z') a = (char)(a - 'A' + 'a');
            if (b >= 'A' && b <= 'Z') b = (char)(b - 'A' + 'a');
            if (a != b) break;
            j++;
        }
        if (needle[j] == 0) {
            /* Ensure token boundary so "16g" doesn't collide with "6g" etc. */
            int left_ok = (i == 0) || (opt[i - 1] <= L' ');
            int right_ok = ((i + j) >= max_chars) || (opt[i + j] <= L' ') || (opt[i + j] == 0);
            if (left_ok && right_ok) return 1;
        }
    }
    return 0;
}

static RUN_MODE parse_mode(EFI_HANDLE ImageHandle) {
    EFI_LOADED_IMAGE_PROTOCOL *li = NULL;
    if (EFI_ERROR(gBS->HandleProtocol(ImageHandle, &gEfiLoadedImageProtocolGuid, (VOID **)&li)) || !li) {
        return MODE_16G;
    }
    if (!li->LoadOptions || li->LoadOptionsSize < 2U) {
        return MODE_16G;
    }
    const CHAR16 *opts = (const CHAR16 *)li->LoadOptions;
    UINTN nchars = li->LoadOptionsSize / sizeof(CHAR16);
    if (ascii_icontains(opts, nchars, "inspect") || ascii_icontains(opts, nchars, "check") || ascii_icontains(opts, nchars, "status")) {
        return MODE_INSPECT;
    }
    if (ascii_icontains(opts, nchars, "auto")) return MODE_AUTO;
    if (ascii_icontains(opts, nchars, "16g") || ascii_icontains(opts, nchars, "16gb") || ascii_icontains(opts, nchars, "16384")) return MODE_16G;
    if (ascii_icontains(opts, nchars, "8g")  || ascii_icontains(opts, nchars, "8gb")  || ascii_icontains(opts, nchars, "8192"))  return MODE_8G;
    if (ascii_icontains(opts, nchars, "4g")  || ascii_icontains(opts, nchars, "4gb"))  return MODE_4G;
    if (ascii_icontains(opts, nchars, "2g")  || ascii_icontains(opts, nchars, "2gb"))  return MODE_2G;
    if (ascii_icontains(opts, nchars, "1g")  || ascii_icontains(opts, nchars, "1gb"))  return MODE_1G;
    return MODE_16G;
}

/* Attempt a single target size_idx (14 = 16 GiB, 13 = 8 GiB, etc.) transactionally */
static EFI_STATUS attempt_rebar_size(
    EFI_PCI_IO_PROTOCOL *gpu_pci,
    UINTN gpu_seg, UINTN gpu_bus, UINTN gpu_dev,
    EFI_PCI_IO_PROTOCOL *br_pci,
    UINTN br_seg, UINTN br_bus, UINTN br_dev, UINTN br_fn,
    UINT64 bar0,
    UINT32 boot0,
    UINT64 orig_bar1_base, UINT64 orig_bar1_size, UINT32 orig_bar1_lo, UINT32 orig_bar1_hi,
    UINT64 orig_bar3_base, UINT64 orig_bar3_size, UINT32 orig_bar3_lo, UINT32 orig_bar3_hi,
    UINT64 orig_br_base,   UINT64 orig_br_end,
    UINT64 search_floor,   UINT64 search_ceil,
    UINT32 target_size_idx
) {
    UINT64 want_bytes = 1ULL << (target_size_idx + 20U);
    UINT64 want_mib   = want_bytes >> 20;
    UINT32 selector   = target_size_idx - 6U; /* 64 MiB << selector: idx 14 (16 GiB) -> sel 8; idx 13 (8 GiB) -> sel 7 */

    con_puts("\n--- Target BAR1 Size: ");
    con_dec(want_mib);
    con_puts(" MiB (");
    con_dec(want_mib >> 10);
    con_puts(" GiB, size_idx=");
    con_dec(target_size_idx);
    con_puts(", XVE selector=");
    con_dec(selector);
    con_puts(") ---\n");

    if (orig_bar1_size == want_bytes && orig_br_base <= orig_bar1_base &&
        (orig_bar3_base + orig_bar3_size - 1ULL) <= orig_br_end) {
        con_puts("[PASS] BAR1 is ALREADY active at ");
        con_dec(want_mib);
        con_puts(" MiB @ ");
        con_hex_0x(orig_bar1_base, 12);
        con_puts("!\n");
        return EFI_SUCCESS;
    }

    /* 1. Find a collision-free want_bytes-aligned window for [BAR1 (want_bytes) + BAR3 (orig_bar3_size)] */
    UINT64 total_need = want_bytes + align_up_u64(orig_bar3_size, 0x100000ULL);
    UINT64 cand1 = 0ULL;
    int found_win = 0;

    /* Pass A: Prefer right above the GPU's existing 64-bit BAR1 (e.g. 0x0064_0000_0000 on this board) */
    UINT64 pref_start = align_up_u64(orig_bar1_base, want_bytes);
    if (pref_start < search_floor) pref_start = align_up_u64(search_floor, want_bytes);
    for (UINT64 c = pref_start; c <= search_ceil && (c + total_need - 1ULL) <= search_ceil && (c + total_need - 1ULL) > c; c += want_bytes) {
        if (window_is_free(c, c + total_need - 1ULL, NULL, NULL, NULL)) {
            cand1 = c;
            found_win = 1;
            break;
        }
    }
    /* Pass B: Fallback scan from search_floor upward (e.g. 0x0044_0000_0000..0x005F_FFFF_FFFF) */
    if (!found_win) {
        for (UINT64 c = align_up_u64(search_floor, want_bytes); c < pref_start && (c + total_need - 1ULL) <= search_ceil; c += want_bytes) {
            if (window_is_free(c, c + total_need - 1ULL, NULL, NULL, NULL)) {
                cand1 = c;
                found_win = 1;
                break;
            }
        }
    }

    if (!found_win) {
        con_puts("[FAIL] No collision-free ");
        con_dec(want_mib >> 10);
        con_puts(" GiB-aligned 64-bit MMIO window found inside [");
        con_hex_0x(search_floor, 12);
        con_puts(" .. ");
        con_hex_0x(search_ceil, 12);
        con_puts("].\n");
        return EFI_OUT_OF_RESOURCES;
    }

    UINT64 cand3   = cand1 + want_bytes;
    UINT64 win_end = align_up_u64(cand3 + orig_bar3_size, 0x100000ULL) - 1ULL;

    con_puts("  Planned Relocation Window (inside Root Complex 64-bit MMIO & CPU ");
    con_hex_0x(search_ceil, 12);
    con_puts(" ceiling):\n");
    con_puts("    Bridge ");
    con_bdf(br_seg, br_bus, br_dev, br_fn);
    con_puts(" PrefWin : ");
    con_hex_0x(cand1, 12);
    con_puts(" .. ");
    con_hex_0x(win_end, 12);
    con_puts("\n    GPU    ");
    con_bdf(gpu_seg, gpu_bus, gpu_dev, 0);
    con_puts(" BAR1    : ");
    con_hex_0x(cand1, 12);
    con_puts(" .. ");
    con_hex_0x(cand1 + want_bytes - 1ULL, 12);
    con_puts(" (");
    con_dec(want_mib);
    con_puts(" MiB)\n    GPU    ");
    con_bdf(gpu_seg, gpu_bus, gpu_dev, 0);
    con_puts(" BAR3    : ");
    con_hex_0x(cand3, 12);
    con_puts(" .. ");
    con_hex_0x(cand3 + orig_bar3_size - 1ULL, 12);
    con_puts(" (");
    con_dec(orig_bar3_size >> 20);
    con_puts(" MiB)\n");

    /* 2. Save original XVE registers & PCI commands before touching anything */
    UINT32 orig_cya2      = mmio_read32(bar0 + 0x088724ULL);
    UINT32 orig_rebar_cfg = mmio_read32(bar0 + 0x088DCCULL);
    UINT32 orig_vsec_hier = mmio_read32(bar0 + 0x088610ULL);
    int    touched_vsec   = 0;

    UINT16 orig_gpu_cmd = 0, orig_br_cmd = 0;
    pci_read16(gpu_pci, 0x04, &orig_gpu_cmd);
    pci_read16(br_pci,  0x04, &orig_br_cmd);

    UINT32 orig_br_w24 = 0, orig_br_w28 = 0, orig_br_w2c = 0;
    pci_read32(br_pci, 0x24, &orig_br_w24);
    pci_read32(br_pci, 0x28, &orig_br_w28);
    pci_read32(br_pci, 0x2C, &orig_br_w2c);

    /* Record pre-relocation BAR1/BAR3 word0 if UEFI CR3 maps orig_bar1_base */
    if (uefi_va_is_mapped(orig_bar1_base) && uefi_va_is_mapped(orig_bar3_base)) {
        UINT32 pre_b1 = mmio_read32(orig_bar1_base);
        UINT32 pre_b3 = mmio_read32(orig_bar3_base);
        con_puts("  Pre-relocation sample: BAR1[0]=");
        con_hex_0x(pre_b1, 8);
        con_puts(" BAR3[0]=");
        con_hex_0x(pre_b3, 8);
        con_puts("\n");
    }

    /* 3. Unlock XVE ReBAR CYA (0x088724 = 0x30) + XVE_REBAR_CFG (0x088DCC = 0x80000000 | selector) */
    UINT32 want_cya2      = 0x00000030U;
    UINT32 want_rebar_cfg = (orig_rebar_cfg & 0x7FFFFFF0U) | 0x80000000U | (selector & 0xFU);
    mmio_write32(bar0 + 0x088724ULL, want_cya2);
    UINT32 post_cya2 = mmio_read32(bar0 + 0x088724ULL);
    mmio_write32(bar0 + 0x088DCCULL, want_rebar_cfg);
    UINT32 post_rebar_cfg = mmio_read32(bar0 + 0x088DCCULL);

    con_puts("  XVE unlock: 0x088724 ");
    con_hex_0x(orig_cya2, 8);
    con_puts(" -> ");
    con_hex_0x(post_cya2, 8);
    con_puts(" | 0x088DCC ");
    con_hex_0x(orig_rebar_cfg, 8);
    con_puts(" -> ");
    con_hex_0x(post_rebar_cfg, 8);
    con_puts("\n");

    REBAR_ECAP_INFO ecap;
    scan_rebar_ecap(bar0, 1, &ecap);

    UINT32 cap_bit_mask = (target_size_idx + 4U < 32U) ? (1U << (target_size_idx + 4U)) : 0U;

    /* If CAP bit for target_size_idx is not yet set, also test 0x088610 FB-size override bits [11:7] */
    if (!ecap.found_bar1 || (cap_bit_mask != 0U && (ecap.bar1_cap_val & cap_bit_mask) == 0U)) {
        UINT32 want_vsec = (orig_vsec_hier & ~0x0F80U) | 0x0800U | ((selector & 0xFU) << 7);
        mmio_write32(bar0 + 0x088610ULL, want_vsec);
        touched_vsec = 1;
        UINT32 post_vsec = mmio_read32(bar0 + 0x088610ULL);
        con_puts("  XVE 0x088610 FB-override fallback: ");
        con_hex_0x(orig_vsec_hier, 8);
        con_puts(" -> ");
        con_hex_0x(post_vsec, 8);
        con_puts("\n");
        scan_rebar_ecap(bar0, 0, &ecap);
    }

    if (!ecap.found_bar1) {
        con_puts("[FAIL] PCIe Extended Capability 0x0015 (BAR1 entry) not found; reverting XVE.\n");
        if (touched_vsec) mmio_write32(bar0 + 0x088610ULL, orig_vsec_hier);
        mmio_write32(bar0 + 0x088DCCULL, orig_rebar_cfg);
        mmio_write32(bar0 + 0x088724ULL, orig_cya2);
        return EFI_UNSUPPORTED;
    }

    UINT32 orig_ctl = ecap.bar1_ctl_val;
    UINT32 want_ctl = (orig_ctl & ~0x1F00U) | ((target_size_idx & 0x1FU) << 8);
    con_puts("  ExtCap 0x0015 BAR1: CAP@");
    con_hex_0x(ecap.bar1_cap_off, 3);
    con_puts("=");
    con_hex_0x(ecap.bar1_cap_val, 8);
    con_puts(" (target_bit=");
    con_dec((ecap.bar1_cap_val & cap_bit_mask) ? 1ULL : 0ULL);
    con_puts(") CTL@");
    con_hex_0x(ecap.bar1_ctl_off, 3);
    con_puts("=");
    con_hex_0x(orig_ctl, 8);
    con_puts(" -> want ");
    con_hex_0x(want_ctl, 8);
    con_puts("\n");

    /* Write ReBAR CTL via XVE BAR0 mirror first while MSE=1 */
    mmio_write32(bar0 + 0x088000ULL + (UINT64)ecap.bar1_ctl_off, want_ctl);
    UINT32 post_ctl = mmio_read32(bar0 + 0x088000ULL + (UINT64)ecap.bar1_ctl_off);
    con_puts("  BAR0 mirror CTL readback: ");
    con_hex_0x(post_ctl, 8);
    con_puts(" (latched_idx=");
    con_dec((post_ctl >> 8) & 0x1FU);
    con_puts(")\n");

    /* 4. Quiesce GPU (MSE=0, BME=0) and Parent Bridge (MSE=0) for BAR resize probe & relocation */
    pci_write16(gpu_pci, 0x04, (UINT16)(orig_gpu_cmd & ~0x0006U));
    pci_write16(br_pci,  0x04, (UINT16)(orig_br_cmd  & ~0x0002U));

    /* If BAR0 mirror didn't latch target_size_idx while MSE=1, also attempt PCIe ECAM write while MSE=0 */
    if (((post_ctl >> 8) & 0x1FU) != target_size_idx) {
        UINT32 ecam_ctl = 0;
        if (!EFI_ERROR(pci_read32(gpu_pci, ecap.bar1_ctl_off, &ecam_ctl)) && ecam_ctl != 0xFFFFFFFFU) {
            pci_write32(gpu_pci, ecap.bar1_ctl_off, want_ctl);
            pci_read32(gpu_pci, ecap.bar1_ctl_off, &ecam_ctl);
            con_puts("  ECAM MSE=0 CTL readback : ");
            con_hex_0x(ecam_ctl, 8);
            con_puts("\n");
            post_ctl = ecam_ctl;
        }
    }

    /* 5. Probe physical BAR1 hardware mask while MSE=0 */
    UINT64 probed_base = 0, probed_size = 0;
    int probe_ok = probe_bar64_size_mse_off(gpu_pci, 0x14, &probed_base, &probed_size, NULL, NULL);
    con_puts("  Hardware BAR1 mask probe: ");
    if (probe_ok) {
        con_dec(probed_size >> 20);
        con_puts(" MiB (want ");
        con_dec(want_mib);
        con_puts(" MiB)\n");
    } else {
        con_puts("probe failed\n");
    }

    if (!probe_ok || probed_size != want_bytes) {
        con_puts("[ROLLBACK] Hardware BAR1 decoder did not resize to requested aperture; restoring stock state...\n");
        pci_write32(gpu_pci, 0x14, orig_bar1_lo);
        pci_write32(gpu_pci, 0x18, orig_bar1_hi);
        pci_write32(gpu_pci, 0x1C, orig_bar3_lo);
        pci_write32(gpu_pci, 0x20, orig_bar3_hi);
        pci_write32(gpu_pci, ecap.bar1_ctl_off, orig_ctl);
        pci_write16(br_pci,  0x04, orig_br_cmd);
        pci_write16(gpu_pci, 0x04, orig_gpu_cmd);
        mmio_write32(bar0 + 0x088000ULL + (UINT64)ecap.bar1_ctl_off, orig_ctl);
        if (touched_vsec) mmio_write32(bar0 + 0x088610ULL, orig_vsec_hier);
        mmio_write32(bar0 + 0x088DCCULL, orig_rebar_cfg);
        mmio_write32(bar0 + 0x088724ULL, orig_cya2);
        return EFI_DEVICE_ERROR;
    }

    /* 6. Reprogram upstream bridge 64-bit prefetchable window and GPU BAR1 + BAR3 */
    write_bridge_pref_window(br_pci, cand1, win_end);

    UINT64 rb_br_base = 0, rb_br_end = 0;
    int rb_br_64 = 0;
    int br_ok = decode_bridge_pref_window(br_pci, &rb_br_base, &rb_br_end, &rb_br_64);

    UINT32 bar1_attr = orig_bar1_lo & 0xFU;
    UINT32 bar3_attr = orig_bar3_lo & 0xFU;
    pci_write32(gpu_pci, 0x14, (UINT32)(cand1 & 0xFFFFFFF0ULL) | bar1_attr);
    pci_write32(gpu_pci, 0x18, (UINT32)(cand1 >> 32));
    pci_write32(gpu_pci, 0x1C, (UINT32)(cand3 & 0xFFFFFFF0ULL) | bar3_attr);
    pci_write32(gpu_pci, 0x20, (UINT32)(cand3 >> 32));

    UINT32 rb1_lo = 0, rb1_hi = 0, rb3_lo = 0, rb3_hi = 0;
    pci_read32(gpu_pci, 0x14, &rb1_lo);
    pci_read32(gpu_pci, 0x18, &rb1_hi);
    pci_read32(gpu_pci, 0x1C, &rb3_lo);
    pci_read32(gpu_pci, 0x20, &rb3_hi);
    UINT64 rb_bar1 = (((UINT64)rb1_hi) << 32) | ((UINT64)(rb1_lo & ~0xFULL));
    UINT64 rb_bar3 = (((UINT64)rb3_hi) << 32) | ((UINT64)(rb3_lo & ~0xFULL));

    /* Clear RW1C Master/Target Abort status bits on Root Port & GPU before re-enabling MSE */
    pci_write16(br_pci,  0x06, 0xF900U);
    pci_write16(br_pci,  0x1E, 0xF900U);
    pci_write16(gpu_pci, 0x06, 0xF900U);

    /* Re-enable Bridge MSE first, then GPU MSE|BME */
    pci_write16(br_pci,  0x04, (UINT16)(orig_br_cmd  | 0x0002U));
    pci_write16(gpu_pci, 0x04, (UINT16)(orig_gpu_cmd | 0x0006U));
    gBS->Stall(2000); /* 2 ms settle */

    /* 7. Witness Verification */
    int witness_ok = 1;
    if (!br_ok || !rb_br_64 || rb_br_base != cand1 || rb_br_end != win_end) {
        con_puts("  [ERR] Bridge prefetchable window readback mismatch: ");
        con_hex_0x(rb_br_base, 12);
        con_puts(" .. ");
        con_hex_0x(rb_br_end, 12);
        con_puts("\n");
        witness_ok = 0;
    }
    if (rb_bar1 != cand1 || rb_bar3 != cand3) {
        con_puts("  [ERR] GPU BAR1/BAR3 config readback mismatch: BAR1=");
        con_hex_0x(rb_bar1, 12);
        con_puts(" BAR3=");
        con_hex_0x(rb_bar3, 12);
        con_puts("\n");
        witness_ok = 0;
    }

    UINT32 post_boot0 = mmio_read32(bar0 + 0x000000ULL);
    UINT32 post_devid = mmio_read32(bar0 + 0x088000ULL);
    if (post_boot0 != boot0 || (post_devid & 0xFFFFU) != 0x10DEU) {
        con_puts("  [ERR] BAR0 witness mismatch after relocation: BOOT0=");
        con_hex_0x(post_boot0, 8);
        con_puts(" DEVID=");
        con_hex_0x(post_devid, 8);
        con_puts("\n");
        witness_ok = 0;
    }

    /* High-offset BAR1 & BAR3 PCIe Transaction Layer Master-Abort check */
    UINT64 off_high1 = 0x10000000ULL;           /* +256 MiB (first byte beyond stock 256 MiB BAR1!) */
    UINT64 off_high2 = want_bytes >> 1;         /* +8 GiB (for 16 GiB BAR1, inside 10 GB VRAM!) */
    if (uefi_va_is_mapped(cand1) && uefi_va_is_mapped(cand1 + off_high1) &&
        uefi_va_is_mapped(cand1 + off_high2) && uefi_va_is_mapped(cand3)) {
        pci_write16(br_pci, 0x06, 0xF900U);
        pci_write16(br_pci, 0x1E, 0xF900U);

        UINT32 w_b1_0  = mmio_read32(cand1);
        UINT32 w_b1_256= mmio_read32(cand1 + off_high1);
        UINT32 w_b1_hi = mmio_read32(cand1 + off_high2);
        UINT32 w_b3_0  = mmio_read32(cand3);

        UINT16 rp_pri_sts = 0, rp_sec_sts = 0;
        pci_read16(br_pci, 0x06, &rp_pri_sts);
        pci_read16(br_pci, 0x1E, &rp_sec_sts);

        con_puts("  MMIO Witness: BAR1[+0]=");
        con_hex_0x(w_b1_0, 8);
        con_puts(" BAR1[+256M]=");
        con_hex_0x(w_b1_256, 8);
        con_puts(" BAR1[+");
        con_dec(off_high2 >> 20);
        con_puts("M]=");
        con_hex_0x(w_b1_hi, 8);
        con_puts(" BAR3[+0]=");
        con_hex_0x(w_b3_0, 8);
        con_puts("\n  RootPort PCIe Status: PriSts=");
        con_hex_0x(rp_pri_sts, 4);
        con_puts(" SecSts=");
        con_hex_0x(rp_sec_sts, 4);
        con_puts(((rp_sec_sts & 0x2000U) == 0U) ? " (0 Master-Abort -> TLP CLAIMED BY GPU!)\n"
                                                : " (MASTER ABORT DETECTED!)\n");

        if ((rp_sec_sts & 0x2000U) != 0U) {
            witness_ok = 0;
        }
    } else {
        con_puts("  [Note] UEFI CR3 identity page table does not cover ");
        con_hex_0x(cand1, 12);
        con_puts("; skipping UEFI CPU MMIO read (Windows maps BAR1 via MmMapIoSpace).\n");
    }

    if (!witness_ok) {
        con_puts("[ROLLBACK] Witness check failed! Restoring 100% of original bridge, BARs, and XVE...\n");
        pci_write16(gpu_pci, 0x04, (UINT16)(orig_gpu_cmd & ~0x0006U));
        pci_write16(br_pci,  0x04, (UINT16)(orig_br_cmd  & ~0x0002U));

        pci_write32(br_pci, 0x28, 0xFFFFFFFFU);
        pci_write32(br_pci, 0x2C, 0x00000000U);
        pci_write32(br_pci, 0x24, 0x0000FFF0U);
        pci_write32(br_pci, 0x24, orig_br_w24);
        pci_write32(br_pci, 0x28, orig_br_w28);
        pci_write32(br_pci, 0x2C, orig_br_w2c);

        pci_write32(gpu_pci, ecap.bar1_ctl_off, orig_ctl);
        pci_write32(gpu_pci, 0x14, orig_bar1_lo);
        pci_write32(gpu_pci, 0x18, orig_bar1_hi);
        pci_write32(gpu_pci, 0x1C, orig_bar3_lo);
        pci_write32(gpu_pci, 0x20, orig_bar3_hi);

        pci_write16(br_pci,  0x04, orig_br_cmd);
        pci_write16(gpu_pci, 0x04, orig_gpu_cmd);

        mmio_write32(bar0 + 0x088000ULL + (UINT64)ecap.bar1_ctl_off, orig_ctl);
        if (touched_vsec) mmio_write32(bar0 + 0x088610ULL, orig_vsec_hier);
        mmio_write32(bar0 + 0x088DCCULL, orig_rebar_cfg);
        mmio_write32(bar0 + 0x088724ULL, orig_cya2);

        con_puts("  Rollback complete: BOOT0=");
        con_hex_0x(mmio_read32(bar0), 8);
        con_puts("\n");
        return EFI_DEVICE_ERROR;
    }

    UINT16 lnk_sts = 0;
    pci_read16(gpu_pci, 0x88U + 2U, &lnk_sts); /* XVE PCIe LnkSta @ 0x8A */
    con_puts("\n==========================================================================\n");
    con_puts("  [SUCCESS] CMP 90HX FULL RESIZABLE BAR ACTIVE!\n");
    con_puts("    BAR1 Aperture : ");
    con_dec(want_mib);
    con_puts(" MiB (");
    con_dec(want_mib >> 10);
    con_puts(" GiB) @ ");
    con_hex_0x(cand1, 12);
    con_puts("\n    BAR3 Aperture : ");
    con_dec(orig_bar3_size >> 20);
    con_puts(" MiB @ ");
    con_hex_0x(cand3, 12);
    con_puts("\n    PCIe Link     : LnkSta=");
    con_hex_0x(lnk_sts, 4);
    con_puts(" (Gen");
    con_dec(lnk_sts & 0xFU);
    con_puts(" x");
    con_dec((lnk_sts >> 4) & 0x3FU);
    con_puts(") | RT Cores SM_TTU=");
    con_dec((mmio_read32(bar0 + 0x823808ULL) >> 24) & 1U);
    con_puts(" (eff=");
    con_dec((mmio_read32(bar0 + 0x823814ULL) >> 8) & 1U);
    con_puts(")\n==========================================================================\n");
    return EFI_SUCCESS;
}

EFI_STATUS EFIAPI efi_main(EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE *SystemTable) {
    gST = SystemTable;
    gBS = SystemTable ? SystemTable->BootServices : NULL;
    if (!gST || !gBS || !g_efi_reloc_anchor) return EFI_INVALID_PARAMETER;

    RUN_MODE mode = parse_mode(ImageHandle);

    con_puts("\n==========================================================================\n");
    con_puts("  NvReBar90HX v1.0 - CMP 90HX (GA102) 64-Bit Resizable BAR Relocator\n");
    con_puts("==========================================================================\n");

    UINT32 phys_bits = query_cpu_phys_bits();
    UINT64 cpu_max_phys = (phys_bits >= 64U) ? 0xFFFFFFFFFFFFFFFFULL : ((1ULL << phys_bits) - 1ULL);
    con_puts("CPU Physical Address Width : ");
    con_dec(phys_bits);
    con_puts(" bits (max=");
    con_hex_0x(cpu_max_phys, 12);
    con_puts(")\n");

    /* 1. Enumerate all PCI handles to find target GPU, parent bridge, and all other 64-bit PCI resources */
    EFI_HANDLE *handles = NULL;
    UINTN handle_count = 0;
    EFI_STATUS st = gBS->LocateHandleBuffer(ByProtocol, &gEfiPciIoProtocolGuid, NULL, &handle_count, &handles);
    if (EFI_ERROR(st) || !handles || handle_count == 0) {
        con_puts("[ERROR] LocateHandleBuffer(PciIo) failed.\n");
        return EFI_NOT_FOUND;
    }

    EFI_PCI_IO_PROTOCOL *gpu_pci = NULL;
    UINTN gpu_seg = 0, gpu_bus = 0, gpu_dev = 0;
    UINT16 gpu_vid = 0, gpu_did = 0;

    /* Pass 1: Locate target NVIDIA CMP 90HX (10de:220d) or primary NVIDIA GA10x/TU10x GPU */
    for (UINTN i = 0; i < handle_count; ++i) {
        EFI_PCI_IO_PROTOCOL *pci = NULL;
        if (EFI_ERROR(gBS->HandleProtocol(handles[i], &gEfiPciIoProtocolGuid, (VOID **)&pci)) || !pci) continue;
        UINTN seg = 0, bus = 0, dev = 0, fn = 0;
        if (EFI_ERROR(pci->GetLocation(pci, &seg, &bus, &dev, &fn))) continue;
        if (fn != 0) continue;

        UINT32 id_reg = 0, cls_reg = 0;
        if (EFI_ERROR(pci_read32(pci, 0x00, &id_reg))) continue;
        if (EFI_ERROR(pci_read32(pci, 0x08, &cls_reg))) continue;
        UINT16 vid = (UINT16)(id_reg & 0xFFFFU);
        UINT16 did = (UINT16)((id_reg >> 16) & 0xFFFFU);
        UINT8  base_cls = (UINT8)((cls_reg >> 24) & 0xFFU);

        if (vid == 0x10DEU && base_cls == 0x03U) {
            if (!gpu_pci || did == 0x220DU) {
                gpu_pci = pci;
                gpu_seg = seg;
                gpu_bus = bus;
                gpu_dev = dev;
                gpu_vid = vid;
                gpu_did = did;
                if (did == 0x220DU) break;
            }
        }
    }

    if (!gpu_pci) {
        con_puts("[ERROR] No NVIDIA display/3D GPU (10de:220d) found on PCI bus.\n");
        gBS->FreePool(handles);
        return EFI_NOT_FOUND;
    }

    /* Pass 2: Locate immediate upstream bridge (SecondaryBus == gpu_bus) & collect all other 64-bit PCI ranges */
    EFI_PCI_IO_PROTOCOL *br_pci = NULL;
    UINTN br_seg = 0, br_bus = 0, br_dev = 0, br_fn = 0;
    UINT64 observed_64_min = 0xFFFFFFFFFFFFFFFFULL;
    UINT64 observed_64_max = 0ULL;
    int sibling_pref_conflict = 0;

    g_interval_count = 0;

    for (UINTN i = 0; i < handle_count; ++i) {
        EFI_PCI_IO_PROTOCOL *pci = NULL;
        if (EFI_ERROR(gBS->HandleProtocol(handles[i], &gEfiPciIoProtocolGuid, (VOID **)&pci)) || !pci) continue;
        UINTN seg = 0, bus = 0, dev = 0, fn = 0;
        if (EFI_ERROR(pci->GetLocation(pci, &seg, &bus, &dev, &fn))) continue;

        UINT8 hdr_type = 0;
        if (EFI_ERROR(pci_read8(pci, 0x0E, &hdr_type))) continue;
        UINT8 layout = hdr_type & 0x7FU;

        if (layout == 0x01U) {
            /* Type-1 PCI-to-PCI bridge */
            UINT32 bus_reg = 0;
            if (EFI_ERROR(pci_read32(pci, 0x18, &bus_reg))) continue;
            UINT8 sec_bus = (UINT8)((bus_reg >> 8) & 0xFFU);
            UINT8 sub_bus = (UINT8)((bus_reg >> 16) & 0xFFU);

            if (seg == gpu_seg && sec_bus == gpu_bus) {
                br_pci = pci;
                br_seg = seg;
                br_bus = bus;
                br_dev = dev;
                br_fn  = fn;
                /* Do NOT add our own target bridge's current prefetchable window to blocked intervals */
                UINT64 wb = 0, we = 0;
                if (decode_bridge_pref_window(pci, &wb, &we, NULL) && wb >= 0x100000000ULL) {
                    if (wb < observed_64_min) observed_64_min = wb;
                    if (we > observed_64_max) observed_64_max = we;
                }
            } else {
                /* Another bridge: reserve its prefetchable window if active above 4G */
                UINT64 wb = 0, we = 0;
                if (decode_bridge_pref_window(pci, &wb, &we, NULL) && wb >= 0x100000000ULL) {
                    add_interval(wb, we, "other-pci-bridge-pref");
                    if (wb < observed_64_min) observed_64_min = wb;
                    if (we > observed_64_max) observed_64_max = we;
                    /* Caution: if gpu_bus is behind an intermediate switch (sec < gpu_bus <= sub), reject for safety */
                    if (seg == gpu_seg && sec_bus < gpu_bus && gpu_bus <= sub_bus) {
                        con_puts("[WARN] Multi-level PCIe switch detected above GPU; ancestor bridge ");
                        con_bdf(seg, bus, dev, fn);
                        con_puts(" would also require widening.\n");
                    }
                }
            }
        } else if (layout == 0x00U) {
            /* Type-0 Endpoint: inspect BAR0..BAR5 READ-ONLY (never touch live console iGPU or USB xHCI!) */
            if (seg == gpu_seg && bus == gpu_bus && dev == gpu_dev && fn == 0) {
                continue; /* Target GPU handled separately */
            }
            for (UINT32 boff = 0x10U; boff <= 0x24U; boff += 4U) {
                UINT32 blo = 0, bhi = 0;
                if (EFI_ERROR(pci_read32(pci, boff, &blo))) break;
                if ((blo & 0x1U) != 0U) continue; /* I/O BAR */
                UINT32 btype = (blo >> 1) & 0x3U;
                if (btype == 0x2U && boff <= 0x20U) {
                    if (EFI_ERROR(pci_read32(pci, boff + 4U, &bhi))) break;
                    UINT64 base64 = (((UINT64)bhi) << 32) | ((UINT64)(blo & ~0xFULL));
                    boff += 4U;
                    if (base64 >= 0x100000000ULL) {
                        /* PCI BAR bases are naturally aligned to >= BAR size; cap guard at 4 GiB for non-GPU root BARs */
                        UINT64 nat_align = base64 & (~base64 + 1ULL);
                        UINT64 guard_sz  = (nat_align > 0x100000000ULL) ? 0x100000000ULL : nat_align;
                        UINT64 end64     = base64 + guard_sz - 1ULL;
                        if (end64 > cpu_max_phys) end64 = cpu_max_phys;
                        add_interval(base64, end64, "other-pci-ep-bar64");
                        if (base64 < observed_64_min) observed_64_min = base64;
                        if (end64  > observed_64_max) observed_64_max = end64;
                    }
                    if (seg == gpu_seg && bus == gpu_bus && (blo & 0x8U) != 0U && base64 != 0ULL) {
                        sibling_pref_conflict = 1;
                    }
                }
            }
        }
    }

    gBS->FreePool(handles);

    if (!br_pci) {
        con_puts("[ERROR] Immediate upstream PCI-to-PCI bridge for GPU not found.\n");
        return EFI_NOT_FOUND;
    }
    if (sibling_pref_conflict) {
        con_puts("[ERROR] Sibling function on GPU bus uses a prefetchable 64-bit BAR; refusing bridge move.\n");
        return EFI_UNSUPPORTED;
    }

    /* 2. Add all above-4G UEFI Memory Map descriptors to blocked intervals */
    UINTN mmap_sz = 0, map_key = 0, desc_sz = 0;
    UINT32 desc_ver = 0;
    st = gBS->GetMemoryMap(&mmap_sz, NULL, &map_key, &desc_sz, &desc_ver);
    if (st == EFI_BUFFER_TOO_SMALL && mmap_sz > 0) {
        mmap_sz += 4096U;
        EFI_MEMORY_DESCRIPTOR *mmap = NULL;
        if (!EFI_ERROR(gBS->AllocatePool(4 /* EfiBootServicesData */, mmap_sz, (VOID **)&mmap)) && mmap) {
            if (!EFI_ERROR(gBS->GetMemoryMap(&mmap_sz, mmap, &map_key, &desc_sz, &desc_ver)) && desc_sz >= sizeof(EFI_MEMORY_DESCRIPTOR)) {
                UINTN cnt = mmap_sz / desc_sz;
                for (UINTN i = 0; i < cnt; ++i) {
                    const EFI_MEMORY_DESCRIPTOR *d = (const EFI_MEMORY_DESCRIPTOR *)((const UINT8 *)mmap + i * desc_sz);
                    if (d->NumberOfPages == 0) continue;
                    UINT64 s64 = d->PhysicalStart;
                    UINT64 e64 = s64 + (d->NumberOfPages << 12) - 1ULL;
                    if (e64 >= 0x100000000ULL && e64 >= s64) {
                        /* Note: exclude our target GPU's current bridge window if firmware listed it */
                        UINT64 cur_br_b = 0, cur_br_e = 0;
                        if (decode_bridge_pref_window(br_pci, &cur_br_b, &cur_br_e, NULL) &&
                            s64 >= cur_br_b && e64 <= cur_br_e) {
                            continue;
                        }
                        add_interval(s64, e64, "efi-memmap");
                    }
                }
            }
            gBS->FreePool(mmap);
        }
    }

    /* 3. Read GPU BAR0/BAR1/BAR3 and verify BAR0 identity */
    UINT16 gpu_cmd = 0, br_cmd = 0;
    pci_read16(gpu_pci, 0x04, &gpu_cmd);
    pci_read16(br_pci,  0x04, &br_cmd);

    UINT32 b0_lo = 0;
    pci_read32(gpu_pci, 0x10, &b0_lo);
    UINT64 bar0 = (UINT64)(b0_lo & ~0xFU);
    if ((b0_lo & 0x1U) != 0U || bar0 == 0ULL || (gpu_cmd & 0x0002U) == 0U) {
        con_puts("[ERROR] GPU BAR0 is not active/enabled.\n");
        return EFI_DEVICE_ERROR;
    }

    UINT32 boot0 = mmio_read32(bar0 + 0x000000ULL);
    if (boot0 == 0U || boot0 == 0xFFFFFFFFU) {
        con_puts("[ERROR] Invalid PMC_BOOT_0 read from BAR0.\n");
        return EFI_DEVICE_ERROR;
    }

    UINT64 orig_br_base = 0, orig_br_end = 0;
    int orig_br_is64 = 0;
    if (!decode_bridge_pref_window(br_pci, &orig_br_base, &orig_br_end, &orig_br_is64) || !orig_br_is64) {
        con_puts("[ERROR] Upstream bridge does not have an active 64-bit prefetchable window.\n");
        return EFI_UNSUPPORTED;
    }

    /* Read current BAR1 & BAR3 bases (probe exact sizes only if non-inspect, or probe safely while MSE=0) */
    UINT32 orig_b1_lo = 0, orig_b1_hi = 0, orig_b3_lo = 0, orig_b3_hi = 0;
    pci_read32(gpu_pci, 0x14, &orig_b1_lo);
    pci_read32(gpu_pci, 0x18, &orig_b1_hi);
    pci_read32(gpu_pci, 0x1C, &orig_b3_lo);
    pci_read32(gpu_pci, 0x20, &orig_b3_hi);
    UINT64 orig_bar1_base = (((UINT64)orig_b1_hi) << 32) | ((UINT64)(orig_b1_lo & ~0xFULL));
    UINT64 orig_bar3_base = (((UINT64)orig_b3_hi) << 32) | ((UINT64)(orig_b3_lo & ~0xFULL));

    /* Determine current BAR1 & BAR3 sizes: in inspect mode avoid any PCI writes by reading ExtCap 0x0015 CTL & bridge span */
    UINT64 orig_bar1_size = 0x10000000ULL; /* default 256 MiB */
    UINT64 orig_bar3_size = 0x02000000ULL; /* default 32 MiB */

    con_puts("Target GPU      : ");
    con_bdf(gpu_seg, gpu_bus, gpu_dev, 0);
    con_puts(" ");
    con_hex(gpu_vid, 4);
    con_puts(":");
    con_hex(gpu_did, 4);
    con_puts(" | BOOT0=");
    con_hex_0x(boot0, 8);
    con_puts(" | BAR0=");
    con_hex_0x(bar0, 8);
    con_puts("\nUpstream Bridge : ");
    con_bdf(br_seg, br_bus, br_dev, br_fn);
    con_puts(" | PrefWin=");
    con_hex_0x(orig_br_base, 12);
    con_puts(" .. ");
    con_hex_0x(orig_br_end, 12);
    con_puts("\n");

    /* Read XVE PLMs and ReBAR gates */
    UINT32 plm_xve_b  = mmio_read32(bar0 + 0x088AB4ULL);
    UINT32 plm_other  = mmio_read32(bar0 + 0x088FE8ULL);
    UINT32 plm_cya    = mmio_read32(bar0 + 0x088FECULL);
    UINT32 plm_noncya = mmio_read32(bar0 + 0x088FF0ULL);
    UINT32 reg_cya2   = mmio_read32(bar0 + 0x088724ULL);
    UINT32 reg_rcfg   = mmio_read32(bar0 + 0x088DCCULL);
    UINT32 reg_vhier  = mmio_read32(bar0 + 0x088610ULL);
    UINT32 reg_quadro = mmio_read32(bar0 + 0x823808ULL);

    con_puts("XVE PLMs        : 0x88AB4=");
    con_hex_0x(plm_xve_b, 8);
    con_puts(" 0x88FE8=");
    con_hex_0x(plm_other, 8);
    con_puts(" 0x88FEC=");
    con_hex_0x(plm_cya, 8);
    con_puts(" 0x88FF0=");
    con_hex_0x(plm_noncya, 8);
    con_puts("\nXVE ReBAR State : 0x88724(CYA2)=");
    con_hex_0x(reg_cya2, 8);
    con_puts(" 0x88DCC(CFG)=");
    con_hex_0x(reg_rcfg, 8);
    con_puts(" 0x88610(HIER)=");
    con_hex_0x(reg_vhier, 8);
    con_puts("\nQuadro/RT State : 0x823808=");
    con_hex_0x(reg_quadro, 8);
    con_puts(" (SM_TTU=");
    con_dec((reg_quadro >> 24) & 1U);
    con_puts(")\n");

    REBAR_ECAP_INFO pre_ecap;
    scan_rebar_ecap(bar0, 1, &pre_ecap);
    if (pre_ecap.found_bar1) {
        UINT32 cur_idx = (pre_ecap.bar1_ctl_val >> 8) & 0x1FU;
        orig_bar1_size = 1ULL << (cur_idx + 20U);
    }

    /* Compute safe 64-bit Root Complex search window: [pci64_floor .. cpu_max_phys] */
    UINT64 search_floor = (observed_64_min < 0xFFFFFFFFFFFFFFFFULL)
        ? (observed_64_min & ~0x0003FFFFFFFFULL) /* round down to 16 GiB boundary (e.g. 0x0040_0000_0000) */
        : 0x004000000000ULL;
    if (search_floor < 0x000400000000ULL) search_floor = 0x000400000000ULL;
    UINT64 search_ceil = cpu_max_phys;

    con_puts("64-Bit Search   : [");
    con_hex_0x(search_floor, 12);
    con_puts(" .. ");
    con_hex_0x(search_ceil, 12);
    con_puts("] | Blocked intervals=");
    con_dec(g_interval_count);
    con_puts("\n");

    if (mode == MODE_INSPECT) {
        for (UINTN i = 0; i < g_interval_count; ++i) {
            con_puts("  [busy] ");
            con_hex_0x(g_intervals[i].start, 12);
            con_puts(" .. ");
            con_hex_0x(g_intervals[i].end_inclusive, 12);
            con_puts(" (");
            con_puts(g_intervals[i].tag);
            con_puts(")\n");
        }
        UINT64 test_need = (1ULL << 34) + 0x2000000ULL;
        for (UINT64 c = align_up_u64(orig_bar1_base, 1ULL << 34); c <= search_ceil && (c + test_need - 1ULL) <= search_ceil; c += (1ULL << 34)) {
            if (window_is_free(c, c + test_need - 1ULL, NULL, NULL, NULL)) {
                con_puts("Inspect Result  : 16 GiB candidate window READY @ ");
                con_hex_0x(c, 12);
                con_puts(" .. ");
                con_hex_0x(c + test_need - 1ULL, 12);
                con_puts(" (0 writes performed).\n");
                break;
            }
        }
        return EFI_SUCCESS;
    }

    /* Check that NVPermOpenPLM.efi has opened XVE PLMs */
    if (((plm_xve_b & 0x10U) == 0U) || ((plm_other & 0x10U) == 0U) || ((plm_cya & 0x10U) == 0U)) {
        con_puts("\n[ABORT] XVE PLMs (0x088AB4 / 0x088FE8 / 0x088FEC) are still CLOSED to L0!\n");
        con_puts("        Run `NVPermOpenPLM.efi pcie-gen2` first (or use `rebar16` script).\n");
        return EFI_ACCESS_DENIED;
    }

    /* Probe exact stock BAR1 & BAR3 hardware masks before relocation */
    pci_write16(gpu_pci, 0x04, (UINT16)(gpu_cmd & ~0x0006U));
    pci_write16(br_pci,  0x04, (UINT16)(br_cmd  & ~0x0002U));
    int ok1 = probe_bar64_size_mse_off(gpu_pci, 0x14, &orig_bar1_base, &orig_bar1_size, &orig_b1_lo, &orig_b1_hi);
    int ok3 = probe_bar64_size_mse_off(gpu_pci, 0x1C, &orig_bar3_base, &orig_bar3_size, &orig_b3_lo, &orig_b3_hi);
    pci_write16(br_pci,  0x04, br_cmd);
    pci_write16(gpu_pci, 0x04, gpu_cmd);

    if (!ok1 || !ok3) {
        con_puts("[ERROR] Failed to probe stock 64-bit BAR1/BAR3 masks on GPU.\n");
        return EFI_DEVICE_ERROR;
    }

    con_puts("Current GPU BARs: BAR1=");
    con_hex_0x(orig_bar1_base, 12);
    con_puts(" (");
    con_dec(orig_bar1_size >> 20);
    con_puts(" MiB) | BAR3=");
    con_hex_0x(orig_bar3_base, 12);
    con_puts(" (");
    con_dec(orig_bar3_size >> 20);
    con_puts(" MiB)\n");

    if (mode == MODE_AUTO) {
        static const UINT32 ladder[] = { 14U, 13U, 12U }; /* 16 GiB -> 8 GiB -> 4 GiB */
        for (UINTN k = 0; k < 3U; ++k) {
            st = attempt_rebar_size(
                gpu_pci, gpu_seg, gpu_bus, gpu_dev,
                br_pci, br_seg, br_bus, br_dev, br_fn,
                bar0, boot0,
                orig_bar1_base, orig_bar1_size, orig_b1_lo, orig_b1_hi,
                orig_bar3_base, orig_bar3_size, orig_b3_lo, orig_b3_hi,
                orig_br_base, orig_br_end,
                search_floor, search_ceil,
                ladder[k]
            );
            if (!EFI_ERROR(st)) return EFI_SUCCESS;
        }
        return st;
    }

    UINT32 target_idx = 14U; /* 16 GiB default for 10 GB CMP 90HX */
    if (mode == MODE_8G) target_idx = 13U;
    if (mode == MODE_4G) target_idx = 12U;
    if (mode == MODE_2G) target_idx = 11U;
    if (mode == MODE_1G) target_idx = 10U;

    return attempt_rebar_size(
        gpu_pci, gpu_seg, gpu_bus, gpu_dev,
        br_pci, br_seg, br_bus, br_dev, br_fn,
        bar0, boot0,
        orig_bar1_base, orig_bar1_size, orig_b1_lo, orig_b1_hi,
        orig_bar3_base, orig_bar3_size, orig_b3_lo, orig_b3_hi,
        orig_br_base, orig_br_end,
        search_floor, search_ceil,
        target_idx
    );
}
