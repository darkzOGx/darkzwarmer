"""Resend inbound receiving source.

Resend inbound is webhook-only. A standalone Vercel function verifies the
Svix-signed `email.received` webhook and LPUSHes the email_id onto an Upstash
Redis list. This module drains that list on the warmup's normal poll cycle,
fetches each email's headers from the Resend API, normalizes them into a
standard email.message.Message, and hands them to the shared
replier.handle_inbound_message. Additive: domains with `source: resend` are
not polled over IMAP (they have no catch-all creds).

HTTP uses stdlib urllib only — the project deliberately keeps a tiny runtime
dependency set.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import urllib.error
import urllib.request
from email.message import EmailMessage, Message
from email.parser import BytesParser, Parser
from typing import Any, Optional

import database
import replier

log = logging.getLogger(__name__)

RESEND_RECEIVING_URL = "https://api.resend.com/emails/receiving/{id}"
DEFAULT_QUEUE_KEY = "resend:inbound:q"
DEFAULT_BATCH_CAP = 200
DEDUP_SOURCE = "resend"


def _header_lookup(headers: Any) -> dict[str, str]:
    """Accept Resend `headers` as a list of {name,value} or a dict; return a
    case-insensitive {lower-name: value} map."""
    out: dict[str, str] = {}
    if isinstance(headers, list):
        for h in headers:
            if isinstance(h, dict) and "name" in h and "value" in h:
                out[str(h["name"]).lower()] = str(h["value"])
    elif isinstance(headers, dict):
        for k, v in headers.items():
            out[str(k).lower()] = str(v)
    return out


def _addr_list(value: Any) -> list[str]:
    """Normalize a Resend to/cc value (str | list[str|dict]) into a clean list
    of address strings. Dicts may carry the address under 'email' or 'address';
    entries that resolve to nothing are dropped (never None — that would crash
    a later ", ".join)."""
    if not value:
        return []
    if isinstance(value, str):
        value = [value]
    out: list[str] = []
    for item in value:
        if isinstance(item, dict):
            addr = item.get("email") or item.get("address") or ""
        else:
            addr = str(item)
        if addr:
            out.append(addr)
    return out


def _normalize_to_message(payload: dict) -> Message:
    """Turn a Resend received-email payload into a standard email.message.Message.

    Prefers a raw RFC822 body if present (maximizes parity with the IMAP path);
    otherwise reconstructs From/To/Cc/Subject/Message-ID/In-Reply-To from
    structured fields and the headers collection."""
    raw = payload.get("raw")
    if isinstance(raw, str) and raw.strip():
        return Parser().parsestr(raw)
    if isinstance(raw, (bytes, bytearray)):
        return BytesParser().parsebytes(bytes(raw))

    hdr = _header_lookup(payload.get("headers"))
    msg = EmailMessage()

    frm = payload.get("from") or hdr.get("from") or ""
    if isinstance(frm, dict):
        frm = frm.get("email") or frm.get("address") or ""
    msg["From"] = str(frm)

    to = _addr_list(payload.get("to") or hdr.get("to"))
    if to:
        msg["To"] = ", ".join(to)

    cc = _addr_list(payload.get("cc") or hdr.get("cc"))
    if cc:
        msg["Cc"] = ", ".join(cc)

    msg["Subject"] = str(payload.get("subject") or hdr.get("subject") or "(no subject)")

    mid = (
        hdr.get("message-id")
        or payload.get("message_id")
        or payload.get("messageId")
    )
    if mid:
        msg["Message-ID"] = str(mid)

    irt = hdr.get("in-reply-to") or payload.get("in_reply_to")
    if irt:
        msg["In-Reply-To"] = str(irt)

    body = str(payload.get("text") or "")
    if body:
        msg.set_content(body)
    return msg


# api.resend.com sits behind Cloudflare bot-management, which blocks the
# default `Python-urllib/x.y` User-Agent with a 403 ("error code: 1010").
# A normal browser-style UA is required or every Resend fetch fails in prod.
# (Upstash is not behind that rule; the header is harmless there.)
_USER_AGENT = "Mozilla/5.0 (compatible; darkzwarmer/1.0; +https://resend.com)"


def _http_json(url: str, *, method: str, headers: dict, body: Optional[bytes] = None,
                timeout: int = 20) -> Any:
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("User-Agent", _USER_AGENT)
    for k, v in headers.items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    return json.loads(data) if data else None


def _env() -> Optional[tuple[str, str, str]]:
    api = os.environ.get("RESEND_API_KEY")
    url = os.environ.get("UPSTASH_REDIS_REST_URL")
    tok = os.environ.get("UPSTASH_REDIS_REST_TOKEN")
    if not (api and url and tok):
        log.warning("[RESEND] env not configured (RESEND_API_KEY / "
                    "UPSTASH_REDIS_REST_URL / UPSTASH_REDIS_REST_TOKEN) — "
                    "resend drain is a no-op this cycle")
        return None
    return api, url.rstrip("/"), tok


def _rpop_batch(upstash_url: str, token: str, key: str, count: int) -> list[str]:
    """Upstash REST command form (verified against
    https://upstash.com/docs/redis/features/restapi): POST <url> with a JSON
    command array; args are strings. Envelope is {"result": ...}; RPOP with a
    count returns an array, or null when the list is empty."""
    body = json.dumps(["RPOP", key, str(count)]).encode()
    out = _http_json(
        upstash_url, method="POST",
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
        body=body,
    )
    result = (out if isinstance(out, dict) else {}).get("result")
    if result is None:
        return []
    if isinstance(result, str):
        return [result]
    return [str(r) for r in result if r is not None]


def _fetch_resend_email(api_key: str, email_id: str) -> Optional[dict]:
    try:
        return _http_json(
            RESEND_RECEIVING_URL.format(id=email_id),
            method="GET",
            headers={"Authorization": f"Bearer {api_key}"},
        )
    except urllib.error.HTTPError as exc:
        log.error("[RESEND-FETCH-FAIL] %s: HTTP %s %s", email_id, exc.code, exc)
        return None
    except (urllib.error.URLError, ValueError, OSError,
            http.client.HTTPException) as exc:
        log.error("[RESEND-FETCH-FAIL] %s: %s", email_id, exc)
        return None


def drain(*, smtp, reply_delay_minutes: tuple[int, int], content_module,
          batch_cap: int = DEFAULT_BATCH_CAP,
          queue_key: str = DEFAULT_QUEUE_KEY) -> int:
    """Drain up to `batch_cap` inbound ids from Upstash, resolve each via the
    Resend API, and run it through the shared reply handler. Returns the count
    of ids processed. NEVER raises — every failure (network, read timeout,
    truncated response, DB error, bad payload) is logged and the cycle ends;
    ids not yet RPOPed remain queued, and recover_orphan_replies() backstops
    misses. This runs inside the live scheduler poll, so an escaping exception
    is unacceptable."""
    env = _env()
    if not env:
        return 0
    api_key, upstash_url, token = env

    processed = 0
    try:
        try:
            ids = _rpop_batch(upstash_url, token, queue_key, batch_cap)
        except (urllib.error.URLError, urllib.error.HTTPError,
                ValueError, OSError) as exc:
            log.error("[RESEND-DRAIN-FAIL] upstash rpop: %s", exc)
            return 0
        if not ids:
            return 0

        fleet_by_email = {
            row["email"].lower(): row for row in database.all_inboxes()
        }
        # Queue items are JSON envelopes pushed by the Vercel webhook:
        # {"email_id": "...", "received_at": "..."}. Only email_id is used
        # here (received_at is producer-side forensic data).
        for raw_item in ids:
            try:
                try:
                    envelope = json.loads(raw_item)
                    email_id = envelope["email_id"]
                except (ValueError, KeyError, TypeError) as exc:
                    log.error("[RESEND-DRAIN] discarding malformed queue "
                              "item %r: %s", raw_item, exc)
                    continue
                if not isinstance(email_id, str) or not email_id:
                    log.error("[RESEND-DRAIN] queue item has no string "
                              "email_id: %r", raw_item)
                    continue
                if database.is_processed(DEDUP_SOURCE, email_id):
                    continue
                payload = _fetch_resend_email(api_key, email_id)
                if payload is None:
                    continue
                msg = _normalize_to_message(payload)
                status = replier.handle_inbound_message(
                    msg, DEDUP_SOURCE, email_id, fleet_by_email,
                    smtp, reply_delay_minutes, content_module,
                )
                log.info("[RESEND] %s -> %s", email_id, status)
                processed += 1
            except Exception as exc:  # noqa: BLE001 — one bad message can't stop the drain
                log.error("[RESEND-HANDLE-FAIL] %s: %s", raw_item, exc)
    except Exception as exc:  # noqa: BLE001 — drain MUST NOT raise into the scheduler
        log.error("[RESEND-DRAIN-FAIL] unexpected: %s", exc, exc_info=True)
    return processed
