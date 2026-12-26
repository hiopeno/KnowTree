  // ---- View 5: Frontier Briefings ----
  const briefingState = { date: "", channel: "ALL", perspective: "ALL", query: "", view: "grouped" };
  const feedManagerState = { channel: "github", mode: "exact", feeds: [], tokens: {}, health: {}, formChannel: "", query: "" };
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

  function computeBriefingFeedHealth(reports) {
    const health = {};
    const closed = new Set();
    for (const report of reports || []) {
      for (const status of report.sources_status || []) {
        if (!status.feed_id) continue;
        const entry = health[status.feed_id] || (health[status.feed_id] = {consecutive_failures:0});
        if (status.ok === true) closed.add(status.feed_id);
        else if (!closed.has(status.feed_id)) entry.consecutive_failures++;
      }
    }
    return health;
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
    const streaks = computeBriefingFeedHealth(DATA.briefings || []);
    const consecutive = Array.from(new Set(failed.filter(status =>
      (streaks[status.feed_id] || {}).consecutive_failures >= 3).map(status => status.feed_id))).length;
    const streakHint = consecutive ? '（含 ' + consecutive + ' 路连续异常源，可在「管理订阅源」中暂停）' : "";
    return '<details class="briefing-health"><summary class="briefing-health-summary' +
      (failed.length ? " has-failures" : "") + '">信源状态：' + (statuses.length - failed.length) + "/" + statuses.length +
      " 正常" + (failed.length ? " · " + failed.length + " 路异常" : "") +
      "（新增 " + added + " / 抓取 " + fetched + "）" + streakHint + ' · 展开明细</summary><div class="briefing-health-grid">' +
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

