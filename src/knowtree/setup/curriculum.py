"""Prompt construction for curriculum generation."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from knowtree.core.models import CourseOrigin, UserProfile
from knowtree.core.templates import (
    MAX_CONCEPT_NAME_LEN, MAX_CONCEPTS_PER_MODULE, MAX_SPEC_MODULES, MAX_TOTAL_CONCEPTS,
)


def build_curriculum_prompt(*, course_entry: Mapping[str, Any], spec_path: Path,
                            user: UserProfile, existing_disciplines: Sequence[str],
                            today_date: str | None = None,
                            previous_error: str | None = None) -> str:
    day = today_date or datetime.now().date().isoformat()
    year = day[:4]
    disciplines = ", ".join(existing_disciplines) or "数学基础、计算机系统、大模型与系统前沿"
    stage = ("cold_start/full" if course_entry["origin"] == CourseOrigin.COLD_START.value
             else "added/ebbinghaus")
    lines = [
        "构建 KnowTree 课程大纲 Spec。直接检索并写入 JSON，不要向用户提问。",
        f"课程：{course_entry['name']}；course_id：{course_entry['course_id']}",
        f"用户已确认评分：{course_entry['initial_rating']}；学习模式：{stage}",
        f"用户：{user.education} · {user.major}；优先复用学科：{disciplines}；日期：{day}。",
        f"优先查找 {year} 年或最新学期的官方课程目录、官方仓库和权威教材。",
        "保留官方章节/单元边界、名称、编号与顺序；只去除日程和行政噪声。",
        "没有明确官方目录时才归纳 5–10 个概念模块。每门课最多 "
        f"{MAX_SPEC_MODULES} 个模块，每个模块 3–{MAX_CONCEPTS_PER_MODULE} 个概念，"
        f"共不超过 {MAX_TOTAL_CONCEPTS} 个；概念名不超过 {MAX_CONCEPT_NAME_LEN} 字符，不能含斜线。",
        "使用可追溯的 1–3 个权威原始 HTTPS 来源。课程字段包括 course_id、discipline、name、origin、ceiling_mode、initial_rating、sources、modules；模块字段包括 id、name、concepts。",
        f"将 UTF-8 JSON 写到 {spec_path}，自动创建父目录。不要导入课程；调用方会校验和保存。",
    ]
    if previous_error:
        lines.extend(["上次 Spec 校验失败，请修正并覆盖同一个文件。", previous_error])
    return "\n".join(lines)
