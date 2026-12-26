#!/usr/bin/env python3
"""CodeCraft Skeleton Extractor: zero-dependency multi-language outline with exact line anchors."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

SKIP_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    "target",
    ".next",
    ".cache",
    ".codecraft",
    "vendor",
    "third_party",
}

EXT_LANG = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".swift": "swift",
    ".cs": "csharp",
}


@dataclass
class Symbol:
    kind: str
    name: str
    signature: str
    line: int
    end_line: int
    parent: str = ""
    doc: str = ""


@dataclass
class FileSkeleton:
    path: str
    language: str
    total_lines: int
    total_chars: int
    imports: list[str] = field(default_factory=list)
    symbols: list[Symbol] = field(default_factory=list)


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def _first_doc_line(doc: str | None) -> str:
    if not doc:
        return ""
    for line in doc.splitlines():
        s = line.strip()
        if s:
            return s[:90]
    return ""


def _unparse_safe(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:
        return "..."


def _format_py_args(args: ast.arguments) -> str:
    parts: list[str] = []
    all_pos = list(args.posonlyargs) + list(args.args)
    defaults = [None] * (len(all_pos) - len(args.defaults)) + list(args.defaults)
    for i, (a, d) in enumerate(zip(all_pos, defaults)):
        s = a.arg
        if a.annotation is not None:
            s += f": {_unparse_safe(a.annotation)}"
        if d is not None:
            s += f"={_unparse_safe(d)}"
        parts.append(s)
        if args.posonlyargs and i == len(args.posonlyargs) - 1:
            parts.append("/")
    if args.vararg:
        s = f"*{args.vararg.arg}"
        if args.vararg.annotation:
            s += f": {_unparse_safe(args.vararg.annotation)}"
        parts.append(s)
    elif args.kwonlyargs:
        parts.append("*")
    for a, d in zip(args.kwonlyargs, args.kw_defaults):
        s = a.arg
        if a.annotation is not None:
            s += f": {_unparse_safe(a.annotation)}"
        if d is not None:
            s += f"={_unparse_safe(d)}"
        parts.append(s)
    if args.kwarg:
        s = f"**{args.kwarg.arg}"
        if args.kwarg.annotation:
            s += f": {_unparse_safe(args.kwarg.annotation)}"
        parts.append(s)
    return ", ".join(parts)


def extract_python(source: str, path: str) -> FileSkeleton:
    lines = source.splitlines()
    skel = FileSkeleton(path=path, language="python", total_lines=len(lines), total_chars=len(source))
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _extract_regex_fallback(source, path, "python")

    def visit_body(body: list[ast.stmt], parent: str = "") -> None:
        for node in body:
            if isinstance(node, ast.Import) and not parent:
                names = ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in node.names)
                skel.imports.append(f"L{node.lineno}: import {names}")
            elif isinstance(node, ast.ImportFrom) and not parent:
                mod = "." * (node.level or 0) + (node.module or "")
                names = ", ".join(a.name for a in node.names[:6])
                if len(node.names) > 6:
                    names += ", ..."
                skel.imports.append(f"L{node.lineno}: from {mod} import {names}")
            elif isinstance(node, ast.ClassDef):
                bases = ", ".join(_unparse_safe(b) for b in node.bases)
                decs = [f"@{_unparse_safe(d)}" for d in node.decorator_list]
                prefix = (" ".join(decs) + " ") if decs else ""
                sig = f"{prefix}class {node.name}({bases})" if bases else f"{prefix}class {node.name}"
                skel.symbols.append(
                    Symbol(
                        kind="class",
                        name=node.name,
                        signature=sig,
                        line=node.lineno,
                        end_line=getattr(node, "end_lineno", node.lineno) or node.lineno,
                        parent=parent,
                        doc=_first_doc_line(ast.get_docstring(node)),
                    )
                )
                visit_body(node.body, parent=f"{parent}.{node.name}" if parent else node.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                kw = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                arg_s = _format_py_args(node.args)
                ret = f" -> {_unparse_safe(node.returns)}" if node.returns else ""
                decs = [f"@{_unparse_safe(d)}" for d in node.decorator_list]
                prefix = (" ".join(decs) + " ") if decs else ""
                sig = f"{prefix}{kw} {node.name}({arg_s}){ret}"
                skel.symbols.append(
                    Symbol(
                        kind="method" if parent else "function",
                        name=node.name,
                        signature=sig,
                        line=node.lineno,
                        end_line=getattr(node, "end_lineno", node.lineno) or node.lineno,
                        parent=parent,
                        doc=_first_doc_line(ast.get_docstring(node)),
                    )
                )
            elif isinstance(node, ast.Assign) and not parent:
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id.isupper() and len(t.id) >= 2:
                        skel.symbols.append(
                            Symbol(
                                kind="const",
                                name=t.id,
                                signature=f"{t.id} = ...",
                                line=node.lineno,
                                end_line=getattr(node, "end_lineno", node.lineno) or node.lineno,
                            )
                        )

    visit_body(tree.body)
    return skel


_COMMENT_STR_RE = re.compile(
    r"//[^\n]*|/\*[\s\S]*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`"
)
_NON_NEWLINE_RE = re.compile(r"[^\n]")


def _strip_comments_preserve_lines(source: str) -> list[str]:
    """Strip /* */, // comments and string contents in C-speed regex while preserving line numbers."""
    cleaned = _COMMENT_STR_RE.sub(
        lambda m: _NON_NEWLINE_RE.sub(" ", m.group(0)) if "\n" in m.group(0) else " ",
        source,
    )
    return cleaned.splitlines()


def _build_brace_end_map(clean_lines: list[str]) -> dict[int, int]:
    """Single O(N) pass mapping each line index containing an opening '{' to its matching closing 1-based line.

    When a line has inline braces (e.g. `function f(opt = {}) {`), prefer the closing line of the
    brace that spans further down rather than the same-line `{}` default parameter.
    """
    stack: list[int] = []
    end_map: dict[int, int] = {}
    for idx, line in enumerate(clean_lines):
        if "{" not in line and "}" not in line:
            continue
        for ch in line:
            if ch == "{":
                stack.append(idx)
            elif ch == "}":
                if stack:
                    open_idx = stack.pop()
                    close_line = idx + 1
                    if close_line > end_map.get(open_idx, 0):
                        end_map[open_idx] = close_line
    return end_map


def _find_brace_end(clean_lines: list[str], start_idx: int, end_map: dict[int, int] | None = None) -> int:
    if end_map is not None:
        if start_idx in end_map:
            return end_map[start_idx]
        if start_idx + 1 < len(clean_lines) and (start_idx + 1) in end_map:
            return end_map[start_idx + 1]
        return start_idx + 1
    depth = 0
    seen_open = False
    for idx in range(start_idx, len(clean_lines)):
        line = clean_lines[idx]
        for ch in line:
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}":
                depth -= 1
                if seen_open and depth <= 0:
                    return idx + 1
        if not seen_open and ";" in line and idx > start_idx:
            return idx + 1
    return start_idx + 1


def extract_brace_language(source: str, path: str, lang: str) -> FileSkeleton:
    raw_lines = source.splitlines()
    clean_lines = _strip_comments_preserve_lines(source)
    skel = FileSkeleton(path=path, language=lang, total_lines=len(raw_lines), total_chars=len(source))

    if lang in ("javascript", "typescript"):
        imp_re = re.compile(r"^\s*(import\s+.+|export\s+.+\s+from\s+.+)")
        pats = [
            ("class", re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)")),
            ("interface", re.compile(r"^\s*(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)")),
            ("type", re.compile(r"^\s*(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*[=<]")),
            ("enum", re.compile(r"^\s*(?:export\s+)?(?:const\s+)?enum\s+([A-Za-z_$][\w$]*)")),
            ("function", re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*(?:<[^>\n]{1,60}>)?\s*\(")),
            ("function", re.compile(r"^\s*export\s+default\s+(?:async\s+)?(?:function\s*\*?\s*\(|(?:<[^>\n]{1,60}>\s*)?(?:\([^)\n]*\)|[A-Za-z_$][\w$]*)\s*(?::\s*[^=\n]{1,80})?=>)")),
            ("function", re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::\s*[^=\n]{1,80})?=\s*(?:async\s+)?(?:<[^>\n]{1,80}>\s*)?(?:\([^)\n]*\)|[A-Za-z_$][\w$]*)\s*(?::\s*[^=\n]{1,80})?=>")),
            ("route", re.compile(r"^\s*(?:router|app)\.(get|post|put|patch|delete|use)\s*\(")),
            ("test", re.compile(r"^\s*(?:describe|test|it)\s*\(")),
        ]
        method_re = re.compile(r"^\s+(?:(?:public|private|protected|static|readonly|async)\s+)*([A-Za-z_$][\w$]*)\s*(?:<[^>\n]{1,60}>)?\s*\([^;\n]*\)\s*(?::\s*[^={\n]{1,80})?\{")
        method_skip = {"if", "for", "while", "switch", "catch", "return", "new"}
    elif lang in ("c", "cpp"):
        imp_re = re.compile(r"^\s*#\s*include\s+[<\"][^>\"]+[>\"]")
        pats = [
            ("macro", re.compile(r"^\s*#\s*define\s+([A-Za-z_]\w*)")),
            ("class", re.compile(r"^\s*(?:template\s*<[^>]+>\s*)?class\s+([A-Za-z_]\w*)")),
            ("struct", re.compile(r"^\s*(?:typedef\s+)?struct\s+([A-Za-z_]\w*)")),
            ("enum", re.compile(r"^\s*(?:typedef\s+)?enum\s+(?:class\s+)?([A-Za-z_]\w*)")),
            (
                "function",
                re.compile(
                    r"^(?:(?:static|inline|extern|const|unsigned|signed|struct|enum|virtual)\s+)*"
                    r"[A-Za-z_][\w:<>]*(?:\s*\*+|\s+\*?)([A-Za-z_][\w:]*)\s*\([^;\n]*\)\s*(?:const\s*)?\{?\s*$"
                ),
            ),
        ]
        method_re = None
        method_skip = {"if", "for", "while", "switch", "return", "sizeof", "else"}
    elif lang == "rust":
        imp_re = re.compile(r"^\s*(?:pub\s+)?(?:use|mod)\s+[^;{]+;")
        pats = [
            ("struct", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+([A-Za-z_]\w*)")),
            ("enum", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?enum\s+([A-Za-z_]\w*)")),
            ("trait", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?trait\s+([A-Za-z_]\w*)")),
            ("impl", re.compile(r"^\s*impl(?:<[^>]+>)?\s+([A-Za-z_][\w:<>\s]+?)\s*\{")),
            ("function", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?(?:const\s+)?fn\s+([A-Za-z_]\w*)")),
            ("type", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?type\s+([A-Za-z_]\w*)")),
        ]
        method_re = None
        method_skip = set()
    elif lang == "go":
        imp_re = re.compile(r'^\s*import\s+(?:"[^"]+"|\()')
        pats = [
            ("struct", re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+struct\b")),
            ("interface", re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+interface\b")),
            ("type", re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+")),
            ("method", re.compile(r"^\s*func\s*\([^)]+\)\s*([A-Za-z_]\w*)\s*(?:\[[^\]\n]{1,60}\])?\s*\(")),
            ("function", re.compile(r"^\s*func\s+([A-Za-z_]\w*)\s*(?:\[[^\]\n]{1,60}\])?\s*\(")),
        ]
        method_re = None
        method_skip = set()
    elif lang == "java":
        imp_re = re.compile(r"^\s*(?:package|import)\s+[^;]+;")
        pats = [
            ("class", re.compile(r"^\s*(?:(?:public|private|protected|abstract|final|static|sealed)\s+)*(?:class|record)\s+([A-Za-z_]\w*)")),
            ("interface", re.compile(r"^\s*(?:(?:public|private|protected|sealed)\s+)*interface\s+([A-Za-z_]\w*)")),
            ("enum", re.compile(r"^\s*(?:(?:public|private|protected)\s+)*enum\s+([A-Za-z_]\w*)")),
        ]
        method_re = re.compile(
            r"^\s+(?:(?:public|private|protected|static|final|abstract|synchronized|native|default)\s+)*"
            r"(?:<[^>\n]{1,60}>\s+)?[A-Za-z_][\w.<>\[\],\s?]{0,60}?\s+([A-Za-z_]\w*)\s*\([^;\n]*\)\s*(?:throws\s+[^\{\n]+)?\{"
        )
        method_skip = {"if", "for", "while", "switch", "catch", "synchronized", "return", "new"}
    elif lang == "kotlin":
        imp_re = re.compile(r"^\s*(?:package|import)\s+\S+")
        pats = [
            ("class", re.compile(r"^\s*(?:(?:public|private|protected|internal|open|abstract|final|sealed|data|value|enum|inner)\s+)*(?:class|object)\s+([A-Za-z_]\w*)")),
            ("interface", re.compile(r"^\s*(?:(?:public|private|protected|internal|sealed|fun)\s+)*interface\s+([A-Za-z_]\w*)")),
            ("function", re.compile(r"^\s*(?:(?:public|private|protected|internal|override|open|final|suspend|inline|operator|infix|tailrec)\s+)*fun\s+(?:<[^>\n]{1,60}>\s+)?(?:[A-Za-z_][\w.<>?]*\.)?([A-Za-z_]\w*)\s*\(")),
            ("type", re.compile(r"^\s*(?:(?:public|private|internal)\s+)*typealias\s+([A-Za-z_]\w*)")),
        ]
        method_re = None
        method_skip = {"if", "for", "while", "when", "catch"}
    elif lang == "swift":
        imp_re = re.compile(r"^\s*import\s+\S+")
        pats = [
            ("class", re.compile(r"^\s*(?:(?:public|private|fileprivate|internal|open|final)\s+)*(?:class|actor)\s+([A-Za-z_]\w*)")),
            ("struct", re.compile(r"^\s*(?:(?:public|private|fileprivate|internal)\s+)*struct\s+([A-Za-z_]\w*)")),
            ("enum", re.compile(r"^\s*(?:(?:public|private|fileprivate|internal|indirect)\s+)*enum\s+([A-Za-z_]\w*)")),
            ("interface", re.compile(r"^\s*(?:(?:public|private|fileprivate|internal)\s+)*protocol\s+([A-Za-z_]\w*)")),
            ("impl", re.compile(r"^\s*(?:(?:public|private|fileprivate|internal)\s+)*extension\s+([A-Za-z_][\w.]*)")),
            ("function", re.compile(r"^\s*(?:(?:public|private|fileprivate|internal|open|static|class|override|mutating|nonmutating)\s+)*func\s+([A-Za-z_]\w*)")),
        ]
        method_re = None
        method_skip = set()
    elif lang == "csharp":
        imp_re = re.compile(r"^\s*(?:using|namespace)\s+[^;{\n]+")
        pats = [
            ("class", re.compile(r"^\s*(?:(?:public|private|protected|internal|abstract|sealed|static|partial|readonly|ref)\s+)*(?:class|record)\s+([A-Za-z_]\w*)")),
            ("struct", re.compile(r"^\s*(?:(?:public|private|protected|internal|readonly|ref|partial)\s+)*struct\s+([A-Za-z_]\w*)")),
            ("interface", re.compile(r"^\s*(?:(?:public|private|protected|internal|partial)\s+)*interface\s+([A-Za-z_]\w*)")),
            ("enum", re.compile(r"^\s*(?:(?:public|private|protected|internal)\s+)*enum\s+([A-Za-z_]\w*)")),
        ]
        method_re = re.compile(
            r"^\s+(?:(?:public|private|protected|internal|static|virtual|override|abstract|async|sealed|extern|unsafe|new)\s+)+"
            r"[A-Za-z_][\w.<>\[\],\s?]{0,60}?\s+([A-Za-z_]\w*)\s*(?:<[^>\n]{1,40}>)?\s*\([^;\n]*\)\s*(?:\{|=>)"
        )
        method_skip = {"if", "for", "foreach", "while", "switch", "catch", "using", "lock", "return", "new"}
    else:
        return skel

    brace_depth = 0
    class_stack: list[tuple[str, int]] = []
    end_map = _build_brace_end_map(clean_lines)

    for idx, clean in enumerate(clean_lines):
        raw = raw_lines[idx]
        lineno = idx + 1
        stripped = clean.strip()

        while class_stack and brace_depth < class_stack[-1][1]:
            class_stack.pop()

        if imp_re.match(raw):
            skel.imports.append(f"L{lineno}: {raw.strip()[:100]}")
        elif stripped:
            matched = False
            for kind, pat in pats:
                m = pat.match(clean if lang not in ("c", "cpp") or kind != "macro" else raw)
                if not m:
                    continue
                name = m.group(1).strip() if m.lastindex else ("default" if kind == "function" else kind)
                if kind in ("route", "test"):
                    # Pull concise label from raw line (first quoted string)
                    qm = re.search(r"""['"`]([^'"`\n]{1,80})['"`]""", raw)
                    label = qm.group(1) if qm else name
                    name = f"{name}:{label}" if kind == "route" else label
                if name in method_skip:
                    continue
                if lang in ("c", "cpp") and kind == "function":
                    # Must have '{' on this line or next non-empty line to be a definition (not prototype/call)
                    look = clean
                    if "{" not in look and idx + 1 < len(clean_lines) and "{" in clean_lines[idx + 1]:
                        look = clean + " " + clean_lines[idx + 1]
                    if "{" not in look:
                        continue
                end_line = _find_brace_end(clean_lines, idx, end_map) if ("{" in clean or (idx + 1 < len(clean_lines) and clean_lines[idx + 1].lstrip().startswith("{"))) else lineno
                sig = raw.strip().rstrip("{").strip()
                if len(sig) > 120:
                    sig = sig[:117] + "..."
                parent = class_stack[-1][0] if class_stack and kind in ("function", "method") else ""
                actual_kind = "method" if parent and kind == "function" else kind
                skel.symbols.append(Symbol(kind=actual_kind, name=name, signature=sig, line=lineno, end_line=end_line, parent=parent))
                if kind in ("class", "impl"):
                    class_stack.append((name, brace_depth + 1))
                matched = True
                break

            if not matched and method_re and class_stack:
                mm = method_re.match(clean)
                if mm and mm.group(1) not in method_skip:
                    name = mm.group(1)
                    end_line = _find_brace_end(clean_lines, idx, end_map)
                    sig = raw.strip().rstrip("{").strip()[:120]
                    skel.symbols.append(
                        Symbol(kind="method", name=name, signature=sig, line=lineno, end_line=end_line, parent=class_stack[-1][0])
                    )

        brace_depth += clean.count("{") - clean.count("}")

    return skel


def _extract_regex_fallback(source: str, path: str, lang: str) -> FileSkeleton:
    raw_lines = source.splitlines()
    skel = FileSkeleton(path=path, language=lang, total_lines=len(raw_lines), total_chars=len(source))
    pat = re.compile(r"^\s*(?:async\s+)?(def|class)\s+([A-Za-z_]\w*)")
    for idx, line in enumerate(raw_lines):
        m = pat.match(line)
        if m:
            skel.symbols.append(
                Symbol(kind="class" if m.group(1) == "class" else "function", name=m.group(2), signature=line.strip(), line=idx + 1, end_line=idx + 1)
            )
    return skel


MAX_SOURCE_BYTES = 1_000_000  # Skip giant generated/minified bundles >1MB


def extract_file(path: Path) -> FileSkeleton | None:
    lang = EXT_LANG.get(path.suffix.lower())
    if not lang:
        return None
    if path.name.endswith((".min.js", ".bundle.js")):
        return None
    try:
        st = path.stat()
        if st.st_size > MAX_SOURCE_BYTES:
            return None
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if lang == "python":
        return extract_python(source, str(path))
    return extract_brace_language(source, str(path), lang)


def format_compact(skel: FileSkeleton, include_imports: bool = True, max_imports: int = 8) -> str:
    out = [f"# {skel.path} ({skel.language}, {skel.total_lines} lines)"]
    if include_imports and skel.imports:
        shown = skel.imports[:max_imports]
        out.append("  imports: " + " | ".join(shown) + (f" (+{len(skel.imports) - max_imports} more)" if len(skel.imports) > max_imports else ""))
    for s in skel.symbols:
        indent = "    " if s.parent else "  "
        rng = f"L{s.line}-L{s.end_line}" if s.end_line > s.line else f"L{s.line}"
        doc = f"  # {s.doc}" if s.doc else ""
        out.append(f"{indent}[{rng}] {s.signature}{doc}")
    return "\n".join(out)


def collect_paths(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    if (target / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                cwd=target,
                capture_output=True,
                text=True,
                timeout=5.0,
            )
            if proc.returncode == 0:
                out: list[Path] = []
                for rel in sorted(proc.stdout.splitlines()):
                    parts = Path(rel).parts
                    if any(part in SKIP_DIRS or part.startswith(".") for part in parts[:-1]):
                        continue
                    p = target / rel
                    if p.suffix.lower() in EXT_LANG and not p.name.endswith((".min.js", ".bundle.js")) and p.is_file():
                        out.append(p)
                return out
        except Exception:
            pass
    files: list[Path] = []
    for root, dirs, filenames in os.walk(target):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            p = Path(root) / fn
            if p.suffix.lower() in EXT_LANG and not p.name.endswith((".min.js", ".bundle.js")):
                files.append(p)
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft multi-language code skeleton extractor")
    parser.add_argument("target", help="File or directory to outline")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    parser.add_argument("--no-imports", action="store_true", help="Omit import lines")
    parser.add_argument("--max-files", type=int, default=200, help="Cap files when outlining a directory")
    args = parser.parse_args(argv)

    target = Path(args.target)
    if not target.exists():
        print(f"Error: path not found: {target}", file=sys.stderr)
        return 1

    skels: list[FileSkeleton] = []
    for p in collect_paths(target)[: args.max_files]:
        sk = extract_file(p)
        if sk:
            skels.append(sk)

    if args.as_json:
        payload = [asdict(s) for s in skels]
        print(json.dumps(payload, indent=2))
    else:
        print("\n\n".join(format_compact(s, include_imports=not args.no_imports) for s in skels))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
