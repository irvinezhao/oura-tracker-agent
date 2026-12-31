# oura-tracker-agent

在 Mac 上同步 Oura 数据，一次生成 Apple 健康风格的中文手机日报、Mac 交互看板和 Markdown 周报。所有日期按北京时间计算。脚本在本机生成文件，默认不发送消息，也不安装定时任务。

- **手机竖版**显示昨夜主睡眠、近 7 晚睡眠时长、今日恢复和昨日活动。页面无脚本，适合在手机上阅读或截取整页。
- **Mac 横版**可查看睡眠、恢复、活动和评分日历。点击指标展开趋势，点击像素小狗查看精力估算，按 Esc 关闭详情。
- **周报**汇总上一完整周，包含与前一周及历史基线的对比。仅供个人观察，不能用于诊断。

## 先离线体验

在项目根目录运行。建议使用 macOS 和 Python 3.13（最低 3.9，需有时区数据库）。Python 只用标准库，Chart.js 已随项目提供。

```sh
python3 -m unittest test_auth test_daily test_views
python3 demo.py
open demo_data/reports/mobile_demo.html
open demo_data/reports/dashboard.html
```

测试只用模拟响应和临时数据库。授权测试会短暂占用本机回环端口 8765，请避开真实授权过程。演示无需 Oura 账号，合成数据库位于 `demo_data/demo.db`，两个标明演示的网页和 `weekly_demo.md` 均位于 `demo_data/reports/`。可用 `python3 demo.py --open` 直接打开演示看板。

## 连接自己的 Oura

1. 在 [Oura 开发者平台](https://developer.ouraring.com/) 为本人创建独立 OAuth 应用，只申请 `daily`。回调地址精确填写 `http://localhost:8765/callback`。
2. 在已登录的 Mac 上运行 `python3 oura_sync.py auth`。只在 macOS 隐藏输入框中输入 Client ID 和 Client Secret，在 Oura 官网核对授权范围。应用资料和令牌由本机钥匙串保存。
3. 先让戒指与 Oura App 同步，再运行下列命令。也可以双击 `连接 Oura.command` 一次完成授权和首次同步。以后只需运行日报命令。

```sh
python3 daily_report.py
open reports/daily.html
open reports/dashboard.html
```

运行成功时，终端输出中文摘要，`reports/latest_weekly.md` 和 `reports/weekly/` 保存周报。若未取得当天所需数据或运行失败，目录里可能仍有旧文件，使用前请核对本次退出码和日期。

**请勿把凭据写入文件或命令行。** 默认无需配置文件。若希望看板问候语显示昵称，可把 [config.example.json](config.example.json) 复制为 `config.json`，仅设置 `name`。数据库、报告、日志、截图和个人配置均应留在本机。看板内嵌历史数据，请勿公开托管或直接转发。

[本机使用说明](LOCAL.md) 包含重新授权、只读重绘、单独生成周报、同步口径及可选的 Cindy 推送配置。自动推送需自行设置并指定私人接收位置。

## 来源与许可

本项目基于 [HerbigD/oura-tracker 的源码快照](https://github.com/HerbigD/oura-tracker/tree/c5e2583a6d2eed4d453941ad369da47d05377239) 独立维护，保留上游 [MIT 许可及版权声明](LICENSE)。本地版本增加了中文竖版日报、横版交互看板、共用图形与像素小狗、macOS 钥匙串授权、按字段同步、隔离演示和离线测试。未包含上游调度安装脚本。

本地依赖 [Chart.js 4.4.4](vendor/chart.umd.js) 采用 [MIT 许可](vendor/LICENSE.md)，包内保留了 @kurkle/color 0.3.2 的 MIT 声明。生成看板前会校验文件 SHA-256，再将脚本内联到 HTML。项目与 Oura、Apple 无隶属关系。
