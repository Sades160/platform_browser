#include <emscripten.h>
#include <cstdint>
#include <cstring>

namespace {
uint32_t g_rgba[256 * 192 * 2];
uint32_t g_previous_top[256 * 192];
uint32_t g_previous_bottom[256 * 192];
bool g_top_valid = false;
bool g_bottom_valid = false;

inline uint32_t to_rgba(uint32_t argb) {
    return 0xff000000u | ((argb & 0xffu) << 16) | (argb & 0xff00u) | ((argb >> 16) & 0xffu);
}
}

EM_JS(void, web_js_blit, (const uint32_t *pixels, int width, int height, int bottom_changed), {
    const view = Module.screenView;
    if (!view) return;
    view.blit(HEAPU8.subarray(pixels, pixels + width * height * 4), width, height, bottom_changed);
});

extern "C" void web_present_screens(const uint32_t *top, const uint32_t *bottom, int width, int height) {
    const int count = width * height;
    if (count > 256 * 192) return;
    const bool top_changed = !g_top_valid || std::memcmp(g_previous_top, top, count * 4) != 0;
    int bottom_changed = !g_bottom_valid || std::memcmp(g_previous_bottom, bottom, count * 4) != 0;
    if (!top_changed && !bottom_changed) return;
    if (top_changed) {
        std::memcpy(g_previous_top, top, count * 4);
        g_top_valid = true;
        for (int i = 0; i < count; ++i) g_rgba[i] = to_rgba(top[i]);
    }
    if (bottom_changed) {
        std::memcpy(g_previous_bottom, bottom, count * 4);
        g_bottom_valid = true;
        for (int i = 0; i < count; ++i) g_rgba[count + i] = to_rgba(bottom[i]);
    }
    web_js_blit(g_rgba, width, height * 2, bottom_changed);
}
