/* Foldrive UI 前端控制器：GitHub Desktop 风格联动工作台，兼容 pywebview.api 与本地 HTTP /api/* */

const STORAGE_KEYS = {
  selectedFolder: "foldrive_selected_folder",
  theme: "foldrive_theme",
  conflictStrategy: "foldrive_conflict_strategy",
};

const state = {
  overview: null,
  accounts: [],
  activeAccountId: null,
  folders: [],
  selectedFolderPath: localStorage.getItem(STORAGE_KEYS.selectedFolder) || "",
  // folderPath -> { state: "idle" | "loading" | "ready" | "error", data?: object, error?: string }
  folderStatuses: new Map(),
  syncingFolders: new Set(),
  lastSyncResults: new Map(),
  diffFilter: "all",
  refreshingAll: false,
  syncingAll: false,
  lastFullRefreshAt: null,
  revealedSecrets: new Set(),
  lastAutoDriveName: "",
};

const $ = (id) => document.getElementById(id);

async function apiCall(method, ...args) {
  if (window.pywebview && window.pywebview.api && typeof window.pywebview.api[method] === "function") {
    return await window.pywebview.api[method](...args);
  }
  const resp = await fetch(`/api/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ args }),
  });
  return await resp.json();
}

function toast(message, type = "info") {
  const container = $("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${type === "ok" ? "toast-ok" : type === "err" ? "toast-err" : ""}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatTime(iso) {
  if (!iso) return "从未";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("zh-CN", { hour12: false });
}

function formatRelativeTime(iso) {
  if (!iso) return "从未同步";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const diffSec = Math.floor((Date.now() - d.getTime()) / 1000);
  if (diffSec < 60) return "刚刚";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`;
  return d.toLocaleDateString("zh-CN");
}

function formatClock(iso) {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString("zh-CN", { hour12: false });
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (!n) return "-";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let idx = 0;
  let val = n;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

function maskSecret(secret) {
  if (!secret) return "";
  if (secret.length <= 8) return "••••••••";
  return `${secret.slice(0, 4)}••••••••${secret.slice(-4)}`;
}

function splitRelpath(relpath) {
  const clean = String(relpath || "");
  const idx = clean.lastIndexOf("/");
  if (idx === -1) return { dir: "", name: clean };
  return { dir: clean.slice(0, idx + 1), name: clean.slice(idx + 1) };
}

function getStatusCounts(data) {
  if (!data) {
    return { incoming: 0, outgoing: 0, conflict: 0, meta: 0, total: 0, visibleTotal: 0 };
  }
  const incoming =
    typeof data.incoming_count === "number"
      ? data.incoming_count
      : (data.actions || []).filter((a) => a.direction === "download").length;
  const outgoing =
    typeof data.outgoing_count === "number"
      ? data.outgoing_count
      : (data.actions || []).filter((a) => a.direction === "upload").length;
  const conflict =
    typeof data.conflict_count === "number"
      ? data.conflict_count
      : (data.actions || []).filter((a) => a.direction === "conflict").length;
  const meta =
    typeof data.meta_count === "number"
      ? data.meta_count
      : (data.actions || []).filter((a) => a.direction === "meta").length;
  const total = typeof data.total_pending === "number" ? data.total_pending : (data.actions || []).length;
  const visibleTotal = incoming + outgoing + conflict;
  return { incoming, outgoing, conflict, meta, total, visibleTotal };
}

function getActionShortLabel(action) {
  const map = {
    download_new: "↓ 云端新增",
    download_changed: "↓ 云端修改",
    recycle_local: "↓ 云端删除",
    download_new_doc: "↓ 云端新文档",
    download_changed_doc: "↓ 云端文档更新",
    download_changed_doc_keep_local: "↓ 文档更新(留副本)",
    upload_new: "↑ 本地新增",
    upload_changed: "↑ 本地修改",
    trash_remote: "↑ 本地删除",
    upload_changed_doc: "↑ 回写云端文档",
    upload_changed_doc_keep_drive: "↑ 回写文档(留副本)",
    conflict: "⚠ 双端冲突",
    conflict_doc: "⚠ 文档冲突",
    link: "≡ 建立关联",
    forget: "× 清除记录",
  };
  return map[action.kind] || action.label || action.kind;
}

function summarizeSyncResult(mode, data) {
  const parts = [];
  const pull = data.pull_summary;
  const push = data.push_summary;
  if (pull) {
    if (pull.downloaded) parts.push(`下载新文件 ${pull.downloaded}`);
    if (pull.updated) parts.push(`更新本地 ${pull.updated}`);
    if (pull.recycled) parts.push(`移入本地回收站 ${pull.recycled}`);
    if (pull.failed) parts.push(`拉取失败 ${pull.failed}`);
  }
  if (push) {
    if (push.uploaded) parts.push(`上传新文件 ${push.uploaded}`);
    if (push.updated) parts.push(`更新云端 ${push.updated}`);
    if (push.trashed) parts.push(`移入云端回收站 ${push.trashed}`);
    if (push.failed) parts.push(`上传失败 ${push.failed}`);
  }
  if (data.conflict_count) parts.push(`处理冲突 ${data.conflict_count}`);
  const modeName = mode === "pull" ? "拉取" : mode === "push" ? "上传" : "双向更新";
  if (!parts.length) return `✓ ${modeName}完成：未发现需要传输的文件变更`;
  return `✓ ${modeName}完成：${parts.join(" · ")}`;
}

/* ---------------- 导航切换（跨页联动当前选中目录） ---------------- */
function switchTab(tabName, targetFolderPath = null) {
  if (targetFolderPath) {
    state.selectedFolderPath = targetFolderPath;
    localStorage.setItem(STORAGE_KEYS.selectedFolder, targetFolderPath);
  }

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });

  // 自动联动当前选中的文件夹到次级分页
  if (state.selectedFolderPath) {
    ["cfgFolderSelect", "restoreFolderSelect", "historyFolderSelect"].forEach((id) => {
      const sel = $(id);
      if (sel && Array.from(sel.options).some((o) => o.value === state.selectedFolderPath)) {
        sel.value = state.selectedFolderPath;
      }
    });
  }

  if (tabName === "workspace") {
    renderWorkspace();
  } else if (tabName === "accounts") {
    loadAccounts();
  } else if (tabName === "config") {
    loadSelectedConfig();
  } else if (tabName === "cloud") {
    if (targetFolderPath && state.overview?.auth?.token_valid) {
      loadRemoteFilesForRestore();
    }
  } else if (tabName === "logs") {
    loadAutostartStatus();
    loadSelectedHistory();
    loadAppLog();
  }
}

/* ---------------- 总览与工作台核心状态 ---------------- */
async function loadOverview() {
  const res = await apiCall("get_overview");
  if (!res.ok) {
    toast(res.error || "加载总览失败", "err");
    return false;
  }
  const d = res.data;
  state.overview = d;
  state.folders = d.folders || [];

  $("brandVersion").textContent = `foldrive ${d.foldrive_version}`;

  const auth = d.auth || {};
  const dot = $("sidebarAuthDot");
  dot.className = "dot " + (auth.token_valid ? "dot-ok" : auth.client_secret_exists ? "dot-warn" : "dot-err");
  $("sidebarAuthText").textContent = auth.token_valid
    ? "Google 已授权"
    : auth.client_secret_exists
      ? "密钥就绪，待登录"
      : "未配置谷歌密钥";

  const autoDot = $("sidebarAutostartDot");
  autoDot.className = "dot " + (d.autostart_enabled ? "dot-ok" : "dot-muted");
  $("sidebarAutostartText").textContent = d.autostart_enabled ? "后台同步：已开启" : "后台同步：未开启";

  // 顶部未授权提醒条
  const alertBar = $("workspaceAuthAlert");
  if (auth.token_valid) {
    alertBar.classList.add("hidden");
  } else {
    alertBar.classList.remove("hidden");
    $("workspaceAuthAlertTitle").textContent = auth.client_secret_exists
      ? "OAuth 密钥已就绪，请先完成 Google 登录"
      : "尚未配置 Google OAuth 密钥";
    $("workspaceAuthAlertSub").textContent = auth.client_secret_exists
      ? "前往「谷歌账号与密钥」点击 OAuth 浏览器登录后即可刷新云端差异。"
      : "前往「谷歌账号与密钥」填写或导入 client_secret.json 并登录。";
  }

  // 清理已不存在的文件夹状态缓存
  const validPaths = new Set(state.folders.map((f) => f.path));
  for (const key of Array.from(state.folderStatuses.keys())) {
    if (!validPaths.has(key)) state.folderStatuses.delete(key);
  }

  // 确保选中目录有效
  if (!state.selectedFolderPath || !validPaths.has(state.selectedFolderPath)) {
    state.selectedFolderPath = state.folders.length ? state.folders[0].path : "";
    if (state.selectedFolderPath) {
      localStorage.setItem(STORAGE_KEYS.selectedFolder, state.selectedFolderPath);
    } else {
      localStorage.removeItem(STORAGE_KEYS.selectedFolder);
    }
  }

  populateFolderSelects();
  renderWorkspace();
  return true;
}

function populateFolderSelects() {
  const ids = ["cfgFolderSelect", "restoreFolderSelect", "historyFolderSelect"];
  ids.forEach((id) => {
    const sel = $(id);
    if (!sel) return;
    const prev = sel.value || state.selectedFolderPath;
    if (!state.folders.length) {
      sel.innerHTML = '<option value="">（尚未绑定同步文件夹）</option>';
      return;
    }
    sel.innerHTML = state.folders
      .map((f) => `<option value="${escapeHtml(f.path)}">${escapeHtml(f.name)}  (${escapeHtml(f.path)})</option>`)
      .join("");
    if (prev && state.folders.some((f) => f.path === prev)) {
      sel.value = prev;
    } else if (state.selectedFolderPath) {
      sel.value = state.selectedFolderPath;
    }
  });
}

function selectFolder(folderPath) {
  if (!folderPath) return;
  state.selectedFolderPath = folderPath;
  state.diffFilter = "all";
  localStorage.setItem(STORAGE_KEYS.selectedFolder, folderPath);
  $("syncFilterInput").value = "";
  $("syncResultPre").classList.add("hidden");
  $("btnToggleSyncRaw").textContent = "查看详情";
  renderWorkspace();

  // 如果该目录还没检测过且已登录，点击即自动检测一次差异（真正联动，免二次点击）
  const entry = state.folderStatuses.get(folderPath);
  if ((!entry || entry.state === "idle") && state.overview?.auth?.token_valid && !state.refreshingAll) {
    refreshSingleFolder(folderPath, { silent: true });
  }
}

/* ---------------- 渲染主工作台（顶部汇总 + 左栏列表 + 右栏详情） ---------------- */
function renderWorkspace() {
  renderTopbarSummary();
  renderFolderCards();
  renderDetailPane();
}

function renderTopbarSummary() {
  const totalFolders = state.folders.length;
  $("foldersCountNote").textContent = String(totalFolders);

  let totalPendingChanges = 0;
  let totalIncoming = 0;
  let totalOutgoing = 0;
  let totalConflict = 0;
  let foldersWithPending = 0;
  let checkedFolders = 0;

  state.folders.forEach((f) => {
    const st = state.folderStatuses.get(f.path);
    if (st && st.state === "ready" && st.data) {
      checkedFolders += 1;
      const c = getStatusCounts(st.data);
      if (c.total > 0) {
        foldersWithPending += 1;
        totalPendingChanges += c.visibleTotal || c.total;
        totalIncoming += c.incoming;
        totalOutgoing += c.outgoing;
        totalConflict += c.conflict;
      }
    }
  });

  // 左侧导航徽章
  const navBadge = $("navPendingBadge");
  if (totalPendingChanges > 0) {
    navBadge.textContent = String(totalPendingChanges);
    navBadge.classList.remove("hidden");
  } else {
    navBadge.classList.add("hidden");
  }

  // 顶部描述文字
  const metaParts = [`已绑定 ${totalFolders} 个目录`];
  if (state.refreshingAll) {
    metaParts.push("正在向 Google Drive 扫描全部目录差异...");
  } else if (totalFolders === 0) {
    metaParts.push("点击右侧「绑定文件夹」把本地目录同步至云盘");
  } else if (checkedFolders === 0) {
    metaParts.push("点击「全部刷新」检测云端与本地差异");
  } else if (foldersWithPending === 0) {
    metaParts.push("全部目录已与云端保持一致");
  } else {
    const diffSummary = [];
    if (totalIncoming) diffSummary.push(`↓ ${totalIncoming} 项云端更新`);
    if (totalOutgoing) diffSummary.push(`↑ ${totalOutgoing} 项本地变更`);
    if (totalConflict) diffSummary.push(`⚠ ${totalConflict} 项冲突`);
    metaParts.push(`${foldersWithPending} 个目录有差异（${diffSummary.join(" / ") || `${totalPendingChanges} 项`}）`);
  }
  if (state.lastFullRefreshAt) {
    metaParts.push(`上次刷新 ${formatClock(state.lastFullRefreshAt)}`);
  }
  $("workspaceMeta").textContent = metaParts.join(" · ");

  // 全部刷新按钮状态
  const btnRefresh = $("btnRefreshAll");
  const iconRefresh = $("refreshAllIcon");
  const labelRefresh = $("refreshAllLabel");
  btnRefresh.disabled = state.refreshingAll || state.syncingAll || totalFolders === 0;
  iconRefresh.classList.toggle("spinning", state.refreshingAll);
  labelRefresh.textContent = state.refreshingAll ? "刷新中..." : "全部刷新";

  // 全部更新按钮状态
  const btnSyncAll = $("btnSyncAll");
  const labelSyncAll = $("syncAllLabel");
  btnSyncAll.disabled = state.syncingAll || state.refreshingAll || foldersWithPending === 0;
  if (state.syncingAll) {
    labelSyncAll.textContent = "正在更新...";
  } else if (foldersWithPending > 0) {
    labelSyncAll.textContent = `全部更新 (${totalPendingChanges})`;
  } else {
    labelSyncAll.textContent = "全部更新";
  }
}

function renderFolderCards() {
  const container = $("folderCardsList");
  if (!state.folders.length) {
    container.innerHTML = `
      <div class="empty-state">
        <div style="margin-bottom:8px;">尚未绑定任何同步目录</div>
        <button class="btn btn-primary btn-sm" onclick="openBindModal()">＋ 绑定第一个文件夹</button>
      </div>
    `;
    return;
  }

  const keyword = ($("folderSearchInput").value || "").trim().toLowerCase();
  const list = keyword
    ? state.folders.filter(
        (f) =>
          f.name.toLowerCase().includes(keyword) ||
          (f.drive_folder_name || "").toLowerCase().includes(keyword) ||
          f.path.toLowerCase().includes(keyword)
      )
    : state.folders;

  if (!list.length) {
    container.innerHTML = '<div class="empty-state">没有匹配的目录</div>';
    return;
  }

  container.innerHTML = list
    .map((f) => {
      const isSelected = f.path === state.selectedFolderPath;
      const st = state.folderStatuses.get(f.path);
      const isSyncing = state.syncingFolders.has(f.path);
      const encodedPath = encodeURIComponent(f.path);
      const lastSync = f.last_pull_ok || f.last_push_ok;
      const latestSyncTime =
        f.last_pull_ok && f.last_push_ok
          ? f.last_pull_ok > f.last_push_ok
            ? f.last_pull_ok
            : f.last_push_ok
          : lastSync;

      let statusChipsHtml = "";
      let quickActionHtml = "";

      if (f.error) {
        statusChipsHtml = `<span class="chip chip-conflict" title="${escapeHtml(f.error)}">配置异常</span>`;
      } else if (isSyncing) {
        statusChipsHtml = `<span class="chip chip-upload"><span class="spinning">⟳</span> 正在更新...</span>`;
      } else if (!st || st.state === "idle") {
        statusChipsHtml = `<span class="chip chip-muted">未检测差异</span>`;
        quickActionHtml = `<button class="btn-icon-only" title="检测差异" onclick="event.stopPropagation(); refreshSingleFolder(decodeURIComponent('${encodedPath}'))">⟳</button>`;
      } else if (st.state === "loading") {
        statusChipsHtml = `<span class="chip chip-muted"><span class="spinning">⟳</span> 检测云端差异...</span>`;
      } else if (st.state === "error") {
        statusChipsHtml = `<span class="chip chip-conflict" title="${escapeHtml(st.error || "检测失败")}">检测失败</span>`;
        quickActionHtml = `<button class="btn-icon-only" title="重试刷新" onclick="event.stopPropagation(); refreshSingleFolder(decodeURIComponent('${encodedPath}'))">⟳</button>`;
      } else {
        const c = getStatusCounts(st.data);
        if (c.total === 0) {
          statusChipsHtml = `<span class="chip chip-synced">✓ 已同步</span>`;
          quickActionHtml = `<button class="btn-icon-only" title="重新检测差异" onclick="event.stopPropagation(); refreshSingleFolder(decodeURIComponent('${encodedPath}'))">⟳</button>`;
        } else {
          const chips = [];
          if (c.incoming > 0) chips.push(`<span class="chip chip-download" title="云端有 ${c.incoming} 项更新待同步到本地">↓ ${c.incoming} 云端</span>`);
          if (c.outgoing > 0) chips.push(`<span class="chip chip-upload" title="本地有 ${c.outgoing} 项变更待上传到云盘">↑ ${c.outgoing} 本地</span>`);
          if (c.conflict > 0) chips.push(`<span class="chip chip-conflict" title="${c.conflict} 项双端冲突">⚠ ${c.conflict} 冲突</span>`);
          if (!chips.length && c.meta > 0) chips.push(`<span class="chip chip-muted">≡ ${c.meta} 待关联</span>`);
          statusChipsHtml = chips.join("");

          let btnCls = "btn-primary";
          let btnLabel = `⇅ 更新 (${c.visibleTotal || c.total})`;
          if (c.incoming > 0 && c.outgoing === 0 && c.conflict === 0) {
            btnCls = "btn-success";
            btnLabel = `↓ 拉取 (${c.incoming})`;
          } else if (c.outgoing > 0 && c.incoming === 0 && c.conflict === 0) {
            btnCls = "btn-primary";
            btnLabel = `↑ 上传 (${c.outgoing})`;
          }
          quickActionHtml = `<button class="btn ${btnCls} btn-inline-sync" onclick="event.stopPropagation(); quickUpdateFromCard(decodeURIComponent('${encodedPath}'))">${btnLabel}</button>`;
        }
      }

      const driveDiffHint =
        f.drive_folder_name && f.drive_folder_name !== f.name
          ? `<span class="muted" style="font-size:11px;">☁ ${escapeHtml(f.drive_folder_name)}</span>`
          : "";

      return `
        <div class="folder-card ${isSelected ? "active" : ""}" onclick="selectFolder(decodeURIComponent('${encodedPath}'))">
          <div class="folder-card-top">
            <div style="min-width:0; flex:1;">
              <div class="folder-card-name">${escapeHtml(f.name)}</div>
              ${driveDiffHint}
              <div class="folder-card-path" title="${escapeHtml(f.path)}">${escapeHtml(f.path)}</div>
            </div>
          </div>
          <div class="folder-card-status">
            <div class="diff-chips">${statusChipsHtml}</div>
            <div>${quickActionHtml}</div>
          </div>
          <div class="folder-card-footer">
            <span>已追踪 ${f.tracked_files} 文件</span>
            <span>上次同步：${escapeHtml(formatRelativeTime(latestSyncTime))}</span>
          </div>
        </div>
      `;
    })
    .join("");
}

function renderDetailPane() {
  const folder = state.folders.find((f) => f.path === state.selectedFolderPath);
  if (!folder) {
    $("detailEmptyState").classList.remove("hidden");
    $("detailContent").classList.add("hidden");
    return;
  }

  $("detailEmptyState").classList.add("hidden");
  $("detailContent").classList.remove("hidden");

  const st = state.folderStatuses.get(folder.path);
  const isSyncing = state.syncingFolders.has(folder.path);
  const isLoading = st?.state === "loading";
  const data = st?.state === "ready" ? st.data : null;
  const counts = getStatusCounts(data);

  $("detailFolderName").textContent = folder.name;
  $("detailDriveChip").textContent = `☁ ${folder.drive_folder_name || folder.name}`;
  $("detailLocalPath").textContent = folder.path;

  // 状态胶囊（相差多少项变更）
  const pill = $("detailStatusPill");
  pill.className = "version-pill";
  if (folder.error) {
    pill.textContent = "配置异常";
    pill.classList.add("pill-conflict");
  } else if (isSyncing) {
    pill.textContent = "正在更新...";
    pill.classList.add("pill-pending");
  } else if (isLoading) {
    pill.textContent = "检测云端差异中...";
  } else if (st?.state === "error") {
    pill.textContent = "检测失败";
    pill.classList.add("pill-conflict");
  } else if (!data) {
    pill.textContent = "尚未检测";
  } else if (counts.total === 0) {
    pill.textContent = "✓ 已是最新";
    pill.classList.add("pill-synced");
  } else if (counts.conflict > 0) {
    pill.textContent = `相差 ${counts.visibleTotal || counts.total} 项变更（含 ${counts.conflict} 冲突）`;
    pill.classList.add("pill-conflict");
  } else if (counts.incoming > 0 && counts.outgoing === 0) {
    pill.textContent = `云端有 ${counts.incoming} 项新变化`;
    pill.classList.add("pill-download");
  } else if (counts.outgoing > 0 && counts.incoming === 0) {
    pill.textContent = `本地有 ${counts.outgoing} 项待上传`;
    pill.classList.add("pill-pending");
  } else {
    pill.textContent = `相差 ${counts.visibleTotal || counts.total} 项变更（↓${counts.incoming} ↑${counts.outgoing}）`;
    pill.classList.add("pill-pending");
  }

  // 主更新按钮（GitHub Desktop 动态主操作按钮）
  const btnPrimary = $("btnDetailPrimarySync");
  const btnRefresh = $("btnDetailRefresh");
  const btnPull = $("btnDetailPull");
  const btnPush = $("btnDetailPush");

  btnRefresh.disabled = isLoading || isSyncing;
  btnRefresh.textContent = isLoading ? "检测中..." : "⟳ 刷新差异";
  btnPull.disabled = isSyncing || isLoading || Boolean(folder.error);
  btnPush.disabled = isSyncing || isLoading || Boolean(folder.error);

  btnPrimary.className = "btn btn-cta";
  if (isSyncing) {
    btnPrimary.classList.add("btn-primary");
    btnPrimary.disabled = true;
    btnPrimary.textContent = "正在更新...";
  } else if (isLoading) {
    btnPrimary.classList.add("btn-secondary");
    btnPrimary.disabled = true;
    btnPrimary.textContent = "扫描差异中...";
  } else if (!data) {
    btnPrimary.classList.add("btn-primary");
    btnPrimary.disabled = Boolean(folder.error);
    btnPrimary.textContent = "⇅ 立即同步";
  } else if (counts.total === 0) {
    btnPrimary.classList.add("btn-secondary");
    btnPrimary.disabled = true;
    btnPrimary.textContent = "✓ 已是最新";
  } else if (counts.incoming > 0 && counts.outgoing === 0 && counts.conflict === 0) {
    btnPrimary.classList.add("btn-success");
    btnPrimary.disabled = false;
    btnPrimary.textContent = `↓ 拉取云端更新 (${counts.incoming})`;
  } else if (counts.outgoing > 0 && counts.incoming === 0 && counts.conflict === 0) {
    btnPrimary.classList.add("btn-primary");
    btnPrimary.disabled = false;
    btnPrimary.textContent = `↑ 上传本地变更 (${counts.outgoing})`;
  } else {
    btnPrimary.classList.add("btn-primary");
    btnPrimary.disabled = false;
    btnPrimary.textContent = `⇅ 双向更新 (${counts.visibleTotal || counts.total})`;
  }

  // 最近一次同步结果反馈条
  const lastRes = state.lastSyncResults.get(folder.path);
  const resBanner = $("syncResultBanner");
  if (lastRes) {
    resBanner.classList.remove("hidden");
    $("syncResultSummary").textContent = summarizeSyncResult(lastRes.mode, lastRes.data);
    $("syncResultPre").textContent = JSON.stringify(lastRes.data, null, 2);
  } else {
    resBanner.classList.add("hidden");
    $("syncResultPre").classList.add("hidden");
  }

  // 警告与提示
  const warningsEl = $("syncWarnings");
  const massDeleteWrap = $("massDeleteCheckWrap");
  massDeleteWrap.classList.remove("warn-highlight");
  const warnItems = [];
  if (folder.error) {
    warnItems.push({ text: `配置读取失败：${folder.error}`, type: "warn" });
  }
  if (data) {
    if (data.is_first_sync && counts.total > 0) {
      warnItems.push({
        text: "首次同步模式：本次仅会合并上传或下载缺失文件，不会删除任意一端的已有文件。",
        type: "info",
      });
    }
    if (data.mass_delete_warning) {
      warnItems.push({ text: data.mass_delete_warning, type: "warn" });
      massDeleteWrap.classList.add("warn-highlight");
    }
    (data.notes || []).forEach((n) => warnItems.push({ text: n, type: "warn" }));
    if (data.skipped_google_native) {
      warnItems.push({
        text: `已自动跳过 ${data.skipped_google_native} 个无法导出的 Google Forms / Drawings / Sites 文件。`,
        type: "info",
      });
    }
  }
  warningsEl.innerHTML = warnItems
    .map((w) => `<div class="warning-item ${w.type === "info" ? "info" : ""}">${escapeHtml(w.text)}</div>`)
    .join("");

  // 筛选计数
  $("cntAll").textContent = String(counts.total);
  $("cntDownload").textContent = String(counts.incoming);
  $("cntUpload").textContent = String(counts.outgoing);
  $("cntConflict").textContent = String(counts.conflict);
  document.querySelectorAll("#diffFilterTabs .filter-pill").forEach((pillBtn) => {
    pillBtn.classList.toggle("active", pillBtn.dataset.filter === state.diffFilter);
  });

  // 差异列表主体
  renderDiffTableBody(folder, st, data, counts);

  // 底部元信息
  const latestSync =
    folder.last_pull_ok && folder.last_push_ok
      ? folder.last_pull_ok > folder.last_push_ok
        ? folder.last_pull_ok
        : folder.last_push_ok
      : folder.last_pull_ok || folder.last_push_ok;
  $("detailFooterMeta").innerHTML = `
    <span>本地文件：<b>${data ? data.local_count : folder.tracked_files}</b></span>
    <span>云端文件：<b>${data ? data.remote_count : "-"}</b></span>
    <span>上次同步：<b>${escapeHtml(formatTime(latestSync))}</b></span>
    <span>最近检测：<b>${data ? escapeHtml(formatClock(data.checked_at)) : "-"}</b></span>
  `;
}

function renderDiffTableBody(folder, st, data, counts) {
  const cleanBox = $("diffCleanState");
  const tableEl = $("diffTable");
  const tbody = $("syncActionsBody");

  const setEmptyVisual = (icon, cls, title, sub) => {
    tableEl.classList.add("hidden");
    cleanBox.classList.remove("hidden");
    cleanBox.innerHTML = `
      <div class="clean-icon ${cls}">${icon}</div>
      <div class="clean-title">${escapeHtml(title)}</div>
      <div class="muted">${escapeHtml(sub)}</div>
    `;
  };

  if (folder.error) {
    setEmptyVisual("!", "error", "文件夹配置无效", folder.error);
    return;
  }
  if (st?.state === "loading") {
    setEmptyVisual('<span class="spinning">⟳</span>', "loading", "正在与 Google Drive 比对文件差异...", "请稍候，马上展示云端与本地的增删改明细");
    return;
  }
  if (st?.state === "error") {
    setEmptyVisual("!", "error", "无法获取云端差异", st.error || "请检查网络连接或谷歌授权状态后重试");
    return;
  }
  if (!data) {
    setEmptyVisual("⟳", "loading", "点击上方「刷新差异」查看当前变动", "将对比本地目录与 Google Drive 同名文件夹中的全部文件");
    return;
  }
  if (counts.total === 0) {
    setEmptyVisual(
      "✓",
      "",
      "本地与 Google Drive 完全一致",
      `当前本地 ${data.local_count} 个文件，云端 ${data.remote_count} 个文件。Gemini 在云盘修改后点击「刷新」即可一键拉取。`
    );
    return;
  }

  const keyword = ($("syncFilterInput").value || "").trim().toLowerCase();
  const filtered = (data.actions || []).filter((a) => {
    if (state.diffFilter !== "all" && a.direction !== state.diffFilter) return false;
    if (keyword) {
      return (
        a.relpath.toLowerCase().includes(keyword) ||
        (a.label || "").toLowerCase().includes(keyword) ||
        getActionShortLabel(a).toLowerCase().includes(keyword)
      );
    }
    return true;
  });

  if (!filtered.length) {
    setEmptyVisual("∅", "loading", "当前筛选条件下没有匹配文件", "切换上方分类标签或清空搜索词查看全部差异");
    return;
  }

  cleanBox.classList.add("hidden");
  tableEl.classList.remove("hidden");

  tbody.innerHTML = filtered
    .map((a) => {
      const badgeCls =
        a.direction === "conflict"
          ? "badge-danger"
          : a.direction === "download"
            ? a.kind === "recycle_local"
              ? "badge-warn"
              : "badge-success"
            : a.direction === "upload"
              ? a.kind === "trash_remote"
                ? "badge-warn"
                : "badge-primary"
              : "";
      const { dir, name } = splitRelpath(a.relpath);
      const detail = a.winner ? `${a.reason}（较新：${a.winner === "drive" ? "云端" : "本地"}）` : a.reason;
      return `
        <tr>
          <td><span class="badge ${badgeCls}">${escapeHtml(getActionShortLabel(a))}</span></td>
          <td class="mono"><span class="diff-file-dir">${escapeHtml(dir)}</span><span class="diff-file-name">${escapeHtml(name)}</span></td>
          <td class="muted">${escapeHtml(detail)}</td>
        </tr>
      `;
    })
    .join("");
}

/* ---------------- 刷新与同步动作（全自动联动） ---------------- */
async function refreshAllStatuses(opts = {}) {
  const { silent = false } = opts;
  if (state.refreshingAll) return;

  await loadOverview();
  if (!state.folders.length) {
    if (!silent) toast("尚未绑定任何同步文件夹");
    return;
  }
  if (!state.overview?.auth?.token_valid) {
    if (!silent) toast("请先前往「谷歌账号与密钥」完成 Google OAuth 登录", "err");
    return;
  }

  state.refreshingAll = true;
  state.folders.forEach((f) => {
    state.folderStatuses.set(f.path, { state: "loading" });
  });
  renderWorkspace();

  try {
    const res = await apiCall("refresh_all_statuses");
    if (!res.ok) {
      state.folders.forEach((f) => {
        state.folderStatuses.set(f.path, { state: "error", error: res.error });
      });
      if (!silent) toast(res.error || "刷新差异失败", "err");
      return;
    }

    const d = res.data;
    if (Array.isArray(d.folders)) {
      state.folders = d.folders;
    }
    state.lastFullRefreshAt = d.checked_at || new Date().toISOString();

    let totalIn = 0;
    let totalOut = 0;
    let totalConf = 0;
    let failedCount = 0;

    Object.entries(d.statuses || {}).forEach(([folderPath, item]) => {
      if (item && item.ok) {
        state.folderStatuses.set(folderPath, { state: "ready", data: item.data });
        const c = getStatusCounts(item.data);
        totalIn += c.incoming;
        totalOut += c.outgoing;
        totalConf += c.conflict;
      } else {
        failedCount += 1;
        state.folderStatuses.set(folderPath, { state: "error", error: item?.error || "检测失败" });
      }
    });

    if (!silent) {
      if (failedCount > 0 && failedCount === state.folders.length) {
        toast("全部目录检测失败，请检查代理或登录状态", "err");
      } else if (totalIn + totalOut + totalConf === 0) {
        toast(`全部 ${state.folders.length} 个目录刷新完成，均已是最新状态`, "ok");
      } else {
        const msg = [];
        if (totalIn) msg.push(`↓ ${totalIn} 项云端更新`);
        if (totalOut) msg.push(`↑ ${totalOut} 项本地变更`);
        if (totalConf) msg.push(`⚠ ${totalConf} 项冲突`);
        toast(`刷新完成：发现 ${msg.join("，")}`, "ok");
      }
    }
  } catch (err) {
    state.folders.forEach((f) => {
      state.folderStatuses.set(f.path, { state: "error", error: String(err) });
    });
    if (!silent) toast(`刷新失败：${err}`, "err");
  } finally {
    state.refreshingAll = false;
    populateFolderSelects();
    renderWorkspace();
  }
}

async function refreshSingleFolder(folderPath, opts = {}) {
  const { silent = false } = opts;
  if (!folderPath) return;
  if (!state.overview?.auth?.token_valid) {
    if (!silent) toast("请先完成 Google OAuth 登录", "err");
    return;
  }

  state.folderStatuses.set(folderPath, { state: "loading" });
  renderWorkspace();
  try {
    const res = await apiCall("get_folder_status", folderPath);
    if (!res.ok) {
      state.folderStatuses.set(folderPath, { state: "error", error: res.error });
      if (!silent) toast(res.error || "扫描差异失败", "err");
      return;
    }
    state.folderStatuses.set(folderPath, { state: "ready", data: res.data });
    if (!silent) {
      const c = getStatusCounts(res.data);
      toast(c.total ? `检测到 ${c.visibleTotal || c.total} 项变更` : "该目录与云端已完全一致", "ok");
    }
  } catch (err) {
    state.folderStatuses.set(folderPath, { state: "error", error: String(err) });
    if (!silent) toast(`检测失败：${err}`, "err");
  } finally {
    renderWorkspace();
  }
}

async function executeFolderSync(folderPath, mode = "sync", opts = {}) {
  const { silentToast = false } = opts;
  if (!folderPath) return false;
  if (state.syncingFolders.has(folderPath)) return false;

  const strategy = $("syncConflictStrategy").value || "keep_both";
  const allowMassDelete = $("syncAllowMassDelete").checked;

  state.syncingFolders.add(folderPath);
  renderWorkspace();

  try {
    const res = await apiCall("run_sync_action", folderPath, mode, strategy, allowMassDelete);
    if (!res.ok) {
      toast(res.error || "更新失败", "err");
      if (String(res.error || "").includes("mass") || String(res.error || "").includes("删除")) {
        $("massDeleteCheckWrap").classList.add("warn-highlight");
      }
      return false;
    }

    state.lastSyncResults.set(folderPath, {
      mode,
      data: res.data,
      at: new Date().toISOString(),
    });
    if (!silentToast) {
      toast(summarizeSyncResult(mode, res.data), "ok");
    }

    // 同步后立即联动刷新总览与该目录差异状态
    await loadOverview();
    await refreshSingleFolder(folderPath, { silent: true });
    return true;
  } catch (err) {
    toast(`更新失败：${err}`, "err");
    return false;
  } finally {
    state.syncingFolders.delete(folderPath);
    renderWorkspace();
  }
}

window.quickUpdateFromCard = async (folderPath) => {
  state.selectedFolderPath = folderPath;
  localStorage.setItem(STORAGE_KEYS.selectedFolder, folderPath);
  renderWorkspace();
  await executeFolderSync(folderPath, "sync");
};

async function syncAllPendingFolders() {
  if (state.syncingAll || state.refreshingAll) return;
  const targets = state.folders.filter((f) => {
    const st = state.folderStatuses.get(f.path);
    return st?.state === "ready" && getStatusCounts(st.data).total > 0;
  });
  if (!targets.length) {
    toast("当前没有待更新的目录");
    return;
  }

  state.syncingAll = true;
  renderWorkspace();
  let okCount = 0;
  let failCount = 0;

  try {
    for (const folder of targets) {
      const ok = await executeFolderSync(folder.path, "sync", { silentToast: true });
      if (ok) okCount += 1;
      else failCount += 1;
    }
    if (failCount === 0) {
      toast(`全部 ${okCount} 个目录已更新完成`, "ok");
    } else {
      toast(`批量更新完成：成功 ${okCount} 个，失败 ${failCount} 个`, "err");
    }
  } finally {
    state.syncingAll = false;
    renderWorkspace();
  }
}

async function unbindFolder(folderPath) {
  if (!folderPath) return;
  if (!confirm(`仅从 foldrive 列表解绑该目录（不会删除本地或云端任何文件）：\n${folderPath}\n确定继续吗？`)) return;
  const res = await apiCall("remove_folder_from_registry", folderPath);
  if (!res.ok) return toast(res.error, "err");
  state.folderStatuses.delete(folderPath);
  state.lastSyncResults.delete(folderPath);
  toast("已解绑该目录", "ok");
  await loadOverview();
}

/* ---------------- 快速绑定文件夹弹窗 ---------------- */
function openBindModal() {
  $("initLocalPath").value = "";
  $("initDriveName").value = "";
  $("initDriveId").value = "";
  $("initCreateMissing").checked = true;
  $("initPushAfterBind").checked = true;
  $("initMatchesBox").classList.add("hidden");
  $("initMatchesBox").innerHTML = "";
  $("bindAdvancedBox").open = false;
  state.lastAutoDriveName = "";
  updateBindButtonText();
  $("bindModal").classList.remove("hidden");
}

function closeBindModal() {
  $("bindModal").classList.add("hidden");
}

function updateBindButtonText() {
  const pushAfter = $("initPushAfterBind").checked;
  $("btnInitFolder").textContent = pushAfter ? "绑定并上传到云盘" : "立即绑定";
}

window.openBindModal = openBindModal;
window.selectFolder = selectFolder;
window.refreshSingleFolder = refreshSingleFolder;

window.selectInitDrive = (id, name) => {
  $("initDriveId").value = id;
  $("initDriveName").value = name;
  toast(`已选中云端文件夹：${name}`, "ok");
};

/* ---------------- 谷歌账号与密钥管理 ---------------- */
async function loadAccounts() {
  const res = await apiCall("list_accounts");
  if (!res.ok) {
    toast(res.error || "加载账号列表失败", "err");
    return;
  }
  const d = res.data;
  state.accounts = d.accounts || [];
  state.activeAccountId = d.active_id;

  $("accountsCountBadge").textContent = `${state.accounts.length} 条记录`;
  $("accountsPathNote").textContent = `账号记录文件：${d.store_path}\nfoldrive 生效凭据：${d.client_secret_path}`;

  renderAuthBanner(d.auth || {});
  renderAccountsList();
}

function renderAuthBanner(auth) {
  const title = $("authBannerTitle");
  const sub = $("authBannerSub");
  if (auth.token_valid) {
    title.textContent = "Google Drive OAuth 已授权就绪";
    sub.textContent = `当前 Client ID：${auth.client_id || "已配置"}  |  Token：${auth.token_path}`;
  } else if (auth.client_secret_exists) {
    title.textContent = "OAuth 密钥已保存，请点击“OAuth 浏览器登录”完成授权";
    sub.textContent = `凭据路径：${auth.client_secret_path}`;
  } else {
    title.textContent = "尚未配置 Google OAuth 密钥";
    sub.textContent = "请在下方填写谷歌账号、Client ID 和 Client Secret，或导入 client_secret_*.json 文件。";
  }
}

function renderAccountsList() {
  const container = $("accountsList");
  if (!state.accounts.length) {
    container.innerHTML = '<div class="empty-cell">暂无已保存的谷歌账号记录，请在左侧表单添加。</div>';
    return;
  }
  container.innerHTML = state.accounts
    .map((acc) => {
      const isActive = acc.id === state.activeAccountId;
      const revealed = state.revealedSecrets.has(acc.id);
      const shownSecret = revealed ? acc.client_secret : maskSecret(acc.client_secret);
      return `
        <div class="account-item ${isActive ? "active" : ""}">
          <div class="account-head">
            <div class="account-title">${escapeHtml(acc.label || "未命名配置")}</div>
            <div>
              ${isActive ? '<span class="badge badge-primary">当前生效</span>' : '<span class="badge">备用</span>'}
            </div>
          </div>
          <div class="account-meta">谷歌账号：<b>${escapeHtml(acc.email || "未填写邮箱")}</b></div>
          <div class="account-meta mono">Client ID：${escapeHtml(acc.client_id)}</div>
          <div class="account-meta mono">Client Secret：${escapeHtml(shownSecret)}</div>
          ${acc.note ? `<div class="account-meta">备注：${escapeHtml(acc.note)}</div>` : ""}
          <div class="account-meta">更新时间：${escapeHtml(formatTime(acc.updated_at))}</div>
          <div class="account-actions">
            <button class="btn btn-ghost btn-sm" onclick="toggleAccountSecret('${acc.id}')">${revealed ? "隐藏密钥" : "查看密钥"}</button>
            <button class="btn btn-secondary btn-sm" onclick="editAccount('${acc.id}')">编辑</button>
            ${!isActive ? `<button class="btn btn-primary btn-sm" onclick="activateAccount('${acc.id}', true)">切换并重新授权</button>` : ""}
            <button class="btn btn-danger-outline btn-sm" onclick="deleteAccount('${acc.id}')">删除</button>
          </div>
        </div>
      `;
    })
    .join("");
}

window.toggleAccountSecret = (id) => {
  if (state.revealedSecrets.has(id)) state.revealedSecrets.delete(id);
  else state.revealedSecrets.add(id);
  renderAccountsList();
};

window.editAccount = (id) => {
  const acc = state.accounts.find((a) => a.id === id);
  if (!acc) return;
  $("accEditId").value = acc.id;
  $("accLabel").value = acc.label || "";
  $("accEmail").value = acc.email || "";
  $("accClientId").value = acc.client_id || "";
  $("accClientSecret").value = acc.client_secret || "";
  $("accNote").value = acc.note || "";
  $("accountFormTitle").textContent = `编辑账号记录：${acc.label || acc.email}`;
  toast("已载入表单，修改后点击保存即可更新");
};

window.activateAccount = async (id, clearToken) => {
  const res = await apiCall("activate_account", id, clearToken);
  if (!res.ok) return toast(res.error, "err");
  toast(clearToken ? "已切换凭据并清除旧 Token，请点击 OAuth 登录" : "已切换当前生效凭据", "ok");
  await loadAccounts();
  await loadOverview();
};

window.deleteAccount = async (id) => {
  if (!confirm("确定删除这条谷歌账号与密钥记录吗？")) return;
  const res = await apiCall("delete_account", id);
  if (!res.ok) return toast(res.error, "err");
  toast("已删除账号记录", "ok");
  await loadAccounts();
  await loadOverview();
};

function resetAccountForm() {
  $("accEditId").value = "";
  $("accLabel").value = "";
  $("accEmail").value = "";
  $("accClientId").value = "";
  $("accClientSecret").value = "";
  $("accNote").value = "";
  $("accActivate").checked = true;
  $("accountFormTitle").textContent = "记录并保存谷歌账号与密钥";
}

/* ---------------- 文件夹配置（次级分页） ---------------- */
async function loadSelectedConfig() {
  const folder = $("cfgFolderSelect").value;
  if (!folder) return;
  const res = await apiCall("get_folder_config", folder);
  if (!res.ok) return toast(res.error, "err");
  const c = res.data;
  $("cfgPullMin").value = c.schedule?.pull_every_minutes ?? 30;
  $("cfgPushMin").value = c.schedule?.push_every_minutes ?? 50;
  $("cfgConflictPolicy").value = c.conflict_policy || "ask";
  $("cfgDelLocal").value = c.delete_policy?.local || "trash";
  $("cfgDelDrive").value = c.delete_policy?.drive || "trash";
  $("cfgMaxDelPct").value = c.max_delete_percent ?? 25;
  $("cfgMaxDelMin").value = c.max_delete_minimum ?? 10;
  $("cfgNativeDocs").value = c.google_native?.docs || "download_only";
  $("cfgNativeSheets").value = c.google_native?.sheets || "skip";
  $("cfgNativeSlides").value = c.google_native?.slides || "download_only";
  $("cfgIgnore").value = (c.ignore || []).join("\n");
}

async function saveSelectedConfig() {
  const folder = $("cfgFolderSelect").value;
  if (!folder) return toast("请先选择一个文件夹", "err");
  const payload = {
    schedule: {
      pull_every_minutes: Number($("cfgPullMin").value || 30),
      push_every_minutes: Number($("cfgPushMin").value || 50),
    },
    conflict_policy: $("cfgConflictPolicy").value,
    delete_policy: {
      local: $("cfgDelLocal").value,
      drive: $("cfgDelDrive").value,
    },
    max_delete_percent: Number($("cfgMaxDelPct").value || 25),
    max_delete_minimum: Number($("cfgMaxDelMin").value || 10),
    google_native: {
      docs: $("cfgNativeDocs").value,
      sheets: $("cfgNativeSheets").value,
      slides: $("cfgNativeSlides").value,
    },
    ignore: $("cfgIgnore")
      .value.split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean),
  };
  const res = await apiCall("save_folder_config", folder, payload);
  if (!res.ok) return toast(res.error, "err");
  toast("已保存 .googledrive.json 配置", "ok");
  await loadOverview();
}

/* ---------------- 云端浏览与恢复（次级分页） ---------------- */
async function loadRemoteFilesForRestore() {
  const folder = $("restoreFolderSelect").value;
  if (!folder) return toast("请先选择已绑定的同步文件夹", "err");
  const tbody = $("restoreTableBody");
  tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">正在加载云端文件列表...</td></tr>';
  const res = await apiCall("list_linked_drive_files", folder);
  if (!res.ok) {
    tbody.innerHTML = `<tr><td colspan="4" class="empty-cell">${escapeHtml(res.error)}</td></tr>`;
    return toast(res.error, "err");
  }
  const files = res.data.files || [];
  if (!files.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">云端文件夹为空</td></tr>';
    return;
  }
  tbody.innerHTML = files
    .map(
      (f) => `
      <tr>
        <td class="mono">${escapeHtml(f.relpath)}</td>
        <td>${f.is_google_native ? "Google 原生文档" : formatBytes(f.size)}</td>
        <td>${f.exists_locally ? '<span class="badge">本地已有</span>' : '<span class="badge badge-warn">本地缺失</span>'}</td>
        <td>
          <button class="btn btn-primary btn-sm" onclick="restoreSingleFile('${encodeURIComponent(f.relpath)}')">恢复到本地</button>
        </td>
      </tr>
    `
    )
    .join("");
}

window.restoreSingleFile = async (encodedRelpath) => {
  const folder = $("restoreFolderSelect").value;
  const relpath = decodeURIComponent(encodedRelpath);
  const force = $("restoreForce").checked;
  const res = await apiCall("restore_file", folder, relpath, force);
  if (!res.ok) return toast(res.error, "err");
  toast(`已恢复：${res.data.relpath}`, "ok");
  await loadRemoteFilesForRestore();
  await refreshSingleFolder(folder, { silent: true });
};

async function runDriveLs() {
  const name = $("lsFolderName").value.trim();
  if (!name) return toast("请输入 Google Drive 文件夹名称", "err");
  const res = await apiCall("list_drive_folder", name);
  if (!res.ok) return toast(res.error, "err");
  const folders = res.data.folders || [];
  $("lsResults").innerHTML = folders
    .map(
      (f) => `
      <div class="account-item">
        <div class="account-head">
          <div class="account-title">${escapeHtml(f.name)}</div>
          <span class="muted mono">ID: ${escapeHtml(f.id)}</span>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>名称</th><th>类型</th><th>大小</th><th>修改时间</th></tr></thead>
            <tbody>
              ${
                f.items.length
                  ? f.items
                      .map(
                        (it) => `<tr>
                          <td class="mono">${it.is_folder ? "📁 " : "📄 "}${escapeHtml(it.name)}</td>
                          <td class="muted">${it.is_folder ? "文件夹" : escapeHtml(it.mimeType)}</td>
                          <td>${it.is_folder ? "-" : formatBytes(it.size)}</td>
                          <td>${escapeHtml(formatTime(it.modifiedTime))}</td>
                        </tr>`
                      )
                      .join("")
                  : '<tr><td colspan="4" class="empty-cell">空文件夹</td></tr>'
              }
            </tbody>
          </table>
        </div>
      </div>
    `
    )
    .join("");
}

/* ---------------- 更新记录与后台任务（次级分页） ---------------- */
async function loadAutostartStatus() {
  const res = await apiCall("autostart_status");
  if (!res.ok) return;
  $("autostartStatusPre").textContent = res.data.status || "not registered";
  const badge = $("autostartBadge");
  badge.textContent = res.data.enabled ? "运行中" : "未注册";
  badge.className = "badge " + (res.data.enabled ? "badge-success" : "badge-warn");
}

async function loadSelectedHistory() {
  const folder = $("historyFolderSelect").value;
  const tbody = $("historyTableBody");
  if (!folder) {
    tbody.innerHTML = '<tr><td colspan="3" class="empty-cell">请先选择已绑定的同步文件夹</td></tr>';
    return;
  }
  const res = await apiCall("get_folder_history", folder, 100);
  if (!res.ok) return toast(res.error, "err");
  const rows = res.data || [];
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="3" class="empty-cell">该文件夹暂无更新记录</td></tr>';
    return;
  }
  tbody.innerHTML = rows
    .map(
      (r) => `
      <tr>
        <td class="mono">${escapeHtml(formatTime(r.at))}</td>
        <td><span class="badge">${escapeHtml(r.label || r.kind)}</span></td>
        <td class="mono">${escapeHtml(r.path)}</td>
      </tr>
    `
    )
    .join("");
}

async function loadAppLog() {
  const res = await apiCall("get_app_log", 200);
  if (!res.ok) return;
  $("appLogPre").textContent = res.data.content || `日志文件尚未生成：${res.data.path}`;
}

/* ---------------- 事件绑定 ---------------- */
function bindEvents() {
  // 侧边栏与跳转
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.jump));
  });

  // 主题与配置目录
  $("btnToggleTheme").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem(STORAGE_KEYS.theme, next);
  });
  $("btnOpenAppDir").addEventListener("click", async () => {
    if (!state.overview) return;
    const res = await apiCall("open_in_file_manager", state.overview.app_dir);
    if (!res.ok) toast(res.error, "err");
  });

  // 主工作台顶部按钮
  $("btnRefreshAll").addEventListener("click", () => refreshAllStatuses({ silent: false }));
  $("btnSyncAll").addEventListener("click", syncAllPendingFolders);
  $("btnOpenBindModal").addEventListener("click", openBindModal);
  $("btnEmptyBind").addEventListener("click", openBindModal);
  $("folderSearchInput").addEventListener("input", renderFolderCards);

  // 主工作台右栏详情操作
  $("btnDetailOpenLocal").addEventListener("click", async () => {
    if (!state.selectedFolderPath) return;
    const res = await apiCall("open_in_file_manager", state.selectedFolderPath);
    if (!res.ok) toast(res.error, "err");
  });
  $("btnDetailRefresh").addEventListener("click", () => refreshSingleFolder(state.selectedFolderPath));
  $("btnDetailPrimarySync").addEventListener("click", () => executeFolderSync(state.selectedFolderPath, "sync"));
  $("btnDetailPull").addEventListener("click", () => executeFolderSync(state.selectedFolderPath, "pull"));
  $("btnDetailPush").addEventListener("click", () => executeFolderSync(state.selectedFolderPath, "push"));

  $("btnDetailJumpConfig").addEventListener("click", () => switchTab("config", state.selectedFolderPath));
  $("btnDetailJumpHistory").addEventListener("click", () => switchTab("logs", state.selectedFolderPath));
  $("btnDetailJumpRestore").addEventListener("click", () => switchTab("cloud", state.selectedFolderPath));
  $("btnDetailUnbind").addEventListener("click", () => unbindFolder(state.selectedFolderPath));

  // 冲突策略记忆
  const savedStrategy = localStorage.getItem(STORAGE_KEYS.conflictStrategy);
  if (savedStrategy) $("syncConflictStrategy").value = savedStrategy;
  $("syncConflictStrategy").addEventListener("change", (e) => {
    localStorage.setItem(STORAGE_KEYS.conflictStrategy, e.target.value);
  });

  // 同步反馈条交互
  $("btnToggleSyncRaw").addEventListener("click", () => {
    const pre = $("syncResultPre");
    pre.classList.toggle("hidden");
    $("btnToggleSyncRaw").textContent = pre.classList.contains("hidden") ? "查看详情" : "收起详情";
  });
  $("btnCloseSyncBanner").addEventListener("click", () => {
    if (state.selectedFolderPath) state.lastSyncResults.delete(state.selectedFolderPath);
    $("syncResultBanner").classList.add("hidden");
  });

  // 差异筛选
  document.querySelectorAll("#diffFilterTabs .filter-pill").forEach((pillBtn) => {
    pillBtn.addEventListener("click", () => {
      state.diffFilter = pillBtn.dataset.filter;
      renderDetailPane();
    });
  });
  $("syncFilterInput").addEventListener("input", renderDetailPane);

  // 快速绑定弹窗
  $("btnCloseBindModal").addEventListener("click", closeBindModal);
  $("btnCancelBindModal").addEventListener("click", closeBindModal);
  $("bindModal").addEventListener("click", (e) => {
    if (e.target === $("bindModal")) closeBindModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("bindModal").classList.contains("hidden")) {
      closeBindModal();
    }
  });
  $("initPushAfterBind").addEventListener("change", updateBindButtonText);

  $("initLocalPath").addEventListener("input", () => {
    const pathVal = $("initLocalPath").value.trim().replace(/[\\/]+$/, "");
    const baseName = pathVal ? pathVal.split(/[\\/]/).pop() : "";
    const curDriveName = $("initDriveName").value.trim();
    if (!curDriveName || curDriveName === state.lastAutoDriveName) {
      $("initDriveName").value = baseName;
      state.lastAutoDriveName = baseName;
    }
  });

  $("btnPickLocalFolder").addEventListener("click", async () => {
    const res = await apiCall("pick_local_folder");
    if (!res.ok) return toast(res.error, "err");
    if (!res.data.cancelled) {
      $("initLocalPath").value = res.data.path;
      const curDriveName = $("initDriveName").value.trim();
      if (!curDriveName || curDriveName === state.lastAutoDriveName) {
        $("initDriveName").value = res.data.name;
        state.lastAutoDriveName = res.data.name;
      }
    }
  });

  $("btnSearchDriveInit").addEventListener("click", async () => {
    const name = $("initDriveName").value.trim() || $("initLocalPath").value.trim().split(/[\\/]/).pop();
    if (!name) return toast("请先选择本地文件夹或填写云端名称", "err");
    const btn = $("btnSearchDriveInit");
    const originalText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "搜索中...";
    try {
      const res = await apiCall("search_drive_folders", name);
      if (!res.ok) return toast(res.error, "err");
      const box = $("initMatchesBox");
      box.classList.remove("hidden");
      if (!res.data.length) {
        box.innerHTML = `<div class="muted">云端未找到名为 <b>${escapeHtml(name)}</b> 的文件夹，绑定时将自动新建。</div>`;
        return;
      }
      box.innerHTML =
        `<div style="margin-bottom:6px;">找到 ${res.data.length} 个云端文件夹，点击选择：</div>` +
        res.data
          .map(
            (m) =>
              `<button class="btn btn-secondary btn-sm" style="margin:3px;" type="button" onclick="selectInitDrive('${escapeHtml(m.id)}','${escapeHtml(m.name)}')">${escapeHtml(m.name)} (${escapeHtml(m.id)})</button>`
          )
          .join("");
    } catch (err) {
      toast(`搜索失败：${err}`, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = originalText;
    }
  });

  $("btnInitFolder").addEventListener("click", async () => {
    const localPath = $("initLocalPath").value.trim();
    const driveName = $("initDriveName").value.trim();
    const driveId = $("initDriveId").value.trim();
    const createMissing = $("initCreateMissing").checked;
    const pushAfterBind = $("initPushAfterBind").checked;
    if (!localPath) return toast("请先选择或填写本地文件夹路径", "err");

    const btn = $("btnInitFolder");
    btn.disabled = true;
    btn.textContent = pushAfterBind ? "1/2 正在创建并绑定..." : "正在绑定...";
    try {
      const res = await apiCall("init_folder", localPath, driveName, driveId, createMissing);
      if (!res.ok) return toast(res.error, "err");
      if (res.data.needs_selection) {
        $("bindAdvancedBox").open = true;
        const box = $("initMatchesBox");
        box.classList.remove("hidden");
        box.innerHTML =
          `<div style="margin-bottom:6px;">${escapeHtml(res.data.message)}</div>` +
          res.data.matches
            .map(
              (m) =>
                `<button class="btn btn-secondary btn-sm" style="margin:3px;" type="button" onclick="selectInitDrive('${escapeHtml(m.id)}','${escapeHtml(m.name)}')">${escapeHtml(m.name)} (${escapeHtml(m.id)})</button>`
            )
            .join("");
        return;
      }

      const boundPath = res.data.local_path;
      state.selectedFolderPath = boundPath;
      localStorage.setItem(STORAGE_KEYS.selectedFolder, boundPath);

      if (pushAfterBind) {
        btn.textContent = "2/2 正在首次上传本地文件...";
        const pushRes = await apiCall("run_sync_action", boundPath, "push", "keep_both", false);
        if (pushRes.ok) {
          state.lastSyncResults.set(boundPath, {
            mode: "push",
            data: pushRes.data,
            at: new Date().toISOString(),
          });
          toast(`绑定成功并已上传到云盘「${res.data.drive_folder_name}」`, "ok");
        } else {
          toast(`已绑定「${res.data.drive_folder_name}」，但首次上传失败：${pushRes.error}`, "err");
        }
      } else {
        toast(`绑定成功：${res.data.drive_folder_name}`, "ok");
      }

      closeBindModal();
      await loadOverview();
      await refreshSingleFolder(boundPath, { silent: true });
    } catch (err) {
      toast(`绑定失败：${err}`, "err");
    } finally {
      btn.disabled = false;
      updateBindButtonText();
    }
  });

  // 账号与密钥
  $("btnToggleSecret").addEventListener("click", () => {
    const inp = $("accClientSecret");
    const isPwd = inp.type === "password";
    inp.type = isPwd ? "text" : "password";
    $("btnToggleSecret").textContent = isPwd ? "隐藏" : "显示";
  });
  $("btnResetAccountForm").addEventListener("click", resetAccountForm);
  $("btnSaveAccount").addEventListener("click", async () => {
    const res = await apiCall(
      "save_account",
      $("accEmail").value,
      $("accClientId").value,
      $("accClientSecret").value,
      $("accLabel").value,
      $("accNote").value,
      $("accEditId").value || null,
      $("accActivate").checked
    );
    if (!res.ok) return toast(res.error, "err");
    toast("谷歌账号与 OAuth 密钥已保存并同步至 client_secret.json", "ok");
    resetAccountForm();
    await loadAccounts();
    await loadOverview();
  });
  $("btnPickSecretFile").addEventListener("click", async () => {
    const res = await apiCall("pick_client_secret_file");
    if (!res.ok) return toast(res.error, "err");
    if (res.data.cancelled) return;
    $("accClientId").value = res.data.client_id;
    $("accClientSecret").value = res.data.client_secret;
    $("accRawJson").value = res.data.raw_json;
    if (!$("accLabel").value.trim()) $("accLabel").value = res.data.filename;
    toast("已读取 JSON 凭据，请补充谷歌邮箱并点击保存", "ok");
  });
  $("btnImportRawJson").addEventListener("click", async () => {
    const raw = $("accRawJson").value.trim();
    if (!raw) return toast("请先粘贴 client_secret JSON 内容", "err");
    const res = await apiCall(
      "import_client_secret_json",
      raw,
      $("accEmail").value,
      $("accLabel").value,
      $("accNote").value,
      $("accActivate").checked
    );
    if (!res.ok) return toast(res.error, "err");
    toast("JSON 导入并保存成功", "ok");
    $("accRawJson").value = "";
    resetAccountForm();
    await loadAccounts();
    await loadOverview();
  });
  $("btnOAuthLogin").addEventListener("click", async () => {
    toast("正在拉起浏览器进行 Google OAuth 授权，请在浏览器中完成确认...");
    const res = await apiCall("oauth_login");
    if (!res.ok) return toast(res.error, "err");
    toast(res.data.email ? `登录成功：${res.data.email}` : "OAuth 登录成功", "ok");
    await loadAccounts();
    await loadOverview();
    if (state.folders.length) {
      refreshAllStatuses({ silent: true });
    }
  });
  $("btnOAuthLogout").addEventListener("click", async () => {
    const res = await apiCall("oauth_logout");
    if (!res.ok) return toast(res.error, "err");
    toast(res.data.removed ? "已退出登录并清除本地 token.json" : "当前未登录", "ok");
    await loadAccounts();
    await loadOverview();
  });
  $("btnWhoami").addEventListener("click", async () => {
    const res = await apiCall("check_whoami");
    if (!res.ok) return toast(res.error, "err");
    const d = res.data;
    $("authBannerQuota").textContent = d.storage_limit
      ? `云盘已用 ${formatBytes(d.storage_usage)} / ${formatBytes(d.storage_limit)}`
      : "";
    $("authBannerTitle").textContent = `已登录账号：${d.email || d.display_name}`;
    toast(`当前登录账号：${d.email}`, "ok");
  });

  // 配置
  $("cfgFolderSelect").addEventListener("change", loadSelectedConfig);
  $("btnLoadConfig").addEventListener("click", loadSelectedConfig);
  $("btnSaveConfig").addEventListener("click", saveSelectedConfig);

  // 云端浏览与恢复
  $("restoreFolderSelect").addEventListener("change", loadRemoteFilesForRestore);
  $("btnLoadRemoteFiles").addEventListener("click", loadRemoteFilesForRestore);
  $("btnRunLs").addEventListener("click", runDriveLs);

  // 更新记录与后台任务
  $("btnEnableAutostart").addEventListener("click", async () => {
    const res = await apiCall("autostart_enable");
    if (!res.ok) return toast(res.error, "err");
    toast("已注册后台定时同步任务", "ok");
    await loadAutostartStatus();
    await loadOverview();
  });
  $("btnDisableAutostart").addEventListener("click", async () => {
    const res = await apiCall("autostart_disable");
    if (!res.ok) return toast(res.error, "err");
    toast("已关闭后台定时同步任务", "ok");
    await loadAutostartStatus();
    await loadOverview();
  });
  $("btnRunTick").addEventListener("click", async () => {
    toast("正在执行后台 Tick 检查...");
    const res = await apiCall("run_tick_now");
    if (!res.ok) return toast(res.error, "err");
    toast("Tick 执行完成", "ok");
    await loadAppLog();
    await loadOverview();
    if (state.overview?.auth?.token_valid && state.folders.length) {
      refreshAllStatuses({ silent: true });
    }
  });
  $("historyFolderSelect").addEventListener("change", loadSelectedHistory);
  $("btnLoadHistory").addEventListener("click", loadSelectedHistory);
  $("btnRefreshAppLog").addEventListener("click", loadAppLog);
}

let bootstrapped = false;

async function bootstrap() {
  if (bootstrapped) return;
  bootstrapped = true;

  const savedTheme = localStorage.getItem(STORAGE_KEYS.theme);
  if (savedTheme === "light" || savedTheme === "dark") {
    document.documentElement.setAttribute("data-theme", savedTheme);
  }

  bindEvents();
  const ok = await loadOverview();
  // 启动后若已登录且存在已绑定目录，自动静默刷新全部目录差异（打开即见最新变更）
  if (ok && state.folders.length > 0 && state.overview?.auth?.token_valid) {
    refreshAllStatuses({ silent: true });
  }
}

if (window.pywebview) {
  bootstrap();
} else {
  window.addEventListener("pywebviewready", bootstrap, { once: true });
  // 本地浏览器预览模式兜底启动
  window.addEventListener("DOMContentLoaded", () => {
    setTimeout(() => {
      if (!state.overview) bootstrap();
    }, 150);
  });
}
