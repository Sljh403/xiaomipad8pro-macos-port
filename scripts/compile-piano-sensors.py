#!/usr/bin/env python3
"""Adapt and cross-compile Xiaomi PianoSensors (ADSP SSC sensor hub + read-only persist ext4 preload
+ companion Sm8750Sensors bridge for prebuilt sm8750-rotated) into arm64e-apple-macosx26.0 kext objects."""
import os
import hashlib
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
PX = WORK_ROOT / 'UniXNU-xiaomipad8pro'
UX = WORK_ROOT / 'UniXNU'
PORT = WORK_ROOT / 'piano-port'
KERNEL = PORT / 'work/prebuilt-kernel/builder/out/k27/kernel.macho'
OUT = PORT / 'work/kext-build'
BASE_PACK = PORT / 'work/sensors-fw/piano-sensors-base.pack'

XNU_TREE = UX / 'out/piano/macos-27.3-26C5035r/piano_macos/tree'
XNU_HDR = XNU_TREE / 'build/xnu/obj/EXPORT_HDRS'
FAKEROOT = XNU_TREE / '.cache/fakeroot'

CLANG_KEXT = '/opt/unixnu-linux/llvm/bin/clang'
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


def generate_embedded_base_pack():
    print('=== 1. Generating Embedded PianoSensors Base Pack C Unit ===')
    assert BASE_PACK.is_file(), f'Missing base pack: {BASE_PACK}'
    data = BASE_PACK.read_bytes()
    assert data[:8] == b'SSCPACK1', f'Bad pack magic: {data[:8]!r}'
    sz = len(data)
    sha = hashlib.sha256(data).hexdigest()

    gen_dir = OUT / 'sensors-gen'
    gen_dir.mkdir(parents=True, exist_ok=True)
    c_path = gen_dir / 'PianoSensorsBasePack.c'
    c_path.write_text(
        '#include <stdint.h>\n'
        '__asm__(\n'
        '  ".section __TEXT,__const\\n"\n'
        '  ".p2align 3\\n"\n'
        '  ".globl _piano_sensors_base_pack\\n"\n'
        '  "_piano_sensors_base_pack:\\n"\n'
        f'  ".incbin \\"{BASE_PACK}\\"\\n"\n'
        '  ".p2align 3\\n"\n'
        '  ".globl _piano_sensors_base_pack_size\\n"\n'
        '  "_piano_sensors_base_pack_size:\\n"\n'
        f'  ".quad {sz}\\n"\n'
        ');\n'
    )
    print(f'  [EMBED] {BASE_PACK.name} {sz} B sha256={sha[:16]}... -> {c_path}')
    return gen_dir, c_path


def stage_adapted_sensors():
    print('\n=== 2. Staging Adapted PianoSensors Sources (MACOS_ESP + Embedded Base + Sm8750Sensors Bridge) ===')
    adp = OUT / 'adapter-inc-audio'
    assert adp.is_dir(), 'Run compile-piano-power-audio.py first so adapter-inc-audio exists!'

    ps = PX / 'package/PianoSensors'
    src_root = OUT / 'adapted-sensors-src'
    if src_root.exists():
        shutil.rmtree(src_root)
    dst_ps = src_root / 'PianoSensors'
    dst_ps.mkdir(parents=True)

    # 1. SensorsLoad.h -> search "MACOS_ESP" instead of "esp"
    sl_h = (ps / 'SensorsLoad.h').read_text()
    sl_old = '#define SL_PARTITION "esp"'
    sl_new = '#define SL_PARTITION "MACOS_ESP"'
    assert sl_h.count(sl_old) == 1, 'Expected exact 1 SL_PARTITION "esp" in SensorsLoad.h'
    (dst_ps / 'SensorsLoad.h').write_text(sl_h.replace(sl_old, sl_new, 1))

    # Copy all other TUs/headers referencing SensorsLoad.h so same-dir include resolves to MACOS_ESP!
    for fn in ('SensorsLoad.c', 'PersistExt4Pack.h'):
        shutil.copyfile(ps / fn, dst_ps / fn)

    # 2. Adapted PianoSensors.cpp
    cpp = (ps / 'PianoSensors.cpp').read_text()

    # 2a. Display power property -> NativeGopDisplay's "sm8750-display-power"
    disp_old = 'property(display, "piano-display-power", -1)'
    disp_new = 'property(display, "sm8750-display-power", -1)'
    assert cpp.count(disp_old) == 1, 'Expected exact 1 piano-display-power read in PianoSensors.cpp'
    cpp = cpp.replace(disp_old, disp_new, 1)

    # 2b. Accept sm8750-rotate alongside piano-rotate
    rot_old = (
        '  gArgs.rotateAgent = bootArg("piano-rotate", 0);          // piano-rotated exits at 0\n'
        '  gArgs.rotateTest = bootArg("piano-rotate-test", 0);      // 1: the agent takes its edges from a preference, not from here'
    )
    rot_new = (
        '  gArgs.rotateAgent = bootArg("piano-rotate", 0) ? bootArg("piano-rotate", 0) : bootArg("sm8750-rotate", 0);\n'
        '  gArgs.rotateTest = bootArg("piano-rotate-test", 0) || bootArg("sm8750-rotate-test", 0);'
    )
    assert cpp.count(rot_old) == 1, 'Expected exact 1 rotateAgent/rotateTest block in PianoSensors.cpp'
    cpp = cpp.replace(rot_old, rot_new, 1)

    # 2c. Embedded ROM base pack fallback + persist preload
    lp_old = (
        'void loadPack()\n'
        '{\n'
        '  const int carried = loadPackFromAddon();\n'
        '  int rc = carried < 0 ? loadPackFromEsp() : carried;\n'
        '  if (rc == SL_OK && gArgs.persist) rc = loadPersistPack(carried >= 0);\n'
        '  note("pack: %s", gPackText);\n'
        '  __atomic_store_n(&gPackState, rc, __ATOMIC_RELEASE);\n'
        '  wake(&gRpcEvents, kEvPack);\n'
        '}'
    )
    lp_new = (
        'extern "C" {\n'
        'extern const uint8_t piano_sensors_base_pack[];\n'
        'extern const uint64_t piano_sensors_base_pack_size;\n'
        '}\n'
        'int loadPackFromEmbedded()\n'
        '{\n'
        '  const uint64_t sz = piano_sensors_base_pack_size;\n'
        '  if (sz < SSP_HEADER || sz > SL_MAX_BYTES) return SL_INVALID;\n'
        '  uint8_t *buf = static_cast<uint8_t *>(IOMallocData(size_t(sz)));\n'
        '  if (!buf) return SL_READ;\n'
        '  memcpy(buf, piano_sensors_base_pack, size_t(sz));\n'
        '  SspPack table;\n'
        '  const int rc = sl_check(buf, uint32_t(sz), &table);\n'
        '  if (rc != SL_OK) {\n'
        '    IOFreeData(buf, size_t(sz));\n'
        '    snprintf(gPackText, sizeof gPackText, "%s (embedded ROM base)", sl_error_name(rc));\n'
        '    return rc;\n'
        '  }\n'
        '  gPack = buf;\n'
        '  gPackBytes = uint32_t(sz);\n'
        '  gPackBits = sl_contents(&table);\n'
        '  packOk(table, "embedded ROM base");\n'
        '  return SL_OK;\n'
        '}\n'
        'void loadPack()\n'
        '{\n'
        '  const int carried = loadPackFromAddon();\n'
        '  bool fromMem = carried >= 0;\n'
        '  int rc = carried < 0 ? loadPackFromEsp() : carried;\n'
        '  if (rc == SL_NOT_FOUND) {\n'
        '    rc = loadPackFromEmbedded();\n'
        '    if (rc == SL_OK) fromMem = true;\n'
        '  }\n'
        '  if (rc == SL_OK && gArgs.persist) rc = loadPersistPack(fromMem);\n'
        '  note("pack: %s", gPackText);\n'
        '  __atomic_store_n(&gPackState, rc, __ATOMIC_RELEASE);\n'
        '  wake(&gRpcEvents, kEvPack);\n'
        '}'
    )
    assert cpp.count(lp_old) == 1, 'Expected exact 1 loadPack() in PianoSensors.cpp'
    cpp = cpp.replace(lp_old, lp_new, 1)

    # 2d. Declare gErhaiSensorsBridge above ssPublish() and mirror edge/seq/notify
    pub_decl_old = 'void ssPublish(void *, const SsOutputs *o)'
    pub_decl_new = 'static IOService *gErhaiSensorsBridge = nullptr;\nvoid ssPublish(void *, const SsOutputs *o)'
    assert cpp.count(pub_decl_old) == 1, 'Expected exact 1 ssPublish() in PianoSensors.cpp'
    cpp = cpp.replace(pub_decl_old, pub_decl_new, 1)

    edge_old = '  gSelf->setProperty("piano-sensors-edge", ps_edge_name(o->edge));'
    edge_new = (
        '  gSelf->setProperty("piano-sensors-edge", ps_edge_name(o->edge));\n'
        '  if (gErhaiSensorsBridge) gErhaiSensorsBridge->setProperty("sm8750-sensors-edge", ps_edge_name(o->edge));'
    )
    assert cpp.count(edge_old) == 1, 'Expected exact 1 piano-sensors-edge setProperty in ssPublish()'
    cpp = cpp.replace(edge_old, edge_new, 1)

    seq_old = (
        '  gSelf->setProperty("piano-sensors-seq", o->seq, 64);\n'
        '  if (o->changed & SS_OUT_EDGE) gSelf->messageClients(kIOMessageServicePropertyChange);   // piano-rotated\'s interest notification'
    )
    seq_new = (
        '  gSelf->setProperty("piano-sensors-seq", o->seq, 64);\n'
        '  if (gErhaiSensorsBridge) {\n'
        '    gErhaiSensorsBridge->setProperty("sm8750-sensors-seq", o->seq, 64);\n'
        '    if (o->changed & SS_OUT_EDGE) gErhaiSensorsBridge->messageClients(kIOMessageServicePropertyChange);\n'
        '  }\n'
        '  if (o->changed & SS_OUT_EDGE) gSelf->messageClients(kIOMessageServicePropertyChange);   // piano-rotated\'s interest notification'
    )
    assert cpp.count(seq_old) == 1, 'Expected exact 1 piano-sensors-seq block in ssPublish()'
    cpp = cpp.replace(seq_old, seq_new, 1)

    # 2e. Define Sm8750Sensors companion IOService & attach/register in PianoSensors::start()
    cls_old = 'OSDefineMetaClassAndStructors(PianoSensors, IOService)'
    cls_new = (
        'OSDefineMetaClassAndStructors(PianoSensors, IOService)\n\n'
        '// Companion bridge matching OnePlus prebuilt sm8750-rotated ("Sm8750Sensors").\n'
        'class Sm8750Sensors : public IOService {\n'
        '  OSDeclareDefaultStructors(Sm8750Sensors)\n'
        '};\n'
        'OSDefineMetaClassAndStructors(Sm8750Sensors, IOService)'
    )
    assert cpp.count(cls_old) == 1, 'Expected exact 1 OSDefineMetaClassAndStructors(PianoSensors, IOService)'
    cpp = cpp.replace(cls_old, cls_new, 1)

    reg_old = (
        '  setProperty("piano-sensors", gArgs.level, 32);\n'
        '  registerService();   // consumers (PianoBacklight\'s automatic mode, piano-rotated) find the service by matching'
    )
    reg_new = (
        '  setProperty("piano-sensors", gArgs.level, 32);\n'
        '  registerService();   // consumers (PianoBacklight\'s automatic mode, piano-rotated) find the service by matching\n'
        '  if (Sm8750Sensors *br = OSTypeAlloc(Sm8750Sensors)) {\n'
        '    if (br->init() && br->attach(this)) {\n'
        '      br->setProperty("sm8750-sensors", gArgs.level, 32);\n'
        '      br->setProperty("sm8750-sensors-edge", ps_edge_name(PS_EDGE_NONE));\n'
        '      br->setProperty("sm8750-sensors-seq", 0ull, 64);\n'
        '      br->registerService();\n'
        '      gErhaiSensorsBridge = br;\n'
        '      note("bridge: registered Sm8750Sensors for sm8750-rotated");\n'
        '    } else {\n'
        '      br->release();\n'
        '    }\n'
        '  }'
    )
    assert cpp.count(reg_old) == 1, 'Expected exact 1 registerService() anchor in PianoSensors::start()'
    cpp = cpp.replace(reg_old, reg_new, 1)

    (dst_ps / 'PianoSensors.cpp').write_text(cpp)
    print(f'  Staged adapted sources in {dst_ps}')
    return adp, src_root


def common_kext_flags(is_cpp, adp, extra_inc=(), extra_def=(), kext_name='PianoSensors'):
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
    return flags


def compile_kext(name, sources, adp, extra_inc=(), extra_def=()):
    print(f'\n=== Cross-compiling {name} ({len(sources)} units, arm64e-apple-macosx26.0) ===')
    dst_dir = OUT / name
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True)
    objs = []
    for src in sources:
        src = Path(src)
        obj = dst_dir / (src.stem + '.o')
        is_cpp = src.suffix in ('.cpp', '.cc', '.cxx')
        cmd = common_kext_flags(is_cpp, adp, extra_inc=extra_inc, extra_def=extra_def, kext_name=name)
        cmd += [str(src), '-o', str(obj)]
        run(cmd)
        b = obj.read_bytes()[:64]
        magic, cpu, sub, ft = struct.unpack_from('<4I', b, 0)
        assert magic == 0xfeedfacf and cpu == 0x100000c and sub == 0x80000002 and ft == 1, \
            f'Bad Mach-O header in {obj}'
        print(f'  [OK] {obj.name:30s} {obj.stat().st_size:7d} B')
        objs.append(str(obj))
    objs_json = dst_dir / 'objects.json'
    objs_json.write_text(json.dumps(objs, indent=1) + '\n')
    return objs_json


def main():
    gen_dir, base_pack_c = generate_embedded_base_pack()
    adp, src_root = stage_adapted_sensors()

    ps = PX / 'package/PianoSensors'
    glue = PX / 'tooling/k27/NativeKextGlue.cpp'
    sources = [
        src_root / 'PianoSensors/PianoSensors.cpp',
        glue,
        ps / 'SensorsRpc.c',
        ps / 'SensorsArena.c',
        ps / 'SensorsPack.c',
        ps / 'SensorsSsc.c',
        ps / 'SensorsPb.c',
        ps / 'SensorsClient.c',
        ps / 'SensorsGuard.c',
        ps / 'SensorsPolicy.c',
        ps / 'SensorsFixed.c',
        ps / 'SensorsOrient.c',
        src_root / 'PianoSensors/SensorsLoad.c',
        ps / 'FatVolume.c',
        ps / 'SensorsStream.c',
        ps / 'SensorsAddon.c',
        ps / 'SensorsExtra.c',
        PX / 'package/PianoAuto/AutoStream.c',
        PX / 'package/PianoAuto/AutoLight.c',
        base_pack_c,
    ]
    objs_json = compile_kext(
        'PianoSensors',
        sources,
        adp,
        extra_inc=[src_root / 'PianoSensors', ps, PX / 'package/PianoAuto', PX / 'package/common', gen_dir],
    )

    # Stack check
    r_stk = run([
        sys.executable, PX / 'tooling/k27/check-kext-stack.py',
        OUT / 'PianoSensors/PianoSensors.o', '__ZN12PianoSensors3runEv', '--max', '10240', '--brief',
    ])
    print('  [STACK]', (r_stk.stdout + r_stk.stderr).strip())

    # Import check
    r_imp = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', objs_json, KERNEL,
        '--library-prefix', '_piano_adsp_',
        '--library-prefix', '_piano_qrtr_',
        '--library-prefix', '_native_ufs_part_',
    ])
    print('  [IMPORTS] PianoSensors:', (r_imp.stdout + r_imp.stderr).strip())

    # Verify required bridge strings in PianoSensors.o and MACOS_ESP in SensorsLoad.o
    ps_blob = (OUT / 'PianoSensors/PianoSensors.o').read_bytes()
    for needle in (b'Sm8750Sensors', b'sm8750-display-power', b'sm8750-sensors-edge', b'sm8750-sensors-seq', b'MACOS_ESP'):
        assert needle in ps_blob, f'Missing string {needle!r} in PianoSensors.o'
        print(f'  [STR] PianoSensors.o contains {needle.decode()}')

    print('\n=== PIANOSENSORS CROSS-COMPILE, STACK & IMPORT CHECKS PASSED! ===')


if __name__ == '__main__':
    main()
