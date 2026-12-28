"""项目内 Google 凭据存储与原生目录同步。

三个敏感文件（ui_accounts.json / client_secret.json / token.json）默认保存在项目根目录的
credentials 目录内，随项目一起移动；启动时自动与原 foldrive 数据目录（%APPDATA%/foldrive）
双向补齐，保证 GUI 与后台定时任务都能直接使用。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

CREDENTIAL_FILES = ("ui_accounts.json", "client_secret.json", "token.json")

_bootstrap_done = False


def _detect_project_root() -> Path:
    env_dir = os.environ.get("FOLDRIVE_UI_PROJECT_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src").is_dir():
            return parent
    cwd = Path.cwd()
    if (cwd / "pyproject.toml").is_file():
        return cwd
    return cwd


PROJECT_ROOT = _detect_project_root()
CREDENTIALS_DIR = Path(
    os.environ.get("FOLDRIVE_UI_CREDENTIALS_DIR", str(PROJECT_ROOT / "credentials"))
).expanduser().resolve()


def configure_paths() -> None:
    """让 foldrive 原生模块的 token / client_secret 指向项目 credentials 目录。"""
    from foldrive import auth, paths

    paths.TOKEN_PATH = CREDENTIALS_DIR / "token.json"
    auth.TOKEN_PATH = paths.TOKEN_PATH
    auth.CLIENT_SECRET_PATH = CREDENTIALS_DIR / "client_secret.json"


def _copy_if_changed(src: Path, dst: Path) -> bool:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        try:
            if src.read_bytes() == dst.read_bytes():
                return False
        except OSError:
            pass
    shutil.copy2(src, dst)
    return True


def _legacy_dir() -> Path:
    from foldrive import paths

    return Path(paths.APP_DIR)


def bootstrap() -> dict[str, str]:
    """启动引导：在项目 credentials 与 %APPDATA%/foldrive 之间双向补齐缺失或较新的文件。"""
    global _bootstrap_done
    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    legacy = _legacy_dir()
    legacy.mkdir(parents=True, exist_ok=True)

    report: dict[str, str] = {}
    for name in CREDENTIAL_FILES:
        project_file = CREDENTIALS_DIR / name
        legacy_file = legacy / name
        if project_file.exists() and legacy_file.exists():
            project_mtime = project_file.stat().st_mtime
            legacy_mtime = legacy_file.stat().st_mtime
            if legacy_mtime > project_mtime and _copy_if_changed(legacy_file, project_file):
                report[name] = "appdata->project"
            elif _copy_if_changed(project_file, legacy_file):
                report[name] = "project->appdata"
            else:
                report[name] = "ok"
        elif project_file.exists():
            _copy_if_changed(project_file, legacy_file)
            report[name] = "project->appdata"
        elif legacy_file.exists():
            _copy_if_changed(legacy_file, project_file)
            report[name] = "appdata->project"
        else:
            report[name] = "missing"

    configure_paths()
    _bootstrap_done = True
    return report


def sync_runtime_to_legacy() -> None:
    """将实际生效的凭据镜像回 %APPDATA%/foldrive，供 foldrive CLI / 后台任务使用。"""
    if not _bootstrap_done:
        return
    from foldrive import auth, paths

    from . import accounts

    legacy = _legacy_dir()
    legacy.mkdir(parents=True, exist_ok=True)
    runtime_files = {
        "ui_accounts.json": Path(accounts.ACCOUNTS_STORE_PATH),
        "client_secret.json": Path(auth.CLIENT_SECRET_PATH),
        "token.json": Path(paths.TOKEN_PATH),
    }
    for name, source in runtime_files.items():
        target = legacy / name
        try:
            if source.resolve() == target.resolve():
                continue
        except OSError:
            pass
        if source.exists():
            _copy_if_changed(source, target)
        elif target.exists():
            try:
                target.unlink()
            except OSError:
                pass
