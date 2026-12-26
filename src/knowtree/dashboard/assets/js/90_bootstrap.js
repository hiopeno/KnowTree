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

  function setupFeedManager() {
    const server = SERVER;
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
      const pause = target && typeof target.closest === "function" ? target.closest("[data-feed-pause]") : null;
      if (pause) {
        try {
          await serverRequest("/api/feeds/" + encodeURIComponent(pause.dataset.feedPause), {method:"PATCH", body:{enabled:false}});
          await loadFeedManager();
        } catch (error) { alert("暂停失败：" + error.message); }
      }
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
