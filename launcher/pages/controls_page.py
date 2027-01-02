# SPDX-License-Identifier: GPL-2.0-or-later
"""Keyboard & Controller tabs mixin for the DW8XL launcher."""
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import game_profiles
from i18n import tr
from launcher_config import (
    GLYPH_STYLES,
    GLYPH_VARIANTS,
    KEY_ROWS,
    PAD_BUTTONS,
    PAD_PRESETS,
    PAD_ROWS,
    PAD_SDL_DEFAULT,
    open_path,
    sdl_key,
)


class ControlsPageMixin:
    """Mixin implementing the Launcher's Keyboard and Controller tabs."""

    def open_custom_icons(self):
        custom_icons = self._launcher_paths()['custom_icons']
        custom_icons.mkdir(parents=True, exist_ok=True)
        open_path(custom_icons)

    def import_icons(self):
        import zipfile
        custom_icons = self._launcher_paths()['custom_icons']
        source = filedialog.askopenfilename(title=tr('选择图标 .zip（取消则选择文件夹）'),
                                            filetypes=[('ZIP', '*.zip'), (tr('所有文件'), '*.*')])
        if not source:
            source = filedialog.askdirectory(title=tr('选择图标文件夹'))
        if not source:
            return
        found = {}
        try:
            if source.lower().endswith('.zip'):
                with zipfile.ZipFile(source) as archive:
                    for name in archive.namelist():
                        base = name.replace('\\', '/').rsplit('/', 1)[-1]
                        if base.lower().endswith('.dds'):
                            found[base] = archive.read(name)
            else:
                for path in Path(source).rglob('*.dds'):
                    found[path.name] = path.read_bytes()
        except (OSError, zipfile.BadZipFile) as error:
            messagebox.showerror('DW8XL', str(error))
            return
        if not found:
            messagebox.showwarning('DW8XL', tr('没有找到 .dds 图标文件。'))
            return
        custom_icons.mkdir(parents=True, exist_ok=True)
        for old in custom_icons.glob('*.dds'):
            old.unlink()
        for name, data in found.items():
            (custom_icons / name).write_bytes(data)
        self.v['glyph_variant'].set(dict(GLYPH_VARIANTS)['custom'])
        messagebox.showinfo('DW8XL', tr('已导入 {n} 个图标文件到 {path}，样式已切换为「自定义」，下次启动游戏生效。').format(
            n=len(found), path=custom_icons))

    def page_keys(self, page):
        self.capture = None
        grid = ttk.Frame(page)
        grid.grid(row=0, column=0, sticky='nw')
        half = (len(KEY_ROWS) + 1) // 2
        for i, (button, label) in enumerate(KEY_ROWS):
            col, r = (0, i) if i < half else (3, i - half)
            self.symbol_label(grid, label).grid(row=r, column=col, sticky='w', pady=1)
            b = ttk.Button(grid, textvariable=self.key_vars[button], width=18,
                           command=lambda btn=button: self.start_capture(btn, False))
            b.grid(row=r, column=col + 1, sticky='w', pady=1, padx=(0, 16))
            b.bind('<Control-Button-1>', lambda _e, btn=button: self.start_capture(btn, True) or 'break')
            b.bind('<Button-3>', lambda _e, btn=button: self.key_vars[btn].set(''))
        bar = ttk.Frame(page)
        bar.grid(row=1, column=0, sticky='w', pady=(8, 0))
        ttk.Button(bar, text=tr('恢复官方 PC 版键位'), command=self.reset_keys).pack(side='left')
        self.capture_label = ttk.Label(bar, foreground='#b00')
        self.capture_label.pack(side='left', padx=10)
        self.note(page, 2, tr('点击按钮后按下新按键（或鼠标键、滚轮）即替换；Ctrl+点击：追加一个备用键（如 L|Return）；右键：清空。'
                              '默认值参考 KOEI TECMO 官方 PC 版（DW8XL Complete Edition）说明书的键盘设置。'
                              'Insert、Alt、F11、F12 为保留键。'))
        self.bind_all('<KeyPress>', self.on_key, add='+')
        self.capture_label.bind('<ButtonPress>', self.on_mouse)
        self.capture_label.bind('<MouseWheel>', self.on_wheel)

    def page_pad(self, page):
        ttk.Label(page, text=tr('预设：')).grid(row=0, column=0, sticky='w')
        presets = ttk.Frame(page)
        presets.grid(row=0, column=1, columnspan=3, sticky='w')
        ttk.Button(presets, text=tr('Xbox 习惯（A 确认 / B 返回）'), command=lambda: self.pad_preset('xbox')).pack(side='left')
        ttk.Button(presets, text=tr('PS4 港版原样（B=○ 确认 / A=✕ 返回）'), command=lambda: self.pad_preset('ps')).pack(side='left', padx=6)
        names = [n for _, n in PAD_BUTTONS]
        for i, (button, label) in enumerate(PAD_ROWS):
            self.symbol_label(page, label).grid(row=1 + i, column=0, sticky='w', pady=2, padx=(0, 12))
            ttk.Combobox(page, textvariable=self.pad_vars[button], values=names, state='readonly', width=22).grid(
                row=1 + i, column=1, sticky='w', pady=2)
        glyphs = ttk.Frame(page)
        top = ttk.Frame(glyphs)
        top.pack(side='top', anchor='w')
        ttk.Combobox(top, textvariable=self.v['glyph_style'], state='readonly',
                     width=36, values=[n for _, n in GLYPH_STYLES]).pack(side='left')
        line = ttk.Frame(glyphs)
        line.pack(side='top', anchor='w', pady=(4, 0))
        ttk.Label(line, text=tr('Xbox 图标样式')).pack(side='left', padx=(0, 4))
        ttk.Combobox(line, textvariable=self.v['glyph_variant'], state='readonly',
                     width=16, values=[n for _, n in GLYPH_VARIANTS]).pack(side='left')
        importer = ttk.Button(line, text=tr('导入…'), command=self.import_icons)
        importer.pack(side='left', padx=(6, 0))
        self.tip(importer, tr('选择一个 .zip 或文件夹，里面是 icon_A.dds 这类图标文件（文件名和格式与 '
                              'launcher\\button_icons\\xbox 里的相同）。导入后样式切换为「自定义」，'
                              '缺少的图标仍用重绘版。'))
        folder = ttk.Button(line, text=tr('打开文件夹'), command=self.open_custom_icons)
        folder.pack(side='left', padx=(6, 0))
        self.tip(folder, tr('自定义图标的文件夹：也可以手动把 .dds 文件放进去，再把样式选为「自定义」。'))
        self.row(page, 11, tr('按键图标'), glyphs)
        self.row(page, 12, tr('震动强度'), ttk.Scale(page, from_=0, to=100, variable=self.v['vibration'], length=220))
        speaker = ttk.Frame(page)
        ttk.Scale(speaker, from_=0, to=100, variable=self.v['pad_speaker'], length=220).pack(side='left')
        ttk.Label(speaker, textvariable=self.v['pad_speaker_text']).pack(side='left', padx=6)

        def speaker_text(*_):
            percent = int(self.v['pad_speaker'].get())
            self.v['pad_speaker_text'].set(f'{percent}%' if percent else tr('关（静音）'))
        self.v['pad_speaker'].trace_add('write', speaker_text)
        speaker_text()
        self.row(page, 13, tr('手柄喇叭'), speaker)
        self.tip(speaker, tr('把游戏送往手柄喇叭的声音（人声、兵器碰撞）放到用 USB 连接的 PS4 / PS5 手柄上，'
                             '数值是音量；0 = 关闭（不输出到电脑音箱，避免语音重复叠加）。蓝牙连接的手柄不支持，'
                             '也不会回退到电脑音箱。'))
        self.row(page, 14, tr('鼠标'), ttk.Checkbutton(page, variable=self.v['mouse_lock'], text=tr('把鼠标锁在游戏窗口内')))
        camera = ttk.Checkbutton(page, variable=self.v['mouse_camera'], text=tr('移动鼠标转动视角'))
        self.row(page, 15, '', camera)
        self.tip(camera, tr('鼠标移动当作右摇杆（转动镜头），同时把鼠标锁在窗口内；暂停键或切到别的窗口会放开鼠标。'
                            '游戏的镜头有最高转速，甩得太快会被限住。'))
        speed = ttk.Frame(page)
        ttk.Scale(speed, from_=10, to=200, variable=self.v['mouse_aim_sensitivity'], length=220).pack(side='left')
        speed_text = ttk.Label(speed)
        speed_text.pack(side='left', padx=6)

        def show_speed(*_):
            speed_text.configure(text=f"{int(self.v['mouse_aim_sensitivity'].get())}%")
        self.v['mouse_aim_sensitivity'].trace_add('write', show_speed)
        show_speed()
        self.row(page, 16, tr('鼠标视角速度'), speed)
        title = ttk.Checkbutton(page, variable=self.v['block_title_combo'], text=tr('防止误回标题画面'))
        self.row(page, 17, 'Start + Back', title)
        self.tip(title, tr('游戏里同时按 Start 和 Back 会直接回到标题画面。打开后只有先按下的那个键有效。'))
        self.note(page, 18, tr('摇杆、十字键以及模拟扳机 LT/RT（= L2 呼唤战马 / R2 地图）保持原位。'))

    def start_capture(self, button, append):
        self.capture = (button, append)
        what = tr('追加的备用键') if append else tr('新按键')
        self.capture_label.config(text=tr('请按下「{key}」的{what}…').format(key=dict(KEY_ROWS)[button], what=what))
        try:
            self.capture_label.grab_set()
        except tk.TclError:
            pass

    def on_key(self, event):
        if not self.capture:
            return
        button, append = self.capture
        if append and event.keysym in ('Control_L', 'Control_R'):
            return 'break'
        name = sdl_key(event.keysym)
        if not name:
            self.capture_label.config(text=tr('{key} 是保留键，请换一个').format(key=event.keysym))
            return
        return self.captured(name)

    def captured(self, name):
        button, append = self.capture
        current = [k for k in self.key_vars[button].get().split('|') if k]
        self.key_vars[button].set('|'.join(current + [name]) if append and name not in current else name)
        self.capture = None
        self.capture_label.grab_release()
        self.capture_label.config(text='')
        return 'break'

    def on_mouse(self, event):
        name = {1: 'Mouse Left', 2: 'Mouse Middle', 3: 'Mouse Right', 4: 'Mouse Back', 5: 'Mouse Forward',
                8: 'Mouse Back', 9: 'Mouse Forward'}.get(event.num)
        if self.capture and name:
            return self.captured(name)
        return 'break'

    def on_wheel(self, event):
        if self.capture and event.delta:
            return self.captured('Wheel Up' if event.delta > 0 else 'Wheel Down')
        return 'break'

    def reset_keys(self):
        for button, var in self.key_vars.items():
            var.set(game_profiles.DW8XL_KEYS.get(button, ''))

    def pad_preset(self, preset):
        names = dict(PAD_BUTTONS)
        mapping = {**PAD_SDL_DEFAULT, **PAD_PRESETS[preset]}
        for button, var in self.pad_vars.items():
            var.set(names[mapping[button]])
