"""Foldrive UI 后台定时任务入口（python -m foldrive_ui.tick）。

在调用 foldrive 原生 tick 之前先安装代理支持，避免计划任务直连 Google API 卡住。
"""

from __future__ import annotations

from argparse import Namespace


def main() -> int:
    from . import network

    network.install_proxy_support()
    from foldrive.commands import tick

    tick.run(Namespace())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
