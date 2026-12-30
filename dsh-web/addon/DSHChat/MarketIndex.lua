-- The market index window ("大盘"): the price curves of the common items and of the consumables, which weekday is cheap or
-- dear, and what to make of it. Opened from the DSH menu, /dshc index, the AH watch panel, or the link under an answer.
-- The numbers and the sentences come from the DSH plugin (dsh-web/marketindex.js indexPacket, request type "index"):
-- no AI, asked when the window opens and the last answer is ten minutes old or from another day. Nothing is read from the auction house and nothing runs
-- while the window is closed; while it is open only the mouse over the curve does anything.
local ADDON, ns = ...
local Core = ns.Core
local T = Core.T                              -- the text in the language picked in the DSH menu

local MarketIndex = {}
ns.MarketIndex = MarketIndex

local FRESH = 600                           -- seconds an answer is kept (the plugin itself reads once an hour)
local DAY = 86400
local WIDTH, LEFT, PLOT_W, PLOT_H = 480, 44, 416, 150
local COLORS = { { 0.224, 0.529, 0.898 }, { 0.851, 0.349, 0.149 } }   -- told apart by colour-blind eyes too
local WEEKDAYS = { "周一", "周二", "周三", "周四", "周五", "周六", "周日" }
local STEPS = { 5, 10, 20, 25, 50, 100, 200, 500 }
local DAYS_MAX = 100

local panel, data, dataAt, dataDay, waiting, problem

local function Plain(s) return (tostring(s or ""):gsub("|", "||")) end
local function WeekdayOf(t) return (math.floor(t / DAY) + 3) % 7 + 1 end          -- 1 = Monday, UTC as the prices are
local function DateText(t) return (date("!%m/%d", t):gsub("^0", "")) end

-- the plugin's answer -> { asOf, first, house, days, groups = { { name, n, v } }, weeks = { { name, steady, x } }, notes }, or nil
-- and why not. A line that does not fit is left out.
local function Parse(text)
	local d = { days = 0, groups = {}, weeks = {}, notes = {} }
	for line in (text .. "\n"):gmatch("(.-)\r?\n") do
		local kind, rest = line:match("^(%u%d?);(.*)$")
		if kind == "E1" then return nil, rest end
		if kind == "I1" then
			local asOf, first = rest:match("^(%d+);(%d+)$")
			d.asOf, d.first = tonumber(asOf), tonumber(first)
		elseif kind == "H" then
			d.house = rest
		elseif kind == "G" and #d.groups < #COLORS then
			local name, n, list = rest:match("^([^;]+);(%d+);([%d,]+)$")
			local v, days, some = {}, 0, 0
			for x in ((list or "") .. ","):gmatch("([^,]*),") do
				days = days + 1
				local level = tonumber(x)
				if level and level > 0 and days <= DAYS_MAX then v[days], some = level / 10, some + 1 end
			end
			if name and some >= 2 then
				d.groups[#d.groups + 1] = { name = name, n = tonumber(n), v = v }
				d.days = math.max(d.days, math.min(days, DAYS_MAX))
			end
		elseif kind == "W" and #d.weeks < #COLORS then
			local name, steady, list = rest:match("^([^;]+);([01]);([%d,%-]+)$")
			local x = {}
			for v in (list or ""):gmatch("%-?%d+") do x[#x + 1] = tonumber(v) / 10 end
			if name and #x == 7 then d.weeks[#d.weeks + 1] = { name = name, steady = steady == "1", x = x } end
		elseif kind == "T" and #d.notes < 8 then
			d.notes[#d.notes + 1] = rest
		end
	end
	if not d.first or #d.groups == 0 then return nil, T("看不懂收到的回答：DSH 插件可能还是旧版，重启 dsh web 再试。") end
	return d
end
MarketIndex.Parse = Parse

-- bottom, top and step of the scale: whole steps, four to six of them
local function Scale(groups)
	local lo, hi = math.huge, -math.huge
	for _, g in ipairs(groups) do
		for _, x in pairs(g.v) do lo, hi = math.min(lo, x), math.max(hi, x) end
	end
	for _, step in ipairs(STEPS) do
		local a, b = math.floor(lo / step) * step, math.ceil(hi / step) * step
		if b == a then b = a + step end
		if (b - a) / step <= 5 then return a, b, step end
	end
	return math.floor(lo), math.ceil(hi), math.max(1, math.ceil(hi) - math.floor(lo))
end
MarketIndex.Scale = Scale

-- the lowest and the highest of seven
local function Ends(x)
	local lo, hi = 1, 1
	for i = 2, #x do
		if x[i] < x[lo] then lo = i end
		if x[i] > x[hi] then hi = i end
	end
	return lo, hi
end

local function Text(parent, font, justify)
	local fs = parent:CreateFontString(nil, "OVERLAY", font)
	fs:SetJustifyH(justify or "LEFT")
	fs:SetWordWrap(false)
	return fs
end

-- the n-th texture / line / text of a kept list; Rest hides what this drawing did not use
local function Take(pool, make)
	pool.n = (pool.n or 0) + 1
	pool[pool.n] = pool[pool.n] or make()
	pool[pool.n]:Show()
	return pool[pool.n]
end
local function Rest(pool)
	for i = (pool.n or 0) + 1, #pool do pool[i]:Hide() end
	pool.n = 0
end

local function X(i) return data.days > 1 and (i - 1) / (data.days - 1) * PLOT_W or 0 end

-- the line under the title: the index on one day (nil: the latest)
local function Legend(i)
	local f = panel
	local at = i or data.days
	f.day:SetText(i and ("%s %s"):format(DateText(data.first + (i - 1) * DAY), T(WEEKDAYS[WeekdayOf(data.first + (i - 1) * DAY)])) or T("最新"))
	for k, key in ipairs(f.keys) do
		local g = data.groups[k]
		key.box:SetShown(g ~= nil)
		key.text:SetText(g and T("%s（%d 种） %s"):format(Plain(g.name), g.n, g.v[at] and ("%.0f"):format(g.v[at]) or T("没有数据")) or "")
	end
end

local function OnMove(plot)
	local x = GetCursorPosition()
	local left, scale = plot:GetLeft(), plot:GetEffectiveScale()
	if not (data and left and scale and scale > 0) then return end
	local i = math.floor((x / scale - left) / PLOT_W * (data.days - 1) + 1.5)
	i = math.max(1, math.min(data.days, i))
	if i == plot.at then return end
	plot.at = i
	plot.cross:ClearAllPoints()
	plot.cross:SetPoint("BOTTOMLEFT", X(i), 0)
	plot.cross:Show()
	Legend(i)
end
local function OnLeave(plot)
	plot:SetScript("OnUpdate", nil)
	plot.at = nil
	plot.cross:Hide()
	if data then Legend() end
end

local function MakePanel()
	local f = CreateFrame("Frame", nil, UIParent, "BackdropTemplate")
	f:SetSize(WIDTH, 420)
	f:SetFrameStrata("DIALOG")                -- above the auction house and the watch panel
	f:SetClampedToScreen(true)
	f:EnableMouse(true)
	f:SetMovable(true)
	f:RegisterForDrag("LeftButton")
	f:SetScript("OnDragStart", f.StartMoving)
	f:SetScript("OnDragStop", function(self)
		self:StopMovingOrSizing()
		self:SetUserPlaced(false)
		local point, _, rel, x, y = self:GetPoint()
		DSHChatDB.indexPos = { point, rel, x, y }
	end)
	f:SetBackdrop({ bgFile = "Interface\\Tooltips\\UI-Tooltip-Background", edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border",
		tile = true, tileSize = 16, edgeSize = 16, insets = { left = 4, right = 4, top = 4, bottom = 4 } })
	f:SetBackdropColor(0, 0, 0, 0.92)
	local pos = DSHChatDB.indexPos
	if type(pos) == "table" and not pcall(f.SetPoint, f, pos[1], UIParent, pos[2], pos[3], pos[4]) then pos = nil end
	if type(pos) ~= "table" then f:SetPoint("CENTER", 0, 60) end

	f.title = Text(f, "GameFontNormal")
	f.title:SetPoint("TOPLEFT", 12, -10)
	f.status = Text(f, "GameFontHighlightSmall")
	f.status:SetPoint("TOPLEFT", 90, -12)
	f.status:SetWidth(WIDTH - 130)
	local close = CreateFrame("Button", nil, f, "UIPanelCloseButton")
	close:SetPoint("TOPRIGHT", 0, 0)
	close:SetScript("OnClick", function() f:Hide() end)

	f.chart = CreateFrame("Frame", nil, f)    -- everything that needs data: hidden without
	f.chart:SetPoint("TOPLEFT", 0, 0)
	f.chart:SetSize(WIDTH, 300)
	f.day = Text(f.chart, "GameFontNormalSmall")
	f.day:SetPoint("TOPLEFT", 12, -34)
	f.day:SetWidth(76)
	f.keys = {}
	for i, c in ipairs(COLORS) do
		local box = f.chart:CreateTexture(nil, "ARTWORK")
		box:SetColorTexture(c[1], c[2], c[3], 1)
		box:SetSize(10, 10)
		box:SetPoint("TOPLEFT", 92 + (i - 1) * 190, -35)
		local text = Text(f.chart, "GameFontHighlightSmall")
		text:SetPoint("LEFT", box, "RIGHT", 5, 0)
		text:SetWidth(172)
		f.keys[i] = { box = box, text = text }
	end

	local plot = CreateFrame("Frame", nil, f.chart)
	plot:SetPoint("TOPLEFT", LEFT, -56)
	plot:SetSize(PLOT_W, PLOT_H)
	plot:EnableMouse(true)
	plot:SetScript("OnEnter", function(self) if data then self:SetScript("OnUpdate", OnMove) end end)
	plot:SetScript("OnLeave", OnLeave)
	plot.cross = plot:CreateTexture(nil, "OVERLAY")
	plot.cross:SetColorTexture(1, 1, 1, 0.5)
	plot.cross:SetSize(1, PLOT_H)
	plot.cross:Hide()
	plot.bands, plot.grid, plot.scale, plot.dates, plot.lines = {}, {}, {}, {}, {}
	f.plot = plot

	f.week = {}                                 -- row 0: the weekdays; then one row per group
	for r = 0, #COLORS do
		local row = {}
		for c = 0, 7 do
			local cell = Text(f.chart, r == 0 and "GameFontNormalSmall" or "GameFontHighlightSmall", c == 0 and "LEFT" or "RIGHT")
			cell:SetPoint("TOPLEFT", c == 0 and 12 or 88 + (c - 1) * 53, -(246 + r * 16))
			cell:SetWidth(c == 0 and 90 or 50)
			row[c] = cell
		end
		f.week[r] = row
	end

	f.notes = f:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
	f.notes:SetWidth(WIDTH - 24)
	f.notes:SetJustifyH("LEFT")
	f.notes:SetWordWrap(true)
	pcall(f.notes.SetNonSpaceWrap, f.notes, true)   -- Chinese has no spaces to break at
	pcall(f.notes.SetSpacing, f.notes, 3)
	f.source = Text(f, "GameFontDisableSmall")
	f.source:SetPoint("BOTTOMLEFT", 12, 10)
	f.source:SetText("Data by Umbral Market · https://umbralmarket.com/forever")
	f:Hide()                                  -- a new frame is shown: Open(true) would close it again
	panel = f
	return f
end

local function DrawCurves(plot)
	local lo, hi, step = Scale(data.groups)
	local function Y(v) return (v - lo) / (hi - lo) * PLOT_H end
	-- a faint bar behind the weekday that is usually the cheapest
	local first
	for _, w in ipairs(data.weeks) do first = first or w.steady and w end
	if first then
		local cheap = Ends(first.x)
		for i = 1, data.days do
			if WeekdayOf(data.first + (i - 1) * DAY) == cheap then
				local band = Take(plot.bands, function()
					local t = plot:CreateTexture(nil, "BACKGROUND")
					t:SetColorTexture(0.4, 1, 0.4, 0.13)
					return t
				end)
				band:ClearAllPoints()
				band:SetPoint("BOTTOM", plot, "BOTTOMLEFT", X(i), 0)
				band:SetSize(math.max(2, PLOT_W / math.max(1, data.days - 1) * 0.7), PLOT_H)
			end
		end
	end
	for v = lo, hi, step do
		local line = Take(plot.grid, function() return plot:CreateTexture(nil, "BORDER") end)
		line:SetColorTexture(1, 1, 1, v == 100 and 0.35 or 0.12)      -- 100: the first day on the curve
		line:ClearAllPoints()
		line:SetPoint("BOTTOMLEFT", 0, Y(v))
		line:SetSize(PLOT_W, 1)
		local label = Take(plot.scale, function() return Text(plot, "GameFontDisableSmall", "RIGHT") end)
		label:ClearAllPoints()
		label:SetPoint("RIGHT", plot, "BOTTOMLEFT", -5, Y(v))
		label:SetText(("%d"):format(v))
	end
	for i = data.days, 1, -7 do
		local label = Take(plot.dates, function() return Text(plot, "GameFontDisableSmall", "CENTER") end)
		label:ClearAllPoints()
		label:SetPoint("TOP", plot, "BOTTOMLEFT", X(i), -5)
		label:SetText(DateText(data.first + (i - 1) * DAY))
	end
	for k, g in ipairs(data.groups) do
		local c, from = COLORS[k], nil
		for i = 1, data.days do
			if g.v[i] then
				if from then
					local line = Take(plot.lines, function() return plot:CreateLine(nil, "ARTWORK") end)
					line:SetColorTexture(c[1], c[2], c[3], 1)
					line:SetThickness(2)
					line:SetStartPoint("BOTTOMLEFT", plot, X(from), Y(g.v[from]))
					line:SetEndPoint("BOTTOMLEFT", plot, X(i), Y(g.v[i]))
				end
				from = i
			end
		end
	end
	for _, pool in ipairs({ plot.bands, plot.grid, plot.scale, plot.dates, plot.lines }) do Rest(pool) end
end

-- the table under the curves; today's weekday is white
local function DrawWeek(rows)
	local today = WeekdayOf(time())
	rows[0][0]:SetText(T("星期几"))
	for c = 1, 7 do rows[0][c]:SetText(c == today and ("|cffffffff%s|r"):format(T(WEEKDAYS[c])) or T(WEEKDAYS[c])) end
	for r = 1, #COLORS do
		local w = data.weeks[r]
		rows[r][0]:SetText(w and Plain(w.name) or "")
		local lo, hi
		if w and w.steady then lo, hi = Ends(w.x) end
		for c = 1, 7 do
			local colour = c == lo and "66ff66" or c == hi and "ff8060" or w and w.steady and "ffffff" or "808080"
			rows[r][c]:SetText(w and ("|cff%s%+.1f%%|r"):format(colour, w.x[c]) or "")
		end
	end
end

local function Refresh()
	local f = panel
	if not (f and f:IsShown()) then return end
	f.title:SetText(T("|cff66ccffDSH 大盘|r"))
	f.chart:SetShown(data ~= nil)
	f.notes:ClearAllPoints()
	if not data then
		f.status:SetText("")
		f.notes:SetPoint("TOPLEFT", 12, -40)
		f.notes:SetText(problem and Plain(problem) or T("正在取大盘数据，通常几秒钟…"))
		f:SetHeight(100)
		return
	end
	local hours = math.max(0, math.floor((time() - data.asOf) / 3600 + 0.5))
	f.status:SetText(T("%s · 第一天 = 100 · %s的快照%s"):format(Plain(Core.House(data.house or "")), hours < 1 and T("刚刚") or hours .. T(" 小时前"),
		waiting and T("，正在更新…") or problem and T("，没能更新") or ""))
	f.plot.at = nil                            -- the mouse may be on it: OnMove marks the day again
	Legend()
	DrawCurves(f.plot)
	DrawWeek(f.week)
	local notes = {}
	if #data.weeks > 0 then
		notes[1] = T("|cff999999上表（UTC 日期）：比前后一周的平均价，|r|cff66ff66绿|r|cff999999最便宜（曲线上的绿条），|r|cffff8060红|r|cff999999最贵，灰色没有稳定规律。|r")
	end
	for _, t in ipairs(data.notes) do notes[#notes + 1] = Plain(t) end
	f.notes:SetPoint("TOPLEFT", 12, -(#data.weeks > 0 and 302 or 246))
	f.notes:SetText(table.concat(notes, "\n"))
	local h = f.notes:GetStringHeight()
	f:SetHeight((#data.weeks > 0 and 302 or 246) + (type(h) == "number" and h > 0 and h or 110) + 34)
end

-- the names and sentences come from the plugin in the language asked for: `waiting` is that language
local function Ask()
	if waiting then return end
	problem = nil
	waiting = Core:AskIndex() and (Core.English() and "en" or "zh") or nil
	if not waiting then problem = T("问题没发出去：看聊天框里的说明。") end
end

-- the plugin's answer; nil: none came (Core gives a question up after 150 s)
function MarketIndex.OnText(text)
	local asked = waiting
	waiting = nil
	if text and asked and asked ~= (Core.English() and "en" or "zh") then       -- the language was changed meanwhile
		if panel and panel:IsShown() then Ask() end
		return Refresh()
	end
	local d, why
	if text then d, why = Parse(text) else why = T("等了 150 秒没有回答：dsh web 在运行吗？") end
	if d then data, dataAt, dataDay, problem = d, GetTime(), math.floor(time() / DAY), nil else problem = why end
	Refresh()
end

-- toggle: the same button closes the window again
function MarketIndex.Open(toggle)
	local f = panel or MakePanel()
	if toggle and f:IsShown() then return f:Hide() end
	f:Show()
	if not waiting and not (data and GetTime() - dataAt < FRESH and dataDay == math.floor(time() / DAY)) then
		Ask()
	end
	Refresh()
end

function MarketIndex.OnLanguage()
	data, problem = nil, nil
	if panel and panel:IsShown() then Ask() end
	Refresh()
end

Core.commands.index = function() MarketIndex.Open(true) end
