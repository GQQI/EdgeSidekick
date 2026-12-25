"""Static checks for a plugin package, run before it is installed.

The entry module is parsed with :mod:`ast` and never executed here: a broken or
hostile package cannot run while the installer is validating it. Runtime
failures still surface through ``runner.py``.

The checks mirror what the runner needs in order to make every declared tool
callable: one top-level synchronous function per ``tools[]`` entry, with the
``(params, ctx)`` signature. That is the difference between "installed" and
"actually usable", and it is why an invalid package is rejected instead of
landing in a half-working state.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .manifest import Manifest, ManifestError, load_manifest

SURFACE_LABELS = {
    "app": "主界面(activity)",
    "overlay": "悬浮(overlay)",
    "settings": "设置页(settings)",
    "tools": "对话工具",
}


@dataclass
class ValidationReport:
    path: Path
    manifest: Optional[Manifest] = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    functions: set[str] = field(default_factory=set)

    @property
    def ok(self) -> bool:
        return self.manifest is not None and not self.errors

    def surfaces(self) -> list[str]:
        return self.manifest.surfaces() if self.manifest else []

    def public(self) -> dict[str, Any]:
        manifest = self.manifest
        return {
            "ok": self.ok,
            "path": str(self.path),
            "id": manifest.id if manifest else "",
            "name": manifest.name if manifest else "",
            "version": manifest.version if manifest else "",
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "surfaces": self.surfaces(),
            "capabilities": manifest.capabilities() if manifest else {},
            "implemented": sorted(self.functions),
        }

    def text(self) -> str:
        if self.manifest is None:
            return "插件包无效：" + ("；".join(self.errors) or "无法读取 manifest.json")
        m = self.manifest
        surfaces = "、".join(SURFACE_LABELS[s] for s in m.surfaces()) or "无界面、无工具"
        lines = [f"OK 插件「{m.name}」(id={m.id}) v{m.version}", f"形态：{surfaces}"]
        if m.tools:
            lines.append("工具：" + "、".join(m.tool_name(t.name) for t in m.tools))
        if self.warnings:
            lines.append("提示：")
            lines.extend(f"- {w}" for w in self.warnings)
        if self.errors:
            lines = ["ERROR 插件包校验失败"]
            lines.extend(f"- {e}" for e in self.errors)
            if self.warnings:
                lines.extend(f"- 提示：{w}" for w in self.warnings)
        return "\n".join(lines)


def _signature_problem(node: ast.FunctionDef | ast.AsyncFunctionDef, *, pairwise: bool) -> str:
    """Return a human-readable signature problem, or ``""`` when usable.

    The runner always calls ``fn(params, ctx)`` for tools and ``fn(ctx)`` for
    ``validate_credentials``. Functions may add optional positional parameters,
    but they must not require more than the runner passes or require
    keyword-only arguments.
    """
    args = node.args
    wanted = 2 if pairwise else 1
    expected = "(params, ctx)" if pairwise else "(ctx)"
    positional = len(args.posonlyargs) + len(args.args)
    required_positional = positional - len(args.defaults)
    if args.vararg is None:
        if positional < wanted:
            return f"{node.name} must accept {expected}"
        if required_positional > wanted:
            return f"{node.name} requires more positional arguments than {expected}"
    missing_keywords = [
        arg.arg
        for arg, default in zip(args.kwonlyargs, args.kw_defaults)
        if default is None
    ]
    if missing_keywords:
        return (
            f"{node.name} requires keyword-only argument(s) "
            f"{', '.join(missing_keywords)}; the runner passes parameters positionally"
        )
    return ""


def _load_entry_functions(path: Path) -> tuple[set[str], dict[str, ast.AST], list[str]]:
    """Parse the entry module and return top-level callable candidates.

    Returns ``(names, nodes, errors)``. ``nodes`` holds only function
    definitions (so signatures can be checked); ``names`` also includes names
    imported or assigned at module level, because the runner resolves tools
    with ``getattr(module, tool_name)`` and those are attributes too.
    """
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return set(), {}, [f"无法读取入口文件 {path.name}：{exc}"]
    try:
        tree = ast.parse(source, filename=path.name)
    except SyntaxError as exc:
        where = f"第 {exc.lineno} 行" if exc.lineno else "未知行"
        return set(), {}, [f"{path.name} 语法错误（{where}）：{exc.msg}"]

    names: set[str] = set()
    nodes: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
            nodes[node.name] = node
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
    return names, nodes, []


def validate_package(package_dir: Path) -> ValidationReport:
    """Validate one package directory without importing or running its code."""
    root = Path(package_dir)
    try:
        manifest = load_manifest(root)
    except ManifestError as exc:
        return ValidationReport(path=root, errors=[str(exc)])

    report = ValidationReport(path=root, manifest=manifest)
    if not manifest.tools:
        if manifest.ui:
            report.warnings.append(
                "插件只有界面，没有声明 tools；页面可以 sidekick.chat，但助手无法调用它的动作。"
            )
        return report

    entry = (root / manifest.entry).resolve()
    if root.resolve() not in entry.parents or not entry.is_file():
        report.errors.append(f"入口文件不存在：{manifest.entry}")
        return report

    names, nodes, errors = _load_entry_functions(entry)
    report.functions = names
    report.errors.extend(errors)
    if errors:
        return report

    for spec in manifest.tools:
        if spec.name not in names:
            report.errors.append(f"tools 声明了 {spec.name!r}，但 {manifest.entry} 里没有同名函数")
            continue
        node = nodes.get(spec.name)
        if node is None:
            # Imported / assigned at module level: callable at runtime, but its
            # signature cannot be verified without executing the package.
            report.warnings.append(f"{spec.name} 由导入或赋值提供，未静态校验签名。")
            continue
        if isinstance(node, ast.AsyncFunctionDef):
            report.errors.append(
                f"{spec.name} 是 async 函数；runner 只调用同步函数，请改成 def {spec.name}(params, ctx)"
            )
            continue
        problem = _signature_problem(node, pairwise=True)  # type: ignore[arg-type]
        if problem:
            report.errors.append(problem)

    validate = nodes.get("validate_credentials")
    if validate is not None:
        if isinstance(validate, ast.AsyncFunctionDef):
            report.errors.append("validate_credentials 必须是同步函数")
        else:
            problem = _signature_problem(validate, pairwise=False)  # type: ignore[arg-type]
            if problem:
                report.errors.append(problem)

    if manifest.icon and not (root / manifest.icon).is_file():
        report.warnings.append(f"manifest 指向的图标 {manifest.icon} 不存在")
    if manifest.ui and "activity" not in manifest.ui.slots and "overlay" not in manifest.ui.slots:
        report.warnings.append(
            "没有 activity 或 overlay：插件不会出现在左侧「插件」列表的可打开项里，只能从「设置 → 插件」打开。"
        )
    return report
