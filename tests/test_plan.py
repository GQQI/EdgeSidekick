from __future__ import annotations

from metateam.runtime.plan import (
    _PLAN_SYSTEM,
    coalesce_layered_writes,
    generate_plan,
    parse_goal_ready_reply,
    parse_needs_plan_reply,
)


def test_parse_goal_ready_json() -> None:
    assert parse_goal_ready_reply('{"ready": true, "reason": "named file"}') is True
    assert parse_goal_ready_reply('{"ready": false, "reason": "no object"}') is False
    assert parse_goal_ready_reply("not json") is None
    assert parse_goal_ready_reply("") is None


def test_parse_goal_ready_fenced() -> None:
    raw = '```json\n{"ready": false, "reason": "fragment"}\n```'
    assert parse_goal_ready_reply(raw) is False


def test_parse_needs_plan_still_works() -> None:
    assert parse_needs_plan_reply('{"plan": false}') is False
    assert parse_needs_plan_reply('{"plan": true, "reason": "refactor"}') is True


def test_plan_prompt_writes_a_new_file_once_then_verifies() -> None:
    assert "skeleton step" in _PLAN_SYSTEM
    assert "one verification task" in _PLAN_SYSTEM
    assert "one task per item" in _PLAN_SYSTEM


def test_single_new_file_layers_collapse_to_one_write_then_verify() -> None:
    tasks = [
        {
            "id": "1",
            "title": "搭建 app.html 骨架并跑通渲染循环",
            "detail": "写入骨架。CDN 示例 three@0.160.0/build/three.module.js。本步不生成玩法。",
            "status": "pending",
        },
        {
            "id": "2",
            "title": "实现世界数据",
            "detail": "在同一文件里加地形与网格。",
            "status": "pending",
        },
        {
            "id": "3",
            "title": "实现操作与存档",
            "detail": "补上键鼠和本地存档。",
            "status": "pending",
        },
        {
            "id": "4",
            "title": "浏览器验证",
            "detail": "打开页面，确认能玩。",
            "status": "pending",
        },
    ]
    shape = {
        "reuse": "工作区无既有代码，全部落在 E:/work/app.html",
        "create_only_if": "只允许新建 app.html 一个文件",
        "why_not_smaller": "分层可验证，合并会反复重写",
    }
    out = coalesce_layered_writes(tasks, shape)
    assert len(out) == 2
    assert out[0]["title"] == "写完 app.html"
    assert "地形" in out[0]["detail"]
    assert "存档" in out[0]["detail"]
    assert "one write_file" in out[0]["detail"]
    assert out[1]["title"] == "浏览器验证"


def test_distinct_files_stay_separate_and_same_file_steps_merge() -> None:
    tasks = [
        {"id": "1", "title": "创建 server.js", "detail": "Express API", "status": "pending"},
        {"id": "2", "title": "创建 public/index.html", "detail": "入口页面", "status": "pending"},
        {
            "id": "3",
            "title": "实现 public/js/game.js 引擎",
            "detail": "循环和碰撞",
            "status": "pending",
        },
        {"id": "4", "title": "在 game.js 里补关卡", "detail": "地图和敌人", "status": "pending"},
        {"id": "5", "title": "测试游戏流程", "detail": "启动服务器并在浏览器试玩", "status": "pending"},
    ]
    shape = {"reuse": "none yet", "create_only_if": "所有文件全新创建"}
    out = coalesce_layered_writes(tasks, shape)
    assert len(out) == 4
    assert "server.js" in out[0]["title"]
    assert "index.html" in out[1]["title"]
    assert out[2]["title"] == "写完 game.js"
    assert "碰撞" in out[2]["detail"] and "敌人" in out[2]["detail"]
    assert out[3]["title"] == "测试游戏流程"


class _SequencePlanLLM:
    """Returns queued JSON replies; the last reply repeats once the queue empties."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls = 0

    def complete_text(self, system: str, user: str, temperature: float = 0.0) -> str:
        self.calls += 1
        if self.replies:
            return self.replies.pop(0)
        return "{}"


def _single_task_json() -> str:
    return '{"summary": "写登录页", "tasks": [{"title": "写 login.html", "detail": "完整实现页面"}]}'


def test_generate_plan_retries_when_planner_returns_one_task() -> None:
    llm = _SequencePlanLLM(
        [
            _single_task_json(),
            '{"summary": "写登录页", "tasks": ['
            '{"title": "写 login.html", "detail": "完整实现页面"}, '
            '{"title": "验证页面", "detail": "打开页面确认可用"}]}',
        ]
    )
    plan = generate_plan(llm, "做一个登录页")
    assert llm.calls == 2
    assert len(plan["tasks"]) == 2
    assert plan["tasks"][-1]["title"] == "验证页面"


def test_generate_plan_appends_verification_when_planner_keeps_one_task() -> None:
    llm = _SequencePlanLLM([_single_task_json(), _single_task_json()])
    plan = generate_plan(llm, "做一个登录页")
    assert llm.calls == 2
    assert len(plan["tasks"]) == 2
    # The fallback must be a verification step, not a hardcoded catch-all task.
    assert plan["tasks"][1]["title"] == "验证结果"
    assert "分析需求并执行" not in [t["title"] for t in plan["tasks"]]


def test_generate_plan_derives_tasks_from_goal_when_planner_returns_nothing() -> None:
    llm = _SequencePlanLLM(["{}", "{}"])
    plan = generate_plan(llm, "做一个登录页\n再加一个页脚")
    assert len(plan["tasks"]) == 2
    titles = [t["title"] for t in plan["tasks"]]
    assert "分析需求并执行" not in titles
    assert titles[0] == "做一个登录页"
    assert titles[1] == "验证结果"


def test_generate_plan_splits_listed_items_when_planner_returns_one_task() -> None:
    goal = "请分别完成：\n1. 写登录页\n2. 写注册页\n3、加页脚\n- 记住我"
    llm = _SequencePlanLLM([_single_task_json(), _single_task_json()])
    plan = generate_plan(llm, goal)
    assert llm.calls == 2
    titles = [t["title"] for t in plan["tasks"]]
    assert titles[:4] == ["写登录页", "写注册页", "加页脚", "记住我"]
    assert titles[-1] == "验证结果"


def test_generate_plan_keeps_planner_tasks_that_cover_the_list() -> None:
    llm = _SequencePlanLLM(
        [
            _single_task_json(),
            '{"summary": "四件事", "tasks": ['
            '{"title": "写登录页", "detail": "完整表单"}, '
            '{"title": "写注册页", "detail": "校验邮箱"}, '
            '{"title": "加页脚", "detail": "版权"}, '
            '{"title": "记住我", "detail": "本地存储"}]}',
        ]
    )
    plan = generate_plan(
        llm, "请分别完成：\n1. 写登录页\n2. 写注册页\n3. 加页脚\n4. 记住我"
    )
    assert llm.calls == 2
    assert [t["title"] for t in plan["tasks"]] == ["写登录页", "写注册页", "加页脚", "记住我"]
    assert plan["tasks"][0]["detail"] == "完整表单"


def test_generate_plan_keeps_eight_listed_items() -> None:
    items = [f"任务{i}" for i in range(1, 9)]
    goal = "\n".join(f"{i}. {name}" for i, name in enumerate(items, 1))
    llm = _SequencePlanLLM(["{}", "{}"])
    plan = generate_plan(llm, goal)
    assert [t["title"] for t in plan["tasks"]] == items


def test_generate_plan_raises_when_the_planner_never_answers() -> None:
    class _Down:
        def complete_text(self, system: str, user: str, temperature: float = 0.0) -> str:
            raise RuntimeError("down")

    try:
        generate_plan(_Down(), "1. 写登录页\n2. 写注册页")
    except RuntimeError as exc:
        assert str(exc) == "down"
    else:
        raise AssertionError("planner failure was turned into a fake plan")

