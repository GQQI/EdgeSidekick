"""RAGFlow plugin: login, knowledge bases, documents, chunks and retrieval.

Two authentication dialects are supported:

* ``api_key``  — official REST API under ``/api/v1`` (recommended, full features).
* ``password`` — web login (``/v1/user/login``) plus the browser API under
  ``/v1``.  Chat / agent completion requires API Key mode.

Every tool is a plain function ``(params, ctx) -> JSON-serialisable value``.
"""

from __future__ import annotations

import base64
import json
import mimetypes
from pathlib import Path
from typing import Any

from sidekick_plugin import PluginContext, ToolError

DEFAULT_BASE = "http://127.0.0.1:9380"
PAGE_SIZE_ALL = 100
MAX_UPLOAD_BYTES = 300 * 1024 * 1024
RUN_STATUS = {
    "0": "UNSTART",
    "1": "RUNNING",
    "2": "CANCEL",
    "3": "DONE",
    "4": "FAIL",
}

# The public key RAGFlow's web client uses to encrypt the password before
# POST /v1/user/login (see web/src/utils/index.ts: RSA PKCS#1 v1.5 over
# base64(password)).  It is a protocol constant, not a user secret.
RAGFLOW_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEArq9XTUSeYr2+N1h3Afl/z
8Dse/2yD0ZGrKwx+EEEcdsBLca9Ynmx3nIB5obmLlSfmskLpBo0UACBmB5rEjBp2Q
2f3AG3Hjd4B+gNCG6BDaawuDlgANIhGnaTLrIqWrrcm4EMzJOnAOI1fgzJRsOOUE
faS318Eq9OVO3apEyCCt0lOQK6PuksduOjVxtltDav+guVAA068NrPYmRNabVKRNLJ
pL8w4D44sfth5RvZ3q9t+6RTArpEtc5sh5ChzvqPOzKGMXW83C95TxmXqpbK6olN4
RevSfVjEAgCydH6HN6OhtOQEcnrU97r9H0iZOWwbw3pVrZiUkuRD1R56Wzs2wIDAQ
AB
-----END PUBLIC KEY-----"""


# ── small helpers ────────────────────────────────────────────────────────


def _pick(data: Any, *keys: str, default: Any = None) -> Any:
    if not isinstance(data, dict):
        return default
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return default


def _text(value: Any, default: str = "") -> str:
    return str(value if value is not None else default).strip()


def _int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(number, maximum))


def _float(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(number, maximum))


def _bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on", "是", "开启"):
        return True
    if text in ("0", "false", "no", "n", "off", "否", "关闭"):
        return False
    return default


def _str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.replace("\n", ",").split(",") if part.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(part).strip() for part in value if str(part).strip()]
    return [str(value).strip()]


def _required(params: dict, name: str) -> str:
    value = _text(params.get(name))
    if not value:
        raise ToolError(f"缺少参数「{name}」")
    return value


def _data(body: Any) -> Any:
    return body.get("data") if isinstance(body, dict) else body


def _json_body(response: Any, what: str) -> Any:
    try:
        return response.json()
    except Exception as exc:  # noqa: BLE001
        snippet = str(getattr(response, "text", "") or "").strip()[:200]
        raise ToolError(
            f"{what}失败：RAGFlow 返回了非 JSON 响应（HTTP {getattr(response, 'status_code', '?')}）"
            + (f"：{snippet}" if snippet else "")
        ) from exc


# ── connection / authentication ──────────────────────────────────────────


def _base_url(ctx: PluginContext) -> str:
    raw = _text(ctx.credential("base_url"), DEFAULT_BASE) or DEFAULT_BASE
    if "://" not in raw:
        raw = "http://" + raw
    scheme, _, rest = raw.partition("://")
    scheme = scheme.lower()
    if scheme not in ("http", "https") or not rest.strip():
        raise ToolError("RAGFlow 地址格式应为 http://主机:端口，例如 http://127.0.0.1:9380")
    rest = rest.rstrip("/")
    lowered = rest.lower()
    for suffix in ("/api/v1", "/v1"):
        if lowered.endswith(suffix):
            rest = rest[: -len(suffix)].rstrip("/")
            break
    if not rest:
        raise ToolError("RAGFlow 地址缺少主机名")
    return f"{scheme}://{rest}"


def _auth_mode(ctx: PluginContext) -> str:
    mode = _text(ctx.credential("auth_mode"), "api_key").lower() or "api_key"
    if mode not in ("api_key", "password"):
        raise ToolError("认证方式只能是 api_key 或 password")
    return mode


def _encrypt_password(password: str) -> str:
    """Reproduce the browser's RSA encryption expected by /v1/user/login."""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import padding
    except Exception as exc:  # noqa: BLE001
        raise ToolError(
            "账号密码登录需要 cryptography 组件，当前运行环境不可用；请改用 API Key 模式。"
        ) from exc
    key = serialization.load_pem_public_key(RAGFLOW_PUBLIC_KEY.encode("ascii"))
    encoded = base64.b64encode(password.encode("utf-8"))
    cipher = key.encrypt(encoded, padding.PKCS1v15())
    return base64.b64encode(cipher).decode("ascii")


def _login_password(ctx: PluginContext, base: str) -> tuple[str, dict[str, Any]]:
    email = ctx.require("email", "登录邮箱")
    password = ctx.require("password", "登录密码")
    try:
        response = ctx.http.post(
            f"{base}/v1/user/login",
            json={"email": email, "password": _encrypt_password(password)},
        )
    except ToolError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"无法连接 RAGFlow（{base}）：{exc}") from exc
    ctx.raise_for_status(response, "登录 RAGFlow")
    body = _json_body(response, "登录 RAGFlow")
    if not isinstance(body, dict) or body.get("code") not in (0, None):
        message = body.get("message") if isinstance(body, dict) else body
        raise ToolError(f"登录 RAGFlow 失败：{message or '邮箱或密码不正确'}")
    token = response.headers.get("Authorization") or response.headers.get("authorization")
    if not token:
        raise ToolError("登录成功，但响应中没有 Authorization 头；请确认 RAGFlow 为 0.21.x。")
    user = body.get("data")
    return token.strip(), user if isinstance(user, dict) else {}


class _Client:
    """Small dialect-aware client: /api/v1 with API key, /v1 with login token."""

    def __init__(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.base = _base_url(ctx)
        self.mode = _auth_mode(ctx)
        self._token = ""
        if self.mode == "api_key":
            self.ctx.require("api_key", "API Key")

    @property
    def prefix(self) -> str:
        return self.base + ("/api/v1" if self.mode == "api_key" else "/v1")

    def headers(self) -> dict[str, str]:
        if self.mode == "password":
            if not self._token:
                self._token, _ = _login_password(self.ctx, self.base)
            return {"Authorization": self._token}
        return {"Authorization": f"Bearer {self.ctx.credential('api_key')}"}

    def request(
        self,
        method: str,
        path: str,
        *,
        what: str,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        files: Any = None,
        data: Any = None,
    ) -> Any:
        kwargs: dict[str, Any] = {}
        if params is not None:
            kwargs["params"] = {k: v for k, v in params.items() if v is not None}
        if json_body is not None:
            kwargs["json"] = json_body
        if files is not None:
            kwargs["files"] = files
        if data is not None:
            kwargs["data"] = data
        try:
            response = self.ctx.http.request(
                method, self.prefix + path, headers=self.headers(), **kwargs
            )
        except ToolError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"无法连接 RAGFlow（{self.base}）：{exc}") from exc
        self.ctx.raise_for_status(response, what)
        body = _json_body(response, what)
        if isinstance(body, dict):
            code = body.get("code", 0)
            if code not in (0, None):
                message = body.get("message") or body.get("msg") or body
                raise ToolError(f"{what}失败：{message}"[:800])
        return body


def _require_api_key(client: _Client, feature: str) -> None:
    if client.mode != "api_key":
        raise ToolError(
            f"{feature}仅支持 API Key 模式。请在插件设置中把认证方式改为 api_key，"
            "并填写 RAGFlow「设置 → API Key」中生成的密钥。"
        )


# ── normalisers ──────────────────────────────────────────────────────────


def _dataset_row(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {
        "id": _pick(raw, "id"),
        "name": _pick(raw, "name"),
        "description": _pick(raw, "description"),
        "document_count": _pick(raw, "document_count", "doc_num", default=0),
        "chunk_count": _pick(raw, "chunk_count", "chunk_num", default=0),
        "token_count": _pick(raw, "token_count", "token_num", default=0),
        "chunk_method": _pick(raw, "chunk_method", "parser_id"),
        "embedding_model": _pick(raw, "embedding_model", "embd_id"),
        "permission": _pick(raw, "permission"),
        "create_time": _pick(raw, "create_time"),
        "update_time": _pick(raw, "update_time"),
    }


def _doc_row(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    run = _pick(raw, "run")
    if str(run) in RUN_STATUS:
        run = RUN_STATUS[str(run)]
    return {
        "id": _pick(raw, "id"),
        "name": _pick(raw, "name"),
        "dataset_id": _pick(raw, "dataset_id", "kb_id"),
        "run": run,
        "progress": _pick(raw, "progress"),
        "progress_msg": _pick(raw, "progress_msg"),
        "chunk_count": _pick(raw, "chunk_count", "chunk_num", default=0),
        "token_count": _pick(raw, "token_count", "token_num", default=0),
        "chunk_method": _pick(raw, "chunk_method", "parser_id"),
        "size": _pick(raw, "size"),
        "type": _pick(raw, "type"),
        "create_time": _pick(raw, "create_time"),
        "update_time": _pick(raw, "update_time"),
    }


def _available(raw: dict[str, Any]) -> bool:
    value = _pick(raw, "available")
    if value is None:
        value = _pick(raw, "available_int")
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ("0", "false", "no", "off", "")


def _chunk_row(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {
        "id": _pick(raw, "id", "chunk_id"),
        "content": _pick(raw, "content", "content_with_weight", default=""),
        "document_id": _pick(raw, "document_id", "doc_id"),
        "document_name": _pick(raw, "document_keyword", "docnm_kwd"),
        "dataset_id": _pick(raw, "dataset_id", "kb_id"),
        "important_keywords": _pick(raw, "important_keywords", "important_kwd", default=[]),
        "questions": _pick(raw, "questions", "question_kwd", default=[]),
        "available": _available(raw),
        "image_id": _pick(raw, "image_id", "img_id"),
        "positions": _pick(raw, "positions", default=[]),
    }


def _retrieval_chunk(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {
        "id": _pick(raw, "id", "chunk_id"),
        "content": _pick(raw, "content", "content_with_weight", default=""),
        "document_id": _pick(raw, "document_id", "doc_id"),
        "document_name": _pick(raw, "document_keyword", "docnm_kwd"),
        "dataset_id": _pick(raw, "dataset_id", "kb_id"),
        "similarity": _pick(raw, "similarity"),
        "vector_similarity": _pick(raw, "vector_similarity"),
        "term_similarity": _pick(raw, "term_similarity"),
        "important_keywords": _pick(raw, "important_keywords", "important_kwd", default=[]),
        "questions": _pick(raw, "questions", "question_kwd", default=[]),
        "positions": _pick(raw, "positions", default=[]),
    }


def _chat_row(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    datasets = raw.get("datasets") or raw.get("dataset_ids") or []
    dataset_ids = [
        _pick(item, "id") if isinstance(item, dict) else item
        for item in datasets
        if (_pick(item, "id") if isinstance(item, dict) else item)
    ]
    llm = raw.get("llm")
    model = _pick(llm, "model_name") if isinstance(llm, dict) else llm
    return {
        "id": _pick(raw, "id"),
        "name": _pick(raw, "name"),
        "description": _pick(raw, "description"),
        "dataset_ids": dataset_ids,
        "model": model,
        "create_time": _pick(raw, "create_time"),
        "update_time": _pick(raw, "update_time"),
    }


# ── datasets ─────────────────────────────────────────────────────────────


def _all_datasets(client: _Client) -> list[dict[str, Any]]:
    """Fetch every dataset, following pagination (used for name lookup)."""
    rows: list[dict[str, Any]] = []
    page = 1
    while page <= 50:
        if client.mode == "api_key":
            body = client.request(
                "GET",
                "/datasets",
                what="列出数据集",
                params={"page": page, "page_size": PAGE_SIZE_ALL},
            )
            data = body.get("data") if isinstance(body, dict) else None
            total = body.get("total_datasets") if isinstance(body, dict) else None
        else:
            body = client.request(
                "POST",
                "/kb/list",
                what="列出数据集",
                params={"page": page, "page_size": PAGE_SIZE_ALL},
                json_body={},
            )
            block = body.get("data") if isinstance(body, dict) else None
            data = block.get("kbs") if isinstance(block, dict) else None
            total = block.get("total") if isinstance(block, dict) else None
        if not isinstance(data, list) or not data:
            break
        rows.extend(item for item in data if isinstance(item, dict))
        if len(data) < PAGE_SIZE_ALL:
            break
        try:
            if total is not None and len(rows) >= int(total):
                break
        except (TypeError, ValueError):
            pass
        page += 1
    return rows


def login(params: dict, ctx: PluginContext) -> Any:
    client = _Client(ctx)
    if client.mode == "api_key":
        body = client.request(
            "GET",
            "/datasets",
            what="验证 API Key",
            params={"page": 1, "page_size": 1},
        )
        total = body.get("total_datasets") if isinstance(body, dict) else None
        return {
            "connected": True,
            "mode": "api_key",
            "base_url": client.base,
            "datasets_total": total,
        }

    token, user = _login_password(ctx, client.base)
    profile = {
        key: user.get(key)
        for key in ("id", "email", "nickname", "avatar", "tenant_id", "language", "create_date")
        if user.get(key) is not None
    }
    result: dict[str, Any] = {
        "connected": True,
        "mode": "password",
        "base_url": client.base,
        "user": profile,
    }
    if _bool(params.get("return_token"), False):
        result["authorization"] = token
    return result


def list_datasets(params: dict, ctx: PluginContext) -> Any:
    client = _Client(ctx)
    rows = _all_datasets(client)
    keyword = _text(params.get("name")).lower()
    if keyword:
        rows = [row for row in rows if keyword in _text(row.get("name")).lower()]
    page = _int(params.get("page"), 1, 1, 100_000)
    page_size = _int(params.get("page_size"), 30, 1, 200)
    start = (page - 1) * page_size
    return {
        "total": len(rows),
        "page": page,
        "page_size": page_size,
        "datasets": [_dataset_row(row) for row in rows[start : start + page_size]],
    }


def create_dataset(params: dict, ctx: PluginContext) -> Any:
    name = _required(params, "name")
    description = _text(params.get("description"))
    chunk_method = _text(params.get("chunk_method"))
    embedding_model = _text(params.get("embedding_model"))
    permission = _text(params.get("permission"))
    parser_config = params.get("parser_config")
    if parser_config is not None and not isinstance(parser_config, dict):
        raise ToolError("parser_config 必须是 JSON 对象")
    client = _Client(ctx)

    if client.mode == "api_key":
        payload: dict[str, Any] = {"name": name}
        if description:
            payload["description"] = description
        if chunk_method:
            payload["chunk_method"] = chunk_method
        if embedding_model:
            payload["embedding_model"] = embedding_model
        if permission:
            payload["permission"] = permission
        if parser_config:
            payload["parser_config"] = parser_config
        body = client.request("POST", "/datasets", what="创建数据集", json_body=payload)
        return _dataset_row(_data(body))

    payload = {"name": name}
    if description:
        payload["description"] = description
    if chunk_method:
        payload["parser_id"] = chunk_method
    body = client.request("POST", "/kb/create", what="创建数据集", json_body=payload)
    block = _data(body)
    dataset_id = _pick(block, "kb_id")
    notes = []
    if embedding_model:
        notes.append("账号密码模式不支持指定 embedding_model，已使用 RAGFlow 默认模型")
    if permission:
        notes.append("账号密码模式不支持设置 permission，已使用默认值")
    if parser_config:
        notes.append("账号密码模式不支持自定义 parser_config，已使用 RAGFlow 默认切片配置")
    result = {"id": dataset_id, "name": name}
    if dataset_id:
        detail = client.request(
            "GET", "/kb/detail", what="读取数据集", params={"kb_id": dataset_id}
        )
        result = _dataset_row(_data(detail))
    if notes:
        result["notes"] = notes
    return result


def update_dataset(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    client = _Client(ctx)

    if client.mode == "api_key":
        payload: dict[str, Any] = {}
        for src, dst in (
            ("name", "name"),
            ("description", "description"),
            ("chunk_method", "chunk_method"),
            ("embedding_model", "embedding_model"),
            ("permission", "permission"),
        ):
            if params.get(src) is not None:
                payload[dst] = _text(params.get(src))
        parser_config = params.get("parser_config")
        if parser_config is not None:
            if not isinstance(parser_config, dict):
                raise ToolError("parser_config 必须是 JSON 对象")
            payload["parser_config"] = parser_config
        if not payload:
            raise ToolError("请至少提供一个要修改的字段")
        body = client.request(
            "PUT", f"/datasets/{dataset_id}", what="更新数据集", json_body=payload
        )
        return _dataset_row(_data(body))

    if params.get("embedding_model") is not None or params.get("permission") is not None:
        raise ToolError("账号密码模式不支持修改 embedding_model / permission，请改用 API Key 模式。")
    if params.get("parser_config") is not None:
        raise ToolError("账号密码模式不支持修改 parser_config，请改用 API Key 模式。")
    detail = client.request("GET", "/kb/detail", what="读取数据集", params={"kb_id": dataset_id})
    current = _data(detail) or {}
    payload = {
        "kb_id": dataset_id,
        "name": _text(params.get("name")) or _text(current.get("name")),
        "description": (
            _text(params.get("description"))
            if params.get("description") is not None
            else _text(current.get("description"))
        ),
        "parser_id": _text(params.get("chunk_method")) or _text(current.get("parser_id")) or "naive",
    }
    client.request("POST", "/kb/update", what="更新数据集", json_body=payload)
    detail = client.request("GET", "/kb/detail", what="读取数据集", params={"kb_id": dataset_id})
    return _dataset_row(_data(detail))


def delete_datasets(params: dict, ctx: PluginContext) -> Any:
    dataset_ids = _str_list(params.get("dataset_ids"))
    if not dataset_ids:
        raise ToolError("请提供 dataset_ids")
    client = _Client(ctx)
    if client.mode == "api_key":
        client.request(
            "DELETE", "/datasets", what="删除数据集", json_body={"ids": dataset_ids}
        )
        return {"deleted": dataset_ids}

    deleted: list[str] = []
    errors: dict[str, str] = {}
    for dataset_id in dataset_ids:
        try:
            client.request(
                "POST", "/kb/rm", what=f"删除数据集 {dataset_id}", json_body={"kb_id": dataset_id}
            )
            deleted.append(dataset_id)
        except ToolError as exc:
            errors[dataset_id] = str(exc)
    return {"deleted": deleted, "errors": errors}


def _resolve_dataset_ids(client: _Client, params: dict) -> list[str]:
    ids = _str_list(params.get("dataset_ids"))
    names = _str_list(params.get("dataset_names"))
    if not names:
        return ids

    rows = _all_datasets(client)
    by_name = {_text(row.get("name")).lower(): _text(row.get("id")) for row in rows}
    missing: list[str] = []
    for name in names:
        found = by_name.get(name.lower())
        if found:
            if found not in ids:
                ids.append(found)
        else:
            missing.append(name)
    if missing:
        available = "、".join(_text(row.get("name")) for row in rows[:20]) or "无"
        raise ToolError(f"找不到数据集：{'、'.join(missing)}。现有数据集：{available}")
    return ids


# ── documents ────────────────────────────────────────────────────────────


def _document_page(
    client: _Client, dataset_id: str, page: int, page_size: int, keywords: str
) -> tuple[int, list[dict[str, Any]]]:
    if client.mode == "api_key":
        body = client.request(
            "GET",
            f"/datasets/{dataset_id}/documents",
            what="列出文档",
            params={"page": page, "page_size": page_size, "keywords": keywords},
        )
    else:
        body = client.request(
            "POST",
            "/document/list",
            what="列出文档",
            params={
                "kb_id": dataset_id,
                "page": page,
                "page_size": page_size,
                "keywords": keywords,
            },
            json_body={},
        )
    block = _data(body) or {}
    docs = block.get("docs") if isinstance(block, dict) else []
    total = block.get("total") if isinstance(block, dict) else 0
    try:
        total = int(total or 0)
    except (TypeError, ValueError):
        total = 0
    return total, [item for item in docs or [] if isinstance(item, dict)]


def list_documents(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    page = _int(params.get("page"), 1, 1, 100_000)
    page_size = _int(params.get("page_size"), 30, 1, 200)
    client = _Client(ctx)
    total, docs = _document_page(
        client, dataset_id, page, page_size, _text(params.get("keywords"))
    )
    return {
        "dataset_id": dataset_id,
        "total": total,
        "page": page,
        "page_size": page_size,
        "documents": [_doc_row(doc) for doc in docs],
    }


def _read_upload(params: dict) -> tuple[str, bytes]:
    file_path = _text(params.get("file_path"))
    filename = _text(params.get("filename"))
    if file_path:
        path = Path(file_path).expanduser()
        if not path.is_file():
            raise ToolError(f"文件不存在：{file_path}")
        size = path.stat().st_size
        if size <= 0:
            raise ToolError("文件为空")
        if size > MAX_UPLOAD_BYTES:
            raise ToolError(f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 限制")
        return filename or path.name, path.read_bytes()

    content = params.get("content")
    if content is None or str(content) == "":
        raise ToolError("请提供 file_path（本地文件路径）或 content（文本内容）")
    filename = filename or "sidekick-note.txt"
    if not Path(filename).suffix:
        filename += ".txt"
    return filename, str(content).encode("utf-8")


def _parse_documents(
    client: _Client, dataset_id: str, document_ids: list[str], delete_existing: bool
) -> dict[str, Any]:
    if client.mode == "api_key":
        client.request(
            "POST",
            f"/datasets/{dataset_id}/chunks",
            what="开始文档切片",
            json_body={"document_ids": document_ids},
        )
    else:
        client.request(
            "POST",
            "/document/run",
            what="开始文档切片",
            json_body={
                "doc_ids": document_ids,
                "run": 1,
                "delete": bool(delete_existing),
            },
        )
    return {
        "started": True,
        "document_ids": document_ids,
        "hint": (
            "切片在后台异步执行。稍后用 list_documents 查看 run 是否变为 DONE；"
            "DONE 后可用 list_chunks 查看切片，或用 retrieve 检索。"
        ),
    }


def upload_document(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    filename, blob = _read_upload(params)
    name_bytes = filename.encode("utf-8")
    if len(name_bytes) > 128:
        raise ToolError("文件名超过 RAGFlow 的 128 字节限制，请用 filename 参数指定更短的文件名")
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    files = {"file": (filename, blob, mime)}
    client = _Client(ctx)

    if client.mode == "api_key":
        body = client.request(
            "POST",
            f"/datasets/{dataset_id}/documents",
            what="上传文档",
            files=files,
        )
    else:
        body = client.request(
            "POST",
            "/document/upload",
            what="上传文档",
            data={"kb_id": dataset_id},
            files=files,
        )
    block = _data(body)
    if isinstance(block, list):
        docs = [_doc_row(item) for item in block if isinstance(item, dict)]
    elif isinstance(block, dict):
        docs = [_doc_row(block)]
    else:
        docs = []
    result: dict[str, Any] = {"uploaded": docs}
    document_ids = [doc["id"] for doc in docs if doc.get("id")]
    if _bool(params.get("auto_parse"), True) and document_ids:
        result["parse"] = _parse_documents(
            client, dataset_id, document_ids, delete_existing=False
        )
    return result


def parse_documents(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    document_ids = _str_list(params.get("document_ids"))
    if not document_ids:
        raise ToolError("请提供 document_ids")
    client = _Client(ctx)
    return _parse_documents(
        client,
        dataset_id,
        document_ids,
        delete_existing=_bool(params.get("delete_existing"), True),
    )


def stop_parsing(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    document_ids = _str_list(params.get("document_ids"))
    if not document_ids:
        raise ToolError("请提供 document_ids")
    client = _Client(ctx)
    if client.mode == "api_key":
        client.request(
            "DELETE",
            f"/datasets/{dataset_id}/chunks",
            what="停止切片",
            json_body={"document_ids": document_ids},
        )
    else:
        client.request(
            "POST",
            "/document/run",
            what="停止切片",
            json_body={"doc_ids": document_ids, "run": 2},
        )
    return {"stopped": document_ids}


def delete_documents(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    document_ids = _str_list(params.get("document_ids"))
    if not document_ids:
        raise ToolError("请提供 document_ids")
    client = _Client(ctx)
    if client.mode == "api_key":
        client.request(
            "DELETE",
            f"/datasets/{dataset_id}/documents",
            what="删除文档",
            json_body={"ids": document_ids},
        )
    else:
        client.request(
            "POST",
            "/document/rm",
            what="删除文档",
            json_body={"doc_id": document_ids},
        )
    return {"deleted": document_ids}


# ── chunks ───────────────────────────────────────────────────────────────


def list_chunks(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    document_id = _required(params, "document_id")
    chunk_id = _text(params.get("chunk_id"))
    page = _int(params.get("page"), 1, 1, 100_000)
    page_size = _int(params.get("page_size"), 30, 1, 200)
    keywords = _text(params.get("keywords"))
    client = _Client(ctx)

    if chunk_id:
        if client.mode == "api_key":
            body = client.request(
                "GET",
                f"/datasets/{dataset_id}/documents/{document_id}/chunks",
                what="读取切片",
                params={"id": chunk_id},
            )
            block = _data(body) or {}
            raw_chunks = block.get("chunks") if isinstance(block, dict) else []
            doc = block.get("doc") if isinstance(block, dict) else None
        else:
            body = client.request(
                "GET", "/chunk/get", what="读取切片", params={"chunk_id": chunk_id}
            )
            raw = _data(body)
            raw_chunks = [raw] if isinstance(raw, dict) else []
            doc = None
        chunks = [
            _chunk_row(item) for item in raw_chunks or [] if isinstance(item, dict)
        ]
        if not chunks:
            raise ToolError(f"找不到切片 {chunk_id}")
        return {
            "dataset_id": dataset_id,
            "document_id": document_id,
            "chunk_id": chunk_id,
            "total": len(chunks),
            "chunk": chunks[0],
            "chunks": chunks,
            "document": _doc_row(doc) if isinstance(doc, dict) else None,
        }

    if client.mode == "api_key":
        body = client.request(
            "GET",
            f"/datasets/{dataset_id}/documents/{document_id}/chunks",
            what="列出切片",
            params={"page": page, "page_size": page_size, "keywords": keywords},
        )
    else:
        body = client.request(
            "POST",
            "/chunk/list",
            what="列出切片",
            json_body={
                "doc_id": document_id,
                "page": page,
                "size": page_size,
                "keywords": keywords,
            },
        )
    block = _data(body) or {}
    chunks = block.get("chunks") if isinstance(block, dict) else []
    total = block.get("total") if isinstance(block, dict) else 0
    try:
        total = int(total or 0)
    except (TypeError, ValueError):
        total = 0
    doc = block.get("doc") if isinstance(block, dict) else None
    return {
        "dataset_id": dataset_id,
        "document_id": document_id,
        "total": total,
        "page": page,
        "page_size": page_size,
        "chunks": [_chunk_row(item) for item in chunks or [] if isinstance(item, dict)],
        "document": _doc_row(doc) if isinstance(doc, dict) else None,
    }


def _get_chunk(client: _Client, dataset_id: str, document_id: str, chunk_id: str) -> dict[str, Any]:
    if client.mode == "api_key":
        body = client.request(
            "GET",
            f"/datasets/{dataset_id}/documents/{document_id}/chunks",
            what="读取切片",
            params={"id": chunk_id},
        )
        block = _data(body) or {}
        chunks = block.get("chunks") if isinstance(block, dict) else []
        for item in chunks or []:
            if isinstance(item, dict):
                return _chunk_row(item)
        raise ToolError(f"找不到切片 {chunk_id}")
    body = client.request(
        "GET", "/chunk/get", what="读取切片", params={"chunk_id": chunk_id}
    )
    return _chunk_row(_data(body))


def add_chunk(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    document_id = _required(params, "document_id")
    content = _text(params.get("content"))
    if not content:
        raise ToolError("content 不能为空")
    important = _str_list(params.get("important_keywords"))
    questions = _str_list(params.get("questions"))
    client = _Client(ctx)

    if client.mode == "api_key":
        payload: dict[str, Any] = {"content": content}
        if important:
            payload["important_keywords"] = important
        if questions:
            payload["questions"] = questions
        body = client.request(
            "POST",
            f"/datasets/{dataset_id}/documents/{document_id}/chunks",
            what="新增切片",
            json_body=payload,
        )
        chunk = _pick(_data(body), "chunk")
        if isinstance(chunk, dict):
            return _chunk_row(chunk)
    else:
        payload = {"doc_id": document_id, "content_with_weight": content}
        if important:
            payload["important_kwd"] = important
        if questions:
            payload["question_kwd"] = questions
        body = client.request("POST", "/chunk/create", what="新增切片", json_body=payload)
        chunk_id = _pick(_data(body), "chunk_id")
        if chunk_id:
            return _get_chunk(client, dataset_id, document_id, str(chunk_id))
    raise ToolError("切片已提交，但 RAGFlow 未返回切片信息；请用 list_chunks 查看。")


def update_chunk(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    document_id = _required(params, "document_id")
    chunk_id = _required(params, "chunk_id")
    content = params.get("content")
    important = params.get("important_keywords")
    questions = params.get("questions")
    available = params.get("available")
    if content is None and important is None and questions is None and available is None:
        raise ToolError("请至少提供一个要修改的字段")
    client = _Client(ctx)

    if client.mode == "api_key":
        payload: dict[str, Any] = {}
        if content is not None:
            payload["content"] = _text(content)
        if important is not None:
            payload["important_keywords"] = _str_list(important)
        if questions is not None:
            payload["questions"] = _str_list(questions)
        if available is not None:
            payload["available"] = _bool(available)
        client.request(
            "PUT",
            f"/datasets/{dataset_id}/documents/{document_id}/chunks/{chunk_id}",
            what="更新切片",
            json_body=payload,
        )
        return _get_chunk(client, dataset_id, document_id, chunk_id)

    # Password mode: availability-only changes use /chunk/switch (no re-embedding).
    if content is None and important is None and questions is None and available is not None:
        client.request(
            "POST",
            "/chunk/switch",
            what="更新切片可用状态",
            json_body={
                "doc_id": document_id,
                "chunk_ids": [chunk_id],
                "available_int": 1 if _bool(available) else 0,
            },
        )
        return _get_chunk(client, dataset_id, document_id, chunk_id)

    current = _get_chunk(client, dataset_id, document_id, chunk_id)
    payload = {
        "doc_id": document_id,
        "chunk_id": chunk_id,
        "content_with_weight": _text(content) if content is not None else current.get("content", ""),
    }
    if important is not None:
        payload["important_kwd"] = _str_list(important)
    if questions is not None:
        payload["question_kwd"] = _str_list(questions)
    if available is not None:
        payload["available_int"] = 1 if _bool(available) else 0
    client.request("POST", "/chunk/set", what="更新切片", json_body=payload)
    return _get_chunk(client, dataset_id, document_id, chunk_id)


def delete_chunks(params: dict, ctx: PluginContext) -> Any:
    dataset_id = _required(params, "dataset_id")
    document_id = _required(params, "document_id")
    chunk_ids = _str_list(params.get("chunk_ids"))
    if not chunk_ids:
        raise ToolError("请提供 chunk_ids")
    client = _Client(ctx)
    if client.mode == "api_key":
        client.request(
            "DELETE",
            f"/datasets/{dataset_id}/documents/{document_id}/chunks",
            what="删除切片",
            json_body={"chunk_ids": chunk_ids},
        )
    else:
        client.request(
            "POST",
            "/chunk/rm",
            what="删除切片",
            json_body={"doc_id": document_id, "chunk_ids": chunk_ids},
        )
    return {"deleted": chunk_ids}


# ── retrieval ────────────────────────────────────────────────────────────


def retrieve(params: dict, ctx: PluginContext) -> Any:
    question = _required(params, "question")
    client = _Client(ctx)
    dataset_ids = _resolve_dataset_ids(client, params)
    if not dataset_ids:
        raise ToolError("请提供 dataset_ids 或 dataset_names")
    document_ids = _str_list(params.get("document_ids"))
    page = _int(params.get("page"), 1, 1, 100_000)
    page_size = _int(params.get("page_size"), 30, 1, 100)
    top_k = _int(params.get("top_k"), 1024, 1, 100_000)
    similarity_threshold = _float(params.get("similarity_threshold"), 0.2, 0.0, 1.0)
    vector_weight = _float(params.get("vector_similarity_weight"), 0.3, 0.0, 1.0)
    keyword = _bool(params.get("keyword"), False)
    use_kg = _bool(params.get("use_kg"), False)
    highlight = _bool(params.get("highlight"), False)
    rerank_id = _text(params.get("rerank_id"))
    languages = _str_list(params.get("cross_languages"))

    if client.mode == "api_key":
        payload: dict[str, Any] = {
            "dataset_ids": dataset_ids,
            "question": question,
            "page": page,
            "page_size": page_size,
            "similarity_threshold": similarity_threshold,
            "vector_similarity_weight": vector_weight,
            "top_k": top_k,
            "keyword": keyword,
            "highlight": highlight,
            "use_kg": use_kg,
        }
        if document_ids:
            payload["document_ids"] = document_ids
        if rerank_id:
            payload["rerank_id"] = rerank_id
        if languages:
            payload["cross_languages"] = languages
        body = client.request("POST", "/retrieval", what="检索", json_body=payload)
    else:
        payload = {
            "kb_id": dataset_ids,
            "question": question,
            "page": page,
            "size": page_size,
            "similarity_threshold": similarity_threshold,
            "vector_similarity_weight": vector_weight,
            "top_k": top_k,
            "keyword": keyword,
            "highlight": highlight,
            "use_kg": use_kg,
        }
        if document_ids:
            payload["doc_ids"] = document_ids
        if rerank_id:
            payload["rerank_id"] = rerank_id
        if languages:
            payload["cross_languages"] = languages
        body = client.request(
            "POST", "/chunk/retrieval_test", what="检索", json_body=payload
        )

    block = _data(body) or {}
    chunks = block.get("chunks") if isinstance(block, dict) else []
    total = _pick(block, "total")
    if total is None and isinstance(chunks, list):
        total = len(chunks)
    return {
        "question": question,
        "dataset_ids": dataset_ids,
        "total": total,
        "chunks": [
            _retrieval_chunk(item) for item in chunks or [] if isinstance(item, dict)
        ],
        "doc_aggs": _pick(block, "doc_aggs", default=[]),
        "labels": _pick(block, "labels", default=[]),
    }


# ── chats & agents (API Key mode only) ───────────────────────────────────


def list_chats(params: dict, ctx: PluginContext) -> Any:
    client = _Client(ctx)
    _require_api_key(client, "对话列表")
    page = _int(params.get("page"), 1, 1, 100_000)
    page_size = _int(params.get("page_size"), 30, 1, 200)
    body = client.request(
        "GET", "/chats", what="列出对话", params={"page": page, "page_size": page_size}
    )
    data = _data(body) or []
    return {
        "total": len(data) if isinstance(data, list) else 0,
        "page": page,
        "page_size": page_size,
        "chats": [_chat_row(item) for item in data or [] if isinstance(item, dict)],
    }


def create_chat(params: dict, ctx: PluginContext) -> Any:
    client = _Client(ctx)
    _require_api_key(client, "创建对话")
    name = _required(params, "name")
    dataset_ids = _str_list(params.get("dataset_ids"))
    if not dataset_ids:
        raise ToolError("请提供 dataset_ids（对话至少绑定一个已解析的数据集）")
    payload: dict[str, Any] = {"name": name, "dataset_ids": dataset_ids}
    model = _text(params.get("model_name"))
    if model:
        payload["llm"] = {"model_name": model}
    body = client.request("POST", "/chats", what="创建对话", json_body=payload)
    return _chat_row(_data(body))


def ask(params: dict, ctx: PluginContext) -> Any:
    client = _Client(ctx)
    _require_api_key(client, "对话问答")
    chat_id = _required(params, "chat_id")
    question = _required(params, "question")
    session_id = _text(params.get("session_id"))
    if not session_id:
        session = client.request(
            "POST",
            f"/chats/{chat_id}/sessions",
            what="创建会话",
            json_body={"name": _text(params.get("session_name")) or "Sidekick 会话"},
        )
        session_id = _text(_pick(_data(session), "id"))
        if not session_id:
            raise ToolError("创建会话失败：RAGFlow 未返回 session_id")
    body = client.request(
        "POST",
        f"/chats/{chat_id}/completions",
        what="对话问答",
        json_body={"question": question, "stream": False, "session_id": session_id},
    )
    block = _data(body) or {}
    reference = block.get("reference") if isinstance(block, dict) else {}
    chunks = reference.get("chunks") if isinstance(reference, dict) else []
    return {
        "answer": _pick(block, "answer", "content", default=""),
        "chat_id": chat_id,
        "session_id": session_id,
        "message_id": _pick(block, "id"),
        "reference_chunks": [
            _retrieval_chunk(item) for item in chunks or [] if isinstance(item, dict)
        ],
    }


def list_agents(params: dict, ctx: PluginContext) -> Any:
    client = _Client(ctx)
    _require_api_key(client, "Agent 列表")
    page = _int(params.get("page"), 1, 1, 100_000)
    page_size = _int(params.get("page_size"), 30, 1, 200)
    body = client.request(
        "GET", "/agents", what="列出 Agent", params={"page": page, "page_size": page_size}
    )
    data = _data(body) or []
    agents = [
        {
            "id": _pick(item, "id"),
            "title": _pick(item, "title"),
            "description": _pick(item, "description"),
            "update_time": _pick(item, "update_time"),
        }
        for item in data or []
        if isinstance(item, dict)
    ] if isinstance(data, list) else []
    return {"page": page, "page_size": page_size, "agents": agents}


def run_agent(params: dict, ctx: PluginContext) -> Any:
    client = _Client(ctx)
    _require_api_key(client, "运行 Agent")
    agent_id = _required(params, "agent_id")
    question = _required(params, "question")
    session_id = _text(params.get("session_id"))
    if not session_id:
        session = client.request(
            "POST",
            f"/agents/{agent_id}/sessions",
            what="创建 Agent 会话",
            json_body={},
        )
        session_id = _text(_pick(_data(session), "id"))
        if not session_id:
            raise ToolError("创建 Agent 会话失败：RAGFlow 未返回 session_id")
    body = client.request(
        "POST",
        f"/agents/{agent_id}/completions",
        what="运行 Agent",
        json_body={"question": question, "stream": False, "session_id": session_id},
    )
    block = _data(body) or {}
    if isinstance(block, str):
        raise ToolError(f"Agent 运行失败：{block}")
    payload = block.get("data") if isinstance(block, dict) else {}
    reference = payload.get("reference") if isinstance(payload, dict) else {}
    chunks = reference.get("chunks") if isinstance(reference, dict) else []
    return {
        "answer": _pick(payload, "content", "answer", default=""),
        "agent_id": agent_id,
        "session_id": session_id,
        "event": _pick(block, "event"),
        "reference_chunks": [
            _retrieval_chunk(item) for item in chunks or [] if isinstance(item, dict)
        ],
    }


# ── credential validation ────────────────────────────────────────────────


def validate_credentials(ctx: PluginContext) -> str:
    client = _Client(ctx)
    if client.mode == "api_key":
        client.request(
            "GET", "/datasets", what="验证 API Key", params={"page": 1, "page_size": 1}
        )
        return f"已连接 RAGFlow（{client.base}），API Key 可用。"
    _, user = _login_password(ctx, client.base)
    who = _pick(user, "email") or ctx.credential("email")
    return f"已登录 RAGFlow（{client.base}）：{who}"
