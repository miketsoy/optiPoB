-- Headless checks for item-set-scoped bridge state, preview and optimizer start.
local function check(cond, msg)
	if not cond then error("CHECK FAILED: " .. msg, 2) end
	print("ok - " .. msg)
end
local f = assert(io.open("optimizer_ui/tests/itemsets_build.xml", "rb"))
local xml = f:read("*a"); f:close()
loadBuildFromXML(xml, "itemset-bridge-test")
runCallback("OnFrame")
local bridge = assert(LoadModule("Modules/OptimizerBridge", build))
build.optimizerBridge = bridge
local dkjson = require("dkjson")
local testRunsRoot = "_pob_headless/opt2/out/_test_itemset_bridge_runs"
bridge.pobRoot = "."
bridge.runsRoot = testRunsRoot
local launched = {}
bridge.optimizerLauncher = function(path)
	launched[#launched + 1] = path
	return true
end
local st = bridge:GetBuild()
check(st.ok == true, "GET_BUILD works with two item sets")
check(type(st.itemSets) == "table" and #st.itemSets == 2, "STATUS/GET_BUILD list both item sets")
check(st.itemSets[1].id == 1 and st.itemSets[1].title == "Default", "first item set id/title")
check(st.itemSets[2].id == 2 and st.itemSets[2].title == "Default2", "second item set id/title")
check(st.activeItemSetId == 1 and st.itemSets[1].active == true, "active item set is reported")
local snapshot = st.snapshotId
local baselineSpec = bridge.baseline.spec
local fp = assert(io.open("_pob_headless/opt2/out/live_front.json", "rb"))
local feed = assert(dkjson.decode(fp:read("*a"))); fp:close()
local point = feed.points[1]
local function preview(setId, stateKey)
	return bridge:PreviewTree({ title = "test", nodes = point.nodes, choices = point.choices, stateKey = stateKey, itemSetId = setId, snapshotId = snapshot })
end
local r2 = preview(2, "same-state")
check(r2.ok == true and r2.activeItemSetId == 2, "previewing a set-2 point switches PoB to item set 2")
check(build.itemsTab.activeItemSetId == 2, "build.itemsTab active set changed")
check(r2.previewItemSetId == 2, "preview result names its owner item set")
check(bridge.previewItemSetId == 2 and build.spec == bridge.previewSpec, "preview is bound to set 2")
check(bridge:_fingerprint() == snapshot, "switching item set does not invalidate the snapshot")
local r1 = preview(1, "same-state")
check(r1.ok == true and build.itemsTab.activeItemSetId == 1 and bridge.previewItemSetId == 1, "previewing a set-1 point switches back to item set 1 with same snapshot")
local r21 = preview(2, "same-state")
check(r21.ok == true and build.itemsTab.activeItemSetId == 2, "later preview switches again; snapshot is still valid")
local start = bridge:StartOptimizer(2)
check(start.ok == true and start.started == true and start.itemSetId == 2, "StartOptimizer accepts existing item set 2")
check(#launched == 1, "optimizer launcher called once")
check(bridge.previewSpec == nil and build.spec == baselineSpec, "start restores baseline tree before optimizing")
check(build.itemsTab.activeItemSetId == 2, "item set 2 is active for its optimizer run")
local rf = assert(io.open(launched[1], "rb")); local request = assert(dkjson.decode(rf:read("*a"))); rf:close()
check(request.schema == "optimizer-run-request/v1", "request schema is optimizer-run-request/v1")
check(request.itemSetId == 2 and request.itemSetTitle == "Default2", "request is scoped to item set 2")
check(request.xml:find('activeItemSet="2"', 1, true) ~= nil, "request snapshot has item set 2 active")
check(request.xml:find('<ItemSet ', 1, true) ~= nil, "request snapshot carries full item sets")
check(type(request.constraintsPath) == "string" and #request.constraintsPath > 0, "request carries constraints path")
check(request.workers ~= nil and request.timeLimitSec ~= nil, "request sets worker/time budget")
local bad = bridge:StartOptimizer(77)
check(bad.ok == false and bad.error == "BAD_ITEM_SET", "unknown item set is rejected")
local badPreview = preview(77, "x")
check(badPreview.ok == false and badPreview.error == "BAD_ITEM_SET", "preview rejects unknown item set")
os.remove(launched[1])
os.remove(testRunsRoot .. "/set_2/run_state.json")
bridge:Shutdown()
print("ALL ITEMSET BRIDGE CHECKS PASSED")
