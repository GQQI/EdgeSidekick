"""Parse source files into symbols, identifier counts and chunks.

tree-sitter is optional: when the grammar wheel is missing (or the runtime is
an unsupported CPython build) ``parse_source`` falls back to the regex symbol
scanner used by the old index. Callers never need to care.
"""

from __future__ import annotations

import importlib
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Optional

from .model import LANG_BY_SUFFIX

try:  # pragma: no cover - availability depends on the interpreter
    from tree_sitter import Language, Parser  # type: ignore

    _TS_AVAILABLE = True
except Exception:  # ImportError, or a DLL that cannot load on alpha CPython
    Language = None  # type: ignore
    Parser = None  # type: ignore
    _TS_AVAILABLE = False


@dataclass(frozen=True)
class _LanguageSpec:
    module: str
    factory: str
    defs: dict[str, str]
    idents: frozenset[str]
    imports: frozenset[str]


_JS_DEFS = {
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "class_declaration": "class",
    "method_definition": "method",
    "variable_declarator": "variable",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
}

_JS_IDENTS = frozenset(
    {
        "identifier",
        "property_identifier",
        "shorthand_property_identifier",
        "private_property_identifier",
    }
)

_SPECS: dict[str, _LanguageSpec] = {
    "python": _LanguageSpec(
        "tree_sitter_python",
        "language",
        {
            "function_definition": "function",
            "class_definition": "class",
        },
        frozenset({"identifier"}),
        frozenset({"import_statement", "import_from_statement"}),
    ),
    "javascript": _LanguageSpec(
        "tree_sitter_javascript",
        "language",
        dict(_JS_DEFS),
        _JS_IDENTS,
        frozenset({"import_statement", "export_statement"}),
    ),
    "typescript": _LanguageSpec(
        "tree_sitter_typescript",
        "language_typescript",
        {
            **_JS_DEFS,
            "abstract_class_declaration": "class",
            "module_declaration": "module",
            "function_signature": "function",
            "method_signature": "method",
        },
        _JS_IDENTS | frozenset({"type_identifier", "enum_member_identifier"}),
        frozenset({"import_statement", "export_statement"}),
    ),
    "tsx": _LanguageSpec(
        "tree_sitter_typescript",
        "language_tsx",
        {
            **_JS_DEFS,
            "abstract_class_declaration": "class",
            "module_declaration": "module",
            "function_signature": "function",
            "method_signature": "method",
        },
        _JS_IDENTS | frozenset({"type_identifier", "enum_member_identifier"}),
        frozenset({"import_statement", "export_statement"}),
    ),
    "go": _LanguageSpec(
        "tree_sitter_go",
        "language",
        {
            "function_declaration": "function",
            "method_declaration": "method",
            "type_spec": "type",
            "type_alias": "type",
            "var_spec": "variable",
            "const_spec": "constant",
        },
        frozenset({"identifier", "field_identifier", "package_identifier", "type_identifier"}),
        frozenset({"import_spec"}),
    ),
    "rust": _LanguageSpec(
        "tree_sitter_rust",
        "language",
        {
            "function_item": "function",
            "struct_item": "struct",
            "enum_item": "enum",
            "trait_item": "trait",
            "type_item": "type",
            "const_item": "constant",
            "static_item": "static",
            "mod_item": "module",
            "macro_definition": "macro",
        },
        frozenset({"identifier", "type_identifier", "field_identifier"}),
        frozenset({"use_declaration"}),
    ),
}

_CALL_NODES: dict[str, frozenset[str]] = {
    "python": frozenset({"call"}),
    "javascript": frozenset({"call_expression", "new_expression"}),
    "typescript": frozenset({"call_expression", "new_expression"}),
    "tsx": frozenset({"call_expression", "new_expression"}),
    "go": frozenset({"call_expression"}),
    "rust": frozenset({"call_expression", "macro_invocation"}),
}

_CALLEE_TAIL_RE = re.compile(r"([A-Za-z_$][\w$]*)\s*!?\s*$")

_STOPWORDS = frozenset(
    {
        "self",
        "this",
        "true",
        "false",
        "none",
        "null",
        "nil",
        "undefined",
        "return",
        "import",
        "export",
        "from",
        "class",
        "def",
        "func",
        "function",
        "struct",
        "interface",
        "type",
        "enum",
        "const",
        "let",
        "var",
        "async",
        "await",
        "yield",
        "public",
        "private",
        "protected",
        "static",
        "void",
        "string",
        "number",
        "boolean",
        "object",
        "args",
        "kwargs",
        "props",
        "state",
    }
)

_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?"
    r"(?:public\s+|private\s+|protected\s+|static\s+|async\s+|abstract\s+)*"
    r"(?:function|class|interface|enum|type|struct|trait|impl|def|fn|func)\s+"
    r"((?:[^\W\d]|\$)[\w$]*)"
    r"|^\s*(?:const|let|var)\s+((?:[^\W\d]|\$)[\w$]*)",
    re.MULTILINE,
)

_IDENT_RE = re.compile(r"(?:[^\W\d]|\$)[\w$]*")
_IDENT_NAME_RE = re.compile(r"^(?:[^\W\d]|\$)[\w$]*$")
_IMPORT_LINE_RE = re.compile(
    r"^\s*(?:import\b|from\s+\S+\s+import\b|use\s+\S+|using\s+\S+|"
    r"#include\b|require\s*\()",
    re.MULTILINE,
)

_MAX_IDENTS_PER_FILE = 800
_MAX_CHUNKS_PER_FILE = 200
_MAX_CHUNK_LINES = 120
_MAX_CHUNK_CHARS = 6000
_MAX_SIGNATURE_CHARS = 220

_lang_cache: dict[str, Any] = {}
_lang_lock = threading.Lock()
_thread_local = threading.local()


@dataclass
class ParsedSymbol:
    name: str
    kind: str
    start_line: int
    end_line: int
    signature: str = ""
    container: str = ""


@dataclass
class ParsedChunk:
    name: str
    kind: str
    start_line: int
    end_line: int
    text: str
    container: str = ""


@dataclass
class ParsedCall:
    caller: str
    callee: str
    line: int


@dataclass
class ParsedFile:
    language: str = ""
    backend: str = "regex"
    symbols: list[ParsedSymbol] = field(default_factory=list)
    idents: dict[str, int] = field(default_factory=dict)
    imports: list[tuple[int, str, str]] = field(default_factory=list)
    chunks: list[ParsedChunk] = field(default_factory=list)
    calls: list[ParsedCall] = field(default_factory=list)
    parse_error: bool = False


def treesitter_available() -> bool:
    if os.environ.get("SIDEKICK_TREESITTER", "").strip().lower() in {
        "0",
        "false",
        "off",
        "no",
    }:
        return False
    return _TS_AVAILABLE and bool(_SPECS)


def backend_name() -> str:
    return "tree-sitter" if treesitter_available() else "regex"


def language_for(suffix: str) -> str:
    return LANG_BY_SUFFIX.get((suffix or "").lower(), "")


def _load_language(lang: str) -> Any:
    spec = _SPECS.get(lang)
    if spec is None or not _TS_AVAILABLE:
        return None
    with _lang_lock:
        cached = _lang_cache.get(lang)
        if cached is not None:
            return cached
        try:
            mod = importlib.import_module(spec.module)
            factory = getattr(mod, spec.factory)
            obj = factory()
            language = Language(obj)  # type: ignore[misc]
        except Exception:
            _lang_cache[lang] = False
            return None
        _lang_cache[lang] = language
        return language


def _parser_for(lang: str) -> Any:
    language = _load_language(lang)
    if not language:
        return None
    parsers = getattr(_thread_local, "parsers", None)
    if parsers is None:
        parsers = {}
        _thread_local.parsers = parsers
    parser = parsers.get(lang)
    if parser is None:
        try:
            parser = Parser(language)  # type: ignore[misc]
        except Exception:
            try:
                parser = Parser()  # type: ignore[misc]
                parser.set_language(language)
            except Exception:
                return None
        parsers[lang] = parser
    return parser


def parse_source(
    rel_path: str,
    text: str,
    *,
    use_treesitter: Optional[bool] = None,
) -> ParsedFile:
    """Parse one file. Never raises on grammar/parse failures."""
    suffix = "." + rel_path.rsplit(".", 1)[-1].lower() if "." in rel_path else ""
    lang = language_for(suffix)
    allow_ts = treesitter_available() if use_treesitter is None else bool(use_treesitter)
    if allow_ts and lang:
        try:
            parsed = _parse_with_treesitter(lang, text)
            if parsed is not None:
                parsed.language = lang
                return parsed
        except Exception:
            pass
    return _parse_with_regex(lang, text)


def syntax_error_info(
    rel_path: str,
    text: str,
    *,
    use_treesitter: Optional[bool] = None,
) -> Optional[tuple[int, int, str]]:
    """Return ``(line, col, message)`` for the first tree-sitter syntax error.

    Returns ``None`` when the file parses cleanly or no grammar is available
    (callers should not treat unavailable grammar as a clean pass).
    """
    suffix = "." + rel_path.rsplit(".", 1)[-1].lower() if "." in rel_path else ""
    lang = language_for(suffix)
    allow_ts = treesitter_available() if use_treesitter is None else bool(use_treesitter)
    if not (allow_ts and lang):
        return None
    parser = _parser_for(lang)
    if parser is None:
        return None
    try:
        tree = parser.parse(text.encode("utf-8", errors="ignore"))
    except Exception:
        return None
    root = tree.root_node
    if not getattr(root, "has_error", False):
        return None
    stack = [root]
    while stack:
        node = stack.pop(0)
        try:
            is_bad = node.type == "ERROR" or bool(getattr(node, "is_missing", False))
        except Exception:
            is_bad = False
        if is_bad:
            row, col = node.start_point
            snippet = ""
            try:
                snippet = node.text.decode("utf-8", errors="ignore").strip()[:60]
            except Exception:
                snippet = ""
            msg = "syntax error"
            if snippet:
                msg += f" near {snippet!r}"
            return int(row) + 1, int(col) + 1, msg
        try:
            stack.extend(list(node.children))
        except Exception:
            pass
    return 1, 1, "syntax error"


def _parse_with_treesitter(lang: str, text: str) -> Optional[ParsedFile]:
    parser = _parser_for(lang)
    if parser is None:
        return None
    spec = _SPECS[lang]
    data = text.encode("utf-8", errors="ignore")
    tree = parser.parse(data)
    root = tree.root_node
    lines = text.splitlines()
    parsed = ParsedFile(language=lang, backend="tree-sitter")
    parsed.parse_error = bool(getattr(root, "has_error", False))
    ident_counts: dict[str, int] = {}
    def_spans: set[tuple[int, int]] = set()
    seen_defs: set[tuple[str, int]] = set()
    chunks: list[ParsedChunk] = []
    call_nodes = _CALL_NODES.get(lang, frozenset())

    def node_text(node: Any) -> str:
        try:
            return node.text.decode("utf-8", errors="ignore")
        except Exception:
            return ""

    def walk(node: Any, container: str = "") -> None:
        is_def = node.type in spec.defs
        name_node = _name_node(node) if is_def else None
        name = node_text(name_node).strip() if name_node is not None else ""
        this_container = container
        if is_def and name and _IDENT_NAME_RE.match(name):
            start = node.start_point.row + 1
            end = max(start, node.end_point.row + 1)
            key = (name, start)
            if key not in seen_defs:
                seen_defs.add(key)
                kind = spec.defs[node.type]
                if node.type == "variable_declarator":
                    value = node.child_by_field_name("value")
                    value_type = getattr(value, "type", "") if value is not None else ""
                    if "function" in value_type or "arrow" in value_type:
                        kind = "function"
                signature = _signature(lines, start)
                parsed.symbols.append(
                    ParsedSymbol(
                        name=name,
                        kind=kind,
                        start_line=start,
                        end_line=end,
                        signature=signature,
                        container=container,
                    )
                )
                def_spans.add((name_node.start_byte, name_node.end_byte))
                if kind != "variable" and end > start and len(chunks) < _MAX_CHUNKS_PER_FILE:
                    chunk = _slice_chunk(lines, start, end)
                    if chunk:
                        chunks.append(
                            ParsedChunk(
                                name=name,
                                kind=kind,
                                start_line=start,
                                end_line=start + chunk.count("\n"),
                                text=chunk,
                                container=container,
                            )
                        )
            this_container = name

        if node.type in spec.imports:
            raw = node_text(node)
            module = _import_module(raw)
            if module:
                parsed.imports.append((node.start_point.row + 1, module, raw[:300]))

        if node.type in spec.idents:
            span = (node.start_byte, node.end_byte)
            if span not in def_spans:
                token = node_text(node).strip()
                if (
                    len(token) >= 2
                    and token.lower() not in _STOPWORDS
                    and (token in ident_counts or len(ident_counts) < _MAX_IDENTS_PER_FILE)
                ):
                    ident_counts[token] = ident_counts.get(token, 0) + 1

        if node.type in call_nodes and len(parsed.calls) < 4000:
            callee = _callee_name(node, node_text)
            if callee:
                parsed.calls.append(
                    ParsedCall(
                        caller=this_container,
                        callee=callee,
                        line=node.start_point.row + 1,
                    )
                )

        for child in node.children:
            walk(child, this_container)

    walk(root)
    parsed.idents = ident_counts
    parsed.chunks = chunks
    return parsed


def _callee_name(node: Any, node_text: Any) -> str:
    """Best-effort callee identifier for a call node across supported grammars."""
    target = None
    for field in ("function", "macro", "constructor"):
        try:
            target = node.child_by_field_name(field)
        except Exception:
            target = None
        if target is not None:
            break
    if target is None:
        for child in getattr(node, "children", []) or []:
            ctype = getattr(child, "type", "")
            if ctype in {
                "identifier",
                "attribute",
                "member_expression",
                "selector_expression",
                "field_expression",
                "scoped_identifier",
                "call_expression",
                "parenthesized_expression",
            }:
                target = child
                break
    if target is None:
        return ""
    raw = node_text(target).strip()
    if not raw or len(raw) > 160:
        return ""
    if raw.startswith("(") and raw.endswith(")"):
        raw = raw[1:-1].strip()
    tail = raw.split(".")[-1].split("::")[-1].split("->")[-1].strip()
    tail = tail.rstrip("!(")
    match = _CALLEE_TAIL_RE.search(tail)
    if not match:
        return ""
    name = match.group(1)
    if not name or name.lower() in _STOPWORDS:
        return ""
    return name


def _name_node(node: Any) -> Any:
    try:
        direct = node.child_by_field_name("name")
    except Exception:
        direct = None
    if direct is not None:
        return direct
    # Go type_spec / var_spec and a few wrappers put the name one level down.
    for child in node.children:
        try:
            nested = child.child_by_field_name("name")
        except Exception:
            nested = None
        if nested is not None:
            return nested
    return None


def _signature(lines: list[str], start_line: int) -> str:
    if start_line < 1 or start_line > len(lines):
        return ""
    text = lines[start_line - 1].strip()
    return text[:_MAX_SIGNATURE_CHARS]


def _slice_chunk(lines: list[str], start_line: int, end_line: int) -> str:
    if start_line < 1:
        return ""
    end = min(end_line, start_line + _MAX_CHUNK_LINES - 1, len(lines))
    body = "\n".join(lines[start_line - 1 : end]).strip()
    if len(body) > _MAX_CHUNK_CHARS:
        body = body[:_MAX_CHUNK_CHARS].rstrip()
    return body


def _import_module(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    patterns = (
        r"""(?:from|import)\s+['"]([^'"]+)['"]""",
        r"""from\s+(\.*[A-Za-z_][\w.]*)\s+import\b""",
        r"""^\s*import\s+([A-Za-z_][\w.]*)""",
        r"""^\s*use\s+([A-Za-z_][\w:]*)""",
        r"""['"]([^'"]+)['"]""",
    )
    for pattern in patterns:
        match = re.search(pattern, s, re.MULTILINE)
        if match:
            return match.group(1).strip()
    return ""


def _parse_with_regex(lang: str, text: str) -> ParsedFile:
    parsed = ParsedFile(language=lang, backend="regex")
    symbols: list[ParsedSymbol] = []
    seen: set[tuple[str, int]] = set()
    lines = text.splitlines()
    for match in _SYMBOL_RE.finditer(text):
        name = next((g for g in match.groups() if g), None)
        if not name:
            continue
        line = text.count("\n", 0, match.start()) + 1
        if (name, line) in seen:
            continue
        seen.add((name, line))
        kind = _regex_kind(match.group(0))
        symbols.append(
            ParsedSymbol(
                name=name,
                kind=kind,
                start_line=line,
                end_line=line,
                signature=_signature(lines, line),
            )
        )
    parsed.symbols = symbols

    counts: dict[str, int] = {}
    for match in _IDENT_RE.finditer(text):
        token = match.group(0)
        if token.lower() in _STOPWORDS:
            continue
        if token in counts or len(counts) < _MAX_IDENTS_PER_FILE:
            counts[token] = counts.get(token, 0) + 1
    parsed.idents = counts

    imports: list[tuple[int, str, str]] = []
    for match in _IMPORT_LINE_RE.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        raw = lines[line - 1].strip() if 0 < line <= len(lines) else match.group(0)
        module = _import_module(raw)
        if module:
            imports.append((line, module, raw[:300]))
    parsed.imports = imports
    return parsed


def _regex_kind(decl: str) -> str:
    low = decl.strip().lower()
    if "class" in low:
        return "class"
    if "interface" in low:
        return "interface"
    if "enum" in low:
        return "enum"
    if "struct" in low:
        return "struct"
    if "trait" in low:
        return "trait"
    if low.startswith(("const", "let", "var")):
        return "variable"
    return "function"
