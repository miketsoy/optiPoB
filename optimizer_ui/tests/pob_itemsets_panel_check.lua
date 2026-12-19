-- Headless checks for the multi-item-set optimizer panel (fake bridge + temp feeds).
local function check(cond, msg)
	if not cond then error("CHECK FAILED: " .. msg, 2) end
	print("ok - " .. msg)
end
local dkjson = require("dkjson")
local DIV = "_pob_headless/opt2/out/_test_itemset_panel"
local runWin = DIV:gsub("/", "\\")
os.execute('rmdir /s /q "' .. runWin .. '" >nul 2>&1')
os.execute('mkdir "' .. runWin .. '\\set_1" >nul 2>&1')
os.execute('mkdir "' .. runWin .. '\\set_2" >nul 2>&1')
local testPrefsPath = DIV .. "/prefs.json"
local testConstraintsPath = DIV .. "/constraints.json"
os.remove(testPrefsPath)
os.remove(testConstraintsPath)

local f = assert(io.open("_pob_headless/test_orig_active.xml", "rb"))
local xml = f:read("*a"); f:close()
loadBuildFromXML(xml, "optimizer-panel-itemsets-test")
runCallback("OnFrame")
local src = assert(io.open("_pob_headless/opt2/out/live_front.json", "rb"))
local sourceFeed = assert(dkjson.decode(src:read("*a"))); src:close()

local function makeFeed(setId, title, factor)
	local points = {}
	for i = 1, 3 do
		local raw = sourceFeed.points[i]
		points[i] = {
			idx = i - 1, state_key = raw.state_key, title = raw.title,
			F = raw.F * factor, E = raw.E, nodes = raw.nodes, choices = raw.choices,
		}
	end
	return { schema = "optimizer-feed/v1", status = "finished", points = points,
		itemSet = { id = setId, title = title } }
end
local function writeFeed(setId, title, factor)
	local fh = assert(io.open(DIV .. "/set_" .. setId .. "/live_front.json", "wb"))
	fh:write(assert(dkjson.encode(makeFeed(setId, title, factor))))
	fh:close()
end
writeFeed(1, "Default", 1.0)
writeFeed(2, "Default2", 0.5)

local fake = { previews = 0, restores = 0, starts = 0 }
fake.itemSets = { { id = 1, title = "Default", active = true }, { id = 2, title = "Default2", active = false } }
fake.activeItemSetId = 1
function fake:Status()
	return { ok = true, itemSets = self.itemSets, activeItemSetId = self.activeItemSetId }
end
function fake:GetBuild()
	self.gets = (self.gets or 0) + 1
	self.baseline = { snapshotId = "snap-1", specIndex = 1 }
	self.previewSpec = nil; self.previewStateKey = nil; self.previewItemSetId = nil
	return { ok = true, itemSets = self.itemSets, activeItemSetId = self.activeItemSetId }
end
function fake:PreviewTree(msg)
	self.previews = self.previews + 1; self.last = msg
	self.previewSpec = {}; self.previewStateKey = msg.stateKey; self.previewItemSetId = msg.itemSetId
	if msg.itemSetId then self.activeItemSetId = msg.itemSetId end
	return { ok = true, pointsUsed = #msg.nodes, choicesUsed = #msg.choices, activeItemSetId = self.activeItemSetId }
end
function fake:RestoreBaseline()
	self.restores = self.restores + 1
	self.previewSpec = nil; self.previewStateKey = nil; self.previewItemSetId = nil
	return { ok = true }
end
function fake:ResetBaseline()
	self.previewSpec = nil; self.previewStateKey = nil; self.previewItemSetId = nil
	self.baseline = { snapshotId = "snap-2", specIndex = 1 }
	return self:GetBuild()
end
function fake:CommitSpecs(msg)
	self.previewSpec = nil; self.previewStateKey = nil; self.previewItemSetId = nil
	return { ok = true, activeSpecIndex = 7 }
end
function fake:StartOptimizer(id)
	self.starts = self.starts + 1; self.startId = id; self.activeItemSetId = id
	self.previewSpec = nil; self.previewStateKey = nil; self.previewItemSetId = nil
	return { ok = true, started = true, itemSetId = id, itemSets = self.itemSets, activeItemSetId = id }
end

local panel = assert(LoadModule("Modules/OptimizerPanel", build, fake))
panel.constraintsPath = testConstraintsPath
panel.prefsPath = testPrefsPath
panel.itemSetsDir = DIV
panel:Open()
check(#panel.series == 2, "Open builds a series for every item set")
check(#panel.points == 6, "both item-set fronts are shown by default")
check(panel.series[1].title == "Default" and panel.series[2].title == "Default2", "series use live item-set titles")
check(panel.series[1].color ~= panel.series[2].color, "item sets have distinct colours")
check(panel.points[1].stateKey == panel.points[4].stateKey, "the two series contain the same state_key")
check(panel.points[1].selectionKey ~= panel.points[4].selectionKey, "selection identity includes the item set")
check(panel.points[1].itemSetTitle == "Default" and panel.points[4].itemSetTitle == "Default2", "points know their owner item set")

local viewPort = { x = 0, y = 0, width = 1800, height = 950 }
local cx, cy = 0, 0
local realGetCursorPos = GetCursorPos
GetCursorPos = function() return cx, cy end
panel:Draw(viewPort)
check(panel._rect ~= nil and panel._rect.w > 700, "wider panel leaves room for item sets")
check(#panel._itemSetRows == 2, "Draw creates a row per item set")
check(#panel._screen == 6, "screen spots include both sets")
check(panel._screen[1].color == panel.series[1].color and panel._screen[1].color ~= panel._screen[6].color, "scatter spots use their set colours")
local function findButton(id)
	for _, b in ipairs(panel._buttons) do if b.id == id then return b end end
end
local recalc = assert(findButton("recalc"), "Recalculate button exists")
check(recalc.enabled ~= false, "Recalculate is enabled in multi-set mode")
check(findButton("refresh") ~= nil and findButton("commit") ~= nil, "existing actions still exist")

-- Clicking a point from set 2 previews its tree with itemSetId=2.
local function findScreen(setId, key)
	for _, s in ipairs(panel._screen) do
		if s.point.itemSetId == setId and (key == nil or s.point.stateKey == key) then return s end
	end
end
local s2 = assert(findScreen(2))
cx, cy = s2.px, s2.py
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
check(fake.previews == 1, "click on a set-2 point sends one preview")
check(fake.last.itemSetId == 2, "preview payload carries itemSetId=2")
check(fake.previewItemSetId == 2 and fake.activeItemSetId == 2, "preview switches active item set to 2")
check(panel.selectedKey == s2.point.selectionKey, "selected key includes item set 2")
check(tostring(panel.message):find("Default2", 1, true) ~= nil, "preview banner names item set 2")
panel:Draw(viewPort)
local s1same = assert(findScreen(1, s2.point.stateKey), "set 1 has a point with the same state key")
cx, cy = s1same.px, s1same.py
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
check(fake.previews == 2, "same tree state from another set is a distinct preview")
check(fake.last.itemSetId == 1 and fake.activeItemSetId == 1, "clicking set-1 point switches PoB back to item set 1")
check(panel.selectedKey == s1same.point.selectionKey, "selection moved to the set-1 point")
panel:Draw(viewPort)
cx, cy = s1same.px, s1same.py
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
check(fake.previews == 2, "same point in the same set is deduplicated")

-- Checkbox toggles visibility without asking the optimizer to run.
local row2 = panel._itemSetRows[2]
cx, cy = row2.x + 5, row2.y + 8
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
check(panel._visiblePrefs["2"] == false, "checkbox hides item set 2")
check(#panel.points == 3, "only set 1 points remain after hiding set 2")
check(fake.starts == 0, "checkbox does not launch the optimizer")
panel:Draw(viewPort)
check(#panel._screen == 3, "scatter redraws without hidden set")
check(#panel._itemSetRows == 2, "hidden set still has a checkbox row")
local pf = assert(io.open(testPrefsPath, "rb")); local prefs = assert(dkjson.decode(pf:read("*a"))); pf:close()
check(prefs.visibleItemSets["2"] == false, "visibility preference is persisted")

-- Hiding the series that owns the selected preview restores baseline and clears selection.
local row1 = panel._itemSetRows[1]
cx, cy = row1.x + 5, row1.y + 8
local restoresBefore = fake.restores
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
check(fake.restores == restoresBefore + 1, "hiding selected series restores baseline preview")
check(panel.selected == nil and panel.selectedKey == nil, "selection is cleared when its series is hidden")
check(#panel.points == 0, "all sets hidden leaves no points")
panel:Draw(viewPort)
check(#panel._screen == 0, "scatter is empty when all sets are hidden")
-- Tick both boxes back on.
row2 = panel._itemSetRows[2]; cx, cy = row2.x + 5, row2.y + 8
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
panel:Draw(viewPort)
row1 = panel._itemSetRows[1]; cx, cy = row1.x + 5, row1.y + 8
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
panel:Draw(viewPort)
check(#panel.points == 6 and #panel._screen == 6, "both sets return after ticking both boxes")

-- Clicking the item-set name (outside the colour box) starts a run for that set.
row2 = panel._itemSetRows[2]
cx, cy = row2.x + 80, row2.y + 8
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
check(fake.starts == 1 and fake.startId == 2, "clicking item-set 2 name launches its optimizer")
check(tostring(panel.message):find("Started optimizer for 'Default2'", 1, true) ~= nil, "banner reports the started item set")
check(fake.activeItemSetId == 2, "run makes item set 2 active")
check(panel.selected == nil, "launch clears any stale point selection")
fake.activeItemSetId = 2
panel:Draw(viewPort)
local recalc2 = assert(findButton("recalc"), "Recalculate still exists after draw")
cx, cy = recalc2.x + recalc2.w / 2, recalc2.y + recalc2.h / 2
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
check(fake.starts == 2 and fake.startId == 2, "Recalculate launches the currently active item set")
panel:Draw(viewPort)
-- Select a set-1 point; Recalculate now targets the selected point's set.
local s1 = assert(findScreen(1))
cx, cy = s1.px, s1.py
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
panel:Draw(viewPort)
recalc = assert(findButton("recalc"))
cx, cy = recalc.x + recalc.w / 2, recalc.y + recalc.h / 2
panel:OnKeyDown("LEFTBUTTON"); panel:OnKeyUp("LEFTBUTTON")
check(fake.starts == 3 and fake.startId == 1, "Recalculate targets the selected point's item set")

-- An error sidecar is surfaced on the series and does not crash the panel.
local ef = assert(io.open(DIV .. "/set_2/run_state.json", "wb"))
ef:write(assert(dkjson.encode({ status = "error", phase = "failed", error = "boom test" })))
ef:close()
panel:Draw(viewPort)
panel:_LoadSeriesFeeds()
check(panel.series[2].status == "error" and panel.series[2].error == "boom test", "run_state error is surfaced on set 2")
panel:Draw(viewPort)
check(panel._rect ~= nil, "panel still draws after an optimizer error")

GetCursorPos = realGetCursorPos
os.remove(DIV .. "/set_1/live_front.json")
os.remove(DIV .. "/set_2/live_front.json")
os.remove(DIV .. "/set_2/run_state.json")
os.remove(testPrefsPath); os.remove(testConstraintsPath)
os.execute('rmdir /s /q "' .. runWin .. '" >nul 2>&1')
print("ALL ITEMSET PANEL CHECKS PASSED")
