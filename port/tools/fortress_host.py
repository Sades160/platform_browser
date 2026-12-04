import struct

ENTER = ('02111fac', '02111f4c', '02111ee0', '02111e60', '02111dd4', '02111d8c', '02111d28')
STATE = ('02111f6c', '02111eec', '02111e80', '02111df4', '02111d98', '02111d4c', '02111ce0')


def transform_dossunbar(root, text):
    raw = (root / 'extracted/overlays/overlay_0015.bin').read_bytes()
    base = 0x021111a0
    pmf = lambda a: struct.unpack_from('<2I', raw, a - base)
    enter_src = (0x021144b0, 0x021144f8, 0x021144c8, 0x021144c0, 0x021144a8, 0x021144b8, 0x021144a0)
    state_src = (0x02114500, 0x021144f0, 0x021144e0, 0x021144d0, 0x02114508, 0x021144d8, 0x021144e8)
    assert [pmf(a) for a in enter_src] == [(int(f, 16), 0) for f in ENTER]
    assert [pmf(a) for a in state_src] == [(int(f, 16), 0) for f in STATE]
    assert struct.unpack_from('<6I', raw, 0x02114534 - base) == (
        0x021149a4, 0x021149ac, 0x021135b4, 0x021149b4, 0x0211499c, 0x02113634)
    for old in ('extern SharedFilePtr *data_ov015_02114534;\n',
                'extern SharedFilePtr *data_ov015_02114538;\n',
                'extern CLPS_Block *data_ov015_0211453c;\n',
                'extern StateEntry data_ov015_021149ec[];\n',
                'extern VtEntry data_ov015_02114a24[];\n'):
        assert text.count(old) == 1, old
        text = text.replace(old, '', 1)
    decls = ''.join(f'extern "C" void func_ov015_{f}(daObjBk_Dossunbar_c *self);\n' for f in ENTER + STATE)
    tables = f'''
{decls}
static void (*const pc_dossunbar_enter[7])(daObjBk_Dossunbar_c *) = {{{', '.join('func_ov015_' + f for f in ENTER)}}};
static void (*const pc_dossunbar_state[7])(daObjBk_Dossunbar_c *) = {{{', '.join('func_ov015_' + f for f in STATE)}}};
struct PcDossunbarFile : SharedFilePtr {{ unsigned int words[2]; }};
static PcDossunbarFile pc_dossunbar_files[4];
static SharedFilePtr *pc_dossunbar_model[2] = {{&pc_dossunbar_files[0], &pc_dossunbar_files[2]}};
static SharedFilePtr *pc_dossunbar_clsn[2] = {{&pc_dossunbar_files[1], &pc_dossunbar_files[3]}};
static CLPS_Block *pc_dossunbar_clps(int variant)
{{
    return static_cast<CLPS_Block *>(pc_level_overlay_address(7, variant ? 0x02113634 : 0x021135b4));
}}

'''
    anchor = '// @symbol daObjBk_Dossunbar_c_classInit_BK_DOSSUNBAR_S'
    assert text.count(anchor) == 1
    text = text.replace(anchor, tables + anchor, 1)
    old = '''    int j0 = mVariant * 0xc;
    void *modelFile = Model::LoadFile(
        **(SharedFilePtr **)((char *)&data_ov015_02114534 + j0));'''
    assert text.count(old) == 1
    text = text.replace(old, '''    CLPS_Block *surface = pc_dossunbar_clps(mVariant);
    if (!surface) return 0;
    static const bool ready = [] {
        pc_dossunbar_files[0].Construct(0x58d);
        pc_dossunbar_files[1].Construct(0x58e);
        pc_dossunbar_files[2].Construct(0x58b);
        pc_dossunbar_files[3].Construct(0x58c);
        return true;
    }();
    (void)ready;
    void *modelFile = Model::LoadFile(*pc_dossunbar_model[mVariant]);''', 1)
    old = '''    int j = mVariant * 0xc;
    void *kclFile = dBgW_Kc::LoadFile(
        **(SharedFilePtr **)((char *)&data_ov015_02114538 + j));'''
    assert text.count(old) == 1
    text = text.replace(old, '    void *kclFile = dBgW_Kc::LoadFile(*pc_dossunbar_clsn[mVariant]);', 1)
    old = '        *(void **)((char *)&data_ov015_0211453c + j));'
    assert text.count(old) == 1
    text = text.replace(old, '        surface);', 1)
    old = '    (this->*(data_ov015_021149ec[mState].handler))();'
    assert text.count(old) == 1
    text = text.replace(old, '    pc_dossunbar_state[mState](this);', 1)
    old = '''    (*(SharedFilePtr **)((char *)&data_ov015_02114534 + mVariant * 0xc))->Release();
    (*(SharedFilePtr **)((char *)&data_ov015_02114538 + mVariant * 0xc))->Release();'''
    assert text.count(old) == 1
    text = text.replace(old, '''    pc_dossunbar_model[mVariant]->Release();
    pc_dossunbar_clsn[mVariant]->Release();''', 1)
    start = text.index('extern "C" void func_ov015_02111fb8(daObjBk_Dossunbar_c *self, int idx)\n{')
    end = text.index('\n}\n', start) + 3
    text = text[:start] + '''extern "C" void func_ov015_02111fb8(daObjBk_Dossunbar_c *self, int idx)
{
    pc_dossunbar_enter[idx](self);
    self->mState = idx;
}
''' + text[end:]
    return '#include "hal/level_overlay.h"\n' + text


def _ov079(root):
    import re
    cfg = (root / 'config/arm9/overlays/ov079/delinks.txt').read_text()
    base = int(re.search(r'\.text\s+start:0x([\da-f]+)', cfg)[1], 16)
    return (root / 'extracted/overlays/overlay_0079.bin').read_bytes(), base


def transform_killer(root, text):
    raw, base = _ov079(root)
    sinit = (root / 'src/unnamed/ov079/__sinit_ov079_02127a10.c').read_text()
    for name, fid in (('021282f0', 851), ('02128300', 850), ('02128308', 1431), ('021282f8', 1432)):
        assert f'data_ov079_{name}, {fid})' in sinit, name
    old = 'extern SharedFilePtr data_ov079_02128300;\nextern SharedFilePtr data_ov079_021282f0;\n'
    assert text.count(old) == 1
    text = text.replace(old, '', 1)
    anchor = '// @symbol _ZN7daKlr_c13InitResourcesEv'
    assert text.count(anchor) == 1
    text = text.replace(anchor, '''struct PcOv079File : SharedFilePtr { unsigned int words[2]; };
PcOv079File data_ov079_02128300;
PcOv079File data_ov079_021282f0;
PcOv079File data_ov079_02128308;
PcOv079File data_ov079_021282f8;
extern "C" void pc_ov079_files(void)
{
    static const bool ready = [] {
        data_ov079_021282f0.Construct(851);
        data_ov079_02128300.Construct(850);
        data_ov079_02128308.Construct(1431);
        data_ov079_021282f8.Construct(1432);
        return true;
    }();
    (void)ready;
}

''' + anchor, 1)
    old = 's32 daKlr_c::InitResources()\n{\n'
    assert text.count(old) == 1
    return text.replace(old, old + '    pc_ov079_files();\n', 1)


def transform_killerdai(root, text):
    raw, base = _ov079(root)
    assert struct.unpack_from('<3I', raw, 0x02127f64 - base) == (0x02128308, 0x021282f8, 0x02127e7c)
    assert raw[0x02127e7c - base:0x02127e7c - base + 0x20] == bytes(0x20)
    old = 'extern void *data_ov079_02127f64[];\n'
    assert text.count(old) == 1
    text = text.replace(old, '''extern SharedFilePtr data_ov079_02128308;
extern SharedFilePtr data_ov079_021282f8;
extern "C" void pc_ov079_files(void);
alignas(4) static unsigned char pc_killerdai_clps[0x20];
static void *data_ov079_02127f64[3] = {&data_ov079_02128308, &data_ov079_021282f8, pc_killerdai_clps};
''', 1)
    old = '    Model::LoadFile(data_ov079_02128300);\n    Model::LoadFile(data_ov079_021282f0);\n    file ='
    assert text.count(old) == 1
    return text.replace(old, '    pc_ov079_files();\n' + old, 1)


def transform_kabe(root, text):
    raw, base = _ov079(root)
    rows = struct.unpack_from('<6I', raw, 0x02128058 - base)
    assert rows == (0x02128350, 0x02128348, 0x021136d4, 0x02128340, 0x02128358, 0x02113534)
    old = 'extern KabeFiles data_ov079_02128058[];\n'
    assert text.count(old) == 1
    anchor = '// @symbol daObjBk_Kabe_c_classInit_BK_KABE01'
    assert text.count(anchor) == 1
    text = text.replace(anchor, '''extern BkKabeModelFile data_ov079_02128350;
extern BkKabeCollisionFilePtr data_ov079_02128348;
extern BkKabeModelFile data_ov079_02128340;
extern BkKabeCollisionFilePtr data_ov079_02128358;
extern "C" KabeFiles data_ov079_02128058[2] = {
    {&data_ov079_02128350, &data_ov079_02128348, nullptr},
    {&data_ov079_02128340, &data_ov079_02128358, nullptr},
};

''' + anchor, 1)
    old = '    int idx = mVariant;\n    void *mdl = Model::LoadFile('
    assert text.count(old) == 1
    text = text.replace(old, '''    data_ov079_02128058[0].clps = static_cast<CLPS_Block *>(pc_level_overlay_address(7, 0x021136d4));
    data_ov079_02128058[1].clps = static_cast<CLPS_Block *>(pc_level_overlay_address(7, 0x02113534));
    if (!data_ov079_02128058[mVariant].clps) return 0;
''' + old, 1)
    return '#include "hal/level_overlay.h"\n' + text


def _ov084(root):
    import re
    cfg = (root / 'config/arm9/overlays/ov084/delinks.txt').read_text()
    base = int(re.search(r'\.text\s+start:0x([\da-f]+)', cfg)[1], 16)
    raw = (root / 'extracted/overlays/overlay_0084.bin').read_bytes()
    symbols = {}
    for line in (root / 'config/arm9/overlays/ov084/symbols.txt').read_text().splitlines():
        m = re.match(r'(\S+) kind:function\S* addr:0x([0-9a-f]+)', line)
        if m:
            symbols[int(m[2], 16)] = m[1]
    return raw, base, symbols


PKN_FILES = (('02130dfc', 0x3d3), ('02130e14', 0x3cf), ('02130e24', 0x3d0), ('02130e0c', 0x3d4),
             ('02130df4', 0x3d5), ('02130e04', 0x3d1), ('02130e1c', 0x3d2))
PKN_ANIMS = (0x02130e14, 0x02130e24, 0x02130e0c, 0x02130df4, 0x02130e04, 0x02130e1c)


def _pkn_anim_table(raw, base, cast):
    assert struct.unpack_from('<6I', raw, 0x021302f4 - base) == PKN_ANIMS
    items = ', '.join(f'{cast}&data_ov084_{a:08x}' for a in PKN_ANIMS)
    return f'static SharedFilePtr *data_ov084_021302f4[6] = {{{items}}};\n'


def transform_pkn(root, text):
    raw, base, symbols = _ov084(root)
    sinit = (root / 'src/unnamed/ov084/__sinit_ov084_02130654.c').read_text()
    for name, fid in PKN_FILES:
        assert f'data_ov084_{name}, 0x{fid:x})' in sinit, name
    order = (0x02130bb4, 0x02130ba4, 0x02130bbc, 0x02130bac, 0x02130bc4,
             0x02130bcc, 0x02130bdc, 0x02130bd4, 0x02130be4)
    for i, src in enumerate(order):
        assert f'data_ov084_02130e80[{i}] = data_ov084_{src:08x};' in sinit
    states = []
    for src in order:
        fn, adj = struct.unpack_from('<2I', raw, src - base)
        assert adj == 0
        name = symbols[fn]
        assert name.startswith('_ZN7daPkn_c') and name.endswith('Ev'), name
        n = name[len('_ZN7daPkn_c'):-2]
        length = int(''.join(c for c in n if c.isdigit()))
        states.append(n[len(str(length)):])
    old = 'extern SharedFilePtr *data_ov084_021302f4[];\n'
    assert text.count(old) == 1
    defs = 'struct PknSharedFileHandle { int id; void *file; };\n'
    text = text.replace(old, _pkn_anim_table(raw, base, '(SharedFilePtr *)') + '''extern "C" void pc_ov084_files(void)
{
    static const bool ready = [] {
''' + ''.join(f'        ((SharedFilePtr *)&data_ov084_{n})->Construct(0x{f:x});\n' for n, f in PKN_FILES) + '''        return true;
    }();
    (void)ready;
}
''', 1)
    for name, _ in PKN_FILES:
        old = f'extern PknSharedFile data_ov084_{name};'
        if old in text:
            text = text.replace(old, f'PknSharedFile data_ov084_{name};', 1)
        else:
            anchor = 'extern PknSharedFile data_ov084_02130dfc;'
            text = text.replace('PknSharedFile data_ov084_02130dfc;', f'PknSharedFile data_ov084_02130dfc;\nPknSharedFile data_ov084_{name};', 1)
    old = 'extern PknStatePMF data_ov084_02130e80[];\n'
    assert text.count(old) == 1
    text = text.replace(old, '', 1)
    old = '    (this->*data_ov084_02130e80[old])();'
    assert text.count(old) == 1
    table = ', '.join(f'&daPkn_c::{s}' for s in states)
    text = text.replace(old, f'    static const PknStatePMF pc_states[9] = {{{table}}};\n    (this->*pc_states[old])();', 1)
    old = '    for (i = 0; i < 6; i++)\n        dExtFrameCtrl_c::LoadFile(*data_ov084_021302f4[i]);\n    LoadBlueCoinModel(this);'
    assert text.count(old) == 1
    return text.replace(old, '    pc_ov084_files();\n' + old, 1)


def transform_fpkn(root, text):
    raw, base, _ = _ov084(root)
    old = 'extern SharedFilePtr *data_ov084_021302f4[];'
    assert text.count(old) == 1
    i = text.index(old)
    text = text[:i] + text[text.index('\n', i) + 1:]
    anchor = 'extern u8 data_ov084_02130294[];'
    assert text.count(anchor) == 1
    i = text.index('\n', text.index(anchor)) + 1
    extra = 'extern PknSharedFile data_ov084_02130e0c;\n' + _pkn_anim_table(raw, base, '(SharedFilePtr *)')
    extra += 'extern "C" void pc_ov084_files(void);\n'
    text = text[:i] + extra + text[i:]
    old = '    mModelAnim.SetFile((BMD_File *)Model::LoadFile(data_ov084_02130dfc), 1, -1);'
    assert text.count(old) == 1
    return text.replace(old, '    pc_ov084_files();\n' + old, 1)
