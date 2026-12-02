import hashlib
import os
import pathlib
import re
import subprocess
import sys

PRAGMA_FUNC = re.compile(r'#\s*pragma\s+comment\s*\(\s*linker\s*,\s*"/alternatename:([^"=]+)="\s*__FUNCDNAME__\s*\)')
PRAGMA_LIT = re.compile(r'#\s*pragma\s+comment\s*\(\s*linker\s*,\s*"/alternatename:([^"=]+)=([^"]+)"\s*\)')


def build_root(args):
    for index, arg in enumerate(args):
        if arg == '-o' and index + 1 < len(args):
            obj = pathlib.Path(args[index + 1])
            return obj
    return None


def transform(text):
    counter = [0]

    def name():
        counter[0] += 1
        return f'__pc_alt_{counter[0]}'

    def func(match):
        return (f'static const char {name()}[] __attribute__((used, section("pc_altnames"))) = '
                f'"PCALT:{match.group(1)}=" __FUNCDNAME__;')

    def lit(match):
        return (f'static const char {name()}[] __attribute__((used, section("pc_altnames"))) = '
                f'"PCALT:{match.group(1)}={match.group(2)}";')

    text = PRAGMA_FUNC.sub(func, text)
    text = PRAGMA_LIT.sub(lit, text)
    return text


CONFLICT = re.compile(r'^(?P<file>[^:\n]+):(?P<line>\d+):\d+: (?:error: (?:conflicting types for|redeclaration of|declaration of .* has a different language linkage|declaration of .* in global scope conflicts|typedef redefinition)|note: previous (?:declaration|definition) is here)')
DECL = re.compile(r'^(?P<indent>\s*)(?P<ext>(?:extern\s+"C"\s+)?(?:extern\s+)?)(?P<body>[^;{}()=]*?)\b(?P<name>[A-Za-z_]\w*)\s*(?P<rest>(?:\[[^\]]*\])*|\([^;{}]*\))\s*;\s*$')
DEFN = re.compile(r'^(?P<ext>(?:extern\s+"C"\s+)?)(?P<body>[^;{}()=]*?)\b(?P<name>[A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{?\s*$')
LINE_DIRECTIVE = re.compile(r'^#line (\d+)')


def original_numbers(lines):
    numbers = []
    current = 0
    for line in lines:
        m = LINE_DIRECTIVE.match(line)
        if m:
            numbers.append(None)
            current = int(m.group(1)) - 1
            continue
        current += 1
        numbers.append(current)
    return numbers


def rewrite(lines, index, counter, origin, lang_cpp=True):
    line = lines[index]
    orig = original_numbers(lines)[index]
    match = DECL.match(line)
    if match and 'typedef' not in match.group('body') and match.group('body').strip():
        name = match.group('name')
        local = f'__pcx_{name}_{counter}'
        if match.group('indent') and lang_cpp:
            ext = match.group('ext') or 'extern '
            if 'extern' not in ext:
                ext = 'extern ' + ext
            return [f"{match.group('indent')}{ext}{match.group('body')}{local}{match.group('rest')} __asm__(\"{name}\"); auto &{name} = {local};"]
        ext = match.group('ext')
        if 'extern' not in ext:
            ext = 'extern ' + ext
        return [f'#undef {name}',
                f"{ext}{match.group('body')}{local}{match.group('rest')} __asm__(\"{name}\");",
                f'#define {name} {local}',
                f'#line {orig + 1} "{origin}"']
    match = DEFN.match(line)
    if match:
        name = match.group('name')
        return [f'#undef {name}', f'#line {orig} "{origin}"', line]
    return None


def compile_with_fixes(args, source_index, lang_cpp):
    attempt = 0
    while True:
        result = subprocess.run(args, capture_output=True, text=True)
        if result.returncode == 0 or source_index is None or attempt >= 8:
            sys.stderr.write(result.stderr)
            sys.stdout.write(result.stdout)
            return result.returncode
        current = pathlib.Path(args[source_index])
        text = current.read_text(encoding='utf-8', errors='surrogateescape')
        lines = text.split('\n')
        has_line = bool(lines) and lines[0].startswith('#line 1 ')
        origin = lines[0][len('#line 1 '):].strip().strip('"') if has_line else str(current.resolve())
        if not has_line:
            lines.insert(0, f'#line 1 "{origin}"')
        numbers = original_numbers(lines)
        wanted = set()
        for row in result.stderr.splitlines():
            m = CONFLICT.match(row)
            if m and str(pathlib.Path(m.group('file')).resolve()) == str(pathlib.Path(origin).resolve()):
                wanted.add(int(m.group('line')))
        changed = False
        for index in sorted((i for i, n in enumerate(numbers) if n in wanted), reverse=True):
            if index > 0 and lines[index - 1].startswith('#undef '):
                continue
            replacement = rewrite(lines, index, attempt * 100000 + index, origin, lang_cpp)
            if replacement:
                lines[index:index + 1] = replacement
                changed = True
        if not changed:
            sys.stderr.write(result.stderr)
            return result.returncode
        if not has_line:
            out_dir = pathlib.Path.cwd() / 'web-alt'
            out_dir.mkdir(exist_ok=True)
            key = hashlib.md5(str(current.resolve()).encode()).hexdigest()
            target = out_dir / f'{key}-fix{current.suffix}'
            args.insert(1, '-I' + str(current.resolve().parent))
            source_index += 1
            current = target
            args[source_index] = str(target)
        current.write_text('\n'.join(lines), encoding='utf-8', errors='surrogateescape')
        attempt += 1


def main():
    args = sys.argv[1:]
    obj = build_root(args)
    source_index = None
    for index, arg in enumerate(args):
        if arg == '-c' and index + 1 < len(args):
            source_index = index + 1
    if obj is not None:
        cwd = pathlib.Path.cwd()
        obj_abs = (cwd / obj).resolve() if not obj.is_absolute() else obj
        alias_dir = cwd / 'web-aliases'
        alias_dir.mkdir(exist_ok=True)
        key = hashlib.md5(str(obj_abs).encode()).hexdigest()
        inc = alias_dir / f'{key}.inc'
        if not inc.exists():
            inc.write_text('')
        mapping = alias_dir / f'{key}.obj'
        if not mapping.exists():
            mapping.write_text(str(obj_abs))
        if source_index is not None:
            source = pathlib.Path(args[source_index])
            if source.suffix in ('.c', '.cpp', '.cc', '.cxx'):
                text = source.read_text(encoding='utf-8', errors='surrogateescape')
                if 'alternatename' in text:
                    lang = 'c++' if source.suffix != '.c' or '-x' in args and args[args.index('-x') + 1] == 'c++' else 'c'
                    out_dir = cwd / 'web-alt'
                    out_dir.mkdir(exist_ok=True)
                    target = out_dir / f'{key}{source.suffix}'
                    original = str(source.resolve()).replace('\\', '/')
                    body = f'#line 1 "{original}"\n' + transform(text)
                    if not target.exists() or target.read_text(encoding='utf-8', errors='surrogateescape') != body:
                        target.write_text(body, encoding='utf-8', errors='surrogateescape')
                    args[source_index] = str(target)
                    args[source_index:source_index] = []
                    include_dir = str(source.resolve().parent)
                    args.insert(1, '-I' + include_dir)
            args.insert(1, '-include')
            args.insert(2, str(inc))
    for index, arg in enumerate(args):
        if arg == '-c' and index + 1 < len(args):
            source_index = index + 1
    lang_cpp = source_index is not None and not args[source_index].endswith('.c')
    sys.exit(compile_with_fixes(args, source_index, lang_cpp))


if __name__ == '__main__':
    main()
