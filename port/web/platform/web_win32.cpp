#include <windows.h>
#include <cstdio>
#include <emscripten.h>

EM_JS(void, web_js_message_box, (const char *text, const char *title), {
    var t = UTF8ToString(title), m = UTF8ToString(text);
    if (Module.onMessage) Module.onMessage(t, m); else console.error(t + ': ' + m);
});

extern "C" {
void *pc_web_current_fiber(void) { return nullptr; }
int pc_web_is_fiber(void) { return 0; }
void *pc_web_create_fiber(size_t, LPFIBER_START_ROUTINE, void *) { std::fprintf(stderr, "[web] guest thread requested\n"); return nullptr; }
void pc_web_switch_fiber(void *) {}
void *pc_web_convert_thread(void *) { return nullptr; }
void pc_web_delete_fiber(void *) {}
void pc_web_message_box(const char *text, const char *title) { web_js_message_box(text ? text : "", title ? title : ""); }
}

extern "C" void pc_web_message_update(void *self) __asm__("_ZN7Message6UpdateEv");
struct MessageUpdateProxy { void Update(); };
void MessageUpdateProxy::Update() { pc_web_message_update(this); }
