"""The auction house parts in two languages (addon/DSHChat/English.lua): every text has its English one, with the same
% codes, and none of the texts is left out. Run:  py -3.12 test/language_offline.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_offline as base  # noqa: E402

ADDON = os.path.join(base.ROOT, 'dsh-web', 'addon', 'DSHChat')
CJK = re.compile('[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]')
CODES = re.compile(r'%[-+#0]*\d*(?:\.\d+)?[a-zA-Z%]')
WHOLE = ('AuctionPanel', 'Scanner', 'MarketIndex')       # every text in them has both languages
WEEKDAYS = '周一 周二 周三 周四 周五 周六 周日'.split()
CRAFTS = '炼金 锻造 烹饪 附魔 工程 急救 制皮 采矿 裁缝'.split()
STATUS = ['正在取参考价', '正在取大盘']      # the status next to the DSH button; the others there are the chat's


def literals(line):
    """the string literals of a line of Lua outside comments: (text before it, the literal)"""
    i = 0
    while i < len(line):
        if line.startswith('--', i):
            return
        if line[i] in '"\'':
            j = i + 1
            while line[j] != line[i]:
                j += 2 if line[j] == '\\' else 1
            yield line[:i], line[i + 1:j]
            i = j
        i += 1


def main():
    lua = base.LuaRuntime(encoding=None)
    ns = lua.table()
    lua.execute(b'function LOAD(text, ns) assert(loadstring(text, "English.lua"))("DSHChat", ns) end')
    lua.globals().LOAD(open(os.path.join(ADDON, 'English.lua'), 'rb').read(), ns)
    english = {k.decode(): v.decode() for k, v in ns.English.items()}
    unescape = lambda s: s.replace('\\n', '\n').replace('\\"', '"')

    used, bare = set(WEEKDAYS + CRAFTS + STATUS), []
    for name in ('Core', 'QuickMenu') + WHOLE:
        for n, line in enumerate(open(os.path.join(ADDON, name + '.lua'), encoding='utf-8'), 1):
            for before, text in literals(line):
                if re.search(r'(?<![\w.])T\($', before):
                    used.add(unescape(text))
                elif name in WHOLE and CJK.search(text) and text not in WEEKDAYS and not before.startswith('local QUESTION =') and text != '中文':
                    bare.append(f'{name}.lua:{n} {text}')
    assert not bare, f'Chinese only: {bare}'
    assert not used - set(english), f'no English: {sorted(used - set(english))}'
    assert not set(english) - used, f'not used any more: {sorted(set(english) - used)}'
    for zh, en in english.items():
        assert CODES.findall(zh) == CODES.findall(en), (zh, en)
        assert not CJK.search(en.replace('魔兽世界', '').replace('DSH 频道', '')), en
        assert zh.count('|c') == en.count('|c') and zh.count('|r') == en.count('|r'), (zh, en)
    toc = open(os.path.join(ADDON, 'DSHChat.toc'), encoding='utf-8').read().split()
    assert toc.index('English.lua') < toc.index('Core.lua')
    print(f'OK  {len(english)} texts in Chinese and English, same codes, none left out')


main()
