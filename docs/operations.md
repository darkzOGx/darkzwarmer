# Running the mail worker

The [dashboard](../README.md) runs independently. Use this guide only if you
intend to send real mail between domains you control. Run commands from the
repository root with Python 3.11 or newer.

## Prepare a closed network

Use at least two dedicated domains. The worker picks recipients from other
domains in the local database. Each generated address is a local identity.
Your mail host must accept mail for these addresses and allow your SMTP
account to send from them.

**Restrict outbound recipients to your own test addresses at the relay.**
The inbound handler checks a logged message ID and a known recipient, then
uses the incoming `From` address for its reply. Keep unrelated mail out of
these mailboxes. Check that your provider permits automated test traffic.

1. Install the dependencies with `python -m pip install -r requirements.txt`.
2. Copy [`.env.example`](../.env.example) to `.env`. Set `SMTP_USERNAME` and
   `SMTP_PASSWORD` to your SMTP credentials. Existing environment variables
   take precedence over the file.
3. In [`config.yaml`](../config.yaml), replace the example `domains` and
   `smtp` sections. Keep `warmup` and review its values. **Remove the sample
   `wave_cohorts` section** for a fixed fleet. The sample dates can trigger
   immediate additions on startup.
4. Configure one receiving path per domain, using lowercase domain names
   consistently. Apply your providers' domain verification and mail routing
   records, including MX, SPF and DKIM where required.

This example mixes the two receiving paths. Replace every `.example` value.

```yaml
domains:
  - name: east.example
    imap_host: imap.mailhost.example
    imap_port: 993
  - name: west.example
    source: resend

smtp:
  host: smtp.mailhost.example
  port: 587
  tls_mode: starttls
```

Match `smtp.port` to your relay's `tls_mode`. Choose `starttls` for an
explicit upgrade or `ssl` for TLS from connection start. The `plain` mode
leaves credentials and messages unencrypted.

### IMAP catch-all

Route all addresses on the domain to one dedicated mailbox with IMAP over TLS.
Copy [the credential template](../catchall_credentials.example.yaml) to
`catchall_credentials.yaml`. Include only IMAP domains.

```yaml
east.example:
  imap_user: warmup@east.example
  imap_password: "replace-with-mailbox-password"
```

The username defaults to `warmup@<domain>`. Use an app password if required.
The worker searches `INBOX` since yesterday's date and fetches full messages.
Missing credentials skip polling for that domain while outbound sends continue.

### Resend inbound

Enable inbound routing for the domain. Deploy the [webhook](../webhook/README.md)
separately from `webhook/` and subscribe its `/api/resend-inbound` endpoint to
`email.received`. Connect both processes to the same Upstash Redis database.

| Environment | Variables |
| --- | --- |
| Webhook | `RESEND_WEBHOOK_SECRET`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` |
| Local worker (`.env`) | `RESEND_API_KEY`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` |

The webhook verifies the signature and queues an email ID and timestamp.
Each poll removes up to 200 items from `resend:inbound:q` before fetching
their messages. Failed fetches are not automatically requeued. The drain
runs whenever the three local variables are set, even on an IMAP-only fleet.

## Bootstrap and start

```sh
python setup.py
python status.py
```

Setup creates `warmup.db` and adds identities up to `warmup.inboxes_per_domain`
on **every** configured domain. New identities start on day 1. Review the
printed inventory before starting. Lowering a target or removing a domain
from YAML leaves existing identities eligible to send and receive.

Optional SES checks require `aws.region` in YAML, `boto3` and exported
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. Setup reads the process
environment directly and may contact AWS when configured.

| Command | Effect |
| --- | --- |
| `python tools/smtp_check.py --via-transport` | Construct the transport locally without connecting. |
| `python tools/smtp_check.py` | Connect and authenticate to the configured SMTP server. |
| `python tools/smtp_check.py --send ADDRESS` | Send a real probe from the first fleet address to a mailbox you control. This bypasses the schedule and logs. |
| `python main.py` | Start real sending, polling and reply recovery. Stop with Ctrl+C. |

Run **one worker per database**. Restart the worker after changing its
configuration. Keep credential files, the database and logs private.
`warmup.log` rotates at 5 MB with five backups and can include addresses and
subjects. SQLite event timestamps use UTC. Daily counters use the host's date.

## Understand the plan

The planner runs at startup and at local midnight. It schedules new outbound
messages Monday through Friday. Polling and delayed replies can continue on
weekends and outside the send window.

| `warmup` keys | Behavior |
| --- | --- |
| `send_window_start_hour`, `send_window_end_hour` | Same-day local hours, 07:00–19:00 in the example. |
| `min_send_delay_seconds`, `max_send_delay_seconds` | Spacing between planned sends per inbox. A short remaining window can compress gaps or fit fewer sends. |
| `reply_min_delay_minutes`, `reply_max_delay_minutes` | Delay from scheduling a reply, 30–240 minutes in the example. |
| `imap_poll_interval_minutes` | Minute step within each hour for both receiving paths. The example polls at minutes 00, 15, 30 and 45. |
| `max_sends_per_inbox_per_day` | Limit for original sends per inbox. When omitted or `null`, the planner defaults to 18. Replies count separately. |
| `steady_state_emails_per_day` | Currently unused by the worker. The [ramp](../schedule_table.py) rises from 5 to 35 over 28 days and uses 35 thereafter, before caps. |

Day counters advance by elapsed calendar days, including weekends. Midnight
and individual send jobs roll stale counters. Startup can plan against
yesterday's counters until one of those rolls occurs.

**Optional growth.** Each `wave_cohorts` entry names its `domains`,
`base_per_domain`, `anchor_date` (YYYY-MM-DD), `step_per_domain`,
`interval_days` and `max_per_domain`. The first step is due on the anchor
date. Startup and midnight apply all due steps up to the maximum, adding only
missing identities. Include only configured domains. A cohort's
`maintenance_cap` or `cap` overrides the planner limit from day 1. The sender
still checks any explicit global cap.

**Recovery.** On startup, the worker can schedule replies for unmatched
sends from the last 24 hours even without evidence of receipt. A unique
database index prevents duplicate reply records. SMTP can still send twice
if jobs overlap or a process exits before logging. A logged reply alone
cannot confirm delivery.

## Unattended operation

Use one supervisor. On Linux or macOS, run `python main.py` from the project
root under your service manager. The Windows helpers use Python on `PATH` or
the executable named by `DARKZWARMER_PYTHON`.

- **Task Scheduler** — [install.ps1](../tools/install.ps1) registers
  `Darkzwarmer Warmup` at logon and disables AC sleep, hibernation and display
  timeouts. Start immediately with `schtasks /Run /TN "Darkzwarmer Warmup"`.
  To stop, disable the task and verify the Python child identified by
  `warmup.pid` before stopping it. Ending the wrapper alone can leave the
  worker running. The bundled `stop.ps1` can also stop unrelated Python
  programs named `main.py`. [uninstall.ps1](../tools/uninstall.ps1) deletes
  the task and sets fixed AC timeouts of 30, 30 and 15 minutes.
- **Windows service** — [install_service_nssm.ps1](../tools/install_service_nssm.ps1)
  requires an administrator shell. It downloads NSSM if absent, replaces the
  service named `darkzwarmer` and starts it immediately. Use
  `Get-Service darkzwarmer` to inspect it and `Stop-Service darkzwarmer` to stop it.

## Troubleshooting

| Symptom | First checks |
| --- | --- |
| No sends | Review `python status.py`, the local weekday and window, daily counters and `[PLAN]` logs. Check for at least two domains with identities. |
| `SEND-FAIL` or `REPLY-FAIL` | Inspect the SMTP response, credential source, authorized addresses and provider quota. |
| `[IMAP-CONNECT-FAIL]` or no inbound mail | Check the mailbox login, TLS port, catch-all routing to `INBOX` and exact domain key in the credentials file. |
| Missing Resend events | Check the webhook response, queue connection and worker variables. Look for `[RESEND-DRAIN-FAIL]` or `[RESEND-FETCH-FAIL]`. |
| Inbound mail without a scheduled reply | Verify that the original Message-ID survived transit and that To or Cc contains a generated address. Previously processed IDs are skipped. |
