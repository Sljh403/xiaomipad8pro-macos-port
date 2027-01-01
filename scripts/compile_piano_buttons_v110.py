#!/usr/bin/env python3
"""Cross-compile v1.1.0 ErhaiButtons.piano.o for Xiaomi Pad 8 Pro (piano):
  - PON bit7=Power, PON bit6=VolDown, PM8550 GPIO6 bit0 (active-low)=VolUp (opposite of OnePlus erhai)
  - Power + VolDown screenshot combo (v1.1.0 KeyCombo.h, ERHAI_INPUT_NEAR_VOLUME_BIT=0x04)
  - Rotation-aware volume keys (0 deg landscape unswapped; swaps at 90/180 deg)
Never modifies upstream repos.
"""
import os
import runpy
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
ONEPLUS = WORK_ROOT / 'onepluspad-2pro-macos'
PORT = WORK_ROOT / 'piano-port'
STOCK_OBJ = PORT / 'work/prebuilt-kernel-v1.1.0/native-kexts/ErhaiButtons/ErhaiButtons.o'
BUILD_DIR = PORT / 'work/kext-build/ErhaiButtons-v110'
SRC_DIR = BUILD_DIR / 'src'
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


def main():
    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    SRC_DIR.mkdir(parents=True)

    inp_dir = ONEPLUS / 'drivers/soc/input/ErhaiButtons'
    for h in inp_dir.glob('*.h'):
        shutil.copyfile(h, SRC_DIR / h.name)

    # Xiaomi Pad 8 Pro (piano) physical key wiring:
    # PON KPDPWR (0x80)=Power, PON RESIN (0x40)=VolDown, PM8550 GPIO6 (0x01 active-low)=VolUp.
    # Power + VolDown (0x04) triggers screenshot (matching Xiaomi HyperOS & near-corner layout).
    (SRC_DIR / 'ErhaiInputBoard.h').write_text('''// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#define ERHAI_INPUT_PON_PPID 0x13u
#define ERHAI_INPUT_PON_POWER_BIT 0x80u
#define ERHAI_INPUT_PON_VOL_UP_BIT 0x0u
#define ERHAI_INPUT_PON_VOL_DOWN_BIT 0x40u
#define ERHAI_INPUT_GPIO_PPID 0x18du
#define ERHAI_INPUT_GPIO_VOL_DOWN_BIT 0x0u
#define ERHAI_INPUT_GPIO_VOL_UP_BIT 0x1u
#define ERHAI_INPUT_NEAR_VOLUME_BIT 0x4u
''')

    # Keep 0 deg landscape unswapped on Xiaomi Pad 8 Pro (swap at 90 and 180 deg)
    bh = (SRC_DIR / 'Buttons.h').read_text()
    old_swap = '      swapped = degrees == 0 || degrees == 270;'
    new_swap = '      swapped = degrees == 90 || degrees == 180;'
    assert bh.count(old_swap) == 1
    (SRC_DIR / 'Buttons.h').write_text(bh.replace(old_swap, new_swap, 1))

    # Stage ErhaiButtons.cpp (rewrite relative CallerPrivilege.h include to angle/search path)
    cpp = (inp_dir / 'ErhaiButtons.cpp').read_text()
    old_inc = '#include "../../../common/privilege/CallerPrivilege.h"'
    assert cpp.count(old_inc) == 1
    cpp = cpp.replace(old_inc, '#include <CallerPrivilege.h>', 1)
    (SRC_DIR / 'ErhaiButtons.cpp').write_text(cpp)

    comp_mod = runpy.run_path(str(PORT / 'compile-piano-touch-backlight.py'))
    inc_hid, adp = comp_mod['stage_headers']()
    comp_mod['compile_kext'](
        'ErhaiButtons-v110',
        [SRC_DIR / 'ErhaiButtons.cpp'],
        inc_hid, adp,
        extra_inc=[
            SRC_DIR,
            ONEPLUS / 'drivers/common/include',
            ONEPLUS / 'drivers/common/log',
            ONEPLUS / 'drivers/common/irq',
            ONEPLUS / 'drivers/common/spmi',
            ONEPLUS / 'drivers/common/power',
            ONEPLUS / 'drivers/common/display',
            ONEPLUS / 'drivers/common/touch',
            ONEPLUS / 'drivers/common/privilege',
        ],
        extra_def=['SM8750_KEXT_NAME="Buttons"', 'ERHAI_INPUT_BOARD=1'],
    )
    out_obj = BUILD_DIR / 'ErhaiButtons.o'
    piano_obj = BUILD_DIR / 'ErhaiButtons.piano.o'
    shutil.copyfile(out_obj, piano_obj)

    # Verify strict header, defined symbol parity, and PAC against stock v1.1.0 ErhaiButtons.o
    h_new = struct.unpack('<4I', piano_obj.read_bytes()[:16])
    h_old = struct.unpack('<4I', STOCK_OBJ.read_bytes()[:16])
    assert h_new == h_old, f'Mach-O header mismatch: {h_new} != {h_old}'
    def_old = {l.strip().split()[-1] for l in run([LLVM_NM, '-g', '--defined-only', STOCK_OBJ]).stdout.splitlines() if l.strip()}
    def_new = {l.strip().split()[-1] for l in run([LLVM_NM, '-g', '--defined-only', piano_obj]).stdout.splitlines() if l.strip()}
    missing = sorted(def_old - def_new)
    print(f'  [ErhaiButtons.piano.o] defined: stock={len(def_old)} new={len(def_new)} missing={missing}')
    assert not missing, f'Missing defined symbols: {missing}'
    dis = run([LLVM_OBJDUMP, '-d', piano_obj]).stdout
    assert 'pacibsp' in dis and ('autibsp' in dis or 'retab' in dis), 'Missing PAC!'
    print(f'ErhaiButtons.piano.o v1.1.0 COMPILED & ABI PARITY CHECK PASSED ({piano_obj.stat().st_size} B)!')


if __name__ == '__main__':
    main()
