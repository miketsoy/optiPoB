-- Path of Building
-- Module: OptimizerBridge
-- Local loopback JSONL bridge for the external PoE2 Tree Optimizer UI.
-- Opt-in only: Build.lua loads this module exclusively in the GUI and never
-- when _G.__callbackTable__ exists (headless workers).
--
-- Safety model:
--   * The user's PassiveSpec objects are never mutated by PREVIEW_TREE.
--   * Preview is a shadow PassiveSpec that is NOT in treeTab.specList, so
--     TreeTab:Save / build:SaveDB / SyncLoadouts never see it.
--   * Commit adds ordinary PassiveSpecs and marks the build modified.
--   * snapshotId is sha1 of the saved build with derived stat output removed;
--     stale snapshots are rejected for PREVIEW_TREE and COMMIT_SPECS.

local socket = require("socket")
local dkjson = require("dkjson")
local sha1 = require("sha1")

local BRIDGE_SCHEMA = "pob-optimizer-bridge/v1"
local PROTOCOL = 1
local PREVIEW_TITLE = "Optimizer Preview (temporary)"
local PORTS = { 49090, 49091, 49092, 49093 }
local ATTR_NAMES = { [1] = "Strength", [2] = "Dexterity", [3] = "Intelligence" }
local MAX_CLIENTS = 16
local CLIENT_TIMEOUT = 30

local OptimizerBridge = {}
OptimizerBridge.__index = OptimizerBridge

local function trimHashOf(xml)
	-- PlayerStat and FullDPSSkill are derived output written by Build:Save.
	-- They change on every recalculation (including previews), so they must
	-- not take part in the input fingerprint.
	xml = xml:gsub("<PlayerStat [^>]-/>", "")
	xml = xml:gsub("<FullDPSSkill [^>]-/>", "")
	-- The selected item set is a view choice: switching it must not invalidate
	-- the snapshot (points from another item set intentionally switch it).
	-- The full <ItemSet> blocks stay in the hash, so item edits still stale it.
	xml = xml:gsub('(<Items[^>]*)%sactiveItemSet="[^"]*"', '%1')
	return xml
end

local function scriptRoot()
	if type(GetScriptPath) == "function" then
		local ok, p = pcall(GetScriptPath)
		if ok and type(p) == "string" then return p:gsub("\\", "/"):gsub("/+$", "") end
	end
	return ""
end

local function isNonEmpty(t)
	return type(t) == "table" and next(t) ~= nil
end

function OptimizerBridge.new(build)
	local self = setmetatable({}, OptimizerBridge)
	self.build = build
	self.clients = {}
	self.server = nil
	self.port = nil
	self.discoveryPath = nil
	self.previewSpec = nil
	self.previewStateKey = nil
	self.previewItemSetId = nil
	self.baseline = nil
	self.panel = nil
	self.previewItemSetId = nil
	self.lastError = nil
	self.stats = { accepted = 0, commands = 0 }
	self:_startServer()
	return self
end

function OptimizerBridge:_startServer()
	local lastErr
	-- Let the OS pick a free loopback port (port 0). Fixed ports plus
	-- SO_REUSEADDR allowed two PoB windows to bind the same port on Windows,
	-- so the optimizer could talk to the wrong instance. The real port is
	-- published in the per-instance discovery file.
	local server, err = socket.tcp4()
	if server then
		local ok
		ok, err = server:bind("127.0.0.1", 0)
		if ok then
			local _, boundPort = server:getsockname()
			self.port = boundPort
			ok, err = server:listen(8)
		end
		if ok then
			server:settimeout(0)
			self.server = server
		end
	end
	lastErr = tostring(err)
	if not self.server then
		if server then server:close() end
		ConPrintf("OptimizerBridge: cannot listen on 127.0.0.1 (" .. tostring(lastErr) .. ")")
		return
	end
	math.randomseed(os.time() + math.floor(os.clock() * 1000003))
	local token = sha1(tostring(os.time()) .. tostring(os.clock()) .. tostring(math.random()) .. tostring(self))
	self.token = token
	local nonce = token:sub(1, 12)
	-- %LOCALAPPDATA% is shared by the GUI process and the external optimizer UI.
	-- (TEMP may be redirected inside sandboxes and must not be used for discovery.)
	local base = os.getenv("LOCALAPPDATA") or os.getenv("TEMP") or os.getenv("TMP") or "."
	local candidates = { base:gsub("\\", "/") .. "/PoE2TreeOptimizer" }
	if type(GetScriptPath) == "function" then candidates[#candidates + 1] = GetScriptPath():gsub("\\", "/") .. "/optimizer_bridge_discovery" end
	local f = nil
	for _, discDir in ipairs(candidates) do
		if type(MakeDir) == "function" then pcall(MakeDir, discDir) else pcall(os.execute, 'mkdir "' .. discDir .. '" 2>nul') end
		self.discoveryPath = discDir .. "/pob_optimizer_bridge_" .. tostring(self.port) .. "_" .. nonce .. ".json"
		f = io.open(self.discoveryPath, "w")
		if f then break end
	end
	if f then
		f:write(dkjson.encode({
			schema = BRIDGE_SCHEMA,
			protocol = PROTOCOL,
			port = self.port,
			token = token,
			buildName = self.build.buildName,
			startedAt = os.time(),
		}))
		f:close()
	else
		ConPrintf("OptimizerBridge: cannot write discovery file " .. tostring(self.discoveryPath))
	end
	ConPrintf("OptimizerBridge: listening on 127.0.0.1:%d", self.port)
end

function OptimizerBridge:Shutdown()
	for _, c in ipairs(self.clients) do pcall(function() c.sock:close() end) end
	self.clients = {}
	if self.server then self.server:close() end
	self.server = nil
	if self.discoveryPath then os.remove(self.discoveryPath) end
	self.discoveryPath = nil
	self.previewSpec = nil
	self.baseline = nil
	if self.panel then
		self.panel.shown = false
		self.panel = nil
	end
end

function OptimizerBridge:_send(c, response, id)
	response.id = id
	local ok, text = pcall(dkjson.encode, response)
	if not ok then text = dkjson.encode({ id = id, ok = false, error = "ENCODE_FAILED", message = tostring(response) }) end
	c.outbuf = text .. "\n"
end

function OptimizerBridge:_dispatch(c, msg, id)
	local cmd = msg.cmd
	local response
	if cmd == "PING" then
		response = { ok = true, schema = BRIDGE_SCHEMA, protocol = PROTOCOL }
	elseif cmd == "STATUS" then
		response = self:Status()
	elseif cmd == "GET_BUILD" then
		response = self:GetBuild()
	elseif cmd == "PREVIEW_TREE" then
		response = self:PreviewTree(msg)
	elseif cmd == "RESTORE_BASELINE" then
		response = self:RestoreBaseline()
	elseif cmd == "COMMIT_SPECS" then
		response = self:CommitSpecs(msg)
	elseif cmd == "START_OPTIMIZER" then
		response = self:StartOptimizer(msg.itemSetId)
	else
		response = { ok = false, error = "UNKNOWN_COMMAND", message = "Unknown command: " .. tostring(cmd) }
	end
	self.stats.commands = self.stats.commands + 1
	self:_send(c, response, id)
end

function OptimizerBridge:_handleLine(c, line)
	if line == "" then return end
	local msg, err = dkjson.decode(line, 1, dkjson.null)
	if msg == nil or type(msg) ~= "table" then
		self:_send(c, { ok = false, error = "BAD_JSON", message = tostring(err) }, nil)
		return
	end
	local id = msg.id
	if msg.token ~= self.token then
		self:_send(c, { ok = false, error = "UNAUTHORIZED", message = "Missing or invalid token" }, id)
		return
	end
	local ok, err2 = pcall(function() self:_dispatch(c, msg, id) end)
	if not ok then
		self.lastError = tostring(err2)
		self:_send(c, { ok = false, error = "INTERNAL", message = tostring(err2) }, id)
	end
end

function OptimizerBridge:OnFrame()
	if not self.server then return end
	local now = os.time()
	-- Accept new connections (bounded per frame).
	for _ = 1, 8 do
		local client = self.server:accept()
		if not client then break end
		if #self.clients >= MAX_CLIENTS then client:close() else
			client:settimeout(0)
			self.clients[#self.clients + 1] = { sock = client, inbuf = "", outbuf = nil, since = now }
			self.stats.accepted = self.stats.accepted + 1
		end
	end
	if #self.clients == 0 then return end
	local processed = 0
	for i = #self.clients, 1, -1 do
		local c = self.clients[i]
		local keep = true
		if not c.outbuf then
			if processed >= 8 then
				-- Leave the rest queued in the socket for the next frame.
			else
				local line, err, partial = c.sock:receive("*l")
				if line then
					c.inbuf = c.inbuf .. line
					local msgline = c.inbuf
					c.inbuf = ""
					processed = processed + 1
					self:_handleLine(c, msgline)
				else
					if partial and #partial > 0 then c.inbuf = c.inbuf .. partial end
					if err == "closed" then
						-- Client disconnected without a full line: nothing to answer.
						keep = false
					elseif err ~= "timeout" then
						keep = false
					end
				end
			end
		end
		if keep and c.outbuf then
			local sent, err = c.sock:send(c.outbuf)
			if sent then
				c.outbuf = c.outbuf:sub(sent + 1)
				if c.outbuf == "" then
					keep = false -- one request per connection; response fully written
				end
			elseif err ~= "timeout" then
				keep = false
			end
		end
		if keep and now - c.since > CLIENT_TIMEOUT then keep = false end
		if not keep then
			pcall(function() c.sock:close() end)
			table.remove(self.clients, i)
		end
	end
end

-- --------------------------------------------------------------- state helpers

function OptimizerBridge:_normalized()
	local ok, xml = pcall(self.build.SaveDB, self.build, "optimizer-live")
	if not ok then return nil, "SAVE_FAILED: " .. tostring(xml) end
	if type(xml) ~= "string" then return nil, "SAVE_FAILED: SaveDB returned no XML" end
	return trimHashOf(xml), xml
end

function OptimizerBridge:_fingerprint()
	local normalized = self:_normalized()
	if not normalized then return nil end
	return sha1(normalized)
end

function OptimizerBridge:_syncState()
	local tab = self.build.treeTab
	if not tab then
		self.previewSpec = nil
		self.previewStateKey = nil
		self.previewItemSetId = nil
		self.baseline = nil
		return
	end
	if self.previewSpec and self.build.spec ~= self.previewSpec then
		self.previewSpec = nil
		self.previewStateKey = nil
		self.previewItemSetId = nil
	end
	if self.baseline then
		local b = self.baseline
		if tab.specList[b.specIndex] ~= b.spec then self.baseline = nil end
		if not self.previewSpec and self.build.spec ~= b.spec then self.baseline = nil end
	end
end

function OptimizerBridge:ItemSets()
	local itemsTab = self.build.itemsTab
	local out = {}
	if not itemsTab then return out end
	for _, id in ipairs(itemsTab.itemSetOrderList or {}) do
		local set = itemsTab.itemSets[id]
		if set then
			out[#out + 1] = {
				id = id,
				title = set.title or "Default",
				active = id == itemsTab.activeItemSetId,
			}
		end
	end
	return out
end

function OptimizerBridge:Status()
	self:_syncState()
	local build = self.build
	local tab = build.treeTab
	local spec = build.spec
	local output = build.calcsTab and build.calcsTab.mainOutput or {}
	local st = {
		ok = true,
		schema = BRIDGE_SCHEMA,
		protocol = PROTOCOL,
		buildName = build.buildName,
		characterLevel = build.characterLevel,
		outputRevision = build.outputRevision,
		activeSpecIndex = tab and tab.activeSpec or nil,
		activeSpecTitle = spec and spec.title or nil,
		baselineSpecIndex = self.baseline and self.baseline.specIndex or nil,
		baselineSnapshotId = self.baseline and self.baseline.snapshotId or nil,
		previewActive = self.previewSpec ~= nil,
		previewTitle = self.previewSpec and self.previewSpec.title or nil,
		className = spec and spec.curClassName or nil,
		ascendancyName = spec and spec.curAscendClassName or nil,
		fullDPS = tonumber(output.FullDPS),
		totalEHP = tonumber(output.TotalEHP),
		modified = build.modFlag == true,
		unsaved = build.unsaved == true,
		activeItemSetId = build.itemsTab and build.itemsTab.activeItemSetId or nil,
		activeItemSetTitle = build.itemsTab and build.itemsTab.activeItemSet and build.itemsTab.activeItemSet.title or nil,
		itemSets = self:ItemSets(),
	}
	if self.previewSpec then
		st.previewStateKey = self.previewStateKey
		st.previewItemSetId = self.previewItemSetId
		st.previewTitle = self.previewSpec.title
	end
	return st
end

function OptimizerBridge:GetBuild()
	self:_syncState()
	local normalized, xml = self:_normalized()
	if not normalized then return { ok = false, error = "SAVE_FAILED", message = xml } end
	if self.previewSpec then
		-- During a preview the saved XML is the untouched baseline specList.
		if not self.baseline then return { ok = false, error = "NO_BASELINE", message = "Preview is active without a baseline" } end
	else
		local tab = self.build.treeTab
		self.baseline = {
			specIndex = tab.activeSpec,
			spec = tab.specList[tab.activeSpec],
			snapshotId = sha1(normalized),
		}
	end
	local st = self:Status()
	st.xml = xml
	st.snapshotId = self.baseline.snapshotId
	st.derivedFromPreview = false
	return st
end

function OptimizerBridge:_checkFeatures(baselineSpec)
	if isNonEmpty(baselineSpec.masterySelections) then
		return "UNSUPPORTED_MASTERY: baseline tree has mastery selections"
	end
	for _, node in pairs(baselineSpec.allocNodes) do
		if node.allocMode and node.allocMode ~= 0 then
			return "UNSUPPORTED_WEAPON_SETS: baseline tree has weapon-set passives"
		end
	end
	for _, override in pairs(baselineSpec.hashOverrides or {}) do
		if override.variantEffectId then
			return "UNSUPPORTED_VARIANTS: baseline tree has variant overrides"
		end
	end
	return nil
end

function OptimizerBridge:_applyTree(target, baselineSpec, payload)
	local nodes = {}
	if type(payload.nodes) ~= "table" or #payload.nodes == 0 then
		return nil, "BAD_NODES: payload.nodes must be a non-empty array"
	end
	for i, raw in ipairs(payload.nodes) do
		local id = tonumber(raw)
		if not id or id ~= math.floor(id) then return nil, "BAD_NODES: non-integer node id" end
		nodes[i] = id
		if not baselineSpec.tree.nodes[id] then return nil, "UNKNOWN_NODE: " .. tostring(id) end
	end
	if isNonEmpty(payload.masteryEffects) then return nil, "UNSUPPORTED_MASTERY: masteryEffects are not accepted" end
	if isNonEmpty(payload.variantOverrides) then return nil, "UNSUPPORTED_VARIANTS: variantOverrides are not accepted" end
	if isNonEmpty(payload.weaponSets) then return nil, "UNSUPPORTED_WEAPON_SETS: weaponSets are not accepted" end
	local choices = {}
	if payload.choices ~= nil and type(payload.choices) ~= "table" then return nil, "BAD_CHOICES: payload.choices must be an array" end
	for i, pair in ipairs(payload.choices or {}) do
		local nodeId, idx = tonumber(pair[1]), tonumber(pair[2])
		if not nodeId or not idx or not ATTR_NAMES[idx] then return nil, "BAD_CHOICES: entry " .. tostring(i) end
		choices[#choices + 1] = { nodeId, ATTR_NAMES[idx] }
	end
	local ok, err = pcall(function()
		target.hashOverrides = {}
		target:ImportFromNodeList(nil, baselineSpec.curClassId, baselineSpec.curAscendClassId, baselineSpec.curSecondaryAscendClassId, nodes, {}, {}, {}, baselineSpec.treeVersion)
		for _, ch in ipairs(choices) do
			local attrIndex = target:GetAttributeIndexForNodeId(ch[1], ch[2])
			if attrIndex == 0 then
				error("UNKNOWN_ATTRIBUTE_NODE: " .. tostring(ch[1]))
			end
			target:SwitchAttributeNode(ch[1], attrIndex)
		end
		target:BuildAllDependsAndPaths()
	end)
	if not ok then return nil, "APPLY_FAILED: " .. tostring(err) end
	return { pointsUsed = #nodes, choicesUsed = #choices }
end

function OptimizerBridge:PreviewTree(msg)
	self:_syncState()
	local build = self.build
	local tab = build.treeTab
	if not tab then return { ok = false, error = "NO_TREE_TAB" } end
	local normalized = self:_normalized()
	if not normalized then return { ok = false, error = "SAVE_FAILED" } end
	if not self.baseline then
		-- first contact: remember the current tree as baseline
		if self.previewSpec then return { ok = false, error = "NO_BASELINE" } end
		self.baseline = { specIndex = tab.activeSpec, spec = tab.specList[tab.activeSpec], snapshotId = sha1(normalized) }
	end
	local current = sha1(normalized)
	if current ~= self.baseline.snapshotId then
		return { ok = false, error = "STALE_SNAPSHOT", message = "Build inputs changed in PoB since GET_BUILD; re-sync the optimizer", snapshotId = self.baseline.snapshotId, currentSnapshotId = current }
	end
	if msg.snapshotId and msg.snapshotId ~= "" and msg.snapshotId ~= self.baseline.snapshotId then
		return { ok = false, error = "STALE_SNAPSHOT", message = "snapshotId does not match the live baseline", snapshotId = self.baseline.snapshotId }
	end
	local itemSetId = tonumber(msg.itemSetId)
	if itemSetId and (not self.build.itemsTab or not self.build.itemsTab.itemSets[itemSetId]) then
		return { ok = false, error = "BAD_ITEM_SET", message = "Unknown item set: " .. tostring(msg.itemSetId) }
	end
	local baselineSpec = self.baseline.spec
	local unsupported = self:_checkFeatures(baselineSpec)
	if unsupported then return { ok = false, error = "UNSUPPORTED", message = unsupported } end
	if itemSetId and self.build.itemsTab.activeItemSetId ~= itemSetId then
		-- A point belongs to the item set it was calculated for; selecting it
		-- must make PoB's numbers correspond to that set.  The fingerprint
		-- ignores the active-set selector, so this is not considered a stale edit.
		self.build.itemsTab:SetActiveItemSet(itemSetId)
	end
	local spec = new("PassiveSpec"):PassiveSpec(build, baselineSpec.treeVersion)
	spec.title = tostring(msg.title or PREVIEW_TITLE)
	spec.jewels = copyTable(baselineSpec.jewels)
	local okRestore, restoreErr = pcall(function()
		spec:RestoreUndoState(baselineSpec:CreateUndoState())
	end)
	if not okRestore then return { ok = false, error = "APPLY_FAILED", message = tostring(restoreErr) } end
	local applied, err = self:_applyTree(spec, baselineSpec, msg)
	if not applied then return { ok = false, error = "APPLY_FAILED", message = err } end
	spec.optimizerPreview = true
	self.previewSpec = spec
	self.previewStateKey = msg.stateKey
	self.previewItemSetId = itemSetId or (self.build.itemsTab and self.build.itemsTab.activeItemSetId)
	build.spec = spec
	build.buildFlag = true
	local st = self:Status()
	st.ok = true
	st.pointsUsed = applied.pointsUsed
	st.activeSpecIndex = tab.activeSpec
	st.previewActive = true
	return st
end

function OptimizerBridge:RestoreBaseline()
	self:_syncState()
	local build = self.build
	local tab = build.treeTab
	if self.previewSpec then
		local baseline = self.baseline
		self.previewSpec = nil
		self.previewStateKey = nil
		self.previewItemSetId = nil
		if baseline then
			build.spec = baseline.spec
		else
			build.spec = tab.specList[tab.activeSpec]
		end
		build.buildFlag = true
	end
	local st = self:Status()
	st.ok = true
	st.restored = self.baseline ~= nil
	return st
end

function OptimizerBridge:ResetBaseline()
	-- Restore the original tree (if a preview is active), then take a fresh
	-- snapshot of the current build as the new baseline.
	self:RestoreBaseline()
	self.baseline = nil
	return self:GetBuild()
end

function OptimizerBridge:_ensurePanel()
	local tab = self.build.treeTab
	if not tab or not tab.controls then return nil end
	if self.panel then return self.panel end
	local ok, panel = pcall(LoadModule, "Modules/OptimizerPanel", self.build, self)
	if not ok then
		self.lastError = tostring(panel)
		ConPrintf("OptimizerPanel error: %s", tostring(panel))
		return nil
	end
	self.panel = panel
	tab.controls.optimizerPanel = panel
	return panel
end

function OptimizerBridge:TogglePanel()
	local panel = self:_ensurePanel()
	if not panel then return end
	if panel.shown then panel:Close() else panel:Open() end
end

function OptimizerBridge:CommitSpecs(msg)
	self:_syncState()
	local build = self.build
	local tab = build.treeTab
	if not tab then return { ok = false, error = "NO_TREE_TAB" } end
	local normalized = self:_normalized()
	if not normalized then return { ok = false, error = "SAVE_FAILED" } end
	if not self.baseline then
		if self.previewSpec then return { ok = false, error = "NO_BASELINE" } end
		self.baseline = { specIndex = tab.activeSpec, spec = tab.specList[tab.activeSpec], snapshotId = sha1(normalized) }
	end
	local current = sha1(normalized)
	if current ~= self.baseline.snapshotId then
		return { ok = false, error = "STALE_SNAPSHOT", message = "Build inputs changed in PoB since GET_BUILD; commit refused", snapshotId = self.baseline.snapshotId }
	end
	if msg.snapshotId and msg.snapshotId ~= "" and msg.snapshotId ~= self.baseline.snapshotId then
		return { ok = false, error = "STALE_SNAPSHOT", message = "snapshotId does not match the live baseline" }
	end
	local baselineSpec = self.baseline.spec
	local unsupported = self:_checkFeatures(baselineSpec)
	if unsupported then return { ok = false, error = "UNSUPPORTED", message = unsupported } end
	local commitItemSetId = tonumber(msg.itemSetId)
	if commitItemSetId and (not self.build.itemsTab or not self.build.itemsTab.itemSets[commitItemSetId]) then
		return { ok = false, error = "BAD_ITEM_SET", message = "Unknown item set: " .. tostring(msg.itemSetId) }
	end
	if commitItemSetId and self.build.itemsTab.activeItemSetId ~= commitItemSetId then
		self.build.itemsTab:SetActiveItemSet(commitItemSetId)
	end
	local specs = msg.specs
	if type(specs) ~= "table" or #specs == 0 then return { ok = false, error = "BAD_REQUEST", message = "specs must be a non-empty array" } end
	local selectIndex = tonumber(msg.selectIndex) or #specs
	if selectIndex < 1 or selectIndex > #specs then selectIndex = #specs end
	-- Build and validate every new spec before touching specList.
	local newSpecs = {}
	for i, payload in ipairs(specs) do
		if type(payload) ~= "table" then return { ok = false, error = "BAD_REQUEST", message = "specs[" .. i .. "] must be an object" } end
		local spec = new("PassiveSpec"):PassiveSpec(build, baselineSpec.treeVersion)
		spec.title = tostring(payload.title or ("Optimizer " .. i))
		spec.jewels = copyTable(baselineSpec.jewels)
		local okRestore, restoreErr = pcall(function()
			spec:RestoreUndoState(baselineSpec:CreateUndoState())
		end)
		if not okRestore then return { ok = false, error = "APPLY_FAILED", message = tostring(restoreErr) } end
		local applied, err = self:_applyTree(spec, baselineSpec, payload)
		if not applied then return { ok = false, error = "APPLY_FAILED", message = "specs[" .. i .. "]: " .. tostring(err) } end
		newSpecs[i] = spec
	end
	-- Commit: wipe preview pointer first, then append ordinary specs and select one.
	self.previewSpec = nil
	self.previewStateKey = nil
	self.previewItemSetId = nil
	local firstIndex = #tab.specList + 1
	for _, spec in ipairs(newSpecs) do table.insert(tab.specList, spec) end
	local targetIndex = firstIndex + selectIndex - 1
	if tab.specList[targetIndex] ~= newSpecs[selectIndex] then return { ok = false, error = "INTERNAL", message = "spec list changed during commit" } end
	tab:SetActiveSpec(targetIndex)
	local active = build.spec
	if active.AddUndoState then pcall(function() active:AddUndoState() end) end
	build.modFlag = true
	build.buildFlag = true
	self.baseline = nil
	local st = self:Status()
	st.ok = true
	st.committedSpecIndexes = {}
	for i = 1, #newSpecs do st.committedSpecIndexes[i] = firstIndex + i - 1 end
	st.activeSpecIndex = targetIndex
	st.specCount = #tab.specList
	return st
end

-- Start a background recalculation for one item set.  PoB only writes a
-- self-contained request (snapshot XML + constraints path) and launches the
-- Python worker; it does not wait and never blocks its render loop.
function OptimizerBridge:_LaunchOptimizerRequest(requestPath)
	if type(self.optimizerLauncher) == "function" then
		local ok, launched, err = pcall(self.optimizerLauncher, requestPath)
		if not ok then return false, launched end
		return launched ~= false, err
	end
	local root = (type(self.pobRoot) == "string" and self.pobRoot ~= "") and self.pobRoot or scriptRoot()
	if root == "" then return false, "GetScriptPath() returned no PoB folder" end
	local rootWin = root:gsub("/", "\\")
	local vbs = rootWin .. "\\optimizer_ui\\run_optimizer.vbs"
	local vf = io.open(vbs, "r")
	if not vf then return false, "optimizer_ui/run_optimizer.vbs not found" end
		vf:close()
	local cmd = string.format('wscript.exe //B //Nologo "%s" "%s"', vbs, requestPath:gsub("/", "\\"))
	ConPrintf("OptimizerBridge: starting optimizer for an item set")
	local ok, err = pcall(function()
		local p = io.popen(cmd, "r")
		if p then p:close() end
	end)
	if not ok then return false, tostring(err) end
	return true
end

function OptimizerBridge:StartOptimizer(itemSetId)
	self:_syncState()
	local build = self.build
	local tab = build.treeTab
	local itemsTab = build.itemsTab
	if not tab or not itemsTab then return { ok = false, error = "NO_TABS" } end
	itemSetId = tonumber(itemSetId)
	if not itemSetId or not itemsTab.itemSets[itemSetId] then
		return { ok = false, error = "BAD_ITEM_SET", message = "Unknown item set: " .. tostring(itemSetId) }
	end
	local root = (type(self.pobRoot) == "string" and self.pobRoot ~= "") and self.pobRoot or scriptRoot()
	if root == "" then return { ok = false, error = "NO_ROOT" } end
	-- Optimizing always starts from the unmodified snapshot, not from a preview.
	if self.previewSpec then self:RestoreBaseline() end
	if itemsTab.activeItemSetId ~= itemSetId then
		itemsTab:SetActiveItemSet(itemSetId)
	end
	local normalized, xml = self:_normalized()
	if not normalized then return { ok = false, error = "SAVE_FAILED", message = xml } end
	self.baseline = {
		specIndex = tab.activeSpec,
		spec = tab.specList[tab.activeSpec],
		snapshotId = sha1(normalized),
	}
	local runsRoot = self.runsRoot or (root .. "/_pob_headless/opt2/out/item_sets")
	local runDir = runsRoot .. "/set_" .. tostring(itemSetId)
	local runDirWin = runDir:gsub("/", "\\")
	os.execute('mkdir "' .. runDirWin .. '" 2>nul')
	local constraintsPath = root .. "/_pob_headless/opt2/out/optimizer_constraints.json"
	if self.panel and self.panel._ConstraintsPath then
		local okp, p = pcall(self.panel._ConstraintsPath, self.panel)
		if okp and type(p) == "string" and p ~= "" then constraintsPath = p end
	end
	local set = itemsTab.itemSets[itemSetId]
	local title = set and set.title or "Default"
	local request = {
		schema = "optimizer-run-request/v1",
		buildName = build.buildName or "",
		itemSetId = itemSetId,
		itemSetTitle = title,
		snapshotId = self.baseline.snapshotId,
		xml = xml,
		constraintsPath = constraintsPath,
		runDir = runDir,
		workers = 12,
		timeLimitSec = 20,
		effort = "quick",
	}
	local okEnc, text = pcall(dkjson.encode, request)
	if not okEnc or type(text) ~= "string" then
		return { ok = false, error = "ENCODE_FAILED", message = tostring(text) }
	end
	local requestPath = runDir .. "/request.json"
	local f, ferr = io.open(requestPath, "wb")
	if not f then return { ok = false, error = "WRITE_FAILED", message = tostring(ferr) } end
	f:write(text)
	f:close()
	-- Mark the request as queued immediately so the panel can show feedback
	-- before Python has started (worker startup takes a few seconds).
	local sf = io.open(runDir .. "/run_state.json", "wb")
	if sf then
		sf:write(dkjson.encode({
			schema = "optimizer-run-state/v1", status = "starting", phase = "queued",
			itemSetId = itemSetId, itemSetTitle = title, queuedAt = os.time(),
		}))
		sf:close()
	end
	local launched, lerr = self:_LaunchOptimizerRequest(requestPath)
	if not launched then
		return { ok = false, error = "LAUNCH_FAILED", message = tostring(lerr or "cannot start optimizer runner") }
	end
	local st = self:Status()
	st.ok = true
	st.started = true
	st.itemSetId = itemSetId
	st.requestPath = requestPath
	st.runDir = runDir
	return st
end

function OptimizerBridge:LaunchOrFocusUI()
	-- optimizer_ui lives beside Modules/ in the PoB install folder; main.userPath is
	-- the Documents folder and must not be used for locating the UI.
	local candidates = {}
	local envRoot = os.getenv("POB_OPTIMIZER_UI_DIR")
	if envRoot and envRoot ~= "" then table.insert(candidates, envRoot) end
	if type(GetScriptPath) == "function" then
		table.insert(candidates, GetScriptPath():gsub("\\", "/"):gsub("/$", "") .. "/optimizer_ui")
	end
	if main and main.userPath then
		table.insert(candidates, main.userPath:gsub("\\", "/"):gsub("/$", "") .. "/optimizer_ui")
	end
	local root, launcher
	for _, dir in ipairs(candidates) do
		local f = io.open(dir .. "/launch.cmd", "r")
		if f then f:close(); root = dir; launcher = dir .. "/launch.cmd"; break end
	end
	if not root then
		local msg = "optimizer_ui/launch.cmd not found. Expected it in the PoB folder: " .. tostring(candidates[2] or candidates[1])
		ConPrintf("OptimizerBridge: %s", msg)
		if main and main.OpenMessagePopup then main:OpenMessagePopup("Optimizer UI", msg) end
		return
	end
	-- PoB serves the bridge from Build:OnFrame, and SimpleGraphic stops calling
	-- OnFrame while PoB's window is inactive. launch.vbs starts pythonw with
	-- --keep-pob-focused: no console window, no activation, so PoB stays active
	-- and keeps rendering while the optimizer window is in use.
	local rootWin = root:gsub("/", "\\")
	local vbs = rootWin .. "\\launch.vbs"
	local cmd
	local vbsFile = io.open(vbs, "r")
	if vbsFile then
		vbsFile:close()
		-- No leading quote: cmd /c strips outer quotes and parentheses in the path break it.
		cmd = string.format('wscript.exe //B //Nologo "%s"', vbs)
	else
		-- fallback: ordinary console launch (PoB may stop rendering while it is focused)
		cmd = string.format('start "Optimizer UI" /B /D "%s" cmd /c "%s" --keep-pob-focused >nul 2>&1', rootWin, launcher:gsub("/", "\\"))
	end
	ConPrintf("OptimizerBridge: launching %s", cmd)
	-- io.popen starts the launcher asynchronously and returns immediately;
	-- os.execute would make PoB wait for the UI to exit.
	local ok, err = pcall(function()
		local p = io.popen(cmd, "r")
		if p then p:close() end
	end)
	if not ok then ConPrintf("OptimizerBridge: cannot start optimizer UI: %s", tostring(err)) end
end

return OptimizerBridge.new(...)
