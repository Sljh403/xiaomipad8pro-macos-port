#!/usr/bin/env python3
"""Generate piano 12g Stage 2 ADT + non-destructive fastboot-boot UFS desktop image
+ MACOS_ESP payload tree + verified Android sparse store images (optional --make-sparse)."""
import argparse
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
ONEPLUS = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'onepluspad-2pro-macos'
PORT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-port'
STAGE2 = PORT / 'work/stage2'
OUT = PORT / 'work/out'

FD = D / 'out/fd/piano-uefi-A-bundled.fd'
DTB = PORT / 'work/inputs/piano-boot.dtb'
KC = OUT / 'kernelcollection-piano-stage1.bin'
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
    text = (D / 'configs/k273-adt.toml').read_text()
    chosen_needle = '["adt"."chosen"."string"]\n'
    assert chosen_needle in text
    text = text.replace(
        chosen_needle,
        chosen_needle
        + '"owner-preboot-uuid" = "0BAB6062-B9B4-4F63-BA6D-B774C1509568"\n'
        + '"boot-uuid" = "8748FE31-7E7F-4BFA-A7E2-7A4F5E14D0F6"\n',
        1,
    )
    defaults_needle = '["adt"."defaults"."u32"]\n'
    assert defaults_needle in text
    text = text.replace(defaults_needle, defaults_needle + '"no-effaceable-storage" = 1\n', 1)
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
    struct.pack_into('<QQQ', shim, 8, 0, -(-(len(shim) + size) // 0x1000) * 0x1000, 0xa)
    kernel = work / f'{name}.kernel'
    kernel.write_bytes(bytes(shim) + fw + DTB.read_bytes())
    return kernel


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

    assert kernel[56:60] == b'ARM\x64', 'missing ARM64 magic in BootShim'
    text_off, _, flags = struct.unpack_from('<QQQ', kernel, 8)
    assert text_off == 0 and flags == 0xa, f'unexpected BootShim header: text_off={text_off:#x} flags={flags:#x}'
    fd_len = FD.stat().st_size
    dtb_len = DTB.stat().st_size
    shim_len = len(kernel) - fd_len - dtb_len
    assert shim_len > 0 and shim_len % 4 == 0
    assert hashlib.sha256(kernel[shim_len:shim_len + fd_len]).hexdigest() == expected_fd_sha, 'FD hash mismatch'
    assert hashlib.sha256(kernel[shim_len + fd_len:]).hexdigest() == expected_dtb_sha, 'appended DTB hash mismatch'
    assert hashlib.sha256(dtb).hexdigest() == expected_dtb_sha, 'v2 DTB section hash mismatch'

    sha1 = hashlib.sha1()
    for blob in (kernel, ramdisk, b'', b'', dtb):
        sha1.update(blob)
        sha1.update(struct.pack('<I', len(blob)))
    assert h['id'][:20] == sha1.digest(), 'mkbootimg v2 id SHA-1 mismatch'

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
            subprocess.run(['mcopy', '-n', '-i', str(fat), line, str(outf)], check=True, env=env)
            rel = line.removeprefix('::/')
            found[rel] = hashlib.sha256(outf.read_bytes()).hexdigest()
            outf.unlink()
        for rel, want in expected_files.items():
            assert rel in found, f'{img_path.name}: missing {rel} in FAT32 ramdisk'
            if want is not None:
                assert found[rel] == want, f'{img_path.name}: {rel} sha256 mismatch'
    print(f'VERIFY PASS: {img_path.name} ({len(data)} bytes = {len(data)/(1<<20):.2f} MiB, files={sorted(found)})')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--make-sparse', action='store_true', help='Also generate Android sparse store images for fastboot flash macos')
    ap.add_argument('--sparse-dir', type=Path, default=STAGE2 / 'sparse')
    args = ap.parse_args()

    summary = json.loads((STAGE2 / 'stage2-disk-summary.json').read_text())
    sys_uuid = summary['system_volume_uuid']
    trust_path = Path(summary['files']['final_trustcache']['path'])
    ramdisk_path = Path(summary['files']['combined_ramdisk']['path'])
    disk_path = Path(summary['files']['disk_img'])
    part_bytes = summary['macos_partition_bytes']

    with zipfile.ZipFile(REF_BOOT_ZIP) as zf:
        with zf.open('boot/boot-ram-maintenance.img') as f:
            ref_hdr = f.read(4096)

    fd_sha = sha256(FD)
    dtb_sha = sha256(DTB)
    kc_sha = sha256(KC)
    trust_sha = sha256(trust_path)
    ramdisk_sha = sha256(ramdisk_path)

    print('=== 1. Generating piano 12g Stage 2 ADT (with PackedRAMDisk, TrustCache, System UUID) ===')
    adt_path = STAGE2 / 'piano-26c62-stage2-12g.adt'
    with tempfile.TemporaryDirectory(dir=STAGE2, prefix='.pack-s2-') as td:
        work = Path(td)
        ident = work / 'piano-stage2-identity.toml'
        build_identity_toml(ident)
        env = dict(os.environ, UNIXNU_RESEARCH=str(R), PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([
            sys.executable, str(D / 'tooling/adt/make-piano-adt.py'),
            str(adt_path),
            '--ram', '12g',
            '--identity', str(ident),
            '--unique-chip-id', os.environ.get('DEVICE_CHIP_ID', '00000000<DEVICE_SERIAL>'),
            '--hw-serial', os.environ.get('DEVICE_SERIAL', '<DEVICE_SERIAL>'),
            '--vmm-present', '0',
            '--root-volume-uuid', sys_uuid,
            '--data',
            '--trust',
            '--no-wifi-address',
            '--no-bt-address',
            '--clock-floor', str(int(time.time())),
        ], check=True, env=env)

        print('=== 2. Validating Stage 2 ADT RAM profile and window ===')
        subprocess.run([sys.executable, str(D / 'tooling/adt/ram_profiles.py'),
                        '--adt', str(adt_path)], check=True, env=env)
        subprocess.run([sys.executable, str(D / 'tooling/adt/check-ram-window.py'),
                        '--adt', str(adt_path), '--kc', str(KC), '--fd', str(FD),
                        '--unit-run-top', '0xb00000000'], check=True, env=env)

        adt_sha = sha256(adt_path)
        print(f'ADT ready: {adt_path} ({adt_path.stat().st_size} bytes, sha256={adt_sha})')

        print('=== 3. Staging EFI/UniXNU Stage 2 desktop payloads ===')
        desktop_args = (
            '-v sheng-smp=1 droidvm-timebase-hz=24000000 arm64_maxoffset=0x7FFFFE000000 '
            'vm_compressor=4 panic_on_crash_disabled=1 '
            'native-ufs-root=1 offline-apfs-load=1 data-persist=2 project-image=1 '
            'rootauth=0 acm_fastsim=1 mac-amfi-launch-permissive=1 '
            'native-gop-display-builtin=1 sm8750-llcc-early=0 memory-outside=0 '
            'stdio-log=apfs_boot_util'
        )
        diag_args = desktop_args + ' erhai-reset-after=240 erhai-reset-to=bootloader'
        assert len(diag_args.encode('ascii')) < 1023, f'boot-args too long: {len(diag_args)}'

        def write_stage(stage_dir, timeout_val):
            payloads = stage_dir / 'EFI/UniXNU/Payloads'
            payloads.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(KC, payloads / 'kernel.macho')
            shutil.copyfile(adt_path, payloads / 'kernel.macho.adt')
            shutil.copyfile(trust_path, payloads / 'kernel.macho.trustcache')
            shutil.copyfile(ramdisk_path, payloads / 'scratch-data.img')
            (stage_dir / 'EFI/UniXNU/unixnu.toml').write_text(
                '# Xiaomi Pad 8 Pro (piano, 12g) Stage 2 native macOS 27.3 (26C62) on UFS macos partition.\n'
                'version = 1\n'
                '[boot]\n'
                f'timeout = {timeout_val}\n'
                'default = "macos-desktop"\n'
                '[kits]\n'
                'autoload = false\n'
                '[[entry]]\n'
                'id = "macos-desktop"\n'
                'title = "macOS 27.3 (26C62) Desktop (UFS macos)"\n'
                'type = "xnu"\n'
                'path = "Payloads/kernel.macho"\n'
                'initrd = "Payloads/scratch-data.img"\n'
                f'args = "{desktop_args}"\n'
                '[[entry]]\n'
                'id = "macos-desktop-diag"\n'
                'title = "macOS 27.3 (26C62) Diagnostic (auto-reset 240s)"\n'
                'type = "xnu"\n'
                'path = "Payloads/kernel.macho"\n'
                'initrd = "Payloads/scratch-data.img"\n'
                f'args = "{diag_args}"\n'
                '[[entry]]\nid = "reset"\ntitle = "Restart"\ntype = "action"\naction = "reset"\n'
                '[[entry]]\nid = "shutdown"\ntitle = "Power off"\ntype = "action"\naction = "shutdown"\n'
            )

        ram_stage = work / 'ram-stage'
        write_stage(ram_stage, timeout_val=0)
        content_bytes = sum(p.stat().st_size for p in ram_stage.rglob('*') if p.is_file())
        size_mib = -(-int(content_bytes * 1.05) // (1 << 20)) + 4
        fat_img = work / 'payload-stage2.img'
        make_fat_payload(ram_stage, fat_img, 'PIANOESP', size_mib)

        kernel_field = build_kernel_field(work, 'stage2')
        ram_boot_img = STAGE2 / 'boot-piano-macos-26c62-stage2-ufs-ram.img'
        subprocess.run([sys.executable, str(MKBOOTIMG), *V2_FLAGS,
                        '--kernel', str(kernel_field), '--ramdisk', str(fat_img),
                        '--dtb', str(DTB), '--output', str(ram_boot_img)], check=True)

        print('=== 4. Full offline verification of Stage 2 RAM boot image ===')
        verify_v2_image(ram_boot_img, fd_sha, dtb_sha, {
            'EFI/UniXNU/unixnu.toml': None,
            'EFI/UniXNU/Payloads/kernel.macho': kc_sha,
            'EFI/UniXNU/Payloads/kernel.macho.adt': adt_sha,
            'EFI/UniXNU/Payloads/kernel.macho.trustcache': trust_sha,
            'EFI/UniXNU/Payloads/scratch-data.img': ramdisk_sha,
        }, ref_hdr)

        print('=== 5. Exporting Stage 2 RAM boot image + MACOS_ESP tree to Windows out/ ===')
        WIN_OUT.mkdir(parents=True, exist_ok=True)
        esp_out = WIN_OUT / 'stage2-macos-esp'
        if esp_out.exists():
            shutil.rmtree(esp_out)
        write_stage(esp_out, timeout_val=3)
        shutil.copyfile(ram_boot_img, WIN_OUT / ram_boot_img.name)
        shutil.copyfile(adt_path, WIN_OUT / adt_path.name)

    sparse_info = None
    if args.make_sparse:
        print('=== 6. Building two-phase Android sparse images for `macos` partition ===')
        sys.path.insert(0, str(ONEPLUS / 'image'))
        import system_disk
        args.sparse_dir.mkdir(parents=True, exist_ok=True)
        body_simg = args.sparse_dir / 'macos-store-body.simg'
        head_simg = args.sparse_dir / 'macos-store-head.simg'
        for p in (body_simg, head_simg):
            p.unlink(missing_ok=True)
        pages, present, meta_sha = system_disk.store_image(disk_path, body_simg, part_bytes)
        system_disk.store_header_image(head_simg, part_bytes, pages, present)
        sparse_info = {
            'body_simg': {'path': str(body_simg), 'bytes': body_simg.stat().st_size, 'gib': round(body_simg.stat().st_size / (1 << 30), 2)},
            'head_simg': {'path': str(head_simg), 'bytes': head_simg.stat().st_size, 'sha256': sha256(head_simg)},
            'pages': pages,
            'present_pages': present,
            'meta_sha256': meta_sha,
        }
        print('SPARSE OK:', json.dumps(sparse_info, indent=2))

    report = {
        'status': 'STAGE2_OFFLINE_VERIFIED',
        'device': f"piano ({os.environ.get('DEVICE_SERIAL', '<DEVICE_SERIAL>')}, 12g, 3200x2136)",
        'system_volume_uuid': sys_uuid,
        'fd': {'path': str(FD), 'sha256': fd_sha, 'patches': ['0001..0006', '0007-allow-project-ramdisk']},
        'ram_boot_image': {
            'path': str(WIN_OUT / ram_boot_img.name),
            'bytes': ram_boot_img.stat().st_size,
            'sha256': sha256(ram_boot_img),
        },
        'esp_dir': str(WIN_OUT / 'stage2-macos-esp'),
        'boot_args_desktop': desktop_args,
        'sparse_store': sparse_info,
    }
    (WIN_OUT / 'stage2-build-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print('ALL STAGE 2 PACKING DONE!')


if __name__ == '__main__':
    main()
