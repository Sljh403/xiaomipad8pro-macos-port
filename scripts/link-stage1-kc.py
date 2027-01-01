#!/usr/bin/env python3
"""Link a safe Stage 1 macOS 27.3 (26C62) kernel collection for Xiaomi Pad 8 Pro (piano)
using yzddmr6's prebuilt SM8750 kernel.macho + ONLY the 5 board-agnostic SM8750 drivers."""
import json
import os
import plistlib
import runpy
import struct
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ONEPLUS = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'onepluspad-2pro-macos'
SUPPORT = ONEPLUS / 'tools/build-support'
KC_DIR = SUPPORT / 'kc'
KEEP = ONEPLUS / 'kernel/config/desktop-kc-keep.txt'
PREBUILT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-port/work/prebuilt-kernel'
BASE_KC = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-port/work/driver-inputs/desktop_collection.bin'
OUT_DIR = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work')) / 'piano-port/work/out'
CONTAINER_BUILD = Path('/build')

# Strict Stage 1 safe list: ZERO OnePlus erhai board hardware drivers!
SAFE_MODULES = (
    ('ARMPlatformStandIn', PREBUILT / 'native-kexts/ARMPlatformStandIn.json'),
    ('NativeUfs',          PREBUILT / 'persistent-kexts/NativeUfs.json'),
    ('NativeRamBlock',     PREBUILT / 'native-kexts/NativeRamBlock.json'),
    ('NativeGopDisplay',   PREBUILT / 'native-kexts/NativeGopDisplay.json'),
    ('SoftwareAES',        PREBUILT / 'native-kexts/SoftwareAES.json'),
)

def local(path):
    return PREBUILT / Path(path).relative_to(CONTAINER_BUILD)

def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    kernel = PREBUILT / 'builder/out/k27/kernel.macho'
    target = OUT_DIR / 'kernelcollection-piano-stage1.bin'
    log_path = OUT_DIR / 'collection-piano-stage1.log'

    collection_mod = runpy.run_path(str(SUPPORT / 'collection.py'))
    identity = runpy.run_path(str(ONEPLUS / 'tools/project_identity.py'))
    keep = KEEP.read_text().split()

    raw_specs = [path for _, path in SAFE_MODULES]
    copyrights = collection_mod['load_copyrights'](raw_specs, ONEPLUS / 'drivers')

    with tempfile.TemporaryDirectory(dir=OUT_DIR, prefix='.stage1-kc-') as tmp:
        staging = Path(tmp)
        normalized = staging / 'desktop_collection.normalized.bin'
        subprocess.run([sys.executable, str(SUPPORT / 'normalize-bluetooth-codeless.py'),
                        str(BASE_KC), str(normalized)], check=True)

        descriptors = [json.loads(p.read_text()) for p in raw_specs]
        identifiers = {d['bundle'] for d in descriptors}
        staged_specs = []
        for spec in descriptors:
            spec['copyright'] = copyrights[spec['bundle']]['copyright']
            spec['version'] = identity['version']()
            for dep in list(spec.get('libraries', {})):
                if dep in identifiers:
                    spec['libraries'][dep] = identity['version']()
            if 'objects' in spec:
                objs = [str(local(p)) for p in json.loads(local(spec['objects']).read_text())]
                print(f'[{spec["name"]}] objects: {[Path(o).name for o in objs]}')
                listing = staging / (spec['name'] + '.objects.json')
                listing.write_text(json.dumps(objs))
                spec['objects'] = str(listing)
            out_spec = staging / (spec['name'] + '.json')
            out_spec.write_text(json.dumps(spec))
            staged_specs.append(out_spec)

        # Evict any kept Apple kexts whose __TEXT_EXEC overlaps our larger kernel
        collection_mod['evict'](normalized, kernel, keep, descriptors)

        # Write segment layout from pins/kernel-build.lock.toml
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
        print('Running kc-build273.py ...')
        with log_path.open('w') as report:
            res = subprocess.run(cmd, env=env, stdout=report, stderr=subprocess.STDOUT)
        log_text = log_path.read_text()
        if res.returncode != 0:
            print('=== kc-build273.py FAILED ===')
            print('\n'.join(log_text.splitlines()[-60:]))
            sys.exit(res.returncode)

        for line in log_text.splitlines():
            if 'problem slots' in line:
                print('VTABLE:', line)
                if not line.endswith(': 0 problem slots'):
                    raise ValueError(line)
            elif any(k in line for k in ('AMFI _PAGE_SHIFT_CONST', 'Sandbox _sysctlbyname', 'Wrote ', 'Native ', 'ERROR', 'WARN')):
                print('LOG:', line)

        compacted = staging / 'collection.compact.bin'
        subprocess.run([sys.executable, str(SUPPORT / 'compact-kc-linkedit.py'),
                        str(candidate), str(compacted)], check=True)
        compacted.replace(candidate)

        # Readback verification + DarwinBoot header cpusubtype check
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
        if expected - set(kc.entries):
            raise ValueError(f'Missing native entries: {expected - set(kc.entries)}')
        segs = sorted((s['va'], s['va'] + s['size'], bundle, s['name'])
                      for bundle in kc.entries
                      for s in kc.macho(bundle)['segments'] if s['size'] and s['name'] != '__LINKEDIT')
        for left, right in zip(segs, segs[1:]):
            if left[1] > right[0]:
                raise ValueError(f'Overlapping segments {left} and {right}')

        outer_cputype, outer_cpusub, outer_ftype, _, _, outer_flags = struct.unpack_from('<6I', data, 4)
        koff = kc.entries['com.apple.kernel']['fileoff']
        k_cputype, k_cpusub, k_ftype, _, _, k_flags = struct.unpack_from('<6I', data, koff + 4)
        print(f'=== VERIFY OK ===')
        print(f'Entries: {len(kc.entries)}, Private segments: {len(segs)}, Size: {len(data)} bytes ({len(data)/(1<<20):.2f} MiB)')
        print(f'Outer header:  cputype={outer_cputype:#x} cpusubtype={outer_cpusub:#x} filetype={outer_ftype} flags={outer_flags:#x}')
        print(f'Kernel header: cputype={k_cputype:#x} cpusubtype={k_cpusub:#x} filetype={k_ftype} flags={k_flags:#x} (fileoff={koff:#x})')
        print(f'DarwinBoot exact cpusubtype match: {outer_cpusub == k_cpusub}')
        candidate.with_suffix('.natives.json').replace(target.with_suffix('.natives.json'))
        candidate.replace(target)
        print(f'WROTE: {target}')

if __name__ == '__main__':
    main()
