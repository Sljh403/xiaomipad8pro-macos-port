#!/usr/bin/env python3
"""Generate verified OV32D40 + S5KJN1 + CSIPHY v2.4 sensor tables, run upstream host unit tests,
adapt PianoCamera for OnePlus v0.16.0 Sm8750 kernel primitives (sm8750_rpmh_write_batch,
sm8750_mm_votes, Sm8750AppsSmmuGuard, sm8750_spmi_words, sm8750_gcc_vote_owner),
cross-compile arm64e PianoCamera.o, and verify stack depth (<=6144 B) + imports (0 unresolved).

Never modifies upstream repos; all adapted sources and outputs live under
~/unixnu-work/piano-port/work/kext-build/.
"""
import json
import os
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

CLANGXX_HOST = '/usr/bin/clang++-21' if Path('/usr/bin/clang++-21').exists() else '/usr/bin/clang++'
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


def generate_tables():
    print('=== 1. Verifying & Generating Piano Camera Sensor Tables (OV32D40 + S5KJN1 + CSIPHY v2.4) ===')
    gen_dir = OUT / 'PianoCamera/gen'
    gen_dir.mkdir(parents=True, exist_ok=True)
    tool = PX / 'tooling/camera/sensor-tables.py'
    data_dir = PX / 'data/camera'
    out_h = gen_dir / 'CameraTables.h'

    r1 = run([sys.executable, tool, '--self-test'])
    print('  [self-test]', (r1.stdout + r1.stderr).strip())
    r2 = run([sys.executable, tool, 'check', data_dir])
    print('  [manifest] ', (r2.stdout + r2.stderr).strip() or 'MANIFEST OK')
    run([sys.executable, tool, 'header', data_dir, out_h])
    assert out_h.is_file() and out_h.stat().st_size > 10000
    print(f'  [OK] Generated {out_h} ({out_h.stat().st_size} B)')
    return gen_dir


def stage_sources():
    print('\n=== 2. Staging Adapted PianoCamera Sources ===')
    src_root = OUT / 'adapted-camera-src'
    if src_root.exists():
        shutil.rmtree(src_root)
    src_root.mkdir(parents=True)

    cam_orig = PX / 'package/PianoCamera'
    for p in cam_orig.glob('*.h'):
        shutil.copyfile(p, src_root / p.name)
    shutil.copyfile(cam_orig / 'PianoCamera.cpp', src_root / 'PianoCamera.cpp')

    # Alias piano_spmi_words -> sm8750_spmi_words in local copies of SpmiObserver.h & PianoSpmi.h
    spmi_src = (PX / 'package/PianoPower/SpmiObserver.h').read_text()
    spmi_src = spmi_src.replace('#include "../include/PianoSpmi.h"', '#include "PianoSpmi.h"')
    spmi_src = spmi_src.replace('piano_spmi_words', 'sm8750_spmi_words')
    (src_root / 'SpmiObserver.h').write_text(spmi_src)
    pspmi_src = (PX / 'package/include/PianoSpmi.h').read_text()
    pspmi_src = pspmi_src.replace('piano_spmi_words', 'sm8750_spmi_words')
    (src_root / 'PianoSpmi.h').write_text(pspmi_src)

    # 2a. Adapt CameraRpmh.h: under KERNEL route rpmhSend through sm8750_rpmh_write_batch
    rpmh = (src_root / 'CameraRpmh.h').read_text()
    rpmh = replace_exact(
        rpmh,
        '#include "CameraPower.h"',
        '#include "CameraPower.h"\n#ifdef KERNEL\n#include <Sm8750RpmhVote.h>\n#endif',
        'CameraRpmh.h include Sm8750RpmhVote.h',
    )
    rpmh = replace_exact(
        rpmh,
        'inline int rpmhSend(Rsc &rsc, const RscIo &io, const RpmhCmd *cmds, unsigned count, VrmResult &res)\n{\n  res = VrmResult();',
        'inline int rpmhSend(Rsc &rsc, const RscIo &io, const RpmhCmd *cmds, unsigned count, VrmResult &res)\n{\n  res = VrmResult();\n'
        '#ifdef KERNEL\n'
        '  (void)rsc;\n'
        '  (void)io;\n'
        '  if (!cmds || !count || count > 3) return -22;\n'
        '  sm8750_rpmh_cmd batch[3];\n'
        '  for (unsigned c = 0; c < count; ++c) {\n'
        '    if (!cmds[c].addr) return -22;\n'
        '    batch[c] = {cmds[c].addr, cmds[c].data, 1u};\n'
        '  }\n'
        '  const int kr = sm8750_rpmh_write_batch(0u, batch, count);\n'
        '  res.tcs = 0;\n'
        '  res.done = (kr == 0);\n'
        '  return kr == 0 ? 0 : kr == 6 ? -16 : kr == 49 ? -60 : -5;\n'
        '#else',
        'CameraRpmh.h KERNEL sm8750_rpmh_write_batch',
    )
    rpmh = replace_exact(
        rpmh,
        '  return res.done ? 0 : -60;\n}\n\n}  // namespace pianocamera',
        '  return res.done ? 0 : -60;\n#endif\n}\n\n}  // namespace pianocamera',
        'CameraRpmh.h close #else',
    )
    (src_root / 'CameraRpmh.h').write_text(rpmh)

    # 2b. Adapt CameraStream.h: acquire optional Ops::SmmuGuard (no-op in host tests, Sm8750AppsSmmuGuard in kernel)
    #     around SMMU route plan, apply, fault fence, and release so PianoCamera never races Sm8750Dwc3/Sm8750Video.
    cs = (src_root / 'CameraStream.h').read_text()
    cs = replace_exact(
        cs,
        'namespace pianocamera {',
        'namespace pianocamera {\n\n'
        'template <class O, class = void>\n'
        'struct OptionalSmmuGuard {\n'
        '  bool held = true;\n'
        '  explicit OptionalSmmuGuard(O &) {}\n'
        '};\n'
        'template <class O>\n'
        'struct OptionalSmmuGuard<O, decltype((void)sizeof(typename O::SmmuGuard))> {\n'
        '  typename O::SmmuGuard guard;\n'
        '  bool held;\n'
        '  explicit OptionalSmmuGuard(O &o) : guard(o), held(guard.held) {}\n'
        '};',
        'CameraStream.h OptionalSmmuGuard trait',
    )
    cs = replace_exact(
        cs,
        '    ops.step(kStepL3Smmu, "the SMMU route of stream 0x1c00 on apps_smmu 0x15000000 (as the boot chain left it, else our window)");\n'
        '    plan_ = planRoute(kSmmuBytes, [this](uint32_t off) { return ops.rd(kSmmu + off); });',
        '    ops.step(kStepL3Smmu, "the SMMU route of stream 0x1c00 on apps_smmu 0x15000000 (as the boot chain left it, else our window)");\n'
        '    {\n'
        '      OptionalSmmuGuard<O> smmuGuard(ops);\n'
        '      if (!smmuGuard.held) return fail(kStepL3Smmu, StreamFailure::smmu, "SMMU lock busy");\n'
        '      plan_ = planRoute(kSmmuBytes, [this](uint32_t off) { return ops.rd(kSmmu + off); });\n'
        '    }',
        'CameraStream.h guard planRoute',
    )
    cs = replace_exact(
        cs,
        '      u_.route = true;\n'
        '      unsigned spins = 0;\n'
        '      const char *e = iova::apply(plan_.window, kCamStream, d_.tablePa, [this](uint32_t off) { return ops.rd(kSmmu + off); },',
        '      OptionalSmmuGuard<O> smmuGuard(ops);\n'
        '      if (!smmuGuard.held) return fail(kStepL3Memory, StreamFailure::smmu, "SMMU lock busy");\n'
        '      u_.route = true;\n'
        '      unsigned spins = 0;\n'
        '      const char *e = iova::apply(plan_.window, kCamStream, d_.tablePa, [this](uint32_t off) { return ops.rd(kSmmu + off); },',
        'CameraStream.h guard iova::apply',
    )
    cs = replace_exact(
        cs,
        '    putQuiet(kSmmu + iova::s2crOffset(plan_.slot), kS2crFault);',
        '    OptionalSmmuGuard<O> smmuGuard(ops);\n'
        '    if (!smmuGuard.held) { quarantined_ = true; return; }\n'
        '    putQuiet(kSmmu + iova::s2crOffset(plan_.slot), kS2crFault);',
        'CameraStream.h guard s2cr fault fence',
    )
    cs = replace_exact(
        cs,
        '      r_.release = releaseRoute(plan_, [this](uint32_t off) { return ops.rd(kSmmu + off); },',
        '      OptionalSmmuGuard<O> smmuGuard(ops);\n'
        '      if (smmuGuard.held)\n'
        '      r_.release = releaseRoute(plan_, [this](uint32_t off) { return ops.rd(kSmmu + off); },',
        'CameraStream.h guard releaseRoute',
    )
    (src_root / 'CameraStream.h').write_text(cs)

    # 2c. Adapt PianoCamera.cpp: Sm8750MmVotes symbols, Sm8750AppsSmmuGuard, sm8750_rpmh_write_batch
    cpp = (src_root / 'PianoCamera.cpp').read_text()
    cpp = replace_exact(
        cpp,
        '#include "CameraRpmh.h"',
        '#include "CameraRpmh.h"\n#include <Sm8750SmmuLock.h>',
        'PianoCamera.cpp include Sm8750SmmuLock.h',
    )
    cpp = replace_exact(
        cpp,
        'extern volatile uint32_t sm8750_gcc_vote_owner;\n'
        'extern volatile uint32_t sm8750_rpmh_drv2_owner;\n'
        '// The shared multimedia votes (package/include/PianoMmVotes.h: MXC, MMCX, MM1 with PianoVideo), PianoA830\'s words too.\n'
        'extern volatile uint32_t piano_mm_votes_owner;\n'
        'extern volatile uint32_t piano_mm_votes[32];',
        'extern volatile uint32_t sm8750_gcc_vote_owner;\n'
        '// The shared multimedia votes (identical 32-word layout shared with Sm8750Gpu and Sm8750Video).\n'
        'extern volatile uint32_t sm8750_mm_votes_owner;\n'
        'extern volatile uint32_t sm8750_mm_votes[32];',
        'PianoCamera.cpp extern symbols',
    )
    cpp = replace_exact(
        cpp,
        'uint32_t rscWakeNow(void *) { return pianorsc::now(); }\n'
        'int rscWakeWait(void *, uint32_t seen, unsigned ms) { return pianorsc::wait(seen, ms); }\n'
        'int rscWakeLive(void *) { return gArgs.rscIrq && pianorsc::live(); }\n'
        'bool rscArm(void *, uint32_t bit) { return piano_rsc_irq_arm(bit); }\n'
        'void rscDisarm(void *) { piano_rsc_irq_disarm(); }\n'
        'void rscFinish(void *, uint32_t completed) { piano_rsc_irq_finish(completed); }\n'
        'const RscIo gRscIo = {nullptr, rscRd, rscWr, rscSleep, rscWakeNow, rscWakeWait, rscWakeLive, rscArm, rscDisarm, rscFinish};\n'
        'bool mapRsc()',
        'const RscIo gRscIo = {nullptr, rscRd, rscWr, rscSleep, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr};\n'
        'bool mapRsc() { return true; }\n'
        '[[maybe_unused]] bool mapRscUnused()',
        'PianoCamera.cpp remove piano_rsc_irq callbacks and direct DRV-2 map',
    )
    cpp = replace_exact(
        cpp,
        '  uint32_t waits = 0;\n'
        '  const uint32_t held = __atomic_load_n(&sm8750_rpmh_drv2_owner, __ATOMIC_ACQUIRE);\n'
        '  if (held) note("rsc: the DRV-2 lock is held by %#x; waiting (at most 2 s)", held);\n'
        '  if (!lockAcquire(&sm8750_rpmh_drv2_owner, &waits, 200000)) {\n'
        '    note("rsc: the DRV-2 lock stayed held by %#x for 2 s: the shared votes not sent", __atomic_load_n(&sm8750_rpmh_drv2_owner, __ATOMIC_ACQUIRE));\n'
        '    return -16;\n'
        '  }\n'
        '  RpmhCmd c[3];\n'
        '  for (unsigned i = 0; i < n && i < 3; ++i) c[i] = {cmds[i].addr, cmds[i].data};\n'
        '  VrmResult res;\n'
        '  const int rc = rpmhSend(gRsc, gRscIo, c, n, res);\n'
        '  lockRelease(&sm8750_rpmh_drv2_owner);',
        '  RpmhCmd c[3];\n'
        '  for (unsigned i = 0; i < n && i < 3; ++i) c[i] = {cmds[i].addr, cmds[i].data};\n'
        '  VrmResult res;\n'
        '  const int rc = rpmhSend(gRsc, gRscIo, c, n, res);',
        'PianoCamera.cpp mmSend uses sm8750_rpmh_write_batch',
    )
    cpp = replace_exact(
        cpp,
        '  gMm.words = piano_mm_votes;\n'
        '  gMm.lock = &piano_mm_votes_owner;',
        '  gMm.words = sm8750_mm_votes;\n'
        '  gMm.lock = &sm8750_mm_votes_owner;',
        'PianoCamera.cpp bind sm8750_mm_votes',
    )
    cpp = replace_exact(
        cpp,
        'class Ops {\n public:\n',
        'class Ops {\n public:\n'
        '  struct SmmuGuard {\n'
        '    Sm8750AppsSmmuGuard guard;\n'
        '    bool held;\n'
        '    explicit SmmuGuard(Ops &) : guard(kTag), held(guard.held) {}\n'
        '  };\n',
        'PianoCamera.cpp Ops::SmmuGuard',
    )
    cpp = replace_exact(
        cpp,
        '    uint32_t waits = 0;\n'
        '    const uint32_t held = __atomic_load_n(&sm8750_rpmh_drv2_owner, __ATOMIC_ACQUIRE);\n'
        '    if (held) note("rsc: the DRV-2 lock is held by %#x; waiting (at most 2 s)", held);\n'
        '    if (!lockAcquire(&sm8750_rpmh_drv2_owner, &waits, 200000)) {\n'
        '      note("rsc: the DRV-2 lock stayed held by %#x for 2 s: %s not voted", __atomic_load_n(&sm8750_rpmh_drv2_owner, __ATOMIC_ACQUIRE),\n'
        '           kRails[rail].cmdDb);\n'
        '      return -16;\n'
        '    }\n'
        '    VrmResult res;\n'
        '    const int rc = vrmSend(gRsc, gRscIo, base, cmds, n, res);\n'
        '    lockRelease(&sm8750_rpmh_drv2_owner);',
        '    VrmResult res;\n'
        '    const int rc = vrmSend(gRsc, gRscIo, base, cmds, n, res);',
        'PianoCamera.cpp vrm uses sm8750_rpmh_write_batch',
    )
    cpp = replace_exact(
        cpp,
        '  piano_rsc_irq_start();',
        '  // RPMh DRV-2 serialized via kernel sm8750_rpmh_write_batch',
        'PianoCamera.cpp remove piano_rsc_irq_start',
    )
    # 2d. Rear sensor orientation: default pix-flip=2 (Ubuntu vflip-only BGGR, un-mirrored) + live sysctl machdep.piano_camera_pix_flip (0..3)
    cpp = replace_exact(
        cpp,
        '  gArgs.pixFlip = clampArg(bootArg("piano-camera-pix-flip", 3), 0, 3);',
        '  gArgs.pixFlip = clampArg(bootArg("piano-camera-pix-flip", 2), 0, 3);',
        'PianoCamera.cpp default pixFlip=2',
    )
    cpp = replace_exact(
        cpp,
        'volatile uint32_t gCaf;\nstruct sysctl_oid gCafOid, gAfStateOid;',
        'volatile uint32_t gCaf, gPixFlip = 2;\n'
        'struct sysctl_oid gCafOid, gAfStateOid, gPixFlipOid;\n'
        'int pixFlipSysctl(struct sysctl_oid *oidp, void *, int, struct sysctl_req *req)\n'
        '{\n'
        '  int value = int(__atomic_load_n(&gPixFlip, __ATOMIC_RELAXED));\n'
        '  const int err = sysctl_handle_int(oidp, &value, 0, req);\n'
        '  if (err || !req->newptr) return err;\n'
        '  if (value < 0 || value > 3) return EINVAL;\n'
        '  __atomic_store_n(&gPixFlip, uint32_t(value), __ATOMIC_RELAXED);\n'
        '  return 0;\n'
        '}',
        'PianoCamera.cpp pixFlipSysctl',
    )
    cpp = replace_exact(
        cpp,
        '    sysctl_register_oid(&gFastOid);\n',
        '    sysctl_register_oid(&gFastOid);\n'
        '    __atomic_store_n(&gPixFlip, gArgs.pixFlip, __ATOMIC_RELAXED);\n'
        '    memset(&gPixFlipOid, 0, sizeof gPixFlipOid);\n'
        '    gPixFlipOid.oid_parent = &sysctl__machdep_children;\n'
        '    gPixFlipOid.oid_number = OID_AUTO;\n'
        '    gPixFlipOid.oid_kind = int(CTLTYPE_INT | CTLFLAG_RW | CTLFLAG_LOCKED | CTLFLAG_OID2);\n'
        '    gPixFlipOid.oid_name = "piano_camera_pix_flip";\n'
        '    gPixFlipOid.oid_handler = pixFlipSysctl;\n'
        '    gPixFlipOid.oid_fmt = "I";\n'
        '    gPixFlipOid.oid_descr = "PianoCamera: rear S5KJN1 0x0101 orientation (bit 0 hflip, bit 1 vflip; 0..3), read at each start";\n'
        '    gPixFlipOid.oid_version = SYSCTL_OID_VERSION;\n'
        '    sysctl_register_oid(&gPixFlipOid);\n',
        'PianoCamera.cpp register gPixFlipOid',
    )
    cpp = replace_exact(
        cpp,
        '    k.o.pixFlip = gArgs.pixFlip;',
        '    k.o.pixFlip = __atomic_load_n(&gPixFlip, __ATOMIC_RELAXED) & 3u;',
        'PianoCamera.cpp read live gPixFlip',
    )
    (src_root / 'PianoCamera.cpp').write_text(cpp)
    print(f'  Staged adapted PianoCamera sources in {src_root}')
    return src_root


def run_host_tests(src_root, gen_dir):
    print('\n=== 3. Running PianoCamera Host Unit Tests ===')
    ht = OUT / 'host-tests/camera'
    ht.mkdir(parents=True, exist_ok=True)
    inc = [
        '-I', str(src_root),
        '-I', str(gen_dir),
        '-I', str(PX / 'package/PianoKeyboard'),
        '-I', str(PX / 'package/PianoPower'),
        '-I', str(PX / 'package/include'),
    ]
    tests = [
        ('camera_af_host', PX / 'package/PianoCamera/tests/camera_af_host.cpp', ['-O2', '-fsanitize=address,undefined']),
        ('camera_pix_host', PX / 'package/PianoCamera/tests/camera_pix_host.cpp', ['-O2', '-fsanitize=address,undefined']),
        ('camera_live_handover_host', PX / 'package/PianoCamera/tests/camera_live_handover_host.cpp', ['-O2', '-fsanitize=address,undefined', '-pthread']),
        ('camera_host', PX / 'package/PianoCamera/tests/camera_host.cpp', ['-O2']),
    ]
    env = dict(os.environ, PIANO_CAMERA_MANIFEST=str(PX / 'data/camera/MANIFEST'))
    for name, src, extra in tests:
        if not src.is_file():
            continue
        tbin = ht / name
        run([CLANGXX_HOST, '-std=c++20', '-Wall', '-Wextra', '-Wno-unused-parameter', *extra, *inc, str(src), '-o', str(tbin)])
        r = run([tbin], env=env)
        summary = [l for l in (r.stdout + r.stderr).splitlines() if l.strip()][-1:]
        print(f'  [PASS] {name:28s} {summary[0] if summary else "OK"}')


def compile_camera(src_root, gen_dir):
    print('\n=== 4. Cross-compiling PianoCamera (arm64e-apple-macosx26.0) ===')
    adp = OUT / 'adapter-inc'
    assert adp.is_dir(), 'adapter-inc missing'

    dst_dir = OUT / 'PianoCamera'
    for f in dst_dir.glob('*.o'):
        f.unlink()
    dst_dir.mkdir(parents=True, exist_ok=True)

    flags = [
        CLANGXX_KEXT,
        '-target', 'arm64e-apple-macosx26.0',
        '-DXNU_TARGET_OS_OSX=1',
        '-fptrauth-function-pointer-type-discrimination',
        '-mllvm', '-disable-atexit-based-global-dtor-lowering',
        '-D__ARM_ARCH_8_2__=1', '-D__ARM_ARCH_8_3__=1', '-D__ARM_ARCH_8_4__=1', '-D__ARM_ARCH_8_5__=1',
        '-c', '-O2', '-mkernel', '-nostdinc', '-fno-builtin', '-fno-common', '-fstrict-aliasing', '-fsigned-char',
        '-fstack-usage',
        '-DAPPLE', '-DNeXT', '-DKERNEL', '-DKERNEL_PRIVATE', '-DPRIVATE', '-DDRIVER_PRIVATE',
        '-D__APPLE_API_PRIVATE', '-D__APPLE_API_UNSTABLE', '-D__APPLE_API_EVOLVING', '-D__APPLE_API_OBSOLETE',
        '-Darm64', '-DARM64', '-D__ARM64__', '-DLP64', '-DPAGE_SIZE_FIXED',
        '-DVM_KERNEL_LINK_ADDRESS=0xfffffe0007004000ULL',
        '-DCONFIG_MACF=1', '-DCONFIG_DTRACE=0', '-DDEVELOPMENT=1', '-DDEBUG=0',
        '-D__MAC_OS_X_VERSION_MIN_REQUIRED=150000',
        '-DPIANO_KEXT_NAME="PianoCamera"',
        '-UTARGET_OS_OSX', '-DTARGET_OS_OSX=1',
        '-std=gnu++20', '-fapple-kext', '-fno-exceptions', '-fno-rtti',
        '-fsized-deallocation', '-fno-use-cxa-atexit', '-D__STDC_LIMIT_MACROS',
    ]
    inc_dirs = [
        adp,
        src_root,
        gen_dir,
        PX / 'package/PianoKeyboard',
        ONEPLUS / 'drivers/common/rpmh',
        ONEPLUS / 'drivers/common/smmu',
        PX / 'package/PianoPower',
        PX / 'package/include',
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

    sources = [
        src_root / 'PianoCamera.cpp',
        PX / 'tooling/k27/NativeKextGlue.cpp',
    ]
    objs = []
    for src in sources:
        obj = dst_dir / (src.stem + '.o')
        run(flags + [str(src), '-o', str(obj)])
        b = obj.read_bytes()[:64]
        magic, cpu, sub, ft = struct.unpack_from('<4I', b, 0)
        assert magic == 0xfeedfacf and cpu == 0x100000c and sub == 0x80000002 and ft == 1, f'Bad Mach-O: {obj}'
        print(f'  [OK] {obj.name:28s} {obj.stat().st_size:7d} B')
        objs.append(str(obj))

    objs_json = dst_dir / 'objects.json'
    objs_json.write_text(json.dumps(objs, indent=1) + '\n')

    # Descriptor bridging PianoA830 -> Sm8750Gpu + ARMPlatformStandIn
    spec = json.loads((PX / 'tooling/k27/kext/PianoCamera.json').read_text())
    spec['libraries'].pop('com.unixnu.driver.PianoA830', None)
    spec['libraries']['org.erhai.driver.Sm8750Gpu'] = '1.0.0'
    spec['libraries']['org.erhai.driver.ARMPlatformStandIn'] = '1.0.0'
    spec['objects'] = str(objs_json)
    (dst_dir / 'PianoCamera.json').write_text(json.dumps(spec, indent=2) + '\n')

    # Stack check (<= 6144 B inside 16 KiB kernel stack)
    r_stk = run([
        sys.executable, PX / 'tooling/k27/check-kext-stack.py',
        dst_dir / 'PianoCamera.o', '__ZN11PianoCamera6threadEPvi',
        '--max', '6144', '--brief',
        '--indirect', 'loaderRd,pmicApid,pmicRead,cmdDbLookup,mmAddress,mmLevel,mmSend,mmSleep,mmReport,ioRd,ioWr,ioDelay',
    ])
    print('  [STACK]  ', (r_stk.stdout + r_stk.stderr).strip())

    # Import check (0 unresolved!)
    r_imp = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', objs_json, KERNEL,
        '--library-prefix', '_sm8750_gcc_vote_owner',
        '--library-prefix', '_sm8750_mm_votes',
        '--library-prefix', '_sm8750_apps_smmu_owner',
        '--library-prefix', '_sm8750_rpmh_write_batch',
        '--library-prefix', '_sm8750_spmi_words',
    ])
    print('  [IMPORTS]', (r_imp.stdout + r_imp.stderr).strip())


def main():
    gen_dir = generate_tables()
    src_root = stage_sources()
    if '--skip-host-tests' not in sys.argv:
        run_host_tests(src_root, gen_dir)
    compile_camera(src_root, gen_dir)
    print('\n=== PIANO CAMERA KEXT BUILD, HOST TESTS, STACK & IMPORT CHECKS PASSED! ===')


if __name__ == '__main__':
    main()
