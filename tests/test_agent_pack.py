import json
from pathlib import Path

from metateam.runtime.agent_pack import PACK_KIND, build_agent_pack
from metateam.runtime.tool_registry import ToolRegistry
from metateam.runtime.tools.agent_pack import register_agent_pack_tools


def test_pack_keeps_drafted_notes_out_of_the_charter() -> None:
    pack = build_agent_pack(
        "\n".join(
            [
                "用户: 你叫审稿，负责看方案是否能落地",
                "助手: 好，我按可落地来看。",
                "用户: 记住：回复先给结论，不要先讲背景",
                "用户: 就用中文，决定不再写英文标题",
            ]
        ),
        name="审稿",
        duty="判断方案能否落地",
        charter="你是审稿。先判断能不能做，再写理由。",
        memory=json.dumps(
            [
                {"title": "回复顺序", "kind": "preference", "text": "先给结论，不要先讲背景。"},
                {"title": "语言", "kind": "decision", "text": "就用中文，不再写英文标题。"},
            ],
            ensure_ascii=False,
        ),
    )
    assert pack["kind"] == PACK_KIND
    assert pack["card"]["name"] == "审稿"
    assert "记住" not in pack["card"]["persona"]
    texts = [item["text"] for item in pack["memory"]]
    assert any("先给结论" in item for item in texts)
    assert any(item["kind"] == "decision" for item in pack["memory"])
    assert any(item["pinned"] for item in pack["memory"])


def test_transcript_is_not_mined_into_documents() -> None:
    pack = build_agent_pack(
        "\n".join(
            [
                "用户: 以后按这个做",
                "1. 先看目标",
                "2. 再列出风险",
                "用户: 记住：回复用表格",
                "这段没有角色前缀，不要当成新的用户要求",
            ]
        ),
        name="流程助手",
        duty="按步骤检查",
        memory="[]",
        playbook="[]",
        journal="[]",
    )
    assert pack["card"]["name"] == "流程助手"
    assert pack["memory"] == []
    assert pack["playbook"] == []
    assert pack["journal"] == []
    joined = json.dumps(pack, ensure_ascii=False)
    assert "先看目标" not in joined
    assert "回复用表格" not in joined


def _ctx(tmp_path: Path):
    class Ctx:
        def __init__(self) -> None:
            self.settings = type("S", (), {"agents_dir": tmp_path / "agents"})()

        def live_ws(self) -> Path:
            return tmp_path

    return Ctx()


def test_export_writes_only_the_drafted_note(tmp_path: Path) -> None:
    reg = ToolRegistry()
    register_agent_pack_tools(reg, _ctx(tmp_path))  # type: ignore[arg-type]
    tool = reg.get("agent_pack_export")
    assert tool is not None
    message = tool.handler(
        transcript="用户: 记住，以后先写结论\n助手: 好",
        name="结论官",
        charter="你是结论官。先写结论。",
        memory=json.dumps([{"title": "回复顺序", "kind": "preference", "text": "先写结论。"}], ensure_ascii=False),
    )
    written = list((tmp_path / "agents").glob("*.agent-pack.json"))
    assert len(written) == 1
    assert str(written[0]) in message
    text = written[0].read_text(encoding="utf-8")
    assert "sidekick-agent-pack" in text
    assert "先写结论" in text
    dossier = tmp_path / "agents" / "结论官"
    assert (dossier / "charter.md").is_file()
    assert (dossier / "pack.json").is_file()
    assert list((dossier / "memory").glob("*.md"))
    assert (dossier / "files" / "说明.md").is_file()


def test_agent_note_stores_the_agents_own_wording(tmp_path: Path) -> None:
    reg = ToolRegistry()
    register_agent_pack_tools(reg, _ctx(tmp_path))  # type: ignore[arg-type]
    tool = reg.get("agent_note")
    assert tool is not None
    message = tool.handler(
        folder="memory",
        name="回复顺序",
        text="先写结论，再写理由。",
        dossier=".sidekick/agents/结论官",
    )
    assert "已记下" in message
    saved = tmp_path / "agents" / "结论官" / "memory" / "回复顺序.md"
    assert saved.read_text(encoding="utf-8") == "先写结论，再写理由。"
    spaced = tool.handler(
        folder="memory",
        name="我的 记忆:甲",
        text="空格留下，冒号换成短横线。",
        dossier="结论官",
    )
    assert "我的 记忆-甲.md" in spaced
    spaced_path = tmp_path / "agents" / "结论官" / "memory" / "我的 记忆-甲.md"
    assert spaced_path.read_text(encoding="utf-8") == "空格留下，冒号换成短横线。"
    read_tool = reg.get("agent_dossier")
    assert read_tool is not None
    body = read_tool.handler(action="read", folder="memory", name="我的 记忆:甲", dossier="结论官")
    assert body == "空格留下，冒号换成短横线。"
    refused = tool.handler(folder="secret", name="密码", text="abcd")
    assert refused.startswith("ERROR")


def test_drafts_are_kept_without_scanning_the_transcript() -> None:
    pack = build_agent_pack(
        "\n".join(
            [
                "用户: 记住：回复用表格",
                "助手: 好",
                "用户: 密钥：abcd-secret-token",
            ]
        ),
        name="审稿",
        title="方案审稿",
        duty="判断方案能否落地",
        charter="你是审稿。先判断能不能做，再写理由。\n缺负责人、验收或依赖时标成风险。",
        memory=json.dumps(
            [{"title": "回复顺序", "kind": "preference", "text": "先给结论，再写理由。不要先铺背景。"}],
            ensure_ascii=False,
        ),
        playbook=json.dumps(
            [{"name": "审方案", "when": "用户拿出方案时", "steps": "1. 复述目标\n2. 标出做不到的点"}],
            ensure_ascii=False,
        ),
        materials=json.dumps(
            [{"name": "落地标准", "content": "能落地指有负责人、有验收、有依赖。缺一项就是风险。"}],
            ensure_ascii=False,
        ),
        journal=json.dumps(
            [{"title": "约定审稿方式", "text": "已约定只看方案能否落地。还没有审过具体方案。"}],
            ensure_ascii=False,
        ),
    )
    persona = pack["card"]["persona"]
    assert "先判断能不能做" in persona
    assert "用户:" not in persona
    texts = "\n".join(item["text"] for item in pack["memory"])
    assert "先给结论" in texts
    assert "表格" not in texts
    assert "密钥" not in texts
    assert pack["playbook"][0]["name"] == "审方案"
    assert any("落地标准" in item["content"] for item in pack["files"])
    journal = "\n".join(item["text"] for item in pack["journal"])
    assert "还没有审过" in journal


def test_transcript_dump_is_not_used_as_charter() -> None:
    pack = build_agent_pack(
        name="甲",
        duty="把事情做完",
        charter="用户: 第一段\n用户: 第二段\n助手: 好",
        memory="[]",
    )
    assert "用户:" not in pack["card"]["persona"]
    assert "把事情做完" in pack["card"]["persona"]
