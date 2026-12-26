(function () {
  "use strict";
  let DATA = JSON.parse(document.getElementById("knowtree-data").textContent);

  const TIER_META = [
    { key: "NONE", label: "没有印象", range: "0", color: "#94a3b8" },
    { key: "VAGUE", label: "略有印象", range: "1~29", color: "#dd7670" },
    { key: "MODERATE", label: "较为了解", range: "30~59", color: "#dca64a" },
    { key: "FAMILIAR", label: "熟悉", range: "60~89", color: "#59a3c5" },
    { key: "PROFICIENT", label: "掌握", range: "90~99", color: "#52a88b" },
    { key: "MASTERED", label: "精通", range: "100", color: "#c5ad52" }
  ];
  const TIER_COLOR = Object.fromEntries(TIER_META.map(t => [t.key, t.color]));

  const leafIndex = new Map();
  function indexLeavesFromNodes(nodes) {
    for (const node of nodes || []) {
      if (node.node_kind === "leaf") {
        leafIndex.set(node.path, node);
      } else if (node.children) {
        indexLeavesFromNodes(node.children);
      }
    }
  }
  for (const disc of DATA.tree || []) {
    for (const course of disc.courses || []) {
      for (const mod of course.modules || []) {
        indexLeavesFromNodes(mod.children);
      }
    }
  }

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeSourceHref(href) {
    const value = String(href || "").trim();
    if (!value) return false;
    if (/^https?:\/\//i.test(value) || /^file:\/\//i.test(value)) return true;
    return !/^[a-z][a-z0-9+.-]*:/i.test(value) && !value.startsWith("//") &&
      !value.startsWith("/") && !value.split("/").some(part => part === "..");
  }

  function formatDateTimeMinute(ts, fallbackDate) {
    const match = String(ts || "").match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
    return match ? match[1] + " " + match[2] : String(fallbackDate || "");
  }

  function formatTimeMinute(ts) {
    const match = String(ts || "").match(/^\d{4}-\d{2}-\d{2}[T ](\d{2}:\d{2})/);
    return match ? match[1] : "";
  }

  function highlightText(text, query) {
    const raw = String(text == null ? "" : text);
    if (!query) return esc(raw);
    const low = raw.toLowerCase();
    const qLow = query.toLowerCase();
    let idx = 0;
    let out = "";
    while (idx < raw.length) {
      const hit = low.indexOf(qLow, idx);
      if (hit === -1) {
        out += esc(raw.slice(idx));
        break;
      }
      out += esc(raw.slice(idx, hit)) +
        '<mark class="highlight-mark">' + esc(raw.slice(hit, hit + query.length)) + "</mark>";
      idx = hit + query.length;
    }
    return out;
  }

  function tierPill(score, tier, label) {
    return '<span class="tier-pill tier-' + esc(tier) + '"><i class="tier-dot"></i>' +
      esc(score) + " · " + esc(label) + "</span>";
  }

  function scoreBar(score, tier) {
    const color = TIER_COLOR[tier] || "#94a3b8";
    const pct = Math.max(0, Math.min(100, Number(score) || 0));
    return '<span class="score-bar-wrap"><span class="score-bar-fill" style="width:' +
      pct + "%;background:" + color + '"></span></span>';
  }

  // ---- View 1: Header, Legend & KPI Cards ----
  function renderOverview() {
    const u = (DATA.meta && DATA.meta.user) || {};
    const parts = [];
    if (u.education) parts.push(u.education);
    if (u.major) parts.push(u.major);
    if (u.focus_topics && u.focus_topics.length) parts.push("主攻：" + u.focus_topics.join(" / "));
    parts.push("快照日期：" + ((DATA.meta && DATA.meta.as_of_date) || "-"));
    document.getElementById("user-meta").textContent = parts.join(" · ");

    const legendEl = document.getElementById("legend-bar");
    legendEl.innerHTML = TIER_META.map(t =>
      '<span class="tier-pill tier-' + t.key + '"><i class="tier-dot"></i>' +
      esc(t.range) + " " + esc(t.label) + "</span>"
    ).join("");

    const s = DATA.stats || {};
    const cards = [
      { label: "覆盖学科 / 课程", val: (s.discipline_count || 0) + " / " + (s.course_count || 0), sub: "L1 学科与 L2 课程骨架" },
      { label: "已实测 / 总知识点", val: (s.measured_leaf_count || 0) + " / " + (s.total_leaf_count || 0), sub: "已对话实测叶子与预设大纲总计" },
      { label: "全局平均掌握度", val: String(s.average_mastery || 0), sub: "0 ~ 100 纯整数课程均值" },
      { label: "今日变更数", val: String(s.today_changes || 0), sub: "日期 " + ((DATA.meta && DATA.meta.as_of_date) || "-") },
      { label: "遗忘曲线到期解锁", val: String(s.unlock_ready_count || 0), sub: "到期可突破 +10 · 薄弱/误区 " + (s.weak_leaf_count || 0) }
    ];
    document.getElementById("kpi-grid").innerHTML = cards.map(c =>
      '<div class="kpi-card"><div class="kpi-label">' + esc(c.label) +
      '</div><div class="kpi-value">' + esc(c.val) +
      '</div><div class="kpi-sub">' + esc(c.sub) + "</div></div>"
    ).join("");

    const dist = s.tier_distribution || {};
    const totalLeaves = s.measured_leaf_count || 0;
    const distEl = document.getElementById("dist-bar");
    if (totalLeaves > 0) {
      distEl.innerHTML = TIER_META.map(t => {
        const cnt = dist[t.key] || 0;
        const pct = (cnt / totalLeaves) * 100;
        if (!cnt) return "";
        return '<div class="dist-seg" style="width:' + pct.toFixed(2) + "%;background:" + t.color +
          '" title="' + esc(t.label) + ": " + cnt + '"></div>';
      }).join("");
    } else {
      distEl.innerHTML = '<div class="dist-seg" style="width:100%;background:#e2e8f0" title="暂无已实测叶子"></div>';
    }

    document.getElementById("tab-count-tree").textContent = String(s.measured_leaf_count || 0);
    const totalLogEntries = (DATA.timeline || []).reduce((acc, d) => acc + (d.entries ? d.entries.length : 0), 0);
    document.getElementById("tab-count-trend").textContent = String(totalLogEntries);
    const rq = DATA.review_queue || {};
    const revPaths = new Set();
    for (const it of (rq.items || [])) revPaths.add(it.path);
    for (const it of (rq.weak_leaves || [])) revPaths.add(it.path);
    document.getElementById("tab-count-review").textContent = String(revPaths.size);
    document.getElementById("tab-count-briefing").textContent = String(
      DATA.briefings && DATA.briefings.length ? DATA.briefings[0].items.length : 0
    );
  }

  // ---- View 2: Interactive Collapsible Knowledge Tree Heatmap ----
  const treeState = {
    query: "",
    tier: "ALL",
    onlyMeasured: false,
    forceExpand: null
  };

  function leafMatches(leaf, query, tier, onlyMeasured) {
    if (onlyMeasured && !leaf.is_measured) return false;
    if (tier !== "ALL" && leaf.tier !== tier) return false;
    if (!query) return true;
    const q = query.toLowerCase();
    if ((leaf.name || "").toLowerCase().includes(q)) return true;
    if ((leaf.path || "").toLowerCase().includes(q)) return true;
    if ((leaf.misconceptions || []).some(item =>
      String(item.content || "").toLowerCase().includes(q) ||
      String(item.at || "").toLowerCase().includes(q)
    )) return true;
    if ((leaf.insights || []).some(item =>
      String(item.content || "").toLowerCase().includes(q) ||
      String(item.at || "").toLowerCase().includes(q)
    )) return true;
    if ((leaf.learned_points || []).some(item =>
      String(item.content || "").toLowerCase().includes(q) ||
      String(item.at || "").toLowerCase().includes(q)
    )) return true;
    return (leaf.contexts || []).some(entry =>
      String(entry.context || "").toLowerCase().includes(q) ||
      String(entry.at || "").toLowerCase().includes(q) ||
      (entry.sources || []).some(source =>
        String(source.label || "").toLowerCase().includes(q) ||
        String(source.ref || "").toLowerCase().includes(q)
      )
    );
  }

  function filterKnowledgeNodes(nodes, query, tier, onlyMeasured) {
    const out = [];
    for (const node of nodes || []) {
      if (node.node_kind === "leaf") {
        if (leafMatches(node, query, tier, onlyMeasured)) out.push(node);
      } else {
        const q = query.toLowerCase();
        const selfMatch = query && ((node.name || "").toLowerCase().includes(q) || (node.path || "").toLowerCase().includes(q));
        const keptChildren = filterKnowledgeNodes(node.children, selfMatch ? "" : query, tier, onlyMeasured);
        if (keptChildren.length > 0 || (selfMatch && tier === "ALL" && !onlyMeasured)) {
          out.push(Object.assign({}, node, { children: keptChildren }));
        }
      }
    }
    return out;
  }

  function renderKnowledgeNodesHtml(nodes, query) {
    return nodes.map(node => {
      if (node.node_kind === "leaf") {
        const hlClass = query ? " highlight" : "";
        const unmeasuredClass = node.is_measured ? "" : " unmeasured";
        const statusTag = node.is_measured
          ? ""
          : '<span class="state-tag estimated">预设</span>';
        const readyTag = node.cooldown_ready ? '<span class="ready-badge">今日可解锁 +10</span>' : "";
        const misconceptionCount = (node.misconceptions || []).length;
        const insightCount = (node.insights || []).length;
        const noteTags =
          (misconceptionCount ? ' <span class="state-tag misconception-tag">误区 ' + misconceptionCount + "</span>" : "") +
          (insightCount ? ' <span class="state-tag insight-tag">感悟 ' + insightCount + "</span>" : "");
        const latestPoint = (node.learned_points || []).slice(-1)[0];
        const previewHtml = latestPoint && latestPoint.content
          ? '<div class="leaf-learning-preview">要点：' + highlightText(latestPoint.content, query) + "</div>"
          : "";
        return '<div class="leaf-row' + unmeasuredClass + hlClass + '" role="button" tabindex="0" data-leaf-path="' + esc(node.path) + '">' +
          '<div class="leaf-main"><div class="leaf-name">' + highlightText(node.name, query) + " " + statusTag + noteTags + "</div>" + previewHtml + "</div>" +
          '<div class="node-right">' + readyTag + scoreBar(node.mastery, node.tier) +
          tierPill(node.mastery, node.tier, node.label) + "</div></div>";
      }
      const collapsedClass = treeState.forceExpand === false ? " collapsed" : "";
      return '<div class="group-box' + collapsedClass + '">' +
        '<div class="node-header" data-toggle="1" role="button" tabindex="0">' +
        '<div class="node-left"><span class="chevron">▾</span><span class="node-title">' +
        highlightText(node.name, query) + '</span><span class="state-tag measured">分组 · ' +
        (node.measured_leaf_count || 0) + " 叶</span></div>" +
        '<div class="node-right">' + scoreBar(node.computed_mastery, node.tier) +
        tierPill(node.computed_mastery, node.tier, node.label) + "</div></div>" +
        '<div class="node-children">' + renderKnowledgeNodesHtml(node.children || [], query) + "</div></div>";
    }).join("");
  }

  function renderTree() {
    const root = document.getElementById("tree-root");
    const q = treeState.query.trim();
    const tier = treeState.tier;
    const onlyMeasured = treeState.onlyMeasured;
    const autoOpen = Boolean(q || tier !== "ALL" || treeState.forceExpand === true);

    const discBlocks = [];
    for (const disc of DATA.tree || []) {
      const qLow = q.toLowerCase();
      const discNameMatch = q && (disc.name || "").toLowerCase().includes(qLow);
      const courseBlocks = [];

      for (const course of disc.courses || []) {
        if (onlyMeasured && (course.measured_leaf_count || 0) === 0) continue;
        const courseNameMatch = q && (
          (course.name || "").toLowerCase().includes(qLow) ||
          (course.course_id || "").toLowerCase().includes(qLow)
        );
        const modBlocks = [];
        for (const mod of course.modules || []) {
          if (onlyMeasured && mod.is_prior_only) continue;
          const modNameMatch = q && (mod.name || "").toLowerCase().includes(qLow);
          const effectiveQuery = (discNameMatch || courseNameMatch || modNameMatch) ? "" : q;
          const keptChildren = filterKnowledgeNodes(mod.children || [], effectiveQuery, tier, onlyMeasured);

          const tierOkForEmptyMod = tier === "ALL" || mod.tier === tier;
          const includeMod =
            keptChildren.length > 0 ||
            (!onlyMeasured && tierOkForEmptyMod && (!q || discNameMatch || courseNameMatch || modNameMatch));
          if (!includeMod) continue;

          const modCollapsed = treeState.forceExpand === false
            ? " collapsed"
            : (!autoOpen && mod.is_prior_only ? " collapsed" : "");
          const priorCls = mod.is_prior_only ? " prior-only" : "";
          const stateBadge = mod.is_prior_only
            ? '<span class="state-tag estimated">估算 · 0/' + (mod.total_leaf_count || 0) + " 已实测</span>"
            : '<span class="state-tag measured">已实测 · ' + (mod.measured_leaf_count || 0) + "/" + (mod.total_leaf_count || 0) + "</span>";
          const childrenHtml = keptChildren.length
            ? renderKnowledgeNodesHtml(keptChildren, q)
            : '<div style="font-size:12px;color:var(--text-subtle);padding:4px 6px">暂无具体实测叶子（当前使用模块先验分 ' + esc(mod.prior) + "）</div>";

          modBlocks.push(
            '<div class="module-box' + priorCls + modCollapsed + '">' +
            '<div class="node-header" data-toggle="1" role="button" tabindex="0">' +
            '<div class="node-left"><span class="chevron">▾</span><span class="node-title">' +
            highlightText(mod.name, q) + "</span>" + stateBadge + "</div>" +
            '<div class="node-right">' + scoreBar(mod.computed_mastery, mod.tier) +
            tierPill(mod.computed_mastery, mod.tier, mod.label) + "</div></div>" +
            '<div class="node-children">' + childrenHtml + "</div></div>"
          );
        }

        if (!modBlocks.length && (course.modules || []).length === 0 &&
            !onlyMeasured && tier === "ALL" &&
            (!q || discNameMatch || courseNameMatch)) {
          const courseCollapsed = treeState.forceExpand === false ? " collapsed" : "";
          courseBlocks.push(
            '<div class="course-box' + courseCollapsed + '">' +
            '<div class="node-header"><div class="node-left"><span class="node-title">' +
            highlightText(course.name, q) + '</span><span class="state-tag estimated">暂无知识点</span></div>' +
            '<div class="node-right"><span style="font-size:12px;color:var(--text-subtle)">暂无归入的零散知识点</span></div></div></div>'
          );
        }
        if (!modBlocks.length) continue;
        const courseCollapsed = treeState.forceExpand === false ? " collapsed" : "";
        const modeTag = course.ceiling_mode === "ebbinghaus"
          ? '<span class="mode-tag mode-ebbinghaus">遗忘曲线</span>'
          : '<span class="mode-tag mode-full">冷启动置顶 100</span>';
        courseBlocks.push(
          '<div class="course-box' + courseCollapsed + '">' +
          '<div class="node-header" data-toggle="1" role="button" tabindex="0">' +
          '<div class="node-left"><span class="chevron">▾</span><span class="node-title">' +
          highlightText(course.name, q) + "</span>" + modeTag +
          '<span style="font-size:12px;color:var(--text-subtle)">' + (course.measured_leaf_count || 0) + " 实测叶</span></div>" +
          '<div class="node-right">' + scoreBar(course.computed_mastery, course.tier) +
          tierPill(course.computed_mastery, course.tier, course.label) + "</div></div>" +
          '<div class="node-children">' + modBlocks.join("") + "</div></div>"
        );
      }

      if (!courseBlocks.length) continue;

      const discCollapsed = treeState.forceExpand === false
        ? " collapsed"
        : (!autoOpen && (disc.total_leaf_count || 0) === 0 ? " collapsed" : "");
      discBlocks.push(
        '<div class="disc-card' + discCollapsed + '">' +
        '<div class="node-header" data-toggle="1" role="button" tabindex="0">' +
        '<div class="node-left"><span class="chevron">▾</span><span class="node-title" style="font-size:16px">' +
        highlightText(disc.name, q) + '</span><span style="font-size:12px;color:var(--text-subtle)">' +
        (disc.course_count || 0) + " 门课 · " + (disc.measured_leaf_count || 0) + " 实测叶</span></div>" +
        '<div class="node-right">' + scoreBar(disc.mastery, disc.tier) +
        tierPill(disc.mastery, disc.tier, disc.label) + "</div></div>" +
        '<div class="node-children">' + courseBlocks.join("") + "</div></div>"
      );
    }

    if (!discBlocks.length) {
      root.innerHTML = '<div class="empty-state">暂无匹配的知识树节点。可尝试清空搜索条件或运行 <code>python3 scripts/init_skills.py</code> / <code>knowtree update</code>。</div>';
      return;
    }
    root.innerHTML = discBlocks.join("");
  }

  function renderTierChips() {
    const el = document.getElementById("tier-filter-chips");
    const items = [{ key: "ALL", label: "全部档位" }].concat(
      TIER_META.map(t => ({ key: t.key, label: t.range + " " + t.label }))
    );
    el.innerHTML = items.map(it =>
      '<button class="btn' + (treeState.tier === it.key ? " active" : "") +
      '" data-tier="' + it.key + '">' + esc(it.label) + "</button>"
    ).join("");
  }

  // ---- Leaf Detail Drawer ----
  function openLeafDrawer(path) {
    const leaf = leafIndex.get(path);
    if (!leaf) return;
    const parents = String(leaf.path || "").split("/").filter(Boolean).slice(0, -1);
    if (leaf.course_name && parents[0] !== leaf.course_name) parents.unshift(leaf.course_name);
    if (leaf.discipline && parents[0] !== leaf.discipline) parents.unshift(leaf.discipline);
    document.getElementById("drawer-breadcrumb").textContent =
      parents.join(" › ");
    document.getElementById("drawer-title").textContent = leaf.name;

    let ceilingHtml = "";
    if (leaf.ceiling_mode === "full") {
      ceilingHtml =
        '<div class="ceiling-heading">' +
        '<span class="mode-tag mode-full">冷启动置顶 100</span>' +
        '</div><div class="drawer-callout">上限固定 100（stage 10/10），不受遗忘曲线冷却限制（仍受单日每节点 +10 防刷约束）。</div>';
    } else {
      const cells = [];
      for (let st = 1; st <= 10; st++) {
        const val = st * 10;
        const cls = val <= leaf.mastery ? " filled" : (st <= leaf.stage ? " unlocked" : "");
        cells.push('<div class="stage-cell' + cls + '">' + val + "</div>");
      }
      let statusLine = "";
      if (leaf.mastery >= 100) {
        statusLine = "已达成 100 精通！";
      } else if (leaf.mastery < leaf.ceiling) {
        statusLine = "当前低于已解锁上限 " + leaf.ceiling + "：每日巩固可 +10 快速恢复（到达上限后再走遗忘曲线冷却）" +
          (leaf.next_eligible_date ? "，下次可巩固日期：" + leaf.next_eligible_date : "。");
      } else if (leaf.cooldown_ready) {
        statusLine = "冷却已到期：今日巩固即可解锁下一档 " + Math.min(100, leaf.mastery + 10) + "！";
      } else if (leaf.last_applied_date == null) {
        statusLine = "尚未锚定冷却起点：首次对话暴露或准确运用后将自动以当天为起点。";
      } else if (leaf.next_eligible_date) {
        statusLine = "下次可提分日期：" + leaf.next_eligible_date +
          (leaf.days_until_eligible != null ? "（倒计时 " + leaf.days_until_eligible + " 天）" : "");
      }
      ceilingHtml =
        '<div class="ceiling-heading">' +
        '<span class="mode-tag mode-ebbinghaus">遗忘曲线 10 → 100</span>' +
        '<span>当前上限 ' + esc(leaf.ceiling) +
        "（stage " + esc(leaf.stage) + "/10）</span></div>" +
        '<div class="stage-grid">' + cells.join("") + "</div>" +
        '<div class="drawer-callout' + (leaf.cooldown_ready ? " ready" : "") + '">' + esc(statusLine) + "</div>";
    }

    function renderCollapsibleNotes(entries, opts) {
      if (!entries.length) {
        return '<div class="drawer-empty">' + esc(opts.emptyText) + "</div>";
      }
      const items = entries.slice().reverse().map(item =>
        '<li class="' + opts.itemClass + '">' +
        '<div class="note-time">' + esc(item.at || "") + "</div>" +
        '<div class="note-content">' + esc(item.content || "") + "</div></li>"
      ).join("");
      return '<details class="drawer-collapse">' +
        '<summary class="drawer-collapse-summary">' +
        '<span class="drawer-collapse-left"><span class="drawer-collapse-chevron" aria-hidden="true">▸</span>' +
        '<span>' + esc(opts.countLabel.replace("{n}", String(entries.length))) + "</span></span>" +
        '<span class="drawer-collapse-hint">点击展开详情</span></summary>' +
        '<ul class="' + opts.listClass + '">' + items + "</ul></details>";
    }

    const misconceptions = leaf.misconceptions || [];
    const misconceptionsHtml = renderCollapsibleNotes(misconceptions, {
      emptyText: "暂无历史误区记录。",
      countLabel: "共 {n} 条历史误区",
      listClass: "misconception-list",
      itemClass: "misconception-item"
    });
    const insights = leaf.insights || [];
    const insightsHtml = renderCollapsibleNotes(insights, {
      emptyText: "暂无个人感悟记录。",
      countLabel: "共 {n} 条个人感悟",
      listClass: "insight-list",
      itemClass: "insight-item"
    });
    const learnedPoints = leaf.learned_points || [];
    const learnedPointsHtml = learnedPoints.length
      ? '<ul class="learned-list">' + learnedPoints.slice().reverse().map(item =>
          '<li class="learned-item">' +
          '<div class="note-time">' + esc(item.at || "") + "</div>" +
          '<div class="note-content">' + esc(item.content || "") + "</div></li>"
        ).join("") + "</ul>"
      : '<div class="drawer-empty">暂无知识要点记录。</div>';

    const contexts = leaf.contexts || [];
    const contextsHtml = contexts.length
      ? '<details class="drawer-collapse">' +
        '<summary class="drawer-collapse-summary">' +
        '<span class="drawer-collapse-left"><span class="drawer-collapse-chevron" aria-hidden="true">▸</span>' +
        '<span>共 ' + contexts.length + ' 条学习背景与来源</span></span>' +
        '<span class="drawer-collapse-hint">点击展开详情</span></summary>' +
        '<ul class="context-list">' + contexts.slice().reverse().map(entry => {
          const sources = entry.sources || [];
          const sourceHtml = sources.map(source => {
            if (source.exists === false) {
              return '<span class="source-missing">' + esc(source.label) + "（本地文件已移除）</span>";
            }
            if (!safeSourceHref(source.href)) {
              return '<span class="source-missing">' + esc(source.label) + "（来源链接不安全）</span>";
            }
            return '<a class="source-link" href="' + esc(source.href) + '" target="_blank" rel="noopener noreferrer">' +
              esc(source.label) + "</a>";
          }).join(" · ");
          const context = entry.context || "";
          const backgroundHtml = context || sources.length
            ? '<div class="learning-line">背景：' + esc(context) +
              (sourceHtml ? (context ? "（附件：" : "") + sourceHtml + (context ? "）" : "") : "") +
              "</div>"
            : "";
          return '<li class="context-card">' +
            '<div class="note-time">' + esc(entry.at || "") + "</div>" +
            backgroundHtml + "</li>";
        }).join("") + "</ul></details>"
      : '<div class="drawer-empty">暂无学习背景与来源记录。</div>';

    const hist = leaf.history || [];
    const histHtml = hist.length
      ? hist.slice().reverse().map(h => {
          const delta = Number(h.delta) || 0;
          const dCls = delta > 0 ? "delta-pos" : (delta < 0 ? "delta-neg" : "delta-zero");
          const dTxt = delta > 0 ? ("+" + delta) : String(delta);
          const tag = h.status === "skipped"
            ? ("skipped: " + (h.skip_reason || ""))
            : (h.signal || h.source || "");
          return '<div class="history-item sig-' + esc(h.status === "skipped" ? "skipped" : (h.signal || h.source)) + '">' +
            '<div class="history-head"><div><div class="history-time">' + esc(formatDateTimeMinute(h.timestamp, h.date)) + "</div>" +
            '<div class="history-signal">' + esc(tag) + '</div></div><span class="delta-pill ' + dCls + '">' +
            esc(h.before) + " → " + esc(h.after) + " (" + esc(dTxt) + ")</span></div>" +
            (h.note ? '<div class="history-note">' + esc(h.note) + "</div>" : "") + "</div>";
        }).join("")
      : '<div class="drawer-empty">暂无变更轨迹记录。</div>';

    document.getElementById("drawer-body").innerHTML =
      '<div class="drawer-hero"><div class="drawer-hero-top"><div class="drawer-big-score">' + esc(leaf.mastery) +
      '<span class="drawer-score-total">/ 100</span></div>' +
      tierPill(leaf.mastery, leaf.tier, leaf.label) + "</div>" +
      '<div class="drawer-progress">' + scoreBar(leaf.mastery, leaf.tier) + '</div><div class="drawer-meta-grid">' +
      '<div class="drawer-meta"><span class="drawer-meta-label">实测次数</span><span class="drawer-meta-value">' + esc(leaf.evidence_count) + " 次</span></div>" +
      '<div class="drawer-meta"><span class="drawer-meta-label">上次巩固</span><span class="drawer-meta-value">' + esc(leaf.last_applied_date || "暂无") + "</span></div>" +
      '<div class="drawer-meta"><span class="drawer-meta-label">最近出现</span><span class="drawer-meta-value">' + esc(formatDateTimeMinute(leaf.last_seen_at, "") || "暂无") + "</span></div></div></div>" +
      '<div class="drawer-section"><h3>上限策略与解锁进度</h3>' + ceilingHtml + "</div>" +
      '<div class="drawer-section"><h3>历史误区</h3>' + misconceptionsHtml + "</div>" +
      '<div class="drawer-section"><h3>个人感悟</h3>' + insightsHtml + "</div>" +
      '<div class="drawer-section"><h3>知识要点</h3>' + learnedPointsHtml + "</div>" +
      '<div class="drawer-section"><h3>学习背景与来源</h3>' + contextsHtml + "</div>" +
      '<div class="drawer-section"><h3>节点专属变更轨迹</h3><div class="history-list">' + histHtml + "</div></div>";

    document.getElementById("drawer-backdrop").classList.add("open");
    const drawer = document.getElementById("leaf-drawer");
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
  }

  function closeLeafDrawer() {
    document.getElementById("drawer-backdrop").classList.remove("open");
    const drawer = document.getElementById("leaf-drawer");
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
  }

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
        const canOpen = leafIndex.has(e.resolved_path);
        return '<div class="timeline-item sig-' + esc(clsTag) + '"' +
          (canOpen ? ' role="button" tabindex="0" style="cursor:pointer" data-leaf-path="' + esc(e.resolved_path) + '"' : "") + ">" +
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

  // ---- View 4: Pending Consolidation & Forgetting-Curve Unlock Queue ----
  let reviewFilter = "ALL";

  function renderReviewQueue() {
    const rq = DATA.review_queue || {};
    const ebbReady = rq.items || [];
    const misLeaves = rq.weak_leaves || [];

    const weakPool = misLeaves;

    // Deduplicated ALL pool
    const allMap = new Map();
    for (const item of ebbReady) allMap.set(item.path, item);
    for (const item of weakPool) {
      if (!allMap.has(item.path)) allMap.set(item.path, item);
    }
    const allPool = Array.from(allMap.values());

    const chips = [
      { key: "ALL", label: "全部待关注 (" + allPool.length + ")" },
      { key: "EBBINGHAUS_READY", label: "遗忘曲线到期可解锁 +10 (" + ebbReady.length + ")" },
      { key: "WEAK", label: "历史误区与薄弱点 (" + weakPool.length + ")" }
    ];
    document.getElementById("review-filter-chips").innerHTML = chips.map(c =>
      '<button class="btn' + (reviewFilter === c.key ? " active" : "") +
      '" data-rev-filter="' + c.key + '">' + esc(c.label) + "</button>"
    ).join("");

    const list = reviewFilter === "EBBINGHAUS_READY" ? ebbReady : (reviewFilter === "WEAK" ? weakPool : allPool);
    const root = document.getElementById("review-root");
    if (!list.length) {
      root.innerHTML = '<div class="empty-state">当前分类下暂无待复习或可解锁节点 🎉</div>';
      return;
    }

    root.innerHTML = list.map(item => {
      const badges = [];
      if (item.unlock_target_mastery != null) {
        badges.push('<span class="ready-badge">遗忘曲线到期 → 可解锁 ' + esc(item.unlock_target_mastery) + "</span>");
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

  // ---- Event Wiring ----
  document.querySelectorAll(".tab-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
      document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById("panel-" + btn.dataset.tab).classList.add("active");
    });
  });

  document.getElementById("tree-search").addEventListener("input", e => {
    treeState.query = e.target.value;
    treeState.forceExpand = null;
    renderTree();
  });
  document.getElementById("only-measured").addEventListener("change", e => {
    treeState.onlyMeasured = e.target.checked;
    renderTree();
  });
  document.getElementById("btn-expand-all").addEventListener("click", () => {
    treeState.forceExpand = true;
    renderTree();
  });
  document.getElementById("btn-collapse-all").addEventListener("click", () => {
    treeState.forceExpand = false;
    renderTree();
  });

  document.getElementById("tier-filter-chips").addEventListener("click", e => {
    const btn = e.target.closest("[data-tier]");
    if (!btn) return;
    treeState.tier = btn.dataset.tier;
    renderTierChips();
    renderTree();
  });

  document.getElementById("timeline-filter-chips").addEventListener("click", e => {
    const btn = e.target.closest("[data-tl-filter]");
    if (!btn) return;
    timelineFilter = btn.dataset.tlFilter;
    renderTimeline();
  });

  document.getElementById("review-filter-chips").addEventListener("click", e => {
    const btn = e.target.closest("[data-rev-filter]");
    if (!btn) return;
    reviewFilter = btn.dataset.revFilter;
    renderReviewQueue();
  });

  document.addEventListener("click", e => {
    const leafEl = e.target.closest("[data-leaf-path]");
    if (leafEl) {
      openLeafDrawer(leafEl.dataset.leafPath);
      return;
    }
    const header = e.target.closest('[data-toggle="1"]');
    if (header && header.parentElement) {
      header.parentElement.classList.toggle("collapsed");
    }
  });

  document.getElementById("drawer-close").addEventListener("click", closeLeafDrawer);
  document.getElementById("drawer-backdrop").addEventListener("click", closeLeafDrawer);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") closeLeafDrawer();
    if (e.key === "Enter" || e.key === " ") {
      const action = e.target.closest('[role="button"][data-leaf-path], [role="button"][data-toggle]');
      if (action) {
        e.preventDefault();
        action.click();
      }
    }
  });

  // ---- View 5: Frontier Briefings ----
  const briefingState = { date: "", channel: "ALL", perspective: "ALL", query: "", view: "grouped" };
  const feedManagerState = { channel: "github", mode: "exact", feeds: [], tokens: {}, formChannel: "", query: "" };
  const BRIEFING_SECTIONS = [
    { key: "harness", label: "Harness 底座与协议" },
    { key: "eval", label: "评测基准与勘误" },
    { key: "research", label: "前沿研究与 RSI" },
    { key: "community", label: "社区信号与其他" }
  ];
  const BRIEFING_PERSPECTIVES = [
    { key: "design", label: "设计取舍" },
    { key: "boundary", label: "踩坑与边界" }
  ];

  function briefingChannelLabel(channel) {
    if (channel === "github") return "GitHub";
    if (channel === "arxiv") return "arXiv";
    if (channel === "x") return "X";
    if (channel === "blog") return "Blog";
    if (channel === "telegram") return "Telegram";
    return channel;
  }

  function classifyBriefingSection(item) {
    const feed = String(item.feed_id || "") + " " + String(item.feed_name || "");
    const tags = (item.tags || []).map(tag => String(tag).toLowerCase());
    if (/benchmark|swe-bench|eval/i.test(feed) || tags.some(tag => ["评测", "swe-bench"].includes(tag))) return "eval";
    if (item.channel === "arxiv") return "research";
    if (item.channel === "github" || tags.some(tag => ["harness", "rsi", "mcp", "codex"].includes(tag))) return "harness";
    return "community";
  }

  function parseBriefingPerspective(takeaway) {
    const text = String(takeaway || "").trim();
    return BRIEFING_PERSPECTIVES.find(p => text.startsWith("【" + p.label + "】")) || null;
  }

  function formatBriefingSourceName(item) {
    const name = String(item.feed_name || "").replace(/^(?:(?:GitHub|arXiv|X|Blog|Telegram)\s*·\s*)+/i, "").trim();
    return name.toLowerCase() === String(briefingChannelLabel(item.channel)).toLowerCase() ? "" : name;
  }

  function buildBriefingGuidePrompt(item) {
    const url = /^https?:\/\//i.test(String(item.url || "")) && safeSourceHref(item.url) ? item.url : "";
    return "请结合我的 KnowTree 帮我导读这篇前沿内容：" + item.title + (url ? " " + url : "");
  }

  function renderBriefingHealth(statuses) {
    if (!statuses.length) return "";
    const failed = statuses.filter(status => status.ok === false);
    const fetched = statuses.reduce((total, status) => total + status.fetched_count, 0);
    const added = statuses.reduce((total, status) => total + status.new_count, 0);
    const statusHtml = status => '<div class="briefing-status' + (status.ok ? "" : " failed") + '">' +
      esc(status.feed_name) + " · " + (status.ok
        ? "新增 " + esc(status.new_count) + " / 抓取 " + esc(status.fetched_count)
        : esc(status.error)) + "</div>";
    return '<details class="briefing-health"><summary class="briefing-health-summary' +
      (failed.length ? " has-failures" : "") + '">信源状态：' + (statuses.length - failed.length) + "/" + statuses.length +
      " 正常" + (failed.length ? " · " + failed.length + " 路异常" : "") +
      "（新增 " + added + " / 抓取 " + fetched + '） · 展开明细</summary><div class="briefing-health-grid">' +
      statuses.map(statusHtml).join("") + "</div></details>" +
      (failed.length ? '<div class="briefing-failures" role="status">' + failed.map(statusHtml).join("") + "</div>" : "");
  }

  function renderBriefingCard(item, query) {
    const url = String(item.url || "");
    const title = highlightText(item.title, query);
    const titleHtml = /^https?:\/\//i.test(url) && safeSourceHref(url)
      ? '<a class="briefing-title-link" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + title + "</a>"
      : '<span class="briefing-title-link">' + title + "</span>";
    const perspective = parseBriefingPerspective(item.takeaway);
    const channelClass = ["github", "arxiv", "x", "blog", "telegram"].includes(item.channel) ? item.channel : "other";
    const sourceParts = [formatBriefingSourceName(item), item.author].filter(Boolean);
    return '<article class="briefing-card"><div class="briefing-card-head"><div class="briefing-source">' +
      '<span class="briefing-channel-badge ch-' + channelClass + '">' + esc(briefingChannelLabel(item.channel)) + "</span>" +
      (sourceParts.length ? "<span>" + sourceParts.map(text => highlightText(text, query)).join(" · ") + "</span>" : "") +
      "</div>" + (item.published_at ? '<time class="briefing-published">' + esc(item.published_at) + "</time>" : "") +
      "</div><h3>" + titleHtml + '</h3><div class="briefing-summary">' + highlightText(item.summary, query) + "</div>" +
      (item.takeaway ? '<div class="briefing-takeaway' + (perspective ? " perspective-" + perspective.key : "") + '">' +
        highlightText(item.takeaway, query) + "</div>" : "") +
      '<div class="briefing-footer"><div class="briefing-footnotes">' +
      (item.tags && item.tags.length ? '<div class="briefing-tags">' + item.tags.map(tag => '<span class="briefing-tag-pill">' + highlightText(tag, query) + "</span>").join("") + "</div>" : "") +
      (item.related_modules && item.related_modules.length ? '<div class="briefing-related">关联模块：' +
        item.related_modules.map(mod => '<span class="briefing-module-pill">' + highlightText(mod, query) + "</span>").join("") + "</div>" : "") +
      '</div><button class="btn" data-briefing-copy="' + esc(item.id) + '">复制导读提示词</button></div></article>';
  }

  function renderBriefings() {
    const reports = DATA.briefings || [];
    const root = document.getElementById("briefing-root");
    const dates = document.getElementById("briefing-date-chips");
    const channelsEl = document.getElementById("briefing-channel-chips");
    const perspectivesEl = document.getElementById("briefing-perspective-chips");
    const viewsEl = document.getElementById("briefing-view-toggle");
    const health = document.getElementById("briefing-source-status");
    const overview = document.getElementById("briefing-overview");
    if (!reports.length) {
      dates.innerHTML = channelsEl.innerHTML = perspectivesEl.innerHTML = viewsEl.innerHTML = health.innerHTML = overview.innerHTML = "";
      perspectivesEl.hidden = true;
      root.innerHTML = '<div class="empty-state">暂无前沿简报。运行 <code>knowtree briefing fetch --save --export-viz dashboard.html</code> 获取首期简报。</div>';
      return;
    }
    const report = reports.find(item => item.date === briefingState.date) || reports[0];
    briefingState.date = report.date;
    const items = report.items || [];
    dates.innerHTML = reports.map(item => '<button class="btn' + (item.date === report.date ? " active" : "") +
      '" data-briefing-date="' + esc(item.date) + '">' + esc(item.date) + " (" + item.items.length + ")</button>").join("");
    const channels = Array.from(new Set([
      ...items.map(item => item.channel),
      ...(report.sources_status || []).map(item => item.channel)
    ]));
    const perspectiveCounts = Object.fromEntries(BRIEFING_PERSPECTIVES.map(p => [p.key, 0]));
    for (const item of items) {
      const perspective = parseBriefingPerspective(item.takeaway);
      if (perspective) perspectiveCounts[perspective.key]++;
    }
    if (briefingState.channel !== "ALL" && !channels.includes(briefingState.channel)) briefingState.channel = "ALL";
    if (briefingState.perspective !== "ALL" && !perspectiveCounts[briefingState.perspective]) briefingState.perspective = "ALL";
    channelsEl.innerHTML = ["ALL", ...channels].map(channel => '<button class="btn' +
      (briefingState.channel === channel ? " active" : "") + '" data-briefing-channel="' + esc(channel) + '">' +
      esc(channel === "ALL" ? "全部" : briefingChannelLabel(channel)) + " (" +
      (channel === "ALL" ? items.length : items.filter(item => item.channel === channel).length) + ")</button>").join("");
    perspectivesEl.hidden = !Object.values(perspectiveCounts).some(count => count > 0);
    perspectivesEl.innerHTML = perspectivesEl.hidden ? "" : [{key:"ALL", label:"全部视角"}, ...BRIEFING_PERSPECTIVES].map(p =>
      '<button class="btn' + (briefingState.perspective === p.key ? " active" : "") + '" data-briefing-perspective="' + p.key + '">' +
      esc(p.label) + " (" + (p.key === "ALL" ? items.length : perspectiveCounts[p.key]) + ")</button>"
    ).join("");
    viewsEl.innerHTML = [{key:"grouped", label:"按板块分组"}, {key:"flat", label:"平铺列表"}].map(view =>
      '<button class="btn' + (briefingState.view === view.key ? " active" : "") + '" data-briefing-view="' + view.key +
      '" aria-pressed="' + (briefingState.view === view.key) + '">' + view.label + "</button>"
    ).join("");
    health.innerHTML = renderBriefingHealth(report.sources_status || []);
    overview.innerHTML = '<div class="briefing-overview"><div class="briefing-meta">' + esc(report.generated_at) +
      " · " + (report.mode === "curated" ? "AI 精炼" : "原始抓取") + "</div>" +
      (report.overview ? "<div>" + esc(report.overview) + "</div>" : "") + "</div>";
    const query = briefingState.query.trim();
    const filtered = items.filter(item => {
      if (briefingState.channel !== "ALL" && item.channel !== briefingState.channel) return false;
      const perspective = parseBriefingPerspective(item.takeaway);
      if (briefingState.perspective !== "ALL" && (!perspective || perspective.key !== briefingState.perspective)) return false;
      return !query || [item.title, item.summary, item.takeaway, item.author, ...(item.tags || []), ...(item.related_modules || [])]
        .some(text => String(text || "").toLowerCase().includes(query.toLowerCase()));
    });
    if (!filtered.length) {
      root.innerHTML = '<div class="empty-state">当前日期与筛选条件下暂无简报条目。</div>';
    } else if (briefingState.view === "flat") {
      root.innerHTML = '<div class="briefing-list">' + filtered.map(item => renderBriefingCard(item, query)).join("") + "</div>";
    } else {
      root.innerHTML = BRIEFING_SECTIONS.map(section => {
        const members = filtered.filter(item => classifyBriefingSection(item) === section.key);
        return members.length ? '<section class="briefing-section"><div class="briefing-section-head"><h3>' +
          section.label + '</h3><span class="section-count">' + members.length + '</span></div><div class="briefing-list">' +
          members.map(item => renderBriefingCard(item, query)).join("") + "</div></section>" : "";
      }).join("");
    }
  }

  document.getElementById("briefing-date-chips").addEventListener("click", event => {
    const button = event.target.closest("[data-briefing-date]");
    if (!button) return;
    briefingState.date = button.dataset.briefingDate;
    renderBriefings();
  });
  document.getElementById("briefing-channel-chips").addEventListener("click", event => {
    const button = event.target.closest("[data-briefing-channel]");
    if (!button) return;
    briefingState.channel = button.dataset.briefingChannel;
    renderBriefings();
  });
  document.getElementById("briefing-perspective-chips").addEventListener("click", event => {
    const button = event.target.closest("[data-briefing-perspective]");
    if (!button) return;
    briefingState.perspective = button.dataset.briefingPerspective;
    renderBriefings();
  });
  document.getElementById("briefing-view-toggle").addEventListener("click", event => {
    const button = event.target.closest("[data-briefing-view]");
    if (!button || !["grouped", "flat"].includes(button.dataset.briefingView)) return;
    briefingState.view = button.dataset.briefingView;
    renderBriefings();
  });
  document.getElementById("briefing-search").addEventListener("input", event => {
    briefingState.query = event.target.value;
    renderBriefings();
  });
  document.getElementById("briefing-root").addEventListener("click", async event => {
    const button = event.target.closest("[data-briefing-copy]");
    if (!button) return;
    const report = (DATA.briefings || []).find(item => item.date === briefingState.date);
    const item = report && report.items.find(entry => entry.id === button.dataset.briefingCopy);
    if (!item) return;
    const prompt = buildBriefingGuidePrompt(item);
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(prompt);
      } else {
        const area = document.createElement("textarea");
        area.value = prompt;
        document.body.appendChild(area);
        try {
          area.select();
          if (!document.execCommand("copy")) throw new Error("clipboard unavailable");
        } finally {
          area.remove();
        }
      }
      button.textContent = "已复制";
      if (button.classList && typeof button.classList.add === "function") button.classList.add("is-copied");
    } catch (_) {
      button.textContent = "复制失败，请手动复制标题链接";
    }
    setTimeout(() => { button.textContent = "复制导读提示词"; if (button.classList && typeof button.classList.remove === "function") button.classList.remove("is-copied"); }, 1800);
  });

  async function serverRequest(path, options) {
    const server = window.__KNOWTREE_SERVER__;
    if (!server) throw new Error("本地服务不可用");
    const config = Object.assign({method:"GET", headers:{}}, options || {});
    config.headers = Object.assign({}, config.headers, {"X-KnowTree-Token": server.token});
    if (config.body && typeof config.body !== "string") {
      config.headers["Content-Type"] = "application/json";
      config.body = JSON.stringify(config.body);
    }
    const response = await fetch(server.apiBase + path, config);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || ("HTTP " + response.status));
    return data;
  }

  function closeFeedManager() {
    document.getElementById("feed-manager-backdrop").classList.remove("open");
    const drawer = document.getElementById("feed-manager-drawer");
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
  }

  function renderFeedManager() {
    const channels = ["github", "arxiv", "x", "blog", "telegram"];
    const titles = {github:"GitHub", arxiv:"arXiv", x:"X", blog:"Blog", telegram:"Telegram"};
    const enabledTotal = feedManagerState.feeds.filter(feed => feed.enabled).length;
    const summary = document.getElementById("feed-manager-summary");
    if (summary) summary.textContent = "已启用 " + enabledTotal + " / 共 " + feedManagerState.feeds.length + " 路订阅";
    document.getElementById("feed-manager-channel-tabs").innerHTML = channels.map(channel => {
      const entries = feedManagerState.feeds.filter(feed => feed.channel === channel);
      const enabled = entries.filter(feed => feed.enabled).length;
      return '<button class="btn channel-tab' + (feedManagerState.channel === channel ? " active" : "") + '" data-feed-channel="' + channel + '">' +
        '<span class="channel-dot ch-' + channel + '"></span>' + titles[channel] + " (" + enabled + "/" + entries.length + ")</button>";
    }).join("");
    document.getElementById("feed-manager-exact").hidden = feedManagerState.mode !== "exact";
    document.getElementById("feed-manager-discover").hidden = feedManagerState.mode !== "discover";
    document.getElementById("feed-manager-open").textContent = "管理订阅源 (" + feedManagerState.feeds.length + ")";
    document.querySelectorAll("[data-feed-mode]").forEach(button => button.classList.toggle("active", button.dataset.feedMode === feedManagerState.mode));
    const hints = [];
    if (feedManagerState.channel === "github" && !feedManagerState.tokens.has_github_token) hints.push("RSSHub/.env 尚无 GITHUB_ACCESS_TOKEN，匿名 API 请求限额较低。");
    if (feedManagerState.channel === "x" && !feedManagerState.tokens.has_twitter_token) hints.push("RSSHub/.env 尚无 TWITTER_AUTH_TOKEN，部分 X 源可能不可用。");
    document.getElementById("feed-manager-token-hint").innerHTML = hints.map(text => '<div class="token-callout"><span aria-hidden="true">⚠</span> ' + esc(text) + "</div>").join("");
    const query = feedManagerState.query.toLowerCase();
    const rows = feedManagerState.feeds.filter(feed => feed.channel === feedManagerState.channel &&
      (!query || (feed.name + " " + feed.url).toLowerCase().includes(query)));
    document.getElementById("feed-manager-list").innerHTML = rows.map(feed =>
      '<div class="feed-row' + (feed.enabled ? "" : " is-disabled") + '"><div class="feed-row-main"><div class="feed-row-title"><input type="checkbox" class="feed-switch" role="switch" aria-label="启用 ' + esc(feed.name) + '" data-feed-enabled="' + esc(feed.id) + '"' + (feed.enabled ? " checked" : "") + '> ' +
      '<strong>' + esc(feed.name) + '</strong><span class="feed-limit-pill">limit ' + esc(feed.limit) + '</span></div><span class="feed-row-url" title="' + esc(feed.url) + '">' + esc(feed.url) +
      '</span><div class="feed-probe-status" data-feed-probe="' + esc(feed.id) + '"></div></div><div class="feed-actions"><button class="btn btn-sm" data-feed-probe-button="' + esc(feed.id) + '">测通</button>' +
      '<button class="btn btn-sm btn-danger-ghost" data-feed-delete="' + esc(feed.id) + '">删除</button></div></div>'
    ).join("") || '<div class="drawer-empty">' + (query ? "没有匹配的订阅源。" : "当前类别暂无订阅源。") + "</div>";
    if (feedManagerState.formChannel !== feedManagerState.channel) renderExactForm();
  }

  function renderExactForm() {
    const defaultLimit = feedManagerState.channel === "telegram" ? 20 : 10;
    const field = (name, label, control, full) => '<label' + (full ? ' class="field-full"' : "") + '>' + label + control + '</label>';
    const input = (name, attrs) => '<input name="' + name + '" ' + attrs + '>';
    const common = field("limit", "每次最多条数", input("limit", 'type="number" min="1" max="100" value="' + defaultLimit + '"'));
    const fields = {
      github: field("repo", "仓库 owner/repo", input("repo", 'placeholder="openai/codex"'), true) +
        field("kind", "类型", '<select name="kind"><option>releases</option><option>issues</option><option>pulls</option><option>discussions</option></select>') +
        field("state", "状态", input("state", 'placeholder="open / closed / answered"')) +
        field("labels", "标签或讨论分类", input("labels", 'placeholder="bug,help wanted"')) + common,
      arxiv: field("name", "显示名称", input("name", 'placeholder="Agent 运行时"')) + common +
        field("keywords", "关键词（OR）", input("keywords", 'placeholder="agent harness,tool sandbox"'), true) +
        field("must_match", "必含词（AND）", input("must_match", '')) +
        field("categories", "分类", input("categories", 'placeholder="cs.AI,cs.CL"')),
      x: field("target", "@handle / X List URL", input("target", 'placeholder="@handle 或 https://x.com/i/lists/123"'), true) + common,
      blog: field("url_or_route", "RSS URL / RSSHub 路由 / 博客首页", input("url_or_route", 'placeholder="https://example.org/blog"'), true) +
        field("name", "显示名称", input("name", '')) + common,
      telegram: field("target", "@username / t.me 链接", input("target", 'placeholder="@channelname"'), true) +
        field("name", "显示名称", input("name", '')) + common
    };
    document.getElementById("feed-manager-exact").innerHTML = '<form class="feed-form" id="feed-exact-form">' + fields[feedManagerState.channel] +
      '<div class="feed-actions field-full"><button type="button" class="btn btn-sm" id="feed-preview">测通预览</button><button type="button" class="btn btn-sm btn-primary" id="feed-add" disabled>确认添加</button></div><div class="field-full" id="feed-preview-result"></div></form>';
    const preview = document.getElementById("feed-preview");
    const add = document.getElementById("feed-add");
    if (preview) preview.addEventListener("click", previewExactFeed);
    if (add) add.addEventListener("click", addExactFeed);
    feedManagerState.formChannel = feedManagerState.channel;
    window.__KNOWTREE_PREVIEWED_FEED__ = null;
  }

  function readExactSpec() {
    const form = document.getElementById("feed-exact-form");
    const value = name => form.elements[name] ? form.elements[name].value.trim() : "";
    const spec = {limit: Number(value("limit")) || 10};
    for (const key of ["repo", "kind", "state", "target", "url_or_route", "name", "categories"]) if (value(key)) spec[key] = value(key);
    if (value("labels")) spec.labels = value("labels").split(",").map(item => item.trim()).filter(Boolean);
    if (value("keywords")) spec.keywords = value("keywords").split(",").map(item => item.trim()).filter(Boolean);
    if (value("must_match")) spec.must_match = value("must_match").split(",").map(item => item.trim()).filter(Boolean);
    if (value("categories")) spec.categories = value("categories").split(",").map(item => item.trim()).filter(Boolean);
    if (spec.kind === "discussions" && value("labels")) { spec.category = value("labels"); delete spec.labels; }
    return spec;
  }

  function renderProbeCard(probe, alreadySubscribed) {
    const ok = !!probe.ok;
    const samples = (probe.sample_titles || []).slice(0, 3);
    return '<div class="probe-card ' + (ok ? 'is-ok' : 'is-fail') + '"><div class="probe-card-head"><span class="probe-state">' +
      (ok ? '可用' : '不可用') + '</span>' + (ok ? '<span>' + esc(probe.item_count || 0) + ' 条</span>' : '<span>' + esc(probe.error || '测通失败') + '</span>') +
      (alreadySubscribed ? '<span class="probe-already">已订阅</span>' : '') + '</div>' +
      (probe.resolved_url ? '<a class="probe-url source-link" href="' + (safeSourceHref(probe.resolved_url) ? esc(probe.resolved_url) : '#') +
        '" target="_blank" rel="noopener noreferrer">' + esc(probe.resolved_url) + '</a>' : '') +
      (probe.needs_token ? '<div class="probe-token">需要配置 ' + esc(probe.needs_token) + '</div>' : '') +
      (samples.length ? '<ul class="probe-samples">' + samples.map(title => '<li>' + esc(title) + '</li>').join('') + '</ul>' : '') + '</div>';
  }

  async function previewExactFeed() {
    const resultEl = document.getElementById("feed-preview-result");
    const add = document.getElementById("feed-add");
    if (!resultEl || !add) return;
    add.disabled = true;
    try {
      const data = await serverRequest("/api/feeds/preview", {method:"POST", body:{channel:feedManagerState.channel, spec:readExactSpec()}});
      window.__KNOWTREE_PREVIEWED_FEED__ = data.feed;
      add.disabled = !data.probe.ok || data.already_subscribed;
      resultEl.innerHTML = renderProbeCard(data.probe, data.already_subscribed);
    } catch (error) { resultEl.innerHTML = '<div class="probe-card is-fail"><div class="probe-card-head"><span class="probe-state">不可用</span><span>' + esc(error.message) + '</span></div></div>'; }
  }

  async function addExactFeed() {
    const feed = window.__KNOWTREE_PREVIEWED_FEED__;
    if (!feed) return;
    try { await serverRequest("/api/feeds", {method:"POST", body:{feeds:[feed]}}); await loadFeedManager(); }
    catch (error) { document.getElementById("feed-preview-result").innerHTML = '<div class="drawer-callout">' + esc(error.message) + "</div>"; }
  }

  async function loadFeedManager() {
    try {
      const data = await serverRequest("/api/feeds");
      feedManagerState.feeds = data.feeds;
      feedManagerState.tokens = data.tokens;
      renderFeedManager();
    } catch (error) { document.getElementById("feed-manager-list").innerHTML = '<div class="drawer-callout">' + esc(error.message) + "</div>"; }
  }

  function renderRefreshJobBanner(job, isError) {
    const banner = document.getElementById("briefing-job-banner");
    if (!job || !job.meta) {
      banner.textContent = (job && (job.progress || job.status)) || "";
      banner.hidden = false;
      return;
    }
    const meta = job.meta || {};
    const failed = !!isError || job.status === "failed";
    const close = failed || meta.stage === "done"
      ? '<button type="button" class="briefing-job-close" data-job-banner-close aria-label="关闭">&times;</button>' : "";
    let title = "正在准备前沿简报…";
    if (meta.stage === "rsshub") title = "正在唤醒本地 RSSHub…";
    else if (meta.stage === "fetch") title = "正在抓取订阅源 " + esc(meta.completed || 0) + " / " + esc(meta.total || 0);
    else if (meta.stage === "curate") title = "Codex 精炼中（共 " + esc(meta.new_count || 0) + " 条未读候选）";
    else if (meta.stage === "done") title = meta.retained_existing ? "本期无新增未读" : "已完成";
    if (failed) title = "前沿简报任务失败";
    const stats = "正常 " + esc(meta.ok_count || 0) + " · 异常 " + esc(meta.fail_count || 0) +
      " · 新增 " + esc(meta.new_count || 0) + " 条 · " + esc(meta.elapsed_sec || 0) + "s";
    let width = 0, barClass = "";
    if (meta.stage === "fetch") width = meta.total > 0 ? Math.min(100, Math.round((meta.completed || 0) * 100 / meta.total)) : 0;
    else if (meta.stage === "done") { width = 100; barClass = " is-done"; }
    else { width = 100; barClass = " is-waiting"; }
    if (failed) { width = 100; barClass = " is-error"; }
    let sub = "";
    if (failed) sub = esc((job && job.error) || "任务失败");
    else if (meta.stage === "fetch") {
      const current = Array.isArray(meta.in_flight) ? meta.in_flight.slice(0, 3).map(esc).join("、") : "";
      sub = (current ? "当前：" + current : "正在等待信源响应") + (meta.last_done ? " · 最近：" + esc(meta.last_done) : "");
    } else if (meta.stage === "curate") {
      sub = "单次整批精炼（暂无法拆分逐条计数） · " + esc(meta.detail || "正在分析候选并生成精炼摘要…");
    } else if (meta.stage === "done") {
      const doneAction = meta.mode === "raw" ? "原始保存 " : "精炼入选 ";
      sub = meta.retained_existing
        ? "本期无新增未读，已保留当日既有简报（共 " + esc(meta.curated_count || 0) + " 条）"
        : esc(meta.ok_count || 0) + "/" + esc(meta.total || 0) + " 路正常 · 新增 " + esc(meta.new_count || 0) +
          " 条候选 → " + doneAction + esc(meta.curated_count || 0) + " 条（耗时 " + esc(meta.elapsed_sec || 0) + "s）";
    } else sub = esc(job.progress || job.status || "");
    const barStyle = barClass === " is-waiting" ? "" : ' style="width:' + width + '%"';
    if (typeof banner.querySelector === "function") {
      const titleEl = banner.querySelector(".briefing-job-title");
      const statsEl = banner.querySelector(".briefing-job-stats");
      const fillEl = banner.querySelector(".briefing-job-bar-fill");
      const subEl = banner.querySelector(".briefing-job-sub");
      if (titleEl && statsEl && fillEl && subEl) {
        titleEl.innerHTML = title;
        statsEl.innerHTML = stats + close;
        const nextClass = "briefing-job-bar-fill" + barClass;
        if (fillEl.className !== nextClass) fillEl.className = nextClass;
        fillEl.style.width = barClass === " is-waiting" ? "" : width + "%";
        subEl.innerHTML = sub;
        banner.hidden = false;
        return;
      }
    }
    banner.innerHTML = '<div class="briefing-job-head"><div class="briefing-job-title">' + title + '</div><div class="briefing-job-stats">' + stats + close +
      '</div></div><div class="briefing-job-bar"><div class="briefing-job-bar-fill' + barClass + '"' + barStyle + '></div></div>' +
      '<div class="briefing-job-sub">' + sub + '</div>';
    banner.hidden = false;
  }

  async function pollBriefingJob(jobId, discover) {
    const banner = document.getElementById(discover ? "feed-discovery-results" : "briefing-job-banner");
    if (!discover) banner.hidden = false;
    for (;;) {
      const data = await serverRequest("/api/jobs/" + encodeURIComponent(jobId));
      const job = data.job;
      if (discover) banner.innerHTML = '<div class="drawer-callout">' + esc(job.progress || job.status) + "</div>";
      else renderRefreshJobBanner(job, job.status === "failed");
      if (job.status === "succeeded") {
        if (!discover) {
          const dashboard = await serverRequest("/api/dashboard");
          DATA = dashboard;
          renderBriefings();
        }
        return job.result;
      }
      if (job.status === "failed") throw new Error(job.error || "任务失败");
      await new Promise(resolve => setTimeout(resolve, 400));
    }
  }

  async function startDiscovery() {
    const input = document.getElementById("feed-discovery-query");
    const channels = Array.from(document.querySelectorAll("[data-discovery-channel]:checked")).map(item => item.value);
    const status = document.getElementById("feed-discovery-results");
    try {
      status.innerHTML = '<div class="drawer-callout">正在创建联网发现任务…</div>';
      const task = await serverRequest("/api/feeds/discover", {method:"POST", body:{query:input.value.trim(), channels}});
      const result = await pollBriefingJob(task.job_id, true);
      const labels = {github:"GitHub", arxiv:"arXiv", x:"X", blog:"Blog", telegram:"Telegram"};
      const cardsFor = channel => result.candidates.map((candidate, index) => ({candidate, index}))
        .filter(row => row.candidate.feed.channel === channel).map(({candidate, index}) => {
          const feed = candidate.feed, probe = candidate.probe;
          const checked = probe.ok && !candidate.already_subscribed ? " checked" : "";
          return '<div class="feed-manager-candidate"><div class="candidate-top"><input type="checkbox" data-discovery-index="' + index + '"' + checked + '>' +
            '<span class="briefing-channel-badge ch-' + esc(feed.channel) + '">' + esc(briefingChannelLabel(feed.channel)) + '</span>' +
            '<span class="candidate-status ' + (probe.ok ? 'is-ok' : 'is-fail') + '">' + (probe.ok ? '可用' : '不可用') + '</span>' +
            (probe.needs_token ? '<span class="candidate-status is-token">需 Token</span>' : '') +
            (candidate.already_subscribed ? '<span class="candidate-status is-token">已订阅</span>' : '') + '</div>' +
            '<div class="feed-discovery-grid"><label>显示名称<input data-discovery-name="' + index + '" value="' + esc(feed.name) + '"></label>' +
            '<label>条数<input type="number" min="1" max="100" data-discovery-limit="' + index + '" value="' + esc(feed.limit) + '"></label>' +
            '<label class="field-full">订阅 URL<input data-discovery-url="' + index + '" value="' + esc(feed.url) + '"></label></div>' +
            '<div class="candidate-foot"><small>' + esc(candidate.reason) + '</small>' +
            (probe.sample_titles || []).slice(0, 3).map(title => '<small>· ' + esc(title) + '</small>').join('') + '</div></div>';
        }).join("");
      status.innerHTML = '<div class="drawer-callout">' + esc(result.summary) + "</div>" +
        ["github", "arxiv", "x", "blog", "telegram"].map(channel => {
          const cards = cardsFor(channel);
          return cards ? '<section class="feed-discovery-group"><h3>' + labels[channel] + '</h3>' + cards + "</section>" : "";
        }).join("") + '<div class="feed-discovery-footer"><button class="btn btn-primary" id="feed-discovery-add">加入选中源</button></div>';
      window.__KNOWTREE_DISCOVERY_CANDIDATES__ = result.candidates;
      document.getElementById("feed-discovery-add").addEventListener("click", async () => {
        const selected = Array.from(document.querySelectorAll("[data-discovery-index]:checked")).map(box => {
          const index = Number(box.dataset.discoveryIndex);
          const original = result.candidates[index].feed;
          const name = document.querySelector('[data-discovery-name="' + index + '"]').value.trim();
          const url = document.querySelector('[data-discovery-url="' + index + '"]').value.trim();
          const limit = Number(document.querySelector('[data-discovery-limit="' + index + '"]').value);
          if (!name || !/^https?:\/\//i.test(url) || !safeSourceHref(url) || !Number.isInteger(limit) || limit < 1 || limit > 100) return null;
          return Object.assign({}, original, {name, url, limit});
        }).filter(Boolean);
        if (selected.length) { await serverRequest("/api/feeds", {method:"POST", body:{feeds:selected}}); await loadFeedManager(); }
      });
    } catch (error) { status.innerHTML = '<div class="drawer-callout">' + esc(error.message) + "</div>"; }
  }

  function setupFeedManager() {
    const server = window.__KNOWTREE_SERVER__;
    const actions = document.getElementById("briefing-server-actions");
    if (!server) { actions.hidden = true; return; }
    actions.hidden = false;
    document.getElementById("feed-manager-open").addEventListener("click", async () => {
      document.getElementById("feed-manager-backdrop").classList.add("open");
      document.getElementById("feed-manager-drawer").classList.add("open");
      document.getElementById("feed-manager-drawer").setAttribute("aria-hidden", "false");
      await loadFeedManager();
    });
    document.getElementById("feed-manager-close").addEventListener("click", closeFeedManager);
    document.getElementById("feed-manager-backdrop").addEventListener("click", closeFeedManager);
    document.getElementById("feed-manager-channel-tabs").addEventListener("click", event => {
      const button = event.target && typeof event.target.closest === "function" ? event.target.closest("[data-feed-channel]") : null;
      if (!button) return;
      feedManagerState.channel = button.dataset.feedChannel;
      feedManagerState.query = "";
      const search = document.getElementById("feed-manager-search"); if (search) search.value = "";
      renderFeedManager();
    });
    document.getElementById("feed-manager-search").addEventListener("input", event => {
      feedManagerState.query = event.target.value || "";
      renderFeedManager();
    });
    const discoveryPanel = document.getElementById("feed-manager-discover");
    discoveryPanel.innerHTML = '<div class="feed-form"><label class="field-full">自然语言主题<input id="feed-discovery-query" placeholder="GPU 算子优化与 Triton"></label><div class="channel-check-group field-full">' +
      ["github", "arxiv", "x", "blog", "telegram"].map(channel => '<label class="channel-check-pill"><input type="checkbox" data-discovery-channel value="' + channel + '" checked> ' + esc(briefingChannelLabel(channel)) + "</label>").join("") +
      '</div><button class="btn btn-primary field-full" id="feed-discovery-start">Codex 联网发现并实测</button><div class="field-full" id="feed-discovery-results"></div></div>';
    document.getElementById("feed-discovery-start").addEventListener("click", startDiscovery);
    document.querySelectorAll("[data-feed-mode]").forEach(button => button.addEventListener("click", () => {
      feedManagerState.mode = button.dataset.feedMode;
      renderFeedManager();
    }));
    for (const eventName of ["input", "change"]) {
      document.getElementById("feed-manager-exact").addEventListener(eventName, event => {
        if (!event.target.closest("#feed-exact-form")) return;
        window.__KNOWTREE_PREVIEWED_FEED__ = null;
        const addButton = document.getElementById("feed-add");
        if (addButton) addButton.disabled = true;
      });
    }
    document.getElementById("feed-manager-list").addEventListener("change", async event => {
      const box = event.target.closest("[data-feed-enabled]"); if (!box) return;
      try { await serverRequest("/api/feeds/" + encodeURIComponent(box.dataset.feedEnabled), {method:"PATCH", body:{enabled:box.checked}}); await loadFeedManager(); }
      catch (error) { box.checked = !box.checked; alert(error.message); }
    });
    document.getElementById("feed-manager-list").addEventListener("click", async event => {
      const target = event.target;
      const remove = target && typeof target.closest === "function" ? target.closest("[data-feed-delete]") : null;
      const probe = target && typeof target.closest === "function" ? target.closest("[data-feed-probe-button]") : null;
      if (remove && confirm("确定删除这个订阅源？")) {
        try {
          await serverRequest("/api/feeds/" + encodeURIComponent(remove.dataset.feedDelete), {method:"DELETE"});
          await loadFeedManager();
        } catch (error) { alert("删除失败：" + error.message); }
      }
      if (probe) {
        const feed = feedManagerState.feeds.find(item => item.id === probe.dataset.feedProbeButton);
        if (!feed) return;
        const outputs = Array.from(document.querySelectorAll("[data-feed-probe]"));
        const output = outputs.find(element => element.dataset.feedProbe === feed.id);
        if (!output) return;
        output.className = "feed-probe-status is-loading";
        output.innerHTML = "正在测通…";
        try {
          const result = await serverRequest("/api/feeds/preview", {method:"POST", body:{feed_id:feed.id}});
          const ok = !!result.probe.ok;
          output.className = "feed-probe-status " + (ok ? "is-ok" : "is-fail");
          output.innerHTML = renderProbeCard(result.probe, result.already_subscribed);
        } catch (error) {
          output.className = "feed-probe-status is-fail";
          output.innerHTML = '<div class="probe-card is-fail"><div class="probe-card-head"><span class="probe-state">不可用</span><span>' + esc(error.message) + '</span></div></div>';
        }
      }
    });
    document.getElementById("briefing-refresh").addEventListener("click", async event => {
      const button = event.currentTarget; button.disabled = true;
      try { const task = await serverRequest("/api/briefings/refresh", {method:"POST", body:{}}); await pollBriefingJob(task.job_id, false); }
      catch (error) { renderRefreshJobBanner({status:"failed", error:error.message, meta:{}}, true); }
      finally { button.disabled = false; }
    });
    document.addEventListener("keydown", event => { if (event.key === "Escape") closeFeedManager(); });
    document.getElementById("briefing-job-banner").addEventListener("click", event => {
      if (event.target.closest("[data-job-banner-close]")) {
        const banner = document.getElementById("briefing-job-banner");
        banner.hidden = true;
        banner.innerHTML = "";
      }
    });
  }

  // Initial render
  renderOverview();
  renderTierChips();
  renderTree();
  renderTrendChart();
  renderTimeline();
  renderReviewQueue();
  renderBriefings();
  setupFeedManager();
})();
