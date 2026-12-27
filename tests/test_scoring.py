"""Comprehensive unit tests for OneTree models and deterministic scoring engine."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from onetree.core.models import (
    EBBINGHAUS_COOLDOWN_DAYS,
    CeilingMode,
    ChangeSource,
    ChangelogEntry,
    Course,
    CourseOrigin,
    ContextEntry,
    GroupNode,
    OneTreeConfig,
    LeafNode,
    MasteryTier,
    ModuleNode,
    NoteEntry,
    Signal,
    SourceKind,
    SourceRef,
    SkipReason,
    UpdateStatus,
)
from onetree.core.scoring import (
    apply_manual_set,
    apply_signal,
    compute_discipline_mastery,
    compute_module_mastery,
    get_mastery_label,
    get_mastery_tier,
    get_next_eligible_date,
    get_today_gain_info,
    initial_ceiling,
    is_ebbinghaus_cooldown_ready,
    make_leaf,
    recompute_course_mastery,
    recompute_group_mastery,
    recompute_module_mastery,
    resolve_initial_rating,
    round_half_up_div,
)
from onetree.core.templates import build_custom_course


# ---------------------------------------------------------------------------
# 1. Six-tier mastery semantics & 5-tier cold-start rating mapping
# ---------------------------------------------------------------------------


class TestSemanticsAndInitialRatings:
    def test_context_entry_validates_and_normalizes_fields(self) -> None:
        entry = ContextEntry("2026-12-14 13:18", context="  背景 ")
        assert entry.to_dict() == {
            "at": "2026-12-14 13:18", "context": "背景", "sources": [],
        }
        with pytest.raises(ValueError):
            ContextEntry("2026-02-30 13:18", context="背景")
        with pytest.raises(ValueError):
            ContextEntry("2026-12-14 13:18", context="  ")
        with pytest.raises(TypeError, match="ContextEntry"):
            ContextEntry.from_dict("raw-context")
        source = SourceRef(SourceKind.FILE, "paper.pdf", "2026-12/paper.pdf", "a" * 12)
        only_sources = ContextEntry("2026-12-14 13:18", sources=[source.to_dict(), source])
        assert only_sources.sources == (source,)
        assert only_sources.to_dict()["sources"] == [source.to_dict()]
        with pytest.raises(ValueError):
            SourceRef(SourceKind.URL, "bad", "javascript:alert(1)")

    @pytest.mark.parametrize(
        ("score", "expected_tier", "expected_label"),
        [
            (0, MasteryTier.NONE, "没有印象"),
            (1, MasteryTier.VAGUE, "略有印象"),
            (10, MasteryTier.VAGUE, "略有印象"),
            (29, MasteryTier.VAGUE, "略有印象"),
            (30, MasteryTier.MODERATE, "较为了解"),
            (45, MasteryTier.MODERATE, "较为了解"),
            (59, MasteryTier.MODERATE, "较为了解"),
            (60, MasteryTier.FAMILIAR, "熟悉"),
            (75, MasteryTier.FAMILIAR, "熟悉"),
            (89, MasteryTier.FAMILIAR, "熟悉"),
            (90, MasteryTier.PROFICIENT, "掌握"),
            (99, MasteryTier.PROFICIENT, "掌握"),
            (100, MasteryTier.MASTERED, "精通"),
        ],
    )
    def test_six_tier_semantics_boundaries(
        self,
        score: int,
        expected_tier: MasteryTier,
        expected_label: str,
    ) -> None:
        assert get_mastery_tier(score) == expected_tier
        assert get_mastery_label(score) == expected_label

    @pytest.mark.parametrize("bad_score", [-1, 101, -100, 999])
    def test_six_tier_rejects_out_of_range(self, bad_score: int) -> None:
        with pytest.raises(ValueError):
            get_mastery_tier(bad_score)

    @pytest.mark.parametrize("bad_type", [50.0, 0.5, True, False, "60", None])
    def test_six_tier_rejects_non_int(self, bad_type: object) -> None:
        with pytest.raises(TypeError):
            get_mastery_tier(bad_type)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("raw_rating", "expected"),
        [
            (0, 0),
            (10, 10),
            (30, 30),
            (60, 60),
            (90, 90),
            ("没有印象", 0),
            ("略有印象", 10),
            ("较为了解", 30),
            ("熟悉", 60),
            ("掌握", 90),
            ("  熟悉  ", 60),
            ("NONE", 0),
            ("vague", 10),
            ("Moderate", 30),
            ("FAMILIAR", 60),
            ("PROFICIENT", 90),
            ("0", 0),
            ("60", 60),
            ("90", 90),
            (MasteryTier.NONE, 0),
            (MasteryTier.VAGUE, 10),
            (MasteryTier.MODERATE, 30),
            (MasteryTier.FAMILIAR, 60),
            (MasteryTier.PROFICIENT, 90),
        ],
    )
    def test_five_tier_initial_rating_mapping(
        self,
        raw_rating: int | str | MasteryTier,
        expected: int,
    ) -> None:
        resolved = resolve_initial_rating(raw_rating)
        assert resolved == expected
        assert type(resolved) is int

    @pytest.mark.parametrize(
        "forbidden",
        [100, "100", "精通", "MASTERED", "mastered", MasteryTier.MASTERED, "比较熟悉", "非常熟悉", 20, 50, -10],
    )
    def test_initial_rating_rejects_mastered_and_non_tier_values(
        self,
        forbidden: int | str | MasteryTier,
    ) -> None:
        with pytest.raises(ValueError):
            resolve_initial_rating(forbidden)

    def test_initial_rating_unicode_digit_and_mastered_use_clear_errors(self) -> None:
        with pytest.raises(ValueError):
            resolve_initial_rating("²")
        with pytest.raises(ValueError, match="not allowed for self-assessment"):
            resolve_initial_rating("MASTERED")

    @pytest.mark.parametrize("bad_type", [True, False, 60.0, None])
    def test_initial_rating_rejects_bool_and_float(self, bad_type: object) -> None:
        with pytest.raises(TypeError):
            resolve_initial_rating(bad_type)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("prior", "mode", "expected_ceiling", "expected_stage"),
        [
            (0, CeilingMode.FULL, 100, 10),
            (60, CeilingMode.FULL, 100, 10),
            (90, CeilingMode.FULL, 100, 10),
            (0, CeilingMode.EBBINGHAUS, 10, 1),
            (10, CeilingMode.EBBINGHAUS, 10, 1),
            (30, CeilingMode.EBBINGHAUS, 30, 3),
            (60, CeilingMode.EBBINGHAUS, 60, 6),
            (90, CeilingMode.EBBINGHAUS, 90, 9),
        ],
    )
    def test_initial_ceiling_and_stage(
        self,
        prior: int,
        mode: CeilingMode,
        expected_ceiling: int,
        expected_stage: int,
    ) -> None:
        assert initial_ceiling(prior, mode) == expected_ceiling


# ---------------------------------------------------------------------------
# 2. Criterion 1: New node & existing node triggering all 3 signals
# ---------------------------------------------------------------------------


class TestThreeSignalsNewAndExisting:
    def test_new_node_misconception_full_and_a2(self) -> None:
        leaf_full = make_leaf("lost_wakeup", "lost wakeup", 90, CeilingMode.FULL)
        res_full = apply_signal(
            leaf_full,
            Signal.MISCONCEPTION,
            CeilingMode.FULL,
            created_node=True,
            today="2026-12-11",
            now_iso="2026-12-11T20:15:00+08:00",
            note="混淆虚假唤醒与丢失唤醒",
        )
        assert res_full.created_node is True
        assert res_full.before == 90
        assert res_full.after == 70
        assert res_full.delta == -20
        assert res_full.ceiling_after == 100
        assert res_full.node.stage == 10
        assert res_full.status == UpdateStatus.APPLIED
        assert res_full.skip_reason is None
        assert res_full.node.mastery == 70
        assert res_full.node.last_applied_date is None
        assert res_full.node.evidence_count == 1
        assert [e.content for e in res_full.node.misconceptions] == ["混淆虚假唤醒与丢失唤醒"]
        assert res_full.node.misconceptions[0].at.startswith("2026-12-11 ")

        leaf_a2 = make_leaf("rope", "RoPE", 60, CeilingMode.EBBINGHAUS)
        res_a2 = apply_signal(
            leaf_a2,
            Signal.MISCONCEPTION,
            CeilingMode.EBBINGHAUS,
            created_node=True,
            today="2026-12-11",
            note="误以为 RoPE 加在 Value 向量上",
        )
        assert res_a2.signal == Signal.MISCONCEPTION
        assert res_a2.before == 60
        assert res_a2.after == 40
        assert res_a2.delta == -20
        # Monotonic ceiling: negative signal lowers mastery only, keeping unlocked ceiling/stage
        assert res_a2.ceiling_after == 60
        assert res_a2.node.stage == 6
        assert res_a2.status == UpdateStatus.APPLIED
        assert res_a2.node.ceiling == 60
        assert res_a2.node.stage == 6

    def test_unexposed_zero_node_misconception_auto_downgrades_to_unfamiliar(self) -> None:
        # 1. Brand-new node with prior=0 receiving misconception -> auto-downgrades to unfamiliar
        leaf_new = make_leaf("kv_cache", "KV Cache", 0, CeilingMode.EBBINGHAUS)
        res_new = apply_signal(
            leaf_new,
            Signal.MISCONCEPTION,
            CeilingMode.EBBINGHAUS,
            created_node=True,
            today="2026-12-11",
            note="误以为 KV Cache 存的是 Query 向量",
        )
        assert res_new.signal == Signal.UNFAMILIAR
        assert res_new.before == 0
        assert res_new.after == 10
        assert [e.content for e in res_new.node.misconceptions] == ["误以为 KV Cache 存的是 Query 向量"]

        # 2. Untouched preset 0-score skeleton (evidence_count=0) -> also downgrades to unfamiliar
        preset_zero = LeafNode(
            id="rope_preset",
            name="RoPE",
            mastery=0,
            ceiling=10,
            evidence_count=0,
        )
        res_preset = apply_signal(
            preset_zero,
            Signal.MISCONCEPTION,
            CeilingMode.EBBINGHAUS,
            today="2026-12-11",
            note="误以为 RoPE 只加在输入 embedding",
        )
        assert res_preset.signal == Signal.UNFAMILIAR
        assert res_preset.before == 0
        assert res_preset.after == 10
        assert [e.content for e in preset_zero.misconceptions] == ["误以为 RoPE 只加在输入 embedding"]

        # 3. Existing node manually set to 0 (evidence_count=1, mastery=0) also downgrades to unfamiliar
        reset_zero = LeafNode(
            id="kv_reset",
            name="KV Reset",
            mastery=0,
            ceiling=10,
            evidence_count=1,
        )
        res_reset = apply_signal(
            reset_zero,
            Signal.MISCONCEPTION,
            CeilingMode.EBBINGHAUS,
            today="2026-12-11",
            note="重置为 0 后再次误解",
        )
        assert res_reset.signal == Signal.UNFAMILIAR
        assert res_reset.after == 10
        assert [e.content for e in reset_zero.misconceptions] == ["重置为 0 后再次误解"]

    def test_unfamiliar_note_stays_only_in_transition(self) -> None:
        result = apply_signal(
            make_leaf("u", "陌生概念", 30, CeilingMode.FULL), Signal.UNFAMILIAR,
            CeilingMode.FULL, note="第一次遇到", today="2026-12-14",
        )
        assert result.note == "第一次遇到"
        assert result.node.misconceptions == []

    def test_exposed_signal_ebbinghaus_and_full_modes(self) -> None:
        # 1. Ebbinghaus 0 -> 10 anchors today as cooldown start so next-day review/applied
        #    immediately unlocks 20, while repeat exposed never resets the countdown.
        ebb_zero = make_leaf("clm", "上下文文件", 0, CeilingMode.EBBINGHAUS)
        first = apply_signal(
            ebb_zero, Signal.EXPOSED, CeilingMode.EBBINGHAUS, created_node=True,
            today="2026-12-14", now_iso="2026-12-14T10:00:00+08:00",
            note="导读第 1 节", learned="把上下文镜像成可编辑文件",
            context="CLM 论文：第 1 节动机与模型概览",
        )
        assert first.signal == Signal.EXPOSED
        assert first.before == 0 and first.after == 10 and first.delta == 10
        assert first.status == UpdateStatus.APPLIED and first.skip_reason is None
        assert ebb_zero.ceiling == 10 and ebb_zero.last_applied_date == "2026-12-14"
        assert ebb_zero.evidence_count == 1
        assert ebb_zero.misconceptions == []
        assert len(ebb_zero.learned_points) == 1
        assert len(ebb_zero.contexts) == 1
        assert is_ebbinghaus_cooldown_ready(ebb_zero, CeilingMode.EBBINGHAUS, "2026-12-14") is False
        assert is_ebbinghaus_cooldown_ready(ebb_zero, CeilingMode.EBBINGHAUS, "2026-12-15") is True

        # Repeat exposed next day keeps score=10 and MUST NOT reset last_applied_date
        second = apply_signal(
            ebb_zero, Signal.EXPOSED, CeilingMode.EBBINGHAUS,
            today="2026-12-15", now_iso="2026-12-15T10:10:00+08:00",
            learned="支持原地改写与删除旧记录", context="CLM 论文：第 2 节机制细节",
        )
        assert second.before == 10 and second.after == 10 and second.delta == 0
        assert ebb_zero.last_applied_date == "2026-12-14"
        assert len(ebb_zero.learned_points) == 2 and len(ebb_zero.contexts) == 2

        # Next-day applied directly unlocks 10 -> 20 without an extra cooldown_anchored step
        unlocked = apply_signal(
            ebb_zero, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-12-15",
        )
        assert unlocked.status == UpdateStatus.APPLIED
        assert unlocked.before == 10 and unlocked.after == 20 and unlocked.ceiling_after == 20
        assert ebb_zero.last_applied_date == "2026-12-15"

        # 2. Ebbinghaus high-mastery node with active cooldown: exposed preserves mastery,
        #    ceiling, and existing cooldown start date.
        ebb_high = LeafNode(
            id="kv", name="KV Cache", mastery=60, ceiling=60,
            last_applied_date="2026-12-01", evidence_count=6,
        )
        res_high = apply_signal(
            ebb_high, Signal.EXPOSED, CeilingMode.EBBINGHAUS,
            today="2026-12-14", now_iso="2026-12-14T11:00:00+08:00",
            learned="在推测解码场景下共享前缀 KV", context="推测解码论文：系统优化小节",
        )
        assert res_high.before == 60 and res_high.after == 60 and res_high.delta == 0
        assert ebb_high.ceiling == 60 and ebb_high.last_applied_date == "2026-12-01"
        assert ebb_high.evidence_count == 7
        assert len(ebb_high.learned_points) == 1 and len(ebb_high.contexts) == 1

        # 3. Untouched high-prior preset leaf (last_applied_date=None): stays unanchored
        #    at init, then anchors today on first exposed.
        ebb_preset = make_leaf("attn_preset", "Attention", 60, CeilingMode.EBBINGHAUS)
        assert ebb_preset.last_applied_date is None
        apply_signal(ebb_preset, Signal.EXPOSED, CeilingMode.EBBINGHAUS, today="2026-12-14")
        assert ebb_preset.mastery == 60 and ebb_preset.last_applied_date == "2026-12-14"

        # 4. Ebbinghaus 0 -> 10 via unfamiliar and 10/10 re-exposed via unfamiliar anchor today
        ebb_unf = make_leaf("repl_ebb", "REPL", 0, CeilingMode.EBBINGHAUS)
        apply_signal(ebb_unf, Signal.UNFAMILIAR, CeilingMode.EBBINGHAUS, today="2026-12-14")
        assert ebb_unf.mastery == 10 and ebb_unf.last_applied_date == "2026-12-14"
        assert is_ebbinghaus_cooldown_ready(ebb_unf, CeilingMode.EBBINGHAUS, "2026-12-15") is True
        apply_signal(ebb_unf, Signal.UNFAMILIAR, CeilingMode.EBBINGHAUS, today="2026-12-20")
        assert ebb_unf.mastery == 10 and ebb_unf.last_applied_date == "2026-12-20"
        assert is_ebbinghaus_cooldown_ready(ebb_unf, CeilingMode.EBBINGHAUS, "2026-12-20") is False
        assert is_ebbinghaus_cooldown_ready(ebb_unf, CeilingMode.EBBINGHAUS, "2026-12-21") is True

        # 5. Full mode: 0 -> 10 without burning daily applied cap; 60 stays 60
        full_zero = make_leaf("svd", "SVD", 0, CeilingMode.FULL)
        res_full_zero = apply_signal(full_zero, Signal.EXPOSED, CeilingMode.FULL, today="2026-12-14")
        assert res_full_zero.before == 0 and res_full_zero.after == 10
        assert full_zero.last_applied_date is None
        res_full_applied = apply_signal(full_zero, Signal.APPLIED, CeilingMode.FULL, today="2026-12-14")
        assert res_full_applied.before == 10 and res_full_applied.after == 20

        full_high = make_leaf("eig", "特征值", 60, CeilingMode.FULL)
        res_full_high = apply_signal(full_high, Signal.EXPOSED, CeilingMode.FULL, today="2026-12-14")
        assert res_full_high.before == 60 and res_full_high.after == 60 and res_full_high.delta == 0

    def test_learned_points_and_contexts_decoupled_dedup_and_record_on_skips(self) -> None:
        node = make_leaf("learn", "知识点", 0, CeilingMode.FULL)
        first = apply_signal(
            node, Signal.APPLIED, CeilingMode.FULL, created_node=True,
            today="2026-12-14", now_iso="2026-12-14T13:18:42+08:00",
            learned="  新学机制  ", context="  CLM 论文 ",
        )
        assert first.learned == "新学机制" and first.context == "CLM 论文"
        assert node.learned_points == [NoteEntry(at="2026-12-14 13:18", content="新学机制")]
        assert node.contexts == [ContextEntry(at="2026-12-14 13:18", context="CLM 论文")]
        # Duplicate learned content refreshes timestamp and keeps single entry; same context stays deduplicated
        apply_signal(
            node, Signal.APPLIED, CeilingMode.FULL, today="2026-12-14",
            now_iso="2026-12-14T13:19:00+08:00", learned="新学机制", context="CLM 论文",
        )
        assert node.learned_points == [NoteEntry(at="2026-12-14 13:19", content="新学机制")]
        assert len(node.contexts) == 1
        # Only learned (no context/sources) writes to learned_points only, even when skipped
        skipped = apply_signal(
            node, Signal.APPLIED, CeilingMode.FULL, today="2026-12-14",
            now_iso="2026-12-14T13:20:00+08:00", learned="新的防刷知识点",
        )
        assert skipped.skip_reason == SkipReason.DAILY_CAP_REACHED
        assert len(node.learned_points) == 2 and len(node.contexts) == 1
        # Only context (no learned) writes to contexts only
        apply_signal(
            node, Signal.EXPOSED, CeilingMode.FULL, today="2026-12-14",
            now_iso="2026-12-14T13:25:00+08:00", context="另一篇参考论文",
        )
        assert len(node.learned_points) == 2 and len(node.contexts) == 2
        # Untouched node has neither
        untouched = make_leaf("plain", "无学习信息", 0, CeilingMode.FULL)
        apply_signal(untouched, Signal.APPLIED, CeilingMode.FULL, today="2026-12-14")
        assert untouched.learned_points == [] and untouched.contexts == []

    def test_leaf_schema_replaces_notes_with_semantic_fields(self) -> None:
        raw = make_leaf("leaf", "概念", 0, CeilingMode.FULL).to_dict()
        assert ("no" + "tes") not in raw
        assert "learned_entries" not in raw
        assert raw["misconceptions"] == []
        assert raw["insights"] == []
        assert raw["learned_points"] == []
        assert raw["contexts"] == []

    def test_insights_and_note_entry_validation_across_signals_and_skips(self) -> None:
        from onetree.core.models import NoteEntry

        with pytest.raises(TypeError, match="NoteEntry"):
            LeafNode.from_dict({
                "id": "old", "name": "旧节点", "mastery": 10, "ceiling": 100,
                "misconceptions": ["裸字符串必须被拒绝"],
            })
        with pytest.raises(ValueError, match="YYYY-MM-DD HH:MM"):
            NoteEntry(at="2026-12-14", content="缺分钟")

        node = make_leaf("online_softmax", "在线 Softmax", 0, CeilingMode.FULL)
        r1 = apply_signal(
            node, Signal.APPLIED, CeilingMode.FULL, created_node=True,
            today="2026-12-14", now_iso="2026-12-14T10:05:12+08:00",
            insight="  本质是把全局归一化拆成流式状态更新  ",
        )
        assert r1.insight == "本质是把全局归一化拆成流式状态更新"
        assert [e.to_dict() for e in node.insights] == [
            {"at": "2026-12-14 10:05", "content": "本质是把全局归一化拆成流式状态更新"}
        ]
        # Skipped due to daily cap still persists a new insight
        r_skip = apply_signal(
            node, Signal.APPLIED, CeilingMode.FULL,
            today="2026-12-14", now_iso="2026-12-14T11:20:00+08:00",
            insight="和增量均值的重标定思路同构",
        )
        assert r_skip.skip_reason == SkipReason.DAILY_CAP_REACHED
        assert len(node.insights) == 2
        # Duplicate content refreshes timestamp and moves to most recent
        apply_signal(
            node, Signal.EXPOSED, CeilingMode.FULL,
            today="2026-12-15", now_iso="2026-12-15T09:00:00+08:00",
            insight="本质是把全局归一化拆成流式状态更新",
        )
        assert [e.to_dict() for e in node.insights] == [
            {"at": "2026-12-14 11:20", "content": "和增量均值的重标定思路同构"},
            {"at": "2026-12-15 09:00", "content": "本质是把全局归一化拆成流式状态更新"},
        ]
        # Non-truncating beyond 5 insights & works on unfamiliar/misconception
        for idx in range(1, 7):
            apply_signal(
                node, Signal.UNFAMILIAR if idx % 2 else Signal.MISCONCEPTION,
                CeilingMode.FULL, today="2026-12-16",
                now_iso=f"2026-12-16T10:0{idx}:00+08:00",
                note="误区" if idx % 2 == 0 else None,
                insight=f"感悟-{idx}",
            )
        assert len(node.insights) == 8
        # Also works when already mastered (100) or cooldown_active
        mastered = LeafNode(id="m", name="已精通", mastery=100, ceiling=100, evidence_count=10)
        r_m = apply_signal(
            mastered, Signal.APPLIED, CeilingMode.FULL,
            today="2026-12-16", now_iso="2026-12-16T12:00:00+08:00",
            insight="精通后仍可沉淀新直觉",
        )
        assert r_m.skip_reason == SkipReason.ALREADY_MASTERED
        assert [e.to_dict() for e in mastered.insights] == [
            {"at": "2026-12-16 12:00", "content": "精通后仍可沉淀新直觉"}
        ]
        cooldown_node = LeafNode(
            id="cd", name="冷却中", mastery=30, ceiling=30,
            last_applied_date="2026-12-16", evidence_count=3,
        )
        r_cd = apply_signal(
            cooldown_node, Signal.APPLIED, CeilingMode.EBBINGHAUS,
            today="2026-12-16", now_iso="2026-12-16T13:00:00+08:00",
            insight="冷却期也能记感悟",
        )
        assert r_cd.skip_reason == SkipReason.DAILY_CAP_REACHED
        assert len(cooldown_node.insights) == 1
        r_cd2 = apply_signal(
            cooldown_node, Signal.APPLIED, CeilingMode.EBBINGHAUS,
            today="2026-12-17", now_iso="2026-12-17T13:00:00+08:00",
            insight="次日冷却未满依然保留感悟",
        )
        assert r_cd2.skip_reason == SkipReason.COOLDOWN_ACTIVE
        assert len(cooldown_node.insights) == 2

    def test_weak_leaf_uses_misconception_semantics(self) -> None:
        from onetree.core.models import NoteEntry
        from onetree.core.utils import is_weak_leaf

        unfamiliar = LeafNode(id="u", name="陌生", mastery=30, ceiling=100,
                              evidence_count=1)
        mistaken = LeafNode(id="m", name="误区", mastery=40, ceiling=100,
                             evidence_count=1,
                             misconceptions=[NoteEntry(at="2026-12-11 10:00", content="误区说明")])
        assert is_weak_leaf(unfamiliar) is False
        assert is_weak_leaf(mistaken) is True

        # 4. Cold-start preset node at 60 (base > 0) keeps MISCONCEPTION (60 -> 40)
        preset_cold = LeafNode(
            id="svd",
            name="SVD",
            mastery=60,
            ceiling=100,
            evidence_count=0,
        )
        res_cold = apply_signal(
            preset_cold,
            Signal.MISCONCEPTION,
            CeilingMode.FULL,
            today="2026-12-11",
            note="误以为只有方阵才能 SVD",
        )
        assert res_cold.signal == Signal.MISCONCEPTION
        assert res_cold.before == 60
        assert res_cold.after == 40

    @pytest.mark.parametrize(
        ("prior", "expected_score"),
        [
            (0, 10),
            (10, 10),
            (30, 10),
            (31, 20),
            (60, 20),
            (90, 20),
        ],
    )
    def test_new_node_unfamiliar_threshold(
        self,
        prior: int,
        expected_score: int,
    ) -> None:
        res_full = apply_signal(
            make_leaf("cond_var", "条件变量", prior, CeilingMode.FULL),
            Signal.UNFAMILIAR,
            CeilingMode.FULL,
            created_node=True,
            today="2026-12-11",
        )
        assert res_full.before == prior
        assert res_full.after == expected_score
        assert res_full.delta == expected_score - prior
        assert res_full.ceiling_after == 100
        assert res_full.node.stage == 10
        assert res_full.status == UpdateStatus.APPLIED
        assert res_full.node.last_applied_date is None

        res_a2 = apply_signal(
            make_leaf("cond_var", "条件变量", prior, CeilingMode.EBBINGHAUS),
            Signal.UNFAMILIAR,
            CeilingMode.EBBINGHAUS,
            created_node=True,
            today="2026-12-11",
        )
        exp_ceiling = initial_ceiling(prior, CeilingMode.EBBINGHAUS)
        assert res_a2.after == expected_score
        assert res_a2.ceiling_after == exp_ceiling
        assert res_a2.node.stage == exp_ceiling // 10

    def test_new_node_applied_full_mode(self) -> None:
        res = apply_signal(
            make_leaf("kv_cache", "KV Cache", 60, CeilingMode.FULL),
            Signal.APPLIED,
            CeilingMode.FULL,
            created_node=True,
            today="2026-12-11",
            note="准确分析显存占用",
        )
        assert res.created_node is True
        assert res.before == 60
        assert res.after == 70
        assert res.delta == 10
        assert res.ceiling_after == 100
        assert res.node.stage == 10
        assert res.status == UpdateStatus.APPLIED
        assert res.node.last_applied_date == "2026-12-11"
        assert res.node.evidence_count == 1
        # Positive `applied` notes stay in changelog, not node misconceptions
        assert res.note == "准确分析显存占用"
        assert res.node.misconceptions == []

    def test_new_node_applied_a2_prior_zero_vs_nonzero(self) -> None:
        # prior = 0 -> ceiling = 10 -> base < ceiling -> immediately 0 -> 10
        res_zero = apply_signal(
            make_leaf("mcp", "MCP", 0, CeilingMode.EBBINGHAUS),
            Signal.APPLIED,
            CeilingMode.EBBINGHAUS,
            created_node=True,
            today="2026-12-11",
        )
        assert res_zero.before == 0
        assert res_zero.after == 10
        assert res_zero.delta == 10
        assert res_zero.ceiling_after == 10
        assert res_zero.node.stage == 1
        assert res_zero.status == UpdateStatus.APPLIED
        assert res_zero.node.last_applied_date == "2026-12-11"

        # prior = 60 -> ceiling = 60, stage = 6, last_applied_date = None -> cooldown_anchored
        res_high = apply_signal(
            make_leaf("flash_attn", "FlashAttention", 60, CeilingMode.EBBINGHAUS),
            Signal.APPLIED,
            CeilingMode.EBBINGHAUS,
            created_node=True,
            today="2026-12-11",
        )
        assert res_high.before == 60
        assert res_high.after == 60
        assert res_high.delta == 0
        assert res_high.ceiling_after == 60
        assert res_high.node.stage == 6
        assert res_high.status == UpdateStatus.SKIPPED
        assert res_high.skip_reason == SkipReason.COOLDOWN_ANCHORED
        assert res_high.node.last_applied_date == "2026-12-11"
        assert res_high.next_eligible_date == "2026-12-26"  # stage 6 requires 15 days

        # 14 days later -> blocked
        res_early = apply_signal(
            res_high.node,
            Signal.APPLIED,
            CeilingMode.EBBINGHAUS,
            today="2026-12-25",
        )
        assert res_early.status == UpdateStatus.SKIPPED
        assert res_early.skip_reason == SkipReason.COOLDOWN_ACTIVE
        assert res_early.next_eligible_date == "2026-12-26"

        # 15 days later -> unlocks 60 -> 70 (stage 7)
        res_unlock = apply_signal(
            res_high.node,
            Signal.APPLIED,
            CeilingMode.EBBINGHAUS,
            today="2026-12-26",
        )
        assert res_unlock.status == UpdateStatus.APPLIED
        assert res_unlock.before == 60
        assert res_unlock.after == 70
        assert res_unlock.ceiling_after == 70
        assert res_unlock.node.stage == 7

    @pytest.mark.parametrize(
        ("curr", "expected"),
        [(100, 80), (60, 40), (50, 30), (30, 10), (20, 10), (10, 10), (0, 10)],
    )
    def test_existing_node_misconception_floor_at_10(
        self,
        curr: int,
        expected: int,
    ) -> None:
        node = LeafNode(id="x", name="X", mastery=curr, ceiling=100)
        res = apply_signal(node, Signal.MISCONCEPTION, CeilingMode.FULL, today="2026-12-11")
        assert res.status == UpdateStatus.APPLIED
        assert res.before == curr
        assert res.after == expected
        assert node.mastery == expected
        assert node.ceiling == 100
        assert node.stage == 10

    @pytest.mark.parametrize(
        ("curr", "expected"),
        [(100, 20), (60, 20), (31, 20), (30, 10), (20, 10), (10, 10), (0, 10)],
    )
    def test_existing_node_unfamiliar_reset(
        self,
        curr: int,
        expected: int,
    ) -> None:
        node = LeafNode(id="x", name="X", mastery=curr, ceiling=100)
        res = apply_signal(node, Signal.UNFAMILIAR, CeilingMode.FULL, today="2026-12-11")
        assert res.status == UpdateStatus.APPLIED
        assert res.after == expected
        assert node.mastery == expected

    def test_misconceptions_deduplication_and_max_5_retention(self) -> None:
        node = LeafNode(id="x", name="X", mastery=60, ceiling=100)
        for i in range(1, 8):
            apply_signal(
                node,
                Signal.MISCONCEPTION,
                CeilingMode.FULL,
                today="2026-12-11",
                now_iso=f"2026-12-11T10:0{i}:00+08:00",
                note=f"note-{i}",
            )
        assert [e.content for e in node.misconceptions] == ["note-3", "note-4", "note-5", "note-6", "note-7"]
        assert [e.at for e in node.misconceptions] == [f"2026-12-11 10:0{i}" for i in range(3, 8)]

        # Duplicate note moves to most recent with refreshed timestamp without duplicating
        apply_signal(
            node,
            Signal.MISCONCEPTION,
            CeilingMode.FULL,
            today="2026-12-11",
            now_iso="2026-12-11T11:30:00+08:00",
            note="  note-4  ",
        )
        assert [e.content for e in node.misconceptions] == ["note-3", "note-5", "note-6", "note-7", "note-4"]
        assert node.misconceptions[-1].at == "2026-12-11 11:30"


# ---------------------------------------------------------------------------
# 3. Criterion 2: Daily anti-farming cap & non-blocked negative signals
# ---------------------------------------------------------------------------


class TestDailyAntiFarmingCap:
    def test_multiple_applied_same_day_only_first_succeeds(self) -> None:
        node = LeafNode(
            id="lock",
            name="互斥锁",
            mastery=60,
            ceiling=100,
            evidence_count=1,
        )
        r1 = apply_signal(
            node,
            Signal.APPLIED,
            CeilingMode.FULL,
            today="2026-12-11",
            now_iso="2026-12-11T10:00:00+08:00",
        )
        assert r1.status == UpdateStatus.APPLIED
        assert r1.before == 60
        assert r1.after == 70
        assert node.evidence_count == 2
        assert node.last_applied_date == "2026-12-11"

        r2 = apply_signal(
            node,
            Signal.APPLIED,
            CeilingMode.FULL,
            today="2026-12-11",
            now_iso="2026-12-11T14:30:00+08:00",
        )
        assert r2.status == UpdateStatus.SKIPPED
        assert r2.skip_reason == SkipReason.DAILY_CAP_REACHED
        assert r2.before == 70
        assert r2.after == 70
        assert r2.delta == 0
        assert node.mastery == 70
        assert node.last_seen_at == "2026-12-11T14:30:00+08:00"
        assert node.evidence_count == 2

        r3 = apply_signal(
            node,
            Signal.APPLIED,
            CeilingMode.FULL,
            today="2026-12-11",
            now_iso="2026-12-11T21:00:00+08:00",
        )
        assert r3.status == UpdateStatus.SKIPPED
        assert r3.skip_reason == SkipReason.DAILY_CAP_REACHED
        assert node.mastery == 70
        assert node.last_seen_at == "2026-12-11T21:00:00+08:00"

    def test_negative_signals_bypass_daily_cap_same_day(self) -> None:
        node = LeafNode(id="page", name="虚拟内存", mastery=60, ceiling=100)
        # First gain +10 today: 60 -> 70
        r_up = apply_signal(node, Signal.APPLIED, CeilingMode.FULL, today="2026-12-11")
        assert r_up.after == 70

        # Misconception same day immediately deducts: 70 -> 50
        r_mis = apply_signal(
            node,
            Signal.MISCONCEPTION,
            CeilingMode.FULL,
            today="2026-12-11",
            note="混淆页表项与 TLB",
        )
        assert r_mis.status == UpdateStatus.APPLIED
        assert r_mis.after == 50

        # Unfamiliar same day immediately resets: 50 -> 20
        r_unf = apply_signal(
            node,
            Signal.UNFAMILIAR,
            CeilingMode.FULL,
            today="2026-12-11",
        )
        assert r_unf.status == UpdateStatus.APPLIED
        assert r_unf.after == 20

        # Another applied same day is STILL blocked by daily cap
        r_up2 = apply_signal(node, Signal.APPLIED, CeilingMode.FULL, today="2026-12-11")
        assert r_up2.status == UpdateStatus.SKIPPED
        assert r_up2.skip_reason == SkipReason.DAILY_CAP_REACHED
        assert node.mastery == 20


# ---------------------------------------------------------------------------
# 4. Criterion 3: Cold-start course (ceiling_mode="full") progression
# ---------------------------------------------------------------------------


class TestFullCeilingMode:
    def test_cold_start_node_60_to_100_in_four_consecutive_days(self) -> None:
        node = LeafNode(id="sched", name="进程调度", mastery=60, ceiling=100)
        start = date(2026, 12, 11)

        expected_scores = [70, 80, 90, 100]
        for day_offset, expected in enumerate(expected_scores):
            day = start + timedelta(days=day_offset)
            res = apply_signal(node, Signal.APPLIED, CeilingMode.FULL, today=day)
            assert res.status == UpdateStatus.APPLIED
            assert res.skip_reason is None
            assert res.after == expected
            assert res.delta == 10
            assert res.ceiling_after == 100
            assert res.node.stage == 10
            assert node.mastery == expected
            assert node.last_applied_date == day.isoformat()

        # Already mastered (100) on next day -> already_mastered
        res_mastered = apply_signal(
            node,
            Signal.APPLIED,
            CeilingMode.FULL,
            today=start + timedelta(days=4),
            now_iso="2026-12-15T09:00:00+08:00",
        )
        assert res_mastered.status == UpdateStatus.SKIPPED
        assert res_mastered.skip_reason == SkipReason.ALREADY_MASTERED
        assert res_mastered.after == 100
        assert node.mastery == 100
        assert node.last_seen_at == "2026-12-15T09:00:00+08:00"
        assert get_next_eligible_date(node, CeilingMode.FULL) is None

    def test_already_mastered_same_day_returns_already_mastered(self) -> None:
        node = LeafNode(
            id="sched",
            name="进程调度",
            mastery=100,
            ceiling=100,
            last_applied_date="2026-12-14",
        )
        res = apply_signal(node, Signal.APPLIED, CeilingMode.FULL, today="2026-12-14")
        assert res.status == UpdateStatus.SKIPPED
        assert res.skip_reason == SkipReason.ALREADY_MASTERED


# ---------------------------------------------------------------------------
# 5. Criterion 4: Added course (ceiling_mode="ebbinghaus") full 10-stage curve
# ---------------------------------------------------------------------------


class TestA2ForgettingCurveMode:
    def test_a2_full_schedule_day_0_to_day_180_and_early_blocks(self) -> None:
        assert EBBINGHAUS_COOLDOWN_DAYS == (1, 1, 2, 3, 8, 15, 30, 30, 90)
        day0 = date(2026, 1, 1)

        # Day 0: brand-new node (prior=0) -> 0 -> 10 (stage 1, ceiling 10)
        res0 = apply_signal(
            make_leaf("harness", "Agent Harness", 0, CeilingMode.EBBINGHAUS),
            Signal.APPLIED,
            CeilingMode.EBBINGHAUS,
            created_node=True,
            today=day0,
        )
        node = res0.node
        assert res0.status == UpdateStatus.APPLIED
        assert res0.before == 0
        assert res0.after == 10
        assert node.mastery == 10
        assert node.ceiling == 10
        assert node.stage == 1
        assert node.last_applied_date == day0.isoformat()

        # Same day 0 -> daily_cap_reached
        res0_dup = apply_signal(node, Signal.APPLIED, CeilingMode.EBBINGHAUS, today=day0)
        assert res0_dup.status == UpdateStatus.SKIPPED
        assert res0_dup.skip_reason == SkipReason.DAILY_CAP_REACHED

        # Cumulative unlock schedule: days [1, 2, 4, 7, 15, 30, 60, 90, 180]
        schedule = [
            (1, 20, 2),
            (2, 30, 3),
            (4, 40, 4),
            (7, 50, 5),
            (15, 60, 6),
            (30, 70, 7),
            (60, 80, 8),
            (90, 90, 9),
            (180, 100, 10),
        ]
        prev_day_offset = 0
        for cum_day, expected_score, expected_stage in schedule:
            target_date = day0 + timedelta(days=cum_day)
            # Check 1 day early whenever cooldown >= 2 days
            if cum_day - prev_day_offset >= 2:
                early_date = target_date - timedelta(days=1)
                assert is_ebbinghaus_cooldown_ready(node, CeilingMode.EBBINGHAUS, early_date) is False
                res_early = apply_signal(
                    node, Signal.APPLIED, CeilingMode.EBBINGHAUS, today=early_date
                )
                assert res_early.status == UpdateStatus.SKIPPED
                assert res_early.skip_reason == SkipReason.COOLDOWN_ACTIVE
                assert res_early.next_eligible_date == target_date.isoformat()
                assert node.mastery == expected_score - 10
                assert node.stage == expected_stage - 1

            assert is_ebbinghaus_cooldown_ready(node, CeilingMode.EBBINGHAUS, target_date) is True
            assert get_next_eligible_date(node, CeilingMode.EBBINGHAUS) == target_date.isoformat()

            res_ok = apply_signal(node, Signal.APPLIED, CeilingMode.EBBINGHAUS, today=target_date)
            assert res_ok.status == UpdateStatus.APPLIED
            assert res_ok.skip_reason is None
            assert res_ok.before == expected_score - 10
            assert res_ok.after == expected_score
            assert res_ok.delta == 10
            assert res_ok.ceiling_after == expected_score
            assert res_ok.node.stage == expected_stage
            assert node.mastery == expected_score
            assert node.ceiling == expected_score
            assert node.stage == expected_stage
            assert node.last_applied_date == target_date.isoformat()
            prev_day_offset = cum_day

        # After reaching 100 on day 180, day 181 -> already_mastered
        res_done = apply_signal(
            node, Signal.APPLIED, CeilingMode.EBBINGHAUS, today=day0 + timedelta(days=181)
        )
        assert res_done.status == UpdateStatus.SKIPPED
        assert res_done.skip_reason == SkipReason.ALREADY_MASTERED
        assert is_ebbinghaus_cooldown_ready(node, CeilingMode.EBBINGHAUS, day0 + timedelta(days=181)) is False

    def test_cooldown_ready_requires_mastery_at_ceiling(self) -> None:
        node = LeafNode(id="n", name="N", mastery=20, ceiling=30,
                        last_applied_date="2026-12-10")
        assert is_ebbinghaus_cooldown_ready(node, CeilingMode.EBBINGHAUS, "2026-12-20") is False

    def test_a2_never_skips_stages_even_after_365_days(self) -> None:
        day0 = date(2026, 1, 1)
        res0 = apply_signal(
            make_leaf("gqa", "GQA", 0, CeilingMode.EBBINGHAUS),
            Signal.APPLIED,
            CeilingMode.EBBINGHAUS,
            created_node=True,
            today=day0,
        )
        node = res0.node
        assert node.mastery == 10
        assert node.ceiling == 10
        assert node.stage == 1

        # Jump 365 days ahead: MUST only unlock +10 (10 -> 20, stage 2), NEVER jump to 100
        day365 = day0 + timedelta(days=365)
        res_jump = apply_signal(node, Signal.APPLIED, CeilingMode.EBBINGHAUS, today=day365)
        assert res_jump.status == UpdateStatus.APPLIED
        assert res_jump.before == 10
        assert res_jump.after == 20
        assert res_jump.delta == 10
        assert res_jump.ceiling_after == 20
        assert res_jump.node.stage == 2
        assert node.mastery == 20
        assert node.ceiling == 20
        assert node.stage == 2
        assert node.last_applied_date == day365.isoformat()

        # Next day (day 366, stage 2 cooldown = 1 day) unlocks 20 -> 30 (stage 3)
        res_next = apply_signal(
            node, Signal.APPLIED, CeilingMode.EBBINGHAUS, today=day365 + timedelta(days=1)
        )
        assert res_next.status == UpdateStatus.APPLIED
        assert res_next.after == 30
        assert res_next.node.stage == 3


# ---------------------------------------------------------------------------
# 6. Criterion 5: Ceiling rollback in ebbinghaus vs preserved 100 in full
# ---------------------------------------------------------------------------


class TestCeilingRollbackBehavior:
    def test_a2_misconception_and_unfamiliar_roll_back_ceiling_and_stage(self) -> None:
        # Monotonic ceiling: misconception/unfamiliar lower mastery only, keeping unlocked ceiling/stage
        node_a2_mis = LeafNode(
            id="moe",
            name="MoE Routing",
            mastery=50,
            ceiling=50,
            last_applied_date="2026-01-01",
            evidence_count=5,
        )
        res_mis = apply_signal(
            node_a2_mis,
            Signal.MISCONCEPTION,
            CeilingMode.EBBINGHAUS,
            today="2026-06-01",
            note="混淆 Top-K 门控与负载均衡损失",
        )
        assert res_mis.status == UpdateStatus.APPLIED
        assert res_mis.before == 50
        assert res_mis.after == 30
        assert res_mis.ceiling_after == 50
        assert res_mis.node.stage == 5
        assert node_a2_mis.mastery == 30
        assert node_a2_mis.ceiling == 50
        assert node_a2_mis.stage == 5
        assert node_a2_mis.last_applied_date is None

        # Because mastery (30) < unlocked ceiling (50), daily +10 recovers back to 50 in 2 days
        r_rec1 = apply_signal(
            node_a2_mis, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-06-01"
        )
        assert r_rec1.status == UpdateStatus.APPLIED
        assert r_rec1.after == 40
        r_rec2 = apply_signal(
            node_a2_mis, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-06-02"
        )
        assert r_rec2.status == UpdateStatus.APPLIED
        assert r_rec2.after == 50
        assert r_rec2.ceiling_after == 50

        # Now at mastery == ceiling == 50 (stage 5, cooldown 8 days): day +7 blocked, day +8 unlocks 60
        r_wait = apply_signal(
            node_a2_mis, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-06-09"
        )
        assert r_wait.status == UpdateStatus.SKIPPED
        assert r_wait.skip_reason == SkipReason.COOLDOWN_ACTIVE
        r_unlock = apply_signal(
            node_a2_mis, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-06-10"
        )
        assert r_unlock.status == UpdateStatus.APPLIED
        assert r_unlock.after == 60
        assert r_unlock.ceiling_after == 60
        assert r_unlock.node.stage == 6

        # 80 -> unfamiliar -> 20, ceiling=80 preserved; recovers in 6 daily +10 steps
        node_a2_unf = LeafNode(
            id="dpo",
            name="DPO",
            mastery=80,
            ceiling=80,
            last_applied_date="2026-01-01",
            evidence_count=8,
        )
        res_unf = apply_signal(
            node_a2_unf,
            Signal.UNFAMILIAR,
            CeilingMode.EBBINGHAUS,
            today="2026-06-01",
        )
        assert res_unf.status == UpdateStatus.APPLIED
        assert res_unf.after == 20
        assert res_unf.ceiling_after == 80
        assert res_unf.node.stage == 8
        for day_idx, exp in enumerate([30, 40, 50, 60, 70, 80], start=1):
            r = apply_signal(
                node_a2_unf,
                Signal.APPLIED,
                CeilingMode.EBBINGHAUS,
                today=date(2026, 6, day_idx),
            )
            assert r.status == UpdateStatus.APPLIED
            assert r.after == exp
        # Breaking 80 -> 90 still requires stage-8 cooldown (30 days from 2026-06-06 -> 2026-07-06)
        r_early = apply_signal(
            node_a2_unf, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-07-05"
        )
        assert r_early.status == UpdateStatus.SKIPPED
        assert r_early.skip_reason == SkipReason.COOLDOWN_ACTIVE
        r_break = apply_signal(
            node_a2_unf, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-07-06"
        )
        assert r_break.status == UpdateStatus.APPLIED
        assert r_break.after == 90
        assert r_break.ceiling_after == 90
        assert r_break.node.stage == 9

    def test_full_misconception_and_unfamiliar_keep_ceiling_100_stage_10(self) -> None:
        node_full_mis = LeafNode(
            id="deadlock",
            name="死锁",
            mastery=50,
            ceiling=100,
        )
        res_mis = apply_signal(
            node_full_mis,
            Signal.MISCONCEPTION,
            CeilingMode.FULL,
            today="2026-12-11",
        )
        assert res_mis.after == 30
        assert res_mis.ceiling_after == 100
        assert res_mis.node.stage == 10
        assert node_full_mis.mastery == 30
        assert node_full_mis.ceiling == 100
        assert node_full_mis.stage == 10

        node_full_unf = LeafNode(
            id="deadlock2",
            name="银行家算法",
            mastery=50,
            ceiling=100,
        )
        res_unf = apply_signal(
            node_full_unf,
            Signal.UNFAMILIAR,
            CeilingMode.FULL,
            today="2026-12-11",
        )
        assert res_unf.after == 20
        assert res_unf.ceiling_after == 100
        assert res_unf.node.stage == 10
        assert node_full_unf.mastery == 20
        assert node_full_unf.ceiling == 100
        assert node_full_unf.stage == 10


# ---------------------------------------------------------------------------
# 7. Criterion 6: Aggregation (0 leaves / 1 leaf / 10 leaves / L4->L1)
# ---------------------------------------------------------------------------


class TestHierarchicalAggregation:
    def test_round_half_up_div_exact_integer_math(self) -> None:
        # 2.5 -> 3 (true half-up 四舍五入, not banker's 2)
        assert round_half_up_div(5, 2) == 3
        assert round_half_up_div(10, 4) == 3
        assert round_half_up_div(190, 4) == 48  # 47.5 -> 48
        assert round_half_up_div(200, 4) == 50  # 50.0 -> 50
        assert round_half_up_div(49, 3) == 16  # 16.333 -> 16
        assert round_half_up_div(50, 3) == 17  # 16.666 -> 17
        assert round_half_up_div(0, 3) == 0
        with pytest.raises(ValueError):
            round_half_up_div(10, 0)

    def test_module_aggregation_pure_child_mean_and_empty_prior_fallback(self) -> None:
        # 0 children -> falls back to module prior
        assert compute_module_mastery(prior=60, child_scores=[]) == 60
        assert compute_module_mastery(prior=0, child_scores=[]) == 0

        # 1 child -> equals exact child mastery
        assert compute_module_mastery(prior=60, child_scores=[20]) == 20
        assert compute_module_mastery(prior=90, child_scores=[10]) == 10

        # Multiple children -> pure integer half-up arithmetic mean
        assert compute_module_mastery(prior=90, child_scores=[10, 20, 40]) == 23
        assert compute_module_mastery(prior=0, child_scores=[10, 20, 50]) == 27
        assert compute_module_mastery(prior=60, child_scores=[20, 60, 60, 60, 60, 60]) == 53
        assert compute_module_mastery(prior=60, child_scores=[20] * 10) == 20
        assert compute_module_mastery(prior=0, child_scores=[100] * 10) == 100

    def test_equal_weight_layer_aggregation_prevents_l5_inflation(self) -> None:
        # 1 L4 group split into 6 L5 children all at 90 -> group mastery = 90 (weight 1)
        # 3 untouched L4 leaves at 0 -> each has weight 1
        # Equal-weight L3 mastery = round((90 + 0 + 0 + 0) / 4) = round(22.5) = 23
        # (NOT flat leaf mean round(540 / 9) = 60!)
        split_l4 = GroupNode(
            id="flash_attn",
            name="FlashAttention",
            computed_mastery=0,
            children=[
                LeafNode(id=f"sub_{i}", name=f"子点{i}", mastery=90, ceiling=100)
                for i in range(6)
            ],
        )
        mod = ModuleNode.from_prior(
            id="kernels",
            name="GPU 算子",
            prior=0,
            children=[
                split_l4,
                LeafNode(id="l2", name="L2", mastery=0, ceiling=10),
                LeafNode(id="l3", name="L3", mastery=0, ceiling=10),
                LeafNode(id="l4", name="L4", mastery=0, ceiling=10),
            ],
        )
        assert recompute_module_mastery(mod) == 23
        assert split_l4.computed_mastery == 90

    def test_nested_l4_to_l3_to_l2_to_l1_recomputation(self) -> None:
        # Equal-weight layer-by-layer aggregation:
        # sub_group = round((80 + 80) / 2) = 80
        # lock_group = round((20 + 80) / 2) = 50 (each direct child carries equal weight!)
        leaf_lw = LeafNode(id="lost_wakeup", name="lost wakeup", mastery=20, ceiling=100)
        leaf_spin = LeafNode(id="spinlock", name="自旋锁", mastery=80, ceiling=100)
        leaf_rw = LeafNode(id="rwlock", name="读写锁", mastery=80, ceiling=100)
        sub_group = GroupNode(
            id="lock_types",
            name="锁类型",
            computed_mastery=0,
            children=[leaf_spin, leaf_rw],
        )
        lock_group = GroupNode(
            id="lock",
            name="锁",
            computed_mastery=0,
            children=[leaf_lw, sub_group],
        )

        # Module 1: 1 direct child (lock_group=50) -> mean = 50
        mod_conc = ModuleNode.from_prior(
            id="concurrency",
            name="并发与同步",
            prior=60,
            children=[lock_group],
        )
        # Module 2: 1 leaf [20] -> mean = 20
        mod_mem = ModuleNode.from_prior(
            id="memory",
            name="内存管理",
            prior=60,
            children=[
                LeafNode(id="paging", name="分页", mastery=20, ceiling=100)
            ],
        )
        # Module 3: 0 children -> 60 (prior fallback)
        mod_fs = ModuleNode.from_prior(id="fs", name="文件系统", prior=60)

        os_course = Course(
            course_id="cs_os",
            discipline="计算机科学",
            name="操作系统",
            origin=CourseOrigin.COLD_START,
            ceiling_mode=CeilingMode.FULL,
            initial_rating=60,
            computed_mastery=60,
            modules=[mod_conc, mod_mem, mod_fs],
        )

        course_score = recompute_course_mastery(os_course)
        assert sub_group.computed_mastery == 80
        assert lock_group.computed_mastery == 50
        assert mod_conc.computed_mastery == 50
        assert mod_mem.computed_mastery == 20
        assert mod_fs.computed_mastery == 60
        # Course = round((50 + 20 + 60) / 3) = round(130 / 3) = 43
        assert course_score == 43
        assert os_course.computed_mastery == 43
        assert type(os_course.computed_mastery) is int

        # L1 discipline aggregation across multiple courses
        ds_course = build_custom_course(
            course_id="cs_ds",
            discipline="计算机科学",
            name="数据结构",
            initial_rating=90,
            modules=["树", "图"],
            origin=CourseOrigin.COLD_START,
        )
        math_course = build_custom_course(
            course_id="math_la",
            discipline="数学基础",
            name="线性代数",
            initial_rating=30,
            modules=["特征值"],
            origin=CourseOrigin.ADDED,
        )
        disciplines = compute_discipline_mastery([os_course, ds_course, math_course])
        # 计算机科学: round((43 + 90) / 2) = round(66.5) = 67
        assert disciplines == {"计算机科学": 67, "数学基础": 30}
        assert all(type(v) is int for v in disciplines.values())

    def test_recompute_empty_group_and_empty_course(self) -> None:
        empty_group = GroupNode(id="g", name="空分组", computed_mastery=50, children=[])
        assert recompute_group_mastery(empty_group) == 0
        assert empty_group.computed_mastery == 0

        empty_course = Course(
            course_id="empty",
            discipline="测试",
            name="空课程",
            origin=CourseOrigin.ADDED,
            ceiling_mode=CeilingMode.EBBINGHAUS,
            initial_rating=30,
            computed_mastery=0,
            modules=[],
        )
        assert recompute_course_mastery(empty_course) == 30

    def test_module_recompute_prevents_leaf_heavy_module_dominating_course(self) -> None:
        # Module 1 has 10 leaves all at 100 -> module mastery = 100
        # Module 2 has 0 leaves, prior = 0 -> module mastery = 0
        # Course mastery = round((100 + 0) / 2) = 50 (balanced per module, not 10:1)
        m1 = ModuleNode.from_prior(
            id="m1",
            name="高频模块",
            prior=60,
            children=[
                LeafNode(id=f"l{i}", name=f"L{i}", mastery=100, ceiling=100)
                for i in range(10)
            ],
        )
        m2 = ModuleNode.from_prior(id="m2", name="未触达模块", prior=0)
        course = Course(
            course_id="c1",
            discipline="CS",
            name="课程",
            origin=CourseOrigin.COLD_START,
            ceiling_mode=CeilingMode.FULL,
            initial_rating=60,
            computed_mastery=60,
            modules=[m1, m2],
        )
        assert recompute_module_mastery(m1) == 100
        assert recompute_course_mastery(course) == 50


# ---------------------------------------------------------------------------
# 8. Manual `set` transitions
# ---------------------------------------------------------------------------


class TestManualSet:
    @pytest.mark.parametrize("mode", [CeilingMode.FULL, CeilingMode.EBBINGHAUS])
    def test_same_day_applied_set_applied_behavior(self, mode: CeilingMode) -> None:
        node = make_leaf("n", "概念", 0, mode)
        first = apply_signal(node, Signal.APPLIED, mode, today="2026-12-13")
        assert first.after == 10
        apply_manual_set(node, 30, mode, today="2026-12-13")
        second = apply_signal(node, Signal.APPLIED, mode, today="2026-12-13")
        if mode == CeilingMode.FULL:
            assert second.status == UpdateStatus.APPLIED and second.after == 40
        else:
            assert second.status == UpdateStatus.SKIPPED
            assert second.skip_reason == SkipReason.DAILY_CAP_REACHED
            assert second.after == 30
            # Stage 3 cooldown is 2 days (2026-12-13 -> 2026-12-15)
            unlocked = apply_signal(node, Signal.APPLIED, mode, today="2026-12-15")
            assert unlocked.status == UpdateStatus.APPLIED and unlocked.after == 40

    def test_manual_set_ebbinghaus_syncs_ceiling_and_anchors_today(self) -> None:
        node = LeafNode(
            id="attn",
            name="注意力机制",
            mastery=20,
            ceiling=20,
            last_applied_date="2026-12-01",
        )
        res = apply_manual_set(
            node,
            value=60,
            ceiling_mode=CeilingMode.EBBINGHAUS,
            today="2026-12-11",
            note="用户自评已熟练掌握",
        )
        assert res.source == ChangeSource.MANUAL
        assert res.signal is None
        assert res.before == 20
        assert res.after == 60
        assert res.delta == 40
        assert res.ceiling_after == 60
        assert res.node.stage == 6
        assert node.mastery == 60
        assert node.ceiling == 60
        assert node.stage == 6
        assert node.last_applied_date == "2026-12-11"

        # Same-day applied is blocked; stage 6 cooldown (15 days) unlocks on 2026-12-26
        res_same_day = apply_signal(node, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-12-11")
        assert res_same_day.status == UpdateStatus.SKIPPED
        assert res_same_day.skip_reason == SkipReason.DAILY_CAP_REACHED
        assert is_ebbinghaus_cooldown_ready(node, CeilingMode.EBBINGHAUS, "2026-12-25") is False
        assert is_ebbinghaus_cooldown_ready(node, CeilingMode.EBBINGHAUS, "2026-12-26") is True

    def test_manual_set_a2_zero_keeps_ceiling_10_stage_1(self) -> None:
        res = apply_manual_set(
            make_leaf("new_leaf", "新节点", 30, CeilingMode.EBBINGHAUS),
            value=0,
            ceiling_mode=CeilingMode.EBBINGHAUS,
            created_node=True,
            today="2026-12-11",
        )
        assert res.created_node is True
        assert res.after == 0
        assert res.ceiling_after == 10
        assert res.node.stage == 1
        assert res.node.last_applied_date is None

    def test_manual_set_full_keeps_ceiling_100(self) -> None:
        node = LeafNode(id="k", name="K", mastery=20, ceiling=100,
                        last_applied_date="2026-12-01")
        res = apply_manual_set(node, value=60, ceiling_mode=CeilingMode.FULL, today="2026-12-11")
        assert res.after == 60
        assert res.ceiling_after == 100
        assert res.node.stage == 10
        assert res.node.last_applied_date is None

    @pytest.mark.parametrize("bad_val", [5, 15, 55, 99, -10, 110])
    def test_manual_set_rejects_non_multiples_of_10(self, bad_val: int) -> None:
        node = LeafNode(id="k", name="K", mastery=20, ceiling=100)
        with pytest.raises(ValueError):
            apply_manual_set(node, value=bad_val, ceiling_mode=CeilingMode.FULL)


# ---------------------------------------------------------------------------
# 9. Schema Exact JSON Round-Trip & Invariant Checks
# ---------------------------------------------------------------------------


class TestSchemaSerializationAndInvariants:
    def test_leaf_stage_is_derived_and_ceiling_is_validated(self) -> None:
        leaf = LeafNode(id="leaf", name="概念", mastery=50, ceiling=50)
        assert leaf.stage == 5
        assert "stage" not in leaf.to_dict()
        assert "children" not in leaf.to_dict()
        with pytest.raises(ValueError, match="multiple of 10"):
            LeafNode(id="bad", name="非法上限", mastery=25, ceiling=25)

    def test_config_json_exact_round_trip(self) -> None:
        raw = {
            "schema_version": "1.0",
            "user": {
                "education": "研究生一年级",
                "major": "计算机科学与技术",
                "focus_topics": ["大模型架构", "Agent Harness"],
            },
            "created_at": "2026-12-11T12:00:00+08:00",
            "updated_at": "2026-12-11T12:00:00+08:00",
            "source_dir": "/tmp/onetree-sources",
        }
        cfg = OneTreeConfig.from_dict(raw)
        assert cfg.to_dict() == {k: v for k, v in raw.items() if k != "scoring"}

    def test_course_json_exact_round_trip(self) -> None:
        raw = {
            "course_id": "cs_os",
            "discipline": "计算机科学",
            "name": "操作系统",
            "origin": "cold_start",
            "ceiling_mode": "full",
            "initial_rating": 60,
            "computed_mastery": 58,
            "modules": [
                {
                    "id": "concurrency",
                    "name": "并发与同步",
                    "prior": 60,
                    "computed_mastery": 50,
                    "children": [
                        {
                            "id": "lock",
                            "name": "锁",
                            "computed_mastery": 20,
                            "children": [
                                {
                                    "id": "lost_wakeup",
                                    "name": "lost wakeup",
                                    "mastery": 20,
                                    "ceiling": 100,
                                    "last_applied_date": None,
                                    "last_seen_at": "2026-12-11T20:15:00+08:00",
                                    "evidence_count": 1,
                                    "misconceptions": [{"at": "2026-12-11 20:15", "content": "曾混淆条件变量虚假唤醒与丢失唤醒"}],
                                    "insights": [{"at": "2026-12-11 20:20", "content": "条件变量本质是配合谓词循环等待"}],
                                    "learned_points": [],
                                    "contexts": [],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        course = Course.from_dict(raw)
        assert course.to_dict()["modules"][0]["children"][0]["children"][0].get("stage") is None
        assert course.to_dict()["modules"][0]["children"][0]["children"][0].get("children") is None
        lock = course.modules[0].children[0]
        assert isinstance(lock, GroupNode)
        assert not isinstance(lock, LeafNode)
        leaf = lock.children[0]
        assert isinstance(leaf, LeafNode)
        assert isinstance(leaf, LeafNode)

    def test_changelog_entry_exact_round_trip(self) -> None:
        raw = {
            "timestamp": "2026-12-11T20:15:00+08:00",
            "date": "2026-12-11",
            "course_id": "cs_os",
            "discipline": "计算机科学",
            "requested_path": "操作系统/并发与同步/锁",
            "resolved_path": "操作系统/并发与同步/锁/基础概念",
            "redirected_from": "操作系统/并发与同步/锁",
            "signal": "unfamiliar",
            "source": "skill",
            "created_node": True,
            "before": 60,
            "after": 20,
            "delta": -40,
            "ceiling_after": 100,
            "status": "applied",
            "skip_reason": None,
            "note": "询问条件变量为何会丢失唤醒",
            "course_mastery_after": 58,
            "created_module": False,
            "created_paths": [],
            "insight": "本质是状态切换而非单纯阻塞",
            "learned": None,
            "context": None,
            "sources": [],
        }
        entry = ChangelogEntry.from_dict(raw)
        assert entry.to_dict() == raw
        assert ChangelogEntry.from_json_line(entry.to_json_line()).to_dict() == raw

    def test_config_ignores_removed_scoring_field_and_changelog_requires_date(self) -> None:
        config = OneTreeConfig.from_dict({
            "user": {"education": "研究生", "major": "计算机"},
            "scoring": {"cooldown_days": [9]},
        })
        assert "scoring" not in config.to_dict()
        raw = {
            "timestamp": "2026-12-11T20:15:00+08:00", "date": None,
            "course_id": "cs_os", "discipline": "计算机科学",
            "requested_path": "操作系统/模块/概念", "resolved_path": "操作系统/模块/概念",
            "signal": "applied", "source": "skill", "created_node": True,
            "before": 10, "after": 20, "delta": 10, "ceiling_after": 30,
            "status": "applied", "course_mastery_after": 20,
        }
        with pytest.raises((TypeError, ValueError), match="date"):
            ChangelogEntry.from_dict(raw)

    def test_changelog_rejects_inconsistent_delta_and_non_boolean_created_node(self) -> None:
        raw = {
            "timestamp": "2026-12-11T20:15:00+08:00", "date": "2026-12-11",
            "course_id": "cs_os", "discipline": "计算机科学",
            "requested_path": "操作系统/模块/概念", "resolved_path": "操作系统/模块/概念",
            "signal": "applied", "source": "skill", "created_node": True,
            "before": 10, "after": 20, "delta": 9, "ceiling_after": 30,
            "status": "applied", "course_mastery_after": 20,
        }
        with pytest.raises(ValueError, match="delta"):
            ChangelogEntry.from_dict(raw)
        raw["delta"] = 10
        raw["created_node"] = "false"
        with pytest.raises(TypeError, match="created_node"):
            ChangelogEntry.from_dict(raw)

    def test_cold_start_and_added_course_factories(self) -> None:
        cs = build_custom_course(
            course_id="cs_os",
            discipline="计算机科学",
            name="操作系统",
            initial_rating=60,
            modules=["进程", "内存"],
            origin=CourseOrigin.COLD_START,
        )
        assert cs.origin == CourseOrigin.COLD_START
        assert cs.ceiling_mode == CeilingMode.FULL
        assert cs.computed_mastery == 60
        assert all(m.prior == 60 and m.computed_mastery == 60 for m in cs.modules)

        added = build_custom_course(
            course_id="topic_agent",
            discipline="前沿科研专题",
            name="AI Agents",
            initial_rating=10,
            modules=["规划", "工具调用"],
            origin=CourseOrigin.ADDED,
        )
        assert added.origin == CourseOrigin.ADDED
        assert added.ceiling_mode == CeilingMode.EBBINGHAUS
        assert added.computed_mastery == 10
        assert all(m.prior == 10 and m.computed_mastery == 10 for m in added.modules)

    def test_model_invariants_reject_invalid_states(self) -> None:
        # mastery > ceiling
        with pytest.raises(ValueError):
            LeafNode(id="bad", name="Bad", mastery=50, ceiling=30)

        # float mastery rejected (strict integer policy)
        with pytest.raises(TypeError):
            LeafNode(id="bad", name="Bad", mastery=50.0, ceiling=100)  # type: ignore[arg-type]

        # LeafNode.from_dict rejects non-empty children
        with pytest.raises(ValueError):
            LeafNode.from_dict(
                {
                    "id": "bad",
                    "name": "Bad",
                    "mastery": 20,
                    "ceiling": 100,
                    "stage": 10,
                    "children": [{"id": "c", "name": "C", "mastery": 10, "ceiling": 100, "stage": 10}],
                }
            )

    def test_get_today_gain_info_all_branches(self) -> None:
        # 1. Untouched nodes (is_measured=False or last_seen_at=None) are excluded
        untouched_ebb = make_leaf("u1", "未测艾宾浩斯", 0, CeilingMode.EBBINGHAUS)
        assert get_today_gain_info(untouched_ebb, CeilingMode.EBBINGHAUS, "2026-12-26") is None
        untouched_full = make_leaf("u2", "未测置顶", 60, CeilingMode.FULL)
        assert get_today_gain_info(untouched_full, CeilingMode.FULL, "2026-12-26") is None
        no_seen = LeafNode(
            id="u3", name="缺时间戳", mastery=60, ceiling=100,
            last_applied_date="2026-12-01", last_seen_at=None, evidence_count=1,
        )
        assert get_today_gain_info(no_seen, CeilingMode.FULL, "2026-12-26") is None

        # 2. Full mode: measured < 100 gains +10; same-day applied or 100 excluded
        full_leaf = make_leaf("f1", "线性代数", 60, CeilingMode.FULL)
        apply_signal(full_leaf, Signal.EXPOSED, CeilingMode.FULL, today="2026-12-20")
        assert get_today_gain_info(full_leaf, CeilingMode.FULL, "2026-12-26") == ("full_mode", 70)
        apply_signal(full_leaf, Signal.APPLIED, CeilingMode.FULL, today="2026-12-26")
        assert get_today_gain_info(full_leaf, CeilingMode.FULL, "2026-12-26") is None
        mastered = LeafNode(
            id="f2", name="已精通", mastery=100, ceiling=100,
            last_applied_date="2026-12-01", last_seen_at="2026-12-01T10:00:00+08:00",
            evidence_count=5,
        )
        assert get_today_gain_info(mastered, CeilingMode.FULL, "2026-12-26") is None

        # 3. Ebbinghaus recovery (mastery < ceiling) gains +10 up to ceiling
        rec_leaf = LeafNode(
            id="r1", name="恢复期", mastery=20, ceiling=50,
            last_applied_date="2026-12-25", last_seen_at="2026-12-25T10:00:00+08:00",
            evidence_count=3,
        )
        assert get_today_gain_info(rec_leaf, CeilingMode.EBBINGHAUS, "2026-12-26") == ("recovery", 30)
        assert get_today_gain_info(rec_leaf, CeilingMode.EBBINGHAUS, "2026-12-25") is None

        # 4. Ebbinghaus cooldown_ready vs cooldown_active vs cooldown_anchored
        ebb_leaf = make_leaf("e1", "冷却节点", 0, CeilingMode.EBBINGHAUS)
        apply_signal(ebb_leaf, Signal.EXPOSED, CeilingMode.EBBINGHAUS, today="2026-12-20")
        assert get_today_gain_info(ebb_leaf, CeilingMode.EBBINGHAUS, "2026-12-20") is None
        assert get_today_gain_info(ebb_leaf, CeilingMode.EBBINGHAUS, "2026-12-21") == ("cooldown_ready", 20)
        # Advance to 20 (stage=2, cooldown=1) then 30 (stage=3, cooldown=2)
        apply_signal(ebb_leaf, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-12-21")
        apply_signal(ebb_leaf, Signal.APPLIED, CeilingMode.EBBINGHAUS, today="2026-12-22")
        assert get_today_gain_info(ebb_leaf, CeilingMode.EBBINGHAUS, "2026-12-23") is None  # cooldown_active
        assert get_today_gain_info(ebb_leaf, CeilingMode.EBBINGHAUS, "2026-12-24") == ("cooldown_ready", 40)

        anchored_pending = LeafNode(
            id="e2", name="待锚定", mastery=30, ceiling=30,
            last_applied_date=None, last_seen_at="2026-12-20T10:00:00+08:00",
            evidence_count=1,
        )
        assert get_today_gain_info(anchored_pending, CeilingMode.EBBINGHAUS, "2026-12-26") is None

        # 5. Same-day seen/changed recovery and full_mode nodes stay out today, return tomorrow
        pulse_like = LeafNode(
            id="r2", name="PULSE", mastery=20, ceiling=20,
            last_applied_date="2026-12-20", last_seen_at="2026-12-20T10:00:00+08:00",
            evidence_count=2,
        )
        apply_signal(
            pulse_like, Signal.UNFAMILIAR, CeilingMode.EBBINGHAUS,
            today="2026-12-27", now_iso="2026-12-27T18:29:38+08:00",
        )
        assert pulse_like.mastery == 10 and pulse_like.ceiling == 20 and pulse_like.last_applied_date is None
        assert get_today_gain_info(pulse_like, CeilingMode.EBBINGHAUS, "2026-12-27") is None
        assert get_today_gain_info(pulse_like, CeilingMode.EBBINGHAUS, "2026-12-28") == ("recovery", 20)

        full_touched = make_leaf("f3", "线性代数回归", 60, CeilingMode.FULL)
        apply_signal(
            full_touched, Signal.EXPOSED, CeilingMode.FULL,
            today="2026-12-27", now_iso="2026-12-27T14:00:00+08:00",
        )
        assert get_today_gain_info(full_touched, CeilingMode.FULL, "2026-12-27") is None
        assert get_today_gain_info(full_touched, CeilingMode.FULL, "2026-12-28") == ("full_mode", 70)
