#include "SaveData.h"
#include <cstdio>
#include <cstring>
#include <emscripten.h>

EM_JS(int, web_js_save_read, (int slot, char *out, int size), {
    try {
        var text = localStorage.getItem('sm64ds-save-' + slot);
        if (!text) return 2;
        var bin = atob(text);
        if (bin.length !== size) return 1;
        for (var i = 0; i < size; i++) HEAPU8[out + i] = bin.charCodeAt(i);
        return 0;
    } catch (e) { return 1; }
});

EM_JS(int, web_js_save_write, (int slot, const char *data, int size), {
    try {
        var s = '';
        for (var i = 0; i < size; i++) s += String.fromCharCode(HEAPU8[data + i]);
        var key = 'sm64ds-save-' + slot;
        var old = localStorage.getItem(key);
        if (old) localStorage.setItem(key + '-bak', old);
        localStorage.setItem(key, btoa(s));
        if (Module.onSave) Module.onSave(slot);
        return 0;
    } catch (e) { return 1; }
});

EM_JS(void, web_js_save_error, (int writing), {
    var m = writing ? 'Progress could not be saved. Browser storage may be full or blocked.' : 'Saved progress could not be loaded.';
    if (Module.onMessage) Module.onMessage('Save', m); else console.error(m);
});

namespace {
constexpr unsigned max_payload = 0x2e4;
unsigned get32(const unsigned char *p) { return unsigned(p[0]) | unsigned(p[1]) << 8 | unsigned(p[2]) << 16 | unsigned(p[3]) << 24; }
bool valid_payload(const char *p, unsigned n, unsigned slot) {
    if (!p || slot > 3 || n != (slot == 3 ? max_payload : 0x44u)) return false;
    const auto *b = reinterpret_cast<const unsigned char *>(p);
    return get32(b) == (slot == 3 ? 0x30303035u : 0x30303038u) && (slot == 3 || b[0x41] < 4);
}
}

int SaveData::ReadDataFromCart(char *out, u32 size, u32 slot) {
    if (!out || slot > 3 || size != (slot == 3 ? max_payload : 0x44u)) return 1;
    char payload[max_payload];
    const int result = web_js_save_read(int(slot), payload, int(size));
    if (result) return result;
    if (!valid_payload(payload, size, slot)) return 1;
    std::memcpy(out, payload, size);
    return 0;
}

int SaveData::SaveDataToCart(char *data, u32 size, u32 slot) {
    if (!valid_payload(data, size, slot)) return 1;
    return web_js_save_write(int(slot), data, int(size)) ? 1 : 0;
}

void pc_report_save_error() { web_js_save_error(0); }

extern "C" void pc_report_save_write_error() { web_js_save_error(1); }
