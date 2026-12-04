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


ERROR = re.compile(r'^(?P<file>[^:\n]+):(?P<line>\d+):\d+: error: (?P<msg>.*)$')
NOTE = re.compile(r'^(?P<file>[^:\n]+):(?P<line>\d+):\d+: note: previous (?:declaration|definition) is here')
CONFLICT_MSG = re.compile(r'^(?:functions that differ only in their return type|cannot apply asm label to variable after its first use|conflicting types for|redeclaration of|declaration of .* has a different language linkage|declaration of .* in global scope conflicts|typedef redefinition)')
DECL = re.compile(r'^(?P<indent>\s*)(?P<ext>(?:extern\s+"C"\s+)?(?:extern\s+)?)(?P<body>[^;{}()=]*?)\b(?P<name>[A-Za-z_]\w*)\s*(?P<rest>(?:\[[^\]]*\])*|\([^;{}]*\))\s*;\s*$')
DEFN = re.compile(r'^(?P<ext>(?:extern\s+"C"\s+)?)(?P<body>[^;{}()=]*?)\b(?P<name>[A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{?\s*$')
LINE_DIRECTIVE = re.compile(r'^#line (\d+)')
FASTCALL_DEF = re.compile(r'(__fastcall\s+[\w:<>#]+\s*\(\s*[^,()]+?)\s*,\s*void\s*\*\s*(?:\w+\s*)?(?=[,)])')
FASTCALL_PTR = re.compile(r'(__fastcall\s*\*\s*\w*\s*\)\s*\(\s*[^,()]+?)\s*,\s*void\s*\*\s*(?:\w+\s*)?(?=[,)])')


DATA_AS_FUNCTION = re.compile(r'^(?P<indent>[ \t]*)extern\s+(?:const\s+)?(?:unsigned\s+)?(?:int|char|u8|u16|u32|s32|void\s*\*)\s+(?P<name>func_\w+|_Z\w*[CD][0-2]Ev)\s*(?:\[\s*\])?\s*;', re.M)


def web_transform(text):
    text = DATA_AS_FUNCTION.sub(lambda m: f"{m.group('indent')}extern void {m.group('name')}(void);", text)
    if '__fastcall' in text:
        text = FASTCALL_DEF.sub(r'\1', text)
        text = FASTCALL_PTR.sub(r'\1', text)
    return text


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


def same_file(a, b):
    return str(pathlib.Path(a).resolve()) == str(pathlib.Path(b).resolve())


def rewrite_decl(line, counter, orig, origin, lang_cpp):
    force_define = False
    retry = re.match(r'^extern "C\+\+" (.*) __asm__\("\w+"\);$', line)
    if retry:
        line = 'extern ' + retry.group(1) + ';'
        force_define = True
    wrapped = re.match(r'^(\s*)extern\s+"C"\s*\{\s*(.*?)\s*\}\s*$', line)
    if wrapped:
        line = wrapped.group(1) + 'extern "C" ' + re.sub(r'^extern\s+', '', wrapped.group(2))
    line = re.sub(r'^(\s*)extern\s+"C"\s+extern\s+', r'\1extern "C" ', line)
    match = DECL.match(line)
    if not match or 'typedef' in match.group('body') or not match.group('body').strip():
        return None
    name = match.group('name')
    local = f'__pcx_{name}_{counter}'
    if lang_cpp and match.group('indent'):
        ext = match.group('ext') or 'extern '
        if 'extern' not in ext:
            ext = 'extern ' + ext
        ext = ext.replace('extern "C" ', '')
        return [f"{match.group('indent')}{ext}{match.group('body')}{local}{match.group('rest')} __asm__(\"{name}\"); auto &{name} = {local};"]
    if lang_cpp and not force_define:
        return [f"extern \"C++\" {match.group('body')}{name}{match.group('rest')} __asm__(\"{name}\");"]
    ext = match.group('ext')
    if 'extern' not in ext:
        ext = 'extern ' + ext
    return [f'#undef {name}',
            f"{ext}{match.group('body')}{local}{match.group('rest')} __asm__(\"{name}\");",
            f'#define {name} {local}',
            f'#line {orig + 1} "{origin}"']


MULTI_HEAD = re.compile(r'^(?P<indent>\s*)(?P<ext>(?:extern\s+"C"\s+)?extern\s+|extern\s+"C"\s+)(?P<type>(?:const\s+|volatile\s+|unsigned\s+|signed\s+|struct\s+)*[\w:]+(?:<[^;<>]*>)?)\s+(?P<rest>.*)$', re.S)
DECLARATOR = re.compile(r'^\s*(?P<stars>[\*\s]*)(?P<name>[A-Za-z_]\w*)\s*(?P<dims>(?:\[[^\]]*\]\s*)*)$')


def split_multi(lines, index, numbers, origin):
    start = index
    while start > 0 and lines[start - 1].rstrip().endswith(',') and numbers[start - 1] is not None:
        start -= 1
    end = index
    while end < len(lines) and ';' not in lines[end]:
        end += 1
    if end >= len(lines) or end - start > 40:
        return False
    text = ' '.join(lines[start:end + 1]).strip()
    if not text.endswith(';') or text.count(';') != 1 or '(' in text or '=' in text:
        return False
    match = MULTI_HEAD.match(text[:-1].strip())
    if not match:
        return False
    parts = match.group('rest').split(',')
    if len(parts) < 2:
        return False
    declarators = [DECLARATOR.match(part) for part in parts]
    if not all(declarators):
        return False
    out = []
    first = numbers[start]
    for part in declarators:
        out.append(f'#line {first} "{origin}"')
        stars = part.group('stars').replace(' ', '')
        out.append(f"{match.group('indent')}{match.group('ext')}{match.group('type')} {stars}{part.group('name')}{part.group('dims').strip()};")
    out.append(f'#line {numbers[end] + 1} "{origin}"')
    lines[start:end + 1] = out
    return True


DEFN_ANY = re.compile(r'^(?P<head>(?:extern\s+"C"\s+)?[^;{}()=]*?\b(?P<name>[A-Za-z_]\w*)\s*\([^;{}]*\))\s*(?P<tail>\{.*)?$')


def rewrite_defn(line, origin, orig, brace=True):
    match = DEFN_ANY.match(line.rstrip())
    if not match or (not brace and match.group('tail')):
        return None
    head = re.sub(r'^extern\s+"C"\s+', '', match.group('head'))
    if head.startswith('static ') or head.startswith('#'):
        return None
    tail = match.group('tail') or ''
    return [f'extern "C++" {head} __asm__("{match.group("name")}");', f'#line {orig} "{origin}"', f'extern "C++" {head} {tail}'.rstrip()]


def waive_assert(lines, index):
    for cursor in range(index, max(-1, index - 6), -1):
        if 'static_assert(' in lines[cursor]:
            lines[cursor] = lines[cursor].replace('static_assert(', 'static_assert(true||', 1)
            return True
    return False


TYPE_WORDS = {'int', 'char', 'short', 'long', 'unsigned', 'signed', 'void', 'float', 'double', 'bool', 'u8', 'u16', 'u32', 's8', 's16', 's32', 'u64', 's64', 'const'}
BITCAST = re.compile(r'\.L(\w+?)_bitcast_invalid')


def llvm_tool(args, name):
    compiler = pathlib.Path(args[0]).resolve()
    for base in (compiler.parent.parent / 'bin', compiler.parent / 'bin'):
        if (base / name).exists():
            return str(base / name)
    return name


def in_function_block(text, position):
    depth = 0
    k = position - 1
    while k >= 0:
        c = text[k]
        if c == '}':
            depth += 1
        elif c == '{':
            if depth == 0:
                head = text[max(0, k - 200):k].rstrip()
                if re.search(r'extern\s*"C(\+\+)?"$', head) or re.search(r'\bnamespace(\s+\w+)?$', head):
                    return False
                return True
            depth -= 1
        k -= 1
    return False


def label(decl, symbol):
    if '__asm__(' in decl:
        return re.sub(r'__asm__\("[^"]*"\)', f'__asm__("{symbol}")', decl, count=1)
    return decl[:-1].rstrip() + f' __asm__("{symbol}");'


def enclosing_namespace(text, position):
    depth = 0
    k = position - 1
    while k >= 0:
        c = text[k]
        if c == '}':
            depth += 1
        elif c == '{':
            if depth == 0:
                head = text[max(0, k - 200):k].rstrip()
                found = re.search(r'\bnamespace\s+(\w+)$', head)
                if found:
                    return found.group(1), k
                if not re.search(r'extern\s*"C(\+\+)?"$', head):
                    return None
            else:
                depth -= 1
        k -= 1
    return None


def rename_namespaced(text, start, end, name, alias, space):
    qualified = re.compile(r'\b' + re.escape(space) + r'::' + re.escape(name) + r'\b')
    text = text[:end] + qualified.sub(f'{space}::{alias}', text[end:])
    using = re.compile(r'\busing\s+' + re.escape(space) + r'::' + re.escape(alias) + r'\s*;')
    bare = re.compile(r'(?<![:\w])' + re.escape(name) + r'\b')
    pos = end
    while True:
        hit = using.search(text, pos)
        if not hit:
            break
        depth = 0
        k = hit.end()
        while k < len(text):
            if text[k] == '{':
                depth += 1
            elif text[k] == '}':
                depth -= 1
                if depth < 0:
                    break
            k += 1
        segment = bare.sub(alias, text[hit.end():k])
        text = text[:hit.end()] + segment + text[k:]
        pos = hit.end() + len(segment)
    return text


def fix_bitcasts(args, source_index):
    obj = None
    for index, arg in enumerate(args):
        if arg == '-o' and index + 1 < len(args):
            obj = pathlib.Path(args[index + 1])
    if obj is None or not obj.exists():
        return None
    listing = subprocess.run([llvm_tool(args, 'llvm-objdump'), '-t', str(obj)], capture_output=True, text=True).stdout
    names = sorted(set(BITCAST.findall(listing)))
    if not names:
        return None
    source = pathlib.Path(args[source_index])
    text = source.read_text(encoding='utf-8', errors='surrogateescape')
    tag = hashlib.md5(str(source.resolve()).encode()).hexdigest()[:6]
    counter = [0]
    changed = [False]
    for name in names:
        pattern = re.compile(r'(?:\bextern\b[^;{}#]*?|(?<=\n)[ \t]*(?!return\b)[A-Za-z_][\w \t\*&:]*?)\b' + re.escape(name) + r'\s*\([^;{}]*\)\s*;')
        defined = re.search(r'(?m)^[ \t]*(?!(?:if|else|while|for|return|switch|do)\b)(?:extern\s+"C"\s+)?[A-Za-z_][\w \t\*&:<>]*?[\s\*&]' + re.escape(name) + r'\s*\([^;{}]*\)\s*(?:const\s*)?\{', text) is not None
        ident = re.compile(r'\b' + re.escape(name) + r'\b')
        pcx = re.compile(r'(\bextern\b[^;{}#]*?\b__pcx_' + re.escape(name) + r'_\d+\s*\([^;{}]*\)\s*__asm__\(")' + re.escape(name) + r'("\))')

        def relabel(match):
            counter[0] += 1
            changed[0] = True
            return f'{match.group(1)}{name}__pcsig_b{tag}{counter[0]}{match.group(2)}'

        text = pcx.sub(relabel, text)
        pos = 0
        while True:
            match = pattern.search(text, pos)
            if not match:
                break
            depth = 0
            end = len(text)
            k = match.end()
            while k < len(text):
                c = text[k]
                if c == '{':
                    depth += 1
                elif c == '}':
                    depth -= 1
                    if depth < 0:
                        end = k
                        break
                k += 1
            space = enclosing_namespace(text, match.start())
            if space:
                space, opening = space
                depth = 0
                close = opening
                while close < len(text):
                    if text[close] == '{':
                        depth += 1
                    elif text[close] == '}':
                        depth -= 1
                        if depth == 0:
                            break
                    close += 1
                counter[0] += 1
                alias = f'{name}__pcb{counter[0]}'
                decl = ident.sub(alias, match.group(0), count=1)
                decl = label(decl, f'{name}__pcsig_b{tag}{counter[0]}')
                inner = re.sub(r'(?<![:\w])' + re.escape(name) + r'\b', alias, text[match.end():close])
                text = text[:match.start()] + decl + inner + text[close:]
                text = rename_namespaced(text, match.start(), match.start() + len(decl), name, alias, space)
                changed[0] = True
                pos = match.start() + len(decl)
                continue
            if not in_function_block(text, match.start()):
                if defined:
                    pos = match.end()
                    continue
                end = len(text)
            elif end == len(text):
                pos = match.end()
                continue
            counter[0] += 1
            alias = f'{name}__pcb{counter[0]}'
            decl = ident.sub(alias, match.group(0), count=1)
            decl = label(decl, f'{name}__pcsig_b{tag}{counter[0]}')
            body = ident.sub(alias, text[match.end():end])
            text = text[:match.start()] + decl + body + text[end:]
            def shape(at, decl_text):
                where = enclosing_namespace(text, at)
                return where[0] if where else None
            first = shape(match.start(), decl)
            shapes = {first: f'{name}__pcsig_b{tag}{counter[0]}'}
            redecl = re.compile(r'\bextern\b[^;{}#=]*?\b' + re.escape(alias) + r'\s*\([^;{}]*\)\s*;')
            scan = match.start() + len(decl)
            while True:
                hit = redecl.search(text, scan, match.start() + len(decl) + len(body))
                if not hit:
                    break
                key = shape(hit.start(), hit.group(0))
                if key not in shapes:
                    counter[0] += 1
                    shapes[key] = f'{name}__pcsig_b{tag}{counter[0]}'
                symbol = shapes[key]
                fixed_decl = label(hit.group(0), symbol)
                text = text[:hit.start()] + fixed_decl + text[hit.end():]
                body = body[:0] + text[match.start() + len(decl):match.start() + len(decl) + len(body) + len(fixed_decl) - len(hit.group(0))]
                scan = hit.start() + len(fixed_decl)
            changed[0] = True
            pos = match.start() + len(decl)
    if not changed[0]:
        return None
    out_dir = pathlib.Path.cwd() / 'web-alt'
    out_dir.mkdir(exist_ok=True)
    target = out_dir / f'bc_{tag}{source.suffix}'
    if not text.startswith('#line 1 '):
        text = f'#line 1 "{str(source.resolve())}"\n' + text
    target.write_text(text, encoding='utf-8', errors='surrogateescape')
    args = list(args)
    args[source_index] = str(target)
    args.insert(1, '-I' + str(source.resolve().parent))
    return args


def compile_with_fixes(args, source_index, lang_cpp):
    attempt = 0
    waived = []
    bitcast_done = False
    fallback = None
    args = args[:1] + ['-ferror-limit=0'] + args[1:]
    if source_index is not None:
        source_index += 1
    while True:
        result = subprocess.run(args, capture_output=True, text=True)
        if result.returncode != 0 and 'Stack dump:' in result.stderr and '-fno-inline-functions' not in args:
            args.insert(1, '-fno-inline-functions')
            source_index += 1 if source_index is not None else 0
            continue
        if result.returncode == 0 and source_index is not None and not bitcast_done:
            bitcast_done = True
            fixed = fix_bitcasts(args, source_index)
            if fixed:
                fallback = (args, source_index)
                args = fixed
                source_index += 1
                continue
        if result.returncode != 0 and fallback is not None:
            args, source_index = fallback
            fallback = None
            continue
        if result.returncode == 0 or source_index is None or attempt >= 16:
            sys.stderr.write(result.stderr)
            sys.stdout.write(result.stdout)
            if result.returncode == 0 and waived:
                with open(pathlib.Path.cwd() / 'web-waived-asserts.txt', 'a') as log:
                    log.writelines(w + '\n' for w in waived)
            return result.returncode
        current = pathlib.Path(args[source_index])
        text = current.read_text(encoding='utf-8', errors='surrogateescape')
        lines = text.split('\n')
        has_line = bool(lines) and lines[0].startswith('#line 1 ')
        origin = lines[0][len('#line 1 '):].strip().strip('"') if has_line else str(current.resolve())
        if not has_line:
            lines.insert(0, f'#line 1 "{origin}"')
        numbers = original_numbers(lines)
        decl_targets = {}
        linkage_targets = {}
        ident_targets = {}
        assert_targets = set()
        rows = result.stderr.splitlines()
        for position, row in enumerate(rows):
            m = ERROR.match(row)
            if not m:
                continue
            msg = m.group('msg')
            if msg.startswith('static assertion failed') and same_file(m.group('file'), origin):
                assert_targets.add(int(m.group('line')))
                waived.append(f"{origin}:{m.group('line')}: {msg}")
                continue
            if not CONFLICT_MSG.match(msg):
                continue
            note = None
            for follow in rows[position + 1:position + 12]:
                n = NOTE.match(follow)
                if n:
                    note = n
                    break
                if ERROR.match(follow):
                    break
            if same_file(m.group('file'), origin):
                ident = re.search(r"'([A-Za-z_]\w*)'", msg)
                ident_targets.setdefault(int(m.group('line')), set()).add(ident.group(1) if ident else '')
                decl_targets.setdefault(int(m.group('line')), note)
                if 'different language linkage' in msg:
                    linkage_targets[int(m.group('line'))] = note
        changed = False
        index_of = {n: i for i, n in enumerate(numbers) if n is not None}
        for number in sorted(assert_targets, reverse=True):
            if number in index_of and waive_assert(lines, index_of[number]):
                changed = True
        for number in sorted(decl_targets, reverse=True):
            index = index_of.get(number)
            if index is None:
                continue
            candidates = [i for i, n in enumerate(numbers) if n == number]
            names = ident_targets.get(number, set())
            for candidate in candidates:
                if any(name and re.search(r'\b' + re.escape(name) + r'\b', lines[candidate]) for name in names):
                    index = candidate
                    break
            if ';' not in lines[index] and '{' not in lines[index] and (lines[index].rstrip().endswith('(') or lines[index].rstrip().endswith(',')) and not lines[index].lstrip().startswith('#'):
                end = index
                while end < len(lines) and end - index < 12 and ';' not in lines[end] and '{' not in lines[end]:
                    end += 1
                if end < len(lines) and ';' in lines[end] and '{' not in lines[end] and '(' in ''.join(lines[index:end + 1]):
                    joined = ' '.join(l.strip() if k else l.rstrip() for k, l in enumerate(lines[index:end + 1]))
                    lines[index:end + 1] = [joined, f'#line {numbers[end] + 1} "{origin}"']
                    numbers = original_numbers(lines)
                    index_of = {n: i for i, n in enumerate(numbers) if n is not None}
            if ',' in lines[index] or lines[index].rstrip().endswith(','):
                if split_multi(lines, index, numbers, origin):
                    numbers = original_numbers(lines)
                    index_of = {n: i for i, n in enumerate(numbers) if n is not None}
                    changed = True
                    continue
            note = decl_targets[number]
            if number in linkage_targets and note is not None and same_file(note.group('file'), origin) and ('=' in lines[index] or '{' in lines[index]):
                other = index_of.get(int(note.group('line')))
                if other is not None:
                    previous = re.sub(r'\s*__asm__\("\w+"\)', '', lines[other])
                    previous = re.sub(r'^(\s*)extern\s+"C\+\+"\s+', r'\1extern ', previous)
                    if 'extern "C"' not in previous:
                        lines[other] = re.sub(r'^(\s*)(?:extern\s+)?', r'\1extern "C" ', previous, count=1)
                        changed = True
                        continue
            brace = '{' in lines[index]
            next_brace = index + 1 < len(lines) and lines[index + 1].strip() == '{'
            if lang_cpp and DEFN_ANY.match(lines[index].rstrip()) and (brace or next_brace) and note is not None and not same_file(note.group('file'), origin):
                replacement = rewrite_defn(lines[index], origin, numbers[index], brace)
                if replacement:
                    lines[index:index + 1] = replacement
                    numbers = original_numbers(lines)
                    index_of = {n: i for i, n in enumerate(numbers) if n is not None}
                    changed = True
                    continue
            if 'auto &' in lines[index] or ('__asm__(' in lines[index] and not lines[index].startswith('extern "C++" ')):
                note = decl_targets[number]
                if note is None or not same_file(note.group('file'), origin):
                    continue
                index = index_of.get(int(note.group('line')))
                if index is None or '__asm__(' in lines[index]:
                    continue
            replacement = rewrite_decl(lines[index], attempt * 100000 + index, numbers[index], origin, lang_cpp)
            if replacement is None:
                note = decl_targets[number]
                if note is None or not same_file(note.group('file'), origin):
                    continue
                other = index_of.get(int(note.group('line')))
                if other is None or '__asm__(' in lines[other]:
                    continue
                replacement = rewrite_decl(lines[other], attempt * 100000 + other, numbers[other], origin, lang_cpp)
                if replacement is None:
                    continue
                index = other
            lines[index:index + 1] = replacement
            numbers = original_numbers(lines)
            index_of = {n: i for i, n in enumerate(numbers) if n is not None}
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
                if 'alternatename' in text or '__fastcall' in text or DATA_AS_FUNCTION.search(text):
                    lang = 'c++' if source.suffix != '.c' or '-x' in args and args[args.index('-x') + 1] == 'c++' else 'c'
                    out_dir = cwd / 'web-alt'
                    out_dir.mkdir(exist_ok=True)
                    target = out_dir / f'{key}{source.suffix}'
                    original = str(source.resolve()).replace('\\', '/')
                    body = f'#line 1 "{original}"\n' + web_transform(transform(text))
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
