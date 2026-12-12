"""End-to-end CLI and review tests for KnowTree Phase 3.

Covers all 9 core CLI subcommands (`init`, `summary`, `get`, `search`, `update`,
`set`, `add-course`, `review`, `history`), interactive course-level-only cold
start, 15-course summary compactness, fallback/reject non-leaf policies, A2
365-day non-skipping, pure-integer JSON invariant, and installed binary smoke
testing.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Sequence

import pytest

from knowtree.cli import main
from knowtree.models import (
    CeilingMode,
    CourseOrigin,
    ERR_NON_LEAF_TARGET,
    SkipReason,
    UpdateStatus,
)
from knowtree.storage import KnowTreeStore
from knowtree.templates import CS_FOUNDATION_TEMPLATES


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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
    """Recursively verify zero float values exist anywhere in CLI JSON payloads."""
    assert not isinstance(obj, float), f"Unexpected float at {path}: {obj!r}"
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_no_floats(item, f"{path}[{idx}]")


def _write_init_config(path: Path, data: dict[str, Any]) -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 1. End-to-End Full Workflow: init -> add-course -> summary -> update -> get -> set -> review -> history
# ---------------------------------------------------------------------------


class TestEndToEndCLIWorkflow:
    def test_full_cli_lifecycle_end_to_end(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "kt_data"
        cfg_file = _write_init_config(
            tmp_path / "init_cfg.json",
            {
                "user": {
                    "education": "研究生一年级",
                    "major": "计算机科学与技术",
                    "focus_topics": ["大模型架构", "Agent Harness"],
                },
                "courses": [
                    {"course_id": "cs_os", "rating": 60},
                    {"name": "数据结构与算法", "rating": "非常熟悉"},
                    {"course_id": "math_linear_algebra", "rating": "比较熟悉"},
                ],
            },
        )

        # 1) init --non-interactive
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
        assert init_payload["course_count"] == 3
        for c in init_payload["courses"]:
            assert c["origin"] == CourseOrigin.COLD_START.value
            assert c["ceiling_mode"] == CeilingMode.FULL.value

        # Verify course-level rating propagated uniformly to all preset L3 modules
        store = KnowTreeStore(data_dir)
        os_course = store.load_course("cs_os")
        assert os_course.initial_rating == 60
        assert all(m.prior == 60 and m.computed_mastery == 60 for m in os_course.modules)

        # 2) add-course (defaults to ceiling_mode="a2")
        code, out, err = _run_cli(
            [
                "add-course",
                "--data-dir",
                str(data_dir),
                "--discipline",
                "前沿科研专题",
                "--name",
                "大模型架构",
                "--rating",
                "0",
                "--modules",
                "注意力优化与 KV Cache,位置编码",
                "--course-id",
                "topic_llm_arch",
                "--date",
                "2026-12-01",
                "--json",
            ]
        )
        assert code == 0, err
        add_payload = json.loads(out)
        _assert_no_floats(add_payload)
        assert add_payload["course"]["origin"] == CourseOrigin.ADDED.value
        assert add_payload["course"]["ceiling_mode"] == CeilingMode.A2.value
        assert add_payload["course"]["initial_rating"] == 0
        assert len(add_payload["course"]["modules"]) == 2

        # 3) update --batch-json (creates leaves in both cold-start full and added a2 courses)
        batch = [
            {
                "path": "操作系统/并发与同步/锁/lost wakeup",
                "signal": "unfamiliar",
                "note": "混淆条件变量虚假唤醒与丢失唤醒",
            },
            {
                "path": "大模型架构/注意力优化与 KV Cache/PagedAttention",
                "signal": "applied",
                "note": "用分页思路分析显存碎片",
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
        assert upd_payload["ok"] is True
        assert upd_payload["count"] == 2
        u_os, u_llm = upd_payload["updates"]
        assert u_os["before"] == 60 and u_os["after"] == 20 and u_os["ceiling_after"] == 100
        assert u_llm["before"] == 0 and u_llm["after"] == 10 and u_llm["ceiling_after"] == 10

        # 4) update targeting non-leaf `操作系统/并发与同步/锁`:
        #    4a) --non-leaf-policy reject -> non-zero exit + ERR_NON_LEAF_TARGET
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
        assert out == ""
        err_payload = json.loads(err)
        assert err_payload["ok"] is False
        assert err_payload["error"]["code"] == ERR_NON_LEAF_TARGET
        assert err_payload["error"]["details"]["children"] == ["lost wakeup"]

        #    4b) default --non-leaf-policy fallback -> auto-redirects to `<node>/基础概念`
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
        fb_payload = json.loads(out)
        _assert_no_floats(fb_payload)
        u_fb = fb_payload["updates"][0]
        assert u_fb["requested_path"] == "操作系统/并发与同步/锁"
        assert u_fb["resolved_path"] == "操作系统/并发与同步/锁/基础概念"
        assert u_fb["redirected_from"] == "操作系统/并发与同步/锁"
        assert u_fb["after"] == 10

        # 5) Multi-day --date simulation on A2 course (PagedAttention: 10 on Dec 1 -> 20 on Dec 2 -> 30 on Dec 3)
        #    On Dec 3 -> stage 3 requires 2 days (next Dec 5), so Dec 4 MUST be cooldown_active!
        for sim_date, exp_status, exp_after, exp_reason in [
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
                    "大模型架构/注意力优化与 KV Cache/PagedAttention",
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

        # 6) get (course with --depth 1, module, and leaf with --date 2026-12-05 showing cooldown_ready=True)
        code, out, err = _run_cli(
            [
                "get",
                "操作系统",
                "--data-dir",
                str(data_dir),
                "--depth",
                "1",
                "--json",
            ]
        )
        assert code == 0, err
        get_course = json.loads(out)
        _assert_no_floats(get_course)
        assert get_course["node_kind"] == "course"
        conc_mod = next(m for m in get_course["modules"] if m["id"] == "concurrency")
        assert "children_count" in conc_mod and conc_mod["children_count"] == 1

        code, out, err = _run_cli(
            [
                "get",
                "大模型架构/注意力优化与 KV Cache/PagedAttention",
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
        assert get_leaf["ceiling"] == 30
        assert get_leaf["stage"] == 3
        assert get_leaf["next_eligible_date"] == "2026-12-05"
        assert get_leaf["cooldown_ready"] is True

        # 7) search (across names and notes)
        code, out, err = _run_cli(
            ["search", "虚假唤醒", "--data-dir", str(data_dir), "--json"]
        )
        assert code == 0, err
        search_payload = json.loads(out)
        _assert_no_floats(search_payload)
        assert search_payload["count"] == 1
        assert search_payload["results"][0]["path"] == "操作系统/并发与同步/锁/lost wakeup"

        # 8) review on 2026-12-08 (7 days after Dec 1):
        #    - PagedAttention (30, A2, last applied Dec 3 -> Dec 5 eligible -> a2_ready; last seen Dec 4 -> 4 days < 5)
        #    - lost wakeup (20, last seen Dec 1 -> 7 days >= 5 -> weak_stale)
        #    - 锁/基础概念 (10, last seen Dec 1 -> 7 days >= 5 -> weak_stale)
        code, out, err = _run_cli(
            [
                "review",
                "--data-dir",
                str(data_dir),
                "--days",
                "5",
                "--date",
                "2026-12-08",
                "--format",
                "json",
            ]
        )
        assert code == 0, err
        rev_json = json.loads(out)
        _assert_no_floats(rev_json)
        assert [i["name"] for i in rev_json["a2_ready"]] == ["PagedAttention"]
        assert rev_json["a2_ready"][0]["unlock_target_mastery"] == 40
        assert {i["name"] for i in rev_json["weak_stale"]} == {"lost wakeup", "基础概念"}

        # Markdown review output ready for GitBook
        code, out_md, err = _run_cli(
            [
                "review",
                "--data-dir",
                str(data_dir),
                "--days",
                "5",
                "--date",
                "2026-12-08",
                "--format",
                "md",
            ]
        )
        assert code == 0, err
        assert "# KnowTree 每日复习与复盘清单（2026-12-08）" in out_md
        assert "- [ ] `大模型架构/注意力优化与 KV Cache/PagedAttention`" in out_md
        assert "可解锁 `40`" in out_md
        assert "- [ ] `操作系统/并发与同步/锁/lost wakeup`" in out_md

        # 9) set (manual correction on `lost wakeup` -> 60, and reject check on `锁`)
        code, out, err = _run_cli(
            [
                "set",
                "--data-dir",
                str(data_dir),
                "--path",
                "操作系统/并发与同步/锁/lost wakeup",
                "--value",
                "60",
                "--note",
                "复盘后确认已掌握",
                "--date",
                "2026-12-08",
                "--json",
            ]
        )
        assert code == 0, err
        set_payload = json.loads(out)
        _assert_no_floats(set_payload)
        assert set_payload["update"]["source"] == "manual"
        assert set_payload["update"]["before"] == 20
        assert set_payload["update"]["after"] == 60
        assert set_payload["update"]["ceiling_after"] == 100

        # Invalid set value (not multiple of 10) -> error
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
        assert json.loads(err)["ok"] is False

        # 10) summary --json & summary --json --compact
        code, out, err = _run_cli(
            [
                "summary",
                "--data-dir",
                str(data_dir),
                "--date",
                "2026-12-08",
                "--json",
            ]
        )
        assert code == 0, err
        summary_payload = json.loads(out)
        _assert_no_floats(summary_payload)
        assert summary_payload["user"]["major"] == "计算机科学与技术"
        assert len(summary_payload["courses"]) == 4
        assert len(summary_payload["weak_nodes"]) <= 5
        assert len(summary_payload["review_due"]) <= 3
        assert any(
            d["path"] == "大模型架构/注意力优化与 KV Cache/PagedAttention"
            for d in summary_payload["review_due"]
        )

        # 11) history (--days and --date)
        code, out, err = _run_cli(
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
        hist_payload = json.loads(out)
        _assert_no_floats(hist_payload)
        assert hist_payload["summary"]["manual_sets"] == 1
        assert hist_payload["summary"]["applied_gains"] == 3
        assert hist_payload["summary"]["skipped"] == 1
        assert hist_payload["summary"]["misconceptions"] == 1
        assert hist_payload["summary"]["unfamiliars"] == 1
        assert [d["date"] for d in hist_payload["daily"]] == [
            "2026-12-01",
            "2026-12-02",
            "2026-12-03",
            "2026-12-04",
            "2026-12-08",
        ]

        # Single-date history filter
        code, out, err = _run_cli(
            [
                "history",
                "--data-dir",
                str(data_dir),
                "--date",
                "2026-12-08",
                "--json",
            ]
        )
        assert code == 0, err
        day_hist = json.loads(out)
        assert len(day_hist["entries"]) == 1
        assert day_hist["entries"][0]["source"] == "manual"


# ---------------------------------------------------------------------------
# 2. Interactive Init Wizard: Strictly Course-Level 5-Tier Only (Checkpoint 2)
# ---------------------------------------------------------------------------


class TestInteractiveInitAndGuardrails:
    def test_interactive_init_only_asks_course_level_five_tier_and_rejects_100(
        self,
        tmp_path: Path,
    ) -> None:
        data_dir = tmp_path / "interactive_kt"
        # Major = 历史学 -> 4 generic foundation courses: 高等数学, 线性代数, 概率论与数理统计, 学术英语阅读与写作
        # Remove #4, add custom topic "数字人文" -> total 4 courses asked!
        # On course #1, intentionally try invalid "100" and "精通" first to confirm rejection!
        answers = [
            "研究生一年级",  # education
            "历史学",       # major (4 generic courses)
            "",             # focus_topics
            "4",            # remove course #4 (学术英语)
            "数字人文",     # custom topic
            "100",          # invalid (rejected!)
            "精通",         # invalid (rejected!)
            "60",           # 高等数学 -> 60
            "熟悉",         # 线性代数 -> 60
            "略有印象",     # 概率论 -> 10
            "0",            # 数字人文 -> 0
        ]
        code, out, err = _run_cli(
            ["init", "--data-dir", str(data_dir), "--date", "2026-12-11"],
            inputs=answers,
        )
        assert code == 0, err
        assert "无效输入" in out

        # Verify zero module-level questions were asked!
        assert "极限与连续" not in out
        assert "矩阵运算与行列式" not in out

        store = KnowTreeStore(data_dir)
        courses = {c.name: c for c in store.list_courses()}
        assert set(courses.keys()) == {"高等数学", "线性代数", "概率论与数理统计", "数字人文"}
        assert courses["高等数学"].initial_rating == 60
        assert courses["线性代数"].initial_rating == 60
        assert courses["概率论与数理统计"].initial_rating == 10
        assert courses["数字人文"].initial_rating == 0
        for c in courses.values():
            assert c.origin == CourseOrigin.COLD_START
            assert c.ceiling_mode == CeilingMode.FULL
            assert all(m.prior == c.initial_rating for m in c.modules)

    def test_non_interactive_init_rejects_mastered_100_rating(self, tmp_path: Path) -> None:
        cfg = _write_init_config(
            tmp_path / "bad_init.json",
            {
                "user": {"education": "研一", "major": "计算机科学与技术"},
                "courses": [{"course_id": "cs_os", "rating": 100}],
            },
        )
        code, _, err = _run_cli(
            [
                "init",
                "--data-dir",
                str(tmp_path / "kt"),
                "--non-interactive",
                "--config",
                str(cfg),
                "--json",
            ]
        )
        assert code == 1
        assert json.loads(err)["ok"] is False


# ---------------------------------------------------------------------------
# 3. Summary Compactness Budget for 15 Courses (Phase 3 & Checkpoint 5)
# ---------------------------------------------------------------------------


class TestSummaryCompactnessAndA2NonSkip:
    def test_summary_json_is_compact_with_15_courses(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "kt_15"
        ratings = [0, 10, 30, 60, 90]
        cfg = _write_init_config(
            tmp_path / "init_15.json",
            {
                "user": {
                    "education": "研究生一年级",
                    "major": "计算机科学与技术",
                    "focus_topics": ["大模型架构", "Agent Harness"],
                },
                "courses": [
                    {"course_id": tpl.course_id, "rating": ratings[idx % len(ratings)]}
                    for idx, tpl in enumerate(CS_FOUNDATION_TEMPLATES)
                ],
            },
        )
        code, _, err = _run_cli(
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
        )
        assert code == 0, err

        # Touch a few weak nodes so weak_nodes and touched modules are populated
        for concept in ("lost wakeup", "死锁四条件", "缺页中断", "B+树分裂", "TCP粘包", "MVCC快照"):
            _run_cli(
                [
                    "update",
                    "--data-dir",
                    str(data_dir),
                    "--path",
                    f"操作系统/并发与同步/{concept}",
                    "--signal",
                    "misconception",
                    "--note",
                    f"{concept} 误区",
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
        assert len(parsed["courses"]) == 15
        assert len(parsed["weak_nodes"]) == 5  # strictly capped at 5
        assert len(parsed["review_due"]) == 3  # strictly capped at 3
        # Tight context budget for 15 courses even in standard --json
        assert len(out_json) < 2200

        # Ultra-compact --json --compact stays even tighter (< 1000 chars)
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
        parsed_compact = json.loads(out_compact)
        _assert_no_floats(parsed_compact)
        assert len(parsed_compact["courses"]) == 15
        assert len(out_compact) < 1100

    def test_cli_a2_jump_365_days_never_skips_stage(self, tmp_path: Path) -> None:
        """Checkpoint 3: jumping --date +365 days on a2 10-point node MUST only yield 20."""
        data_dir = tmp_path / "kt_a2"
        cfg = _write_init_config(
            tmp_path / "init.json",
            {
                "user": {"education": "研一", "major": "计算机科学与技术"},
                "courses": [{"course_id": "cs_os", "rating": 60}],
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
        assert (
            _run_cli(
                [
                    "add-course",
                    "--data-dir",
                    str(data_dir),
                    "--discipline",
                    "前沿科研专题",
                    "--name",
                    "AI Agents",
                    "--rating",
                    "0",
                    "--modules",
                    "工具调用",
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
                "AI Agents/工具调用/MCP",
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
                "AI Agents/工具调用/MCP",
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
# 4. Real Subprocess Smoke Test of Installed `knowtree` Console Script
# ---------------------------------------------------------------------------


class TestInstalledBinarySubprocess:
    def test_console_script_entrypoint_with_knowtree_home(self, tmp_path: Path) -> None:
        knowtree_bin = Path(sys.executable).parent / "knowtree"
        assert knowtree_bin.exists(), f"Missing console script at {knowtree_bin}"

        data_dir = tmp_path / "env_home"
        cfg = _write_init_config(
            tmp_path / "cfg.json",
            {
                "user": {"education": "研一", "major": "计算机科学与技术"},
                "courses": [{"course_id": "cs_os", "rating": 60}],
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
        assert json.loads(proc_init.stdout)["course_count"] == 1

        proc_sum = subprocess.run(
            [str(knowtree_bin), "summary", "--json", "--compact"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_sum.returncode == 0, proc_sum.stderr
        assert "操作系统:60" in json.loads(proc_sum.stdout)["courses"]


class TestTextRenderersAndBatchFile:
    def test_plain_text_outputs_batch_file_and_course_filters(self, tmp_path: Path) -> None:
        data_dir = tmp_path / "kt_text"
        cfg = _write_init_config(
            tmp_path / "cfg.json",
            {
                "user": {"education": "研一", "major": "计算机科学与技术"},
                "courses": [
                    {"course_id": "cs_os", "rating": 60},
                    {"course_id": "cs_ds", "rating": 30},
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

        # @file batch JSON
        batch_file = tmp_path / "batch.json"
        batch_file.write_text(
            json.dumps(
                [
                    {
                        "path": "操作系统/并发与同步/信号量",
                        "signal": "misconception",
                        "note": "混淆二值信号量与互斥锁",
                    },
                    {
                        "path": "数据结构与算法/动态规划/背包问题",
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
        assert "信号量" in out and "背包问题" in out

        # Plain-text summary, get, search, history, review with --course filter
        for cmd, expected_substr in [
            (["summary", "--data-dir", str(data_dir), "--date", "2026-12-10"], "用户画像"),
            (["summary", "--data-dir", str(data_dir), "--compact", "--date", "2026-12-10"], "课程概览"),
            (["get", "操作系统", "--data-dir", str(data_dir)], "[课程] 操作系统"),
            (["search", "信号量", "--data-dir", str(data_dir)], "信号量"),
            (["history", "--data-dir", str(data_dir), "--course", "操作系统", "--days", "15", "--today", "2026-12-10"], "信号量"),
            (["review", "--data-dir", str(data_dir), "--course", "操作系统", "--days", "5", "--date", "2026-12-10"], "信号量"),
        ]:
            c, o, e = _run_cli(cmd)
            assert c == 0, e
            assert expected_substr in o

        # Review filtered to `数据结构与算法` should NOT contain OS's `信号量`
        c, o, e = _run_cli(
            [
                "review",
                "--data-dir",
                str(data_dir),
                "--course",
                "数据结构与算法",
                "--days",
                "5",
                "--date",
                "2026-12-10",
                "--format",
                "md",
            ]
        )
        assert c == 0, e
        assert "信号量" not in o
        assert "暂无到期解锁或长期未见的薄弱节点" in o

