"""校验规格与任务，查看依赖计划或生成追踪矩阵。"""

import argparse
from graphlib import CycleError, TopologicalSorter
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sys
from tempfile import NamedTemporaryFile
from time import sleep

try:
    import yaml
except ModuleNotFoundError:
    sys.exit("缺少 PyYAML，请在仓库根目录运行 python -m pip install -r scripts/requirements.txt")

ROOT = Path(__file__).resolve().parents[1]
REQ = ROOT / "docs/requirements"
MATRIX = REQ / "traceability-matrix.md"
ACTIVE = {"IN_PROGRESS", "IN_REVIEW"}
REQUIRED = {"title", "status", "accepts", "depends_on", "write_scope", "verify"}
OPTIONAL = {"days", "questions", "reason", "tests", "evidence"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


class UniqueLoader(yaml.SafeLoader):
    """A repeated key must never silently replace a requirement or task."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            name = self.construct_object(key, deep=deep)
            require(isinstance(name, str), f"键须为字符串，行 {key.start_mark.line + 1}")
            require(name not in seen, f"重复键 {name}，行 {key.start_mark.line + 1}")
            seen.add(name)
        return super().construct_mapping(node, deep=deep)


def load(path):
    try:
        obj = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=UniqueLoader)
        require(isinstance(obj, dict), "顶层必须是映射")
        return obj
    except (ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def is_text(value):
    return isinstance(value, str) and bool(value.strip())


def fields(obj, required, optional, name):
    require(isinstance(obj, dict), f"{name} 必须是映射")
    require(required <= obj.keys(), f"{name} 缺少字段 {sorted(required - obj.keys())}")
    extra = obj.keys() - required - optional
    require(not extra, f"{name} 未知字段 {sorted(extra)}")


def read_specs(folder):
    specs, criteria = {}, {}
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path == folder / "index.yaml":
            continue
        if path.suffix.lower() not in {".yaml", ".yml"}:
            continue
        rel = path.relative_to(folder).as_posix()
        require(re.fullmatch(r"[a-z][a-z0-9_]*/FR-[0-9]{3,}\.yaml", rel), f"规格路径无效 {rel}")
        fr = path.stem
        require(fr not in specs, f"重复需求 {fr}")
        data = load(path)
        fields(data, {"title", "source", "rules", "acceptance"}, set(), rel)
        for key in ("title", "source", "rules"):
            require(is_text(data[key]), f"{rel} 缺少有效的 {key}")
        accs = data["acceptance"]
        require(isinstance(accs, dict) and accs, f"{rel} 缺少 acceptance")
        for acc, text in accs.items():
            require(re.fullmatch(r"ACC-[0-9]{3,}", acc) and is_text(text), f"{rel} 验收项无效 {acc}")
            require(acc not in criteria, f"重复验收项 {acc}")
            criteria[acc] = (fr, text)
        specs[fr] = (rel, data)
    return specs, criteria


def read_questions():
    questions = {}
    tables = [REQ / "open-questions.md", REQ / "open-questions-02.md"]
    tables.extend(sorted(REQ.glob("open-questions-v1.[1-6].md")))
    lines = []
    for table in tables:
        if table.exists():
            lines.extend(table.read_text(encoding="utf-8-sig").splitlines())
    for line in lines:
        if not re.match(r"^\s*\|\s*Q", line):
            continue
        cells = [s.strip() for s in line.strip().strip("|").split("|")]
        require(len(cells) == 7 and all(cells), f"问题登记列不完整 {line}")
        qid, _, state, _, question, _, source = cells
        require(re.fullmatch(r"Q-[0-9]{3,}", qid) and qid not in questions, f"问题编号无效或重复 {qid}")
        require(state in {"待确认", "已确认"}, f"{qid} 状态无效")
        require(state != "已确认" or source != "—", f"{qid} 需要确认依据")
        questions[qid] = (state, question)
    return questions


def valid_path(path):
    return (
        not PureWindowsPath(path).anchor
        and "\\" not in path
        and ".." not in PurePosixPath(path).parts
        and path not in {".", "./"}
        and not re.search(r"[*?:\[\]]", path)
    )


def validate_task(tid, task, tasks, criteria, questions):
    require(re.fullmatch(r"T-[0-9]{3,}", tid), f"任务编号无效 {tid}")
    fields(task, REQUIRED, OPTIONAL, tid)
    for key in ("title", "verify", "status", "reason", "evidence"):
        if key in task:
            require(is_text(task[key]), f"{tid} {key} 必须是非空文本")
    for key in ("accepts", "depends_on", "write_scope", "questions", "tests"):
        values = task.get(key, [])
        require(
            isinstance(values, list) and all(map(is_text, values)) and len(values) == len(set(values)),
            f"{tid} {key} 需要无重复的字符串列表",
        )
    for key, known in (("accepts", criteria), ("depends_on", tasks), ("questions", questions)):
        missing = set(task.get(key, [])) - known.keys()
        require(not missing, f"{tid} {key} 引用不存在 {sorted(missing)}")
    require(task["accepts"], f"{tid} accepts 不能为空")
    require(task["write_scope"] and all(map(valid_path, task["write_scope"])), f"{tid} write_scope 无效")
    days = task.get("days", 1)
    require(type(days) is int and days > 0, f"{tid} days 需要正整数")
    status = task["status"]
    require(status in ACTIVE | {"TODO", "BLOCKED", "DONE"}, f"{tid} status 无效")
    pending = [q for q in task.get("questions", []) if questions[q][0] == "待确认"]
    if status == "BLOCKED":
        require(task.get("questions") or task.get("reason"), f"{tid} 需要 reason 或问题编号")
        if not pending and not task.get("reason"):
            pending.append("复核后恢复")
    else:
        require("reason" not in task, f"{tid} 已解除阻塞，请移除 reason")
    if status in ACTIVE or status == "DONE":
        require(not pending, f"{tid} 等待确认 {pending}")
    if status in {"IN_REVIEW", "DONE"}:
        require(task.get("tests"), f"{tid} 缺少 tests")
        for test in task["tests"]:
            require(valid_path(test) and (ROOT / test).is_file(), f"{tid} 测试文件不存在 {test}")
    if status == "DONE":
        require(task.get("evidence"), f"{tid} 缺少验收 evidence")
    return pending


def overlap(first, second):
    for left in map(PureWindowsPath, first["write_scope"]):
        for right in map(PureWindowsPath, second["write_scope"]):
            if left.is_relative_to(right) or right.is_relative_to(left):
                return True
    return False


def analyse(tasks, criteria, questions):
    pending = {i: validate_task(i, t, tasks, criteria, questions) for i, t in tasks.items()}
    uncovered = set(criteria).difference(*(t["accepts"] for t in tasks.values()))
    require(not uncovered, f"缺少对应任务 {sorted(uncovered)}")
    require(len({"days" in t for t in tasks.values()}) <= 1, "days 请统一填写或全部省略")
    graph = TopologicalSorter({i: t["depends_on"] for i, t in tasks.items()})
    try:
        graph.prepare()
    except CycleError as exc:
        raise ValueError("依赖循环 " + " → ".join(exc.args[1])) from exc
    layers, costs, previous = [], {}, {}
    while graph.is_active():
        layer = sorted(graph.get_ready())
        layers.append(layer)
        for tid in layer:
            task = tasks[tid]
            deps = task["depends_on"]
            parent = max(deps, key=costs.get, default=None)
            previous[tid] = parent
            costs[tid] = costs.get(parent, 0) + task.get("days", 1)
            waiting = [d for d in deps if tasks[d]["status"] != "DONE"]
            if task["status"] in ACTIVE or task["status"] == "DONE":
                require(not waiting, f"{tid} 上游未验收 {waiting}")
            pending[tid].extend(waiting)
        graph.done(*layer)

    active = [i for i, t in tasks.items() if t["status"] in ACTIVE]
    for tid, task in tasks.items():
        if task["status"] not in ACTIVE | {"TODO"}:
            continue
        conflicts = [a for a in active if a != tid and overlap(task, tasks[a])]
        if conflicts:
            msg = f"写入冲突 {', '.join(conflicts)}"
            require(tid not in active, f"{tid} {msg}")
            pending[tid].append(msg)
    path = []
    last = max(costs, key=costs.get, default=None)
    while last:
        path.append(last)
        last = previous[last]
    return layers, path[::-1], max(costs.values(), default=0), pending


def render_matrix(specs, criteria, tasks):
    lines = [
        "# 需求追踪与验收矩阵",
        "",
        "由 `python scripts/plan.py sync` 生成。请编辑[任务索引](../../specs/index.yaml)和对应规格。",
        "",
        "每行对应一个验收项与一个任务。该项关联的所有任务都为 `DONE` 才算通过。",
        "",
    ]
    if not criteria:
        lines.append("尚无正式验收项。请先核对[需求来源与范围](scope.md)。")
    else:
        lines.extend(
            [
                "| FR | ACC | 验收条件 | 验收结论 | 任务 | 任务状态 | 实现范围 | 自动化测试 | 验收证据 |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        owners = {acc: [] for acc in criteria}
        for tid, task in sorted(tasks.items()):
            for acc in task["accepts"]:
                owners[acc].append(tid)
        for acc, (fr, criterion) in sorted(criteria.items()):
            accepted = all(tasks[i]["status"] == "DONE" for i in owners[acc])
            for tid in owners[acc]:
                task = tasks[tid]
                row = [
                    f"[{fr}](../../specs/{specs[fr][0]})",
                    acc,
                    criterion,
                    "已通过" if accepted else "待验收",
                    tid,
                    task["status"],
                    "、".join(task["write_scope"]),
                    "、".join(task.get("tests", [])) or "—",
                    task.get("evidence", "—"),
                ]
                lines.append("| " + " | ".join(s.replace("|", r"\|").replace("\n", " ") for s in row) + " |")
    return "\n".join(lines) + "\n"


def write_matrix(content):
    """Readers should only see complete versions, even during a refresh."""
    data = content.encode("utf-8")
    stream = NamedTemporaryFile(dir=REQ, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        for attempt in range(5):
            try:
                if not MATRIX.is_file() or MATRIX.read_bytes() != data:
                    temp.replace(MATRIX)
                return
            except PermissionError:
                # On Windows a concurrent reader may briefly prevent replacement.
                if attempt == 4:
                    raise
                sleep(0.02 * 2**attempt)
    finally:
        temp.unlink(missing_ok=True)


def print_plan(tasks, layers, path, cost, pending):
    if not tasks:
        print("暂无开发任务。先核对 docs/requirements/scope.md 中的首批需求来源。")
        return
    unit = "天" if "days" in tasks[path[0]] else "个任务，未估时"
    print(f"一条关键路径（{cost} {unit}，仅按依赖）：{' → '.join(path)}")
    for n, layer in enumerate(layers, 1):
        print(f"依赖层 {n}：{', '.join(layer)}")
    ready = [i for i, t in tasks.items() if t["status"] == "TODO" and not pending[i]]
    print("可启动：" + (", ".join(ready) or "无"))
    for n, tid in enumerate(ready):
        for other in ready[:n]:
            if overlap(tasks[tid], tasks[other]):
                print(f"写入冲突：{other} 和 {tid} 只能先选一个")
    for tid, task in tasks.items():
        reasons = pending[tid] + ([task["reason"]] if task.get("reason") else [])
        print(
            f"{tid} {task['status']} {task['title']}" + (" ｜ 等待 " + ", ".join(reasons) if reasons else "")
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "sync", "plan", "show"])
    parser.add_argument("task", nargs="?")
    parser.add_argument("--example", action="store_true")
    args = parser.parse_args()
    require(bool(args.task) == (args.action == "show"), "仅 show 需要一个任务编号")
    folder = ROOT / "specs"
    if args.example:
        require(args.action != "sync", "示例禁止写入正式矩阵")
        folder = ROOT / "docs/development/example"
        print("【示例】独立演习数据，不代表正式需求或进度。")
    index = load(folder / "index.yaml")
    fields(index, {"tasks"}, set(), "index.yaml")
    tasks = index["tasks"]
    require(isinstance(tasks, dict), "tasks 必须是映射")
    specs, criteria = read_specs(folder)
    questions = {} if args.example else read_questions()
    layers, path, cost, pending = analyse(tasks, criteria, questions)
    if args.action == "plan":
        print_plan(tasks, layers, path, cost, pending)
        for qid, (state, question) in questions.items():
            if state == "待确认":
                print(f"{qid} 待确认 ｜ {question}")
    elif args.action == "show":
        tid = args.task
        require(tid in tasks, f"找不到任务 {tid}")
        task = tasks[tid]
        print(tid, yaml.safe_dump(task, allow_unicode=True, sort_keys=False), sep="\n")
        print("等待：" + (", ".join(pending[tid]) or "无"))
        for qid in task.get("questions", []):
            print(qid, *questions[qid])
        for fr in sorted({criteria[a][0] for a in task["accepts"]}):
            rel, data = specs[fr]
            print(folder.relative_to(ROOT) / rel, data["title"], data["source"], data["rules"], sep="\n")
            for acc in task["accepts"]:
                if acc in data["acceptance"]:
                    print(acc, data["acceptance"][acc])
    else:
        result = render_matrix(specs, criteria, tasks)
        if args.action == "sync":
            write_matrix(result)
            print("已更新", MATRIX.relative_to(ROOT))
        elif not args.example:
            require(
                MATRIX.is_file() and MATRIX.read_text(encoding="utf-8") == result,
                "矩阵缺失或过期，请运行 python scripts/plan.py sync",
            )
        print(f"结构校验通过：{len(specs)} FR，{len(criteria)} ACC，{len(tasks)} 个任务。")


if __name__ == "__main__":
    # Windows pipes may otherwise use a legacy local encoding.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"校验失败：{error}")
