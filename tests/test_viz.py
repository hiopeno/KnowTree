"""Phase 5 unit and integration tests for `knowtree.viz` and `knowtree export-viz`.

Covers Chapter 6 and Chapter 8 (Phase 5) acceptance criteria:
- Empty store export (zero crashes, valid HTML/JSON)
- Rich mixed dataset (`full` + `a2`, solid measured vs dashed prior-only L3,
  leaf history trajectories, review queue, XSS/script-breakout safety)
- Large dataset stress test (15+ courses, 100+ measured leaves, 200+ changelog entries)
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
from knowtree.models import (
    CeilingMode,
    Signal,
    UserProfile,
)
from knowtree.storage import KnowTreeStore
from knowtree.templates import (
    CS_FOUNDATION_TEMPLATES,
    build_cold_start_course,
    find_template,
)
from knowtree.viz import build_dashboard_data, export_dashboard, render_dashboard_html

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

    # Zero external CDN or stylesheet dependencies
    assert parser.external_refs == [], f"Unexpected external refs: {parser.external_refs}"
    assert parser.data_json is not None, "Missing embedded #knowtree-data JSON script"
    assert len(parser.inline_js_blocks) == 1, "Expected 1 inline dashboard JS block"

    # Unescape `\/` (standard valid JSON) and parse strictly
    embedded = json.loads(parser.data_json)
    _assert_no_floats(embedded)

    # Verify inline JS parses cleanly with JavaScriptCore when running on macOS
    if JSC_PATH.exists():
        js_code = parser.inline_js_blocks[0]
        # `new Function(...)` compiles syntax without executing DOM calls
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
        assert Path(cli_payload["output"]) == out_html.resolve()
        assert out_html.exists()

        html = out_html.read_text(encoding="utf-8")
        embedded, _ = _extract_and_validate_html(html)

        assert embedded["stats"]["discipline_count"] == 0
        assert embedded["stats"]["course_count"] == 0
        assert embedded["stats"]["measured_leaf_count"] == 0
        assert embedded["stats"]["average_mastery"] == 0
        assert embedded["stats"]["today_changes"] == 0
        assert embedded["stats"]["review_due_count"] == 0
        assert embedded["tree"] == []
        assert embedded["daily_trend"] == []
        assert embedded["timeline"] == []


# ---------------------------------------------------------------------------
# 2. Rich Mixed Features, 4 Views, Prior-vs-Measured & XSS Safety
# ---------------------------------------------------------------------------


class TestRichDashboardFeatures:
    def test_four_views_dual_modes_leaf_history_and_xss_escaping(
        self,
        tmp_path: Path,
    ) -> None:
        store = KnowTreeStore(tmp_path / "kt")
        os_tpl = find_template("cs_os")
        assert os_tpl is not None
        store.initialize_cold_start(
            user=UserProfile(
                education="研究生一年级",
                major="计算机科学与技术",
                focus_topics=["大模型架构", "Agent Harness"],
            ),
            courses=[build_cold_start_course(os_tpl, 60)],
            today="2026-12-01",
            now_iso="2026-12-01T10:00:00+08:00",
        )
        store.add_course(
            discipline="前沿科研专题",
            name="大模型架构",
            initial_rating=0,
            modules=["注意力优化与 KV Cache", "位置编码"],
            course_id="topic_llm_arch",
            ceiling_mode=CeilingMode.A2,
            today="2026-12-01",
            now_iso="2026-12-01T10:05:00+08:00",
        )

        # Cold-start leaf with XSS payload in note (tests safe script escaping!)
        evil_note = "曾混淆 </script><script>alert('xss')</script> 与条件变量"
        store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.MISCONCEPTION,
            note=evil_note,
            today="2026-12-01",
            now_iso="2026-12-01T14:00:00+08:00",
        )
        store.update_node(
            "操作系统/并发与同步/锁/lost wakeup",
            Signal.APPLIED,
            today="2026-12-02",
            now_iso="2026-12-02T14:00:00+08:00",
        )

        # A2 leaf ready for unlock on 2026-12-12: Day 1 (0->10), Day 2 (10->20), Day 3 (20->30, stage 3 needs 2 days -> Dec 5)
        store.update_node(
            "大模型架构/注意力优化与 KV Cache/PagedAttention",
            Signal.APPLIED,
            today="2026-12-01",
            now_iso="2026-12-01T15:00:00+08:00",
        )
        store.update_node(
            "大模型架构/注意力优化与 KV Cache/PagedAttention",
            Signal.APPLIED,
            today="2026-12-02",
            now_iso="2026-12-02T15:00:00+08:00",
        )
        store.update_node(
            "大模型架构/注意力优化与 KV Cache/PagedAttention",
            Signal.APPLIED,
            today="2026-12-03",
            now_iso="2026-12-03T15:00:00+08:00",
        )

        # Today's update on 2026-12-12
        store.update_node(
            "大模型架构/位置编码/RoPE",
            Signal.APPLIED,
            today="2026-12-12",
            now_iso="2026-12-12T09:30:00+08:00",
        )

        out_path, data = export_dashboard(
            store,
            tmp_path / "dashboard.html",
            stale_days=5,
            today="2026-12-12",
            now_iso="2026-12-12T12:00:00+08:00",
        )
        html = out_path.read_text(encoding="utf-8")

        # Raw unescaped </script> must NOT appear inside the JSON block
        assert "</script><script>alert" not in html

        embedded, _ = _extract_and_validate_html(html)
        assert embedded == data

        # Verify all 4 views + 6-tier CSS + dashed prior-only styling + A2 progress grid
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
            "stage-grid",
            "冷启动置顶 100",
            "A2 遗忘曲线",
            "较为了解",
            "掌握",
        ):
            assert marker in html, f"Dashboard HTML missing marker: {marker!r}"
        assert "比较熟悉" not in html
        assert "非常熟悉" not in html

        # Stats verification
        s = embedded["stats"]
        assert s["discipline_count"] == 2
        assert s["course_count"] == 2
        assert s["measured_leaf_count"] == 3
        assert s["today_changes"] == 1  # RoPE on 2026-12-12
        assert s["a2_ready_count"] == 1  # PagedAttention
        assert s["weak_stale_count"] == 2  # lost wakeup (20, Dec 2) & PagedAttention (30, Dec 3)

        # Verify solid ("已实测") vs dashed ("估算") module metadata in tree
        cs_disc = next(d for d in embedded["tree"] if d["name"] == "计算机核心专业课")
        os_node = cs_disc["courses"][0]
        conc_mod = next(m for m in os_node["modules"] if m["id"] == "concurrency")
        fs_mod = next(m for m in os_node["modules"] if m["id"] == "file_system")
        assert conc_mod["is_prior_only"] is False
        assert conc_mod["measured_leaf_count"] == 1
        assert fs_mod["is_prior_only"] is True
        assert fs_mod["measured_leaf_count"] == 0

        # Verify leaf trajectory & intact note after round-trip JSON parsing
        lw_leaf = conc_mod["children"][0]["children"][0]
        assert lw_leaf["name"] == "lost wakeup"
        assert lw_leaf["mastery"] == 20
        assert lw_leaf["ceiling_mode"] == "full"
        assert lw_leaf["notes"] == [evil_note]
        assert len(lw_leaf["history"]) == 2
        assert [h["after"] for h in lw_leaf["history"]] == [10, 20]

        # Verify A2 leaf cooldown metadata
        ai_disc = next(d for d in embedded["tree"] if d["name"] == "前沿科研专题")
        llm_node = ai_disc["courses"][0]
        attn_mod = next(m for m in llm_node["modules"] if m["name"] == "注意力优化与 KV Cache")
        paged_leaf = attn_mod["children"][0]
        assert paged_leaf["ceiling_mode"] == "a2"
        assert paged_leaf["stage"] == 3
        assert paged_leaf["ceiling"] == 30
        assert paged_leaf["cooldown_ready"] is True
        assert paged_leaf["days_until_eligible"] == 0

        # Verify review queue separates A2 ready & misconception/weak leaves
        rq = embedded["review_queue"]
        assert [i["name"] for i in rq["a2_ready"]] == ["PagedAttention"]
        assert any(i["name"] == "lost wakeup" for i in rq["misconception_leaves"])


# ---------------------------------------------------------------------------
# 3. Large Dataset Stress Test (15 Courses + 100 Leaves + 200+ Changelog Entries)
# ---------------------------------------------------------------------------


class TestLargeDatasetExport:
    def test_large_dataset_15_courses_100_leaves_200_logs(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "kt_large"
        store = KnowTreeStore(data_dir)
        ratings = [0, 10, 30, 60, 90]
        courses = [
            build_cold_start_course(tpl, ratings[idx % len(ratings)])
            for idx, tpl in enumerate(CS_FOUNDATION_TEMPLATES)
        ]
        assert len(courses) == 15

        start_day = date(2026, 11, 1)
        store.initialize_cold_start(
            user=UserProfile(
                education="研究生一年级",
                major="计算机科学与技术",
                focus_topics=["大模型架构", "Agent Harness"],
            ),
            courses=courses,
            today=start_day,
            now_iso="2026-11-01T08:00:00+08:00",
        )

        # Create 100 distinct leaves across the 15 courses and generate 200+ update logs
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

        # Second pass of 105 follow-up events across later days -> total > 220 changelog entries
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
        snapshot_day = "2026-12-05"
        code, out_text, err = _run_cli(
            [
                "export-viz",
                "--data-dir",
                str(data_dir),
                "--output",
                str(out_html),
                "--date",
                snapshot_day,
            ]
        )
        assert code == 0, err
        assert "已导出本地可视化看板" in out_text
        assert out_html.exists()

        html = out_html.read_text(encoding="utf-8")
        embedded, _ = _extract_and_validate_html(html)

        assert embedded["stats"]["course_count"] == 15
        assert embedded["stats"]["measured_leaf_count"] == 100
        assert sum(embedded["stats"]["tier_distribution"].values()) == 100

        total_timeline_entries = sum(len(d["entries"]) for d in embedded["timeline"])
        # 15 init + 100 first-pass + 105 second-pass = 220 entries
        assert total_timeline_entries == 220
        assert len(embedded["daily_trend"]) >= 25
        # Verify HTML has no lingering template placeholder
        assert "__KNOWTREE_DATA_JSON__" not in html
        assert re.search(r"<title>KnowTree", html) is not None
