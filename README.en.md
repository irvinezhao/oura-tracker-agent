# Oura Tracker Agent

[简体中文](README.md) · **English**

Turn your Oura data into a **daily report for your phone, an interactive Mac dashboard, and a weekly Markdown report**. Check last night's sleep at a glance, then explore longer trends on your Mac. The reports are in Chinese and stay on your Mac unless you choose to share them.

[Try the offline demo](#try-the-offline-demo) · [Connect your ring](#connect-your-ring) · [Local setup guide in Chinese](LOCAL.md)

## One day, two views

Both screenshots use the same **synthetic data** from one run of `demo.py`. In this example, last night's sleep totaled 6 hours and 6 minutes. Today's Readiness Score is 11 points above baseline. The 5,602 steps shown in both views are from yesterday.

### Interactive Mac dashboard

In the demo, click **昨夜睡眠** (Last night's sleep) to see sleep stages. Click **夜间平均 HRV** (Average nighttime HRV) to compare nightly readings with the seven-day moving average. The calendar on the right switches between Sleep, Readiness, and Activity scores.

[![Mac dashboard with synthetic data showing 14 nights of sleep, three Oura scores, recovery trends, steps, and a score calendar](docs/images/mac-demo.png)](docs/images/mac-demo.png)

### Mobile daily report

See seven nights of sleep, today's recovery metrics, and yesterday's activity on one page. The report uses Beijing time and assigns the main sleep period to the date you woke up. For each metric, it compares the reading with the median of the previous 28 days. With fewer than seven valid days, it shows **基线不足** (insufficient data).

<p align="center">
  <a href="docs/images/mobile-demo.png"><img src="docs/images/mobile-demo.png" width="360" alt="Mobile report with synthetic data showing a Sleep Score of 73, a Readiness Score of 86, and an Activity Score of 87 for yesterday"></a>
</p>

## Try the offline demo

No ring, Oura account, or API credentials required. Use macOS with Python 3.9 or later (3.13 recommended) and time zone data for `Asia/Shanghai`. The Python scripts use only the standard library, and the repository includes Chart.js.

Clone the repository or extract the ZIP, then run these commands from the project directory in Terminal.

```sh
python3 demo.py
open demo_data/reports/mobile_demo.html
open demo_data/reports/dashboard.html
```

Click the pixel dog in the top left of the dashboard for an energy estimate. Press `Esc` to return, then select **周报** (Weekly report) in the top right to review the last complete week.

The demo writes its database and reports under `demo_data/`. It never reads your personal settings, real database, or Keychain. The demo uses the current date, so your numbers may differ from the screenshots.

To run the offline tests, use `python3 -m unittest test_auth test_daily test_views`. They use mock responses and temporary databases. The authorization test briefly listens on local port 8765, so run it separately from a real sign-in.

## Connect your ring

1. Create your own OAuth app on the [Oura developer portal](https://developer.ouraring.com/). Set the redirect URI to `http://localhost:8765/callback` and request only the `daily` scope.
2. On your Mac, run `python3 oura_sync.py auth`. Enter the Client ID and Client Secret only in the masked macOS prompts. Review the permissions on Oura's consent page. The app stores credentials and tokens in macOS Keychain. Keep them out of commands, configuration files, and chats. Never share the callback URL from your browser.
3. Sync your ring with the Oura App, then run the following command from the project directory. Repeat this step whenever you want a fresh report.

```sh
python3 daily_report.py && open reports/daily.html reports/dashboard.html
```

The command syncs once with Oura, prints a Chinese summary, and updates both HTML reports. It also saves a summary of the last complete week to `reports/latest_weekly.md` and archives it under `reports/weekly/`. A failed run can leave older files in place. Check the exit code and report date before using them.

| Task | Command | What it does |
| --- | --- | --- |
| Update the database only | `python3 oura_sync.py sync` | Fetches data from Oura without generating reports. |
| Inspect local records | `python3 oura_sync.py status` | Shows record counts and date ranges by data type. |
| Regenerate reports offline | `python3 daily_report.py --local` | Uses today's complete snapshot from a single sync of all four data types. Requires no network or Keychain access. |

A live sync requests sleep sessions, Sleep Scores, Readiness, and daily activity summaries. The demo also simulates workouts, tags, and stress, so some comparisons may be empty with live data. The dashboard estimates energy locally. Use these trends for personal tracking only. They cannot diagnose medical conditions.

## Privacy and data removal

- **Keep local files private.** The database at `data/oura.db` and the files under `reports/` are unencrypted. The dashboard embeds historical data. Choose a private directory outside cloud sync folders. Keep personal reports, screenshots, logs, and backups out of public sites and Git. For an optional nickname, copy the [example configuration](config.example.json) to `config.json` and set `name` locally.
- **Delivery is optional.** The project installs no scheduled jobs and sends no messages by default. If you automate delivery, send only a newly generated daily report to a private destination after checking the exit code and date. Automation platforms, AI services, and notification previews may expose report contents. See [delivery checks and exit codes in Chinese](LOCAL.md#可选的自动推送).
- **To stop using the app**, disable any scheduled jobs you set up and revoke access in Oura. Project copies under the same macOS account share a [Keychain entry](LOCAL.md#授权与本地存储). Remove it once no other copy needs it. Revoking access leaves local data, reports, settings, backups, and previously sent messages in place. Delete those separately.

## Credits and licenses

This independently maintained project builds on [a snapshot of HerbigD/oura-tracker](https://github.com/HerbigD/oura-tracker/tree/c5e2583a6d2eed4d453941ad369da47d05377239) and retains the original [MIT license and copyright notice](LICENSE). This version adds Chinese daily reports, the Mac dashboard, Keychain integration, a sync that requests only selected fields, and an isolated demo. The project has no affiliation with Oura or Apple.

The bundled [Chart.js 4.4.4](vendor/chart.umd.js) uses the [MIT license](vendor/LICENSE.md) and includes the MIT notice for `@kurkle/color` 0.3.2. The dashboard generator verifies the library's SHA-256 checksum before embedding it in the HTML, so charts work offline.
