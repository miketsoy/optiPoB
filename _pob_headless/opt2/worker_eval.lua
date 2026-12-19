-- Persistent evaluator worker v2 (attribute-aware).
-- Request line:  E <tag> <mode> <adds_csv|-> <rems_csv|-> <attrs_csv|->
--   mode = full | meta | fonly | both
--   adds/rems: node ids of the allocated set relative to the base build's allocNodes
--   attrs: "id:idx" pairs (idx 1=Strength 2=Dexterity 3=Intelligence) for allocated
--          attribute nodes whose choice differs from Strength (the base default)
-- Response: R <tag> <F|-> <E|-> <Str> <Dex> <Int> <ReqStr> <ReqDex> <ReqInt> <Spirit> <Mana> <Life> <ms>
-- For attribute nodes absent from base alloc or switched away from Strength, the
-- override uses freshly built proxy node objects (copyTableSafe + ReplaceNode +
-- tree:ProcessStats); the old base node object is put in removeNodes so the
-- env.spec.allocNodes loop does not overwrite the proxy.
local BUILD_PATH = SCRIPT_ARGS[1]
local MODE = SCRIPT_ARGS[2] or 'split'
io.stdout:setvbuf('no')
local f=assert(io.open(BUILD_PATH,'rb')); local xml=f:read('*a'); f:close()
loadBuildFromXML(xml,'opt2-worker')
for i=1,3 do runCallback('OnFrame') end
build.characterLevel=70; build.characterLevelAutoMode=false; build.buildFlag=true; runCallback('OnFrame')
local spec=build.spec
local tree=spec.tree
local baseAlloc={}
for id in pairs(spec.allocNodes) do baseAlloc[id]=true end
local attrIds={}
local attrProxy={}
for id,tn in pairs(tree.nodes) do
  if tn.isAttribute then
    attrIds[id]=true
    local ps={}
    for i=1,3 do
      local p=copyTableSafe(tn,true,true)
      spec:ReplaceNode(p,tn.options[i])
      tree:ProcessStats(p)
      ps[i]=p
    end
    attrProxy[id]=ps
  end
end
local calcFunc,baseOutput=build.calcsTab:GetMiscCalculator()
local FAST_OPT3={requirementsItems=true, requirementsGems=true, skills=true, skipEHP=false}

local function parseIdSet(csv)
  local out={}
  if csv == '-' or csv == '' then return out end
  for s in string.gmatch(csv, '[^,]+') do
    local id=tonumber(s)
    if not id then error('bad id '..s) end
    out[#out+1]=id
  end
  return out
end
local function parseAttrs(csv, out)
  if csv == '-' or csv == '' then return out end
  for s in string.gmatch(csv, '[^,]+') do
    local a,b=string.match(s,'^(%d+):(%d+)$')
    if not a then error('bad attr token '..s) end
    out[tonumber(a)]=tonumber(b)
  end
  return out
end
local function buildOverride(addsCsv, remsCsv, attrsCsv)
  local adds=parseIdSet(addsCsv)
  local rems=parseIdSet(remsCsv)
  local attrs=parseAttrs(attrsCsv, {})
  local addSet, remSet = {}, {}
  for _,id in ipairs(adds) do
    local node
    if attrIds[id] then node=attrProxy[id][attrs[id] or 1] else node=spec.nodes[id] end
    if not node then error('unknown node id '..tostring(id)) end
    addSet[node]=true
  end
  for id,idx in pairs(attrs) do
    if attrIds[id] then
      local proxy=attrProxy[id][idx]
      if not proxy then error('bad attr index for '..tostring(id)) end
      if baseAlloc[id] then
        -- node is allocated in the base build: swap its base object out
        if not addSet[proxy] then
          addSet[proxy]=true
          remSet[spec.allocNodes[id]]=true
        end
      else
        -- node only reachable through adds (already proxy-added above), or not allocated: nothing else to do
        if not addSet[proxy] then
          -- attrs may mention an allocated node that is in the state only if it is in adds;
          -- if it is neither in base nor in adds it is not allocated -> skip
        end
      end
    end
  end
  for _,id in ipairs(rems) do
    if baseAlloc[id] and spec.allocNodes[id] then remSet[spec.allocNodes[id]]=true end
  end
  return { addNodes=addSet, removeNodes=remSet }
end
local function val(x) if x == nil then return '-' end return string.format('%.15g', x) end
local function evalReq(mode, addsCsv, remsCsv, attrsCsv)
  local ov=buildOverride(addsCsv, remsCsv, attrsCsv)
  local F, E, oE
  if mode == 'meta' then
    oE=calcFunc(ov,false,nil,false)
    E=oE.TotalEHP or 0
  elseif mode == 'both' then
    local o=calcFunc(ov,true,nil,false)
    F=o.FullDPS or 0; E=o.TotalEHP or 0; oE=o
  else
    -- Fork 1.A winner: fastCalcOptions mode 3 (requirementsItems+requirementsGems+skills)
    -- measured 8.46 -> 7.52 ms/call on 200 diverse mutations, zero mismatches.
    local opt3=FAST_OPT3
    local o=calcFunc(ov,true,opt3,false)
    F=o.FullDPS or 0; E=o.TotalEHP or 0; oE=o
  end
  return F, E, oE.Str or 0, oE.Dex or 0, oE.Int or 0,
    oE.ReqStr or 0, oE.ReqDex or 0, oE.ReqInt or 0,
    oE.SpiritUnreserved or 0, oE.ManaUnreserved or 0, oE.LifeUnreserved or 0
end
print(string.format('READY mode=%s attrs=%d budget=%d F=%.6f E=%.6f', MODE, (function() local n=0 for _ in pairs(attrIds) do n=n+1 end return n end)(), select(1,spec:CountAllocNodes()), baseOutput.FullDPS or -1, baseOutput.TotalEHP or -1))
while true do
  local line=io.read('*l')
  if not line then break end
  if line == 'QUIT' then break end
  local tag, mode, addsCsv, remsCsv, attrsCsv = string.match(line, '^E (%S+) (%S+) (%S+) (%S+) (%S+)$')
  if tag then
    local t0=os.clock()
    local ok, F, E, Str, Dex, Int, RS, RD, RI, Sp, Ma, Li = pcall(function()
      return evalReq(mode, addsCsv, remsCsv, attrsCsv)
    end)
    local ms=(os.clock()-t0)*1000
    if ok then
      print(string.format('R %s %s %s %s %s %s %s %s %s %s %s %s %.3f', tag, val(F), val(E), val(Str), val(Dex), val(Int), val(RS), val(RD), val(RI), val(Sp), val(Ma), val(Li), ms))
    else
      print(string.format('X %s %s', tag, tostring(F):gsub('[\r\n]', ' ')))
    end
  end
end