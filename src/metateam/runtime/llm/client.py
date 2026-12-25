"""LLM client and request construction."""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable, Iterator, Optional

from openai import OpenAI

from ..think_tags import ThinkTagSplitter, split_think_tags
from ..text_tool_calls import (
    XmlToolStream,
    merge_text_tool_calls,
    split_before_tool_markup,
)
from ...core.config import Settings
from ...core.logutil import get_logger, log_exception
from ...core.repetition import (
    MAX_REPEAT_SPAN,
    fold_trailing_repeats,
    normalize_content_text,
    reasoning_hard_looped,
    reasoning_looped,
    repeated_tail_span,
)

from .parse import *  # noqa: F403
from .stream import *  # noqa: F403
from .parse import _choice_reasoning_extras, _tool_call_slot_index
from .stream import (
    _RawTail,
    _absorb_reasoning_piece,
    _absorb_stream_piece,
    _stream_timeouts,
)

_log = get_logger("metateam.llm")


class _JsonObjectScanner:
    """Incrementally checks whether streamed tool ``arguments`` form a closed
    JSON object. Avoids re-running ``json.loads`` on the whole accumulator for
    every delta (quadratic on large write_file payloads)."""

    __slots__ = ("seen", "depth", "in_str", "esc", "complete")

    def __init__(self) -> None:
        self.seen = 0
        self.depth = 0
        self.in_str = False
        self.esc = False
        self.complete = False

    def reset(self) -> None:
        self.seen = 0
        self.depth = 0
        self.in_str = False
        self.esc = False
        self.complete = False

    def feed(self, prev: str, current: str) -> bool:
        if self.complete:
            return True
        if self.seen == len(prev) and current.startswith(prev):
            chunk = current[len(prev) :]
        else:
            # Accumulator was replaced or rewound: rescan from scratch.
            self.reset()
            chunk = current
        self.seen = len(current)
        for ch in chunk:
            if self.in_str:
                if self.esc:
                    self.esc = False
                elif ch == "\\":
                    self.esc = True
                elif ch == '"':
                    self.in_str = False
                continue
            if ch == '"':
                self.in_str = True
            elif ch == "{":
                self.depth += 1
            elif ch == "}":
                if self.depth > 0:
                    self.depth -= 1
                    if self.depth == 0:
                        self.complete = True
                        return True
        return self.complete
from .client_request import (
    _log,
    THINKING_TEMPERATURE_FLOOR,
    SHORT_LOOP_MIN_SPAN,
    SHORT_LOOP_HARD_REPS,
    SHORT_LOOP_SOFT_REPS,
    REASONING_MIN_SPAN,
    REPEAT_CUT_SEC,
    REASONING_REPEAT_CUT_SEC,
    _THINK_PART_TYPES,
    _REASONING_FIELD_KEYS,
    _REASONING_TEXT_KEYS,
    _PARTIAL_ARG_KEYS,
    _is_tool_choice_error,
    _is_parallel_tool_calls_error,
    _is_system_position_error,
    _OPTIONAL_FIELDS,
    _model_requires_leading_system,
    _model_preserves_thinking,
    _assistant_reasoning_for_api,
    _fold_system_messages,
    _retry_kwargs_for_exc,
    _strip_for_api,
    _demo_chat,
    _is_qwen3_family,
)


class LLM:
    def __init__(
        self,
        settings: Settings,
        model: Optional[str] = None,
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
    ):
        self.settings = settings
        self.model = model or settings.model
        self.max_tokens = int(
            max_tokens if max_tokens is not None else getattr(settings, "max_tokens", 0) or 0
        )
        key = (api_key if api_key is not None else settings.api_key) or ""
        url = (base_url if base_url is not None else settings.base_url) or settings.base_url
        self.demo = settings.demo_mode and not key.strip()
        if key.strip():
            self.demo = False
        self.client: OpenAI | None = None
        self._active_stream: Any = None
        self._disable_tools = False
        self._disable_parallel_tool_calls = False
        self._fold_system_messages = _model_requires_leading_system(self.model)
        if not self.demo:
            if not key.strip():
                raise RuntimeError("API key empty — configure in UI or META_DEMO_MODE=1")
            client_kwargs: dict[str, Any] = {
                "api_key": key,
                "base_url": url.rstrip("/"),
            }
            if timeout is not None:
                client_kwargs["timeout"] = float(timeout)
            self.client = OpenAI(**client_kwargs)

    def close_active_stream(self) -> None:
        """Best-effort close of the in-flight OpenAI stream (interrupts provider read)."""
        stream = self._active_stream
        self._active_stream = None
        if stream is None:
            return
        for closer in (
            getattr(stream, "close", None),
            getattr(getattr(stream, "response", None), "close", None),
            getattr(getattr(stream, "http_response", None), "close", None),
        ):
            if callable(closer):
                try:
                    closer()
                except Exception:
                    pass

    def _call_kwargs(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]],
        temperature: float,
        stream: bool = False,
        tool_choice: Optional[Any] = None,
    ) -> dict[str, Any]:
        payload = _strip_for_api(
            messages,
            keep_reasoning=_model_preserves_thinking(self.model),
        )
        if self._fold_system_messages or _model_requires_leading_system(self.model):
            payload = _fold_system_messages(payload)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": payload,
            "temperature": temperature,
            "stream": stream,
        }
        if tools and not self._disable_tools:
            kwargs["tools"] = tools
            # Do not send tool_choice="auto" by default: vLLM 400s unless the
            # server was started with --enable-auto-tool-choice --tool-call-parser.
            # Callers may still force "required" after a text-only tool-intent turn;
            # _create retries by stripping tool_choice on provider errors.
            if tool_choice is not None:
                kwargs["tool_choice"] = tool_choice
            if not self._disable_parallel_tool_calls:
                kwargs["parallel_tool_calls"] = True

        mt = int(getattr(self, "max_tokens", 0) or getattr(self.settings, "max_tokens", 0) or 0)
        if mt > 0:
            kwargs["max_tokens"] = mt

        # DeepSeek / reasoning models
        effort = getattr(self.settings, "reasoning_effort", None)
        if effort:
            kwargs["reasoning_effort"] = effort

        extra: dict[str, Any] = {}
        if getattr(self, "_disable_thinking_once", False) or getattr(
            self, "_disable_thinking_for_good", False
        ):
            # Retry after a plan-only Qwen turn (or after Qwen was caught
            # narrating a tool call instead of emitting it). Thinking mode
            # repeats the plan and does not reliably accept tool_choice.
            self._disable_thinking_once = False
            extra["enable_thinking"] = False
            extra["chat_template_kwargs"] = {"enable_thinking": False}
        elif tools and not self._disable_tools and _is_qwen3_family(self.model):
            # Qwen3.x on vLLM / SGLang needs the template-level switch:
            #  - thinking on: the stream carries reasoning_content so the UI
            #    can show the thinking process; when the model wants a tool
            #    without tool_choice the server omits the call, and the agent
            #    loop retries that round with tool_choice="required".
            #  - thinking off (setting or one-shot retry): must be explicit,
            #    because vLLM's Qwen template otherwise defaults to thinking.
            enabled = bool(getattr(self.settings, "thinking_enabled", False))
            extra["enable_thinking"] = enabled
            extra["chat_template_kwargs"] = {"enable_thinking": enabled}
        elif getattr(self.settings, "thinking_enabled", False):
            extra["thinking"] = {"type": "enabled"}
        if extra:
            # Thinking is explicitly off (Qwen tool turns / retry): do not
            # send reasoning_effort, which some gateways treat as a reason to
            # turn thinking back on.
            if extra.get("enable_thinking") is False:
                kwargs.pop("reasoning_effort", None)
            kwargs["extra_body"] = extra
        return kwargs

    def _effective_temperature(self, temperature: Optional[float]) -> float:
        """Temperature for a conversational turn.

        Thinking models loop when sampled almost greedily; the usable band is
        roughly 0.5–0.7. Apply a floor only when the caller did not pin a
        value — judge/summarizer calls pass 0.0–0.1 explicitly and must stay
        deterministic.
        """
        if temperature is not None:
            return float(temperature)
        temp = float(self.settings.temperature)
        if getattr(self.settings, "thinking_enabled", False):
            return max(temp, THINKING_TEMPERATURE_FLOOR)
        return temp

    def _create(self, kwargs: dict[str, Any]) -> Any:
        assert self.client is not None
        pending = dict(kwargs)
        _, stream_cap = _stream_timeouts(self.settings)
        if stream_cap > 0 and "timeout" not in pending:
            pending["timeout"] = stream_cap
        last: BaseException | None = None
        # Known repairs plus one attempt per optional field the unknown-400
        # fallback may still peel off.
        for _ in range(4 + len(_OPTIONAL_FIELDS)):
            try:
                return self.client.chat.completions.create(**pending)
            except TypeError as exc:
                last = exc
                pending.pop("reasoning_effort", None)
                pending.pop("stream_options", None)
                pending.pop("timeout", None)
                if "parallel_tool_calls" in pending and _is_parallel_tool_calls_error(exc):
                    pending.pop("parallel_tool_calls", None)
                    self._disable_parallel_tool_calls = True
                continue
            except Exception as exc:
                last = exc
                if _is_system_position_error(exc):
                    self._fold_system_messages = True
                retry = _retry_kwargs_for_exc(pending, exc)
                if retry is None:
                    log_exception(_log, "llm request rejected", exc)
                    raise
                if _is_tool_choice_error(exc):
                    # Only permanently disable tools when tool_choice was already
                    # stripped and the provider still rejects the tools payload.
                    if "tool_choice" not in pending:
                        self._disable_tools = True
                if _is_parallel_tool_calls_error(exc):
                    self._disable_parallel_tool_calls = True
                pending = retry
        assert last is not None
        log_exception(_log, "llm request rejected after retries", last)
        raise last

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        temperature: Optional[float] = None,
        tool_choice: Optional[Any] = None,
        fold_repeats: bool = False,
    ) -> dict[str, Any]:
        if self.demo:
            return _demo_chat(messages, tools)

        assert self.client is not None
        temp = self._effective_temperature(temperature)
        kwargs = self._call_kwargs(
            messages, tools, temp, stream=False, tool_choice=tool_choice
        )
        # create() doesn't take stream=False as needed if we pop it
        kwargs.pop("stream", None)
        resp = self._create(kwargs)

        msg = resp.choices[0].message
        content = extract_content_text(msg)
        reasoning = extract_reasoning_text(msg)
        content, tagged = split_think_tags(content)
        # Native reasoning already present → do not append tagged duplicates
        if tagged and not reasoning:
            reasoning = tagged

        looped = False
        if fold_repeats:
            # Non-streaming fallback: the provider can return a whole tape in
            # one message. Fold it before it reaches history, and flag it so
            # the agent asks for the next tool instead of trusting the draft.
            content, content_folded = collapse_streaming_repeats(content)
            reasoning, reasoning_folded = collapse_streaming_repeats(
                reasoning, min_span=REASONING_MIN_SPAN, max_keep=1
            )
            looped = content_folded or reasoning_folded

        out: dict[str, Any] = {"role": "assistant", "content": content}
        if looped:
            out["sidekick_looped"] = True
        if reasoning:
            out["reasoning"] = reasoning
        if msg.tool_calls:
            out["tool_calls"] = [
                canonicalize_tool_call(
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": coerce_tool_arg_piece(tc.function.arguments)
                            or "{}",
                        },
                    }
                )
                for tc in msg.tool_calls
            ]
        return merge_text_tool_calls(out)

    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        temperature: Optional[float] = None,
        cancel_check: Optional[Any] = None,
        tool_choice: Optional[Any] = None,
    ) -> Iterator[tuple[str, Any]]:
        """Yield ("delta", text) then a final ("done", assistant_message)."""
        if self.demo:
            msg = _demo_chat(messages, tools)
            text = msg.get("content") or ""
            for i in range(0, len(text), 12):
                if callable(cancel_check) and cancel_check():
                    break
                yield ("delta", text[i : i + 12])
            yield ("done", msg)
            return

        assert self.client is not None
        temp = self._effective_temperature(temperature)
        kwargs = self._call_kwargs(
            messages, tools, temp, stream=True, tool_choice=tool_choice
        )
        stream = self._create(kwargs)

        self._active_stream = stream
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_acc: dict[int, dict[str, str]] = {}
        arg_scanners: dict[int, _JsonObjectScanner] = {}
        id_to_idx: dict[str, int] = {}
        cancelled = False
        looped_text = False
        # Visible prose is cut on the long-span rules immediately, and on
        # short-sentence tapes only after the grace period (four identical
        # short lines can be real output; eight are not).
        repeat_cut = RepeatCut(
            looped=lambda t: streaming_text_looped(t) or streaming_text_short_looped(t)
        )
        # Reasoning is internal text: shorter repeats are folded and cut
        # earlier than visible prose, which can legitimately contain lists.
        reasoning_cut = RepeatCut(
            seconds=REASONING_REPEAT_CUT_SEC,
            looped=reasoning_looped,
            hard=reasoning_hard_looped,
        )
        # Folded buffers feed the UI/history; the raw tails feed the cutters.
        # Checking the folded text made exact loops invisible (one copy left),
        # so a stuck provider kept generating until max_tokens / the 180s cap.
        reasoning_raw = _RawTail()
        content_raw = _RawTail()
        reasoning_since_check = 0
        content_since_check = 0
        reasoning_emitted: list[str] = [""]
        content_emitted: list[str] = [""]
        xml_hold = ""
        xml_tools = XmlToolStream()
        # Stateful splitter for <think>…</think> embedded in content stream
        tag_split = ThinkTagSplitter()
        idle_sec, max_sec = _stream_timeouts(self.settings)
        watch = StreamWatchdog(
            self.close_active_stream, idle_sec=idle_sec, max_sec=max_sec
        )
        watch.start()

        try:
            for chunk in stream:
                watch.bump()
                if callable(cancel_check) and cancel_check():
                    cancelled = True
                    break
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                delta = getattr(choice, "delta", None)

                # 1) Native reasoning_content / reasoning / thinking blocks.
                # Some gateways put the increment on the choice, not the delta.
                reasoning_piece = extract_reasoning_text(delta)
                if not reasoning_piece:
                    reasoning_piece = extract_reasoning_text(
                        _choice_reasoning_extras(choice)
                    )
                if reasoning_piece:
                    delta_out = _absorb_reasoning_piece(
                        reasoning_parts,
                        reasoning_piece,
                        emitted=reasoning_emitted,
                    )
                    if delta_out:
                        yield ("reasoning_delta", delta_out)
                    reasoning_raw.push(reasoning_piece)
                    reasoning_since_check += len(reasoning_piece)
                    # Check on growth, not on every token: the detector scans a
                    # bounded tail and a loop only needs to be caught within a
                    # few dozen characters of its third copy.
                    if reasoning_since_check >= 24:
                        reasoning_since_check = 0
                        if reasoning_cut.observe(reasoning_raw.text):
                            looped_text = True
                            try:
                                self.close_active_stream()
                            except Exception:
                                pass

                if not delta:
                    if looped_text:
                        break
                    continue

                # 2) Visible content, with <think> tags peeled into reasoning.
                # If this delta already carried native reasoning, only emit
                # visible content — do not also treat tagged content as
                # reasoning (avoids NowNow / let let duplication).
                content_piece = extract_content_text(delta)
                if content_piece:
                    for kind, piece in tag_split.feed(content_piece):
                        if not piece:
                            continue
                        if kind == "reasoning":
                            if reasoning_piece:
                                continue
                            delta_out = _absorb_reasoning_piece(
                                reasoning_parts,
                                piece,
                                emitted=reasoning_emitted,
                            )
                            if delta_out:
                                yield ("reasoning_delta", delta_out)
                            reasoning_raw.push(piece)
                            reasoning_since_check += len(piece)
                            if reasoning_since_check >= 24:
                                reasoning_since_check = 0
                                if reasoning_cut.observe(reasoning_raw.text):
                                    looped_text = True
                                    try:
                                        self.close_active_stream()
                                    except Exception:
                                        pass
                                    break
                        else:
                            visible, xml_hold = split_before_tool_markup(xml_hold + piece)
                            if visible:
                                delta_out = _absorb_stream_piece(
                                    content_parts,
                                    visible,
                                    emitted=content_emitted,
                                )
                                if delta_out:
                                    yield ("delta", delta_out)
                                content_raw.push(visible)
                                content_since_check += len(visible)
                                if content_since_check >= 24:
                                    content_since_check = 0
                                    if repeat_cut.observe(content_raw.text):
                                        looped_text = True
                                        try:
                                            self.close_active_stream()
                                        except Exception:
                                            pass
                                        break
                            if not tool_acc:
                                for payload in xml_tools.feed(xml_hold):
                                    yield ("tool_delta", payload)
                    if looped_text:
                        break

                if looped_text:
                    break

                for tc in getattr(delta, "tool_calls", None) or []:
                    idx = _tool_call_slot_index(tc, tool_acc, id_to_idx)
                    slot = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    changed = False
                    if getattr(tc, "id", None):
                        slot["id"] = tc.id
                        id_to_idx[str(tc.id)] = idx
                        changed = True
                    fn = getattr(tc, "function", None)
                    arg_piece = ""
                    args_changed = False
                    args_replaced = False
                    ui_delta = ""
                    if fn is not None:
                        if getattr(fn, "name", None):
                            slot["name"] = merge_stream_fragment(
                                slot["name"] or "", str(fn.name)
                            )
                            changed = True
                        arg_piece = coerce_tool_arg_piece(getattr(fn, "arguments", None))
                        if arg_piece:
                            prev_args = slot.get("arguments") or ""
                            merged = merge_stream_fragment(
                                prev_args, arg_piece, json_payload=True
                            )
                            if merged != prev_args:
                                args_changed = True
                                if not prev_args:
                                    ui_delta = merged
                                elif merged.startswith(prev_args):
                                    ui_delta = merged[len(prev_args) :]
                                else:
                                    ui_delta = merged
                                    args_replaced = True
                                slot["arguments"] = merged
                                # Hold the stream open until tool JSON balances —
                                # DeepSeek often writes goal/context before tasks[].
                                # The incremental scanner only arms the (full)
                                # JSON parse once the object actually closes.
                                scanner = arg_scanners.setdefault(idx, _JsonObjectScanner())
                                if scanner.feed(prev_args, merged):
                                    acc_args = slot.get("arguments") or ""
                                    balanced, bal_reason = decode_tool_args_json(acc_args)
                                    args_ok = (
                                        bal_reason in {"ok", "control_chars", "concatenated"}
                                        and isinstance(balanced, dict)
                                    )
                                    if args_ok:
                                        watch.set_tool_args_open(False)
                                    else:
                                        watch.grant_tool_arg_grace()
                                else:
                                    watch.grant_tool_arg_grace()
                            changed = True
                    if changed:
                        full_args = slot.get("arguments") or ""
                        if not args_changed:
                            ui_delta = ""
                        payload: dict[str, Any] = {
                            "index": idx,
                            "id": slot.get("id") or "",
                            "name": slot.get("name") or "",
                            "arguments_delta": ui_delta,
                        }
                        # Long arguments are streamed as deltas; resending the
                        # whole accumulator on every token was O(n^2) bytes and
                        # stalled the UI while a large file was being written.
                        if args_replaced or len(full_args) <= 4096:
                            payload["arguments"] = full_args
                        if args_replaced:
                            payload["replace"] = True
                        yield ("tool_delta", payload)
        except Exception:
            # Closing our own stream after a long repeat raises inside the
            # provider iterator. That is not a failed turn.
            if looped_text:
                pass
            elif not watch.reason and not cancelled and not (
                callable(cancel_check) and cancel_check()
            ):
                watch.stop()
                raise
        finally:
            watch.stop()
            if self._active_stream is stream:
                self._active_stream = None
            for closer in (
                getattr(stream, "close", None),
                getattr(getattr(stream, "response", None), "close", None),
                getattr(getattr(stream, "http_response", None), "close", None),
            ):
                if callable(closer):
                    try:
                        closer()
                    except Exception:
                        pass

        for kind, piece in tag_split.flush():
            if not piece:
                continue
            if kind == "reasoning":
                delta_out = _absorb_reasoning_piece(
                    reasoning_parts, piece, emitted=reasoning_emitted
                )
                if delta_out:
                    yield ("reasoning_delta", delta_out)
            else:
                visible, xml_hold = split_before_tool_markup(xml_hold + piece)
                if visible:
                    content_parts.append(visible)
                    yield ("delta", visible)

        if not tool_acc:
            for payload in xml_tools.feed(xml_hold):
                yield ("tool_delta", payload)

        content = "".join(content_parts) + xml_hold
        reasoning = "".join(reasoning_parts)
        reasoning, _ = collapse_streaming_repeats(
            reasoning, min_span=REASONING_MIN_SPAN, max_keep=1
        )
        content, _ = collapse_streaming_repeats(content)
        # Both buffers were just folded, so the repeated tail is already gone.
        # Keep the surviving text whole — a fixed-length prefix cut real
        # thinking and answer text and made the UI look truncated.
        out: dict[str, Any] = {"role": "assistant", "content": content}
        if looped_text:
            out["sidekick_looped"] = True
        if reasoning:
            out["reasoning"] = reasoning
        if tool_acc and not cancelled and not looped_text:
            out["tool_calls"] = [
                canonicalize_tool_call(
                    {
                        "id": tool_acc[i].get("id") or f"call_{i}",
                        "type": "function",
                        "function": {
                            "name": tool_acc[i].get("name") or "",
                            "arguments": tool_acc[i].get("arguments") or "{}",
                        },
                    }
                )
                for i in sorted(tool_acc)
                if tool_acc[i].get("name")
            ]
        if watch.reason and not cancelled:
            yield (
                "stalled",
                {
                    "reason": watch.reason,
                    "idle_sec": idle_sec,
                    "max_sec": max_sec,
                },
            )
        yield ("done", merge_text_tool_calls(out, id_prefix=xml_tools.prefix))

    def stream_text(
        self,
        messages: list[dict[str, Any]],
        temperature: Optional[float] = None,
        cancel_check: Optional[Any] = None,
    ) -> Iterator[str]:
        for kind, payload in self.stream_chat(
            messages, tools=None, temperature=temperature, cancel_check=cancel_check
        ):
            if kind == "delta":
                yield str(payload)

    def complete_text(self, system: str, user: str, temperature: float = 0.1) -> str:
        msg = self.chat(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            tools=None,
            temperature=temperature,
        )
        return (msg.get("content") or "").strip()

