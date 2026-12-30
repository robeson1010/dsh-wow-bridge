"""Offline test of the market index window (addon/DSHChat/MarketIndex.lua): the real bridge in echo mode answers, frames,
textures and lines are recorded with their places. Run:  py -3.12 test/index_offline.py
"""
import base64
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_offline as base  # noqa: E402

base.PIPE = 'DSHBridgeTestIndex'     # may run next to e2e_offline.py

# every frame, texture, text and line keeps its parent, points, size and colour; the names are the game's
MOCK = '''
  local MT = getmetatable(CreateFrame("Frame"))
  OBJECTS = {}
  local function Object(kind, parent)
    local o = CreateFrame(kind, nil, parent)
    OBJECTS[#OBJECTS + 1] = o
    return o
  end
  function MT:CreateTexture(_, layer) local o = Object("Texture", self) o.layer = layer return o end
  function MT:CreateFontString(_, layer, font) local o = Object("FontString", self) o.layer, o.font = layer, font return o end
  function MT:CreateLine(_, layer) local o = Object("Line", self) o.layer = layer return o end
  function MT:SetPoint(...) self.points = self.points or {} self.points[#self.points + 1] = { n = select("#", ...), ... } end
  function MT:ClearAllPoints() self.points = {} end
  function MT:SetSize(w, h) self.w, self.h = w, h end
  function MT:SetWidth(w) self.w = w end
  function MT:SetHeight(h) self.h = h end
  function MT:SetJustifyH(j) self.justify = j end
  function MT:SetColorTexture(r, g, b, a) self.colour = { r, g, b, a } end
  function MT:SetThickness(t) self.thick = t end
  function MT:SetStartPoint(p, f, x, y) assert(p == "BOTTOMLEFT") self.from = { f, x, y } end
  function MT:SetEndPoint(p, f, x, y) assert(p == "BOTTOMLEFT") self.to = { f, x, y } end
  function MT:GetStringHeight() return 100 end
  function MT:GetLeft() return 200 end
  function MT:GetEffectiveScale() return 0.5 end
  function GetCursorPosition() return CURSOR, 0 end
  function date(f, t) assert(f == "!%m/%d") return os.date(f, t) end
  time = os.time
'''


def visible(o):
    while o is not None:
        if o.shown is False:
            return False
        o = o.parent
    return True


def main():
    h = base.Harness()
    ok = True
    try:
        g, c = h.g, h.client
        h.lua.execute(MOCK.encode('utf-8'))
        M = h.ns.MarketIndex
        sent, real_flush = [], h.flush_voice

        def flush():
            for t in c.spoken:
                sent.append(json.loads(base64.b64decode(t.split(':', 3)[3]).decode('utf-8')))
            real_flush()
        h.flush_voice = flush
        objects = lambda kind: [o for o in g.OBJECTS.values() if o.kind == kind and visible(o)]
        texts = lambda: [o.text.decode() for o in objects(b'FontString') if o.text]
        until = lambda ready, what: base_until(h, ready, what)

        # 1. the reader and the scale
        good = 'I1;1798563600;1796601600\nH;欧服\nG;A;40;1000,,980\nG;B;3;5,x\nG;C;3;1000,1010\nG;D;1;1,2\nW;A;1;1,2,3,4,5,-6,7\nW;B;1;1,2\nT;x|cffff0000y\nZ;?'
        d = M.Parse(good.encode())
        assert [v.name for v in d.groups.values()] == [b'A', b'C'] and d.days == 3 and dict(d.groups[1].v.items()) == {1: 100, 3: 98}, 'a line that does not fit is left out'
        assert len(d.weeks) == 1 and d.weeks[1].steady is True and d.weeks[1].x[6] == -0.6 and len(d.notes) == 1
        assert M.Parse('E1;为什么'.encode())[1].decode() == '为什么'
        for bad in ('', 'hello', 'I1;5;6', 'G;A;4;1,2', '答「index」：第1轮'):
            assert '旧版' in M.Parse(bad.encode())[1].decode(), bad
        for lo, hi, want in ((97, 103, (95, 105, 5)), (87.5, 131, (80, 140, 20)), (82, 161.6, (80, 180, 20)), (100, 100, (100, 105, 5)), (20, 900, (0, 1000, 200))):
            s = M.Scale(h.lua.eval('{ { v = { %f, %f } } }' % (lo, hi)))
            assert s == want, (lo, hi, s)
        print('OK  the answer is read, a bad line or an old plugin does no harm; the scale')

        # 2. opened from the menu: asked once, no AI, drawn when the answer comes
        n = len(g.FRAMES)
        g.SlashCmdList.DSHC(b'index')          # the very first opening
        assert any('正在取大盘数据' in t for t in texts()) and not objects(b'Line'), texts()
        M.Open()
        h.tick(0.1)
        assert [s['type'] for s in sent] == ['index'], 'one question however often it is opened'
        until(lambda: objects(b'Line'), 'the curves')
        lines = objects(b'Line')
        assert len(lines) == 19 + 20, f'two curves of 21 days, one day missing in the first: {len(lines)}'
        plot = lines[0].parent
        for o in lines:
            for p in (o[b'from'], o.to):
                assert g.rawequal(p[1], plot) and -0.01 <= p[2] <= plot.w + 0.01 and -0.01 <= p[3] <= plot.h + 0.01, dict(p.items())
        assert lines[0][b'from'][2] == 0 and abs(lines[18].to[2] - plot.w) < 0.01 and abs(lines[-1].to[3]) < 0.01, 'from edge to edge, the lowest value at the bottom'
        shown = texts()
        assert any(t.startswith('常用物品（40 种） 130') for t in shown) and any(t.startswith('消耗品（169 种） 80') for t in shown), shown
        assert '|cff66ff66-4.4%|r' in shown and '|cffff8060+3.5%|r' in shown and '|cff808080-5.9%|r' in shown, shown
        assert any('Data by Umbral Market · https://umbralmarket.com/forever' == t for t in shown) and any(t.startswith('欧服 PvP 部落 · 第一天 = 100 · 2 小时前的快照') for t in shown)
        assert any('今天是周二。' in t for t in shown) and '12/27' in shown and '12/13' in shown, shown
        greens = [o for o in objects(b'Texture') if o.colour and abs(o.colour[1] - 0.4) < 1e-6]
        assert len(greens) == 3, 'a bar behind each of the three Saturdays'
        assert not [l for l in c.chat if '大盘' in l], 'nothing in the chat'
        print(f'OK  the window: {len(lines)} line pieces, three Saturdays, the weekday table, the credit')

        # 3. the mouse over the curve
        plot.scripts[b'OnEnter'](plot)
        g.CURSOR = (200 + plot.w * 9 / 20) * 0.5
        plot.scripts[b'OnUpdate'](plot, 0.01)
        shown = texts()
        assert '12/16 周三' in shown and any('没有数据' in t for t in shown) and any(t.endswith('）' + ' 91') for t in shown), shown
        g.CURSOR = 1e5
        plot.scripts[b'OnUpdate'](plot, 0.01)
        assert '12/27 周日' in texts()
        plot.scripts[b'OnLeave'](plot)
        assert plot.scripts[b'OnUpdate'] is None and '最新' in texts(), 'nothing runs without the mouse on it'
        print('OK  the day under the mouse')

        # 4. again: the answer is kept for ten minutes, the same objects are used; closed and opened with the same command
        count = len(g.OBJECTS)
        g.SlashCmdList.DSHC(b'index')
        assert not objects(b'Line')
        g.SlashCmdList.DSHC(b'index')
        assert len(objects(b'Line')) == 39 and len(sent) == 1 and len(g.OBJECTS) == count
        c.clock += 700
        plot.scripts[b'OnEnter'](plot)
        g.CURSOR = (200 + plot.w * 9 / 20) * 0.5
        plot.scripts[b'OnUpdate'](plot, 0.01)
        M.Open()
        h.tick(0.1)
        assert len(sent) == 2 and any('正在更新' in t for t in texts()) and len(objects(b'Line')) == 39, 'the old curve stays until the new one is here'
        until(lambda: not any('正在更新' in t for t in texts()), 'the new answer')
        plot.scripts[b'OnUpdate'](plot, 0.01)
        assert '12/16 周三' in texts(), 'the mouse is still on that day'
        plot.scripts[b'OnLeave'](plot)
        h.lua.execute(b'TIME = time time = function() return TIME() + 86400 end')
        M.Open()
        h.tick(0.1)
        assert len(sent) == 3, 'another day: asked again at once'
        until(lambda: not any('正在更新' in t for t in texts()), 'that answer')
        assert len(g.OBJECTS) == count, 'nothing is made twice'
        print('OK  kept for ten minutes and for the day, then asked again')

        # 5. the link under an answer; an answer that is no index; none at all
        line = h.ns.Core.RenderLine('{{curve:1}}'.encode()).decode()
        assert line == '|cff66ccff|Haddon:DSHChat:index|h[看大盘曲线]|h|r', line
        plot.parent.parent.Hide(plot.parent.parent)
        cb = g.CALLBACKS[b'SetItemRef']
        ns, h.ns.MarketIndex = h.ns.MarketIndex, None      # an update brought the other files, this one waits for a restart
        command = h.ns.Core.commands.index
        core = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'dsh-web', 'addon', 'DSHChat', 'Core.lua'), encoding='utf-8').read()
        assert all(f'Core.commands.{x} = function() Say(' in core for x in ('index', 'scan')), 'both say what to do until the new files are loaded'
        h.ns.Core.Ask(h.ns.Core, b'x')
        h.flush_voice()
        assert 'curve' not in sent[-1]
        h.ns.MarketIndex = ns
        h.ns.Core.Ask(h.ns.Core, b'x')
        h.flush_voice()
        assert sent[-1]['curve'] == 1 and command is not None
        until(lambda: h.ns.Core.Waiting()[0] == 0, 'the answers to both')
        cb[1](cb[2], b'addon:DSHChat:index')
        assert len(objects(b'Line')) == 39
        M.OnText('E1;Umbral Market 现在读不到，过几分钟再打开。'.encode())
        assert len(objects(b'Line')) == 39 and any('没能更新' in t for t in texts())
        c.clock += 3700
        h.flush_voice = lambda: c.spoken.clear()     # nobody listens
        M.Open()
        h.tick(1)
        c.clock += 151
        h.tick(1.5)
        assert any('没能更新' in t for t in texts()) and not [l for l in c.chat if '150 秒' in l], 'the window says it, not the chat'
        print('OK  the link, a source that is down, no answer')
        # 6. in English: asked again in that language; an answer still on its way in the other one is not shown
        c.clock += 700
        del sent[:]
        M.OnText(good.encode())
        h.flush_voice = lambda: (sent.extend(json.loads(base64.b64decode(t.split(':', 3)[3]).decode('utf-8')) for t in c.spoken), c.spoken.clear())
        h.ns.Core.SetLanguage(True)
        h.tick(0.1)
        assert [s.get('lang') for s in sent] == ['en'] and not objects(b'Line') and 'Getting the market data, usually a few seconds…' in texts(), (sent, texts())
        h.ns.Core.SetLanguage(False)
        h.tick(0.1)
        assert len(sent) == 1, 'one question at a time'
        M.OnText(good.encode())
        h.tick(0.1)
        assert len(sent) == 2 and 'lang' not in sent[1] and any('正在取大盘数据' in t for t in texts()), 'the English answer came too late: asked again'
        h.ns.Core.SetLanguage(True)
        M.OnText(good.encode())
        h.tick(0.1)
        assert len(sent) == 3 and sent[2]['lang'] == 'en'
        M.OnText(good.replace('H;欧服', 'H;欧服 PvP 部落').replace('1798563600', str(int(os.path.getmtime(__file__)))).encode())
        shown = texts()
        assert objects(b'Line') and 'Weekday' in shown and any('Mon' in t for t in shown) and any(t.startswith('EU PvP Horde · first day = 100 · data: ') for t in shown), shown
        assert any(t.startswith('A (40) 98') for t in shown) and not [t for t in shown if re.search('[\u4e00-\u9fff]', t)], shown
        h.ns.Core.SetLanguage(False)
        # switched while it waits and no answer ever comes: the window says so, nothing is asked again behind the player's back
        h.tick(0.1)
        assert any('正在取大盘数据' in t for t in texts())
        h.ns.Core.SetLanguage(True)
        h.tick(0.1)
        n_sent = len(sent)
        c.clock += 151
        h.tick(1.5)
        assert len(sent) == n_sent and any('No answer after 150 seconds' in t for t in texts()), texts()
        h.ns.Core.SetLanguage(False)
        print('OK  English: asked again in the language picked')
        assert len(g.FRAMES) - n < 400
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


def base_until(h, ready, what, seconds=15):
    import time
    end = time.time() + seconds
    while time.time() < end:
        if ready():
            return
        h.tick(0.25)
        time.sleep(0.02)
    raise AssertionError(f'did not happen: {what}')


if __name__ == '__main__':
    main()
