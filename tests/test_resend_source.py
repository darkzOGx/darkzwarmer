from __future__ import annotations

import resend_source as rs


def rs_addr(msg, header):
    from email.utils import parseaddr
    return parseaddr(msg.get(header, ""))[1]


def test_normalize_prefers_raw_mime():
    raw = (
        "From: Outsider <out@x.com>\r\n"
        "To: emma.jones@example-a.com\r\n"
        "Subject: Hi there\r\n"
        "Message-ID: <abc@x.com>\r\n\r\n"
        "body\r\n"
    )
    msg = rs._normalize_to_message({"raw": raw})
    assert msg.get("Message-ID") == "<abc@x.com>"
    assert "emma.jones@example-a.com" in msg.get("To")
    assert rs_addr(msg, "From") == "out@x.com"


def test_normalize_from_structured_headers_list():
    payload = {
        "from": "Outsider <out@x.com>",
        "to": ["emma.jones@example-a.com"],
        "subject": "Hello",
        "headers": [
            {"name": "Message-ID", "value": "<mid-1@x.com>"},
            {"name": "Cc", "value": "cc@example-a.com"},
        ],
    }
    msg = rs._normalize_to_message(payload)
    assert msg.get("Message-ID") == "<mid-1@x.com>"
    assert msg.get("Subject") == "Hello"
    assert "emma.jones@example-a.com" in msg.get("To")
    assert "cc@example-a.com" in (msg.get("Cc") or "")


def test_normalize_from_top_level_message_id_fallback():
    payload = {
        "from": "a@b.com",
        "to": "emma.jones@example-a.com",
        "subject": "S",
        "message_id": "<top-level@b.com>",
    }
    msg = rs._normalize_to_message(payload)
    assert msg.get("Message-ID") == "<top-level@b.com>"


def test_normalize_recipient_dicts_with_address_key_does_not_crash():
    payload = {
        "from": {"address": "out@x.com"},
        "to": [{"address": "emma.jones@example-a.com"}, {"name": "No Addr"}],
        "subject": "S",
        "headers": [{"name": "Message-ID", "value": "<mid-2@x.com>"}],
    }
    msg = rs._normalize_to_message(payload)  # must not raise
    assert msg.get("Message-ID") == "<mid-2@x.com>"
    assert "emma.jones@example-a.com" in msg.get("To")
    assert rs_addr(msg, "From") == "out@x.com"


def test_normalize_missing_to_is_safe():
    payload = {"from": "a@b.com", "subject": "S", "message_id": "<m@b.com>"}
    msg = rs._normalize_to_message(payload)  # must not raise
    assert msg.get("Message-ID") == "<m@b.com>"
    assert msg.get("To") is None


def test_normalize_raw_bytes_input():
    raw = (
        b"From: Outsider <out@x.com>\r\n"
        b"To: emma.jones@example-a.com\r\n"
        b"Subject: B\r\n"
        b"Message-ID: <bytes@x.com>\r\n\r\n"
        b"body\r\n"
    )
    msg = rs._normalize_to_message({"raw": raw})
    assert msg.get("Message-ID") == "<bytes@x.com>"
    assert "emma.jones@example-a.com" in msg.get("To")


import json as _json

import database
import replier
import resend_source as rs2


class _Resp:
    def __init__(self, body, code=200):
        self._b = _json.dumps(body).encode()
        self.code = code

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_drain_processes_queue_then_stops(temp_db, monkeypatch):
    database.insert_inbox("emma.jones@example-a.com", "example-a.com", "Emma", "Jones")
    database.log_send("emma.jones@example-a.com", "z@example-b.com",
                      "Subj", "<ours-1@example-a.com>", 5)

    pops = [{"result": [_json.dumps({"email_id": "eid-1",
                                     "received_at": "2026-05-15T00:00:00Z"})]}]

    def fake_urlopen(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "api.resend.com" in url:
            return _Resp({
                "from": "z@example-b.com",
                "to": ["emma.jones@example-a.com"],
                "subject": "Subj",
                "headers": [{"name": "Message-ID", "value": "<ours-1@example-a.com>"}],
            })
        return _Resp(pops.pop(0))

    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://up.test")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "tok")
    monkeypatch.setattr(rs2.urllib.request, "urlopen", fake_urlopen)

    scheduled = []
    monkeypatch.setattr(replier, "_schedule_delayed_reply",
                        lambda *a, **k: scheduled.append(a))

    n = rs2.drain(smtp=object(), reply_delay_minutes=(30, 240),
                  content_module=_Content())
    assert n == 1
    assert len(scheduled) == 1
    assert database.is_processed("resend", "eid-1") is True


def test_drain_missing_env_is_noop(temp_db, monkeypatch):
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    n = rs2.drain(smtp=object(), reply_delay_minutes=(30, 240),
                  content_module=_Content())
    assert n == 0


def test_drain_upstash_error_aborts_cleanly(temp_db, monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://up.test")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "tok")

    def boom(req, timeout=0):
        raise rs2.urllib.error.URLError("upstash down")

    monkeypatch.setattr(rs2.urllib.request, "urlopen", boom)
    n = rs2.drain(smtp=object(), reply_delay_minutes=(30, 240),
                  content_module=_Content())
    assert n == 0  # aborted, no crash


class _Content:
    @staticmethod
    def generate_reply(email, first_name, original_subject):
        return ("Re: " + original_subject, "b", "k")


def test_drain_socket_timeout_does_not_raise(temp_db, monkeypatch):
    import socket

    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://up.test")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "tok")

    def slow(req, timeout=0):
        raise socket.timeout("read timed out")

    monkeypatch.setattr(rs2.urllib.request, "urlopen", slow)
    n = rs2.drain(smtp=object(), reply_delay_minutes=(30, 240),
                  content_module=_Content())
    assert n == 0  # read timeout handled, no exception propagated


def test_drain_skips_malformed_queue_item(temp_db, monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://up.test")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "tok")
    pops = [{"result": ["not-json", _json.dumps({"no_id": 1})]}]

    def fake_urlopen(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "api.resend.com" in url:
            raise AssertionError("must not fetch for malformed queue items")
        return _Resp(pops.pop(0))

    monkeypatch.setattr(rs2.urllib.request, "urlopen", fake_urlopen)
    n = rs2.drain(smtp=object(), reply_delay_minutes=(30, 240),
                  content_module=_Content())
    assert n == 0


def test_http_json_sets_browser_user_agent(monkeypatch):
    # api.resend.com is behind Cloudflare bot-management which 403s the
    # default Python-urllib UA. Pin that _http_json sends a real UA.
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["ua"] = req.get_header("User-agent")
        return _Resp({"result": "PONG"})

    monkeypatch.setattr(rs2.urllib.request, "urlopen", fake_urlopen)
    rs2._http_json("https://api.resend.com/x", method="GET", headers={})
    assert seen["ua"] == rs2._USER_AGENT
    assert seen["ua"] and not seen["ua"].startswith("Python-urllib")


def test_normalize_real_resend_fixture():
    # Pins _normalize_to_message against a REAL captured Resend received-email
    # payload (headers as a dict, raw as {download_url,...}). Reconciled live
    # 2026-05-18: parser already handles Resend's actual shape.
    import pathlib
    from email.utils import parseaddr
    p = _json.loads(
        (pathlib.Path(__file__).parent / "fixtures"
         / "resend_received_sample.json").read_text(encoding="utf-8")
    )
    msg = rs2._normalize_to_message(p)
    assert msg.get("Message-ID") == "<177907519712.34020.8760997823897871468@example-a.com>"
    assert "pipeline-probe-1779075197@example-e.com" in msg.get("To")
    assert parseaddr(msg.get("From", ""))[1] == "aria.moore@example-b.com"
    assert msg.get("Subject") == "RESEND PIPELINE PROBE v2 (safe to ignore)"
