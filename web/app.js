(function () {
  "use strict";

  const dataNode = document.getElementById("scan-data");
  let PAYLOAD = JSON.parse(dataNode.textContent || "{}");
  const collator = new Intl.Collator("zh-HK", { numeric: true, sensitivity: "base" });

  // Detect whether served from local Python HTTP server vs static GitHub Pages / file://
  function isLocalServer() {
    const proto = window.location.protocol;
    const host = (window.location.hostname || "").toLowerCase();
    return (proto === "http:" || proto === "https:") && (host === "127.0.0.1" || host === "localhost");
  }

  let liveServerReady = null; // null = static/checking, true = local API ready

  // Table expansion state for 20-row caps
  const TABLE_ROW_CAPS = {
    "recent-table": 20,
    "outcomes-table": 20,
    "tracked-rules-table": 20,
    "registry-table": 20,
  };
  const tableExpanded = {};

  // Safe DOM helpers (no raw innerHTML with dynamic data)
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function fmtPct(val, digits = 2, plus = true) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    const n = Number(val);
    const s = n.toFixed(digits) + "%";
    return plus && n > 0 ? "+" + s : s;
  }

  function fmtNum(val, digits = 2) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    return Number(val).toFixed(digits);
  }

  function excessClass(val, dir) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "";
    const n = Number(val);
    const fav = dir === "High" ? n < 0 : n > 0;
    return fav ? "pos" : "neg";
  }

  function tierLabel(tier) {
    if (tier === "core") return ["核心", "accent"];
    if (tier === "candidate") return ["候選 (n≥30)", "good"];
    if (tier === "small_sample") return ["小樣本 (n<30)", "warn"];
    if (tier === "watchlist") return ["觀察中", "warn"];
    if (tier === "retired") return ["已淘汰", "bad"];
    return [tier || "-", ""];
  }

  function formatOutcomeStatus(st) {
    const s = String(st || "");
    if (s.startsWith("已結算")) return "已平倉";
    if (s.startsWith("進行中")) return "持倉中";
    return s || "-";
  }

  function formatExitReason(reason) {
    return String(reason || "")
      .replace(/硬止損/g, "止蝕")
      .replace(/止損\(跳空\)/g, "止蝕(裂口)")
      .replace(/止賺\(跳空\)/g, "止賺(裂口)")
      .replace(/10日時間止損/g, "滿10日平倉")
      .replace(/尚無後續交易日/g, "待下個交易日");
  }

  function formatPricingSource(src) {
    const s = String(src || "");
    if (s === "EOD BSM扣價差") return "BSM 扣差價";
    if (s === "正股扣印花稅") return "正股扣稅費";
    return s || "BSM";
  }

  function formatStructureName(s) {
    const map = {
      Deep_ITM: "深價內長倉",
      Debit_Spread: "跨價組合",
      ATM_Option: "等價長倉",
      Stock_Only: "僅正股",
    };
    return map[s] || s || "-";
  }

  function updateLiveStatusIndicator() {
    const statusEl = document.getElementById("eod-live-status");
    const updatedEl = document.getElementById("header-updated-at");
    if (!statusEl || !updatedEl) return;

    clearNode(statusEl);
    const dot = el("span", "conn-dot");
    let labelText = "";

    const isHttp = window.location.protocol === "http:" || window.location.protocol === "https:";
    if (isLocalServer()) {
      if (liveServerReady === true) {
        dot.classList.add("ok");
        labelText = "本地收市模式 (Yahoo / HKEX)";
      } else if (liveServerReady === false) {
        dot.classList.add("warn");
        labelText = "本地伺服器待機";
      } else {
        dot.classList.add("warn");
        labelText = "連線檢查中...";
      }
    } else if (isHttp) {
      dot.classList.add("ok");
      labelText = "GitHub Pages 收市報告";
    } else {
      dot.classList.add("ok");
      labelText = "離線靜態報告";
    }

    statusEl.appendChild(dot);
    statusEl.appendChild(el("span", "", labelText));
    updatedEl.textContent = "更新：" + (PAYLOAD.generated_at || "-");
  }

  // ---- Header Telemetry & KPI Rail ----
  function renderHeader() {
    updateLiveStatusIndicator();

    const kpiHost = document.getElementById("kpi-strip");
    clearNode(kpiHost);

    const st = PAYLOAD.universe_stats || {};
    const hsi = PAYLOAD.hsi_context || {};
    const regimeTxt = hsi.trend_regime === "Above_200DMA" ? "高於 200天線 (偏強)" : "低於 200天線 (偏弱)";

    const ruleTrigCount = st.fired_rule_triggers ?? st.fired_signals ?? 0;
    const firedTrades = st.fired_signals ?? 0;
    const kpis = [
      ["收市日", PAYLOAD.scan_date || "-", PAYLOAD.as_of_override ? "歷史回放" : "最新港股收市"],
      ["恒指 (HSI)", fmtNum(hsi.close, 1), regimeTxt + " · RSI14 " + fmtNum(hsi.rsi_14, 1)],
      [
        "今日訊號",
        String(firedTrades),
        "觸發 " + ruleTrigCount + " 規則 · 期權股 " + (st.fired_optionable ?? 0) + "/" + (st.optionable_stocks ?? 0) + " 隻",
      ],
      ["明日留意", String(st.watchlist_count ?? 0), "差 1 日達標股份"],
      ["監察規則", String(st.total_active_rules ?? 0), "核心 + 候選規則"],
    ];

    for (const [label, value, sub] of kpis) {
      const cell = el("div", "kpi-cell");
      cell.appendChild(el("div", "kpi-label", label));
      cell.appendChild(el("div", "kpi-value", value));
      cell.appendChild(el("div", "kpi-sub", sub));
      kpiHost.appendChild(cell);
    }

    const fdrNote = (PAYLOAD.criteria && PAYLOAD.criteria.fdr_note) || "";
    document.getElementById("fdr-notice").textContent = fdrNote;
  }

  // ---- Tabs Behavior (Modern Web Guidance) ----
  function initTabs() {
    const tablist = document.getElementById("main-tablist");
    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
    const panels = tabs.map((t) => document.getElementById(t.getAttribute("aria-controls") || t.id.replace("tab-", "panel-")));

    function selectTab(targetTab, moveFocus = false) {
      tabs.forEach((tab, idx) => {
        const selected = tab === targetTab;
        tab.setAttribute("aria-selected", selected ? "true" : "false");
        tab.tabIndex = selected ? 0 : -1;
        if (panels[idx]) {
          panels[idx].hidden = !selected;
          if (selected) panels[idx].tabIndex = 0;
          else panels[idx].removeAttribute("tabindex");
        }
      });
      targetTab.scrollIntoView({ block: "nearest", inline: "nearest" });
      if (moveFocus) targetTab.focus();
    }

    tabs.forEach((tab, idx) => {
      tab.addEventListener("click", () => selectTab(tab, false));
      tab.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight") {
          e.preventDefault();
          selectTab(tabs[(idx + 1) % tabs.length], true);
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          selectTab(tabs[(idx - 1 + tabs.length) % tabs.length], true);
        } else if (e.key === "Home") {
          e.preventDefault();
          selectTab(tabs[0], true);
        } else if (e.key === "End") {
          e.preventDefault();
          selectTab(tabs[tabs.length - 1], true);
        }
      });
    });
  }

  function applyRowCap(tableId) {
    const limit = TABLE_ROW_CAPS[tableId];
    const table = document.getElementById(tableId);
    const footer = document.getElementById(tableId + "-footer");
    if (!table || !table.tBodies[0]) return;

    const rows = Array.from(table.tBodies[0].rows);
    const isRealData = !(rows.length === 1 && rows[0].cells.length === 1);
    if (!limit || !isRealData || rows.length <= limit) {
      for (const r of rows) r.hidden = false;
      if (footer) {
        clearNode(footer);
        footer.hidden = true;
      }
      return;
    }

    const expanded = Boolean(tableExpanded[tableId]);
    rows.forEach((r, idx) => {
      r.hidden = !expanded && idx >= limit;
    });

    if (footer) {
      clearNode(footer);
      footer.hidden = false;
      footer.appendChild(
        el("span", "", expanded ? `已顯示全部 ${rows.length} 宗` : `顯示前 ${limit} / 共 ${rows.length} 宗`)
      );
      const btn = el("button", "btn-ghost", expanded ? `收起至前 ${limit} 宗` : `展開全部 (${rows.length} 宗)`);
      btn.type = "button";
      btn.addEventListener("click", () => {
        tableExpanded[tableId] = !expanded;
        applyRowCap(tableId);
      });
      footer.appendChild(btn);
    }
  }

  // ---- Sortable Tables (Invoker commands + click fallback) ----
  function setupSortableTable(tableId) {
    const table = document.getElementById(tableId);
    if (!table || !table.tHead || !table.tBodies[0]) return;
    const status = document.getElementById("table-sort-status");

    function sortBy(button) {
      const th = button.closest("th");
      const tbody = table.tBodies[0];
      const rows = Array.from(tbody.rows);
      if (rows.length === 0 || (rows.length === 1 && rows[0].cells.length === 1)) return;

      const nextDir = th.getAttribute("aria-sort") === "ascending" ? "descending" : "ascending";
      for (const cell of table.tHead.rows[0].cells) cell.removeAttribute("aria-sort");
      th.setAttribute("aria-sort", nextDir);

      const idx = th.cellIndex;
      const type = th.dataset.type || "text";
      const factor = nextDir === "ascending" ? 1 : -1;

      rows.sort((a, b) => {
        const va = a.cells[idx].dataset.value ?? a.cells[idx].textContent.trim();
        const vb = b.cells[idx].dataset.value ?? b.cells[idx].textContent.trim();
        if (type === "number") {
          const parsedA = va === "" || va === "-" ? -999999 : Number(va);
          const parsedB = vb === "" || vb === "-" ? -999999 : Number(vb);
          const na = Number.isNaN(parsedA) ? -999999 : parsedA;
          const nb = Number.isNaN(parsedB) ? -999999 : parsedB;
          return factor * (na - nb);
        }
        return factor * collator.compare(va, vb);
      });

      for (const r of rows) {
        if (typeof tbody.moveBefore === "function") tbody.moveBefore(r, null);
        else tbody.appendChild(r);
      }
      applyRowCap(tableId);
      if (status) status.textContent = "已按 " + button.textContent.trim() + " 排序（" + rows.length + " 宗）";
    }

    table.addEventListener("command", (event) => {
      if (event.command === "--sort") sortBy(event.source);
    });
    if (!("commandForElement" in HTMLButtonElement.prototype)) {
      for (const btn of table.tHead.querySelectorAll('button[command="--sort"]')) {
        btn.addEventListener("click", () => sortBy(btn));
      }
    }
  }

  // ---- SVG Price + Wilder RSI Chart (Marine-Ink & Teal Palette) ----
  function renderStockSvgChart(host, series, rule) {
    clearNode(host);
    if (!series || series.length < 5) {
      host.appendChild(el("p", "muted", "圖表數據不足"));
      return;
    }

    const ns = "http://www.w3.org/2000/svg";
    const W = 680, H = 315;
    const padL = 48, padR = 16, padT = 28, padB = 26;
    const priceH = 145, gap = 22, rsiTop = padT + priceH + gap, rsiH = H - rsiTop - padB;
    const plotW = W - padL - padR;

    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `${series[series.length - 1].date} 近120日價格與 RSI-${rule.rsi_n} 走勢圖`);

    const defs = document.createElementNS(ns, "defs");
    const grad = document.createElementNS(ns, "linearGradient");
    grad.setAttribute("id", "priceAreaFill");
    grad.setAttribute("x1", "0");
    grad.setAttribute("y1", "0");
    grad.setAttribute("x2", "0");
    grad.setAttribute("y2", "1");
    const s1 = document.createElementNS(ns, "stop");
    s1.setAttribute("offset", "0%");
    s1.setAttribute("stop-color", "#2dd4bf");
    s1.setAttribute("stop-opacity", "0.22");
    const s2 = document.createElementNS(ns, "stop");
    s2.setAttribute("offset", "100%");
    s2.setAttribute("stop-color", "#2dd4bf");
    s2.setAttribute("stop-opacity", "0.0");
    grad.appendChild(s1);
    grad.appendChild(s2);
    defs.appendChild(grad);
    svg.appendChild(defs);

    const closes = series.map((d) => d.close);
    const smas = series.map((d) => d.sma_200).filter((v) => v !== null && v !== undefined);
    const allP = closes.concat(smas);
    const minP = Math.min(...allP) * 0.98;
    const maxP = Math.max(...allP) * 1.02;
    const n = series.length;

    const xOf = (i) => padL + (i / Math.max(1, n - 1)) * plotW;
    const yPrice = (p) => padT + priceH - ((p - minP) / Math.max(1e-6, maxP - minP)) * priceH;
    const yRsi = (r) => rsiTop + rsiH - (Math.max(0, Math.min(100, r)) / 100) * rsiH;

    function addEl(tag, attrs, text) {
      const node = document.createElementNS(ns, tag);
      for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
      if (text !== undefined) node.textContent = text;
      svg.appendChild(node);
      return node;
    }

    // Price grid
    for (let g = 0; g <= 3; g++) {
      const val = minP + ((maxP - minP) * g) / 3;
      const y = yPrice(val);
      addEl("line", { x1: padL, y1: y, x2: W - padR, y2: y, stroke: "#1e293b", "stroke-dasharray": "3 3" });
      addEl("text", { x: padL - 6, y: y + 4, fill: "#94a3b8", "font-size": 11, "text-anchor": "end" }, val.toFixed(1));
    }

    // Area under price line
    const priceCoords = series.map((d, i) => `${xOf(i).toFixed(1)},${yPrice(d.close).toFixed(1)}`);
    const areaPts = `${padL},${padT + priceH} ${priceCoords.join(" ")} ${xOf(n - 1).toFixed(1)},${padT + priceH}`;
    addEl("polygon", { fill: "url(#priceAreaFill)", points: areaPts });

    // SMA 200 line
    const smaPts = [];
    series.forEach((d, i) => {
      if (d.sma_200 !== null && d.sma_200 !== undefined) smaPts.push(`${xOf(i).toFixed(1)},${yPrice(d.sma_200).toFixed(1)}`);
    });
    if (smaPts.length > 1) {
      addEl("polyline", { fill: "none", stroke: "#fbbf24", "stroke-width": 1.4, "stroke-dasharray": "4 3", points: smaPts.join(" ") });
    }

    // Price line
    addEl("polyline", { fill: "none", stroke: "#2dd4bf", "stroke-width": 2, points: priceCoords.join(" ") });

    // RSI 80/20 shading & lines
    const [hiS, loS] = String(rule.threshold_pair || "80/20").split("/");
    const hiV = Number(hiS), loV = Number(loS);
    addEl("rect", { x: padL, y: yRsi(100), width: plotW, height: yRsi(hiV) - yRsi(100), fill: "rgba(251,113,133,0.12)" });
    addEl("rect", { x: padL, y: yRsi(loV), width: plotW, height: yRsi(0) - yRsi(loV), fill: "rgba(52,211,153,0.12)" });

    for (const lvl of [loV, 50, hiV]) {
      const yr = yRsi(lvl);
      addEl("line", { x1: padL, y1: yr, x2: W - padR, y2: yr, stroke: lvl === 50 ? "#334155" : "#475569", "stroke-dasharray": "3 3" });
      addEl("text", { x: padL - 6, y: yr + 3, fill: "#94a3b8", "font-size": 11, "text-anchor": "end" }, String(lvl));
    }

    const rsiKey = "rsi_" + (rule.rsi_n === 6 || rule.rsi_n === 9 || rule.rsi_n === 14 ? rule.rsi_n : 14);
    const rsiPts = [];
    series.forEach((d, i) => {
      if (d[rsiKey] !== null && d[rsiKey] !== undefined) rsiPts.push(`${xOf(i).toFixed(1)},${yRsi(d[rsiKey]).toFixed(1)}`);
    });
    if (rsiPts.length > 1) {
      addEl("polyline", { fill: "none", stroke: "#818cf8", "stroke-width": 1.9, points: rsiPts.join(" ") });
    }

    // X-axis date labels + legend
    addEl("text", { x: padL, y: H - 6, fill: "#94a3b8", "font-size": 11 }, series[0].date);
    addEl("text", { x: W - padR, y: H - 6, fill: "#94a3b8", "font-size": 11, "text-anchor": "end" }, series[n - 1].date);
    addEl("text", { x: padL, y: 15, fill: "#94a3b8", "font-size": 12 }, "青綠: 收市價  |  黃虛線: 200天線  |  紫線: RSI-" + rule.rsi_n);

    host.appendChild(svg);
  }

  // ---- Detail Panel & Option Cards ----
  let selectedSignal = null;

  function renderSignalDetail(item) {
    selectedSignal = item;
    const panel = document.getElementById("signal-detail-panel");
    panel.hidden = false;

    const head = document.getElementById("detail-header");
    clearNode(head);
    const rule = item.rule;
    const titleWrap = el("div");
    titleWrap.appendChild(el("h2", "", `${item.code} ${item.stock_name} · HK$${fmtNum(item.close, 2)}`));
    titleWrap.appendChild(el("div", "muted", `${rule.label_tc} · 觸發日 ${item.date} · ${item.trend_regime === "Above_200DMA" ? "高於200天線" : "低於200天線"}`));
    head.appendChild(titleWrap);

    const badgeWrap = el("div", "detail-header-metrics");
    const [tTxt, tCls] = tierLabel(rule.tier);
    badgeWrap.appendChild(el("span", "tag-inline " + tCls, tTxt));
    if ((item.matched_rule_count || 1) > 1) {
      badgeWrap.appendChild(el("span", "tag-inline warn", `共振 ${item.matched_rule_count} 規則`));
    }
    if (item.has_open_overlap) {
      badgeWrap.appendChild(el("span", "tag-inline bad", "已有持倉"));
    }
    badgeWrap.appendChild(el("span", "tag-inline accent", "綜合分 " + fmtNum(item.final_rank_score, 1)));
    head.appendChild(badgeWrap);

    // Native <details> listing all confirming rules on same stock-day
    const confHost = document.getElementById("detail-confluence-host");
    clearNode(confHost);
    const mDetails = item.matched_rules_detail || [];
    if (mDetails.length > 1) {
      confHost.hidden = false;
      const det = el("details", "confluence-details");
      const periods = (item.matched_rsi_periods || []).map((p) => "RSI-" + p).join(" / ");
      det.appendChild(el("summary", "", `查看同日觸發之 ${mDetails.length} 條共振規則（${periods || "多週期"}）`));
      const ul = el("ul", "confluence-rule-list");
      for (const mr of mDetails) {
        const li = el("li", "confluence-rule-item");
        const left = el("span");
        left.appendChild(el("strong", "", mr.label_tc));
        left.appendChild(document.createTextNode(` (${mr.rule_id})`));
        const right = el(
          "span",
          "",
          `後驗勝率 ${fmtPct(mr.posterior_win_pct, 1, false)} · 10日超額 ${fmtPct(mr.mean_excess_c2c_10d_pct, 2)} · 信心 ${fmtNum(mr.signal_confidence, 1)} · 綜合 ${fmtNum(mr.final_rank_score, 1)}`
        );
        li.appendChild(left);
        li.appendChild(right);
        ul.appendChild(li);
      }
      det.appendChild(ul);
      confHost.appendChild(det);
    } else {
      confHost.hidden = true;
    }

    // SVG chart
    const series = (PAYLOAD.stock_series_map || {})[item.code] || [];
    renderStockSvgChart(document.getElementById("detail-svg-host"), series, rule);

    // Evidence breakdown
    const evHost = document.getElementById("detail-evidence-body");
    clearNode(evHost);
    const cb = item.confidence_breakdown || {};
    const list = el("div", "ev-list");
    const evRows = [
      ["歷史 / 後驗勝率", `${fmtPct(rule.hist_opt_win_rate_pct, 1, false)} → ${fmtPct(rule.posterior_win_pct, 1, false)}`],
      ["10日超額 / 中位回報", `${fmtPct((rule.mean_excess_c2c_10d ?? 0) * 100, 2)} / ${fmtPct((rule.median_c2c_10d ?? 0) * 100, 2)}`],
      ["歷史樣本 (交易日)", `${rule.n_events} 宗 (${rule.n_unique_dates} 日)`],
      ["10日正股均回報 (P10/P90)", `${fmtPct(rule.mean_c2c_10d * 100, 2)} (${fmtPct((rule.p10_c2c_10d ?? 0) * 100, 1)} / ${fmtPct((rule.p90_c2c_10d ?? 0) * 100, 1)})`],
      ["樣本外 (OOS)", `${cb.oos_note || "-"}`],
      ["大市趨勢及聚類", `${cb.regime_note || "-"} | ${cb.clustering_note || ""}`],
      ["信心總分 (0-100)", `${fmtNum(item.signal_confidence, 1)} (勝率超額${cb.hit_lift}+樣本${cb.sample_size}+OOS${cb.oos_consistency}+趨勢${cb.regime_match}+聚類${cb.clustering})`],
      ["IV / HV", item.iv_hv_ratio ? `${fmtNum(item.iv_hv_ratio, 2)} (IV ${fmtNum(item.iv_pct, 1)}% / HV ${fmtNum(item.hv_pct, 1)}%)` : "-"],
    ];
    for (const [k, v] of evRows) {
      const box = el("div", "ev-item");
      box.appendChild(el("span", "ev-k", k));
      box.appendChild(el("span", "ev-v", v));
      list.appendChild(box);
    }
    evHost.appendChild(list);

    // Theoretical BSM Option cards
    renderOptionCards(item);
  }

  function _budgetHkd() {
    const cap = Number(document.getElementById("cfg-capital").value || 1000000);
    const allocPct = Number(document.getElementById("cfg-alloc").value || 2.0);
    return cap * (allocPct / 100.0);
  }

  function renderOptionCards(item) {
    document.getElementById("detail-adaptive-note").textContent = "結構建議：" + (item.adaptive_recommendation_tc || "");
    const cardsHost = document.getElementById("detail-option-cards");
    clearNode(cardsHost);

    if (!item.has_hk_options || !item.option_cards || item.option_cards.length === 0) {
      cardsHost.appendChild(el("div", "empty-card", "此股份暫無上市股票期權，僅作正股技術觀察。"));
      return;
    }

    const cap = Number(document.getElementById("cfg-capital").value || 1000000);
    const allocPct = Number(document.getElementById("cfg-alloc").value || 2.0);
    const budgetHkd = cap * (allocPct / 100.0);

    for (const c of item.option_cards) {
      const card = el("article", "opt-card" + (c.is_adaptive_primary ? " primary-card" : ""));
      const top = el("div", "opt-card-top");
      const titleBox = el("div");
      titleBox.appendChild(el("strong", "", c.structure_tc));
      titleBox.appendChild(el("div", "muted", c.contract_code));
      top.appendChild(titleBox);
      top.appendChild(el("span", "tag-inline " + (c.is_adaptive_primary ? "accent" : ""), c.is_adaptive_primary ? "首選 · " + c.option_worth_score + "分" : "備選 · " + c.option_worth_score + "分"));
      card.appendChild(top);

      card.appendChild(el("div", "tag-inline " + (c.tradeable ? "good" : "warn"), c.quote_status));

      const dynLots = c.premium_per_lot_hkd > 0 ? Math.max(1, Math.floor(budgetHkd / c.premium_per_lot_hkd)) : 1;
      const mGrid = el("div", "opt-metrics-grid");
      const metrics = [
        ["到期 / DTE", `${c.expiry} (${c.dte}日)`],
        ["行使價", c.strike_short ? `${c.strike_long} / ${c.strike_short}` : String(c.strike_long)],
        ["Delta / 槓桿", `${fmtNum(c.delta, 2)}Δ / ${fmtNum(c.eff_leverage, 1)}x`],
        [c.is_theoretical ? "理論價" : "中間價", `HK$${fmtNum(c.mid_or_theo, 3)}`],
        ["每張期權金", `HK$${Number(c.premium_per_lot_hkd || 0).toLocaleString()} (${c.lot_size}股)`],
        ["建議張數", `${dynLots} 張 (約HK$${Math.round(dynLots * c.premium_per_lot_hkd).toLocaleString()})`],
        ["買賣差價", c.spread_pct !== null ? fmtPct(c.spread_pct, 2, false) : "無即時報價"],
        ["打和點", `HK$${fmtNum(c.breakeven, 2)}`],
        ["每日時間值 (Theta)", fmtPct(c.theta_per_day_pct, 2)],
      ];
      for (const [mk, mv] of metrics) {
        const mb = el("div", "opt-metric");
        mb.appendChild(el("div", "ev-k", mk));
        mb.appendChild(el("div", "ev-v", mv));
        mGrid.appendChild(mb);
      }
      card.appendChild(mGrid);

      // Scenario table
      const scenTbl = el("table", "scen-table");
      const sh = el("thead");
      const shr = el("tr");
      ["第10日情境", "正股變幅", "估算期權價", "估算回報"].forEach((h) => shr.appendChild(el("th", "", h)));
      sh.appendChild(shr);
      scenTbl.appendChild(sh);
      const sb = el("tbody");
      for (const sc of c.scenarios_day10 || []) {
        const tr = el("tr");
        tr.appendChild(el("td", "", sc.label));
        tr.appendChild(el("td", "", fmtPct(sc.stock_move_pct, 2)));
        tr.appendChild(el("td", "", "HK$" + fmtNum(sc.opt_price_day10, 3)));
        const retTd = el("td", sc.opt_return_pct >= 0 ? "pos" : "neg", fmtPct(sc.opt_return_pct, 1));
        tr.appendChild(retTd);
        sb.appendChild(tr);
      }
      scenTbl.appendChild(sb);
      card.appendChild(scenTbl);

      card.appendChild(el("div", "exit-box", "止賺止蝕：" + c.exit_plan_tc));
      cardsHost.appendChild(card);
    }
  }

  // ---- Tab 1: Signals & Recent 10d ----
  function renderSignalsTab() {
    const dirVal = document.getElementById("filter-direction").value;
    const tierVal = document.getElementById("filter-tier").value;
    const minConf = Number(document.getElementById("filter-min-conf").value || 0);
    const optOnly = document.getElementById("filter-options-only").checked;

    const allSigs = PAYLOAD.signals || [];
    const filtered = allSigs.filter((s) => {
      if (dirVal !== "ALL" && s.rule.direction !== dirVal) return false;
      if (tierVal !== "ALL" && s.rule.tier !== tierVal) return false;
      if (s.signal_confidence < minConf) return false;
      if (optOnly && !s.has_hk_options) return false;
      return true;
    });

    const tbody = document.getElementById("signals-tbody");
    clearNode(tbody);
    document.getElementById("signals-count-label").textContent = `顯示 ${filtered.length} / ${allSigs.length} 宗`;

    const emptyBox = document.getElementById("signals-empty-state");
    const tableSec = document.getElementById("signals-table-section");

    if (allSigs.length === 0) {
      emptyBox.hidden = false;
      emptyBox.textContent = `收市日 ${PAYLOAD.scan_date || ""}（最新交易日）全市場 109 隻成分股暫無觸發 RSI 極值規則（未達 ≥80 或 ≤20 持續門檻）。可查看下方「近 10 個交易日觸發紀錄」，或轉往「觀察名單與極值」留意接近達標股份。`;
      tableSec.hidden = true;
      document.getElementById("signal-detail-panel").hidden = true;
    } else if (filtered.length === 0) {
      emptyBox.hidden = false;
      emptyBox.textContent = "目前篩選條件下無符合訊號（可取消「只顯示有期權股份」或調低最低信心）。";
      tableSec.hidden = true;
      document.getElementById("signal-detail-panel").hidden = true;
    } else {
      emptyBox.hidden = true;
      tableSec.hidden = false;

      for (const s of filtered) {
        const r = s.rule;
        const tr = el("tr");
        if (selectedSignal && selectedSignal.code === s.code && selectedSignal.rule.rule_id === r.rule_id) {
          tr.classList.add("selected-row");
        }

        const c1 = el("td");
        c1.dataset.value = s.code + " " + s.stock_name;
        c1.appendChild(el("strong", "", s.code + " "));
        c1.appendChild(el("span", "", s.stock_name));
        tr.appendChild(c1);

        const c2 = el("td", "wrap-cell");
        c2.dataset.value = r.label_tc;
        c2.appendChild(el("div", "", r.label_tc));
        if ((s.matched_rule_count || 1) > 1 || s.has_open_overlap) {
          const subRow = el("div", "cell-sub-row");
          if ((s.matched_rule_count || 1) > 1) {
            subRow.appendChild(el("span", "tag-inline warn", `共振 ${s.matched_rule_count} 規則`));
          }
          if (s.has_open_overlap) {
            subRow.appendChild(el("span", "tag-inline bad", "已有持倉"));
          }
          c2.appendChild(subRow);
        }
        tr.appendChild(c2);

        const [tTxt, tCls] = tierLabel(r.tier);
        const c3 = el("td");
        c3.dataset.value = tTxt;
        c3.appendChild(el("span", "tag-inline " + tCls, tTxt));
        tr.appendChild(c3);

        const c4 = el("td", "", fmtNum(s.rsi_value, 1));
        c4.dataset.value = s.rsi_value ?? "";
        tr.appendChild(c4);

        const postWin = r.posterior_win_pct ?? r.hist_opt_win_rate_pct;
        const c5 = el("td", "pos", fmtPct(postWin, 1, false));
        c5.dataset.value = postWin ?? "";
        tr.appendChild(c5);

        const excPct = (r.mean_excess_c2c_10d ?? 0) * 100.0;
        const c6 = el("td", excessClass(excPct, r.direction), fmtPct(excPct, 2));
        c6.dataset.value = excPct;
        tr.appendChild(c6);

        const c7 = el("td", "", fmtNum(s.iv_hv_ratio, 2));
        c7.dataset.value = s.iv_hv_ratio ?? "";
        tr.appendChild(c7);

        const c8 = el("td", "", fmtNum(s.signal_confidence, 1));
        c8.dataset.value = s.signal_confidence;
        tr.appendChild(c8);

        const c9 = el("td", "", s.has_hk_options ? fmtNum(s.best_option_worth_score, 1) : "-");
        c9.dataset.value = s.has_hk_options ? s.best_option_worth_score : -1;
        tr.appendChild(c9);

        const c10 = el("td");
        c10.dataset.value = s.final_rank_score;
        c10.appendChild(el("strong", "", fmtNum(s.final_rank_score, 1)));
        tr.appendChild(c10);

        let optStatus = "僅正股";
        let optCls = "";
        if (s.has_hk_options) {
          optStatus = "BSM 估算";
          optCls = "accent";
        }
        const c11 = el("td");
        c11.dataset.value = optStatus;
        c11.appendChild(el("span", "tag-inline " + optCls, optStatus));
        tr.appendChild(c11);

        tr.addEventListener("click", () => {
          Array.from(tbody.rows).forEach((row) => row.classList.remove("selected-row"));
          tr.classList.add("selected-row");
          renderSignalDetail(s);
        });
        tbody.appendChild(tr);
      }

      if (!selectedSignal || !filtered.includes(selectedSignal)) {
        tbody.rows[0].classList.add("selected-row");
        renderSignalDetail(filtered[0]);
      } else {
        renderSignalDetail(selectedSignal);
      }
    }

    // Recent 10d hits (deduplicated per date/code/direction)
    const recents = PAYLOAD.recent_10d_hits || [];
    const recSec = document.getElementById("recent-hits-section");
    const recBody = document.getElementById("recent-tbody");
    clearNode(recBody);
    if (recents.length > 0) {
      recSec.hidden = false;
      document.getElementById("recent-count-label").textContent = `${recents.length} 宗`;
      for (const rh of recents) {
        const tr = el("tr");
        const td0 = el("td", "", rh.date); td0.dataset.value = rh.date; tr.appendChild(td0);
        const td1 = el("td", "", rh.code + " " + rh.stock_name); td1.dataset.value = rh.code; tr.appendChild(td1);
        const td2 = el("td", "wrap-cell");
        td2.dataset.value = rh.rule_label_tc;
        td2.appendChild(el("span", "", rh.rule_label_tc));
        if ((rh.matched_rule_count || 1) > 1) {
          const sr = el("div", "cell-sub-row");
          sr.appendChild(el("span", "tag-inline warn", `共振 ${rh.matched_rule_count} 規則`));
          td2.appendChild(sr);
        }
        tr.appendChild(td2);

        const [tt, tc] = tierLabel(rh.tier);
        const td3 = el("td"); td3.dataset.value = tt; td3.appendChild(el("span", "tag-inline " + tc, tt)); tr.appendChild(td3);
        const td4 = el("td", "", fmtNum(rh.close, 2)); td4.dataset.value = rh.close; tr.appendChild(td4);
        const td5 = el("td", "", fmtNum(rh.rsi_value, 1)); td5.dataset.value = rh.rsi_value ?? ""; tr.appendChild(td5);
        const td6 = el("td", "pos", fmtPct(rh.posterior_win_pct, 1, false)); td6.dataset.value = rh.posterior_win_pct ?? ""; tr.appendChild(td6);
        const td7 = el("td", excessClass(rh.mean_excess_c2c_10d_pct, rh.direction), fmtPct(rh.mean_excess_c2c_10d_pct, 2)); td7.dataset.value = rh.mean_excess_c2c_10d_pct ?? ""; tr.appendChild(td7);
        const optTxt = rh.has_hk_options ? "有期權" : "無";
        const td8 = el("td"); td8.dataset.value = optTxt; td8.appendChild(el("span", "tag-inline " + (rh.has_hk_options ? "accent" : ""), optTxt)); tr.appendChild(td8);
        recBody.appendChild(tr);
      }
      applyRowCap("recent-table");
    } else {
      recSec.hidden = true;
      applyRowCap("recent-table");
    }
  }

  // ---- Tab 2: Watchlist & Extremes ----
  function renderWatchlistTab() {
    const watch = PAYLOAD.watchlist || [];
    document.getElementById("watch-count-label").textContent = `${watch.length} 隻接近達標`;
    document.getElementById("watch-empty").hidden = watch.length > 0;
    document.getElementById("watch-table-wrap").hidden = watch.length === 0;

    const wbody = document.getElementById("watch-tbody");
    clearNode(wbody);
    for (const w of watch) {
      const tr = el("tr");
      const r = w.rule;
      const td0 = el("td", "", w.code + " " + w.stock_name); td0.dataset.value = w.code; tr.appendChild(td0);
      const td1 = el("td", "", r.label_tc); td1.dataset.value = r.label_tc; tr.appendChild(td1);
      const td2 = el("td", "", fmtNum(w.close, 2)); td2.dataset.value = w.close; tr.appendChild(td2);
      const td3 = el("td", "", fmtNum(w.rsi_value, 1)); td3.dataset.value = w.rsi_value ?? ""; tr.appendChild(td3);
      const td4 = el("td", "wrap-cell", w.near_reason); td4.dataset.value = w.near_reason; tr.appendChild(td4);
      const wPost = r.posterior_win_pct ?? r.hist_opt_win_rate_pct;
      const td5 = el("td", "pos", fmtPct(wPost, 1, false)); td5.dataset.value = wPost ?? ""; tr.appendChild(td5);
      const wOptTxt = w.has_hk_options ? "有期權" : "無";
      const td6 = el("td"); td6.dataset.value = wOptTxt; td6.appendChild(el("span", "tag-inline " + (w.has_hk_options ? "accent" : ""), wOptTxt)); tr.appendChild(td6);
      wbody.appendChild(tr);
    }

    function fillExt(tbodyId, rows) {
      const tb = document.getElementById(tbodyId);
      clearNode(tb);
      for (const x of rows || []) {
        const tr = el("tr");
        const c0 = el("td", "", x.code + " " + x.stock_name); c0.dataset.value = x.code; tr.appendChild(c0);
        const c1 = el("td", "", fmtNum(x.close, 2)); c1.dataset.value = x.close ?? ""; tr.appendChild(c1);
        const c2 = el("td", "", fmtNum(x.rsi_6, 1)); c2.dataset.value = x.rsi_6 ?? ""; tr.appendChild(c2);
        const c3 = el("td", "", fmtNum(x.rsi_9, 1)); c3.dataset.value = x.rsi_9 ?? ""; tr.appendChild(c3);
        const c4 = el("td", "", fmtNum(x.rsi_14, 1)); c4.dataset.value = x.rsi_14 ?? ""; tr.appendChild(c4);
        const optFlag = x.has_hk_options ? "有" : "無";
        const tdOpt = el("td");
        tdOpt.dataset.value = optFlag;
        tdOpt.appendChild(el("span", "tag-inline " + (x.has_hk_options ? "accent" : ""), optFlag));
        tr.appendChild(tdOpt);
        tb.appendChild(tr);
      }
    }
    fillExt("low-ext-tbody", PAYLOAD.rsi_low_extremes);
    fillExt("high-ext-tbody", PAYLOAD.rsi_high_extremes);
  }

  // ---- Tab 3: Revisit & Learning ----
  function renderLearningTab() {
    const learn = PAYLOAD.learning || {};
    const sum = learn.summary || {};
    const wd = learn.weight_diagnostics || {};
    const outcomes = learn.outcomes || [];

    const kpiHost = document.getElementById("learning-kpis");
    clearNode(kpiHost);
    const items = [
      [
        "累計交易 (去重)",
        String(sum.total_logged ?? 0),
        `持倉中 ${sum.open_count ?? 0} / 已平倉 ${sum.closed_count ?? 0}（觸發 ${sum.total_rule_triggers ?? sum.total_logged ?? 0} 規則）`,
      ],
      ["預測 / 實際勝率", `${fmtPct(sum.pred_win_rate_avg_pct, 1, false)} / ${fmtPct(sum.actual_win_rate_pct, 1, false)}`, "已平倉扣差價淨回報 > 0%"],
      ["預測 / 實際淨回報", `${fmtPct(sum.pred_mean_opt_net_ret_pct, 1)} / ${fmtPct(sum.actual_mean_opt_net_ret_pct, 1)}`, "期權 +50% 止賺 / -40% 止蝕 / 10日"],
      ["Brier 校準分", sum.mean_brier_score !== null && sum.mean_brier_score !== undefined ? fmtNum(sum.mean_brier_score, 4) : "-", "越近 0 越準確"],
    ];
    for (const [k, v, sub] of items) {
      const cell = el("div", "kpi-cell");
      cell.appendChild(el("div", "kpi-label", k));
      cell.appendChild(el("div", "kpi-value", v));
      cell.appendChild(el("div", "kpi-sub", sub));
      kpiHost.appendChild(cell);
    }

    // Single-rule vs Multi-rule confluence empirical comparison
    const cmpHost = document.getElementById("confluence-compare-body");
    clearNode(cmpHost);
    const cmp = sum.confluence_comparison || {};
    const sBkt = cmp.single_rule || { count: 0, win_rate_pct: null, mean_opt_net_ret_pct: null, mean_brier_score: null };
    const mBkt = cmp.multi_rule || { count: 0, win_rate_pct: null, mean_opt_net_ret_pct: null, mean_brier_score: null };

    const cmpGrid = el("div", "compare-grid");
    const buckets = [
      ["單一規則 (1 條)", sBkt],
      ["多規則共振 (≥2 條)", mBkt],
    ];
    for (const [title, bkt] of buckets) {
      const col = el("div", "compare-col");
      const head = el("div", "compare-col-head");
      head.appendChild(el("span", "", title));
      head.appendChild(el("span", "tag-inline accent", `${bkt.count ?? 0} 宗已平倉`));
      col.appendChild(head);

      const stats = el("div", "compare-stats");
      const pairs = [
        ["實際勝率", fmtPct(bkt.win_rate_pct, 1, false)],
        ["平均淨回報", fmtPct(bkt.mean_opt_net_ret_pct, 2)],
        ["Brier 分", bkt.mean_brier_score !== null && bkt.mean_brier_score !== undefined ? fmtNum(bkt.mean_brier_score, 4) : "-"],
      ];
      for (const [pk, pv] of pairs) {
        const box = el("div");
        box.appendChild(el("div", "ev-k", pk));
        box.appendChild(el("div", "ev-v", pv));
        stats.appendChild(box);
      }
      col.appendChild(stats);
      cmpGrid.appendChild(col);
    }
    cmpHost.appendChild(cmpGrid);

    let cmpTakeaway = "待累積更多已平倉交易再比較單一與多規則共振差異。";
    if ((sBkt.count || 0) > 0 && (mBkt.count || 0) > 0) {
      const winDiff = Number(mBkt.win_rate_pct) - Number(sBkt.win_rate_pct);
      const retDiff = Number(mBkt.mean_opt_net_ret_pct) - Number(sBkt.mean_opt_net_ret_pct);
      if (winDiff >= 2.0 && retDiff > 0) {
        cmpTakeaway = `實證顯示共振組目前表現較佳（勝率 ${winDiff >= 0 ? "+" : ""}${winDiff.toFixed(1)}pp，均回報 ${retDiff >= 0 ? "+" : ""}${retDiff.toFixed(2)}%）；仍維持單注注碼，不重複加注。`;
      } else {
        cmpTakeaway = `留意：共振組暫未勝過單一規則組（勝率 ${winDiff >= 0 ? "+" : ""}${winDiff.toFixed(1)}pp，均回報 ${retDiff >= 0 ? "+" : ""}${retDiff.toFixed(2)}%），因急跌日多個同源 RSI 變體易齊發，共振數僅作參考，切勿加注。`;
      }
    }
    cmpHost.appendChild(el("p", "compare-takeaway", cmpTakeaway));

    const govEl = document.getElementById("governance-summary");
    clearNode(govEl);
    const lc = learn.lifecycle_counts || {};
    govEl.appendChild(el("p", "", `規則狀態分佈：核心 ${lc.core ?? 0}、候選 ${lc.candidate ?? 0}、小樣本 ${lc.small_sample ?? 0}、觀察中 ${lc.watchlist ?? 0}、淘汰 ${lc.retired ?? 0}。`));
    if (wd.ready) {
      const corrStr = Object.entries(wd.correlations || {}).map(([k, v]) => `${k}: ${v >= 0 ? "+" : ""}${v}`).join(" | ");
      govEl.appendChild(el("p", "pos", `已累積 ${wd.closed_n} 宗已平倉交易（達 ≥30 宗門檻），各子分數與實測淨回報 Spearman 相關性：${corrStr}`));
    } else {
      govEl.appendChild(el("p", "muted", `目前累積 ${wd.closed_n ?? 0} 宗已平倉交易，達 30 宗後會啟動子分數權重 Spearman 校準。候選規則追蹤 ≥15 宗（≥8 日）、後驗勝率 ≥60% 且淨回報為正即晉升核心；若後驗勝率 <45%、均回報 <-5% 或偏差 <-15pp 則降級觀察。`));
    }

    document.getElementById("outcomes-count-label").textContent = `${outcomes.length} 宗`;
    document.getElementById("outcomes-empty").hidden = outcomes.length > 0;
    document.getElementById("outcomes-table-wrap").hidden = outcomes.length === 0;

    const obody = document.getElementById("outcomes-tbody");
    clearNode(obody);
    for (const o of outcomes) {
      const tr = el("tr");
      const t0 = el("td", "", o.scan_date); t0.dataset.value = o.scan_date; tr.appendChild(t0);
      const t1 = el("td", "", o.code + " " + o.stock_name); t1.dataset.value = o.code; tr.appendChild(t1);

      const t2 = el("td", "wrap-cell");
      t2.dataset.value = o.rule_id;
      t2.appendChild(el("div", "", `${o.rule_id} (${formatStructureName(o.primary_structure)})`));
      const mCnt = Number(o.matched_rule_count || 1);
      if (mCnt > 1 && o.matched_rule_ids) {
        const det = el("details", "confluence-details inline-details");
        det.appendChild(el("summary", "", `共振 ${mCnt} 規則`));
        const listText = String(o.matched_rule_ids).split("|").join("、");
        det.appendChild(el("div", "muted", listText));
        t2.appendChild(det);
      }
      tr.appendChild(t2);

      const t3 = el("td", "", fmtPct(o.pred_opt_win_prob_pct, 1, false)); t3.dataset.value = o.pred_opt_win_prob_pct ?? ""; tr.appendChild(t3);
      const winTxt = o.actual_opt_win === 1 ? "勝 (1)" : o.actual_opt_win === 0 ? "負 (0)" : "持倉中";
      const t4 = el("td", o.actual_opt_win === 1 ? "pos" : o.actual_opt_win === 0 ? "neg" : "muted", winTxt);
      t4.dataset.value = o.actual_opt_win === 1 ? 1 : o.actual_opt_win === 0 ? 0 : -1;
      tr.appendChild(t4);
      const t5 = el("td", "", fmtPct(o.pred_opt_med_ret_pct, 1)); t5.dataset.value = o.pred_opt_med_ret_pct; tr.appendChild(t5);
      const t6 = el("td", (o.actual_opt_ret_net_pct ?? 0) >= 0 ? "pos" : "neg", fmtPct(o.actual_opt_ret_net_pct, 1)); t6.dataset.value = o.actual_opt_ret_net_pct ?? ""; tr.appendChild(t6);
      const t7 = el("td", "", `${fmtPct(o.actual_mfe_pct, 1)} / ${fmtPct(o.actual_mae_pct, 1)}`); t7.dataset.value = o.actual_mfe_pct ?? ""; tr.appendChild(t7);
      const t8 = el("td", "wrap-cell");
      const statusTxt = formatOutcomeStatus(o.status);
      const reasonTxt = formatExitReason(o.exit_reason);
      const priceTxt = formatPricingSource(o.pricing_source);
      t8.dataset.value = `${statusTxt} ${reasonTxt}`;
      t8.appendChild(el("div", "", statusTxt));
      t8.appendChild(el("div", "muted", `${reasonTxt} · ${priceTxt}`));
      tr.appendChild(t8);
      obody.appendChild(tr);
    }
    applyRowCap("outcomes-table");

    const tbodyTracked = document.getElementById("tracked-rules-tbody");
    clearNode(tbodyTracked);
    const trackedRules = (PAYLOAD.rule_registry || []).filter((r) => (r.live_n || 0) > 0);
    if (trackedRules.length === 0) {
      const tr = el("tr");
      const td = el("td", "muted", "暫無已追蹤規則");
      td.colSpan = 8;
      tr.appendChild(td);
      tbodyTracked.appendChild(tr);
    } else {
      for (const r of trackedRules) {
        const tr = el("tr");
        const c0 = el("td", "", r.rule_id); c0.dataset.value = r.rule_id; tr.appendChild(c0);
        const [stTxt, stCls] = tierLabel(r.lifecycle_status);
        const tdSt = el("td"); tdSt.dataset.value = stTxt; tdSt.appendChild(el("span", "tag-inline " + stCls, stTxt)); tr.appendChild(tdSt);
        const c2 = el("td", "", fmtPct(r.hist_opt_win_rate_pct, 1, false)); c2.dataset.value = r.hist_opt_win_rate_pct ?? ""; tr.appendChild(c2);
        const c3 = el("td", "", `${r.live_n} (${r.live_closed_n})`); c3.dataset.value = r.live_n ?? 0; tr.appendChild(c3);
        const c4 = el("td", "", r.live_win_rate_pct !== null && r.live_win_rate_pct !== undefined ? fmtPct(r.live_win_rate_pct, 1, false) : "持倉中");
        c4.dataset.value = r.live_win_rate_pct ?? -1;
        tr.appendChild(c4);
        const c5 = el("td", "pos", fmtPct(r.posterior_win_pct, 1, false)); c5.dataset.value = r.posterior_win_pct ?? ""; tr.appendChild(c5);
        const c6 = el("td", "", r.live_mean_opt_ret !== null && r.live_mean_opt_ret !== undefined ? fmtPct(r.live_mean_opt_ret * 100, 1) : "-");
        c6.dataset.value = r.live_mean_opt_ret ?? -999999;
        tr.appendChild(c6);
        const c7 = el("td", "wrap-cell", r.governance_note || ""); c7.dataset.value = r.governance_note || ""; tr.appendChild(c7);
        tbodyTracked.appendChild(tr);
      }
    }
    applyRowCap("tracked-rules-table");
  }

  // ---- Tab 4: Rule Registry ----
  function renderRegistryTab() {
    const q = (document.getElementById("reg-search").value || "").trim().toLowerCase();
    const dir = document.getElementById("reg-dir").value;
    const tier = document.getElementById("reg-tier").value;
    const rules = (PAYLOAD.rule_registry || []).filter((r) => {
      if (dir !== "ALL" && r.direction !== dir) return false;
      if (tier !== "ALL" && r.tier !== tier) return false;
      if (q && !(r.rule_id.toLowerCase().includes(q) || r.label_tc.toLowerCase().includes(q))) return false;
      return true;
    });

    document.getElementById("registry-count-label").textContent = `顯示 ${rules.length} / 共 ${(PAYLOAD.rule_registry || []).length} 條`;
    const rbody = document.getElementById("registry-tbody");
    clearNode(rbody);
    for (const r of rules) {
      const tr = el("tr");
      const t0 = el("td", "wrap-cell", r.label_tc + " (" + r.rule_id + ")"); t0.dataset.value = r.rule_id; tr.appendChild(t0);
      const t1 = el("td", "", r.direction === "Low" ? "超賣 (Call)" : "超買 (Put)"); t1.dataset.value = r.direction; tr.appendChild(t1);
      const [stTxt, stCls] = tierLabel(r.lifecycle_status || r.tier);
      const t2 = el("td"); t2.dataset.value = stTxt; t2.appendChild(el("span", "tag-inline " + stCls, stTxt)); tr.appendChild(t2);
      const t3 = el("td", "", `${r.n_events} (${r.n_unique_dates}日)`); t3.dataset.value = r.n_events; tr.appendChild(t3);
      const t4 = el("td", "pos", fmtPct(r.hit_2pct_rate_pct, 2, false)); t4.dataset.value = r.hit_2pct_rate_pct; tr.appendChild(t4);
      const t5 = el("td", "pos", fmtPct(r.lift_pp, 2)); t5.dataset.value = r.lift_pp; tr.appendChild(t5);
      const t6 = el("td", "", fmtPct(r.mean_excess_c2c_10d * 100, 2)); t6.dataset.value = r.mean_excess_c2c_10d; tr.appendChild(t6);
      const oosStr = r.is_oos_same_sign ? "同向 (" + r.oos_n_events + ")" : "偏弱/未知 (" + r.oos_n_events + ")";
      const t7 = el("td", r.is_oos_same_sign ? "pos" : "warn-txt", oosStr); t7.dataset.value = oosStr; tr.appendChild(t7);
      const t8 = el("td", "", fmtPct(r.hist_opt_win_rate_pct, 1, false)); t8.dataset.value = r.hist_opt_win_rate_pct ?? ""; tr.appendChild(t8);
      const t9 = el("td", "", fmtPct(r.posterior_win_pct, 1, false)); t9.dataset.value = r.posterior_win_pct ?? ""; tr.appendChild(t9);
      rbody.appendChild(tr);
    }
    applyRowCap("registry-table");
  }

  function renderAll() {
    selectedSignal = null;
    renderHeader();
    renderSignalsTab();
    renderWatchlistTab();
    renderLearningTab();
    renderRegistryTab();
  }

  function initRefreshButton() {
    const btn = document.getElementById("btn-refresh");
    const msg = document.getElementById("refresh-msg");
    if (!btn || !msg) return;

    const isHttp = window.location.protocol === "http:" || window.location.protocol === "https:";
    if (!isLocalServer()) {
      liveServerReady = null;
      updateLiveStatusIndicator();
      btn.hidden = true;
      btn.disabled = true;
      msg.className = "refresh-msg ok";
      msg.textContent = isHttp
        ? "交易日 16:47 / 17:23 HKT 自動更新"
        : "靜態報告（開 start_eod_dashboard.bat 可手動更新）";
      return;
    }

    btn.hidden = false;
    let isRefreshing = false;
    let refreshStartMs = 0;
    let elapsedTimerId = null;
    let lastResultNote = null;

    function renderRefreshingState(customMsg) {
      const elapsedSec = refreshStartMs > 0 ? Math.floor((Date.now() - refreshStartMs) / 1000) : 0;
      btn.disabled = true;
      btn.textContent = elapsedSec > 0 ? `更新中 (${elapsedSec}s)...` : "更新中...";
      msg.className = "refresh-msg";
      msg.textContent =
        customMsg || "正從 Yahoo / HKEX 抓取最新收市價，約需 15–30 秒...";
    }

    async function checkStatus() {
      try {
        const res = await fetch("/api/status", { cache: "no-store" });
        if (!res.ok) return;
        const st = await res.json();
        liveServerReady = Boolean(st.ok);
        updateLiveStatusIndicator();

        if (isRefreshing) {
          return;
        }
        if (st.busy) {
          btn.disabled = true;
          btn.textContent = "背景更新中...";
          msg.className = "refresh-msg";
          msg.textContent = "正更新收市數據，請稍候...";
          return;
        }
        btn.disabled = false;
        btn.textContent = "更新收市數據";
        if (lastResultNote) {
          msg.className = "refresh-msg " + lastResultNote.cls;
          msg.textContent = lastResultNote.text;
        } else {
          msg.className = "refresh-msg ok";
          msg.textContent = `就緒 (${st.scan_date || "-"})`;
        }
      } catch (_) {
        liveServerReady = false;
        updateLiveStatusIndicator();
      }
    }

    btn.addEventListener("click", async () => {
      if (isRefreshing) return;
      isRefreshing = true;
      lastResultNote = null;
      refreshStartMs = Date.now();
      renderRefreshingState();
      if (elapsedTimerId !== null) window.clearInterval(elapsedTimerId);
      elapsedTimerId = window.setInterval(() => renderRefreshingState(), 1000);

      try {
        const res = await fetch("/api/refresh", { method: "POST" });
        const data = await res.json();
        if (!res.ok || !data.ok) {
          lastResultNote = {
            cls: "err",
            text: data.error || "更新失敗",
          };
          return;
        }
        PAYLOAD = data.payload;
        renderAll();
        lastResultNote = {
          cls: "ok",
          text: `已更新：${PAYLOAD.scan_date} (${PAYLOAD.generated_at})`,
        };
      } catch (err) {
        lastResultNote = {
          cls: "err",
          text: "連線失敗：" + (err && err.message ? err.message : "未知錯誤"),
        };
      } finally {
        if (elapsedTimerId !== null) {
          window.clearInterval(elapsedTimerId);
          elapsedTimerId = null;
        }
        isRefreshing = false;
        refreshStartMs = 0;
        if (lastResultNote) {
          msg.className = "refresh-msg " + lastResultNote.cls;
          msg.textContent = lastResultNote.text;
        }
        await checkStatus();
      }
    });

    checkStatus();
    window.setInterval(checkStatus, 15000);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") checkStatus();
    });
  }

  // ---- Init ----
  initTabs();
  [
    "signals-table",
    "recent-table",
    "watch-table",
    "low-ext-table",
    "high-ext-table",
    "outcomes-table",
    "tracked-rules-table",
    "registry-table",
  ].forEach(setupSortableTable);

  ["filter-direction", "filter-tier", "filter-min-conf", "filter-options-only"].forEach((id) => {
    document.getElementById(id).addEventListener("input", renderSignalsTab);
    document.getElementById(id).addEventListener("change", renderSignalsTab);
  });
  ["cfg-capital", "cfg-alloc"].forEach((id) => {
    const updateSizing = () => {
      if (selectedSignal) {
        renderOptionCards(selectedSignal);
      }
    };
    document.getElementById(id).addEventListener("input", updateSizing);
    document.getElementById(id).addEventListener("change", updateSizing);
  });
  ["reg-search", "reg-dir", "reg-tier"].forEach((id) => {
    document.getElementById(id).addEventListener("input", renderRegistryTab);
    document.getElementById(id).addEventListener("change", renderRegistryTab);
  });

  renderAll();
  initRefreshButton();
})();
