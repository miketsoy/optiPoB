-- Headless checks for OptimizerBridge:GetBuild / PreviewTree / ResetBaseline.
local function check(cond, msg)
	if not cond then error("CHECK FAILED: " .. msg, 2) end
	print("ok - " .. msg)
end

local f = assert(io.open("_pob_headless/test_orig_active.xml", "rb"))
local xml = f:read("*a")
f:close()
loadBuildFromXML(xml, "bridge-headless")
runCallback("OnFrame")

local bridge = assert(LoadModule("Modules/OptimizerBridge", build))
build.optimizerBridge = bridge

local st = bridge:GetBuild()
check(st.ok == true, "GET_BUILD works")
check(type(st.snapshotId) == "string" and #st.snapshotId > 0, "GET_BUILD returns a snapshotId")
check(st.previewActive == false, "no preview is active initially")

local dkjson = require("dkjson")
local ff = assert(io.open("_pob_headless/opt2/out/live_front.json", "rb"))
local text = ff:read("*a")
ff:close()
local feed = assert(dkjson.decode(text))
local point = feed.points[1]
local payload = { title = point.title, nodes = point.nodes, choices = point.choices, stateKey = point.state_key, snapshotId = bridge.baseline.snapshotId }
local before = bridge.baseline.spec
local r = bridge:PreviewTree(payload)
check(r.ok == true and r.previewActive == true, "PREVIEW_TREE works in-process")
check(r.pointsUsed == #point.nodes, "preview reports all nodes")
check(bridge.previewSpec ~= nil and bridge.previewSpec ~= before, "preview uses a shadow PassiveSpec")
check(build.spec == bridge.previewSpec, "build.spec points at the shadow spec")
local sentinel = bridge.previewSpec
bridge:RestoreBaseline()
check(bridge.previewSpec == nil, "RESTORE_BASELINE removes the shadow spec")
check(build.spec == before, "RESTORE_BASELINE returns build.spec to the baseline")

local r2 = bridge:ResetBaseline()
check(r2.ok == true and type(r2.snapshotId) == "string", "ResetBaseline takes a fresh snapshot")
check(bridge.baseline ~= nil and bridge.baseline.spec == before, "ResetBaseline keeps the original spec as baseline")
local payload2 = { title = point.title, nodes = point.nodes, choices = point.choices, stateKey = point.state_key, snapshotId = bridge.baseline.snapshotId }
local r3 = bridge:PreviewTree(payload2)
check(r3.ok == true, "PREVIEW_TREE works again after ResetBaseline")
check(bridge.previewSpec ~= nil and bridge.previewSpec ~= sentinel, "post-reset preview is a fresh shadow spec")
local r4 = bridge:ResetBaseline()
check(r4.ok == true and bridge.previewSpec == nil, "ResetBaseline restores an active preview first")
check(build.spec == before, "build.spec is back at the baseline after second reset")

bridge:Shutdown()
print("ALL BRIDGE RESET CHECKS PASSED")
