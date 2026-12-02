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
        out = subprocess.run([tool('llvm-undname'), name], capture_output=True, text=True).stdout.splitlines()
        result[name] = out[-1].strip() if out else name
    return result


def normalize(text):
    text = re.sub(r'\b(public|private|protected):\s*', '', text)
    text = re.sub(r'\b(__cdecl|__thiscall|__stdcall|__fastcall|static|virtual|class|struct|enum|union)\s+', '', text)
    text = text.replace('(void)', '()')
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
        if kind == 'U':
            undefined.add(symbol)
        elif kind not in 'w':
            defined[symbol].add(pathlib.Path(path))
            kinds[symbol] = kind
    unresolved = {s for s in undefined if s not in defined}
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
            hits = {s for s in by_full.get(normalize(text), set()) if s in pool}
            if not hits:
                hits = {s for s in by_name.get(qualified(text), set()) if s in pool}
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
            targets = resolve(right, set(defined))
            if not targets:
                continue
            target = sorted(targets)[0]
            for alias in resolve(left, unresolved - satisfied):
                owner = sorted(defined[target])[0]
                if kinds.get(target) in FUNCTION_TYPES:
                    decl = f'extern "C" void {alias}(void) __attribute__((alias("{target}")));'
                else:
                    decl = f'extern "C" char {alias}[] __attribute__((alias("{target}")));'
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
            text = '#ifdef __cplusplus\n' + '\n'.join(sorted(body)).replace('extern "C" ', 'extern "C" ') + '\n#else\n' + '\n'.join(sorted(b.replace('extern "C" ', '') for b in body)) + '\n#endif\n'
        if inc.read_text() != text:
            inc.write_text(text)
            changed += 1
    remaining = sorted(unresolved - satisfied)
    (build / 'web-unresolved.txt').write_text('\n'.join(remaining) + '\n')
    print(f'pairs={len(pairs)} aliases={len(satisfied)} changed_objects={changed} unresolved={len(remaining)}')


if __name__ == '__main__':
    main()
