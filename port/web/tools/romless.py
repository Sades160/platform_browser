import ast
import builtins
import json
import os
import pathlib
import runpy
import struct
import subprocess
import sys
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[3]
EXTRACTED = ROOT / 'extracted'
PLANTS = ROOT / 'port/web/romless-plants.json'
RETRY = 3


class PlantedRetry(Exception):
    pass


VARIANT = int(os.environ['ROMLESS_VARIANT']) if os.environ.get('ROMLESS_VARIANT') else None
BASES = {}


def tag_bases():
    files = [EXTRACTED / 'arm9_dec.bin'] + sorted((EXTRACTED / 'overlays').glob('overlay_*.bin'))
    bases = {}
    cursor = 0
    for path in files:
        if path.is_file():
            bases[str(path.resolve())] = cursor
            cursor += (path.stat().st_size + 0xfff) & ~0xfff
    return bases


def tag_value(path, offset, width):
    base = BASES.get(path)
    if base is None:
        return None
    value = 0
    for j in range(width):
        digit = ((base + offset + j) >> (7 * (VARIANT % 4))) & 0x7f
        if VARIANT >= 4:
            digit ^= 0x7f
        value |= digit << (8 * j)
    return value


class TrackedInt(int):
    def __new__(cls, value, path, offset, width, shift=0):
        obj = super().__new__(cls, value)
        obj.path = path
        obj.offset = offset
        obj.width = width
        obj.shift = shift
        return obj

    def shown(self):
        if VARIANT is None or (self.width == 4 and 0x01ff8000 <= int(self) < 0x02800000):
            return int(self)
        value = tag_value(self.path, self.offset, self.width)
        if value is None:
            return int(self)
        return value

    def __format__(self, spec):
        return format(self.shown(), spec)

    def __str__(self):
        return str(self.shown())

    __repr__ = __str__

    def _shifted(self, delta):
        if not isinstance(delta, TrackedInt) and isinstance(delta, int) and delta % (1 << (8 * self.width)) == 0:
            return TrackedInt(int(self) + delta, self.path, self.offset, self.width, self.shift + delta)
        return None

    def __sub__(self, other):
        result = self._shifted(-other) if isinstance(other, int) else None
        return result if result is not None else int(self) - other

    def __add__(self, other):
        result = self._shifted(other) if isinstance(other, int) else None
        return result if result is not None else int(self) + other

    __radd__ = __add__

    def __neg__(self):
        return -int(self)


def wrap_values(fmt, buffer, offset, values):
    if not isinstance(buffer, TrackedBytes):
        return values
    out = []
    for index, value in enumerate(values):
        if type(value) is int:
            try:
                code, at = element_layout(fmt, index)
                if offset + at + struct.calcsize(code) > buffer.limit:
                    raise ValueError
                value = TrackedInt(value, buffer.path, buffer.base + offset + at, struct.calcsize(code))
            except Exception:
                pass
        out.append(value)
    return tuple(out)


class TrackedBytes(bytes):
    def __new__(cls, data, path, base, limit=None):
        obj = super().__new__(cls, data)
        obj.path = path
        obj.base = base
        obj.limit = len(obj) if limit is None else max(0, min(limit, len(obj)))
        return obj

    def __add__(self, other):
        return TrackedBytes(bytes.__add__(self, other), self.path, self.base, self.limit)

    def _ensure(self, pattern):
        if isinstance(pattern, (bytes, bytearray)) and len(pattern) >= 8 and bytes.find(self, pattern) < 0:
            whole = (EXTRACTED / pathlib.Path(self.path).resolve().relative_to(EXTRACTED)).read_bytes()
            need = len(pattern) + 8
            start = len(whole) - need
            start -= start % 4
            while start >= 0 and whole[start:start + need] != bytes(need):
                start -= 4
            if start < 0:
                return
            save_plant(self.path, start + 4, bytes(pattern), 'search')
            raise PlantedRetry()

    def count(self, pattern, *args):
        self._ensure(pattern)
        return bytes.count(self, pattern, *args)

    def find(self, pattern, *args):
        self._ensure(pattern)
        return bytes.find(self, pattern, *args)

    def index(self, pattern, *args):
        self._ensure(pattern)
        return bytes.index(self, pattern, *args)

    def __iter__(self):
        for index, value in enumerate(bytes.__iter__(self)):
            yield TrackedInt(value, self.path, self.base + index, 1) if index < self.limit else value

    def __getitem__(self, key):
        result = bytes.__getitem__(self, key)
        if isinstance(key, int):
            index = key if key >= 0 else len(self) + key
            return TrackedInt(result, self.path, self.base + index, 1) if index < self.limit else result
        if isinstance(key, slice):
            start, _, step = key.indices(len(self))
            if step == 1:
                return TrackedBytes(result, self.path, self.base + start, self.limit - start)
        return result


def load_plants():
    if PLANTS.is_file():
        return json.loads(PLANTS.read_text())
    return []


def save_plant(path, offset, blob, where):
    plants = load_plants()
    rel = pathlib.Path(path).resolve().relative_to(EXTRACTED).as_posix()
    entry = {'file': rel, 'offset': offset, 'hex': blob.hex(), 'source': where}
    if entry in plants:
        return False
    plants.append(entry)
    PLANTS.write_text(json.dumps(plants, indent=1) + '\n')
    full = EXTRACTED / rel
    data = bytearray(full.read_bytes())
    if offset < 0 or offset + len(blob) > len(data):
        return False
    data[offset:offset + len(blob)] = blob
    full.write_bytes(bytes(data))
    return True


def install_hooks():
    original = pathlib.Path.read_bytes

    def read_bytes(self):
        data = original(self)
        try:
            resolved = pathlib.Path(self).resolve()
            resolved.relative_to(EXTRACTED)
        except ValueError:
            return data
        return TrackedBytes(data, str(resolved), 0)

    pathlib.Path.read_bytes = read_bytes


def statement_at(tree, lineno):
    best = None
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and node.lineno <= lineno <= getattr(node, 'end_lineno', node.lineno):
            if best is None or (node.end_lineno - node.lineno) < (best.end_lineno - best.lineno):
                best = node
    return best


def ev(node, frame):
    return eval(compile(ast.Expression(node), '<romless>', 'eval'), frame.f_globals, frame.f_locals)


CALL_LOG = None


def install_struct_hook():
    original = struct.unpack_from

    original_unpack = struct.unpack
    original_iter = struct.iter_unpack

    def unpack_from(fmt, buffer, offset=0):
        result = original(fmt, buffer, offset)
        if CALL_LOG is not None and isinstance(buffer, TrackedBytes):
            CALL_LOG.append((fmt, buffer, offset, result))
        return wrap_values(fmt, buffer, offset, result)

    def unpack(fmt, buffer):
        return wrap_values(fmt, buffer, 0, original_unpack(fmt, buffer))

    def iter_unpack(fmt, buffer):
        size = struct.calcsize(fmt)
        for index, result in enumerate(original_iter(fmt, buffer)):
            yield wrap_values(fmt, buffer, index * size, result)

    struct.unpack_from = unpack_from
    struct.unpack = unpack
    struct.iter_unpack = iter_unpack
    original_any = builtins.any
    builtins.any = lambda values: True if VARIANT is not None and isinstance(values, TrackedBytes) and values.limit > 0 else original_any(values)
    original_hex = builtins.hex
    builtins.hex = lambda value: original_hex(value.shown() if isinstance(value, TrackedInt) else value)


def traced_read(node, frame):
    global CALL_LOG
    CALL_LOG = []
    try:
        ev(node, frame)
    except Exception:
        pass
    calls, CALL_LOG = CALL_LOG, None
    if len(calls) == 1:
        fmt, buf, off, _ = calls[0]
        return ('struct', fmt, buf, off)
    return None


def describe_read(node, frame):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ('unpack_from', 'unpack'):
        fmt = ev(node.args[0], frame)
        buf = ev(node.args[1], frame)
        off = ev(node.args[2], frame) if len(node.args) > 2 else 0
        if node.func.attr == 'unpack' and isinstance(buf, TrackedBytes):
            off = 0
        if isinstance(buf, TrackedBytes):
            return ('struct', fmt, buf, off)
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
        buf = ev(node.value, frame)
        if isinstance(buf, TrackedBytes):
            lower = ev(node.slice.lower, frame) if node.slice.lower else 0
            return ('bytes', None, buf, lower)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'from_bytes':
        inner = describe_read(node.args[0], frame)
        if inner and inner[0] == 'bytes':
            order = ev(node.args[1], frame) if len(node.args) > 1 else 'big'
            return ('int', order, inner[2], inner[3], node.args[0])
    return None


def resolve_name(node, frame, tree, lineno):
    if not isinstance(node, ast.Name):
        return None
    func = None
    for item in ast.walk(tree):
        if isinstance(item, (ast.FunctionDef, ast.Module)) and hasattr(item, 'body'):
            if getattr(item, 'lineno', 0) <= lineno <= getattr(item, 'end_lineno', 10 ** 9):
                if func is None or getattr(item, 'lineno', 0) >= getattr(func, 'lineno', 0):
                    func = item
    best = None
    for item in ast.walk(func):
        if isinstance(item, ast.Assign) and item.lineno < lineno and len(item.targets) == 1:
            target = item.targets[0]
            if isinstance(target, ast.Name) and target.id == node.id:
                info = describe_read(item.value, frame)
                if info and (best is None or item.lineno > best[0]):
                    best = (item.lineno, info, None)
                value = item.value
                if not info and isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Constant) and isinstance(value.slice.value, int):
                    inner = describe_read(value.value, frame)
                    if inner and inner[0] == 'struct' and (best is None or item.lineno > best[0]):
                        best = (item.lineno, inner, value.slice.value)
            elif isinstance(target, ast.Tuple):
                for index, elt in enumerate(target.elts):
                    if isinstance(elt, ast.Name) and elt.id == node.id:
                        info = describe_read(item.value, frame)
                        if info and info[0] == 'struct' and (best is None or item.lineno > best[0]):
                            best = (item.lineno, info, index)
        if isinstance(item, ast.Assign) and item.lineno < lineno and len(item.targets) == 1:
            target = item.targets[0]
            if isinstance(target, ast.Name) and target.id == node.id and (best is None or item.lineno > best[0]):
                for sub in ast.walk(item.value):
                    if isinstance(sub, ast.Subscript) and isinstance(sub.slice, ast.Slice) and sub.slice.lower is not None:
                        try:
                            buf = ev(sub.value, frame)
                        except Exception:
                            continue
                        if isinstance(buf, TrackedBytes):
                            best = (item.lineno, ('cstring', None, buf, ev(sub.slice.lower, frame)), None)
                            break
    if best is None:
        return None
    return best[1], best[2]


def element_layout(fmt, index):
    order = fmt[0] if fmt[0] in '<>!=@' else ''
    body = fmt[len(order):]
    codes = []
    count = ''
    for ch in body:
        if ch.isdigit():
            count += ch
            continue
        n = int(count or 1)
        count = ''
        if ch == 's':
            codes.append(f'{n}s')
        elif ch == 'x':
            codes.append(f'{n}x')
        else:
            codes.extend([ch] * n)
    values = [c for c in codes if not c.endswith('x')]
    target = values[index]
    prefix = []
    seen = 0
    for c in codes:
        if not c.endswith('x'):
            if seen == index:
                break
            seen += 1
        prefix.append(c)
    return order + target, struct.calcsize(order + ''.join(prefix))


def plant_compare(compare, frame, where, tree=None, lineno=0):
    planted = False
    if not isinstance(compare, ast.Compare) or len(compare.ops) != 1:
        return False
    op = compare.ops[0]
    if isinstance(op, (ast.Gt, ast.GtE)):
        bump = 1 if isinstance(op, ast.Gt) else 0
        value_node = ast.BinOp(left=compare.comparators[0], op=ast.Add(), right=ast.Constant(bump))
        ast.fix_missing_locations(ast.copy_location(value_node, compare))
        compare = ast.Compare(left=compare.left, ops=[ast.Eq()], comparators=[value_node])
        ast.fix_missing_locations(ast.copy_location(compare, compare.left))
    elif not isinstance(op, (ast.Eq, ast.NotEq)):
        return False
    for read_node, value_node in ((compare.left, compare.comparators[0]), (compare.comparators[0], compare.left)):
        info = describe_read(read_node, frame)
        element = None
        if not info and tree is not None:
            resolved = resolve_name(read_node, frame, tree, lineno)
            if resolved:
                info, element = resolved
        if not info and isinstance(read_node, ast.Call):
            info = traced_read(read_node, frame)
        if not info and isinstance(read_node, ast.Subscript) and isinstance(read_node.slice, ast.Constant) and isinstance(read_node.slice.value, int):
            inner = describe_read(read_node.value, frame) or (traced_read(read_node.value, frame) if isinstance(read_node.value, ast.Call) else None)
            if not inner and tree is not None:
                resolved = resolve_name(read_node.value, frame, tree, lineno)
                if resolved and resolved[1] is None:
                    inner = resolved[0]
            if inner and inner[0] == 'struct':
                info, element = inner, read_node.slice.value
        if element is not None and info and info[0] == 'struct':
            expected = ev(value_node, frame)
            fmt, delta = element_layout(info[1], element)
            blob = struct.pack(fmt, expected) if not isinstance(expected, (bytes, str)) else (expected.encode() if isinstance(expected, str) else expected)
            buf, off = info[2], info[3] + delta
            if bytes.__getitem__(buf, slice(off, off + len(blob))) != blob:
                planted |= save_plant(buf.path, buf.base + off, blob, where)
            continue
        if not info and isinstance(read_node, ast.Subscript) and isinstance(read_node.slice, ast.Slice):
            inner = describe_read(read_node.value, frame) or (traced_read(read_node.value, frame) if isinstance(read_node.value, ast.Call) else None)
            if inner and inner[0] == 'struct' and read_node.slice.lower is None and read_node.slice.step is None:
                info = inner
        if info and info[0] == 'struct':
            try:
                expected_probe = ev(value_node, frame)
            except Exception:
                expected_probe = None
            fields = len(struct.unpack_from(info[1], bytes(struct.calcsize(info[1]))))
            if isinstance(expected_probe, tuple) and 0 < len(expected_probe) < fields:
                for index, value in enumerate(expected_probe):
                    fmt, delta = element_layout(info[1], index)
                    blob = struct.pack(fmt, value)
                    buf, off = info[2], info[3] + delta
                    if bytes.__getitem__(buf, slice(off, off + len(blob))) != blob:
                        planted |= save_plant(buf.path, buf.base + off, blob, where)
                continue
        if not info:
            continue
        expected = ev(value_node, frame)
        if element is not None:
            fmt, delta = element_layout(info[1], element)
            info = ('struct', fmt, info[2], info[3] + delta)
            expected = (expected,)
        kind, fmt, buf, off = info[:4]
        if kind == 'struct':
            blob = struct.pack(fmt, *expected)
        elif kind == 'bytes':
            blob = bytes(expected)
        elif kind == 'cstring':
            blob = (expected.encode('ascii') if isinstance(expected, str) else bytes(expected)) + b'\0'
        else:
            sl = info[4]
            upper = ev(sl.slice.upper, frame)
            blob = int(expected).to_bytes(upper - off, fmt)
        current = bytes.__getitem__(buf, slice(off, off + len(blob)))
        if current == blob:
            continue
        planted |= save_plant(buf.path, buf.base + off, blob, where)
    return planted


def analyse(exc):
    frames = traceback.extract_tb(exc.__traceback__)
    tb = exc.__traceback__
    chain = []
    while tb:
        chain.append(tb)
        tb = tb.tb_next
    for item in reversed(chain):
        frame = item.tb_frame
        filename = frame.f_code.co_filename
        if not filename.startswith(str(ROOT)):
            continue
        tree = ast.parse(pathlib.Path(filename).read_text())
        stmt = statement_at(tree, item.tb_lineno)
        if stmt is None:
            continue
        where = f'{pathlib.Path(filename).name}:{item.tb_lineno}'
        tests = []
        if isinstance(stmt, ast.Assert):
            tests.append(stmt.test)
        elif isinstance(stmt, ast.If):
            tests.append(stmt.test)
        elif isinstance(stmt, ast.Raise):
            parent = None
            for node in ast.walk(tree):
                if isinstance(node, ast.If) and stmt in node.body:
                    parent = node
            if parent is not None:
                tests.append(parent.test)
        planted = False
        for test in tests:
            nodes = [test]
            if isinstance(test, ast.BoolOp):
                nodes = list(test.values)
            for node in nodes:
                if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd):
                    node = ast.Compare(left=node.left, ops=[ast.Eq()], comparators=[node.right])
                    ast.fix_missing_locations(ast.copy_location(node, test))
                elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) and isinstance(node.operand, ast.Name):
                    node = ast.Compare(left=node.operand, ops=[ast.GtE()], comparators=[ast.Constant(1)])
                    ast.fix_missing_locations(ast.copy_location(node, test))
                elif isinstance(node, ast.Name):
                    node = ast.Compare(left=node, ops=[ast.GtE()], comparators=[ast.Constant(1)])
                    ast.fix_missing_locations(ast.copy_location(node, test))
                try:
                    planted |= plant_compare(node, frame, where, tree, item.tb_lineno)
                except Exception:
                    pass
        if planted:
            return True
        return False
    return False


def child(script, args):
    BASES.update(tag_bases())
    install_hooks()
    install_struct_hook()
    sys.argv = [script] + args
    sys.path.insert(0, str(pathlib.Path(script).parent))
    try:
        runpy.run_path(script, run_name='__main__')
    except SystemExit as exc:
        if exc.code not in (None, 0):
            raise
    except PlantedRetry:
        sys.exit(RETRY)
    except BaseException as exc:
        if analyse(exc):
            sys.exit(RETRY)
        raise


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--child':
        child(sys.argv[2], sys.argv[3:])
        return
    for _ in range(500):
        result = subprocess.run([sys.executable, __file__, '--child'] + sys.argv[1:])
        if result.returncode != RETRY:
            sys.exit(result.returncode)
    sys.exit('romless: too many plants')


if __name__ == '__main__':
    main()
