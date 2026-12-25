"""Sidekick plugin: upload local PDF to PP-Structure OCR and return text only."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sidekick_plugin import PluginContext, ToolError


def _base_url(ctx: PluginContext) -> str:
    raw = ctx.require("ocr_url", "OCR 服务地址").strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ToolError("OCR 服务地址无效，请填写形如 http://127.0.0.1:19080 的根地址。")
    return raw


def _extract_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise ToolError("OCR 返回不是 JSON 对象")
    text = (payload.get("full_text") or "").strip()
    if text:
        return text
    md = (payload.get("full_markdown") or "").strip()
    if md:
        return md
    pages = payload.get("pages") or []
    parts: list[str] = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        piece = (page.get("text") or page.get("markdown") or "").strip()
        if piece:
            parts.append(piece)
    if parts:
        return "\n\n".join(parts)
    raise ToolError("OCR 成功但未识别到文字（full_text / pages 均为空）")


def ocr_pdf(params: dict, ctx: PluginContext) -> Any:
    pdf_path = Path(str(params.get("pdf_path") or "").strip().strip('"'))
    if not pdf_path.is_file():
        raise ToolError(f"找不到 PDF 文件：{pdf_path}")
    if pdf_path.suffix.lower() != ".pdf":
        raise ToolError("只支持 .pdf 文件")

    dpi = int(params.get("dpi") or 200)
    if dpi < 72 or dpi > 600:
        raise ToolError("dpi 需在 72–600 之间")

    data: dict[str, str] = {
        "dpi": str(dpi),
        "return_markdown": "true",
    }
    lang = str(params.get("lang") or "").strip()
    if lang:
        data["lang"] = lang

    base = _base_url(ctx)
    pdf_bytes = pdf_path.read_bytes()
    if not pdf_bytes:
        raise ToolError("PDF 文件为空")

    try:
        response = ctx.http.post(
            f"{base}/ocr",
            data=data,
            files={"file": (pdf_path.name, pdf_bytes, "application/pdf")},
        )
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"无法连接 OCR 服务（{base}）：{exc}") from exc

    ctx.raise_for_status(response, "OCR")
    try:
        payload = response.json()
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"OCR 返回无法解析为 JSON：{exc}") from exc

    text = _extract_text(payload)
    # 只把文字交给模型，不回传完整 result.json；标明含版面/图片 OCR 的全文
    return (
        "【完整内容·含图片OCR】以下为 PP-Structure 对整份 PDF 的识别结果"
        "（含正文、表格与图片中的文字），非摘要。\n\n"
        + text
    )


def ocr_health(params: dict, ctx: PluginContext) -> Any:
    base = _base_url(ctx)
    try:
        response = ctx.http.get(f"{base}/health")
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"无法连接 OCR 服务（{base}）：{exc}") from exc
    ctx.raise_for_status(response, "健康检查")
    try:
        body = response.json()
    except Exception:  # noqa: BLE001
        body = {"raw": (response.text or "")[:500]}
    return {
        "url": base,
        "status": body.get("status") if isinstance(body, dict) else None,
        "ready": body.get("ready") if isinstance(body, dict) else None,
        "device": body.get("device") if isinstance(body, dict) else None,
        "engine": body.get("engine") if isinstance(body, dict) else None,
        "error": body.get("error") if isinstance(body, dict) else None,
        "body": body,
    }


def validate_credentials(ctx: PluginContext) -> str:
    result = ocr_health({}, ctx)
    if result.get("ready") is True or result.get("status") == "ok":
        return f"已连接 {result.get('url')}（ready=true）"
    err = result.get("error") or result.get("status") or "服务未就绪"
    raise ToolError(f"OCR 服务不可用：{err}")