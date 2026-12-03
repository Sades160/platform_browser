#include "web_host.h"
#include <emscripten.h>
#include <cstdio>

EM_ASYNC_JS(int, web_js_wait_tick, (int presented), {
    const host = Module.webHost || (Module.webHost = { next: 0, lag: 0, skipped: 0 });
    const period = 1000 / 60;
    const now = performance.now();
    if (!host.next) host.next = now + period;
    const behind = now - host.next;
    if (behind > period * 4) {
        host.next = now + period;
        host.lag = 0;
    }
    if (behind > period && host.skipped < (Module.maxFrameSkip | 0)) {
        host.next += period;
        host.skipped++;
        host.lag = 1;
        if ((host.skipped & 3) == 0) await new Promise(r => setTimeout(r, 0));
        return 1;
    }
    host.skipped = 0;
    host.lag = 0;
    await new Promise(resolve => {
        const step = (t) => {
            if (performance.now() >= host.next - 2) resolve();
            else requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
    });
    host.next += period;
    if (performance.now() - host.next > period * 4) host.next = performance.now() + period;
    return 0;
});

EM_JS(void, pc_web_call_ptr1, (void *fn, void *arg), {
    wasmExports["__indirect_function_table"].get(fn)(arg);
});

EM_JS(void, pc_web_call_ptr0, (void *fn), {
    wasmExports["__indirect_function_table"].get(fn)();
});

EM_JS(int, web_js_present_interval, (), {
    return Math.max(1, Module.presentInterval | 0);
});

EM_JS(int, web_js_lagging, (), {
    return Module.webHost && Module.webHost.lag ? 1 : 0;
});

namespace ntr {

bool web_host_should_present(uint64_t frame) {
    if (web_js_lagging()) return false;
    const int interval = web_js_present_interval();
    return interval <= 1 || (frame % static_cast<uint64_t>(interval)) == 0;
}

void web_host_wait_for_tick(bool presented) {
    web_js_wait_tick(presented ? 1 : 0);
}

void web_host_halt(uint64_t frame) {
    std::fprintf(stderr, "[web] game loop stopped after %llu ticks\n", static_cast<unsigned long long>(frame));
    emscripten_force_exit(0);
    for (;;) {}
}

}

#include "ntr/input.h"

extern "C" EMSCRIPTEN_KEEPALIVE void web_set_touch(int down, int x, int y)
{
    if (x < 0) x = 0;
    if (y < 0) y = 0;
    if (x > 255) x = 255;
    if (y > 191) y = 191;
    ntr::input_set_touch(down != 0, static_cast<uint16_t>(x), static_cast<uint16_t>(y));
}
