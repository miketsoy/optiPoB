-- Acceptance test: virtual attribute override == real SwitchAttributeNode + OnFrame (bit-level).
local ROOT='C:/Users/miketsoy/AppData/Roaming/Path of Building Community (PoE2)/'
local function loadBase(name)
  local f=assert(io.open(ROOT..'duelist_70_optimized_allstr.xml','rb')); local xml=f:read('*a'); f:close()
  loadBuildFromXML(xml,name); for i=1,3 do runCallback('OnFrame') end
  build.characterLevel=70; build.characterLevelAutoMode=false; build.buildFlag=true; runCallback('OnFrame')
  return build.spec
end
local spec=loadBase('switch-override')
local tree=spec.tree
local ids={}; for id in pairs(spec.allocNodes) do if spec.nodes[id].isAttribute then ids[#ids+1]=id end end
table.sort(ids)
local k=#ids
print('ATTR_ALLOCATED', k)
-- mirror constraints.plan_attributes: k=23 -> allStr totals Str=?; use measured base
local base=build.calcsTab.mainOutput
local StrAll=base.Str
local str0=StrAll-5*k
local function ceil_div(x) return math.max(0, math.ceil(x/5-1e-9)) end
local nD=ceil_div((base.ReqDex or 0)-(base.Dex or 0))
local nI=ceil_div((base.ReqInt or 0)-(base.Int or 0))
print('PLAN', 'str0='..str0, 'nD='..nD, 'nI='..nI, 'nS='..(k-nD-nI))
-- proxies
local proxy={}
for _,id in ipairs(ids) do
  proxy[id]={}
  local tn=tree.nodes[id]
  for i=1,3 do local p=copyTableSafe(tn,true,true); spec:ReplaceNode(p,tn.options[i]); tree:ProcessStats(p); proxy[id][i]=p end
end
local calc=build.calcsTab:GetMiscCalculator()
local adds, rems = {}, {}
for i,id in ipairs(ids) do
  local ci = i<=nD and 2 or (i<=nD+nI and 3 or 1)
  if ci ~= 1 then
    adds[proxy[id][ci]]=true
    rems[spec.allocNodes[id]]=true
  end
end
local oF=calc({addNodes=adds, removeNodes=rems}, true, {fullDPSOnly=true})
local oE=calc({addNodes=adds, removeNodes=rems}, false, nil, false)
local vF,vE,vS,vD,vI = oF.FullDPS, oE.TotalEHP, oE.Str, oE.Dex, oE.Int
print(string.format('VIRTUAL F=%.10f E=%.10f Str=%.0f Dex=%.0f Int=%.0f', vF, vE, vS, vD, vI))
-- now the REAL mutation path: reload, SwitchAttributeNode + BuildAllDependsAndPaths + OnFrame
local spec2=loadBase('switch-real')
for i,id in ipairs(ids) do
  local ci = i<=nD and 2 or (i<=nD+nI and 3 or 1)
  if ci ~= 1 then
    spec2:SwitchAttributeNode(id, ci)
  end
end
spec2:BuildAllDependsAndPaths()
build.buildFlag=true; runCallback('OnFrame')
local o=build.calcsTab.mainOutput
local rF,rE,rS,rD,rI = o.FullDPS, o.TotalEHP, o.Str, o.Dex, o.Int
print(string.format('REAL    F=%.10f E=%.10f Str=%.0f Dex=%.0f Int=%.0f', rF, rE, rS, rD, rI))
local dF=math.abs(vF-rF); local dE=math.abs(vE-rE)
local dA=math.abs(vS-rS)+math.abs(vD-rD)+math.abs(vI-rI)
local pass = dF<1e-6 and dE<1e-6 and dA==0
print(string.format('ATTR_SWITCH_TEST %s dF=%.3g dE=%.3g dAttr=%.0f VReq=%s/%s/%s', pass and 'PASS' or 'FAIL', dF, dE, dA, tostring(vS), tostring(vD), tostring(vI)))
print(string.format('CONSTRAINTS Str>=Req %s Dex>=Req %s Int>=Req %s', tostring(vS>=(oE.ReqStr or 0)), tostring(vD>=(oE.ReqDex or 0)), tostring(vI>=(oE.ReqInt or 0))))
