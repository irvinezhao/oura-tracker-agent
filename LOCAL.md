# oura-tracker-agent 本机使用说明

首次使用请按 [README](README.md) 设置自己的 OAuth 应用。建议将工作目录放在仅本人可访问、不会自动上传到云端的磁盘位置。

## 授权与本地存储

- 本项目在 macOS 钥匙串使用服务名 `local.oura-tracker-agent` 和账户标记 `daily`。同一 macOS 用户下的多个副本共享这个条目。一个用户只连接一个 Oura 账号，避免将不同人的记录混在一起。不要从旧项目复制数据库、密钥或授权。
- 运行 `python3 oura_sync.py auth` 时，程序仅在授权期间监听 `127.0.0.1:8765`。浏览器使用 `http://localhost:8765/callback` 回调。临时首页、隐私说明和条款分别位于同一地址的 `/`、`/privacy` 和 `/terms`。程序使用随机 state 和 PKCE S256，权限仅限 `daily`。不要分享带参数的回调链接。
- 初次输入的应用资料可能在授权完成前就已保存到钥匙串。若取消、授权过期或续期失败，可重新运行授权命令。为同一账号更换应用时运行 `python3 oura_sync.py auth --replace-client`。授权完成后再运行日报。
- `data/oura.db` 和 `reports/` 中的文件以明文保存在本机。新建数据和报告目录权限为 700，文件为 600。终端摘要、备份和截图也可能包含隐私。Git 忽略规则只防止常规误加，提交前仍需检查暂存区。
- 停用时先关闭自行设置的自动任务，在 Oura 撤销该应用授权，再按需移除本项目专用钥匙串条目和本地数据。撤销授权不会清除文件、备份或已发送的消息。

## 在项目根目录运行

| 命令 | 实际效果 |
| --- | --- |
| `python3 daily_report.py` | 联网同步一次，输出中文摘要，更新手机日报、Mac 看板及上一完整周的周报 |
| `python3 daily_report.py --local` | 仅用本机今天四类数据的同一批完整快照重绘，不联网、不读钥匙串。缺少有效快照时停止 |
| `python3 oura_sync.py sync` | 只同步数据库。若需手动回填，可追加 `--start YYYY-MM-DD` |
| `python3 oura_sync.py status` | 查看本地有效记录的数量和日期范围 |
| `python3 report.py --dashboard-only` | 根据现有真实数据库生成 Mac 看板，不更新手机日报和周报 |
| `python3 report.py --open` | 生成 Mac 看板及上一完整周的周报，随后在 Mac 上打开看板 |
| `python3 report.py --week 2020-W52` | 示例为指定 ISO 周，同时更新周报归档、最新周报和看板。请换成自己的数据覆盖周 |
| `python3 demo.py` | 在 `demo_data/` 中重新生成合成演示，不使用个人配置或真实记录 |

日报默认生成 `reports/daily.html` 和 `reports/dashboard.html`。周报写入 `reports/weekly/YYYY-Www.md` 和 `reports/latest_weekly.md`。页面可离线打开。请修改源模板 `daily_template.html`、`dashboard_template.html`，共用样式 `report_style.css`、图形和指标逻辑 `presentation.py` 或像素图 `puppy.json`，生成文件下次会被覆盖。

## 日期与缺测

按 `Asia/Shanghai` 计算今天。请求 `daily_sleep`、`sleep`、`daily_readiness`、`daily_activity` 四类数据。首次从今天之前 193 天起回填，后续从上次同步日往前 7 天起重查并补齐间隔。每个查询窗口两侧各扩一天，再按返回的 `day` 截取。全部分页通过验证后才提交本轮数据。有效记录由 SQLite 视图 `current_records` 筛选。

昨夜主睡眠取 `day` 与北京时间醒来日都匹配的最长 `long_sleep`，排除午睡和已删除记录。活动取昨天，准备度取今天。跨时区出行可能造成主睡眠暂缺。日报基线取各项目标日前 28 天的中位数，至少需要 7 条有效日记录。缺测显示待同步，零值保留。周报使用前 60 天作为基线。

真实同步不请求独立训练、标签或压力等额外数据。演示会模拟部分扩展数据，因此有些演示分析在真实看板中可能留空。看板的精力指数为本地估算，行为对比只能反映相关性。

## 可选的自动推送

本仓库没有已启用的定时器、接收人、消息发送或 PNG 截图服务。若要在 Cindy 中定时查看，请另建个人任务，指定本机项目目录、运行时间、时区和仅本人可见的目标。可采用以下规则。

1. 在已授权的 Mac 用户下运行一次 `python3 daily_report.py`，记录本轮退出码、开始时间和标准输出。不要同时再运行一次同步。
2. 仅当退出码为 0、`reports/daily.html` 由本轮生成、根节点为 `data-view="daily"` 且 `data-date` 为北京时间今天时，才将该文件交给本机浏览器离屏渲染。可选 414 × 640 视口、2 倍像素、浅色、整页截图。检查日期和内容完整后，只投递本轮新生成的手机图。
3. 失败时不要发旧文件、演示或完整看板，也不要用 `--local` 代替联网结果。截图失败可改用本轮摘要。自动化、模型服务和通知可能接触健康信息，请先确认接收范围。

| 日报退出码 | 处理 |
| --- | --- |
| 0 | 已生成摘要，个别指标可能缺测 |
| 2 | 检查授权、权限或钥匙串 |
| 3 | 暂无目标数据或本地完整快照，先检查戒指同步 |
| 4 | 网络、数据格式或本地处理异常，检查本轮提示 |
| 5 | 另一进程正在运行，本轮跳过 |
| 6 | 报告生成不完整，检查文件权限和本地图表库 |

## 离线验证

运行 `python3 -m unittest test_auth test_daily test_views`。测试使用虚构样例、本机回环、模拟钥匙串和临时目录。演示后的 `demo_data/reports/mobile_demo.html` 应标有“合成数据演示”，`demo_data/reports/dashboard.html` 可切换日历、打开图表及读取同目录的 `weekly_demo.md`。演示文件不进入正式报告目录。
