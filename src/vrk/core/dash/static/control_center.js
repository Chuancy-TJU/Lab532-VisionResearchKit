/* Lab532-VisionResearchKit v0.6.0 · Control Center extensions for `vrk dash`.
 * Keeps `app.js` clean while adding:
 * - Experiment filtering, grouping, star/tags/notes, detail sheet, config diff, disk slimmer, ledger push
 * - Guarded tmux Ctrl+C / kill actions
 * - HTML Hub filtering, grouping, batch archive/trash, rename/meta
 * - A/B offline HTML export & hide archived/deprecated toggle
 * - File Organizer tab (mkdir, rename, batch move, preview, trash)
 * - Recycle Bin slide-over sheet (restore / double-confirm purge)
 */
(() => {
  const cc = {
    expFilter: localStorage.getItem("vrk_exp_filter") || "all",
    expTag: "",
    expSearch: "",
    expGroup: localStorage.getItem("vrk_exp_group") !== "0",
    expPinRunning: localStorage.getItem("vrk_exp_pin_run") !== "0",
    expSelected: new Set(),
    htmlFilter: "all",
    htmlGroup: localStorage.getItem("vrk_html_group") !== "0",
    htmlFoldScenes: localStorage.getItem("vrk_html_fold") !== "0",
    htmlSelected: new Set(),
    fmRoot: 0,
    fmPath: "",
    fmParent: "",
    fmType: "all",
    fmEntries: [],
    fmSelected: new Set(),
    activeTmux: null,
    metaCtx: null,
    activeExp: null,
    exportPollTimer: null,
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  const fmtTime = (ts) => ts ? new Date(ts * 1000).toLocaleString("zh-CN", { hour12:false }) : "-";
  const fmtSizeMb = (mb) => mb >= 1024 ? `${(mb / 1024).toFixed(2)} GB` : `${Number(mb || 0).toFixed(1)} MB`;
  const fmtNum = (v) => { if (v == null) return "-"; if (typeof v === "string") return v; if (v === 0) return "0"; return (Math.abs(v) >= 100 || Math.abs(v) < 0.001) ? v.toExponential(2) : Number(v).toPrecision(4); };

  function toast(msg) {
    const el = $("toast"); if (!el) return;
    el.textContent = msg; el.classList.add("show");
    clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("show"), 2000);
  }
  async function apiGet(url) {
    const res = await fetch(url, { cache:"no-store" });
    const data = await res.json().catch(() => ({ error:`HTTP ${res.status}` }));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }
  async function apiPost(url, body) {
    const res = await fetch(url, { method:"POST", headers:{ "Content-Type":"application/json" }, body:JSON.stringify(body || {}) });
    const data = await res.json().catch(() => ({ error:`HTTP ${res.status}` }));
    if (!res.ok) { const e = new Error(data.error || `HTTP ${res.status}`); e.status = res.status; e.data = data; throw e; }
    return data;
  }
  function updateTrashBadge(count) {
    const el = $("trash-badge"); if (el) el.textContent = String(count ?? 0);
  }
  function renderMetaChips(meta) {
    if (!meta) return "";
    const cat = meta.category === "deprecated" ? `<span class="cat-chip deprecated">已废弃</span>`
      : (meta.category === "archived" ? `<span class="cat-chip archived">已归档</span>` : "");
    const tags = (meta.tags || []).map((t) => `<span class="tag-chip">#${esc(t)}</span>`).join("");
    const note = meta.notes ? `<div class="muted" style="font-size:var(--text-caption);margin-top:2px;">${esc(meta.notes.slice(0, 80))}${meta.notes.length > 80 ? "…" : ""}</div>` : "";
    return `${cat}${tags ? `<div>${tags}</div>` : ""}${note}`;
  }
  function dirOf(relPath) {
    const idx = String(relPath || "").lastIndexOf("/");
    return idx >= 0 ? relPath.slice(0, idx) : "/";
  }

  // ---------- Shared Metadata Editor Modal ----------
  function openMetaModal(ctx) {
    cc.metaCtx = ctx;
    const m = ctx.meta || {};
    $("meta-title").textContent = `标注与归类 · ${ctx.label || ""}`;
    $("meta-path-label").textContent = `R${ctx.rootIdx}: /${ctx.relPath}`;
    $("meta-alias").value = m.alias || "";
    $("meta-category").value = m.category || "";
    $("meta-starred").checked = Boolean(m.starred);
    $("meta-tags").value = (m.tags || []).join(", ");
    $("meta-notes").value = m.notes || "";
    $("meta-backdrop").classList.add("open");
  }
  function closeMetaModal() { $("meta-backdrop").classList.remove("open"); cc.metaCtx = null; }
  $("meta-close").addEventListener("click", closeMetaModal);
  $("meta-cancel").addEventListener("click", closeMetaModal);
  $("meta-backdrop").addEventListener("click", (ev) => { if (ev.target === $("meta-backdrop")) closeMetaModal(); });
  $("meta-save").addEventListener("click", async () => {
    if (!cc.metaCtx) return;
    try {
      const res = await apiPost("/api/actions/meta/update", {
        root_idx: cc.metaCtx.rootIdx,
        rel_path: cc.metaCtx.relPath,
        alias: $("meta-alias").value.trim(),
        category: $("meta-category").value,
        starred: $("meta-starred").checked,
        tags: $("meta-tags").value,
        notes: $("meta-notes").value.trim(),
      });
      const cb = cc.metaCtx.onSaved;
      closeMetaModal();
      toast("已保存标注");
      if (cb) cb(res.meta);
    } catch (e) { toast("保存失败: " + e.message); }
  });

  async function toggleStar(rootIdx, relPath, curStarred, onDone) {
    try {
      const res = await apiPost("/api/actions/meta/update", { root_idx: rootIdx, rel_path: relPath, starred: !curStarred });
      if (onDone) onDone(res.meta);
    } catch (e) { toast("操作失败: " + e.message); }
  }

  // ---------- Recycle Bin ----------
  async function openTrash() {
    $("trash-backdrop").classList.add("open");
    await refreshTrash();
  }
  async function refreshTrash() {
    $("trash-body").innerHTML = `<div class="empty"><span class="spinner"></span> 读取回收站...</div>`;
    try {
      const res = await apiPost("/api/actions/trash/list", {});
      updateTrashBadge(res.count);
      const items = res.items || [];
      if (!items.length) {
        $("trash-body").innerHTML = `<div class="empty">回收站为空（删除的文件会暂存在各根目录下的 <code>.vrk_trash/</code>，可随时还原）。</div>`;
        return;
      }
      const rows = items.map((it) => (
        `<tr>` +
        `<td><strong>${it.is_dir ? "📁 " : "📄 "}${esc(it.name)}</strong><div class="muted mono" style="font-size:var(--text-caption);">R${it.root_idx}: ${esc(it.orig_rel_path)}${it.assets_orig_rel_path ? " (+assets)" : ""}</div></td>` +
        `<td class="mono">${fmtSizeMb(it.size_mb)}</td>` +
        `<td class="mono muted" style="font-size:var(--text-caption);">${esc(fmtTime(it.deleted_at))}</td>` +
        `<td style="white-space:nowrap;"><button class="btn sm ok" data-tr-res="${esc(it.id)}" data-tr-root="${it.root_idx}">还原</button> <button class="btn sm danger" data-tr-del="${esc(it.id)}" data-tr-root="${it.root_idx}" data-tr-name="${esc(it.name)}">彻底删除</button></td>` +
        `</tr>`
      )).join("");
      $("trash-body").innerHTML = (
        `<div class="status-banner">共 <strong>${res.count}</strong> 项 · 占用 <strong>${fmtSizeMb(res.total_mb)}</strong>（存于各数据根目录 <code>.vrk_trash/</code>，不占系统盘）</div>` +
        `<div class="table-wrap"><table><thead><tr><th>原位置</th><th>大小</th><th>删除时间</th><th>操作</th></tr></thead><tbody>${rows}</tbody></table></div>`
      );
      $("trash-body").querySelectorAll("[data-tr-res]").forEach((b) => b.addEventListener("click", async () => {
        try {
          const r = await apiPost("/api/actions/trash/restore", { root_idx: Number(b.dataset.trRoot), id: b.dataset.trRes });
          updateTrashBadge(r.trash_count); toast("已还原到原路径");
          refreshTrash(); refreshAllViews();
        } catch (e) { toast("还原失败: " + e.message); }
      }));
      $("trash-body").querySelectorAll("[data-tr-del]").forEach((b) => b.addEventListener("click", async () => {
        if (!confirm(`确定永久删除「${b.dataset.trName}」？此操作无法恢复。`)) return;
        try {
          const r = await apiPost("/api/actions/trash/purge", { root_idx: Number(b.dataset.trRoot), id: b.dataset.trDel, confirm: true });
          updateTrashBadge(r.trash_count); toast(`已释放 ${fmtSizeMb(r.freed_mb)}`); refreshTrash();
        } catch (e) { toast("删除失败: " + e.message); }
      }));
    } catch (e) { $("trash-body").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  }
  $("btn-trash").addEventListener("click", openTrash);
  $("trash-close").addEventListener("click", () => $("trash-backdrop").classList.remove("open"));
  $("trash-backdrop").addEventListener("click", (ev) => { if (ev.target === $("trash-backdrop")) $("trash-backdrop").classList.remove("open"); });
  $("btn-trash-empty").addEventListener("click", async () => {
    const typed = prompt("请输入 EMPTY 以永久清空所有监控根目录下的回收站（无法恢复）：");
    if (typed !== "EMPTY") return;
    try {
      const r = await apiPost("/api/actions/trash/purge", { confirm: true });
      updateTrashBadge(r.trash_count); toast(`已清空 ${r.purged} 项，释放 ${fmtSizeMb(r.freed_mb)}`); refreshTrash();
    } catch (e) { toast("清空失败: " + e.message); }
  });

  // ---------- Preview Modal ----------
  async function openPreview(rootIdx, relPath) {
    $("pv-title").textContent = `预览 · ${relPath}`;
    $("pv-body").innerHTML = `<div class="empty"><span class="spinner"></span> 加载预览...</div>`;
    $("preview-backdrop").classList.add("open");
    try {
      const res = await apiPost("/api/actions/fs/preview", { root_idx: rootIdx, rel_path: relPath });
      if (res.kind === "html") {
        $("pv-body").innerHTML = `<div class="status-banner ok">HTML 网页 (${res.size_kb} KB) <a class="btn primary sm" href="${esc(res.url)}" target="_blank" rel="noopener">新标签打开</a></div>`;
      } else if (res.kind === "image") {
        $("pv-body").innerHTML = `<div class="fig-preview"><img src="${esc(res.url)}" alt="${esc(res.name)}"></div><div class="muted mono" style="margin-top:8px;font-size:var(--text-caption);">${esc(res.name)} · ${res.size_kb} KB</div>`;
      } else if (res.kind === "text") {
        $("pv-body").innerHTML = `<div class="muted mono" style="font-size:var(--text-caption);margin-bottom:6px;">${esc(res.name)} · ${res.size_kb} KB${res.truncated ? "（仅显示前 128 KB）" : ""}</div><pre class="log-box" style="max-height:62vh;">${esc(res.content)}</pre>`;
      } else {
        $("pv-body").innerHTML = `<div class="empty">二进制文件（${res.size_kb} KB），暂不支持网页预览。</div>`;
      }
    } catch (e) { $("pv-body").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  }
  $("pv-close").addEventListener("click", () => $("preview-backdrop").classList.remove("open"));
  $("preview-backdrop").addEventListener("click", (ev) => { if (ev.target === $("preview-backdrop")) $("preview-backdrop").classList.remove("open"); });

  // ---------- Config Diff Modal ----------
  $("diff-close").addEventListener("click", () => $("diff-backdrop").classList.remove("open"));
  $("diff-backdrop").addEventListener("click", (ev) => { if (ev.target === $("diff-backdrop")) $("diff-backdrop").classList.remove("open"); });
  $("btn-exp-diff").addEventListener("click", async () => {
    const ids = Array.from(cc.expSelected);
    if (ids.length !== 2) return;
    const exps = (window.VRK_STATE?.overview?.experiments) || [];
    const ea = exps.find((x) => x.id === ids[0]);
    const eb = exps.find((x) => x.id === ids[1]);
    if (!ea || !eb) return;
    $("diff-title").textContent = `配置 Diff · ${ea.name} vs ${eb.name}`;
    $("diff-body").innerHTML = `<div class="empty"><span class="spinner"></span> 计算差异...</div>`;
    $("diff-backdrop").classList.add("open");
    try {
      const res = await apiPost("/api/actions/exp/diff", {
        root_a: ea.root_idx || 0, dir_a: ea.rel_dir,
        root_b: eb.root_idx || 0, dir_b: eb.rel_dir,
      });
      if (res.identical) {
        $("diff-body").innerHTML = `<div class="status-banner ok">两个配置文件（<code>${esc(res.file_a)}</code> 与 <code>${esc(res.file_b)}</code>）完全一致。</div>`;
        return;
      }
      const lines = res.lines.map((l) => `<div class="diff-line ${esc(l.kind)}">${esc(l.text)}</div>`).join("");
      $("diff-body").innerHTML = `<div class="muted mono" style="font-size:var(--text-caption);margin-bottom:8px;">${esc(res.file_a)} ↔ ${esc(res.file_b)}${res.truncated ? "（已截断前 2000 行）" : ""}</div><div class="diff-box">${lines}</div>`;
    } catch (e) { $("diff-body").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });

  // ---------- Experiment Detail Drawer ----------
  async function openExpDetail(exp) {
    cc.activeExp = exp;
    $("expd-title").textContent = `实验详情 · ${exp.meta?.alias || exp.name}`;
    $("expd-body").innerHTML = `<div class="empty"><span class="spinner"></span> 扫描配置与磁盘占用...</div>`;
    $("exp-backdrop").classList.add("open");
    try {
      const d = await apiPost("/api/actions/exp/detail", { root_idx: exp.root_idx || 0, rel_dir: exp.rel_dir });
      $("expd-title").textContent = `实验详情 · ${d.meta?.alias || d.name}`;
      const lockBadge = d.is_running ? `<span class="pill running">运行中（物理操作已锁定）</span>` : `<span class="pill idle">可整理</span>`;
      const cfgBlocks = (d.configs || []).length
        ? d.configs.map((c, i) => `<details ${i === 0 ? "open" : ""} style="margin-bottom:8px;"><summary class="mono" style="cursor:pointer;font-weight:600;">${esc(c.rel_path)}${c.truncated ? " (前 64KB)" : ""}</summary><pre class="log-box cfg-tab-pre" style="margin-top:6px;">${esc(c.content)}</pre></details>`).join("")
        : `<div class="muted">未发现 *.yml / *.yaml / *.json 配置文件</div>`;
      const visSubdirs = d.vis_subdirs || [];
      const visBtns = visSubdirs.slice(0, 12).map((v) =>
        `<button class="btn sm" data-exp-vis="${v.root_idx}::${esc(v.rel_dir)}">看图: ${esc(v.name)}</button>` +
        `<button class="btn sm ok" data-exp-lq="${v.root_idx}::${esc(v.rel_dir)}" title="将此结果目录放入 A 侧，与常用/自选 LQ 输入目录对比">vs LQ</button>`
      ).join(" ");
      const diskHtml = [
        ["总计", d.disk.total_mb], ["models", d.disk.models_mb],
        ["training_states", d.disk.training_states_mb], ["visualization", d.disk.visualization_mb], ["其它", d.disk.other_mb],
      ].map(([k, v]) => `<div class="metric-chip"><span class="muted">${esc(k)}</span><strong>${fmtSizeMb(v)}</strong></div>`).join("");
      const pruneList = (d.checkpoints.prune || []).slice(0, 20).map((f) => `<tr><td class="mono">${esc(f.rel_path)}</td><td class="mono">${fmtSizeMb(f.size_mb)}</td><td><span class="pill warn">${esc(f.reason)}</span></td></tr>`).join("");
      $("expd-body").innerHTML = (
        `<div class="controls-row">${lockBadge}<span class="muted mono" style="font-size:var(--text-caption);">R${d.root_idx}: ${esc(d.rel_dir)}</span></div>` +
        `<div class="controls-row">` +
        `<button class="btn sm primary" id="expd-btn-meta">编辑标注/标签</button>` +
        `<button class="btn sm ok" id="expd-btn-ledger">记入实验账本</button>` +
        `<button class="btn sm" id="expd-btn-fm">在文件整理中打开</button>` +
        `<button class="btn sm" id="expd-btn-rename" ${d.is_running ? "disabled" : ""}>重命名目录</button>` +
        `<button class="btn sm danger" id="expd-btn-trash" ${d.is_running ? "disabled" : ""}>移入回收站</button></div>` +
        `<div style="margin:6px 0 12px;">${renderMetaChips(d.meta)}</div>` +
        `<h4>可视化结果目录 (${visSubdirs.length})</h4>` +
        (visBtns ? `<div class="controls-row" style="margin-bottom:12px;">${visBtns}</div>` : `<div class="muted" style="margin-bottom:12px;">未发现可视化结果目录</div>`) +
        `<h4>磁盘占用明细</h4><div class="disk-breakdown">${diskHtml}</div>` +
        `<h4>磁盘瘦身助手（保留 latest / best，旧权重移入回收站）</h4>` +
        (d.checkpoints.prune.length
          ? `<div class="status-banner warn">发现 <strong>${d.checkpoints.prune.length}</strong> 个可清理文件，预计释放 <strong>${fmtSizeMb(d.checkpoints.reclaimable_mb)}</strong>。<button class="btn sm danger" id="expd-btn-slim" style="margin-left:8px;" ${d.is_running ? "disabled" : ""}>将旧权重移入回收站</button></div><div class="table-wrap" style="margin-bottom:12px;"><table><thead><tr><th>文件</th><th>大小</th><th>原因</th></tr></thead><tbody>${pruneList}</tbody></table></div>`
          : `<div class="status-banner ok">当前没有可清理的旧 checkpoint 或旧 training_state。</div>`) +
        `<h4>配置文件</h4>${cfgBlocks}`
      );
      $("expd-btn-meta").addEventListener("click", () => openMetaModal({
        rootIdx: d.root_idx, relPath: d.rel_dir, label: d.name, meta: d.meta,
        onSaved: () => { refreshOverview(); openExpDetail(exp); },
      }));
      $("expd-btn-fm").addEventListener("click", () => {
        $("exp-backdrop").classList.remove("open");
        if ($("fm-root")) $("fm-root").value = String(d.root_idx);
        cc.fmRoot = Number(d.root_idx);
        cc.fmPath = d.rel_dir || "";
        if (window.VRK_SWITCH_TAB) window.VRK_SWITCH_TAB("files");
        else loadFilesDir(false);
      });
      $("expd-btn-ledger").addEventListener("click", () => {
        if ($("ld-add-name")) $("ld-add-name").value = d.meta?.alias || d.name;
        if ($("ld-add-metrics")) {
          $("ld-add-metrics").value = Object.entries(exp.latest_metrics || {}).slice(0, 4).map(([k, v]) => `${k}=${v}`).join(" ");
        }
        if ($("ld-add-notes")) $("ld-add-notes").value = `R${d.root_idx}:${d.rel_dir}`;
        $("exp-backdrop").classList.remove("open");
        if (window.VRK_SWITCH_TAB) window.VRK_SWITCH_TAB("data");
        if ($("btn-ld-load")) $("btn-ld-load").click();
        toast("已预填到实验账本并加载历史记录");
      });
      $("expd-btn-rename").addEventListener("click", async () => {
        const nm = prompt("输入新的目录名（不会影响其它实验）：", d.name);
        if (!nm || nm.trim() === d.name) return;
        try {
          await apiPost("/api/actions/fs/rename", { root_idx: d.root_idx, rel_path: d.rel_dir, new_name: nm.trim() });
          toast("已重命名"); $("exp-backdrop").classList.remove("open"); refreshOverview();
        } catch (e) { toast("重命名失败: " + e.message); }
      });
      $("expd-btn-trash").addEventListener("click", async () => {
        if (!confirm(`确定将实验「${d.name}」移入回收站？（可在回收站还原）`)) return;
        try {
          const r = await apiPost("/api/actions/trash/move", { root_idx: d.root_idx, rel_path: d.rel_dir });
          updateTrashBadge(r.trash_count); toast("已移入回收站"); $("exp-backdrop").classList.remove("open"); refreshOverview();
        } catch (e) { toast("操作失败: " + e.message); }
      });
      const slimBtn = $("expd-btn-slim");
      if (slimBtn) slimBtn.addEventListener("click", async () => {
        if (!confirm(`将 ${d.checkpoints.prune.length} 个旧权重/状态文件（共 ${fmtSizeMb(d.checkpoints.reclaimable_mb)}）移入回收站？`)) return;
        try {
          const r = await apiPost("/api/actions/exp/slim", { root_idx: d.root_idx, rel_dir: d.rel_dir, dry_run: false });
          updateTrashBadge(r.trash_count); toast(`已清理 ${r.trashed_count} 个文件至回收站`); openExpDetail(exp);
        } catch (e) { toast("瘦身失败: " + e.message); }
      });
      $("expd-body").querySelectorAll("[data-exp-vis]").forEach((b) => b.addEventListener("click", () => {
        $("exp-backdrop").classList.remove("open");
        const [r, p] = b.dataset.expVis.split("::");
        if (window.VRK_UX?.openAbDir) window.VRK_UX.openAbDir("a", Number(r), p);
        toast("已切换到 A/B 快看");
      }));
      $("expd-body").querySelectorAll("[data-exp-lq]").forEach((b) => b.addEventListener("click", () => {
        $("exp-backdrop").classList.remove("open");
        const [r, p] = b.dataset.expLq.split("::");
        if (window.VRK_UX?.openAbVsLq) window.VRK_UX.openAbVsLq(Number(r), p);
      }));
    } catch (e) { $("expd-body").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  }
  $("expd-close").addEventListener("click", () => $("exp-backdrop").classList.remove("open"));
  $("exp-backdrop").addEventListener("click", (ev) => { if (ev.target === $("exp-backdrop")) $("exp-backdrop").classList.remove("open"); });

  // ---------- Enhanced Experiment Table Renderer (hooked by app.js) ----------
  function renderExperimentsEnhanced(data) {
    updateTrashBadge(data.trash_count || 0);
    const exps = data.experiments || [];
    const tagSel = $("exp-tag-filter");
    if (tagSel) {
      const prev = tagSel.value;
      const tags = data.all_tags || [];
      tagSel.innerHTML = `<option value="">全部标签</option>` + tags.map((t) => `<option value="${esc(t)}">#${esc(t)}</option>`).join("");
      tagSel.value = prev;
    }
    const q = cc.expSearch.trim().toLowerCase();
    const filtered = exps.filter((e) => {
      if (window.VRK_UX?.passesGlobalRoot && !window.VRK_UX.passesGlobalRoot(e.root_idx || 0)) return false;
      const m = e.meta || {};
      if (cc.expFilter === "running" && e.status !== "running") return false;
      if (cc.expFilter === "completed" && e.status !== "completed") return false;
      if (cc.expFilter === "issue" && !["error", "stalled"].includes(e.status)) return false;
      if (cc.expFilter === "starred" && !m.starred) return false;
      if (cc.expFilter === "deprecated" && m.category !== "deprecated") return false;
      if (cc.expFilter === "archived" && m.category !== "archived") return false;
      if (cc.expTag && !(m.tags || []).includes(cc.expTag)) return false;
      if (q) {
        const hay = [e.name, e.rel_dir, m.alias, m.notes, ...(m.tags || [])].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    const visExpIds = new Set(filtered.map((e) => e.id));
    Array.from(cc.expSelected).forEach((id) => { if (!visExpIds.has(id)) cc.expSelected.delete(id); });
    $("exp-count").textContent = `显示 ${filtered.length} / ${exps.length} 个（已去重队列镜像）`;
    const diffBtn = $("btn-exp-diff");
    if (diffBtn) {
      diffBtn.disabled = cc.expSelected.size !== 2;
      diffBtn.textContent = cc.expSelected.size ? `对比配置 Diff (${cc.expSelected.size}/2)` : "对比配置 Diff";
    }
    const tbody = $("exp-tbody");
    if (!filtered.length) { tbody.innerHTML = `<tr><td colspan="9" class="empty">无匹配实验</td></tr>`; return; }

    const renderRow = (e) => {
      const m = e.meta || {};
      const pct = e.progress_pct != null ? e.progress_pct.toFixed(1) + "%" : "-";
      const metPairs = Object.entries(e.latest_metrics || {}).slice(0, 3).map(([k, v]) => `${esc(k)}=${esc(fmtNum(v))}`).join(" ");
      const dim = (m.category === "deprecated" || m.category === "archived") ? "row-dimmed" : "";
      const title = m.alias ? `<strong>${esc(m.alias)}</strong> <span class="muted" style="font-size:var(--text-caption);">(${esc(e.name)})</span>` : `<strong>${esc(e.name)}</strong>`;
      return (
        `<tr class="${dim}">` +
        `<td><input type="checkbox" data-esel="${esc(e.id)}" ${cc.expSelected.has(e.id) ? "checked" : ""}></td>` +
        `<td><button class="star-btn ${m.starred ? "on" : ""}" data-estar="${esc(e.id)}" title="标星">${m.starred ? "★" : "☆"}</button></td>` +
        `<td><span class="pill ${esc(e.status)}" title="${esc(e.status_reason || "")}">${esc(e.status)}</span></td>` +
        `<td><div>${title}</div><div class="muted mono" style="font-size:var(--text-caption);">${esc(e.rel_dir)}</div>${renderMetaChips(m)}</td>` +
        `<td style="min-width:118px;width:126px;"><div class="stat-row"><span>${e.iter != null ? e.iter.toLocaleString() : "?"} / ${e.total_iter != null ? e.total_iter.toLocaleString() : "?"}</span><strong>${pct}</strong></div><div class="bar ${e.status === "error" ? "crit" : (e.status === "running" ? "ok" : "accent")}"><div style="width:${e.progress_pct || 0}%;"></div></div></td>` +
        `<td class="mono">${e.iter_time != null ? e.iter_time + "s/it" : "-"}<div class="muted" style="font-size:var(--text-caption);">ETA ${esc(e.eta || "-")}</div></td>` +
        `<td class="mono">${esc(fmtNum(e.lr))}</td>` +
        `<td class="mono" style="font-size:var(--text-caption);max-width:175px;">${metPairs || "-"}</td>` +
        `<td style="white-space:nowrap;"><button class="btn sm primary" data-edet="${esc(e.id)}">详情</button> <button class="btn sm" data-tail="${esc(e.id)}" data-name="${esc(e.name)}">日志</button> <button class="btn sm" data-curve="${esc(e.id)}">曲线</button></td>` +
        `</tr>`
      );
    };

    if (cc.expGroup && window.VRK_UX?.buildPathTree) {
      const runningPinned = cc.expPinRunning ? filtered.filter((e) => e.status === "running") : [];
      const rest = cc.expPinRunning ? filtered.filter((e) => e.status !== "running") : filtered;
      let html = "";
      if (runningPinned.length) {
        html += `<tr class="group-row"><td colspan="9"><span class="tree-label-sticky">⚡ 运行中置顶 (${runningPinned.length})</span></td></tr>` + runningPinned.map(renderRow).join("");
      }
      const tree = window.VRK_UX.buildPathTree(rest, (e) => e.root_idx || 0, (e) => dirOf(e.rel_dir) === "/" ? "" : dirOf(e.rel_dir));
      html += window.VRK_UX.renderTreeRows(tree, "exp", 9, (e) => renderRow(e)).join("");
      tbody.innerHTML = html;
      tbody.querySelectorAll("[data-tree-toggle]").forEach((tr) => tr.addEventListener("click", () => {
        window.VRK_UX.toggleCollapsed(tr.dataset.treeToggle);
        renderExperimentsEnhanced(data);
      }));
    } else if (cc.expGroup) {
      const groups = new Map();
      filtered.forEach((e) => { const g = dirOf(e.rel_dir); if (!groups.has(g)) groups.set(g, []); groups.get(g).push(e); });
      tbody.innerHTML = Array.from(groups.entries()).map(([g, items]) => `<tr class="group-row"><td colspan="9">📁 ${esc(g)} (${items.length})</td></tr>` + items.map(renderRow).join("")).join("");
    } else {
      tbody.innerHTML = filtered.map(renderRow).join("");
    }

    tbody.querySelectorAll("[data-esel]").forEach((cb) => cb.addEventListener("change", () => {
      if (cb.checked) {
        if (cc.expSelected.size >= 2) { cb.checked = false; toast("最多勾选 2 个实验进行配置对比"); return; }
        cc.expSelected.add(cb.dataset.esel);
      } else cc.expSelected.delete(cb.dataset.esel);
      renderExperimentsEnhanced(data);
    }));
    tbody.querySelectorAll("[data-estar]").forEach((b) => b.addEventListener("click", () => {
      const e = exps.find((x) => x.id === b.dataset.estar); if (!e) return;
      toggleStar(e.root_idx || 0, e.rel_dir, Boolean(e.meta?.starred), () => refreshOverview());
    }));
    tbody.querySelectorAll("[data-edet]").forEach((b) => b.addEventListener("click", () => {
      const e = exps.find((x) => x.id === b.dataset.edet); if (e) openExpDetail(e);
    }));
    tbody.querySelectorAll("[data-tail]").forEach((b) => b.addEventListener("click", () => window.VRK_OPEN_LOG_TAIL && window.VRK_OPEN_LOG_TAIL(b.dataset.tail, b.dataset.name)));
    tbody.querySelectorAll("[data-curve]").forEach((b) => b.addEventListener("click", () => window.VRK_OPEN_CURVE && window.VRK_OPEN_CURVE(b.dataset.curve)));
  }

  document.querySelectorAll("#exp-filter-pills .filter-pill").forEach((b) => {
    b.classList.toggle("active", b.dataset.ef === cc.expFilter);
    b.addEventListener("click", () => {
      cc.expFilter = b.dataset.ef;
      localStorage.setItem("vrk_exp_filter", cc.expFilter);
      document.querySelectorAll("#exp-filter-pills .filter-pill").forEach((x) => x.classList.toggle("active", x === b));
      if (window.VRK_STATE?.overview) renderExperimentsEnhanced(window.VRK_STATE.overview);
    });
  });
  $("exp-tag-filter").addEventListener("change", () => { cc.expTag = $("exp-tag-filter").value; if (window.VRK_STATE?.overview) renderExperimentsEnhanced(window.VRK_STATE.overview); });
  $("exp-search").addEventListener("input", () => { cc.expSearch = $("exp-search").value; if (window.VRK_STATE?.overview) renderExperimentsEnhanced(window.VRK_STATE.overview); });
  $("exp-group-toggle").checked = cc.expGroup;
  $("exp-group-toggle").addEventListener("change", () => { cc.expGroup = $("exp-group-toggle").checked; localStorage.setItem("vrk_exp_group", cc.expGroup ? "1" : "0"); if (window.VRK_STATE?.overview) renderExperimentsEnhanced(window.VRK_STATE.overview); });
  if ($("exp-pin-running")) {
    $("exp-pin-running").checked = cc.expPinRunning;
    $("exp-pin-running").addEventListener("change", () => { cc.expPinRunning = $("exp-pin-running").checked; localStorage.setItem("vrk_exp_pin_run", cc.expPinRunning ? "1" : "0"); if (window.VRK_STATE?.overview) renderExperimentsEnhanced(window.VRK_STATE.overview); });
  }
  if ($("btn-exp-expand-all")) $("btn-exp-expand-all").addEventListener("click", () => { if (window.VRK_UX) { window.VRK_UX.expandPrefix("exp:"); if (window.VRK_STATE?.overview) renderExperimentsEnhanced(window.VRK_STATE.overview); } });
  if ($("btn-exp-collapse-all")) $("btn-exp-collapse-all").addEventListener("click", () => {
    if (!window.VRK_UX || !window.VRK_STATE?.overview) return;
    const tree = window.VRK_UX.buildPathTree(window.VRK_STATE.overview.experiments || [], (e) => e.root_idx || 0, (e) => dirOf(e.rel_dir) === "/" ? "" : dirOf(e.rel_dir));
    window.VRK_UX.collapseKeys(window.VRK_UX.collectAllBranchKeys(tree, "exp"));
    renderExperimentsEnhanced(window.VRK_STATE.overview);
  });

  // ---------- Tmux Controls ----------
  $("btn-tmux-int").addEventListener("click", async () => {
    const s = cc.activeTmux; if (!s) return;
    const typed = prompt(`请输入会话名 "${s}" 以确认发送 Ctrl+C：`);
    if (typed !== s) return;
    try { await apiPost("/api/actions/tmux/interrupt", { session: s, confirm: typed }); toast(`已向 ${s} 发送 Ctrl+C`); }
    catch (e) { toast("操作失败: " + e.message); }
  });
  $("btn-tmux-kill").addEventListener("click", async () => {
    const s = cc.activeTmux; if (!s) return;
    const typed = prompt(`请输入会话名 "${s}" 以确认关闭该 tmux 会话：`);
    if (typed !== s) return;
    try { await apiPost("/api/actions/tmux/kill", { session: s, confirm: typed }); toast(`已关闭 ${s}`); $("tmux-drawer").classList.remove("open"); refreshOverview(); }
    catch (e) { toast("操作失败: " + e.message); }
  });

  // ---------- Enhanced HTML Hub ----------
  function renderHtmlEnhanced(items) {
    const q = ($("html-search").value || "").trim().toLowerCase();
    const list = (items || []).filter((it) => {
      if (window.VRK_UX?.passesGlobalRoot && !window.VRK_UX.passesGlobalRoot(it.root_idx || 0)) return false;
      if (cc.htmlFoldScenes && !q && it.is_scene_child) return false;
      const m = it.meta || {};
      if (cc.htmlFilter === "starred" && !m.starred) return false;
      if (cc.htmlFilter === "archived" && m.category !== "archived") return false;
      if (cc.htmlFilter === "deprecated" && m.category !== "deprecated") return false;
      if (q) {
        const hay = [it.title, it.rel_path, m.alias, m.notes, ...(m.tags || [])].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    const keyOf = (it) => `${it.root_idx}::${it.rel_path}`;
    const visHtmlKeys = new Set(list.map(keyOf));
    Array.from(cc.htmlSelected).forEach((k) => { if (!visHtmlKeys.has(k)) cc.htmlSelected.delete(k); });
    const foldedCnt = (items || []).filter((it) => it.is_scene_child).length;
    $("html-count").textContent = `${list.length} / ${(items || []).length} 个 HTML` + (cc.htmlFoldScenes && foldedCnt ? `（已折叠 ${foldedCnt} 个场景子页）` : "");
    const bar = $("html-batch-bar");
    bar.style.display = cc.htmlSelected.size ? "flex" : "none";
    $("html-sel-info").textContent = `已选 ${cc.htmlSelected.size} 项`;
    const tbody = $("html-tbody");
    if (!list.length) { tbody.innerHTML = `<tr><td colspan="7" class="empty">无匹配 HTML 可视化网页</td></tr>`; return; }
    const rowHtml = (it) => {
      const k = keyOf(it), m = it.meta || {};
      const dim = (m.category === "deprecated" || m.category === "archived") ? "row-dimmed" : "";
      const title = m.alias ? `<strong>${esc(m.alias)}</strong> <span class="muted" style="font-size:var(--text-caption);">(${esc(it.title)})</span>` : `<strong>${esc(it.title)}</strong>`;
      const children = it.scene_children || [];
      const isExp = window.VRK_UX?.expandedScenes?.has(k);
      const sceneToggle = (cc.htmlFoldScenes && children.length)
        ? `<div><button class="scene-toggle-btn" data-sc-tog="${esc(k)}">${isExp ? "▾ 收起" : "▸ 展开"} ${children.length} 个场景子页</button></div>`
        : "";
      let mainRow = (
        `<tr class="${dim}">` +
        `<td><input type="checkbox" data-hsel="${esc(k)}" ${cc.htmlSelected.has(k) ? "checked" : ""}></td>` +
        `<td><button class="star-btn ${m.starred ? "on" : ""}" data-hstar="${esc(k)}">${m.starred ? "★" : "☆"}</button></td>` +
        `<td><div>${title}</div>${renderMetaChips(m)}${sceneToggle}</td>` +
        `<td class="mono muted" style="font-size:var(--text-caption);">${esc(it.rel_path)}</td>` +
        `<td class="mono">${it.size_kb >= 1024 ? (it.size_kb / 1024).toFixed(2) + " MB" : it.size_kb.toFixed(1) + " KB"}</td>` +
        `<td class="mono">${esc(fmtTime(it.mtime))}</td>` +
        `<td style="white-space:nowrap;"><a class="btn primary sm" href="${esc(it.url)}" target="_blank" rel="noopener">打开</a> <button class="btn sm" data-hdir="${esc(k)}">所在目录</button> <button class="btn sm" data-hmeta="${esc(k)}">标注</button> <button class="btn sm" data-hren="${esc(k)}">重命名</button> <button class="btn sm danger" data-hdel="${esc(k)}">删除</button></td>` +
        `</tr>`
      );
      if (cc.htmlFoldScenes && isExp && children.length) {
        mainRow += children.map((c) =>
          `<tr class="scene-child-row"><td></td><td></td><td style="padding-left:28px;">↳ ${esc(c.title || c.name)}</td><td class="mono muted">${esc(c.rel_path)}</td><td class="mono">${c.size_kb.toFixed(1)} KB</td><td class="mono">${esc(fmtTime(c.mtime))}</td><td><a class="btn sm" href="${esc(c.url)}" target="_blank" rel="noopener">打开子页</a></td></tr>`
        ).join("");
      }
      return mainRow;
    };
    if (cc.htmlGroup && window.VRK_UX?.buildPathTree) {
      const tree = window.VRK_UX.buildPathTree(list, (it) => it.root_idx || 0, (it) => dirOf(it.rel_path) === "/" ? "" : dirOf(it.rel_path));
      tbody.innerHTML = window.VRK_UX.renderTreeRows(tree, "html", 7, (it) => rowHtml(it)).join("");
      tbody.querySelectorAll("[data-tree-toggle]").forEach((tr) => tr.addEventListener("click", () => {
        window.VRK_UX.toggleCollapsed(tr.dataset.treeToggle);
        renderHtmlEnhanced(items);
      }));
    } else if (cc.htmlGroup) {
      const groups = new Map();
      list.forEach((it) => { const g = dirOf(it.rel_path); if (!groups.has(g)) groups.set(g, []); groups.get(g).push(it); });
      tbody.innerHTML = Array.from(groups.entries()).map(([g, grp]) => `<tr class="group-row"><td colspan="7">📁 ${esc(g)} (${grp.length})</td></tr>` + grp.map(rowHtml).join("")).join("");
    } else {
      tbody.innerHTML = list.map(rowHtml).join("");
    }
    tbody.querySelectorAll("[data-sc-tog]").forEach((b) => b.addEventListener("click", () => {
      const k = b.dataset.scTog;
      if (window.VRK_UX.expandedScenes.has(k)) window.VRK_UX.expandedScenes.delete(k);
      else window.VRK_UX.expandedScenes.add(k);
      renderHtmlEnhanced(items);
    }));
    const byKey = new Map(list.map((it) => [keyOf(it), it]));
    tbody.querySelectorAll("[data-hsel]").forEach((cb) => cb.addEventListener("change", () => {
      if (cb.checked) cc.htmlSelected.add(cb.dataset.hsel); else cc.htmlSelected.delete(cb.dataset.hsel);
      renderHtmlEnhanced(items);
    }));
    tbody.querySelectorAll("[data-hstar]").forEach((b) => b.addEventListener("click", () => {
      const it = byKey.get(b.dataset.hstar); if (!it) return;
      toggleStar(it.root_idx, it.rel_path, Boolean(it.meta?.starred), () => window.VRK_LOAD_HTML(true));
    }));
    tbody.querySelectorAll("[data-hdir]").forEach((b) => b.addEventListener("click", () => {
      const it = byKey.get(b.dataset.hdir); if (!it) return;
      const d = dirOf(it.rel_path);
      if ($("fm-root")) $("fm-root").value = String(it.root_idx || 0);
      cc.fmRoot = Number(it.root_idx || 0);
      cc.fmPath = d === "/" ? "" : d;
      if (window.VRK_SWITCH_TAB) window.VRK_SWITCH_TAB("files");
      else loadFilesDir(false);
    }));
    tbody.querySelectorAll("[data-hmeta]").forEach((b) => b.addEventListener("click", () => {
      const it = byKey.get(b.dataset.hmeta); if (!it) return;
      openMetaModal({ rootIdx: it.root_idx, relPath: it.rel_path, label: it.name, meta: it.meta, onSaved: () => window.VRK_LOAD_HTML(true) });
    }));
    tbody.querySelectorAll("[data-hren]").forEach((b) => b.addEventListener("click", async () => {
      const it = byKey.get(b.dataset.hren); if (!it) return;
      const nm = prompt("输入新的 HTML 文件名（会同步重命名配套 *_assets 目录）：", it.name);
      if (!nm || nm.trim() === it.name) return;
      try { await apiPost("/api/actions/fs/rename", { root_idx: it.root_idx, rel_path: it.rel_path, new_name: nm.trim() }); toast("已重命名"); window.VRK_LOAD_HTML(true); }
      catch (e) { toast("失败: " + e.message); }
    }));
    tbody.querySelectorAll("[data-hdel]").forEach((b) => b.addEventListener("click", async () => {
      const it = byKey.get(b.dataset.hdel); if (!it) return;
      const childWarn = (it.scene_children && it.scene_children.length)
        ? `\n注意：该首页下有 ${it.scene_children.length} 个折叠的场景子页，它们不会随首页自动删除。`
        : "";
      if (!confirm(`移入回收站：「${it.name}」（连带 *_assets，可还原）？${childWarn}`)) return;
      try { const r = await apiPost("/api/actions/trash/move", { root_idx: it.root_idx, rel_path: it.rel_path }); updateTrashBadge(r.trash_count); toast("已移入回收站"); window.VRK_LOAD_HTML(true); }
      catch (e) { toast("失败: " + e.message); }
    }));
  }
  document.querySelectorAll("#html-filter-pills .filter-pill").forEach((b) => b.addEventListener("click", () => {
    cc.htmlFilter = b.dataset.hf;
    document.querySelectorAll("#html-filter-pills .filter-pill").forEach((x) => x.classList.toggle("active", x === b));
    renderHtmlEnhanced(window.VRK_STATE?.htmlItems || []);
  }));
  $("html-group-toggle").checked = cc.htmlGroup;
  $("html-group-toggle").addEventListener("change", () => { cc.htmlGroup = $("html-group-toggle").checked; localStorage.setItem("vrk_html_group", cc.htmlGroup ? "1" : "0"); renderHtmlEnhanced(window.VRK_STATE?.htmlItems || []); });
  if ($("html-fold-scenes")) {
    $("html-fold-scenes").checked = cc.htmlFoldScenes;
    $("html-fold-scenes").addEventListener("change", () => { cc.htmlFoldScenes = $("html-fold-scenes").checked; localStorage.setItem("vrk_html_fold", cc.htmlFoldScenes ? "1" : "0"); renderHtmlEnhanced(window.VRK_STATE?.htmlItems || []); });
  }
  if ($("btn-html-expand-all")) $("btn-html-expand-all").addEventListener("click", () => { if (window.VRK_UX) { window.VRK_UX.expandPrefix("html:"); renderHtmlEnhanced(window.VRK_STATE?.htmlItems || []); } });
  if ($("btn-html-collapse-all")) $("btn-html-collapse-all").addEventListener("click", () => {
    if (!window.VRK_UX) return;
    const tree = window.VRK_UX.buildPathTree(window.VRK_STATE?.htmlItems || [], (it) => it.root_idx || 0, (it) => dirOf(it.rel_path) === "/" ? "" : dirOf(it.rel_path));
    window.VRK_UX.collapseKeys(window.VRK_UX.collectAllBranchKeys(tree, "html"));
    renderHtmlEnhanced(window.VRK_STATE?.htmlItems || []);
  });
  $("btn-html-batch-clear").addEventListener("click", () => { cc.htmlSelected.clear(); renderHtmlEnhanced(window.VRK_STATE?.htmlItems || []); });
  function countSelectedHtmlSceneChildren() {
    const byKey = new Map((window.VRK_STATE?.htmlItems || []).map((it) => [`${it.root_idx}::${it.rel_path}`, it]));
    let total = 0;
    cc.htmlSelected.forEach((k) => {
      const it = byKey.get(k);
      if (it?.scene_children?.length) total += it.scene_children.length;
    });
    return total;
  }
  $("btn-html-batch-move").addEventListener("click", () => {
    const items = Array.from(cc.htmlSelected).map((k) => { const [r, p] = k.split("::"); return { root_idx: Number(r), rel_path: p }; });
    if (!items.length) return;
    const childCnt = countSelectedHtmlSceneChildren();
    if (childCnt > 0 && !confirm(`所选首页共含 ${childCnt} 个折叠的场景子页，移动首页不会同步移动这些子页，确定继续选择目标目录吗？`)) return;
    window.VRK_PICK_DIR({
      title: `选择或新建归档目录（移动 ${items.length} 个 HTML 及 *_assets）`,
      rootIdx: items[0].root_idx,
      onPick: async (dstRoot, dstDir) => {
        try {
          const res = await apiPost("/api/actions/fs/move", { items, dst_root_idx: dstRoot, dst_dir: dstDir });
          toast(`已移动 ${res.moved_count} 项` + (res.errors?.length ? `，失败 ${res.errors.length}` : ""));
          cc.htmlSelected.clear(); window.VRK_LOAD_HTML(true);
        } catch (e) { toast("移动失败: " + e.message); }
      },
    });
  });
  $("btn-html-batch-trash").addEventListener("click", async () => {
    const items = Array.from(cc.htmlSelected).map((k) => { const [r, p] = k.split("::"); return { root_idx: Number(r), rel_path: p }; });
    if (!items.length) return;
    const childCnt = countSelectedHtmlSceneChildren();
    const childWarn = childCnt > 0 ? `\n注意：所选首页共含 ${childCnt} 个折叠的场景子页，它们不会随首页自动删除。` : "";
    if (!confirm(`确定将选中的 ${items.length} 个 HTML 移入回收站？${childWarn}`)) return;
    try {
      const res = await apiPost("/api/actions/trash/move", { items });
      updateTrashBadge(res.trash_count); toast(`已移入回收站 ${res.trashed_count} 项`);
      cc.htmlSelected.clear(); window.VRK_LOAD_HTML(true);
    } catch (e) { toast("操作失败: " + e.message); }
  });

  // ---------- A/B Offline Export ----------
  $("btn-ab-export").addEventListener("click", async () => {
    const st = window.VRK_STATE;
    if (!st?.abDirA || !st?.abDirB) { toast("请先选择 A 和 B 目录"); return; }
    const ra = st.abDirA.rootIdx, da = st.abDirA.relDir;
    const rb = st.abDirB.rootIdx, db = st.abDirB.relDir;
    $("ab-export-status").innerHTML = `<div class="status-banner"><span class="spinner"></span> 正在后台导出离线 A/B 对比网页...</div>`;
    try {
      const res = await apiPost("/api/actions/viz/export_ab", {
        root_a: Number(ra), dir_a: da, root_b: Number(rb), dir_b: db,
        ev: Number($("ab-ev").value || 0),
      });
      const poll = async () => {
        const job = await apiGet(`/api/jobs/${encodeURIComponent(res.job.id)}`);
        if (job.status === "running") { cc.exportPollTimer = setTimeout(poll, 1000); return; }
        if (job.status === "error") { $("ab-export-status").innerHTML = `<div class="status-banner error">导出失败: ${esc(job.error)}</div>`; return; }
        $("ab-export-status").innerHTML = `<div class="status-banner ok">已导出 ${job.result.count} 组场景至 <code>${esc(job.result.out_rel_dir)}</code> <a class="btn primary sm" href="${esc(job.result.inspector_url)}" target="_blank" rel="noopener">打开离线分享网页</a></div>`;
        if (window.VRK_LOAD_HTML) window.VRK_LOAD_HTML(true);
      };
      poll();
    } catch (e) { $("ab-export-status").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`; }
  });
  $("ab-hide-archived").addEventListener("change", () => window.VRK_RENDER_VIS_DIRS && window.VRK_RENDER_VIS_DIRS());

  // ---------- File Organizer Tab ----------
  async function loadFilesDir(forceTree = false) {
    const rootSel = $("fm-root");
    cc.fmRoot = Number(rootSel ? rootSel.value || 0 : 0);
    $("fm-tbody").innerHTML = `<tr><td colspan="7" class="empty"><span class="spinner"></span> 读取目录...</td></tr>`;
    try {
      const ft = cc.fmType !== "all" ? `&file_type=${encodeURIComponent(cc.fmType)}` : "";
      const res = await apiGet(`/api/browse?root=${cc.fmRoot}&path=${encodeURIComponent(cc.fmPath)}${ft}`);
      cc.fmParent = res.parent_path || "";
      cc.fmEntries = res.entries || [];
      cc.fmSelected.clear();
      renderBreadcrumb(res.rel_path || "");
      renderFilesTable();
      $("fm-info").textContent = res.truncated ? `前 ${cc.fmEntries.length}/${res.count} 项` : `共 ${res.count} 项`;
      if (window.VRK_UX?.syncFmTreeActive) window.VRK_UX.syncFmTreeActive(Boolean(forceTree));
    } catch (e) { $("fm-tbody").innerHTML = `<tr><td colspan="7" class="empty">${esc(e.message)}</td></tr>`; }
  }
  function renderBreadcrumb(relPath) {
    const parts = relPath ? relPath.split("/").filter(Boolean) : [];
    let html = `<button class="fm-crumb" data-crumb="">R${cc.fmRoot}</button>`;
    let acc = "";
    parts.forEach((p) => { acc = acc ? `${acc}/${p}` : p; html += ` / <button class="fm-crumb" data-crumb="${esc(acc)}">${esc(p)}</button>`; });
    $("fm-breadcrumb").innerHTML = html;
    $("fm-breadcrumb").querySelectorAll("[data-crumb]").forEach((b) => b.addEventListener("click", () => { cc.fmPath = b.dataset.crumb; loadFilesDir(false); }));
  }
  function renderFilesTable() {
    const q = ($("fm-search").value || "").trim().toLowerCase();
    const list = cc.fmEntries.filter((e) => {
      if (!q) return true;
      const m = e.meta || {};
      return [e.name, m.alias, m.notes, ...(m.tags || [])].join(" ").toLowerCase().includes(q);
    });
    const visRels = new Set(list.map((e) => e.rel_path));
    Array.from(cc.fmSelected).forEach((p) => { if (!visRels.has(p)) cc.fmSelected.delete(p); });
    $("fm-batch-move").disabled = cc.fmSelected.size === 0;
    $("fm-batch-trash").disabled = cc.fmSelected.size === 0;
    if (!list.length) { $("fm-tbody").innerHTML = `<tr><td colspan="7" class="empty">目录为空或无匹配项</td></tr>`; return; }
    $("fm-tbody").innerHTML = list.map((e) => {
      const m = e.meta || {};
      const dim = (m.category === "deprecated" || m.category === "archived") ? "row-dimmed" : "";
      const nameHtml = e.is_dir
        ? `<button class="fm-crumb" style="font-weight:600;" data-fenter="${esc(e.rel_path)}">📁 ${esc(m.alias || e.name)}</button>${m.alias ? ` <span class="muted mono" style="font-size:var(--text-caption);">(${esc(e.name)})</span>` : ""}`
        : `<span>📄 <strong>${esc(m.alias || e.name)}</strong>${m.alias ? ` <span class="muted mono" style="font-size:var(--text-caption);">(${esc(e.name)})</span>` : ""}</span>`;
      const actBtn = e.is_dir
        ? `<button class="btn sm" data-fenter="${esc(e.rel_path)}">打开</button>`
        : `<button class="btn sm primary" data-fprev="${esc(e.rel_path)}">预览</button>`;
      return (
        `<tr class="${dim}">` +
        `<td><input type="checkbox" data-fsel="${esc(e.rel_path)}" ${cc.fmSelected.has(e.rel_path) ? "checked" : ""}></td>` +
        `<td><button class="star-btn ${m.starred ? "on" : ""}" data-fstar="${esc(e.rel_path)}">${m.starred ? "★" : "☆"}</button></td>` +
        `<td><div>${nameHtml}</div>${renderMetaChips(m)}</td>` +
        `<td><span class="control-kind">${esc(e.file_type || (e.is_dir ? "dir" : "file"))}</span></td>` +
        `<td class="mono">${e.is_dir ? "-" : (e.size_kb >= 1024 ? (e.size_kb / 1024).toFixed(2) + " MB" : e.size_kb.toFixed(1) + " KB")}</td>` +
        `<td class="mono muted" style="font-size:var(--text-caption);">${esc(fmtTime(e.mtime))}</td>` +
        `<td style="white-space:nowrap;">${actBtn} <button class="btn sm" data-fmeta="${esc(e.rel_path)}">标注</button> <button class="btn sm" data-fren="${esc(e.rel_path)}">重命名</button> <button class="btn sm danger" data-fdel="${esc(e.rel_path)}">删除</button></td>` +
        `</tr>`
      );
    }).join("");
    const byRel = new Map(list.map((x) => [x.rel_path, x]));
    $("fm-tbody").querySelectorAll("[data-fsel]").forEach((cb) => cb.addEventListener("change", () => {
      if (cb.checked) cc.fmSelected.add(cb.dataset.fsel); else cc.fmSelected.delete(cb.dataset.fsel);
      $("fm-batch-move").disabled = cc.fmSelected.size === 0;
      $("fm-batch-trash").disabled = cc.fmSelected.size === 0;
    }));
    $("fm-tbody").querySelectorAll("[data-fenter]").forEach((b) => b.addEventListener("click", () => { cc.fmPath = b.dataset.fenter; loadFilesDir(false); }));
    $("fm-tbody").querySelectorAll("[data-fprev]").forEach((b) => b.addEventListener("click", () => openPreview(cc.fmRoot, b.dataset.fprev)));
    $("fm-tbody").querySelectorAll("[data-fstar]").forEach((b) => b.addEventListener("click", () => {
      const it = byRel.get(b.dataset.fstar); if (!it) return;
      toggleStar(cc.fmRoot, it.rel_path, Boolean(it.meta?.starred), () => loadFilesDir(false));
    }));
    $("fm-tbody").querySelectorAll("[data-fmeta]").forEach((b) => b.addEventListener("click", () => {
      const it = byRel.get(b.dataset.fmeta); if (!it) return;
      openMetaModal({ rootIdx: cc.fmRoot, relPath: it.rel_path, label: it.name, meta: it.meta, onSaved: () => loadFilesDir(false) });
    }));
    $("fm-tbody").querySelectorAll("[data-fren]").forEach((b) => b.addEventListener("click", async () => {
      const it = byRel.get(b.dataset.fren); if (!it) return;
      const nm = prompt("输入新名称：", it.name);
      if (!nm || nm.trim() === it.name) return;
      try { await apiPost("/api/actions/fs/rename", { root_idx: cc.fmRoot, rel_path: it.rel_path, new_name: nm.trim() }); toast("已重命名"); loadFilesDir(true); }
      catch (e) { toast("失败: " + e.message); }
    }));
    $("fm-tbody").querySelectorAll("[data-fdel]").forEach((b) => b.addEventListener("click", async () => {
      const it = byRel.get(b.dataset.fdel); if (!it) return;
      if (!confirm(`确定将「${it.name}」移入回收站？（可还原）`)) return;
      try { const r = await apiPost("/api/actions/trash/move", { root_idx: cc.fmRoot, rel_path: it.rel_path }); updateTrashBadge(r.trash_count); toast("已移入回收站"); loadFilesDir(true); }
      catch (e) { toast("失败: " + e.message); }
    }));
  }
  $("fm-root").addEventListener("change", () => { cc.fmPath = ""; loadFilesDir(false); });
  $("fm-up").addEventListener("click", () => { cc.fmPath = cc.fmParent || ""; loadFilesDir(false); });
  $("fm-refresh").addEventListener("click", () => loadFilesDir(true));
  $("fm-search").addEventListener("input", renderFilesTable);
  document.querySelectorAll("#fm-type-pills .filter-pill").forEach((b) => b.addEventListener("click", () => {
    cc.fmType = b.dataset.fmt;
    document.querySelectorAll("#fm-type-pills .filter-pill").forEach((x) => x.classList.toggle("active", x === b));
    loadFilesDir(false);
  }));
  $("fm-mkdir").addEventListener("click", async () => {
    const nm = prompt("输入新文件夹名称：");
    if (!nm || !nm.trim()) return;
    try { await apiPost("/api/actions/fs/mkdir", { root_idx: cc.fmRoot, parent_path: cc.fmPath, name: nm.trim() }); toast("已创建文件夹"); loadFilesDir(true); }
    catch (e) { toast("创建失败: " + e.message); }
  });
  $("fm-batch-move").addEventListener("click", () => {
    const items = Array.from(cc.fmSelected).map((p) => ({ root_idx: cc.fmRoot, rel_path: p }));
    if (!items.length) return;
    window.VRK_PICK_DIR({
      title: `选择或新建目标文件夹（移动 ${items.length} 项）`,
      rootIdx: cc.fmRoot,
      relPath: cc.fmPath,
      onPick: async (dstRoot, dstDir) => {
        try {
          const r = await apiPost("/api/actions/fs/move", { items, dst_root_idx: dstRoot, dst_dir: dstDir });
          toast(`已移动 ${r.moved_count} 项` + (r.errors?.length ? `，失败 ${r.errors.length}` : ""));
          loadFilesDir(true);
        } catch (e) { toast("移动失败: " + e.message); }
      },
    });
  });
  $("fm-batch-trash").addEventListener("click", async () => {
    const items = Array.from(cc.fmSelected).map((p) => ({ root_idx: cc.fmRoot, rel_path: p }));
    if (!confirm(`确定将选中的 ${items.length} 项移入回收站？（可还原）`)) return;
    try {
      const r = await apiPost("/api/actions/trash/move", { items });
      updateTrashBadge(r.trash_count); toast(`已移入回收站 ${r.trashed_count} 项`); loadFilesDir(true);
    } catch (e) { toast("失败: " + e.message); }
  });

  // Layered Escape closes only the topmost open modal/drawer
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    if ($("cmdk-backdrop")?.classList.contains("open") || $("fft-backdrop")?.classList.contains("open")) return;
    const order = ["meta-backdrop", "preview-backdrop", "diff-backdrop", "vis-tree-backdrop", "browse-modal", "exp-backdrop", "trash-backdrop"];
    for (const id of order) {
      const el = $(id);
      if (el && el.classList.contains("open")) {
        el.classList.remove("open");
        return;
      }
    }
  });

  function refreshOverview() { if (window.VRK_LOAD_OVERVIEW) window.VRK_LOAD_OVERVIEW(); }
  function refreshAllViews() {
    refreshOverview();
    if (window.VRK_STATE?.activeTab === "html" && window.VRK_LOAD_HTML) window.VRK_LOAD_HTML(true);
    if (window.VRK_STATE?.activeTab === "files") loadFilesDir();
  }

  // Expose hooks called by app.js
  window.VRK_CC = {
    renderExperiments: renderExperimentsEnhanced,
    renderHtml: renderHtmlEnhanced,
    loadFilesDir,
    getFmPath: () => cc.fmPath,
    setFmPath: (p) => { cc.fmPath = p || ""; loadFilesDir(); },
    setActiveTmux: (name) => {
      cc.activeTmux = name;
      const locked = name === "vrk-dash";
      if ($("btn-tmux-int")) $("btn-tmux-int").disabled = locked;
      if ($("btn-tmux-kill")) $("btn-tmux-kill").disabled = locked;
    },
    filterVisDirs: (dirs) => {
      const hide = $("ab-hide-archived")?.checked;
      if (!hide) return dirs;
      return dirs.filter((d) => !["archived", "deprecated"].includes(d.meta?.category || ""));
    },
  };
})();
