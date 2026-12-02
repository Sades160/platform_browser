#include "ntr/audio.h"
#include "ntr/remastered_music.h"

namespace ntr {

static bool g_audio_ready = false;
static AudioLayout g_layout = AudioLayout::Stereo;

bool audio_open() { g_audio_ready = true; return true; }
void audio_close() { g_audio_ready = false; }
bool audio_ready() { return g_audio_ready; }
void audio_set_layout(AudioLayout layout) { g_layout = layout; }
AudioOutput audio_output_status() { return AudioOutput::Silent; }
void audio_set_remastered_music(bool) {}
uint32_t audio_sequence(uint32_t key, unsigned) { return key; }
uint32_t audio_effect(unsigned, unsigned, int, uint32_t key) { return key; }
uint32_t audio_effect_at(unsigned, unsigned, int, AudioPosition) { return 0; }
uint32_t audio_effect_timed(unsigned, unsigned, int, unsigned) { return 0; }
void audio_stop_effect(unsigned, unsigned, int) {}
uint32_t audio_long_effect(uint32_t key, unsigned, unsigned, int, const AudioPosition *) { return key; }
void audio_tick() {}
bool audio_active(uint32_t) { return false; }
void audio_stop(uint32_t, int) {}
void audio_volume(uint32_t, int, int) {}
void audio_pause_music(bool) {}
void audio_set_pause_menu(bool, bool) {}
void audio_pause_player(unsigned, bool) {}
void audio_stop_player(unsigned, int) {}
void audio_stop_all() {}

RemasteredLoad load_remastered_track(unsigned) { return {}; }

}
