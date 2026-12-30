# Torrenta PT 聚合搜索实施方案

**评审稿 · 基线 0.4.11 / a12525f · 本阶段只交付设计**

采纳最新补充。电影按影片、TV 按剧集作品纵向分段，每段上方左海报右片名和简介，下方列出该作品的全部已返回种子。其余资源保持普通列表。单条和批量下载均先预填分类，用户确认后才取种、提交。取消确认不消耗站点下载次数。此约定覆盖原需求 §8.3、§8.8 的静默添加及 §11 的分组优先级。

## 1. 现有架构与改动边界

| 范围 | 代码事实 | 本次处理 |
|---|---|---|
| 前端 | [package.json](../package.json) 声明 Vue 3.5.39、Pinia 3.0.4、Axios 1.18.1、TypeScript 6.0.2、Vite 8.1.1；[src/main.ts](../src/main.ts) 注册 Pinia | 继续使用 Vue SFC、TypeScript、Pinia。无需新增路由库 |
| 页面 | [App.vue](../src/App.vue) 的 currentPath、routes、currentView 用 hash 切换 Dashboard 和 Settings，主区有登录门控与锁屏。顶部输入框绑定 torrentStore.searchQuery | 加 #/search 和高亮导航，保留原任务过滤框。沿用 1600px 容器、图标及移动端短导航 |
| UI | Tailwind 3.4.19、daisyUI 4.12.24、lucide-vue-next；[tailwind.config.js](../tailwind.config.js)、[style.css](../src/style.css)、useI18n | 使用现有 data-theme、glassmorphic、btn、badge、modal、table、CustomSelect 及中英文词条，不引入组件库 |
| 连接 | [api.ts](../src/services/api.ts) 的 Axios 拦截器将 baseURL 指向下载器，带 Cookie 并处理重新认证。Docker 固定同源，其他模式允许自定义地址 | PT 使用 appApiPath 和同源 fetch，避免请求或凭证送到下载器。区分应用会话过期和单站认证失败 |
| 下载器 | [factory.ts](../src/services/adapters/factory.ts) 仅实现 QBittorrentAdapter。torrent store 当前只有一个活动 driver，bootClient 后 triggerSyncLoop 轮询 | 保持单活动目标，不引入多下载器管理。切换连接时废弃旧目标的状态、分类预选和确认单 |
| 服务端 | [scripts/server.py](../scripts/server.py) 使用 Python 标准库、ThreadingHTTPServer 或 Unix socket，SafeTorrentaHandler 提供静态文件、应用 API、qB 反代。未见业务 WebSocket | 增加同进程 pt 包和单独路由分发，保留 /api/v2 代理。使用并行 HTTP 请求逐站回填 |
| 登录 | DockerTorrentaHandler 继承 DirectTorrentaHandler，使用 24 小时服务端会话和分作用域 qB Cookie。GatewayTorrentaHandler 要求可信 Unix 对端及管理员头。前端 [auth.ts](../src/stores/auth.ts) 管理登录与锁屏 | 继续经过 parse_request、authorize_request 和 get_app_path。所有 PT 操作校验服务端身份。登出、锁屏和会话失效中止展示，清空当前用户缓存 |
| 设置 | [app.ts](../src/stores/app.ts)、[settingsSync.ts](../src/stores/settingsSync.ts) 先读再全量写 user-settings，带失败重试。服务端有默认文件回退与写副本，sanitized_settings 只清理特定密码字段 | 复用 DATA_DIR、写锁、原子替换。PT 密钥独立存储，禁止进入普通设置、safeStorage 或配置导出 |
| 构建测试 | [Dockerfile](../Dockerfile) 使用 Node 20 构建、Python 3.11 Alpine 运行。Vite 输出 dist/public。Vitest 3、jsdom、Python unittest；[CI](../.github/workflows/test.yml) 当前跑 build 和 npm test | 以运行代码为准，部分手册仍记载 Nginx。增加 Python 测试和双入口打包检查 |

## 2. 现有添加流程与复用点

1. [Dashboard.vue](../src/views/Dashboard.vue#L638) 内嵌添加对话框。openAddModal 载入默认分类、首路径、暂停、队列及自动管理选项。文件选择和拖放走 [useAddQueue.enqueue](../src/utils/addQueue.ts)，[parseTorrentFile](../src/utils/torrentParser.ts) 解析文件树、Tracker 和原始 info 字节的 SHA-1。链接分支解析磁力或保留 URL。
2. [submitAdd](../src/views/Dashboard.vue#L1627) 以当前任务 id 调 splitDuplicates。普通添加可经 submitBatch 和 mergeTrackersForDuplicates 追加 Tracker。**PT 分支禁止走合并逻辑**，也不能把带个人 Passkey 的种子或下载链接传给浏览器解析。
3. executeAdd 构造 [AddTorrentOptions](../src/services/adapters/interface.ts)，[torrentStore.addTorrents](../src/stores/torrent.ts#L814) 补默认值。[QBittorrentAdapter.addTorrents](../src/services/adapters/qbittorrent.ts#L196) 把 files 作为 torrents 字段和选项组成 multipart，调 /api/v2/torrents/add。当前请求成功即返回 true，store 触发同步。PT 添加需要额外核实任务已出现。
4. 提取共用 AddTorrentModal、下载选项及路径选择逻辑。普通模式保留文件、URL、预览、合并和清队列行为。PT 模式锁定来源，显示搜索摘要，复用表单及选项类型。提交改传结果引用，由服务端代填文件字段并沿用同一 qB 添加接口。复用代理的目标、作用域 Cookie 和请求头构造，提取可读取上游响应的内部方法，不创建第二套 qB 登录或下载器客户端。

## 3. 分类和路径的真实来源

- [Settings.vue](../src/views/Settings.vue#L309) 管理分类与多路径。CategoryConfig 为 name 和 paths[]。[updateCategoryPath](../src/stores/torrent.ts#L294) 先用 editCategory 写入第一条路径，成功后才改本地。qB 的分类只有一个 savePath。
- [轮询](../src/stores/torrent.ts#L574) 读取 getCategories 并调用 [syncCategories](../src/stores/app.ts#L350)。新远端路径可插入首位，本地带路径的旧分类可能保留。torrentStore.categories 还合并已有任务及自定义分类。**匹配候选只取目标本次 /torrents/categories 的真实键**。读取失败要提示重试，不能视作空列表。
- [添加窗口](../src/views/Dashboard.vue#L1448) 选择分类后默认取 paths[0]，开启 autoTMM 时路径控件禁用。手动模式优先采用该目标已核实的 Torrenta 路径，未绑定时采用 qB 分类 savePath，无路径则省略 savepath 并明确显示下载器默认策略。若本地首路径与在线路径冲突，展示二者要求用户选择。历史路径没有目标归属时不得自动套用，切换目标后只信实时路径，额外路径需用户重新确认归属。
- 自动模式沿用 appStore.autoTMM，提交真实分类及 autoTMM=true，省略路径覆盖，提示由 qB 管理。手动模式按确认值传递。相对路径不自行拼接，联调核实实际落盘。参见 [qB WebUI 添加参数](https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-5.0%29#add-new-torrent)。不改全局偏好，不调用创建分类、移动或删除接口。
- 特别处理“不分类”。现有 executeAdd 把空串转为 undefined，store 会回填 defaultCategory。PT 确认单显式区分 pending、selected、uncategorized，最后一种提交时省略 category，禁止二次应用默认值。

## 4. 新增模块与执行顺序

    ResourceSearch.vue → usePtSearchStore → ptApi → /api/pt/*
        ├─ 搜索调度 → Provider 注册表 → Jackett / 原生 API / 自定义
        │              → 统一结果 → 作品归组 → 可选元数据补全
        └─ AddTorrentModal → 预检 → 用户确认 → 服务端取种、查重
                           → 现有 qB 代理公共方法 → 回读结果 → 刷新任务

适配器用 Python typing.Protocol 声明，外部实现按 provider_type 注册。接口采用现有 Python 命名风格，以下为拟定契约。

| 方法 | 输入与返回 |
|---|---|
| search(query, context) | 标准查询、截止时间、取消信号，返回站点结果列表与截断信息 |
| download_torrent(ref, context) | 只接受服务端内部引用，返回大小受限的种子字节 |
| get_torrent_detail(ref, context) | 按需补充原始分类、媒体标识和优惠。未支持时明确返回不可用 |
| test_connection(context) | 区分索引服务可达、配置有效、站点认证已验证或未知 |
| get_capabilities(context) | 查询模式、可用字段、分类表、详情和分页能力 |

增加普通 Jackett 站点只需配置；有特殊语义时增加独立映射或适配器。禁止上传任意执行脚本。详情补充只对主动查看、准备下载或确有必要的缺失项进行，遵守站规，不批量逐条访问详情。

## 5. 四站接入与证据

首批统一通过已有 Jackett 实例逐站访问。左列链接指向核对过的上游定义，表中分类为**索引器描述示例**。部署时记录 Jackett 版本并用实际 caps、搜索样本和站点页面复核。公开定义无法证明用户账号权限或当前站点可用性。

| 站点 / Indexer ID | Jackett 认证和搜索 | 分类、优惠及取种 |
|---|---|---|
| [M-Team / mteamtp](https://github.com/Jackett/Jackett/blob/master/src/Jackett.Common/Indexers/Definitions/MTeamTp.cs) | 站点 API Key，Jackett 以 x-api-key 请求原生搜索。支持关键词、影视 IMDb、TV 季集，并声明音乐及图书模式 | Category 映射如 419 电影 HD、439 Remux、402 TV HD。Status.Discount 映射 FREE、_2X_FREE、PERCENT_50、_2X_PERCENT_50、PERCENT_70，最后一种下载倍率 0.3。Jackett 通过 genDlToken 取得下载地址后取种 |
| [HDSky / hdsky](https://github.com/Jackett/Jackett/blob/master/src/Jackett.Common/Definitions/hdsky.yml) | Cookie 登录。普通关键词、电影和 TV 的 IMDb、季集、音乐 | 列表 cat 如 401 电影、402 分集、411 合集。按优惠图标解析倍率。下载使用表单 POST，交给 Jackett 处理 |
| [BTSchool / btschool](https://github.com/Jackett/Jackett/blob/master/src/Jackett.Common/Definitions/btschool.yml) | 用户名、密码和图片验证码，在 Jackett 交互配置。普通关键词、影视 IMDb 或豆瓣 ID、TV 季集、音乐 | 405 电影、406 连续剧。402 是资料，虽映射至 TV 也必须排除。图标解析倍率，Jackett 跟随列表下载链接 |
| [HaiDan / haidan](https://github.com/Jackett/Jackett/blob/master/src/Jackett.Common/Definitions/haidan.yml) | 用户名、密码和图片验证码，在 Jackett 配置。普通关键词、影视 IMDb 或豆瓣 ID、TV 季集、音乐 | 401 电影、402 电视剧、403 综艺。图标解析倍率，使用分组内下载链接。当前定义提示每组只能展示首条，结果页标明“站点可能仅返回部分版本” |

后三站定义均识别免费、双倍免费、五折、双倍五折、三折及双倍上传图标。不能据此保证截止时间、InfoHash、海报、简介或外部 ID 一定随 Torznab 返回。M-Team 的现有折扣映射也未覆盖一切可能值。对上游默认填充的普通倍率标注“索引器报告”，保留来源。

**选择依据**。M-Team 在 Jackett 内已使用原生 API，首期无需再存一份站点密钥。海胆优先验证当前版本是否仍截断，若要求完整版本且实测缺失，需取得站点允许的分组详情方式和脱敏样本，再实现独立补充适配器。其他站点同样以授权、稳定文档和实际缺口为启用原生接口的条件。不假设未验证的端点，也不绕过验证码或访问限制。

## 6. Jackett 调用与分类保真

按 [Jackett 查询说明](https://github.com/Jackett/Jackett#torznab) 使用 /api/v2.0/indexers/{indexerId}/results/torznab/api。仅导入时用 all 配合 t=indexers 和 configured=true。逐站 t=caps 获取能力，按支持范围选 t=search、movie、tvsearch 等。普通中英文关键词走 q，ID 和季集参数按能力传入，不支持则提示或用用户输入的关键词。测试 caps 只证明服务可达，验证站点登录要执行用户触发的受限实查。Jackett 的“仅免费”配置、分页上限和自身缓存会影响结果，应在诊断中说明。

[Jackett 分类实现](https://github.com/Jackett/Jackett/blob/master/src/Jackett.Common/Models/TorznabCapabilitiesCategories.cs) 在映射带描述时可生成站点专属分类。数字 ID 通常加 100000，非数字另行编码。按以下优先级处理。

1. 同时保存返回的标准 ID、专属 ID 和该站 caps 描述。用 (siteId, customId) 查表，仅在已核实数字映射时还原站点 ID。例如 100419 可对应馒头 419，不能跨站套用。
2. 用站点原生字段、获准详情或已比对站点页面的版本化 ID 表确定 originalCategory。保留双语、复数、斜杠和层级。仅有索引器描述时单独显示 indexerCategory，标注来源；未经核实不冒充原名。
3. 只有标准 ID 时仅用于筛选和初步类型判别。缺失或多义时允许按需补充，仍不确定就留空，下载时手选。禁止把 Movies、Movie(電影)/HD 或标题拆成 Movie 去匹配。若站点真实名称与常用短分类不同，严格匹配的命中率会偏低，这是预期行为。

## 7. 搜索调度与增量展示

- 主动提交生成随机 searchId，冻结关键词、站点、类别和模式。前端为每个站点发独立 POST，与 Python 线程式服务相容。每个响应即时合入 Pinia，不等待最后一站；无需 SSE、WebSocket 或后台反复轮询。前端队列显示等待，发出后显示搜索中。
- 后端共享有界调度器，建议全局并发 4、同一站点账号并发 1，搜索、测试、详情、取种共享站点间隔。连接超时 5 秒、单站总预算 15 秒，排队与读取受截止时间控制。按站规调整，尊重 Retry-After。只对明确可重试的临时查询错误在预算内退避一次，认证、验证码、取种和添加均不自动重试。
- 状态为等待、搜索中、成功、无结果、失败、超时、认证失效、已取消，显示条数、耗时、缓存及截断。区分 XML 错误、返回登录页与有效空集。单站失败保留其他站结果，支持单站重试。
- 取消时 AbortController 中断前端，服务端记录会话内取消标记，撤销待执行任务，已发出的外部请求允许超时收尾但丢弃结果。旧请求迟到、重搜、退出及元数据回填都校验 searchId 和站点请求序号。刷新新建一轮、跳过本地缓存，并按 Jackett 支持情况请求 cache=false。不能保证 PT 端撤销已接收请求。
- 搜索缓存为有容量上限的内存 LRU，默认 5 分钟，按身份、站点、配置版本、查询和分页隔离。复用结果要重新签发当前会话引用。站点停用、改密或删除立即失效。缓存不固化目标分类或下载状态。显示获取时间和可能的上游缓存，过期优惠不继续显示有效。

## 8. 页面、作品识别及海报

进入“资源搜索”默认选中已启用站点，无站点时链接到 #/settings?tab=pt。输入只更新草稿，回车或搜索按钮提交。界面示意使用虚构数据。

    [关键词                 ] [全部已启用站点 ▾] [资源类别 ▾] [搜索] [高级筛选] [取消] [刷新]
    馒头  6 条 0.8s    天空  3 条 1.2s    学校  搜索中    海胆  部分版本
    2 部作品 · 9 个种子        [按做种数排序 ▾]     已选 2 项  [批量下载]

    ┌────────┐  潮汐线 (2024) · 电影                         2 个版本
    │  海报  │  一名测绘员回到故乡，寻找旧海图上的消失村落。
    └────────┘  [展开简介]
    选择  站点  标题 / 副标题       原分类   优惠   大小    做种/下载/完成   发布时间  状态  操作
    □     馒头  潮汐线 2160p HEVC   …        Free   32 GiB  26 / 3 / 81      …         …    下载
    □     天空  潮汐线 1080p AVC    …        50%     8 GiB  11 / 0 / 40      …         …    下载

    ┌────────┐  潮汐线 (1998) · 电影
    │  海报  │  另一部同名作品的简介……
    └────────┘
    此作品的种子列表

    其他资源
    普通种子列表，无海报和简介区域

**分组规则**

1. 先判断媒体类型。仅明确为电影或电视剧的资源参与。音乐、动画分类、纪录片分类、综艺、资料、软件、未知等平铺。先看站点细类，避免标准 TV 大类把资料或综艺带入。跨站同名、同版本、同 InfoHash 仍各保留一行，勾选按结果 ID。
2. 优先用媒体类型和可靠作品 ID。将已验证互相对应的 TMDB、IMDb、豆瓣等标识关联到同一作品。ID 命名空间分开，电影与剧不混合，冲突 ID 禁止靠标题合并。剧集用整剧 ID，季、集、整季包留在行内，支持组内按季筛选。单集 ID 需解析到剧级才归并。
3. 无可靠 ID 时，提取片名、首映年或首播年，仅移除明确的版本、季集、编码和发布组标记，保留续集数字。以类型、规范片名和年份建临时组，存在多个候选或缺年份时独立显示“待识别”，不把搜索词当作片名。同名同年有歧义时不猜海报。识别仅影响展示，绝不回写站点分类。
4. 每站返回即画行，海报和简介异步补齐。合组保持最早位置、勾选、折叠状态与滚动锚点。默认按首次出现排列作品，排序作用于组内种子；先过滤再计算各组计数，隐藏空组。切换筛选不触发 PT 请求，批量操作明示可见选中数及被隐藏项，默认只提交可见勾选项。
5. 元数据首选已获准的站点资料，缺失时建议可选 TMDB。按作品去重，服务端只发送外部 ID 或片名、年份、类型和语言，不发送 PT 标题全文、站点或账号。用 [TMDB 查找](https://developer.themoviedb.org/docs/finding-data) 核对唯一候选，按[图片配置](https://developer.themoviedb.org/docs/image-basics)取适配尺寸。按作品和语言缓存、合并并发、仅加载可视区域，遵循[署名与使用要求](https://developer.themoviedb.org/docs/faq)。无密钥、缺图、超时或歧义时保留标题、占位海报和“暂无简介”，不阻塞种子操作。完整海报效果依赖可用元数据源。

**信息密度与操作**

桌面使用紧凑表格，分辨率、视频编码、来源作为标题行标签，副标题另起一行。原分类与匹配预览用提示展示，操作含详情、下载、组内全选和跨组批量。标题仅打开经验证的公开详情地址，无安全链接时改开站内详情面板。手机保留左侧小海报，右侧简介限行可展开，种子改用卡片，数字附文本标签。键盘可操作，状态同时用颜色和文字。

高级筛选使用当前结果，含站点、资源分类、优惠、分辨率、视频编码、来源、大小上下限、最低做种、发布区间、已添加状态、标题包含及排除。未知值独立列出。搜索前类别可下推，搜索后放宽到原查询范围以外需主动重搜。

## 9. 数据模型和优惠

单独定义 PtSearchResult，与已有 UnifiedTorrent 分离。序列化字段采用现有前端 camelCase，缺失数值用 null，大小为字节，时间用带时区的 ISO 8601。

| 维度 | 字段 |
|---|---|
| 行标识 | id 为会话内不透明引用，siteId、siteName、torrentId、title、subtitle、detailUrl。缺站点 ID 时以内部引用定位，禁止回传原始下载 URL |
| 分类 | category、standardCategoryIds、indexerCategory、originalCategoryId、originalCategory、categorySource、matchedCategory。最后一项只对指定目标和分类快照有效 |
| 种子 | size、publishTime、seeders、leechers、completed、infoHash、resolution、videoCodec、audioCodec、source、releaseGroup。技术参数可由标题解析并标记来源，不能据此推断原分类 |
| 优惠 | downloadFactor、uploadFactor、promotionExpireTime、fetchedAt、fromCache、promotionSource |
| 作品 | mediaType、imdbId、tmdbId、doubanId、season、episode、groupId。MediaGroup 单独保存 displayTitle、year、overview、posterRef、识别状态及 resultIds |
| 下载 | targetId、addedState（已添加、未添加、待核实）、操作状态。无 hash 时不靠标题判断，不为查重批量取种 |

倍率按（下载，上传）展示。普通 (1,1)、Free (0,1)、2×Free (0,2)、50% (0.5,1)、30% (0.3,1)、2×上传 (1,2)、2×50% (0.5,2)。其他明确组合显示实际倍率。缺字段时显示未知或仅展示已知单项，禁止默认补 1。保留数值 0。使用 daisyUI badge，已知期限显示剩余时间，过期标为待刷新。确认时提示缓存时间，若可核验且优惠变差要重新确认。

## 10. 自动匹配、确认和添加

1. **点击下载**。传结果引用，校验当前用户、结果有效期、站点启用状态、目标连接和 qB 会话。需要时补原分类。通过同一代理读取当前目标的分类与已知任务。结果列表中的匹配只作预览。目标不可达、模拟模式或查重失败不得提交真实任务。
2. **匹配**。原名为空白直接待选。先对两端名称 trim 后 lower 做全名相等比较，候选内优先逐字符完全相同，其次仅接受唯一候选。返回真实键，保留原大小写及空格。无同义词、父级、复数或包含匹配。站点 Movie 对 movie 命中，Movie 对 Movies、TV 对 TV Shows、Movie/4K 对 Movie 均失败。目标有 Movie 和 movie 时 Movie 选前者，MOVIE 待选。
3. **展示确认单**。单条复用添加窗口，显示站点、标题、大小、优惠及时间、目标、站点原分类、预选分类、路径及管理模式，可改选已有分类或不分类。原分类缺失、无匹配和冲突分别提示原因，需明确选择。已知重复只显示已添加。关闭或取消不取种、不提交。匹配成功只需点击一次“确认下载”，不必重新选分类。
4. **批量**。每行独立匹配，共用一次确认窗口，列出可提交、待选择、重复和已取消。允许逐项改分类、路径或移除。按钮显示“确认下载 N 项”，仅提交已选且就绪的项目，待选项留在窗口，稍后另行确认。每项独立回执和错误，支持取消未开始项，不撤销已提交任务。
5. **确认后**。服务端验证短期确认单、主体、目标、选项白名单及幂等键。重读分类与路径，分类删除、路径变化、目标切换、引用过期则退回重新确认。禁止任意客户端 URL 或任意分类创建。通过适配器取得种子，建议最大 10 MiB 可调，限制响应读取量、嵌套和条目数，验证 bencode、info、文件结构及大小，拒绝 HTML、错误页、异常文件路径及已知 hash 不一致。按原始 info 字节核算标识，不重编码种子。v1、v2、混合种子分别与目标版本核实，无法可靠判重时停止该项。
6. **查重和提交**。按目标与种子标识串行化，锁内刷新 /torrents/info 并检查本批及正在提交的标识。重复返回 duplicate，绝不追加 Tracker、辅种、调整分类或路径。同批同 hash 多站点先提示选择来源。新任务通过服务端 multipart 向 /torrents/add 提交原始种子和确认后的选项。不记录请求体。检查 HTTP 与业务响应，限时按 hash 回读任务、分类和保存路径。只有任务确实出现才显示已添加，路径不符提示核对且不自动移动。响应丢失时标记待核实，只重查不重投。应用内锁不能排除其他客户端同时操作 qB 的竞态。
7. **同步**。按站点行返回成功、失败、重复、待选择、取消或待核实。触发既有同步循环，目标内相同 hash 的所有来源都显示已添加，但各行优惠和统计保持独立。不得因单项失败终止其他已确认项。

## 11. 拟新增和复用的 API

以下为拟议的 Torrenta 内部契约，统一经 appApiPath 加部署前缀。查询词、密钥、确认单只放请求体。响应使用结构化错误码，不透传上游报错原文。

| 方法与路径 | 用途 |
|---|---|
| GET /api/pt/capabilities | 服务支持、元数据可用性、当前代理目标标识与能力，不回显真实密钥 |
| GET /api/pt/sites · POST /api/pt/sites | 脱敏站点列表、新增 |
| PUT /api/pt/sites/{id} · DELETE /api/pt/sites/{id} | 编辑、启停、删除本站配置并失效缓存，不删除任务 |
| POST /api/pt/sites/{id}/test | 返回可达性、认证状态、能力、耗时与限制 |
| POST /api/pt/jackett/discover | 获取已配置索引器供勾选，通过新增接口按实例与 indexerId 去重导入 |
| GET /api/pt/integrations · PUT /api/pt/integrations | Jackett 连接及可选元数据配置，GET 只返回脱敏摘要 |
| POST /api/pt/search | 单站请求 searchId、siteId、query、mode、category、refresh，响应同轮标识、状态、耗时、结果、缓存时间及截断标志 |
| POST /api/pt/search/cancel | 按当前会话和 searchId 取消，幂等 |
| POST /api/pt/detail · POST /api/pt/media | 按结果引用取脱敏详情、按候选组批量补作品元数据 |
| GET /api/pt/posters/{ref} | 仅服务端已登记的图片，校验类型、大小、来源与权限 |
| POST /api/pt/downloads/prepare | resultIds、targetId → 短期 planId、逐项匹配、可选分类及路径快照。无取种副作用 |
| POST /api/pt/downloads/confirm | planId、resultId、目标、明确分类选择、下载选项、幂等键 → 单项回执。批量一次确认后有界逐项调度 |
| POST /api/pt/downloads/status | 根据操作引用查询待核实项，不重新添加 |

复用 /api/torrenta-session、/api/user-settings 的原有职责，以及 /api/v2/torrents/categories、info、add。既有外部 API 无需改签名。服务端增加 PT 路由、抽取代理公共逻辑，支持 PUT、DELETE 的分发和鉴权。单站认证失效作为站点错误返回，只有应用会话失效触发 DIRECT_SESSION_EXPIRED。

## 12. 设置、持久化与安全

- [Settings.vue](../src/views/Settings.vue#L2753) 扩展 getInitialTab、selectTab、getTabLabel、移动端菜单及 hash 同步。PT 站点页提供名称、地址、启用、适配器、Indexer ID、超时、间隔、代理、认证状态和最后测试时间。新增、编辑、删除、启停、测试及导入在该页完成。Jackett 模式只引用连接和索引器，账号、Cookie、验证码由 Jackett 管理；直接适配器按能力提供只写 Cookie 或 API Key。区分访问 Jackett 的代理与 Jackett 自身访问 PT 的代理。
- 建议 DATA_DIR/pt/ 下分离带 schemaVersion 的站点配置与凭证引用。优先使用挂载 secret 文件；界面录入的密钥使用服务端受限文件，目录 0700、文件 0600 或等效权限，明确文件权限不等于加密。禁用静态目录内或不安全的持久化回退。不写 user_settings*.json，不存独立分类库。编辑留空保留，显式清除才删除，返回 hasSecret 标志。避免在构建上下文或版本库包含 data 和密钥。
- 按可信身份分区，直连使用已验证用户名与入口，网关用可信用户身份，缺少稳定身份时禁用个人配置。不能直接用共享的 torrenta_direct、来源 IP 或默认配置副本做私站隔离。请求引用另绑定会话或网关身份、站点版本和有效期。跨用户、过期或切换目标拒绝执行。
- 写请求校验同源、JSON 和应用会话。目标地址由受信配置固定，内网 Jackett 仅允许明确配置的目标。校验协议、域名、端口、解析地址及每次跳转，禁止转发凭证到其他主机。XML 禁用外部实体和 DTD，响应限长，简介按纯文本展示，详情页按站点白名单与种子 ID 重建。日志仅含操作、站点 ID、耗时及错误码。
- **既有代理边界**。当前 getTorrents 会接收 tracker、magnet_uri，Tracker 编辑器也读取完整地址。仅在搜索接口脱敏无法保证全站 Passkey 不到浏览器。对通过 PT 添加的任务，服务端按目标及 hash 持久记录保护标识，在代理返回任务列表、同步数据、属性、Tracker、磁链及导出等入口时做字段过滤或限制原始导出。受保护任务的 Tracker 只展示脱敏信息，禁止把掩码写回；普通任务保留原功能。上线前审计其他可读接口，无法保证隔离的模式禁用 PT 添加。直接访问 qB 管理端的权限由 qB 管理。

## 13. 文件变更清单（批准后执行）

| 类型 | 路径与职责 |
|---|---|
| 修改 | src/App.vue、src/views/Settings.vue、src/i18n/translations.ts，导航、站点页及双语 |
| 提取 | src/views/Dashboard.vue → src/components/AddTorrentModal.vue、src/utils/useAddOptions.ts，复用表单和默认值。src/stores/torrent.ts 增加显式刷新与目标切换通知 |
| 新增前端 | src/views/ResourceSearch.vue、src/stores/ptSearch.ts、src/services/ptApi.ts、src/models/pt.ts、src/utils/ptResults.ts |
| 新增组件 | src/components/pt/ 下的 SearchControls.vue、SiteStatus.vue、MediaGroup.vue、ResultList.vue、SiteSettings.vue、BatchConfirm.vue |
| 修改后端 | scripts/server.py 分发、会话及现有代理方法提取。src/components/EditTrackerModal.vue、TorrentTrackerInfo.vue 配合受保护标识显示只读状态 |
| 新增后端 | scripts/pt/ 下的 __init__.py、routes.py、config.py、models.py、scheduler.py、normalize.py、media.py、categories.py、downloads.py、torrent_file.py、redaction.py，providers/ 下的 base.py、registry.py、jackett.py。原生和特殊站点实现按联调缺口添加 |
| 构建及文档 | Dockerfile、docker-compose.yml、.dockerignore、.gitignore、scripts/build_official_fpk.py、vite.config.ts、.github/workflows/test.yml、README 与 doc/user_manual 中英文版本 |
| 测试 | src 各模块旁 __tests__/ 下增加搜索状态、分组、确认窗及普通添加回归。scripts/tests/ 增加 test_pt_providers.py、test_pt_search.py、test_pt_downloads.py、test_pt_security.py 和脱敏 fixtures |

## 14. 部署和兼容性

1. Docker 沿用 3000:80、./data:/data、QBITTORRENT_URL 和 HOST。增加复制 scripts/pt 到 /app/pt。建议用可选 JACKETT_URL、JACKETT_API_KEY_FILE、TMDB_TOKEN_FILE 和功能开关，默认未配置不发外部请求。升级 Torrenta 镜像即可，无需重建 qB 或迁移下载卷。
2. 已有 Jackett 优先。可选 Compose profile 在内部网络运行 Jackett，独立持久化 /config，使用服务名访问，默认不公开新增端口。初次配置通过受控管理入口完成。按需启用元数据服务，无需数据库、Redis 或额外搜索进程。
3. [FPK 脚本](../scripts/build_official_fpk.py#L418) 当前复制 server.py 到两个位置，需同步复制 pt 包并验证网关前缀、直连 UI、系统 Python 版本与持久化。Vite 当前仅代理 /api/v2，联调配置同源 Python 服务和匹配的登录模式。不能让开发代理绕过鉴权。
4. 纯静态备用 WebUI 没有 Python 服务，隐藏搜索入口或明确提示部署条件。外部自定义 qB 地址与服务端固定目标不一致时仅允许搜索，禁用添加并说明原因。能力探测校验 JSON 和版本，防止 SPA fallback 的 200 HTML 被当成支持。首期不增加任意远程代理或假设支持并行管理多个下载器。
5. 回退时关闭 PT 搜索和新增下载，已有任务继续运行，保留保护标识及脱敏。升级前备份配置，旧版本不具备保护逻辑，回滚镜像前重新核查访问权限。

## 15. 分阶段开发计划

| 阶段 | 可验证交付与出口 |
|---|---|
| A 接入验证 | 固定 Jackett 版本，采集四站脱敏 caps、关键词搜索、分类和优惠样本，确认海胆完整度、账号规则、目标 qB 版本及敏感字段。记录缺口 |
| B 服务端基础 | 配置隔离、导入、测试、Jackett 适配、限流、取消、标准化与短缓存。用本地替身验证异常与并发 |
| C 搜索页面 | 导航、站点状态、筛选、普通列表、影视分组、可选海报简介、移动端。使用确定性样本验收同名分组 |
| D 确认下载 | 提取原窗口，完成分类与路径预检、单条及批量确认、服务端取种、查重、回读、代理脱敏。先接模拟 qB，再接隔离实例 |
| E 联调发布 | 逐站真实授权联调，必要时增加补充适配器，回归普通添加、会话和部署，记录实测版本、限制与回退步骤 |

## 16. 验收标准

| 场景 | 可判定结果 |
|---|---|
| 四站 | 每站单列配置、实查、原分类来源、优惠、详情、授权取种和版本覆盖。模拟通过与实站通过分栏。海胆若仅首条，标注部分支持，不宣称全部版本 |
| 并发 | 用快站、慢站、超时、认证失败同时测试。快站先显示，失败独立，等待及耗时可见。并发不超过 4/1，取消和重搜后旧响应及旧海报不回填 |
| 请求量 | 输入、排序和本地筛选不产生 PT 请求。缓存命中显示时间，刷新绕过本地缓存，未确认和取消均零取种、零添加 |
| 分组 | 同片不同站及版本同段多行，同名不同年、不同可靠 ID、电影与剧分别成段。剧集按剧聚合保留季集。其他分类平铺。缺元数据可操作，同一作品不逐行取图 |
| 分类 | 覆盖空白、大小写、原串优先、冲突、复数、斜杠、分类删除、仅本地残留、未知原名、目标切换和明确不分类。命中后仍弹窗，提交实际分类键，零自动创建 |
| 路径 | 首路径、多路径、空路径、相对路径、自动管理、确认前变更逐项验证。隔离 qB 实例回读分类和实际路径，不改全局选项 |
| 下载 | 无效或超限种子被拒绝。重复、双击、同批同 hash、单项失败、取消、响应丢失均有独立结果。重复不添加、不改 Tracker、分类及路径，成功后状态更新 |
| 安全 | 未登录、跨用户引用、过期确认单被拒。检查浏览器网络、存储、日志、代理响应及构建产物无测试密钥、个人下载 URL 或 Passkey。登录页和错误 XML 不当作空结果 |
| 回归与交付 | 执行 npm run build、npm test、python -m unittest discover -s scripts/tests、Docker 构建与持久卷重启验证。检查 FPK 两入口、静态降级、中英文、明暗主题、窄屏及普通添加/合并行为 |

**当前验证范围**。本稿依据仓库代码、文档与公开上游实现编制。尚未使用真实 PT 账号、用户 Jackett、TMDB 或 qB 实例联调，未执行取种、添加、构建或部署。以上验收项是开发后的验证计划。方案确认后再进入开发。
