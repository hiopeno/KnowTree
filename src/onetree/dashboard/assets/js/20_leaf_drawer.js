  function openLeafDrawer(path) {
    const resolvedPath = resolveLeafPath(path);
    const leaf = resolvedPath ? leafIndex.get(resolvedPath) : null;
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

