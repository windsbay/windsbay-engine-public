# WindsBay Editor 0.8.0

Локальный редактор сцен для Windows x64. Нужны Python 3.11+ с Tk
и PowerShell 7.4+. Для окна движка используются D3D9, D3DX9_43 и
проверенный runtime 0.7.0 из каталога `runtime` комплекта.

Из корня распакованного архива вызови команду.

```powershell
& './editor/Start WindsBay Editor.ps1'
```

Для выбранного интерпретатора используй параметр
`-Python 'C:/path/to/python.exe'`. Параметр `-Project` открывает
папку с `windsbay.project.json` сразу при запуске.

## Сборка сцены через Godot

В меню **Godot → Подготовить и открыть…** выбери модели предпросмотра
GLB и исполняемый файл Godot. Панель **WindsBay** в открывшемся проекте
позволяет добавить модель из каталога, продублировать объект и собрать
ZIP. Расстановка переносит позицию, поворот вокруг Y и одинаковый
масштаб по трём осям. Для каждой модели каталога нужна пара GM и GLB.

В меню **Godot → Импортировать материал GLB…** выбери исходный файл,
новый идентификатор и индекс материала. Импорт создаёт ресурс WindsBay
из базового цвета и непрозрачной PNG-текстуры UV0 в GLB. Для экспорта
назначь материал объекту в инспекторе.

## Работа со сценой

1. Нажми **Новый**, выбери родительскую папку и задай идентификатор
   латиницей. Шаблон открывает причал с тремя объектами.
2. Выбери модель в разделе **Размещение**, добавь объект и задай X, Y, Z
   и поворот вокруг Y в градусах. X и Z можно править перетаскиванием
   маркера на плане. Действия поддерживают отмену и повтор.
3. Нажми **Сохранить**, чтобы записать `windsbay.scene.json`. Кнопка
   **3D-просмотр** открывает сохранённую сцену в отдельном окне DX9.
   При первом просмотре выбери родительскую папку. Каждый следующий запуск
   создаёт в ней новый экземпляр сцены и новый профиль. Строка состояния
   показывает начало SHA-256 сохранённой сцены и путь к профилю.
   Закрой текущее 3D-окно перед повторным просмотром после правок.
4. **Экспорт ZIP** создаёт запускаемый пакет текущей сцены. Архив
   включает runtime, лаунчер, манифест проекта, модели и SHA-256 файлов.
   Внутри архива есть инструкция по отдельному запуску.

Эталонные проекты `references/harbor` и `references/beacon-yard`
показывают иерархию и свойства, извлечённые из деклараций сценариев.
Размещение и трансформации редактируются в проектах с
`windsbay.scene.json`. План показывает координаты X/Z, а 3D-вид
доступен в отдельном окне движка.

## Командная строка

В редактируемом проекте открой «Ресурсы» → «Импорт GLB…», выбери файл
и введи идентификатор модели строчными латинскими буквами, цифрами
и подчёркиваниями. Импорт поддерживает одну статическую непрозрачную
модель glTF 2.0 с запечёнными трансформациями, нормалями и UV0.
Цвет сохраняется в GM. Текстуры и анимационные данные обрабатываются
отдельными инструментами. Импорт сразу добавляет ресурс в каталог.
Чтобы записать размещение объекта, добавь модель в сцену и сохрани сцену.

```powershell
python -B ./editor/editor.py inspect './references/harbor'
python -B ./editor/editor.py new './my-quay' --id my-quay
python -B ./editor/editor.py import-glb './my-quay' './signal.glb' --asset-id wb_signal
python -B ./editor/editor.py import-clip './my-quay' './actor.glb' --asset-id actor_walk --animation 0
python -B ./editor/editor.py add './my-quay' actor actor_walk_00 --position -1 0 0
python -B ./editor/editor.py bind './my-quay' actor --clip actor_walk
python -B ./editor/editor.py add './my-quay' spare-kit wb_quest_repair_kit --position 2.125 0.64 -1.375 --yaw 28.65
python -B ./editor/editor.py transform './my-quay' spare-kit --position 1.8 0.64 -1.1 --yaw 15
python -B ./editor/editor.py install-extension './my-quay' './editor/extensions/harborready'
python -B ./editor/editor.py launch './my-quay' './local-preview' --diagnostic
python -B ./editor/editor.py preview './my-quay' '.' --diagnostic
python -B ./editor/editor.py export './my-quay' './my-quay.zip'
```

Общие параметры `--release` и `--launcher` указываются перед командой
и позволяют выбрать другую проверенную поставку. Сценарное расширение
является кодом проекта. [Примеры совместимого и несовместимого API](extensions/README.md).

## Проверка комплекта

```powershell
python -B './tests/Test Editor.py' --tool './editor' --release './runtime' `
  --launcher './launcher/Start WindsBay Project.ps1' --references './references' --output './editor-check'
```

Тест открывает обе эталонные сцены, создаёт и редактирует новый проект,
запускает его отдельно и проверяет расширение. Архивы редактора и CLI
сверяются побайтно. Один архив распаковывается в папку с пробелами и
проходит диагностический запуск с проверкой сгенерированной сцены.


## Проверка переносимого экспорта

`python -B ./editor/editor.py verify-export './my-quay.zip'` проверяет состав, размер и SHA‑256 файлов без распаковки. Для сравнения с независимой записью добавь `--sha256 <ожидаемый-хэш>`. Без заранее известного хэша результат подтверждает внутреннюю целостность, а не происхождение ZIP.

## Повторный импорт статического FBX

Команда import-fbx создаёт новый ресурс; для уточнённой версии исходника используйте ту же модель и ID:

```powershell
python -B ./editor/editor.py reimport-fbx './my-quay' './updated.fbx' --asset-id dock_signal --blender './blender.exe' --expected-mesh-sha256 '<meshSHA256 из предыдущего импорта>'
```

Меняется только GM; объекты, размещение и привязки сцены сохраняются. Редактор сверяет старый GM до конвертации и снова прямо перед записью. Если текущий SHA-256 изменился, пересмотрите GM перед повтором. При одинаковом результате файл не перезаписывается. Поддерживается только прежний профиль статического FBX: одна UV-модель без текстур, скелета и анимации. Это команда CLI, а не новый вариант в меню ресурсов.

## Проверка FBX перед импортом

```powershell
python -B ./editor/editor.py inspect-fbx './dock_signal.fbx' --asset-id dock_signal --blender './blender.exe' --expected-size-meters 2.4 0.675 3 --tolerance-meters 0.001
```

Проверка не требует проекта и не создаёт ресурсов. Она запускает ту же конвертацию, что и импорт, только во временной папке. В отчёте: границы и размеры по осям X/Y/Z WindsBay в метрах (ось Y вверх), количество вершин и треугольников, будущий SHA GM и отдельный fbxSHA256 исходника. Если предполагаемый размер неизвестен, параметры размеров можно опустить. При несовпадении допустимого размера команда возвращает ошибку с фактическими и ожидаемыми значениями. Размеры не масштабируются автоматически.

Затем укажите --expected-fbx-sha256 со значением fbxSHA256 в import-fbx или reimport-fbx. Команда не запишет результат, если конвертер получил изменённые байты. Это проверка исходника, а не замена --expected-mesh-sha256 для защиты существующего GM при reimport-fbx. Проверьте с тем же ID модели и тем же Blender, с которыми будете импортировать.

## Одна внешняя DDS для статической FBX-модели

```powershell
python -B ./editor/editor.py import-fbx './my-quay' './dock_signal.fbx' --asset-id dock_signal --blender './blender.exe' --diffuse-dds 'resource/textures/dock_checker.dds'
```

Положите отдельную DDS прямо в resource/textures проекта до импорта. Флаг не ищет и не извлекает карты из FBX. Поддерживается новая статическая модель с одним UV-каналом и одна локальная непрозрачная BC1/DXT1 текстура до 1024×1024, один уровень, без прозрачных блоков. Редактор только записывает GM, проверяет сохранность DDS во время конвертации, а экспорт добавляет её как обязательную зависимость. Удалять или переносить DDS без обновления модели нельзя.

FBX с собственными вложенными/внешними картами, скелетом или анимацией остаются неподдерживаемыми. Для повторного импорта текстурированного GM нужен отдельный opt-in, описанный ниже. inspect-fbx по-прежнему проверяет геометрию, а не выбранную после неё DDS.

## Повторный импорт с той же DDS

```powershell
python -B ./editor/editor.py reimport-fbx './my-quay' './updated.fbx' --asset-id dock_signal --blender './blender.exe' --expected-mesh-sha256 '<meshSHA256 текущего GM>' --keep-diffuse-dds-sha256 '<texture.sha256 из предыдущего отчёта>'
```

Команда берёт путь DDS из текущего GM, а не из аргумента. Перед конвертацией и прямо перед записью она сверяет SHA обеих версий. Другая DDS, даже под тем же именем, не принимается. Изменяется только геометрия файла GM с прежним ID; сцена, размещения и DDS не перезаписываются. Если GM уже содержит идентичный результат, он также не переписывается. Поддерживается только один прежний непрозрачный BC1 из статического профиля, без вложенных и внешних FBX-карт, дополнительных текстур или переключения материала.

## Замена отдельной DDS без повторного импорта геометрии

```powershell
python -B ./editor/editor.py replace-fbx-diffuse './my-quay' --asset-id dock_signal --diffuse-dds 'resource/textures/new_checker.dds' --expected-mesh-sha256 '<текущий meshSHA256>' --expected-previous-dds-sha256 '<текущая texture.sha256>' --expected-new-dds-sha256 '<SHA-256 новой DDS>'
```

Команда поддерживает только имеющийся статический GM с одной непрозрачной BC1 из профиля FBX. Старая и новая DDS должны лежать в проекте и совпадать с подтверждёнными SHA-256. В GM меняется только имя ссылки и длина её таблицы; вершины, UV, индексы, размещения и исходные DDS сохраняются. Новая карта становится обязательной в следующем экспорте; старая не удаляется. Blender не нужен. Если нужно изменить саму геометрию, используйте reimport-fbx отдельно с SHA выбранной карты.

## Смена модели у нескольких выбранных объектов

```powershell
python -B ./editor/editor.py rebind-model './my-quay' depot_bench rack spares-rack --expected-model depot_rack
```

Команда меняет только модель выбранных объектов. Все указанные объекты должны использовать ожидаемую прежнюю модель. Их ID, материал, клип, координаты, поворот и масштаб сохраняются; исходные GM/DDS не переписываются. Если хотя бы один объект отсутствует, новая GM или её DDS недоступна либо существующий клип требует другую первую модель, весь набор отклоняется без сохранения. Повтор с совпадающими текущей и новой моделью не переписывает сцену.

### Проверка перед сохранением

```powershell
python -B ./editor/editor.py rebind-model './my-quay' depot_bench rack spares-rack --expected-model depot_rack --dry-run --preview-dir './rebind-review'
```

Без --preview-dir команда только проверяет план и вычисляет SHA сцены до и после. С --preview-dir добавляются before.png и after.png (аппаратный D3D11, одна камера, 800×480) и rebind-review.json. Сцена не сохраняется. Папка должна быть новой и снаружи проекта. Если второй кадр не готов или входы изменились, комплект не создаётся. Для проверки входных файлов парного режима предусмотрен предел в 1024 файлов проекта; большой проект можно проверить текстовым dry-run.

Чтобы применить согласованный план, повторите команду без --dry-run и --preview-dir, указав --expected-scene-sha256 со значением beforeSceneSHA256. Обновлённая чужой правкой сцена будет отклонена, даже если модели у выбранных объектов прежние. Этот SHA проверяет JSON сцены; он не заверяет дальнейшую неизменность всех ресурсов.

## Копия нескольких размещений без отдельного ассета группы

```powershell
python -B ./editor/editor.py duplicate-group './my-quay' rack bench signal --prefix east --offset 2.8 0 -0.5
```

Команда добавит east-rack, east-bench и east-signal с общим сдвигом XYZ. Поворот, масштаб, взаимное расположение и привязки материалов и клипов сохраняются; GM, DDS и прочие ассеты остаются общими. Для повторной копии укажите новый префикс. Занятый ID, превышение границ или лимитов сцены, недоступная модель/карта и неподдерживаемая привязка отменяют весь набор. В сцене есть один шаг Undo для всей операции; файлы шаблона группы не создаются.

## Симметричная раскладка вокруг объекта-ориентира

```powershell
python -B ./editor/editor.py duplicate-group './my-quay' rack spares-rack --prefix mirrored --offset 0 0 0
python -B ./editor/editor.py mirror-group './my-quay' floor mirrored-rack mirrored-spares-rack --axis x
```

Ориентир не включается в выбранные объекты и остаётся на месте. --axis x отражает координату X относительно плоскости X = X ориентира; --axis z так же отражает Z. Направление объектов поворачивается зеркально, либо остаётся прежним при --positions-only. Высота, масштаб, GM, материалы и клипы не меняются. Операция не зеркалит вершины и не меняет сторону обхода полигонов. Если один объект выходит за границы сцены, всё выделение остаётся на прежних местах.

## Наведение группы на объект-ориентир

```powershell
python -B ./editor/editor.py aim-group './my-quay' bench screen spares-screen
```

Каждый выбранный объект получает свой угол по горизонтальной плоскости XZ. Ориентир остаётся на месте, не входит в список и не меняет направления. Координаты, масштаб, GM, материалы и клипы не меняются. --away направляет объекты от ориентира; --yaw-offset от −180 до 180° добавляет поправку, когда модель изначально смотрит не вдоль локальной Z. Это изменение yaw, не наклон и не слежение за целью во время игры. Совпадение любого выбранного объекта с ориентиром по XZ отменяет всю операцию: направление в этом случае не определено. Повтор с уже применённым направлением не сохраняет сцену заново.

## Сохранённые наборы выделения

```powershell
python -B ./editor/editor.py save-selection './my-quay' panels screen spares-screen
python -B ./editor/editor.py list-selections './my-quay'
python -B ./editor/editor.py duplicate-group './my-quay' '@panels' signal --prefix saved --offset 0.8 0 1.7
```

Набор запоминает упорядоченные ID, а не позиции, модели или копии объектов. Поэтому он выбирает те же размещения после обычных правок. Переименование или удаление объекта помечает его как missing в list-selections; пакетное действие с таким набором отклоняется целиком. Можно сочетать @набор с отдельными ID, но пересечения запрещены. Для изменения существующего набора заново вызовите save-selection с --replace.

Ссылки @имя поддерживают translate, duplicate-group, rebind-model, rotate-group, mirror-group, aim-group, scale-group и make-group. Файл windsbay.selections.json хранится только в корне авторского проекта, не попадает в экспорт сцены и не нужен в игре. Сохраняйте его вместе с авторским проектом, если наборы нужно перенести.

Переименование и удаление набора не меняют его объекты:

```powershell
python -B ./editor/editor.py describe-selection './my-quay' panels
python -B ./editor/editor.py rename-selection './my-quay' panels deck-panels
python -B ./editor/editor.py remove-selection './my-quay' deck-panels
```

To verify a group move before saving, run python -B ./editor/editor.py translate './my-quay' '@panels' --offset 0.74 0 -0.26 --grid 0.5 --dry-run. The report lists each exact target and its before/after position. To apply, use the same command with --expected-plan-sha256 HASH instead of --dry-run, using the reported planSHA256. A changed scene or different expanded target order is rejected; no runtime starts.

Group rotation supports the same review/apply flow: python -B ./editor/editor.py rotate-group './my-quay' bench '@panels' --degrees 89 --angle 15 --dry-run. The report includes the fixed pivot and each target's position and yaw before/after snapping. Use the same command with --expected-plan-sha256 HASH instead of --dry-run to apply.

For scaling, run python -B ./editor/editor.py scale-group './my-quay' bench '@panels' --factor 1.5 --dry-run. The report separates new positions from new model scales; --positions-only preserves the latter. Apply on the same mode with --expected-plan-sha256 HASH instead of --dry-run; a token from the other mode is refused.

describe-selection reports the current transform and resource bindings in saved member order. Missing IDs stay in the report (ready=false); nothing is written or launched.

Переименование сохраняет ID и их порядок, но требует свободного нового имени. После него в командах используется только новое @имя. Набор с устаревшими ID можно переименовать или удалить; отсутствующие ID при этом не исправляются и не удаляются из сцены. Удаление последнего набора оставляет пустой авторский файл. Команды атомарно обновляют только windsbay.selections.json, не меняя сцены, ресурсов или сохранённых игровых данных.

New runnable ZIPs from build/export audit all four bundled x64 PE files for ordinary and delayed Direct3D 8/9 imports before publication. The runtime EXE must import Direct3D 11. The archived bytes must match the audit; legacy archives remain readable.


## Native NPC waypoint patrols

Attach a baked clip to an actor, then configure its route:

```powershell
python -B ./editor/editor.py configure-npc './my-quay' dock_walk --radius 0.5 --cue dockmaster --waypoint 1 0 0.5 0.35 --waypoint 1 1 0.5 0 --waypoint 0 0 0.5 0.1
python -B ./editor/editor.py check-scene './my-quay'
```

Each waypoint is DX, DZ, travel seconds, and hold seconds. The offsets are
world X/Z relative to the actor's placed position, not rotated by its yaw;
Y stays fixed. Use 2–8 legs with a final offset of 0,0 to close the route.
Travel is 0.5–60 s per leg, hold is 0–30 s, total cycle is at most 120 s.
These are authored routes, not navigation or obstacle avoidance. All actors
bound to this clip use the same relative route from their own origin.

The native scene runtime emits WindsBayEditorNPCWaypoint (actor ID string,
1-based waypoint index integer) on each arrival, including the return to
the origin. During each hold the actor stays at the waypoint and faces
the incoming leg; its existing baked clip still plays. The existing
WindsBayEditorNPCAction interaction still uses the actor's current position.
The legacy --offset DX DZ --seconds N workflow remains a two-point patrol
and does not emit waypoint events.


## Native scene trigger zones

Author and check a world-space box without modifying scene objects:

    python -B ./editor/editor.py configure-trigger ./my-quay dock-door --cue open-door --min -1 0 -2 --max 1 2 0
    python -B ./editor/editor.py list-triggers ./my-quay
    python -B ./editor/editor.py check-scene ./my-quay

Use --replace-existing to replace the same ID intentionally, or --once to
emit only the first entry until scene reload. Zones are kept in
resource/triggers/windsbay.triggers.json and travel with the exported project.

A local script/extension submits the current position of one tracked subject
using Event("WindsBayEditorTriggerPosition", "fff", x, y, z). The runtime emits
WindsBayEditorTrigger with three strings: zone ID, cue ID and enter/exit.
Edges mode is inclusive on all three axes and does not repeat for a stationary
subject; overlaps are independent; initially inside counts as enter.
Once mode emits a single enter, with no exit. An extension decides who to
sample and what actions a cue performs. There is no automatic player hookup,
collision, swept crossing detection, or persistent one-shot state.


## Native trigger actions: timed scene object motion

Bind an authored zone edge to a pose on an existing unanimated object.
Example: a door moves on entry and returns on exit.

    python -B ./editor/editor.py configure-scene-action ./my-quay dock-door enter quay-gate --position 1 0 2 --yaw 90 --scale 1 --seconds 0.6
    python -B ./editor/editor.py configure-scene-action ./my-quay dock-door exit quay-gate --position 0 0 2 --yaw 0 --scale 1 --seconds 0.6
    python -B ./editor/editor.py list-scene-actions ./my-quay

Actions live separately in resource/triggers/windsbay.actions.json. Use
--replace-existing to replace the same zone/edge/object combination.
Up to 32 actions can be authored; a trigger edge can affect several
different objects. Positions and yaw are world coordinates/degrees.
Movement lasts 0.1–60 s, interpolates from the current pose and takes the
shortest turn. An action arriving mid-motion overrides its previous
destination, not its current pose. If overlapping zones affect the same
object in one sample, the last dispatched action wins. Once-only zones
cannot have exit actions. check-scene reports missing/animated targets.

This drives the native render object's transform for props and scenery;
it does not animate skeletons, generate collision, connect a player
controller, or persist the moved pose across loads. The initial placed
scene and its models are not modified by authoring these actions.

### Native trigger observer

By default, trigger zones still receive `WindsBayEditorTriggerPosition`.
Run `configure-trigger-observer PROJECT --npc OBJECT` to take the per-frame
world position from one exact scene object with an authored NPC patrol.
`list-triggers PROJECT` reports the configured observer; use
`configure-trigger-observer PROJECT --external` to restore the previous
external position source. This switches every zone in the current scene and
does not modify scene transforms. In NPC mode external samples are not
processed. Preview, preflight and export reject an unresolved observer; they
never infer an ID or fall back silently. Trigger checks use a position sample,
not swept collision, and no player/camera source or persisted zone state is
introduced.

### Native environment lighting

Desktop Light → Apply writes the existing lighting sidecar immediately and
adds one operation to scene Undo/Redo in the order it occurred. Undo restores
the exact previous bytes (or the default engine.ini path if no lighting
sidecar existed); redo reapplies the reviewed bytes. An unchanged apply does
not add history. If another editor changed the saved settings, reload before
undoing or applying the old dialog. Compatible profile changes retain authored
sun/point-light parameters. Undo/Redo history stays in the current editor
session; reopen and build use the lighting revision saved on disk.

Stock placement transforms and lighting share one chronological Undo/Redo
history. Placement steps update the in-memory scene until Save; lighting
steps restore their exact sidecar bytes. Both refresh the active native
viewport after a successful step. A running capture or an externally changed
saved scene blocks the step without moving the history cursor or overwriting
the external revision. A new accepted edit clears the redo branch.

Open the scene's lighting dialog or run:
    python editor.py configure-lighting PROJECT dusk --sun-shadows --contact-shadows --harbor-water --harbor-shore
    python editor.py show-lighting PROJECT

The dialog and CLI save the scene profile and exact options, without rewriting
the source engine.ini or object placements. When no profile has been authored,
existing engine.ini behavior is preserved. Native viewport captures, preview and
portable exports apply the authored configuration on a staged copy. The renderer
supports legacy, day, dusk, day-low, overcast and coastal-day. Legacy disallows
extra features; harbor shore requires harbor water. These settings configure the
existing renderer; they are not a time-of-day simulation or a new water model,
and water features do not add water geometry to a dry scene.

### Native start camera

Use the editor Camera menu to save the shown D3D11 view as the scene's starting
view or bring it back into the viewport. The same view is used on normal and
diagnostic start, including a restored export. CLI equivalents:
    python editor.py configure-start-camera PROJECT --position -4.25 4.35 5.2 --pitch 23.5 --yaw 150 --distance 5
    python editor.py show-start-camera PROJECT

Angles are degrees; the optional distance is the editor orbit radius, not a
runtime interaction range. Existing default behavior stays unchanged until a
camera is authored. The editor saves only the camera descriptor. Stock runtime
preview uses the chosen yaw for movement and interaction; custom camera scripts
that do not match known supported anchors are rejected, never modified.

### Native NPC interaction toggle

Configure an existing interactive patrol NPC and an existing static target:
    python editor.py configure-npc-action PROJECT NPC_OBJECT TARGET_OBJECT --position X Y Z --yaw 45 --scale 1 --seconds 0.6
    python editor.py list-npc-actions PROJECT

Native Play's existing E interaction searches by the caller's world position
and selects a nearby eligible NPC. On the first accepted interaction with the
configured NPC, the target moves to the specified pose; on the next, it
returns to its saved scene pose. The interpolation begins at the current
runtime pose. Another NPC or a request out of range does not toggle the target.
Use --replace-existing to replace the target's previously authored NPC action.
Keep a single controlling source per target (one NPC or trigger zones);
the two toggle poses consume two of the scene's 32 action slots. The authored
configuration survives portable export; temporary runtime state restarts on
scene load. This animates the render transform, not physics colliders.

In the native editor, use the NPC toolbar shortcut or the Inspector's NPC
actions section. Pick a saved, interactive NPC and an unclaimed static
object. New drafts start from the target's scene pose. Existing rows show the
saved cue, open pose and duration; Edit changes the actor or destination
without changing the target key. Cancel discards the draft, and removing a
binding requires an inline second confirmation; the object remains in the
scene. Play Preview uses the normal saved project preview after preflight.
The equivalent removal command is remove-npc-action PROJECT TARGET_OBJECT.

### Qualified internal PCM project export (Windows x64)

The existing FMOD runtime and old packaged launchers remain unchanged. The
normal guarded editor build, verify-export, archive restore and Start
WindsBay Project workflow also support one independently qualified SDL2 PCM
runtime tuple. Supply its exact engine.exe, mimalloc.dll and
mimalloc-redirect.dll in --release (before the build subcommand) and the
known stock --launcher. The editor checks normal and delay x64 PE imports,
D3D11, allocator closure and member digests before writing. There is no flag
to relabel an unqualified rebuild. A new build needs separate qualification.

Do not put FMOD DLLs in this Release or payload. Restore the complete verified
archive and use its bundled Release; the PCM launcher will not accept an
external Release directory. The one supported stock core map is adapted only
in the detached export. Verification independently rechecks the ZIP tuple,
and startup pins the bundled files before creating an instance. Legacy FMOD
archives still follow their original runtime path. An expected ZIP SHA-256
obtained separately provides provenance; embedded sums alone are not a
signature. System Windows/Visual C++ runtime prerequisites still apply.

This is an internal package workflow for the existing PCM capability and not a
general PCM build allow-list, release, rights clearance, or alternate audio API.

### Project-local keys for the stock native controller

    python -B -X utf8 editor.py show-input "C:/path/to/Project"
    python -B -X utf8 editor.py configure-input "C:/path/to/Project" --interact F --forward I --left J --right L --back K
    python -B -X utf8 editor.py configure-input "C:/path/to/Project" --reset

These project-local bindings control the existing Interact edge and all four
directions of stock camera movement. Unspecified actions retain their current
keys. Default E/W/A/D/S and fixed Escape are unchanged. Choose five distinct
physical A-Z keys, not localized glyphs, scan-code numbers or chords. You can
swap two keys by passing both flags in a single command. A collision refuses
the whole edit and leaves the previous map intact.

Configure-input saves only the project descriptor. Existing two-key v1 maps
are unchanged and still imply A/D/S. Changing a lateral or back binding uses
the complete five-key v2 descriptor; reset restores stock E and WASD and emits
the compatible v1 map. Preview or a guarded package generates a detached
controller, keeping the native WindsBayHeldKey provider, existing movement
math, camera-relative directions and rising-edge interaction. Generated v1
controllers still open, and reset produces the same stock controller bytes.
Custom controllers are refused; this does not remap game, launcher or OS input.

The first-party reference-scene-pair can be built with alternate layouts and
these bindings without changing either layout or extension.

### Retire a saved scene action or trigger safely

    python -B -X utf8 editor.py remove-scene-action PROJECT gate-control enter gate --dry-run
    python -B -X utf8 editor.py remove-trigger PROJECT gate-control --dry-run

Each output reviews one exact removal. To apply, repeat the corresponding
command with `--expected-plan-sha256 <PLAN_SHA256>` instead of `--dry-run`.
Review again if the scene, stock control scripts or event descriptors changed.
The command replaces only its own descriptor and leaves its format and path
in place even when its last entry is removed.

Trigger removal never cascades: if it is still used by a transform action,
a zone WAV cue or a trigger-driven alternate clip, the review reports all
those typed references and returns 1 without writing. Remove or redirect the
listed entries deliberately with their authoring commands, then run a fresh
trigger review. Scene action removal affects only its exact trigger/phase/
object tuple; other actions and their prerequisites remain. The stock
controller, world and environment are required; custom extensions are
refused because their script dependencies cannot be inferred. No script,
audio file, object, in-process state or save file is removed.

### Revise an existing native diffuse material

    python -B -X utf8 editor.py update-material PROJECT ID --fx resource/techniques/example.fx --technique MyTechnique --low resource/textures/low.dds --high resource/textures/high.dds --dry-run

Review the previous/proposed definitions, affected saved object IDs and the
returned plan SHA-256. To apply, run the same command with
`--expected-plan-sha256 <PLAN_SHA256>` instead of `--dry-run`. A changed
project root, saved scene, original material, texture profile or input asset
invalidates a prior plan. Both Low/High DDS must pass the native validation
even if only one quality is active.

This command replaces only an existing valid v1 diffuse descriptor. It
does not create materials, change material IDs or assignments, write
geometry/DDS/FX, add slots, or convert older or non-diffuse descriptors.
The same ID can be reused elsewhere in the project; the report lists its
direct uses in the saved scene. This is a material edit, not a live runtime
shader reload.

### Compare assets used by two saved scenes

    python -B -X utf8 editor.py compare-scene-resources "C:/authoring/Dock" "C:/authoring/Workshop"

Compare two separate validated native scene-v1 projects without assembling,
copying, saving, or launching either one. The report lists assets bound by the
source scene (including baked clip alternatives, GM textures, material files,
far LOD and authored sound cues), their owners, each target-path result and
both byte fingerprints when readable. Same-name different bytes are reported
even when each scene passes its own check. Assets used only by the target
are listed separately; unrelated target files are not treated as matches.
Exit 1 means source assets do not all match; invalid or unsaved inputs are
rejected rather than interpreted as empty catalogs. Run against quiescent
projects. This is not a migration or launch-compatibility check: it does not
compare settings, script dependencies, FX includes, undeclared imports,
generated aliases, or room/per-scene behavior.

### Inventory a PCM candidate before qualification

    python -B -X utf8 editor.py pcm-inventory "C:/build/Release/engine.exe" "C:/local/cache/allocator/bin" --viewer "C:/build/Release/windsbay-d3d11-viewer.exe"

This read-only inspection uses existing paths in place. It reports raw
hashes, ordinary and delayed imports, and the engine-to-allocator import
chain; the optional D3D11 viewer is reported separately from the runtime.
The bounded Windows/CRT classification is not a list of files to copy.
FMOD, unknown PE imports, non-matching allocator bytes and any missing
selected member fail the inspection. It does not inspect the complete
filesystem/package, static or header-only dependencies, or libraries
loaded dynamically outside the PE tables. The JSON is not a packaging
opinion: this command neither evaluates nor changes release eligibility.

### Check Windows release inputs before packaging

    python -B -X utf8 editor.py --release "C:/build/Release" --launcher "C:/build/Start WindsBay Project.ps1" release-check --tool "C:/build/windsbay-d3d11-viewer.exe" --project "C:/authoring/SavedScene"

This read-only command audits the exact binary selection used by guarded
export, plus each explicitly listed x64 PE tool (repeat `--tool` for tool DLLs).
The JSON receipt records SHA-256, byte sizes and ordinary and delay imports
and optional saved-scene resource validation. Missing or corrupt files,
unsupported release inputs and DX9/DDraw imports fail the command. No runtime
or tool DLL is loaded. It does not recursively discover tool dependencies,
license third-party binaries, prove a clean rebuild, or certify the GPU:
run a fresh isolated D3D11 preview and independently verify the eventual
guarded archive. This is separate from the editor's runtime availability check.

### Exporting a reviewed scene

The editor can export the current in-memory scene, including intentional unsaved
edits; exporting never saves the source. Save first if the archive should match
the on-disk scene. The native exporter verifies the editor's saved scene revision
before preparing the package, checks that the staged scene matches the reviewed
object set, and checks the same saved revision again before publishing the ZIP.
If another editor saved first, the scene file was removed/introduced, or Save is
in progress when publishing, no archive is installed: reopen, review, and retry.
Save and ZIP publication use the same short project lock. An arbitrary external
program ignoring that lock is not excluded, and this is not multi-file source
versioning; asset and runtime checks retain their existing scope.

### Named prerequisites for native trigger actions

`configure-scene-action PROJECT ZONE enter OBJECT ... --requires-flag supply-reported`
gates one existing transform on a project-provided named flag. It only supports
retriable `edges` zones, not `once`. Omitting the option preserves ordinary
behavior; replacing an action without the option intentionally removes the gate.
Only the conditioned transform is gated, not other actions, audio, cue or clip
subscribers. A flag change never replays an edge; leave and re-enter or wait for
the next applicable edge. Setting false does not start/undo an already committed
animation. This field is optional in the stock action schema-v1; older editor
builds reject a descriptor containing it rather than silently bypassing it.

A project script in an opted-in scene can publish validated authoritative state
with `WBEditorSetActionCondition(flag, WBEditorActionConditionEpoch(), value)`.
Only documented IDs and 0/1 values are accepted; the return value is the number
of configured actions matched (0 for unknown, invalid, stale or inactive). Every
new scene generation begins fail-closed and must be explicitly rehydrated after
load. This is native authoring glue, not a save format or a trust boundary
between a project and its own scripts. A scene without this feature has no added
script API, so also remove the project script calls when removing its final
condition. Stock static paired exports still exclude the action/trigger sidecars.
Signal Supply projects a verified existing quest state into the flag.

### Catalog of saved static scenes over one resource root

    python -B -X utf8 editor.py preview PROJECT PREVIEW_PARENT --catalog-scene terrace PROJECT/snapshots/terrace.json --catalog-scene yard PROJECT/snapshots/yard.json
    python -B -X utf8 editor.py build PROJECT INTERNAL.zip --catalog-scene terrace PROJECT/snapshots/terrace.json --catalog-scene yard PROJECT/snapshots/yard.json

Supply two to seven distinct named saved scene-v1 snapshots in the same stock
project, outside program/ and resource/. The current saved scene is primary;
Interact cycles through primary, the specified scenes in option order, then
primary again. The same saved catalog works in a verified/clean-restored
guarded archive using the existing launcher. Each scene is limited to 64
static objects. Material, clip and scene-scoped bindings aren't supported,
and a pair checkpoint cannot be combined with a catalog.

Preview/export review the shared GM/DDS closure for every scene. The native
runtime stages the candidate models off the active layer and commits only
after every model loads. A model that becomes unavailable on transition keeps
the current scene/epoch. Hot resource replacement in the same process is not
verified. Unknown, current, busy or stale requests are rejected. The existing named switch event
accepts destination and current epoch just as for a pair. This is not a
streamer, persisted catalog progress, live asset monitoring or a replacement
for the existing optional pair/checkpoint path.

### Rebalance existing PCM cues in one reviewed edit

    python -B -X utf8 editor.py mix-scene-audio PROJECT --edge hatch enter 0.2 --clip wheel tooth 0.4 --dry-run
    python -B -X utf8 editor.py mix-scene-audio PROJECT --edge hatch enter 0.2 --clip wheel tooth 0.4 --apply-plan REVIEWED_SHA256

Repeat either option with the exact existing cue identity. Gain is positive
at the existing runtime precision, at most 1; it is not a master volume.
The reviewed plan pins scene and stock bound assets, lists old/new values and
writes only the existing v1 audio descriptor. It never replaces a WAV, adds
or removes cues, affects another cue using the same recording, or saves half a
batch. Unknown or repeated identities, invalid current bindings and stale
reviews are refused. To reverse, review a new mix with the old gains from the
plan. Changes take effect next launch. No normalization, spatial audio,
streaming, live audition or system volume control is implied.

### Apply a variant to an exact existing stock group placement

    python -B -X utf8 editor.py apply-group-variant PROJECT OLD_TEMPLATE NEW_TEMPLATE --prefix MODULE --position 1 0 0 --yaw 30 --dry-run
    python -B -X utf8 editor.py apply-group-variant PROJECT OLD_TEMPLATE NEW_TEMPLATE --prefix MODULE --position 1 0 0 --yaw 30 --apply-plan REVIEWED_SHA256

Use the prefix, position, yaw and scale you used to place the old template.
Both templates must contain the same exact ordered member IDs and keep the
same anchor position and heading. The editor reconstructs the original
placements and compares every member, not only the prefix: it will not
overwrite a manually edited or missing member. This does not claim stored
instance provenance or upgrade groups globally. The review pins both
templates, the saved scene, stock authoring context and the bound runtime
assets of both states. Applying it replaces only the saved scene atomically;
membership, object IDs, order and all template/asset files stay unchanged.
A stale plan or failed scene preflight does not write. To reverse, review
the same anchored placement with the before/after templates swapped.

### Rename a trigger and its stock links in an independent scene copy

    python -B -X utf8 editor.py fork-renamed-trigger PROJECT old-id new-id NEW_DIRECTORY --dry-run
    python -B -X utf8 editor.py fork-renamed-trigger PROJECT old-id new-id NEW_DIRECTORY --apply-plan REVIEWED_SHA256

The command changes the trigger ID and its direct typed action, edge-audio and
edge-transition references in a validated, newly created project directory.
Scene placements, cue string, assets, unrelated links, and the original
project stay unchanged. Choose a new ID at the same sorted position so the
stock runtime preserves event order, even during simultaneous edges. The
review pins source files, exact IDs, destination and postimages; a stale plan,
occupied destination, non-stock script or unrecognized JSON sidecar refuses
without publishing a partial copy. Requires a stock editable Windows project.
This is not a custom extension refactor or a save migration.

### Author a new planar BSP wall or floor

    python -B -X utf8 editor.py create-bsp-panel PROJECT wall-panel --plane wall --width 2 --length 1.5
    python -B -X utf8 editor.py add PROJECT wall-placement wall-panel --position 0 0 0
    python -B -X utf8 editor.py inspect-scene-bsp PROJECT --require wall-placement

The command adds one original, untextured native GM in the project's existing
model directory, not a scene placement. It never replaces a same-name model
(including case variants). The wall starts at local Y=0, rises to length at Z=0
and is centered along X; a floor is centered on X/Z at Y=0, with its depth set
by length. Allowed extents are 0.1-50 native units; a standard wall uses +Z
normal and a floor +Y. For the verified workflow, place at unit scale using
stock Add/Transform. Render and collision triangles share the same vertices.
This is the existing stock planar leaf profile, not a BSP baker for imported
models, controller, solid volume, dynamic-body system or physics tuning tool.

### Inspect saved BSP providers before using a stock scene

    python -B -X utf8 editor.py inspect-scene-bsp PROJECT --require gate

Read-only inspection reports each saved placement's base GM as
verified-planar-leaf, no-bsp, unsupported, missing or corrupt.
The supported root-leaf profile is the one used by the stock gate, floor and
ramp references. The command checks declared section lengths, plane,
packed face and vertex indices, and nondegenerate triangles; it does not
bake collision. Unsupported includes complex native BSPs outside that profile,
not a failure by itself. A missing or corrupt model fails the command; an
explicit --require OBJECT also fails if that placement's model has no verified
leaf or the placement has a clip. Repeat --require for multiple placement IDs.

This inspects saved base models, not generated LOD proxies, animated frames,
collision layers, current transforms or runtime entity identity. It is not a
general GM validator or evidence that the game currently collides with that
placement. Existing check-scene, launch and export contracts are unchanged.

### Use one diffuse material across a stock static near/far LOD

Create and bind a native v1 Low/High diffuse material on a saved, unit-scale
static placement, then run the existing `configure-scene-lod` command with a
distinct lower-triangle far GM. Both geometries use the same validated FX
technique and the active texture quality. The editor checks both DDS variants
and both GM aliases; generated aliases live only in isolated launch staging.
No source GM, DDS, material, or scene placement changes when configuring LOD.
The distant geometry remains render-only. Clips, moved objects, custom scripts
and non-diffuse material descriptors remain unsupported for this workflow.

### Native alpha-cutout materials

Use the existing material authoring/binding flow with the exact reserved
FX technique `WindsBayMask50` (case-insensitive) and explicit BC3 diffuse
textures in both low and high qualities. Both must pass the normal DDS checks.
Only this native technique discards fragments where sampled texture alpha is
below 0.5. FX9 alpha flags alone do not enable cutout in D3D11. The ordinary
opaque stock material, water and HUD remain unchanged. A missing native texture
does not fall back to a solid masked draw. The stock editor preview/export checks
renderer support before using a bound cutout material.

This is masked color/camera-depth only: to avoid false solid shadows, masks do
not cast into the directional shadow or contact depth passes. There is no
translucent blending, transparent sorting, new collision shape or general FX
interpreter. For source-only usage see `reference-alpha-mask/README.md`.

### Native audio on a baked animation event

Use \`configure-clip-audio PROJECT OBJECT EVENT --wav resource/sounds/cog-lock.wav --gain 0.4\`
and \`remove-clip-audio PROJECT OBJECT EVENT\`. The named event must be authored
on the exact object's default clip or its reachable authored alternate. One PCM
WAV per (object, event) is allowed within the existing combined 16-cue scene cap.
Re-entry to the same event restarts its one-shot slot. A different object with
the same event does not borrow that cue. Use \`list-scene-audio\` to see both
kinds. The old trigger-edge commands and edge-only generated scripts are
unchanged. Removing an alternate that is still the only producer of an
authored cue is refused. Unload releases the entire scene's audio but leaves
independent voices alone; changing clip state is not a stop command.
Older editor versions reject the new kind rather than dropping it silently.
See \`reference-clip-audio/README.md\` for the original first-party example.

Use `check-scene PROJECT` before launch or build when audio vanishes. It
lists each bad PCM dependency with the actual resource path and its owning
object/event or trigger/phase. Launch and export apply the same check and do
not create a runnable copy while those references are unresolved. To change
a single missing binding, use its existing `configure-clip-audio PROJECT OBJECT
EVENT --wav resource/sounds/replacement.wav --gain 0.4 --replace-existing`
or `configure-scene-audio PROJECT TRIGGER enter --wav
resource/sounds/replacement.wav --gain 0.4 --replace-existing`, using the actual
phase and intended gain. The author supplies the validated replacement WAV;
preflight neither rewrites the project nor invents a fallback sound.

### Stock Interact toggle volumes

Use \`configure-trigger PROJECT gate-control --cue gate-control --min X Y Z --max X Y Z --use-toggle\`
and configure the existing paired enter/exit transform actions. The stock
controller's Interact ground point, not just movement or a continuously sampled
position, must be inside the volume. A matched use emits enter to enable and
exit to disable; it does not track physical pedestrian/camera bounds, cast a ray,
persist to saves or pass through an obstruction check. Reuse the stock
project-local Interact key mapping. Authored use volumes may not touch/overlap
each other, and stock Interact cannot be shared with a custom extension or NPC
patrol in this bounded version. Unload clears toggle state. Ordinary automatic
edges and once volumes are unchanged; their geometry can overlap because their
input streams remain separate. Existing automatic clip transitions and
flag-prerequisite policies still require dedicated \`edges\` zones, not use-toggle
zones. See \`reference-use-zone/README.md\`.

### Restore a guarded Windows export

Use the independent SHA-256 supplied with the artifact:
    python -B editor.py verify-export scene.zip --sha256 HASH
    python -B editor.py restore-export scene.zip D:/review/NewScene --sha256 HASH

The restore command reuses the verifier and reads the exact pinned archive
under a local Windows reader lock. It streams all verified members into a
private sibling directory, checks what was written and replaces nothing.
Only a completely staged folder becomes the named destination. Use a new
folder on a local fixed drive and choose a separate isolated InstanceDirectory
if subsequently launching with Start WindsBay Project.ps1. Restore itself
never launches the result or merges with any installed project/profile.
It supports the existing guarded Windows export policies only, without
qualifying any extra runtime. Older unguarded archives are still eligible for
the existing standalone verification, not this restore command.

### Static native render LOD

Use visual-only GM models on both sides. The stock swap replaces a member
of a layer also used by native collision queries, so even an existing LOD
descriptor fails validation when either model declares BSP. This keeps a
visual proxy from removing or adding physical contact with camera distance.
To recover a scene with a collidable base, run configure-scene-lod --remove:
the base model, collider and saved placement do not change. Combined
visual LOD and collision on the same placement is not supported.

One unit-scale, stationary stock scene object may use a cheaper stand-in:

    python -B editor.py configure-scene-lod PROJECT --object watchtower --far-model tower-low --distance 18 --hysteresis 2
    python -B editor.py check-scene PROJECT
    python -B editor.py configure-scene-lod PROJECT --remove

Use two aligned existing GM resources, with the same origin and appearance at
distance. The editor checks that the far mesh has fewer triangles. From the
authored object anchor, planar distance >= 20 changes to far, <= 16 changes to
near in the example, and 16..20 keeps the previous state. One mesh is attached
to the render layer at a time; the two meshes are preloaded. A failure to load
the optional model at runtime leaves the primary one visible. A normal export
still refuses missing or malformed authored assets before launch; it includes
the LOD descriptor and checks the dependency closure. Scene reload starts from
the near state and reevaluates distance. Profiles, unconfigured scenes and
stock controls are unchanged. No authored clip/material, action-driven object,
custom extension or static scene pair in this first render-only binding.
It does not author models, simplify them, alter collision, stream GPU memory,
change camera behavior, or benchmark GPU performance.

### Dwell on a native position-observed zone

A pressure plate or inspection station can wait before emitting its existing
enter edge. Configure a normal edges zone with a bounded dwell:

    python -B editor.py configure-trigger PROJECT pressure-plate --cue plate --min -1 0 -1 --max 1 1 1 --dwell-ms 500

Use the existing position-observed zone stream. A fresh sample begins counting;
several samples in one frame do not count as extra time. 250..5000 ms of
continuous sampled occupancy (native frame delta) is required. Outside or
invalid position, a gap beyond 150 ms, a long frame or unload cancels pending
progress. After an accepted enter, only a real outside position emits an exit;
a missing sample does not invent an exit. Unload resets without a synthetic
edge. Existing enter actions or audio cues receive the standard event only.
This does not assign a position provider, change camera/input, turn a
use-toggle into a hold-key interaction, persist time or add a new quest.
Once zones and use-toggle do not accept dwell. Omit the option for the original
immediate edges behavior. Older editors reject the optional descriptor field
rather than silently treating it as immediate.

### Authored native point light (Windows D3D11)

    python -B editor.py configure-lighting PROJECT day --point-light -1 1 2 3 1 0.62 0.4 2
    python -B editor.py check-scene PROJECT

Provide world position X/Y/Z, radius in authored scene units, linear RGB and
intensity. One optional point light is added to the existing non-legacy lit
geometry pass at startup. It is zero beyond its radius, falls off smoothly,
and illuminates faces toward the source. It doesn't light unlit surfaces, the
sky, HUD or water, and casts no shadows. Initially configure only direct-only
presets without sun/contact shadows or harbor water/shore. Positions are
bounded to [-1000,1000], radius .1..100, RGB [0,1] with a nonblack channel,
and intensity .01..8. Omit the option for the original preset with no local
light. Staging adds the validated property only to the detached engine.ini;
preview/export requires a D3D11 runtime with this feature, including an
explicit project INI setting. No older binary, runtime pin or deployment is
qualified by the source feature.

### Switch baked clips with an explicit interaction

    python -B editor.py configure-trigger PROJECT switch-zone --cue switch --min 0 0 -1 --max 2 2 1 --use-toggle
    python -B editor.py configure-clip-transition PROJECT OBJECT switch-zone ALTERNATE
    python -B editor.py list-clip-transitions PROJECT

With the stock scene controller, entering the use zone does not change the
clip. Use Interact from inside to start the alternate at its first frame;
use Interact again inside to restart the default at its first frame. Both
clips loop in their active state. Leaving or using Interact outside does not
toggle the clip; a scene reload resets it to the default. Existing trigger
actions and audio still receive the same enter/exit events. This uses the
same v1 transition descriptor and native scripts as position-driven edges.
A one-shot zone is not a two-state switch. Older editors reject this binding
during validation; no new native executable or blending is needed.

### Start the alternate clip on natural completion

    python -B editor.py configure-clip-sequence PROJECT OBJECT ALTERNATE
    python -B editor.py list-clip-transitions PROJECT

The collected default baked clip plays once. At the end of the last frame's
duration, the existing state switch starts the separately authored alternate
at its frame zero on the next runtime tick. The alternate loops. Frame
events continue through existing listeners, including authored audio cues;
only the source loop-wrap is replaced. No old state is retained across scene
reload. Each object has one transition: edge-triggered or completion, not
both. Use --replace-existing to replace the current one and the existing
remove-clip-transition command to remove it. Asset/pose/event budgets and
non-patrol restriction are unchanged. This is a baked-pose switch, not
skeletal crossfade or a general transition graph. No newer executable is
needed: the unchanged native script VM executes the materialized script.
Older editors reject the optional descriptor row, not silently loop it.

## Transfer stock input to another saved project

    python -B editor.py import-input DESTINATION DONOR/resource/environment/windsbay.input.json --dry-run
    python -B editor.py import-input DESTINATION DONOR/resource/environment/windsbay.input.json --apply-plan REVIEWED_SHA256

The snapshot is the existing strict v1/v2 stock input file, not a new
profile or format. The report identifies the effective before/after keys
and the exact destination revision. If the destination already has a
different saved input file, review again with --replace-existing and
include that same explicit option with --apply-plan. A modified snapshot,
scene, controller or destination assignment invalidates the plan. Only
the destination input descriptor is written; old projects, authored
scenes, resource files and OS key bindings are not changed. The stock
preview/export pipeline applies the setting on its next launch.

## Guard a deferred single-scene lifecycle request

An extension can store the current "wbSceneEpoch" when scheduling work and
submit its lifecycle operation with that same generation:

    Event("WindsBayEditorRequestSceneLifecycleAtEpoch", "ll", operation, capturedEpoch);

Operations remain 1 (unload) and 2 (reload), with the same deferred teardown
and first-valid-request priority. Capture the epoch when the task is queued;
do not read the current epoch only when a delayed callback fires. A stale,
zero or future epoch is ignored, without consuming a pending lifecycle slot.
After an explicit unload, the last epoch still identifies the idle scene
until a successful reload increments it. Do not persist the epoch or transfer
it to another runtime process.

The original one-argument WindsBayEditorRequestSceneLifecycle remains
available for immediate or legacy callers. Neither scene pairs/catalogs
nor authored progress or save formats use the new event.

## Require a stock BSP collider before preview

    python -B editor.py preview PROJECT OUTPUT_FOLDER --diagnostic --require-bsp wall-object

Repeat --require-bsp to check several exact saved placement IDs. The preview
requires the known stock planar-leaf GM profile for the specified unbound
static objects. It checks the exact asset bytes again in the staged scene
before allocating a profile or invoking the launcher. Missing or invalid
collision providers stop the preview. The result reports only verified
asset presence, not runtime collision ownership or proof of movement.
Custom projects, clip/material/LOD-driven required objects, pairs and
catalogs are outside this opt-in gate. Preview without the flag is unchanged.

## Undo and redo a placed group or row

Placing a template or row is one session history step. Undo removes all its
placements; Redo restores the same authored IDs and transforms. Before Redo,
the editor rechecks the linked models, textures and bindings for the saved
placements. If one model is unavailable, no member is restored, the selection
and history stay unchanged, and Redo can be retried after restoring the asset.
Removing a placement by Undo remains possible even if its model was lost.
External scene changes still block history, and only explicit Save writes the
scene. Reopening uses the last saved scene and starts a fresh history.

## Review and set a project texture quality

    python -B editor.py texture-quality PROJECT low --dry-run
    python -B editor.py texture-quality PROJECT low

The review lists the current/requested DDS, image dimensions, FX technique
and exact generated GM alias per affected saved placement/model. It includes
bound clip frames, alternate clips and the supported far LOD model. No files
are written on review. Applying performs the same checks before updating
only the project INI; an invalid bound v1 diffuse dependency refuses the
switch instead of saving a project preference that cannot be staged.
Scenes without diffuse bindings keep the previous INI-only behavior.
A report is a staging projection, not a graphics measurement; the setting
is applied on the next preview/export, not to an already-running window.

## Rename a static placement in an independent scene copy

    python -B editor.py fork-renamed-placement PROJECT old-id new-id NEW_DIRECTORY --dry-run
    python -B editor.py fork-renamed-placement PROJECT old-id new-id NEW_DIRECTORY --apply-plan REVIEWED_SHA256

The review identifies exact scene and typed sidecar changes with hashes.
On Windows the same reviewed inputs can be written to a new directory without
overwriting the source or an occupied destination. The placement keeps its
array position, pose, model and material. Stock trigger-action target IDs,
static LOD target IDs and saved selection membership follow the rename. A
rename that would reorder actions sharing an event is refused. Group template
members, resource names and cue names are separate IDs and are not renamed.

This command is limited to stock v1 static placements. It refuses clip/NPC
placements, NPC-driven targets, unknown descriptors or project-root files,
custom scripts/extensions and known saved state in the project directory.
It does not look for external profiles or migrate any checkpoint. Preview the
copy using a fresh editor preview profile, not an existing runtime save.

## Fork a stock scene without one saved placement

Close the editor or save the source first. Review and then create a new editable
project outside the original. This never removes anything from the source:

    python -B editor.py fork-without-placement PROJECT OBJECT_ID NEW_DIRECTORY --dry-run
    python -B editor.py fork-without-placement PROJECT OBJECT_ID NEW_DIRECTORY --expected-plan-sha256 HASH
    python -B editor.py check-scene NEW_DIRECTORY

Use the reported `planSHA256` for exactly that object, saved input revision and
destination. The review lists references that prevent the fork. Detach a
trigger action, NPC action/observer, clip transition/cue, LOD binding or named
selection explicitly before a new review. References are never removed for you.

On Windows the new directory is published only after the editable copy reopens
and passes native scene preflight. Existing directories are never overwritten.
All recognized authored resources, including the removed placement's model,
other placements, authored sidecars and saved selections are kept unchanged;
only the scene JSON in the fork omits the selected placement. Profiles,
recovery drafts, binaries, custom scripts/extensions and other top-level files
are not copied. This is a local stock-project workflow, bounded to 4096 files
and 512 MiB. Verify the fork through the existing Windows preview workflow.

## Exact local provenance review for a guarded PCM ZIP

    python -B editor.py verify-release-provenance EXPORT.zip --sha256 ARCHIVE_SHA
    python -B editor.py verify-release-provenance EXPORT.zip --sha256 ARCHIVE_SHA --evidence CONTRACT.json --evidence-sha256 CONTRACT_SHA --evidence-directory LOCAL_DIR

Provide independent pins from the reviewer, not hashes copied from the ZIP.
The read-only command verifies the existing technical manifest, recomputes
ordinary and delayed PE dependencies and reports missing, mismatched or
unverified release evidence. No input is mounted, extracted, executed, fetched,
edited or published. Exit 1 means evidence gaps; exit 2 means invalid scope,
archive or contract. Exit 0 means only evidence complete for human review.

Contract v1 fields: `provenanceSchemaVersion: 1`, `archiveSha256`, `runtime`
(exact name-to-SHA mapping for the three runtime PE members), `linkEvidence`
(null or a local `{file, sha256}` link receipt), and `components`. Link
receipt fields: `engineSha256` for exactly the bundled engine and `inputs`
(the component-to-role mapping reported by this measured profile, restricted
to static-link, compiled-header and import-library-and-dll).

Component IDs: windsbay-storm, sdl, zlib, spdlog, fmt, sentry-native,
fast-float, mimalloc and mimalloc-redirect. Each component record has
`notices` (archive member-to-SHA mapping) and `sourceEvidence`
(null or a local `{file, sha256, revision}`). Bind engine license to
LICENSE.txt; additional notice paths are direct `notices/*.txt`. Provide
nonempty local source artifacts or reviewed source receipts, not an already
compiled DLL. File names refer only to plain files immediately inside the
specified local evidence directory.

This verifies evidence references and bytes, not whether the evidence is
truthful, legally sufficient, or a full corresponding-source package. A
prebuilt redirect DLL or its upstream blob does not establish source
correspondence. Windows-provided imports are reported separately. The command
does not change approvals, runtime pins, the packager or release eligibility.

### Explain nested dependency failures in one saved scene

    python -B editor.py check-scene PROJECT

With a stock editable schema-1 scene, `dependencyIssues` explains each
reported resource through its typed owner chain: declared project resource or
placement, material/clip, exact effect, Low/High DDS, indexed clip-frame GM
or mesh texture, and an authored trigger/clip PCM cue. Missing or invalid
files in independent branches do not hide one another. Existing aggregate
`issues` and exit codes remain; exit 1 denotes a diagnosed failure. An
unreadable descriptor or unsupported schema is not used to invent dependency
paths. Script-only projects keep the previous check. This command does not
inspect arbitrary custom script resource references or migrate an older scene.
The normal Project open/build/preview safety checks stay strict.

### Preview a separate saved static project as scene B

    python -B editor.py preview PROJECT_A PREVIEWS --alternate-project PROJECT_B --diagnostic --wait

This is the existing stock two-scene preview and runtime switch, but B can
supply its own referenced GM and direct DDS assets. Only their validated
closure joins the detached preview. A and B are never edited. Same-name
resources can be shared only when path spelling and bytes are identical;
rename conflicting assets in the authoring project before trying again.
An invalid alternate fails before the launch profile is created. Choose
non-nested projects and an existing preview parent outside both projects.

The preview uses A's runtime, camera, environment, controller and existing
scene-switch route. B contributes no scripts, settings, material or clip
bindings, scene events or profile. This is limited to one independent static
schema-1 project, not streaming, import/merge, package or checkpoint support.
`--alternate-scene` keeps its existing shared-root behavior.

### Preserve native settings when recovering a saved-layout draft

A detached recovery fork keeps saved project-local input mappings and the
existing static LOD binding, including its far GM and referenced textures.
These authored runtime settings are separate from the layout-only recovery
snapshot. The fork uses their current saved bytes when reviewed, refuses
changes during copying and never writes to the original project. Missing or
invalid required assets still reject recovery. Native scripts and general
gameplay saves are not migrated.

### Build and verify a guarded internal ZIP with a separate static scene B

    python -B editor.py build PROJECT_A INTERNAL.zip --alternate-project PROJECT_B
    python -B editor.py verify-export INTERNAL.zip --sha256 REVIEWED_SHA
    python -B editor.py restore-export INTERNAL.zip NEW_DIRECTORY --sha256 REVIEWED_SHA

The same separate-project GM/DDS closure used in preview is now included in
the existing guarded internal export instead of manually merging resources
into the primary authoring project. Scene B supplies only its saved static
placements and validated reachable GM/DDS. Before the final no-overwrite
publication both project writers are briefly locked; a changed saved A/B
scene, B asset or A/B sharing arrangement aborts. The restored package
uses A's runtime and configured interaction route as before.

This does not change Windows runtime eligibility, license/provenance
requirements or redistribution permissions. It does not enable checkpoints
for separate-source pairs, extra scripts from B, dynamic streaming, or
arbitrary resource namespaces. Existing --alternate-scene behavior remains
unchanged, including its previously supported paired checkpoint path.

### Author a marker on an existing baked clip

    python -B editor.py configure-clip-event PROJECT CLIP EVENT --add 1
    python -B editor.py configure-clip-event PROJECT CLIP EVENT --move 1 2 --dry-run
    python -B editor.py configure-clip-event PROJECT CLIP EVENT --move 1 2
    python -B editor.py configure-clip-event PROJECT CLIP EVENT --remove 2

Indices are zero-based in the existing clip. A marker is the exact frame and
event ID, so the same ID on another frame is not silently selected or erased.
Use the ordinary configure-clip-audio command to bind a PCM WAV by object and
event ID. Changing a marker preserves the saved audio mapping; deleting the
last reachable producer for an existing cue is rejected, so detach that cue
explicitly first. Reported owners show default and alternate clip uses.
Only the v1 clip descriptor is written; dry-run validates without persisting.
This covers saved stock editor projects, not custom extension script consumers,
animation import, blend graphs or a different clip format.

### Check a recovered draft before saving

    python -B editor.py recover-scene PROJECT --inspect
    python -B editor.py recover-scene PROJECT --preview NEW_DIRECTORY --sha256 SNAPSHOT_SHA256

This Windows-only hidden diagnostic checks the same stock project and
pinned draft as recover-scene --to, then runs ordinary D3D11 hardware
Preview from a temporary source fork. Use a new destination outside the
source, editor profile and runtime; even existing empty paths are refused.
The original scene and recovery snapshot stay unchanged. Only the detached
runtime instance and fresh profile are retained. SavedSceneSHA256 in the
output identifies the recovered scene; RecoveredDraft.baseSceneSHA256
identifies its saved base. To retain a source copy, explicitly use --to.

### Repair a missing WAV shared by scene cues

    python -B editor.py relink-scene-audio PROJECT resource/sounds/old.wav resource/sounds/replacement.wav --dry-run
    python -B editor.py relink-scene-audio PROJECT resource/sounds/old.wav resource/sounds/replacement.wav --apply-plan REVIEWED_SHA256

For an already-authored stock scene that references the same missing WAV in
at least two cues, review every affected owner, phase/event and unchanged
gain before repairing the descriptor in one write. The replacement must
already be a valid local PCM WAV. Apply checks the exact reviewed cue,
scene, resource and producer inputs under the stock editor writer lock.
If the original reappears, the replacement is invalid, or another
referenced cue remains invalid, nothing is written. No WAV or object is
modified or imported; this does not change running instances or the PCM
runtime/export policy. Use check-scene and the normal guarded build to
validate and run the repaired project.

### Repeat a stock native capture

    python -B editor.py repeat-preview PROJECT NEW_DIRECTORY --adapter hardware

Runs two unchanged, saved stock scene previews in new isolated profiles.
Use one explicit hardware or WARP adapter per comparison; do not combine
their results. This requires one real packed RGB P6 per run and distinct
first-draw and capture counter records. The receipt includes exact input
and pixel hashes, dimensions, renderer, draw counts and transient upload
counters. A mismatch or missing/ambiguous capture fails, retaining the
two diagnostic profiles for inspection. The normal preview command and
runtime/package policy are unchanged. No FPS, timing or release threshold
is inferred from these two frames.

### Fork a saved stock scene as a new authoring project

    python -B editor.py fork-saved-scene SOURCE NEW_DIRECTORY --id new-project --dry-run
    python -B editor.py fork-saved-scene SOURCE NEW_DIRECTORY --id new-project --apply-plan REVIEWED_SHA256

This is an editable v1 static scene copy, not a runtime export, migration,
merge or whole-directory backup. The exact saved scene is retained and
only the new project's manifest identity changes. Stock program sources,
declared stock foundation files, bound assets and their typed dependencies
(for example both material DDS variants), existing stock scene settings and
named selections remain editable. Unused resources, template libraries,
profiles, builds and recovery data are not copied. The plan lists bound
assets and hashes; a missing/stale dependency or occupied destination
fails without publishing a partial project. Custom scripts, animated scenes
and extra manifest dependencies outside the checked closure are refused.

### First rendered pose of authored clip transitions

Stock baked clips with an authored alternate keep pose zero visible in the
renderer tick where the state is entered. This applies to the first
default pose after scene load, the trigger-driven switch and return, and
the alternate entered on natural completion. Frame-zero events still
fire when the state begins; time from before the switch is not charged
against that pose. A normal clip with no transition keeps its prior
timing. This is not a renderer FPS guarantee or a rule about how many
images are shown for later poses.

### Guarded package script dependencies

Guarded build, verify-export and restore-export check ordinary quoted
project-local .c includes reachable from both manifest entry points.
Includes are resolved from project/program, as in the Windows runtime,
not from the including file's subdirectory. A missing reachable local
include is reported with its inclusion chain before publication or
restoration. Unreferenced scripts and include text in comments are not
treated as dependencies. This check does not execute or compile scripts,
resolve external libraries or paths, or change legacy unguarded archives.

### Undo, redo and save a stock batch model rebind

In the stock editor model, a rebind of multiple existing placements is one
session-history entry. Undo and Redo validate the GM and its linked resources
in the direction being restored. If a dependency or the scene revision is
missing/stale, the placement set and history cursor do not change.
An explicit Save rechecks model changes on existing placements against the
last saved revision, so a dependency lost after a valid history step cannot
silently be written into those changed bindings. Restore the dependency
or reload a changed scene before repeating. Reopening begins a fresh
history as before; this is not a persistent journal or a new GUI command.
