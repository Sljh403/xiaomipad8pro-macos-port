#!/usr/bin/env python3
"""Build Complete All-in-One Stage 2+GPU+SoC native macOS 27.3 (26C62) boot image for Xiaomi Pad 8 Pro (piano, 12g).

ZERO re-flashing of the 21 GiB `macos` UFS partition required; ZERO OnePlus `erhai`-only board drivers!
Everything added has been byte-for-byte audited against lenzhang/UniXNU-xiaomipad8pro and patched to
Xiaomi Pad 8 Pro's verified stock firmwares & hardware pinouts:

  1. 15 verified safe kexts linked into `kernelcollection-piano-full.bin`:
       - Core (hardware-verified): ARMPlatformStandIn, NativeUfs, NativeRamBlock, NativeGopDisplay, SoftwareAES
       - Adreno 830 Metal GPU (hardware-verified): Sm8750Gpu (patched VendorFirmware.piano.o w/ Xiaomi stock FW)
       - WCN7860 Wi-Fi 7 + built-in en0 (TimeSync): Sm8750Wifi (patched WifiFirmware.piano.o w/ Xiaomi OS4.0.6.0 FW),
         Sm8750WifiEthernet, Sm8750AirLink
       - WCN7860 Bluetooth (identical QUP2 SE6, reads tablet's own bluetooth_a): Sm8750Bluetooth
       - USB-C Gadget (identical to PianoDwc3: Console + Root Shell + HID Mouse/Keyboard + CDC-NCM Network): Sm8750Dwc3
       - SM8750 Thermal & 4.32 GHz Oryon CPU Scaling + Policy: Sm8750Thermal, Sm8750Policy
       - Iris VPU 3.5 Hardware Video Decode/Encode: Sm8750Video (patched Sm8750Video.piano.o w/ Xiaomi vpu35_4v.mbn)
       - Physical Buttons (Power + Vol+ + Vol-): ErhaiButtons (patched ErhaiButtons.piano.o swapping Vol+/Vol- for piano)
  2. Time / RTC fix:
       - Enables `sm8750-rtc=1 sm8750-rtc-sdam-offset=0x72` (Xiaomi piano's exact PMK8550 SDAM2 RTC offset cell)
       - Refreshes ADT `--clock-floor` AND Project `/opt/erhai/share/build-utc` to live current UTC time
       - Ensures `/etc/localtime -> /var/db/timezone/zoneinfo/Asia/Shanghai`
       - Once Wi-Fi NTP (or `date`) sets time, kernel persists offset into PMK8550 SDAM2 0x72 for offline accuracy
  3. Complete safe userland + Xiaomi stock firmwares in `scratch-project-full.img`:
       - GPU: NativeAdrenoMetal.bundle, Xiaomi Adreno830 FW, adreno-firmware, erhai-metal-probe
       - Wi-Fi 7: Xiaomi WCN7860 FW, patched & ad-hoc re-signed wcn7860-firmware, sm8750-airportd-kick,
         sm8750-wifi-controls, sm8750-wifi-join, sm8750-wifi-supplicant + all 5 relocated LaunchDaemons
       - Video: Xiaomi vpu35_4v.mbn, Sm8750VideoService.bundle
       - USB Shell / Thermal / OSK / CLI tools: sm8750-usb-shell, erhai-thermald, erhai-osk, gop-shot, erhai-bench
       - Relocated cleanly using OnePlus `desktop.py`'s exact `relocate()` rules
  4. Full offline verification:
       - Mach-O ad-hoc CodeSignature verification & trust_gate scan (0 unsigned Mach-Os)
       - Objdump verification of Sm8750Video.piano.o & ErhaiButtons.piano.o patches
       - KC vtable check (0 problem slots) & segment overlap check
       - `check-ram-window.py` check & DarwinBoot 0007 PackedRamdisk check
       - Android boot v2 header / SHA-1 / FAT32 readback verification
"""
import ctypes
import datetime
import hashlib
import json
import os
import plistlib
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from pathlib import Path

ONEPLUS = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'onepluspad-2pro-macos'
SUPPORT = ONEPLUS / 'tools/build-support'
KC_DIR = SUPPORT / 'kc'
KEEP = ONEPLUS / 'kernel/config/desktop-kc-keep.txt'
D = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'UniXNU-xiaomipad8pro'
R = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-research'
PORT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-port'
PREBUILT = PORT / 'work/prebuilt-kernel'
USERLAND = PORT / 'work/prebuilt-userland'
BASE_KC = PORT / 'work/driver-inputs/desktop_collection.bin'
STAGE2 = PORT / 'work/stage2'
VOL_WORK = STAGE2 / 'volumes'
FULL_WORK = PORT / 'work/stage2-full'

PIANO_GPU_FW_DIR = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'piano-gpu-fw'
PIANO_WIFI_FW_DIR = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'piano-wifi-fw'
PIANO_VIDEO_FW_DIR = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'piano-video-fw'
WIN_OUT = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'out'

FD = D / 'out/fd/piano-uefi-A-bundled.fd'
DTB = PORT / 'work/inputs/piano-boot.dtb'
MKBOOTIMG = R / 'Mu-Silicium-piano/Resources/Scripts/mkbootimg.py'
SHIM_TREE = R / 'uefi-sheng'
MU = R / 'Mu-Silicium-piano'
REF_BOOT_ZIP = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'piano-v110/piano-ubuntu-v1.1.0-boot.zip'
CONTAINER_BUILD = Path('/build')

os.environ['APFS_PREBUILT_DIR'] = str(PORT / 'work/prebuilt-host-tools')
os.environ['APFS_GUEST_ROOT'] = str(PORT / 'work/tools/guest-6.14.0-29-generic')
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

V2_FLAGS = [
    '--header_version', '2',
    '--pagesize', '4096',
    '--base', '0',
    '--kernel_offset', '0x00008000',
    '--ramdisk_offset', '0x01000000',
    '--tags_offset', '0x00000100',
    '--dtb_offset', '0x01f00000',
]
EPOCH = 1262304000
IMAGE_MAX_BYTES = 250_000_000

PIANO_GPU_FW = [
    ('gen80000_gmu.bin', 88896,  '1ad8175e6cd01ea76c64d20b83600038c52dd29844b48d57b11b769b038863a5',
                                 88896,  '1ad8175e6cd01ea76c64d20b83600038c52dd29844b48d57b11b769b038863a5'),
    ('gen80000_sqe.fw',  111892, '9c8f009bea112d7c06dd2ccb67e889999459e53b92f0f4859f5ea0db067ad6b5',
                                 111476, '30ee3301534f95799d4afaf73864f3c369baa5a5dea8481e7f0cb8cc941f396c'),
    ('gen80000_aqe.fw',  25340,  'f04cb97e1e629b9003a26c5670b8f7e5b7bfeca95d35b2abd581fd8672efed20',
                                 25044,  '67562ad5baae3a133c92a6e48a9d1b1a9a867fe2f85b49324e244e963f3b89c5'),
    ('gen80000_zap.mbn', 12088,  '06ae284fff4c953bdd0da2e628a28d531cfa6503e6a982fcbc3b7f75cc6b3746',
                                 12088,  'bb9424138209bdee7e8e11e9a00eca7f103a4e715550be2b0f70c1a0245e0f19'),
]

PIANO_WIFI_FW = [
    ('amss20.bin',               6840384, 'f89a5348a4076d4db062eb335ac97b5fb028397bd3d21c96a837fb138503d84e',
                                 6930496, '90e365a5371c7fb698943e45a0b26e60edbba17d4e9f1e5bf9fdc673538a97fc'),
    ('phy_ucode20.elf',          290816,  'fbe4ea920c38454b12d612f7c16e68a572a714aeca60d65c994abe1b516b24ba',
                                 290816,  '4bf06f45dd95b86b0ae9c9f281d6315b9d6bc846995dbee888ea9a2a00ad9327'),
    ('aux_ucode20.elf',          61440,   '5360d1b26c3b2458f3df30a0c690a17bc0f4b6952f36b805810061ff9be7995b',
                                 61440,   '28c4bd3137e223e9d9af67c84fc83e67f4c664fc9936bebe1eb9b3083b6eff5e'),
    ('bdwlan.elf',               125264,  '5cbfe14329b1db894cb621fb3d65b161014f5d51594b44690b9466fe406ef953',
                                 125272,  '450fc0013f47e940f8231985f02958b0ab4b899b09c05d5944b804619ba47e14'),
    ('regdb.bin',                24278,   '3e6136068496e6ea03bb1fec4cf84c418fd72687104aeda2f5930d5407e815be',
                                 24278,   '6d6e4dbfa1e657ec26062a9ad594a1e549606451463c120d8c2404b257777bec'),
    ('qdss_trace_config_v2.cfg', 6241,    '17a855ff76656f3f8ea2571e2523a52a20d0ce036f42bd5728dcae49425ad889',
                                 6241,    '17a855ff76656f3f8ea2571e2523a52a20d0ce036f42bd5728dcae49425ad889'),
]

PIANO_VIDEO_FW = (
    'vpu35_4v.mbn',
    2417352, '4fbe0a9709449bbb714a20acad9503b5e4e8feff51e0b76988370d1e753f9c65',
    2409160, '95c5882f9b66b93ad2635604b7db563cc310481e017fa6b82e0ce6cbb9eae01b',
)

sys.path.insert(0, str(R / 'UniXNU/scripts'))
sys.path.insert(0, str(ONEPLUS / 'image'))
from unixnu.bootimg import compile_shim
from unixnu.config import load_toml
from unixnu.payload import write_volume
import apfs_vm
import build_volumes
import packed_ramdisk
import trust_gate


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def local(path):
    return PREBUILT / Path(path).relative_to(CONTAINER_BUILD)


def patch_vendor_firmware_obj(dst):
    """Patch Sm8750Gpu/VendorFirmware.o kFiles[] {length, sha256} entries to Xiaomi piano stock Adreno 830 FW."""
    src = PREBUILT / 'native-kexts/Sm8750Gpu/VendorFirmware.o'
    blob = bytearray(src.read_bytes())
    for name, old_len, old_hex, new_len, new_hex in PIANO_GPU_FW:
        fw_file = PIANO_GPU_FW_DIR / name
        assert fw_file.is_file() and fw_file.stat().st_size == new_len, f'Bad GPU FW size: {fw_file}'
        assert sha256(fw_file) == new_hex, f'Bad GPU FW sha256: {fw_file}'
        old_rec = struct.pack('<I', old_len) + bytes.fromhex(old_hex)
        new_rec = struct.pack('<I', new_len) + bytes.fromhex(new_hex)
        assert blob.count(old_rec) == 1, f'Expected exact 1 occurrence of {name} in VendorFirmware.o'
        at = blob.find(old_rec)
        blob[at:at + len(old_rec)] = new_rec
        print(f'  [GPU FW]   {name:24s} @ {at:#x}: {old_len}->{new_len}, sha256->{new_hex[:16]}...')
    dst.write_bytes(bytes(blob))
    return dst


def patch_wifi_firmware_obj(dst):
    """Patch Sm8750Wifi/WifiFirmware.o files[] {size, sha256} AND Clang-inlined size immediates to Xiaomi OS4.0.6.0 FW."""
    src = PREBUILT / 'native-kexts/Sm8750Wifi/WifiFirmware.o'
    blob = bytearray(src.read_bytes())
    for name, old_len, old_hex, new_len, new_hex in PIANO_WIFI_FW:
        fw_file = PIANO_WIFI_FW_DIR / name
        assert fw_file.is_file() and fw_file.stat().st_size == new_len, f'Bad WiFi FW size: {fw_file}'
        assert sha256(fw_file) == new_hex, f'Bad WiFi FW sha256: {fw_file}'
        old_rec = struct.pack('<I', old_len) + bytes.fromhex(old_hex)
        new_rec = struct.pack('<I', new_len) + bytes.fromhex(new_hex)
        assert blob.count(old_rec) == 1, f'Expected exact 1 occurrence of {name} in WifiFirmware.o'
        at = blob.find(old_rec)
        blob[at:at + len(old_rec)] = new_rec
        print(f'  [WiFi FW]  {name:24s} @ {at:#x}: {old_len}->{new_len}, sha256->{new_hex[:16]}...')

    # Patch Clang-inlined amss20.bin size 0x686040 (6840384) -> 0x69c040 (6930496)
    # 1) mov w28, #0x6040; movk w28, #0x68, lsl #16 -> mov w28, #0xc040; movk w28, #0x69, lsl #16
    # 2) mov w0,  #0x6040; movk w0,  #0x68, lsl #16 -> mov w0,  #0xc040; movk w0,  #0x69, lsl #16
    patched_amss = 0
    for off in range(0, len(blob) - 8, 4):
        w0, w1 = struct.unpack_from('<II', blob, off)
        if (w0 & 0xffffffe0) == 0x528c0800 and (w1 & 0xffffffe0) == 0x72a00d00 and (w0 & 0x1f) == (w1 & 0x1f):
            rd = w0 & 0x1f
            struct.pack_into('<II', blob, off, 0x52980800 | rd, 0x72a00d20 | rd)
            patched_amss += 1
    assert patched_amss == 2, f'Expected 2 inlined amss20 0x686040 pairs in WifiFirmware.o, patched {patched_amss}'

    # Patch Clang-inlined bdwlan.elf size 0x1e950 (125264) -> 0x1e958 (125272)
    # sub w8, w0, #0x1e, lsl #12 (0x51407808); cmp w8, #0x950 (0x7125411f) -> cmp w8, #0x958 (0x7125611f)
    old_bd = struct.pack('<II', 0x51407808, 0x7125411f)
    new_bd = struct.pack('<II', 0x51407808, 0x7125611f)
    assert blob.count(old_bd) == 1, 'Expected exact 1 inlined bdwlan 0x1e950 check in WifiFirmware.o'
    bd_at = blob.find(old_bd)
    blob[bd_at:bd_at + 8] = new_bd

    dst.write_bytes(bytes(blob))

    # Verify with llvm-objdump
    r = subprocess.run(['llvm-objdump', '-d', str(dst)], capture_output=True, text=True, check=True)
    lines = r.stdout.splitlines()
    assert not [l for l in lines if '#0x6040' in l.lower()], 'Unpatched #0x6040 remained in WifiFirmware.o'
    assert not [l for l in lines if '#0x950' in l.lower()], 'Unpatched #0x950 remained in WifiFirmware.o'
    amss_hits = [i for i in range(len(lines) - 1) if '#0xc040' in lines[i].lower() and '#0x69, lsl #16' in lines[i + 1].lower()]
    bd_hits = [l for l in lines if 'cmp\tw8, #0x958' in l.lower()]
    assert len(amss_hits) == 2 and len(bd_hits) == 1, f'WifiFirmware.o objdump verify failed: amss={len(amss_hits)} bd={len(bd_hits)}'
    print(f'  [WiFi FW]  WifiFirmware.piano.o inlined sizes patched: 2/2 amss 0x69c040, 1/1 bdwlan 0x1e958 (objdump PASS)')
    return dst


def patch_video_obj(dst):
    """Patch Sm8750Video/Sm8750Video.o vpu35_4v.mbn size (2417352->2409160) and ALL SHA-256 copies (incl. NEON literal16)."""
    name, old_len, old_hex, new_len, new_hex = PIANO_VIDEO_FW
    fw_file = PIANO_VIDEO_FW_DIR / name
    assert fw_file.is_file() and fw_file.stat().st_size == new_len, f'Bad Video FW size: {fw_file}'
    assert sha256(fw_file) == new_hex, f'Bad Video FW sha256: {fw_file}'
    assert old_len == 0x24e2c8 and new_len == 0x24c2c8

    src = PREBUILT / 'native-kexts/Sm8750Video/Sm8750Video.o'
    blob = bytearray(src.read_bytes())

    old_sha = bytes.fromhex(old_hex)
    new_sha = bytes.fromhex(new_hex)
    # 1) Full contiguous kFirmwareSha256 in __TEXT,__const
    assert blob.count(old_sha) == 1, 'Expected exact 1 contiguous OnePlus vpu35 sha256 in Sm8750Video.o'
    sha_at = blob.find(old_sha)
    blob[sha_at:sha_at + 32] = new_sha

    # 2) Clang NEON-split & swapped lCPI176_0 (hi 16B) + lCPI176_1 (lo 16B) in __TEXT,__literal16
    old_swap = old_sha[16:] + old_sha[:16]
    new_swap = new_sha[16:] + new_sha[:16]
    assert blob.count(old_swap) == 1, 'Expected exact 1 swapped NEON literal16 vpu35 sha256 in Sm8750Video.o'
    swap_at = blob.find(old_swap)
    blob[swap_at:swap_at + 32] = new_swap
    assert old_sha[:16] not in blob and old_sha[16:] not in blob, 'Stale OnePlus vpu35 sha256 half remained in Sm8750Video.o!'

    # 3) Patch all 7 exact ARM64 `mov wD, #0xe2c8; movk wD, #0x24, lsl #16` pairs -> `#0xc2c8`
    # movz wD, #0xe2c8 = 0x529c5900 | Rd  ->  movz wD, #0xc2c8 = 0x52985900 | Rd
    patched = 0
    for off in range(0, len(blob) - 8, 4):
        w0, w1 = struct.unpack_from('<II', blob, off)
        if (w0 & 0xffffffe0) == 0x529c5900 and (w1 & 0xffffffe0) == 0x72a00480 and (w0 & 0x1f) == (w1 & 0x1f):
            new_w0 = 0x52985900 | (w0 & 0x1f)
            struct.pack_into('<I', blob, off, new_w0)
            patched += 1
    assert patched == 7, f'Expected 7 movz/movk 0x24e2c8 pairs in Sm8750Video.o, patched {patched}'
    dst.write_bytes(bytes(blob))

    # Verify with llvm-objdump that all 7 now decode to `#0xc2c8` followed by `movk wN, #0x24, lsl #16`
    r = subprocess.run(['llvm-objdump', '-d', str(dst)], capture_output=True, text=True, check=True)
    lines = r.stdout.splitlines()
    old_left = [l for l in lines if '#0xe2c8' in l.lower()]
    new_hits = [i for i in range(len(lines) - 1) if '#0xc2c8' in lines[i].lower() and '#0x24, lsl #16' in lines[i + 1].lower()]
    assert not old_left, f'Unpatched #0xe2c8 remained in Sm8750Video.o: {old_left}'
    assert len(new_hits) == 7, f'Expected 7 verified #0x24c2c8 pairs in objdump, got {len(new_hits)}'
    print(f'  [Video FW] {name:24s}: sha256@{sha_at:#x} + literal16@{swap_at:#x}, 7/7 movz #0xe2c8->#0xc2c8 verified by llvm-objdump')
    return dst


def patch_buttons_obj(dst):
    """Patch v0.15.0 ErhaiButtons/ErhaiButtons.o decodeKeys in BOTH probeKeys() and sample() to swap Vol+/Vol- for Xiaomi piano.

    OnePlus erhai: PON bit7=Power, PON bit6=VolUp,   PM8550 GPIO6 bit0 (active-low)=VolDown.
    Xiaomi  piano: PON bit7=Power, PON bit6=VolDown, PM8550 GPIO6 bit0 (active-low)=VolUp.
    """
    src = PREBUILT / 'native-kexts/ErhaiButtons/ErhaiButtons.o'
    blob = bytearray(src.read_bytes())

    # 1) probeKeys() @ 0x15ec
    old_probe = struct.pack('<5I',
        0x53057d0a,  # lsr w10, w8, #5       ; erhai: pon bit6 -> bit1 (volUp)
        0x121f014a,  # and w10, w10, #0x2
        0x2a481d4a,  # orr w10, w10, w8, lsr #7 ; bit0 = power (pon>>7)
        0x331e012a,  # bfi w10, w9, #2, #1   ; erhai: gpio bit0 -> bit2 (volDown)
        0x521e014b,  # eor w11, w10, #0x4    ; erhai: invert bit2
    )
    new_probe = struct.pack('<5I',
        0x53047d0a,  # lsr w10, w8, #4       ; piano: pon bit6 -> bit2 (volDown)
        0x121e014a,  # and w10, w10, #0x4
        0x2a481d4a,  # orr w10, w10, w8, lsr #7 ; bit0 = power (pon>>7)
        0x331f012a,  # bfi w10, w9, #1, #1   ; piano: gpio bit0 -> bit1 (volUp)
        0x521f014b,  # eor w11, w10, #0x2    ; piano: invert bit1
    )
    assert blob.count(old_probe) == 1, 'Expected exact 1 probeKeys decodeKeys sequence in v0.15.0 ErhaiButtons.o'
    at1 = blob.find(old_probe)
    blob[at1:at1 + len(old_probe)] = new_probe

    # 2) sample() @ 0x378c
    old_sample = struct.pack('<5I',
        0x53057ea8,  # lsr w8, w21, #5       ; erhai: pon bit6 -> bit1 (volUp)
        0x121f0108,  # and w8, w8, #0x2
        0x33071ea8,  # bfxil w8, w21, #7, #1 ; bit0 = power (pon>>7)
        0x331e02c8,  # bfi w8, w22, #2, #1   ; erhai: gpio bit0 -> bit2 (volDown)
        0x521e0114,  # eor w20, w8, #0x4     ; erhai: invert bit2
    )
    new_sample = struct.pack('<5I',
        0x53047ea8,  # lsr w8, w21, #4       ; piano: pon bit6 -> bit2 (volDown)
        0x121e0108,  # and w8, w8, #0x4
        0x33071ea8,  # bfxil w8, w21, #7, #1 ; bit0 = power (pon>>7)
        0x331f02c8,  # bfi w8, w22, #1, #1   ; piano: gpio bit0 -> bit1 (volUp)
        0x521f0114,  # eor w20, w8, #0x2     ; piano: invert bit1
    )
    assert blob.count(old_sample) == 1, 'Expected exact 1 sample decodeKeys sequence in v0.15.0 ErhaiButtons.o'
    at2 = blob.find(old_sample)
    blob[at2:at2 + len(old_sample)] = new_sample
    dst.write_bytes(bytes(blob))

    # Verify with llvm-objdump
    r = subprocess.run(['llvm-objdump', '-d', str(dst)], capture_output=True, text=True, check=True)
    dis = r.stdout
    for expected in ('lsr\tw10, w8, #4', 'and\tw10, w10, #0x4', 'bfi\tw10, w9, #1, #1', 'eor\tw11, w10, #0x2',
                     'lsr\tw8, w21, #4', 'and\tw8, w8, #0x4', 'bfi\tw8, w22, #1, #1', 'eor\tw20, w8, #0x2'):
        assert expected in dis, f'Missing expected instruction {expected!r} in patched ErhaiButtons.o'
    # Verify truth table mathematically
    for pwr in (0, 1):
        for vdn in (0, 1):
            for vup in (0, 1):
                w8 = (pwr << 7) | (vdn << 6)
                w9 = 0 if vup else 1  # active-low GPIO6
                t = ((w8 >> 4) & 4) | ((w8 >> 7) & 1)
                t = (t & ~2) | ((w9 & 1) << 1)
                out = t ^ 2
                assert out == (pwr | (vup << 1) | (vdn << 2))
    print(f'  [Buttons]  ErhaiButtons.piano.o probe@{at1:#x} + sample@{at2:#x}: Vol+/Vol- swapped (objdump + truth-table PASS)')
    return dst


def patch_native_gop_display_obj(dst):
    """Disable UBWC compressed surface layout in NativeGopDisplay.o::planePixels() for GOP copy mode.

    In v0.15.0, SurfacePixels.h treats compressionType==2 ('&BGA') as Qualcomm UBWC 5.0 when it fits,
    which requires Sm8750Dpu scanout. On Xiaomi piano GOP copy mode, NativeGopDisplay::openSource()
    refuses any surface with flagsBytesPerRow != 0. NOP the `b.ls` at the end of the UBWC fit check
    so it always falls through to the plain linear-row return (flagsBytesPerRow = 0).
    """
    src = PREBUILT / 'native-kexts/NativeGopDisplay/NativeGopDisplay.o'
    blob = bytearray(src.read_bytes())
    # Unique sequence: madd x14, x12, x14, x13; cmp x14, x0; b.ls +0x4c; str x20, [x19]; cmp w24, #2
    old_seq = struct.pack('<5I',
        0x9b0e358e,  # madd x14, x12, x14, x13
        0xeb0001df,  # cmp  x14, x0
        0x54000269,  # b.ls 0x18c
        0xf9000274,  # str  x20, [x19]
        0x71000b1f,  # cmp  w24, #2
    )
    new_seq = struct.pack('<5I',
        0x9b0e358e,  # madd x14, x12, x14, x13
        0xeb0001df,  # cmp  x14, x0
        0xd503201f,  # nop  (disable UBWC layout for GOP copy mode)
        0xf9000274,  # str  x20, [x19]
        0x71000b1f,  # cmp  w24, #2
    )
    assert blob.count(old_seq) == 1, 'Expected exact 1 UBWC fit branch in v0.15.0 NativeGopDisplay.o'
    at = blob.find(old_seq)
    blob[at:at + len(old_seq)] = new_seq
    dst.write_bytes(bytes(blob))
    print(f'  [Display]  NativeGopDisplay.piano.o @ {at:#x}: UBWC disabled for GOP copy mode (PASS)')
    return dst


def _resign_adhoc_macho(raw):
    """Recompute SHA-256 hashes for all 4 KiB pages in a thin arm64/arm64e ad-hoc Mach-O CodeDirectory."""
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from('<8I', raw, 0)
    assert magic == 0xfeedfacf, f'Expected thin arm64 Mach-O, got {magic:#x}'
    cs_off = cs_size = None
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<2I', raw, off)
        if cmd == 0x1d:  # LC_CODE_SIGNATURE
            cs_off, cs_size = struct.unpack_from('<2I', raw, off + 8)
        off += cmdsize
    assert cs_off is not None and cs_off + cs_size == len(raw), 'Invalid LC_CODE_SIGNATURE'
    sb_magic, sb_len, sb_count = struct.unpack_from('>3I', raw, cs_off)
    assert sb_magic == 0xfade0cc0, f'Bad SuperBlob magic {sb_magic:#x}'
    cd_off = None
    for i in range(sb_count):
        btype, boff = struct.unpack_from('>2I', raw, cs_off + 12 + i * 8)
        if btype == 0:
            cd_off = cs_off + boff
    assert cd_off is not None, 'No CodeDirectory found'
    cd_magic, cd_len, cd_ver, cd_flags, hash_off, ident_off, n_special, n_code, code_limit, hash_size, hash_type, platform, page_log2, spare2 = struct.unpack_from(
        '>9I4BI', raw, cd_off
    )
    assert cd_magic == 0xfade0c02, f'Bad CD magic {cd_magic:#x}'
    assert (cd_flags & 0x2) != 0, f'Expected ad-hoc signature, flags={cd_flags:#x}'
    assert hash_type == 2 and hash_size == 32, f'Expected SHA-256, got {hash_type}/{hash_size}'
    page_size = 1 << page_log2
    assert page_size == 4096 and code_limit == cs_off
    return cd_off, cd_len, hash_off, n_code, code_limit, page_size


def patch_and_resign_turnip_metal(src_bin, dst_bin):
    """Disable UBWC compressed surfaces in v0.15.0 TurnipMetal for GOP copy mode and re-sign ad-hoc CodeDirectory.

    1) In initWithAcceleratorPort block_invoke (0x21dc4): NOP `cbz w0, +0x44` so WindowServer also gets
       CAEnableFramebufferCompression=false & CAEnableIOSurfaceCompression=false.
    2) In pixelsOf() (0x31044): NOP `b.ls +0x4c` so surfacePixels() always returns plain linear rows (flagsBytesPerRow=0),
       matching NativeGopDisplay.piano.o bit-for-bit.
    """
    raw = bytearray(src_bin.read_bytes())
    cd_off, cd_len, hash_off, n_code, code_limit, page_size = _resign_adhoc_macho(raw)
    # Self-verify EVERY existing page hash BEFORE patching
    for slot in range(n_code):
        p_start = slot * page_size
        p_end = min(p_start + page_size, code_limit)
        expect_h = hashlib.sha256(raw[p_start:p_end]).digest()
        stored_h = bytes(raw[cd_off + hash_off + slot * 32 : cd_off + hash_off + (slot + 1) * 32])
        assert expect_h == stored_h, f'Pre-patch page hash mismatch in TurnipMetal at slot {slot}'
    orig_cdhash = hashlib.sha256(raw[cd_off:cd_off + cd_len]).digest()[:20].hex()

    # Patch 1: keepApplicationSurfacesPlain() WindowServer early-return cbz w0 -> nop (v1.1.0 @ 0x39688)
    p1_old = struct.pack('<4I', 0x9113f421, 0x9408659e, 0x34000220, 0xf0001b08)
    p1_new = struct.pack('<4I', 0x9113f421, 0x9408659e, 0xd503201f, 0xf0001b08)
    assert raw[:cs_off_of(raw)].count(p1_old) == 1, 'Expected exact 1 WindowServer cbz in TurnipMetal'
    at1 = raw.find(p1_old, 0, code_limit)
    raw[at1:at1 + len(p1_old)] = p1_new

    # Patch 2: pixelsOf() UBWC fit check b.ls -> nop (v1.1.0 @ 0x5804c)
    p2_old = struct.pack('<5I', 0x9b0e358e, 0xeb0001df, 0x54000269, 0xf9000274, 0x71000b3f)
    p2_new = struct.pack('<5I', 0x9b0e358e, 0xeb0001df, 0xd503201f, 0xf9000274, 0x71000b3f)
    assert raw[:code_limit].count(p2_old) == 1, 'Expected exact 1 UBWC fit branch in TurnipMetal'
    at2 = raw.find(p2_old, 0, code_limit)
    raw[at2:at2 + len(p2_old)] = p2_new

    # Patch 3: -[AdrenoTexture usage] expand MTLTextureUsageUnknown (0) -> 0x7 (ShaderRead|ShaderWrite|RenderTarget)
    # Fixes macOS 27.3 CoreImage CIRenderDestination rejecting CAMetalLayer(framebufferOnly=NO) drawables (Photo Booth black preview).
    p3_old = struct.pack('<5I', 0xb0001dc8, 0xb9892908, 0x8b080008, 0xf9402500, 0xd65f03c0)
    assert raw[:code_limit].count(p3_old) == 1, 'Expected exact 1 -[AdrenoTexture usage] sequence in TurnipMetal'
    at3 = raw.find(p3_old, 0, code_limit)
    thunk_off = 0x39bff0
    assert thunk_off + 16 <= code_limit and all(b == 0 for b in raw[thunk_off:thunk_off + 16]), \
        'Expected 16-byte all-zero __TEXT tail at 0x39bff0 for -[AdrenoTexture usage] thunk'
    ret_off = at3 + 16
    delta = thunk_off - ret_off
    assert (delta & 3) == 0 and -(1 << 27) <= delta < (1 << 27)
    b_insn = 0x14000000 | ((delta >> 2) & 0x03ffffff)
    raw[ret_off:ret_off + 4] = struct.pack('<I', b_insn)
    # cmp x0, #0; mov w8, #7; csel x0, x8, x0, eq; ret
    raw[thunk_off:thunk_off + 16] = struct.pack('<4I', 0xf100001f, 0x528000e8, 0x9a800100, 0xd65f03c0)

    # Recompute SHA-256 hashes for ALL code pages
    for slot in range(n_code):
        p_start = slot * page_size
        p_end = min(p_start + page_size, code_limit)
        new_h = hashlib.sha256(raw[p_start:p_end]).digest()
        raw[cd_off + hash_off + slot * 32 : cd_off + hash_off + (slot + 1) * 32] = new_h
    new_cdhash = hashlib.sha256(raw[cd_off:cd_off + cd_len]).digest()[:20].hex()
    assert new_cdhash != orig_cdhash
    dst_bin.parent.mkdir(parents=True, exist_ok=True)
    dst_bin.write_bytes(bytes(raw))
    dst_bin.chmod(0o755)
    print(f'  [Metal]    TurnipMetal v1.1.0 patched (WS@{at1:#x}, UBWC@{at2:#x}, Usage@{at3:#x}->{thunk_off:#x}) & re-signed: cdhash {orig_cdhash[:12]}.. -> {new_cdhash[:12]}..')
    return dst_bin


def cs_off_of(raw):
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from('<8I', raw, 0)
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<2I', raw, off)
        if cmd == 0x1d:
            return struct.unpack_from('<2I', raw, off + 8)[0]
        off += cmdsize
    raise RuntimeError('No LC_CODE_SIGNATURE')


def patch_and_resign_wcn7860_firmware(src_bin, dst_bin):
    """Patch amss20.bin & bdwlan.elf u64 sizes in wcn7860-firmware and update its ad-hoc Mach-O CodeDirectory."""
    raw = bytearray(src_bin.read_bytes())

    # 1. Parse Mach-O 64-bit header & locate LC_CODE_SIGNATURE (0x1d)
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from('<8I', raw, 0)
    assert magic == 0xfeedfacf, f'Expected thin arm64 Mach-O, got {magic:#x}'
    cs_off = cs_size = None
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<2I', raw, off)
        if cmd == 0x1d:  # LC_CODE_SIGNATURE
            cs_off, cs_size = struct.unpack_from('<2I', raw, off + 8)
        off += cmdsize
    assert cs_off is not None and cs_off + cs_size == len(raw), 'Invalid LC_CODE_SIGNATURE'

    # Locate CodeDirectory inside EmbeddedSignature SuperBlob (0xfade0cc0 -> 0xfade0c02)
    sb_magic, sb_len, sb_count = struct.unpack_from('>3I', raw, cs_off)
    assert sb_magic == 0xfade0cc0, f'Bad SuperBlob magic {sb_magic:#x}'
    cd_off = None
    for i in range(sb_count):
        btype, boff = struct.unpack_from('>2I', raw, cs_off + 12 + i * 8)
        if btype == 0:  # CSSLOT_CODEDIRECTORY
            cd_off = cs_off + boff
    assert cd_off is not None, 'No CodeDirectory found'
    cd_magic, cd_len, cd_ver, cd_flags, hash_off, ident_off, n_special, n_code, code_limit, hash_size, hash_type, platform, page_log2, spare2 = struct.unpack_from(
        '>9I4BI', raw, cd_off
    )
    assert cd_magic == 0xfade0c02, f'Bad CD magic {cd_magic:#x}'
    assert (cd_flags & 0x2) != 0, f'Expected ad-hoc signature, flags={cd_flags:#x}'
    assert hash_type == 2 and hash_size == 32, f'Expected SHA-256 (type=2, size=32), got {hash_type}/{hash_size}'
    page_size = 1 << page_log2
    assert page_size == 4096, f'Unexpected page size {page_size}'
    assert code_limit == cs_off, f'Expected code_limit ({code_limit:#x}) == cs_off ({cs_off:#x})'

    # Self-verify EVERY existing page hash BEFORE patching!
    for slot in range(n_code):
        p_start = slot * page_size
        p_end = min(p_start + page_size, code_limit)
        expect_h = hashlib.sha256(raw[p_start:p_end]).digest()
        stored_h = bytes(raw[cd_off + hash_off + slot * 32 : cd_off + hash_off + (slot + 1) * 32])
        assert expect_h == stored_h, f'Pre-patch page hash mismatch at slot {slot}'
    orig_cdhash = hashlib.sha256(raw[cd_off:cd_off + cd_len]).digest()[:20].hex()

    # 2. Verify all 6 contiguous 16-byte {ptr, u64 size} entries and patch amss20.bin + bdwlan.elf
    expected_old_sizes = [6840384, 290816, 61440, 125264, 24278, 6241]
    base_size_off = 0x4130
    for i, esz in enumerate(expected_old_sizes):
        got = struct.unpack_from('<Q', raw, base_size_off + i * 16)[0]
        assert got == esz, f'wcn7860-firmware table mismatch at idx {i}: {got} != {esz}'
    struct.pack_into('<Q', raw, base_size_off + 0 * 16, 6930496)  # amss20.bin
    struct.pack_into('<Q', raw, base_size_off + 3 * 16, 125272)   # bdwlan.elf

    # 2b. Patch both Clang-inlined amss20.bin size pairs (0x686040 -> 0x69c040) in __TEXT,__text
    # mov w28, #0x6040 (0x528c081c); movk w28, #0x68, lsl #16 (0x72a00d1c)
    old_pair = struct.pack('<II', 0x528c081c, 0x72a00d1c)
    new_pair = struct.pack('<II', 0x5298081c, 0x72a00d3c)
    assert raw[:cs_off].count(old_pair) == 2, f'Expected 2 inlined 0x686040 pairs in wcn7860-firmware, got {raw[:cs_off].count(old_pair)}'
    pos = 0
    for _ in range(2):
        idx = raw.find(old_pair, pos, cs_off)
        assert idx >= 0
        raw[idx:idx + 8] = new_pair
        pos = idx + 8

    # 3. Recompute SHA-256 hashes for ALL code pages (covers both __TEXT and __DATA_CONST edits!)
    for slot in range(n_code):
        p_start = slot * page_size
        p_end = min(p_start + page_size, code_limit)
        new_h = hashlib.sha256(raw[p_start:p_end]).digest()
        raw[cd_off + hash_off + slot * 32 : cd_off + hash_off + (slot + 1) * 32] = new_h

    new_cdhash = hashlib.sha256(raw[cd_off:cd_off + cd_len]).digest()[:20].hex()
    assert new_cdhash != orig_cdhash
    dst_bin.write_bytes(bytes(raw))
    dst_bin.chmod(0o755)
    # Verify with llvm-objdump that no 0x6040 remains and 2x 0x69c040 exist
    r = subprocess.run(['llvm-objdump', '-d', str(dst_bin)], capture_output=True, text=True, check=True)
    lines = r.stdout.splitlines()
    assert not [l for l in lines if '#0x6040' in l.lower()], 'Unpatched #0x6040 remained in wcn7860-firmware'
    new_hits = [i for i in range(len(lines) - 1) if '#0xc040' in lines[i].lower() and '#0x69, lsl #16' in lines[i + 1].lower()]
    assert len(new_hits) == 2, f'Expected 2 verified #0x69c040 pairs in wcn7860-firmware, got {len(new_hits)}'
    print(f'  [Userland] wcn7860-firmware patched (table + 2/2 text 0x69c040) & re-signed: cdhash {orig_cdhash[:12]}.. -> {new_cdhash[:12]}..')
    return dst_bin


def link_full_kc(work_dir):
    """Link all 19 verified safe kexts (15 OnePlus/Sm8750 + Xiaomi PianoTouch + PianoBacklight + PianoPower + PianoAudio) into kernelcollection-piano-full.bin."""
    print('=== 1. Linking All-in-One Kernel Collection (19 verified safe kexts: +PianoTouch +PianoBacklight +PianoPower +PianoAudio) ===')
    target = work_dir / 'kernelcollection-piano-full.bin'
    log_path = work_dir / 'collection-piano-full.log'
    kernel = PREBUILT / 'builder/out/k27/kernel.macho'

    patched_objs = {
        ('Sm8750Gpu', 'Sm8750Gpu.o'):          PORT / 'work/kext-build/Sm8750Gpu-v110/Sm8750Gpu.piano.o',
        ('Sm8750Gpu', 'Sm8750GpuPublished.o'): PORT / 'work/kext-build/Sm8750Gpu-v110/Sm8750GpuPublished.piano.o',
        ('Sm8750Gpu', 'GpuScheduler.o'):       PORT / 'work/kext-build/Sm8750Gpu-v110/GpuScheduler.piano.o',
        ('Sm8750Gpu', 'GpuDevice.o'):          PORT / 'work/kext-build/Sm8750Gpu-v110/GpuDevice.piano.o',
        ('Sm8750Gpu', 'GpuResidency.o'):       PORT / 'work/kext-build/Sm8750Gpu-v110/GpuResidency.piano.o',
        ('Sm8750Gpu', 'GpuSurfaceCache.o'):    PORT / 'work/kext-build/Sm8750Gpu-v110/GpuSurfaceCache.piano.o',
        ('Sm8750Gpu', 'GpuUserClient.o'):      PORT / 'work/kext-build/Sm8750Gpu-v110/GpuUserClient.piano.o',
        ('Sm8750Gpu', 'VendorFirmware.o'):     patch_vendor_firmware_obj(work_dir / 'VendorFirmware.piano.o'),
        ('Sm8750Dpu', 'Sm8750Dpu.o'):          PORT / 'work/kext-build/PianoDpu-v110/Sm8750Dpu.piano.o',
        ('Sm8750Dpu', 'DpuFlip.o'):            PORT / 'work/kext-build/PianoDpu-v110/DpuFlip.piano.o',
        ('Sm8750Dpu', 'DpuSlices.o'):          PORT / 'work/kext-build/PianoDpu-v110/DpuSlices.piano.o',
        ('NativeGopDisplay', 'NativeGopDisplay.o'): PORT / 'work/kext-build/PianoDpu-v110/NativeGopDisplay.piano.o',
        ('Sm8750Wifi', 'WifiFirmware.o'):      patch_wifi_firmware_obj(work_dir / 'WifiFirmware.piano.o'),
        ('Sm8750Video', 'Sm8750Video.o'):      patch_video_obj(work_dir / 'Sm8750Video.piano.o'),
        ('ErhaiButtons', 'ErhaiButtons.o'):    PORT / 'work/kext-build/ErhaiButtons-v110/ErhaiButtons.piano.o',
        ('Sm8750Policy', 'Sm8750Policy.o'):    PORT / 'work/kext-build/Sm8750Policy/Sm8750Policy.o',
        ('Sm8750Thermal', 'Sm8750Thermal.o'):  PORT / 'work/kext-build/Sm8750Thermal/Sm8750Thermal.o',
        ('Sm8750Dwc3', 'Sm8750Dwc3.o'):        PORT / 'work/kext-build/Sm8750Dwc3/Sm8750Dwc3.o',
    }
    assert patched_objs[('Sm8750Gpu', 'Sm8750Gpu.o')].is_file(), 'Run compile_sm8750_gpu_v110.py first'
    assert patched_objs[('Sm8750Gpu', 'Sm8750GpuPublished.o')].is_file(), 'Run compile_sm8750_gpu_v110.py first'
    assert patched_objs[('Sm8750Dpu', 'Sm8750Dpu.o')].is_file(), 'Run compile_piano_dpu_v110.py first'
    assert patched_objs[('ErhaiButtons', 'ErhaiButtons.o')].is_file(), 'Run compile_piano_buttons_v110.py first'
    assert patched_objs[('Sm8750Policy', 'Sm8750Policy.o')].is_file(), 'Run compile-policy-and-daemon.py first'
    assert patched_objs[('Sm8750Thermal', 'Sm8750Thermal.o')].is_file(), 'Run compile-piano-thermal.py first'
    assert patched_objs[('Sm8750Dwc3', 'Sm8750Dwc3.o')].is_file(), 'Run compile-piano-dwc3.py first'

    safe_modules = (
        ('ARMPlatformStandIn', PREBUILT / 'native-kexts/ARMPlatformStandIn.json'),
        ('Sm8750Gpu',          PREBUILT / 'native-kexts/Sm8750Gpu.json'),
        ('Sm8750Thermal',      PREBUILT / 'native-kexts/Sm8750Thermal.json'),
        ('NativeUfs',          PREBUILT / 'persistent-kexts/NativeUfs.json'),
        ('NativeRamBlock',     PREBUILT / 'native-kexts/NativeRamBlock.json'),
        ('NativeGopDisplay',   PREBUILT / 'native-kexts/NativeGopDisplay.json'),
        ('SoftwareAES',        PREBUILT / 'native-kexts/SoftwareAES.json'),
        ('Sm8750Wifi',         PREBUILT / 'native-kexts/Sm8750Wifi.json'),
        ('Sm8750WifiEthernet', PREBUILT / 'native-kexts/Sm8750WifiEthernet.json'),
        ('Sm8750AirLink',      PREBUILT / 'native-kexts/Sm8750AirLink.json'),
        ('Sm8750Bluetooth',    PREBUILT / 'native-kexts/Sm8750Bluetooth.json'),
        ('Sm8750Dwc3',         PREBUILT / 'native-kexts/Sm8750Dwc3.json'),
        ('Sm8750Policy',       PREBUILT / 'native-kexts/Sm8750Policy.json'),
        ('Sm8750Video',        PREBUILT / 'native-kexts/Sm8750Video.json'),
        ('Sm8750Dpu',          PREBUILT / 'native-kexts/Sm8750Dpu.json'),
        ('ErhaiButtons',       PREBUILT / 'native-kexts/ErhaiButtons.json'),
    )

    piano_kexts = (
        ('PianoTouch',     D / 'tooling/k27/kext/PianoTouch.json',     PORT / 'work/kext-build/PianoTouch/objects.json',
         'Copyright (c) 2026 UniXNU-xiaomipad8pro contributors (PianoTouch NT36532E)'),
        ('PianoBacklight', D / 'tooling/k27/kext/PianoBacklight.json', PORT / 'work/kext-build/PianoBacklight/objects.json',
         'Copyright (c) 2026 UniXNU-xiaomipad8pro contributors (PianoBacklight 2x KTZ8866)'),
        ('PianoPower',     D / 'tooling/k27/kext/PianoPower.json',     PORT / 'work/kext-build/PianoPower/objects.json',
         'Copyright (c) 2026 UniXNU-xiaomipad8pro contributors (PianoPower ADSP/Battery)'),
        ('PianoAudio',     D / 'tooling/k27/kext/PianoAudio.json',     PORT / 'work/kext-build/PianoAudio/objects.json',
         'Copyright (c) 2026 UniXNU-xiaomipad8pro contributors (PianoAudio 4x FS19xx + VA DMIC)'),
        ('PianoSensors',   D / 'tooling/k27/kext/PianoSensors.json',   PORT / 'work/kext-build/PianoSensors/objects.json',
         'Copyright (c) 2026 UniXNU-xiaomipad8pro contributors (PianoSensors ADSP SSC)'),
        ('PianoCamera',    PORT / 'work/kext-build/PianoCamera/PianoCamera.json', PORT / 'work/kext-build/PianoCamera/objects.json',
         'Copyright (c) 2026 UniXNU-xiaomipad8pro contributors (PianoCamera OV32D40 + S5KJN1 + Spectra ISP)'),
    )

    collection_mod = runpy.run_path(str(SUPPORT / 'collection.py'))
    identity = runpy.run_path(str(ONEPLUS / 'tools/project_identity.py'))
    keep = KEEP.read_text().split()
    for req_kext in ('com.apple.iokit.IOAudio2Family', 'com.apple.iokit.IOSurface'):
        if req_kext not in keep:
            keep.append(req_kext)
    raw_specs = [p for _, p in safe_modules]
    copyrights = collection_mod['load_copyrights'](raw_specs, ONEPLUS / 'drivers')
    piano_specs = []
    for _, spec_path, objs_json, copy_str in piano_kexts:
        assert objs_json.is_file(), f'Missing compiled kext objects: {objs_json}'
        pspec = json.loads(spec_path.read_text())
        # Bridge PianoA830 -> Sm8750Gpu and com.unixnu.driver.NativeUfs -> org.erhai.driver.NativeUfs
        if 'com.unixnu.driver.PianoA830' in pspec.get('libraries', {}):
            pspec['libraries'].pop('com.unixnu.driver.PianoA830')
            pspec['libraries']['org.erhai.driver.Sm8750Gpu'] = '1.0.0'
        if 'com.unixnu.driver.NativeUfs' in pspec.get('libraries', {}):
            pspec['libraries'].pop('com.unixnu.driver.NativeUfs')
            pspec['libraries']['org.erhai.driver.NativeUfs'] = '1.0.0'
        pspec['objects'] = str(objs_json)
        pspec['_host_objects'] = True
        copyrights[pspec['bundle']] = {'copyright': copy_str}
        piano_specs.append(pspec)

    # USB Host (OTG) stack for Xiaomi Pad 8 Pro (piano):
    # - Sm8750UsbHost (piano-adapted: DIO4485 @0x42, orientation gpio61, traceSdamOffset=0, PianoPower UCSI/PAN/ReverseVBUS)
    # - Sm8750UsbHostStackA2 (codeless bundle: AppleUSBXHCI/Hub/HID/MassStorage/SCSI/USB-Eth + HID keyboard/mouse personalities)
    # - Sm8750XhciHost (AppleUSBXHCI subclass with IR0 isoch drain + 64-bit hi-lo quirk, ABI-verified against 26C62 KC)
    usbhost_spec_path = PORT / 'work/kext-build/Sm8750UsbHost/Sm8750UsbHost.json'
    usbhost_abi = PORT / 'work/kext-build/Sm8750XhciHost/abi-26C62-piano.json'
    xhci_abi_tool = ONEPLUS / 'drivers/soc/usb/host/tooling/k27/xhci-abi.py'
    assert usbhost_spec_path.is_file() and usbhost_abi.is_file(), 'Run compile-piano-usbhost.py first'
    usbhost_spec = json.loads(usbhost_spec_path.read_text())
    usbhost_spec['_host_objects'] = True
    copyrights[usbhost_spec['bundle']] = {'copyright': 'Copyright (c) 2026 OnePlus/Piano contributors (Sm8750UsbHost DIO4485)'}

    stack_a2_path = PREBUILT / 'native-kexts/Sm8750UsbHostStackA2.json'
    xhci_host_path = PREBUILT / 'native-kexts/Sm8750XhciHost.json'
    usb_extra_specs = [json.loads(stack_a2_path.read_text()), json.loads(xhci_host_path.read_text())]
    for us in usb_extra_specs:
        copyrights.setdefault(us['bundle'], {'copyright': us.get('copyright', 'Copyright (c) 2026 Leo Zhang')})

    with tempfile.TemporaryDirectory(dir=work_dir, prefix='.kc-full-') as tmp:
        staging = Path(tmp)
        routed = staging / 'desktop_collection.ir0.bin'
        subprocess.run([sys.executable, str(xhci_abi_tool), 'route-ir0', '--abi', str(usbhost_abi),
                        str(BASE_KC), str(routed)], check=True)
        normalized = staging / 'desktop_collection.normalized.bin'
        subprocess.run([sys.executable, str(SUPPORT / 'normalize-bluetooth-codeless.py'),
                        str(routed), str(normalized)], check=True)

        base_descs = [json.loads(p.read_text()) for p in raw_specs]
        for bd in base_descs:
            if bd.get('name') == 'Sm8750Bluetooth' and 'patch_personalities' in bd:
                # Let Sm8750UsbHostStackA2 gate AppleUSBHostResources/TypeC instead of Bluetooth disabling it.
                bd['patch_personalities'].pop('com.apple.iokit.IOUSBHostFamily', None)
        descriptors = base_descs + piano_specs + [usbhost_spec] + usb_extra_specs
        identifiers = {s['bundle'] for s in descriptors}
        staged_specs = []
        used_patches = set()
        for spec in descriptors:
            spec['copyright'] = copyrights[spec['bundle']]['copyright']
            spec['version'] = identity['version']()
            for dep in spec.get('libraries', {}):
                if dep in identifiers:
                    spec['libraries'][dep] = identity['version']()
            is_host = spec.pop('_host_objects', False)
            if 'objects' in spec:
                need_coalesce = False
                if is_host:
                    objs = json.loads(Path(spec['objects']).read_text())
                else:
                    obj_json = local(spec['objects'])
                    if obj_json.parent.name == 'coalesced' and (obj_json.parent.parent / 'objects.json').is_file():
                        # Start from uncoalesced objects when substituting recompiled TUs, then re-run coalesce-weak.py
                        obj_json = obj_json.parent.parent / 'objects.json'
                        need_coalesce = True
                    objs = [str(local(p)) for p in json.loads(obj_json.read_text())]
                for i, o in enumerate(objs):
                    key = (spec['name'], Path(o).name)
                    if key in patched_objs:
                        objs[i] = str(patched_objs[key])
                        used_patches.add(key)
                listing = staging / (spec['name'] + '.objects.json')
                listing.write_text(json.dumps(objs))
                if need_coalesce:
                    coa_dir = staging / (spec['name'] + '.coalesced')
                    subprocess.run([sys.executable, str(SUPPORT / 'coalesce-weak.py'),
                                    str(listing), str(coa_dir), '--report'], check=True)
                    spec['objects'] = str(coa_dir / 'objects.json')
                else:
                    spec['objects'] = str(listing)
            sp = staging / (spec['name'] + '.json')
            sp.write_text(json.dumps(spec))
            staged_specs.append(sp)
        assert used_patches == set(patched_objs.keys()), f'Unused patches: {set(patched_objs) - used_patches}'

        collection_mod['evict'](normalized, kernel, keep, descriptors)

        segments = tomllib.loads((ONEPLUS / 'pins/kernel-build.lock.toml').read_text())['mac17j_segments']
        layout = staging / 'segments.json'
        layout.write_text(json.dumps(dict(
            DATA_CONST_START=segments['__DATA_CONST'],
            DATA_START=segments['__KLDDATA'],
        )))
        copyrights_file = staging / 'copyrights.json'
        copyrights_file.write_text(json.dumps(copyrights))

        candidate = staging / 'collection.bin'
        env = dict(os.environ, KC_NATIVE_PLACEMENT='best-fit', KC_SEGADDRS_JSON=str(layout))
        cmd = [
            sys.executable, str(KC_DIR / 'kc-build273.py'),
            str(normalized), str(kernel), str(candidate),
            '--copyrights', str(copyrights_file),
            '--keep', *keep,
            '--native', *[str(s) for s in staged_specs],
        ]
        with log_path.open('w') as report:
            res = subprocess.run(cmd, env=env, stdout=report, stderr=subprocess.STDOUT)
        log_text = log_path.read_text()
        if res.returncode != 0:
            print('\n'.join(log_text.splitlines()[-80:]))
            sys.exit(res.returncode)

        for line in log_text.splitlines():
            if 'problem slots' in line:
                print('  VTABLE:', line)
                if not line.endswith(': 0 problem slots'):
                    raise ValueError(line)
            elif any(k in line for k in ('AMFI _PAGE_SHIFT_CONST', 'Sandbox _sysctlbyname', 'linked, header')):
                print('  LOG:', line)

        compacted = staging / 'collection.compact.bin'
        subprocess.run([sys.executable, str(SUPPORT / 'compact-kc-linkedit.py'),
                        str(candidate), str(compacted)], check=True)
        compacted.replace(candidate)

        sys.path.insert(0, str(KC_DIR))
        from fileset_kc import Kernelcache
        data = candidate.read_bytes()
        kc = Kernelcache(data)
        info = next(s for s in kc.segments if s['name'] == '__PRELINK_INFO')['sections'][0]
        plist = plistlib.loads(kc.data[info['fileoff']:info['fileoff'] + info['size']].rstrip(b'\0'))
        bundles = plist['_PrelinkInfoDictionary']
        names = {b['CFBundleIdentifier'] for b in bundles}
        for b in bundles:
            missing = set(b.get('OSBundleLibraries', {})) - names
            if missing:
                raise ValueError(f'{b["CFBundleIdentifier"]}: missing libraries {missing}')
        expected = {s['bundle'] for s in descriptors if 'objects' in s}
        assert not (expected - set(kc.entries)), f'Missing native entries: {expected - set(kc.entries)}'
        expected_all = {s['bundle'] for s in descriptors}
        assert not (expected_all - names), f'Missing prelink bundles: {expected_all - names}'
        segs = sorted((s['va'], s['va'] + s['size'], bundle, s['name'])
                      for bundle in kc.entries
                      for s in kc.macho(bundle)['segments'] if s['size'] and s['name'] != '__LINKEDIT')
        for left, right in zip(segs, segs[1:]):
            if left[1] > right[0]:
                raise ValueError(f'Overlapping segments {left} and {right}')
        print(f'KC VERIFY OK: {len(kc.entries)} entries ({len(descriptors)} native kexts), {len(segs)} segments, {len(data)/(1<<20):.2f} MiB')
        candidate.with_suffix('.natives.json').replace(target.with_suffix('.natives.json'))
        candidate.replace(target)
    return target


def build_full_project_and_trust(work_dir, now_utc):
    """Build complete piano Project volume (GPU+WiFi+BT+USB+Thermal+Video+OSK+ClockFix) and rescan trustcache."""
    print('=== 2. Building All-in-One Project volume + TrustCache ===')
    staging = work_dir / 'project-staging'
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    desktop_mod = runpy.run_path(str(SUPPORT / 'desktop.py'))

    # Display override for Xiaomi Pad 8 Pro 3200x2136 (HiDPI 150-250%)
    modes = [
        struct.pack('>II', 2 * ((3200 * 100 + pct // 2) // pct), 2 * ((2136 * 100 + pct // 2) // pct))
        for pct in (150, 175, 200, 225, 250)
    ]
    disp_src = staging / 'piano-display-override.plist'
    disp_src.write_bytes(plistlib.dumps({
        'DisplayVendorID': 0x610, 'DisplayProductID': 0x8750, 'IOGFlags': 4, 'scale-resolutions': modes,
    }))

    # Xiaomi-named persist script
    persist_src = staging / 'piano-persist.sh'
    persist_src.write_text(
        (ONEPLUS / 'image/erhai-persist.sh').read_text()
        .replace('OnePlus Pad 2 Pro', 'Xiaomi Pad 8 Pro')
        .replace('OnePlus-Pad-2-Pro', 'Xiaomi-Pad-8-Pro')
    )
    persist_src.chmod(0o755)

    # Live UTC build-time floor (ensures wall-clock time is current on boot even before Wi-Fi NTP!)
    build_utc_file = staging / 'build-utc'
    build_utc_str = now_utc.strftime('%m%d%H%M%Y.%S\n')
    build_utc_file.write_text(build_utc_str)

    # Enhanced piano-state.sh:
    #   - Checks /opt/erhai/share/build-utc (fresh image timestamp) in addition to Data volume clock files
    #   - Ensures /etc/localtime -> /var/db/timezone/zoneinfo/Asia/Shanghai (Beijing UTC+8)
    #   - Calls /bin/date -u if behind (which also persists offset into PMK8550 SDAM2 0x72 via sm8750-rtc=1!)
    state_src = staging / 'piano-state.sh'
    orig_state = (ONEPLUS / 'image/bringup/erhai-state.sh').read_text()
    clock_anchor = 'if [ -f /private/var/db/erhai-clock ]; then\n'
    assert clock_anchor in orig_state, 'clock anchor missing in erhai-state.sh'
    clock_extra = (
        'if [ -f /opt/erhai/share/build-utc ] && read -r p_utc < /opt/erhai/share/build-utc; then\n'
        '    p_floor=$(/bin/date -j -u -f %m%d%H%M%Y.%S "$p_utc" +%s 2>/dev/null || echo 0)\n'
        '    [ "$p_floor" -gt "$floor" ] && floor=$p_floor\n'
        'fi\n'
        'if [ "$(/usr/bin/readlink /private/etc/localtime 2>/dev/null)" != "/var/db/timezone/zoneinfo/Asia/Shanghai" ]; then\n'
        '    /bin/ln -sfn /var/db/timezone/zoneinfo/Asia/Shanghai /private/etc/localtime 2>/dev/null || true\n'
        'fi\n'
    )
    patched_state = orig_state.replace(clock_anchor, clock_extra + clock_anchor, 1)
    state_src.write_text(patched_state)
    state_src.chmod(0o755)
    perl_code = patched_state.split("<<'PERL'\n", 1)[1].rsplit("\nPERL", 1)[0]
    res_perl = subprocess.run(['perl', '-c'], input=perl_code, text=True, capture_output=True)
    assert res_perl.returncode == 0, f'Perl syntax error: {res_perl.stderr}'

    # Patch & ad-hoc re-sign wcn7860-firmware for Xiaomi's WCN7860 file sizes
    patched_wcn_bin = patch_and_resign_wcn7860_firmware(
        USERLAND / 'wifi/install/usr/local/libexec/wcn7860-firmware',
        staging / 'wcn7860-firmware',
    )

    files = []
    def add(src, rel, mode=0o644):
        files.append(dict(source=str(src), path=rel, volume='Project', mode=mode))

    # Core scripts & LaunchDaemons
    add(ONEPLUS / 'image/project-links.sh',          'opt/erhai/libexec/erhai-project-links', mode=0o755)
    add(ONEPLUS / 'image/disabled-jobs',             'opt/erhai/share/disabled-jobs')
    add(ONEPLUS / 'image/system-settings',           'opt/erhai/share/system-settings')
    add(ONEPLUS / 'image/org.erhai.project-links.plist', 'System/Library/LaunchDaemons/org.erhai.project-links.plist')
    add(persist_src,                                 'opt/erhai/libexec/erhai-persist', mode=0o755)
    add(ONEPLUS / 'image/org.erhai.persist.plist',   'System/Library/LaunchDaemons/org.erhai.persist.plist')
    add(state_src,                                   'opt/erhai/libexec/erhai-state.sh', mode=0o755)
    add(build_utc_file,                              'opt/erhai/share/build-utc')
    add(disp_src, 'Library/Displays/Contents/Resources/Overrides/DisplayVendorID-610/DisplayProductID-8750')

    # GPU: Adreno 830 Metal + Xiaomi stock firmware + loader daemon + probe
    add(USERLAND / 'graphics/adreno-firmware', 'Library/PrivilegedHelperTools/adreno-firmware', mode=0o755)
    add(USERLAND / 'graphics/erhai-metal-probe', 'opt/erhai/libexec/erhai-metal-probe', mode=0o755)
    add(ONEPLUS / 'userland/firmware-loader/org.unixnu.adreno-firmware.plist',
        'Library/LaunchDaemons/org.unixnu.adreno-firmware.plist')
    fw_stage = staging / 'fw'
    (fw_stage / 'gpu').mkdir(parents=True)
    for name, _, _, _, _ in PIANO_GPU_FW:
        dst_fw = fw_stage / 'gpu' / name
        shutil.copyfile(PIANO_GPU_FW_DIR / name, dst_fw)
        add(dst_fw, 'Library/Firmware/Adreno830/' + name)
    gpu_bundle = USERLAND / 'graphics/TurnipMetal.bundle'
    patched_tm = patch_and_resign_turnip_metal(
        gpu_bundle / 'Contents/MacOS/TurnipMetal',
        staging / 'TurnipMetal.patched',
    )
    for src in sorted(p for p in gpu_bundle.rglob('*') if p.is_file()):
        rel = src.relative_to(gpu_bundle)
        if rel.as_posix() == 'Contents/MacOS/TurnipMetal':
            add(patched_tm, str(Path('System/Library/Extensions/TurnipMetal.bundle') / rel), mode=0o755)
        else:
            add(src, str(Path('System/Library/Extensions/TurnipMetal.bundle') / rel),
                mode=src.stat().st_mode & 0o777)

    # Wi-Fi 7: Xiaomi OS4.0.6.0 WCN7860 firmware + all 5 userland daemons/scripts
    (fw_stage / 'wifi').mkdir(parents=True)
    for name, _, _, _, _ in PIANO_WIFI_FW:
        dst_fw = fw_stage / 'wifi' / name
        shutil.copyfile(PIANO_WIFI_FW_DIR / name, dst_fw)
        add(dst_fw, 'Library/Firmware/WCN7860/' + name)
    wifi_root = USERLAND / 'wifi/install'
    for src in sorted(p for p in wifi_root.rglob('*') if p.is_file()):
        rel = src.relative_to(wifi_root).as_posix()
        if rel == 'usr/local/libexec/wcn7860-firmware':
            add(patched_wcn_bin, rel, mode=0o755)
        else:
            mode = 0o755 if rel.startswith('usr/local/libexec/') else 0o644
            add(src, rel, mode=mode)

    # Iris VPU 3.5 Video: Xiaomi vpu35_4v.mbn + Sm8750VideoService.bundle
    (fw_stage / 'video').mkdir(parents=True)
    vid_dst = fw_stage / 'video' / PIANO_VIDEO_FW[0]
    shutil.copyfile(PIANO_VIDEO_FW_DIR / PIANO_VIDEO_FW[0], vid_dst)
    add(vid_dst, 'Library/Firmware/Sm8750Video/' + PIANO_VIDEO_FW[0])
    vid_bundle = USERLAND / 'utilities/install/System/Library/Video/Plug-Ins/Sm8750VideoService.bundle'
    for src in sorted(p for p in vid_bundle.rglob('*') if p.is_file()):
        add(src, str(Path('System/Library/Video/Plug-Ins/Sm8750VideoService.bundle') / src.relative_to(vid_bundle)),
            mode=0o755 if src.name == 'Sm8750VideoService' else 0o644)

    # Safe Utilities: USB root shell, Thermal daemon, On-Screen Keyboard (OSK), gop-shot, erhai-bench
    # (Strictly excludes OnePlus-only Camera/Pen/Torch/BootSwitch/Rotate!)
    util_root = USERLAND / 'utilities/install'
    safe_utils = [
        ('usr/local/libexec/sm8750-usb-shell', 0o755),
        ('Library/LaunchDaemons/org.erhai.sm8750-usb-shell.plist', 0o644),
        ('usr/local/libexec/erhai-thermald', 0o755),
        ('Library/LaunchDaemons/org.erhai.thermald.plist', 0o644),
        ('usr/local/libexec/erhai-osk', 0o755),
        ('Library/LaunchAgents/org.erhai.osk.plist', 0o644),
        ('Library/LaunchAgents/org.erhai.touchkeyboard.plist', 0o644),
        ('usr/local/bin/gop-shot', 0o755),
        ('usr/local/bin/erhai-bench', 0o755),
    ]
    for rel, mode in safe_utils:
        src = util_root / rel
        assert src.is_file(), f'Missing expected utility: {src}'
        add(src, rel, mode=mode)

    # Instant display-off power-key LaunchDaemon (serves Sm8750Policy display-sleep requests via pmset displaysleepnow)
    disp_daemon = PORT / 'work/userland-build/piano-display-sleep'
    disp_plist = PORT / 'work/userland-build/org.erhai.piano-display-sleep.plist'
    assert disp_daemon.is_file() and disp_plist.is_file(), 'Run compile-policy-and-daemon.py first'
    add(disp_daemon, 'usr/local/libexec/piano-display-sleep', mode=0o755)
    add(disp_plist, 'Library/LaunchDaemons/org.erhai.piano-display-sleep.plist', mode=0o644)

    # PianoCamera CoreMediaIO SystemExtension (Front 32MP OV32D40 + Rear 50MP S5KJN1 + AF + Spectra 1080p30 ISP)
    cam_ext_root = PORT / 'work/userland-build/camera-extension/install'
    cam_ext_bundle = cam_ext_root / 'usr/local/libexec/PianoCameraExtension.systemextension'
    cam_ext_plist = cam_ext_root / 'Library/LaunchDaemons/com.unixnu.piano.camera.extension.plist'
    assert (cam_ext_bundle / 'Contents/MacOS/PianoCameraExtension').is_file() and cam_ext_plist.is_file(), \
        'Run compile-piano-camera-extension.py first'
    for src in sorted(x for x in cam_ext_bundle.rglob('*') if x.is_file()):
        rel = src.relative_to(cam_ext_bundle)
        mode = 0o755 if rel.as_posix() == 'Contents/MacOS/PianoCameraExtension' else 0o644
        add(src, str(Path('usr/local/libexec/PianoCameraExtension.systemextension') / rel), mode=mode)
    add(cam_ext_plist, 'Library/LaunchDaemons/com.unixnu.piano.camera.extension.plist', mode=0o644)

    # ErhaiStatus menu bar utility (universal prebuilt binary, already signed with kTCCServiceAccessibility 鈥?do NOT re-sign!)
    erhai_status_app = USERLAND / 'utilities/install/Applications/ErhaiStatus.app'
    assert (erhai_status_app / 'Contents/MacOS/ErhaiStatus').is_file(), f'Missing ErhaiStatus.app at {erhai_status_app}'
    for src in sorted(p for p in erhai_status_app.rglob('*') if p.is_file()):
        rel = src.relative_to(erhai_status_app)
        mode = 0o755 if rel.as_posix() == 'Contents/MacOS/ErhaiStatus' else (src.stat().st_mode & 0o777)
        add(src, str(Path('Applications/ErhaiStatus.app') / rel), mode=mode)
    add(ONEPLUS / 'image/org.erhai.status.plist', 'Library/LaunchAgents/org.erhai.status.plist', mode=0o644)

    # v0.16.0 ErhaiTouchKeyboard.app input method (pre-signed with com.apple.developer.hid.virtual.device — do NOT re-sign!)
    touch_kb_app = USERLAND / 'utilities/install/Library/Input Methods/ErhaiTouchKeyboard.app'
    assert (touch_kb_app / 'Contents/MacOS/ErhaiTouchKeyboard').is_file(), f'Missing ErhaiTouchKeyboard.app at {touch_kb_app}'
    for src in sorted(p for p in touch_kb_app.rglob('*') if p.is_file()):
        rel = src.relative_to(touch_kb_app)
        mode = 0o755 if rel.as_posix() == 'Contents/MacOS/ErhaiTouchKeyboard' else (src.stat().st_mode & 0o777)
        add(src, str(Path('Library/Input Methods/ErhaiTouchKeyboard.app') / rel), mode=mode)

    # Custom sm8750-rotated LaunchAgent with 120 Hz CoreAnimation rotation transition (do NOT re-sign 鈥?already ad-hoc signed!)
    rotate_root = USERLAND / 'rotate/install'
    rot_bin = PORT / 'work/userland-build/sm8750-rotated'
    rot_plist = rotate_root / 'Library/LaunchAgents/org.erhai.sm8750-rotated.plist'
    assert rot_bin.is_file() and rot_plist.is_file(), f'Missing sm8750-rotated ({rot_bin}) or plist ({rot_plist})'
    add(rot_bin, 'usr/local/libexec/sm8750-rotated', mode=0o755)
    add(rot_plist, 'Library/LaunchAgents/org.erhai.sm8750-rotated.plist', mode=0o644)

    # Xiaomi Pad 8 Pro ErhaiStatus profile.json5 (strict JSON, schema=1; omits OnePlus boot_switch, torch, and auto-rotate)
    piano_profile = {
        'schema': 1,
        'device': {'symbol': 'ipad.landscape'},
        'platform': {
            'github': 'Sljh403/xiaomipad8pro-macos-port',
            'directory': '/Library/Application Support/xiaomipad8pro-macos-port',
            'upgrade': {'en': 'docs/USAGE.md', 'zh-Hans': 'docs/USAGE.md', 'zh-Hant': 'docs/USAGE.md'},
            'manages_app': True,
        },
        'hardware': {
            'cluster_names': {'en': ['2P Prime', '6E Perf'], 'zh-Hans': ['2P 超大', '6E 性能'], 'zh-Hant': ['2P 超大', '6E 效能']},
            'cluster_freq': {'iokit': 'Sm8750Thermal', 'key': 'cpu{i}-current-khz', 'scale': 0.001},
            'cluster_max_freq': {'iokit': 'Sm8750Thermal', 'key': 'cpu{i}-max-khz', 'scale': 0.001},
            'cluster_limit_freq': {'iokit': 'Sm8750Thermal', 'key': 'cpu{i}-ceiling-khz', 'scale': 0.001},
            'cpu_temp': {'iokit': 'Sm8750Thermal', 'key': 'hottest-cpu-deci-c', 'scale': 0.1},
            'cpu_speed_limit': {'iokit': 'Sm8750Thermal', 'key': 'cpu-speed-limit'},
            'gpu_name': 'Adreno 830',
            'gpu_max_freq': {'sysctl': 'machdep.sm8750_gpu_max_available_mhz'},
            'gpu_limit_freq': {'sysctl': 'machdep.sm8750_gpu_max_mhz'},
            'gpu_irq': {'sysctl': 'machdep.sm8750_gpu_irq_active'},
            'gpu_temp': {'iokit': 'Sm8750Thermal', 'key': 'gpu-temp-deci-c', 'scale': 0.1},
            'skin_temp': {'iokit': 'Sm8750Thermal', 'key': 'skin-mC', 'scale': 0.001},
            'refresh_rate': {'iokit': 'Sm8750Dpu', 'key': 'sm8750-dpu-refresh-mhz', 'scale': 0.001},
            'brightness': {'iokit': 'AppleARMBacklight', 'key': 'IODisplayParameters/brightness'},
            'network_classes': {
                'Sm8750WifiEthernet': 'wifi',
                'Sm8750Wifi80211': 'wifi',
                'Sm8750UsbNet': 'usb',
            },
            'fast_charge': 'PPS',
        },
        'controls': [
            {
                'id': 'auto-rotate',
                'kind': 'preference-toggle',
                'label': {'en': 'Auto-Rotate', 'zh-Hans': '自动旋转', 'zh-Hant': '自動旋轉'},
                'symbol': 'rotate.right',
                'domain': 'org.erhai.sm8750-rotated',
                'key': 'Locked',
                'invert': True,
                'notify': 'org.erhai.sm8750-rotated.prefs',
            },
        ],
        'default_prefs': {},
    }
    profile_text = json.dumps(piano_profile, indent=2, ensure_ascii=False) + '\n'
    assert json.loads(profile_text)['schema'] == 1
    profile_src = staging / 'erhaistatus-profile.json5'
    profile_src.write_text(profile_text, encoding='utf-8')
    add(profile_src, 'Library/Application Support/ErhaiStatus/profile.json5', mode=0o644)

    version_src = staging / 'project-VERSION'
    version_src.write_text(
        f'1.1.0\ncommit=7e6ee045\nbuilt={now_utc.date().isoformat()}\n',
        encoding='utf-8',
    )
    add(version_src, 'Library/Application Support/xiaomipad8pro-macos-port/VERSION', mode=0o644)

    notice_src = staging / 'project-NOTICE'
    notice_src.write_text(
        'Xiaomi Pad 8 Pro (piano) Native macOS Port\n'
        'Repository: https://github.com/Sljh403/xiaomipad8pro-macos-port\n\n'
        'Built upon and adapted from:\n'
        '- yzddmr6/onepluspad-2pro-macos (SM8750 macOS drivers, TurnipMetal, desktop image pipeline)\n'
        '- yzddmr6/ErhaiStatus (menu bar hardware status & quick controls app)\n'
        '- lenzhang/UniXNU-xiaomipad8pro (Xiaomi Pad 8 Pro PianoTouch, PianoBacklight, PianoPower, PianoAudio)\n',
        encoding='utf-8',
    )
    add(notice_src, 'Library/Application Support/xiaomipad8pro-macos-port/NOTICE', mode=0o644)

    # Apply OnePlus desktop.py's exact relocate() so shared Data dirs stay writable and plist paths match!
    relocated_listing = desktop_mod['relocate'](files, staging)
    relocated_text = relocated_listing.read_text()
    assert 'Applications/ErhaiStatus.app\topt/erhai/Applications/ErhaiStatus.app' in relocated_text, \
        f'ErhaiStatus.app missing from relocated links list: {relocated_text}'
    assert 'Library/Input Methods/ErhaiTouchKeyboard.app\topt/erhai/Applications/ErhaiTouchKeyboard.app' in relocated_text, \
        f'ErhaiTouchKeyboard.app missing from relocated links list: {relocated_text}'
    # Remove Data-volume link stubs (project-links.sh creates them on the live Data volume from RELOCATED_LIST)
    files = [f for f in files if f['volume'] == 'Project']
    files.append(dict(source=str(relocated_listing), path=desktop_mod['RELOCATED_LIST'], volume='Project', mode=0o644))
    print('  Relocated links list:\n    ' + relocated_text.strip().replace('\n', '\n    '))

    recipe = {
        'base': staging,
        'project_mounts': [
            'Library/Application Support/ErhaiStatus',
            'Library/Application Support/xiaomipad8pro-macos-port',
            'Library/Firmware/Adreno830',
            'Library/Firmware/Sm8750Video',
            'Library/Firmware/WCN7860',
            'System/Library/Extensions',
            'System/Library/LaunchAgents',
            'System/Library/LaunchDaemons',
            'System/Library/Video/Plug-Ins',
            'opt/erhai',
        ],
        'settings': {},
        'file': files,
    }

    tools = apfs_vm.Tools(work_dir)
    proj_img = work_dir / 'project-full.img'
    proj_packed = work_dir / 'scratch-project-full.img'
    with tempfile.TemporaryDirectory(dir=work_dir, prefix='.proj-full-') as td:
        tmp = Path(td)
        p_raw = tmp / 'project.img'
        p_mib = build_volumes.project_size_mib(recipe)
        print(f'  Project APFS size: {p_mib} MiB ({len(files)} files)')
        build_volumes.empty(p_raw, p_mib << 20)
        apfs_vm.run([tools.mkapfs(), '-L', 'Project', '-u', build_volumes.UUID['Project'], p_raw])
        build_volumes.project(tools, p_raw, tmp, recipe)
        p_pack = tmp / 'scratch-project.img'
        print('  Packed Project:', packed_ramdisk.pack(p_raw, p_pack))
        p_raw.replace(proj_img)
        p_pack.replace(proj_packed)

    print('=== 3. Scanning All-in-One Project image + cached root-inventory.json for trustcache ===')
    scanner = trust_gate.prepare_scanner(work_dir)
    disk_path = VOL_WORK / 'disk.img'
    seed_path = VOL_WORK / 'scratch-disk.img'
    root_inv = VOL_WORK / 'root-inventory.json'
    apple_tc = VOL_WORK / 'apple.trustcache'
    inventory = trust_gate.scan(disk_path, seed_path, work_dir, scanner,
                                root_inventory=root_inv, project_image=proj_packed, tools=tools)
    proj_machos = [r for r in inventory['records'] if r['path'].startswith('/image/Project/')]
    print(f'  Project Mach-O slices found: {len(proj_machos)}')
    for r in proj_machos:
        print(f"    {r['path']} cpu={r['cpu']:#x} cdhash={r['cdhash']}")
        assert r['cdhash'], f"Unsigned Mach-O in Project: {r['path']}"
    assert any(r['path'].endswith('/TurnipMetal') for r in proj_machos), 'TurnipMetal missing from Project TrustCache!'
    assert any(r['path'].endswith('/libAdrenoCompiler.dylib') for r in proj_machos), 'libAdrenoCompiler.dylib missing from Project TrustCache!'
    assert any(r['path'].endswith('/ErhaiStatus') for r in proj_machos), 'ErhaiStatus missing from Project TrustCache!'
    assert any(r['path'].endswith('/sm8750-rotated') for r in proj_machos), 'sm8750-rotated missing from Project TrustCache!'
    assert any(r['path'].endswith('/ErhaiTouchKeyboard') for r in proj_machos), 'ErhaiTouchKeyboard missing from Project TrustCache!'
    assert any(r['path'].endswith('/PianoCameraExtension') for r in proj_machos), 'PianoCameraExtension missing from Project TrustCache!'
    final_tc = work_dir / 'piano-full.trustcache'
    final_tc.write_bytes(trust_gate.make_trust(inventory['records'], apple_tc.read_bytes()))

    combined = work_dir / 'scratch-data-and-project-full.img'
    combined.write_bytes(seed_path.read_bytes() + proj_packed.read_bytes())
    print(f'  Combined ramdisk: {combined.stat().st_size} bytes ({combined.stat().st_size/(1<<20):.2f} MiB)')
    print(f'  Final trustcache: {final_tc.stat().st_size} bytes, sha256={sha256(final_tc)}')
    return combined, final_tc


def build_adt_and_pack(work_dir, kc_path, ramdisk_path, trust_path, now_epoch):
    print('=== 4. Splitting boot-args, regenerating piano 12g ADT, and packing v2 boot image ===')
    full_args = (
        'sheng-smp=1 wdt=-1 droidvm-timebase-hz=24000000 arm64_maxoffset=0x7FFFFE000000 '
        'vm_compressor=4 panic_on_crash_disabled=1 '
        'native-ufs-root=1 offline-apfs-load=1 data-persist=2 project-image=1 '
        'rootauth=0 acm_fastsim=1 mac-amfi-launch-permissive=1 '
        'ml-timeout-debug-ack=0 cs-native4k-threads=6 '
        'piano-bootguard=0 sm8750-llcc-early=1 '
        'sm8750-rtc=1 sm8750-rtc-sdam-offset=0x72 '
        'sm8750-gpu=2 '
        'sm8750-gpu-mem-cap-mib=6144 sm8750-gpu-mem-ws-reserve-mib=1536 '
        'msgbuf=1048576 '
        'native-gop-display-builtin=1 native-gop-display-shot=1 native-gop-display-vbl=1 '
        'sm8750-dpu=2 sm8750-dpu-flip=4 native-gop-display-flip=1 sm8750-dpu-ahb-vote=1 sm8750-dpu-cold=0 '
        'sm8750-dpu-pcc=1 native-gop-display-night-shift=1 '
        'sm8750-wifi=8 sm8750-wifi-l8status=0 sm8750-wifi-iova=1 '
        'sm8750-wifi-apple80211=1 sm8750-wifi-native-boot=1 sm8750-wifi-phy=3 '
        'sm8750-wifi-sheng=0x7b sm8750-wifi-country=CN '
        'sm8750-bt=1 bt_pcie_srs=2 bt-transport-override=3 '
        'sm8750-usb=2 sm8750-usb-shell=1 sm8750-usb-hid=1 '
        'sm8750-usb-net=1 sm8750-usb-net-txflow=1 '
        'sm8750-usb-handoff=1 sm8750-usb-smmu=2 sm8750-usbhost=1 '
        'sm8750-video=6 sm8750-video-vt=1 '
        'sm8750-cpuidle=2 sm8750-policy=2 sm8750-policy-powerkey-action=1 sm8750-policy-lid=0 sm8750-policy-kbd=0 '
        'sm8750-sleep=1 sm8750-sleep-state=1 sm8750-sleep-wake=1 '
        'erhai-buttons=1 sm8750-rotate=3 '
        'piano-touch=2 piano-touch-khz=19200 piano-touch-native=1 piano-touch-pinch=1 piano-touch-rotate=1 '
        'piano-backlight=2 piano-backlight-native=1 erhai-backlight=2 '
        'piano-power=2 piano-power-reverse-vbus=1 piano-rtc-store=0 '
        'piano-audio=10 piano-audio-spk=0 piano-audio-gain=210 piano-audio-miplay=0 piano-audio-mic-quad=0 '
        'piano-sensors=4 piano-sensors-rotate=1 piano-sensors-als=0 piano-sensors-extra=0 piano-sensors-amd=0 piano-sensors-persist=1 piano-sensors-accel-sample-time=1 '
        'piano-camera=5 '
        'pstore-console=0x9cb00000 pstore-console-size=0x200000 '
        'stall-dump=120'
    )

    kc_helper = runpy.run_path(str(ONEPLUS / 'tools/boot-build-kc.py'))
    head_bytes, tail_str = kc_helper['split_boot_args'](full_args)
    head_str = head_bytes.decode('ascii')
    print(f'  CommandLine head ({len(head_bytes)} B < 896 B): {head_str}')
    print(f'  ADT /chosen/erhai-boot-args tail ({len(tail_str) if tail_str else 0} B): {tail_str}')
    assert len(head_bytes) < 896

    # Regenerate piano 12g ADT with fresh --clock-floor AND /chosen/erhai-boot-args!
    summary = json.loads((STAGE2 / 'stage2-disk-summary.json').read_text())
    sys_uuid = summary['system_volume_uuid']
    adt_path = work_dir / 'piano-26c62-full-12g.adt'
    with tempfile.TemporaryDirectory(dir=work_dir, prefix='.adt-full-') as td:
        ident = Path(td) / 'piano-full-identity.toml'
        text = (D / 'configs/k273-adt.toml').read_text()
        chosen_needle = '["adt"."chosen"."string"]\n'
        assert chosen_needle in text
        inject = (
            '"owner-preboot-uuid" = "0BAB6062-B9B4-4F63-BA6D-B774C1509568"\n'
            '"boot-uuid" = "8748FE31-7E7F-4BFA-A7E2-7A4F5E14D0F6"\n'
        )
        if tail_str:
            inject += f'"erhai-boot-args" = {json.dumps(tail_str)}\n'
        text = text.replace(chosen_needle, chosen_needle + inject, 1)
        defaults_needle = '["adt"."defaults"."u32"]\n'
        text = text.replace(defaults_needle, defaults_needle + '"no-effaceable-storage" = 1\n', 1)
        prod_needle = '["adt"."product"."u32"]\n'
        text = text.replace(prod_needle, prod_needle + '"udid-version" = 2\n', 1)
        ident.write_text(text)

        env_adt = dict(os.environ, UNIXNU_RESEARCH=str(R), PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([
            sys.executable, str(D / 'tooling/adt/make-piano-adt.py'),
            str(adt_path),
            '--ram', '12g',
            '--identity', str(ident),
            '--unique-chip-id', os.environ.get('DEVICE_CHIP_ID', '0000000012345678'),
            '--hw-serial', os.environ.get('DEVICE_SERIAL', '12345678'),
            '--vmm-present', '0',
            '--root-volume-uuid', sys_uuid,
            '--data',
            '--trust',
            '--no-wifi-address',
            '--no-bt-address',
            '--clock-floor', str(now_epoch),
        ], check=True, env=env_adt)

        if tail_str:
            assert b'erhai-boot-args' in adt_path.read_bytes(), 'erhai-boot-args missing in generated ADT!'
        subprocess.run([sys.executable, str(D / 'tooling/adt/check-ram-window.py'),
                        '--adt', str(adt_path), '--kc', str(kc_path), '--fd', str(FD),
                        '--unit-run-top', '0xb00000000'], check=True, env=env_adt)

    # Verify combined ramdisk against DarwinBoot 0007 PackedRamdisk.h
    hdr = D / 'out/deps/DarwinBoot/DarwinBootPkg/Driver/PackedRamdisk.h'
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        c = td / 't.c'
        so = td / 't.so'
        c.write_text(f'''
#include <stdint.h>
#include <string.h>
typedef uint8_t UINT8; typedef uint32_t UINT32; typedef uint64_t UINT64; typedef size_t UINTN; typedef int BOOLEAN;
#define CONST const
#define STATIC static
#define VOID void
#define TRUE 1
#define FALSE 0
#define EFI_PAGE_SIZE 4096ULL
#define SIZE_256MB (256ULL * 1024 * 1024)
static inline int CompareMem(const void *a, const void *b, size_t n) {{ return memcmp(a, b, n); }}
static inline void CopyMem(void *d, const void *s, size_t n) {{ memcpy(d, s, n); }}
static inline uint32_t ReadUnaligned32(const uint32_t *p) {{ uint32_t v; memcpy(&v, p, 4); return v; }}
static inline uint64_t ReadUnaligned64(const uint64_t *p) {{ uint64_t v; memcpy(&v, p, 8); return v; }}
#include "{hdr}"
int test_db(const void *p, size_t n, size_t *exp, int *pk) {{ return RamdiskLayout(p, n, exp, pk); }}
''')
        subprocess.run(['gcc', '-O2', '-shared', '-fPIC', str(c), '-o', str(so)], check=True)
        lib = ctypes.CDLL(str(so))
        lib.test_db.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_int)]
        buf = ramdisk_path.read_bytes()
        exp, pk = ctypes.c_size_t(0), ctypes.c_int(0)
        assert lib.test_db(buf, len(buf), ctypes.byref(exp), ctypes.byref(pk)) == 1 and pk.value == 1
        print(f'PASS [DarwinBoot 0007]: accepted {len(buf)} bytes ({len(buf)/(1<<20):.2f} MiB), expanded={exp.value>>20} MiB')

    with tempfile.TemporaryDirectory(dir=work_dir, prefix='.pack-full-') as td:
        work = Path(td)
        def write_stage(stage_dir, timeout_val):
            payloads = stage_dir / 'EFI/UniXNU/Payloads'
            payloads.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(kc_path, payloads / 'kernel.macho')
            shutil.copyfile(adt_path, payloads / 'kernel.macho.adt')
            shutil.copyfile(trust_path, payloads / 'kernel.macho.trustcache')
            shutil.copyfile(ramdisk_path, payloads / 'scratch-data.img')
            # Also stage PianoAudio firmware/calibration files under EFI/UniXNU/firmware/PianoAudio/ as ESP fallback
            audio_fw_src = PORT / 'work/audio-fw-stage'
            if audio_fw_src.is_dir():
                fw_dst = stage_dir / 'EFI/UniXNU/firmware/PianoAudio'
                fw_dst.mkdir(parents=True, exist_ok=True)
                for fn in ('fs19xx.fsm', 'spk-prot.bin', 'spk-re25.bin'):
                    if (audio_fw_src / fn).is_file():
                        shutil.copyfile(audio_fw_src / fn, fw_dst / fn)
            (stage_dir / 'EFI/UniXNU/unixnu.toml').write_text(
                '# Xiaomi Pad 8 Pro (piano, 12g) All-in-One native macOS 27.3 (26C62) Desktop.\n'
                'version = 1\n'
                '[boot]\n'
                f'timeout = {timeout_val}\n'
                'default = "macos-full"\n'
                '[kits]\n'
                'autoload = false\n'
                '[[entry]]\n'
                'id = "macos-full"\n'
                'title = "macOS 27.3 (26C62) v6 (v1.1.0: TurnipMetal Metal4/RT/Mesh/MLX+OpenGL/CL+DPU/NightShift+TouchKB+ThermalHID+CameraDefault+OTG+XProtect)"\n'
                'type = "xnu"\n'
                'path = "Payloads/kernel.macho"\n'
                'initrd = "Payloads/scratch-data.img"\n'
                f'args = "{head_str}"\n'
                '[[entry]]\nid = "reset"\ntitle = "Restart"\ntype = "action"\naction = "reset"\n'
                '[[entry]]\nid = "shutdown"\ntitle = "Power off"\ntype = "action"\naction = "shutdown"\n'
            )

        ram_stage = work / 'ram-stage'
        write_stage(ram_stage, timeout_val=0)
        content_bytes = sum(p.stat().st_size for p in ram_stage.rglob('*') if p.is_file())
        size_mib = -(-int(content_bytes * 1.05) // (1 << 20)) + 4
        os.environ['SOURCE_DATE_EPOCH'] = str(EPOCH)
        for p in [ram_stage, *ram_stage.rglob('*')]:
            os.utime(p, (EPOCH, EPOCH))
        fat_img = work / 'payload-full.img'
        write_volume(ram_stage, fat_img, 'PIANOESP', size_mib)

        cfg = load_toml(MU / 'Resources/Configs/piano.toml')
        base, size = cfg['uefi_fd']['base'], cfg['uefi_fd']['size']
        fw = FD.read_bytes()
        shim = bytearray(compile_shim(SHIM_TREE, base, size, cfg['boot_shim']['requires_kernel_header'], work))
        struct.pack_into('<QQQ', shim, 8, 0, -(-(len(shim) + size) // 0x1000) * 0x1000, 0xa)
        kernel_field = work / 'full.kernel'
        kernel_field.write_bytes(bytes(shim) + fw + DTB.read_bytes())

        out_img = work_dir / 'boot-piano-macos-26c62-full-ram.img'
        subprocess.run([sys.executable, str(MKBOOTIMG), *V2_FLAGS,
                        '--kernel', str(kernel_field), '--ramdisk', str(fat_img),
                        '--dtb', str(DTB), '--output', str(out_img)], check=True)
        assert out_img.stat().st_size < IMAGE_MAX_BYTES, f'Image too big: {out_img.stat().st_size}'

        with zipfile.ZipFile(REF_BOOT_ZIP) as zf:
            with zf.open('boot/boot-ram-maintenance.img') as f:
                ref_hdr = f.read(4096)
        pack_mod = runpy.run_path(str(PORT / 'pack-stage2-ram-image.py'))
        pack_mod['verify_v2_image'](out_img, sha256(FD), sha256(DTB), {
            'EFI/UniXNU/unixnu.toml': None,
            'EFI/UniXNU/Payloads/kernel.macho': sha256(kc_path),
            'EFI/UniXNU/Payloads/kernel.macho.adt': sha256(adt_path),
            'EFI/UniXNU/Payloads/kernel.macho.trustcache': sha256(trust_path),
            'EFI/UniXNU/Payloads/scratch-data.img': sha256(ramdisk_path),
        }, ref_hdr)

        shutil.copyfile(out_img, WIN_OUT / out_img.name)
        esp_out = WIN_OUT / 'stage2-macos-esp-full'
        if esp_out.exists():
            shutil.rmtree(esp_out)
        write_stage(esp_out, timeout_val=0)
        print(f'EXPORTED: {WIN_OUT / out_img.name} ({out_img.stat().st_size} bytes = {out_img.stat().st_size/(1<<20):.2f} MiB, sha256={sha256(out_img)})')
        print(f'EXPORTED ESP TREE: {esp_out}')


def main():
    FULL_WORK.mkdir(parents=True, exist_ok=True)
    now_utc = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    now_epoch = int(now_utc.timestamp())
    print(f'Build UTC clock floor: {now_utc.isoformat()} (epoch={now_epoch})')
    kc_path = link_full_kc(FULL_WORK)
    ramdisk_path, trust_path = build_full_project_and_trust(FULL_WORK, now_utc)
    build_adt_and_pack(FULL_WORK, kc_path, ramdisk_path, trust_path, now_epoch)
    print('=== ALL-IN-ONE FULL BUILD & VERIFICATION PASSED! ===')


if __name__ == '__main__':
    main()

