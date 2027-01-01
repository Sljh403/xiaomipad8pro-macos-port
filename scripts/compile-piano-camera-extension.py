#!/usr/bin/env python3
"""Cross-compile, sign (ad-hoc CodeDirectory v0x20400 + XML & DER entitlements + CodeResources),
and stage PianoCameraExtension.systemextension + on-demand CMIO LaunchDaemon plist for
Xiaomi Pad 8 Pro (piano) on macOS 27.3 (26C62).

Self-tests the ASN.1 DER entitlements encoder and CodeDirectory special-slot hashes against
OnePlus's rcodesign-signed ErhaiCameraExtension.systemextension (bit-for-bit verification),
and verifies the final binary with has_der() and macho-inventory.

Never modifies upstream repos; all outputs live under
~/unixnu-work/piano-port/work/userland-build/camera-extension/.
"""
import os
import hashlib
import plistlib
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
PX = WORK_ROOT / 'UniXNU-xiaomipad8pro'
ONEPLUS = WORK_ROOT / 'onepluspad-2pro-macos'
PORT = WORK_ROOT / 'piano-port'

SDK = Path('/opt/unixnu-linux/sdks/MacOSX26.5.sdk')
CC = Path('/opt/unixnu-linux/llvm/bin/clang')
LD = Path('/usr/bin/ld64.lld')
MACHO_INVENTORY = PORT / 'work/prebuilt-host-tools/macho-inventory'
REF_ERHAI_EXT = PORT / 'work/prebuilt-userland/utilities/install/usr/local/libexec/ErhaiCameraExtension.systemextension'

OUT = PORT / 'work/userland-build/camera-extension'
BUNDLE_ID = 'com.unixnu.piano.camera.extension'
BUNDLE_NAME = 'PianoCameraExtension.systemextension'
EXEC_NAME = 'PianoCameraExtension'


def run(cmd, **kw):
    r = subprocess.run([str(x) for x in cmd], text=True, capture_output=True, **kw)
    if r.returncode != 0:
        print('FAILED CMD:', ' '.join(str(x) for x in cmd))
        if r.stdout:
            print('STDOUT:\n', r.stdout[-4000:])
        if r.stderr:
            print('STDERR:\n', r.stderr[-4000:])
        sys.exit(r.returncode)
    return r


# ---------------------------------------------------------------------------
# Apple CoreEntitlements ASN.1 DER encoder (verified bit-for-bit vs rcodesign)
# ---------------------------------------------------------------------------
def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, 'big')
    return bytes([0x80 | len(b)]) + b


def _der_tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(body)) + body


def _der_val(v) -> bytes:
    if isinstance(v, bool):
        return _der_tlv(0x01, b'\xff' if v else b'\x00')
    if isinstance(v, int):
        if v == 0:
            return _der_tlv(0x02, b'\x00')
        nbytes = (v.bit_length() + 8) // 8
        return _der_tlv(0x02, v.to_bytes(nbytes, 'big', signed=True))
    if isinstance(v, str):
        return _der_tlv(0x0c, v.encode('utf-8'))
    if isinstance(v, (list, tuple)):
        return _der_tlv(0x30, b''.join(_der_val(x) for x in v))
    if isinstance(v, dict):
        items = b''.join(_der_tlv(0x30, _der_val(k) + _der_val(v[k])) for k in sorted(v.keys()))
        return _der_tlv(0x31, items)
    raise TypeError(f'Unsupported entitlement value type: {type(v)}')


def encode_der_entitlements(ent: dict) -> bytes:
    entries = b''.join(_der_tlv(0x30, _der_val(k) + _der_val(ent[k])) for k in sorted(ent.keys()))
    body = _der_tlv(0x02, b'\x01') + _der_tlv(0xb0, entries)
    return _der_tlv(0x70, body)


def self_test_der_against_erhai():
    """Verify our DER encoder and special-slot hashing match rcodesign byte-for-byte."""
    ref_bin = (REF_ERHAI_EXT / 'Contents/MacOS/ErhaiCameraExtension').read_bytes()
    ref_info = (REF_ERHAI_EXT / 'Contents/Info.plist').read_bytes()
    ref_cr = (REF_ERHAI_EXT / 'Contents/_CodeSignature/CodeResources').read_bytes()
    ncmds = struct.unpack_from('<I', ref_bin, 16)[0]
    off = 32
    ref_der = ref_xml = ref_cd = ref_req = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<2I', ref_bin, off)
        if cmd == 0x1d:
            cs_off, _ = struct.unpack_from('<2I', ref_bin, off + 8)
            _, _, cnt = struct.unpack_from('>3I', ref_bin, cs_off)
            for i in range(cnt):
                slot, boff = struct.unpack_from('>2I', ref_bin, cs_off + 12 + i * 8)
                _, blen = struct.unpack_from('>2I', ref_bin, cs_off + boff)
                blob = ref_bin[cs_off + boff : cs_off + boff + blen]
                if slot == 0:
                    ref_cd = blob
                elif slot == 2:
                    ref_req = blob
                elif slot == 5:
                    ref_xml = blob
                elif slot == 7:
                    ref_der = blob
        off += cmdsize
    assert ref_der and ref_xml and ref_cd and ref_req

    ent = plistlib.loads(ref_xml[8:])
    got_der = encode_der_entitlements(ent)
    assert got_der == ref_der[8:], f'DER mismatch!\n got={got_der.hex()}\n ref={ref_der[8:].hex()}'

    # Also verify special slots -1, -2, -3, -5, -7 match our exact formula
    hoff = struct.unpack_from('>I', ref_cd, 16)[0]
    expected_specials = {
        1: hashlib.sha256(ref_info).digest(),
        2: hashlib.sha256(ref_req).digest(),
        3: hashlib.sha256(ref_cr).digest(),
        5: hashlib.sha256(ref_xml).digest(),
        7: hashlib.sha256(ref_der).digest(),
    }
    for s, want in expected_specials.items():
        got = ref_cd[hoff - s * 32 : hoff - (s - 1) * 32]
        assert got == want, f'Special slot -{s} hash formula mismatch!'
    print('  [SELF-TEST] DER entitlements & CodeDirectory special slots (-1..-7): BIT-FOR-BIT MATCH vs rcodesign!')


def sign_bundle_adhoc_der(bundle_dir: Path, exec_name: str, bundle_id: str, entitlements: dict):
    """Sign a macOS arm64e .systemextension bundle with ad-hoc CodeDirectory v0x20400,
    XML entitlements (slot 5), ASN.1 DER entitlements (slot 7), and CodeResources.
    """
    info_bytes = (bundle_dir / 'Contents/Info.plist').read_bytes()
    cs_dir = bundle_dir / 'Contents/_CodeSignature'
    cs_dir.mkdir(parents=True, exist_ok=True)
    # Reuse Apple/rcodesign standard CodeResources template (empty files/files2 since no extra resources)
    cr_bytes = (REF_ERHAI_EXT / 'Contents/_CodeSignature/CodeResources').read_bytes()
    (cs_dir / 'CodeResources').write_bytes(cr_bytes)

    bin_path = bundle_dir / 'Contents/MacOS' / exec_name
    raw = bytearray(bin_path.read_bytes())

    magic, cpu, sub, ft, ncmds, sizeofcmds, flags, res = struct.unpack_from('<8I', raw, 0)
    assert magic == 0xfeedfacf and cpu == 0x100000c, f'Not arm64 Mach-O: {magic:#x} {cpu:#x}'

    off = 32
    cs_lc_off = None
    cs_data_off = None
    linkedit_lc_off = None
    linkedit_fileoff = None
    text_filesize = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<2I', raw, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            segname = raw[off + 8 : off + 24].split(b'\x00', 1)[0]
            if segname == b'__TEXT':
                text_filesize = struct.unpack_from('<Q', raw, off + 48)[0]
            elif segname == b'__LINKEDIT':
                linkedit_lc_off = off
                linkedit_fileoff = struct.unpack_from('<Q', raw, off + 40)[0]
        elif cmd == 0x1d:  # LC_CODE_SIGNATURE
            cs_lc_off = off
            cs_data_off = struct.unpack_from('<I', raw, off + 8)[0]
        off += cmdsize
    assert cs_lc_off is not None and linkedit_lc_off is not None and text_filesize is not None

    # Truncate old signature at cs_data_off (aligned to 16)
    code_limit = cs_data_off
    del raw[code_limit:]

    # Build auxiliary blobs
    req_blob = struct.pack('>3I', 0xfade0c01, 12, 0)
    xml_ent_bytes = plistlib.dumps(entitlements, fmt=plistlib.FMT_XML, sort_keys=True)
    xml_blob = struct.pack('>2I', 0xfade7171, 8 + len(xml_ent_bytes)) + xml_ent_bytes
    der_ent_bytes = encode_der_entitlements(entitlements)
    der_blob = struct.pack('>2I', 0xfade7172, 8 + len(der_ent_bytes)) + der_ent_bytes
    cms_blob = struct.pack('>2I', 0xfade0b01, 8)

    # First compute exact superblob size so __LINKEDIT & LC_CODE_SIGNATURE headers are finalized BEFORE hashing page 0!
    ident_bytes = bundle_id.encode('utf-8') + b'\x00'
    n_special = 7
    page_size = 4096
    n_code = (code_limit + page_size - 1) // page_size
    cd_hdr_len = 88
    ident_off = cd_hdr_len
    hash_off = ident_off + len(ident_bytes) + n_special * 32
    cd_len = hash_off + n_code * 32

    blobs = [
        (0, cd_len),
        (2, len(req_blob)),
        (5, len(xml_blob)),
        (7, len(der_blob)),
        (0x10000, len(cms_blob)),
    ]
    sb_hdr_len = 12 + len(blobs) * 8
    sb_len = sb_hdr_len + sum(l for _, l in blobs)
    cs_data_size = (sb_len + 15) & ~15

    # Finalize LC_CODE_SIGNATURE & __LINKEDIT before hashing pages!
    new_file_size = code_limit + cs_data_size
    new_le_filesize = new_file_size - linkedit_fileoff
    new_le_vmsize = (new_le_filesize + 0x3fff) & ~0x3fff  # 16 KiB arm64 page align
    struct.pack_into('<I', raw, cs_lc_off + 12, cs_data_size)
    struct.pack_into('<Q', raw, linkedit_lc_off + 32, new_le_vmsize)
    struct.pack_into('<Q', raw, linkedit_lc_off + 48, new_le_filesize)

    # Build CodeDirectory v0x20400
    cd = bytearray()
    cd += struct.pack(
        '>IIIIIIIII4BIIIIQQQQ',
        0xfade0c02,        # magic
        cd_len,            # length
        0x20400,           # version
        0x2,               # flags = CS_ADHOC
        hash_off,          # hashOffset
        ident_off,         # identOffset
        n_special,         # nSpecialSlots
        n_code,            # nCodeSlots
        code_limit,        # codeLimit
        32,                # hashSize (SHA-256)
        2,                 # hashType (SHA-256)
        0,                 # platform
        12,                # pageSize (2^12 = 4096)
        0,                 # spare2
        0,                 # scatterOffset
        0,                 # teamOffset
        0,                 # spare3
        0,                 # codeLimit64
        0,                 # execSegBase
        text_filesize,     # execSegLimit
        1,                 # execSegFlags = CS_EXECSEG_MAIN_BINARY
    )
    assert len(cd) == cd_hdr_len
    cd += ident_bytes

    special = {
        1: hashlib.sha256(info_bytes).digest(),
        2: hashlib.sha256(req_blob).digest(),
        3: hashlib.sha256(cr_bytes).digest(),
        4: b'\x00' * 32,
        5: hashlib.sha256(xml_blob).digest(),
        6: b'\x00' * 32,
        7: hashlib.sha256(der_blob).digest(),
    }
    for s in range(n_special, 0, -1):
        cd += special[s]
    assert len(cd) == hash_off

    for i in range(n_code):
        chunk = bytes(raw[i * page_size : min((i + 1) * page_size, code_limit)])
        cd += hashlib.sha256(chunk).digest()
    assert len(cd) == cd_len

    # Assemble SuperBlob
    payloads = [bytes(cd), req_blob, xml_blob, der_blob, cms_blob]
    sb = bytearray(struct.pack('>3I', 0xfade0cc0, sb_len, len(blobs)))
    cur = sb_hdr_len
    for (slot, _), p in zip(blobs, payloads):
        sb += struct.pack('>2I', slot, cur)
        cur += len(p)
    for p in payloads:
        sb += p
    assert len(sb) == sb_len
    sb += b'\x00' * (cs_data_size - sb_len)

    raw += sb
    bin_path.write_bytes(raw)
    bin_path.chmod(0o755)
    cdhash = hashlib.sha256(cd).hexdigest()[:40]
    return cdhash, len(raw), bytes(cd)


def has_der(data: bytes) -> bool:
    _, cpu, subtype, _, cmds, _, _, _ = struct.unpack_from('<8I', data, 0)
    if cpu != 0x100000c:
        return False
    offset = 32
    for _ in range(cmds):
        kind, length = struct.unpack_from('<2I', data, offset)
        if kind == 0x1d:
            start, size = struct.unpack_from('<2I', data, offset + 8)
            magic, total, count = struct.unpack_from('>3I', data, start)
            if magic != 0xfade0cc0 or total > size:
                return False
            for index in range(count):
                slot, child = struct.unpack_from('>2I', data, start + 12 + index * 8)
                if slot == 7:
                    magic, length = struct.unpack_from('>2I', data, start + child)
                    return magic == 0xfade7172 and 8 < length <= total - child
            return False
        offset += length
    return False


def main():
    print('=== 1. Self-testing DER entitlements & CodeDirectory format ===')
    self_test_der_against_erhai()

    print('\n=== 2. Staging & Cross-compiling PianoCameraExtension (arm64e) ===')
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    src_stage = OUT / 'src'
    src_stage.mkdir()

    ext_src = PX / 'tooling/camera/extension'
    cam_src = PX / 'tooling/camera'
    drv_src = PX / 'package/PianoCamera'

    # Copy extension source:
    # 1) Resolve private 27.x CMIOExtensionPropertyStreamPosition via dlsym() so MacOSX26.5.sdk links cleanly
    # 2) Keep PianoProviderSource retained in a static global (matches ErhaiCameraExtension -O3 ARC safety)
    ext_m = (ext_src / 'PianoCameraExtension.m').read_text()
    old_pos_decl = 'extern CMIOExtensionProperty const CMIOExtensionPropertyStreamPosition __attribute__((weak_import));'
    new_pos_decl = (
        '#include <dlfcn.h>\n'
        'static CMIOExtensionProperty pianoStreamPositionKey(void) {\n'
        '  static CMIOExtensionProperty key = nil;\n'
        '  static dispatch_once_t once;\n'
        '  dispatch_once(&once, ^{\n'
        '    CMIOExtensionProperty const *sym = (CMIOExtensionProperty const *)dlsym(RTLD_DEFAULT, "CMIOExtensionPropertyStreamPosition");\n'
        '    if (sym && *sym) key = *sym;\n'
        '  });\n'
        '  return key;\n'
        '}'
    )
    assert ext_m.count(old_pos_decl) == 1
    ext_m = ext_m.replace(old_pos_decl, new_pos_decl, 1)
    old_pos_1 = (
        '  if ((self->_sensor == kPianoCameraFront || self->_sensor == kPianoCameraRear) &&\n'
        '      &CMIOExtensionPropertyStreamPosition != NULL && CMIOExtensionPropertyStreamPosition != nil)\n'
        '    [properties addObject:CMIOExtensionPropertyStreamPosition];'
    )
    new_pos_1 = (
        '  CMIOExtensionProperty posKey = pianoStreamPositionKey();\n'
        '  if ((self->_sensor == kPianoCameraFront || self->_sensor == kPianoCameraRear) && posKey != nil)\n'
        '    [properties addObject:posKey];'
    )
    assert ext_m.count(old_pos_1) == 1
    ext_m = ext_m.replace(old_pos_1, new_pos_1, 1)
    old_pos_2 = (
        '    if ((self->_sensor == kPianoCameraFront || self->_sensor == kPianoCameraRear) &&\n'
        '        &CMIOExtensionPropertyStreamPosition != NULL && CMIOExtensionPropertyStreamPosition != nil &&\n'
        '        [properties containsObject:CMIOExtensionPropertyStreamPosition])\n'
        '      [p setPropertyState:[CMIOExtensionPropertyState propertyStateWithValue:@(self->_sensor == kPianoCameraFront ? 1 : 2)]\n'
        '              forProperty:CMIOExtensionPropertyStreamPosition];'
    )
    new_pos_2 = (
        '    CMIOExtensionProperty posKey = pianoStreamPositionKey();\n'
        '    if ((self->_sensor == kPianoCameraFront || self->_sensor == kPianoCameraRear) &&\n'
        '        posKey != nil && [properties containsObject:posKey])\n'
        '      [p setPropertyState:[CMIOExtensionPropertyState propertyStateWithValue:@(self->_sensor == kPianoCameraFront ? 1 : 2)]\n'
        '              forProperty:posKey];'
    )
    assert ext_m.count(old_pos_2) == 1
    ext_m = ext_m.replace(old_pos_2, new_pos_2, 1)
    old_main = '''    __attribute__((objc_precise_lifetime)) PianoProviderSource *source = [[PianoProviderSource alloc] initWithClientQueue:control];
    if (!source) return 1;
    [CMIOExtensionProvider startServiceWithProvider:source.provider];'''
    new_main = '''    static PianoProviderSource *gProviderSource;
    gProviderSource = [[PianoProviderSource alloc] initWithClientQueue:control];
    if (!gProviderSource) return 1;
    [CMIOExtensionProvider startServiceWithProvider:gProviderSource.provider];'''
    assert ext_m.count(old_main) == 1
    ext_m = ext_m.replace(old_main, new_main, 1)
    # 3) Keep Front Camera as system default ('bltn') and Rear Camera as selectable ('othr')
    #    (Matches OnePlus ErhaiCameraExtension.m so WeChat/Photo Booth/FaceTime default to Front Camera)
    old_dev_iface = "@property(nonatomic, strong) PianoStreamSource *streamSource;"
    new_dev_iface = "@property(nonatomic, strong) PianoStreamSource *streamSource;\n@property(nonatomic, assign) uint32_t sensor;"
    assert ext_m.count(old_dev_iface) == 1
    ext_m = ext_m.replace(old_dev_iface, new_dev_iface, 1)

    old_dev_init = "  _device = [CMIOExtensionDevice deviceWithLocalizedName:name deviceID:deviceID legacyDeviceID:identifier source:self];"
    new_dev_init = "  _sensor = sensor;\n  _device = [CMIOExtensionDevice deviceWithLocalizedName:name deviceID:deviceID legacyDeviceID:identifier source:self];"
    assert ext_m.count(old_dev_init) == 1
    ext_m = ext_m.replace(old_dev_init, new_dev_init, 1)

    old_dev_avail = (
        '  return [NSSet setWithObjects:CMIOExtensionPropertyDeviceTransportType, CMIOExtensionPropertyDeviceModel, nil];'
    )
    new_dev_avail = (
        '  return [NSSet setWithObjects:\n'
        '      CMIOExtensionPropertyDeviceTransportType,\n'
        '      CMIOExtensionPropertyDeviceModel,\n'
        '      CMIOExtensionPropertyDeviceIsSuspended,\n'
        '      CMIOExtensionPropertyDeviceCanBeDefaultInputDevice,\n'
        '      nil];'
    )
    assert ext_m.count(old_dev_avail) == 1
    ext_m = ext_m.replace(old_dev_avail, new_dev_avail, 1)

    old_transport = (
        "  if ([properties containsObject:CMIOExtensionPropertyDeviceTransportType]) p.transportType = @((uint32_t)'bltn');   // built in (kIOAudioDeviceTransportTypeBuiltIn)\n"
        '  if ([properties containsObject:CMIOExtensionPropertyDeviceModel]) p.model = @"Xiaomi Pad 8 Pro";'
    )
    new_transport = (
        "  if ([properties containsObject:CMIOExtensionPropertyDeviceTransportType])\n"
        "    p.transportType = @((uint32_t)(_sensor == kPianoCameraFront ? 'bltn' : 'othr'));\n"
        '  if ([properties containsObject:CMIOExtensionPropertyDeviceModel]) p.model = @"Xiaomi Pad 8 Pro";\n'
        '  if ([properties containsObject:CMIOExtensionPropertyDeviceIsSuspended]) p.suspended = @NO;\n'
        '  if ([properties containsObject:CMIOExtensionPropertyDeviceCanBeDefaultInputDevice]) {\n'
        '    [p setPropertyState:[CMIOExtensionPropertyState\n'
        '                            propertyStateWithValue:@(_sensor == kPianoCameraFront)\n'
        '                                        attributes:CMIOExtensionPropertyAttributes.readOnlyPropertyAttribute]\n'
        '            forProperty:CMIOExtensionPropertyDeviceCanBeDefaultInputDevice];\n'
        '  }'
    )
    assert ext_m.count(old_transport) == 1
    ext_m = ext_m.replace(old_transport, new_transport, 1)

    # 4) Stage & host-test PianoNv12Polish.h (gain-adaptive edge-preserving denoise + halo-free sharpen) and hook copyNv12
    (src_stage / 'PianoNv12Polish.h').write_text('// SPDX-License-Identifier: GPL-2.0-or-later\n// Fast gain-adaptive edge-preserving NV12 denoise + halo-free unsharp-mask polish for PianoCameraExtension.\n#pragma once\n\n#include <math.h>\n#include <stddef.h>\n#include <stdint.h>\n#include <string.h>\n#ifdef __ARM_NEON\n#include <arm_neon.h>\n#endif\n#ifdef __APPLE__\n#include <dispatch/dispatch.h>\n#endif\n\ntypedef struct {\n  int yDenoiseMax;   // Q6 [0..64]\n  int yLimit;        // 8-bit luma edge threshold\n  int ySharpen;      // Q6 [0..64]\n  int yCoring;       // 8-bit deadzone before sharpening\n  int yOvershoot;    // max overshoot past local [min5, max5]\n  int uvDenoiseMax;  // Q6 [0..64]\n  int uvLimit;       // 8-bit chroma edge threshold\n} PianoNv12PolishParams;\n\nstatic inline PianoNv12PolishParams pianoNv12PolishParams(uint32_t gain, uint32_t gainUnit)\n{\n  const float analog = (gainUnit && gain > gainUnit) ? (float)gain / (float)gainUnit : 1.0f;\n  float noise = (analog - 1.5f) / 14.5f;\n  if (noise < 0.0f) noise = 0.0f;\n  if (noise > 1.0f) noise = 1.0f;\n  return (PianoNv12PolishParams){\n    .yDenoiseMax = (int)(34.0f * noise + 0.5f),\n    .yLimit = (int)(10.0f + 26.0f * noise + 0.5f),\n    .ySharpen = (int)(44.0f - 32.0f * noise + 0.5f),\n    .yCoring = (int)(2.0f + 6.0f * noise + 0.5f),\n    .yOvershoot = (int)(8.0f * (1.0f - noise) + 0.5f),\n    .uvDenoiseMax = (int)(44.0f * noise + 0.5f),\n    .uvLimit = (int)(8.0f + 20.0f * noise + 0.5f),\n  };\n}\n\nstatic inline int pianoRshr6(int v)\n{\n  int s = v + 32;\n  return s >= 0 ? (s >> 6) : -(((-s) + 63) >> 6);\n}\n\nstatic inline uint8_t pianoClampU8(int v, int lo, int hi)\n{\n  if (v < lo) v = lo;\n  if (v > hi) v = hi;\n  if (v < 0) v = 0;\n  if (v > 255) v = 255;\n  return (uint8_t)v;\n}\n\nstatic inline void pianoNv12PolishYRowScalar(const uint8_t *prev, const uint8_t *curr, const uint8_t *next,\n                                             uint8_t *dst, uint32_t xStart, uint32_t xEnd,\n                                             const PianoNv12PolishParams *p)\n{\n  const int yDenMax = p->yDenoiseMax;\n  const int yLim = p->yLimit;\n  const int ySharp = p->ySharpen;\n  const int yCore = p->yCoring;\n  const int yOver = p->yOvershoot;\n  for (uint32_t x = xStart; x < xEnd; ++x) {\n    const int c = curr[x], l = curr[x - 1], r = curr[x + 1], u = prev[x], d = next[x];\n    const int mean = (((l + r + 1) >> 1) + ((u + d + 1) >> 1) + 1) >> 1;\n    int dl = c - l; if (dl < 0) dl = -dl;\n    int dr = c - r; if (dr < 0) dr = -dr;\n    int du = c - u; if (du < 0) du = -du;\n    int dd = c - d; if (dd < 0) dd = -dd;\n    int span = dl > dr ? dl : dr;\n    if (du > span) span = du;\n    if (dd > span) span = dd;\n\n    int min5 = c;\n    if (l < min5) min5 = l;\n    if (r < min5) min5 = r;\n    if (u < min5) min5 = u;\n    if (d < min5) min5 = d;\n    int max5 = c;\n    if (l > max5) max5 = l;\n    if (r > max5) max5 = r;\n    if (u > max5) max5 = u;\n    if (d > max5) max5 = d;\n\n    int base = c;\n    if (yDenMax > 0 && span < yLim) {\n      int w = (yLim - span) << 1;\n      if (w > yDenMax) w = yDenMax;\n      base = c + pianoRshr6((mean - c) * w);\n    }\n\n    int out = base;\n    if (ySharp > 0) {\n      const int detail = base - mean;\n      const int absD = detail >= 0 ? detail : -detail;\n      if (absD > yCore) {\n        const int boost = ((absD - yCore) * ySharp + 32) >> 6;\n        out = detail >= 0 ? base + boost : base - boost;\n      }\n    }\n\n    int lo = min5 - yOver;\n    int hi = max5 + yOver;\n    dst[x] = pianoClampU8(out, lo, hi);\n  }\n}\n\n#ifdef __ARM_NEON\nstatic inline void pianoNv12PolishYRowNeon(const uint8_t *prev, const uint8_t *curr, const uint8_t *next,\n                                           uint8_t *dst, uint32_t width, const PianoNv12PolishParams *p)\n{\n  dst[0] = curr[0];\n  uint32_t x = 1;\n  const int16x8_t vZero = vdupq_n_s16(0);\n  const int16x8_t v255 = vdupq_n_s16(255);\n  const int16x8_t vDenMax = vdupq_n_s16((int16_t)p->yDenoiseMax);\n  const int16x8_t vLim = vdupq_n_s16((int16_t)p->yLimit);\n  const int16x8_t vSharp = vdupq_n_s16((int16_t)p->ySharpen);\n  const int16x8_t vCore = vdupq_n_s16((int16_t)p->yCoring);\n  const int16x8_t vOver = vdupq_n_s16((int16_t)p->yOvershoot);\n  const int doDen = p->yDenoiseMax > 0;\n  const int doSharp = p->ySharpen > 0;\n\n  for (; x + 8 <= width - 1; x += 8) {\n    const uint8x8_t vc8 = vld1_u8(curr + x);\n    const uint8x8_t vl8 = vld1_u8(curr + x - 1);\n    const uint8x8_t vr8 = vld1_u8(curr + x + 1);\n    const uint8x8_t vu8 = vld1_u8(prev + x);\n    const uint8x8_t vd8 = vld1_u8(next + x);\n\n    const uint8x8_t vmean8 = vrhadd_u8(vrhadd_u8(vl8, vr8), vrhadd_u8(vu8, vd8));\n    const uint8x8_t vspan8 = vmax_u8(vmax_u8(vabd_u8(vc8, vl8), vabd_u8(vc8, vr8)),\n                                     vmax_u8(vabd_u8(vc8, vu8), vabd_u8(vc8, vd8)));\n    const uint8x8_t vmin8 = vmin_u8(vc8, vmin_u8(vmin_u8(vl8, vr8), vmin_u8(vu8, vd8)));\n    const uint8x8_t vmax8 = vmax_u8(vc8, vmax_u8(vmax_u8(vl8, vr8), vmax_u8(vu8, vd8)));\n\n    const int16x8_t vc = vreinterpretq_s16_u16(vmovl_u8(vc8));\n    const int16x8_t vmean = vreinterpretq_s16_u16(vmovl_u8(vmean8));\n    int16x8_t vbase = vc;\n\n    if (doDen) {\n      const int16x8_t vspan = vreinterpretq_s16_u16(vmovl_u8(vspan8));\n      const int16x8_t vroom = vmaxq_s16(vsubq_s16(vLim, vspan), vZero);\n      const int16x8_t vw = vminq_s16(vaddq_s16(vroom, vroom), vDenMax);\n      const int16x8_t vdiff = vsubq_s16(vmean, vc);\n      vbase = vaddq_s16(vc, vrshrq_n_s16(vmulq_s16(vdiff, vw), 6));\n    }\n\n    int16x8_t vout = vbase;\n    if (doSharp) {\n      const int16x8_t vdet = vsubq_s16(vbase, vmean);\n      const int16x8_t vabs = vabsq_s16(vdet);\n      const int16x8_t veff = vmaxq_s16(vsubq_s16(vabs, vCore), vZero);\n      const int16x8_t vboost = vrshrq_n_s16(vmulq_s16(veff, vSharp), 6);\n      const uint16x8_t vneg = vcltzq_s16(vdet);\n      const int16x8_t vsigned = vbslq_s16(vneg, vnegq_s16(vboost), vboost);\n      vout = vaddq_s16(vbase, vsigned);\n    }\n\n    const int16x8_t vlo = vmaxq_s16(vsubq_s16(vreinterpretq_s16_u16(vmovl_u8(vmin8)), vOver), vZero);\n    const int16x8_t vhi = vminq_s16(vaddq_s16(vreinterpretq_s16_u16(vmovl_u8(vmax8)), vOver), v255);\n    vout = vminq_s16(vmaxq_s16(vout, vlo), vhi);\n    vst1_u8(dst + x, vqmovun_s16(vout));\n  }\n  if (x < width - 1) pianoNv12PolishYRowScalar(prev, curr, next, dst, x, width - 1, p);\n  dst[width - 1] = curr[width - 1];\n}\n#endif\n\nstatic inline void pianoNv12PolishYRows(const uint8_t *src, size_t srcStride,\n                                        uint8_t *dst, size_t dstStride,\n                                        uint32_t width, uint32_t height,\n                                        uint32_t yStart, uint32_t yEnd,\n                                        const PianoNv12PolishParams *p)\n{\n  if (width < 3 || height < 3) {\n    for (uint32_t y = yStart; y < yEnd; ++y) memcpy(dst + (size_t)y * dstStride, src + (size_t)y * srcStride, width);\n    return;\n  }\n  for (uint32_t y = yStart; y < yEnd; ++y) {\n    const uint8_t *curr = src + (size_t)y * srcStride;\n    uint8_t *out = dst + (size_t)y * dstStride;\n    if (y == 0 || y == height - 1) {\n      memcpy(out, curr, width);\n      continue;\n    }\n    const uint8_t *prev = curr - srcStride;\n    const uint8_t *next = curr + srcStride;\n#ifdef __ARM_NEON\n    pianoNv12PolishYRowNeon(prev, curr, next, out, width, p);\n#else\n    out[0] = curr[0];\n    pianoNv12PolishYRowScalar(prev, curr, next, out, 1, width - 1, p);\n    out[width - 1] = curr[width - 1];\n#endif\n  }\n}\n\nstatic inline void pianoNv12PolishUvRowScalar(const uint8_t *prev, const uint8_t *curr, const uint8_t *next,\n                                              uint8_t *dst, uint32_t xStart, uint32_t xEnd,\n                                              const PianoNv12PolishParams *p)\n{\n  const int uvDenMax = p->uvDenoiseMax;\n  const int uvLim = p->uvLimit;\n  for (uint32_t x = xStart; x < xEnd; ++x) {\n    const int c = curr[x], l = curr[x - 2], r = curr[x + 2], u = prev[x], d = next[x];\n    const int mean = (((l + r + 1) >> 1) + ((u + d + 1) >> 1) + 1) >> 1;\n    int dl = c - l; if (dl < 0) dl = -dl;\n    int dr = c - r; if (dr < 0) dr = -dr;\n    int du = c - u; if (du < 0) du = -du;\n    int dd = c - d; if (dd < 0) dd = -dd;\n    int span = dl > dr ? dl : dr;\n    if (du > span) span = du;\n    if (dd > span) span = dd;\n    int out = c;\n    if (span < uvLim) {\n      int w = (uvLim - span) << 1;\n      if (w > uvDenMax) w = uvDenMax;\n      out = c + pianoRshr6((mean - c) * w);\n    }\n    dst[x] = pianoClampU8(out, 0, 255);\n  }\n}\n\n#ifdef __ARM_NEON\nstatic inline void pianoNv12PolishUvRowNeon(const uint8_t *prev, const uint8_t *curr, const uint8_t *next,\n                                            uint8_t *dst, uint32_t width, const PianoNv12PolishParams *p)\n{\n  dst[0] = curr[0];\n  dst[1] = curr[1];\n  uint32_t x = 2;\n  const int16x8_t vZero = vdupq_n_s16(0);\n  const int16x8_t v255 = vdupq_n_s16(255);\n  const int16x8_t vDenMax = vdupq_n_s16((int16_t)p->uvDenoiseMax);\n  const int16x8_t vLim = vdupq_n_s16((int16_t)p->uvLimit);\n  for (; x + 8 <= width - 2; x += 8) {\n    const uint8x8_t vc8 = vld1_u8(curr + x);\n    const uint8x8_t vl8 = vld1_u8(curr + x - 2);\n    const uint8x8_t vr8 = vld1_u8(curr + x + 2);\n    const uint8x8_t vu8 = vld1_u8(prev + x);\n    const uint8x8_t vd8 = vld1_u8(next + x);\n    const uint8x8_t vmean8 = vrhadd_u8(vrhadd_u8(vl8, vr8), vrhadd_u8(vu8, vd8));\n    const uint8x8_t vspan8 = vmax_u8(vmax_u8(vabd_u8(vc8, vl8), vabd_u8(vc8, vr8)),\n                                     vmax_u8(vabd_u8(vc8, vu8), vabd_u8(vc8, vd8)));\n    const int16x8_t vc = vreinterpretq_s16_u16(vmovl_u8(vc8));\n    const int16x8_t vmean = vreinterpretq_s16_u16(vmovl_u8(vmean8));\n    const int16x8_t vspan = vreinterpretq_s16_u16(vmovl_u8(vspan8));\n    const int16x8_t vroom = vmaxq_s16(vsubq_s16(vLim, vspan), vZero);\n    const int16x8_t vw = vminq_s16(vaddq_s16(vroom, vroom), vDenMax);\n    int16x8_t vout = vaddq_s16(vc, vrshrq_n_s16(vmulq_s16(vsubq_s16(vmean, vc), vw), 6));\n    vout = vminq_s16(vmaxq_s16(vout, vZero), v255);\n    vst1_u8(dst + x, vqmovun_s16(vout));\n  }\n  if (x < width - 2) pianoNv12PolishUvRowScalar(prev, curr, next, dst, x, width - 2, p);\n  dst[width - 2] = curr[width - 2];\n  dst[width - 1] = curr[width - 1];\n}\n#endif\n\nstatic inline void pianoNv12PolishUvRows(const uint8_t *src, size_t srcStride,\n                                         uint8_t *dst, size_t dstStride,\n                                         uint32_t width, uint32_t chromaHeight,\n                                         uint32_t yStart, uint32_t yEnd,\n                                         const PianoNv12PolishParams *p)\n{\n  if (p->uvDenoiseMax <= 0 || width < 6 || chromaHeight < 3) {\n    for (uint32_t y = yStart; y < yEnd; ++y) memcpy(dst + (size_t)y * dstStride, src + (size_t)y * srcStride, width);\n    return;\n  }\n  for (uint32_t y = yStart; y < yEnd; ++y) {\n    const uint8_t *curr = src + (size_t)y * srcStride;\n    uint8_t *out = dst + (size_t)y * dstStride;\n    if (y == 0 || y == chromaHeight - 1) {\n      memcpy(out, curr, width);\n      continue;\n    }\n    const uint8_t *prev = curr - srcStride;\n    const uint8_t *next = curr + srcStride;\n#ifdef __ARM_NEON\n    pianoNv12PolishUvRowNeon(prev, curr, next, out, width, p);\n#else\n    out[0] = curr[0];\n    out[1] = curr[1];\n    pianoNv12PolishUvRowScalar(prev, curr, next, out, 2, width - 2, p);\n    out[width - 2] = curr[width - 2];\n    out[width - 1] = curr[width - 1];\n#endif\n  }\n}\n\ntypedef struct {\n  const uint8_t *sy, *suv;\n  uint8_t *dy, *duv;\n  size_t sys, dys, suvs, duvs;\n  uint32_t width, height;\n  PianoNv12PolishParams params;\n} PianoNv12PolishJob;\n\nenum { kPianoNv12PolishStrips = 4 };\n\nstatic inline void pianoNv12PolishStrip(void *ctx, size_t index)\n{\n  const PianoNv12PolishJob *j = (const PianoNv12PolishJob *)ctx;\n  const uint32_t y0 = (uint32_t)(index * j->height / kPianoNv12PolishStrips);\n  const uint32_t y1 = (uint32_t)((index + 1) * j->height / kPianoNv12PolishStrips);\n  pianoNv12PolishYRows(j->sy, j->sys, j->dy, j->dys, j->width, j->height, y0, y1, &j->params);\n  const uint32_t ch = j->height / 2;\n  const uint32_t c0 = (uint32_t)(index * ch / kPianoNv12PolishStrips);\n  const uint32_t c1 = (uint32_t)((index + 1) * ch / kPianoNv12PolishStrips);\n  pianoNv12PolishUvRows(j->suv, j->suvs, j->duv, j->duvs, j->width, ch, c0, c1, &j->params);\n}\n\nstatic inline void pianoNv12PolishParallel(const uint8_t *sy, size_t sys, const uint8_t *suv, size_t suvs,\n                                           uint8_t *dy, size_t dys, uint8_t *duv, size_t duvs,\n                                           uint32_t width, uint32_t height, uint32_t gain, uint32_t gainUnit)\n{\n  const PianoNv12PolishParams params = pianoNv12PolishParams(gain, gainUnit);\n#ifdef __APPLE__\n  if (height >= 240) {\n    PianoNv12PolishJob job = {sy, suv, dy, duv, sys, dys, suvs, duvs, width, height, params};\n    dispatch_apply_f(kPianoNv12PolishStrips, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), &job, pianoNv12PolishStrip);\n    return;\n  }\n#endif\n  pianoNv12PolishYRows(sy, sys, dy, dys, width, height, 0, height, &params);\n  pianoNv12PolishUvRows(suv, suvs, duv, duvs, width, height / 2, 0, height / 2, &params);\n}\n')
    (src_stage / 'nv12_polish_host.c').write_text('#include <assert.h>\n#include <math.h>\n#include <stdint.h>\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include "PianoNv12Polish.h"\n\nstatic uint32_t lcg(uint32_t *s) { *s = *s * 1664525u + 1013904223u; return *s; }\n\nint main(void) {\n  const uint32_t W = 64, H = 48;\n  uint8_t *sy = malloc(W * H), *suv = malloc(W * (H / 2));\n  uint8_t *dy = malloc(W * H), *duv = malloc(W * (H / 2));\n\n  // 1. Flat frame invariant at both daylight (1x) and high ISO (64x)\n  memset(sy, 128, W * H);\n  memset(suv, 128, W * (H / 2));\n  for (uint32_t g = 32; g <= 2048; g *= 8) {\n    memset(dy, 0, W * H);\n    memset(duv, 0, W * (H / 2));\n    pianoNv12PolishParallel(sy, W, suv, W, dy, W, duv, W, W, H, g, 32);\n    for (uint32_t i = 0; i < W * H; ++i) assert(dy[i] == 128);\n    for (uint32_t i = 0; i < W * (H / 2); ++i) assert(duv[i] == 128);\n  }\n\n  // 2. Soft ramp edge sharpens cleanly without excessive overshoot at 1x gain\n  for (uint32_t y = 0; y < H; ++y) {\n    for (uint32_t x = 0; x < W; ++x) {\n      uint8_t v = x < 30 ? 40 : x == 30 ? 80 : x == 31 ? 160 : 200;\n      sy[y * W + x] = v;\n    }\n  }\n  pianoNv12PolishParallel(sy, W, suv, W, dy, W, duv, W, W, H, 32, 32);\n  // Dark side of edge (x=30) drops toward 40, bright side (x=31) rises toward 200\n  uint8_t darkEdge = dy[24 * W + 30], brightEdge = dy[24 * W + 31];\n  assert(darkEdge < 80 && darkEdge >= 32);\n  assert(brightEdge > 160 && brightEdge <= 208);\n  // Flat plateaus far from edge untouched\n  assert(dy[24 * W + 10] == 40 && dy[24 * W + 50] == 200);\n\n  // 3. High-ISO (64x) noise reduction on flat noisy field, while preserving strong edge\n  uint32_t seed = 0x12345678u;\n  for (uint32_t y = 0; y < H; ++y) {\n    for (uint32_t x = 0; x < W; ++x) {\n      int n = (int)(lcg(&seed) % 15) - 7;\n      int base = x < 32 ? 120 : 210;\n      sy[y * W + x] = (uint8_t)(base + n);\n    }\n  }\n  for (uint32_t y = 0; y < H / 2; ++y) {\n    for (uint32_t x = 0; x < W; ++x) {\n      int n = (int)(lcg(&seed) % 13) - 6;\n      suv[y * W + x] = (uint8_t)(128 + n);\n    }\n  }\n  pianoNv12PolishParallel(sy, W, suv, W, dy, W, duv, W, W, H, 2048, 32);\n  double varIn = 0, varOut = 0, uvIn = 0, uvOut = 0;\n  int cnt = 0, uvcnt = 0;\n  for (uint32_t y = 2; y < H - 2; ++y) {\n    for (uint32_t x = 2; x < 28; ++x) {\n      double a = (double)sy[y * W + x] - 120.0;\n      double b = (double)dy[y * W + x] - 120.0;\n      varIn += a * a; varOut += b * b; ++cnt;\n    }\n  }\n  for (uint32_t y = 2; y < H / 2 - 2; ++y) {\n    for (uint32_t x = 4; x < W - 4; ++x) {\n      double a = (double)suv[y * W + x] - 128.0;\n      double b = (double)duv[y * W + x] - 128.0;\n      uvIn += a * a; uvOut += b * b; ++uvcnt;\n    }\n  }\n  assert(varOut < varIn * 0.65);\n  assert(uvOut < uvIn * 0.55);\n  // Strong step edge at x=31/32 still sharp (> 70 jump)\n  assert((int)dy[24 * W + 32] - (int)dy[24 * W + 31] > 70);\n\n  // 4. Padded stride > width (non-contiguous rows) safety under ASan\n  const uint32_t S = 80;\n  uint8_t *psy = malloc(S * H), *pdy = malloc(S * H);\n  uint8_t *psuv = malloc(S * (H / 2)), *pduv = malloc(S * (H / 2));\n  memset(psy, 0xaa, S * H); memset(pdy, 0x55, S * H);\n  memset(psuv, 0xbb, S * (H / 2)); memset(pduv, 0x66, S * (H / 2));\n  for (uint32_t y = 0; y < H; ++y) memcpy(psy + y * S, sy + y * W, W);\n  for (uint32_t y = 0; y < H / 2; ++y) memcpy(psuv + y * S, suv + y * W, W);\n  pianoNv12PolishParallel(psy, S, psuv, S, pdy, S, pduv, S, W, H, 1024, 32);\n  for (uint32_t y = 0; y < H; ++y) {\n    for (uint32_t x = W; x < S; ++x) assert(pdy[y * S + x] == 0x55);\n  }\n  for (uint32_t y = 0; y < H / 2; ++y) {\n    for (uint32_t x = W; x < S; ++x) assert(pduv[y * S + x] == 0x66);\n  }\n\n  free(sy); free(suv); free(dy); free(duv);\n  free(psy); free(pdy); free(psuv); free(pduv);\n  printf("PASS nv12_polish_host: flat OK, edge (%u->%u), high-ISO var %.1f->%.1f (UV %.1f->%.1f), stride OK\\n",\n         darkEdge, brightEdge, varIn / cnt, varOut / cnt, uvIn / uvcnt, uvOut / uvcnt);\n  return 0;\n}\n')
    host_bin = OUT / 'nv12_polish_host'
    run(['clang', '-O2', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined',
         '-I', src_stage, src_stage / 'nv12_polish_host.c', '-lm', '-o', host_bin])
    run([host_bin])

    old_inc = '#include "CameraOutput.h"'
    new_inc = '#include "CameraOutput.h"\n#include "PianoNv12Polish.h"'
    assert ext_m.count(old_inc) == 1
    ext_m = ext_m.replace(old_inc, new_inc, 1)

    old_copy = (
        '  pianoCopyRows(y, frame->stride, CVPixelBufferGetBaseAddressOfPlane(pb, 0), CVPixelBufferGetBytesPerRowOfPlane(pb, 0),\n'
        '                frame->width, frame->height);\n'
        '  pianoCopyRows(uv, frame->stride, CVPixelBufferGetBaseAddressOfPlane(pb, 1), CVPixelBufferGetBytesPerRowOfPlane(pb, 1),\n'
        '                frame->width, frame->height / 2);'
    )
    new_copy = (
        '  pianoNv12PolishParallel(y, frame->stride, uv, frame->stride,\n'
        '                          CVPixelBufferGetBaseAddressOfPlane(pb, 0), CVPixelBufferGetBytesPerRowOfPlane(pb, 0),\n'
        '                          CVPixelBufferGetBaseAddressOfPlane(pb, 1), CVPixelBufferGetBytesPerRowOfPlane(pb, 1),\n'
        '                          frame->width, frame->height, frame->gain, frame->gainUnit);'
    )
    assert ext_m.count(old_copy) == 1
    ext_m = ext_m.replace(old_copy, new_copy, 1)

    (src_stage / 'PianoCameraExtension.m').write_text(ext_m)

    obj = OUT / 'PianoCameraExtension.o'
    run([
        CC,
        '-target', 'arm64-apple-macos14.0',
        '-isysroot', SDK,
        '-O3', '-Wall', '-Wextra',
        '-Wno-unused-parameter', '-Wno-deprecated-declarations',
        '-fobjc-arc', '-fblocks',
        '-I', src_stage,
        '-I', ext_src,
        '-I', cam_src,
        '-I', drv_src,
        '-c', src_stage / 'PianoCameraExtension.m',
        '-o', obj,
    ])
    print(f'  [OK] Compiled {obj.name} ({obj.stat().st_size} B)')

    bundle_dir = OUT / 'install/usr/local/libexec' / BUNDLE_NAME
    macos_dir = bundle_dir / 'Contents/MacOS'
    macos_dir.mkdir(parents=True)
    binary = macos_dir / EXEC_NAME

    run([
        LD,
        '-arch', 'arm64',
        '-platform_version', 'macos', '14.0', '26.1',
        '-syslibroot', SDK,
        '-adhoc_codesign',
        '-o', binary,
        obj,
        '-framework', 'CoreMediaIO',
        '-framework', 'CoreMedia',
        '-framework', 'CoreVideo',
        '-framework', 'IOSurface',
        '-framework', 'CoreGraphics',
        '-framework', 'Accelerate',
        '-framework', 'Foundation',
        '-framework', 'CoreFoundation',
        '-framework', 'IOKit',
        '-lobjc', '-lSystem',
    ])
    binary.chmod(0o755)
    print(f'  [OK] Linked {binary.name} ({binary.stat().st_size} B)')

    print('\n=== 3. Packaging Bundle Info.plist, Entitlements, Ad-hoc+DER Signature & LaunchDaemon ===')
    info = {
        'CFBundleDevelopmentRegion': 'en',
        'CFBundleDisplayName': 'Piano Camera',
        'CFBundleExecutable': EXEC_NAME,
        'CFBundleIdentifier': BUNDLE_ID,
        'CFBundleInfoDictionaryVersion': '6.0',
        'CFBundleName': EXEC_NAME,
        'CFBundlePackageType': 'SYSX',
        'CFBundleShortVersionString': '1.0.0',
        'CFBundleVersion': '1',
        'CFBundleSupportedPlatforms': ['MacOSX'],
        'LSMinimumSystemVersion': '14.0',
        'NSSystemExtensionUsageDescription': 'Provides the built-in front and rear cameras on Xiaomi Pad 8 Pro.',
        'CMIOExtension': {
            'CMIOExtensionMachServiceName': BUNDLE_ID,
        },
    }
    (bundle_dir / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))

    entitlements = {
        'com.unixnu.piano-camera.client': True,
        'com.apple.private.cmio.extension.configuration': True,
        'com.apple.private.tcc.manager.check-by-audit-token': ['kTCCServiceCamera'],
        'com.apple.systemstatus.publisher.domains': ['media'],
    }
    cdhash, signed_len, cd_bytes = sign_bundle_adhoc_der(bundle_dir, EXEC_NAME, BUNDLE_ID, entitlements)
    assert has_der(binary.read_bytes()), 'has_der() failed on signed binary!'
    print(f'  [SIGNED] {EXEC_NAME}: {signed_len} B, cdhash={cdhash}, has_der=True')

    # Verify with macho-inventory (the exact tool used to build kernel.macho.trustcache)
    r_inv = subprocess.run([str(MACHO_INVENTORY), str(bundle_dir)], capture_output=True, check=True)
    assert r_inv.stdout.startswith(b'MACHINV1'), 'Unexpected macho-inventory header'
    assert cd_bytes in r_inv.stdout, f'macho-inventory CodeDirectory mismatch vs {cdhash}!'
    print(f'  [macho-inventory] PASS: exact CodeDirectory & CDHash {cdhash} verified!')

    # On-demand CoreMediaIO LaunchDaemon plist (exact OnePlus/macOS 27.3 mechanism; desktop.py relocates /usr/local/libexec -> /opt/erhai/libexec)
    ld_plist = OUT / 'install/Library/LaunchDaemons' / f'{BUNDLE_ID}.plist'
    ld_plist.parent.mkdir(parents=True, exist_ok=True)
    plist_obj = {
        'EnablePressuredExit': True,
        'GroupName': '_cmiodalassistants',
        'Label': BUNDLE_ID,
        'LaunchEvents': {
            'com.apple.cmio.registerassistantservice.system-extensions.matching': {
                BUNDLE_ID: {
                    'CMIOExtensionBundleIdentifier': BUNDLE_ID,
                }
            }
        },
        'MachServices': {
            BUNDLE_ID: True,
        },
        'POSIXSpawnType': 'Interactive',
        'ProgramArguments': [
            f'/usr/local/libexec/{BUNDLE_NAME}/Contents/MacOS/{EXEC_NAME}',
        ],
        'UserName': '_cmiodalassistants',
    }
    ld_plist.write_bytes(plistlib.dumps(plist_obj))
    ld_plist.chmod(0o644)
    print(f'  [OK] Staged LaunchDaemon plist: {ld_plist}')
    print('\n=== PIANO CAMERA EXTENSION CROSS-COMPILE & DER-SIGN PASSED! ===')


if __name__ == '__main__':
    main()
