#!/usr/bin/env python3
"""Cross-compile v1.1.0 Sm8750Gpu (7 TUs: board/Sm8750Gpu.cpp, board/Sm8750GpuPublished.cpp,
and 5 TurnipMetal@39d81f48/kernel TUs) into *.piano.o with:
  1. Full v1.1.0 Metal 4, hardware Ray Tracing, Mesh Shaders, 8x8 SIMD matrix (MLX/PyTorch/llama.cpp),
     WebGPU, OpenGL/OpenCL, GPU nanosecond timestamps, page-by-page memory binding, fair sharing,
     video/animation/work DCVS clock policy, and hang recovery.
  2. AGXAccelerator.PerformanceStatistics ("Device Utilization %", "Renderer Utilization %",
     "Tiler Utilization %", "hardwareWaitTime") for Activity Monitor GPU History.
  3. IOGPUDeviceUserClient base class for AGXDeviceUserClient + per-ring per-connection busy-time
     accounting + "AppUsage" ([{accumulatedGPUTime, lastSubmittedTime}]) for Activity Monitor
     per-process "% GPU" and "GPU Time".
  4. sgx identity properties ("sgx" service name, AAPL,phandle, model "Qualcomm Adreno 830",
     gpu-core-count=12) in Sm8750GpuPublished.cpp.
  5. Compatibility stubs sm8750_a830_llcc_audit_wait / sm8750_a830_llcc_island4_run for PianoPower.

Never modifies upstream repos (~/unixnu-work/onepluspad-2pro-macos or TurnipMetal).
Verifies strict Mach-O header, symbol parity, PAC flags, AGXAccelerator sizeof == 0x88 and vtable
span parity, GpuDevice::started_ offset == 0x2a4, and IOGPUDeviceUserClient MetaClass + vtable
against stock v1.1.0 objects.
"""
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
ONEPLUS = WORK_ROOT / 'onepluspad-2pro-macos'
TURNIPMETAL = WORK_ROOT / 'TurnipMetal'
UX = WORK_ROOT / 'UniXNU'
PORT = WORK_ROOT / 'piano-port'
STOCK_DIR = PORT / 'work/prebuilt-kernel-v1.1.0/native-kexts/Sm8750Gpu'
BUILD_DIR = PORT / 'work/kext-build/Sm8750Gpu-v110'
SRC_DIR = BUILD_DIR / 'src'
ADP_INC = BUILD_DIR / 'adapter-inc'

XNU_TREE = UX / 'out/piano/macos-27.3-26C5035r/piano_macos/tree'
XNU_HDR = XNU_TREE / 'build/xnu/obj/EXPORT_HDRS'
FAKEROOT = XNU_TREE / '.cache/fakeroot'

CLANGXX_KEXT = '/opt/unixnu-linux/llvm/bin/clang++'
LLVM_NM = '/usr/bin/llvm-nm'
LLVM_OBJDUMP = '/usr/bin/llvm-objdump'

TUS = [
    ('Sm8750Gpu.cpp', 'Sm8750Gpu.piano.o', 'Sm8750Gpu.o'),
    ('Sm8750GpuPublished.cpp', 'Sm8750GpuPublished.piano.o', 'Sm8750GpuPublished.o'),
    ('GpuScheduler.cpp', 'GpuScheduler.piano.o', 'GpuScheduler.o'),
    ('GpuDevice.cpp', 'GpuDevice.piano.o', 'GpuDevice.o'),
    ('GpuResidency.cpp', 'GpuResidency.piano.o', 'GpuResidency.o'),
    ('GpuSurfaceCache.cpp', 'GpuSurfaceCache.piano.o', 'GpuSurfaceCache.o'),
    ('GpuUserClient.cpp', 'GpuUserClient.piano.o', 'GpuUserClient.o'),
]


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


def stage_adapter_headers():
    if ADP_INC.exists():
        shutil.rmtree(ADP_INC)
    (ADP_INC / 'IOKit/graphics').mkdir(parents=True)
    (ADP_INC / 'IOKit/graphics/IOAccelerator.h').write_text('''#ifndef _IOKIT_IOACCELERATOR_H
#define _IOKIT_IOACCELERATOR_H
#include <IOKit/IOService.h>
class IOAccelerator : public IOService {
    OSDeclareAbstractStructors(IOAccelerator)
};
#endif
''')
    os_base_src = PORT / 'work/kext-build/adapter-inc-audio/os/base.h'
    (ADP_INC / 'os').mkdir(parents=True)
    shutil.copyfile(os_base_src, ADP_INC / 'os/base.h')
    (ADP_INC / 'kext_prefix.h').write_text('''#pragma once
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct thread *thread_t;
extern int clear_wait(thread_t thread, int result);
#ifdef __cplusplus
}
#endif
''')


def replace_exact(txt, old, new, label):
    cnt = txt.count(old)
    assert cnt == 1, f'{label}: expected 1 match, got {cnt}'
    return txt.replace(old, new, 1)


def stage_patched_sources():
    if SRC_DIR.exists():
        shutil.rmtree(SRC_DIR)
    SRC_DIR.mkdir(parents=True)

    gpu_root = ONEPLUS / 'drivers/soc/gpu/Sm8750Gpu'
    board = gpu_root / 'board'
    core = TURNIPMETAL / 'kernel'

    # 1. GpuScheduler.h (ZERO member changes: GpuScheduler is embedded in prebuilt Adreno830Start.o!)
    txt = (core / 'GpuScheduler.h').read_text()
    txt = replace_exact(
        txt,
        'struct GpuConnection;',
        'struct GpuConnection;\nvoid GpuAccountBusy(GpuConnection *, uint64_t ns);',
        'GpuScheduler.h GpuAccountBusy',
    )
    (SRC_DIR / 'GpuScheduler.h').write_text(txt)

    # 2. GpuScheduler.cpp (per-ring gSliceSince protected by completion_ spinlock)
    txt = (core / 'GpuScheduler.cpp').read_text()
    txt = replace_exact(
        txt,
        'static bool passed(uint32_t fence,uint32_t seq) {return int32_t(fence-seq)>=0;}',
        'static bool passed(uint32_t fence,uint32_t seq) {return int32_t(fence-seq)>=0;}\n'
        'static uint64_t gSliceSince[GpuRings::Count] = {}; /* protected by GpuScheduler::completion_ */',
        'GpuScheduler.cpp gSliceSince decl',
    )
    txt = replace_exact(
        txt,
        '        if(!lane.running.first)lane.busy_since=GpuNow();',
        '        if(!lane.running.first) { lane.busy_since=GpuNow(); gSliceSince[on]=lane.busy_since; }',
        'GpuScheduler.cpp emit',
    )
    txt = replace_exact(
        txt,
        '    job->queue->run={job->seq,lanes_[ring].busy_since,GpuNow()};',
        '    const uint64_t now=GpuNow();\n'
        '    job->queue->run={job->seq,lanes_[ring].busy_since,now};\n'
        '    if(ring<GpuRings::Count) {\n'
        '        if(job->owner && !job->skipped && now>gSliceSince[ring]) {\n'
        '            GpuAccountBusy(job->owner, GpuAbsToNs(now-gSliceSince[ring]));\n'
        '        }\n'
        '        gSliceSince[ring]=now;\n'
        '    }',
        'GpuScheduler.cpp finish',
    )
    (SRC_DIR / 'GpuScheduler.cpp').write_text(txt)

    # 3. GpuDevice.h (append at VERY END of GpuConnection; NEVER touch GpuDevice layout!)
    txt = (core / 'GpuDevice.h').read_text()
    txt = replace_exact(
        txt,
        '    GpuConnection *next=nullptr;\n\n'
        '    bool revoked() const {return hangs>=MaxHangs && !render_server;}\n'
        '};',
        '    GpuConnection *next=nullptr;\n'
        '    uint64_t gpu_busy_ns=0;\n'
        '    uint64_t last_submit_abs=0;\n\n'
        '    bool revoked() const {return hangs>=MaxHangs && !render_server;}\n'
        '};',
        'GpuDevice.h GpuConnection fields',
    )
    (SRC_DIR / 'GpuDevice.h').write_text(txt)

    # 4. GpuDevice.cpp
    txt = (core / 'GpuDevice.cpp').read_text()
    txt = replace_exact(
        txt,
        '/* ---- connections */',
        'void GpuAccountBusy(GpuConnection *c, uint64_t ns)\n'
        '{\n'
        '    if(c && ns) __atomic_fetch_add(&c->gpu_busy_ns, ns, __ATOMIC_RELAXED);\n'
        '}\n\n'
        '/* ---- connections */',
        'GpuDevice.cpp GpuAccountBusy',
    )
    txt = replace_exact(
        txt,
        '    job->owner=c;++c->references;++c->unfinished;',
        '    job->owner=c;++c->references;++c->unfinished;\n'
        '    __atomic_store_n(&c->last_submit_abs, GpuNow(), __ATOMIC_RELAXED);',
        'GpuDevice.cpp appendLocked last_submit_abs',
    )
    (SRC_DIR / 'GpuDevice.cpp').write_text(txt)

    # 5. GpuResidency.cpp & GpuSurfaceCache.cpp (recompiled against patched GpuDevice.h)
    shutil.copyfile(core / 'GpuResidency.cpp', SRC_DIR / 'GpuResidency.cpp')
    shutil.copyfile(core / 'GpuSurfaceCache.cpp', SRC_DIR / 'GpuSurfaceCache.cpp')

    # 6. GpuUserClient.h
    txt = (core / 'GpuUserClient.h').read_text()
    txt = replace_exact(
        txt,
        'IOReturn GpuNewUserClient(IOService *provider,task_t,void *security,uint32_t type,OSDictionary *properties,IOUserClient **);',
        'IOReturn GpuNewUserClient(IOService *provider,task_t,void *security,uint32_t type,OSDictionary *properties,IOUserClient **);\n'
        'void GpuSyncAppUsage();',
        'GpuUserClient.h GpuSyncAppUsage',
    )
    (SRC_DIR / 'GpuUserClient.h').write_text(txt)

    # 7. GpuUserClient.cpp (IOGPUDeviceUserClient + AppUsage + GpuSyncAppUsage)
    txt = (core / 'GpuUserClient.cpp').read_text()
    txt = replace_exact(
        txt,
        '#include <IOKit/IOUserClient.h>',
        '#include <IOKit/IOUserClient.h>\n'
        '#include <IOKit/IOLocks.h>\n'
        '#include <libkern/c++/OSArray.h>\n'
        '#include <libkern/c++/OSDictionary.h>\n'
        '#include <libkern/c++/OSNumber.h>\n'
        '#include <kern/clock.h>',
        'GpuUserClient.cpp includes',
    )
    txt = replace_exact(
        txt,
        '/* The sandbox profiles of the system\'s programs let them open a class of this name. */\n'
        'class AGXDeviceUserClient final : public IOUserClient {\n'
        '    OSDeclareFinalStructors(AGXDeviceUserClient)\n'
        '    task_t task_=nullptr;\n'
        '    GpuConnection *connection_=nullptr;\n'
        '    IOMemoryMap *page_=nullptr;\n'
        '    uint32_t closed_=0;\n'
        '    IOReturn call(uint32_t method,const void *in,uint32_t in_bytes,void *out,uint32_t out_bytes);\n'
        'public:\n'
        '    IOReturn mount(task_t);\n'
        '    void close();\n'
        '    IOReturn clientClose() APPLE_KEXT_OVERRIDE;\n'
        '    void free() APPLE_KEXT_OVERRIDE;\n'
        '    IOReturn externalMethod(uint32_t selector,IOExternalMethodArguments *,IOExternalMethodDispatch *,OSObject *,void *) APPLE_KEXT_OVERRIDE;\n'
        '};\n'
        'OSDefineMetaClassAndFinalStructors(AGXDeviceUserClient,IOUserClient)',
        '/* SafeEjectGPU / Activity Monitor matches IOGPUDeviceUserClient for per-process GPU usage. */\n'
        'class IOGPUDeviceUserClient : public IOUserClient {\n'
        '    OSDeclareDefaultStructors(IOGPUDeviceUserClient)\n'
        '};\n'
        'OSDefineMetaClassAndStructors(IOGPUDeviceUserClient,IOUserClient)\n\n'
        'class AGXDeviceUserClient;\n'
        'namespace {\n'
        'IOLock *gClientListLock = nullptr;\n'
        'AGXDeviceUserClient *gClientList = nullptr;\n'
        '}\n\n'
        '/* The sandbox profiles of the system\'s programs let them open a class of this name. */\n'
        'class AGXDeviceUserClient final : public IOGPUDeviceUserClient {\n'
        '    OSDeclareFinalStructors(AGXDeviceUserClient)\n'
        '    task_t task_=nullptr;\n'
        '    IOMemoryMap *page_=nullptr;\n'
        '    uint32_t closed_=0;\n'
        '    uint64_t pub_busy_ns_=UINT64_MAX;\n'
        '    uint64_t pub_submit_abs_=UINT64_MAX;\n'
        '    IOReturn call(uint32_t method,const void *in,uint32_t in_bytes,void *out,uint32_t out_bytes);\n'
        'public:\n'
        '    GpuConnection *connection_=nullptr;\n'
        '    AGXDeviceUserClient *list_next_=nullptr;\n'
        '    bool in_list_=false;\n'
        '    void unlinkFromList();\n'
        '    void publishAppUsage(uint64_t busyNs, uint64_t lastAbs);\n'
        '    IOReturn mount(task_t);\n'
        '    void close();\n'
        '    IOReturn clientClose() APPLE_KEXT_OVERRIDE;\n'
        '    void free() APPLE_KEXT_OVERRIDE;\n'
        '    IOReturn externalMethod(uint32_t selector,IOExternalMethodArguments *,IOExternalMethodDispatch *,OSObject *,void *) APPLE_KEXT_OVERRIDE;\n'
        '};\n'
        'OSDefineMetaClassAndFinalStructors(AGXDeviceUserClient,IOGPUDeviceUserClient)\n\n'
        'void AGXDeviceUserClient::unlinkFromList()\n'
        '{\n'
        '    if(!gClientListLock) return;\n'
        '    IOLockLock(gClientListLock);\n'
        '    if(in_list_) {\n'
        '        AGXDeviceUserClient **at=&gClientList;\n'
        '        while(*at && *at!=this) at=&(*at)->list_next_;\n'
        '        if(*at==this) *at=list_next_;\n'
        '        list_next_=nullptr;\n'
        '        in_list_=false;\n'
        '    }\n'
        '    IOLockUnlock(gClientListLock);\n'
        '}\n\n'
        'void AGXDeviceUserClient::publishAppUsage(uint64_t busyNs, uint64_t lastAbs)\n'
        '{\n'
        '    if(busyNs==pub_busy_ns_ && lastAbs==pub_submit_abs_) return;\n'
        '    uint64_t lastNs=0;\n'
        '    if(lastAbs) absolutetime_to_nanoseconds(lastAbs, &lastNs);\n'
        '    OSDictionary *d=OSDictionary::withCapacity(2);\n'
        '    OSArray *arr=OSArray::withCapacity(1);\n'
        '    OSNumber *nBusy=OSNumber::withNumber(static_cast<unsigned long long>(busyNs), 64);\n'
        '    OSNumber *nLast=OSNumber::withNumber(static_cast<unsigned long long>(lastNs), 64);\n'
        '    if(d && arr && nBusy && nLast) {\n'
        '        d->setObject("accumulatedGPUTime", nBusy);\n'
        '        d->setObject("lastSubmittedTime", nLast);\n'
        '        arr->setObject(d);\n'
        '        setProperty("AppUsage", arr);\n'
        '        pub_busy_ns_=busyNs;\n'
        '        pub_submit_abs_=lastAbs;\n'
        '    }\n'
        '    OSSafeReleaseNULL(nLast);\n'
        '    OSSafeReleaseNULL(nBusy);\n'
        '    OSSafeReleaseNULL(arr);\n'
        '    OSSafeReleaseNULL(d);\n'
        '}',
        'GpuUserClient.cpp class defs',
    )
    txt = replace_exact(
        txt,
        '    return (page_=page->createMappingInTask(task,0,kIOMapAnywhere|kIOMapReadOnly))?kIOReturnSuccess:kIOReturnNoMemory;',
        '    page_=page->createMappingInTask(task,0,kIOMapAnywhere|kIOMapReadOnly);\n'
        '    if(!page_) return kIOReturnNoMemory;\n'
        '    publishAppUsage(0, 0);\n'
        '    if(gClientListLock) {\n'
        '        IOLockLock(gClientListLock);\n'
        '        if(!in_list_) { list_next_=gClientList; gClientList=this; in_list_=true; }\n'
        '        IOLockUnlock(gClientListLock);\n'
        '    }\n'
        '    return kIOReturnSuccess;',
        'GpuUserClient.cpp mount',
    )
    txt = replace_exact(
        txt,
        '    if(connection_)gDevice->close(connection_);',
        '    unlinkFromList();\n'
        '    if(connection_)gDevice->close(connection_);',
        'GpuUserClient.cpp close',
    )
    txt = replace_exact(
        txt,
        '    if(connection_)gDevice->forget(connection_);\n'
        '    OSSafeReleaseNULL(page_);\n'
        '    IOUserClient::free();',
        '    unlinkFromList();\n'
        '    if(connection_)gDevice->forget(connection_);\n'
        '    OSSafeReleaseNULL(page_);\n'
        '    IOGPUDeviceUserClient::free();',
        'GpuUserClient.cpp free',
    )
    txt = replace_exact(
        txt,
        'IOReturn GpuStart(GpuDevice *device,IOService *service,GpuDeviceConfig config)\n{',
        'void GpuSyncAppUsage()\n'
        '{\n'
        '    if(!gClientListLock) return;\n'
        '    struct Snap { AGXDeviceUserClient *client; uint64_t busyNs; uint64_t lastAbs; };\n'
        '    Snap snaps[128];\n'
        '    unsigned count=0;\n'
        '    IOLockLock(gClientListLock);\n'
        '    for(AGXDeviceUserClient *c=gClientList; c && count<128; c=c->list_next_) {\n'
        '        uint64_t busyNs=0, lastAbs=0;\n'
        '        if(c->connection_) {\n'
        '            busyNs=__atomic_load_n(&c->connection_->gpu_busy_ns, __ATOMIC_RELAXED);\n'
        '            lastAbs=__atomic_load_n(&c->connection_->last_submit_abs, __ATOMIC_RELAXED);\n'
        '        }\n'
        '        c->retain();\n'
        '        snaps[count++]={c, busyNs, lastAbs};\n'
        '    }\n'
        '    IOLockUnlock(gClientListLock);\n'
        '    for(unsigned i=0; i<count; ++i) {\n'
        '        snaps[i].client->publishAppUsage(snaps[i].busyNs, snaps[i].lastAbs);\n'
        '        snaps[i].client->release();\n'
        '    }\n'
        '}\n\n'
        'IOReturn GpuStart(GpuDevice *device,IOService *service,GpuDeviceConfig config)\n{\n'
        '    if(!gClientListLock) gClientListLock=IOLockAlloc();',
        'GpuUserClient.cpp GpuSyncAppUsage',
    )
    (SRC_DIR / 'GpuUserClient.cpp').write_text(txt)

    # 8. board/Sm8750GpuPublished.cpp (sgx identity for System Information Graphics/Displays)
    txt = (board / 'Sm8750GpuPublished.cpp').read_text()
    txt = replace_exact(
        txt,
        '#include <libkern/c++/OSData.h>',
        '#include <libkern/c++/OSData.h>\n#include <libkern/c++/OSNumber.h>',
        'Sm8750GpuPublished.cpp OSNumber include',
    )
    txt = replace_exact(
        txt,
        '    service->setName("NativeAdrenoGpu");',
        '    service->setName("sgx");',
        'Sm8750GpuPublished.cpp service name sgx',
    )
    txt = replace_exact(
        txt,
        '    setBytes(service,"device_type","sgx",sizeof "sgx");',
        '    setBytes(service,"device_type","sgx",sizeof "sgx");\n'
        '    const uint32_t sgxPhandle = 0x00008301u;\n'
        '    static const char sgxModel[] = "Qualcomm Adreno 830";\n'
        '    setBytes(service,"AAPL,phandle",&sgxPhandle,sizeof sgxPhandle);\n'
        '    setBytes(service,"model",sgxModel,sizeof sgxModel);\n'
        '    if (OSNumber *cores = OSNumber::withNumber(12ull, 32)) {\n'
        '        service->setProperty("gpu-core-count", cores);\n'
        '        cores->release();\n'
        '    }',
        'Sm8750GpuPublished.cpp sgx identity properties',
    )
    (SRC_DIR / 'Sm8750GpuPublished.cpp').write_text(txt)

    # 9. board/Sm8750Gpu.cpp (PerformanceStatistics + GpuSyncAppUsage() + PianoPower LLCC stubs)
    txt = (board / 'Sm8750Gpu.cpp').read_text()
    anchor1 = '// The logger\'s wait between passes: woken by a push (ringPush) or at the next once-a-second look (deadline).'
    inject1 = '''IOService *gAccelerator = nullptr;
constexpr unsigned kPerfRing = 5;
struct PerfSample { uint64_t abs; uint64_t busyNs; };
PerfSample gPerfRing[kPerfRing] = {};
unsigned gPerfCount = 0;
unsigned gPerfHead = 0;
uint32_t gPerfLastPct = 0xffffffffu;

void publishPerfStats(uint64_t nowAbs, bool forceZero = false)
{
  IOService *accel = __atomic_load_n(&gAccelerator, __ATOMIC_ACQUIRE);
  if (!accel) return;
  uint32_t pct = 0;
  uint64_t busyNs = 0;
  if (!forceZero) {
    A830DcvsBusy v{};
    if (!adreno830_dcvs_busy(&v)) return;
    busyNs = v.busyNs;
    uint64_t dBusy1s = 0;
    uint32_t pct1s = 0;
    uint32_t pctWin = 0;
    if (gPerfCount > 0) {
      const PerfSample &prev = gPerfRing[(gPerfHead + kPerfRing - 1) % kPerfRing];
      if (nowAbs > prev.abs) {
        uint64_t dt1s = 0;
        absolutetime_to_nanoseconds(nowAbs - prev.abs, &dt1s);
        dBusy1s = busyNs >= prev.busyNs ? (busyNs - prev.busyNs) : 0;
        if (dt1s > 0) {
          const uint64_t raw1 = (dBusy1s * 100ull + dt1s / 2ull) / dt1s;
          pct1s = raw1 > 100ull ? 100u : uint32_t(raw1);
        }
      }
      const unsigned oldestIdx = gPerfCount < kPerfRing ? 0u : gPerfHead;
      const PerfSample &oldest = gPerfRing[oldestIdx];
      if (nowAbs > oldest.abs) {
        uint64_t dtWinNs = 0;
        absolutetime_to_nanoseconds(nowAbs - oldest.abs, &dtWinNs);
        const uint64_t dBusyWin = busyNs >= oldest.busyNs ? (busyNs - oldest.busyNs) : 0;
        if (dtWinNs > 0) {
          const uint64_t rawW = (dBusyWin * 100ull + dtWinNs / 2ull) / dtWinNs;
          pctWin = rawW > 100ull ? 100u : uint32_t(rawW);
        }
      }
    }
    gPerfRing[gPerfHead] = {nowAbs, busyNs};
    gPerfHead = (gPerfHead + 1) % kPerfRing;
    if (gPerfCount < kPerfRing) gPerfCount++;
    pct = pct1s > pctWin ? pct1s : pctWin;
    if (pct == 0 && dBusy1s > 0) pct = 1u;
  }
  if (!forceZero && pct == gPerfLastPct && pct == 0) return;
  OSDictionary *stats = OSDictionary::withCapacity(4);
  if (!stats) return;
  auto setNum = [&](const char *key, uint64_t val, unsigned bits) {
    if (OSNumber *n = OSNumber::withNumber(static_cast<unsigned long long>(val), bits)) {
      stats->setObject(key, n);
      n->release();
    }
  };
  setNum("Device Utilization %", pct, 32);
  setNum("Renderer Utilization %", pct, 32);
  setNum("Tiler Utilization %", pct, 32);
  setNum("hardwareWaitTime", busyNs, 64);
  accel->setProperty("PerformanceStatistics", stats);
  stats->release();
  gPerfLastPct = pct;
}

'''
    txt = replace_exact(txt, anchor1, inject1 + anchor1, 'Sm8750Gpu.cpp publishPerfStats')
    txt = replace_exact(
        txt,
        '      canaryCheck();\n      flushHeldRows();',
        '      canaryCheck();\n      flushHeldRows();\n      publishPerfStats(now);\n      GpuSyncAppUsage();',
        'Sm8750Gpu.cpp logger tick',
    )
    txt = replace_exact(
        txt,
        'bool AGXAccelerator::start(IOService *provider)\n{\n  if (!IOAccelerator::start(provider)) return false;\n  registerService();',
        'bool AGXAccelerator::start(IOService *provider)\n{\n  if (!IOAccelerator::start(provider)) return false;\n  retain();\n  __atomic_store_n(&gAccelerator, this, __ATOMIC_RELEASE);\n  publishPerfStats(mach_absolute_time(), true);\n  registerService();',
        'Sm8750Gpu.cpp AGXAccelerator::start',
    )
    txt += (
        '\n// Compatibility stubs for PianoPower (unused diagnostic paths removed upstream in v0.16.0)\n'
        'extern "C" void sm8750_a830_llcc_audit_wait(bool) {}\n'
        'extern "C" void sm8750_a830_llcc_island4_run(bool) {}\n'
    )
    (SRC_DIR / 'Sm8750Gpu.cpp').write_text(txt)
    print(f'Staged 7 patched v1.1.0 Sm8750Gpu TUs + 3 headers in {SRC_DIR}')


def compile_tu(src_name, out_name):
    gpu_root = ONEPLUS / 'drivers/soc/gpu/Sm8750Gpu'
    inc_dirs = [
        SRC_DIR,   # FIRST so all 7 TUs see patched headers!
        ADP_INC,
        TURNIPMETAL,
        TURNIPMETAL / 'kernel',
        TURNIPMETAL / 'kernel/ArmSmmu4K',
        gpu_root,
        gpu_root / 'adreno830',
        gpu_root / 'adreno830/platform/sm8750',
        gpu_root / 'kits/AdrenoPM4',
        gpu_root / 'board',
        ONEPLUS / 'drivers/board/erhai/gpu',
        ONEPLUS / 'drivers/soc/gpu',
        ONEPLUS / 'drivers/soc/frametrace',
        ONEPLUS / 'drivers/common/include',
        ONEPLUS / 'drivers/common/log',
        ONEPLUS / 'drivers/common/irq',
        ONEPLUS / 'drivers/common/smmu',
        ONEPLUS / 'drivers/common/scm',
        ONEPLUS / 'drivers/common/mdt',
        ONEPLUS / 'drivers/common/fat',
        ONEPLUS / 'drivers/common/rpmh',
        ONEPLUS / 'drivers/common/hid',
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
    out_obj = BUILD_DIR / out_name
    flags = [
        CLANGXX_KEXT,
        '-target', 'arm64e-apple-macosx26.0',
        '-DXNU_TARGET_OS_OSX=1',
        '-fptrauth-function-pointer-type-discrimination',
        '-mllvm', '-disable-atexit-based-global-dtor-lowering',
        '-D__ARM_ARCH_8_2__=1', '-D__ARM_ARCH_8_3__=1', '-D__ARM_ARCH_8_4__=1', '-D__ARM_ARCH_8_5__=1',
        '-c', '-O2', '-mkernel', '-nostdinc', '-fno-builtin', '-fno-common',
        '-fstrict-aliasing', '-fsigned-char',
        '-DAPPLE', '-DNeXT', '-DKERNEL', '-DKERNEL_PRIVATE', '-DPRIVATE',
        '-DDRIVER_PRIVATE', '-D__APPLE_API_PRIVATE', '-D__APPLE_API_UNSTABLE',
        '-D__APPLE_API_EVOLVING', '-D__APPLE_API_OBSOLETE',
        '-Darm64', '-DARM64', '-D__ARM64__', '-DLP64', '-DPAGE_SIZE_FIXED',
        '-DVM_KERNEL_LINK_ADDRESS=0xfffffe0007004000ULL',
        '-DCONFIG_MACF=1', '-DCONFIG_DTRACE=0', '-DDEVELOPMENT=1', '-DDEBUG=0',
        '-D__MAC_OS_X_VERSION_MIN_REQUIRED=150000',
        '-DSM8750_KEXT_NAME="Gpu"',
        '-std=gnu++20', '-fapple-kext', '-fno-exceptions', '-fno-rtti',
        '-fsized-deallocation', '-fno-use-cxa-atexit', '-D__STDC_LIMIT_MACROS',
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
        '-include', str(ADP_INC / 'kext_prefix.h'),
        str(SRC_DIR / src_name), '-o', str(out_obj),
    ]
    run(flags)
    print(f'Compiled {out_name} ({out_obj.stat().st_size} B)')
    return out_obj


def nm_syms(path, flag):
    out = run([LLVM_NM, '-g', flag, str(path)]).stdout
    return {line.strip().split()[-1] for line in out.splitlines() if line.strip()}


def verify_obj(out_obj, stock_obj):
    h_new = struct.unpack('<4I', out_obj.read_bytes()[:16])
    h_old = struct.unpack('<4I', stock_obj.read_bytes()[:16])
    assert h_new == h_old, f'{out_obj.name}: Mach-O header mismatch: new={h_new} old={h_old}'

    def_old = nm_syms(stock_obj, '--defined-only')
    def_new = nm_syms(out_obj, '--defined-only')
    missing_def = sorted(def_old - def_new)
    extra_def = sorted(def_new - def_old)
    print(f'  [{out_obj.name}] defined: stock={len(def_old)} new={len(def_new)} missing={missing_def} extra={extra_def[:10]}')
    assert not missing_def, f'{out_obj.name}: missing defined symbols: {missing_def}'

    und_old = nm_syms(stock_obj, '-u')
    und_new = nm_syms(out_obj, '-u')
    extra_und = sorted(und_new - und_old)
    if extra_und:
        print(f'  [{out_obj.name}] extra undef: {extra_und}')

    dis_new = run([LLVM_OBJDUMP, '-d', str(out_obj)]).stdout
    assert 'pacibsp' in dis_new and ('autibsp' in dis_new or 'retab' in dis_new), f'{out_obj.name}: Missing PAC instructions!'

    if out_obj.name == 'Sm8750Gpu.piano.o':
        m = dis_new.find('<__ZN14AGXAccelerator9MetaClassC1Ev>:')
        assert m >= 0, 'Missing AGXAccelerator::MetaClassC1Ev'
        chunk = dis_new[m:m + 600]
        assert '#0x88' in chunk, f'AGXAccelerator sizeof is not 0x88!\n{chunk}'
        assert '_sm8750_a830_llcc_audit_wait' in def_new and '_sm8750_a830_llcc_island4_run' in def_new

        def vtable_span(obj):
            out = run([LLVM_NM, '-n', str(obj)]).stdout.splitlines()
            parsed = [(int(l.split()[0], 16), l.split()[2]) for l in out if len(l.split()) == 3 and l.split()[0] != 'U']
            for i, (addr, sym) in enumerate(parsed):
                if sym == '__ZTV14AGXAccelerator':
                    return parsed[i + 1][0] - addr
            raise RuntimeError(f'__ZTV14AGXAccelerator not found in {obj}')

        vt_old = vtable_span(stock_obj)
        vt_new = vtable_span(out_obj)
        print(f'  [{out_obj.name}] __ZTV14AGXAccelerator span: stock={vt_old:#x} new={vt_new:#x}')
        assert vt_old == vt_new, f'vtable span mismatch: {vt_old:#x} != {vt_new:#x}'

    if out_obj.name == 'GpuDevice.piano.o':
        m = dis_new.find('<__ZN9GpuDevice4haltEb>:')
        assert m >= 0, 'Missing GpuDevice::haltEb'
        chunk = dis_new[m:m + 220]
        assert '#0x2a4' in chunk, f'GpuDevice::started_ offset shifted from v1.1.0 stock 0x2a4!\n{chunk}'
        print(f'  [{out_obj.name}] GpuDevice::started_ offset == 0x2a4 VERIFIED (matches v1.1.0 stock Adreno830Start.o)')

    if out_obj.name == 'GpuUserClient.piano.o':
        assert '__ZN21IOGPUDeviceUserClient9metaClassE' in def_new, 'Missing IOGPUDeviceUserClient::metaClass!'
        assert '__ZTV21IOGPUDeviceUserClient' in def_new, 'Missing IOGPUDeviceUserClient vtable!'
        print(f'  [{out_obj.name}] IOGPUDeviceUserClient MetaClass + vtable VERIFIED')


def main():
    stage_adapter_headers()
    stage_patched_sources()
    for src_name, out_name, stock_name in TUS:
        out_obj = compile_tu(src_name, out_name)
        verify_obj(out_obj, STOCK_DIR / stock_name)
    print('ALL 7 v1.1.0 Sm8750Gpu OBJECTS COMPILED & ABI PARITY CHECK PASSED!')


if __name__ == '__main__':
    main()
