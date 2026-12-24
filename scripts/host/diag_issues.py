import ctypes
from ctypes import wintypes
import datetime
import re
import time

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [
        ('ReadIntervalTimeout', wintypes.DWORD),
        ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
        ('ReadTotalTimeoutConstant', wintypes.DWORD),
        ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
        ('WriteTotalTimeoutConstant', wintypes.DWORD),
    ]


class DCB(ctypes.Structure):
    _fields_ = [
        ('DCBlength', wintypes.DWORD),
        ('BaudRate', wintypes.DWORD),
        ('fBits', wintypes.DWORD),
        ('wReserved', wintypes.WORD),
        ('XonLim', wintypes.WORD),
        ('XoffLim', wintypes.WORD),
        ('ByteSize', wintypes.BYTE),
        ('Parity', wintypes.BYTE),
        ('StopBits', wintypes.BYTE),
        ('XonChar', ctypes.c_char),
        ('XoffChar', ctypes.c_char),
        ('ErrorChar', ctypes.c_char),
        ('EofChar', ctypes.c_char),
        ('EvtChar', ctypes.c_char),
        ('wReserved1', ctypes.c_char),
    ]


class WinSerial:
    def __init__(self, port, read_timeout_ms=100):
        name = port if port.startswith('\\\\.\\') else f'\\\\.\\{port}'
        self.h = kernel32.CreateFileW(name, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
        if self.h == INVALID_HANDLE_VALUE:
            raise OSError(ctypes.get_last_error(), f'Cannot open {port}')
        dcb = DCB()
        dcb.DCBlength = ctypes.sizeof(DCB)
        if kernel32.GetCommState(self.h, ctypes.byref(dcb)):
            dcb.BaudRate = 115200
            dcb.ByteSize = 8
            dcb.Parity = 0
            dcb.StopBits = 0
            dcb.fBits = (dcb.fBits & ~0x3030) | 0x1010 | 0x0001
            kernel32.SetCommState(self.h, ctypes.byref(dcb))
        to = COMMTIMEOUTS(read_timeout_ms, 0, read_timeout_ms, 0, 1000)
        kernel32.SetCommTimeouts(self.h, ctypes.byref(to))

    def write(self, data: bytes) -> int:
        written = wintypes.DWORD(0)
        ok = kernel32.WriteFile(self.h, data, len(data), ctypes.byref(written), None)
        if not ok:
            raise OSError(ctypes.get_last_error(), 'WriteFile failed')
        return written.value

    def read(self, n=8192) -> bytes:
        buf = ctypes.create_string_buffer(n)
        got = wintypes.DWORD(0)
        ok = kernel32.ReadFile(self.h, buf, n, ctypes.byref(got), None)
        if not ok:
            return b''
        return buf.raw[:got.value]

    def close(self):
        if self.h and self.h != INVALID_HANDLE_VALUE:
            kernel32.CloseHandle(self.h)
            self.h = INVALID_HANDLE_VALUE


def run_cmd(ser, cmd, timeout=10.0):
    marker = f'__END_{int(time.time()*1000)}__'
    for _ in range(3):
        if not ser.read(4096):
            break
    ser.write(f'{cmd}\necho {marker}\n'.encode('utf-8'))
    buf = b''
    t0 = time.time()
    while time.time() - t0 < timeout:
        c = ser.read(8192)
        if c:
            buf += c
            if marker.encode() in buf:
                time.sleep(0.05)
                buf += ser.read(4096)
                break
    txt = buf.decode('utf-8', errors='replace')
    return re.sub(r'\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\r', '', txt)


def main():
    # 1. Extract all Sm8750Video V3/stage lines from boot-console.log
    print('=== BOOT LOG: Sm8750Video (first 80 lines) ===')
    raw = open(r'C:\Users\13524\.gemini\antigravity\brain\46d2ff76-3d3c-4560-9a36-ef29a4cbc9f8\scratch\boot-console.log', 'rb').read().decode('utf-8', errors='replace')
    vlines = [l for l in raw.splitlines() if 'Sm8750Video' in l]
    for l in vlines[:80]:
        print(l[:220])

    print('\n=== LIVE SHELL DIAG ===')
    ser = WinSerial('COM3', read_timeout_ms=150)
    try:
        # Check wcn7860-firmware LaunchDaemon, logs, and firmware directory
        print('--- WIFI FW FILES & LOGS ---')
        print(run_cmd(ser, 'ls -la /opt/erhai/share/wcn7860-firmware/ /opt/erhai/share/iris-firmware/ 2>&1; '
                           'ls -la /Library/LaunchDaemons/*erhai* /Library/LaunchDaemons/*wifi* /Library/LaunchDaemons/*wcn* /var/log/*wifi* /var/log/*wcn* /var/log/*erhai* /tmp/*wifi* /tmp/*wcn* 2>&1'))

        print('--- RUN wcn7860-firmware DIRECTLY ---')
        print(run_cmd(ser, 'cat /Library/LaunchDaemons/*wcn* /Library/LaunchDaemons/*wifi* 2>&1 | head -n 60'))
        print(run_cmd(ser, '/opt/erhai/libexec/wcn7860-firmware /opt/erhai/share/wcn7860-firmware 2>&1; echo "RC=$?"', timeout=15.0))

        # Check current temperature and what is burning CPU
        print('--- TEMP & TOP CPU ---')
        print(run_cmd(ser, 'ioreg -r -c Sm8750Thermal -l -w0 | grep -E "temp|cooling|cap|limit|skin|xo|throttl|profile"; ps -Ao pid,pcpu,time,comm -r | head -n 15'))

        # Sync exact UTC time and inspect dmesg for sm8750-rtc SDAM 0x72 write-back!
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        date_arg = now_utc.strftime('%m%d%H%M%Y.%S')
        print(f'--- SYNCING UTC TIME ({now_utc.isoformat()}) -> date -u {date_arg} ---')
        print(run_cmd(ser, f'date -u {date_arg}; date; dmesg | tail -n 30'))

        # Check Display rotation/properties
        print('--- DISPLAY IOREG ---')
        print(run_cmd(ser, 'ioreg -r -c NativeGopDisplay -l -w0 | head -n 60'))
    finally:
        ser.close()


if __name__ == '__main__':
    main()
