"""Foldrive UI 自动化测试：覆盖账号密钥保存、配置读写与本地 HTTP/API 桥接。"""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest
from foldrive import auth, config, history, paths

from foldrive_ui import accounts, app, network, storage
from foldrive_ui.backend import FoldriveAPI


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    app_dir = tmp_path / "app_data"
    app_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "APP_DIR", app_dir)
    monkeypatch.setattr(paths, "TOKEN_PATH", app_dir / "token.json")
    monkeypatch.setattr(paths, "REGISTRY_PATH", app_dir / "folders.json")
    monkeypatch.setattr(paths, "LOG_DIR", app_dir / "logs")
    monkeypatch.setattr(paths, "LOG_PATH", app_dir / "logs" / "foldrive.log")
    monkeypatch.setattr(auth, "APP_DIR", app_dir)
    monkeypatch.setattr(auth, "TOKEN_PATH", app_dir / "token.json")
    monkeypatch.setattr(auth, "CLIENT_SECRET_PATH", app_dir / "client_secret.json")
    monkeypatch.setattr(config, "REGISTRY_PATH", app_dir / "folders.json")
    monkeypatch.setattr(accounts, "ACCOUNTS_STORE_PATH", app_dir / "ui_accounts.json")
    return tmp_path


def test_save_switch_and_delete_google_accounts(isolated_env: Path) -> None:
    api = FoldriveAPI()

    # 保存第一组谷歌账号与 OAuth 密钥
    res1 = api.save_account(
        email="alice@gmail.com",
        client_id="123456-abc.apps.googleusercontent.com",
        client_secret="GOCSPX-secret-alice",
        label="主力账号",
        note="个人云盘",
    )
    assert res1["ok"] is True
    assert auth.CLIENT_SECRET_PATH.exists()
    client_data = json.loads(auth.CLIENT_SECRET_PATH.read_text(encoding="utf-8"))
    assert client_data["installed"]["client_id"] == "123456-abc.apps.googleusercontent.com"
    assert client_data["installed"]["client_secret"] == "GOCSPX-secret-alice"

    # 保存第二组账号但不立即激活
    res2 = api.save_account(
        email="bob@gmail.com",
        client_id="999999-xyz.apps.googleusercontent.com",
        client_secret="GOCSPX-secret-bob",
        label="工作账号",
        activate=False,
    )
    assert res2["ok"] is True
    bob_id = res2["data"]["account"]["id"]

    listed = api.list_accounts()
    assert listed["ok"] is True
    assert len(listed["data"]["accounts"]) == 2
    assert listed["data"]["active_id"] == res1["data"]["account"]["id"]

    # 切换到第二组账号，client_secret.json 应同步更新
    switched = api.activate_account(bob_id, clear_existing_token=True)
    assert switched["ok"] is True
    updated_client = json.loads(auth.CLIENT_SECRET_PATH.read_text(encoding="utf-8"))
    assert updated_client["installed"]["client_id"] == "999999-xyz.apps.googleusercontent.com"

    # 删除第二组账号，应自动回落到第一组
    deleted = api.delete_account(bob_id)
    assert deleted["ok"] is True
    assert deleted["data"]["remaining"] == 1


def test_reject_invalid_or_web_oauth_credentials(isolated_env: Path) -> None:
    api = FoldriveAPI()

    bad_cid = api.save_account("a@gmail.com", "not-a-valid-id", "GOCSPX-123")
    assert bad_cid["ok"] is False
    assert ".apps.googleusercontent.com" in bad_cid["error"]

    web_json = json.dumps({"web": {"client_id": "111.apps.googleusercontent.com", "client_secret": "sec"}})
    bad_web = api.import_client_secret_json(web_json, email="a@gmail.com")
    assert bad_web["ok"] is False
    assert "Desktop app" in bad_web["error"]


def test_folder_config_and_history_roundtrip(isolated_env: Path) -> None:
    sync_dir = isolated_env / "my_notes"
    sync_dir.mkdir()

    cfg = dict(config.DEFAULT_CONFIG)
    cfg["drive_folder_id"] = "drive-folder-123"
    cfg["drive_folder_name"] = "my_notes"
    config.save_config(sync_dir, cfg)
    config.register_folder(sync_dir)
    history.record(sync_dir, "upload_new", "hello.txt", "file-id-1")

    api = FoldriveAPI()
    overview = api.get_overview()
    assert overview["ok"] is True
    assert len(overview["data"]["folders"]) == 1
    assert overview["data"]["folders"][0]["drive_folder_id"] == "drive-folder-123"

    saved = api.save_folder_config(
        str(sync_dir),
        {
            "schedule": {"pull_every_minutes": 15, "push_every_minutes": 20},
            "delete_policy": {"local": "trash", "drive": "never_delete"},
            "google_native": {"docs": "two_way", "sheets": "skip", "slides": "download_only"},
        },
    )
    assert saved["ok"] is True
    assert saved["data"]["schedule"]["pull_every_minutes"] == 15
    assert saved["data"]["delete_policy"]["drive"] == "never_delete"
    assert saved["data"]["google_native"]["docs"] == "two_way"

    hist = api.get_folder_history(str(sync_dir), 10)
    assert hist["ok"] is True
    assert len(hist["data"]) == 1
    assert hist["data"][0]["path"] == "hello.txt"


def test_project_credentials_bootstrap_bidirectional(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = isolated_env / "credentials"
    creds.mkdir()
    monkeypatch.setattr(storage, "CREDENTIALS_DIR", creds)
    monkeypatch.setattr(storage, "_bootstrap_done", False)

    project_files = {
        "ui_accounts.json": '{"active_id": null, "accounts": []}',
        "client_secret.json": '{"installed": {"client_id": "cid"}}',
        "token.json": '{"token": "project-token"}',
    }
    for name, content in project_files.items():
        (creds / name).write_text(content, encoding="utf-8")

    # 场景1：AppData 缺失时，项目 credentials 自动补齐到 foldrive 数据目录
    report = storage.bootstrap()
    assert report["token.json"] == "project->appdata"
    for name, content in project_files.items():
        assert (paths.APP_DIR / name).read_text(encoding="utf-8") == content
    assert auth.CLIENT_SECRET_PATH == creds / "client_secret.json"
    assert paths.TOKEN_PATH == creds / "token.json"

    # 场景2：项目 credentials 缺失时，从已有的 AppData 迁移回项目目录
    (creds / "token.json").unlink()
    (creds / "client_secret.json").unlink()
    monkeypatch.setattr(storage, "_bootstrap_done", False)
    storage.bootstrap()
    assert (creds / "token.json").exists()
    assert (creds / "client_secret.json").exists()


def test_project_credentials_runtime_sync_to_legacy(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = isolated_env / "credentials"
    creds.mkdir()
    monkeypatch.setattr(storage, "CREDENTIALS_DIR", creds)
    monkeypatch.setattr(storage, "_bootstrap_done", False)
    monkeypatch.setattr(accounts, "ACCOUNTS_STORE_PATH", creds / "ui_accounts.json")

    (creds / "token.json").write_text('{"token": "old"}', encoding="utf-8")
    storage.bootstrap()

    # 运行期刷新 token 后镜像到 AppData，供后台 tick 使用
    (creds / "token.json").write_text('{"token": "new"}', encoding="utf-8")
    storage.sync_runtime_to_legacy()
    assert json.loads((paths.APP_DIR / "token.json").read_text(encoding="utf-8"))["token"] == "new"

    # 退出登录删除项目 token 后，AppData 中的旧 token 也被清理
    (creds / "token.json").unlink()
    storage.sync_runtime_to_legacy()
    assert not (paths.APP_DIR / "token.json").exists()


def test_init_folder_requires_local_path(isolated_env: Path) -> None:
    api = FoldriveAPI()
    res = api.init_folder("", "Notes", "", True)
    assert res["ok"] is False
    assert "本地文件夹" in res["error"]


def test_sync_operation_rejects_concurrent_run(isolated_env: Path) -> None:
    api = FoldriveAPI()
    assert api._operation_lock.acquire(blocking=False)
    try:
        res = api.run_sync_action(str(isolated_env))
    finally:
        api._operation_lock.release()
    assert res["ok"] is False
    assert "正在进行中" in res["error"]


def test_proxy_detection_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7897")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7897")
    proxy = network.detect_proxy()
    assert proxy is not None
    assert proxy.kind == "http"
    assert proxy.host == "127.0.0.1"
    assert proxy.port == 7897
    assert proxy.url == "http://127.0.0.1:7897"

    monkeypatch.setenv("HTTPS_PROXY", "socks5://127.0.0.1:1080")
    proxy = network.detect_proxy()
    assert proxy is not None
    assert proxy.kind == "socks5"
    assert proxy.port == 1080


def test_browser_server_http_bridge(isolated_env: Path) -> None:
    api = FoldriveAPI()
    server = app.run_browser_server(api, port=0, open_browser=False)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/index.html", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert resp.status == 200
            assert "谷歌账号与密钥" in html
            assert "同步工作台" in html
            assert "全部刷新" in html
            assert "全部更新" in html

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/get_overview",
            data=json.dumps({"args": []}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            assert payload["ok"] is True
            assert "foldrive_version" in payload["data"]
    finally:
        server.shutdown()
        server.server_close()


def test_refresh_all_statuses_returns_directional_diff_counts(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from foldrive import drive, state

    folder_ok = isolated_env / "workspace_a"
    folder_ok.mkdir()
    (folder_ok / "local_new.txt").write_text("hello local", encoding="utf-8")

    cfg_a = dict(config.DEFAULT_CONFIG)
    cfg_a["drive_folder_id"] = "drive-a"
    cfg_a["drive_folder_name"] = "workspace_a"
    config.save_config(folder_ok, cfg_a)
    config.register_folder(folder_ok)

    # 预先写入一条已追踪状态，避免被判定为首次同步降级
    state.save_state(
        folder_ok,
        {
            "version": 1,
            "folders": {},
            "files": {
                "gemini_edited.md": {
                    "size": 5,
                    "mtime": 100.0,
                    "md5": "old-md5",
                    "drive_file_id": "remote-1",
                    "drive_modified": "2026-01-01T00:00:00Z",
                }
            },
        },
    )
    (folder_ok / "gemini_edited.md").write_text("v1", encoding="utf-8")

    # 再注册一个配置损坏的目录，验证批量刷新容错
    folder_broken = isolated_env / "broken_dir"
    folder_broken.mkdir()
    (folder_broken / config.CONFIG_NAME).write_text("{invalid json", encoding="utf-8")
    config.register_folder(folder_broken)

    fake_remote = {
        "gemini_edited.md": {
            "id": "remote-1",
            "size": 12,
            "md5": "new-remote-md5",
            "modified": "2026-12-28T00:00:00Z",
            "is_google_native": False,
        },
        "gemini_added.md": {
            "id": "remote-2",
            "size": 10,
            "md5": "added-md5",
            "modified": "2026-12-28T00:00:00Z",
            "is_google_native": False,
        },
    }

    monkeypatch.setattr(auth, "get_service", lambda: object())
    monkeypatch.setattr(drive, "list_tree", lambda service, fid: (fake_remote, {}, 0))

    api = FoldriveAPI()
    res = api.refresh_all_statuses()
    assert res["ok"] is True
    statuses = res["data"]["statuses"]
    ok_key = str(folder_ok.resolve())
    broken_key = str(folder_broken.resolve())

    assert statuses[ok_key]["ok"] is True
    detail = statuses[ok_key]["data"]
    assert detail["incoming_count"] >= 1  # gemini_added.md (以及可能的 gemini_edited.md)
    assert detail["outgoing_count"] >= 1  # local_new.txt
    assert detail["total_pending"] == len(detail["actions"])
    assert detail["checked_at"]

    assert statuses[broken_key]["ok"] is False
