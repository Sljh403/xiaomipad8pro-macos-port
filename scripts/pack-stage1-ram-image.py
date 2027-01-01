#!/usr/bin/env python3
"""Generate piano 12g ADT for macOS 27.3 (26C62) and pack verified non-destructive
fastboot-boot Android v2 RAM images (boot-piano-uefi-ram.img & boot-piano-macos-26c62-stage1-ram.img)."""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

D = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'UniXNU-xiaomipad8pro'
R = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-research'
PORT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-port'
OUT = PORT / 'work/out'

FD = D / 'out/fd/piano-uefi-A-bundled.fd'
DTB = PORT / 'work/inputs/piano-boot.dtb'
KC = OUT / 'kernelcollection-piano-stage1.bin'
TRUST = OUT / 'apple-26c62.trustcache'
MKBOOTIMG = R / 'Mu-Silicium-piano/Resources/Scripts/mkbootimg.py'
SHIM_TREE = R / 'uefi-sheng'
MU = R / 'Mu-Silicium-piano'
REF_BOOT_ZIP = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'piano-v110/piano-ubuntu-v1.1.0-boot.zip'
WIN_OUT = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'out'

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

sys.path.insert(0, str(R / 'UniXNU/scripts'))
from unixnu.bootimg import compile_shim
from unixnu.config import load_toml
from unixnu.payload import write_volume


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def build_identity_toml(dst):
    """Start from piano's configs/k273-adt.toml and add the 4 macOS 27.3 26C62 keys
    expected by yzddmr6's 26C62 kernel."""
    text = (D / 'configs/k273-adt.toml').read_text()
    # Add owner-preboot-uuid and boot-uuid under [adt.chosen.string]
    chosen_needle = '["adt"."chosen"."string"]\n'
    assert chosen_needle in text
    text = text.replace(
        chosen_needle,
        chosen_needle
        + '"owner-preboot-uuid" = "0BAB6062-B9B4-4F63-BA6D-B774C1509568"\n'
        + '"boot-uuid" = "8748FE31-7E7F-4BFA-A7E2-7A4F5E14D0F6"\n',
        1,
    )
    # Add no-effaceable-storage = 1 under [adt.defaults.u32]
    defaults_needle = '["adt"."defaults"."u32"]\n'
    assert defaults_needle in text
    text = text.replace(defaults_needle, defaults_needle + '"no-effaceable-storage" = 1\n', 1)
    # Add udid-version = 2 under [adt.product.u32]
    prod_needle = '["adt"."product"."u32"]\n'
    assert prod_needle in text
    text = text.replace(prod_needle, prod_needle + '"udid-version" = 2\n', 1)
    dst.write_text(text)


def make_fat_payload(stage, image, label, size_mib):
    os.environ['SOURCE_DATE_EPOCH'] = str(EPOCH)
    for p in [stage, *stage.rglob('*')]:
        os.utime(p, (EPOCH, EPOCH))
    write_volume(stage, image, label, size_mib)


def build_kernel_field(work, name):
    cfg = load_toml(MU / 'Resources/Configs/piano.toml')
    base, size = cfg['uefi_fd']['base'], cfg['uefi_fd']['size']
    fw = FD.read_bytes()
    assert len(fw) == size, f'FD size {len(fw):#x} != {size:#x}'
    shim = bytearray(compile_shim(SHIM_TREE, base, size, cfg['boot_shim']['requires_kernel_header'], work))
    # Piano ABL Linux Image header rewrite (build-ram-images.py line 629)
    struct.pack_into('<QQQ', shim, 8, 0, -(-(len(shim) + size) // 0x1000) * 0x1000, 0xa)
    kernel = work / f'{name}.kernel'
    kernel.write_bytes(bytes(shim) + fw + DTB.read_bytes())
    return kernel, {'shim_bytes': len(shim), 'fd_base': hex(base), 'fd_size': hex(size)}


def verify_v2_image(img_path, expected_fd_sha, expected_dtb_sha, expected_files, ref_hdr_bytes):
    data = img_path.read_bytes()
    assert len(data) <= IMAGE_MAX_BYTES, f'{img_path.name}: {len(data)} > {IMAGE_MAX_BYTES}'
    HEADER = struct.Struct('<8s10I16s512s32s1024sIQII Q')
    FIELDS = ('magic', 'kernel_size', 'kernel_addr', 'ramdisk_size', 'ramdisk_addr', 'second_size', 'second_addr',
              'tags_addr', 'page_size', 'header_version', 'os_version', 'name', 'cmdline', 'id', 'extra_cmdline',
              'recovery_dtbo_size', 'recovery_dtbo_offset', 'header_size', 'dtb_size', 'dtb_addr')
    SAME = ('magic', 'kernel_addr', 'ramdisk_addr', 'second_size', 'second_addr', 'tags_addr', 'page_size',
            'header_version', 'os_version', 'name', 'recovery_dtbo_size', 'recovery_dtbo_offset', 'header_size',
            'dtb_addr')
    h = dict(zip(FIELDS, HEADER.unpack_from(data, 0)))
    ref = dict(zip(FIELDS, HEADER.unpack_from(ref_hdr_bytes, 0)))
    for f in SAME:
        assert h[f] == ref[f], f'{img_path.name}: header {f} {h[f]!r} != ref {ref[f]!r}'

    page = h['page_size']
    pages = lambda n: -(-n // page) * page
    off = page
    kernel = data[off:off + h['kernel_size']]; off += pages(h['kernel_size'])
    ramdisk = data[off:off + h['ramdisk_size']]; off += pages(h['ramdisk_size'])
    dtb = data[off:off + h['dtb_size']]; off += pages(h['dtb_size'])
    assert off == len(data), f'trailing bytes: {off} != {len(data)}'

    # Verify BootShim header + FD + appended DTB
    assert kernel[56:60] == b'ARM\x64', 'missing ARM64 magic in BootShim'
    text_off, img_sz, flags = struct.unpack_from('<QQQ', kernel, 8)
    assert text_off == 0 and flags == 0xa, f'unexpected BootShim header: text_off={text_off:#x} flags={flags:#x}'
    fd_len = FD.stat().st_size
    dtb_len = DTB.stat().st_size
    shim_len = len(kernel) - fd_len - dtb_len
    assert shim_len > 0 and shim_len % 4 == 0
    assert hashlib.sha256(kernel[shim_len:shim_len + fd_len]).hexdigest() == expected_fd_sha, 'FD hash mismatch'
    assert hashlib.sha256(kernel[shim_len + fd_len:]).hexdigest() == expected_dtb_sha, 'appended DTB hash mismatch'
    assert hashlib.sha256(dtb).hexdigest() == expected_dtb_sha, 'v2 DTB section hash mismatch'

    # Verify mkbootimg v2 SHA-1 id
    sha1 = hashlib.sha1()
    for blob in (kernel, ramdisk, b'', b'', dtb):
        sha1.update(blob)
        sha1.update(struct.pack('<I', len(blob)))
    assert h['id'][:20] == sha1.digest(), 'mkbootimg v2 id SHA-1 mismatch'

    # Verify FAT32 ramdisk contents via mdir / mcopy
    env = dict(os.environ, MTOOLS_SKIP_CHECK='1', TZ='UTC')
    with tempfile.TemporaryDirectory() as tmp:
        fat = Path(tmp) / 'fat.img'
        fat.write_bytes(ramdisk)
        listing = subprocess.check_output(['mdir', '-/', '-b', '-i', str(fat), '::'], text=True, env=env)
        found = {}
        for line in sorted(listing.splitlines()):
            if line.endswith('/'):
                continue
            outf = Path(tmp) / 'f'
            subprocess.run(['mcopy', '-n', '-o', '-i', str(fat), line, str(outf)], check=True, env=env)
            rel = line.removeprefix('::').lstrip('/')
            found[rel] = (outf.stat().st_size, sha256(outf))
            if rel.endswith('.toml'):
                print(f'  [{img_path.name}] {rel}:\n' + '\n'.join('    ' + l for l in outf.read_text().splitlines()))
        for rel, want_sha in expected_files.items():
            assert rel in found, f'{img_path.name}: missing {rel} in FAT payload'
            if want_sha is not None:
                assert found[rel][1] == want_sha, f'{img_path.name}: {rel} SHA-256 mismatch'
    print(f'  PASS  {img_path.name}: {len(data)} bytes ({len(data)/(1<<20):.2f} MiB), sha256 {sha256(img_path)}')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    identity_toml = OUT / 'piano-26c62-identity.toml'
    build_identity_toml(identity_toml)

    adt_path = OUT / 'piano-26c62-12g.adt'
    env = dict(os.environ, UNIXNU_RESEARCH=str(R))
    utc = int(time.time())
    print('=== 1. Generating piano 12g ADT for macOS 27.3 (26C62) ===')
    subprocess.run([
        sys.executable, str(D / 'tooling/adt/make-piano-adt.py'),
        str(adt_path),
        '--ram', '12g',
        '--identity', str(identity_toml),
        '--unique-chip-id', os.environ.get('DEVICE_CHIP_ID', '00000000<DEVICE_SERIAL>'),
        '--hw-serial', os.environ.get('DEVICE_SERIAL', '<DEVICE_SERIAL>'),
        '--vmm-present', '0',
        '--trust',
        '--no-wifi-address',
        '--no-bt-address',
        '--clock-floor', str(utc),
    ], check=True, env=env)

    print('=== 2. Cross-checking 12g ADT against measured DDR top 0xb00000000 ===')
    subprocess.run([sys.executable, str(D / 'tooling/adt/ram_profiles.py'), '--adt', str(adt_path)], check=True, env=env)
    subprocess.run([sys.executable, str(D / 'tooling/adt/check-ram-window.py'),
                    '--adt', str(adt_path), '--kc', str(KC), '--fd', str(FD), '--unit-run-top', '0xb00000000'], check=True, env=env)

    with zipfile.ZipFile(REF_BOOT_ZIP) as z:
        with z.open('boot/boot-ram-maintenance.img') as f:
            ref_hdr = f.read(4096)

    fd_sha = sha256(FD)
    dtb_sha = sha256(DTB)
    kc_sha = sha256(KC)
    adt_sha = sha256(adt_path)
    trust_sha = sha256(TRUST)

    with tempfile.TemporaryDirectory(prefix='piano-stage1-pack-') as tmp:
        work = Path(tmp)

        print('=== 3. Packing boot-piano-uefi-ram.img (pure UEFI menu sanity test) ===')
        uefi_stage = work / 'uefi-stage'
        (uefi_stage / 'EFI/UniXNU').mkdir(parents=True)
        (uefi_stage / 'EFI/UniXNU/unixnu.toml').write_text(
            '# Pure piano UEFI RAM sanity image. Auto-restarts after 60 s if untouched.\n'
            'version = 1\n[boot]\ntimeout = 60\ndefault = "reset"\n[kits]\nautoload = false\n'
            '[[entry]]\nid = "reset"\ntitle = "Restart"\ntype = "action"\naction = "reset"\n'
            '[[entry]]\nid = "shutdown"\ntitle = "Power off"\ntype = "action"\naction = "shutdown"\n'
            '[[entry]]\nid = "tools"\ntitle = "Tools"\ntype = "action"\naction = "tools"\n'
        )
        uefi_ramdisk = work / 'payload-uefi.img'
        make_fat_payload(uefi_stage, uefi_ramdisk, 'PIANOUEFI', 8)
        k_uefi, k_info = build_kernel_field(work, 'uefi')
        uefi_img = OUT / 'boot-piano-uefi-ram.img'
        subprocess.run([sys.executable, str(MKBOOTIMG), *V2_FLAGS,
                        '--kernel', str(k_uefi), '--ramdisk', str(uefi_ramdisk),
                        '--dtb', str(DTB), '--output', str(uefi_img)], check=True)

        print('=== 4. Packing boot-piano-macos-26c62-stage1-ram.img (Stage 1 non-destructive XNU 27.3 RAM test) ===')
        mac_stage = work / 'macos-stage'
        payloads = mac_stage / 'EFI/UniXNU/Payloads'
        payloads.mkdir(parents=True)
        shutil.copyfile(KC, payloads / 'kernel.macho')
        shutil.copyfile(adt_path, payloads / 'kernel.macho.adt')
        shutil.copyfile(TRUST, payloads / 'kernel.macho.trustcache')

        # Strictly non-destructive Stage 1 verbose console args:
        # - data-persist=0 & no native-ufs-root=1: zero UFS reads/writes
        # - sm8750-llcc-early=0 memory-outside=0: skip erhai-specific LLCC/outside memory probing
        # - erhai-reset-after=90 erhai-reset-to=bootloader: SM8750 Gunyah WDT + PSCI reset back to ABL fastboot
        # - sheng-smp=1: 8-CPU SMP (piano 1-CPU panicked in recount_switch_thread)
        base_args = (
            '-v debug=0x14e kt_fixed_zones=120 -no_slto_panic tlto_us=0 '
            'droidvm-timebase-hz=24000000 arm64_maxoffset=0x7FFFFE000000 '
            'mac-amfi-launch-permissive=1 rootauth=0 acm_fastsim=1 '
            'data-persist=0 sm8750-llcc-early=0 memory-outside=0 '
            'erhai-reset-after=90 erhai-reset-to=bootloader'
        )
        args_8cpu = base_args + ' sheng-smp=1'
        args_1cpu = base_args + ' cpus=1'
        assert len(args_8cpu.encode('ascii')) < 1023
        (mac_stage / 'EFI/UniXNU/unixnu.toml').write_text(
            '# Stage 1 non-destructive macOS 27.3 (26C62) RAM boot test for Xiaomi Pad 8 Pro (piano, 12g).\n'
            '# Zero disk writes; auto-resets to ABL fastboot after 90 s (or hold Power + Vol Down 15 s).\n'
            'version = 1\n'
            '[boot]\n'
            'timeout = 0\n'
            'default = "macos-8cpu"\n'
            '[kits]\n'
            'autoload = false\n'
            '[[entry]]\n'
            'id = "macos-8cpu"\n'
            'title = "macOS 27.3 (26C62) Stage 1 RAM Test (8 CPUs)"\n'
            'type = "xnu"\n'
            'path = "Payloads/kernel.macho"\n'
            f'args = "{args_8cpu}"\n'
            '[[entry]]\n'
            'id = "macos-1cpu"\n'
            'title = "macOS 27.3 (26C62) Stage 1 RAM Test (1 CPU)"\n'
            'type = "xnu"\n'
            'path = "Payloads/kernel.macho"\n'
            f'args = "{args_1cpu}"\n'
            '[[entry]]\nid = "reset"\ntitle = "Restart"\ntype = "action"\naction = "reset"\n'
            '[[entry]]\nid = "shutdown"\ntitle = "Power off"\ntype = "action"\naction = "shutdown"\n'
        )
        content_bytes = sum(p.stat().st_size for p in mac_stage.rglob('*') if p.is_file())
        size_mib = -(-int(content_bytes * 1.05) // (1 << 20)) + 4
        mac_ramdisk = work / 'payload-macos.img'
        make_fat_payload(mac_stage, mac_ramdisk, 'PIANOESP', size_mib)
        k_mac, _ = build_kernel_field(work, 'macos')
        mac_img = OUT / 'boot-piano-macos-26c62-stage1-ram.img'
        subprocess.run([sys.executable, str(MKBOOTIMG), *V2_FLAGS,
                        '--kernel', str(k_mac), '--ramdisk', str(mac_ramdisk),
                        '--dtb', str(DTB), '--output', str(mac_img)], check=True)

    print('=== 5. Full offline verification against reference piano v2 boot image ===')
    verify_v2_image(uefi_img, fd_sha, dtb_sha, {'EFI/UniXNU/unixnu.toml': None}, ref_hdr)
    verify_v2_image(mac_img, fd_sha, dtb_sha, {
        'EFI/UniXNU/unixnu.toml': None,
        'EFI/UniXNU/Payloads/kernel.macho': kc_sha,
        'EFI/UniXNU/Payloads/kernel.macho.adt': adt_sha,
        'EFI/UniXNU/Payloads/kernel.macho.trustcache': trust_sha,
    }, ref_hdr)

    print('=== 6. Exporting verified images to Windows out/ ===')
    WIN_OUT.mkdir(parents=True, exist_ok=True)
    for src in (uefi_img, mac_img, adt_path):
        shutil.copyfile(src, WIN_OUT / src.name)
    sums = []
    for name in (uefi_img.name, mac_img.name, adt_path.name):
        sums.append(f'{sha256(WIN_OUT / name)}  {name}')
    (WIN_OUT / 'SHA256SUMS.txt').write_text('\n'.join(sums) + '\n')
    report = {
        'status': 'OFFLINE_VERIFIED_READY_FOR_FASTBOOT_BOOT',
        'scope': '100% non-destructive fastboot boot only (NEVER fastboot flash)',
        'device': {'codename': 'piano', 'serial': os.environ.get('DEVICE_SERIAL', '<DEVICE_SERIAL>'), 'ram_profile': '12g', 'ddr_run_top': '0xb00000000'},
        'kernel_source': 'yzddmr6/onepluspad-2pro-macos v0.14.1 (SM8750 4K arm64e XNU 27.3 26C62)',
        'native_kexts_stage1_safe': ['ARMPlatformStandIn', 'NativeUfs (inert)', 'NativeRamBlock', 'NativeGopDisplay', 'SoftwareAES'],
        'fd': {'path': str(FD), 'sha256': fd_sha, 'darwinboot_26c62_cpusubtype_patch': True},
        'dtb': {'path': str(DTB), 'sha256': dtb_sha},
        'kc': {'bytes': KC.stat().st_size, 'sha256': kc_sha},
        'adt': {'bytes': adt_path.stat().st_size, 'sha256': adt_sha},
        'trustcache': {'bytes': TRUST.stat().st_size, 'sha256': trust_sha},
        'images': {
            uefi_img.name: {'bytes': uefi_img.stat().st_size, 'sha256': sha256(uefi_img)},
            mac_img.name: {'bytes': mac_img.stat().st_size, 'sha256': sha256(mac_img)},
        },
    }
    (WIN_OUT / 'stage1-build-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print('ALL DONE ->', WIN_OUT)


if __name__ == '__main__':
    main()
