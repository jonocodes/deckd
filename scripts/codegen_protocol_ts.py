"""Generate client/src/protocol.generated.ts from daemon/deckd/protocol.py
and daemon/deckd/routes.py.

Reads the AST rather than importing the module: the daemon's deps aren't safe
to pull into a plain ``python`` invocation.
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PROTOCOL_PY = REPO_ROOT / "daemon" / "deckd" / "protocol.py"
PACKAGE_INIT_PY = PROTOCOL_PY.parent / "__init__.py"
ROUTES_PY = PROTOCOL_PY.parent / "routes.py"
DEFAULT_OUT = REPO_ROOT / "client" / "src" / "protocol.generated.ts"


HEADER = """\
/* AUTO-GENERATED from daemon/deckd/protocol.py and daemon/deckd/routes.py
 * by scripts/codegen_protocol_ts.py — do not edit by hand.
 *
 * To change the wire protocol or a route, edit the Python and
 * regenerate via `just gen-protocol` (or this script directly).
 * The drift guard fails CI when the two diverge.
 */

"""


def _read_source() -> str:
    return PROTOCOL_PY.read_text()


def _module(tree: ast.Module) -> list[ast.stmt]:
    return [
        stmt
        for stmt in tree.body
        if not (
            isinstance(stmt, ast.ImportFrom)
            and getattr(stmt, "module", "") == "__future__"
        )
    ]


def _docstring(stmt: ast.stmt) -> str | None:
    if not isinstance(stmt, (ast.ClassDef, ast.Module)):
        return None
    if not stmt.body:
        return None
    first = stmt.body[0]
    if not isinstance(first, ast.Expr):
        return None
    if not isinstance(first.value, ast.Constant) or not isinstance(first.value.value, str):
        return None
    return first.value.value


def _emit_jsdoc(text: str, indent: str) -> str:
    lines = text.splitlines() or [""]
    out = [f"{indent}/**"]
    for line in lines:
        if not line:
            out.append(f"{indent} *")
        else:
            out.append(f"{indent} * {line}")
    out.append(f"{indent} */")
    return "\n".join(out)


def _annotation_to_ts(node: ast.AST | None) -> str:
    """Unsupported shapes fall back to ``unknown`` so the drift guard trips
    and a human decides how to widen the emitter."""
    if node is None:
        return "unknown"
    if isinstance(node, ast.Name):
        # ``dict`` is an opaque blob on the wire. ``Icon`` is relayed
        # opaquely too (ADR-0006); client/src/protocol.ts redeclares its
        # real shape where it matters.
        mapping = {
            "str": "string",
            "int": "number",
            "float": "number",
            "bool": "boolean",
            "dict": "Record<string, unknown>",
            "Icon": "Record<string, unknown>",
        }
        return mapping.get(node.id, node.id)
    if isinstance(node, ast.Constant):
        return json.dumps(node.value)
    if isinstance(node, ast.Subscript):
        slc = node.slice
        base = ast.unparse(node.value) if hasattr(ast, "unparse") else _name_fallback(node.value)
        if base == "list":
            return f"{_annotation_to_ts(slc)}[]"
        if base == "dict":
            if isinstance(slc, ast.Tuple) and len(slc.elts) == 2:
                return f"{{ [key: {_annotation_to_ts(slc.elts[0])}]: {_annotation_to_ts(slc.elts[1])} }}"
            return "Record<string, unknown>"
        if base == "Literal":
            if isinstance(slc, ast.Tuple):
                return " | ".join(_annotation_to_ts(elt) for elt in slc.elts)
            return _annotation_to_ts(slc)
        if base == "Optional":
            return f"{_annotation_to_ts(slc)} | null"
        if base == "Union":
            if isinstance(slc, ast.Tuple):
                return " | ".join(_annotation_to_ts(elt) for elt in slc.elts)
            return _annotation_to_ts(slc)
        if base == "tuple":
            return "unknown[]"
        return f"unknown /* unparsed: {base} */"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return " | ".join(_annotation_to_ts(elt) for elt in [node.left, node.right])
    if isinstance(node, ast.Tuple):
        return " | ".join(_annotation_to_ts(elt) for elt in node.elts)
    return "unknown"


def _name_fallback(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_name_fallback(node.value)}.{node.attr}"
    return "unknown"





def _field_constraints(field: ast.AnnAssign) -> str:
    if field.value is None or not isinstance(field.value, ast.Call):
        return ""
    hints: list[str] = []
    for kw in field.value.keywords:
        if kw.arg in {"ge", "le", "gt", "lt", "min_length", "max_length"}:
            val = ast.literal_eval(kw.value) if hasattr(ast, "literal_eval") else _literal(kw.value)
            if val is not None:
                hints.append(f"{kw.arg}={val}")
    return ", ".join(hints)


def _literal(node: ast.AST):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
        return -node.operand.value
    return None


def _emit_class(cls: ast.ClassDef) -> str:
    out: list[str] = []
    doc = _docstring(cls)
    if doc:
        out.append(_emit_jsdoc(doc, ""))
    out.append(f"export type {cls.name} = {{")
    fields = [s for s in cls.body if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)]
    for stmt in fields:
        field_name = stmt.target.id
        ts_type = _annotation_to_ts(stmt.annotation)
        # ``= Field(...)`` only counts as a default when it passes ``default=``.
        has_default = stmt.value is not None
        if isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id == "Field":
            has_default = any(
                kw.arg == "default" and kw.value is not None
                for kw in stmt.value.keywords
            )
        # Defaulted fields may be omitted on the wire, so emit ``?`` even
        # when nullable: the daemon treats absent and ``None`` alike.
        optional = has_default
        constraints = _field_constraints(stmt)
        doc_parts = [
            part
            for part in (
                _leading_comment(stmt),
                f"constraint: {constraints}" if constraints else None,
            )
            if part
        ]
        jsdoc = _emit_jsdoc("\n\n".join(doc_parts), "  ") if doc_parts else ""
        marker = "?" if optional else ""
        out.append(jsdoc)
        out.append(f"  {field_name}{marker}: {ts_type};")
    out.append("};")
    return "\n".join(out)


def _leading_comment(stmt: ast.stmt) -> str | None:
    """The ``#`` comment block directly above a field or constant (``ast``
    drops comments, so this re-reads the source)."""
    lines = _source_lines
    if lines is None:
        return None
    start = getattr(stmt, "lineno", None)
    if start is None:
        return None
    collected: list[str] = []
    i = start - 2  # 0-indexed line just above the annotation
    while i >= 0:
        stripped = lines[i].strip()
        if not stripped.startswith("#"):
            break
        text = stripped[1:]
        if text.startswith(":"):
            text = text[1:]
        collected.append(text.strip())
        i -= 1
    collected.reverse()
    return "\n".join(collected) if collected else None


# Set by ``generate()``.
_source_lines: list[str] | None = None


def _const_value(stmt: ast.stmt) -> tuple[str, str | int] | None:
    """``NAME = <str or int literal>`` as ``(name, value)``."""
    if isinstance(stmt, ast.Assign):
        if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
            return None
        target = stmt.targets[0]
    elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
        target = stmt.target
    else:
        return None
    value = stmt.value
    if not isinstance(value, ast.Constant) or isinstance(value.value, bool):
        return None
    if not isinstance(value.value, (str, int)):
        return None
    return target.id, value.value


def _emit_const(stmt: ast.stmt) -> str | None:
    const = _const_value(stmt)
    if const is None:
        return None
    name, value = const
    line = f"export const {name} = {json.dumps(value)};"
    comment = _leading_comment(stmt)
    return f"{_emit_jsdoc(comment, '')}\n{line}" if comment else line


def _emit_package_reexports(stmt: ast.ImportFrom) -> list[str]:
    """``from . import NAME as NAME`` pulls a constant that lives in the
    dependency-free package root (so ``deckctl`` can share it without
    importing pydantic) into the wire contract."""
    if stmt.level != 1 or stmt.module is not None:
        return []
    package_consts = dict(
        const
        for const in map(_const_value, ast.parse(PACKAGE_INIT_PY.read_text()).body)
        if const is not None
    )
    return [
        f"export const {alias.asname or alias.name} = {json.dumps(package_consts[alias.name])};"
        for alias in stmt.names
        if alias.name in package_consts
    ]


def _emit_union_alias(stmt: ast.AnnAssign | ast.Assign) -> str | None:
    """``Annotated[Union[...], Field(discriminator="type")]`` becomes a plain
    TS union; the ``type`` field on each member is the discriminant."""
    if isinstance(stmt, ast.Assign):
        if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
            return None
        target = stmt.targets[0]
        ann = stmt.value
    else:
        if not isinstance(stmt.target, ast.Name):
            return None
        target = stmt.target
        ann = stmt.annotation
    if not isinstance(ann, ast.Subscript):
        return None
    inner = _unwrap_annotated(ann)
    if not isinstance(inner, ast.Subscript):
        return None
    base_name = ast.unparse(inner.value) if hasattr(ast, "unparse") else _name_fallback(inner.value)
    if base_name != "Union":
        return None
    if not isinstance(inner.slice, ast.Tuple):
        return None
    members = " | ".join(ast.unparse(elt) for elt in inner.slice.elts)
    return f"export type {target.id} = {members};"


def _unwrap_annotated(node: ast.Subscript) -> ast.AST:
    if not isinstance(node.slice, ast.Tuple):
        return node
    return node.slice.elts[0]


def _emit_routes() -> str:
    """Every path constant in routes.py, as one ``ROUTES`` object so the Vite
    dev proxy can enumerate them."""
    tree = ast.parse(ROUTES_PY.read_text())
    paths = [const for const in map(_const_value, tree.body) if const is not None]
    body = "\n".join(f"  {name}: {json.dumps(path)}," for name, path in paths)
    doc = _emit_jsdoc("The daemon's URL paths. Fill ``{name}`` segments with ``routePath``.", "")
    return f"{doc}\nexport const ROUTES = {{\n{body}\n}} as const;"


def generate() -> str:
    global _source_lines
    src = _read_source()
    _source_lines = src.splitlines()
    tree = ast.parse(src)

    chunks: list[str] = [HEADER]
    for stmt in _module(tree):
        if isinstance(stmt, ast.ImportFrom):
            chunks.extend(_emit_package_reexports(stmt))
            continue
        if isinstance(stmt, ast.ClassDef):
            chunks.append(_emit_class(stmt))
            chunks.append("")
            continue
        if isinstance(stmt, (ast.AnnAssign, ast.Assign)):
            const = _emit_const(stmt)
            if const:
                chunks.append(const)
                continue
            union = _emit_union_alias(stmt)
            if union:
                chunks.append(union)
                chunks.append("")
                continue
    chunks.append(_emit_routes())
    return "\n".join(chunks).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help=(
            "Path to write the generated TS file. Default: stdout for piping; "
            "with --check, client/src/protocol.generated.ts."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if the generated output differs from --out (drift guard).",
    )
    args = parser.parse_args()

    out = generate()
    if args.check:
        if args.out is None:
            args.out = DEFAULT_OUT
        if not args.out.exists():
            print(f"check-protocol: {args.out} missing — run the codegen first.", file=sys.stderr)
            return 2
        existing = args.out.read_text()
        if existing == out:
            return 0
        import difflib
        diff = difflib.unified_diff(
            existing.splitlines(keepends=True),
            out.splitlines(keepends=True),
            fromfile=str(args.out),
            tofile="<generated>",
        )
        sys.stdout.writelines(diff)
        print(
            f"\ncheck-protocol: {args.out} drifted from daemon/deckd/protocol.py.\n"
            f"Regenerate with: python scripts/codegen_protocol_ts.py --out {args.out}",
            file=sys.stderr,
        )
        return 1
    if args.out:
        args.out.write_text(out)
    else:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())