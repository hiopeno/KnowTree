  let DATA = JSON.parse(document.getElementById("knowtree-data").textContent);
  const SERVER = window.__KNOWTREE_SERVER__ || null;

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

  const FALLBACK_LEAF_NAME = "基础概念";
  function resolveLeafPath(path) {
    if (!path) return null;
    if (leafIndex.has(path)) return path;
    const promoted = path + "/" + FALLBACK_LEAF_NAME;
    return leafIndex.has(promoted) ? promoted : null;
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
