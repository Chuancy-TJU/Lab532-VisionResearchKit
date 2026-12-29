/* Lab532-VisionResearchKit v0.8.0 · Project Hierarchy Tree, LQ Input Selector & UX Polish.
 * Adds:
 * - Global root/project filter (shows `R0 · <project_name>`) persisted in localStorage
 * - Shared collapsible project hierarchy tree (Overview experiments, Curves picker, HTML Hub, A/B vis picker)
 * - Overview hardware section collapse persistence
 * - File Organizer 2-column split with lazy-loaded left directory tree
 * - HTML Hub `index.html` scene-child folding
 * - Dedicated LQ / input reference folder picker, saved LQ presets, A/B tree modal, same-exp iter switcher, A<->B swap
 * - A/B canvas pan (Shift+drag or hand toggle), Ctrl+wheel zoom, reset view, and interactive drag-box ROI 2D FFT
 * - Task Queue `from existing experiment` quick fill
 */
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  const S = () => window.VRK_STATE;
  const H = () => window.VRK_HOOKS;
  const toast = (m) => (H() && H().toast) ? H().toast(m) : null;
  const apiGet = (u) => H().apiGet(u);
  const apiPost = (u, b) => H().apiPost(u, b);

  const LS_COLLAPSED = "vrk_tree_collapsed";
  const LS_GLOBAL_ROOT = "vrk_global_root";
  const LS_SEC_COLLAPSED = "vrk_overview_sec_collapsed";
  const LS_LAST_LQ = "vrk_last_lq";

  function loadJsonLS(key, fallback) {
    try {
      const v = JSON.parse(localStorage.getItem(key) || "null");
      return v == null ? fallback : v;
    } catch { return fallback; }
  }
  function saveJsonLS(key, val) {
    try { localStorage.setItem(key, JSON.stringify(val)); } catch {}
  }

  const UX = {
    collapsed: new Set(loadJsonLS(LS_COLLAPSED, [])),
    secCollapsed: new Set(loadJsonLS(LS_SEC_COLLAPSED, [])),
    globalRoot: localStorage.getItem(LS_GLOBAL_ROOT) || "all",
    vtSide: "a",
    panMode: false,
    panning: false,
    panStart: { x: 0, y: 0, tx: 0, ty: 0 },
    roiMode: false,
    roiDragging: false,
    roiStart: { x: 0, y: 0 },
    roiRectNorm: null,
    fmTreeExpanded: new Set(),
    fmTreeInitRoots: new Set(),
    fmTreeCache: new Map(),
    expandedScenes: new Set(),
    _lastQueueExpSig: "",
  };

  function saveCollapsed() { saveJsonLS(LS_COLLAPSED, Array.from(UX.collapsed)); }
  if (!localStorage.getItem("vrk_tree_migrated_v2")) {
    let changed = false;
    for (const k of Array.from(UX.collapsed)) {
      if (/^[a-z]+:r:\d+$/.test(k)) {
        UX.collapsed.delete(k);
        changed = true;
      }
    }
    if (changed) saveCollapsed();
    try { localStorage.setItem("vrk_tree_migrated_v2", "1"); } catch {}
  }
  function rootLabel(rootIdx) {
    const ov = S()?.overview;
    const names = ov?.root_names || [];
    const name = names[rootIdx] || (ov?.roots?.[rootIdx] || "").split("/").filter(Boolean).pop() || `root${rootIdx}`;
    return `R${rootIdx} · ${name}`;
  }
  function passesGlobalRoot(rootIdx) {
    if (UX.globalRoot === "all") return true;
    return Number(UX.globalRoot) === Number(rootIdx);
  }

  // ---------- 1. Shared Path Tree Builder (collapses single-child chains) ----------
  function buildPathTree(items, getRootIdx, getRelDir) {
    const roots = new Map();
    for (const it of items) {
      const rIdx = Number(getRootIdx(it) || 0);
      const rKey = `r:${rIdx}`;
      if (!roots.has(rKey)) {
        roots.set(rKey, { key: rKey, name: rootLabel(rIdx), rootIdx: rIdx, children: new Map(), items: [], count: 0 });
      }
      const rNode = roots.get(rKey);
      rNode.count += 1;
      const clean = String(getRelDir(it) || "").replace(/^\/+|\/+$/g, "");
      const parts = clean ? clean.split("/").filter(Boolean) : [];
      let cur = rNode;
      let acc = "";
      for (const p of parts) {
        acc = acc ? `${acc}/${p}` : p;
        const nKey = `${rKey}/${acc}`;
        if (!cur.children.has(p)) {
          cur.children.set(p, { key: nKey, name: p, rootIdx: rIdx, relPath: acc, children: new Map(), items: [], count: 0 });
        }
        cur = cur.children.get(p);
        cur.count += 1;
      }
      cur.items.push(it);
    }

    function compact(node) {
      const arr = [];
      for (const child of node.children.values()) {
        compact(child);
        while (child.items.length === 0 && child.children.size === 1) {
          const only = child.children.values().next().value;
          child.name = `${child.name}/${only.name}`;
          child.key = only.key;
          child.relPath = only.relPath;
          child.items = only.items;
          child.children = only.children;
          child.childList = only.childList;
        }
        arr.push(child);
      }
      node.childList = arr.sort((a, b) => a.name.localeCompare(b.name));
    }
    const out = Array.from(roots.values()).sort((a, b) => a.rootIdx - b.rootIdx);
    out.forEach(compact);
    return out;
  }

  function collectAllBranchKeys(nodes, prefix, minDepth = 1) {
    const keys = [];
    const walk = (n, depth) => {
      if (depth >= minDepth) keys.push(`${prefix}:${n.key}`);
      (n.childList || []).forEach((ch) => walk(ch, depth + 1));
    };
    nodes.forEach((n) => walk(n, 0));
    return keys;
  }

  function dirParent(relPath) {
    const clean = String(relPath || "").replace(/^\/+|\/+$/g, "");
    const idx = clean.lastIndexOf("/");
    return idx >= 0 ? clean.slice(0, idx) : "";
  }

  function renderTreeRows(nodes, prefix, colSpan, renderItemRow, depth = 0, out = []) {
    for (const n of nodes) {
      const fullKey = `${prefix}:${n.key}`;
      const isCol = UX.collapsed.has(fullKey);
      const pad = 12 + depth * 18;
      const icon = depth === 0 ? "🗂 " : "📁 ";
      out.push(
        `<tr class="group-row tree-row" data-tree-toggle="${esc(fullKey)}">` +
        `<td colspan="${colSpan}" style="padding-left:${pad}px;cursor:pointer;">` +
        `<span class="tree-label-sticky"><span class="tree-chev">${isCol ? "▸" : "▾"}</span>${icon}<strong>${esc(n.name)}</strong> ` +
        `<span class="muted">(${n.count})</span></span></td></tr>`
      );
      if (isCol) continue;
      if (n.items && n.items.length) {
        for (const it of n.items) out.push(renderItemRow(it, depth + 1));
      }
      if (n.childList && n.childList.length) {
        renderTreeRows(n.childList, prefix, colSpan, renderItemRow, depth + 1, out);
      }
    }
    return out;
  }

  // ---------- 2. Global Root Filter & Collapsible Overview Sections ----------
  function applySecCollapse() {
    document.querySelectorAll("[data-collapse-sec]").forEach((hdr) => {
      const key = hdr.dataset.collapseSec;
      const isCol = UX.secCollapsed.has(key);
      hdr.classList.toggle("collapsed", isCol);
      const chev = hdr.querySelector(".sec-chev");
      if (chev) chev.textContent = isCol ? "▸" : "▾";
      const body = document.querySelector(`[data-sec-body="${key}"]`);
      if (body) body.style.display = isCol ? "none" : "";
    });
  }
  document.querySelectorAll("[data-collapse-sec]").forEach((hdr) => {
    hdr.addEventListener("click", () => {
      const key = hdr.dataset.collapseSec;
      if (UX.secCollapsed.has(key)) UX.secCollapsed.delete(key);
      else UX.secCollapsed.add(key);
      saveJsonLS(LS_SEC_COLLAPSED, Array.from(UX.secCollapsed));
      applySecCollapse();
    });
  });
  applySecCollapse();

  if ($("global-root-filter")) {
    $("global-root-filter").addEventListener("change", () => {
      UX.globalRoot = $("global-root-filter").value || "all";
      localStorage.setItem(LS_GLOBAL_ROOT, UX.globalRoot);
      if (UX.globalRoot !== "all" && $("fm-root")) {
        $("fm-root").value = UX.globalRoot;
        if (window.VRK_CC?.setFmPath) window.VRK_CC.setFmPath("");
        if (S()?.activeTab === "files") loadFmTree(false);
      }
      if (S()?.overview && window.VRK_CC?.renderExperiments) window.VRK_CC.renderExperiments(S().overview);
      if (S()?.overview) renderCurveRunPicker(S().overview.experiments || []);
      if (S()?.htmlItems?.length && H()?.renderHtmlTable) H().renderHtmlTable();
      if (S()?.visDirs?.length && H()?.renderVisDirOptions) H().renderVisDirOptions();
      syncAbChips();
    });
  }

  // ---------- 3. Curves Left Picker (Search + Hide Archived + Project Tree) ----------
  function renderCurveRunPicker(exps) {
    const list = $("curve-run-list");
    if (!list) return;
    const q = ($("curve-run-search")?.value || "").trim().toLowerCase();
    const hideArch = $("curve-hide-archived")?.checked ?? true;
    const st = S();
    const filtered = (exps || []).filter((e) => {
      if (!passesGlobalRoot(e.root_idx || 0)) return false;
      const m = e.meta || {};
      if (hideArch && ["archived", "deprecated"].includes(m.category || "")) return false;
      if (q) {
        const hay = [e.name, e.rel_dir, m.alias, m.notes, ...(m.tags || [])].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    if (!filtered.length) {
      list.innerHTML = `<div class="empty" style="padding:14px;">无匹配实验</div>`;
      return;
    }
    const tree = buildPathTree(filtered, (e) => e.root_idx || 0, (e) => dirParent(e.rel_dir));
    const renderNode = (node, depth = 0) => {
      const fullKey = `curve:${node.key}`;
      const isCol = UX.collapsed.has(fullKey);
      const pad = 4 + depth * 12;
      let html = `<div class="tree-picker-hdr" data-tree-toggle="${esc(fullKey)}" style="padding-left:${pad}px;">` +
        `<span class="tree-chev">${isCol ? "▸" : "▾"}</span>${depth === 0 ? "🗂 " : "📁 "}` +
        `<span class="tree-picker-name">${esc(node.name)}</span> <span class="muted">(${node.count})</span></div>`;
      if (isCol) return html;
      for (const e of (node.items || [])) {
        const m = e.meta || {};
        const lbl = m.alias ? `${m.alias} (${e.name})` : e.name;
        html += `<label class="run-opt" style="padding-left:${pad + 14}px;">` +
          `<input type="checkbox" value="${esc(e.id)}" ${st.selectedRuns.has(e.id) ? "checked" : ""}>` +
          `<div style="min-width:0;"><div style="font-weight:600;word-break:break-all;font-size:0.8125rem;">${esc(lbl)}</div>` +
          `<div class="muted mono" style="font-size:11px;">${esc(e.status)} · ${e.iter != null ? e.iter.toLocaleString() : "?"} it</div></div></label>`;
      }
      for (const ch of (node.childList || [])) html += renderNode(ch, depth + 1);
      return html;
    };
    list.innerHTML = tree.map((n) => renderNode(n, 0)).join("");
    list.querySelectorAll("[data-tree-toggle]").forEach((el) => el.addEventListener("click", () => {
      const k = el.dataset.treeToggle;
      if (UX.collapsed.has(k)) UX.collapsed.delete(k); else UX.collapsed.add(k);
      saveCollapsed();
      renderCurveRunPicker(exps);
    }));
    list.querySelectorAll("input[type=checkbox]").forEach((cb) => cb.addEventListener("change", () => {
      cb.checked ? st.selectedRuns.add(cb.value) : st.selectedRuns.delete(cb.value);
      H().fetchSelectedMetrics();
    }));
  }
  if ($("curve-run-search")) $("curve-run-search").addEventListener("input", () => renderCurveRunPicker(S()?.overview?.experiments || []));
  if ($("curve-hide-archived")) $("curve-hide-archived").addEventListener("change", () => renderCurveRunPicker(S()?.overview?.experiments || []));

  // ---------- 4. A/B Hierarchy Tree Modal + LQ Input Workflow ----------
  function parseAbVal(val) {
    if (!val || !val.includes("::")) return null;
    const idx = val.indexOf("::");
    return { rootIdx: Number(val.slice(0, idx)), relDir: val.slice(idx + 2) };
  }
  function setAbDirValue(side, rootIdx, relDir, autoLoad = false) {
    if (window.VRK_SET_AB_DIR) {
      window.VRK_SET_AB_DIR(side, rootIdx, relDir, { autoLoad });
      return;
    }
    const st = S();
    if (!st) return;
    const obj = { rootIdx: Number(rootIdx || 0), relDir: String(relDir ?? "").replace(/^\/+|\/+$/g, "") };
    if (side === "a") st.abDirA = obj; else st.abDirB = obj;
    syncAbChips();
  }
  function getAbDir(side) {
    const st = S();
    return st ? (side === "a" ? st.abDirA : st.abDirB) : null;
  }
  function syncAbChips() {
    const showChip = (side) => {
      const el = $(`ab-chip-${side}`);
      if (!el) return;
      const p = getAbDir(side);
      if (!p) { el.textContent = "未选择"; el.title = ""; return; }
      const parts = p.relDir ? p.relDir.split("/").filter(Boolean) : [];
      const short = !parts.length ? "/ (根目录)" : (parts.length > 3 ? `…/${parts.slice(-3).join("/")}` : p.relDir);
      el.textContent = `${rootLabel(p.rootIdx).split(" · ")[0]}: ${short}`;
      el.title = `${rootLabel(p.rootIdx)} / ${p.relDir || "/"}`;
    };
    showChip("a");
    showChip("b");
    syncIterSwitcher();
  }

  function syncIterSwitcher() {
    const wrap = $("ab-iter-wrap");
    const sel = $("ab-iter-sel");
    if (!wrap || !sel) return;
    const pa = getAbDir("a");
    if (!pa || !/\/iter_\d+$/i.test(pa.relDir)) { wrap.style.display = "none"; return; }
    const baseParent = dirParent(pa.relDir);
    const siblings = (S()?.visDirs || [])
      .filter((d) => Number(d.root_idx) === pa.rootIdx && dirParent(d.rel_dir) === baseParent)
      .sort((x, y) => {
        const nx = Number((x.rel_dir.match(/iter_(\d+)$/i) || [])[1] || 0);
        const ny = Number((y.rel_dir.match(/iter_(\d+)$/i) || [])[1] || 0);
        return ny - nx;
      });
    if (siblings.length <= 1) { wrap.style.display = "none"; return; }
    wrap.style.display = "inline-flex";
    sel.innerHTML = siblings.map((s) => {
      const v = `${s.root_idx}::${s.rel_dir}`;
      const nm = s.rel_dir.split("/").pop();
      return `<option value="${esc(v)}" ${s.rel_dir === pa.relDir ? "selected" : ""}>${esc(nm)} (${s.image_count})</option>`;
    }).join("");
  }
  if ($("ab-iter-sel")) $("ab-iter-sel").addEventListener("change", () => {
    const p = parseAbVal($("ab-iter-sel").value);
    if (!p) return;
    setAbDirValue("a", p.rootIdx, p.relDir, true);
  });

  function renderVisTreeModal() {
    const body = $("vt-body");
    if (!body) return;
    const q = ($("vt-search")?.value || "").trim().toLowerCase();
    const base = (window.VRK_CC && window.VRK_CC.filterVisDirs)
      ? window.VRK_CC.filterVisDirs(S()?.visDirs || [])
      : (S()?.visDirs || []);
    const filtered = base.filter((d) => {
      if (!passesGlobalRoot(d.root_idx)) return false;
      if (q && !`${d.rel_dir} ${rootLabel(d.root_idx)}`.toLowerCase().includes(q)) return false;
      return true;
    });
    $("vt-info").textContent = `共 ${filtered.length} 个结果目录（iter 倒序排列）`;
    if (!filtered.length) {
      body.innerHTML = `<div class="empty">未找到匹配目录，也可点击右下角「任意目录」浏览 data/ 等文件夹。</div>`;
      return;
    }
    const tree = buildPathTree(filtered, (d) => d.root_idx, (d) => dirParent(d.rel_dir));
    const renderNode = (node, depth = 0) => {
      const fk = `vt:${node.key}`;
      const isCol = !q && UX.collapsed.has(fk);
      const pad = 6 + depth * 16;
      let html = `<div class="tree-picker-hdr" data-vt-toggle="${esc(fk)}" style="padding-left:${pad}px;">` +
        `<span class="tree-chev">${isCol ? "▸" : "▾"}</span>${depth === 0 ? "🗂 " : "📁 "}` +
        `<span class="tree-picker-name">${esc(node.name)}</span> <span class="muted">(${node.count})</span></div>`;
      if (isCol) return html;
      const leaves = (node.items || []).slice().sort((x, y) => {
        const ix = Number((x.rel_dir.match(/iter_(\d+)$/i) || [])[1] || -1);
        const iy = Number((y.rel_dir.match(/iter_(\d+)$/i) || [])[1] || -1);
        if (ix >= 0 || iy >= 0) return iy - ix;
        return (y.mtime || 0) - (x.mtime || 0);
      });
      for (const d of leaves) {
        const leaf = d.rel_dir.split("/").pop();
        html += `<div class="picker-item" data-vt-pick="${d.root_idx}::${esc(d.rel_dir)}" style="padding-left:${pad + 18}px;">` +
          `<span class="mono">🖼 ${esc(leaf)}</span>` +
          `<span class="muted mono" style="font-size:var(--text-caption);">${d.image_count} 张${d.has_modal_files ? " · RAW/EVT" : ""}</span></div>`;
      }
      for (const ch of (node.childList || [])) html += renderNode(ch, depth + 1);
      return html;
    };
    body.innerHTML = tree.map((n) => renderNode(n, 0)).join("");
    body.querySelectorAll("[data-vt-toggle]").forEach((el) => el.addEventListener("click", () => {
      const k = el.dataset.vtToggle;
      if (UX.collapsed.has(k)) UX.collapsed.delete(k); else UX.collapsed.add(k);
      saveCollapsed();
      renderVisTreeModal();
    }));
    body.querySelectorAll("[data-vt-pick]").forEach((el) => el.addEventListener("click", () => {
      const p = parseAbVal(el.dataset.vtPick);
      if (!p) return;
      setAbDirValue(UX.vtSide, p.rootIdx, p.relDir, true);
      $("vis-tree-backdrop").classList.remove("open");
      toast(`已设为 ${UX.vtSide.toUpperCase()} 目录`);
    }));
  }
  function openVisTree(side) {
    UX.vtSide = side;
    $("vt-title").textContent = side === "a" ? "树形选择目录 A（预测 / 新方案）" : "树形选择目录 B（对照 / LQ 输入）";
    if (!S()?.visDirs?.length && window.VRK_LOAD_VIS_DIRS) {
      window.VRK_LOAD_VIS_DIRS(false).then(renderVisTreeModal);
    } else {
      renderVisTreeModal();
    }
    $("vis-tree-backdrop").classList.add("open");
    setTimeout(() => $("vt-search")?.focus(), 20);
  }
  if ($("btn-ab-tree-a")) $("btn-ab-tree-a").addEventListener("click", () => openVisTree("a"));
  if ($("btn-ab-tree-b")) $("btn-ab-tree-b").addEventListener("click", () => openVisTree("b"));
  if ($("vt-search")) $("vt-search").addEventListener("input", renderVisTreeModal);
  if ($("vt-close")) $("vt-close").addEventListener("click", () => $("vis-tree-backdrop").classList.remove("open"));
  if ($("vt-cancel")) $("vt-cancel").addEventListener("click", () => $("vis-tree-backdrop").classList.remove("open"));
  if ($("vis-tree-backdrop")) $("vis-tree-backdrop").addEventListener("click", (ev) => { if (ev.target === $("vis-tree-backdrop")) $("vis-tree-backdrop").classList.remove("open"); });
  if ($("vt-expand-all")) $("vt-expand-all").addEventListener("click", () => {
    Array.from(UX.collapsed).filter((k) => k.startsWith("vt:")).forEach((k) => UX.collapsed.delete(k));
    saveCollapsed(); renderVisTreeModal();
  });
  if ($("vt-collapse-all")) $("vt-collapse-all").addEventListener("click", () => {
    const tree = buildPathTree(S()?.visDirs || [], (d) => d.root_idx, (d) => dirParent(d.rel_dir));
    collectAllBranchKeys(tree, "vt").forEach((k) => UX.collapsed.add(k));
    saveCollapsed(); renderVisTreeModal();
  });
  if ($("vt-browse-any")) $("vt-browse-any").addEventListener("click", () => {
    $("vis-tree-backdrop").classList.remove("open");
    window.VRK_PICK_DIR({
      title: `任意选择目录 ${UX.vtSide.toUpperCase()}（含 data/）`,
      rootIdx: UX.globalRoot !== "all" ? Number(UX.globalRoot) : 0,
      onPick: (rIdx, rel) => setAbDirValue(UX.vtSide, rIdx, rel, true),
    });
  });

  if ($("btn-ab-browse-a")) $("btn-ab-browse-a").addEventListener("click", () => window.VRK_PICK_DIR({
    title: "选择任意目录作为 A",
    rootIdx: getAbDir("a")?.rootIdx ?? (UX.globalRoot !== "all" ? Number(UX.globalRoot) : 0),
    relPath: getAbDir("a") ? dirParent(getAbDir("a").relDir) : "",
    onPick: (rIdx, rel) => setAbDirValue("a", rIdx, rel, true),
  }));
  if ($("btn-ab-browse-b")) $("btn-ab-browse-b").addEventListener("click", () => window.VRK_PICK_DIR({
    title: "选择任意目录作为 B / LQ",
    rootIdx: getAbDir("b")?.rootIdx ?? (UX.globalRoot !== "all" ? Number(UX.globalRoot) : 0),
    relPath: getAbDir("b") ? dirParent(getAbDir("b").relDir) : "",
    onPick: (rIdx, rel) => setAbDirValue("b", rIdx, rel, true),
  }));
  if ($("btn-ab-swap")) $("btn-ab-swap").addEventListener("click", () => {
    const pa = getAbDir("a"), pb = getAbDir("b");
    if (!pa && !pb) return;
    const st = S();
    st.abDirA = pb ? { ...pb } : null;
    st.abDirB = pa ? { ...pa } : null;
    syncAbChips();
    if (st.abDirA && st.abDirB && window.VRK_LOAD_AB_PAIRS) window.VRK_LOAD_AB_PAIRS();
  });

  // Saved LQ presets (single flow: picking dropdown or folder immediately updates B and pairs)
  function renderLqRefs(refs) {
    const sel = $("ab-lq-select");
    if (!sel) return;
    const list = refs || S()?.overview?.lq_refs || [];
    const prev = sel.value || localStorage.getItem(LS_LAST_LQ) || "";
    sel.innerHTML = `<option value="">常用 LQ 预设 (${list.length})…</option>` +
      list.map((r) => `<option value="${esc(r.id)}" data-root="${r.root_idx}" data-rel="${esc(r.rel_dir)}" title="R${r.root_idx}: ${esc(r.rel_dir)}">${esc(r.label)} · R${r.root_idx}</option>`).join("");
    if (prev && list.some((r) => r.id === prev)) sel.value = prev;
  }
  if ($("ab-lq-select")) $("ab-lq-select").addEventListener("change", () => {
    const sel = $("ab-lq-select");
    localStorage.setItem(LS_LAST_LQ, sel.value || "");
    const opt = sel.selectedOptions?.[0];
    if (opt && opt.dataset.rel !== undefined && opt.value) {
      setAbDirValue("b", Number(opt.dataset.root), opt.dataset.rel, true);
      if (!getAbDir("a")) toast("已加载常用 LQ 到 B 侧，请再选择 A 侧输出");
    }
  });
  if ($("btn-ab-pick-lq")) $("btn-ab-pick-lq").addEventListener("click", () => {
    const curB = getAbDir("b");
    window.VRK_PICK_DIR({
      title: "选择 LQ / 网络输入基准文件夹",
      rootIdx: curB?.rootIdx ?? (UX.globalRoot !== "all" ? Number(UX.globalRoot) : 0),
      relPath: curB ? dirParent(curB.relDir) : "",
      onPick: (rIdx, rel) => {
        if ($("ab-lq-select")) $("ab-lq-select").value = "";
        setAbDirValue("b", rIdx, rel, true);
        toast(`已将 B 设为 LQ: ${rel.split("/").pop() || "/"}`);
      },
    });
  });
  if ($("btn-ab-save-lq")) $("btn-ab-save-lq").addEventListener("click", async () => {
    const pb = getAbDir("b");
    if (!pb) { toast("请先在 B 侧选好 LQ 文件夹"); return; }
    const defLabel = pb.relDir ? (pb.relDir.split("/").slice(-2).join("/") || pb.relDir) : rootLabel(pb.rootIdx);
    const label = prompt("请输入该 LQ 输入目录的展示名称：", defLabel);
    if (!label || !label.trim()) return;
    try {
      const res = await apiPost("/api/actions/lq/save", { label: label.trim(), root_idx: pb.rootIdx, rel_dir: pb.relDir });
      if (S()?.overview) S().overview.lq_refs = res.lq_refs;
      renderLqRefs(res.lq_refs);
      const saved = (res.lq_refs || []).find((x) => x.root_idx === pb.rootIdx && x.rel_dir === pb.relDir);
      if (saved && $("ab-lq-select")) { $("ab-lq-select").value = saved.id; localStorage.setItem(LS_LAST_LQ, saved.id); }
      toast("已收藏常用 LQ 文件夹");
    } catch (e) { toast("收藏失败: " + e.message); }
  });
  if ($("btn-ab-del-lq")) $("btn-ab-del-lq").addEventListener("click", async () => {
    const id = $("ab-lq-select")?.value;
    if (!id) { toast("请先选择要删除的 LQ 预设"); return; }
    try {
      const res = await apiPost("/api/actions/lq/delete", { id });
      if (S()?.overview) S().overview.lq_refs = res.lq_refs;
      localStorage.removeItem(LS_LAST_LQ);
      renderLqRefs(res.lq_refs);
      toast("已删除 LQ 预设");
    } catch (e) { toast("删除失败: " + e.message); }
  });

  function openAbDir(side, rootIdx, relDir) {
    window.VRK_SWITCH_TAB("ab");
    setAbDirValue(side, rootIdx, relDir, true);
  }
  function openAbVsLq(rootIdx, relDir) {
    window.VRK_SWITCH_TAB("ab");
    setAbDirValue("a", rootIdx, relDir, false);
    const sel = $("ab-lq-select");
    const opt = sel?.selectedOptions?.[0];
    if (opt && opt.value && opt.dataset.rel !== undefined) {
      setAbDirValue("b", Number(opt.dataset.root), opt.dataset.rel, true);
      toast("已加载实验输出 vs 常用 LQ");
    } else {
      toast("已将实验输出填入 A，请点「选择 LQ 文件夹」");
    }
  }

  function exitAbTools() {
    UX.roiMode = false; UX.roiDragging = false;
    UX.panMode = false; UX.panning = false;
    $("ab-roi-fft-btn")?.classList.remove("primary");
    $("ab-pan-toggle")?.classList.remove("primary");
    if ($("ab-roi-box")) $("ab-roi-box").style.display = "none";
    syncAbCursor();
  }
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && (UX.roiMode || UX.panMode)) {
      exitAbTools();
    }
  });

  // ---------- 5. A/B Pan, Ctrl+Wheel Zoom & Drag-Box ROI 2D FFT ----------
  function syncAbCursor() {
    const vp = $("ab-viewport");
    if (!vp) return;
    vp.style.cursor = UX.roiMode ? "crosshair" : (UX.panMode ? "grab" : "");
  }
  if ($("ab-pan-toggle")) $("ab-pan-toggle").addEventListener("click", () => {
    UX.panMode = !UX.panMode;
    if (UX.panMode) { UX.roiMode = false; $("ab-roi-fft-btn")?.classList.remove("primary"); }
    $("ab-pan-toggle").classList.toggle("primary", UX.panMode);
    syncAbCursor();
  });
  if ($("ab-roi-fft-btn")) $("ab-roi-fft-btn").addEventListener("click", () => {
    UX.roiMode = !UX.roiMode;
    if (UX.roiMode) { UX.panMode = false; $("ab-pan-toggle")?.classList.remove("primary"); toast("在图像上拖拽框选区域即可计算局部 2D FFT"); }
    $("ab-roi-fft-btn").classList.toggle("primary", UX.roiMode);
    if (!UX.roiMode && $("ab-roi-box")) $("ab-roi-box").style.display = "none";
    syncAbCursor();
  });
  if ($("ab-reset-view")) $("ab-reset-view").addEventListener("click", () => {
    const st = S();
    st.abZoomIdx = 0; st.abPanX = 0; st.abPanY = 0;
    if (window.VRK_APPLY_AB_VIEW) window.VRK_APPLY_AB_VIEW();
  });
  if ($("ab-stage")) $("ab-stage").addEventListener("wheel", (ev) => {
    if (!ev.ctrlKey && !ev.metaKey) return;
    ev.preventDefault();
    const st = S();
    if (ev.deltaY < 0) st.abZoomIdx = Math.min(st.abZooms.length - 1, st.abZoomIdx + 1);
    else st.abZoomIdx = Math.max(0, st.abZoomIdx - 1);
    if (st.abZooms[st.abZoomIdx] === 1) { st.abPanX = 0; st.abPanY = 0; }
    if (window.VRK_APPLY_AB_VIEW) window.VRK_APPLY_AB_VIEW();
  }, { passive: false });

  function handleAbPointerDown(ev) {
    const vp = $("ab-viewport");
    const st = S();
    if (UX.roiMode) {
      ev.preventDefault();
      const r = vp.getBoundingClientRect();
      UX.roiDragging = true;
      UX.roiStart = { x: Math.max(0, Math.min(1, (ev.clientX - r.left) / Math.max(r.width, 1))), y: Math.max(0, Math.min(1, (ev.clientY - r.top) / Math.max(r.height, 1))) };
      UX.roiRectNorm = { x: UX.roiStart.x, y: UX.roiStart.y, w: 0, h: 0 };
      const box = $("ab-roi-box");
      if (box) { box.style.display = "block"; box.style.left = `${UX.roiStart.x * 100}%`; box.style.top = `${UX.roiStart.y * 100}%`; box.style.width = "0%"; box.style.height = "0%"; }
      try { vp.setPointerCapture(ev.pointerId); } catch (_) {}
      return true;
    }
    if (UX.panMode || ev.shiftKey) {
      ev.preventDefault();
      UX.panning = true;
      UX.panStart = { x: ev.clientX, y: ev.clientY, tx: st.abPanX || 0, ty: st.abPanY || 0 };
      try { vp.setPointerCapture(ev.pointerId); } catch (_) {}
      return true;
    }
    return false;
  }
  function handleAbPointerMove(ev) {
    const vp = $("ab-viewport");
    const st = S();
    if (UX.roiDragging) {
      const r = vp.getBoundingClientRect();
      const cx = Math.max(0, Math.min(1, (ev.clientX - r.left) / Math.max(r.width, 1)));
      const cy = Math.max(0, Math.min(1, (ev.clientY - r.top) / Math.max(r.height, 1)));
      const x = Math.min(UX.roiStart.x, cx), y = Math.min(UX.roiStart.y, cy);
      const w = Math.abs(cx - UX.roiStart.x), h = Math.abs(cy - UX.roiStart.y);
      UX.roiRectNorm = { x, y, w, h };
      const box = $("ab-roi-box");
      if (box) { box.style.left = `${x * 100}%`; box.style.top = `${y * 100}%`; box.style.width = `${w * 100}%`; box.style.height = `${h * 100}%`; }
      return true;
    }
    if (UX.panning) {
      st.abPanX = UX.panStart.tx + (ev.clientX - UX.panStart.x);
      st.abPanY = UX.panStart.ty + (ev.clientY - UX.panStart.y);
      if (window.VRK_APPLY_AB_VIEW) window.VRK_APPLY_AB_VIEW();
      return true;
    }
    return false;
  }
  function handleAbPointerUp() {
    if (UX.panning) UX.panning = false;
    if (UX.roiDragging) {
      UX.roiDragging = false;
      const r = UX.roiRectNorm;
      const box = $("ab-roi-box");
      if (box) box.style.display = "none";
      if (r && r.w >= 0.02 && r.h >= 0.02 && window.VRK_PROD?.openFftForRoi) {
        window.VRK_PROD.openFftForRoi(r.x, r.y, r.w, r.h);
      }
      UX.roiMode = false;
      $("ab-roi-fft-btn")?.classList.remove("primary");
      syncAbCursor();
    }
  }

  // ---------- 6. File Organizer Left Directory Tree ----------
  async function loadFmTree(force) {
    const treeEl = $("fm-tree");
    if (!treeEl) return;
    const rootIdx = Number($("fm-root")?.value || 0);
    if (!UX.fmTreeInitRoots.has(rootIdx)) {
      UX.fmTreeInitRoots.add(rootIdx);
      UX.fmTreeExpanded.add(`${rootIdx}:`);
    }
    if (force) UX.fmTreeCache.clear();
    const renderNode = async (rel, depth) => {
      const ck = `${rootIdx}:${rel}`;
      if (!UX.fmTreeCache.has(ck)) {
        try {
          const res = await apiGet(`/api/browse?root=${rootIdx}&path=${encodeURIComponent(rel)}&kind=dir`);
          UX.fmTreeCache.set(ck, (res.entries || []).filter((e) => e.is_dir));
        } catch { UX.fmTreeCache.set(ck, []); }
      }
      const isExp = UX.fmTreeExpanded.has(ck);
      const active = (window.VRK_CC?.getFmPath ? window.VRK_CC.getFmPath() : "") === rel;
      const pad = 6 + depth * 12;
      const nm = rel ? rel.split("/").pop() : rootLabel(rootIdx);
      let html = `<div class="fm-tree-item ${active ? "active" : ""}" data-fmt-path="${esc(rel)}" style="padding-left:${pad}px;">` +
        `<span class="tree-chev" data-fmt-tog="${esc(ck)}">${isExp ? "▾" : "▸"}</span>` +
        `<span>${rel === "" ? "🗂 " : "📁 "}${esc(nm)}</span></div>`;
      if (isExp) {
        const dirs = UX.fmTreeCache.get(ck) || [];
        for (const d of dirs.slice(0, 60)) {
          html += await renderNode(d.rel_path, depth + 1);
        }
      }
      return html;
    };
    treeEl.innerHTML = await renderNode("", 0);
    treeEl.querySelectorAll("[data-fmt-tog]").forEach((sp) => sp.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const k = sp.dataset.fmtTog;
      if (UX.fmTreeExpanded.has(k)) UX.fmTreeExpanded.delete(k); else UX.fmTreeExpanded.add(k);
      loadFmTree(false);
    }));
    treeEl.querySelectorAll("[data-fmt-path]").forEach((row) => row.addEventListener("click", () => {
      const p = row.dataset.fmtPath;
      UX.fmTreeExpanded.add(`${rootIdx}:${p}`);
      if (window.VRK_CC?.setFmPath) window.VRK_CC.setFmPath(p);
    }));
  }
  function syncFmTreeActive(force = false) {
    const rootIdx = Number($("fm-root")?.value || 0);
    const curPath = String(window.VRK_CC?.getFmPath ? window.VRK_CC.getFmPath() : "").replace(/^\/+|\/+$/g, "");
    UX.fmTreeInitRoots.add(rootIdx);
    UX.fmTreeExpanded.add(`${rootIdx}:`);
    if (curPath) {
      const parts = curPath.split("/").filter(Boolean);
      let acc = "";
      for (const p of parts) {
        acc = acc ? `${acc}/${p}` : p;
        UX.fmTreeExpanded.add(`${rootIdx}:${acc}`);
      }
    }
    return loadFmTree(Boolean(force));
  }
  function refreshVisTreeIfOpen() {
    if ($("vis-tree-backdrop")?.classList.contains("open")) {
      renderVisTreeModal();
    }
  }
  if ($("fm-tree-refresh")) $("fm-tree-refresh").addEventListener("click", () => loadFmTree(true));
  if ($("fm-root")) $("fm-root").addEventListener("change", () => loadFmTree(false));

  // ---------- 7. Task Queue: Fill From Existing Experiment ----------
  function syncQueueFromExp(exps) {
    const sel = $("q-from-exp");
    if (!sel) return;
    const list = exps || [];
    const sig = JSON.stringify(list.map((e) => [e.id, e.root_idx || 0, e.rel_dir, e.name, e.meta?.alias || ""]));
    if (sig === UX._lastQueueExpSig) return;
    UX._lastQueueExpSig = sig;
    const prev = sel.value;
    sel.innerHTML = `<option value="">从已有实验填入目录…</option>` +
      list.map((e) => `<option value="${e.root_idx || 0}::${esc(e.rel_dir)}" data-name="${esc(e.name)}">${esc(e.meta?.alias || e.name)} (R${e.root_idx || 0})</option>`).join("");
    if (prev && Array.from(sel.options).some((o) => o.value === prev)) sel.value = prev;
  }
  if ($("q-from-exp")) $("q-from-exp").addEventListener("change", () => {
    const p = parseAbVal($("q-from-exp").value);
    if (!p) return;
    if ($("q-root")) $("q-root").value = String(p.rootIdx);
    if ($("q-workdir")) $("q-workdir").value = p.relDir;
    const nm = $("q-from-exp").selectedOptions?.[0]?.dataset?.name || "";
    if ($("q-name") && !$("q-name").value.trim() && nm) $("q-name").value = `${nm}_next`.replace(/[^A-Za-z0-9._-]/g, "_");
    toast("已填入实验工作目录");
  });

  // Expose API
  window.VRK_UX = {
    buildPathTree,
    collectAllBranchKeys,
    renderTreeRows,
    dirParent,
    rootLabel,
    passesGlobalRoot,
    isCollapsed: (k) => UX.collapsed.has(k),
    toggleCollapsed: (k) => { if (UX.collapsed.has(k)) UX.collapsed.delete(k); else UX.collapsed.add(k); saveCollapsed(); },
    expandPrefix: (prefix) => { Array.from(UX.collapsed).filter((k) => k.startsWith(prefix)).forEach((k) => UX.collapsed.delete(k)); saveCollapsed(); },
    collapseKeys: (keys) => { keys.forEach((k) => UX.collapsed.add(k)); saveCollapsed(); },
    expandedScenes: UX.expandedScenes,
    renderCurveRunPicker,
    syncAbChips,
    renderLqRefs,
    openAbDir,
    openAbVsLq,
    exitAbTools,
    loadFmTree,
    syncFmTreeActive,
    refreshVisTreeIfOpen,
    syncQueueFromExp,
    handleAbPointerDown,
    handleAbPointerMove,
    handleAbPointerUp,
    onOverview: (data) => {
      renderLqRefs(data.lq_refs || []);
      syncQueueFromExp(data.experiments || []);
    },
    onTab: (tab) => {
      if (tab === "files") loadFmTree(false);
      if (tab === "ab") syncAbChips();
    },
  };

  if (S()?.overview) {
    renderLqRefs(S().overview.lq_refs || []);
    syncQueueFromExp(S().overview.experiments || []);
  }
})();
