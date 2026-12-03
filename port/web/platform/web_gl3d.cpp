#include "ntr/gx.h"
#include "ntr/ppu.h"
#include "ntr/texture.h"
#include <emscripten.h>
#include <emscripten/html5.h>
#include <GLES3/gl3.h>
#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <unordered_map>
#include <vector>

namespace ntr {
namespace {

EM_JS(void, web_gl3d_make_canvas, (), {
    if (document.getElementById('gl3d')) return;
    const c = document.createElement('canvas');
    c.id = 'gl3d';
    c.width = 256;
    c.height = 192;
    c.style.display = 'none';
    document.body.appendChild(c);
});

struct Vertex { float x, y, z, w, b, g, r, t, ww, u, v; };

struct State {
    GLuint tex;
    GLuint sampler;
    int alpha, pixel_pass, mode, polygon;
    GLenum prim;
    uint8_t depth_test, depth_mask, blend, color_mask;
    GLenum depth_func;
    GLuint stencil_mask;
    GLenum stencil_func;
    GLint stencil_ref;
    GLuint stencil_func_mask;
    GLenum op_fail, op_zfail, op_pass;
    uint8_t clear_stencil;
    uint8_t pad[3];
};

struct Run { State s; GLint first; GLsizei count; };

struct Key {
    const uint32_t *ptr; int w, h; uint64_t hash;
    bool operator==(const Key &o) const { return ptr == o.ptr && w == o.w && h == o.h && hash == o.hash; }
};
struct KeyHash {
    size_t operator()(const Key &k) const {
        return std::hash<uint64_t>()(reinterpret_cast<uintptr_t>(k.ptr) ^ (k.hash * 0x9e3779b97f4a7c15ull) ^ (uint64_t(k.w) << 40) ^ (uint64_t(k.h) << 52));
    }
};
struct Tex { GLuint id; bool partial; uint32_t used; };

EMSCRIPTEN_WEBGL_CONTEXT_HANDLE context = 0;
bool failed = false;
GLuint program = 0, vbo = 0, vao = 0, base_tex = 0, white_tex = 0;
GLuint samplers[9] = {};
GLint u_polygon = -1, u_alpha = -1, u_pass = -1, u_mode = -1, u_toon = -1, u_highlight = -1;
std::unordered_map<Key, Tex, KeyHash> cache;
uint32_t frame_counter = 0;
std::vector<Vertex> vertices;
std::vector<Run> runs;

const char *vs_src = R"(#version 300 es
layout(location=0) in vec4 a_pos;
layout(location=1) in vec4 a_col;
layout(location=2) in float a_ww;
layout(location=3) in vec2 a_uv;
out vec4 v_col;
out float v_ww;
out vec2 v_uv;
void main(){gl_Position=vec4(a_pos.x,-a_pos.y,a_pos.z,a_pos.w);v_col=a_col;v_ww=a_ww;v_uv=a_uv;}
)";

const char *fs_src = R"(#version 300 es
precision highp float;
uniform sampler2D image;
uniform int polygon,alpha_value,pixel_pass,texture_mode,highlight;
uniform vec3 toon[32];
in vec4 v_col;
in float v_ww;
in vec2 v_uv;
out vec4 o;
void main(){
    vec4 t=texture(image,v_uv);
    vec4 color=v_col/v_ww;
    if(polygon==0){o=vec4(t.rgb,1.0);return;}
    float a=texture_mode==1?float(alpha_value):floor(((floor(t.a*31.0+0.5)+1.0)*(float(alpha_value)+1.0)-1.0)/32.0);
    if(a<0.5||(pixel_pass==1&&a<30.5)||(pixel_pass==2&&a>30.5))discard;
    vec3 c=texture_mode==1?mix(color.rgb,t.rgb,t.a):t.rgb*color.rgb;
    if(texture_mode==2){
        int intensity=clamp(int(floor(color.a+0.0001)),0,511);
        vec3 shade=toon[intensity>>4];
        c=highlight!=0?clamp(t.rgb*(float(intensity>>3)/63.0)+shade,0.0,1.0):t.rgb*shade;
    }
    o=vec4(c,(a+1.0)/32.0);
}
)";

GLuint compile(GLenum type, const char *src) {
    GLuint s = glCreateShader(type);
    glShaderSource(s, 1, &src, nullptr);
    glCompileShader(s);
    GLint ok = 0;
    glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
    if (!ok) { glDeleteShader(s); return 0; }
    return s;
}

GLuint make_texture(const void *pixels, int w, int h) {
    GLuint id = 0;
    glGenTextures(1, &id);
    glBindTexture(GL_TEXTURE_2D, id);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    return id;
}

bool open() {
    if (context) return true;
    if (failed) return false;
    failed = true;
    const char *off = std::getenv("SM64DS_WEB_SOFTWARE3D");
    if (off && off[0] == '1') return false;
    web_gl3d_make_canvas();
    EmscriptenWebGLContextAttributes attr;
    emscripten_webgl_init_context_attributes(&attr);
    attr.majorVersion = 2;
    attr.minorVersion = 0;
    attr.alpha = false;
    attr.depth = true;
    attr.stencil = true;
    attr.antialias = false;
    attr.premultipliedAlpha = false;
    attr.preserveDrawingBuffer = false;
    attr.powerPreference = EM_WEBGL_POWER_PREFERENCE_LOW_POWER;
    context = emscripten_webgl_create_context("#gl3d", &attr);
    if (context <= 0) { context = 0; return false; }
    emscripten_webgl_make_context_current(context);
    GLuint vs = compile(GL_VERTEX_SHADER, vs_src), fs = compile(GL_FRAGMENT_SHADER, fs_src);
    if (!vs || !fs) { emscripten_webgl_destroy_context(context); context = 0; return false; }
    program = glCreateProgram();
    glAttachShader(program, vs);
    glAttachShader(program, fs);
    glLinkProgram(program);
    glDeleteShader(vs);
    glDeleteShader(fs);
    GLint linked = 0;
    glGetProgramiv(program, GL_LINK_STATUS, &linked);
    if (!linked) { emscripten_webgl_destroy_context(context); context = 0; return false; }
    glUseProgram(program);
    glUniform1i(glGetUniformLocation(program, "image"), 0);
    u_polygon = glGetUniformLocation(program, "polygon");
    u_alpha = glGetUniformLocation(program, "alpha_value");
    u_pass = glGetUniformLocation(program, "pixel_pass");
    u_mode = glGetUniformLocation(program, "texture_mode");
    u_toon = glGetUniformLocation(program, "toon");
    u_highlight = glGetUniformLocation(program, "highlight");
    glGenVertexArrays(1, &vao);
    glBindVertexArray(vao);
    glGenBuffers(1, &vbo);
    glBindBuffer(GL_ARRAY_BUFFER, vbo);
    const GLsizei stride = sizeof(Vertex);
    glEnableVertexAttribArray(0);
    glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, stride, reinterpret_cast<void *>(offsetof(Vertex, x)));
    glEnableVertexAttribArray(1);
    glVertexAttribPointer(1, 4, GL_FLOAT, GL_FALSE, stride, reinterpret_cast<void *>(offsetof(Vertex, b)));
    glEnableVertexAttribArray(2);
    glVertexAttribPointer(2, 1, GL_FLOAT, GL_FALSE, stride, reinterpret_cast<void *>(offsetof(Vertex, ww)));
    glEnableVertexAttribArray(3);
    glVertexAttribPointer(3, 2, GL_FLOAT, GL_FALSE, stride, reinterpret_cast<void *>(offsetof(Vertex, u)));
    glGenSamplers(9, samplers);
    const GLenum modes[3] = {GL_CLAMP_TO_EDGE, GL_REPEAT, GL_MIRRORED_REPEAT};
    for (int s = 0; s < 3; ++s)
        for (int t = 0; t < 3; ++t) {
            GLuint id = samplers[s * 3 + t];
            glSamplerParameteri(id, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
            glSamplerParameteri(id, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
            glSamplerParameteri(id, GL_TEXTURE_WRAP_S, modes[s]);
            glSamplerParameteri(id, GL_TEXTURE_WRAP_T, modes[t]);
        }
    const uint32_t white = 0xffffffffu;
    white_tex = make_texture(&white, 1, 1);
    base_tex = make_texture(nullptr, SCREEN_W, SCREEN_H);
    glBlendFuncSeparate(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
    glPixelStorei(GL_PACK_ALIGNMENT, 4);
    glPixelStorei(GL_UNPACK_ALIGNMENT, 4);
    failed = false;
    return true;
}

void evict() {
    if (cache.size() < 1536) return;
    for (auto it = cache.begin(); it != cache.end();) {
        if (frame_counter - it->second.used > 120) { glDeleteTextures(1, &it->second.id); it = cache.erase(it); }
        else ++it;
    }
    if (cache.size() >= 1536) {
        for (auto &e : cache) glDeleteTextures(1, &e.second.id);
        cache.clear();
    }
}

Tex *resolve(const GxTriangle &t) {
    static Tex white;
    if (!t.tex || t.tw <= 0 || t.th <= 0) { white = {white_tex, false, frame_counter}; return &white; }
    TexturePixelsInfo info = t.pixels_info;
    if (!info.immutable || !info.key) info = texture_pixels_info(t.tex, t.tw, t.th);
    Key key{t.tex, t.tw, t.th, info.key};
    auto it = cache.find(key);
    if (it != cache.end()) { it->second.used = frame_counter; return &it->second; }
    Tex tex{make_texture(t.tex, t.tw, t.th), info.partial_alpha, frame_counter};
    return &cache.emplace(key, tex).first->second;
}

GLuint sampler_for(uint8_t address) {
    const int s = !(address & 1) ? 0 : (address & 4) ? 2 : 1;
    const int t = !(address & 2) ? 0 : (address & 8) ? 2 : 1;
    return samplers[s * 3 + t];
}

void push_vertex(const GxVertex &a, const GxTriangle &t, int tw, int th) {
    const float w = a.w;
    float x = a.clip_x * t.viewport_w / SCREEN_W + w * (2.0f * t.viewport_x / SCREEN_W + float(t.viewport_w) / SCREEN_W - 1);
    float y = a.clip_y * t.viewport_h / SCREEN_H + w * (1 - 2.0f * t.viewport_y / SCREEN_H - float(t.viewport_h) / SCREEN_H);
    const float aw = std::fabs(w);
    x = std::clamp(x, -aw, aw);
    y = std::clamp(y, -aw, aw);
    const float z = std::clamp(a.clip_z, -aw, aw);
    const float b = float(a.color & 255) / 255, g = float((a.color >> 8) & 255) / 255, r = float((a.color >> 16) & 255) / 255;
    vertices.push_back({x, y, z, w, b * w, g * w, r * w, a.toon_intensity * w, w,
                        tw > 0 ? a.u / tw : 0, th > 0 ? a.v / th : 0});
}

void add_run(const State &s, GLint first, GLsizei count) {
    if (!runs.empty() && !s.clear_stencil && std::memcmp(&runs.back().s, &s, sizeof(State)) == 0 &&
        runs.back().first + runs.back().count == first) {
        runs.back().count += count;
        return;
    }
    runs.push_back({s, first, count});
}

void apply(const State &s, const State *prev) {
    if (s.clear_stencil) {
        glStencilMask(0x40);
        glClearStencil(0);
        glClear(GL_STENCIL_BUFFER_BIT);
    }
    if (!prev || prev->tex != s.tex) glBindTexture(GL_TEXTURE_2D, s.tex);
    if (!prev || prev->sampler != s.sampler) glBindSampler(0, s.sampler);
    if (!prev || prev->polygon != s.polygon) glUniform1i(u_polygon, s.polygon);
    if (!prev || prev->alpha != s.alpha) glUniform1i(u_alpha, s.alpha);
    if (!prev || prev->pixel_pass != s.pixel_pass) glUniform1i(u_pass, s.pixel_pass);
    if (!prev || prev->mode != s.mode) glUniform1i(u_mode, s.mode);
    if (!prev || prev->depth_test != s.depth_test) { if (s.depth_test) glEnable(GL_DEPTH_TEST); else glDisable(GL_DEPTH_TEST); }
    if (!prev || prev->depth_func != s.depth_func) glDepthFunc(s.depth_func);
    if (!prev || prev->depth_mask != s.depth_mask) glDepthMask(s.depth_mask ? GL_TRUE : GL_FALSE);
    if (!prev || prev->color_mask != s.color_mask) { const GLboolean c = s.color_mask ? GL_TRUE : GL_FALSE; glColorMask(c, c, c, c); }
    if (!prev || prev->blend != s.blend) { if (s.blend) glEnable(GL_BLEND); else glDisable(GL_BLEND); }
    if (!prev || prev->stencil_mask != s.stencil_mask || s.clear_stencil) glStencilMask(s.stencil_mask);
    if (!prev || prev->stencil_func != s.stencil_func || prev->stencil_ref != s.stencil_ref || prev->stencil_func_mask != s.stencil_func_mask)
        glStencilFunc(s.stencil_func, s.stencil_ref, s.stencil_func_mask);
    if (!prev || prev->op_fail != s.op_fail || prev->op_zfail != s.op_zfail || prev->op_pass != s.op_pass)
        glStencilOp(s.op_fail, s.op_zfail, s.op_pass);
}

}

bool web_gl3d_render(Framebuffer &fb) {
    if (!open()) return false;
    emscripten_webgl_make_context_current(context);
    ++frame_counter;
    evict();
    vertices.clear();
    runs.clear();

    State base{};
    base.tex = base_tex; base.sampler = samplers[0]; base.alpha = 31; base.polygon = 0; base.prim = GL_TRIANGLES;
    base.depth_func = GL_ALWAYS; base.color_mask = 1; base.stencil_mask = 0xff; base.stencil_func = GL_ALWAYS;
    base.stencil_func_mask = 0xff; base.op_fail = base.op_zfail = base.op_pass = GL_KEEP;
    const float quad[6][2] = {{-1, -1}, {1, -1}, {-1, 1}, {-1, 1}, {1, -1}, {1, 1}};
    for (auto &q : quad) vertices.push_back({q[0], q[1], 0, 1, 1, 1, 1, 511, 1, (q[0] + 1) * 0.5f, (1 - q[1]) * 0.5f});
    add_run(base, 0, 6);

    size_t count = 0;
    const GxTriangle *source = gx_display_polygons(count);
    struct Draw { const GxTriangle *t; Tex *tex; GLint first; GLsizei count; GLenum prim; };
    std::vector<Draw> draws;
    draws.reserve(count);
    GxVertex clipped[12];
    for (size_t i = 0; i < count; ++i) {
        const GxTriangle &t = source[i];
        const unsigned n = gx_clip_polygon(t, clipped);
        if (n < 3) continue;
        const unsigned alpha = (t.attributes >> 16) & 31;
        Tex *tex = nullptr;
        const GLint first = GLint(vertices.size());
        const int tw = t.tex ? t.tw : 0, th = t.tex ? t.th : 0;
        for (unsigned j = 1; j + 1 < n; ++j) {
            const GxVertex &a = clipped[0], &b = clipped[j], &c = clipped[j + 1];
            const float area = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
            if (std::fabs(area) < 1e-6f || !(t.attributes & (area < 0 ? (1u << 7) : (1u << 6)))) continue;
            if (!tex) tex = resolve(t);
            if (alpha) {
                push_vertex(a, t, tw, th); push_vertex(b, t, tw, th); push_vertex(c, t, tw, th);
            } else {
                push_vertex(a, t, tw, th); push_vertex(b, t, tw, th);
                push_vertex(b, t, tw, th); push_vertex(c, t, tw, th);
                push_vertex(c, t, tw, th); push_vertex(a, t, tw, th);
            }
        }
        const GLsizei used = GLsizei(vertices.size()) - first;
        if (used) draws.push_back({&t, tex, first, used, alpha ? GLenum(GL_TRIANGLES) : GLenum(GL_LINES)});
    }

    bool rendered_shadow = false;
    for (unsigned pass = 0; pass < 2; ++pass)
        for (const Draw &d : draws) {
            const uint32_t attr = d.t->attributes;
            const unsigned mode = (attr >> 4) & 3, id = (attr >> 24) & 63, alpha = (attr >> 16) & 31;
            const bool shadow = mode == 3, translucent = alpha > 0 && alpha < 31;
            const bool partial = mode != 1 && d.tex->partial;
            if (!pass && (shadow || translucent)) continue;
            if (pass && !shadow && !translucent && !partial) continue;
            State s{};
            s.tex = d.tex->id; s.sampler = sampler_for(d.t->texture_address);
            s.alpha = alpha ? int(alpha) : 31;
            s.pixel_pass = shadow ? 0 : (partial && !translucent ? (pass ? 2 : 1) : 0);
            s.mode = int(mode); s.polygon = 1; s.prim = d.prim;
            s.depth_test = 1; s.depth_func = (attr & (1u << 14)) ? GL_EQUAL : GL_LESS;
            s.depth_mask = 0; s.color_mask = 1; s.blend = 0;
            s.op_fail = GL_KEEP;
            if (shadow) {
                if (!id) {
                    if (rendered_shadow) { s.clear_stencil = 1; rendered_shadow = false; }
                    s.color_mask = 0; s.blend = 0; s.stencil_mask = 0x40;
                    s.stencil_func = GL_ALWAYS; s.stencil_ref = 0x40; s.stencil_func_mask = 0x40;
                    s.op_zfail = GL_REPLACE; s.op_pass = GL_KEEP;
                    add_run(s, d.first, d.count);
                } else {
                    State a = s;
                    a.depth_test = 0; a.color_mask = 0; a.stencil_mask = 0x40;
                    a.stencil_func = GL_EQUAL; a.stencil_ref = GLint(id); a.stencil_func_mask = 0x3f;
                    a.op_zfail = GL_KEEP; a.op_pass = GL_ZERO;
                    add_run(a, d.first, d.count);
                    State b = s;
                    b.depth_test = 1; b.color_mask = 1; b.blend = 1; b.stencil_mask = 0x7f;
                    b.stencil_func = GL_NOTEQUAL; b.stencil_ref = GLint(id); b.stencil_func_mask = 0x40;
                    b.op_zfail = GL_KEEP; b.op_pass = GL_REPLACE;
                    add_run(b, d.first, d.count);
                    rendered_shadow = true;
                }
            } else {
                s.depth_mask = (!pass || (attr & (1u << 11))) ? 1 : 0;
                s.blend = pass ? 1 : 0;
                s.stencil_mask = 0xbf;
                s.stencil_func = pass ? GL_NOTEQUAL : GL_ALWAYS;
                s.stencil_ref = GLint(pass ? (0x80 | id) : id);
                s.stencil_func_mask = 0xbf;
                s.op_zfail = GL_KEEP; s.op_pass = GL_REPLACE;
                add_run(s, d.first, d.count);
            }
        }

    glViewport(0, 0, SCREEN_W, SCREEN_H);
    glUseProgram(program);
    glBindVertexArray(vao);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, base_tex);
    glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, SCREEN_W, SCREEN_H, GL_RGBA, GL_UNSIGNED_BYTE, fb.px);
    uint32_t toon[32] = {};
    bool highlight = false;
    gx_read_toon_table(toon, highlight);
    float colors[96];
    for (unsigned i = 0; i < 32; ++i) {
        colors[i * 3 + 0] = float(toon[i] & 255) / 255;
        colors[i * 3 + 1] = float((toon[i] >> 8) & 255) / 255;
        colors[i * 3 + 2] = float((toon[i] >> 16) & 255) / 255;
    }
    glUniform3fv(u_toon, 32, colors);
    glUniform1i(u_highlight, highlight ? 1 : 0);
    glBindBuffer(GL_ARRAY_BUFFER, vbo);
    glBufferData(GL_ARRAY_BUFFER, GLsizeiptr(vertices.size() * sizeof(Vertex)), vertices.data(), GL_STREAM_DRAW);
    glEnable(GL_STENCIL_TEST);
    glDepthMask(GL_TRUE);
    glStencilMask(0xff);
    glColorMask(GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE);
    glClearDepthf(1);
    glClearStencil(0);
    glClear(GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
    const State *prev = nullptr;
    for (const Run &r : runs) {
        apply(r.s, prev);
        prev = &r.s;
        glDrawArrays(r.s.prim, r.first, r.count);
    }
    glBindSampler(0, 0);
    glReadPixels(0, 0, SCREEN_W, SCREEN_H, GL_RGBA, GL_UNSIGNED_BYTE, fb.px);
    return true;
}

}
