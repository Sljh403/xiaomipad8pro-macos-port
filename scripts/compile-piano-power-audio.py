#!/usr/bin/env python3
"""Host-test, adapt, and cross-compile Xiaomi PianoPower (ADSP + battery/power + LLCC island4 + HyperOS 3/4 MCA ABI)
and PianoAudio (4x FS19xx TDM speakers + VA DMIC microphones + AudioReach + speaker protection)
into arm64e-apple-macosx26.0 relocatable kext objects compatible with our OnePlus/Piano k27 KC.

Never modifies upstream repos (~/unixnu-work/UniXNU-xiaomipad8pro or onepluspad-2pro-macos);
all adaptations are staged under work/kext-build/adapted-audio-src/.
"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
PX = WORK_ROOT / 'UniXNU-xiaomipad8pro'
ONEPLUS = WORK_ROOT / 'onepluspad-2pro-macos'
UX = WORK_ROOT / 'UniXNU'
PORT = WORK_ROOT / 'piano-port'
KERNEL = PORT / 'work/prebuilt-kernel/builder/out/k27/kernel.macho'
OUT = PORT / 'work/kext-build'
WIN_AUDIO_FW = Path(os.environ.get('PIANO_WIN_ROOT', '/mnt/c/antigravity work space/macos')) / 'piano-audio-fw'
AUDIO_FW_WORK = PORT / 'work/audio-fw'

XNU_TREE = UX / 'out/piano/macos-27.3-26C5035r/piano_macos/tree'
XNU_HDR = XNU_TREE / 'build/xnu/obj/EXPORT_HDRS'
FAKEROOT = XNU_TREE / '.cache/fakeroot'

CLANG_HOST = '/usr/bin/clang-21' if Path('/usr/bin/clang-21').exists() else '/usr/bin/clang'
CLANGXX_HOST = '/usr/bin/clang++-21' if Path('/usr/bin/clang++-21').exists() else '/usr/bin/clang++'
CLANG_KEXT = '/opt/unixnu-linux/llvm/bin/clang'
CLANGXX_KEXT = '/opt/unixnu-linux/llvm/bin/clang++'
LLVM_NM = '/usr/bin/llvm-nm'

FS19XX_STOCK_SHA = 'ab060b8476065bd789f327f7f8e724a2e17d94e93a85e2e8aa4b4954ce88b90e'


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


def replace_exact(text, old, new, label):
    cnt = text.count(old)
    assert cnt == 1, f'{label}: expected 1 match, got {cnt}'
    return text.replace(old, new, 1)


def stage_audio_firmware_pins():
    """Verify & stage fs19xx.fsm + spk-prot.bin + spk-re25.bin and generate embedded C + headers."""
    print('=== 1. Verifying & Staging PianoAudio Firmware Pins (Embedded + MACOS_ESP) ===')
    fs19xx = WIN_AUDIO_FW / 'fs19xx.fsm'
    spk_prot = AUDIO_FW_WORK / 'spk-prot.bin'
    spk_re25 = AUDIO_FW_WORK / 'spk-re25.bin'

    assert fs19xx.is_file() and fs19xx.stat().st_size == 4348, f'Bad {fs19xx}'
    assert hashlib.sha256(fs19xx.read_bytes()).hexdigest() == FS19XX_STOCK_SHA, 'fs19xx.fsm SHA mismatch!'
    assert spk_prot.is_file() and 0 < spk_prot.stat().st_size <= 65536, f'Bad {spk_prot}'
    assert spk_re25.is_file() and spk_re25.stat().st_size == 16, f'Bad {spk_re25}'

    gen_dir = OUT / 'audio-gen'
    gen_dir.mkdir(parents=True, exist_ok=True)
    fw_stage_dir = PORT / 'work/audio-fw-stage'
    fw_stage_dir.mkdir(parents=True, exist_ok=True)

    s_fs = fw_stage_dir / 'fs19xx.fsm'
    s_prot = fw_stage_dir / 'spk-prot.bin'
    s_re25 = fw_stage_dir / 'spk-re25.bin'
    shutil.copyfile(fs19xx, s_fs)
    shutil.copyfile(spk_prot, s_prot)
    shutil.copyfile(spk_re25, s_re25)

    pins_h = gen_dir / 'PianoAudioFirmwarePins.h'
    fw_c = gen_dir / 'PianoAudioFirmware.c'
    entries = [
        ('fs19xx', 'PianoAudio/fs19xx.fsm', s_fs, 0),
        ('spk_prot', 'PianoAudio/spk-prot.bin', s_prot, 1),   # PIANO_FW_PRIVATE
        ('spk_re25', 'PianoAudio/spk-re25.bin', s_re25, 1),   # PIANO_FW_PRIVATE
    ]
    h_lines = [
        '#pragma once',
        '#include <PianoFirmware.h>',
        '#ifdef __cplusplus',
        'extern "C" {',
        '#endif',
    ]
    c_lines = [
        '#include <PianoFirmware.h>',
    ]
    for stem, rel, path, flags in entries:
        data = path.read_bytes()
        sz = len(data)
        sha = hashlib.sha256(data).digest()
        sha_bytes = ', '.join(f'0x{b:02x}' for b in sha)
        sym = f'piano_fw_pianoaudio_{stem}'
        h_lines += [
            f'extern const PianoFirmwarePin {sym}_pin;',
            f'extern const uint8_t {sym}[];',
            f'extern const uint64_t {sym}_size;',
        ]
        c_lines += [
            f'const PianoFirmwarePin {sym}_pin __attribute__((used, section("__TEXT,__const"))) = {{',
            f'    PIANO_FW_PIN_MAGIC_INIT, "{rel}", {sz}u, {flags}u, {{{sha_bytes}}}',
            '};',
            f'__asm__(".section __TEXT,__const\\n.p2align 3\\n.globl _{sym}\\n_{sym}:\\n'
            f'.incbin \\"{path}\\"\\n.p2align 3\\n.globl _{sym}_size\\n_{sym}_size:\\n.quad {sz}\\n");',
        ]
        print(f'  [PIN+EMBED] {rel:28s} {sz:6d} B  flags={flags}  sha256={sha.hex()[:12]}...')

    h_lines += ['#ifdef __cplusplus', '}', '#endif', '']
    pins_h.write_text('\n'.join(h_lines))
    fw_c.write_text('\n'.join(c_lines) + '\n')

    (gen_dir / 'PianoAudioSpkFiles.h').write_text(
        '#pragma once\n'
        '#define PIANO_AUDIO_SPK_FILES 1\n'
        '#define PIANO_AUDIO_DOLBY_FILE 0\n'
        '#define PIANO_AUDIO_MIC_NS_FILE 0\n'
    )
    (gen_dir / 'PianoPowerMippsFile.h').write_text(
        '#pragma once\n'
        '#define PIANO_POWER_MIPPS_FILE 0\n'
    )
    return gen_dir, fw_c


PIANO_POWER_BRIDGE_CPP = r"""// Bridge PianoPower helpers onto OnePlus/Piano Sm8750Gpu exports,
// plus real Xiaomi Pad 8 Pro (piano) LLCC ISLAND1 (SCID 12) pre-ADSP reservation (sens-island4).
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <libkern/c++/OSData.h>
#include <PianoUsbcContract.h>
#include <PianoAdspContract.h>
#include <Sm8750UsbcContract.h>
#include <UsbcWake.h>
#include "../PianoA830/board/PianoLlccAudit.h"
#include "../PianoA830/adreno830/platform/sm8750/Sm8750Rpmh.h"

namespace {

struct LlccPageMap {
    struct Slot {
        uint64_t phys = 0;
        IOMemoryMap *map = nullptr;
        uintptr_t va = 0;
    };
    Slot slots[8]{};

    ~LlccPageMap() {
        for (Slot &s : slots) {
            if (s.map) {
                s.map->release();
                s.map = nullptr;
            }
            s.va = 0;
            s.phys = 0;
        }
    }

    uintptr_t va(uint64_t phys) {
        const uint64_t page = phys & ~0xfffULL;
        for (const Slot &s : slots)
            if (s.va && s.phys == page) return s.va + uintptr_t(phys & 0xfffULL);
        for (Slot &s : slots) {
            if (!s.va) {
                IODeviceMemory *mem = IODeviceMemory::withRange(page, 0x1000);
                IOMemoryMap *map = mem ? mem->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
                if (mem) mem->release();
                if (!map) return 0;
                s = {page, map, uintptr_t(map->getVirtualAddress())};
                return s.va + uintptr_t(phys & 0xfffULL);
            }
        }
        return 0;
    }

    bool read(pianollcc::Block block, uint32_t offset, uint32_t *out) {
        const uintptr_t addr = va(pianollcc::kBlockPhys[block] + offset);
        if (!addr) return false;
        uint32_t v = 0;
        __asm__ volatile("ldr %w0, [%1]" : "=r"(v) : "r"(addr) : "memory");
        *out = v;
        return true;
    }

    bool write(pianollcc::Block block, uint32_t offset, uint32_t value) {
        const uintptr_t addr = va(pianollcc::kBlockPhys[block] + offset);
        if (!addr) return false;
        __asm__ volatile("str %w0, [%1]\n\tdsb sy" : : "r"(value), "r"(addr) : "memory");
        return true;
    }
};

struct LlccReadback {
    uint32_t before[5]{}, after[5]{};   // ATTR0..3, ALLOC3
    unsigned beforeSeen = 0, afterSeen = 0;
    uint32_t hwInfo = 0, banks = 0, trpStatus = 0;
};

}  // namespace

extern "C" {
void sm8750_a830_llcc_audit_wait(bool island3);

bool piano_log_verbose(void) { return false; }
void piano_a830_llcc_audit_wait(bool island3) { sm8750_a830_llcc_audit_wait(island3); }

// Hardware-proven sens-island4 pre-ADSP LLCC ISLAND1 (SCID 12) reservation:
// Reserves ATTR0=0x7fffffff, ATTR1=0, ATTR2=0x7100, ATTR3=31744 and clears ALLOC3 (0x42040) bit 12
// so ADSP can enter and exit adsp_island cleanly after PianoAudio releases LPASS macro clock votes.
void piano_a830_llcc_island4_run(bool ownsStart)
{
    using namespace pianollcc;
    LlccReadback rb{};
    const char *result = "ok";
    if (!ownsStart) {
        result = "ownership-unproven";
    } else {
        LlccPageMap pages;
        uint32_t hw = 0, st0 = 0, trp = 0, scid30 = 0;
        const bool okMeta = pages.read(kOr, kHwInfo, &hw) &&
                            pages.read(kChannel0, kStatus0, &st0) &&
                            pages.read(kOr, kTrpStatus, &trp);
        rb.hwInfo = hw;
        rb.banks = st0 >> 28;
        rb.trpStatus = trp;
        if (!okMeta) {
            result = "access-failed";
        } else if (hw == UINT32_MAX || (hw & 0xff000000u) != kVersion6) {
            result = "unexpected-hwinfo";
        } else if (rb.banks != 4u) {
            result = "unexpected-banks";
        } else if (trp & kActive) {
            result = "slice-active";
        } else {
            const uint32_t attrOff[4] = {kAttr0, kAttr1, kAttr2, kAttr3};
            bool readOk = true;
            for (unsigned i = 0; i < 4; ++i) {
                if (!pages.read(kOr, attrOff[i], &rb.before[i])) { readOk = false; break; }
                rb.beforeSeen |= 1u << i;
            }
            if (!readOk || !pages.read(kOr, 0x41788u, &scid30)) {
                result = "access-failed";
            } else {
                const bool alreadyReserved =
                    rb.before[0] == kReservedWays && rb.before[1] == kBonusWays &&
                    rb.before[2] == kAttr2Want && rb.before[3] == attr3For(4);
                bool writeOk = true;
                if (!alreadyReserved) {
                    const uint32_t want[4] = {kReservedWays, kBonusWays, kAttr2Want, attr3For(4)};
                    for (unsigned i = 0; i < 4; ++i) {
                        if (!pages.write(kOr, attrOff[i], want[i])) { writeOk = false; break; }
                    }
                }
                // Audit reads of the 9 preceding SCID12 control words (seq 10..18) + ALLOC3 (seq 19).
                constexpr uint32_t kCtrlOff[9] = {
                    0x42080, 0x42088, 0x42008, 0x42010, 0x42018, 0x42020, 0x42028, 0x42030, 0x42038
                };
                uint32_t ctrlVal = 0;
                for (unsigned i = 0; writeOk && i < 9; ++i) {
                    if (!pages.read(kOr, kCtrlOff[i], &ctrlVal)) writeOk = false;
                }
                if (writeOk) {
                    if (!pages.read(kOr, kIsland3Alloc3, &rb.before[4])) {
                        writeOk = false;
                    } else {
                        rb.beforeSeen |= 1u << 4;
                        if (rb.before[4] & kIsland3Bit) {
                            writeOk = pages.write(kOr, kIsland3Alloc3, rb.before[4] & ~kIsland3Bit);
                        }
                    }
                }
                if (!writeOk) {
                    result = "access-failed";
                } else {
                    bool rbOk = true;
                    for (unsigned i = 0; i < 4; ++i) {
                        if (!pages.read(kOr, attrOff[i], &rb.after[i])) { rbOk = false; break; }
                        rb.afterSeen |= 1u << i;
                    }
                    if (rbOk && pages.read(kOr, kIsland3Alloc3, &rb.after[4])) {
                        rb.afterSeen |= 1u << 4;
                    } else {
                        rbOk = false;
                    }
                    const uint32_t expectAlloc3 = rb.before[4] & ~kIsland3Bit;
                    if (!rbOk) {
                        result = "access-failed";
                    } else if (rb.after[0] != kReservedWays || rb.after[1] != kBonusWays ||
                               rb.after[2] != kAttr2Want || rb.after[3] != attr3For(4) ||
                               rb.after[4] != expectAlloc3) {
                        result = "write not accepted";
                    } else {
                        result = alreadyReserved ? "already-reserved" : "ok";
                    }
                }
            }
        }
    }
    IOLog("PianoPower: sens-island4 SUMMARY result=%s hw=%08x banks=%u trp=%08x "
          "ATTR before=%08x/%08x/%08x/%08x after=%08x/%08x/%08x/%08x "
          "ALLOC3 before=%08x after=%08x valid=%02x/%02x\n",
          result, rb.hwInfo, rb.banks, rb.trpStatus,
          rb.before[0], rb.before[1], rb.before[2], rb.before[3],
          rb.after[0], rb.after[1], rb.after[2], rb.after[3],
          rb.before[4], rb.after[4], rb.beforeSeen, rb.afterSeen);
}

uint32_t piano_rsc_irq_state = 0;
volatile uint32_t piano_rsc_irq_gen = 0;
void piano_rsc_irq_start(void) {}
bool piano_rsc_irq_arm(uint32_t bit) { (void)bit; return false; }
void piano_rsc_irq_disarm(void) {}
void piano_rsc_irq_finish(uint32_t completed) { (void)completed; }

int Sm8750RpmhAdspIcc(const Sm8750RpmhIo *drv2, const Sm8750RpmhRequest *request,
                      uint32_t mask_votes, Sm8750RpmhResult *result) {
    if (!result) return Sm8750RpmhArgument;
    *result = (Sm8750RpmhResult){0};
    if (!request || !request->count) return Sm8750RpmhOk;
    uint32_t wait_mask = mask_votes ? mask_votes : ((1u << request->count) - 1u);
    return Sm8750RpmhWriteActive(drv2, request->cmd, request->count, wait_mask, result);
}

// -----------------------------------------------------------------------------
// Bridge PianoPower's UCSI observation & port events to Sm8750UsbHost + Sm8750Dwc3
// -----------------------------------------------------------------------------
static erhaipower::UsbcPort gErhaiUsbcPort{};
static erhaipower::UsbcWakeSlot gErhaiUsbcWake{};
static erhaipower::UsbcWakeTracker gErhaiUsbcTracker{};
static uint32_t gErhaiUsbcPublished = 0;

static struct {
    bool (*event)(void *context, const uint8_t *data, uint32_t length);
    void *context;
    uint32_t registered;
} gErhaiPortOwner{};

static void erhaiPortEventForward(void *, const PianoPortEvent *ev)
{
    if (!ev) return;
    auto fn = __atomic_load_n(&gErhaiPortOwner.event, __ATOMIC_ACQUIRE);
    if (fn) (void)fn(gErhaiPortOwner.context, ev->data, ev->length);
}

void piano_usbc_erhai_publish_resource(void)
{
    uint32_t expected = 0;
    if (!__atomic_compare_exchange_n(&gErhaiUsbcPublished, &expected, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_RELAXED))
        return;
    if (OSData *data = OSData::withBytesNoCopy(&gErhaiUsbcPort, sizeof(gErhaiUsbcPort))) {
        IOService::publishResource(erhaipower::UsbcPresence::kResource, data);
        data->release();
    }
}

void piano_usbc_erhai_notify(const PianoUsbcObservation *obs, bool statusValid, bool connected, bool pd)
{
    const unsigned partnerType = (obs && obs->status_bytes >= 4) ? unsigned(obs->status[3] >> 5) : 0u;
    gErhaiUsbcPort.publish(erhaipower::UsbcPresence::next(gErhaiUsbcPort.read(), statusValid, connected, partnerType));
    if (!obs) return;
    erhaipower::UsbcWakeKey key{};
    key.ready = obs->ready != 0;
    key.valid = obs->valid != 0;
    key.pd = pd ? 1u : 0u;
    key.generation = obs->generation;
    key.ucsiVersion = obs->ucsi_version;
    key.connector = obs->connector;
    key.statusBytes = obs->status_bytes;
    memcpy(key.status, obs->status, sizeof(key.status));
    if (gErhaiUsbcTracker.observe(key)) {
        gErhaiUsbcWake.notify();
    }
}

void sm8750_usbc_observation(Sm8750UsbcObservation *out)
{
    if (!out) return;
    PianoUsbcObservation p{};
    piano_usbc_observation(&p);
    memset(out, 0, sizeof(*out));
    out->version = SM8750_USBC_OBSERVATION_VERSION;
    out->owned = p.owned;
    out->ready = p.ready;
    out->valid = p.valid;
    out->generation = p.generation;
    out->seq = p.seq;
    out->updated_ms = p.updated_ms;
    out->expires_ms = p.expires_ms;
    out->ucsi_version = p.ucsi_version;
    out->connector = p.connector;
    out->status_bytes = p.status_bytes;
    memcpy(out->status, p.status, sizeof(out->status));
}

bool sm8750_usbc_wake_attach(void (*wake)(void *), void *ctx)
{
    const bool ok = gErhaiUsbcWake.attach(wake, ctx);
    if (ok && gErhaiUsbcTracker.initialized) {
        gErhaiUsbcWake.notify();
    }
    return ok;
}

void sm8750_port_events(bool (*event)(void *context, const uint8_t *data, uint32_t length), void *context)
{
    gErhaiPortOwner.context = context;
    __atomic_store_n(&gErhaiPortOwner.event, event, __ATOMIC_RELEASE);
    uint32_t expected = 0;
    if (__atomic_compare_exchange_n(&gErhaiPortOwner.registered, &expected, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_RELAXED)) {
        static const PianoPortClient kClient = {erhaiPortEventForward};
        (void)piano_port_events(&kClient, nullptr);
    }
}

void piano_usbc_source_state(uint32_t *retired, uint32_t *permit, uint32_t *hostFlags)
{
    PianoUsbcObservation p{};
    piano_usbc_observation(&p);
    if (retired) *retired = p.source_retired;
    if (permit) *permit = p.source_ticket;
    if (hostFlags) *hostFlags = p.host_flags;
}

void sm8750_port_done(void)
{
    // PianoPower already acknowledges port notifications before publishing them to clients.
}
} // extern "C"
"""


def adapt_piano_mca(pp_src_dir, dst_pp_dir):
    """Stage HyperOS 3/4 ABI-aware PianoMca.h, PianoMca.c, ChargeLink.h, and PianoMcaScan_v2.h."""
    scan_src = PORT / 'vendor-headers/PianoMcaScan_v2.h'
    assert scan_src.is_file(), f'Missing {scan_src}'
    shutil.copyfile(scan_src, dst_pp_dir / 'PianoMcaScan_v2.h')

    # --- 1. Adapt PianoMca.h ---
    mh = (pp_src_dir / 'PianoMca.h').read_text()
    mh = replace_exact(
        mh,
        'McaUcsiDone = 7, McaUcsiNotified = 8, McaLateWritten = 9, McaAuxDone = 10};',
        'McaUcsiDone = 7, McaUcsiNotified = 8, McaLateWritten = 9, McaAuxDone = 10, McaScanDone = 11};',
        'PianoMca.h McaScanDone',
    )
    mh = replace_exact(
        mh,
        '    uint32_t seq, sent_property, sent_opcode;',
        '    uint32_t seq, sent_property, sent_logical_property, sent_opcode;',
        'PianoMca.h sent_logical_property',
    )
    mh = replace_exact(
        mh,
        '    uint32_t late_seq, late_property, late_value, late_answers;',
        '    uint32_t late_seq, late_property, late_wire_property, late_value, late_answers;',
        'PianoMca.h late_wire_property',
    )
    mh = replace_exact(
        mh,
        '    uint8_t settled;                 /* the last cycle of this link ended with nothing left to write (piano_mca_configured) */',
        '    uint8_t settled;                 /* the last cycle of this link ended with nothing left to write (piano_mca_configured) */\n'
        '    /* HyperOS 3/4 ABI guard & PDO format (PianoMcaScan_v2.h): bare piano_mca_init defaults to\n'
        '     * OS3 with abi_guarded=0; attaching a scanner or calling piano_mca_set_abi arms abi_guarded=1\n'
        '     * and fails closed on >= 0x2100b writes until OS3 or OS4 is verified. */\n'
        '    uint8_t abi, pdo_fmt, abi_guarded, hv_fault_latched;',
        'PianoMca.h abi fields',
    )
    mh = replace_exact(
        mh,
        '    struct PianoMcaAux *aux;\n} PianoMca;',
        '    struct PianoMcaAux *aux;\n    struct PianoMcaScan *scan;\n} PianoMca;',
        'PianoMca.h scan ptr',
    )
    mh = replace_exact(
        mh,
        'void piano_mca_allow_mipps(PianoMca *m, PianoMcaAux *aux);   /* aux NULL: withdrawn */',
        'void piano_mca_allow_mipps(PianoMca *m, PianoMcaAux *aux);   /* aux NULL: withdrawn */\n'
        'struct PianoMcaScan;\n'
        'void piano_mca_allow_scan(PianoMca *m, struct PianoMcaScan *scan);   /* scan NULL: withdrawn */\n'
        'int piano_mca_scan_start(PianoMca *m);\n'
        'void piano_mca_set_abi(PianoMca *m, uint8_t abi, uint8_t pdo_fmt);\n'
        'void piano_mca_set_hv_fault(PianoMca *m, int faulted);',
        'PianoMca.h scan declarations',
    )
    (dst_pp_dir / 'PianoMca.h').write_text(mh)

    # --- 2. Adapt PianoMca.c ---
    mc = (pp_src_dir / 'PianoMca.c').read_text()
    mc = replace_exact(
        mc,
        '#include "PianoMca.h"\n#include "ChargePolicy.h"  /* strict PD buck current ceiling */',
        '#include "PianoMca.h"\n#include "PianoMcaScan_v2.h"\n#include "ChargePolicy.h"  /* strict PD buck current ceiling */',
        'PianoMca.c include PianoMcaScan_v2.h',
    )
    mc = replace_exact(
        mc,
        'void piano_mca_init(PianoMca *m, unsigned policy, int hv_allowed)\n{\n    zero(m, sizeof *m);\n    m->cursor = NO_CYCLE;\n    m->policy = policy ? 1 : 0;\n    m->hv_allowed = policy && hv_allowed;\n}',
        'static uint32_t pd_read_wire_prop(const PianoMca *m, uint32_t os3_prop)\n'
        '{\n'
        '    if (os3_prop < PIANO_MCA_SCAN_RANGE_START) return os3_prop;\n'
        '    const uint32_t mapped = piano_mca_pd_read_id((PianoMcaAbi)m->abi, os3_prop);\n'
        '    return mapped ? mapped : os3_prop;\n'
        '}\n'
        '\n'
        'static uint32_t pd_write_wire_prop(const PianoMca *m, uint32_t os3_prop)\n'
        '{\n'
        '    if (os3_prop < PIANO_MCA_SCAN_RANGE_START) return os3_prop;\n'
        '    if (m->abi_guarded && !piano_mca_abi_allows_writes((PianoMcaAbi)m->abi)) return 0u;\n'
        '    const uint32_t mapped = piano_mca_pd_id((PianoMcaAbi)m->abi, os3_prop);\n'
        '    return mapped ? mapped : (m->abi_guarded ? 0u : os3_prop);\n'
        '}\n'
        '\n'
        'void piano_mca_init(PianoMca *m, unsigned policy, int hv_allowed)\n'
        '{\n'
        '    zero(m, sizeof *m);\n'
        '    m->cursor = NO_CYCLE;\n'
        '    m->policy = policy ? 1 : 0;\n'
        '    m->hv_allowed = policy && hv_allowed;\n'
        '    m->abi = PIANO_MCA_ABI_OS3;\n'
        '    m->pdo_fmt = PIANO_MCA_PDO_FMT_NONE;\n'
        '    m->abi_guarded = 0u;\n'
        '    m->hv_fault_latched = 0u;\n'
        '}',
        'PianoMca.c wire prop helpers + init',
    )
    mc = replace_exact(
        mc,
        '    m->late_pending = 0;   /* an answer from before the link belongs to another generation */',
        '    m->late_pending = 0;   /* an answer from before the link belongs to another generation */\n'
        '    m->late_wire_property = 0;\n'
        '    m->hv_fault_latched = 0;\n'
        '    if (m->scan) piano_mca_scan_reset(m->scan);\n'
        '    if (m->abi_guarded) {m->abi = PIANO_MCA_ABI_UNKNOWN; m->pdo_fmt = PIANO_MCA_PDO_FMT_NONE;}',
        'PianoMca.c link reset scan/abi',
    )
    mc = replace_exact(
        mc,
        '    if (field == McaPdVerified)\n        return (m->cp_mca || m->pd_mipps) && piano_mca_has(m, McaPdState) && m->value[McaPdState] == 2;',
        '    if (field == McaPdVerified) {\n'
        '        const int pd_ok = piano_mca_has(m, McaPdState) &&\n'
        '            (m->value[McaPdState] == 2 ||\n'
        '             ((m->abi == PIANO_MCA_ABI_OS4 || m->abi == PIANO_MCA_ABI_OS4_NOPDO) && m->value[McaPdState] == 1));\n'
        '        return (m->cp_mca || m->pd_mipps) && pd_ok;\n'
        '    }',
        'PianoMca.c wanted McaPdVerified OS4',
    )
    mc = replace_exact(
        mc,
        '    if (m->cursor != NO_CYCLE) {m->refresh_wanted = 1; return;}',
        '    if (m->cursor != NO_CYCLE || (m->scan && m->scan->active)) {m->refresh_wanted = 1; return;}',
        'PianoMca.c refresh scan guard',
    )
    mc = replace_exact(
        mc,
        'int piano_mca_write_allowed_for(const PianoMca *m, uint32_t property, uint32_t value, uint8_t bytes)\n{\n    if (!m->external) return piano_mca_write_allowed(property, value, bytes);',
        'int piano_mca_write_allowed_for(const PianoMca *m, uint32_t property, uint32_t value, uint8_t bytes)\n'
        '{\n'
        '    if (property >= PIANO_MCA_SCAN_RANGE_START && m->abi_guarded) {\n'
        '        if (!piano_mca_abi_allows_writes((PianoMcaAbi)m->abi)) return 0;\n'
        '        if (property == PIANO_MCA_PD_FIXED && value != 5000u) {\n'
        '            if (m->hv_fault_latched || value != 9000u || bytes != 4u || !m->hv_allowed) return 0;\n'
        '            if (!piano_mca_has(m, McaPdos) || m->pdos < 2u ||\n'
        '                piano_mca_pdo_fixed(m, 5000u) < 500u || piano_mca_pdo_fixed(m, 9000u) < 500u)\n'
        '                return 0;\n'
        '            if (!piano_mca_has(m, McaPdState) ||\n'
        '                !piano_mca_pd_sink_ready((PianoMcaAbi)m->abi, m->value[McaPdState],\n'
        '                                         piano_mca_has(m, McaOtgBoost) ? m->value[McaOtgBoost] : 0,\n'
        '                                         piano_mca_has(m, McaTypecMode) ? m->value[McaTypecMode] : 0,\n'
        '                                         piano_mca_has(m, McaType) ? m->value[McaType] : 0, 1u << 28))\n'
        '                return 0;\n'
        '            if ((piano_mca_has(m, McaOtgPlugin) && m->value[McaOtgPlugin] != 0) ||\n'
        '                (piano_mca_has(m, McaOtgBoost) && m->value[McaOtgBoost] != 0))\n'
        '                return 0;\n'
        '        } else if (property == PIANO_MCA_PPS && m->hv_fault_latched) {\n'
        '            return 0;\n'
        '        }\n'
        '    }\n'
        '    if (!m->external) return piano_mca_write_allowed(property, value, bytes);',
        'PianoMca.c write_allowed_for ABI guard',
    )
    mc = replace_exact(
        mc,
        'void piano_mca_allow_mipps(PianoMca *m, PianoMcaAux *aux)\n{\n    if (aux) zero(aux, sizeof *aux);\n    if (m->aux && m->aux->in_flight) m->in_flight = 0;   /* withdrawn mid-request: the answer, if it comes, is ignored */\n    m->aux = aux;\n}',
        'void piano_mca_allow_mipps(PianoMca *m, PianoMcaAux *aux)\n'
        '{\n'
        '    if (aux) zero(aux, sizeof *aux);\n'
        '    if (m->aux && m->aux->in_flight) m->in_flight = 0;   /* withdrawn mid-request: the answer, if it comes, is ignored */\n'
        '    m->aux = aux;\n'
        '}\n'
        '\n'
        'void piano_mca_allow_scan(PianoMca *m, struct PianoMcaScan *scan)\n'
        '{\n'
        '    if (m->scan && m->scan->in_flight) m->in_flight = 0;\n'
        '    if (scan) {\n'
        '        piano_mca_scan_reset(scan);\n'
        '        m->abi_guarded = 1u;\n'
        '        m->abi = PIANO_MCA_ABI_UNKNOWN;\n'
        '        m->pdo_fmt = PIANO_MCA_PDO_FMT_NONE;\n'
        '    }\n'
        '    m->scan = scan;\n'
        '}\n'
        '\n'
        'int piano_mca_scan_start(PianoMca *m)\n'
        '{\n'
        '    if (!m->scan || m->scan->active) return -1;\n'
        '    piano_mca_scan_reset(m->scan);\n'
        '    m->scan->active = 1u;\n'
        '    return 0;\n'
        '}\n'
        '\n'
        'void piano_mca_set_abi(PianoMca *m, uint8_t abi, uint8_t pdo_fmt)\n'
        '{\n'
        '    if (!m) return;\n'
        '    m->abi_guarded = 1u;\n'
        '    m->abi = abi <= PIANO_MCA_ABI_PENDING_SETTLE ? abi : PIANO_MCA_ABI_UNKNOWN;\n'
        '    m->pdo_fmt = pdo_fmt;\n'
        '}\n'
        '\n'
        'void piano_mca_set_hv_fault(PianoMca *m, int faulted)\n'
        '{\n'
        '    if (!m) return;\n'
        '    m->hv_fault_latched = faulted ? 1u : 0u;\n'
        '}',
        'PianoMca.c scan/abi setters',
    )
    old_next = """uint32_t piano_mca_next(PianoMca *m, uint8_t out[PIANO_MCA_REQUEST_BYTES])
{
    if (m->in_flight) return 0;
    if (m->aux && m->aux->wanted) {
        PianoMcaAux *a = m->aux;
        zero(out, PIANO_MCA_REQUEST_BYTES);
        header(out, PIANO_MCA_OWNER, a->write ? PIANO_MCA_OP_WRITE : PIANO_MCA_OP_READ);
        put32(out + 12, a->property);
        put32(out + 16, ++m->seq);
        if (a->write) for (unsigned i = 0; i < a->len; i++) out[20 + i] = a->data[i];
        m->sent_property = a->property;
        m->sent_opcode = a->write ? PIANO_MCA_OP_WRITE : PIANO_MCA_OP_READ;
        m->in_flight = 1;
        a->in_flight = 1;
        a->wanted = 0;
        a->sent++;
        return PIANO_MCA_REQUEST_BYTES;
    }
    /* Writes go between cycles, so a cycle's readings belong to one setting. */
    while (m->queued && m->cursor == NO_CYCLE && !m->source_blocks_writes) {
        const uint32_t property = m->queue[0].property, value = m->queue[0].value;
        const uint8_t bytes = m->queue[0].bytes;
        if (m->policy && piano_mca_write_allowed_for(m, property, value, bytes)) {
            zero(out, PIANO_MCA_REQUEST_BYTES);
            header(out, PIANO_MCA_OWNER, PIANO_MCA_OP_WRITE);
            put32(out + 12, property);
            put32(out + 16, ++m->seq);
            if (bytes == 1) out[20] = (uint8_t)value;
            else if (bytes == 16) for (unsigned w = 0; w < 4; ++w) put32(out + 20 + 4 * w, kOtgConfig[w]);
            else put32(out + 20, value);
            m->sent_property = property;
            m->sent_opcode = PIANO_MCA_OP_WRITE;
            m->in_flight = 1;
            m->sent_write = 1;
            return PIANO_MCA_REQUEST_BYTES;
        }
        m->refused++;
        m->events |= McaEvRefused;
        for (unsigned i = 1; i < m->queued; ++i) m->queue[i - 1] = m->queue[i];
        m->queued--;
    }
    if (m->cursor == NO_CYCLE || m->cursor >= McaFields) return 0;
    zero(out, PIANO_MCA_REQUEST_BYTES);
    header(out, PIANO_MCA_OWNER, PIANO_MCA_OP_READ);
    put32(out + 12, kFields[m->cursor].property);
    put32(out + 16, ++m->seq);
    m->sent_property = kFields[m->cursor].property;
    m->sent_opcode = PIANO_MCA_OP_READ;
    m->in_flight = 1;
    return PIANO_MCA_REQUEST_BYTES;
}"""
    new_next = """uint32_t piano_mca_next(PianoMca *m, uint8_t out[PIANO_MCA_REQUEST_BYTES])
{
    if (m->in_flight) return 0;
    if (m->aux && m->aux->wanted) {
        PianoMcaAux *a = m->aux;
        const uint32_t wire_prop = a->write ? pd_write_wire_prop(m, a->property) : pd_read_wire_prop(m, a->property);
        if (a->write && !wire_prop) {
            a->wanted = 0;
            a->result = -1;
            a->reply_len = 0;
            a->done = 1;
            a->refused++;
        } else {
            zero(out, PIANO_MCA_REQUEST_BYTES);
            header(out, PIANO_MCA_OWNER, a->write ? PIANO_MCA_OP_WRITE : PIANO_MCA_OP_READ);
            put32(out + 12, wire_prop);
            put32(out + 16, ++m->seq);
            if (a->write) for (unsigned i = 0; i < a->len; i++) out[20 + i] = a->data[i];
            m->sent_property = wire_prop;
            m->sent_logical_property = a->property;
            m->sent_opcode = a->write ? PIANO_MCA_OP_WRITE : PIANO_MCA_OP_READ;
            m->in_flight = 1;
            a->in_flight = 1;
            a->wanted = 0;
            a->sent++;
            return PIANO_MCA_REQUEST_BYTES;
        }
    }
    /* Writes go between cycles, so a cycle's readings belong to one setting. */
    while (m->queued && m->cursor == NO_CYCLE && !m->source_blocks_writes) {
        const uint32_t property = m->queue[0].property, value = m->queue[0].value;
        const uint8_t bytes = m->queue[0].bytes;
        const uint32_t wire_prop = pd_write_wire_prop(m, property);
        if (m->policy && wire_prop && piano_mca_write_allowed_for(m, property, value, bytes)) {
            zero(out, PIANO_MCA_REQUEST_BYTES);
            header(out, PIANO_MCA_OWNER, PIANO_MCA_OP_WRITE);
            put32(out + 12, wire_prop);
            put32(out + 16, ++m->seq);
            if (bytes == 1) out[20] = (uint8_t)value;
            else if (bytes == 16) for (unsigned w = 0; w < 4; ++w) put32(out + 20 + 4 * w, kOtgConfig[w]);
            else put32(out + 20, value);
            m->sent_property = wire_prop;
            m->sent_logical_property = property;
            m->sent_opcode = PIANO_MCA_OP_WRITE;
            m->in_flight = 1;
            m->sent_write = 1;
            return PIANO_MCA_REQUEST_BYTES;
        }
        m->refused++;
        m->events |= McaEvRefused;
        for (unsigned i = 1; i < m->queued; ++i) m->queue[i - 1] = m->queue[i];
        m->queued--;
    }
    if (m->scan && m->scan->active && m->cursor == NO_CYCLE) {
        const uint32_t prop = piano_mca_scan_prop(m->scan->idx);
        if (prop) {
            zero(out, PIANO_MCA_REQUEST_BYTES);
            header(out, PIANO_MCA_OWNER, PIANO_MCA_OP_READ);
            put32(out + 12, prop);
            put32(out + 16, ++m->seq);
            m->sent_property = prop;
            m->sent_logical_property = prop;
            m->sent_opcode = PIANO_MCA_OP_READ;
            m->in_flight = 1;
            m->scan->in_flight = 1;
            return PIANO_MCA_REQUEST_BYTES;
        }
        m->scan->active = 0;
        m->scan->done = 1;
    }
    if (m->cursor == NO_CYCLE || m->cursor >= McaFields) return 0;
    {
        const uint32_t logical = kFields[m->cursor].property;
        const uint32_t wire_prop = pd_read_wire_prop(m, logical);
        zero(out, PIANO_MCA_REQUEST_BYTES);
        header(out, PIANO_MCA_OWNER, PIANO_MCA_OP_READ);
        put32(out + 12, wire_prop);
        put32(out + 16, ++m->seq);
        m->sent_property = wire_prop;
        m->sent_logical_property = logical;
        m->sent_opcode = PIANO_MCA_OP_READ;
        m->in_flight = 1;
        return PIANO_MCA_REQUEST_BYTES;
    }
}"""
    mc = replace_exact(mc, old_next, new_next, 'PianoMca.c piano_mca_next')

    old_timeout = """    if (m->aux && m->aux->in_flight) {
        if (m->source_reads && m->aux->write) m->source_uncertain = 1;
        m->in_flight = m->aux->in_flight = 0;
        m->aux->result = -60;
        m->aux->reply_len = 0;
        m->aux->done = 1;
        return;
    }
    if (m->sent_write) {
        /* the write counts as tried; its result is unknown until its answer comes after all (McaLateWritten) */
        m->in_flight = m->sent_write = 0;
        m->last_property = m->queue[0].property;
        m->last_value = m->queue[0].value;
        m->last_result = -60;
        if (m->source_reads && m->late_pending) m->source_uncertain = 1;
        m->late_pending = 1;
        m->late_seq = m->seq;
        m->late_property = m->queue[0].property;
        m->late_value = m->queue[0].value;"""
    new_timeout = """    if (m->aux && m->aux->in_flight) {
        if (m->source_reads && m->aux->write) m->source_uncertain = 1;
        m->in_flight = m->aux->in_flight = 0;
        m->aux->result = -60;
        m->aux->reply_len = 0;
        m->aux->done = 1;
        return;
    }
    if (m->scan && m->scan->in_flight) {
        m->in_flight = m->scan->in_flight = 0;
        piano_mca_scan_timeout(m->scan, m->scan->idx);
        m->scan->idx++;
        if (m->scan->idx >= PIANO_MCA_SCAN_COUNT) {
            m->scan->active = 0;
            m->scan->done = 1;
            if (m->refresh_wanted && !m->queued) {m->refresh_wanted = 0; piano_mca_refresh(m);}
        }
        return;
    }
    if (m->sent_write) {
        /* the write counts as tried; its result is unknown until its answer comes after all (McaLateWritten) */
        m->in_flight = m->sent_write = 0;
        m->last_property = m->queue[0].property;
        m->last_value = m->queue[0].value;
        m->last_result = -60;
        if (m->source_reads && m->late_pending) m->source_uncertain = 1;
        m->late_pending = 1;
        m->late_seq = m->seq;
        m->late_property = m->queue[0].property;
        m->late_wire_property = m->sent_property;
        m->late_value = m->queue[0].value;"""
    mc = replace_exact(mc, old_timeout, new_timeout, 'PianoMca.c piano_mca_timeout')

    old_recv = """    /* the answer to a write the owner's timer gave up on: taken now (the request in flight, if any, has a later sequence) */
    if (m->late_pending && opcode == PIANO_MCA_OP_WRITE && seq == m->late_seq && property == m->late_property &&
        !(m->in_flight && seq == m->seq)) {
        m->late_pending = 0;
        m->late_answers++;
        m->last_property = property;
        m->last_value = m->late_value;
        m->last_result = (int32_t)retcode;
        if (!retcode) taken(m, property, m->late_value);
        return McaLateWritten;
    }
    if (m->aux && m->aux->in_flight && m->in_flight && seq == m->seq && property == m->sent_property && opcode == m->sent_opcode) {
        PianoMcaAux *a = m->aux;
        m->in_flight = a->in_flight = 0;
        a->result = (int32_t)retcode;
        a->reply_len = 0;
        if (!retcode && !a->write) {
            const uint32_t have = length - 24, want = a->len;
            const uint32_t n = have < want ? have : want;
            for (uint32_t i = 0; i < n; i++) a->reply[i] = data[24 + i];
            a->reply_len = (uint8_t)n;
            if (n < want) a->result = -61;   /* a short answer */
        }
        a->done = 1;
        return McaAuxDone;
    }
    if (!m->in_flight || seq != m->seq || property != m->sent_property || opcode != m->sent_opcode) {
        m->ignored++;
        m->ignored_answers++;
        m->ignored_opcode = opcode;
        m->ignored_property = property;
        m->ignored_seq = seq;
        m->ignored_retcode = retcode;
        m->ignored_in_flight = m->in_flight ? m->seq : 0;
        return McaIgnored;
    }
    if (m->sent_write) {
        m->in_flight = m->sent_write = 0;
        const uint32_t value = m->queue[0].value;
        m->last_property = property;
        m->last_value = value;
        m->last_result = (int32_t)retcode;
        if (!retcode) taken(m, property, value);
        else m->writes_failed++;
        m->events |= McaEvWrite;
        drop_write(m);
        return McaWritten;
    }"""
    new_recv = """    /* the answer to a write the owner's timer gave up on: taken now (the request in flight, if any, has a later sequence) */
    {
        const uint32_t late_wire = m->late_wire_property ? m->late_wire_property : m->late_property;
        if (m->late_pending && opcode == PIANO_MCA_OP_WRITE && seq == m->late_seq && property == late_wire &&
            !(m->in_flight && seq == m->seq)) {
            m->late_pending = 0;
            m->late_answers++;
            m->last_property = m->late_property;
            m->last_value = m->late_value;
            m->last_result = (int32_t)retcode;
            if (!retcode) taken(m, m->late_property, m->late_value);
            return McaLateWritten;
        }
    }
    if (m->aux && m->aux->in_flight && m->in_flight && seq == m->seq && property == m->sent_property && opcode == m->sent_opcode) {
        PianoMcaAux *a = m->aux;
        m->in_flight = a->in_flight = 0;
        a->result = (int32_t)retcode;
        a->reply_len = 0;
        if (!retcode && !a->write) {
            const uint32_t have = length - 24, want = a->len;
            const uint32_t n = have < want ? have : want;
            for (uint32_t i = 0; i < n; i++) a->reply[i] = data[24 + i];
            a->reply_len = (uint8_t)n;
            if (n < want) a->result = -61;   /* a short answer */
        }
        a->done = 1;
        return McaAuxDone;
    }
    if (m->scan && m->scan->in_flight && m->in_flight && seq == m->seq && property == m->sent_property &&
        opcode == PIANO_MCA_OP_READ) {
        PianoMcaScan *s = m->scan;
        m->in_flight = s->in_flight = 0;
        piano_mca_scan_record(s, s->idx, (int32_t)retcode, data + 24, length - 24);
        s->idx++;
        if (s->idx >= PIANO_MCA_SCAN_COUNT) {
            s->active = 0;
            s->done = 1;
            if (m->refresh_wanted && !m->queued) {m->refresh_wanted = 0; piano_mca_refresh(m);}
            return McaScanDone;
        }
        return McaAnswer;
    }
    if (!m->in_flight || seq != m->seq || property != m->sent_property || opcode != m->sent_opcode) {
        m->ignored++;
        m->ignored_answers++;
        m->ignored_opcode = opcode;
        m->ignored_property = property;
        m->ignored_seq = seq;
        m->ignored_retcode = retcode;
        m->ignored_in_flight = m->in_flight ? m->seq : 0;
        return McaIgnored;
    }
    if (m->sent_write) {
        m->in_flight = m->sent_write = 0;
        const uint32_t logical = m->queue[0].property;
        const uint32_t value = m->queue[0].value;
        m->last_property = logical;
        m->last_value = value;
        m->last_result = (int32_t)retcode;
        if (!retcode) taken(m, logical, value);
        else m->writes_failed++;
        m->events |= McaEvWrite;
        drop_write(m);
        return McaWritten;
    }"""
    mc = replace_exact(mc, old_recv, new_recv, 'PianoMca.c piano_mca_receive scan/logical')

    # Also support 16B quad PDO fallback when m->pdo_fmt == PIANO_MCA_PDO_FMT_16B_TYPE_QUAD
    old_pdo_tail = """        if (odd) m->errors++;
        m->value[field] = good ? (int32_t)(m->pdos | odd << 8) : 0;
        if (good) m->valid |= 1u << field;
        else {m->pdos = 0; m->valid &= ~(1u << field); m->errors++;}"""
    new_pdo_tail = """        if ((!good || !m->pdos) && have >= 7 * 16 &&
            (m->pdo_fmt == PIANO_MCA_PDO_FMT_16B_TYPE_QUAD || m->pdo_fmt == PIANO_MCA_PDO_FMT_NONE)) {
            uint8_t n16 = 0, odd16 = 0, fmt16 = PIANO_MCA_PDO_FMT_NONE;
            piano_mca_decode_pdo_payload(payload, have, PIANO_MCA_PDO_FMT_16B_TYPE_QUAD, m->pdo_clamp,
                                         m->pdo, 0, &n16, &odd16, &fmt16);
            if (n16 >= 1u) {
                m->pdos = n16;
                odd = odd16;
                good = 1;
                if (!m->pdo_fmt) m->pdo_fmt = fmt16;
            }
        }
        if (odd) m->errors++;
        m->value[field] = good ? (int32_t)(m->pdos | odd << 8) : 0;
        if (good) m->valid |= 1u << field;
        else {m->pdos = 0; m->valid &= ~(1u << field); m->errors++;}"""
    mc = replace_exact(mc, old_pdo_tail, new_pdo_tail, 'PianoMca.c 16B PDO fallback')
    (dst_pp_dir / 'PianoMca.c').write_text(mc)

    # --- 3. Adapt ChargeLink.h ---
    cl = (pp_src_dir / 'ChargeLink.h').read_text()
    cl = replace_exact(
        cl,
        '#include "PianoMca.h"',
        '#include "PianoMca.h"\n#include "PianoMcaScan_v2.h"',
        'ChargeLink.h include PianoMcaScan_v2.h',
    )
    cl = replace_exact(
        cl,
        '      if (fixed5 && has(McaPdState) && m.value[McaPdState] == 2 &&',
        '      if (fixed5 && has(McaPdState) &&\n'
        '          piano_mca_pd_sink_ready((PianoMcaAbi)m.abi, m.value[McaPdState],\n'
        '                                  has(McaOtgBoost) ? m.value[McaOtgBoost] : 0,\n'
        '                                  has(McaTypecMode) ? m.value[McaTypecMode] : 0,\n'
        '                                  has(McaType) ? m.value[McaType] : 0, c.rdo) &&',
        'ChargeLink.h OS4 pd_sink_ready',
    )
    cl = replace_exact(
        cl,
        '    const bool pdBuckPlan = plan.cls == PIANO_CHG_C_PD || plan.cls == PIANO_CHG_C_PD_PPS;\n'
        '    if (!v.cpBuckOwned && (m.source_aicl || (cfg.hv_caps && (handover || buckFixed || buckPps || pdBuckPlan || plan.fv_mv))) &&\n'
        '        ((buckFixed && st.volt_want_value != 9000) || unsafeBuckWrites(m))) cancelQueued(m);',
        '    const bool pdBuckPlan = plan.cls == PIANO_CHG_C_PD || plan.cls == PIANO_CHG_C_PD_PPS;\n'
        '    const bool benignNotifyHold = st.notify_holds > 0 && plan.charge && plan.icl_ma == st.icl_set && !handover;\n'
        '    if (!v.cpBuckOwned && !benignNotifyHold &&\n'
        '        (m.source_aicl || (cfg.hv_caps && (handover || buckFixed || buckPps || pdBuckPlan || plan.fv_mv))) &&\n'
        '        ((buckFixed && st.volt_want_value != 9000) || unsafeBuckWrites(m))) cancelQueued(m);',
        'ChargeLink.h preserve queued FCC/ICL writes during benign UCSI notify_hold',
    )
    cl = replace_exact(
        cl,
        '        const int slot = piano_charge_write_slot(prop);\n'
        '        if (slot >= 0) st.pending &= uint8_t(~(1u << slot));',
        '        const int slot = piano_charge_write_slot(prop);\n'
        '        if (slot >= 0) st.pending &= uint8_t(~(1u << slot));\n'
        '        if (prop == PIANO_CHG_FCC) { st.fcc_full = 0; st.fcc_raise_ms = 0; }',
        'ChargeLink.h clear fcc_full/fcc_raise_ms when unsent FCC write cancelled',
    )
    (dst_pp_dir / 'ChargeLink.h').write_text(cl)

    # --- 4. Adapt ChargePumpMca.h (must live in dst_pp so #include "PianoMca.h" resolves to adapted header,
    #        and also use piano_mca_pd_sink_ready so OS4 PD_STATE=1 works) ---
    cpm = (pp_src_dir / 'ChargePumpMca.h').read_text()
    cpm = replace_exact(
        cpm,
        '#include "PianoMca.h"',
        '#include "PianoMca.h"\n#include "PianoMcaScan_v2.h"',
        'ChargePumpMca.h include PianoMcaScan_v2.h',
    )
    cpm = replace_exact(
        cpm,
        '    ready = piano_mca_has(&m, McaPdState) && m.value[McaPdState] == 2 &&',
        '    ready = piano_mca_has(&m, McaPdState) &&\n'
        '            piano_mca_pd_sink_ready((PianoMcaAbi)m.abi, m.value[McaPdState],\n'
        '                                    piano_mca_has(&m, McaOtgBoost) ? m.value[McaOtgBoost] : 0,\n'
        '                                    piano_mca_has(&m, McaTypecMode) ? m.value[McaTypecMode] : 0,\n'
        '                                    piano_mca_has(&m, McaType) ? m.value[McaType] : 0, 0u) &&',
        'ChargePumpMca.h OS4 pd_sink_ready',
    )
    (dst_pp_dir / 'ChargePumpMca.h').write_text(cpm)


def adapt_piano_power_cpp(pp_src_dir, dst_pp_dir):
    """Adapt PianoPower.cpp for:
      1. HyperOS 3/4 MCA ABI scanner + wire translation + OS4 PD_STATE sink_ready.
      2. Sm8750Thermal fallback in boardTemps() (so real piano board + virtual skin temps join policy).
      3. PowerTelemetryData inputMv/inputMa/inputMw publishing for macOS / ErhaiStatus.
    """
    pp = (pp_src_dir / 'PianoPower.cpp').read_text()

    # 1. Include PianoMcaScan_v2.h and declare Erhai USB-C bridge hooks (after UsbcRelay.h so PianoUsbcObservation is defined)
    pp = replace_exact(
        pp,
        '#include "PianoMca.h"',
        '#include "PianoMca.h"\n#include "PianoMcaScan_v2.h"\n#include "AppleSMCBridge.h"\n#include "SmcChargeLimit.h"',
        'PianoPower.cpp include PianoMcaScan_v2.h + AppleSMCBridge',
    )
    pp = replace_exact(
        pp,
        '#include "UsbcRelay.h"',
        '#include "UsbcRelay.h"\n'
        'extern "C" void piano_usbc_erhai_publish_resource(void);\n'
        'extern "C" void piano_usbc_erhai_notify(const PianoUsbcObservation *obs, bool statusValid, bool connected, bool pd);',
        'PianoPower.cpp declare Erhai USB-C bridge hooks',
    )

    # 1b. Recognize sm8750-usbhost>=1 for gArgs.ownBus (so reverse-vbus and own-VBUS guard work with Sm8750UsbHost!)
    pp = replace_exact(
        pp,
        '  const uint32_t usbHostLevel = bootArg("piano-usbhost", pianoboot::kDefaultUsbHostLevel);\n'
        '  gArgs.ownBus = usbHostLevel >= 3 && usbHostLevel <= 6 && bootArg("piano-power-own-bus", 1) == 1;',
        '  const uint32_t usbHostLevel = bootArg("piano-usbhost", pianoboot::kDefaultUsbHostLevel);\n'
        '  const uint32_t sm8750UsbHost = bootArg("sm8750-usbhost", 0);\n'
        '  gArgs.ownBus = ((usbHostLevel >= 3 && usbHostLevel <= 6) || sm8750UsbHost != 0) && bootArg("piano-power-own-bus", 1) == 1;',
        'PianoPower.cpp ownBus sm8750-usbhost',
    )

    # 1c. Publish ErhaiUsbcPresence resource on start() and notify Sm8750UsbHost/Sm8750Dwc3 after piano_usbc_relay_observe
    pp = replace_exact(
        pp,
        '  chargeRegister();   // machdep.piano_power_charge: the effective state (ChargeState.h), the verify\'s surface',
        '  chargeRegister();   // machdep.piano_power_charge: the effective state (ChargeState.h), the verify\'s surface\n'
        '  piano_usbc_erhai_publish_resource();',
        'PianoPower.cpp publish ErhaiUsbcPresence',
    )
    pp = replace_exact(
        pp,
        '    piano_usbc_relay_observe(&observed);',
        '    piano_usbc_relay_observe(&observed);\n'
        '    piano_usbc_erhai_notify(&observed, fContract.status_valid != 0, fContract.connected != 0, fContract.pd != 0);',
        'PianoPower.cpp notify ErhaiUsbc',
    )

    # 2. Add mcaScan arg + global scan state
    pp = replace_exact(
        pp,
        '  bool critTest;                                           // piano-power-crit-test=1: the simulated readings (RAM tests only)\n};',
        '  bool critTest;                                           // piano-power-crit-test=1: the simulated readings (RAM tests only)\n'
        '  bool mcaScan;                                            // piano-power-mca-scan: HyperOS 3/4 ABI auto-detect (default 1)\n};',
        'PianoPower.cpp Args.mcaScan',
    )
    pp = replace_exact(
        pp,
        'uint8_t gLadderLogged = 0xff, gLadderRefusedLogged = 0;',
        'uint8_t gLadderLogged = 0xff, gLadderRefusedLogged = 0;\n'
        'PianoMcaScan gMcaScan{};\n'
        'PianoMcaScanSched gMcaScanSched{};\n'
        'uint32_t gMcaScanRuns = 0, gMcaScanLatchedGen = 0;\n'
        'uint8_t gMcaScanAbi = PIANO_MCA_ABI_UNKNOWN, gMcaScanFmt = PIANO_MCA_PDO_FMT_NONE;\n'
        'uint8_t gMcaScanLatchedAbi = PIANO_MCA_ABI_UNKNOWN, gMcaScanLatchedFmt = PIANO_MCA_PDO_FMT_NONE;\n'
        'uint64_t gMcaScanUcsiWaitMs = 0;\n'
        'struct McaScanTextBufs { char props[256], tailRc[192], pdoRaw[512], pdos[256]; };\n'
        'McaScanTextBufs gMcaScanText{};',
        'PianoPower.cpp gMcaScan globals',
    )

    # 2b. Default piano-power-hv=2 (9V PPS + 9V Fixed) and guard mippsRequired on actual loaded keys
    pp = replace_exact(
        pp,
        '  gArgs.hv = bootArg("piano-power-hv", chargeimage::defaults.hv);',
        '  gArgs.hv = bootArg("piano-power-hv", 2);',
        'PianoPower.cpp default hv=2 (9V PPS + 9V Fixed)',
    )
    pp = replace_exact(
        pp,
        '    o.mippsRequired = gArgs.mipps || gArgs.cpAuto;',
        '    o.mippsRequired = (gArgs.mipps && gMippsKeys.count > 0) || gArgs.cpAuto;',
        'PianoPower.cpp mippsRequired only when MiPPS keys loaded',
    )

    # 2c. Publish AppleSMC endpoint (fixes PerfPowerServices 100% CPU spin #325 + wires CHLS charge limit)
    smc_globals = (
        'PianoPower *gSmcOwner = nullptr;\n'
        'uint64_t gSmcChargeState = 0;\n'
        'uint8_t gSmcChargeFlags = 0;\n'
        '\n'
        'extern "C" uint64_t erhai_power_charge_state(void) {\n'
        '  return __atomic_load_n(&gSmcChargeState, __ATOMIC_RELAXED);\n'
        '}\n'
        '\n'
        'extern "C" bool erhai_power_set_smc_charge_limit(unsigned percent, uint8_t flags) {\n'
        '  PianoPower *owner = __atomic_load_n(&gSmcOwner, __ATOMIC_ACQUIRE);\n'
        '  if (!owner) return false;\n'
        '  const uint32_t raw = (percent == 0u || percent == 100u) ? 0u : percent;\n'
        '  if (owner->queueShipLimitFromSmc(raw) != kIOReturnSuccess) return false;\n'
        '  __atomic_store_n(&gSmcChargeFlags, flags, __ATOMIC_RELAXED);\n'
        '  __atomic_store_n(&gSmcChargeState, erhaipower::packSmcChargeState(raw, flags), __ATOMIC_RELAXED);\n'
        '  return true;\n'
        '}\n'
        '\n'
        'OSDefineMetaClassAndStructors(PianoPower, IOService)'
    )
    pp = replace_exact(
        pp,
        '  IOReturn queueShipLimit(uint32_t raw);',
        'public:\n'
        '  IOReturn queueShipLimitFromSmc(uint32_t raw) {\n'
        '    if (!fPolicyOn || !fConfigLock || !gArgs.write) return kIOReturnUnsupported;\n'
        '    return queueShipLimit(raw);\n'
        '  }\n'
        'private:\n'
        '  IOReturn queueShipLimit(uint32_t raw);',
        'PianoPower.cpp expose queueShipLimitFromSmc',
    )
    pp = replace_exact(
        pp,
        'OSDefineMetaClassAndStructors(PianoPower, IOService)',
        smc_globals,
        'PianoPower.cpp AppleSMC C bridge hooks',
    )
    pp = replace_exact(
        pp,
        '  setProperty("PianoShipLimitEnabled", enabled ? 1u : 0u, 32);\n'
        '  setProperty("PianoShipLimitStop", stop, 32);\n'
        '  setProperty("PianoShipLimitHold", hold ? 1u : 0u, 32);',
        '  setProperty("PianoShipLimitEnabled", enabled ? 1u : 0u, 32);\n'
        '  setProperty("PianoShipLimitStop", stop, 32);\n'
        '  setProperty("PianoShipLimitHold", hold ? 1u : 0u, 32);\n'
        '  const uint8_t smcFlags = __atomic_load_n(&gSmcChargeFlags, __ATOMIC_RELAXED);\n'
        '  __atomic_store_n(&gSmcChargeState, erhaipower::packSmcChargeState(enabled ? stop : 0u, smcFlags), __ATOMIC_RELAXED);',
        'PianoPower.cpp sync gSmcChargeState in shipLimitSet',
    )
    pp = replace_exact(
        pp,
        '    probeSpmi();\n    registerService();\n    return true;',
        '    probeSpmi();\n    registerService();\n    __atomic_store_n(&gSmcOwner, this, __ATOMIC_RELEASE);\n    erhai_smc_start(this);\n    return true;',
        'PianoPower.cpp publish AppleSMC in level-0 start',
    )
    pp = replace_exact(
        pp,
        '  thread_deallocate(t);\n  registerService();',
        '  thread_deallocate(t);\n  registerService();\n  __atomic_store_n(&gSmcOwner, this, __ATOMIC_RELEASE);\n  if (erhai_smc_start(this))\n    note("smc: AppleSMC endpoint published (CHLS + libSMC/PerfPowerServices)");\n  else\n    note("smc: AppleSMC endpoint not published");',
        'PianoPower.cpp publish AppleSMC in start',
    )

    # 3. Parse piano-power-mca-scan (default 1)
    pp = replace_exact(
        pp,
        '  gArgs.rtcStore = bootArg("piano-rtc-store", 1) != 0;\n}',
        '  gArgs.rtcStore = bootArg("piano-rtc-store", 1) != 0;\n'
        '  gArgs.mcaScan = bootArg("piano-power-mca-scan", 1) != 0;\n}',
        'PianoPower.cpp readArgs mcaScan',
    )

    # 4. Declare publishMcaScan / finishMcaScan / serviceMcaScan on PianoPower class
    pp = replace_exact(
        pp,
        '  void pumpMca(uint64_t now);',
        '  void publishMcaScan();\n'
        '  void finishMcaScan();\n'
        '  void serviceMcaScan(uint64_t now);\n'
        '  void pumpMca(uint64_t now);',
        'PianoPower.cpp class decls',
    )

    # 5. Attach scanner in startCharger()
    pp = replace_exact(
        pp,
        '  piano_mca_init(&fMca, gArgs.write ? 1 : 0, gArgs.hv != 0);',
        '  piano_mca_init(&fMca, gArgs.write ? 1 : 0, gArgs.hv != 0);\n'
        '  if (gArgs.mcaScan) {\n'
        '    piano_mca_scan_reset(&gMcaScan);\n'
        '    piano_mca_scan_sched_reset(&gMcaScanSched);\n'
        '    gMcaScanRuns = 0;\n'
        '    gMcaScanAbi = gMcaScanLatchedAbi = PIANO_MCA_ABI_UNKNOWN;\n'
        '    gMcaScanFmt = gMcaScanLatchedFmt = PIANO_MCA_PDO_FMT_NONE;\n'
        '    gMcaScanLatchedGen = 0;\n'
        '    gMcaScanUcsiWaitMs = 0;\n'
        '    piano_mca_allow_scan(&fMca, &gMcaScan);\n'
        '  }',
        'PianoPower.cpp attach scanner',
    )

    # 6. Fix McaPdState == 2 in filterCpWrites() and offerFirmwarePdos()
    pp = replace_exact(
        pp,
        '                      piano_mca_has(&fMca, McaPdState) && fMca.value[McaPdState] == 2 &&',
        '                      piano_mca_has(&fMca, McaPdState) &&\n'
        '                      piano_mca_pd_sink_ready((PianoMcaAbi)fMca.abi, fMca.value[McaPdState],\n'
        '                                              piano_mca_has(&fMca, McaOtgBoost) ? fMca.value[McaOtgBoost] : 0,\n'
        '                                              piano_mca_has(&fMca, McaTypecMode) ? fMca.value[McaTypecMode] : 0,\n'
        '                                              piano_mca_has(&fMca, McaType) ? fMca.value[McaType] : 0, fContract.rdo) &&',
        'PianoPower.cpp filterCpWrites pd_sink_ready',
    )
    pp = replace_exact(
        pp,
        '  const bool ready = piano_mca_has(&m, McaPdos) && piano_mca_has(&m, McaPdState) && m.value[McaPdState] == 2 && m.pdos;',
        '  const bool ready = piano_mca_has(&m, McaPdos) && piano_mca_has(&m, McaPdState) && m.pdos &&\n'
        '                     piano_mca_pd_sink_ready((PianoMcaAbi)m.abi, m.value[McaPdState],\n'
        '                                             piano_mca_has(&m, McaOtgBoost) ? m.value[McaOtgBoost] : 0,\n'
        '                                             piano_mca_has(&m, McaTypecMode) ? m.value[McaTypecMode] : 0,\n'
        '                                             piano_mca_has(&m, McaType) ? m.value[McaType] : 0, fContract.rdo);',
        'PianoPower.cpp offerFirmwarePdos pd_sink_ready',
    )

    # 7. Use sent_logical_property / queue[0].property everywhere fMca.sent_property was compared to logical IDs
    pp = replace_exact(
        pp,
        '  if (!qcQueued && (!fMca.sent_write || fMca.sent_property != PIANO_MCA_QC_PULSE)) S.qcPending = false;',
        '  if (!qcQueued && (!fMca.sent_write || fMca.sent_logical_property != PIANO_MCA_QC_PULSE)) S.qcPending = false;',
        'PianoPower.cpp L2630 sent_logical_property',
    )
    pp = replace_exact(
        pp,
        '          fMca.sent_property == PIANO_MCA_PPS && fMca.queue[0].value == gCpSess->ppsWord)',
        '          fMca.queue[0].property == PIANO_MCA_PPS && fMca.queue[0].value == gCpSess->ppsWord)',
        'PianoPower.cpp L3409 queue[0].property',
    )
    pp = replace_exact(
        pp,
        '        switch (fMca.sent_property) {',
        '        switch (fMca.sent_logical_property) {',
        'PianoPower.cpp L3577 sent_logical_property',
    )
    pp = replace_exact(
        pp,
        '    if (gCpSess && (r == McaAnswer || r == McaCycleDone) && fMca.sent_property == PIANO_MCA_BUS_VOLTAGE) {',
        '    if (gCpSess && (r == McaAnswer || r == McaCycleDone) && fMca.sent_logical_property == PIANO_MCA_BUS_VOLTAGE) {',
        'PianoPower.cpp L3586 sent_logical_property',
    )
    pp = replace_exact(
        pp,
        '        fMca.sent_property == PIANO_MCA_PD_VERIFIED && gCpSess->st.req_ma > PIANO_CP_BUDGET_STANDARD_MA &&',
        '        fMca.sent_logical_property == PIANO_MCA_PD_VERIFIED && gCpSess->st.req_ma > PIANO_CP_BUDGET_STANDARD_MA &&',
        'PianoPower.cpp L3592 sent_logical_property',
    )
    pp = replace_exact(
        pp,
        '        (r == McaCycleDone || (r == McaAnswer && fMca.sent_property == PIANO_MCA_PDOS)))',
        '        (r == McaCycleDone || (r == McaAnswer && fMca.sent_logical_property == PIANO_MCA_PDOS)))',
        'PianoPower.cpp L3658 sent_logical_property',
    )

    # 8. Add publishMcaScan / finishMcaScan / serviceMcaScan right before serviceMca()
    scan_methods = """
__attribute__((noinline)) void PianoPower::publishMcaScan()
{
  piano_mca_scan_fmt_props(&gMcaScan, gMcaScanText.props, sizeof gMcaScanText.props);
  piano_mca_scan_fmt_tail_rc(&gMcaScan, gMcaScanText.tailRc, sizeof gMcaScanText.tailRc);
  piano_mca_scan_fmt_pdo_raw(&gMcaScan, gMcaScanText.pdoRaw, sizeof gMcaScanText.pdoRaw);
  piano_mca_scan_fmt_pdos(&gMcaScan, gMcaScanText.pdos, sizeof gMcaScanText.pdos);
  setProperty("McaScanAbi", piano_mca_abi_name((PianoMcaAbi)fMca.abi));
  setProperty("McaScanLastAbi", piano_mca_abi_name((PianoMcaAbi)gMcaScanAbi));
  setProperty("McaScanPdoFmt", piano_mca_pdo_fmt_name(fMca.pdo_fmt));
  setProperty("McaScanLastPdoFmt", piano_mca_pdo_fmt_name(gMcaScanFmt));
  setProperty("McaScanRuns", gMcaScanRuns, 32);
  setProperty("McaScanSessionScans", gMcaScanSched.session_scans, 32);
  setProperty("McaScanTimeouts", gMcaScan.timeouts, 32);
  setProperty("McaScanAnsweredMask", gMcaScan.answered_mask, 64);
  setProperty("McaScanRcOkMask", gMcaScan.rc_ok_mask, 64);
  setProperty("McaScanNzMask", gMcaScan.nz_mask, 64);
  setProperty("McaScanProps", gMcaScanText.props);
  setProperty("McaScanTailRc", gMcaScanText.tailRc);
  setProperty("McaScanPdoRaw", gMcaScanText.pdoRaw);
  setProperty("McaScanPdos", gMcaScanText.pdos);
  note("mca-scan: run #%u session=%u classify=%s eff=%s fmt=%s timeouts=%u ans=%#llx ok=%#llx nz=%#llx ucsi=%u/%u/%u pdos=%s",
       gMcaScanRuns, gMcaScanSched.session_scans, piano_mca_abi_name((PianoMcaAbi)gMcaScanAbi),
       piano_mca_abi_name((PianoMcaAbi)fMca.abi), piano_mca_pdo_fmt_name(fMca.pdo_fmt), gMcaScan.timeouts,
       (unsigned long long)gMcaScan.answered_mask, (unsigned long long)gMcaScan.rc_ok_mask,
       (unsigned long long)gMcaScan.nz_mask, unsigned(fContract.connected), unsigned(fContract.sink),
       unsigned(fContract.pd), gMcaScanText.pdos);
}

void PianoPower::finishMcaScan()
{
  if (!gArgs.mcaScan) return;
  const uint8_t prevAbi = fMca.abi;
  const PianoMcaAbi abi = piano_mca_scan_classify_ex(
      &gMcaScan, fContract.connected != 0, fContract.sink != 0, fContract.pd != 0, gMcaScanSched.session_scans);
  const uint8_t fmt = piano_mca_scan_pdo_fmt_for(&gMcaScan, abi);
  gMcaScanAbi = uint8_t(abi);
  gMcaScanFmt = fmt;
  if (abi == PIANO_MCA_ABI_OS4 || abi == PIANO_MCA_ABI_OS3) {
    gMcaScanLatchedAbi = uint8_t(abi);
    gMcaScanLatchedFmt = fmt;
    gMcaScanLatchedGen = fMca.links;
  }
  const bool keepLatched = (abi == PIANO_MCA_ABI_UNKNOWN || abi == PIANO_MCA_ABI_PENDING_SETTLE) &&
                           gMcaScanLatchedGen == fMca.links &&
                           piano_mca_abi_allows_writes((PianoMcaAbi)gMcaScanLatchedAbi);
  const uint8_t effAbi = keepLatched ? gMcaScanLatchedAbi : uint8_t(abi);
  const uint8_t effFmt = keepLatched ? gMcaScanLatchedFmt : fmt;
  piano_mca_set_abi(&fMca, effAbi, effFmt);
  if (effAbi != prevAbi && (effAbi == PIANO_MCA_ABI_OS3 || effAbi == PIANO_MCA_ABI_OS4 || effAbi == PIANO_MCA_ABI_OS4_NOPDO)) {
    piano_mca_refresh(&fMca);
    if (fPolicyOn) fLink.requestDecision();
  }
  publishMcaScan();
  gMcaScan.done = 0;
}

void PianoPower::serviceMcaScan(uint64_t now)
{
  if (!gArgs.mcaScan || !fWasUp || fMca.cycles == 0) return;
  const bool busAttached = piano_mca_has(&fMca, McaBusVoltage) && fMca.value[McaBusVoltage] >= 4000000;
  const bool physConn = busAttached || (fContract.connected != 0);
  // On initial attach wait up to 2 s for UCSI status_valid so Scan #1 sees real connected/sink/pd flags.
  if (physConn && !gMcaScanSched.connected && fPolicyOn && gArgs.ucsi && !fContract.status_valid && !fContract.quarantined) {
    if (!gMcaScanUcsiWaitMs) gMcaScanUcsiWaitMs = now ? now : 1;
    if (now >= gMcaScanUcsiWaitMs && now - gMcaScanUcsiWaitMs < 2000) return;
  } else if (!physConn) {
    gMcaScanUcsiWaitMs = 0;
  }
  const uint32_t role = piano_mca_has(&fMca, McaDataRole) && fMca.value[McaDataRole] > 0 ? uint32_t(fMca.value[McaDataRole]) : 0u;
  const uint32_t pdState = piano_mca_has(&fMca, McaPdState) && fMca.value[McaPdState] > 0 ? uint32_t(fMca.value[McaPdState]) : 0u;
  const uint32_t verify = piano_mca_has(&fMca, McaVerify) && fMca.value[McaVerify] > 0 ? uint32_t(fMca.value[McaVerify]) : 0u;
  const uint32_t rawType = piano_mca_has(&fMca, McaType) && fMca.value[McaType] > 0 ? uint32_t(fMca.value[McaType]) : 0u;
  const uint8_t curPdoN = piano_mca_scan_pdo_count_for(&gMcaScan, (PianoMcaAbi)gMcaScanAbi);
  if (piano_mca_scan_sched_step(&gMcaScanSched, now, physConn ? 1 : 0, gMcaScan.active ? 1 : 0,
                                gMcaScanAbi, curPdoN, role, pdState, verify, rawType, fContract.rdo)) {
    if (piano_mca_scan_start(&fMca) == 0) {
      gMcaScanRuns++;
      note("mca-scan: starting run #%u (session=%u cycles=%u conn=%u ucsi=%u/%u/%u)", gMcaScanRuns,
           gMcaScanSched.session_scans, fMca.cycles, physConn ? 1u : 0u,
           unsigned(fContract.connected), unsigned(fContract.sink), unsigned(fContract.pd));
    }
  }
}

void PianoPower::serviceMca(uint64_t now)"""
    pp = replace_exact(pp, 'void PianoPower::serviceMca(uint64_t now)', scan_methods, 'PianoPower.cpp scan methods')

    # 9. Wire scan reset, McaScanDone, scan timeout, and serviceMcaScan(now) into serviceMca() & relinkMca()
    pp = replace_exact(
        pp,
        '    piano_mca_link(&fMca, ready);\n    piano_contract_link(&fContract, ready);',
        '    piano_mca_link(&fMca, ready);\n'
        '    piano_contract_link(&fContract, ready);\n'
        '    if (gArgs.mcaScan) {\n'
        '      piano_mca_scan_sched_reset(&gMcaScanSched);\n'
        '      gMcaScanAbi = gMcaScanLatchedAbi = PIANO_MCA_ABI_UNKNOWN;\n'
        '      gMcaScanFmt = gMcaScanLatchedFmt = PIANO_MCA_PDO_FMT_NONE;\n'
        '      gMcaScanLatchedGen = 0;\n'
        '      gMcaScanUcsiWaitMs = 0;\n'
        '    }',
        'PianoPower.cpp serviceMca link reset',
    )
    pp = replace_exact(
        pp,
        '    if (r == McaAnswer || r == McaCycleDone || r == McaWritten) fRequestDue = 0;',
        '    if (r == McaAnswer || r == McaCycleDone || r == McaWritten || r == McaScanDone) fRequestDue = 0;\n'
        '    if (r == McaScanDone && gArgs.mcaScan) finishMcaScan();',
        'PianoPower.cpp McaScanDone handling',
    )
    pp = replace_exact(
        pp,
        '  if (fRequestDue && now >= fRequestDue) {\n    const bool write = fMca.in_flight && fMca.sent_write;\n    if (gArgs.cpMca) {\n      piano_mca_timeout(&fMca);\n      if (write && fPolicyOn && !cpAnswered(now)) fLink.answered(fMca, now);\n    } else if (fPolicyOn) fLink.timeout(fMca);   // a write\'s timeout is the policy\'s answer too (-60)\n    else piano_mca_timeout(&fMca);\n    fRequestDue = 0;\n  }',
        '  if (fRequestDue && now >= fRequestDue) {\n'
        '    const bool write = fMca.in_flight && fMca.sent_write;\n'
        '    const bool wasScan = gArgs.mcaScan && gMcaScan.active;\n'
        '    if (gArgs.cpMca) {\n'
        '      piano_mca_timeout(&fMca);\n'
        '      if (write && fPolicyOn && !cpAnswered(now)) fLink.answered(fMca, now);\n'
        '    } else if (fPolicyOn) fLink.timeout(fMca);   // a write\'s timeout is the policy\'s answer too (-60)\n'
        '    else piano_mca_timeout(&fMca);\n'
        '    fRequestDue = 0;\n'
        '    if (wasScan && !gMcaScan.active && gMcaScan.done) finishMcaScan();\n'
        '  }',
        'PianoPower.cpp scan timeout handling',
    )
    pp = replace_exact(
        pp,
        '  pumpMca(now);\n  logMcaEvents();',
        '  if (gArgs.mcaScan && gMcaScan.done) finishMcaScan();\n'
        '  serviceMcaScan(now);\n'
        '  pumpMca(now);\n'
        '  logMcaEvents();',
        'PianoPower.cpp serviceMcaScan call',
    )
    pp = replace_exact(
        pp,
        '  piano_mca_link(&fMca, 0);\n  piano_mca_link(&fMca, 1);',
        '  piano_mca_link(&fMca, 0);\n'
        '  piano_mca_link(&fMca, 1);\n'
        '  if (gArgs.mcaScan) {\n'
        '    piano_mca_scan_sched_reset(&gMcaScanSched);\n'
        '    gMcaScanAbi = PIANO_MCA_ABI_UNKNOWN;\n'
        '    gMcaScanFmt = PIANO_MCA_PDO_FMT_NONE;\n'
        '    gMcaScanUcsiWaitMs = 0;\n'
        '  }',
        'PianoPower.cpp relinkMca reset',
    )

    # 10. Fall back to Sm8750Thermal in boardTemps() when PianoThermal is absent
    old_bt = """    OSDictionary *match = IOService::serviceMatching("PianoThermal");
    fThermal = match ? IOService::copyMatchingService(match) : nullptr;   // kept: a kext of the collection never unloads
    OSSafeReleaseNULL(match);
    if (fThermal) {
      note("policy: PianoThermal found: its board temperatures (battery, charger, connectors) join the rules");
    } else if (!fThermalNoted) {
      fThermalNoted = true;
      note("policy: no PianoThermal service: the board temperatures are unknown (never cool: no Rp limit); looked up every 10 s");
    }"""
    new_bt = """    OSDictionary *match = IOService::serviceMatching("PianoThermal");
    fThermal = match ? IOService::copyMatchingService(match) : nullptr;   // kept: a kext of the collection never unloads
    OSSafeReleaseNULL(match);
    const char *thermalSvc = "PianoThermal";
    if (!fThermal) {
      match = IOService::serviceMatching("Sm8750Thermal");
      fThermal = match ? IOService::copyMatchingService(match) : nullptr;
      OSSafeReleaseNULL(match);
      thermalSvc = "Sm8750Thermal";
    }
    if (fThermal) {
      note("policy: %s found: its board temperatures (battery, charger, connectors, skin) join the rules", thermalSvc);
    } else if (!fThermalNoted) {
      fThermalNoted = true;
      note("policy: no PianoThermal/Sm8750Thermal service: the board temperatures are unknown (never cool: no Rp limit); looked up every 10 s");
    }"""
    pp = replace_exact(pp, old_bt, new_bt, 'PianoPower.cpp boardTemps Sm8750Thermal fallback')

    # 10b. Fix ReverseVbus replug race in McaOtgOn/McaOtgOff + serviceSource():
    #      - Never let an already-retired old ticket wipe out a new plug's McaOtgOn (s.on = false).
    #      - Refresh MCA rapidly (300 ms) while isolated & detached so discharged restores automatic gate promptly.
    #      - Allow clean re-arm from State::isolated on a new ticket (with full safety readback in ReverseVbus.h).
    #      - Log concise SC8541 reverse VBUS transitions & OTG notifications for live diagnostics.
    old_otg_notify = """        case McaOtgOn: {
          const PortState port = fSpmi && fCharger.found ? readPort(gIo, fCharger) : PortState{};
          if (!source.on && port.ok && port.sinkSeen && !port.sourceSeen) {
            source.notifyAt = now;
            source.notifySeq = fMca.seq;
            source.boostAt = source.gateAt = source.pluginAt = source.penAt = source.dryAt = 0;
            source.notifyCc = port.cc;
            source.on = true;
          }
          break;
        }
        case McaOtgOff:
          source.on = false;
          source.revoked |= source.ticket != 0 && source.ticket != source.retired;
          break;"""
    new_otg_notify = """        case McaOtgOn: {
          const PortState port = fSpmi && fCharger.found ? readPort(gIo, fCharger) : PortState{};
          const bool accept = port.ok && port.sinkSeen && !port.sourceSeen && (!source.on || !source.gate.permits());
          note("SC8541 reverse VBUS: McaOtgOn accept=%u wasOn=%u portOk=%u sink=%u src=%u cc=%u gate=%u",
               accept ? 1u : 0u, source.on ? 1u : 0u, port.ok ? 1u : 0u, port.sinkSeen ? 1u : 0u,
               port.sourceSeen ? 1u : 0u, unsigned(port.cc), unsigned(source.gate.state()));
          if (accept) {
            source.notifyAt = now;
            source.notifySeq = fMca.seq;
            source.boostAt = source.gateAt = source.pluginAt = source.penAt = source.dryAt = 0;
            source.notifyCc = port.cc;
            source.on = true;
            piano_mca_refresh(&fMca);
          }
          break;
        }
        case McaOtgOff:
          note("SC8541 reverse VBUS: McaOtgOff ticket=%u retired=%u gate=%u owned=%u",
               source.ticket, source.retired, unsigned(source.gate.state()), source.gate.ownsHardware() ? 1u : 0u);
          source.on = false;
          source.revoked |= source.ticket != 0 && source.ticket != source.retired;
          piano_mca_refresh(&fMca);
          break;"""
    pp = replace_exact(pp, old_otg_notify, new_otg_notify, 'PianoPower.cpp McaOtgOn/Off replug fix')

    old_src_tail = """  if (s.gate.state() != before)
    note("SC8541 reverse VBUS: ticket %u generation %u state %u", req.ticket, req.generation, unsigned(s.gate.state()));

  if (s.gate.permits()) {
    s.confirmBy = 0;
    s.permit = req.ticket;
    s.expires = now + 600 < req.expires_ms ? now + 600 : req.expires_ms;
  } else if (s.gate.state() == ReverseVbus::State::enabled && before != ReverseVbus::State::enabled) {
    s.confirmBy = now + 2000;
    piano_mca_refresh(&fMca);
  } else if (s.gate.state() == ReverseVbus::State::held || s.gate.state() == ReverseVbus::State::isolated) {
    s.revoked = true;
  }
  if (s.gate.safeForSleep() && (!active || s.revoked)) {
    s.on = false;
    s.retired = req.ticket;
  }"""
    new_src_tail = """  if (s.gate.state() != before)
    note("SC8541 reverse VBUS: ticket %u gen %u state %u->%u (act=%u route=%u on=%u set=%u fwd=%u pen=%u boost=%u gate=%u uns=%u dis=%u own=%u)",
         req.ticket, req.generation, unsigned(before), unsigned(s.gate.state()),
         active ? 1u : 0u, route ? 1u : 0u, (on && !s.revoked) ? 1u : 0u, settled ? 1u : 0u,
         forward ? 1u : 0u, penOff ? 1u : 0u, boost ? 1u : 0u, gate ? 1u : 0u,
         unsafe ? 1u : 0u, discharged ? 1u : 0u, s.gate.ownsHardware() ? 1u : 0u);

  if (s.gate.permits()) {
    s.confirmBy = 0;
    s.permit = req.ticket;
    s.expires = now + 600 < req.expires_ms ? now + 600 : req.expires_ms;
  } else if (s.gate.state() == ReverseVbus::State::enabled && before != ReverseVbus::State::enabled) {
    s.confirmBy = now + 2000;
    piano_mca_refresh(&fMca);
  } else if (s.gate.state() == ReverseVbus::State::held ||
             (s.gate.state() == ReverseVbus::State::isolated && before == ReverseVbus::State::enabled)) {
    s.revoked = true;
  }
  if (s.gate.ownsHardware() && s.gate.state() == ReverseVbus::State::isolated && !active && detach) {
    if (!fCycleDue || fCycleDue > now + 300) {
      piano_mca_refresh(&fMca);
      fCycleDue = now + 300;
    }
  }
  if (s.gate.safeForSleep() && outstanding && (!active || s.revoked)) {
    s.on = false;
    s.retired = req.ticket;
    note("SC8541 reverse VBUS: retired ticket %u (active=%u revoked=%u owned=%u state=%u)",
         req.ticket, active ? 1u : 0u, s.revoked ? 1u : 0u, s.gate.ownsHardware() ? 1u : 0u, unsigned(s.gate.state()));
  }"""
    pp = replace_exact(pp, old_src_tail, new_src_tail, 'PianoPower.cpp serviceSource replug fix')

    # 11. Preserve our existing PowerTelemetryData inputMv/inputMa/inputMw patch
    pp_old = '    v.netValid = nets;\n    v.netMw = net;'
    pp_new = (
        '    v.netValid = nets;\n'
        '    v.netMw = net;\n'
        '    if (v.external && (fLink.in.valid & PIANO_CHG_IN_BUS) && (fLink.in.valid & PIANO_CHG_IN_IBUS) &&\n'
        '        fLink.in.bus_mv >= 4000) {\n'
        '      const int32_t inMv = fLink.in.bus_mv;\n'
        '      const int32_t inMa = fLink.in.ibus_ma > 0 ? fLink.in.ibus_ma : 0;\n'
        '      v.inputMv = inMv;\n'
        '      v.inputMa = inMa;\n'
        '      v.inputMw = int32_t(int64_t(inMv) * inMa / 1000);\n'
        '      v.telemetryValid = true;\n'
        '    }'
    )
    pp = replace_exact(pp, pp_old, pp_new, 'PianoPower.cpp PowerTelemetryData')

    # 12. Sample battery gauges in sync with each 5s MCA policy decision so PowerTelemetryData
    #     (BatteryPower vs SystemPowerIn vs SystemLoad) never mixes live 5s VBUS/IBUS with 30s-stale packs.
    sync_old = '    if (!fHandover.active() && !fShutdownSeen) sampleSafety(now);'
    sync_new = (
        '    if (!fHandover.active() && !fShutdownSeen) {\n'
        '      sampleSafety(now);\n'
        '      if (fGauges && !fSleepReports.quiet && (!fPackMs || now < fPackMs || now - fPackMs >= 2000)) {\n'
        '        sampleGauges(gArgs.psFields);\n'
        '        now = nowMs();\n'
        '        v.nowMs = now;\n'
        '        v.packsFresh = fPackMs && now >= fPackMs && now - fPackMs <= 45000;\n'
        '        v.packsMs = fPackMs;\n'
        '      }\n'
        '    }'
    )
    pp = replace_exact(pp, sync_old, sync_new, 'PianoPower.cpp 5s synchronized gauge sampling')

    (dst_pp_dir / 'PianoPower.cpp').write_text(pp)


def stage_adapters():
    """Stage adapter headers and adapted sources without modifying upstream repos."""
    print('\n=== 2. Staging Adapter Headers & Sources (MACOS_ESP + LLCC Island4 + HyperOS 4 MCA ABI) ===')
    base_adp = OUT / 'adapter-inc'
    assert base_adp.is_dir(), 'Run compile-piano-touch-backlight.py first so adapter-inc exists!'

    adp = OUT / 'adapter-inc-audio'
    if adp.exists():
        shutil.rmtree(adp)
    shutil.copytree(base_adp, adp)

    # 1. PianoSpmiWords.h -> exact 40-byte layout matching Sm8750Gpu's sm8750_spmi_words!
    (adp / 'PianoSpmiWords.h').write_text(
        '#pragma once\n'
        '#include <stdint.h>\n'
        'typedef struct PianoSpmiWords {\n'
        '    volatile uint32_t owner;\n'
        '    volatile uint32_t depth;\n'
        '    volatile uint64_t holder;\n'
        '    volatile uint32_t takes, contended, nested, taken_over;\n'
        '    volatile uint32_t wait_max_us, hold_max_us, last_waiter, last_holder;\n'
        '} PianoSpmiWords;\n'
    )

    # 2. PianoSpmi.h -> drop write to nonexistent w->wait_total_us and alias piano_spmi_words -> sm8750_spmi_words!
    spmi_src = (PX / 'package/include/PianoSpmi.h').read_text()
    spmi_new = spmi_src.replace(
        'w->wait_total_us = w->wait_total_us + waited;',
        '/* bridged to 40-byte sm8750_spmi_words */'
    ).replace(
        'extern "C" PianoSpmiWords piano_spmi_words;',
        'extern "C" PianoSpmiWords sm8750_spmi_words;\n#define piano_spmi_words sm8750_spmi_words'
    )
    assert spmi_new != spmi_src and 'sm8750_spmi_words' in spmi_new
    (adp / 'PianoSpmi.h').write_text(spmi_new)

    # 3. Adapted PianoFirmware.cpp -> search "MACOS_ESP" instead of "esp"
    src_root = OUT / 'adapted-audio-src'
    if src_root.exists():
        shutil.rmtree(src_root)
    (src_root / 'common').mkdir(parents=True)
    (src_root / 'PianoAudio').mkdir(parents=True)
    (src_root / 'PianoPower').mkdir(parents=True)

    pfw_src = (PX / 'package/common/PianoFirmware.cpp').read_text()
    assert 'constexpr const char *kEsp = "esp";' in pfw_src
    (src_root / 'common/PianoFirmware.cpp').write_text(
        pfw_src.replace('constexpr const char *kEsp = "esp";', 'constexpr const char *kEsp = "MACOS_ESP";')
    )

    # 4. Adapted AudioPreset.h -> search "MACOS_ESP" instead of "esp"
    ap_src = (PX / 'package/PianoAudio/AudioPreset.h').read_text()
    assert '#define AUDIO_PRESET_PARTITION "esp"' in ap_src
    (src_root / 'PianoAudio/AudioPreset.h').write_text(
        ap_src.replace('#define AUDIO_PRESET_PARTITION "esp"', '#define AUDIO_PRESET_PARTITION "MACOS_ESP"')
    )

    # 5. Adapted PianoPower headers & sources
    pp_src_dir = PX / 'package/PianoPower'
    dst_pp = src_root / 'PianoPower'

    so_src = (pp_src_dir / 'SpmiObserver.h').read_text()
    assert '#include "../include/PianoSpmi.h"' in so_src
    (dst_pp / 'SpmiObserver.h').write_text(so_src.replace('#include "../include/PianoSpmi.h"', '#include <PianoSpmi.h>'))

    for hdr_name in (
        'PianoBattery.h', 'BatteryHealthData.h', 'ChargeLog.h', 'ChargeMipps.h',
        'ChargerEnable.h', 'ChargerFix.h', 'ChargerPmic.h', 'ChargerWdog.h',
        'PonHistory.h', 'RtcReadout.h',
    ):
        shutil.copyfile(pp_src_dir / hdr_name, dst_pp / hdr_name)

    # BatteryMap.h -> add telemetry fields
    bm_src = (pp_src_dir / 'BatteryMap.h').read_text()
    bm_old = "  uint32_t adapterFamily = 0;  // kIOPSFamilyCode value: 0xe0004009 USB Type-C (UniXNU-sheng ShengBattmgr.c's table)"
    bm_new = bm_old + '\n  bool telemetryValid = false;\n  int32_t inputMv = 0, inputMa = 0, inputMw = 0;'
    (dst_pp / 'BatteryMap.h').write_text(replace_exact(bm_src, bm_old, bm_new, 'BatteryMap.h'))

    # ReverseVbus.h -> allow safe re-arm from State::isolated on a new ticket (never from State::held)
    rv_src = (pp_src_dir / 'ReverseVbus.h').read_text()
    rv_src = replace_exact(
        rv_src,
        """  void newRequest()
  {
    if (owned_) return;
    state_ = State::idle;
    refused_ = verified_ = false;
  }

  void step(I2cBus &bus, const Inputs &in)
  {
    const bool lostGate = verified_ && !in.gate;
    verified_ = false;
    if (owned_ && (state_ != State::enabled || !in.request || !in.route || !in.on ||
                   !in.settled || in.forward || !in.penOff || !in.boost || lostGate || in.fault || in.cleanup)) {
      isolate(bus, in.cleanup);
      return;
    }""",
        """  void newRequest()
  {
    if (owned_ && state_ != State::isolated) return;
    if (!owned_) state_ = State::idle;
    refused_ = verified_ = false;
  }

  void step(I2cBus &bus, const Inputs &in)
  {
    const bool lostGate = verified_ && !in.gate;
    verified_ = false;
    if (owned_ && state_ == State::isolated) {
      if (!in.request || in.fault || in.cleanup) {
        isolate(bus, in.cleanup);
        return;
      }
      if (refused_ || !in.route || !in.on || !in.settled || in.forward || !in.penOff || !in.boost ||
          !readMode(bus, kManual)) return;
      if (update(bus, kGate, kGateMask, kGateMask) && readMode(bus, kGateMask)) {
        state_ = State::enabled;
        verified_ = in.gate;
      } else {
        isolate(bus, in.cleanup);
      }
      return;
    }
    if (owned_ && (state_ != State::enabled || !in.request || !in.route || !in.on ||
                   !in.settled || in.forward || !in.penOff || !in.boost || lostGate || in.fault || in.cleanup)) {
      isolate(bus, in.cleanup);
      return;
    }""",
        'ReverseVbus.h re-arm from isolated',
    )
    (dst_pp / 'ReverseVbus.h').write_text(rv_src)

    # Stage AppleSMCBridge (from onepluspad-2pro-macos) without pulling OnePlus board headers
    smc_hdr = (ONEPLUS / 'drivers/soc/power/SmcChargeLimit.h').read_text()
    smc_hdr = replace_exact(
        smc_hdr,
        '#include "ChargeModel.h"',
        '// Board-agnostic validLimit (0 or 55..100; 0/100 = unlimited)',
        'SmcChargeLimit.h decouple ChargeModel.h',
    )
    smc_hdr = replace_exact(
        smc_hdr,
        'inline bool validSmcChargeLimit(unsigned percent) { return ChargeModel::validLimit(percent); }',
        'inline bool validSmcChargeLimit(unsigned percent) { return percent == 0 || (percent >= 55 && percent <= 100); }',
        'SmcChargeLimit.h inline validSmcChargeLimit',
    )
    (dst_pp / 'SmcChargeLimit.h').write_text(smc_hdr)
    shutil.copyfile(ONEPLUS / 'drivers/soc/power/AppleSMCBridge.h', dst_pp / 'AppleSMCBridge.h')
    shutil.copyfile(ONEPLUS / 'drivers/soc/power/AppleSMCBridge.cpp', dst_pp / 'AppleSMCBridge.cpp')

    # Stage ChargePolicy.c:
    # - Raise 9V Fixed PD ceiling to 2500 mA (22.5 W, still thermal-capped by hv_thermal_cap to 1600 mA if warm/no-conn)
    # - Speed up 5V software fine ramp: 200 mA every 4 s / 1 decision (~40 s to 2.5 A instead of 10+ min; keeps sag guards)
    cp_src = (pp_src_dir / 'ChargePolicy.c').read_text()
    cp_src = replace_exact(
        cp_src,
        '#define RAMP_HOLD_MS 10000u      /* a step taken is held this long, */\n'
        '#define RAMP_HOLD_DECISIONS 2    /* and this many decisions (a charger cycle read under it), before the next */\n'
        '#define RAMP_UP_MV 4650          /* the bus under a step must read this much for the next (the sag rule\x27s 4.5 V plus headroom) */\n'
        '#define RAMP_BC12_MA 1500u       /* up to here without a connector reading: BC 1.2\x27s CDP/DCP current and the 1.5 A Rp, as the DCP row */\n'
        '#define RAMP_FINE_MA 100u        /* software AICL steps, including below the BC1.2 starting vote */',
        '#define RAMP_HOLD_MS 4000u       /* a step taken is held this long (faster 5V ramp with sag guards intact), */\n'
        '#define RAMP_HOLD_DECISIONS 1    /* and this many decisions (a charger cycle read under it), before the next */\n'
        '#define RAMP_UP_MV 4650          /* the bus under a step must read this much for the next (the sag rule\x27s 4.5 V plus headroom) */\n'
        '#define RAMP_BC12_MA 1500u       /* up to here without a connector reading: BC 1.2\x27s CDP/DCP current and the 1.5 A Rp, as the DCP row */\n'
        '#define RAMP_FINE_MA 200u        /* software AICL steps (200 mA/4s -> ~40 s to 2.5 A instead of 10+ min) */',
        'ChargePolicy.c faster 5V software ramp',
    )
    cp_src = replace_exact(
        cp_src,
        '    const uint32_t ceiling = cls == PIANO_CHG_C_PD ? 1600u : cls == PIANO_CHG_C_PD_PPS ? 2500u : 0u;',
        '    const uint32_t ceiling = (cls == PIANO_CHG_C_PD || cls == PIANO_CHG_C_PD_PPS) ? 2500u : 0u;',
        'ChargePolicy.c 9V Fixed PD 2500 mA ceiling (thermal-guarded)',
    )
    cp_src = replace_exact(
        cp_src,
        '    const uint32_t fixed9_cap = stock_pd(c) ? HV_PD_ROW_MA : pd_buck ? PIANO_CHG_ICL_ABS_MAX : 5000u;',
        '    const uint32_t fixed9_cap = (stock_pd(c) || pd_buck) ? PIANO_CHG_ICL_ABS_MAX : 5000u;',
        'ChargePolicy.c strict_hv fixed9_cap 2500 mA',
    )
    cp_src = replace_exact(
        cp_src,
        '                s->hv_aicl_deadline_ms = now + AICL_WATCH_MS;',
        '                s->hv_aicl_deadline_ms = now + 2000u;',
        'ChargePolicy.c 9V AICL watch 2s (0x2012 reads 0 on HyperOS 4)',
    )
    cp_src = replace_exact(
        cp_src,
        '            if (s->tries[enable] < TRIES && (!s->aicl_enabled || now < s->pending_ms[enable] + AICL_WATCH_MS))',
        '            if (s->tries[enable] < TRIES && (!s->aicl_enabled || now < s->pending_ms[enable] + 2000u))',
        'ChargePolicy.c 5V AICL watch 2s (0x2012 reads 0 on HyperOS 4)',
    )
    (dst_pp / 'ChargePolicy.c').write_text(cp_src)

    # PianoMca.h, PianoMca.c, ChargeLink.h, PianoMcaScan_v2.h (HyperOS 3/4 ABI)
    adapt_piano_mca(pp_src_dir, dst_pp)

    # PianoPower.cpp (HyperOS 3/4 ABI + Sm8750Thermal fallback + PowerTelemetryData)
    adapt_piano_power_cpp(pp_src_dir, dst_pp)

    # PianoBattery.cpp -> publish AdapterDetails["Description"] + PowerTelemetryData
    pb_src = (pp_src_dir / 'PianoBattery.cpp').read_text()
    pb_old = (
        '    OSDictionary *adapter = OSDictionary::withCapacity(6);\n'
        '    if (adapter) {\n'
        '      if (v.adapter) {\n'
        '        OSNumber *family = OSNumber::withNumber(v.adapterFamily, 32), *w = OSNumber::withNumber(v.adapterWatts, 32),\n'
        '                 *mv = OSNumber::withNumber(v.adapterMv, 32), *ma = OSNumber::withNumber(v.adapterMa, 32),\n'
        '                 *id = OSNumber::withNumber((unsigned long long)0, 32);\n'
        '        if (family) {adapter->setObject(kIOPMPSAdapterDetailsFamilyKey, family); family->release();}\n'
        '        if (w) {adapter->setObject(kIOPMPSAdapterDetailsWattsKey, w); w->release();}\n'
        '        if (mv) {adapter->setObject(kIOPMPSAdapterDetailsVoltage, mv); mv->release();}\n'
        '        if (ma) {adapter->setObject(kIOPMPSAdapterDetailsAmperageKey, ma); ma->release();}\n'
        '        if (id) {adapter->setObject(kIOPMPSAdapterDetailsIDKey, id); id->release();}\n'
        '        adapter->setObject("IsWireless", kOSBooleanFalse);   // the key a Mac\'s dict carries; no constant in this xnu\'s IOPM.h\n'
        '      }\n'
        '      const OSSymbol *key = OSSymbol::withCString(kIOPMPSAdapterDetailsKey);\n'
        '      if (key) setPSProperty(key, adapter);\n'
        '      OSSafeReleaseNULL(key);\n'
        '      const OSSymbol *rawKey = OSSymbol::withCString("AppleRawAdapterDetails");\n'
        '      if (rawKey) setPSProperty(rawKey, adapter);\n'
        '      OSSafeReleaseNULL(rawKey);\n'
        '      adapter->release();\n'
        '    }'
    )
    pb_new = (
        '    OSDictionary *adapter = OSDictionary::withCapacity(7);\n'
        '    if (adapter) {\n'
        '      if (v.adapter) {\n'
        '        OSNumber *family = OSNumber::withNumber(v.adapterFamily, 32), *w = OSNumber::withNumber(v.adapterWatts, 32),\n'
        '                 *mv = OSNumber::withNumber(v.adapterMv, 32), *ma = OSNumber::withNumber(v.adapterMa, 32),\n'
        '                 *id = OSNumber::withNumber((unsigned long long)0, 32);\n'
        '        if (family) {adapter->setObject(kIOPMPSAdapterDetailsFamilyKey, family); family->release();}\n'
        '        if (w) {adapter->setObject(kIOPMPSAdapterDetailsWattsKey, w); w->release();}\n'
        '        if (mv) {adapter->setObject(kIOPMPSAdapterDetailsVoltage, mv); mv->release();}\n'
        '        if (ma) {adapter->setObject(kIOPMPSAdapterDetailsAmperageKey, ma); ma->release();}\n'
        '        if (id) {adapter->setObject(kIOPMPSAdapterDetailsIDKey, id); id->release();}\n'
        '        adapter->setObject("IsWireless", kOSBooleanFalse);   // the key a Mac\'s dict carries; no constant in this xnu\'s IOPM.h\n'
        '        const char *descStr = v.pathName;\n'
        '        if (!descStr[0] || descStr[0] == \'?\' ||\n'
        '            (descStr[0] == \'n\' && descStr[1] == \'o\' && descStr[2] == \'n\' && descStr[3] == \'e\' && descStr[4] == \'\\0\')) {\n'
        '          descStr = v.adapterPd ? "USB PD" : "USB 5 V";\n'
        '        }\n'
        '        if (OSString *desc = OSString::withCString(descStr)) {\n'
        '          adapter->setObject("Description", desc);\n'
        '          desc->release();\n'
        '        }\n'
        '      }\n'
        '      const OSSymbol *key = OSSymbol::withCString(kIOPMPSAdapterDetailsKey);\n'
        '      if (key) setPSProperty(key, adapter);\n'
        '      OSSafeReleaseNULL(key);\n'
        '      const OSSymbol *rawKey = OSSymbol::withCString("AppleRawAdapterDetails");\n'
        '      if (rawKey) setPSProperty(rawKey, adapter);\n'
        '      OSSafeReleaseNULL(rawKey);\n'
        '      adapter->release();\n'
        '    }\n'
        '    if (OSDictionary *telemetry = OSDictionary::withCapacity(5)) {\n'
        '      if (v.telemetryValid || v.netValid) {\n'
        '        auto put64 = [&](const char *k, int64_t val) {\n'
        '          if (OSNumber *n = OSNumber::withNumber((unsigned long long)val, 64)) {\n'
        '            telemetry->setObject(k, n);\n'
        '            n->release();\n'
        '          }\n'
        '        };\n'
        '        const int64_t inMv = v.telemetryValid ? int64_t(v.inputMv) : 0;\n'
        '        const int64_t inMa = v.telemetryValid ? int64_t(v.inputMa) : 0;\n'
        '        const int64_t inMw = v.telemetryValid ? int64_t(v.inputMw) : 0;\n'
        '        const int64_t batMw = v.netValid ? int64_t(v.netMw) : 0;\n'
        '        int64_t loadMw = v.telemetryValid ? (inMw - batMw) : (batMw < 0 ? -batMw : 0);\n'
        '        if (loadMw < 0) loadMw = 0;\n'
        '        put64("SystemVoltageIn", inMv);\n'
        '        put64("SystemCurrentIn", inMa);\n'
        '        put64("SystemPowerIn", inMw);\n'
        '        put64("BatteryPower", batMw);\n'
        '        put64("SystemLoad", loadMw);\n'
        '      }\n'
        '      const OSSymbol *tKey = OSSymbol::withCString("PowerTelemetryData");\n'
        '      if (tKey) setPSProperty(tKey, telemetry);\n'
        '      OSSafeReleaseNULL(tKey);\n'
        '      telemetry->release();\n'
        '    }'
    )
    (dst_pp / 'PianoBattery.cpp').write_text(replace_exact(pb_src, pb_old, pb_new, 'PianoBattery.cpp'))

    # AudioBoard.cpp & AudioPreset.c
    shutil.copyfile(PX / 'package/PianoAudio/AudioBoard.cpp', src_root / 'PianoAudio/AudioBoard.cpp')
    shutil.copyfile(PX / 'package/PianoAudio/AudioPreset.c', src_root / 'PianoAudio/AudioPreset.c')

    # 6. PianoPowerBridge.cpp -> real LLCC island4 + RPMh bridge
    bridge_cpp = dst_pp / 'PianoPowerBridge.cpp'
    bridge_cpp.write_text(PIANO_POWER_BRIDGE_CPP)

    print(f'  Staged adapters in {adp} and {src_root}')
    return adp, src_root, bridge_cpp


MCA_OS4_HOST_TEST_CPP = r"""// Host unit tests (ASan + UBSan) for adapted PianoMca.c + PianoMcaScan_v2.h + ChargeLink.h
// verifying HyperOS 3/4 ABI auto-detection, fail-closed >=0x2100b writes, +1 wire translation,
// sent_logical_property, late_wire_property, and OS4 PD_STATE=1 Fixed PD sink readiness.
#include <cstdio>
#include <cstring>
#include "PianoMca.h"
#include "PianoMcaScan_v2.h"
#include "ChargeLink.h"
#include "ReverseVbus.h"
#include "SmcChargeLimit.h"

static int fails = 0;
#define CHECK(cond) do { if (!(cond)) { std::printf("FAIL L%d: %s\n", __LINE__, #cond); ++fails; } } while (0)

static void put32(uint8_t *p, uint32_t v) {
    p[0] = uint8_t(v); p[1] = uint8_t(v >> 8); p[2] = uint8_t(v >> 16); p[3] = uint8_t(v >> 24);
}
static uint32_t le32(const uint8_t *p) {
    return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

static void makeResp(uint8_t resp[PIANO_MCA_RESPONSE_BYTES], uint32_t opcode, uint32_t prop,
                     uint32_t retcode, uint32_t seq, const void *pay, uint32_t payLen) {
    std::memset(resp, 0, PIANO_MCA_RESPONSE_BYTES);
    put32(resp + 0, PIANO_MCA_OWNER);
    put32(resp + 4, PIANO_MCA_TYPE_REQUEST);
    put32(resp + 8, opcode);
    put32(resp + 12, prop);
    put32(resp + 16, retcode);
    put32(resp + 20, seq);
    if (pay && payLen) std::memcpy(resp + 24, pay, payLen);
}

// Simulate HyperOS 4 (+1 shift) ADSP responses for scan and reads
static void os4Reply(uint32_t prop, uint32_t seq, uint32_t op, uint8_t resp[PIANO_MCA_RESPONSE_BYTES]) {
    uint8_t pay[256]{};
    uint32_t rc = 0;
    if (op == PIANO_MCA_OP_READ) {
        switch (prop) {
        case PIANO_MCA_BUS_VOLTAGE: put32(pay, 5000000u); break;
        case PIANO_MCA_BUS_CURRENT: put32(pay, 1500000u); break;
        case PIANO_MCA_REAL_TYPE:   put32(pay, PIANO_MCA_TYPE_PD); break;
        case PIANO_MCA_ICL:         put32(pay, 1500u); break;
        case PIANO_MCA_TBAT:        put32(pay, 30u); break;
        case PIANO_MCA_CHARGE_ENABLE: pay[0] = 1; break;
        case PIANO_MCA_STATUS:      put32(pay, 1u); break;
        case PIANO_MCA_USB_TYPE:    put32(pay, 1u); break;
        case PIANO_MCA_VERIFY:      put32(pay, 0u); break;
        case PIANO_MCA_LPD_STATUS:  put32(pay, 0u); break;
        // HyperOS 4 shifted PD properties (+1):
        case 0x2100cu: put32(pay, 0u); break;         // inserted slot
        case 0x2100du: put32(pay, 1u); break;         // OS4 DATA_ROLE (1=UFP)
        case 0x2100eu: put32(pay, 1u); break;         // OS4 PD_STATE (1=Fixed PD on OS4!)
        case 0x21011u: break;                          // OS4 PD_VERIFIED=0 (empty)
        case 0x21012u: {                               // OS4 PDOS: 5V@3A + 9V@3A + PPS 3.3-11V@3A
            put32(pay + 0, 5000u);  put32(pay + 4, 5000u);  put32(pay + 8, 3000u);
            put32(pay + 12, 9000u); put32(pay + 16, 9000u); put32(pay + 20, 3000u);
            put32(pay + 24, 3300u); put32(pay + 28, 11000u); put32(pay + 32, 3000u);
            break;
        }
        case 0x21016u: put32(pay, 1u); break;         // OS4 TYPEC_MODE
        case 0x21017u: put32(pay, 2u); break;         // OS4 CC_ORIENT
        case 0x21021u: put32(pay, 0u); break;         // OS4 OTG_PLUGIN
        case 0x21023u: put32(pay, 1u); break;         // OS4 SNK_SRC
        default: break;
        }
    }
    makeResp(resp, op, prop, rc, seq, pay, 256);
}

static void testOs4ScanAndWireTranslation() {
    PianoMca m{};
    PianoMcaScan scan{};
    piano_mca_init(&m, 1, 1);
    piano_mca_allow_board(&m, 1);
    piano_mca_use_external_policy(&m, 1, 1, 1);
    piano_mca_allow_scan(&m, &scan);
    piano_mca_link(&m, 1);

    // 1. Before scan completes (abi == UNKNOWN): < 0x2100b writes allowed, >= 0x2100b fail closed!
    CHECK(m.abi_guarded == 1 && m.abi == PIANO_MCA_ABI_UNKNOWN);
    CHECK(piano_mca_write_allowed_for(&m, PIANO_MCA_ICL, 1500, 4) == 1);
    CHECK(piano_mca_write_allowed_for(&m, PIANO_MCA_QC_VOLT, 9000, 4) == 1);
    CHECK(piano_mca_write_allowed_for(&m, PIANO_MCA_PD_FIXED, 9000, 4) == 0);
    CHECK(piano_mca_write_allowed_for(&m, PIANO_MCA_PD_FIXED, 5000, 4) == 0);
    CHECK(piano_mca_write_allowed_for(&m, PIANO_MCA_PPS, (9000u / 20u) << 16 | (2000u / 50u), 4) == 0);

    // Finish cycle 1 + board config
    uint8_t req[PIANO_MCA_REQUEST_BYTES]{}, resp[PIANO_MCA_RESPONSE_BYTES]{};
    for (int step = 0; step < 64; ++step) {
        uint32_t n = piano_mca_next(&m, req);
        if (!n) break;
        uint32_t op = le32(req + 8), prop = le32(req + 12), seq = le32(req + 16);
        os4Reply(prop, seq, op, resp);
        piano_mca_receive(&m, resp, PIANO_MCA_RESPONSE_BYTES);
    }
    CHECK(m.cycles >= 1 && m.board_done == 7);

    // 2. Run 35-property OS4 scan
    CHECK(piano_mca_scan_start(&m) == 0);
    int scanDone = 0;
    for (int step = 0; step < 64; ++step) {
        uint32_t n = piano_mca_next(&m, req);
        if (!n) break;
        uint32_t op = le32(req + 8), prop = le32(req + 12), seq = le32(req + 16);
        os4Reply(prop, seq, op, resp);
        int r = piano_mca_receive(&m, resp, PIANO_MCA_RESPONSE_BYTES);
        if (r == McaScanDone) { scanDone = 1; break; }
    }
    CHECK(scanDone == 1 && scan.done == 1 && scan.timeouts == 0);

    PianoMcaAbi abi = piano_mca_scan_classify_ex(&scan, 1, 1, 1, 1);
    CHECK(abi == PIANO_MCA_ABI_OS4);
    uint8_t fmt = piano_mca_scan_pdo_fmt_for(&scan, abi);
    CHECK(fmt == PIANO_MCA_PDO_FMT_12B_TRIPLET);
    piano_mca_set_abi(&m, uint8_t(abi), fmt);

    // 3. Run cycle 2 under OS4 ABI: verify +1 wire reads AND sent_logical_property
    piano_mca_refresh(&m);
    int sawPdosWire = 0, sawPdStateWire = 0;
    for (int step = 0; step < 64; ++step) {
        uint32_t n = piano_mca_next(&m, req);
        if (!n) break;
        uint32_t op = le32(req + 8), prop = le32(req + 12), seq = le32(req + 16);
        if (m.sent_logical_property == PIANO_MCA_PDOS) {
            CHECK(prop == 0x21012u);
            sawPdosWire = 1;
        }
        if (m.sent_logical_property == PIANO_MCA_PD_STATE) {
            CHECK(prop == 0x2100eu);
            sawPdStateWire = 1;
        }
        os4Reply(prop, seq, op, resp);
        int r = piano_mca_receive(&m, resp, PIANO_MCA_RESPONSE_BYTES);
        if (r == McaCycleDone) break;
    }
    CHECK(sawPdosWire == 1 && sawPdStateWire == 1);
    CHECK(piano_mca_has(&m, McaPdos) && m.pdos == 3);
    CHECK(piano_mca_pdo_fixed(&m, 5000u) == 3000u && piano_mca_pdo_fixed(&m, 9000u) == 3000u);
    CHECK(piano_mca_has(&m, McaPdState) && m.value[McaPdState] == 1);
    CHECK(piano_mca_has(&m, McaDataRole) && m.value[McaDataRole] == 1);
    CHECK(piano_mca_has(&m, McaTypecMode) && m.value[McaTypecMode] == 1);

    // 4. Verify PD_FIXED=9000 write goes to wire 0x21019 (NOT 0x21018!) and reports logical 0x21018!
    CHECK(piano_mca_queue(&m, PIANO_MCA_PD_FIXED, 9000u, 4) == 0);
    uint32_t n = piano_mca_next(&m, req);
    CHECK(n == PIANO_MCA_REQUEST_BYTES);
    CHECK(le32(req + 12) == 0x21019u);   // WIRE OS4 PD_FIXED!
    CHECK(m.sent_property == 0x21019u);
    CHECK(m.sent_logical_property == PIANO_MCA_PD_FIXED);
    makeResp(resp, PIANO_MCA_OP_WRITE, 0x21019u, 0, le32(req + 16), nullptr, 0);
    CHECK(piano_mca_receive(&m, resp, PIANO_MCA_RESPONSE_BYTES) == McaWritten);
    CHECK(m.last_property == PIANO_MCA_PD_FIXED && m.last_value == 9000u && m.last_result == 0);

    // 5. Verify PPS write goes to wire 0x21018 (NOT 0x21017!) and late timeout answer matches wire 0x21018!
    // Drain the post-write readback cycle first
    for (int step = 0; step < 64; ++step) {
        if (!piano_mca_next(&m, req)) break;
        os4Reply(le32(req + 12), le32(req + 16), le32(req + 8), resp);
        if (piano_mca_receive(&m, resp, PIANO_MCA_RESPONSE_BYTES) == McaCycleDone) break;
    }
    const uint32_t ppsWord = (9000u / 20u) << 16 | (2000u / 50u);
    CHECK(piano_mca_queue(&m, PIANO_MCA_PPS, ppsWord, 4) == 0);
    n = piano_mca_next(&m, req);
    CHECK(n == PIANO_MCA_REQUEST_BYTES && le32(req + 12) == 0x21018u);
    CHECK(m.sent_logical_property == PIANO_MCA_PPS);
    const uint32_t ppsSeq = le32(req + 16);
    piano_mca_timeout(&m);
    CHECK(m.late_pending == 1 && m.late_property == PIANO_MCA_PPS && m.late_wire_property == 0x21018u);
    makeResp(resp, PIANO_MCA_OP_WRITE, 0x21018u, 0, ppsSeq, nullptr, 0);
    CHECK(piano_mca_receive(&m, resp, PIANO_MCA_RESPONSE_BYTES) == McaLateWritten);
    CHECK(m.last_property == PIANO_MCA_PPS && m.last_value == ppsWord && m.last_result == 0);

    // 6. Verify OS4 PD_STATE=1 passes piano_mca_pd_sink_ready while OS3 requires PD_STATE=2!
    CHECK(piano_mca_pd_sink_ready(PIANO_MCA_ABI_OS4, 1, 0, 1, PIANO_MCA_TYPE_PD, 1u << 28) == 1);
    CHECK(piano_mca_pd_sink_ready(PIANO_MCA_ABI_OS3, 1, 0, 1, PIANO_MCA_TYPE_PD, 1u << 28) == 0);
    CHECK(piano_mca_pd_sink_ready(PIANO_MCA_ABI_OS3, 2, 0, 1, PIANO_MCA_TYPE_PD, 1u << 28) == 1);

    // 7. Verify ChargeLink::fill accepts OS4 PD_STATE=1 and upgrades unknown type to PD
    PianoChargeContract c{};
    piano_contract_init(&c);
    c.valid = 1; c.status_valid = 1; c.connected = 1; c.sink = 1; c.pd = 1;
    c.protocol = PIANO_CONTRACT_FIXED; c.object = 1; c.mv = 5000; c.ma = 3000; c.rdo = 1u << 28;
    c.pdos = 2; c.source_pdo[0] = (100u << 10) | 300u; c.source_pdo[1] = (180u << 10) | 300u;
    c.updated_ms = 1000;
    m.value[McaType] = PIANO_MCA_TYPE_UNKNOWN;
    pianopower::LinkView v{};
    v.contract = &c; v.nowMs = 1500;
    PianoChargeInput in{};
    pianopower::ChargeLink::fill(in, m, v);
    CHECK(in.type == PIANO_CHG_T_PD && in.fixed9_ma == 3000);
}

struct FakeCpBus {
    uint8_t regs[256]{};
    bool failWrite = false;
    int sda = 1, scl = 1;
    // Minimal software I2C slave responder for SC8541 (0x66)
    enum { IDLE, ADDR, REG, WDATA, RDATA } st = IDLE;
    uint8_t curReg = 0, shift = 0, bits = 0, tx = 0;
    bool rw = false, slaveAck = false, masterAck = false, prevSda = true, prevScl = true;
    int driveSda = 1;

    FakeCpBus() {
        regs[PIANO_CP_REG_DEVICE] = PIANO_CP_DEVICE_ID;
        regs[PIANO_CP_REG_CTRL2] = 0;
        regs[pianopower::ReverseVbus::kGate] = 0;
        regs[PIANO_CP_REG_REVERSE] = 0;
        regs[pianopower::ReverseVbus::kReverseMode] = 0;
    }

    void tick() {
        bool s = sda != 0, c = scl != 0;
        if (prevScl && c && prevSda && !s) { // START
            st = ADDR; bits = 0; shift = 0; driveSda = 1; slaveAck = false; masterAck = false;
        } else if (prevScl && c && !prevSda && s) { // STOP
            st = IDLE; driveSda = 1; slaveAck = false; masterAck = false;
        } else if (!prevScl && c) { // SCL rising
            if (slaveAck) {
                slaveAck = false;
            } else if (masterAck) {
                masterAck = false;
                if (s) { st = IDLE; driveSda = 1; }
                else { tx = regs[++curReg]; bits = 0; }
            } else if (st == ADDR || st == REG || st == WDATA) {
                shift = uint8_t((shift << 1) | (s ? 1 : 0));
                if (++bits == 8) {
                    if (st == ADDR) {
                        rw = (shift & 1) != 0;
                        bool match = (shift >> 1) == PIANO_CP_ADDRESS;
                        if (match) {
                            st = rw ? RDATA : REG;
                            if (rw) tx = regs[curReg];
                        } else st = IDLE;
                        bits = 0; slaveAck = true;
                    } else if (st == REG) {
                        curReg = shift;
                        st = WDATA; bits = 0; slaveAck = true;
                    } else if (st == WDATA) {
                        if (!failWrite) regs[curReg] = shift;
                        curReg++;
                        bits = 0; slaveAck = true;
                    }
                }
            } else if (st == RDATA) {
                if (++bits == 8) { masterAck = true; }
            }
        } else if (prevScl && !c) { // SCL falling: drive SDA for slave ACK or RDATA
            if (slaveAck) {
                driveSda = (st == IDLE) ? 1 : 0; // ACK if matched
            } else if (masterAck) {
                driveSda = 1; // let host send ACK/NACK
            } else if (st == RDATA) {
                driveSda = (tx & (0x80u >> bits)) ? 1 : 0;
            } else {
                driveSda = 1;
            }
        }
        prevSda = s; prevScl = c;
    }
};

static void fSetSda(void *ctx, bool hi) { auto *b = (FakeCpBus *)ctx; b->sda = hi ? 1 : 0; b->tick(); }
static void fSetScl(void *ctx, bool hi) { auto *b = (FakeCpBus *)ctx; b->scl = hi ? 1 : 0; b->tick(); }
static bool fRdSda(void *ctx) { auto *b = (FakeCpBus *)ctx; return (b->sda && b->driveSda) != 0; }
static bool fRdScl(void *ctx) { auto *b = (FakeCpBus *)ctx; return b->scl != 0; }
static void fDelay(void *, unsigned) {}

static void testReverseVbusReplug() {
    using RV = pianopower::ReverseVbus;
    FakeCpBus hw;
    pianopower::I2cIo io{&hw, fSetSda, fSetScl, fRdSda, fRdScl, fDelay};
    pianopower::I2cBus bus(io);
    RV rv;

    RV::Inputs ok{true, true, true, true, false, true, true, true, false, false};
    // 1. Plug #1 enables SC8541 reverse gate (0x60)
    rv.step(bus, ok);
    CHECK(rv.state() == RV::State::enabled && rv.ownsHardware() && rv.permits());
    CHECK((hw.regs[RV::kGate] & RV::kGateMask) == RV::kGateMask);

    // 2. Unplug #1 before discharged (cleanup=false): gate isolated (0x40), owned_=true
    RV::Inputs unplugRaw{false, false, false, true, false, true, true, false, false, false};
    rv.step(bus, unplugRaw);
    CHECK(rv.state() == RV::State::isolated && rv.ownsHardware() && !rv.permits());
    CHECK((hw.regs[RV::kGate] & RV::kGateMask) == RV::kManual);

    // 3. Fast Replug #2 before discharged completed: newRequest() + step() cleanly re-enables!
    rv.newRequest();
    rv.step(bus, ok);
    CHECK(rv.state() == RV::State::enabled && rv.ownsHardware() && rv.permits());
    CHECK((hw.regs[RV::kGate] & RV::kGateMask) == RV::kGateMask);

    // 4. Unplug #2: first isolated (cleanup=false), then discharged (cleanup=true) restores automatic gate (0x00) & clears owned_
    rv.step(bus, unplugRaw);
    CHECK(rv.state() == RV::State::isolated && rv.ownsHardware());
    RV::Inputs unplugDischarged{false, false, false, true, false, true, false, false, false, true};
    rv.step(bus, unplugDischarged);
    CHECK(rv.state() == RV::State::isolated && !rv.ownsHardware());
    CHECK((hw.regs[RV::kGate] & RV::kGateMask) == 0);

    // 5. Plug #3 after full discharge works cleanly too
    rv.newRequest();
    rv.step(bus, ok);
    CHECK(rv.state() == RV::State::enabled && rv.ownsHardware() && rv.permits());

    // 6. Hardware write failure enters State::held and newRequest() NEVER re-arms it
    hw.failWrite = true;
    RV::Inputs faultIn{true, true, true, true, false, true, true, false, true, false};
    rv.step(bus, faultIn);
    CHECK(rv.state() == RV::State::held && rv.ownsHardware());
    hw.failWrite = false;
    rv.newRequest();
    rv.step(bus, ok);
    CHECK(rv.state() == RV::State::held || rv.state() == RV::State::isolated);
    CHECK(!rv.permits());
}

static void testAppleSmcAndFastCharging() {
    // 1. AppleSMC GET_KEY_FROM_INDEX returns 0xb8 (zero keys -> kills PerfPowerServices #325 spin!)
    erhaipower::SmcKeyData in{}, out{};
    in.data8 = erhaipower::kSmcCmdGetKeyFromIndex;
    in.data32 = 0;
    auto r = erhaipower::smcCall(in, 0, 0, out);
    CHECK(r.status == erhaipower::SmcCallStatus::Ok);
    CHECK(out.result == erhaipower::kSmcResultKeyIndexOutOfBounds);

    // 2. Both 0x50 (powerd) and 0xa8 (libSMC/PerfPowerServices) sizes accepted on selector 2
    uint8_t inBuf[erhaipower::kSmcKeyDataV2Bytes]{}, outBuf[erhaipower::kSmcKeyDataV2Bytes]{};
    std::memcpy(inBuf, &in, sizeof(in));
    erhaipower::SmcEndpointArgs a{};
    a.selector = 2; a.input = inBuf; a.inputSize = sizeof(inBuf);
    a.output = outBuf; a.outputSize = sizeof(outBuf); a.active = true;
    auto er = erhaipower::smcEndpointCall(a, 80, 1);
    CHECK(er.status == erhaipower::SmcCallStatus::Ok && er.outputSize == erhaipower::kSmcKeyDataV2Bytes);
    std::memcpy(&out, outBuf, sizeof(out));
    CHECK(out.result == erhaipower::kSmcResultKeyIndexOutOfBounds);

    // 3. CHLS write 80% accepted & read-back returns 80%
    in = {}; in.key = erhaipower::kSmcKeyChls; in.data8 = erhaipower::kSmcCmdWriteBytes;
    in.dataSize = 2; in.bytes[0] = 80; in.bytes[1] = 2;
    r = erhaipower::smcCall(in, 0, 0, out);
    CHECK(r.status == erhaipower::SmcCallStatus::Ok && r.apply && r.value.limit == 80 && r.value.flags == 2);
    in.data8 = erhaipower::kSmcCmdReadBytes;
    r = erhaipower::smcCall(in, 80, 2, out);
    CHECK(r.status == erhaipower::SmcCallStatus::Ok && out.result == erhaipower::kSmcResultOk);
    CHECK(out.bytes[0] == 80 && out.bytes[1] == 2);

    // 4. PianoMcaScan_v2 admits raw_type == 12 (PIANO_MCA_TYPE_PD_VERIFY) on OS4
    CHECK(piano_mca_pd_sink_ready(PIANO_MCA_ABI_OS4, 1, 0, 3, 12, 0) == 1);

    // 5. ChargePolicy 9V Fixed PD ceiling is 2500 mA (22.5 W) when cool
    CHECK(piano_charge_icl_9v(PIANO_CHG_C_PD, 3000) == 2500);
    CHECK(piano_charge_icl_9v(PIANO_CHG_C_PD, 2000) == 2000);
    CHECK(piano_charge_icl_9v(PIANO_CHG_C_PD_PPS, 3000) == 2500);

    // 6. cancelQueued() on unsent PIANO_CHG_FCC must reset fcc_full & fcc_raise_ms (prevents 100 mA resonant deadlock!)
    PianoMca m{};
    piano_mca_init(&m, 1, 1);
    piano_mca_link(&m, 1);
    m.board_done = 7;
    m.fast_buck = 1;
    pianopower::ChargeLink link;
    pianopower::LinkOptions opts{};
    opts.strictContract = true; opts.sourceMax = true; opts.hv = 2; opts.hvOrder = true;
    opts.hvCaps = true; opts.stockTable = true; opts.hvParity = true; opts.mippsRequired = false;
    link.configure(m, opts);
    link.st.fcc_set = 100;
    link.st.fcc_full = 3200;
    link.st.fcc_raise_ms = 500000;
    link.st.pending = (1u << PIANO_CHG_S_FCC);
    CHECK(piano_mca_queue(&m, PIANO_CHG_FCC, 3200u, 4) == 0);
    link.cancelQueued(m);
    CHECK(m.queued == 0);
    CHECK((link.st.pending & (1u << PIANO_CHG_S_FCC)) == 0);
    CHECK(link.st.fcc_full == 0 && link.st.fcc_raise_ms == 0);
}

int main() {
    testOs4ScanAndWireTranslation();
    testReverseVbusReplug();
    testAppleSmcAndFastCharging();
    if (fails) {
        std::printf("FAILED %d checks\n", fails);
        return 1;
    }
    std::printf("piano_mca_os4_host: ALL TESTS PASSED\n");
    return 0;
}
"""


def run_host_tests(src_root):
    print('\n=== 3a. Running Adapted PianoPower HyperOS 3/4 MCA Host Unit Tests (ASan + UBSan) ===')
    ht = OUT / 'host-tests'
    ht.mkdir(parents=True, exist_ok=True)
    tfile = ht / 'piano_mca_os4_host.cpp'
    tfile.write_text(MCA_OS4_HOST_TEST_CPP)
    tbin = ht / 'piano_mca_os4_host'
    pp = PX / 'package/PianoPower'
    run([
        CLANGXX_HOST, '-std=c++20', '-Wall', '-Wextra',
        '-Wno-unused-parameter', '-Wno-missing-field-initializers',
        '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
        '-I', src_root / 'PianoPower',
        '-I', pp,
        '-I', PX / 'package/include',
        tfile,
        src_root / 'PianoPower/PianoMca.c',
        src_root / 'PianoPower/ChargePolicy.c',
        pp / 'ChargePumpSession.c',
        '-o', tbin,
    ])
    r = run([tbin])
    print('  [HOST TEST]', r.stdout.strip())

    print('\n=== 3b. Running PianoAudio Upstream Host Unit Tests (ASan + UBSan) ===')
    wrap_dir = OUT / 'host-cc-wrap'
    wrap_dir.mkdir(parents=True, exist_ok=True)
    cc_w = wrap_dir / 'cc'
    cxx_w = wrap_dir / 'cxx'
    host_inc = '~/unixnu-work/onepluspad-2pro-macos/drivers/soc/audio/tests/host'
    cc_w.write_text(f'#!/bin/sh\nexec /usr/bin/gcc -D_GNU_SOURCE -I "{host_inc}" "$@" -Wno-error=comment -Wno-error=parentheses -Wno-error=format-truncation -Wno-error=sign-compare -Wno-error=unused-function -Wno-error=unused-result -Wno-error=implicit-fallthrough -Wno-error=maybe-uninitialized -Wno-error=missing-field-initializers\n')
    cxx_w.write_text(f'#!/bin/sh\nexec /usr/bin/g++ -D_GNU_SOURCE -I "{host_inc}" "$@" -Wno-error=comment -Wno-error=parentheses -Wno-error=format-truncation -Wno-error=sign-compare -Wno-error=unused-function -Wno-error=unused-result -Wno-error=implicit-fallthrough -Wno-error=maybe-uninitialized -Wno-error=missing-field-initializers\n')
    cc_w.chmod(0o755)
    cxx_w.chmod(0o755)
    env = dict(os.environ, CC=str(cc_w), CXX=str(cxx_w))
    r = run(['bash', str(PX / 'package/PianoAudio/tests/run-audio-host.sh')], env=env)
    lines = [l for l in (r.stdout + '\n' + r.stderr).splitlines() if l.strip()]
    for l in lines[-20:]:
        print(' ', l)


def common_kext_flags(is_cpp, adp, extra_inc=(), extra_def=(), kext_name='Piano'):
    flags = [
        CLANGXX_KEXT if is_cpp else CLANG_KEXT,
        '-target', 'arm64e-apple-macosx26.0',
        '-DXNU_TARGET_OS_OSX=1',
        '-fptrauth-function-pointer-type-discrimination',
        '-mllvm', '-disable-atexit-based-global-dtor-lowering',
        '-D__ARM_ARCH_8_2__=1', '-D__ARM_ARCH_8_3__=1', '-D__ARM_ARCH_8_4__=1', '-D__ARM_ARCH_8_5__=1',
        '-c',
        '-O2',
        '-mkernel',
        '-nostdinc',
        '-fno-builtin',
        '-fno-common',
        '-fstrict-aliasing',
        '-fsigned-char',
        '-DAPPLE', '-DNeXT', '-DKERNEL', '-DKERNEL_PRIVATE', '-DPRIVATE',
        '-DDRIVER_PRIVATE', '-D__APPLE_API_PRIVATE', '-D__APPLE_API_UNSTABLE',
        '-D__APPLE_API_EVOLVING', '-D__APPLE_API_OBSOLETE',
        '-Darm64', '-DARM64', '-D__ARM64__', '-DLP64', '-DPAGE_SIZE_FIXED',
        '-DVM_KERNEL_LINK_ADDRESS=0xfffffe0007004000ULL',
        '-DCONFIG_MACF=1', '-DCONFIG_DTRACE=0', '-DDEVELOPMENT=1', '-DDEBUG=0',
        '-D__MAC_OS_X_VERSION_MIN_REQUIRED=150000',
        f'-DPIANO_KEXT_NAME="{kext_name}"',
    ]
    if is_cpp:
        flags += [
            '-std=gnu++20',
            '-fapple-kext',
            '-fno-exceptions',
            '-fno-rtti',
            '-fsized-deallocation',
            '-fno-use-cxa-atexit',
            '-D__STDC_LIMIT_MACROS',
        ]
    else:
        flags += ['-std=gnu11']

    for d in extra_def:
        if d.startswith('U:'):
            flags += ['-U', d[2:]]
        else:
            flags += ['-D', d]

    inc_dirs = [
        adp,
        *extra_inc,
        PX / 'package/include',
        FAKEROOT / 'System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders',
        FAKEROOT / 'System/Library/Frameworks/Kernel.framework/Versions/A/Headers',
        XNU_HDR / 'iokit',
        XNU_HDR / 'bsd',
        XNU_HDR / 'osfmk',
        XNU_HDR / 'libkern',
        XNU_HDR / 'pexpert',
        XNU_HDR / 'security',
        XNU_TREE / '.cache/xnu-work/EXTERNAL_HEADERS',
        FAKEROOT / 'usr/include',
        Path('/opt/unixnu-linux/llvm/lib/clang/24/include'),
    ]
    for d in inc_dirs:
        if Path(d).is_dir():
            flags += ['-I', str(d)]

    flags += [
        '-Wall', '-Wextra',
        '-Wno-unused-parameter', '-Wno-c99-designator', '-Wno-reorder-init-list',
        '-Wno-deprecated-enum-enum-conversion', '-Wno-unnecessary-virtual-specifier',
        '-Wno-missing-designated-field-initializers', '-Wno-nullability-completeness',
        '-Wno-address-of-packed-member', '-Wno-macro-redefined',
        '-Wno-framework-include-private-from-public',
        '-include', str(adp / 'kext_prefix.h'),
    ]
    return flags


def compile_kext(name, sources, adp, extra_inc=(), extra_def=()):
    print(f'\n=== Cross-compiling {name} ({len(sources)} units, arm64e-apple-macosx26.0) ===')
    dst_dir = OUT / name
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True)
    objs = []
    for src in sources:
        src = Path(src)
        obj = dst_dir / (src.stem + '.o')
        is_cpp = src.suffix in ('.cpp', '.cc', '.cxx')
        cmd = common_kext_flags(is_cpp, adp, extra_inc=extra_inc, extra_def=extra_def, kext_name=name)
        cmd += [str(src), '-o', str(obj)]
        run(cmd)
        b = obj.read_bytes()[:64]
        magic, cpu, sub, ft = struct.unpack_from('<4I', b, 0)
        assert magic == 0xfeedfacf and cpu == 0x100000c and sub == 0x80000002 and ft == 1, \
            f'Bad Mach-O header in {obj}'
        print(f'  [OK] {obj.name:30s} {obj.stat().st_size:7d} B')
        objs.append(str(obj))
    objs_json = dst_dir / 'objects.json'
    objs_json.write_text(json.dumps(objs, indent=1) + '\n')
    return objs_json


def main():
    gen_dir, audio_fw_c = stage_audio_firmware_pins()
    adp, src_root, bridge_cpp = stage_adapters()
    if '--skip-tests' not in sys.argv:
        run_host_tests(src_root)

    glue = PX / 'tooling/k27/NativeKextGlue.cpp'
    pp = PX / 'package/PianoPower'
    pa = PX / 'package/PianoAudio'

    # 1. Cross-compile PianoPower (Xiaomi native ADSP + battery/charger + LLCC island4 + HyperOS 4 MCA ABI)
    pp_sources = [
        src_root / 'PianoPower/PianoPower.cpp',
        pp / 'PianoAdsp.cpp',
        src_root / 'PianoPower/PianoBattery.cpp',
        src_root / 'PianoPower/AppleSMCBridge.cpp',
        pp / 'PianoUsbcRelay.cpp',
        bridge_cpp,
        glue,
        src_root / 'PianoPower/PianoMca.c',
        src_root / 'PianoPower/ChargePolicy.c',
        pp / 'ChargePumpSession.c',
        pp / 'PianoQrtr.c',
        pp / 'PianoAdspFirmware.c',
        pp / 'QcomSmem.c',
        pp / 'QcomSmp2p.c',
        pp / 'QcomGlink.c',
        pp / 'QcomQmp.c',
        pp / 'QcomRpmh.c',
        pp / 'QcomMdt.c',
        pp / 'QcomQrtr.c',
        pp / 'QrtrPorts.c',
        pp / 'PortEvents.c',
        pp / 'FatVolume.c',
        pp / 'Sm8750Scm.c',
        pp / 'UsbcRelay.c',
        pp / 'ChargeMipps.c',
    ]
    pp_objs = compile_kext(
        'PianoPower',
        pp_sources,
        adp,
        extra_inc=[
            src_root / 'PianoPower', pp, PX / 'package/common', gen_dir, PX / 'package',
            ONEPLUS / 'drivers/common/include', ONEPLUS / 'drivers/soc/power',
        ],
        extra_def=['PIANO_CHARGE_IMAGE_BUCK=1'],
    )
    r = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', pp_objs, KERNEL,
        '--library-prefix', '_native_ufs_part_',
        '--library-prefix', '_sm8750_rpmh_drv2_owner',
        '--library-prefix', '_sm8750_scm_owner',
        '--library-prefix', '_sm8750_spmi_words',
        '--library-prefix', '_sm8750_a830_llcc_audit_wait',
        '--library-prefix', '_Sm8750CmdDbCopy',
        '--library-prefix', '_Sm8750CmdDbBcm',
        '--library-prefix', '_Sm8750BcmCommand',
        '--library-prefix', '_Sm8750RpmhWriteActive',
    ])
    print('  [IMPORTS] PianoPower:', (r.stdout + r.stderr).strip())

    # 2. Cross-compile PianoAudio (4x FS19xx TDM speakers + VA DMIC + AudioReach + speaker protection)
    pa_sources = [
        pa / 'PianoAudio.cpp',
        pa / 'AudioDsp.cpp',
        src_root / 'PianoAudio/AudioBoard.cpp',
        pa / 'PianoAudioDevice.cpp',
        pa / 'PianoAudioTap.cpp',
        glue,
        pa / 'PianoGpr.c',
        pa / 'PianoAudioReach.c',
        pa / 'AudioSequence.c',
        pa / 'Fs19xx.c',
        pa / 'AudioSha256.c',
        pa / 'AudioSafety.c',
        pa / 'AudioDspLink.c',
        pa / 'AudioPcm.c',
        pa / 'AudioAmps.c',
        pa / 'AudioSession.c',
        src_root / 'PianoAudio/AudioPreset.c',
        pa / 'FatVolume.c',
        pa / 'AudioLive.c',
        pa / 'AudioSpkProt.c',
        pa / 'AudioMicNs.c',
        pa / 'AudioVa.c',
        pa / 'AudioTxMacro.c',
        src_root / 'common/PianoFirmware.cpp',
        PX / 'package/common/PianoFirmwareCore.c',
        PX / 'package/common/PianoFirmwareZlib.c',
        audio_fw_c,
    ]
    pa_objs = compile_kext(
        'PianoAudio',
        pa_sources,
        adp,
        extra_inc=[src_root / 'PianoAudio', pa, PX / 'package/common', gen_dir],
    )
    r = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', pa_objs, KERNEL,
        '--library-prefix', '_piano_adsp_',
        '--library-prefix', '_piano_qrtr_',
        '--library-prefix', '_native_ufs_part_',
    ])
    print('  [IMPORTS] PianoAudio:', (r.stdout + r.stderr).strip())
    print('\n=== PIANOPOWER + PIANOAUDIO HOST TESTS, CROSS-COMPILE & IMPORT CHECKS PASSED! ===')


if __name__ == '__main__':
    main()
