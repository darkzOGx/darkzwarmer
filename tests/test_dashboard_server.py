"""HTTP contract tests using only loopback, temporary files and synthetic mail."""

import json
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from threading import Thread

import database
from dashboard import server


@contextmanager
def dashboard(root, *, demo_only=False):
    with server.DashboardServer(root, port=0, demo_only=demo_only) as app:
        thread = Thread(target=app.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()

        def get(path="/api/snapshot", status=200):
            with closing(HTTPConnection(*app.server_address, timeout=10)) as client:
                client.request("GET", path)
                response = client.getresponse()
                body = response.read()
                assert response.status == status
                assert response.getheader("Cache-Control") == "no-store"
                if status == 200 and path.startswith("/api/snapshot"):
                    assert response.getheader("Content-Type") == "application/json"
                    return json.loads(body)
                return body

        try:
            yield get
        finally:
            app.shutdown()
            thread.join()


def test_demo_only_isolated_and_cached(tmp_path, monkeypatch):
    (tmp_path / "warmup.db").write_bytes(b"local")
    (tmp_path / "config.yaml").write_text("domains: [{name: local.test}]")
    calls = []
    monkeypatch.setattr(server, "local_snapshot", lambda *args: calls.append(args))
    with dashboard(tmp_path, demo_only=True) as get:
        demo = get()
        assert demo["source"] == "demo" and demo["demoOnly"]
        assert "local.test" not in json.dumps(demo)
        hits = server.demo_snapshot.cache_info().hits
        assert demo == get("/api/snapshot?source=demo&days=14")
        assert server.demo_snapshot.cache_info().hits == hits + 1
        get("/api/snapshot?source=local", 403)
        assert not calls


def test_periods_and_aggregate_consistency(tmp_path):
    with dashboard(tmp_path) as get:
        for days in (7, 14, 30):
            data = get(f"/api/snapshot?days={days}")
            assert data["source"] == "demo" and not data["demoOnly"]
            assert len(data["series"]) == days
            assert data["activity"] and data["inboxes"]
            for key in ("sent", "replies", "matched"):
                assert sum(day[key] for day in data["series"]) == sum(
                    row[key] for row in data["counts"].values()
                )
            assert all(day["matched"] <= day["sent"] for day in data["series"])
        for query in ("days=0", "days=31", "days=week", "source=other"):
            get(f"/api/snapshot?{query}", 400)
    assert not list(tmp_path.iterdir())


def test_missing_and_unreadable_local_state(tmp_path):
    path = tmp_path / "warmup.db"
    with dashboard(tmp_path) as get:
        missing = get("/api/snapshot?source=local")
        assert missing["source"] == "local" and missing["state"] == "missing"
        assert not path.exists()
        path.write_bytes(b"invalid database")
        broken = get()
        assert broken["source"] == "local" and broken["state"] == "unavailable"
        assert path.read_bytes() == b"invalid database"
        for data in (missing, broken):
            assert data["activity"] == data["inboxes"] == []
            assert len(data["series"]) == 14
            assert not any(day["sent"] for day in data["series"])
            assert any(not check["ok"] for check in data["checks"])


def test_local_data_refresh_and_field_selection(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "warmup.db")
    monkeypatch.setenv("SMTP_USERNAME", "redacted-username")
    monkeypatch.setenv("SMTP_PASSWORD", "redacted-password")
    database.init_db()
    database.insert_inbox("alex@a.test", "a.test", "redacted-name", "A")
    (tmp_path / "config.yaml").write_text(
        "domains: [{name: a.test, imap_host: redacted-imap, imap_port: 993}]\n"
        "smtp: {host: redacted-smtp, port: 587}\nextra: redacted-setting\n"
    )
    (tmp_path / "catchall_credentials.yaml").write_text(
        "a.test: {imap_password: redacted-catchall}"
    )
    with dashboard(tmp_path) as get:
        local = get()
        assert local["source"] == "local" and local["state"] == "ready"
        assert local["domains"] == [{"name": "a.test", "source": "IMAP"}]
        assert local["activity"] == []
        database.log_send(
            "alex@a.test", "sam@b.test", "redacted-subject", "redacted-id", 1
        )
        refreshed = get("/api/snapshot?source=local")
        assert refreshed["activity"][0]["from"] == "alex@a.test"
        assert "redacted-" not in json.dumps(refreshed)
        assert get("/api/snapshot?source=demo")["source"] == "demo"
        assert get()["activity"] == refreshed["activity"]


def test_setup_errors_do_not_echo_input(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("bad config containing private-value")

    monkeypatch.setattr(server, "inspect_setup", fail)
    with dashboard(tmp_path) as get:
        assert b"private-value" not in get("/api/snapshot?source=local", 500)


def test_static_assets_are_explicitly_selected(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "STATIC", tmp_path)
    (tmp_path / "index.html").write_text("dashboard")
    (tmp_path / "app.js").write_text("scripts")
    (tmp_path / "config.yaml").write_text("private settings")
    with dashboard(tmp_path) as get:
        assert get("/") == get("/index.html") == b"dashboard"
        assert get("/app.js") == b"scripts"
        get("/app.css", 404)
        assert b"private settings" not in get("/config.yaml", 404)
        get("/unknown", 404)
