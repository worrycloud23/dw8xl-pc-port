#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mods tab UI mixin and model import/conversion helper for the DW8XL launcher."""
import os
import shutil
import subprocess
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import i18n
from i18n import tr
import mod_tool
import mods as mods_lib
import slot_catalog
import steam_dlc


def _open_path(path):
    os.startfile(path) if os.name == 'nt' else subprocess.Popen(['xdg-open', str(path)])


def filter_mod_entries(entries, query='', mode='all'):
    """Filters cached mod row dicts by search query and filter mode ('all'|'enabled'|'conflicts'|'settings')."""
    q = (query or '').strip().casefold()
    result = []
    for entry in entries:
        if mode == 'enabled' and not entry.get('enabled'):
            continue
        if mode == 'conflicts' and not entry.get('conflicts'):
            continue
        if mode == 'settings' and not entry.get('has_settings'):
            continue
        if q:
            hay = ' '.join(str(entry.get(k, '')) for k in ('id', 'name', 'author', 'description')).casefold()
            if q not in hay:
                continue
        result.append(entry)
    return result


def convert_and_install_model(
    source_mode,
    source_path,
    target_mod_dir,
    pack,
    slot,
    kind='officer',
    entry=None,
    dds_paths=(),
    gamedata=None,
    pack_koei=True,
    write_patch_104='',
    allow_any_shader=False,
    label='',
    new_mod_name='',
    new_mod_author='',
    new_mod_desc='',
):
    """Converts a DW8E native PS4 model, Steam/PC DW8XL .bin, or loose PC .g1m+.dds into a mod.

    Returns dict: {'mod_dir', 'written', 'bytes', 'raw_bytes', 'patch_written', 'validation'}.
    """
    pack_name = pack.strip().upper()
    if pack_name not in mod_tool.PACK_NAMES:
        raise ValueError(f'Invalid pack {pack!r} (expected LINKDATA, LINKDATA1, LINKDATA2, or LINKDATA3)')
    slot_num = int(slot)
    if slot_num < 0:
        raise ValueError(f'Slot must be >= 0 (got {slot_num})')
    kind_val = None if (not kind or kind == 'none') else kind

    if source_mode == 'dw8e':
        locator = mod_tool._resolve_dw8e_locator(source_path, entry or None)
        raw_blob = steam_dlc.load_dw8e_model(locator, kind=kind_val, allow_any_shader=allow_any_shader)
    elif source_mode == 'steam':
        src_bytes = Path(source_path).read_bytes()
        if kind_val is not None:
            steam_dlc.check_model(src_bytes)
        gd = str(steam_dlc.find_ps4_gamedata(gamedata) or '') if gamedata else None
        raw_blob = steam_dlc.convert(src_bytes, kind=kind_val, gamedata=gd)
    elif source_mode == 'pc_loose':
        g1m = Path(source_path).read_bytes()
        if g1m[:4] != b'_M1G':
            raise ValueError(f'{source_path}: expected _M1G / .g1m header')
        if not dds_paths:
            raise ValueError('Select at least one BC1/BC3 .dds texture file')
        textures = [mod_tool.dds_to_pc_g1t_entry(p) for p in dds_paths]
        pc_g1t = steam_dlc.write_textures(textures, platform=0)
        out_m1g, out_g1t = steam_dlc.convert_model(g1m, pc_g1t, kind_val)
        raw_blob = steam_dlc.join([out_m1g, out_g1t])
    else:
        raise ValueError(f'Unknown source mode: {source_mode!r}')

    compressed_blob = mod_tool.pack_koei_bytes(raw_blob) if pack_koei else raw_blob

    mod_dir = Path(target_mod_dir)
    if not mod_dir.exists() or not any(mod_dir.iterdir()):
        mod_tool.init_mod(
            mod_dir,
            name=new_mod_name.strip() or mod_dir.name,
            author=new_mod_author.strip(),
            version='1.0',
            desc=new_mod_desc.strip(),
        )

    slug = (label or '').strip()
    if slug:
        slug = ''.join(ch if ch.isalnum() or ch == '_' else '_' for ch in slug.lower()).strip('_')
    filename = f'{slot_num}_{slug}.bin' if slug else f'{slot_num}.bin'
    dest = mod_dir / 'linkdata' / pack_name / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(compressed_blob)

    patch_written = None
    if write_patch_104:
        patch_name = Path(write_patch_104).name
        patch_dst = mod_dir / 'PATCH' / 'DATA' / patch_name
        patch_dst.parent.mkdir(parents=True, exist_ok=True)
        patch_data = mod_tool.pack_koei_bytes(raw_blob) if patch_name.lower().endswith('.gz') else raw_blob
        patch_dst.write_bytes(patch_data)
        patch_written = patch_dst

    validation = mod_tool._validate_folder(mod_dir, gamedata or None)
    return {
        'mod_dir': mod_dir,
        'written': dest,
        'bytes': len(compressed_blob),
        'raw_bytes': len(raw_blob),
        'patch_written': patch_written,
        'validation': validation,
    }


class ModsPageMixin:
    """Mixin implementing the Launcher's Mods tab, dialogs, and model import wizard."""

    def _mods_dir(self):
        return self._launcher_paths()['mods_dir']

    def _mods_config(self):
        return self._launcher_paths()['mods_config']

    def _runtime_dir(self):
        return self._launcher_paths()['runtime_dir']

    def _app_title(self):
        return self._launcher_paths()['title']

    def page_mods(self, page):
        self.mod_order = []
        self.mod_disabled = set()
        self.mod_winners = {}
        self.all_conflicts = []
        self.mod_dep_issues = {'missing_requires': [], 'cycles': []}
        self.mod_conflicts = {}
        self._mod_rows = []
        self._mod_filter_modes = [
            ('all', tr('全部')),
            ('enabled', tr('已启用')),
            ('conflicts', tr('有冲突')),
            ('settings', tr('可调参数')),
        ]
        self.mod_preview_img = None
        top = ttk.Frame(page)
        top.grid(row=0, column=0, sticky='ew', pady=(0, 6))
        ttk.Checkbutton(top, variable=self.v['mods_enabled'], text=tr('启用模组'),
                        command=self.save).pack(side='left')
        ttk.Label(top, text=tr('无需手动排序：无冲突自动生效；仅在多个模组改同一资源时点「解决冲突…」选择生效项。'),
                  style='Muted.TLabel').pack(side='left', padx=(12, 0))

        bar = ttk.Frame(page)
        bar.grid(row=1, column=0, sticky='ew', pady=(0, 6))
        ttk.Button(bar, text=tr('导入模组…'), command=self.import_mod_ui).pack(side='left')
        ttk.Button(bar, text=tr('导入模型向导…'), command=self.import_model_wizard).pack(side='left', padx=(6, 0))
        ttk.Button(bar, text=tr('启用 / 禁用'), command=self.toggle_selected_mod).pack(side='left', padx=(6, 0))
        self.mod_settings_btn = ttk.Button(bar, text=tr('模组设置…'), command=self.open_mod_settings_dialog, state='disabled')
        self.mod_settings_btn.pack(side='left', padx=(6, 0))
        self.mod_resolve_btn = ttk.Button(bar, text=tr('解决冲突…'), command=self.resolve_conflicts_dialog, state='disabled')
        self.mod_resolve_btn.pack(side='left', padx=(6, 0))
        ttk.Button(bar, text=tr('刷新'), command=self.refresh_mods).pack(side='left', padx=(10, 0))
        ttk.Button(bar, text=tr('打开模组目录'), command=self.open_mods_dir).pack(side='left', padx=(6, 0))
        ttk.Button(bar, text=tr('删除'), command=self.delete_selected_mod).pack(side='right')

        filter_bar = ttk.Frame(page)
        filter_bar.grid(row=2, column=0, sticky='ew', pady=(0, 6))
        ttk.Label(filter_bar, text=tr('搜索：'), style='Muted.TLabel').pack(side='left')
        search_entry = ttk.Entry(filter_bar, textvariable=self.v['mod_search'], width=22)
        search_entry.pack(side='left', padx=(2, 2))
        ttk.Button(filter_bar, text='×', width=3, command=lambda: self.v['mod_search'].set('')).pack(side='left', padx=(0, 8))
        ttk.Combobox(filter_bar, textvariable=self.v['mod_filter'], state='readonly', width=11,
                     values=[label for _key, label in self._mod_filter_modes]).pack(side='left')
        ttk.Button(filter_bar, text=tr('打包分享 .zip…'), command=self.export_selected_mod).pack(side='right')
        ttk.Button(filter_bar, text=tr('校验模组'), command=self.validate_selected_mod).pack(side='right', padx=(0, 6))
        ttk.Button(filter_bar, text=tr('新建模组…'), command=self.new_mod_dialog).pack(side='right', padx=(0, 6))
        self.v['mod_search'].trace_add('write', lambda *_: self._render_mod_tree())
        self.v['mod_filter'].trace_add('write', lambda *_: self._render_mod_tree())

        list_frame = ttk.Frame(page)
        list_frame.grid(row=3, column=0, sticky='nsew')
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        cols = ('on', 'name', 'version', 'content', 'conflicts')
        self.mod_tree = ttk.Treeview(list_frame, columns=cols, show='headings', height=10, selectmode='browse')
        for col, label, width, anchor in (
            ('on', tr('启用'), 52, 'center'),
            ('name', tr('名称'), 240, 'w'),
            ('version', tr('版本'), 80, 'center'),
            ('content', tr('内容'), 210, 'w'),
            ('conflicts', tr('冲突'), 70, 'center'),
        ):
            self.mod_tree.heading(col, text=label)
            self.mod_tree.column(col, width=width, anchor=anchor, stretch=(col in ('name', 'content')))
        scroll = ttk.Scrollbar(list_frame, orient='vertical', command=self.mod_tree.yview)
        self.mod_tree.configure(yscrollcommand=scroll.set)
        self.mod_tree.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        self.mod_tree.bind('<<TreeviewSelect>>', self._on_mod_select)
        self.mod_tree.bind('<Double-1>', lambda _e: self.toggle_selected_mod())
        self.mod_tree.bind('<Button-3>', self._on_mod_context_menu)
        self.mod_context_menu = tk.Menu(self, tearoff=0)
        self.mod_context_menu.add_command(label=tr('启用 / 禁用'), command=self.toggle_selected_mod)
        self.mod_context_menu.add_command(label=tr('模组设置…'), command=self.open_mod_settings_dialog)
        self.mod_context_menu.add_separator()
        self.mod_context_menu.add_command(label=tr('打开此模组目录'), command=self.open_selected_mod_dir)
        self.mod_context_menu.add_command(label=tr('校验模组'), command=self.validate_selected_mod)
        self.mod_context_menu.add_command(label=tr('打包分享 .zip…'), command=self.export_selected_mod)
        self.mod_context_menu.add_separator()
        self.mod_context_menu.add_command(label=tr('删除'), command=self.delete_selected_mod)

        detail = ttk.LabelFrame(page, text=tr('模组详情'), padding=8)
        detail.grid(row=4, column=0, sticky='ew', pady=(8, 0))
        detail.columnconfigure(1, weight=1)
        self.mod_preview_lbl = ttk.Label(detail, width=18, anchor='center')
        self.mod_preview_lbl.grid(row=0, column=0, rowspan=3, padx=(0, 10), sticky='nw')
        self.mod_detail_title = ttk.Label(detail, text=tr('未选择模组'), font=('TkDefaultFont', 10, 'bold'))
        self.mod_detail_title.grid(row=0, column=1, sticky='w')
        self.mod_detail_meta = ttk.Label(detail, text='', style='Muted.TLabel')
        self.mod_detail_meta.grid(row=1, column=1, sticky='w', pady=(2, 4))
        self.mod_detail_desc = ttk.Label(detail, text='', justify='left', wraplength=540)
        self.mod_detail_desc.grid(row=2, column=1, sticky='nw')
        self.wrap_labels.append(self.mod_detail_desc)
        self.mod_status_lbl = ttk.Label(page, text='', style='Muted.TLabel', justify='left', wraplength=680)
        self.mod_status_lbl.grid(row=5, column=0, sticky='w', pady=(6, 0))
        self.wrap_labels.append(self.mod_status_lbl)

        self.mod_tree.tag_configure('even', background=self.palette['surface'])
        self.mod_tree.tag_configure('odd', background=self.palette['stripe'])
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)

    def _read_mod_settings(self):
        try:
            return mods_lib.read_config(self._mods_config())
        except (OSError, ValueError):
            return [], [], {}

    def _persist_mods(self):
        mods_lib.save_config(self._mods_config(), self.mod_order, sorted(self.mod_disabled), self.mod_winners)

    def _selected_mod_name(self):
        sel = self.mod_tree.selection()
        return sel[0] if sel else None

    def refresh_mods(self, keep_selection=None):
        if keep_selection is None:
            keep_selection = self._selected_mod_name()
        mods_dir = self._mods_dir()
        game = self.v['game_dir'].get().strip() or None
        mods_lib.seed_bundled_mods(self._runtime_dir() / 'mods', mods_dir, self._mods_config(), game)
        available = mods_lib.discover(mods_dir, game)
        order, disabled, winners = self._read_mod_settings()
        self.mod_winners = dict(winners)
        chosen = list(dict.fromkeys(n for n in [*order, *available] if n in available))
        self.mod_disabled = {n for n in disabled if n in available}
        enabled_raw = [n for n in chosen if n not in self.mod_disabled]
        enabled_names = mods_lib.resolve_order(mods_dir, enabled_raw, game)
        self.mod_order = enabled_names + [n for n in chosen if n in self.mod_disabled]
        self.mod_dep_issues = mods_lib.dependency_issues(mods_dir, enabled_names, game)
        conflict_list = mods_lib.conflicts(mods_dir, enabled_names, game)
        self.all_conflicts = conflict_list
        self.mod_conflicts = {}
        for path, owners in conflict_list:
            winner = mods_lib.resolved_winner(path, owners, self.mod_winners)
            for owner in owners:
                self.mod_conflicts.setdefault(owner, []).append((path, winner))
        self.mod_resolve_btn.config(state='normal' if conflict_list else 'disabled')
        self._mod_rows = []
        self._mods_loaded = True
        for name in self.mod_order:
            folder = mods_dir / name
            info = mods_lib.mod_info(folder, game)
            summary = mods_lib.mod_summary(folder, game)
            parts = []
            if summary['linkdata']:
                parts.append(tr('槽位 {n}').format(n=summary['linkdata']))
            if summary.get('tables'):
                parts.append(tr('表补丁 {n}').format(n=summary['tables']))
            if summary.get('addcont'):
                parts.append(f'DLC {summary["addcont"]}')
            if summary['textures']:
                parts.append(tr('贴图 {n}').format(n=summary['textures']))
            if summary['patches']:
                parts.append(tr('补丁 {n}').format(n=summary['patches']))
            if summary['files']:
                parts.append(tr('文件 {n}').format(n=summary['files']))
            if summary.get('settings'):
                parts.append(tr('参数 {n}').format(n=summary['settings']))
            c_count = len(self.mod_conflicts.get(name, ()))
            self._mod_rows.append({
                'id': name,
                'name': info['name'],
                'author': info['author'],
                'version': info['version'],
                'description': info['description'],
                'content': ' · '.join(parts) or '-',
                'enabled': name not in self.mod_disabled,
                'conflicts': c_count,
                'has_settings': bool(summary.get('settings')),
            })
        self._render_mod_tree(keep_selection)
        status = tr('共 {total} 个模组（已启用 {enabled} 个，{conflicts} 处冲突）· 目录：{path}').format(
            total=len(self.mod_order), enabled=len(enabled_names), conflicts=len(conflict_list), path=mods_dir)
        missing = self.mod_dep_issues.get('missing_requires', [])
        if missing:
            pairs = ', '.join(f'{m}→{d}' for m, d in missing[:4])
            status += '\n' + tr('缺少前置模组：{pairs}').format(pairs=pairs)
        declared_conflicts = self.mod_dep_issues.get('declared_conflicts', [])
        if declared_conflicts:
            pairs = ', '.join(f'{a} ↔ {b}' for a, b in declared_conflicts[:4])
            status += '\n' + tr('检测到不兼容模组：{pairs}').format(pairs=pairs)
        self.mod_status_lbl.config(text=status)

    def _render_mod_tree(self, keep_selection=None):
        if not hasattr(self, 'mod_tree'):
            return
        if keep_selection is None:
            keep_selection = self._selected_mod_name()
        mode_map = {label: key for key, label in self._mod_filter_modes}
        mode = mode_map.get(self.v['mod_filter'].get(), 'all')
        visible = filter_mod_entries(self._mod_rows, self.v['mod_search'].get(), mode)
        self.mod_tree.delete(*self.mod_tree.get_children())
        visible_ids = []
        for row_idx, item in enumerate(visible):
            name = item['id']
            visible_ids.append(name)
            c_count = item['conflicts']
            self.mod_tree.insert('', 'end', iid=name, tags=('odd' if row_idx % 2 else 'even',), values=(
                '✓' if item['enabled'] else ' ',
                item['name'],
                item['version'],
                item['content'],
                f'⚠ {c_count}' if c_count else '',
            ))
        if keep_selection and keep_selection in visible_ids:
            self.mod_tree.selection_set(keep_selection)
        elif visible_ids:
            self.mod_tree.selection_set(visible_ids[0])
        self._on_mod_select()

    def _on_mod_context_menu(self, event):
        row = self.mod_tree.identify_row(event.y)
        if not row:
            return
        self.mod_tree.selection_set(row)
        self._on_mod_select()
        has_settings = any(r['id'] == row and r['has_settings'] for r in self._mod_rows)
        self.mod_context_menu.entryconfig(1, state='normal' if has_settings else 'disabled')
        try:
            self.mod_context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.mod_context_menu.grab_release()

    def open_selected_mod_dir(self):
        name = self._selected_mod_name()
        if not name:
            return
        target = self._mods_dir() / name
        if target.is_dir():
            _open_path(target)

    def new_mod_dialog(self):
        mods_dir = self._mods_dir()
        title = self._app_title()
        win = tk.Toplevel(self)
        win.title(tr('新建模组'))
        win.configure(background=self.palette['bg'])
        win.transient(self)
        win.grab_set()
        frame = ttk.Frame(win, padding=14)
        frame.grid(sticky='nsew')
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        fields = [
            ('slug', tr('文件夹名（英文/数字）：'), 'my-mod'),
            ('name', tr('显示名称：'), ''),
            ('author', tr('作者：'), ''),
            ('version', tr('版本：'), '1.0'),
            ('desc', tr('简介：'), ''),
        ]
        vars_map = {}
        for idx, (key, label, default) in enumerate(fields):
            ttk.Label(frame, text=label).grid(row=idx, column=0, sticky='w', padx=(0, 10), pady=4)
            v = tk.StringVar(value=default)
            ttk.Entry(frame, textvariable=v, width=36).grid(row=idx, column=1, sticky='ew', pady=4)
            vars_map[key] = v
        frame.columnconfigure(1, weight=1)

        def create():
            slug = vars_map['slug'].get().strip()
            name = vars_map['name'].get().strip() or slug
            if not slug or any(ch in slug for ch in '/\\:*?"<>|'):
                messagebox.showerror(title, tr('请输入有效的文件夹名（不含路径符号）。'), parent=win)
                return
            target = mods_dir / slug
            try:
                mods_dir.mkdir(parents=True, exist_ok=True)
                mod_tool.init_mod(target, name=name, author=vars_map['author'].get().strip(),
                                  version=vars_map['version'].get().strip() or '1.0',
                                  desc=vars_map['desc'].get().strip())
            except (OSError, ValueError) as error:
                messagebox.showerror(title, str(error), parent=win)
                return
            win.destroy()
            self.refresh_mods(keep_selection=slug)
            if messagebox.askyesno(title, tr('已创建模组模板：{path}\n\n现在打开该模组文件夹吗？').format(path=target)):
                _open_path(target)

        btns = ttk.Frame(frame)
        btns.grid(row=len(fields), column=0, columnspan=2, sticky='e', pady=(10, 0))
        ttk.Button(btns, text=tr('取消'), command=win.destroy).pack(side='right', padx=(6, 0))
        ttk.Button(btns, text=tr('创建'), style='Accent.TButton', command=create).pack(side='right')

    def validate_selected_mod(self):
        name = self._selected_mod_name()
        if not name:
            return
        title = self._app_title()
        game = self.v['game_dir'].get().strip() or None
        report = mod_tool._validate_folder(self._mods_dir() / name, game)
        lines = []
        if report['errors']:
            lines.append(tr('错误（{n}）：').format(n=len(report['errors'])))
            lines += [f'  • {e}' for e in report['errors'][:12]]
        if report['warnings']:
            if lines:
                lines.append('')
            lines.append(tr('警告（{n}）：').format(n=len(report['warnings'])))
            lines += [f'  • {w}' for w in report['warnings'][:12]]
        if report['ok'] and not report['warnings']:
            messagebox.showinfo(title, tr('模组「{name}」校验通过，未发现错误或警告。').format(name=name))
        elif report['ok']:
            messagebox.showwarning(title, tr('模组「{name}」校验通过，但有以下警告：\n\n{details}').format(
                name=name, details='\n'.join(lines)))
        else:
            messagebox.showerror(title, tr('模组「{name}」校验未通过：\n\n{details}').format(
                name=name, details='\n'.join(lines)))

    def export_selected_mod(self):
        name = self._selected_mod_name()
        if not name:
            return
        title = self._app_title()
        game = self.v['game_dir'].get().strip() or None
        dest = filedialog.asksaveasfilename(
            title=tr('导出模组为 .zip'),
            initialfile=f'{name}.zip',
            defaultextension='.zip',
            filetypes=[('ZIP', '*.zip')],
        )
        if not dest:
            return
        try:
            count, total = mod_tool.pack_mod(self._mods_dir() / name, dest, validate=True, game_dir=game)
        except (OSError, ValueError) as error:
            messagebox.showerror(title, str(error))
            return
        messagebox.showinfo(title, tr('已导出模组：{path}（{count} 个文件，{kb:.1f} KB）').format(
            path=dest, count=count, kb=total / 1024))

    def import_model_wizard(self):
        """Graphical wizard for importing DW8E native PS4 / Steam / loose PC models into a mod."""
        title = self._app_title()
        mods_dir = self._mods_dir()
        existing_mods = mods_lib.discover(mods_dir, self.v['game_dir'].get().strip() or None)

        win = tk.Toplevel(self)
        win.title(tr('导入服装 / 转换模型向导'))
        win.configure(background=self.palette['bg'])
        win.transient(self)
        win.grab_set()
        frame = ttk.Frame(win, padding=14)
        frame.grid(sticky='nsew')
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)

        src_modes = [
            ('dw8e', tr('DW8E 原生 PS4 模型（e*.bin / .zip / 文件夹）')),
            ('steam', tr('Steam/PC 版 DW8XL 资源（.bin）')),
            ('pc_loose', tr('散装 PC 模型（.g1m + .dds）')),
        ]
        src_mode_var = tk.StringVar(value=src_modes[0][1])
        src_path_var = tk.StringVar(value=self.v.get('dw8e_dir', tk.StringVar()).get())
        src_entry_var = tk.StringVar()
        dds_list = []
        dds_summary_var = tk.StringVar(value=tr('未选择 .dds 贴图'))

        row = 0
        ttk.Label(frame, text=tr('来源类型：')).grid(row=row, column=0, sticky='w', pady=3)
        src_box = ttk.Combobox(frame, textvariable=src_mode_var, state='readonly',
                               values=[label for _k, label in src_modes], width=42)
        src_box.grid(row=row, column=1, columnspan=2, sticky='ew', pady=3)

        row += 1
        ttk.Label(frame, text=tr('源文件/目录：')).grid(row=row, column=0, sticky='w', pady=3)
        ttk.Entry(frame, textvariable=src_path_var, width=42).grid(row=row, column=1, sticky='ew', pady=3)

        def pick_src_file():
            mode = next(k for k, lbl in src_modes if lbl == src_mode_var.get())
            if mode == 'dw8e':
                p = filedialog.askopenfilename(parent=win, filetypes=[('DW8E', '*.bin *.zip'), (tr('所有文件'), '*.*')])
            elif mode == 'steam':
                p = filedialog.askopenfilename(parent=win, filetypes=[('BIN', '*.bin'), (tr('所有文件'), '*.*')])
            else:
                p = filedialog.askopenfilename(parent=win, filetypes=[('G1M', '*.g1m *.bin'), (tr('所有文件'), '*.*')])
            if p:
                src_path_var.set(p)

        def pick_src_dir():
            p = filedialog.askdirectory(parent=win)
            if p:
                src_path_var.set(p)

        src_btns = ttk.Frame(frame)
        src_btns.grid(row=row, column=2, sticky='w', padx=(6, 0))
        ttk.Button(src_btns, text=tr('文件…'), command=pick_src_file).pack(side='left')
        ttk.Button(src_btns, text=tr('目录…'), command=pick_src_dir).pack(side='left', padx=(4, 0))

        row += 1
        entry_lbl = ttk.Label(frame, text=tr('压缩包条目：'))
        entry_lbl.grid(row=row, column=0, sticky='w', pady=3)
        entry_widget = ttk.Entry(frame, textvariable=src_entry_var, width=30)
        entry_widget.grid(row=row, column=1, sticky='ew', pady=3)
        ttk.Label(frame, text=tr('如 e39860.bin（仅 .zip/多文件时需填）'), style='Muted.TLabel').grid(
            row=row, column=2, sticky='w', padx=(6, 0))

        row += 1
        dds_lbl = ttk.Label(frame, text=tr('PC DDS 贴图：'))
        dds_lbl.grid(row=row, column=0, sticky='w', pady=3)
        ttk.Label(frame, textvariable=dds_summary_var, style='Muted.TLabel').grid(row=row, column=1, sticky='w', pady=3)

        def pick_dds():
            files = filedialog.askopenfilenames(parent=win, filetypes=[('DDS', '*.dds')])
            if files:
                dds_list[:] = list(files)
                dds_summary_var.set(tr('已选 {n} 个 .dds').format(n=len(dds_list)))

        dds_btn = ttk.Button(frame, text=tr('选择 .dds…'), command=pick_dds)
        dds_btn.grid(row=row, column=2, sticky='w', padx=(6, 0))

        # Target officer / weapon lookup
        row += 1
        ttk.Separator(frame, orient='horizontal').grid(row=row, column=0, columnspan=3, sticky='ew', pady=8)
        row += 1
        ttk.Label(frame, text=tr('检索武将/武器：')).grid(row=row, column=0, sticky='w', pady=3)
        search_var = tk.StringVar()
        ttk.Entry(frame, textvariable=search_var, width=30).grid(row=row, column=1, sticky='ew', pady=3)
        ttk.Label(frame, text=tr('支持中/英文、U081、W081、槽位号'), style='Muted.TLabel').grid(
            row=row, column=2, sticky='w', padx=(6, 0))

        row += 1
        slot_list = tk.Listbox(frame, height=6, exportselection=False)
        slot_list.grid(row=row, column=0, columnspan=3, sticky='ew', pady=(2, 6))
        catalog_hits = []

        pack_var = tk.StringVar(value='LINKDATA1')
        slot_var = tk.StringVar(value='7602')
        kind_var = tk.StringVar(value='officer')
        label_var = tk.StringVar()
        patch_name_var = tk.StringVar()
        write_patch_var = tk.BooleanVar(value=False)
        compress_var = tk.BooleanVar(value=True)
        patch_note_var = tk.StringVar(value='')

        def refresh_catalog(*_args):
            hits = slot_catalog.search(search_var.get())[:80]
            catalog_hits[:] = hits
            slot_list.delete(0, 'end')
            for e in hits:
                shadow = f'  [1.04: {e["patch_104"]}]' if e['patch_104'] else ''
                name = e['en'] if i18n.LANG == 'en' else f'{e["zh"]} ({e["en"]})'
                slot_list.insert('end', f'{e["code"]} {name}  →  {e["pack"]} #{e["slot"]}{shadow}')

        def on_pick_slot(_event=None):
            sel = slot_list.curselection()
            if not sel:
                return
            e = catalog_hits[sel[0]]
            pack_var.set(e['pack'])
            slot_var.set(str(e['slot']))
            kind_var.set('weapon' if e['kind'] == 'weapon' else 'officer')
            label_var.set(slot_catalog.target_filename(e).split('_', 1)[1].rsplit('.', 1)[0])
            if e['patch_104']:
                patch_name_var.set(e['patch_104'])
                write_patch_var.set(True)
                patch_note_var.set(tr('检测到 1.04 覆盖文件：{name}（已自动勾选同时写入 PATCH/DATA）').format(name=e['patch_104']))
            else:
                patch_name_var.set('')
                write_patch_var.set(False)
                patch_note_var.set('')

        search_var.trace_add('write', refresh_catalog)
        slot_list.bind('<<ListboxSelect>>', on_pick_slot)
        refresh_catalog()

        row += 1
        target_row = ttk.Frame(frame)
        target_row.grid(row=row, column=0, columnspan=3, sticky='ew', pady=2)
        ttk.Label(target_row, text=tr('包：')).pack(side='left')
        ttk.Combobox(target_row, textvariable=pack_var, state='readonly', width=12,
                     values=list(mod_tool.PACK_NAMES)).pack(side='left', padx=(2, 8))
        ttk.Label(target_row, text=tr('槽位：')).pack(side='left')
        ttk.Entry(target_row, textvariable=slot_var, width=8).pack(side='left', padx=(2, 8))
        ttk.Label(target_row, text=tr('类型：')).pack(side='left')
        ttk.Combobox(target_row, textvariable=kind_var, state='readonly', width=9,
                     values=('officer', 'mount', 'weapon', 'none')).pack(side='left', padx=(2, 8))
        ttk.Checkbutton(target_row, variable=compress_var, text=tr('Koei 压缩打包')).pack(side='left')

        row += 1
        ttk.Checkbutton(frame, variable=write_patch_var,
                        text=tr('同时写入 1.04 PATCH/DATA 覆盖文件')).grid(row=row, column=0, columnspan=2, sticky='w', pady=2)
        ttk.Label(frame, textvariable=patch_note_var, style='Muted.TLabel').grid(
            row=row, column=2, sticky='w')

        row += 1
        ttk.Separator(frame, orient='horizontal').grid(row=row, column=0, columnspan=3, sticky='ew', pady=8)
        row += 1
        dest_mod_var = tk.StringVar(value=existing_mods[0] if existing_mods else 'custom-model')
        dest_name_var = tk.StringVar()
        ttk.Label(frame, text=tr('目标模组：')).grid(row=row, column=0, sticky='w', pady=3)
        ttk.Combobox(frame, textvariable=dest_mod_var, values=existing_mods, width=28).grid(
            row=row, column=1, sticky='ew', pady=3)
        ttk.Label(frame, text=tr('可选择已有或输入新文件夹名'), style='Muted.TLabel').grid(
            row=row, column=2, sticky='w', padx=(6, 0))

        row += 1
        ttk.Label(frame, text=tr('新模组显示名：')).grid(row=row, column=0, sticky='w', pady=3)
        ttk.Entry(frame, textvariable=dest_name_var, width=28).grid(row=row, column=1, sticky='ew', pady=3)

        def update_mode_fields(*_args):
            mode = next(k for k, lbl in src_modes if lbl == src_mode_var.get())
            entry_widget.config(state='normal' if mode == 'dw8e' else 'disabled')
            dds_btn.config(state='normal' if mode == 'pc_loose' else 'disabled')

        src_mode_var.trace_add('write', update_mode_fields)
        update_mode_fields()

        def run_import():
            mode = next(k for k, lbl in src_modes if lbl == src_mode_var.get())
            src = src_path_var.get().strip()
            slug = dest_mod_var.get().strip()
            if not src:
                messagebox.showerror(title, tr('请选择源文件或目录。'), parent=win)
                return
            if not slug or any(ch in slug for ch in '/\\:*?"<>|'):
                messagebox.showerror(title, tr('请输入有效的目标模组文件夹名。'), parent=win)
                return
            try:
                slot_num = int(slot_var.get().strip())
            except ValueError:
                messagebox.showerror(title, tr('槽位号必须是整数。'), parent=win)
                return
            game = self.v['game_dir'].get().strip() or None
            target_dir = mods_dir / slug
            result_holder = []

            def work():
                res = convert_and_install_model(
                    source_mode=mode,
                    source_path=src,
                    target_mod_dir=target_dir,
                    pack=pack_var.get(),
                    slot=slot_num,
                    kind=kind_var.get(),
                    entry=src_entry_var.get().strip() or None,
                    dds_paths=tuple(dds_list),
                    gamedata=game,
                    pack_koei=compress_var.get(),
                    write_patch_104=patch_name_var.get() if write_patch_var.get() else '',
                    label=label_var.get(),
                    new_mod_name=dest_name_var.get().strip() or slug,
                )
                result_holder.append(res)

            def done(error):
                if error:
                    messagebox.showerror(title, tr('模型转换/导入失败：{error}').format(error=error), parent=win)
                    return
                res = result_holder[0]
                if slug in self.mod_disabled:
                    self.mod_disabled.remove(slug)
                self.refresh_mods(keep_selection=slug)
                self._persist_mods()
                extra = f'\n1.04 PATCH/DATA: {res["patch_written"]}' if res['patch_written'] else ''
                val = res['validation']
                note = tr('校验通过') if val['ok'] else tr('校验有错误：') + '; '.join(val['errors'][:3])
                win.destroy()
                messagebox.showinfo(title, tr('已导入模型到 {path}（{kb:.1f} KB）{extra}\n{note}').format(
                    path=res['written'], kb=res['bytes'] / 1024, extra=extra, note=note))

            self.run_task(work, done)

        btns = ttk.Frame(frame)
        btns.grid(row=row + 1, column=0, columnspan=3, sticky='e', pady=(12, 0))
        ttk.Button(btns, text=tr('取消'), command=win.destroy).pack(side='right', padx=(6, 0))
        ttk.Button(btns, text=tr('转换并导入'), style='Accent.TButton', command=run_import).pack(side='right')

    def _on_mod_select(self, _event=None):
        name = self._selected_mod_name()
        self.mod_preview_img = None
        self.mod_preview_lbl.config(image='', text='')
        if not name:
            self.mod_detail_title.config(text=tr('未选择模组'))
            self.mod_detail_meta.config(text='')
            self.mod_detail_desc.config(text='')
            self.mod_settings_btn.config(state='disabled')
            return
        game = self.v['game_dir'].get().strip() or None
        folder = self._mods_dir() / name
        info = mods_lib.mod_info(folder, game)
        schema = mods_lib.mod_settings_schema(folder, game)
        self.mod_settings_btn.config(state='normal' if schema else 'disabled')
        self.mod_detail_title.config(text=info['name'])
        meta = [tr('文件夹：{name}').format(name=name)]
        if info['author']:
            meta.append(tr('作者：{author}').format(author=info['author']))
        if info['version']:
            meta.append(tr('版本：{version}').format(version=info['version']))
        self.mod_detail_meta.config(text='   |   '.join(meta))
        desc = info['description']
        if schema:
            saved = mods_lib.read_mod_settings(self._mods_config()).get(name, {})
            current = mods_lib.effective_mod_settings(folder, saved, game)
            label_key = 'label_en' if i18n.LANG == 'en' else 'label'
            summary_items = []
            for spec in schema:
                val = current[spec['key']]
                val_text = ('✓' if val else '✗') if spec['type'] == 'bool' else str(val)
                summary_items.append(f'{spec[label_key]}={val_text}')
            desc = (desc + '\n\n' if desc else '') + tr('当前参数：') + ' · '.join(summary_items)
        conflicts = self.mod_conflicts.get(name, ())
        if conflicts:
            lines = [tr('冲突资源（当前生效）：')]
            for path, winner in conflicts[:6]:
                lines.append(f'  • {path} → {winner}')
            if len(conflicts) > 6:
                lines.append(tr('  … 还有 {n} 处').format(n=len(conflicts) - 6))
            desc = (desc + '\n\n' if desc else '') + '\n'.join(lines)
        self.mod_detail_desc.config(text=desc)
        if info['image']:
            try:
                from PIL import Image, ImageTk
                with Image.open(info['image']) as img:
                    img.thumbnail((140, 100))
                    self.mod_preview_img = ImageTk.PhotoImage(img.convert('RGBA'))
                self.mod_preview_lbl.config(image=self.mod_preview_img)
            except Exception:
                self.mod_preview_lbl.config(text=tr('（预览失败）'))

    def import_mod_ui(self):
        title = self._app_title()
        mods_dir = self._mods_dir()
        source = filedialog.askopenfilename(title=tr('选择模组 .zip（取消则选择文件夹）'),
                                            filetypes=[('ZIP', '*.zip'), (tr('所有文件'), '*.*')])
        if not source:
            source = filedialog.askdirectory(title=tr('选择模组文件夹'))
        if not source:
            return
        try:
            name = mods_lib.install_mod(source, mods_dir, self.v['game_dir'].get().strip() or None)
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror(title, str(error))
            return
        self.refresh_mods(keep_selection=name)
        self._persist_mods()
        self.v['task'].set(tr('已导入模组：{name}').format(name=name))

    def toggle_selected_mod(self):
        name = self._selected_mod_name()
        if not name:
            return
        if name in self.mod_disabled:
            self.mod_disabled.remove(name)
        else:
            self.mod_disabled.add(name)
        self._persist_mods()
        self.refresh_mods(keep_selection=name)

    def open_mod_settings_dialog(self):
        name = self._selected_mod_name()
        if not name:
            return
        game = self.v['game_dir'].get().strip() or None
        folder = self._mods_dir() / name
        schema = mods_lib.mod_settings_schema(folder, game)
        if not schema:
            return
        info = mods_lib.mod_info(folder, game)
        presets = mods_lib.mod_settings_presets(folder, game)
        saved = mods_lib.read_mod_settings(self._mods_config()).get(name, {})
        current = mods_lib.effective_mod_settings(folder, saved, game)
        label_key = 'label_en' if i18n.LANG == 'en' else 'label'
        desc_key = 'description_en' if i18n.LANG == 'en' else 'description'

        win = tk.Toplevel(self)
        win.title(tr('模组设置 — {name}').format(name=info['name']))
        win.configure(background=self.palette['bg'])
        win.transient(self)
        win.grab_set()
        frame = ttk.Frame(win, padding=14)
        frame.grid(sticky='nsew')
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        ttk.Label(frame, text=tr('以下参数将在下次启动游戏且该模组启用时生效：'),
                  style='Muted.TLabel').grid(row=0, column=0, columnspan=3, sticky='w', pady=(0, 10))
        vars_by_key = {}
        row_offset = 1
        if presets:
            preset_bar = ttk.Frame(frame)
            preset_bar.grid(row=row_offset, column=0, columnspan=3, sticky='w', pady=(0, 10))
            ttk.Label(preset_bar, text=tr('快速预设：'), style='Muted.TLabel').pack(side='left', padx=(0, 8))
            for preset in presets:
                def make_preset_cb(values):
                    def _apply():
                        for pkey, pval in values.items():
                            if pkey in vars_by_key:
                                vars_by_key[pkey][1].set(pval)
                    return _apply
                btn = ttk.Button(preset_bar, text=preset[label_key], command=make_preset_cb(preset['values']))
                btn.pack(side='left', padx=(0, 6))
                if preset.get(desc_key):
                    self.tip(btn, preset[desc_key])
            row_offset += 1
        for idx, spec in enumerate(schema, start=row_offset):
            key = spec['key']
            kind = spec['type']
            lbl = ttk.Label(frame, text=spec[label_key])
            lbl.grid(row=idx, column=0, sticky='w', padx=(0, 14), pady=4)
            tip_text = spec.get(desc_key) or ''
            if tip_text:
                self.tip(lbl, tip_text)
            if kind == 'bool':
                var = tk.BooleanVar(value=bool(current[key]))
                cb = ttk.Checkbutton(frame, variable=var)
                cb.grid(row=idx, column=1, columnspan=2, sticky='w', pady=4)
                if tip_text:
                    self.tip(cb, tip_text)
                vars_by_key[key] = (spec, var)
            elif kind == 'choice':
                var = tk.StringVar(value=str(current[key]))
                box = ttk.Combobox(frame, textvariable=var, values=spec['choices'], state='readonly', width=20)
                box.grid(row=idx, column=1, columnspan=2, sticky='w', pady=4)
                if tip_text:
                    self.tip(box, tip_text)
                vars_by_key[key] = (spec, var)
            else:
                var = (tk.IntVar if kind == 'int' else tk.DoubleVar)(value=current[key])
                lo, hi, step = spec.get('min'), spec.get('max'), spec.get('step', 1)
                if lo is not None and hi is not None:
                    def make_scale_cb(s, v):
                        def _on_scale(raw):
                            num = float(raw)
                            if s['type'] == 'int':
                                st = s.get('step') or 1
                                base = s.get('min') or 0
                                v.set(max(s['min'], min(s['max'], base + int(round((num - base) / st)) * st)))
                            else:
                                v.set(round(num, 3))
                        return _on_scale
                    sc = ttk.Scale(frame, from_=lo, to=hi, length=210, variable=var, command=make_scale_cb(spec, var))
                    sc.grid(row=idx, column=1, sticky='ew', pady=4, padx=(0, 8))
                    if tip_text:
                        self.tip(sc, tip_text)
                spin = ttk.Spinbox(frame, from_=lo if lo is not None else -100000,
                                   to=hi if hi is not None else 100000,
                                   increment=step, width=8, textvariable=var)
                spin.grid(row=idx, column=2, sticky='w', pady=4)
                if tip_text:
                    self.tip(spin, tip_text)
                vars_by_key[key] = (spec, var)
        frame.columnconfigure(1, weight=1)

        btns = ttk.Frame(frame)
        btns.grid(row=len(schema) + row_offset, column=0, columnspan=3, sticky='ew', pady=(14, 0))

        def reset_defaults():
            for spec, var in vars_by_key.values():
                var.set(spec['default'])

        def save_values():
            raw_vals = {}
            for key, (spec, var) in vars_by_key.items():
                try:
                    raw_vals[key] = var.get()
                except tk.TclError:
                    raw_vals[key] = spec['default']
            validated = mods_lib.effective_mod_settings(folder, raw_vals, game)
            mods_lib.save_mod_settings(self._mods_config(), name, validated)
            self._on_mod_select()
            self.v['task'].set(tr('已保存模组设置：{name}').format(name=info['name']))
            win.destroy()

        ttk.Button(btns, text=tr('恢复默认'), command=reset_defaults).pack(side='left')
        ttk.Button(btns, text=tr('取消'), command=win.destroy).pack(side='right')
        ttk.Button(btns, text=tr('保存'), style='Accent.TButton', command=save_values).pack(side='right', padx=(0, 6))

    def resolve_conflicts_dialog(self):
        if not self.all_conflicts:
            return
        win = tk.Toplevel(self)
        win.title(tr('解决模组冲突'))
        win.transient(self)
        win.grab_set()
        frame = ttk.Frame(win, padding=12)
        frame.grid(sticky='nsew')
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        ttk.Label(frame, text=tr('只需为发生冲突的资源选择哪个模组生效，不用调整整个列表顺序：'),
                  foreground='#555').grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
        choices = {}
        for i, (path, owners) in enumerate(self.all_conflicts, start=1):
            ttk.Label(frame, text=path).grid(row=i, column=0, sticky='w', padx=(0, 12), pady=2)
            cur = mods_lib.resolved_winner(path, owners, self.mod_winners)
            var = tk.StringVar(value=cur)
            box = ttk.Combobox(frame, textvariable=var, values=owners, state='readonly', width=28)
            box.grid(row=i, column=1, sticky='ew', pady=2)
            choices[path] = var
        btns = ttk.Frame(frame)
        btns.grid(row=len(self.all_conflicts) + 1, column=0, columnspan=2, sticky='e', pady=(10, 0))

        def apply_choices():
            for path, var in choices.items():
                self.mod_winners[path.replace('\\', '/').casefold()] = var.get()
            self._persist_mods()
            self.refresh_mods()
            win.destroy()

        ttk.Button(btns, text=tr('取消'), command=win.destroy).pack(side='right')
        ttk.Button(btns, text=tr('保存'), command=apply_choices).pack(side='right', padx=(0, 6))
        frame.columnconfigure(1, weight=1)

    def delete_selected_mod(self):
        name = self._selected_mod_name()
        if not name:
            return
        if not messagebox.askokcancel(self._app_title(), tr('删除模组「{name}」及其目录？此操作无法撤销。').format(name=name)):
            return
        mods_dir = self._mods_dir()
        target = mods_dir / name
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=False)
        archive = mods_dir / f'{name}.zip'
        if archive.is_file():
            archive.unlink()
        self.mod_order = [n for n in self.mod_order if n != name]
        self.mod_disabled.discard(name)
        self._persist_mods()
        mods_lib.save_mod_settings(self._mods_config(), name, {})
        self.refresh_mods()

    def open_mods_dir(self):
        mods_dir = self._mods_dir()
        mods_dir.mkdir(parents=True, exist_ok=True)
        _open_path(mods_dir)
