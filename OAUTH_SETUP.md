# Google OAuth 凭据配置与恢复指南

本文记录为 DriveGit（基于 [foldrive](https://github.com/udbhav07/foldrive)）申请 Google Drive OAuth 凭据的标准流程，方便随时重建。

> 本文只包含操作步骤，不包含任何真实账号、Client ID、Client Secret 或 Token。

## 1. 凭据文件位置

全部保存在项目根目录的 `credentials/` 下（该目录已被 `.gitignore` 排除，切勿提交到公开仓库）：

```text
credentials/
├── ui_accounts.json     # 界面账号记录（邮箱、label、client_id、client_secret、note）
├── client_secret.json   # foldrive 原生使用的 Desktop OAuth 客户端 JSON
└── token.json           # OAuth 授权后生成，包含 access_token / refresh_token
```

程序启动时会自动执行 `src/foldrive_ui/storage.py` 的 `bootstrap()`：

- 读取/写入均以项目内的 `credentials/` 为准；
- 如果 `%APPDATA%\foldrive\` 下缺少这三个文件，会从项目 `credentials/` 自动复制过去；
- 如果项目 `credentials/` 下缺少文件、而 `%APPDATA%\foldrive\` 中已有旧文件，会自动迁移回项目目录；
- 两边都存在时按修改时间取较新的版本，并保持同步；
- 每次后端调用结束还会把项目凭据镜像回 `%APPDATA%\foldrive\`，确保 `foldrive tick` 计划任务等原生 CLI 也能正常读取 token。

## 2. 从零申请 OAuth 凭据的步骤

1. 登录 <https://console.cloud.google.com/>。
2. 新建或选择项目，打开 **APIs & Services → Library**，搜索 **Google Drive API**，点击 **Enable**。
3. 打开 **Google Auth Platform**（旧版叫 OAuth consent screen），点击 **Get started**：
   - App name：`DriveGit`
   - User support email：填写你的邮箱
   - Audience：选择 **External**
   - Contact Information：填写你的邮箱
   - 勾选同意 Google API Services User Data Policy，点击 **Create**。
4. 打开 **Google Auth Platform → Data Access**，点击 **Add or remove scopes**：
   - 在 **Manually paste scopes** 中填入 `https://www.googleapis.com/auth/drive`
   - 点击 **Add to table** → **Update** → **Save**。
5. 打开 **Audience**，在 **Test users** 中添加你的 Google 账号并保存。
6. 打开 **Clients**，点击 **Create client**：
   - Application type：**Desktop app**
   - Name：`DriveGit Desktop`
   - 点击 **Create**，记录或下载生成的 Client ID / Client Secret（关闭弹窗后 secret 不再可见）。
7. 将凭据写入项目 `credentials/` 目录：
   - `client_secret.json`：将 Google 下载的 `client_secret_*.json` 内容保存为此文件（保留 `installed` 结构）。
   - `ui_accounts.json`：写入账号记录，格式如下（`client_secret` 等字段填真实值）：

     ```json
     {
       "active_id": "your-account-id",
       "accounts": [
         {
           "id": "your-account-id",
           "label": "your-account@gmail.com",
           "email": "your-account@gmail.com",
           "client_id": "xxxx.apps.googleusercontent.com",
           "client_secret": "GOCSPX-xxxx",
           "note": "Google Cloud 项目 / Desktop app 客户端 DriveGit Desktop",
           "updated_at": "2026-01-01T00:00:00+00:00"
         }
       ]
     }
     ```
8. 启动程序并完成 OAuth 登录以生成 `token.json`：

   ```powershell
   uv run foldrive-ui
   ```

   打开界面后，在「谷歌账号与密钥」区域点击 **授权登录**（或对已激活账号执行 OAuth 登录），浏览器选择对应账号并同意授权。成功后 token 会保存到 `credentials/token.json`。

   也可以在代码中直接调用 foldrive 的登录流程：需在 `foldrive_ui` 环境内先执行 `storage.bootstrap()`，再调用 `foldrive.auth.login()`。最稳妥的方式仍是使用界面按钮。

9. 验证：

   ```powershell
   uv run foldrive-ui --check
   uv run --extra dev pytest
   ```

   自检输出应显示项目凭据目录和已记录账号数；账号状态应满足 `client_secret_exists=true`、`token_exists=true`、`token_valid=true`、`has_refresh_token=true`。

## 3. 下次需要重新申请时的快速步骤

1. 打开 Google Cloud Console，进入原项目。
2. 确认 **Google Drive API** 处于 Enabled 状态。
3. 进入 **Google Auth Platform**：若尚未配置，按第 2 节第 3–5 步配置 Branding / Audience / Data Access。
4. 进入 **Clients** → **Create client** → **Desktop app**，命名为 `DriveGit Desktop`，复制 Client ID 与 Client Secret。
5. 用新的 Client ID / Client Secret 更新 `credentials/client_secret.json` 与 `credentials/ui_accounts.json`；也可以直接在界面中粘贴保存。
6. 启动项目并在界面点击授权登录，重新生成 `credentials/token.json`。
7. 运行 `uv run foldrive-ui --check` 确认账号和 token 有效。

## 4. 注意事项

- 同意屏幕处于 **Testing** 模式时：refresh token 通常约 7 天后过期。如果长期后台同步，过期后需要重新点击授权登录；若要彻底避免，需要在 Branding 页填写应用主页/隐私政策等链接并发布应用，同时通过 Google 的验证流程。
- 若 Google Drive API 请求超时，请检查系统代理与环境变量（如 `HTTP_PROXY` / `HTTPS_PROXY`），或在网络可直连 Google 时重试。
- `credentials/` 内含敏感凭据，**不要上传到公开仓库或分享给他人**。
- 本项目通过 `storage.py` 将运行期路径指向项目内 `credentials/`，同时自动镜像回 `%APPDATA%\foldrive\`；如果手动修改了 `credentials/` 中的 JSON，重新启动项目即可生效。
