"use strict";

(function () {
  window.UAV_AUDIT_VERSION = "0.2.0";

  const SESSION_KEY_STORAGE = "uav_audit_gemini_key";
  const THEME_STORAGE = "uav_audit_theme";
  const MIN_REASON_LEN = 5;

  const state = {
    selectedMode: "live_gemini",
    appState: null,
    auditReport: null,
    auditMeta: null,
    isAuditing: false,
    isMutating: false,
  };

  const KPI_SPECS = [
    {
      key: "sf_spar",
      symbol: "SF_spar",
      label: "主樑安全係數",
      unit: "",
      digits: 2,
      scale: 1,
      deltaUnit: "",
      thresholdText: "硬紅線 >= 2.00",
      direction: "higher",
      redlinePrefixes: ["SF_spar"],
      checkStatus(kpis, fails, warns) {
        const val = kpis.sf_spar;
        if (!Number.isFinite(val)) return "fail";
        if (hasMetricPrefix(fails, this.redlinePrefixes) || val < 2.0) return "fail";
        if (hasMetricPrefix(warns, this.redlinePrefixes)) return "warn";
        return "pass";
      },
    },
    {
      key: "sm_c1",
      symbol: "SM_C1",
      label: "滿載靜穩定裕度",
      unit: "%",
      digits: 1,
      scale: 100,
      deltaUnit: " pp",
      thresholdText: "硬紅線 8.0% – 15.0%",
      direction: "range",
      range: [0.08, 0.15],
      redlinePrefixes: ["SM_C1"],
      checkStatus(kpis, fails, warns) {
        const val = kpis.sm_c1;
        if (!Number.isFinite(val)) return "fail";
        if (hasMetricPrefix(fails, this.redlinePrefixes) || val < 0.08 || val > 0.15) return "fail";
        if (hasMetricPrefix(warns, this.redlinePrefixes)) return "warn";
        return "pass";
      },
    },
    {
      key: "sm_c3",
      symbol: "SM_C3",
      label: "空載靜穩定裕度",
      unit: "%",
      digits: 1,
      scale: 100,
      deltaUnit: " pp",
      thresholdText: "硬紅線 8.0% – 18.0%",
      direction: "range",
      range: [0.08, 0.18],
      redlinePrefixes: ["SM_C3"],
      checkStatus(kpis, fails, warns) {
        const val = kpis.sm_c3;
        if (!Number.isFinite(val)) return "fail";
        if (hasMetricPrefix(fails, this.redlinePrefixes) || val < 0.08 || val > 0.18) return "fail";
        if (hasMetricPrefix(warns, this.redlinePrefixes)) return "warn";
        return "pass";
      },
    },
    {
      key: "v_stall_ms",
      symbol: "V_stall",
      label: "失速速度",
      unit: "m/s",
      digits: 2,
      scale: 1,
      deltaUnit: " m/s",
      thresholdText: "硬紅線 <= 12.0 m/s",
      direction: "lower",
      redlinePrefixes: ["V_stall"],
      checkStatus(kpis, fails, warns) {
        const val = kpis.v_stall_ms;
        if (!Number.isFinite(val)) return "fail";
        if (hasMetricPrefix(fails, this.redlinePrefixes) || val > 12.0) return "fail";
        if (hasMetricPrefix(warns, this.redlinePrefixes)) return "warn";
        return "pass";
      },
    },
    {
      key: "l_over_d",
      symbol: "L/D",
      label: "巡航升阻比",
      unit: "",
      digits: 2,
      scale: 1,
      deltaUnit: "",
      thresholdText: "建議值 >= 10.0",
      direction: "higher",
      redlinePrefixes: ["L/D"],
      checkStatus(kpis, fails, warns) {
        const val = kpis.l_over_d;
        if (!Number.isFinite(val)) return "fail";
        if (hasMetricPrefix(fails, this.redlinePrefixes)) return "fail";
        if (hasMetricPrefix(warns, this.redlinePrefixes) || val < 10.0) return "warn";
        return "pass";
      },
    },
    {
      key: "t_real_min",
      symbol: "t_real",
      label: "實際續航時間",
      unit: "min",
      digits: 1,
      scale: 1,
      deltaUnit: " min",
      thresholdText: "硬紅線 >= 30.0 min",
      direction: "higher",
      redlinePrefixes: ["t_real"],
      checkStatus(kpis, fails, warns) {
        const val = kpis.t_real_min;
        if (!Number.isFinite(val)) return "fail";
        if (hasMetricPrefix(fails, this.redlinePrefixes) || val < 30.0) return "fail";
        if (hasMetricPrefix(warns, this.redlinePrefixes)) return "warn";
        return "pass";
      },
    },
    {
      key: "w_act_kg",
      symbol: "W_act / MTOW_limit",
      label: "實重 / 最大起飛重量",
      unit: "kg",
      digits: 2,
      scale: 1,
      deltaUnit: " kg",
      thresholdText: "硬紅線 W_act <= MTOW_limit",
      direction: "lower",
      redlinePrefixes: ["W_act", "MTOW"],
      formatValue(kpis) {
        const w = formatNum(kpis.w_act_kg, 2);
        const lim = formatNum(kpis.mtow_limit_kg, 2);
        return `${w} / ${lim}`;
      },
      checkStatus(kpis, fails, warns) {
        const w = kpis.w_act_kg;
        const lim = kpis.mtow_limit_kg;
        if (!Number.isFinite(w) || !Number.isFinite(lim)) return "fail";
        if (hasMetricPrefix(fails, this.redlinePrefixes) || w > lim) return "fail";
        if (hasMetricPrefix(warns, this.redlinePrefixes)) return "warn";
        return "pass";
      },
    },
    {
      key: "m_batt_kg",
      symbol: "m_batt",
      label: "電池組質量",
      unit: "kg",
      digits: 2,
      scale: 1,
      deltaUnit: " kg",
      thresholdText: "BOM 比能量等比例聯動",
      direction: "neutral",
      redlinePrefixes: ["m_batt"],
      checkStatus(kpis, fails, warns) {
        const val = kpis.m_batt_kg;
        if (!Number.isFinite(val)) return "fail";
        if (hasMetricPrefix(fails, this.redlinePrefixes)) return "fail";
        if (hasMetricPrefix(warns, this.redlinePrefixes)) return "warn";
        return "info";
      },
    },
  ];

  const SECONDARY_KPI_SPECS = [
    { key: "sf_buck", label: "SF_buck", unit: "", digits: 2 },
    { key: "theta_boom_deg", label: "theta_boom", unit: "deg", digits: 2 },
    { key: "sf_skin_90", label: "SF_skin_90", unit: "", digits: 2 },
    { key: "roc_s0_ms", label: "ROC_S0", unit: "m/s", digits: 2 },
    { key: "oew_kg", label: "OEW", unit: "kg", digits: 2 },
  ];

  const SVG_NS = "http://www.w3.org/2000/svg";

  function createIcon(name) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "icon-16");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.6");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");

    const addEl = (tag, attrs) => {
      const el = document.createElementNS(SVG_NS, tag);
      for (const [k, v] of Object.entries(attrs)) {
        el.setAttribute(k, v);
      }
      svg.appendChild(el);
    };

    switch (name) {
      case "check":
        addEl("path", { d: "M3.2 8.4l3 3.1 6.6-7" });
        break;
      case "x":
        addEl("path", { d: "M4 4l8 8M12 4l-8 8" });
        break;
      case "x-circle":
        addEl("circle", { cx: "8", cy: "8", r: "5.5" });
        addEl("path", { d: "M6 6l4 4M10 6l-4 4" });
        break;
      case "alert":
        addEl("path", { d: "M8 2L1.6 13.5h12.8L8 2z" });
        addEl("path", { d: "M8 6v3.5M8 11.7h.01" });
        break;
      case "info":
        addEl("circle", { cx: "8", cy: "8", r: "5.5" });
        addEl("path", { d: "M8 7.2v3.6M8 5h.01" });
        break;
      case "pulse":
        addEl("path", { d: "M2 8h2.5L6 4.5 8.5 12 10 8h4" });
        break;
      case "shield":
        addEl("path", { d: "M8 1.6L2.5 4.5v4c0 3.2 2.3 5.4 5.5 5.9 3.2-.5 5.5-2.7 5.5-5.9v-4L8 1.6z" });
        break;
      default:
        addEl("circle", { cx: "8", cy: "8", r: "5" });
        break;
    }
    return svg;
  }

  function hasMetricPrefix(entries, prefixes) {
    if (!Array.isArray(entries) || !Array.isArray(prefixes)) return false;
    return entries.some((entry) => {
      const text = String(entry || "");
      return prefixes.some((p) => text.startsWith(p + "=") || text.startsWith(p + " "));
    });
  }

  function formatNum(value, digits) {
    if (typeof value !== "number" || !Number.isFinite(value)) return "N/A";
    return value.toFixed(digits);
  }

  function formatSigned(value, digits) {
    if (typeof value !== "number" || !Number.isFinite(value)) return "N/A";
    const sign = value > 0 ? "+" : "";
    return `${sign}${value.toFixed(digits)}`;
  }

  function announce(message) {
    const el = document.getElementById("sr-announcer");
    if (!el) return;
    el.textContent = "";
    window.setTimeout(() => {
      el.textContent = message;
    }, 30);
  }

  function showGlobalFeedback(kind, message) {
    const box = document.getElementById("global-feedback");
    if (!box) return;
    box.className = `alert-banner alert-${kind}`;
    box.replaceChildren();
    const row = document.createElement("div");
    row.className = "alert-banner-head";
    row.appendChild(createIcon(kind === "danger" ? "alert" : kind === "ok" ? "check" : "info"));
    const span = document.createElement("span");
    span.textContent = message;
    row.appendChild(span);
    box.appendChild(row);
    box.hidden = false;
    announce(message);
  }

  function hideGlobalFeedback() {
    const box = document.getElementById("global-feedback");
    if (box) box.hidden = true;
  }

  /* Theme management */
  function applyTheme(theme, persist) {
    const resolved = theme === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = resolved;
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.content = resolved;

    const label = document.getElementById("theme-toggle-label");
    const btn = document.getElementById("btn-theme-toggle");
    if (label) {
      label.textContent = resolved === "dark" ? "淺色模式" : "深色模式";
    }
    if (btn) {
      btn.setAttribute("aria-pressed", resolved === "light" ? "true" : "false");
    }
    if (persist) {
      try {
        localStorage.setItem(THEME_STORAGE, resolved);
      } catch (_) {
        /* ignore storage restrictions */
      }
    }
  }

  function initThemeToggle() {
    const current = document.documentElement.dataset.theme === "light" ? "light" : "dark";
    applyTheme(current, false);

    const btn = document.getElementById("btn-theme-toggle");
    if (btn) {
      btn.addEventListener("click", () => {
        const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
        applyTheme(next, true);
        announce(next === "light" ? "已切換至淺色模式" : "已切換至深色模式");
      });
    }

    window.addEventListener("storage", (event) => {
      if (event.key === THEME_STORAGE && (event.newValue === "light" || event.newValue === "dark")) {
        applyTheme(event.newValue, false);
      }
    });
  }

  /* BYOK sessionStorage-only key hygiene */
  function readSessionApiKey() {
    try {
      return (sessionStorage.getItem(SESSION_KEY_STORAGE) || "").trim();
    } catch (_) {
      return "";
    }
  }

  function writeSessionApiKey(raw) {
    const cleaned = String(raw || "").trim();
    try {
      if (cleaned) {
        sessionStorage.setItem(SESSION_KEY_STORAGE, cleaned);
      } else {
        sessionStorage.removeItem(SESSION_KEY_STORAGE);
      }
    } catch (_) {
      /* ignore sessionStorage errors */
    }
  }

  function clearSessionApiKey() {
    try {
      sessionStorage.removeItem(SESSION_KEY_STORAGE);
    } catch (_) {
      /* ignore */
    }
    const input = document.getElementById("gemini-api-key");
    if (input) input.value = "";
  }

  function initByokControls() {
    const input = document.getElementById("gemini-api-key");
    const clearBtn = document.getElementById("btn-clear-key");
    if (input) {
      const existing = readSessionApiKey();
      if (existing) input.value = existing;
      input.addEventListener("input", () => {
        writeSessionApiKey(input.value);
      });
    }
    if (clearBtn) {
      clearBtn.addEventListener("click", () => {
        clearSessionApiKey();
        showGlobalFeedback("info", "已清除 sessionStorage 中的 Gemini API 金鑰。");
      });
    }
  }

  /* Mode toggle */
  function updateModeBadge(mode) {
    const badge = document.getElementById("active-mode-badge");
    if (!badge) return;
    const isReplay = mode === "offline_replay";
    badge.dataset.mode = isReplay ? "offline_replay" : "live_gemini";
    badge.className = isReplay ? "badge badge-warn" : "badge badge-info";
    badge.replaceChildren();
    badge.appendChild(createIcon(isReplay ? "shield" : "pulse"));
    const label = document.createElement("span");
    label.className = "badge-label";
    label.textContent = isReplay ? "OFFLINE REPLAY" : "LIVE GEMINI";
    badge.appendChild(label);
  }

  function setSelectedMode(mode) {
    state.selectedMode = mode === "offline_replay" ? "offline_replay" : "live_gemini";
    const liveBtn = document.getElementById("mode-live");
    const replayBtn = document.getElementById("mode-replay");
    const byokGroup = document.getElementById("byok-group");

    if (liveBtn && replayBtn) {
      const isLive = state.selectedMode === "live_gemini";
      liveBtn.classList.toggle("is-active", isLive);
      liveBtn.setAttribute("aria-checked", isLive ? "true" : "false");
      replayBtn.classList.toggle("is-active", !isLive);
      replayBtn.setAttribute("aria-checked", !isLive ? "true" : "false");
    }
    if (byokGroup) {
      byokGroup.classList.toggle("is-muted", state.selectedMode === "offline_replay");
    }
    updateModeBadge(state.selectedMode);
  }

  function initModeControls() {
    const liveBtn = document.getElementById("mode-live");
    const replayBtn = document.getElementById("mode-replay");
    if (liveBtn) {
      liveBtn.addEventListener("click", () => {
        if (!state.isAuditing) setSelectedMode("live_gemini");
      });
    }
    if (replayBtn) {
      replayBtn.addEventListener("click", () => {
        if (!state.isAuditing) setSelectedMode("offline_replay");
      });
    }
    setSelectedMode(state.selectedMode);
  }

  /* Health check */
  async function loadHealth() {
    const badge = document.getElementById("health-badge");
    try {
      const resp = await fetch("/api/health", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      if (!badge) return;
      badge.className = data.isolated ? "badge badge-ok" : "badge badge-warn";
      badge.replaceChildren();
      badge.appendChild(createIcon(data.isolated ? "check" : "alert"));
      const label = document.createElement("span");
      label.className = "badge-label";
      label.textContent = data.isolated
        ? `健康正常 · 隔離通過 (v${data.version || "0.1.0"})`
        : "連線異常（隔離未通過）";
      badge.appendChild(label);
    } catch (_) {
      if (!badge) return;
      badge.className = "badge badge-danger";
      badge.replaceChildren();
      badge.appendChild(createIcon("alert"));
      const label = document.createElement("span");
      label.className = "badge-label";
      label.textContent = "後端連線異常";
      badge.appendChild(label);
    }
  }

  /* State loading & rendering */
  async function loadState() {
    try {
      const resp = await fetch("/api/state", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.appState = data;
      renderState();
    } catch (err) {
      showGlobalFeedback("danger", `無法載入現行構型狀態（${err.message}）。`);
    }
  }

  function buildStatusBadge(status) {
    const map = {
      pass: { cls: "badge-ok", icon: "check", text: "PASS" },
      warn: { cls: "badge-warn", icon: "alert", text: "WARN" },
      fail: { cls: "badge-danger", icon: "x-circle", text: "FAIL" },
      info: { cls: "badge-info", icon: "info", text: "INFO" },
    };
    const cfg = map[status] || map.info;
    const badge = document.createElement("span");
    badge.className = `badge ${cfg.cls}`;
    badge.appendChild(createIcon(cfg.icon));
    const txt = document.createElement("span");
    txt.textContent = cfg.text;
    badge.appendChild(txt);
    return badge;
  }

  function classifyDeltaDirection(spec, beforeVal, afterVal) {
    const diff = afterVal - beforeVal;
    if (!Number.isFinite(diff) || Math.abs(diff) < 1e-9) return "delta-neutral";
    if (spec.direction === "higher") return diff > 0 ? "delta-better" : "delta-worse";
    if (spec.direction === "lower") return diff < 0 ? "delta-better" : "delta-worse";
    if (spec.direction === "range" && Array.isArray(spec.range)) {
      const [lo, hi] = spec.range;
      const dist = (v) => (v < lo ? lo - v : v > hi ? v - hi : 0);
      const dBefore = dist(beforeVal);
      const dAfter = dist(afterVal);
      if (dAfter < dBefore - 1e-9) return "delta-better";
      if (dAfter > dBefore + 1e-9) return "delta-worse";
      return "delta-neutral";
    }
    return "delta-neutral";
  }

  function renderKpiGrid(appState) {
    const grid = document.getElementById("kpi-grid");
    if (!grid) return;
    grid.replaceChildren();

    const baseKpis = (appState.baseline && appState.baseline.kpis) || {};
    const currKpis = (appState.current && appState.current.kpis) || {};
    const currRedlines = (appState.current && appState.current.redlines) || { open_fails: [], open_warns: [] };
    const kpiDeltas = (appState.delta && appState.delta.kpi_deltas) || null;
    const isModified = Boolean(appState.is_modified);

    for (const spec of KPI_SPECS) {
      const status = spec.checkStatus(currKpis, currRedlines.open_fails, currRedlines.open_warns);
      const cell = document.createElement("div");
      cell.className = `kpi-cell status-${status}`;
      cell.dataset.kpi = spec.key;
      cell.dataset.status = status;

      const head = document.createElement("div");
      head.className = "kpi-head";

      const labelGroup = document.createElement("div");
      labelGroup.className = "kpi-label-group";
      const sym = document.createElement("span");
      sym.className = "kpi-symbol";
      sym.textContent = spec.symbol;
      const nm = document.createElement("span");
      nm.className = "kpi-name";
      nm.textContent = spec.label;
      labelGroup.append(sym, nm);

      head.append(labelGroup, buildStatusBadge(status));

      const valRow = document.createElement("div");
      valRow.className = "kpi-value-row";
      const valSpan = document.createElement("span");
      valSpan.className = "kpi-value";
      const rawAfter = currKpis[spec.key];
      valSpan.textContent = spec.formatValue
        ? spec.formatValue(currKpis)
        : formatNum(typeof rawAfter === "number" ? rawAfter * spec.scale : NaN, spec.digits);
      valRow.appendChild(valSpan);
      if (spec.unit) {
        const unitSpan = document.createElement("span");
        unitSpan.className = "kpi-unit";
        unitSpan.textContent = spec.unit;
        valRow.appendChild(unitSpan);
      }

      const deltaRow = document.createElement("div");
      deltaRow.className = "kpi-delta-row";

      const beforeRaw = kpiDeltas && kpiDeltas[spec.key] ? kpiDeltas[spec.key].before : baseKpis[spec.key];
      const afterRaw = kpiDeltas && kpiDeltas[spec.key] ? kpiDeltas[spec.key].after : currKpis[spec.key];

      if (isModified && typeof beforeRaw === "number" && typeof afterRaw === "number") {
        const diffRaw = kpiDeltas && kpiDeltas[spec.key] ? kpiDeltas[spec.key].delta : afterRaw - beforeRaw;
        const bText = formatNum(beforeRaw * spec.scale, spec.digits);
        const aText = formatNum(afterRaw * spec.scale, spec.digits);
        const transition = document.createElement("span");
        transition.className = "mono";
        transition.textContent = `${bText} -> ${aText}${spec.unit ? " " + spec.unit : ""}`;

        const pill = document.createElement("span");
        pill.className = `delta-pill ${classifyDeltaDirection(spec, beforeRaw, afterRaw)}`;
        pill.textContent = `${formatSigned(diffRaw * spec.scale, spec.digits)}${spec.deltaUnit}`;
        deltaRow.append(transition, pill);
      } else {
        const baseLabel = document.createElement("span");
        baseLabel.textContent = "基準構型（未套用修補）";
        deltaRow.appendChild(baseLabel);
      }

      const threshold = document.createElement("div");
      threshold.className = "kpi-threshold";
      threshold.textContent =
        spec.key === "w_act_kg" && Number.isFinite(currKpis.mtow_limit_kg)
          ? `硬紅線 <= ${formatNum(currKpis.mtow_limit_kg, 2)} kg`
          : spec.thresholdText;

      cell.append(head, valRow, deltaRow, threshold);
      grid.appendChild(cell);
    }
  }

  function renderSecondaryKpis(appState) {
    const bar = document.getElementById("secondary-kpis");
    if (!bar) return;
    bar.replaceChildren();
    const currKpis = (appState.current && appState.current.kpis) || {};

    for (const spec of SECONDARY_KPI_SPECS) {
      const item = document.createElement("span");
      item.className = "sec-kpi-item";
      const lbl = document.createElement("span");
      lbl.className = "sec-kpi-label";
      lbl.textContent = spec.label;
      const val = document.createElement("span");
      val.className = "sec-kpi-val";
      val.textContent = `${formatNum(currKpis[spec.key], spec.digits)}${spec.unit ? " " + spec.unit : ""}`;
      item.append(lbl, val);
      bar.appendChild(item);
    }
  }

  function renderRedlineList(listId, countId, items, emptyText) {
    const ul = document.getElementById(listId);
    const cnt = document.getElementById(countId);
    if (!ul) return;
    const arr = Array.isArray(items) ? items : [];
    if (cnt) cnt.textContent = String(arr.length);
    ul.replaceChildren();
    if (arr.length === 0) {
      const li = document.createElement("li");
      li.className = "redline-empty";
      li.textContent = emptyText;
      ul.appendChild(li);
      return;
    }
    for (const text of arr) {
      const li = document.createElement("li");
      li.className = "redline-item";
      li.textContent = String(text);
      ul.appendChild(li);
    }
  }

  function renderRedlines(appState) {
    const delta = appState.delta;
    const currRedlines = (appState.current && appState.current.redlines) || {
      hard_passed: false,
      open_fails: [],
      open_warns: [],
    };

    const resolved = delta ? delta.redlines_resolved || [] : [];
    const remaining = delta ? delta.redlines_remaining || [] : currRedlines.open_fails || [];
    const introduced = delta ? delta.redlines_introduced || [] : [];
    const warns = currRedlines.open_warns || [];

    renderRedlineList("redlines-resolved", "count-resolved", resolved, "尚無已解除項目");
    renderRedlineList("redlines-remaining", "count-remaining", remaining, "無殘餘硬紅線違規");
    renderRedlineList("redlines-introduced", "count-introduced", introduced, "無新增紅線違規");
    renderRedlineList("redlines-warns", "count-warns", warns, "無警告項目");

    const overallBadge = document.getElementById("overall-redline-badge");
    if (overallBadge) {
      overallBadge.replaceChildren();
      if (delta && delta.infeasible) {
        overallBadge.className = "badge badge-danger";
        overallBadge.appendChild(createIcon("alert"));
        const s = document.createElement("span");
        s.textContent = "INFEASIBLE 不可行構型";
        overallBadge.appendChild(s);
      } else if (currRedlines.hard_passed) {
        overallBadge.className = "badge badge-ok";
        overallBadge.appendChild(createIcon("check"));
        const s = document.createElement("span");
        s.textContent = "PASS 硬紅線全數通過";
        overallBadge.appendChild(s);
      } else {
        overallBadge.className = "badge badge-danger";
        overallBadge.appendChild(createIcon("x-circle"));
        const s = document.createElement("span");
        s.textContent = `FAIL 尚有 ${(currRedlines.open_fails || []).length} 項硬紅線違規`;
        overallBadge.appendChild(s);
      }
    }

    const infeasibleBanner = document.getElementById("infeasible-banner");
    const reasonsList = document.getElementById("infeasible-reasons-list");
    if (infeasibleBanner && reasonsList) {
      if (delta && delta.infeasible) {
        reasonsList.replaceChildren();
        const reasons = Array.isArray(delta.infeasible_reasons) && delta.infeasible_reasons.length > 0
          ? delta.infeasible_reasons
          : ["物理求解器回報構型不可行或結構／電氣安全係數崩潰。"];
        for (const r of reasons) {
          const li = document.createElement("li");
          li.textContent = String(r);
          reasonsList.appendChild(li);
        }
        infeasibleBanner.hidden = false;
      } else {
        infeasibleBanner.hidden = true;
      }
    }
  }

  function renderAppliedPatches(appState) {
    const patches = Array.isArray(appState.applied_patches) ? appState.applied_patches : [];
    const badge = document.getElementById("applied-patches-badge");
    const strip = document.getElementById("applied-patches-strip");
    const list = document.getElementById("applied-patches-list");

    if (badge) {
      if (patches.length > 0) {
        badge.textContent = `已套用 ${patches.length} 項修補`;
        badge.hidden = false;
      } else {
        badge.hidden = true;
      }
    }

    if (strip && list) {
      list.replaceChildren();
      if (patches.length === 0) {
        strip.hidden = true;
      } else {
        for (const p of patches) {
          const chip = document.createElement("span");
          chip.className = "patch-chip";
          chip.textContent = `${p.card_id}: ${p.param} = ${p.new_value} ${p.unit || ""}`.trim();
          list.appendChild(chip);
        }
        strip.hidden = false;
      }
    }
  }

  function renderDecisionLog(appState) {
    const tbody = document.getElementById("decision-log-body");
    const countBadge = document.getElementById("decisions-count-badge");
    if (!tbody) return;

    const decisions = Array.isArray(appState.decisions) ? appState.decisions : [];
    if (countBadge) countBadge.textContent = `${decisions.length} 筆紀錄`;
    tbody.replaceChildren();

    if (decisions.length === 0) {
      const tr = document.createElement("tr");
      tr.className = "empty-row";
      const td = document.createElement("td");
      td.colSpan = 5;
      td.textContent = "尚無工程師決策紀錄。";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    for (const rec of decisions) {
      const tr = document.createElement("tr");

      const tdTime = document.createElement("td");
      tdTime.className = "mono";
      tdTime.textContent = formatTimestamp(rec.timestamp_utc);

      const tdCard = document.createElement("td");
      tdCard.className = "mono";
      tdCard.textContent = rec.card_id || "—";

      const tdAction = document.createElement("td");
      const actionBadge = document.createElement("span");
      const isApprove = rec.action === "APPROVE";
      actionBadge.className = isApprove ? "badge badge-ok" : "badge badge-warn";
      actionBadge.appendChild(createIcon(isApprove ? "check" : "x"));
      const actionTxt = document.createElement("span");
      actionTxt.textContent = isApprove ? "APPROVE" : "REJECT";
      actionBadge.appendChild(actionTxt);
      tdAction.appendChild(actionBadge);

      const tdPatch = document.createElement("td");
      tdPatch.className = "mono";
      if (rec.applied_patch) {
        tdPatch.textContent = `${rec.applied_patch.param} = ${rec.applied_patch.new_value} ${rec.applied_patch.unit || ""}`.trim();
      } else {
        tdPatch.textContent = "—（未套用）";
      }

      const tdReason = document.createElement("td");
      tdReason.textContent = rec.engineer_reason || "";

      tr.append(tdTime, tdCard, tdAction, tdPatch, tdReason);
      tbody.appendChild(tr);
    }
  }

  function formatTimestamp(ts) {
    if (!ts) return "—";
    return String(ts).replace("T", " ").replace(/\.\d+/, "");
  }

  function renderState() {
    const appState = state.appState;
    if (!appState) return;

    const meta = document.getElementById("config-meta-badge");
    if (meta && appState.current) {
      meta.textContent = `${appState.current.config_name || "sample_uav_baseline"} · caliber=${appState.current.caliber || "bom"}`;
    }

    const revertBtn = document.getElementById("btn-revert");
    if (revertBtn) {
      revertBtn.disabled = !appState.is_modified || state.isMutating;
    }

    renderKpiGrid(appState);
    renderSecondaryKpis(appState);
    renderRedlines(appState);
    renderAppliedPatches(appState);
    renderDecisionLog(appState);
    refreshCardDecisionBadges();
  }

  /* Audit Cards & HITL Forms */
  function buildSeverityBadge(severity) {
    const sev = String(severity || "MEDIUM").toUpperCase();
    const map = {
      CRITICAL: { cls: "badge-danger", icon: "alert" },
      HIGH: { cls: "badge-warn", icon: "alert" },
      MEDIUM: { cls: "badge-info", icon: "info" },
      LOW: { cls: "badge-neutral", icon: "info" },
    };
    const cfg = map[sev] || map.MEDIUM;
    const badge = document.createElement("span");
    badge.className = `badge ${cfg.cls}`;
    badge.appendChild(createIcon(cfg.icon));
    const txt = document.createElement("span");
    txt.textContent = sev;
    badge.appendChild(txt);
    return badge;
  }

  function getLatestDecisionForCard(cardId) {
    if (!state.appState || !Array.isArray(state.appState.decisions)) return null;
    for (let i = state.appState.decisions.length - 1; i >= 0; i -= 1) {
      if (state.appState.decisions[i].card_id === cardId) {
        return state.appState.decisions[i];
      }
    }
    return null;
  }

  function refreshCardDecisionBadges() {
    const cards = document.querySelectorAll(".audit-card[data-card-id]");
    cards.forEach((cardEl) => {
      const cardId = cardEl.dataset.cardId;
      const slot = cardEl.querySelector(".card-decision-slot");
      if (!slot) return;
      slot.replaceChildren();
      const dec = getLatestDecisionForCard(cardId);
      if (!dec) return;
      const isApprove = dec.action === "APPROVE";
      const badge = document.createElement("span");
      badge.className = isApprove ? "badge badge-ok" : "badge badge-warn";
      badge.appendChild(createIcon(isApprove ? "check" : "x"));
      const txt = document.createElement("span");
      txt.textContent = isApprove ? "已核准套用" : "已駁回";
      badge.appendChild(txt);
      slot.appendChild(badge);
    });
  }

  function linkError(textarea, shown) {
    const errorId = textarea.dataset.error;
    if (!errorId) return;
    const ids = (textarea.getAttribute("aria-describedby") || "")
      .split(/\s+/)
      .filter((id) => id && id !== errorId);
    if (shown) ids.push(errorId);
    if (ids.length) {
      textarea.setAttribute("aria-describedby", ids.join(" "));
    } else {
      textarea.removeAttribute("aria-describedby");
    }
  }

  function setCardError(textarea, errorEl, message) {
    textarea.classList.add("is-invalid");
    textarea.setAttribute("aria-invalid", "true");
    linkError(textarea, true);
    errorEl.replaceChildren();
    errorEl.appendChild(createIcon("alert"));
    const span = document.createElement("span");
    span.textContent = message;
    errorEl.appendChild(span);
    errorEl.hidden = false;
    announce(message);
  }

  function clearCardError(textarea, errorEl) {
    textarea.classList.remove("is-invalid");
    textarea.setAttribute("aria-invalid", "false");
    linkError(textarea, false);
    errorEl.replaceChildren();
    errorEl.hidden = true;
  }

  function renderAuditStatusBar() {
    const bar = document.getElementById("audit-status-bar");
    if (!bar) return;
    if (!state.auditReport || !state.auditMeta) {
      bar.hidden = true;
      return;
    }
    bar.replaceChildren();

    const modeBadge = document.createElement("span");
    const isReplay = state.auditReport.mode === "offline_replay";
    modeBadge.className = isReplay ? "badge badge-warn" : "badge badge-ok";
    modeBadge.appendChild(createIcon(isReplay ? "shield" : "check"));
    const modeTxt = document.createElement("span");
    modeTxt.textContent = isReplay ? "OFFLINE REPLAY" : "LIVE GEMINI";
    modeBadge.appendChild(modeTxt);
    bar.appendChild(modeBadge);

    const metaSpan = document.createElement("span");
    metaSpan.className = "mono";
    const elapsed = Number.isFinite(state.auditMeta.elapsed_ms)
      ? `${state.auditMeta.elapsed_ms.toFixed(1)} ms`
      : "—";
    metaSpan.textContent = `模型：${state.auditReport.model_id} · 耗時：${elapsed} · 卡片數：${state.auditReport.cards.length}`;
    bar.appendChild(metaSpan);

    if (state.auditMeta.fallback_reason) {
      const fb = document.createElement("span");
      fb.className = "badge badge-warn";
      fb.appendChild(createIcon("alert"));
      const fbTxt = document.createElement("span");
      fbTxt.textContent = `已自動切換離線重播：${state.auditMeta.fallback_reason}`;
      fb.appendChild(fbTxt);
      bar.appendChild(fb);
    }

    bar.hidden = false;
  }

  function renderAuditCards() {
    const container = document.getElementById("audit-cards-container");
    const countBadge = document.getElementById("cards-count-badge");
    if (!container) return;

    const cards = state.auditReport && Array.isArray(state.auditReport.cards)
      ? state.auditReport.cards
      : [];
    if (countBadge) countBadge.textContent = `${cards.length} 張卡片`;

    container.replaceChildren();
    if (cards.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.id = "cards-empty-state";
      empty.appendChild(createIcon("shield"));
      const p = document.createElement("p");
      p.textContent = "尚未產生紅隊稽核卡片，請點擊上方「執行紅隊稽核」。";
      empty.appendChild(p);
      container.appendChild(empty);
      return;
    }

    for (const card of cards) {
      const article = document.createElement("article");
      article.className = "audit-card";
      article.dataset.cardId = card.card_id;

      const top = document.createElement("div");
      top.className = "audit-card-top";

      const head = document.createElement("div");
      head.className = "audit-card-head";

      const idGroup = document.createElement("div");
      idGroup.className = "audit-card-id-group";
      const idCode = document.createElement("span");
      idCode.className = "card-id-code";
      idCode.textContent = card.card_id;
      const metricPill = document.createElement("span");
      metricPill.className = "meta-pill mono";
      metricPill.textContent = card.target_metric;
      idGroup.append(idCode, buildSeverityBadge(card.severity), metricPill);

      const decisionSlot = document.createElement("div");
      decisionSlot.className = "card-decision-slot";

      head.append(idGroup, decisionSlot);

      const diagSection = document.createElement("div");
      diagSection.className = "card-section";
      const diagLbl = document.createElement("span");
      diagLbl.className = "card-section-label";
      diagLbl.textContent = "紅隊診斷";
      const diagTxt = document.createElement("p");
      diagTxt.className = "card-section-text";
      diagTxt.textContent = card.diagnosis;
      diagSection.append(diagLbl, diagTxt);

      const patchSection = document.createElement("div");
      patchSection.className = "card-section";
      const patchLbl = document.createElement("span");
      patchLbl.className = "card-section-label";
      patchLbl.textContent = "建議修補參數（SI 白名單）";
      const patchBox = document.createElement("div");
      patchBox.className = "patch-box";
      const patchExpr = document.createElement("div");
      patchExpr.className = "patch-expr";
      const p = card.proposed_patch || {};
      patchExpr.textContent = `${p.param} = ${p.new_value} ${p.unit || ""}`.trim();
      const patchRat = document.createElement("p");
      patchRat.className = "patch-rationale";
      patchRat.textContent = p.rationale || "";
      patchBox.append(patchExpr, patchRat);
      patchSection.append(patchLbl, patchBox);

      const tradeSection = document.createElement("div");
      tradeSection.className = "card-section";
      const tradeLbl = document.createElement("span");
      tradeLbl.className = "card-section-label";
      tradeLbl.textContent = "工程權衡（Tradeoff）";
      const tradeTxt = document.createElement("p");
      tradeTxt.className = "card-section-text";
      tradeTxt.textContent = card.tradeoff;
      tradeSection.append(tradeLbl, tradeTxt);

      top.append(head, diagSection, patchSection, tradeSection);

      /* HITL decision form */
      const form = document.createElement("div");
      form.className = "hitl-form";

      const safeId = String(card.card_id).replace(/[^A-Za-z0-9_-]/g, "_");
      const textareaId = `reason-${safeId}`;
      const errorId = `error-${safeId}`;

      const labelRow = document.createElement("div");
      labelRow.className = "reason-label-row";
      const lbl = document.createElement("label");
      lbl.className = "field-label";
      lbl.setAttribute("for", textareaId);
      lbl.textContent = "工程師決策理由（必填，至少 5 字）";
      const counter = document.createElement("span");
      counter.className = "char-counter";
      counter.textContent = `0 / ${MIN_REASON_LEN}+ 字`;
      labelRow.append(lbl, counter);

      const textarea = document.createElement("textarea");
      textarea.id = textareaId;
      textarea.className = "reason-input";
      textarea.rows = 2;
      textarea.minLength = MIN_REASON_LEN;
      textarea.maxLength = 400;
      textarea.required = true;
      textarea.setAttribute("aria-invalid", "false");
      textarea.dataset.error = errorId;
      textarea.placeholder = "請填寫工程覆核依據（例如：確認翼盒內部空間可容納 30 mm 主樑外徑並通過載荷評估）";

      const errorEl = document.createElement("div");
      errorEl.id = errorId;
      errorEl.className = "field-error";
      errorEl.hidden = true;

      textarea.addEventListener("input", () => {
        const len = textarea.value.trim().length;
        counter.textContent = `${len} / ${MIN_REASON_LEN}+ 字`;
        counter.classList.toggle("is-ready", len >= MIN_REASON_LEN);
        if (len >= MIN_REASON_LEN) {
          clearCardError(textarea, errorEl);
        }
      });

      const actionsRow = document.createElement("div");
      actionsRow.className = "hitl-actions";

      const approveBtn = document.createElement("button");
      approveBtn.type = "button";
      approveBtn.className = "btn btn-approve";
      approveBtn.dataset.action = "APPROVE";
      approveBtn.dataset.cardId = card.card_id;
      approveBtn.appendChild(createIcon("check"));
      const appTxt = document.createElement("span");
      appTxt.textContent = "核准套用 (Approve)";
      approveBtn.appendChild(appTxt);

      const rejectBtn = document.createElement("button");
      rejectBtn.type = "button";
      rejectBtn.className = "btn btn-reject";
      rejectBtn.dataset.action = "REJECT";
      rejectBtn.dataset.cardId = card.card_id;
      rejectBtn.appendChild(createIcon("x"));
      const rejTxt = document.createElement("span");
      rejTxt.textContent = "駁回建議 (Reject)";
      rejectBtn.appendChild(rejTxt);

      approveBtn.addEventListener("click", () => {
        submitDecision(card, "APPROVE", textarea, errorEl, counter);
      });
      rejectBtn.addEventListener("click", () => {
        submitDecision(card, "REJECT", textarea, errorEl, counter);
      });

      actionsRow.append(approveBtn, rejectBtn);
      form.append(labelRow, textarea, errorEl, actionsRow);

      article.append(top, form);
      container.appendChild(article);
    }

    refreshCardDecisionBadges();
    syncMutationLocks();
  }

  function setAuditing(flag) {
    state.isAuditing = flag;
    const runBtn = document.getElementById("btn-run-audit");
    const runLabel = document.getElementById("btn-run-audit-label");
    const liveBtn = document.getElementById("mode-live");
    const replayBtn = document.getElementById("mode-replay");

    if (runBtn) {
      runBtn.disabled = flag;
      runBtn.setAttribute("aria-busy", flag ? "true" : "false");
    }
    if (runLabel) {
      runLabel.textContent = flag ? "稽核執行中..." : "執行紅隊稽核";
    }
    if (liveBtn) liveBtn.disabled = flag;
    if (replayBtn) replayBtn.disabled = flag;
  }

  function syncMutationLocks() {
    const locked = state.isMutating;
    document.querySelectorAll(".btn-approve, .btn-reject").forEach((btn) => {
      btn.disabled = locked;
      btn.setAttribute("aria-busy", locked ? "true" : "false");
    });
    const revertBtn = document.getElementById("btn-revert");
    if (revertBtn) {
      const canRevert = Boolean(state.appState && state.appState.is_modified);
      revertBtn.disabled = locked || !canRevert;
      revertBtn.setAttribute("aria-busy", locked ? "true" : "false");
    }
  }

  function setMutating(flag) {
    state.isMutating = flag;
    syncMutationLocks();
  }

  async function runAudit() {
    if (state.isAuditing) return;
    hideGlobalFeedback();
    setAuditing(true);

    try {
      const headers = {
        "Content-Type": "application/json",
      };
      if (state.selectedMode === "live_gemini") {
        const apiKey = readSessionApiKey();
        if (apiKey) {
          headers["X-Gemini-Api-Key"] = apiKey;
        }
      }

      const resp = await fetch("/api/audit", {
        method: "POST",
        headers,
        body: JSON.stringify({ mode: state.selectedMode }),
      });

      const payload = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const msg = typeof payload.detail === "string"
          ? payload.detail
          : `紅隊稽核請求失敗（HTTP ${resp.status}）。`;
        showGlobalFeedback("danger", msg);
        return;
      }

      state.auditReport = payload.report;
      state.auditMeta = {
        elapsed_ms: payload.elapsed_ms,
        fallback_reason: payload.fallback_reason,
        validation_error: payload.validation_error,
        attempts: payload.attempts,
      };
      updateModeBadge(payload.report && payload.report.mode ? payload.report.mode : state.selectedMode);
      renderAuditStatusBar();
      renderAuditCards();
      announce(`紅隊稽核完成，共產生 ${(payload.report && payload.report.cards ? payload.report.cards.length : 0)} 張建議卡片。`);
    } catch (err) {
      showGlobalFeedback("danger", `執行紅隊稽核時發生連線錯誤（${err.message}）。`);
    } finally {
      setAuditing(false);
    }
  }

  function formatValidationDetail(detail) {
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0];
      const loc = Array.isArray(first.loc) ? first.loc.join(".") : "";
      if (loc.includes("engineer_reason")) {
        return `工程師決策理由不符規範：須為至少 ${MIN_REASON_LEN} 個非空白字元。`;
      }
      return `伺服器驗證拒絕（HTTP 422）：${first.msg || "欄位格式或參數邊界不合法"}`;
    }
    return `輸入驗證失敗（HTTP 422），請確認工程師決策理由至少 ${MIN_REASON_LEN} 字且修補參數合法。`;
  }

  async function submitDecision(card, action, textarea, errorEl, counter) {
    if (state.isMutating) return;
    hideGlobalFeedback();

    const cleaned = textarea.value.trim();
    if (cleaned.length < MIN_REASON_LEN) {
      setCardError(
        textarea,
        errorEl,
        `工程師決策理由為必填，至少需 ${MIN_REASON_LEN} 個非空白字元（目前 ${cleaned.length} 字）。`
      );
      textarea.focus();
      return;
    }

    clearCardError(textarea, errorEl);
    setMutating(true);

    try {
      const body = {
        card_id: card.card_id,
        action,
        engineer_reason: cleaned,
        proposed_patch: action === "APPROVE" ? card.proposed_patch : null,
      };

      const resp = await fetch("/api/decision", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });

      const payload = await resp.json().catch(() => ({}));

      if (resp.status === 422) {
        setCardError(textarea, errorEl, formatValidationDetail(payload.detail));
        textarea.focus();
        return;
      }

      if (!resp.ok) {
        const msg = typeof payload.detail === "string"
          ? payload.detail
          : `決策送出失敗（HTTP ${resp.status}）。`;
        setCardError(textarea, errorEl, msg);
        return;
      }

      if (payload.state) {
        state.appState = payload.state;
        renderState();
      } else {
        await loadState();
      }

      textarea.value = "";
      counter.textContent = `0 / ${MIN_REASON_LEN}+ 字`;
      counter.classList.remove("is-ready");
      clearCardError(textarea, errorEl);

      if (payload.infeasible) {
        showGlobalFeedback(
          "danger",
          `卡片 ${card.card_id} 已套用但觸發 INFEASIBLE 物理不可行警告，請檢視上方警訊或還原基準機。`
        );
      } else if (action === "APPROVE") {
        showGlobalFeedback("ok", `已核准並套用卡片 ${card.card_id} 修補參數，已更新非破壞性快照與稽核紀錄。`);
      } else {
        showGlobalFeedback("info", `已駁回卡片 ${card.card_id}，現行構型未變更，理由已寫入稽核紀錄。`);
      }
    } catch (err) {
      setCardError(textarea, errorEl, `送出決策時發生連線錯誤（${err.message}）。`);
    } finally {
      setMutating(false);
    }
  }

  async function revertBaseline() {
    if (state.isMutating) return;
    hideGlobalFeedback();
    setMutating(true);

    try {
      const resp = await fetch("/api/revert", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
      });
      const payload = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        showGlobalFeedback("danger", payload.detail || `還原基準機失敗（HTTP ${resp.status}）。`);
        return;
      }

      if (payload.state) {
        state.appState = payload.state;
        renderState();
      } else {
        await loadState();
      }
      showGlobalFeedback("ok", "已一鍵還原至基準機初始狀態（基準機 YAML 未受修改）。");
    } catch (err) {
      showGlobalFeedback("danger", `還原基準機時發生連線錯誤（${err.message}）。`);
    } finally {
      setMutating(false);
    }
  }

  function initActions() {
    const runBtn = document.getElementById("btn-run-audit");
    if (runBtn) {
      runBtn.addEventListener("click", runAudit);
    }
    const revertBtn = document.getElementById("btn-revert");
    if (revertBtn) {
      revertBtn.addEventListener("click", revertBaseline);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    initThemeToggle();
    initByokControls();
    initModeControls();
    initActions();
    loadHealth();
    loadState();
  });
})();
