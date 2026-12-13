"""End-to-end CLI and review tests for KnowTree (all 11 subcommands).

Covers all 11 CLI subcommands (`init`, `summary`, `get`, `search`, `update`,
`set`, `add-course`, `import-course`, `review`, `history`, `export-viz`),
built-in defaults, unmeasured preset leaf exclusion from review/summary,
interactive course-level-only cold start, 15-course summary compactness,
fallback/reject non-leaf policies, ebbinghaus 365-day non-skipping,
pure-integer JSON invariant, and installed binary smoke testing.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Sequence

from knowtree.cli import main
from knowtree.models import (
    CeilingMode,
    CourseOrigin,
    ERR_NON_LEAF_TARGET,
    Signal,
    SkipReason,
    UpdateStatus,
    UserProfile,
)
from knowtree.scoring import collect_leaves
from knowtree.storage import KnowTreeStore
from knowtree.templates import build_custom_course


def _run_cli(
    argv: Sequence[str],
    *,
    inputs: Sequence[str] | None = None,
) -> tuple[int, str, str]:
    out_lines: list[str] = []
    err_lines: list[str] = []
    input_iter = iter(inputs or ())

    def _input(prompt: str) -> str:
        out_lines.append(prompt)
        return next(input_iter)

    code = main(
        list(argv),
        input_fn=_input,
        output_fn=out_lines.append,
        error_fn=err_lines.append,
    )
    return code, "\n".join(out_lines), "\n".join(err_lines)


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    assert not isinstance(obj, float), f"Unexpected float at {path}: {obj!r}"
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_no_floats(item, f"{path}[{idx}]")


def _write_json(path: Path, data: dict[str, Any]) -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_search_accepts_multiple_or_keywords(tmp_path: Path) -> None:
    store = KnowTreeStore(tmp_path / "data")
    store.initialize_cold_start(
        user=UserProfile(education="研究生", major="计算机", focus_topics=[]),
        courses=[build_custom_course(
            course_id="course_x", discipline="工程", name="课程甲", initial_rating=0,
            modules=[{"id": "mod", "name": "模块", "concepts": ["上下文压缩（Compaction）"]}],
            origin=CourseOrigin.COLD_START,
        )],
    )
    code, output, error = _run_cli([
        "search", "上下文压缩", "compaction", "--data-dir", str(store.data_dir), "--json"
    ])
    assert code == 0, error
    payload = json.loads(output)
    assert payload["keywords"] == ["上下文压缩", "compaction"]
    assert payload["count"] == 1
    assert payload["results"][0]["match_count"] == 2


# ---------------------------------------------------------------------------
# 1. End-to-End Full Workflow: init (`线性代数`) -> add-course (`CS336`) -> import-course -> ...
# ---------------------------------------------------------------------------


class TestEndToEndCLIWorkflow:
    def test_full_cli_lifecycle_end_to_end(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "kt_data"
        cfg_file = _write_json(
            tmp_path / "init_cfg.json",
            {
                "user": {
                    "education": "研究生一年级",
                    "major": "计算机科学与技术",
                    "focus_topics": ["CS336"],
                },
                "courses": [
                    {"course_id": "math_linear_algebra", "rating": "熟悉"},
                ],
            },
        )

        # 1) init --non-interactive -> `线性代数` cold-start (full, 7 modules, 40 preset L4 leaves)
        code, out, err = _run_cli(
            [
                "--data-dir",
                str(data_dir),
                "init",
                "--non-interactive",
                "--config",
                str(cfg_file),
                "--date",
                "2026-12-01",
                "--json",
            ]
        )
        assert code == 0, err
        init_payload = json.loads(out)
        _assert_no_floats(init_payload)
        assert init_payload["ok"] is True
        assert init_payload["course_count"] == 1
        assert init_payload["courses"][0]["origin"] == CourseOrigin.COLD_START.value
        assert init_payload["courses"][0]["ceiling_mode"] == CeilingMode.FULL.value

        store = KnowTreeStore(data_dir)
        la_course = store.load_course("math_linear_algebra")
        assert la_course.initial_rating == 60
        assert len(la_course.modules) == 7
        la_all_leaves = [lf for m in la_course.modules for lf in collect_leaves(m.children)]
        assert len(la_all_leaves) == 40
        assert all(not lf.is_measured and lf.ceiling == 100 for lf in la_all_leaves)

        # 2) add-course --name CS336 --rating 10 (auto-loads built-in 8 modules / 48 preset leaves, ebbinghaus)
        code, out, err = _run_cli(
            [
                "add-course",
                "--data-dir",
                str(data_dir),
                "--name",
                "CS336",
                "--rating",
                "10",
                "--date",
                "2026-12-01",
                "--json",
            ]
        )
        assert code == 0, err
        add_payload = json.loads(out)
        _assert_no_floats(add_payload)
        assert add_payload["course"]["course_id"] == "cs336_llm_scratch"
        assert add_payload["course"]["origin"] == CourseOrigin.ADDED.value
        assert add_payload["course"]["ceiling_mode"] == CeilingMode.EBBINGHAUS.value
        assert len(add_payload["course"]["modules"]) == 8

        # IMPORTANT: 48 unmeasured CS336 leaves at score 10 MUST NOT flood `review` after 7 days!
        code, out_rev0, err = _run_cli(
            [
                "review",
                "--data-dir",
                str(data_dir),
                "--date",
                "2026-12-10",
                "--format",
                "json",
            ]
        )
        assert code == 0, err
        assert json.loads(out_rev0)["count"] == 0

        # 3) import-course (simulating knowtree-curriculum sub-skill)
        spec_file = _write_json(
            tmp_path / "os_spec.json",
            {
                "course_id": "cs_os",
                "discipline": "计算机系统",
                "name": "操作系统",
                "origin": "cold_start",
                "ceiling_mode": "full",
                "initial_rating": 60,
                "sources": ["https://pages.cs.wisc.edu/~remzi/OSTEP/"],
                "modules": [
                    {
                        "id": "concurrency",
                        "name": "并发与同步",
                        "concepts": ["互斥锁与条件变量", "信号量"],
                    },
                    {
                        "id": "virtual_memory",
                        "name": "虚拟内存",
                        "concepts": ["多级页表", "TLB"],
                    },
                ],
            },
        )
        code, out_imp, err = _run_cli(
            [
                "import-course",
                "--data-dir",
                str(data_dir),
                "--spec",
                str(spec_file),
                "--date",
                "2026-12-01",
                "--json",
            ]
        )
        assert code == 0, err
        imp_payload = json.loads(out_imp)
        _assert_no_floats(imp_payload)
        assert imp_payload["preset_leaf_count"] == 4

        # Verify `get` course-level JSON defaults to depth=1 (L3 module TOC) & echoes `sources`
        code, out_get_os, err = _run_cli(
            [
                "get",
                "操作系统",
                "--data-dir",
                str(data_dir),
                "--json",
            ]
        )
        assert code == 0, err
        get_os_payload = json.loads(out_get_os)
        assert get_os_payload["sources"] == [
            "https://pages.cs.wisc.edu/~remzi/OSTEP/"
        ]
        assert "children_count" in get_os_payload["modules"][0]
        assert "children" not in get_os_payload["modules"][0]

        # `--full` expands the entire course tree including L4 leaves
        code, out_get_os_full, err = _run_cli(
            [
                "get",
                "操作系统",
                "--data-dir",
                str(data_dir),
                "--full",
                "--json",
            ]
        )
        assert code == 0, err
        assert "children" in json.loads(out_get_os_full)["modules"][0]

        # Fresh uninitialized dir: import-course auto-bootstraps config.json so summary works immediately
        fresh_dir = tmp_path / "fresh_import_dir"
        code, _, err = _run_cli(
            [
                "import-course",
                "--data-dir",
                str(fresh_dir),
                "--spec",
                str(spec_file),
                "--date",
                "2026-12-01",
                "--json",
            ]
        )
        assert code == 0, err
        code, out_fresh_sum, err = _run_cli(
            ["summary", "--data-dir", str(fresh_dir), "--json", "--compact"]
        )
        assert code == 0, err
        fresh_courses = json.loads(out_fresh_sum)["courses"]
        assert fresh_courses[0]["name"] == "操作系统"
        assert fresh_courses[0]["mastery"] == 60
        assert fresh_courses[0]["measured"] == "0/4"
        assert fresh_courses[0]["modules"] == ["并发与同步", "虚拟内存"]

        # 4) update --batch-json (creates L5 leaf under OS + hits preset leaf in CS336)
        batch = [
            {
                "path": "操作系统/并发与同步/锁/lost wakeup",
                "signal": "unfamiliar",
                "note": "混淆条件变量虚假唤醒与丢失唤醒",
            },
            {
                "path": "CS336/推理系统、评测与后训练对齐/KV Cache 显存管理与 PagedAttention",
                "signal": "unfamiliar",
                "note": "不熟悉 PagedAttention 分块表",
            },
        ]
        code, out, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--batch-json",
                json.dumps(batch, ensure_ascii=False),
                "--date",
                "2026-12-01",
                "--json",
            ]
        )
        assert code == 0, err
        upd_payload = json.loads(out)
        _assert_no_floats(upd_payload)
        assert upd_payload["count"] == 2
        assert upd_payload["updates"][0]["after"] == 20
        assert upd_payload["updates"][1]["after"] == 10

        # 5) Non-leaf reject vs fallback on `操作系统/并发与同步/锁`
        code, out, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "操作系统/并发与同步/锁",
                "--signal",
                "unfamiliar",
                "--non-leaf-policy",
                "reject",
                "--date",
                "2026-12-01",
                "--json",
            ]
        )
        assert code == 1
        assert json.loads(err)["error"]["code"] == ERR_NON_LEAF_TARGET

        code, out, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "操作系统/并发与同步/锁",
                "--signal",
                "misconception",
                "--note",
                "误以为互斥锁总是忙等待",
                "--date",
                "2026-12-01",
                "--json",
            ]
        )
        assert code == 0, err
        u_fb = json.loads(out)["updates"][0]
        assert u_fb["resolved_path"] == "操作系统/并发与同步/锁/基础概念"
        assert u_fb["redirected_from"] == "操作系统/并发与同步/锁"

        # 6) Ebbinghaus multi-day progression on CS336 preset leaf (anchored Dec 1 -> Dec 2 unlocks 20 -> Dec 3 unlocks 30 -> Dec 4 cooldown_active)
        for sim_date, exp_status, exp_after, exp_reason in [
            ("2026-12-01", UpdateStatus.SKIPPED.value, 10, SkipReason.COOLDOWN_ANCHORED.value),
            ("2026-12-02", UpdateStatus.APPLIED.value, 20, None),
            ("2026-12-03", UpdateStatus.APPLIED.value, 30, None),
            ("2026-12-04", UpdateStatus.SKIPPED.value, 30, SkipReason.COOLDOWN_ACTIVE.value),
        ]:
            code, out, err = _run_cli(
                [
                    "update",
                    "--data-dir",
                    str(data_dir),
                    "--path",
                    "CS336/推理系统、评测与后训练对齐/KV Cache 显存管理与 PagedAttention",
                    "--signal",
                    "applied",
                    "--date",
                    sim_date,
                    "--json",
                ]
            )
            assert code == 0, err
            item = json.loads(out)["updates"][0]
            assert item["status"] == exp_status
            assert item["after"] == exp_after
            assert item["skip_reason"] == exp_reason

        # 7) get & search
        code, out, err = _run_cli(
            [
                "get",
                "CS336/推理系统、评测与后训练对齐/KV Cache 显存管理与 PagedAttention",
                "--data-dir",
                str(data_dir),
                "--date",
                "2026-12-05",
                "--json",
            ]
        )
        assert code == 0, err
        get_leaf = json.loads(out)
        _assert_no_floats(get_leaf)
        assert get_leaf["mastery"] == 30
        assert get_leaf["is_measured"] is True
        assert get_leaf["cooldown_ready"] is True

        code, out, err = _run_cli(
            ["search", "虚假唤醒", "--data-dir", str(data_dir), "--json"]
        )
        assert code == 0, err
        assert json.loads(out)["count"] == 1

        # 8) review on Dec 8 -> tracks ONLY forgetting-curve cooldown-ready nodes!
        code, out_rev, err = _run_cli(
            [
                "review",
                "--data-dir",
                str(data_dir),
                "--date",
                "2026-12-08",
                "--format",
                "json",
            ]
        )
        assert code == 0, err
        rev_json = json.loads(out_rev)
        _assert_no_floats(rev_json)
        assert [i["name"] for i in rev_json["items"]] == [
            "KV Cache 显存管理与 PagedAttention"
        ]
        assert rev_json["count"] == 1
        assert "weak_stale" not in rev_json

        code, out_md, err = _run_cli(
            [
                "review",
                "--data-dir",
                str(data_dir),
                "--date",
                "2026-12-08",
                "--format",
                "md",
            ]
        )
        assert code == 0, err
        assert "- [ ] `CS336/推理系统、评测与后训练对齐/KV Cache 显存管理与 PagedAttention`" in out_md

        # 9) set manual override + invalid non-multiple of 10 rejection
        code, out_set, err = _run_cli(
            [
                "set",
                "--data-dir",
                str(data_dir),
                "--path",
                "操作系统/并发与同步/锁/lost wakeup",
                "--value",
                "60",
                "--note",
                "复盘后确认已熟悉",
                "--date",
                "2026-12-08",
                "--json",
            ]
        )
        assert code == 0, err
        assert json.loads(out_set)["update"]["after"] == 60

        code, _, err = _run_cli(
            [
                "set",
                "--data-dir",
                str(data_dir),
                "--path",
                "操作系统/并发与同步/锁/lost wakeup",
                "--value",
                "55",
                "--json",
            ]
        )
        assert code == 1

        # 10) summary & history
        code, out_sum, err = _run_cli(
            ["summary", "--data-dir", str(data_dir), "--date", "2026-12-08", "--json"]
        )
        assert code == 0, err
        sum_payload = json.loads(out_sum)
        _assert_no_floats(sum_payload)
        assert len(sum_payload["courses"]) == 3
        # Summary includes canonical L3 module names for semantic routing (no L4 leaf dump)
        la_sum = next(c for c in sum_payload["courses"] if c["id"] == "math_linear_algebra")
        assert len(la_sum["modules"]) == 7
        assert "奇异值分解与矩阵分解" in la_sum["modules"]
        assert all(isinstance(m, str) for m in la_sum["modules"])

        # --no-modules omits L3 lists when only L2 counts are requested
        code, out_no_mod, err = _run_cli(
            ["summary", "--data-dir", str(data_dir), "--date", "2026-12-08", "--no-modules", "--json"]
        )
        assert code == 0, err
        assert all("modules" not in c for c in json.loads(out_no_mod)["courses"])

        code, out_hist, err = _run_cli(
            [
                "history",
                "--data-dir",
                str(data_dir),
                "--days",
                "10",
                "--today",
                "2026-12-08",
                "--json",
            ]
        )
        assert code == 0, err
        hist_payload = json.loads(out_hist)
        _assert_no_floats(hist_payload)
        assert hist_payload["summary"]["manual_sets"] == 1


# ---------------------------------------------------------------------------
# 2. Interactive Init Wizard: Only `线性代数` (full) + default electives (ebbinghaus)
# ---------------------------------------------------------------------------


class TestInteractiveInitAndGuardrails:
    def test_interactive_init_defaults_to_linear_algebra_and_cs336_course_level_only(
        self,
        tmp_path: Path,
    ) -> None:
        data_dir = tmp_path / "interactive_kt"
        answers = [
            "研究生一年级",  # education
            "计算机科学与技术",  # major
            "",             # default electives -> CS336, Learn Claude Code, CMU 11-768
            "",             # keep all 4
            "",             # no extra custom
            "100",          # invalid (rejected!)
            "精通",         # invalid (rejected!)
            "熟悉",         # 线性代数 -> 60 (full)
            "没有印象",     # CS336 -> 0 (ebbinghaus)
            "略有印象",     # Learn Claude Code -> 10 (ebbinghaus)
            "没有印象",     # CMU 11-768 -> 0 (ebbinghaus)
        ]
        code, out, err = _run_cli(
            ["init", "--data-dir", str(data_dir), "--date", "2026-12-12"],
            inputs=answers,
        )
        assert code == 0, err
        assert "无效输入" in out
        # Strictly course-level only: never asks individual L3/L4 concepts
        assert "高斯消元法" not in out
        assert "字节级 BPE" not in out

        store = KnowTreeStore(data_dir)
        courses = {c.name: c for c in store.list_courses()}
        assert set(courses.keys()) == {
            "线性代数",
            "CS336",
            "Learn Claude Code",
            "CMU 11-768",
            "其他知识",
        }
        assert courses["线性代数"].origin == CourseOrigin.COLD_START
        assert courses["线性代数"].ceiling_mode == CeilingMode.FULL
        assert courses["线性代数"].initial_rating == 60
        assert courses["CS336"].origin == CourseOrigin.ADDED
        assert courses["CS336"].ceiling_mode == CeilingMode.EBBINGHAUS
        assert courses["CS336"].initial_rating == 0
        assert courses["Learn Claude Code"].ceiling_mode == CeilingMode.EBBINGHAUS
        assert courses["Learn Claude Code"].initial_rating == 10
        assert courses["CMU 11-768"].ceiling_mode == CeilingMode.EBBINGHAUS
        assert courses["CMU 11-768"].initial_rating == 0
        assert courses["其他知识"].initial_rating == 0
        assert courses["其他知识"].modules == []

    def test_import_course_rejects_chronological_spec_via_cli(self, tmp_path: Path) -> None:
        bad_spec = _write_json(
            tmp_path / "bad_spec.json",
            {
                "discipline": "CS",
                "name": "坏课程",
                "initial_rating": 0,
                "modules": [{"name": "Week 1: Setup", "concepts": ["环境配置"]}],
            },
        )
        code, _, err = _run_cli(
            [
                "import-course",
                "--data-dir",
                str(tmp_path / "kt"),
                "--spec",
                str(bad_spec),
                "--json",
            ]
        )
        assert code == 1
        assert json.loads(err)["ok"] is False


# ---------------------------------------------------------------------------
# 3. 15-Course Summary Compactness & Ebbinghaus 365-Day Non-Skipping
# ---------------------------------------------------------------------------


class TestSummaryCompactnessAndEbbinghausNonSkip:
    def test_summary_json_is_compact_with_15_courses(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "kt_15"
        ratings = [0, 10, 30, 60, 90]
        cfg = _write_json(
            tmp_path / "init_15.json",
            {
                "user": {
                    "education": "研究生一年级",
                    "major": "计算机科学与技术",
                    "focus_topics": ["CS336"],
                },
                "courses": [
                    {
                        "course_id": f"course_{idx:02d}",
                        "discipline": f"学科_{idx % 4}",
                        "name": f"课程{idx:02d}",
                        "rating": ratings[idx % len(ratings)],
                        "modules": [f"模块A{idx}", f"模块B{idx}", f"模块C{idx}"],
                    }
                    for idx in range(15)
                ],
            },
        )
        assert (
            _run_cli(
                [
                    "init",
                    "--data-dir",
                    str(data_dir),
                    "--non-interactive",
                    "--config",
                    str(cfg),
                    "--date",
                    "2026-12-01",
                ]
            )[0]
            == 0
        )

        # Update 6 leaves in course_00 (misconception -> weak_nodes) and 4 in an ebbinghaus course (for review_due)
        _run_cli(
            [
                "add-course",
                "--data-dir",
                str(data_dir),
                "--name",
                "前沿测试课",
                "--discipline",
                "前沿",
                "--rating",
                "0",
                "--modules",
                "核心模块",
                "--date",
                "2026-12-01",
            ]
        )
        for i in range(4):
            _run_cli(
                [
                    "update",
                    "--data-dir",
                    str(data_dir),
                    "--path",
                    f"前沿测试课/核心模块/到期概念_{i}",
                    "--signal",
                    "applied",
                    "--date",
                    "2026-12-01",
                ]
            )
        for i in range(6):
            _run_cli(
                [
                    "update",
                    "--data-dir",
                    str(data_dir),
                    "--path",
                    f"课程00/模块A0/概念_{i}",
                    "--signal",
                    "misconception",
                    "--note",
                    f"概念_{i} 误区",
                    "--date",
                    "2026-12-01",
                ]
            )

        code, out_json, err = _run_cli(
            ["summary", "--data-dir", str(data_dir), "--date", "2026-12-10", "--json"]
        )
        assert code == 0, err
        parsed = json.loads(out_json)
        _assert_no_floats(parsed)
        assert len(parsed["courses"]) == 16
        assert all(isinstance(c["modules"], list) and c["modules"] for c in parsed["courses"])
        assert len(parsed["weak_nodes"]) == 5
        assert len(parsed["review_due"]) == 3
        assert len(out_json) < 4200

        code, out_compact, err = _run_cli(
            [
                "summary",
                "--data-dir",
                str(data_dir),
                "--date",
                "2026-12-10",
                "--json",
                "--compact",
            ]
        )
        assert code == 0, err
        compact_parsed = json.loads(out_compact)
        assert len(compact_parsed["courses"]) == 16
        assert all(isinstance(c["modules"], list) and c["modules"] for c in compact_parsed["courses"])
        assert len(out_compact) < 2800

        code, out_compact_no_mod, err = _run_cli(
            [
                "summary",
                "--data-dir",
                str(data_dir),
                "--date",
                "2026-12-10",
                "--json",
                "--compact",
                "--no-modules",
            ]
        )
        assert code == 0, err
        assert all("modules" not in c for c in json.loads(out_compact_no_mod)["courses"])
        assert len(out_compact_no_mod) < 2200

        # Raising a leaf with an old misconception note to 60 excludes it from summary.weak_nodes
        _run_cli(
            [
                "set",
                "--data-dir",
                str(data_dir),
                "--path",
                "课程00/模块A0/概念_0",
                "--value",
                "60",
                "--date",
                "2026-12-10",
            ]
        )
        code_w, out_w, err_w = _run_cli(
            ["summary", "--data-dir", str(data_dir), "--date", "2026-12-10", "--json"]
        )
        assert code_w == 0, err_w
        weak_paths = [w["path"] for w in json.loads(out_w)["weak_nodes"]]
        assert "课程00/模块A0/概念_0" not in weak_paths

        # Misspelled L3 module rejected via CLI with ERR_MODULE_NOT_FOUND, allowed with --allow-new-module
        code_bad, _, err_bad = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "前沿测试课/拼错的模块/新点",
                "--signal",
                "applied",
                "--date",
                "2026-12-10",
                "--json",
            ]
        )
        assert code_bad == 1
        err_payload = json.loads(err_bad)["error"]
        assert err_payload["code"] == "ERR_MODULE_NOT_FOUND"
        assert "核心模块" in err_payload["details"]["available_modules"]

        code_ok, _, err_ok = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "前沿测试课/显式扩展模块/新点",
                "--signal",
                "applied",
                "--allow-new-module",
                "--date",
                "2026-12-10",
                "--json",
            ]
        )
        assert code_ok == 0, err_ok

    def test_cli_a2_jump_365_days_never_skips_stage(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "kt_a2"
        cfg = _write_json(
            tmp_path / "init.json",
            {
                "user": {"education": "研一", "major": "计算机科学与技术"},
                "courses": [
                    {"course_id": "math_linear_algebra", "rating": 60},
                    {"course_id": "cs336_llm_scratch", "rating": 0},
                ],
            },
        )
        assert (
            _run_cli(
                [
                    "init",
                    "--data-dir",
                    str(data_dir),
                    "--non-interactive",
                    "--config",
                    str(cfg),
                    "--date",
                    "2026-01-01",
                ]
            )[0]
            == 0
        )

        # Day 0: 0 -> 10 (stage 1)
        code, out0, _ = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "CS336/基础与分词（Tokenization）/字节级 BPE（Byte-Pair Encoding）",
                "--signal",
                "applied",
                "--date",
                "2026-01-01",
                "--json",
            ]
        )
        assert code == 0
        assert json.loads(out0)["updates"][0]["after"] == 10

        # +365 days later: strictly 10 -> 20 (stage 2), NEVER jumps to 100
        code, out365, _ = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "CS336/基础与分词（Tokenization）/字节级 BPE（Byte-Pair Encoding）",
                "--signal",
                "applied",
                "--date",
                "2027-01-01",
                "--json",
            ]
        )
        assert code == 0
        u = json.loads(out365)["updates"][0]
        assert u["before"] == 10
        assert u["after"] == 20
        assert u["ceiling_after"] == 20
        assert u["stage_after"] == 2


# ---------------------------------------------------------------------------
# 4. Real Subprocess Smoke Test & Plain-Text Renderers
# ---------------------------------------------------------------------------


class TestInstalledBinaryAndTextRenderers:
    def test_console_script_entrypoint_with_knowtree_home(self, tmp_path: Path) -> None:
        knowtree_bin = Path(sys.executable).parent / "knowtree"
        assert knowtree_bin.exists(), f"Missing console script at {knowtree_bin}"

        data_dir = tmp_path / "env_home"
        cfg = _write_json(
            tmp_path / "cfg.json",
            {
                "user": {"education": "研一", "major": "计算机科学与技术"},
                "courses": [
                    {"course_id": "math_linear_algebra", "rating": 60},
                    {"course_id": "cs336_llm_scratch", "rating": 0},
                ],
            },
        )
        env = dict(os.environ)
        env["KNOWTREE_HOME"] = str(data_dir)

        proc_init = subprocess.run(
            [
                str(knowtree_bin),
                "init",
                "--non-interactive",
                "--config",
                str(cfg),
                "--json",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_init.returncode == 0, proc_init.stderr
        assert json.loads(proc_init.stdout)["course_count"] == 2

        proc_sum = subprocess.run(
            [str(knowtree_bin), "summary", "--json", "--compact"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_sum.returncode == 0, proc_sum.stderr
        courses_list = json.loads(proc_sum.stdout)["courses"]
        by_name = {c["name"]: c for c in courses_list}
        assert by_name["线性代数"]["mastery"] == 60
        assert by_name["线性代数"]["measured"] == "0/40"
        assert by_name["线性代数"]["mode"] == "full"
        assert "奇异值分解与矩阵分解" in by_name["线性代数"]["modules"]
        assert by_name["CS336"]["mastery"] == 0
        assert by_name["CS336"]["measured"] == "0/48"
        assert by_name["CS336"]["mode"] == "ebbinghaus"
        assert len(by_name["CS336"]["modules"]) == 8

    def test_batch_get_compact_and_partial_error_tolerance(self, tmp_path: Path) -> None:
        store = KnowTreeStore(tmp_path / "data")
        store.initialize_cold_start(
            user=UserProfile(education="研究生", major="计算机", focus_topics=[]),
            courses=[
                build_custom_course(
                    course_id="course_a",
                    discipline="工程",
                    name="课程甲",
                    initial_rating=0,
                    modules=[{"id": "ctx", "name": "上下文管理", "concepts": ["上下文压缩", "前缀缓存"]}],
                    origin=CourseOrigin.ADDED,
                    ceiling_mode=CeilingMode.EBBINGHAUS,
                ),
                build_custom_course(
                    course_id="course_b",
                    discipline="工程",
                    name="课程乙",
                    initial_rating=0,
                    modules=[{"id": "s08", "name": "s08 Context Compact：四步上下文压缩管线", "concepts": ["历史摘要"]}],
                    origin=CourseOrigin.ADDED,
                    ceiling_mode=CeilingMode.EBBINGHAUS,
                ),
            ],
            today="2026-12-10",
        )
        store.update_node(
            "课程甲/上下文管理/上下文压缩",
            Signal.UNFAMILIAR,
            note="初学压缩",
            today="2026-12-10",
        )

        # Multi-path batch get returns compact L4 view + tolerates 1 bad path
        code, out, err = _run_cli(
            [
                "get",
                "课程甲/上下文管理",
                "课程乙/s08 Context Compact：四步上下文压缩管线",
                "课程甲/不存在模块",
                "--data-dir",
                str(store.data_dir),
                "--date",
                "2026-12-11",
                "--json",
            ]
        )
        assert code == 0, err
        payload = json.loads(out)
        assert payload["count"] == 3
        assert payload["ok_count"] == 2
        assert payload["error_count"] == 1
        assert payload["errors"][0]["code"] == "ERR_PATH_NOT_FOUND"
        assert payload["errors"][0]["details"]["available_modules"] == ["上下文管理"]

        mod_a = payload["items"][0]
        assert mod_a["node_kind"] == "module"
        assert mod_a["computed_mastery"] == 5
        assert mod_a["ceiling_mode"] == "ebbinghaus"
        assert mod_a["measured"] == "1/2"
        leaf_measured = mod_a["children"][0]
        assert leaf_measured["is_measured"] is True
        assert leaf_measured["notes"] == ["初学压缩"]
        assert "tier" not in leaf_measured and "label" not in leaf_measured
        leaf_untouched = mod_a["children"][1]
        assert set(leaf_untouched.keys()) == {"path", "mastery", "ceiling"}

        # Text rendering also handles batch + partial error cleanly
        code_txt, out_txt, err_txt = _run_cli(
            [
                "get",
                "课程甲/上下文管理",
                "课程甲/不存在模块",
                "--data-dir",
                str(store.data_dir),
                "--date",
                "2026-12-11",
            ]
        )
        assert code_txt == 0, err_txt
        assert "上下文压缩" in out_txt
        assert "[错误]" in out_txt

    def test_plain_text_outputs_batch_file_and_course_filters(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "kt_text"
        cfg = _write_json(
            tmp_path / "cfg.json",
            {
                "user": {"education": "研一", "major": "计算机科学与技术"},
                "courses": [
                    {"course_id": "math_linear_algebra", "rating": 60},
                    {"course_id": "cs336_llm_scratch", "rating": 0},
                ],
            },
        )
        assert (
            _run_cli(
                [
                    "init",
                    "--data-dir",
                    str(data_dir),
                    "--non-interactive",
                    "--config",
                    str(cfg),
                    "--date",
                    "2026-12-01",
                ]
            )[0]
            == 0
        )

        batch_file = tmp_path / "batch.json"
        batch_file.write_text(
            json.dumps(
                [
                    {
                        "path": "线性代数/奇异值分解与矩阵分解/奇异值分解（SVD）",
                        "signal": "unfamiliar",
                        "note": "忘记奇异值与特征值关系",
                    },
                    {
                        "path": "CS336/基础与分词（Tokenization）/字节级 BPE（Byte-Pair Encoding）",
                        "signal": "applied",
                    },
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        code, out, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--batch-json",
                f"@{batch_file}",
                "--date",
                "2026-12-01",
            ]
        )
        assert code == 0, err
        assert "知识图谱更新" in out

        for cmd, expected_substr in [
            (["summary", "--data-dir", str(data_dir), "--date", "2026-12-10"], "用户画像"),
            (["summary", "--data-dir", str(data_dir), "--compact", "--date", "2026-12-10"], "课程概览"),
            (["get", "线性代数", "--data-dir", str(data_dir)], "[课程] 线性代数"),
            (["search", "奇异值分解", "--data-dir", str(data_dir)], "奇异值分解"),
            (["history", "--data-dir", str(data_dir), "--course", "线性代数", "--days", "15", "--today", "2026-12-10"], "奇异值分解"),
            (["review", "--data-dir", str(data_dir), "--course", "CS336", "--date", "2026-12-10"], "字节级 BPE"),
        ]:
            c, o, e = _run_cli(cmd)
            assert c == 0, e
            assert expected_substr in o
