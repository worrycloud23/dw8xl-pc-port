# SPDX-License-Identifier: GPL-2.0-or-later
"""Display & Quality settings tab mixin for the DW8XL launcher."""
from tkinter import messagebox, ttk

from i18n import tr
from launcher_config import (
    ANISOTROPY,
    ASPECTS,
    CAMERA_DISTANCES,
    DISPLAY_MODES,
    DLSS_MODELS,
    LIGHT_SHADOWS,
    LOW_VRAM_MODES,
    PRESETS,
    QUALITY_PRESETS,
    SHADOW_DETAILS,
    SOLDIER_DETAILS,
    SOLDIER_SHADOWS,
    TEMPORAL_AA,
    TEXTURE_LOD_BIASES,
    output_choices,
)


class DisplayPageMixin:
    """Mixin implementing the Launcher's Display & Quality tab."""

    def apply_quality_preset(self, preset_key):
        for key, label, _tip, values in QUALITY_PRESETS:
            if key != preset_key:
                continue
            maps = {
                'shadow_detail': dict(SHADOW_DETAILS),
                'light_shadows': dict(LIGHT_SHADOWS),
                'low_vram': dict(LOW_VRAM_MODES),
                'texture_lod_bias': dict(TEXTURE_LOD_BIASES),
                'soldier_detail': dict(SOLDIER_DETAILS),
                'soldier_shadow': dict(SOLDIER_SHADOWS),
                'temporal_aa': dict(TEMPORAL_AA),
                'preset': dict(PRESETS),
            }
            for field, val in values.items():
                if field in maps:
                    self.v[field].set(maps[field][val])
                else:
                    self.v[field].set(val)
            self.temporal_aa_shown = self.v['temporal_aa'].get()
            self.update_sharpening()
            self.save()
            self.v['task'].set(tr('已应用画质预设：{name}').format(name=label))
            return

    def page_display(self, page):
        presets_bar = ttk.Frame(page)
        for key, label, tip_text, _values in QUALITY_PRESETS:
            btn = ttk.Button(presets_bar, text=label, command=lambda k=key: self.apply_quality_preset(k))
            btn.pack(side='left', padx=(0, 6))
            self.tip(btn, tip_text)
        self.row(page, 0, tr('一键画质预设'), presets_bar)
        self.row(page, 1, tr('显示模式'), ttk.Combobox(page, textvariable=self.v['display'], state='readonly', width=22,
                                               values=[n for _, n in DISPLAY_MODES]))
        self.row(page, 2, tr('垂直同步'), ttk.Checkbutton(page, variable=self.v['vsync'], text=tr('防止画面撕裂（略增输入延迟）')))
        self.row(page, 3, tr('帧率显示'), ttk.Checkbutton(page, variable=self.v['show_fps'], text=tr('在画面角落显示 FPS')))
        gamma = ttk.Frame(page)
        value = ttk.Label(gamma, width=5)

        def show(_=None):
            value.config(text=f'{self.v["gamma"].get():.2f}')
        ttk.Scale(gamma, from_=0.5, to=2.0, variable=self.v['gamma'], length=240, command=show).pack(side='left')
        value.pack(side='left', padx=6)
        ttk.Button(gamma, text=tr('重置'), width=5, command=lambda: (self.v['gamma'].set(1.0), show())).pack(side='left')
        show()
        self.row(page, 4, tr('亮度（1.00 = 原样）'), gamma)
        self.row(page, 5, tr('各向异性过滤'), ttk.Combobox(page, textvariable=self.v['anisotropy'], state='readonly',
                                                 width=6, values=ANISOTROPY))
        aa = ttk.Frame(page)
        ttk.Label(aa, text=tr('时间抗锯齿')).pack(side='left')
        temporal = ttk.Combobox(aa, textvariable=self.v['temporal_aa'], state='readonly', width=18,
                                values=[n for _, n in TEMPORAL_AA])
        temporal.pack(side='left', padx=(4, 0))
        temporal.bind('<<ComboboxSelected>>', self.temporal_aa_chosen)
        self.temporal_aa_shown = self.v['temporal_aa'].get()
        ttk.Label(aa, text=tr('超分档位')).pack(side='left', padx=(12, 0))
        preset = ttk.Combobox(aa, textvariable=self.v['preset'], state='readonly', width=14,
                              values=[n for _, n in PRESETS])
        preset.pack(side='left', padx=(4, 0))
        self.tip(preset, tr('FSR 3 / DLSS 时 3D 场景先按这个比例缩小渲染，再放大到「渲染分辨率」，界面保持清晰：'
                            '更流畅，画面略软。原生 = 不缩小，只做抗锯齿（DLSS 下即 DLAA）。游戏里也能改。'))
        fxaa = ttk.Checkbutton(aa, variable=self.v['fxaa'], text=tr('FXAA'))
        fxaa.pack(side='left', padx=12)
        self.tip(fxaa, tr('配合 FSR 3 / DLSS 可再平滑光效边缘，略微变软。'))
        self.row(page, 6, tr('抗锯齿'), aa)
        dlss = ttk.Frame(page)
        model = ttk.Combobox(dlss, textvariable=self.v['dlss_preset'], state='readonly', width=32,
                             values=[n for _, n in DLSS_MODELS])
        model.pack(side='left')
        self.dlss_model_boxes.append(model)
        self.tip(model, tr('DLSS 用哪个模型画画面。默认：NVIDIA 按超分档位自动选（原生、超级质量、质量、平衡用 K，'
                           '性能用 M，超高性能用 L）。M 和 L 画质更好，但很吃显卡：2K 下比 K 每帧多约 5 ms'
                           '（RTX 3060 笔记本），中端显卡和笔记本选「性能」档时反而可能比「质量」档更慢，'
                           '这时建议手动选 K。游戏里也能改。'))
        ttk.Label(dlss, textvariable=self.v['dlss_short'], foreground='#666').pack(side='left', padx=8)
        self.row(page, 7, tr('DLSS 模型'), dlss)
        sharpen = ttk.Frame(page)
        rcas = ttk.Checkbutton(sharpen, variable=self.v['rcas'], text=tr('RCAS 锐化'))
        rcas.pack(side='left')
        self.tip(rcas, tr('强度 0–100：数值越大，边缘越锐利，也越容易出现白边。'
                          '选 FSR 3 时不用它：FSR 3 自己锐化（游戏内「FSR sharpness」），画面只锐化一次。'))
        strength = ttk.Scale(sharpen, from_=0, to=100, variable=self.v['rcas_strength'], length=160)
        strength.pack(side='left', padx=6)
        self.rcas_widgets = (rcas, strength)
        self.row(page, 8, tr('锐化'), sharpen)
        frame_gen = ttk.Checkbutton(page, variable=self.v['frame_gen'], text=tr('FSR 3 帧生成（实验性）'))
        self.tip(frame_gen, tr('在两帧之间插入一帧，需要开启时间抗锯齿、120Hz 以上显示器，并使用全屏或无边框全屏。2K/4K 输出下会多占一些显存；显卡已经跑满时，原本的帧率会下降。'))
        self.row(page, 9, tr('帧生成'), frame_gen)
        motion = ttk.Checkbutton(page, variable=self.v['object_motion'], text=tr('人物运动矢量'))
        self.tip(motion, tr('告诉 FSR 3 / DLSS 每个人物怎么移动（减少人群中的闪烁和拖影）；画面异常时可关闭'))
        self.row(page, 10, tr('运动矢量'), motion)
        aspect = ttk.Combobox(page, textvariable=self.v['aspect'], state='readonly', width=27,
                              values=[n for _, n in ASPECTS])
        self.tip(aspect, tr('超宽画面：3D 场景铺满全宽，界面和过场影片保持 16:9 居中；16:9 屏幕上会上下留黑边。'))
        self.row(page, 11, tr('画面比例'), aspect)
        output_res = ttk.Combobox(page, textvariable=self.v['output_res'], state='readonly', width=24,
                                  values=[n for _, n in output_choices(self.aspect_key())])
        self.tip(output_res, tr('3D 场景和界面按这个尺寸绘制（界面素材仍是 1080p 的）；高于原生的尺寸是实验性的，'
                                '对显卡要求高。可选的尺寸随「画面比例」变化。'))
        self.row(page, 12, tr('渲染分辨率'), output_res)

        def aspect_changed(_event=None):
            choices = output_choices(self.aspect_key())
            output_res['values'] = [n for _, n in choices]
            if self.v['output_res'].get() not in output_res['values']:
                self.v['output_res'].set(choices[0][1])
        aspect.bind('<<ComboboxSelected>>', aspect_changed)
        camera = ttk.Combobox(page, textvariable=self.v['camera_distance'], state='readonly',
                              width=8, values=[n for _, n in CAMERA_DISTANCES])
        self.tip(camera, tr('战斗中镜头离人物的远近。'))
        self.row(page, 13, tr('镜头距离'), camera)
        dof = ttk.Frame(page)
        dof_check = ttk.Checkbutton(dof, variable=self.v['depth_of_field'], text=tr('远景 / 近景模糊'))
        dof_check.pack(side='left')
        self.tip(dof_check, tr('全局远景/近景模糊（0–100%，100 为原样，也可在游戏内按 Insert / LT+R3 实时调节）。'
                               '如果想仅关闭战斗景深并保留过场/击破特写景深，请保持勾选并在游戏自身「显示设定」里切换景深（需启用 1.04 更新补丁）。'))
        ttk.Scale(dof, from_=0, to=100, variable=self.v['dof_strength'], length=160).pack(side='left', padx=6)
        self.row(page, 14, tr('景深'), dof)
        shadows = ttk.Combobox(page, textvariable=self.v['shadow_detail'], state='readonly', width=22,
                               values=[n for _, n in SHADOW_DETAILS])
        self.tip(shadows, tr('大规模战斗里，远处士兵和小物件的影子占了不少 CPU 和显卡时间。「中」「低」会同时在太阳阴影和火盆阴影中跳过这些小物体，'
                             '老 CPU / 低端显卡掉帧时可以试试；近处人物的影子不受影响。游戏里也能实时改。'))
        self.row(page, 15, tr('阴影细节'), shadows)
        fire_shadows = ttk.Combobox(page, textvariable=self.v['light_shadows'], state='readonly', width=24,
                                    values=[n for _, n in LIGHT_SHADOWS])
        self.tip(fire_shadows, tr('火盆、灯笼等点光源的阴影。「平滑·省杂兵」去掉人物网点并跳过火盆中的小兵投影，大幅提升室内/火攻关卡帧率；'
                                  '「关（仅保留火光照明）」跳过全部火盆阴影计算，仅保留火焰与火光照明。游戏内菜单也可实时切换。'))
        self.row(page, 16, tr('火光阴影'), fire_shadows)
        soldiers = ttk.Combobox(page, textvariable=self.v['soldier_detail'], state='readonly',
                                width=8, values=[n for _, n in SOLDIER_DETAILS])
        self.tip(soldiers, tr('小兵离镜头多远时还显示完整模型（带护甲和头盔）；更远的换成游戏自带的简化模型。'
                              '调大后人多的战斗更吃 CPU 和显卡。'))
        self.row(page, 17, tr('士兵细节距离'), soldiers)
        soldier_shadows = ttk.Combobox(page, textvariable=self.v['soldier_shadow'], state='readonly',
                                       width=8, values=[n for _, n in SOLDIER_SHADOWS])
        self.tip(soldier_shadows, tr('小兵离镜头多远时还有影子。再远就超出游戏阴影贴图的范围了，所以最多 150%。'))
        self.row(page, 18, tr('士兵影子距离'), soldier_shadows)
        vram_row = ttk.Frame(page)
        low_vram_box = ttk.Combobox(vram_row, textvariable=self.v['low_vram'], state='readonly',
                                    width=24, values=[n for _, n in LOW_VRAM_MODES])
        low_vram_box.pack(side='left')
        self.tip(low_vram_box, tr('面向 4GB 显存显卡：更积极回收闲置贴图、启动时将流缓冲精简为 64 MB，并在贴图 LOD 为默认时轻度上调 3D 场景 LOD（+0.5），防止爆显存与卡顿。'))
        ttk.Label(vram_row, text=tr('贴图 LOD')).pack(side='left', padx=(12, 4))
        lod_box = ttk.Combobox(vram_row, textvariable=self.v['texture_lod_bias'], state='readonly',
                               width=20, values=[n for _, n in TEXTURE_LOD_BIASES])
        lod_box.pack(side='left')
        self.tip(lod_box, tr('仅调整 3D 场景贴图的多级渐远等级以降低显存与带宽占用，不影响界面、文字和阴影。'))
        self.row(page, 19, tr('低显存模式'), vram_row)
        self.note(page, 20, tr('以上设置都在下次启动游戏时生效；把鼠标停在选项上会显示详细说明。'))
        self.note(page, 21, tr('游戏中 Alt+Enter 切换窗口 / 无边框全屏；Insert 或手柄 LT + 按下右摇杆打开设置菜单（可退出游戏）；'
                              'Alt+F4 直接退出。'))

    def temporal_aa_chosen(self, _event=None):
        title = self._launcher_paths()['title']
        dlss = dict(TEMPORAL_AA)['dlss']
        if self.v['temporal_aa'].get() == dlss and not self.dlss_installed():
            self.v['temporal_aa'].set(self.temporal_aa_shown if self.temporal_aa_shown != dlss
                                      else dict(TEMPORAL_AA)['fsr3'])
            if messagebox.askyesno(title, tr('DLSS 还没有安装，暂时不能选。\n\n'
                                             '在「编译运行时」页点「下载并安装 DLSS」即可安装（需要 NVIDIA RTX 显卡）。'
                                             '现在去安装吗？')):
                self.tabs.select(self.build_tab)
        self.temporal_aa_shown = self.v['temporal_aa'].get()
        self.update_sharpening()

    def update_sharpening(self):
        fsr3 = self.v['temporal_aa'].get() == dict(TEMPORAL_AA)['fsr3']
        for widget in self.rcas_widgets:
            widget.state(['disabled'] if fsr3 else ['!disabled'])
