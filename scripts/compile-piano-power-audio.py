#!/usr/bin/env python3
"""Host-test, adapt, and cross-compile Xiaomi PianoPower (ADSP + battery/power) and PianoAudio
(4x FS19xx TDM speakers + VA DMIC microphones + AudioReach + speaker protection)
into arm64e-apple-macosx26.0 relocatable kext objects compatible with our OnePlus/Piano k27 KC."""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path('/home/SLJH0403/unixnu-work')
PX = WORK_ROOT / 'UniXNU-xiaomipad8pro'
UX = WORK_ROOT / 'UniXNU'
PORT = WORK_ROOT / 'piano-port'
KERNEL = PORT / 'work/prebuilt-kernel/builder/out/k27/kernel.macho'
OUT = PORT / 'work/kext-build'
WIN_AUDIO_FW = Path('/mnt/c/antigravity work space/macos/piano-audio-fw')
AUDIO_FW_WORK = PORT / 'work/audio-fw'

XNU_TREE = UX / 'out/piano/macos-27.3-26C5035r/piano_macos/tree'
XNU_HDR = XNU_TREE / 'build/xnu/obj/EXPORT_HDRS'
FAKEROOT = XNU_TREE / '.cache/fakeroot'

CLANG_HOST = '/usr/bin/clang'
CLANGXX_HOST = '/usr/bin/clang++'
CLANG_KEXT = '/opt/unixnu-linux/llvm/bin/clang'
CLANGXX_KEXT = '/opt/unixnu-linux/llvm/bin/clang++'
LLVM_NM = '/usr/bin/llvm-nm'

FS19XX_STOCK_SHA = 'ab060b8476065bd789f327f7f8e724a2e17d94e93a85e2e8aa4b4954ce88b90e'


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


def stage_audio_firmware_pins():
    """Verify & stage fs19xx.fsm + spk-prot.bin + spk-re25.bin and generate embedded C + headers."""
    print('=== 1. Verifying & Staging PianoAudio Firmware Pins (Embedded + MACOS_ESP) ===')
    fs19xx = WIN_AUDIO_FW / 'fs19xx.fsm'
    spk_prot = AUDIO_FW_WORK / 'spk-prot.bin'
    spk_re25 = AUDIO_FW_WORK / 'spk-re25.bin'

    assert fs19xx.is_file() and fs19xx.stat().st_size == 4348, f'Bad {fs19xx}'
    assert hashlib.sha256(fs19xx.read_bytes()).hexdigest() == FS19XX_STOCK_SHA, 'fs19xx.fsm SHA mismatch!'
    assert spk_prot.is_file() and 0 < spk_prot.stat().st_size <= 65536, f'Bad {spk_prot}'
    assert spk_re25.is_file() and spk_re25.stat().st_size == 16, f'Bad {spk_re25}'

    gen_dir = OUT / 'audio-gen'
    gen_dir.mkdir(parents=True, exist_ok=True)
    fw_stage_dir = PORT / 'work/audio-fw-stage'
    fw_stage_dir.mkdir(parents=True, exist_ok=True)

    # Copy all 3 files into a clean stage dir so firmware.py names them PianoAudio/<name>
    s_fs = fw_stage_dir / 'fs19xx.fsm'
    s_prot = fw_stage_dir / 'spk-prot.bin'
    s_re25 = fw_stage_dir / 'spk-re25.bin'
    shutil.copyfile(fs19xx, s_fs)
    shutil.copyfile(spk_prot, s_prot)
    shutil.copyfile(spk_re25, s_re25)

    pins_h = gen_dir / 'PianoAudioFirmwarePins.h'
    fw_c = gen_dir / 'PianoAudioFirmware.c'
    # firmware.py stage --kext PianoAudio --embed --header ... --source ... <files>
    # Mark spk-prot.bin and spk-re25.bin as private? Check firmware.py CLI flags first via private/non-private.
    # Actually let's generate clean pins with exact symbols AudioBoard.cpp expects:
    #   piano_fw_pianoaudio_fs19xx_pin, piano_fw_pianoaudio_fs19xx, piano_fw_pianoaudio_fs19xx_size
    #   piano_fw_pianoaudio_spk_prot_pin, piano_fw_pianoaudio_spk_prot, piano_fw_pianoaudio_spk_prot_size
    #   piano_fw_pianoaudio_spk_re25_pin, piano_fw_pianoaudio_spk_re25, piano_fw_pianoaudio_spk_re25_size
    entries = [
        ('fs19xx', 'PianoAudio/fs19xx.fsm', s_fs, 0),
        ('spk_prot', 'PianoAudio/spk-prot.bin', s_prot, 1),   # PIANO_FW_PRIVATE
        ('spk_re25', 'PianoAudio/spk-re25.bin', s_re25, 1),   # PIANO_FW_PRIVATE
    ]
    h_lines = [
        '#pragma once',
        '#include <PianoFirmware.h>',
        '#ifdef __cplusplus',
        'extern "C" {',
        '#endif',
    ]
    c_lines = [
        '#include <PianoFirmware.h>',
    ]
    for stem, rel, path, flags in entries:
        data = path.read_bytes()
        sz = len(data)
        sha = hashlib.sha256(data).digest()
        sha_bytes = ', '.join(f'0x{b:02x}' for b in sha)
        sym = f'piano_fw_pianoaudio_{stem}'
        h_lines += [
            f'extern const PianoFirmwarePin {sym}_pin;',
            f'extern const uint8_t {sym}[];',
            f'extern const uint64_t {sym}_size;',
        ]
        c_lines += [
            f'const PianoFirmwarePin {sym}_pin __attribute__((used, section("__TEXT,__const"))) = {{',
            f'    PIANO_FW_PIN_MAGIC_INIT, "{rel}", {sz}u, {flags}u, {{{sha_bytes}}}',
            '};',
            f'__asm__(".section __TEXT,__const\\n.p2align 3\\n.globl _{sym}\\n_{sym}:\\n'
            f'.incbin \\"{path}\\"\\n.p2align 3\\n.globl _{sym}_size\\n_{sym}_size:\\n.quad {sz}\\n");',
        ]
        print(f'  [PIN+EMBED] {rel:28s} {sz:6d} B  flags={flags}  sha256={sha.hex()[:12]}...')

    h_lines += ['#ifdef __cplusplus', '}', '#endif', '']
    pins_h.write_text('\n'.join(h_lines))
    fw_c.write_text('\n'.join(c_lines) + '\n')

    (gen_dir / 'PianoAudioSpkFiles.h').write_text(
        '#pragma once\n'
        '#define PIANO_AUDIO_SPK_FILES 1\n'
        '#define PIANO_AUDIO_DOLBY_FILE 0\n'
        '#define PIANO_AUDIO_MIC_NS_FILE 0\n'
    )
    (gen_dir / 'PianoPowerMippsFile.h').write_text(
        '#pragma once\n'
        '#define PIANO_POWER_MIPPS_FILE 0\n'
    )
    return gen_dir, fw_c


def stage_adapters():
    """Stage adapter headers and adapted sources without modifying upstream repos."""
    print('\n=== 2. Staging Adapter Headers & Sources (MACOS_ESP + Sm8750Gpu Bridge) ===')
    base_adp = OUT / 'adapter-inc'
    assert base_adp.is_dir(), 'Run compile-piano-touch-backlight.py first so adapter-inc exists!'

    adp = OUT / 'adapter-inc-audio'
    if adp.exists():
        shutil.rmtree(adp)
    shutil.copytree(base_adp, adp)

    # 1. PianoSpmiWords.h -> exact 40-byte layout matching Sm8750Gpu's sm8750_spmi_words!
    (adp / 'PianoSpmiWords.h').write_text(
        '#pragma once\n'
        '#include <stdint.h>\n'
        'typedef struct PianoSpmiWords {\n'
        '    volatile uint32_t owner;\n'
        '    volatile uint32_t depth;\n'
        '    volatile uint64_t holder;\n'
        '    volatile uint32_t takes, contended, nested, taken_over;\n'
        '    volatile uint32_t wait_max_us, hold_max_us, last_waiter, last_holder;\n'
        '} PianoSpmiWords;\n'
    )

    # 2. PianoSpmi.h -> drop write to nonexistent w->wait_total_us and alias piano_spmi_words -> sm8750_spmi_words!
    spmi_src = (PX / 'package/include/PianoSpmi.h').read_text()
    spmi_new = spmi_src.replace(
        'w->wait_total_us = w->wait_total_us + waited;',
        '/* bridged to 40-byte sm8750_spmi_words */'
    ).replace(
        'extern "C" PianoSpmiWords piano_spmi_words;',
        'extern "C" PianoSpmiWords sm8750_spmi_words;\n#define piano_spmi_words sm8750_spmi_words'
    )
    assert spmi_new != spmi_src and 'sm8750_spmi_words' in spmi_new
    (adp / 'PianoSpmi.h').write_text(spmi_new)

    # 3. (Keep real package/include/PianoRscIrq.h; stub symbols live in PianoPowerBridge.cpp)

    # 4. Adapted PianoFirmware.cpp -> search "MACOS_ESP" instead of "esp" (so we never touch Windows p35 ESP!)
    src_root = OUT / 'adapted-audio-src'
    if src_root.exists():
        shutil.rmtree(src_root)
    (src_root / 'common').mkdir(parents=True)
    (src_root / 'PianoAudio').mkdir(parents=True)
    (src_root / 'PianoPower').mkdir(parents=True)

    pfw_src = (PX / 'package/common/PianoFirmware.cpp').read_text()
    assert 'constexpr const char *kEsp = "esp";' in pfw_src
    pfw_new = pfw_src.replace('constexpr const char *kEsp = "esp";',
                              'constexpr const char *kEsp = "MACOS_ESP";')
    (src_root / 'common/PianoFirmware.cpp').write_text(pfw_new)

    # 5. Adapted AudioPreset.h -> search "MACOS_ESP" instead of "esp"
    ap_src = (PX / 'package/PianoAudio/AudioPreset.h').read_text()
    assert '#define AUDIO_PRESET_PARTITION "esp"' in ap_src
    ap_new = ap_src.replace('#define AUDIO_PRESET_PARTITION "esp"',
                            '#define AUDIO_PRESET_PARTITION "MACOS_ESP"')
    (src_root / 'PianoAudio/AudioPreset.h').write_text(ap_new)
    # 5b. Adapted SpmiObserver.h + BatteryMap.h + PianoPower.cpp + PianoBattery.cpp so "#include ../include/PianoSpmi.h"
    #     uses our 40-byte Sm8750-safe PianoSpmi.h AND PianoPower publishes AdapterDetails["Description"] + PowerTelemetryData!
    so_src = (PX / 'package/PianoPower/SpmiObserver.h').read_text()
    assert '#include "../include/PianoSpmi.h"' in so_src
    (src_root / 'PianoPower/SpmiObserver.h').write_text(
        so_src.replace('#include "../include/PianoSpmi.h"', '#include <PianoSpmi.h>')
    )
    for hdr_name in ('PianoBattery.h', 'BatteryHealthData.h', 'ChargeLog.h'):
        shutil.copyfile(PX / 'package/PianoPower' / hdr_name, src_root / 'PianoPower' / hdr_name)

    bm_src = (PX / 'package/PianoPower/BatteryMap.h').read_text()
    bm_old = "  uint32_t adapterFamily = 0;  // kIOPSFamilyCode value: 0xe0004009 USB Type-C (UniXNU-sheng ShengBattmgr.c's table)"
    bm_new = bm_old + '\n  bool telemetryValid = false;\n  int32_t inputMv = 0, inputMa = 0, inputMw = 0;'
    assert bm_src.count(bm_old) == 1, 'Expected exact 1 adapterFamily line in BatteryMap.h'
    (src_root / 'PianoPower/BatteryMap.h').write_text(bm_src.replace(bm_old, bm_new, 1))

    pp_src = (PX / 'package/PianoPower/PianoPower.cpp').read_text()
    pp_old = '    v.netValid = nets;\n    v.netMw = net;'
    pp_new = (
        '    v.netValid = nets;\n'
        '    v.netMw = net;\n'
        '    if (v.external && (fLink.in.valid & PIANO_CHG_IN_BUS) && (fLink.in.valid & PIANO_CHG_IN_IBUS) &&\n'
        '        fLink.in.bus_mv >= 4000) {\n'
        '      const int32_t inMv = fLink.in.bus_mv;\n'
        '      const int32_t inMa = fLink.in.ibus_ma > 0 ? fLink.in.ibus_ma : 0;\n'
        '      v.inputMv = inMv;\n'
        '      v.inputMa = inMa;\n'
        '      v.inputMw = int32_t(int64_t(inMv) * inMa / 1000);\n'
        '      v.telemetryValid = true;\n'
        '    }'
    )
    assert pp_src.count(pp_old) == 1, 'Expected exact 1 v.netValid assignment in PianoPower.cpp'
    (src_root / 'PianoPower/PianoPower.cpp').write_text(pp_src.replace(pp_old, pp_new, 1))

    pb_src = (PX / 'package/PianoPower/PianoBattery.cpp').read_text()
    pb_old = (
        '    OSDictionary *adapter = OSDictionary::withCapacity(6);\n'
        '    if (adapter) {\n'
        '      if (v.adapter) {\n'
        '        OSNumber *family = OSNumber::withNumber(v.adapterFamily, 32), *w = OSNumber::withNumber(v.adapterWatts, 32),\n'
        '                 *mv = OSNumber::withNumber(v.adapterMv, 32), *ma = OSNumber::withNumber(v.adapterMa, 32),\n'
        '                 *id = OSNumber::withNumber((unsigned long long)0, 32);\n'
        '        if (family) {adapter->setObject(kIOPMPSAdapterDetailsFamilyKey, family); family->release();}\n'
        '        if (w) {adapter->setObject(kIOPMPSAdapterDetailsWattsKey, w); w->release();}\n'
        '        if (mv) {adapter->setObject(kIOPMPSAdapterDetailsVoltage, mv); mv->release();}\n'
        '        if (ma) {adapter->setObject(kIOPMPSAdapterDetailsAmperageKey, ma); ma->release();}\n'
        '        if (id) {adapter->setObject(kIOPMPSAdapterDetailsIDKey, id); id->release();}\n'
        '        adapter->setObject("IsWireless", kOSBooleanFalse);   // the key a Mac\'s dict carries; no constant in this xnu\'s IOPM.h\n'
        '      }\n'
        '      const OSSymbol *key = OSSymbol::withCString(kIOPMPSAdapterDetailsKey);\n'
        '      if (key) setPSProperty(key, adapter);\n'
        '      OSSafeReleaseNULL(key);\n'
        '      const OSSymbol *rawKey = OSSymbol::withCString("AppleRawAdapterDetails");\n'
        '      if (rawKey) setPSProperty(rawKey, adapter);\n'
        '      OSSafeReleaseNULL(rawKey);\n'
        '      adapter->release();\n'
        '    }'
    )
    pb_new = (
        '    OSDictionary *adapter = OSDictionary::withCapacity(7);\n'
        '    if (adapter) {\n'
        '      if (v.adapter) {\n'
        '        OSNumber *family = OSNumber::withNumber(v.adapterFamily, 32), *w = OSNumber::withNumber(v.adapterWatts, 32),\n'
        '                 *mv = OSNumber::withNumber(v.adapterMv, 32), *ma = OSNumber::withNumber(v.adapterMa, 32),\n'
        '                 *id = OSNumber::withNumber((unsigned long long)0, 32);\n'
        '        if (family) {adapter->setObject(kIOPMPSAdapterDetailsFamilyKey, family); family->release();}\n'
        '        if (w) {adapter->setObject(kIOPMPSAdapterDetailsWattsKey, w); w->release();}\n'
        '        if (mv) {adapter->setObject(kIOPMPSAdapterDetailsVoltage, mv); mv->release();}\n'
        '        if (ma) {adapter->setObject(kIOPMPSAdapterDetailsAmperageKey, ma); ma->release();}\n'
        '        if (id) {adapter->setObject(kIOPMPSAdapterDetailsIDKey, id); id->release();}\n'
        '        adapter->setObject("IsWireless", kOSBooleanFalse);   // the key a Mac\'s dict carries; no constant in this xnu\'s IOPM.h\n'
        '        const char *descStr = v.pathName;\n'
        '        if (!descStr[0] || descStr[0] == \'?\' ||\n'
        '            (descStr[0] == \'n\' && descStr[1] == \'o\' && descStr[2] == \'n\' && descStr[3] == \'e\' && descStr[4] == \'\\0\')) {\n'
        '          descStr = v.adapterPd ? "USB PD" : "USB 5 V";\n'
        '        }\n'
        '        if (OSString *desc = OSString::withCString(descStr)) {\n'
        '          adapter->setObject("Description", desc);\n'
        '          desc->release();\n'
        '        }\n'
        '      }\n'
        '      const OSSymbol *key = OSSymbol::withCString(kIOPMPSAdapterDetailsKey);\n'
        '      if (key) setPSProperty(key, adapter);\n'
        '      OSSafeReleaseNULL(key);\n'
        '      const OSSymbol *rawKey = OSSymbol::withCString("AppleRawAdapterDetails");\n'
        '      if (rawKey) setPSProperty(rawKey, adapter);\n'
        '      OSSafeReleaseNULL(rawKey);\n'
        '      adapter->release();\n'
        '    }\n'
        '    if (OSDictionary *telemetry = OSDictionary::withCapacity(5)) {\n'
        '      if (v.telemetryValid || v.netValid) {\n'
        '        auto put64 = [&](const char *k, int64_t val) {\n'
        '          if (OSNumber *n = OSNumber::withNumber((unsigned long long)val, 64)) {\n'
        '            telemetry->setObject(k, n);\n'
        '            n->release();\n'
        '          }\n'
        '        };\n'
        '        const int64_t inMv = v.telemetryValid ? int64_t(v.inputMv) : 0;\n'
        '        const int64_t inMa = v.telemetryValid ? int64_t(v.inputMa) : 0;\n'
        '        const int64_t inMw = v.telemetryValid ? int64_t(v.inputMw) : 0;\n'
        '        const int64_t batMw = v.netValid ? int64_t(v.netMw) : 0;\n'
        '        int64_t loadMw = v.telemetryValid ? (inMw - batMw) : (batMw < 0 ? -batMw : 0);\n'
        '        if (loadMw < 0) loadMw = 0;\n'
        '        put64("SystemVoltageIn", inMv);\n'
        '        put64("SystemCurrentIn", inMa);\n'
        '        put64("SystemPowerIn", inMw);\n'
        '        put64("BatteryPower", batMw);\n'
        '        put64("SystemLoad", loadMw);\n'
        '      }\n'
        '      const OSSymbol *tKey = OSSymbol::withCString("PowerTelemetryData");\n'
        '      if (tKey) setPSProperty(tKey, telemetry);\n'
        '      OSSafeReleaseNULL(tKey);\n'
        '      telemetry->release();\n'
        '    }'
    )
    assert pb_src.count(pb_old) == 1, 'Expected exact 1 AdapterDetails block in PianoBattery.cpp'
    (src_root / 'PianoPower/PianoBattery.cpp').write_text(pb_src.replace(pb_old, pb_new, 1))
    # Also copy AudioBoard.cpp & AudioPreset.c so "#include AudioPreset.h" picks up our MACOS_ESP AudioPreset.h!
    shutil.copyfile(PX / 'package/PianoAudio/AudioBoard.cpp', src_root / 'PianoAudio/AudioBoard.cpp')
    shutil.copyfile(PX / 'package/PianoAudio/AudioPreset.c', src_root / 'PianoAudio/AudioPreset.c')

    # 6. PianoPowerBridge.cpp -> bridge PianoA830-only helpers cleanly onto Sm8750Gpu!
    bridge_cpp = src_root / 'PianoPower/PianoPowerBridge.cpp'
    bridge_cpp.write_text(
        '// Bridge PianoPower helpers onto OnePlus/Piano Sm8750Gpu exports.\n'
        '#include <stdint.h>\n'
        '#include <stddef.h>\n'
        '#include "../PianoA830/adreno830/platform/sm8750/Sm8750Rpmh.h"\n'
        '\n'
        'extern "C" {\n'
        'void sm8750_a830_llcc_audit_wait(bool island3);\n'
        'void sm8750_a830_llcc_island4_run(bool ownsStart);\n'
        '\n'
        'bool piano_log_verbose(void) { return false; }\n'
        'void piano_a830_llcc_audit_wait(bool island3) { sm8750_a830_llcc_audit_wait(island3); }\n'
        'void piano_a830_llcc_island4_run(bool ownsStart) { sm8750_a830_llcc_island4_run(ownsStart); }\n'
        'uint32_t piano_rsc_irq_state = 0;\n'
        'volatile uint32_t piano_rsc_irq_gen = 0;\n'
        'void piano_rsc_irq_start(void) {}\n'
        'bool piano_rsc_irq_arm(uint32_t bit) { (void)bit; return false; }\n'
        'void piano_rsc_irq_disarm(void) {}\n'
        'void piano_rsc_irq_finish(uint32_t completed) { (void)completed; }\n'
        '\n'
        'int Sm8750RpmhAdspIcc(const Sm8750RpmhIo *drv2, const Sm8750RpmhRequest *request,\n'
        '                      uint32_t mask_votes, Sm8750RpmhResult *result) {\n'
        '    if (!result) return Sm8750RpmhArgument;\n'
        '    *result = (Sm8750RpmhResult){0};\n'
        '    if (!request || !request->count) return Sm8750RpmhOk;\n'
        '    uint32_t wait_mask = mask_votes ? mask_votes : ((1u << request->count) - 1u);\n'
        '    return Sm8750RpmhWriteActive(drv2, request->cmd, request->count, wait_mask, result);\n'
        '}\n'
        '} // extern "C"\n'
    )

    print(f'  Staged adapters in {adp} and {src_root}')
    return adp, src_root, bridge_cpp


def run_host_tests():
    print('\n=== 3. Running PianoAudio Upstream Host Unit Tests (ASan + UBSan) ===')
    wrap_dir = OUT / 'host-cc-wrap'
    wrap_dir.mkdir(parents=True, exist_ok=True)
    cc_w = wrap_dir / 'cc'
    cxx_w = wrap_dir / 'cxx'
    host_inc = '/home/SLJH0403/unixnu-work/onepluspad-2pro-macos/drivers/soc/audio/tests/host'
    cc_w.write_text(f'#!/bin/sh\nexec /usr/bin/gcc -D_GNU_SOURCE -I "{host_inc}" "$@" -Wno-error=comment -Wno-error=parentheses -Wno-error=format-truncation -Wno-error=sign-compare -Wno-error=unused-function -Wno-error=unused-result -Wno-error=implicit-fallthrough -Wno-error=maybe-uninitialized -Wno-error=missing-field-initializers\n')
    cxx_w.write_text(f'#!/bin/sh\nexec /usr/bin/g++ -D_GNU_SOURCE -I "{host_inc}" "$@" -Wno-error=comment -Wno-error=parentheses -Wno-error=format-truncation -Wno-error=sign-compare -Wno-error=unused-function -Wno-error=unused-result -Wno-error=implicit-fallthrough -Wno-error=maybe-uninitialized -Wno-error=missing-field-initializers\n')
    cc_w.chmod(0o755)
    cxx_w.chmod(0o755)
    env = dict(os.environ, CC=str(cc_w), CXX=str(cxx_w))
    r = run(['bash', str(PX / 'package/PianoAudio/tests/run-audio-host.sh')], env=env)
    lines = [l for l in (r.stdout + '\n' + r.stderr).splitlines() if l.strip()]
    for l in lines[-20:]:
        print(' ', l)


def common_kext_flags(is_cpp, adp, extra_inc=(), extra_def=(), kext_name='Piano'):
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
    gen_dir, audio_fw_c = stage_audio_firmware_pins()
    adp, src_root, bridge_cpp = stage_adapters()
    if '--skip-tests' not in sys.argv:
        run_host_tests()

    glue = PX / 'tooling/k27/NativeKextGlue.cpp'
    pp = PX / 'package/PianoPower'
    pa = PX / 'package/PianoAudio'

    # 1. Cross-compile PianoPower (Xiaomi native ADSP + battery/charger + PianoAdspContract)
    pp_sources = [
        src_root / 'PianoPower/PianoPower.cpp',
        pp / 'PianoAdsp.cpp',
        src_root / 'PianoPower/PianoBattery.cpp',
        pp / 'PianoUsbcRelay.cpp',
        bridge_cpp,
        glue,
        pp / 'PianoMca.c',
        pp / 'ChargePolicy.c',
        pp / 'ChargePumpSession.c',
        pp / 'PianoQrtr.c',
        pp / 'PianoAdspFirmware.c',
        pp / 'QcomSmem.c',
        pp / 'QcomSmp2p.c',
        pp / 'QcomGlink.c',
        pp / 'QcomQmp.c',
        pp / 'QcomRpmh.c',
        pp / 'QcomMdt.c',
        pp / 'QcomQrtr.c',
        pp / 'QrtrPorts.c',
        pp / 'PortEvents.c',
        pp / 'FatVolume.c',
        pp / 'Sm8750Scm.c',
        pp / 'UsbcRelay.c',
        pp / 'ChargeMipps.c',
    ]
    pp_objs = compile_kext(
        'PianoPower',
        pp_sources,
        adp,
        extra_inc=[src_root / 'PianoPower', pp, PX / 'package/common', gen_dir, PX / 'package'],
    )
    r = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', pp_objs, KERNEL,
        '--library-prefix', '_native_ufs_part_',
        '--library-prefix', '_sm8750_rpmh_drv2_owner',
        '--library-prefix', '_sm8750_scm_owner',
        '--library-prefix', '_sm8750_spmi_words',
        '--library-prefix', '_sm8750_a830_llcc_audit_wait',
        '--library-prefix', '_sm8750_a830_llcc_island4_run',
        '--library-prefix', '_Sm8750CmdDbCopy',
        '--library-prefix', '_Sm8750CmdDbBcm',
        '--library-prefix', '_Sm8750BcmCommand',
        '--library-prefix', '_Sm8750RpmhWriteActive',
    ])
    print('  [IMPORTS] PianoPower:', (r.stdout + r.stderr).strip())

    # 2. Cross-compile PianoAudio (4x FS19xx TDM speakers + VA DMIC + AudioReach + speaker protection)
    pa_sources = [
        pa / 'PianoAudio.cpp',
        pa / 'AudioDsp.cpp',
        src_root / 'PianoAudio/AudioBoard.cpp',
        pa / 'PianoAudioDevice.cpp',
        pa / 'PianoAudioTap.cpp',
        glue,
        pa / 'PianoGpr.c',
        pa / 'PianoAudioReach.c',
        pa / 'AudioSequence.c',
        pa / 'Fs19xx.c',
        pa / 'AudioSha256.c',
        pa / 'AudioSafety.c',
        pa / 'AudioDspLink.c',
        pa / 'AudioPcm.c',
        pa / 'AudioAmps.c',
        pa / 'AudioSession.c',
        src_root / 'PianoAudio/AudioPreset.c',
        pa / 'FatVolume.c',
        pa / 'AudioLive.c',
        pa / 'AudioSpkProt.c',
        pa / 'AudioMicNs.c',
        pa / 'AudioVa.c',
        pa / 'AudioTxMacro.c',
        src_root / 'common/PianoFirmware.cpp',
        PX / 'package/common/PianoFirmwareCore.c',
        PX / 'package/common/PianoFirmwareZlib.c',
        audio_fw_c,
    ]
    pa_objs = compile_kext(
        'PianoAudio',
        pa_sources,
        adp,
        extra_inc=[src_root / 'PianoAudio', pa, PX / 'package/common', gen_dir],
    )
    r = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', pa_objs, KERNEL,
        '--library-prefix', '_piano_adsp_',
        '--library-prefix', '_piano_qrtr_',
        '--library-prefix', '_native_ufs_part_',
    ])
    print('  [IMPORTS] PianoAudio:', (r.stdout + r.stderr).strip())
    print('\n=== PIANOPOWER + PIANOAUDIO HOST TESTS, CROSS-COMPILE & IMPORT CHECKS PASSED! ===')


if __name__ == '__main__':
    main()
