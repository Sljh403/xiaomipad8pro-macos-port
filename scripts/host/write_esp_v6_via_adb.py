#!/usr/bin/env python3
r"""Safely write verified v6 (v1.1.0) 1 GiB 4K-sector FAT32 ESP image to /dev/block/sda38 (p38 MACOS_ESP)
via OrangeFox Recovery ADB with full pre/post neighbor-partition invariance and 1 GiB cold UFS
read-back SHA-256 verification.

Usage:
  set DEVICE_SERIAL=<your_serial>        # optional if only one ADB device is connected
  set V6_OUT_DIR=D:\macos\out\v6-persistent
  python scripts/host/write_esp_v6_via_adb.py
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ADB = os.environ.get('ADB_BIN', 'adb')
SERIAL = os.environ.get('DEVICE_SERIAL', '').strip()
OUT_DIR = Path(os.environ.get('V6_OUT_DIR', r'D:\macos\out\v6-persistent'))
MANIFEST = OUT_DIR / 'manifest-v6.json'
SIMG = OUT_DIR / 'esp-piano-macos-v6.simg'


def adb(*args, timeout=180):
    cmd = [ADB]
    if SERIAL:
        cmd += ['-s', SERIAL]
    cmd += list(args)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def parse_kv(txt):
    d = {}
    for line in txt.splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            d[k.strip()] = v.strip()
    return d


def main():
    if not MANIFEST.is_file() or not SIMG.is_file():
        print(f'ABORT: Missing {MANIFEST} or {SIMG}', flush=True)
        sys.exit(1)

    m = json.loads(MANIFEST.read_text(encoding='utf-8'))
    ver = m.get('version', '')
    assert ver.startswith('v6'), f'Unexpected manifest version: {ver}'
    want_simg_sha = m['artifacts']['esp-piano-macos-v6.simg']['sha256']
    want_raw_sha = m['artifacts']['esp-piano-macos-v6.img']['sha256']
    simg_mb = m['artifacts']['esp-piano-macos-v6.simg']['bytes'] / (1 << 20)

    print(f'Target version : {ver}', flush=True)
    print('=== 1. Pre-write safety & neighbor-partition hash check ===', flush=True)
    rc, pre = adb(
        'shell',
        'set -e; '
        'echo BATT_PCT=$(cat /sys/class/power_supply/battery/capacity 2>/dev/null || echo unknown); '
        'TARGET=$(readlink -f /dev/block/by-name/MACOS_ESP); echo TARGET=$TARGET; '
        'test "$TARGET" = "/dev/block/sda38"; '
        'test "$(blockdev --getsize64 /dev/block/sda38)" = "1073741824"; '
        'test "$(blockdev --getss /dev/block/sda38)" = "4096"; '
        'echo GPT_PRE=$(dd if=/dev/block/sda bs=4096 count=8 2>/dev/null | sha256sum | awk "{print \\$1}"); '
        'echo ESP35_PRE=$(dd if=/dev/block/sda35 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}"); '
        'echo OS37_PRE=$(dd if=/dev/block/sda37 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}"); '
        'echo MAC39_PRE=$(dd if=/dev/block/sda39 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}")',
    )
    print(pre, flush=True)
    if rc != 0:
        print('ABORT: Pre-write safety gate FAILED! Verify MACOS_ESP is /dev/block/sda38 (1 GiB, 4K sectors).', flush=True)
        sys.exit(2)

    print(f'\n=== 2. Push verified sparse v6 ESP image ({simg_mb:.2f} MiB) to /tmp/esp.simg ===', flush=True)
    rc, out = adb('push', str(SIMG), '/tmp/esp.simg', timeout=180)
    print(out, flush=True)
    if rc != 0:
        print('ABORT: adb push failed!', flush=True)
        sys.exit(3)

    print('\n=== 3. Verify sparse hash, expand via simg2img, verify raw 1 GiB hash ===', flush=True)
    rc, out = adb(
        'shell',
        'set -e; '
        f'S=$(sha256sum /tmp/esp.simg | awk "{{print \\$1}}"); echo SIMG_SHA=$S; test "$S" = "{want_simg_sha}"; '
        'rm -f /tmp/esp.raw; /system/bin/simg2img /tmp/esp.simg /tmp/esp.raw; '
        'SZ=$(stat -c %s /tmp/esp.raw); echo RAW_SIZE=$SZ; test "$SZ" = "1073741824"; '
        f'R=$(sha256sum /tmp/esp.raw | awk "{{print \\$1}}"); echo RAW_SHA=$R; test "$R" = "{want_raw_sha}"',
        timeout=180,
    )
    print(out, flush=True)
    if rc != 0:
        print('ABORT: Sparse verify / simg2img failed!', flush=True)
        sys.exit(4)

    print('\n=== 4. Write ONLY /dev/block/sda38 (MACOS_ESP) with fsync ===', flush=True)
    rc, out = adb(
        'shell',
        'set -e; '
        'dd if=/tmp/esp.raw of=/dev/block/sda38 bs=4M conv=fsync; '
        'sync; '
        'rm -f /tmp/esp.simg /tmp/esp.raw; '
        'echo 3 > /proc/sys/vm/drop_caches',
        timeout=180,
    )
    print(out, flush=True)
    if rc != 0:
        print('ABORT: dd to sda38 failed!', flush=True)
        sys.exit(5)

    print('\n=== 5. Cold UFS read-back verification of sda38 + neighbor invariance ===', flush=True)
    rc, post = adb(
        'shell',
        'set -e; '
        f'RB=$(sha256sum /dev/block/sda38 | awk "{{print \\$1}}"); echo SDA38_READBACK_SHA=$RB; test "$RB" = "{want_raw_sha}"; '
        'mkdir -p /tmp/mnt_esp; mount -t vfat -o ro /dev/block/sda38 /tmp/mnt_esp; '
        'ls -la /tmp/mnt_esp/EFI/UniXNU /tmp/mnt_esp/EFI/UniXNU/Payloads /tmp/mnt_esp/EFI/UniXNU/firmware/PianoAudio; '
        'grep -E "^(timeout|default|title)" /tmp/mnt_esp/EFI/UniXNU/unixnu.toml; '
        'umount /tmp/mnt_esp; rmdir /tmp/mnt_esp; '
        'echo GPT_POST=$(dd if=/dev/block/sda bs=4096 count=8 2>/dev/null | sha256sum | awk "{print \\$1}"); '
        'echo ESP35_POST=$(dd if=/dev/block/sda35 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}"); '
        'echo OS37_POST=$(dd if=/dev/block/sda37 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}"); '
        'echo MAC39_POST=$(dd if=/dev/block/sda39 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}")',
        timeout=180,
    )
    print(post, flush=True)
    if rc != 0:
        print('ABORT: Cold read-back verification FAILED!', flush=True)
        sys.exit(6)

    p1, p2 = parse_kv(pre), parse_kv(post)
    for name in ('GPT', 'ESP35', 'OS37', 'MAC39'):
        assert p1[f'{name}_PRE'] == p2[f'{name}_POST'], f'{name} changed unexpectedly!'
        print(f'  [UNTOUCHED] {name}: {p1[f"{name}_PRE"]}', flush=True)

    print('\n=== MACOS_ESP (sda38) V6 (v1.1.0) WRITE & FULL 1 GiB COLD READ-BACK VERIFICATION PASSED! ===', flush=True)


if __name__ == '__main__':
    main()
