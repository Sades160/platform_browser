import collections
import re
import hashlib
import os
import pathlib
import subprocess
import sys

UNDEFINED = 0x10
LOCAL = 0x2
WEAK = 0x1
EXPLICIT_NAME = 0x40
VALTYPES = {0x7f: 'int', 0x7e: 'long long', 0x7d: 'float', 0x7c: 'double'}
CODES = {0x7f: 'i', 0x7e: 'j', 0x7d: 'f', 0x7c: 'd'}


def leb(data, pos):
    result = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7f) << shift
        shift += 7
        if not byte & 0x80:
            return result, pos


def enc(value):
    out = bytearray()
    while True:
        byte = value & 0x7f
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def sections(data):
    pos = 8
    while pos < len(data):
        sid = data[pos]
        size, body = leb(data, pos + 1)
        yield sid, pos, body, body + size
        pos = body + size


class Unit:
    def __init__(self, path):
        self.path = path
        self.data = path.read_bytes()
        self.types = []
        self.imports = []
        self.import_section = None
        self.func_types = []
        self.symbols = []
        self.relocs = []
        if self.data[:4] != b'\0asm':
            return
        for sid, start, body, end in sections(self.data):
            if sid == 1:
                count, p = leb(self.data, body)
                for _ in range(count):
                    p += 1
                    n, p = leb(self.data, p)
                    params = tuple(self.data[p:p + n])
                    p += n
                    n, p = leb(self.data, p)
                    results = tuple(self.data[p:p + n])
                    p += n
                    self.types.append((params, results))
            elif sid == 2:
                self.import_section = (start, body, end)
                count, p = leb(self.data, body)
                for _ in range(count):
                    entry_start = p
                    n, p = leb(self.data, p)
                    module = self.data[p:p + n]
                    p += n
                    n, p = leb(self.data, p)
                    field = self.data[p:p + n]
                    p += n
                    kind = self.data[p]
                    p += 1
                    desc_start = p
                    if kind == 0:
                        tidx, p = leb(self.data, p)
                    elif kind == 1:
                        p += 1
                        flags = self.data[p]
                        _, p = leb(self.data, p + 1)
                        if flags & 1:
                            _, p = leb(self.data, p)
                        tidx = None
                    elif kind == 2:
                        flags = self.data[p]
                        _, p = leb(self.data, p + 1)
                        if flags & 1:
                            _, p = leb(self.data, p)
                        tidx = None
                    elif kind == 3:
                        p += 2
                        tidx = None
                    else:
                        p += 1
                        tidx, p = leb(self.data, p)
                    self.imports.append({'module': module, 'field': field, 'kind': kind, 'type': tidx,
                                         'desc': self.data[desc_start:p]})
            elif sid == 3:
                count, p = leb(self.data, body)
                for _ in range(count):
                    t, p = leb(self.data, p)
                    self.func_types.append(t)
            elif sid == 0:
                n, p = leb(self.data, body)
                if self.data[p:p + n].startswith(b'reloc.'):
                    p += n
                    _, p = leb(self.data, p)
                    count, p = leb(self.data, p)
                    for _ in range(count):
                        kind = self.data[p]
                        _, p = leb(self.data, p + 1)
                        sym, p = leb(self.data, p)
                        if kind in (3, 4, 5, 8, 9, 11, 14, 15, 16, 17, 21, 22, 23, 25):
                            _, p = leb(self.data, p)
                        self.relocs.append((kind, sym))
                    continue
                if self.data[p:p + n] != b'linking':
                    continue
                p += n
                _, p = leb(self.data, p)
                while p < end:
                    kind = self.data[p]
                    length, payload = leb(self.data, p + 1)
                    if kind == 8:
                        count, q = leb(self.data, payload)
                        for _ in range(count):
                            sym_kind = self.data[q]
                            flags, q = leb(self.data, q + 1)
                            name = None
                            index = None
                            if sym_kind in (0, 2, 4, 5):
                                index, q = leb(self.data, q)
                                if not flags & UNDEFINED or flags & EXPLICIT_NAME:
                                    n, q = leb(self.data, q)
                                    name = self.data[q:q + n].decode('utf-8', 'replace')
                                    q += n
                            elif sym_kind == 1:
                                n, q = leb(self.data, q)
                                name = self.data[q:q + n].decode('utf-8', 'replace')
                                q += n
                                if not flags & UNDEFINED:
                                    for _ in range(3):
                                        _, q = leb(self.data, q)
                            elif sym_kind == 3:
                                index, q = leb(self.data, q)
                            self.symbols.append((sym_kind, flags, index, name))
                    p = payload + length
        self.func_imports = [i for i in self.imports if i['kind'] == 0]

    def func_type(self, index):
        imported = len(self.func_imports)
        if index < imported:
            return self.types[self.func_imports[index]['type']]
        return self.types[self.func_types[index - imported]]

    def definitions(self):
        for kind, flags, index, name in self.symbols:
            if kind == 0 and not flags & (UNDEFINED | LOCAL) and name:
                yield name, flags, self.func_type(index)

    def address_only(self):
        called = set()
        taken = set()
        for kind, sym in self.relocs:
            if sym >= len(self.symbols) or self.symbols[sym][0] != 0:
                continue
            index = self.symbols[sym][2]
            if kind == 0:
                called.add(index)
            elif kind in (1, 2, 12, 18, 19, 24, 26):
                taken.add(index)
        return {self.func_imports[i]['field'].decode('utf-8', 'replace') for i in taken - called if i < len(self.func_imports)}

    def undefined(self):
        for kind, flags, index, name in self.symbols:
            if kind == 0 and flags & UNDEFINED and not flags & EXPLICIT_NAME:
                entry = self.func_imports[index]
                yield entry['field'].decode('utf-8', 'replace'), self.types[entry['type']]

    def rename_imports(self, renames):
        start, body, end = self.import_section
        out = bytearray(enc(len(self.imports)))
        for entry in self.imports:
            field = entry['field']
            if entry['kind'] == 0:
                key = (field.decode('utf-8', 'replace'), self.types[entry['type']])
                if key in renames:
                    field = renames[key].encode()
            out += enc(len(entry['module'])) + entry['module']
            out += enc(len(field)) + field
            out.append(entry['kind'])
            out += entry['desc']
        section = bytes([2]) + enc(len(out)) + bytes(out)
        return self.data[:start] + section + self.data[end:]


def signature_code(sig):
    params, results = sig
    return ''.join(CODES.get(t, 'x') for t in results or (0,)).replace('x', 'v') + '_' + ''.join(CODES.get(t, 'x') for t in params)


def c_type(t):
    return VALTYPES.get(t)


def adapter(name, caller, target, alias):
    cparams, cresults = caller
    tparams, tresults = target
    types = [c_type(t) for t in cparams + tparams + cresults + tresults]
    if None in types or len(cresults) > 1 or len(tresults) > 1:
        return None
    cret = c_type(cresults[0]) if cresults else 'void'
    tret = c_type(tresults[0]) if tresults else 'void'
    params = ', '.join(f'{c_type(t)} a{i}' for i, t in enumerate(cparams)) or 'void'
    tdecl = ', '.join(c_type(t) for t in tparams) or 'void'
    args = []
    for i, t in enumerate(tparams):
        if i < len(cparams):
            args.append(f'({c_type(t)})a{i}' if cparams[i] != t else f'a{i}')
        else:
            args.append(f'({c_type(t)})0')
    key = hashlib.md5(name.encode()).hexdigest()[:12]
    lines = [f'extern {tret} pcsig_t_{key}_{alias}({tdecl}) __asm__("{name}");',
             f'{cret} pcsig_a_{key}_{alias}({params}) __asm__("{name}__pcsig_{alias}");',
             f'{cret} pcsig_a_{key}_{alias}({params}) {{']
    call = f'pcsig_t_{key}_{alias}({", ".join(args)})'
    if cret == 'void':
        lines.append(f'    {call};')
    elif tret == 'void':
        lines.append(f'    {call};')
        lines.append(f'    return ({cret})0;')
    else:
        lines.append(f'    return ({cret}){call};')
    lines.append('}')
    return '\n'.join(lines)


def symbol_sizes(root):
    sizes = {}
    files = [root / 'config/arm9/symbols.txt'] + sorted((root / 'config/arm9/overlays').glob('ov*/symbols.txt'))
    for path in files:
        rows = []
        for line in path.read_text().splitlines():
            parts = line.split()
            if len(parts) < 3 or not parts[2].startswith('addr:0x'):
                continue
            rows.append((int(parts[2][7:], 16), parts[0], parts[1]))
        rows.sort()
        for (address, name, kind), following in zip(rows, rows[1:] + [(None, None, None)]):
            size = None
            for part in kind.split(','):
                if part.startswith('size:0x'):
                    size = int(part[7:], 16)
            if size is None and following[0] is not None:
                size = following[0] - address
            sizes[name] = max(4, min(size or 4, 0x10000))
    return sizes


def missing_data(units, root):
    defined = set()
    wanted = set()
    for unit in units:
        for kind, flags, index, name in unit.symbols:
            if kind != 1 or not name:
                continue
            if flags & UNDEFINED:
                wanted.add(name)
            elif not flags & LOCAL:
                defined.add(name)
    sizes = symbol_sizes(root)
    out = []
    fills = []
    for name in sorted(wanted - defined):
        if name.startswith('__') or name.startswith('_Z') or name not in sizes:
            continue
        size = sizes[name]
        index = len(out)
        out.append(f'__attribute__((aligned(16))) unsigned char pcbss_{index}[{size}] __asm__("{name}");')
        fill = overlay_fill(root, name, size)
        if fill:
            fills.append((fill[0], fill[1], index, size))
    out.append('int pc_overlay_copy(int, unsigned int, void *, unsigned int);')
    out.append('static const struct { void *dst; int overlay; unsigned int address, size; } pc_stub_fills[] = {')
    for overlay, address, index, size in sorted(fills):
        out.append(f'    {{pcbss_{index}, {overlay}, 0x{address:08x}u, {size}u}},')
    out.append('    {0, -1, 0, 0}};')
    out.append('void pc_fill_overlay_stubs(void) {')
    out.append('    static int done;')
    out.append('    if (done) return;')
    out.append('    done = 1;')
    out.append('    for (int i = 0; pc_stub_fills[i].dst; ++i)')
    out.append('        pc_overlay_copy(pc_stub_fills[i].overlay, pc_stub_fills[i].address, pc_stub_fills[i].dst, pc_stub_fills[i].size);')
    out.append('    pc_overlay_copy(-1, 0, 0, 0);')
    out.append('}')
    return out


OVERLAY_DATA = {}


def overlay_fill(root, name, size):
    match = re.fullmatch(r'data_ov(\d{3})_([0-9a-f]{8})', name)
    if not match:
        return None
    overlay, address = int(match[1]), int(match[2], 16)
    if overlay not in OVERLAY_DATA:
        folder = root / f'config/arm9/overlays/ov{overlay:03d}'
        kinds = {}
        relocs = []
        if (folder / 'symbols.txt').is_file():
            for line in (folder / 'symbols.txt').read_text().splitlines():
                parts = line.split()
                if len(parts) >= 3 and parts[2].startswith('addr:0x'):
                    kinds[int(parts[2][7:], 16)] = parts[1]
        if (folder / 'relocs.txt').is_file():
            relocs = sorted(int(m, 16) for m in re.findall(r'from:0x([0-9a-fA-F]+)', (folder / 'relocs.txt').read_text()))
        OVERLAY_DATA[overlay] = (kinds, relocs)
    kinds, relocs = OVERLAY_DATA[overlay]
    if not kinds.get(address, '').startswith('kind:data'):
        return None
    if any(address <= r < address + size for r in relocs):
        return None
    return overlay, address


def main():
    build = pathlib.Path(sys.argv[1]).resolve()
    output = pathlib.Path(sys.argv[2]).resolve()
    paths = sorted((build / 'CMakeFiles/sm64ds_pc.dir').rglob('*.o')) + sorted((build / 'CMakeFiles/ntr.dir').rglob('*.o'))
    units = [Unit(p) for p in paths]
    targets = {}
    for unit in units:
        for name, flags, sig in unit.definitions():
            if name not in targets or (targets[name][0] & WEAK and not flags & WEAK):
                targets[name] = (flags, sig)
    first_sig = {}
    for unit in units:
        for name, sig in unit.undefined():
            if name not in targets and '__pcsig_' not in name:
                first_sig.setdefault(name, sig)
    wrapped_index = collections.defaultdict(list)
    for target in targets:
        match = re.match(r'_Z(\d+)', target)
        if match:
            end = match.end() + int(match.group(1))
            if end <= len(target) and target[match.end():].startswith('_Z'):
                wrapped_index[target[:end]].append(target)
    adapters = {}
    changed = 0
    for unit in units:
        renames = {}
        address_only = unit.address_only()
        for name, sig in unit.undefined():
            if name in address_only and name in targets:
                continue
            if name in address_only and '__pcsig_' in name and name.split('__pcsig_', 1)[0] in targets:
                renames[(name, sig)] = name.split('__pcsig_', 1)[0]
                continue
            if '__pcsig_' in name:
                base, alias = name.split('__pcsig_', 1)
                if base in targets:
                    text = adapter(base, sig, targets[base][1], alias)
                    if text:
                        adapters[(base, alias)] = text
                continue
            wrapped = re.match(r'_Z(\d+)(?=_Z)', name)
            inner = name[wrapped.end():wrapped.end() + int(wrapped.group(1))] if wrapped else ''
            if name not in targets and inner in targets:
                alias = signature_code(sig) + '_w'
                text = adapter(inner, sig, targets[inner][1], alias)
                if text is not None:
                    adapters[(inner, alias)] = text
                    renames[(name, sig)] = f'{inner}__pcsig_{alias}'
                continue
            if name not in targets and name.startswith('_Z'):
                prefix = f'_Z{len(name)}{name}'
                found = [n for n in wrapped_index.get(prefix, [])]
                if len(found) == 1:
                    inner = found[0]
                    alias = signature_code(sig)
                    text = adapter(inner, sig, targets[inner][1], alias)
                    if text is not None:
                        adapters[(inner, alias)] = text
                        renames[(name, sig)] = f'{inner}__pcsig_{alias}'
                        continue
            if name not in targets:
                if first_sig.get(name, sig) != sig:
                    renames[(name, sig)] = f'{name}__pcsig_{signature_code(sig)}'
                continue
            target = targets[name][1]
            if target == sig:
                continue
            alias = signature_code(sig)
            text = adapter(name, sig, target, alias)
            if text is None:
                continue
            adapters[(name, alias)] = text
            renames[(name, sig)] = f'{name}__pcsig_{alias}'
        if renames:
            stat = unit.path.stat()
            unit.path.write_bytes(unit.rename_imports(renames))
            os.utime(unit.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            changed += 1
    source = output.with_suffix('.c')
    root = pathlib.Path(__file__).resolve().parents[3]
    storage = missing_data(units, root)
    source.write_text('\n\n'.join(adapters[k] for k in sorted(adapters)) + '\n' + '\n'.join(storage) + '\nint pcsig_anchor;\n')
    compiler = os.environ.get('EMCC', 'emcc')
    subprocess.run([compiler, '-O2', '-c', str(source), '-o', str(output)], check=True)
    print(f'adapters={len(adapters)} objects={changed} storage={len(storage)}')


if __name__ == '__main__':
    main()
