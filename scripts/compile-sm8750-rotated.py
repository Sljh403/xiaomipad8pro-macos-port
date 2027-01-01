#!/usr/bin/env python3
"""Cross-compile custom sm8750-rotated (arm64 macOS) with 120 Hz CoreAnimation rotation transition.

Uses upstream unmodified policy C sources:
  - Sm8750Rotate/AutoRotate.c
  - Sm8750Sensors/SensorsPolicy.c
  - Sm8750Sensors/SensorsOrient.c
  - Sm8750Sensors/SensorsFixed.c
And compiles pure-C sm8750-rotated.c (zero ObjC blocks, zero external SDK .tbd dependency)
linking against minimal arm64 macOS .tbd stubs for Foundation-free CoreFoundation + CoreGraphics
+ IOKit + libobjc.A.dylib + libSystem.B.dylib, with lazy dlopen() of AppKit & QuartzCore ONLY
in Aqua GUI sessions when sm8750-rotate-anim=1 (default).

Never modifies upstream repos (~/unixnu-work/onepluspad-2pro-macos or UniXNU-xiaomipad8pro).
"""
import os
import subprocess
import sys
from pathlib import Path

WORK_ROOT = Path(os.environ.get('UNIXNU_WORK_ROOT', Path.home() / 'unixnu-work'))
ONEPLUS = WORK_ROOT / 'onepluspad-2pro-macos'
PORT = WORK_ROOT / 'piano-port'
SENSORS = ONEPLUS / 'drivers/soc/sensors'
AUTO_DIR = SENSORS / 'Sm8750Rotate'
POLICY_DIR = SENSORS / 'Sm8750Sensors'
COMMON_INC = ONEPLUS / 'drivers/common/include'

USER_OUT = PORT / 'work/userland-build'
BUILD_DIR = USER_OUT / 'rotate-build'
STUBS_DIR = USER_OUT / 'stubs-rotate'

CLANG = '/usr/bin/clang-21'
LD64 = '/usr/bin/ld64.lld'
OTOOL = '/opt/unixnu-linux/CommandLineTools/usr/bin/otool'
NM = '/opt/unixnu-linux/CommandLineTools/usr/bin/nm'
CLANG_BUILTIN_INC = '/usr/lib/llvm-21/lib/clang/21/include'

SM8750_ROTATED_C = r'''// SPDX-License-Identifier: BSD-2-Clause-Patent
// sm8750-rotated: automatic display rotation agent for Xiaomi Pad 8 Pro native macOS
// with smooth 120 Hz CoreAnimation screen rotation transition animation.
//
// Pure-C implementation using objc_msgSend + minimal macOS ABI declarations so it
// cross-compiles cleanly on Linux against arm64 macOS .tbd stubs without Apple SDK headers.
// Preserves 100% of upstream sm8750-rotated.m policy, CLI flags, boot-args, MonitorPanel
// runtime encoding checks, ErhaiStatus prefs notification, and IOKit driver bridges.
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "AutoRotate.h"
#include "TouchRotation.h"

// ----------------------------------------------------------------------------- minimal macOS ABI declarations
typedef int32_t kern_return_t;
typedef uint32_t mach_port_t;
typedef uint32_t io_object_t;
typedef io_object_t io_service_t;
typedef io_object_t io_iterator_t;
typedef io_object_t io_registry_entry_t;
typedef uint32_t natural_t;
typedef uint32_t CGDirectDisplayID;
typedef int32_t CGDisplayChangeSummaryFlags;
typedef uint32_t CGError;
typedef double CGFloat;
typedef int64_t CFIndex;
typedef unsigned long CFTypeID;
typedef uint32_t CFStringEncoding;
typedef uint32_t CFNumberType;
typedef const void *CFTypeRef;
typedef const void *CFAllocatorRef;
typedef const void *CFStringRef;
typedef const void *CFDictionaryRef;
typedef const void *CFNumberRef;
typedef const void *CFBooleanRef;
typedef struct __CFRunLoop *CFRunLoopRef;
typedef struct __CFRunLoopSource *CFRunLoopSourceRef;
typedef struct __CFRunLoopTimer *CFRunLoopTimerRef;
typedef struct IONotificationPort *IONotificationPortRef;
typedef struct __CGColorSpace *CGColorSpaceRef;
typedef struct __CGDataProvider *CGDataProviderRef;
typedef struct __CGImage *CGImageRef;
typedef void *id;
typedef void *Class;
typedef void *SEL;
typedef void *Method;
typedef struct dispatch_object_s *dispatch_object_t;
typedef dispatch_object_t dispatch_queue_t;
typedef dispatch_object_t dispatch_source_t;
typedef const void *dispatch_source_type_t;
typedef long ssize_t;

typedef struct { CGFloat x, y; } CGPoint;
typedef struct { CGFloat width, height; } CGSize;
typedef struct { CGPoint origin; CGSize size; } CGRect;

typedef struct {
    CFIndex version;
    void *info;
    const void *(*retain)(const void *info);
    void (*release)(const void *info);
    CFStringRef (*copyDescription)(const void *info);
} CFRunLoopTimerContext;

typedef void (*CFRunLoopTimerCallBack)(CFRunLoopTimerRef timer, void *info);
typedef void (*IOServiceMatchingCallback)(void *refcon, io_iterator_t iterator);
typedef void (*IOServiceInterestCallback)(void *refcon, io_service_t service, uint32_t messageType, void *messageArgument);
typedef void (*CGDisplayReconfigurationCallBack)(CGDirectDisplayID display, CGDisplayChangeSummaryFlags flags, void *userInfo);
typedef void (*CGDataProviderReleaseDataCallback)(void *info, const void *data, size_t size);
typedef void (*dispatch_function_t)(void *);

// Constants (verified macOS 14-27.3 arm64 ABI values)
#define kKERN_SUCCESS 0
#define kCFStringEncodingUTF8 0x08000100u
#define kCFNumberIntType 9
#define kCFNumberLongType 10
#define kIOFirstMatchNotification "IOServiceFirstMatch"
#define kIOGeneralInterest "IOGeneralInterest"
#define kIOMessageServiceIsTerminated 0xe0000010u
#define kIOMessageServicePropertyChange 0xe0000110u
#define kRTLD_LAZY 1
#define kSIGHUP 1
#define kSIG_IGN ((void (*)(int))1)
#define kCLOCK_UPTIME_RAW 8
#define kLOG_PID 0x01
#define kLOG_DAEMON (3 << 3)
#define kLOG_NOTICE 5
#define kNOTIFY_STATUS_OK 0
#define kCGImageAlphaNoneSkipFirst 6u
#define kCGBitmapByteOrder32Little (2u << 12)
#define kCGColorRenderingIntentDefault 0
#define kCFRunLoopRunTimedOut 3

// libSystem.B.dylib
extern void *__stderrp;
extern void *__stdoutp;
extern int fprintf(void *stream, const char *fmt, ...);
extern int printf(const char *fmt, ...);
extern int puts(const char *s);
extern int snprintf(char *buf, size_t size, const char *fmt, ...);
extern int vsnprintf(char *buf, size_t size, const char *fmt, va_list ap);
extern int strcmp(const char *a, const char *b);
extern int strncmp(const char *a, const char *b, size_t n);
extern size_t strlen(const char *s);
extern void *memcpy(void *dst, const void *src, size_t n);
extern void *malloc(size_t size);
extern void free(void *ptr);
extern int atoi(const char *s);
extern long strtol(const char *s, char **endptr, int base);
extern unsigned long strtoul(const char *s, char **endptr, int base);
extern int sysctlbyname(const char *name, void *oldp, size_t *oldlenp, void *newp, size_t newlen);
extern uint64_t clock_gettime_nsec_np(int clock_id);
extern void *dlopen(const char *path, int mode);
extern char *dlerror(void);
extern void (*signal(int sig, void (*func)(int)))(int);
extern void openlog(const char *ident, int logopt, int facility);
extern void syslog(int priority, const char *fmt, ...);
extern int notify_register_file_descriptor(const char *name, int *notify_fd, int flags, int *out_token);
extern int notify_cancel(int token);
extern ssize_t read(int fd, void *buf, size_t nbyte);
extern double sin(double x);
extern double cos(double x);
extern char _dispatch_main_q;
extern const char _dispatch_source_type_signal;
extern const char _dispatch_source_type_read;
extern dispatch_source_t dispatch_source_create(dispatch_source_type_t type, uintptr_t handle, unsigned long mask, dispatch_queue_t queue);
extern void dispatch_source_set_event_handler_f(dispatch_source_t source, dispatch_function_t handler);
extern void dispatch_resume(dispatch_object_t object);

// libobjc.A.dylib
extern Class objc_getClass(const char *name);
extern Class object_getClass(id obj);
extern SEL sel_registerName(const char *name);
extern Method class_getClassMethod(Class cls, SEL name);
extern Method class_getInstanceMethod(Class cls, SEL name);
extern const char *method_getTypeEncoding(Method m);
extern void objc_msgSend(void);
extern void *objc_autoreleasePoolPush(void);
extern void objc_autoreleasePoolPop(void *pool);
extern id objc_retain(id obj);
extern void objc_release(id obj);

// CoreFoundation
extern const CFAllocatorRef kCFAllocatorDefault;
extern const CFStringRef kCFRunLoopDefaultMode;
extern double CFAbsoluteTimeGetCurrent(void);
extern CFTypeID CFGetTypeID(CFTypeRef cf);
extern CFTypeID CFBooleanGetTypeID(void);
extern bool CFBooleanGetValue(CFBooleanRef boolean);
extern CFTypeID CFNumberGetTypeID(void);
extern CFNumberRef CFNumberCreate(CFAllocatorRef allocator, CFNumberType theType, const void *valuePtr);
extern bool CFNumberGetValue(CFNumberRef number, CFNumberType theType, void *valuePtr);
extern CFTypeID CFStringGetTypeID(void);
extern CFStringRef CFStringCreateWithCString(CFAllocatorRef alloc, const char *cStr, CFStringEncoding encoding);
extern bool CFStringGetCString(CFStringRef theString, char *buffer, CFIndex bufferSize, CFStringEncoding encoding);
extern const void *CFDictionaryGetValue(CFDictionaryRef theDict, const void *key);
extern bool CFPreferencesAppSynchronize(CFStringRef applicationID);
extern bool CFPreferencesGetAppBooleanValue(CFStringRef key, CFStringRef applicationID, bool *keyExistsAndHasValidFormat);
extern CFIndex CFPreferencesGetAppIntegerValue(CFStringRef key, CFStringRef applicationID, bool *keyExistsAndHasValidFormat);
extern void CFRelease(CFTypeRef cf);
extern CFRunLoopRef CFRunLoopGetMain(void);
extern void CFRunLoopAddSource(CFRunLoopRef rl, CFRunLoopSourceRef source, CFStringRef mode);
extern void CFRunLoopAddTimer(CFRunLoopRef rl, CFRunLoopTimerRef timer, CFStringRef mode);
extern void CFRunLoopRun(void);
extern int32_t CFRunLoopRunInMode(CFStringRef mode, double seconds, bool returnAfterSourceHandled);
extern CFRunLoopTimerRef CFRunLoopTimerCreate(CFAllocatorRef allocator, double fireDate, double interval, unsigned long flags,
                                              CFIndex order, CFRunLoopTimerCallBack callout, CFRunLoopTimerContext *context);
extern void CFRunLoopTimerSetNextFireDate(CFRunLoopTimerRef timer, double fireDate);

// CoreGraphics
extern const CFStringRef kCGColorSpaceSRGB;
extern CGRect CGDisplayBounds(CGDirectDisplayID display);
extern bool CGDisplayIsAsleep(CGDirectDisplayID display);
extern bool CGDisplayIsBuiltin(CGDirectDisplayID display);
extern uint32_t CGDisplayModelNumber(CGDirectDisplayID display);
extern uint32_t CGDisplayVendorNumber(CGDirectDisplayID display);
extern double CGDisplayRotation(CGDirectDisplayID display);
extern CGError CGDisplayRegisterReconfigurationCallback(CGDisplayReconfigurationCallBack callback, void *userInfo);
extern CGError CGGetOnlineDisplayList(uint32_t maxDisplays, CGDirectDisplayID *onlineDisplays, uint32_t *displayCount);
extern CGDirectDisplayID CGMainDisplayID(void);
extern CFDictionaryRef CGSessionCopyCurrentDictionary(void);
extern CGColorSpaceRef CGColorSpaceCreateWithName(CFStringRef name);
extern void CGColorSpaceRelease(CGColorSpaceRef space);
extern CGDataProviderRef CGDataProviderCreateWithData(void *info, const void *data, size_t size, CGDataProviderReleaseDataCallback releaseData);
extern void CGDataProviderRelease(CGDataProviderRef provider);
extern CGImageRef CGImageCreate(size_t width, size_t height, size_t bitsPerComponent, size_t bitsPerPixel, size_t bytesPerRow,
                                CGColorSpaceRef space, uint32_t bitmapInfo, CGDataProviderRef provider, const CGFloat *decode,
                                bool shouldInterpolate, int intent);
extern void CGImageRelease(CGImageRef image);

// IOKit
extern const mach_port_t kIOMainPortDefault;
extern IONotificationPortRef IONotificationPortCreate(mach_port_t mainPort);
extern CFRunLoopSourceRef IONotificationPortGetRunLoopSource(IONotificationPortRef notify);
extern io_object_t IOIteratorNext(io_iterator_t iterator);
extern kern_return_t IOObjectRelease(io_object_t object);
extern CFTypeRef IORegistryEntryCreateCFProperty(io_registry_entry_t entry, CFStringRef key, CFAllocatorRef allocator, uint32_t options);
extern kern_return_t IORegistryEntrySetCFProperty(io_registry_entry_t entry, CFStringRef propertyName, CFTypeRef property);
extern CFDictionaryRef IOServiceMatching(const char *name);
extern kern_return_t IOServiceAddMatchingNotification(IONotificationPortRef notifyPort, const char *notificationType,
                                                      CFDictionaryRef matching, IOServiceMatchingCallback callback, void *refCon,
                                                      io_iterator_t *notification);
extern kern_return_t IOServiceAddInterestNotification(IONotificationPortRef notifyPort, io_service_t service,
                                                      const char *interestType, IOServiceInterestCallback callback, void *refCon,
                                                      io_object_t *notification);

// ----------------------------------------------------------------------------- configuration & state
#define APP "org.erhai.sm8750-rotated"
#define PREFS_NOTIFICATION APP ".prefs"
#define EDGE_PROPERTY "sm8750-sensors-edge"
#define SEQ_PROPERTY "sm8750-sensors-seq"
#define SENSORS_LEVEL_PROPERTY "sm8750-sensors"
#define COVER_PROPERTY "erhai-keyboard-attached"
#define SPEAKER_PROPERTY "erhai-speaker-rotation"
#define ROTSHOT_SYSCTL "machdep.native_gop_display_rotshot"
#define ROTSHOT_MAGIC 0x524f5453u
#define ROTSHOT_BGRA  0x42475241u
#define M_PI_D 3.14159265358979323846

typedef struct {
    uint32_t magic, width, height, stride, format, source;
} RotShotHeader;

static int gStderr, gLevel, gTestEdges, gRunning;
static int gAnimEnabled = 1;
static int gAnimMs = 320;
static int gNotifyFd = -1;
static int gNotifyToken = -1;
static ParAgent gAgent;

static void note(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void note(const char *fmt, ...)
{
    char line[600];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof line, fmt, ap);
    va_end(ap);
    syslog(kLOG_NOTICE, "%s", line);
    if (gStderr) fprintf(__stderrp, "sm8750-rotated: %s\n", line);
}

static uint64_t nowMs(void)
{
    return clock_gettime_nsec_np(kCLOCK_UPTIME_RAW) / 1000000ULL;
}

static CFStringRef cfStr(const char *s)
{
    return CFStringCreateWithCString(kCFAllocatorDefault, s, kCFStringEncodingUTF8);
}

static int normSignedDeg(int deg)
{
    int r = deg % 360;
    if (r > 180) r -= 360;
    if (r <= -180) r += 360;
    return r;
}

static double degToRad(double d)
{
    return d * M_PI_D / 180.0;
}

// ----------------------------------------------------------------------------- boot arguments
static char gBootArgs[2048];

static void readBootArgs(void)
{
    size_t n = sizeof gBootArgs - 1;
    if (sysctlbyname("kern.bootargs", gBootArgs, &n, NULL, 0) != 0) n = 0;
    gBootArgs[n < sizeof gBootArgs ? n : sizeof gBootArgs - 1] = 0;
}

static const char *bootArg(const char *name, char *out, size_t cap)
{
    const size_t len = strlen(name);
    for (const char *p = gBootArgs; *p;) {
        while (*p == ' ') ++p;
        const char *word = p;
        while (*p && *p != ' ') ++p;
        const size_t n = (size_t)(p - word);
        if (n == len && !strncmp(word, name, len)) {
            snprintf(out, cap, "1");
            return out;
        }
        if (n > len && !strncmp(word, name, len) && word[len] == '=') {
            size_t v = n - len - 1;
            if (v >= cap) v = cap - 1;
            memcpy(out, word + len + 1, v);
            out[v] = 0;
            return out;
        }
    }
    return NULL;
}

static long bootNumber(const char *name, long fallback, long lo, long hi)
{
    char value[64];
    if (!bootArg(name, value, sizeof value)) return fallback;
    char *end = NULL;
    const long n = strtol(value, &end, 0);
    if (end == value) return fallback;
    return n < lo ? lo : n > hi ? hi : n;
}

static void configure(ParConfig *c)
{
    par_defaults(c);
    char map[64];
    if (bootArg("sm8750-rotate-map", map, sizeof map)) {
        int d[4], k = 0;
        for (char *p = map, *end; k < 4; ++k, p = end + 1) {
            d[k] = (int)strtol(p, &end, 10);
            if (end == p || !par_valid_degrees(d[k]) || (k < 3 && *end != ',')) break;
        }
        if (k == 4)
            for (int e = 0; e < 4; ++e) c->rot.degrees[e] = (uint16_t)d[e];
        else
            note("sm8750-rotate-map=%s is not four of 0/90/180/270: the default map", map);
    }
    c->rot.settle_ms = (uint32_t)bootNumber("sm8750-rotate-settle", c->rot.settle_ms, 0, 10000);
    c->rot.min_interval_ms = (uint32_t)bootNumber("sm8750-rotate-interval", c->rot.min_interval_ms, 0, 60000);
    c->detach_hold_ms = (uint32_t)bootNumber("sm8750-rotate-detach", c->detach_hold_ms, 0, 60000);
    c->cover_lock = (int)bootNumber("sm8750-rotate-cover", PAR_LOCK_HOLD, PAR_LOCK_IGNORE, PAR_LOCK_HOLD);
    gTestEdges = gTestEdges || bootNumber("sm8750-rotate-test", 0, 0, 1);
    gAnimEnabled = (int)bootNumber("sm8750-rotate-anim", 1, 0, 1);
    gAnimMs = (int)bootNumber("sm8750-rotate-anim-ms", 320, 120, 800);
}

// ----------------------------------------------------------------------------- display & session
static CGDirectDisplayID gDisplayOverride;

static CGDirectDisplayID panelDisplay(void)
{
    static int told;
    if (gDisplayOverride) return gDisplayOverride;
    CGDirectDisplayID list[16];
    uint32_t n = 0;
    if (CGGetOnlineDisplayList(16, list, &n) != 0) n = 0;
    for (uint32_t i = 0; i < n; ++i)
        if (CGDisplayIsBuiltin(list[i])) return list[i];
    if (!told++) note("no built-in display among %u online displays: nothing is rotated", n);
    return 0;
}

static int degreesShown(CGDirectDisplayID d)
{
    if (!d) return -1;
    const int deg = ((int)(CGDisplayRotation(d) + 0.5) % 360 + 360) % 360;
    return par_valid_degrees(deg) ? deg : -1;
}

static int onConsole(void)
{
    static int told;
    CFDictionaryRef s = CGSessionCopyCurrentDictionary();
    if (!s) {
        if (!told++) note("no session dictionary (the login window?): acting as the console's session");
        return 1;
    }
    CFStringRef k = cfStr("kCGSSessionOnConsoleKey");
    CFBooleanRef b = k ? (CFBooleanRef)CFDictionaryGetValue(s, k) : NULL;
    const int on = b && CFGetTypeID(b) == CFBooleanGetTypeID() && CFBooleanGetValue(b);
    if (k) CFRelease(k);
    CFRelease(s);
    return on;
}

static int isAquaGuiSession(void)
{
    CFDictionaryRef s = CGSessionCopyCurrentDictionary();
    if (!s) return 0;
    CFStringRef k = cfStr("kCGSSessionOnConsoleKey");
    CFStringRef ku = cfStr("kCGSSessionUserNameKey");
    CFBooleanRef b = k ? (CFBooleanRef)CFDictionaryGetValue(s, k) : NULL;
    const int on = b && CFGetTypeID(b) == CFBooleanGetTypeID() && CFBooleanGetValue(b);
    CFTypeRef user = ku ? CFDictionaryGetValue(s, ku) : NULL;
    const int hasUser = (user && CFGetTypeID(user) == CFStringGetTypeID());
    if (ku) CFRelease(ku);
    if (k) CFRelease(k);
    CFRelease(s);
    return on && hasUser;
}

// ----------------------------------------------------------------------------- MonitorPanel backend
static struct {
    int ready;
    char why[200];
    Class mgr, display;
    SEL shared, withID, can, get, set, sensor;
} gMp;

static int typesAre(Method m, const char *want)
{
    if (!m) return 0;
    const char *t = method_getTypeEncoding(m);
    char s[64];
    size_t k = 0;
    for (; t && *t && k + 1 < sizeof s; ++t)
        if (*t < '0' || *t > '9') s[k++] = *t;
    s[k] = 0;
    return !strcmp(s, want);
}

static void backendInit(void)
{
    if (!dlopen("/System/Library/PrivateFrameworks/MonitorPanel.framework/MonitorPanel", kRTLD_LAZY)) {
        snprintf(gMp.why, sizeof gMp.why, "MonitorPanel does not load (%s)", dlerror());
        return;
    }
    gMp.mgr = objc_getClass("MPDisplayMgr");
    gMp.display = objc_getClass("MPDisplay");
    gMp.shared = sel_registerName("sharedMgr");
    gMp.withID = sel_registerName("displayWithID:");
    gMp.can = sel_registerName("canChangeOrientation");
    gMp.get = sel_registerName("orientation");
    gMp.set = sel_registerName("setOrientation:");
    gMp.sensor = sel_registerName("hasRotationSensor");
    const char *missing = !gMp.mgr ? "class MPDisplayMgr" : !gMp.display ? "class MPDisplay"
                        : !typesAre(class_getClassMethod(gMp.mgr, gMp.shared), "@@:") ? "+[MPDisplayMgr sharedMgr] as @@:"
                        : !typesAre(class_getInstanceMethod(gMp.mgr, gMp.withID), "@@:i") ? "-[MPDisplayMgr displayWithID:] as @@:i"
                        : !typesAre(class_getInstanceMethod(gMp.display, gMp.can), "B@:") ? "-[MPDisplay canChangeOrientation] as B@:"
                        : !typesAre(class_getInstanceMethod(gMp.display, gMp.get), "i@:") ? "-[MPDisplay orientation] as i@:"
                        : !typesAre(class_getInstanceMethod(gMp.display, gMp.set), "v@:i") ? "-[MPDisplay setOrientation:] as v@:i"
                        : NULL;
    if (missing) {
        snprintf(gMp.why, sizeof gMp.why, "MonitorPanel has no %s (another macOS build?): no rotation", missing);
        return;
    }
    gMp.ready = 1;
    snprintf(gMp.why, sizeof gMp.why, "MonitorPanel MPDisplay -setOrientation:");
}

static id mpDisplay(CGDirectDisplayID d)
{
    if (!gMp.ready) return NULL;
    id mgr = ((id (*)(Class, SEL))objc_msgSend)(gMp.mgr, gMp.shared);
    return mgr ? ((id (*)(id, SEL, int))objc_msgSend)(mgr, gMp.withID, (int)d) : NULL;
}

static int mpBool(id display, SEL sel, int fallback)
{
    if (!display || !class_getInstanceMethod(object_getClass(display), sel) ||
        !typesAre(class_getInstanceMethod(object_getClass(display), sel), "B@:"))
        return fallback;
    return ((bool (*)(id, SEL))objc_msgSend)(display, sel) ? 1 : 0;
}

static int mpInt(id display, SEL sel, int fallback)
{
    if (!display || !class_getInstanceMethod(object_getClass(display), sel)) return fallback;
    return ((int (*)(id, SEL))objc_msgSend)(display, sel);
}

// ----------------------------------------------------------------------------- 120 Hz CoreAnimation rotation overlay
static struct {
    int tried;
    int ready;
    int visible;
    int pending;
    int oldDeg;
    int targetDeg;
    CGImageRef image;
    id win;
    id rootLayer;
    id bgLayer;
    id pivotLayer;
    id oldLayer;
    Class caTxn;
    Class caBasic;
    Class caTiming;
    Class nsNumber;
    CFRunLoopTimerRef timer;
} gAnim;

static void freeShotBuf(void *info, const void *data, size_t size)
{
    (void)info;
    (void)size;
    free((void *)data);
}

static CGImageRef captureRotShot(void)
{
    size_t sz = 0;
    if (sysctlbyname(ROTSHOT_SYSCTL, NULL, &sz, NULL, 0) != 0 || sz < sizeof(RotShotHeader) + 16)
        return NULL;
    uint8_t *buf = (uint8_t *)malloc(sz);
    if (!buf) return NULL;
    if (sysctlbyname(ROTSHOT_SYSCTL, buf, &sz, NULL, 0) != 0 || sz < sizeof(RotShotHeader)) {
        free(buf);
        return NULL;
    }
    RotShotHeader hdr;
    memcpy(&hdr, buf, sizeof hdr);
    if (hdr.magic != ROTSHOT_MAGIC || hdr.format != ROTSHOT_BGRA ||
        hdr.width < 2 || hdr.height < 2 || hdr.stride != hdr.width * 4u ||
        sz < sizeof(RotShotHeader) + (size_t)hdr.stride * (size_t)hdr.height) {
        free(buf);
        return NULL;
    }
    size_t pxBytes = (size_t)hdr.stride * (size_t)hdr.height;
    uint8_t *px = (uint8_t *)malloc(pxBytes);
    if (!px) {
        free(buf);
        return NULL;
    }
    memcpy(px, buf + sizeof(RotShotHeader), pxBytes);
    free(buf);
    CGDataProviderRef prov = CGDataProviderCreateWithData(NULL, px, pxBytes, freeShotBuf);
    if (!prov) {
        free(px);
        return NULL;
    }
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGImageRef img = cs ? CGImageCreate(hdr.width, hdr.height, 8, 32, hdr.stride, cs,
                                        kCGBitmapByteOrder32Little | kCGImageAlphaNoneSkipFirst,
                                        prov, NULL, true, kCGColorRenderingIntentDefault)
                        : NULL;
    if (cs) CGColorSpaceRelease(cs);
    CGDataProviderRelease(prov);
    return img;
}

static void animHide(void);

static void animTimerFired(CFRunLoopTimerRef t, void *info)
{
    (void)t;
    (void)info;
    void *pool = objc_autoreleasePoolPush();
    animHide();
    objc_autoreleasePoolPop(pool);
}

static void animScheduleHide(double sec)
{
    if (!gAnim.timer) return;
    CFRunLoopTimerSetNextFireDate(gAnim.timer, CFAbsoluteTimeGetCurrent() + sec);
}

static int animEnsureInit(void)
{
    if (gAnim.ready) return 1;
    if (gAnim.tried) return 0;
    if (!gAnimEnabled || !isAquaGuiSession()) return 0;
    gAnim.tried = 1;

    if (!dlopen("/System/Library/Frameworks/QuartzCore.framework/QuartzCore", kRTLD_LAZY) ||
        !dlopen("/System/Library/Frameworks/AppKit.framework/AppKit", kRTLD_LAZY)) {
        note("animation disabled: AppKit/QuartzCore failed to load (%s)", dlerror());
        return 0;
    }
    Class nsAppCls = objc_getClass("NSApplication");
    Class nsWinCls = objc_getClass("NSWindow");
    Class nsColorCls = objc_getClass("NSColor");
    Class caLayerCls = objc_getClass("CALayer");
    gAnim.caTxn = objc_getClass("CATransaction");
    gAnim.caBasic = objc_getClass("CABasicAnimation");
    gAnim.caTiming = objc_getClass("CAMediaTimingFunction");
    gAnim.nsNumber = objc_getClass("NSNumber");
    if (!nsAppCls || !nsWinCls || !nsColorCls || !caLayerCls || !gAnim.caTxn || !gAnim.caBasic || !gAnim.caTiming || !gAnim.nsNumber) {
        note("animation disabled: required AppKit/CoreAnimation classes missing");
        return 0;
    }

    id app = ((id (*)(Class, SEL))objc_msgSend)(nsAppCls, sel_registerName("sharedApplication"));
    ((bool (*)(id, SEL, long))objc_msgSend)(app, sel_registerName("setActivationPolicy:"), 1L);
    ((void (*)(id, SEL))objc_msgSend)(app, sel_registerName("finishLaunching"));

    CGRect initRect = {{0.0, 0.0}, {1600.0, 1068.0}};
    id win = ((id (*)(Class, SEL))objc_msgSend)(nsWinCls, sel_registerName("alloc"));
    win = ((id (*)(id, SEL, CGRect, unsigned long, unsigned long, bool))objc_msgSend)(
        win, sel_registerName("initWithContentRect:styleMask:backing:defer:"),
        initRect, 0UL, 2UL, false);
    if (!win) {
        note("animation disabled: failed to allocate overlay NSWindow");
        return 0;
    }
    id clearColor = ((id (*)(Class, SEL))objc_msgSend)(nsColorCls, sel_registerName("clearColor"));
    id blackColor = ((id (*)(Class, SEL))objc_msgSend)(nsColorCls, sel_registerName("blackColor"));
    ((void (*)(id, SEL, bool))objc_msgSend)(win, sel_registerName("setOpaque:"), false);
    ((void (*)(id, SEL, id))objc_msgSend)(win, sel_registerName("setBackgroundColor:"), clearColor);
    ((void (*)(id, SEL, bool))objc_msgSend)(win, sel_registerName("setHasShadow:"), false);
    ((void (*)(id, SEL, bool))objc_msgSend)(win, sel_registerName("setIgnoresMouseEvents:"), true);
    ((void (*)(id, SEL, bool))objc_msgSend)(win, sel_registerName("setReleasedWhenClosed:"), false);
    ((void (*)(id, SEL, long))objc_msgSend)(win, sel_registerName("setLevel:"), 1001L);
    ((void (*)(id, SEL, unsigned long))objc_msgSend)(
        win, sel_registerName("setCollectionBehavior:"),
        (1UL << 0) | (1UL << 4) | (1UL << 6) | (1UL << 8));
    ((void (*)(id, SEL, long))objc_msgSend)(win, sel_registerName("setAnimationBehavior:"), 2L);

    id contentView = ((id (*)(id, SEL))objc_msgSend)(win, sel_registerName("contentView"));
    ((void (*)(id, SEL, bool))objc_msgSend)(contentView, sel_registerName("setWantsLayer:"), true);
    id rootLayer = ((id (*)(id, SEL))objc_msgSend)(contentView, sel_registerName("layer"));
    ((void (*)(id, SEL, bool))objc_msgSend)(rootLayer, sel_registerName("setMasksToBounds:"), true);

    id bg = objc_retain(((id (*)(Class, SEL))objc_msgSend)(caLayerCls, sel_registerName("layer")));
    id pivot = objc_retain(((id (*)(Class, SEL))objc_msgSend)(caLayerCls, sel_registerName("layer")));
    id old = objc_retain(((id (*)(Class, SEL))objc_msgSend)(caLayerCls, sel_registerName("layer")));

    void *blackCg = ((void *(*)(id, SEL))objc_msgSend)(blackColor, sel_registerName("CGColor"));
    ((void (*)(id, SEL, void *))objc_msgSend)(bg, sel_registerName("setBackgroundColor:"), blackCg);
    ((void (*)(id, SEL, float))objc_msgSend)(bg, sel_registerName("setOpacity:"), 0.0f);

    CGPoint centerAnchor = {0.5, 0.5};
    ((void (*)(id, SEL, CGPoint))objc_msgSend)(pivot, sel_registerName("setAnchorPoint:"), centerAnchor);
    ((void (*)(id, SEL, CGPoint))objc_msgSend)(old, sel_registerName("setAnchorPoint:"), centerAnchor);
    CFStringRef gravity = cfStr("resize");
    ((void (*)(id, SEL, CFStringRef))objc_msgSend)(old, sel_registerName("setContentsGravity:"), gravity);
    if (gravity) CFRelease(gravity);
    ((void (*)(id, SEL, bool))objc_msgSend)(old, sel_registerName("setMasksToBounds:"), true);

    ((void (*)(id, SEL, id))objc_msgSend)(rootLayer, sel_registerName("addSublayer:"), bg);
    ((void (*)(id, SEL, id))objc_msgSend)(rootLayer, sel_registerName("addSublayer:"), pivot);
    ((void (*)(id, SEL, id))objc_msgSend)(pivot, sel_registerName("addSublayer:"), old);

    gAnim.win = win;
    gAnim.rootLayer = objc_retain(rootLayer);
    gAnim.bgLayer = bg;
    gAnim.pivotLayer = pivot;
    gAnim.oldLayer = old;
    gAnim.timer = CFRunLoopTimerCreate(NULL, CFAbsoluteTimeGetCurrent() + 1e9, 1e9, 0, 0, animTimerFired, NULL);
    CFRunLoopAddTimer(CFRunLoopGetMain(), gAnim.timer, kCFRunLoopDefaultMode);
    gAnim.ready = 1;
    note("rotation animation overlay initialized (%d ms)", gAnimMs);
    return 1;
}

static void animHide(void)
{
    gAnim.pending = 0;
    if (gAnim.timer) CFRunLoopTimerSetNextFireDate(gAnim.timer, CFAbsoluteTimeGetCurrent() + 1e9);
    if (!gAnim.ready) return;
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("begin"));
    ((void (*)(Class, SEL, bool))objc_msgSend)(gAnim.caTxn, sel_registerName("setDisableActions:"), true);
    ((void (*)(id, SEL))objc_msgSend)(gAnim.bgLayer, sel_registerName("removeAllAnimations"));
    ((void (*)(id, SEL))objc_msgSend)(gAnim.pivotLayer, sel_registerName("removeAllAnimations"));
    ((void (*)(id, SEL))objc_msgSend)(gAnim.oldLayer, sel_registerName("removeAllAnimations"));
    ((void (*)(id, SEL, id))objc_msgSend)(gAnim.oldLayer, sel_registerName("setContents:"), NULL);
    ((void (*)(id, SEL, float))objc_msgSend)(gAnim.bgLayer, sel_registerName("setOpacity:"), 0.0f);
    ((void (*)(id, SEL, float))objc_msgSend)(gAnim.oldLayer, sel_registerName("setOpacity:"), 0.0f);
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("commit"));
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("flush"));
    ((void (*)(id, SEL, id))objc_msgSend)(gAnim.win, sel_registerName("orderOut:"), NULL);
    if (gAnim.image) {
        CGImageRelease(gAnim.image);
        gAnim.image = NULL;
    }
    gAnim.visible = 0;
}

static void setLayerKvcDouble(id layer, const char *keyPath, double val)
{
    CFStringRef k = cfStr(keyPath);
    id num = ((id (*)(Class, SEL, double))objc_msgSend)(gAnim.nsNumber, sel_registerName("numberWithDouble:"), val);
    ((void (*)(id, SEL, id, CFStringRef))objc_msgSend)(layer, sel_registerName("setValue:forKeyPath:"), num, k);
    if (k) CFRelease(k);
}

static void addBasicAnim(id layer, const char *keyPath, double fromVal, double toVal, double duration, id timing)
{
    CFStringRef k = cfStr(keyPath);
    id anim = ((id (*)(Class, SEL, CFStringRef))objc_msgSend)(gAnim.caBasic, sel_registerName("animationWithKeyPath:"), k);
    id fromNum = ((id (*)(Class, SEL, double))objc_msgSend)(gAnim.nsNumber, sel_registerName("numberWithDouble:"), fromVal);
    id toNum = ((id (*)(Class, SEL, double))objc_msgSend)(gAnim.nsNumber, sel_registerName("numberWithDouble:"), toVal);
    ((void (*)(id, SEL, id))objc_msgSend)(anim, sel_registerName("setFromValue:"), fromNum);
    ((void (*)(id, SEL, id))objc_msgSend)(anim, sel_registerName("setToValue:"), toNum);
    ((void (*)(id, SEL, double))objc_msgSend)(anim, sel_registerName("setDuration:"), duration);
    ((void (*)(id, SEL, id))objc_msgSend)(anim, sel_registerName("setTimingFunction:"), timing);
    CFStringRef fill = cfStr("forwards");
    ((void (*)(id, SEL, CFStringRef))objc_msgSend)(anim, sel_registerName("setFillMode:"), fill);
    ((void (*)(id, SEL, bool))objc_msgSend)(anim, sel_registerName("setRemovedOnCompletion:"), false);
    ((void (*)(id, SEL, id, CFStringRef))objc_msgSend)(layer, sel_registerName("addAnimation:forKey:"), anim, k);
    if (fill) CFRelease(fill);
    if (k) CFRelease(k);
}

static void animPrepare(CGDirectDisplayID d, int oldDeg, int newDeg)
{
    if (!gAnimEnabled || oldDeg < 0 || newDeg < 0 || oldDeg == newDeg) return;
    if (!animEnsureInit()) return;
    if (gAnim.visible) animHide();

    CGImageRef shot = captureRotShot();
    gAnim.image = shot;
    CGRect b = CGDisplayBounds(d);
    double oldW = b.size.width > 10.0 ? b.size.width : 1600.0;
    double oldH = b.size.height > 10.0 ? b.size.height : 1068.0;
    double physPtW = (oldDeg == 90 || oldDeg == 270) ? oldH : oldW;
    double physPtH = (oldDeg == 90 || oldDeg == 270) ? oldW : oldH;

    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("begin"));
    ((void (*)(Class, SEL, bool))objc_msgSend)(gAnim.caTxn, sel_registerName("setDisableActions:"), true);
    CGRect winRect = {{0.0, 0.0}, {oldW, oldH}};
    ((void (*)(id, SEL, CGRect, bool))objc_msgSend)(gAnim.win, sel_registerName("setFrame:display:"), winRect, true);
    ((void (*)(id, SEL, CGRect))objc_msgSend)(gAnim.rootLayer, sel_registerName("setFrame:"), winRect);
    ((void (*)(id, SEL, CGRect))objc_msgSend)(gAnim.bgLayer, sel_registerName("setFrame:"), winRect);
    ((void (*)(id, SEL, float))objc_msgSend)(gAnim.bgLayer, sel_registerName("setOpacity:"), shot ? 1.0f : 0.85f);

    CGPoint mid = {oldW * 0.5, oldH * 0.5};
    ((void (*)(id, SEL, CGPoint))objc_msgSend)(gAnim.pivotLayer, sel_registerName("setPosition:"), mid);
    setLayerKvcDouble(gAnim.pivotLayer, "transform.rotation.z", degToRad((double)normSignedDeg(-oldDeg)));

    CGRect imgBounds = {{0.0, 0.0}, {physPtW, physPtH}};
    CGPoint zeroPt = {0.0, 0.0};
    ((void (*)(id, SEL, CGRect))objc_msgSend)(gAnim.oldLayer, sel_registerName("setBounds:"), imgBounds);
    ((void (*)(id, SEL, CGPoint))objc_msgSend)(gAnim.oldLayer, sel_registerName("setPosition:"), zeroPt);
    ((void (*)(id, SEL, double))objc_msgSend)(gAnim.oldLayer, sel_registerName("setCornerRadius:"), 0.0);
    setLayerKvcDouble(gAnim.oldLayer, "transform.scale", 1.0);
    ((void (*)(id, SEL, id))objc_msgSend)(gAnim.oldLayer, sel_registerName("setContents:"), (id)shot);
    ((void (*)(id, SEL, float))objc_msgSend)(gAnim.oldLayer, sel_registerName("setOpacity:"), shot ? 1.0f : 0.0f);
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("commit"));
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("flush"));

    ((void (*)(id, SEL))objc_msgSend)(gAnim.win, sel_registerName("orderFrontRegardless"));
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("flush"));
    CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.012, false);

    gAnim.visible = 1;
    gAnim.pending = 1;
    gAnim.oldDeg = oldDeg;
    gAnim.targetDeg = newDeg;
    animScheduleHide(1.5);
    note("anim prepare %d -> %d (shot=%s)", oldDeg, newDeg, shot ? "ok" : "fallback-fade");
}

static void animStart(CGDirectDisplayID d, int newDeg)
{
    if (!gAnim.ready || !gAnim.pending) return;
    gAnim.pending = 0;

    int deltaDeg = normSignedDeg(newDeg - gAnim.oldDeg);
    int startDeg = normSignedDeg(-newDeg);
    int endDeg = startDeg + deltaDeg;
    int is180 = (deltaDeg == 180 || deltaDeg == -180);
    double duration = is180 ? ((double)gAnimMs / 1000.0 * 1.18) : ((double)gAnimMs / 1000.0);
    double endScale = is180 ? 0.90 : 0.72;

    CGRect b = CGDisplayBounds(d);
    double newW = b.size.width > 10.0 ? b.size.width : 1600.0;
    double newH = b.size.height > 10.0 ? b.size.height : 1068.0;
    double physPtW = (newDeg == 90 || newDeg == 270) ? newH : newW;
    double physPtH = (newDeg == 90 || newDeg == 270) ? newW : newH;

    // Step A: snap overlay to new logical screen size showing the old frame upright
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("begin"));
    ((void (*)(Class, SEL, bool))objc_msgSend)(gAnim.caTxn, sel_registerName("setDisableActions:"), true);
    CGRect winRect = {{0.0, 0.0}, {newW, newH}};
    ((void (*)(id, SEL, CGRect, bool))objc_msgSend)(gAnim.win, sel_registerName("setFrame:display:"), winRect, true);
    ((void (*)(id, SEL, CGRect))objc_msgSend)(gAnim.rootLayer, sel_registerName("setFrame:"), winRect);
    ((void (*)(id, SEL, CGRect))objc_msgSend)(gAnim.bgLayer, sel_registerName("setFrame:"), winRect);
    ((void (*)(id, SEL, float))objc_msgSend)(gAnim.bgLayer, sel_registerName("setOpacity:"), gAnim.image ? 1.0f : 0.85f);

    CGPoint mid = {newW * 0.5, newH * 0.5};
    ((void (*)(id, SEL, CGPoint))objc_msgSend)(gAnim.pivotLayer, sel_registerName("setPosition:"), mid);
    setLayerKvcDouble(gAnim.pivotLayer, "transform.rotation.z", degToRad((double)startDeg));

    CGRect imgBounds = {{0.0, 0.0}, {physPtW, physPtH}};
    CGPoint zeroPt = {0.0, 0.0};
    ((void (*)(id, SEL, CGRect))objc_msgSend)(gAnim.oldLayer, sel_registerName("setBounds:"), imgBounds);
    ((void (*)(id, SEL, CGPoint))objc_msgSend)(gAnim.oldLayer, sel_registerName("setPosition:"), zeroPt);
    ((void (*)(id, SEL, double))objc_msgSend)(gAnim.oldLayer, sel_registerName("setCornerRadius:"), 0.0);
    setLayerKvcDouble(gAnim.oldLayer, "transform.scale", 1.0);
    ((void (*)(id, SEL, float))objc_msgSend)(gAnim.oldLayer, sel_registerName("setOpacity:"), gAnim.image ? 1.0f : 0.0f);
    ((void (*)(id, SEL))objc_msgSend)(gAnim.win, sel_registerName("orderFrontRegardless"));
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("commit"));
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("flush"));

    // Step B: 120 Hz GPU-composited CoreAnimation transition
    id easeOut = ((id (*)(Class, SEL, float, float, float, float))objc_msgSend)(
        gAnim.caTiming, sel_registerName("functionWithControlPoints::::"), 0.22f, 1.0f, 0.36f, 1.0f);
    id fadeCurve = ((id (*)(Class, SEL, float, float, float, float))objc_msgSend)(
        gAnim.caTiming, sel_registerName("functionWithControlPoints::::"), 0.35f, 0.0f, 0.20f, 1.0f);

    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("begin"));
    ((void (*)(Class, SEL, bool))objc_msgSend)(gAnim.caTxn, sel_registerName("setDisableActions:"), true);
    if (gAnim.image) {
        addBasicAnim(gAnim.pivotLayer, "transform.rotation.z", degToRad((double)startDeg), degToRad((double)endDeg), duration, easeOut);
        addBasicAnim(gAnim.oldLayer, "transform.scale", 1.0, endScale, duration, easeOut);
        addBasicAnim(gAnim.oldLayer, "opacity", 1.0, 0.0, duration * 0.92, fadeCurve);
        addBasicAnim(gAnim.oldLayer, "cornerRadius", 0.0, 28.0, duration * 0.70, easeOut);
    }
    addBasicAnim(gAnim.bgLayer, "opacity", gAnim.image ? 1.0 : 0.85, 0.0, duration, fadeCurve);
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("commit"));
    ((void (*)(Class, SEL))objc_msgSend)(gAnim.caTxn, sel_registerName("flush"));

    animScheduleHide(duration + 0.04);
    note("anim start %d -> %d (arc %+d, %.0f ms)", gAnim.oldDeg, newDeg, deltaDeg, duration * 1000.0);
}

static int applyRotation(CGDirectDisplayID d, int degrees, char *why, size_t cap, int useAnim)
{
    if (!gMp.ready) {
        snprintf(why, cap, "%s", gMp.why);
        return 0;
    }
    id display = mpDisplay(d);
    if (!display) {
        snprintf(why, cap, "MonitorPanel has no display %#x", d);
        return 0;
    }
    if (!mpBool(display, gMp.can, 0)) {
        snprintf(why, cap, "WindowServer offers no rotation for display %#x (canChangeOrientation NO)", d);
        return 0;
    }
    int curDeg = degreesShown(d);
    if (useAnim && curDeg >= 0 && curDeg != degrees)
        animPrepare(d, curDeg, degrees);
    ((void (*)(id, SEL, int))objc_msgSend)(display, gMp.set, degrees);
    snprintf(why, cap, "asked");
    return 1;
}

// ----------------------------------------------------------------------------- IOKit drivers
typedef struct {
    const char *cls;
    io_service_t service;
    io_object_t interest;
    io_iterator_t matching;
} Watched;
static Watched gSensors = {"Sm8750Sensors", 0, 0, 0}, gKeyboard = {"ErhaiKeyboard", 0, 0, 0},
               gTouch = {"ErhaiTouchHID", 0, 0, 0}, gAudio = {"ErhaiAudio", 0, 0, 0};
static IONotificationPortRef gPort;

static int readNumber(io_service_t s, const char *key, long *out)
{
    if (!s) return 0;
    CFStringRef k = cfStr(key);
    CFTypeRef v = k ? IORegistryEntryCreateCFProperty(s, k, kCFAllocatorDefault, 0) : NULL;
    int ok = 0;
    if (v && CFGetTypeID(v) == CFNumberGetTypeID()) ok = CFNumberGetValue((CFNumberRef)v, kCFNumberLongType, out);
    else if (v && CFGetTypeID(v) == CFBooleanGetTypeID()) { *out = CFBooleanGetValue((CFBooleanRef)v); ok = 1; }
    if (v) CFRelease(v);
    if (k) CFRelease(k);
    return ok;
}

static int readEdge(io_service_t s)
{
    if (!s) return PS_EDGE_NONE;
    CFStringRef k = cfStr(EDGE_PROPERTY);
    CFTypeRef v = k ? IORegistryEntryCreateCFProperty(s, k, kCFAllocatorDefault, 0) : NULL;
    if (k) CFRelease(k);
    int edge = PS_EDGE_NONE;
    if (v && CFGetTypeID(v) == CFStringGetTypeID()) {
        char name[16];
        if (CFStringGetCString((CFStringRef)v, name, sizeof name, kCFStringEncodingUTF8))
            for (int e = PS_EDGE_TOP; e <= PS_EDGE_RIGHT; ++e)
                if (!strcmp(name, ps_edge_name(e))) edge = e;
    } else if (v && CFGetTypeID(v) == CFNumberGetTypeID()) {
        long n = -1;
        if (CFNumberGetValue((CFNumberRef)v, kCFNumberLongType, &n) && n >= PS_EDGE_TOP && n <= PS_EDGE_RIGHT) edge = (int)n;
    }
    if (v) CFRelease(v);
    return edge;
}

static int pushTouch(int degrees)
{
    static int failures, failedDegrees = -1;
    if (degrees != failedDegrees) failures = 0;
    kern_return_t kr = -1;
    if (gTouch.service) {
        CFStringRef k = cfStr(PAT_PROPERTY);
        CFNumberRef n = CFNumberCreate(NULL, kCFNumberIntType, &degrees);
        kr = IORegistryEntrySetCFProperty(gTouch.service, k, n);
        if (n) CFRelease(n);
        if (k) CFRelease(k);
    }
    if (kr == kKERN_SUCCESS) {
        note("ErhaiTouch told %d degrees: taken", degrees);
        failures = 0;
        return 1;
    }
    failedDegrees = degrees;
    if (++failures < 3) {
        note("ErhaiTouch told %d degrees: %s (%#x)", degrees, gTouch.service ? "REFUSED" : "not found", kr);
        return 0;
    }
    if (failures == 3) note("ErhaiTouch did not take %d degrees three times: not told again until the rotation changes", degrees);
    return 1;
}

static void syncAudio(CGDirectDisplayID display, int shown)
{
    long current = -1;
    if (!gAudio.service || !display || !CGDisplayIsBuiltin(display) || shown < 0 || !onConsole()) return;
    if (readNumber(gAudio.service, SPEAKER_PROPERTY, &current) && current == shown) return;
    CFStringRef k = cfStr(SPEAKER_PROPERTY);
    CFNumberRef n = CFNumberCreate(NULL, kCFNumberIntType, &shown);
    const kern_return_t kr = IORegistryEntrySetCFProperty(gAudio.service, k, n);
    if (n) CFRelease(n);
    if (k) CFRelease(k);
    note("ErhaiAudio told %d degrees: %s (%#x)", shown, kr == kKERN_SUCCESS ? "taken" : "REFUSED", kr);
}

// ----------------------------------------------------------------------------- policy loop
static CFRunLoopTimerRef gTimer, gSensorsTimer;
static long gSensorsSeq = -1;
static int gInPolicy, gAgain, gLastShown = -2, gLastWant = -2, gLastEdge = -2, gLastCover = -2;
static const char *gLastWhy;

static const char *coverName(int c)
{
    return c == PAR_COVER_ATTACHED ? "attached" : c == PAR_COVER_DETACHED ? "detached" : "unknown (no ErhaiKeyboard)";
}

static void schedule(uint64_t deadline)
{
    if (!gTimer) return;
    const uint64_t now = nowMs();
    const double in = !deadline ? 1e9 : deadline <= now ? 0.001 : (double)(deadline - now) / 1000.0;
    CFRunLoopTimerSetNextFireDate(gTimer, CFAbsoluteTimeGetCurrent() + in);
}

static void runPolicy(void)
{
    if (gInPolicy) {
        gAgain = 1;
        return;
    }
    gInPolicy = 1;
    void *pool = objc_autoreleasePoolPush();
    for (int pass = 0; pass < 6; ++pass) {
        gAgain = 0;
        const CGDirectDisplayID display = panelDisplay();
        const int shown = degreesShown(display);
        uint64_t now = nowMs();
        if (shown != gLastShown) {
            note("display %#x shows %d degrees", display, shown);
            gLastShown = shown;
        }
        if (gAnim.pending && shown == gAnim.targetDeg) {
            animStart(display, shown);
        }
        if (shown >= 0) par_observed(&gAgent, shown, now);
        if (gLevel >= 3) syncAudio(display, shown);
        const int can = gLevel >= 2 && gMp.ready && display && !CGDisplayIsAsleep(display) && onConsole();
        const ParDecision d = par_step(&gAgent, now, can);
        if (d.want != gLastWant || d.why != gLastWhy) {
            if (d.want >= 0) note("wants %d degrees: %s%s", d.want, d.why, d.apply < 0 && gLevel < 2 ? " (observing only)" : "");
            else note("%s", d.why);
            gLastWant = d.want;
            gLastWhy = d.why;
        }
        if (d.apply >= 0) {
            char why[240];
            const int ok = applyRotation(display, d.apply, why, sizeof why, gAnimEnabled);
            note("rotate %d -> %d degrees: %s", shown, d.apply, why);
            if (!ok && gAnim.pending) animHide();
            par_applied(&gAgent, d.apply, ok, nowMs());
            continue;
        }
        if (d.touch >= 0) {
            par_touch_done(&gAgent, d.touch, gLevel >= 3 ? pushTouch(d.touch) : 1, nowMs());
            continue;
        }
        if (!gAgain) break;
    }
    objc_autoreleasePoolPop(pool);
    gInPolicy = 0;
    schedule(par_deadline(&gAgent, nowMs()));
}

static void readInputs(void)
{
    const uint64_t now = nowMs();
    long v = -1;
    int edge = PS_EDGE_NONE;
    if (gTestEdges) {
        CFStringRef app = cfStr(APP);
        CFStringRef key = cfStr("TestEdge");
        CFPreferencesAppSynchronize(app);
        bool valid = false;
        const CFIndex e = CFPreferencesGetAppIntegerValue(key, app, &valid);
        edge = valid && e >= PS_EDGE_TOP && e <= PS_EDGE_RIGHT ? (int)e : PS_EDGE_NONE;
        if (key) CFRelease(key);
        if (app) CFRelease(app);
    } else if (gSensors.service && readNumber(gSensors.service, SENSORS_LEVEL_PROPERTY, &v) && v >= 4) {
        edge = readEdge(gSensors.service);
    }
    int cover = PAR_COVER_UNKNOWN;
    if (readNumber(gKeyboard.service, COVER_PROPERTY, &v)) cover = v ? PAR_COVER_ATTACHED : PAR_COVER_DETACHED;
    if (edge != gLastEdge) {
        note("edge up: %s%s", ps_edge_name(edge), gTestEdges ? " (test preference)" : gSensors.service ? "" : " (no Sm8750Sensors)");
        gLastEdge = edge;
    }
    if (cover != gLastCover) {
        note("keyboard cover %s", coverName(cover));
        gLastCover = cover;
        if (gSensorsTimer) CFRunLoopTimerSetNextFireDate(gSensorsTimer, CFAbsoluteTimeGetCurrent());
    }
    par_cover(&gAgent, cover, now);
    par_edge(&gAgent, edge, now);
}

static void sensorsTick(void)
{
    double next = 0;
    long level = 0, seq = -1;
    const int wanted = gRunning && !gTestEdges && gSensors.service &&
                       readNumber(gSensors.service, SENSORS_LEVEL_PROPERTY, &level) &&
                       level >= 4 && gLastCover != PAR_COVER_ATTACHED;
    if (wanted) {
        const CGDirectDisplayID d = panelDisplay();
        next = d && CGDisplayIsAsleep(d) ? 5.0 : 0.25;
        if (readNumber(gSensors.service, SEQ_PROPERTY, &seq) && seq != gSensorsSeq) {
            gSensorsSeq = seq;
            readInputs();
            runPolicy();
        }
    }
    if (gSensorsTimer) CFRunLoopTimerSetNextFireDate(gSensorsTimer, CFAbsoluteTimeGetCurrent() + (next > 0 ? next : 1e9));
}

static void reloadPrefs(void)
{
    CFStringRef app = cfStr(APP);
    CFStringRef key = cfStr("Locked");
    CFPreferencesAppSynchronize(app);
    bool valid = false;
    const int locked = CFPreferencesGetAppBooleanValue(key, app, &valid) && valid;
    if (key) CFRelease(key);
    if (app) CFRelease(app);
    if (locked != gAgent.locked) note("rotation lock %s", locked ? "on" : "off");
    par_lock(&gAgent, locked);
}

static void policyTimerCb(CFRunLoopTimerRef t, void *info) { (void)t; (void)info; runPolicy(); }
static void sensorsTimerCb(CFRunLoopTimerRef t, void *info) { (void)t; (void)info; sensorsTick(); }

static void reconfigured(CGDirectDisplayID display, CGDisplayChangeSummaryFlags flags, void *userInfo)
{
    (void)flags;
    (void)userInfo;
    if (!gRunning || display != panelDisplay()) return;
    void *pool = objc_autoreleasePoolPush();
    int shown = degreesShown(display);
    if (gAnim.pending && shown == gAnim.targetDeg) {
        animStart(display, shown);
    }
    objc_autoreleasePoolPop(pool);
    readInputs();
    runPolicy();
}

static void onPrefsSignal(void *ctx)
{
    (void)ctx;
    reloadPrefs();
    readInputs();
    runPolicy();
}

static void onPrefsNotifyFd(void *ctx)
{
    (void)ctx;
    int tok = 0;
    if (gNotifyFd >= 0) (void)read(gNotifyFd, &tok, sizeof tok);
    reloadPrefs();
    readInputs();
    runPolicy();
}

static void interest(void *ctx, io_service_t service, uint32_t type, void *argument)
{
    (void)service;
    (void)argument;
    Watched *w = (Watched *)ctx;
    if (type == kIOMessageServiceIsTerminated) {
        note("%s went away", w->cls);
        if (w->interest) IOObjectRelease(w->interest);
        if (w->service) IOObjectRelease(w->service);
        w->interest = w->service = 0;
    }
    if (w == &gAudio) return;
    if (gRunning && (type == kIOMessageServicePropertyChange || type == kIOMessageServiceIsTerminated)) {
        readInputs();
        runPolicy();
        if (w == &gSensors && type == kIOMessageServiceIsTerminated) sensorsTick();
    }
}

static void matched(void *ctx, io_iterator_t iterator)
{
    Watched *w = (Watched *)ctx;
    for (io_service_t s; (s = IOIteratorNext(iterator));) {
        if (w->service) {
            IOObjectRelease(s);
            continue;
        }
        w->service = s;
        if (w != &gTouch) IOServiceAddInterestNotification(gPort, s, kIOGeneralInterest, interest, w, &w->interest);
        note("found %s", w->cls);
    }
    if (gRunning) {
        readInputs();
        runPolicy();
        if (w == &gSensors) sensorsTick();
    }
}

static void watch(Watched *w)
{
    if (IOServiceAddMatchingNotification(gPort, kIOFirstMatchNotification, IOServiceMatching(w->cls), matched, w, &w->matching) ==
        kKERN_SUCCESS) {
        for (io_service_t s; (s = IOIteratorNext(w->matching));) {
            if (w->service) {
                IOObjectRelease(s);
                continue;
            }
            w->service = s;
            if (w != &gTouch) IOServiceAddInterestNotification(gPort, s, kIOGeneralInterest, interest, w, &w->interest);
            note("found %s", w->cls);
        }
    }
}

// ----------------------------------------------------------------------------- probe / setOnce
static void probe(void)
{
    printf("sm8750-rotated --probe: level %d (boot arguments: sm8750-rotate=%ld), test edges %d, anim %d (%d ms)\n",
           gLevel, bootNumber("sm8750-rotate", 0, 0, 3), gTestEdges, gAnimEnabled, gAnimMs);
    CGDirectDisplayID list[16];
    uint32_t n = 0;
    if (CGGetOnlineDisplayList(16, list, &n) != 0) n = 0;
    const CGDirectDisplayID panel = panelDisplay();
    for (uint32_t i = 0; i < n; ++i) {
        CGRect b = CGDisplayBounds(list[i]);
        printf("  display %#x: vendor %#x model %#x (%s), %.0fx%.0f points, rotation %d degrees, %s%s\n",
               list[i], CGDisplayVendorNumber(list[i]), CGDisplayModelNumber(list[i]),
               CGDisplayIsBuiltin(list[i]) ? "built in" : "external",
               b.size.width, b.size.height, degreesShown(list[i]),
               CGDisplayIsAsleep(list[i]) ? "asleep" : "awake",
               list[i] == CGMainDisplayID() ? ", main" : "");
    }
    printf("  panel display: %#x\n", panel);
    printf("  backend: %s\n", gMp.why);
    id display = mpDisplay(panel);
    if (display)
        printf("  MPDisplay for %#x: found; canChangeOrientation %d, orientation %d, hasRotationSensor %d\n",
               panel, mpBool(display, gMp.can, -1), mpInt(display, gMp.get, -1), mpBool(display, gMp.sensor, -1));
    else
        printf("  MPDisplay for %#x: none\n", panel);
    long lv = -1, seq = -1, cov = -1, tr = -1, ar = -1;
    printf("  Sm8750Sensors: %s, level %ld, sm8750-sensors-edge %s, sm8750-sensors-seq %ld\n",
           gSensors.service ? "found" : "not found",
           readNumber(gSensors.service, SENSORS_LEVEL_PROPERTY, &lv) ? lv : -1,
           ps_edge_name(readEdge(gSensors.service)),
           readNumber(gSensors.service, SEQ_PROPERTY, &seq) ? seq : -1);
    printf("  ErhaiKeyboard: %s, erhai-keyboard-attached %s\n",
           gKeyboard.service ? "found" : "not found",
           readNumber(gKeyboard.service, COVER_PROPERTY, &cov) ? (cov ? "1" : "0") : "absent");
    printf("  ErhaiTouch: %s, erhai-touch-rotation %ld\n",
           gTouch.service ? "found" : "not found",
           readNumber(gTouch.service, PAT_PROPERTY, &tr) ? tr : -1);
    printf("  ErhaiAudio: %s\n",
           gAudio.service ? (readNumber(gAudio.service, SPEAKER_PROPERTY, &ar) ? "found" : "found (no property)") : "not found");
    printf("  session on the console: %d; rotation lock (preference Locked): %d\n", onConsole(), gAgent.locked);
}

static int setOnce(int degrees, int touch, int useAnim)
{
    const CGDirectDisplayID d = panelDisplay();
    const int before = degreesShown(d);
    char why[240];
    if (!applyRotation(d, degrees, why, sizeof why, useAnim)) {
        printf("sm8750-rotated --set %d: display %#x at %d degrees: NOT asked: %s\n", degrees, d, before, why);
        return 1;
    }
    int shown = degreesShown(d);
    if (gAnim.pending && shown == gAnim.targetDeg) {
        animStart(d, shown);
    }
    for (int i = 0; i < 30 && shown != degrees; ++i) {
        CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.1, false);
        shown = degreesShown(d);
        if (gAnim.pending && shown == gAnim.targetDeg) {
            animStart(d, shown);
            break;
        }
    }
    if (useAnim && gAnim.visible && !gAnim.pending) {
        double waitSec = ((double)gAnimMs / 1000.0) * 1.25 + 0.12;
        uint64_t t0 = nowMs();
        while (gAnim.visible && (nowMs() - t0) < (uint64_t)(waitSec * 1000.0)) {
            CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.05, false);
        }
    } else if (gAnim.pending) {
        animHide();
    }
    printf("sm8750-rotated --set %d: display %#x %d -> %d degrees: %s\n",
           degrees, d, before, shown, shown == degrees ? "shown" : "NOT shown in 3 s");
    if (touch && shown >= 0) {
        pushTouch(shown);
        syncAudio(d, shown);
    }
    return shown == degrees ? 0 : 1;
}

// ----------------------------------------------------------------------------- main
int main(int argc, char **argv)
{
    void *pool = objc_autoreleasePoolPush();
    openlog("sm8750-rotated", kLOG_PID, kLOG_DAEMON);
    int doProbe = 0, set = -1, touch = 0, level = -1, useAnimFlag = 0;
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--probe")) doProbe = 1;
        else if (!strcmp(argv[i], "--set") && i + 1 < argc) set = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--touch")) touch = 1;
        else if (!strcmp(argv[i], "--anim")) useAnimFlag = 1;
        else if (!strcmp(argv[i], "--level") && i + 1 < argc) level = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--display") && i + 1 < argc) gDisplayOverride = (CGDirectDisplayID)strtoul(argv[++i], NULL, 0);
        else if (!strcmp(argv[i], "--test-edges")) gTestEdges = 1;
        else if (!strcmp(argv[i], "--stderr")) gStderr = 1;
        else {
            fprintf(__stderrp, "usage: sm8750-rotated [--probe | --set DEGREES [--touch] [--anim]] [--level N] [--display ID] [--test-edges] [--stderr]\n");
            objc_autoreleasePoolPop(pool);
            return 2;
        }
    }
    readBootArgs();
    gLevel = level >= 0 ? (level > 3 ? 3 : level) : (int)bootNumber("sm8750-rotate", 0, 0, 3);
    ParConfig config;
    configure(&config);
    par_init(&gAgent, &config);
    backendInit();
    gPort = IONotificationPortCreate(kIOMainPortDefault);
    CFRunLoopAddSource(CFRunLoopGetMain(), IONotificationPortGetRunLoopSource(gPort), kCFRunLoopDefaultMode);
    watch(&gSensors);
    watch(&gKeyboard);
    watch(&gTouch);
    watch(&gAudio);
    reloadPrefs();
    if (doProbe) {
        probe();
        objc_autoreleasePoolPop(pool);
        return 0;
    }
    if (set >= 0) {
        if (!par_valid_degrees(set)) {
            fprintf(__stderrp, "sm8750-rotated: --set takes 0, 90, 180 or 270\n");
            objc_autoreleasePoolPop(pool);
            return 2;
        }
        int rc = setOnce(set, touch, useAnimFlag && gAnimEnabled);
        objc_autoreleasePoolPop(pool);
        return rc;
    }
    if (!gLevel) {
        note("sm8750-rotate is 0 or absent: not running");
        objc_autoreleasePoolPop(pool);
        return 0;
    }
    const CGDirectDisplayID d = panelDisplay();
    id display = mpDisplay(d);
    note("start: level %d (%s), map %u/%u/%u/%u, settle %u ms, interval %u ms, detach hold %u ms, anim %d (%d ms); display %#x (vendor %#x "
         "model %#x) at %d degrees; backend %s (canChangeOrientation %d, hasRotationSensor %d)%s",
         gLevel, gLevel == 1 ? "observe" : gLevel == 2 ? "rotate" : "rotate + touch + speakers",
         (unsigned)config.rot.degrees[0], (unsigned)config.rot.degrees[1],
         (unsigned)config.rot.degrees[2], (unsigned)config.rot.degrees[3],
         config.rot.settle_ms, config.rot.min_interval_ms, config.detach_hold_ms,
         gAnimEnabled, gAnimMs,
         d, CGDisplayVendorNumber(d), CGDisplayModelNumber(d), degreesShown(d), gMp.why,
         mpBool(display, gMp.can, -1), mpBool(display, gMp.sensor, -1),
         gTestEdges ? "; edges from the test preference TestEdge" : "");
    gTimer = CFRunLoopTimerCreate(NULL, CFAbsoluteTimeGetCurrent() + 1e9, 1e9, 0, 0, policyTimerCb, NULL);
    CFRunLoopAddTimer(CFRunLoopGetMain(), gTimer, kCFRunLoopDefaultMode);
    gSensorsTimer = CFRunLoopTimerCreate(NULL, CFAbsoluteTimeGetCurrent() + 1e9, 1e9, 0, 0, sensorsTimerCb, NULL);
    CFRunLoopAddTimer(CFRunLoopGetMain(), gSensorsTimer, kCFRunLoopDefaultMode);
    CGDisplayRegisterReconfigurationCallback(reconfigured, NULL);
    signal(kSIGHUP, kSIG_IGN);
    dispatch_source_t hup = dispatch_source_create(&_dispatch_source_type_signal, kSIGHUP, 0, (dispatch_queue_t)&_dispatch_main_q);
    dispatch_source_set_event_handler_f(hup, onPrefsSignal);
    dispatch_resume(hup);
    if (notify_register_file_descriptor(PREFS_NOTIFICATION, &gNotifyFd, 0, &gNotifyToken) == kNOTIFY_STATUS_OK && gNotifyFd >= 0) {
        dispatch_source_t nsrc = dispatch_source_create(&_dispatch_source_type_read, (uintptr_t)gNotifyFd, 0, (dispatch_queue_t)&_dispatch_main_q);
        dispatch_source_set_event_handler_f(nsrc, onPrefsNotifyFd);
        dispatch_resume(nsrc);
    } else {
        note("notify_register_file_descriptor failed for %s (SIGHUP still active)", PREFS_NOTIFICATION);
    }
    gRunning = 1;
    readInputs();
    runPolicy();
    sensorsTick();
    objc_autoreleasePoolPop(pool);
    CFRunLoopRun();
    return 0;
}
'''

TBD_LIBSYSTEM = """--- !tapi-tbd
tbd-version:     4
targets:         [ arm64-macos ]
install-name:    '/usr/lib/libSystem.B.dylib'
current-version: 1356.0.0
exports:
  - targets:         [ arm64-macos ]
    symbols:         [ ___stack_chk_fail, ___stack_chk_guard, ___stderrp, ___stdoutp,
                       __dispatch_main_q, __dispatch_source_type_read, __dispatch_source_type_signal,
                       _atoi, _clock_gettime_nsec_np, _cos, _dispatch_resume, _dispatch_source_create,
                       _dispatch_source_set_event_handler_f, _dlerror, _dlopen, _fprintf, _free,
                       _malloc, _memcpy, _notify_cancel, _notify_register_file_descriptor, _openlog,
                       _printf, _puts, _read, _signal, _sin, _snprintf, _strcmp, _strlen, _strncmp,
                       _strtol, _strtoul, _sysctlbyname, _syslog, _vsnprintf ]
...
"""

TBD_OBJC = """--- !tapi-tbd
tbd-version:     4
targets:         [ arm64-macos ]
install-name:    '/usr/lib/libobjc.A.dylib'
current-version: 228.0.0
exports:
  - targets:         [ arm64-macos ]
    symbols:         [ _class_getClassMethod, _class_getInstanceMethod, _method_getTypeEncoding,
                       _objc_autoreleasePoolPop, _objc_autoreleasePoolPush, _objc_getClass,
                       _objc_msgSend, _objc_release, _objc_retain, _object_getClass, _sel_registerName ]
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
    symbols:         [ _CFAbsoluteTimeGetCurrent, _CFBooleanGetTypeID, _CFBooleanGetValue,
                       _CFDictionaryGetValue, _CFGetTypeID, _CFNumberCreate, _CFNumberGetTypeID,
                       _CFNumberGetValue, _CFPreferencesAppSynchronize, _CFPreferencesGetAppBooleanValue,
                       _CFPreferencesGetAppIntegerValue, _CFRelease, _CFRunLoopAddSource,
                       _CFRunLoopAddTimer, _CFRunLoopGetMain, _CFRunLoopRun, _CFRunLoopRunInMode,
                       _CFRunLoopTimerCreate, _CFRunLoopTimerSetNextFireDate,
                       _CFStringCreateWithCString, _CFStringGetCString, _CFStringGetTypeID,
                       _kCFAllocatorDefault, _kCFRunLoopDefaultMode ]
...
"""

TBD_CG = """--- !tapi-tbd
tbd-version:     4
targets:         [ arm64-macos ]
install-name:    '/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics'
current-version: 1965.1.4
compatibility-version: 64.0.0
exports:
  - targets:         [ arm64-macos ]
    symbols:         [ _CGColorSpaceCreateWithName, _CGColorSpaceRelease,
                       _CGDataProviderCreateWithData, _CGDataProviderRelease,
                       _CGDisplayBounds, _CGDisplayIsAsleep, _CGDisplayIsBuiltin,
                       _CGDisplayModelNumber, _CGDisplayRegisterReconfigurationCallback,
                       _CGDisplayRotation, _CGDisplayVendorNumber, _CGGetOnlineDisplayList,
                       _CGImageCreate, _CGImageRelease, _CGMainDisplayID,
                       _CGSessionCopyCurrentDictionary, _kCGColorSpaceSRGB ]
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
                       _IORegistryEntryCreateCFProperty, _IORegistryEntrySetCFProperty,
                       _IOServiceAddInterestNotification, _IOServiceAddMatchingNotification,
                       _IOServiceMatching, _kIOMainPortDefault ]
...
"""


def run(cmd):
    cmd = [str(x) for x in cmd]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print('FAILED:', ' '.join(cmd))
        print('STDOUT:', r.stdout)
        print('STDERR:', r.stderr)
        sys.exit(r.returncode)
    return r


def main():
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    STUBS_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Generate ErhaiSensorsBoard.h for AutoRotate / SensorsPolicy
    board_hdr = BUILD_DIR / 'ErhaiSensorsBoard.h'
    run([sys.executable, SENSORS / 'board-header.py', ONEPLUS / 'boards/erhai/board.toml', board_hdr])
    print(f'Generated {board_hdr}')

    # 2. Run upstream host unit tests (auto_host.c) to verify policy parity
    host_bin = BUILD_DIR / 'auto_host'
    run([
        CLANG, '-Wall', '-Wextra', '-O2',
        '-I', AUTO_DIR, '-I', POLICY_DIR, '-I', POLICY_DIR / 'tests', '-I', COMMON_INC, '-I', BUILD_DIR,
        AUTO_DIR / 'tests/auto_host.c',
        AUTO_DIR / 'AutoRotate.c',
        AUTO_DIR / 'AutoStream.c',
        POLICY_DIR / 'SensorsPolicy.c',
        POLICY_DIR / 'SensorsOrient.c',
        POLICY_DIR / 'SensorsFixed.c',
        '-o', host_bin,
    ])
    hr = run([host_bin])
    print('Host test auto_host PASS:', (hr.stdout + hr.stderr).strip().splitlines()[-1])

    # 3. Write .tbd stubs & sm8750-rotated.c
    tbd_sys = STUBS_DIR / 'libSystem.B.tbd'
    tbd_objc = STUBS_DIR / 'libobjc.A.tbd'
    tbd_cf = STUBS_DIR / 'CoreFoundation.tbd'
    tbd_cg = STUBS_DIR / 'CoreGraphics.tbd'
    tbd_io = STUBS_DIR / 'IOKit.tbd'
    tbd_sys.write_text(TBD_LIBSYSTEM)
    tbd_objc.write_text(TBD_OBJC)
    tbd_cf.write_text(TBD_CF)
    tbd_cg.write_text(TBD_CG)
    tbd_io.write_text(TBD_IOKIT)

    src_c = USER_OUT / 'sm8750-rotated.c'
    src_c.write_text(SM8750_ROTATED_C)

    # 4. Cross-compile all 5 units to arm64-apple-macos14.0
    common_cc = [
        CLANG, '-target', 'arm64-apple-macos14.0',
        '-nostdinc', '-isystem', CLANG_BUILTIN_INC, '-fno-builtin',
        '-Wall', '-Wextra', '-Werror', '-O2', '-fno-stack-protector',
        '-I', AUTO_DIR, '-I', POLICY_DIR, '-I', COMMON_INC, '-I', BUILD_DIR,
    ]
    sources = [
        src_c,
        AUTO_DIR / 'AutoRotate.c',
        POLICY_DIR / 'SensorsPolicy.c',
        POLICY_DIR / 'SensorsOrient.c',
        POLICY_DIR / 'SensorsFixed.c',
    ]
    objs = []
    for s in sources:
        o = BUILD_DIR / (s.stem + '.o')
        run([*common_cc, '-c', s, '-o', o])
        objs.append(o)
        print(f'Compiled {o.name} ({o.stat().st_size} B)')

    # 5. Link & ad-hoc sign
    out_bin = USER_OUT / 'sm8750-rotated'
    run([
        LD64, '-arch', 'arm64', '-platform_version', 'macos', '14.0', '26.1',
        '-adhoc_codesign', '-o', out_bin, *objs,
        tbd_io, tbd_cg, tbd_cf, tbd_objc, tbd_sys,
    ])
    out_bin.chmod(0o755)
    print(f'\nLinked & ad-hoc signed {out_bin} ({out_bin.stat().st_size} B)')

    # 6. Verify dylibs, undefined symbols, and 20-byte TrustCache CDHash
    otool_out = run([OTOOL, '-L', out_bin]).stdout
    print('\n=== otool -L ===\n' + otool_out.strip())
    nm_out = run([NM, '-u', out_bin]).stdout
    print(f'\n=== nm -u ({len(nm_out.splitlines())} symbols) ===')
    print(nm_out.strip())

    import runpy
    tc = runpy.run_path(str(ONEPLUS / 'tools/build-support/trustcache.py'))
    digest = tc['cdhash'](out_bin)
    assert digest and len(digest) == 20, f'Invalid CDHash: {digest!r}'
    print(f'\nTRUSTCACHE CDHASH OK: {digest.hex()}')


if __name__ == '__main__':
    main()

