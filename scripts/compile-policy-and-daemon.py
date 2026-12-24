#!/usr/bin/env python3
"""Build adapted Sm8750Policy (instant display-off + rapid-cancel power key) and piano-display-sleep LaunchDaemon.

Never modifies upstream repos (/home/SLJH0403/unixnu-work/onepluspad-2pro-macos or UniXNU-xiaomipad8pro).
Outputs:
  - /home/SLJH0403/unixnu-work/piano-port/work/kext-build/Sm8750Policy/objects.json
  - /home/SLJH0403/unixnu-work/piano-port/work/userland-build/piano-display-sleep (ad-hoc signed arm64e Mach-O)
  - /home/SLJH0403/unixnu-work/piano-port/work/userland-build/org.erhai.piano-display-sleep.plist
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
USER_OUT = PORT / 'work/userland-build'

KERNEL = PORT / 'work/prebuilt-kernel/builder/out/k27/kernel.macho'
SDK = Path('/opt/unixnu-linux/CommandLineTools/SDKs/MacOSX.sdk')
CLANG_HOST = '/usr/bin/clang-21'
CLANGXX_HOST = '/usr/bin/clang++-21'
CLANG_KEXT = '/opt/unixnu-linux/llvm/bin/clang'
CLANGXX_KEXT = '/opt/unixnu-linux/llvm/bin/clang++'
LD64 = '/usr/bin/ld64.lld'


def run(cmd, **kw):
    cmd = [str(c) for c in cmd]
    print('  $', ' '.join(cmd[:8]) + (' ...' if len(cmd) > 8 else ''))
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        print('STDOUT:\n', r.stdout[-2500:])
        print('STDERR:\n', r.stderr[-2500:])
        raise RuntimeError(f'Command failed ({r.returncode}): {cmd[0]}')
    return r


def stage_adapted_policy():
    """Stage adapted Sm8750Policy/Policy.h and Sm8750Policy.cpp with instant display-off & rapid-cancel power key."""
    src_dir = ONEPLUS / 'drivers/common/policy/Sm8750Policy'
    dst_dir = OUT / 'adapted-src/Sm8750Policy'
    dst_dir.mkdir(parents=True, exist_ok=True)

    # --- 1. Adapt Policy.h ---
    ph = (src_dir / 'Policy.h').read_text()

    # 1a. Add Key::displayOff
    old = 'enum class Key : uint8_t { passThrough, sleep, wakeDisplay };   // the power key\'s short press'
    new = 'enum class Key : uint8_t { passThrough, sleep, wakeDisplay, displayOff };   // the power key\'s short press'
    assert old in ph, 'Missing Key enum in Policy.h'
    ph = ph.replace(old, new, 1)

    # 1b. Add display fallback constants after kLongPressMs
    old = 'constexpr uint32_t kLongPressMs = 1500;'
    new = (
        'constexpr uint32_t kLongPressMs = 1500;\n'
        'constexpr uint32_t kDisplayFallbackMs = 2000;      // daemon missing/failed -> fall back to kIOPMSleepNow\n'
        'constexpr uint32_t kDisplayServedGraceMs = 6000;   // daemon ran pmset displaysleepnow -> grace for WindowServer'
    )
    assert old in ph, 'Missing kLongPressMs in Policy.h'
    ph = ph.replace(old, new, 1)

    # 1c. Add powerKeyAction & displayChanges to Inputs
    old = '  uint32_t gpuClients = 0;       // Sm8750Gpu\'s sm8750-gpu-ceiling-clients (0: no Sm8750Gpu seen yet, or one without the slots)'
    new = (
        '  uint32_t gpuClients = 0;       // Sm8750Gpu\'s sm8750-gpu-ceiling-clients (0: no Sm8750Gpu seen yet, or one without the slots)\n'
        '  uint32_t powerKeyAction = 0;   // 0: immediate kIOPMSleepNow; 1: instant display off (pmset displaysleepnow)\n'
        '  uint32_t displayChanges = 0;   // NativeGopDisplay display-power change count'
    )
    assert old in ph, 'Missing gpuClients in Policy.h'
    ph = ph.replace(old, new, 1)

    # 1d. Add Kind::displaySleep
    old = 'enum class Kind : uint8_t { root, userActive, thermalProfile, gpuCeiling };'
    new = 'enum class Kind : uint8_t { root, userActive, thermalProfile, gpuCeiling, displaySleep };'
    assert old in ph, 'Missing Kind enum in Policy.h'
    ph = ph.replace(old, new, 1)

    # 1e. Upgrade Engine::powerKey with displayOff + instant cancel while displayPending is active
    old_pk = """  Key powerKey(const Inputs &in, uint32_t heldMs, Actions &out, const char **why) const
  {
    if (!c_.act) return *why = "sm8750-policy=1: decisions only", Key::passThrough;
    if (!c_.powerKey) return *why = "sm8750-policy-powerkey=0", Key::passThrough;
    if (heldMs >= kLongPressMs) return *why = "a long press is macOS's", Key::passThrough;
    if (!in.sleepOn) return *why = "no system sleep: macOS's own power key", Key::passThrough;
    if (in.screen == Screen::off) {
      out.add(Kind::userActive, 0, "power key");
      return *why = "the display is off: wake it", Key::wakeDisplay;
    }
    out.add(Kind::root, kSleepNow, "power key");
    return *why = in.screen == Screen::on ? "the display is on: sleep now" : "display state unknown: sleep now", Key::sleep;
  }"""
    new_pk = """  Key powerKey(const Inputs &in, uint32_t heldMs, Actions &out, const char **why, bool displayPending = false) const
  {
    if (!c_.act) return *why = "sm8750-policy=1: decisions only", Key::passThrough;
    if (!c_.powerKey) return *why = "sm8750-policy-powerkey=0", Key::passThrough;
    if (heldMs >= kLongPressMs) return *why = "a long press is macOS's", Key::passThrough;
    if (!in.sleepOn) return *why = "no system sleep: macOS's own power key", Key::passThrough;
    if (in.screen == Screen::off || displayPending) {
      out.add(Kind::userActive, 0, "power key");
      return *why = (displayPending && in.screen != Screen::off)
                        ? "display off in progress: cancel and wake it"
                        : "the display is off: wake it",
             Key::wakeDisplay;
    }
    if (in.powerKeyAction == 1) {
      out.add(Kind::displaySleep, 0, "power key");
      return *why = in.screen == Screen::on ? "the display is on: display off requested"
                                            : "display state unknown: display off requested",
             Key::displayOff;
    }
    out.add(Kind::root, kSleepNow, "power key");
    return *why = in.screen == Screen::on ? "the display is on: sleep now" : "display state unknown: sleep now", Key::sleep;
  }"""
    assert old_pk in ph, 'Missing Engine::powerKey block in Policy.h'
    ph = ph.replace(old_pk, new_pk, 1)

    # 1f. Add pure host-testable DisplaySleepState helper right after Engine class closes
    old_end = '// machdep.sm8750_sleep (k27 0062:'
    display_state_code = """// Portable display-off request tracker (locked separately from Engine so ErhaiButtons' poll thread and
// Sm8750Policy's worker thread coordinate cleanly without holding any lock across IOKit calls).
struct DisplaySleepState {
  bool pending = false;
  uint64_t reqAtMs = 0;
  uint32_t reqChanges = 0;
  uint32_t requests = 0;
  uint32_t followed = 0;
  uint32_t cancelled = 0;
  uint32_t fellBack = 0;

  uint32_t request(uint64_t nowMs, uint32_t displayChanges)
  {
    ++requests;
    pending = true;
    reqAtMs = nowMs;
    reqChanges = displayChanges;
    return requests;
  }

  bool cancel()
  {
    if (!pending) return false;
    pending = false;
    ++cancelled;
    return true;
  }

  uint32_t limitMs(uint32_t servedSeq) const
  {
    return (requests > 0 && servedSeq >= requests) ? kDisplayServedGraceMs : kDisplayFallbackMs;
  }

  bool check(const Inputs &in, uint64_t nowMs, uint32_t servedSeq, Actions &out)
  {
    if (!pending) return false;
    if (in.screen == Screen::off || in.displayChanges != reqChanges || in.lid == Lid::closed) {
      pending = false;
      ++followed;
      return false;
    }
    const uint32_t limit = limitMs(servedSeq);
    if (nowMs < reqAtMs || nowMs - reqAtMs < limit) return false;
    pending = false;
    ++fellBack;
    out.add(Kind::root, kSleepNow, "display-off request not served: sleep instead");
    return true;
  }

  uint32_t deadlineMs(uint64_t nowMs, uint32_t servedSeq) const
  {
    if (!pending) return 0;
    const uint32_t limit = limitMs(servedSeq);
    if (nowMs < reqAtMs) return limit;
    const uint64_t elapsed = nowMs - reqAtMs;
    return elapsed >= limit ? 1u : uint32_t(limit - elapsed);
  }
};

// machdep.sm8750_sleep (k27 0062:"""
    assert old_end in ph, 'Missing machdep.sm8750_sleep comment anchor in Policy.h'
    ph = ph.replace(old_end, display_state_code, 1)

    (dst_dir / 'Policy.h').write_text(ph)

    # --- 2. Adapt Sm8750Policy.cpp ---
    cpp = (src_dir / 'Sm8750Policy.cpp').read_text()

    # 2a. Add powerKeyAction to Args & readArgs()
    old = '  uint32_t level, lid, powerKey, kbd, holdoffMs, displayTick, keyboardLid, thermal, thermalGpuMhz, sleep,\n      sleepWake, lidSleepAC;'
    new = '  uint32_t level, lid, powerKey, powerKeyAction, kbd, holdoffMs, displayTick, keyboardLid, thermal, thermalGpuMhz, sleep,\n      sleepWake, lidSleepAC;'
    assert old in cpp, 'Missing Args struct in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    old = '  gArgs.powerKey = bootArg("sm8750-policy-powerkey", 1);'
    new = (
        '  gArgs.powerKey = bootArg("sm8750-policy-powerkey", 1);\n'
        '  gArgs.powerKeyAction = bootArg("sm8750-policy-powerkey-action", 0) == 1 ? 1u : 0u;'
    )
    assert old in cpp, 'Missing powerKey arg in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    # 2b. Add sysctl globals and handlers (gPowerKeyAction, gDisplaySleepServed, gOidPowerKeyAction, gOidDisplayServed)
    old = 'volatile uint32_t gLidArm;\nvolatile uint32_t gLpm;                 // machdep.sm8750_policy_lpm'
    new = (
        'volatile uint32_t gLidArm;\n'
        'volatile uint32_t gLpm;                 // machdep.sm8750_policy_lpm\n'
        'volatile uint32_t gPowerKeyAction;      // machdep.sm8750_policy_powerkey_action (0=sleep, 1=display-off)\n'
        'volatile uint32_t gDisplaySleepServed;  // machdep.sm8750_policy_display_sleep_served'
    )
    assert old in cpp, 'Missing sysctl globals in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    old = 'struct sysctl_oid gOidStatus, gOidLpm, gOidLidArm;'
    new = """int sysctlPowerKeyAction(struct sysctl_oid *oidp, void *, int, struct sysctl_req *req)
{
  int v = int(__atomic_load_n(&gPowerKeyAction, __ATOMIC_ACQUIRE));
  const int err = sysctl_handle_int(oidp, &v, 0, req);
  if (err || !req->newptr) return err;
  if (v != 0 && v != 1) return EINVAL;
  if (__atomic_exchange_n(&gPowerKeyAction, uint32_t(v), __ATOMIC_ACQ_REL) != uint32_t(v)) {
    note("power key short press: %s (runtime switch)", v ? "display off" : "sleep");
    kickFromSysctl();
  }
  return 0;
}

int sysctlDisplaySleepServed(struct sysctl_oid *oidp, void *, int, struct sysctl_req *req)
{
  int v = int(__atomic_load_n(&gDisplaySleepServed, __ATOMIC_ACQUIRE));
  const int err = sysctl_handle_int(oidp, &v, 0, req);
  if (err || !req->newptr) return err;
  __atomic_store_n(&gDisplaySleepServed, uint32_t(v), __ATOMIC_RELEASE);
  kickFromSysctl();
  return 0;
}

struct sysctl_oid gOidStatus, gOidLpm, gOidLidArm, gOidPowerKeyAction, gOidDisplayServed;"""
    assert old in cpp, 'Missing gOidStatus decl in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    # 2c. Add kDisplayReq bit & fKeyLock + fDispState + fDispActivePublished members to Sm8750Policy class
    old = '  enum : uint32_t { kKeyboard = 1, kPower = 2, kLpm = 4, kRoot = 8, kService = 16, kDisplay = 32 };   // what woke the thread (log)'
    new = '  enum : uint32_t { kKeyboard = 1, kPower = 2, kLpm = 4, kRoot = 8, kService = 16, kDisplay = 32, kDisplayReq = 64 };   // what woke the thread (log)'
    assert old in cpp, 'Missing kick bits enum in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    old = '  IOLock *fLock = nullptr;'
    new = (
        '  IOLock *fLock = nullptr;\n'
        '  IOLock *fKeyLock = nullptr;\n'
        '  DisplaySleepState fDispState;\n'
        '  bool fDispActivePublished = false;'
    )
    assert old in cpp, 'Missing fLock member in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    # 2d. Allocate fKeyLock and initialize gPowerKeyAction + register new sysctls in start()
    old = '  fLock = IOLockAlloc();\n  fDisplayLock = IOLockAlloc();\n  gStatusLock = IOLockAlloc();\n  if (!fLock || !fDisplayLock || !gStatusLock) {'
    new = (
        '  fLock = IOLockAlloc();\n'
        '  fKeyLock = IOLockAlloc();\n'
        '  fDisplayLock = IOLockAlloc();\n'
        '  gStatusLock = IOLockAlloc();\n'
        '  if (!fLock || !fKeyLock || !fDisplayLock || !gStatusLock) {'
    )
    assert old in cpp, 'Missing IOLockAlloc block in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    old = '  __atomic_store_n(&gLidArm,bootArg("sm8750-policy-lid-arm",1)?1u:0u,__ATOMIC_RELEASE);'
    new = (
        '  __atomic_store_n(&gLidArm,bootArg("sm8750-policy-lid-arm",1)?1u:0u,__ATOMIC_RELEASE);\n'
        '  __atomic_store_n(&gPowerKeyAction, gArgs.powerKeyAction, __ATOMIC_RELEASE);'
    )
    assert old in cpp, 'Missing gLidArm init in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    old = '  sysctl_register_oid(&gOidLidArm);\n  sysctl_register_oid(&gOidStatus);\n  sysctl_register_oid(&gOidLpm);'
    new = (
        '  fillOid(gOidPowerKeyAction, "sm8750_policy_powerkey_action", CTLTYPE_INT | CTLFLAG_RW | CTLFLAG_LOCKED,\n'
        '          sysctlPowerKeyAction, "I", "Sm8750Policy: power key short press (0=sleep, 1=display-off)");\n'
        '  fillOid(gOidDisplayServed, "sm8750_policy_display_sleep_served", CTLTYPE_INT | CTLFLAG_RW | CTLFLAG_LOCKED,\n'
        '          sysctlDisplaySleepServed, "I", "Sm8750Policy: display-off requests served by userland");\n'
        '  sysctl_register_oid(&gOidLidArm);\n'
        '  sysctl_register_oid(&gOidStatus);\n'
        '  sysctl_register_oid(&gOidLpm);\n'
        '  sysctl_register_oid(&gOidPowerKeyAction);\n'
        '  sysctl_register_oid(&gOidDisplayServed);\n'
        '  setProperty("sm8750-policy-display-sleep-requests", uint64_t(0), 32);\n'
        '  setProperty("sm8750-policy-display-sleep-active", false);\n'
        '  note("power key short press mode: %s (sm8750-policy-powerkey-action=%u)",\n'
        '       gArgs.powerKeyAction ? "display off (instant wake)" : "system sleep", gArgs.powerKeyAction);'
    )
    assert old in cpp, 'Missing sysctl_register_oid block in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    # 2e. Populate in.powerKeyAction and in.displayChanges in gather()
    old = '  in.sleepOn = fSleepOn;\n  in.wakeMask = fWakeMask;'
    new = (
        '  in.sleepOn = fSleepOn;\n'
        '  in.wakeMask = fWakeMask;\n'
        '  in.powerKeyAction = __atomic_load_n(&gPowerKeyAction, __ATOMIC_ACQUIRE);\n'
        '  in.displayChanges = __atomic_load_n(&fDisplayMessages, __ATOMIC_ACQUIRE);'
    )
    assert old in cpp, 'Missing sleepOn/wakeMask in gather()'
    cpp = cpp.replace(old, new, 1)

    # 2f. Handle Kind::displaySleep in perform() (safe no-op if called via perform; real emit is done cleanly in callPlatformFunction)
    old = '      case Kind::userActive:\n        __atomic_add_fetch(&fUserActive, 1u, __ATOMIC_RELAXED);\n        if (fConfig.act && root) root->requestUserActive(this, x.why);\n        note("root domain: %s (%s): the display wakes", fConfig.act ? "user active requested" : "would request user active", x.why);\n        break;'
    new = (
        '      case Kind::userActive:\n'
        '        __atomic_add_fetch(&fUserActive, 1u, __ATOMIC_RELAXED);\n'
        '        if (fConfig.act && root) root->requestUserActive(this, x.why);\n'
        '        note("root domain: %s (%s): the display wakes", fConfig.act ? "user active requested" : "would request user active", x.why);\n'
        '        break;\n'
        '      case Kind::displaySleep:\n'
        '        break;'
    )
    assert old in cpp, 'Missing Kind::userActive in perform()'
    cpp = cpp.replace(old, new, 1)

    # 2g. Update describe() to include powerkey mode and display-off counters (gStatus buffer 640 -> 800 B)
    old = 'char gStatus[640] = "starting\\n";'
    new = 'char gStatus[800] = "starting\\n";'
    assert old in cpp, 'Missing gStatus buffer in Sm8750Policy.cpp'
    cpp = cpp.replace(old, new, 1)

    old_desc = """void Sm8750Policy::describe(const Inputs &in, const View &v)
{
  IOLockLock(gStatusLock);
  snprintf(gStatus, sizeof gStatus,
           "level %u (%s); cover %s, %sattached; %s; display %s; Low Power Mode %u; sleep %s, wake mask %#x; thermal %s; close: %s "
           "(%s); profile %s (%s); GPU ceiling %u MHz (written %u%s); keyboard wake %u, latch %u; sent: root %u, user-active %u, "
           "profile %u, gpu %u; power keys %u, keyboard wakes %u, input changes %u; display messages %u (%s), tick %u ms\\n",
           gArgs.level, fConfig.act ? "acting" : "decisions only", lidName(in.lid), in.attached ? "" : "not ", powerName(in.power),
           screenName(in.screen), in.lpm ? 1u : 0u, in.sleepOn ? "on" : "off", in.wakeMask, thermalName(in.thermal),
           closeName(v.close), v.closeWhy, profileName(v.profile), v.profileWhy, v.gpuKhz / 1000, fEngine.gpuWritten() / 1000,
           fEngine.gpuOwnSlot() ? ", client 1" : fEngine.gpuHeld() ? ", Sm8750Thermal holds the slot" : ", shared slot",
           v.keyboardWake ? 1u : 0u, v.keyboardLatch ? 1u : 0u, __atomic_load_n(&fRootSent, __ATOMIC_RELAXED),
           __atomic_load_n(&fUserActive, __ATOMIC_RELAXED), fProfileCalls, fGpuCalls, __atomic_load_n(&fKeys, __ATOMIC_RELAXED),
           fKbdWakes, fInputChanges, __atomic_load_n(&fDisplayMessages, __ATOMIC_ACQUIRE),
           in.displayEvents ? "events" : "polled", fEngine.tickMs(in));
  IOLockUnlock(gStatusLock);
}"""
    new_desc = """void Sm8750Policy::describe(const Inputs &in, const View &v)
{
  IOLockLock(fKeyLock);
  const DisplaySleepState ds = fDispState;
  IOLockUnlock(fKeyLock);
  const uint32_t served = __atomic_load_n(&gDisplaySleepServed, __ATOMIC_ACQUIRE);
  IOLockLock(gStatusLock);
  snprintf(gStatus, sizeof gStatus,
           "level %u (%s); cover %s, %sattached; %s; display %s; Low Power Mode %u; sleep %s, wake mask %#x; thermal %s; close: %s "
           "(%s); profile %s (%s); GPU ceiling %u MHz (written %u%s); keyboard wake %u, latch %u; sent: root %u, user-active %u, "
           "profile %u, gpu %u; power keys %u (%s), display-off req %u (served %u, followed %u, cancelled %u, fallback %u, pending %u); "
           "keyboard wakes %u, input changes %u; display messages %u (%s), tick %u ms\\n",
           gArgs.level, fConfig.act ? "acting" : "decisions only", lidName(in.lid), in.attached ? "" : "not ", powerName(in.power),
           screenName(in.screen), in.lpm ? 1u : 0u, in.sleepOn ? "on" : "off", in.wakeMask, thermalName(in.thermal),
           closeName(v.close), v.closeWhy, profileName(v.profile), v.profileWhy, v.gpuKhz / 1000, fEngine.gpuWritten() / 1000,
           fEngine.gpuOwnSlot() ? ", client 1" : fEngine.gpuHeld() ? ", Sm8750Thermal holds the slot" : ", shared slot",
           v.keyboardWake ? 1u : 0u, v.keyboardLatch ? 1u : 0u, __atomic_load_n(&fRootSent, __ATOMIC_RELAXED),
           __atomic_load_n(&fUserActive, __ATOMIC_RELAXED), fProfileCalls, fGpuCalls, __atomic_load_n(&fKeys, __ATOMIC_RELAXED),
           in.powerKeyAction ? "display-off" : "sleep", ds.requests, served, ds.followed, ds.cancelled, ds.fellBack,
           ds.pending ? 1u : 0u, fKbdWakes, fInputChanges, __atomic_load_n(&fDisplayMessages, __ATOMIC_ACQUIRE),
           in.displayEvents ? "events" : "polled", fEngine.tickMs(in));
  IOLockUnlock(gStatusLock);
}"""
    assert old_desc in cpp, 'Missing describe() block in Sm8750Policy.cpp'
    cpp = cpp.replace(old_desc, new_desc, 1)

    # 2h. Integrate DisplaySleepState check + deadline into run()
    old_run_end = """    publishView(v, in);
    describe(in, v);
    fLast = in;
    fHaveLast = true;
    tick = fEngine.tickMs(in);"""
    new_run_end = """    {
      Actions dispOut;
      const uint32_t served = __atomic_load_n(&gDisplaySleepServed, __ATOMIC_ACQUIRE);
      IOLockLock(fKeyLock);
      const bool fellBack = fDispState.check(in, now, served, dispOut);
      const uint32_t dispWait = fDispState.deadlineMs(now, served);
      const bool activeNow = fDispState.pending;
      IOLockUnlock(fKeyLock);
      if (!activeNow && fDispActivePublished) {
        fDispActivePublished = false;
        setProperty("sm8750-policy-display-sleep-active", false);
      }
      if (fellBack) {
        note("power key: display-off request not served in time (served %u): falling back to kIOPMSleepNow", served);
        perform(dispOut, in, true);
      }
      publishView(v, in);
      describe(in, v);
      fLast = in;
      fHaveLast = true;
      tick = fEngine.tickMs(in);
      if (dispWait && (!tick || dispWait < tick)) tick = dispWait;
    }"""
    assert old_run_end in cpp, 'Missing run() tail in Sm8750Policy.cpp'
    cpp = cpp.replace(old_run_end, new_run_end, 1)

    # 2i. Upgrade callPlatformFunction("sm8750-policy-power-key")
    old_cpf = """  if (functionName && functionName->isEqualTo("sm8750-policy-power-key")) {
    const Inputs in = gather(false);
    Actions out;
    const char *why = "";
    const uint32_t held = uint32_t(uintptr_t(param1));
    const Key k = fEngine.powerKey(in, held, out, &why);
    const uint32_t n = __atomic_add_fetch(&fKeys, 1u, __ATOMIC_ACQ_REL);
    if (logged(n))
      note("power key: short press (%u ms), display %s: %s%s", held, screenName(in.screen), why,
           k == Key::passThrough ? " (macOS's HID Power usage)" : "");
    perform(out, in, false);
    return k == Key::passThrough ? kIOReturnUnsupported : kIOReturnSuccess;
  }"""
    new_cpf = """  if (functionName && functionName->isEqualTo("sm8750-policy-power-key")) {
    const Inputs in = gather(false);
    Actions out;
    const char *why = "";
    const uint32_t held = uint32_t(uintptr_t(param1));
    const uint64_t now = nowMs();
    uint32_t reqSeq = 0;
    bool cancelledPending = false;
    IOLockLock(fKeyLock);
    const bool wasPending = fDispState.pending;
    const Key k = fEngine.powerKey(in, held, out, &why, wasPending);
    if (k == Key::wakeDisplay && wasPending) {
      cancelledPending = fDispState.cancel();
    } else if (k == Key::displayOff) {
      reqSeq = fDispState.request(now, in.displayChanges);
    }
    IOLockUnlock(fKeyLock);
    const uint32_t n = __atomic_add_fetch(&fKeys, 1u, __ATOMIC_ACQ_REL);
    if (logged(n))
      note("power key: short press (%u ms), display %s: %s%s", held, screenName(in.screen), why,
           k == Key::passThrough ? " (macOS's HID Power usage)" : "");
    if (cancelledPending) {
      fDispActivePublished = false;
      setProperty("sm8750-policy-display-sleep-active", false);
      kick(kDisplayReq);
    }
    if (k == Key::displayOff) {
      fDispActivePublished = true;
      setProperty("sm8750-policy-display-sleep-active", true);
      setProperty("sm8750-policy-display-sleep-requests", uint64_t(reqSeq), 32);
      messageClients(kIOMessageServicePropertyChange, const_cast<char *>("sm8750-policy-display-sleep-requests"));
      note("display sleep requested (%u): userland runs pmset displaysleepnow (fallback %u ms)", reqSeq, kDisplayFallbackMs);
      kick(kDisplayReq);
      return kIOReturnSuccess;
    }
    perform(out, in, false);
    return k == Key::passThrough ? kIOReturnUnsupported : kIOReturnSuccess;
  }"""
    assert old_cpf in cpp, 'Missing callPlatformFunction power-key block in Sm8750Policy.cpp'
    cpp = cpp.replace(old_cpf, new_cpf, 1)

    (dst_dir / 'Sm8750Policy.cpp').write_text(cpp)
    print(f'  [OK] Staged adapted Sm8750Policy in {dst_dir}')
    return dst_dir


def run_policy_host_tests(dst_dir):
    """Run upstream Sm8750Policy host tests + new display-off/rapid-cancel tests."""
    print('\n=== Running Sm8750Policy Host Unit Tests ===')
    ht = OUT / 'host-tests'
    ht.mkdir(parents=True, exist_ok=True)
    orig_test = (ONEPLUS / 'drivers/common/policy/Sm8750Policy/tests/policy_host.cpp').read_text()

    # Add displaySleep formatting to str() and add comprehensive powerKeyDisplayOffTest()
    old_case = '      case Kind::gpuCeiling:'
    new_case = '      case Kind::displaySleep: s += "displaySleep"; break;\n      case Kind::gpuCeiling:'
    assert old_case in orig_test
    test_src = orig_test.replace(old_case, new_case, 1)

    extra_test = """
static void powerKeyDisplayOffTest()
{
  Config c; c.act = true; c.powerKey = true;
  Engine e(c);
  Inputs in = base();
  in.sleepOn = true; in.screen = Screen::on; in.powerKeyAction = 1; in.displayChanges = 10;

  // 1. Short press while screen ON -> displaySleep (NOT kIOPMSleepNow)
  Actions a; const char *why = "";
  Key k = e.powerKey(in, 120, a, &why, false);
  CHECK(k == Key::displayOff);
  CHECK(str(a) == "displaySleep");

  // 2. Rapid second press while screen is STILL ON (displayPending=true) -> cancel + immediate userActive!
  DisplaySleepState ds;
  CHECK(ds.request(1000, 10) == 1);
  CHECK(ds.pending == true);
  a = Actions();
  k = e.powerKey(in, 110, a, &why, ds.pending);
  CHECK(k == Key::wakeDisplay);
  CHECK(str(a) == "user");
  CHECK(ds.cancel() == true);
  CHECK(ds.pending == false && ds.cancelled == 1);

  // 3. Normal flow: press off, daemon serves (served=2), screen goes off -> followed=1, fellBack=0
  CHECK(ds.request(2000, 10) == 2);
  a = Actions();
  CHECK(ds.check(in, 2500, 2, a) == false);   // served -> grace is 6000 ms
  CHECK(ds.deadlineMs(2500, 2) == 5500);
  in.screen = Screen::off; in.displayChanges = 11;
  CHECK(ds.check(in, 2600, 2, a) == false);
  CHECK(ds.pending == false && ds.followed == 1 && ds.fellBack == 0);
  // Press while screen OFF -> immediate wakeDisplay
  a = Actions();
  k = e.powerKey(in, 100, a, &why, ds.pending);
  CHECK(k == Key::wakeDisplay && str(a) == "user");

  // 4. Fallback flow: daemon dead (served still 2 < req 3), screen stays ON past 2000 ms -> kIOPMSleepNow
  in.screen = Screen::on; in.displayChanges = 12;
  CHECK(ds.request(5000, 12) == 3);
  a = Actions();
  CHECK(ds.check(in, 6999, 2, a) == false);
  CHECK(ds.deadlineMs(6999, 2) == 1);
  CHECK(ds.check(in, 7000, 2, a) == true);
  CHECK(ds.pending == false && ds.fellBack == 1);
  CHECK(str(a) == "root:kIOPMSleepNow");

  // 5. Runtime switch back to action=0 -> immediate kIOPMSleepNow
  in.powerKeyAction = 0; a = Actions();
  k = e.powerKey(in, 120, a, &why, false);
  CHECK(k == Key::sleep && str(a) == "root:kIOPMSleepNow");
}
"""
    anchor = 'int main()\n{'
    assert anchor in test_src
    test_src = test_src.replace(anchor, extra_test + '\n' + anchor + '\n  powerKeyDisplayOffTest();', 1)

    tfile = ht / 'policy_host_adapted.cpp'
    tfile.write_text(test_src)
    tbin = ht / 'policy_host_adapted'
    run([CLANGXX_HOST, '-std=c++20', '-Wall', '-Wextra', '-Werror',
         '-I', dst_dir, '-I', ONEPLUS / 'drivers/common/thermal/Sm8750Thermal',
         tfile, '-o', tbin])
    r = run([tbin])
    print('  [HOST TEST]', r.stdout.strip())


def compile_policy_kext(dst_dir):
    """Cross-compile Sm8750Policy.cpp + NativeKextGlue.cpp as arm64e macOS XNU kext objects."""
    print('\n=== Cross-compiling Sm8750Policy (arm64e-apple-macosx26.0) ===')
    # Reuse stage_headers() and common_kext_flags() from compile-piano-touch-backlight.py
    comp_mod = runpy.run_path(str(PORT / 'compile-piano-touch-backlight.py'))
    inc_hid, adp = comp_mod['stage_headers']()
    glue = ONEPLUS / 'drivers/common/kext/NativeKextGlue.cpp'
    objs_json = comp_mod['compile_kext'](
        'Sm8750Policy',
        [dst_dir / 'Sm8750Policy.cpp', glue],
        inc_hid, adp,
        extra_inc=[dst_dir, ONEPLUS / 'drivers/common/log', ONEPLUS / 'drivers/common/include'],
        extra_def=['SM8750_KEXT_NAME="Sm8750Policy"'],
    )
    r = run([
        sys.executable, PX / 'tooling/k27/check-kext-imports.py', objs_json, KERNEL,
        '--library-prefix', '_sm8750_thermal_state',
    ])
    print('  [IMPORTS] Sm8750Policy:', (r.stdout + r.stderr).strip())
    return objs_json


DAEMON_C = r"""// SPDX-License-Identifier: BSD-2-Clause-Patent
// piano-display-sleep: zero-polling event-driven root LaunchDaemon for Xiaomi Pad 8 Pro macOS.
// Watches Sm8750Policy's "sm8750-policy-display-sleep-requests" property via IOKit interest notification.
// When the user short-presses the power button (sm8750-policy-powerkey-action=1), runs
// `/usr/bin/pmset displaysleepnow` immediately (no kIOPMSleepNow, no 5s darkwakelinger, no 1.6s BT/Wi-Fi teardown,
// no 30s CoreRCPlugin timeout) and acknowledges via `machdep.sm8750_policy_display_sleep_served`.
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// Minimal verified macOS arm64 ABI declarations (matching erhai-thermald & sm8750-wifi-join imports).
typedef int32_t kern_return_t;
typedef uint32_t mach_port_t;
typedef uint32_t io_object_t;
typedef io_object_t io_service_t;
typedef io_object_t io_iterator_t;
typedef io_object_t io_registry_entry_t;
typedef uint32_t natural_t;
typedef int32_t pid_t;
typedef unsigned long CFTypeID;
typedef int64_t CFIndex;
typedef uint32_t CFStringEncoding;
typedef const void *CFTypeRef;
typedef const void *CFAllocatorRef;
typedef const void *CFStringRef;
typedef const void *CFDictionaryRef;
typedef const void *CFNumberRef;
typedef const void *CFBooleanRef;
typedef void *CFRunLoopRef;
typedef void *CFRunLoopSourceRef;
typedef struct IONotificationPort *IONotificationPortRef;
typedef void (*IOServiceMatchingCallback)(void *refcon, io_iterator_t iterator);
typedef void (*IOServiceInterestCallback)(void *refcon, io_service_t service, uint32_t messageType, void *messageArgument);

enum {
  kKERN_SUCCESS = 0,
  kIO_OBJECT_NULL = 0,
  kCFStringEncodingUTF8 = 0x08000100,
  kCFNumberSInt64Type = 4,
  kIOMessageServicePropertyChange = 0xe0000130u, // XNU IOKit/IOMessage.h: iokit_common_msg(0x130)
  kEINTR = 4,
  kSIGPIPE = 13,
};

extern char **environ;
extern void *__stderrp;
extern int *__error(void);
extern int fprintf(void *stream, const char *fmt, ...);
extern int fflush(void *stream);
extern void (*signal(int sig, void (*func)(int)))(int);
extern int posix_spawn(pid_t *pid, const char *path, const void *file_actions,
                       const void *attrp, char *const argv[], char *const envp[]);
extern pid_t waitpid(pid_t pid, int *stat_loc, int options);
extern int sysctlbyname(const char *name, void *oldp, size_t *oldlenp, void *newp, size_t newlen);

extern const CFAllocatorRef kCFAllocatorDefault;
extern const CFStringRef kCFRunLoopDefaultMode;
extern void CFRelease(CFTypeRef cf);
extern CFTypeID CFGetTypeID(CFTypeRef cf);
extern CFTypeID CFNumberGetTypeID(void);
extern bool CFNumberGetValue(CFNumberRef number, CFIndex theType, void *valuePtr);
extern CFTypeID CFBooleanGetTypeID(void);
extern bool CFBooleanGetValue(CFBooleanRef boolean);
extern CFStringRef CFStringCreateWithCString(CFAllocatorRef alloc, const char *cStr, CFStringEncoding encoding);
extern CFRunLoopRef CFRunLoopGetCurrent(void);
extern void CFRunLoopAddSource(CFRunLoopRef rl, CFRunLoopSourceRef source, CFStringRef mode);
extern void CFRunLoopRun(void);

extern const mach_port_t kIOMainPortDefault;
extern IONotificationPortRef IONotificationPortCreate(mach_port_t mainPort);
extern CFRunLoopSourceRef IONotificationPortGetRunLoopSource(IONotificationPortRef notify);
extern CFDictionaryRef IOServiceMatching(const char *name);
extern kern_return_t IOServiceAddMatchingNotification(IONotificationPortRef notifyPort, const char *notificationType,
                                                      CFDictionaryRef matching, IOServiceMatchingCallback callback,
                                                      void *refCon, io_iterator_t *notification);
extern kern_return_t IOServiceAddInterestNotification(IONotificationPortRef notifyPort, io_service_t service,
                                                      const char *interestType, IOServiceInterestCallback callback,
                                                      void *refCon, io_object_t *notification);
extern io_object_t IOIteratorNext(io_iterator_t iterator);
extern CFTypeRef IORegistryEntryCreateCFProperty(io_registry_entry_t entry, CFStringRef key,
                                                 CFAllocatorRef allocator, uint32_t options);
extern kern_return_t IOObjectRelease(io_object_t object);

static const char *const kFirstMatch = "IOServiceFirstMatch";
static const char *const kGeneralInterest = "IOGeneralInterest";
static const char *const kPropRequests = "sm8750-policy-display-sleep-requests";
static const char *const kPropActive = "sm8750-policy-display-sleep-active";
static const char *const kSysctlServed = "machdep.sm8750_policy_display_sleep_served";

static IONotificationPortRef gPort;
static io_service_t gPolicyService;
static io_object_t gInterest;
static bool gBaselined;
static uint32_t gHandled;

static int read_u32_prop(io_service_t svc, const char *key, uint32_t *out)
{
  if (svc == kIO_OBJECT_NULL) return -1;
  CFStringRef k = CFStringCreateWithCString(kCFAllocatorDefault, key, kCFStringEncodingUTF8);
  if (!k) return -1;
  CFTypeRef p = IORegistryEntryCreateCFProperty(svc, k, kCFAllocatorDefault, 0);
  CFRelease(k);
  if (!p) {
    *out = 0;
    return 0;
  }
  int rc = -1;
  CFTypeID tid = CFGetTypeID(p);
  if (tid == CFNumberGetTypeID()) {
    int64_t v = 0;
    if (CFNumberGetValue((CFNumberRef)p, kCFNumberSInt64Type, &v)) {
      *out = (uint32_t)v;
      rc = 0;
    }
  } else if (tid == CFBooleanGetTypeID()) {
    *out = CFBooleanGetValue((CFBooleanRef)p) ? 1u : 0u;
    rc = 0;
  }
  CFRelease(p);
  return rc;
}

static int spawn_wait(char *const argv[])
{
  pid_t pid = 0;
  int err = posix_spawn(&pid, argv[0], NULL, NULL, argv, environ);
  if (err != 0) return -err;
  int st = 0;
  while (waitpid(pid, &st, 0) < 0) {
    if (*__error() == kEINTR) continue;
    return -(*__error());
  }
  if ((st & 0x7f) == 0) return (st >> 8) & 0xff;
  return 128 + (st & 0x7f);
}

static int display_sleep_now(void)
{
  char *const argv1[] = {(char *)"/usr/bin/pmset", (char *)"displaysleepnow", NULL};
  int rc = spawn_wait(argv1);
  if (rc == 0) return 0;
  fprintf(__stderrp, "piano-display-sleep: pmset displaysleepnow rc=%d, trying console fallback\n", rc);
  fflush(__stderrp);
  char *const argv2[] = {
      (char *)"/bin/sh",
      (char *)"-c",
      (char *)"u=$(/usr/bin/stat -f %u /dev/console 2>/dev/null); [ -n \"$u\" ] && [ \"$u\" -gt 0 ] && exec /bin/launchctl asuser \"$u\" /usr/bin/pmset displaysleepnow",
      NULL,
  };
  return spawn_wait(argv2);
}

static void serve_requests(void)
{
  for (int round = 0; round < 4; ++round) {
    uint32_t seen = 0;
    if (read_u32_prop(gPolicyService, kPropRequests, &seen) != 0) return;
    if (!gBaselined) {
      gBaselined = true;
      gHandled = seen;
      return;
    }
    if (seen == gHandled) return;
    if (seen < gHandled) {
      fprintf(__stderrp, "piano-display-sleep: counter reset (%u -> %u), rebasing\n", gHandled, seen);
      fflush(__stderrp);
      gHandled = seen;
      return;
    }
    gHandled = seen;

    uint32_t active = 1;
    if (read_u32_prop(gPolicyService, kPropActive, &active) == 0 && active == 0) {
      int v = (int)seen;
      (void)sysctlbyname(kSysctlServed, NULL, NULL, &v, sizeof v);
      fprintf(__stderrp, "piano-display-sleep: req %u already cancelled before pmset; skipped\n", seen);
      fflush(__stderrp);
      continue;
    }

    int rc = display_sleep_now();
    if (rc == 0) {
      int v = (int)seen;
      int err = sysctlbyname(kSysctlServed, NULL, NULL, &v, sizeof v);
      fprintf(__stderrp, "piano-display-sleep: req %u served: pmset displaysleepnow ok (sysctl=%d)\n", seen, err);
    } else {
      fprintf(__stderrp, "piano-display-sleep: req %u FAILED (pmset rc=%d): kernel fallback handles it\n", seen, rc);
    }
    fflush(__stderrp);
  }
}

static void policy_message(void *refcon, io_service_t service, uint32_t type, void *arg)
{
  (void)refcon;
  (void)service;
  (void)arg;
  if (type == kIOMessageServicePropertyChange) serve_requests();
}

static void policy_appeared(void *refcon, io_iterator_t it)
{
  (void)refcon;
  io_service_t s;
  while ((s = IOIteratorNext(it)) != kIO_OBJECT_NULL) {
    if (gPolicyService != kIO_OBJECT_NULL) {
      IOObjectRelease(s);
      continue;
    }
    gPolicyService = s;
    kern_return_t kr = IOServiceAddInterestNotification(gPort, s, kGeneralInterest, policy_message, NULL, &gInterest);
    gBaselined = false;
    serve_requests();
    fprintf(__stderrp, "piano-display-sleep: watching Sm8750Policy (interest=%#x, baseline=%u)\n", kr, gHandled);
    fflush(__stderrp);
  }
}

int main(void)
{
  signal(kSIGPIPE, (void (*)(int))1);
  gPort = IONotificationPortCreate(kIOMainPortDefault);
  if (!gPort) {
    fprintf(__stderrp, "piano-display-sleep: IONotificationPortCreate failed\n");
    return 1;
  }
  CFRunLoopAddSource(CFRunLoopGetCurrent(), IONotificationPortGetRunLoopSource(gPort), kCFRunLoopDefaultMode);

  io_iterator_t it = kIO_OBJECT_NULL;
  kern_return_t kr = IOServiceAddMatchingNotification(gPort, kFirstMatch, IOServiceMatching("Sm8750Policy"),
                                                      policy_appeared, NULL, &it);
  if (kr != kKERN_SUCCESS) {
    fprintf(__stderrp, "piano-display-sleep: IOServiceAddMatchingNotification failed: %#x\n", kr);
    return 1;
  }
  policy_appeared(NULL, it);
  CFRunLoopRun();
  return 0;
}
"""

TBD_LIBSYSTEM = """--- !tapi-tbd
tbd-version:     4
targets:         [ arm64-macos ]
install-name:    '/usr/lib/libSystem.B.dylib'
current-version: 1356.0.0
exports:
  - targets:         [ arm64-macos ]
    symbols:         [ ___error, ___stack_chk_fail, ___stack_chk_guard, ___stderrp,
                       _environ, _fflush, _fprintf, _posix_spawn, _signal,
                       _sysctlbyname, _waitpid ]
...
"""

TBD_CF = """--- !tapi-tbd
tbd-version:     4
targets:         [ arm64-macos ]
install-name:    '/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation'
current-version: 4109.1.255
compatibility-version: 150.0.0
exports:
  - targets:         [ arm64-macos ]
    symbols:         [ _CFBooleanGetTypeID, _CFBooleanGetValue, _CFGetTypeID,
                       _CFNumberGetTypeID, _CFNumberGetValue, _CFRelease,
                       _CFRunLoopAddSource, _CFRunLoopGetCurrent, _CFRunLoopRun,
                       _CFStringCreateWithCString, _kCFAllocatorDefault,
                       _kCFRunLoopDefaultMode ]
...
"""

TBD_IOKIT = """--- !tapi-tbd
tbd-version:     4
targets:         [ arm64-macos ]
install-name:    '/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit'
current-version: 275.0.0
exports:
  - targets:         [ arm64-macos ]
    symbols:         [ _IOIteratorNext, _IONotificationPortCreate,
                       _IONotificationPortGetRunLoopSource, _IOObjectRelease,
                       _IORegistryEntryCreateCFProperty, _IOServiceAddInterestNotification,
                       _IOServiceAddMatchingNotification, _IOServiceMatching,
                       _kIOMainPortDefault ]
...
"""

DAEMON_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<!-- Event-driven root LaunchDaemon serving Sm8750Policy instant display-off power-key requests -->
<plist version="1.0">
<dict>
  <key>Label</key><string>org.erhai.piano-display-sleep</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/local/libexec/piano-display-sleep</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict>
</plist>
"""


def build_display_sleep_daemon():
    """Cross-compile & ad-hoc sign piano-display-sleep for arm64 macOS + verify trustcache CDHash."""
    print('\n=== Cross-compiling piano-display-sleep (arm64 macOS userland daemon) ===')
    USER_OUT.mkdir(parents=True, exist_ok=True)
    stubs = USER_OUT / 'stubs'
    stubs.mkdir(parents=True, exist_ok=True)
    tbd_sys = stubs / 'libSystem.B.tbd'
    tbd_cf = stubs / 'CoreFoundation.tbd'
    tbd_io = stubs / 'IOKit.tbd'
    tbd_sys.write_text(TBD_LIBSYSTEM)
    tbd_cf.write_text(TBD_CF)
    tbd_io.write_text(TBD_IOKIT)

    src = USER_OUT / 'piano-display-sleep.c'
    obj = USER_OUT / 'piano-display-sleep.o'
    bin_path = USER_OUT / 'piano-display-sleep'
    plist_path = USER_OUT / 'org.erhai.piano-display-sleep.plist'

    src.write_text(DAEMON_C)
    plist_path.write_text(DAEMON_PLIST)
    plist_path.chmod(0o644)

    clang_builtin_inc = '/usr/lib/llvm-21/lib/clang/21/include'
    run([
        CLANG_HOST, '-target', 'arm64-apple-macos14.0',
        '-nostdinc', '-isystem', clang_builtin_inc,
        '-fno-builtin', '-Wall', '-Wextra', '-Werror', '-O2', '-fno-stack-protector',
        '-c', src, '-o', obj,
    ])
    run([
        LD64, '-arch', 'arm64', '-platform_version', 'macos', '14.0', '26.1',
        '-adhoc_codesign', '-o', bin_path, obj,
        tbd_io, tbd_cf, tbd_sys,
    ])
    bin_path.chmod(0o755)

    # Verify thin arm64 Mach-O header + ad-hoc LC_CODE_SIGNATURE + dylibs + trustcache CDHash
    raw = bin_path.read_bytes()
    magic, cpu, sub, ft, ncmds, _, _, _ = struct.unpack_from('<8I', raw, 0)
    assert magic == 0xfeedfacf and cpu == 0x100000c and (sub & 0xff) == 0 and ft == 2, \
        f'Unexpected Mach-O header: magic={magic:#x} cpu={cpu:#x} sub={sub:#x} ft={ft}'
    trust_mod = runpy.run_path(str(ONEPLUS / 'tools/build-support/trustcache.py'))
    cdh = trust_mod['cdhash'](bin_path)
    assert len(cdh) == 20
    r_dy = run(['llvm-objdump', '--macho', '--dylibs-used', bin_path])
    print(r_dy.stdout.strip())
    print(f'  [OK] {bin_path.name}: {len(raw)} B (arm64 EXEC, sub={sub:#x}, ad-hoc signed, cdhash={cdh.hex()})')
    return bin_path, plist_path


def main():
    dst_dir = stage_adapted_policy()
    run_policy_host_tests(dst_dir)
    compile_policy_kext(dst_dir)
    build_display_sleep_daemon()
    print('\n=== Sm8750Policy + piano-display-sleep BUILD & VERIFICATION PASSED! ===')


if __name__ == '__main__':
    main()
