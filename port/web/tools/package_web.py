import json
import pathlib
import re
import sys
import zipfile

def rom_map(build):
    manifest = build / 'web-rom-map.json'
    linker_map = build / 'sm64ds_pc.map'
    if not manifest.is_file() or not linker_map.is_file():
        print('warning: no ROM data map; game data tables stay empty')
        return None
    data = json.loads(manifest.read_text())
    wanted = {(e[0], e[1]) for e in data['entries']}
    where = {}
    pattern = re.compile(r'^\s*([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+(\S+\.o):\((\S+)\)$')
    symbol = re.compile(r'^\s*([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)\s+(\S+)$')
    symbols = {}
    for line in linker_map.read_text(errors='replace').splitlines():
        match = pattern.match(line)
        if match:
            if (match.group(3), match.group(4)) in wanted:
                where[(match.group(3), match.group(4))] = (int(match.group(1), 16), int(match.group(2), 16))
            continue
        match = symbol.match(line)
        if match and not match.group(3).startswith('.'):
            symbols.setdefault(match.group(3), (int(match.group(1), 16), int(match.group(2), 16)))
    for obj, segment in wanted - set(where):
        name = segment.split('.', 2)[-1] if segment.startswith('.') else segment
        if name in symbols:
            where[(obj, segment)] = symbols[name]
    runs = []
    missing = 0
    for obj, segment, offset, source, length in data['entries']:
        found = where.get((obj, segment))
        if not found or offset + length > found[1]:
            missing += 1
            continue
        runs.extend((found[0] + offset, source, length))
    if missing:
        print(f'warning: {missing} ROM data runs not placed')
    return {'modules': [[m[0], m[1]] for m in data['modules']], 'runs': runs}


def main():
    shell = pathlib.Path(sys.argv[1])
    script = pathlib.Path(sys.argv[2])
    out_dir = pathlib.Path(sys.argv[3])
    out_dir.mkdir(parents=True, exist_ok=True)
    html = shell.read_text(encoding='utf-8')
    code = script.read_text(encoding='utf-8').replace('</script', '<\\/script')
    tag = '<script src="sm64ds_pc.js"></script>'
    if html.count(tag) != 1:
        raise SystemExit('shell script tag missing')
    mapping = rom_map(script.resolve().parent)
    prefix = '<script>var SM64DS_ROM_MAP=' + json.dumps(mapping, separators=(',', ':')) + ';</script>\n'
    page = html.replace(tag, prefix + '<script>\n' + code + '\n</script>')
    (out_dir / 'index.html').write_text(page, encoding='utf-8')
    (out_dir / '.nojekyll').write_text('')
    with zipfile.ZipFile(out_dir / 'sm64ds-web.zip', 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.write(out_dir / 'index.html', 'sm64ds-web/index.html')
    if len(sys.argv) > 4:
        site = pathlib.Path(sys.argv[4])
        (site / 'index.html').write_text(page, encoding='utf-8')
        (site / '.nojekyll').write_text('')
    print(out_dir / 'index.html')

if __name__ == '__main__':
    main()
