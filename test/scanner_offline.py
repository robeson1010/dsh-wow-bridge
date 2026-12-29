"""Offline test of the AH watch (addon/DSHChat/Scanner.lua): the real bridge in echo mode gives the price lines, the
auction house is a mock. Run:  py -3.12 test/scanner_offline.py
"""
import base64
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_offline as base  # noqa: E402

base.PIPE = 'DSHBridgeTestScan'     # may run next to e2e_offline.py
ROOT = base.ROOT

MOCK = '''
  local MT = getmetatable(CreateFrame("Frame"))
  function MT:CreateTexture() return CreateFrame("Texture") end
  function MT:CreateFontString() return CreateFrame("FontString") end
  function MT:IsEventRegistered(e) return self.events and self.events[e] == true or false end
  function MT:UnregisterEvent(e) if self.events then self.events[e] = nil end end
  function MT:UnregisterAllEvents() self.events = {} end
  -- timers that honour their delay (the shared mock runs every timer on the next tick: the watch reschedules itself)
  DELAYED = {}
  C_Timer.After = function(d, fn) DELAYED[#DELAYED + 1] = { at = GetTime() + d, fn = fn } end
  function RUN_DUE()
    local due, rest = {}, {}
    for _, t in ipairs(DELAYED) do table.insert(t.at <= GetTime() and due or rest, t) end
    DELAYED = rest
    for _, t in ipairs(due) do t.fn() end
  end
  SOUNDS = 0
  function PlaySound() SOUNDS = SOUNDS + 1 end
  function hooksecurefunc(t, k, post) local orig = t[k] t[k] = function(...) local r = { orig(...) } post(...) return unpack(r) end end
  ROUNDS, CHECKED, SELECTED, READY, FORBIDDEN, BUYS, MONEY = {}, {}, {}, true, {}, {}, 1e9
  function GetMoney() return MONEY end
  date = function(f) return f end
  function CLICK(b) CLICKING = true b.scripts.OnClick(b) CLICKING = false end
  TIERS = {}
  C_AuctionHouse = setmetatable({
    MakeItemKey = function(id) return { itemID = id, itemLevel = 0, itemSuffix = 0, battlePetSpeciesID = 0 } end,
    GetItemKeyInfo = function() return { isCommodity = true } end,
    HasFullBrowseResults = function() return FULL ~= false end,
    RequestMoreBrowseResults = function() MORE = (MORE or 0) + 1 end,
    GetBrowseResults = function() return BROWSE or {} end,
    IsThrottledMessageSystemReady = function() return READY end,
    SearchForItemKeys = function(keys, sorts) assert(type(sorts) == "table") ROUNDS[#ROUNDS + 1] = #keys end,
    SendSearchQuery = function(key, sorts, own) assert(type(sorts) == "table" and own == false) CHECKED[#CHECKED + 1] = key.itemID end,
    SendBrowseQuery = function() end, SearchForFavorites = function() end, SendSellSearchQuery = function() end,
    GetNumCommoditySearchResults = function(id) return #(TIERS[id] or {}) end,
    GetCommoditySearchResultInfo = function(id, i) local t = TIERS[id][i] return { unitPrice = t[1], quantity = t[2], numOwnerItems = t[3] or 0 } end,
    -- buying: noted in BUYS; the server's answers are fired by the test
    StartCommoditiesPurchase = function(id, n) assert(CLICKING, "needs a click") BUYS[#BUYS + 1] = ("start %d %d"):format(id, n) end,
    ConfirmCommoditiesPurchase = function(id, n)
      if NEEDS_CLICK and not CLICKING then return FIRE("ADDON_ACTION_FORBIDDEN", "DSHChat", "ConfirmCommoditiesPurchase()") end
      BUYS[#BUYS + 1] = ("pay %d %d"):format(id, n)
    end,
    CancelCommoditiesPurchase = function() BUYS[#BUYS + 1] = "cancel" end,
  }, { __index = function(_, k) FORBIDDEN[#FORBIDDEN + 1] = k end })    -- anything else (buying, posting) is noted
  AuctionHouseFrame = CreateFrame("Frame")
  AuctionHouseFrame.shown = true
  function AuctionHouseFrame:SelectBrowseResult(r) SELECTED[#SELECTED + 1] = { r.itemKey.itemID, r.minPrice } end
  BUYTAB = CreateFrame("Frame")
  AuctionHouseFrame.BrowseResultsFrame = BUYTAB
  for _, e in ipairs({ "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED", "AUCTION_HOUSE_BROWSE_RESULTS_ADDED", "AUCTION_HOUSE_BROWSE_FAILURE" }) do BUYTAB:RegisterEvent(e) end
  function GetCurrentKeyBoardFocus() return FOCUS end
  function FIRE(event, ...) for _, f in ipairs(FRAMES) do if f.events and f.events[event] and f.scripts.OnEvent and f ~= BUYTAB then f.scripts.OnEvent(f, event, ...) end end end
  function BUTTON(text) for _, f in ipairs(FRAMES) do if f.kind == "Button" and f.text == text then return f end end end
'''

TIP = b'''TIP = {} GameTooltip.Show = function() end
  GameTooltip.SetOwner = function(_, f) OWNER, TIP = f, {} end
  GameTooltip.Hide = function() OWNER = nil TIP = {} end
  GameTooltip.IsOwned = function(_, f) return OWNER == f end
  function GameTooltip_SetTitle(_, t) TIP[#TIP + 1] = t end
  GameTooltip.AddLine = function(_, t) TIP[#TIP + 1] = t end'''


def judge_cases():
    """random listings judged by foreverah.js lotFromLadder: Scanner.Judge must agree"""
    js = '''
      const { lotFromLadder, netOf, ROI_NEAR, cheapUnits, lotCap } = await import(process.argv[1]);
      let s = 7; const rnd = (n) => (s = (s * 48271) % 2147483647) % n;
      const out = [];
      for (let c = 0; c < 400; c++) {
        const ref = 200 + rnd(300000), sold = 2 + rnd(400);
        const a = { buyRef: ref, sold, ceiling: Math.floor(netOf(ref) / (1 + ROI_NEAR)) };
        const rows = []; let p = Math.floor(ref * (0.35 + rnd(40) / 100));
        for (let i = 0, n = 1 + rnd(9); i < n; i++) { rows.push({ unit_buyout: p, quantity: 1 + rnd(60), count: 1 }); if (rnd(4)) p += 1 + rnd(Math.ceil(ref * 0.15)); }
        const lot = lotFromLadder({ rows }, a);
        out.push({ line: { ref, ceiling: a.ceiling, cap: lotCap(a) }, tiers: rows.map((r) => [r.unit_buyout, r.quantity]),
          lot: lot && { units: lot.units, cost: lot.cost, profit: lot.profit, high: lot.high, sell: lot.sell }, cheap: cheapUnits({ rows }, a) });
      }
      console.log(JSON.stringify(out));'''
    url = 'file:///' + os.path.join(ROOT, 'dsh-web', 'foreverah.js').replace('\\', '/')
    r = subprocess.run(['node', '--input-type=module', '-e', js, url], capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def main():
    h = base.Harness()
    ok = True
    try:
        g, c = h.g, h.client
        h.lua.execute(MOCK.encode('utf-8'))
        h.lua.execute(TIP)
        S = h.ns.Scanner
        consumables = h.ns.Watchlist.consumables
        h.ns.Watchlist.consumables = None      # the first groups: only the common items, one search a round; group 10 has all
        chat = lambda needle: [l for l in c.chat if needle in l]
        texts = lambda: [f.text.decode() for f in g.FRAMES.values() if isinstance(f.text, bytes)]
        sent = []                       # what went up, decoded
        real_flush = h.flush_voice

        def flush():
            for t in c.spoken:
                sent.append(json.loads(base64.b64decode(t.split(':', 3)[3]).decode('utf-8')))
            real_flush()
        h.flush_voice = flush

        def tick(seconds):
            for _ in range(max(1, round(seconds / 0.25))):
                c.clock += 0.25
                g.RUN_DUE()
                h.driver.scripts[b'OnUpdate'](h.driver, 0.25)
                flush()
        h.tick = tick
        muted = lambda: not g.BUYTAB.events[b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED']

        def results(*rows, only=False):
            # the other items of the list far above any line; only=True: the batch search leaves them out
            if not only:
                given = {r[0] for r in rows}
                rows += tuple((i, 10**9, 1) for i in h.ns.Watchlist.ids.values() if i not in given)
            g.BROWSE = h.lua.eval('{' + ','.join('{ itemKey = { itemID = %d }, minPrice = %d, totalQuantity = %d }' % r for r in rows) + '}')
            g.FIRE(b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED')

        def until(cond, seconds, what):
            for _ in range(int(seconds / 0.25)):
                if cond():
                    return
                h.tick(0.25)
            raise AssertionError(f'{what}; chat: {c.chat[-4:]}')

        def answered(what):                  # the bridge is a real process: it needs real time, not only the game's clock
            for _ in range(200):
                if muted():
                    return
                h.tick(0.1)
                time.sleep(0.05)
            raise AssertionError(f'{what}; chat: {c.chat[-4:]}')

        # 1. the button next to DSH 买卖; a click starts it, the lines come from the bridge without an AI question
        watcher = next(f for f in g.FRAMES.values() if f.events and f.events[b'AUCTION_HOUSE_SHOW'] and not f.events[b'PLAYER_LOGIN'])
        watcher.scripts[b'OnEvent'](watcher, b'ADDON_LOADED', b'Blizzard_AuctionHouseUI')
        h.tick(0.1)
        btn = g.BUTTON('DSH 盯盘'.encode())
        assert btn is not None and g.BUTTON('DSH 买卖'.encode()) is not None
        h.tick(3)
        assert len(g.ROUNDS) == 0 and not S.Running(), 'never starts on its own'
        btn.scripts[b'OnClick'](btn)
        assert S.Running() and btn.text.decode() == '停止盯盘'
        answered('the first lines')
        watch_ids = list(h.ns.Watchlist.ids.values())
        assert [r['type'] for r in sent] == ['watch'] and not sent[0].get('ids'), sent
        assert len(g.ROUNDS) == 1 and g.ROUNDS[1] == len(watch_ids) and muted(), 'one batch search, the Buy tab does not hear it'
        print('OK  button starts the watch; lines asked once, first round is one batch search')

        # 2. a find: tiers read (own listings left out), announced once with a sound, then again only when cheaper
        g.TIERS[12360] = h.lua.eval('{ { 150000, 10, 2 }, { 155000, 15 }, { 155000, 5 }, { 230000, 5 }, { 240000, 90 } }')
        results((12360, 150000, 125), (8170, 900, 5000), (99999, 1, 1))
        h.tick(1)
        assert not muted() and list(g.CHECKED.values()) == [12360], (muted(), list(g.CHECKED.values()))
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', 8170)
        assert not chat('可以收'), 'another item\'s results are not ours'
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', 12360)
        line = chat('可以收')
        assert len(line) == 1 and '× 28' in line[0] and '不超过 15金50银' in line[0] and '约 430金' in line[0] and '约赚 151金20银' in line[0], line
        assert g.SOUNDS == 1
        row = next(f for f in g.FRAMES.values() if f.item and f.item.id == 12360)
        assert '赚 151金|r' in row.note.text.decode() and row.ceiling.text.decode() == '16金31银', row.note.text.decode()
        assert row.buy.text.decode() == '买 28 个' and row.buy.shown and len(g.BUYS) == 0
        assert [getattr(row, k).text.decode() for k in ('price', 'usual', 'sold')] == ['15金', '24金', '152'] and '-11%' in row.trend.text.decode()
        second = next(f for f in g.FRAMES.values() if f.item and f.item.id == 8170)
        assert '还高 4%' in second.note.text.decode() and not second.buy.shown, second.note.text.decode()
        assert second.usual.text.decode() == '' and second.sold.text.decode() == '', 'numbers DSH did not send stay empty'
        until(lambda: len(g.ROUNDS) == 2, 40, 'the second round comes by itself')
        results((12360, 150000, 125), (8170, 900, 5000))
        h.tick(2)
        assert len(g.CHECKED) == 1, 'an unchanged find is not read again at once'
        until(lambda: len(g.ROUNDS) == 3, 40, 'third round')
        g.TIERS[12360] = h.lua.eval('{ { 140000, 8 }, { 155000, 20 }, { 230000, 5 } }')
        results((12360, 140000, 120))
        until(lambda: len(g.CHECKED) == 2, 3, 'changed: read again')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', 12360)
        assert len(chat('可以收')) == 2 and g.SOUNDS == 2, 'cheaper: said again'
        assert len(sent) == 1, 'rounds send nothing to DSH'
        print('OK  finds: tiers counted without the own listings, announced once, again when cheaper; no request per round')

        # 3. a click on the row opens Blizzard's page (the player's search: ours pauses)
        row.scripts[b'OnClick'](row)
        assert [list(x.values()) for x in g.SELECTED.values()] == [[12360, 140000]]
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 40, 'next round')
        g.C_AuctionHouse.SendBrowseQuery()
        assert not muted(), 'the player searches during our round: the Buy tab hears again at once'
        g.BROWSE = h.lua.eval('{ { itemKey = { itemID = 8170 }, minPrice = 1, totalQuantity = 1 } }')
        g.FIRE(b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED')
        h.tick(30)
        assert len(g.ROUNDS) == n + 1 and len(g.CHECKED) == 2, 'their results are not taken for ours, and we wait'
        g.FOCUS = h.lua.table()
        h.tick(40)
        assert len(g.ROUNDS) == n + 1, 'typing or buying: paused'
        g.FOCUS = None
        g.AuctionHouseFrame.CommoditiesBuyFrame = h.lua.eval('{ IsShown = function() return true end }')
        h.tick(5)
        assert len(g.ROUNDS) == n + 1, 'a buy page is open: paused'
        g.AuctionHouseFrame.CommoditiesBuyFrame = None
        g.READY = False
        h.tick(5)
        assert len(g.ROUNDS) == n + 1, 'the client is not ready for a search'
        g.READY = True
        h.tick(1)
        assert len(g.ROUNDS) == n + 2
        print('OK  gives way: the player\'s search, buying or typing, the client\'s throttle; a row opens the buy page')

        # 4. no answers: three tries, then it stops; the AH closes: it stops
        until(lambda: not S.Running(), 60, 'three searches without an answer')
        assert chat('连续 3 次没读到价格') and not muted() and btn.text.decode() == 'DSH 盯盘'
        c.chat.clear()
        btn.scripts[b'OnClick'](btn)
        h.tick(0.1)
        assert S.Running() and not muted() and any('正在向 DSH 要参考价' in t for t in texts()), 'started again: nothing is judged by the old lines'
        answered('the new lines')
        assert len(sent) == 2, 'the server may have been changed meanwhile: asked anew'
        g.FIRE(b'AUCTION_HOUSE_CLOSED')
        assert not S.Running() and not muted() and chat('拍卖行关了')
        n = len(g.ROUNDS)
        h.tick(60)
        assert len(g.ROUNDS) == n, 'nothing runs after the stop'
        g.AuctionHouseFrame.shown = False
        btn.scripts[b'OnClick'](btn)
        assert not S.Running() and chat('先打开拍卖行')
        g.AuctionHouseFrame.shown = True
        print('OK  stops: no answers, auction house closed; a restart asks for the lines anew')

        # 5. the player's own items go up with the next request; errors from the plugin stop it with the reason
        cmd = lambda t: g.SlashCmdList[b'DSHC'](t.encode())
        cmd('scan add |cff1eff00|Hitem:13468::::|h[Black Lotus]|h|r')
        cmd('scan add 13468')
        assert list(g.DSHChatDB.ah.extra.values()) == [13468] and chat('已经在盯了')
        btn.scripts[b'OnClick'](btn)
        answered('the lines and the first round')
        assert sent[-1]['type'] == 'watch' and sent[-1]['ids'] == [13468] and g.ROUNDS[len(g.ROUNDS)] == len(set(watch_ids) | {13468}), sent[-1]
        cmd('scan del 13468')
        assert len(g.DSHChatDB.ah.extra) == 0
        cmd('scan sound')
        assert g.DSHChatDB.ah.quiet is True
        cmd('scan')
        assert chat('正在扫'), c.chat[-3:]
        S.OnLines(b'E1;busy')            # a failed refresh keeps the old lines
        h.tick(1)
        assert S.Running() and not any('正在向 DSH 要参考价' in t for t in texts())
        c.chat.clear()
        for house in ('美服 PvP 部落', '美服 PvP 部落', '欧服 PvP 联盟'):
            S.OnLines(('W1;U;%d;%s\n12360,229500,163156,75' % (g.time(), house)).encode())
            assert any(t.startswith(f'参考价：{house} · Data by Umbral Market') for t in texts()), texts()[-3:]
        assert len(chat('的参考价。不是你的服务器')) == 2, 'the player is told whose prices these are, once for each'
        S.OnLines('E2;盯盘只支持欧服和美服'.encode())
        h.tick(1)
        assert not S.Running() and chat('盯盘只支持欧服和美服'), 'a server without prices: the old lines are gone at once'
        c.clock += 4 * 3600
        btn.scripts[b'OnClick'](btn)
        S.OnLines('E1;两个来源都读不到'.encode())
        h.tick(0.1)
        assert not S.Running() and chat('两个来源都读不到'), 'lines too old and no new ones'
        assert len(g.FORBIDDEN) == 0, [x.decode() for x in g.FORBIDDEN.values()]
        print('OK  own items, sound switch, plugin errors; no buying or posting function was ever touched')

        # 5b. the items' data is loaded before the first round; what the batch search leaves out is searched one by one
        g.LOADED, g.ASKED = False, 0
        h.lua.execute(b'''C_Item = C_Item or {}
          C_Item.IsItemDataCachedByID = function() return LOADED end
          C_Item.RequestLoadItemDataByID = function() ASKED = ASKED + 1 end''')
        g.DSHChatDB.ah.quiet = None
        ids = watch_ids[:]
        def late_answers():              # the echo bridge's own answer to the last request comes first
            for _ in range(40):
                h.tick(0.25)
                __import__('time').sleep(0.02)
        late_answers()
        fixed, real_ask = [None], h.ns.Core.AskLines

        def ask(core, ids=None):         # from here on every start gets the lines this test gives, not the echo bridge's
            if fixed[0] is None:
                return real_ask(core, ids)
            g.C_Timer.After(0, lambda *_: S.OnLines(fixed[0]))
            return True
        h.ns.Core.AskLines = ask

        def raw(*rows):
            text = ('W1;U;%d' % g.time() + ''.join('\n' + r for r in rows)).encode()
            S.OnLines(text)
            return text

        def lines(*rows):
            fixed[0] = raw(*rows)
        a, b, x1, x2, x3 = 12360, *[i for i in ids if i != 12360][:4]
        lines(*[f'{i},229500,163156,75' for i in sorted({a, b, x1, x2, x3})])
        n, k = len(g.ROUNDS), len(g.CHECKED)
        c.chat.clear()
        btn.scripts[b'OnClick'](btn)
        assert g.ASKED >= len(ids)
        h.tick(4)
        assert len(g.ROUNDS) == n and any('正在加载物品资料' in t for t in texts()), 'waits for the data'
        g.LOADED = True
        h.tick(1)
        assert len(g.ROUNDS) == n + 1, 'loaded: goes on'
        results((b, 900000, 7), only=True)
        assert any(f'读到 1/{len(ids)} 种' in t for t in texts()), texts()
        left_out = sorted([a, x1, x2, x3])
        g.TIERS[a] = h.lua.eval('{ { 140000, 8 }, { 155000, 20 }, { 230000, 5 } }')
        for i in left_out:              # the ones without an answer: 8 seconds each, not counted as failures
            until(lambda: len(g.CHECKED) > k and g.CHECKED[len(g.CHECKED)] == i, 12, f'{i} is searched by itself')
            if i == a:
                g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert len(g.CHECKED) == k + 4 and S.Running() and len(chat('可以收')) == 1, (len(g.CHECKED) - k, c.chat[-3:])
        row = next(f for f in g.FRAMES.values() if f.item and f.item.id == a)
        assert row.price.text.decode() == '14金' and row.buy.text.decode() == '买 28 个', row.note.text.decode()
        until(lambda: len(g.ROUNDS) == n + 2, 45, 'the next round')
        results((b, 900000, 7), only=True)
        h.tick(9)
        assert g.CHECKED[k + 4 + left_out.index(a)] != a if len(g.CHECKED) > k + 4 + left_out.index(a) else True
        assert any(f'读到 2/{len(ids)} 种' in t for t in texts()) and len(chat('可以收')) == 1, 'kept on the list, not announced twice'
        before = list(g.CHECKED.values()).count(a)
        g.TIERS[a] = h.lua.eval('{ { 200000, 8 } }')
        for _ in range(8):              # two minutes later it is searched again: now too dear
            m = len(g.ROUNDS)
            until(lambda: len(g.ROUNDS) == m + 1, 60, 'rounds go on')
            results((b, 900000, 7), only=True)
            for _ in range(180):
                h.tick(0.25)
                if g.CHECKED[len(g.CHECKED)] == a and list(g.CHECKED.values()).count(a) > before:
                    break
                if len(g.ROUNDS) > m + 1:
                    break
            if list(g.CHECKED.values()).count(a) > before:
                break
        assert list(g.CHECKED.values()).count(a) == before + 1, 'searched again after two minutes'
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        row = next(f for f in g.FRAMES.values() if f.item and f.item.id == a)
        assert '还高' in row.note.text.decode() and row.price.text.decode() == '20金', row.note.text.decode()
        foot = [t for t in texts() if 'Umbral' in t]
        assert foot and foot[0].split('\n')[1] == 'https://umbralmarket.com/forever' and foot[0].startswith('参考价：Data by Umbral Market（1 小时内的）'), foot
        S.Stop()
        g.LOADED = False                # data that never comes: five seconds, then the round starts anyway
        n = len(g.ROUNDS)
        btn.scripts[b'OnClick'](btn)
        h.tick(7)
        assert len(g.ROUNDS) == n + 1, 'does not wait for ever'
        S.Stop()
        assert len(g.FORBIDDEN) == 0, [x.decode() for x in g.FORBIDDEN.values()]
        print('OK  loads the item data first; items the batch leaves out are searched one by one, two minutes apart')

        # 5c. the [买] button: nothing without a click; one click buys at the expected total, anything dearer asks again
        FULL = '%d,%d,%d,75,152,240000,250000,-11,88,220802,387403'
        find = '{ { 30000, 10, 2 }, { 31000, 20 }, { 46000, 5 } }'       # 28 units for 860000
        buys = lambda: [b.decode() for b in g.BUYS.values()]
        row_of = lambda i: next((f for f in g.FRAMES.values() if f.item and f.item.id == i and f.shown), None)
        click = lambda r: g.CLICK(r.buy)
        texts = lambda: [f.text.decode() for f in g.FRAMES.values() if isinstance(f.text, bytes) and f.shown is not False]
        g.LOADED = True

        def start(tiers=find, price=30000, line=FULL % (a, 47000, 32629), units=28):
            """a fresh watch with one find of item a, its row shown long enough to click"""
            S.Stop()
            c.clock += 13 * 3600            # what was bought before no longer counts
            g.DSHChatDB.ah.twoClicks, g.NEEDS_CLICK, g.MONEY = None, False, 1e9
            lines(line)
            g.TIERS[a] = h.lua.eval(tiers)
            g.BUYS = h.lua.table()
            btn.scripts[b'OnClick'](btn)
            n = len(g.ROUNDS)
            until(lambda: len(g.ROUNDS) == n + 1, 10, 'a round')
            results((a, price, 125))
            k = len(g.CHECKED)
            until(lambda: len(g.CHECKED) == k + 1, 5, 'its tiers')
            g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
            if units is None:
                return row_of(a)
            assert row_of(a).buy.text.decode() == f'买 {units} 个', row_of(a).buy.text
            h.tick(1)
            c.chat.clear()
            return row_of(a)

        row = start()
        h.tick(20)
        assert buys() == [], 'the watch never buys by itself'
        click(row)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '…' and not row.buy.enabled
        click(row)
        n = len(g.ROUNDS)
        h.tick(5)
        assert buys() == [f'start {a} 28'] and len(g.ROUNDS) == n, 'a second click changes nothing; no search meanwhile'
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(0.25)
        assert buys() == [f'start {a} 28', f'pay {a} 28'], buys()
        k = len(g.CHECKED)
        g.TIERS[a] = h.lua.eval('{ { 46000, 5 } }')
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        assert chat('买到了') and '× 28，花了 86金' in chat('买到了')[0] and '约赚 30金23银' in chat('买到了')[0], c.chat[-3:]
        assert '已买 28 个' in row_of(a).note.text.decode()
        until(lambda: len(g.CHECKED) == k + 1, 5, 'read again at once')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert not row_of(a).buy.shown and row_of(a).price.text.decode() == '4金60银', 'the cheap ones are gone'
        # half a day's sales is the most to take, over several purchases
        g.TIERS[a] = h.lua.eval('{ { 30000, 47 }, { 31000, 20 }, { 46000, 5 } }')
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
        results((a, 30000, 124))
        until(lambda: len(g.CHECKED) == k + 2, 5, 'its tiers')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert not row_of(a).buy.shown and '已买 28 个' in row_of(a).note.text.decode(), row_of(a).note.text.decode()

        row = start()                       # dearer than the button said, still under the most to pay: a second click
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
        h.tick(0.25)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '确认' and '89金60银' in row.note.text.decode() and any('现在共 89金60银' in t for t in texts())
        click(row)
        assert len(buys()) == 1, 'the second half of a double click does not confirm'
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32200, 901600)
        h.tick(1)
        assert '共 90金16银' in row.note.text.decode() and any('现在共 90金16银' in t for t in texts()), 'a new quote is shown'
        click(row)
        assert buys()[-1] == f'pay {a} 28'
        k = len(g.CHECKED)
        g.FIRE(b'COMMODITY_PURCHASE_FAILED')
        assert chat('没买成') and not chat('买到了') and 'cancel' not in buys() and not chat('抢走') and not chat('先买走')
        until(lambda: len(g.CHECKED) == k + 1, 5, 'read again')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert chat('用暴雪的购买页买') and not g.DSHChatDB.ah.twoClicks, 'paid by a click, the lot is still there'

        # paid by the addon and failed: the listings tell whether somebody was faster or the client refused
        for left, needle, two in ((find, '那批货还在', True), ('{ { 31000, 9 }, { 46000, 5 } }', '被别人先买走', None), ('{ { 31500, 40 }, { 46000, 5 } }', '被别人先买走', None)):
            row = start()
            click(row)
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
            h.tick(0.25)
            assert buys()[-1] == f'pay {a} 28'
            k = len(g.CHECKED)
            g.TIERS[a] = h.lua.eval(left)
            g.FIRE(b'COMMODITY_PURCHASE_FAILED')
            until(lambda: len(g.CHECKED) == k + 1, 5, 'read again')
            g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
            assert chat(needle) and g.DSHChatDB.ah.twoClicks == two, (needle, c.chat[-3:], g.DSHChatDB.ah.twoClicks)
            assert len(chat('那批')) == 2, 'said once'
        log = [x.decode() for x in g.DSHChatDB.ah.log.values()]
        assert len(log) <= 20 and log[-2].endswith(': failed') and log[-1].endswith(': gone') and f'item:{a} x28 shown 860000 total 860000 one click' in log[-1], log[-2:]

        row = start()                       # over the most to pay: dropped
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 40000, 1120000)
        assert buys() == [f'start {a} 28', 'cancel'] and chat('超过最高收价')
        row = start()                       # two quotes at once: the dearer one counts
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
        h.tick(1)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '确认'
        h.tick(21)
        assert buys()[1:] == ['cancel'] and chat('报价过期'), 'nobody confirms: the quote is given back'
        for event, needle in ((b'COMMODITY_PRICE_UNAVAILABLE', '买不到这么多'), (b'AUCTION_HOUSE_SHOW_ERROR', '没接受'), (None, '没有报价')):
            row = start()
            click(row)
            g.FIRE(event, 3) if event else h.tick(13)
            assert buys() == [f'start {a} 28', 'cancel'] and chat(needle), (event, buys(), c.chat[-2:])
        row = start()                       # paid, no answer: not cancelled, not tried again
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(14)
        assert buys() == [f'start {a} 28', f'pay {a} 28'] and chat('先看邮箱') and '先看邮箱' in row_of(a).note.text.decode()

        row = start()
        g.NEEDS_CLICK = True                # the client wants a click for paying too: one more click, remembered
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(1)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '确认' and chat('再点一次') and g.DSHChatDB.ah.twoClicks is True
        click(row)
        assert buys()[-1] == f'pay {a} 28'
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        assert chat('买到了')

        row = start()                       # no money, busy, a row that has just changed: no start at all
        g.MONEY = 800000
        click(row)
        assert buys() == [] and chat('金币不够')
        g.MONEY = 1e9
        g.FOCUS = h.lua.table()
        click(row)
        g.FOCUS = None
        assert buys() == [] and chat('先关掉')
        row.since = c.clock
        click(row)
        assert buys() == [] and chat('看清楚再点')
        row.since = c.clock - 5
        click(row)
        g.FIRE(b'AUCTION_HOUSE_CLOSED')
        assert buys() == [f'start {a} 28', 'cancel'] and not S.Running(), 'closing the auction house gives the quote back'
        # over 100 gold: a second click even at the expected total; exactly 100 gold is still one click
        row = start('{ { 150000, 8 }, { 155000, 20 }, { 230000, 5 } }', 150000, FULL % (a, 235000, 163149))
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 153571, 4300000)
        h.tick(1)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '确认' and '共 430金' in row.note.text.decode()
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 153600, 4300800)
        h.tick(1)
        assert '共 431金' in row.note.text.decode() and any('现在共 430金8银' in t for t in texts()), 'whole gold beside the button, rounded up; the full total below'
        click(row)
        assert buys()[-1] == f'pay {a} 28'
        for total, paid in ((1000000, 1), (1000001, 0)):
            row = start('{ { 35000, 8 }, { 36001, 20 }, { 60000, 5 } }', 35000, FULL % (a, 60000, 41653))
            click(row)
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 35715, total)
            h.tick(1)
            assert len(buys()) == 1 + paid, (total, buys())
        tips = lambda: '\n'.join(t.decode() for t in g.TIP.values())
        for tiers, price, needle in (('{ { 150000, 8 }, { 155000, 20 }, { 230000, 5 } }', 150000, '一笔超过 100金：点一下问服务器总价'), (find, 30000, '点一下就买')):
            row = start(tiers, price, FULL % (a, 235000, 163149) if price > 100000 else FULL % (a, 47000, 32629))
            h.lua.eval('function(r) r.buy.GetParent = function() return r end end')(row)
            row.buy.scripts[b'OnEnter'](row.buy)
            assert needle in tips(), tips()
        S.Stop()

        # what the review of 2026-12-29 found: each case went wrong before
        row = start()                       # the offer in the row changes under the mouse: that click does not count
        def reread(tiers, qty):
            g.TIERS[a] = h.lua.eval(tiers)
            n, k = len(g.ROUNDS), len(g.CHECKED)
            until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
            results((a, 30000, qty))
            until(lambda: len(g.CHECKED) == k + 1, 5, 'its tiers')
            g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        reread('{ { 30000, 10, 2 }, { 31000, 22 }, { 46000, 5 } }', 126)
        assert row.item.id == a and row.shown and row.buy.text.decode() == '买 30 个', row.buy.text.decode()
        click(row)
        assert buys() == [] and chat('这一行刚变了'), buys()
        h.tick(1)
        click(row)
        assert buys() == [f'start {a} 30']

        row = start()                       # paid, no answer: the 28 count, so of 75 only 47 are left
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(14)
        reread('{ { 30000, 47 }, { 31000, 20 }, { 46000, 5 } }', 126)
        assert not row_of(a).buy.shown, 'the half-day limit holds'

        row = start()                       # the mouse rests on the button while the same 28 get dearer: the tooltip follows
        h.lua.eval('function(r) r.buy.GetParent = function() return r end end')(row)
        row.buy.scripts[b'OnEnter'](row.buy)
        assert '买 28 个，共约 86金' in tips(), tips()
        reread('{ { 32000, 28 }, { 47000, 5 } }', 127)
        assert row.buy.text.decode() == '买 28 个' and '买 28 个，共约 89金60银' in tips() and '86金' not in tips(), tips()
        h.tick(1)
        click(row)
        assert tips() == '', 'nothing to say while the server is asked'
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32100, 898800)
        row.buy.scripts[b'OnEnter'](row.buy)
        assert '确认买 28 个，共 89金88银' in tips(), tips()
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32200, 901600)
        assert '确认买 28 个，共 90金16银' in tips(), tips()

        for quote in (20000, 90000000):     # somebody else's purchase while ours waits for its second click
            row = start()
            click(row)
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
            h.lua.execute(b'CLICKING = true C_AuctionHouse.StartCommoditiesPurchase(999, 1) CLICKING = false')
            g.FIRE(b'COMMODITY_PRICE_UPDATED', quote, quote)
            h.tick(25)
            assert buys() == [f'start {a} 28', 'start 999 1'] and chat('另一笔购买') and '共' not in row_of(a).note.text.decode(), 'their quote is neither cancelled nor taken for ours'
        row = start()                       # ... or for its first quote: nothing is paid
        click(row)
        h.lua.execute(b'CLICKING = true C_AuctionHouse.StartCommoditiesPurchase(999, 1) CLICKING = false')
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 20000, 20000)
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        h.tick(1)
        assert buys() == [f'start {a} 28', 'start 999 1'] and not chat('买到了')

        # an expired quote: the row is drawn again at once, also with every name loaded and a search holding ours back
        h.lua.execute(b'REAL_INFO = C_Item.GetItemInfo C_Item.GetItemInfo = function(id) return "N" .. id, "[N" .. id .. "]" end')
        row = start()
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
        g.C_AuctionHouse.SendBrowseQuery()
        h.tick(21)
        assert chat('报价过期') and not row_of(a).buy.shown and '共' not in row_of(a).note.text.decode(), row_of(a).note.text.decode()
        h.lua.execute(b'C_Item.GetItemInfo = REAL_INFO')

        row = start()                       # [买] cut a batch search off, then the player searches: the Buy tab hears it
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
        click(row)
        assert muted() and buys() == [f'start {a} 28']
        g.C_AuctionHouse.SendBrowseQuery()
        assert not muted()

        for stop in (lambda: g.FIRE(b'AUCTION_HOUSE_CLOSED'), lambda: btn.scripts[b'OnClick'](btn)):
            row = start()                   # stopped with the payment under way: said, and counted as bought
            click(row)
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
            h.tick(0.25)
            stop()
            assert buys()[-1] == f'pay {a} 28' and not S.Running() and chat('付款已经发出'), c.chat[-2:]
        btn.scripts[b'OnClick'](btn)
        h.tick(3)
        results((a, 30000, 125))
        h.tick(1)
        g.TIERS[a] = h.lua.eval('{ { 30000, 47 }, { 31000, 20 }, { 46000, 5 } }')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        h.tick(61)
        assert not row_of(a).buy.shown, 'the half-day limit holds after a restart'

        start()                             # bought 28 of 75, then a wall of 900: the wall is the reason
        click(row_of(a))
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(0.25)
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        h.tick(1)
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        reread('{ { 30000, 900 }, { 46000, 5 } }', 905)
        c.clock += 61                       # "已买 28 个" stands for a minute
        reread('{ { 30000, 901 }, { 46000, 5 } }', 906)
        assert '低价货 901 个，太多' in row_of(a).note.text.decode(), row_of(a).note.text.decode()
        S.Stop()

        # the whole lot has to bring more than one gold: otherwise listed, but no button, no line, no sound
        panel = next(f for f in g.FRAMES.values() if f.tabs)
        for price, gain in ((31900, '96银14铜'), (31514, '1金')):
            sounds = g.SOUNDS
            c.chat.clear()
            row = start('{ { %d, 1 }, { 46000, 5 } }' % price, price, units=None)
            h.tick(2)
            assert not row.buy.shown and f'整批只赚 {gain}' in row.note.text.decode(), row.note.text.decode()
            g.TIP = h.lua.table()
            row.scripts[b'OnEnter'](row)
            tip = '\n'.join(t.decode() for t in g.TIP.values())
            assert f'全买下来约赚 {gain}，不超过 1金，所以不提示' in tip, tip
            assert not chat('可以收') and g.SOUNDS == sounds and panel.tabs.buy.text.decode() == '收', c.chat[-3:]
            click(row)
            assert buys() == []
        c.chat.clear()
        row = start('{ { 31513, 1 }, { 46000, 5 } }', 31513, units=1)
        assert '赚 1金' in row.note.text.decode() and panel.tabs.buy.text.decode() == '收（1 笔）', panel.tabs.buy.text.decode()
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 31600, 31600)
        h.tick(0.25)
        assert buys() == [f'start {a} 1', 'cancel'] and chat('整批赚不到 1金 了'), 'dearer than shown: no longer worth it, nothing paid'
        print('OK  a lot that brings one gold or less has no button and is not announced')
        S.Stop()

        # an item added while the lines are on their way is asked for right after; a line of 0 copper is no line
        c.clock += 4 * 3600
        fixed[0] = None
        btn.scripts[b'OnClick'](btn)
        h.tick(1)
        n = len([r for r in sent if r['type'] == 'watch'])
        cmd('scan add 13468')
        raw(FULL % (a, 235000, 163149), '2512,2,0,900,1800')
        until(lambda: len([r for r in sent if r['type'] == 'watch']) == n + 1, 5, 'asked again')
        assert sent[-1]['ids'] == [13468]
        raw(FULL % (a, 235000, 163149), '2512,2,0,900,1800')
        g.DSHChatDB.ah.extra[2] = 2512
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) > n and muted(), 60, 'a round')
        results((a, 300000, 9), (2512, 1, 5000))
        g.DSHChatDB.ah.extra[2] = None
        assert row_of(a) and not row_of(2512)
        cmd('scan del 13468')
        late_answers()
        print('OK  buying: only on a click, at the shown total at once, dearer or large lots with a second click, never over the line')

        # 5d. the sell page, the wheel, the tooltips; Auction Sniper scanning keeps ours waiting
        S.Stop()
        g.HELD = h.lua.table()
        h.lua.execute(b'C_Item.GetItemCount = function(id) return HELD[id] or 0 end')
        lines(*[FULL % (i, 235000, 163149) for i in ids])
        btn.scripts[b'OnClick'](btn)
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 10, 'a round')
        g.HELD[ids[5]] = 12
        results(*[(i, 200000 + 5000 * j, 9) for j, i in enumerate(ids)])
        shown = lambda: [f for f in g.FRAMES.values() if f.item and f.shown and f.buy]
        panel = next(f for f in g.FRAMES.values() if f.tabs)
        assert len(shown()) == 12 and [r.item.id for r in shown()] == ids[:12] and '共 40 种' in panel.range.text.decode(), panel.range.text.decode()
        for _ in range(30):
            panel.scripts[b'OnMouseWheel'](panel, -1)
        assert [r.item.id for r in shown()] == ids[28:], 'the wheel stops at the last one'
        for _ in range(30):
            panel.scripts[b'OnMouseWheel'](panel, 1)
        assert [r.item.id for r in shown()] == ids[:12]
        high = sum(1 for j in range(40) if (200000 + 5000 * j) / 250000 >= 1.15)
        assert panel.tabs.sell.text.decode() == f'卖（{high} 种高）' and panel.tabs.buy.text.decode() == '收'
        panel.tabs.sell.scripts[b'OnClick'](panel.tabs.sell)
        top = shown()
        assert top[0].item.id == ids[5] and '你有 12 个' in top[0].note.text.decode() and '低 10%' in top[0].note.text.decode(), top[0].note.text.decode()
        assert top[1].item.id == ids[39] and '高 58%' in top[1].note.text.decode() and top[1].usual.text.decode() == '25金' and top[1].ceiling.text.decode() == '37金52银', (top[1].note.text.decode(), top[1].ceiling.text.decode())
        assert not any(r.buy.shown for r in top), 'nothing to buy on the sell page'
        g.TIP = h.lua.table()
        top[0].scripts[b'OnEnter'](top[0])
        tip = '\n'.join(t.decode() for t in g.TIP.values())
        assert '平时 24金（14 天均价），30 天里 22金8银 到 38金74银' in tip and '每天约卖出 152 个；全区平均挂出去约 88% 能卖掉' in tip and '按 22金32银 卖出，扣手续费净赚 30%' in tip and '想卖就挂 22金49银，卖掉到手 21金37银 一个' in tip, tip
        g.ForeverAuctionSniper = h.lua.eval('{ Scanner = { running = true } }')
        n = len(g.ROUNDS)
        h.tick(60)
        assert len(g.ROUNDS) == n and any('Auction Sniper 正在扫描' in t for t in texts())
        g.ForeverAuctionSniper = None
        h.tick(2)
        assert len(g.ROUNDS) == n + 1
        S.Stop()
        assert len(g.FORBIDDEN) == 0, [x.decode() for x in g.FORBIDDEN.values()]
        print('OK  sell page, wheel, tooltips; waits while Auction Sniper scans')

        # 5e. the consumables too: a round is several batch searches, each judged as it comes; the button that filters
        h.ns.Watchlist.consumables = consumables
        everything = list(dict.fromkeys(ids + list(consumables.values())))
        g.HELD, g.TIERS = h.lua.table(), h.lua.table()
        lines(*[FULL % (i, 235000, 163149) for i in everything])
        g.LOADED = True
        c.chat.clear()
        n = len(g.ROUNDS)
        btn.scripts[b'OnClick'](btn)
        until(lambda: len(g.ROUNDS) == n + 1, 10, 'a round')
        parts = -(-len(everything) // 40)
        sizes, seen, k = [], [], len(g.CHECKED)
        flask = 13512
        assert flask in everything and flask not in ids and parts >= 4

        def answer(rows):
            g.BROWSE = h.lua.eval('{' + ','.join('{ itemKey = { itemID = %d }, minPrice = %d, totalQuantity = 9 }' % r for r in rows) + '}')
            g.FIRE(b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED')
        cut, at = [], 0
        for j in range(parts):                   # as Scanner.lua cuts them
            cut.append([i for q, i in enumerate(everything) if q * parts // len(everything) == j])
        g.TIERS[flask] = h.lua.eval('{ { 100000, 9 }, { 230000, 5 } }')
        for j, part in enumerate(cut):
            assert g.ROUNDS[n + 1 + j] == len(part) <= 40, (j, g.ROUNDS[n + 1 + j], len(part))
            if j == 1:
                answer([(i, 200000) for i in cut[0]])      # the first batch's results once more: not taken for this one
                assert muted() and len(g.ROUNDS) == n + 2
                g.C_AuctionHouse.SendBrowseQuery()         # the player searches: the same batch comes again afterwards
                assert not muted()
                until(lambda: len(g.ROUNDS) == n + 3, 60, 'the batch again')
                assert g.ROUNDS[n + 3] == len(part)
                n += 1
            answer([(i, 100000 if i == flask else 200000) for i in part])
            if flask in part:
                until(lambda: len(g.CHECKED) == k + 1 and g.CHECKED[k + 1] == flask, 5, 'the find is read before the next batch')
                g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', flask)
                assert len(chat('可以收')) == 1, c.chat[-3:]
            if j < parts - 1:
                until(lambda: len(g.ROUNDS) == n + 2 + j, 5, 'the next batch follows at once')
        h.tick(1)
        assert any(f'第 1 轮 · 读到 {len(everything)}/{len(everything)} 种' in t for t in texts()), texts()
        assert len(g.CHECKED) == k + 1 and shown()[0].item.id == flask
        total = lambda: panel.range.text.decode()
        uses = set(consumables.values())
        assert f'共 {len(everything)} 种' in total() and panel.only.text.decode() == '看全部'
        panel.only.scripts[b'OnClick'](panel.only)
        assert panel.only.text.decode() == '只看消耗品' and f'共 {len(uses)} 种' in total() and all(r.item.id in uses for r in shown())
        panel.only.scripts[b'OnClick'](panel.only)
        assert panel.only.text.decode() == '只看其他' and f'共 {len(everything) - len(uses)} 种' in total() and not any(r.item.id in uses for r in shown())
        panel.only.scripts[b'OnClick'](panel.only)
        assert panel.only.text.decode() == '看全部' and f'共 {len(everything)} 种' in total()
        m = len(g.ROUNDS)
        h.tick(20)
        assert len(g.ROUNDS) == m, 'then the usual pause'
        until(lambda: len(g.ROUNDS) == m + 1, 20, 'the next round')
        until(lambda: not S.Running(), 90, 'no answers at all: it stops')
        assert chat('连续 3 次没读到价格') and not muted()
        print(f'OK  consumables: {len(everything)} items in {parts} searches a round, late and interrupted ones; the filter button')

        # 6. the same verdict as DSH's own rule, on 400 random ladders
        cases, lots = judge_cases(), 0
        for x in cases:
            tiers = {}
            for p, q in x['tiers']:
                tiers[p] = tiers.get(p, 0) + q
            t = h.lua.eval('{' + ','.join('{ %d, %d }' % (p, tiers[p]) for p in sorted(tiers)) + '}')
            r = S.Judge(h.lua.eval('{ ref = %(ref)d, ceiling = %(ceiling)d, cap = %(cap)d }' % x['line']), t)
            if x['lot']:
                lots += 1
                assert r.kind == b'lot' and {k: r[k.encode()] for k in x['lot']} == x['lot'], (x, dict(r.items()))
            else:
                assert r.kind == (b'wall' if x['cheap'] > x['line']['cap'] else b'stray') and r.units == x['cheap'], (x, dict(r.items()))
        assert 50 < lots < 350, lots
        assert [S.Coins(v).decode() for v in (45, 4500, 4567, 120000, 123456, 25000000)] == ['45铜', '45银', '45银67铜', '12金', '12金34银', '2500金']
        print(f'OK  Scanner.Judge = foreverah.js lotFromLadder on {len(cases)} random ladders ({lots} lots)')
    except AssertionError as e:
        ok = False
        import traceback
        traceback.print_exc()
        print('FAIL', e)
    finally:
        out = h.close()
        if not ok:
            print('--- bridge log ---')
            print(out)
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
