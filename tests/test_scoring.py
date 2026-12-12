"""Comprehensive unit tests for KnowTree Phase 1 models and scoring engine.

Covers all Chapter 2, Chapter 3, Chapter 8 (Phase 1), and Chapter 9 checkpoints
from PROJECT_DEV_PLAN.md.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from knowtree.models import (
    A2_COOLDOWN_DAYS,
    CeilingMode,
    ChangeSource,
    ChangelogEntry,
    Course,
    CourseOrigin,
    GroupNode,
    KnowTreeConfig,
    LeafNode,
    MasteryTier,
    ModuleNode,
    ScoringConfig,
    Signal,
    SkipReason,
    UpdateStatus,
)
from knowtree.scoring import (
    apply_manual_set,
    apply_signal,
    compute_discipline_mastery,
    compute_module_mastery,
    create_and_apply_manual_set,
    create_and_apply_signal,
    get_mastery_label,
    get_mastery_tier,
    get_next_eligible_date,
    initial_ceiling_and_stage,
    is_a2_cooldown_ready,
    recompute_course_mastery,
    recompute_group_mastery,
    recompute_module_mastery,
    resolve_initial_rating,
    round_half_up_div,
)


# ---------------------------------------------------------------------------
# 1. Six-tier mastery semantics & 5-tier cold-start rating mapping
# ---------------------------------------------------------------------------


class TestSemanticsAndInitialRatings:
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
            (0, CeilingMode.A2, 10, 1),
            (10, CeilingMode.A2, 10, 1),
            (30, CeilingMode.A2, 30, 3),
            (60, CeilingMode.A2, 60, 6),
            (90, CeilingMode.A2, 90, 9),
        ],
    )
    def test_initial_ceiling_and_stage(
        self,
        prior: int,
        mode: CeilingMode,
        expected_ceiling: int,
        expected_stage: int,
    ) -> None:
        assert initial_ceiling_and_stage(prior, mode) == (
            expected_ceiling,
            expected_stage,
        )


# ---------------------------------------------------------------------------
# 2. Criterion 1: New node & existing node triggering all 3 signals
# ---------------------------------------------------------------------------


class TestThreeSignalsNewAndExisting:
    def test_new_node_misconception_full_and_a2(self) -> None:
        res_full = create_and_apply_signal(
            "lost_wakeup",
            "lost wakeup",
            prior=90,
            signal=Signal.MISCONCEPTION,
            ceiling_mode=CeilingMode.FULL,
            today="2026-12-11",
            now_iso="2026-12-11T20:15:00+08:00",
            note="混淆虚假唤醒与丢失唤醒",
        )
        assert res_full.created_node is True
        assert res_full.before == 90
        assert res_full.after == 10
        assert res_full.delta == -80
        assert res_full.ceiling_before == 100
        assert res_full.ceiling_after == 100
        assert res_full.stage_before == 10
        assert res_full.stage_after == 10
        assert res_full.status == UpdateStatus.APPLIED
        assert res_full.skip_reason is None
        assert res_full.node.mastery == 10
        assert res_full.node.last_applied_date is None
        assert res_full.node.evidence_count == 1
        assert res_full.node.notes == ["混淆虚假唤醒与丢失唤醒"]

        res_a2 = create_and_apply_signal(
            "rope",
            "RoPE",
            prior=60,
            signal=Signal.MISCONCEPTION,
            ceiling_mode=CeilingMode.A2,
            today="2026-12-11",
            note="误以为 RoPE 加在 Value 向量上",
        )
        assert res_a2.before == 60
        assert res_a2.after == 10
        assert res_a2.delta == -50
        assert res_a2.ceiling_before == 60
        assert res_a2.ceiling_after == 10
        assert res_a2.stage_before == 6
        assert res_a2.stage_after == 1
        assert res_a2.status == UpdateStatus.APPLIED
        assert res_a2.node.ceiling == 10
        assert res_a2.node.stage == 1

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
        res_full = create_and_apply_signal(
            "cond_var",
            "条件变量",
            prior=prior,
            signal=Signal.UNFAMILIAR,
            ceiling_mode=CeilingMode.FULL,
            today="2026-12-11",
        )
        assert res_full.before == prior
        assert res_full.after == expected_score
        assert res_full.delta == expected_score - prior
        assert res_full.ceiling_after == 100
        assert res_full.stage_after == 10
        assert res_full.status == UpdateStatus.APPLIED
        assert res_full.node.last_applied_date is None

        res_a2 = create_and_apply_signal(
            "cond_var",
            "条件变量",
            prior=prior,
            signal=Signal.UNFAMILIAR,
            ceiling_mode=CeilingMode.A2,
            today="2026-12-11",
        )
        assert res_a2.after == expected_score
        assert res_a2.ceiling_after == expected_score
        assert res_a2.stage_after == expected_score // 10

    def test_new_node_applied_full_mode(self) -> None:
        res = create_and_apply_signal(
            "kv_cache",
            "KV Cache",
            prior=60,
            signal=Signal.APPLIED,
            ceiling_mode=CeilingMode.FULL,
            today="2026-12-11",
            note="准确分析显存占用",
        )
        assert res.created_node is True
        assert res.before == 60
        assert res.after == 70
        assert res.delta == 10
        assert res.ceiling_after == 100
        assert res.stage_after == 10
        assert res.status == UpdateStatus.APPLIED
        assert res.node.last_applied_date == "2026-12-11"
        assert res.node.evidence_count == 1
        # Positive `applied` notes stay in TransitionResult/changelog, not misconception notes
        assert res.note == "准确分析显存占用"
        assert res.node.notes == []

    def test_new_node_applied_a2_prior_zero_vs_nonzero(self) -> None:
        # prior = 0 -> ceiling = 10 -> base < ceiling -> immediately 0 -> 10
        res_zero = create_and_apply_signal(
            "mcp",
            "MCP",
            prior=0,
            signal=Signal.APPLIED,
            ceiling_mode=CeilingMode.A2,
            today="2026-12-11",
        )
        assert res_zero.before == 0
        assert res_zero.after == 10
        assert res_zero.delta == 10
        assert res_zero.ceiling_after == 10
        assert res_zero.stage_after == 1
        assert res_zero.status == UpdateStatus.APPLIED
        assert res_zero.node.last_applied_date == "2026-12-11"

        # prior = 60 -> ceiling = 60, stage = 6, last_applied_date = None -> cooldown_anchored
        res_high = create_and_apply_signal(
            "flash_attn",
            "FlashAttention",
            prior=60,
            signal=Signal.APPLIED,
            ceiling_mode=CeilingMode.A2,
            today="2026-12-11",
        )
        assert res_high.before == 60
        assert res_high.after == 60
        assert res_high.delta == 0
        assert res_high.ceiling_after == 60
        assert res_high.stage_after == 6
        assert res_high.status == UpdateStatus.SKIPPED
        assert res_high.skip_reason == SkipReason.COOLDOWN_ANCHORED
        assert res_high.node.last_applied_date == "2026-12-11"
        assert res_high.next_eligible_date == "2026-12-26"  # stage 6 requires 15 days

        # 14 days later -> blocked
        res_early = apply_signal(
            res_high.node,
            Signal.APPLIED,
            CeilingMode.A2,
            today="2026-12-25",
        )
        assert res_early.status == UpdateStatus.SKIPPED
        assert res_early.skip_reason == SkipReason.COOLDOWN_ACTIVE
        assert res_early.next_eligible_date == "2026-12-26"

        # 15 days later -> unlocks 60 -> 70 (stage 7)
        res_unlock = apply_signal(
            res_high.node,
            Signal.APPLIED,
            CeilingMode.A2,
            today="2026-12-26",
        )
        assert res_unlock.status == UpdateStatus.APPLIED
        assert res_unlock.before == 60
        assert res_unlock.after == 70
        assert res_unlock.ceiling_after == 70
        assert res_unlock.stage_after == 7

    @pytest.mark.parametrize(
        ("curr", "expected"),
        [(100, 80), (60, 40), (50, 30), (30, 10), (20, 10), (10, 10), (0, 10)],
    )
    def test_existing_node_misconception_floor_at_10(
        self,
        curr: int,
        expected: int,
    ) -> None:
        node = LeafNode(id="x", name="X", mastery=curr, ceiling=100, stage=10)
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
        node = LeafNode(id="x", name="X", mastery=curr, ceiling=100, stage=10)
        res = apply_signal(node, Signal.UNFAMILIAR, CeilingMode.FULL, today="2026-12-11")
        assert res.status == UpdateStatus.APPLIED
        assert res.after == expected
        assert node.mastery == expected

    def test_notes_deduplication_and_max_5_retention(self) -> None:
        node = LeafNode(id="x", name="X", mastery=60, ceiling=100, stage=10)
        for i in range(1, 8):
            apply_signal(
                node,
                Signal.MISCONCEPTION,
                CeilingMode.FULL,
                today="2026-12-11",
                note=f"note-{i}",
            )
        assert node.notes == ["note-3", "note-4", "note-5", "note-6", "note-7"]

        # Duplicate note moves to most recent without duplicating
        apply_signal(
            node,
            Signal.MISCONCEPTION,
            CeilingMode.FULL,
            today="2026-12-11",
            note="  note-4  ",
        )
        assert node.notes == ["note-3", "note-5", "note-6", "note-7", "note-4"]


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
            stage=10,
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
        node = LeafNode(id="page", name="虚拟内存", mastery=60, ceiling=100, stage=10)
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
        node = LeafNode(id="sched", name="进程调度", mastery=60, ceiling=100, stage=10)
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
            assert res.stage_after == 10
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
            stage=10,
            last_applied_date="2026-12-14",
        )
        res = apply_signal(node, Signal.APPLIED, CeilingMode.FULL, today="2026-12-14")
        assert res.status == UpdateStatus.SKIPPED
        assert res.skip_reason == SkipReason.ALREADY_MASTERED


# ---------------------------------------------------------------------------
# 5. Criterion 4: Added course (ceiling_mode="a2") full 10-stage A2 curve
# ---------------------------------------------------------------------------


class TestA2ForgettingCurveMode:
    def test_a2_full_schedule_day_0_to_day_180_and_early_blocks(self) -> None:
        assert A2_COOLDOWN_DAYS == (1, 1, 2, 3, 8, 15, 30, 30, 90)
        day0 = date(2026, 1, 1)

        # Day 0: brand-new node (prior=0) -> 0 -> 10 (stage 1, ceiling 10)
        res0 = create_and_apply_signal(
            "harness",
            "Agent Harness",
            prior=0,
            signal=Signal.APPLIED,
            ceiling_mode=CeilingMode.A2,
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
        res0_dup = apply_signal(node, Signal.APPLIED, CeilingMode.A2, today=day0)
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
                assert is_a2_cooldown_ready(node, CeilingMode.A2, early_date) is False
                res_early = apply_signal(
                    node, Signal.APPLIED, CeilingMode.A2, today=early_date
                )
                assert res_early.status == UpdateStatus.SKIPPED
                assert res_early.skip_reason == SkipReason.COOLDOWN_ACTIVE
                assert res_early.next_eligible_date == target_date.isoformat()
                assert node.mastery == expected_score - 10
                assert node.stage == expected_stage - 1

            assert is_a2_cooldown_ready(node, CeilingMode.A2, target_date) is True
            assert get_next_eligible_date(node, CeilingMode.A2) == target_date.isoformat()

            res_ok = apply_signal(node, Signal.APPLIED, CeilingMode.A2, today=target_date)
            assert res_ok.status == UpdateStatus.APPLIED
            assert res_ok.skip_reason is None
            assert res_ok.before == expected_score - 10
            assert res_ok.after == expected_score
            assert res_ok.delta == 10
            assert res_ok.ceiling_after == expected_score
            assert res_ok.stage_before == expected_stage - 1
            assert res_ok.stage_after == expected_stage
            assert node.mastery == expected_score
            assert node.ceiling == expected_score
            assert node.stage == expected_stage
            assert node.last_applied_date == target_date.isoformat()
            prev_day_offset = cum_day

        # After reaching 100 on day 180, day 181 -> already_mastered
        res_done = apply_signal(
            node, Signal.APPLIED, CeilingMode.A2, today=day0 + timedelta(days=181)
        )
        assert res_done.status == UpdateStatus.SKIPPED
        assert res_done.skip_reason == SkipReason.ALREADY_MASTERED
        assert is_a2_cooldown_ready(node, CeilingMode.A2, day0 + timedelta(days=181)) is False

    def test_a2_never_skips_stages_even_after_365_days(self) -> None:
        day0 = date(2026, 1, 1)
        res0 = create_and_apply_signal(
            "gqa",
            "GQA",
            prior=0,
            signal=Signal.APPLIED,
            ceiling_mode=CeilingMode.A2,
            today=day0,
        )
        node = res0.node
        assert node.mastery == 10
        assert node.ceiling == 10
        assert node.stage == 1

        # Jump 365 days ahead: MUST only unlock +10 (10 -> 20, stage 2), NEVER jump to 100
        day365 = day0 + timedelta(days=365)
        res_jump = apply_signal(node, Signal.APPLIED, CeilingMode.A2, today=day365)
        assert res_jump.status == UpdateStatus.APPLIED
        assert res_jump.before == 10
        assert res_jump.after == 20
        assert res_jump.delta == 10
        assert res_jump.ceiling_after == 20
        assert res_jump.stage_before == 1
        assert res_jump.stage_after == 2
        assert node.mastery == 20
        assert node.ceiling == 20
        assert node.stage == 2
        assert node.last_applied_date == day365.isoformat()

        # Next day (day 366, stage 2 cooldown = 1 day) unlocks 20 -> 30 (stage 3)
        res_next = apply_signal(
            node, Signal.APPLIED, CeilingMode.A2, today=day365 + timedelta(days=1)
        )
        assert res_next.status == UpdateStatus.APPLIED
        assert res_next.after == 30
        assert res_next.stage_after == 3


# ---------------------------------------------------------------------------
# 6. Criterion 5: Ceiling rollback in a2 vs preserved 100 in full
# ---------------------------------------------------------------------------


class TestCeilingRollbackBehavior:
    def test_a2_misconception_and_unfamiliar_roll_back_ceiling_and_stage(self) -> None:
        # 50 -> misconception -> 30, ceiling=30, stage=3
        node_a2_mis = LeafNode(
            id="moe",
            name="MoE Routing",
            mastery=50,
            ceiling=50,
            stage=5,
            last_applied_date="2026-01-01",
        )
        res_mis = apply_signal(
            node_a2_mis,
            Signal.MISCONCEPTION,
            CeilingMode.A2,
            today="2026-06-01",
            note="混淆 Top-K 门控与负载均衡损失",
        )
        assert res_mis.status == UpdateStatus.APPLIED
        assert res_mis.before == 50
        assert res_mis.after == 30
        assert res_mis.ceiling_before == 50
        assert res_mis.ceiling_after == 30
        assert res_mis.stage_before == 5
        assert res_mis.stage_after == 3
        assert node_a2_mis.mastery == 30
        assert node_a2_mis.ceiling == 30
        assert node_a2_mis.stage == 3
        # Stale past last_applied_date was cleared so user cannot bypass A2 curve same day
        assert node_a2_mis.last_applied_date is None

        # Attempting applied immediately on same day must anchor, not jump to 40
        res_anchor = apply_signal(
            node_a2_mis, Signal.APPLIED, CeilingMode.A2, today="2026-06-01"
        )
        assert res_anchor.status == UpdateStatus.SKIPPED
        assert res_anchor.skip_reason == SkipReason.COOLDOWN_ANCHORED
        assert res_anchor.after == 30

        # Wait stage-3 cooldown (2 days): day +1 blocked, day +2 unlocks 30 -> 40
        res_wait1 = apply_signal(
            node_a2_mis, Signal.APPLIED, CeilingMode.A2, today="2026-06-02"
        )
        assert res_wait1.status == UpdateStatus.SKIPPED
        assert res_wait1.skip_reason == SkipReason.COOLDOWN_ACTIVE
        res_wait2 = apply_signal(
            node_a2_mis, Signal.APPLIED, CeilingMode.A2, today="2026-06-03"
        )
        assert res_wait2.status == UpdateStatus.APPLIED
        assert res_wait2.after == 40
        assert res_wait2.ceiling_after == 40
        assert res_wait2.stage_after == 4

        # 50 -> unfamiliar -> 20, ceiling=20, stage=2
        node_a2_unf = LeafNode(
            id="dpo",
            name="DPO",
            mastery=50,
            ceiling=50,
            stage=5,
            last_applied_date="2026-01-01",
        )
        res_unf = apply_signal(
            node_a2_unf,
            Signal.UNFAMILIAR,
            CeilingMode.A2,
            today="2026-06-01",
        )
        assert res_unf.status == UpdateStatus.APPLIED
        assert res_unf.after == 20
        assert res_unf.ceiling_after == 20
        assert res_unf.stage_after == 2
        assert node_a2_unf.mastery == 20
        assert node_a2_unf.ceiling == 20
        assert node_a2_unf.stage == 2

    def test_full_misconception_and_unfamiliar_keep_ceiling_100_stage_10(self) -> None:
        node_full_mis = LeafNode(
            id="deadlock",
            name="死锁",
            mastery=50,
            ceiling=100,
            stage=10,
        )
        res_mis = apply_signal(
            node_full_mis,
            Signal.MISCONCEPTION,
            CeilingMode.FULL,
            today="2026-12-11",
        )
        assert res_mis.after == 30
        assert res_mis.ceiling_after == 100
        assert res_mis.stage_after == 10
        assert node_full_mis.mastery == 30
        assert node_full_mis.ceiling == 100
        assert node_full_mis.stage == 10

        node_full_unf = LeafNode(
            id="deadlock2",
            name="银行家算法",
            mastery=50,
            ceiling=100,
            stage=10,
        )
        res_unf = apply_signal(
            node_full_unf,
            Signal.UNFAMILIAR,
            CeilingMode.FULL,
            today="2026-12-11",
        )
        assert res_unf.after == 20
        assert res_unf.ceiling_after == 100
        assert res_unf.stage_after == 10
        assert node_full_unf.mastery == 20
        assert node_full_unf.ceiling == 100
        assert node_full_unf.stage == 10


# ---------------------------------------------------------------------------
# 7. Criterion 6: Aggregation (0 leaves / 1 leaf / 10 leaves / w0=0 / L4->L1)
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

    def test_module_aggregation_four_required_cases(self) -> None:
        # Case 1: 0 leaves -> equals prior
        assert compute_module_mastery(prior=60, leaf_scores=[], prior_weight=3) == 60
        assert compute_module_mastery(prior=0, leaf_scores=[], prior_weight=3) == 0
        assert compute_module_mastery(prior=60, leaf_scores=[], prior_weight=0) == 60

        # Case 2: 1 leaf -> (3*60 + 20) / (3 + 1) = 200 / 4 = 50 (Section 2.3 example!)
        assert compute_module_mastery(prior=60, leaf_scores=[20], prior_weight=3) == 50
        # Half-up check: (3*60 + 10) / 4 = 190 / 4 = 47.5 -> 48
        assert compute_module_mastery(prior=60, leaf_scores=[10], prior_weight=3) == 48
        # Half-up check: (3*0 + 10) / 4 = 2.5 -> 3
        assert compute_module_mastery(prior=0, leaf_scores=[10], prior_weight=3) == 3

        # Case 3: 10 leaves -> (3*60 + 10*20) / (3 + 10) = 380 / 13 = 29.23 -> 29
        ten_leaves_low = [20] * 10
        assert (
            compute_module_mastery(prior=60, leaf_scores=ten_leaves_low, prior_weight=3)
            == 29
        )
        # (3*0 + 10*100) / 13 = 1000 / 13 = 76.92 -> 77
        ten_leaves_high = [100] * 10
        assert (
            compute_module_mastery(prior=0, leaf_scores=ten_leaves_high, prior_weight=3)
            == 77
        )

        # Case 4: w0 = 0 -> strictly pure arithmetic mean of leaves (ignores prior)
        assert compute_module_mastery(prior=90, leaf_scores=[20], prior_weight=0) == 20
        assert (
            compute_module_mastery(prior=90, leaf_scores=[10, 20, 40], prior_weight=0)
            == 23
        )
        assert (
            compute_module_mastery(prior=0, leaf_scores=[10, 20, 50], prior_weight=0)
            == 27
        )
        assert (
            compute_module_mastery(prior=90, leaf_scores=ten_leaves_low, prior_weight=0)
            == 20
        )

    def test_nested_l4_to_l3_to_l2_to_l1_recomputation(self) -> None:
        # L4 group `lock` contains leaf (20) AND nested L5 group with two leaves (80, 80)
        # True descendant leaf mean of `lock` = (20 + 80 + 80) / 3 = 60 (NOT (20+80)/2 = 50!)
        leaf_lw = LeafNode(id="lost_wakeup", name="lost wakeup", mastery=20, ceiling=100, stage=10)
        leaf_spin = LeafNode(id="spinlock", name="自旋锁", mastery=80, ceiling=100, stage=10)
        leaf_rw = LeafNode(id="rwlock", name="读写锁", mastery=80, ceiling=100, stage=10)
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

        # Module 1: prior=60, 3 leaves [20, 80, 80] -> (3*60 + 180) / 6 = 360 / 6 = 60
        mod_conc = ModuleNode.from_prior(
            id="concurrency",
            name="并发与同步",
            prior=60,
            children=[lock_group],
        )
        # Module 2: prior=60, 1 leaf [20] -> (3*60 + 20) / 4 = 50
        mod_mem = ModuleNode.from_prior(
            id="memory",
            name="内存管理",
            prior=60,
            children=[
                LeafNode(id="paging", name="分页", mastery=20, ceiling=100, stage=10)
            ],
        )
        # Module 3: prior=60, 0 leaves -> 60 (pure prior)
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

        # Recompute with default w0=3
        course_score = recompute_course_mastery(os_course, prior_weight=3)
        assert sub_group.computed_mastery == 80
        assert lock_group.computed_mastery == 60
        assert mod_conc.computed_mastery == 60
        assert mod_mem.computed_mastery == 50
        assert mod_fs.computed_mastery == 60
        # Course = round((60 + 50 + 60) / 3) = round(170 / 3) = 57
        assert course_score == 57
        assert os_course.computed_mastery == 57
        assert type(os_course.computed_mastery) is int

        # Recompute with w0=0 -> mod_mem becomes 20 (pure leaf mean), mod_fs stays 60
        course_score_w0 = recompute_course_mastery(os_course, prior_weight=0)
        assert mod_conc.computed_mastery == 60
        assert mod_mem.computed_mastery == 20
        assert mod_fs.computed_mastery == 60
        # Course = round((60 + 20 + 60) / 3) = round(140 / 3) = 47
        assert course_score_w0 == 47

        # L1 discipline aggregation across multiple courses
        ds_course = Course.create_cold_start(
            course_id="cs_ds",
            discipline="计算机科学",
            name="数据结构",
            initial_rating=90,
            module_specs=[("tree", "树"), ("graph", "图")],
        )
        math_course = Course.create_added(
            course_id="math_la",
            discipline="数学基础",
            name="线性代数",
            initial_rating=30,
            module_specs=[("eigen", "特征值")],
        )
        # Re-establish os_course at 57 (w0=3)
        recompute_course_mastery(os_course, prior_weight=3)
        disciplines = compute_discipline_mastery([os_course, ds_course, math_course])
        # 计算机科学: round((57 + 90) / 2) = round(73.5) = 74
        assert disciplines == {"计算机科学": 74, "数学基础": 30}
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
            ceiling_mode=CeilingMode.A2,
            initial_rating=30,
            computed_mastery=0,
            modules=[],
        )
        assert recompute_course_mastery(empty_course) == 30

    def test_module_recompute_prevents_leaf_heavy_module_dominating_course(self) -> None:
        # Module 1 has 10 leaves all at 100 -> module mastery = round((3*60+1000)/13) = 91
        # Module 2 has 0 leaves, prior = 0 -> module mastery = 0
        # Course mastery = round((91 + 0) / 2) = 46 (balanced per module, not 10:1)
        m1 = ModuleNode.from_prior(
            id="m1",
            name="高频模块",
            prior=60,
            children=[
                LeafNode(id=f"l{i}", name=f"L{i}", mastery=100, ceiling=100, stage=10)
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
        assert recompute_module_mastery(m1) == 91
        assert recompute_course_mastery(course) == 46


# ---------------------------------------------------------------------------
# 8. Manual `set` transitions
# ---------------------------------------------------------------------------


class TestManualSet:
    def test_manual_set_a2_syncs_ceiling_stage_and_anchors_next_applied(self) -> None:
        node = LeafNode(
            id="attn",
            name="注意力机制",
            mastery=20,
            ceiling=20,
            stage=2,
            last_applied_date="2026-12-01",
        )
        res = apply_manual_set(
            node,
            value=60,
            ceiling_mode=CeilingMode.A2,
            today="2026-12-11",
            note="用户自评已熟练掌握",
        )
        assert res.source == ChangeSource.MANUAL
        assert res.signal is None
        assert res.before == 20
        assert res.after == 60
        assert res.delta == 40
        assert res.ceiling_after == 60
        assert res.stage_after == 6
        assert node.mastery == 60
        assert node.ceiling == 60
        assert node.stage == 6
        assert node.last_applied_date is None

        # Next applied anchors cooldown rather than immediately jumping to 70
        res_app = apply_signal(node, Signal.APPLIED, CeilingMode.A2, today="2026-12-11")
        assert res_app.status == UpdateStatus.SKIPPED
        assert res_app.skip_reason == SkipReason.COOLDOWN_ANCHORED

    def test_manual_set_a2_zero_keeps_ceiling_10_stage_1(self) -> None:
        res = create_and_apply_manual_set(
            "new_leaf",
            "新节点",
            prior=30,
            value=0,
            ceiling_mode=CeilingMode.A2,
            today="2026-12-11",
        )
        assert res.created_node is True
        assert res.after == 0
        assert res.ceiling_after == 10
        assert res.stage_after == 1

    def test_manual_set_full_keeps_ceiling_100(self) -> None:
        node = LeafNode(id="k", name="K", mastery=20, ceiling=100, stage=10)
        res = apply_manual_set(node, value=60, ceiling_mode=CeilingMode.FULL, today="2026-12-11")
        assert res.after == 60
        assert res.ceiling_after == 100
        assert res.stage_after == 10

    @pytest.mark.parametrize("bad_val", [5, 15, 55, 99, -10, 110])
    def test_manual_set_rejects_non_multiples_of_10(self, bad_val: int) -> None:
        node = LeafNode(id="k", name="K", mastery=20, ceiling=100, stage=10)
        with pytest.raises(ValueError):
            apply_manual_set(node, value=bad_val, ceiling_mode=CeilingMode.FULL)


# ---------------------------------------------------------------------------
# 9. Chapter 2 Schema Exact JSON Round-Trip & Invariant Checks
# ---------------------------------------------------------------------------


class TestSchemaSerializationAndInvariants:
    def test_config_json_exact_round_trip(self) -> None:
        raw = {
            "schema_version": "1.0",
            "user": {
                "education": "研究生一年级",
                "major": "计算机科学与技术",
                "focus_topics": ["大模型架构", "Agent Harness"],
            },
            "scoring": {
                "prior_weight": 3,
                "daily_applied_cap": 1,
                "a2_cooldown_days": [1, 1, 2, 3, 8, 15, 30, 30, 90],
            },
            "created_at": "2026-12-11T12:00:00+08:00",
            "updated_at": "2026-12-11T12:00:00+08:00",
        }
        cfg = KnowTreeConfig.from_dict(raw)
        assert cfg.to_dict() == raw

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
                                    "stage": 10,
                                    "last_applied_date": None,
                                    "last_seen_at": "2026-12-11T20:15:00+08:00",
                                    "evidence_count": 1,
                                    "notes": ["曾混淆条件变量虚假唤醒与丢失唤醒"],
                                    "related_ids": [],
                                    "children": [],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        course = Course.from_dict(raw)
        assert course.to_dict() == raw
        lock = course.modules[0].children[0]
        assert isinstance(lock, GroupNode)
        assert lock.is_leaf is False
        leaf = lock.children[0]
        assert isinstance(leaf, LeafNode)
        assert leaf.is_leaf is True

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
            "stage_before": 10,
            "stage_after": 10,
            "status": "applied",
            "skip_reason": None,
            "note": "询问条件变量为何会丢失唤醒",
            "course_mastery_after": 58,
        }
        entry = ChangelogEntry.from_dict(raw)
        assert entry.to_dict() == raw
        assert ChangelogEntry.from_json_line(entry.to_json_line()).to_dict() == raw

    def test_cold_start_and_added_course_factories(self) -> None:
        cs = Course.create_cold_start(
            course_id="cs_os",
            discipline="计算机科学",
            name="操作系统",
            initial_rating=60,
            module_specs=[("proc", "进程"), ("mem", "内存")],
        )
        assert cs.origin == CourseOrigin.COLD_START
        assert cs.ceiling_mode == CeilingMode.FULL
        assert cs.computed_mastery == 60
        assert all(m.prior == 60 and m.computed_mastery == 60 for m in cs.modules)

        added = Course.create_added(
            course_id="topic_agent",
            discipline="前沿科研专题",
            name="AI Agents",
            initial_rating=10,
            module_specs=[("plan", "规划"), ("tools", "工具调用")],
        )
        assert added.origin == CourseOrigin.ADDED
        assert added.ceiling_mode == CeilingMode.A2
        assert added.computed_mastery == 10
        assert all(m.prior == 10 and m.computed_mastery == 10 for m in added.modules)

    def test_model_invariants_reject_invalid_states(self) -> None:
        # mastery > ceiling
        with pytest.raises(ValueError):
            LeafNode(id="bad", name="Bad", mastery=50, ceiling=30, stage=3)

        # float mastery rejected (strict integer policy)
        with pytest.raises(TypeError):
            LeafNode(id="bad", name="Bad", mastery=50.0, ceiling=100, stage=10)  # type: ignore[arg-type]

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

        # Invalid ScoringConfig cooldown length
        with pytest.raises(ValueError):
            ScoringConfig(a2_cooldown_days=[1, 2, 3])
