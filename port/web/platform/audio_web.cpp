#include "ntr/audio.h"
#include "ntr/fs.h"
#include "ntr/sdat.h"
#include "ntr/pause_music.h"
#include "ntr/remastered_music.h"
#include <emscripten.h>
#include <cstring>
#include <map>
#include <memory>
#include <vector>

namespace ntr {
namespace {

constexpr unsigned rate = 32768;
constexpr unsigned max_frames = 4096;

struct State {
    struct EffectInfo { unsigned archive, id; uint64_t stop_tick; };
    SdatEngine engine{rate};
    PauseMusic pause_music{engine};
    std::map<uint32_t, bool> music;
    std::map<uint32_t, EffectInfo> effects;
    std::map<uint32_t, uint64_t> long_refs;
    uint64_t game_ticks = 0;
    int16_t buffer[max_frames * 2]{};
    bool ready = false;
};

State *state = nullptr;

void sweep() {
    for (auto it = state->music.begin(); it != state->music.end();) {
        if (!state->engine.active(it->first)) {
            if (!it->second) state->effects.erase(it->first);
            it = state->music.erase(it);
        } else ++it;
    }
}

uint32_t start_effect(unsigned group, unsigned id, int bank, unsigned max_game_ticks, uint32_t key, const AudioPosition *position = nullptr) {
    if (!audio_ready()) return 0;
    const auto voice = state->engine.play_effect(group, id, bank, key);
    if (voice) {
        state->music[voice] = false;
        state->effects[voice] = {group, id, max_game_ticks ? state->game_ticks + max_game_ticks : 0};
        if (position) state->engine.effect_position(voice, *position);
    }
    return voice;
}

}

bool audio_open() {
    if (state) return state->ready;
    const int id = fs_id_by_path("data/sound_data.sdat");
    const int bytes = fs_size(id);
    if (bytes <= 0 || bytes > 64 * 1024 * 1024) return false;
    std::vector<uint8_t> archive(bytes);
    auto s = std::make_unique<State>();
    if (fs_read(id, archive.data(), bytes) != bytes || !s->engine.load(archive.data(), archive.size())) return false;
    s->ready = true;
    state = s.release();
    return true;
}

void audio_close() {
    delete state;
    state = nullptr;
}

bool audio_ready() { return state && state->ready; }
void audio_set_layout(AudioLayout) {}
AudioOutput audio_output_status() { return audio_ready() ? AudioOutput::Stereo : AudioOutput::Silent; }
void audio_set_remastered_music(bool) {}

uint32_t audio_sequence(uint32_t key, unsigned id) {
    if (!audio_ready()) return 0;
    const auto voice = state->engine.play_sequence(id, key);
    if (voice) {
        state->music[voice] = true;
        state->pause_music.music_started(voice);
    }
    return voice;
}

uint32_t audio_effect(unsigned group, unsigned id, int bank, uint32_t key) { return start_effect(group, id, bank, 0, key); }
uint32_t audio_effect_at(unsigned group, unsigned id, int bank, AudioPosition position) { return start_effect(group, id, bank, 0, 0, &position); }
uint32_t audio_effect_timed(unsigned group, unsigned id, int bank, unsigned max_game_ticks) { return start_effect(group, id, bank, max_game_ticks, 0); }

void audio_stop_effect(unsigned group, unsigned id, int fade_game_ticks) {
    if (!audio_ready()) return;
    for (auto it = state->effects.begin(); it != state->effects.end();) {
        if (it->second.archive != group || it->second.id != id) { ++it; continue; }
        state->engine.stop(it->first, fade_game_ticks);
        if (fade_game_ticks <= 0) { state->music.erase(it->first); it = state->effects.erase(it); }
        else { it->second.stop_tick = 0; ++it; }
    }
}

bool audio_active(uint32_t key) { return audio_ready() && state->engine.active(key); }

uint32_t audio_long_effect(uint32_t key, unsigned group, unsigned id, int bank, const AudioPosition *position) {
    if (!audio_ready()) return 0;
    if (!state->engine.active(key)) key = state->engine.play_effect(group, id, bank);
    if (key) { state->long_refs[key] = state->game_ticks; state->music[key] = false; }
    if (key && position) state->engine.effect_position(key, *position);
    return key;
}

void audio_tick() {
    if (!audio_ready()) return;
    ++state->game_ticks;
    state->engine.tick();
    for (auto it = state->effects.begin(); it != state->effects.end();) {
        if (it->second.stop_tick && state->game_ticks >= it->second.stop_tick) {
            state->engine.stop(it->first, 4); it->second.stop_tick = 0; ++it; continue;
        }
        if (!state->engine.active(it->first)) { state->music.erase(it->first); it = state->effects.erase(it); }
        else ++it;
    }
    for (auto it = state->long_refs.begin(); it != state->long_refs.end();) {
        if (!state->engine.active(it->first) || state->game_ticks - it->second > 2) {
            state->engine.stop(it->first); state->music.erase(it->first); it = state->long_refs.erase(it);
        } else ++it;
    }
}

void audio_stop(uint32_t key, int frames) {
    if (!audio_ready()) return;
    state->engine.stop(key, frames);
    if (frames <= 0) state->music.erase(key);
}
void audio_volume(uint32_t key, int volume, int frames) { if (audio_ready()) state->engine.volume(key, volume, frames); }
void audio_pan(uint32_t key, int pan) { if (audio_ready()) state->engine.pan(key, pan); }
void audio_pause_music(bool pause) {
    if (!audio_ready()) return;
    for (auto pair : state->music) if (pair.second) state->engine.pause(pair.first, pause);
}
void audio_set_pause_menu(bool paused, bool rec_room_music) {
    if (!audio_ready()) return;
    const bool requested = paused && rec_room_music;
    if (requested == state->pause_music.requested()) return;
    std::vector<uint32_t> music;
    for (auto pair : state->music) if (pair.second) music.push_back(pair.first);
    state->pause_music.update(requested, music);
}
void audio_pause_player(unsigned player, bool pause) { if (audio_ready()) state->engine.pause_player(player, pause); }
void audio_stop_player(unsigned player, int frames) { if (audio_ready()) state->engine.stop_player(player, frames); }
void audio_stop_all() {
    if (!audio_ready()) return;
    state->pause_music.reset();
    state->engine.stop_all();
    state->music.clear();
    state->effects.clear();
    state->long_refs.clear();
}

RemasteredLoad load_remastered_track(unsigned) { return {}; }

}

extern "C" EMSCRIPTEN_KEEPALIVE int16_t *pc_audio_render(int frames) {
    using namespace ntr;
    if (!audio_ready() || frames <= 0 || frames > int(max_frames)) return nullptr;
    state->engine.render(state->buffer, unsigned(frames), AudioLayout::Stereo);
    sweep();
    return state->buffer;
}

extern "C" EMSCRIPTEN_KEEPALIVE int pc_audio_rate() { return int(ntr::rate); }
