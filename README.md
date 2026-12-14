<p align="center"><img src="dashboard/static/mark.svg" width="56" alt=""></p>
<h1 align="center">darkzwarmer</h1>
<p align="center">A self-hosted email warmup worker and a local dashboard for domains you control.</p>
<p align="center">
  <a href="#try-the-dashboard">Quick start</a> ·
  <a href="#read-the-numbers">Metrics</a> ·
  <a href="docs/operations.md">Worker setup</a> ·
  <a href="#development">Development</a>
</p>

![Demo workspace showing logged sends, automatic replies, warmup progress and the five busiest domains](docs/images/overview.png)

## Try the dashboard

From the project root, use **Python 3.11+** and a modern browser. The dashboard has no frontend build step. Fonts, icons and charts are bundled locally.

```sh
python -m pip install -r requirements.txt
python -m dashboard
```

Open **[127.0.0.1:8765](http://127.0.0.1:8765)**. Use Ctrl+C in the terminal to stop the dashboard.

- **First visit** — Without a `warmup.db`, the dashboard opens a synthetic fleet of 36 inboxes on six `.test` domains. Explore it without credentials, setup or mail traffic.
- **Existing installation** — With a database present, the dashboard opens the local workspace. It reads a consistent snapshot even while the worker is running. Use the refresh button for newer data. An unreadable database produces a warning.
- **Switch workspaces** — Select the workspace at the bottom of the sidebar or in the compact toolbar. Choose **Local workspace → Setup checks** to review your configuration before creating a database.

For a demo that cannot access the local workspace, run `python -m dashboard --demo`. If the default port is busy, add `--port 8766` and use the URL printed in the terminal.

> **The dashboard is read-only.** It cannot start the worker, change settings or send mail. It binds to the loopback interface and has no user authentication. Keep it on a trusted machine. Addresses appear in the interface and exports. The API omits credentials, message bodies, subjects and message IDs.

## Explore the workspace

Try selecting **Warming up** under the gauge, then narrow the inbox list to **brightline.test**. Select an address to inspect its stored day, last reset and message counts. **Export CSV** includes every matching row across pages.

<p align="center">
  <img src="docs/images/mobile.png" width="38%" alt="Phone overview with metric cards, email volume and warmup progress">
  &nbsp;&nbsp;
  <img src="docs/images/inboxes.png" width="38%" alt="Phone inbox view filtered to brightline.test and sorted by warmup day">
</p>

| View | What you can do | What the CSV contains |
| --- | --- | --- |
| **Overview** | Compare 7, 14 or 30 days, switch between lines and bars, and open the busiest domains. | One row per calendar day, including quiet days. |
| **Domains** | Compare inventory, inspect receiving methods and open a domain’s inboxes. | Filtered domains with counts, status, progress and receiving method. |
| **Inboxes** | Search by address, filter by domain or stage, and sort by day or volume. | Filtered inboxes with their stored day and period totals. |
| **Activity log** | Trace recent messages by sender, recipient or event type. | Filtered events from the latest **200** records in the period. |
| **Warmup plan** | Check the weekday window, baseline limits, polling step and reply delay. | Reference view only. |
| **Setup checks** | Inspect local configuration, inventory, expansion domains and required credential presence. | Reference view only. |

Use **Ctrl K** or **⌘ K** to find a page, domain or inbox. Arrow keys move through search results and focused charts. **Esc** closes a panel. The theme button saves your light or dark preference in this browser.

## Read the numbers

The report uses the server’s local calendar. The current window includes today, which can be incomplete. Each comparison uses the preceding window of the same length. The demo uses a fixed end date so the examples remain reproducible.

| Metric | Calculation |
| --- | --- |
| Emails sent | Original messages recorded in `send_log` during the window. |
| Replies sent | Automatic replies recorded in `reply_log` by the replying inbox during the window. |
| Answered | Original sends in the window that have a matching reply record, even if the reply came later. |
| Reply rate | Answered ÷ emails sent. Changes are in percentage points. A dash means there were no sends to divide by. |
| Active inboxes | Distinct addresses that sent an original message. The period count deduplicates across days. |
| Warmup progress | Average of each known inbox day divided by 28, capped at 100% per inbox. Days 1–28 are warming up. Day 29 begins steady state. |

For example, if an inbox sends ten messages, gets seven matching replies and writes four replies of its own, its reply rate is **70%** and its replies sent count is **four**.

Inventory and progress use current stored state. Changing the date range changes the activity totals. Old senders can still contribute to the overview after leaving the inventory. The terminal report, `python status.py`, also includes historical domains and counts lifetime replies by **recipient** domain.

**A reply record cannot establish delivery or sender reputation.** On restart the worker may schedule a reply for an unmatched outbound message without proof of receipt. The dashboard has no measurement of inbox placement, opens, spam filtering or worker uptime.

## Understand the schedule

![Dark mode showing a sample 28-day baseline with a 35-message cap, weekday window and polling settings](docs/images/plan.png)

The [ramp table](schedule_table.py) starts at five original messages per inbox on day one and reaches 35 on day 22. The screenshot uses a demo cap of 35. The [shipped configuration](config.yaml) leaves the global cap unset, so the planner uses **18**. Cohort overrides and the remaining time in the window can change an individual plan. The chart shows the global baseline.

The worker plans original sends on weekdays. Warmup days advance across weekends. Polling and delayed replies can continue outside the send window. See [schedule details and recovery behavior](docs/operations.md#understand-the-plan) before relying on the counts.

## Run the worker

Use dedicated domains and mailboxes you control, with automated traffic permitted by your provider. Restrict outbound recipients at the relay to your own test addresses. The worker’s inbound reply path uses the incoming sender header. Keep unrelated mail out of these mailboxes.

1. Follow the [operator guide](docs/operations.md) to configure SMTP and at least two domains. Choose an IMAP catch-all or the optional [Resend webhook](webhook/README.md) per domain. Review or remove the example expansion groups.
2. Review **Local workspace → Setup checks**. These checks evaluate local inputs only. Verify provider authentication and routing separately.
3. Run `python setup.py` to add missing identities to SQLite. This creates local records. Your provider handles mailbox routing. Run `python status.py` to review the inventory.
4. When ready for **real mail**, run `python main.py` in a separate terminal. Run only one worker per database. Stopping the dashboard leaves the worker running.

For existing installations, the dashboard needs no schema migration. Keep `.env`, `catchall_credentials.yaml`, the database, logs and exports private. The [operator guide](docs/operations.md) covers optional SES checks, unattended Windows operation and troubleshooting.

## How it fits together

```mermaid
flowchart LR
    A[setup.py] -->|identities| D[(warmup.db)]
    B[main.py] --> C[Scheduler]
    C -->|state and logs| D
    C -->|original sends| S[SMTP]
    I[IMAP catch-all] --> R[Reply handler]
    W[Resend webhook] --> Q[Upstash queue]
    Q -->|poll and fetch| R
    R -->|automatic replies| S
    R -->|deduplication and logs| D
    D -->|read-only| U[Dashboard and CLI]
```

| Area | Implementation |
| --- | --- |
| Local reporting | [HTTP adapter](dashboard/server.py), [SQLite snapshot](dashboard/snapshot.py), [offline checks](dashboard/checks.py), [in-memory demo](dashboard/demo.py) and [terminal report](status.py). |
| Browser | [Navigation and reports](dashboard/static/app.js), [SVG charts](dashboard/static/charts.js) and [responsive themes](dashboard/static/app.css). |
| Scheduling | [Worker entry point](main.py), [planner](scheduler.py), [identity generation](fleet.py) and [database schema](database.py). |
| Mail paths | [SMTP transport](sender.py), [templates](content.py), [reply handler](replier.py), [queue consumer](resend_source.py) and [webhook](webhook/api/resend-inbound.ts). |

## Development

Run the Python tests against temporary databases. The worker and provider accounts are unnecessary.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

For the optional browser checks, install Playwright and Chromium. The script starts its own temporary server. Append `--screenshots` to regenerate the four README images from synthetic data.

```sh
python -m pip install playwright
python -m playwright install chromium
python -m tools.dashboard_smoke
```

Only the standalone webhook needs Node.js and npm.

```sh
npm ci --prefix webhook
npm run typecheck --prefix webhook
npm test --prefix webhook
```

## License

[MIT](LICENSE). The bundled [Inter font](dashboard/Inter-LICENSE.txt) and [Lucide icons](dashboard/Lucide-LICENSE.txt) retain their respective licenses.
