#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reusable Tkinter / ttk widgets and DPI/font helpers for the DW8XL launcher."""
import os
import sys
import tkinter as tk

WINDOWS = sys.platform == 'win32'


def enable_dpi_awareness():
    """Enables Per-Monitor High-DPI awareness on Windows so fonts and widgets stay sharp."""
    if os.name != 'nt':
        return
    try:
        import ctypes
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def symbol_font(root):
    """A font that draws ✕ ○ □ △ at the body size (Windows: Segoe UI Symbol); '' for the default."""
    import tkinter.font as tkfont
    try:
        families = set(tkfont.families(root))
        size = tkfont.nametofont('TkDefaultFont').actual('size')
    except tk.TclError:
        return ''
    for name in ('Segoe UI Symbol', 'Segoe UI', 'Arial Unicode MS', 'DejaVu Sans'):
        if name in families:
            return (name, size)
    return ''


def mono_font(size=9):
    return ('Consolas', size) if WINDOWS else ('DejaVu Sans Mono', size)


class FlowRow:
    """A row of controls packed side by side that moves its later controls onto further lines when
    the page is narrower than the row (large display scale, long English labels), instead of
    running past the window's right edge."""

    def __init__(self, frame):
        self.frame = frame
        self.items = []
        for child in frame.winfo_children():
            info = child.pack_info()
            padx = info.get('padx', 0)
            padx = tuple(int(str(v)) for v in padx) if isinstance(padx, (tuple, list)) else (int(str(padx)),) * 2
            self.items.append((child, padx))
            child.pack_forget()
        self.layout = None
        self.place(10 ** 6)

    @staticmethod
    def suitable(frame):
        children = frame.winfo_children()
        if len(children) < 2:
            return False
        try:
            return all(c.winfo_manager() == 'pack' and c.pack_info().get('side') == 'left' for c in children)
        except tk.TclError:
            return False

    def place(self, width):
        lines, x, line = [], 0, []
        for child, padx in self.items:
            need = child.winfo_reqwidth() + padx[0] + padx[1]
            if line and x + need > width:
                lines.append(line)
                line, x = [], 0
            line.append((child, padx))
            x += need
        if line:
            lines.append(line)
        layout = [len(line) for line in lines]
        if layout == self.layout:
            return
        self.layout = layout
        for r, line in enumerate(lines):
            for c, (child, padx) in enumerate(line):
                child.grid(row=r, column=c, sticky='w', padx=(0 if c == 0 else padx[0], padx[1]),
                           pady=(0 if r == 0 else 3, 0))

    def reflow(self):
        try:
            top = self.frame.winfo_toplevel()
            width = top.winfo_rootx() + top.winfo_width() - self.frame.winfo_rootx() - 40
        except tk.TclError:
            return
        if width > 50:
            self.place(width)


class Tooltip:
    """A hover hint: <Enter> shows a borderless Toplevel under the widget, <Leave> hides it."""

    def __init__(self, widget, text, wraplength=420):
        self.widget = widget
        self.text = text
        self.wraplength = wraplength
        self.tip = None
        widget.bind('<Enter>', self.show, add='+')
        widget.bind('<Leave>', self.hide, add='+')
        widget.bind('<ButtonPress>', self.hide, add='+')
        widget.bind('<Destroy>', self.hide, add='+')

    def show(self, _event=None):
        if self.tip or not self.text:
            return
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        try:
            self.tip.attributes('-topmost', True)
        except tk.TclError:
            pass
        tk.Label(self.tip, text=self.text, justify='left', background='#1f2937', foreground='#f9fafb',
                 relief='flat', borderwidth=0, wraplength=self.wraplength, padx=8, pady=5).pack()
        self.tip.update_idletasks()
        tip_w = self.tip.winfo_reqwidth()
        tip_h = self.tip.winfo_reqheight()
        screen_w = self.widget.winfo_screenwidth()
        screen_h = self.widget.winfo_screenheight()
        x = max(4, min(self.widget.winfo_rootx() + 16, screen_w - tip_w - 8))
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        if y + tip_h > screen_h - 8:
            y = max(4, self.widget.winfo_rooty() - tip_h - 4)
        self.tip.geometry(f'+{x}+{y}')

    def hide(self, _event=None):
        if self.tip:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None
