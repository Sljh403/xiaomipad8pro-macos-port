import os
import sys, time, subprocess
from pathlib import Path
sys.path.insert(0, os.environ.get('SCRATCH_DIR', str(Path(__file__).resolve().parent)))
from diag_issues import WinSerial, run_cmd

ADB = r'C:\Program Files\platform-tools\adb.exe'
FB = r'C:\Program Files\platform-tools\fastboot.exe'
SERIAL = os.environ.get('DEVICE_SERIAL', '<DEVICE_SERIAL>')
BOOT_V2 = r'c:\antigravity work space\macos\out\v4g-persistent\boot-piano-macos-v4g-esp-v2.img'

def fb(*args, timeout=60):
    r = subprocess.run([FB, '-s', SERIAL, *args], capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()

def list_com_ports():
    r = subprocess.run(
        ['powershell', '-NoProfile', '-Command', '[System.IO.Ports.SerialPort]::GetPortNames()'],
        capture_output=True, text=True, timeout=10
    )
    return [p.strip() for p in r.stdout.splitlines() if p.strip()]

print('=== 1. Rebooting from Recovery to ABL fastboot ===')
subprocess.run([ADB, '-s', SERIAL, 'reboot', 'bootloader'], check=True, timeout=20)

print('=== 2. Waiting for ABL fastboot ===')
fb_ok = False
for _ in range(40):
    time.sleep(0.5)
    r = subprocess.run([FB, 'devices'], capture_output=True, text=True, timeout=5)
    if SERIAL in r.stdout:
        rc1, o1 = fb('getvar', 'is-userspace', timeout=10)
        rc2, o2 = fb('getvar', 'product', timeout=10)
        print(o1, '|', o2)
        if rc1 == 0 and 'is-userspace: no' in o1 and rc2 == 0 and 'product: piano' in o2:
            fb_ok = True
            break
if not fb_ok:
    print('ERROR: Failed to enter ABL fastboot!')
    sys.exit(1)

print('\n=== 3. Non-destructive fastboot boot with tiny 3.29 MiB UEFI-only v2 image ===')
rc, out = fb('boot', BOOT_V2, timeout=60)
print(out)
if rc != 0:
    print('ERROR: fastboot boot failed!')
    sys.exit(2)

print('\n=== 4. Waiting for macOS COM3 root shell (UEFI 3s menu + loading 159 MiB payloads from MACOS_ESP) ===')
t0 = time.time()
s = None
while time.time() - t0 < 120:
    if 'COM3' in list_com_ports():
        time.sleep(1.0)
        try:
            s = WinSerial('COM3')
            probe = run_cmd(s, 'echo ESP_BOOT_VERIFIED', timeout=8)
            if 'ESP_BOOT_VERIFIED' in probe:
                print(f'COM3 ready after {time.time()-t0:.1f}s!')
                break
            s.close()
            s = None
        except Exception:
            s = None
    time.sleep(1.0)

if not s:
    print('ERROR: Timed out waiting for COM3 after ESP boot!')
    sys.exit(3)

try:
    time.sleep(6.0)
    print('\n=== 5. Verify v4g booted cleanly from MACOS_ESP ===')
    out = run_cmd(s,
        'sysctl kern.bootargs machdep.sm8750_policy machdep.piano_touch_native; '
        'ps aux | grep piano-display-sleep | grep -v grep; '
        'ioreg -r -c NativeGopDisplay -d 1 | grep -E "sm8750-display-power|frames-shown"; '
        'ioreg -r -c AppleARMBacklight -d 1 | grep -iE "piano|brightness|power" | head -n 10; '
        'ifconfig en0 2>/dev/null | head -n 4',
        timeout=15)
    print(out)
finally:
    s.close()
