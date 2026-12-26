  async function serverRequest(path, options) {
    const server = SERVER;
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
      const hasFailures = entries.some(feed => feed.enabled &&
        ((feedManagerState.health[feed.id] || {}).consecutive_failures || 0) >= 3);
      return '<button class="btn channel-tab' + (feedManagerState.channel === channel ? " active" : "") + '" data-feed-channel="' + channel + '">' +
        '<span class="channel-dot ch-' + channel + '"></span>' + titles[channel] +
        (hasFailures ? '<span class="feed-health-dot" title="存在连续失败信源"></span>' : "") +
        " (" + enabled + "/" + entries.length + ")</button>";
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
    document.getElementById("feed-manager-list").innerHTML = rows.map(feed => {
      const health = feedManagerState.health[feed.id] || {};
      const streak = feed.enabled && (health.consecutive_failures || 0) >= 3 ? health.consecutive_failures : 0;
      return '<div class="feed-row' + (feed.enabled ? "" : " is-disabled") + '"><div class="feed-row-main"><div class="feed-row-title"><input type="checkbox" class="feed-switch" role="switch" aria-label="启用 ' + esc(feed.name) + '" data-feed-enabled="' + esc(feed.id) + '"' + (feed.enabled ? " checked" : "") + '> ' +
        '<strong>' + esc(feed.name) + '</strong><span class="feed-limit-pill">limit ' + esc(feed.limit) + '</span>' +
        (streak ? '<span class="feed-health-warning" title="' + esc(health.last_error || "") + '">连续失败 ' + esc(streak) + ' 次</span>' : "") +
        '</div><span class="feed-row-url" title="' + esc(feed.url) + '">' + esc(feed.url) +
        '</span><div class="feed-probe-status" data-feed-probe="' + esc(feed.id) + '"></div></div><div class="feed-actions">' +
        (streak ? '<button class="btn btn-sm" data-feed-pause="' + esc(feed.id) + '">暂停</button>' : "") +
        '<button class="btn btn-sm" data-feed-probe-button="' + esc(feed.id) + '">测通</button>' +
        '<button class="btn btn-sm btn-danger-ghost" data-feed-delete="' + esc(feed.id) + '">删除</button></div></div>';
    }).join("") || '<div class="drawer-empty">' + (query ? "没有匹配的订阅源。" : "当前类别暂无订阅源。") + "</div>";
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
      feedManagerState.health = data.health || {};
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

