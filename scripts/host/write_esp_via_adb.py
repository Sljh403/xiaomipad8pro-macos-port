import os
import subprocess, sys

ADB = r'C:\Program Files\platform-tools\adb.exe'
SERIAL = os.environ.get('DEVICE_SERIAL', '<DEVICE_SERIAL>')
SIMG = r'c:\antigravity work space\macos\out\v4g-persistent\esp-piano-macos-v4g.simg'
WANT_SIMG_SHA = '26c1edb01f35cfa94995b0e45be7bc2ac2b5a41d5cfda5b1f43d58f9369ce36a'
WANT_RAW_SHA  = 'a7038bc3645f8088500145031e9c404567b40ed06de51a35d68d19e655b1096c'

def adb(*args, timeout=180):
    r = subprocess.run([ADB, '-s', SERIAL, *args], capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()

print('=== 1. Pre-write safety & neighbor-partition hash check ===')
rc, pre = adb('shell',
    'set -e; '
    'test "$(readlink -f /dev/block/by-name/MACOS_ESP)" = "/dev/block/sda38"; '
    'test "$(blockdev --getsize64 /dev/block/sda38)" = "1073741824"; '
    'test "$(blockdev --getss /dev/block/sda38)" = "4096"; '
    'test "$(cat /sys/block/sda/sda38/start)" = "421066752"; '
    'test "$(cat /sys/block/sda/sda38/size)" = "2097152"; '
    'echo GPT_PRE=$(dd if=/dev/block/sda bs=4096 count=8 2>/dev/null | sha256sum | awk "{print \\$1}"); '
    'echo OS37_PRE=$(dd if=/dev/block/sda37 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}"); '
    'echo MAC39_PRE=$(dd if=/dev/block/sda39 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}")'
)
print(pre)
assert rc == 0, 'Pre-write safety gate FAILED!'

print('\n=== 2. Push verified sparse ESP image (108 MiB) to /tmp/esp.simg ===')
rc, out = adb('push', SIMG, '/tmp/esp.simg', timeout=180)
print(out)
assert rc == 0, 'adb push failed!'

print('\n=== 3. Verify sparse hash, expand via simg2img, verify raw 1 GiB hash ===')
rc, out = adb('shell',
    'set -e; '
    f'S=$(sha256sum /tmp/esp.simg | awk "{{print \\$1}}"); echo SIMG_SHA=$S; test "$S" = "{WANT_SIMG_SHA}"; '
    'rm -f /tmp/esp.raw; /system/bin/simg2img /tmp/esp.simg /tmp/esp.raw; '
    'SZ=$(stat -c %s /tmp/esp.raw); echo RAW_SIZE=$SZ; test "$SZ" = "1073741824"; '
    f'R=$(sha256sum /tmp/esp.raw | awk "{{print \\$1}}"); echo RAW_SHA=$R; test "$R" = "{WANT_RAW_SHA}"',
    timeout=180
)
print(out)
assert rc == 0, 'Sparse verify / simg2img failed!'

print('\n=== 4. Write ONLY /dev/block/sda38 (MACOS_ESP) with fsync ===')
rc, out = adb('shell',
    'set -e; '
    'dd if=/tmp/esp.raw of=/dev/block/sda38 bs=4M conv=fsync; '
    'sync; '
    'rm -f /tmp/esp.simg /tmp/esp.raw; '
    'echo 3 > /proc/sys/vm/drop_caches',
    timeout=180
)
print(out)
assert rc == 0, 'dd to sda38 failed!'

print('\n=== 5. Cold UFS read-back verification of sda38 + neighbor invariance ===')
rc, post = adb('shell',
    'set -e; '
    f'RB=$(sha256sum /dev/block/sda38 | awk "{{print \\$1}}"); echo SDA38_READBACK_SHA=$RB; test "$RB" = "{WANT_RAW_SHA}"; '
    'mkdir -p /tmp/mnt_esp; mount -t vfat -o ro /dev/block/sda38 /tmp/mnt_esp; '
    'ls -la /tmp/mnt_esp/EFI/UniXNU /tmp/mnt_esp/EFI/UniXNU/Payloads; '
    'umount /tmp/mnt_esp; rmdir /tmp/mnt_esp; '
    'echo GPT_POST=$(dd if=/dev/block/sda bs=4096 count=8 2>/dev/null | sha256sum | awk "{print \\$1}"); '
    'echo OS37_POST=$(dd if=/dev/block/sda37 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}"); '
    'echo MAC39_POST=$(dd if=/dev/block/sda39 bs=1M count=1 2>/dev/null | sha256sum | awk "{print \\$1}")',
    timeout=180
)
print(post)
assert rc == 0, 'Cold read-back verification FAILED!'

# Assert pre == post for GPT, sda37, sda39
def parse_kv(txt):
    d = {}
    for l in txt.splitlines():
        if '=' in l:
            k, v = l.split('=', 1)
            d[k.strip()] = v.strip()
    return d

p1, p2 = parse_kv(pre), parse_kv(post)
for name in ('GPT', 'OS37', 'MAC39'):
    assert p1[f'{name}_PRE'] == p2[f'{name}_POST'], f'{name} changed unexpectedly!'
    print(f'  [UNTOUCHED] {name}: {p1[f"{name}_PRE"]}')

print('\n=== MACOS_ESP (sda38) WRITE & FULL 1 GiB COLD READ-BACK VERIFICATION PASSED! ===')
