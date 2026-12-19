-- Path of Building
-- Module: OptimizerPanel
-- In-PoB scatter explorer for the PoE2 tree optimizer front.
--
-- The panel lives inside the Tree tab: it reads live_front.json (or
-- pareto_front.json), renders the front with PoB's own Draw API, and on a
-- click applies the chosen candidate as a preview through OptimizerBridge's
-- shadow PassiveSpec. No external window, sockets, focus or timers needed.

local dkjson = require("dkjson")

local OptimizerPanel = {}
OptimizerPanel.__index = OptimizerPanel

local COL = {
	bg = { 0.065, 0.085, 0.115 },
	plot = { 0.035, 0.050, 0.070 },
	border = { 0.30, 0.42, 0.58 },
	grid = { 0.16, 0.22, 0.32 },
	text = { 0.90, 0.94, 0.98 },
	muted = { 0.60, 0.67, 0.76 },
	accent = { 0.30, 0.66, 1.00 },
	pink = { 1.00, 0.55, 0.82 },
	orange = { 1.00, 0.74, 0.40 },
	positive = { 0.38, 0.85, 0.62 },
	warn = { 1.00, 0.62, 0.50 },
	white = { 0.95, 0.98, 1.00 },
	-- All scatter points use this one neutral colour; constraints only change
	-- their alpha (dimmed = does not satisfy the current EHP range / mandatory list).
	neutral = { 0.72, 0.78, 0.86 },
	button = { 0.12, 0.16, 0.22 },
	buttonHover = { 0.16, 0.26, 0.38 },
	buttonDisabled = { 0.09, 0.10, 0.13 },
}

-- One colour per item set.  The legacy unscoped front keeps COL.neutral.
local SERIES_COLORS = {
	{ 0.30, 0.66, 1.00 },
	{ 1.00, 0.66, 0.30 },
	{ 0.38, 0.85, 0.62 },
	{ 1.00, 0.55, 0.82 },
	{ 0.78, 0.64, 1.00 },
	{ 0.95, 0.85, 0.35 },
}

local function selectionKeyFor(itemSetId, stateKey)
	if itemSetId == nil then return stateKey end
	return "set:" .. tostring(itemSetId) .. "|" .. tostring(stateKey)
end

local function nowMs()
	if type(GetTime) == "function" then
		local ok, t = pcall(GetTime)
		if ok and type(t) == "number" then
			return t
		end
	end
	return os.time() * 1000
end

local function fill(x, y, w, h, color, alpha)
	SetDrawColor(color[1], color[2], color[3], alpha or 1)
	DrawImage(nil, x, y, w, h)
end

local function outline(x, y, w, h, t, color)
	fill(x, y, w, t, color)
	fill(x, y + h - t, w, t, color)
	fill(x, y, t, h, color)
	fill(x + w - t, y, t, h, color)
end

local function textLeft(str, x, y, size, color, font)
	SetDrawColor(color[1], color[2], color[3], 1)
	DrawString(x, y, "LEFT", size or 14, font or "VAR", str)
end

local function textCentered(str, centerX, y, size, color, font)
	SetDrawColor(color[1], color[2], color[3], 1)
	DrawString(centerX, y, "CENTER_X", size or 14, font or "VAR", str)
end

local function niceStep(span, targetCount)
	if span <= 0 then return 1 end
	local raw = span / targetCount
	local mag = 10 ^ math.floor(math.log(raw) / math.log(10))
	local norm = raw / mag
	local mult
	if norm <= 1 then mult = 1
	elseif norm <= 2 then mult = 2
	elseif norm <= 2.5 then mult = 2.5
	elseif norm <= 5 then mult = 5
	else mult = 10 end
	return mult * mag
end

local function tickValues(minV, maxV, step)
	local out = {}
	local v = math.ceil(minV / step - 1e-9) * step
	local guard = 0
	while v <= maxV + step * 1e-6 and guard < 100 do
		out[#out + 1] = v
		v = v + step
		guard = guard + 1
	end
	return out
end

local function formatTick(v, step)
	if step >= 1 then
		return string.format("%.0f", v)
	end
	local digits = math.max(0, -math.floor(math.log(step) / math.log(10)))
	return string.format("%." .. digits .. "f", v)
end

local function formatEhp(v)
	if v == nil then return "-" end
	if math.abs(v) >= 10000 then return string.format("%.1fk", v / 1000) end
	return string.format("%.0f", v)
end

local function truncateToWidth(str, maxW, size, font)
	if DrawStringWidth(size, font or "VAR", str) <= maxW then return str end
	for n = #str - 1, 1, -1 do
		local candidate = str:sub(1, n) .. ".."
		if DrawStringWidth(size, font or "VAR", candidate) <= maxW then return candidate end
	end
	return ".."
end

local function scriptRoot()
	if type(GetScriptPath) == "function" then
		local ok, p = pcall(GetScriptPath)
		if ok and type(p) == "string" then return p:gsub("\\", "/"):gsub("/+$", "") end
	end
	return ""
end

local function stateKeyForRaw(raw, idx)
	local nodes = {}
	for _, v in ipairs(raw.nodes or {}) do
		local n = tonumber(v)
		if n then nodes[#nodes + 1] = tostring(n) end
	end
	table.sort(nodes)
	local choices = {}
	for _, pair in ipairs(raw.choices or {}) do
		local a, b = tonumber(pair[1]), tonumber(pair[2])
		if a and b then choices[#choices + 1] = tostring(a) .. ":" .. tostring(b) end
	end
	table.sort(choices)
	if #nodes > 0 then
		return "nodes:" .. table.concat(nodes, ",") .. "|choices:" .. table.concat(choices, ",")
	end
	return "idx:" .. tostring(idx)
end

function OptimizerPanel.new(build, bridge)
	local self = setmetatable({}, OptimizerPanel)
	self.build = build
	self.bridge = bridge
	self.shown = false
	self.points = {}
	self.feedPath = nil
	self.feedStatus = nil
	self.error = nil
	self.message = nil
	self._buttons = {}
	self._screen = {}
	self._rect = nil
	self._plotRect = nil
	self._hover = nil
	self.selected = nil
	self.selectedKey = nil
	self.pendingKey = nil
	self.needsResync = false
	self.lastReload = nil
	-- User constraints shared with the optimizer via optimizer_constraints.json.
	self.ehpMin = nil
	self.ehpMax = nil
	self.mandatory = {}
	self.mandatorySet = {}
	self._graphLoaded = false
	self._graphAllowed = nil
	self._rangeDrag = nil
	self._rangeDragValue = nil
	self._dataMinE = nil
	self._dataMaxE = nil
	self._rangeStep = nil
	self._handles = {}
	self._mandatoryRows = {}
	self._hoverRow = nil
	-- Item-set series (all null/empty in legacy bridge-less test mode).
	-- nil itemSets means "legacy single-front mode"; a table means the live
	-- build has item sets and only per-item-set feed files are displayed.
	self.itemSets = nil
	self.activeItemSetId = nil
	self.series = {}
	self._seriesById = {}
	self._itemSetRows = {}
	self._visiblePrefs = {}
	self.prefsPath = nil
	self.itemSetsDir = nil
	return self
end

-- ------------------------------------------------------------------- data

function OptimizerPanel:_CandidatePaths()
	local paths = {}
	local env = os.getenv("POB_OPTIMIZER_FEED")
	if env and env ~= "" then paths[#paths + 1] = env end
	local root = ""
	if type(GetScriptPath) == "function" then
		local ok, p = pcall(GetScriptPath)
		if ok and type(p) == "string" then root = p end
	end
	root = root:gsub("\\", "/"):gsub("/+$", "")
	if root ~= "" then
		paths[#paths + 1] = root .. "/_pob_headless/opt2/out/live_front.json"
		paths[#paths + 1] = root .. "/pareto_front.json"
	end
	paths[#paths + 1] = "_pob_headless/opt2/out/live_front.json"
	paths[#paths + 1] = "pareto_front.json"
	return paths
end

function OptimizerPanel:_ItemSetsDir()
	if self.itemSetsDir and self.itemSetsDir ~= "" then return self.itemSetsDir end
	local root = scriptRoot()
	if root ~= "" then return root .. "/_pob_headless/opt2/out/item_sets" end
	return "_pob_headless/opt2/out/item_sets"
end

function OptimizerPanel:_RunDir(itemSetId)
	return self:_ItemSetsDir() .. "/set_" .. tostring(itemSetId)
end

function OptimizerPanel:_PrefsPath()
	if self.prefsPath and self.prefsPath ~= "" then return self.prefsPath end
	local root = scriptRoot()
	if root ~= "" then return root .. "/_pob_headless/opt2/out/optimizer_ui_prefs.json" end
	return "_pob_headless/opt2/out/optimizer_ui_prefs.json"
end

function OptimizerPanel:_ReadJson(path)
	local f = io.open(path, "rb")
	if not f then return nil end
	local text = f:read("*a")
	f:close()
	if not text or #text == 0 then return nil end
	local ok, data = pcall(dkjson.decode, text)
	if ok and type(data) == "table" then return data end
	return nil
end

function OptimizerPanel:_LoadPrefs()
	local data = self:_ReadJson(self:_PrefsPath())
	if data and type(data.visibleItemSets) == "table" then
		for k, v in pairs(data.visibleItemSets) do
			if type(v) == "boolean" then self._visiblePrefs[tostring(k)] = v end
		end
	end
end

function OptimizerPanel:_SavePrefs()
	local map = {}
	for k, v in pairs(self._visiblePrefs) do map[tostring(k)] = v end
	local payload = { schema = "optimizer-ui-prefs/v1", visibleItemSets = map }
	local okEnc, text = pcall(dkjson.encode, payload)
	if not okEnc or type(text) ~= "string" then return false end
	local path = self:_PrefsPath()
	local tmp = path .. ".tmp"
	local f = io.open(tmp, "wb")
	if not f then return false end
	f:write(text)
	f:close()
	os.remove(path)
	return os.rename(tmp, path) ~= nil
end

function OptimizerPanel:_SeriesVisible(id)
	local pref = self._visiblePrefs[tostring(id)]
	if pref == nil then return true end
	return pref == true
end

function OptimizerPanel:_UpdateItemSets()
	local bridge = self.bridge
	if not bridge or type(bridge.Status) ~= "function" then return false end
	local ok, st = pcall(bridge.Status, bridge)
	if not ok or type(st) ~= "table" or type(st.itemSets) ~= "table" or #st.itemSets == 0 then return false end
	self.itemSets = st.itemSets
	self.activeItemSetId = st.activeItemSetId
	return true
end

function OptimizerPanel:_LoadFeed()
	self:_UpdateItemSets()
	if self.itemSets then return self:_LoadSeriesFeeds() end
	return self:_LoadLegacyFeed()
end

function OptimizerPanel:_ParsePoints(rawPoints, series)
	local points = {}
	for position, raw in ipairs(rawPoints or {}) do
		if type(raw) == "table" and tonumber(raw.F) and tonumber(raw.E) then
			local idx = tonumber(raw.idx) or position
			local nodes = {}
			for _, v in ipairs(raw.nodes or {}) do
				local n = tonumber(v)
				if n then nodes[#nodes + 1] = n end
			end
			table.sort(nodes)
			local nodeSet = {}
			for _, nv in ipairs(nodes) do nodeSet[nv] = true end
			local choices = {}
			for _, pair in ipairs(raw.choices or {}) do
				local a, b = tonumber(pair[1]), tonumber(pair[2])
				if a and b then choices[#choices + 1] = { a, b } end
			end
			table.sort(choices, function(x, y)
				if x[1] ~= y[1] then return x[1] < y[1] end
				return x[2] < y[2]
			end)
			local key = raw.state_key or raw.key
			if key == "" then key = nil end
			local stateKey = key and tostring(key) or stateKeyForRaw(raw, idx)
			local point = {
				idx = idx,
				position = position,
				title = tostring(raw.title or ("Point " .. tostring(idx))),
				F = tonumber(raw.F),
				E = tonumber(raw.E),
				nodes = nodes,
				nodeSet = nodeSet,
				choices = choices,
				stateKey = stateKey,
				selectionKey = selectionKeyFor(series and series.id or nil, stateKey),
				series = series,
				itemSetId = series and series.id or nil,
				itemSetTitle = series and series.title or nil,
				color = series and series.color or COL.neutral,
				knee_utopia = raw.knee_utopia == true,
				knee_chord = raw.knee_chord == true,
				baseline_dominator = raw.baseline_dominator == true,
			}
			points[#points + 1] = point
		end
	end
	table.sort(points, function(a, b)
		if a.F ~= b.F then return a.F < b.F end
		if a.E ~= b.E then return a.E < b.E end
		return a.idx < b.idx
	end)
	return points
end

function OptimizerPanel:_LoadSeriesFeeds()
	local all, byId = {}, {}
	local anyLoaded = false
	for order, rawSet in ipairs(self.itemSets) do
		local id = tonumber(rawSet.id) or rawSet.id
		local dir = self:_RunDir(id)
		local feed = self:_ReadJson(dir .. "/live_front.json")
		local runState = self:_ReadJson(dir .. "/run_state.json")
		local series = {
			id = id,
			title = tostring(rawSet.title or ("Item set " .. tostring(id))),
			color = SERIES_COLORS[((order - 1) % #SERIES_COLORS) + 1],
			visible = self:_SeriesVisible(id),
			active = rawSet.active == true or id == self.activeItemSetId,
			points = {},
			feedPath = dir .. "/live_front.json",
			feedStatus = nil,
			status = "none",
			phase = nil,
			error = nil,
			runState = runState,
			baseline = feed and feed.baseline or nil,
		}
		if feed then
			local feedSetId = type(feed.itemSet) == "table" and tonumber(feed.itemSet.id) or nil
			if feedSetId and feedSetId ~= id then
				series.status = "mismatch"
				series.error = "Front belongs to item set " .. tostring(feedSetId) .. ", not " .. tostring(id)
				feed = nil
			else
				anyLoaded = true
				series.feedStatus = tostring(feed.status or "snapshot")
				series.phase = feed.phase
				series.points = self:_ParsePoints(feed.points or {}, series)
			end
		end
		if runState then
			anyLoaded = true
			local rs = tostring(runState.status or "")
			if rs == "error" then
				series.status = "error"
				series.error = tostring(runState.error or runState.phase or "optimizer failed")
			elseif rs == "starting" or rs == "running" then
				series.status = rs
			elseif rs == "finished" then
				series.status = "finished"
			end
			series.phase = runState.phase or series.phase
		elseif series.status == "none" then
			series.status = series.feedStatus or "none"
		end
		all[#all + 1] = series
		byId[tostring(id)] = series
		byId[id] = series
	end
	self.series = all
	self._seriesById = byId
	local orderOf = {}
	for i, s in ipairs(all) do orderOf[s.id] = i end
	local points = {}
	for _, s in ipairs(all) do
		if s.visible then
			for _, p in ipairs(s.points) do points[#points + 1] = p end
		end
	end
	table.sort(points, function(a, b)
		local oa, ob = orderOf[a.itemSetId] or 0, orderOf[b.itemSetId] or 0
		if oa ~= ob then return oa < ob end
		if a.F ~= b.F then return a.F < b.F end
		return a.idx < b.idx
	end)
	self.points = points
	self.feedPath = nil
	self.feedStatus = nil
	self.error = nil
	self._screen = {}
	self:_RestoreSelection()
	return anyLoaded
end

function OptimizerPanel:_LoadLegacyFeed()
	local chosen, text
	for _, path in ipairs(self:_CandidatePaths()) do
		local f = io.open(path, "rb")
		if f then
			text = f:read("*a")
			f:close()
			if text and #text > 0 then
				chosen = path
				break
			end
			text = nil
		end
	end
	if not text then
		self.error = "Optimizer front file not found"
		self.points = {}
		self.series = {}
		self:_RestoreSelection()
		return false
	end
	local ok, data = pcall(dkjson.decode, text)
	if not ok or type(data) ~= "table" then
		self.error = "Optimizer front: invalid JSON"
		self.points = {}
		self.series = {}
		self:_RestoreSelection()
		return false
	end
	local rawPoints = data.points or (type(data[1]) == "table" and data or nil)
	if type(rawPoints) ~= "table" then
		self.error = "Optimizer front: no points"
		self.points = {}
		self.series = {}
		self:_RestoreSelection()
		return false
	end
	local legacySeries = { id = nil, title = "Legacy front", color = COL.neutral, visible = true, points = {} }
	local points = self:_ParsePoints(rawPoints, legacySeries)
	if #points == 0 then
		self.error = "Optimizer front: no valid points"
		self.points = {}
		self.series = {}
		self:_RestoreSelection()
		return false
	end
	legacySeries.points = points
	self.series = { legacySeries }
	self.points = points
	self.feedPath = chosen
	self.feedStatus = data.status and tostring(data.status) or "snapshot"
	self.error = nil
	self._screen = {}
	self:_RestoreSelection()
	return true
end

function OptimizerPanel:_FindPointByKey(key)
	if not key then return nil end
	for _, point in ipairs(self.points) do
		if point.selectionKey == key or point.stateKey == key then return point end
	end
	return nil
end

function OptimizerPanel:_RestoreSelection()
	if self.selectedKey then
		local point = self:_FindPointByKey(self.selectedKey)
		if point then
			self.selected = point
		else
			self.selectedKey = nil
			self.selected = nil
			self.pendingKey = nil
			self.message = "The selected state is no longer in the front."
		end
	end
	if self.pendingKey and not self:_FindPointByKey(self.pendingKey) then
		self.pendingKey = nil
	end
end

-- ---------------------------------------------------------------- lifecycle
-- ------------------------------------------------------------- constraints

function OptimizerPanel:_ConstraintsPath()
	if self.constraintsPath and self.constraintsPath ~= "" then return self.constraintsPath end
	local env = os.getenv("POB_OPTIMIZER_CONSTRAINTS")
	if env and env ~= "" then return env end
	local root = scriptRoot()
	if root ~= "" then return root .. "/_pob_headless/opt2/out/optimizer_constraints.json" end
	return "_pob_headless/opt2/out/optimizer_constraints.json"
end

function OptimizerPanel:_LoadConstraints()
	local path = self:_ConstraintsPath()
	self.constraintsPath = path
	self.ehpMin, self.ehpMax = nil, nil
	self.mandatory = {}
	self.mandatorySet = {}
	local f = io.open(path, "rb")
	if not f then return false end
	local text = f:read("*a")
	f:close()
	if not text or #text == 0 then return false end
	local ok, data = pcall(dkjson.decode, text)
	if not ok or type(data) ~= "table" then return false end
	local lo, hi = tonumber(data.ehp_min), tonumber(data.ehp_max)
	if lo and hi and lo > hi then lo, hi = hi, lo end
	self.ehpMin, self.ehpMax = lo, hi
	local ids, seen = {}, {}
	if type(data.mandatory_nodes) == "table" then
		for _, v in ipairs(data.mandatory_nodes) do
			local n = tonumber(v)
			if n and not seen[n] then seen[n] = true; ids[#ids + 1] = n end
		end
	end
	table.sort(ids)
	self.mandatory = ids
	self.mandatorySet = seen
	self._mandatoryRows = {}
	return true
end

function OptimizerPanel:_SaveConstraints()
	local path = self:_ConstraintsPath()
	local ids = {}
	for i, id in ipairs(self.mandatory) do ids[i] = id end
	local payload = {
		schema = "optimizer-constraints/v1",
		ehp_min = self.ehpMin or dkjson.null,
		ehp_max = self.ehpMax or dkjson.null,
		mandatory_nodes = ids,
	}
	local okEnc, text = pcall(dkjson.encode, payload)
	if not okEnc or type(text) ~= "string" then
		self.message = "Cannot encode constraints: " .. tostring(text)
		return false
	end
	local tmp = path .. ".tmp"
	local f, ferr = io.open(tmp, "wb")
	if not f then
		self.message = "Cannot write constraints: " .. tostring(ferr)
		return false
	end
	f:write(text)
	f:close()
	os.remove(path)
	local okRen, rerr = os.rename(tmp, path)
	if not okRen then
		self.message = "Cannot save constraints: " .. tostring(rerr)
		return false
	end
	return true
end

function OptimizerPanel:_NodeInfo(nodeId)
	local spec = self.build and self.build.spec
	local nodes = spec and spec.tree and spec.tree.nodes
	return nodes and nodes[nodeId] or nil
end

function OptimizerPanel:_ConstraintsSuffix()
	local parts = {}
	if self.ehpMin ~= nil or self.ehpMax ~= nil then
		parts[#parts + 1] = "EHP " .. formatEhp(self.ehpMin) .. ".." .. formatEhp(self.ehpMax)
	end
	if #self.mandatory > 0 then parts[#parts + 1] = "mandatory " .. #self.mandatory end
	if #parts == 0 then return "" end
	return " | " .. table.concat(parts, " | ")
end

-- The optimizer's graph.json defines which passive ids the optimiser can allocate.
-- Cache the passable component reachable from the baseline allocation.
function OptimizerPanel:_GraphAllows(nodeId)
	if self._graphLoaded then
		return self._graphAllowed == nil or self._graphAllowed[nodeId] == true
	end
	self._graphLoaded = true
	local root = scriptRoot()
	local path = root ~= "" and (root .. "/_pob_headless/opt2/graph.json") or "_pob_headless/opt2/graph.json"
	local f = io.open(path, "rb")
	if not f then return true end
	local text = f:read("*a")
	f:close()
	local ok, graph = pcall(dkjson.decode, text)
	if not ok or type(graph) ~= "table" or type(graph.nodes) ~= "table" or type(graph.baseAlloc) ~= "table" then return true end
	local nodes = {}
	for _, n in ipairs(graph.nodes) do
		if type(n) == "table" and tonumber(n.id) then nodes[tonumber(n.id)] = n end
	end
	local passable = {}
	for id, n in pairs(nodes) do
		local t = n.type
		if (not n.ascendancy or n.ascendancy == "")
			and t ~= "ClassStart" and t ~= "AscendClassStart" and t ~= "OnlyImage" and t ~= "Mastery"
			and not n.multipleChoice and not n.unlockConstraint and not n.variantRequirement
			and not n.freeAllocate and (n.allocMode or 0) == 0 then
			passable[id] = true
		end
	end
	local seen, stack = {}, {}
	for _, v in ipairs(graph.baseAlloc) do
		local id = tonumber(v)
		if id and passable[id] and not seen[id] then seen[id] = true; stack[#stack + 1] = id end
	end
	while #stack > 0 do
		local u = stack[#stack]
		stack[#stack] = nil
		for _, v in ipairs(nodes[u].neighbors or {}) do
			local id = tonumber(v)
			if id and passable[id] and not seen[id] then seen[id] = true; stack[#stack + 1] = id end
		end
	end
	local allowed = {}
	for id in pairs(seen) do allowed[id] = true end
	for _, v in ipairs(graph.baseAlloc) do local id = tonumber(v); if id then allowed[id] = true end end
	self._graphAllowed = allowed
	return allowed[nodeId] == true
end

function OptimizerPanel:IsMandatory(nodeId)
	return self.mandatorySet[tonumber(nodeId) or -1] == true
end

function OptimizerPanel:ToggleMandatory(nodeId, node)
	nodeId = tonumber(nodeId)
	if not nodeId then return nil end
	node = node or self:_NodeInfo(nodeId)
	local name = node and (node.name or node.dn) or ("#" .. tostring(nodeId))
	if self.mandatorySet[nodeId] then
		self.mandatorySet[nodeId] = nil
		for i = #self.mandatory, 1, -1 do
			if self.mandatory[i] == nodeId then table.remove(self.mandatory, i); break end
		end
		self:_SaveConstraints()
		self.message = string.format("Mandatory removed: %s (#%d) | %d left.", name, nodeId, #self.mandatory)
		return true
	end
	if not node then
		self.message = "Mandatory refused: node #" .. tostring(nodeId) .. " is not in the current PoB tree."
		return false
	end
	if node.ascendancyName or node.type == "Mastery" or node.type == "ClassStart" or node.type == "AscendClassStart"
		or node.type == "OnlyImage" or node.isMultipleChoiceVariant then
		self.message = "Mandatory refused: " .. name .. " is not a passive or jewel-socket node."
		return false
	end
	if not self:_GraphAllows(nodeId) then
		self.message = "Mandatory refused: " .. name .. " is not reachable/optimizable in the optimizer's tree graph."
		return false
	end
	self.mandatorySet[nodeId] = true
	self.mandatory[#self.mandatory + 1] = nodeId
	table.sort(self.mandatory)
	self:_SaveConstraints()
	self.message = string.format("Mandatory added: %s (#%d) | %d total. Press Recalculate or click an item set to run.", name, nodeId, #self.mandatory)
	return true
end

function OptimizerPanel:_PointSatisfiesConstraints(point)
	if self.ehpMin ~= nil and point.E < self.ehpMin - 1e-6 then return false end
	if self.ehpMax ~= nil and point.E > self.ehpMax + 1e-6 then return false end
	if #self.mandatory > 0 then
		local have = point.nodeSet
		if not have then return true end
		for id in pairs(self.mandatorySet) do
			if not have[id] then return false end
		end
	end
	return true
end

function OptimizerPanel:_ToggleSeriesVisibility(itemSetId)
	local id = tonumber(itemSetId) or itemSetId
	local series = self._seriesById[tostring(id)] or self._seriesById[id]
	if not series then return end
	local newVisible = not series.visible
	self._visiblePrefs[tostring(series.id)] = newVisible
	self:_SavePrefs()
	if not newVisible and self.selected and self.selected.series == series then
		if self.bridge.previewSpec then pcall(self.bridge.RestoreBaseline, self.bridge) end
		self.selectedKey = nil
		self.selected = nil
		self.pendingKey = nil
	end
	self:_LoadSeriesFeeds()
	self.message = string.format("Item set '%s' %s in the comparison.", series.title, newVisible and "shown" or "hidden")
end

function OptimizerPanel:_RecalcItemSetId()
	if self.selected and self.selected.itemSetId then return self.selected.itemSetId end
	if self.activeItemSetId then return self.activeItemSetId end
	if self.itemSets and #self.itemSets == 1 then return tonumber(self.itemSets[1].id) end
	return nil
end

function OptimizerPanel:_StartRun(itemSetId)
	itemSetId = tonumber(itemSetId)
	if not itemSetId then
		self.message = "Click an item set name to start its optimizer."
		return false
	end
	local series = self._seriesById[tostring(itemSetId)] or self._seriesById[itemSetId]
	local title = series and series.title or ("Item set " .. tostring(itemSetId))
	if series and (series.status == "running" or series.status == "starting") then
		self.message = string.format("Optimizer for '%s' is already running; its front will update here.", title)
		return false
	end
	self:_SaveConstraints()
	if type(self.bridge.StartOptimizer) ~= "function" then
		self.message = "Optimizer launch is not available in this bridge."
		return false
	end
	local ok, res = pcall(self.bridge.StartOptimizer, self.bridge, itemSetId)
	if not ok then
		self.message = "Optimizer start error: " .. tostring(res)
		return false
	end
	if type(res) ~= "table" or not res.ok then
		local code = type(res) == "table" and res.error or "ERROR"
		local detail = type(res) == "table" and (res.message or "") or tostring(res)
		self.message = "Optimizer start failed [" .. tostring(code) .. "]: " .. tostring(detail)
		return false
	end
	if type(res.itemSets) == "table" and #res.itemSets > 0 then
		self.itemSets = res.itemSets
		self.activeItemSetId = res.activeItemSetId
	end
	if series then
		series.status = "starting"
		series.phase = "queued"
		series.runState = { status = "starting", phase = "queued", itemSetId = itemSetId }
	end
	self.selectedKey = nil
	self.selected = nil
	self.pendingKey = nil
	self.needsResync = false
	self.lastReload = nil
	self.message = string.format("Started optimizer for '%s'. Recalculating with current EHP and mandatory constraints...", title)
	return true
end


-- ---------------------------------------------------------------- lifecycle

function OptimizerPanel:Open()
	self.shown = true
	self.needsResync = false
	self.pendingKey = nil
	self.message = nil
	self._hover = nil
	self:_LoadConstraints()
	self:_LoadPrefs()
	self.lastReload = nowMs()
	local ok, st = pcall(self.bridge.GetBuild, self.bridge)
	if not ok or type(st) ~= "table" or not st.ok then
		self.message = "Cannot take the PoB snapshot: " .. tostring(ok and st and (st.message or st.error) or st)
		return
	end
	if type(st.itemSets) == "table" and #st.itemSets > 0 then
		self.itemSets = st.itemSets
		self.activeItemSetId = st.activeItemSetId
	end
	local loaded = self:_LoadFeed()
	if self.bridge.previewSpec and self.bridge.previewStateKey then
		self.selectedKey = selectionKeyFor(self.bridge.previewItemSetId, self.bridge.previewStateKey)
		self:_RestoreSelection()
	end
	if self.itemSets then
		if loaded then
			self.message = "Click a point to preview its tree in that item set. Click an item set name to optimize it." .. self:_ConstraintsSuffix()
		else
			self.message = self.error or "No item-set results yet. Click an item set name to run its optimizer." .. self:_ConstraintsSuffix()
		end
	elseif loaded then
		self.message = string.format("Click a point to preview its tree (%d points).", #self.points) .. self:_ConstraintsSuffix()
	else
		self.message = self.error or "Optimizer front is not available"
	end
	self.lastReload = nowMs()
end

function OptimizerPanel:Close()
	if not self.shown then return end
	self.shown = false
	if self.bridge.previewSpec then
		pcall(self.bridge.RestoreBaseline, self.bridge)
	end
	self.selectedKey = nil
	self.selected = nil
	self.pendingKey = nil
	self._hover = nil
	self.needsResync = false
	self.message = nil
end

function OptimizerPanel:GetDockHeight(viewPort)
	-- Height reserved at the bottom of the Tree tab while the panel is shown.
	if not self.shown then return 0 end
	local vh = viewPort and viewPort.height or 1000
	return math.min(360, math.max(250, vh - 360))
end

function OptimizerPanel:IsShown()
	return self.shown == true
end

function OptimizerPanel:SetFocus(focus)
	self.hasFocus = focus
end

function OptimizerPanel:IsMouseOver()
	if not self.shown or not self._rect then return false end
	local cx, cy = GetCursorPos()
	local r = self._rect
	return cx >= r.x and cx < r.x + r.w and cy >= r.y and cy < r.y + r.h
end

-- ------------------------------------------------------------- selection

function OptimizerPanel:_Preview(point, force)
	local bridge = self.bridge
	if self.needsResync and not force then
		self.message = "PoB build changed. Press 'Refresh snapshot'."
		return false
	end
	if not force and bridge.previewSpec and bridge.previewStateKey == point.stateKey
		and bridge.previewItemSetId == point.itemSetId and self.selectedKey == point.selectionKey then
		return true
	end
	local payload = {
		title = point.title,
		nodes = point.nodes,
		choices = point.choices,
		stateKey = point.stateKey,
		itemSetId = point.itemSetId,
		snapshotId = bridge.baseline and bridge.baseline.snapshotId or nil,
	}
	local ok, res = pcall(bridge.PreviewTree, bridge, payload)
	if not ok then
		self.message = "Preview error: " .. tostring(res)
		return false
	end
	if type(res) ~= "table" or not res.ok then
		local code = type(res) == "table" and res.error or "ERROR"
		if code == "STALE_SNAPSHOT" or code == "NO_BASELINE" then
			self.needsResync = true
			self.pendingKey = point.selectionKey
			self.message = "PoB build changed. Press 'Refresh snapshot' to apply the selected point."
		else
			self.message = "Preview failed [" .. tostring(code) .. "]: " .. tostring(type(res) == "table" and (res.message or "") or res)
		end
		return false
	end
	self.needsResync = false
	self.selectedKey = point.selectionKey
	self.selected = point
	self.pendingKey = nil
	local label = point.itemSetTitle and (" [" .. point.itemSetTitle .. "]") or ""
	self.message = string.format("Preview%s: %d nodes, %d choices applied; PoB item set switched if needed. Original Spec is unchanged.", label, res.pointsUsed or #point.nodes, res.choicesUsed or #point.choices)
	return true
end

function OptimizerPanel:_Choose(point)
	if not point then return end
	if self.needsResync then
		self.selectedKey = point.selectionKey
		self.selected = point
		self.pendingKey = point.selectionKey
		self.message = "PoB build changed. Press 'Refresh snapshot' to apply the selected point."
		return
	end
	self:_Preview(point)
end

function OptimizerPanel:_Step(delta)
	local n = #self.points
	if n == 0 then return end
	local pos = 0
	if self.selected then
		for i, point in ipairs(self.points) do
			if point == self.selected then pos = i break end
		end
	end
	local newPos
	if pos == 0 then
		newPos = delta > 0 and 1 or n
	else
		newPos = ((pos - 1 + delta) % n) + 1
	end
	self:_Choose(self.points[newPos])
end

function OptimizerPanel:_RefreshSnapshot()
	local bridge = self.bridge
	local ok, res = pcall(bridge.ResetBaseline, bridge)
	if not ok or type(res) ~= "table" or not res.ok then
		self.message = "Snapshot refresh failed: " .. tostring(ok and res and (res.message or res.error) or res)
		return
	end
	self.needsResync = false
	local wanted = self.pendingKey or self.selectedKey
	self.pendingKey = nil
	local point = wanted and self:_FindPointByKey(wanted)
	if point then
		self.selectedKey = point.selectionKey
		self.selected = point
		self.message = "Snapshot refreshed. Applying preview..."
		self:_Preview(point, true)
	else
		self.selectedKey = nil
		self.selected = nil
		self.message = "Snapshot refreshed. Click a point to preview its tree."
	end
end

function OptimizerPanel:_CommitSelected()
	local point = self.selected
	if not point or self.needsResync then
		self.message = "Preview a point first."
		return
	end
	local payload = { title = point.title, nodes = point.nodes, choices = point.choices, stateKey = point.stateKey, itemSetId = point.itemSetId }
	local ok, res = pcall(self.bridge.CommitSpecs, self.bridge, { specs = { payload }, selectIndex = 1, itemSetId = point.itemSetId })
	if not ok then
		self.message = "Save error: " .. tostring(res)
		return
	end
	if type(res) ~= "table" or not res.ok then
		if type(res) == "table" and res.error == "STALE_SNAPSHOT" then
			self.needsResync = true
			self.pendingKey = point.selectionKey
			self.message = "PoB build changed. Press 'Refresh snapshot' to apply the selected point."
		else
			self.message = "Save failed [" .. tostring(type(res) == "table" and res.error or "ERROR") .. "]: " .. tostring(type(res) == "table" and (res.message or "") or res)
		end
		return
	end
	self.message = string.format("Saved as Spec #%s. Press Ctrl+S in PoB to write the build to disk.", tostring(res.activeSpecIndex or "?"))
	self.selectedKey = nil
	self.selected = nil
	self.pendingKey = nil
	self._hover = nil
	self.needsResync = false
	pcall(self.bridge.GetBuild, self.bridge)
end

function OptimizerPanel:_PressButton(id)
	if id == "prev" then
		self:_Step(-1)
	elseif id == "next" then
		self:_Step(1)
	elseif id == "recalc" then
		local target = self:_RecalcItemSetId()
		if target then self:_StartRun(target) else self.message = "Click an item set name to start its optimizer." end
	elseif id == "refresh" then
		self:_RefreshSnapshot()
	elseif id == "commit" then
		self:_CommitSelected()
	elseif id == "close" then
		self:Close()
	elseif id == "ehpreset" then
		if self.ehpMin ~= nil or self.ehpMax ~= nil then
			self.ehpMin, self.ehpMax = nil, nil
			if self:_SaveConstraints() then
				self.message = "EHP range cleared (unbounded) | applies to the next optimizer run/round."
			end
		end
	end
end

function OptimizerPanel:_PointAt(cx, cy)
	local best, bestDist = nil, 12 * 12
	for _, s in ipairs(self._screen or {}) do
		local dx, dy = s.px - cx, s.py - cy
		local dist = dx * dx + dy * dy
		if dist <= bestDist then
			bestDist = dist
			best = s
		end
	end
	return best
end

function OptimizerPanel:_RangeHandleAt(cx, cy)
	local plot = self._plotRect
	if not plot or not self._dataMinE or not self._dataMaxE then return nil end
	if cy < plot.y - 2 or cy > plot.y + plot.h + 2 then return nil end
	local bestKind, bestDist = nil, 6
	for _, h in ipairs(self._handles or {}) do
		local d = math.abs(cx - h.x)
		if d <= bestDist then bestDist = d; bestKind = h.kind end
	end
	return bestKind
end

function OptimizerPanel:_RangeValueAtX(cx)
	local plot, minE, maxE = self._plotRect, self._dataMinE, self._dataMaxE
	if not plot or not minE or not maxE or maxE <= minE then return nil end
	local f = (cx - plot.x) / plot.w
	if f < 0 then f = 0 elseif f > 1 then f = 1 end
	return minE + f * (maxE - minE)
end

function OptimizerPanel:_SnapRangeValue(v)
	local step = self._rangeStep or 1
	if step > 0 then v = math.floor(v / step + 0.5) * step end
	return v
end

function OptimizerPanel:_UpdateRangeDrag(cx)
	local kind = self._rangeDrag
	if not kind then return end
	local v = self:_RangeValueAtX(cx)
	if not v then return end
	v = self:_SnapRangeValue(v)
	local eps = (self._dataMaxE - self._dataMinE) * 0.0005
	if kind == "lo" then
		local hi = self.ehpMax or self._dataMaxE
		if v > hi - eps then v = hi - eps end
		if v < self._dataMinE then v = self._dataMinE end
	else
		local lo = self.ehpMin or self._dataMinE
		if v < lo + eps then v = lo + eps end
		if v > self._dataMaxE then v = self._dataMaxE end
	end
	self._rangeDragValue = v
end

function OptimizerPanel:OnKeyDown(key, doubleClick)
	if not self.shown then return nil end
	if key ~= "LEFTBUTTON" then return nil end
	local cx, cy = GetCursorPos()
	for _, b in ipairs(self._buttons or {}) do
		if cx >= b.x and cx < b.x + b.w and cy >= b.y and cy < b.y + b.h then
			if b.enabled ~= false then self:_PressButton(b.id) end
			return self
		end
	end
	-- Item-set rows: the colour box toggles visibility, the name starts a run.
	for _, row in ipairs(self._itemSetRows or {}) do
		if cx >= row.x and cx < row.x + row.w and cy >= row.y and cy < row.y + row.h then
			if cx < row.checkRight then
				self:_ToggleSeriesVisibility(row.id)
			else
				self:_StartRun(row.id)
			end
			return self
		end
	end
	-- "x" boxes of the mandatory-node list
	for _, row in ipairs(self._mandatoryRows or {}) do
		if cx >= row.rx and cx < row.rx + row.rw and cy >= row.ry and cy < row.ry + row.rh then
			self:ToggleMandatory(row.id)
			return self
		end
	end
	-- EHP range handles (the two vertical lines in the plot)
	local hit = self:_RangeHandleAt(cx, cy)
	if hit then
		self._rangeDrag = hit
		self._rangeDragValue = (hit == "lo") and self.ehpMin or self.ehpMax
		self:_UpdateRangeDrag(cx)
		return self
	end
	local spot = self:_PointAt(cx, cy)
	if spot then self:_Choose(spot.point) end
	return self
end

function OptimizerPanel:OnKeyUp(key)
	if key == "LEFTBUTTON" and self._rangeDrag then
		local kind = self._rangeDrag
		local v, cx = self._rangeDragValue, GetCursorPos()
		self._rangeDrag = nil
		self._rangeDragValue = nil
		local plot = self._plotRect
		if v ~= nil and plot then
			if kind == "lo" then self.ehpMin = v else self.ehpMax = v end
			if self.ehpMin and self.ehpMax and self.ehpMin > self.ehpMax then
				self.ehpMin, self.ehpMax = self.ehpMax, self.ehpMin
			end
			if self:_SaveConstraints() then
				self.message = string.format("EHP range saved: %s .. %s | applies to the next optimizer run/round.",
					self.ehpMin and formatEhp(self.ehpMin) or "min", self.ehpMax and formatEhp(self.ehpMax) or "max")
			end
		end
	end
	return nil
end

-- ---------------------------------------------------------------- drawing

function OptimizerPanel:_DrawButton(id, bx, by, bw, text, cx, cy, enabled)
	local bh = 24
	local hovered = enabled ~= false and cx >= bx and cx < bx + bw and cy >= by and cy < by + bh
	local bg = COL.button
	if enabled == false then bg = COL.buttonDisabled elseif hovered then bg = COL.buttonHover end
	fill(bx, by, bw, bh, bg, 1)
	outline(bx, by, bw, bh, 1, enabled == false and COL.grid or (hovered and COL.accent or COL.border))
	SetDrawColor(1, 1, 1, 1)
	textCentered(text, bx + bw / 2, by + 4, 14, enabled == false and COL.muted or COL.text, "VAR")
	self._buttons[#self._buttons + 1] = { id = id, x = bx, y = by, w = bw, h = bh, enabled = enabled ~= false }
end

function OptimizerPanel:Draw(viewPort, noTooltip)
	if not self.shown then return end
	local now = nowMs()
	if not self.lastReload or now < self.lastReload or now - self.lastReload >= 2000 then
		self:_LoadFeed()
		self.lastReload = now
	end
	local bridge = self.bridge
	if self.selectedKey and not bridge.previewSpec and not self.needsResync then
		-- Preview was cleared outside the panel (spec switch, external restore).
		self.selectedKey = nil
		self.selected = nil
		self.pendingKey = nil
		self.message = "Preview was cleared. Click a point to preview its tree again."
	end

	local vx, vy, vw, vh = viewPort.x, viewPort.y, viewPort.width, viewPort.height
	-- The panel is a bottom drawer: TreeTab:Draw reserves GetDockHeight(viewPort)
	-- for it (and shrinks the tree viewport), so the tree is never covered.
	local dockH = self:GetDockHeight(viewPort)
	local w = math.min(960, vw - 32)
	local x = vx + 16
	local tab = self.build and self.build.treeTab
	local report = tab and tab.controls and tab.controls.powerReportList
	local ry = nil
	if report then
		local ok, rx, ryv = pcall(report.GetPos, report)
		if ok and type(rx) == "number" and type(ryv) == "number" then ry = ryv end
	end
	local y = ry or (vy + vh - dockH + 22)
	local h = vy + vh - y - 8
	if h < 240 then
		-- The Tree tab has not positioned its controls yet (e.g. a unit test
		-- calling Draw directly): use the nominal drawer geometry.
		y = vy + vh - dockH + 22
		h = vy + vh - y - 8
	end
	-- The Power Report occupies the left part of the drawer. Use the free
	-- space to its right while it is shown.
	if report and report.shown then
		local ok, rx = pcall(report.GetPos, report)
		if ok and type(rx) == "number" then
			local rw = 700
			local okw, width = pcall(report.GetProperty, report, "width")
			if okw and tonumber(width) then rw = tonumber(width) end
			local candX = rx + rw + 16
			local avail = vx + vw - 16 - candX
			if avail >= 400 then
				x = candX
				w = math.min(960, avail)
			end
		end
	end
	if w < 460 or h < 240 then return end
	self._rect = { x = x, y = y, w = w, h = h }
	self._buttons = {}

	fill(x, y, w, h, COL.bg, 0.97)
	outline(x, y, w, h, 1, COL.border)

	-- Horizontal layout: item-set selector | action buttons | scatter plot.
	-- The legacy single-front mode has no item-set column.
	local hasSets = self.itemSets ~= nil
	local itemX = x + 10
	local itemW = hasSets and (w >= 760 and 246 or 188) or 0
	local colX = itemX + itemW + (hasSets and 10 or 0)
	local colW = 140
	local plotX = colX + colW + 10
	local plotTop = y + 27
	local footerY = y + h - 19
	local plot = { x = plotX, y = plotTop, w = x + w - 10 - plotX, h = footerY - 4 - plotTop }
	if plot.w < 220 or plot.h < 80 then return end
	self._plotRect = plot

	textLeft("PoE2 TREE OPTIMIZER", plot.x, y + 5, 15, COL.text, "VAR BOLD")
	local caption
	if hasSets then
		local running, errors = 0, 0
		for _, s in ipairs(self.series) do
			if s.status == "running" or s.status == "starting" then running = running + 1 end
			if s.status == "error" or s.status == "mismatch" then errors = errors + 1 end
		end
		caption = string.format("%d sets | %d points shown", #self.series, #self.points)
		if running > 0 then caption = caption .. " | " .. running .. " running" end
		if errors > 0 then caption = caption .. " | " .. errors .. " error" end
	else
		caption = string.format("%d points | %s", #self.points, tostring(self.feedStatus or "snapshot"))
		if self.feedPath then
			caption = caption .. " | " .. (self.feedPath:match("([^/]+)$") or self.feedPath)
		end
	end

	fill(plot.x, plot.y, plot.w, plot.h, COL.plot, 1)
	outline(plot.x, plot.y, plot.w, plot.h, 1, COL.grid)

	local minE, maxE, minF, maxF = math.huge, -math.huge, math.huge, -math.huge
	for _, point in ipairs(self.points) do
		if point.E < minE then minE = point.E end
		if point.E > maxE then maxE = point.E end
		if point.F < minF then minF = point.F end
		if point.F > maxF then maxF = point.F end
	end
	if minE > maxE then minE, maxE = 0, 1 end
	if minF > maxF then minF, maxF = 0, 1 end
	if maxE == minE then maxE = minE + 1 end
	if maxF == minF then maxF = minF + 1 end
	-- Keep active EHP bounds inside the plotted X extent so the handles stay
	-- reachable even when the (constrained) feed only contains in-range points.
	if self.ehpMin ~= nil then minE = math.min(minE, self.ehpMin) end
	if self.ehpMax ~= nil then maxE = math.max(maxE, self.ehpMax) end
	local padE = (maxE - minE) * 0.08
	local padF = (maxF - minF) * 0.08
	minE, maxE = minE - padE, maxE + padE
	minF, maxF = minF - padF, maxF + padF

	local stepE = niceStep(maxE - minE, 5)
	local stepF = niceStep(maxF - minF, 5)
	local ticksE = tickValues(minE, maxE, stepE)
	local ticksF = tickValues(minF, maxF, stepF)
	self._ticksE, self._ticksF = ticksE, ticksF
	self._tickSteps = { E = stepE, F = stepF }
	self._dataMinE, self._dataMaxE = minE, maxE
	self._rangeStep = niceStep(maxE - minE, 100)
	local cx, cy = GetCursorPos()

	local function toX(v) return plot.x + (v - minE) / (maxE - minE) * plot.w end
	local function toY(v) return plot.y + plot.h - (v - minF) / (maxF - minF) * plot.h end
	for _, v in ipairs(ticksE) do
		local gx = toX(v)
		fill(gx, plot.y + 1, 1, plot.h - 2, COL.grid, 0.55)
	end
	for _, v in ipairs(ticksF) do
		local gy = toY(v)
		fill(plot.x + 1, gy, plot.w - 2, 1, COL.grid, 0.55)
	end
	-- EHP range: two draggable vertical handles; the outside zones are dimmed
	-- (points keep the same neutral colour, only their alpha changes).
	if self._rangeDrag then self:_UpdateRangeDrag(cx) end
	local loVal, hiVal = self.ehpMin, self.ehpMax
	if self._rangeDrag == "lo" then loVal = self._rangeDragValue
	elseif self._rangeDrag == "hi" then hiVal = self._rangeDragValue end
	local function clampX(v)
		if v == nil then return nil end
		if v <= minE then return plot.x end
		if v >= maxE then return plot.x + plot.w end
		return toX(v)
	end
	local loX, hiX = clampX(loVal), clampX(hiVal)
	local shadeLoX = loX or plot.x
	local shadeHiX = hiX or (plot.x + plot.w)
	if shadeLoX > plot.x then
		fill(plot.x + 1, plot.y + 1, shadeLoX - plot.x - 1, plot.h - 2, { 0, 0, 0 }, 0.45)
	end
	if shadeHiX < plot.x + plot.w then
		fill(shadeHiX, plot.y + 1, plot.x + plot.w - shadeHiX - 1, plot.h - 2, { 0, 0, 0 }, 0.45)
	end
	local screen = {}
	for i, point in ipairs(self.points) do
		screen[i] = { px = toX(point.E), py = toY(point.F), point = point }
	end
	self._screen = screen

	-- Round-number axis ticks, with labels inside the plot box so the axis
	-- text costs no extra vertical space.
	for _, v in ipairs(ticksE) do
		local tx = toX(v)
		fill(tx, plot.y + plot.h - 5, 1, 5, COL.muted, 0.9)
		local label = formatTick(v, stepE)
		local tw = DrawStringWidth(11, "VAR", label)
		local lx = tx - tw / 2
		if lx < plot.x + 2 then lx = plot.x + 2 end
		if lx + tw > plot.x + plot.w - 2 then lx = plot.x + plot.w - 2 - tw end
		textLeft(label, lx, plot.y + plot.h - 16, 11, COL.muted, "VAR")
	end
	for _, v in ipairs(ticksF) do
		local ty = toY(v)
		fill(plot.x + 1, ty, 5, 1, COL.muted, 0.9)
		local label = formatTick(v, stepF)
		local ly = ty - 6
		if ly < plot.y + 1 then ly = plot.y + 1 end
		if ly > plot.y + plot.h - 14 then ly = plot.y + plot.h - 14 end
		textLeft(label, plot.x + 7, ly, 11, COL.muted, "VAR")
	end

	-- Draggable EHP handles (drawn above the axis labels, below the points).
	self._handles = {}
	local handleSpecs = {
		{ kind = "lo", x = loX or plot.x, v = loVal },
		{ kind = "hi", x = hiX or (plot.x + plot.w), v = hiVal },
	}
	for _, h in ipairs(handleSpecs) do
		if h.x then
			local hovered = self._rangeDrag == h.kind or (not self._rangeDrag and math.abs(cx - h.x) <= 5 and cy >= plot.y - 2 and cy <= plot.y + plot.h + 2)
			local hcol = hovered and COL.white or COL.accent
			fill(h.x - 1, plot.y + 1, 2, plot.h - 2, hcol, 0.95)
			fill(h.x - 4, plot.y + plot.h - 12, 8, 12, hcol, 1)
			local label = h.v and formatEhp(h.v) or (h.kind == "lo" and "min" or "max")
			local lw = DrawStringWidth(10, "VAR", label)
			local lx = h.x + 5
			if lx + lw > plot.x + plot.w - 2 then lx = h.x - 5 - lw end
			if lx < plot.x + 2 then lx = plot.x + 2 end
			fill(lx - 2, plot.y + 2, lw + 4, 13, COL.bg, 0.85)
			textLeft(label, lx, plot.y + 3, 10, hcol, "VAR")
			self._handles[#self._handles + 1] = { kind = h.kind, x = h.x }
		end
	end
	local hover, bestDist = nil, 12 * 12
	for _, s in ipairs(screen) do
		local dx, dy = s.px - cx, s.py - cy
		local dist = dx * dx + dy * dy
		if dist <= bestDist then
			bestDist = dist
			hover = s
		end
	end
	self._hover = hover

	for _, s in ipairs(screen) do
		local point = s.point
		-- Colour identifies the item set; the legacy front stays neutral.
		local color = point.color or COL.neutral
		local valid = self:_PointSatisfiesConstraints(point)
		local selected = self.selectedKey ~= nil and point.selectionKey == self.selectedKey
		local size = 6
		if selected then
			fill(s.px - 8, s.py - 8, 16, 16, COL.white, 1)
			fill(s.px - 6, s.py - 6, 12, 12, color, 1)
		elseif hover == s then
			fill(s.px - 6, s.py - 6, 12, 12, COL.white, 1)
			fill(s.px - 4, s.py - 4, 8, 8, color, 1)
		else
			fill(s.px - size / 2, s.py - size / 2, size, size, color, valid and 1 or 0.28)
		end
		s.color = color
		s.size = size
		s.valid = valid
	end

	-- Left side: action buttons, then the mandatory-node list below.
	local bx = colX
	local by = y + 8
	local function button(id, label, enabled)
		self:_DrawButton(id, bx, by, colW, label, cx, cy, enabled)
		by = by + 26
	end
	local recalcTarget = self:_RecalcItemSetId()
	button("recalc", "Recalculate", recalcTarget ~= nil)
	button("prev", "Prev", true)
	button("next", "Next", true)
	button("refresh", "Refresh snapshot", true)
	button("commit", "Save as Spec", self.selected ~= nil and not self.needsResync)
	button("close", "Close", true)
	button("ehpreset", "Reset EHP range", self.ehpMin ~= nil or self.ehpMax ~= nil)

	-- Item sets column: colour box toggles the comparison series; clicking the
	-- name/row launches a background recalculation for that item set.
	self._itemSetRows = {}
	if hasSets then
		textLeft("ITEM SETS", itemX, y + 27, 11, COL.text, "VAR BOLD")
		local ihint = "box show | name run"
		local ihw = DrawStringWidth(9, "VAR", ihint)
		if DrawStringWidth(11, "VAR BOLD", "ITEM SETS") + ihw + 8 <= itemW then
			textLeft(ihint, itemX + itemW - ihw, y + 28, 9, COL.muted, "VAR")
		end
		local rowsTop = y + 45
		local maxRows = math.max(1, math.floor((footerY - rowsTop - 2) / 22))
		local shown = math.min(#self.series, maxRows)
		local overflow = #self.series - shown
		if overflow > 0 and maxRows >= 2 then shown = maxRows - 1; overflow = #self.series - shown end
		local rowY = rowsTop
		for i = 1, shown do
			local s = self.series[i]
			local rr = { id = s.id, x = itemX, y = rowY, w = itemW, h = 20, checkRight = itemX + 20 }
			local rowHover = cx >= rr.x and cx < rr.x + rr.w and cy >= rr.y and cy < rr.y + rr.h
			local boxC = s.color or COL.accent
			fill(itemX, rowY + 2, 14, 14, s.visible and boxC or COL.button, s.visible and 0.95 or 1)
			outline(itemX, rowY + 2, 14, 14, 1, s.visible and boxC or COL.border)
			if s.visible then textCentered("x", itemX + 7, rowY + 3, 12, { 0.04, 0.06, 0.09 }, "VAR BOLD") end
			local statusStr, statusCol = "-", COL.muted
			if s.status == "running" or s.status == "starting" then statusStr, statusCol = "RUN", COL.accent
			elseif s.status == "error" or s.status == "mismatch" then statusStr, statusCol = "ERR", COL.warn
			elseif #s.points > 0 then statusStr, statusCol = tostring(#s.points), s.visible and COL.text or COL.muted
			elseif s.status == "finished" then statusStr, statusCol = "0", COL.muted end
			local sw = DrawStringWidth(10, "VAR", statusStr)
			local nameW = itemW - 22 - sw - 4
			local nameCol = s.visible and (s.active and COL.text or COL.muted) or COL.grid
			local nameFont = s.active and "VAR BOLD" or "VAR"
			textLeft(truncateToWidth(s.title, math.max(30, nameW), 12, nameFont), itemX + 19, rowY + 2, 12, nameCol, nameFont)
			textLeft(statusStr, itemX + itemW - sw, rowY + 3, 10, statusCol, "VAR")
			if s.active then fill(itemX + itemW - 3, rowY + 4, 2, 12, s.visible and boxC or COL.border, 1) end
			if rowHover then
				-- Hover text is composed later in the shared header line.
				rr.hovered = true
			end
			self._itemSetRows[#self._itemSetRows + 1] = rr
			rowY = rowY + 22
		end
		if overflow > 0 then
			textLeft("+" .. overflow .. " more item sets", itemX, rowY, 10, COL.muted, "VAR")
		end
		local noteY = rowY + (overflow > 0 and 13 or 3)
		if noteY <= footerY - 12 and #self.series > 0 then
			local s1 = self.series[1]
			if s1.status == "error" or s1.status == "mismatch" then
				textLeft(truncateToWidth(tostring(s1.error or "error"), itemW, 10, "VAR"), itemX, noteY, 10, COL.warn, "VAR")
			elseif #self.points == 0 and not s1.visible then
				textLeft("All sets hidden - tick a box", itemX, noteY, 10, COL.muted, "VAR")
			end
		end
	end

	self._mandatoryRows = {}
	local listTop = by + 4
	local rowsAvail = math.max(0, math.floor((footerY - 14 - listTop) / 15))
	local header = "MANDATORY " .. #self.mandatory
	textLeft(header, colX, listTop, 11, COL.text, "VAR BOLD")
	local hint = #self.mandatory == 0 and "Alt+RMB add" or "Alt+RMB"
	local hw = DrawStringWidth(10, "VAR", hint)
	if DrawStringWidth(11, "VAR BOLD", header) + hw + 6 <= colW then
		textLeft(hint, colX + colW - hw, listTop + 1, 10, COL.muted, "VAR")
	end
	local maxRows = math.max(0, rowsAvail - 1)
	local shown = math.min(#self.mandatory, maxRows)
	local overflow = #self.mandatory - shown
	if overflow > 0 and maxRows >= 2 then
		shown = maxRows - 1
		overflow = #self.mandatory - shown
	end
	local rowY = listTop + 16
	for i = 1, shown do
		local id = self.mandatory[i]
		local node = self:_NodeInfo(id)
		local name = node and (node.name or node.dn) or ("#" .. tostring(id))
		local rowHover = cx >= colX and cx < colX + colW and cy >= rowY and cy < rowY + 14
		fill(colX, rowY, 13, 13, rowHover and COL.buttonHover or COL.button, 1)
		outline(colX, rowY, 13, 13, 1, COL.border)
		textCentered("x", colX + 6.5, rowY + 1, 11, COL.text, "VAR")
		textLeft(truncateToWidth(name, colW - 16, 11, "VAR"), colX + 17, rowY + 1, 11, rowHover and COL.text or COL.muted, "VAR")
		self._mandatoryRows[#self._mandatoryRows + 1] = {
			id = id, x = colX, y = rowY, w = colW, h = 14,
			rx = colX, ry = rowY, rw = 13, rh = 13,
		}
		rowY = rowY + 15
	end
	if overflow > 0 then
		textLeft(truncateToWidth("+" .. tostring(overflow) .. " more", colW, 10, "VAR"), colX, rowY, 10, COL.muted, "VAR")
	end

	if #self.points == 0 and hasSets then
		local anyVisible = false
		for _, s in ipairs(self.series) do if s.visible then anyVisible = true break end end
		local hintText
		if not anyVisible then hintText = "All item sets are hidden - tick a colour box to compare them."
		else hintText = "Click an item set name to calculate its front." end
		textCentered(hintText, plot.x + plot.w / 2, plot.y + plot.h / 2 - 8, 13, COL.muted, "VAR")
	end

	-- Header: hovered item-set row / mandatory row wins over point info and caption.
	local hoverSetRow = nil
	for _, row in ipairs(self._itemSetRows) do
		if cx >= row.x and cx < row.x + row.w and cy >= row.y and cy < row.y + row.h then
			hoverSetRow = row
			break
		end
	end
	local hoverRow = nil
	for _, row in ipairs(self._mandatoryRows) do
		if cx >= row.x and cx < row.x + row.w and cy >= row.y and cy < row.y + row.h then
			hoverRow = row
			break
		end
	end
	self._hoverRow = hoverRow
	local focus = hover and hover.point or self.selected
	if hoverSetRow then
		local s = self._seriesById[tostring(hoverSetRow.id)] or self._seriesById[hoverSetRow.id]
		local info
		if s then
			local state
			if s.status == "running" or s.status == "starting" then
				state = "recalculating"
			elseif s.status == "error" or s.status == "mismatch" then
				state = s.error or "error"
			else
				state = tostring(#s.points) .. " points"
			end
			info = string.format("item set '%s' | %s | click name = optimize | click box = show/hide", s.title, state)
		else
			info = "item set #" .. tostring(hoverSetRow.id)
		end
		local iw = DrawStringWidth(11, "VAR", info)
		if x + w - 10 - iw > plot.x + 190 then
			textLeft(info, x + w - 10 - iw, y + 8, 11, COL.text, "VAR")
		end
	elseif hoverRow then
		local node = self:_NodeInfo(hoverRow.id)
		local nm = node and (node.name or node.dn) or "node"
		local info = string.format("mandatory #%d | %s | Alt+RMB to remove", hoverRow.id, nm)
		local iw = DrawStringWidth(11, "VAR", info)
		if x + w - 10 - iw > plot.x + 190 then
			textLeft(info, x + w - 10 - iw, y + 8, 11, COL.text, "VAR")
		end
	elseif focus then
		local prefix = focus.itemSetTitle and ("[" .. focus.itemSetTitle .. "] ") or ""
		local info = string.format("%sid %d | DPS %.0f | EHP %.0f | %d nodes", prefix, focus.idx, focus.F, focus.E, #focus.nodes)
		local iw = DrawStringWidth(11, "VAR", info)
		if x + w - 10 - iw > plot.x + 190 then
			textLeft(info, x + w - 10 - iw, y + 8, 11, COL.text, "VAR")
		end
	else
		local cw = DrawStringWidth(11, "VAR", caption)
		if x + w - 10 - cw > plot.x + 190 then
			textLeft(caption, x + w - 10 - cw, y + 8, 11, COL.muted, "VAR")
		end
	end
	textLeft(self.message or "", plot.x, footerY, 12, self.needsResync and COL.warn or COL.muted, "VAR")
end

return OptimizerPanel.new(...)
