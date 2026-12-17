# AI Daily Digest

一个面向 AI/LLM 资讯的每日流水线：并发采集 HuggingFace Papers、arXiv、GitHub
Trending、RSS、Hacker News、Lobsters、Stack Exchange、Reddit、X 与中文公开平台，
通过 OpenAI 兼容接口生成中文摘要，最后输出 HTML 日报。

## 初始化

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

CI 或需要完全复现当前验证环境时，改用 `requirements.lock`。

在 `.env` 中配置 `LLM_API_KEY`。模型、来源、板块和新鲜度阈值位于
`config.yaml`。

Reddit、YouTube、Bluesky 由 `last30days-skill` 提供。本机已安装时会自动发现
`~/.codex/skills/last30days-en`，也可以用 `LAST30DAYS_EN_SKILL_DIR` 指向 skill 目录。
未安装或单一平台不可用时只跳过对应来源，不会中断整份日报。

X 默认通过开源 `twscrape` 直接采集，不需要付费 API Key。需要自己的 X 登录
会话；本地配置方法见下文。缺少会话时只跳过 X。旧 `last30days` 的付费 X 后端
已从默认来源列表移除，不会自动回退到付费接口。
日报的 `LLM_API_KEY` 和新 X 会话环境变量不会传给第三方采集脚本。
YouTube 优先使用项目锁定的 `yt-dlp` 采集公开视频信息；若本机或云端 IP 被
YouTube 机器人验证拦截，可配置 `SCRAPECREATORS_API_KEY` 作为备用通道。
Bluesky 需配置 `BLUESKY_HANDLE` 与 `BLUESKY_APP_PASSWORD`，未配置时自动跳过。

业界动态中的 Anthropic、Qwen、DeepSeek 和 Kimi 直接读取各自官方发布页面。
Anthropic 不再依赖社区维护的 RSS 镜像；Qwen 也不使用已经长期停更的旧博客 RSS。

## 使用

```powershell
# 配置、模板和凭据健康检查（不访问网络）
.venv\Scripts\python.exe -m src.main --check

# 不调用 LLM，验证采集与渲染
.venv\Scripts\python.exe -m src.main --no-llm

# 完整日报
.venv\Scripts\python.exe -m src.main

# 历史日期；不支持历史回放的数据源会明确跳过，且不会覆盖 latest.html
.venv\Scripts\python.exe -m src.main --date 2026-07-10

# 测试
.venv\Scripts\python.exe -m pytest
```

输出位于 `output/YYYY-MM-DD.html`。只有当天报告会更新 `output/latest.html` 和
供静态站点使用的 `output/index.html`。
应用日志保存在 `logs/run.log`，按 5 MB 自动轮转并保留 5 份。
最近一次运行的机器可读状态保存在 `output/run-status.json`。

每期候选与实际刊登结果保存在 `history/editorial/YYYY-MM-DD.json`，包含合并目标、
过滤阶段、站内热度百分位及入选依据。历史回补和 `--no-llm` 调试的选稿日志写到
`logs/editorial/`。云端随 `digest-history` 保留最近 31 天选稿日志，Pages
只发布日报及汇总状态，不发布原始选稿日志。可明确诊断的来源连续 3 期采集异常时，正常运行会在
GitHub Actions 摘要中提示；成功采集但没有新文章会重置计数。

可识别的模型和开发工具版本发布会合并多篇报道，优先链接官方来源。跨天台账会保留
可验证的新增权重、API 开放或正式可用进展，并链接上一期。热度按同一来源的候选
计算百分位，用于辅助排序。

论文入选要求原始标题或摘要体现大模型、生成式模型或相关系统研究。仅有
`benchmark`、`dataset` 等通用术语的论文会在质量筛选前被排除。Hugging Face
按榜单日期从近到远查找候选，先排除已刊出和弱相关论文，再在各日按点赞取稿，
最多回看前三天。

Hacker News 自帖会直接使用帖子正文；高热外链会在通过公网 URL 安全检查后提取
文章正文。无法获得足够正文的条目会被跳过，避免生成“来源信息不足”的空洞卡片。
模型生成的点评会经过低价值表达过滤；页面每个板块默认展示前 4 条，其余内容可以
按需展开。相同模型、链接和正文的摘要会缓存 30 天，降低重复调用成本；批量摘要
失败时会自动拆分重试。海外社区使用 1~2 句、约 40~90 字的简体中文速读，
英文摘要会重新生成，最终失败时明确提示摘要暂不可用；其他板块仍可降级为原文。
遇到 HTTP 401/403/404 等鉴权或模型配置错误时停止本轮摘要请求，避免无效拆分重试。
空响应或输出达到 token 上限时直接拆分批次，不再重复请求原批次。默认每批 3 条，
整个摘要阶段受 `llm.total_timeout_seconds` 限制（默认 900 秒），请求超时和重试等待
也受剩余预算约束。预算耗尽后保留缓存及本轮已完成摘要，其余条目使用降级展示，
继续渲染、归档与发布。`run-status.json` 的 `summary_status` 记录摘要成功数、降级数
及是否耗尽预算；数量以摘要阶段的候选为准，之后仍会经过质量筛选。

中英文社区条目须在原始标题或正文中包含明确的 AI 相关信息；来源名、链接、
账号句柄及模型生成的摘要不作为相关性依据。中文搜索结果提供有效发布日期时，
还会校验是否位于配置的采集时间范围内；日期缺失的条目仍须通过相关性与质量筛选。

页面顶部「今日必读」从最终入选正文的文章中按质量和板块覆盖选取最多 5 条。
每条显示一个短标题和一句关键变化。点击标题可跳转到完整摘要，一手来源另有直达链接。
必读须有论文、官方发布、项目原文或作者原帖支撑，摘要引文须能在正文中找到。
同一事件最多入选一条。
页尾折叠展示未刊出内容的板块，并根据当期采集状态解释原因。
「选稿明细」默认折叠，按板块列出落选稿件的出处、摘要与素材、评分及落选步骤。
素材过长时显示用于摘要的篇幅，无摘要的稿件直接展示已有采集素材。

「论文动态」包含测评、推理与思考、推理优化、数据与数据集、Harness 与框架和智能体专题。
arXiv 与 Hugging Face 的论文按标题分流，每篇只归入一个专题。当期有入选论文的专题才会显示。

各板块优先展示正常入选的内容，不足两条时可用有独立正文的相关候选补位，并标注「补充报道」。
社区与 GitHub 正常入选分别需要至少 60 和 160 个非空白字符。素材较短的补位稿直接展示原始素材，
标题复读、互动统计模板及模型生成的摘要不能充当独立正文。各板块仍遵守原有去重和数量上限。
GitHub 会为最多
`sources.github.content_fetch_limit` 个匹配候选并发补读 README 与最新 Release，
补读失败时保留已有素材，再由质量筛选决定是否展示。

「今日必读」默认要求质量分至少 65、原始素材至少 160 个非空白字符，且具有可用摘要；
缺少细节或摘要降级的条目不会入选，合格内容不足时可少于 5 条。
门槛由 `must_read` 配置。论文摘要按问题、关键方法与结果、适用限制组织，
保留实验条件并明确归因；GitHub 的性能宣称同样保留项目方口径。

「中文开发者订阅」默认只使用作者订阅，最多展示 3 条，暂无合格内容时隐藏板块及导航入口。
AI 相关的观点、技术观察和开发经验均可入选，选稿仍会检查原文信息量并过滤广告。
中文关键词搜索由 `sources.last30days.chinese.enabled` 控制，当前关闭。

### 我的关注与搜索主题

首页「我的关注」汇总当期已刊文章，展开主题可跳转到正文。同一篇文章可以命中多个主题，
每个主题只统计一次。没有合格稿件时标记「本期无入选」。关注主题不占独立的论文专题名额。

- **AI for Science** 关注科学发现、材料和分子研究、科学计算等 AI 应用。
- **AI 量化投资** 关注机器学习与因子挖掘、交易策略、资产定价和投资组合优化的结合。
  模型压缩中的量化不计入投资主题，交易指标 RSI 不计入递归自我改进。

两个方向均接入 Hacker News 和英文社区搜索，也参与论文、GitHub 和趋势匹配。
arXiv 的采集范围扩展至计算工程、计算物理和量化金融的交易、组合管理与统计分类，
沿用现有选稿门槛。

除通用模型查询外，Hacker News、X 和英文社区还搜索递归自我改进（RSI）、个人智能体
（Personal Agent）、电脑操作（Computer Use）、智能体协作（Agent Teams）、智能体技能
（Agent Skills）和 MCP Apps。具体搜索词在 `config.yaml` 的 `sources.hackernews.queries`、
`sources.x_twscrape.queries` 和 `sources.last30days.english.queries` 中。
英文社区保留原有 `topic`，最多追加 4 条查询，共享结果数和超时限制。同一条查询可以用 OR
组合多个关键词，Hacker News 按关键词分开查询。
配置多条查询时使用默认搜索深度，避免快速模式只保留第一条。删除附加查询即可恢复快速模式。

论文、GitHub 热榜与社区选稿复用 `src/topics.py` 的中英文匹配规则。只有出现 LLM、
AGI 等上下文且没有交易指标、重复性劳损等干扰词时，才会按英文缩写 RSI 识别主题。
标题命中的文章会显示主题标签，论文沿用现有专题优先级，趋势仍需满足跨日和多来源门槛。

「中文媒体」的量子位来源会在摘要前补读 `.article` 正文，每次最多 6 条、3 个并发，
连接和读取超时分别为 5/10 秒；失败时保留原有 RSS 摘要。上限由
`sources.rss.content_fetch_limit` 和 `content_workers` 控制，单个 feed 使用
`fetch_content` 与 `content_selector` 开启和指定正文容器。
`run-status.json` 的 `source_status.rss.feeds` 记录逐源状态、补读数量和 RSS 全文数量。
RSS 若只提供搜索页链接且没有有效文章地址，卡片会展开已经收到的 RSS 全文，
并标注「展开全文（RSS 未提供原文直链）」，避免将搜索页作为原文入口。历史报告随页面保留全文，
不依赖额外文件；源站正常提供文章地址时仍使用文章链接。

### 扩展信源与选稿诊断

DEV Community 和 Product Hunt 补充海外社区候选。DEV 通过公开文章接口取得正文，
Product Hunt 按平台活动时间发现产品，并在取得足够素材时送入选稿。
Hugging Face Hub 使用模型仓库创建时间和模型卡，重点 GitHub 仓库使用正式 Release 的发布时间。
GitHub Changelog、Ai2 和 Mistral 接入「业界动态」，均保留原始发布时间。
Stack Exchange 使用问题正文，Lobsters 优先使用帖子描述，并限量补读外链。

`run-status.json` 的 `source_funnel` 按来源记录上游返回数、进入选稿的候选数、
含独立正文的条数、通过选稿的条数、实际刊出数和落选阶段。上游未提供可计数结果时返回数为
`null`。连续三期明确返回零条时，GitHub Actions 摘要会给出提示。
官方网页另有 `min_parsed_items`，按时间过滤前检查列表解析量；解析异常和内容过期各有状态。

日更把摘要前和摘要后可回放的选稿快照存入 `digest-history` 产物的 `selection-replay/` 目录。
下载并解包后，可在本地对同一批候选比较新旧配置：

```bash
python -m src.selection_replay --directory history/selection-replay --days 14
python -m src.selection_replay --directory history/selection-replay --stage post_llm --candidate-config candidate.yaml
```

回放输出逐源保留数及增减名单。默认用该期实际选稿结果作对照，也可通过
`--baseline-config` 指定旧配置。可回放的期数从启用快照的第一期开始累积。

历史归档同时生成 `feed.xml`，每期 RSS 条目链接到当天日报，并列出已刊出的精选标题。
本地生成日报后运行 `python -m src.history` 即可生成同一份 RSS。
公开站点通过首页和归档页上的「RSS 订阅」访问。

### 事件聚合、趋势和开发工具追踪

开启 `dedup.cross_source.enabled` 时，选稿会优先保留官方发布。除了已有的版本号匹配，
系统还能识别「Meet Skydive」和「推出 Skydive」这类同名新品发布。摘要后再检查跨来源
报道，要求原始标题有共同的英文关键词、数字一致、中文摘要有原文引文且用词高度重合。
卡片最多保留 4 个相关链接和 2 条标明出处的原文节选。补充信息不会进入官方摘要。
「今日必读」额外对照素材检查标题和速读中的数字、部分单位、直接引语和发布预告。
匹配失败时保留正文并提示待核对。该检查无法判断所有实验条件或验证来源本身是否属实。

「趋势洞察」读取 `history/editorial/` 中有配套归档页的已刊记录，按标题关键词归类。
近 7 天同一主题至少有 3 条不同事件、覆盖 2 个来源和 2 天且包含本期时才显示，
最多列 3 个主题和各自的当日、历史原文入口。连续 14 天资料齐全时显示与前 7 天的条数差。
条数只衡量本报覆盖情况。主题词维护在 `src/insights.py`。有新增里程碑或已跟踪的 PR
合并时，「重点事件追踪」提供上期和本期入口。

「AI 开发工具追踪」复用 `sources.discovery.release_repos`。每个仓库额外读取最近更新的
最多 100 条 Issue 和 PR，默认回看 48 小时，分别选取一条已合并 PR、待合并 PR 和开放
Issue。后两者分别要求评论与赞数之和至少为 1 和 3，已关闭但未合并的 PR 不刊出。
处于不同阶段的稿件分开标注，优先展示 Release 和已合并 PR，并兼顾不同项目。
关闭 `sections.tools.enabled` 后停止请求 Issue 和 PR，Release 仍可进入 GitHub 热榜。
「技术博客与深度阅读」从 `sources.rss.feeds` 中 `section: reading` 的订阅源优先读取
全文，过滤篇幅不足 300 字符的稿件。关闭 `sections.reading.enabled` 即可停用。
论文专题和切换入口保留在各资讯板块之后。

## Windows 定时任务

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Time 08:00
```

注册脚本会提前检查虚拟环境、`.env` 和时间格式；定时入口在抓取前执行健康检查。

## GitHub Actions 云端定时任务

仓库根目录的 `.github/workflows/ai-daily-digest.yml` 会在每天北京时间 07:20
自动运行，也支持在 Actions 页面手动触发。任务安装锁定依赖、生成日报，并把
`output/` 发布到 GitHub Pages，因此本机休眠或关机不会影响执行。固定主页始终
显示最新一期；`archive.html` 提供历史入口，云端会滚动保留最近 31 天的日报。

历史文件保存在保留期为 31 天的 GitHub Actions Artifact 中。每次运行会恢复
上一份归档、加入当天日报并清理过期文件；仓库本身保持只读，不会自动产生提交。
摘要缓存也保存在这份 Artifact 中，因此云端每天运行时可以跨任务复用。

首次启用需要在 GitHub 仓库中完成以下设置：

1. 在 `Settings → Secrets and variables → Actions` 新建仓库 Secret
   `LLM_API_KEY`。
2. 在 `Settings → Pages` 把 `Build and deployment` 的 Source 设为
   `GitHub Actions`。
3. 如需免费 X 采集，在同一页面新建两个 **Repository secrets**：
   `X_AUTH_TOKEN` 填浏览器的 `auth_token` 值，`X_CT0` 填 `ct0` 值。
   工作流仅在生成日报步骤注入这两个 Secrets；本地会话不会自动同步到 GitHub。
   不要使用 Variables，也不要上传 `.private/` 会话文件。
4. 如需 Bluesky 内容，新建 `BLUESKY_HANDLE` 和 `BLUESKY_APP_PASSWORD`；
   App Password 不要使用主账号密码。
5. 如需在云端稳定采集 YouTube，可新建 `SCRAPECREATORS_API_KEY`；不配置时
   仍会尝试免费的 `yt-dlp` 通道，遇到平台机器人验证则只跳过 YouTube。

云任务会按固定提交下载两个社区采集引擎，不会跟随上游 `main` 分支自动漂移。

本地修改需提交并推送到 `main`，云端才会使用新采集器与工作流。设置好两个 X
Secrets 后，可在 Actions → AI Daily Digest → Run workflow 手动验证，查看生成
日报步骤中的 `X 免费采集` 状态及数量。`ok` 表示有采集结果，最终是否展示仍由
去重与选稿决定；`missing_credentials` 表示 Secrets 未注入，`failed` / `partial`
则需检查登录会话或云端网络。失败不会阻止其他来源生成日报。

日报页面可以公开访问，但 API key 只在 Actions 运行时注入，不会进入仓库或
Pages 产物。GitHub 的定时触发可能延迟数小时，也可随时手动运行。

### 独立定时触发

`ops/digest-scheduler/` 包含 Cloudflare Worker，在北京时间 07:20（UTC 23:20）
调用 GitHub 的 `workflow_dispatch` 接口。GitHub 自带定时仍可兜底。两条定时路径
共用工作流的并发控制，发现当天的 Pages 早报已发布就跳过构建。手动补跑默认重新生成。

部署时，为 `YabingHu/efficiency_tools` 创建仅限该仓库、带 `Actions: Read and write`
权限的 GitHub fine-grained token。从 `ops/digest-scheduler/` 执行以下命令，
在交互提示中粘贴 token。每次轮换 token 时也用同一条 `secret put` 命令。

```sh
npx wrangler login
npx wrangler deploy
npx wrangler secret put GH_DIGEST_DISPATCH_TOKEN
```

可在 Cloudflare Worker 的 Cron Triggers 页面确认 23:20 UTC 的触发配置，
并在运行日志里核对 GitHub 接收的运行编号。

## 中文作者订阅

「中文开发者订阅」通过 `sources.cn_authors` 订阅微博的宝玉xp、蚁工厂、karminski-牙医、
歸藏的AI工具箱、Barret李靖和 AIGC·非著名程序员，以及知乎的苏剑林、刘聪NLP、李博杰和 BBuf。
采集最近 48 小时内的 AI 相关内容，复用日报去重和质量筛选。
在 `sources.cn_authors.authors` 添加作者，每条填写 `platform`、`id` 和 `name`。
微博使用 `weibo` 和数字 UID，知乎使用 `zhihu` 和主页 `/people/` 后的标识。
当前配置校验允许最多 10 个账号。
安装、登录及云端专用 Secret 配置见[中文来源接入说明](docs/chinese-source-pilot.md)。

## 免费 X 采集

在本地终端执行（不需要向助手提供密码或 Cookies）：

```powershell
# 交互式保存登录会话，输入内容不会显示
.venv\Scripts\python.exe -m src.x_setup

# 单独验证 X；不会调用 LLM，不会覆盖日报或消耗付费 X API
.venv\Scripts\python.exe -m src.x_setup --check
```

浏览器登录 `https://x.com` 后，打开开发者工具 F12 → Application（应用）→
Cookies → `https://x.com`，将 `auth_token` 和 `ct0` 的 **Value 值**分别粘贴
到命令提示中。无需复制全部 Cookie，也无需提供账号密码。

会话保存在 `.private/x-cookies.json`，运行时数据库为 `.private/x-accounts.db`。
整个 `.private/` 已被 Git 忽略，不在 Pages 的 `output/` 或归档的 `history/` 中。
不要分享、提交或公开这些文件。环境变量 `X_AUTH_TOKEN` + `X_CT0` 优先于本地文件，
两项必须同时设置；如 `.env` 中已有旧值，请清除或更新，避免覆盖新保存的会话。

`sources.x_twscrape` 控制账号名单、搜索词、48 小时窗口和数量限制。默认串行采集
8 个账号，每个查询最多读取 5 条、整次最多保留 40 条；这些账号可按兴趣更换。
原文、作者、发布时间和互动数进入海外社区板块，复用现有摘要与跨天去重。
目前不承诺历史日期回放，历史报告会明确跳过 X。

云端使用 X 首页初始化请求签名。固定依赖 `twscrape==0.20.1` 原本使用
`x.com/tesla`，实测 GitHub Actions 对该路径收到 403，而同会话访问首页并采集成功。
兼容适配只替换这一初始化地址，不改搜索接口或登录配置；默认 HTTP 客户端即可使用。
需要单独排查时，运行 Actions 中的 **X Collector Check**，只检查 X，不调用 LLM
或发布日报；该工作流中的 curl 客户端仅用于兼容性对比。

`output/run-status.json` 的 `source_status.x_twscrape` 提供状态：

- `ok` / `empty`：采集到结果 / 本次未保留帖子；`empty` 本身不能证明登录会话有效。
- `missing_credentials` / `invalid_credentials`：未配置或配置格式不正确。
- `partial` / `failed`：超时、限流、登录失效、网络或依赖异常；保留已收到的条目。
- `disabled` / `historical_unsupported`：关闭来源或历史报告不支持。

Actions 的 `Generate daily digest` 步骤搜索 `X 采集诊断`，可查看同一组诊断信息。
`attempted_queries` / `completed_queries` 是尝试和完成的查询数；`received_items` 是
采集库返回的条数，`discarded_items` 是因时间、转推、重复或字段校验未保留的条数。
失败时还会输出 `failure_stage` 和 `account_diagnostic`：

- `authentication_failed`：X 返回认证失败（32）；更新同一次登录的两个 Cookie。
- `access_denied`：X 返回访问受限（326）；在浏览器检查账号验证或限制提示。
- `rate_limit_reported`：X 返回限流错误（88）；稍后重试并检查账号状态。
- `account_inactive`：采集库停用了会话，但未保存可识别的错误原因。
- `account_cooldown`：临时冷却，附 UTC 截止时间 `cooldown_until`；限流、网络或
  其他请求失败均可能触发，不能直接断言 Cookie 失效或 GitHub IP 被封。
- `unknown` / `unavailable`：没有可识别的账号状态线索 / 诊断读取失败。

`upstream_events` 保留触发错误的固定事件类别，补充冷却状态无法提供的原因：
`logged_out_web_page` 表示签名初始化收到未登录页面（不直接等同于 Cookie 过期）；
`rate_limit_response` 表示收到限流响应；`network_retries_exhausted` /
`connection_retries_exhausted` 表示网络重试耗尽；`web_signing_parse_failed` 表示
页面签名解析失败。HTML/Cloudflare 拒绝、异常 HTTP 状态及未知请求异常也有独立分类。
这些事件不会包含原始消息，未识别的日志直接丢弃；没有事件不代表没有上游错误。
`upstream_errors` 进一步提供白名单异常类型、已知出错阶段，以及异常携带的 HTTP
状态码和接口类别。例如 `HttpStatusError` + `web_page_fetch` + `403` 表示
初始化网页请求被拒绝，不能误判为搜索限流；`TypeError` 等则提示代码或依赖异常。
不输出异常消息、调用栈、完整 URL、请求头或响应正文。

状态中的 `errors` 仅包含错误类型；账号诊断只输出固定类别、已知错误码、布尔值和时间，
不回显账号、Cookie、异常正文或原始响应。诊断不会重新登录或清除限流锁。登录失效后，在浏览器
重新登录，再运行配置命令；云端则更新两个 Secrets。限流时停止本轮请求，不自动
扩容账号或切换代理。免费通道依赖非官方接口，接口变化可能需要更新依赖。
