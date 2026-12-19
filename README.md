# PoE2 Tree Optimizer — overlay для Path of Building Community (PoE2)

Overlay-проект со встроенной панелью оптимизатора дерева, отдельным окном UI и движком оптимизации.
Базовый дистрибутив **Path of Building Community (PoE2) v0.26.0** в репозиторий не входит: файлы PoB (Assets, Data, TreeData, Lua-ядро, DLL/EXE и т.п.) остаются у пользователя.

## Установка поверх PoB

1. Установите Path of Building Community (PoE2) v0.26.0 в отдельный каталог.
2. Склонируйте этот репозиторий в другой каталог (не внутрь установки PoB).
3. Скопируйте из клона в корень установки PoB с заменой только перечисленные пути:
   - `Modules/Build.lua`, `Modules/CalcActiveSkill.lua`, `Modules/OptimizerBridge.lua`, `Modules/OptimizerPanel.lua`;
   - `Classes/TreeTab.lua`, `Classes/PassiveTreeView.lua`;
   - `optimizer_ui/`, `_pob_headless/`, `patches/`;
   - `duelist_70_optimized.xml`, `duelist_70_ehp60_optimized.xml`, `duelist_70_optimized_allstr.xml`, `pareto_front.json`.
4. Создайте окружение UI в корне установки PoB (или скопируйте существующее) по инструкции из `optimizer_ui/README.md`.

Остальные файлы установленного PoB не заменяются. Для локальной разработки эта рабочая папка сама является корнем установки PoB с уже применённым overlay.

## Состав репозитория

- `Modules/OptimizerBridge.lua`, `Modules/OptimizerPanel.lua` — мост и встроенная панель PoB.
- `Modules/Build.lua`, `Modules/CalcActiveSkill.lua`, `Classes/TreeTab.lua`, `Classes/PassiveTreeView.lua` — файлы релиза PoB с хуками интеграции и исправлением PR #2773.
- `optimizer_ui/` — отдельное окно UI, фоновый раннер пересчёта по итем-сетам и тесты. Актуальная документация: [optimizer_ui/README.md](optimizer_ui/README.md).
- `patches/` — сохранённый патч к релизу PoB (`CalcActiveSkill`, PR #2773); сам исправленный файл лежит в `Modules/CalcActiveSkill.lua`.
- `_pob_headless/opt2/` — актуальный движок оптимизатора и его тесты. `out/` в репозитории содержит рабочие входы (baseline, live feed, prior, baseline-граф); seed-архивы, результаты item set-ов и пользовательские ограничения остаются локальными.
- `_pob_headless/{HeadlessWrapper.lua,_SimpleGraphic.def.lua,run_pob.py}` — headless-раннер, используемый тестами и раннером.
- В корне — три актуальных build-XML (`duelist_70_optimized.xml`, `duelist_70_ehp60_optimized.xml`, `duelist_70_optimized_allstr.xml`) как входы/seed для CLI движка и `pareto_front.json` — статический датасет для внешнего окна и тестов.
- `_archive/` и `.venv-optimizer-ui/` — локальные каталоги, в git не входят (см. `.gitignore`).

## Запуск и проверки

```powershell
# внешнее окно (необязательный отдельный инструмент)
.\.venv-optimizer-ui\Scripts\python.exe -m optimizer_ui

# основной набор тестов (69)
$env:QT_QPA_PLATFORM='offscreen'; $env:QT_QPA_FONTDIR='C:/Windows/Fonts'
.\.venv-optimizer-ui\Scripts\python.exe -m unittest discover -s optimizer_ui.tests -t .
```

Встроенная панель и фоновый раннер запускаются из PoB; подробности, ограничения и команды — в [optimizer_ui/README.md](optimizer_ui/README.md).
