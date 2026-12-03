import json
import os
import pathlib
import subprocess
import sys
import time

VARIANTS = 8


def leb(data, pos):
    result = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7f) << shift
        shift += 7
        if not byte & 0x80:
            return result, pos


def segments(path):
    data = path.read_bytes()
    if data[:4] != b'\0asm':
        return {}
    pos = 8
    blobs = []
    names = []
    while pos < len(data):
        sid = data[pos]
        size, body = leb(data, pos + 1)
        end = body + size
        if sid == 11:
            count, p = leb(data, body)
            for _ in range(count):
                flags, p = leb(data, p)
                if flags == 0 or flags == 2:
                    if flags == 2:
                        _, p = leb(data, p)
                    _, p = leb(data, p + 1)
                    p += 1
                n, p = leb(data, p)
                blobs.append(data[p:p + n])
                p += n
        elif sid == 0:
            n, p = leb(data, body)
            if data[p:p + n] == b'linking':
                p += n
                _, p = leb(data, p)
                while p < end:
                    kind = data[p]
                    length, payload = leb(data, p + 1)
                    if kind == 5:
                        count, q = leb(data, payload)
                        for _ in range(count):
                            n, q = leb(data, q)
                            names.append(data[q:q + n].decode('utf-8', 'replace'))
                            q += n
                            _, q = leb(data, q)
                            _, q = leb(data, q)
                    p = payload + length
        pos = end
    out = {}
    for i, blob in enumerate(blobs):
        name = names[i] if i < len(names) else f'#{i}'
        for prefix in ('.data.', '.bss.', '.rodata.', '.tdata.'):
            if name.startswith(prefix):
                out[name[len(prefix):]] = (name, blob)
                break
        else:
            out[name] = (name, blob)
    return out


def objects(build):
    out = subprocess.run(['ninja', '-t', 'targets', 'all'], cwd=build, capture_output=True, text=True, check=True).stdout
    found = []
    for line in out.splitlines():
        target = line.split(':', 1)[0]
        if target.endswith('.o') and ('CMakeFiles/sm64ds_pc.dir/' in target or 'CMakeFiles/ntr.dir/' in target):
            found.append(target)
    return found


def rebuild(build, root, targets, variant):
    env = dict(os.environ)
    env.pop('ROMLESS_VARIANT', None)
    if variant is not None:
        env['ROMLESS_VARIANT'] = str(variant)
    now = time.time()
    for path in list((root / 'extracted').rglob('*.bin')) + [root / 'port/tools/romdata.py']:
        os.utime(path, (now, now))
    log = build / f'web-rom-map-{"base" if variant is None else variant}.log'
    (build / 'pc-boot-sources.cmake').unlink(missing_ok=True)
    with log.open('w') as handle:
        configured = subprocess.run(['cmake', '.'], cwd=build, env=env, stdout=handle, stderr=subprocess.STDOUT)
        if configured.returncode:
            sys.exit(f'configure failed for variant {variant}; see {log}')
        result = subprocess.run(['ninja', '-k', '0'] + targets, cwd=build, env=env, stdout=handle, stderr=subprocess.STDOUT)
    if result.returncode:
        sys.exit(f'build failed for variant {variant}; see {log}')


def reanalyse(build):
    import pickle
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    import romless
    root = pathlib.Path(__file__).resolve().parents[3]
    analyse(build, root, romless.tag_bases(), pickle.loads((build / 'web-rom-map.pickle').read_bytes()))


def main():
    if len(sys.argv) > 2 and sys.argv[2] == '--analyse':
        reanalyse(pathlib.Path(sys.argv[1]).resolve())
        return
    build = pathlib.Path(sys.argv[1]).resolve()
    root = pathlib.Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    import romless
    bases = romless.tag_bases()
    targets = objects(build)
    before = {t: (build / t).stat().st_mtime_ns for t in targets if (build / t).exists()}
    base = {}
    variants = []
    for variant in range(VARIANTS):
        rebuild(build, root, targets, variant)
        changed = {}
        for t in targets:
            path = build / t
            if path.exists() and path.stat().st_mtime_ns != before.get(t):
                changed[t] = segments(path)
        variants.append(changed)
        print(f'variant {variant}: {len(changed)} objects rebuilt', flush=True)
    rebuild(build, root, targets, None)
    import pickle
    (build / 'web-rom-map.pickle').write_bytes(pickle.dumps(variants))
    analyse(build, root, bases, variants)


def analyse(build, root, bases, variants):
    base = {}
    for t in set().union(*variants):
        base[t] = segments(build / t)
    entries = []
    skipped = []
    for t, segs in base.items():
        keys = set(segs)
        for v in variants:
            keys |= set(v.get(t, {}))
        for key in sorted(keys):
            name, blob = segs.get(key, (None, None))
            views = [v.get(t, {}).get(key, (None, None))[1] for v in variants]
            if blob is None and views[0] is not None and all(view is not None and len(view) == len(views[0]) for view in views):
                skipped.append(f'{t} {key} absent-in-base')
                continue
            if blob is None:
                continue
            if any(view is None for view in views) and name.startswith('.bss.'):
                views = [bytes(len(blob)) if view is None else view for view in views]
            if any(view is None or len(view) != len(blob) for view in views):
                skipped.append(f'{t} {key}')
                continue
            if all(view == blob for view in views):
                continue
            run = None
            for i in range(len(blob)):
                digits = [views[k][i] for k in range(VARIANTS)]
                if all(digits[k] ^ digits[k + 4] == 0x7f for k in range(4)):
                    g = sum(digits[k] << (7 * k) for k in range(4))
                    if run and run[3] + run[4] == g and run[2] + run[4] == i:
                        run[4] += 1
                        continue
                    run = [t, name, i, g, 1]
                    entries.append(run)
                else:
                    run = None
    modules = [[pathlib.Path(p).relative_to(root / 'extracted').as_posix(), b, pathlib.Path(p).stat().st_size] for p, b in sorted(bases.items(), key=lambda x: x[1])]
    (build / 'web-rom-map.json').write_text(json.dumps({'modules': modules, 'entries': entries, 'skipped': skipped}))
    print(f'entries={len(entries)} bytes={sum(e[4] for e in entries)} skipped={len(skipped)}')


if __name__ == '__main__':
    main()
