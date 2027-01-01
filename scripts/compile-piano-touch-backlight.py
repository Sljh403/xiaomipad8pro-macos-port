#!/usr/bin/env python3
"""Host-test, adapt, and cross-compile Xiaomi PianoTouch (NT36532E) + PianoBacklight (2x KTZ8866)
into arm64e-apple-ios26.0 relocatable kext objects compatible with our OnePlus/Piano k27 KC."""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
PX = WORK_ROOT / 'UniXNU-xiaomipad8pro'
OP = WORK_ROOT / 'onepluspad-2pro-macos'
UX = WORK_ROOT / 'UniXNU'
PORT = WORK_ROOT / 'piano-port'
KERNEL = PORT / 'work/prebuilt-kernel/builder/out/k27/kernel.macho'
FW_DIR = PORT / 'work/touch-firmware'
OUT = PORT / 'work/kext-build'

XNU_TREE = UX / 'out/piano/macos-27.3-26C5035r/piano_macos/tree'
XNU_HDR = XNU_TREE / 'build/xnu/obj/EXPORT_HDRS'
XNU_SRC = XNU_TREE / '.cache/xnu-work'
FAKEROOT = XNU_TREE / '.cache/fakeroot'
HID_FEED = UX / 'out/feeds/IOHIDFamily-f53ac321'

CLANG_HOST = '/usr/bin/clang-21'
CLANGXX_HOST = '/usr/bin/clang++-21'
CLANG_KEXT = '/opt/unixnu-linux/llvm/bin/clang'
CLANGXX_KEXT = '/opt/unixnu-linux/llvm/bin/clang++'
IIG = '/opt/unixnu-linux/XcodeDefault.xctoolchain/usr/bin/iig'

BOE_SHA = 'b7999389d49decb14019e24ce68c6fbb0a388e26391b9b0ab913e285c5e44c6b'
CSOT_SHA = '14b30bb7799d273f6c5d967376694c2cbd3056f3939135ceda70ebec64abfa7a'


def run(cmd, **kw):
    r = subprocess.run([str(x) for x in cmd], text=True, capture_output=True, **kw)
    if r.returncode != 0:
        print('FAILED CMD:', ' '.join(str(x) for x in cmd))
        if r.stdout:
            print('STDOUT:\n', r.stdout[-4000:])
        if r.stderr:
            print('STDERR (head):\n', r.stderr[:3500])
        sys.exit(r.returncode)
    return r


def stage_headers():
    """Stage IOHIDFamily headers (with real iig-generated HIDDriverKit/IOHIDDevice.h) and Sm8750 adapter headers."""
    inc_hid = OUT / 'inc-hid'
    hid_dir = inc_hid / 'IOKit/hid'
    hidsys_dir = inc_hid / 'IOKit/hidsystem'
    gfx_dir = inc_hid / 'IOKit/graphics'
    hdk_dir = inc_hid / 'HIDDriverKit'
    for d in (hid_dir, hidsys_dir, gfx_dir, hdk_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Standard Apple IOGraphicsTypes.h base structs needed by IOHIDTypes.h
    (gfx_dir / 'IOGraphicsTypes.h').write_text(
        '#pragma once\n'
        '#include <IOKit/IOTypes.h>\n'
        'typedef SInt32 IOIndex;\n'
        'typedef UInt32 IOSelect;\n'
        'typedef UInt32 IOFixed1616;\n'
        'typedef SInt32 IODisplayModeID;\n'
        'typedef UInt32 IODisplayVendorID;\n'
        'typedef UInt32 IODisplayProductID;\n'
        'struct IOGPoint { SInt16 x; SInt16 y; };\n'
        'typedef struct IOGPoint IOGPoint;\n'
        'struct IOGSize { SInt16 width; SInt16 height; };\n'
        'typedef struct IOGSize IOGSize;\n'
        'struct IOGBounds { SInt16 minx; SInt16 maxx; SInt16 miny; SInt16 maxy; };\n'
        'typedef struct IOGBounds IOGBounds;\n'
    )

    # Symlink all IOHIDFamily/*.h into inc-hid/IOKit/hid/
    for h in (HID_FEED / 'IOHIDFamily').glob('*.h'):
        dst = hid_dir / h.name
        if not dst.exists():
            dst.symlink_to(h)
    for h in (HID_FEED / 'IOHIDSystem/IOKit/hidsystem').glob('*.h'):
        dst = hidsys_dir / h.name
        if not dst.exists():
            dst.symlink_to(h)
    if (HID_FEED / 'HIDDriverKit').is_dir():
        for h in (HID_FEED / 'HIDDriverKit').glob('*.h'):
            dst = hdk_dir / h.name
            if not dst.exists():
                dst.symlink_to(h)

    # Prepare HIDDriverKit/IOHIDDeviceTypes.h for iig (DriverKit types when __IIG=1)
    dt_dst = hdk_dir / 'IOHIDDeviceTypes.h'
    if dt_dst.exists() or dt_dst.is_symlink():
        dt_dst.unlink()
    dt_src = (HID_FEED / 'IOHIDFamily/IOHIDDeviceTypes.h').read_text()
    dt_dst.write_text(dt_src.replace('#if TARGET_OS_DRIVERKIT', '#if TARGET_OS_DRIVERKIT || __IIG'))
    for fn in ('IOHIDUsageTables.h', 'IOHIDKeys.h'):
        src = HID_FEED / 'IOHIDFamily' / fn
        dst = hdk_dir / fn
        if src.is_file() and not dst.exists():
            dst.symlink_to(src)

    # Generate the REAL HIDDriverKit/IOHIDDevice.h via Apple/UniXNU iig!
    out_h = hdk_dir / 'IOHIDDevice.h'
    out_cpp = hdk_dir / 'IOHIDDevice.iig.cpp'
    if out_h.exists() or out_h.is_symlink():
        out_h.unlink()
    run([
        IIG,
        '--def', HID_FEED / 'HIDDriverKit/IOHIDDevice.iig',
        '--header', out_h,
        '--impl', out_cpp,
        '--framework-name', 'HIDDriverKit',
        '--',
        '-x', 'c++', '-std=gnu++2b',
        '-D__IIG=1', '-DPLATFORM_DriverKit=1', '-DDRIVERKIT_PRIVATE=1',
        '-include', XNU_SRC / 'iokit/DriverKit/IOTypes.h',
        '-I', inc_hid,
        '-I', HID_FEED,
        '-I', HID_FEED / 'IOHIDFamily',
        '-I', XNU_SRC / 'iokit',
        '-I', XNU_HDR / 'iokit',
        '-I', FAKEROOT / 'System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders',
        '-I', FAKEROOT / 'System/Library/Frameworks/Kernel.framework/Versions/A/Headers',
        '-I', XNU_HDR / 'osfmk',
        '-I', XNU_HDR / 'bsd',
        '-I', XNU_HDR / 'libkern',
        '-I', FAKEROOT / 'usr/include',
        '-I', '/opt/unixnu-linux/llvm/lib/clang/24/include',
    ])
    assert out_h.is_file() and 'IOHIDDevice_Methods' in out_h.read_text(), 'iig failed to emit IOHIDDevice_Methods'
    print(f'Generated real HIDDriverKit/IOHIDDevice.h ({out_h.stat().st_size} B) via iig')

    # Stage adapter-inc/ overriding Piano headers to bridge cleanly to our OnePlus/Sm8750 KC!
    adp = OUT / 'adapter-inc'
    adp.mkdir(parents=True, exist_ok=True)

    # 1. PianoDisplayFollow.h -> watch NativeGopDisplay's "sm8750-display-power" / "sm8750-display-power-messages"
    df_src = (PX / 'package/include/PianoDisplayFollow.h').read_text()
    df_new = df_src.replace('"piano-display-power"', '"sm8750-display-power"').replace(
        '"piano-display-power-messages"', '"sm8750-display-power-messages"')
    assert df_new != df_src
    (adp / 'PianoDisplayFollow.h').write_text(df_new)

    # 2. PianoGpuBoost.h -> match Sm8750Gpu & call "sm8750-gpu-boost"
    gb_src = (PX / 'package/include/PianoGpuBoost.h').read_text()
    gb_new = gb_src.replace('"PianoA830"', '"Sm8750Gpu"').replace('"piano-gpu-boost"', '"sm8750-gpu-boost"')
    assert gb_new != gb_src
    (adp / 'PianoGpuBoost.h').write_text(gb_new)

    # 3. PianoPerfInput.h -> match Sm8750Thermal & sm8750-perf-input (skip nonexistent PianoDpu lookup)
    pi_src = (PX / 'package/include/PianoPerfInput.h').read_text()
    pi_new = pi_src.replace('"PianoThermal"', '"Sm8750Thermal"').replace('"piano-perf-input"', '"sm8750-perf-input"').replace(
        'if (IOService *dpu = cached(dpu_, dpuLookupNs_, now, "PianoDpu"))', 'if (IOService *dpu = nullptr)')
    assert pi_new != pi_src
    (adp / 'PianoPerfInput.h').write_text(pi_new)

    # 4. PianoPowerContract.h -> map piano_cpuidle_latency_hold/release & piano_s2idle_* to sm8750_* in kernel.macho
    pc_src = (PX / 'package/include/PianoPowerContract.h').read_text()
    pc_new = pc_src.replace('"PianoA830"', '"Sm8750Gpu"')
    prefix_defines = (
        '#define piano_cpuidle_latency_hold sm8750_cpuidle_latency_hold\n'
        '#define piano_cpuidle_latency_release sm8750_cpuidle_latency_release\n'
        '#define piano_sleep_enabled sm8750_sleep_enabled\n'
        '#define piano_s2idle_last_reason sm8750_s2idle_last_reason\n'
        '#define piano_s2idle_reason_name sm8750_s2idle_reason_name\n'
    )
    pc_new = pc_new.replace('extern "C" {', prefix_defines + 'extern "C" {', 1)
    assert 'sm8750_cpuidle_latency_hold' in pc_new
    (adp / 'PianoPowerContract.h').write_text(pc_new)

    # 5. Patch os/base.h (upstream 0007 patch: Linux clang has no 4th arg "authenticates-null-values" on __ptrauth)
    os_base_src = FAKEROOT / 'System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders/os/base.h'
    (adp / 'os').mkdir(parents=True, exist_ok=True)
    ob = os_base_src.read_text()
    ob_new = ob.replace(
        '__ptrauth(ptrauth_key_process_independent_data, 1, ptrauth_string_discriminator(type), "authenticates-null-values")',
        '__ptrauth(ptrauth_key_process_independent_data, 1, ptrauth_string_discriminator(type))',
    )
    assert ob_new != ob
    (adp / 'os/base.h').write_text(ob_new)

    # 6. Tiny kext prefix header for XNU kernel symbols normally guarded by XNU_KERNEL_PRIVATE (current_proc, clear_wait, kernel_thread_start_priority)
    prefix_h = adp / 'kext_prefix.h'
    prefix_h.write_text(
        '#pragma once\n'
        '#ifdef __cplusplus\nextern "C" {\n#endif\n'
        'struct proc;\n'
        'struct thread;\n'
        'extern struct proc *current_proc(void);\n'
        'extern int clear_wait(struct thread *thread, int result);\n'
        'extern int kernel_thread_start_priority(void (*continuation)(void *, int), void *parameter, int priority, struct thread **new_thread);\n'
        '#ifdef __cplusplus\n}\n#endif\n'
    )

    print(f'Staged headers in {inc_hid} and {adp}')
    return inc_hid, adp


def stage_adapted_sources():
    """Stage adapted copies of PianoTouch.cpp, PianoIrq.h, and PianoBacklight.cpp (never modifying upstream repos).
    Bridges:
    1. PianoIrq.h: share TLMM SPI 208 resource under "Sm8750TlmmIrq" (byte-identical PTIQ v1 table to Sm8750Irq.h!)
    2. PianoBacklight.cpp:
       - Match "Sm8750Thermal" instead of "PianoThermal"
       - Register a lightweight companion IOService "ErhaiBacklight" (without "backlight-control") that forwards
         NativeGopDisplay's "ErhaiBacklightNits"/"ErhaiBacklightDisplay"/"ErhaiBacklightStep"/"ErhaiBacklightAmbient"
         directly into AppleARMBacklight!
    """
    src_root = OUT / 'adapted-src'
    for sub in ('common', 'PianoTouch', 'PianoBacklight'):
        (src_root / sub).mkdir(parents=True, exist_ok=True)
    # Symlink package/include for relative "../include/PianoDriverDefaults.h"
    inc_link = src_root / 'include'
    if not inc_link.exists():
        inc_link.symlink_to(PX / 'package/include')

    # 1. Adapted PianoIrq.h -> "Sm8750TlmmIrq"
    irq_src = (PX / 'package/common/PianoIrq.h').read_text()
    assert 'constexpr const char *kResource = "PianoTlmmIrq";' in irq_src
    irq_new = irq_src.replace('constexpr const char *kResource = "PianoTlmmIrq";',
                              'constexpr const char *kResource = "Sm8750TlmmIrq";')
    (src_root / 'common/PianoIrq.h').write_text(irq_new)

    # 2a. Stage adapted MtHid.h: declare Report ID 0x31 in the 0xFF00/0x0C vendor collection so IOHIDDevice
    #     dispatches stripped MT2 0x31 frames directly to AppleMultitouchHIDEventDriverV2 (which rejects 0x02!).
    mthid_src = (PX / 'package/PianoTouch/MtHid.h').read_text()
    old_mthid_desc = '  item(0x94, 1387, 2); item(0x80, 0x00, 1);                               //   1387 bytes, Input (Data, Array)\n  d.bytes[n++] = 0xc0;'
    new_mthid_desc = (
        '  item(0x94, 1387, 2); item(0x80, 0x00, 1);                               //   1387 bytes, Input (Data, Array)\n'
        '  item(0x08, 0x0c, 1); item(0x84, 0x31, 1); item(0x80, 0x00, 1);          //   report 0x31: 1387 bytes, Input (Data, Array)\n'
        '  d.bytes[n++] = 0xc0;'
    )
    assert mthid_src.count(old_mthid_desc) == 1, 'MtHid descriptor anchor mismatch'
    mthid_new = mthid_src.replace(old_mthid_desc, new_mthid_desc, 1)
    (src_root / 'PianoTouch/MtHid.h').write_text(mthid_new)

    # 2b. Copy & tune PianoTouch.cpp into adapted-src/PianoTouch/ so "../common/PianoIrq.h" and "MtHid.h" pick up our adapted headers
    #    and SE DMA / busy-frame waits use zero-leeway TIMEOUT_URGENCY_SYS_NORMAL instead of coalesced IOSleep(1)
    #    (eliminating 5.8-15.4 ms SPI frame tears at 120 Hz on OnePlus sm8750-cpuidle=2 kernel!).
    pt_dst = src_root / 'PianoTouch/PianoTouch.cpp'
    pt_src = (PX / 'package/PianoTouch/PianoTouch.cpp').read_text()
    # Ensure our adapted MtHid.h is included before TouchMt.h
    assert '#include "TouchMt.h"' in pt_src
    pt_src = pt_src.replace('#include "TouchMt.h"', '#include "MtHid.h"\n#include "TouchMt.h"', 1)
    # Strip the 8-byte USB 0x02 prefix in sendMt() so AppleMultitouchHIDEventDriverV2 receives Report ID 0x31 directly
    # (AppleMultitouchTrackpadHIDEventDriver normally strips bytes 0..7 before calling AppleMultitouchHIDEventDriverV2).
    old_sendmt = '  IOBufferMemoryDescriptor *report = IOBufferMemoryDescriptor::withBytes(b, len, kIODirectionNone);'
    new_sendmt = '  IOBufferMemoryDescriptor *report = IOBufferMemoryDescriptor::withBytes(b + 8, len - 8, kIODirectionNone);'
    assert pt_src.count(old_sendmt) == 1, 'sendMt anchor mismatch'
    pt_src = pt_src.replace(old_sendmt, new_sendmt, 1)
    old_sedelay = (
        'void seDelay(void *, unsigned us)\n'
        '{\n'
        '  if (!gDelaySleeps || ++gDelayCalls <= kSpinPolls) IODelay(us);\n'
        '  else IOSleep(1);\n'
        '}'
    )
    new_sedelay = (
        'static void rtSleepUs(uint32_t us)\n'
        '{\n'
        '  static volatile uint32_t kRtWait = 0;\n'
        '  assert_wait_timeout_with_leeway((event_t)(uintptr_t)&kRtWait, THREAD_UNINT,\n'
        '                                  TIMEOUT_URGENCY_SYS_NORMAL, us ? us : 250, 0, NSEC_PER_USEC);\n'
        '  thread_block(THREAD_CONTINUE_NULL);\n'
        '}\n'
        'void seDelay(void *, unsigned us)\n'
        '{\n'
        '  if (!gDelaySleeps || ++gDelayCalls <= kSpinPolls) IODelay(us);\n'
        '  else rtSleepUs(250);\n'
        '}'
    )
    assert pt_src.count(old_sedelay) == 1, 'seDelay anchor mismatch'
    pt_src = pt_src.replace(old_sedelay, new_sedelay, 1)

    old_plim = 'return fSpi.use_dma ? unsigned(kSpinPolls + 100 + 2 * wireUs / 1000) : unsigned(100000 + 2 * wireUs);'
    new_plim = 'return fSpi.use_dma ? unsigned(kSpinPolls + 400 + 8 * wireUs / 1000) : unsigned(100000 + 2 * wireUs);'
    assert pt_src.count(old_plim) == 1, 'pollLimit anchor mismatch'
    pt_src = pt_src.replace(old_plim, new_plim, 1)

    old_poll = '    IOSleep(gArgs.pollMs);\n    wakes.count(pianoirq::Woke::timeout);'
    new_poll = '    rtSleepUs(gArgs.pollMs * 500u);\n    wakes.count(pianoirq::Woke::timeout);'
    assert pt_src.count(old_poll) == 1, 'serve poll anchor mismatch'
    pt_src = pt_src.replace(old_poll, new_poll, 1)

    # Raise PianoTouch worker thread to kernel high priority (92) so WindowServer/GPU don't preempt 120 Hz SPI reads!
    old_thr = 'if (kernel_thread_start(threadMain, this, &thread) != KERN_SUCCESS)'
    new_thr = 'if (kernel_thread_start_priority(threadMain, this, 92, &thread) != KERN_SUCCESS)'
    assert pt_src.count(old_thr) == 1, 'kernel_thread_start anchor mismatch'
    pt_src = pt_src.replace(old_thr, new_thr, 1)

    # Tolerate up to 2 isolated bad/torn frames (16 ms) without cancelling an active tap/drag;
    # still cancel immediately on watchdog/handshake or >= 3 consecutive bad frames.
    old_lost = '      if (interruptsContact(result) && liveContact()) lost(nowMs());'
    new_lost = (
        '      static uint32_t sBadStreak = 0;\n'
        '      if (result == FrameResult::usable) sBadStreak = 0;\n'
        '      else if (result == FrameResult::invalid) ++sBadStreak;\n'
        '      const bool hardFault = result == FrameResult::watchdog || result == FrameResult::handshake || sBadStreak >= 3;\n'
        '      if (interruptsContact(result) && hardFault && liveContact()) { sBadStreak = 0; lost(nowMs()); }'
    )
    assert pt_src.count(old_lost) == 1, 'interruptsContact anchor mismatch'
    pt_src = pt_src.replace(old_lost, new_lost, 1)

    # Companion ErhaiTouchHID bridge for OnePlus prebuilt sm8750-rotated ("erhai-touch-rotation" -> PianoTouchRotation)
    old_pt_cls = 'OSDefineMetaClassAndStructors(PianoTouch, IOService)'
    new_pt_cls = (
        'static IOService *gErhaiTouchBridge = nullptr;\n'
        'OSDefineMetaClassAndStructors(PianoTouch, IOService)\n\n'
        'class ErhaiTouchHID : public IOService {\n'
        '  OSDeclareDefaultStructors(ErhaiTouchHID)\n'
        ' public:\n'
        '  PianoTouch *fTarget = nullptr;\n'
        '  IOReturn setProperties(OSObject *properties) override {\n'
        '    OSDictionary *d = OSDynamicCast(OSDictionary, properties);\n'
        '    OSNumber *degrees = d ? OSDynamicCast(OSNumber, d->getObject("erhai-touch-rotation")) : nullptr;\n'
        '    if (!degrees || !fTarget) return IOService::setProperties(properties);\n'
        '    if (IOUserClient::clientHasPrivilege(current_task(), kIOClientPrivilegeAdministrator) != kIOReturnSuccess &&\n'
        '        IOUserClient::clientHasPrivilege(current_task(), kIOClientPrivilegeConsoleUser) != kIOReturnSuccess)\n'
        '      return kIOReturnNotPrivileged;\n'
        '    const uint64_t deg64 = degrees->unsigned64BitValue();\n'
        '    if (deg64 > 270) return kIOReturnBadArgument;\n'
        '    const OSSymbol *fn = OSSymbol::withCString(PAT_FUNCTION);\n'
        '    IOReturn rc = fn ? fTarget->callPlatformFunction(fn, false, reinterpret_cast<void *>(uintptr_t(deg64)),\n'
        '                                                     const_cast<char *>("sm8750-rotated"), nullptr, nullptr)\n'
        '                     : kIOReturnNoMemory;\n'
        '    OSSafeReleaseNULL(fn);\n'
        '    if (rc == kIOReturnSuccess) setProperty("erhai-touch-rotation", deg64, 32);\n'
        '    return rc;\n'
        '  }\n'
        '};\n'
        'OSDefineMetaClassAndStructors(ErhaiTouchHID, IOService)'
    )
    assert pt_src.count(old_pt_cls) == 1, 'PianoTouch OSDefineMetaClassAndStructors anchor mismatch'
    pt_src = pt_src.replace(old_pt_cls, new_pt_cls, 1)

    old_pt_rot = (
        '  if (gArgs.rotate) {\n'
        '    setProperty(PAT_PROPERTY, 0ull, 32);\n'
        '    note("rotation: following the display\'s (piano-touch-rotate=1): %s and the property %s taken (0/90/180/270); 0 until told",\n'
        '         PAT_FUNCTION, PAT_PROPERTY);\n'
        '  }'
    )
    new_pt_rot = (
        '  if (gArgs.rotate) {\n'
        '    setProperty(PAT_PROPERTY, 0ull, 32);\n'
        '    note("rotation: following the display\'s (piano-touch-rotate=1): %s and the property %s taken (0/90/180/270); 0 until told",\n'
        '         PAT_FUNCTION, PAT_PROPERTY);\n'
        '    if (ErhaiTouchHID *br = OSTypeAlloc(ErhaiTouchHID)) {\n'
        '      if (br->init() && br->attach(this)) {\n'
        '        br->fTarget = this;\n'
        '        br->setName("sm8750-touch");\n'
        '        br->setProperty("erhai-touch-rotation", 0ull, 32);\n'
        '        br->registerService();\n'
        '        gErhaiTouchBridge = br;\n'
        '        note("bridge: registered ErhaiTouchHID for sm8750-rotated");\n'
        '      } else {\n'
        '        br->release();\n'
        '      }\n'
        '    }\n'
        '  }'
    )
    assert pt_src.count(old_pt_rot) == 1, 'PianoTouch gArgs.rotate start anchor mismatch'
    pt_src = pt_src.replace(old_pt_rot, new_pt_rot, 1)

    old_pt_latch = '      setProperty(PAT_PROPERTY, uint64_t(fRotation.shown), 32);'
    new_pt_latch = (
        '      setProperty(PAT_PROPERTY, uint64_t(fRotation.shown), 32);\n'
        '      if (gErhaiTouchBridge) gErhaiTouchBridge->setProperty("erhai-touch-rotation", uint64_t(fRotation.shown), 32);'
    )
    assert pt_src.count(old_pt_latch) == 1, 'PianoTouch gestures PAT_PROPERTY latch anchor mismatch'
    pt_src = pt_src.replace(old_pt_latch, new_pt_latch, 1)

    pt_dst.write_text(pt_src)

    # 3. Adapted PianoBacklight.cpp -> Sm8750Thermal + companion ErhaiBacklight proxy for NativeGopDisplay!
    pb_src = (PX / 'package/PianoBacklight/PianoBacklight.cpp').read_text()
    assert 'serviceMatching("PianoThermal")' in pb_src
    pb_new = pb_src.replace('serviceMatching("PianoThermal")', 'serviceMatching("Sm8750Thermal")')
    pb_new = pb_new.replace('sibling("PianoThermal")', 'sibling("Sm8750Thermal")')

    # Inject companion ErhaiBacklight proxy right after OSDefineMetaClassAndStructors(AppleARMBacklight, IOService)
    proxy_code = '''
OSDefineMetaClassAndStructors(AppleARMBacklight, IOService)

// Companion bridge for OnePlus NativeGopDisplay ("ErhaiBacklight" -> AppleARMBacklight).
// Does NOT set "backlight-control" so CoreBrightness binds exclusively to AppleARMBacklight.
class ErhaiBacklight : public IOService {
  OSDeclareDefaultStructors(ErhaiBacklight)
 public:
  AppleARMBacklight *fTarget = nullptr;
  using IOService::callPlatformFunction;
  IOReturn callPlatformFunction(const OSSymbol *name, bool wait, void *p1, void *p2, void *p3, void *p4) override {
    if (!fTarget || !name) return IOService::callPlatformFunction(name, wait, p1, p2, p3, p4);
    if (name->isEqualTo("ErhaiBacklightNits"))
      return fTarget->callPlatformFunction(kFunctionNits, wait, p1, p2, p3, p4);
    if (name->isEqualTo("ErhaiBacklightDisplay"))
      return fTarget->callPlatformFunction(kFunctionDisplay, wait, p1, p2, p3, p4);
    if (name->isEqualTo("ErhaiBacklightStep"))
      return fTarget->callPlatformFunction(kFunctionStep, wait, p1, p2, p3, p4);
    if (name->isEqualTo("ErhaiBacklightAmbient"))
      return fTarget->callPlatformFunction(kFunctionAmbient, wait, p1, p2, p3, p4);
    return IOService::callPlatformFunction(name, wait, p1, p2, p3, p4);
  }
};
OSDefineMetaClassAndStructors(ErhaiBacklight, IOService)
'''
    anchor1 = 'OSDefineMetaClassAndStructors(AppleARMBacklight, IOService)'
    assert pb_new.count(anchor1) == 1
    pb_new = pb_new.replace(anchor1, proxy_code.strip(), 1)

    # Register ErhaiBacklight companion in AppleARMBacklight::start right before `return true;`
    anchor2 = '    if (gArgs.wakeFrameSync) setProperty(pianowakeframe::kSwitch, status == kIOReturnSuccess);\n  }\n  return true;'
    assert pb_new.count(anchor2) == 1
    proxy_reg = (
        '    if (gArgs.wakeFrameSync) setProperty(pianowakeframe::kSwitch, status == kIOReturnSuccess);\n'
        '    if (ErhaiBacklight *bridge = OSTypeAlloc(ErhaiBacklight)) {\n'
        '      if (bridge->init(nullptr)) {\n'
        '        bridge->fTarget = this;\n'
        '        bridge->setName("sm8750-backlight");\n'
        '        bridge->attach(this);\n'
        '        bridge->registerService(kIOServiceAsynchronous);\n'
        '        note("registered ErhaiBacklight companion bridge for NativeGopDisplay");\n'
        '      }\n'
        '      bridge->release();\n'
        '    }\n'
        '  }\n'
        '  return true;'
    )
    pb_new = pb_new.replace(anchor2, proxy_reg, 1)

    pb_dst = src_root / 'PianoBacklight/PianoBacklight.cpp'
    pb_dst.write_text(pb_new)
    print(f'Staged adapted sources in {src_root} (Sm8750TlmmIrq + ErhaiBacklight bridge)')
    return pt_dst, pb_dst


def generate_touch_sources():
    """Generate PianoTouchFirmware.c (.incbin boe+csot) and PianoTouchCalibration.h."""
    gen_dir = OUT / 'gen'
    gen_dir.mkdir(parents=True, exist_ok=True)

    # Verify both firmware blobs
    boe = FW_DIR / 'novatek_nt36532_piano_fw_boe.bin'
    csot = FW_DIR / 'novatek_nt36532_piano_fw_csot.bin'
    for p, sha in ((boe, BOE_SHA), (csot, CSOT_SHA)):
        assert p.is_file() and p.stat().st_size == 245760, f'Bad {p}'
        assert hashlib.sha256(p.read_bytes()).hexdigest() == sha, f'SHA mismatch {p}'

    fw_c = gen_dir / 'PianoTouchFirmware.c'
    fw_c.write_text(
        '// Generated for Xiaomi Pad 8 Pro (piano) BOE + CSOT NT36532E touch firmware.\n'
        f'__asm__(".section __DATA,__const\\n.p2align 3\\n.globl _piano_touch_firmware_boe\\n'
        f'_piano_touch_firmware_boe:\\n.incbin \\"{boe}\\"\\n.p2align 3\\n'
        f'.globl _piano_touch_firmware_boe_size\\n_piano_touch_firmware_boe_size:\\n.quad 245760\\n");\n'
        f'const char piano_touch_firmware_boe_sha[] = "{BOE_SHA}";\n'
        f'__asm__(".section __DATA,__const\\n.p2align 3\\n.globl _piano_touch_firmware_csot\\n'
        f'_piano_touch_firmware_csot:\\n.incbin \\"{csot}\\"\\n.p2align 3\\n'
        f'.globl _piano_touch_firmware_csot_size\\n_piano_touch_firmware_csot_size:\\n.quad 245760\\n");\n'
        f'const char piano_touch_firmware_csot_sha[] = "{CSOT_SHA}";\n'
    )

    # Generate PianoTouchCalibration.h (linear map; invert_y=1 per docs/drivers/touch.md §2 BOE unit!)
    cal_h = gen_dir / 'PianoTouchCalibration.h'
    env = dict(os.environ, PIANO_TOUCH_INVERT_Y='1')
    r = run([sys.executable, PX / 'tooling/k27/gen-touch-calibration.py', '--out', cal_h, '--none'], env=env)
    print('Calibration generator:', (r.stdout + r.stderr).strip())
    return gen_dir, fw_c, boe, csot


def run_host_tests(gen_dir, boe, csot):
    print('\n=== 1. Running Upstream Host Unit Tests ===')
    ht = OUT / 'host-tests'
    ht.mkdir(parents=True, exist_ok=True)
    # PianoBacklight host tests
    pb = PX / 'package/PianoBacklight'
    run([CLANGXX_HOST, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-I', pb,
         pb / 'tests/backlight_host.cpp', '-o', ht / 'backlight_host'])
    r = run([ht / 'backlight_host'])
    print('  [PASS] backlight_host:', r.stdout.strip().splitlines()[-1] if r.stdout.strip() else 'OK')

    # PianoTouch host tests
    pt = PX / 'package/PianoTouch'
    run([sys.executable, PX / 'tooling/k27/gen-touch-calibration.py',
         '--out', ht / 'SyntheticCalibration.h', '--name', 'kSynthetic', '--invert-y', 'none',
         pt / 'tests/synthetic-calibration.json'])
    hf = ['-O1', '-g', '-Wall', '-Wextra', '-Werror']
    run([CLANG_HOST, '-std=c11', *hf, '-c', pt / 'GeniSpi.c', '-o', ht / 'GeniSpi.o'])
    run([CLANG_HOST, '-std=c11', *hf, pt / 'tests/geni_spi_host.c', ht / 'GeniSpi.o', '-o', ht / 'geni_spi_host'])
    r = run([ht / 'geni_spi_host'])
    print('  [PASS] geni_spi_host:', r.stdout.strip().splitlines()[-1] if r.stdout.strip() else 'OK')

    run([CLANGXX_HOST, '-std=c++20', *hf, '-I', pt, '-I', PX / 'package/PianoDwc3', '-I', ht, '-I', gen_dir,
         '-DPIANO_TOUCH_SYNTHETIC_HEADER="SyntheticCalibration.h"',
         '-DPIANO_TOUCH_UNIT_HEADER="PianoTouchCalibration.h"',
         pt / 'tests/touch_host.cpp', '-o', ht / 'touch_host'])
    r = run([ht / 'touch_host', boe, csot])
    print('  [PASS] touch_host (with real BOE+CSOT fw):', r.stdout.strip().splitlines()[-1] if r.stdout.strip() else 'OK')

    for suite in ('touch_mt_host', 'touch_native_host'):
        run([CLANGXX_HOST, '-std=c++20', *hf, '-I', pt, pt / f'tests/{suite}.cpp', ht / 'GeniSpi.o', '-o', ht / suite])
        r = run([ht / suite])
        print(f'  [PASS] {suite}:', r.stdout.strip().splitlines()[-1] if r.stdout.strip() else 'OK')


def common_kext_flags(is_cpp, inc_hid, adp, extra_inc=(), extra_def=(), kext_name='Piano'):
    # Exact arm64e-apple-ios26.0 XNU kext flags using /opt/unixnu-linux/llvm/bin/clang (with llvm-xnu-builtin-type.patch)
    flags = [
        CLANGXX_KEXT if is_cpp else CLANG_KEXT,
        '-target', 'arm64e-apple-macosx26.0',
        '-DXNU_TARGET_OS_OSX=1',
        '-fptrauth-function-pointer-type-discrimination',
        '-mllvm', '-disable-atexit-based-global-dtor-lowering',
        '-D__ARM_ARCH_8_2__=1', '-D__ARM_ARCH_8_3__=1', '-D__ARM_ARCH_8_4__=1', '-D__ARM_ARCH_8_5__=1',
        '-c',
        '-O2',
        '-mkernel',
        '-nostdinc',
        '-fno-builtin',
        '-fno-common',
        '-fstrict-aliasing',
        '-fsigned-char',
        '-DAPPLE', '-DNeXT', '-DKERNEL', '-DKERNEL_PRIVATE', '-DPRIVATE',
        '-DDRIVER_PRIVATE', '-D__APPLE_API_PRIVATE', '-D__APPLE_API_UNSTABLE',
        '-D__APPLE_API_EVOLVING', '-D__APPLE_API_OBSOLETE',
        '-Darm64', '-DARM64', '-D__ARM64__', '-DLP64', '-DPAGE_SIZE_FIXED',
        '-DVM_KERNEL_LINK_ADDRESS=0xfffffe0007004000ULL',
        '-DCONFIG_MACF=1', '-DCONFIG_DTRACE=0', '-DDEVELOPMENT=1', '-DDEBUG=0',
        '-D__MAC_OS_X_VERSION_MIN_REQUIRED=150000',
        f'-DPIANO_KEXT_NAME="{kext_name}"',
    ]
    if is_cpp:
        flags += [
            '-std=gnu++20',
            '-fapple-kext',
            '-fno-exceptions',
            '-fno-rtti',
            '-fsized-deallocation',
            '-fno-use-cxa-atexit',
            '-D__STDC_LIMIT_MACROS',
        ]
    else:
        flags += ['-std=gnu11']

    for d in extra_def:
        if d.startswith('U:'):
            flags += ['-U', d[2:]]
        else:
            flags += ['-D', d]

    inc_dirs = [
        adp,
        *extra_inc,
        inc_hid,
        PX / 'package/include',
        FAKEROOT / 'System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders',
        FAKEROOT / 'System/Library/Frameworks/Kernel.framework/Versions/A/Headers',
        XNU_HDR / 'iokit',
        XNU_HDR / 'bsd',
        XNU_HDR / 'osfmk',
        XNU_HDR / 'libkern',
        XNU_HDR / 'pexpert',
        XNU_HDR / 'security',
        FAKEROOT / 'usr/include',
        Path('/opt/unixnu-linux/llvm/lib/clang/24/include'),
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
        '-include', str(adp / 'kext_prefix.h'),
    ]
    return flags


def compile_kext(name, sources, inc_hid, adp, extra_inc=(), extra_def=()):
    print(f'\n=== Cross-compiling {name} (arm64e-apple-ios26.0) ===')
    dst_dir = OUT / name
    dst_dir.mkdir(parents=True, exist_ok=True)
    objs = []
    for src in sources:
        src = Path(src)
        obj = dst_dir / (src.stem + '.o')
        is_cpp = src.suffix in ('.cpp', '.cc', '.cxx')
        cmd = common_kext_flags(is_cpp, inc_hid, adp, extra_inc=extra_inc, extra_def=extra_def, kext_name=name)
        cmd += [str(src), '-o', str(obj)]
        run(cmd)
        # Verify Mach-O arm64e OBJECT header
        b = obj.read_bytes()[:64]
        magic, cpu, sub, ft, ncmds, sz, fl = struct.unpack_from('<7I', b, 0)
        assert magic == 0xfeedfacf and cpu == 0x100000c and sub == 0x80000002 and ft == 1, \
            f'Bad Mach-O header in {obj}: magic={magic:#x} cpu={cpu:#x} sub={sub:#x} ft={ft}'
        print(f'  [OK] {obj.name}: {obj.stat().st_size} B (ARM64E PAC00 OBJECT)')
        objs.append(str(obj))
    objs_json = dst_dir / 'objects.json'
    objs_json.write_text(json.dumps(objs, indent=1) + '\n')
    return objs_json


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    inc_hid, adp = stage_headers()
    pt_cpp, pb_cpp = stage_adapted_sources()
    gen_dir, fw_c, boe, csot = generate_touch_sources()
    run_host_tests(gen_dir, boe, csot)

    glue = PX / 'tooling/k27/NativeKextGlue.cpp'

    # 1. Cross-compile PianoBacklight (with companion ErhaiBacklight bridge!)
    pb_objs = compile_kext(
        'PianoBacklight',
        [pb_cpp, glue],
        inc_hid, adp,
        extra_inc=[PX / 'package/PianoBacklight', PX / 'package/PianoAuto'],
    )
    r = run([sys.executable, PX / 'tooling/k27/check-kext-imports.py', pb_objs, KERNEL])
    print('  [IMPORTS] PianoBacklight:', (r.stdout + r.stderr).strip())

    # 2. Cross-compile PianoTouch (with Sm8750TlmmIrq bridge + BOE/CSOT firmware!)
    pt_objs = compile_kext(
        'PianoTouch',
        [pt_cpp, PX / 'package/PianoTouch/GeniSpi.c', glue, fw_c],
        inc_hid, adp,
        extra_inc=[PX / 'package/PianoTouch', gen_dir, PX / 'package/PianoDwc3', OUT / 'adapted-src/common', PX / 'package/common'],
        extra_def=['U:TARGET_OS_OSX', 'TARGET_OS_OSX=1', 'PIANO_TOUCH_LATENCY_HOLD=1'],
    )
    r = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', pt_objs, KERNEL,
        '--library-prefix', '__ZN11IOHIDDevice',
        '--library-prefix', '__ZNK11IOHIDDevice',
        '--library-prefix', '__ZTV11IOHIDDevice',
        '--library-prefix', '_sm8750_gcc_vote_owner',
    ])
    print('  [IMPORTS] PianoTouch:', (r.stdout + r.stderr).strip())
    print('\n=== ALL HOST TESTS, CROSS-COMPILATION & IMPORT CHECKS PASSED! ===')


if __name__ == '__main__':
    main()
