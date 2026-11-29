"""Плагин цветных колец состояний для токенов.

Каждый эффект рисуется отдельной заполненной кольцевой дорожкой. Шаблоны
эффектов хранятся в state.plugins и поэтому сохраняются вместе с кампанией.
Счётчики раундов — только заметки и не связаны с трекером боя.
"""
from __future__ import annotations

import math
import os
import tkinter as tk
from tkinter import ttk, colorchooser, messagebox

from PIL import Image, ImageDraw, ImageFont, ImageColor, ImageTk

COL_BG = "#1b1e26"
COL_PANEL = "#232833"
COL_FIELD = "#2a3040"
COL_TEXT = "#e6e8ef"
COL_MUTED = "#9aa3b5"
COL_ACCENT = "#5b8def"
COL_BORDER = "#3a4155"
MAX_EFFECTS = 10

DEFAULT_PRESETS = [
    {"name": "Порча", "color": "#8e44ad", "rounds": 3},
    {"name": "Отравление", "color": "#27ae60", "rounds": 3},
    {"name": "Огонь", "color": "#e67e22", "rounds": 2},
    {"name": "Кровотечение", "color": "#c0392b", "rounds": 3},
    {"name": "Благословение", "color": "#d4ac0d", "rounds": 3},
]


def _valid_color(color):
    try:
        return "#%02x%02x%02x" % ImageColor.getrgb(str(color))[:3]
    except Exception:
        return "#8e44ad"


def _effects(token):
    result = []
    for value in getattr(token, "effects", []) or []:
        if not isinstance(value, dict):
            continue
        name = str(value.get("name", "")).strip()
        if not name:
            continue
        try:
            rounds = max(0, min(999, int(value.get("rounds", 0))))
        except (TypeError, ValueError):
            rounds = 0
        result.append({
            "name": name[:48],
            "color": _valid_color(value.get("color", "#8e44ad")),
            "rounds": rounds,
        })
    return result[:MAX_EFFECTS]


def _font_path():
    windir = os.environ.get("WINDIR", r"C:\Windows")
    candidates = [
        os.path.join(windir, "Fonts", "arialbd.ttf"),
        os.path.join(windir, "Fonts", "segoeuib.ttf"),
        os.path.join(windir, "Fonts", "arial.ttf"),
        os.path.join(windir, "Fonts", "segoeui.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


class EffectRingRenderer:
    """Рендерит заполненные непересекающиеся кольца с белыми дуговыми подписями."""

    def __init__(self, app):
        self.app = app
        self.cache = {}
        self.font_path = _font_path()

    def _font(self, size):
        try:
            if self.font_path:
                return ImageFont.truetype(self.font_path, size=max(1, int(size)))
        except OSError:
            pass
        return ImageFont.load_default()

    def _draw_curved_label(self, layer, text, cx, cy, radius, band_width, scale):
        """Подпись идёт по верхней дуге кольца, оставаясь читаемой."""
        text = str(text or "").strip().upper()
        if not text:
            return
        font = self._font(max(7, int(band_width * scale * 0.82)))
        probe = ImageDraw.Draw(layer)
        max_arc = radius * math.radians(154)
        chars = list(text)
        widths = [max(1.0, probe.textlength(ch, font=font)) for ch in chars]
        while chars and sum(widths) > max_arc:
            if len(chars) <= 3:
                chars.pop()
            else:
                chars = chars[:-2] + ["…"]
            widths = [max(1.0, probe.textlength(ch, font=font)) for ch in chars]
        if not chars:
            return

        total_width = sum(widths)
        cursor = -math.pi / 2 - (total_width / radius) / 2
        for ch, advance in zip(chars, widths):
            theta = cursor + (advance / 2) / radius
            bbox = font.getbbox(ch, stroke_width=0)
            pad = max(2, int(scale * 1.5))
            gw = max(4, int(math.ceil(advance + pad * 2)))
            gh = max(5, int(math.ceil((bbox[3] - bbox[1]) + pad * 2)))
            glyph = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
            gd = ImageDraw.Draw(glyph)
            gd.text((pad, pad - bbox[1]), ch, font=font, fill=(255, 255, 255, 255))
            tangent = math.degrees(theta + math.pi / 2)
            glyph = glyph.rotate(-tangent, resample=Image.Resampling.BICUBIC, expand=True)
            px = int(round(cx + radius * math.cos(theta) - glyph.width / 2))
            py = int(round(cy + radius * math.sin(theta) - glyph.height / 2))
            layer.alpha_composite(glyph, (px, py))
            cursor += advance / radius

    def render_image(self, token, side):
        effects = _effects(token)
        if not effects:
            return None
        side = max(16, int(side))
        scale = 4
        # Толщина кольца адаптируется к размеру токена, но не становится
        # слишком тонкой для белой подписи. Между дорожками есть прозрачный зазор.
        band_width = max(8.0, min(13.0, side * 0.10))
        gap = max(2.0, min(3.0, side * 0.025))
        outer_extent = gap + len(effects) * (band_width + gap) + 3
        logical_size = int(math.ceil(side + outer_extent * 2))
        high_size = logical_size * scale
        image = Image.new("RGBA", (high_size, high_size), (0, 0, 0, 0))
        cx = cy = high_size / 2
        token_radius = side * scale / 2
        stroke_width = max(1, int(scale * 0.6))

        for index, effect in enumerate(effects):
            inner_radius = token_radius + (gap + index * (band_width + gap)) * scale
            outer_radius = inner_radius + band_width * scale
            mid_radius = (inner_radius + outer_radius) / 2
            color = _valid_color(effect["color"])
            rgb = ImageColor.getrgb(color)

            # Каждый эффект рисуется на отдельном слое: прозрачная середина
            # не стирает уже созданные внутренние кольца.
            layer = Image.new("RGBA", (high_size, high_size), (0, 0, 0, 0))
            draw = ImageDraw.Draw(layer)
            draw.ellipse((cx - outer_radius, cy - outer_radius,
                          cx + outer_radius, cy + outer_radius),
                         fill=(*rgb, 255))
            inner_cut = max(0, inner_radius - stroke_width)
            draw.ellipse((cx - inner_cut, cy - inner_cut,
                          cx + inner_cut, cy + inner_cut),
                         fill=(0, 0, 0, 0))
            self._draw_curved_label(layer, effect["name"], cx, cy,
                                    mid_radius, band_width, scale)
            image.alpha_composite(layer)

        return image.resize((logical_size, logical_size), Image.Resampling.LANCZOS)

    def photo(self, token, side):
        effects = _effects(token)
        if not effects:
            return None
        signature = tuple((e["name"], e["color"], e["rounds"]) for e in effects)
        key = (max(16, int(side)), signature)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        image = self.render_image(token, side)
        if image is None:
            return None
        try:
            photo = ImageTk.PhotoImage(image, master=self.app.root)
        except tk.TclError:
            return None
        if len(self.cache) > 80:
            self.cache.clear()
        self.cache[key] = photo
        return photo


def _plugin_data(app):
    data = app.state.plugins.setdefault("effect_rings", {})
    if not isinstance(data, dict):
        data = {}
        app.state.plugins["effect_rings"] = data
    presets = data.get("presets")
    if not isinstance(presets, list):
        presets = [dict(p) for p in DEFAULT_PRESETS]
        data["presets"] = presets
    cleaned = []
    for item in presets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()[:48]
        if not name:
            continue
        try:
            rounds = max(0, min(999, int(item.get("rounds", 3))))
        except (TypeError, ValueError):
            rounds = 3
        cleaned.append({"name": name, "color": _valid_color(item.get("color")),
                        "rounds": rounds})
    data["presets"] = cleaned
    return data


def _refresh(app):
    renderer = getattr(app, "_effect_ring_renderer", None)
    if renderer:
        renderer.cache.clear()
    app.state.bump()
    app.redraw()


class PresetManager:
    """Редактор постоянного списка шаблонов состояний кампании."""

    def __init__(self, app, on_change=None):
        self.app = app
        self.on_change = on_change
        self.window = tk.Toplevel(app.root)
        self.window.title("Шаблоны эффектов")
        self.window.configure(bg=COL_BG)
        self.window.geometry("560x470")
        self.window.minsize(480, 380)
        self.window.transient(app.root)
        self.presets = [dict(x) for x in _plugin_data(app)["presets"]]
        self.selected = None

        header = tk.Frame(self.window, bg=COL_BG)
        header.pack(fill="x", padx=14, pady=(12, 8))
        tk.Label(header, text="Список эффектов кампании", bg=COL_BG, fg=COL_TEXT,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w")
        tk.Label(header, text="Создай шаблоны один раз — затем выбирай их для любых токенов.",
                 bg=COL_BG, fg=COL_MUTED).pack(anchor="w", pady=(3, 0))

        body = tk.Frame(self.window, bg=COL_BG)
        body.pack(fill="both", expand=True, padx=14, pady=4)
        self.listbox = tk.Listbox(body, width=24, height=14, exportselection=False,
                                  bg=COL_FIELD, fg=COL_TEXT,
                                  selectbackground=COL_ACCENT,
                                  highlightthickness=1, highlightbackground=COL_BORDER,
                                  relief="flat", font=("Segoe UI", 10))
        self.listbox.pack(side="left", fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self._select)

        editor = tk.Frame(body, bg=COL_PANEL, padx=12, pady=12)
        editor.pack(side="left", fill="both", expand=True, padx=(10, 0))
        tk.Label(editor, text="Название", bg=COL_PANEL, fg=COL_MUTED).pack(anchor="w")
        self.name_var = tk.StringVar()
        tk.Entry(editor, textvariable=self.name_var, bg=COL_FIELD, fg=COL_TEXT,
                 insertbackground=COL_TEXT, relief="flat").pack(fill="x", pady=(3, 10), ipady=5)
        tk.Label(editor, text="Цвет", bg=COL_PANEL, fg=COL_MUTED).pack(anchor="w")
        colorrow = tk.Frame(editor, bg=COL_PANEL)
        colorrow.pack(fill="x", pady=(3, 10))
        self.color_var = tk.StringVar(value="#8e44ad")
        self.color_button = tk.Button(colorrow, text="Выбрать цвет", command=self._choose_color,
                                      bg=self.color_var.get(), fg="#ffffff", relief="flat")
        self.color_button.pack(side="left")
        tk.Label(editor, text="Раундов по умолчанию", bg=COL_PANEL,
                 fg=COL_MUTED).pack(anchor="w")
        self.rounds_var = tk.StringVar(value="3")
        tk.Spinbox(editor, from_=0, to=999, textvariable=self.rounds_var,
                   width=7, bg=COL_FIELD, fg=COL_TEXT,
                   buttonbackground=COL_FIELD, insertbackground=COL_TEXT,
                   relief="flat").pack(anchor="w", pady=(3, 10))
        buttons = tk.Frame(editor, bg=COL_PANEL)
        buttons.pack(fill="x", side="bottom")
        tk.Button(buttons, text="＋ Новый", command=self._new, bg=COL_FIELD,
                  fg=COL_TEXT, relief="flat").pack(fill="x", pady=2)
        tk.Button(buttons, text="Сохранить шаблон", command=self._save_current,
                  bg=COL_ACCENT, fg="#ffffff", relief="flat").pack(fill="x", pady=2)
        tk.Button(buttons, text="Удалить", command=self._delete,
                  bg=COL_FIELD, fg=COL_TEXT, relief="flat").pack(fill="x", pady=2)

        footer = tk.Frame(self.window, bg=COL_BG)
        footer.pack(fill="x", padx=14, pady=12)
        tk.Button(footer, text="Закрыть", command=self._close, bg=COL_FIELD,
                  fg=COL_TEXT, relief="flat", padx=12, pady=5).pack(side="right")
        self._refresh_list()
        self.window.protocol("WM_DELETE_WINDOW", self._close)

    def _refresh_list(self):
        self.listbox.delete(0, "end")
        for p in self.presets:
            self.listbox.insert("end", p["name"])

    def _choose_color(self):
        chosen = colorchooser.askcolor(color=self.color_var.get(), parent=self.window,
                                       title="Цвет шаблона")[1]
        if chosen:
            self.color_var.set(chosen)
            self.color_button.configure(bg=chosen)

    def _select(self, _event=None):
        selection = self.listbox.curselection()
        if not selection:
            return
        index = selection[0]
        self.selected = index
        p = self.presets[index]
        self.name_var.set(p["name"])
        self.color_var.set(p["color"])
        self.color_button.configure(bg=p["color"])
        self.rounds_var.set(str(p.get("rounds", 3)))

    def _new(self):
        self.selected = None
        self.listbox.selection_clear(0, "end")
        self.name_var.set("")
        self.color_var.set("#8e44ad")
        self.color_button.configure(bg="#8e44ad")
        self.rounds_var.set("3")

    def _save_current(self):
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("Шаблоны эффектов", "Укажи название эффекта.", parent=self.window)
            return
        try:
            rounds = max(0, min(999, int(self.rounds_var.get() or 0)))
        except ValueError:
            messagebox.showerror("Шаблоны эффектов", "Раунды должны быть числом.", parent=self.window)
            return
        item = {"name": name[:48], "color": _valid_color(self.color_var.get()),
                "rounds": rounds}
        if self.selected is None:
            self.presets.append(item)
            self.selected = len(self.presets) - 1
        else:
            self.presets[self.selected] = item
        self._persist()
        self._refresh_list()
        self.listbox.selection_set(self.selected)

    def _delete(self):
        if self.selected is None or not (0 <= self.selected < len(self.presets)):
            return
        del self.presets[self.selected]
        self.selected = None
        self._persist()
        self._refresh_list()
        self._new()

    def _persist(self):
        _plugin_data(self.app)["presets"] = [dict(p) for p in self.presets]
        _refresh(self.app)
        if callable(self.on_change):
            self.on_change()

    def _close(self):
        # Если пользователь закрыл окно после правок в полях — предлагаем сохранить.
        if self.selected is not None and 0 <= self.selected < len(self.presets):
            current = self.presets[self.selected]
            changed = (self.name_var.get().strip() != current["name"] or
                       _valid_color(self.color_var.get()) != current["color"] or
                       self.rounds_var.get() != str(current.get("rounds", 3)))
            if changed and messagebox.askyesno("Шаблоны эффектов", "Сохранить изменения шаблона?",
                                               parent=self.window):
                self._save_current()
        self.window.destroy()


class EffectRingsEditor:
    def __init__(self, app, token):
        self.app = app
        self.token = token
        self.effects = _effects(token)
        self.window = tk.Toplevel(app.root)
        self.window.title("Эффекты — %s" % (token.name or "Токен"))
        self.window.configure(bg=COL_BG)
        self.window.geometry("590x610")
        self.window.minsize(520, 430)
        self.window.transient(app.root)

        header = tk.Frame(self.window, bg=COL_BG)
        header.pack(fill="x", padx=14, pady=(12, 7))
        tk.Label(header, text="Кольца состояний", bg=COL_BG, fg=COL_TEXT,
                 font=("Segoe UI", 13, "bold")).pack(anchor="w")
        tk.Label(header, text="Цветное кольцо подписано названием эффекта. До 10 эффектов на токен.",
                 bg=COL_BG, fg=COL_MUTED).pack(anchor="w", pady=(3, 0))

        addbox = tk.Frame(self.window, bg=COL_PANEL, padx=10, pady=9)
        addbox.pack(fill="x", padx=14, pady=(3, 8))
        tk.Label(addbox, text="Добавить из списка", bg=COL_PANEL,
                 fg=COL_MUTED).grid(row=0, column=0, sticky="w", columnspan=3)
        self.preset_var = tk.StringVar()
        self.preset_combo = ttk.Combobox(addbox, textvariable=self.preset_var,
                                         state="readonly", width=27)
        self.preset_combo.grid(row=1, column=0, sticky="ew", padx=(0, 7), pady=(4, 0))
        self.rounds_var = tk.StringVar(value="3")
        tk.Spinbox(addbox, from_=0, to=999, textvariable=self.rounds_var,
                   width=5, bg=COL_FIELD, fg=COL_TEXT,
                   buttonbackground=COL_FIELD, insertbackground=COL_TEXT,
                   relief="flat").grid(row=1, column=1, padx=(0, 7), pady=(4, 0))
        tk.Button(addbox, text="Добавить", command=self._add_preset,
                  bg=COL_ACCENT, fg="#ffffff", relief="flat", padx=10).grid(
                      row=1, column=2, pady=(4, 0))
        addbox.grid_columnconfigure(0, weight=1)
        self.preset_combo.bind("<<ComboboxSelected>>", self._preset_selected)

        quick = tk.Frame(self.window, bg=COL_BG)
        quick.pack(fill="x", padx=14, pady=(0, 7))
        tk.Button(quick, text="＋ Свой эффект…", command=self._add_custom,
                  bg=COL_FIELD, fg=COL_TEXT, relief="flat", padx=10, pady=5).pack(side="left")
        tk.Button(quick, text="Шаблоны…", command=self._manage_presets,
                  bg=COL_FIELD, fg=COL_TEXT, relief="flat", padx=10, pady=5).pack(side="left", padx=6)
        self.count_label = tk.Label(quick, text="", bg=COL_BG, fg=COL_MUTED)
        self.count_label.pack(side="right")

        body = tk.Frame(self.window, bg=COL_BG)
        body.pack(fill="both", expand=True, padx=14, pady=4)
        self.rows_canvas = tk.Canvas(body, bg=COL_BG, highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.rows_canvas.yview)
        self.rows_canvas.configure(yscrollcommand=scroll.set)
        self.rows_canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.rows_host = tk.Frame(self.rows_canvas, bg=COL_BG)
        self.rows_window = self.rows_canvas.create_window((0, 0), window=self.rows_host, anchor="nw")
        self.rows_host.bind("<Configure>", lambda _e: self.rows_canvas.configure(
            scrollregion=self.rows_canvas.bbox("all")))
        self.rows_canvas.bind("<Configure>", lambda e: self.rows_canvas.itemconfigure(
            self.rows_window, width=e.width))
        self.rows_canvas.bind_all("<MouseWheel>", self._mousewheel, add="+")

        self.rows = []
        for item in self.effects:
            self._add_row(item)
        self._refresh_presets()
        self._refresh_count()

        footer = tk.Frame(self.window, bg=COL_BG)
        footer.pack(fill="x", padx=14, pady=12)
        tk.Button(footer, text="Отмена", command=self._close,
                  bg=COL_FIELD, fg=COL_TEXT, relief="flat", padx=12, pady=5).pack(side="right", padx=(6, 0))
        tk.Button(footer, text="Применить", command=self._save,
                  bg=COL_ACCENT, fg="#ffffff", relief="flat", padx=14, pady=5).pack(side="right")
        self.window.bind("<Escape>", lambda _e: self._close())
        self.window.protocol("WM_DELETE_WINDOW", self._close)
        self.window.grab_set()
        self.window.focus_set()

    def _mousewheel(self, event):
        try:
            if self.window.winfo_exists():
                self.rows_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except tk.TclError:
            pass

    def _preset_list(self):
        return _plugin_data(self.app)["presets"]

    def _refresh_presets(self):
        values = [p["name"] for p in self._preset_list()]
        self.preset_combo["values"] = values
        if values:
            if self.preset_var.get() not in values:
                self.preset_var.set(values[0])
            self._preset_selected()
        else:
            self.preset_var.set("")

    def _preset_selected(self, _event=None):
        name = self.preset_var.get()
        preset = next((p for p in self._preset_list() if p["name"] == name), None)
        if preset:
            self.rounds_var.set(str(preset.get("rounds", 3)))

    def _add_preset(self):
        if len(self.rows) >= MAX_EFFECTS:
            messagebox.showinfo("Эффекты", "На одном токене можно разместить не больше 10 эффектов.", parent=self.window)
            return
        name = self.preset_var.get()
        preset = next((p for p in self._preset_list() if p["name"] == name), None)
        if not preset:
            self._add_custom()
            return
        try:
            rounds = max(0, min(999, int(self.rounds_var.get() or 0)))
        except ValueError:
            messagebox.showerror("Эффекты", "Количество раундов должно быть числом.", parent=self.window)
            return
        self._add_row({"name": preset["name"], "color": preset["color"], "rounds": rounds})
        self.effects = self._collect_rows()

    def _add_custom(self):
        if len(self.rows) >= MAX_EFFECTS:
            messagebox.showinfo("Эффекты", "На одном токене можно разместить не больше 10 эффектов.", parent=self.window)
            return
        win = tk.Toplevel(self.window)
        win.title("Свой эффект")
        win.configure(bg=COL_BG)
        win.geometry("360x285")
        win.transient(self.window)
        win.grab_set()
        panel = tk.Frame(win, bg=COL_PANEL, padx=14, pady=14)
        panel.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(panel, text="Название эффекта", bg=COL_PANEL, fg=COL_MUTED).pack(anchor="w")
        name_var = tk.StringVar()
        name_entry = tk.Entry(panel, textvariable=name_var, bg=COL_FIELD, fg=COL_TEXT,
                              insertbackground=COL_TEXT, relief="flat")
        name_entry.pack(fill="x", pady=(3, 10), ipady=5)
        tk.Label(panel, text="Длительность (для справки)", bg=COL_PANEL, fg=COL_MUTED).pack(anchor="w")
        rounds_var = tk.StringVar(value="3")
        tk.Spinbox(panel, from_=0, to=999, textvariable=rounds_var, width=7,
                   bg=COL_FIELD, fg=COL_TEXT, buttonbackground=COL_FIELD,
                   insertbackground=COL_TEXT, relief="flat").pack(anchor="w", pady=(3, 10))
        color_var = tk.StringVar(value="#8e44ad")
        color_button = tk.Button(panel, text="Выбрать цвет", bg=color_var.get(), fg="#ffffff",
                                 relief="flat")
        color_button.pack(anchor="w", pady=(0, 8))

        def choose_color():
            chosen = colorchooser.askcolor(color=color_var.get(), parent=win,
                                           title="Цвет эффекта")[1]
            if chosen:
                color_var.set(chosen)
                color_button.configure(bg=chosen)

        color_button.configure(command=choose_color)
        save_template = tk.BooleanVar(value=False)
        ttk.Checkbutton(panel, text="Добавить также в список шаблонов",
                        variable=save_template).pack(anchor="w", pady=(0, 8))

        def accept():
            name = name_var.get().strip()
            if not name:
                messagebox.showwarning("Свой эффект", "Укажи название эффекта.", parent=win)
                return
            try:
                rounds = max(0, min(999, int(rounds_var.get() or 0)))
            except ValueError:
                messagebox.showerror("Свой эффект", "Раунды должны быть числом.", parent=win)
                return
            color = _valid_color(color_var.get())
            self._add_row({"name": name[:48], "color": color, "rounds": rounds})
            self.effects = self._collect_rows()
            if save_template.get():
                catalog = self._preset_list()
                existing = next((i for i, p in enumerate(catalog) if p["name"].casefold() == name.casefold()), None)
                item = {"name": name[:48], "color": color, "rounds": rounds}
                if existing is None:
                    catalog.append(item)
                else:
                    catalog[existing] = item
                _refresh(self.app)
                self._refresh_presets()
            win.destroy()

        buttons = tk.Frame(panel, bg=COL_PANEL)
        buttons.pack(fill="x")
        tk.Button(buttons, text="Отмена", command=win.destroy, bg=COL_FIELD,
                  fg=COL_TEXT, relief="flat").pack(side="right", padx=(5, 0))
        tk.Button(buttons, text="Добавить", command=accept, bg=COL_ACCENT,
                  fg="#ffffff", relief="flat").pack(side="right")
        name_entry.focus_set()

    def _manage_presets(self):
        PresetManager(self.app, on_change=self._refresh_presets)

    def _add_row(self, item):
        row = tk.Frame(self.rows_host, bg=COL_PANEL, padx=8, pady=7,
                       highlightthickness=1, highlightbackground=COL_BORDER)
        row.pack(fill="x", pady=3)
        name = tk.StringVar(value=str(item.get("name", "")))
        color = tk.StringVar(value=_valid_color(item.get("color", "#8e44ad")))
        rounds = tk.StringVar(value=str(item.get("rounds", 0)))
        color_button = tk.Button(row, text="", bg=color.get(), width=3, relief="flat")
        color_button.grid(row=0, column=0, rowspan=2, padx=(0, 8), sticky="ns")
        name_entry = tk.Entry(row, textvariable=name, bg=COL_FIELD, fg=COL_TEXT,
                              insertbackground=COL_TEXT, relief="flat")
        name_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8), ipady=3)
        tk.Label(row, text="Эффект", bg=COL_PANEL, fg=COL_MUTED,
                 font=("Segoe UI", 8)).grid(row=1, column=1, sticky="w")
        tk.Label(row, text="Раундов", bg=COL_PANEL, fg=COL_MUTED).grid(row=0, column=2, sticky="w")
        tk.Spinbox(row, from_=0, to=999, textvariable=rounds, width=5,
                   bg=COL_FIELD, fg=COL_TEXT, buttonbackground=COL_FIELD,
                   insertbackground=COL_TEXT, relief="flat").grid(row=1, column=2, padx=(0, 8))

        def choose_color():
            chosen = colorchooser.askcolor(color=color.get(), parent=self.window,
                                           title="Цвет эффекта")[1]
            if chosen:
                color.set(chosen)
                color_button.configure(bg=chosen)

        color_button.configure(command=choose_color)
        widgets = {"frame": row, "name": name, "color": color, "rounds": rounds}

        def remove():
            row.destroy()
            if widgets in self.rows:
                self.rows.remove(widgets)
            self.effects = self._collect_rows()
            self._refresh_count()

        tk.Button(row, text="×", command=remove, bg=COL_FIELD, fg=COL_TEXT,
                  relief="flat", width=3).grid(row=0, column=3, rowspan=2, padx=(3, 0))
        row.grid_columnconfigure(1, weight=1)
        self.rows.append(widgets)
        self._refresh_count()

    def _collect_rows(self):
        result = []
        for row in self.rows:
            name = row["name"].get().strip()
            if not name:
                continue
            try:
                rounds = max(0, min(999, int(row["rounds"].get() or 0)))
            except ValueError:
                rounds = 0
            result.append({"name": name[:48], "color": _valid_color(row["color"].get()),
                           "rounds": rounds})
        return result[:MAX_EFFECTS]

    def _refresh_count(self):
        if hasattr(self, "count_label"):
            self.count_label.configure(text="%d / %d" % (len(self.rows), MAX_EFFECTS))

    def _save(self):
        self.token.effects = self._collect_rows()
        _refresh(self.app)
        self.window.destroy()

    def _close(self):
        self.window.destroy()


def _open_selected(app):
    token = app.selected
    if token is None or not hasattr(token, "size") or not hasattr(token, "effects"):
        messagebox.showinfo("Обводка эффектов", "Сначала выбери токен на карте.", parent=app.root)
        return
    open_for_token(app, token)


def open_for_token(app, token):
    if token is None:
        return
    win = getattr(app, "_effect_rings_window", None)
    try:
        if win is not None and win.window.winfo_exists():
            if win.token is token:
                win.window.lift()
                return
            win._save()
    except (tk.TclError, AttributeError):
        pass
    app._effect_rings_window = EffectRingsEditor(app, token)


def register(app):
    _plugin_data(app)
    app._effect_ring_renderer = EffectRingRenderer(app)
    app._open_effects_editor = lambda token=None: open_for_token(app, token or app.selected)
    button = tk.Button(
        app.toolbar, text="Обводка", width=9, relief="flat", bd=0,
        padx=6, pady=3, cursor="hand2", bg=COL_PANEL, fg=COL_TEXT,
        activebackground=COL_ACCENT, activeforeground="#ffffff",
        command=lambda: _open_selected(app),
    )
    button.pack(side="left", padx=(5, 1))
    app._effect_rings_button = button
    try:
        app.redraw()
    except Exception:
        pass
