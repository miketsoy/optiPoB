-- Read actual baseline totals for one item-set snapshot in PoB headless mode.
-- SCRIPT_ARGS[1] = path to a build XML whose activeItemSet is already chosen.
local dkjson = require('dkjson')
local path = SCRIPT_ARGS[1]
local f = assert(io.open(path, 'rb'))
local xml = f:read('*a')
f:close()
loadBuildFromXML(xml, 'optimizer-item-baseline')
for i = 1, 3 do runCallback('OnFrame') end
local o = build.calcsTab.mainOutput
local it = build.itemsTab
local spec = build.spec
local data = {
  activeItemSetId = it.activeItemSetId,
  title = it.activeItemSet and it.activeItemSet.title or '',
  F = tonumber(o.FullDPS) or 0,
  E = tonumber(o.TotalEHP) or 0,
  Str = tonumber(o.Str) or 0, Dex = tonumber(o.Dex) or 0, Int = tonumber(o.Int) or 0,
  ReqStr = tonumber(o.ReqStr) or 0, ReqDex = tonumber(o.ReqDex) or 0, ReqInt = tonumber(o.ReqInt) or 0,
  SpiritUnreserved = tonumber(o.SpiritUnreserved) or 0,
  ManaUnreserved = tonumber(o.ManaUnreserved) or 0,
  LifeUnreserved = tonumber(o.LifeUnreserved) or 0,
  pointsUsed = select(1, spec:CountAllocNodes()),
}
print('OPT_BASELINE_JSON ' .. dkjson.encode(data))
