-- At the auction house: a "DSH 买卖" button above Blizzard's AH window, at its right end (the row under the window
-- holds Blizzard's and Auctionator's tabs, and the player frame often sits right below it). One click:
--  1. adds the common items of the watchlist (Watchlist.lua, the same list as dsh-web/watchlist.js) to the AH
--     favorites: Blizzard's star list, which the Buy tab shows first when the AH opens. Only the missing ones are
--     added, and they are remembered (DSHChatDB.ah.added) so /dshc fav off takes back only ours; ones we added
--     earlier that the list has since dropped are taken back first;
--  2. runs Blizzard's own favorites search (AuctionHouseFrame:QueryAll), so the Buy tab lists those items with their
--     live prices, and reads the same results (C_AuctionHouse.GetBrowseResults: lowest buyout and quantity per item);
--  3. asks DSH with those live prices attached. DSH's wow_flip_market compares them with the online reference prices
--     (Forever AH) and the answer lists what is worth buying and what is worth selling.
-- Nothing is bought or listed here: the player does that. Everything happens only on the player's click (/dshc fav
-- on|off too). C_AuctionHouse is not protected (Auctionator calls the same functions); purchases need a hardware
-- event and stay in Blizzard's or Auctionator's own buttons.
local ADDON, ns = ...
local Core = ns.Core
local T = Core.T                              -- the text in the language picked in the DSH menu

local AuctionPanel = {}
ns.AuctionPanel = AuctionPanel

local QUESTION = "买卖行情（拍卖行现价）：清单里常用物品的现价我刚在拍卖行读好了，现在最值得买和最值得卖的是什么？"
local ADD_BATCH, ADD_GAP = 10, 0.1   -- favorites added per step, seconds between steps
local WAIT_RESULTS = 8               -- seconds to wait for the favorites search
AuctionPanel.QUESTION = QUESTION

local db                              -- DSHChatDB.ah
local button, events
local busy = false

local function Watch() return ns.Watchlist and ns.Watchlist.ids or {} end
local function Usable(v) return type(v) == "number" and not (issecretvalue and issecretvalue(v)) end

local function Key(id)
	local ok, key = pcall(C_AuctionHouse.MakeItemKey, id)
	return ok and type(key) == "table" and key or nil
end

local function IsFavorite(id)
	local key = Key(id)
	if not key then return false end
	local ok, yes = pcall(C_AuctionHouse.IsFavoriteItem, key)
	return ok and yes == true
end

local function FavoritesReady()
	if type(C_AuctionHouse) ~= "table" or type(C_AuctionHouse.FavoritesAreAvailable) ~= "function" then return false end
	local ok, yes = pcall(C_AuctionHouse.FavoritesAreAvailable)
	return ok and yes == true
end

local function Full()
	local ok, yes = pcall(C_AuctionHouse.HasMaxFavorites)
	return ok and yes == true
end

-- on = true: first takes back the favorites this addon added that the watchlist no longer has (a new, shorter list:
-- 0.5.11 went from 80 to 40 items; it frees room too), then adds the missing watchlist items. on = false: removes all
-- the ones this addon added. ADD_BATCH changes per step; done(added, full, removed) when finished. The player's own
-- favorites are never touched: only ids in db.added are removed.
local function SetFavorites(on, done)
	local todo = {}   -- { id, star }
	local ours = {}
	for id in pairs(db.added) do ours[#ours + 1] = id end
	table.sort(ours)
	if on then
		local watch = {}
		for _, id in ipairs(Watch()) do watch[id] = true end
		for _, id in ipairs(ours) do if not watch[id] then todo[#todo + 1] = { id, false } end end
		for _, id in ipairs(Watch()) do if not IsFavorite(id) then todo[#todo + 1] = { id, true } end end
	else
		for _, id in ipairs(ours) do todo[#todo + 1] = { id, false } end
	end
	local i, added, removed, full = 0, 0, 0, false
	local function step()
		for _ = 1, ADD_BATCH do
			i = i + 1
			local job = todo[i]
			if not job then return done(added, full, removed) end
			local id, star = job[1], job[2]
			if star and Full() then full = true return done(added, full, removed) end
			local key = Key(id)
			if key and pcall(C_AuctionHouse.SetFavoriteItem, key, star) then
				if star then added = added + 1 else removed = removed + 1 end
				db.added[id] = star or nil
			end
		end
		C_Timer.After(ADD_GAP, step)
	end
	step()
end

-- Blizzard's favorites search, then the watchlist items among its results: done({ {id, lowest, quantity}, ... }) or
-- done(nil, "closed") when the AH closed first. Partial results count after WAIT_RESULTS seconds.
local function ReadPrices(done)
	local watch = {}
	for _, id in ipairs(Watch()) do watch[id] = true end
	local finished = false
	events = events or CreateFrame("Frame")
	local function stop(...)
		if finished then return end
		finished = true
		events:UnregisterAllEvents()
		events:SetScript("OnEvent", nil)
		done(...)
	end
	local function collect()
		local out, seen = {}, {}
		local ok, results = pcall(C_AuctionHouse.GetBrowseResults)
		for _, r in ipairs(ok and type(results) == "table" and results or {}) do
			local id = type(r) == "table" and type(r.itemKey) == "table" and r.itemKey.itemID
			if id and watch[id] and not seen[id] and Usable(r.minPrice) and r.minPrice > 0 then
				seen[id] = true
				out[#out + 1] = { id, r.minPrice, Usable(r.totalQuantity) and r.totalQuantity or 0 }
			end
		end
		stop(out)
	end
	events:RegisterEvent("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
	events:RegisterEvent("AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
	events:RegisterEvent("AUCTION_HOUSE_CLOSED")
	events:SetScript("OnEvent", function(_, event)
		if event == "AUCTION_HOUSE_CLOSED" then return stop(nil, "closed") end
		local ok, full = pcall(C_AuctionHouse.HasFullBrowseResults)
		if not ok or full then return collect() end
		pcall(C_AuctionHouse.RequestMoreBrowseResults)
	end)
	-- Blizzard's own path, so the Buy tab shows the same list; the plain API call when that is not there
	local frame = _G.AuctionHouseFrame
	local ctx = _G.AuctionHouseSearchContext
	local started = type(frame) == "table" and type(frame.QueryAll) == "function" and type(ctx) == "table"
		and pcall(frame.QueryAll, frame, ctx.AllFavorites)
	if not started then pcall(C_AuctionHouse.SearchForFavorites, {}) end
	C_Timer.After(WAIT_RESULTS, function() if not finished then collect() end end)
end

local function SetBusy(v)
	busy = v
	if button then
		button:SetText(v and T("正在读价格…") or T("DSH 买卖"))
		button:SetEnabled(not v)
	end
end

function AuctionPanel.OnLanguage() SetBusy(busy) end

function AuctionPanel.Click()
	if busy then return Core.Say(T("正在读拍卖行价格，稍等。")) end
	if not (type(C_AuctionHouse) == "table" and Core.AuctionHouseShown()) then return Core.Say(T("先打开拍卖行。")) end
	if Core.AuctionHouseBusy() then return Core.Say(T("你正在拍卖行操作（购买确认框、弹窗或输入框开着），完成后再点。")) end
	if not FavoritesReady() then return Core.Say(T("拍卖行收藏暂时不可用，过几秒再点。")) end
	if #Watch() == 0 then return Core.Say(T("没有常用物品清单（Watchlist.lua 没加载：完整退出游戏再进）。")) end
	SetBusy(true)
	SetFavorites(true, function(added, full, removed)
		if removed > 0 then Core.Say(T("已撤掉 %d 个 DSH 以前加的、已不在常用物品清单里的收藏。"):format(removed)) end
		if added > 0 then Core.Say(T("已把 %d 种常用物品加进拍卖行收藏（/dshc fav off 可以撤掉）。"):format(added)) end
		if full then Core.Say(T("拍卖行收藏满了，有些常用物品没加进去：删掉几个不用的收藏再点。")) end
		local function read() ReadPrices(function(items, why)
			SetBusy(false)
			if why == "closed" then return Core.Say(T("拍卖行关了，价格没读完。")) end
			if not items or #items == 0 then return Core.Say(T("没读到收藏物品的价格（拍卖行没回结果），过一会儿再点。")) end
			Core.Say(T("读到 %d 种常用物品的现价，交给 DSH 对比……"):format(#items))
			Core:AskLive(QUESTION, { items = items, listed = #Watch() })
		end) end
		if ns.Scanner then ns.Scanner.Before(read) else read() end
	end)
end

local function MakeButton()
	local frame = _G.AuctionHouseFrame
	if button or type(frame) ~= "table" or type(frame.GetObjectType) ~= "function" then return end
	button = CreateFrame("Button", nil, frame, "UIPanelButtonTemplate")
	button:SetSize(110, 22)
	button:SetText(T("DSH 买卖"))
	-- just above the window's top-right corner (other addons put theirs above its top-left: ProfLevelHelper)
	button:SetPoint("BOTTOMRIGHT", frame, "TOPRIGHT", -30, 2)
	button:SetScript("OnClick", function()
		local ok, err = pcall(AuctionPanel.Click)
		if not ok then SetBusy(false) Core.Say(T("DSH 买卖出错：") .. tostring(err)) end
	end)
	button:SetScript("OnEnter", function(self)
		GameTooltip:SetOwner(self, "ANCHOR_TOP")
		GameTooltip_SetTitle(GameTooltip, T("DSH 买卖"))
		GameTooltip:AddLine(T("把常用物品加进拍卖行收藏，读出它们现在的价格，交给 DSH 对比网上的参考价，在聊天框列出现在值得买和值得卖的。"), 1, 1, 1, true)
		GameTooltip:AddLine(T("买和卖都由你自己点。/dshc fav off 撤掉加的收藏。"), 0.7, 0.7, 0.7, true)
		GameTooltip:Show()
	end)
	button:SetScript("OnLeave", function() GameTooltip:Hide() end)
	if ns.Scanner then ns.Scanner.MakeButton(frame, button) end
end
AuctionPanel.MakeButton = MakeButton

function AuctionPanel.Init()
	DSHChatDB.ah = DSHChatDB.ah or {}
	db = DSHChatDB.ah
	if type(db.added) ~= "table" then db.added = {} end
	local watcher = CreateFrame("Frame")
	watcher:RegisterEvent("ADDON_LOADED")
	pcall(watcher.RegisterEvent, watcher, "AUCTION_HOUSE_SHOW")
	watcher:SetScript("OnEvent", function(_, event, name)
		if event == "ADDON_LOADED" and name ~= "Blizzard_AuctionHouseUI" then return end
		-- Blizzard's AH window is load-on-demand: it may be made just after this event
		C_Timer.After(0, function() pcall(MakeButton) end)
	end)
	pcall(MakeButton)
end

-- ---- /dshc fav [on|off] ----
Core.commands.fav = function(rest)
	if not db then return end
	local arg = strtrim(rest or ""):lower()
	if arg ~= "on" and arg ~= "off" then
		local n = 0
		for _ in pairs(db.added) do n = n + 1 end
		return Core.Say(T("/dshc fav on 把 %d 种常用物品加进拍卖行收藏 · /dshc fav off 撤掉 DSH 加的 %d 个（你自己收藏的不动）。在拍卖行里用。"):format(#Watch(), n))
	end
	if not (Core.AuctionHouseShown() and FavoritesReady()) then return Core.Say(T("先打开拍卖行再用。")) end
	if busy then return Core.Say(T("正在读拍卖行价格，稍等。")) end
	SetFavorites(arg == "on", function(added, full, removed)
		Core.Say(arg == "on" and T("加进收藏 %d 种%s%s。"):format(added, full and T("（收藏满了，没加完）") or "",
				removed > 0 and T("，撤掉不在清单里的 %d 个"):format(removed) or "")
			or T("撤掉了 DSH 加的 %d 个收藏。"):format(removed))
	end)
end
