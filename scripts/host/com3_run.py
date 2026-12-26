#!/usr/bin/env python3
"""Run a single command over the tablet's USB CDC root shell (COM3) and print clean output."""
import re
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import diag_issues

diag_issues.kernel32.CreateFileW.restype = wintypes.HANDLE


def main():
    cmd = sys.stdin.read().strip() if (len(sys.argv) < 2 or sys.argv[1] == '-') else sys.argv[1]
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 20.0
    port = sys.argv[3] if len(sys.argv) > 3 else 'COM3'
    ser = diag_issues.WinSerial(port, 150)
    try:
        ser.write(b'\x03\x03\n')
        time.sleep(0.35)
        ser.read(8192)
        tag = str(int(time.time() * 1000) % 99999)
        marker = f'__Q{tag}__'
        cmd_marker = f'__Q""{tag}__'
        line = f'{cmd}; echo {cmd_marker}\n'.encode('utf-8')
        for i in range(0, len(line), 32):
            ser.write(line[i:i + 32])
            time.sleep(0.025)
        buf = b''
        t0 = time.time()
        while time.time() - t0 < timeout:
            chunk = ser.read(8192)
            if chunk:
                buf += chunk
                if marker.encode() in buf:
                    time.sleep(0.06)
                    buf += ser.read(4096)
                    break
            else:
                time.sleep(0.03)
        cleaned = re.sub(
            r'\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\r',
            '',
            buf.decode('utf-8', 'replace'),
        ).strip()
        print(cleaned)
    finally:
        ser.close()


if __name__ == '__main__':
    main()
