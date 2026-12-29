/* Lab532-VisionResearchKit v0.7.0 · Daily Productivity & Watchdog Layer.
 * Adds:
 * - GPU <-> tmux <-> Experiment clickable linkage & log Follow 3s + keyword highlight
 * - Multi-metric curves (1 / 2 / 4 grid), Best markers, Baseline delta, & localStorage presets
 * - A/B Residual Heatmap (Inferno), Pixel Probe HUD, & 2D FFT Spectrum comparison modal
 * - Lightweight Single-Node GPU Auto-Queue UI (tmux-backed)
 * - DingTalk / Multi-Channel Webhook Notifier configuration & delivery history
 * - Global Command Palette (Ctrl/Cmd+K)
 */
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  const fmtTime = (ts) => ts ? new Date(ts * 1000).toLocaleString("zh-CN", { hour12:false }) : "-";
  const fmtNum = (v) => { if (v == null) return "-"; if (typeof v === "string") return v; if (v === 0) return "0"; return (Math.abs(v) >= 100 || Math.abs(v) < 0.001) ? v.toExponential(2) : Number(v).toPrecision(4); };
  const S = () => window.VRK_STATE;
  const H = () => window.VRK_HOOKS;
  const toast = (m) => (H() && H().toast) ? H().toast(m) : null;
  const apiGet = (u) => H().apiGet(u);
  const apiPost = (u, b) => H().apiPost(u, b);

  const P = {
    logFollowTimer: null,
    curveLayout: [1, 2, 4].includes(Number(localStorage.getItem("vrk_curve_layout"))) ? Number(localStorage.getItem("vrk_curve_layout")) : 1,
    curveSubMetrics: ["", "", "", ""],
    abResidualOn: false,
    abGain: 5,
    abProbeOn: false,
    probeTimer: null,
    probeInFlight: false,
    queueState: null,
    notifyCfg: null,
    cmdkIdx: 0,
    cmdkItems: [],
  };

  // ---------- 1. GPU <-> tmux <-> Experiment Linkage ----------
  function renderGpuProcs(g) {
    const procs = g.processes || [];
    if (!procs.length) return "空闲";
    return procs.map((p) => {
      const user = p.user ? ` @${esc(p.user)}` : "";
      const base = `<span>${esc(p.name)}(#${p.pid}, ${p.mem_mib ?? "?"}M)${user}</span>`;
      const tm = p.tmux_session
        ? `<button class="link-chip tmux" data-jump-tmux="${esc(p.tmux_session)}" title="查看 tmux 会话输出">tmux:${esc(p.tmux_session)}</button>`
        : "";
      const etaTxt = p.exp_eta ? ` · ETA ${esc(p.exp_eta)}` : "";
      const ex = p.exp_id
        ? `<button class="link-chip exp" data-jump-exp="${esc(p.exp_id)}" data-jump-exp-name="${esc(p.exp_name || "")}" title="打开日志 / 实验">${esc(p.exp_name || "exp")}${etaTxt}</button>`
        : "";
      return `<div class="gpu-proc-row">${base}${tm}${ex}</div>`;
    }).join("");
  }

  document.addEventListener("click", (ev) => {
    const tm = ev.target.closest("[data-jump-tmux]");
    if (tm && window.VRK_OPEN_TMUX_PANE) {
      ev.preventDefault();
      window.VRK_OPEN_TMUX_PANE(tm.dataset.jumpTmux);
      return;
    }
    const ex = ev.target.closest("[data-jump-exp]");
    if (ex && window.VRK_OPEN_LOG_TAIL) {
      ev.preventDefault();
      window.VRK_OPEN_LOG_TAIL(ex.dataset.jumpExp, ex.dataset.jumpExpName || "exp");
    }
  });

  // ---------- 2. Log Highlight + Follow 3s ----------
  function renderLogLines(lines) {
    return (lines || []).map((ln) => {
      const safe = esc(ln);
      if (/(Traceback|CUDA out of memory|OutOfMemoryError|RuntimeError|\bERROR\b|\bCRITICAL\b|\bnan\b|\bNaN\b|\binf\b|SIGKILL|Killed\b)/i.test(ln)) {
        return `<span class="log-err">${safe}</span>`;
      }
      if (/(\bWARN(?:ING)?\b|stalled|stall|timeout|retry)/i.test(ln)) {
        return `<span class="log-warn">${safe}</span>`;
      }
      if (/(End of training|Training finished|Finish training|saved|checkpoint)/i.test(ln)) {
        return `<span class="log-ok">${safe}</span>`;
      }
      if (/(Validation\s+|#\s*psnr|#\s*ssim|psnr[:=]|ssim[:=])/i.test(ln)) {
        return `<span class="log-val">${safe}</span>`;
      }
      return safe;
    }).join("\n");
  }

  function syncLogFollow() {
    clearInterval(P.logFollowTimer);
    P.logFollowTimer = null;
    const cb = $("log-follow-cb");
    if (!cb || !cb.checked) return;
    P.logFollowTimer = setInterval(() => {
      const st = S();
      if (!st || st.activeTab !== "overview" || !st.activeLogRunId || !$("log-drawer").classList.contains("open")) return;
      const title = $("log-drawer-title").textContent.replace(/^日志尾部:\s*/, "");
      window.VRK_OPEN_LOG_TAIL(st.activeLogRunId, title, { keepPos: true });
    }, 3000);
  }
  if ($("log-follow-cb")) $("log-follow-cb").addEventListener("change", syncLogFollow);
  document.querySelectorAll("[data-close-drawer='log-drawer']").forEach((b) => b.addEventListener("click", () => {
    if ($("log-follow-cb")) $("log-follow-cb").checked = false;
    syncLogFollow();
  }));

  // ---------- 3. Multi-Metric Curves + Best Point + Baseline Δ + Presets ----------
  const PRESET_KEY = "vrk_curve_presets";
  function loadPresets() {
    try { return JSON.parse(localStorage.getItem(PRESET_KEY) || "[]"); } catch { return []; }
  }
  function savePresets(list) {
    try { localStorage.setItem(PRESET_KEY, JSON.stringify(list)); } catch {}
  }
  function renderPresetOptions() {
    const sel = $("curve-preset-sel");
    if (!sel) return;
    const list = loadPresets();
    const cur = sel.value;
    sel.innerHTML = `<option value="">对比组预设 (${list.length})…</option>` +
      list.map((p, i) => `<option value="${i}">${esc(p.name)}</option>`).join("");
    if (cur && Number(cur) < list.length) sel.value = cur;
  }
  function lowerIsBetter(metric) {
    return /(loss|l_pix|l_percep|l_gan|l_total|mse|mae|rmse|err|lpips|niqe)/i.test(String(metric || ""));
  }
  function collectMetricKeys() {
    const st = S();
    const keys = [];
    const seen = new Set();
    st.selectedRuns.forEach((id) => {
      const d = st.runMetricsCache[id];
      if (!d) return;
      (d.metric_keys || []).forEach((k) => { if (!seen.has(k)) { seen.add(k); keys.push(k); } });
    });
    return keys;
  }
  function syncBaselineOptions() {
    const sel = $("curve-baseline");
    if (!sel) return;
    const st = S();
    const prev = sel.value;
    const nameMap = {};
    (st.overview?.experiments || []).forEach((e) => { nameMap[e.id] = e.meta?.alias || e.name; });
    const ids = Array.from(st.selectedRuns);
    sel.innerHTML = `<option value="">无</option>` + ids.map((id) => `<option value="${esc(id)}">${esc(nameMap[id] || id)}</option>`).join("");
    if (prev && ids.includes(prev)) sel.value = prev;
  }

  function buildTracesForMetric(metric, alpha, logY) {
    const st = S();
    const colors = H().COLORS;
    const ema = H().emaSmooth;
    const nameMap = {};
    (st.overview?.experiments || []).forEach((e) => { nameMap[e.id] = e.meta?.alias || e.name; });
    const lib = lowerIsBetter(metric);
    const traces = [];
    Array.from(st.selectedRuns).forEach((id, i) => {
      const d = st.runMetricsCache[id];
      if (!d || !metric) return;
      let xs = [], ys = [];
      if (d.series && d.series[metric]) { xs = d.steps; ys = ema(d.series[metric], alpha); }
      else if (d.val_series && d.val_series[metric]) { xs = d.val_series[metric].map((p) => p.iter); ys = d.val_series[metric].map((p) => typeof p.value === "number" ? p.value : null); }
      const pts = [];
      let best = null;
      for (let j = 0; j < xs.length; j++) {
        const y = ys[j];
        if (typeof y !== "number" || !Number.isFinite(y) || (logY && y <= 0)) continue;
        const pt = { x: xs[j], y: logY ? Math.log10(y) : y, raw: y };
        pts.push(pt);
        if (best === null || (lib ? y < best.raw : y > best.raw)) best = pt;
      }
      if (pts.length) traces.push({ id, name: nameMap[id] || id, color: colors[i % colors.length], pts, best, lib });
    });
    return traces;
  }

  function renderSvgChart(svgEl, traces, logY, W, Hh) {
    const pad = { l: 64, r: 22, t: 18, b: 36 };
    if (!traces.length) {
      svgEl.innerHTML = `<text x="${W / 2}" y="${Hh / 2}" text-anchor="middle" fill="var(--muted)" font-size="14">请选择包含该指标的实验</text>`;
      return null;
    }
    let xMin = Infinity, xMax = -Infinity, yMin = Infinity, yMax = -Infinity;
    traces.forEach((t) => t.pts.forEach((p) => {
      if (p.x < xMin) xMin = p.x; if (p.x > xMax) xMax = p.x;
      if (p.y < yMin) yMin = p.y; if (p.y > yMax) yMax = p.y;
    }));
    if (xMin === xMax) { xMin -= 1; xMax += 1; }
    if (yMin === yMax) { const d = Math.abs(yMin) * 0.1 || 1; yMin -= d; yMax += d; }
    else { const m = (yMax - yMin) * 0.08; yMin -= m; yMax += m; }
    const sx = (x) => pad.l + ((x - xMin) / (xMax - xMin)) * (W - pad.l - pad.r);
    const sy = (y) => pad.t + (1 - (y - yMin) / (yMax - yMin)) * (Hh - pad.t - pad.b);

    let grid = "";
    for (let k = 0; k <= 4; k++) {
      const yv = yMin + (k / 4) * (yMax - yMin), py = sy(yv);
      grid += `<line x1="${pad.l}" y1="${py}" x2="${W - pad.r}" y2="${py}" stroke="var(--border)" stroke-dasharray="3,3"/>` +
        `<text x="${pad.l - 8}" y="${py + 4}" text-anchor="end" fill="var(--muted)" font-size="11" font-family="var(--mono)">${esc(fmtNum(logY ? Math.pow(10, yv) : yv))}</text>`;
    }
    for (let k = 0; k <= 5; k++) {
      const xv = xMin + (k / 5) * (xMax - xMin), px = sx(xv);
      grid += `<line x1="${px}" y1="${pad.t}" x2="${px}" y2="${Hh - pad.b}" stroke="var(--border)" stroke-dasharray="3,3"/>` +
        `<text x="${px}" y="${Hh - pad.b + 17}" text-anchor="middle" fill="var(--muted)" font-size="11" font-family="var(--mono)">${Math.round(xv).toLocaleString()}</text>`;
    }
    const paths = traces.map((t) => {
      const dStr = t.pts.map((p, idx) => `${idx === 0 ? "M" : "L"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(" ");
      const bestDot = t.best
        ? `<circle cx="${sx(t.best.x).toFixed(1)}" cy="${sy(t.best.y).toFixed(1)}" r="4.5" fill="var(--bg-cell)" stroke="${t.color}" stroke-width="2.2"><title>Best ${esc(t.name)}: ${esc(fmtNum(t.best.raw))} @ ${Math.round(t.best.x)}</title></circle>`
        : "";
      return `<path d="${dStr}" fill="none" stroke="${t.color}" stroke-width="2" stroke-linejoin="round"/>${bestDot}`;
    }).join("");
    svgEl.innerHTML = grid + paths + `<line class="svg-cross-line" x1="0" y1="${pad.t}" x2="0" y2="${Hh - pad.b}" stroke="var(--muted)" stroke-width="1" stroke-dasharray="2,2" visibility="hidden"/>`;
    return { traces, xMin, xMax, W, H: Hh, pad };
  }

  function renderLegendHtml(traces, baselineId) {
    const base = baselineId ? traces.find((t) => t.id === baselineId) : null;
    return traces.map((t) => {
      const bestTxt = t.best ? ` · best ${fmtNum(t.best.raw)}@${Math.round(t.best.x)}` : "";
      let deltaTxt = "";
      if (base && base.id !== t.id && base.best && t.best) {
        const diff = t.best.raw - base.best.raw;
        const sign = diff > 0 ? "+" : "";
        deltaTxt = ` <span class="muted">(${sign}${fmtNum(diff)})</span>`;
      }
      return `<span class="legend-item"><span class="swatch" style="background:${t.color};"></span><span class="mono">${esc(t.name)}${bestTxt}${deltaTxt}</span></span>`;
    }).join("");
  }

  function renderMultiChartCardHtml(i, m, keys) {
    const opts = keys.map((k) => `<option value="${esc(k)}" ${k === m ? "selected" : ""}>${esc(k)}</option>`).join("");
    return `<div class="mini-chart-card"><div class="mini-chart-head"><select data-cm-idx="${i}">${opts}</select><span class="muted mono" style="font-size:var(--text-caption);">${lowerIsBetter(m) ? "↓ 越低越好" : "↑ 越高越好"}</span></div><div class="chart-wrap" style="padding:0;border:0;background:transparent;"><svg id="mini-svg-${i}" viewBox="0 0 640 260" style="width:100%;height:auto;display:block;"></svg><div id="mini-tip-${i}" class="chart-tooltip"></div></div><div id="mini-leg-${i}" class="legend" style="margin-top:4px;font-size:0.72rem;"></div></div>`;
  }
  function attachSvgHover(svgEl, tipEl, cd) {
    if (!svgEl || !tipEl) return;
    svgEl.onmousemove = (ev) => {
      if (!cd) return;
      const rect = svgEl.getBoundingClientRect();
      const mx = ((ev.clientX - rect.left) / Math.max(rect.width, 1)) * cd.W;
      if (mx < cd.pad.l || mx > cd.W - cd.pad.r) { tipEl.style.display = "none"; return; }
      const xVal = cd.xMin + ((mx - cd.pad.l) / Math.max(cd.W - cd.pad.l - cd.pad.r, 1)) * (cd.xMax - cd.xMin);
      const cl = svgEl.querySelector(".svg-cross-line");
      if (cl) { cl.setAttribute("x1", mx); cl.setAttribute("x2", mx); cl.setAttribute("visibility", "visible"); }
      tipEl.innerHTML = `<div style="font-weight:700;margin-bottom:2px;">iter ≈ ${Math.round(xVal).toLocaleString()}</div>` +
        cd.traces.map((t) => {
          let best = t.pts[0];
          for (const p of t.pts) if (Math.abs(p.x - xVal) < Math.abs(best.x - xVal)) best = p;
          return `<div style="color:${t.color};">${esc(t.name)}: ${esc(fmtNum(best.raw))}</div>`;
        }).join("");
      tipEl.style.display = "block";
      tipEl.style.left = Math.min(rect.width - 210, Math.max(6, ev.clientX - rect.left + 12)) + "px";
      tipEl.style.top = Math.max(6, ev.clientY - rect.top - 10) + "px";
    };
    svgEl.onmouseleave = () => {
      tipEl.style.display = "none";
      const cl = svgEl.querySelector(".svg-cross-line");
      if (cl) cl.setAttribute("visibility", "hidden");
    };
  }
  function renderCurves() {
    syncBaselineOptions();
    renderPresetOptions();
    const alpha = parseFloat($("curve-smooth").value || "0.6");
    const logY = $("curve-logy").checked;
    const baseId = $("curve-baseline") ? $("curve-baseline").value : "";
    $("curve-smooth-val").textContent = alpha.toFixed(2);

    const singleWrap = $("chart-wrap");
    const singleLeg = $("curve-legend");
    const multiGrid = $("curves-multi-grid");

    if (P.curveLayout === 1) {
      singleWrap.style.display = "block";
      singleLeg.style.display = "flex";
      multiGrid.style.display = "none";
      const metric = $("curve-metric").value;
      const traces = buildTracesForMetric(metric, alpha, logY);
      const cd = renderSvgChart($("curve-svg"), traces, logY, 900, 380);
      S().chartData = cd;
      attachSvgHover($("curve-svg"), $("chart-tooltip"), cd);
      singleLeg.innerHTML = renderLegendHtml(traces, baseId);
      return;
    }

    singleWrap.style.display = "none";
    singleLeg.style.display = "none";
    multiGrid.style.display = "grid";
    const keys = collectMetricKeys();
    const count = P.curveLayout;
    for (let i = 0; i < count; i++) {
      if (!P.curveSubMetrics[i] || !keys.includes(P.curveSubMetrics[i])) {
        P.curveSubMetrics[i] = keys[i] || keys[0] || "";
      }
    }
    multiGrid.innerHTML = Array.from({ length: count }).map((_, i) => renderMultiChartCardHtml(i, P.curveSubMetrics[i], keys)).join("");
    multiGrid.querySelectorAll("[data-cm-idx]").forEach((sel) => sel.addEventListener("change", () => {
      P.curveSubMetrics[Number(sel.dataset.cmIdx)] = sel.value;
      renderCurves();
    }));
    for (let i = 0; i < count; i++) {
      const m = P.curveSubMetrics[i];
      const traces = buildTracesForMetric(m, alpha, logY);
      const cd = renderSvgChart($(`mini-svg-${i}`), traces, logY, 640, 260);
      attachSvgHover($(`mini-svg-${i}`), $(`mini-tip-${i}`), cd);
      $(`mini-leg-${i}`).innerHTML = renderLegendHtml(traces, baseId);
    }
  }

  function syncCurveLayoutBtns() {
    document.querySelectorAll("[data-clayout]").forEach((b) => {
      const act = Number(b.dataset.clayout) === P.curveLayout;
      b.classList.toggle("active", act);
      b.setAttribute("aria-pressed", act ? "true" : "false");
    });
  }
  syncCurveLayoutBtns();
  document.querySelectorAll("[data-clayout]").forEach((btn) => btn.addEventListener("click", () => {
    P.curveLayout = Number(btn.dataset.clayout) || 1;
    localStorage.setItem("vrk_curve_layout", String(P.curveLayout));
    syncCurveLayoutBtns();
    renderCurves();
  }));
  if ($("curve-baseline")) $("curve-baseline").addEventListener("change", renderCurves);
  if ($("btn-curve-preset-save")) $("btn-curve-preset-save").addEventListener("click", () => {
    const st = S();
    if (!st.selectedRuns.size) { toast("请先勾选至少一个实验"); return; }
    const name = prompt("请输入对比组预设名称：", `对比组_${new Date().toLocaleDateString("zh-CN")}`);
    if (!name || !name.trim()) return;
    const list = loadPresets();
    list.push({
      name: name.trim(),
      runIds: Array.from(st.selectedRuns),
      metric: $("curve-metric").value,
      layout: P.curveLayout,
      subMetrics: P.curveSubMetrics.slice(),
    });
    savePresets(list);
    renderPresetOptions();
    toast("已保存对比组预设");
  });
  if ($("curve-preset-sel")) $("curve-preset-sel").addEventListener("change", () => {
    const idx = $("curve-preset-sel").value;
    if (idx === "") return;
    const list = loadPresets();
    const p = list[Number(idx)];
    if (!p) return;
    const st = S();
    st.selectedRuns.clear();
    (p.runIds || []).forEach((id) => st.selectedRuns.add(id));
    P.curveLayout = p.layout || 1;
    if (Array.isArray(p.subMetrics)) P.curveSubMetrics = p.subMetrics.slice();
    document.querySelectorAll("[data-clayout]").forEach((b) => b.classList.toggle("active", Number(b.dataset.clayout) === P.curveLayout));
    if (st.overview) H().renderCurveRunPicker(st.overview.experiments);
    H().fetchSelectedMetrics().then(() => {
      if (p.metric && $("curve-metric")) $("curve-metric").value = p.metric;
      renderCurves();
    });
  });
  if ($("btn-curve-preset-del")) $("btn-curve-preset-del").addEventListener("click", () => {
    const idx = $("curve-preset-sel").value;
    if (idx === "") { toast("请先选择一个预设"); return; }
    const list = loadPresets();
    list.splice(Number(idx), 1);
    savePresets(list);
    renderPresetOptions();
    toast("已删除预设");
  });

  // ---------- 4. A/B Scientific Diagnostics (Residual / Probe / 2D FFT) ----------
  function currentAbFiles() {
    const st = S();
    if (!st.abDirA || !st.abDirB || !st.abPairs || !st.abPairs.length) return null;
    const p = st.abPairs[st.abIndex];
    if (!p) return null;
    const join = (dir, fn) => dir ? `${dir.replace(/\/$/, "")}/${fn}` : fn;
    return {
      root_a: st.abDirA.rootIdx, path_a: join(st.abDirA.relDir, p.file_a),
      root_b: st.abDirB.rootIdx, path_b: join(st.abDirB.relDir, p.file_b),
      ev: st.abEv || 0, name: p.name,
    };
  }

  let _lastResidualKey = "";
  function syncResidual(enabled) {
    const imgR = $("ab-img-residual");
    const gainWrap = $("ab-gain-wrap");
    P.abResidualOn = Boolean(enabled);
    if (!P.abResidualOn) {
      _lastResidualKey = "";
      if (imgR) { imgR.style.display = "none"; imgR.removeAttribute("src"); }
      if (gainWrap) gainWrap.style.display = "none";
      return;
    }
    const f = currentAbFiles();
    if (!f) {
      _lastResidualKey = "";
      if (imgR) { imgR.style.display = "none"; imgR.removeAttribute("src"); }
      if (gainWrap) gainWrap.style.display = "none";
      return;
    }
    const key = `${f.root_a}:${f.path_a}|${f.root_b}:${f.path_b}|${P.abGain}|${f.ev}`;
    if (gainWrap) gainWrap.style.display = "inline-block";
    if (imgR) {
      imgR.style.display = "block";
      imgR.onerror = () => { if (P.abResidualOn) toast("残差热力图加载失败"); };
      if (key !== _lastResidualKey) {
        _lastResidualKey = key;
        imgR.src = `/api/ab/residual?root_a=${f.root_a}&path_a=${encodeURIComponent(f.path_a)}&root_b=${f.root_b}&path_b=${encodeURIComponent(f.path_b)}&gain=${P.abGain}&ev=${f.ev}&t=${Date.now()}`;
      }
    }
  }
  if ($("ab-gain")) $("ab-gain").addEventListener("input", () => {
    P.abGain = Number($("ab-gain").value) || 5;
    $("ab-gain-val").textContent = String(P.abGain);
    if (P.abResidualOn) {
      _lastResidualKey = "";
      if (window.VRK_APPLY_AB_VIEW) window.VRK_APPLY_AB_VIEW();
    }
  });

  if ($("ab-probe-toggle")) $("ab-probe-toggle").addEventListener("click", () => {
    P.abProbeOn = !P.abProbeOn;
    $("ab-probe-toggle").classList.toggle("primary", P.abProbeOn);
    $("ab-probe-hud").style.display = P.abProbeOn ? "block" : "none";
    if (P.abProbeOn) $("ab-probe-hud").textContent = "移动鼠标至图像上读取像素值…";
  });
  if ($("ab-viewport")) $("ab-viewport").addEventListener("pointermove", (ev) => {
    if (!P.abProbeOn) return;
    const f = currentAbFiles();
    if (!f) return;
    const rect = $("ab-viewport").getBoundingClientRect();
    const nx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / Math.max(rect.width, 1)));
    const ny = Math.max(0, Math.min(1, (ev.clientY - rect.top) / Math.max(rect.height, 1)));
    clearTimeout(P.probeTimer);
    P.probeTimer = setTimeout(async () => {
      if (P.probeInFlight) return;
      P.probeInFlight = true;
      try {
        const d = await apiGet(`/api/ab/probe?root_a=${f.root_a}&path_a=${encodeURIComponent(f.path_a)}&root_b=${f.root_b}&path_b=${encodeURIComponent(f.path_b)}&x=${nx.toFixed(4)}&y=${ny.toFixed(4)}&ev=${f.ev}`);
        const rawA = d.a.raw != null ? ` raw=${JSON.stringify(d.a.raw)}` : "";
        const rawB = d.b.raw != null ? ` raw=${JSON.stringify(d.b.raw)}` : "";
        $("ab-probe-hud").innerHTML =
          `<div><strong>(${d.x}, ${d.y})</strong> / ${d.width}×${d.height} · ΔMAE=${d.mae_pixel}</div>` +
          `<div>A RGB: [${d.a.rgb.join(", ")}]${esc(rawA)}</div>` +
          `<div>B RGB: [${d.b.rgb.join(", ")}]${esc(rawB)}</div>` +
          `<div>|A-B|: [${d.abs_diff.join(", ")}]</div>`;
      } catch (e) {
        $("ab-probe-hud").textContent = `探针不可用: ${e.message}`;
      } finally { P.probeInFlight = false; }
    }, 90);
  });

  async function openFftForRoi(x, y, w, h) {
    const f = currentAbFiles();
    if (!f) { toast("请先配对加载 A/B 目录"); return; }
    const isFull = x <= 0.001 && y <= 0.001 && w >= 0.999 && h >= 0.999;
    $("fft-title").textContent = `${isFull ? "全图" : "局部 ROI"} 2D FFT 频谱对比 · ${f.name}`;
    $("fft-body").innerHTML = `<div class="empty"><span class="spinner"></span> 计算 2D FFT 频谱中…</div>`;
    $("fft-backdrop").classList.add("open");
    try {
      const d = await apiGet(`/api/ab/fft?root_a=${f.root_a}&path_a=${encodeURIComponent(f.path_a)}&root_b=${f.root_b}&path_b=${encodeURIComponent(f.path_b)}&x=${x.toFixed(4)}&y=${y.toFixed(4)}&w=${w.toFixed(4)}&h=${h.toFixed(4)}&ev=${f.ev}`);
      $("fft-body").innerHTML =
        `<div class="status-banner">ROI <strong>${d.roi_px.w}×${d.roi_px.h}</strong> px (起点 ${d.roi_px.x},${d.roi_px.y}) · 高频能量 A=<code>${d.hf_energy_a}</code> · B=<code>${d.hf_energy_b}</code> · 比值 B/A=<code>${d.hf_ratio_b_over_a}</code></div>` +
        `<div class="fft-grid">` +
        `<div class="fft-panel"><div class="mono" style="margin-bottom:4px;">A 频谱（共享色阶）</div><img src="${d.fft_a_b64}" alt="FFT A"></div>` +
        `<div class="fft-panel"><div class="mono" style="margin-bottom:4px;">B 频谱（共享色阶）</div><img src="${d.fft_b_b64}" alt="FFT B"></div>` +
        `<div class="fft-panel"><div class="mono" style="margin-bottom:4px;">|FFT(A) - FFT(B)|</div><img src="${d.fft_diff_b64}" alt="FFT Diff"></div>` +
        `</div>`;
    } catch (e) {
      $("fft-body").innerHTML = `<div class="status-banner error">${esc(e.message)}</div>`;
    }
  }
  function closeFftModal() {
    if ($("fft-backdrop")) $("fft-backdrop").classList.remove("open");
    if ($("fft-body")) $("fft-body").innerHTML = "";
  }
  if ($("ab-fft-btn")) $("ab-fft-btn").addEventListener("click", () => openFftForRoi(0, 0, 1, 1));
  if ($("fft-close")) $("fft-close").addEventListener("click", closeFftModal);
  if ($("fft-backdrop")) $("fft-backdrop").addEventListener("click", (ev) => { if (ev.target === $("fft-backdrop")) closeFftModal(); });

  // ---------- 5. Single-Node GPU Auto-Queue ----------
  function syncQueueWaitTmux() {
    const sel = $("q-wait-tmux");
    if (!sel) return;
    const sessions = (S().overview?.tmux?.sessions || []).map((s) => s.name);
    const prev = sel.value;
    sel.innerHTML = sessions.length
      ? sessions.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("")
      : `<option value="">（无活跃 tmux）</option>`;
    if (prev && sessions.includes(prev)) sel.value = prev;
  }
  async function loadQueue() {
    try {
      const qs = await apiGet("/api/queue");
      P.queueState = qs;
      renderQueue(qs);
    } catch (e) {
      if ($("q-tbody")) $("q-tbody").innerHTML = `<tr><td colspan="7" class="empty">${esc(e.message)}</td></tr>`;
    }
  }
  function renderQueue(qs) {
    const badge = $("queue-nav-badge");
    const activeCount = (qs.queued_count || 0) + (qs.running_count || 0);
    if (badge) { badge.style.display = activeCount ? "inline-flex" : "none"; badge.textContent = String(activeCount); }
    if ($("q-summary-text")) $("q-summary-text").textContent = `${qs.paused ? "已暂停" : "调度中"} · 运行 ${qs.running_count} · 排队 ${qs.queued_count}`;
    if ($("btn-q-pause")) {
      $("btn-q-pause").textContent = qs.paused ? "继续调度" : "暂停调度";
      $("btn-q-pause").classList.toggle("ok", Boolean(qs.paused));
    }
    const tbody = $("q-tbody");
    if (!tbody) return;
    const jobs = qs.jobs || [];
    if (!jobs.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty">队列为空。在上方添加命令后，后台会在 GPU 空闲或前序 tmux 结束后自动开具名 tmux 启动。</td></tr>`;
      return;
    }
    tbody.innerHTML = jobs.map((j) => {
      const stCls = j.status === "running" ? "running" : (j.status === "failed" ? "error" : (j.status === "finished" ? "completed" : "info"));
      const trig = j.trigger_mode === "after_tmux"
        ? `等 tmux:${esc(j.wait_tmux)} + ≥${j.min_free_mib}M`
        : `GPU:${esc(j.gpu_selector)} ≥${j.min_free_mib}M ≤${j.max_util_pct}% (${j.stable_sec}s)`;
      const snap = j.snapshot_rel_path
        ? `<button class="link-chip" data-q-snap="${esc(j.snapshot_rel_path)}" data-q-root="${j.root_idx}">快照</button>`
        : "-";
      const tmBtn = j.status === "running"
        ? `<button class="btn sm" data-jump-tmux="${esc(j.tmux_session)}">看输出</button>`
        : "";
      const activeBtns = (j.status === "queued" || j.status === "waiting_stable")
        ? `<button class="btn sm" data-q-up="${esc(j.id)}">↑</button> <button class="btn sm" data-q-down="${esc(j.id)}">↓</button> <button class="btn sm danger" data-q-cancel="${esc(j.id)}">取消</button>`
        : (j.status !== "running" ? `<button class="btn sm danger" data-q-del="${esc(j.id)}">移除</button>` : "");
      return `<tr>` +
        `<td><span class="pill ${stCls}">${esc(j.status)}</span></td>` +
        `<td><strong>${esc(j.name)}</strong><div class="muted mono" style="font-size:var(--text-caption);">tmux: ${esc(j.tmux_session)}</div></td>` +
        `<td class="mono" style="font-size:var(--text-caption);">${trig}</td>` +
        `<td><code style="font-size:var(--text-caption);word-break:break-all;">${esc(j.command.slice(0, 100))}</code><div class="muted mono" style="font-size:var(--text-caption);">R${j.root_idx}: /${esc(j.work_rel_dir || "")}</div>${j.error ? `<div class="log-err" style="font-size:var(--text-caption);">${esc(j.error)}</div>` : ""}</td>` +
        `<td class="mono">${(j.matched_gpus || []).length ? "GPU " + j.matched_gpus.join(",") : "-"}<div style="margin-top:3px;">${snap}</div></td>` +
        `<td class="mono muted" style="font-size:var(--text-caption);">建 ${esc(fmtTime(j.created_at))}${j.started_at ? `<br>起 ${esc(fmtTime(j.started_at))}` : ""}</td>` +
        `<td style="white-space:nowrap;">${tmBtn} ${activeBtns}</td>` +
        `</tr>`;
    }).join("");
    tbody.querySelectorAll("[data-q-up]").forEach((b) => b.addEventListener("click", async () => {
      try { await apiPost("/api/actions/queue/move", { id: b.dataset.qUp, direction: "up" }); loadQueue(); }
      catch (e) { toast("操作失败: " + e.message); }
    }));
    tbody.querySelectorAll("[data-q-down]").forEach((b) => b.addEventListener("click", async () => {
      try { await apiPost("/api/actions/queue/move", { id: b.dataset.qDown, direction: "down" }); loadQueue(); }
      catch (e) { toast("操作失败: " + e.message); }
    }));
    tbody.querySelectorAll("[data-q-cancel]").forEach((b) => b.addEventListener("click", async () => {
      try { await apiPost("/api/actions/queue/cancel", { id: b.dataset.qCancel }); toast("已取消排队"); loadQueue(); }
      catch (e) { toast("操作失败: " + e.message); }
    }));
    tbody.querySelectorAll("[data-q-del]").forEach((b) => b.addEventListener("click", async () => {
      try { await apiPost("/api/actions/queue/remove", { id: b.dataset.qDel }); loadQueue(); }
      catch (e) { toast("操作失败: " + e.message); }
    }));
    tbody.querySelectorAll("[data-q-snap]").forEach((b) => b.addEventListener("click", async () => {
      try {
        const pv = await apiPost("/api/actions/fs/preview", { root_idx: Number(b.dataset.qRoot), rel_path: b.dataset.qSnap });
        $("pv-title").textContent = `启动快照 · ${b.dataset.qSnap}`;
        $("pv-body").innerHTML = `<pre class="log-box" style="max-height:70vh;">${esc(pv.content || "")}</pre>`;
        $("preview-backdrop").classList.add("open");
      } catch (e) { toast("预览失败: " + e.message); }
    }));
  }
  if ($("q-trigger")) $("q-trigger").addEventListener("change", () => {
    const isAfter = $("q-trigger").value === "after_tmux";
    $("q-wait-tmux-wrap").style.display = isAfter ? "flex" : "none";
    if (isAfter) syncQueueWaitTmux();
  });
  if ($("btn-q-refresh")) $("btn-q-refresh").addEventListener("click", loadQueue);
  if ($("btn-q-pause")) $("btn-q-pause").addEventListener("click", async () => {
    try {
      const nextPaused = !(P.queueState && P.queueState.paused);
      const res = await apiPost("/api/actions/queue/pause", { paused: nextPaused });
      renderQueue(res.state);
      toast(nextPaused ? "已暂停队列调度" : "已恢复队列调度");
    } catch (e) { toast("操作失败: " + e.message); }
  });
  if ($("btn-q-add")) $("btn-q-add").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/actions/queue/add", {
        name: $("q-name").value.trim(),
        root_idx: Number($("q-root").value || 0),
        work_rel_dir: $("q-workdir").value.trim(),
        command: $("q-cmd").value.trim(),
        trigger_mode: $("q-trigger").value,
        gpu_selector: $("q-gpu").value.trim() || "any",
        wait_tmux: $("q-wait-tmux").value,
        min_free_mib: Number($("q-min-free").value || 0),
        max_util_pct: Number($("q-max-util").value || 20),
        stable_sec: Number($("q-stable").value || 60),
        set_cuda_visible: $("q-set-cuda").checked,
        capture_git_snapshot: $("q-snapshot").checked,
      });
      renderQueue(res.state);
      toast("已加入 GPU 排队");
      $("q-name").value = "";
      $("q-cmd").value = "";
    } catch (e) { toast("添加失败: " + e.message); }
  });

  // ---------- 6. DingTalk / Multi-Channel Webhook Notifier ----------
  async function loadNotifyConfig() {
    try {
      const c = await apiGet("/api/notify/config");
      P.notifyCfg = c;
      renderNotifyConfig(c);
    } catch (e) {
      if ($("nf-msg")) $("nf-msg").textContent = "加载失败: " + e.message;
    }
  }
  function renderNotifyConfig(c) {
    if (!$("nf-channel")) return;
    $("nf-channel").value = c.channel || "dingtalk";
    $("nf-url").value = c.webhook_url_masked || "";
    $("nf-secret").value = "";
    $("nf-secret").placeholder = c.has_secret ? "已保存密钥（留空保留原密钥）" : "钉钉 SEC... / Telegram chat_id（可选）";
    $("nf-keyword").value = c.keyword || "VRK";
    $("nf-cooldown").value = String(c.cooldown_sec || 1800);
    $("nf-idle-sec").value = String(c.gpu_idle_alert_sec || 300);
    $("nf-enabled").checked = Boolean(c.enabled);
    const ev = c.events || {};
    $("nf-ev-error").checked = ev.exp_error !== false;
    $("nf-ev-completed").checked = ev.exp_completed !== false;
    $("nf-ev-stalled").checked = ev.exp_stalled !== false;
    $("nf-ev-gpu").checked = ev.gpu_idle !== false;
    $("nf-ev-disk").checked = ev.disk_alert !== false;
    $("nf-ev-queue").checked = ev.queue_events !== false;
    const badge = $("nf-status-badge");
    badge.className = "pill " + (c.enabled ? "running" : "idle");
    badge.textContent = c.enabled ? `已启用 · ${c.channel}` : "未启用";

    const hist = c.history || [];
    if ($("nf-history")) {
      $("nf-history").innerHTML = hist.length
        ? `<div class="table-wrap"><table><thead><tr><th>时间</th><th>类型</th><th>标题</th><th>结果</th></tr></thead><tbody>` +
          hist.slice(0, 8).map((h) => `<tr><td class="mono muted" style="font-size:var(--text-caption);">${esc(fmtTime(h.timestamp))}</td><td class="mono">${esc(h.event_type)}</td><td>${esc(h.title)}</td><td><span class="pill ${h.ok ? "running" : "error"}">${h.ok ? "OK" : esc(h.error || "ERR")}</span></td></tr>`).join("") +
          `</tbody></table></div>`
        : `<div class="muted" style="font-size:var(--text-footnote);">暂无推送记录。</div>`;
    }
  }
  async function saveNotify() {
    const payload = {
      enabled: $("nf-enabled").checked,
      channel: $("nf-channel").value,
      webhook_url: $("nf-url").value.trim(),
      secret: $("nf-secret").value.trim(),
      keep_secret: true,
      keyword: $("nf-keyword").value.trim(),
      cooldown_sec: Number($("nf-cooldown").value || 1800),
      gpu_idle_alert_sec: Number($("nf-idle-sec").value || 300),
      events: {
        exp_error: $("nf-ev-error").checked,
        exp_completed: $("nf-ev-completed").checked,
        exp_stalled: $("nf-ev-stalled").checked,
        gpu_idle: $("nf-ev-gpu").checked,
        disk_alert: $("nf-ev-disk").checked,
        queue_events: $("nf-ev-queue").checked,
      },
    };
    const res = await apiPost("/api/actions/notify/save", payload);
    renderNotifyConfig(res.config);
    $("nf-msg").textContent = "配置已保存";
    toast("已保存告警配置");
  }
  if ($("btn-nf-save")) $("btn-nf-save").addEventListener("click", () => saveNotify().catch((e) => { $("nf-msg").textContent = e.message; toast("保存失败: " + e.message); }));
  if ($("btn-nf-test")) $("btn-nf-test").addEventListener("click", async () => {
    try {
      await saveNotify();
      $("nf-msg").textContent = "发送测试消息中…";
      const res = await apiPost("/api/actions/notify/test", {});
      renderNotifyConfig(res.config);
      const rawErr = res.result.error || res.result.reason || "";
      const errMsg = rawErr === "missing_webhook_url" ? "请先填写 Webhook URL 并保存" : rawErr;
      $("nf-msg").textContent = res.result.ok ? "测试消息发送成功！" : ("失败: " + errMsg);
      toast(res.result.ok ? "钉钉测试发送成功" : ("发送失败: " + errMsg));
    } catch (e) {
      $("nf-msg").textContent = "发送失败: " + e.message;
      toast("测试失败: " + e.message);
    }
  });

  // ---------- 7. Global Command Palette (Ctrl/Cmd + K) ----------
  function buildCmdkItems(query) {
    const q = String(query || "").trim().toLowerCase();
    const st = S();
    const items = [];
    const pages = [
      ["overview", "总览"], ["curves", "训练曲线"], ["html", "可视化网页"], ["ab", "多模态 A/B"],
      ["queue", "任务队列"], ["qc", "动态质检"], ["data", "血缘与账本"], ["files", "文件整理"],
      ["paper", "论文工作台"], ["config", "配置与安全 / 钉钉告警"], ["help", "使用指南"],
    ];
    pages.forEach(([id, title]) => items.push({ kind: "页面", label: title, sub: `#tab-${id}`, run: () => window.VRK_SWITCH_TAB(id) }));
    items.push({ kind: "操作", label: "立即刷新总览", sub: "Refresh", run: () => H().loadOverview() });
    items.push({ kind: "操作", label: "打开回收站", sub: ".vrk_trash", run: () => $("btn-trash")?.click() });
    items.push({ kind: "操作", label: "打开显示设置", sub: "字号 / 密度 / 边栏", run: () => $("btn-prefs")?.click() });
    (st.overview?.tmux?.sessions || []).forEach((s) => {
      items.push({ kind: "tmux", label: s.name, sub: `${s.windows}w${s.gpu_indices?.length ? " · GPU " + s.gpu_indices.join(",") : ""}`, run: () => { window.VRK_SWITCH_TAB("overview"); window.VRK_OPEN_TMUX_PANE(s.name); } });
    });
    (st.overview?.experiments || []).forEach((e) => {
      const m = e.meta || {};
      const alias = m.alias ? ` (${m.alias})` : "";
      const tags = (m.tags || []).map((t) => `#${t}`).join(" ");
      items.push({
        kind: e.status,
        label: `${e.name}${alias}`,
        sub: `${e.iter != null ? e.iter.toLocaleString() + " it" : ""} ${tags} ${m.notes || ""}`.trim(),
        run: () => { window.VRK_SWITCH_TAB("overview"); window.VRK_OPEN_LOG_TAIL(e.id, e.name); },
      });
    });
    (st.htmlItems || []).slice(0, 60).forEach((it) => {
      items.push({ kind: "HTML", label: it.title || it.name, sub: it.rel_path, run: () => window.open(it.url, "_blank", "noopener") });
    });
    if (!q) return items.slice(0, 24);
    return items.filter((it) => `${it.kind} ${it.label} ${it.sub}`.toLowerCase().includes(q)).slice(0, 30);
  }
  function renderCmdk() {
    const list = $("cmdk-list");
    P.cmdkItems = buildCmdkItems($("cmdk-input").value);
    if (P.cmdkIdx >= P.cmdkItems.length) P.cmdkIdx = 0;
    if (!P.cmdkItems.length) { list.innerHTML = `<div class="empty">无匹配项</div>`; return; }
    list.innerHTML = P.cmdkItems.map((it, i) => (
      `<div class="cmdk-item ${i === P.cmdkIdx ? "active" : ""}" data-ck="${i}">` +
      `<div style="min-width:0;overflow:hidden;"><div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(it.label)}</div>` +
      `<div class="muted mono" style="font-size:var(--text-caption);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(it.sub)}</div></div>` +
      `<span class="cmdk-kind">${esc(it.kind)}</span></div>`
    )).join("");
    list.querySelectorAll("[data-ck]").forEach((el) => el.addEventListener("click", () => {
      const idx = Number(el.dataset.ck);
      closeCmdk();
      if (P.cmdkItems[idx]) P.cmdkItems[idx].run();
    }));
  }
  function openCmdk() {
    $("cmdk-backdrop").classList.add("open");
    $("cmdk-input").value = "";
    P.cmdkIdx = 0;
    renderCmdk();
    setTimeout(() => $("cmdk-input").focus(), 20);
  }
  function closeCmdk() { $("cmdk-backdrop").classList.remove("open"); }
  if ($("btn-cmdk")) $("btn-cmdk").addEventListener("click", openCmdk);
  if ($("cmdk-close")) $("cmdk-close").addEventListener("click", closeCmdk);
  if ($("cmdk-backdrop")) $("cmdk-backdrop").addEventListener("click", (ev) => { if (ev.target === $("cmdk-backdrop")) closeCmdk(); });
  if ($("cmdk-input")) {
    $("cmdk-input").addEventListener("input", () => { P.cmdkIdx = 0; renderCmdk(); });
    $("cmdk-input").addEventListener("keydown", (ev) => {
      if (ev.key === "ArrowDown") { ev.preventDefault(); P.cmdkIdx = (P.cmdkIdx + 1) % Math.max(1, P.cmdkItems.length); renderCmdk(); }
      else if (ev.key === "ArrowUp") { ev.preventDefault(); P.cmdkIdx = (P.cmdkIdx - 1 + Math.max(1, P.cmdkItems.length)) % Math.max(1, P.cmdkItems.length); renderCmdk(); }
      else if (ev.key === "Enter") {
        ev.preventDefault();
        const item = P.cmdkItems[P.cmdkIdx];
        closeCmdk();
        if (item) item.run();
      }
    });
  }
  document.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k" && !ev.altKey) {
      ev.preventDefault();
      if ($("cmdk-backdrop").classList.contains("open")) closeCmdk();
      else openCmdk();
      return;
    }
    if (ev.key === "Escape") {
      if ($("cmdk-backdrop").classList.contains("open")) closeCmdk();
      if ($("fft-backdrop").classList.contains("open")) closeFftModal();
    }
  });

  // ---------- Lifecycle hooks for app.js ----------
  window.VRK_PROD = {
    renderGpuProcs,
    renderLogLines,
    renderCurves,
    openFftForRoi,
    syncResidual,
    isResidualActive: () => P.abResidualOn,
    getResidualGain: () => P.abGain,
    onTab: (tab) => {
      if (tab === "queue") { syncQueueWaitTmux(); loadQueue(); }
      if (tab === "config") loadNotifyConfig();
      if (window.VRK_UX?.onTab) window.VRK_UX.onTab(tab);
    },
    onOverview: (data) => {
      const qs = data.queue_summary || {};
      const badge = $("queue-nav-badge");
      const cnt = (qs.queued || 0) + (qs.running || 0);
      if (badge) { badge.style.display = cnt ? "inline-flex" : "none"; badge.textContent = String(cnt); }
      syncQueueWaitTmux();
      if (window.VRK_UX?.onOverview) window.VRK_UX.onOverview(data);
    },
  };
})();
