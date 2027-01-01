#!/usr/bin/env python3
"""Stage 2 macOS 27.3 (26C62) APFS system disk + Project image + TrustCache builder
for Xiaomi Pad 8 Pro (piano, 12g, 3200x2136, 45 GB budget = 1 GiB MACOS_ESP + 43 GiB macos).

Uses yzddmr6/onepluspad-2pro-macos prebuilt APFS host tools + KVM helper VM, while:
  - Keeping ONLY board-agnostic macOS boot scripts + piano 3200x2136 HiDPI display override
  - Omitting ALL OnePlus erhai vendor firmware / hardware daemons / Metal bundle
  - Setting Xiaomi Pad 8 Pro computer name & zh-Hans auto-login account (piano/piano)
  - Sizing the system disk to fit a 43 GiB (44,032 MiB) `macos` GPT partition (44,030 MiB logical disk)
"""
import hashlib
import json
import os
import plistlib
import shutil
import struct
import sys
import tempfile
import tomllib
from pathlib import Path

ONEPLUS = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'onepluspad-2pro-macos'
PIANO_PORT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-port'
APPLE_CACHE = PIANO_PORT / 'apple-cache/26C62'
PREBUILT_TOOLS = PIANO_PORT / 'work/prebuilt-host-tools'
GUEST_ROOT = PIANO_PORT / 'work/tools/guest-6.14.0-29-generic'
STAGE2_WORK = PIANO_PORT / 'work/stage2'

# Target GPT partition sizes (total = 45,056 MiB = 44.00 GiB):
#   MACOS_ESP :  1,024 MiB (1.00 GiB)
#   macos     : 44,032 MiB (43.00 GiB) -> store_pages = 44,030 MiB logical disk
MACOS_PART_MIB = 44032
MACOS_PART_BYTES = MACOS_PART_MIB << 20

# NativeGopDisplay vendor/product IDs (matching board.toml DisplayVendorID-610 / DisplayProductID-8750)
PIANO_WIDTH = 3200
PIANO_HEIGHT = 2136
DISPLAY_VENDOR_ID = 0x610
DISPLAY_PRODUCT_ID = 0x8750
HIDPI_SCALES = [150, 175, 200, 225, 250]

DEFAULT_USER = 'piano'
DEFAULT_PASSWORD = 'piano'

os.environ['APFS_PREBUILT_DIR'] = str(PREBUILT_TOOLS)
os.environ['APFS_GUEST_ROOT'] = str(GUEST_ROOT)
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

sys.path.insert(0, str(ONEPLUS / 'image'))
import apfs_vm
import build_volumes
import packed_ramdisk
import system_disk
import trust_gate

# Relax system_disk.geometry() minimum from 64 GiB to 32 GiB for our 45 GB triple-boot budget.
_orig_geometry = system_disk.geometry
def piano_geometry(logical):
    if logical % system_disk.MIB or logical < 32 * 1024 * system_disk.MIB:
        raise ValueError(f'the system disk must be whole MiB and at least 32 GiB (got {logical})')
    isc = (system_disk.MIB, system_disk.ISC_BYTES)
    main = (system_disk.MIB + system_disk.ISC_BYTES, logical - system_disk.MIB - system_disk.ISC_BYTES - system_disk.MIB)
    return isc, main

system_disk.geometry = piano_geometry


def sha256_file(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def make_piano_display_override(staging):
    modes = [
        struct.pack(
            '>II',
            2 * ((PIANO_WIDTH * 100 + pct // 2) // pct),
            2 * ((PIANO_HEIGHT * 100 + pct // 2) // pct),
        )
        for pct in HIDPI_SCALES
    ]
    out = staging / 'piano-display-override.plist'
    out.write_bytes(plistlib.dumps({
        'DisplayVendorID': DISPLAY_VENDOR_ID,
        'DisplayProductID': DISPLAY_PRODUCT_ID,
        'IOGFlags': 4,
        'scale-resolutions': modes,
    }))
    target = (f'opt/erhai/share/Displays/Contents/Resources/Overrides/'
              f'DisplayVendorID-{DISPLAY_VENDOR_ID:x}/DisplayProductID-{DISPLAY_PRODUCT_ID:x}')
    return out, target


def make_piano_persist_script(staging):
    """Adapt image/erhai-persist.sh to name the machine Xiaomi Pad 8 Pro (v0.16.0+ reads product-name from ADT)."""
    src = (ONEPLUS / 'image/erhai-persist.sh').read_text()
    adapted = src.replace('OnePlus Pad 2 Pro', 'Xiaomi Pad 8 Pro').replace('OnePlus-Pad-2-Pro', 'Xiaomi-Pad-8-Pro')
    assert 'OnePlus' not in adapted, 'Unexpected OnePlus reference left in erhai-persist.sh'
    assert ('Xiaomi Pad 8 Pro' in adapted) or ('"product-name"' in adapted), 'Neither Xiaomi product name nor dynamic ADT product-name found'
    out = staging / 'piano-persist.sh'
    out.write_text(adapted)
    out.chmod(0o755)
    return out


def make_piano_recipe(staging):
    """Build a clean piano-only Stage 2 recipe (ZERO OnePlus hardware firmware/daemons)."""
    disp_src, disp_target = make_piano_display_override(staging)
    persist_src = make_piano_persist_script(staging)
    relocated_list = staging / 'relocated-list'
    relocated_list.write_text('Library/Displays\topt/erhai/share/Displays\n')

    files = [
        # Project volume (mounted read-only over Data / System by XNU project-image=1)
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
        dict(source=str(ONEPLUS / 'image/bringup/erhai-state.sh'),
             path='opt/erhai/libexec/erhai-state.sh', volume='Project', mode=0o755),
        dict(source=str(disp_src),
             path=disp_target, volume='Project', mode=0o644),
        dict(source=str(relocated_list),
             path='opt/erhai/share/relocated', volume='Project', mode=0o644),

        # Data volume (writable seed additions)
        dict(source=str(ONEPLUS / 'image/desktop-rc.sh'),
             path='private/etc/rc.server', volume='Data', mode=0o755),
        dict(path='Library/Displays', link='/opt/erhai/share/Displays', volume='Data'),
    ]

    project_mounts = [
        'System/Library/LaunchDaemons',
        'opt/erhai',
    ]

    settings = {
        'user': DEFAULT_USER,
        'password': DEFAULT_PASSWORD,
        'auto_login': True,
        'skip_setup': True,
        'accessibility_keyboard': True,
        'language': 'zh-Hans',
        'locale': 'zh_CN',
        'reduce_transparency': False,
        'reduce_motion': False,
    }

    recipe = {
        'base': staging,
        'project_mounts': project_mounts,
        'settings': settings,
        'file': files,
    }
    return recipe


def main():
    STAGE2_WORK.mkdir(parents=True, exist_ok=True)
    vol_work = STAGE2_WORK / 'volumes'
    vol_work.mkdir(parents=True, exist_ok=True)

    # Calculate exact logical disk size fitting the 43 GiB (44,032 MiB) macos partition
    logical_pages = system_disk.store_pages(MACOS_PART_BYTES)
    logical_bytes = logical_pages * system_disk.PAGE
    logical_mib = logical_bytes >> 20
    print(f'=== Piano Stage 2 Disk Plan ===')
    print(f'macos partition : {MACOS_PART_MIB} MiB ({MACOS_PART_BYTES} bytes, {MACOS_PART_BYTES // 4096} 4K sectors)')
    print(f'logical disk    : {logical_mib} MiB ({logical_bytes} bytes, {logical_pages} 4K pages)')

    # Verify Apple 26C62 member files exist (pinned locally so upstream pins/apple.lock.toml bumps e.g. 26C91 do not break 26C62 rebuilds)
    LOCAL_26C62 = {
        'OS': '141-78788-086.dmg',
        'Cryptex1,SystemOS': '141-78703-088.dmg',
        'Cryptex1,AppOS': '141-78526-089.dmg',
    }
    def image(comp):
        p = APPLE_CACHE / LOCAL_26C62[comp]
        if not p.is_file():
            raise FileNotFoundError(f'Missing Apple 26C62 member for {comp}: {p}')
        return p

    for c in ('OS', 'Cryptex1,SystemOS', 'Cryptex1,AppOS'):
        p = image(c)
        print(f'Input {c:18s}: {p.name} ({p.stat().st_size / (1<<30):.2f} GiB)')

    tools = apfs_vm.Tools(vol_work)
    print(f'Guest kernel    : {tools.kernel()}')
    print(f'APFS module     : {tools.module()}')
    print(f'mkapfs / apfsck : {tools.mkapfs()} / {tools.apfsck()}')

    staging = STAGE2_WORK / 'recipe-staging'
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    recipe = make_piano_recipe(staging)

    # Step 1: Build system disk (disk.img + scratch-disk.img + disk.json)
    disk_path = vol_work / 'disk.img'
    seed_path = vol_work / 'scratch-disk.img'
    layout_path = vol_work / 'disk.json'

    if disk_path.is_file() and seed_path.is_file() and layout_path.is_file() and disk_path.stat().st_size == logical_bytes:
        print('=== Step 1: Reusing existing verified disk.img ===')
        layout = json.loads(layout_path.read_text())
    else:
        print('=== Step 1: Building 43 GiB APFS system disk (OS + Cryptexes + Data + Preboot + VM + apfsck) ===')
        with tempfile.TemporaryDirectory(dir=vol_work, prefix='.disk-') as td:
            tmp = Path(td)
            tmp_disk = tmp / 'disk.img'
            layout = build_volumes.system(tools, tmp_disk, logical_bytes, image, recipe, in_system=False, tmp=tmp)
            (tmp / 'disk.json').write_text(json.dumps(layout, indent=2) + '\n')
            system_disk.empty_seed(tmp / 'scratch-disk.img', logical_bytes)
            for name in ('disk.img', 'scratch-disk.img', 'disk.json'):
                (tmp / name).chmod(0o600)
                (tmp / name).replace(vol_work / name)

    # Step 2: Build Project volume (project.img + scratch-project.img)
    proj_img = vol_work / 'project.img'
    proj_packed = vol_work / 'scratch-project.img'
    print('=== Step 2: Building piano-only Project volume (3200x2136 HiDPI + boot scripts) ===')
    with tempfile.TemporaryDirectory(dir=vol_work, prefix='.proj-') as td:
        tmp = Path(td)
        p_raw = tmp / 'project.img'
        p_mib = build_volumes.project_size_mib(recipe)
        build_volumes.empty(p_raw, p_mib << 20)
        apfs_vm.run([tools.mkapfs(), '-L', 'Project', '-u', build_volumes.UUID['Project'], p_raw])
        build_volumes.project(tools, p_raw, tmp, recipe)
        p_pack = tmp / 'scratch-project.img'
        print('Packed Project:', packed_ramdisk.pack(p_raw, p_pack))
        p_raw.chmod(0o600)
        p_pack.chmod(0o600)
        p_raw.replace(proj_img)
        p_pack.replace(proj_packed)

    # Step 3: Build Apple base trustcache & scan entire disk.img + scratch-project.img for final trustcache
    apple_tc = vol_work / 'apple.trustcache'
    if not apple_tc.is_file():
        shutil.copyfile(PIANO_PORT / 'work/out/apple-26c62.trustcache', apple_tc)

    print('=== Step 3: Scanning final APFS disk + Project image with macho-inventory ===')
    scanner = trust_gate.prepare_scanner(vol_work)
    inventory = trust_gate.scan(disk_path, seed_path, vol_work, scanner, project_image=proj_packed, tools=tools)
    final_tc = vol_work / 'piano-stage2.trustcache'
    final_tc.write_bytes(trust_gate.make_trust(inventory['records'], apple_tc.read_bytes()))
    print(f'Wrote final trustcache: {final_tc} ({final_tc.stat().st_size} bytes, sha256={sha256_file(final_tc)})')

    # Step 4: Measure exact non-zero data footprint in disk.img
    data_bytes = 0
    extents = 0
    with disk_path.open('rb') as f:
        for start, end in packed_ramdisk.data_ranges(f, logical_bytes):
            data_bytes += (end - start)
            extents += 1

    # Also build combined PackedRAMDisk (scratch-disk.img + scratch-project.img)
    combined_ramdisk = vol_work / 'scratch-data-and-project.img'
    combined_ramdisk.write_bytes(seed_path.read_bytes() + proj_packed.read_bytes())

    system_vol = next(v for v in layout['main']['volumes'] if v['role'] == 1)
    summary = {
        'status': 'STAGE2_DISK_BUILT_AND_VERIFIED',
        'device': 'piano (Xiaomi Pad 8 Pro, 12g, 3200x2136)',
        'macos_partition_mib': MACOS_PART_MIB,
        'macos_partition_bytes': MACOS_PART_BYTES,
        'logical_disk_mib': logical_mib,
        'logical_disk_bytes': logical_bytes,
        'logical_pages': logical_pages,
        'disk_allocated_bytes': data_bytes,
        'disk_allocated_gib': round(data_bytes / (1 << 30), 2),
        'disk_extents': extents,
        'system_volume_uuid': system_vol['uuid'],
        'data_volume_uuid': build_volumes.UUID['Data'],
        'preboot_volume_uuid': build_volumes.UUID['Preboot'],
        'project_volume_uuid': build_volumes.UUID['Project'],
        'default_account': {'user': DEFAULT_USER, 'password': DEFAULT_PASSWORD, 'auto_login': True, 'language': 'zh-Hans'},
        'files': {
            'disk_img': str(disk_path),
            'scratch_disk_img': {'path': str(seed_path), 'bytes': seed_path.stat().st_size, 'sha256': sha256_file(seed_path)},
            'scratch_project_img': {'path': str(proj_packed), 'bytes': proj_packed.stat().st_size, 'sha256': sha256_file(proj_packed)},
            'combined_ramdisk': {'path': str(combined_ramdisk), 'bytes': combined_ramdisk.stat().st_size, 'sha256': sha256_file(combined_ramdisk)},
            'final_trustcache': {'path': str(final_tc), 'bytes': final_tc.stat().st_size, 'sha256': sha256_file(final_tc)},
        },
        'layout': layout,
    }
    (STAGE2_WORK / 'stage2-disk-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print('=== STAGE 2 DISK BUILD COMPLETE ===')
    print(json.dumps({k: v for k, v in summary.items() if k != 'layout'}, indent=2))


if __name__ == '__main__':
    main()
