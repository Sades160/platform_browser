import pathlib
import re
import sys

ERROR = re.compile(r"^(?P<file>/[^:]+):(?P<line>\d+):\d+: error: definition with same mangled name '[^']+' as another definition")
NOTE = re.compile(r"^(?P<file>/[^:]+):(?P<line>\d+):\d+: note: previous definition is here")


def extern_c_line(lines, index):
    return lines[index].lstrip().startswith('extern "C"')


def statement_end(lines, index):
    depth = 0
    seen = False
    for cursor in range(index, len(lines)):
        for ch in lines[cursor]:
            if ch == '{':
                depth += 1
                seen = True
            elif ch == '}':
                depth -= 1
        if seen and depth == 0:
            return cursor
        if not seen and lines[cursor].rstrip().endswith(';'):
            return cursor
    return index


def main():
    log = pathlib.Path(sys.argv[1]).read_text().splitlines()
    targets = {}
    for i, row in enumerate(log):
        m = ERROR.match(row)
        if not m:
            continue
        for follow in log[i + 1:i + 8]:
            n = NOTE.match(follow)
            if n and n.group('file') == m.group('file'):
                targets.setdefault(m.group('file'), set()).update({int(m.group('line')) - 1, int(n.group('line')) - 1})
                break
    for path, indices in targets.items():
        lines = pathlib.Path(path).read_text().splitlines(keepends=True)
        spans = []
        for index in sorted(indices):
            if extern_c_line(lines, index):
                spans.append((index, statement_end(lines, index)))
        for start, end in sorted(spans, reverse=True):
            if start > 0 and lines[start - 1].strip() == '#if !defined(__EMSCRIPTEN__)':
                continue
            lines.insert(end + 1, '#endif\n')
            lines.insert(start, '#if !defined(__EMSCRIPTEN__)\n')
        pathlib.Path(path).write_text(''.join(lines))
        print(path, len(spans))


if __name__ == '__main__':
    main()
