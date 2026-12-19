# Патчи релиза PoB

## `CalcActiveSkill-pr2773.patch`

Небольшой backport блока из PR #2773 для PoB Community PoE2 **v0.26.0**.
Для активных умений с пустым `statSet.baseFlags` флаги `spell`, `melee`, `projectile` и `area` теперь выводятся из типов умения; без этого модификаторы урона не применялись.

- Целевой файл: `Modules/CalcActiveSkill.lua` — уже пропатчен в этом репозитории.
- Патч можно проверить на чистом файле релиза: `git apply --check patches/CalcActiveSkill-pr2773.patch`.
- Исходный файл до патча сохранён в локальном `_archive/builds/CalcActiveSkill.lua.before-pr2773.bak` (в git не входит).
