#!/usr/bin/env python3
"""Build Stage 2+GPU (Adreno 830 Metal!) non-destructive boot image for Xiaomi Pad 8 Pro (piano, 12g).

What this adds on top of Stage 2 (ZERO re-flashing of the 21 GiB `macos` UFS partition!):
  1. Patches ONLY the 4 firmware {length, sha256} entries in a copy of Sm8750Gpu/VendorFirmware.o
     to match Xiaomi Pad 8 Pro's verified stock Adreno 830 firmware (gmu/sqe/aqe/zap).
  2. Links `kernelcollection-piano-stage2-gpu.bin` = 5 verified safe kexts + `Sm8750Gpu` (6 kexts total,
     ZERO OnePlus board drivers!).
  3. Rebuilds ONLY `scratch-project.img` adding:
       - System/Library/Extensions/NativeAdrenoMetal.bundle/**
       - Library/Firmware/Adreno830/{gen80000_gmu.bin,gen80000_sqe.fw,gen80000_aqe.fw,gen80000_zap.mbn} (Xiaomi piano stock!)
       - opt/erhai/libexec/{adreno-firmware,erhai-metal-probe}
       - System/Library/LaunchDaemons/org.unixnu.adreno-firmware.plist (relocated to /opt/erhai/libexec/adreno-firmware)
  4. Re-scans ONLY the Project image (reusing cached root-inventory.json!) to produce `piano-stage2-gpu.trustcache`
     covering every Metal/Vulkan/firmware-loader Mach-O binary.
  5. Packs and fully verifies `boot-piano-macos-26c62-stage2-gpu-ram.img` + updates `stage2-macos-esp/`.
"""
import ctypes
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
GPU_WORK = PORT / 'work/stage2-gpu'
PIANO_FW_DIR = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'piano-gpu-fw'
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
    """Copy Sm8750Gpu/VendorFirmware.o and patch ONLY the 4 kFiles[] {length, sha256} entries to piano's."""
    src = PREBUILT / 'native-kexts/Sm8750Gpu/VendorFirmware.o'
    blob = bytearray(src.read_bytes())
    for name, old_len, old_hex, new_len, new_hex in PIANO_GPU_FW:
        # Verify our local Xiaomi piano firmware file first
        fw_file = PIANO_FW_DIR / name
        assert fw_file.is_file() and fw_file.stat().st_size == new_len, f'Bad firmware file size: {fw_file}'
        assert sha256(fw_file) == new_hex, f'Bad firmware sha256: {fw_file}'

        old_rec = struct.pack('<I', old_len) + bytes.fromhex(old_hex)
        new_rec = struct.pack('<I', new_len) + bytes.fromhex(new_hex)
        assert blob.count(old_rec) == 1, f'Expected exact 1 occurrence of {name} record in VendorFirmware.o'
        at = blob.find(old_rec)
        blob[at:at + len(old_rec)] = new_rec
        print(f'Patched VendorFirmware.o [{name}] @ {at:#x}: len {old_len}->{new_len}, sha256 -> {new_hex[:16]}...')
    dst.write_bytes(bytes(blob))
    return dst


def link_stage2_gpu_kc(work_dir):
    """Link 5 verified safe kexts + Sm8750Gpu (with patched piano VendorFirmware.o)."""
    print('=== 1. Linking Stage 2+GPU Kernel Collection (6 kexts: 5 safe + Sm8750Gpu) ===')
    target = work_dir / 'kernelcollection-piano-stage2-gpu.bin'
    log_path = work_dir / 'collection-piano-stage2-gpu.log'
    kernel = PREBUILT / 'builder/out/k27/kernel.macho'
    patched_vf = patch_vendor_firmware_obj(work_dir / 'VendorFirmware.piano.o')

    # Sm8750Wifi (with sm8750-wifi=0: chip never touched!) + Sm8750WifiEthernet publish the
    # built-in primary en0 interface required by IOTimeSyncClockManager / clocksyncd so
    # WindowServer can obtain its TimeSync clock ID and start compositing.
    safe_gpu_modules = (
        ('ARMPlatformStandIn', PREBUILT / 'native-kexts/ARMPlatformStandIn.json'),
        ('NativeUfs',          PREBUILT / 'persistent-kexts/NativeUfs.json'),
        ('NativeRamBlock',     PREBUILT / 'native-kexts/NativeRamBlock.json'),
        ('NativeGopDisplay',   PREBUILT / 'native-kexts/NativeGopDisplay.json'),
        ('SoftwareAES',        PREBUILT / 'native-kexts/SoftwareAES.json'),
        ('Sm8750Gpu',          PREBUILT / 'native-kexts/Sm8750Gpu.json'),
        ('Sm8750Wifi',         PREBUILT / 'native-kexts/Sm8750Wifi.json'),
        ('Sm8750WifiEthernet', PREBUILT / 'native-kexts/Sm8750WifiEthernet.json'),
    )

    collection_mod = runpy.run_path(str(SUPPORT / 'collection.py'))
    identity = runpy.run_path(str(ONEPLUS / 'tools/project_identity.py'))
    keep = KEEP.read_text().split()
    raw_specs = [p for _, p in safe_gpu_modules]
    copyrights = collection_mod['load_copyrights'](raw_specs, ONEPLUS / 'drivers')

    with tempfile.TemporaryDirectory(dir=work_dir, prefix='.kc-gpu-') as tmp:
        staging = Path(tmp)
        normalized = staging / 'desktop_collection.normalized.bin'
        subprocess.run([sys.executable, str(SUPPORT / 'normalize-bluetooth-codeless.py'),
                        str(BASE_KC), str(normalized)], check=True)

        descriptors = [json.loads(p.read_text()) for p in raw_specs]
        identifiers = {s['bundle'] for s in descriptors}
        staged_specs = []
        for spec in descriptors:
            spec['copyright'] = copyrights[spec['bundle']]['copyright']
            spec['version'] = identity['version']()
            for dep in spec.get('libraries', {}):
                if dep in identifiers:
                    spec['libraries'][dep] = identity['version']()
            if 'objects' in spec:
                objs = [str(local(p)) for p in json.loads(local(spec['objects']).read_text())]
                if spec['name'] == 'Sm8750Gpu':
                    replaced = 0
                    for i, o in enumerate(objs):
                        if Path(o).name == 'VendorFirmware.o':
                            objs[i] = str(patched_vf)
                            replaced += 1
                    assert replaced == 1, f'Expected 1 VendorFirmware.o in Sm8750Gpu objects, got {replaced}'
                listing = staging / (spec['name'] + '.objects.json')
                listing.write_text(json.dumps(objs))
                spec['objects'] = str(listing)
            sp = staging / (spec['name'] + '.json')
            sp.write_text(json.dumps(spec))
            staged_specs.append(sp)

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
            print('\n'.join(log_text.splitlines()[-60:]))
            sys.exit(res.returncode)

        for line in log_text.splitlines():
            if 'problem slots' in line:
                print('VTABLE:', line)
                if not line.endswith(': 0 problem slots'):
                    raise ValueError(line)
            elif any(k in line for k in ('AMFI _PAGE_SHIFT_CONST', 'Sandbox _sysctlbyname', 'linked, header')):
                print('LOG:', line)

        compacted = staging / 'collection.compact.bin'
        subprocess.run([sys.executable, str(SUPPORT / 'compact-kc-linkedit.py'),
                        str(candidate), str(compacted)], check=True)
        compacted.replace(candidate)

        # Readback check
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
        expected = {s['bundle'] for s in descriptors}
        assert not (expected - set(kc.entries)), f'Missing native entries: {expected - set(kc.entries)}'
        segs = sorted((s['va'], s['va'] + s['size'], bundle, s['name'])
                      for bundle in kc.entries
                      for s in kc.macho(bundle)['segments'] if s['size'] and s['name'] != '__LINKEDIT')
        for left, right in zip(segs, segs[1:]):
            if left[1] > right[0]:
                raise ValueError(f'Overlapping segments {left} and {right}')
        print(f'KC VERIFY OK: {len(kc.entries)} entries, {len(segs)} segments, {len(data)/(1<<20):.2f} MiB')
        candidate.with_suffix('.natives.json').replace(target.with_suffix('.natives.json'))
        candidate.replace(target)
    return target


def build_gpu_project_and_trust(work_dir):
    """Build piano Stage 2+GPU Project volume (Metal bundle + Xiaomi Adreno 830 fw + scripts) and rescan trustcache."""
    print('=== 2. Building Stage 2+GPU Project volume (NativeAdrenoMetal + Xiaomi Adreno 830 FW) ===')
    staging = work_dir / 'project-staging'
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    # Display override for Xiaomi Pad 8 Pro 3200x2136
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

    # Relocated org.unixnu.adreno-firmware.plist -> /opt/erhai/libexec/adreno-firmware
    fw_plist = staging / 'org.unixnu.adreno-firmware.plist'
    fw_plist.write_text(
        (ONEPLUS / 'userland/firmware-loader/org.unixnu.adreno-firmware.plist').read_text()
        .replace('/Library/PrivilegedHelperTools/adreno-firmware', '/opt/erhai/libexec/adreno-firmware')
    )

    relocated_list = staging / 'relocated-list'
    relocated_list.write_text('Library/Displays\topt/erhai/share/Displays\n')

    # Enhanced piano-state.sh: keeps all erhai-state monitoring + dumps NativeGopDisplay/AGXAccelerator/WindowServer
    # diagnostics if Dock has not appeared, and respawns WindowServer once after AGXAccelerator is registered.
    state_src = staging / 'piano-state.sh'
    orig_state = (ONEPLUS / 'image/bringup/erhai-state.sh').read_text()
    diag_hook = (Path(__file__).resolve().parent / 'piano-state-diag.pl').read_text()
    anchor1 = 'my $healthy_passes = 0;\n'
    anchor2 = '    my $reported_now = new_reports();\n'
    assert anchor1 in orig_state and anchor2 in orig_state, 'erhai-state.sh anchors not found'
    patched_state = orig_state.replace(anchor1, diag_hook + anchor1, 1).replace(
        anchor2, anchor2 + '    piano_diag_tick($window_pid, \\%running) if $watch;\n', 1
    )
    state_src.write_text(patched_state)
    state_src.chmod(0o755)
    perl_code = patched_state.split("<<'PERL'\n", 1)[1].rsplit("\nPERL", 1)[0]
    res_perl = subprocess.run(['perl', '-c'], input=perl_code, text=True, capture_output=True)
    assert res_perl.returncode == 0, f'Perl syntax error: {res_perl.stderr}'
    print('Perl syntax check PASS:', res_perl.stderr.strip())

    # Stage Xiaomi piano Adreno 830 firmware locally in WSL2
    fw_local = staging / 'fw'
    fw_local.mkdir()
    files = [
        dict(source=str(ONEPLUS / 'image/project-links.sh'),
             path='opt/erhai/libexec/erhai-project-links', volume='Project', mode=0o755),
        dict(source=str(ONEPLUS / 'image/disabled-jobs'),
             path='opt/erhai/share/disabled-jobs', volume='Project', mode=0o644),
        dict(source=str(ONEPLUS / 'image/org.erhai.project-links.plist'),
             path='System/Library/LaunchDaemons/org.erhai.project-links.plist', volume='Project', mode=0o644),
        dict(source=str(persist_src),
             path='opt/erhai/libexec/erhai-persist', volume='Project', mode=0o755),
        dict(source=str(ONEPLUS / 'image/org.erhai.persist.plist'),
             path='System/Library/LaunchDaemons/org.erhai.persist.plist', volume='Project', mode=0o644),
        dict(source=str(state_src),
             path='opt/erhai/libexec/erhai-state.sh', volume='Project', mode=0o755),
        dict(source=str(disp_src),
             path='opt/erhai/share/Displays/Contents/Resources/Overrides/DisplayVendorID-610/DisplayProductID-8750',
             volume='Project', mode=0o644),
        dict(source=str(relocated_list),
             path='opt/erhai/share/relocated', volume='Project', mode=0o644),
        # GPU firmware loader daemon & probe
        dict(source=str(USERLAND / 'graphics/adreno-firmware'),
             path='opt/erhai/libexec/adreno-firmware', volume='Project', mode=0o755),
        dict(source=str(USERLAND / 'graphics/erhai-metal-probe'),
             path='opt/erhai/libexec/erhai-metal-probe', volume='Project', mode=0o755),
        dict(source=str(fw_plist),
             path='System/Library/LaunchDaemons/org.unixnu.adreno-firmware.plist', volume='Project', mode=0o644),
    ]

    for name, _, _, _, _ in PIANO_GPU_FW:
        dst_fw = fw_local / name
        shutil.copyfile(PIANO_FW_DIR / name, dst_fw)
        files.append(dict(source=str(dst_fw), path='Library/Firmware/Adreno830/' + name, volume='Project', mode=0o644))

    bundle = USERLAND / 'graphics/NativeAdrenoMetal.bundle'
    for src in sorted(p for p in bundle.rglob('*') if p.is_file()):
        target_rel = Path('System/Library/Extensions/NativeAdrenoMetal.bundle') / src.relative_to(bundle)
        files.append(dict(source=str(src), path=str(target_rel), volume='Project', mode=src.stat().st_mode & 0o777))

    recipe = {
        'base': staging,
        'project_mounts': [
            'Library/Firmware/Adreno830',
            'System/Library/Extensions',
            'System/Library/LaunchDaemons',
            'opt/erhai',
        ],
        'settings': {},
        'file': files,
    }

    tools = apfs_vm.Tools(work_dir)
    proj_img = work_dir / 'project-gpu.img'
    proj_packed = work_dir / 'scratch-project-gpu.img'
    with tempfile.TemporaryDirectory(dir=work_dir, prefix='.proj-gpu-') as td:
        tmp = Path(td)
        p_raw = tmp / 'project.img'
        p_mib = build_volumes.project_size_mib(recipe)
        print(f'Project APFS size: {p_mib} MiB')
        build_volumes.empty(p_raw, p_mib << 20)
        apfs_vm.run([tools.mkapfs(), '-L', 'Project', '-u', build_volumes.UUID['Project'], p_raw])
        build_volumes.project(tools, p_raw, tmp, recipe)
        p_pack = tmp / 'scratch-project.img'
        print('Packed Project:', packed_ramdisk.pack(p_raw, p_pack))
        p_raw.replace(proj_img)
        p_pack.replace(proj_packed)

    print('=== 3. Scanning GPU Project image + cached root-inventory.json for final trustcache ===')
    scanner = trust_gate.prepare_scanner(work_dir)
    disk_path = VOL_WORK / 'disk.img'
    seed_path = VOL_WORK / 'scratch-disk.img'
    root_inv = VOL_WORK / 'root-inventory.json'
    apple_tc = VOL_WORK / 'apple.trustcache'
    inventory = trust_gate.scan(disk_path, seed_path, work_dir, scanner,
                                root_inventory=root_inv, project_image=proj_packed, tools=tools)
    proj_machos = [r for r in inventory['records'] if r['path'].startswith('/image/Project/')]
    print(f'Project Mach-O slices found: {len(proj_machos)}')
    for r in proj_machos:
        print(f"  {r['path']} cpu={r['cpu']:#x} cdhash={r['cdhash']}")
        assert r['cdhash'], f"Unsigned Mach-O in Project: {r['path']}"
    final_tc = work_dir / 'piano-stage2-gpu.trustcache'
    final_tc.write_bytes(trust_gate.make_trust(inventory['records'], apple_tc.read_bytes()))

    combined = work_dir / 'scratch-data-and-project-gpu.img'
    combined.write_bytes(seed_path.read_bytes() + proj_packed.read_bytes())
    print(f'Combined ramdisk: {combined.stat().st_size} bytes ({combined.stat().st_size/(1<<20):.2f} MiB)')
    print(f'Final GPU trustcache: {final_tc.stat().st_size} bytes, sha256={sha256(final_tc)}')
    return combined, final_tc


def pack_gpu_boot_image(work_dir, kc_path, ramdisk_path, trust_path):
    print('=== 4. Packing and verifying boot-piano-macos-26c62-stage2-gpu-ram.img ===')
    adt_path = STAGE2 / 'piano-26c62-stage2-12g.adt'
    env_adt = dict(os.environ, UNIXNU_RESEARCH=str(R), PYTHONDONTWRITEBYTECODE='1')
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

    gpu_desktop_args = (
        '-v sheng-smp=1 droidvm-timebase-hz=24000000 arm64_maxoffset=0x7FFFFE000000 '
        'vm_compressor=4 panic_on_crash_disabled=1 '
        'native-ufs-root=1 offline-apfs-load=1 data-persist=2 project-image=1 '
        'rootauth=0 acm_fastsim=1 mac-amfi-launch-permissive=1 '
        'sm8750-gpu=2 sm8750-gpu-user-vm=1 sm8750-gpu-mem=paged '
        'sm8750-gpu-mem-cap-mib=6144 sm8750-gpu-mem-ws-reserve-mib=1536 '
        'sm8750-gpu-idle=2 sm8750-gpu-idle-ddr=8 '
        'piano-bootguard=0 sm8750-wifi=0 sm8750-llcc-early=0 memory-outside=0 '
        'stdio-log=apfs_boot_util'
    )
    assert len(gpu_desktop_args.encode('ascii')) < 1023

    with tempfile.TemporaryDirectory(dir=work_dir, prefix='.pack-gpu-') as td:
        work = Path(td)
        def write_stage(stage_dir, timeout_val):
            payloads = stage_dir / 'EFI/UniXNU/Payloads'
            payloads.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(kc_path, payloads / 'kernel.macho')
            shutil.copyfile(adt_path, payloads / 'kernel.macho.adt')
            shutil.copyfile(trust_path, payloads / 'kernel.macho.trustcache')
            shutil.copyfile(ramdisk_path, payloads / 'scratch-data.img')
            (stage_dir / 'EFI/UniXNU/unixnu.toml').write_text(
                '# Xiaomi Pad 8 Pro (piano, 12g) Stage 2+GPU native macOS 27.3 (26C62) Adreno 830 Metal desktop.\n'
                'version = 1\n'
                '[boot]\n'
                f'timeout = {timeout_val}\n'
                'default = "macos-gpu"\n'
                '[kits]\n'
                'autoload = false\n'
                '[[entry]]\n'
                'id = "macos-gpu"\n'
                'title = "macOS 27.3 (26C62) Adreno 830 Metal Desktop"\n'
                'type = "xnu"\n'
                'path = "Payloads/kernel.macho"\n'
                'initrd = "Payloads/scratch-data.img"\n'
                f'args = "{gpu_desktop_args}"\n'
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
        fat_img = work / 'payload-gpu.img'
        write_volume(ram_stage, fat_img, 'PIANOESP', size_mib)

        cfg = load_toml(MU / 'Resources/Configs/piano.toml')
        base, size = cfg['uefi_fd']['base'], cfg['uefi_fd']['size']
        fw = FD.read_bytes()
        shim = bytearray(compile_shim(SHIM_TREE, base, size, cfg['boot_shim']['requires_kernel_header'], work))
        struct.pack_into('<QQQ', shim, 8, 0, -(-(len(shim) + size) // 0x1000) * 0x1000, 0xa)
        kernel_field = work / 'gpu.kernel'
        kernel_field.write_bytes(bytes(shim) + fw + DTB.read_bytes())

        out_img = work_dir / 'boot-piano-macos-26c62-stage2-gpu-ram.img'
        subprocess.run([sys.executable, str(MKBOOTIMG), *V2_FLAGS,
                        '--kernel', str(kernel_field), '--ramdisk', str(fat_img),
                        '--dtb', str(DTB), '--output', str(out_img)], check=True)

        # Verify against reference v2 boot image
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

        # Export to Windows out/
        shutil.copyfile(out_img, WIN_OUT / out_img.name)
        esp_out = WIN_OUT / 'stage2-macos-esp-gpu'
        if esp_out.exists():
            shutil.rmtree(esp_out)
        write_stage(esp_out, timeout_val=3)
        print(f'EXPORTED: {WIN_OUT / out_img.name} ({out_img.stat().st_size} bytes = {out_img.stat().st_size/(1<<20):.2f} MiB, sha256={sha256(out_img)})')
        print(f'EXPORTED ESP TREE: {esp_out}')


def main():
    GPU_WORK.mkdir(parents=True, exist_ok=True)
    kc_path = link_stage2_gpu_kc(GPU_WORK)
    ramdisk_path, trust_path = build_gpu_project_and_trust(GPU_WORK)
    pack_gpu_boot_image(GPU_WORK, kc_path, ramdisk_path, trust_path)
    print('=== ALL STAGE 2+GPU BUILD & VERIFICATION PASSED! ===')


if __name__ == '__main__':
    main()
