#pragma once
#include <cstdint>

namespace ntr {
bool web_host_should_present(uint64_t frame);
void web_host_wait_for_tick(bool presented);
[[noreturn]] void web_host_halt(uint64_t frame);
}
