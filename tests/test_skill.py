"""Skill contract compliance, README mounting docs, and 5-scenario dialogue smoke tests."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Sequence

from knowtree.cli import main
from knowtree.core.models import ChangeSource, CourseOrigin, Signal, SkipReason, UpdateStatus, UserProfile
from knowtree.core.storage import KnowTreeStore
from knowtree.core.templates import build_course_from_template, find_template

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_MD = REPO_ROOT / "skill" / "knowtree-learning" / "SKILL.md"
CURRICULUM_SKILL_MD = REPO_ROOT / "skill" / "knowtree-curriculum" / "SKILL.md"
README_MD = REPO_ROOT / "README.md"
SETUP_FOR_AI_MD = REPO_ROOT / "SETUP_FOR_AI.md"


def _initialize_learning_store(data_dir: Path) -> None:
    store = KnowTreeStore(data_dir)
    store.initialize_cold_start(
        user=UserProfile(education="研究生一年级", major="计算机科学与技术", focus_topics=["CS336"]),
        courses=[build_course_from_template(find_template("线性代数"), 60),
                 build_course_from_template(find_template("CS336"), 0)],
        today="2026-12-12",
    )


def _run_cli(argv: Sequence[str]) -> tuple[int, str, str]:
    out: list[str] = []
    err: list[str] = []
    code = main(list(argv), output_fn=out.append, error_fn=err.append)
    return code, "\n".join(out), "\n".join(err)


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    assert lines and lines[0].strip() == "---", "SKILL.md must start with YAML frontmatter"
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    assert end_idx is not None, "SKILL.md frontmatter missing closing ---"

    fm_lines = lines[1:end_idx]
    fm: dict[str, str] = {}
    current_key: str | None = None
    for raw in fm_lines:
        if re.match(r"^[a-zA-Z0-9_-]+\s*:", raw):
            key, val = raw.split(":", 1)
            key = key.strip()
            val = val.strip()
            if val in {">-", "|", ">", "|-"}:
                fm[key] = ""
                current_key = key
            else:
                fm[key] = val.strip("\"'")
                current_key = key
        elif current_key is not None and raw.startswith(" "):
            fm[current_key] = (fm[current_key] + " " + raw.strip()).strip()
    body = "\n".join(lines[end_idx + 1 :])
    return fm, body


# ---------------------------------------------------------------------------
# 1. SKILL.md, knowtree-curriculum/SKILL.md & README.md Contract Compliance
# ---------------------------------------------------------------------------


class TestSkillDocumentContract:
    def test_learning_skill_frontmatter_and_line_budget(self) -> None:
        assert SKILL_MD.exists(), f"Missing {SKILL_MD}"
        text = SKILL_MD.read_text(encoding="utf-8")
        line_count = len(text.splitlines())
        assert 80 <= line_count <= 120, f"Expected 80..120 lines, got {line_count}"

        fm, body = _parse_frontmatter(text)
        assert fm.get("name") == "knowtree-learning"
        assert fm.get("description") and len(fm["description"]) >= 40
        assert "knowtree" in fm["description"]

        required_tokens = [
            "LLM Classifies, Python Computes",
            "Step 1",
            "Step 2",
            "Step 3",
            "Step 4",
            "Step 5",
            "misconception",
            "unfamiliar",
            "exposed",
            "applied",
            "Noise Firewall",
            "Fine-Grained Sub-Concept Growth",
            "Session Sticky",
            "Semantic Routing",
            "knowtree_summary",
            "knowtree_get(paths=",
            "Fallback Search",
            "Four-Way Placement",
            "Context-Free Concept Test",
            "Anti-Anchoring",
            "Cross-Course Sync",
            "insight",
            "knowtree_*",
            "其他知识",
            "数学",
            "计算机",
            "电子",
            "经济",
            "哲学",
            "待同步至知识树",
            "<L4>/基础概念",
            "0 <= x < 30",
            "30 <= x < 60",
            "60 <= x <= 100",
            "较为了解",
            "掌握",
            "Preserve Terminology",
            "Side Chat",
            "knowtree summary",
            "knowtree get",
            "knowtree search",
            "knowtree update --batch-json",
            "sources:",
            "data/chat_file_source",
            "http(s)://",
            "ERR_MODULE_NOT_FOUND",
            "--allow-new-module",
            "--full",
            "knowtree set",
            "knowtree import-course --builtin",
            "knowtree-curriculum",
            "knowtree import-course",
            "knowtree review",
            "knowtree_review",
            "latest_context",
            "**第 ",
            "（回忆 ",
            "一题一问",
            "knowtree history",
            "knowtree_briefing",
            "concrete triggering background",
            "omit `sources` without extra lookups",
            "knowtree briefing get",
            "verbatim",
            "知识树更新",
            "daily_cap_reached",
            "cooldown_active",
            "cooldown_anchored",
            "already_mastered",
        ]
        for token in required_tokens:
            assert token in body, f"Missing required instruction token: {token!r}"
        assert "比较熟悉" not in text
        assert "非常熟悉" not in text
        assert "knowtree_briefing(days=7" not in text

    def test_curriculum_subskill_frontmatter_and_anti_drift_guardrails(self) -> None:
        assert CURRICULUM_SKILL_MD.exists(), f"Missing {CURRICULUM_SKILL_MD}"
        text = CURRICULUM_SKILL_MD.read_text(encoding="utf-8")
        line_count = len(text.splitlines())
        assert 60 <= line_count <= 120, f"Expected 60..120 lines, got {line_count}"

        fm, body = _parse_frontmatter(text)
        assert fm.get("name") == "knowtree-curriculum"
        assert fm.get("description") and "import-course" in fm["description"]

        for token in (
            "LLM Researches & Structures, Python Validates & Persists",
            "Recency First",
            "Course-Faithful Official Directory First",
            "knowtree import-course",
            "Discipline Reuse",
            "NEVER use `/`",
            "grounding-api-redirect",
            "ERR_CONFIG_NOT_FOUND",
            "正在/准备新学的课",
            "data/specs/<course_id>.json",
            "MECE",
            "Week 1",
            "Lecture 3",
            "较为了解",
            "掌握",
            "evidence_count = 0",
        ):
            assert token in body, f"Curriculum SKILL.md missing guardrail: {token!r}"
        assert "比较熟悉" not in text
        assert "非常熟悉" not in text
        assert "knowtree_briefing(days=7" not in text

    def test_skill_batch_json_example_executes_cleanly_against_cli(
        self,
        tmp_path: Path,
    ) -> None:
        """Verify the exact `--batch-json` snippet in SKILL.md works verbatim with built-in templates."""
        text = SKILL_MD.read_text(encoding="utf-8")
        match = re.search(
            r"knowtree update --batch-json '(\[.*?\])' --json",
            text,
            flags=re.DOTALL,
        )
        assert match is not None, "Could not find --batch-json example in SKILL.md"
        batch_json_str = match.group(1)
        events = json.loads(batch_json_str)
        assert isinstance(events, list) and len(events) == 2

        data_dir = tmp_path / "kt"
        _initialize_learning_store(data_dir)

        code, out, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--batch-json",
                batch_json_str,
                "--date",
                "2026-12-12",
                "--json",
            ]
        )
        assert code == 0, err
        payload = json.loads(out)
        assert payload["ok"] is True
        assert payload["count"] == 2
        # Both hit existing preset L4 LeafNodes cleanly (no duplicate nodes created!)
        assert payload["updates"][0]["created_node"] is False
        assert payload["updates"][0]["before"] == 60
        assert payload["updates"][0]["after"] == 20
        assert payload["updates"][1]["created_node"] is False
        assert payload["updates"][1]["before"] == 0
        assert payload["updates"][1]["after"] == 10

    def test_readme_documents_both_skills_and_smoke_tests(self) -> None:
        readme_text = README_MD.read_text(encoding="utf-8")
        assert "种一棵树，最好的时间是四年前（2022年），其次是现在。" in readme_text
        assert "SETUP_FOR_AI.md" in readme_text

        text = SETUP_FOR_AI_MD.read_text(encoding="utf-8")
        for token in (
            "skill/knowtree-learning/SKILL.md",
            "skill/knowtree-curriculum/SKILL.md",
            "~/.agents/skills/knowtree-learning",
            "~/.agents/skills/knowtree-curriculum",
            "~/.claude/skills/knowtree-learning",
            "~/.claude/skills/knowtree-curriculum",
            "knowtree import-course",
            "Smoke Test",
            "knowtree set",
        ):
            assert token in text, f"SETUP_FOR_AI.md missing expected guidance: {token!r}"


# ---------------------------------------------------------------------------
# 2. Automated 5-Scenario Dialogue Smoke Tests
# ---------------------------------------------------------------------------


class TestFiveDialogueSmokeScenarios:
    def _setup_workspace(self, tmp_path: Path) -> Path:
        data_dir = tmp_path / "kt_smoke"
        _initialize_learning_store(data_dir)
        return data_dir

    def test_five_dialogue_smoke_scenarios(self, tmp_path: Path) -> None:
        data_dir = self._setup_workspace(tmp_path)
        store = KnowTreeStore(data_dir)

        # Step 1 (Session Start): global L2+L3 catalog
        code, out_sum, err = _run_cli(
            ["summary", "--data-dir", str(data_dir), "--json"]
        )
        assert code == 0, err
        sum_courses = {c["name"]: c for c in json.loads(out_sum)["courses"]}
        assert sum_courses["线性代数"]["mastery"] == 60
        assert sum_courses["线性代数"]["measured"] == 0
        assert sum_courses["线性代数"]["total"] == 60
        assert "Ch7 奇异值分解（Singular Value Decomposition）" in [m["name"] for m in sum_courses["线性代数"]["modules"]]
        assert sum_courses["CS336"]["mastery"] == 0
        assert sum_courses["CS336"]["measured"] == 0
        assert sum_courses["CS336"]["total"] == 109
        assert len(sum_courses["CS336"]["modules"]) == 17

        # Scenario (1): User exposes a clear misconception on a preset leaf
        code, out_s1, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--batch-json",
                json.dumps(
                    [
                        {
                            "path": "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD",
                            "signal": "misconception",
                            "note": "误以为只有方阵才能做奇异值分解",
                            "learned": "经济型 SVD 可用于非方阵",
                            "context": "线性代数复习",
                        }
                    ],
                    ensure_ascii=False,
                ),
                "--date",
                "2026-12-12",
                "--json",
            ]
        )
        assert code == 0, err
        u1 = json.loads(out_s1)["updates"][0]
        assert u1["signal"] == Signal.MISCONCEPTION.value
        assert u1["before"] == 60
        assert u1["after"] == 40
        assert u1["note"] == "误以为只有方阵才能做奇异值分解"
        assert u1["learned"] == "经济型 SVD 可用于非方阵"
        assert u1["context"] == "线性代数复习"

        # Scenario (2): Zero-background unfamiliar question on CS336 (prior = 0 -> 10)
        code, out_s2, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "CS336/大模型推理优化（Inference）/PagedAttention 虚拟分页显存管理与前缀共享",
                "--signal",
                "unfamiliar",
                "--note",
                "初次提问 PagedAttention 分页机制",
                "--date",
                "2026-12-12",
                "--json",
            ]
        )
        assert code == 0, err
        u2 = json.loads(out_s2)["updates"][0]
        assert u2["signal"] == Signal.UNFAMILIAR.value
        assert u2["before"] == 0
        assert u2["after"] == 10

        # Scenario (3): Accurate application & deep follow-up (+10; same-day duplicate capped)
        code, out_s3a, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "线性代数/Ch6 特征值与特征向量（Eigenvalues and Eigenvectors）/实对称矩阵与谱定理（正交对角化）",
                "--signal",
                "applied",
                "--date",
                "2026-12-12",
                "--json",
            ]
        )
        assert code == 0, err
        u3a = json.loads(out_s3a)["updates"][0]
        assert u3a["status"] == UpdateStatus.APPLIED.value
        assert u3a["before"] == 60
        assert u3a["after"] == 70

        code, out_s3b, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "线性代数/Ch6 特征值与特征向量（Eigenvalues and Eigenvectors）/实对称矩阵与谱定理（正交对角化）",
                "--signal",
                "applied",
                "--date",
                "2026-12-12",
                "--json",
            ]
        )
        assert code == 0, err
        u3b = json.loads(out_s3b)["updates"][0]
        assert u3b["status"] == UpdateStatus.SKIPPED.value
        assert u3b["skip_reason"] == SkipReason.DAILY_CAP_REACHED.value
        assert u3b["after"] == 70

        # Scenario (4): Pasted stack trace / log with dense jargon -> Noise Firewall triggers ZERO writes
        logs_before = store.read_changelog()
        la_snapshot_before = store.course_path("math_linear_algebra").read_text(encoding="utf-8")
        code, _, err = _run_cli(
            ["search", "Triton", "--data-dir", str(data_dir), "--json"]
        )
        assert code == 0, err
        assert len(store.read_changelog()) == len(logs_before)
        assert store.course_path("math_linear_algebra").read_text(encoding="utf-8") == la_snapshot_before

        # Scenario (5): User disputes AI judgment -> immediate `knowtree set` override
        code, out_s5, err = _run_cli(
            [
                "set",
                "--data-dir",
                str(data_dir),
                "--path",
                "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD",
                "--value",
                "60",
                "--note",
                "用户反驳：SVD 其实已熟悉，手动调回 60",
                "--date",
                "2026-12-12",
                "--json",
            ]
        )
        assert code == 0, err
        u5 = json.loads(out_s5)["update"]
        assert u5["source"] == ChangeSource.MANUAL.value
        assert u5["before"] == 40
        assert u5["after"] == 60

        code, out_get, err = _run_cli(
            [
                "get",
                "线性代数/Ch7 奇异值分解（Singular Value Decomposition）/奇异值、左右奇异向量与完整 SVD",
                "--data-dir",
                str(data_dir),
                "--json",
            ]
        )
        assert code == 0, err
        leaf_state: dict[str, Any] = json.loads(out_get)["items"][0]
        assert leaf_state["mastery"] == 60
        assert leaf_state["label"] == "熟悉"
        assert leaf_state["is_measured"] is True
