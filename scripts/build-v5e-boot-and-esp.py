#!/usr/bin/env python3
"""Build tiny UEFI-only v5e boot images (v4 + v2) and verified 1 GiB 4K-sector FAT32 ESP image (+ Android sparse image)
for Xiaomi Pad 8 Pro (piano, 12g, MACOS_ESP p38 LBA 52633344..52895487).

Extracts ALL 8 payloads directly from the real-hardware-verified golden v5e RAM boot backup
(boot-piano-macos-26c62-full-v5e-backup.img, sha256=225af849...) so v5f WIP artifacts stay preserved
and cannot leak into v5e. Offline build & verification only 鈥?touches NO device or older backups.
"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

D = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'UniXNU-xiaomipad8pro'
R = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-research'
PORT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-port'
WIN_OUT = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'out'
V5E_RAM_IMG = WIN_OUT / 'boot-piano-macos-26c62-full-v5e-backup.img'
WANT_V5E_RAM_SHA = '225af849373716b1b2fcab8774a7281bb7b0bf1bf916c4ef6f5e0df40df69421'
OUT_DIR = WIN_OUT / 'v5e-persistent'
WORK_DIR = PORT / 'work/v5e-persistent'

FD = D / 'out/fd/piano-uefi-A-bundled.fd'
DTB = PORT / 'work/inputs/piano-boot.dtb'
MKBOOTIMG = R / 'Mu-Silicium-piano/Resources/Scripts/mkbootimg.py'
REF_BOOT_ZIP = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'piano-v110/piano-ubuntu-v1.1.0-boot.zip'

sys.path.insert(0, str(D / 'tooling/persist'))
import common  # noqa: E402

# Exact p38 MACOS_ESP geometry from verified sda-gpt-post-create.bin (4096-byte LBAs)
ESP_FIRST_LBA = 52633344
ESP_LAST_LBA = 52895487
ESP_BLOCKS = 262144          # 1024 MiB = 1.00 GiB
LBA_SIZE = 4096
ESP_BYTES = ESP_BLOCKS * LBA_SIZE
LABEL = 'PIANOESP'
SERIAL = '50494e4f'
EPOCH = 1262304000           # 2010-01-01 00:00:00 UTC

V2_FLAGS = [
    '--header_version', '2',
    '--pagesize', '4096',
    '--base', '0',
    '--kernel_offset', '0x00008000',
    '--ramdisk_offset', '0x01000000',
    '--tags_offset', '0x00000100',
    '--dtb_offset', '0x01f00000',
]

EXPECTED_FILES = [
    'EFI/UniXNU/Payloads/kernel.macho',
    'EFI/UniXNU/Payloads/kernel.macho.adt',
    'EFI/UniXNU/Payloads/kernel.macho.trustcache',
    'EFI/UniXNU/Payloads/scratch-data.img',
    'EFI/UniXNU/firmware/PianoAudio/fs19xx.fsm',
    'EFI/UniXNU/firmware/PianoAudio/spk-prot.bin',
    'EFI/UniXNU/firmware/PianoAudio/spk-re25.bin',
    'EFI/UniXNU/unixnu.toml',
]


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def parse_v2(data: bytes):
    f = struct.unpack_from('<8s10I', data, 0)
    page = f[8]
    pages = lambda n: -(-n // page) * page
    ksz, rsz = f[1], f[3]
    dtbsz = struct.unpack_from('<I', data, 1648)[0]
    o = page
    kernel = data[o:o + ksz]; o += pages(ksz)
    ramdisk = data[o:o + rsz]; o += pages(rsz)
    dtb = data[o:o + dtbsz]
    return {
        'magic': f[0], 'kernel_addr': f[2], 'ramdisk_addr': f[4],
        'tags_addr': f[7], 'page_size': page, 'header_version': f[9],
        'kernel': kernel, 'ramdisk': ramdisk, 'dtb': dtb,
    }


def parse_v4(data: bytes):
    magic, ksz, rsz, osver, hdrsz = struct.unpack_from('<8sIIII', data, 0)
    ver = struct.unpack_from('<I', data, 40)[0]
    cmdline = data[44:44 + 1536].rstrip(b'\0')
    sigsz = struct.unpack_from('<I', data, 44 + 1536)[0]
    return {
        'magic': magic, 'kernel_size': ksz, 'ramdisk_size': rsz,
        'os_version': osver, 'header_size': hdrsz, 'header_version': ver,
        'cmdline': cmdline, 'signature_size': sigsz, 'kernel': data[4096:4096 + ksz],
    }


def mtools(*args):
    env = {**os.environ, 'MTOOLS_SKIP_CHECK': '1', 'TZ': 'UTC'}
    return subprocess.run(list(args), check=True, capture_output=True, text=True, env=env)


def encode_android_sparse(raw_path: Path, sparse_path: Path, blk_sz: int = 4096):
    total_bytes = raw_path.stat().st_size
    assert total_bytes % blk_sz == 0
    total_blks = total_bytes // blk_sz
    zero_blk = b'\x00' * blk_sz
    MAX_RAW_BLKS = 16384

    chunks = []
    with raw_path.open('rb') as f:
        cur_type = None
        cur_start = 0
        cur_cnt = 0
        for blk_idx in range(total_blks):
            blk = f.read(blk_sz)
            t = 'zero' if blk == zero_blk else 'raw'
            if t == cur_type and (t == 'zero' or cur_cnt < MAX_RAW_BLKS):
                cur_cnt += 1
            else:
                if cur_type is not None:
                    chunks.append((cur_type, cur_start, cur_cnt))
                cur_type = t
                cur_start = blk_idx
                cur_cnt = 1
        if cur_type is not None:
            chunks.append((cur_type, cur_start, cur_cnt))

    SPARSE_MAGIC = 0xed26ff3a
    CHUNK_RAW = 0xCAC1
    CHUNK_FILL = 0xCAC2
    with raw_path.open('rb') as fin, sparse_path.open('wb') as fout:
        fout.write(struct.pack(
            '<IHHHHIIII',
            SPARSE_MAGIC, 1, 0, 28, 12, blk_sz, total_blks, len(chunks), 0,
        ))
        for ctype, start_blk, cnt in chunks:
            if ctype == 'raw':
                fout.write(struct.pack('<HHII', CHUNK_RAW, 0, cnt, 12 + cnt * blk_sz))
                fin.seek(start_blk * blk_sz)
                rem = cnt * blk_sz
                while rem:
                    buf = fin.read(min(rem, 4 << 20))
                    fout.write(buf)
                    rem -= len(buf)
            else:
                fout.write(struct.pack('<HHII', CHUNK_FILL, 0, cnt, 12 + 4))
                fout.write(struct.pack('<I', 0))

    return len(chunks)


def verify_android_sparse_roundtrip(sparse_path: Path, expected_bytes: int, expected_sha256: str):
    h = hashlib.sha256()
    decoded_bytes = 0
    with sparse_path.open('rb') as f:
        hdr = f.read(28)
        magic, maj, minv, fhdr, chdr, blk_sz, total_blks, total_chunks, _ = struct.unpack('<IHHHHIIII', hdr)
        assert magic == 0xed26ff3a and maj == 1 and minv == 0 and fhdr == 28 and chdr == 12
        assert blk_sz == 4096 and total_blks * blk_sz == expected_bytes
        zero_chunk_buf = b'\x00' * (1 << 20)
        got_blks = 0
        for _ in range(total_chunks):
            ctype, res, chunk_sz, total_sz = struct.unpack('<HHII', f.read(12))
            assert res == 0
            got_blks += chunk_sz
            if ctype == 0xCAC1:
                payload = chunk_sz * blk_sz
                assert total_sz == 12 + payload
                rem = payload
                while rem:
                    buf = f.read(min(rem, 4 << 20))
                    assert len(buf) > 0
                    h.update(buf)
                    decoded_bytes += len(buf)
                    rem -= len(buf)
            elif ctype == 0xCAC2:
                assert total_sz == 16
                assert f.read(4) == b'\x00\x00\x00\x00'
                rem = chunk_sz * blk_sz
                while rem:
                    n = min(rem, len(zero_chunk_buf))
                    h.update(zero_chunk_buf[:n])
                    decoded_bytes += n
                    rem -= n
            else:
                raise AssertionError(f'Unexpected sparse chunk type {ctype:#x}')
        assert f.read(1) == b'', 'Trailing bytes in sparse file!'
        assert got_blks == total_blks and decoded_bytes == expected_bytes
    got_sha = h.hexdigest()
    assert got_sha == expected_sha256, f'Sparse roundtrip SHA mismatch: {got_sha} != {expected_sha256}'
    return got_sha


def main():
    assert V5E_RAM_IMG.is_file(), f'Missing golden v5e RAM image: {V5E_RAM_IMG}'
    assert FD.is_file() and DTB.is_file() and MKBOOTIMG.is_file()

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    print('=== 1. Verifying golden v5e RAM image & extracting exact payloads ===')
    v5e_sha = sha256_file(V5E_RAM_IMG)
    assert v5e_sha == WANT_V5E_RAM_SHA, f'Unexpected v5e RAM sha256: {v5e_sha} != {WANT_V5E_RAM_SHA}'
    v5e_parsed = parse_v2(V5E_RAM_IMG.read_bytes())
    assert v5e_parsed['magic'] == b'ANDROID!' and v5e_parsed['header_version'] == 2
    kernel_field_bytes = v5e_parsed['kernel']
    dtb_bytes = DTB.read_bytes()
    fd_bytes = FD.read_bytes()
    assert v5e_parsed['dtb'] == dtb_bytes, 'DTB mismatch with v5e RAM image!'
    assert fd_bytes in kernel_field_bytes and kernel_field_bytes.endswith(dtb_bytes), \
        'kernel_field does not wrap exact piano-uefi-A-bundled.fd + piano-boot.dtb!'
    kf_sha = sha256_bytes(kernel_field_bytes)
    print(f'  v5e RAM image sha256: {v5e_sha}')
    print(f'  kernel_field: {len(kernel_field_bytes)} B ({len(kernel_field_bytes)/(1<<20):.2f} MiB), sha256={kf_sha}')

    ram_fat = WORK_DIR / 'v5e-ram-fat.img'
    ram_fat.write_bytes(v5e_parsed['ramdisk'])
    ram_parsed = common.fat32_read(ram_fat)
    assert not ram_parsed['problems'], f'RAM FAT problems: {ram_parsed["problems"]}'
    ram_files = ram_parsed['files']
    assert sorted(ram_files.keys()) == sorted(EXPECTED_FILES), f'Unexpected file set: {sorted(ram_files.keys())}'
    for rel in EXPECTED_FILES:
        print(f'  [EXTRACTED] {rel:45s} {len(ram_files[rel]):10d} B  sha256={sha256_bytes(ram_files[rel])[:16]}...')

    # Guard against any v5f leak: verify v5e prebuilt sm8750-rotated CDHash in TrustCache
    tc_bytes = ram_files['EFI/UniXNU/Payloads/kernel.macho.trustcache']
    assert bytes.fromhex('1a8e0eba83dd343b9ce4c94f8db51aa3c529d141') in tc_bytes, 'Missing v5e sm8750-rotated CDHash!'
    assert bytes.fromhex('5f66a7da3013b927bb45ddbc1a2b671321d4b6ae') not in tc_bytes, 'Found v5f sm8750-rotated CDHash!'

    esp_toml_text = ram_files['EFI/UniXNU/unixnu.toml'].decode('utf-8')
    esp_toml = common.toml_loads(esp_toml_text)
    adt_bytes = ram_files['EFI/UniXNU/Payloads/kernel.macho.adt']
    head_args = esp_toml['entry'][0]['args']
    for flag in (
        'native-gop-display-vbl=1',
        'sm8750-policy-powerkey-action=1',
        'sm8750-dpu=2',
        'sm8750-dpu-flip=4',
        'sm8750-dpu-cold=0',
        'sm8750-rotate=3',
        'piano-touch-rotate=1',
        'piano-sensors=4',
        'piano-sensors-persist=1',
        'piano-power=2',
        'piano-audio=10',
        'piano-audio-spk=0',
    ):
        assert flag in head_args or flag.encode('ascii') in adt_bytes, \
            f'Missing required v5e boot-arg {flag} in unixnu.toml/ADT!'
    for forbidden in ('erhai-reset-to', 'erhai-panic-record', 'erhai-reset-cause-sdam'):
        assert forbidden not in head_args and forbidden.encode('ascii') not in adt_bytes, \
            f'Forbidden diagnostic boot-arg {forbidden} present!'
    assert esp_toml['boot']['timeout'] == 0, f'Unexpected ESP timeout: {esp_toml["boot"]["timeout"]}'
    print('  [VERIFIED] v5e TrustCache (prebuilt sm8750-rotated), timeout=0, all v5e boot-args intact')

    print('\n=== 2. Building tiny UEFI-only v5e boot images (v4 for boot_a/KSU + v2 for fastboot boot test) ===')
    with tempfile.TemporaryDirectory(dir=WORK_DIR, prefix='.boot-') as td:
        td = Path(td)
        kf_path = td / 'kernel_field.bin'
        kf_path.write_bytes(kernel_field_bytes)
        zero_rd = td / 'zero_4096.bin'
        zero_rd.write_bytes(b'\x00' * 4096)

        v4_img = WORK_DIR / 'boot-piano-macos-v5e-esp-v4.img'
        hdr4 = bytearray(4096)
        struct.pack_into('<8sIIII4II', hdr4, 0,
                         b'ANDROID!', len(kernel_field_bytes), 0, 0, 1584, 0, 0, 0, 0, 4)
        pad_k = (-len(kernel_field_bytes)) & 0xfff
        v4_img.write_bytes(bytes(hdr4) + kernel_field_bytes + b'\x00' * pad_k)
        h4 = parse_v4(v4_img.read_bytes())
        assert h4['magic'] == b'ANDROID!' and h4['header_version'] == 4 and h4['header_size'] == 1584
        assert h4['kernel'] == kernel_field_bytes and h4['ramdisk_size'] == 0 and h4['signature_size'] == 0
        assert h4['cmdline'] == b'' and h4['os_version'] == 0
        assert v4_img.stat().st_size == 4096 + len(kernel_field_bytes) + pad_k
        assert v4_img.stat().st_size < (95 << 20), 'v4 image exceeds 95 MiB!'
        print(f'  [OK] {v4_img.name}: {v4_img.stat().st_size} B ({v4_img.stat().st_size/(1<<20):.2f} MiB), '
              f'header=v4, ramdisk=0, sig=0, sha256={sha256_file(v4_img)}')

        v2_img = WORK_DIR / 'boot-piano-macos-v5e-esp-v2.img'
        subprocess.run([sys.executable, str(MKBOOTIMG), *V2_FLAGS,
                        '--kernel', str(kf_path), '--ramdisk', str(zero_rd),
                        '--dtb', str(DTB), '--output', str(v2_img)], check=True)
        h2 = parse_v2(v2_img.read_bytes())
        with zipfile.ZipFile(REF_BOOT_ZIP) as zf:
            with zf.open('boot/boot-ram-maintenance.img') as f:
                ref_h2 = parse_v2(f.read(4096))
        assert h2['magic'] == b'ANDROID!' and h2['header_version'] == 2 and h2['page_size'] == 4096
        assert (h2['kernel_addr'], h2['ramdisk_addr'], h2['tags_addr']) == (
            ref_h2['kernel_addr'], ref_h2['ramdisk_addr'], ref_h2['tags_addr'])
        assert h2['kernel'] == kernel_field_bytes and h2['ramdisk'] == b'\x00' * 4096 and h2['dtb'] == dtb_bytes
        print(f'  [OK] {v2_img.name}: {v2_img.stat().st_size} B ({v2_img.stat().st_size/(1<<20):.2f} MiB), '
              f'header=v2, ramdisk=4096 zero B, sha256={sha256_file(v2_img)}')

    print('\n=== 3. Building 1.00 GiB 4K-sector FAT32 ESP image for p38 MACOS_ESP (LBA 52633344..52895487) ===')
    esp_raw = WORK_DIR / 'esp-piano-macos-v5e.img'
    if esp_raw.exists():
        esp_raw.unlink()
    with tempfile.TemporaryDirectory(dir=WORK_DIR, prefix='.esp-') as td:
        td = Path(td)
        stage = td / 'stage'
        for rel in EXPECTED_FILES:
            dst = stage / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(ram_files[rel])
        os.environ['SOURCE_DATE_EPOCH'] = str(EPOCH)
        for p in [stage, *stage.rglob('*')]:
            os.utime(p, (EPOCH, EPOCH))
        want = {str(f.relative_to(stage)): sha256_file(f) for f in sorted(stage.rglob('*')) if f.is_file()}

        mtools('mformat', '-C', '-F', '-S', '5', '-M', '4096', '-T', str(ESP_BLOCKS),
               '-h', '1', '-s', '1', '-c', '1', '-H', str(ESP_FIRST_LBA),
               '-v', LABEL, '-N', SERIAL, '-i', str(esp_raw), '::')
        common.set_esp_hiddsec(esp_raw, ESP_FIRST_LBA)
        mtools('mcopy', '-i', str(esp_raw), '-s', '-Q', '-m', str(stage / 'EFI'), '::/')

        assert esp_raw.stat().st_size == ESP_BYTES, f'Size {esp_raw.stat().st_size} != {ESP_BYTES}'
        minfo_out = mtools('minfo', '-i', str(esp_raw), '::').stdout
        assert 'sector size: 4096 bytes' in minfo_out, f'minfo sector size unexpected:\n{minfo_out}'
        back = td / 'back'
        back.mkdir()
        mtools('mcopy', '-i', str(esp_raw), '-s', '-n', '::/EFI', str(back))
        mback = {str(f.relative_to(back)): sha256_file(f) for f in sorted(back.rglob('*')) if f.is_file()}
        assert mback == want, 'mtools copy-back mismatch!'
        fat = common.fat32_read(esp_raw)
        assert not fat['problems'], f'fat32_read problems: {fat["problems"]}'
        assert fat['sector_bytes'] == 4096 and fat['sectors_per_cluster'] == 1 and fat['total_sectors'] == ESP_BLOCKS
        assert fat['hidden_sectors'] == ESP_FIRST_LBA and fat['label'] == LABEL and fat['serial'] == SERIAL
        got = {k: sha256_bytes(v) for k, v in fat['files'].items()}
        assert got == want, f'fat32_read file mismatch: {set(got) ^ set(want)}'
        esp_raw_sha = sha256_file(esp_raw)
        print(f'  [OK] {esp_raw.name}: {esp_raw.stat().st_size} B (1024.00 MiB), 4096B/sector, '
              f'HiddSec={ESP_FIRST_LBA}, {len(got)} files verified, sha256={esp_raw_sha}')

    print('\n=== 4. Encoding & round-trip verifying Android Sparse image for MACOS_ESP ===')
    esp_simg = WORK_DIR / 'esp-piano-macos-v5e.simg'
    nchunks = encode_android_sparse(esp_raw, esp_simg, blk_sz=4096)
    verify_android_sparse_roundtrip(esp_simg, ESP_BYTES, esp_raw_sha)
    esp_simg_sha = sha256_file(esp_simg)
    assert esp_simg.stat().st_size < 805306368, 'Sparse image exceeds ABL max-download-size (768 MiB)!'
    print(f'  [OK] {esp_simg.name}: {esp_simg.stat().st_size} B ({esp_simg.stat().st_size/(1<<20):.2f} MiB, '
          f'{nchunks} chunks, round-trip SHA-256 PASS), sha256={esp_simg_sha}')

    print('\n=== 5. Exporting to Windows output directory ===')
    exports = [v4_img, v2_img, esp_raw, esp_simg]
    manifest = {
        'version': 'v5e',
        'source_v5e_ram_sha256': v5e_sha,
        'kernel_field_sha256': kf_sha,
        'fd_sha256': sha256_file(FD),
        'dtb_sha256': sha256_file(DTB),
        'boot_args_head': head_args,
        'target_partition': {
            'lun': 0, 'index': 38, 'name': 'MACOS_ESP',
            'first_lba': ESP_FIRST_LBA, 'last_lba': ESP_LAST_LBA,
            'blocks': ESP_BLOCKS, 'sector_bytes': LBA_SIZE, 'bytes': ESP_BYTES,
        },
        'esp_files': want,
        'artifacts': {},
    }
    for src in exports:
        dst = OUT_DIR / src.name
        shutil.copyfile(src, dst)
        s = sha256_file(dst)
        manifest['artifacts'][src.name] = {'bytes': dst.stat().st_size, 'sha256': s}
        print(f'  EXPORTED: {dst} ({dst.stat().st_size/(1<<20):.2f} MiB) sha256={s}')

    (OUT_DIR / 'manifest-v5e.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print('\n=== V5E PERSISTENT BOOT + ESP BUILD & VERIFICATION PASSED! ===')


if __name__ == '__main__':
    main()

