# DriveGit — 把 Google Drive 用出 Git 的手感

> 基于开源内核 [udbhav07/foldrive](https://github.com/udbhav07/foldrive)（Git 风格的 Google Drive 双向同步引擎）打造的 `pywebview` 桌面可视化客户端。
>
> **底层同步能力来自 [foldrive](https://github.com/udbhav07/foldrive)，本项目只负责把命令行变成人人可用的桌面工作台。**

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![pywebview](https://img.shields.io/badge/pywebview-5.3%2B-4B8BBE)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-0078D6)
![License](https://img.shields.io/badge/License-MIT-green)

`foldrive` 把 Google Drive 同步做成了 `git status / push / pull` 的体验，但全程要在终端里敲命令、手改 `.googledrive.json`。**DriveGit** 给它装上了一整套可视化驾驶舱：多账号、OAuth 凭据管理、目录配对、差异预览、冲突策略、云端浏览、定时同步，全部点点鼠标就能完成。

---

## 为什么是 DriveGit？

| 痛点 | DriveGit 的解法 |
| --- | --- |
| `foldrive init` 要手动填 Google Drive 文件夹 ID | 原生目录选择器 + 云端同名目录自动匹配 / 创建 |
| OAuth 凭据、多账号换着用很麻烦 | 多组谷歌账号集中管理，导入 `client_secret_*.json` 一键校验并激活 |
| 同步前心里没底，不知道会删什么 | 只读差异预览：待上传 / 待下载 / 待删除 / 冲突项一目了然 |
| 冲突处理只有命令行参数 | 可视化冲突策略：保留双端副本 / 本地优先 / 云端优先 / 跳过 |
| 怕误删、怕 Google Docs 被转成怪格式 | 双端删除保护（`trash` / `never_delete`）、大规模删除阈值、Docs/Sheets/Slides 同步模式 |
| 定时同步要自己配 cron / 计划任务 | 一键开关每 5 分钟后台自动同步，历史记录与日志内嵌查看 |
| 国内网络访问 Google 卡死 | 自动识别系统代理与环境变量，HTTP/SOCKS5 全支持 |

## 核心功能

- **账号与 OAuth 密钥管理** — 保存、编辑、切换、删除多组谷歌账号；支持粘贴或导入 `client_secret_*.json`，自动校验 Desktop app 类型并同步到 foldrive 凭据目录；一键 `login` / `logout` / `whoami`（含云盘配额）。
- **同步目录可视化配对** — 绑定任意本地文件夹与 Google Drive 目录，支持选择同名云端目录或自动创建；可视化编辑 `.googledrive.json`。
- **Git 式差异预览与双向同步** — 扫描并展示待上传、待下载、删除与冲突项，支持文件名筛选；执行 `status` / `sync` / `push` / `pull`，可设冲突策略与 `--allow-mass-delete`。
- **云端浏览与单文件恢复** — 按名称查询云端目录内容，或把单个文件从云端恢复到本地。
- **历史记录与后台自动同步** — 一键注册 Windows 任务计划 / cron 定时任务，手动触发 Tick，查看 `history.jsonl` 与 `foldrive.log`。
- **代理感知** — 自动读取 `HTTPS_PROXY` / `HTTP_PROXY` / `ALL_PROXY` 及 Windows 系统代理，`httplib2` 通过 `pysocks` 建立隧道。

## 快速开始（Windows，uv 一键安装）

1. 安装 [Git](https://git-scm.com/)（用于拉取 foldrive 源码）与 [uv](https://docs.astral.sh/uv/)（脚本会自动装）。
2. 克隆仓库后双击 **`setup_and_run.bat`**：
   - 自动创建独立 `.venv`，从 GitHub 拉取 `foldrive`，安装 `pywebview` 与 `pysocks`；
   - 自动启动 DriveGit 桌面窗口。
3. 之后日常使用直接双击 **`run.bat`** 秒开。

> 国内网络下载 PyPI 较慢时，打开 `uv.toml` 取消清华镜像注释即可。

### 命令行 / 跨平台

```bash
# 启动桌面窗口
uv run foldrive-ui

# 仅用本地浏览器打开界面（不依赖 pywebview 窗口）
uv run foldrive-ui --browser

# 环境与接口自检
uv run foldrive-ui --check

# 运行测试
uv run --extra dev pytest
```

## 首次使用：准备 Google OAuth 凭据

1. 打开 [Google Cloud Console](https://console.cloud.google.com/)，新建项目并启用 **Google Drive API**。
2. 配置 OAuth 同意屏幕（External + 测试用户），授权范围 `https://www.googleapis.com/auth/drive`。
3. 在 **Clients** 中创建 **Desktop app** 客户端，下载 `client_secret_*.json`。
4. 启动 DriveGit，在「谷歌账号与密钥」中导入该 JSON 或粘贴 Client ID / Secret，点击 **授权登录**。

> **凭据安全**：`ui_accounts.json`、`client_secret.json`、`token.json` 默认保存在项目根目录 `credentials/` 下，已被 `.gitignore` 排除。**请勿将 `credentials/` 上传到任何公开仓库**。详细申请与恢复步骤见 [OAUTH_SETUP.md](OAUTH_SETUP.md)（仅含流程说明，不含任何真实密钥）。

## 项目结构

```text
.
├── src/foldrive_ui/
│   ├── app.py          # pywebview 桌面窗口 / 本地 HTTP 桥接
│   ├── backend.py      # 暴露给前端的 API 层
│   ├── accounts.py     # 多账号与 OAuth 凭据管理
│   ├── storage.py      # 项目 credentials/ 与 %APPDATA%/foldrive 双向同步
│   ├── network.py      # 代理探测与 Drive 服务构造
│   ├── tick.py         # 后台定时 Tick 与任务计划 / cron
│   └── web/            # 原生 HTML / CSS / JS 界面
├── tests/              # pytest 自动化测试
├── credentials/        # 本地敏感凭据（已忽略，不随仓库发布）
├── setup_and_run.bat   # Windows 一键安装并启动
└── run.bat             # Windows 日常启动
```

## 致谢与上游

- **[udbhav07/foldrive](https://github.com/udbhav07/foldrive)** — 本项目全部同步逻辑、状态机与 Google Drive 交互均来自该开源项目，DriveGit 仅为它提供了桌面 GUI 与易用性封装。欢迎给上游点 Star 支持原作者。
- 界面基于 [pywebview](https://pywebview.flowrl.com/)，环境由 [uv](https://docs.astral.sh/uv/) 管理。

## 免责声明

本项目为非官方社区 GUI，与 Google 及 foldrive 作者无隶属关系。使用 Google Drive API 产生的一切配额与账号行为请遵守 Google 服务条款；因同步删除造成的损失请自行做好备份。
