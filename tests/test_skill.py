"""Phase 4 tests: SKILL.md specification compliance, README mounting docs, and
automated 5-scenario dialogue smoke tests against the real `knowtree` CLI.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Sequence

from knowtree.cli import main
from knowtree.models import ChangeSource, Signal, SkipReason, UpdateStatus
from knowtree.storage import KnowTreeStore

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_MD = REPO_ROOT / "skill" / "knowtree-learning" / "SKILL.md"
README_MD = REPO_ROOT / "README.md"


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
            joined = (fm[current_key] + " " + raw.strip()).strip()
            fm[current_key] = joined
    body = "\n".join(lines[end_idx + 1 :])
    return fm, body


# ---------------------------------------------------------------------------
# 1. SKILL.md & README.md Contract Compliance
# ---------------------------------------------------------------------------


class TestSkillDocumentContract:
    def test_skill_frontmatter_and_line_budget(self) -> None:
        assert SKILL_MD.exists(), f"Missing {SKILL_MD}"
        text = SKILL_MD.read_text(encoding="utf-8")
        line_count = len(text.splitlines())
        # Phase 4 spec: 80 ~ 120 lines
        assert 80 <= line_count <= 120, f"Expected 80..120 lines, got {line_count}"

        fm, body = _parse_frontmatter(text)
        assert fm.get("name") == "knowtree-learning"
        assert fm.get("description") and len(fm["description"]) >= 40
        assert "knowtree" in fm["description"]

        # Required architectural rules, 5 steps, signals, firewall, depth tiers, commands, echo
        required_tokens = [
            "LLM Classifies, Python Computes",
            "Step 1",
            "Step 2",
            "Step 3",
            "Step 4",
            "Step 5",
            "misconception",
            "unfamiliar",
            "applied",
            "Noise Firewall",
            "0 <= x < 30",
            "30 <= x < 60",
            "60 <= x <= 100",
            "较为了解",
            "掌握",
            "≤ 20%",
            "knowtree summary",
            "knowtree get",
            "knowtree search",
            "knowtree update --batch-json",
            "knowtree set",
            "knowtree add-course",
            "knowtree review",
            "knowtree history",
            "知识图谱更新",
            "daily_cap_reached",
            "cooldown_active",
            "cooldown_anchored",
            "already_mastered",
        ]
        for token in required_tokens:
            assert token in body, f"Missing required instruction token: {token!r}"
        assert "比较熟悉" not in text
        assert "非常熟悉" not in text

    def test_skill_batch_json_example_executes_cleanly_against_cli(
        self,
        tmp_path: Path,
    ) -> None:
        """Verify the exact `--batch-json` snippet in SKILL.md works verbatim with `knowtree`."""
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
        cfg_file = tmp_path / "init.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "user": {
                        "education": "研究生一年级",
                        "major": "计算机科学与技术",
                        "focus_topics": ["大模型架构"],
                    },
                    "courses": [
                        {"course_id": "cs_os", "rating": 60},
                        {"course_id": "topic_llm_arch", "rating": 60},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        code, _, err = _run_cli(
            [
                "init",
                "--data-dir",
                str(data_dir),
                "--non-interactive",
                "--config",
                str(cfg_file),
                "--date",
                "2026-12-12",
            ]
        )
        assert code == 0, err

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
        assert payload["updates"][0]["before"] == 60
        assert payload["updates"][0]["after"] == 20
        assert payload["updates"][1]["before"] == 60
        assert payload["updates"][1]["after"] == 70

    def test_readme_documents_skill_mounting_and_smoke_tests(self) -> None:
        text = README_MD.read_text(encoding="utf-8")
        for token in (
            "skill/knowtree-learning/SKILL.md",
            "~/.agents/skills/knowtree-learning",
            "~/.claude/skills/knowtree-learning",
            "~/.gemini/config/skills/knowtree-learning",
            "Smoke Test",
            "knowtree set",
        ):
            assert token in text, f"README.md missing expected guidance: {token!r}"


# ---------------------------------------------------------------------------
# 2. Automated 5-Scenario Smoke Tests (Phase 4 Acceptance Criteria)
# ---------------------------------------------------------------------------


class TestFiveDialogueSmokeScenarios:
    def _setup_workspace(self, tmp_path: Path) -> Path:
        data_dir = tmp_path / "kt_smoke"
        cfg_file = tmp_path / "init.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "user": {
                        "education": "研究生一年级",
                        "major": "计算机科学与技术",
                        "focus_topics": ["大模型架构", "Agent Harness"],
                    },
                    "courses": [
                        {"course_id": "cs_os", "rating": 60},
                        {"course_id": "topic_llm_arch", "rating": 0},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        code, _, err = _run_cli(
            [
                "init",
                "--data-dir",
                str(data_dir),
                "--non-interactive",
                "--config",
                str(cfg_file),
                "--date",
                "2026-12-12",
            ]
        )
        assert code == 0, err
        return data_dir

    def test_five_phase4_dialogue_smoke_scenarios(self, tmp_path: Path) -> None:
        data_dir = self._setup_workspace(tmp_path)
        store = KnowTreeStore(data_dir)

        # Step 1 (Session Start): progressive disclosure via compact summary
        code, out_sum, err = _run_cli(
            ["summary", "--data-dir", str(data_dir), "--json", "--compact"]
        )
        assert code == 0, err
        assert "操作系统:60" in json.loads(out_sum)["courses"]

        # Scenario (1): User exposes a clear misconception
        code, out_s1, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--batch-json",
                json.dumps(
                    [
                        {
                            "path": "操作系统/并发与同步/条件变量/虚假唤醒",
                            "signal": "misconception",
                            "note": "误以为条件变量只需 if 判断一次而无需 while 循环",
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
        assert u1["after"] == 10
        assert u1["note"] == "误以为条件变量只需 if 判断一次而无需 while 循环"

        # Scenario (2): Zero-background unfamiliar question (prior = 0 -> 10)
        code, out_s2, err = _run_cli(
            [
                "update",
                "--data-dir",
                str(data_dir),
                "--path",
                "大模型架构/注意力优化与 KV Cache/KV Cache",
                "--signal",
                "unfamiliar",
                "--note",
                "初次提问 KV Cache 原理",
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
                "操作系统/内存管理与虚拟内存/TLB Shootdown",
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
                "操作系统/内存管理与虚拟内存/TLB Shootdown",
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
        os_snapshot_before = store.course_path("cs_os").read_text(encoding="utf-8")
        # Read-only lookup allowed, zero `update` calls invoked
        code, _, err = _run_cli(
            ["search", "CUDA", "--data-dir", str(data_dir), "--json"]
        )
        assert code == 0, err
        assert len(store.read_changelog()) == len(logs_before)
        assert store.course_path("cs_os").read_text(encoding="utf-8") == os_snapshot_before

        # Scenario (5): User disputes AI judgment -> immediate `knowtree set` override
        code, out_s5, err = _run_cli(
            [
                "set",
                "--data-dir",
                str(data_dir),
                "--path",
                "操作系统/并发与同步/条件变量/虚假唤醒",
                "--value",
                "60",
                "--note",
                "用户反驳：该概念实际已熟悉，手动调回 60",
                "--date",
                "2026-12-12",
                "--json",
            ]
        )
        assert code == 0, err
        u5 = json.loads(out_s5)["update"]
        assert u5["source"] == ChangeSource.MANUAL.value
        assert u5["before"] == 10
        assert u5["after"] == 60

        # Confirm persisted state reflects override
        code, out_get, err = _run_cli(
            [
                "get",
                "操作系统/并发与同步/条件变量/虚假唤醒",
                "--data-dir",
                str(data_dir),
                "--json",
            ]
        )
        assert code == 0, err
        leaf_state: dict[str, Any] = json.loads(out_get)
        assert leaf_state["mastery"] == 60
        assert leaf_state["label"] == "熟悉"
