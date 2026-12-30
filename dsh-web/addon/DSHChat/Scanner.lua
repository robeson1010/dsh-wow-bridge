-- The AH watch: a "DSH 盯盘" button next to "DSH 买卖". One click starts it, another click (or closing the panel or the
-- auction house) stops it; it never starts on its own. While it runs, every 15 seconds or so:
--  1. one batch search (C_AuctionHouse.SearchForItemKeys) reads the lowest price and quantity of the watchlist items and
--     of the ones the player added (/dshc scan add);
--  2. each price is compared here, in Lua, with the most to pay for that item. Those lines come from the DSH plugin
--     (dsh-web/umbral.js, request type "watch"): asked once an hour, answered without any AI;
--  3. for the few items at or under their line the price tiers are read (one SendSearchQuery each) to count how many
--     units are really cheap; a find worth it goes to the chat with a sound, once. Such a find is read again every few
--     seconds (Oldest), so that its button goes when the lot is gone.
-- The batch search leaves out items whose data the client has not loaded yet (seen 2026-12-29: 28 of 40, all twelve
-- missing ones new on the list). So their data is loaded before the first round, and what a round still leaves out is
-- searched one by one (SOLOS a round).
-- The watch itself only reads. The one thing it can buy is a find, and only on the player's click on that row's
-- [买 N 个] button (Buy): the server is asked for the total of those N units, and only a total no higher than the one
-- the button stood for is paid at once. A dearer one (still under the most to pay) or a lot over ONE_CLICK needs a
-- second click; over the most to pay, or when the lot would bring no more than MIN_PROFIT, it is dropped. Nothing is
-- posted or favorited; a click on a row opens Blizzard's own buy page, on the sell page (卖) it puts the item from the
-- bags into Blizzard's sell page (Sell).
-- It gives way to the player: no search while something is being bought, posted or typed, or within QUIET seconds of
-- a search of the player's (or of another addon's), or while a buy page is open. A batch search shares its result list
-- with the Buy tab, so the Buy tab is kept from redrawing during ours (Mute).
local ADDON, ns = ...
local Core = ns.Core
local T = Core.T                              -- the text in the language picked in the DSH menu

local Scanner = {}
ns.Scanner = Scanner

local GAP_MIN, GAP_MAX = 12, 18              -- seconds between two rounds
local QUIET, QUIET_CHECK = 45, 3             -- after a search of the player's: no batch search; not even one item's listings
local LIVE, LIVE_LATER, LIVE_FAST, LIVE_GAP = 5, 15, 60, 2     -- a lot with a button is read again every 5 s, after a minute
                                             -- every 15 s; 2 s between two such readings, so the rounds go on
local LATE = 12                              -- a search given up may still be answered this long
local ANSWER = 8                             -- seconds to wait for one search
local FAILS = 3                              -- searches without an answer in a row: stop
local LINES_EVERY, LINES_RETRY = 3600, 600   -- ask for new lines after an hour; after a failure sooner
local LINES_OLD = 3 * 3600                   -- older ones are not used
local LINES_WAIT = 155                       -- Core gives a question up after 150 s
local CHECKS, RECHECK, UNREAD = 3, 120, 30   -- tier readings a round; an unchanged find is read again after 2 minutes, one
                                             -- whose reading got no answer after 30 s
local LOAD_WAIT = 5                          -- seconds to wait for the items' data before the first round
local SOLOS, SOLO_EVERY, SOLO_KEEP = 5, 120, 300   -- items the batch left out: searches a round; each again after; shown for
local MIN_PROFIT = 10000                     -- copper, the whole lot: only a find that brings more is offered and announced
local EXTRA_MAX = 20                         -- the player's own items (umbral.js takes as many)
local BATCH = 40                             -- items one search asks for (that many are known to work in this client)
local ROWS = 12
local SELL_OK = 0.15                         -- worth selling: this far above the usual price (foreverah.js)
local ONE_CLICK = 1000000                    -- copper (100 gold, the user's choice): a dearer lot needs a second click
local SETTLE = 0.7                           -- seconds a row must have shown its item and offer before its button buys
local QUOTE_LATE = 20                        -- seconds the answer to a question for a total may take
local BUY_WAIT, CONFIRM_KEEP = 12, 20        -- seconds to wait for the server; that a second click is waited for
-- the rules of dsh-web/foreverah.js: sell 5% under the reference, the AH keeps 5%, 30% net on the price paid
local HAGGLE, CUT, ROI = 0.05, 0.05, 0.30

local on, run, phase = false, 0, nil         -- phase: nil | "browse" | "check"
local sentAt, nextAt, foreignAt, checking, holding = 0, 0, nil, nil, nil
local rounds, fails, misses = 0, 0, 0        -- in a row: batch searches, single ones without an answer
local lines, linesAt, askAt, askedAt, linesFrom, linesOf, linesHouse, toldHouse   -- id -> { ref, ceiling, cap, sold, usual, high, trend, rate, lo, hi }
local askedFor                               -- the player's own items the last request was made for
local selling = nil                          -- { id, label, at }: just put into the sell page, nothing said yet
local SELL_WAIT, OLD = 3, 30                 -- seconds: for the sell page's own search; a price this old is shown with its age
local buying = nil                           -- { id, units, cost, max, sell, state = "quote" | "confirm" | "paying", at, total, auto }
local taken, bought = {}, {}                 -- units bought with the button this session; { at, units } of the last time
local view, offset, only = "buy", 0, nil     -- only: nil (all) | "use" (consumables) | "rest"
local uses                                   -- the consumables as a set (for `only`)
local batches, batch, answered = {}, nil, false   -- the ids this round still asks for; the running search's; was one answered?
local prices, finds, said, queue = {}, {}, {}, {}
local solos, soloAt, loadUntil = {}, {}, 0   -- the items to search one by one; when each last was; when not to wait any longer
local muted, hooked, mine = nil, false, false
local owed                                   -- until when the answer to a search we gave up may still come
local nextLive = 0
local button, panel, listener
local unnamed = false                        -- a listed item whose name the client is still loading

local function Saved()
	DSHChatDB.ah = DSHChatDB.ah or {}
	local db = DSHChatDB.ah
	if type(db.extra) ~= "table" then db.extra = {} end
	return db
end

local function Usable(v) return type(v) == "number" and not (issecretvalue and issecretvalue(v)) end
local function Shown(f) return type(f) == "table" and type(f.IsShown) == "function" and f:IsShown() and true or false end

local function Ids()
	local out, seen, w = {}, {}, ns.Watchlist or {}
	for n, list in ipairs({ w.ids or {}, w.consumables or {}, Saved().extra }) do
		for _, id in ipairs(list) do
			local cheap = n == 1 and w.skip and w.skip[id]     -- the player's own word beats this
			if not seen[id] and not cheap then seen[id] = true out[#out + 1] = id end
		end
	end
	return out
end

local function Key(id)
	local ok, key = pcall(C_AuctionHouse.MakeItemKey, id)
	return ok and type(key) == "table" and key or nil
end

-- ask the client for the items' data / is all of it there?
local function LoadItems()
	for _, id in ipairs(Ids()) do
		pcall(C_Item.RequestLoadItemDataByID, id)
		local key = Key(id)
		if key then pcall(C_AuctionHouse.GetItemKeyInfo, key) end
	end
end
local function ItemsLoaded()
	for _, id in ipairs(Ids()) do
		local ok, yes = pcall(C_Item.IsItemDataCachedByID, id)
		if ok and yes == false then return false end
	end
	return true
end

local function Name(id)
	local ok, name, link = pcall(C_Item.GetItemInfo, id)
	if ok and type(name) == "string" then return name, type(link) == "string" and link or nil end
	pcall(C_Item.RequestLoadItemDataByID, id)
	return "item:" .. id
end

-- 123456 -> "12金34银"; coppers only under a gold
local function Coins(c)
	c = math.floor(c + 0.5)
	local g, s = math.floor(c / 10000), math.floor(c / 100) % 100
	if g > 0 then return s > 0 and g < 1000 and T("%d金%d银"):format(g, s) or g .. T("金") end
	if s > 0 then return c % 100 > 0 and T("%d银%d铜"):format(s, c % 100) or s .. T("银") end
	return c .. T("铜")
end
Scanner.Coins = Coins

-- what one unit brings: foreverah.js netOf
local function NetOf(ref) return math.floor(math.floor(ref * (1 - HAGGLE)) * (1 - CUT)) end

-- The cheap end of an item's listings as a lot to buy out (foreverah.js lotFromLadder): whole price tiers, at most
-- `cap` units (what sells in half a day), resold under the reference AND under the next tier left standing.
-- tiers: { { unit price, units }, ... }, cheapest first, one per price. Returns { kind = "lot", ... }, or "wall" (more
-- cheap units than that) or "stray" (single cheap ones right under the normal price).
local function Judge(line, tiers)
	local cum, n, cheap, k = {}, 0, 0, 0
	for i, t in ipairs(tiers) do
		n = n + t[2]
		cum[i] = n
		if t[1] <= line.ceiling then
			cheap = n
			if n <= line.cap then k = i end
		end
	end
	for i = k, 1, -1 do
		local high, after = tiers[i][1], tiers[i + 1] and tiers[i + 1][1]
		local ref = after and math.min(line.ref, after - 1) or line.ref
		local net = NetOf(ref)
		if net / high - 1 >= ROI then
			local cost = 0
			for j = 1, i do cost = cost + tiers[j][1] * tiers[j][2] end
			return { kind = "lot", units = cum[i], cost = cost, profit = cum[i] * net - cost, low = tiers[1][1], high = high,
				after = after, sell = math.floor(ref * (1 - HAGGLE)) }
		end
	end
	return { kind = cheap > line.cap and "wall" or "stray", units = cheap }
end
Scanner.Judge = Judge

-- ---------- the client's search functions ----------
-- Blizzard's Buy tab redraws from the same events as our search: it does not hear them until ours is done, so the
-- list the player had there stays.
local MUTE = { "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED", "AUCTION_HOUSE_BROWSE_RESULTS_ADDED", "AUCTION_HOUSE_BROWSE_FAILURE" }
-- While a search we gave up may still be answered the tab stays muted, or it would show our items, or our error as its
-- own ("Internal auction error", seen 2026-12-29). player: a search of theirs is running, the tab needs its results
-- now; only a failure is kept from it for the rest of that time.
local Unmute
local function UnmuteSoon(delay)      -- never inside an event: the tab would still be handed it
	C_Timer.After(delay or 0, function() if phase ~= "browse" then Unmute() end end)
end
function Unmute(player)
	if not muted then return end
	local frame, events, left = muted.frame, muted, owed and owed - GetTime() or 0
	if left > 0 and not player then return UnmuteSoon(left) end
	muted = nil
	for _, e in ipairs(events) do
		if left > 0 and e == "AUCTION_HOUSE_BROWSE_FAILURE" then muted = { frame = frame, theirs = true, e }
		else pcall(frame.RegisterEvent, frame, e) end
	end
	if muted then UnmuteSoon(left) end
end
local function Mute()
	local frame = type(_G.AuctionHouseFrame) == "table" and AuctionHouseFrame.BrowseResultsFrame
	if type(frame) ~= "table" or type(frame.IsEventRegistered) ~= "function" then return end
	local events = muted or { frame = frame }
	events.theirs = nil
	for _, e in ipairs(MUTE) do
		local ok, yes = pcall(frame.IsEventRegistered, frame, e)
		if ok and yes and pcall(frame.UnregisterEvent, frame, e) then events[#events + 1] = e end
	end
	muted = events
end

local function Call(fn, ...)
	mine = true
	local ok, err = pcall(C_AuctionHouse[fn], ...)
	mine = false
	return ok, err
end

-- a batch search on its way is given up: the same items are asked for again
local function GiveWay()
	if phase ~= "browse" then return end
	if batch then table.insert(batches, 1, batch) end
	phase, batch, owed = nil, nil, GetTime() + LATE
end

-- somebody else's search: ours gives way at once. list: it fills the Buy tab, which needs to hear it now, also when a
-- purchase had cut our search off or the watch was just stopped; one item's listings do not
local function OnForeign(list)
	if mine then return end
	if on then
		foreignAt = GetTime()
		GiveWay()
	end
	if list then Unmute(true) else UnmuteSoon() end
end
-- Totals asked for and not answered yet, by us or by anybody else. An answer names no item: while an older one may still
-- come, [买] waits, or it would be taken for the total of the new lot and paid (found in a simulation, 2026-12-30).
local due, dueUntil = 0, 0
local function Asked() due, dueUntil = (GetTime() < dueUntil and due or 0) + 1, GetTime() + QUOTE_LATE end
local function Answered() due = math.max(0, due - 1) end

-- somebody else's purchase: the quotes carry no item, so ours is dropped. Not cancelled: that would drop theirs.
local function OnForeignBuy()
	Asked()                               -- ours too: the hook hears every purchase
	if not on or mine or not buying or buying.state == "paying" then return end
	buying = nil
	UnmuteSoon()
	Core.Say(T("没买：你开始了另一笔购买，盯盘这一笔不买了。"))
	Scanner.Refresh(true)
end
local function Hook()
	if hooked then return end
	hooked = true
	for fn, list in pairs({ SendBrowseQuery = true, SearchForFavorites = true, SearchForItemKeys = true, RequestMoreBrowseResults = true,
		SendSearchQuery = false, SendSellSearchQuery = false }) do
		if type(C_AuctionHouse[fn]) == "function" then pcall(hooksecurefunc, C_AuctionHouse, fn, function() OnForeign(list) end) end
	end
	pcall(hooksecurefunc, C_AuctionHouse, "StartCommoditiesPurchase", OnForeignBuy)
end

-- why not to search right now, or nil. one: only one item's listings are to be read, which the Buy tab does not notice
local function Hold(now, one)
	if buying then return T("正在购买，先不查价") end
	local sniper = _G.ForeverAuctionSniper
	if type(sniper) == "table" and type(sniper.Scanner) == "table" and sniper.Scanner.running == true then
		return T("Auction Sniper 正在扫描，停了它再继续")
	end
	if foreignAt and now - foreignAt < (one and QUIET_CHECK or QUIET) then return T("你或别的插件刚搜索过，%d 秒后继续"):format(math.ceil(QUIET - (now - foreignAt))) end
	if Core.AuctionHouseBusy() then return T("你正在购买或输入，先暂停") end
	if Shown(_G.AuctionHouseMultisellProgressFrame) then return T("正在上架，先暂停") end
	local ah = type(_G.AuctionHouseFrame) == "table" and AuctionHouseFrame or {}
	if Shown(ah.CommoditiesBuyFrame) or Shown(ah.ItemBuyFrame) then return T("你开着购买页，返回列表后继续") end
	for _, k in ipairs({ "CommoditiesSellFrame", "ItemSellFrame" }) do
		local f = ah[k]
		if Shown(f) and type(f.GetItem) == "function" then
			local ok, item = pcall(f.GetItem, f)
			if ok and item then return T("你正在上架，先暂停") end
		end
	end
end

local function Ready()
	if type(C_AuctionHouse.IsThrottledMessageSystemReady) ~= "function" then return true end
	local ok, yes = pcall(C_AuctionHouse.IsThrottledMessageSystemReady)
	return not ok or yes
end

-- ---------- one round ----------
-- all items, BATCH at a time, in batches of about the same size
local function NewRound()
	local ids, here = Ids(), {}
	local parts = math.ceil(#ids / BATCH)
	batches, answered, solos = {}, false, {}
	for i, id in ipairs(ids) do
		here[id] = true
		local k = math.floor((i - 1) * parts / #ids) + 1
		batches[k] = batches[k] or {}
		table.insert(batches[k], id)
	end
	for id in pairs(prices) do
		if not here[id] then prices[id], finds[id] = nil, nil end
	end
end

local function SendRound(now)
	if #batches == 0 then NewRound() end
	batch = table.remove(batches, 1)
	local keys = {}
	for _, id in ipairs(batch or {}) do keys[#keys + 1] = Key(id) end
	if #keys == 0 then return Scanner.Stop(T("没有常用物品清单（Watchlist.lua 没加载：完整退出游戏再进）。")) end
	Mute()
	phase, sentAt, owed = "browse", now, nil
	local ok, err = Call("SearchForItemKeys", keys, {})
	if not ok then
		Core.Say(T("批量查价出错：") .. Core.Plain(err))
		return Scanner.Stop(T("游戏不接受批量查价，盯盘停了。"))
	end
end

-- is the running single search for an item the batch left out?
local function Solo() return phase == "check" and checking and (not prices[checking] or prices[checking].solo) and true or false end

local function Failed(now, silent)      -- silent: no answer yet, it may still come
	if silent and phase == "browse" then owed = now + LATE end
	UnmuteSoon()
	local solo = Solo()
	if phase == "check" and checking then
		local p, f = prices[checking], finds[checking]
		if f and f.kind == "lot" and not f.missed then f.missed = now      -- one lost answer: the button stays, read again soon
		else finds[checking] = p and { kind = "unread", at = now, price = p.price, qty = p.qty } or nil end
	end
	nextLive = now + 5                    -- the rounds first
	if solo then                  -- an item the batch leaves out: tried again later, the watch goes on
		soloAt[checking] = now
		phase, checking = nil, nil
		return
	end
	if phase == "browse" then fails = fails + 1 else misses = misses + 1 end
	if batch then batches[#batches + 1] = batch end      -- again, after the others
	phase, checking, batch = nil, nil, nil
	nextAt = math.max(nextAt, now + 5)
	if fails >= FAILS or misses >= FAILS then Scanner.Stop(T("连续 %d 次没读到价格，盯盘停了，过一会儿再点。"):format(FAILS)) end
end

local function OnBrowse()
	local okf, full = pcall(C_AuctionHouse.HasFullBrowseResults)
	if okf and not full then Call("RequestMoreBrowseResults") return end
	local want, got, n = {}, {}, 0
	for _, id in ipairs(batch) do want[id] = true end
	local ok, results = pcall(C_AuctionHouse.GetBrowseResults)
	for _, r in ipairs(ok and type(results) == "table" and results or {}) do
		local id = type(r) == "table" and type(r.itemKey) == "table" and r.itemKey.itemID
		if id and want[id] and Usable(r.minPrice) and r.minPrice > 0 and not (got[id] and got[id].price <= r.minPrice) then
			if not got[id] then n = n + 1 end
			got[id] = { price = r.minPrice, at = GetTime(), qty = Usable(r.totalQuantity) and r.totalQuantity or 0, key = r.itemKey, was = prices[id] and prices[id].price }
		end
	end
	local now = GetTime()
	if n == 0 and ok and type(results) == "table" and #results > 0 then return end     -- a late echo of another batch: wait on
	if n == 0 and not answered then return Failed(now) end
	UnmuteSoon()
	phase, batch, fails, misses, answered = nil, nil, 0, 0, true
	queue = {}
	for id in pairs(want) do
		if not got[id] then
			local old = prices[id]
			if old and old.solo and now - old.solo < SOLO_KEEP then got[id] = old end
			if lines and lines[id] and now - (soloAt[id] or -SOLO_EVERY) >= SOLO_EVERY then solos[#solos + 1] = id end
		end
	end
	if #batches == 0 then                     -- the round is complete
		rounds, nextAt = rounds + 1, now + math.random(GAP_MIN, GAP_MAX)
		table.sort(solos, function(a, b)      -- never searched first, then the longest ago
			local x, y = soloAt[a] or -1, soloAt[b] or -1
			if x ~= y then return x < y end
			return a < b
		end)
		for i = #solos, SOLOS + 1, -1 do solos[i] = nil end
	end
	for id in pairs(want) do
		prices[id] = got[id]
		local p, line, f = got[id], lines and lines[id], finds[id]
		if not p then finds[id] = nil          -- left out this time: `said` stays, its own search may find it again
		elseif p.solo then f = nil             -- judged by its own search
		elseif line and p.price <= line.ceiling then
			if not f or f.price ~= p.price or f.qty ~= p.qty or now - f.at > (f.kind == "unread" and UNREAD or RECHECK) then queue[#queue + 1] = id end
		else
			finds[id], said[id] = nil, nil
		end
	end
	table.sort(queue, function(a, b)
		local x, y = got[a].price / lines[a].ceiling, got[b].price / lines[b].ceiling
		if x ~= y then return x < y end
		return a < b
	end)
	for i = #queue, CHECKS + 1, -1 do queue[i] = nil end
end

local function SendCheck(id, now)
	local key = prices[id] and prices[id].key or Key(id)
	if not key then return end
	local order = Enum and Enum.AuctionHouseSortOrder and Enum.AuctionHouseSortOrder.Price
	phase, checking, sentAt = "check", id, now
	if not Call("SendSearchQuery", key, order and { { sortOrder = order, reverseSort = false } } or {}, false) then Failed(now) end
end

-- the cheap listings of the item just searched, without the player's own: { { unit price, units }, ... } up to the
-- first price above `ceiling`
local function Tiers(id, key, ceiling)
	local out = {}
	local function add(price, units)
		if not (Usable(price) and Usable(units)) or price <= 0 or units <= 0 then return true end
		local last = out[#out]
		if last and last[1] == price then last[2] = last[2] + units else out[#out + 1] = { price, units } end
		return price <= ceiling
	end
	if key then      -- gear, bags: single auctions
		for i = 1, math.min(100, C_AuctionHouse.GetNumItemSearchResults(key)) do
			local r = C_AuctionHouse.GetItemSearchResultInfo(key, i)
			if r and not r.containsOwnerItem and Usable(r.buyoutAmount) and not add(r.buyoutAmount, r.quantity or 1) then break end
		end
	else
		for i = 1, math.min(300, C_AuctionHouse.GetNumCommoditySearchResults(id)) do
			local r = C_AuctionHouse.GetCommoditySearchResultInfo(id, i)
			if r and not add(r.unitPrice, (r.quantity or 0) - (r.numOwnerItems or 0)) then break end
		end
	end
	table.sort(out, function(a, b) return a[1] < b[1] end)
	return out
end

-- the last purchases and the last failed searches, for looking into one that went wrong (SavedVariables: written on
-- /reload and on leaving)
local function Keep(name, text)
	local db = Saved()
	if type(db[name]) ~= "table" then db[name] = {} end
	table.insert(db[name], date("%m-%d %H:%M:%S") .. " " .. text)
	while #db[name] > 20 do table.remove(db[name], 1) end
end
local function Record(b, result)
	pcall(function()                      -- never in the way of the purchase itself
		Keep("log", ("item:%d x%d shown %d read %.0f s before, total %s %s, %.1f s: %s"):format(b.id, b.units, b.cost or 0, b.age or 0,
			tostring(b.total), b.state ~= "paying" and "not paid" or b.auto and "one click" or "confirmed", GetTime() - b.at, result))
	end)
end

-- the sound of a find (DSH menu, or /dshc scan sound); several at once: one sound
local chimeAt = -10
local function Chime()
	if GetTime() - chimeAt < 1 then return end
	chimeAt = GetTime()
	pcall(PlaySound, SOUNDKIT and SOUNDKIT.RAID_WARNING or 8959, "Master")
end
function Scanner.SoundOn() return not Saved().quiet end
function Scanner.SetSound(yes)
	Saved().quiet = not yes or nil
	if yes then Chime() end               -- to hear what it is like
end

local function Announce(id, f)
	if f.kind ~= "lot" or (said[id] and f.low >= said[id]) then return end
	said[id] = f.low
	local name, link = Name(id)
	Core.Say(T("可以收：%s × %d，单价%s %s，全买约 %s；按 %s 卖出，扣手续费约赚 %s。要买就点盯盘面板里的%s。"):format(
		link or Core.Plain(name), f.units, f.low < f.high and T("不超过") or "", Coins(f.high), Coins(f.cost), Coins(f.sell), Coins(f.profit),
		f.gear and T("这一行") or T(" 买 %d 个"):format(f.units)))
	if Scanner.SoundOn() then Chime() end
end

-- lowest price and quantity of the item just searched: { price, qty, key, solo } or nil when nobody sells it
local function Lowest(id, key, now)
	local low, qty = nil, 0
	if key then
		for i = 1, math.min(100, C_AuctionHouse.GetNumItemSearchResults(key)) do
			local r = C_AuctionHouse.GetItemSearchResultInfo(key, i)
			if r and Usable(r.buyoutAmount) and r.buyoutAmount > 0 then
				low, qty = math.min(low or r.buyoutAmount, r.buyoutAmount), qty + (r.quantity or 1)
			end
		end
	else
		for i = 1, math.min(300, C_AuctionHouse.GetNumCommoditySearchResults(id)) do
			local r = C_AuctionHouse.GetCommoditySearchResultInfo(id, i)
			if r and Usable(r.unitPrice) and r.unitPrice > 0 then
				low, qty = math.min(low or r.unitPrice, r.unitPrice), qty + (r.quantity or 0)
			end
		end
	end
	return low and { price = low, qty = qty, key = key or Key(id), solo = now, at = now } or nil
end

-- the listings of a purchase that failed after paying was tried, read again: is the lot still there? Then nobody was
-- faster, the client did not let the addon pay (or refused for a reason it does not give).
local failed                                 -- { id, units, total, at, auto }
local function WhyFailed(id, tiers)
	local b = failed
	if not b or b.id ~= id then return end
	failed = nil
	if GetTime() - b.at > 60 then return end
	local left, cost = b.units, 0
	for _, t in ipairs(tiers) do
		local n = math.min(left, t[2])
		left, cost = left - n, cost + n * t[1]
	end
	local there = left <= 0 and cost <= b.total
	Record(b, there and "still there" or "gone")
	if not there then return Core.Say(T("%s 那批低价货已经没了，是被别人先买走的。"):format((Name(id)))) end
	if b.auto then
		Saved().twoClicks = true
		return Core.Say(T("%s 那批货还在，价格也没变：不是被人抢走，多半是游戏不让点一下就付款。以后改成点两下：先 [买]，再 [确认]。"):format((Name(id))))
	end
	Core.Say(T("%s 那批货还在，价格也没变，但游戏没卖给你。点那一行，用暴雪的购买页买。"):format((Name(id))))
end

local function OnTiers(key)
	local id, now, solo = checking, GetTime(), Solo()
	phase, checking, misses, nextLive = nil, nil, 0, now + LIVE_GAP      -- from the answer on: slow ones must not crowd the rounds out
	local line = lines and lines[id]
	if solo then
		soloAt[id] = now
		local ok, p = pcall(Lowest, id, key, now)
		if ok and p then p.was = prices[id] and prices[id].price end
		prices[id] = ok and p or nil
		if not (line and prices[id] and prices[id].price <= line.ceiling) then finds[id], said[id] = nil, nil return end
	end
	local p = prices[id]
	if not (line and p) then return end
	local ok, tiers = pcall(Tiers, id, key, line.ceiling)
	if ok then WhyFailed(id, tiers) end
	if bought[id] and now - bought[id].at > 12 * 3600 then taken[id] = nil end     -- cap is what half a day takes
	local room = taken[id] and { ref = line.ref, ceiling = line.ceiling, cap = math.max(0, line.cap - taken[id]) } or line
	local f, old = ok and tiers[1] and Judge(room, tiers) or { kind = "unread" }, finds[id]
	if ok and tiers[1] and tiers[1][1] > line.ceiling then said[id] = nil end     -- gone: the next cheap lot is news again
	if f.kind == "lot" and f.profit <= MIN_PROFIT then f.kind = "small" end     -- listed, without a button
	f.at, f.price, f.qty, f.gear = now, p.price, p.qty, key and true or nil
	f.since = f.kind == "lot" and old and old.kind == "lot" and old.low == f.low and old.since or now
	if ok and tiers[1] then p.price, p.at = tiers[1][1], now end
	finds[id] = f
	Announce(id, f)
end

-- ---------- buying a find: only ever from the player's click ----------
-- StartCommoditiesPurchase (the client wants a click for it) only asks for the total; ConfirmCommoditiesPurchase pays.
-- The API documentation puts no such condition on the second one, so a total as expected is confirmed at once. Should
-- the client refuse that (ADDON_ACTION_FORBIDDEN / BLOCKED), a second click does it, from then on every time.
local function Cancel() pcall(C_AuctionHouse.CancelCommoditiesPurchase) end

-- over, one way or the other. again: this item's listings are out of date, read them first thing
local function EndBuy(text, again)
	local b = buying
	if not b then return end
	if b.state ~= "paying" then Cancel() end
	buying = nil
	UnmuteSoon()                          -- a batch search the click cut off
	if again and prices[b.id] then
		finds[b.id] = nil
		table.insert(queue, 1, b.id)
	end
	if text then Core.Say(text) end
end

local function Pay(auto)
	local b = buying
	b.state, b.at, b.auto = "paying", GetTime(), auto
	local ok, err = pcall(C_AuctionHouse.ConfirmCommoditiesPurchase, b.id, b.units)
	if not ok and buying == b then
		b.state = "quote"                 -- nothing was paid: EndBuy cancels it
		EndBuy(T("没买成：") .. Core.Plain(err), true)
	end
end

local function OnQuote(total)
	local b = buying
	if b.state == "paying" or total == b.total then return end
	if not Usable(total) or total <= 0 then return EndBuy(T("没买：服务器没给出总价。"), true) end
	if total > b.max then
		Record(b, "over the most to pay: " .. total)
		return EndBuy(T("没买：%s × %d 现在要 %s，超过最高收价：便宜的已经被买走或撤下了（面板上的价格是 %d 秒前读的）。正在重新读价。"):format(
			(Name(b.id)), b.units, Coins(total), math.ceil(b.age)), true)
	end
	if total >= b.even then
		Record(b, "too little left: " .. total)
		return EndBuy(T("没买：%s × %d 现在要 %s，整批赚不到 %s 了。正在重新读价。"):format((Name(b.id)), b.units, Coins(total), Coins(MIN_PROFIT)), true)
	end
	if total > GetMoney() then return EndBuy(T("没买：要 %s，身上的金币不够。"):format(Coins(total))) end
	b.total = total
	-- far below what the button said: a surprise too, so the player looks at it first
	if b.state == "quote" and total <= b.cost and total >= b.cost * 0.9 and total <= ONE_CLICK and not Saved().twoClicks then
		-- a moment later, should a dearer quote follow at once
		return C_Timer.After(0, function()
			if buying == b and b.state == "quote" then
				Pay(true)
				Scanner.Refresh(true)
			end
		end)
	end
	b.state, b.at = "confirm", GetTime()
end

local function Bought()
	local b = buying
	Record(b, "bought")
	taken[b.id] = (taken[b.id] or 0) + b.units
	bought[b.id], said[b.id] = { at = GetTime(), units = b.units }, nil
	local name, link = Name(b.id)
	local gain = math.floor(b.sell * (1 - CUT)) * b.units - b.total
	EndBuy(T("买到了：%s × %d，花了 %s，东西在邮箱里。挂 %s 左右，扣手续费约赚 %s。"):format(
		link or Core.Plain(name), b.units, Coins(b.total), Coins(b.sell), Coins(math.max(0, gain))), true)
end

local function OnBuyEvent(event, a, b)
	local state = buying.state
	if event == "COMMODITY_PRICE_UPDATED" then OnQuote(b)
	elseif event == "COMMODITY_PRICE_UNAVAILABLE" then
		if state ~= "paying" then
			Record(buying, "not that many left")
			EndBuy(T("没买：现在买不到这么多了。正在重新读价。"), true)
		end
	elseif event == "COMMODITY_PURCHASE_SUCCEEDED" then
		if state == "paying" then Bought() end
	elseif event == "AUCTION_HOUSE_SHOW_ERROR" and state == "paying" then
		-- it names no item, so it may be about something else: only the purchase's own answer ends it, or BUY_WAIT (Unsure)
		buying.error = a
	elseif event == "COMMODITY_PURCHASE_FAILED" or event == "AUCTION_HOUSE_SHOW_ERROR" then
		local b = buying
		if state == "paying" then
			failed = b
			Record(b, "failed" .. (b.error and ", error " .. tostring(b.error) or ""))
		end
		EndBuy((event == "COMMODITY_PURCHASE_FAILED" and T("没买成。") or T("没买成：拍卖行没接受（错误 %s）。"):format(tostring(a)))
			.. T("正在重新读价，看那批货还在不在。"), true)
	elseif a == ADDON then                -- ADDON_ACTION_FORBIDDEN / BLOCKED
		if state == "paying" and buying.auto then
			Record(buying, event)
			Saved().twoClicks = true
			buying.state, buying.at = "confirm", GetTime()
			Core.Say(T("这个客户端要你自己点确认：再点一次 [确认] 就买。以后都是点两下。"))
		else
			buying.state = "quote"
			EndBuy(T("没买成：游戏拦下了。点这一行，用暴雪的购买页买。"))
		end
	end
end

-- paid, but the answer was not heard: counted as bought, so the half-day limit holds
local function Unsure(b)
	taken[b.id] = (taken[b.id] or 0) + b.units
	bought[b.id] = { at = GetTime(), units = b.units, unsure = true }
end

-- the server does not answer, or the second click does not come
local function WatchBuy(now)
	local b = buying
	if b.state == "confirm" then
		if now - b.at > CONFIRM_KEEP then EndBuy(T("没买：报价过期了。"), true) end
	elseif now - b.at > BUY_WAIT then
		Record(b, "no answer" .. (b.error and ", error " .. tostring(b.error) or ""))
		if b.state == "paying" then Unsure(b) end
		EndBuy(b.state == "paying" and T("没收到购买结果%s：先看邮箱和金币，再决定要不要重买。"):format(b.error and T("（拍卖行报了错误 %s）"):format(tostring(b.error)) or "") or T("没买：服务器没有报价，过一会儿再点。"), true)
	end
end

-- the button of a row. r: what the row showed when it was clicked; since: since when it shows that item
local function Buy(r, since)
	local now = GetTime()
	if not (on and r) then return end
	if buying then
		-- not the second half of a double click: the total has to have been there to read
		if buying.id == r.id and buying.state == "confirm" and now - buying.at >= SETTLE then Pay(false) end
		return
	end
	local f = r.f
	if not (f and f.kind == "lot") or f.gear or bought[r.id] and bought[r.id].unsure and now - bought[r.id].at < 60 then return end
	if bought[r.id] then since = math.max(since or now, bought[r.id].at) end
	if now - (since or now) < SETTLE then return Core.Say(T("这一行刚变了，看清楚再点一次。")) end
	if Core.AuctionHouseBusy() then return Core.Say(T("先关掉购买页、对话框或输入框，再点买。")) end
	if due > 0 and now < dueUntil then return Core.Say(T("上一次问价的回答还没到，%d 秒后再点。"):format(math.ceil(dueUntil - now))) end
	if GetMoney() < f.cost then return Core.Say(T("金币不够：要 %s。"):format(Coins(f.cost))) end
	GiveWay()                             -- a search on its way is given up; the Buy tab stays muted until EndBuy
	phase, checking = nil, nil
	buying = { id = r.id, units = f.units, cost = f.cost, max = r.line.ceiling * f.units, even = f.cost + f.profit - MIN_PROFIT, sell = f.sell,
		state = "quote", at = now, age = now - f.at }
	local b = buying
	local ok, err = Call("StartCommoditiesPurchase", r.id, f.units)
	if not ok then Answered() end         -- nothing was asked
	if not ok and buying == b then EndBuy(T("没买成：") .. Core.Plain(err)) end
end

local function ClickBuy(r, since)
	local ok, err = pcall(Buy, r, since)
	if not ok then buying = nil Cancel() Core.Say(T("购买出错：") .. Core.Plain(err)) end
	Scanner.Refresh(true)
end

-- ---------- the buy key: set by the player in the DSH menu, none by default ----------
-- A press is a click on the first [买 N 个] of the panel, with all of its rules (Buy); it buys nothing the panel does not
-- show. An override binding, only while the watch runs: the player's own bindings are not touched and the key does its
-- usual thing again afterwards. Never in combat.
local keyButton, heldAt
function Scanner.KeyText(key)
	key = key or Saved().buyKey
	if not key then return end
	local ok, text = pcall(GetBindingText, key)
	return ok and type(text) == "string" and text ~= "" and text or key
end

local function PressKey(_, _, down)
	local now = GetTime()
	if down == false then heldAt = nil return end
	local again = heldAt and now - heldAt < 1.2     -- held down: one press, should the client repeat it
	heldAt = now
	if again or not (on and panel) then return end
	if buying then return ClickBuy({ id = buying.id }) end       -- counts only as the second click of this purchase
	-- a press meant for something else (another row, a [确认] that has just run out) must not buy this one: SETTLE
	-- counts from when the key came to mean this item too
	local row = view == "buy" and panel.first
	if row then return ClickBuy(row.item, math.max(row.since or now, panel.targetAt or now)) end
	local was, at, kinds = view, offset, only
	view, offset, only = "buy", 0, nil
	Scanner.Refresh(true)
	if panel.first then return Core.Say(T("可以买的在“收”页最上面，看清楚再按一次。")) end
	view, offset, only = was, at, kinds
	Scanner.Refresh(true)
	Core.Say(T("现在没有可以买的低价货。"))
end

local function ApplyKey()
	local key = on and Saved().buyKey
	if not (key or keyButton) then return end
	if not keyButton then
		keyButton = CreateFrame("Button", "DSHChatBuyKey", UIParent)
		keyButton:RegisterForClicks("AnyDown", "AnyUp")
		keyButton:SetScript("OnClick", PressKey)
		keyButton:RegisterEvent("PLAYER_REGEN_DISABLED")             -- comes just before the client locks bindings
		keyButton:RegisterEvent("PLAYER_REGEN_ENABLED")
		keyButton:SetScript("OnEvent", function(self, event)
			if event == "PLAYER_REGEN_DISABLED" then pcall(ClearOverrideBindings, self) else ApplyKey() end
		end)
	end
	if InCombatLockdown() then return end                            -- after the fight: PLAYER_REGEN_ENABLED
	heldAt = nil
	pcall(ClearOverrideBindings, keyButton)
	if key then pcall(SetOverrideBindingClick, keyButton, true, key, "DSHChatBuyKey") end
end
function Scanner.SetKey(key)
	Saved().buyKey = key
	ApplyKey()
	Scanner.Refresh(true)
end

-- ---------- the loop ----------
local function AskLines(now)
	local ids = {}
	for i, id in ipairs(Saved().extra) do ids[i] = id end
	askAt, askedFor = now + LINES_RETRY, table.concat(ids, ",")
	askedAt = Core:AskLines(ids) and now or nil
	return askedAt ~= nil
end

-- The finds with a button are read again all the time: cheap lots go within seconds, and a button for one that is gone
-- only disappoints (2026-12-29: seven Dreamfoil, clicked while the watch gave way to a search and read nothing).
local function Oldest(now)
	local pick
	for id, f in pairs(finds) do
		if f.kind == "lot" and prices[id] and now - (f.missed or f.at) >= (now - f.since < LIVE_FAST and LIVE or LIVE_LATER)
			and (not pick or f.at < finds[pick].at or f.at == finds[pick].at and id < pick) then pick = id end
	end
	return pick
end

local function Step(now)
	if not Core.AuctionHouseShown() then return Scanner.Stop(T("拍卖行关了，盯盘停了。")) end
	if lines and now - linesAt > LINES_OLD then lines = nil end
	if askedAt and now - askedAt > LINES_WAIT then
		askedAt = nil
		if not lines then return Scanner.Stop(T("DSH 没有回参考价，盯盘停了：dsh web 在运行吗？")) end
	end
	if not askedAt and now >= (askAt or 0) and not AskLines(now) and not lines then
		return Scanner.Stop()                 -- Core has said why
	end
	local redraw = unnamed
	if buying then
		WatchBuy(now)
		redraw = redraw or not buying
		holding = Hold(now)
	elseif phase then
		if now - sentAt > ANSWER then Failed(now, true) redraw = true end
	elseif lines then
		holding = Hold(now)
		if Ready() and not (holding and Hold(now, true)) then
			local id = table.remove(queue, 1) or now >= nextLive and Oldest(now) or nil
			if id then
				nextLive = now + LIVE_GAP
				SendCheck(id, now)
			elseif holding then            -- no batch search now
			elseif #batches > 0 then
				if now >= nextAt then SendRound(now) end
			elseif solos[1] then SendCheck(table.remove(solos, 1), now)
			elseif now >= nextAt and (now >= loadUntil or ItemsLoaded()) then loadUntil = 0 SendRound(now) end
		end
	end
	if on then Scanner.Refresh(redraw) end
end

local function Tick(token)
	if not on or token ~= run then return end
	local ok, err = pcall(Step, GetTime())
	if not ok then return Scanner.Stop(T("盯盘出错，停了：") .. Core.Plain(err)) end
	C_Timer.After(0.5, function() Tick(token) end)
end

-- the plugin's answer: "W1;<source>;<snapshot time>;<house>" and one line per item (umbral.js watchText), "E1;<why>"
-- (not now) or "E2;<why>" (never for the server in the settings: what we have is another server's)
function Scanner.OnLines(text)
	local now = GetTime()
	askedAt = nil
	local from, asOf, house = text:match("^W1;(%u);(%d+);?([^\n]*)")
	local got, n = {}, 0
	if from then
		for row in text:gmatch("\n([%d,%-]+)") do
			local v = {}
			for x in (row .. ","):gmatch("([^,]*),") do v[#v + 1] = tonumber(x) or false end
			if v[1] and v[2] and v[3] and v[3] > 0 and v[4] then     -- 0: worth a copper or two
				got[v[1]] = { ref = v[2], ceiling = v[3], cap = v[4], sold = v[5], usual = v[6], high = v[7], trend = v[8], rate = v[9], lo = v[10], hi = v[11] }
				n = n + 1
			end
		end
	end
	if n == 0 then
		askAt = now + LINES_RETRY
		if text:find("^E2;") then lines, finds = nil, {} end
		if on and not lines then
			local why = text:match("^E%d;([^\n]*)")
			Scanner.Stop(why and Core.Plain(why) or T("DSH 的回答看不懂：重启 dsh web，再完整重启游戏试试。"))
		end
		return
	end
	lines, linesAt, linesFrom, linesOf, linesHouse = got, now, from, tonumber(asOf), Core.Plain(house)
	if on and linesHouse ~= "" and linesHouse ~= toldHouse then
		toldHouse = linesHouse
		Core.Say(T("盯盘用的是 %s 的参考价。不是你的服务器？在 dsh web 的 设置 → 魔兽世界 里改，再重开盯盘。"):format(Core.House(linesHouse)))
	end
	askAt = table.concat(Saved().extra, ",") == (askedFor or "") and now + LINES_EVERY or 0     -- 0: an item was added meanwhile
	finds = {}        -- judged against the old lines
	if on then Scanner.Refresh(true) end
end

function Scanner.Running() return on end

-- for the [DSH 买卖] button: its search starts once ours has been answered, or either could be taken for the other
function Scanner.Before(fn)
	local since = GetTime()
	local function try()
		local late = owed and owed - GetTime() > LATE - 4     -- given up less than 4 s ago: its answer is probably still to come
		if (on and phase == "browse" or late) and GetTime() - since < ANSWER then return C_Timer.After(0.2, try) end
		fn()
	end
	if on then foreignAt = since end          -- no new one meanwhile
	try()
end

function Scanner.Start()
	if on then return end
	if not (type(C_AuctionHouse) == "table" and Core.AuctionHouseShown()) then return Core.Say(T("先打开拍卖行再开盯盘。")) end
	if type(C_AuctionHouse.SearchForItemKeys) ~= "function" then return Core.Say(T("这个游戏版本没有批量查价，盯盘用不了。")) end
	Hook()
	on, run, phase, checking, askedAt = true, run + 1, nil, nil, nil
	rounds, fails, misses, nextAt, foreignAt, holding = 0, 0, 0, GetTime() + 2, nil, nil
	prices, finds, said, queue, nextLive = {}, {}, {}, {}, 0
	buying, selling, view, offset = nil, nil, "buy", 0
	solos, soloAt, loadUntil = {}, {}, GetTime() + LOAD_WAIT
	batches, batch, answered, uses = {}, nil, false, nil
	LoadItems()
	lines, askAt = nil, 0          -- always asked anew: the server may have been changed in the settings (the plugin keeps the prices)
	listener = listener or CreateFrame("Frame")
	for _, e in ipairs({ "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED", "AUCTION_HOUSE_BROWSE_RESULTS_ADDED", "AUCTION_HOUSE_BROWSE_FAILURE",
		"COMMODITY_SEARCH_RESULTS_UPDATED", "ITEM_SEARCH_RESULTS_UPDATED", "AUCTION_HOUSE_CLOSED",
		"COMMODITY_PRICE_UPDATED", "COMMODITY_PRICE_UNAVAILABLE", "COMMODITY_PURCHASE_SUCCEEDED", "COMMODITY_PURCHASE_FAILED",
		"AUCTION_HOUSE_SHOW_ERROR", "ADDON_ACTION_FORBIDDEN", "ADDON_ACTION_BLOCKED" }) do pcall(listener.RegisterEvent, listener, e) end
	listener:SetScript("OnEvent", function(_, event, arg, arg2)
		if on and event == "AUCTION_HOUSE_BROWSE_FAILURE" then
			pcall(Keep, "errors", phase == "browse" and "our search failed" or owed and GetTime() < owed and "a search given up failed" or "another search failed")
		end
		if phase ~= "browse" and owed and event:find("^AUCTION_HOUSE_BROWSE") and (event == "AUCTION_HOUSE_BROWSE_FAILURE" or muted and not muted.theirs) then
			owed = nil                    -- the late answer: the Buy tab may listen again
			UnmuteSoon()
		end
		if not on then                    -- kept for that answer only
			if not owed or GetTime() >= owed then listener:UnregisterAllEvents() end
			return
		end
		if event:find("^COMMODITY_PRICE") then Answered() end
		if selling and event:find("SEARCH_RESULTS") then pcall(Scanner.OnSellSearch, event, arg) end
		if event == "AUCTION_HOUSE_CLOSED" then return Scanner.Stop(T("拍卖行关了，盯盘停了。")) end
		local ok, err = true, nil
		if buying and not event:find("^AUCTION_HOUSE_BROWSE") and not event:find("SEARCH_RESULTS") then ok, err = pcall(OnBuyEvent, event, arg, arg2)
		elseif phase == "browse" then
			if event == "AUCTION_HOUSE_BROWSE_FAILURE" then ok, err = pcall(Failed, GetTime())
			elseif event:find("^AUCTION_HOUSE_BROWSE") then ok, err = pcall(OnBrowse) end
		elseif phase == "check" then
			if event == "COMMODITY_SEARCH_RESULTS_UPDATED" and arg == checking then ok, err = pcall(OnTiers)
			elseif event == "ITEM_SEARCH_RESULTS_UPDATED" and type(arg) == "table" and arg.itemID == checking then ok, err = pcall(OnTiers, arg) end
		end
		if not ok then Scanner.Stop(T("盯盘出错，停了：") .. Core.Plain(err)) end
		if on then Scanner.Refresh(true) end
	end)
	Scanner.ShowPanel()
	ApplyKey()
	Tick(run)
end

function Scanner.Stop(why)
	if not on then return end
	local b = buying
	if b and b.state == "paying" then
		Unsure(b)
		why = (why or T("盯盘停了。")) .. " " .. T("%s × %d 的付款已经发出，没等到结果：看一下邮箱。"):format((Name(b.id)), b.units)
	elseif b then Cancel() end
	if phase == "browse" then owed = GetTime() + LATE end
	on, phase, checking, askedAt, holding, buying, selling = false, nil, nil, nil, nil, nil, nil
	UnmuteSoon()                          -- not inside an event, and not before our last search is answered
	if listener then
		listener:UnregisterAllEvents()
		if owed and GetTime() < owed then for _, e in ipairs(MUTE) do pcall(listener.RegisterEvent, listener, e) end end     -- to know when it was answered
	end
	ApplyKey()
	if panel then panel:Hide() end
	if button then button:SetText(T("DSH 盯盘")) end
	if why then Core.Say(why) end
end

function Scanner.Toggle()
	if on then Scanner.Stop(T("盯盘停了。")) else Scanner.Start() end
end

-- ---------- the panel ----------
-- "buy": the finds first (most profit on top), then by how close the price is to its line. "sell": what the player has
-- first, then by how far the price is above the usual one. Also returns how many finds / good sells there are.
local function Listed(which)
	local out, lots, high = {}, 0, 0
	if not uses then
		uses = {}
		for _, id in ipairs(ns.Watchlist and ns.Watchlist.consumables or {}) do uses[id] = true end
	end
	for id, p in pairs(prices) do
		local line = lines and lines[id]
		local picked = not only or (only == "use") == (uses[id] or false)
		local offer = finds[id] and finds[id].kind == "lot"          -- announced whatever is picked: its [买] is always there
		if line and offer then lots = lots + 1 end
		if line and (picked or offer and which == "buy") then
			local r = { id = id, p = p, line = line, f = finds[id], near = p.price / line.ceiling, over = line.high and p.price / line.high }
			if picked and r.over and r.over >= 1 + SELL_OK then high = high + 1 end
			if which == "sell" and r.over then
				local ok, n = pcall(C_Item.GetItemCount, id)
				r.held = ok and Usable(n) and n or 0
			end
			if which == "buy" or r.over then out[#out + 1] = r end
		end
	end
	local function lot(r) return r.f and r.f.kind == "lot" and r.f.profit or -1 end
	table.sort(out, function(a, b)
		if which == "sell" then
			if (a.held > 0) ~= (b.held > 0) then return a.held > 0 end
			if a.over ~= b.over then return a.over > b.over end
		else
			if lot(a) ~= lot(b) then return lot(a) > lot(b) end
			if a.near ~= b.near then return a.near < b.near end
		end
		return a.id < b.id
	end)
	return out, lots, high
end

-- beside the button there is room for about eight characters: whole gold from 100 gold on (round: ceil for what it
-- costs, floor for what it brings)
local function Short(c, round) return c >= 1000000 and round(c / 10000) .. T("金") or Coins(c) end

-- paid without an answer a moment ago: the mailbox first, no button for the same item
local function Waiting(id)
	local b = bought[id]
	return b and b.unsure and GetTime() - b.at < 60 or false
end

local function Percent(x) return math.floor(math.abs(x) * 100 + 0.5) end

local function Note(r)
	if view == "sell" then
		local text = r.over >= 1 + SELL_OK and T("|cff40ff40高 %d%%|r"):format(Percent(r.over - 1))
			or (r.over >= 1 and T("|cff999999高 %d%%|r") or T("|cff999999低 %d%%|r")):format(Percent(r.over - 1))
		return text
	end
	local f, b = r.f, bought[r.id]
	if buying and buying.id == r.id then
		if buying.state == "confirm" then return T("|cffffd100共 %s|r"):format(Short(buying.total, math.ceil)) end
		return buying.state == "paying" and T("|cffffd100正在购买…|r") or T("|cffffd100正在问总价…|r")
	end
	if Waiting(r.id) then return T("|cffffd100付了款，先看邮箱|r") end
	if f and f.kind == "lot" then return T("|cff40ff40赚 %s|r"):format(Short(f.profit, math.floor)) end
	if b and GetTime() - b.at < 60 then return T("|cff40ff40已买 %d 个|r"):format(b.units) end
	if r.near > 1 then return T("|cff999999还高 %d%%|r"):format(math.ceil((r.near - 1) * 100)) end
	if not f then return T("|cffffd100在数件数…|r") end
	if f.kind == "wall" then                  -- too many, or only too many after what was bought already
		return taken[r.id] and (f.units <= r.line.cap or taken[r.id] >= r.line.cap) and T("|cff999999已买 %d 个，够了|r"):format(taken[r.id]) or T("|cffff9f43低价货 %d 个，太多|r"):format(f.units)
	end
	if f.kind == "stray" then return T("|cff999999低价 %d 个，赚头不够|r"):format(f.units) end
	if f.kind == "small" then return T("|cff999999整批只赚 %s|r"):format(Coins(f.profit)) end
	return T("|cffffd100点开看件数|r")
end

-- 23961 -> "2.4万", "24.0k"
local function Count(n) return n >= 10000 and T("%.1f万"):format(n / (Core.English() and 1000 or 10000)) or ("%d"):format(n) end
local function Trend(t)
	if not t then return "" end
	return t > 0 and ("|cff40ff40+%d%%|r"):format(t) or t < 0 and ("|cffff6060%d%%|r"):format(t) or "|cff9999990%|r"
end
-- what one unit posted just under the lowest price brings
local function Proceeds(price) return math.floor((price - 1) * (1 - CUT)) end

local function Open(id)
	local p = prices[id]
	local key = p and p.key or Key(id)
	local ah = _G.AuctionHouseFrame
	if buying or not (p and key and type(ah) == "table" and Core.AuctionHouseShown()) then return end
	local ok, info = pcall(C_AuctionHouse.GetItemKeyInfo, key)
	if not (ok and info) then return Core.Say(T("这件物品的信息还没加载好，再点一次。")) end
	if not pcall(ah.SelectBrowseResult, ah, { itemKey = key, minPrice = p.price, totalQuantity = p.qty }) then
		Core.Say(T("购买页没打开，请自己在拍卖行搜这件物品。"))
	end
end

-- the first stack of the item in the bags that can be posted
local function InBags(id)
	for bag = 0, (NUM_TOTAL_EQUIPPED_BAG_SLOTS or 5) do
		for slot = 1, C_Container.GetContainerNumSlots(bag) or 0 do
			if C_Container.GetContainerItemID(bag, slot) == id then
				local at = ItemLocation:CreateFromBagAndSlot(bag, slot)
				if C_AuctionHouse.IsSellItemValid(at, false) then return at end
			end
		end
	end
end

-- what the item now in the sell page brings, once its listings were read: by Blizzard's own search for that page. An
-- older price of ours only when that brings nothing: the watch pauses while the player posts one item after the other.
local function Advise(nobody, own)
	local s = selling
	selling = nil
	local p, l = prices[s.id], lines and lines[s.id]
	local text = T(" 数量和价格你自己定，再点上架。")
	if nobody then
		text = T("现在没有别人在卖%s。"):format(l and l.usual and T("，平时约 %s（14 天均价）"):format(Coins(l.usual)) or "") .. text
	elseif p and own then                 -- no undercutting oneself
		text = T("现在最低的 %s 就是你自己挂的，照这个价挂就行，卖掉到手 %s 一个。"):format(Coins(p.price), Coins(Proceeds(p.price + 1))) .. text
	elseif p then
		local age = GetTime() - (p.at or 0)
		text = T("%s %s，挂 %s 的话，卖掉到手 %s 一个。"):format(age > OLD and T("%d 分钟前读到的最低价是"):format(math.ceil(age / 60)) or T("现在最低"),
			Coins(p.price), Coins(math.max(1, p.price - 1)), Coins(Proceeds(p.price))) .. text
	end
	Core.Say(T("%s 放进出售页了。"):format(s.label) .. text)
end
function Scanner.OnSellSearch(event, arg)
	local key = event == "ITEM_SEARCH_RESULTS_UPDATED" and type(arg) == "table" and arg or nil
	local id = selling.id
	if not (key and key.itemID == id or event == "COMMODITY_SEARCH_RESULTS_UPDATED" and arg == id) then return end
	local ok, low = pcall(Lowest, id, key, GetTime())
	if ok and low and prices[id] then prices[id].price, prices[id].qty, prices[id].at = low.price, low.qty, low.at end
	local okt, others = pcall(Tiers, id, key, math.huge)      -- the player's own left out
	Advise(ok and not low, ok and low and okt and not (others[1] and others[1][1] <= low.price))
end

-- "sell": puts the item into Blizzard's sell page, as a right click in the bags does. Price and posting are the player's.
local function Sell(r)
	local ah = _G.AuctionHouseFrame
	if buying or not (r and type(ah) == "table" and Core.AuctionHouseShown()) then return end
	local name, link = Name(r.id)
	local label = link or Core.Plain(name)
	if Shown(ah.BuyDialog) then return Core.Say(T("先关掉购买确认框，再点卖。")) end
	if Shown(_G.AuctionHouseMultisellProgressFrame) then return Core.Say(T("正在上架，等它完成再点。")) end
	local ok, at = pcall(InBags, r.id)
	if not (ok and at) then return Core.Say(T("背包里没有能上架的 %s。"):format(label)) end
	local s = { id = r.id, label = label }
	selling = s                           -- its search may be answered from now on
	pcall(ah.SetPostItem, ah, at)
	for _, k in ipairs({ "CommoditiesSellFrame", "ItemSellFrame" }) do
		local f = ah[k]
		local got, item = pcall(function() return f:GetItem() end)
		if got and item == at then
			return C_Timer.After(SELL_WAIT, function() if selling == s then Advise() end end)
		end
	end
	if selling == s then selling = nil end
	Core.Say(T("%s 没放进出售页：再点一次，或者打开出售页，右键点背包里的它。"):format(label))
end

local function RowTooltip(row)
	local r = row.item
	if not r then return end
	local p, l, f = r.p, r.line, r.f
	GameTooltip:SetOwner(row, "ANCHOR_RIGHT")
	if not (GameTooltip.SetItemByID and pcall(GameTooltip.SetItemByID, GameTooltip, r.id)) then GameTooltip_SetTitle(GameTooltip, (Name(r.id))) end
	local function add(text, cr, cg, cb) GameTooltip:AddLine(text, cr or 1, cg or 1, cb or 1, true) end
	GameTooltip:AddLine(" ")
	local age = GetTime() - (p.at or 0)
	add(T("现价 %s，在售 %d 个"):format(Coins(p.price), p.qty) .. (age > OLD and T("（%s前读的）"):format(age < 60 and T("%d 秒"):format(age) or T("%d 分钟"):format(age / 60)) or "") .. (p.was and p.was ~= p.price and T("（上一轮 %s）"):format(Coins(p.was)) or ""))
	if l.usual then
		add(T("平时 %s（14 天均价）"):format(Coins(l.usual)) .. (l.lo and l.hi and T("，30 天里 %s 到 %s"):format(Coins(l.lo), Coins(l.hi)) or ""))
	end
	if l.sold then add(T("每天约卖出 %s 个"):format(Count(l.sold)) .. (l.rate and T("；全区平均挂出去约 %d%% 能卖掉"):format(l.rate) or "")) end
	add(T("最高收价 %s：按 %s 卖出，扣手续费净赚 30%%。一次最多收 %d 个"):format(Coins(l.ceiling), Coins(math.floor(l.ref * (1 - HAGGLE))), l.cap))
	if f and f.kind == "lot" then
		add(T("低价的 %d 个共约 %s，买下后挂 %s，约赚 %s"):format(f.units, Coins(f.cost), Coins(f.sell), Coins(f.profit)), 0.25, 1, 0.25)
	elseif f and f.kind == "small" then
		add(T("低价的 %d 个共约 %s，全买下来约赚 %s，不超过 %s，所以不提示"):format(f.units, Coins(f.cost), Coins(f.profit), Coins(MIN_PROFIT)), 0.7, 0.7, 0.7)
	elseif f and f.kind == "stray" then
		add(T("低价的太少，后面几档离得近：买下再挂，赚不到 30%。"), 0.7, 0.7, 0.7)
	end
	if taken[r.id] then add(T("这次登录用按钮买过 %d 个"):format(taken[r.id]), 0.7, 0.7, 0.7) end
	if view == "sell" and l.high then
		add(T("卖价参考 %s：14 天均价和长期均价里高的那个，现价高出 %d%% 以上算值得卖"):format(Coins(l.high), SELL_OK * 100))
	end
	if r.over and r.over >= 1 + SELL_OK or r.held and r.held > 0 then
		add(T("想卖就挂 %s，卖掉到手 %s 一个"):format(Coins(math.max(1, p.price - 1)), Coins(Proceeds(p.price))), 0.4, 0.8, 1)
	end
	add(view ~= "sell" and T("点这一行打开暴雪的购买页。") or r.held > 0 and T("点这一行，把它放进暴雪的出售页。") or T("背包里没有这件物品。"), 0.7, 0.7, 0.7)
	GameTooltip:Show()
end

local function BuyTooltip(self)
	local r = self:GetParent().item
	local f = r and r.f
	if buying and r and buying.id == r.id then
		if buying.state ~= "confirm" then return end
		GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
		GameTooltip_SetTitle(GameTooltip, T("确认买 %d 个，共 %s"):format(buying.units, Coins(buying.total)))
		GameTooltip:AddLine(T("这是服务器现在的总价，点一下就付款。"), 1, 1, 1, true)
		return GameTooltip:Show()
	end
	if view == "sell" then return RowTooltip(self:GetParent()) end
	if not (f and f.kind == "lot") then return end
	GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
	GameTooltip_SetTitle(GameTooltip, T("买 %d 个，共约 %s"):format(f.units, Coins(f.cost)))
	local age = GetTime() - f.at
	if age > LIVE_LATER + LIVE then GameTooltip:AddLine(T("这个价格是 %d 秒前读的，可能已经被买走了。"):format(age), 1, 0.6, 0.2, true) end
	GameTooltip:AddLine(f.cost > ONE_CLICK and T("一笔超过 %s：点一下问服务器总价，再点 [确认] 才买。"):format(Coins(ONE_CLICK))
		or Saved().twoClicks and T("点一下问服务器总价，再点 [确认] 才买。")
		or T("点一下就买。总价比这里高的话，会停下来让你再点 [确认]。"), 1, 1, 1, true)
	GameTooltip:AddLine(T("超过最高收价（%s 一个），或者整批赚不到 %s 了，就不买。"):format(Coins(r.line.ceiling), Coins(MIN_PROFIT)), 0.7, 0.7, 0.7, true)
	GameTooltip:Show()
end

-- a tooltip that is open while its row changes would go on showing the old total
local function Redraw(row)
	local buy = GameTooltip:IsOwned(row.buy)
	if not buy and not GameTooltip:IsOwned(row) then return end
	GameTooltip:Hide()
	if buy then BuyTooltip(row.buy) else RowTooltip(row) end
end

local function AskDSH()
	local AP, items = ns.AuctionPanel, {}
	for _, id in ipairs(ns.Watchlist and ns.Watchlist.ids or {}) do
		if prices[id] then items[#items + 1] = { id, prices[id].price, prices[id].qty } end
	end
	if #items == 0 then return Core.Say(T("还没读到价格，等第一轮扫完再问。")) end
	Core:AskLive(AP.QUESTION, { items = items, listed = #ns.Watchlist.ids })
end

local function Text(parent, font, x, y, width, justify)
	local fs = parent:CreateFontString(nil, "OVERLAY", font)
	fs:SetPoint("TOPLEFT", x, y)
	if width then fs:SetWidth(width) end
	fs:SetJustifyH(justify or "LEFT")
	fs:SetWordWrap(false)
	return fs
end

local function MakePanel()
	local ah = AuctionHouseFrame
	local f = CreateFrame("Frame", nil, ah, "BackdropTemplate")
	f:SetSize(600, 116 + ROWS * 20)
	f:SetFrameStrata("HIGH")
	f:SetClampedToScreen(true)
	f:EnableMouse(true)
	f:SetMovable(true)
	f:RegisterForDrag("LeftButton")
	f:SetScript("OnDragStart", f.StartMoving)
	f:SetScript("OnDragStop", function(self)
		self:StopMovingOrSizing()
		local point, _, rel, x, y = self:GetPoint()
		Saved().pos = { point, rel, x, y }
	end)
	f:SetBackdrop({ bgFile = "Interface\\Tooltips\\UI-Tooltip-Background", edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border",
		tile = true, tileSize = 16, edgeSize = 16, insets = { left = 4, right = 4, top = 4, bottom = 4 } })
	f:SetBackdropColor(0, 0, 0, 0.92)
	local pos = Saved().pos
	if type(pos) == "table" and not pcall(f.SetPoint, f, pos[1], UIParent, pos[2], pos[3], pos[4]) then pos = nil end
	if type(pos) ~= "table" then f:SetPoint("TOPLEFT", ah, "TOPRIGHT", 6, 0) end

	f.title = Text(f, "GameFontNormal", 12, -10)
	f.status = Text(f, "GameFontHighlightSmall", 90, -12, 470)
	local close = CreateFrame("Button", nil, f, "UIPanelCloseButton")
	close:SetPoint("TOPRIGHT", 0, 0)
	close:SetScript("OnClick", function() Scanner.Stop(T("盯盘停了。")) end)
	f.tabs = {}
	for i, which in ipairs({ "buy", "sell" }) do
		local tab = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
		tab:SetSize(100, 20)
		tab:SetPoint("TOPLEFT", 10 + (i - 1) * 104, -32)
		tab:SetScript("OnClick", function() view, offset = which, 0 Scanner.Refresh(true) end)
		f.tabs[which] = tab
	end
	f.only = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
	f.only:SetSize(100, 20)
	f.only:SetPoint("TOPLEFT", 218, -32)
	f.only:SetScript("OnClick", function()
		only, offset = only == nil and "use" or only == "use" and "rest" or nil, 0
		Scanner.Refresh(true)
	end)
	f.range = Text(f, "GameFontDisableSmall", 324, -36, 260, "RIGHT")
	f.item = Text(f, "GameFontDisableSmall", 34, -58)
	f.price = Text(f, "GameFontDisableSmall", 176, -58, 58, "RIGHT")
	f.second = Text(f, "GameFontDisableSmall", 238, -58, 58, "RIGHT")
	f.third = Text(f, "GameFontDisableSmall", 296, -58, 62, "RIGHT")      -- a little wider than the column: "Max price"
	f.sold = Text(f, "GameFontDisableSmall", 358, -58, 44, "RIGHT")
	f.week = Text(f, "GameFontDisableSmall", 406, -58, 38, "RIGHT")
	f:EnableMouseWheel(true)
	f:SetScript("OnMouseWheel", function(_, delta) offset = offset - delta * 3 Scanner.Refresh(true) end)

	f.rows = {}
	for i = 1, ROWS do
		local row = CreateFrame("Button", nil, f)
		row:SetSize(584, 20)
		row:SetPoint("TOPLEFT", 8, -54 - i * 20)
		row:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
		row.icon = row:CreateTexture(nil, "ARTWORK")
		row.icon:SetSize(16, 16)
		row.icon:SetPoint("LEFT", 4, 0)
		row.name = Text(row, "GameFontHighlightSmall", 26, -4, 140)
		row.price = Text(row, "GameFontHighlightSmall", 168, -4, 58, "RIGHT")
		row.usual = Text(row, "GameFontHighlightSmall", 230, -4, 58, "RIGHT")
		row.ceiling = Text(row, "GameFontNormalSmall", 292, -4, 58, "RIGHT")     -- "sell": what one unit brings
		row.sold = Text(row, "GameFontHighlightSmall", 354, -4, 40, "RIGHT")
		row.trend = Text(row, "GameFontHighlightSmall", 398, -4, 38, "RIGHT")
		row.note = Text(row, "GameFontHighlightSmall", 444, -4, 138)
		row.buy = CreateFrame("Button", nil, row, "UIPanelButtonTemplate")
		row.buy:SetSize(68, 19)
		row.buy:SetPoint("RIGHT", 0, 0)
		row.buy:SetNormalFontObject("GameFontNormalSmall")
		row.buy:SetHighlightFontObject("GameFontHighlightSmall")
		row.buy:SetDisabledFontObject("GameFontDisableSmall")
		row.buy:SetScript("OnClick", function()
			local r = row.item
			if view == "sell" and not (buying and r and buying.id == r.id) then return Sell(r) end
			ClickBuy(r, row.since)
		end)
		row.buy:SetScript("OnEnter", BuyTooltip)
		row.buy:SetScript("OnLeave", function() GameTooltip:Hide() end)
		row:SetScript("OnClick", function(self)
			if not self.item then return end
			if view == "sell" then Sell(self.item) else Open(self.item.id) end
		end)
		row:SetScript("OnEnter", RowTooltip)
		row:SetScript("OnLeave", function() GameTooltip:Hide() end)
		f.rows[i] = row
	end
	local ask = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
	ask:SetSize(80, 20)
	ask:SetPoint("BOTTOMRIGHT", -10, 10)
	ask:SetScript("OnClick", AskDSH)
	local index = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
	index:SetSize(80, 20)
	index:SetPoint("RIGHT", ask, "LEFT", -4, 0)
	index:SetScript("OnClick", function() Core.commands.index() end)
	f.ask, f.index = ask, index
	f.source = f:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
	f.source:SetPoint("BOTTOMLEFT", 12, 10)
	f.source:SetWidth(396)                      -- the buttons are to its right
	f.source:SetJustifyH("LEFT")
	panel = f
	return f
end

-- the texts that stay the same while the language does; the rest is Refresh's
local function Labels()
	if button then button:SetText(on and T("停止盯盘") or T("DSH 盯盘")) end
	local f = panel
	if not f then return end
	f.title:SetText(T("|cff66ccffDSH 盯盘|r"))
	f.item:SetText(T("物品"))
	f.price:SetText(T("现价"))
	f.sold:SetText(T("日销"))
	f.week:SetText(T("7 天"))
	f.ask:SetText(T("问 DSH"))
	f.index:SetText(T("大盘曲线"))
end
function Scanner.OnLanguage()
	Labels()
	Scanner.Refresh(true)
end

function Scanner.ShowPanel()
	(panel or MakePanel()):Show()
	Labels()
	Scanner.Refresh(true)
end

local SOURCES = { U = { "Data by Umbral Market", "https://umbralmarket.com/forever" }, F = { "Forever AH", "https://forever-ah.com" } }

-- the pages, the list and the footer
local function Draw(now)
	unnamed = false
	local list, lots, high = Listed(view)
	offset = math.max(0, math.min(offset, #list - ROWS))
	panel.tabs.buy:SetText(lots > 0 and T("收（%d 笔）"):format(lots) or T("收"))
	panel.tabs.sell:SetText(high > 0 and T("卖（%d 种高）"):format(high) or T("卖"))
	panel.tabs.buy:SetEnabled(view ~= "buy")
	panel.tabs.sell:SetEnabled(view ~= "sell")
	panel.only:SetText(only == "use" and T("只看消耗品") or only == "rest" and T("只看其他") or T("看全部"))
	panel.second:SetText(view == "sell" and T("参考价") or T("平时"))
	panel.third:SetText(view == "sell" and T("到手") or T("最高收价"))
	panel.range:SetText(#list > ROWS and T("%d-%d，共 %d 种 · 滚轮翻看"):format(offset + 1, offset + ROWS, #list) or "")
	local first                               -- the first row that can be bought: the key's (PressKey)
	for i, row in ipairs(panel.rows) do
		local r = list[offset + i]
		-- since when the row shows this item and this offer (Buy: SETTLE)
		local lot = view == "buy" and r and r.f and r.f.kind == "lot" and not Waiting(r.id) and r.f
		local shows = r and r.id .. (lot and (":%d:%d"):format(lot.units, lot.cost) or "")
		if shows ~= row.shows then row.shows, row.since = shows, now end
		row.item = r
		row:SetShown(r ~= nil)
		if r then
			local ok, icon = pcall(C_Item.GetItemIconByID, r.id)
			row.icon:SetTexture(ok and icon or 134400)
			local name, link = Name(r.id)
			if not link then unnamed = true end
			local fell = r.p.was and r.p.price < r.p.was * 0.99
			row.name:SetText(name)
			row.price:SetText(fell and "|cff40ff40" .. Coins(r.p.price) .. "|r" or Coins(r.p.price))   -- green: cheaper than a round ago
			local usual = view == "sell" and r.line.high or r.line.usual      -- "sell": what `over` is measured against
			row.usual:SetText(usual and Coins(usual) or "")
			row.ceiling:SetText(Coins(view == "sell" and Proceeds(r.p.price) or r.line.ceiling))
			row.sold:SetText(r.line.sold and Count(r.line.sold) or "")
			row.trend:SetText(Trend(r.line.trend))
			row.note:SetText(Note(r))
			local mine = buying and buying.id == r.id
			local offer = view == "buy" and r.f and r.f.kind == "lot" and not r.f.gear and not Waiting(r.id)
			local held = view == "sell" and r.held > 0
			first = first or offer and row or nil
			row.buy:SetShown(mine or offer or held or false)
			row.buy:SetText(mine and (buying.state == "confirm" and T("确认") or "…") or offer and T("买 %d 个"):format(r.f.units) or held and T("卖 %d 个"):format(r.held) or "")
			row.buy:SetEnabled(not buying or mine and buying.state == "confirm" or false)
		end
		Redraw(row)
	end
	panel.first = first
	local target = buying and "buying" or first and first.item.id or nil
	if target ~= panel.target then panel.target, panel.targetAt = target, now end
	local from = SOURCES[linesFrom] or SOURCES.U
	local hours = linesOf and math.max(0, (time() - linesOf) / 3600) or 0
	panel.source:SetText(lines and T("参考价：%s%s（%s）\n%s"):format(linesHouse ~= "" and Core.House(linesHouse) .. " · " or "", from[1], hours < 1 and T("1 小时内的") or T("%d 小时前的"):format(hours), from[2]) or "")
end

-- with `all` the list too; then the status line
function Scanner.Refresh(all)
	if not (on and panel) then return end
	local now = GetTime()
	if all then Draw(now) end
	local status, key = nil, not InCombatLockdown() and Scanner.KeyText() or nil     -- in combat the key does its usual thing
	if buying then
		local what = ("%s × %d"):format((Name(buying.id)), buying.units)
		status = buying.state == "confirm" and T("%s 现在共 %s，再点 [确认]%s 才买"):format(what, Coins(buying.total), key and T("（或按 %s）"):format(key) or "")
			or buying.state == "paying" and T("正在购买 %s…"):format(what) or T("正在问服务器 %s 的总价…"):format(what)
	elseif not lines then status = T("正在向 DSH 要参考价…")
	elseif holding then status = holding
	elseif phase == "browse" then status = T("正在查价…")
	elseif phase == "check" then status = T("正在数低价件数…")
	elseif #batches > 0 then status = T("正在查价…")
	elseif rounds == 0 then status = T("正在加载物品资料…")
	else status = T("第 %d 轮 · 读到 %d/%d 种 · %d 秒后再查"):format(rounds, Scanner.PriceCount(), #Ids(), math.max(0, math.ceil(nextAt - now))) end
	if key and not buying and view == "buy" and panel.first then status = T("按 %s 买 %s · %s"):format(key, (Name(panel.first.item.id)), status) end
	panel.status:SetText(status)
end

-- made with the "DSH 买卖" button (AuctionPanel.lua), to its left
function Scanner.MakeButton(frame, beside)
	if button then return end
	button = CreateFrame("Button", nil, frame, "UIPanelButtonTemplate")
	button:SetSize(100, 22)
	Labels()
	button:SetPoint("RIGHT", beside, "LEFT", -4, 0)
	button:SetScript("OnClick", function()
		local ok, err = pcall(Scanner.Toggle)
		if not ok then Scanner.Stop() Core.Say(T("盯盘出错：") .. Core.Plain(err)) end
	end)
	button:SetScript("OnEnter", function(self)
		GameTooltip:SetOwner(self, "ANCHOR_TOP")
		GameTooltip_SetTitle(GameTooltip, T("DSH 盯盘"))
		GameTooltip:AddLine(T("每 15 秒左右查一遍常用物品的现价，整批能赚 1 金以上就提醒你。再点一次或关掉拍卖行就停。"), 1, 1, 1, true)
		GameTooltip:AddLine(T("扫描只读价格；只有你点面板里的 [买]，或者按你自己设的购买快捷键，才会买。扫描时不调用 AI。"), 0.7, 0.7, 0.7, true)
		GameTooltip:Show()
	end)
	button:SetScript("OnLeave", function() GameTooltip:Hide() end)
end

-- ---- /dshc scan [on | off | sound | add <item> | del <item>] ----
Core.commands.scan = function(rest)
	local word, arg = strtrim(rest or ""):match("^(%S*)%s*(.-)$")
	word = word:lower()
	local db = Saved()
	if word == "on" then return Scanner.Start() end
	if word == "off" then return Scanner.Stop(T("盯盘停了。")) end
	if word == "sound" then
		Scanner.SetSound(not Scanner.SoundOn())
		return Core.Say(db.quiet and T("盯盘提醒的声音关了。") or T("盯盘提醒的声音开了。"))
	end
	if word == "add" or word == "del" then
		local id = tonumber(arg:match("|Hitem:(%d+)") or arg:match("^(%d+)$"))
		if not id then return Core.Say(T("用法：/dshc scan %s 后面按住 Shift 点物品放进链接（或者填物品 ID）。"):format(word)) end
		local at
		for i, x in ipairs(db.extra) do if x == id then at = i end end
		local name, link = Name(id)
		local label = link or Core.Plain(name)
		if word == "del" then
			if not at then return Core.Say(T("%s 不在你加的盯盘物品里。"):format(label)) end
			table.remove(db.extra, at)
			return Core.Say(T("不再盯 %s。"):format(label))
		end
		if at then return Core.Say(T("%s 已经在盯了。"):format(label)) end
		if #db.extra >= EXTRA_MAX then return Core.Say(T("自己加的物品最多 %d 种，先用 /dshc scan del 去掉一种。"):format(EXTRA_MAX)) end
		db.extra[#db.extra + 1] = id
		askAt = 0         -- its line is not among the ones we have
		if on then LoadItems() end
		return Core.Say(T("盯盘加上了 %s。成交太少的物品算不出最高收价，不会列出来。"):format(label))
	end
	Core.Say(T("盯盘：%s · 盯 %d 种（你自己加的 %d 种）"):format(on and T("正在扫，已扫 %d 轮，上一轮读到 %d 种"):format(rounds, Scanner.PriceCount()) or T("没开"),
		#Ids(), #db.extra))
	Core.Say(T("/dshc scan on|off 开关（在拍卖行里） · /dshc scan sound 开关声音 · /dshc scan add 或 del 加物品链接，增减要盯的物品"))
	Core.Say(T("声音和购买快捷键也在菜单里：点 DSH 按钮 › 盯盘：声音和快捷键"))
end

function Scanner.PriceCount()
	local n = 0
	for _ in pairs(prices) do n = n + 1 end
	return n
end
