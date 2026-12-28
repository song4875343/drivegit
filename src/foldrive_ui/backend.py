"""Foldrive UI 后端桥接层，供 pywebview js_api 与本地 HTTP 模式共用。"""

from __future__ import annotations

import copy
import difflib
import json
import os
import platform
import subprocess
import sys
import threading
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import foldrive
from foldrive import (
    auth,
    autostart,
    config,
    drive,
    engine,
    executor,
    history,
    paths,
    scanner,
    scheduler,
    state,
)
from foldrive.commands import tick as tick_cmd
from googleapiclient.errors import HttpError

from . import accounts, storage

KIND_LABELS_ZH = {
    "upload_new": "本地新增 -> 上传",
    "upload_changed": "本地修改 -> 上传覆盖",
    "download_new": "云端新增 -> 下载",
    "download_changed": "云端修改 -> 下载覆盖",
    "trash_remote": "本地删除 -> 移入云端回收站",
    "recycle_local": "云端删除 -> 移入本地回收站",
    "conflict": "双端冲突 -> 需处理",
    "link": "内容一致 -> 建立关联",
    "forget": "双端已删 -> 清除记录",
    "download_new_doc": "云端新建文档 -> 导出下载",
    "download_changed_doc": "云端文档修改 -> 重新导出",
    "download_changed_doc_keep_local": "双端修改文档 -> 下载并保留本地副本",
    "upload_changed_doc": "本地修改文档 -> 回写至原云端文档",
    "upload_changed_doc_keep_drive": "双端修改文档 -> 上传并保留云端副本",
    "conflict_doc": "云端文档冲突 -> 需处理",
}

HISTORY_LABELS_ZH = {
    "upload_new": "已上传新文件",
    "upload_changed": "已更新云端文件",
    "download_new": "已下载新文件",
    "download_changed": "已更新本地文件",
    "trash_remote": "已移入云端回收站",
    "recycle_local": "已移入本地回收站",
    "conflict_keep_both": "冲突：保留双端副本",
    "conflict_local": "冲突：以本地为准",
    "conflict_drive": "冲突：以云端为准",
    "restore": "已从云端恢复",
    "download_new_doc": "已导出云端文档",
    "download_changed_doc": "已重新导出云端文档",
    "upload_changed_doc": "已回写云端文档",
}


def _ok(data: Any = None) -> dict[str, Any]:
    return {"ok": True, "data": data}


def _err(exc: BaseException | str) -> dict[str, Any]:
    if isinstance(exc, HttpError):
        return {"ok": False, "error": f"Google Drive API 错误：{exc.reason}"}
    if isinstance(exc, SystemExit):
        return {"ok": False, "error": str(exc.code) if exc.code else "操作已中止。"}
    return {"ok": False, "error": str(exc)}


def _safe_call(fn):
    def wrapper(*args, **kwargs):
        try:
            return _ok(fn(*args, **kwargs))
        except (Exception, SystemExit) as exc:
            return _err(exc)
        finally:
            try:
                storage.sync_runtime_to_legacy()
            except Exception:
                pass

    return wrapper


def _exclusive(fn):
    def wrapper(self, *args, **kwargs):
        if not self._operation_lock.acquire(blocking=False):
            raise RuntimeError("已有绑定或同步操作正在进行中，请等待本次操作完成后再试。")
        try:
            return fn(self, *args, **kwargs)
        finally:
            self._operation_lock.release()

    return wrapper


class FoldriveAPI:
    """暴露给 pywebview 前端的全部 Python API 方法。"""

    def __init__(self) -> None:
        self._window = None
        self._operation_lock = threading.Lock()
        self._auth_lock = threading.Lock()

    def bind_window(self, window: Any) -> None:
        self._window = window

    def _get_drive_service(self) -> Any:
        with self._auth_lock:
            return auth.get_service()

    # ------------------------------------------------------------------
    # 总览与系统信息
    # ------------------------------------------------------------------
    @_safe_call
    def get_overview(self) -> dict[str, Any]:
        auth_status = accounts.get_auth_status()
        account_store = accounts.list_accounts()
        folders = self._collect_folders_summary()
        try:
            bg_status = autostart.status()
        except (Exception, SystemExit) as exc:
            bg_status = f"检测失败：{exc}"

        return {
            "foldrive_version": getattr(foldrive, "__version__", "unknown"),
            "platform": platform.system(),
            "python_version": platform.python_version(),
            "app_dir": str(paths.APP_DIR),
            "credentials_dir": str(storage.CREDENTIALS_DIR),
            "log_path": str(paths.LOG_PATH),
            "registry_path": str(paths.REGISTRY_PATH),
            "auth": auth_status,
            "accounts_count": len(account_store["accounts"]),
            "active_account_id": account_store["active_id"],
            "folders": folders,
            "autostart_status": bg_status,
            "autostart_enabled": bg_status != "not registered" and not bg_status.startswith("检测失败"),
        }

    # ------------------------------------------------------------------
    # 谷歌账号与 OAuth 密钥管理
    # ------------------------------------------------------------------
    @_safe_call
    def list_accounts(self) -> dict[str, Any]:
        data = accounts.list_accounts()
        data["auth"] = accounts.get_auth_status()
        return data

    @_safe_call
    def save_account(
        self,
        email: str,
        client_id: str,
        client_secret: str,
        label: str = "",
        note: str = "",
        account_id: str | None = None,
        activate: bool = True,
    ) -> dict[str, Any]:
        result = accounts.save_account(
            email=email,
            client_id=client_id,
            client_secret=client_secret,
            label=label,
            note=note,
            account_id=account_id or None,
            activate=bool(activate),
        )
        result["auth"] = accounts.get_auth_status()
        result["accounts"] = accounts.list_accounts()["accounts"]
        return result

    @_safe_call
    def import_client_secret_json(
        self,
        raw_json_text: str,
        email: str = "",
        label: str = "",
        note: str = "",
        activate: bool = True,
    ) -> dict[str, Any]:
        client_id, client_secret, parsed = accounts.parse_client_secret_json(raw_json_text)
        result = accounts.save_account(
            email=email,
            client_id=client_id,
            client_secret=client_secret,
            label=label or email or "导入的 OAuth 客户端",
            note=note or "通过 JSON 文件导入",
            activate=bool(activate),
            raw_client_json=parsed,
        )
        result["auth"] = accounts.get_auth_status()
        result["accounts"] = accounts.list_accounts()["accounts"]
        return result

    @_safe_call
    def pick_client_secret_file(self) -> dict[str, Any]:
        if self._window is None:
            raise RuntimeError("当前未运行在 pywebview 桌面窗口模式，请直接粘贴 JSON 内容。")
        import webview

        dialog_type = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if dialog_type is None:
            dialog_type = webview.OPEN_DIALOG
        selected = self._window.create_file_dialog(
            dialog_type,
            allow_multiple=False,
            file_types=("Google OAuth JSON (*.json)", "All files (*.*)"),
        )
        if not selected:
            return {"cancelled": True}
        file_path = Path(selected[0])
        raw_text = file_path.read_text(encoding="utf-8")
        client_id, client_secret, _ = accounts.parse_client_secret_json(raw_text)
        return {
            "cancelled": False,
            "path": str(file_path),
            "filename": file_path.name,
            "client_id": client_id,
            "client_secret": client_secret,
            "raw_json": raw_text,
        }

    @_safe_call
    def activate_account(self, account_id: str, clear_existing_token: bool = False) -> dict[str, Any]:
        result = accounts.activate_account(
            account_id=account_id,
            clear_existing_token=bool(clear_existing_token),
        )
        result["auth"] = accounts.get_auth_status()
        return result

    @_safe_call
    def delete_account(self, account_id: str) -> dict[str, Any]:
        result = accounts.delete_account(account_id)
        result["auth"] = accounts.get_auth_status()
        return result

    @_safe_call
    def oauth_login(self) -> dict[str, Any]:
        auth.login()
        email = ""
        display_name = ""
        try:
            service = auth.get_service()
            info = service.about().get(fields="user").execute()
            user = info.get("user", {})
            email = user.get("emailAddress", "")
            display_name = user.get("displayName", "")
        except Exception:
            pass
        return {
            "email": email,
            "display_name": display_name,
            "auth": accounts.get_auth_status(),
        }

    @_safe_call
    def oauth_logout(self) -> dict[str, Any]:
        removed = auth.logout()
        return {"removed": removed, "auth": accounts.get_auth_status()}

    @_safe_call
    def check_whoami(self) -> dict[str, Any]:
        service = auth.get_service()
        info = service.about().get(fields="user,storageQuota").execute()
        user = info.get("user", {})
        quota = info.get("storageQuota", {})
        return {
            "email": user.get("emailAddress", ""),
            "display_name": user.get("displayName", ""),
            "storage_usage": int(quota.get("usage", 0) or 0),
            "storage_limit": int(quota.get("limit", 0) or 0),
            "auth": accounts.get_auth_status(),
        }

    # ------------------------------------------------------------------
    # 同步文件夹管理
    # ------------------------------------------------------------------
    def _collect_folders_summary(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for folder in config.registered_folders():
            entry: dict[str, Any] = {
                "path": str(folder),
                "name": folder.name,
                "valid": False,
                "drive_folder_name": "",
                "drive_folder_id": "",
                "tracked_files": 0,
                "last_pull_ok": None,
                "last_push_ok": None,
                "pull_every_minutes": 30,
                "push_every_minutes": 50,
                "is_first_sync": True,
                "error": "",
            }
            try:
                cfg = config.load_config(folder)
                st = state.load_state(folder)
                entry.update(
                    {
                        "valid": True,
                        "drive_folder_name": cfg.get("drive_folder_name", ""),
                        "drive_folder_id": cfg.get("drive_folder_id", ""),
                        "tracked_files": len(st.get("files", {})),
                        "last_pull_ok": st.get("last_pull_ok"),
                        "last_push_ok": st.get("last_push_ok"),
                        "pull_every_minutes": cfg["schedule"]["pull_every_minutes"],
                        "push_every_minutes": cfg["schedule"]["push_every_minutes"],
                        "is_first_sync": not bool(st.get("files")),
                    }
                )
            except (Exception, SystemExit) as exc:
                entry["error"] = str(exc)
            items.append(entry)
        return items

    @_safe_call
    def list_folders(self) -> list[dict[str, Any]]:
        return self._collect_folders_summary()

    @_safe_call
    def pick_local_folder(self) -> dict[str, Any]:
        if self._window is None:
            raise RuntimeError("当前未运行在 pywebview 桌面窗口模式，请手动输入本地文件夹路径。")
        import webview

        dialog_type = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        if dialog_type is None:
            dialog_type = webview.FOLDER_DIALOG
        selected = self._window.create_file_dialog(dialog_type)
        if not selected:
            return {"cancelled": True}
        folder = Path(selected[0])
        return {"cancelled": False, "path": str(folder), "name": folder.name}

    @_safe_call
    def search_drive_folders(self, folder_name: str) -> list[dict[str, Any]]:
        name = (folder_name or "").strip()
        if not name:
            raise ValueError("请输入要搜索的 Google Drive 文件夹名称。")
        service = auth.get_service()
        return drive.find_folder_by_name(service, name)

    @_safe_call
    @_exclusive
    def init_folder(
        self,
        local_path: str,
        drive_folder_name: str = "",
        drive_folder_id: str = "",
        create_if_missing: bool = True,
    ) -> dict[str, Any]:
        raw_local_path = (local_path or "").strip()
        if not raw_local_path:
            raise ValueError("请选择或填写本地文件夹路径。")
        folder = Path(raw_local_path).expanduser().resolve()
        if not folder.exists() or not folder.is_dir():
            raise ValueError(f"本地文件夹不存在：{folder}")
        if (folder / config.CONFIG_NAME).exists():
            raise ValueError(f"该目录已初始化过（已存在 {config.CONFIG_NAME}）。")
        enclosing = config.find_config_root(folder.parent)
        if enclosing is not None:
            raise ValueError(f"该目录位于已同步目录 '{enclosing}' 内部，不能嵌套绑定。")

        target_name = (drive_folder_name or "").strip() or folder.name
        target_id = (drive_folder_id or "").strip()
        created = False

        if not target_id:
            service = auth.get_service()
            matches = drive.find_folder_by_name(service, target_name)
            if len(matches) == 1:
                target_id = matches[0]["id"]
            elif len(matches) > 1:
                return {
                    "needs_selection": True,
                    "matches": matches,
                    "message": f"Google Drive 中存在 {len(matches)} 个同名文件夹 '{target_name}'，请选择其中一个。",
                }
            else:
                if not create_if_missing:
                    raise ValueError(f"未在 Google Drive 中找到名为 '{target_name}' 的文件夹。")
                target_id = drive.create_folder(service, target_name)
                created = True

        new_cfg = copy.deepcopy(config.DEFAULT_CONFIG)
        new_cfg["drive_folder_id"] = target_id
        new_cfg["drive_folder_name"] = target_name
        config.save_config(folder, new_cfg)
        config.register_folder(folder)

        return {
            "needs_selection": False,
            "created_in_drive": created,
            "local_path": str(folder),
            "drive_folder_id": target_id,
            "drive_folder_name": target_name,
        }

    @_safe_call
    def remove_folder_from_registry(self, local_path: str) -> dict[str, Any]:
        target = str(Path(local_path).resolve())
        if not paths.REGISTRY_PATH.exists():
            return {"removed": False}
        entries = json.loads(paths.REGISTRY_PATH.read_text(encoding="utf-8"))
        updated = [p for p in entries if str(Path(p).resolve()) != target]
        paths.REGISTRY_PATH.write_text(json.dumps(updated, indent=2), encoding="utf-8")
        return {"removed": len(updated) != len(entries)}

    @_safe_call
    def get_folder_config(self, local_path: str) -> dict[str, Any]:
        folder = Path(local_path).resolve()
        return config.load_config(folder)

    @_safe_call
    def save_folder_config(self, local_path: str, config_data: dict[str, Any]) -> dict[str, Any]:
        folder = Path(local_path).resolve()
        existing = config.load_config(folder)
        merged = {**existing, **config_data}
        # 校验合法性（通过临时归一化检查）
        cfg_path = folder / config.CONFIG_NAME
        merged["delete_policy"] = config._normalise_delete_policy(merged.get("delete_policy"), cfg_path)
        merged["google_native"] = config._normalise_google_native(merged.get("google_native"), cfg_path)
        sched = merged.get("schedule", {})
        merged["schedule"] = {
            "pull_every_minutes": max(1, int(sched.get("pull_every_minutes", 30))),
            "push_every_minutes": max(1, int(sched.get("push_every_minutes", 50))),
        }
        merged["max_delete_percent"] = max(0, min(100, int(merged.get("max_delete_percent", 25))))
        merged["max_delete_minimum"] = max(0, int(merged.get("max_delete_minimum", 10)))
        if merged.get("conflict_policy") not in ("ask", "keep_both"):
            merged["conflict_policy"] = "ask"
        if not isinstance(merged.get("ignore"), list):
            merged["ignore"] = list(config.DEFAULT_CONFIG["ignore"])
        config.save_config(folder, merged)
        return merged

    # ------------------------------------------------------------------
    # 差异预览 (status) 与 同步执行 (sync / push / pull)
    # ------------------------------------------------------------------
    def _inspect_folder_status(self, folder: Path, service: Any | None = None) -> dict[str, Any]:
        folder_config = config.load_config(folder)
        current_state = state.load_state(folder)
        drive_service = service if service is not None else self._get_drive_service()

        local_files = scanner.scan(folder, folder_config["ignore"], current_state["files"])
        remote_files, _remote_folders, skipped_google_native = drive.list_tree(
            drive_service, folder_config["drive_folder_id"]
        )

        is_first_sync = not current_state["files"]
        actions = engine.classify(local_files, remote_files, current_state["files"])
        actions, native_notes = engine.apply_google_native_mode(
            actions, remote_files, folder_config["google_native"]
        )
        actions, delete_notes = engine.apply_delete_policy(
            actions, folder_config["delete_policy"]
        )
        if is_first_sync:
            actions = engine.downgrade_for_first_sync(actions)

        mass_delete_warning = engine.mass_delete_check(
            actions,
            len(local_files),
            len(remote_files),
            folder_config["max_delete_percent"],
            folder_config["max_delete_minimum"],
        )

        counts_by_kind: dict[str, int] = {}
        incoming_count = 0
        outgoing_count = 0
        conflict_count = 0
        meta_count = 0
        serialized_actions = []
        for act in actions:
            counts_by_kind[act.kind] = counts_by_kind.get(act.kind, 0) + 1
            if act.kind in engine.UPLOAD_KINDS:
                direction = "upload"
                outgoing_count += 1
            elif act.kind in engine.DOWNLOAD_KINDS:
                direction = "download"
                incoming_count += 1
            elif act.kind in ("conflict", "conflict_doc"):
                direction = "conflict"
                conflict_count += 1
            else:
                direction = "meta"
                meta_count += 1
            serialized_actions.append(
                {
                    "kind": act.kind,
                    "label": KIND_LABELS_ZH.get(act.kind, act.kind),
                    "relpath": act.relpath,
                    "reason": act.reason,
                    "winner": act.winner,
                    "direction": direction,
                }
            )

        return {
            "folder": str(folder),
            "drive_folder_name": folder_config["drive_folder_name"],
            "drive_folder_id": folder_config["drive_folder_id"],
            "local_count": len(local_files),
            "remote_count": len(remote_files),
            "is_first_sync": is_first_sync,
            "total_pending": len(actions),
            "incoming_count": incoming_count,
            "outgoing_count": outgoing_count,
            "conflict_count": conflict_count,
            "meta_count": meta_count,
            "counts_by_kind": counts_by_kind,
            "actions": serialized_actions,
            "notes": native_notes + delete_notes,
            "skipped_google_native": skipped_google_native,
            "mass_delete_warning": mass_delete_warning,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }

    @_safe_call
    def get_folder_status(self, local_path: str) -> dict[str, Any]:
        folder = Path(local_path).resolve()
        return self._inspect_folder_status(folder)

    @_safe_call
    def refresh_all_statuses(self) -> dict[str, Any]:
        folders = self._collect_folders_summary()
        statuses: dict[str, dict[str, Any]] = {}
        checked_at = datetime.now(timezone.utc).isoformat()
        if not folders:
            return {"checked_at": checked_at, "folders": folders, "statuses": statuses}

        service = self._get_drive_service()
        for item in folders:
            folder_path = item["path"]
            if not item.get("valid"):
                statuses[folder_path] = _err(item.get("error") or "文件夹配置无效")
                continue
            try:
                statuses[folder_path] = _ok(
                    self._inspect_folder_status(Path(folder_path).resolve(), service=service)
                )
            except (Exception, SystemExit) as exc:
                statuses[folder_path] = _err(exc)

        return {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "folders": folders,
            "statuses": statuses,
        }

    @_safe_call
    @_exclusive
    def run_sync_action(
        self,
        local_path: str,
        mode: str = "sync",
        conflict_strategy: str = "keep_both",
        allow_mass_delete: bool = False,
    ) -> dict[str, Any]:
        """执行 push / pull / sync，并避免在 GUI 中触发终端交互阻塞。"""
        if mode not in ("sync", "push", "pull"):
            raise ValueError(f"不支持的同步模式：{mode}")
        if conflict_strategy not in ("keep_both", "local", "drive", "skip"):
            conflict_strategy = "keep_both"

        folder = Path(local_path).resolve()
        folder_config = config.load_config(folder)
        current_state = state.load_state(folder)
        service = auth.get_service()

        local_files = scanner.scan(folder, folder_config["ignore"], current_state["files"])
        remote_files, remote_folders, _skipped = drive.list_tree(
            service, folder_config["drive_folder_id"]
        )
        current_state["folders"].update(remote_folders)

        is_first_sync = not current_state["files"]
        actions = engine.classify(local_files, remote_files, current_state["files"])
        actions, _native_notes = engine.apply_google_native_mode(
            actions, remote_files, folder_config["google_native"]
        )
        if is_first_sync:
            actions = engine.downgrade_for_first_sync(actions)
        actions, _delete_notes = engine.apply_delete_policy(
            actions, folder_config["delete_policy"]
        )
        refusal = engine.mass_delete_check(
            actions,
            len(local_files),
            len(remote_files),
            folder_config["max_delete_percent"],
            folder_config["max_delete_minimum"],
        )
        if refusal and not allow_mass_delete:
            raise ValueError(refusal)

        pull_actions = [
            a for a in actions if a.kind in engine.DOWNLOAD_KINDS or a.kind in ("link", "forget")
        ]
        push_actions = [
            a for a in actions if a.kind in engine.UPLOAD_KINDS or a.kind in ("link", "forget")
        ]
        conflicts = [a for a in actions if a.kind in ("conflict", "conflict_doc")]
        overrides = folder_config.get("conflict_overrides", {})
        conflict_choices = [
            (act, overrides.get(act.relpath, conflict_strategy)) for act in conflicts
        ]

        pull_summary = None
        push_summary = None
        conflict_notes: list[str] = []

        try:
            if mode in ("pull", "sync"):
                if pull_actions:
                    pull_summary = executor.pull(
                        service, folder, current_state, pull_actions, local_files, remote_files
                    )
                else:
                    pull_summary = {"downloaded": 0, "updated": 0, "recycled": 0, "linked": 0, "failed": 0}
                current_state["last_pull_ok"] = datetime.now(timezone.utc).isoformat()

            if mode in ("push", "sync"):
                if push_actions:
                    push_summary = executor.push(
                        service,
                        folder,
                        folder_config["drive_folder_id"],
                        current_state,
                        push_actions,
                        local_files,
                        remote_files,
                    )
                else:
                    push_summary = {"uploaded": 0, "updated": 0, "trashed": 0, "linked": 0, "failed": 0}
                current_state["last_push_ok"] = datetime.now(timezone.utc).isoformat()

            if conflict_choices:
                conflict_notes = executor.apply_conflict_choices(
                    service,
                    folder,
                    folder_config["drive_folder_id"],
                    current_state,
                    conflict_choices,
                    local_files,
                    remote_files,
                )
        finally:
            state.save_state(folder, current_state)

        return {
            "mode": mode,
            "pull_summary": pull_summary,
            "push_summary": push_summary,
            "conflict_count": len(conflict_choices),
            "conflict_notes": conflict_notes,
            "last_pull_ok": current_state.get("last_pull_ok"),
            "last_push_ok": current_state.get("last_push_ok"),
        }

    # ------------------------------------------------------------------
    # 云端浏览 (ls) 与 单文件恢复 (restore)
    # ------------------------------------------------------------------
    @_safe_call
    def list_drive_folder(self, folder_name: str) -> dict[str, Any]:
        name = (folder_name or "").strip()
        if not name:
            raise ValueError("请输入 Google Drive 文件夹名称。")
        service = auth.get_service()
        matches = drive.find_folder_by_name(service, name)
        if not matches:
            raise ValueError(f"未在 Google Drive 中找到文件夹 '{name}'。")

        results = []
        for match in matches:
            children = drive.list_children(service, match["id"])
            results.append(
                {
                    "id": match["id"],
                    "name": match["name"],
                    "items": [
                        {
                            "id": c.get("id", ""),
                            "name": c.get("name", ""),
                            "mimeType": c.get("mimeType", ""),
                            "is_folder": c.get("mimeType") == drive.FOLDER_MIME_TYPE,
                            "size": int(c.get("size", 0) or 0),
                            "modifiedTime": c.get("modifiedTime", ""),
                        }
                        for c in children
                    ],
                }
            )
        return {"folders": results}

    @_safe_call
    def list_linked_drive_files(self, local_path: str) -> dict[str, Any]:
        folder = Path(local_path).resolve()
        folder_config = config.load_config(folder)
        service = auth.get_service()
        remote_files, _folders, _skipped = drive.list_tree(
            service, folder_config["drive_folder_id"]
        )
        items = []
        for relpath, info in sorted(remote_files.items()):
            items.append(
                {
                    "relpath": relpath,
                    "id": info.get("id", ""),
                    "size": info.get("size", 0),
                    "modified": info.get("modified", ""),
                    "is_google_native": bool(info.get("is_google_native")),
                    "exists_locally": (folder / relpath).exists(),
                }
            )
        return {
            "drive_folder_name": folder_config["drive_folder_name"],
            "files": items,
        }

    @_safe_call
    def restore_file(self, local_path: str, relpath: str, force: bool = False) -> dict[str, Any]:
        folder = Path(local_path).resolve()
        folder_config = config.load_config(folder)
        current_state = state.load_state(folder)
        service = auth.get_service()

        remote_files, _folders, _skipped = drive.list_tree(
            service, folder_config["drive_folder_id"]
        )
        wanted = (relpath or "").strip().replace("\\", "/").lstrip("./")
        remote_entry = remote_files.get(wanted)
        if remote_entry is None:
            near = [n for n in sorted(remote_files) if wanted.lower() in n.lower()][:8]
            if not near:
                near = difflib.get_close_matches(wanted, sorted(remote_files), n=5, cutoff=0.6)
            hint = f" 相近文件：{', '.join(near)}" if near else ""
            raise ValueError(f"云端文件夹中未找到 '{wanted}'。{hint}")

        dest = folder / wanted
        if dest.exists() and not force:
            raise ValueError(f"本地文件已存在：{dest}。如需覆盖请勾选“强制覆盖”。")

        dest.parent.mkdir(parents=True, exist_ok=True)
        if remote_entry.get("is_google_native"):
            drive.download_native(service, remote_entry["id"], remote_entry["export_mime"], dest)
            file_stat = dest.stat()
            md5 = None
        else:
            drive.download(service, remote_entry["id"], dest)
            file_stat = dest.stat()
            md5 = remote_entry["md5"]

        current_state["files"][wanted] = {
            "size": file_stat.st_size,
            "mtime": file_stat.st_mtime,
            "md5": md5,
            "drive_file_id": remote_entry["id"],
            "drive_modified": remote_entry.get("modified"),
        }
        state.save_state(folder, current_state)
        history.record(folder, "restore", wanted, remote_entry["id"])

        return {"relpath": wanted, "restored_to": str(dest)}

    # ------------------------------------------------------------------
    # 操作历史、后台日志与自动定时任务
    # ------------------------------------------------------------------
    @_safe_call
    def get_folder_history(self, local_path: str, limit: int = 100) -> list[dict[str, Any]]:
        folder = Path(local_path).resolve()
        entries = history.read(folder, limit=int(limit) if limit else None)
        for item in entries:
            item["label"] = HISTORY_LABELS_ZH.get(item.get("kind", ""), item.get("kind", ""))
        return entries

    @_safe_call
    def get_app_log(self, max_lines: int = 200) -> dict[str, Any]:
        if not paths.LOG_PATH.exists():
            return {"path": str(paths.LOG_PATH), "content": "", "exists": False}
        lines = paths.LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = lines[-int(max_lines):] if max_lines else lines
        return {"path": str(paths.LOG_PATH), "content": "\n".join(tail), "exists": True}

    @_safe_call
    def autostart_status(self) -> dict[str, Any]:
        status_text = autostart.status()
        return {
            "status": status_text,
            "enabled": status_text != "not registered",
            "interval_minutes": autostart.INTERVAL_MINUTES,
        }

    @_safe_call
    def autostart_enable(self) -> dict[str, Any]:
        def _tick_command() -> str:
            windowless = Path(sys.executable).with_name("pythonw.exe")
            executable = windowless if windowless.exists() else Path(sys.executable)
            return f'"{executable}" -m foldrive_ui.tick'

        setattr(autostart, "_foldrive_command", _tick_command)
        setattr(autostart, "_cron_command", _tick_command)
        relaxed_battery = autostart.install()
        return {
            "enabled": True,
            "relaxed_battery": relaxed_battery,
            "status": autostart.status(),
        }

    @_safe_call
    def autostart_disable(self) -> dict[str, Any]:
        autostart.uninstall()
        return {"enabled": False, "status": autostart.status()}

    @_safe_call
    def run_tick_now(self) -> dict[str, Any]:
        tick_cmd.run(Namespace())
        log_tail = ""
        if paths.LOG_PATH.exists():
            lines = paths.LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
            log_tail = "\n".join(lines[-30:])
        return {"ran_at": datetime.now(timezone.utc).isoformat(), "log_tail": log_tail}

    @_safe_call
    def open_in_file_manager(self, target_path: str) -> dict[str, Any]:
        path = Path(target_path).expanduser().resolve()
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return {"opened": str(path)}
