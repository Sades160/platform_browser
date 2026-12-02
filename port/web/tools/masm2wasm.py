import pathlib
import re
import sys

SIZES = {'DB': 1, 'BYTE': 1, 'SBYTE': 1, 'DW': 2, 'WORD': 2, 'SWORD': 2,
         'DD': 4, 'DWORD': 4, 'SDWORD': 4, 'DQ': 8, 'QWORD': 8}
DIRECTIVE = {1: '.int8', 2: '.int16', 4: '.int32', 8: '.int64'}


def cname(symbol):
    return symbol[1:] if symbol.startswith('_') else symbol


def number(token):
    token = token.strip()
    if token in ('?', ''):
        return 0
    if re.fullmatch(r'[0-9][0-9a-fA-F]*[hH]', token):
        return int(token[:-1], 16)
    if re.fullmatch(r'0[xX][0-9a-fA-F]+', token):
        return int(token, 16)
    if re.fullmatch(r'[-+]?[0-9]+', token):
        return int(token)
    return None


def split_values(text):
    parts, depth, current = [], 0, ''
    for ch in text:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        if ch == ',' and depth == 0:
            parts.append(current)
            current = ''
        else:
            current += ch
    if current.strip():
        parts.append(current)
    return [p.strip() for p in parts]


class Emitter:
    def __init__(self, section):
        self.out = []
        self.section = section
        self.labels = []
        self.offset = 0
        self.externs = {}
        self.publics = set()
        self.pending = bytearray()

    def flush(self):
        if not self.pending:
            return
        chunk = bytes(self.pending)
        self.pending = bytearray()
        start = 0
        while start < len(chunk):
            end = start
            while end < len(chunk) and chunk[end] == 0:
                end += 1
            if end - start >= 16:
                self.out.append(f'\t.skip\t{end - start}')
                start = end
                continue
            stop = min(len(chunk), start + 64)
            piece = chunk[start:stop]
            self.out.append('\t.ascii\t"' + ''.join(f'\\{b:03o}' for b in piece) + '"')
            start = stop

    def label(self, name):
        self.flush()
        self.labels.append((name, self.offset))
        self.out.append(f'{name}:')

    def value(self, size, token):
        if size == 1 and len(token) >= 2 and token[0] in '\'"' and token[-1] == token[0]:
            data = token[1:-1].encode('latin-1')
            self.pending += data
            self.offset += len(data)
            return
        dup = re.fullmatch(r'(.+?)\s+DUP\s*\((.*)\)', token, re.I)
        if dup:
            count = number(dup.group(1))
            inner = split_values(dup.group(2))
            for _ in range(count):
                for item in inner:
                    self.value(size, item)
            return
        n = number(token)
        if n is not None:
            self.pending += (n & ((1 << (8 * size)) - 1)).to_bytes(size, 'little')
            self.offset += size
            return
        ref = re.fullmatch(r'(?:OFFSET\s+)?(\w+)\s*(?:\+\s*(\S+))?', token, re.I)
        if not ref or size != 4:
            raise ValueError(f'unsupported value: {token!r}')
        self.flush()
        target = cname(ref.group(1))
        addend = number(ref.group(2)) if ref.group(2) else 0
        self.out.append(f'\t.int32\t{target}' + (f'+{addend}' if addend else ''))
        self.offset += 4

    def align(self, n):
        pad = (-self.offset) % n
        if pad:
            self.pending += bytes(pad)
            self.offset += pad

    def render(self):
        self.flush()
        header = []
        for name, kind in sorted(self.externs.items()):
            if kind == 'PROC':
                header.append(f'\t.functype\t{name} () -> ()')
        header.append(f'\t.section\t{self.section},"",@')
        for name in sorted(self.publics):
            header.append(f'\t.globl\t{name}')
        header.append('\t.p2align\t5')
        sizes = []
        for name, offset in self.labels:
            sizes.append(f'\t.size\t{name}, {max(self.offset - offset, 0)}')
        return '\n'.join(header + self.out + sizes) + '\n'


def convert(text, section):
    em = Emitter(section)
    for raw in text.splitlines():
        line = raw.split(';', 1)[0].strip()
        if not line:
            continue
        head = line.split()[0].upper()
        if head in ('.386', '.686', '.MODEL', '.DATA', '.CONST', '.DATA?', 'END', 'ASSUME', 'OPTION'):
            continue
        if head == 'ALIGN':
            em.align(number(line.split()[1]))
            continue
        if head == 'PUBLIC':
            for name in split_values(line[len('PUBLIC'):]):
                em.publics.add(cname(name))
            continue
        if head in ('EXTERN', 'EXTRN'):
            for item in split_values(line.split(None, 1)[1]):
                name, _, kind = item.partition(':')
                em.externs[cname(name.strip())] = kind.strip().upper()
            continue
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[1].upper() == 'LABEL':
            em.label(cname(parts[0]))
            continue
        if parts[0].upper() in SIZES:
            size = SIZES[parts[0].upper()]
            for token in split_values(line.split(None, 1)[1]):
                em.value(size, token)
            continue
        if len(parts) >= 2 and parts[1].upper() in SIZES:
            em.label(cname(parts[0]))
            size = SIZES[parts[1].upper()]
            rest = line.split(None, 2)[2] if len(parts) > 2 else '?'
            for token in split_values(rest):
                em.value(size, token)
            continue
        raise ValueError(f'unsupported line: {raw!r}')
    return em.render()


def main():
    source, target = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
    section = '.data.masm_' + re.sub(r'\W', '_', source.stem)
    text = convert(source.read_text(encoding='latin-1'), section)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists() or target.read_text() != text:
        target.write_text(text)


if __name__ == '__main__':
    main()
