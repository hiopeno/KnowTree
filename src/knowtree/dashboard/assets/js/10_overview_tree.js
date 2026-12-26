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
