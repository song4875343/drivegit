"""谷歌账号与 OAuth 密钥记录、保存、切换与认证状态管理。

将用户记录的谷歌账号信息（邮箱、备注、OAuth Client ID、Client Secret）持久化保存在
项目根目录 credentials 下的 ui_accounts.json，并与同目录下的 client_secret.json /
token.json 保持同步（启动时自动镜像到 foldrive 原生的应用数据目录）。
"""

from __future__ import annotations

import json
import os
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from foldrive import auth, paths

from . import network, storage

storage.configure_paths()
network.install_proxy_support()

ACCOUNTS_STORE_PATH = storage.CREDENTIALS_DIR / "ui_accounts.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _harden_file_permissions(file_path: Path) -> None:
    """在 POSIX 系统上将敏感凭据文件权限收紧为 0600。"""
    if os.name != "nt":
        try:
            os.chmod(file_path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass


def build_installed_client_secret(client_id: str, client_secret: str) -> dict[str, Any]:
    """构造与 Google Cloud Console 下载格式一致的 Desktop OAuth JSON。"""
    return {
        "installed": {
            "client_id": client_id.strip(),
            "client_secret": client_secret.strip(),
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
            "redirect_uris": ["http://localhost"],
        }
    }


def validate_client_credentials(client_id: str, client_secret: str) -> None:
    cid = (client_id or "").strip()
    csec = (client_secret or "").strip()
    if not cid:
        raise ValueError("Client ID 不能为空。")
    if not cid.endswith(".apps.googleusercontent.com"):
        raise ValueError("Client ID 格式不正确，应以 .apps.googleusercontent.com 结尾。")
    if not csec:
        raise ValueError("Client Secret 不能为空。")


def parse_client_secret_json(raw_text: str) -> tuple[str, str, dict[str, Any]]:
    """解析 Google Cloud 下载的 client_secret_*.json 内容。"""
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 格式无效：{exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("凭据文件内容必须是 JSON 对象。")

    if "web" in data and "installed" not in data:
        raise ValueError(
            "检测到 Web 应用类型的 OAuth 凭据。foldrive 需要 Desktop app（桌面应用）类型的 OAuth 客户端。"
        )

    installed = data.get("installed")
    if not isinstance(installed, dict) or not installed.get("client_id") or not installed.get("client_secret"):
        raise ValueError("JSON 中缺少 installed.client_id 或 installed.client_secret 字段。")

    client_id = str(installed["client_id"]).strip()
    client_secret = str(installed["client_secret"]).strip()
    validate_client_credentials(client_id, client_secret)
    return client_id, client_secret, data


def _read_store() -> dict[str, Any]:
    if not ACCOUNTS_STORE_PATH.exists():
        return {"active_id": None, "accounts": []}
    try:
        data = json.loads(ACCOUNTS_STORE_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"active_id": None, "accounts": []}
        accounts = data.get("accounts")
        if not isinstance(accounts, list):
            accounts = []
        return {"active_id": data.get("active_id"), "accounts": accounts}
    except (OSError, json.JSONDecodeError):
        return {"active_id": None, "accounts": []}


def _write_store(store: dict[str, Any]) -> None:
    paths.APP_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = ACCOUNTS_STORE_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, ACCOUNTS_STORE_PATH)
    _harden_file_permissions(ACCOUNTS_STORE_PATH)


def write_foldrive_client_secret(
    client_id: str,
    client_secret: str,
    raw_client_json: dict[str, Any] | None = None,
) -> Path:
    """将 OAuth 凭据写入 foldrive 原生的 client_secret.json 路径。"""
    validate_client_credentials(client_id, client_secret)
    payload = raw_client_json or build_installed_client_secret(client_id, client_secret)
    paths.APP_DIR.mkdir(parents=True, exist_ok=True)
    auth.CLIENT_SECRET_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _harden_file_permissions(auth.CLIENT_SECRET_PATH)
    return auth.CLIENT_SECRET_PATH


def sync_existing_client_secret_into_store() -> dict[str, Any]:
    """如果系统中已有 foldrive client_secret.json 但 UI 记录为空，则自动导入一条默认记录。"""
    store = _read_store()
    if store["accounts"] or not auth.CLIENT_SECRET_PATH.exists():
        return store

    try:
        raw_text = auth.CLIENT_SECRET_PATH.read_text(encoding="utf-8")
        client_id, client_secret, _ = parse_client_secret_json(raw_text)
    except (OSError, ValueError):
        return store

    record_id = uuid.uuid4().hex[:12]
    record = {
        "id": record_id,
        "label": "已检测到的本机凭据",
        "email": "",
        "client_id": client_id,
        "client_secret": client_secret,
        "note": f"自动从 {auth.CLIENT_SECRET_PATH.name} 导入",
        "updated_at": _now_iso(),
    }
    store["accounts"].append(record)
    store["active_id"] = record_id
    _write_store(store)
    return store


def list_accounts() -> dict[str, Any]:
    store = sync_existing_client_secret_into_store()
    return {
        "active_id": store.get("active_id"),
        "accounts": store.get("accounts", []),
        "store_path": str(ACCOUNTS_STORE_PATH),
        "client_secret_path": str(auth.CLIENT_SECRET_PATH),
        "token_path": str(paths.TOKEN_PATH),
    }


def save_account(
    email: str,
    client_id: str,
    client_secret: str,
    label: str = "",
    note: str = "",
    account_id: str | None = None,
    activate: bool = True,
    raw_client_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """新增或更新谷歌账号与 OAuth 密钥记录，并在激活时同步写入 client_secret.json。"""
    validate_client_credentials(client_id, client_secret)
    store = _read_store()
    clean_email = (email or "").strip()
    clean_label = (label or "").strip() or clean_email or "默认 Google 账号"
    clean_note = (note or "").strip()
    clean_cid = client_id.strip()
    clean_csec = client_secret.strip()

    target: dict[str, Any] | None = None
    if account_id:
        for item in store["accounts"]:
            if item.get("id") == account_id:
                target = item
                break

    if target is None:
        target = {
            "id": uuid.uuid4().hex[:12],
            "label": clean_label,
            "email": clean_email,
            "client_id": clean_cid,
            "client_secret": clean_csec,
            "note": clean_note,
            "updated_at": _now_iso(),
        }
        store["accounts"].append(target)
    else:
        target["label"] = clean_label
        target["email"] = clean_email
        target["client_id"] = clean_cid
        target["client_secret"] = clean_csec
        target["note"] = clean_note
        target["updated_at"] = _now_iso()

    credentials_changed = False
    if activate or not store.get("active_id"):
        old_active_id = store.get("active_id")
        store["active_id"] = target["id"]
        write_foldrive_client_secret(clean_cid, clean_csec, raw_client_json=raw_client_json)
        if old_active_id and old_active_id != target["id"]:
            credentials_changed = True

    _write_store(store)
    return {
        "account": target,
        "active_id": store["active_id"],
        "credentials_changed": credentials_changed,
    }


def activate_account(account_id: str, clear_existing_token: bool = False) -> dict[str, Any]:
    """切换当前生效的谷歌账号与 OAuth 密钥配置。"""
    store = _read_store()
    target = next((item for item in store["accounts"] if item.get("id") == account_id), None)
    if target is None:
        raise ValueError("未找到指定的账号记录。")

    write_foldrive_client_secret(target["client_id"], target["client_secret"])
    store["active_id"] = target["id"]
    _write_store(store)

    token_cleared = False
    if clear_existing_token and paths.TOKEN_PATH.exists():
        paths.TOKEN_PATH.unlink()
        token_cleared = True

    return {
        "account": target,
        "active_id": target["id"],
        "token_cleared": token_cleared,
    }


def delete_account(account_id: str) -> dict[str, Any]:
    store = _read_store()
    before = len(store["accounts"])
    store["accounts"] = [item for item in store["accounts"] if item.get("id") != account_id]
    if len(store["accounts"]) == before:
        raise ValueError("未找到要删除的账号记录。")

    if store.get("active_id") == account_id:
        store["active_id"] = store["accounts"][0]["id"] if store["accounts"] else None
        if store["active_id"]:
            first = store["accounts"][0]
            write_foldrive_client_secret(first["client_id"], first["client_secret"])

    _write_store(store)
    return {"active_id": store.get("active_id"), "remaining": len(store["accounts"])}


def get_auth_status() -> dict[str, Any]:
    """检查当前 client_secret.json 与 token.json 的本地状态（不发起网络阻塞）。"""
    client_secret_exists = auth.CLIENT_SECRET_PATH.exists()
    token_exists = paths.TOKEN_PATH.exists()
    client_id_preview = ""
    if client_secret_exists:
        try:
            data = json.loads(auth.CLIENT_SECRET_PATH.read_text(encoding="utf-8"))
            client_id_preview = str(data.get("installed", {}).get("client_id", ""))
        except (OSError, json.JSONDecodeError):
            client_id_preview = ""

    token_valid = False
    token_expired = False
    has_refresh_token = False
    if token_exists:
        try:
            token_data = json.loads(paths.TOKEN_PATH.read_text(encoding="utf-8"))
            has_refresh_token = bool(token_data.get("refresh_token"))
            expiry = token_data.get("expiry")
            if expiry:
                exp_dt = datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                token_expired = exp_dt <= datetime.now(timezone.utc)
                token_valid = not token_expired or has_refresh_token
            else:
                token_valid = bool(token_data.get("token")) or has_refresh_token
        except (OSError, ValueError, json.JSONDecodeError):
            token_valid = False

    return {
        "client_secret_exists": client_secret_exists,
        "client_secret_path": str(auth.CLIENT_SECRET_PATH),
        "client_id": client_id_preview,
        "token_exists": token_exists,
        "token_path": str(paths.TOKEN_PATH),
        "token_valid": token_valid,
        "token_expired": token_expired,
        "has_refresh_token": has_refresh_token,
        "app_dir": str(paths.APP_DIR),
    }
