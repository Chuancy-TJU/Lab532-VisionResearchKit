(() => {
  const COLORS = ["#4c9aff","#ff6b6b","#2ecc71","#f5a623","#c084fc","#22d3ee","#fb7185","#a3e635"];
  const state = {
    overview:null, plugins:null, selectedRuns:new Set(), runMetricsCache:{},
    htmlItems:[], visDirs:[], abDirA:null, abDirB:null, abPairs:[], abIndex:0, abMode:"slider", abShowA:true,
    abSplit:50, abZoomIdx:0, abZooms:[1,2,3,4,6], abPanX:0, abPanY:0, abEv:0, activeLogRunId:null,
    abLabelA:"A", abLabelB:"B",
    chartData:null, activeTab:"overview",
    lastLedgerMd:"", lastTexlintMd:"", lastTexlintReport:null, lastTexlintFilter:"all",
    lastBenchMd:"",
    picker:{ rootInputId:null, targetInputId:null, kind:"all", exts:"", rootIdx:0, relPath:"", parentPath:"", entries:[] },
    qcPollTimer:null,
  };
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  const fmtTime = (ts) => ts ? new Date(ts * 1000).toLocaleString("zh-CN", { hour12:false }) : "-";
  const fmtNum = (v) => { if (v==null) return "-"; if (typeof v==="string") return v; if (v===0) return "0"; return (Math.abs(v)>=100 || Math.abs(v)<0.001) ? v.toExponential(2) : Number(v).toPrecision(4); };

  function toast(msg) {
    const el = $("toast"); el.textContent = msg; el.classList.add("show");
    clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("show"), 1800);
  }
  async function copyText(txt) {
    try { await navigator.clipboard.writeText(txt); toast("已复制到剪贴板"); }
    catch {
      const ta = document.createElement("textarea"); ta.value = txt; document.body.appendChild(ta);
      ta.select(); document.execCommand("copy"); ta.remove(); toast("已复制");
    }
  }
  function renderCli(containerId, cmd) {
    const el = $(containerId); if (!el) return;
    if (!cmd) { el.innerHTML = ""; return; }
    el.innerHTML = `<div class="cli-bar"><span class="muted">CLI</span><code>${esc(cmd)}</code><button class="btn sm" data-copy-raw="1">复制</button></div>`;
    el.querySelector("[data-copy-raw]").addEventListener("click", () => copyText(cmd));
  }
  document.querySelectorAll("[data-copy-target]").forEach((btn) => btn.addEventListener("click", () => {
    const t = $(btn.dataset.copyTarget); if (t) copyText(t.textContent.trim());
  }));
  document.querySelectorAll("[data-close-drawer]").forEach((btn) => btn.addEventListener("click", () => {
    const t = $(btn.dataset.closeDrawer); if (t) t.classList.remove("open");
  }));

  async function apiGet(url) {
    const res = await fetch(url, { cache:"no-store" });
    const data = await res.json().catch(() => ({ error:`HTTP ${res.status}` }));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }
  async function apiPost(url, body) {
    const res = await fetch(url, {
      method:"POST", headers:{ "Content-Type":"application/json" }, body:JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({ error:`HTTP ${res.status}` }));
    if (!res.ok) {
      const err = new Error(data.error || `HTTP ${res.status}`);
      err.status = res.status; err.data = data; throw err;
    }
    return data;
  }

  // Appearance (follows system preference by default) & Tabs
  const TAB_TITLES = {
    overview:"总览", curves:"训练曲线", html:"可视化网页", ab:"多模态 A/B",
    queue:"任务队列", qc:"动态质检", data:"血缘与账本", files:"文件整理",
    paper:"论文工作台", config:"配置与安全", help:"使用指南",
  };
  const THEME_MODES = ["auto", "dark", "light"];
  const THEME_LABELS = { auto:"外观: 自动", dark:"外观: 深色", light:"外观: 浅色" };
  function applyThemeMode(mode) {
    const m = THEME_MODES.includes(mode) ? mode : "auto";
    if (m === "auto") {
      document.documentElement.removeAttribute("data-theme");
      localStorage.removeItem("vrk_theme");
    } else {
      document.documentElement.setAttribute("data-theme", m);
      localStorage.setItem("vrk_theme", m);
    }
    $("btn-theme").textContent = THEME_LABELS[m];
    document.querySelectorAll("[data-pref-theme]").forEach((b) => {
      const act = b.dataset.prefTheme === m;
      b.classList.toggle("active", act);
      b.setAttribute("aria-pressed", act ? "true" : "false");
    });
  }
  applyThemeMode(localStorage.getItem("vrk_theme") || "auto");
  $("btn-theme").addEventListener("click", () => {
    const cur = localStorage.getItem("vrk_theme") || "auto";
    const nxt = THEME_MODES[(THEME_MODES.indexOf(cur) + 1) % THEME_MODES.length];
    applyThemeMode(nxt);
    renderCurves();
  });

  // VS Code–style Display & Layout Preferences (persisted in localStorage)
  const DEFAULT_PREFS = { fontSize:16, density:"comfortable", sidebarW:256, sidebarCollapsed:false, maxW:"1520px", contentPx:24 };
  function loadPrefs() {
    try {
      const raw = JSON.parse(localStorage.getItem("vrk_ui_prefs") || "{}");
      return { ...DEFAULT_PREFS, ...(raw && typeof raw === "object" ? raw : {}) };
    } catch { return { ...DEFAULT_PREFS }; }
  }
  let uiPrefs = loadPrefs();
  function savePrefs() {
    try { localStorage.setItem("vrk_ui_prefs", JSON.stringify(uiPrefs)); } catch {}
  }
  function applyPrefs(prefs) {
    const fontSize = Math.max(13, Math.min(20, Number(prefs.fontSize) || 16));
    const sidebarW = Math.max(180, Math.min(400, Number(prefs.sidebarW) || 256));
    const contentPx = Math.max(12, Math.min(48, Number(prefs.contentPx) || 24));
    const density = ["compact","comfortable","spacious"].includes(prefs.density) ? prefs.density : "comfortable";
    const maxW = ["1240px","1520px","100%"].includes(prefs.maxW) ? prefs.maxW : "1520px";
    const collapsed = Boolean(prefs.sidebarCollapsed);
    uiPrefs = { fontSize, density, sidebarW, sidebarCollapsed:collapsed, maxW, contentPx };

    const rootEl = document.documentElement;
    rootEl.style.setProperty("--ui-font-base", `${fontSize}px`);
    rootEl.style.setProperty("--sidebar-w", `${sidebarW}px`);
    rootEl.style.setProperty("--content-max-w", maxW);
    rootEl.style.setProperty("--content-px", `${contentPx}px`);
    rootEl.setAttribute("data-density", density);

    const shell = document.querySelector(".app-shell");
    if (shell) shell.classList.toggle("sidebar-collapsed", collapsed);

    if ($("pref-font-size")) $("pref-font-size").value = String(fontSize);
    if ($("pref-font-val")) $("pref-font-val").textContent = `${fontSize}px`;
    if ($("pref-sidebar-w")) $("pref-sidebar-w").value = String(sidebarW);
    if ($("pref-sidebar-val")) $("pref-sidebar-val").textContent = `${sidebarW}px`;
    if ($("pref-sidebar-collapsed")) $("pref-sidebar-collapsed").checked = collapsed;
    if ($("pref-content-px")) $("pref-content-px").value = String(contentPx);
    if ($("pref-content-px-val")) $("pref-content-px-val").textContent = `${contentPx}px`;
    document.querySelectorAll("[data-pref-density]").forEach((b) => {
      const act = b.dataset.prefDensity === density;
      b.classList.toggle("active", act); b.setAttribute("aria-pressed", act ? "true" : "false");
    });
    document.querySelectorAll("[data-pref-maxw]").forEach((b) => {
      const act = b.dataset.prefMaxw === maxW;
      b.classList.toggle("active", act); b.setAttribute("aria-pressed", act ? "true" : "false");
    });
  }
  applyPrefs(uiPrefs);

  const openPrefs = () => $("prefs-backdrop").classList.add("open");
  const closePrefs = () => $("prefs-backdrop").classList.remove("open");
  $("btn-prefs").addEventListener("click", openPrefs);
  $("btn-prefs-close").addEventListener("click", closePrefs);
  $("btn-prefs-done").addEventListener("click", closePrefs);
  $("prefs-backdrop").addEventListener("click", (ev) => { if (ev.target === $("prefs-backdrop")) closePrefs(); });
  $("btn-prefs-reset").addEventListener("click", () => { applyPrefs({ ...DEFAULT_PREFS }); savePrefs(); applyThemeMode("auto"); toast("已恢复默认显示设置"); });
  $("pref-font-size").addEventListener("input", () => { applyPrefs({ ...uiPrefs, fontSize:Number($("pref-font-size").value) }); savePrefs(); });
  $("pref-font-dec").addEventListener("click", () => { applyPrefs({ ...uiPrefs, fontSize:uiPrefs.fontSize - 1 }); savePrefs(); });
  $("pref-font-inc").addEventListener("click", () => { applyPrefs({ ...uiPrefs, fontSize:uiPrefs.fontSize + 1 }); savePrefs(); });
  $("pref-sidebar-w").addEventListener("input", () => { applyPrefs({ ...uiPrefs, sidebarW:Number($("pref-sidebar-w").value), sidebarCollapsed:false }); savePrefs(); });
  $("pref-sidebar-collapsed").addEventListener("change", () => { applyPrefs({ ...uiPrefs, sidebarCollapsed:$("pref-sidebar-collapsed").checked }); savePrefs(); });
  $("pref-content-px").addEventListener("input", () => { applyPrefs({ ...uiPrefs, contentPx:Number($("pref-content-px").value) }); savePrefs(); });
  document.querySelectorAll("[data-pref-density]").forEach((b) => b.addEventListener("click", () => { applyPrefs({ ...uiPrefs, density:b.dataset.prefDensity }); savePrefs(); }));
  document.querySelectorAll("[data-pref-maxw]").forEach((b) => b.addEventListener("click", () => { applyPrefs({ ...uiPrefs, maxW:b.dataset.prefMaxw }); savePrefs(); }));
  document.querySelectorAll("[data-pref-theme]").forEach((b) => b.addEventListener("click", () => { applyThemeMode(b.dataset.prefTheme); renderCurves(); }));
  $("btn-toggle-sidebar").addEventListener("click", () => { applyPrefs({ ...uiPrefs, sidebarCollapsed:!uiPrefs.sidebarCollapsed }); savePrefs(); });

  // Sidebar Drag Resizer (double-click to reset)
  const resizer = $("sidebar-resizer");
  let resizingSidebar = false;
  resizer.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    resizingSidebar = true;
    resizer.classList.add("dragging");
    try { resizer.setPointerCapture(ev.pointerId); } catch {}
  });
  resizer.addEventListener("pointermove", (ev) => {
    if (!resizingSidebar) return;
    const w = Math.round(Math.max(180, Math.min(400, ev.clientX)));
    applyPrefs({ ...uiPrefs, sidebarW:w, sidebarCollapsed:false });
  });
  ["pointerup", "pointercancel"].forEach((evt) => resizer.addEventListener(evt, () => {
    if (!resizingSidebar) return;
    resizingSidebar = false;
    resizer.classList.remove("dragging");
    savePrefs();
  }));
  resizer.addEventListener("dblclick", () => { applyPrefs({ ...uiPrefs, sidebarW:DEFAULT_PREFS.sidebarW }); savePrefs(); toast("已重置侧边栏宽度"); });
  function switchTab(tab) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      const act = b.dataset.tab === tab;
      b.classList.toggle("active", act);
      if (act) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + tab));
    const titleEl = $("view-title"); if (titleEl) titleEl.textContent = TAB_TITLES[tab] || tab;
    state.activeTab = tab;
    if (tab === "html" && !state.htmlItems.length) loadHtmlFiles(false);
    if (tab === "ab" && !state.visDirs.length) loadVisDirs(false);
    if (tab === "files" && window.VRK_CC) window.VRK_CC.loadFilesDir();
    if (tab === "curves") renderCurves();
    if ((tab === "qc" || tab === "data") && !state.plugins) loadPlugins();
    if (window.VRK_PROD && window.VRK_PROD.onTab) window.VRK_PROD.onTab(tab);
  }
  document.querySelectorAll(".tab-btn").forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));
  document.querySelectorAll(".sub-tabs").forEach((group) => {
    group.querySelectorAll(".sub-tab-btn").forEach((btn) => {
      btn.setAttribute("aria-pressed", btn.classList.contains("active") ? "true" : "false");
      btn.addEventListener("click", () => {
        group.querySelectorAll(".sub-tab-btn").forEach((b) => {
          const act = b === btn;
          b.classList.toggle("active", act);
          b.setAttribute("aria-pressed", act ? "true" : "false");
        });
        const parent = group.parentElement;
        parent.querySelectorAll(":scope > .sub-panel").forEach((p) => p.classList.toggle("active", p.id === "sub-" + btn.dataset.sub));
      });
    });
  });

  function populateRootSelects(roots, rootNames) {
    const names = Array.isArray(rootNames) && rootNames.length === roots.length
      ? rootNames
      : roots.map((r) => String(r).split("/").filter(Boolean).pop() || r);
    const sig = JSON.stringify({ roots, names });
    if (state._lastRootsSig === sig) return;
    state._lastRootsSig = sig;
    const opts = roots.map((r, i) => `<option value="${i}" title="${esc(r)}">R${i} · ${esc(names[i])}</option>`).join("");
    document.querySelectorAll("select.root-sel").forEach((sel) => {
      const prev = sel.value; sel.innerHTML = opts;
      sel.title = "选择监控根目录（项目名）";
      if (prev && Number(prev) < roots.length) sel.value = prev;
    });
    const bmRoot = $("bm-root");
    if (bmRoot) {
      bmRoot.innerHTML = roots.map((r, i) => `<option value="${i}">R${i} · ${esc(names[i])} (${esc(r)})</option>`).join("");
    }
    const gSel = $("global-root-filter");
    if (gSel) {
      const saved = localStorage.getItem("vrk_global_root") || "all";
      gSel.innerHTML = `<option value="all">全部项目 (${roots.length})</option>` +
        roots.map((r, i) => `<option value="${i}" title="${esc(r)}">R${i} · ${esc(names[i])}</option>`).join("");
      gSel.value = (saved !== "all" && Number(saved) < roots.length) ? saved : "all";
    }
  }

  async function loadPlugins() {
    try {
      const data = await apiGet("/api/plugins");
      state.plugins = data;
      const sel = $("qc-task"), prev = sel.value;
      sel.innerHTML = (data.tasks || []).map((t) => `<option value="${esc(t.name)}">${esc(t.name)} — ${esc(t.description)}</option>`).join("");
      if (prev) sel.value = prev;
    } catch (err) {
      $("qc-task").innerHTML = `<option value="denoising">denoising</option><option value="demoire">demoire</option>`;
    }
  }

  // Overview
  async function loadOverview() {
    try {
      const data = await apiGet("/api/overview");
      state.overview = data; populateRootSelects(data.roots || [], data.root_names); renderOverview(data);
      if (!state.selectedRuns.size) {
        const defs = data.experiments.filter((e) => e.status === "running").slice(0, 2);
        (defs.length ? defs : data.experiments.slice(0, 1)).forEach((e) => state.selectedRuns.add(e.id));
        if (state.activeTab === "curves") fetchSelectedMetrics();
      }
      renderCurveRunPicker(data.experiments);
      $("last-updated").textContent = "更新于 " + new Date().toLocaleTimeString("zh-CN", { hour12:false });
    } catch (err) { $("last-updated").textContent = "连接失败: " + err.message; }
  }
  function renderOverview(data) {
    $("ver-badge").textContent = `vrk v${data.version || "0.5"}`;
    $("host-badge").textContent = `${data.user}@${data.host}:${data.port}`;
    $("ssh-hint").textContent = data.ssh_hint;
    $("local-url").textContent = `http://127.0.0.1:${data.port}/`;
    $("roots-list").innerHTML = data.roots.map((r, i) => `<li><strong>R${i}</strong>: ${esc(r)}</li>`).join("");
    const ab = $("alerts-bar");
    if (data.alerts && data.alerts.length) {
      ab.classList.add("has-alerts");
      ab.innerHTML = data.alerts.map((a) => `<div class="alert-item ${esc(a.level)}"><span class="alert-tag">${esc(a.level.toUpperCase())}</span><strong class="mono">${esc(a.source)}</strong><span>${esc(a.message)}</span></div>`).join("");
    } else { ab.classList.remove("has-alerts"); ab.innerHTML = ""; }
    $("disks-grid").innerHTML = data.disks.map((d) => `<div class="card"><h3><span class="mono">${esc(d.labels.join(", "))}</span><span class="pill ${esc(d.level==='ok'?'running':d.level)}">${esc(d.level)}</span></h3><div class="bar ${esc(d.level)}"><div style="width:${Math.min(100,d.used_pct)}%;"></div></div><div class="stat-row"><span>可用 <strong>${d.free_gb.toFixed(1)} GB</strong></span><span>${d.used_gb.toFixed(1)} / ${d.total_gb.toFixed(1)} GB (${d.used_pct.toFixed(1)}%)</span></div></div>`).join("") || `<div class="card muted">未读取到磁盘信息</div>`;
    $("gpus-grid").innerHTML = data.gpus.available ? data.gpus.gpus.map((g) => {
      const cls = g.idle_with_vram ? "warn" : (g.util_pct > 80 ? "ok" : "accent");
      const badge = g.idle_with_vram ? ` <span class="pill warn">IDLE ${Math.round(g.idle_duration_sec || 0)}s</span>` : (g.idle_pending ? ` <span class="pill info">验证/防抖 ${Math.round(g.idle_duration_sec || 0)}s</span>` : "");
      const procsHtml = (window.VRK_PROD && window.VRK_PROD.renderGpuProcs)
        ? window.VRK_PROD.renderGpuProcs(g)
        : (g.processes.map((p) => `${esc(p.name)}(#${p.pid}, ${p.mem_mib ?? "?"}M)`).join(", ") || "空闲");
      return `<div class="card"><h3><span>GPU ${g.index} · ${esc(g.name)}${badge}</span><span class="mono">${g.temp_c ?? "-"}°C · ${g.power_w != null ? Math.round(g.power_w)+"W" : "-"}</span></h3><div class="stat-row"><span>Util</span><strong>${g.util_pct}%</strong></div><div class="bar ${cls}"><div style="width:${Math.min(100,g.util_pct)}%;"></div></div><div class="stat-row"><span>VRAM</span><strong>${g.mem_used_mib} / ${g.mem_total_mib} MiB (${g.mem_pct}%)</strong></div><div class="bar ${g.mem_pct>92?'warn':'accent'}"><div style="width:${Math.min(100,g.mem_pct)}%;"></div></div><div class="muted mono gpu-procs" style="font-size:11px;margin-top:6px;word-break:break-all;">${procsHtml}</div></div>`;
    }).join("") : `<div class="card muted">GPU 不可用: ${esc(data.gpus.error || "")}</div>`;
    if (!data.tmux.available) $("tmux-list").innerHTML = `<span class="muted">tmux 不可用: ${esc(data.tmux.error || "")}</span>`;
    else if (!data.tmux.sessions.length) $("tmux-list").innerHTML = `<span class="muted">当前无活跃 tmux 会话</span>`;
    else {
      $("tmux-list").innerHTML = data.tmux.sessions.map((s) => {
        const gTags = (s.gpu_indices && s.gpu_indices.length) ? ` <span class="tmux-gpu-tag">G${s.gpu_indices.join(",")}</span>` : "";
        return `<button class="tmux-chip" data-tmux="${esc(s.name)}"><span class="dot ${s.attached?'':'det'}"></span><span>${esc(s.name)}</span>${gTags}<span class="muted">${s.windows}w</span></button>`;
      }).join("");
      $("tmux-list").querySelectorAll(".tmux-chip").forEach((el) => el.addEventListener("click", () => openTmuxPane(el.dataset.tmux)));
    }
    if (window.VRK_PROD && window.VRK_PROD.onOverview) window.VRK_PROD.onOverview(data);
    if (window.VRK_CC && window.VRK_CC.renderExperiments) {
      window.VRK_CC.renderExperiments(data);
    } else {
      $("exp-count").textContent = `共 ${data.experiments.length} 个（已自动去重队列镜像日志）`;
      const tbody = $("exp-tbody");
      if (!data.experiments.length) { tbody.innerHTML = `<tr><td colspan="9" class="empty">未发现实验日志</td></tr>`; return; }
      tbody.innerHTML = data.experiments.map((e) => `<tr><td></td><td></td><td><span class="pill ${esc(e.status)}">${esc(e.status)}</span></td><td>${esc(e.name)}</td><td>-</td><td>-</td><td>-</td><td>-</td><td><button class="btn sm" data-tail="${esc(e.id)}" data-name="${esc(e.name)}">日志</button></td></tr>`).join("");
      tbody.querySelectorAll("[data-tail]").forEach((b) => b.addEventListener("click", () => openLogTail(b.dataset.tail, b.dataset.name)));
    }
  }
  async function openTmuxPane(name) {
    if (window.VRK_CC && window.VRK_CC.setActiveTmux) window.VRK_CC.setActiveTmux(name);
    $("tmux-drawer").classList.add("open"); $("tmux-drawer-title").textContent = `tmux: ${name} (attach: tmux attach -t ${name})`; $("tmux-drawer-body").textContent = "读取中...";
    try { const r = await apiGet(`/api/tmux/${encodeURIComponent(name)}/tail?lines=60`); $("tmux-drawer-body").textContent = r.ok ? r.lines.join("\n") : ("错误: "+r.error); } catch (e) { $("tmux-drawer-body").textContent = "错误: "+e.message; }
  }
  async function openLogTail(runId, name, opts) {
    const keepPos = Boolean(opts && opts.keepPos);
    state.activeLogRunId = runId; $("log-drawer").classList.add("open"); $("log-drawer-title").textContent = `日志尾部: ${name}`;
    const box = $("log-drawer-body");
    if (!keepPos) box.textContent = "读取中...";
    try {
      const r = await apiGet(`/api/runs/${encodeURIComponent(runId)}/tail?lines=120`);
      const atBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 40;
      if (window.VRK_PROD && window.VRK_PROD.renderLogLines) {
        box.innerHTML = window.VRK_PROD.renderLogLines(r.lines || []);
      } else {
        box.textContent = (r.lines || []).join("\n");
      }
      if (!keepPos || atBottom) box.scrollTop = box.scrollHeight;
      const st = $("log-drawer-status");
      if (st) st.textContent = "更新 " + new Date().toLocaleTimeString("zh-CN", { hour12:false });
    } catch (e) { box.textContent = "错误: "+e.message; }
  }
  $("log-drawer-refresh").addEventListener("click", () => { if (state.activeLogRunId) openLogTail(state.activeLogRunId, $("log-drawer-title").textContent.replace(/^日志尾部:\s*/,"")); });

  // Curves
  function renderCurveRunPicker(exps) {
    if (window.VRK_UX && window.VRK_UX.renderCurveRunPicker) {
      window.VRK_UX.renderCurveRunPicker(exps);
      return;
    }
    const list = $("curve-run-list");
    list.innerHTML = exps.map((e) => `<label class="run-opt"><input type="checkbox" value="${esc(e.id)}" ${state.selectedRuns.has(e.id)?"checked":""}><div><div style="font-weight:600;word-break:break-all;">${esc(e.name)}</div><div class="muted mono" style="font-size:11px;">${esc(e.status)} · ${e.iter!=null?e.iter.toLocaleString():"?"} it</div></div></label>`).join("");
    list.querySelectorAll("input[type=checkbox]").forEach((cb) => cb.addEventListener("change", () => { cb.checked ? state.selectedRuns.add(cb.value) : state.selectedRuns.delete(cb.value); fetchSelectedMetrics(); }));
  }
  async function fetchSelectedMetrics() {
    const ids = Array.from(state.selectedRuns);
    await Promise.all(ids.map(async (id) => { try { state.runMetricsCache[id] = await apiGet(`/api/runs/${encodeURIComponent(id)}/metrics?max_points=400`); } catch (_) {} }));
    const keySet = new Set(); ids.forEach((id) => { const d = state.runMetricsCache[id]; if (d) d.metric_keys.forEach((k) => keySet.add(k)); });
    const sel = $("curve-metric"), prev = sel.value, keys = Array.from(keySet);
    sel.innerHTML = keys.map((k) => `<option value="${esc(k)}">${esc(k)}</option>`).join("");
    if (prev && keySet.has(prev)) sel.value = prev; else { const pref = keys.find((k) => /loss|l_pix|psnr/i.test(k)); if (pref) sel.value = pref; }
    renderCurves();
  }
  function emaSmooth(vals, a) { if (a<=0) return vals.slice(); let p=null; return vals.map((v) => { if (typeof v!=="number"||!Number.isFinite(v)) return null; p = p===null ? v : a*p+(1-a)*v; return p; }); }
  function renderCurves() {
    if (window.VRK_PROD && window.VRK_PROD.renderCurves) {
      window.VRK_PROD.renderCurves();
      return;
    }
    const svg=$("curve-svg"), legend=$("curve-legend"), metric=$("curve-metric").value, alpha=parseFloat($("curve-smooth").value), logY=$("curve-logy").checked;
    $("curve-smooth-val").textContent = alpha.toFixed(2);
    const nameMap={}; (state.overview?.experiments||[]).forEach((e)=>{ nameMap[e.id]=e.name; });
    const traces=[]; Array.from(state.selectedRuns).forEach((id,i)=>{
      const d=state.runMetricsCache[id]; if (!d||!metric) return;
      let xs=[], ys=[];
      if (d.series && d.series[metric]) { xs=d.steps; ys=emaSmooth(d.series[metric], alpha); }
      else if (d.val_series && d.val_series[metric]) { xs=d.val_series[metric].map((p)=>p.iter); ys=d.val_series[metric].map((p)=>typeof p.value==="number"?p.value:null); }
      const pts=[]; for (let j=0;j<xs.length;j++){ const y=ys[j]; if (typeof y!=="number"||!Number.isFinite(y)||(logY&&y<=0)) continue; pts.push({x:xs[j],y:logY?Math.log10(y):y,raw:y}); }
      if (pts.length) traces.push({id,name:nameMap[id]||id,color:COLORS[i%COLORS.length],pts});
    });
    const W=900, H=380, pad={l:64,r:22,t:20,b:40};
    if (!traces.length) { svg.innerHTML=`<text x="${W/2}" y="${H/2}" text-anchor="middle" fill="var(--muted)" font-size="14">请选择包含该指标的实验</text>`; legend.innerHTML=""; state.chartData=null; return; }
    let xMin=Infinity,xMax=-Infinity,yMin=Infinity,yMax=-Infinity;
    traces.forEach((t)=>t.pts.forEach((p)=>{ if(p.x<xMin)xMin=p.x; if(p.x>xMax)xMax=p.x; if(p.y<yMin)yMin=p.y; if(p.y>yMax)yMax=p.y; }));
    if (xMin===xMax) { xMin-=1; xMax+=1; }
    if (yMin===yMax) { const d=Math.abs(yMin)*0.1||1; yMin-=d; yMax+=d; } else { const m=(yMax-yMin)*0.06; yMin-=m; yMax+=m; }
    const sx=(x)=>pad.l+((x-xMin)/(xMax-xMin))*(W-pad.l-pad.r), sy=(y)=>pad.t+(1-(y-yMin)/(yMax-yMin))*(H-pad.t-pad.b);
    let grid="";
    for (let k=0;k<=4;k++){ const yv=yMin+(k/4)*(yMax-yMin), py=sy(yv); grid+=`<line x1="${pad.l}" y1="${py}" x2="${W-pad.r}" y2="${py}" stroke="var(--border)" stroke-dasharray="3,3"/><text x="${pad.l-8}" y="${py+4}" text-anchor="end" fill="var(--muted)" font-size="11" font-family="var(--mono)">${esc(fmtNum(logY?Math.pow(10,yv):yv))}</text>`; }
    for (let k=0;k<=5;k++){ const xv=xMin+(k/5)*(xMax-xMin), px=sx(xv); grid+=`<line x1="${px}" y1="${pad.t}" x2="${px}" y2="${H-pad.b}" stroke="var(--border)" stroke-dasharray="3,3"/><text x="${px}" y="${H-pad.b+18}" text-anchor="middle" fill="var(--muted)" font-size="11" font-family="var(--mono)">${Math.round(xv).toLocaleString()}</text>`; }
    const paths=traces.map((t)=>`<path d="${t.pts.map((p,idx)=>`${idx===0?'M':'L'}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(' ')}" fill="none" stroke="${t.color}" stroke-width="2" stroke-linejoin="round"/>`).join("");
    svg.innerHTML = grid + paths + `<line id="svg-cross" x1="0" y1="${pad.t}" x2="0" y2="${H-pad.b}" stroke="var(--muted)" stroke-width="1" stroke-dasharray="2,2" visibility="hidden"/>`;
    legend.innerHTML = traces.map((t)=>`<span class="legend-item"><span class="swatch" style="background:${t.color};"></span><span class="mono">${esc(t.name)}</span></span>`).join("");
    state.chartData = { traces, xMin, xMax, W, H, pad };
  }
  $("curve-svg").addEventListener("mousemove", (ev) => {
    const cd=state.chartData, tip=$("chart-tooltip"); if (!cd) return;
    const rect=ev.currentTarget.getBoundingClientRect(), mx=((ev.clientX-rect.left)/rect.width)*cd.W;
    if (mx<cd.pad.l||mx>cd.W-cd.pad.r) { tip.style.display="none"; return; }
    const xVal=cd.xMin+((mx-cd.pad.l)/(cd.W-cd.pad.l-cd.pad.r))*(cd.xMax-cd.xMin);
    const cl=$("svg-cross"); if(cl){ cl.setAttribute("x1",mx); cl.setAttribute("x2",mx); cl.setAttribute("visibility","visible"); }
    tip.innerHTML = `<div style="font-weight:700;margin-bottom:2px;">iter ≈ ${Math.round(xVal).toLocaleString()}</div>` + cd.traces.map((t)=>{ let best=t.pts[0]; for(const p of t.pts) if(Math.abs(p.x-xVal)<Math.abs(best.x-xVal)) best=p; return `<div style="color:${t.color};">${esc(t.name)}: ${esc(fmtNum(best.raw))}</div>`; }).join("");
    tip.style.display="block"; tip.style.left=Math.min(rect.width-220,Math.max(8,ev.clientX-rect.left+12))+"px"; tip.style.top=Math.max(8,ev.clientY-rect.top-10)+"px";
  });
  $("curve-svg").addEventListener("mouseleave", () => { $("chart-tooltip").style.display="none"; const cl=$("svg-cross"); if(cl) cl.setAttribute("visibility","hidden"); });
  $("curve-metric").addEventListener("change", renderCurves); $("curve-smooth").addEventListener("input", renderCurves); $("curve-logy").addEventListener("change", renderCurves);
  $("btn-curve-reload").addEventListener("click", fetchSelectedMetrics);
  $("btn-clear-runs").addEventListener("click", () => {
    state.selectedRuns.clear();
    if ($("curve-baseline")) $("curve-baseline").value = "";
    if ($("curve-preset-sel")) $("curve-preset-sel").value = "";
    if (state.overview) renderCurveRunPicker(state.overview.experiments);
    renderCurves();
  });

  // HTML Hub
  async function loadHtmlFiles(force) { try { const r = await apiGet(`/api/html_files?refresh=${force?1:0}`); state.htmlItems = r.items || []; renderHtmlTable(); } catch (e) { $("html-tbody").innerHTML = `<tr><td colspan="5" class="empty">加载失败: ${esc(e.message)}</td></tr>`; } }
  function renderHtmlTable() {
    if (window.VRK_CC && window.VRK_CC.renderHtml) { window.VRK_CC.renderHtml(state.htmlItems); return; }
    const q=$("html-search").value.trim().toLowerCase(), list=state.htmlItems.filter((it)=>!q||it.title.toLowerCase().includes(q)||it.rel_path.toLowerCase().includes(q));
    $("html-count").textContent = `${list.length} / ${state.htmlItems.length} 个 HTML`;
    $("html-tbody").innerHTML = list.length ? list.map((it)=>`<tr><td></td><td></td><td style="font-weight:600;">${esc(it.title)}</td><td class="mono muted">${esc(it.rel_path)}</td><td class="mono">${it.size_kb.toFixed(1)} KB</td><td class="mono">${esc(fmtTime(it.mtime))}</td><td><a class="btn primary sm" href="${esc(it.url)}" target="_blank" rel="noopener">打开</a></td></tr>`).join("") : `<tr><td colspan="7" class="empty">未找到 HTML 可视化网页</td></tr>`;
  }
  $("html-search").addEventListener("input", renderHtmlTable); $("btn-html-refresh").addEventListener("click", () => loadHtmlFiles(true));

  // A/B Quick Viewer (single source of truth: state.abDirA / state.abDirB / state.abMode)
  function setAbDir(side, rootIdx, relDir, opts) {
    const clean = String(relDir ?? "").replace(/^\/+|\/+$/g, "");
    const obj = { rootIdx: Number(rootIdx || 0), relDir: clean };
    if (side === "a") state.abDirA = obj;
    else state.abDirB = obj;
    if (window.VRK_UX && window.VRK_UX.syncAbChips) window.VRK_UX.syncAbChips();
    if (opts && opts.autoLoad && state.abDirA && state.abDirB) loadAbPairs();
  }
  function setAbMode(mode) {
    const m = (mode === "blink" || mode === "residual") ? mode : "slider";
    if (m === "blink" && state.abMode === "blink") state.abShowA = !state.abShowA;
    state.abMode = m;
    applyAbView();
  }
  async function loadVisDirs(force) {
    try {
      const r = await apiGet(`/api/vis_dirs?refresh=${force?1:0}`);
      state.visDirs = r.items || [];
      renderVisDirOptions();
      if (window.VRK_UX?.refreshVisTreeIfOpen) window.VRK_UX.refreshVisTreeIfOpen();
      if (force) toast(`已重扫 ${state.visDirs.length} 个结果目录`);
    } catch (e) {
      $("ab-stats").textContent = "加载失败: "+e.message;
      toast("扫描结果目录失败: " + e.message);
    }
  }
  function renderVisDirOptions() {
    if (window.VRK_UX && window.VRK_UX.syncAbChips) window.VRK_UX.syncAbChips();
  }
  $("btn-vis-refresh").addEventListener("click", () => loadVisDirs(true));
  $("btn-ab-to-qc").addEventListener("click", () => {
    if (state.abDirA) { $("qc-pred-root").value = String(state.abDirA.rootIdx); $("qc-pred-dir").value = state.abDirA.relDir; }
    if (state.abDirB) { $("qc-base-root").value = String(state.abDirB.rootIdx); $("qc-base-dir").value = state.abDirB.relDir; }
    switchTab("qc"); toast("已带入 A/B 目录到动态质检");
  });
  function withEv(url) {
    if (!url || !url.startsWith("/api/preview")) return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}ev=${encodeURIComponent(state.abEv.toFixed(1))}`;
  }
  async function loadAbPairs() {
    if (!state.abDirA || !state.abDirB) {
      toast("请先选择 A 和 B 两个目录");
      return;
    }
    const { rootIdx: ra, relDir: da } = state.abDirA;
    const { rootIdx: rb, relDir: db } = state.abDirB;
    $("ab-stats").textContent = "正在配对…";
    try {
      const res = await apiGet(`/api/compare_dirs?root_a=${ra}&dir_a=${encodeURIComponent(da)}&root_b=${rb}&dir_b=${encodeURIComponent(db)}`);
      state.abPairs = res.pairs || []; state.abIndex = 0;
      const fuzzyCnt = state.abPairs.filter((p) => p.fuzzy).length;
      $("ab-stats").textContent = `匹配 ${res.count} 张${fuzzyCnt ? ` (含模糊 ${fuzzyCnt})` : ""} · A独有 ${res.unmatched_a} / B独有 ${res.unmatched_b}`;
      $("ab-scene").innerHTML = state.abPairs.map((p,i)=>`<option value="${i}">${esc(p.name)}</option>`).join("");
      state.abLabelA = "A: " + (da ? da.split("/").slice(-2).join("/") : "/");
      state.abLabelB = "B: " + (db ? db.split("/").slice(-2).join("/") : "/");
      $("ab-tag-a").textContent = state.abLabelA; $("ab-tag-b").textContent = state.abLabelB;
      renderAbScene();
    } catch (e) {
      state.abPairs = [];
      $("ab-stats").textContent = "配对失败: " + e.message;
      $("ab-empty").style.display = "block";
      $("ab-empty").textContent = "配对失败: " + e.message;
      $("ab-viewport").style.display = "none";
      toast("配对失败: " + e.message);
    }
  }
  function renderAbScene() {
    if (!state.abPairs.length) { $("ab-empty").style.display="block"; $("ab-empty").textContent="两个目录下未匹配到可配对文件。"; $("ab-viewport").style.display="none"; return; }
    const p=state.abPairs[state.abIndex]; $("ab-scene").value=String(state.abIndex);
    $("ab-empty").style.display="none"; $("ab-viewport").style.display="inline-block";
    $("ab-img-a").src = withEv(p.url_a); $("ab-img-b").src = withEv(p.url_b);
    if (window.VRK_PROD && window.VRK_PROD.syncResidual) window.VRK_PROD.syncResidual(state.abMode === "residual");
    applyAbView();
  }
  function applyAbView() {
    const zoom=state.abZooms[state.abZoomIdx];
    const tx = state.abPanX || 0, ty = state.abPanY || 0;
    $("ab-viewport").style.transform=`translate(${tx}px, ${ty}px) scale(${zoom})`;
    $("ab-zoom-btn").textContent=`${zoom}×`;
    document.querySelectorAll("#ab-mode-seg [data-ab-mode]").forEach((b) => {
      const act = b.dataset.abMode === state.abMode;
      b.classList.toggle("active", act);
      b.setAttribute("aria-pressed", act ? "true" : "false");
    });
    const sliderRow = $("ab-slider-row");
    if (state.abMode === "residual") {
      const gain = window.VRK_PROD?.getResidualGain ? window.VRK_PROD.getResidualGain() : 5;
      $("ab-img-b").style.opacity="0";
      $("ab-layer-a").style.opacity="0";
      $("ab-divider").style.display="none";
      if (sliderRow) sliderRow.style.display="none";
      $("ab-tag-a").textContent=`残差 |A - B| ×${gain}`;
      $("ab-tag-a").style.opacity="1";
      $("ab-tag-b").style.opacity="0";
    } else if (state.abMode === "slider") {
      if (state.abLabelA) $("ab-tag-a").textContent = state.abLabelA;
      if (state.abLabelB) $("ab-tag-b").textContent = state.abLabelB;
      $("ab-img-b").style.opacity="1";
      $("ab-layer-a").style.opacity="1";
      $("ab-layer-a").style.clipPath=`inset(0 ${100-state.abSplit}% 0 0)`; $("ab-divider").style.display="block"; $("ab-divider").style.left=`${state.abSplit}%`;
      if (sliderRow) sliderRow.style.display="flex";
      $("ab-slider").value=String(state.abSplit); $("ab-tag-a").style.opacity="1"; $("ab-tag-b").style.opacity="1";
    } else {
      if (state.abLabelA) $("ab-tag-a").textContent = state.abLabelA;
      if (state.abLabelB) $("ab-tag-b").textContent = state.abLabelB;
      $("ab-img-b").style.opacity="1";
      $("ab-layer-a").style.opacity="1";
      $("ab-layer-a").style.clipPath=state.abShowA?"inset(0 0 0 0)":"inset(0 100% 0 0)"; $("ab-divider").style.display="none";
      if (sliderRow) sliderRow.style.display="none";
      $("ab-tag-a").style.opacity=state.abShowA?"1":"0.2"; $("ab-tag-b").style.opacity=state.abShowA?"0.2":"1";
    }
    if (window.VRK_PROD && window.VRK_PROD.syncResidual) window.VRK_PROD.syncResidual(state.abMode === "residual");
  }
  $("btn-ab-load").addEventListener("click", loadAbPairs);
  $("ab-scene").addEventListener("change", () => { state.abIndex=parseInt($("ab-scene").value,10)||0; if(window.VRK_UX?.exitAbTools) window.VRK_UX.exitAbTools(); renderAbScene(); });
  $("ab-prev").addEventListener("click", () => { if(!state.abPairs.length) return; state.abIndex=(state.abIndex-1+state.abPairs.length)%state.abPairs.length; if(window.VRK_UX?.exitAbTools) window.VRK_UX.exitAbTools(); renderAbScene(); });
  $("ab-next").addEventListener("click", () => { if(!state.abPairs.length) return; state.abIndex=(state.abIndex+1)%state.abPairs.length; if(window.VRK_UX?.exitAbTools) window.VRK_UX.exitAbTools(); renderAbScene(); });
  $("ab-ev").addEventListener("input", () => { state.abEv=parseFloat($("ab-ev").value); $("ab-ev-val").textContent=state.abEv.toFixed(1); });
  $("ab-ev").addEventListener("change", renderAbScene);
  $("ab-slider").addEventListener("input", () => { state.abMode="slider"; state.abSplit=parseFloat($("ab-slider").value); applyAbView(); });
  document.querySelectorAll("#ab-mode-seg [data-ab-mode]").forEach((btn) => btn.addEventListener("click", () => setAbMode(btn.dataset.abMode)));
  $("ab-zoom-btn").addEventListener("click", () => { state.abZoomIdx=(state.abZoomIdx+1)%state.abZooms.length; if(state.abZooms[state.abZoomIdx]===1){ state.abPanX=0; state.abPanY=0; } applyAbView(); });
  $("ab-pixel").addEventListener("change", () => $("ab-viewport").classList.toggle("pixelated", $("ab-pixel").checked));
  let abDragging = false;
  const abViewport = $("ab-viewport");
  const updateAbSplitFromEvent = (ev) => {
    const r = abViewport.getBoundingClientRect();
    state.abSplit = Math.max(0, Math.min(100, ((ev.clientX - r.left) / Math.max(r.width, 1)) * 100));
    applyAbView();
  };
  abViewport.addEventListener("dragstart", (ev) => ev.preventDefault());
  abViewport.addEventListener("pointerdown", (ev) => {
    if (window.VRK_UX && window.VRK_UX.handleAbPointerDown && window.VRK_UX.handleAbPointerDown(ev)) return;
    if (state.abMode === "residual") return;
    ev.preventDefault();
    if (state.abMode === "blink") { state.abShowA = !state.abShowA; applyAbView(); return; }
    abDragging = true;
    try { abViewport.setPointerCapture(ev.pointerId); } catch (_) {}
    updateAbSplitFromEvent(ev);
  });
  abViewport.addEventListener("pointermove", (ev) => {
    if (window.VRK_UX && window.VRK_UX.handleAbPointerMove && window.VRK_UX.handleAbPointerMove(ev)) return;
    if (!abDragging || state.abMode !== "slider") return;
    updateAbSplitFromEvent(ev);
  });
  ["pointerup", "pointercancel"].forEach((evt) => abViewport.addEventListener(evt, (ev) => {
    abDragging = false;
    if (window.VRK_UX && window.VRK_UX.handleAbPointerUp) window.VRK_UX.handleAbPointerUp(ev);
  }));
  document.addEventListener("keydown", (ev) => { if(state.activeTab!=="ab"||["INPUT","SELECT","TEXTAREA"].includes(ev.target.tagName)) return; if(ev.code==="Space"){ ev.preventDefault(); setAbMode("blink"); } if(ev.code==="ArrowLeft") $("ab-prev").click(); if(ev.code==="ArrowRight") $("ab-next").click(); });

  // Shared Directory / File Picker Modal
  async function loadPickerDir() {
    const p = state.picker;
    $("bm-cur").textContent = `R${p.rootIdx}: /${p.relPath}`;
    $("bm-list").innerHTML = `<div class="empty"><span class="spinner"></span> 读取目录中...</div>`;
    try {
      const url = `/api/browse?root=${p.rootIdx}&path=${encodeURIComponent(p.relPath)}&kind=${encodeURIComponent(p.kind)}&exts=${encodeURIComponent(p.exts)}`;
      const res = await apiGet(url);
      p.parentPath = res.parent_path || "";
      p.entries = res.entries || [];
      $("bm-info").textContent = res.truncated ? `显示前 ${p.entries.length} / ${res.count} 项` : `共 ${res.count} 项`;
      renderPickerEntries();
    } catch (e) {
      $("bm-list").innerHTML = `<div class="empty">${esc(e.message)}</div>`;
    }
  }
  function renderPickerEntries() {
    const q = $("bm-filter").value.trim().toLowerCase();
    const list = state.picker.entries.filter((e) => !q || e.name.toLowerCase().includes(q));
    if (!list.length) { $("bm-list").innerHTML = `<div class="empty">目录为空或无匹配项</div>`; return; }
    const allowPickDir = state.picker.kind !== "file";
    $("bm-list").innerHTML = list.map((e, i) => {
      if (e.is_dir) {
        const pickBtn = allowPickDir ? `<button class="btn sm primary" data-pselect-dir="${i}">选此目录</button>` : "";
        return `<div class="picker-item dir" data-pidx="${i}"><span>📁 ${esc(e.name)}</span><span style="display:flex;gap:8px;align-items:center;"><span class="muted">进入</span>${pickBtn}</span></div>`;
      }
      return `<div class="picker-item" data-pidx="${i}"><span>📄 ${esc(e.name)}</span><span class="muted">${e.size_kb} KB</span></div>`;
    }).join("");
    $("bm-list").querySelectorAll("[data-pselect-dir]").forEach((btn) => btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const entry = list[Number(btn.dataset.pselectDir)];
      if (entry) applyPickerSelection(entry.rel_path);
    }));
    $("bm-list").querySelectorAll(".picker-item").forEach((el) => el.addEventListener("click", () => {
      const entry = list[Number(el.dataset.pidx)];
      if (entry.is_dir) { state.picker.relPath = entry.rel_path; $("bm-filter").value = ""; loadPickerDir(); }
      else { applyPickerSelection(entry.rel_path); }
    }));
  }
  function applyPickerSelection(relPath) {
    const p = state.picker;
    if (typeof p.onPick === "function") {
      p.onPick(p.rootIdx, relPath);
    } else {
      if (p.rootInputId && $(p.rootInputId)) $(p.rootInputId).value = String(p.rootIdx);
      if (p.targetInputId && $(p.targetInputId)) $(p.targetInputId).value = relPath;
    }
    $("browse-modal").classList.remove("open");
  }
  window.VRK_PICK_DIR = (opts) => {
    const o = opts || {};
    const rIdx = Number(o.rootIdx || 0);
    state.picker = {
      rootInputId: null, targetInputId: null, kind: "dir", exts: "",
      rootIdx: rIdx, relPath: String(o.relPath || ""), parentPath: "", entries: [],
      onPick: o.onPick,
    };
    $("bm-root").value = String(rIdx);
    $("bm-title").textContent = o.title || "选择目录";
    $("bm-select-dir").style.display = "inline-flex";
    $("bm-filter").value = "";
    $("browse-modal").classList.add("open");
    loadPickerDir();
  };
  if ($("bm-mkdir")) $("bm-mkdir").addEventListener("click", async () => {
    const nm = prompt("在当前目录下新建文件夹名称：");
    if (!nm || !nm.trim()) return;
    try {
      await apiPost("/api/actions/fs/mkdir", { root_idx: state.picker.rootIdx, parent_path: state.picker.relPath, name: nm.trim() });
      toast("已创建文件夹");
      loadPickerDir();
    } catch (e) { toast("创建失败: " + e.message); }
  });
  document.querySelectorAll("[data-pick-input]").forEach((btn) => btn.addEventListener("click", () => {
    const rootInputId = btn.dataset.pickRoot;
    const targetInputId = btn.dataset.pickInput;
    const rIdx = rootInputId && $(rootInputId) ? Number($(rootInputId).value || 0) : 0;
    state.picker = {
      rootInputId, targetInputId, kind: btn.dataset.pickKind || "all", exts: btn.dataset.pickExts || "",
      rootIdx: rIdx, relPath: "", parentPath: "", entries: [],
    };
    $("bm-root").value = String(rIdx);
    $("bm-title").textContent = state.picker.kind === "dir" ? "选择目录" : (state.picker.kind === "file" ? "选择文件" : "选择目录或文件");
    $("bm-select-dir").style.display = state.picker.kind === "file" ? "none" : "inline-flex";
    $("bm-filter").value = "";
    $("browse-modal").classList.add("open");
    loadPickerDir();
  }));
  $("bm-root").addEventListener("change", () => { state.picker.rootIdx = Number($("bm-root").value); state.picker.relPath = ""; loadPickerDir(); });
  $("bm-up").addEventListener("click", () => { state.picker.relPath = state.picker.parentPath || ""; loadPickerDir(); });
  $("bm-filter").addEventListener("input", renderPickerEntries);
  $("bm-select-dir").addEventListener("click", () => applyPickerSelection(state.picker.relPath));
  $("bm-close").addEventListener("click", () => $("browse-modal").classList.remove("open"));
  $("bm-cancel").addEventListener("click", () => $("browse-modal").classList.remove("open"));

  // Dynamic QC
  $("btn-qc-run").addEventListener("click", async () => {
    const btn = $("btn-qc-run"); btn.disabled = true;
    $("qc-result").style.display = "none";
    $("qc-status").innerHTML = `<div class="status-banner"><span class="spinner"></span> 正在提交质检任务...</div>`;
    try {
      const res = await apiPost("/api/actions/qc", {
        pred_root_idx: $("qc-pred-root").value, pred_dir: $("qc-pred-dir").value.trim(),
        baseline_root_idx: $("qc-base-root").value, baseline_dir: $("qc-base-dir").value.trim(),
        gt_root_idx: $("qc-gt-root").value, gt_dir: $("qc-gt-dir").value.trim(),
        task: $("qc-task").value, modality: $("qc-modality").value,
        top_k: Number($("qc-topk").value || 8), ev: Number($("qc-ev").value || 0),
        label_pred: $("qc-label-pred").value, label_baseline: $("qc-label-base").value, build_html: true,
      });
      renderCli("qc-cli", res.cli_cmd);
      pollQcJob(res.job.id);
    } catch (e) {
      $("qc-status").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`;
      btn.disabled = false;
    }
  });
  function pollQcJob(jobId) {
    clearTimeout(state.qcPollTimer);
    const tick = async () => {
      try {
        const job = await apiGet(`/api/jobs/${encodeURIComponent(jobId)}`);
        if (job.status === "running") {
          $("qc-status").innerHTML = `<div class="status-banner"><span class="spinner"></span> 任务 <code>${esc(job.id)}</code> 运行中：${esc(job.label)}</div>`;
          state.qcPollTimer = setTimeout(tick, 1200);
          return;
        }
        $("btn-qc-run").disabled = false;
        if (job.status === "error") {
          $("qc-status").innerHTML = `<div class="status-banner error">失败: ${esc(job.error)}</div>`;
          return;
        }
        $("qc-status").innerHTML = `<div class="status-banner ok">已完成 (${job.duration_sec}s) · 共评估 ${job.result.num_samples} 样本</div>`;
        renderQcResult(job.result);
      } catch (e) {
        $("btn-qc-run").disabled = false;
        $("qc-status").innerHTML = `<div class="status-banner error">轮询失败: ${esc(e.message)}</div>`;
      }
    };
    tick();
  }
  function renderQcResult(rep) {
    const box = $("qc-result"); box.style.display = "block";
    const metrics = Object.entries(rep.aggregate_metrics || {}).map(([k, st]) => `<div class="metric-chip"><span class="muted">${esc(k)}</span><strong>${Number(st.mean).toFixed(4)}</strong><span class="muted">p10 ${Number(st.p10).toFixed(3)}</span></div>`).join("");
    const list = rep.baseline_dir ? (rep.worst_regressions || []) : (rep.worst_samples || []);
    const rows = list.map((r) => `<tr><td class="mono">${esc(r.sample_id)}</td><td class="mono">${Number(r.anomaly_score).toFixed(2)}</td><td class="mono">${Number(r.regression_score) >= 0 ? "+" : ""}${Number(r.regression_score).toFixed(3)}</td><td>${(r.diagnostics||[]).map((d)=>`<span class="pill warn">${esc(d.code)}</span>`).join(" ")||"-"}</td></tr>`).join("");
    const btns = [
      rep.inspector_url ? `<a class="btn primary" href="${esc(rep.inspector_url)}" target="_blank" rel="noopener">打开交互式检视网页</a>` : "",
      rep.summary_url ? `<a class="btn" href="${esc(rep.summary_url)}" target="_blank" rel="noopener">查看 qc_summary.md</a>` : "",
      rep.report_url ? `<a class="btn" href="${esc(rep.report_url)}" target="_blank" rel="noopener">查看 qc_report.json</a>` : "",
    ].join(" ");
    box.innerHTML = `<h3><span>质检结果 (${esc(rep.task)})</span><span>${btns}</span></h3><div class="metric-chips">${metrics || '<span class="muted">无聚合指标</span>'}</div><div class="table-wrap"><table><thead><tr><th>样本</th><th>异常分</th><th>回归分</th><th>诊断标签</th></tr></thead><tbody>${rows || '<tr><td colspan="4" class="empty">无记录</td></tr>'}</tbody></table></div>`;
  }

  // Passport
  $("btn-pp-create").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/actions/passport/create", {
        root_idx: $("pp-root").value, dataset_dir: $("pp-dir").value.trim(),
        modality: $("pp-modality").value, bayer: $("pp-bayer").value.trim(), lsc: $("pp-lsc").value,
        black_level: $("pp-blc").value, white_level: $("pp-wl").value,
      });
      renderCli("pp-cli", res.cli_cmd);
      const pp = res.passport;
      $("pp-result").innerHTML = `<div class="status-banner ok">已写入 <code>passport.json</code> · ${esc(pp.dataset_name)} · SHA <code>${esc((pp.manifest_sha256||"").slice(0,12))}</code> ${res.passport_url?`<a class="btn sm" href="${esc(res.passport_url)}" target="_blank">查看 JSON</a>`:""}</div><pre class="log-box">${esc(JSON.stringify(pp, null, 2))}</pre>`;
    } catch (e) { $("pp-result").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });
  $("btn-pp-verify").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/actions/passport/verify", {
        root_idx: $("pp-root").value, dataset_dir: $("pp-dir").value.trim(),
        ref_root_idx: $("pp-ref-root").value, ref_passport: $("pp-ref").value.trim(),
        exposure_drift: Number($("pp-drift").value || 1.8),
      });
      renderCli("pp-cli", res.cli_cmd);
      const r = res.result;
      const errs = (r.errors||[]).map((x)=>`<div><span class="pill crit">ERROR</span> ${esc(x)}</div>`).join("");
      const warns = (r.warnings||[]).map((x)=>`<div><span class="pill warn">WARN</span> ${esc(x)}</div>`).join("");
      $("pp-result").innerHTML = `<div class="status-banner ${r.ok?"ok":"error"}"><strong>${r.ok?"PASS 口径一致":"FAIL 口径冲突"}</strong> · ${esc(r.dataset_name)} · SHA <code>${esc((r.manifest_sha256||"").slice(0,12))}</code>${errs}${warns}</div>`;
    } catch (e) { $("pp-result").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });

  // Ledger
  function renderLedger(data) {
    state.lastLedgerMd = data.markdown || "";
    const recs = data.records || [];
    if (!recs.length) { $("ld-result").innerHTML = `<div class="empty">${esc(data.exists===false?"账本尚不存在，新增首条记录即可自动创建":"暂无匹配记录")}</div>`; return; }
    const rows = recs.map((r) => {
      const m = Object.entries(r.metrics||{}).map(([k,v])=>`${esc(k)}=${esc(v)}`).join(", ");
      return `<tr><td style="font-weight:600;">${esc(r.name)}</td><td class="mono">${esc(r.task||"-")}</td><td>${esc(r.paper_ref||"-")}</td><td class="mono" style="font-size:11.5px;">${m||"-"}</td><td class="muted">${esc(r.notes||"")}</td></tr>`;
    }).join("");
    $("ld-result").innerHTML = `<div class="table-wrap"><table><thead><tr><th>实验</th><th>任务</th><th>Paper Ref</th><th>指标</th><th>备注</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }
  $("btn-ld-load").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/actions/ledger/load", {
        root_idx: $("ld-root").value, ledger_path: $("ld-path").value.trim(),
        task: $("ld-filter-task").value.trim(), paper_ref: $("ld-filter-ref").value.trim(),
      });
      renderCli("ld-cli", res.cli_cmd); renderLedger(res);
    } catch (e) { $("ld-result").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });
  $("btn-ld-add").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/actions/ledger/add", {
        root_idx: $("ld-root").value, ledger_path: $("ld-path").value.trim(),
        name: $("ld-add-name").value.trim(), task: $("ld-add-task").value.trim(),
        paper_ref: $("ld-add-ref").value.trim(), metrics: $("ld-add-metrics").value.trim(),
        notes: $("ld-add-notes").value.trim(),
      });
      renderCli("ld-cli", res.cli_cmd); renderLedger(res); toast("已写入账本记录");
    } catch (e) { $("ld-result").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });
  $("btn-ld-copy-md").addEventListener("click", () => state.lastLedgerMd ? copyText(state.lastLedgerMd) : toast("请先加载账本"));

  // Paper: TeX Lint
  function renderTexlint() {
    const rep = state.lastTexlintReport; if (!rep) return;
    const f = state.lastTexlintFilter;
    const items = (rep.findings || []).filter((x) => f === "all" || x.severity === f);
    const pills = ["all","error","warn","info"].map((k) => `<button class="filter-pill ${f===k?"active":""}" data-tlf="${k}">${k.toUpperCase()} (${k==="all"?rep.findings.length:(rep.findings||[]).filter((x)=>x.severity===k).length})</button>`).join("");
    const rows = items.map((x) => `<tr><td><span class="pill ${esc(x.severity)}">${esc(x.severity)}</span></td><td class="mono">${esc(x.code)}</td><td class="mono">${esc(x.file)}${x.line?":"+x.line:""}</td><td>${esc(x.message)}</td></tr>`).join("");
    $("tl-result").innerHTML = `<div class="status-banner ${rep.ok?"ok":"error"}"><strong>${rep.ok?"PASS":"FAIL"}</strong> · errors=${rep.errors} warnings=${rep.warnings} infos=${rep.infos}</div><div class="filter-pills">${pills}</div><div class="table-wrap"><table><thead><tr><th>级别</th><th>规则</th><th>位置</th><th>说明</th></tr></thead><tbody>${rows||'<tr><td colspan="4" class="empty">无匹配问题</td></tr>'}</tbody></table></div>`;
    $("tl-result").querySelectorAll("[data-tlf]").forEach((b) => b.addEventListener("click", () => { state.lastTexlintFilter = b.dataset.tlf; renderTexlint(); }));
  }
  $("btn-tl-run").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/actions/paper/texlint", {
        root_idx: $("tl-root").value, target: $("tl-target").value.trim(),
        max_pages: $("tl-max-pages").value,
      });
      state.lastTexlintReport = res.report; state.lastTexlintMd = res.markdown || ""; state.lastTexlintFilter = "all";
      renderCli("tl-cli", res.cli_cmd); renderTexlint();
    } catch (e) { $("tl-result").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });
  $("btn-tl-copy-md").addEventListener("click", () => state.lastTexlintMd ? copyText(state.lastTexlintMd) : toast("请先运行机审"));

  // Paper: Fig Lint
  $("btn-fl-run").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/actions/paper/figlint", {
        root_idx: $("fl-root").value, target: $("fl-target").value.trim(),
        tex_root_idx: $("fl-tex-root").value, tex_dir: $("fl-tex-dir").value.trim(),
        min_font_pt: Number($("fl-min-font").value || 7), max_whitespace: Number($("fl-max-ws").value || 0.48),
      });
      renderCli("fl-cli", res.cli_cmd);
      const r = res.report;
      const rows = (r.findings||[]).map((f)=>`<tr><td><span class="pill ${esc(f.severity)}">${esc(f.severity)}</span></td><td class="mono">${esc(f.code)}</td><td>${esc(f.message)}</td></tr>`).join("");
      const prev = res.preview_url ? `<div class="fig-preview"><img src="${esc(res.preview_url)}" alt="preview"></div>` : `<div class="empty">无预览</div>`;
      $("fl-result").innerHTML = `<div class="status-banner ${r.ok?"ok":"error"}"><strong>${r.ok?"PASS":"FAIL"}</strong> · ${esc(r.kind)} ${r.width}×${r.height} · 留白比例 ${(r.whitespace_ratio*100).toFixed(1)}% · errors=${r.errors} warnings=${r.warnings}</div><div class="grid-2">${prev}<div class="table-wrap"><table><thead><tr><th>级别</th><th>规则</th><th>说明</th></tr></thead><tbody>${rows||'<tr><td colspan="3" class="empty">未发现问题</td></tr>'}</tbody></table></div></div>`;
    } catch (e) { $("fl-result").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });

  // Paper: Slides
  $("btn-sl-sample").addEventListener("click", () => {
    $("sl-md").value = `# Lab532 周报示例\n- **本周进展**：完成 v0.5 可视化工作台\n- 零外网 CDN · 单端口复用 · 支持打印转 PDF\n---\n# 定量对比\n| 方法 | PSNR | SSIM |\n| --- | --- | --- |\n| Baseline | 30.8 | 0.912 |\n| **Ours** | **32.4** | **0.948** |\n> 演讲备注：重点说明 RAW 线性域对齐带来的增益。`;
  });
  $("btn-sl-build").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/actions/paper/slides", {
        root_idx: $("sl-root").value, title: $("sl-title").value.trim(),
        out_path: $("sl-out").value.trim(), markdown_text: $("sl-md").value,
        embed_images: $("sl-embed").checked,
      });
      renderCli("sl-cli", res.cli_cmd);
      $("sl-result").innerHTML = `<div class="status-banner ok">已生成 ${res.slide_count} 页幻灯片：<code>${esc(res.out_rel_path)}</code> ${res.preview_url?`<a class="btn primary sm" href="${esc(res.preview_url)}" target="_blank" rel="noopener">新标签打开预览</a>`:""}</div>`;
    } catch (e) { $("sl-result").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });

  // Paper: BenchCard
  $("btn-bn-run").addEventListener("click", async () => {
    const rawPaths = $("bn-path").value.split(",").map((s)=>s.trim()).filter(Boolean);
    const items = rawPaths.map((p) => ({ root_idx: Number($("bn-root").value || 0), path: p }));
    try {
      const res = await apiPost("/api/actions/paper/bench_compare", { items });
      state.lastBenchMd = res.markdown || ""; renderCli("bn-cli", res.cli_cmd);
      const cards = res.cards || [];
      const mkeys = Array.from(new Set(cards.flatMap((c) => Object.keys(c.metrics||{})))).sort();
      const ths = ["Model","Task","Params(M)","MACs(G)","Latency(ms)","FPS","VRAM(MB)",...mkeys].map((h)=>`<th>${esc(h)}</th>`).join("");
      const trs = cards.map((c) => `<tr><td style="font-weight:600;">${esc(c.name)}</td><td>${esc(c.task||"-")}</td><td class="mono">${c.params_m??"-"}</td><td class="mono">${c.macs_g??"-"}</td><td class="mono">${c.latency_ms??"-"}</td><td class="mono">${c.fps??"-"}</td><td class="mono">${c.peak_vram_mb??"-"}</td>${mkeys.map((k)=>`<td class="mono">${c.metrics?.[k]??"-"}</td>`).join("")}</tr>`).join("");
      $("bn-result").innerHTML = `<div class="table-wrap"><table><thead><tr>${ths}</tr></thead><tbody>${trs||'<tr><td colspan="7" class="empty">无 BenchCard</td></tr>'}</tbody></table></div>`;
    } catch (e) { $("bn-result").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });
  $("btn-bn-copy-md").addEventListener("click", () => state.lastBenchMd ? copyText(state.lastBenchMd) : toast("请先生成对比表"));

  // Repo Check
  $("btn-chk-run").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/actions/check_repo", {
        root_idx: $("chk-root").value, path: $("chk-path").value.trim(),
        max_mb: Number($("chk-max-mb").value || 5),
      });
      renderCli("chk-cli", res.cli_cmd);
      const r = res.report;
      const rows = (r.findings||[]).map((f)=>`<tr><td><span class="pill ${esc(f.severity)}">${esc(f.severity)}</span></td><td class="mono">${esc(f.kind)}</td><td class="mono">${esc(f.file)}${f.line?":"+f.line:""}</td><td>${esc(f.detail)}</td></tr>`).join("");
      $("chk-result").innerHTML = `<div class="status-banner ${r.ok?"ok":"error"}"><strong>${r.ok?"PASS":"FAIL"}</strong> · 已扫描 ${r.files_scanned} 个文件 · errors=${r.errors} warnings=${r.warnings}</div>${rows?`<div class="table-wrap"><table><thead><tr><th>级别</th><th>类型</th><th>文件</th><th>详情</th></tr></thead><tbody>${rows}</tbody></table></div>`:""}`;
    } catch (e) { $("chk-result").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });

  // Built-in Help Guide & Contextual Slide-Over Sheet
  const HELP_DOCS = Array.isArray(window.VRK_HELP_DOCS) ? window.VRK_HELP_DOCS : [];
  function renderHelpSectionHtml(doc, includeJump) {
    const stepsHtml = (doc.steps || []).map((s) => `<li>${esc(s)}</li>`).join("");
    const ctrlRows = (doc.controls || []).map((c) => (
      `<tr><td class="mono" style="font-weight:600;white-space:nowrap;">${esc(c.name)}</td>` +
      `<td><span class="control-kind">${esc(c.kind || "")}</span></td>` +
      `<td>${esc(c.meaning)}</td></tr>`
    )).join("");
    const tipsHtml = (doc.tips && doc.tips.length)
      ? `<div class="help-tips"><strong>使用提示</strong><ul>${doc.tips.map((t) => `<li>${esc(t)}</li>`).join("")}</ul></div>`
      : "";
    const jumpBtn = (includeJump && doc.id !== "general")
      ? `<button class="btn sm primary" data-help-jump="${esc(doc.id)}">前往此模块 →</button>`
      : "";
    return (
      `<article class="card help-card" id="help-sec-${esc(doc.id)}">` +
      `<div class="help-card-head"><div><span class="badge">${esc(doc.group)}</span> ` +
      `<h3 class="help-card-title" style="display:inline;margin-left:6px;">${esc(doc.title)}</h3></div>${jumpBtn}</div>` +
      `<p class="help-summary">${esc(doc.summary)}</p>` +
      (stepsHtml ? `<div class="help-subhead">怎么使用</div><ol class="help-steps">${stepsHtml}</ol>` : "") +
      (ctrlRows ? `<div class="help-subhead">按钮与控件说明</div><div class="table-wrap"><table><thead><tr><th>控件</th><th>类型</th><th>作用与说明</th></tr></thead><tbody>${ctrlRows}</tbody></table></div>` : "") +
      tipsHtml +
      `</article>`
    );
  }
  function renderHelpGuide(query) {
    const toc = $("help-toc"), box = $("help-content");
    if (!toc || !box) return;
    const q = String(query || "").trim().toLowerCase();
    const matched = HELP_DOCS.filter((d) => {
      if (!q) return true;
      const hay = [
        d.title, d.group, d.summary,
        ...(d.steps || []),
        ...(d.tips || []),
        ...(d.controls || []).flatMap((c) => [c.name, c.kind, c.meaning]),
      ].join(" ").toLowerCase();
      return hay.includes(q);
    });
    toc.innerHTML = HELP_DOCS.map((d) => `<button class="help-toc-btn" data-help-scroll="${esc(d.id)}">${esc(d.title)}</button>`).join("");
    toc.querySelectorAll("[data-help-scroll]").forEach((b) => b.addEventListener("click", () => {
      if ($("help-search").value.trim()) { $("help-search").value = ""; renderHelpGuide(""); }
      const target = document.getElementById("help-sec-" + b.dataset.helpScroll);
      if (target) target.scrollIntoView({ behavior:"smooth", block:"start" });
    }));
    box.innerHTML = matched.length
      ? matched.map((d) => renderHelpSectionHtml(d, true)).join("")
      : `<div class="card empty">未找到与 “${esc(query)}” 匹配的说明，试试搜 EV、LSC、LaTeX、R0 或 EMA。</div>`;
    box.querySelectorAll("[data-help-jump]").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.helpJump)));
  }
  function openContextHelp(tabId) {
    const key = (tabId && tabId !== "help") ? tabId : "general";
    const doc = HELP_DOCS.find((d) => d.id === key) || HELP_DOCS[0];
    if (!doc) return;
    $("hd-title").textContent = `本页说明 · ${doc.title}`;
    const generalDoc = key !== "general" ? HELP_DOCS.find((d) => d.id === "general") : null;
    $("hd-body").innerHTML = renderHelpSectionHtml(doc, false) + (generalDoc ? renderHelpSectionHtml(generalDoc, false) : "");
    $("help-backdrop").classList.add("open");
  }
  function closeContextHelp() { $("help-backdrop").classList.remove("open"); }
  $("btn-help").addEventListener("click", () => openContextHelp(state.activeTab));
  $("hd-close").addEventListener("click", closeContextHelp);
  $("hd-open-full").addEventListener("click", () => { closeContextHelp(); switchTab("help"); });
  $("help-backdrop").addEventListener("click", (ev) => { if (ev.target === $("help-backdrop")) closeContextHelp(); });
  $("help-search").addEventListener("input", () => renderHelpGuide($("help-search").value));
  $("btn-help-clear").addEventListener("click", () => { $("help-search").value = ""; renderHelpGuide(""); });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      if ($("prefs-backdrop").classList.contains("open")) { closePrefs(); return; }
      if ($("help-backdrop").classList.contains("open")) { closeContextHelp(); return; }
    }
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "b" && !ev.altKey) {
      ev.preventDefault();
      applyPrefs({ ...uiPrefs, sidebarCollapsed:!uiPrefs.sidebarCollapsed }); savePrefs();
      return;
    }
    if (["INPUT","SELECT","TEXTAREA"].includes(ev.target.tagName)) return;
    if (ev.key === "?") {
      ev.preventDefault();
      if ($("help-backdrop").classList.contains("open")) closeContextHelp();
      else openContextHelp(state.activeTab);
    }
  });
  renderHelpGuide("");

  $("btn-copy-ssh").addEventListener("click", () => copyText($("ssh-hint").textContent));
  $("btn-refresh").addEventListener("click", () => { loadOverview(); if (state.activeTab === "curves") fetchSelectedMetrics(); });
  setInterval(() => { if ($("auto-refresh").checked) loadOverview(); }, 10000);
  // Expose minimal hooks for control_center.js & productivity.js
  window.VRK_STATE = state;
  window.VRK_SWITCH_TAB = switchTab;
  window.VRK_LOAD_OVERVIEW = loadOverview;
  window.VRK_LOAD_HTML = loadHtmlFiles;
  window.VRK_RENDER_VIS_DIRS = renderVisDirOptions;
  window.VRK_OPEN_LOG_TAIL = openLogTail;
  window.VRK_OPEN_TMUX_PANE = openTmuxPane;
  window.VRK_LOAD_AB_PAIRS = loadAbPairs;
  window.VRK_SET_AB_DIR = setAbDir;
  window.VRK_SET_AB_MODE = setAbMode;
  window.VRK_APPLY_AB_VIEW = applyAbView;
  window.VRK_LOAD_VIS_DIRS = loadVisDirs;
  window.VRK_OPEN_CURVE = (id) => { state.selectedRuns.add(id); switchTab("curves"); renderCurveRunPicker(state.overview.experiments); fetchSelectedMetrics(); };
  window.VRK_HOOKS = { COLORS, apiGet, apiPost, toast, esc, fmtNum, fmtTime, emaSmooth, fetchSelectedMetrics, renderCurves, renderCurveRunPicker, loadOverview, renderHtmlTable, renderVisDirOptions };

  loadOverview();
  loadPlugins();
})();
