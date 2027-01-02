# SPDX-License-Identifier: GPL-2.0-or-later
"""Game / Update / DLC / Voice / PKG unpacking tab mixin for the DW8XL launcher."""
import json
import shutil
import subprocess
import time
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import game_profiles
import steam_dlc
from i18n import tr
from launcher_config import (
    TITLE_IDS,
    addcont_info,
    addcont_location,
    dlc_progress_info,
    game_info,
    game_title_id,
    update_info,
)


class GamePageMixin:
    """Mixin implementing the Launcher's Game & DLC tab."""

    def page_game(self, page):
        page.columnconfigure(0, weight=1)
        box = ttk.LabelFrame(page, text=tr('游戏目录（已解包的游戏，含 eboot.bin）'), padding=6)
        box.grid(row=0, column=0, sticky='ew')
        box.columnconfigure(0, weight=1)
        ttk.Entry(box, textvariable=self.v['game_dir'], width=62).grid(row=0, column=0, sticky='ew')
        ttk.Button(box, text=tr('浏览…'), command=lambda: self.pick_dir('game_dir', self.check_game)).grid(row=0, column=1, padx=4)
        ttk.Label(box, textvariable=self.v['game_status'], foreground='#555').grid(row=1, column=0, columnspan=2, sticky='w')
        upd = ttk.LabelFrame(page, text=tr('更新补丁目录（可选）'), padding=6)
        upd.grid(row=1, column=0, sticky='ew', pady=(6, 0))
        upd.columnconfigure(0, weight=1)
        ttk.Entry(upd, textvariable=self.v['update_dir'], width=62).grid(row=0, column=0, sticky='ew')
        ttk.Button(upd, text=tr('浏览…'), command=lambda: self.pick_dir('update_dir')).grid(row=0, column=1, padx=4)
        self.update_label = ttk.Label(upd, textvariable=self.v['update_status'], foreground='#555',
                                      justify='left', wraplength=600)
        self.update_label.grid(row=1, column=0, columnspan=2, sticky='w')
        self.wrap_labels.append(self.update_label)
        upd_check = ttk.Checkbutton(upd, variable=self.v['use_update'], text=tr('启动时叠加更新补丁（不勾选则只运行本体）'))
        upd_check.grid(row=2, column=0, columnspan=2, sticky='w')
        self.tip(upd_check, tr('1.04 更新补丁包含官方修复以及游戏内「显示设定」的额外选项（例如仅关闭战斗景深的开关）。必须勾选此项才会生效。'))
        dlc = ttk.LabelFrame(page, text=tr('DLC 文件夹（可选）'), padding=6)
        dlc.grid(row=2, column=0, sticky='ew', pady=(6, 0))
        dlc.columnconfigure(0, weight=1)
        dlc_entry = ttk.Entry(dlc, textvariable=self.v['addcont_dir'], width=62)
        dlc_entry.grid(row=0, column=0, sticky='ew')
        dlc_browse = ttk.Button(dlc, text=tr('浏览…'), command=lambda: self.pick_dir('addcont_dir', self.check_addcont))
        dlc_browse.grid(row=0, column=1, padx=4)
        for widget in (dlc_entry, dlc_browse):
            self.tip(widget, tr('支持解包好的 PS4 DLC 文件夹（16 位编号子目录），也支持 Steam 版游戏的 RES 目录或游戏根目录'
                                '（识别后点下方按钮转换）。加密的 PKG 不能直接用。'))
        self.dlc_label = ttk.Label(dlc, textvariable=self.v['addcont_status'], foreground='#555',
                                   justify='left', wraplength=600)
        self.dlc_label.grid(row=1, column=0, columnspan=2, sticky='w')
        self.wrap_labels.append(self.dlc_label)
        dlc_tools = ttk.Frame(dlc)
        dlc_tools.grid(row=2, column=0, columnspan=2, sticky='w', pady=(4, 0))
        self.steam_convert_btn = ttk.Button(dlc_tools, text=tr('转换 Steam DLC…'), command=self.convert_steam_dlc)
        self.steam_convert_btn.pack(side='left')
        self.tip(self.steam_convert_btn, tr('把 Steam 版的原始 DLC（RES 下的数字编号文件）转换成 PS4 版能读的文件夹，'
                                            '输出到 UserData\\steam-dlc 并自动设为当前 DLC 目录。不会改动原文件。'))
        self.steam_delete_btn = ttk.Button(dlc_tools, text=tr('删除旧转换结果'), command=self.delete_steam_dlc)
        self.steam_delete_btn.pack(side='left', padx=(6, 0))
        self.tip(self.steam_delete_btn, tr('删除 UserData\\steam-dlc 中已转换的旧 DLC 文件，方便干净重新转换（不会改动 Steam 原版游戏文件）。'))
        self.dlc_progress = ttk.Progressbar(dlc_tools, mode='determinate', length=240)
        self.dlc_progress.pack(side='left', padx=(12, 0))
        self.dlc_progress.pack_forget()
        dw8e_row = ttk.Frame(dlc)
        dw8e_row.grid(row=3, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        dw8e_row.columnconfigure(1, weight=1)
        ttk.Label(dw8e_row, text=tr('DW8E 原生 PS4 服装源（可选）：')).grid(row=0, column=0, sticky='w', padx=(0, 6))
        dw8e_entry = ttk.Entry(dw8e_row, textvariable=self.v['dw8e_dir'])
        dw8e_entry.grid(row=0, column=1, sticky='ew')
        dw8e_dir_btn = ttk.Button(dw8e_row, text=tr('浏览文件夹…'),
                                  command=lambda: self.pick_dir('dw8e_dir', self.check_dw8e))
        dw8e_dir_btn.grid(row=0, column=2, padx=(4, 0))
        dw8e_zip_btn = ttk.Button(dw8e_row, text=tr('选 .zip…'), command=self.pick_dw8e_zip)
        dw8e_zip_btn.grid(row=0, column=3, padx=(4, 0))
        dw8e_tip = tr('可选：填写 PS4 版《真三国无双7 帝国》DLC 提取目录或 .zip 压缩包（无需解压、支持多层子目录）。'
                      '选好后再点上方「转换 Steam DLC…」，会自动把匹配的服装和支援兽无损替换为原生 PS4 2K PBR 模型'
                      '（支援兽数量取决于 Steam RES 目录里已有的坐骑 DLC）；不兼容的文件会自动回退到 Steam 转换。')
        for widget in (dw8e_entry, dw8e_dir_btn, dw8e_zip_btn):
            self.tip(widget, dw8e_tip)
        self.dw8e_label = ttk.Label(dlc, textvariable=self.v['dw8e_status'], foreground='#555',
                                    justify='left', wraplength=600)
        self.dw8e_label.grid(row=4, column=0, columnspan=2, sticky='w', pady=(2, 0))
        self.wrap_labels.append(self.dw8e_label)
        voice = ttk.LabelFrame(page, text=tr('语音数据（可选）'), padding=6)
        voice.grid(row=3, column=0, sticky='ew', pady=(6, 0))
        voice.columnconfigure(0, weight=1)
        voice_entry = ttk.Entry(voice, textvariable=self.v['voice_dir'], width=62)
        voice_entry.grid(row=0, column=0, sticky='ew')
        voice_browse = ttk.Button(voice, text=tr('浏览…'), command=lambda: self.pick_dir('voice_dir', self.check_voice))
        voice_browse.grid(row=0, column=1, padx=4)
        for widget in (voice_entry, voice_browse):
            self.tip(widget, tr('另一个版本（如亚洲版、日版）的游戏目录，里面要有 LINKDATA.IDX 和 LINKDATA.BIN'
                                '（LINKDATA1、LINKDATA2 和 movie 文件夹也会用上）。对话、战斗语音和过场动画'
                                '会改用其中的，你自己的游戏文件不会被改动。'))
        self.voice_label = ttk.Label(voice, textvariable=self.v['voice_status'], foreground='#555',
                                     justify='left', wraplength=600)
        self.voice_label.grid(row=1, column=0, columnspan=2, sticky='w')
        self.wrap_labels.append(self.voice_label)
        self.v['voice_dir'].trace_add('write', lambda *_: self.check_voice())
        self.check_voice()
        self.pkg_open = not self.v['game_dir'].get().strip()
        self.pkg_toggle = ttk.Button(page, command=self.toggle_pkg)
        self.pkg_toggle.grid(row=4, column=0, sticky='w', pady=(8, 3))
        self.pkg_box = pkg = ttk.Frame(page)
        pkg.grid(row=5, column=0, sticky='ew')
        pkg_buttons = ttk.Frame(pkg)
        pkg_buttons.grid(row=0, column=0, sticky='w')
        ttk.Button(pkg_buttons, text=tr('解包本体 PKG…'), command=lambda: self.unpack_pkg('game_dir')).pack(side='left')
        ttk.Button(pkg_buttons, text=tr('解包更新补丁 PKG…'), command=lambda: self.unpack_pkg('update_dir')).pack(side='left', padx=6)
        self.pkg_bar = ttk.Progressbar(pkg, length=560, mode='determinate')
        self.pkg_bar.grid(row=1, column=0, sticky='ew', pady=(4, 0))
        self.note(pkg, 2, tr('只支持从你自己的主机导出的 fake PKG（fPKG）；零售加密 PKG 需要主机密钥，不支持。'
                             '本项目不提供任何游戏文件。解包可中断，再次运行会继续。'))
        self.show_pkg(self.pkg_open)
        buttons = ttk.Frame(page)
        buttons.grid(row=6, column=0, sticky='w', pady=(8, 0))
        ttk.Button(buttons, text=tr('打开存档文件夹'), command=self.open_saves).pack(side='left')
        ttk.Button(buttons, text=tr('查看日志'), command=self.open_log).pack(side='left', padx=6)

    def show_pkg(self, open_):
        self.pkg_open = open_
        self.pkg_toggle.config(text=f'{"▾" if open_ else "▸"} {tr("从自己的 PKG 解包（首次使用）")}')
        if open_:
            self.pkg_box.grid()
        else:
            self.pkg_box.grid_remove()

    def toggle_pkg(self):
        self.show_pkg(not self.pkg_open)

    def pick_dir(self, key, after=None):
        data_dir = self._launcher_paths()['data']
        folder = filedialog.askdirectory(initialdir=self.v[key].get() or str(data_dir))
        if folder:
            self.v[key].set(str(Path(folder)))
            if after:
                after()

    def check_game(self):
        folder = self.v['game_dir'].get().strip()
        if not folder:
            self.v['game_status'].set(tr('请选择游戏目录，或在下方用自己的 PKG 准备游戏。'))
            return False
        try:
            title_id, title, version = game_info(folder)
        except (ValueError, OSError) as error:
            self.v['game_status'].set(tr('无效：{error}').format(error=error))
            return False
        note = '' if title_id in TITLE_IDS else tr('  （未测试的版本，可能无法运行）')
        self.v['game_status'].set(f'{title}  [{title_id} {version}]{note}')
        self.refresh_update_banner()
        return True

    def check_update(self):
        folder = self.v['update_dir'].get().strip()
        use = self.v['use_update'].get()
        if not folder:
            usable, text = False, (tr('未设置，只运行游戏本体。有更新补丁时，点「浏览…」选择补丁解包后的文件夹'
                                      '（里面有 eboot.bin 和 sce_sys），或用下面的「解包更新补丁 PKG…」。'))
        else:
            try:
                usable, text = update_info(folder, self.v['game_dir'].get().strip())
            except (ValueError, OSError) as error:
                usable, text = False, tr('无法读取：{error}').format(error=error)
            if usable:
                text += tr('，开始游戏时会叠加在本体上使用。') if use else tr('。勾选下面的选项后才会使用，现在只运行本体。')
        self.v['update_status'].set(text)
        self.update_label.config(foreground='#555' if usable or not folder else ('#b00000' if use else '#a06000'))
        if use and not usable:
            return text if folder else tr('勾选了「叠加更新补丁」，但还没有选择补丁目录。')
        return None

    def check_voice(self):
        folder = self.v['voice_dir'].get().strip()
        if not folder:
            self.v['voice_status'].set(tr('未设置：使用游戏自带的语音。'))
            self.voice_label.config(foreground='#555')
            return
        where = Path(folder)
        if not (where / 'LINKDATA.IDX').is_file() or not (where / 'LINKDATA.BIN').is_file():
            self.v['voice_status'].set(tr('这个文件夹里没有 LINKDATA.IDX 和 LINKDATA.BIN。'))
            self.voice_label.config(foreground='#b00000')
            return
        self.v['voice_status'].set(tr('启动时比较两份索引，只换语音；结果写在 run.log 的「Voice:」一行。'))
        self.voice_label.config(foreground='#555')

    def is_runtime_outdated(self):
        paths = self._launcher_paths()
        if not paths['find_runtime_exe']() or not paths['source_zip'].is_file():
            return False
        import toolchain
        src_hash = toolchain.source_zip_hash(paths['source_zip'])
        built_hash = toolchain.runtime_source_hash(paths['runtime_dir'])
        return bool(src_hash and built_hash != src_hash)

    def steam_dlc_status(self):
        folder = self.v['addcont_dir'].get().strip()
        if not folder or not Path(folder).is_dir():
            return 'not_steam'
        where = addcont_location(folder, self.v['game_dir'].get().strip() or self.cfg.get('game_dir')) or Path(folder)
        game = self.v['game_dir'].get().strip() or self.cfg.get('game_dir')
        dw8e_dir = self.v['dw8e_dir'].get().strip() if getattr(self, '_dw8e_has_models', False) else None
        return steam_dlc.conversion_status(where, game, dw8e_dir=dw8e_dir)

    def refresh_update_banner(self):
        if getattr(self, '_initializing', False) or not hasattr(self, 'notice_bar'):
            return
        lines = []
        rt_old = self.is_runtime_outdated()
        dlc_st = self.steam_dlc_status()
        if rt_old:
            lines.append(tr('检测到新版本：运行时仍为旧版，请到「编译运行时」页重新编译（支持增量编译）。'))
            self.notice_build_btn.pack(side='left')
        else:
            self.notice_build_btn.pack_forget()
        if dlc_st == 'outdated':
            lines.append(tr('检测到旧版 Steam DLC 转换结果，可能缺少最新修复或地图特效，请重新转换或先删除旧结果。'))
            self.notice_dlc_btn.pack(side='left', padx=(6, 0) if rt_old else (0, 0))
        elif dlc_st == 'missing_gamedata':
            lines.append(tr('当前 Steam DLC 转换时未关联 PS4 游戏目录，可能缺少地图特效，请重新转换。'))
            self.notice_dlc_btn.pack(side='left', padx=(6, 0) if rt_old else (0, 0))
        elif dlc_st == 'missing_dw8e':
            lines.append(tr('已选择 DW8E 原生 PS4 服装源，但当前 Steam DLC 尚未重新转换，请点「转换 Steam DLC…」使其生效。'))
            self.notice_dlc_btn.pack(side='left', padx=(6, 0) if rt_old else (0, 0))
        else:
            self.notice_dlc_btn.pack_forget()
        if lines:
            self.notice_label.config(text='\n'.join(lines))
            self.notice_bar.grid()
        else:
            self.notice_bar.grid_remove()

    def steam_dlc_output_target(self, data_dir=None):
        """Converted Steam DLC folder eligible for deletion: the selected addcont_dir when it is
        a converted Steam DLC output (never a raw RES folder or shallow drive root), else DATA/steam-dlc."""
        if data_dir is None:
            data_dir = self._launcher_paths()['data']
        folder = self.v['addcont_dir'].get().strip()
        game = self.v['game_dir'].get().strip() or self.cfg.get('game_dir')
        if folder and Path(folder).is_dir():
            where = addcont_location(folder, game) or Path(folder)
            try:
                resolved = where.resolve()
                is_safe_depth = len(resolved.parts) > 2
            except OSError:
                is_safe_depth = False
            if (is_safe_depth and where.is_dir() and steam_dlc.looks_like_steam_dlc_dir(where)
                    and steam_dlc.find_steam_res(where)[0] is None):
                return where
        default_out = data_dir / 'steam-dlc'
        if default_out.exists():
            return default_out
        return None

    def check_addcont(self):
        data_dir = self._launcher_paths()['data']
        if hasattr(self, 'steam_delete_btn'):
            has_old = (self.steam_dlc_output_target() is not None
                       or (data_dir / 'steam-dlc-progress.json').exists())
            self.steam_delete_btn.config(state='normal' if has_old else 'disabled')
        folder = self.v['addcont_dir'].get().strip()
        title_id = game_title_id(self.v['game_dir'].get().strip())
        if not folder:
            self.v['addcont_status'].set(
                tr('未设置：按游戏目录旁的 addcont 自动查找。有 DLC 时，点「浏览…」选择 addcont 文件夹，'
                   '或其中 {title_id} 那一级。').format(title_id=title_id))
            self.dlc_label.config(foreground='#555')
            self.refresh_update_banner()
            return
        if not Path(folder).is_dir():
            self.v['addcont_status'].set(tr('找不到这个文件夹。'))
            self.dlc_label.config(foreground='#b00000')
            self.refresh_update_banner()
            return
        try:
            where, labels = addcont_info(folder, self.v['game_dir'].get().strip())
        except (ValueError, OSError) as error:
            self.v['addcont_status'].set(tr('无法读取：{error}').format(error=error))
            self.dlc_label.config(foreground='#b00000')
            self.refresh_update_banner()
            return
        if not labels:
            res, lang, count = self.find_steam_res(folder)
            if res:
                lang_names = {'T': tr('繁体中文'), 'E': tr('英文'), 'J': tr('日文')}
                self.v['addcont_status'].set(tr(
                    '识别到 Steam 版原始 DLC（{count} 个数据包，语言 {lang}），尚未转换。'
                    '点下方「转换 Steam DLC…」，转换完成后会自动使用。').format(
                        count=count, lang=lang_names.get(lang, lang)))
            else:
                self.v['addcont_status'].set(
                    tr('没有找到 DLC。请选 PS4 解包 DLC 的 addcont（或其中 {title_id} 一级），'
                       '也可以直接选 Steam 版的 RES 文件夹进行转换。').format(title_id=title_id))
            self.dlc_label.config(foreground='#a06000')
            self.refresh_update_banner()
            return
        names = tr('、').join(p.name for p in labels[:6]) + ('…' if len(labels) > 6 else '')
        if where.resolve() == Path(folder).resolve():
            text = tr('找到 {count} 个 DLC：{names}').format(count=len(labels), names=names)
        else:
            text = tr('找到 {count} 个 DLC（在 {folder} 里）：{names}').format(
                count=len(labels), folder=where.name, names=names)
        color = '#555'
        game = self.v['game_dir'].get().strip() or self.cfg.get('game_dir')
        dw8e_dir = self.v['dw8e_dir'].get().strip() if getattr(self, '_dw8e_has_models', False) else None
        status = steam_dlc.conversion_status(where, game, dw8e_dir=dw8e_dir)
        if status == 'outdated':
            text += '\n' + tr('⚠ 由旧版本转换，可能缺少最新修复或地图特效，建议点下方重新转换（或先删除旧转换结果）。')
            color = '#a06000'
        elif status == 'missing_gamedata':
            text += '\n' + tr('⚠ 转换时未关联 PS4 游戏目录，可能缺少地图特效，建议重新转换。')
            color = '#a06000'
        elif status == 'missing_dw8e':
            text += '\n' + tr('⚠ 已选择 DW8E 原生源，但当前转换结果尚未包含原生模型，请重新点击下方「转换 Steam DLC…」。')
            color = '#a06000'
        self.v['addcont_status'].set(text)
        self.dlc_label.config(foreground=color)
        self.refresh_update_banner()

    def find_steam_res(self, folder):
        game = self.v['game_dir'].get().strip() or self.cfg.get('game_dir')
        return steam_dlc.find_steam_res(folder, game_profiles.game_language(game) if game else 'T')

    def pick_dw8e_zip(self):
        chosen = filedialog.askopenfilename(
            title=tr('选择 DW8E 原生 PS4 服装 .zip'),
            filetypes=[('ZIP', '*.zip'), (tr('所有文件'), '*.*')])
        if chosen:
            self.v['dw8e_dir'].set(str(Path(chosen)))
            self.check_dw8e()

    def check_dw8e(self):
        if not hasattr(self, 'dw8e_label'):
            return
        folder = self.v['dw8e_dir'].get().strip()
        if not folder:
            self._dw8e_has_models = False
            self.v['dw8e_status'].set(
                tr('未设置：可选填 PS4《真三国无双7 帝国》DLC 提取目录或 .zip（无需解压、支持子目录）；'
                   '填好后再点上方「转换 Steam DLC…」即可无损替换 2K 服装与对应支援兽。'))
            self.dw8e_label.config(foreground='#555')
        elif not Path(folder).exists():
            self._dw8e_has_models = False
            self.v['dw8e_status'].set(tr('找不到这个文件夹或压缩包。'))
            self.dw8e_label.config(foreground='#b00000')
        else:
            summary = steam_dlc.summarize_dw8e_source(Path(folder))
            if summary['total'] == 0:
                self._dw8e_has_models = False
                self.v['dw8e_status'].set(tr('未识别到 DW8E 模型文件（需包含 e*.bin、.zip 或 .g1m/.g1t）。'))
                self.dw8e_label.config(foreground='#a06000')
            else:
                self._dw8e_has_models = True
                self.v['dw8e_status'].set(
                    tr('已识别 {costumes} 套原生 PS4 服装、{mounts} 只支援兽（转换 Steam DLC 时自动替换匹配模型）。').format(
                        costumes=summary['costumes'], mounts=summary['mounts']))
                self.dw8e_label.config(foreground='#166534')
        if not getattr(self, '_initializing', False):
            self.check_addcont()

    def delete_steam_dlc(self):
        paths = self._launcher_paths()
        title, data_dir = paths['title'], paths['data']
        if self.busy:
            messagebox.showinfo(title, tr('另一个任务正在进行。'))
            return
        out_dir = self.steam_dlc_output_target()
        progress_file = data_dir / 'steam-dlc-progress.json'
        if out_dir is None and not progress_file.exists():
            messagebox.showinfo(title, tr('没有可删除的旧 Steam DLC 转换结果。'))
            return
        meta = steam_dlc.read_conversion_meta(out_dir) if out_dir else {}
        meta = meta or {}
        if not messagebox.askokcancel(title, tr(
                '删除已转换的 Steam DLC 文件夹？\n\n{path}\n\n'
                '不会删除或修改你的 Steam 原版游戏文件，之后可以重新点击「转换 Steam DLC…」干净重转。').format(
                    path=out_dir or progress_file)):
            return
        if out_dir and out_dir.exists():
            shutil.rmtree(out_dir)
        progress_file.unlink(missing_ok=True)
        cur = self.v['addcont_dir'].get().strip()
        if cur and out_dir:
            try:
                cur_res, out_res = Path(cur).resolve(), out_dir.resolve()
                is_out = cur_res == out_res or cur_res in out_res.parents
            except OSError:
                is_out = False
            if is_out:
                saved_src = meta.get('source', '')
                new_val = saved_src if saved_src and Path(saved_src).is_dir() else ''
                self.v['addcont_dir'].set(new_val)
                self.cfg['addcont_dir'] = new_val
                paths['save_config'](self.cfg)
        self.check_addcont()
        self.v['task'].set(tr('已删除旧的 Steam DLC 转换结果'))

    def convert_steam_dlc(self):
        paths = self._launcher_paths()
        title, data_dir, runtime = paths['title'], paths['data'], paths['runtime_dir']
        if self.busy:
            messagebox.showinfo(title, tr('另一个任务正在进行。'))
            return
        folder = self.v['addcont_dir'].get().strip()
        res, lang, count = (None, None, 0)
        if folder and Path(folder).is_dir():
            res, lang, count = self.find_steam_res(folder)
        if res is None:
            for meta_dir in ([folder] if folder else []) + [data_dir / 'steam-dlc']:
                meta = steam_dlc.read_conversion_meta(meta_dir)
                saved_src = meta.get('source', '') if meta else ''
                if saved_src and Path(saved_src).is_dir():
                    res, lang, count = self.find_steam_res(saved_src)
                    if res is not None:
                        break
        if res is None:
            chosen = filedialog.askdirectory(title=tr('选择 Steam 版游戏的 RES 文件夹（或游戏根目录）'))
            if not chosen:
                return
            res, lang, count = self.find_steam_res(chosen)
        if res is None:
            messagebox.showerror(title, tr('这个文件夹里没有找到 Steam 版 DLC 的 INFO 文件（形如 316440T.bin）。'))
            return
        out_dir = data_dir / 'steam-dlc'
        dw8e_path = self.v['dw8e_dir'].get().strip()
        dw8e_summary = steam_dlc.summarize_dw8e_source(dw8e_path) if (dw8e_path and Path(dw8e_path).exists()) else None
        use_dw8e = dw8e_path if (dw8e_summary and dw8e_summary['total'] > 0) else None
        lang_names = {'T': tr('繁体中文'), 'E': tr('英文'), 'J': tr('日文')}
        dw8e_line = (tr('\nDW8E 原生源：{dw8e}（已识别 {n} 个原生 PS4 模型）').format(
            dw8e=use_dw8e, n=dw8e_summary['total']) if use_dw8e else '')
        if not messagebox.askokcancel(title, tr(
                '把 Steam 版 DLC 转换成 PS4 版目录？\n\n来源：{src}\n语言：{lang}（{count} 个数据包）\n输出：{out}{dw8e_line}\n\n'
                '不会修改 Steam 原文件。支持服装、坐骑、武器、基地建筑、地图和音乐；少数格式不明的模型不能转换，'
                '对应道具不会放进游戏列表。转换完成后会自动设为当前 DLC 目录并保存。').format(
                    src=res, lang=lang_names.get(lang, lang), count=count, out=out_dir, dw8e_line=dw8e_line)):
            return
        progress_file = data_dir / 'steam-dlc-progress.json'
        log_path = data_dir / 'steam-dlc-convert.log'
        progress_file.unlink(missing_ok=True)
        cmd = paths['steam_dlc_command'](res, out_dir, lang, progress_file,
                                         game_dir=self.v['game_dir'].get().strip() or self.cfg.get('game_dir'),
                                         dw8e_dir=use_dw8e)
        self.dlc_summary = None

        def work():
            with open(log_path, 'w', encoding='utf-8') as log:
                process = subprocess.Popen(cmd, cwd=str(runtime), stdout=log, stderr=subprocess.STDOUT,
                                           creationflags=paths['no_window'])
                last_text = ''
                while process.poll() is None:
                    fraction, text = dlc_progress_info(progress_file)
                    if text != last_text:
                        last_text = text
                        self.events.put(('call', lambda f=fraction, t=text: self.show_dlc_progress(f, t)))
                    time.sleep(0.5)
            if process.returncode != 0:
                raise RuntimeError(tr('Steam DLC 转换失败（退出代码 {code}），详情见 {log}').format(
                    code=process.returncode, log=log_path))
            try:
                data = json.loads(progress_file.read_text(encoding='utf-8'))
                self.dlc_summary = data.get('summary')
            except (OSError, ValueError):
                self.dlc_summary = None
            if not self.dlc_summary:
                raise RuntimeError(tr('转换程序没有写出结果汇总，详情见 {log}').format(log=log_path))

        def done(error):
            self.dlc_progress.pack_forget()
            self.steam_convert_btn.config(state='normal')
            if hasattr(self, 'steam_delete_btn'):
                self.steam_delete_btn.config(state='normal')
            if error:
                self.check_addcont()
                messagebox.showerror(title, str(error))
                return
            self.v['addcont_dir'].set(str(out_dir))
            self.cfg['addcont_dir'] = str(out_dir)
            if dw8e_path:
                self.cfg['dw8e_dir'] = dw8e_path
            paths['save_config'](self.cfg)
            self.check_addcont()
            self.v['task'].set(tr('Steam DLC 转换完成'))
            dw8e_used = self.dlc_summary.get('dw8e_used', 0)
            dw8e_done = (tr('\n其中 {dw8e} 个服装/坐骑已直接替换为 DW8E 原生 PS4 2K 模型。').format(
                dw8e=dw8e_used) if dw8e_used > 0 else '')
            messagebox.showinfo(title, tr(
                'Steam DLC 转换完成：{kept} / {total} 个道具可用（共 {packs} 个数据包）。{dw8e_done}\n\n'
                '已设为当前 DLC 目录并保存。不能转换的道具未放入列表，原因见 steam-dlc-convert.log。').format(
                    kept=self.dlc_summary.get('items_kept', 0), total=self.dlc_summary.get('items_total', 0),
                    packs=self.dlc_summary.get('packs', 0), dw8e_done=dw8e_done))

        self.dlc_progress['value'] = 0
        self.dlc_progress.pack(side='left', padx=(12, 0))
        self.steam_convert_btn.config(state='disabled')
        if hasattr(self, 'steam_delete_btn'):
            self.steam_delete_btn.config(state='disabled')
        self.run_task(work, done)

    def show_dlc_progress(self, fraction, text):
        if fraction is not None:
            self.dlc_progress['value'] = fraction * 100
        self.v['addcont_status'].set(text)
        self.dlc_label.config(foreground='#555')

    def unpack_pkg(self, key):
        paths = self._launcher_paths()
        title, app_dir = paths['title'], paths['app']
        pkg = filedialog.askopenfilename(title=tr('选择你自己的 PKG'), filetypes=[('PS4 PKG', '*.pkg'), (tr('所有文件'), '*.*')])
        if not pkg:
            return
        import pkg_extract
        try:
            info = pkg_extract.Pkg(pkg)
            title_id = (info.content_id.split('-')[1][:9] if getattr(info, 'content_id', '') else '')
        except Exception as error:
            messagebox.showerror(title, tr('无法读取 PKG：{error}').format(error=error))
            return
        default = app_dir / ('GameData' if key == 'game_dir' else 'UpdateData')
        self.show_pkg(True)
        target = filedialog.askdirectory(title=tr('选择解包到的文件夹（建议空文件夹）'), initialdir=str(app_dir))
        target = Path(target) if target else default
        if not messagebox.askokcancel(title, tr('把\n{pkg}\n解包到\n{target}\n？{title_id}').format(
                pkg=pkg, target=target, title_id=f' ({title_id})' if title_id else '')):
            return
        start = time.time()

        def progress(done, total, rate):
            self.events.put(('pkg', done * 100 / total if total else 0))
            self.set_task(tr('解包中 {done:.1f} / {total:.1f} GB，{rate:.0f} MB/s').format(
                done=done / 2**30, total=total / 2**30, rate=rate))

        def work():
            pkg_extract.extract(info, str(target), progress=progress)

        def done(error):
            if error:
                messagebox.showerror(title, tr('解包失败：{error}').format(error=error))
                self.set_task(tr('解包失败'))
                return
            self.v[key].set(str(target))
            self.events.put(('pkg', 100))
            self.set_task(tr('解包完成（{minutes:.1f} 分钟）').format(minutes=(time.time() - start) / 60))
            self.check_game()
            self.save()
        self.run_task(work, done)
