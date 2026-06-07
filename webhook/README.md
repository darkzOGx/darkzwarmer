# resend-inbound-webhook

Standalone Vercel function. Verifies Resend's Svix-signed `email.received`
webhook and `LPUSH`es the `email_id` onto the Upstash list consumed by the
local warmup (`resend_source.py`). Not part of the Python runtime.

Env (Vercel project settings, all environments):
- `RESEND_WEBHOOK_SECRET` — Resend webhook signing secret (`whsec_...`)
- `UPSTASH_REDIS_REST_URL`
- `UPSTASH_REDIS_REST_TOKEN`

Deploy: from this directory, `vercel --prod`. Set the resulting URL as the
Resend webhook endpoint (event: `email.received`).
