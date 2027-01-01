#!/usr/bin/env python3
"""Adapt and cross-compile Sm8750Dwc3.o for Xiaomi Pad 8 Pro (piano):
1. Adds explicit diagnostics for every early exit inside identitySetup().
2. When gArgs.smmu == 2 and DWC3 is already clocked in a non-device role (e.g. OTG/host),
   runs cold::prepareColdStart() to transition cleanly into halted device role before SMMU setup.
3. If prepareColdStart fails or identitySetup fails BEFORE touching any SMMU register
   (!gIdentityTx.bank), logs the exact registers/reason and falls back safely to smmuSetup()
   (sm8750-usb-smmu=1, handoff=0) instead of halting at stage(-6), so COM3 gadget console
   remains alive for immediate diagnosis.
Reuses prebuilt Sm8750UsbNet.o and NativeKextGlue.o. Never modifies upstream repos.
"""
import os
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
PX = WORK_ROOT / 'UniXNU-xiaomipad8pro'
ONEPLUS = WORK_ROOT / 'onepluspad-2pro-macos'
UX = WORK_ROOT / 'UniXNU'
PORT = WORK_ROOT / 'piano-port'
PREBUILT = PORT / 'work/prebuilt-kernel'
KERNEL = PREBUILT / 'builder/out/k27/kernel.macho'
OUT = PORT / 'work/kext-build'

XNU_TREE = UX / 'out/piano/macos-27.3-26C5035r/piano_macos/tree'
XNU_HDR = XNU_TREE / 'build/xnu/obj/EXPORT_HDRS'
FAKEROOT = XNU_TREE / '.cache/fakeroot'
CLANGXX_KEXT = '/opt/unixnu-linux/llvm/bin/clang++'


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


def replace_exact(text, old, new, label):
    cnt = text.count(old)
    assert cnt == 1, f'{label}: expected 1 match, got {cnt}'
    return text.replace(old, new, 1)


def find_header_dirs(root, names):
    dirs = []
    for name in names:
        matches = list(root.rglob(name))
        assert matches, f'Header not found under {root}: {name}'
        d = matches[0].parent
        if d not in dirs:
            dirs.append(d)
    return dirs


def stage_sources():
    print('=== 1. Staging Adapted Sm8750Dwc3 Sources ===')
    src_root = OUT / 'adapted-dwc3-src'
    if src_root.exists():
        shutil.rmtree(src_root)
    src_root.mkdir(parents=True)

    dwc3_orig = ONEPLUS / 'drivers/soc/usb/Sm8750Dwc3'
    for h in dwc3_orig.glob('*.h'):
        shutil.copyfile(h, src_root / h.name)

    # Genuine Xiaomi Pad 8 Pro (piano) DT phy@fd00 eUSB2 repeater tuning (from UniXNU-xiaomipad8pro UsbCold.h)
    (src_root / 'ErhaiUsbRepeater.inc').write_text(
        '{0x51, 0x0e}, {0x52, 0x01}, {0x53, 0x07}, {0x54, 0x03}, {0x57, 0x06}\n'
    )
    # Stub for Sm8750WcnRails.h included transitively via BtRpmh.h (Sm8750Dwc3 only uses CmdDb/VRM helpers)
    (src_root / 'ErhaiWifiBoard.h').write_text(
        '#pragma once\n'
        '#define ERHAI_WIFI_RAILS(X) X("","", "", 0,0,0,0, 0,0,0)\n'
    )

    cpp = (dwc3_orig / 'Sm8750Dwc3.cpp').read_text()

    # sys/msgbuf.h gates msgbufp behind XNU_KERNEL_PRIVATE
    cpp = replace_exact(
        cpp,
        '#include <sys/msgbuf.h>',
        '#include <sys/msgbuf.h>\nextern "C" { extern struct msgbuf *msgbufp; }',
        'msgbufp declaration',
    )

    # UsbcWake.h include removed upstream in v1.1.0; only rewrite if present
    if '#include "../../power/UsbcWake.h"' in cpp:
        cpp = replace_exact(
            cpp,
            '#include "../../power/UsbcWake.h"',
            '#include <UsbcWake.h>',
            'UsbcWake.h include',
        )

    # 1) Forward-declare selectUtmi() before identitySetup() and add UTMI+CSFTRST quiesce + diagnostics
    cpp = replace_exact(
        cpp,
        'bool identitySetup()',
        'void selectUtmi();\nbool identitySetup()',
        'forward declare selectUtmi',
    )
    cpp = replace_exact(
        cpp,
        '''  // CPU MMIO and TLB maintenance need the same powered bus window as takeover.
  if (!gCoreClocked || !gDwc.va || !glueClocked() || !mapRegion(gSmmu, sm8750hw::kSmmu, sm8750hw::kSmmuBytes)) return fail();
  if (((rd32(gDwc.va + dwc3::GCTL) >> 12) & 3) != 2) return fail();
  wr32(gDwc.va + dwc3::DCTL, rd32(gDwc.va + dwc3::DCTL) & ~(dwc3::DCTL_RUN_STOP | dwc3::DCTL_ULSTCHNGREQ_MASK));
  dsb();
  unsigned waited = 0;
  while (!(rd32(gDwc.va + dwc3::DSTS) & dwc3::DSTS_DEVCTRLHLT) && waited++ < 1000) IODelay(100);
  if (!(rd32(gDwc.va + dwc3::DSTS) & dwc3::DSTS_DEVCTRLHLT)) { note("usb-a2b domain: device halt failed; no SMMU writes"); return fail(); }
  gIdentityQuiesced = true;
  smmudram::collectXnu(gDram);
  const unsigned pages = smmudram::buildTables(gDram, nullptr, 0, ~0u);
  if (!pages) { note("usb-a2b domain: no stage-1 tables for the memory map (%u runs, overflow %u)", gDram.count, gDram.overflow); return fail(); }
  const uint32_t bytes = pages * 4096;
  gIdentityTable = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(kernel_task,
      IOOptionBits(kIODirectionInOut) | IOOptionBits(kIOMemoryPhysicallyContiguous), bytes, 0x0000000ffffff000ull);
  if (!gIdentityTable || gIdentityTable->prepare() != kIOReturnSuccess) return fail();
  IOByteCount contiguous = 0;
  gIdentityPa = gIdentityTable->getPhysicalSegment(0, &contiguous, kIOMemoryMapperNone);
  auto *table = static_cast<uint64_t *>(gIdentityTable->getBytesNoCopy());
  if (!table || contiguous < bytes || (gIdentityPa & 4095) || smmudram::buildTables(gDram, table, gIdentityPa, pages) != pages) return fail();''',
        '''  // CPU MMIO and TLB maintenance need the same powered bus window as takeover.
  const bool glueOk = glueClocked();
  const bool smmuOk = mapRegion(gSmmu, sm8750hw::kSmmu, sm8750hw::kSmmuBytes);
  if (!gCoreClocked || !gDwc.va || !glueOk || !smmuOk) {
    note("usb-a2b domain: precheck failed clocked=%u dwcVa=%u glue=%u smmuMap=%u",
         gCoreClocked ? 1u : 0u, gDwc.va ? 1u : 0u, glueOk ? 1u : 0u, smmuOk ? 1u : 0u);
    return fail();
  }
  const uint32_t gctlNow = rd32(gDwc.va + dwc3::GCTL);
  if (((gctlNow >> 12) & 3) != 2) {
    note("usb-a2b domain: wrong role GCTL=%08x role=%u (want 2); no SMMU writes", gctlNow, (gctlNow >> 12) & 3);
    return fail();
  }
  wr32(gDwc.va + dwc3::DCTL, rd32(gDwc.va + dwc3::DCTL) & ~(dwc3::DCTL_RUN_STOP | dwc3::DCTL_ULSTCHNGREQ_MASK));
  dsb();
  unsigned waited = 0;
  while (!(rd32(gDwc.va + dwc3::DSTS) & dwc3::DSTS_DEVCTRLHLT) && waited++ < 1000) IODelay(100);
  if (!(rd32(gDwc.va + dwc3::DSTS) & dwc3::DSTS_DEVCTRLHLT)) {
    // Xiaomi piano ABL fastboot exit leaves DCTL.RUN_STOP=0 with QSCRATCH general=0x4 (PIPE not UTMI),
    // so DSTS.DEVCTRLHLT stays 0 until UTMI-as-PIPE + DCTL.CSFTRST (which halts all DMA and sets DEVCTRLHLT=1).
    note("usb-a2b domain: DSTS=%08x not halted after RUN_STOP clear; selecting UTMI+CSFTRST to quiesce",
         rd32(gDwc.va + dwc3::DSTS));
    if (gArgs.utmi && gQs.va && glueClocked()) selectUtmi();
    wr32(gDwc.va + dwc3::GUSB2PHYCFG, rd32(gDwc.va + dwc3::GUSB2PHYCFG) & ~(dwc3::GUSB2PHYCFG_SUSPHY | dwc3::GUSB2PHYCFG_ENBLSLPM));
    wr32(gDwc.va + dwc3::GUSB3PIPECTL, rd32(gDwc.va + dwc3::GUSB3PIPECTL) & ~dwc3::GUSB3PIPECTL_SUSPHY);
    dsb();
    IODelay(1000);
    wr32(gDwc.va + dwc3::DCTL, (rd32(gDwc.va + dwc3::DCTL) & ~(dwc3::DCTL_RUN_STOP | dwc3::DCTL_ULSTCHNGREQ_MASK)) | dwc3::DCTL_CSFTRST);
    dsb();
    unsigned rstWait = 0;
    while ((rd32(gDwc.va + dwc3::DCTL) & dwc3::DCTL_CSFTRST) && rstWait < 200000) {
      IODelay(1000);
      rstWait += 1000;
    }
    IODelay(50000);
    wr32(gDwc.va + dwc3::GUSB2PHYCFG, rd32(gDwc.va + dwc3::GUSB2PHYCFG) & ~(dwc3::GUSB2PHYCFG_SUSPHY | dwc3::GUSB2PHYCFG_ENBLSLPM));
    wr32(gDwc.va + dwc3::GUSB3PIPECTL, rd32(gDwc.va + dwc3::GUSB3PIPECTL) & ~dwc3::GUSB3PIPECTL_SUSPHY);
    dsb();
    waited = 0;
    while (!(rd32(gDwc.va + dwc3::DSTS) & dwc3::DSTS_DEVCTRLHLT) && waited++ < 500) IODelay(100);
    note("usb-a2b domain: post-CSFTRST (%u us) DCTL=%08x DSTS=%08x",
         rstWait, rd32(gDwc.va + dwc3::DCTL), rd32(gDwc.va + dwc3::DSTS));
  }
  if (!(rd32(gDwc.va + dwc3::DSTS) & dwc3::DSTS_DEVCTRLHLT)) {
    note("usb-a2b domain: device halt failed DCTL=%08x DSTS=%08x; no SMMU writes",
         rd32(gDwc.va + dwc3::DCTL), rd32(gDwc.va + dwc3::DSTS));
    return fail();
  }
  gIdentityQuiesced = true;
  smmudram::collectXnu(gDram);
  const unsigned pages = smmudram::buildTables(gDram, nullptr, 0, ~0u);
  if (!pages) { note("usb-a2b domain: no stage-1 tables for the memory map (%u runs, overflow %u)", gDram.count, gDram.overflow); return fail(); }
  const uint32_t bytes = pages * 4096;
  gIdentityTable = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(kernel_task,
      IOOptionBits(kIODirectionInOut) | IOOptionBits(kIOMemoryPhysicallyContiguous), bytes, 0x0000000ffffff000ull);
  if (!gIdentityTable || gIdentityTable->prepare() != kIOReturnSuccess) {
    note("usb-a2b domain: table alloc/prepare failed pages=%u bytes=%u ptr=%u", pages, bytes, gIdentityTable ? 1u : 0u);
    return fail();
  }
  IOByteCount contiguous = 0;
  gIdentityPa = gIdentityTable->getPhysicalSegment(0, &contiguous, kIOMemoryMapperNone);
  auto *table = static_cast<uint64_t *>(gIdentityTable->getBytesNoCopy());
  if (!table || contiguous < bytes || (gIdentityPa & 4095) || smmudram::buildTables(gDram, table, gIdentityPa, pages) != pages) {
    note("usb-a2b domain: table populate failed pa=%#llx contig=%llu need=%u",
         (unsigned long long)gIdentityPa, (unsigned long long)contiguous, bytes);
    return fail();
  }''',
        'identitySetup diagnostics',
    )

    # 2) Also prepareColdStart if core is clocked in a non-device role, and fall back safely if !gIdentityTx.bank
    cpp = replace_exact(
        cpp,
        '''  const bool prepare = cold::prepareIdentityAtBoot(gCoreClocked, gArgs.smmu, gArgs.cold);
  if (prepare) {
    ColdHal h;
    if (!coldMap() || !cold::prepareColdStart(h, gArgs.coldSteps, gColdLast) || !glueClocked()) {
      stage(-6, "shared domain: could not prepare a clocked and stopped USB device");
      return true;
    }
    gCoreClocked = true;
  }
  if (gArgs.smmu) {
    IOSleep(20);
    stage(6, gArgs.smmu == 2 ? "SMMU: shared SID 0x40 identity domain" : "SMMU: stream 0x40 bypass");
    if (gArgs.smmu == 2) {
      if (!identitySetup()) {
        // Only this owner may use the known gadget bypass as a failed-prepare
        // fallback, with DMA halted and the attempted S1 transaction unwound.
        // Borrowers see failed/held forever and cannot enter host mode.
        if (!gIdentityQuiesced || gIdentityTx.held || !smmuSetup()) {
          stage(-6, "shared domain failed and gadget fallback unconfirmed; held for boot guard");
          return true;
        }
        gArgs.smmu = 1;
        note("usb-a2b domain unavailable: verified gadget bypass restored; host loan disabled");
      }
    } else if (!smmuSetup()) { stage(-6, "SMMU: stream 0x40 bypass (sm8750-usb-smmu=0 skips it)"); return true; }
  }''',
        '''  const bool wrongRole = gArgs.smmu == 2 && gArgs.cold != cold::Mode::inherited &&
                         gCoreClocked && gDwc.va && (((rd32(gDwc.va + dwc3::GCTL) >> 12) & 3) != 2);
  bool prepare = cold::prepareIdentityAtBoot(gCoreClocked, gArgs.smmu, gArgs.cold) || wrongRole;
  bool prepareOk = true;
  if (prepare) {
    if (wrongRole)
      note("shared domain: core clocked in role %u (GCTL %08x), running cold prepareColdStart",
           (rd32(gDwc.va + dwc3::GCTL) >> 12) & 3, rd32(gDwc.va + dwc3::GCTL));
    ColdHal h;
    if (!coldMap() || !cold::prepareColdStart(h, gArgs.coldSteps, gColdLast) || !glueClocked()) {
      note("shared domain: prepareColdStart failed (clocked=%u glue=%u); falling back to gadget smmu=1",
           gCoreClocked ? 1u : 0u, glueClocked() ? 1u : 0u);
      prepareOk = false;
      prepare = false;
      gArgs.smmu = 1;
      gArgs.handoff = 0;
    } else {
      gCoreClocked = true;
    }
  }
  if (gArgs.smmu) {
    IOSleep(20);
    stage(6, gArgs.smmu == 2 ? "SMMU: shared SID 0x40 identity domain" : "SMMU: stream 0x40 bypass");
    if (gArgs.smmu == 2 && prepareOk) {
      if (!identitySetup()) {
        note("usb-a2b domain fallback check: quiesced=%u txBank=%u txHeld=%u",
             gIdentityQuiesced ? 1u : 0u, gIdentityTx.bank ? 1u : 0u, gIdentityTx.held ? 1u : 0u);
        // Safe fallback: either DMA is quiesced and SMMU unwound cleanly, OR no SMMU register was ever written (!txBank).
        if ((!gIdentityQuiesced && gIdentityTx.bank) || gIdentityTx.held || !smmuSetup()) {
          stage(-6, "shared domain failed and gadget fallback unconfirmed; held for boot guard");
          return true;
        }
        gArgs.smmu = 1;
        gArgs.handoff = 0;
        note("usb-a2b domain unavailable: verified gadget bypass restored; host loan disabled");
      }
    } else if (!smmuSetup()) { stage(-6, "SMMU: stream 0x40 bypass (sm8750-usb-smmu=0 skips it)"); return true; }
  }''',
        'Sm8750Dwc3::start prepare/fallback',
    )

    # 3) In handoffRelease(), if gGadget.halt(100) sees DEVCTRLHLT==0 (e.g. after followPort() cleared
    #    QSCRATCH session override on piano), safely quiesce via UTMI+CSFTRST in device mode and re-verify DEVCTRLHLT==1.
    cpp = replace_exact(
        cpp,
        """bool handoffRelease()
{
  using namespace dwc3;
  gRunning = false;
  const bool halted = gGadget.halt(100);
  if (!halted) {
    note("usb-a2b release REFUSED: device did not halt; host cannot borrow");
    handoffSet(kHoUnsafe);
    return false;
  }""",
        """bool handoffRelease()
{
  using namespace dwc3;
  gRunning = false;
  bool halted = gGadget.halt(100);
  if (!halted && gDwc.va && (((rd32(gDwc.va + GCTL) >> 12) & 3) == 2)) {
    note("usb-a2b release: halt(100) DCTL=%08x DSTS=%08x; quiescing via UTMI+CSFTRST",
         rd32(gDwc.va + DCTL), rd32(gDwc.va + DSTS));
    if (gArgs.utmi && gQs.va && glueClocked()) selectUtmi();
    wr32(gDwc.va + GUSB2PHYCFG, rd32(gDwc.va + GUSB2PHYCFG) & ~(GUSB2PHYCFG_SUSPHY | GUSB2PHYCFG_ENBLSLPM));
    wr32(gDwc.va + GUSB3PIPECTL, rd32(gDwc.va + GUSB3PIPECTL) & ~GUSB3PIPECTL_SUSPHY);
    dsb();
    IODelay(1000);
    wr32(gDwc.va + DCTL, (rd32(gDwc.va + DCTL) & ~(DCTL_RUN_STOP | DCTL_ULSTCHNGREQ_MASK)) | DCTL_CSFTRST);
    dsb();
    unsigned rstWait = 0;
    while ((rd32(gDwc.va + DCTL) & DCTL_CSFTRST) && rstWait < 200000) {
      IODelay(1000);
      rstWait += 1000;
    }
    IODelay(50000);
    wr32(gDwc.va + GUSB2PHYCFG, rd32(gDwc.va + GUSB2PHYCFG) & ~(GUSB2PHYCFG_SUSPHY | GUSB2PHYCFG_ENBLSLPM));
    wr32(gDwc.va + GUSB3PIPECTL, rd32(gDwc.va + GUSB3PIPECTL) & ~GUSB3PIPECTL_SUSPHY);
    dsb();
    unsigned waited = 0;
    while (!(rd32(gDwc.va + DSTS) & DSTS_DEVCTRLHLT) && waited++ < 500) IODelay(100);
    halted = (rd32(gDwc.va + DSTS) & DSTS_DEVCTRLHLT) != 0;
    note("usb-a2b release: post-CSFTRST (%u us) DCTL=%08x DSTS=%08x halted=%u",
         rstWait, rd32(gDwc.va + DCTL), rd32(gDwc.va + DSTS), halted ? 1u : 0u);
  }
  if (!halted) {
    note("usb-a2b release REFUSED: device did not halt (DCTL=%08x DSTS=%08x); host cannot borrow",
         gDwc.va ? rd32(gDwc.va + DCTL) : 0u, gDwc.va ? rd32(gDwc.va + DSTS) : 0u);
    handoffSet(kHoUnsafe);
    return false;
  }""",
        'Sm8750Dwc3::handoffRelease CSFTRST quiesce',
    )

    (src_root / 'Sm8750Dwc3.cpp').write_text(cpp)
    print(f'  Staged adapted Sm8750Dwc3.cpp in {src_root}')
    return src_root


def compile_dwc3(src_root):
    print('\n=== 2. Cross-compiling Adapted Sm8750Dwc3.o (arm64e-apple-macosx26.0) ===')
    adp = OUT / 'adapter-inc'
    assert adp.is_dir(), 'adapter-inc missing'

    dst_dir = OUT / 'Sm8750Dwc3'
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True)

    extra_inc = [src_root] + find_header_dirs(ONEPLUS / 'drivers', [
        'LogLine.h',
        'Sm8750SmmuLock.h',
        'UsbHidDescriptors.h',
        'ErhaiBacklightClient.h',
        'SmmuIdentity.h',
        'DramStage1.h',
        'Sm8750RpmhVote.h',
        'BtRpmh.h',
        'ChargerPmic.h',
        'Sm8750Irq.h',
        'UsbcWake.h',
        'Sm8750PowerContract.h',
        'Sm8750Spmi.h',
    ])

    flags = [
        CLANGXX_KEXT,
        '-target', 'arm64e-apple-macosx26.0',
        '-DXNU_TARGET_OS_OSX=1',
        '-fptrauth-function-pointer-type-discrimination',
        '-mllvm', '-disable-atexit-based-global-dtor-lowering',
        '-D__ARM_ARCH_8_2__=1', '-D__ARM_ARCH_8_3__=1', '-D__ARM_ARCH_8_4__=1', '-D__ARM_ARCH_8_5__=1',
        '-c', '-O2', '-mkernel', '-nostdinc', '-fno-builtin', '-fno-common', '-fstrict-aliasing', '-fsigned-char',
        '-DAPPLE', '-DNeXT', '-DKERNEL', '-DKERNEL_PRIVATE', '-DPRIVATE', '-DDRIVER_PRIVATE',
        '-D__APPLE_API_PRIVATE', '-D__APPLE_API_UNSTABLE', '-D__APPLE_API_EVOLVING', '-D__APPLE_API_OBSOLETE',
        '-Darm64', '-DARM64', '-D__ARM64__', '-DLP64', '-DPAGE_SIZE_FIXED',
        '-DVM_KERNEL_LINK_ADDRESS=0xfffffe0007004000ULL',
        '-DCONFIG_MACF=1', '-DCONFIG_DTRACE=0', '-DDEVELOPMENT=1', '-DDEBUG=0',
        '-D__MAC_OS_X_VERSION_MIN_REQUIRED=150000',
        '-DPIANO_KEXT_NAME="Sm8750Dwc3"',
        '-UTARGET_OS_OSX', '-DTARGET_OS_OSX=1',
        '-std=gnu++20', '-fapple-kext', '-fno-exceptions', '-fno-rtti',
        '-fsized-deallocation', '-fno-use-cxa-atexit', '-D__STDC_LIMIT_MACROS',
    ]
    inc_dirs = [
        adp,
        OUT / 'inc-hid',
        *extra_inc,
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

    obj = dst_dir / 'Sm8750Dwc3.o'
    run(flags + [str(src_root / 'Sm8750Dwc3.cpp'), '-o', str(obj)])
    b = obj.read_bytes()[:64]
    magic, cpu, sub, ft = struct.unpack_from('<4I', b, 0)
    assert magic == 0xfeedfacf and cpu == 0x100000c and sub == 0x80000002 and ft == 1, f'Bad Mach-O: {obj}'
    print(f'  [OK] {obj.name:28s} {obj.stat().st_size:7d} B')

    pre_dwc3 = PREBUILT / 'native-kexts/Sm8750Dwc3'
    objs = [
        str(obj),
        str(pre_dwc3 / 'Sm8750UsbNet.o'),
        str(pre_dwc3 / 'NativeKextGlue.o'),
    ]
    objs_json = dst_dir / 'objects.json'
    objs_json.write_text(json.dumps(objs, indent=1) + '\n')

    spec = json.loads((ONEPLUS / 'drivers/soc/usb/Sm8750Dwc3.json').read_text())
    spec['objects'] = str(objs_json)
    (dst_dir / 'Sm8750Dwc3.json').write_text(json.dumps(spec, indent=2) + '\n')

    r = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', objs_json, KERNEL,
        '--library-prefix', '_sm8750_',
        '--library-prefix', '__ZN11IOHIDDevice',
        '--library-prefix', '__ZNK11IOHIDDevice',
        '--library-prefix', '__ZTI11IOHIDDevice',
        '--library-prefix', '__ZTV11IOHIDDevice',
        '--library-prefix', '__ZN20IOEthernetController',
        '--library-prefix', '__ZNK20IOEthernetController',
        '--library-prefix', '__ZTI20IOEthernetController',
        '--library-prefix', '__ZTV20IOEthernetController',
        '--library-prefix', '__ZN19IOEthernetInterface',
        '--library-prefix', '__ZN18IONetworkInterface',
        '--library-prefix', '__ZN19IONetworkController',
        '--library-prefix', '__ZN14IONetworkStack',
        '--library-prefix', '__ZN16IOMbufMemoryCursor',
        '--library-prefix', '__ZN15IONetworkMedium',
        '--library-prefix', '__ZN18IOBasicOutputQueue',
        '--library-prefix', '__ZN23IOBasicOutputQueue',
        '--library-prefix', '__ZNK19IONetworkController',
        '--library-prefix', '__ZN13IOOutputQueue',
        '--library-prefix', '_gIOLog',
        '--library-prefix', '_erhai_',
    ])
    print('  [IMPORTS] Sm8750Dwc3:', (r.stdout + r.stderr).strip())


def main():
    src_root = stage_sources()
    compile_dwc3(src_root)
    print('\n=== PIANO SM8750DWC3 BUILD PASSED! ===')


if __name__ == '__main__':
    main()
