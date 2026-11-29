"""Плагин «Вики кампании».

- Добавляет вкладку «📖 Вики» в мастер.
- Патчит tk.Toplevel: у каждого Text-виджета появляется кнопка 📖,
  которая вставляет [[статью]] в позицию курсора.
- Данные: app.state.plugins["wiki"] = {"entries": {id: {...}}}.
- Живёт в state.plugins → автоматически попадает в /api/player/<token>.
- Игрок видит вкладку «Вики» (см. static/wiki.js).
"""
import re
import uuid
import os

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

COL_BG = "#1b1e26"
COL_PANEL = "#232833"
COL_FIELD = "#2a3040"
COL_TEXT = "#e6e8ef"
COL_MUTED = "#9aa3b5"
COL_ACCENT = "#5b8def"
COL_BORDER = "#3a4155"

CATEGORIES = [
    ("item", "Предмет"), ("ability", "Способность"),
    ("spell", "Заклинание"), ("monster", "Монстр"),
    ("npc", "NPC"), ("location", "Локация"),
    ("event", "Событие"), ("lore", "Мир"), ("other", "Другое"),
]
CAT_LABEL = dict(CATEGORIES)
CAT_KEY = {v: k for k, v in CATEGORIES}

LINK_RE = re.compile(r"\[\[([^\[\]|]+)(?:\|([^\[\]]+))?\]\]")

_GLOBAL_APP = None


# --------------------------------------------------------------------- data
def _slot(state):
    plugins = getattr(state, "plugins", None)
    if plugins is None:
        plugins = {}
        state.plugins = plugins
    slot = plugins.get("wiki")
    if slot is None:
        slot = {"entries": {}}
        plugins["wiki"] = slot
    slot.setdefault("entries", {})
    return slot


def _norm(s):
    return (s or "").strip().casefold()


def _find_by_title(state, title):
    n = _norm(title)
    for e in _slot(state)["entries"].values():
        if _norm(e.get("title")) == n:
            return e
    return None


def _collect_dangling(state):
    """{title: {sources...}} для ссылок без статьи — по всему state."""
    dangling = {}

    def scan(text, source):
        for m in LINK_RE.finditer(text or ""):
            t = m.group(1).strip()
            if t and _find_by_title(state, t) is None:
                dangling.setdefault(t, set()).add(source)

    for e in _slot(state)["entries"].values():
        scan(e.get("body", ""), "вики: " + e.get("title", "?"))
    for c in state.characters:
        for a in c.abilities:
            scan(a.description, "%s → %s" % (c.name, a.name))
        for it in c.inventory:
            scan(it.description, "%s → %s" % (c.name, it.name))
        scan(c.notes, "%s (заметки)" % c.name)
    for m in state.monsters:
        for bucket in (m.traits, m.actions, m.legendary):
            for f in bucket:
                if isinstance(f, dict):
                    scan(f.get("desc", ""), "%s → %s" % (m.name, f.get("name", "")))
        scan(m.notes, "%s (заметки)" % m.name)
    return dangling


# --------------------------------------------------------------- link picker
def _open_link_picker(parent_win, text_widget):
    app = _GLOBAL_APP
    if app is None:
        return
    slot = _slot(app.state)
    d = tk.Toplevel(parent_win)
    d.title("Вставить ссылку на статью")
    d.configure(bg=COL_BG)
    d.geometry("380x420")
    ttk.Label(d, text="Поиск (регистронезависимо)").pack(anchor="w", padx=6, pady=(6, 0))
    search = tk.StringVar()
    ttk.Entry(d, textvariable=search).pack(fill="x", padx=6, pady=2)
    lb = tk.Listbox(d, exportselection=False)
    lb.configure(bg=COL_FIELD, fg=COL_TEXT, selectbackground=COL_ACCENT,
                 selectforeground="#fff")
    lb.pack(fill="both", expand=True, padx=6, pady=4)

    def fill(*_):
        lb.delete(0, "end")
        q = _norm(search.get())
        for e in sorted(slot["entries"].values(), key=lambda x: x.get("title", "")):
            t = e.get("title", "")
            if q and q not in _norm(t):
                continue
            cat = CAT_LABEL.get(e.get("category", ""), "")
            lb.insert("end", "[%s] %s" % (cat, t) if cat else t)

    def pick(*_):
        sel = lb.curselection()
        if not sel:
            return
        title = lb.get(sel[0]).split("] ", 1)[-1]
        try:
            text_widget.insert("insert", "[[%s]]" % title)
            text_widget.focus_set()
        except tk.TclError:
            pass
        d.destroy()

    search.trace_add("write", fill)
    lb.bind("<Double-Button-1>", pick)
    ttk.Button(d, text="Вставить", command=pick).pack(pady=4)
    fill()
    d.grab_set()


# --------------------------------------------------------------- master tab
class WikiTab(ttk.Frame):
    def __init__(self, app):
        super().__init__(app.nb, padding=4)
        self.app = app
        self.current_id = None
        self._ids = []
        self._save_job = None
        self.search_var = tk.StringVar()
        self._build()
        self._refresh_list()
        self._update_tab_title()

    def _build(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        for text, cmd in [("＋ Новая", self._new),
                          ("💾 Сохранить", self._save),
                          ("🗑 Удалить", self._delete),
                          ("🔗 Висячие", self._show_dangling)]:
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=2)

        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, pady=(6, 0))
        mid.columnconfigure(0, weight=0)
        mid.columnconfigure(1, weight=1)
        mid.rowconfigure(0, weight=1)

        left = ttk.Frame(mid, width=190)
        left.grid(row=0, column=0, sticky="nsew")
        left.grid_propagate(False)
        ttk.Label(left, text="Статьи").pack(anchor="w")
        search_row = ttk.Frame(left)
        search_row.pack(fill="x", pady=(2, 4))
        search_entry = ttk.Entry(search_row, textvariable=self.search_var)
        search_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(search_row, text="×", width=2,
                   command=lambda: self.search_var.set("")).pack(side="left", padx=(3, 0))
        list_frame = ttk.Frame(left)
        list_frame.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(list_frame, width=25, exportselection=False)
        self.listbox.configure(bg=COL_FIELD, fg=COL_TEXT,
                               selectbackground=COL_ACCENT,
                               selectforeground="#fff",
                               activestyle="none", borderwidth=0,
                               highlightthickness=1,
                               highlightbackground=COL_BORDER)
        sb = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.listbox.bind("<<ListboxSelect>>", self._on_select)
        self.search_var.trace_add("write", lambda *_: self._refresh_list())

        right = ttk.Frame(mid)
        right.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)

        # Metadata is deliberately split into two rows so the category field
        # remains usable even when the master docks the wiki in a narrow pane.
        title_row = ttk.Frame(right)
        title_row.grid(row=0, column=0, sticky="ew")
        title_row.columnconfigure(1, weight=1)
        ttk.Label(title_row, text="Заголовок").grid(row=0, column=0, sticky="w")
        self.title_var = tk.StringVar()
        ttk.Entry(title_row, textvariable=self.title_var).grid(
            row=0, column=1, sticky="ew", padx=(6, 0))

        cat_row = ttk.Frame(right)
        cat_row.grid(row=1, column=0, sticky="ew", pady=(4, 5))
        ttk.Label(cat_row, text="Категория").pack(side="left")
        self.cat_var = tk.StringVar()
        self.category_combo = ttk.Combobox(
            cat_row, textvariable=self.cat_var,
            values=[label for _key, label in CATEGORIES],
            state="readonly", width=24)
        self.category_combo.pack(side="left", fill="x", expand=True, padx=(8, 0))

        tools = ttk.Frame(right)
        tools.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        tool_rows = [
            [("Жирный", "**"), ("Курсив", "*"), ("Подчеркнуть", "__"),
             ("Код", "`"), ("Выделение", "==")],
            [("#", "#"), ("Таблица", "__TABLE__")],
            [("Ссылка", "__LINK__"), ("Медиафайл", "__MEDIA__")],
        ]
        for row_items in tool_rows:
            row = ttk.Frame(tools)
            row.pack(fill="x", pady=1)
            for label, marker in row_items:
                action = (lambda m=marker: self._tool_action(m))
                ttk.Button(row, text=label, command=action).pack(
                    side="left", fill="x", expand=True, padx=(0, 3))

        self.body = tk.Text(right, wrap="word", undo=True, padx=8, pady=7,
                            font=("Segoe UI", 10))
        self.body.configure(bg=COL_FIELD, fg=COL_TEXT, insertbackground=COL_TEXT,
                            selectbackground=COL_ACCENT,
                            selectforeground="#ffffff",
                            highlightthickness=1, highlightbackground=COL_BORDER,
                            borderwidth=0)
        self.body.grid(row=3, column=0, sticky="nsew")
        body_scroll = ttk.Scrollbar(right, orient="vertical", command=self.body.yview)
        self.body.configure(yscrollcommand=body_scroll.set)
        body_scroll.grid(row=3, column=1, sticky="ns")

        self.body.bind("<Control-KeyPress>", self._format_shortcuts, add="+")
        self.title_var.trace_add("write", lambda *_: self._schedule_save())
        self.cat_var.trace_add("write", lambda *_: self._schedule_save())
        self.body.bind("<KeyRelease>", lambda e: self._schedule_save())

    def _tool_action(self, marker):
        if marker == "__TABLE__":
            self._table_dialog()
        elif marker == "__TABLE_ROW__":
            self._adjust_table(add_row=True)
        elif marker == "__TABLE_COL__":
            self._adjust_table(add_column=True)
        elif marker == "__TABLE_DEL_ROW__":
            self._adjust_table(delete_row=True)
        elif marker == "__TABLE_DEL_COL__":
            self._adjust_table(delete_column=True)
        elif marker == "__LINK__":
            self._insert_link()
        elif marker == "__MEDIA__":
            self._attach_media()
        elif marker == "#":
            self._insert_text("#")
        elif marker == "> ":
            self._insert_text("> **Важно:**\n> Напишите важную информацию здесь.\n")
        else:
            self._wrap_selection(marker)

    def _table_dialog(self):
        """Choose table dimensions; only a cell click commits the size."""
        win = tk.Toplevel(self)
        win.title("Вставить таблицу")
        win.resizable(False, False)
        win.transient(self.winfo_toplevel())
        win.configure(bg=COL_BG)

        selected = {"rows": 3, "cols": 3}
        tk.Label(win, text="Выбери размер таблицы", bg=COL_BG, fg=COL_TEXT,
                 font=("Segoe UI", 11, "bold")).pack(
                     anchor="w", padx=12, pady=(12, 4))
        chosen_label = tk.Label(win, text="Выбрано: 3 × 3", bg=COL_BG,
                                fg=COL_ACCENT, font=("Segoe UI", 10, "bold"))
        chosen_label.pack(anchor="w", padx=12, pady=(0, 3))
        preview_label = tk.Label(win, text="Наведи курсор для предпросмотра", bg=COL_BG,
                                 fg=COL_MUTED)
        preview_label.pack(anchor="w", padx=12, pady=(0, 7))
        grid = tk.Frame(win, bg=COL_BG)
        grid.pack(padx=12, pady=2)
        cells = []

        def paint(r, c, commit=False):
            if commit:
                selected["rows"], selected["cols"] = r, c
                chosen_label.configure(text="Выбрано: %d × %d" % (r, c))
            preview_label.configure(text="Предпросмотр: %d × %d" % (r, c))
            for ri, line in enumerate(cells, start=1):
                for ci, btn in enumerate(line, start=1):
                    active = ri <= r and ci <= c
                    chosen_cell = (ri == selected["rows"] and ci == selected["cols"])
                    btn.configure(
                        bg=COL_ACCENT if active else COL_FIELD,
                        activebackground=COL_ACCENT,
                        highlightthickness=2 if chosen_cell else 0,
                        highlightbackground="#ffd34d" if chosen_cell else COL_BORDER)

        def choose(r, c):
            paint(r, c, commit=True)

        for ri in range(1, 9):
            line = []
            for ci in range(1, 9):
                btn = tk.Button(grid, text="", width=3, height=1,
                                bg=COL_FIELD, activebackground=COL_ACCENT,
                                relief="flat", bd=1,
                                highlightthickness=0,
                                command=lambda r=ri, c=ci: choose(r, c))
                btn.grid(row=ri - 1, column=ci - 1, padx=2, pady=2)
                btn.bind("<Enter>", lambda _e, r=ri, c=ci: paint(r, c, commit=False))
                line.append(btn)
            cells.append(line)
        paint(3, 3, commit=True)
        footer = ttk.Frame(win)
        footer.pack(fill="x", padx=12, pady=10)

        def create():
            # Use only the committed dimensions. The mouse position over the
            # Insert button must never silently change the selected size.
            r, c = selected["rows"], selected["cols"]
            lines = ["| " + " | ".join("Заголовок %d" % (i + 1) for i in range(c)) + " |",
                     "| " + " | ".join("---" for _ in range(c)) + " |"]
            for _ in range(max(0, r - 1)):
                lines.append("| " + " | ".join("" for _ in range(c)) + " |")
            self._insert_text("\n".join(lines) + "\n")
            win.destroy()
            self.body.focus_set()

        ttk.Button(footer, text="Отмена", command=win.destroy).pack(side="right", padx=(4, 0))
        ttk.Button(footer, text="Вставить", command=create).pack(side="right")
        win.grab_set()
        win.focus_set()

    def _table_bounds_at_cursor(self):
        try:
            current = int(self.body.index("insert").split(".")[0]) - 1
            lines = self.body.get("1.0", "end-1c").split("\n")
        except tk.TclError:
            return None
        def is_table(line):
            return "|" in line and line.strip().startswith("|")
        if current < 0 or current >= len(lines) or not is_table(lines[current]):
            return None
        start = end = current
        while start > 0 and is_table(lines[start - 1]):
            start -= 1
        while end + 1 < len(lines) and is_table(lines[end + 1]):
            end += 1
        cursor_col = int(self.body.index("insert").split(".")[1])
        pipe_count = lines[current][:cursor_col].count("|")
        selected_col = max(0, pipe_count - 1)
        return lines, start, end, current, selected_col

    @staticmethod
    def _is_table_separator(cells):
        return bool(cells) and all(re.fullmatch(r":?-{2,}:?", cell.strip()) for cell in cells)

    def _adjust_table(self, add_row=False, add_column=False,
                      delete_row=False, delete_column=False):
        bounds = self._table_bounds_at_cursor()
        if bounds is None:
            messagebox.showinfo("Таблица", "Поставь курсор внутрь нужной таблицы.", parent=self)
            return
        lines, start, end, current, col = bounds
        current_cells = [x.strip() for x in lines[current].strip().strip("|").split("|")]
        count = max(1, len(current_cells))
        if add_row:
            insert_at = current + 1
            while insert_at <= end and self._is_table_separator(
                    [x.strip() for x in lines[insert_at].strip().strip("|").split("|")]):
                insert_at += 1
            lines.insert(insert_at, "| " + " | ".join("" for _ in range(count)) + " |")
        elif delete_row:
            cells = [x.strip() for x in lines[current].strip().strip("|").split("|")]
            if self._is_table_separator(cells):
                messagebox.showinfo("Таблица", "Строку-разделитель удалять нельзя.", parent=self)
                return
            if current == start:
                messagebox.showinfo("Таблица", "Строка заголовков нужна для Markdown-таблицы.", parent=self)
                return
            if end - start <= 2:
                messagebox.showinfo("Таблица", "В таблице должна остаться хотя бы одна строка данных.", parent=self)
                return
            del lines[current]
        elif add_column:
            for idx in range(start, end + 1):
                cells = [x.strip() for x in lines[idx].strip().strip("|").split("|")]
                is_sep = self._is_table_separator(cells)
                insert_at = min(col + 1, len(cells))
                cells.insert(insert_at, "---" if is_sep else "")
                lines[idx] = "| " + " | ".join(cells) + " |"
        elif delete_column:
            if count <= 1:
                messagebox.showinfo("Таблица", "Нельзя удалить единственный столбец.", parent=self)
                return
            for idx in range(start, end + 1):
                cells = [x.strip() for x in lines[idx].strip().strip("|").split("|")]
                if col < len(cells):
                    del cells[col]
                lines[idx] = "| " + " | ".join(cells) + " |"
        value = "\n".join(lines)
        self.body.delete("1.0", "end")
        self.body.insert("1.0", value)
        new_line = min(len(lines), (current + 2 if add_row else current + 1))
        self.body.mark_set("insert", "%d.0" % max(1, new_line))
        self.body.focus_set()
        self._schedule_save()

    def _insert_text(self, value):
        try:
            if self.body.tag_ranges("sel"):
                self.body.delete("sel.first", "sel.last")
            pos = self.body.index("insert")
            self.body.insert(pos, value)
            self.body.mark_set("insert", "%s+%dc" % (pos, len(value)))
            self.body.focus_set()
            self._schedule_save()
        except tk.TclError:
            pass

    def _attach_media(self):
        initial = getattr(self.app, "media_dir", None)
        if not initial or not os.path.isdir(initial):
            initial = os.getcwd()
        path = filedialog.askopenfilename(
            title="Прикрепить файл к статье", parent=self,
            initialdir=initial,
            filetypes=[("Медиа и документы", "*.png *.jpg *.jpeg *.webp *.gif *.mp4 *.webm *.mp3 *.wav *.ogg *.pdf *.txt *.docx *.zip"),
                       ("Все файлы", "*.*")])
        if not path:
            return
        try:
            from master_gui import import_media
            filename = import_media(path)
        except Exception as exc:
            messagebox.showerror("Вики", "Не удалось прикрепить файл:\n%s" % exc, parent=self)
            return
        if not filename:
            return
        ext = os.path.splitext(filename)[1].lower()
        from urllib.parse import quote
        media_url = "/media/" + quote(filename, safe="/")
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
            snippet = "![%s](%s)" % (os.path.basename(filename), media_url)
        elif ext in (".mp4", ".webm", ".mov", ".mp3", ".wav", ".ogg", ".m4a"):
            snippet = "![%s](%s)" % (os.path.basename(filename), media_url)
        else:
            snippet = "[📎 %s](%s)" % (os.path.basename(filename), media_url)
        self._insert_text(snippet)

    def _wrap_selection(self, marker):
        try:
            start = self.body.index("sel.first")
            end = self.body.index("sel.last")
            value = self.body.get(start, end)
            self.body.delete(start, end)
            self.body.insert(start, marker + value + marker)
            self.body.tag_remove("sel", "1.0", "end")
            self.body.tag_add("sel", start, "%s+%dc" % (start, len(marker) * 2 + len(value)))
        except tk.TclError:
            pos = self.body.index("insert")
            self.body.insert(pos, marker + marker)
            self.body.mark_set("insert", "%s+%dc" % (pos, len(marker)))
        self.body.focus_set()
        self._schedule_save()

    def _format_shortcuts(self, event):
        key = (event.keysym or "").lower()
        code = getattr(event, "keycode", 0)
        shift = bool(event.state & 0x0001)
        mapping = {66: "**", 73: "*", 85: "__", 75: "`"}
        marker = mapping.get(code)
        if key in ("b", "и"): marker = "**"
        elif key in ("i", "ш"): marker = "*"
        elif key in ("u", "г"): marker = "__"
        elif key in ("k", "л"): marker = "`"
        elif shift and code == 72: marker = "=="
        if marker:
            self._wrap_selection(marker)
            return "break"
        return None

    # ---------------- persistence ----------------
    def _schedule_save(self):
        if self._save_job:
            try:
                self.after_cancel(self._save_job)
            except tk.TclError:
                pass
        self._save_job = self.after(1000, self._save)

    def _save(self):
        self._save_job = None
        if not self.current_id:
            return
        slot = _slot(self.app.state)
        e = slot["entries"].get(self.current_id)
        if not e:
            return
        title = self.title_var.get().strip()
        if not title:
            return
        if _norm(title) != _norm(e.get("title")):
            for other in slot["entries"].values():
                if other["id"] != self.current_id and _norm(other.get("title")) == _norm(title):
                    messagebox.showwarning("Вики", "Статья с таким заголовком уже есть.", parent=self)
                    return
        e["title"] = title
        e["category"] = CAT_KEY.get(self.cat_var.get(), "other")
        e["body"] = self.body.get("1.0", "end-1c")
        self.app.state.bump()
        self._refresh_list()
        if self.current_id in self._ids:
            idx = self._ids.index(self.current_id)
            self.listbox.selection_set(idx)
            self.listbox.activate(idx)
        self._update_tab_title()

    # ---------------- list / selection ----------------
    def _refresh_list(self):
        try:
            top = self.listbox.yview()[0]
            selected_id = self.current_id
        except (tk.TclError, AttributeError):
            top, selected_id = 0.0, self.current_id
        self.listbox.delete(0, "end")
        self._ids = []
        query = _norm(self.search_var.get())
        entries = sorted(_slot(self.app.state)["entries"].values(),
                         key=lambda x: x.get("title", "").casefold())
        for e in entries:
            title = e.get("title", "")
            cat = CAT_LABEL.get(e.get("category", ""), "")
            label = "[%s] %s" % (cat, title) if cat else title
            if query and query not in _norm(title) and query not in _norm(cat) and query not in _norm(e.get("body", "")):
                continue
            self._ids.append(e["id"])
            self.listbox.insert("end", label)
        if selected_id in self._ids:
            idx = self._ids.index(selected_id)
            self.listbox.selection_set(idx)
            self.listbox.activate(idx)
        try:
            self.listbox.yview_moveto(top)
        except tk.TclError:
            pass

    def _on_select(self, event=None):
        sel = self.listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx < len(self._ids):
            self._load(self._ids[idx])

    def _load(self, entry_id):
        e = _slot(self.app.state)["entries"].get(entry_id)
        if not e:
            return
        if self._save_job is not None and self.current_id and self.current_id != entry_id:
            try:
                self.after_cancel(self._save_job)
            except tk.TclError:
                pass
            self._save_job = None
            self._save()
        self.current_id = entry_id
        self.title_var.set(e.get("title", ""))
        self.cat_var.set(CAT_LABEL.get(e.get("category", ""), "Другое"))
        self.body.delete("1.0", "end")
        self.body.insert("1.0", e.get("body", ""))

    # ---------------- actions ----------------
    def _new(self):
        entry_id = "wiki-" + uuid.uuid4().hex[:8]
        _slot(self.app.state)["entries"][entry_id] = {
            "id": entry_id, "title": "Новая статья",
            "category": "other", "body": "",
        }
        self.app.state.bump()
        self._refresh_list()
        if entry_id in self._ids:
            self.listbox.selection_set(self._ids.index(entry_id))
        self._load(entry_id)

    def _delete(self):
        if not self.current_id:
            return
        if not messagebox.askyesno("Вики", "Удалить статью?", parent=self):
            return
        _slot(self.app.state)["entries"].pop(self.current_id, None)
        self.current_id = None
        self.title_var.set(""); self.cat_var.set("")
        self.body.delete("1.0", "end")
        self.app.state.bump()
        self._refresh_list()
        self._update_tab_title()

    def _show_dangling(self):
        dangling = _collect_dangling(self.app.state)
        if not dangling:
            messagebox.showinfo("Вики", "Висячих ссылок нет.", parent=self)
            return
        win = tk.Toplevel(self)
        win.title("Висячие ссылки")
        win.geometry("600x440")
        win.transient(self.winfo_toplevel())
        ttk.Label(win, text="Выберите ссылку. Можно открыть существующую статью или создать новую.").pack(anchor="w", padx=8, pady=8)
        frame = ttk.Frame(win); frame.pack(fill="both", expand=True, padx=8)
        lb = tk.Listbox(frame, exportselection=False, bg=COL_FIELD, fg=COL_TEXT,
                        selectbackground=COL_ACCENT, selectforeground="#fff")
        sb = ttk.Scrollbar(frame, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        lb.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        titles = sorted(dangling, key=str.casefold)
        for title in titles:
            lb.insert("end", "%s  —  %s" % (title, ", ".join(sorted(dangling[title])[:2])))

        def selected_title():
            sel = lb.curselection()
            return titles[sel[0]] if sel else None

        def open_or_create(create=False):
            title = selected_title()
            if not title:
                return
            entry = _find_by_title(self.app.state, title)
            if entry is None and create:
                entry_id = "wiki-" + uuid.uuid4().hex[:8]
                entry = {"id": entry_id, "title": title, "category": "other", "body": ""}
                _slot(self.app.state)["entries"][entry_id] = entry
                self.app.state.bump()
                self._refresh_list()
            if entry is not None:
                self.current_id = entry["id"]
                self._load(entry["id"])
                win.destroy()
                self.app.nb.select(self)
            elif not create:
                open_or_create(True)

        buttons = ttk.Frame(win); buttons.pack(fill="x", padx=8, pady=8)
        ttk.Button(buttons, text="Открыть / создать", command=lambda: open_or_create(True)).pack(side="left")
        ttk.Button(buttons, text="Закрыть", command=win.destroy).pack(side="right")
        lb.bind("<Double-Button-1>", lambda _e: open_or_create(True))
        if titles:
            lb.selection_set(0)

    def _insert_link(self):
        _open_link_picker(self.winfo_toplevel(), self.body)

    def _update_tab_title(self):
        try:
            dangling = _collect_dangling(self.app.state)
            self.app.nb.tab(self, text=("📖 Вики ⚠%d" % len(dangling))
                            if dangling else "📖 Вики")
            self.after(5000, self._update_tab_title)
        except tk.TclError:
            pass


# -------------------------------------------------- generic 📖 on Text widgets
def _attach_wiki_buttons(win):
    """Для каждого Text в Toplevel вешает 📖 в правом верхнем углу."""
    try:
        if not win.winfo_exists():
            return
    except tk.TclError:
        return

    found = False

    def walk(w):
        nonlocal found
        try:
            for child in w.winfo_children():
                if isinstance(child, tk.Text):
                    found = True
                    if getattr(child, "_wiki_btn", None) is None:
                        btn = tk.Button(
                            win, text="📖", width=2, relief="flat", bd=0,
                            bg=COL_PANEL, fg=COL_TEXT, cursor="hand2",
                            activebackground=COL_ACCENT, activeforeground="#fff",
                            command=lambda t=child: _open_link_picker(win, t),
                        )
                        try:
                            btn.place(in_=child, relx=1.0, rely=0.0,
                                      x=-4, y=-4, anchor="ne")
                        except tk.TclError:
                            btn.place(relx=1.0, rely=0.0, x=-8, y=8, anchor="ne")
                        child._wiki_btn = btn
                walk(child)
        except tk.TclError:
            pass

    walk(win)

    if not found:
        # диалог мог ещё не дорисовать виджеты — попробуем чуть позже
        try:
            win.after(120, lambda: _attach_wiki_buttons(win))
        except tk.TclError:
            pass


# ------------------------------------------------------------------- register
def register(app):
    global _GLOBAL_APP
    _GLOBAL_APP = app
    _slot(app.state)

    tab = WikiTab(app)
    app.nb.add(tab, text="📖 Вики")
    app._wiki_tab = tab

    # Один глобальный патч: любой Toplevel с Text получает 📖.
    if getattr(tk.Toplevel, "_wiki_patched", False):
        return
    _orig_init = tk.Toplevel.__init__

    def _patched(self, *a, **kw):
        _orig_init(self, *a, **kw)
        try:
            self.after(80, lambda w=self: _attach_wiki_buttons(w))
        except tk.TclError:
            pass

    tk.Toplevel.__init__ = _patched
    tk.Toplevel._wiki_patched = True