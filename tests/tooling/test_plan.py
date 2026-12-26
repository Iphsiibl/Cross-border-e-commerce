"""Exercise the same on-disk format that contributors copy into specs/."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "docs/development/example"


@pytest.fixture
def repo(tmp_path):
    shutil.copytree(EXAMPLE, tmp_path / "specs")
    req = tmp_path / "docs/requirements"
    req.mkdir(parents=True)
    (req / "open-questions.md").write_text(
        "| Q-900 | FR-900 | 待确认 | 产品 | 需要哪些字段？ | 返工 | — |\n", encoding="utf-8"
    )
    (tmp_path / "scripts").mkdir()
    shutil.copy2(ROOT / "scripts/plan.py", tmp_path / "scripts")
    return tmp_path


def run(root, *args, ok=True):
    result = subprocess.run(
        [sys.executable, str(root / "scripts/plan.py"), *args],
        cwd=root,
        capture_output=True,
        encoding="utf-8",
    )
    output = result.stdout + result.stderr
    assert result.returncode == (0 if ok else 1), output
    assert "Traceback" not in output
    return output


def edit(root, change):
    index = root / "specs/index.yaml"
    data = yaml.safe_load(index.read_text(encoding="utf-8"))
    change(data["tasks"])
    index.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def test_empty_backlog_is_not_example(repo):
    shutil.rmtree(repo / "specs")
    (repo / "specs").mkdir()
    (repo / "specs/index.yaml").write_text("tasks: {}\n", encoding="utf-8")
    run(repo, "sync")
    assert "0 FR" in run(repo, "check")
    plan = run(repo, "plan")
    assert "scope.md" in plan and "Q-900" in plan
    assert "T-901" not in (repo / "docs/requirements/traceability-matrix.md").read_text(encoding="utf-8")


def test_example_is_runnable_and_read_only():
    output = run(ROOT, "plan", "--example")
    assert "示例" in output and "可启动：T-901" in output
    assert "T-902, T-903" in output
    assert "T-901 → T-902 → T-904" in output
    assert "禁止" in run(ROOT, "sync", "--example", ok=False)


def test_context_and_matrix_drift(repo):
    text = run(repo, "show", "T-902")
    assert all(key in text for key in ["FR-900", "ACC-902", "T-901", "TODO", "pytest"])
    assert "ACC-903" not in text
    assert "T-999" in run(repo, "show", "T-999", ok=False)
    assert "sync" in run(repo, "check", ok=False)
    run(repo, "sync")
    run(repo, "check")
    matrix = repo / "docs/requirements/traceability-matrix.md"
    original = matrix.read_bytes()
    run(repo, "sync")
    assert matrix.read_bytes() == original
    assert "ACC-902" in original.decode("utf-8")
    edit(repo, lambda t: t["T-901"].update(status="IN_PROGRESS"))
    assert "sync" in run(repo, "check", ok=False)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda t: t["T-901"].update(depends_on=["T-904"]), "循环"),
        (lambda t: t["T-901"].update(depends_on=["T-999"]), "T-999"),
        (lambda t: t["T-901"].update(accepts=["ACC-999"]), "ACC-999"),
        (lambda t: t.pop("T-904"), "ACC-904"),
        (lambda t: t["T-901"].update(status="FINISHED"), "status"),
        (lambda t: t["T-901"].update(status="DONE"), "tests"),
        (lambda t: t["T-901"].update(status="BLOCKED"), "reason"),
        (lambda t: t["T-901"].update(reason="unavailable"), "reason"),
        (lambda t: t["T-901"].update(status="IN_REVIEW", tests=["missing.py"]), "missing.py"),
        (lambda t: t["T-902"].update(status="IN_PROGRESS"), "T-901"),
        (lambda t: t["T-901"].update(questions=["Q-999"]), "Q-999"),
        (lambda t: t["T-901"].update(write_scope=["../other"]), "write_scope"),
        (lambda t: t["T-901"].update(verify=""), "verify"),
        (lambda t: t["T-901"].update(depends_onn=[]), "depends_onn"),
        (lambda t: t["T-901"].update(days=0), "days"),
    ],
)
def test_reject_inconsistent_tasks(repo, change, message):
    edit(repo, change)
    assert message in run(repo, "sync", ok=False)
    assert not (repo / "docs/requirements/traceability-matrix.md").exists()


def test_duplicate_yaml_and_duplicate_acceptance(repo):
    fr = repo / "specs/library/FR-900.yaml"
    content = fr.read_text(encoding="utf-8")
    fr.write_text(content + "\ntitle: duplicate\n", encoding="utf-8")
    assert "title" in run(repo, "sync", ok=False)
    fr.with_name("FR-901.yaml").write_text(content, encoding="utf-8")
    fr.write_text(content, encoding="utf-8")
    assert "ACC-901" in run(repo, "sync", ok=False)


def test_only_affected_task_waits_and_no_concurrent_write_conflict(repo):
    def complete_contract(tasks):
        tasks["T-901"].update(status="DONE", tests=["tests/contract.py"], evidence="复核记录 R1")
        tasks["T-902"]["questions"] = ["Q-900"]

    (repo / "tests").mkdir()
    (repo / "tests/contract.py").write_text("# fixture", encoding="utf-8")
    edit(repo, complete_contract)
    plan = run(repo, "plan")
    assert "可启动：T-903" in plan and "Q-900" in plan
    assert "需要哪些字段" in run(repo, "show", "T-902")
    edit(repo, lambda t: t["T-902"].update(status="IN_PROGRESS"))
    assert "Q-900" in run(repo, "plan", ok=False)
    questions = repo / "docs/requirements/open-questions.md"
    questions.write_text(
        questions.read_text(encoding="utf-8").replace("待确认", "已确认").replace("—", "产品确认记录 R2"),
        encoding="utf-8",
    )
    assert "可启动：T-903" in run(repo, "plan")
    edit(repo, lambda t: t["T-903"].update(write_scope=["backend"]))
    assert "写入冲突" in run(repo, "plan")
    edit(repo, lambda t: t["T-903"].update(status="IN_PROGRESS"))
    assert "写入冲突" in run(repo, "plan", ok=False)


def test_closed_question_waits_for_manual_restart(repo):
    edit(repo, lambda t: t["T-901"].update(status="BLOCKED", questions=["Q-900"]))
    assert "可启动：无" in run(repo, "plan")
    table = repo / "docs/requirements/open-questions.md"
    table.write_text(table.read_text(encoding="utf-8").replace("待确认", "已确认"), encoding="utf-8")
    assert "确认依据" in run(repo, "plan", ok=False)
    table.write_text(table.read_text(encoding="utf-8").replace("—", "记录 R2"), encoding="utf-8")
    plan = run(repo, "plan")
    assert "复核后恢复" in plan and "可启动：无" in plan


def test_next_question_table_keeps_history_and_blocks_only_relevant_tasks(repo):
    first = repo / "docs/requirements/open-questions.md"
    first.write_text("| Q-900 | FR-900 | 已确认 | 产品 | 旧问题 | 返工 | R1 |\n", encoding="utf-8")
    second = first.with_name("open-questions-02.md")
    second.write_text("| Q-901 | FR-900 | 待确认 | 产品 | 新问题 | 返工 | — |\n", encoding="utf-8-sig")
    (first.parent / "open-questions-v1.1.md").write_text(
        "| Q-902 | FR-900 | 已确认 | 产品 | 版本问题 | 返工 | R2 |\n", encoding="utf-8"
    )
    edit(repo, lambda t: t["T-901"].update(questions=["Q-900", "Q-901", "Q-902"]))
    plan = run(repo, "plan")
    assert "可启动：无" in plan and "Q-901 待确认" in plan and "旧问题" not in plan
    context = run(repo, "show", "T-901")
    assert "Q-900 已确认 旧问题" in context and "Q-901 待确认 新问题" in context
    second.write_text("| Q-901 | FR-900 | 已确认 | 产品 | 新问题 | 返工 | R2 |\n", encoding="utf-8")
    assert "版本问题" in run(repo, "show", "T-901")
    assert "可启动：T-901" in run(repo, "plan")
    run(repo, "sync")
    run(repo, "check")


def test_duplicate_question_across_tables_is_rejected(repo):
    table = repo / "docs/requirements/open-questions.md"
    table.with_name("open-questions-v1.6.md").write_bytes(table.read_bytes())
    assert "重复 Q-900" in run(repo, "plan", ok=False)


def test_shared_acceptance_needs_all_tasks_and_evidence(repo):
    def shared(tasks):
        for task in tasks.values():
            del task["days"]
        tasks["T-902"]["accepts"].append("ACC-901")
        tasks["T-901"].update(status="DONE", tests=["tests/query.py"])

    (repo / "tests").mkdir()
    (repo / "tests/query.py").touch()
    edit(repo, shared)
    assert "evidence" in run(repo, "sync", ok=False)
    edit(repo, lambda t: t["T-901"].update(evidence="R1"))
    assert "3 个任务，未估时" in run(repo, "plan")
    run(repo, "sync")
    matrix = repo / "docs/requirements/traceability-matrix.md"
    rows = [s for s in matrix.read_text(encoding="utf-8").splitlines() if "ACC-901" in s]
    assert len(rows) == 2 and all("待验收" in s for s in rows)
    edit(repo, lambda t: t["T-902"].update(status="DONE", tests=["tests/query.py"], evidence="R2"))
    run(repo, "sync")
    rows = [s for s in matrix.read_text(encoding="utf-8").splitlines() if "ACC-901" in s]
    assert len(rows) == 2 and all("已通过" in s for s in rows)


def test_concurrent_cli_handoffs_keep_matrix_consistent(repo):
    with ThreadPoolExecutor(max_workers=4) as pool:
        writes = [pool.submit(run, repo, "sync") for _ in range(4)]
        for result in writes:
            assert "4 ACC" in result.result()
        requests = [
            pool.submit(run, repo, "check"),
            pool.submit(run, repo, "plan"),
            pool.submit(run, repo, "show", "T-902"),
            pool.submit(run, repo, "sync"),
        ]
        for result, expected in zip(requests, ["4 ACC", "T-904", "ACC-902", "4 ACC"]):
            assert expected in result.result()
    run(repo, "check")
