"""Native authoring panel; all writes use the same validated API as the CLI."""

from tkinter import StringVar, ttk

from npc_scene_actions import action_choices, configure_npc_action, read_npc_actions, remove_npc_action
from project_model import Project, ProjectError
from scene_preflight import scene_preflight


class NpcActionsPanel(ttk.Frame):
    """Edit a draft independently of the already-saved scene and its actions."""

    def __init__(self, parent, project, close, play, selected=None, check_editor=None):
        super().__init__(parent, padding=(0, 5), style="Panel.TFrame")
        self.root_path = project.root
        self.close_action = close
        self.play_action = play
        self.selected_object = selected
        self.check_editor = check_editor or (lambda: None)
        self.draft = None
        self.pending_removal = None
        self.variables = {key: StringVar(self) for key in ("npc","object","x","y","z","yaw","scale","seconds")}
        self.detail = StringVar(self)
        self.status = StringVar(self)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(self, columns=("npc","object","duration"), show="headings",
                                  selectmode="browse", height=4)
        for key,label,width in (("npc","NPC",72),("object","Объект",82),("duration","Сек.",42)):
            self.table.heading(key,text=label)
            self.table.column(key,width=width,minwidth=38)
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        self.table.grid(row=0,column=0,sticky="nsew")
        scroll.grid(row=0,column=1,sticky="ns")
        self.table.bind("<<TreeviewSelect>>",lambda _: self.selection_changed())
        ttk.Label(self,textvariable=self.detail,wraplength=205,style="Muted.TLabel").grid(row=1,column=0,columnspan=2,sticky="w",pady=(6,0))
        tools=ttk.Frame(self)
        tools.grid(row=2,column=0,columnspan=2,sticky="ew",pady=(6,0))
        self.buttons={}
        for i,(key,label,cmd) in enumerate((("new","Создать",self.new),("edit","Изменить",self.edit),
                              ("remove","Удалить",self.remove),("reload","Обновить",self.reload),
                              ("play","Play Preview",self.play),("close","Свернуть",self.cancel))):
            self.buttons[key]=ttk.Button(tools,text=label,command=cmd)
            self.buttons[key].grid(row=i//2,column=i%2,sticky="ew",padx=(0,4),pady=(0,3))
        self.form=ttk.LabelFrame(self,text="Несохранённое действие",padding=8)
        self.form.grid(row=3,column=0,columnspan=2,sticky="ew",pady=(7,0))
        ttk.Label(self.form,text="NPC").grid(row=0,column=0,sticky="w")
        self.actor_box=ttk.Combobox(self.form,textvariable=self.variables["npc"],state="readonly",width=11)
        self.actor_box.grid(row=0,column=1,sticky="ew",padx=3)
        ttk.Label(self.form,text="Объект").grid(row=1,column=0,sticky="w")
        self.target_box=ttk.Combobox(self.form,textvariable=self.variables["object"],state="readonly",width=11)
        self.target_box.grid(row=1,column=1,sticky="ew",padx=3)
        self.target_box.bind("<<ComboboxSelected>>",lambda _:self.use_scene_pose())
        for row,(key,label) in enumerate((("x","X"),("y","Y"),("z","Z"),("yaw","Угол, °"),
                                           ("scale","Масштаб"),("seconds","Сек.")),start=2):
            ttk.Label(self.form,text=label).grid(row=row,column=0,sticky="w")
            ttk.Entry(self.form,textvariable=self.variables[key],width=10).grid(row=row,column=1,sticky="ew",padx=3)
        self.buttons["save"]=ttk.Button(self.form,text="Сохранить",command=self.save)
        self.buttons["save"].grid(row=8,column=0,sticky="w",pady=(7,0))
        self.buttons["cancel"]=ttk.Button(self.form,text="Отменить",command=self.cancel)
        self.buttons["cancel"].grid(row=8,column=1,sticky="w",pady=(7,0))
        ttk.Label(self,textvariable=self.status,wraplength=205,style="Status.TLabel").grid(row=4,column=0,columnspan=2,sticky="w",pady=(6,0))
        self.project=project
        self.rows={}
        self.actors={}
        self.targets={}
        self.reload()

    def selected(self):
        rows=self.table.selection()
        return rows[0] if rows else None

    def _buttons(self):
        browsing=self.draft is None and self.pending_removal is None
        has_row=self.selected() in self.rows
        for key,enabled in (("new",browsing and bool(self.actors) and bool(self.targets.keys()-self.rows.keys())),
                            ("edit",browsing and has_row),("remove",self.draft is None and has_row),
                            ("reload",browsing),("play",browsing and has_row)):
            self.buttons[key].configure(state="normal" if enabled else "disabled")
        self.buttons["remove"].configure(text="Подтвердить" if self.pending_removal else "Удалить")
        self.buttons["close"].configure(text="Не удалять" if self.pending_removal else "Свернуть")
        if self.draft is None:
            self.form.grid_remove()

    def selection_changed(self):
        if self.pending_removal and self.pending_removal!=self.selected():
            self.pending_removal=None
            self.status.set("Удаление отменено.")
        row=self.rows.get(self.selected())
        if row:
            cue=self.actors.get(row["npc"],"—")
            fields=(*row["position"],row["yawDegrees"],row["scale"])
            pose=", ".join(f"{n:.6g}" for n in fields)
            self.detail.set(f"{row['npc']} ({cue}) → {row['object']}\nXYZ, °, масштаб: {pose}\nE рядом с NPC переключает позу.")
        else:
            self.detail.set("Выберите сохранённое действие либо создайте новое.")
        self._buttons()

    def reload(self, preferred=None, notice=None):
        if self.draft is not None:
            return False
        previous=preferred or self.selected()
        # Clear obsolete choice IDs even when a collaborator has introduced an error on disk.
        self.rows,self.actors,self.targets={},{},{}
        self.table.delete(*self.table.get_children())
        try:
            self.project=Project(self.root_path)
            self.actors,targets=action_choices(self.project)
            self.targets={obj.id:obj for obj in targets}
            self.rows={row["object"]:row for row in read_npc_actions(self.root_path,self.project.objects)}
            for target,row in self.rows.items():
                self.table.insert("","end",iid=target,values=(row["npc"],target,f"{row['seconds']:.6g}"))
            if previous in self.rows:
                self.table.selection_set(previous)
                self.table.see(previous)
            if notice:
                self.status.set(notice)
            elif not self.actors:
                self.status.set("Сначала настройте интерактивный патруль NPC.")
            elif not self.targets:
                self.status.set("Нет свободных статических объектов.")
            else:
                self.status.set(f"Сохранено действий: {len(self.rows)}")
        except (OSError,ValueError,TypeError,KeyError) as error:
            self.status.set(str(error))
            self.rows,self.actors,self.targets={},{},{}
            self.selection_changed()
            return False
        self.selection_changed()
        return True

    def _form(self, target, row=None):
        # The existing target is an immutable key during editing. New targets
        # are restricted to saved, unanimated and unclaimed objects.
        self.draft=(target,row)
        self.actor_box.configure(values=tuple(self.actors))
        self.target_box.configure(values=(target,) if row else tuple(sorted(self.targets.keys()-self.rows.keys())),
                                  state="disabled" if row else "readonly")
        self.variables["npc"].set(row["npc"] if row else next(iter(self.actors)))
        self.variables["object"].set(target)
        self.variables["seconds"].set(str(row["seconds"]) if row else "0.6")
        if row:
            for key,val in zip(("x","y","z","yaw","scale"),(*row["position"],row["yawDegrees"],row["scale"])):
                self.variables[key].set(str(val))
        else:
            self.use_scene_pose()
        self.status.set("Черновик ещё не сохранён.")
        self.form.grid()
        self._buttons()
        self.actor_box.focus_set()

    def use_scene_pose(self):
        obj=self.targets.get(self.variables["object"].get())
        if obj:
            for key,val in zip(("x","y","z","yaw","scale"),(obj.x,obj.y,obj.z,obj.yaw,obj.scale)):
                self.variables[key].set(str(val))

    def new(self):
        available=sorted(self.targets.keys()-self.rows.keys())
        if self.draft is not None or not self.actors or not available:
            return
        self._form(self.selected_object if self.selected_object in available else available[0])

    def edit(self):
        target=self.selected()
        if self.draft is None and target in self.rows:
            self._form(target,self.rows[target])

    def save(self):
        if self.draft is None:
            return
        _,expected=self.draft
        value=lambda key:self.variables[key].get()
        try:
            self.check_editor()
            data=dict(npc=value("npc"),object=value("object"),position=[float(value(k)) for k in ("x","y","z")],
                      yawDegrees=float(value("yaw")),scale=float(value("scale")),seconds=float(value("seconds")))
            configure_npc_action(self.project,data,replace_existing=expected is not None,expected=expected)
        except (OSError,ValueError,KeyError,TypeError) as error:
            self.status.set(str(error))
            return
        self.draft=None
        self.reload(data["object"],"Действие сохранено.")

    def remove(self):
        target=self.selected()
        if self.draft is not None or target not in self.rows:
            return
        if self.pending_removal!=target:
            self.pending_removal=target
            self.status.set(f"Отвязать действие от «{target}»? Объект останется в сцене.")
            self._buttons()
            return
        self.pending_removal=None
        try:
            self.check_editor()
            remove_npc_action(self.project,target,expected=self.rows[target])
        except (OSError,ValueError,KeyError,TypeError) as error:
            self.status.set(str(error))
            self._buttons()
            return
        self.reload(notice="Действие удалено. Объект не изменён.")

    def cancel(self):
        if self.pending_removal:
            self.pending_removal=None
            self.status.set("Удаление отменено.")
            self._buttons()
            return
        if self.draft is None:
            self.close_action()
            return
        self.draft=None
        self.status.set("Черновик отменён. Изменений на диске нет.")
        self._buttons()

    def play(self):
        if self.draft is not None or self.pending_removal or self.selected() not in self.rows:
            return
        try:
            self.check_editor()
        except (OSError,ValueError,KeyError,TypeError) as error:
            self.status.set(str(error))
            return
        if not self.reload(self.selected()) or self.selected() not in self.rows:
            return
        result=scene_preflight(self.project)
        if not result["ok"]:
            first=result["issues"][0]
            self.status.set(f"{first['resource']}: {first['detail']}")
            return
        self.play_action()
