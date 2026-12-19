-- Headless checks for Modules/OptimizerPanel.lua (fake bridge, no real build changes).
local function check(cond, msg)
	if not cond then error("CHECK FAILED: " .. msg, 2) end
	print("ok - " .. msg)
end

local f = assert(io.open("_pob_headless/test_orig_active.xml", "rb"))
local xml = f:read("*a")
f:close()
loadBuildFromXML(xml, "optimizer-panel-test")
runCallback("OnFrame")
local treeTab = build.treeTab
check(treeTab ~= nil and treeTab.controls ~= nil, "tree tab is available")

local fake = { previews = 0, resets = 0, commits = 0, restores = 0, gets = 0 }
function fake:GetBuild()
	self.gets = self.gets + 1
	self.baseline = { snapshotId = self._fresh and "snap-2" or "snap-1", specIndex = 1 }
	self.previewSpec = nil
	self.previewStateKey = nil
	return { ok = true }
end
function fake:PreviewTree(msg)
	self.previews = self.previews + 1
	self.last = msg
	if self.stale then return { ok = false, error = "STALE_SNAPSHOT", message = "stale" } end
	self.previewSpec = {}
	self.previewStateKey = msg.stateKey
	return { ok = true, pointsUsed = #msg.nodes, choicesUsed = #msg.choices }
end
function fake:RestoreBaseline()
	self.restores = self.restores + 1
	self.previewSpec = nil
	self.previewStateKey = nil
	return { ok = true }
end
function fake:ResetBaseline()
	self.resets = self.resets + 1
	self:RestoreBaseline()
	self.baseline = nil
	self._fresh = true
	return self:GetBuild()
end
function fake:CommitSpecs(msg)
	self.commits = self.commits + 1
	self.commitMsg = msg
	self.previewSpec = nil
	self.previewStateKey = nil
	self.baseline = nil
	return { ok = true, activeSpecIndex = 7 }
end

local testConstraintsPath = "_pob_headless/opt2/out/_test_panel_constraints.json"
os.remove(testConstraintsPath)
local panel = assert(LoadModule("Modules/OptimizerPanel", build, fake))
panel.constraintsPath = testConstraintsPath
check(panel.shown == false, "panel starts hidden")
panel:Open()
check(panel.ehpMin == nil and panel.ehpMax == nil and #panel.mandatory == 0, "no constraints file means no bounds and no mandatory nodes")
check(panel.shown == true, "Open shows the panel")
check(#panel.points > 10, "feed points were loaded from live_front.json")
check(panel.feedPath:match("live_front%.json") ~= nil, "default feed is live_front.json")
check(fake.gets == 1 and fake.baseline.snapshotId == "snap-1", "Open takes a baseline snapshot")
check(panel.selectedKey == nil, "nothing is preselected/applied on open")
check(panel.message:match("Click a point") ~= nil, "open hint asks to click a point")
check(panel:IsShown() == true, "IsShown returns true")

local viewPort = { x = 0, y = 0, width = 1600, height = 900 }
panel:Draw(viewPort)
check(panel._rect ~= nil and panel._plotRect ~= nil, "Draw lays out the panel")
check(#panel._screen == #panel.points, "Draw maps every point to screen coordinates")
check(#panel._buttons == 7, "Draw creates 7 buttons (Recalculate + 5 actions + Reset EHP range)")
check(#panel._handles == 2, "Draw creates two EHP range handles")
local neutral = panel._screen[1].color
check(neutral ~= nil, "screen spots expose their colour")
for i, s in ipairs(panel._screen) do
	check(s.color == neutral, "every scatter point uses the same neutral colour (#" .. i .. ")")
	check(s.size == panel._screen[1].size, "every scatter point uses the same size (#" .. i .. ")")
end

local cx, cy = 0, 0
local realGetCursorPos = GetCursorPos
GetCursorPos = function() return cx, cy end
local function moveTo(x, y) cx, cy = x, y end

local s1, s2, s3, s4, s5 = panel._screen[1], panel._screen[2], panel._screen[3], panel._screen[4], panel._screen[5]
check(s1 and s1.point and s1.point.stateKey ~= s2.point.stateKey, "screen spots carry distinct points")

-- 0a. EHP range: drag both handles, values are saved and dim out-of-range points.
local plot = panel._plotRect
local function findHandle(kind)
	for _, h in ipairs(panel._handles) do if h.kind == kind then return h end end
end
local function readConstraints()
	local cf = assert(io.open(testConstraintsPath, "rb"))
	local ct = cf:read("*a"); cf:close()
	return assert(require("dkjson").decode(ct))
end
local loH = assert(findHandle("lo"), "lo handle is drawn")
moveTo(loH.x, plot.y + plot.h / 2)
panel:OnKeyDown("LEFTBUTTON")
check(panel._rangeDrag == "lo", "mouse down on the EHP lower handle starts a drag")
moveTo(plot.x + plot.w * 0.30, plot.y + plot.h / 2)
panel:Draw(viewPort)
panel:OnKeyUp("LEFTBUTTON")
check(panel._rangeDrag == nil, "releasing ends the EHP drag")
check(panel.ehpMin ~= nil and panel.ehpMax == nil, "lower handle sets ehp_min only")
check(panel.ehpMin > panel._dataMinE and panel.ehpMin < panel._dataMaxE, "lower bound is inside the data range")
local cdata = readConstraints()
check(math.abs(cdata.ehp_min - panel.ehpMin) < 1e-6, "ehp_min was saved to optimizer_constraints.json")
check(cdata.ehp_max == nil, "the unbounded upper edge is saved as null")
panel:Draw(viewPort)
local hiH = assert(findHandle("hi"), "hi handle is drawn")
moveTo(hiH.x, plot.y + plot.h / 2)
panel:OnKeyDown("LEFTBUTTON")
check(panel._rangeDrag == "hi", "mouse down on the EHP upper handle starts a drag")
moveTo(plot.x + plot.w * 0.70, plot.y + plot.h / 2)
panel:Draw(viewPort)
panel:OnKeyUp("LEFTBUTTON")
check(panel.ehpMax ~= nil and panel.ehpMax > panel.ehpMin, "upper handle sets ehp_max above ehp_min")
panel:Draw(viewPort)
local sawValid, sawInvalid = false, false
for _, s in ipairs(panel._screen) do
	local expect = s.point.E >= panel.ehpMin - 1e-6 and s.point.E <= panel.ehpMax + 1e-6
	check(s.valid == expect, "point validity matches the EHP range")
	if s.valid then sawValid = true else sawInvalid = true end
end
check(sawValid or sawInvalid, "validity is evaluated for every front point")
local cdata2 = readConstraints()
check(math.abs(cdata2.ehp_max - panel.ehpMax) < 1e-6, "ehp_max was saved to optimizer_constraints.json")

-- 0b. Mandatory nodes: add, save, validate, and remove via the list's x box.
check(panel:_GraphAllows(4) == true, "graph validation accepts optimizable node 4")
check(panel:ToggleMandatory(4) == true, "ToggleMandatory adds an optimizable node")
check(panel:IsMandatory(4) == true, "IsMandatory reports the node")
check(#panel.mandatory == 1 and panel.mandatory[1] == 4, "mandatory list holds the node sorted by id")
local cdata3 = readConstraints()
check(#cdata3.mandatory_nodes == 1 and cdata3.mandatory_nodes[1] == 4, "mandatory node was saved")
panel:Draw(viewPort)
check(#panel._mandatoryRows == 1, "mandatory list row is drawn")
for _, s in ipairs(panel._screen) do
	local has = false
	for _, n in ipairs(s.point.nodes) do if n == 4 then has = true break end end
	check(s.valid == has, "a point without the mandatory node is marked invalid")
end
local classStartId
for id, node in pairs(build.spec.tree.nodes) do
	if node.type == "ClassStart" then classStartId = id break end
end
check(classStartId ~= nil, "found a ClassStart node")
check(panel:ToggleMandatory(classStartId) == false and panel:IsMandatory(classStartId) == false, "ClassStart cannot be mandatory")
local row = panel._mandatoryRows[1]
moveTo(row.rx + row.rw / 2, row.ry + row.rh / 2)
panel:OnKeyDown("LEFTBUTTON")
panel:OnKeyUp("LEFTBUTTON")
check(panel:IsMandatory(4) == false and #panel.mandatory == 0, "clicking the row's x removes the mandatory node")
local cdata4 = readConstraints()
check(#cdata4.mandatory_nodes == 0, "removal was saved")
-- Jewel sockets are valid mandatory nodes too.
local socketId
for id, node in pairs(build.spec.tree.nodes) do
	if node.type == "Socket" and panel:_GraphAllows(id) then socketId = id break end
end
check(socketId ~= nil, "found a reachable jewel socket in the tree")
check(panel:ToggleMandatory(socketId) == true and panel:IsMandatory(socketId), "jewel socket can be added to mandatory list")
local cdataSocket = readConstraints()
check(#cdataSocket.mandatory_nodes == 1 and cdataSocket.mandatory_nodes[1] == socketId, "jewel socket mandatory node was persisted")
check(panel:ToggleMandatory(socketId) == true and not panel:IsMandatory(socketId), "jewel socket can be removed from mandatory list")
panel:ToggleMandatory(4)
panel:Draw(viewPort)
check(#panel._mandatoryRows == 1, "the mandated node list row returns after re-adding")
-- Screen coordinates changed with the EHP extent/bounds: re-read the stored spots.
s1, s2, s3, s4, s5 = panel._screen[1], panel._screen[2], panel._screen[3], panel._screen[4], panel._screen[5]

-- 1. A click on a scatter spot previews immediately.
moveTo(s1.px, s1.py)
panel:OnKeyDown("LEFTBUTTON")
panel:OnKeyUp("LEFTBUTTON")
check(fake.previews == 1, "click on scatter sends one PreviewTree")
check(fake.last.stateKey == s1.point.stateKey, "preview payload uses the clicked state")
check(#fake.last.nodes == #s1.point.nodes, "preview payload carries the clicked nodes")
check(#fake.last.choices == #s1.point.choices, "preview payload carries the clicked choices")
check(fake.last.snapshotId == "snap-1", "preview payload carries the baseline snapshot id")
check(panel.selectedKey == s1.point.stateKey, "clicked point becomes selected")
check(panel.message:match("Preview") ~= nil, "banner reports the preview")

-- 2. Clicking the same spot again does not resend the same preview.
panel:OnKeyDown("LEFTBUTTON")
panel:OnKeyUp("LEFTBUTTON")
check(fake.previews == 1, "same state is not sent twice")

-- 3. Feed reload (live redraw) keeps the selection and does not resend.
panel:_LoadFeed()
panel:Draw(viewPort)
check(panel.selectedKey == s1.point.stateKey, "feed reload keeps selection by state_key")
check(fake.previews == 1, "feed reload does not resend preview")

-- 4. Prev/Next walk the sorted front and preview each newly selected state.
local function findButton(id)
	for _, b in ipairs(panel._buttons) do if b.id == id then return b end end
end
local function clickButton(id)
	local b = assert(findButton(id), "button not found: " .. tostring(id))
	moveTo(b.x + b.w / 2, b.y + b.h / 2)
	panel:OnKeyDown("LEFTBUTTON")
	panel:OnKeyUp("LEFTBUTTON")
end
-- 0c. Reset EHP range clears the bounds, not the mandatory list.
clickButton("ehpreset")
check(panel.ehpMin == nil and panel.ehpMax == nil, "Reset EHP range clears both bounds")
local cdata5 = readConstraints()
check(cdata5.ehp_min == nil and cdata5.ehp_max == nil, "cleared bounds were saved as null")
check(#cdata5.mandatory_nodes == 1, "Reset EHP range does not touch mandatory nodes")
panel:Draw(viewPort)

local before = fake.previews
clickButton("next")
check(fake.previews == before + 1, "Next previews the next point")
check(panel.selectedKey == s2.point.stateKey, "Next selects the next point")
clickButton("prev")
check(fake.previews == before + 2, "Prev previews the previous point")
check(panel.selectedKey == s1.point.stateKey, "Prev returns to the first point")

-- 5. STALE_SNAPSHOT blocks further previews and keeps the last applied state selected.
fake.stale = true
moveTo(s3.px, s3.py)
panel:OnKeyDown("LEFTBUTTON")
panel:OnKeyUp("LEFTBUTTON")
check(fake.previews == before + 3, "stale click attempted preview once")
check(panel.needsResync == true, "stale error arms the resync blocker")
check(panel.message:match("Refresh snapshot") ~= nil, "stale banner asks to refresh the snapshot")
check(panel.selectedKey == s1.point.stateKey, "stale attempt does not mark the point as applied")
check(panel.pendingKey == s3.point.stateKey, "stale point is remembered as pending")

panel:Draw(viewPort)
moveTo(s4.px, s4.py)
panel:OnKeyDown("LEFTBUTTON")
panel:OnKeyUp("LEFTBUTTON")
check(fake.previews == before + 3, "clicks while stale send no requests")
check(panel.pendingKey == s4.point.stateKey, "blocked click updates the pending point")

-- 6. Refresh snapshot clears the block and re-applies the pending selection.
fake.stale = false
panel:Draw(viewPort)
clickButton("refresh")
check(fake.resets == 1, "Refresh calls ResetBaseline")
check(fake.previews == before + 4, "Refresh re-applies the pending point")
check(fake.last.stateKey == s4.point.stateKey, "pending point was previewed after resync")
check(fake.last.snapshotId == "snap-2", "post-resync preview uses the fresh snapshot")
check(panel.needsResync == false and panel.pendingKey == nil, "resync clears the blocker")
check(panel.selectedKey == s4.point.stateKey, "pending point is now selected")

-- 7. Save as Spec is explicit and only for the selected point.
panel:Draw(viewPort)
clickButton("commit")
check(fake.commits == 1, "Save as Spec calls CommitSpecs once")
check(#fake.commitMsg.specs == 1 and fake.commitMsg.specs[1].stateKey == s4.point.stateKey, "commit sends the selected spec")
check(fake.commitMsg.specs[1].nodes and #fake.commitMsg.specs[1].nodes == #s4.point.nodes, "commit payload carries nodes")
check(panel.message:match("Saved as Spec #7") ~= nil, "commit result is reported")
check(panel.selectedKey == nil, "commit clears the selection")

-- 8. Closing restores the baseline if a preview is active.
panel:Draw(viewPort)
moveTo(s5.px, s5.py)
panel:OnKeyDown("LEFTBUTTON")
panel:OnKeyUp("LEFTBUTTON")
check(fake.previews == before + 5, "selection after commit previews again")
panel:Draw(viewPort)
local wasPreviewing = fake.previewSpec ~= nil
clickButton("close")
check(wasPreviewing, "preview was active before close")
check(panel.shown == false, "Close hides the panel")
check(fake.restores >= 2, "Close restores the baseline through ResetBaseline/RestoreBaseline")
check(panel.selectedKey == nil, "Close clears the selection")

-- 9. Constraints persist across panel instances (same JSON file).
panel.ehpMin, panel.ehpMax = 12345, 23456
panel:_SaveConstraints()
local panel2 = assert(LoadModule("Modules/OptimizerPanel", build, fake))
panel2.constraintsPath = testConstraintsPath
panel2:Open()
check(panel2.ehpMin == 12345 and panel2.ehpMax == 23456, "saved EHP range is restored on the next Open")
check(panel2:IsMandatory(4) == true, "saved mandatory node is restored on the next Open")
panel2:Close()
os.remove(testConstraintsPath)

GetCursorPos = realGetCursorPos
print("ALL PANEL CHECKS PASSED")
