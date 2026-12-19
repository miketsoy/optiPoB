-- In-PoB routing check: TreeTab:Draw -> ControlHost.ProcessControlsInput -> OptimizerPanel.
local function check(cond, msg) if not cond then error("CHECK FAILED: " .. msg, 2) end print("ok - " .. msg) end
local f=assert(io.open("_pob_headless/test_orig_active.xml","rb")); local xml=f:read("*a"); f:close()
loadBuildFromXML(xml,"panel-routing")
runCallback("OnFrame")
local treeTab=build.treeTab
local fake={previews=0,gets=0}
function fake:GetBuild() self.gets=self.gets+1; self.baseline={snapshotId="snap-r"}; self.previewSpec=nil; self.previewStateKey=nil; return {ok=true} end
function fake:PreviewTree(msg) self.previews=self.previews+1; self.last=msg; self.previewSpec={}; self.previewStateKey=msg.stateKey; return {ok=true, pointsUsed=#msg.nodes, choicesUsed=#msg.choices} end
function fake:RestoreBaseline() self.restore=(self.restore or 0)+1; self.previewSpec=nil; self.previewStateKey=nil; return {ok=true} end
function fake:ResetBaseline() self.previewSpec=nil; self.baseline={snapshotId="snap-r2"}; return {ok=true} end
local testConstraintsPath = "_pob_headless/opt2/out/_test_routing_constraints.json"
os.remove(testConstraintsPath)
local panel=assert(LoadModule("Modules/OptimizerPanel", build, fake))
panel.constraintsPath = testConstraintsPath
treeTab.controls.optimizerPanel=panel
local viewPort={x=0,y=0,width=1600,height=900}
local cx,cy=0,0
local realGetCursorPos=GetCursorPos
GetCursorPos=function() return cx,cy end
local function frame(events) treeTab:Draw(viewPort, events or {}) end
panel:Open()
frame({})
check(panel._rect ~= nil and #panel._screen > 1, "panel is laid out through TreeTab:Draw")
check(type(panel._screen[2].px)=="number", "screen coordinates were stored")
check(#panel._ticksE >= 2 and #panel._ticksF >= 2, "both axes have round-number ticks")
for _,v in ipairs(panel._ticksE) do check(math.abs(v / panel._tickSteps.E - math.floor(v / panel._tickSteps.E + 0.5)) < 1e-6, "EHP tick is a multiple of its round step") end
for _,v in ipairs(panel._ticksF) do check(math.abs(v / panel._tickSteps.F - math.floor(v / panel._tickSteps.F + 0.5)) < 1e-6, "DPS tick is a multiple of its round step") end
check(panel._rect.y > viewPort.y + viewPort.height - 360, "panel is docked at the bottom")
check(panel._rect.y + panel._rect.h <= viewPort.y + viewPort.height, "panel fits inside the bottom drawer")

-- Alt+Right-Click over a tree node toggles it as mandatory while the panel is open.
local viewer = treeTab.viewer
local treeObj = build.spec.tree
local treeVp = { x = viewPort.x, y = viewPort.y, width = viewPort.width, height = viewPort.height - (32 + panel:GetDockHeight(viewPort)) }
local function nodeScreen(id)
	local n = build.spec.nodes[id]
	local scale = math.min(treeVp.width, treeVp.height) / treeObj.size * viewer.zoom
	local ox = viewer.zoomX + treeVp.x + treeVp.width / 2
	local oy = viewer.zoomY + treeVp.y + treeVp.height / 2
	return n.x * treeObj.scaleImage * scale + ox, n.y * treeObj.scaleImage * scale + oy
end
local targetId, nx, ny
for id, n in pairs(build.spec.nodes) do
	if not n.alloc and n.rsq and panel:_GraphAllows(id) then
		local sx, sy = nodeScreen(id)
		if sx >= treeVp.x + 8 and sx < treeVp.x + treeVp.width - 8 and sy >= treeVp.y + 8 and sy < treeVp.y + treeVp.height - 8 then
			targetId, nx, ny = id, sx, sy
			break
		end
	end
end
check(targetId ~= nil, "found a visible optimizable node in the tree viewport")
cx, cy = nx, ny
frame({})
check(viewer.hoverNode and viewer.hoverNode.id == targetId, "cursor is placed over the target tree node")
local realIsKeyDown = IsKeyDown
IsKeyDown = function(k) return k == "ALT" end
frame({ {type="KeyDown", key="RIGHTBUTTON", doubleClick=false} })
frame({ {type="KeyUp", key="RIGHTBUTTON"} })
IsKeyDown = realIsKeyDown
check(panel:IsMandatory(targetId) == true, "Alt+RMB on a tree node adds it to the mandatory list")
check(not build.spec.nodes[targetId].alloc, "Alt+RMB does not allocate the node into the spec")

-- The mandatory node is ring-highlighted by PassiveTreeView:Draw.
local realDrawImage = DrawImage
local ringCalls = 0
DrawImage = function(handle, x, y, w, h, ...)
	if handle == viewer.highlightRing then ringCalls = ringCalls + 1 end
	return realDrawImage(handle, x, y, w, h, ...)
end
frame({})
DrawImage = realDrawImage
check(ringCalls > 0, "mandatory node is highlighted with a ring in the tree view")
panel:ToggleMandatory(targetId)
check(panel:IsMandatory(targetId) == false and #panel.mandatory == 0, "second toggle removes the mandatory node")
frame({})

local s1=panel._screen[1]
cx,cy=s1.px,s1.py
frame({})
frame({{type="KeyDown", key="LEFTBUTTON", doubleClick=false}})
check(fake.previews==1, "TreeTab input routing delivers LEFTBUTTON click to the panel")
check(fake.last and fake.last.stateKey==s1.point.stateKey, "routed click previews the clicked spot")
frame({{type="KeyUp", key="LEFTBUTTON"}})
check(treeTab.selControl==nil or treeTab.selControl==panel, "key up handled without error")

-- A click on the panel background must not preview anything and must not click the tree underneath.
local before=fake.previews
local r=panel._rect
cx,cy=r.x+5, r.y+5
frame({})
frame({{type="KeyDown", key="LEFTBUTTON", doubleClick=false}})
check(fake.previews==before, "click on panel background does not preview")
frame({{type="KeyUp", key="LEFTBUTTON"}})
check(build.treeTab.build.spec ~= nil, "build still consistent after background click")

-- Click the Next button through the same routing.
local function button(id) for _,b in ipairs(panel._buttons) do if b.id==id then return b end end end
local b=assert(button("next"), "next button exists")
cx,cy=b.x+b.w/2,b.y+b.h/2
frame({})
frame({{type="KeyDown", key="LEFTBUTTON", doubleClick=false}})
check(fake.previews==before+1, "Next button click via routing previews the next point")
frame({{type="KeyUp", key="LEFTBUTTON"}})
-- When the Power Report drawer is shown, the panel uses the free area to its right.
treeTab.controls.powerReportList.shown = true
frame({})
local pr = treeTab.controls.powerReportList
local prx, pry = pr:GetPos()
local prw = pr:GetProperty("width")
check(panel._rect.x >= prx + prw, "panel sits to the right of the Power Report")
check(panel._rect.x + panel._rect.w <= viewPort.x + viewPort.width, "panel stays inside the viewport")
check(panel._rect.w >= 400, "panel still has a usable width beside the report")
local sx, sy = panel._screen[3].px, panel._screen[3].py
cx, cy = sx, sy
frame({})
local beforeReportClick = fake.previews
frame({{type="KeyDown", key="LEFTBUTTON", doubleClick=false}})
check(fake.previews == beforeReportClick + 1 and fake.last.stateKey == panel._screen[3].point.stateKey, "click works after moving beside the report")
frame({{type="KeyUp", key="LEFTBUTTON"}})
treeTab.controls.powerReportList.shown = false
frame({})
check(panel._rect.x == viewPort.x + 16, "without the report the panel returns to the left position")
panel:Close()
os.remove(testConstraintsPath)
GetCursorPos=realGetCursorPos
print("ALL PANEL ROUTING CHECKS PASSED")