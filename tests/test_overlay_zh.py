# SPDX-License-Identifier: GPL-2.0-or-later
"""The in-game menu's Chinese (gpu/shim/sanctuary_overlay_zh.h) matches the English in the code."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LITERAL = r'"(?:[^"\\\n]|\\.)*"'
JOINED = re.compile(rf'{LITERAL}(?:\s*{LITERAL})*')


def joined(text):
    """Every string literal of the code, adjacent ones put together."""
    return [''.join(p[1:-1] for p in re.findall(LITERAL, m.group())) for m in JOINED.finditer(text)]


def table():
    text = (ROOT / 'gpu/shim/sanctuary_overlay_zh.h').read_text(encoding='utf-8')
    return [tuple(s[1:-1] for s in pair) for pair in
            re.findall(rf'^    \{{({LITERAL}), ({LITERAL})\}},$', text, re.M)]


def sources():
    names = ('gpu/shim/sanctuary_overlay.cpp', 'gpu/shim/sanctuary_graphics.h',
             'gpu/shadps4/video_core/renderer_vulkan/vk_presenter.cpp')
    code = '\n'.join((ROOT / n).read_text(encoding='utf-8') for n in names)
    return re.sub(r'^\s*//.*$|\s// .*$', '', code, flags=re.M)


def test_keys_are_texts_of_the_code():
    pairs = table()
    assert len(pairs) > 150
    keys = [en for en, _ in pairs]
    assert len(set(keys)) == len(keys)
    assert not set(keys) - set(joined(sources()))


def test_formats_match():
    spec = re.compile(r'%%|%[-+0-9.]*[a-z]')
    for en, zh in table():
        if re.search(r'%[du]', en):
            assert spec.findall(en) == spec.findall(zh), en


def test_menu_texts_are_translated():
    keys = {en for en, _ in table()}
    code = sources()
    menu = code[code.index('void GameTab()'):code.index('int RestartChanges()')]
    # Names, sizes and printf pieces that read the same in both languages.
    same = re.compile(r'^(##.*|SANCTUARY_.*|dw8xl|vsync|engine_fps|fps_limit|readbacks|[\d%x. ×a-z:*]+'
                      r'|(\w+ · )?\d+p?( · )?.*(\d+:\d+)( \(beta\))?|v?%.*|,|)$')
    missing = [t for t in joined(menu) if t not in keys and not same.match(t)]
    assert not missing
