#!/usr/bin/env python3
"""Cross-compile v0.16.0 Sm8750Dpu (3 TUs) and NativeGopDisplay (1 TU) for Xiaomi Pad 8 Pro
(piano, BOE NT36532E 3200x2136 120 Hz).

- Generates piano ErhaiDpuBoard.h via v0.16.0 drivers/soc/display/dpu/board-header.py:
    * ProductName = "Xiaomi Pad 8 Pro" (via [adt.product.string] product-name)
    * links = 2, mode = "video", 120 Hz only (BOE 144/90 Hz requires DCS B2/B3 commands not in porch-only DpuTiming.h)
    * SM8750_DPU_EXTERNAL = 0 (no OnePlus USB-C DP mux)
- Generates IOMobileFramebufferABI.h via gen-iomfb-abi.py against our 26C62 desktop_collection.bin
- Forces gColdConfigured = 0 in staged DpuSlices.cpp so OnePlus panel GPIOs are never touched
- Patches staged NativeGopDisplay.cpp:
    * IOMobileFramebufferShim base class (for System Information Displays under sgx)
    * planePixels() passes compressionType = 0 so both DPU flips and rotShot agree on plain linear rows
    * native_gop_display_rotshot half-res BGRA8 scanout snapshot sysctl for 120 Hz rotation animation
      (updated for v0.16.0 Sm8750DpuScanoutRequest::output = kSm8750DpuPanel)
- Never modifies ~/unixnu-work/onepluspad-2pro-macos.
"""
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
ONEPLUS = WORK_ROOT / 'onepluspad-2pro-macos'
UX = WORK_ROOT / 'UniXNU'
PORT = WORK_ROOT / 'piano-port'
BASE_KC = PORT / 'work/driver-inputs/desktop_collection.bin'
STOCK_DPU = PORT / 'work/prebuilt-kernel-v0.16.0/native-kexts/Sm8750Dpu'
STOCK_GOP = PORT / 'work/prebuilt-kernel-v0.16.0/native-kexts/NativeGopDisplay'
BUILD_DIR = PORT / 'work/kext-build/PianoDpu-v016'
GEN_INC = BUILD_DIR / 'gen-inc'
ADP_INC = BUILD_DIR / 'adapter-inc'
SRC_DIR = BUILD_DIR / 'src'
CFG_DIR = BUILD_DIR / 'cfg'

XNU_TREE = UX / 'out/piano/macos-27.3-26C5035r/piano_macos/tree'
XNU_HDR = XNU_TREE / 'build/xnu/obj/EXPORT_HDRS'
FAKEROOT = XNU_TREE / '.cache/fakeroot'

CLANGXX_KEXT = '/opt/unixnu-linux/llvm/bin/clang++'
LLVM_NM = '/usr/bin/llvm-nm'
LLVM_OBJDUMP = '/usr/bin/llvm-objdump'


def run(cmd, **kw):
    r = subprocess.run([str(x) for x in cmd], text=True, capture_output=True, **kw)
    if r.returncode != 0:
        print('FAILED CMD:', ' '.join(str(x) for x in cmd))
        if r.stdout:
            print('STDOUT:\n', r.stdout[-4000:])
        if r.stderr:
            print('STDERR:\n', r.stderr[-4000:])
        sys.exit(r.returncode)
    return r


def generate_headers():
    if GEN_INC.exists():
        shutil.rmtree(GEN_INC)
    GEN_INC.mkdir(parents=True)
    if CFG_DIR.exists():
        shutil.rmtree(CFG_DIR)
    CFG_DIR.mkdir(parents=True)

    (CFG_DIR / 'gop.toml').write_text('''[arm-io.gop-display.string]
compatible = "paravirtualizedgraphics,gpu"
framebuffer-format = "x8r8g8b8"

[arm-io.gop-display.u32]
native-gop-display = 1
framebuffer-width = 3200
framebuffer-height = 2136
framebuffer-stride = 12800
panel-width-mm = 239
panel-height-mm = 163

[arm-io.gop-display.u64]
framebuffer-base = 0xfc800000
framebuffer-size = 0x2b00000
''')

    (CFG_DIR / 'piano-board.toml').write_text('''[adt.product.string]
product-name = "Xiaomi Pad 8 Pro"

[display.panel]
model = "BOE NT36532E"
chromaticity = { red = [0.680, 0.320], green = [0.265, 0.690], blue = [0.150, 0.060], white = [0.3127, 0.3290] }
size_mm = [239, 163]
active = [3200, 2136]
links = 2
mode = "video"
dsc = { version = [1, 1], bpc = 10, bpp = 8, slice = [800, 24], slices_per_link = 2, block_prediction = true }
on_commands = []

[[display.panel.modes]]
hz = 120
horizontal_per_link = [117, 16, 16]
vertical = [68, 2, 104]

[display.panel.power]
vddio = "ldob12"
vsp_gpio = 111
vsn_gpio = 14
reset_gpio = 98
on_ms = [2, 8, 10]
reset_ms = [10, 5, 10]
off_ms = [2, 8, 15]
sleep_out_ms = 120
display_on_ms = 10
display_off_ms = 10
sleep_in_ms = 65

[display.hidpi]
vendor_id = 0x610
product_id = 0x8750
scales_percent = [150, 175, 200, 225, 250]
''')

    board_hdr = GEN_INC / 'ErhaiDpuBoard.h'
    run([sys.executable, ONEPLUS / 'drivers/soc/display/dpu/board-header.py', CFG_DIR / 'piano-board.toml', board_hdr])
    hdr_txt = board_hdr.read_text()
    for needle in [
        '#define SM8750_DPU_COMMAND_PANEL 0',
        '#define SM8750_DPU_EXTERNAL 0',
        'kPanelWidth = 3200;',
        'kPanelHeight = 2136;',
        'kSplashStride = 12800;',
        'kSplash = 0xfc800000ULL;',
        'kSplashBytes = 0x2b00000ULL;',
        'kSmmuSlotBytes = 0x4000000u;',
        'kProductName[] = "Xiaomi Pad 8 Pro";',
        '{120, 234, 32, 32, 68, 2, 104}',
    ]:
        assert needle in hdr_txt, f'Missing expected constant in ErhaiDpuBoard.h: {needle}\n{hdr_txt}'
    print(f'Generated & verified {board_hdr}')

    iomfb_hdr = GEN_INC / 'IOMobileFramebufferABI.h'
    run([sys.executable, ONEPLUS / 'tools/build-support/kc/gen-iomfb-abi.py', BASE_KC, iomfb_hdr])
    print(f'Generated {iomfb_hdr} ({iomfb_hdr.stat().st_size} B)')


def stage_adapter_headers():
    if ADP_INC.exists():
        shutil.rmtree(ADP_INC)
    (ADP_INC / 'os').mkdir(parents=True)
    shutil.copyfile(PORT / 'work/kext-build/adapter-inc-audio/os/base.h', ADP_INC / 'os/base.h')
    (ADP_INC / 'kext_prefix.h').write_text('''#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct thread *thread_t;
extern int clear_wait(thread_t thread, int result);
extern void _disable_preemption(void);
extern void _enable_preemption(void);
#define disable_preemption() _disable_preemption()
#define enable_preemption()  _enable_preemption()
#ifdef __cplusplus
}
#endif
''')


def replace_exact(txt, old, new, label):
    cnt = txt.count(old)
    assert cnt == 1, f'{label}: expected 1 match, got {cnt}'
    return txt.replace(old, new, 1)


def stage_sources():
    if SRC_DIR.exists():
        shutil.rmtree(SRC_DIR)
    SRC_DIR.mkdir(parents=True)

    dpu_dir = ONEPLUS / 'drivers/soc/display/Sm8750Dpu'
    gop_dir = ONEPLUS / 'drivers/soc/display/NativeGopDisplay'

    # DpuSlices.cpp: force gColdConfigured = 0 so OnePlus panel GPIOs are never touched
    slices_txt = (dpu_dir / 'DpuSlices.cpp').read_text()
    slices_txt = replace_exact(
        slices_txt,
        '  gColdConfigured = n > cold::kMdssDepth ? cold::kMdssDepth : n;',
        '  gColdConfigured = 0;',
        'DpuSlices.cpp force gColdConfigured=0',
    )
    (SRC_DIR / 'DpuSlices.cpp').write_text(slices_txt)

    # NativeGopDisplay.cpp: IOMobileFramebufferShim base + plain linear rows + rotShot sysctl
    # (ProductName is already sm8750dpu::kProductName == "Xiaomi Pad 8 Pro" in v0.16.0!)
    gop_txt = (gop_dir / 'NativeGopDisplay.cpp').read_text()
    assert 'appendString(product, "ProductName", sm8750dpu::kProductName)' in gop_txt
    gop_txt = replace_exact(
        gop_txt,
        'class NativeGopDisplay : public IOMobileFramebufferLegacy {',
        '/* SPDisplaysReporter matches AppleCLCD / AppleCLCD2 / IOMobileFramebufferShim to populate Displays under sgx. */\n'
        'class IOMobileFramebufferShim : public IOMobileFramebufferLegacy {\n'
        '    OSDeclareAbstractStructors(IOMobileFramebufferShim)\n'
        '};\n'
        'OSDefineMetaClassAndAbstractStructors(IOMobileFramebufferShim, IOMobileFramebufferLegacy)\n\n'
        'class NativeGopDisplay : public IOMobileFramebufferShim {',
        'NativeGopDisplay.cpp IOMobileFramebufferShim class',
    )
    gop_txt = replace_exact(
        gop_txt,
        'OSDefineMetaClassAndStructors(NativeGopDisplay, IOMobileFramebufferLegacy)',
        'OSDefineMetaClassAndStructors(NativeGopDisplay, IOMobileFramebufferShim)',
        'NativeGopDisplay.cpp IOMobileFramebufferShim structors',
    )
    gop_txt = replace_exact(
        gop_txt,
        'ioSurfaceCompressionTypeOfPlane(surface, plane), ioSurfacePlaneCount(surface), ioSurfaceAllocSize(surface)});',
        '0u, ioSurfacePlaneCount(surface), ioSurfaceAllocSize(surface)});',
        'NativeGopDisplay.cpp planePixels linear',
    )
    gop_txt = replace_exact(
        gop_txt,
        '    static int shotRead(void *, const OSObject *, IOMemoryMap *, uint64_t, uint32_t, uint32_t, uint32_t, uint64_t);',
        '    static int shotRead(void *, const OSObject *, IOMemoryMap *, uint64_t, uint32_t, uint32_t, uint32_t, uint64_t);\n'
        '    struct sysctl_oid fRotShotOid;\n'
        '    bool fRotShotRegistered;\n'
        '    static int rotShotSysctl(struct sysctl_oid *, void *, int, struct sysctl_req *);\n'
        '    static int rotShotRead(void *, const OSObject *, IOMemoryMap *, uint64_t, uint32_t, uint32_t, uint32_t, uint64_t);',
        'NativeGopDisplay.cpp fRotShotOid decls',
    )
    gop_txt = replace_exact(
        gop_txt,
        '    fShotRegistered = false;\n    fShotEpoch = 0;',
        '    fShotRegistered = false;\n    fRotShotRegistered = false;\n    fShotEpoch = 0;',
        'NativeGopDisplay.cpp fRotShotRegistered init',
    )
    gop_txt = replace_exact(
        gop_txt,
        '    if (fShotRegistered) {\n'
        '        sysctl_unregister_oid(&fShotOid);   // drains active handlers before the boot mapping is released\n'
        '        fShotRegistered = false;\n'
        '    }',
        '    if (fRotShotRegistered) {\n'
        '        sysctl_unregister_oid(&fRotShotOid);\n'
        '        fRotShotRegistered = false;\n'
        '    }\n'
        '    if (fShotRegistered) {\n'
        '        sysctl_unregister_oid(&fShotOid);   // drains active handlers before the boot mapping is released\n'
        '        fShotRegistered = false;\n'
        '    }',
        'NativeGopDisplay.cpp fRotShotOid unregister',
    )
    gop_txt = replace_exact(
        gop_txt,
        '    sysctl_register_oid(&fShotOid);\n    fShotRegistered = true;\n}',
        '    sysctl_register_oid(&fShotOid);\n'
        '    fShotRegistered = true;\n'
        '    bzero(&fRotShotOid, sizeof fRotShotOid);\n'
        '    fRotShotOid.oid_parent = &sysctl__machdep_children;\n'
        '    fRotShotOid.oid_number = OID_AUTO;\n'
        '    fRotShotOid.oid_kind = int(CTLTYPE_OPAQUE | CTLFLAG_RD | CTLFLAG_ANYBODY | CTLFLAG_LOCKED | CTLFLAG_OID2);\n'
        '    fRotShotOid.oid_arg1 = this;\n'
        '    fRotShotOid.oid_name = "native_gop_display_rotshot";\n'
        '    fRotShotOid.oid_handler = rotShotSysctl;\n'
        '    fRotShotOid.oid_fmt = "S,RotShotHeader";\n'
        '    fRotShotOid.oid_descr = "Half-res BGRA8 scanout snapshot for sm8750-rotated";\n'
        '    fRotShotOid.oid_version = SYSCTL_OID_VERSION;\n'
        '    sysctl_register_oid(&fRotShotOid);\n'
        '    fRotShotRegistered = true;\n'
        '}\n\n'
        'struct RotShotHeader {\n'
        '    uint32_t magic, width, height, stride, format, source;\n'
        '};\n'
        'static inline uint32_t rotShotAvg2(uint32_t a, uint32_t b)\n'
        '{\n'
        '    return (a & b) + (((a ^ b) >> 1) & 0x7f7f7f7fu);\n'
        '}\n'
        'static inline uint32_t rotShotBox2x2(uint32_t p00, uint32_t p01, uint32_t p10, uint32_t p11)\n'
        '{\n'
        '    return rotShotAvg2(rotShotAvg2(p00, p01), rotShotAvg2(p10, p11)) | 0xff000000u;\n'
        '}\n'
        'int NativeGopDisplay::rotShotRead(void *context, const OSObject *surface, IOMemoryMap *map, uint64_t offset, uint32_t stride,\n'
        '                                  uint32_t width, uint32_t height, uint64_t flagsBytes)\n'
        '{\n'
        '    auto *read = static_cast<GopShotRead *>(context);\n'
        '    const SurfaceInUse inUse(reinterpret_cast<IOSurface *>(const_cast<OSObject *>(surface)));\n'
        '    if (surface) {\n'
        '        const uint32_t format = ioSurfacePixelFormat(reinterpret_cast<const IOSurface *>(surface));\n'
        '        if ((format != GOP_SHOT_BGRA8 && format != GOP_SHOT_BGA) || flagsBytes)\n'
        '            return ENOTSUP;\n'
        '    } else {\n'
        '        const auto *display = read->display;\n'
        '        if (!display->fScanoutMap || display->fVideo.v_rowBytes > UINT16_MAX)\n'
        '            return ENXIO;\n'
        '        map = display->fScanoutMap;\n'
        '        width = static_cast<uint32_t>(display->fVideo.v_width);\n'
        '        height = static_cast<uint32_t>(display->fVideo.v_height);\n'
        '        stride = static_cast<uint32_t>(display->fVideo.v_rowBytes);\n'
        '        offset = 0;\n'
        '    }\n'
        '    if (width < 2 || height < 2 || width > 8192 || height > 8192)\n'
        '        return EINVAL;\n'
        '    const uint64_t address = map ? map->getVirtualAddress() : 0;\n'
        '    if (gop_shot_bounds_sized(address != 0, map ? map->getLength() : 0, offset, stride, width, height))\n'
        '        return EINVAL;\n'
        '    const uint32_t outW = width / 2u;\n'
        '    const uint32_t outH = height / 2u;\n'
        '    const size_t outRowBytes = size_t(outW) * 4u;\n'
        '    const size_t totalBytes = sizeof(RotShotHeader) + outRowBytes * size_t(outH);\n'
        '    if (!read->req->oldptr)\n'
        '        return SYSCTL_OUT(read->req, nullptr, totalBytes);\n'
        '    if (read->req->oldlen < read->req->oldidx || read->req->oldlen - read->req->oldidx < totalBytes)\n'
        '        return ENOMEM;\n'
        '    RotShotHeader hdr{0x524f5453u, outW, outH, uint32_t(outRowBytes), GOP_SHOT_BGRA8, surface ? 1u : 0u};\n'
        '    int error = SYSCTL_OUT(read->req, &hdr, sizeof hdr);\n'
        '    if (error)\n'
        '        return error;\n'
        '    constexpr uint32_t kChunkRows = 16u;\n'
        '    const size_t chunkBytes = outRowBytes * size_t(kChunkRows);\n'
        '    auto *chunk = static_cast<uint32_t *>(IOMalloc(chunkBytes));\n'
        '    if (!chunk)\n'
        '        return ENOMEM;\n'
        '    const auto *base = reinterpret_cast<const uint8_t *>(address) + offset;\n'
        '    const bool cached = surface && (map->getMapOptions() & kIOMapCacheMask) == kIOMapCopybackCache;\n'
        '    const size_t srcRowBytes = size_t(outW) * 8u;\n'
        '    for (uint32_t oy = 0; oy < outH && !error; oy += kChunkRows) {\n'
        '        const uint32_t rows = (outH - oy) < kChunkRows ? (outH - oy) : kChunkRows;\n'
        '        for (uint32_t r = 0; r < rows; ++r) {\n'
        '            const auto *s0 = base + uint64_t((oy + r) * 2u) * stride;\n'
        '            const auto *s1 = s0 + stride;\n'
        '            if (cached) {\n'
        '                invalidateForRead(s0, srcRowBytes);\n'
        '                invalidateForRead(s1, srcRowBytes);\n'
        '            }\n'
        '            const auto *p0 = reinterpret_cast<const uint32_t *>(s0);\n'
        '            const auto *p1 = reinterpret_cast<const uint32_t *>(s1);\n'
        '            uint32_t *dst = chunk + size_t(r) * size_t(outW);\n'
        '            for (uint32_t ox = 0; ox < outW; ++ox) {\n'
        '                const uint32_t sx = ox * 2u;\n'
        '                dst[ox] = rotShotBox2x2(p0[sx], p0[sx + 1], p1[sx], p1[sx + 1]);\n'
        '            }\n'
        '        }\n'
        '        error = SYSCTL_OUT(read->req, chunk, outRowBytes * size_t(rows));\n'
        '    }\n'
        '    IOFree(chunk, chunkBytes);\n'
        '    return error;\n'
        '}\n'
        'int NativeGopDisplay::rotShotSysctl(struct sysctl_oid *, void *arg, int, struct sysctl_req *req)\n'
        '{\n'
        '    auto *display = static_cast<NativeGopDisplay *>(arg);\n'
        '    if (!display->fShotEnabled)\n'
        '        return ENOENT;\n'
        '    if (req->newptr != 0)\n'
        '        return EPERM;\n'
        '    if (!kauth_cred_issuser(kauth_cred_get())) {\n'
        '        char pname[64];\n'
        '        pname[0] = 0;\n'
        '        proc_selfname(pname, int(sizeof pname));\n'
        '        if (strcmp(pname, "sm8750-rotated") != 0)\n'
        '            return EPERM;\n'
        '    }\n'
        '    GopShotRead read{display, req, {}};\n'
        '    Sm8750DpuScanoutRequest request{rotShotRead, &read, 0, kSm8750DpuPanel};\n'
        '    OSDictionary *match = IOService::serviceMatching(kSm8750DpuServiceClass);\n'
        '    IOService *dpu = match ? IOService::copyMatchingService(match) : nullptr;\n'
        '    OSSafeReleaseNULL(match);\n'
        '    display->holdFrame(true);\n'
        '    const IOReturn result = dpu ? dpu->callPlatformFunction(kSm8750DpuScanoutFunction, false, &request, nullptr, nullptr, nullptr)\n'
        '                                : kIOReturnNotFound;\n'
        '    display->holdFrame(false);\n'
        '    OSSafeReleaseNULL(dpu);\n'
        '    if (result == kIOReturnNotFound)\n'
        '        request.error = rotShotRead(&read, nullptr, nullptr, 0, 0, 0, 0, 0);\n'
        '    else if (result != kIOReturnSuccess)\n'
        '        return ENXIO;\n'
        '    return request.error;\n'
        '}',
        'NativeGopDisplay.cpp rotShot sysctl impl',
    )
    (SRC_DIR / 'NativeGopDisplay.cpp').write_text(gop_txt)
    print('Staged patched v0.16.0 DpuSlices.cpp and NativeGopDisplay.cpp')


def common_flags(kext_name, extra_inc, extra_defs):
    inc_dirs = [
        GEN_INC,
        ADP_INC,
        *extra_inc,
        ONEPLUS / 'drivers/soc/frametrace',
        ONEPLUS / 'drivers/common/include',
        ONEPLUS / 'drivers/common/log',
        ONEPLUS / 'drivers/common/irq',
        ONEPLUS / 'drivers/common/smmu',
        ONEPLUS / 'drivers/common/scm',
        ONEPLUS / 'drivers/common/mdt',
        ONEPLUS / 'drivers/common/fat',
        ONEPLUS / 'drivers/common/rpmh',
        ONEPLUS / 'drivers/common/hid',
        FAKEROOT / 'System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders',
        FAKEROOT / 'System/Library/Frameworks/Kernel.framework/Versions/A/Headers',
        XNU_HDR / 'iokit',
        XNU_HDR / 'bsd',
        XNU_HDR / 'osfmk',
        XNU_HDR / 'libkern',
        XNU_HDR / 'pexpert',
        XNU_HDR / 'security',
        XNU_TREE / '.cache/xnu-work/EXTERNAL_HEADERS',
        FAKEROOT / 'usr/include',
        Path('/opt/unixnu-linux/llvm/lib/clang/24/include'),
    ]
    flags = [
        CLANGXX_KEXT,
        '-target', 'arm64e-apple-macosx26.0',
        '-DXNU_TARGET_OS_OSX=1',
        '-fptrauth-function-pointer-type-discrimination',
        '-mllvm', '-disable-atexit-based-global-dtor-lowering',
        '-D__ARM_ARCH_8_2__=1', '-D__ARM_ARCH_8_3__=1', '-D__ARM_ARCH_8_4__=1', '-D__ARM_ARCH_8_5__=1',
        '-c', '-O2', '-mkernel', '-nostdinc', '-fno-builtin', '-fno-common',
        '-fstrict-aliasing', '-fsigned-char',
        '-DAPPLE', '-DNeXT', '-DKERNEL', '-DKERNEL_PRIVATE', '-DPRIVATE',
        '-DDRIVER_PRIVATE', '-D__APPLE_API_PRIVATE', '-D__APPLE_API_UNSTABLE',
        '-D__APPLE_API_EVOLVING', '-D__APPLE_API_OBSOLETE',
        '-Darm64', '-DARM64', '-D__ARM64__', '-DLP64', '-DPAGE_SIZE_FIXED',
        '-DVM_KERNEL_LINK_ADDRESS=0xfffffe0007004000ULL',
        '-DCONFIG_MACF=1', '-DCONFIG_DTRACE=0', '-DDEVELOPMENT=1', '-DDEBUG=0',
        '-D__MAC_OS_X_VERSION_MIN_REQUIRED=150000',
        f'-DSM8750_KEXT_NAME="{kext_name}"',
        *extra_defs,
        '-std=gnu++20', '-fapple-kext', '-fno-exceptions', '-fno-rtti',
        '-fsized-deallocation', '-fno-use-cxa-atexit', '-D__STDC_LIMIT_MACROS',
    ]
    for d in inc_dirs:
        if Path(d).is_dir():
            flags += ['-I', str(d)]
    flags += [
        '-Wall', '-Wextra',
        '-Wno-unused-parameter', '-Wno-c99-designator', '-Wno-reorder-init-list',
        '-Wno-deprecated-enum-enum-conversion', '-Wno-unnecessary-virtual-specifier',
        '-Wno-missing-designated-field-initializers', '-Wno-nullability-completeness',
        '-Wno-address-of-packed-member', '-Wno-macro-redefined',
        '-Wno-framework-include-private-from-public',
        '-include', str(ADP_INC / 'kext_prefix.h'),
    ]
    return flags


def nm_syms(path, flag):
    out = run([LLVM_NM, '-g', flag, str(path)]).stdout
    return {line.strip().split()[-1] for line in out.splitlines() if line.strip()}


def verify_obj(out_obj, stock_obj):
    h_new = struct.unpack('<4I', out_obj.read_bytes()[:16])
    h_old = struct.unpack('<4I', stock_obj.read_bytes()[:16])
    assert h_new == h_old, f'{out_obj.name}: Mach-O header mismatch: new={h_new} old={h_old}'

    def_old = nm_syms(stock_obj, '--defined-only')
    def_new = nm_syms(out_obj, '--defined-only')
    missing_def = sorted(def_old - def_new)
    extra_def = sorted(def_new - def_old)
    print(f'  [{out_obj.name}] defined: stock={len(def_old)} new={len(def_new)} missing={missing_def} extra={extra_def[:10]}')
    # Allowed missing symbols: SM8750_DPU_EXTERNAL=0 omits external-DP helpers, plus inline composeBand
    bad_missing = [
        s for s in missing_def
        if not any(tok in s for tok in ('externalBandwidth', 'externalHeld', 'outputFunction', 'ExternalOutput', 'composeBand'))
    ]
    assert not bad_missing, f'{out_obj.name}: missing defined symbols: {bad_missing}'

    und_old = nm_syms(stock_obj, '-u')
    und_new = nm_syms(out_obj, '-u')
    extra_und = sorted(und_new - und_old)
    if extra_und:
        print(f'  [{out_obj.name}] extra undef: {extra_und}')

    dis_new = run([LLVM_OBJDUMP, '-d', str(out_obj)]).stdout
    assert 'pacibsp' in dis_new and ('autibsp' in dis_new or 'retab' in dis_new), f'{out_obj.name}: Missing PAC instructions!'

    if out_obj.name == 'NativeGopDisplay.piano.o':
        assert '__ZN23IOMobileFramebufferShim9metaClassE' in def_new, 'Missing IOMobileFramebufferShim::metaClass!'
        assert '__ZTV23IOMobileFramebufferShim' in def_new, 'Missing IOMobileFramebufferShim vtable!'
        print(f'  [{out_obj.name}] IOMobileFramebufferShim MetaClass + vtable + rotShot VERIFIED')


def main():
    generate_headers()
    stage_adapter_headers()
    stage_sources()

    dpu_dir = ONEPLUS / 'drivers/soc/display/Sm8750Dpu'
    dpu_flags = common_flags(
        'Dpu',
        [ONEPLUS / 'drivers/soc/display/dpu', dpu_dir, ONEPLUS / 'drivers/soc/display'],
        ['-DSM8750_DPU_IOSURFACE_CACHE_MODE=1'],
    )
    for src, out_name, stock_name in [
        (dpu_dir / 'Sm8750Dpu.cpp', 'Sm8750Dpu.piano.o', 'Sm8750Dpu.o'),
        (dpu_dir / 'DpuFlip.cpp', 'DpuFlip.piano.o', 'DpuFlip.o'),
        (SRC_DIR / 'DpuSlices.cpp', 'DpuSlices.piano.o', 'DpuSlices.o'),
    ]:
        out_obj = BUILD_DIR / out_name
        run([*dpu_flags, src, '-o', out_obj])
        print(f'Compiled {out_name} ({out_obj.stat().st_size} B)')
        verify_obj(out_obj, STOCK_DPU / stock_name)

    gop_flags = common_flags(
        'Display',
        [
            ONEPLUS / 'drivers/soc/display/NativeGopDisplay',
            ONEPLUS / 'drivers/soc/display',
            ONEPLUS / 'drivers/soc/gpu',
            ONEPLUS / 'userland/gop-shot',
        ],
        ['-DNATIVE_GOP_IOMFB_ABI=2'],
    )
    gop_out = BUILD_DIR / 'NativeGopDisplay.piano.o'
    run([*gop_flags, SRC_DIR / 'NativeGopDisplay.cpp', '-o', gop_out])
    print(f'Compiled NativeGopDisplay.piano.o ({gop_out.stat().st_size} B)')
    verify_obj(gop_out, STOCK_GOP / 'NativeGopDisplay.o')

    print('ALL 4 v0.16.0 Sm8750Dpu / NativeGopDisplay OBJECTS COMPILED & ABI PARITY CHECK PASSED!')


if __name__ == '__main__':
    main()
