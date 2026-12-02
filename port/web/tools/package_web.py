import pathlib
import sys
import zipfile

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
    page = html.replace(tag, '<script>\n' + code + '\n</script>')
    (out_dir / 'index.html').write_text(page, encoding='utf-8')
    (out_dir / '.nojekyll').write_text('')
    with zipfile.ZipFile(out_dir / 'sm64ds-web.zip', 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.write(out_dir / 'index.html', 'sm64ds-web/index.html')
    print(out_dir / 'index.html')

if __name__ == '__main__':
    main()
