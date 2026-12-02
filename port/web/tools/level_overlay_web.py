import argparse
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[3]
RELOC = re.compile(r'from:0x([\da-fA-F]+) kind:load to:0x([\da-fA-F]+) module:overlay(?:s)?\(([^)]+)\)')


def overlay_specs():
    specs = []
    for meta in sorted((ROOT / 'config/arm9/overlays').glob('ov[0-9][0-9][0-9]')):
        ov_id = int(meta.name[2:])
        text = (meta / 'delinks.txt').read_text()
        starts = re.findall(r'^\s*\.[^\s]+\s+start:0x([0-9a-fA-F]+)', text, re.M)
        bss = re.search(r'^\s*\.bss\s+start:0x([0-9a-fA-F]+)\s+end:0x([0-9a-fA-F]+)', text, re.M)
        if not starts or not bss:
            continue
        base = min(int(s, 16) for s in starts)
        bss_start, end = (int(x, 16) for x in bss.groups())
        offsets = set()
        for line in (meta / 'relocs.txt').read_text().splitlines():
            match = RELOC.fullmatch(line.strip())
            if not match or ov_id not in [int(x) for x in match[3].split(',')]:
                continue
            source, target = int(match[1], 16), int(match[2], 16)
            offset = source - base
            if 0 <= offset <= bss_start - base - 4 and base <= target < end:
                offsets.add(offset)
        specs.append((ov_id, base, bss_start - base, end - bss_start, sorted(offsets)))
    return specs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=pathlib.Path, required=True)
    args = parser.parse_args()
    specs = overlay_specs()
    out = ['#include <cstdint>', '#include <cstring>', '#include "hal/level_overlay.h"', 'namespace {',
           'struct WebOverlaySpec { uint32_t id, base, image_size, bss_size; const uint32_t *relocations; size_t relocation_count; };']
    for ov_id, _, _, _, offsets in specs:
        out.append(f'const uint32_t overlay_{ov_id}_relocations[] = {{')
        values = offsets or [0]
        out += ['    ' + ', '.join(f'0x{x:x}u' for x in values[i:i + 8]) + ',' for i in range(0, len(values), 8)]
        out.append('};')
    out.append('const WebOverlaySpec web_overlay_specs[] = {')
    for ov_id, base, size, bss, offsets in specs:
        out.append(f'    {{{ov_id}u, 0x{base:x}u, {size}u, {bss}u, overlay_{ov_id}_relocations, {len(offsets)}u}},')
    out += ['};', '}',
            'PcLevelOverlaySpec pc_level_overlay_specs[PC_LEVEL_COUNT] = {};',
            'extern "C" int web_level_overlay_bind(const uint8_t *arm9, uint32_t arm9_size)',
            '{',
            '    const uint32_t ids_offset = 0x020758c8u - 0x02004000u;',
            '    const uint32_t records_offset = 0x02092208u - 0x02004000u;',
            '    if (records_offset + 52u * 4u > arm9_size || ids_offset + 52u * 4u > arm9_size) return 0;',
            '    int bound = 0;',
            '    for (size_t level = 0; level < PC_LEVEL_COUNT; ++level) {',
            '        uint32_t id, record;',
            '        std::memcpy(&id, arm9 + ids_offset + level * 4u, 4);',
            '        std::memcpy(&record, arm9 + records_offset + level * 4u, 4);',
            '        for (const auto &spec : web_overlay_specs) {',
            '            if (spec.id != id) continue;',
            '            if (record < spec.base || record > spec.base + spec.image_size - 16u) break;',
            '            pc_level_overlay_specs[level] = {spec.id, spec.base, spec.image_size, spec.bss_size, record, spec.relocations, spec.relocation_count};',
            '            ++bound;',
            '            break;',
            '        }',
            '    }',
            '    return bound;',
            '}']
    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = '\n'.join(out) + '\n'
    if not args.out.exists() or args.out.read_text() != text:
        args.out.write_text(text)


if __name__ == '__main__':
    main()
