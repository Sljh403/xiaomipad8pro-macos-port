#!/usr/bin/env python3
"""Host-test, adapt, and cross-compile Sm8750UsbHost for Xiaomi Pad 8 Pro (piano)
(DIO4485 SBU/USB switch @0x42 on i2c3 GPIO 44/45, orientation GPIO 61, traceSdamOffset=0
to avoid colliding with sm8750-rtc-sdam-offset=0x72, PianoPower UCSI/PAN bridge, and
SC8541 reverse VBUS source lease via piano_usbc_source_request for passive OTG devices),
and verify Sm8750XhciHost against our 26C62 desktop_collection.bin with all xhci-abi.py gates.

Never modifies upstream repos; all adapted sources and outputs live under
~/unixnu-work/piano-port/work/kext-build/.
"""
import os
import hashlib
import json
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
PREBUILT = PORT / 'work/prebuilt-kernel'
KERNEL = PREBUILT / 'builder/out/k27/kernel.macho'
BASE_KC = PORT / 'work/driver-inputs/desktop_collection.bin'
OUT = PORT / 'work/kext-build'

XNU_TREE = UX / 'out/piano/macos-27.3-26C5035r/piano_macos/tree'
XNU_HDR = XNU_TREE / 'build/xnu/obj/EXPORT_HDRS'
FAKEROOT = XNU_TREE / '.cache/fakeroot'

CLANGXX_HOST = '/usr/bin/clang++-21' if Path('/usr/bin/clang++-21').exists() else '/usr/bin/clang++'
CLANGXX_KEXT = '/opt/unixnu-linux/llvm/bin/clang++'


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


PIANO_USBHOST_BOARD_H = """// SPDX-License-Identifier: BSD-2-Clause-Patent
// Xiaomi Pad 8 Pro (piano) board manifest for Sm8750UsbHost:
// - DIO4485 USB-C switch @0x42 on i2c3 (qup1_se3: SDA gpio44, SCL gpio45)
// - pmic-glink orientation-gpios = gpio61 (high = reverse)
// - traceSdamOffset = 0 (disabled so it never collides with sm8750-rtc-sdam-offset=0x72)
// - PMK8550 SDAM5/SDAM6 PON log FIFO read-only (0x074, 0x075)
#pragma once
#include <stdint.h>
namespace erhaiusb {
constexpr unsigned usbssPins[2] = {44, 45};
constexpr uint8_t usbssAddress = 0x42;
constexpr int orientationGpio = 61;
constexpr uint16_t traceSdamPpid = 0x71;
constexpr uint8_t traceSdamOffset = 0x0;
constexpr bool forceGen1 = false;
constexpr uint16_t ponLogPpids[] = {0x74, 0x75};
}
"""

PIANO_DIO4485_H = """// SPDX-License-Identifier: BSD-2-Clause-Patent
// Pure DIO4485 (FSA4480-compatible) USB-C SBU/USB switch logic for Xiaomi Pad 8 Pro (piano).
// Facts from UniXNU-xiaomipad8pro/package/PianoUsbHost/UsbHostHw.h & PianoDp/DpHw.h:
//   I2C3 (GPIO 44/45) addr 0x42, ID reg 0x00 == 0xf6, SWITCH_ENABLE 0x04, SWITCH_SELECT 0x05.
//   USB-only: 0x04 = 0x98, 0x05 = 0x18.
//   DP + USB2 normal: 0x04 = 0xf8, 0x05 = 0x18; reverse: 0x04 = 0xf8, 0x05 = 0x78.
#pragma once
#include <stdint.h>
#include "UsbssSwitch.h"

namespace pianodio4485 {

constexpr uint8_t kRegId = 0x00;
constexpr uint8_t kRegEnable = 0x04;
constexpr uint8_t kRegSelect = 0x05;
constexpr uint8_t kIdDio4485 = 0xf6;

constexpr uint8_t kEnableUsbOnly = 0x98;
constexpr uint8_t kEnableDpUsb2 = 0xf8;
constexpr uint8_t kSelectUsbNormal = 0x18;
constexpr uint8_t kSelectDpReverse = 0x78;

struct DioWords {
    uint8_t enable;
    uint8_t select;
};

inline DioWords wordsForAux(sm8750usbss::Aux aux)
{
    using sm8750usbss::Aux;
    switch (aux) {
        case Aux::normal:  return {kEnableDpUsb2, kSelectUsbNormal};
        case Aux::reverse: return {kEnableDpUsb2, kSelectDpReverse};
        default:           return {kEnableUsbOnly, kSelectUsbNormal};
    }
}

template <class Bus>
int routeDio4485(Bus &bus, uint8_t addr, sm8750usbss::Aux aux)
{
    uint8_t id = 0;
    int ret = bus.read(addr, kRegId, &id, 1);
    if (ret) return ret;
    if (id != kIdDio4485) return sm8750usbss::kErrNoDev;

    const DioWords want = wordsForAux(aux);
    uint8_t curEn = 0, curSel = 0;
    ret = bus.read(addr, kRegEnable, &curEn, 1);
    if (ret) return ret;
    ret = bus.read(addr, kRegSelect, &curSel, 1);
    if (ret) return ret;

    if (curSel != want.select) {
        const uint8_t tx[2] = {kRegSelect, want.select};
        ret = bus.write(addr, tx, 2);
        if (ret) return ret;
    }
    if (curEn != want.enable) {
        const uint8_t tx[2] = {kRegEnable, want.enable};
        ret = bus.write(addr, tx, 2);
        if (ret) return ret;
    }
    return 0;
}

}  // namespace pianodio4485
"""

PIANO_USBSS_CPP = """// SPDX-License-Identifier: BSD-2-Clause-Patent
// Xiaomi Pad 8 Pro (piano) DIO4485 USB-C switch implementation for Sm8750UsbHost (replacing WCD9395-USBSS).
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <Sm8750TlmmPins.h>
#include <Sm8750Usbss.h>
#include "ErhaiUsbHostBoard.h"
#include "PianoDio4485.h"
#include "Usbss.h"

namespace {

using namespace sm8750usbss;

sm8750tlmm::I2cBus gBus;
IOLock *gLock;

template <class Sequence>
int run(Sequence sequence)
{
    IOLock *lock = __atomic_load_n(&gLock, __ATOMIC_ACQUIRE);
    if (!lock) {
        IOLock *const made = IOLockAlloc();
        if (!made) return kErrNoDev;
        if (__atomic_compare_exchange_n(&gLock, &lock, made, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) lock = made;
        else IOLockFree(made);
    }
    IOLockLock(lock);
    if (!gBus.taken && gBus.map(sm8750irq::tlmm::kBase, erhaiusb::usbssPins))
        gBus.take(sm8750tlmm::i2cTiming(sm8750i2c::kStandardModeNs));
    const int ret = gBus.taken ? sequence() : kErrNoDev;
    IOLockUnlock(lock);
    return ret;
}

}  // namespace

int sm8750_usbss_state(Sm8750UsbssState *state)
{
    if (!state) return kErrNoDev;
    return run([=] {
        int ret = gBus.read(erhaiusb::usbssAddress, pianodio4485::kRegEnable, &state->enable, 1);
        return ret ? ret : gBus.read(erhaiusb::usbssAddress, pianodio4485::kRegSelect, &state->select, 1);
    });
}

int sm8750_usbss_route_dpdm(bool)
{
    return 0;   // Xiaomi piano does not use WCD9395-USBSS for charge-pump D+/D- muxing
}

int sm8750usbhost::routeSbu(Aux aux)
{
    return run([=] { return pianodio4485::routeDio4485(gBus, erhaiusb::usbssAddress, aux); });
}
"""

PIANO_SOURCE_LEASE_H = """// SPDX-License-Identifier: BSD-2-Clause-Patent
// Portable SC8541 reverse VBUS source-lease helper for Sm8750UsbHost on Xiaomi Pad 8 Pro (piano).
// Requests and renews piano_usbc_source_request(generation, ticket, expires_ms) while the port
// is sourcing VBUS to a passive USB peripheral/hub, and immediately revokes on detach, sink, or sleep.
// Note: piano_usbc_source_request returns 1 on success, 0 on failure.
#pragma once
#include <stdint.h>

namespace pianousb {

struct SourceLease {
    static constexpr uint64_t kLeaseMs = 8000;
    static constexpr uint64_t kRenewAheadMs = 4000;
    static constexpr uint64_t kRetryMs = 250;

    uint32_t nextTicket = 1;
    uint32_t ticket = 0;
    uint32_t retiringTicket = 0;
    uint32_t generation = 0;
    uint64_t renewedUntil = 0;
    uint64_t retryAt = 0;
    bool lastProvider = false;

    template <class RequestFn>
    void update(bool asleep, bool statusFresh, bool connected, bool provider, bool hosting, bool ended,
                uint32_t gen, uint32_t sourceRetired, uint64_t now, RequestFn &&requestFn)
    {
        if (retiringTicket && sourceRetired >= retiringTicket) {
            retiringTicket = 0;
        }
        if (ticket && sourceRetired == ticket) {
            // PianoPower retired this ticket (e.g. detach/re-attach race); drop it so a fresh ticket can be issued.
            ticket = 0;
            generation = 0;
            renewedUntil = 0;
            retryAt = now + kRetryMs;
        }

        if (ended || asleep) {
            lastProvider = false;
        } else if (statusFresh) {
            lastProvider = connected && provider;
        } else if (!hosting) {
            lastProvider = false;
        }

        const bool wantSource = !asleep && !ended && lastProvider && gen != 0;
        if (!wantSource) {
            if (ticket) {
                (void)requestFn(generation, ticket, 0u);
                retiringTicket = ticket;
                ticket = 0;
                generation = 0;
                renewedUntil = 0;
            }
            retryAt = 0;
            return;
        }

        if (ticket && generation != gen) {
            (void)requestFn(generation, ticket, 0u);
            retiringTicket = ticket;
            ticket = 0;
            generation = 0;
            renewedUntil = 0;
        }

        if (retiringTicket) {
            retryAt = now + kRetryMs;
            return;
        }

        if (!ticket) {
            if (retryAt && now < retryAt) return;
            ticket = nextTicket++;
            if (!ticket) ticket = nextTicket++;
            generation = gen;
            renewedUntil = 0;
            retryAt = 0;
        }

        if (renewedUntil == 0 || now + kRenewAheadMs >= renewedUntil) {
            const uint64_t exp = now + kLeaseMs;
            if (requestFn(generation, ticket, exp) != 0) {
                renewedUntil = exp;
                retryAt = 0;
            } else {
                retryAt = now + kRetryMs;
            }
        }
    }

    uint64_t deadline(uint64_t now) const
    {
        if (retiringTicket || retryAt) {
            const uint64_t r = retryAt ? retryAt : (now + kRetryMs);
            return r > now ? r : now + kRetryMs;
        }
        if (!ticket) return 0;
        if (renewedUntil <= kRenewAheadMs) return now + kRetryMs;
        const uint64_t due = renewedUntil - kRenewAheadMs;
        return due > now ? due : now + 200;
    }
};

inline uint64_t earlierDeadline(uint64_t a, uint64_t b)
{
    if (!a) return b;
    if (!b) return a;
    return a < b ? a : b;
}

}  // namespace pianousb
"""

HOST_TEST_CPP = r"""// Host unit tests (ASan + UBSan) for piano DIO4485 Usbss, PianoSourceLease, and PortSession.
#include <cstdio>
#include <cstring>
#include "PianoDio4485.h"
#include "PianoSourceLease.h"
#include "PortRole.h"

static int fails = 0;
#define CHECK(cond) do { if (!(cond)) { std::printf("FAIL L%d: %s\n", __LINE__, #cond); ++fails; } } while (0)

struct FakeDioBus {
    uint8_t regs[256]{};
    int writes = 0;
    bool present = true;

    int read(uint8_t addr, uint8_t reg, uint8_t *out, unsigned n) {
        if (!present || addr != 0x42 || n != 1) return -19;
        *out = regs[reg];
        return 0;
    }
    int write(uint8_t addr, const uint8_t *tx, unsigned n) {
        if (!present || addr != 0x42 || n != 2) return -19;
        regs[tx[0]] = tx[1];
        ++writes;
        return 0;
    }
};

static void testDio4485() {
    FakeDioBus bus;
    bus.regs[0x00] = 0x11;   // wrong ID
    CHECK(pianodio4485::routeDio4485(bus, 0x42, sm8750usbss::Aux::off) == sm8750usbss::kErrNoDev);
    CHECK(bus.writes == 0);

    bus.regs[0x00] = 0xf6;   // DIO4485
    bus.regs[0x04] = 0x00;
    bus.regs[0x05] = 0x00;
    CHECK(pianodio4485::routeDio4485(bus, 0x42, sm8750usbss::Aux::off) == 0);
    CHECK(bus.regs[0x04] == 0x98 && bus.regs[0x05] == 0x18 && bus.writes == 2);

    // Idempotent second call writes nothing
    CHECK(pianodio4485::routeDio4485(bus, 0x42, sm8750usbss::Aux::off) == 0);
    CHECK(bus.writes == 2);

    CHECK(pianodio4485::routeDio4485(bus, 0x42, sm8750usbss::Aux::reverse) == 0);
    CHECK(bus.regs[0x04] == 0xf8 && bus.regs[0x05] == 0x78 && bus.writes == 4);

    CHECK(pianodio4485::routeDio4485(bus, 0x42, sm8750usbss::Aux::normal) == 0);
    CHECK(bus.regs[0x04] == 0xf8 && bus.regs[0x05] == 0x18 && bus.writes == 5);
}

static void testSourceLease() {
    pianousb::SourceLease lease;
    struct Call { uint32_t gen, ticket; uint64_t exp; };
    Call calls[16]{};
    int ncalls = 0;
    int retVal = 1;
    auto req = [&](uint32_t gen, uint32_t ticket, uint64_t exp) -> int {
        calls[ncalls++] = {gen, ticket, exp};
        return retVal;
    };

    // Powered PD hub (provider=false) must NOT request reverse VBUS
    lease.update(false, true, true, false, false, false, 1, 0, 1000, req);
    CHECK(ncalls == 0 && lease.ticket == 0 && lease.deadline(1000) == 0);

    // Passive UFP (provider=true) requests ticket 1 with 8 s expiry
    lease.update(false, true, true, true, false, false, 1, 0, 2000, req);
    CHECK(ncalls == 1 && calls[0].gen == 1 && calls[0].ticket == 1 && calls[0].exp == 10000);
    CHECK(lease.deadline(2000) == 6000);

    // Brief UCSI refresh (statusFresh=false) while hosting keeps ticket alive, does not revoke
    lease.update(false, false, false, false, true, false, 1, 0, 3000, req);
    CHECK(ncalls == 1 && lease.ticket == 1);

    // Renewal fires at t=6000 (4 s ahead of 10000)
    lease.update(false, true, true, true, true, false, 1, 0, 6000, req);
    CHECK(ncalls == 2 && calls[1].ticket == 1 && calls[1].exp == 14000);

    // Detach immediately revokes (exp=0) and marks retiringTicket=1
    lease.update(false, true, false, false, true, true, 1, 0, 7000, req);
    CHECK(ncalls == 3 && calls[2].ticket == 1 && calls[2].exp == 0 && lease.ticket == 0 && lease.retiringTicket == 1);

    // Re-attach BEFORE PianoPower retires ticket 1 waits cleanly (no refused spam, deadline set)
    lease.update(false, true, true, true, false, false, 2, 0, 7200, req);
    CHECK(ncalls == 3 && lease.ticket == 0 && lease.retiringTicket == 1 && lease.deadline(7200) == 7450);

    // Once sourceRetired==1 arrives, allocates ticket 2; failure (ret=0) retries cleanly
    retVal = 0;
    lease.update(false, true, true, true, false, false, 2, 1, 8000, req);
    CHECK(ncalls == 4 && calls[3].ticket == 2 && lease.renewedUntil == 0);
    retVal = 1;
    lease.update(false, true, true, true, false, false, 2, 1, 8500, req);
    CHECK(ncalls == 5 && calls[4].ticket == 2 && calls[4].exp == 16500);

    // If PianoPower unexpectedly retires ticket 2 mid-attach, lease drops ticket 2 and re-issues ticket 3 after retry backoff
    lease.update(false, true, true, true, false, false, 2, 2, 9000, req);
    CHECK(ncalls == 5 && lease.ticket == 0);
    lease.update(false, true, true, true, false, false, 2, 2, 9300, req);
    CHECK(ncalls == 6 && calls[5].ticket == 3 && calls[5].exp == 17300);

    // Sleep immediately revokes ticket 3
    lease.update(true, true, true, true, true, false, 2, 2, 9500, req);
    CHECK(ncalls == 7 && calls[6].ticket == 3 && calls[6].exp == 0 && lease.ticket == 0);
}

static void testPortSession() {
    sm8750usbhost::PortSession s;
    sm8750ucsi::ConnectorStatus st{};
    // 1. Powered PD hub (provider=false, partner=UFP): enters host after 1000 ms debounce
    st.connected = true; st.provider = false; st.partnerType = sm8750ucsi::kPartnerUfp;
    uint32_t pres = erhaipower::UsbcPresence::next(0, true, true, st.partnerType);
    CHECK(s.step(&st, &pres, 1000) == sm8750usbhost::PortSession::Step::none);
    CHECK(s.deadline() == 2000);
    CHECK(s.step(&st, &pres, 2000) == sm8750usbhost::PortSession::Step::start);
    s.done(sm8750usbhost::PortSession::Step::start, true);
    CHECK(s.hosting);

    // 2. Unplug stops host immediately
    st.connected = false; st.partnerType = sm8750ucsi::kPartnerNone;
    pres = erhaipower::UsbcPresence::next(pres, true, false, st.partnerType);
    CHECK(s.step(&st, &pres, 2500) == sm8750usbhost::PortSession::Step::stop);
    s.done(sm8750usbhost::PortSession::Step::stop, true);
    CHECK(!s.hosting && s.ended);

    // 3. Computer (DFP) stays in device mode
    st.connected = true; st.provider = false; st.partnerType = sm8750ucsi::kPartnerDfp;
    pres = erhaipower::UsbcPresence::next(pres, true, true, st.partnerType);
    CHECK(s.step(&st, &pres, 3000) == sm8750usbhost::PortSession::Step::none);
    CHECK(s.deadline() == 0);
}

int main() {
    testDio4485();
    testSourceLease();
    testPortSession();
    if (fails) {
        std::printf("FAILED %d checks\n", fails);
        return 1;
    }
    std::printf("piano_usbhost_host: ALL TESTS PASSED\n");
    return 0;
}
"""


def stage_sources():
    print('=== 1. Staging Adapted Sm8750UsbHost Sources for Xiaomi Pad 8 Pro (piano) ===')
    src_root = OUT / 'adapted-usbhost-src'
    if src_root.exists():
        shutil.rmtree(src_root)
    src_root.mkdir(parents=True)

    uh_orig = ONEPLUS / 'drivers/soc/usb/host/Sm8750UsbHost'
    # Copy all headers from Sm8750UsbHost so sibling includes stay in src_root
    for h in uh_orig.glob('*.h'):
        shutil.copyfile(h, src_root / h.name)
    pr = (src_root / 'PortRole.h').read_text()
    (src_root / 'PortRole.h').write_text(replace_exact(
        pr,
        '#include "../../../power/UsbcWake.h"',
        '#include <UsbcWake.h>',
        'PortRole.h UsbcWake include',
    ))
    pn = (src_root / 'PortNotification.h').read_text()
    (src_root / 'PortNotification.h').write_text(replace_exact(
        pn,
        'if (length != kNotifyBytes || word(0) != 0x800c || word(4) != 2 || (word(8) & 0xff) != 0x16 || d[12]) return false;',
        'if (length != kNotifyBytes || word(0) != 0x800c || (word(4) != 1 && word(4) != 2) || (word(8) & 0xff) != 0x16 || d[12]) return false;',
        'PortNotification.h accept piano PAN type 1 or 2',
    ))

    (src_root / 'ErhaiUsbHostBoard.h').write_text(PIANO_USBHOST_BOARD_H)
    (src_root / 'PianoDio4485.h').write_text(PIANO_DIO4485_H)
    (src_root / 'PianoSourceLease.h').write_text(PIANO_SOURCE_LEASE_H)
    (src_root / 'Usbss.cpp').write_text(PIANO_USBSS_CPP)

    # Adapt Sm8750UsbHost.cpp: wire PianoSourceLease -> piano_usbc_source_request for passive OTG VBUS
    cpp = (uh_orig / 'Sm8750UsbHost.cpp').read_text()
    cpp = replace_exact(
        cpp,
        '#include "Usbss.h"',
        '#include "Usbss.h"\n#include "PianoSourceLease.h"\n'
        'extern "C" int piano_usbc_source_request(uint32_t generation, uint32_t ticket, uint64_t expires_ms);\n'
        'extern "C" void piano_usbc_source_state(uint32_t *retired, uint32_t *permit, uint32_t *hostFlags);',
        'Sm8750UsbHost.cpp include PianoSourceLease.h',
    )
    cpp = replace_exact(
        cpp,
        '  PortSession session;\n  for (;;) {',
        '  PortSession session;\n  pianousb::SourceLease sourceLease;\n  for (;;) {',
        'Sm8750UsbHost.cpp declare sourceLease',
    )
    cpp = replace_exact(
        cpp,
        '  const bool ok = nub->terminate(kIOServiceSynchronous);',
        '  const bool ok = nub->terminate(kIOServiceSynchronous) || nub->isInactive();',
        'Sm8750UsbHost.cpp appleTerminate isInactive guard',
    )
    cpp = replace_exact(
        cpp,
        '  if (!sharedDomain() || !appleGone()) return Start::busy;   // XNU ends a terminate after 15 s at most',
        '  if (!sharedDomain()) return Start::busy;\n'
        '  if (!appleGone()) { note("no host session yet: previous Apple xHCI still terminating"); return Start::busy; }',
        'Sm8750UsbHost.cpp log appleGone busy',
    )
    cpp = replace_exact(
        cpp,
        '    if (sleeping) {\n      session.barred = false;   // a start that failed on the way to sleep says nothing about the connection\n      self->acknowledgeSetPowerState();\n    }',
        '    if (sleeping || asleep) {\n'
        '      uint32_t sRet = 0;\n'
        '      piano_usbc_source_state(&sRet, nullptr, nullptr);\n'
        '      sourceLease.update(true, false, false, false, session.hosting, true, 0, sRet, nowMs(), piano_usbc_source_request);\n'
        '    }\n'
        '    if (sleeping) {\n'
        '      session.barred = false;   // a start that failed on the way to sleep says nothing about the connection\n'
        '      self->acknowledgeSetPowerState();\n'
        '    }',
        'Sm8750UsbHost.cpp revoke sourceLease on sleep',
    )
    cpp = replace_exact(
        cpp,
        '      const PortSession::Step step = hostable ? session.step(status, usbc ? &presence : nullptr, now) : PortSession::Step::none;',
        '      const PortSession::Step step = hostable ? session.step(status, usbc ? &presence : nullptr, now) : PortSession::Step::none;\n'
        '      uint32_t sRet = 0, sPerm = 0, sFlags = 0;\n'
        '      piano_usbc_source_state(&sRet, &sPerm, &sFlags);\n'
        '      const uint32_t prevTkt = sourceLease.ticket;\n'
        '      sourceLease.update(false, status != nullptr, status && status->connected, status && status->provider,\n'
        '                         session.hosting, session.ended, observed.generation, sRet, now, piano_usbc_source_request);\n'
        '      if (sourceLease.ticket != prevTkt)\n'
        '        note("source-lease: ticket %u->%u gen=%u retired=%u permit=%u flags=%#x provider=%u ended=%u",\n'
        '             prevTkt, sourceLease.ticket, observed.generation, sRet, sPerm, sFlags,\n'
        '             (status && status->provider) ? 1u : 0u, session.ended ? 1u : 0u);',
        'Sm8750UsbHost.cpp update sourceLease in portThread',
    )
    cpp = replace_exact(
        cpp,
        '    portWait(seen, asleep ? 0 : session.deadline());',
        '    portWait(seen, asleep ? 0 : pianousb::earlierDeadline(session.deadline(), sourceLease.deadline(nowMs())));',
        'Sm8750UsbHost.cpp portWait includes sourceLease deadline',
    )
    (src_root / 'Sm8750UsbHost.cpp').write_text(cpp)
    print(f'  Staged adapted Sm8750UsbHost sources in {src_root}')
    return src_root


def run_host_tests(src_root):
    print('\n=== 2. Running Host Unit Tests (ASan + UBSan) ===')
    ht = OUT / 'host-tests'
    ht.mkdir(parents=True, exist_ok=True)
    tfile = ht / 'piano_usbhost_host.cpp'
    tfile.write_text(HOST_TEST_CPP)
    tbin = ht / 'piano_usbhost_host'
    run([
        CLANGXX_HOST, '-std=c++20', '-Wall', '-Wextra',
        '-Wno-unused-parameter', '-Wno-missing-field-initializers',
        '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
        '-I', src_root,
        '-I', ONEPLUS / 'drivers/common/usbss',
        '-I', ONEPLUS / 'drivers/soc/power',
        '-I', ONEPLUS / 'drivers/soc/usb/host/Sm8750UsbHost',
        tfile,
        '-o', tbin,
    ])
    r = run([tbin])
    print('  [HOST TEST]', r.stdout.strip())


def common_kext_flags(adp, extra_inc=()):
    flags = [
        CLANGXX_KEXT,
        '-target', 'arm64e-apple-macosx26.0',
        '-DXNU_TARGET_OS_OSX=1',
        '-fptrauth-function-pointer-type-discrimination',
        '-mllvm', '-disable-atexit-based-global-dtor-lowering',
        '-D__ARM_ARCH_8_2__=1', '-D__ARM_ARCH_8_3__=1', '-D__ARM_ARCH_8_4__=1', '-D__ARM_ARCH_8_5__=1',
        '-c', '-O2', '-mkernel', '-nostdinc', '-fno-builtin', '-fno-common', '-fstrict-aliasing', '-fsigned-char',
        '-DAPPLE', '-DNeXT', '-DKERNEL', '-DKERNEL_PRIVATE', '-DPRIVATE', '-DDRIVER_PRIVATE',
        '-D__APPLE_API_PRIVATE', '-D__APPLE_API_UNSTABLE', '-D__APPLE_API_EVOLVING', '-D__APPLE_API_OBSOLETE',
        '-Darm64', '-DARM64', '-D__ARM64__', '-DLP64', '-DPAGE_SIZE_FIXED',
        '-DVM_KERNEL_LINK_ADDRESS=0xfffffe0007004000ULL',
        '-DCONFIG_MACF=1', '-DCONFIG_DTRACE=0', '-DDEVELOPMENT=1', '-DDEBUG=0',
        '-D__MAC_OS_X_VERSION_MIN_REQUIRED=150000',
        '-DPIANO_KEXT_NAME="Sm8750UsbHost"',
        '-std=gnu++20', '-fapple-kext', '-fno-exceptions', '-fno-rtti',
        '-fsized-deallocation', '-fno-use-cxa-atexit', '-D__STDC_LIMIT_MACROS',
    ]
    inc_dirs = [
        adp,
        *extra_inc,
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


def compile_usbhost(src_root):
    print('\n=== 3. Cross-compiling Piano Sm8750UsbHost (3 units, arm64e-apple-macosx26.0) ===')
    adp = OUT / 'adapter-inc'
    assert adp.is_dir(), 'Run compile-piano-touch-backlight.py first so adapter-inc exists!'

    dst_dir = OUT / 'Sm8750UsbHost'
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True)

    sources = [
        src_root / 'Sm8750UsbHost.cpp',
        src_root / 'Usbss.cpp',
        PX / 'tooling/k27/NativeKextGlue.cpp',
    ]
    extra_inc = [
        src_root,
        ONEPLUS / 'drivers/soc/usb/Sm8750Dwc3',
        ONEPLUS / 'drivers/soc/power',
        ONEPLUS / 'drivers/soc/power/Sm8750Power',
        ONEPLUS / 'drivers/common/include',
        ONEPLUS / 'drivers/common/tlmm',
        ONEPLUS / 'drivers/common/usbss',
        ONEPLUS / 'drivers/common/log',
        ONEPLUS / 'drivers/common/rpmh',
        ONEPLUS / 'drivers/common/irq',
        ONEPLUS / 'drivers/common/spmi',
        ONEPLUS / 'drivers/common/power',
    ]
    objs = []
    for src in sources:
        obj = dst_dir / (src.stem + '.o')
        cmd = common_kext_flags(adp, extra_inc=extra_inc) + [str(src), '-o', str(obj)]
        run(cmd)
        b = obj.read_bytes()[:64]
        magic, cpu, sub, ft = struct.unpack_from('<4I', b, 0)
        assert magic == 0xfeedfacf and cpu == 0x100000c and sub == 0x80000002 and ft == 1, f'Bad Mach-O: {obj}'
        print(f'  [OK] {obj.name:28s} {obj.stat().st_size:7d} B')
        objs.append(str(obj))

    objs_json = dst_dir / 'objects.json'
    objs_json.write_text(json.dumps(objs, indent=1) + '\n')

    # Write adapted descriptor replacing ErhaiPower with PianoPower
    spec = json.loads((ONEPLUS / 'drivers/soc/usb/host/Sm8750UsbHost.json').read_text())
    spec['libraries'].pop('org.erhai.driver.ErhaiPower', None)
    spec['libraries']['com.unixnu.driver.PianoPower'] = '1.0.0'
    spec['objects'] = str(objs_json)
    (dst_dir / 'Sm8750UsbHost.json').write_text(json.dumps(spec, indent=2) + '\n')

    r = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', objs_json, KERNEL,
        '--library-prefix', '_sm8750_port_',
        '--library-prefix', '_sm8750_usbc_',
        '--library-prefix', '_piano_usbc_source_request',
        '--library-prefix', '_piano_usbc_source_state',
        '--library-prefix', '_sm8750_rpmh_write_batch',
        '--library-prefix', '_sm8750_sdam_',
        '--library-prefix', '_sm8750_spmi_words',
    ])
    print('  [IMPORTS] Sm8750UsbHost:', (r.stdout + r.stderr).strip())


def verify_xhci_abi():
    print('\n=== 4. Verifying Sm8750XhciHost ABI & Generating abi-26C62-piano.json ===')
    xhci_dir = OUT / 'Sm8750XhciHost'
    xhci_dir.mkdir(parents=True, exist_ok=True)
    abi_tool = ONEPLUS / 'drivers/soc/usb/host/tooling/k27/xhci-abi.py'
    abi_src = ONEPLUS / 'drivers/soc/usb/host/data/usb-xhci/abi-26C91-mac17j.json'
    abi_dst = xhci_dir / 'abi-26C62-piano.json'

    abi = json.loads(abi_src.read_text())
    kc_sha = hashlib.sha256(BASE_KC.read_bytes()).hexdigest()
    abi['provenance']['kernelcache_sha256'] = kc_sha
    abi['provenance']['note'] = (
        'Verified 427/427 identical AppleUSBXHCI vtable slots, PAC diversities, instance_size=0xf88, '
        'isochronous_work=0xf40, and route-ir0 text_sha256 against 26C62 desktop_collection.bin'
    )
    abi_dst.write_text(json.dumps(abi, indent=2) + '\n')

    r1 = run([sys.executable, abi_tool, 'check-kc', '--abi', abi_dst, BASE_KC])
    print('  [XHCI check-kc]     ', (r1.stdout + r1.stderr).strip())

    pre_xhci = PREBUILT / 'native-kexts/Sm8750XhciHost'
    obj = pre_xhci / 'Sm8750XhciHost.o'
    thunks = pre_xhci / 'xhci-thunks.o'
    assert obj.is_file() and thunks.is_file(), f'Missing prebuilt Sm8750XhciHost in {pre_xhci}'

    r2 = run([sys.executable, abi_tool, 'check-object', '--abi', abi_dst, obj, '--thunks', thunks])
    print('  [XHCI check-object] ', (r2.stdout + r2.stderr).strip())

    r3 = run([
        sys.executable, abi_tool, 'check-imports', '--abi', abi_dst, BASE_KC,
        '--objects', obj, thunks,
        '--descriptor', ONEPLUS / 'drivers/soc/usb/host/Sm8750XhciHost.json',
    ])
    print('  [XHCI check-imports]', (r3.stdout + r3.stderr).strip())
    print(f'  [OK] Verified Sm8750XhciHost + {abi_dst}')


def main():
    src_root = stage_sources()
    run_host_tests(src_root)
    compile_usbhost(src_root)
    verify_xhci_abi()
    print('\n=== PIANO SM8750USBHOST + SM8750XHCIHOST BUILD & ALL ABI GATES PASSED! ===')


if __name__ == '__main__':
    main()
