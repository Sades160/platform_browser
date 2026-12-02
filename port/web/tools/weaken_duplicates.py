import collections
import os
import pathlib
import sys

WEAK = 0x1
LOCAL = 0x2
UNDEFINED = 0x10
EXPLICIT_NAME = 0x40


def leb(data, pos):
    result = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7f) << shift
        shift += 7
        if not byte & 0x80:
            return result, pos


def symbols(data):
    if data[:4] != b'\0asm':
        return []
    pos = 8
    out = []
    while pos < len(data):
        section = data[pos]
        size, body = leb(data, pos + 1)
        end = body + size
        if section == 0:
            name_len, cursor = leb(data, body)
            name = data[cursor:cursor + name_len]
            cursor += name_len
            if name == b'linking':
                _, cursor = leb(data, cursor)
                while cursor < end:
                    kind = data[cursor]
                    length, payload = leb(data, cursor + 1)
                    if kind == 8:
                        count, p = leb(data, payload)
                        for _ in range(count):
                            sym_kind = data[p]
                            flag_pos = p + 1
                            flags, p = leb(data, flag_pos)
                            name = None
                            if sym_kind in (0, 2, 4, 5):
                                _, p = leb(data, p)
                                if not flags & UNDEFINED or flags & EXPLICIT_NAME:
                                    n, p = leb(data, p)
                                    name = data[p:p + n].decode('utf-8', 'replace')
                                    p += n
                            elif sym_kind == 1:
                                n, p = leb(data, p)
                                name = data[p:p + n].decode('utf-8', 'replace')
                                p += n
                                if not flags & UNDEFINED:
                                    for _ in range(3):
                                        _, p = leb(data, p)
                            elif sym_kind == 3:
                                _, p = leb(data, p)
                            out.append((name, sym_kind, flags, flag_pos))
                    cursor = payload + length
        pos = end
    return out


def rank(path, build):
    text = str(path)
    if '/sm64ds_pc.dir/pc-boot-src/' in text or '/platform_browser/src/' in text:
        return 0
    if '/host-src/' in text:
        return 1
    if '/web-asm/' in text:
        return 3
    return 2


def archive_members(path):
    data = path.read_bytes()
    members = []
    if data[:8] != b'!<arch>\n':
        return data, members
    pos = 8
    while pos + 60 <= len(data):
        size = int(data[pos + 48:pos + 58].decode().strip() or 0)
        start = pos + 60
        if data[start:start + 4] == b'\0asm':
            members.append((start, size))
        pos = start + size + (size & 1)
    return data, members


def main():
    build = pathlib.Path(sys.argv[1]).resolve()
    units = []
    for obj in sorted((build / 'CMakeFiles/sm64ds_pc.dir').rglob('*.o')) + sorted((build / 'CMakeFiles/ntr.dir').rglob('*.o')):
        units.append((obj, 0, None))
    archives = {}
    for archive in []:
        data, members = archive_members(archive)
        archives[archive] = bytearray(data)
        for start, size in members:
            units.append((archive, start, size))
    table = {}
    owners = collections.defaultdict(list)
    for unit in units:
        path, start, size = unit
        data = archives[path][start:start + size] if size is not None else path.read_bytes()
        entries = symbols(bytes(data))
        table[unit] = (data, entries)
        for name, kind, flags, _ in entries:
            if name and kind in (0, 1) and not flags & (UNDEFINED | LOCAL) and not flags & WEAK:
                owners[name].append(unit)
    weaken = collections.defaultdict(set)
    for name, objs in owners.items():
        if len(objs) < 2:
            continue
        keep = min(objs, key=lambda u: (rank(u[0], build), str(u[0]), u[1]))
        for unit in objs:
            if unit != keep:
                weaken[unit].add(name)
    total = 0
    touched = set()
    for unit, names in weaken.items():
        path, start, size = unit
        data, entries = table[unit]
        patched = bytearray(data)
        for name, kind, flags, flag_pos in entries:
            if name in names and kind in (0, 1) and not flags & (UNDEFINED | LOCAL | WEAK):
                patched[flag_pos] |= LOCAL
                total += 1
        if size is None:
            stat = path.stat()
            path.write_bytes(bytes(patched))
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        else:
            archives[path][start:start + size] = patched
            touched.add(path)
    for path in touched:
        stat = path.stat()
        path.write_bytes(bytes(archives[path]))
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    print(f'weakened={total} units={len(weaken)}')


if __name__ == '__main__':
    main()
