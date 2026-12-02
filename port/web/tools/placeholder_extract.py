import json
import pathlib
import re
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
ARM9_BASE = 0x02004000

PLANTS = {
    'arm9': [
        (0x0205A548, b'\x0c\x10\xb0\xe8'),
        (0x0208EE80, struct.pack('<3I', 0x0201ACA4, 0x0201AB6C, 0x0201ADAC)),
    ],
}


def module_end(delinks):
    bss = re.search(r'^\s*\.bss\s+start:0x([0-9a-fA-F]+)', delinks.read_text(), re.M)
    if bss and 'overlays' in str(delinks):
        return int(bss.group(1), 16)
    ends = [int(m, 16) for m in re.findall(r'^\s*\.(?!bss)\w+\s+start:0x[0-9a-fA-F]+\s+end:0x([0-9a-fA-F]+)', delinks.read_text(), re.M)]
    return max(ends) if ends else 0


def module_start(delinks):
    starts = [int(m, 16) for m in re.findall(r'^\s*\.\w+\s+start:0x([0-9a-fA-F]+)', delinks.read_text(), re.M)]
    return min(starts) if starts else 0


RELOC = re.compile(r'^from:0x([0-9a-fA-F]+) kind:load to:0x([0-9a-fA-F]+)', re.M)


def relocation_plants(path):
    if not path.is_file():
        return []
    return [(int(a, 16), struct.pack('<I', int(b, 16))) for a, b in RELOC.findall(path.read_text())]


def build(size, base, plants):
    image = bytearray(size)
    for address, blob in plants:
        offset = address - base
        if 0 <= offset and offset + len(blob) <= size:
            image[offset:offset + len(blob)] = blob
    return bytes(image)


def apply_plants(out):
    plants = ROOT / 'port/web/romless-plants.json'
    if not plants.is_file():
        return
    for entry in json.loads(plants.read_text()):
        path = out / entry['file']
        data = bytearray(path.read_bytes())
        blob = bytes.fromhex(entry['hex'])
        end = entry['offset'] + len(blob)
        if end > len(data):
            continue
        data[entry['offset']:end] = blob
        path.write_bytes(bytes(data))


def manual_plants(out):
    image_path = out / 'overlays/overlay_0064.bin'
    image = bytearray(image_path.read_bytes())
    base = 0x02115EE0
    for address in struct.unpack_from('<14I', image, 0x0211C198 - base):
        offset = address - base
        if 0 <= offset and offset + 27 <= len(image):
            image[offset:offset + 27] = bytes([1] * 26 + [0xFF])
    image_path.write_bytes(bytes(image))
    arm_path = out / 'arm9_dec.bin'
    arm = bytearray(arm_path.read_bytes())
    start, end = 0x0208EEEC - ARM9_BASE, 0x0208F074 - ARM9_BASE
    count = (end - start) // 4
    for index in range(count):
        first, second = (0, 0) if index == 0 else ((8000, 630) if index == count - 1 else (index, 0))
        struct.pack_into('<HH', arm, start + index * 4, first, second)
    arm_path.write_bytes(bytes(arm))


def main():
    out = ROOT / 'extracted'
    marker = out / 'PLACEHOLDER-NO-ROM'
    if out.exists() and not marker.exists() and any(out.iterdir()):
        sys.exit('extracted/ holds real ROM data; refusing to overwrite it')
    (out / 'overlays').mkdir(parents=True, exist_ok=True)
    marker.write_text('placeholder\n')
    end = module_end(ROOT / 'config/arm9/delinks.txt')
    (out / 'arm9_dec.bin').write_bytes(build(end - ARM9_BASE, ARM9_BASE, relocation_plants(ROOT / 'config/arm9/relocs.txt') + PLANTS['arm9']))
    for directory in sorted((ROOT / 'config/arm9/overlays').glob('ov[0-9][0-9][0-9]')):
        index = int(directory.name[2:])
        delinks = directory / 'delinks.txt'
        start, stop = module_start(delinks), module_end(delinks)
        plants = relocation_plants(directory / 'relocs.txt') + PLANTS.get(directory.name, [])
        (out / f'overlays/overlay_{index:04d}.bin').write_bytes(build(max(stop - start, 0), start, plants))
    apply_plants(out)
    manual_plants(out)
    print(out)


if __name__ == '__main__':
    main()
