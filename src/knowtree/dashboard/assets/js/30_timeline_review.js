  // ---- View 3: Daily Evolution Trend SVG & Grouped Changelog Timeline ----
  let timelineFilter = "ALL";

  function renderTrendChart() {
    const wrap = document.getElementById("trend-chart");
    const days = DATA.daily_trend || [];
    if (!days.length) {
      wrap.innerHTML = '<div class="empty-state">暂无按天变更趋势数据。</div>';
      return;
    }
    const visibleDays = days.slice(-30);
    const barGroupW = 52;
    const padL = 36, padR = 20, padT = 24, padB = 34;
    const width = Math.max(540, padL + padR + visibleDays.length * barGroupW);
    const height = 210;
    const plotH = height - padT - padB;

    let maxVal = 1;
    for (const d of visibleDays) {
      const m = Math.max(
        d.created_nodes || 0,
        d.applied_gains || 0,
        d.exposures || 0,
        (d.misconceptions || 0) + (d.unfamiliars || 0)
      );
      if (m > maxVal) maxVal = m;
    }

    const gridLines = [];
    const ticks = Math.min(4, maxVal);
    for (let i = 0; i <= ticks; i++) {
      const val = Math.round((maxVal * i) / ticks);
      const y = padT + plotH - (val / maxVal) * plotH;
      gridLines.push(
        '<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (width - padR) + '" y2="' + y.toFixed(1) +
        '" stroke="#e5e8ef" stroke-dasharray="2,5" />' +
        '<text x="' + (padL - 6) + '" y="' + (y + 4).toFixed(1) + '" text-anchor="end" font-size="11" fill="#64748b">' + val + "</text>"
      );
    }

    const bars = [];
    const bw = 9;
    visibleDays.forEach((d, idx) => {
      const gx = padL + idx * barGroupW + 6;
      const series = [
        { val: d.created_nodes || 0, color: "#59a3c5", name: "新增" },
        { val: d.applied_gains || 0, color: "#52a88b", name: "提分" },
        { val: d.exposures || 0, color: "#8490b2", name: "涉猎" },
        { val: (d.misconceptions || 0) + (d.unfamiliars || 0), color: "#dd7670", name: "误区/陌生" }
      ];
      series.forEach((s, si) => {
        const h = (s.val / maxVal) * plotH;
        const y = padT + plotH - h;
        bars.push(
          '<rect x="' + (gx + si * (bw + 2)) + '" y="' + y.toFixed(1) + '" width="' + bw + '" height="' + h.toFixed(1) +
          '" rx="3" fill="' + s.color + '"><title>' + esc(d.date + " " + s.name + ": " + s.val) + "</title></rect>"
        );
      });
      const shortDate = (d.date || "").slice(5);
      bars.push(
        '<text x="' + (gx + 20) + '" y="' + (height - 10) + '" text-anchor="middle" font-size="10" fill="#64748b">' +
        esc(shortDate) + "</text>"
      );
    });

    wrap.innerHTML =
      '<svg width="' + width + '" height="' + height + '" viewBox="0 0 ' + width + " " + height + '" role="img" aria-label="每日演化趋势图">' +
      gridLines.join("") + '<line x1="' + padL + '" y1="' + (height - padB) + '" x2="' +
      (width - padR) + '" y2="' + (height - padB) + '" stroke="#cfd6e4" />' + bars.join("") + "</svg>";
  }

  function renderTimeline() {
    const chipsEl = document.getElementById("timeline-filter-chips");
    const filters = [
      { key: "ALL", label: "全部记录" },
      { key: "applied", label: "提分 (applied)" },
      { key: "exposed", label: "导读涉猎 (exposed)" },
      { key: "negative", label: "误区 / 陌生" },
      { key: "manual", label: "人工纠偏" },
      { key: "skipped", label: "冷却 / 防刷跳过" }
    ];
    chipsEl.innerHTML = filters.map(f =>
      '<button class="btn' + (timelineFilter === f.key ? " active" : "") +
      '" data-tl-filter="' + f.key + '">' + esc(f.label) + "</button>"
    ).join("");

    const root = document.getElementById("timeline-root");
    const days = DATA.timeline || [];
    const blocks = [];

    for (const day of days) {
      const filtered = (day.entries || []).filter(e => {
        if (timelineFilter === "ALL") return true;
        if (timelineFilter === "skipped") return e.status === "skipped";
        if (timelineFilter === "manual") return e.source === "manual";
        if (timelineFilter === "applied") return e.signal === "applied" && e.status === "applied";
        if (timelineFilter === "exposed") return e.signal === "exposed";
        if (timelineFilter === "negative") return e.signal === "misconception" || e.signal === "unfamiliar";
        return true;
      });
      if (!filtered.length) continue;

      const s = day.summary || {};
      const net = Number(s.net_delta) || 0;
      const itemsHtml = filtered.map(e => {
        const delta = Number(e.delta) || 0;
        const dCls = delta > 0 ? "delta-pos" : (delta < 0 ? "delta-neg" : "delta-zero");
        const dTxt = delta > 0 ? ("+" + delta) : String(delta);
        const clsTag = e.status === "skipped" ? "skipped" : (e.signal || e.source || "manual");
        const tagText = e.status === "skipped"
          ? ("跳过：" + (e.skip_reason || ""))
          : (e.signal || (e.source === "manual" ? "手动纠偏" : e.source));
        const redirText = e.redirected_from ? "（由 " + e.redirected_from + " 自动落至基础概念）" : "";
        const targetLeafPath = resolveLeafPath(e.resolved_path);
        return '<div class="timeline-item sig-' + esc(clsTag) + '"' +
          (targetLeafPath ? ' role="button" tabindex="0" style="cursor:pointer" data-leaf-path="' + esc(targetLeafPath) + '"' : "") + ">" +
          '<div><div style="font-weight:600">' + esc(e.resolved_path) +
          ' <span style="font-weight:400;color:var(--text-subtle)">· ' + esc(tagText) + esc(redirText) +
          (formatTimeMinute(e.timestamp) ? " · " + esc(formatTimeMinute(e.timestamp)) : "") + "</span></div>" +
          (e.insight ? '<div class="learning-line">个人感悟：' + esc(e.insight) + "</div>" : "") +
          (e.learned ? '<div class="learning-line">新学内容：' + esc(e.learned) + "</div>" : "") +
          (e.context ? '<div class="learning-line">背景：' + esc(e.context) + "</div>" : "") +
          (e.note ? '<div style="color:var(--text-muted);margin-top:4px">' + esc(e.note) + "</div>" : "") +
          '</div><span class="delta-pill ' + dCls + '">' + esc(e.before) + " → " + esc(e.after) + " (" + esc(dTxt) + ")</span></div>";
      }).join("");

      blocks.push(
        '<div class="timeline-day"><div class="timeline-day-header"><span>' + esc(day.date) +
        '</span><span style="font-weight:500;color:var(--text-muted)">新增 ' + (s.created_nodes || 0) +
        " · 提分 " + (s.applied_gains || 0) + " · 涉猎 " + (s.exposures || 0) + " · 误区/陌生 " + ((s.misconceptions || 0) + (s.unfamiliars || 0)) +
        " · 净变化 " + (net >= 0 ? ("+" + net) : String(net)) + "</span></div>" + itemsHtml + "</div>"
      );
    }

    root.innerHTML = blocks.length
      ? blocks.join("")
      : '<div class="empty-state">当前筛选条件下暂无变更记录。</div>';
  }

  // ---- View 4: Pending Consolidation & Today's Gainable Queue ----
  let reviewFilter = "ALL";
  const GAIN_REASON_BADGE_PREFIX = {
    cooldown_ready: "遗忘曲线到期 → 可升至 ",
    recovery: "掉分恢复期 → 可升至 ",
    full_mode: "可巩固涨分 → 可升至 "
  };

  function renderReviewQueue() {
    const rq = DATA.review_queue || {};
    const gainableList = rq.items || [];
    const misLeaves = rq.weak_leaves || [];

    const weakPool = misLeaves;

    // Deduplicated ALL pool
    const allMap = new Map();
    for (const item of gainableList) allMap.set(item.path, item);
    for (const item of weakPool) {
      if (!allMap.has(item.path)) allMap.set(item.path, item);
    }
    const allPool = Array.from(allMap.values());

    const chips = [
      { key: "ALL", label: "全部待关注 (" + allPool.length + ")" },
      { key: "GAINABLE", label: "今日可涨分 +10 (" + gainableList.length + ")" },
      { key: "WEAK", label: "历史误区与薄弱点 (" + weakPool.length + ")" }
    ];
    document.getElementById("review-filter-chips").innerHTML = chips.map(c =>
      '<button class="btn' + (reviewFilter === c.key ? " active" : "") +
      '" data-rev-filter="' + c.key + '">' + esc(c.label) + "</button>"
    ).join("");

    const list = reviewFilter === "GAINABLE" ? gainableList : (reviewFilter === "WEAK" ? weakPool : allPool);
    const root = document.getElementById("review-root");
    if (!list.length) {
      root.innerHTML = '<div class="empty-state">当前分类下暂无待复习或可涨分节点 🎉</div>';
      return;
    }

    root.innerHTML = list.map(item => {
      const badges = [];
      if (item.target_mastery != null) {
        const prefix = GAIN_REASON_BADGE_PREFIX[item.gain_reason] || "今日可涨分 → 可升至 ";
        badges.push('<span class="ready-badge">' + esc(prefix + item.target_mastery) + "</span>");
      }
      const misconceptionCount = (item.misconceptions || []).length;
      const misTag = misconceptionCount
        ? ' <span class="state-tag misconception-tag">误区 ' + misconceptionCount + "</span>"
        : "";
      const pathParts = String(item.path || "").split("/");
      const leafName = pathParts.pop();
      return '<div class="review-item" role="button" tabindex="0" data-leaf-path="' + esc(item.path) + '">' +
        '<div class="leaf-main"><div class="review-breadcrumb">' + esc(pathParts.join(" › ")) +
        '</div><div class="leaf-name">' + esc(leafName) + misTag + "</div></div>" +
        '<div class="node-right">' + badges.join("") + tierPill(item.mastery, item.tier, item.label) + "</div></div>";
    }).join("");
  }

