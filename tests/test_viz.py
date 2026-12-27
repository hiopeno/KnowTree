"""Unit and integration tests for `knowtree.dashboard.render` and `knowtree export-viz`.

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
from knowtree.briefing.feeds import save_curated_briefing
from knowtree.core.queries import build_summary_payload
from knowtree.core.models import (
    CourseOrigin,
    Signal,
    UserProfile,
)
from knowtree.core.storage import KnowTreeStore
from knowtree.core.templates import (
    OTHER_KNOWLEDGE_TEMPLATES,
    build_course_from_template,
    build_custom_course,
    find_template,
)
from knowtree.dashboard.render import (
    DASHBOARD_JS_MODULES, assemble_dashboard_js, export_dashboard,
    load_dashboard_assets, load_dashboard_js_module,
)

DASHBOARD_HTML, DASHBOARD_CSS, DASHBOARD_JS = load_dashboard_assets()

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


# ---------------------------------------------------------------------------
# 1. Empty Store Dashboard Export
# ---------------------------------------------------------------------------


class TestEmptyDashboard:
    def test_dashboard_js_modules_replace_old_bundle_and_assemble_as_one_scope(self) -> None:
        assets = Path(__file__).resolve().parent.parent / "src" / "knowtree" / "dashboard" / "assets"
        assert not (assets / "dashboard.js").exists()
        assert tuple(sorted(path.name for path in (assets / "js").glob("*.js"))) == tuple(sorted(DASHBOARD_JS_MODULES))
        assembled = assemble_dashboard_js()
        assert assembled.startswith('(function () {\n  "use strict";')
        assert assembled.endswith("})();")
        assert all("(function ()" not in load_dashboard_js_module(name) for name in DASHBOARD_JS_MODULES)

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
        embedded, _ = _extract_and_validate_html(html)
        render_tree = load_dashboard_js_module("10_overview_tree.js")
        script = tmp_path / "render_empty_course.js"
        script.write_text(
            "const DATA = " + json.dumps(embedded, ensure_ascii=False) + ";\n" + """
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
            insight="本质是稀疏词频匹配 <script>alert('insight')</script>",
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
            path,
            Signal.APPLIED,
            insight="第二条感悟时间更晚",
            today="2026-12-15",
            now_iso="2026-12-15T08:30:00+08:00",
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
        embedded, _ = _extract_and_validate_html(html_text)
        leaf_data = embedded["tree"][0]["courses"][0]["modules"][0]["children"][0]
        serialized_sources = leaf_data["contexts"][0]["sources"]
        file_source = next(source for source in serialized_sources if source["kind"] == "file")
        assert file_source["href"].startswith("data/chat_file_source/2026-12/")
        assert "%E9%99%84%E4%BB%B6%E5%9B%BE%E8%A1%A8%20%E5%9B%BE.png" in file_source["href"]
        url_source = next(source for source in serialized_sources if source["kind"] == "url")
        assert url_source["href"] == "https://example.org/CLM/paper"
        assert "learned_entries" not in leaf_data
        leaf_data["contexts"][0]["sources"][0]["exists"] = False
        leaf_data["contexts"][0]["sources"].append(
            dict(url_source, href="javascript:alert(1)", label="<script>label</script>")
        )
        ui_functions = "\n".join(load_dashboard_js_module(name) for name in (
            "00_core.js", "10_overview_tree.js", "20_leaf_drawer.js", "30_timeline_review.js",
        ))
        script_path = tmp_path / "learning_ui.js"
        script_path.write_text(
            "const elements = {};\n" + """
            const document = {getElementById: id => elements[id] || (elements[id] = {
              innerHTML:"", textContent:"", attrs:{},
              classList:{add(){},remove(){}}, setAttribute(k,v){this.attrs[k]=v}
            })};
            const window = {__KNOWTREE_SERVER__:null};
            """ + "elements['knowtree-data'] = {textContent:" + json.dumps(json.dumps(embedded, ensure_ascii=False)) + "};\n" + ui_functions + f"""
            renderTree();
            if (safeSourceHref("") !== false) throw new Error("empty source href must be rejected");
            const initialTree = elements["tree-root"].innerHTML;
            if (!initialTree) throw new Error("initial tree render was empty");
            if (!initialTree.includes("误区 1") || !initialTree.includes("感悟 2")) throw new Error("tree count tags missing");
            if (!initialTree.includes("要点：BM25") || initialTree.includes("背景：")) {{
              throw new Error("tree row must show pure point preview without background");
            }}
            if (initialTree.includes("当作关键词") || initialTree.includes("第二条感悟时间更晚") || initialTree.includes("2026-12-15 08:30")) {{
              throw new Error("tree row leaked misconception/insight content or timestamp by default");
            }}
            treeState.query = "第二条感悟"; renderTree();
            if (!elements["tree-root"].innerHTML.includes("语义检索")) throw new Error("insight search missed the leaf");
            treeState.query = "当作关键词"; renderTree();
            if (!elements["tree-root"].innerHTML.includes("语义检索")) throw new Error("misconception search missed the leaf");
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
            if (!lastSeen.includes("2026-12-15 08:30") || drawer.includes("T08:30:00+08:00")) throw new Error("last seen must use minute precision");
            for (const marker of ["<h3>历史误区</h3>", "<h3>个人感悟</h3>", "<h3>知识要点</h3>", "<h3>学习背景与来源</h3>", "<h3>节点专属变更轨迹</h3>", "2026-12-14 13:18", "2026-12-15 08:30", "BM25", "CLM", "&lt;script&gt;label&lt;/script&gt;", "source-link", "target=", "_blank", "noopener noreferrer", "本地文件已移除"]) {{
              if (!drawer.includes(marker)) throw new Error("drawer missing marker: " + marker);
            }}
            if (drawer.includes("历史误区" + "与备注") || drawer.includes("context-tag") || drawer.includes("<script>alert") || drawer.includes("javascript:alert(1)")) throw new Error("drawer legacy text, badge, or unescaped payload");
            const idxMis = drawer.indexOf("<h3>历史误区</h3>");
            const idxIns = drawer.indexOf("<h3>个人感悟</h3>");
            const idxPts = drawer.indexOf("<h3>知识要点</h3>");
            const idxCtx = drawer.indexOf("<h3>学习背景与来源</h3>");
            const idxHist = drawer.indexOf("<h3>节点专属变更轨迹</h3>");
            if (!(idxMis >= 0 && idxIns > idxMis && idxPts > idxIns && idxCtx > idxPts && idxHist > idxCtx)) throw new Error("drawer section order mismatch");
            const misSection = drawer.slice(idxMis, idxIns);
            const insSection = drawer.slice(idxIns, idxPts);
            const ptsSection = drawer.slice(idxPts, idxCtx);
            const ctxSection = drawer.slice(idxCtx, idxHist);
            const histSection = drawer.slice(idxHist);
            if (!misSection.includes('<details class="drawer-collapse">') || misSection.includes('class="drawer-collapse" open')) throw new Error("misconceptions must be collapsed by default");
            if (!insSection.includes('<details class="drawer-collapse">') || insSection.includes('class="drawer-collapse" open')) throw new Error("insights must be collapsed by default");
            if (!misSection.includes("共 1 条历史误区") || !misSection.includes("点击展开详情") || !misSection.includes("2026-12-14 13:18")) throw new Error("misconception collapse content invalid");
            if (!insSection.includes("共 2 条个人感悟") || !insSection.includes("点击展开详情")) throw new Error("insight collapse summary invalid");
            if (!(insSection.indexOf("第二条感悟时间更晚") < insSection.indexOf("本质是稀疏词频匹配"))) throw new Error("insights must render newest first");
            if (!ptsSection.includes('class="learned-item"') || ptsSection.includes("<details") || ptsSection.includes("背景：") || ptsSection.includes("source-link")) throw new Error("learned points must render expanded without background/source noise");
            if (!ctxSection.includes('<details class="drawer-collapse">') || ctxSection.includes('class="drawer-collapse" open')) throw new Error("contexts must be collapsed by default");
            if (!ctxSection.includes("共 1 条学习背景与来源") || !ctxSection.includes("点击展开详情")) throw new Error("context collapse summary invalid");
            if (!ctxSection.includes('class="context-card"') || ctxSection.includes("timeline-item")) throw new Error("contexts must use context cards");
            if (!histSection.includes("history-item") || histSection.includes("timeline-item")) throw new Error("leaf history must use its own timeline");
            const idxContext = ctxSection.indexOf("背景：");
            const backgroundLine = ctxSection.slice(idxContext, ctxSection.indexOf("</div>", idxContext));
            if (!backgroundLine.includes("source-link") || backgroundLine.indexOf("source-link") < backgroundLine.indexOf("背景：")) throw new Error("source link is not appended to background");
            if (!backgroundLine.includes("noopener noreferrer") || !backgroundLine.includes("target=") || !backgroundLine.includes("_blank")) throw new Error("source link is missing safe target attributes");
            if (!histSection.includes("2026-12-14 13:18") || !histSection.includes("误把")) throw new Error("history section missing timestamp or note");
            if (histSection.includes("source-link") || histSection.includes("论文主页")) throw new Error("history section duplicated source links");
            for (const forbidden of ["新学内容：", "背景：", "BM25", "CLM"]) {{
              if (histSection.includes(forbidden)) throw new Error("history section duplicated learning/context: " + forbidden);
            }}
            openLeafDrawer("学习界面测试/检索模块/上下文文件");
            const sourceOnlyDrawer = elements["drawer-body"].innerHTML;
            const sourceOnlySection = sourceOnlyDrawer.split("<h3>学习背景与来源</h3>")[1].split("<h3>节点专属变更轨迹</h3>")[0];
            if (!sourceOnlySection.includes('背景：<a class="source-link"')) throw new Error("sources without context should render under 背景");
            renderTimeline();
            const timeline = elements["timeline-root"].innerHTML;
            for (const marker of ["13:18", "13:19", "08:30", "涉猎 1", "个人感悟：", "第二条感悟时间更晚", "新学内容：", "背景：", "CLM", "BM25", "&lt;script&gt;"]) {{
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
            const reviewHtml = elements["review-root"].innerHTML;
            if (!reviewHtml.includes("误区 1") || reviewHtml.includes("当作关键词") || reviewHtml.includes("2026-12-14 13:18")) {{
              throw new Error("review row must show misconception count only without leaking content/timestamp");
            }}
            const review = elements["review-root"].innerHTML;
            if (!review.includes("review-breadcrumb") || !review.includes("语义检索")) throw new Error("review path hierarchy missing");
            DATA.review_queue.items = [
              {{path:"A/M/冷却", mastery:10, tier:"VAGUE", label:"略有印象", target_mastery:20, gain_reason:"cooldown_ready", misconceptions:[]}},
              {{path:"A/M/恢复", mastery:20, tier:"VAGUE", label:"略有印象", target_mastery:30, gain_reason:"recovery", misconceptions:[]}},
              {{path:"A/M/全量", mastery:60, tier:"FAMILIAR", label:"熟悉", target_mastery:70, gain_reason:"full_mode", misconceptions:[]}}
            ];
            reviewFilter = "GAINABLE"; renderReviewQueue();
            const gainHtml = elements["review-root"].innerHTML;
            for (const badge of ["遗忘曲线到期 → 可升至 20", "掉分恢复期 → 可升至 30", "可巩固涨分 → 可升至 70"]) {{
              if (!gainHtml.includes(badge)) throw new Error("missing gain badge: " + badge);
            }}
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
        assert s["gainable_count"] == 2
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
        assert svd_leaf["misconceptions"] == [{"at": "2026-12-01 14:00", "content": evil_note}]
        assert svd_leaf["insights"] == []
        assert [h["after"] for h in svd_leaf["history"]] == [40, 50]
        assert pca_leaf["is_measured"] is False

        rq = embedded["review_queue"]
        assert rq["total_eligible"] == 2
        assert [i["name"] for i in rq["items"]] == [
            "PagedAttention 虚拟分页显存管理与前缀共享",
            "奇异值、左右奇异向量与完整 SVD",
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
    assert len(other_courses) == 13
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
    assert dashboard_data["stats"]["course_count"] == 14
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
    css = DASHBOARD_CSS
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
    context_card = re.search(r"\.context-card\s*\{([^}]*)\}", css).group(1)
    assert "border-radius: 10px;" in context_card
    assert "border-left" not in context_card and "margin-left" not in context_card
    assert ".learned-item" in css
    assert ".learning-card" not in css and ".learning-list" not in css and ".learning-time" not in css
    for element_id in (
        "user-meta", "legend-bar", "kpi-grid", "dist-bar", "tab-count-tree",
        "tab-count-trend", "tab-count-review", "tree-search", "only-measured",
        "btn-expand-all", "btn-collapse-all", "tier-filter-chips", "tree-root",
        "trend-chart", "timeline-filter-chips", "timeline-root", "review-filter-chips",
        "review-root", "drawer-backdrop", "leaf-drawer", "drawer-breadcrumb",
        "drawer-title", "drawer-close", "drawer-body",
    ):
        assert DASHBOARD_HTML.count(f'id="{element_id}"') == 1


def test_frontier_briefing_filters_links_and_xss_execute_in_jsc(tmp_path: Path) -> None:
    if not JSC_PATH.is_file():
        import pytest
        pytest.skip("JavaScriptCore jsc is unavailable")
    from knowtree.briefing.feeds import BriefingReport, save_raw_briefing

    store = KnowTreeStore(tmp_path / "data")
    dangerous = '<script>alert("xss")</script>'
    payload = {
        "date": "2026-12-17", "generated_at": "2026-12-17 20:00", "overview": dangerous,
        "sources_status": [
            {"feed_id": "arxiv", "feed_name": "arXiv " + dangerous, "channel": "arxiv", "ok": True,
             "fetched_count": 5, "new_count": 2},
            {"feed_id": "x", "feed_name": "X", "channel": "x", "ok": False, "error": "登录受限 " + dangerous},
            {"feed_id": "github", "feed_name": "GitHub", "channel": "github", "ok": True,
             "fetched_count": 3, "new_count": 2},
            {"feed_id": "github-failed", "feed_name": "API", "channel": "github", "ok": False,
             "error": "GITHUB_ACCESS_TOKEN 限流 " + dangerous},
            *[{"feed_id": f"source-{i}", "feed_name": f"Source {i}", "channel": "github", "ok": True,
               "fetched_count": 2, "new_count": 1} for i in range(6)],
        ],
        "items": [
            {"id": "paper", "feed_id": "arxiv", "feed_name": "arXiv · " + dangerous, "channel": "arxiv",
             "title": "Context paper " + dangerous, "url": "https://example.org/paper?a=1&b=2",
             "author": "Alice " + dangerous, "published_at": "2026-12-17 11:55", "summary": "中文摘要 " + dangerous,
             "takeaway": "【设计取舍】方法改进 " + dangerous, "tags": ["Memory", dangerous],
             "related_modules": ["CMU/Context " + dangerous]},
            {"id": "post", "feed_id": "x", "feed_name": "X", "channel": "x", "title": "Post from X",
             "url": "javascript:alert(1)", "summary": "tweet"},
            {"id": "release", "feed_id": "github", "feed_name": "GitHub · GitHub · OpenHands SDK Releases",
             "channel": "github", "title": "SDK release", "url": "https://github.com/OpenHands/software-agent-sdk/releases/tag/v1",
             "summary": "Condenser runtime update", "takeaway": "【踩坑与边界】上下文边界"},
            {"id": "eval", "feed_id": "github-swe-bench-issues", "feed_name": "GitHub · SWE-bench Issues",
             "channel": "github", "title": "Benchmark fix", "summary": "Sandbox regression",
             "takeaway": "【踩坑与边界】评测边界", "tags": ["Harness", "评测"]},
            {"id": "mcp", "feed_id": "mcp", "feed_name": "gItHuB · MCP Spec Releases", "channel": "github",
             "title": "Protocol release", "summary": "Tool policy", "takeaway": "【设计取舍】协议权衡"},
        ],
    }
    save_curated_briefing(store.briefings_dir, payload)
    for offset in range(1, 30):
        day = (date(2026, 12, 17) - timedelta(days=offset)).isoformat()
        save_raw_briefing(store.briefings_dir, BriefingReport.from_dict({
            "date": day, "generated_at": day + " 09:00", "mode": "raw", "overview": "往期简报",
            "items": ([{"id": "old", "feed_id": "old", "feed_name": "Old", "channel": "arxiv", "title": "Old paper"}]
                      if offset == 1 else []),
        }))
    out, data = export_dashboard(store, tmp_path / "dashboard.html", today="2026-12-17")
    html = out.read_text(encoding="utf-8")
    embedded, _ = _extract_and_validate_html(html)
    search_at = html.index('id="briefing-search"')
    search_wrap = html[html.rfind('<div class="search-wrap">', 0, search_at):html.index("</div>", search_at)]
    assert '<svg class="search-icon"' in search_wrap
    assert embedded == data and len(embedded["briefings"]) == 30
    assert embedded["briefings"][0]["items"][1]["url"] == ""
    embedded["briefings"][0]["items"][1]["url"] = "file:///tmp/unsafe"
    functions = "\n".join(load_dashboard_js_module(name) for name in ("00_core.js", "40_briefing.js"))
    script = tmp_path / "briefing_ui.js"
    script.write_text("const elements = {};\n" + """
      const document = { getElementById(id) { return elements[id] || (elements[id] = {
        innerHTML:"", textContent:"", hidden:false, handlers:{}, addEventListener(name,fn){this.handlers[name]=fn}
      }); }};
      let copied = "";
      const window = {__KNOWTREE_SERVER__:null};
      const navigator = {clipboard:{async writeText(value){copied=value}}};
      const setTimeout = () => {};
      function click(id,dataset) {
        return document.getElementById(id).handlers.click({target:{closest(){return {dataset,textContent:""}}}});
      }
      const el = id => document.getElementById(id);
      function assert(ok, message) { if (!ok) throw Error(message); }
    """ + "elements[\"knowtree-data\"] = {textContent:" + json.dumps(json.dumps(embedded, ensure_ascii=False)) + "};\n" + functions + """
      const before = JSON.stringify(DATA);
      renderBriefings();
      const root = el("briefing-root");
      const contains = text => root.innerHTML.includes(text);
      assert(briefingState.view === "grouped", "default must be grouped");
      assert(el("briefing-date-chips").innerHTML.split('data-briefing-date=').length === 31, "30 date buttons missing");
      assert(contains("Context paper") && contains("Post from X"), "latest issue missing");
      const labels = ["Harness 底座与协议", "评测基准与勘误", "前沿研究与 RSI", "社区信号与其他"];
      labels.forEach((label, i) => {
        assert(contains("<h3>" + label + "</h3>"), "section missing " + label);
        if (i) assert(root.innerHTML.indexOf(labels[i-1]) < root.innerHTML.indexOf(label), "section ordering");
      });
      assert(root.innerHTML.split('class="briefing-section"').length === 5, "four sections expected");
      assert(contains('<span class="section-count">2</span>'), "harness section count");
      assert(contains('target="_blank" rel="noopener noreferrer"'), "safe target missing");
      assert(!contains('href="file:') && !contains('href="javascript:'), "unsafe links allowed");
      assert(!contains("GitHub · GitHub") && !contains("X · X"), "duplicate channel prefix");
      const postCard = renderBriefingCard(DATA.briefings[0].items[1], "");
      assert(postCard.includes('<span class="briefing-channel-badge ch-x">X</span></div></div><h3>'), "X metadata must have only badge");
      assert(!postCard.includes('briefing-published') && !postCard.includes(" · "), "missing time leaves node or separator");
      assert(contains('<time class="briefing-published">2026-12-17 11:55</time>'), "right-aligned time missing");
      assert(contains('class="briefing-tags"') && contains('class="briefing-related"'), "footer hierarchy missing");
      for (const id of ["briefing-root","briefing-overview","briefing-source-status"]) {
        const html = el(id).innerHTML;
        assert(!html.includes("<script>") && html.includes("&lt;script&gt;"), "unescaped field in " + id);
      }
      const health = el("briefing-source-status").innerHTML;
      assert(health.startsWith('<details class="briefing-health">') && !health.includes(" open"), "health must start collapsed");
      assert(health.includes("信源状态：8/10 正常 · 2 路异常（新增 10 / 抓取 20） · 展开明细"), "health counts");
      assert(health.includes("briefing-health-grid") && health.includes("has-failures"), "health grid or warm hint missing");
      const alerts = health.split("</details>")[1];
      assert(alerts.includes('class="briefing-failures"') && alerts.includes("登录受限") && alerts.includes("GITHUB_ACCESS_TOKEN"), "failures must remain visible outside details");
      assert(!alerts.includes("Source 0") && !alerts.includes("<script>"), "alerts must contain only escaped failures");
      const allGood = renderBriefingHealth(DATA.briefings[0].sources_status.map(s => Object.assign({},s,{ok:true})));
      assert(allGood.includes("信源状态：10/10 正常（新增 10 / 抓取 20）") && !allGood.includes("briefing-failures"), "all healthy summary");
      assert(renderBriefingHealth([]) === "", "empty health should be hidden");
      const previousReports = DATA.briefings;
      const repeatedFailure = {feed_id:"streak-feed",feed_name:"Repeated failure",channel:"blog",ok:false,error:"slow origin",fetched_count:0,new_count:0};
      DATA.briefings = [{sources_status:[repeatedFailure]},{sources_status:[repeatedFailure]},{sources_status:[repeatedFailure]}];
      const streakHealth = renderBriefingHealth([repeatedFailure]);
      assert(streakHealth.includes("含 1 路连续异常源，可在「管理订阅源」中暂停"), "three-issue failure hint missing");
      DATA.briefings = previousReports;
      assert(el("briefing-channel-chips").innerHTML.includes('data-briefing-channel="github">GitHub (3)</button>'), "GitHub count missing");
      assert(el("briefing-channel-chips").innerHTML.includes('>全部 (5)</button>'), "all-channel count missing");
      const perspectiveChips = el("briefing-perspective-chips");
      assert(!perspectiveChips.hidden && perspectiveChips.innerHTML.includes('>设计取舍 (2)</button>'), "design count");
      assert(perspectiveChips.innerHTML.includes('>踩坑与边界 (2)</button>'), "boundary count");
      ["design","boundary"].forEach(key => assert(contains('briefing-takeaway perspective-' + key), "perspective color " + key));
      click("briefing-view-toggle",{briefingView:"flat"});
      assert(!contains('class="briefing-section"') && root.innerHTML.startsWith('<div class="briefing-list">'), "flat view must have no group heads");
      click("briefing-view-toggle",{briefingView:"grouped"});
      click("briefing-channel-chips",{briefingChannel:"github"});
      assert(contains("OpenHands SDK Releases") && !contains("Context paper"), "channel filter failed");
      assert(!contains("前沿研究与 RSI") && !contains("社区信号与其他"), "empty sections must hide");
      click("briefing-perspective-chips",{briefingPerspective:"design"});
      assert(contains("Protocol release") && !contains("SDK release") && !contains("Benchmark fix"), "AND perspective/channel filter");
      el("briefing-search").handlers.input({target:{value:"不存在"}});
      assert(contains("empty-state") && !contains('class="briefing-section"'), "AND search empty state");
      el("briefing-search").handlers.input({target:{value:"协议权衡"}});
      assert(contains('perspective-design">【设计取舍】<mark class="highlight-mark">协议权衡</mark>'), "perspective highlight");
      el("briefing-search").handlers.input({target:{value:""}});
      click("briefing-perspective-chips",{briefingPerspective:"boundary"});
      assert(contains("SDK release") && contains("Benchmark fix") && !contains("Protocol release"), "boundary filter");
      click("briefing-perspective-chips",{briefingPerspective:"ALL"});
      click("briefing-channel-chips",{briefingChannel:"arxiv"});
      for (const query of ["Alice", "Memory", "CMU/Context", "中文摘要", "方法改进"]) {
        el("briefing-search").handlers.input({target:{value:query}});
        assert(contains("Context paper"), "search missed " + query);
        if (query === "方法改进") assert(contains('<mark class="highlight-mark">方法改进</mark>'), "takeaway highlight");
      }
      el("briefing-search").handlers.input({target:{value:""}});
      click("briefing-channel-chips",{briefingChannel:"github"});
      click("briefing-perspective-chips",{briefingPerspective:"boundary"});
      click("briefing-date-chips",{briefingDate:"2026-12-16"});
      assert(briefingState.channel === "ALL" && briefingState.perspective === "ALL", "date must reset absent filters");
      assert(perspectiveChips.hidden && !perspectiveChips.innerHTML, "raw issue hides perspective bar");
      assert(contains("Old paper") && !contains("Context paper") && !contains("Harness 底座与协议"), "date/empty section filter");
      click("briefing-channel-chips",{briefingChannel:"arxiv"});
      click("briefing-date-chips",{briefingDate:"2026-12-17"});
      assert(briefingState.channel === "arxiv", "valid filter should survive date change");
      assert(contains("Context paper") && !contains("SDK release"), "preserved filter not applied");
      assert(before === JSON.stringify(DATA), "derived UI must not mutate data or schema");
      DATA.briefings[0].overview = ""; renderBriefings();
      assert(el("briefing-overview").innerHTML.endsWith("AI 精炼</div></div>"), "empty overview spacing");
      assert(!buildBriefingGuidePrompt(DATA.briefings[0].items[1]).includes("file:"), "unsafe prompt link");
      DATA.briefings[0].items[1].url = "javascript:alert(1)";
      assert(!renderBriefingCard(DATA.briefings[0].items[1], "").includes('href="javascript:'), "frontend javascript guard");
      assert(!buildBriefingGuidePrompt(DATA.briefings[0].items[1]).includes("javascript:"), "unsafe javascript prompt");
      const classifyCases = [
        [{channel:"github",feed_id:"BENCHMARKS"},"eval"], [{channel:"arxiv",feed_name:"EVAL corrections"},"eval"],
        [{channel:"x",tags:["SWE-bench","Harness"]},"eval"], [{channel:"arxiv",tags:["Harness","RSI"]},"research"],
        [{channel:"github"},"harness"], [{channel:"x",tags:["MCP"]},"harness"],
        [{channel:"x",tags:["Codex"]},"harness"], [{channel:"x",tags:["RSI"]},"harness"],
        [{channel:"x"},"community"], [{channel:"other"},"community"]
      ];
      classifyCases.forEach(([item,expected]) => assert(classifyBriefingSection(item) === expected, "classification priority"));
      assert(parseBriefingPerspective("prefix 【踩坑与边界】") === null, "perspective must be a prefix");
      ["GitHub", "github ·", "GitHub · GitHub", "GitHub · GitHub ·"].forEach(name =>
        assert(formatBriefingSourceName({feed_name:name,channel:"github"}) === "", "redundant source " + name));
      assert(formatBriefingSourceName({feed_name:"arXiv · Research",channel:"arxiv"}) === "Research", "arxiv prefix");
      assert(formatBriefingSourceName({feed_name:"X · @elonmusk",channel:"x"}) === "@elonmusk", "X prefix");
      assert(briefingChannelLabel("blog") === "Blog", "blog label");
      assert(formatBriefingSourceName({feed_name:"Blog · Anthropic · Engineering",channel:"blog"}) === "Anthropic · Engineering", "blog prefix");
      assert(briefingChannelLabel("telegram") === "Telegram", "telegram label");
      assert(formatBriefingSourceName({feed_name:"Telegram · @habr_ai",channel:"telegram"}) === "@habr_ai", "telegram prefix");
      const evil = renderBriefingCard({id:'x" onclick="bad()',channel:'<script>bad()</script>',feed_name:'<img src=x onerror=bad()>',
        author:'<script>bad()</script>',published_at:'<svg onload=bad()>',title:'<script>bad()</script>',
        takeaway:'【踩坑与边界】<script>bad()</script>',url:'javascript:bad()'}, "");
      assert(!evil.includes("<script>") && !evil.includes("<img") && !evil.includes("<svg") && !evil.includes('onclick="bad'), "XSS through card metadata");
      (async function(){
        await click("briefing-root",{briefingCopy:"paper"});
        assert(copied.includes("请结合我的 KnowTree") && copied.includes("https://example.org/paper"), "copy guide failed");
        DATA.briefings = []; renderBriefings();
        assert(contains("knowtree briefing fetch --save"), "first issue instructions missing");
        assert(perspectiveChips.hidden && !el("briefing-view-toggle").innerHTML && !el("briefing-source-status").innerHTML, "empty dashboard controls stale");
        print("jsc briefing OK");
      })();
    """, encoding="utf-8")
    result = subprocess.run([str(JSC_PATH), str(script)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "jsc briefing OK" in result.stdout


def test_briefing_compact_styles_and_controls() -> None:
    css = DASHBOARD_CSS
    date_rule = re.search(r"\.briefing-date-bar\s*\{([^}]*)\}", css).group(1)
    for rule in ("display: flex", "flex-wrap: nowrap", "overflow-x: auto", "scrollbar-width: thin"):
        assert rule in date_rule
    button_rule = re.search(r"\.briefing-date-bar \.btn\s*\{([^}]*)\}", css).group(1)
    assert "flex-shrink: 0" in button_rule and "white-space: nowrap" in button_rule
    assert '<div class="briefing-date-bar" id="briefing-date-chips"' in DASHBOARD_HTML
    assert ".briefing-status-list" not in css
    assert ".briefing-footer .briefing-meta" not in css
    for key, foreground, background in (("design", "#59a3c5", "#f4f9fc"), ("boundary", "#dca64a", "#fffaf0")):
        rule = re.search(r"\.briefing-takeaway\.perspective-" + key + r"\s*\{([^}]*)\}", css).group(1)
        assert foreground in rule and background in rule
    for removed in ("draft", "scar", "unmask"):
        assert f".perspective-{removed}" not in css
    mobile = css.split("@media (max-width: 768px)")[1].split("@media")[0]
    assert ".briefing-card-head { flex-direction: column;" in mobile
    assert ".briefing-toolbar .search-wrap { flex-basis: 100%;" in mobile
    assert ".briefing-view-toggle { max-width: 100%;" in mobile
    assert ".briefing-perspectives[hidden] { display: none; }" in css
    for required in (".btn-primary", ".btn-danger-ghost", ".feed-switch", ".probe-card",
                     ".briefing-head", "button:disabled"):
        assert required in css
    form_rule = re.search(r"\.feed-form\s*\{([^}]*)\}", css).group(1)
    assert "grid-template-columns: repeat(2, minmax(0, 1fr))" in form_rule
    assert 'id="briefing-server-actions" class="briefing-server-actions" hidden' in DASHBOARD_HTML
    assert '<div class="briefing-head"><h2>前沿简报</h2>' in DASHBOARD_HTML
    assert 'class="filter-chips feed-manager-channel-tabs" id="feed-manager-channel-tabs"' in DASHBOARD_HTML
    assert 'id="feed-manager-summary" class="feed-manager-summary"' in DASHBOARD_HTML
    assert 'id="feed-manager-search"' in DASHBOARD_HTML
    assert 'id="feed-manager-open">管理订阅源</button>' in DASHBOARD_HTML
    assert ".filter-chips .channel-tab.active" in css
    assert '.feed-form input:not([type="checkbox"])' in css
    assert 'class="channel-check-pill"' in DASHBOARD_JS
    assert 'class="probe-card ' in DASHBOARD_JS
    media = css.split("@media (max-width: 768px)")[1].split("@media")[0]
    for responsive in (".feed-form { grid-template-columns: 1fr;", ".feed-discovery-grid { grid-template-columns: 1fr;",
                       ".feed-list-head { flex-direction: column; align-items: stretch;", ".feed-search-input { width: 100%;"):
        assert responsive in media
    for element_id in ("briefing-channel-chips", "briefing-search", "briefing-view-toggle", "briefing-perspective-chips"):
        assert DASHBOARD_HTML.count(f'id="{element_id}"') == 1


def test_static_and_server_dashboard_modes_with_interactive_feed_manager_in_jsc(tmp_path: Path) -> None:
    if not JSC_PATH.is_file():
        import pytest
        pytest.skip("JavaScriptCore jsc is unavailable")
    from knowtree.dashboard.render import render_dashboard_html

    store = KnowTreeStore(tmp_path / "data")
    html_path, data = export_dashboard(store, tmp_path / "static.html", today="2026-12-21")
    static = html_path.read_text()
    assert "window.__KNOWTREE_SERVER__ = null;" in static
    assert 'id="briefing-server-actions" class="briefing-server-actions" hidden' in static
    server_html = render_dashboard_html(data, server_config={"token":"js-test-token", "apiBase":""})
    assert 'window.__KNOWTREE_SERVER__ = {"token":"js-test-token","apiBase":""};' in server_html
    assert "js-test-token" not in json.dumps(data)
    embedded, _ = _extract_and_validate_html(server_html)
    functions = "\n".join(load_dashboard_js_module(name) for name in (
        "00_core.js", "10_overview_tree.js", "20_leaf_drawer.js", "30_timeline_review.js",
        "40_briefing.js", "50_feed_manager.js", "90_bootstrap.js",
    ))
    script = tmp_path / "server_ui.js"
    script.write_text("const elements = {};\n" + """
      const calls = [];
      const listeners = {};
      let activeProbeId = "github-openai-codex-releases";
      const probeOutput = {dataset:{get feedProbe(){return activeProbeId;}},textContent:"",innerHTML:"",className:""};
      const modeButtons = [
        {dataset:{feedMode:"exact"},handlers:{},classList:{toggle(){}},addEventListener(name,fn){this.handlers[name]=fn}},
        {dataset:{feedMode:"discover"},handlers:{},classList:{toggle(){}},addEventListener(name,fn){this.handlers[name]=fn}}
      ];
      const window = {__KNOWTREE_SERVER__:{token:"js-test-token",apiBase:""}};
      const alerts = [];
      function alert(message) { alerts.push(message); }
      function confirm() { return true; }
      const document = {
        getElementById(id) {
          if (!elements[id]) elements[id] = {innerHTML:"",textContent:"",value:"",hidden:false,disabled:false,
            handlers:{},attrs:{},classList:{add(){},remove(){}},addEventListener(name,fn){this.handlers[name]=fn},setAttribute(k,v){this.attrs[k]=v}};
          return elements[id];
        },
        querySelectorAll(selector) {
          if (selector === "[data-feed-mode]") return modeButtons;
          if (selector === "[data-discovery-channel]:checked") return [{value:"github"},{value:"blog"}];
          if (selector === "[data-discovery-index]:checked") return [{dataset:{discoveryIndex:"0"}}];
          if (selector === "[data-feed-probe]") return [probeOutput];
          return [];
        },
        addEventListener(name,fn){listeners[name]=fn},
        querySelector(selector) {
          if (selector.includes("data-discovery-name")) return {value:"Edited candidate"};
          if (selector.includes("data-discovery-url")) return {value:"http://localhost:1200/github/discussion/openai/codex/answered"};
          if (selector.includes("data-discovery-limit")) return {value:"7"};
          return null;
        }
      };
      const elementsProxy = document.getElementById;
      const feedForm = {elements:{limit:{value:"10"},repo:{value:"openai/codex"},kind:{value:"releases"},state:{value:""},labels:{value:""}}};
      document.getElementById = function(id) { return id === "feed-exact-form" ? feedForm : elementsProxy.call(document,id); };
      const feed = {id:"github-openai-codex-releases",name:"<img src=x onerror=bad()>",channel:"github",url:"http://localhost:1200/github/discussion/openai/codex/answered",enabled:true,limit:10,tags:[]};
      const candidate = {feed:Object.assign({},feed,{id:"github-discovered",name:"<script>candidate</script>"}),reason:"<script>reason</script>",already_subscribed:false,
        probe:{ok:true,item_count:2,sample_titles:["<img src=x>"],needs_token:"",error:"",resolved_url:feed.url}};
      let jobPoll = 0;
      let refreshPoll = 0;
      async function fetch(url, options) {
        calls.push({url,options});
        if (url === "/api/feeds" && (!options || options.method === "GET")) return {ok:true,json:async()=>({feeds:[feed,Object.assign({},feed,{id:"github-disabled",name:"Disabled source",enabled:false,url:"http://localhost:1200/github/issue/other/repo/open"})],tokens:{has_github_token:false,has_twitter_token:true},health:{"github-openai-codex-releases":{consecutive_failures:3,last_error:"<script>down</script>"}}})};
        if (url === "/api/feeds/preview") {
          const failed = options.body.includes("github-disabled");
          const probe = failed
            ? {ok:false,item_count:0,sample_titles:["<img src=x>"],resolved_url:"",needs_token:"",error:"<script>offline</script>"}
            : {ok:true,item_count:2,sample_titles:["one","<script>two</script>"],resolved_url:feed.url,needs_token:"",error:""};
          return {ok:true,json:async()=>({ok:true,feed,already_subscribed:false,probe})};
        }
        if (url === "/api/feeds" && options.method === "POST") return {ok:true,json:async()=>({ok:true,added:[feed.id],skipped:[]})};
        if (url === "/api/feeds/" + feed.id && options.method === "DELETE") return {ok:false,json:async()=>({error:"feed is locked"})};
        if (url === "/api/feeds/discover") return {ok:true,json:async()=>({job_id:"discover-job"})};
        if (url === "/api/briefings/refresh") return {ok:true,json:async()=>({job_id:"refresh-job"})};
        if (url.startsWith("/api/jobs/")) {
          jobPoll++;
          const isDiscover = url.endsWith("discover-job");
          if (isDiscover) return {ok:true,json:async()=>({job:{status:"succeeded",progress:"完成",result:{summary:"<script>summary</script>",candidates:[candidate]}}})};
          refreshPoll++;
          const done = refreshPoll > 1;
          const meta = done
            ? {stage:"done",total:2,ok_count:1,fail_count:1,new_count:2,curated_count:1,elapsed_sec:8,mode:"curated"}
            : {stage:"fetch",completed:1,total:2,ok_count:1,fail_count:0,new_count:2,elapsed_sec:4,in_flight:["<script>slow</script>"]};
          return {ok:true,json:async()=>({job:{status:done?"succeeded":"running",progress:done?"完成":"正在处理",meta,result:{}}})};
        }
        if (url === "/api/dashboard") return {ok:true,json:async()=>({briefings:[],tree:[],timeline:[],stats:{},review_queue:{},meta:{}})};
        return {ok:true,json:async()=>({ok:true})};
      }
      const setTimeout = (callback) => { callback(); return 0; };
      function assert(ok, message) { if (!ok) throw Error(message); }
    """ + "elements[\"knowtree-data\"] = {textContent:" + json.dumps(json.dumps(embedded, ensure_ascii=False)) + "};\n" + functions + """
      (async function(){
        assert(!elements["briefing-server-actions"].hidden, "server actions should be visible in service mode");
        await loadFeedManager();
        const tabs = elements["feed-manager-channel-tabs"].innerHTML;
        for (const channel of ["GitHub", "arXiv", "X", "Blog", "Telegram"]) assert(tabs.includes(channel), "missing channel tab " + channel);
        assert(elements["feed-manager-token-hint"].innerHTML.includes("GITHUB_ACCESS_TOKEN"), "GitHub token hint missing");
        assert(elements["feed-manager-open"].textContent === "管理订阅源 (2)", "subscription count missing");
        assert(elements["feed-manager-summary"].textContent === "已启用 1 / 共 2 路订阅", "drawer subscription summary missing");
        assert(elements["feed-manager-list"].innerHTML.includes("feed-row is-disabled"), "disabled feed style missing");
        assert(tabs.includes("feed-health-dot"), "channel failure indicator missing");
        assert(elements["feed-manager-list"].innerHTML.includes("连续失败 3 次") &&
          elements["feed-manager-list"].innerHTML.includes("&lt;script&gt;down&lt;/script&gt;"), "feed failure badge or escaped error title missing");
        assert(elements["feed-manager-list"].innerHTML.includes('data-feed-pause="github-openai-codex-releases"'), "pause action missing");
        await elements["feed-manager-list"].handlers.click({target:{closest(selector){return selector === "[data-feed-pause]" ? {dataset:{feedPause:feed.id}} : null;}}});
        assert(calls.some(call => call.url === "/api/feeds/" + feed.id && call.options.method === "PATCH" &&
          JSON.parse(call.options.body).enabled === false), "pause did not disable feed through PATCH");
        elements["feed-manager-search"].value = "no matching source";
        elements["feed-manager-search"].handlers.input({target:elements["feed-manager-search"]});
        assert(elements["feed-manager-list"].innerHTML.includes("没有匹配的订阅源"), "feed quick search did not filter list");
        elements["feed-manager-search"].value = "";
        elements["feed-manager-search"].handlers.input({target:elements["feed-manager-search"]});
        assert(elements["feed-manager-list"].innerHTML.includes('title="http://localhost:1200/github/discussion/openai/codex/answered"'), "full URL tooltip missing");
        elements["feed-manager-search"].value = "disabled";
        elements["feed-manager-search"].handlers.input({target:elements["feed-manager-search"]});
        assert(elements["feed-manager-list"].innerHTML.includes("Disabled source") && !elements["feed-manager-list"].innerHTML.includes("OpenAI"), "search must match source name only");
        elements["feed-manager-search"].value = "answered";
        elements["feed-manager-search"].handlers.input({target:elements["feed-manager-search"]});
        assert(elements["feed-manager-list"].innerHTML.includes("github-openai-codex-releases") && !elements["feed-manager-list"].innerHTML.includes("github-disabled"), "search must match URL");
        elements["feed-manager-search"].value = "reset on category change";
        elements["feed-manager-search"].handlers.input({target:elements["feed-manager-search"]});
        elements["feed-manager-channel-tabs"].handlers.click({target:{closest(selector){return selector === "[data-feed-channel]" ? {dataset:{feedChannel:"arxiv"}} : null;}}});
        assert(feedManagerState.query === "" && elements["feed-manager-search"].value === "", "channel switch should clear quick search");
        elements["feed-manager-channel-tabs"].handlers.click({target:{closest(selector){return selector === "[data-feed-channel]" ? {dataset:{feedChannel:"github"}} : null;}}});
        feedManagerState.channel = "github"; renderExactForm();
        const originalForm = elements["feed-manager-exact"].innerHTML;
        modeButtons[1].handlers.click();
        assert(elements["feed-manager-exact"].hidden && !elements["feed-manager-discover"].hidden, "mode switch must only toggle panels");
        assert(elements["feed-manager-exact"].innerHTML === originalForm, "mode switch rebuilt exact form");
        modeButtons[0].handlers.click();
        assert(!elements["feed-manager-exact"].hidden && elements["feed-manager-discover"].hidden, "exact mode was not restored");
        window.__KNOWTREE_PREVIEWED_FEED__ = feed;
        elements["feed-add"] = {disabled:false};
        elements["feed-manager-exact"].handlers.input({target:{closest(selector){return selector === "#feed-exact-form" ? {} : null;}}});
        assert(window.__KNOWTREE_PREVIEWED_FEED__ === null && elements["feed-add"].disabled, "editing exact form must invalidate preview");
        const previewButton = elements["feed-preview"];
        await previewExactFeed();
        assert(!elements["feed-add"].disabled && elements["feed-preview-result"].innerHTML.includes("one"), "preview must show sample and enable add");
        assert(!elements["feed-preview-result"].innerHTML.includes("<script>two</script>"), "preview XSS not escaped");
        await addExactFeed();
        assert(calls.some(call => call.url === "/api/feeds" && call.options.headers["X-KnowTree-Token"] === "js-test-token"), "authenticated add request missing");
        assert(calls.find(call => call.url === "/api/feeds/preview").options.method === "POST", "preview route missing");
        modeButtons[1].handlers.click();
        elements["feed-discovery-query"] = {value:""};
        elements["feed-discovery-results"] = {innerHTML:""};
        document.getElementById("briefing-job-banner").hidden = true;
        elements["feed-discovery-query"].value = "MCP and agent tools";
        const discovery = await startDiscovery();
        const discoveryHtml = elements["feed-discovery-results"].innerHTML;
        assert(elements["briefing-job-banner"].innerHTML === "" && elements["briefing-job-banner"].hidden, "discovery progress leaked into main banner");
        assert(discoveryHtml.includes("MCP and agent tools") === false, "query must not be injected into discovery result");
        assert(discoveryHtml.includes("加入选中源") && discoveryHtml.includes("<script>candidate</script>") === false, "candidate escaped UI missing: " + discoveryHtml);
        assert(window.__KNOWTREE_DISCOVERY_CANDIDATES__.length === 1, "discovery candidates retained");
        renderRefreshJobBanner({status:"running",progress:"抓取",meta:{stage:"fetch",completed:1,total:2,
          ok_count:1,fail_count:0,new_count:1,elapsed_sec:2,in_flight:["<script>live</script>"]}}, false);
        assert(elements["briefing-job-banner"].innerHTML.includes("&lt;script&gt;live&lt;/script&gt;"), "in-flight source must be escaped");
        assert(elements["briefing-job-banner"].innerHTML.includes("width:50%"), "fetch progress bar width incorrect");
        assert(!elements["briefing-job-banner"].innerHTML.includes("<script>live</script>"), "banner XSS payload was not escaped");
        renderRefreshJobBanner({status:"running",progress:"精炼",meta:{stage:"curate",total:2,
          ok_count:2,fail_count:0,new_count:3,elapsed_sec:6,detail:"正在调用 Codex…"}}, false);
        assert(elements["briefing-job-banner"].innerHTML.includes("is-waiting"), "curate progress bar must use calm waiting style");
        assert(!elements["briefing-job-banner"].innerHTML.includes("width:0%"), "waiting bar must not be overridden by width:0%");
        assert(elements["briefing-job-banner"].innerHTML.includes("单次整批精炼"), "curate banner should explain single-batch mode honestly");
        renderRefreshJobBanner({status:"running",progress:"A & B"}, false);
        assert(elements["briefing-job-banner"].textContent === "A & B", "plain fallback must not double-escape");
        await elements["feed-discovery-add"].handlers.click();
        const batch = calls.filter(call => call.url === "/api/feeds" && call.options.method === "POST").slice(-1)[0];
        const batchBody = JSON.parse(batch.options.body);
        assert(batchBody.feeds[0].name === "Edited candidate" && batchBody.feeds[0].limit === 7, "editable candidate batch add missing");
        await elements["feed-manager-list"].handlers.click({target:{closest(selector){return selector === "[data-feed-probe-button]" ? {dataset:{feedProbeButton:feed.id}} : null;}}});
        assert(document.querySelectorAll("[data-feed-probe]")[0].innerHTML.includes("probe-card is-ok"), "row probe success card missing");
        assert(document.querySelectorAll("[data-feed-probe]")[0].innerHTML.includes("&lt;script&gt;two&lt;/script&gt;"), "row probe sample XSS was not escaped");
        activeProbeId = "github-disabled";
        await elements["feed-manager-list"].handlers.click({target:{closest(selector){return selector === "[data-feed-probe-button]" ? {dataset:{feedProbeButton:"github-disabled"}} : null;}}});
        assert(document.querySelectorAll("[data-feed-probe]")[0].className.includes("is-fail"), "row probe failure state missing");
        assert(document.querySelectorAll("[data-feed-probe]")[0].innerHTML.includes("&lt;script&gt;offline&lt;/script&gt;"), "probe failure XSS was not escaped");
        await elements["feed-manager-list"].handlers.click({target:{closest(selector){return selector === "[data-feed-delete]" ? {dataset:{feedDelete:feed.id}} : null;}}});
        assert(alerts.some(message => message.includes("删除失败")), "row deletion errors were not shown");
        await elements["briefing-refresh"].handlers.click({currentTarget:elements["briefing-refresh"]});
        assert(DATA.briefings.length === 0 && elements["briefing-refresh"].disabled === false, "refresh should reload and re-enable button");
        assert(jobPoll >= 3, "job polling did not run");
        const refreshBanner = elements["briefing-job-banner"];
        assert(!refreshBanner.hidden && refreshBanner.innerHTML.includes("is-done") && refreshBanner.innerHTML.includes("精炼入选 1 条"), "completed summary must remain visible");
        assert(refreshBanner.innerHTML.includes("正常 1 · 异常 1 · 新增 2 条 · 8s"), "summary stats missing");
        assert(refreshBanner.innerHTML.includes("data-job-banner-close"), "banner close control missing");
        refreshBanner.handlers.click({target:{closest(selector){return selector === "[data-job-banner-close]" ? {} : null;}}});
        assert(refreshBanner.hidden && refreshBanner.innerHTML === "", "close button must hide and clear the banner");
        assert(calls.every(call => !call.options || call.options.headers["X-KnowTree-Token"] === "js-test-token"), "request omitted session token");
        assert(JSON.stringify(DATA) === JSON.stringify({briefings:[],tree:[],timeline:[],stats:{},review_queue:{},meta:{}}), "dashboard reload assigned data");
        closeFeedManager();
        assert(elements["feed-manager-drawer"].attrs["aria-hidden"] === "true", "drawer did not close");
        print("jsc server feed manager OK");
      })().catch(error => print("SERVER_UI_ERROR " + error.stack));
    """, encoding="utf-8")
    result = subprocess.run([str(JSC_PATH), str(script)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "jsc server feed manager OK" in result.stdout


def test_promoted_leaf_timeline_click_and_drawer_history(tmp_path: Path) -> None:
    store = KnowTreeStore(tmp_path / "promoted")
    course = build_custom_course(
        course_id="promo_test",
        discipline="学习测试",
        name="学习界面测试",
        initial_rating=0,
        modules=[{"id": "retrieval", "name": "检索模块", "concepts": ["智能体 Harness"]}],
        origin=CourseOrigin.ADDED,
    )
    store.initialize_cold_start(
        user=UserProfile(education="研一", major="计算机"),
        courses=[course],
        today="2026-12-27",
    )
    base_path = "学习界面测试/检索模块/智能体 Harness"
    store.update_node(
        base_path,
        Signal.UNFAMILIAR,
        learned="围绕模型组织观测、工具与权限边界",
        today="2026-12-27",
        now_iso="2026-12-27T15:56:00+08:00",
    )
    # Adding a child promotes the leaf into a group and moves its state to `.../基础概念`.
    store.update_node(
        f"{base_path}/Pi Harness",
        Signal.UNFAMILIAR,
        learned="Pi coding agent 的运行时实现",
        today="2026-12-27",
        now_iso="2026-12-27T16:14:00+08:00",
    )
    # A subsequent update targeting the promoted group redirects to `.../基础概念`.
    store.update_node(
        base_path,
        Signal.APPLIED,
        today="2026-12-28",
        now_iso="2026-12-28T09:00:00+08:00",
    )

    _, data = export_dashboard(
        store,
        tmp_path / "dashboard.html",
        today="2026-12-28",
        now_iso="2026-12-28T10:00:00+08:00",
    )
    group = data["tree"][0]["courses"][0]["modules"][0]["children"][0]
    assert group["node_kind"] == "group"
    basic_leaf = next(ch for ch in group["children"] if ch["name"] == "基础概念")
    assert [h["timestamp"] for h in basic_leaf["history"]] == [
        "2026-12-27T15:56:00+08:00",
        "2026-12-28T09:00:00+08:00",
    ]

    if not JSC_PATH.exists():
        pytest.skip("JavaScriptCore not available")
    ui_functions = "\n".join(load_dashboard_js_module(name) for name in (
        "00_core.js", "20_leaf_drawer.js", "30_timeline_review.js",
    ))
    script_path = tmp_path / "promoted_ui.js"
    script_path.write_text(
        "const elements = {};\n" + """
        const document = {getElementById: id => elements[id] || (elements[id] = {
          innerHTML:"", textContent:"", attrs:{},
          classList:{add(){},remove(){}}, setAttribute(k,v){this.attrs[k]=v}
        })};
        const window = {__KNOWTREE_SERVER__:null};
        """ + "elements['knowtree-data'] = {textContent:" + json.dumps(json.dumps(data, ensure_ascii=False)) + "};\n" + ui_functions + """
        renderTimeline();
        const timelineHtml = elements["timeline-root"].innerHTML;
        const expectedAttr = 'role="button" tabindex="0" style="cursor:pointer" data-leaf-path="学习界面测试/检索模块/智能体 Harness/基础概念"';
        if (!timelineHtml.includes(expectedAttr)) {
          throw new Error("promoted pre-migration timeline row is not clickable: " + timelineHtml);
        }
        const prePromoRow = timelineHtml.split("15:56")[0];
        if (!prePromoRow.includes(expectedAttr)) {
          throw new Error("15:56 row missing promoted data-leaf-path");
        }
        openLeafDrawer("学习界面测试/检索模块/智能体 Harness");
        if (elements["drawer-title"].textContent !== "基础概念") {
          throw new Error("drawer failed to resolve promoted leaf title: " + elements["drawer-title"].textContent);
        }
        const drawerHtml = elements["drawer-body"].innerHTML;
        if (!drawerHtml.includes("2026-12-27 15:56") || !drawerHtml.includes("2026-12-28 09:00")) {
          throw new Error("drawer history missing pre- or post-promotion entry");
        }
        print("jsc promoted leaf UI OK");
        """,
        encoding="utf-8",
    )
    proc = subprocess.run([str(JSC_PATH), str(script_path)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "jsc promoted leaf UI OK" in proc.stdout
