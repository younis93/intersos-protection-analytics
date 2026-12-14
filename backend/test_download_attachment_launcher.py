import sys
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import download_attachment_launcher as launcher
from backend import updater
from download_attachment_launcher import make_app


@pytest.mark.skipif(sys.platform != "win32", reason="Uses the Windows session mutex")
def test_duplicate_launch_activates_running_instance_and_exits(monkeypatch):
    calls = []

    def run_desktop():
        calls.append("start")
        if calls == ["start"]:
            launcher.main()

    monkeypatch.setattr(launcher, "MUTEX_NAME", rf"Local\Download Attachment Test {uuid4()}")
    monkeypatch.setattr(launcher, "_activate_existing_window", lambda: calls.append("activate"))
    monkeypatch.setattr(launcher, "_run_desktop", run_desktop)

    launcher.main()
    assert calls == ["start", "activate"]

    launcher.main()
    assert calls == ["start", "activate", "start"]


def test_local_download_session_only(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<title>Download Attachment</title>", encoding="utf-8")
    monkeypatch.setattr("backend.legal_download_api.close_queue", lambda: None)
    pending = Event()
    origin = "http://127.0.0.1:24201"
    app = make_app(tmp_path, origin, "test-token", pending)
    with TestClient(app, base_url=origin) as client:
        route = "/api/legal/downloads/pasted-links"
        assert client.post(route).status_code == 403
        assert "set-cookie" not in client.get("/").headers
        response = client.get("/?session=test-token")
        assert "Download Attachment" in response.text
        assert "httponly" in response.headers["set-cookie"].lower()
        assert client.post(route, headers={"Origin": "https://example.test"}).status_code == 403
        assert client.get("/", headers={"Host": "example.test"}).status_code == 403
        assert client.get("/api/legal/metadata").status_code == 404
        pending.set()
        assert client.post(route).status_code == 409


def test_standalone_updates_accept_only_the_expected_release_asset(monkeypatch):
    repo = "example/download-attachment-releases"
    url = f"https://github.com/{repo}/releases/download/v1.2.0/Download-Attachment-Setup-1.2.0.exe"
    manifest = {"version": "1.2.0", "installerUrl": url, "publishedAt": "2026-11-30", "sha256": "f" * 64, "sizeBytes": 64}
    requested = []

    def read_manifest(target):
        requested.append(target)
        return manifest

    monkeypatch.setattr(updater, "_json", read_manifest)
    monkeypatch.setattr(updater, "_standalone", True)
    monkeypatch.setattr(updater, "_available", None)
    monkeypatch.setattr(updater, "APP_VERSION", "1.0.0")
    monkeypatch.setattr(updater, "ENABLED", True)
    monkeypatch.setattr(updater, "REPOSITORY", repo)
    assert updater.check()["available"]
    assert requested == [f"https://github.com/{repo}/releases/latest/download/update.json"]
    manifest["installerUrl"] = "https://github.com/example/other-app/releases/download/v1.2.0/Other.exe"
    assert updater.check()["checkFailed"]
    assert updater._available is None
