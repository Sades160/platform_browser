import collections
import os
import pathlib
import re
import subprocess
import sys

PCALT = re.compile(rb'PCALT:([^\x00]+)\x00')
FUNCTION_TYPES = set('Tt')
DATA_TYPES = set('DdBbRrVvCc')


def tool(name):
    root = os.environ.get('EMSDK')
    if root:
        candidate = pathlib.Path(root) / 'upstream/bin' / name
        if candidate.exists():
            return str(candidate)
    return name


def run_lines(cmd, inputs):
    out = subprocess.run(cmd, input='\n'.join(inputs) + '\n', capture_output=True, text=True)
    return out.stdout.splitlines()


def demangle_itanium(names):
    lines = run_lines([tool('llvm-cxxfilt')], names)
    return dict(zip(names, lines))


def demangle_msvc(names):
    result = {}
    for name in names:
        out = [l for l in subprocess.run([tool('llvm-undname'), name], capture_output=True, text=True).stdout.splitlines() if l.strip()]
        result[name] = out[-1].strip() if out else name
    return result


def normalize(text):
    text = re.sub(r'\b(public|private|protected):\s*', '', text)
    text = re.sub(r'\b(__cdecl|__thiscall|__stdcall|__fastcall|static|virtual|class|struct|enum|union)\s+', '', text)
    text = text.replace('(void)', '()')
    if '(' not in text:
        tokens = text.replace('*', ' ').replace('&', ' ').split()
        return tokens[-1] if tokens else text
    text = re.sub(r'\s+', '', text)
    if '(' in text:
        head, _, tail = text.partition('(')
        name = re.split(r'(?<![:\w])', head)[-1]
        match = re.search(r'([\w:~<>,]+)$', head)
        name = match.group(1) if match else head
        params = tail.rsplit(')', 1)[0]
        params = params.replace('const', '').replace('&', '*')
        return name + '(' + params + ')'
    match = re.search(r'([\w:~<>]+)$', text)
    return match.group(1) if match else text


def qualified(text):
    return normalize(text).split('(')[0]


def main():
    build = pathlib.Path(sys.argv[1]).resolve()
    alias_dir = build / 'web-aliases'
    objects = {}
    for mapping in alias_dir.glob('*.obj'):
        path = pathlib.Path(mapping.read_text().strip())
        if path.exists():
            objects[path] = mapping.with_suffix('.inc')
        elif mapping.with_suffix('.inc').exists() and mapping.with_suffix('.inc').read_text():
            mapping.with_suffix('.inc').write_text('')
    pairs = []
    for obj in objects:
        for raw in PCALT.findall(obj.read_bytes()):
            left, _, right = raw.decode('latin-1').partition('=')
            pairs.append((left, right, obj))
    nm = subprocess.run([tool('llvm-nm'), '-A'] + [str(o) for o in objects], capture_output=True, text=True).stdout
    defined = collections.defaultdict(set)
    kinds = {}
    undefined = set()
    for line in nm.splitlines():
        match = re.match(r'^(.*?):\s*(?:[0-9a-fA-F]+|\s+)\s+([A-Za-z])\s+(\S+)$', line)
        if not match:
            continue
        path, kind, symbol = match.groups()
        if '__pcsig_' in symbol:
            continue
        if kind == 'U':
            undefined.add(symbol)
        elif kind.isupper() and kind not in 'W':
            defined[symbol].add(pathlib.Path(path))
            kinds[symbol] = kind
    generated = set()
    for obj, inc in objects.items():
        body = inc.read_text() if inc.exists() else ''
        names = set(re.findall(r'__asm__\("(\w+)"\) __attribute__', body))
        names.update(re.findall(r'\.globl (\w+)', body))
        names.update(re.findall(r'\b(?:char|void) (\w+)(?:\(void\))? __attribute__\(\(alias', body))
        for name in names:
            owners = defined.get(name)
            if owners is not None:
                owners.discard(obj)
                if not owners:
                    defined.pop(name, None)
                    kinds.pop(name, None)
                    generated.add(name)
    unresolved = {s for s in undefined if s not in defined} | generated
    itanium_names = [s for s in set(defined) | unresolved if s.startswith('_Z')]
    demangled = demangle_itanium(itanium_names)
    by_full = collections.defaultdict(set)
    by_name = collections.defaultdict(set)
    for symbol, text in demangled.items():
        by_full[normalize(text)].add(symbol)
        by_name[qualified(text)].add(symbol)
    msvc = demangle_msvc(sorted({n for l, r, _ in pairs for n in (l, r) if n.startswith('?')}))

    def resolve(name, pool):
        if name.startswith('?'):
            text = msvc.get(name, name)
            base = qualified(text)
            if base.startswith('_Z') or ('::' not in base and base in pool):
                return {base} & pool
            hits = {s for s in by_full.get(normalize(text), set()) if s in pool}
            if not hits:
                hits = {s for s in by_name.get(base, set()) if s in pool}
                if len(hits) != 1:
                    return set()
            return hits
        if name.startswith('_Z') and name in pool:
            return {name}
        stripped = name[1:] if name.startswith('_') else name
        return {s for s in (stripped, name) if s in pool}

    lines = collections.defaultdict(set)
    satisfied = set()
    for _ in range(4):
        progress = False
        for left, right, _ in pairs:
            vtable = re.fullmatch(r'\?\?_7(\w+)@@6B@', right)
            if vtable:
                symbol = f'_ZTV{len(vtable.group(1))}{vtable.group(1)}'
                if symbol in defined and kinds.get(symbol) == 'D':
                    for alias in resolve(left, unresolved - satisfied):
                        if alias in defined:
                            continue
                        owner = sorted(defined[symbol])[0]
                        lines[owner].add(f'__asm__(".globl {alias}\\n.set {alias}, {symbol}+8\\n");')
                        satisfied.add(alias)
                        defined[alias].add(owner)
                        kinds[alias] = 'D'
                        progress = True
                continue
            targets = resolve(right, set(defined))
            if not targets:
                continue
            target = sorted(targets)[0]
            for alias in resolve(left, unresolved - satisfied):
                if alias == target or alias in defined:
                    continue
                owner = sorted(defined[target])[0]
                if kinds.get(target) in FUNCTION_TYPES:
                    decl = f'PCX_EXTERN_C void __pcalias_{len(satisfied)}(void) __asm__("{alias}") __attribute__((alias("{target}")));'
                else:
                    decl = f'__asm__(".globl {alias}\\n.set {alias}, {target}\\n");'
                lines[owner].add(decl)
                satisfied.add(alias)
                defined[alias].add(owner)
                kinds[alias] = kinds.get(target)
                progress = True
        if not progress:
            break
    changed = 0
    for obj, inc in objects.items():
        body = lines.get(obj, set())
        text = ''
        if body:
            text = '#ifdef __cplusplus\n#define PCX_EXTERN_C extern "C"\n#else\n#define PCX_EXTERN_C\n#endif\n' + '\n'.join(sorted(body)) + '\n#undef PCX_EXTERN_C\n'
        if inc.read_text() != text:
            inc.write_text(text)
            changed += 1
    remaining = sorted(unresolved - satisfied)
    (build / 'web-unresolved.txt').write_text('\n'.join(remaining) + '\n')
    print(f'pairs={len(pairs)} aliases={len(satisfied)} changed_objects={changed} unresolved={len(remaining)}')


if __name__ == '__main__':
    main()
