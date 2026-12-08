"""Embeddable Tk resource browser, drag source and animation timeline."""

import math
import os
from pathlib import Path
import struct
import time
import tkinter as tk
from tkinter import ttk

from clip_preview import GltfPreview
from project_model import ProjectError
from resource_index import ResourceIndex
from resource_thumbnail import dds_ppm, display_color
from scene_groups import preview_points, spin


GROUPS = {
    'model': 'Модели GM', 'gltf': 'Сцены glTF', 'gltf_clip': 'Клипы glTF',
    'gltf_material': 'Материалы glTF', 'material': 'Материалы WindsBay',
    'clip': 'Клипы WindsBay', 'texture': 'Текстуры', 'effect': 'Эффекты',
    'audio': 'Звук', 'buffer': 'Буферы', 'group': 'Группы объектов', 'file': 'Другие ресурсы',
}


class ResourceBrowser(ttk.Frame):
    def __init__(self, parent, on_drop=None, on_assign=None, on_reimport=None, on_import=None,
                 on_place_group=None, on_find_uses=None, on_update_group=None,
                 on_restore_group=None, can_restore_group=None, on_group_variant=None,
                 on_group_compare=None):
        super().__init__(parent, padding=(5, 6))
        self.on_drop = on_drop
        self.on_assign = on_assign
        self.on_reimport = on_reimport
        self.on_place_group = on_place_group
        self.on_update_group = on_update_group
        self.on_restore_group = on_restore_group
        self.can_restore_group = can_restore_group
        self.on_group_variant = on_group_variant
        self.on_group_compare = on_group_compare
        self.on_find_uses = on_find_uses
        self.group_editable = False
        self.index = None
        self.selected = None
        self.model = None
        self.frame = None
        self.photo = None
        self.drag_origin = None
        self.after_id = None
        self.clock_origin = 0.0
        self.duration = 0.0

        self.search = tk.StringVar()
        self.status = tk.StringVar()
        self.timeline = tk.DoubleVar()
        self.time_label = tk.StringVar()
        self.import_button = None
        if on_import is not None:
            self.import_button = ttk.Button(self, text="Импорт GLB…", state="disabled",
                                            command=lambda: self.call(on_import))
            self.import_button.pack(fill="x", pady=(0, 5))
        bar = ttk.Frame(self)
        bar.pack(fill='x')
        ttk.Label(bar, text='Поиск').pack(side='left', padx=(0, 5))
        ttk.Entry(bar, textvariable=self.search, width=12).pack(side='left', fill='x', expand=True)
        self.tree = ttk.Treeview(self, show='tree', height=5, selectmode='browse')
        self.tree.pack(fill='both', expand=True, pady=(5, 4))
        self.tree.bind('<<TreeviewSelect>>', self.pick)
        self.tree.bind('<ButtonPress-1>', self.press, add=True)
        self.tree.bind('<ButtonRelease-1>', self.release, add=True)
        self.search.trace_add('write', lambda *_: self.populate())

        actions = ttk.Frame(self)
        actions.pack(fill='x', pady=(0, 4))
        self.refresh_button = ttk.Button(actions, text='Обновить', command=self.reimport)
        self.refresh_button.pack(side='left', fill='x', expand=True)
        self.assign_button = ttk.Button(actions, text='Назначить', command=self.assign, state='disabled')
        self.assign_button.pack(side='left', fill='x', expand=True, padx=(4, 0))
        self.uses_button = None
        if on_find_uses is not None:
            self.uses_button = ttk.Button(self, text='Где используется…', command=self.find_uses, state='disabled')
            self.uses_button.pack(fill='x', pady=(0, 4))

        ttk.Label(self, textvariable=self.status, wraplength=230, justify='left').pack(fill='x')
        self.dependencies = tk.Listbox(self, height=3, relief='flat', background='#17232d',
                                       foreground='#e7eef1', selectbackground='#314c5b')
        self.dependencies.pack(fill='x', pady=(3, 5))
        self.dependencies.bind('<Double-Button-1>', self.pick_dependency)
        self.canvas = tk.Canvas(self, height=105, background='#111921', highlightthickness=0)
        self.canvas.pack(fill='x')
        self.canvas.bind('<Configure>', lambda _: self.draw_preview())
        self.group_panel = ttk.Frame(self)
        self.group_members = ttk.Combobox(self.group_panel, state='readonly')
        self.group_members.pack(fill='x')
        self.group_members.bind('<<ComboboxSelected>>', self.select_group_member)
        self.group_detail = ttk.Label(self.group_panel, justify='left', wraplength=230)
        self.group_detail.pack(fill='x')
        self.place_group_button = ttk.Button(self.group_panel, text='Точное размещение…', command=self.request_place_group)
        if on_place_group is not None:
            self.place_group_button.pack(fill='x', pady=(3, 0))
        self.update_group_button = None
        if on_update_group is not None:
            self.update_group_button = ttk.Button(self.group_panel, text='Обновить из сцены',
                                                  command=self.request_update_group)
            self.update_group_button.pack(fill='x', pady=(3, 0))
        self.restore_group_button = None
        if on_restore_group is not None:
            self.restore_group_button = ttk.Button(self.group_panel, text='Вернуть прошлый шаблон',
                                                   command=self.request_restore_group)
            self.restore_group_button.pack(fill='x', pady=(3, 0))
        self.group_variant_button = None
        if on_group_variant is not None:
            self.group_variant_button = ttk.Button(self.group_panel, text='Сохранить как вариант',
                                                    command=self.request_group_variant)
            self.group_variant_button.pack(fill='x', pady=(3, 0))
        self.group_compare_button = None
        if on_group_compare is not None:
            self.group_compare_button = ttk.Button(self.group_panel, text='Сравнить шаблоны',
                                                    command=self.request_group_compare)
            self.group_compare_button.pack(fill='x', pady=(3, 0))
        controls = ttk.Frame(self)
        self.preview_controls = controls
        controls.pack(fill='x', pady=(5, 0))
        self.play_button = ttk.Button(controls, text='Играть', width=8, command=self.toggle_play, state='disabled')
        self.play_button.pack(side='left')
        self.scale = ttk.Scale(controls, from_=0, to=1, variable=self.timeline, command=self.seek, state='disabled')
        self.scale.pack(side='left', fill='x', expand=True, padx=(4, 0))
        ttk.Label(self, textvariable=self.time_label).pack(anchor='e')

    def set_project(self, project_or_path, source_roots=()):
        self.group_editable = getattr(project_or_path, 'editable', False)
        if self.import_button is not None:
            self.import_button.configure(state="normal" if getattr(project_or_path, "editable", False) else "disabled")
        if project_or_path is None:
            self.index = None
            self.populate()
            self.show(None)
            return
        value = project_or_path if isinstance(project_or_path, (str, os.PathLike)) else project_or_path.root
        root = Path(os.path.abspath(value))
        sources = tuple(Path(path).absolute() for path in source_roots)
        if self.index and self.index.root == root and self.index.source_roots == sources:
            return
        self.index = ResourceIndex(root, sources)
        self.refresh()

    def refresh(self):
        self.refresh_selected()

    def refresh_selected(self, key=None):
        if self.index is None:
            return
        current = key or (self.selected.key if self.selected else None)
        seconds = self.timeline.get()
        self.index.refresh()
        self.populate(current)
        self.show(self.index.get(current), seconds)

    def select(self, key):
        if self.index is None or self.index.get(key) is None:
            return False
        if not self.tree.exists(key):
            self.search.set('')
        if not self.tree.exists(key):
            return False
        self.tree.selection_set(key)
        self.tree.see(key)
        self.show(self.index.get(key))
        return True

    def populate(self, key=None):
        self.tree.delete(*self.tree.get_children())
        if self.index is None:
            return
        key = key or (self.selected.key if self.selected else None)
        query = self.search.get().strip().casefold()
        for kind, label in GROUPS.items():
            matching = [item for item in self.index.records.values() if item.kind == kind and
                        query in (item.name + ' ' + item.relative_path).casefold()]
            if not matching:
                continue
            group = self.tree.insert('', 'end', iid='group:' + kind, text=label, open=True)
            for item in matching:
                self.tree.insert(group, 'end', iid=item.key,
                                 text=item.name + (' *' if item.error or item.missing else ''))
        if key and self.tree.exists(key):
            self.tree.selection_set(key)
            self.tree.see(key)

    def pick(self, _event=None):
        if self.index is None or not self.tree.selection():
            return
        record = self.index.get(self.tree.selection()[0])
        if record is not None and record != self.selected:
            self.show(record)

    def pick_dependency(self, _event=None):
        if self.selected is not None and self.dependencies.curselection():
            dependency = self.selected.dependencies[self.dependencies.curselection()[0]]
            self.select(dependency)

    def press(self, event):
        record = self.index.get(self.tree.identify_row(event.y)) if self.index else None
        if record and record.placeable:
            self.drag_origin = (record, event.x_root, event.y_root)
        else:
            self.drag_origin = None

    def release(self, event):
        if self.drag_origin is None:
            return
        record, x, y = self.drag_origin
        self.drag_origin = None
        if self.on_drop and math.hypot(event.x_root - x, event.y_root - y) >= 8:
            target = self.winfo_containing(event.x_root, event.y_root)
            while target is not None:
                if target == self:
                    return
                target = target.master
            self.call(self.on_drop, record, event.x_root, event.y_root)

    def call(self, operation, *args):
        try:
            return operation(*args)
        except (OSError, ValueError, tk.TclError) as error:
            self.status.set(str(error))
            return False

    def assign(self):
        if self.selected and self.selected.assignable and self.on_assign:
            self.call(self.on_assign, self.selected)

    def can_find_uses(self, record):
        if record and record.kind == 'group':
            return bool(self.on_find_uses and self.is_local_editable_group(record))
        return bool(self.on_find_uses and self.group_editable and record
                    and record.key == record.relative_path and record.key.startswith("resource/"))

    def find_uses(self):
        if self.can_find_uses(self.selected):
            return self.call(self.on_find_uses, self.selected)

    def can_place_group(self, record):
        return bool(self.on_place_group and self.group_editable and record
                    and record.kind == 'group' and record.placeable)

    def request_place_group(self):
        if self.can_place_group(self.selected):
            return self.call(self.on_place_group, self.selected)

    def can_update_group(self, record):
        # A valid template with missing old dependencies can still be repaired
        # by choosing new live scene members. This is separate from placement.
        return bool(self.on_update_group and self.is_local_editable_group(record))

    def is_local_editable_group(self, record):
        return bool(self.group_editable and record and record.kind == 'group'
                    and record.asset_id and not record.error
                    and record.relative_path == f'resource/groups/{record.asset_id}.group.json')

    def request_group_variant(self):
        if self.on_group_variant and self.is_local_editable_group(self.selected):
            return self.call(self.on_group_variant, self.selected)

    def request_update_group(self):
        if self.can_update_group(self.selected):
            return self.call(self.on_update_group, self.selected)

    def group_comparison_targets(self, record):
        if not self.is_local_editable_group(record) or self.index is None:
            return {}
        return {item.asset_id:item for item in self.index.records.values()
                if self.is_local_editable_group(item) and item.relative_path!=record.relative_path}

    def request_group_compare(self):
        if self.on_group_compare:
            targets = self.group_comparison_targets(self.selected)
            if targets:
                return self.call(self.on_group_compare, self.selected, targets)

    def request_restore_group(self):
        if self.group_editable and self.can_restore_group and self.can_restore_group(self.selected):
            return self.call(self.on_restore_group, self.selected)

    def can_reimport(self, record):
        return (self.on_reimport is not None and record is not None and
                record.kind in {'model', 'gltf', 'texture'} and record.relative_path.startswith('resource/'))

    def reimport(self):
        if self.can_reimport(self.selected) and self.call(self.on_reimport, self.selected) is False:
            return
        self.call(self.refresh)

    def stop(self):
        if self.after_id is not None:
            self.after_cancel(self.after_id)
            self.after_id = None
        self.play_button.configure(text='Играть')

    def toggle_play(self):
        if self.after_id is not None:
            self.stop()
        elif self.duration > 0:
            self.clock_origin = time.monotonic() - self.timeline.get()
            self.play_button.configure(text='Пауза')
            self.tick()

    def tick(self):
        seconds = (time.monotonic() - self.clock_origin) % self.duration
        self.timeline.set(seconds)
        self.seek(seconds)
        self.after_id = self.after(33, self.tick)

    def show(self, record, seconds=0):
        self.stop()
        self.selected = record
        self.model = self.frame = self.photo = None
        self.duration = 0.0
        self.timeline.set(0)
        self.time_label.set('')
        self.group_panel.pack_forget()
        self.place_group_button.configure(state='normal' if self.can_place_group(record) else 'disabled')
        if getattr(self, "update_group_button", None) is not None:
            self.update_group_button.configure(state='normal' if self.can_update_group(record) else 'disabled')
        if getattr(self, "restore_group_button", None) is not None:
            can_restore = self.group_editable and self.can_restore_group and self.can_restore_group(record)
            self.restore_group_button.configure(state='normal' if can_restore else 'disabled')
        if getattr(self, "group_variant_button", None) is not None:
            eligible = self.is_local_editable_group(record)
            self.group_variant_button.configure(state='normal' if eligible else 'disabled')
        if getattr(self, "group_compare_button", None) is not None:
            possible = self.group_comparison_targets(record)
            self.group_compare_button.configure(state='normal' if possible else 'disabled')
        self.group_members.set('')
        self.group_members.configure(values=())
        self.group_detail.configure(text='')
        self.dependencies.delete(0, 'end')
        self.status.set('Выбери ресурс для просмотра.')
        self.assign_button.configure(state='normal' if self.on_assign and record and record.assignable else 'disabled')
        if getattr(self, "uses_button", None) is not None:
            usage_label = 'Объекты шаблона' if record and record.kind == 'group' else 'Где используется:'
            self.uses_button.configure(text=usage_label,
                                       state='normal' if self.can_find_uses(record) else 'disabled')
        self.refresh_button.configure(text='Переимпорт' if self.can_reimport(record) else 'Обновить')
        if record:
            detail = record.error or record.relative_path
            if record.kind == 'group' and not record.error:
                members = record.metadata['members']
                detail = f'{record.asset_id}: {len(members)} · вид сверху (X/Z)'
                if record.missing:
                    detail += '\nРазмещение недоступно: не хватает ресурсов.'
                self.group_members.configure(values=tuple(
                    f'{i + 1}. {name}' + (' (точка привязки)' if i == 0 else '')
                    for i, name in enumerate(members)
                ))
                self.group_members.current(0)
                self.group_panel.pack(fill='x', pady=(3, 0), before=self.preview_controls)
            self.status.set(detail)
            for dependency in record.dependencies:
                self.dependencies.insert('end', ('Нет: ' if dependency in record.missing else '') + dependency)
            if not record.error and not record.missing:
                self.call(self.load_preview, record)
        self.scale.configure(to=self.duration or 1, state='normal' if self.duration else 'disabled')
        self.play_button.configure(state='normal' if self.duration else 'disabled')
        self.timeline.set(min(seconds, self.duration))
        self.seek(self.timeline.get())

    def load_preview(self, record):
        suffix = record.path.suffix.casefold()
        if record.kind in {'gltf', 'gltf_clip'}:
            self.model = GltfPreview(record.path, record.metadata.get('allowed_root'))
            if record.kind == 'gltf_clip':
                self.duration = self.model.clips[record.metadata['clip_index']].duration
            self.frame = self.model.rest()
        elif record.kind == 'clip':
            self.duration = record.metadata['duration']
        elif record.kind == 'texture' and suffix == '.dds':
            self.photo = tk.PhotoImage(data=dds_ppm(record.path), format='PPM', master=self)
        elif record.kind == 'texture' and suffix == '.png':
            with record.path.open('rb') as data:
                header = data.read(24)
            if len(header) == 24 and header[:8] == b'\x89PNG\r\n\x1a\n' and max(struct.unpack_from('>2I', header, 16)) <= 4096:
                texture = tk.PhotoImage(file=str(record.path), master=self)
                step = max(1, math.ceil(max(texture.width(), texture.height()) / 120))
                self.photo = texture.subsample(step, step)

    def seek(self, seconds):
        seconds = float(seconds)
        if self.selected is not None and self.duration:
            if self.model:
                try:
                    self.frame = self.model.sample(self.selected.metadata['clip_index'], seconds)
                except ProjectError as error:
                    self.status.set(str(error))
                    self.frame = None
            self.time_label.set(f'{seconds:.2f} / {self.duration:.2f} с')
        self.draw_preview()

    def draw_preview(self):
        self.canvas.delete('all')
        record = self.selected
        if record is None:
            return
        width, height = max(40, self.canvas.winfo_width()), max(40, self.canvas.winfo_height())
        if self.photo:
            self.canvas.create_image(width / 2, height / 2, image=self.photo)
        elif self.frame and self.frame.bones:
            self.draw_bones(width, height)
        elif record.kind == 'gltf_material' and not record.error:
            color = display_color(record.metadata['base_color'])
            self.canvas.create_rectangle(20, 17, width - 20, height - 31, fill=color, outline='')
            self.canvas.create_text(width / 2, height - 16, text=f'Base color · {color.upper()}', fill='#e7eef1')
        elif record.kind == 'material' and not record.error:
            self.canvas.create_text(width / 2, height / 2, text='Техника материала\n' + record.metadata['technique'],
                                    fill='#e7eef1', justify='center', width=width - 16)
        elif record.kind == 'clip' and self.duration:
            frames = record.metadata['frames']
            index = min(int(self.timeline.get() * record.metadata['fps']), len(frames) - 1)
            self.canvas.create_text(width / 2, height / 2, text=f'Кадр {index + 1} из {len(frames)}\n{frames[index]}.gm',
                                    fill='#e7eef1', justify='center', width=width - 16)
            events = record.metadata.get('events', ())
            if events:
                for frame, _ in events:
                    x = 12 + (width - 24) * (frame / max(1, len(frames) - 1))
                    self.canvas.create_line(x, height - 33, x, height - 24, fill='#77d6c6')
                cues = ', '.join(name for frame, name in events if frame == index)
                if cues:
                    self.canvas.create_text(width / 2, height - 13, text=cues, fill='#77d6c6', width=width - 16)
        elif record.kind == 'group' and not record.error:
            self.draw_group(record, width, height)
        elif record.kind == 'effect' and not record.error:
            names = '\n'.join(record.metadata.get('techniques', ()))
            self.canvas.create_text(width / 2, height / 2, text=names, fill='#e7eef1', width=width - 16)

    def select_group_member(self, _=None):
        self.draw_preview()

    def draw_group(self, record, width, height):
        members = record.metadata['scene_members']
        active = self.group_members.current()
        points = preview_points(members, width, height)
        # Plot only the serialized transforms; no resource loading or scene edit.
        order = [i for i in range(len(points)) if i != active]
        if 0 <= active < len(points):
            order.append(active)
        for i in order:
            x, y = points[i]
            direction_x, direction_z = spin(0, 1, members[i].yaw)
            color = '#ffcb80' if i == 0 else '#77d6c6'
            radius = 6 if i == active else 3
            if i == active:
                self.canvas.create_oval(x-8, y-8, x+8, y+8, outline='#e7eef1')
            self.canvas.create_line(x, y, x + 12 * direction_x, y + 12 * direction_z,
                                    fill=color, arrow='last', arrowshape=(4, 5, 2))
            self.canvas.create_oval(x-radius, y-radius, x+radius, y+radius, fill=color, outline='')
        if 0 <= active < len(members):
            item = members[active]
            parts = [f'{item.model}.gm', f'Y: {item.y:.4g}', f'Масштаб: {item.scale:.4g}']
            if item.material:
                parts.append(f'Материал: {item.material}')
            if item.clip:
                parts.append(f'Клип: {item.clip}')
            self.group_detail.configure(text=' · '.join(parts))

    def draw_bones(self, width, height):
        nodes = self.frame.node_positions
        anchors = {index for link in self.frame.bones for index in link}
        # A fixed three-quarter view separates the hands and feet while keeping Y up.
        flat = {index: (.87 * nodes[index][0] + .50 * nodes[index][2], nodes[index][1]) for index in anchors}
        rest = self.model.rest().node_positions
        rest_view = [(.87 * rest[index][0] + .50 * rest[index][2], rest[index][1]) for index in anchors]
        x, y = zip(*rest_view)
        center = ((min(x) + max(x)) / 2, (min(y) + max(y)) / 2)
        scale = .78 * min(width / max(max(x) - min(x), .05), height / max(max(y) - min(y), .05))
        screen = {index: (width / 2 + (u - center[0]) * scale, height / 2 - (v - center[1]) * scale)
                  for index, (u, v) in flat.items()}
        for parent, child in self.frame.bones:
            self.canvas.create_line(*screen[parent], *screen[child], fill='#77d6c6', width=2)
        for u, v in screen.values():
            self.canvas.create_oval(u-2, v-2, u+2, v+2, fill='#e7eef1', outline='')

    def destroy(self):
        self.stop()
        super().destroy()
