addToLibrary({
  web_key_down: function (key) {
    var keys = Module.webKeys;
    return keys && keys[key] ? 1 : 0;
  },
  web_gamepad_state: function (buttons, axes, triggers) {
    if (!navigator.getGamepads) return 0;
    var pads = navigator.getGamepads(), pad = null;
    for (var i = 0; i < pads.length; i++) if (pads[i] && pads[i].connected) { pad = pads[i]; break; }
    if (!pad) return 0;
    var map = [0x1000, 0x2000, 0x4000, 0x8000, 0x100, 0x200, 0, 0, 0x20, 0x10, 0x40, 0x80, 0x1, 0x2, 0x4, 0x8];
    var bits = 0, b = pad.buttons;
    for (var j = 0; j < map.length && j < b.length; j++) if (map[j] && b[j] && b[j].pressed) bits |= map[j];
    var a = pad.axes, axis = function (v, flip) { v = v || 0; if (Math.abs(v) < 0.12) v = 0; v = Math.max(-1, Math.min(1, flip ? -v : v)); return Math.round(v * 32767); };
    HEAPU16[buttons >> 1] = bits;
    HEAP16[axes >> 1] = axis(a[0], false);
    HEAP16[(axes >> 1) + 1] = axis(a[1], true);
    HEAP16[(axes >> 1) + 2] = axis(a[2], false);
    HEAP16[(axes >> 1) + 3] = axis(a[3], true);
    HEAPU8[triggers] = b[6] ? Math.round((b[6].value || (b[6].pressed ? 1 : 0)) * 255) : 0;
    HEAPU8[triggers + 1] = b[7] ? Math.round((b[7].value || (b[7].pressed ? 1 : 0)) * 255) : 0;
    return 1;
  }
});
