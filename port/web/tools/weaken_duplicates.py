import re
import collections
import json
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


def self_callers(data, source=None):
    if data[:4] != b'\0asm':
        return set()
    pos = 8
    index = 0
    imported = 0
    bodies = []
    code_index = None
    relocs = []
    syms = []
    while pos < len(data):
        section = data[pos]
        size, body = leb(data, pos + 1)
        end = body + size
        if section == 2:
            count, p = leb(data, body)
            for _ in range(count):
                n, p = leb(data, p)
                p += n
                n, p = leb(data, p)
                p += n
                kind = data[p]
                p += 1
                if kind == 0:
                    imported += 1
                    _, p = leb(data, p)
                elif kind == 1:
                    p += 1
                    flags = data[p]
                    _, p = leb(data, p + 1)
                    if flags & 1:
                        _, p = leb(data, p)
                elif kind == 2:
                    flags = data[p]
                    _, p = leb(data, p + 1)
                    if flags & 1:
                        _, p = leb(data, p)
                elif kind == 3:
                    p += 2
                else:
                    p += 1
                    _, p = leb(data, p)
        if section == 10:
            code_index = index
            count, p = leb(data, body)
            for i in range(count):
                n, q = leb(data, p)
                bodies.append((p - body, q + n - body, imported + i))
                p = q + n
        elif section == 0:
            n, p = leb(data, body)
            name = data[p:p + n]
            p += n
            if name.startswith(b'reloc.'):
                target, p = leb(data, p)
                count, p = leb(data, p)
                for _ in range(count):
                    kind = data[p]
                    offset, p = leb(data, p + 1)
                    sym, p = leb(data, p)
                    if kind in (3, 4, 5, 8, 9, 11, 14, 15, 16, 17, 21, 22, 23, 25):
                        _, p = leb(data, p)
                    if kind == 0:
                        relocs.append((target, offset, sym))
            elif name == b'linking':
                _, p = leb(data, p)
                while p < end:
                    kind = data[p]
                    length, payload = leb(data, p + 1)
                    if kind == 8:
                        count, q = leb(data, payload)
                        for _ in range(count):
                            sym_kind = data[q]
                            flags, q = leb(data, q + 1)
                            entry = None
                            if sym_kind in (0, 2, 4, 5):
                                idx, q = leb(data, q)
                                nm = None
                                if not flags & UNDEFINED or flags & EXPLICIT_NAME:
                                    n2, q = leb(data, q)
                                    nm = data[q:q + n2].decode('utf-8', 'replace')
                                    q += n2
                                entry = (sym_kind, idx, nm)
                            elif sym_kind == 1:
                                n2, q = leb(data, q)
                                q += n2
                                if not flags & UNDEFINED:
                                    for _ in range(3):
                                        _, q = leb(data, q)
                            elif sym_kind == 3:
                                _, q = leb(data, q)
                            syms.append(entry)
                    p = payload + length
        index += 1
        pos = end
    out = set()
    calls = collections.defaultdict(list)
    for target, offset, sym in relocs:
        if target != code_index or sym >= len(syms) or not syms[sym] or syms[sym][0] != 0:
            continue
        for start, stop, func in bodies:
            if start <= offset < stop:
                calls[func].append(syms[sym])
    defined = {entry[1] for entry in syms if entry and entry[0] == 0 and entry[2]}
    sizes = {func: stop - start for start, stop, func in bodies}
    memo = {}

    def forwards(func, depth=0):
        key = (func, depth == 0)
        if key in memo:
            return memo[key]
        memo[key] = False
        targets = calls.get(func, [])
        result = any(t[1] == func or (t[2] or '').startswith('.L') and '_bitcast' in (t[2] or '') for t in targets)
        if not result and not targets and depth == 0 and sizes.get(func, 999) <= 8 and source:
            result = any(calls_in_source(source, entry[2]) for entry in syms if entry and entry[0] == 0 and entry[1] == func and entry[2])
        if not result and len(targets) == 1 and sizes.get(func, 999) < 64:
            callee = targets[0][1]
            result = callee < imported or (depth < 4 and forwards(callee, depth + 1))
        memo[key] = result
        return result

    for start, stop, func in bodies:
        if forwards(func):
            for entry in syms:
                if entry and entry[0] == 0 and entry[1] == func and entry[2]:
                    out.add(entry[2])
    return out


def source_text(path):
    parts = pathlib.Path(path).parts
    for marker in ('sm64ds_pc.dir', 'ntr.dir'):
        if marker in parts:
            rel = pathlib.Path(*parts[parts.index(marker) + 1:])
            break
    else:
        return None
    rel = rel.with_suffix('')
    root = pathlib.Path(__file__).resolve().parents[3]
    for candidate in (pathlib.Path('/') / rel, root / 'port' / rel, root / 'port' / 'ntr' / rel, root / rel):
        if candidate.is_file():
            return candidate.read_text(errors='replace')
    return None


def calls_in_source(text, name):
    for match in re.finditer(r'\b' + re.escape(name) + r'\s*\(', text):
        depth = 0
        pos = match.end() - 1
        while pos < len(text):
            if text[pos] == '(':
                depth += 1
            elif text[pos] == ')':
                depth -= 1
                if depth == 0:
                    break
            pos += 1
        rest = text[pos + 1:pos + 200].lstrip()
        if not rest.startswith('{'):
            continue
        depth = 0
        for end in range(pos + 1 + text[pos + 1:].index('{'), len(text)):
            if text[end] == '{':
                depth += 1
            elif text[end] == '}':
                depth -= 1
                if depth == 0:
                    break
        body = text[text.index('{', pos + 1) + 1:end]
        body = re.sub(r'\(void\)\s*\w+\s*;', '', body)
        body = re.sub(r'//[^\n]*|/\*.*?\*/', '', body, flags=re.S)
        return '(' in body
    return calls_mangled(text, name)


def calls_mangled(text, name):
    if not name.startswith('_Z'):
        return False
    for match in re.finditer(r'\b' + re.escape(name) + r'\s*\(', text):
        line = text[text.rfind('\n', 0, match.start()) + 1:match.start()].strip()
        if line == '' or line.endswith(('{', ';', 'return', '=', '(', ',')):
            depth = 0
            pos = match.end() - 1
            while pos < len(text):
                if text[pos] == '(':
                    depth += 1
                elif text[pos] == ')':
                    depth -= 1
                    if depth == 0:
                        break
                pos += 1
            if text[pos + 1:pos + 40].lstrip().startswith(';'):
                return True
    return False


def structor(name):
    if not name.startswith('_ZN'):
        return False
    pos = 3
    while pos < len(name) and name[pos].isdigit():
        end = pos
        while end < len(name) and name[end].isdigit():
            end += 1
        pos = end + int(name[pos:end])
    return name[pos:pos + 3] in ('C1E', 'C2E', 'D0E', 'D1E', 'D2E')


def rank(path, build, name=None, forwarders=None):
    text = str(path)
    host = not any(part in text for part in ('/pc-boot-src/', '/platform_browser/src/', '/host-src/', '/web-asm/'))
    if host and name and (name[:4] in ('_ZTV', '_ZTI', '_ZTS') or structor(name)):
        return 4.5
    if host and not (forwarders and name in forwarders.get(path, ())):
        return 0
    if '/sm64ds_pc.dir/pc-boot-src/' in text:
        return 1
    if '/host-src/' in text:
        return 2
    if '/platform_browser/src/' in text:
        return 3
    if '/web-asm/' in text:
        return 5
    return 4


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


def revert(build):
    journal = build / 'web-weakened.json'
    if not journal.is_file():
        return
    for entry in json.loads(journal.read_text()):
        path = pathlib.Path(entry['path'])
        if not path.is_file():
            continue
        stat = path.stat()
        if stat.st_mtime_ns != entry['mtime'] or stat.st_size != entry['size']:
            continue
        data = bytearray(path.read_bytes())
        for pos in entry['positions']:
            data[pos] &= ~LOCAL
        path.write_bytes(bytes(data))
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    journal.unlink()


def main():
    build = pathlib.Path(sys.argv[1]).resolve()
    revert(build)
    journal = []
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
    weak_owners = set()
    for unit in units:
        path, start, size = unit
        data = archives[path][start:start + size] if size is not None else path.read_bytes()
        entries = symbols(bytes(data))
        table[unit] = (data, entries)
        for name, kind, flags, _ in entries:
            if name and kind in (0, 1) and not flags & (UNDEFINED | LOCAL) and not flags & WEAK:
                owners[name].append(unit)
            elif name and kind == 0 and flags & WEAK and not flags & (UNDEFINED | LOCAL) and structor(name):
                weak_owners.add(name)
    weaken = collections.defaultdict(set)
    forwarders = {}
    for name, objs in owners.items():
        if len(objs) == 1 and name in weak_owners and rank(objs[0][0], build, name) == 4.5:
            weaken[objs[0]].add(name)
            continue
        if len(objs) < 2:
            continue
        for unit in objs:
            if unit[0] not in forwarders:
                forwarders[unit[0]] = self_callers(bytes(table[unit][0]), source_text(unit[0]))
        keep = min(objs, key=lambda u: (rank(u[0], build, name, forwarders), str(u[0]), u[1]))
        for unit in objs:
            if unit != keep:
                weaken[unit].add(name)
    total = 0
    touched = set()
    for unit, names in weaken.items():
        path, start, size = unit
        data, entries = table[unit]
        patched = bytearray(data)
        positions = []
        for name, kind, flags, flag_pos in entries:
            if name in names and kind in (0, 1) and not flags & (UNDEFINED | LOCAL | WEAK):
                patched[flag_pos] |= LOCAL
                positions.append(flag_pos)
                total += 1
        if size is None:
            stat = path.stat()
            journal.append({'path': str(path), 'mtime': stat.st_mtime_ns, 'size': stat.st_size, 'positions': positions})
            (build / 'web-weakened.json').write_text(json.dumps(journal))
            path.write_bytes(bytes(patched))
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        else:
            archives[path][start:start + size] = patched
            touched.add(path)
    for path in touched:
        stat = path.stat()
        path.write_bytes(bytes(archives[path]))
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    (build / 'web-weakened.json').write_text(json.dumps(journal))
    print(f'weakened={total} units={len(weaken)}')


if __name__ == '__main__':
    main()
