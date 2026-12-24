#!/usr/bin/env python3
"""Windows PC USB-C Mouse/Trackpad & Keyboard controller for Xiaomi Pad 8 Pro native macOS.

Zero external dependencies (pure Python 3 stdlib: ctypes Win32 serial + tkinter).
Connects directly to Sm8750Dwc3 (VID_1209 PID_0001):
  - MI_00 (Port 0): Kernel Console / Debug Monitor
  - MI_02 (Port 1): macOS Root Shell (/bin/zsh)
  - MI_04 (Port 2): Native macOS HID Pointer & Keyboard (sm8750-usb-hid=1)

Usage:
  python piano-usb-control.py            # Auto-detect COM port & open live Trackpad/Keyboard GUI
  python piano-usb-control.py --list     # List detected Xiaomi Pad 8 Pro USB serial ports
  python piano-usb-control.py --port COM7 # Connect Trackpad/Keyboard GUI to specific COM port
  python piano-usb-control.py --shell    # Interactive root shell on Port 1 (MI_02)
  python piano-usb-control.py --console  # Live kernel console on Port 0 (MI_00)
"""
import argparse
import ctypes
from ctypes import wintypes
import re
import subprocess
import sys
import threading
import time

# ---- Win32 Serial (zero pyserial dependency) ----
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
        ('wReserved1', wintypes.WORD),
    ]


class WinSerial:
    def __init__(self, port, read_timeout_ms=50):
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
            # Enable DTR (bit 4=0x10) and RTS (bit 12=0x1000) so Sm8750Dwc3 sees active host line state!
            dcb.fBits = (dcb.fBits & ~0x3030) | 0x1010 | 0x0001
            kernel32.SetCommState(self.h, ctypes.byref(dcb))
        to = COMMTIMEOUTS(read_timeout_ms, 0, read_timeout_ms, 0, 500)
        kernel32.SetCommTimeouts(self.h, ctypes.byref(to))

    def write(self, data: bytes) -> int:
        written = wintypes.DWORD(0)
        ok = kernel32.WriteFile(self.h, data, len(data), ctypes.byref(written), None)
        if not ok:
            raise OSError(ctypes.get_last_error(), 'WriteFile failed')
        return written.value

    def read(self, n=4096) -> bytes:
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


def detect_piano_ports():
    """Find VID_1209&PID_0001 CDC-ACM COM ports mapped by MI_00 (console), MI_02 (shell), MI_04 (hid)."""
    ps = (
        "Get-CimInstance Win32_PnPEntity | "
        "Where-Object { $_.PNPDeviceID -like '*VID_1209*PID_0001*' -and $_.Name -match 'COM\\d+' } | "
        "ForEach-Object { \"$($_.PNPDeviceID)|$($_.Name)\" }"
    )
    r = subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True)
    ports = {}
    for line in r.stdout.splitlines():
        if '|' not in line:
            continue
        pnp, name = line.split('|', 1)
        m_com = re.search(r'\((COM\d+)\)', name)
        m_mi = re.search(r'MI_(\d\d)', pnp, re.IGNORECASE)
        if m_com and m_mi:
            mi = m_mi.group(1)
            role = {'00': 'console', '02': 'shell', '04': 'hid'}.get(mi, f'mi_{mi}')
            ports[role] = (m_com.group(1), name.strip())
    return ports


# ---- USB HID Keyboard Usages (Page 0x07) ----
TK_KEY_MAP = {
    'Return': 0x28, 'KP_Enter': 0x28, 'Escape': 0x29, 'BackSpace': 0x2a,
    'Tab': 0x2b, 'space': 0x2c, 'minus': 0x2d, 'underscore': 0x2d,
    'equal': 0x2e, 'plus': 0x2e, 'bracketleft': 0x2f, 'braceleft': 0x2f,
    'bracketright': 0x30, 'braceright': 0x30, 'backslash': 0x31, 'bar': 0x31,
    'semicolon': 0x33, 'colon': 0x33, 'apostrophe': 0x34, 'quotedbl': 0x34,
    'grave': 0x35, 'asciitilde': 0x35, 'comma': 0x36, 'less': 0x36,
    'period': 0x37, 'greater': 0x37, 'slash': 0x38, 'question': 0x38,
    'Caps_Lock': 0x39, 'Delete': 0x4c, 'Insert': 0x49, 'Home': 0x4a,
    'Prior': 0x4b, 'End': 0x4d, 'Next': 0x4e,
    'Right': 0x4f, 'Left': 0x50, 'Down': 0x51, 'Up': 0x52,
    'exclam': 0x1e, 'at': 0x1f, 'numbersign': 0x20, 'dollar': 0x21,
    'percent': 0x22, 'asciicircum': 0x23, 'ampersand': 0x24,
    'asterisk': 0x25, 'parenleft': 0x26, 'parenright': 0x27,
}
for i, ch in enumerate('abcdefghijklmnopqrstuvwxyz'):
    TK_KEY_MAP[ch] = 0x04 + i
    TK_KEY_MAP[ch.upper()] = 0x04 + i
for i, ch in enumerate('1234567890'):
    TK_KEY_MAP[ch] = 0x1e + i
for n in range(1, 13):
    TK_KEY_MAP[f'F{n}'] = 0x3a + n - 1


def tk_mods_to_hid(state):
    # Tk state mask on Windows: Shift=0x1, Ctrl=0x4, Alt=0x20000 (or 0x8)
    mods = 0
    if state & 0x0001:
        mods |= 0x02  # Left Shift
    if state & 0x0004:
        mods |= 0x01  # Left Ctrl
    if state & 0x20008:
        mods |= 0x08  # Map Windows Alt -> macOS Command (for Cmd+C/V/Q/Space!)
    return mods


def run_gui(port_name):
    import tkinter as tk
    ser = WinSerial(port_name, read_timeout_ms=20)
    lock = threading.Lock()

    def send_cmd(line):
        with lock:
            try:
                ser.write((line + '\n').encode('ascii'))
            except OSError:
                pass

    # Drain replies in background so TX buffer never stalls
    stop_flag = threading.Event()
    def drain():
        while not stop_flag.is_set():
            try:
                ser.read(1024)
            except OSError:
                time.sleep(0.1)
    threading.Thread(target=drain, daemon=True).start()

    root = tk.Tk()
    root.title(f'Xiaomi Pad 8 Pro macOS Trackpad & Keyboard ({port_name})')
    root.geometry('760x500')
    root.configure(bg='#1e1e24')

    info = tk.Label(
        root,
        text=(
            f'已连接 {port_name} (Sm8750Dwc3 USB HID)\n'
            '在下方深色区域移动鼠标 / 左键 / 右键 / 滚轮 / 直接打字即可实时操控平板 macOS\n'
            '提示: Windows Alt 键已映射为 macOS Command (⌘) | Esc / 快捷按钮可直接触发常用操作'
        ),
        fg='#e4e4ec', bg='#1e1e24', font=('Microsoft YaHei UI', 10), justify='left', padx=12, pady=8
    )
    info.pack(fill='x')

    bar = tk.Frame(root, bg='#1e1e24')
    bar.pack(fill='x', padx=12, pady=(0, 8))

    def send_chord(mods, usage):
        if mods:
            send_cmd(f'K {mods:x}')
            send_cmd(f'K {mods:x} {usage:x}')
            send_cmd(f'K {mods:x}')
        else:
            send_cmd(f'K 0 {usage:x}')
        send_cmd('K 0')

    for label, cmd_fn in [
        ('⌘+Space 聚焦搜索', lambda: send_chord(0x08, 0x2c)),
        ('⌘+Q 退出应用', lambda: send_chord(0x08, 0x14)),
        ('⌘+Tab 切换', lambda: send_chord(0x08, 0x2b)),
        ('打开系统设置', lambda: (send_chord(0x08, 0x2c), time.sleep(0.25))),
        ('释放全部按键', lambda: send_cmd('R')),
    ]:
        tk.Button(bar, text=label, command=cmd_fn, bg='#32323d', fg='#ffffff',
                  relief='flat', padx=10, pady=4).pack(side='left', padx=4)

    sens_var = tk.DoubleVar(value=1.8)
    tk.Label(bar, text='灵敏度:', fg='#cfcfe0', bg='#1e1e24').pack(side='left', padx=(12, 2))
    tk.Scale(bar, from_=0.6, to=4.0, resolution=0.2, orient='horizontal', variable=sens_var,
             bg='#1e1e24', fg='#ffffff', highlightthickness=0, length=120).pack(side='left')

    pad = tk.Canvas(root, bg='#2b2b36', highlightthickness=2, highlightbackground='#5865f2', cursor='crosshair')
    pad.pack(fill='both', expand=True, padx=12, pady=(0, 12))
    pad.create_text(365, 190, text='触控板区域\n(移动鼠标 / 左键点击 / 右键菜单 / 滚轮滚动 / 键盘输入)',
                    fill='#8c8ca8', font=('Microsoft YaHei UI', 13), justify='center')

    state = {'last_x': None, 'last_y': None, 'buttons': 0, 'acc_x': 0.0, 'acc_y': 0.0}

    def on_enter(ev):
        state['last_x'], state['last_y'] = ev.x, ev.y
        pad.focus_set()

    def on_leave(_ev):
        state['last_x'] = state['last_y'] = None

    def on_motion(ev):
        if state['last_x'] is None:
            state['last_x'], state['last_y'] = ev.x, ev.y
            return
        scale = sens_var.get()
        state['acc_x'] += (ev.x - state['last_x']) * scale
        state['acc_y'] += (ev.y - state['last_y']) * scale
        state['last_x'], state['last_y'] = ev.x, ev.y
        dx, dy = int(state['acc_x']), int(state['acc_y'])
        if dx or dy:
            state['acc_x'] -= dx
            state['acc_y'] -= dy
            send_cmd(f"P {state['buttons']:x} {dx} {dy}")

    def set_btn(bit, down):
        if down:
            state['buttons'] |= bit
        else:
            state['buttons'] &= ~bit
        send_cmd(f"P {state['buttons']:x} 0 0")

    def on_wheel(ev):
        step = 3 if ev.delta > 0 else -3
        send_cmd(f"P {state['buttons']:x} 0 0 {step}")

    def on_key_press(ev):
        usage = TK_KEY_MAP.get(ev.keysym)
        if usage is None:
            return
        mods = tk_mods_to_hid(ev.state)
        send_cmd(f'K {mods:x} {usage:x}')

    def on_key_release(_ev):
        send_cmd('K 0')

    pad.bind('<Enter>', on_enter)
    pad.bind('<Leave>', on_leave)
    pad.bind('<Motion>', on_motion)
    pad.bind('<ButtonPress-1>', lambda e: (pad.focus_set(), set_btn(1, True)))
    pad.bind('<ButtonRelease-1>', lambda e: set_btn(1, False))
    pad.bind('<ButtonPress-3>', lambda e: (pad.focus_set(), set_btn(2, True)))
    pad.bind('<ButtonRelease-3>', lambda e: set_btn(2, False))
    pad.bind('<ButtonPress-2>', lambda e: (pad.focus_set(), set_btn(4, True)))
    pad.bind('<ButtonRelease-2>', lambda e: set_btn(4, False))
    pad.bind('<MouseWheel>', on_wheel)
    pad.bind('<KeyPress>', on_key_press)
    pad.bind('<KeyRelease>', on_key_release)

    def on_close():
        send_cmd('R')
        stop_flag.set()
        ser.close()
        root.destroy()

    root.protocol('WM_DELETE_WINDOW', on_close)
    root.mainloop()


def run_serial_term(port_name, title):
    print(f'=== Connected to {title} on {port_name} (Ctrl+C to exit) ===')
    ser = WinSerial(port_name, read_timeout_ms=50)
    stop = threading.Event()
    def reader():
        while not stop.is_set():
            data = ser.read(4096)
            if data:
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
    threading.Thread(target=reader, daemon=True).start()
    try:
        for line in sys.stdin:
            ser.write(line.encode('utf-8'))
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        ser.close()


def main():
    ap = argparse.ArgumentParser(description='Xiaomi Pad 8 Pro macOS USB-C Controller')
    ap.add_argument('--list', action='store_true', help='List detected COM ports')
    ap.add_argument('--port', help='Explicit COM port (e.g. COM7)')
    ap.add_argument('--shell', action='store_true', help='Attach to macOS root shell (Port 1 / MI_02)')
    ap.add_argument('--console', action='store_true', help='Attach to kernel console (Port 0 / MI_00)')
    args = ap.parse_args()

    ports = detect_piano_ports()
    if args.list:
        if not ports:
            print('未检测到 Sm8750Dwc3 (VID_1209 PID_0001) 串口，请确认平板已启动到 macOS 桌面并连接 USB-C。')
            return
        for role, (com, desc) in sorted(ports.items()):
            print(f'  {role:8s} -> {com:6s}  ({desc})')
        return

    if args.console:
        p = args.port or (ports.get('console') or (None,))[0]
        if not p:
            sys.exit('未找到 Console 端口 (MI_00)，请用 --list 检查或 --port COMx 指定。')
        run_serial_term(p, 'Kernel Console')
    elif args.shell:
        p = args.port or (ports.get('shell') or (None,))[0]
        if not p:
            sys.exit('未找到 Root Shell 端口 (MI_02)，请用 --list 检查或 --port COMx 指定。')
        run_serial_term(p, 'macOS Root Shell')
    else:
        p = args.port or (ports.get('hid') or (None,))[0]
        if not p:
            sys.exit('未找到 HID 鼠标键盘端口 (MI_04)，请确认平板已启动到 macOS 桌面并用 --list 检查。')
        run_gui(p)


if __name__ == '__main__':
    main()
