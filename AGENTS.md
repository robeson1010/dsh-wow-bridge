# 魔兽世界工作区：DSH Chat 桥接

这个文件夹是《魔兽世界：无限》（WoW Forever，客户端目录 `World of Warcraft/_forever_`，Interface 16001）
游戏内 **[DSH] 聊天频道**的全部代码：玩家在游戏聊天框里提问，由这台电脑上的 dsh web 回答。用法见 `README.md`。
作者署名：加拿大雨姐。

## 数据怎么走

```
游戏插件 dsh-web/addon/DSHChat（Lua）
  → C_VoiceChat.SpeakText 音量 0，对静音语音 "DSHBridge" 朗读 "DSHB:<id>:<i>/<n>:<base64 JSON>"
  → dsh-web/voice/DSHBridgeTts.cs（SAPI 引擎，在 Wow.exe 进程里）推到命名管道 \\.\pipe\DSHBridge
    （没人监听时写到 %APPDATA%\DSHBridge\tts-inbox\*.txt）
  → dsh-web/index.js（dsh web 里的 Host 插件）：每个角色一个会话，预设 wowf（只读魔兽资料工具、审批 never）
    预设 wowf 查资料：无限图鉴 MCP（wuxianwow.com/mcp）、web_search、web_fetch（魔兽网站白名单）；
    价格只从网上查，按设置页的服务器（lib/settings.mjs）：欧服、美服用 Umbral Market、wowauctions.net、Forever AH（见下面“行情来源”；wowauctions 的网址 .../forever-<eu|us>/<规则集>-forever-<eu|us>/<阵营>/x-<物品ID>），
    国服用无限图鉴的 auction_house（house = <规则集>-<阵营>）；不用本机插件数据
  → 回答写成字体文件 Interface\AddOns\DSHChat\mail\NNNNN.ttf（字形宽度 = 字节，dsh-web/lib/fontmail.mjs + ttf.mjs）
  → addon 的 Mailbox.lua/Font.lua 量字宽读回，Core.lua 打印到聊天框
```

| 位置 | 内容 |
| --- | --- |
| `dsh-web/addon/DSHChat/` | 游戏插件（dsh web 启动时由 `dsh-web/lib/setup.mjs` 自动装进游戏）。`Core.lua` 频道、提问、物品链接、回答渲染、地图位置（`{{loc:…}}`/`{{npc:…}}` → 游戏自带地图标记的 worldmap 链接）、采购清单（回答里的 `{{buy:…}}` 先列在聊天框，玩家点 [加进 Auctionator]、`/dshc buy`、菜单或在问题里要求后才进 Auctionator 购物清单「DSH 采购」）、`/dshc`（子命令表 `Core.commands`）；`Voice.lua` 上行；`Font.lua`/`Mailbox.lua` 回信；`QuickMenu.lua` 快捷提问按钮和菜单（Blizzard_Menu）；`AuctionPanel.lua` 拍卖行窗口上方右侧的 [DSH 买卖] 按钮（加收藏、读现价、带着现价提问）；`Watchlist.lua` 常用物品清单的副本（生成的，不要手改）；`English.lua` 拍卖行界面的英文；`Bindings.xml` 两个快捷键（客户端自动加载，不写进 TOC） |
| `dsh-web/voice/` | 静音语音引擎 C# 源码和安装脚本（设置页的“安装静音语音”跑它：弹 UAC，再完整重启游戏） |
| `dsh-web/` | dsh web 组合包 `@local/dsh-wow-bridge`：`index.js` 桥接服务和设置页接口（`/api/wow-dsh-bridge/*`，DSH 的 connection 精确路由，只有本机主人能访问），`client.js` 设置页（手写的 lazy-CJS 工厂格式，React 用 `require('react').createElement`，挂在插件页的 `plugins.bundle.config`），`cordis.patch.yml` 插件配置 + 预设 `wowf`（人设在 `prefix`），`wowf-tool-policy.js` 工具白名单，`wowf-market-tools.js` + `wowauctions.js` 行情/制作利润工具，`vendors.js` 查商人卖不卖 |
| `dsh-web/lib/` | 共用代码（管道、游戏进程跟踪、字体回信、提问格式 `answer.mjs` 的 `prompt()`、`setup.mjs` 找游戏目录 + 装游戏插件）。组合包必须自成一体：不准从 `dsh-web/` 外面 import 或读文件 |
| `bridge/bridge.mjs` | 不依赖 dsh web 的独立桥接（备用；每题启动一次 headless profile `wowf`） |
| `test/` | `e2e_offline.py`（插件 Lua + 独立桥接 + 模拟客户端）、`web_plugin_offline.mjs`（插件 + 假 DSH 宿主 + 设置页接口）、`setup_offline.mjs`、`wowf_policy_offline.mjs`、`market_offline.mjs`、`web_live_drive.mjs` |

## 必须遵守的规则

1. **`dsh-web/index.js` 跑在 dsh web 进程里，任何未捕获的异常或未处理的 Promise 拒绝都会让整个 dsh web 退出。**
   每个事件、定时器、管道、fs.watch 回调都要 try/catch；每个不 await 的 Promise 都要 `.catch`；不准 `process.exit`；
   `apply()` 里不准 await DSH 服务（预设注册可能等整个加载树，会卡死启动），会话一律懒创建。
2. **人设（`prefix`）里不准出现两个连续的左花括号**：那是 DSH 的模板语法，写错会让这个模式每次请求都报错。
   `{{item:ID|名字}}`、地图位置（`MAP_RULE`）和采购清单 `{{buy:标题|ID×数量,…}}`（`BUY_RULE`）这几条格式规则放在用户消息里
   （`dsh-web/lib/answer.mjs` 的 `prompt()`），用户消息不做模板替换。为省 token，规则和服务器说明**只放在每个会话的第一条消息**
   （`prompt(req, {rules})`，插件看 `web-sessions.json` 里的 `turns === 0`），之后的消息只带一行 `RULES_REMINDER`。
3. **预设 `wowf` 只准有只读的魔兽资料工具**：游戏里的文字（任务名、物品提示、玩家问题）是不可信输入。
   `dsh-web/wowf-tool-policy.js` 是边界：guard 只放行 web_search、web_fetch（白名单 wowhead.com、wuxianwow.com、
   warcraft.wiki.gg、wowpedia.fandom.com、icy-veins.com、wowauctions.net 及子域名）
   我们自己的 `wow_item_market`、`wow_craft_profit`、`wow_flip_market`（`OWN_TOOLS`）和 `MCP_TOOLS` 里的 15 个无限图鉴工具；文件、命令、worktree、MCP 资源、report_issue、导演台/视频工具都隐藏并拒绝执行。
   每个工具的说明在每次模型调用里都要发（2026-11-20 的 31 个工具约 2 万 token/次）：加工具前先想清楚值不值。
   无限图鉴的结果在 `tools/post-execute` 里瘦身（去掉每次都一样的数据说明 `note`/`*_note`、空值、item_usage 的国服拍卖块，
   超过 8000 字只留头尾），只改模型看到的内容、不改工具返回值。
   新工具必须先进白名单；无限图鉴 MCP 只能挂在预设里，不准放进 mcp-manager（否则所有模式都看得到）。
   不准绕过 Cloudflare/CloudFront 验证，不准把 User-Agent 改成浏览器：Wowhead 的 /forever/ 页面 403，读不到就用搜索摘要。
   价格只从网上查（用户要求），不读本机 Auctionator 的价格（插件只往 Auctionator 写购物清单）。例外（用户要求 2026-11-30）：拍卖行的 [DSH 买卖] 按钮读玩家点按钮那一刻游戏拍卖行的现价（暴雪自己的收藏搜索），随问题发上来，`wow_flip_market` 拿它对比网上的参考价；见下面“拍卖行按钮”。来源跟设置页的服务器走（用户要求 2026-11-22）：
   欧服、美服 → 我们的三个工具（见“行情来源”，无限图鉴拍卖价只能当“国服参考价”，`auction_house` 隐藏并拒绝）；
   国服 → 无限图鉴 `auction_house`（我们的三个工具隐藏并拒绝，item_usage 的拍卖块保留）。服务器和价格来源写在每个会话第一条消息的“服务器：”一行
   （`answer.mjs` 的 `serverLine()`），人设里不写具体服务器；改了服务器或阵营，`store.rollAll()` 让每个角色下一个问题开新会话，
   并发 `wow-dsh-bridge/settings` 事件让工具策略重新隐藏。
   `fetchMaxOutputChars` 也是转换前原始 HTML 的截断长度：wowauctions 的价格在 HTML 第 2 万字符左右，不能调回 16000 以下。
   行情工具解析页面里的 `__NEXT_DATA__` JSON（不是可见文字）；网站改版后先看 `test/market_offline.mjs` 是否还过。
   wowauctions 的 `api.wowauctions.net` 没有公开文档，不准用；同一页面 30 分钟内只读一次。
   **商人卖不卖不准看 wowauctions**：它的 `available_from_vendor` 对每件物品都是 true（符文布、瑟银锭也是），专业页材料的 `price_source`（ah、craft、vendor）只说明它的成本按哪个价算，
   0.5.2 以前就因此把拍卖行材料说成商人有卖。现在由 `vendors.js` 调无限图鉴 `item_usage` 的 `temporary_vendors`（玩家在无限服记下的商人货单，临时数据，
   回答要注明无限图鉴和“临时”）：通用商品（`common` 或 5 个以上商人）才算“商人有卖”、不进采购清单；一两个商人的（常常限量或要声望，
   如冬泉谷维尔的魔纹布）标“少数商人有”，照常算拍卖行材料。查不到时只认 `VENDOR_REAGENTS` 这张备用表，其余说“没查到”，不准猜。
   结果缓存 12 小时（失败 2 分钟），最多 4 个并发；人设里也写了“卖店价不代表商人卖它”。
4. 改了 `dsh-web/` 里的代码后要**重启 dsh web**（热重载不看这些源文件）。改人设也是重启后生效：DSH 恢复会话时按预设的当前定义走，
   已有会话从下一问起用新人设（2026-12-29 在它的源码和旧会话记录里核对过）；想从头开始才 `/dshc reset`。
   **token 用量**（实测 2026-11-21：每题约 13 万 token，未缓存 4.3k，输出 660 其中约八成是思考）：插件给游戏会话选
   `cordis.patch.yml` 里的 `model`（deepseek-flash，思考强度 low；新旧会话都选，预设本身设不了思考强度）；
   会话答满 `maxTurns`（12）轮或上一次提示达到 `rolloverTokens`（45000）就开新会话，新会话第一条消息带规则和上段对话最后一问一答。
   DSH 的自动压缩要到约 68 万 token 才触发，等于不会触发，别指望它。每轮的 token 用量记在 `web-bridge.log`。
5. **独立桥接 `bridge/bridge.mjs` 不能和 dsh web 插件同时开**（抢同一个管道和收件夹）。
6. 游戏插件：**新增文件**要完整重启游戏才看得到（游戏只在启动时发现文件）；只改已有文件 `/reload` 就行。
   安装/同步：dsh web 启动时插件自动做（`lib/setup.mjs` 的 `syncAddon`：游戏开着只覆盖已有文件，新文件和槽位等游戏退出）。
   改游戏插件就改 `dsh-web/addon/DSHChat/`：游戏目录里的副本会被同步覆盖。
   找游戏目录：`%APPDATA%\DSHBridge\config.json` 的 `addons`/`wowDir`（设置页写），否则 Battle.net 的 product.db 和卸载项，再否则常见目录。
   **第一次安装只在玩家点设置页的“安装游戏插件”时做**（用户要求：装好 DSH 插件后自己设置）；装过以后每次启动/升级自动同步。
   `cordis.patch.yml` 里不准写本机路径（这台电脑的设置都在 config.json）。不用 dsh web 时：游戏关闭时 `node bridge/bridge.mjs install`。
   回信槽位 `mail\00001..01024.ttf` 和 `proc.ttf` 必须在游戏启动前就存在，游戏运行时不要删。
7. 回答是不可信文字：插件把 `|` 转义成 `||`，只有 `{{item:ID|名字}}` 会变成链接，而且只用玩家自己发的链接或名字对得上的客户端链接。
   `{{buy:…}}` 只会变成 Auctionator 购物清单（物品名取自客户端，最多 12 种、每种最多 1000 个），而且**用户要求不自动加**：
   只有玩家确认（点链接、`/dshc buy`、菜单）或在问题里要求（`Core.AskedToAdd`）才加。**不准加任何自动购买、自动按键的功能**：
   购买必须是玩家自己在拍卖行点，或者按他自己设的购买快捷键（暴雪也要求硬件事件），用户已经明确不要外挂式的自动操作。
   **除“打字提问”明确点选频道后的诊断性切换，插件不准打开、填写或改暴雪的聊天框**（`ChatFrameUtil.OpenChat`、编辑框的 `SetChatType`/`SetTellTarget`/`SetChannelTarget`/`SetText`、
   `ChatFrameUtil.InsertLink` 之类）：聊天类型和对象是编辑框属性，插件写过就被污染，玩家下一句真话读到它，受限的
   `C_ChatInfo.SendChatMessage` 被拦（“DSHChat has been blocked from an action only available to the Blizzard UI”），
   而且污染的类型会变成固定频道，之后每一句都被拦（0.5.0 的 [填入聊天框] 和菜单的 OpenChat 就是这样，0.5.2 改掉）。
   “打字提问”只在玩家点选 `/DSH`、`/S`、`/P`、`/G` 时调用一次 `ChatFrameUtil.OpenChat`，由玩家自己输入正文和按回车。`/dshc chatdiag` 查看最近一次切换及受限操作事件。翻译由玩家手动打 `/dsht`，复制译文用 `Core.ShowCopy`（选中后 Ctrl+C）。
   预发送回调 `ChatFrame.OnEditBoxPreSendText` 对真实频道的消息什么都不读不写，只处理 DSH/DSHT 两个类型。
   聊天框里的 `|Haddon:DSHChat:buy:N|h` 链接由暴雪的 addon 链接处理器转给 `EventRegistry` 的 "SetItemRef"（Forever 的 ItemRefHandlersShared.lua）。
   地图位置同样**不自动标**：渲染成暴雪原生的 `|Hworldmap:uiMapID:x*100:y*100|h` 链接，点了由暴雪自己的处理器放地图标记（不经过我们的代码，没有污染）。
   只有问题里要求（`Core.AskedToMark`）才由插件调 `C_Map.SetUserWaypoint` 标第一个位置，而且战斗中、地图开着时不调
   （USER_WAYPOINT_UPDATED 是同步事件，暴雪的地图代码会以插件身份运行）；调用前后临时注销/恢复地图上
   `WorldMapTrackingPinButton` 的这个事件（地图关着时它是唯一一直在听的暴雪监听者）。不要用 `C_SuperTrack` 或打开地图。
   `AskedToMark` 只认请求说法，句子里有否定词就不标，“目标/坐标”这类带“标”的词先去掉。
   NPC 位置读 QuestieDB 的公开 API（`NpcDB.spawns/name`），区域换算用 Questie 内部的 `ZoneDB:GetUiMapIdByAreaId`（都要 pcall、要判断函数存在）。
8. 保留 `THIRD_PARTY_NOTICES.md`：语音、字体回信的代码改编自 Forever AI Companion 和 无限工坊（MIT）。

## 升级

- 仓库在 GitHub（`dsh-web/package.json` 的 `repository`，`directory: dsh-web`）。DSH 只能把“从 Git 固定提交装的”组合包升级到另一个固定提交
  （`git+https://github.com/<owner>/<repo>.git#<40 位提交号>&path:/dsh-web`），而且 Git 包没有版本列表，所以 `lib/update.mjs` 自己查：
  `main` 的最新提交 + 那个提交的 `dsh-web/package.json` 版本号，比现在的版本新就调 DSH 的 `pluginManager.updateBundle`。
- 每 6 小时查一次（设置页打开时也查），`autoUpdate`（默认开）时在后台装好但**不自动重启**（dsh web 里可能有别的任务在跑）；
  玩家点“升级到 x”时装好后自动重启。正在回答问题时不升级、不重启。开发用的本地链接（`link:`）不会被升级。
- 重启（`lib/restart.mjs`，参考 dsh-pocket 的做法自己写的）：起一个分离的 node 助手进程，等 dsh web 的端口空出来再用同一条命令行
  重新启动 dsh web（后台运行，输出在临时目录 `dsh-wow-bridge-restart-*.log`），旧进程随后退出。DSH 桌面版（Electron）不做。
- **插件不准自己建 DSH 工作区**：0.5.0 每次启动都注册“魔兽世界无限服”，玩家删了又冒出来。现在只用设置页选的已有工作区（config.json `workspaceId`），
  启动时把以前在 `<dataDir>\workspace` 注册的那个移除（玩家在设置页选了它就不动；移除工作区不删对话和文件）。
- **Claude 桌面版是打包应用**：在它里面跑的工具往 `%APPDATA%` 写文件会被 Windows 重定向到 `%LOCALAPPDATA%\Packages\Claude_…\LocalCache\Roaming`，
  dsh web 看不到。要改 config.json 就让用户在设置页里改，别从这里直接写。
- `%APPDATA%\DSHBridge\update.json` 记着装好的新版本：运行中的版本比它旧就在设置页显示“重启 dsh web”；新版本起来后显示一次“已升级到 x”并删掉它。
- 设置页挂两处：`settings.section`（设置里的一级入口“魔兽世界”，dsh-pocket 也是这样）和 `plugins.bundle.config`（插件详情页）。
  dsh-pocket 是 GPL-2.0：只参考做法，不准抄它的代码（本仓库是 MIT）。
- **发版就是改版本号再推到 main**：`dsh-web/package.json` 的 `version`（必须比上一版大，semver）和 `DSHChat.toc` 的 `## Version`。
  推之前全部测试要过：推上去的东西几小时内就会装到所有人的电脑上。
  顺序：提交版本号 → 打标签 `vX.Y.Z` → `node tools/update-index.mjs` → 提交 `index.json` → 推 `main` 和标签。
- **插件索引**（DSH 0.3 的「发现」页，用户要求 2026-12-14）：仓库根目录 `index.json`（格式 1），玩家把仓库地址
  `https://github.com/robeson1010/dsh-wow-bridge` 加为索引源，DSH 读默认分支上的这个文件。每个 `v*` 标签（从 0.5.1 起：
  0.5.0 每次启动都建工作区）一个版本，`source` 是 `{type: git, url, commit: 标签的 40 位提交, path: dsh-web}`，
  DSH 装成 `git+<url>.git#<commit>&path:/dsh-web`，和 `lib/update.mjs` 的 `gitSpec` 一模一样，所以两边的升级互通。
  `index.json` 由 `tools/update-index.mjs` 生成（`--check` 只核对），不要手改；脚本在装了 DSH 的机器上会用 DSH 自己的
  `parseMarketIndex` 校验。Git 索引里的图标只能内联或用 https 绝对地址，所以 `market/icon.svg` 内联成 data URL（≤32 KiB）。
  `repository` 不写 `directory`：写成本包目录时 DSH 会跳过仓库 README，而 `dsh-web/` 里没有 README。
- **`engines.dsh` 决定能不能装、能不能启动**：DSH 安装时和每次启动时都按它检查（semver，`includePrerelease`），
  不符合就拒载，除非玩家给这个确切版本开例外。现在是 `>=0.2.2-rc.5 <0.5.0`（2026-12-29 在 0.4.0-rc.1 上跑通）；DSH 出 0.5 前要先在新版上跑通再放宽。
  注意 `<0.5.0` 会放行 0.5 的预发布版（alpha、rc），这是有意的：拒载的话自动升级也跑不了，修好的版本送不到。所以 0.5 第一个预发布版一出来就要测。
  **跑通要真跑**：单独的 `DSH_HOME`、端口、`DSHB_DATA_DIR`、管道名和假游戏目录起一个 dsh web，`DEEPSEEK_BASE_URL` 指向本机的假模型，看它收到的工具表（应当只有放行的约 20 个，外加去不掉的 `cua_run_code`）和 CPU（不能一直占满）。先读 DSH 自带的 `docs/upgrade-guide/`。
  已经踩过的：0.3 把 `ctx.tools.definitions()` 改名 `getAll()`，隐藏工具悄悄失效两周，每个问题 4.6 万 token、每问一句都开新对话；0.4 的 `restrict()` 对去不掉的工具不再报错，重复隐藏会死循环（所以每个名字只隐藏一次）；0.4 的工作区没有 `path`，目录在 `workspaceRegistry.environments.mainDirectory(defaultEnvironmentId)`。
  DSH 升级可能改配置字段名（0.3.0-rc.2 把模型的 `imageMaxBytes` 改成 `imageTargetBytes`，旧名让 DeepSeek 适配器起不来，
  所有提问报 `no adapter registered for provider "deepseek-official"`），升级后先用 `--dump-config-schema` 核对 `cordis.patch.yml` 里的各行。

## 行情来源（欧服、美服；Umbral Market 2026-12-29 按用户要求加入）

| 工具 | 先用 | 读不到时 |
|---|---|---|
| `wow_item_market` | wowauctions 的价格 + Umbral 的真实成交和最高收价 | 只有 Umbral，或只有 wowauctions |
| `wow_craft_profit` | Umbral 的全部配方 × 价格 | wowauctions 的 40 个配方（价格读到了、配方没读到时，仍按真实成交排） |
| `wow_flip_market` | Umbral 的价格和参考价；挂单阶梯只有 Forever AH 有，总共最多等 25 秒，读不到就写“没读到挂单明细” | Forever AH |
| 买卖时段：几点 | Forever AH（Umbral 的逐小时价格只有 7 天） | 只答星期几 |
| 大盘、星期几 | Umbral 的每日价格 | — |
| 盯盘的收价线 | Umbral | Forever AH（没有真实成交，日销空着） |

- `umbral.js` 的 `sharedUmbral()` 是整个进程共用的一份：一个拍卖行每小时只读一次（两个请求，约 5 MB，解析 0.3 秒），只留算好的数字；失败后 2 分钟内不再试。工具用 `within()` 限时等它，等不到也不取消，下个问题就能用。
- **日销量只信 TSM 的真实成交**：wowauctions 和 Forever AH 把消失的挂单都算成卖出（撤单也算），高 5–30 倍（奥金锭 1918 对 153）。TSM 的数是全区平均每个拍卖行的，`houseScale` 按本拍卖行挂单量放大，是估算。
- Umbral 的条件：展示它的价格就要有可见的 “Data by Umbral Market” 和链接。工具结果最后一行就是它（`CREDIT`），人设要求照抄，模型漏掉时 `index.js` 用 `withCredit()` 补上；盯盘面板和 README 也有。不准去掉。
  它还有 MCP 服务器，不接：工具说明每次调用都要花 token，我们的三个工具给的是同样的数据。
- 制作利润的卖价取“现在、14 天均价”里低的一个（一件天价挂单不是价格），材料一律按拍卖价算：结果写的是“拍卖 X”、采购清单也是照它买，不能悄悄换成自己做的成本（2026-12-29 复查：那样会把 686 个“盈利”配方里的 32 个亏本货算成赚）。

## 买卖行情和买卖时段（`wow_flip_market`，0.5.7）

- 用户定的逻辑（2026-11-28）：我们自己维护一份**固定的常见物品清单**（交易量大的，数量我们定，现在 40 种；2026-12-21 用户要求从 80 种减到更有价值的 40 种），每次询问只在这份清单里说“现在最值得买的”和“最值得卖的”。
  清单是 `dsh-web/watchlist.js`，由 `node tools/update-watchlist.mjs [区域] [数量]` 从 Forever AH 的全区合并拍卖行重新生成（材料、消耗品、容器，按日成交额排；不要手改）。
- 数据源原来只有 **Forever AH**（`dsh-web/foreverah.js`；现在是第二来源，挂单阶梯和买卖时段仍只有它有）：forever-ah.com 的公开 JSON 接口，免费、不要密钥，条款是“能缓存就缓存、大约每秒一个请求、注明 Forever AH 和暴雪 Battle.net API”。
  所以请求一律排队（间隔 1 秒）、结果缓存 10 分钟（拍卖行列表 12 小时），工具结果里写来源。2026-11-28 核对过：同一份快照下它和 wowauctions 的最低价、数量 50/50 一致；
  拍卖行编号（PvP 110/113、PvE 111/114、RP 119/120、RP-PvP 123/124，联盟/部落）在欧服、美服 16 个拍卖行上都对得上。它 2026-11-14 才开始有数据，逐小时覆盖率 99.4%。
  网站忙时会慢或拒绝（0.5.9，2026-12-08 实测：每小时快照后第一次读 80 种物品要 7–12 秒；还会回 503 `server busy, try again`，带 Retry-After: 2）。所以忙（502/503/504，或者 Retry-After 很短的 429）、超时、连不上都会重试：
  每次最多 30 秒，最多 3 次，一次读取总共不超过 50 秒，按 Retry-After 等；全部失败时用 3 小时内缓存的上一份结果（回答里的快照时间取自数据本身）。挂单阶梯只是附加信息，只重试一次、最多 15 秒。
  ahprice.com 也有公开接口，但数据是玩家扫描汇集的，更新不规律（最长断 9–12 小时，50 件物品里只有 27 件和官方快照差 5% 以内），**不用它做判断**。
- 规则（和 Codex 里的 Astra 讨论后定的试行值，都在 `foreverah.js` 顶部）：预期卖价取市场价、历史价、下一档挂单价里最低的再让 5%，扣 5% 手续费；“入手上限”= 净利正好 30% 的买价，40% 标达标；
  低价货必须能整档买完（不超过日销量的一半），否则剩下的低价单会压住转卖价；市场价趋势 ≤ −10% 的不推荐买（只对 Forever AH 的数据；Umbral 的参考价已经把昨天、今天算进去了，和盯盘的收价线是同一个数）；卖：最低价比市场价和历史价都高 15% 以上。
- 买卖时段（`dsh-web/markettimes.js`）：每件物品一个历史请求，40 件约 40 秒，所以结果存在 `<dataDir>/market-times.json`（每个拍卖行一份），游戏里的提问只读文件；
  文件超过 26 小时就在后台重算（一次只跑一个，随插件卸载中止）。统计用当天中位价归一化、按钟点取各天的中位数（平均数会被库存稀薄时的尖峰带偏）。
  整体的时段差要够大（4%）、而且前一半日子找到的时段在后一半日子里还成立，才说几点便宜；不然就说“差别不大”或“不能当规律”。2026-12-29 实测：38 种物品的整体日内差约 2–3%；挂单数量倒是很稳（晚上 8 点到 12 点最多）。
- 大盘（`dsh-web/marketindex.js`，2026-12-29 用户要求）：用 Umbral 每小时那次读取里的每日价格算，不多发请求；算好的结果跟着 `sharedUmbral()` 的拍卖行一起缓存。
  曲线、7 天涨跌、离高低点多远（`levels`）= 每件物品的价格拆成“它自己平时的价格”和“当天的水平”（取对数，两边轮流算到不再变；当天水平是各物品的平均，两头各去掉一成），半路上架的物品卖满 7 天就算进来。和同一批物品直接比两天的价格对过：平均差不到 1 个百分点（合剂只有 6 种，差得多些）。**不要用逐日涨跌相加来画曲线**：每天去掉一成会越加越偏（消耗品 42 天算成 −5%，实际 +10%）。
  星期几（`chain`，逐日涨跌相加，只用来比相近的几天）= 当天和前后各三天（共七天）平均的差，趋势和偏差都抵消了。
  **规律要过两道检验才说**：每一周都用其余几周选出的最便宜、最贵的日子去对（七成以上对得上）；再把各周随机错开 20000 次，看碰巧出现这么不平均的七天（平方和）的机会，低于 5% 才算。只有第一道时，四条随机曲线里就有一条被当成规律；用“最贵减最便宜”代替平方和，结论隔天就会变。改规则后要跑 `test/marketindex_offline.mjs` 里的随机曲线。
  游戏里的窗口（`MarketIndex.lua`）走请求类型 `index`，和 `watch` 一样由 `index.js` 直接回答，不用 AI，一个槽位，十分钟内、同一天里不重问（插件自己一小时才读一次）。窗口里的建议只说图上那两组；最多等 12 秒，读不到时用一天内的上一份（`lastIndex`）。
  回答里的 `{{curve:1}}`（显示成 [看大盘曲线]）由插件的 `withCurve()` 加，模型不知道它；只有问题里带 `curve: 1`（游戏里已有这个窗口）才留下，旧插件会把它原样显示出来；记住的上一问一答里不带。
- **定时报告用 DSH 自带的自动化任务**（Schedule 服务，`ctx.get('schedule')`；用户要求 2026-11-28：每 2 小时自动跑一次“什么值得买卖”，间隔由用户设定），只在玩家在设置页勾选后才建：
  `every` 类型，间隔取 config.json 的 `marketHours`（1/2/3/4/6/8/12/24，默认 2；快照每小时一份，不给更短的），指令让它调用一次 `wow_flip_market`（默认视图）并写出最值得买、最值得卖的。
  目标是插件自己开的**一个**对话（store 里的 `#买卖行情（定时）`，和角色对话一样：`wowf` 预设、只读、审批 never、选好的模型），写满 `maxTurns` 轮就换新对话并改任务的目标（对话历史不会被裁剪，每次运行都要重读）。
  任务是普通任务，玩家可以在 DSH 的自动化任务页面暂停、删除；在那里删掉 = 关掉开关；在那里改的间隔，插件只在设置页重新选间隔时才覆盖。
  插件负责建、按服务器设置更新指令、改间隔、换对话、关掉时删除；设置存 `marketReport` / `marketReportId` / `marketHours`。**默认关**：发版会装到所有人电脑上，定时任务要花对方的额度。
  买卖时段统计不走定时任务：文件旧了由提问触发后台重算。

## 拍卖行按钮（`AuctionPanel.lua`，0.5.8）

- 用户要求（2026-11-30）：把常用物品加进拍卖行 favorites；在拍卖行加一个按钮，“点击按钮后，对比这些产品当前的价格是否值得买卖，选出来”，“对比过程走 AI MCP”。
- 只在玩家点按钮（或 `/dshc fav on|off`）时动：把 `Watchlist.lua` 里缺的物品 `C_AuctionHouse.SetFavoriteItem` 加进收藏（每 0.1 秒 10 个，收藏满了就停），
  记在 `DSHChatDB.ah.added`，`/dshc fav off` 只撤掉这些；加之前先撤掉 DSH 以前加的、清单已经去掉的物品（0.5.12：0.5.11 从 80 种减到 40 种后旧收藏留着，用户指出）；然后走暴雪自己的 `AuctionHouseFrame:QueryAll(AllFavorites)`（“购买”页随之显示这些收藏），
  从 `C_AuctionHouse.GetBrowseResults()` 取清单物品的最低一口价和数量（最多等 8 秒，不全就 `RequestMoreBrowseResults`），用 `Core:AskLive` 随问题发上来（请求里的 `live`）。
  玩家在拍卖行忙（购买确认、弹窗、输入框有焦点：`Core.AuctionHouseBusy`）时不动。C_AuctionHouse 不是受保护函数，但购买只准由玩家点击或按他自己设的键触发（盯盘的 [买]，见下），其余在暴雪或 Auctionator 自己的按钮里。
- 插件端 `lib/liveprices.mjs`：`index.js` 校验 `live`（最多 200 项，数字范围），连同设置页的服务器和阵营存到 `<dataDir>/ah-live.json`（只留最新一份），提示词里只说“读到了 N 种现价”，不放价格。
  `wow_flip_market` 读它（15 分钟内、同一服务器和阵营才算），用游戏现价替换快照的最低价和数量，参考价（市场价、历史价、日销量）仍来自网上；这时不读快照的挂单阶梯（比现价旧）。
- `Watchlist.lua` 和 `watchlist.js` 由 `tools/update-watchlist.mjs` 一起生成（只重写 Lua：`--lua`）；`test/market_offline.mjs` 核对两份一致。新文件要完整重启游戏才加载。
- 按钮在窗口上方右侧：窗口下方是暴雪和 Auctionator 的标签页，再往下常是玩家头像框（2026-11-30 截图）。没在游戏里验证过的：包这类非商品物品用 `MakeItemKey(id)` 加的收藏能否被收藏搜索找到。

## 盯盘按钮（`Scanner.lua` + `dsh-web/umbral.js`）

- 用户要求（2026-12-29）：拍卖行加一个按钮，持续扫描常用物品，给出现在能收的。只由玩家点按钮开始，关掉拍卖行就停；扫描只读价，不上架、不加收藏。
- **购买（用户同日要求“点一下购买”）只准在玩家点 [买 N 个] 时发生**，不准自动买。`StartCommoditiesPurchase`（文档标了 HasRestrictions，要点击）只问总价；
  `ConfirmCommoditiesPurchase` 才付钱（文档没标），所以报价不高于按钮上的总价（低一成以上也不算，要第二次点击）、且不超过 100 金（`ONE_CLICK`，用户 2026-12-29 定的）时下一帧自动确认；更贵但没超过“最高收价 × 件数”，要第二次点击；超过就取消。
  客户端要是不许自动确认（ADDON_ACTION_FORBIDDEN / BLOCKED），记下 `DSHChatDB.ah.twoClicks`，以后都点两下。付款后没回音不重试，叫玩家看邮箱。
  买过的件数记在 `taken`，从“一次最多收半天销量”里扣。一行刚换物品 0.7 秒内按钮不认（列表会重新排序，防止点错）。装备、包这类逐件拍卖的不给按钮，点行进暴雪的购买页。
  没买到就马上重读那件物品的挂单，并在 `DSHChatDB.ah.log` 记一条（最近 20 笔，包括报价变贵而没买的，写着点的时候价格读了多久；`/reload` 或退出角色后才写进存档）。ForeverAuctionSniper 扫描时（`ForeverAuctionSniper.Scanner.running`）盯盘让开并写明；没有使用它的代码。
- **声音和购买快捷键（用户 2026-12-29：“加一个声音提醒 放在菜单里 可关闭。菜单里可以设置快捷键 默认没有 不需要画面提醒”）**：都在 DSH 菜单里设，不准加画面上的大字提醒，快捷键不准有默认值。
  键存在 `DSHChatDB.ah.buyKey`，用 `SetOverrideBindingClick` 绑到 `DSHChatBuyKey`，只在盯盘开着时绑，停了、进战斗就 `ClearOverrideBindings`：不改玩家自己的按键设置。
  按一下 = 点面板上第一个看得见的 [买 N 个]（`PressKey` → `Buy`，规则一条不少：0.7 秒、100 金、最高收价）；那一行不在眼前就只翻过去，不买。一次按键最多一笔，不准改成按住连买、不准改成绑滚轮。
- **拍卖行界面中英双语（用户 2026-12-30）**：`Scanner.lua`、`AuctionPanel.lua`、`MarketIndex.lua` 和菜单里拍卖行的几项，每条文字写成 `T("中文")`，英文在 `English.lua`（格式符同样的顺序）；`DSHChatDB.lang = "en"` 是英文，默认中文。
  DSH 聊天、发给 DSH 的问题、AI 回答一直是中文（用户同日：“DSH 聊天是中文，不用变”）。大盘窗口的句子和盯盘的错误由插件端给：请求带 `lang: "en"`（`marketindex.js` 的 `PHRASES`）；拍卖行名字由游戏插件自己换（`Core.House`）。
  `test/language_offline.py` 核对没有漏掉的；面板的列很窄，新文字要短。
- **整批利润超过 1 金（`MIN_PROFIT`，用户 2026-12-29 定的）才给 [买]、才提醒、才算进“收（N 笔）”**：`OnTiers` 在 `Judge` 之后把不够的改成 `small`，`Judge` 本身不变（要和 `lotFromLadder` 一致）。点了以后总价涨到赚不够 1 金的，也不买。
- **有 [买] 的行一直重读**（`Oldest`：每 5 秒，一分钟后每 15 秒，两次之间隔 2 秒），玩家搜索后的 45 秒里也读（只隔 3 秒，不碰购买页）。
  起因（2026-12-29）：用户点 7 个 Dreamfoil 没买成，当时盯盘因为 [DSH 买卖] 的搜索停着，按钮上的价格是停之前读的，货早没了。批量查价和单件查价的连续失败分开计数，不然重读成功会让“批量一直失败”停不下来。
  重读一次没回音，按钮留着、几秒后再读（`f.missed`），连着两次才撤；每次回音或失败之后先让批量查价走（`nextLive`），一件一直没回音的物品既不能停掉盯盘，也不能占住它（2026-12-29 模拟里两种都出现过）。
- **购买页什么时候重新听事件**：只有会填满购买页列表的搜索（`Hook` 里值为 true 的四个）立刻恢复；单件搜索、停止盯盘、失败都走 `UnmuteSoon`，等我们那次搜索的回音过去，否则购买页的列表会变成我们查的 40 种。
- 付款途中的 `AUCTION_HOUSE_SHOW_ERROR` 不带物品，可能是别的操作的错误：等 `COMMODITY_PURCHASE_SUCCEEDED/FAILED`；12 秒都没有就按“不确定”算（记进半天的量，60 秒不再给按钮），不能说没买成，否则会付两次。
- **“卖”页点一行 = `AuctionHouseFrame:SetPostItem`**（背包右键的同一个入口），不是购买页（用户 2026-12-29 指出）。插件不定价、不上架。提示的最低价等暴雪出售页自己的那次搜索回来再说（3 秒没回来才用盯盘读过的价，超过 30 秒写明多久以前），最低的是玩家自己挂的就不叫他压价。
- 面板分“收”“卖”两页：卖页 = 现价比 14 天均价和长期均价里高的那个高多少（和 `wow_flip_market` 的“值得卖”同一条线，15%），背包里有的排前面（`GetItemCount`）。
- 一轮里没读到的物品（客户端没加载过资料的，批量查价会漏掉：2026-12-29 游戏里 40 种只回 28 种，漏的全是新加进清单的）：开始时先加载资料（最多等 5 秒），还漏的逐个查（每轮 5 种，每种隔 2 分钟）。
- 盯的物品 = 清单 40 种（`watchlist.js`）+ 消耗品（`consumables.js`，2026-12-29 按用户要求加入）+ 玩家用 `/dshc scan add` 加的最多 20 种，现在共 158 种。
  **单价低于 10 银的不盯**（用户 2026-12-29：“移除 feather arrow 这种价格低于10银的东西”）：生成时按 Umbral 的市场价去掉（`USE_PRICE`），40 种里的 Runecloth 记在 `WATCH_SKIP` / `Watchlist.lua` 的 `skip`，只有盯盘跳过它。40 种清单重新生成后，要再跑一次 `--consumables`。
  消耗品清单只给盯盘和大盘用：收藏、买卖行情、时段统计仍然是 40 种。由 `node tools/update-watchlist.mjs --consumables` 生成（Umbral 一次请求；全区平均每天至少卖 12 个、12 金的才收，箱子、委托书、营地家具、生鱼不算），
  同时写进 `Watchlist.lua` 的 `consumables`。对过 Umbral 的团本消耗品页（39 种）：只差一天卖 2 瓶的 Flask of Natural Swiftness。
- 一轮 = 分批 `C_AuctionHouse.SearchForItemKeys`，每批最多 40 种（`BATCH`；游戏里验证过一次能查 40 种，更多没试过），一批接一批，全部查完再等 12–18 秒；最低价到了收价线的物品再各发一次 `SendSearchQuery` 数低价件数（每批最多 3 种，去掉玩家自己挂的）。
  一批被玩家的搜索打断，让开之后重查同一批；晚到的上一批结果不算数。放弃的那次搜索 12 秒内可能还会回话（`owed`），这段时间不让暴雪的购买页听到它的失败，否则会显示 “Internal auction error”（2026-12-29 用户截图，原因是推断的；`DSHChatDB.ah.errors` 记着每次失败是谁的搜索）。
  `Judge` 和 `foreverah.js` 的 `lotFromLadder` 是同一套规则，改一边就要改另一边（`test/scanner_offline.py` 用 400 组随机挂单核对两边一致）。
- **扫描不调用 AI、不占回信槽位**：判断都在 Lua 里做。只有收价线从插件端来：请求类型 `watch`，每小时一次，`index.js` 直接回答（最多三个槽位，不进会话）。
  **每次开始盯盘都重新要一次，拿到之前不列、不给 [买]**：玩家可能刚在设置里换了服务器，旧的收价线是别的拍卖行的。回答第一行带拍卖行名字，面板和聊天框都写出来；`E2` = 这个服务器没有来源，手里的也作废。
  玩家的提问排在它后面，所以 Umbral 最多等 12 秒、Forever AH 总共最多 30 秒。
- 收价线（`umbral.js`）：参考价 = “14 天均价、昨天、今天”里最低的，收价线 = 按参考价让 5% 卖出、扣 5% 手续费后净赚 30% 的买价，一次最多收半天的销量。
  2026-12-29 用 29 种物品 30 天逐小时价格回测：60 次里 58 次在 3 天内回到目标价；但 86% 的低价到下一份每小时快照就没了，而且多数只有几件，所以要在游戏里扫、要数件数。
- 数据源：**Umbral Market**（umbralmarket.com/forever 的公开 JSON 接口，免费、不要密钥；要求：每个拍卖行每小时读一次，页面上放可见的来源链接）。
  和 Forever AH 同一份快照对过：最低价、数量 40/40 一致；整个拍卖行 0.2–0.5 秒，Forever AH 当时要 17 秒。它的日销量是 TSM 的真实成交（全区平均，按本拍卖行挂单量放大），Forever AH 的“日销量”把撤单也算进去。
  读不到或快照超过 6 小时就退回 Forever AH（日销量按十分之一算，在跌的不列）。
- 暴雪的“购买”页和我们共用一份搜索结果：扫描期间临时注销 `BrowseResultsFrame` 的三个 BROWSE 事件，结果到了再恢复，玩家的列表就不会被换掉。
  玩家或别的插件一搜索（`hooksecurefunc`），扫描马上让开 45 秒（有 [买] 的行除外）；购买确认、输入框、上架、开着购买页时也不扫。
- `SearchForItemKeys` 一次查 40 种在游戏里可用（2026-12-29）。连续 3 次没有结果会自己停下并说明。
- 收价线的格式：`id,参考价,最高收价,件数,日销,平时价,卖价参考,7天%,成交率%,30天低,30天高`，后七个只给面板看，没有就空着；总长限 12000 字节（三个槽位；158 种约 8000 字节），超了从后面的物品开始省掉这七个数。
- 没在游戏里验证过的：一次点击买完（自动确认）、漏读物品的补查、分批查 158 种、从“卖”页放进出售页。

## 测试

- `py -3.12 -X utf8 test/scanner_offline.py`：盯盘（拍卖行是模拟的，收价线走真实的独立桥接）；`node test/umbral_offline.mjs`：收价线、退回 Forever AH、缓存。
- `py -3.12 -X utf8 test/language_offline.py`：拍卖行界面每条中文都有英文、格式符一致。
- `node test/marketindex_offline.mjs`：大盘指数、星期规律（含随机曲线）、文字、窗口用的数据；`py -3.12 -X utf8 test/index_offline.py`：游戏里的大盘窗口（记录每条线、每段文字的位置，不出界）。
- `py -3.12 -X utf8 test/e2e_offline.py`：第 13 项测拍卖行按钮（C_AuctionHouse 和拍卖行窗口是模拟的）。需要 `../compact-minimap/tools/vendor` 里的 lupa（Lua 5.1）。第 9 项测快捷菜单（菜单是模拟的：
  真实的 Blizzard_Menu 行为要对照 Gethe/wow-ui-source 的 `forever` 分支，并在游戏里点一遍）。第 10 项测采购清单
  （Auctionator 是模拟的：真实行为对照游戏目录里 Auctionator 的 `Source/API/v1/ShoppingLists.lua` 和 `Source/Tabs/Shopping`）。
  第 11 项测地图位置（C_Map、QuestieDB、Questie ZoneDB 是模拟的：worldmap 链接点了能不能放标记要在游戏里点一下确认）。
- `node test/web_plugin_offline.mjs`：插件 + 假宿主，测会话续接、重置、超时取消、卸载后不写、管道被占重试、零未捕获错误。
- `node test/setup_offline.mjs`：找游戏目录（假的 WoW 目录树）、游戏开着/关着时的安装行为、没有游戏目录时插件照常运行、升级检查（假的 GitHub）。
- `node test/wowf_policy_offline.mjs`：工具策略（白名单、网址检查、按服务器换价格工具、按会话隐藏、卸载后解除）和 `prompt()` 的服务器/价格说明（欧服、美服、国服）。
- `node test/market_offline.mjs`：Forever AH 的买卖行情（清单、入手上限、挂单阶梯、缓存和排队、忙时重试和旧结果兜底）和买卖时段统计（合成的逐小时价格）；wowauctions 页面数据（`test/fixtures/` 里存的 `__NEXT_DATA__`）解析、判断规则、缓存。
- 改完这两个都要全过，再重启 dsh web，在游戏里 `/reload` 后 `/dshc test`。

## 日志和状态

- `%APPDATA%\DSHBridge\web-bridge.log`：dsh web 插件；`bridge.log`：独立桥接；`tts-engine.log`：语音引擎。
- `%APPDATA%\DSHBridge\web-sessions.json`：角色 → DSH 会话。
