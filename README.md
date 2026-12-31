# Oura Tracker Agent

**简体中文** · [English](README.en.md)

在 Mac 上把 Oura 记录做成**中文手机日报、交互看板和 Markdown 周报**。手机上看昨夜睡得怎样，回到 Mac 上点开趋势，看看哪几天和平时不同。报告保存在本机，默认不推送。

[离线体验](#离线体验) · [连接自己的戒指](#连接自己的戒指) · [本机使用说明](LOCAL.md)

## 两种视图，同一天的数据

下面两张整页截图来自 `demo.py` 生成的同一批**模拟数据**。昨夜睡了 6 小时 06 分，今天的准备度比平时高 11 分。两张图里的 5,602 步都属于昨天。

### Mac 交互看板

点「昨夜睡眠」查看睡眠分期，点「夜间平均 HRV」对照每晚读数和 7 天均线。右侧日历可切换睡眠、准备度和活动评分。下面是静态预览，运行演示即可交互。

[![Mac 看板模拟数据，展示近 14 晚睡眠、三项评分、恢复趋势、步数和评分日历](docs/images/mac-demo.png)](docs/images/mac-demo.png)

### 手机日报

一页看完近 7 晚睡眠、今日恢复和昨日活动。日期按北京时间计算，昨夜主睡眠归入醒来日。每项指标与此前 28 天的中位数比较，有效记录少于 7 天时显示「基线不足」。

<p align="center">
  <a href="docs/images/mobile-demo.png"><img src="docs/images/mobile-demo.png" width="360" alt="手机日报模拟数据，睡眠分 73、准备度 86、昨日活动分 87"></a>
</p>

## 离线体验

无需戒指、账号或 API 密钥。推荐 macOS 和 Python 3.13，最低 Python 3.9，需有 `Asia/Shanghai` 时区数据。Python 只用标准库，图表库已随仓库提供。

下载并解压仓库，或克隆后进入项目根目录，在终端运行以下命令。

```sh
python3 demo.py
open demo_data/reports/mobile_demo.html
open demo_data/reports/dashboard.html
```

点看板左上角的像素小狗查看精力估算，按 `Esc` 返回，再点右上角「周报」查看上一完整周的汇总。演示只在 `demo_data/` 中生成模拟数据库和报告，不读取个人配置、真实数据库或钥匙串。日期随运行当天变化，截图中的数值仅作示例。

离线自测可运行 `python3 -m unittest test_auth test_daily test_views`。测试使用模拟响应和临时数据库，会短暂监听本机回环端口 8765，请避开真实授权过程。

## 连接自己的戒指

1. 在 [Oura 开发者平台](https://developer.ouraring.com/) 创建自己的 OAuth 应用。回调地址填 `http://localhost:8765/callback`，权限只选 `daily`。
2. 在已登录的 Mac 上运行 `python3 oura_sync.py auth`。只在本机隐藏输入框填写 Client ID 和 Client Secret，然后在 Oura 授权页核对权限。应用凭据和令牌保存在 macOS 钥匙串。请勿把它们写进命令、配置或聊天，也不要分享回调链接。
3. 先让戒指与 Oura App 同步，再在项目根目录运行下列命令。以后更新日报只需重复这一步。

```sh
python3 daily_report.py && open reports/daily.html reports/dashboard.html
```

日报命令会联网同步一次，在终端打印中文摘要，更新两个网页，并将上一完整周的周报写入 `reports/latest_weekly.md` 和 `reports/weekly/`。失败时目录中可能仍有旧文件，请核对退出码和报告日期。

| 想做什么 | 运行命令 | 范围 |
| --- | --- | --- |
| 只更新数据库 | `python3 oura_sync.py sync` | 联网，不生成报告 |
| 查看已有记录 | `python3 oura_sync.py status` | 本机统计各类记录的数量和日期范围 |
| 重新生成报告 | `python3 daily_report.py --local` | 不联网、不读钥匙串，需有今天同一批次的四类同步记录 |

真实同步只请求睡眠、睡眠评分、准备度和活动汇总。演示还模拟了运动、标签和压力，真实看板中的部分行为比较可能留空。精力指数由本机估算，趋势和相关性仅供个人观察，不能用于诊断。

## 隐私与停用

- **保护本机文件。** `data/oura.db` 和 `reports/` 以明文保存，看板内嵌历史数据。请放在不会自动同步到云端的私人目录，勿公开托管或提交报告、截图、日志和备份。若想用昵称，按[配置示例](config.example.json)在本机设置 `config.json`。
- **推送需另行配置。** 项目不安装定时任务，也不自动发送消息。若另配自动化，仅在本轮成功并核对日期后向私人接收位置发送新日报。平台、模型服务和通知预览都可能接触内容。详见[推送条件和退出码](LOCAL.md#可选的自动推送)。
- **停用时分别撤权和删除。** 先停用自行配置的任务，在 Oura 撤销应用授权。确认同一 macOS 用户下的其他副本不再使用后，移除[项目专用钥匙串条目](LOCAL.md#授权与本地存储)。本机数据、报告、配置、备份和已发消息需另行清理，撤销授权不会将它们删除。

## 来源与许可

本项目基于 [HerbigD/oura-tracker 的源码快照](https://github.com/HerbigD/oura-tracker/tree/c5e2583a6d2eed4d453941ad369da47d05377239) 独立维护，保留原作的 [MIT 许可与版权声明](LICENSE)。本版提供中文日报、Mac 看板、钥匙串授权、按字段同步和隔离演示。项目与 Oura、Apple 无隶属关系。

[Chart.js 4.4.4](vendor/chart.umd.js) 采用 [MIT 许可](vendor/LICENSE.md)，文件内保留了 `@kurkle/color` 0.3.2 的 MIT 声明。生成看板时校验图表库的 SHA-256，再内嵌到 HTML，离线查看无需加载外部脚本。
