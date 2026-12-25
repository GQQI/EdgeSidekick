"""Reply language follows the user without rewriting the tool protocol."""

from metateam.runtime.prompts import (
    CORE,
    apply_response_language,
    language_pin_messages,
    reply_looks_non_chinese,
    user_language,
)


def test_user_language_follows_the_turn() -> None:
    assert user_language("把登录页改成可注册") == "zh"
    assert user_language("Add a signup button to the login page") == "en"


def test_user_language_keeps_chinese_when_english_error_is_pasted() -> None:
    """Chinese request + pasted English error/code must stay Chinese.

    The old ratio check (cjk >= latin * 0.4) classified this as English and
    the language lock then forced an English reply.
    """
    assert (
        user_language(
            "这个报错：Uncaught RangeError: Maximum call stack size exceeded "
            "at index-MpOexpDr.js:1 怎么解决"
        )
        == "zh"
    )
    assert user_language("看看 main.py 为什么报 KeyError: 'user_id'") == "zh"
    assert user_language("/skill foo 帮我把这份文档整理成中文") == "zh"


def test_reply_looks_non_chinese_ignores_code_blocks() -> None:
    assert reply_looks_non_chinese(
        "The bug is fixed in main.py. I added a try/except block and re-ran the tests."
    )
    assert not reply_looks_non_chinese("已修复 main.py 中的问题，并重新运行了测试。")
    assert not reply_looks_non_chinese("""已修复：
```js
const x = fooError;
```""")
    assert not reply_looks_non_chinese("OK")


def test_response_language_pins_both_ends_without_rewriting_tools() -> None:
    base = "You are Sidekick.\n\n# Tools\nCall read_file with JSON arguments."
    zh = apply_response_language(base, "把登录页改成可注册")
    en = apply_response_language(zh, "Add a signup button")
    assert zh.startswith("# Reply language\n")
    assert "简体中文" in zh
    assert "# Tools\nCall read_file" in zh
    assert en.count("# Reply language\n") == 1
    assert "Do not think or answer in Chinese." in en
    assert "简体中文" not in en.split("# Tools")[0]
    assert zh.split("# Response language")[0].split("\n\n", 1)[1] == en.split("# Response language")[0].split("\n\n", 1)[1]


def test_language_pin_is_a_system_note_not_a_user_turn() -> None:
    history = [
        {"role": "system", "content": "tools stay English"},
        {"role": "user", "content": "把登录页改成可注册"},
        {"role": "tool", "content": "ERROR: file missing"},
    ]
    pinned = language_pin_messages(history, "把登录页改成可注册")
    assert pinned is not history
    assert len(history) == 3
    # A user-role pin reads as a new request ("用户告诉我语言设置") and the
    # model answers it instead of the running task.
    assert pinned[-1]["role"] == "system"
    assert "简体中文" in pinned[-1]["content"]
    assert all(
        m.get("role") != "user" or "Reply language for this call only." not in str(m.get("content"))
        for m in pinned
    )

    again = language_pin_messages(pinned, "把登录页改成可注册")
    assert again[-1]["content"].count("Reply language for this call only.") == 1


def test_finish_is_decided_on_the_tool_result_reply() -> None:
    assert "拿到工具结果的同一条回复里" in CORE
    assert "不要再调用工具" in CORE
