# 资源搜索使用说明

## 启用搜索

1. 使用包含 `scripts/pt` 的 Torrenta Docker 镜像或新版飞牛包。备用 WebUI 和纯静态站点没有应用服务端，隐藏入口。当前支持同源代理的 qBittorrent，连接到其他地址时仅可搜索。
2. 在 Jackett 中配置任意私有（PT）、半私有或公开 BT 索引器并完成测试。确认站规允许搜索。Jackett 负责站点认证和站点侧代理。
3. 打开 Torrenta 的 **设置 → 搜索索引器**，填写容器或飞牛主机能访问的 Jackett URL 和 Jackett API Key 并保存。容器内 `localhost` 指向该容器。建议使用可信网络和 HTTPS，避免传输、代理日志或备份泄漏密钥。
4. 点击「从 Jackett 同步」，自动拉取 Jackett 中全部已配置的索引器（自动带入名称、站点地址及私有/半私有/公开类型，并标记已在 Jackett 中移除的旧索引器）。也可在搜索页右上角随时点击同步；首次打开搜索页且本地尚无索引器时，若已配置 Jackett 会自动同步一次。
5. 需要海报和简介时填写 TMDB API Read Access Token。启用后向 TMDB 发送可见作品的外部标识或片名、年份和语言。缺少令牌、资料不足或匹配有歧义时显示占位图。按 [TMDB 使用条款](https://developer.themoviedb.org/docs/faq)使用。This product uses the TMDB API but is not endorsed or certified by TMDB.

## 分类自动匹配

- 任意索引器测试连接后，若返回站点专属分类（ID >= 100000），均可一键核对并填入分类对照表，也可手填“站点数字 ID=完整原名”（或完整 `100xxx=原名`）。
- 仅返回标准 Torznab 分类的索引器（如大多数公开站）会自动使用最具体的标准分类名参与展示与下载分类匹配（支持电影、电视剧、动漫、纪录片、音乐、游戏、图书、软件、其他）。
- 系统对比当前 qBittorrent 分类，忽略首尾空白和大小写，优先选择完全一致的名称。未匹配时需在下载确认框中手动选择分类或不分类。
- 下载前始终确认。私有/半私有站继续严格使用 `.torrent` 文件并写入 Tracker 脱敏保护；公开 BT 站支持直接返回磁力链接（`magnet:`）或 Jackett `/dl/` 302 跳转磁链，并免除私站 Tracker 脱敏。

## 搜索和限制

每站独立返回，刷新跳过短期搜索缓存。调整筛选和排序不重查。索引器超过 6 个时搜索页自动折叠为紧凑选择器并支持按名称/ID 筛选及按私有/公开快捷勾选；搜索失败的站点可在汇总条中一键单独重试。电影、电视剧分组显示，同名不同年份拆分，其他资源（含游戏）平铺。优惠由上游报告，公开站缺失优惠因子时显示「公开」，实际以站点为准。每站最多展示 500 条，单批最多预检 200 条，最多支持 200 个索引器，搜索结果引用 30 分钟内有效，确认单 5 分钟内有效。

`.torrent` 只接受由已配置 Jackett 同源下载端点返回的有效 v1 种子（最大 10 MiB）；重定向仅允许跳转至经过格式校验的 `magnet:` 链接，严禁跟随外部 HTTP/HTTPS 重定向。若请求结果待核实，优先查询任务状态，不要重复提交。

## 部署及开发

Docker 从本地代码构建时使用 docker build -t torrenta:pt . 并将 Compose 的镜像改为对应本地标签。保留现有 /data 卷，无需更改下载目录或重启 qBittorrent。站点设置按登录身份保存在 DATA_DIR/pt，文件权限受限，内容未做静态加密，需保护目录和备份。不要将数据目录放在静态目录内。

部署方可通过 JACKETT_URL 固定可信服务地址，通过 JACKETT_API_KEY_FILE 和 TMDB_TOKEN_FILE 挂载只读密钥。部署密钥优先于界面输入，设置 Jackett 部署密钥时必须固定地址。JACKETT_PROXY 为服务端连接 Jackett 的可选代理。部署级设置会对该实例的已授权用户生效。只向受信任的管理员开放 Torrenta。

开发联调先配置 WEB_ROOT 指向 dist/public、DATA_DIR 指向独立私有目录、QBITTORRENT_URL 和 QBITTORRENT_HOST 指向测试实例，运行 python scripts/server.py。Vite 端设置 TORRENTA_DEV_SERVER=http://127.0.0.1:18322 后执行 npm run dev -- --mode docker。测试命令为 npm test 和 python -m unittest discover -s scripts/tests，自动测试使用本地模拟站点。
