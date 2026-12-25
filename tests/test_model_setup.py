from __future__ import annotations

from metateam.services.model_config import (
    ModelEntry,
    ModelProvider,
    ModelRef,
    ModelSetup,
    _pick_model_setup,
)


def _setup(main_id: str, key: str, provider_id: str = "p1") -> ModelSetup:
    return ModelSetup(
        providers=[
            ModelProvider(
                id=provider_id,
                name="demo",
                models=[ModelEntry(id=main_id, name="m", api_key=key, base_url="http://x")],
            )
        ],
        main=ModelRef(provider_id=provider_id, model_id=main_id),
    )


def test_pick_model_setup_prefers_workspace_when_main_has_key() -> None:
    ws = _setup("ws", "sk-ws")
    acct = _setup("acct", "sk-acct")
    picked = _pick_model_setup(ws, acct)
    assert picked.resolve(picked.main)[3] == "sk-ws"


def test_pick_model_setup_falls_back_to_account_when_workspace_is_demo() -> None:
    ws = _setup("ws", "")
    acct = _setup("acct", "sk-acct")
    picked = _pick_model_setup(ws, acct)
    assert picked.resolve(picked.main)[3] == "sk-acct"


def test_find_entry_matches_without_provider_id() -> None:
    setup = _setup("mdl_1", "sk-1", provider_id="prov_a")
    setup.main = ModelRef(provider_id="", model_id="mdl_1")
    prov, entry = setup.find_entry(setup.main)
    assert entry is not None
    assert entry.api_key == "sk-1"
    assert prov is not None


def test_parse_entry_max_tokens() -> None:
    from metateam.services.model_config import _parse_entry

    entry = _parse_entry(
        {
            "id": "m1",
            "name": "qwen",
            "base_url": "http://x/v1",
            "api_key": "sk-1",
            "max_tokens": 4096,
        }
    )
    assert entry.max_tokens == 4096
    stored = entry.masked_dict()
    assert stored["max_tokens"] == 4096


def test_llm_omits_auto_tool_choice() -> None:
    from metateam.core.config import Settings
    from metateam.runtime.llm import LLM, _is_tool_choice_error, _retry_kwargs_for_exc

    settings = Settings(
        demo_mode=True,
        api_key="",
        thinking_enabled=False,
        reasoning_effort="",
    )
    llm = LLM(settings, max_tokens=2048)
    tools = [{"type": "function", "function": {"name": "list_dir"}}]
    kwargs = llm._call_kwargs([{"role": "user", "content": "hi"}], tools, 0.2)
    assert "tool_choice" not in kwargs
    assert kwargs["tools"] == tools
    assert kwargs["max_tokens"] == 2048
    assert kwargs["parallel_tool_calls"] is True

    err = Exception(
        "Error code: 400 - {'error': {'message': '\"auto\" tool choice requires "
        "--enable-auto-tool-choice and --tool-call-parser to be set'}}"
    )
    assert _is_tool_choice_error(err)
    retry = _retry_kwargs_for_exc(kwargs, err)
    assert retry is not None
    assert "tools" not in retry
    assert "tool_choice" not in retry
    assert "parallel_tool_calls" not in retry


def test_qwen_folds_later_system_messages_to_the_front() -> None:
    from metateam.core.config import Settings
    from metateam.runtime.llm import LLM, _fold_system_messages, _retry_kwargs_for_exc

    settings = Settings(
        demo_mode=True,
        api_key="",
        thinking_enabled=False,
        reasoning_effort="",
    )
    history = [
        {"role": "system", "content": "You are Sidekick."},
        {"role": "user", "content": "继续查文件"},
        {"role": "assistant", "content": "正在看。"},
        {"role": "system", "content": "Reply in the user's language."},
    ]
    qwen = LLM(settings, model="qwen3.8-27b")
    sent = qwen._call_kwargs(history, None, 0.2)["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant"]
    assert sent[0]["content"].startswith("You are Sidekick.")
    assert "Reply in the user's language." in sent[0]["content"]
    assert history[-1]["role"] == "system"

    other = LLM(settings, model="deepseek-chat")
    kept = other._call_kwargs(history, None, 0.2)["messages"]
    assert [m["role"] for m in kept] == ["system", "user", "assistant", "system"]

    err = Exception(
        "Error code: 400 - {'error': {'message': 'System message must be at the beginning.', "
        "'type': 'BadRequestError', 'param': None, 'code': 400}}"
    )
    retry = _retry_kwargs_for_exc({"messages": kept, "model": "custom-27b"}, err)
    assert retry is not None
    assert [m["role"] for m in retry["messages"]] == ["system", "user", "assistant"]
    assert _retry_kwargs_for_exc(retry, err) is None

    moved = _fold_system_messages(
        [
            {"role": "user", "content": "hi"},
            {"role": "system", "content": "Be brief."},
        ]
    )
    assert [m["role"] for m in moved] == ["system", "user"]
    assert moved[0]["content"] == "Be brief."


def test_qwen_plan_only_turn_is_not_sent_back() -> None:
    """The saved Qwen3.8 failure: a blank answer plus an English plan.

    Sending that think back makes the next completion repeat it and stop.
    """
    import json

    from metateam.core.config import Settings
    from metateam.runtime.agent.loop import AgentLoopMixin
    from metateam.runtime.llm import LLM

    plan = (
        "The user is asking me to write an HTML page for Tsinghua University's "
        "official website. Let me first check if there's any existing similar "
        "file in the workspace.\n"
    )
    settings = Settings(
        demo_mode=True,
        api_key="",
        thinking_enabled=False,
        reasoning_effort="",
    )
    history = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "你好"},
        {
            "role": "assistant",
            "content": "你好！我是Sidekick。",
            "reasoning": "The user is just greeting me.",
        },
        {"role": "user", "content": "帮我写一个清华大学的官网的Html"},
        {"role": "assistant", "content": "\n\n", "reasoning": plan},
    ]
    sent = LLM(settings, model="qwen3.8-27b")._call_kwargs(history, None, 0.2)[
        "messages"
    ]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "user"]
    assert "reasoning_content" not in sent[2]
    assert all(plan.strip() not in str(m.get("content") or "") for m in sent)
    assert all("reasoning_content" not in m for m in sent)



def test_qwen_plan_retry_disables_thinking_once() -> None:
    from metateam.core.config import Settings
    from metateam.runtime.llm import LLM

    settings = Settings(
        demo_mode=True,
        api_key="",
        thinking_enabled=True,
        reasoning_effort="",
    )
    llm = LLM(settings, model="Qwen3.8-27B")
    llm._disable_thinking_once = True
    kwargs = llm._call_kwargs([{"role": "user", "content": "hi"}], None, 0.2)
    extra = kwargs["extra_body"]
    assert extra["enable_thinking"] is False
    assert extra["chat_template_kwargs"]["enable_thinking"] is False
    assert "thinking" not in extra
    again = llm._call_kwargs([{"role": "user", "content": "hi"}], None, 0.2)
    assert "enable_thinking" not in again.get("extra_body", {})


def test_llm_parallel_tool_calls_retries_without_flag() -> None:
    from metateam.core.config import Settings
    from metateam.runtime.llm import (
        LLM,
        _is_parallel_tool_calls_error,
        _retry_kwargs_for_exc,
    )

    settings = Settings(
        demo_mode=True,
        api_key="",
        thinking_enabled=False,
        reasoning_effort="",
    )
    llm = LLM(settings)
    tools = [{"type": "function", "function": {"name": "read_file"}}]
    kwargs = llm._call_kwargs([{"role": "user", "content": "hi"}], tools, 0.2)
    assert kwargs["parallel_tool_calls"] is True

    err = Exception("Error code: 400 - unknown parameter: parallel_tool_calls")
    assert _is_parallel_tool_calls_error(err)
    retry = _retry_kwargs_for_exc(kwargs, err)
    assert retry is not None
    assert retry["tools"] == tools
    assert "parallel_tool_calls" not in retry

    llm._disable_parallel_tool_calls = True
    kwargs2 = llm._call_kwargs([{"role": "user", "content": "hi"}], tools, 0.2)
    assert "parallel_tool_calls" not in kwargs2
    assert kwargs2["tools"] == tools

    type_err = TypeError(
        "Completions.create() got an unexpected keyword argument 'parallel_tool_calls'"
    )
    assert _is_parallel_tool_calls_error(type_err)


def test_qwen3_tool_turns_disable_thinking() -> None:
    """Qwen3.8-27B on vLLM narrates tool plans inside thinking mode.

    Tool-bearing requests must run with thinking disabled so the model emits
    native tool_calls instead of only restating the plan.
    """
    from metateam.core.config import Settings
    from metateam.runtime.llm import LLM

    settings = Settings(
        demo_mode=True,
        api_key="",
        thinking_enabled=True,
        reasoning_effort="medium",
    )
    tools = [{"type": "function", "function": {"name": "read_file"}}]
    for name in ("Qwen3.8-27B", "qwen-3.8-27b", "Qwen/Qwen3.8-27B", "qwen38-27b"):
        llm = LLM(settings, model=name)
        extra = llm._call_kwargs(
            [{"role": "user", "content": "读取 README.md"}], tools, 0.2
        )["extra_body"]
        # Thinking stays on so reasoning_content streams to the UI; the agent
        # loop handles the vLLM "tool call omitted without tool_choice" quirk.
        assert extra["enable_thinking"] is True
        assert extra["chat_template_kwargs"]["enable_thinking"] is True
    # Tool-free chat keeps the configured thinking mode.
    plain = LLM(settings, model="Qwen3.8-27B")._call_kwargs(
        [{"role": "user", "content": "你好"}], None, 0.2
    )["extra_body"]
    assert plain == {"thinking": {"type": "enabled"}}

    # Even with the global thinking switch off, Qwen tool turns must send
    # an explicit template-level off flag (vLLM defaults to thinking on).
    off = Settings(
        demo_mode=True, api_key="", thinking_enabled=False, reasoning_effort=""
    )
    off_extra = LLM(off, model="Qwen3.8-27B")._call_kwargs(
        [{"role": "user", "content": "读取 README.md"}], tools, 0.2
    )["extra_body"]
    assert off_extra["enable_thinking"] is False
    assert off_extra["chat_template_kwargs"]["enable_thinking"] is False


def test_persistent_thinking_off_override() -> None:
    from metateam.core.config import Settings
    from metateam.runtime.llm import LLM

    settings = Settings(
        demo_mode=True, api_key="", thinking_enabled=True, reasoning_effort=""
    )
    llm = LLM(settings, model="deepseek-chat")
    llm._disable_thinking_for_good = True
    for tools in (None, [{"type": "function", "function": {"name": "list_dir"}}]):
        extra = llm._call_kwargs(
            [{"role": "user", "content": "hi"}], tools, 0.2
        )["extra_body"]
        assert extra["enable_thinking"] is False
        assert extra["chat_template_kwargs"]["enable_thinking"] is False
