# SPDX-License-Identifier: GPL-2.0-or-later
"""Advanced / Diagnostics / Save tools tab mixin for the DW8XL launcher."""
import os
import shutil
import subprocess
from tkinter import filedialog, messagebox, ttk

import diagnostics
from i18n import tr
from launcher_config import game_info, open_path


class AdvancedPageMixin:
    """Mixin implementing the Launcher's Advanced & Diagnostics tab."""

    def page_advanced(self, page):
        paths = self._launcher_paths()
        windows, app_dir, runtime, data_dir, title = (
            paths['windows'], paths['app'], paths['runtime_dir'], paths['data'], paths['title']
        )
        perf = ttk.Checkbutton(page, variable=self.v['perf_stats'], text=tr('每 10 秒写入日志'))
        self.tip(perf, tr('每 10 秒把帧率、帧时间和 GPU 耗时写入日志'))
        self.row(page, 0, tr('性能统计'), perf)
        diag = ttk.Checkbutton(page, variable=self.v['diagnostics'], text=tr('F11 抓帧（很慢）'))
        self.tip(diag, tr(r'F11 抓帧到 UserData\user\captures，并转储渲染目标（很慢）'))
        self.row(page, 1, tr('诊断模式'), diag)
        shared = ttk.Checkbutton(page, variable=self.v['shared_memory'], text=tr('CPU 与 GPU 共用（实验性）'))
        self.tip(shared, tr('CPU 与 GPU 共用特效粒子内存（实验性；解决火计等特效掉帧，画面异常时可关闭）'))
        self.row(page, 2, tr('共享内存'), shared)
        crash = ttk.Checkbutton(page, variable=self.v['gpu_checkpoints'], text=tr('记录显卡崩溃位置'))
        self.tip(crash, tr('显卡驱动出错（device lost）时，在日志里写明显卡当时在画什么；会降低一点帧率，只在排查崩溃时打开'))
        self.row(page, 3, tr('显卡崩溃定位'), crash)
        row = 4
        if not windows:
            gm = ttk.Checkbutton(page, variable=self.v['gamemode'], text=tr('通过 gamemoderun 启动游戏（需系统安装 GameMode）'))
            self.row(page, row, 'GameMode', gm)
            row += 1
            mh = ttk.Checkbutton(page, variable=self.v['mangohud'], text=tr('启用 MangoHud 性能叠层（MANGOHUD=1）'))
            self.row(page, row, 'MangoHud', mh)
            row += 1
        package = ttk.Button(page, text=tr('导出诊断包…'), command=self.export_diagnostics)
        self.tip(package, tr('反馈问题时用：把日志、设置和电脑配置打包成一个 zip，拖进 GitHub 的评论框即可。'
                             '用户名和文件夹路径会隐去，不含游戏文件和存档。'))
        self.row(page, row, tr('反馈问题'), package)
        links = ttk.Frame(page)
        links.grid(row=row + 1, column=0, columnspan=2, sticky='w', pady=(10, 0))
        ttk.Button(links, text=tr('打开数据文件夹'), command=lambda: open_path(data_dir)).pack(side='left')
        ttk.Button(links, text=tr('清除着色器缓存'), command=self.clear_shader_cache).pack(side='left', padx=6)
        ttk.Button(links, text=tr('导入 shadPS4 存档…'), command=self.import_shadps4_saves).pack(side='left')
        files = ttk.Frame(page)
        files.grid(row=row + 2, column=0, columnspan=2, sticky='w', pady=(6, 0))
        for name in ('LICENSE', 'NOTICE.md', 'THIRD_PARTY_NOTICES.md'):
            path = next((p for p in (app_dir / name, runtime / name) if p.is_file()), None)
            if path:
                ttk.Button(files, text=name, command=lambda p=path: open_path(p)).pack(side='left', padx=2)
        self.note(page, row + 3, tr('{title} {version}：非官方的 PS4 版《真三国无双7 猛将传》PC 运行时，GNU GPL v2。'
                              '不包含任何游戏文件。基于 SanctuaryPort 与 shadPS4（见 NOTICE.md）。').format(
            title=title, version=self.app_version))

    def export_diagnostics(self):
        paths = self._launcher_paths()
        title, app_dir, data_dir = paths['title'], paths['app'], paths['data']
        self.save()
        made = []

        def done(error):
            if error:
                messagebox.showerror(title, tr('诊断包没有做成：{error}').format(error=error))
                return
            if os.name == 'nt':
                subprocess.Popen(f'explorer /select,"{made[0]}"')
            else:
                open_path(made[0].parent)
            messagebox.showinfo(title, tr('诊断包已保存：\n{path}\n\n把这个 zip 拖进 GitHub 的评论框即可。用户名和文件夹路径已隐去；'
                                          '发送前可以打开看看里面的内容。').format(path=made[0]))
        self.run_task(lambda: made.append(diagnostics.create(app_dir, data_dir, self.cfg, paths['find_runtime_exe']())), done)

    def open_saves(self):
        folder = self._launcher_paths()['data'] / 'user' / 'savedata'
        folder.mkdir(parents=True, exist_ok=True)
        open_path(folder)

    def open_log(self):
        paths = self._launcher_paths()
        log_path = paths['log']
        if log_path.is_file():
            open_path(log_path)
        else:
            messagebox.showinfo(paths['title'], tr('还没有日志。'))

    def import_shadps4_saves(self):
        import save_backup
        paths = self._launcher_paths()
        title, data_dir = paths['title'], paths['data']
        source = filedialog.askdirectory(
            title=tr(r'选择 shadPS4 的存档文件夹（…\savedata\1\CUSA00159，或其中的 SAVEDATA00）'))
        if not source:
            return
        saves = save_backup.shadps4_saves(source)
        if not saves:
            messagebox.showerror(title, tr('这个文件夹里没有找到存档。\n\n'
                                           r'请选 shadPS4 的 user\savedata\1\CUSA00159 文件夹，'
                                           '或其中的存档文件夹（里面有 APP.BIN）。'))
            return
        try:
            title_id = game_info(self.cfg['game_dir'])[0] if self.cfg['game_dir'] else 'CUSA00159'
        except Exception:  # noqa: BLE001
            title_id = 'CUSA00159'
        savedata = data_dir / 'user' / 'savedata'
        profiles = sorted(p.name for p in savedata.iterdir() if p.is_dir()) if savedata.is_dir() else []
        profile = '1' if '1' in profiles or not profiles else profiles[0]
        target = savedata / profile / title_id
        names = tr('、').join(p.name for p in saves)
        same = tr('、').join(p.name for p in saves if (target / p.name).exists())
        warning = tr('\n\n这些存档会被替换：{same}（替换前会自动备份到 UserData\\user\\savedata_backups）。').format(
            same=same) if same else ''
        if not messagebox.askokcancel(title, tr('把 shadPS4 存档 {names} 导入 {title_id}？{warning}').format(
                names=names, title_id=title_id, warning=warning)):
            return
        try:
            imported, backup = save_backup.import_shadps4(data_dir / 'user', source, title_id, profile)
        except Exception as error:  # noqa: BLE001
            messagebox.showerror(title, tr('导入失败：{error}').format(error=error))
            return
        note = tr('\n原有存档已备份到 {backup}').format(backup=backup) if backup else ''
        messagebox.showinfo(title, tr('已导入：') + tr('、').join(imported) + note)
        self.v['task'].set(tr('shadPS4 存档已导入'))

    def clear_shader_cache(self):
        paths = self._launcher_paths()
        cache = paths['data'] / 'user' / 'cache'
        if cache.exists() and messagebox.askokcancel(paths['title'], tr('清除着色器缓存？下次进入游戏会重新编译着色器（短暂卡顿）。')):
            shutil.rmtree(cache, ignore_errors=True)
            self.v['task'].set(tr('着色器缓存已清除'))
