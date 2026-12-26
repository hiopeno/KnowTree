from __future__ import annotations

import json
from pathlib import Path

from knowtree.cli import build_parser, main
from knowtree.core.models import CourseOrigin, Signal, UserProfile
from knowtree.core.storage import KnowTreeStore
from knowtree.core.templates import build_custom_course


def run(args: list[str]) -> tuple[int, str, str]:
    out: list[str] = []
    err: list[str] = []
    code = main(args, output_fn=out.append, error_fn=err.append)
    return code, "\n".join(out), "\n".join(err)


def make_store(path: Path) -> KnowTreeStore:
    store = KnowTreeStore(path)
    course = build_custom_course(
        course_id="course_a", discipline="工程", name="课程甲", initial_rating=0,
        modules=[{"id": "runtime", "name": "运行时", "concepts": ["REPL"]}],
        origin=CourseOrigin.COLD_START,
    )
    store.initialize_cold_start(user=UserProfile(education="研究生", major="计算机"),
                                courses=[course], today="2026-12-13")
    return store


def test_cli_exposes_learning_commands_and_briefing_inbox() -> None:
    parser = build_parser()
    commands = set(parser._subparsers._group_actions[0].choices)
    assert commands == {"summary", "get", "search", "update", "set", "import-course",
                        "review", "history", "export-viz", "briefing"}


def test_summary_get_update_set_and_search_contract(tmp_path: Path) -> None:
    store = make_store(tmp_path / "data")
    code, output, error = run(["summary", "--data-dir", str(store.data_dir), "--date", "2026-12-13", "--json"])
    assert code == 0, error
    summary = json.loads(output)
    assert summary["courses"][0]["modules"][0]["name"] == "运行时"

    original = store.list_courses
    calls = {"count": 0}
    def counting_list():
        calls["count"] += 1
        return original()
    store.list_courses = counting_list
    from knowtree.core.queries import build_get_payload
    batch = build_get_payload(store, ["课程甲", "课程甲/运行时/REPL", "不存在/模块"])
    assert calls["count"] == 1
    assert batch["count"] == 2 and len(batch["errors"]) == 1
    assert all("node_kind" in item for item in batch["items"])

    code, output, error = run([
        "update", "--data-dir", str(store.data_dir), "--path", "课程甲/运行时/REPL",
        "--signal", "applied", "--learned", "对话历史与上下文可以分离保存",
        "--context", "KnowTree 调试", "--date", "2026-12-13", "--json",
    ])
    assert code == 0, error
    assert json.loads(output)["updates"][0]["learned"] == "对话历史与上下文可以分离保存"
    code, output, error = run(["get", "--data-dir", str(store.data_dir),
                               "课程甲/运行时/REPL", "--json"])
    assert code == 0, error
    got = json.loads(output)["items"][0]
    assert got["misconceptions"] == []
    assert got["insights"] == []
    assert got["learned_points"][0]["content"] == "对话历史与上下文可以分离保存"
    assert got["contexts"][0]["context"] == "KnowTree 调试"
    code, output, error = run(["get", "--data-dir", str(store.data_dir),
                               "课程甲/运行时/REPL"])
    assert code == 0 and "要点 [" in output and "对话历史与上下文可以分离保存" in output and "背景 [" in output and "KnowTree 调试" in output, error
    assert output.index("要点 [") < output.index("背景 [")

    code, output, error = run([
        "update", "--data-dir", str(store.data_dir), "--path", "课程甲/运行时/REPL",
        "--signal", "applied", "--insight", "REPL 本质是把执行态留在独立进程中持久化",
        "--date", "2026-12-13", "--json",
    ])
    assert code == 0, error
    assert json.loads(output)["updates"][0]["insight"] == "REPL 本质是把执行态留在独立进程中持久化"
    code, output, error = run(["get", "--data-dir", str(store.data_dir), "课程甲/运行时/REPL"])
    assert code == 0 and "感悟 [" in output and "REPL 本质是把执行态留在独立进程中持久化" in output, error
    code, output, error = run(["search", "--data-dir", str(store.data_dir), "执行态留在独立进程", "--json"])
    assert code == 0 and json.loads(output)["results"][0]["matched_in"] == "insight", error
    code, hist_insight, error = run(["history", "--data-dir", str(store.data_dir), "--date", "2026-12-13"])
    assert code == 0 and "感悟：REPL 本质是把执行态留在独立进程中持久化" in hist_insight, error

    attachment = tmp_path / "课堂论文.pdf"
    attachment.write_bytes(b"pdf bytes")
    code, output, error = run([
        "update", "--data-dir", str(store.data_dir), "--path", "课程甲/运行时/REPL",
        "--signal", "applied", "--learned", "对话历史与上下文可以分离保存",
        "--context", "KnowTree 调试", "--source", str(attachment), "--source",
        "https://example.org/repl", "--date", "2026-12-13", "--json",
    ])
    assert code == 0, error
    outcome = json.loads(output)["updates"][0]
    assert [s["kind"] for s in outcome["sources"]] == ["file", "url"]
    assert store.source_dir.joinpath(outcome["sources"][0]["ref"]).read_bytes() == b"pdf bytes"
    assert ".index.json" in [p.name for p in store.source_dir.iterdir()]
    assert store.source_dir.joinpath("2026-12", "links.md").is_file()
    code, search_json, error = run(["search", "--data-dir", str(store.data_dir), "课堂论文.pdf", "--json"])
    assert code == 0, error
    assert json.loads(search_json)["results"][0]["matched_in"] == "source"
    code, search_json, error = run(["search", "--data-dir", str(store.data_dir), "example.org/repl", "--json"])
    assert code == 0, error
    assert json.loads(search_json)["results"][0]["matched_in"] == "source"

    code, text_output, error = run(["get", "--data-dir", str(store.data_dir), "课程甲"])
    assert code == 0, error
    assert "[课程] 课程甲" in text_output and "ceiling_mode=" in text_output

    code, output, error = run(["update", "--data-dir", str(store.data_dir),
                               "--path", "课程甲/运行时/REPL", "--signal", "applied",
                               "--date", "2026-12-13", "--json"])
    assert code == 0, error
    assert json.loads(output)["updates"][0]["after"] == 10
    code, output, error = run(["set", "--data-dir", str(store.data_dir),
                               "--path", "课程甲/运行时/REPL", "--value", "30", "--json"])
    assert code == 0, error
    code, output, error = run([
        "update", "--data-dir", str(store.data_dir), "--path", "课程甲/运行时/REPL",
        "--signal", "exposed", "--learned", "交互式读取-求值-打印循环",
        "--context", "论文导读：第 2 节工具环境介绍", "--date", "2026-12-13", "--json",
    ])
    assert code == 0, error
    exposed_out = json.loads(output)["updates"][0]
    assert exposed_out["signal"] == "exposed" and exposed_out["before"] == 30 and exposed_out["after"] == 30
    code, hist_text, error = run(["history", "--data-dir", str(store.data_dir), "--date", "2026-12-13"])
    assert code == 0 and "涉猎 1" in hist_text, error
    code, output, error = run(["search", "--data-dir", str(store.data_dir), "REPL", "--json"])
    assert code == 0 and json.loads(output)["results"]


def test_cli_batch_sources_and_invalid_source_are_atomic(tmp_path: Path) -> None:
    store = make_store(tmp_path / "data")
    attachment = tmp_path / "batch-source.txt"
    attachment.write_text("source body", encoding="utf-8")
    batch = [{
        "path": "课程甲/运行时/REPL", "signal": "applied", "learned": "流式读取脚本",
        "context": "命令行示例", "sources": [{"ref": str(attachment)}],
    }]
    code, output, error = run([
        "update", "--data-dir", str(store.data_dir), "--batch-json",
        json.dumps(batch, ensure_ascii=False), "--date", "2026-12-14", "--json",
    ])
    assert code == 0, error
    assert json.loads(output)["updates"][0]["sources"][0]["label"] == "batch-source.txt"
    code, got, error = run(["get", "--data-dir", str(store.data_dir), "课程甲/运行时/REPL", "--json"])
    assert code == 0, error
    assert json.loads(got)["items"][0]["contexts"][0]["sources"][0]["label"] == "batch-source.txt"

    invalid = [{"path": "课程甲/运行时/REPL", "signal": "applied",
                "sources": [{"ref": "javascript:alert(1)"}]}]
    code, _, error = run([
        "update", "--data-dir", str(store.data_dir), "--batch-json",
        json.dumps(invalid), "--json",
    ])
    assert code == 1 and "ERR_INVALID_ARGUMENT" in error


def test_import_builtin_review_history_and_export_viz(tmp_path: Path, monkeypatch) -> None:
    data = tmp_path / "data"
    make_store(data)
    code, output, error = run(["import-course", "--data-dir", str(data), "--builtin", "CS336",
                               "--rating", "0", "--json"])
    assert code == 0, error
    assert json.loads(output)["module_count"] > 0

    code, output, error = run(["review", "--data-dir", str(data), "--date", "2026-12-14", "--json"])
    assert code == 0 and "items" in json.loads(output), error
    code, output, error = run([
        "update", "--data-dir", str(data), "--path",
        "CS336/GPU 与 TPU 硬件体系结构（GPUs & TPUs）/新暴露节点",
        "--signal", "exposed", "--date", "2026-12-13", "--json",
    ])
    assert code == 0, error
    code, output, error = run(["review", "--data-dir", str(data), "--date", "2026-12-14", "--json"])
    assert code == 0 and any(item["name"] == "新暴露节点" for item in json.loads(output)["items"]), error
    for idx in (1, 2):
        code, _, error = run([
            "update", "--data-dir", str(data), "--path",
            f"CS336/GPU 与 TPU 硬件体系结构（GPUs & TPUs）/巩固节点{idx}",
            "--signal", "exposed", "--date", "2026-12-13", "--json",
        ])
        assert code == 0, error
    code, output, error = run([
        "review", "--data-dir", str(data), "--date", "2026-12-14",
        "--limit", "2", "--exclude-path", "CS336/GPU 与 TPU 硬件体系结构（GPUs & TPUs）/新暴露节点",
        "--json",
    ])
    assert code == 0, error
    rev_payload = json.loads(output)
    assert rev_payload["total_eligible"] == 3 and rev_payload["count"] == 2
    assert all(item["name"] != "新暴露节点" for item in rev_payload["items"])
    code, md_output, error = run(["review", "--data-dir", str(data), "--date", "2026-12-14", "--limit", "2"])
    assert code == 0, error
    assert "今日共可涨分：**3** 项" in md_output and "本次按最近变更展示：**2** 项" in md_output
    code, output, error = run(["history", "--data-dir", str(data), "--date", "2026-12-13", "--json"])
    assert code == 0 and "timeline" in json.loads(output), error

    opened = []
    monkeypatch.setattr("knowtree.cli.open_in_browser", lambda path: opened.append(path) or True)
    out = tmp_path / "dashboard.html"
    code, output, error = run(["export-viz", "--data-dir", str(data), "--output", str(out), "--open", "--json"])
    assert code == 0 and out.exists(), error
    assert opened and json.loads(output)["opened"] is True

    code, output, error = run(["import-course", "--data-dir", str(data),
                               "--builtin", "线性代数", "--json"])
    assert code == 0, error
    assert json.loads(output)["course"]["initial_rating"] == 0
    spec_path = tmp_path / "new_course.json"
    spec_path.write_text(json.dumps({
        "course_id": "spec_import", "discipline": "工程", "name": "Spec 导入",
        "origin": "added", "ceiling_mode": "ebbinghaus", "initial_rating": 10,
        "modules": [{"id": "core", "name": "核心", "concepts": ["概念"]}],
    }, ensure_ascii=False), encoding="utf-8")
    code, output, error = run(["import-course", "--data-dir", str(data),
                               "--spec", str(spec_path), "--json"])
    assert code == 0, error
    assert json.loads(output)["course"]["course_id"] == "spec_import"
    code, output, error = run(["history", "--data-dir", str(data), "--filter-date",
                               "2026-12-13", "--json"])
    assert code == 0 and all(x["date"] == "2026-12-13" for x in json.loads(output)["timeline"]), error


def test_invalid_batch_object_and_cli_error_code(tmp_path: Path) -> None:
    make_store(tmp_path / "data")
    code, _, error = run(["update", "--data-dir", str(tmp_path / "data"),
                          "--batch-json", '{"signal":"applied"}', "--json"])
    assert code == 1
    assert json.loads(error)["error"]["code"] == "ERR_INVALID_ARGUMENT"
    code, _, error = run(["update", "--data-dir", str(tmp_path / "data"),
                          "--batch-json", '{"path":"课程甲/运行时/REPL","signal":"applied","learned":3}', "--json"])
    assert code == 1 and json.loads(error)["error"]["code"] == "ERR_INVALID_ARGUMENT"
