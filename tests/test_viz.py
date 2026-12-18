"""Unit and integration tests for `knowtree.viz` and `knowtree export-viz`.

Covers static HTML dashboard generation:
- Empty store export (zero crashes, valid HTML/JSON)
- Rich mixed dataset (`线性代数` full + `CS336` ebbinghaus, preset unmeasured vs measured
  leaves, leaf history trajectories, review queue, XSS/script-breakout safety)
- Large dataset stress test (15 courses, 100 measured leaves, 200+ changelog entries)
- Pure-integer invariant (zero floats in embedded data & CLI JSON)
- Offline zero-external-dependency guarantee & inline JavaScript syntax check
"""

from __future__ import annotations

from datetime import date, timedelta
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
from typing import Any, Sequence

from knowtree.cli import main
from knowtree.briefings import save_curated_briefing
from knowtree.queries import build_summary_payload
from knowtree.models import (
    CourseOrigin,
    Signal,
    UserProfile,
)
from knowtree.storage import KnowTreeStore
from knowtree.templates import (
    OTHER_KNOWLEDGE_TEMPLATES,
    build_course_from_template,
    build_custom_course,
    find_template,
)
from knowtree.viz import _HTML_TEMPLATE, export_dashboard

JSC_PATH = Path(
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"
)


def _run_cli(argv: Sequence[str]) -> tuple[int, str, str]:
    out: list[str] = []
    err: list[str] = []
    code = main(list(argv), output_fn=out.append, error_fn=err.append)
    return code, "\n".join(out), "\n".join(err)


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    assert not isinstance(obj, float), f"Unexpected float at {path}: {obj!r}"
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_no_floats(item, f"{path}[{idx}]")


class _ScriptExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_script = False
        self._cur_attrs: dict[str, str | None] = {}
        self._buf: list[str] = []
        self.data_json: str | None = None
        self.inline_js_blocks: list[str] = []
        self.external_refs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "script":
            if attr_map.get("src"):
                self.external_refs.append(str(attr_map["src"]))
            self._in_script = True
            self._cur_attrs = attr_map
            self._buf = []
        elif tag == "link" and attr_map.get("href"):
            self.external_refs.append(str(attr_map["href"]))

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_script:
            content = "".join(self._buf)
            if self._cur_attrs.get("id") == "knowtree-data":
                self.data_json = content
            elif self._cur_attrs.get("type") in (None, "", "text/javascript"):
                self.inline_js_blocks.append(content)
            self._in_script = False
            self._cur_attrs = {}
            self._buf = []


def _extract_and_validate_html(html: str) -> tuple[dict[str, Any], list[str]]:
    assert html.startswith("<!DOCTYPE html>")
    assert "</html>" in html

    parser = _ScriptExtractor()
    parser.feed(html)
    parser.close()

    assert parser.external_refs == [], f"Unexpected external refs: {parser.external_refs}"
    assert parser.data_json is not None, "Missing embedded #knowtree-data JSON script"
    assert len(parser.inline_js_blocks) == 1, "Expected 1 inline dashboard JS block"

    embedded = json.loads(parser.data_json)
    _assert_no_floats(embedded)

    if JSC_PATH.exists():
        js_code = parser.inline_js_blocks[0]
        check_src = f"new Function({json.dumps(js_code)});"
        proc = subprocess.run(
            [str(JSC_PATH), "-e", check_src],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Inline JS syntax error:\n{proc.stderr}"

    return embedded, parser.inline_js_blocks


def _js_section(source: str, start: str, end: str) -> str:
    start_at = source.index(start)
    end_at = source.index(end, start_at)
    return source[start_at:end_at]


# ---------------------------------------------------------------------------
# 1. Empty Store Dashboard Export
# ---------------------------------------------------------------------------


class TestEmptyDashboard:
    def test_empty_store_exports_clean_offline_html(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "empty_kt"
        out_html = tmp_path / "empty_dashboard.html"

        code, out, err = _run_cli(
            [
                "export-viz",
                "--data-dir",
                str(data_dir),
                "--output",
                str(out_html),
                "--date",
                "2026-12-12",
                "--json",
            ]
        )
        assert code == 0, err
        cli_payload = json.loads(out)
        _assert_no_floats(cli_payload)
        assert cli_payload["ok"] is True
        assert out_html.exists()

        html = out_html.read_text(encoding="utf-8")
        embedded, _ = _extract_and_validate_html(html)
        assert embedded["stats"]["discipline_count"] == 0
        assert embedded["stats"]["course_count"] == 0
        assert embedded["stats"]["total_leaf_count"] == 0
        assert embedded["stats"]["measured_leaf_count"] == 0
        assert embedded["stats"]["average_mastery"] == 0
        assert embedded["stats"]["today_changes"] == 0

    def test_empty_other_knowledge_render_tree_executes_in_jsc(self, tmp_path: Path) -> None:
        if not JSC_PATH.is_file():
            import pytest
            pytest.skip("JavaScriptCore jsc is unavailable")
        store = KnowTreeStore(tmp_path / "data")
        store.initialize_cold_start(
            user=UserProfile(education="研究生", major="计算机"),
            courses=[build_course_from_template(tpl, 0) for tpl in OTHER_KNOWLEDGE_TEMPLATES],
            today="2026-12-14",
        )
        html_path, _ = export_dashboard(store, tmp_path / "dashboard.html", today="2026-12-14")
        html = html_path.read_text(encoding="utf-8")
        embedded, inline_blocks = _extract_and_validate_html(html)
        inline_js = inline_blocks[0]
        start = inline_js.index("  function renderTree() {")
        end = inline_js.index("  function renderTierChips()", start)
        render_tree = inline_js[start:end]
        script = tmp_path / "render_empty_course.js"
        script.write_text(
            "const DATA = " + json.dumps(embedded, ensure_ascii=False) + ";\n" + """
            const treeState = {query:"",tier:"ALL",onlyMeasured:false,forceExpand:null};
            const root = {innerHTML:""};
            const document = {getElementById: id => id === "tree-root" ? root : {innerHTML:""}};
            const highlightText = value => String(value);
            const esc = value => String(value);
            const scoreBar = () => "";
            const tierPill = () => "";
            """ + render_tree + "\nrenderTree();\nprint(root.innerHTML);\n",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_PATH), str(script)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "暂无归入的零散知识点" in proc.stdout

        script.write_text(
            "const DATA = " + json.dumps(embedded, ensure_ascii=False) + ";\n" + """
            const treeState = {query:"",tier:"ALL",onlyMeasured:false,forceExpand:null};
            const root = {innerHTML:""};
            const document = {getElementById: id => id === "tree-root" ? root : {innerHTML:""}};
            const highlightText = value => String(value);
            const esc = value => String(value);
            const scoreBar = () => "";
            const tierPill = () => "";
            """ + render_tree + "\nrenderTree();\n" +
            "treeState.query = 'no matching course';\nrenderTree();\nprint(root.innerHTML);\n",
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_PATH), str(script)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        assert "empty-state" in proc.stdout
        assert "disc-card" not in proc.stdout

    def test_learning_drawer_tree_search_and_timeline_execute_in_jsc(self, tmp_path: Path) -> None:
        if not JSC_PATH.is_file():
            import pytest
            pytest.skip("JavaScriptCore jsc is unavailable")

        store = KnowTreeStore(tmp_path / "data")
        course = build_custom_course(
            course_id="learning_ui",
            discipline="计算机",
            name="学习界面测试",
            initial_rating=0,
            modules=[{"id": "retrieval", "name": "检索模块", "concepts": ["语义检索", "上下文文件"]}],
        )
        store.initialize_cold_start(
            user=UserProfile(education="研究生", major="计算机科学与技术"),
            courses=[course],
            today="2026-12-14",
            now_iso="2026-12-14T13:18:12+08:00",
        )
        path = "学习界面测试/检索模块/语义检索"
        attachment = tmp_path / "附件图表 图.png"
        attachment.write_bytes(b"image bytes")
        store.update_node(
            path,
            Signal.MISCONCEPTION,
            note="误把 <script>alert('mis')</script> 当作关键词",
            learned="BM25 会按词项统计相关性 <script>alert('learned')</script>",
            context="CLM <script>alert('context')</script>",
            sources=[
                {"ref": str(attachment), "label": "附件图表 图.png<script>label</script>"},
                {"ref": "https://example.org/CLM/paper", "label": "论文主页"},
            ],
            today="2026-12-14",
            now_iso="2026-12-14T13:18:12+08:00",
        )
        store.update_node(
            "学习界面测试/检索模块/上下文文件",
            Signal.EXPOSED,
            learned="将对话上下文镜像为可编辑文件",
            sources=[{"ref": "https://example.org/context-file", "label": "上下文模型"}],
            today="2026-12-14",
            now_iso="2026-12-14T13:19:00+08:00",
        )
        html_path, _ = export_dashboard(
            store, tmp_path / "dashboard.html", today="2026-12-14",
            now_iso="2026-12-14T13:20:00+08:00",
        )
        html_text = html_path.read_text(encoding="utf-8")
        assert "context-tag" not in html_text
        embedded, inline_blocks = _extract_and_validate_html(html_text)
        leaf_data = embedded["tree"][0]["courses"][0]["modules"][0]["children"][0]
        serialized_sources = leaf_data["learned_entries"][0]["sources"]
        file_source = next(source for source in serialized_sources if source["kind"] == "file")
        assert file_source["href"].startswith("data/chat_file_source/2026-12/")
        assert "%E9%99%84%E4%BB%B6%E5%9B%BE%E8%A1%A8%20%E5%9B%BE.png" in file_source["href"]
        url_source = next(source for source in serialized_sources if source["kind"] == "url")
        assert url_source["href"] == "https://example.org/CLM/paper"
        leaf_data["learned_entries"][0]["sources"][0]["exists"] = False
        leaf_data["learned_entries"][0]["sources"].append(
            dict(url_source, href="javascript:alert(1)", label="<script>label</script>")
        )
        inline = inline_blocks[0]
        ui_functions = "\n".join((
            _js_section(inline, "  function esc(val)", "  function highlightText("),
            _js_section(inline, "  function safeSourceHref(", "  function formatDateTimeMinute("),
            _js_section(inline, "  function highlightText(", "  // ---- View 1:"),
            _js_section(inline, "  const treeState = {", "  function renderTierChips()"),
            _js_section(inline, "  function openLeafDrawer(path)", "  function closeLeafDrawer()"),
            _js_section(inline, "  function renderTrendChart()", "  function renderTimeline()"),
            "  let timelineFilter = \"ALL\";\n" + _js_section(
                inline, "  function renderTimeline()", "  // ---- View 4:"
            ),
            "  let reviewFilter = \"ALL\";\n" + _js_section(
                inline, "  function renderReviewQueue()", "  // ---- Event Wiring"
            ),
        ))
        script_path = tmp_path / "learning_ui.js"
        script_path.write_text(
            "const DATA = " + json.dumps(embedded, ensure_ascii=False) + ";\n" + """
            const TIER_META = [
              {key:"NONE",label:"没有印象",range:"0"}, {key:"VAGUE",label:"略有印象",range:"1~29"},
              {key:"MODERATE",label:"较为了解",range:"30~59"}, {key:"FAMILIAR",label:"熟悉",range:"60~89"},
              {key:"PROFICIENT",label:"掌握",range:"90~99"}, {key:"MASTERED",label:"精通",range:"100"}
            ];
            const TIER_COLOR = {};
            const elements = {};
            const document = {getElementById: id => elements[id] || (elements[id] = {
              innerHTML:"", textContent:"", attrs:{},
              classList:{add(){},remove(){}}, setAttribute(k,v){this.attrs[k]=v}
            })};
            const leafIndex = new Map();
            function indexNodes(nodes) { for (const n of nodes || []) { if (n.node_kind === "leaf") leafIndex.set(n.path,n); else indexNodes(n.children); } }
            for (const d of DATA.tree || []) for (const c of d.courses || []) for (const m of c.modules || []) indexNodes(m.children);
            function tierPill(score,tier,label) { return "<span>"+score+" "+label+"</span>"; }
            function scoreBar() { return ""; }
            """ + ui_functions + f"""
            renderTree();
            if (safeSourceHref("") !== false) throw new Error("empty source href must be rejected");
            if (!elements["tree-root"].innerHTML) throw new Error("initial tree render was empty");
            treeState.query = "CLM"; renderTree();
            if (!elements["tree-root"].innerHTML.includes("语义检索")) throw new Error("context search missed the leaf");
            treeState.query = "BM25"; renderTree();
            if (!elements["tree-root"].innerHTML.includes("语义检索")) throw new Error("learned search missed the leaf");
            treeState.query = "附件图表"; renderTree();
            if (!elements["tree-root"].innerHTML.includes("语义检索")) throw new Error("file source search missed the leaf");
            treeState.query = "example.org/CLM"; renderTree();
            if (!elements["tree-root"].innerHTML.includes("语义检索")) throw new Error("URL source search missed the leaf");
            treeState.query = "absent-token"; renderTree();
            if (!elements["tree-root"].innerHTML.includes("empty-state")) throw new Error("empty search state missing");
            treeState.query = ""; renderTree();
            openLeafDrawer({json.dumps(path, ensure_ascii=False)});
            const drawer = elements["drawer-body"].innerHTML;
            const breadcrumb = elements["drawer-breadcrumb"].textContent;
            if (breadcrumb !== "计算机 › 学习界面测试 › 检索模块") throw new Error("unexpected breadcrumb: " + breadcrumb);
            if (breadcrumb.split("学习界面测试").length !== 2 || breadcrumb.includes("语义检索")) throw new Error("breadcrumb repeats course or leaf name");
            if (!drawer.includes("drawer-hero") || !drawer.includes("drawer-meta-grid")) throw new Error("drawer overview card missing");
            const lastSeen = drawer.split("最近出现</span>")[1].split("</span>")[0];
            if (!lastSeen.includes("2026-12-14 13:18") || drawer.includes("T13:18:12+08:00")) throw new Error("last seen must use minute precision");
            for (const marker of ["<h3>历史误区</h3>", "<h3>新学内容与背景</h3>", "<h3>节点专属变更轨迹</h3>", "2026-12-14 13:18", "BM25", "CLM", "&lt;script&gt;label&lt;/script&gt;", "source-link", "target=", "_blank", "noopener noreferrer", "本地文件已移除"]) {{
              if (!drawer.includes(marker)) throw new Error("drawer missing marker: " + marker);
            }}
            if (drawer.includes("历史误区" + "与备注") || drawer.includes("context-tag") || drawer.includes("<script>alert") || drawer.includes("javascript:alert(1)")) throw new Error("drawer legacy text, badge, or unescaped payload");
            const [beforeHist, histSection] = drawer.split("<h3>节点专属变更轨迹</h3>");
            const learnedSection = beforeHist.split("<h3>新学内容与背景</h3>")[1] || "";
            if (!learnedSection.includes('class="learning-card"') || learnedSection.includes("timeline-item")) throw new Error("learning entries must use their own note cards");
            if (!histSection.includes("history-item") || histSection.includes("timeline-item")) throw new Error("leaf history must use its own timeline");
            const idxLearned = learnedSection.indexOf("新学内容：");
            const idxContext = learnedSection.indexOf("背景：");
            if (idxLearned < 0 || idxContext < 0 || idxLearned >= idxContext) throw new Error("learned must precede context in drawer: " + learnedSection);
            const backgroundLine = learnedSection.slice(idxContext, learnedSection.indexOf("</div>", idxContext));
            if (!backgroundLine.includes("source-link") || backgroundLine.indexOf("source-link") < backgroundLine.indexOf("背景：")) throw new Error("source link is not appended to background");
            if (!backgroundLine.includes("noopener noreferrer") || !backgroundLine.includes("target=") || !backgroundLine.includes("_blank")) throw new Error("source link is missing safe target attributes");
            if (!histSection.includes("2026-12-14 13:18") || !histSection.includes("误把")) throw new Error("history section missing timestamp or note");
            if (histSection.includes("source-link") || histSection.includes("论文主页")) throw new Error("history section duplicated source links");
            for (const forbidden of ["新学内容：", "背景：", "BM25", "CLM"]) {{
              if (histSection.includes(forbidden)) throw new Error("history section duplicated learning/context: " + forbidden);
            }}
            openLeafDrawer("学习界面测试/检索模块/上下文文件");
            const sourceOnlyDrawer = elements["drawer-body"].innerHTML;
            const sourceOnlySection = sourceOnlyDrawer.split("<h3>新学内容与背景</h3>")[1].split("<h3>节点专属变更轨迹</h3>")[0];
            if (!sourceOnlySection.includes('背景：<a class="source-link"')) throw new Error("sources without context should render under 背景");
            renderTimeline();
            const timeline = elements["timeline-root"].innerHTML;
            for (const marker of ["13:18", "13:19", "涉猎 1", "新学内容：", "背景：", "CLM", "BM25", "&lt;script&gt;"]) {{
              if (!timeline.includes(marker)) throw new Error("timeline missing marker: " + marker);
            }}
            if (timeline.indexOf("新学内容：") >= timeline.indexOf("背景：")) throw new Error("timeline learned must precede context");
            if (timeline.includes("context-tag") || timeline.includes("<script>alert")) throw new Error("timeline contains badge or executable payload");
            timelineFilter = "exposed"; renderTimeline();
            const exposedOnly = elements["timeline-root"].innerHTML;
            if (!exposedOnly.includes("上下文文件") || exposedOnly.includes("语义检索")) throw new Error("exposed timeline filter failed");
            timelineFilter = "negative"; renderTimeline();
            const negativeOnly = elements["timeline-root"].innerHTML;
            if (!negativeOnly.includes("语义检索") || negativeOnly.includes("上下文文件")) throw new Error("negative timeline filter should exclude exposed");
            renderTrendChart();
            if (!elements["trend-chart"].innerHTML.includes("涉猎: 1")) throw new Error("exposure series missing from chart");
            renderReviewQueue();
            const review = elements["review-root"].innerHTML;
            if (!review.includes("review-breadcrumb") || !review.includes("语义检索")) throw new Error("review path hierarchy missing");
            print("jsc learning UI OK");
            """,
            encoding="utf-8",
        )
        proc = subprocess.run([str(JSC_PATH), str(script_path)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "jsc learning UI OK" in proc.stdout


# ---------------------------------------------------------------------------
# 2. Rich Mixed Features (`线性代数` + `CS336`), Preset vs Measured & XSS Safety
# ---------------------------------------------------------------------------


class TestRichDashboardFeatures:
    def test_four_views_dual_modes_preset_vs_measured_and_xss_escaping(
        self,
        tmp_path: Path,
    ) -> None:
        store = KnowTreeStore(tmp_path / "kt")
        la_course = build_course_from_template(find_template("线性代数"), 60)
        cs336_course = build_course_from_template(find_template("CS336"), 0)
        store.initialize_cold_start(
            user=UserProfile(
                education="研究生一年级",
                major="计算机科学与技术",
                focus_topics=["CS336"],
            ),
            courses=[la_course, cs336_course],
            today="2026-12-01",
            now_iso="2026-12-01T10:00:00+08:00",
        )

        evil_note = "曾混淆 </script><script>alert('xss')</script> 与奇异值分解"
        store.update_node(
            "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD",
            Signal.MISCONCEPTION,
            note=evil_note,
            today="2026-12-01",
            now_iso="2026-12-01T14:00:00+08:00",
        )
        store.update_node(
            "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD",
            Signal.APPLIED,
            today="2026-12-02",
            now_iso="2026-12-02T14:00:00+08:00",
        )

        # Ebbinghaus leaf in CS336 ready to unlock on Dec 12: 0->10 (Dec 1) -> 20 (Dec 2) -> 30 (Dec 3)
        paged_path = "CS336/大模型推理优化（Inference）/PagedAttention 虚拟分页显存管理与前缀共享"
        store.update_node(
            paged_path,
            Signal.APPLIED,
            today="2026-12-01",
            now_iso="2026-12-01T15:00:00+08:00",
        )
        store.update_node(
            paged_path,
            Signal.APPLIED,
            today="2026-12-02",
            now_iso="2026-12-02T15:00:00+08:00",
        )
        store.update_node(
            paged_path,
            Signal.APPLIED,
            today="2026-12-03",
            now_iso="2026-12-03T15:00:00+08:00",
        )

        # Today's update on 2026-12-12
        store.update_node(
            "CS336/Transformer 架构与超参数（Architectures & Hyperparameters）/旋转位置编码（RoPE）数学原理与实现",
            Signal.APPLIED,
            today="2026-12-12",
            now_iso="2026-12-12T09:30:00+08:00",
        )

        out_path, data = export_dashboard(
            store,
            tmp_path / "dashboard.html",
            today="2026-12-12",
            now_iso="2026-12-12T12:00:00+08:00",
        )
        html = out_path.read_text(encoding="utf-8")

        assert "</script><script>alert" not in html

        embedded, _ = _extract_and_validate_html(html)
        assert embedded == data

        for marker in (
            'id="kpi-grid"',
            'id="tree-root"',
            'id="leaf-drawer"',
            'id="trend-chart"',
            'id="timeline-root"',
            'id="review-root"',
            "tier-NONE",
            "tier-VAGUE",
            "tier-MODERATE",
            "tier-FAMILIAR",
            "tier-PROFICIENT",
            "tier-MASTERED",
            "prior-only",
            "unmeasured",
            "stage-grid",
            "冷启动置顶 100",
            "遗忘曲线",
            "较为了解",
            "掌握",
        ):
            assert marker in html, f"Dashboard HTML missing marker: {marker!r}"
        assert "比较熟悉" not in html
        assert "非常熟悉" not in html
        assert "A2 遗忘曲线" not in html

        s = embedded["stats"]
        assert s["discipline_count"] == 2
        assert s["course_count"] == 2
        assert s["total_leaf_count"] == 169  # 60 LA + 109 CS336
        assert s["measured_leaf_count"] == 3
        assert s["today_changes"] == 1
        assert s["unlock_ready_count"] == 1
        assert s["weak_leaf_count"] == 2

        # Raising SVD to 60 (>= 60) removes its historical misconception from weak_leaves.
        store.set_node(
            "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD",
            value=60,
            today="2026-12-12",
        )
        _, data_after = export_dashboard(
            store,
            tmp_path / "dashboard_after.html",
            today="2026-12-12",
            now_iso="2026-12-12T12:05:00+08:00",
        )
        weak_paths = [m["path"] for m in data_after["review_queue"]["weak_leaves"]]
        assert "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD" not in weak_paths

        math_disc = next(d for d in embedded["tree"] if d["name"] == "数学基础")
        la_node = math_disc["courses"][0]
        svd_mod = next(m for m in la_node["modules"] if m["name"].startswith("Ch7"))
        eigen_mod = next(m for m in la_node["modules"] if m["name"].startswith("Ch6"))
        assert svd_mod["is_prior_only"] is False
        assert svd_mod["measured_leaf_count"] == 1
        assert svd_mod["total_leaf_count"] == 6
        assert eigen_mod["is_prior_only"] is True
        assert eigen_mod["measured_leaf_count"] == 0
        assert eigen_mod["total_leaf_count"] == 7

        svd_leaf = next(c for c in svd_mod["children"] if c["name"] == "奇异值、左右奇异向量与完整 SVD")
        pca_leaf = next(c for c in svd_mod["children"] if c["name"] == "主成分分析（PCA）与数据降维")
        assert svd_leaf["is_measured"] is True
        assert svd_leaf["misconceptions"] == [evil_note]
        assert [h["after"] for h in svd_leaf["history"]] == [40, 50]
        assert pca_leaf["is_measured"] is False

        rq = embedded["review_queue"]
        assert [i["name"] for i in rq["items"]] == [
            "PagedAttention 虚拟分页显存管理与前缀共享"
        ]
        assert any(i["name"] == "奇异值、左右奇异向量与完整 SVD" for i in rq["weak_leaves"])


# ---------------------------------------------------------------------------
# 3. Large Dataset Stress Test (15 Courses + 100 Measured Leaves + 200+ Logs)
# ---------------------------------------------------------------------------


class TestLargeDatasetExport:
    def test_large_dataset_15_courses_100_leaves_200_logs(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "kt_large"
        store = KnowTreeStore(data_dir)
        ratings = [0, 10, 30, 60, 90]
        courses = [
            build_custom_course(
                course_id=f"course_{idx:02d}",
                discipline=f"学科_{idx % 4}",
                name=f"课程{idx:02d}",
                initial_rating=ratings[idx % len(ratings)],
                modules=[{"id": f"m{j}", "name": f"模块{j}"} for j in range(6)],
                origin=CourseOrigin.COLD_START,
            )
            for idx in range(15)
        ]

        start_day = date(2026, 11, 1)
        store.initialize_cold_start(
            user=UserProfile(
                education="研究生一年级",
                major="计算机科学与技术",
                focus_topics=["CS336"],
            ),
            courses=courses,
            today=start_day,
            now_iso="2026-11-01T08:00:00+08:00",
        )

        leaf_paths: list[str] = []
        for idx in range(100):
            course = courses[idx % len(courses)]
            mod = course.modules[idx % len(course.modules)]
            path = f"{course.name}/{mod.name}/概念分组_{idx % 5}/知识点_{idx:03d}"
            leaf_paths.append(path)
            day = start_day + timedelta(days=idx % 20)
            signal = (
                Signal.MISCONCEPTION
                if idx % 4 == 0
                else (Signal.UNFAMILIAR if idx % 4 == 1 else Signal.APPLIED)
            )
            note = f"误区记录 #{idx}" if signal == Signal.MISCONCEPTION else None
            store.update_node(
                path,
                signal,
                note=note,
                today=day,
                now_iso=f"{day.isoformat()}T10:{idx % 60:02d}:00+08:00",
            )

        for idx in range(105):
            path = leaf_paths[idx % len(leaf_paths)]
            day = start_day + timedelta(days=21 + (idx % 10))
            store.update_node(
                path,
                Signal.APPLIED,
                today=day,
                now_iso=f"{day.isoformat()}T16:{idx % 60:02d}:00+08:00",
            )

        out_html = tmp_path / "large_dashboard.html"
        code, out_text, err = _run_cli(
            [
                "export-viz",
                "--data-dir",
                str(data_dir),
                "--output",
                str(out_html),
                "--date",
                "2026-12-05",
            ]
        )
        assert code == 0, err
        assert "已导出本地可视化看板" in out_text

        html = out_html.read_text(encoding="utf-8")
        embedded, _ = _extract_and_validate_html(html)

        assert embedded["stats"]["course_count"] == 15
        assert embedded["stats"]["measured_leaf_count"] == 100
        assert sum(embedded["stats"]["tier_distribution"].values()) == 100

        total_timeline_entries = sum(len(d["entries"]) for d in embedded["timeline"])
        assert total_timeline_entries == 220
        assert len(embedded["daily_trend"]) >= 25
        assert "__KNOWTREE_DATA_JSON__" not in html
        assert re.search(r"<title>KnowTree", html) is not None


def test_empty_other_knowledge_is_visible_without_affecting_course_averages(tmp_path: Path) -> None:
    store = KnowTreeStore(tmp_path / "data")
    domain = build_custom_course(
        course_id="domain", discipline="领域学科", name="领域课", initial_rating=60,
        modules=[{"id": "module", "name": "领域模块", "concepts": ["领域概念"]}],
        origin=CourseOrigin.COLD_START,
    )
    others = [build_course_from_template(tpl, 0) for tpl in OTHER_KNOWLEDGE_TEMPLATES]
    store.initialize_cold_start(
        user=UserProfile(education="研究生", major="计算机"),
        courses=[domain, *others], today="2026-12-13",
    )

    summary = build_summary_payload(store, today="2026-12-13")
    other_courses = [c for c in summary["courses"] if c["discipline"] == "其他知识"]
    assert len(other_courses) == 12
    assert all(c["modules"] == [] and c["measured"] == 0 and c["total"] == 0 for c in other_courses)
    assert summary["disciplines"] == {"领域学科": 60, "其他知识": 0}
    assert not summary["weak_nodes"]
    assert not summary["review_due"]

    # Adding a concept under one category (计算机) does not get diluted by the 10 empty siblings
    store.update_node("计算机/数据结构与存储/键值对（Key-Value）", Signal.UNFAMILIAR, today="2026-12-13")
    summary_after = build_summary_payload(store, today="2026-12-13")
    assert summary_after["disciplines"] == {"领域学科": 60, "其他知识": 10}

    html_path, dashboard_data = export_dashboard(
        store, tmp_path / "dashboard.html", today="2026-12-13"
    )
    html = html_path.read_text(encoding="utf-8")
    assert dashboard_data["stats"]["course_count"] == 13
    assert dashboard_data["stats"]["average_mastery"] == 35  # (60 + 10) / 2 populated courses
    assert "其他知识" in html
    assert "计算机" in html
    assert "暂无归入的零散知识点" in html


def test_group_box_aligns_flush_with_sibling_leaf_rows(tmp_path: Path) -> None:
    store = KnowTreeStore(tmp_path / "data")
    html_path, _ = export_dashboard(store, tmp_path / "dashboard.html", today="2026-12-13")
    html = html_path.read_text(encoding="utf-8")

    group_rule = re.search(r"\.group-box\s*\{([^}]*)\}", html)
    assert group_rule is not None
    assert "margin-left" not in group_rule.group(1)
    assert "border-left" not in group_rule.group(1)
    assert "border: 1px solid var(--border);" in group_rule.group(1)

    children_rule = re.search(r"\.group-box\s*>\s*\.node-children\s*\{([^}]*)\}", html)
    assert children_rule is not None
    assert "border-left: 2px solid var(--border-strong);" in children_rule.group(1)


def test_research_workspace_styles_preserve_reading_and_responsive_contracts() -> None:
    css = _HTML_TEMPLATE.split("<style>", 1)[1].split("</style>", 1)[0]
    assert "width: min(580px, 94vw)" in css
    assert "@media (max-width: 768px)" in css
    assert ":focus-visible" in css
    assert "--shadow-drawer:" in css
    assert ".drawer-score-row" not in css
    assert "max-width: 520px" not in css
    leaf_main = re.search(r"\.leaf-main\s*\{([^}]*)\}", css).group(1)
    assert "flex: 1;" in leaf_main and "min-width: 0;" in leaf_main
    learning_line = re.search(r"\.learning-line\s*\{([^}]*)\}", css).group(1)
    assert "font-size: 13.5px;" in learning_line
    assert "color: var(--text);" in learning_line
    learning_card = re.search(r"\.learning-card\s*\{([^}]*)\}", css).group(1)
    assert "border-radius: 10px;" in learning_card
    assert "border-left" not in learning_card and "margin-left" not in learning_card
    for element_id in (
        "user-meta", "legend-bar", "kpi-grid", "dist-bar", "tab-count-tree",
        "tab-count-trend", "tab-count-review", "tree-search", "only-measured",
        "btn-expand-all", "btn-collapse-all", "tier-filter-chips", "tree-root",
        "trend-chart", "timeline-filter-chips", "timeline-root", "review-filter-chips",
        "review-root", "drawer-backdrop", "leaf-drawer", "drawer-breadcrumb",
        "drawer-title", "drawer-close", "drawer-body",
    ):
        assert _HTML_TEMPLATE.count(f'id="{element_id}"') == 1


def test_frontier_briefing_filters_links_and_xss_execute_in_jsc(tmp_path: Path) -> None:
    if not JSC_PATH.is_file():
        import pytest
        pytest.skip("JavaScriptCore jsc is unavailable")
    store = KnowTreeStore(tmp_path / "data")
    dangerous = '<script>alert("xss")</script>'
    payload = {
        "date": "2026-12-17", "generated_at": "2026-12-17 20:00", "overview": dangerous,
        "sources_status": [
            {"feed_id": "arxiv", "feed_name": "arXiv " + dangerous, "channel": "arxiv", "ok": True,
             "fetched_count": 5, "new_count": 2},
            {"feed_id": "x", "feed_name": "X", "channel": "x", "ok": False, "error": "登录受限 " + dangerous},
        ],
        "items": [
            {"id": "paper", "feed_id": "arxiv", "feed_name": "arXiv " + dangerous, "channel": "arxiv",
             "title": "Context paper " + dangerous, "url": "https://example.org/paper?a=1&b=2",
             "author": "Alice " + dangerous, "published_at": "2026-12-17 11:55", "summary": "中文摘要 " + dangerous,
             "takeaway": "方法改进 " + dangerous, "tags": ["Memory", dangerous], "related_modules": ["CMU/Context " + dangerous]},
            {"id": "post", "feed_id": "x", "feed_name": "X", "channel": "x", "title": "Post from X",
             "url": "javascript:alert(1)", "summary": "tweet"},
            {"id": "release", "feed_id": "github", "feed_name": "OpenHands", "channel": "github",
             "title": "SDK release", "url": "https://github.com/OpenHands/software-agent-sdk/releases/tag/v1",
             "summary": "Condenser runtime update"},
        ],
    }
    save_curated_briefing(store.briefings_dir, payload)
    save_curated_briefing(store.briefings_dir, {
        "date": "2026-12-16", "generated_at": "2026-12-16 09:00", "overview": "昨日简报",
        "items": [{"id": "old", "feed_id": "old", "feed_name": "Old", "channel": "arxiv", "title": "Old paper"}],
    })
    out, data = export_dashboard(store, tmp_path / "dashboard.html", today="2026-12-17")
    html = out.read_text(encoding="utf-8")
    embedded, blocks = _extract_and_validate_html(html)
    search_at = html.index('id="briefing-search"')
    search_wrap = html[html.rfind('<div class="search-wrap">', 0, search_at):html.index("</div>", search_at)]
    assert '<svg class="search-icon"' in search_wrap
    assert ".briefing-overview .briefing-meta:only-child { margin-bottom: 0; }" in html
    assert embedded == data
    assert [report["date"] for report in embedded["briefings"]] == ["2026-12-17", "2026-12-16"]
    assert embedded["briefings"][0]["items"][1]["url"] == ""
    # Frontend must also reject unsafe links in a tampered HTML payload.
    embedded["briefings"][0]["items"][1]["url"] = "file:///tmp/unsafe"
    js = blocks[0]
    functions = (
        _js_section(js, "  function esc(val)", "  // ---- View 1:") +
        _js_section(js, "  // ---- View 5: Frontier Briefings ----", "  // Initial render")
    )
    script = tmp_path / "briefing_ui.js"
    script.write_text("const DATA = " + json.dumps(embedded, ensure_ascii=False) + ";\n" + """
      const elements = {};
      const document = { getElementById(id) { return elements[id] || (elements[id] = {
        innerHTML:"", textContent:"", handlers:{}, addEventListener(name,fn){this.handlers[name]=fn}
      }); }};
      let copied = "";
      const navigator = {clipboard:{async writeText(value){copied=value}}};
      const setTimeout = () => {};
      const TIER_COLOR = {};
      function click(id,dataset) {
        return document.getElementById(id).handlers.click({target:{closest(){return {dataset,textContent:""}}}});
      }
    """ + functions + """
      renderBriefings();
      const root = document.getElementById("briefing-root");
      if (!root.innerHTML.includes("Context paper") || !root.innerHTML.includes("Post from X")) throw Error("latest issue not rendered");
      if (!root.innerHTML.includes('target="_blank" rel="noopener noreferrer"')) throw Error("link attributes missing");
      if (root.innerHTML.includes('href="file:') || root.innerHTML.includes('href="javascript:')) throw Error("unsafe link allowed");
      if (!root.innerHTML.includes('<div class="briefing-meta">X · X</div>')) throw Error("missing date metadata must end at source name");
      if (root.innerHTML.includes("X · X · </div>")) throw Error("missing publication date leaves a separator");
      for (const id of ["briefing-root","briefing-overview","briefing-source-status"]) {
        const html = document.getElementById(id).innerHTML;
        if (html.includes("<script>") || !html.includes("&lt;script&gt;")) throw Error("unescaped field in " + id);
      }
      const health = document.getElementById("briefing-source-status").innerHTML;
      if (!health.includes("登录受限") || !health.includes("failed") || !health.includes("新增 2 / 抓取 5")) throw Error("health status missing");
      if (!elements["briefing-channel-chips"].innerHTML.includes('data-briefing-channel="github">GitHub</button>')) throw Error("GitHub label missing");
      click("briefing-channel-chips",{briefingChannel:"github"});
      if (!root.innerHTML.includes("GitHub · OpenHands") || root.innerHTML.includes("Context paper")) throw Error("GitHub filter failed");
      click("briefing-channel-chips",{briefingChannel:"arxiv"});
      if (root.innerHTML.includes("Post from X") || !root.innerHTML.includes("Context paper")) throw Error("channel filter failed");
      for (const query of ["Alice", "Memory", "CMU/Context", "中文摘要", "方法改进"]) {
        document.getElementById("briefing-search").handlers.input({target:{value:query}});
        if (!root.innerHTML.includes("Context paper")) throw Error("search missed " + query);
        if (query === "方法改进" && !root.innerHTML.includes('<div class="briefing-takeaway">看点：<mark class="highlight-mark">方法改进</mark>')) throw Error("takeaway was not highlighted");
      }
      document.getElementById("briefing-search").handlers.input({target:{value:"absent"}});
      if (!root.innerHTML.includes("empty-state")) throw Error("empty search state missing");
      document.getElementById("briefing-search").handlers.input({target:{value:""}});
      click("briefing-date-chips",{briefingDate:"2026-12-16"});
      if (!root.innerHTML.includes("Old paper") || root.innerHTML.includes("Context paper")) throw Error("date filter failed");
      click("briefing-date-chips",{briefingDate:"2026-12-17"});
      DATA.briefings[0].overview = ""; renderBriefings();
      if (!elements["briefing-overview"].innerHTML.endsWith("AI 精炼</div></div>")) throw Error("empty overview must leave metadata as only child");
      if (buildBriefingGuidePrompt(DATA.briefings[0].items[1]).includes("file:")) throw Error("unsafe URL in guide prompt");
      (async function(){
        await click("briefing-root",{briefingCopy:"paper"});
        if (!copied.includes("请结合我的 KnowTree") || !copied.includes("https://example.org/paper")) throw Error("copy guide failed");
        DATA.briefings = []; renderBriefings();
        if (!root.innerHTML.includes("knowtree briefing fetch --save")) throw Error("first issue instructions missing");
        print("jsc briefing OK");
      })();
    """, encoding="utf-8")
    result = subprocess.run([str(JSC_PATH), str(script)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "jsc briefing OK" in result.stdout
