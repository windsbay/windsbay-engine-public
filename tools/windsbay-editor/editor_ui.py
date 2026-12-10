"""Desktop hierarchy, scene plan and inspector for the editor."""

from dataclasses import replace
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from export_d3d11 import export as export_d3d11
from glb_integration import import_glb_model
from godot_materials import import_glb_material
import godot_placements
from project_model import (MAX_SCALE, MAX_SCENE_OBJECTS, MIN_SCALE, Project, ProjectError, new_project, parse_object,
                           require_plain, validate_array_parameters)
from reimport_resource import reimport
from resource_browser import ResourceBrowser
from resource_index import gm_info
from scene_groups import (GroupRow, compare_group_templates, create_group_variant, make_group, place_group, place_group_series,
                          relative_path, restore_group_update, template_members_in_scene, update_group)
from runtime_viewport import RuntimeViewport
from resource_usage import asset_usage, binding_location
from scene_bindings import binding_path, build_bindings, descriptors
from session_recovery import SessionRecovery
from scene_preflight import scene_issue_owner, scene_preflight
from services import TEMPLATE, export, launch, launch_saved_preview, runtime_readiness


BACKGROUND = "#111921"
PANEL = "#18232e"
INPUT = "#233340"
TEXT = "#e7eef1"
MUTED = "#9caeb7"
ACCENT = "#77d6c6"
GRID = "#263844"


def matches_outliner(query, *fields):
    """Filter editor rows, never the objects in the scene or viewport."""
    text = " ".join(field.casefold() for field in fields if field)
    return all(
        term[1:] not in text if term.startswith("-") and len(term) > 1 else term in text
        for term in query.casefold().split()
    )


NO_BINDING = "Без ресурса"


def inspector_bind_choices(index, kind, current):
    # Only compiled descriptors inside the scene project are assignable here.
    options = {
        record.asset_id for record in (index.records.values() if index else ())
        if record.kind == kind and record.assignable and record.asset_id
        and record.relative_path == binding_path(kind, record.asset_id)
    }
    if current:
        options.add(current)
    return (NO_BINDING, *sorted(options, key=str.casefold))


def inspector_model_choices(project, index, current):
    # Source glTFs and broken/incomplete GM assets are not selectable.
    choices = {record.asset_id for record in (index.records.values() if index else ())
               if record.kind == "model" and record.placeable and not record.missing
               and record.asset_id in project.models}
    return tuple(sorted(choices | {current}, key=str.casefold))


class SceneMemberDialog(simpledialog.Dialog):
    """Shared ordered selection of a reference object and scene members."""

    def __init__(self, parent, names, selected, title):
        self.names = tuple(names)
        self.selected = selected if selected in self.names else self.names[0]
        super().__init__(parent, title)

    def member_fields(self, master, label=None):
        if label:
            ttk.Label(master, text=label).pack(anchor="w", pady=(8, 0))
            self.anchor = ttk.Combobox(master, values=self.names, state="readonly")
            self.anchor.set(self.selected)
            self.anchor.pack(fill="x")
        ttk.Label(master, text="Объекты: Ctrl или Shift для выбора нескольких").pack(anchor="w", pady=(8, 0))
        row = ttk.Frame(master)
        row.pack(fill="both", expand=True)
        self.members = tk.Listbox(row, selectmode="extended", exportselection=False, height=9)
        scroll = ttk.Scrollbar(row, orient="vertical", command=self.members.yview)
        self.members.configure(yscrollcommand=scroll.set)
        self.members.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.members.insert("end", *self.names)

    def chosen_members(self):
        anchor = self.anchor.get()
        return (anchor, *(self.names[i] for i in self.members.curselection() if self.names[i] != anchor))

    def buttonbox(self):
        row = ttk.Frame(self, padding=5)
        ttk.Button(row, text=self.accept_label, command=self.ok).pack(side="left", padx=5)
        ttk.Button(row, text="Отмена", command=self.cancel).pack(side="left", padx=5)
        row.pack()
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

class GroupDialog(SceneMemberDialog):
    """Choose template members without changing the Outliner selection."""

    accept_label = "Сохранить"

    def __init__(self, parent, names, selected):
        super().__init__(parent, names, selected, "Сохранить шаблон группы")

    def body(self, master):
        ttk.Label(master, text="ID шаблона (латиница в нижнем регистре, цифры и дефис)").pack(anchor="w")
        self.name = ttk.Entry(master)
        self.name.pack(fill="x")
        self.member_fields(master, "Точка привязки (всегда входит в шаблон)")
        return self.name

    def validate(self):
        name = self.name.get().strip()
        members = self.chosen_members()
        try:
            relative_path(name)
            if len(members) > 32:
                raise ProjectError("В шаблоне может быть не больше 32 объектов.")
        except ProjectError as error:
            messagebox.showerror("Шаблон группы", str(error), parent=self)
            return False
        self.result = (name, members)
        return True


class UpdateGroupDialog(SceneMemberDialog):
    """Choose live source objects while keeping the existing template ID."""
    accept_label = "Проверить"

    def __init__(self, parent, names, name, previous):
        self.group_name = name
        self.previous = tuple(previous)
        anchor = self.previous[0] if self.previous and self.previous[0] in names else names[0]
        super().__init__(parent, names, anchor, "Обновить шаблон группы")

    def body(self, master):
        ttk.Label(master, text=f"Шаблон: {self.group_name}").pack(anchor="w")
        self.member_fields(master, "Точка привязки (всегда входит в шаблон)")
        for i, name in enumerate(self.names):
            if name in self.previous:
                self.members.selection_set(i)
        return self.anchor

    def validate(self):
        members = self.chosen_members()
        if len(members) > 32:
            messagebox.showerror("Обновить шаблон группы", "В шаблоне может быть не более 32 объектов.", parent=self)
            return False
        self.result = members
        return True


def group_update_review(plan):
    before = {item["id"]: item for item in plan["previousObjects"]}
    after = {item["id"]: item for item in plan["objects"]}
    result = [f"Шаблон: {plan['group']}. Точка привязки: {plan['anchor']}."]
    for label, names in (
        ("Добавятся", [name for name in after if name not in before]),
        ("Уйдут из шаблона", [name for name in before if name not in after]),
        ("Изменятся", [name for name in after if name in before and after[name] != before[name]]),
    ):
        if names:
            result.append(f"{label}: {', '.join(names)}.")
    if len(result) == 1:
        result.append("Состав и параметры не меняются; обновится запись шаблона.")
    result.append("Уже размещённые копии не изменятся.")
    return "\n".join(result)


class GroupCompareChoice(simpledialog.Dialog):
    def __init__(self, parent, source, names):
        self.source, self.names = source, tuple(names)
        super().__init__(parent, "Сравнить шаблоны")

    def body(self, master):
        ttk.Label(master, text=f"Сравнить {self.source} с:").pack(anchor="w", pady=5)
        self.target = ttk.Combobox(master, values=self.names, state="readonly")
        self.target.current(0)
        self.target.pack(fill="x")
        return self.target

    def validate(self):
        target = self.target.get()
        if target not in self.names:
            return False
        self.result = target
        return True


def group_comparison_text(report):
    labels = {"position":"Позиция XYZ","yawDegrees":"Поворот Y","scale":"Масштаб",
              "model":"Модель","material":"Материал","clip":"Анимация"}
    def display(value):
        if value is None:
            return chr(0x2014)
        if isinstance(value, list):
            return "(" + ", ".join(display(item) for item in value) + ")"
        return f"{value:.8g}" if isinstance(value, float) else str(value)

    lines = [f"{report['source']} → {report['target']}",
             f"Точка привязки: {report['sourceAnchor']} → {report['targetAnchor']}."]
    if report["added"]:
        lines.append("Добавлены: " + ", ".join(report["added"]))
    if report["removed"]:
        lines.append("Убраны: " + ", ".join(report["removed"]))
    if report["orderChanged"]:
        lines.append("Изменился порядок общих объектов.")
    for change in report["changed"]:
        lines.extend(("", change["object"]))
        for key,(old,new) in change["fields"].items():
            before, after = display(old), display(new)
            lines.append(f"  {labels.get(key,key)}: {before} → {after}")
    if not any(report[k] for k in ("added","removed","changed","orderChanged")):
        lines.append("Состав и параметры совпадают.")
    return "\n".join(lines)


class ReadOnlyTextReport(simpledialog.Dialog):
    def __init__(self, parent, title, content, *, placement_items=None):
        self.content = content
        self.placement_items = placement_items
        previous = parent.grab_current()
        try:
            super().__init__(parent, title)
        finally:
            # Nested preview should return control to the still-open
            # placement dialog, not make the main window active.
            if previous is not None:
                try:
                    if previous.winfo_exists():
                        previous.grab_set()
                except tk.TclError:
                    pass

    def body(self, master):
        search = None
        if self.placement_items is not None:
            bar = ttk.Frame(master)
            bar.pack(fill="x", pady=(0, 6))
            self.query = tk.StringVar(master=bar)
            ttk.Label(bar, text="ID объекта или модель").pack(side="left", padx=(0, 5))
            search = ttk.Entry(bar, textvariable=self.query)
            search.pack(side="left", fill="x", expand=True)
            ttk.Button(bar, text="Очистить", command=lambda: self.query.set("")).pack(side="right", padx=(5, 0))

            def focus_search(_event=None):
                search.focus_set()
                search.select_range(0, "end")
                return "break"

            self.bind("<Control-f>", focus_search)
        text = tk.Text(master, width=76, height=18, wrap="word")
        scroll = ttk.Scrollbar(master, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        text.insert("1.0", self.content)
        text.configure(state="disabled")
        if search is not None:
            self.query.trace_add("write", lambda *_args: self.render_placement_filter(text))
            return search
        return text

    def render_placement_filter(self, text):
        query = self.query.get()
        visible = filter_placement_preview(self.placement_items, query)
        # Filtering changes only the report. The dialog's immutable reviewed
        # objects still go unchanged to the guarded placement commit.
        content = (group_placement_text(visible, total=len(self.placement_items))
                   if query.strip() else self.content)
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.insert("1.0", content)
        text.configure(state="disabled")
        text.yview_moveto(0)
        return visible

    def buttonbox(self):
        ttk.Button(self, text="Закрыть", command=self.cancel).pack(pady=5)
        self.bind("<Return>", self.cancel)
        self.bind("<Escape>", self.cancel)


class GroupCompareReport(ReadOnlyTextReport):
    def __init__(self, parent, report):
        super().__init__(parent, "Различия шаблонов", group_comparison_text(report))


def group_placement_requests(pose):
    if isinstance(pose, GroupRow):
        return pose.placements()
    xyz, yaw, scale = pose
    return ((None, xyz, yaw, scale),)


def filter_placement_preview(items, query):
    tokens = query.casefold().split()
    if not tokens:
        return items
    return tuple(item for item in items
                 if all(term in f"{item.id} {item.model}".casefold() for term in tokens))


def group_placement_text(items, *, total=None):
    if total is None:
        lines = [f"Новых объектов: {len(items)}. Сцена ещё не изменена."]
    else:
        lines = [f"Показано {len(items)} из {total}. Фильтр не меняет размещение."]
    for item in items:
        pose = f"XYZ ({item.x:.8g}, {item.y:.8g}, {item.z:.8g}); Y {item.yaw:.8g}°; масштаб {item.scale:.8g}"
        lines.extend(("", f"{item.id}: {pose}", f"Модель: {item.model}"))
        if item.material:
            lines.append(f"Материал: {item.material}")
        if item.clip:
            lines.append(f"Анимация: {item.clip}")
    return "\n".join(lines)


class AlignmentDialog(SceneMemberDialog):
    """Align the selected objects by one axis, keeping the anchor fixed."""

    accept_label = "Выровнять"

    def __init__(self, parent, names, selected):
        super().__init__(parent, names, selected, "Выровнять объекты")

    def body(self, master):
        ttk.Label(master, text="Ось выравнивания (Y — высота)").pack(anchor="w")
        self.axis = ttk.Combobox(master, values=("X", "Y", "Z"), state="readonly")
        self.axis.set("Y")
        self.axis.pack(fill="x")
        self.member_fields(master, "Опорный объект (не перемещается)")
        return self.axis

    def validate(self):
        anchor, *targets = self.chosen_members()
        if not targets:
            messagebox.showerror("Выравнивание", "Выберите хотя бы один объект кроме опорного.", parent=self)
            return False
        self.result = (anchor, targets, self.axis.get().lower())
        return True


class TranslationDialog(SceneMemberDialog):
    """Move any set of scene objects without changing the layout within that set."""

    accept_label = "Сместить"

    def __init__(self, parent, names, selected, grid):
        self.grid = grid
        super().__init__(parent, names, selected, "Сместить объекты")

    def body(self, master):
        ttk.Label(master, text="Одинаковое смещение в мировых координатах").pack(anchor="w")
        row = ttk.Frame(master)
        row.pack(fill="x", pady=(5, 0))
        self.offset_fields = []
        for axis in "XYZ":
            ttk.Label(row, text=axis).pack(side="left", padx=(0, 3))
            field = ttk.Entry(row, width=8)
            field.insert(0, "0")
            field.pack(side="left", padx=(0, 6))
            self.offset_fields.append(field)
        self.use_grid = tk.BooleanVar(master, value=False)
        if self.grid > 0:
            ttk.Checkbutton(master, text=f"Привязать смещение к сетке ({self.grid:g})",
                            variable=self.use_grid).pack(anchor="w", pady=(4, 0))
        self.member_fields(master)
        self.members.selection_set(self.names.index(self.selected))
        ttk.Button(master, text="Выбрать все", command=lambda: self.members.selection_set(0, "end")).pack(
            anchor="w", pady=(3, 0))
        return self.offset_fields[0]

    def validate(self):
        names = tuple(self.names[i] for i in self.members.curselection())
        try:
            offset = tuple(float(field.get().strip().replace(",", ".")) for field in self.offset_fields)
        except ValueError:
            offset = ()
        if not names or len(offset) != 3 or any(not -2000 <= n <= 2000 for n in offset):
            messagebox.showerror("Сместить объекты", "Выберите объекты и укажите конечные смещения XYZ от −2000 до 2000.",
                                 parent=self)
            return False
        self.result = (names, offset, self.grid if self.use_grid.get() else 0.0)
        return True


class RotationDialog(SceneMemberDialog):
    """Rotate scene members horizontally around an unchanged scene object."""

    accept_label = "Повернуть"

    def __init__(self, parent, names, selected, angle_step):
        self.angle_step = angle_step
        super().__init__(parent, names, selected, "Повернуть группу")

    def body(self, master):
        ttk.Label(master, text="Поворот вокруг мировой оси Y (градусы)").pack(anchor="w")
        self.degrees = ttk.Entry(master)
        self.degrees.insert(0, "90")
        self.degrees.pack(fill="x")
        self.use_snap = tk.BooleanVar(master, value=False)
        if self.angle_step > 0:
            ttk.Checkbutton(master, text=f"Привязать угол ({self.angle_step:g}°)",
                            variable=self.use_snap).pack(anchor="w", pady=(4, 0))
        self.member_fields(master, "Точка вращения (останется на месте)")
        ttk.Button(master, text="Выбрать все", command=lambda: self.members.selection_set(0, "end")).pack(
            anchor="w", pady=(3, 0))
        return self.degrees

    def validate(self):
        anchor, *names = self.chosen_members()
        try:
            degrees = float(self.degrees.get().strip().replace(",", "."))
        except ValueError:
            degrees = float("nan")
        if not names or not -3600 <= degrees <= 3600:
            messagebox.showerror("Повернуть группу", "Выберите объекты и укажите угол от −3600 до 3600.",
                                 parent=self)
            return False
        self.result = (anchor, tuple(names), degrees, self.angle_step if self.use_snap.get() else 0.0)
        return True


class GroupScaleDialog(SceneMemberDialog):
    """Scale scene composition without cloning assets or moving the pivot."""

    accept_label = "Применить"

    def __init__(self, parent, names, selected):
        super().__init__(parent, names, selected, "Масштабировать группу")

    def body(self, master):
        ttk.Label(master, text="Множитель для XYZ (1 — без изменений)").pack(anchor="w")
        self.factor = ttk.Entry(master)
        self.factor.insert(0, "1")
        self.factor.pack(fill="x")
        self.positions_only = tk.BooleanVar(master, value=False)
        ttk.Checkbutton(master, text="Только расстояния, не размеры моделей",
                        variable=self.positions_only).pack(anchor="w", pady=(4, 0))
        self.member_fields(master, "Точка масштаба (останется на месте)")
        ttk.Button(master, text="Выбрать все", command=lambda: self.members.selection_set(0, "end")).pack(
            anchor="w", pady=(3, 0))
        return self.factor

    def validate(self):
        anchor, *names = self.chosen_members()
        try:
            factor = float(self.factor.get().strip().replace(",", "."))
        except ValueError:
            factor = float("nan")
        if not names or not MIN_SCALE <= factor <= MAX_SCALE:
            messagebox.showerror("Масштабировать группу",
                                 f"Выберите объекты и укажите множитель от {MIN_SCALE:g} до {MAX_SCALE:g}.",
                                 parent=self)
            return False
        self.result = (anchor, tuple(names), factor, self.positions_only.get())
        return True


class DistributionDialog(SceneMemberDialog):
    """Choose objects to distribute between their current extremes."""

    accept_label = "Распределить"

    def __init__(self, parent, names, selected):
        super().__init__(parent, names, selected, "Равные интервалы")

    def body(self, master):
        ttk.Label(master, text="Ось (крайние объекты останутся на месте)").pack(anchor="w")
        self.axis = ttk.Combobox(master, values=("X", "Y", "Z"), state="readonly")
        self.axis.set("X")
        self.axis.pack(fill="x")
        self.member_fields(master)
        self.members.selection_set(self.names.index(self.selected))
        return self.axis

    def validate(self):
        names = tuple(self.names[i] for i in self.members.curselection())
        if len(names) < 3:
            messagebox.showerror("Равные интервалы", "Выберите не меньше трёх объектов.", parent=self)
            return False
        self.result = (names, self.axis.get().lower())
        return True


class LinearArrayDialog(simpledialog.Dialog):
    """Specify the number of copies and their world-space offset."""

    def __init__(self, parent, source, remaining):
        self.source, self.remaining = source, remaining
        super().__init__(parent, "Линейный массив")

    def body(self, master):
        ttk.Label(master, text=f"Объект: {self.source} · доступно копий: {self.remaining}").grid(
            row=0, columnspan=2, sticky="w")
        self.entries = []
        for i, (label, default) in enumerate(zip(
            ("Количество новых копий", "Шаг X", "Шаг Y", "Шаг Z"),
            (str(min(3, self.remaining)), "1", "0", "0")), 1
        ):
            ttk.Label(master, text=label).grid(row=i, column=0, sticky="w", padx=5)
            entry = ttk.Entry(master, width=13)
            entry.insert(0, default)
            entry.grid(row=i, column=1, padx=5, pady=2)
            self.entries.append(entry)
        return self.entries[0]

    def validate(self):
        try:
            count = int(self.entries[0].get().strip())
            step = tuple(float(entry.get().strip().replace(",", ".")) for entry in self.entries[1:])
            validate_array_parameters(count, step, self.remaining)
        except ProjectError as error:
            messagebox.showerror("Линейный массив", str(error), parent=self)
            return False
        except ValueError:
            messagebox.showerror("Линейный массив", "Укажите целое число копий и числовой шаг.", parent=self)
            return False
        self.result = (count, step)
        return True


class SceneReportDialog(simpledialog.Dialog):
    """Show every blocker and return an object ID for editor navigation."""

    def __init__(self, parent, issues, *, title="Проверка сцены", summary=None):
        self.issues = tuple(issues)
        self.summary = summary if summary is not None else f"Проблем: {len(self.issues)}. Экспорт пока недоступен."
        super().__init__(parent, title)

    def body(self, master):
        ttk.Label(master, text=self.summary, wraplength=535, justify="left").pack(anchor="w", pady=(0, 6))
        rows = ttk.Frame(master)
        rows.pack(fill="both", expand=True)
        self.rows = ttk.Treeview(rows, columns=("owner", "resource"), show="headings", selectmode="browse", height=10)
        self.rows.heading("owner", text="Привязка")
        self.rows.heading("resource", text="Ресурс")
        self.rows.column("owner", width=150, stretch=False)
        self.rows.column("resource", width=390)
        scroll = ttk.Scrollbar(rows, orient="vertical", command=self.rows.yview)
        self.rows.configure(yscrollcommand=scroll.set)
        self.rows.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        for i, issue in enumerate(self.issues):
            self.rows.insert("", "end", iid=str(i), values=(scene_issue_owner(issue), issue["resource"]))
        self.details = tk.StringVar()
        ttk.Label(master, textvariable=self.details, wraplength=535, justify="left").pack(anchor="w", pady=(8, 0))
        self.rows.bind("<<TreeviewSelect>>", self.show_issue)
        self.rows.bind("<Double-Button-1>", self.go_row)
        return self.rows

    def buttonbox(self):
        row = ttk.Frame(self, padding=6)
        self.jump = ttk.Button(row, text="К объекту", command=self.ok, state="disabled")
        self.jump.pack(side="left", padx=5)
        ttk.Button(row, text="Закрыть", command=self.cancel).pack(side="left", padx=5)
        row.pack()
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)
        if self.issues:
            self.rows.selection_set("0")
            self.rows.focus("0")
            self.show_issue()

    def selected_issue(self):
        row = self.rows.selection()
        return self.issues[int(row[0])] if row else None

    def show_issue(self, _event=None):
        issue = self.selected_issue()
        if issue:
            self.details.set(f'{scene_issue_owner(issue)}\n{issue["resource"]}\n{issue["detail"]}')
        else:
            self.details.set("")
        self.jump.configure(state="normal" if issue and issue["object"] else "disabled")

    def go_row(self, event):
        row = self.rows.identify_row(event.y)
        if row:
            self.rows.selection_set(row)
            self.ok()

    def validate(self):
        issue = self.selected_issue()
        if issue and issue["object"]:
            self.result = issue
            return True
        return False


class GroupPlacementDialog(simpledialog.Dialog):
    """Edit the anchor transform; names are allocated from the live scene."""

    def __init__(self, parent, group, center, *, reference=None, preview_plan=None):
        self.group = group
        self.defaults = (*center, 0, 1)
        self.reference = reference
        self.preview_plan = preview_plan
        self.reviewed_pose = self.reviewed_items = None
        super().__init__(parent, "Точное размещение")

    def body(self, master):
        ttk.Label(master, text=f"Шаблон: {self.group}").grid(row=0, columnspan=2, sticky="w")
        self.entries = []
        for i, (label, value) in enumerate(zip(("X", "Y (высота)", "Z", "Поворот Y (°)", "Масштаб"), self.defaults), 1):
            ttk.Label(master, text=label).grid(row=i, column=0, sticky="w", padx=5)
            entry = ttk.Entry(master, width=15)
            entry.insert(0, f"{value:.8g}")
            entry.grid(row=i, column=1, padx=5, pady=2)
            self.entries.append(entry)
        self.row_entries = []
        for i, (label, initial) in enumerate((
                ("Экземпляров", "1"), ("Шаг по локальной X", "2")), 6):
            ttk.Label(master, text=label).grid(row=i, column=0, sticky="w", padx=5)
            entry = ttk.Entry(master, width=15)
            entry.insert(0, initial)
            entry.grid(row=i, column=1, padx=5, pady=2)
            self.row_entries.append(entry)
        ttk.Label(master, text="При 1 экземпляре шаг не используется.").grid(
            row=8, columnspan=2, sticky="w", padx=5, pady=(2, 0))
        if self.reference is not None:
            ttk.Button(master, text="Позиция и поворот выделенного объекта",
                       command=self.use_reference).grid(row=9, columnspan=2, sticky="ew", padx=5, pady=(6, 0))
            ttk.Label(master, text=f"Объект: {self.reference.id}").grid(
                row=10, columnspan=2, sticky="w", padx=5)
        if self.preview_plan is not None:
            ttk.Button(master, text="Предпросмотр размещения", command=self.show_placement_preview).grid(
                row=11, columnspan=2, sticky="ew", padx=5, pady=(6, 0))
        return self.entries[0]

    def show_placement_preview(self):
        pose = self.read_placement()
        if pose is None:
            return None
        try:
            items = self.preview_plan(pose)
        except (OSError, ValueError) as error:
            messagebox.showerror("Предпросмотр размещения", str(error), parent=self)
            return None
        ReadOnlyTextReport(self, "Предпросмотр размещения", group_placement_text(items),
                           placement_items=items)
        # Preview must not set self.result: closing the parent with Cancel
        # after a successful preview is still absolutely not acceptance.
        self.reviewed_pose, self.reviewed_items = pose, items
        return items

    def use_reference(self):
        # Copy only the pose, not scale or row settings. Use a round-trip
        # float representation so an exact anchor does not drift on paste.
        ref = self.reference
        for entry, value in zip(self.entries, (ref.x, ref.y, ref.z, ref.yaw)):
            entry.delete(0, "end")
            entry.insert(0, repr(value))

    def read_placement(self):
        try:
            values = tuple(float(entry.get().strip().replace(",", ".")) for entry in self.entries)
            x, y, z, yaw, scale = values
            # Reuse the scene's transform rules, including finite-value and scale bounds.
            parse_object(dict(id="anchor", model="anchor", position=[x, y, z], yawDegrees=yaw, scale=scale))
            result = ((x, y, z), yaw, scale)
            if getattr(self, "row_entries", None):
                copies, spacing = self.row_entries
                count = int(copies.get().strip())
                if count != 1:
                    result = GroupRow((x, y, z), yaw, scale, count,
                                      float(spacing.get().strip().replace(",", ".")))
                    # Validate input here; live scene capacity is checked at commit.
                    result.placements()
        except ProjectError as error:
            messagebox.showerror("Точное размещение", str(error), parent=self)
            return None
        except ValueError:
            messagebox.showerror("Точное размещение", "Введите числа во все поля.", parent=self)
            return None
        return result

    def validate(self):
        result = self.read_placement()
        if result is None:
            return False
        self.result = result
        return True


class EditorWindow:
    def __init__(self, root, release, launcher):
        self.root = root
        self.release = release
        self.launcher = launcher
        self.project = None
        self.godot_executable = None
        self.preview_directory = None
        self.preview_process = None
        self.d3d11_preview = None
        self.d3d11_viewer = Path(os.environ.get(
            "WINDSBAY_D3D11_VIEWER", self.release / "windsbay-d3d11-viewer.exe"))
        self.runtime_viewport = RuntimeViewport(self)
        self.recovery = SessionRecovery()
        self.recovery_written = set()
        self.recovery_error = None
        self.selection = None
        self.drag_origin = None
        self.screen_points = {}
        self.scale = 55.0
        self.plan_focus = None
        self.camera_center = (0.0, 0.0)
        self.view_center = (0.0, 0.0)
        self.status = tk.StringVar(value="Открой папку проекта или создай сцену из шаблона.")
        self.active_title = tk.StringVar(value="Проект не открыт")
        self.inspector_title = tk.StringVar(value="Объект не выбран")
        self.inspector_detail = tk.StringVar()
        self.transform_clipboard = None
        self.binding_model = tk.StringVar()
        self.binding_material = tk.StringVar()
        self.binding_clip = tk.StringVar()
        self.outliner_query = tk.StringVar()
        self.outliner_count = tk.StringVar(value="0 / 0")
        self.outliner_shown = 0
        self.outliner_total = 0
        self.values = [tk.StringVar() for _ in range(5)]
        self.snap_grid = tk.StringVar(value="0")
        self.snap_angle = tk.StringVar(value="0")
        self.snap_scale = tk.StringVar(value="0")
        self.model = tk.StringVar()
        root.title("WindsBay Editor")
        root.geometry("1180x730")
        root.minsize(1000, 630)
        root.configure(background=BACKGROUND)
        self.theme()
        self.build()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<FocusOut>", lambda _: root.after_idle(self.check_focus), add="+")
        root.after(80, self.observe_input_focus)
        for key, action in (
            ("<Control-o>", self.choose_project), ("<Control-s>", self.save),
            ("<Control-z>", self.undo), ("<Control-y>", self.redo)
        ):
            root.bind(key, lambda _, callback=action: self.invoke(callback))
        self.refresh()

    def theme(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=BACKGROUND, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("TFrame", background=BACKGROUND)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
        style.configure("Muted.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Status.TLabel", background=BACKGROUND, foreground=MUTED)
        style.configure("Title.TLabel", background=BACKGROUND, foreground=TEXT, font=("Segoe UI", 18, "bold"))
        style.configure("Heading.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 11, "bold"))
        style.configure("TButton", background=INPUT, foreground=TEXT, borderwidth=0, padding=(9, 6))
        style.map("TButton", background=[("active", "#345063")], foreground=[("disabled", MUTED)])
        style.configure("Primary.TButton", background=ACCENT, foreground="#112321")
        style.map("Primary.TButton", background=[("active", "#a4eee2")], foreground=[("disabled", "#446661")])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                        rowheight=27, borderwidth=0)
        style.map("Treeview", background=[("selected", "#314c5b")], foreground=[("selected", TEXT)])
        style.configure("TEntry", fieldbackground=INPUT, foreground=TEXT, insertcolor=TEXT, padding=5)
        style.configure("TCombobox", fieldbackground=INPUT, foreground=TEXT, padding=4)
        style.map("TCombobox", fieldbackground=[("readonly", INPUT)], foreground=[("readonly", TEXT)])
        style.configure("TNotebook", background=PANEL, borderwidth=0)
        style.configure("TNotebook.Tab", background=INPUT, foreground=MUTED, padding=(6, 8))
        style.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", ACCENT)])

    def button(self, parent, label, action, primary=False):
        return ttk.Button(parent, text=label, command=lambda: self.invoke(action),
                          style="Primary.TButton" if primary else "TButton")

    def build(self):
        head = ttk.Frame(self.root, padding=(17, 12, 17, 0))
        head.pack(fill="x")
        ttk.Label(head, text="WindsBay Editor", style="Title.TLabel").pack(side="left")
        ttk.Label(head, textvariable=self.active_title, style="Status.TLabel", padding=(16, 5)).pack(side="left")
        tools = ttk.Frame(self.root, padding=(17, 11, 17, 11))
        tools.pack(fill="x")
        for label, callback in (
            ("Открыть…", self.choose_project), ("Новый…", self.choose_new),
            ("Расширение…", self.choose_extension), ("Сохранить", self.save),
            ("Отменить", self.undo), ("Повторить", self.redo), ("Перечитать", self.reload_project),
        ):
            self.button(tools, label, callback).pack(side="left", padx=(0, 6))
        self.button(tools, "Запуск", self.preview, primary=True).pack(side="right")
        self.button(tools, "Экспорт ZIP…", self.choose_export).pack(side="right", padx=(0, 7))
        godot_button = ttk.Menubutton(tools, text="Godot")
        godot_menu = tk.Menu(godot_button, tearoff=False)
        for label, action in (("Подготовить и открыть…", self.choose_godot_prepare),
                              ("Открыть подготовленную сцену…", self.choose_godot_open),
                              ("Перенести расстановку в копию…", self.choose_godot_apply),
                              ("Импортировать материал GLB…", self.choose_godot_material),
                              ("Выбрать приложение Godot…", lambda: self.select_godot(reselect=True))):
            godot_menu.add_command(label=label, command=lambda callback=action: self.invoke(callback))
        godot_button.configure(menu=godot_menu)
        godot_button.pack(side="left")
        self.button(tools, "\u0421\u0432\u0435\u0442\u2026", self.choose_lighting).pack(side="left", padx=(6, 0))
        camera_button = ttk.Menubutton(tools, text="\u041a\u0430\u043c\u0435\u0440\u0430")
        camera_menu = tk.Menu(camera_button, tearoff=False)
        camera_menu.add_command(label="\u0421\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u0442\u0435\u043a\u0443\u0449\u0438\u0439 \u0440\u0430\u043a\u0443\u0440\u0441 \u043a\u0430\u043a \u0441\u0442\u0430\u0440\u0442\u043e\u0432\u044b\u0439",
                                command=lambda: self.invoke(self.save_start_camera))
        camera_menu.add_command(label="\u041e\u0442\u043a\u0440\u044b\u0442\u044c \u0441\u0442\u0430\u0440\u0442\u043e\u0432\u044b\u0439 \u0440\u0430\u043a\u0443\u0440\u0441",
                                command=lambda: self.invoke(self.restore_start_camera))
        camera_button.configure(menu=camera_menu)
        camera_button.pack(side="left", padx=(6, 0))
        self.button(tools, "NPC…", self.choose_npc_actions).pack(side="left", padx=(6, 0))

        body = ttk.Frame(self.root, padding=(17, 0, 17, 0))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        left = ttk.Frame(body, style="Panel.TFrame", padding=(10, 10), width=230)
        left.grid(row=0, column=0, sticky="ns")
        left.pack_propagate(False)
        tabs = ttk.Notebook(left)
        tabs.pack(fill="both", expand=True)
        hierarchy = ttk.Frame(tabs, style="Panel.TFrame")
        assets = ttk.Frame(tabs, style="Panel.TFrame")
        self.authoring_tabs, self.hierarchy_tab, self.assets_tab = tabs, hierarchy, assets
        self.create_group_button = self.button(hierarchy, "Сохранить шаблон…", self.choose_create_group)
        self.create_group_button.pack(fill="x", pady=(5, 0))
        tabs.add(hierarchy, text="Иерархия")
        tabs.add(assets, text="Ресурсы")
        ttk.Label(hierarchy, text="Поиск по сцене").pack(anchor="w", pady=(8, 0))
        outliner_search = ttk.Entry(hierarchy, textvariable=self.outliner_query)
        outliner_search.pack(fill="x")
        outliner_search.bind("<Escape>", lambda _: self.outliner_query.set(""))
        ttk.Label(hierarchy, textvariable=self.outliner_count).pack(anchor="w")
        self.outliner_query.trace_add("write", lambda *_: self.refresh_outliner())
        self.tree = ttk.Treeview(hierarchy, show="tree", selectmode="browse")
        self.tree.pack(fill="both", expand=True, pady=(8, 0))
        self.tree.bind("<<TreeviewSelect>>", self.pick_tree)
        self.tree.bind("<KeyPress-f>", self.focus_hotkey)
        self.tree.bind("<KeyPress-F>", self.focus_hotkey)
        self.resource_browser = ResourceBrowser(assets, on_drop=self.drop_resource, on_assign=self.assign_resource,
                                                on_reimport=self.reimport_resource, on_import=self.choose_import_glb,
                                                on_place_group=self.choose_place_group,
                                                on_find_uses=self.find_resource_uses,
                                                on_update_group=self.choose_update_group,
                                                on_restore_group=self.choose_restore_group,
                                                can_restore_group=self.can_restore_group,
                                                on_group_variant=self.choose_group_variant,
                                                on_group_compare=self.choose_group_comparison)
        self.resource_browser.pack(fill="both", expand=True)
        self.button(assets, "Проверить сцену", self.choose_check_scene).pack(fill="x", pady=(1, 4))

        viewport = ttk.Frame(body, style="Panel.TFrame", padding=(0, 0))
        viewport.grid(row=0, column=1, sticky="nsew", padx=8)
        view_tools = ttk.Frame(viewport, style="Panel.TFrame", padding=(8, 5))
        view_tools.pack(fill="x")
        self.button(view_tools, "План / 3D", self.runtime_viewport.toggle).pack(side="left")
        self.button(view_tools, "Фокус (F)", self.focus_selected).pack(side="left", padx=(5, 0))
        self.button(view_tools, "Весь план", self.clear_plan_focus).pack(side="left", padx=(5, 0))

        self.button(view_tools, "Обновить кадр", self.refresh_runtime_view).pack(side="left", padx=5)
        self.button(view_tools, "Direct3D 11", self.choose_d3d11).pack(side="left")
        self.button(view_tools, "Диагностика", self.show_runtime_info).pack(side="left", padx=(5, 0))
        self.canvas = tk.Canvas(viewport, background=BACKGROUND, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True, padx=1, pady=(0, 1))
        self.canvas.bind("<KeyPress-f>", self.focus_hotkey)
        self.canvas.bind("<KeyPress-F>", self.focus_hotkey)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release_drag)
        self.canvas.bind("<MouseWheel>", self.runtime_viewport.wheel)
        self.canvas.bind("<ButtonPress-3>", self.runtime_viewport.start_orbit)
        self.canvas.bind("<ButtonRelease-3>", lambda event: self.invoke(lambda: self.runtime_viewport.end_orbit(event)))

        inspector = ttk.Frame(body, style="Panel.TFrame", width=250)
        inspector.grid(row=0, column=2, sticky="ns")
        inspector.pack_propagate(False)
        scroll = ttk.Scrollbar(inspector, orient="vertical")
        scroll.pack(side="right", fill="y")
        inspector_canvas = tk.Canvas(inspector, highlightthickness=0, yscrollcommand=scroll.set)
        inspector_canvas.pack(side="left", fill="both", expand=True)
        scroll.configure(command=inspector_canvas.yview)
        right = ttk.Frame(inspector_canvas, style="Panel.TFrame", padding=(11, 9))
        window = inspector_canvas.create_window(0, 0, window=right, anchor="nw")
        inspector_canvas.configure(background=ttk.Style(self.root).lookup("Panel.TFrame", "background"))
        inspector_canvas.bind("<Configure>", lambda event: inspector_canvas.itemconfigure(window, width=event.width))
        right.bind("<Configure>", lambda _: inspector_canvas.configure(scrollregion=inspector_canvas.bbox(window)))
        ttk.Label(right, text="Свойства", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(right, textvariable=self.inspector_title, style="Panel.TLabel",
                  wraplength=205).pack(anchor="w", pady=(10, 2))
        ttk.Label(right, textvariable=self.inspector_detail, style="Muted.TLabel",
                  wraplength=205).pack(anchor="w", pady=(0, 6))
        transform = ttk.Frame(right, style="Panel.TFrame")
        transform.pack(fill="x")
        transform.columnconfigure(1, weight=1)
        self.fields = []
        for row, label in enumerate(("X, м", "Y, м", "Z, м", "Поворот, °", "Масштаб")):
            ttk.Label(transform, text=label, style="Muted.TLabel").grid(row=row, column=0, sticky="w", pady=2)
            entry = ttk.Entry(transform, textvariable=self.values[row], width=11)
            entry.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=2)
            entry.bind("<Return>", lambda _: self.invoke(self.apply_transform))
            self.fields.append(entry)
        snap = ttk.LabelFrame(right, text="Шаг привязки")
        snap.pack(fill="x", pady=(8, 4))
        for column, (label, value) in enumerate((("Сетка, м", self.snap_grid), ("Угол, °", self.snap_angle),
                                                  ("Масштаб", self.snap_scale))):
            snap.columnconfigure(column, weight=1)
            ttk.Label(snap, text=label).grid(row=0, column=column, sticky="w", padx=4)
            ttk.Entry(snap, textvariable=value, width=5).grid(row=1, column=column, sticky="ew", padx=4, pady=(1, 3))
        self.apply_button = self.button(right, "Применить трансформацию", self.apply_transform)
        self.apply_button.pack(fill="x", pady=(4, 4))
        # Keep transform commands separate from the text-field clipboard.
        self.transform_actions = ttk.Menubutton(right, text="Копирование и сброс…")
        self.transform_menu = tk.Menu(self.transform_actions, tearoff=False)
        for label, action in (
            ("Копировать применённую трансформацию", self.copy_transform),
            ("Вставить всё", self.paste_transform),
            ("Вставить только положение", lambda: self.paste_transform("position")),
            ("Вставить только поворот и масштаб", lambda: self.paste_transform("orientation")),
            ("Сбросить поворот и масштаб", self.reset_orientation),
            ("Выровнять объекты по оси…", self.choose_align_objects),
            ("Равные интервалы по оси…", self.choose_distribute_objects),
            ("Линейный массив…", self.choose_linear_array),
            ("Сместить объекты…", self.choose_translate_objects),
            ("Повернуть группу…", self.choose_rotate_objects),
            ("Масштабировать группу…", self.choose_scale_objects),
        ):
            self.transform_menu.add_command(label=label, command=lambda callback=action: self.invoke(callback))
        self.transform_actions.configure(menu=self.transform_menu)
        self.transform_actions.pack(fill="x", pady=(0, 4))
        self.duplicate_button = self.button(right, "Дублировать", self.duplicate_selected)
        self.duplicate_button.pack(fill="x", pady=(0, 7))
        bindings = ttk.LabelFrame(right, text="Ресурсы объекта")
        bindings.pack(fill="x", pady=(3, 7))
        bindings.columnconfigure(1, weight=1)
        self.binding_fields = {}
        self.binding_locate_buttons = {}
        for row, (kind, label, value) in enumerate((
            ("model", "Модель GM", self.binding_model),
            ("material", "Материал", self.binding_material),
            ("clip", "Клип", self.binding_clip),
        )):
            ttk.Label(bindings, text=label).grid(row=row, column=0, sticky="w", padx=4)
            combo = ttk.Combobox(bindings, textvariable=value, width=12, state="disabled")
            combo.grid(row=row, column=1, sticky="ew", padx=(3, 4), pady=2)
            self.binding_fields[kind] = combo
            locate = ttk.Button(bindings, text="Найти", width=5, state="disabled",
                                command=lambda slot=kind: self.invoke(lambda: self.locate_binding(slot)))
            locate.grid(row=row, column=2, sticky="e", padx=(0, 4))
            self.binding_locate_buttons[kind] = locate
        self.binding_button = self.button(bindings, "Применить ресурсы", self.apply_inspector_bindings)
        self.binding_button.grid(row=3, column=0, columnspan=3, sticky="ew", padx=4, pady=4)
        ttk.Label(right, text="Размещение", style="Heading.TLabel").pack(anchor="w")
        self.models = ttk.Combobox(right, textvariable=self.model, state="readonly")
        self.models.pack(fill="x", pady=(8, 7))
        self.add_button = self.button(right, "Добавить объект…", self.choose_add)
        self.add_button.pack(fill="x")
        # NPC authoring reuses the scrollable Inspector, not another window.
        self.npc_actions_container=ttk.LabelFrame(right,text="Действия NPC")
        self.npc_actions_container.pack(fill="x",pady=(8,0))
        self.npc_actions_canvas=inspector_canvas
        self.npc_actions_panel=None
        self.button(self.npc_actions_container,"Показать действия NPC",self.choose_npc_actions).pack(fill="x")

        ttk.Label(self.root, textvariable=self.status, style="Status.TLabel",
                  padding=(17, 11)).pack(fill="x")

    def invoke(self, action):
        try:
            return action()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.status.set(str(error))
            messagebox.showerror("WindsBay Editor", str(error), parent=self.root)
            return None

    def cancel_gestures(self):
        # WB-RM-1802: never finish an old drag after Alt-Tab or in another scene.
        self.drag_origin = None
        self.runtime_viewport.orbit_x = None
        self.resource_browser.drag_origin = None
        self.canvas.delete("drag")

    def observe_input_focus(self):
        # Windows can lose mouse capture without a Tk FocusOut for this widget.
        if (self.drag_origin is not None or self.runtime_viewport.orbit_x is not None or
                self.resource_browser.drag_origin is not None):
            self.check_focus()
        self.root.after(80, self.observe_input_focus)

    def check_focus(self):
        if self.root.focus_displayof() is None:
            self.cancel_gestures()
            self.write_recovery()

    def write_recovery(self):
        if self.project is None:
            return
        try:
            if self.project.dirty:
                self.recovery.snapshot(self.project, self.selection)
                self.recovery_written.add(self.project.root)
            elif self.project.root in self.recovery_written:
                # An undo back to the saved scene discards only this session's own snapshot.
                self.recovery.forget(self.project)
                self.recovery_written.discard(self.project.root)
            self.recovery_error = None
        except (OSError, ValueError) as error:
            self.recovery_error = str(error)

    def discard_recovery(self, project):
        if project is None:
            return
        try:
            self.recovery.forget(project)
            self.recovery_written.discard(project.root)
        except (OSError, ValueError) as error:
            self.recovery_error = str(error)

    def recover_project(self):
        try:
            data = self.recovery.load(self.project)
        except (OSError, ValueError) as error:
            return str(error)
        if data and messagebox.askyesno("Восстановление сцены",
                                       "Вернуть несохранённые изменения в редактор? Файл сцены не будет перезаписан.",
                                       parent=self.root):
            objects, self.selection = data
            self.project.change(objects)
            return "Несохранённые изменения восстановлены в редакторе. Сохрани их, чтобы обновить сцену."
        return None

    def ask_dirty(self):
        if self.project and self.project.dirty:
            return messagebox.askyesno("Изменения сцены", "Закрыть сцену без сохранения?", parent=self.root)
        return True

    def close(self):
        if self.ask_dirty():
            if self.project and self.project.dirty:
                self.discard_recovery(self.project)
            if self.d3d11_preview is not None:
                process, workspace = self.d3d11_preview
                if process.poll() is None:
                    process.terminate()
                    process.wait()
                workspace.cleanup()
            self.root.destroy()

    def choose_project(self):
        path = filedialog.askdirectory(parent=self.root, title="Папка с windsbay.project.json")
        if path and self.ask_dirty():
            self.open_project(path)

    def choose_npc_actions(self):
        from npc_actions_ui import NpcActionsPanel
        project=self.current()
        project.require_editable()
        if project.dirty:
            raise ProjectError("Сохраните сцену перед настройкой действий NPC.")
        def check_editor():
            current=self.current()
            if current.root!=project.root or current.dirty:
                raise ProjectError("Сохраните текущую сцену перед изменением действий.")

        if self.npc_actions_panel is None:
            self.npc_actions_panel=NpcActionsPanel(self.npc_actions_container,project,
                self.close_npc_actions,lambda: self.invoke(self.preview),self.selection,check_editor)
            self.npc_actions_panel.pack(fill="both",expand=True)
        self.npc_actions_panel.selected_object=self.selection
        self.npc_actions_canvas.after_idle(lambda: self.npc_actions_canvas.yview_moveto(1))

    def close_npc_actions(self):
        if self.npc_actions_panel is not None:
            self.npc_actions_panel.destroy()
            self.npc_actions_panel=None

    def save_start_camera(self):
        from scene_camera import configure_start_camera
        project = self.current()
        viewport = self.runtime_viewport
        if not viewport.active or viewport.busy or viewport.image is None or viewport.scene_key != viewport.key():
            raise ProjectError("\u0421\u043d\u0430\u0447\u0430\u043b\u0430 \u043f\u043e\u043b\u0443\u0447\u0438\u0442\u0435 \u0430\u043a\u0442\u0443\u0430\u043b\u044c\u043d\u044b\u0439 \u043a\u0430\u0434\u0440 D3D11.")
        camera = viewport.frame_camera
        # The shown frame, not pending pointer or wheel state, becomes the scene camera.
        configure_start_camera(project, dict(position=[camera.x, camera.y, camera.z],
            pitchDegrees=math.degrees(camera.pitch), yawDegrees=math.degrees(math.remainder(camera.yaw, math.tau)),
            distance=camera.distance))
        self.status.set("\u0421\u0442\u0430\u0440\u0442\u043e\u0432\u044b\u0439 \u0440\u0430\u043a\u0443\u0440\u0441 \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d.")

    def restore_start_camera(self):
        from scene_camera import read_start_camera
        from runtime_viewport import ViewCamera
        project = self.current()
        project.require_editable()
        viewport = self.runtime_viewport
        if viewport.busy:
            raise ProjectError("\u0414\u043e\u0436\u0434\u0438\u0442\u0435\u0441\u044c \u043a\u0430\u0434\u0440\u0430 D3D11.")
        data = read_start_camera(project.root)
        prior = viewport.camera
        viewport.camera = ViewCamera(*data["position"], math.radians(data["pitchDegrees"]),
                                     math.radians(data["yawDegrees"]), data["distance"]) if data else ViewCamera()
        try:
            if viewport.active:
                viewport.refresh()
            else:
                viewport.activate(reuse=False)
        except Exception:
            viewport.camera = prior
            raise

    def apply_scene_lighting(self, project, profile, current, expected_bytes, features):
        from scene_lighting import FEATURES, configure_lighting
        if self.project is not project:
            raise ProjectError("The lighting dialog belongs to a different project.")
        if self.runtime_viewport.busy:
            raise ProjectError("D3D11: wait for the current capture before changing lighting.")
        advanced = {}
        if current is not None and ("sunDirection" in current or "pointLight" in current):
            if profile == "legacy" or any(features[key] for key in FEATURES):
                raise ProjectError("Remove authored sun/point light explicitly before choosing an incompatible profile.")
            if "sunDirection" in current:
                advanced["sun_direction"] = current["sunDirection"]
            if "pointLight" in current:
                point = current["pointLight"]
                advanced["point_light"] = [*point["position"], point["radius"],
                                           *point["linearRgb"], point["intensity"]]
        return configure_lighting(project, profile, expected_bytes=expected_bytes,
                                  record_history=True, **features, **advanced)

    def choose_lighting(self):
        from scene_lighting import PROFILES, read_lighting_snapshot
        if self.project is None:
            return
        self.project.require_editable()
        if self.runtime_viewport.busy:
            raise ValueError("D3D11: wait for the current capture before changing lighting.")
        project = self.project
        current, expected_bytes = read_lighting_snapshot(project.root)
        dialog = tk.Toplevel(self.root)
        dialog.title("\u041e\u0441\u0432\u0435\u0449\u0435\u043d\u0438\u0435 D3D11")
        dialog.transient(self.root)
        panel = ttk.Frame(dialog, padding=16)
        panel.pack(fill="both", expand=True)
        profile = tk.StringVar(dialog, value=current["profile"] if current else "legacy")
        ttk.Label(panel, text=("\u041d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438 \u0438\u0437 engine.ini"
                               if current is None else "\u041f\u0440\u043e\u0444\u0438\u043b\u044c \u0441\u0446\u0435\u043d\u044b")).pack(anchor="w")
        combo = ttk.Combobox(panel, textvariable=profile, values=PROFILES, state="readonly")
        combo.pack(fill="x", pady=(4, 8))
        check = {}
        for key, label in (("sunShadows", "\u0421\u043e\u043b\u043d\u0435\u0447\u043d\u044b\u0435 \u0442\u0435\u043d\u0438"),
                           ("contactShadows", "\u041a\u043e\u043d\u0442\u0430\u043a\u0442\u043d\u044b\u0435 \u0442\u0435\u043d\u0438"),
                           ("harborWater", "\u0412\u043e\u0434\u0430"),
                           ("harborShore", "\u041f\u0440\u0438\u0431\u0440\u0435\u0436\u043d\u0430\u044f \u0437\u043e\u043d\u0430")):
            check[key] = tk.BooleanVar(dialog, value=bool(current and current[key]))
            ttk.Checkbutton(panel, text=label, variable=check[key]).pack(anchor="w")

        def apply():
            try:
                features = {key: flag.get() for key, flag in check.items()}
                self.apply_scene_lighting(project, profile.get(), current, expected_bytes, features)
            except (OSError, ValueError) as error:
                messagebox.showerror("D3D11", str(error), parent=dialog)
                return
            dialog.destroy()
            self.runtime_viewport.invalidate()
            if self.runtime_viewport.active:
                self.runtime_viewport.refresh()

        ttk.Button(panel, text="\u041f\u0440\u0438\u043c\u0435\u043d\u0438\u0442\u044c", command=apply).pack(side="left", pady=(12, 0))
        ttk.Button(panel, text="\u041e\u0442\u043c\u0435\u043d\u0430", command=dialog.destroy).pack(side="left", pady=(12, 0), padx=6)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()
        combo.focus_set()

    def select_godot(self, reselect=False):
        if self.godot_executable is None or reselect:
            path = filedialog.askopenfilename(parent=self.root, title="Редактор Godot",
                                              filetypes=[("Windows-приложение", "*.exe")])
            if path:
                self.godot_executable = Path(path)
        return self.godot_executable

    def godot_destination(self, title, suggested):
        parent = filedialog.askdirectory(parent=self.root, title="Родительская папка")
        if not parent:
            return None
        name = simpledialog.askstring(title, "Имя новой папки", initialvalue=suggested, parent=self.root)
        if not name:
            return None
        if Path(name).name != name or name in {".", ".."}:
            raise ProjectError("Введи имя папки без пути")
        return Path(parent) / name

    def saved_godot_source(self):
        project = self.current()
        project.require_editable()
        if project.dirty:
            raise ProjectError("Сохрани сцену WindsBay перед обменом с Godot.")
        return project

    def choose_godot_prepare(self):
        project = self.saved_godot_source()
        previews = filedialog.askdirectory(parent=self.root, title="Модели предпросмотра GLB")
        if not previews:
            return
        workspace = self.godot_destination("Сцена Godot", f"{project.id}-godot")
        executable = self.select_godot() if workspace else None
        if executable:
            godot_placements.prepare(project, workspace, Path(previews), executable, self.release, self.launcher)
            godot_placements.open_scene(workspace, executable)
            self.status.set(f"Сцена открыта в Godot. Сохрани расстановку в {workspace}.")

    def choose_godot_open(self):
        workspace = filedialog.askdirectory(parent=self.root, title="Подготовленная сцена Godot")
        executable = self.select_godot() if workspace else None
        if executable:
            godot_placements.open_scene(Path(workspace), executable)

    def choose_godot_apply(self):
        project = self.saved_godot_source()
        workspace = filedialog.askdirectory(parent=self.root, title="Папка сохранённой сцены Godot")
        if not workspace:
            return
        destination = self.godot_destination("Копия WindsBay", f"{project.id}-placed")
        executable = self.select_godot() if destination else None
        if executable:
            result = godot_placements.apply(project, Path(workspace), destination, executable)
            self.open_project(destination)
            self.status.set(f"Открыта копия WindsBay. Обновлено объектов: {len(result['changed'])}.")

    def choose_godot_material(self):
        project = self.saved_godot_source()
        source = filedialog.askopenfilename(parent=self.root, title="Модель с материалом",
                                            filetypes=[("Модели GLB", "*.glb")])
        if not source:
            return
        asset_id = simpledialog.askstring("Материал WindsBay", "Идентификатор материала",
                                          parent=self.root)
        if not asset_id:
            return
        index = simpledialog.askinteger("Материал GLB", "Индекс материала в GLB",
                                        initialvalue=0, minvalue=0, parent=self.root)
        executable = self.select_godot() if index is not None else None
        if executable:
            result = import_glb_material(project, Path(source), asset_id, index, executable)
            self.resource_browser.refresh_selected(result["resource"])
            self.status.set(f"Импортирован материал {asset_id}.")

    def open_project(self, path):
        project = Project(path)
        self.cancel_gestures()
        self.runtime_viewport.invalidate(reset=True)
        self.project = project
        self.preview_directory = None
        self.selection = None
        self.outliner_query.set("")
        self.plan_focus = None
        self.camera_center = (0.0, 0.0)
        self.scale = 55.0
        message = self.recover_project()
        self.refresh()
        self.status.set(message or f"Открыт проект {self.project.id}.")
        return self.project

    def choose_new(self):
        if not self.ask_dirty():
            return
        parent = filedialog.askdirectory(parent=self.root, title="Родительская папка нового проекта")
        if not parent:
            return
        name = simpledialog.askstring("Новый проект", "Идентификатор проекта", initialvalue="my-quay", parent=self.root)
        if name:
            empty = messagebox.askyesno("Новый проект", "Создать пустую сцену без встроенного причала?",
                                         parent=self.root, default="no")
            project = new_project(TEMPLATE, Path(parent) / name, name, empty=empty)
            self.open_project(project.root)
            self.status.set(f"Создан проект {self.project.id}.")

    def choose_extension(self):
        project = self.current()
        path = filedialog.askdirectory(parent=self.root, title="Папка доверенного расширения")
        if path:
            project.install_extension(path)
            self.status.set(f"Расширение {project.extension['id']} установлено.")
            self.refresh()

    def current(self):
        if not self.project:
            raise ProjectError("Сначала открой проект")
        return self.project

    def sync_outliner_selection(self, *, reveal=False):
        key = "object:" + self.selection if self.selection else None
        shown = key is not None and self.tree.exists(key)
        if shown:
            if self.tree.selection() != (key,):
                self.tree.selection_set(key)
            if reveal:
                self.tree.see(key)
        elif self.tree.selection():
            self.tree.selection_remove(*self.tree.selection())
        hidden = " · выбранный скрыт" if key and not shown else ""
        self.outliner_count.set(f"{self.outliner_shown} / {self.outliner_total}{hidden}")

    def refresh_outliner(self):
        # Searching rebuilds only the tree, not the resource browser, preview or recovery.
        project = self.project
        self.tree.delete(*self.tree.get_children())
        self.outliner_total = self.outliner_shown = 0
        if project is not None:
            query = self.outliner_query.get()
            main = self.tree.insert("", "end", iid="project-root", text=project.id, open=True)
            label = "Размещённые объекты" if project.editable else "Объекты сценариев"
            self.tree.insert(main, "end", iid="scene-root", text=label, open=True)
            if project.editable:
                rows = [(item.id, item.model, item.material, item.clip) for item in project.objects]
            else:
                rows = [(name, item.get("model"), item.get("type"), item.get("script"))
                        for name, item in project.references.items()]
            self.outliner_total = len(rows)
            for name, *fields in rows:
                if matches_outliner(query, name, *fields):
                    self.tree.insert("scene-root", "end", iid="object:" + name, text=name)
                    self.outliner_shown += 1
            if project.extension:
                self.tree.insert(main, "end", text=f"Расширение / {project.extension['id']}")
        self.sync_outliner_selection()

    def refresh(self):
        project = self.project
        if self.npc_actions_panel is not None and (project is None or self.npc_actions_panel.root_path!=project.root):
            self.close_npc_actions()
        self.resource_browser.set_project(project)
        if not project:
            self.refresh_outliner()
            self.update_properties()
            self.draw()
            return
        suffix = " •" if project.dirty else ""
        self.active_title.set(f"{project.id}  /  API {project.manifest['scriptApiVersion']}{suffix}")
        names = [item.id for item in project.objects] if project.editable else list(project.references)
        if self.selection not in names:
            self.selection = names[0] if names else None
        self.refresh_outliner()
        self.models.configure(values=sorted(project.models), state="readonly" if project.editable else "disabled")
        if self.model.get() not in project.models:
            self.model.set(next(iter(sorted(project.models)), ""))
        self.update_properties()
        self.draw()
        self.write_recovery()

    def update_properties(self):
        item = None
        detail = ""
        name = self.selection
        if self.project and name:
            if self.project.editable:
                item = self.project.find(name)
                detail = f"{item.model}.gm"
                if item.material:
                    detail += f"\nМатериал · {item.material}"
                if item.clip:
                    detail += f"\nКлип · {item.clip}"
            else:
                data = self.project.references[name]
                detail = f"{data['type']} / {data['script']}\n"
                if "model" in data:
                    detail += data["model"] + ".gm\n"
                detail += "Положение задаётся сценарием"
        self.inspector_title.set(name or "Объект не выбран")
        self.inspector_detail.set(detail)
        coordinates = (item.x, item.y, item.z, item.yaw, item.scale) if item else ("", "", "", "", "")
        for value, entry, number in zip(self.values, self.fields, coordinates):
            value.set(f"{number:.6g}" if item else "")
            entry.configure(state="normal" if item else "disabled")
        index = self.resource_browser.index
        self.binding_fields["model"].configure(
            values=inspector_model_choices(self.project, index, item.model) if item else (),
            state="readonly" if item else "disabled",
        )
        self.binding_model.set(item.model if item else "")
        for kind, variable in (("material", self.binding_material), ("clip", self.binding_clip)):
            current = getattr(item, kind) if item else None
            self.binding_fields[kind].configure(
                values=inspector_bind_choices(index, kind, current) if item else (),
                state="readonly" if item else "disabled",
            )
            variable.set((current or NO_BINDING) if item else "")
        self.create_group_button.configure(state="normal" if self.project and self.project.editable
                                           and self.project.objects else "disabled")
        self.binding_button.configure(state="normal" if item else "disabled")
        for locate in getattr(self, "binding_locate_buttons", {}).values():
            locate.configure(state="normal" if item else "disabled")
        self.apply_button.configure(state="normal" if item else "disabled")
        self.sync_transform_menu(item is not None)
        self.duplicate_button.configure(state="normal" if item else "disabled")
        self.add_button.configure(state="normal" if self.project and self.project.editable else "disabled")

    def pick_tree(self, _=None):
        selection = self.tree.selection()
        if selection and selection[0].startswith("object:"):
            self.selection = selection[0][7:]
            self.sync_outliner_selection()
            self.update_properties()
            self.draw()

    def choose_create_group(self):
        project = self.current()
        project.require_editable()
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-вида.")
        if not project.objects:
            raise ProjectError("Сначала добавьте объекты на сцену.")
        dialog = GroupDialog(self.root, [item.id for item in project.objects], self.selection)
        if dialog.result is None:
            return None
        name, members = dialog.result
        # The template is a separate resource, not a scene edit or an undo entry.
        try:
            result = make_group(project, name, members)
        except FileExistsError as error:
            raise ProjectError(f"Шаблон {name} уже существует. Выберите другой ID.") from error
        self.resource_browser.refresh_selected(result["path"])
        self.resource_browser.select(result["path"])
        self.authoring_tabs.select(self.assets_tab)
        self.status.set(f"Шаблон {name} сохранён. Объектов: {len(members)}.")
        return result

    def choose_update_group(self, record):
        project = self.current()
        project.require_editable()
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-кадра.")
        if (record.kind != "group" or record.error or
                record.relative_path != relative_path(record.asset_id)):
            raise ProjectError("Выберите существующий шаблон группы.")
        if not project.objects:
            raise ProjectError("Сначала добавьте исходные объекты в сцену.")
        dialog = UpdateGroupDialog(self.root, [item.id for item in project.objects],
                                   record.asset_id, record.metadata.get("members", ()))
        if dialog.result is None:
            return None
        plan = update_group(project, record.asset_id, dialog.result, dry_run=True)
        if plan["templateBeforeSHA256"] != record.sha256:
            raise ProjectError("Шаблон изменился. Обновите список ресурсов и повторите.")
        if not plan["changed"]:
            self.status.set("Шаблон не изменился.")
            return plan
        if not messagebox.askyesno("Обновить шаблон группы", group_update_review(plan), parent=self.root):
            return None
        # The shared update routine checks the same reviewed plan again under
        # the editor lock. Do not write a changed scene or stale resource.
        if self.current() is not project:
            raise ProjectError("Открыт другой проект. Повторите в исходном проекте.")
        result = update_group(project, record.asset_id, dialog.result,
                              expected_plan_sha256=plan["planSHA256"], keep_receipt=True)
        # One template revision kept in memory, separate from scene Undo.
        self.last_group_update = (project, result.pop("receipt"))
        self.resource_browser.refresh_selected(result["path"])
        self.resource_browser.select(result["path"])
        self.status.set(f"Шаблон {record.asset_id} обновлён. Уже размещённые копии не изменились.")
        return result

    def can_restore_group(self, record):
        current = getattr(self, "last_group_update", None)
        if not current or not record:
            return False
        project, receipt = current
        return (project is self.project and project.editable and record.kind == "group"
                and record.relative_path == relative_path(receipt.name)
                and record.sha256 == receipt.written_sha256)

    def choose_restore_group(self, record):
        if not self.can_restore_group(record):
            raise ProjectError("Для этого шаблона нет предыдущей версии в текущем сеансе.")
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-кадра.")
        pending = self.last_group_update
        project, receipt = pending
        if not messagebox.askyesno("Вернуть прошлый шаблон",
                f"Вернуть шаблон {receipt.name} к состоянию до последнего обновления? "
                "Сцена и уже размещённые копии не изменятся.", parent=self.root):
            return None
        if self.last_group_update is not pending or self.project is not project:
            raise ProjectError("Шаблон или проект изменился. Повторите проверку.")
        path = restore_group_update(project, receipt)
        self.last_group_update = None
        self.resource_browser.refresh_selected(path)
        self.resource_browser.select(path)
        self.status.set(f"Прошлая версия шаблона {receipt.name} восстановлена.")
        return path

    def choose_group_variant(self, record):
        project = self.current()
        project.require_editable()
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-кадра.")
        if not self.resource_browser.is_local_editable_group(record):
            raise ProjectError("Выберите существующий шаблон группы.")
        source = record.asset_id
        suggestion = source[:40].rstrip("-") + "-variant"
        name = simpledialog.askstring("Сохранить как вариант",
            f"Новый ID для шаблона {source} (строчные латинские буквы, цифры и дефисы). "
            "Модели и анимации останутся общими.", initialvalue=suggestion, parent=self.root)
        if name is None:
            return None
        if self.current() is not project:
            raise ProjectError("Открыт другой проект. Повторите в исходном проекте.")
        try:
            result = create_group_variant(project, source, name.strip(), record.sha256)
        except FileExistsError as error:
            raise ProjectError("Шаблон с таким ID уже существует. Выберите другой ID.") from error
        self.resource_browser.refresh_selected(result["path"])
        self.resource_browser.select(result["path"])
        self.status.set(f"Вариант {result['group']} сохранён. Исходный шаблон не изменился.")
        return result

    def choose_group_comparison(self, record, targets):
        project = self.current()
        if not targets:
            return None
        choice = GroupCompareChoice(self.root, record.asset_id, sorted(targets))
        if choice.result is None:
            return None
        if self.current() is not project:
            raise ProjectError("Открыт другой проект. Повторите сравнение.")
        target = targets[choice.result]
        report = compare_group_templates(project, record.asset_id, target.asset_id,
                                         record.sha256, target.sha256)
        GroupCompareReport(self.root, report)
        return report

    def choose_place_group(self, record):
        project = self.current()
        project.require_editable()
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-вида.")
        if record.kind != "group" or not record.placeable:
            raise ProjectError("Этот шаблон нельзя разместить: проверьте его ресурсы.")
        x, z = self.camera_center
        selected = getattr(self, "selection", None)
        reference = next((item for item in project.objects if item.id == selected), None)
        def preview(pose):
            if self.current() is not project:
                raise ProjectError("Открыт другой проект. Повторите размещение.")
            return place_group_series(project, record.asset_id, group_placement_requests(pose), dry_run=True)

        dialog = GroupPlacementDialog(self.root, record.asset_id, (x, 0.64, z),
                                      reference=reference, preview_plan=preview)
        if dialog.result is None:
            return None
        if self.current() is not project:
            raise ProjectError("Открыт другой проект. Повторите размещение.")
        pose = dialog.result
        expected = dialog.reviewed_items if getattr(dialog, "reviewed_pose", None) == pose else None
        items = place_group_series(project, record.asset_id, group_placement_requests(pose),
                                   expected_objects=expected)
        self.selection = items[0].id
        self.refresh()
        if isinstance(pose, GroupRow):
            self.status.set(f"Ряд из {pose.count} экземпляров. Объектов: {len(items)}.")
        else:
            self.status.set(f"Группа {record.asset_id} размещена. Объектов: {len(items)}.")
        return items

    def place_template(self, project, group, position, yaw=0, scale=1):
        # Numeric placement and drag both commit the entire group in one undo step.
        items = place_group(project, group, None, position, yaw, scale)
        self.selection = items[0].id
        self.refresh()
        self.status.set(f"Группа {group} размещена. Объектов: {len(items)}.")
        return items

    def drop_resource(self, record, x_root, y_root):
        project = self.current()
        project.require_editable()
        canvas = self.canvas
        x, y = x_root - canvas.winfo_rootx(), y_root - canvas.winfo_rooty()
        if not (0 <= x < canvas.winfo_width() and 0 <= y < canvas.winfo_height()):
            return None
        if self.runtime_viewport.active:
            position = self.runtime_viewport.drop_position(x, y)
            if position is None:
                raise ProjectError("Обнови 3D-кадр и выбери точку на уровне настила.")
        else:
            center_x, center_z = self.camera_center
            screen_x, screen_y = self.view_center
            position = (center_x + (x - screen_x) / self.scale, 0.64,
                        center_z + (y - screen_y) / self.scale)
        if record.kind == "group":
            return self.place_template(project, record.asset_id, position)
        base = record.asset_id[:58]
        index = 1
        name = base
        used = {item.id.casefold() for item in project.objects}
        while name.casefold() in used:
            index += 1
            name = f"{base}-{index}"
        item = project.add(name, record.asset_id, *position)
        self.selection = item.id
        self.refresh()
        return item

    def locate_binding(self, kind):
        project, item = self.transform_target()
        browser = self.resource_browser
        result = binding_location(project, browser.index, item.id, kind)
        if result["status"] == "not-indexed":
            # A resource may have appeared since the existing browser index was built.
            browser.refresh_selected()
            result = binding_location(project, browser.index, item.id, kind)
        if result["status"] == "unassigned":
            label = {"material": "Материал", "clip": "Клип", "model": "Модель"}[kind]
            self.status.set(f"{label}: у объекта {item.id} нет привязки.")
            return result
        path = result["resource"]
        if result["status"] != "found":
            self.status.set(f"Не найден привязанный ресурс {item.id}: {path}.")
            return result
        if not browser.select(path):
            self.status.set(f"Не удалось показать точный ресурс: {path}.")
            return result
        self.authoring_tabs.select(self.assets_tab)
        suffix = " · у ресурса есть ошибки или потерянные зависимости" if result["hasIssues"] else ""
        self.status.set(f"{item.id}: {path}{suffix}")
        return result

    def apply_inspector_bindings(self):
        project = self.current()
        project.require_editable()
        if not self.selection:
            raise ProjectError("Выбери объект в иерархии или в 3D-виде.")
        if self.runtime_viewport.busy:
            raise ProjectError("Дождись завершения построения 3D-кадра.")
        item = project.find(self.selection)
        model = self.binding_model.get()
        material = self.binding_material.get()
        clip = self.binding_clip.get()
        index = self.resource_browser.index
        if model not in inspector_model_choices(project, index, item.model):
            raise ProjectError("Выберите доступную модель GM из списка.")
        if material not in inspector_bind_choices(index, "material", item.material):
            raise ProjectError("Выбери доступный материал из списка.")
        if clip not in inspector_bind_choices(index, "clip", item.clip):
            raise ProjectError("Выбери доступный клип из списка.")
        material = None if material == NO_BINDING else material
        clip = None if clip == NO_BINDING else clip
        candidate = replace(item, model=model, material=material, clip=clip)
        if candidate == item:
            self.status.set("Привязки не изменились.")
            return item
        # Validate the candidate before a single undo entry; don't touch shared assets.
        _, frames, *_ = descriptors(project.root, candidate)
        if model != item.model:
            if frames and frames[0] != model:
                raise ProjectError("Клип заменяет геометрию модели. Выберите первый кадр клипа или снимите привязку клипа.")
            resources = project.root / "resource"
            require_plain(resources, directory=True)
            require_plain(resources / "models", directory=True)
            path = resources / "models" / f"{model}.gm"
            require_plain(path)
            dependencies, _ = gm_info(path)
            if dependencies:
                require_plain(resources / "textures", directory=True)
            for relative in dependencies:
                require_plain(project.root / relative)
        build_bindings(project.root, [candidate if obj == item else obj for obj in project.objects])
        updated = project.replace_object(item, candidate)
        self.runtime_viewport.invalidate()
        self.refresh()
        self.status.set(f"Привязки объекта {item.id} обновлены.")
        return updated

    def assign_resource(self, record):
        project = self.current()
        if not self.selection:
            raise ProjectError("Выбери объект в дереве или в 3D-виде.")
        item = project.find(self.selection)
        assignments = {"material": item.material, "clip": item.clip}
        assignments[record.kind] = record.asset_id
        descriptors(project.root, replace(item, **assignments))
        project.bind(item.id, **assignments)
        self.refresh()
        self.status.set(f"Ресурс назначен объекту {item.id}.")

    def reimport_resource(self, record, source=None):
        if self.runtime_viewport.busy:
            raise ProjectError("Дождись завершения построения кадра.")
        # Only the existing model slot can receive a compiled replacement; clip frames
        # and names that are not exact project IDs are rejected by the common importer.
        native_model = (
            record.path.suffix.casefold() == ".gm"
            and record.relative_path == f"resource/models/{record.path.name}"
        )
        if source is None:
            types = (("Тот же формат", "*" + record.path.suffix),)
            if native_model:
                types += (("Статическая модель GLB", "*.glb"),)
            selected = filedialog.askopenfilename(parent=self.root, title="Новый файл ресурса",
                                                  filetypes=types)
            if not selected:
                return False
            source = Path(selected)
        if native_model and Path(source).suffix.casefold() == ".glb":
            import_glb_model(self.current(), source, record.path.stem, replace_existing=True)
        else:
            reimport(self.current(), record.relative_path, source)
        self.runtime_viewport.invalidate()
        self.resource_browser.refresh_selected(record.key)
        self.refresh()
        self.status.set("Ресурс обновлён. Сцена и история правок сохранены.")
        return True

    def choose_import_glb(self):
        project = self.current()
        project.require_editable()
        if self.runtime_viewport.busy:
            raise ProjectError("Дождись завершения построения кадра.")
        source = filedialog.askopenfilename(parent=self.root, title="Статическая модель GLB",
                                            filetypes=(("Модель GLB", "*.glb"),))
        if not source:
            return None
        asset = simpledialog.askstring("Импорт GLB", "ID модели (латиница, цифры и подчёркивания)",
                                       initialvalue=Path(source).stem.lower().replace("-", "_"),
                                       parent=self.root)
        if not asset:
            return None
        result = import_glb_model(project, source, asset)
        self.runtime_viewport.invalidate()
        self.resource_browser.refresh_selected(result["resource"])
        self.resource_browser.select(result["resource"])
        self.refresh()
        self.model.set(asset)
        self.status.set(f"Модель {asset} импортирована. Перетащи её в сцену или нажми «Добавить объект…».")
        return result

    def choose_add(self):
        name = simpledialog.askstring("Размещение", "Имя нового объекта", parent=self.root)
        if name:
            self.add_model(name)

    def add_model(self, name):
        item = self.current().add(name, self.model.get())
        self.selection = item.id
        self.refresh()
        self.status.set(f"Добавлен объект {item.id}.")
        return item

    def choose_align_objects(self):
        project, anchor = self.transform_target()
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-вида.")
        if len(project.objects) < 2:
            raise ProjectError("Для выравнивания нужно не меньше двух объектов.")
        names = [item.id for item in project.objects]
        dialog = AlignmentDialog(self.root, names, anchor.id)
        if dialog.result is None:
            return None
        updated = project.align_objects(*dialog.result)
        if updated:
            self.runtime_viewport.invalidate()
            self.refresh()
        self.status.set(f"Выровнено объектов: {len(updated)}." if updated else "Объекты уже выровнены.")
        return updated

    def choose_translate_objects(self):
        project, selected = self.transform_target()
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-вида.")
        step = float(self.snap_grid.get().replace(",", "."))
        if not (step == 0 or 0.00000001 <= step <= 1000):
            raise ProjectError("Укажите допустимый шаг сетки в инспекторе.")
        dialog = TranslationDialog(self.root, [item.id for item in project.objects], selected.id, step)
        if dialog.result is None:
            return None
        if self.project is not project or self.runtime_viewport.busy:
            raise ProjectError("Сцена изменилась во время выбора объектов. Повторите операцию.")
        names, offset, grid = dialog.result
        updated = project.translate_objects(names, offset, grid=grid)
        if updated:
            self.runtime_viewport.invalidate()
            self.refresh()
        self.status.set(f"Смещено объектов: {len(updated)}." if updated else "Смещение равно нулю.")
        return updated

    def choose_rotate_objects(self):
        project, selected = self.transform_target()
        if self.runtime_viewport.busy or len(project.objects) < 2:
            raise ProjectError("Для поворота нужны точка вращения и хотя бы один объект; дождитесь готовности 3D-вида.")
        step = float(self.snap_angle.get().replace(",", "."))
        if not (step == 0 or 0.00000001 <= step <= 3600):
            raise ProjectError("Укажите допустимый шаг поворота в инспекторе.")
        dialog = RotationDialog(self.root, [item.id for item in project.objects], selected.id, step)
        if dialog.result is None:
            return None
        if self.project is not project or self.runtime_viewport.busy:
            raise ProjectError("Сцена изменилась во время выбора объектов. Повторите операцию.")
        anchor, names, degrees, step = dialog.result
        updated = project.rotate_objects(anchor, names, degrees, angle=step)
        if updated:
            self.runtime_viewport.invalidate()
            self.refresh()
        self.status.set(f"Повернуто объектов: {len(updated)}." if updated else "Угол поворота равен нулю.")
        return updated

    def choose_scale_objects(self):
        project, selected = self.transform_target()
        if self.runtime_viewport.busy or len(project.objects) < 2:
            raise ProjectError("Нужны точка масштаба и хотя бы один объект; дождитесь готовности 3D-вида.")
        dialog = GroupScaleDialog(self.root, [item.id for item in project.objects], selected.id)
        if dialog.result is None:
            return None
        if self.project is not project or self.runtime_viewport.busy:
            raise ProjectError("Сцена изменилась во время выбора объектов. Повторите операцию.")
        anchor, names, factor, positions_only = dialog.result
        updated = project.scale_objects(anchor, names, factor, positions_only=positions_only)
        if updated:
            self.runtime_viewport.invalidate()
            self.refresh()
        self.status.set(f"Масштаб обновлён у объектов: {len(updated)}." if updated else "Изменений нет.")
        return updated

    def choose_distribute_objects(self):
        project, selected = self.transform_target()
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-вида.")
        if len(project.objects) < 3:
            raise ProjectError("Для равных интервалов нужно не меньше трёх объектов.")
        dialog = DistributionDialog(self.root, [item.id for item in project.objects], selected.id)
        if dialog.result is None:
            return None
        updated = project.distribute_objects(*dialog.result)
        if updated:
            self.runtime_viewport.invalidate()
            self.refresh()
        self.status.set(f"Перемещено объектов: {len(updated)}." if updated else "Перемещать объекты не нужно.")
        return updated

    def choose_linear_array(self):
        project, source = self.transform_target()
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-вида.")
        remaining = MAX_SCENE_OBJECTS - len(project.objects)
        if remaining <= 0:
            raise ProjectError("В сцене нет места для новых объектов.")
        dialog = LinearArrayDialog(self.root, source.id, remaining)
        if dialog.result is None:
            return None
        copies = project.linear_array(source.id, *dialog.result)
        self.runtime_viewport.invalidate()
        self.refresh()
        self.status.set(f"Добавлено копий {source.id}: {len(copies)}.")
        return copies

    def transform_target(self):
        project = self.current()
        project.require_editable()
        if not self.selection:
            raise ProjectError("Выберите объект в сцене.")
        return project, project.find(self.selection)

    def sync_transform_menu(self, editable_selection):
        self.transform_actions.configure(state="normal" if editable_selection else "disabled")
        self.transform_menu.entryconfigure(5, state="normal" if editable_selection and len(self.project.objects) >= 2 else "disabled")
        self.transform_menu.entryconfigure(6, state="normal" if editable_selection and len(self.project.objects) >= 3 else "disabled")
        self.transform_menu.entryconfigure(7, state="normal" if editable_selection and len(self.project.objects) < MAX_SCENE_OBJECTS else "disabled")
        self.transform_menu.entryconfigure(8, state="normal" if editable_selection else "disabled")
        groups_ready = "normal" if editable_selection and len(self.project.objects) >= 2 else "disabled"
        for entry in (9, 10):
            self.transform_menu.entryconfigure(entry, state=groups_ready)
        for entry in (1, 2, 3):
            state = "normal" if editable_selection and self.transform_clipboard is not None else "disabled"
            self.transform_menu.entryconfigure(entry, state=state)

    def copy_transform(self):
        _, item = self.transform_target()
        self.transform_clipboard = (item.x, item.y, item.z, item.yaw, item.scale)
        self.sync_transform_menu(True)
        self.status.set(f"Трансформация {item.id} скопирована.")
        return self.transform_clipboard

    def paste_transform(self, mode="all"):
        project, item = self.transform_target()
        if self.transform_clipboard is None:
            raise ProjectError("Сначала скопируйте трансформацию объекта.")
        values = self.transform_clipboard
        if mode == "position":
            values = (*values[:3], item.yaw, item.scale)
        elif mode == "orientation":
            values = (item.x, item.y, item.z, *values[3:])
        elif mode != "all":
            raise ValueError("Неизвестный режим вставки.")
        return self.apply_exact_transform(project, item, values)

    def reset_orientation(self):
        project, item = self.transform_target()
        return self.apply_exact_transform(project, item, (item.x, item.y, item.z, 0, 1))

    def apply_exact_transform(self, project, item, values):
        if self.runtime_viewport.busy:
            raise ProjectError("Дождитесь окончания построения 3D-вида.")
        # Pasting saved numbers is exact, regardless of the interactive snap grid.
        updated = project.transform(item.id, *values)
        if updated == item:
            self.status.set("Трансформация не изменилась.")
            return updated
        self.runtime_viewport.invalidate()
        self.refresh()
        self.status.set(f"Трансформация {item.id} применена.")
        return updated

    def apply_transform(self):
        if self.project and self.selection:
            coordinates = tuple(float(value.get().replace(",", ".")) for value in self.values)
            item = self.project.transform(self.selection, *coordinates, **self.snap_steps())
            self.refresh()
            self.status.set(f"Трансформация {item.id} обновлена.")
            return item

    def snap_steps(self):
        names = ("grid", "angle", "scale_step")
        values = (self.snap_grid, self.snap_angle, self.snap_scale)
        return {name: float(value.get().replace(",", ".")) for name, value in zip(names, values, strict=True)}

    def duplicate_selected(self):
        if self.project and self.selection:
            item = self.project.duplicate(self.selection)
            self.selection = item.id
            self.refresh()
            return item

    def reload_project(self):
        project = self.current()
        if self.ask_dirty():
            was_dirty = project.dirty
            project.reload()
            self.cancel_gestures()
            self.runtime_viewport.invalidate(reset=True)
            if was_dirty:
                self.discard_recovery(project)
            self.refresh()
            self.status.set("Сцена перечитана с диска.")

    def save(self):
        project = self.current()
        project.save()
        self.discard_recovery(project)
        self.refresh()
        self.status.set("Сцена сохранена.")

    def step_scene_history(self, *, redo=False):
        project = self.project
        if project is None or not (project.can_redo if redo else project.can_undo):
            return False
        viewport = self.runtime_viewport
        if viewport.busy:
            raise ProjectError("D3D11: wait for the current capture before changing scene history.")
        changed = project.redo() if redo else project.undo()
        if changed:
            # A placement and a lighting step both change the accepted native
            # frame. Drop stale projections before refreshing scene controls.
            viewport.invalidate()
            self.refresh()
            if viewport.active:
                viewport.refresh()
        return changed

    def undo(self):
        self.step_scene_history()

    def redo(self):
        self.step_scene_history(redo=True)

    def preview(self):
        project = self.current()
        if project.dirty:
            raise ProjectError("Сохрани сцену перед 3D-просмотром.")
        directory = self.preview_directory
        if directory is None:
            selected = filedialog.askdirectory(parent=self.root, title="Папка для отдельных 3D-просмотров")
            if not selected:
                return
            directory = Path(selected)
        self.launch_preview_to(directory)
        self.preview_directory = directory

    def launch_preview_to(self, parent, diagnostic=False):
        if self.runtime_viewport.busy:
            raise ProjectError("Дождись завершения построения кадра в редакторе.")
        if self.preview_process is not None and self.preview_process.poll() is None:
            raise ProjectError("Закрой текущее 3D-окно перед следующим просмотром.")
        self.status.set("Подготовка сохранённой сцены к 3D-просмотру…")
        self.root.update_idletasks()
        process, details = launch_saved_preview(self.current(), self.release, self.launcher, parent, diagnostic)
        self.preview_process = process
        revision = details["SavedSceneSHA256"]
        label = f"Сцена {revision[:10]}" if revision else "Сценарная сцена"
        self.status.set(f"{label}. Профиль {details['ProfileDirectory']}")
        return process, details

    def launch_to(self, instance, diagnostic=False):
        if self.runtime_viewport.busy:
            raise ProjectError("Дождись завершения построения кадра в редакторе.")
        self.status.set("Подготовка отдельного экземпляра движка…")
        self.root.update_idletasks()
        process, details = launch(self.current(), self.release, self.launcher, instance, diagnostic)
        self.status.set(f"Запущен движок. Профиль {details['ProfileDirectory']}")
        return process, details

    def show_runtime_info(self):
        info = runtime_readiness(self.release, self.launcher)
        setup = "Комплект готов к запуску." if info["ready"] else "\n".join(info["issues"])
        evidence = self.runtime_viewport.last_frame_renderer
        frame = "Фактический режим: 3D-кадр этой сцены ещё не проверен."
        if evidence and info["ready"]:
            mode = "аппаратный" if evidence["driver"] == "hardware" else "программный WARP"
            frame = (f"Последний принятый кадр: {mode}, уровень {evidence['featureLevel']}; "
                     f"DX9 не загружен.")
        messagebox.showinfo("Диагностика Direct3D 11", f"{setup}\n\n{frame}\n\n{info['executable']}",
                            parent=self.root)

    def choose_d3d11(self):
        project = self.current()
        if self.d3d11_preview is not None:
            raise ProjectError("Закрой текущее окно Direct3D 11 перед следующим просмотром.")
        viewer = self.d3d11_viewer
        if not viewer.is_file():
            chosen = filedialog.askopenfilename(parent=self.root, title="Путь к windsbay-d3d11-viewer.exe",
                                                filetypes=(("WindsBay D3D11", "windsbay-d3d11-viewer.exe"),))
            if not chosen:
                return
            viewer = Path(chosen)
        self.launch_d3d11(project, viewer)

    def launch_d3d11(self, project, viewer):
        if self.d3d11_preview is not None:
            raise ProjectError("Предпросмотр Direct3D 11 уже запущен.")
        workspace = TemporaryDirectory(prefix="windsbay-d3d11-")
        try:
            scene = Path(workspace.name) / "preview.wbr"
            export_d3d11(project, scene)
            process = subprocess.Popen([str(viewer.resolve()), str(scene)], creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, ValueError):
            workspace.cleanup()
            raise
        self.d3d11_viewer = viewer
        self.d3d11_preview = (process, workspace)
        self.status.set("Запущен предпросмотр Direct3D 11.")
        self.root.after(200, self.poll_d3d11)
        return process

    def poll_d3d11(self):
        if self.d3d11_preview is None:
            return
        process, workspace = self.d3d11_preview
        result = process.poll()
        if result is None:
            self.root.after(200, self.poll_d3d11)
            return
        workspace.cleanup()
        self.d3d11_preview = None
        self.status.set(f"Direct3D 11 завершился с кодом {result}." if result else "Предпросмотр Direct3D 11 закрыт.")

    def find_resource_uses(self, record):
        project = self.current()
        project.require_editable()
        if record.kind == "group":
            return self.show_group_members(project, record)
        index = self.resource_browser.index
        report = asset_usage(project, index, record.relative_path)
        labels = {"model": "Модель", "material": "Материал", "clip": "Клип"}
        rows = []
        for hit in report["objects"]:
            paths = [f"{labels[use['binding']]}: " + " → ".join(use["chain"]) for use in hit["uses"]]
            rows.append({"object": hit["object"], "resource": report["resource"], "detail": "\n".join(paths)})
        dialog = SceneReportDialog(self.root, rows, title=f"Где используется: {record.name}",
                                   summary=f"Объектов сцены: {len(rows)}. Только связи модели, материала и клипа.")
        if dialog.result is None or project is not self.project:
            return report
        if any(row["object"] == dialog.result["object"] for row in
               asset_usage(project, self.resource_browser.index, report["resource"])["objects"]):
            self.reveal_scene_issue(project, dialog.result)
        else:
            self.status.set("Связь уже изменилась. Повторите поиск использования.")
        return report

    def show_group_members(self, project, record):
        if not self.resource_browser.is_local_editable_group(record):
            raise ProjectError("Выберите действительный локальный шаблон.")
        report = template_members_in_scene(project, record.asset_id, record.sha256)
        labels = {"model":"Модель", "material":"Материал", "clip":"Анимация"}
        rows = []
        for member in report["members"]:
            display = member["member"] + (" (точка привязки)" if member["anchor"] else "")
            if member["object"] is None:
                title, detail = "Нет объекта с таким ID", "Размещённые копии не считаются исходными объектами."
            elif member["changedBindings"]:
                title = "ID найден, привязки отличаются"
                detail = "\n".join(f"{labels[key]}: {old or '—'} → {new or '—'}"
                                   for key,(old,new) in member["changedBindings"].items())
            else:
                title, detail = "ID найден", "Модель, материал и анимация совпадают с шаблоном."
            rows.append(dict(object=member["object"],displayObject=display,resource=title,detail=detail))
        dialog = SceneReportDialog(self.root, rows, title=f"Объекты шаблона: {record.asset_id}",
            summary="Поиск по точным ID из шаблона. Это не список размещённых копий.")
        if dialog.result is not None and project is self.project:
            live = template_members_in_scene(project, record.asset_id, record.sha256)
            if any(row["object"] == dialog.result["object"] and row["object"] for row in live["members"]):
                self.reveal_scene_issue(project, dialog.result)
            else:
                self.status.set("Объект больше не найден. Повторите проверку шаблона.")
        return report

    def reveal_scene_issue(self, project, issue):
        name = issue.get("object")
        if project is not self.project or not project.editable or not name:
            return False
        # The report selects an existing object; it never edits the scene or opens files.
        try:
            project.find(name)
        except ProjectError:
            self.status.set("Объект больше не существует. Повторите проверку сцены.")
            return False
        self.selection = name
        key = "object:" + name
        if not self.tree.exists(key) and self.outliner_query.get():
            self.outliner_query.set("")
        self.authoring_tabs.select(self.hierarchy_tab)
        self.sync_outliner_selection(reveal=True)
        if self.tree.exists(key):
            self.tree.focus(key)
        self.update_properties()
        self.draw()
        self.status.set(f"Выбран объект {name}: {issue['resource']}")
        return True

    def choose_check_scene(self):
        project = self.current()
        report = scene_preflight(project)
        if not report["ok"]:
            self.status.set(f"Обнаружено проблем: {len(report['issues'])}. Экспорт остановлен.")
            dialog = SceneReportDialog(self.root, report["issues"])
            if dialog.result:
                self.reveal_scene_issue(project, dialog.result)
            return report
        scope = f"Проверено объектов: {report['objects']}." if report["editable_scene"] else "Проверены обязательные файлы сценарного проекта."
        self.status.set(scope + " Недостающих ресурсов не найдено.")
        return report

    def choose_export(self):
        project = self.current()
        # Check before asking where to save; services.export rechecks before packaging.
        if not self.choose_check_scene()["ok"]:
            return None
        name = filedialog.asksaveasfilename(parent=self.root, title="Экспорт проекта",
                                            defaultextension=".zip", initialfile=project.id + ".zip",
                                            filetypes=(("Архив ZIP", "*.zip"),))
        if name:
            self.export_to(name)

    def export_to(self, destination):
        self.status.set("Упаковка проекта…")
        self.root.update_idletasks()
        result = export(self.current(), self.release, self.launcher, destination)
        self.status.set(f"Экспорт завершён. {result['path']}")
        return result

    def focus_hotkey(self, _event):
        self.invoke(self.focus_selected)
        return "break"

    def focus_selected(self):
        project = self.current()
        project.require_editable()
        if not self.selection:
            raise ProjectError("Выбери объект в иерархии или на сцене.")
        item = project.find(self.selection)
        if self.runtime_viewport.active:
            self.runtime_viewport.focus(item)
        else:
            # Keep focus as editor state, never as a scene edit or an undo entry.
            self.plan_focus = (item.id, item.x, item.z)
            self.draw()
            self.status.set(f"План центрирован на объекте {item.id}.")

    def clear_plan_focus(self):
        self.plan_focus = None
        if self.runtime_viewport.active:
            self.runtime_viewport.toggle()
        else:
            self.draw()

    def projection(self, x, z):
        cx, cz = self.camera_center
        sx, sy = self.view_center
        return sx + (x-cx)*self.scale, sy + (z-cz)*self.scale

    def draw(self):
        if self.runtime_viewport.active:
            self.runtime_viewport.draw()
            return
        canvas = self.canvas
        canvas.delete("all")
        self.screen_points = {}
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 40 or height < 40:
            return
        if not self.project or not self.project.editable:
            label = "Положение объектов задаётся сценариями" if self.project else "Открой проект"
            canvas.create_text(width/2, height/2, text=label, fill=MUTED, font=("Segoe UI", 12))
            return
        points = self.project.objects
        x0 = min([-3.2, *(item.x for item in points)])
        x1 = max([3.2, *(item.x for item in points)])
        z0 = min([-3.0, *(item.z for item in points)])
        z1 = max([5.0, *(item.z for item in points)])
        self.camera_center = ((x0+x1)/2, (z0+z1)/2)
        self.view_center = (width/2, height/2)
        self.scale = max(1.0, min((width-54)/(x1-x0+1), (height-56)/(z1-z0+1)))
        if self.plan_focus is not None:
            focused_id, focus_x, focus_z = self.plan_focus
            if any(item.id == focused_id for item in points):
                # Keep the camera still while the object is being dragged.
                self.camera_center = (focus_x, focus_z)
                self.scale = max(self.scale, 52.0)
            else:
                self.plan_focus = None
        # The grid follows the displayed rectangle, not unbounded world extents.
        cx, cz = self.camera_center
        x0, x1 = cx-width/(2*self.scale), cx+width/(2*self.scale)
        z0, z1 = cz-height/(2*self.scale), cz+height/(2*self.scale)
        if self.scale > 12:
            for x in range(math.floor(x0)-3, math.ceil(x1)+4):
                sx, _ = self.projection(x, 0)
                canvas.create_line(sx, 0, sx, height, fill=GRID if x else "#435a68")
            for z in range(math.floor(z0)-3, math.ceil(z1)+4):
                _, sy = self.projection(0, z)
                canvas.create_line(0, sy, width, sy, fill=GRID if z else "#435a68")
        canvas.create_rectangle(*self.projection(-3.2, -2.95), *self.projection(3.2, 5.0),
                                fill="#1d303b", outline="#385765")
        canvas.create_text(13, 12, anchor="nw", text="X / Z   •   вид сверху", fill=MUTED, font=("Segoe UI", 9))
        for item in points:
            x, z = self.projection(item.x, item.z)
            self.screen_points[item.id] = (x, z)
            color = ACCENT if item.id == self.selection else "#b1ab92"
            r = 9 if item.id == self.selection else 7
            canvas.create_oval(x-r, z-r, x+r, z+r, fill=color, outline="")
            yaw = math.radians(item.yaw)
            canvas.create_line(x, z, x+math.sin(yaw)*19, z+math.cos(yaw)*19, fill=color, width=2)
            canvas.create_text(x+12, z-11, anchor="w", text=item.id, font=("Segoe UI", 9), fill=TEXT)

    def press(self, event):
        self.canvas.focus_set()
        if self.runtime_viewport.active:
            self.runtime_viewport.pick(event)
            return
        for name, point in reversed(tuple(self.screen_points.items())):
            if math.dist((event.x, event.y), point) <= 15:
                self.selection = name
                self.sync_outliner_selection(reveal=True)
                self.update_properties()
                self.draw()
                self.drag_origin = (event.x, event.y, self.project.find(name))
                return

    def drag(self, event):
        if not self.runtime_viewport.active and self.drag_origin:
            self.canvas.delete("drag")
            self.canvas.create_oval(event.x-8, event.y-8, event.x+8, event.y+8,
                                    outline=ACCENT, width=2, tags="drag")

    def release_drag(self, event):
        if self.runtime_viewport.active:
            self.drag_origin = None
            return
        if not self.drag_origin:
            return
        x, y, item = self.drag_origin
        self.drag_origin = None
        if math.dist((event.x, event.y), (x, y)) > 2:
            self.invoke(lambda: self.project.transform(item.id, round(item.x+(event.x-x)/self.scale, 3),
                         item.y, round(item.z+(event.y-y)/self.scale, 3), item.yaw, **self.snap_steps()))
            self.refresh()

    def refresh_runtime_view(self):
        if not self.runtime_viewport.active:
            self.runtime_viewport.activate(reuse=False)
        else:
            self.runtime_viewport.refresh()


def run(path, release, launcher):
    root = tk.Tk()
    editor = EditorWindow(root, release, launcher)
    if path:
        editor.invoke(lambda: editor.open_project(path))
    root.mainloop()
