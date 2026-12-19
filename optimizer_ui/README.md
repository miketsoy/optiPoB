# PoE2 Tree Optimizer UI — прототип

Отдельное окно исследования Парето-фронта на **PySide6 + pyqtgraph**. Оно читает готовый `pareto_front.json` или live-feed, который оптимизатор публикует во время поиска, и через локальный мост `Modules/OptimizerBridge.lua` показывает выбранного кандидата в открытом PoB (предпросмотр или сохранение нового Spec).

## Оптимизатор внутри PoB (основной режим, панель Tree tab)

Кнопка **Optimizer...** на вкладке Tree открывает панель в нижней полосе вкладки; повторное нажатие закрывает. Отдельное окно, фокус, topmost и локальный TCP для этого режима не нужны: клик, preview и перерисовка дерева происходят в одном процессе PoB.

- Панель читает `POB_OPTIMIZER_FEED` (если задан), иначе `<папка PoB>/_pob_headless/opt2/out/live_front.json`, иначе `<папка PoB>/pareto_front.json`. Фид перечитывается раз в 2 с; выбор сохраняется по `state_key` и при том же состоянии preview не повторяется.
- **Итем-сеты — отдельные серии.** Панель читает `_pob_headless/opt2/out/item_sets/set_<id>/live_front.json` для каждого итем-сета активного билда. У каждого сета свой цвет в scatter; слева колонка `ITEM SETS`: цветной чекбокс показывает/скрывает фронт этого сета для совместного сравнения (несколько сетов можно показывать одновременно), клик по названию/строке сета запускает для него фоновую переоптимизацию. Галочки сохраняются в `_pob_headless/opt2/out/optimizer_ui_prefs.json`. Старый единый `live_front.json` показывается только как legacy-фронт, если у билда нет итем-сетов (или мост тестовый).
- Scatter: X = EHP, Y = DPS. Точки имеют цвет своего итем-сета, один размер; выделение выбранной/наведённой — белая рамка. Точки, не удовлетворяющие текущим ограничениям (вне диапазона EHP или без обязательной ноды), рисуются с alpha 0.28 (приглушены). Наведение показывает название сета, id, DPS, EHP и число узлов; клик по точке сразу вызывает `OptimizerBridge:PreviewTree` с `itemSetId` (теневой PassiveSpec, исходный Spec не меняется) — **PoB переключает активный итем-сет на сет этой точки**, чтобы DPS/EHP в сайдбаре соответствовали выбранному результату; дерево и цифры обновляются в следующих кадрах. `state_key` одинаковых деревьев из разных сетов различается составным `selectionKey` (`set:<id>|<state_key>`), поэтому это две разные точки сравнения.
- **Диапазон EHP**: две синие вертикальные линии-маркера на оси EHP (подписи `min`/`max`, пока граница не задана). Потяните маркер мышью — граница защёлкивается на круглом шаге; вне зоны затемняется. Значения и обязательные ноды автоматически сохраняются в `_pob_headless/opt2/out/optimizer_constraints.json` (атомарно, tmp + rename). Кнопка `Reset EHP range` снимает обе границы (обязательные ноды не трогает). Границы входят в X-extent графика, поэтому маркеры остаются достижимыми, даже если feed уже отфильтрован по диапазону.
- **Обязательные ноды**: слот `MANDATORY` слева под кнопками. Пока панель открыта, **Alt+ПКМ по ноде дерева** добавляет/убирает её из списка (обычный ПКМ по-прежнему аллоцирует). В списке — имя и `x` для удаления; при наведении на строку заголовок показывает `mandatory #id | name`. Обязательные ноды подсвечиваются в дереве **золотым кольцом** (`PassiveTreeView:Draw`), поиск (красное кольцо) и heatmap не ломаются. **Jewel-сокеты (`Socket`) теперь тоже можно делать обязательными**: они входят в passable-компонент оптимизатора, а `FreezePolicy` разрешает пустой сокет, только если он явно в mandatory. Ноды вне достижимого компонента графа (вознесение, mastery и т.п.) по-прежнему отклоняются с сообщением.
- Панель — **нижний drawer**: пока она показана, `TreeTab:Draw` резервирует под неё `GetDockHeight(viewPort)` (до 360 логических px) и уменьшает treeViewport, так что дерево не перекрывается. Внутри нижней полосы панель начинается на уровне `powerReportList:GetPos()`. Если **Power Report** открыт, панель занимает свободную часть справа от таблицы; без отчёта — слева (до 960 px ширины, чтобы помещались колонка итем-сетов, кнопки и scatter). Позиция пересчитывается каждый кадр.
- `Prev` / `Next` — перебор точек, каждая новая точка сразу preview. Клавиши-стрелки панель не обрабатывает.
- `Refresh snapshot` — `OptimizerBridge:ResetBaseline()`: снимает активный preview, заново берёт baseline и повторяет выбранную точку. При `STALE_SNAPSHOT` панель блокирует автопредпросмотр и просит нажать Refresh; клики при этом меняют только выбранную (pending) точку, которую Refresh затем применяет.
- **`Recalculate`** (верхняя кнопка в колонке действий) запускает фоновый пересчёт для итем-сета выбранной точки, а если точка не выбрана — для активного итем-сета PoB. Это же делает **клик по названию итем-сета** в колонке `ITEM SETS`. Перетаскивание ручек EHP и Alt+ПКМ только сохраняют ограничения — **сам расчёт они не пересчитывают**, поэтому после изменения ограничений нажмите `Recalculate` или кликните имя нужного сета. Кнопка `Refresh snapshot` только обновляет снимок дерева/предпросмотра, а не запускает оптимизатор.
- `Save as Spec` — явный `CommitSpecs` выбранной точки (добавляет обычный Spec, ставит `modFlag`), затем новый baseline. Автоматически не вызывается. `Close` при активном preview возвращает исходное дерево (`RESTORE_BASELINE`); выбранный итем-сет остаётся тем, на который переключил последний клик.
- Код: `Modules/OptimizerPanel.lua` (панель, ввод, отрисовка), `Modules/OptimizerBridge.lua` (`TogglePanel`, `_ensurePanel`, `ResetBaseline`, `StartOptimizer`), `Classes/TreeTab.lua` (кнопка), `optimizer_ui/optimizer_runner.py` + `run_optimizer.vbs` (фоновый расчёт по итем-сету). Внешнее окно PySide (`python -m optimizer_ui`) осталось как отдельный инструмент: кнопка `Optimizer...` его больше не запускает, `LaunchOrFocusUI` в мосте сохранён, но из UI не вызывается.
- Снимок панели (архивный): `_archive/screenshots/preview_in_pob.png`.
- Раскладка: колонка `ITEM SETS` (цветные чекбоксы + имена + число точек/`RUN`/`ERR`), колонка кнопок `Recalculate`, `Prev`, `Next`, `Refresh snapshot`, `Save as Spec`, `Close`, `Reset EHP range` и список `MANDATORY` под ними; справа заголовок (caption/hover-инфо), scatter и одна строка статуса. Оси подписаны круглыми тиками внутри поля графика (без отдельных строк под осями).
- Ограничения v1: нет зума/панорамы scatter и поиска по названию; высота нижнего drawer до 360 px; новый Lua-код читается только при перезапуске PoB.

## Запуск

Из корня рабочей папки PoB:

```powershell
.\.venv-optimizer-ui\Scripts\python.exe -m optimizer_ui
```

Или `optimizer_ui\launch.cmd`.

Другой фронт и необязательный baseline:

```powershell
.\.venv-optimizer-ui\Scripts\python.exe -m optimizer_ui --data path/to/front.json --baseline path/to/baseline.json
```

Если окружение создаётся заново (используется pip системного Python; самому venv pip не нужен):

```powershell
python -m venv .venv-optimizer-ui
python -m pip --python .\.venv-optimizer-ui\Scripts\python.exe install -r optimizer_ui\requirements.txt
```

Снимок статического режима (архивный): `_archive/screenshots/preview.png`.

## Живое обновление точек

Оптимизатор при заданном `--feed-out` пишет компактный JSON-снимок текущего фронта после каждого обработанного gap-target или LNS-сида. Статус меняется с `running` на `finished`; архив остаётся источником истины. Запись атомарная: временный файл + `os.replace`.

Терминал 1 — запуск оптимизации, например:

```powershell
python _pob_headless\opt2\gap_split.py --archive-in _pob_headless\opt2\out\archive_b103_start.pkl --budget 103 --workers 8 --effort quick --feed-out _pob_headless\opt2\out\live_front.json
```

`--feed-out` также поддерживается в `_pob_headless\opt2\lns_opt.py`.

Терминал 2 — окно, которое следит за файлом:

```powershell
.\.venv-optimizer-ui\Scripts\python.exe -m optimizer_ui --data _pob_headless\opt2\out\live_front.json --watch
```

Интервал опроса по умолчанию 500 мс (`--watch-interval-ms`). При обновлении выбранная точка сохраняется по устойчивому `state_key` — хешу состава узлов и выборов атрибутов, — даже если её индекс `idx` изменился. Если состояние вышло из фронта, выбирается новый knee. Готовый пример live-feed: `_pob_headless\opt2\out\live_front.json`.

Можно также проецировать уже готовый архив без запуска поиска:

```powershell
.\.venv-optimizer-ui\Scripts\python.exe _pob_headless\opt2\live_feed.py --archive _pob_headless\opt2\out\archive_b103_start.pkl --out _pob_headless\opt2\out\live_front.json
```

## Ограничения оптимизатора (EHP-диапазон и обязательные ноды)

Панель в PoB пишет `_pob_headless/opt2/out/optimizer_constraints.json` (путь можно переопределить env `POB_OPTIMIZER_CONSTRAINTS` — тем же занимаются тесты):

```json
{"schema":"optimizer-constraints/v1","ehp_min":8000.0,"ehp_max":16000.0,"mandatory_nodes":[4]}
```

- `ehp_min` / `ehp_max` — `null` = граница не задана; `mandatory_nodes` — отсортированные id пассивных нод PoB, включая jewel-сокеты (`Socket`).
- `optimizer_constraints.py` — общий модуль чтения/валидации (`load_constraints`, `filter_archive`, `ehp_filter_archive`, `repair_state`). `gap_split.py`, `lns_opt.py`, `epsilon_opt.py`, `optimizer.py` читают файл сами; если файла нет — поведение прежнее.
- `Optimizer` / `EpsOptimizer` / `EpsLNSOptimizer`: состояния вне `[ehp_min, ehp_max]` получают штраф к guidance-value и **не** попадают в архив и не принимаются; `record` требует все mandatory-ноды; `removal_candidates` не трогает mandatory; `greedy_fill_many` допускает только кандидатов, добавляющих недостающую mandatory-ноду (при необходимости — более длинные пути); `repair_seed` добавляет в seed-состояние кратчайшие пути к mandatory-нодам (лишние листья отрезает) и добивает до goal-размера.
- `gap_split.py` / `lns_opt.py` перечитывают файл на каждом раунде/сиде: изменение из панели применяется к следующему раунду/сиду без перезапуска (невалидный файл — предупреждение в лог, остаются прежние ограничения). `epsilon_opt.py` и `optimizer.py` берут ограничения на старте.
- Front/seed-выборка для gap/lns фильтруется только по EHP-диапазону (`ehp_filter_archive`): старые состояния архива без mandatory-нод остаются сидами, `repair_seed` добавит ноды. Жёсткая проверка mandatory — в `record`/accept.
- `--feed-out` публикует только состояния, удовлетворяющие активным ограничениям (и диапазон, и mandatory); без ограничений — как раньше.
- JSON с BOM тоже читается (`utf-8-sig`).

### Пересчёт из панели: `Recalculate` / клик по итем-сету

Ограничения и ручки EHP только сохраняются; чтобы применить их к фронту, нажмите **`Recalculate`** (активный итем-сет PoB или сет выбранной точки) либо кликните **название итем-сета** в колонке `ITEM SETS` (запуск именно для этого сета и переключение PoB на него). Чекбокс только скрывает/показывает уже посчитанную серию и расчёт не запускает.

- `OptimizerBridge:StartOptimizer(itemSetId)` пишет `_pob_headless/opt2/out/item_sets/set_<id>/request.json` (полный XML снимка с активным этим item set, constraints path, бюджет) и запускает `wscript optimizer_ui/run_optimizer.vbs` → `pythonw -m optimizer_ui.optimizer_runner`. Ничего не блокируется, консольных окон нет; воркеры `pool.Worker` запускаются с `CREATE_NO_WINDOW`.
- `optimizer_runner.py` проверяет, что активный сет в XML совпадает с запросом, снимает фактические baseline `F0/E0` и пороги через headless-пробу (`optimizer_ui/baseline_probe.lua`), делает all-Strength копию снимка только для `AttributeSolver` и переоценивает компактный warm-start: старый глобальный фронт + до 300 состояний прошлого архива этого сета + текущее дерево. Отсутствующие mandatory-ноды добавляются через `repair_state`. Затем короткий constraint-aware drop/refill sweep (quick, 12 воркеров, ~20 с поиска + ~4 с старта) публикует результат **только** в `item_sets/set_<id>/live_front.json`; полный архив — `archive.pkl` для следующего пересчёта этого же сета.
- `live_front.json` теперь несёт `itemSet: {id,title,buildName}` и `constraints`; `run_state.json` — `starting`/`running`/`finished`/`error` (панель показывает `RUN`/`ERR`, читает фазу и ошибку). `FeedWriter`/`build_feed` принимают `item_set=`; старые вызовы без него дают прежний формат.
- При пересчёте из preview мост сначала восстанавливает baseline-дерево, затем переключает итем-сет и снимает свежий baseline. Снимок для оптимизатора — это текущее дерево PoB (не preview).

## Что уже работает

- интерактивный scatter: колесо мыши — масштаб, перетаскивание — изменение области просмотра, кнопка «Сбросить вид» возвращает исходный масштаб;
- наведение на точку показывает её DPS/EHP в строке под графиком;
- клик по точке обновляет правую карточку: название, флаги knee/baseline, DPS, EHP, отклонение от baseline, атрибуты, требования и число узлов;
- кнопки «Предыдущая/Следующая» и клавиши `←`/`→` перебирают точки фронта;
- «Открыть JSON…» загружает другой массив точек или live-feed;
- live-режим (`--watch`) подхватывает атомарные обновления файла без перезапуска окна и сохраняет выбранное состояние;
- при подключённом мосте выбор точки (клик по scatter, «Пред./След.», `select_point`) **сразу** запускает `PREVIEW_TREE` — выбранное дерево показывается в PoB без нажатия кнопки; баннер «Предпросмотр в PoB: …». Без моста выбор точки ничего не отправляет (демо-баннер и сигнал `handoff_requested(FrontPoint)` — только по кнопке «Вернуть дерево в PoB»).
- автопредпросмотр не повторяется, если `state_key` выбранного состояния не изменился (повторный `select_point` с тем же idx, live-перерисовка feed с сохранением выбора). Новый `state_key` (другая точка или обновлённый feed) — новый preview.
- «Вернуть дерево в PoB» при подключённом мосте — явный повтор предпросмотра (в т.ч. после ошибки); «Сохранить в PoB как новое дерево» добавляет его отдельным Spec и автоматически не вызывается.

## Форматы данных

Поддерживаются:
1. Старый массив точек: `idx`, `F`, `E` обязательны; также используются `title`, `nodes`, `choices`, `Str`, `Dex`, `Int`, `ReqStr`, `ReqDex`, `ReqInt`, `knee_chord`, `knee_utopia`, `baseline_dominator`.
2. Объект `optimizer-feed/v1`: `status`, `generation`, `updatedAt`, `baseline: {F0,E0}`, `summary`, `points`; у item-set-scoped фронта также `itemSet: {id,title,buildName}` и `constraints`. Каждая точка содержит `state_key`, `nodes` и `choices`. `state_key` — хеш дерева; принадлежность сету хранится рядом (`itemSet` в файле, `selectionKey = set:<id>|<state_key>` в панели).

Baseline — JSON-объект с `E0` и `F0`; без него график и карточка работают, но дельты не показываются.

Для первого формата `state_key` вычисляется из `nodes`/`choices`; если узлов нет, используется позиционный `idx`. Индекс — только позиция на фронте, не идентификатор кандидата.

## Проверка

Headless-проверки панели (весь прогон unittest — **69 тестов**): `test_pob_panel.py` запускает через `_pob_headless/run_pob.py` Lua-скрипты `pob_panel_check.lua` (клик/дедуп/live-перерисовка/STALE/Refresh/commit/close + jewel-сокет в mandatory), `pob_panel_routing_check.lua`, `pob_bridge_reset_check.lua`, а также новые `pob_itemset_bridge_check.lua` (STATUS/GET_BUILD с двумя item set, переключение PreviewTree с сохранением snapshotId, StartOptimizer/request.json) и `pob_itemsets_panel_check.lua` (две серии, чекбоксы/сохранение видимости, составной selectionKey, клик по точке меняет itemSetId, клик по имени запускает пересчёт, Recalculate, run_state error). `test_optimizer_constraints.py` покрывает jewel-сокеты в passable/constraints/FreezePolicy, помощники раннера и новые поля feed. Вручную 18.12.2026 проверен полный headless E2E: `StartOptimizer(1)` → wscript → pythonw-раннер → `run_state finished`, `live_front` из 19–20 точек, все содержат mandatory #44424 и лежат в EHP 5000..8600; окна воркеров после фикса `CREATE_NO_WINDOW` не появляются.

```powershell
& .venv-optimizer-ui\Scripts\python.exe -m unittest optimizer_ui.tests.test_pob_panel -v
```


```powershell
$env:QT_QPA_PLATFORM='offscreen'; $env:QT_QPA_FONTDIR='C:\Windows\Fonts'
.\.venv-optimizer-ui\Scripts\python.exe -m unittest discover -s optimizer_ui.tests -t .
```

## Мост PoB (Loopback JSONL)

`Modules/OptimizerBridge.lua` стартует в GUI-процессе PoB при открытии билда (хук в `Modules/Build.lua`: `Init`/`OnFrame`/`Shutdown`). В headless-воркерах (`_G.__callbackTable__ ~= nil`) мост не создаётся. Кнопка `Optimizer...` на вкладке дерева запускает `optimizer_ui\launch.vbs` → `pythonw.exe -m optimizer_ui --keep-pob-focused` (через `wscript.exe`, без консольного окна).

Транспорт: TCP `127.0.0.1`, порт выдаёт ОС (bind на порт 0), одно JSON-сообщение на соединение, ответ — одна строка JSON. Каждый запрос содержит одноразовый `token` экземпляра и `id`. Фиксированные порты и `SO_REUSEADDR` на Windows позволяли двум окнам PoB слушать один порт и путать экземпляры — поэтому порт только эфемерный. Discovery-файл `pob_optimizer_bridge_<port>_<nonce>.json` пишется в `%LOCALAPPDATA%\PoE2TreeOptimizer`; если каталог недоступен для записи — fallback в `<папка PoB>\optimizer_bridge_discovery` (ищется окном). Файл удаляется при `Shutdown`; при нескольких окнах PoB — несколько файлов. Окно опрашивает `STATUS` каждые 1.5 с (QTimer, без потоков), таймаут 1.5 с, разрыв — только после 3 неудачных опросов подряд; `GET_BUILD` — таймаут 8 с и автоповтор при таймауте. Бейдж: `PoB: подключён · <build>`, `PoB: жду снимок…`, `ДЕМО · PoB не подключён`.

**Фокус окна PoB.** SimpleGraphic вызывает `OnFrame` только когда окно PoB активно; когда фокус у окна оптимизатора, кадры PoB останавливаются и мост не отвечает. Поэтому окно, запущенное кнопкой, создаётся с `--keep-pob-focused`: `WA_ShowWithoutActivating`, `WindowDoesNotAcceptFocus`, `WindowStaysOnTopHint`. Оно остаётся поверх PoB и принимает клики мышью, но не активируется — PoB остаётся активным и продолжает крутить кадры. Клавиши-стрелки (QShortcut) в этом режиме не работают — используйте кнопки «Пред./След.». При ручном запуске без флага окно активируется как обычно, и для обработки моста нужно кликнуть по окну PoB (или запускать с `--keep-pob-focused`).

Команды:

| Команда | Что делает |
| --- | --- |
| `STATUS` | имя билда, активный Spec, список `itemSets` (`id,title,active`), `activeItemSetId`, `snapshotId` baseline, `previewActive`, `previewItemSetId`, `outputRevision`, FullDPS/TotalEHP, флаг изменённости |
| `GET_BUILD` | `build:SaveDB("optimizer-live")` из памяти (не с диска) + запоминает baseline и `snapshotId`; возвращает `itemSets` |
| `PREVIEW_TREE` | по `nodes`/`choices`/`itemSetId` переключает PoB на нужный item set и создаёт **теневой** `PassiveSpec`; исходный Spec и `specList` не меняются |
| `RESTORE_BASELINE` | возвращает исходное дерево из baseline и убирает предпросмотр |
| `COMMIT_SPECS` | добавляет полноценные `PassiveSpec` в `specList`, делает выбранный активным, ставит `build.modFlag = true` (сохранить — Ctrl+S в PoB) |
| `START_OPTIMIZER` | `{itemSetId}` → пишет request для этого сета и фоново запускает `optimizer_runner`; ответ содержит `started,itemSetId,runDir,requestPath` |

Безопасность и границы:

- `snapshotId` = sha1 от XML `SaveDB` с удалёнными производными `<PlayerStat>`/`<FullDPSSkill>` и атрибутом `activeItemSet` у `<Items>` (переключение видимого сета — не правка билда; все `<ItemSet>` и предметы остаются в хеше). `PREVIEW_TREE`/`COMMIT_SPECS` со старым `snapshotId` или изменившимися входами получают `STALE_SNAPSHOT`; кнопка «Обновить снимок PoB» заново снимает входы.
- Preview — отдельный объект вне `specList`, поэтому `TreeTab:Save`, `GET_BUILD` и loadout-ы его не видят; закрытие окна оптимизатора с активным preview вызывает `RESTORE_BASELINE`. На время preview `build.spec` указывает на теневой Spec, а `treeTab.activeSpec` остаётся на baseline.
- Применяется только дерево: `nodes`, `choices` (индекс атрибута 1/2/3 = Strength/Dexterity/Intelligence из `AttributeSolver`). Класс/вознесение, предметы, камни, конфиг, джевелы в расчёте остаются из baseline. При выборе точки фронта дополнительно переключается **активный итем-сет** (если он другой) — это вид, а не изменение предметов.
- Явно отклоняются (`APPLY_FAILED: UNSUPPORTED_*`): mastery-выборы, weapon-set пассивы, variant overrides — в live-feed их нет, молча терять их нельзя. Неизвестный узел/атрибут тоже отклоняется.
- Окно показывает предпросмотр автоматически при смене выбранной точки (`_auto_preview` → `_preview_point`), а по кнопке «Сохранить в PoB как новое дерево» вызывает commit; в баннере — результат или причина отказа. Ошибки `CONNECTION`/`APPLY_FAILED`/`UNSUPPORTED` показываются в баннере и не роняют окно; повтор того же состояния не шлёт запрос. После `STALE_SNAPSHOT` автопредпросмотр блокируется до «Обновить снимок PoB» (успешный `_resync_snapshot`) или нового подключения; ручная кнопка остаётся явным повтором. Если снимок ещё не получен, выбор точки баннером просит обновить снимок, запрос не шлётся.

Live-проба против запущенной копии PoB (не запускать на рабочем билде без нужды):

```powershell
$env:POB_OPTIMIZER_DISCOVERY_DIRS = '<путь к optimizer_bridge_discovery тестовой копии>'  # если используется fallback-каталог
.\.venv-optimizer-ui\Scripts\python.exe -X utf8 -m optimizer_ui.tests.pob_bridge_probe
```

Она проверяет `STATUS → GET_BUILD → PREVIEW_TREE → GET_BUILD(без утечки preview) → RESTORE_BASELINE → COMMIT_SPECS → STALE_SNAPSHOT`; DPS предпросмотра сверяется с точкой фида. В E2E использовалась копия установки в `.pob_bridge_test` с тестовым билдом (удалена после проверки).

## Границы прототипа

- Мост не включает автоматический Compare-режим и не блокирует ручное редактирование дерева во время предпросмотра; при правке узлов/атрибутов вручную предпросмотр может разойтись с точкой фида — переключите точку или нажмите RESTORE.
- Остановка уже запущенного оптимизатора из панели не реализована; одновременно может идти несколько запусков (каждый пишет только свою папку), но они делят CPU — лучше запускать по одному сету.
- Это быстрый warm-start пересчёт (20 с поиска), а не полный long-running поиск: фронт приближённый, локальный. Повторный пересчёт продолжает с `archive.pkl` этого сета и заново оценивает ограничения.
- Таблицы всех точек нет; сравнение только на scatter с чекбоксами. Изменение EHP-ручек/обязательных нод перерисовывает только валидность старых точек, а новый расчёт запускается `Recalculate`/кликом по сету.
