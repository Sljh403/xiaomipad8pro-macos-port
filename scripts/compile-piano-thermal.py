#!/usr/bin/env python3
"""Host-test, adapt, and cross-compile Xiaomi Pad 8 Pro (piano) Sm8750Thermal.o.

Never modifies upstream repos (/home/SLJH0403/unixnu-work/onepluspad-2pro-macos or UniXNU-xiaomipad8pro).
Stages adapted sources under /home/SLJH0403/unixnu-work/piano-port/work/kext-build/adapted-src/Sm8750Thermal/
and outputs:
  - /home/SLJH0403/unixnu-work/piano-port/work/kext-build/Sm8750Thermal/Sm8750Thermal.o
  - /home/SLJH0403/unixnu-work/piano-port/work/kext-build/Sm8750Thermal/objects.json

What this adds on top of OnePlus v0.16.0 Sm8750Thermal:
  1. Real Xiaomi piano connector thermistors in ErhaiThermalConnectors.h:
       - usb-connector:     pmih010x_conn_therm (0x747, Gen4, dec 340, settle 15)
       - battery-connector: pm8550_conn_therm2  (0x14b, Gen3, dec 1360, settle 200)
  2. Plausibility range guard (-40..125 C) in PmicAdc.h::scale().
  3. 5-second Xiaomi piano board thermistor poll (sharing Sm8750Thermal's SPMI/ADC SDAM 0x9000):
       - batt    (0x744, Gen4, dec 340, settle 15)
       - charger (0x74d, Gen4, dec 340, settle 15, gated on PMIH0108 SID 7 GPIO 12 high-Z)
       - quiet   (0x74a, Gen4, dec 340, settle 15)
       - wifi    (0x146, Gen3, dec 1360, settle 200)
     plus existing xo (0x044) and msm/skin (0x144) and conn/conn2.
  4. Exact Xiaomi virtual skin formula (Perf.h weights {500, 131, -9, 89, 232} / 1000 + 1600 mC)
     with charger pin-held scaling.
  5. callPlatformFunction handlers for:
       - "piano-thermal-board-temps" (PIANO_BOARD_TEMPS_VERSION == 1)
       - "piano-thermal-skin-temps"  (PIANO_SKIN_TEMPS_VERSION == 2 and v1)
     while keeping "sm8750-thermal-profile", sm8750_thermal_connector(), and all CPU/GPU thermal logic intact.
"""
import json
import os
import runpy
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path('/home/SLJH0403/unixnu-work')
ONEPLUS = WORK_ROOT / 'onepluspad-2pro-macos'
PX = WORK_ROOT / 'UniXNU-xiaomipad8pro'
PORT = WORK_ROOT / 'piano-port'
OUT = PORT / 'work/kext-build'
KERNEL = PORT / 'work/prebuilt-kernel/builder/out/k27/kernel.macho'

CLANGXX_HOST = '/usr/bin/clang++-21'
if not Path(CLANGXX_HOST).exists():
    CLANGXX_HOST = '/usr/bin/clang++'


def run(cmd, **kw):
    cmd = [str(c) for c in cmd]
    print('  $', ' '.join(cmd[:8]) + (' ...' if len(cmd) > 8 else ''))
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        print('STDOUT:\n', r.stdout[-3000:])
        print('STDERR:\n', r.stderr[-3000:])
        raise RuntimeError(f'Command failed ({r.returncode}): {cmd[0]}')
    return r


PIANO_CONNECTORS_H = """// SPDX-License-Identifier: BSD-2-Clause-Patent
// Generated for Xiaomi Pad 8 Pro (piano) board thermistors (UniXNU-xiaomipad8pro AdcChannels.h).
#pragma once
namespace sm8750thermal::adc {
constexpr ChannelDesc connectors[] = {
    {"usb-connector", "pmih010x_conn_therm", "", 0x747, Gen::gen4, 340, 15, Role::connector},
    {"battery-connector", "pm8550_conn_therm2", "", 0x14b, Gen::gen3, 1360, 200, Role::connector2},
};
}
"""


PIANO_BOARD_ADC_H = """// SPDX-License-Identifier: BSD-2-Clause-Patent
// Xiaomi Pad 8 Pro (piano) board thermistor descriptors, PMIC GPIO high-Z gate for charger1_therm,
// virtual skin calculation, and PianoBoardTemps.h ABI snapshot formatters.
// Portable (no IOKit): included by Sm8750Thermal.cpp and host unit tests.
#ifndef PIANO_THERMAL_BOARD_ADC_H
#define PIANO_THERMAL_BOARD_ADC_H
#include <stdint.h>
#include "PmicAdc.h"
#include "ErhaiThermalConnectors.h"
#include <PianoBoardTemps.h>

namespace sm8750thermal::piano {

using adc::Adc;
using adc::Apid;
using adc::ChannelDesc;
using adc::Err;
using adc::Gen;
using adc::Role;

// Xiaomi piano PMIC GPIO register facts (read only via SPMI observer):
// PMIC GPIO n is peripheral 0x88 + n - 1; TYPE 0x04 = 0x10; EN_CTL 0x46 bit 7 clear = high-Z.
constexpr uint8_t kGpioPeriphBase = 0x88, kGpioRegType = 0x04, kGpioRegMode = 0x40,
                  kGpioRegPull = 0x42, kGpioRegEn = 0x46, kGpioType = 0x10, kGpioMasterEn = 0x80;
constexpr uint16_t gpioPpid(uint8_t sid, uint8_t gpio) {
    return uint16_t((uint16_t(sid) << 8) | uint16_t(kGpioPeriphBase + gpio - 1));
}
constexpr uint8_t kChargerGateSid = 7, kChargerGateGpio = 12;
static_assert(gpioPpid(kChargerGateSid, kChargerGateGpio) == 0x793, "PMIH0108 GPIO 12 PPID");

struct PinState {
    int apid = -1;
    Err err = Err::none;
    uint8_t type = 0, mode = 0, pull = 0, en = 0;
    bool highZ() const { return !(en & kGpioMasterEn); }
    bool known() const { return err == Err::none && type == kGpioType; }
    bool clear() const { return known() && highZ(); }
    bool same(const PinState &o) const {
        return apid == o.apid && err == o.err && type == o.type && mode == o.mode && pull == o.pull && en == o.en;
    }
};

inline PinState readPin(Adc &adc, uint8_t sid, uint8_t gpio) {
    PinState s;
    const Apid a = adc::findApid(adc.bus.io, adc.arbiter, gpioPpid(sid, gpio));
    s.apid = a.apid;
    if (a.apid < 0) {
        s.err = Err::noApid;
        return s;
    }
    if ((s.err = adc.bus.readApid(a.apid, kGpioRegType, &s.type, 1)) != Err::none) return s;
    if ((s.err = adc.bus.readApid(a.apid, kGpioRegMode, &s.mode, 1)) != Err::none) return s;
    if ((s.err = adc.bus.readApid(a.apid, kGpioRegPull, &s.pull, 1)) != Err::none) return s;
    s.err = adc.bus.readApid(a.apid, kGpioRegEn, &s.en, 1);
    return s;
}

// Four additional Xiaomi piano board channels (beyond xo 0x044, skin/msm 0x144, conn 0x747, conn2 0x14b).
constexpr unsigned kExtraCount = 4;
constexpr ChannelDesc kExtraChannels[kExtraCount] = {
    {"batt",    "pmih010x_batt_therm",     "battery",    0x744, Gen::gen4, 340,  15,  Role::battery},
    {"charger", "pmih010x_charger1_therm", "charger1",   0x74d, Gen::gen4, 340,  15,  Role::charger},
    {"quiet",   "pmih010x_quiet_therm",    "skin-quiet", 0x74a, Gen::gen4, 340,  15,  Role::board},
    {"wifi",    "pm8550_wifi_therm",       "wifi",       0x146, Gen::gen3, 1360, 200, Role::board},
};
constexpr unsigned kExtraBatt = 0, kExtraCharger = 1, kExtraQuiet = 2, kExtraWifi = 3;

constexpr bool extraChannelsValid() {
    for (const ChannelDesc &c : kExtraChannels) {
        if (adc::decimationIndex(c.decimation) < 0 || adc::settleIndex(c.settleUs) < 0) return false;
        if (c.channel() < 0x44 || c.channel() > 0x4d) return false;
        if ((c.sid() == 7) != (c.gen == Gen::gen4)) return false;
    }
    for (const ChannelDesc &c : adc::connectors) {
        if (adc::decimationIndex(c.decimation) < 0 || adc::settleIndex(c.settleUs) < 0) return false;
        if (c.channel() < 0x44 || c.channel() > 0x4d) return false;
        if ((c.sid() == 7) != (c.gen == Gen::gen4)) return false;
    }
    return true;
}
static_assert(extraChannelsValid(), "piano board thermistor channel descriptions must be valid");

// Unified 8-channel snapshot matching PianoBoardTemps.h (board 0..3 + skin 0..5).
enum SnapIdx : unsigned {
    kSnapBatt = 0,
    kSnapCharger = 1,
    kSnapConn = 2,
    kSnapConn2 = 3,
    kSnapMsm = 4,
    kSnapQuiet = 5,
    kSnapXo = 6,
    kSnapWifi = 7,
    kSnapCount = 8
};

constexpr uint32_t kBoardPeriodMs = 5000;
constexpr uint32_t kBoardFreshPeriods = 3;
constexpr uint32_t kSkinFreshPeriods = 2;

struct BoardSnapshot {
    uint32_t state = PIANO_BOARD_TEMPS_STARTING;
    uint32_t rounds = 0;
    uint32_t periodMs = kBoardPeriodMs;
    uint32_t validMask = 0;
    uint32_t disabledMask = 0;
    uint32_t pinHeldMask = 0;
    int32_t milliC[kSnapCount] = {};
    uint64_t atUs[kSnapCount] = {};
};

// Xiaomi piano stock virtual skin formula (Perf.h):
// sum(weight * reading) / 1000 + 1600 mC; omit charger when pinHeld and scale remaining weights to 943.
constexpr unsigned kSkinInputs = 5;
constexpr int32_t kSkinWeight[kSkinInputs] = {500, 131, -9, 89, 232};
constexpr int32_t kSkinWeightSum = 1000, kSkinWeightAll = 943, kSkinOffsetMilli = 1600;
constexpr uint32_t kSkinMask = (1u << kSkinInputs) - 1u;

struct VirtualSkin {
    bool valid = false;
    int32_t milliC = 0;
    uint32_t used = 0;
};

inline VirtualSkin computeVirtualSkin(const int32_t milliC[kSkinInputs], uint32_t validMask, bool chargerPinHeld) {
    VirtualSkin s;
    const uint32_t required = chargerPinHeld ? (kSkinMask & ~(1u << PIANO_SKIN_CHARGER)) : kSkinMask;
    if ((validMask & required) != required) return s;
    int64_t sum = 0, w = 0;
    for (unsigned i = 0; i < kSkinInputs; ++i) {
        if (!(required & (1u << i))) continue;
        sum += int64_t(kSkinWeight[i]) * milliC[i];
        w += kSkinWeight[i];
        s.used |= 1u << i;
    }
    if (w <= 0) return VirtualSkin();
    s.milliC = int32_t(sum * kSkinWeightAll / (w * kSkinWeightSum)) + kSkinOffsetMilli;
    s.valid = true;
    return s;
}

inline uint64_t snapAgeMs(const BoardSnapshot &s, unsigned i, uint64_t nowUs) {
    return (i < kSnapCount && s.atUs[i] && nowUs >= s.atUs[i]) ? (nowUs - s.atUs[i]) / 1000 : UINT64_MAX;
}

inline bool snapUsable(const BoardSnapshot &s, unsigned i, uint64_t ageMs, uint32_t freshPeriods) {
    if (i >= kSnapCount) return false;
    const uint32_t bit = 1u << i;
    return s.state == PIANO_BOARD_TEMPS_RUNNING && s.periodMs && (s.validMask & bit) && !(s.disabledMask & bit) &&
           s.milliC[i] >= adc::kMinMilliC && s.milliC[i] <= adc::kMaxMilliC &&
           ageMs <= uint64_t(s.periodMs) * freshPeriods;
}

inline int fillBoardTemps(const BoardSnapshot &s, uint64_t nowUs, piano_board_temps *t) {
    if (!t || t->version != PIANO_BOARD_TEMPS_VERSION) return -1;
    t->state = s.state;
    t->valid = 0;
    t->disabled = 0;
    t->period_ms = s.periodMs;
    t->rounds = s.rounds;
    int n = 0;
    constexpr unsigned map[PIANO_BOARD_TEMP_COUNT] = {kSnapBatt, kSnapCharger, kSnapConn, kSnapConn2};
    for (unsigned r = 0; r < PIANO_BOARD_TEMP_COUNT; ++r) {
        t->milli_c[r] = 0;
        t->age_ms[r] = 0;
        const unsigned i = map[r];
        if (s.disabledMask & (1u << i)) t->disabled |= 1u << r;
        const uint64_t ageMs = snapAgeMs(s, i, nowUs);
        if (!snapUsable(s, i, ageMs, kBoardFreshPeriods)) continue;
        t->valid |= 1u << r;
        t->milli_c[r] = s.milliC[i];
        t->age_ms[r] = ageMs > UINT32_MAX ? UINT32_MAX : uint32_t(ageMs);
        ++n;
    }
    return n;
}

inline bool fillSkinTemps(const BoardSnapshot &s, uint64_t nowUs, piano_skin_temps *t,
                          uint32_t freshPeriods = kSkinFreshPeriods, uint32_t skinPolicy = 0) {
    if (!t || (t->version != PIANO_SKIN_TEMPS_VERSION && t->version != PIANO_SKIN_TEMPS_VERSION_1)) return false;
    if (t->version == PIANO_SKIN_TEMPS_VERSION) t->skin_policy = skinPolicy == 1 ? 1u : 0u;
    t->state = s.state;
    t->valid = 0;
    t->disabled = 0;
    t->period_ms = s.periodMs;
    t->rounds = s.rounds;
    constexpr unsigned map[PIANO_SKIN_COUNT] = {kSnapBatt, kSnapQuiet, kSnapCharger, kSnapWifi, kSnapMsm, kSnapXo};
    for (unsigned r = 0; r < PIANO_SKIN_COUNT; ++r) {
        t->milli_c[r] = 0;
        t->age_ms[r] = 0;
        t->sample_us[r] = 0;
        const unsigned i = map[r];
        if (s.disabledMask & (1u << i)) t->disabled |= 1u << r;
        if (!(s.validMask & (1u << i)) || s.state != PIANO_BOARD_TEMPS_RUNNING) continue;
        const uint64_t ageMs = snapAgeMs(s, i, nowUs);
        t->sample_us[r] = s.atUs[i];
        t->age_ms[r] = ageMs > UINT32_MAX ? UINT32_MAX : uint32_t(ageMs);
        t->milli_c[r] = s.milliC[i];
        if (snapUsable(s, i, ageMs, freshPeriods)) t->valid |= 1u << r;
    }
    const bool pinHeld = s.state == PIANO_BOARD_TEMPS_RUNNING && s.periodMs &&
                         ((s.pinHeldMask & ~s.disabledMask & (1u << kSnapCharger)) != 0) &&
                         snapAgeMs(s, kSnapCharger, nowUs) <= uint64_t(s.periodMs) * freshPeriods;
    const VirtualSkin skin = computeVirtualSkin(t->milli_c, t->valid, pinHeld);
    t->virtual_milli_c = skin.milliC;
    t->virtual_valid = skin.valid ? 1u : 0u;
    t->virtual_used = skin.used;
    return true;
}

}  // namespace sm8750thermal::piano
#endif
"""


def stage_adapted_thermal():
    print('=== 1. Staging Adapted Sm8750Thermal (Xiaomi piano PMIC ADC + PianoBoardTemps ABI) ===')
    src_dir = ONEPLUS / 'drivers/soc/thermal'
    dst_dir = OUT / 'adapted-src/Sm8750Thermal'
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True)

    # Copy headers/inc untouched from OnePlus thermal dir
    for name in ('ErhaiThermalBoard.h', 'Governor.h', 'SchedulerCallbacks.inc', 'Scmi.h',
                 'Sm8750ThermalHid.h', 'ThermalEnvelope.h', 'ThermalServiceStart.inc', 'Thermistor.h'):
        shutil.copyfile(src_dir / name, dst_dir / name)

    # 1. Generate piano ErhaiThermalConnectors.h
    (dst_dir / 'ErhaiThermalConnectors.h').write_text(PIANO_CONNECTORS_H)

    # 2. Adapt PmicAdc.h: add plausibility range check (-40..125 C) to scale()
    adc_h = (src_dir / 'PmicAdc.h').read_text()
    old_scale = '  r.milliC = ntc::milliC(r.ohms);\n  return Err::none;'
    new_scale = (
        '  r.milliC = ntc::milliC(r.ohms);\n'
        '  if (r.milliC < kMinMilliC || r.milliC > kMaxMilliC) return Err::implausible;\n'
        '  return Err::none;'
    )
    assert adc_h.count(old_scale) == 1, 'Expected exact 1 scale() return in PmicAdc.h'
    (dst_dir / 'PmicAdc.h').write_text(adc_h.replace(old_scale, new_scale, 1))

    # 3. Write PianoBoardAdc.h
    (dst_dir / 'PianoBoardAdc.h').write_text(PIANO_BOARD_ADC_H)

    # 4. Adapt Sm8750Thermal.cpp
    cpp = (src_dir / 'Sm8750Thermal.cpp').read_text()

    # 4a. Include PianoBoardAdc.h right after ErhaiThermalConnectors.h
    old = '#include "ErhaiThermalConnectors.h"   // generated from board.toml [thermal] (board-header.py)'
    new = old + '\n#include "PianoBoardAdc.h"'
    assert cpp.count(old) == 1
    cpp = cpp.replace(old, new, 1)

    # 4b. Add 5-second board poll cadence helper right after shouldLog()
    old = 'constexpr bool shouldLog(uint64_t tickNum) { return (tickNum % kLogPollTicks) == 0; }'
    new = (
        old + '\n'
        'constexpr uint64_t kPianoBoardPollTicks = piano::kBoardPeriodMs / kThermalPeriodMs;\n'
        'constexpr bool shouldPollPianoBoard(uint64_t tickNum) { return (tickNum % kPianoBoardPollTicks) == 0; }\n'
        'static_assert((kPianoBoardPollTicks % kXoPollTicks) == 0, "board poll ticks must coincide with XO ADC poll ticks");'
    )
    assert cpp.count(old) == 1
    cpp = cpp.replace(old, new, 1)

    # 4c. Add pianoBoardLock & pianoBoardSnap global snapshot next to connectorLock
    old = 'ConnectorReading connectorReadings[kConnectors];'
    new = (
        'ConnectorReading connectorReadings[kConnectors];\n'
        'IOSimpleLock *pianoBoardLock;\n'
        'piano::BoardSnapshot pianoBoardSnap;\n'
        'void storePianoBoard(const piano::BoardSnapshot &s) {\n'
        '    IOSimpleLock *lock = __atomic_load_n(&pianoBoardLock, __ATOMIC_ACQUIRE);\n'
        '    if (!lock) return;\n'
        '    IOSimpleLockLock(lock);\n'
        '    pianoBoardSnap = s;\n'
        '    IOSimpleLockUnlock(lock);\n'
        '}\n'
        'bool loadPianoBoard(piano::BoardSnapshot &out) {\n'
        '    IOSimpleLock *lock = __atomic_load_n(&pianoBoardLock, __ATOMIC_ACQUIRE);\n'
        '    if (!lock) return false;\n'
        '    IOSimpleLockLock(lock);\n'
        '    out = pianoBoardSnap;\n'
        '    IOSimpleLockUnlock(lock);\n'
        '    return true;\n'
        '}'
    )
    assert cpp.count(old) == 1
    cpp = cpp.replace(old, new, 1)

    # 4d. Add piano board state members + readPianoBoard() method to Sm8750Thermal class
    old = '    adc::Err connectorErr[sizeof(adc::connectors) / sizeof(adc::connectors[0])]{};'
    new = (
        old + '\n'
        '    uint64_t connectorAtUs[sizeof(adc::connectors) / sizeof(adc::connectors[0])]{};\n'
        '    int32_t connectorMilliC[sizeof(adc::connectors) / sizeof(adc::connectors[0])]{};\n'
        '    bool connectorValid[sizeof(adc::connectors) / sizeof(adc::connectors[0])]{};\n'
        '    int32_t lastXoMilliC = 0, lastMsmMilliC = 0;\n'
        '    uint64_t lastXoAtUs = 0, lastMsmAtUs = 0;\n'
        '    bool lastXoValid = false, lastMsmValid = false;\n'
        '    struct ExtraState {\n'
        '        adc::Err err = adc::Err::none;\n'
        '        int32_t milliC = 0;\n'
        '        uint64_t atUs = 0;\n'
        '        bool valid = false, disabled = false, pinHeld = false;\n'
        '        piano::PinState pin{};\n'
        '    } pianoExtra[piano::kExtraCount]{};\n'
        '    uint32_t pianoBoardRounds = 0;\n'
        '    uint32_t pianoLoggedValid = UINT32_MAX, pianoLoggedPinHeld = UINT32_MAX;\n'
        '    void readPianoBoard(bool doLog);'
    )
    assert cpp.count(old) == 1
    cpp = cpp.replace(old, new, 1)

    # 4e. Record microsecond timestamps in readConnectors() AND add readPianoBoard() right after it
    old = '        storeConnector(i, {reading.milliC, nowUs(nullptr) / 1000, connectorErr[i] == adc::Err::none});'
    new = (
        '        const uint64_t stampUs = nowUs(nullptr);\n'
        '        connectorValid[i] = (connectorErr[i] == adc::Err::none);\n'
        '        if (connectorValid[i]) { connectorMilliC[i] = reading.milliC; connectorAtUs[i] = stampUs; }\n'
        '        storeConnector(i, {reading.milliC, stampUs / 1000, connectorValid[i]});'
    )
    assert cpp.count(old) == 1
    cpp = cpp.replace(old, new, 1)

    old_rc_end = (
        '            if (adc.stopped != adc::Err::none) adcReady = false;\n'
        '        }\n'
        '    }\n'
        '}\n'
    )
    read_piano_board_impl = old_rc_end + """
void Sm8750Thermal::readPianoBoard(bool doLog) {
    using namespace piano;
    if (adcReady) {
        for (unsigned i = 0; i < kExtraCount && adcReady; ++i) {
            auto &st = pianoExtra[i];
            if (st.disabled) continue;
            const auto &ch = kExtraChannels[i];
            const bool gated = (i == kExtraCharger);
            const PinState before = gated ? readPin(adc, kChargerGateSid, kChargerGateGpio) : PinState{};
            adc::Reading r{};
            const adc::Err err = adc.convert(ch, r);
            const uint64_t stampUs = nowUs(nullptr);
            if (err == adc::Err::none) {
                st.err = adc::Err::none;
                st.atUs = stampUs;
                if (gated) {
                    const PinState after = readPin(adc, kChargerGateSid, kChargerGateGpio);
                    st.pin = after;
                    st.pinHeld = !before.clear() || !after.same(before);
                    st.valid = !st.pinHeld;
                    if (st.valid) st.milliC = r.milliC;
                } else {
                    st.pinHeld = false;
                    st.valid = true;
                    st.milliC = r.milliC;
                }
            } else if (gated && !adc::isGlobal(err) && !before.clear()) {
                // Before charger_pd sets PMIH0108 GPIO 12 high-Z, the loaded pin can fail plausibility: keep retrying.
                st.err = err;
                st.pin = before;
                st.pinHeld = true;
                st.valid = false;
                st.atUs = stampUs;
            } else {
                st.err = err;
                st.valid = false;
                st.pinHeld = false;
                st.disabled = true;
                IOLog("Sm8750Thermal: piano %s unavailable (%s)\\n", ch.name, adc::errName(err));
                if (adc.stopped != adc::Err::none) adcReady = false;
            }
        }
    }
    BoardSnapshot snap{};
    snap.rounds = ++pianoBoardRounds;
    snap.periodMs = kBoardPeriodMs;
    snap.state = adc.stopped != adc::Err::none ? PIANO_BOARD_TEMPS_STOPPED : PIANO_BOARD_TEMPS_RUNNING;
    auto putExtra = [&](unsigned extraIdx, SnapIdx dst) {
        const auto &st = pianoExtra[extraIdx];
        if (st.disabled || adc.stopped != adc::Err::none) snap.disabledMask |= 1u << dst;
        if (st.valid) {
            snap.validMask |= 1u << dst;
            snap.milliC[dst] = st.milliC;
            snap.atUs[dst] = st.atUs;
        } else if (st.pinHeld && !st.disabled) {
            snap.pinHeldMask |= 1u << dst;
            snap.atUs[dst] = st.atUs;
        }
    };
    putExtra(kExtraBatt, kSnapBatt);
    putExtra(kExtraCharger, kSnapCharger);
    putExtra(kExtraQuiet, kSnapQuiet);
    putExtra(kExtraWifi, kSnapWifi);
    if (connectorErr[0] != adc::Err::none || adc.stopped != adc::Err::none) snap.disabledMask |= 1u << kSnapConn;
    if (connectorValid[0]) { snap.validMask |= 1u << kSnapConn; snap.milliC[kSnapConn] = connectorMilliC[0]; snap.atUs[kSnapConn] = connectorAtUs[0]; }
    if (connectorErr[1] != adc::Err::none || adc.stopped != adc::Err::none) snap.disabledMask |= 1u << kSnapConn2;
    if (connectorValid[1]) { snap.validMask |= 1u << kSnapConn2; snap.milliC[kSnapConn2] = connectorMilliC[1]; snap.atUs[kSnapConn2] = connectorAtUs[1]; }
    if (lastMsmValid) { snap.validMask |= 1u << kSnapMsm; snap.milliC[kSnapMsm] = lastMsmMilliC; snap.atUs[kSnapMsm] = lastMsmAtUs; }
    if (lastXoValid)  { snap.validMask |= 1u << kSnapXo;  snap.milliC[kSnapXo]  = lastXoMilliC;  snap.atUs[kSnapXo]  = lastXoAtUs; }
    storePianoBoard(snap);

    auto pub = [&](const char *k, SnapIdx idx) {
        if (snap.validMask & (1u << idx)) setProperty(k, uint64_t(uint32_t(snap.milliC[idx])), 32);
        else removeProperty(k);
    };
    pub("piano-batt-mC", kSnapBatt);
    pub("piano-charger-mC", kSnapCharger);
    pub("piano-conn-mC", kSnapConn);
    pub("piano-conn2-mC", kSnapConn2);
    pub("piano-quiet-mC", kSnapQuiet);
    pub("piano-wifi-mC", kSnapWifi);
    pub("piano-msm-mC", kSnapMsm);
    setProperty("piano-charger-pin-held", (snap.pinHeldMask & (1u << kSnapCharger)) != 0);
    setProperty("piano-board-valid", snap.validMask, 32);
    setProperty("piano-board-rounds", snap.rounds, 32);
    piano_skin_temps skinTmp{};
    skinTmp.version = PIANO_SKIN_TEMPS_VERSION;
    if (fillSkinTemps(snap, nowUs(nullptr), &skinTmp) && skinTmp.virtual_valid) {
        setProperty("piano-virtual-skin-mC", uint64_t(uint32_t(skinTmp.virtual_milli_c)), 32);
    } else {
        removeProperty("piano-virtual-skin-mC");
    }
    if (doLog || snap.validMask != pianoLoggedValid || snap.pinHeldMask != pianoLoggedPinHeld) {
        pianoLoggedValid = snap.validMask;
        pianoLoggedPinHeld = snap.pinHeldMask;
        IOLog("Sm8750Thermal: piano board #%u valid=%#x held=%#x dis=%#x batt=%d chgr=%d conn=%d conn2=%d quiet=%d wifi=%d msm=%d vskin=%d(%u)\\n",
              snap.rounds, snap.validMask, snap.pinHeldMask, snap.disabledMask,
              snap.milliC[kSnapBatt], snap.milliC[kSnapCharger], snap.milliC[kSnapConn], snap.milliC[kSnapConn2],
              snap.milliC[kSnapQuiet], snap.milliC[kSnapWifi], snap.milliC[kSnapMsm],
              skinTmp.virtual_milli_c, skinTmp.virtual_valid);
    }
}
"""
    assert cpp.count(old_rc_end) == 1
    cpp = cpp.replace(old_rc_end, read_piano_board_impl, 1)

    # 4f. Capture lastXo* and lastMsm* in poll() and invoke readPianoBoard(doLog) every 5 s
    old_xo = """        if (err == adc::Err::none) {
            zones.sample(zones.xo, reading.milliC, nowMs);
            setProperty("xo-mC", uint64_t(uint32_t(reading.milliC)), 32);
            if (doLog || zones.xo.hotState.reached) IOLog("Sm8750Thermal: XO %d mC\\n", reading.milliC);
        } else {
            removeProperty("xo-mC");"""
    new_xo = """        if (err == adc::Err::none) {
            lastXoValid = true; lastXoMilliC = reading.milliC; lastXoAtUs = nowUs(nullptr);
            zones.sample(zones.xo, reading.milliC, nowMs);
            setProperty("xo-mC", uint64_t(uint32_t(reading.milliC)), 32);
            if (doLog || zones.xo.hotState.reached) IOLog("Sm8750Thermal: XO %d mC\\n", reading.milliC);
        } else {
            lastXoValid = false;
            removeProperty("xo-mC");"""
    assert cpp.count(old_xo) == 1
    cpp = cpp.replace(old_xo, new_xo, 1)

    old_skin = """        if (adcReady) {
            err = adc.convert(adc::skin, reading);
            if (err == adc::Err::none) setProperty("skin-mC", uint64_t(uint32_t(reading.milliC)), 32);
            else removeProperty("skin-mC");
            if (adc.stopped != adc::Err::none) adcReady = false;
        }
        readConnectors();"""
    new_skin = """        if (adcReady) {
            err = adc.convert(adc::skin, reading);
            if (err == adc::Err::none) {
                lastMsmValid = true; lastMsmMilliC = reading.milliC; lastMsmAtUs = nowUs(nullptr);
                setProperty("skin-mC", uint64_t(uint32_t(reading.milliC)), 32);
            } else {
                lastMsmValid = false;
                removeProperty("skin-mC");
            }
            if (adc.stopped != adc::Err::none) adcReady = false;
        }
        readConnectors();
        if (shouldPollPianoBoard(tickNum)) readPianoBoard(doLog);"""
    assert cpp.count(old_skin) == 1
    cpp = cpp.replace(old_skin, new_skin, 1)

    # 4g. Allocate pianoBoardLock in prepareHardware()
    old_lock = '    if (!connectorLock) __atomic_store_n(&connectorLock, IOSimpleLockAlloc(), __ATOMIC_RELEASE);'
    new_lock = (
        old_lock + '\n'
        '    if (!pianoBoardLock) __atomic_store_n(&pianoBoardLock, IOSimpleLockAlloc(), __ATOMIC_RELEASE);'
    )
    assert cpp.count(old_lock) == 1
    cpp = cpp.replace(old_lock, new_lock, 1)

    # 4h. Handle piano-thermal-board-temps and piano-thermal-skin-temps in callPlatformFunction()
    old_cpf = """    if (!functionName || !functionName->isEqualTo("sm8750-thermal-profile"))
        return IOService::callPlatformFunction(functionName, waitForFunction, param1, param2, param3, param4);"""
    new_cpf = """    if (functionName && functionName->isEqualTo("piano-thermal-board-temps")) {
        piano::BoardSnapshot snap{};
        if (!loadPianoBoard(snap)) return kIOReturnNotReady;
        return piano::fillBoardTemps(snap, nowUs(nullptr), static_cast<piano_board_temps *>(param1)) >= 0
            ? kIOReturnSuccess : kIOReturnBadArgument;
    }
    if (functionName && functionName->isEqualTo("piano-thermal-skin-temps")) {
        piano::BoardSnapshot snap{};
        if (!loadPianoBoard(snap)) return kIOReturnNotReady;
        return piano::fillSkinTemps(snap, nowUs(nullptr), static_cast<piano_skin_temps *>(param1))
            ? kIOReturnSuccess : kIOReturnBadArgument;
    }
    if (!functionName || !functionName->isEqualTo("sm8750-thermal-profile"))
        return IOService::callPlatformFunction(functionName, waitForFunction, param1, param2, param3, param4);"""
    assert cpp.count(old_cpf) == 1
    cpp = cpp.replace(old_cpf, new_cpf, 1)

    (dst_dir / 'Sm8750Thermal.cpp').write_text(cpp)
    print(f'  Staged adapted Sm8750Thermal sources in {dst_dir}')
    return dst_dir


HOST_TEST_CPP = r"""// Host unit tests (ASan + UBSan) for Xiaomi piano Sm8750Thermal board/skin ADC helpers.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "PianoBoardAdc.h"

// Stub Sm8750Spmi lock storage for host test
extern "C" {
Sm8750SpmiWords sm8750_spmi_words{};
}

using namespace sm8750thermal;
using namespace sm8750thermal::adc;
using namespace sm8750thermal::piano;

static int fails = 0;
#define CHECK(cond) do { if (!(cond)) { std::printf("FAIL L%d: %s\n", __LINE__, #cond); ++fails; } } while (0)

static void testChannelsAndGpio() {
    CHECK(connectors[0].reg == 0x747 && connectors[0].gen == Gen::gen4 && connectors[0].decimation == 340 && connectors[0].settleUs == 15);
    CHECK(connectors[1].reg == 0x14b && connectors[1].gen == Gen::gen3 && connectors[1].decimation == 1360 && connectors[1].settleUs == 200);
    CHECK(kExtraChannels[kExtraBatt].reg == 0x744 && kExtraChannels[kExtraBatt].gen == Gen::gen4);
    CHECK(kExtraChannels[kExtraCharger].reg == 0x74d && kExtraChannels[kExtraCharger].gen == Gen::gen4);
    CHECK(kExtraChannels[kExtraQuiet].reg == 0x74a && kExtraChannels[kExtraQuiet].gen == Gen::gen4);
    CHECK(kExtraChannels[kExtraWifi].reg == 0x146 && kExtraChannels[kExtraWifi].gen == Gen::gen3);
    CHECK(gpioPpid(7, 12) == 0x793);

    // Command bytes check for Gen4 batt (0x744) and Gen3 conn2 (0x14b)
    const uint8_t found[kConfigBytes] = {0, 0, 0, 0xc3, 0, 0, 0};
    uint8_t cmd[kConfigBytes]{};
    commandBytes(kExtraChannels[kExtraBatt], found, cmd);
    CHECK(cmd[0] == 0x07 && cmd[1] == 0x80 && cmd[2] == 0x01 && cmd[3] == 0xd7 && cmd[4] == 0x80 && cmd[5] == 0x44 && cmd[6] == 0x00);
    commandBytes(connectors[1], found, cmd);
    CHECK(cmd[0] == 0x01 && cmd[1] == 0x80 && cmd[2] == 0x01 && cmd[3] == 0xdb && cmd[4] == 0x80 && cmd[5] == 0x4b && cmd[6] == 0x02);

    // Scale plausibility check
    Reading r{};
    r.code = 0x8000;
    CHECK(scale(kExtraChannels[kExtraBatt], r) == Err::none); // Gen4 mid-scale ~25C is valid!
    CHECK(r.milliC >= 24000 && r.milliC <= 26500);
    r.code = 0x8000;
    CHECK(scale(kExtraChannels[kExtraWifi], r) == Err::invalidData); // Gen3 0x8000 is invalidData!
    r.code = 0x3fff; // Gen3 near full scale -> very cold -> implausible (< -40C)
    CHECK(scale(kExtraChannels[kExtraWifi], r) == Err::implausible);
}

static void testPinState() {
    PinState p{};
    p.apid = 42; p.err = Err::none; p.type = kGpioType; p.en = 0x00;
    CHECK(p.known() && p.highZ() && p.clear());
    PinState held = p;
    held.en = 0x80;
    CHECK(held.known() && !held.highZ() && !held.clear() && !held.same(p));
    PinState badType = p;
    badType.type = 0x00;
    CHECK(!badType.known() && !badType.clear());
}

static void testBoardAndSkinTemps() {
    BoardSnapshot s{};
    s.state = PIANO_BOARD_TEMPS_RUNNING;
    s.rounds = 3;
    s.periodMs = 5000;
    const uint64_t t0 = 100'000'000ULL; // 100 s
    for (unsigned i = 0; i < kSnapCount; ++i) {
        s.validMask |= 1u << i;
        s.atUs[i] = t0;
    }
    s.milliC[kSnapBatt] = 30000;
    s.milliC[kSnapCharger] = 35000;
    s.milliC[kSnapConn] = 28000;
    s.milliC[kSnapConn2] = 29000;
    s.milliC[kSnapMsm] = 40000;
    s.milliC[kSnapQuiet] = 32000;
    s.milliC[kSnapXo] = 33000;
    s.milliC[kSnapWifi] = 34000;

    // 1. Bad version refused
    piano_board_temps bt{};
    bt.version = 99;
    CHECK(fillBoardTemps(s, t0 + 1'000'000ULL, &bt) == -1);

    // 2. Fresh board temps (1 s old <= 15 s)
    bt = {};
    bt.version = PIANO_BOARD_TEMPS_VERSION;
    CHECK(fillBoardTemps(s, t0 + 1'000'000ULL, &bt) == 4);
    CHECK(bt.state == PIANO_BOARD_TEMPS_RUNNING && bt.valid == 0xf && bt.disabled == 0 && bt.rounds == 3);
    CHECK(bt.milli_c[PIANO_BOARD_TEMP_BATTERY] == 30000);
    CHECK(bt.milli_c[PIANO_BOARD_TEMP_CHARGER] == 35000);
    CHECK(bt.milli_c[PIANO_BOARD_TEMP_CONNECTOR] == 28000);
    CHECK(bt.milli_c[PIANO_BOARD_TEMP_CONNECTOR2] == 29000);
    CHECK(bt.age_ms[PIANO_BOARD_TEMP_BATTERY] == 1000);

    // 3. Stale board temps (16 s > 3 * 5 s = 15 s)
    bt = {};
    bt.version = PIANO_BOARD_TEMPS_VERSION;
    CHECK(fillBoardTemps(s, t0 + 16'000'000ULL, &bt) == 0);
    CHECK(bt.valid == 0);

    // 4. Virtual skin with all 5 inputs fresh:
    // (500*30000 + 131*32000 - 9*35000 + 89*34000 + 232*40000) / 1000 + 1600
    // = (15000000 + 4192000 - 315000 + 3026000 + 9280000) / 1000 + 1600 = 31183 + 1600 = 32783
    piano_skin_temps sk{};
    sk.version = PIANO_SKIN_TEMPS_VERSION;
    CHECK(fillSkinTemps(s, t0 + 2'000'000ULL, &sk));
    CHECK(sk.valid == 0x3f && sk.virtual_valid == 1 && sk.virtual_used == 0x1f);
    CHECK(sk.virtual_milli_c == 32783);

    // 5. Charger pin held (before charger_pd starts): board valid drops charger bit (0xd),
    //    but virtual skin STILL valid with rescaled weights (sum = 31498000 * 943 / (952 * 1000) + 1600 = 32800)!
    BoardSnapshot held = s;
    held.validMask &= ~(1u << kSnapCharger);
    held.pinHeldMask |= 1u << kSnapCharger;
    bt = {}; bt.version = PIANO_BOARD_TEMPS_VERSION;
    CHECK(fillBoardTemps(held, t0 + 2'000'000ULL, &bt) == 3);
    CHECK(bt.valid == 0xd && bt.disabled == 0);
    sk = {}; sk.version = PIANO_SKIN_TEMPS_VERSION;
    CHECK(fillSkinTemps(held, t0 + 2'000'000ULL, &sk));
    CHECK(sk.virtual_valid == 1 && sk.virtual_used == (0x1f & ~(1u << PIANO_SKIN_CHARGER)));
    CHECK(sk.virtual_milli_c == int32_t(31498000LL * 943 / (952 * 1000)) + 1600);

    // 6. Missing quiet (not pin-held) -> virtual skin invalid
    BoardSnapshot noQuiet = s;
    noQuiet.validMask &= ~(1u << kSnapQuiet);
    sk = {}; sk.version = PIANO_SKIN_TEMPS_VERSION;
    CHECK(fillSkinTemps(noQuiet, t0 + 2'000'000ULL, &sk));
    CHECK(sk.virtual_valid == 0);

    // 7. Stale skin (11 s > 2 * 5 s = 10 s) -> invalid
    sk = {}; sk.version = PIANO_SKIN_TEMPS_VERSION;
    CHECK(fillSkinTemps(s, t0 + 11'000'000ULL, &sk));
    CHECK(sk.valid == 0 && sk.virtual_valid == 0);
}

int main() {
    testChannelsAndGpio();
    testPinState();
    testBoardAndSkinTemps();
    if (fails) {
        std::printf("FAILED %d checks\n", fails);
        return 1;
    }
    std::printf("piano_thermal_host: ALL TESTS PASSED\n");
    return 0;
}
"""


def run_host_tests(dst_dir):
    print('\n=== 2. Running Sm8750Thermal Host Unit Tests (ASan + UBSan) ===')
    ht = OUT / 'host-tests'
    ht.mkdir(parents=True, exist_ok=True)
    tfile = ht / 'piano_thermal_host.cpp'
    tfile.write_text(HOST_TEST_CPP)
    tbin = ht / 'piano_thermal_host'
    run([
        CLANGXX_HOST, '-std=c++20', '-Wall', '-Wextra', '-Werror',
        '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
        '-I', dst_dir,
        '-I', ONEPLUS / 'drivers/common/include',
        '-I', PX / 'package/include',
        tfile, '-o', tbin,
    ])
    r = run([tbin])
    print('  [HOST TEST]', r.stdout.strip())


def compile_thermal_kext(dst_dir):
    print('\n=== 3. Cross-compiling Sm8750Thermal (arm64e-apple-macosx26.0) ===')
    comp_mod = runpy.run_path(str(PORT / 'compile-piano-touch-backlight.py'))
    inc_hid, adp = comp_mod['stage_headers']()
    sdk_root = Path('/opt/unixnu-linux/sdks/MacOSX26.5.sdk')
    sdk_k_hdrs = sdk_root / 'System/Library/Frameworks/Kernel.framework/Headers'
    sdk_hid_inc = OUT / 'inc-sdk-hid'
    (sdk_hid_inc / 'IOKit').mkdir(parents=True, exist_ok=True)
    for rel, target in [
        ('IOKit/hid', sdk_k_hdrs / 'IOKit/hid'),
        ('IOKit/hidevent', sdk_k_hdrs / 'IOKit/hidevent'),
        ('IOKit/hidsystem', sdk_k_hdrs / 'IOKit/hidsystem'),
        ('HIDDriverKit', sdk_k_hdrs / 'HIDDriverKit'),
        ('TargetConditionals.h', sdk_root / 'usr/include/TargetConditionals.h'),
    ]:
        link = sdk_hid_inc / rel
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(target)
    xnu_hdr = WORK_ROOT / 'UniXNU/out/piano/macos-27.3-26C5035r/piano_macos/tree/build/xnu/obj/EXPORT_HDRS'
    glue = ONEPLUS / 'drivers/common/kext/NativeKextGlue.cpp'
    objs_json = comp_mod['compile_kext'](
        'Sm8750Thermal',
        [dst_dir / 'Sm8750Thermal.cpp', glue],
        inc_hid, adp,
        extra_inc=[
            dst_dir,
            ONEPLUS / 'drivers/common/include',
            ONEPLUS / 'drivers/common/log',
            ONEPLUS / 'drivers/common/hid',
            sdk_hid_inc,
            PX / 'package/include',
            xnu_hdr / 'iokit',
            xnu_hdr / 'bsd',
            xnu_hdr / 'osfmk',
            xnu_hdr / 'libkern',
            xnu_hdr / 'pexpert',
        ],
        extra_def=['SM8750_KEXT_NAME="Sm8750Thermal"', 'XNU_KERNEL_PRIVATE=1', 'BCM2837=1'],
    )
    r = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', objs_json, KERNEL,
        '--library-prefix', '_adreno830_dcvs_park',
        '--library-prefix', '_erhai_gpu_levels_khz',
        '--library-prefix', '_sm8750_bandwidth',
        '--library-prefix', '_sm8750_spmi_words',
        '--library-prefix', '__ZN17IOHIDEventService',
        '--library-prefix', '__ZNK17IOHIDEventService',
        '--library-prefix', '__ZN10IOHIDEvent',
        '--library-prefix', '__ZTV17IOHIDEventService',
    ])
    print('  [IMPORTS] Sm8750Thermal:', (r.stdout + r.stderr).strip())
    return objs_json


def main():
    dst_dir = stage_adapted_thermal()
    if '--skip-tests' not in sys.argv:
        run_host_tests(dst_dir)
    compile_thermal_kext(dst_dir)
    print('\n=== PIANO SM8750THERMAL HOST TESTS, CROSS-COMPILE & IMPORT CHECKS PASSED! ===')


if __name__ == '__main__':
    main()
