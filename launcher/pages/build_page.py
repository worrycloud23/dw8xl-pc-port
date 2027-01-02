# SPDX-License-Identifier: GPL-2.0-or-later
"""Build runtime & DLSS setup tab mixin for the DW8XL launcher."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk

import dlss_setup
from i18n import tr
from launcher_config import DLSS_MODELS, MIRRORS, TEMPORAL_AA
from widgets import mono_font


class BuildPageMixin:
    """Mixin implementing the Launcher's Build Runtime & DLSS tab."""

    def page_build(self, page):
        windows = self._launcher_paths()['windows']
        ttk.Label(page, textvariable=self.v['status'], justify='left').grid(row=0, column=0, columnspan=3, sticky='w')
        buttons = ttk.Frame(page)
        buttons.grid(row=1, column=0, columnspan=3, sticky='w', pady=6)
        self.build_button = ttk.Button(buttons, text=tr('编译并安装运行时'), command=self.build_runtime)
        self.build_button.pack(side='left')
        if windows:
            ttk.Button(buttons, text=tr('删除工具链（释放空间）'), command=self.remove_toolchain).pack(side='left', padx=6)
        clear_cache_btn = ttk.Button(buttons, text=tr('清理编译缓存'), command=self.clear_build_cache)
        clear_cache_btn.pack(side='left', padx=(0 if windows else 6, 6))
        self.tip(clear_cache_btn, tr('只删除 UserData\\build 中的旧编译产物与源码缓存，保留已下载的工具链；怀疑编译异常或需要完全重编时使用。'))
        if windows:
            ttk.Label(buttons, text=tr('下载源')).pack(side='left', padx=(12, 4))
            ttk.Combobox(buttons, textvariable=self.v['mirror'], state='readonly', width=21,
                         values=[n for _, n in MIRRORS]).pack(side='left')
        self.build_bar = ttk.Progressbar(page, length=600, mode='indeterminate')
        self.build_bar.grid(row=2, column=0, columnspan=3, sticky='ew')
        self.build_log = scrolledtext.ScrolledText(
            page, width=86, height=14, font=mono_font(9), state='disabled',
            background=self.palette['log_bg'], foreground=self.palette['log_fg'],
            insertbackground=self.palette['log_fg'], relief='flat', borderwidth=1, padx=6, pady=4)
        self.build_log.grid(row=3, column=0, columnspan=3, sticky='ew', pady=(6, 0))
        if windows:
            dlss = ttk.LabelFrame(page, text=tr('DLSS（NVIDIA RTX 显卡）'), padding=8)
            dlss.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(14, 0))
            ttk.Label(dlss, textvariable=self.v['dlss_status']).grid(row=0, column=0, columnspan=2, sticky='w')
            buttons = ttk.Frame(dlss)
            buttons.grid(row=1, column=0, columnspan=2, sticky='w', pady=6)
            self.dlss_button = ttk.Button(buttons, text=tr('下载并安装 DLSS'), command=self.setup_dlss)
            self.dlss_button.pack(side='left')
            remove = ttk.Button(buttons, text=tr('删除 DLSS 编译工具（释放约 1.7 GB）'), command=self.remove_dlss_downloads)
            remove.pack(side='left', padx=6)
            self.tip(remove, tr('安装 DLSS 时下载的 NVIDIA SDK 和微软编译器只在安装时用到。'
                                '删除后 DLSS 照常能用，只是以后重新安装 DLSS 时要再下载。'))
            ttk.Label(buttons, text=tr('GitHub 下载源')).pack(side='left', padx=(12, 4))
            ttk.Combobox(buttons, textvariable=self.v['dlss_mirror'], state='readonly', width=18,
                         values=[n for _, n in dlss_setup.MIRROR_NAMES]).pack(side='left')
            choice = ttk.Frame(dlss)
            choice.grid(row=2, column=0, columnspan=2, sticky='w')
            ttk.Label(choice, text=tr('DLSS 模型')).pack(side='left', padx=(0, 8))
            model = ttk.Combobox(choice, textvariable=self.v['dlss_preset'], state='readonly', width=32,
                                 values=[n for _, n in DLSS_MODELS])
            model.pack(side='left')
            self.tip(model, tr('DLSS 用哪个模型画画面。默认：NVIDIA 按超分档位自动选（原生、超级质量、质量、平衡用 K，'
                               '性能用 M，超高性能用 L）。M 和 L 画质更好，但很吃显卡：2K 下比 K 每帧多约 5 ms'
                               '（RTX 3060 笔记本），中端显卡和笔记本选「性能」档时反而可能比「质量」档更慢，'
                               '这时建议手动选 K。游戏里也能改。'))
            self.dlss_model_boxes.append(model)
            explain = ttk.Label(dlss, foreground='#666', justify='left', wraplength=600, text=tr(
                'NVIDIA 的许可不允许下载包附带 DLSS，所以要在你的电脑上安装：「下载并安装 DLSS」从 NVIDIA 的 GitHub '
                '下载 DLSS SDK（约 63 MB，逐个校验，用加速镜像也安全），从微软下载编译器（不安装到系统），'
                '编译后装进 Runtime\\bin。装好后在「时间抗锯齿」里选 DLSS，模型在这里或「显示与画质」页选。'
                '以后重新编译运行时会自动带上 DLSS。'))
            explain.grid(row=3, column=0, columnspan=2, sticky='w', pady=(6, 0))
            self.wrap_labels.append(explain)
            self.note(page, 4, tr('首次编译会自动下载便携版 MSYS2 编译工具链（约 1.5 GB，放在 UserData\\toolchain，'
                                  '不会安装到系统），然后用随附的源代码编译 dw8xl-runtime.exe 并安装到 Runtime\\bin。'
                                  '后续更新只编译有改动的文件（增量编译），会快很多。'
                                  '在中国大陆下载很慢时，可把「下载源」改为清华或中科大镜像。'))
        else:
            self.note(page, 4, tr('Linux / SteamOS 下直接调用系统编译工具链（cmake、ninja、pkg-config、gcc/clang、vulkan、sdl3、ffmpeg、zlib 等，详见 docs/LINUX.md）执行 bash build.sh 编译 dw8xl-runtime，并安装到 Runtime/bin 与 Runtime/bin/gpu。FSR 3 可原生使用；DLSS 仅支持 Windows。'))

    def source_dir(self):
        paths = self._launcher_paths()
        if paths['source_zip'].is_file():
            return paths['build_dir']
        if (paths['runtime_dir'] / 'build.sh').is_file():
            return paths['runtime_dir']
        return None

    def set_build_progress(self, done, total):
        def apply():
            self.build_bar.stop()
            self.build_bar.config(mode='determinate', maximum=max(1, total), value=done)
        self.after(0, apply)

    def refresh_build_status(self):
        import toolchain
        paths = self._launcher_paths()
        windows = paths['windows']
        runtime, toolchain_dir, build_dir, source_zip = (
            paths['runtime_dir'], paths['toolchain'], paths['build_dir'], paths['source_zip']
        )
        exe = paths['find_runtime_exe']()
        tc = toolchain.Toolchain(toolchain_dir)
        src_hash = toolchain.source_zip_hash(source_zip) if source_zip.is_file() else ''
        built_hash = toolchain.runtime_source_hash(runtime)
        has_cache = toolchain.has_incremental_cache(build_dir)
        if exe and src_hash and built_hash == src_hash:
            runtime_text = tr('运行时：{}（与当前源代码一致，无需重新编译）').format(exe)
        elif exe and src_hash and has_cache:
            runtime_text = tr('运行时：{}（源代码已更新，可增量编译）').format(exe)
        elif exe:
            runtime_text = tr('运行时：{}').format(exe)
        else:
            runtime_text = tr('运行时：未安装')
        source = source_zip if source_zip.is_file() else (runtime if self.source_dir() else tr('未找到'))
        if windows:
            tc_text = tr('工具链：{}').format(tr('已就绪 {}').format(toolchain_dir) if tc.ready() else tr('未下载（编译时自动下载）'))
        else:
            tools = ('cmake', 'ninja', 'pkg-config', 'c++')
            missing = [t for t in tools if not shutil.which(t)]
            tc_text = tr('工具链：已就绪（{}）').format(', '.join(tools)) if not missing \
                else tr('工具链：缺少 {}（见 docs/LINUX.md）').format(', '.join(missing))
        lines = [runtime_text, tc_text, tr('源代码：{}').format(source)]
        self.v['status'].set('\n'.join(lines))
        self.refresh_dlss_status()
        self.refresh_update_banner()

    def build_runtime(self):
        import runtime_install
        import toolchain
        paths = self._launcher_paths()
        title, windows = paths['title'], paths['windows']
        data_dir, runtime, toolchain_dir, build_dir, source_zip, build_log = (
            paths['data'], paths['runtime_dir'], paths['toolchain'],
            paths['build_dir'], paths['source_zip'], paths['build_log'],
        )
        source = self.source_dir()
        if not source:
            messagebox.showerror(title, tr('找不到源代码（Source\\dw8xl-source.zip）。'))
            return
        exe = paths['find_runtime_exe']()
        tc = toolchain.Toolchain(toolchain_dir, self.cfg['mirror']) if windows else None
        src_hash = toolchain.source_zip_hash(source_zip) if source_zip.is_file() else ''
        built_hash = toolchain.runtime_source_hash(runtime)
        has_cache = toolchain.has_incremental_cache(build_dir)
        if not windows:
            missing = [t for t in ('cmake', 'ninja', 'pkg-config', 'c++') if not shutil.which(t)]
            if missing:
                messagebox.showerror(title, tr('找不到系统编译工具：{tools}。请参考 docs/LINUX.md 安装依赖后重试。').format(
                    tools=', '.join(missing)))
                return
            if exe and src_hash and built_hash == src_hash:
                prompt = tr('当前已安装的运行时与源代码一致，通常无需重新编译。仍要重新检查并编译？')
            else:
                prompt = tr('将使用系统编译工具（bash build.sh）从源代码编译运行时。首次约需 5–15 分钟，之后更新仅需增量编译。继续？')
        elif exe and src_hash and built_hash == src_hash:
            prompt = tr('当前已安装的运行时与源代码一致，通常无需重新编译。仍要重新检查并编译？')
        elif tc.ready() and has_cache:
            prompt = tr('将增量编译运行时（仅编译有改动的文件，通常只需几十秒至几分钟）。继续？')
        else:
            prompt = tr('将下载编译工具链（首次约 1.5 GB）并从源代码编译运行时，'
                        '首次约需 5–15 分钟，之后更新仅需增量编译。继续？')
        if not messagebox.askokcancel(title, prompt):
            return
        self.save()
        self.build_bar.config(mode='indeterminate', value=0)
        self.build_bar.start(12)
        self.build_button.config(state='disabled')
        self.build_tail.clear()
        try:
            self.build_file = open(build_log, 'w', encoding='utf-8', errors='replace')
        except OSError:
            self.build_file = None
        place = str(data_dir.resolve())

        def work():
            self.log_build(f'DW8XL Port build, data folder {place}')
            if windows:
                if not tc.ready():
                    tc.install(self.log_build, self.set_task)
                else:
                    tc.set_mirror(self.log_build)
                    tc.ensure_packages(self.log_build, self.set_task)
                if source == build_dir:
                    self.set_task(tr('解压源代码 …'))
                    toolchain.unpack_source(source_zip, build_dir, self.log_build)
                exe_out = toolchain.build(tc, source, self.log_build, self.set_task,
                                          on_percent=self.set_build_progress)
                self.set_task(tr('安装运行时 …'))
                count, packages, _ = runtime_install.install_runtime(exe_out, runtime, tc.clang_bin)
                if src_hash:
                    toolchain.write_runtime_source_hash(runtime, src_hash)
                self.log_build(f'Installed {runtime / "bin" / "dw8xl-runtime.exe"} with {count} DLLs '
                               f'({packages} MSYS2 packages, licenses in Runtime\\licenses)')
                if dlss_setup.Setup(data_dir).install(runtime / 'bin', runtime / 'licenses'):
                    self.log_build(f'DLSS: {", ".join(dlss_setup.DLLS)} from {data_dir / "dlss"}')
            else:
                if source == build_dir:
                    self.set_task(tr('解压源代码 …'))
                    toolchain.unpack_source(source_zip, build_dir, self.log_build)
                build_env = {**os.environ, 'SANCTUARY_BUILD_PROGRESS': '1'}
                prog_re = re.compile(r'^\[(\d+)/(\d+)\]')
                proc = subprocess.Popen(['bash', 'build.sh'], cwd=str(source), env=build_env,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding='utf-8', errors='replace')
                for line in proc.stdout:
                    text = line.rstrip('\r\n')
                    self.log_build(text)
                    match = prog_re.match(text)
                    if match:
                        self.set_build_progress(int(match.group(1)), int(match.group(2)))
                if proc.wait() != 0:
                    raise RuntimeError(f'bash build.sh exited with {proc.returncode}')
                self.set_task(tr('安装运行时 …'))
                bin_dir = runtime / 'bin'
                gpu_dir = bin_dir / 'gpu'
                bin_dir.mkdir(parents=True, exist_ok=True)
                gpu_dir.mkdir(parents=True, exist_ok=True)
                built_exe = source / 'out' / 'dw8xl-runtime'
                built_caps = source / 'out' / 'dw8xl-gpu-caps'
                built_so = source / 'out' / 'gpu' / 'libsanctuarygpu.so'
                for needed in (built_exe, built_so):
                    if not needed.is_file():
                        raise RuntimeError(tr('未找到 编译产物 {path}').format(path=needed))
                shutil.copy2(built_exe, bin_dir / 'dw8xl-runtime')
                (bin_dir / 'dw8xl-runtime').chmod(0o755)
                if built_caps.is_file():
                    shutil.copy2(built_caps, bin_dir / 'dw8xl-gpu-caps')
                    (bin_dir / 'dw8xl-gpu-caps').chmod(0o755)
                shutil.copy2(built_so, gpu_dir / 'libsanctuarygpu.so')
                if src_hash:
                    toolchain.write_runtime_source_hash(runtime, src_hash)
                self.log_build(f'Installed {bin_dir / "dw8xl-runtime"} and {gpu_dir / "libsanctuarygpu.so"}')

        def done(error):
            self.build_bar.stop()
            self.build_bar.config(mode='indeterminate', value=0)
            self.build_button.config(state='normal')
            self.refresh_build_status()
            if self.build_file:
                self.build_file.close()
                self.build_file = None
            if error:
                self.set_task(tr('编译失败，见下方日志'))
                tail = '\n'.join(line[:160] for line in self.build_tail)
                hint = (tr('\n\n提示：文件夹路径含有空格或非英文字符，编译工具可能无法处理，'
                           r'请把整个文件夹移到例如 D:\Games\DW8XL 后重试。')) if (' ' in place or not place.isascii()) else ''
                messagebox.showerror(title, tr('编译失败：{error}\n\n最后的输出：\n{tail}{hint}\n\n'
                                               '完整日志：{log}\n反馈问题时请附上这个文件。').format(
                    error=error, tail=tail, hint=hint, log=build_log))
            else:
                self.set_task(tr('运行时已编译并安装'))
                messagebox.showinfo(title, tr('运行时已编译并安装。'))
        self.run_task(work, done)

    def clear_build_cache(self):
        paths = self._launcher_paths()
        title, runtime, build_dir = paths['title'], paths['runtime_dir'], paths['build_dir']
        if self.busy:
            messagebox.showinfo(title, tr('另一个任务正在进行。'))
            return
        stamp = runtime / 'bin' / '.source-hash'
        if not build_dir.parent.exists() and not stamp.exists():
            messagebox.showinfo(title, tr('没有可清理的编译缓存。'))
            return
        if messagebox.askokcancel(title, tr('清理旧编译缓存 {build}？\n\n'
                                            '已下载的编译工具链会保留，下次点击「编译并安装运行时」将从头干净编译。').format(
                build=build_dir.parent)):
            shutil.rmtree(build_dir.parent, ignore_errors=True)
            stamp.unlink(missing_ok=True)
            self.refresh_build_status()
            self.v['task'].set(tr('编译缓存已清理'))

    def remove_toolchain(self):
        paths = self._launcher_paths()
        title, runtime, toolchain_dir, build_dir = (
            paths['title'], paths['runtime_dir'], paths['toolchain'], paths['build_dir']
        )
        if not toolchain_dir.parent.exists():
            messagebox.showinfo(title, tr('没有已下载的工具链。'))
            return
        if messagebox.askokcancel(title, tr('删除工具链 {toolchain} 和编译临时目录 {build}？\n\n'
                                            '已安装的运行时（{runtime}）不受影响，游戏照常可以启动；'
                                            '只是以后重新编译时需要再下载工具链。').format(
                toolchain=toolchain_dir.parent, build=build_dir.parent, runtime=runtime / 'bin')):
            shutil.rmtree(toolchain_dir.parent, ignore_errors=True)
            shutil.rmtree(build_dir.parent, ignore_errors=True)
            self.refresh_build_status()

    def dlss_source(self):
        paths = self._launcher_paths()
        if paths['source_zip'].is_file():
            return paths['source_zip']
        if (paths['runtime_dir'] / 'gpu' / 'dlss_bridge').is_dir():
            return paths['runtime_dir']
        return None

    @staticmethod
    def dlss_installed():
        host = sys.modules.get('dw8xl_launcher') or sys.modules.get('__main__')
        runtime = getattr(host, 'RUNTIME', Path(__file__).resolve().parents[2])
        return all((runtime / 'bin' / name).is_file() for name in dlss_setup.DLLS)

    def refresh_dlss_status(self):
        data_dir = self._launcher_paths()['data']
        setup = dlss_setup.Setup(data_dir)
        installed = self.dlss_installed()
        if not installed and self.v['temporal_aa'].get() == dict(TEMPORAL_AA)['dlss']:
            self.v['temporal_aa'].set(dict(TEMPORAL_AA)['fsr3'])
            self.temporal_aa_shown = self.v['temporal_aa'].get()
        for box in self.dlss_model_boxes:
            box.config(state='readonly' if installed else 'disabled')
        self.update_sharpening()
        if installed:
            text = tr('状态：已安装（DLSS {version}）').format(version=dlss_setup.SDK_TAG)
        elif setup.ready():
            text = tr('状态：已编译好，编译运行时后自动装上')
        else:
            text = tr('状态：未安装，点下面的「下载并安装 DLSS」')
        self.v['dlss_status'].set(text)
        self.v['dlss_short'].set(tr('已安装') if installed else tr('未安装（见「编译运行时」页）'))

    def setup_dlss(self):
        paths = self._launcher_paths()
        title, data_dir, runtime = paths['title'], paths['data'], paths['runtime_dir']
        source = self.dlss_source()
        if not source:
            messagebox.showerror(title, tr('找不到源代码（Source\\dw8xl-source.zip）。'))
            return
        if not messagebox.askyesno(title, tr(
                '将在你的电脑上下载并编译 DLSS 所需的文件：\n\n'
                '1. NVIDIA DLSS SDK {version}（约 63 MB），来自 NVIDIA 的 GitHub 仓库。\n'
                '   使用即表示同意 NVIDIA DLSS SDK 许可：\n   {nvidia}\n'
                '2. 便携版 MSVC 编译器和 Windows SDK，来自微软服务器，不安装到系统（解压后约 1.6 GB，配置好后可删除）。\n'
                '   使用即表示同意 Visual Studio 生成工具许可：\n   {msvc}\n\n'
                'DLSS 文件只供你自己使用，请不要再分发。同意并继续？').format(
                    version=dlss_setup.SDK_TAG, nvidia=dlss_setup.NVIDIA_LICENSE_URL,
                    msvc=dlss_setup.MSVC_LICENSE_URL)):
            return
        self.save()
        setup = dlss_setup.Setup(data_dir, self.cfg['dlss_mirror'])
        self.build_bar.start(12)
        self.dlss_button.config(state='disabled')
        self.build_tail.clear()

        def work():
            self.log_build(f'DLSS setup, data folder {data_dir.resolve()}')
            setup.run(source, self.log_build, self.set_task)
            if (runtime / 'bin').is_dir():
                setup.install(runtime / 'bin', runtime / 'licenses')
                self.log_build(f'Installed {", ".join(dlss_setup.DLLS)} into {runtime / "bin"}')

        def done(error):
            self.build_bar.stop()
            self.dlss_button.config(state='normal')
            self.refresh_dlss_status()
            if error:
                self.set_task(tr('DLSS 安装失败，见下方日志'))
                tail = '\n'.join(line[:160] for line in self.build_tail)
                messagebox.showerror(title, tr('DLSS 安装失败：{error}\n\n最后的输出：\n{tail}\n\n'
                                               '下载失败时可以换一个「GitHub 下载源」再试。').format(error=error, tail=tail))
            else:
                self.set_task(tr('DLSS 安装完成'))
                messagebox.showinfo(title, tr('DLSS 已安装。在「显示与画质」页的「时间抗锯齿」里选 DLSS 即可使用'
                                              '（需要 NVIDIA RTX 显卡）。'))
        self.run_task(work, done)

    def remove_dlss_downloads(self):
        paths = self._launcher_paths()
        title, data_dir = paths['title'], paths['data']
        setup = dlss_setup.Setup(data_dir)
        if not setup.root.exists():
            messagebox.showinfo(title, tr('没有可删除的 DLSS 编译工具。'))
            return
        if messagebox.askokcancel(title, tr('删除 {folder} 里为安装 DLSS 下载的 NVIDIA SDK 和微软编译器（约 1.7 GB）？\n\n'
                                            '已安装的 DLSS 不受影响，游戏照常可以用 DLSS；'
                                            '只是以后重新安装 DLSS 时需要再下载。').format(folder=setup.root)):
            setup.remove_downloads()
