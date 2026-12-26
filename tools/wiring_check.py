#!/usr/bin/env python3
"""CodeCraft Cross-File Wiring Checker: relative imports, named exports, HTML assets, and static DOM IDs.

Design for zero false positives in both greenfield and existing repos:
- Mid-edit (`check_missing_files=False`): only flags named-export mismatches against
  targets that already exist on disk (never complains about files not created yet).
- Stop / CLI (`check_missing_files=True`): checks missing relative targets, missing
  named exports, broken HTML <script>/<link> paths, and unmatched getElementById()
  calls in static HTML projects (automatically skipped for JSX/Vue/Svelte or dynamic IDs).
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import time
from html.parser import HTMLParser
from pathlib import Path

SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__",
    "vendor", ".next", ".nuxt", "coverage", ".svelte-kit",
}
JS_EXTS = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts")
ASSET_EXTS = {
    ".css", ".scss", ".sass", ".less", ".svg", ".png", ".jpg", ".jpeg", ".webp",
    ".gif", ".ico", ".wasm", ".json", ".mp3", ".wav", ".ogg", ".glsl", ".vert", ".frag",
}
MAX_FILE_BYTES = 512 * 1024

# Single-pass string/template/comment tokenizer: never treats '/*' inside strings as comments,
# and masks template-literal interiors so embedded example imports are never parsed as code.
JS_TOKEN_RE = re.compile(
    r"'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"|`(?:\\.|[^`\\])*`|/\*.*?\*/|//[^\n]*",
    re.S,
)

JS_IMPORT_FROM_RE = re.compile(
    r"^[ \t]*(import|export)[ \t]+(?!type\b)([^;]{1,400}?)\s+from\s+['\"]([^'\"]+)['\"]",
    re.M | re.S,
)
JS_SIDE_EFFECT_IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+['\"]([^'\"]+)['\"]", re.M)
JS_REQUIRE_RE = re.compile(r"\brequire\(\s*['\"]([^'\"]+)['\"]\s*\)")

JS_EXPORT_DECL_RE = re.compile(
    r"^[ \t]*export[ \t]+(?:declare[ \t]+)?(?:async[ \t]+)?(?:function\*?|class|const|let|var|enum|type|interface)[ \t]+([A-Za-z_$][\w$]*)",
    re.M,
)
JS_EXPORT_NS_RE = re.compile(r"^[ \t]*export[ \t]+\*[ \t]+as[ \t]+([A-Za-z_$][\w$]*)[ \t]+from\b", re.M)
JS_EXPORT_VAR_STMT_RE = re.compile(r"^[ \t]*export[ \t]+(?:const|let|var)[ \t]+([^;\n]+)", re.M)
JS_EXPORT_DESTRUCT_RE = re.compile(r"^[ \t]*export[ \t]+(?:const|let|var)[ \t]*[\{\[]([^\}\]]+)[\}\]]\s*=", re.M)
JS_EXPORT_LIST_RE = re.compile(r"^[ \t]*export[ \t]+(?:type[ \t]+)?\{([^}]+)\}", re.M)
JS_EXPORTS_PROP_RE = re.compile(r"\b(?:module\.)?exports\.([A-Za-z_$][\w$]*)\s*=")
JS_WILDCARD_EXPORT_RE = re.compile(
    r"^[ \t]*export[ \t]+\*[ \t]+from\b|\bmodule\.exports\s*=|\bObject\.assign\(\s*(?:module\.)?exports\b",
    re.M,
)

DOM_GET_ID_RE = re.compile(r"\bgetElementById\(\s*['\"]([A-Za-z_][\w:-]*)['\"]\s*\)")
JS_CREATED_ID_RE = re.compile(
    r"""(?:\.id\s*=\s*['"]([^'"]+)['"]|setAttribute\(\s*['"]id['"]\s*,\s*['"]([^'"]+)['"]\s*\)|\bid\s*=\s*['"]([A-Za-z_][\w:-]*)['"])"""
)
JS_DYNAMIC_ID_RE = re.compile(
    r"""\bid\s*=\s*['"`][^'"`]*\$\{|\.id\s*=\s*(?!\s|['"])|setAttribute\(\s*['"]id['"]\s*,\s*(?!\s|['"])"""
)
BUNDLER_CONFIGS = (
    "vite.config.ts", "vite.config.js", "vite.config.mjs",
    "next.config.ts", "next.config.js", "next.config.mjs",
    "webpack.config.js", "nuxt.config.ts", "svelte.config.js",
)


class _HtmlRefParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.refs: list[tuple[str, str, int]] = []
        self.ids: set[str] = set()
        self.inline_scripts: list[str] = []
        self._in_inline_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if attr_map.get("id"):
            self.ids.add(attr_map["id"])
        line = self.getpos()[0]
        if tag == "script":
            if attr_map.get("src"):
                self.refs.append(("script", attr_map["src"], line))
            else:
                self._in_inline_script = True
        elif tag == "link" and attr_map.get("href"):
            rel = (attr_map.get("rel") or "").lower()
            if any(k in rel for k in ("stylesheet", "icon", "modulepreload", "preload", "manifest")):
                self.refs.append(("link", attr_map["href"], line))

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_inline_script = False

    def handle_data(self, data: str) -> None:
        if self._in_inline_script and data.strip():
            self.inline_scripts.append(data)


def _read_small(path: Path) -> str | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _strip_js_comments_and_templates(text: str) -> str:
    def _repl(m: re.Match[str]) -> str:
        tok = m.group(0)
        if tok.startswith(("/*", "//")):
            return "\n" * tok.count("\n")
        if tok.startswith("`"):
            return "`" + "".join("\n" if c == "\n" else " " for c in tok[1:-1]) + "`"
        return tok  # keep '...' and "..." intact

    return JS_TOKEN_RE.sub(_repl, text)


def _resolve_js_target(src_file: Path, spec: str) -> Path | None:
    if not spec.startswith("."):
        return None
    clean = spec.split("?", 1)[0].split("#", 1)[0]
    base = src_file.parent / clean
    if base.is_file():
        return base
    # TS ESM allows importing './foo.js' when './foo.ts' or './foo.tsx' exists
    if base.suffix in (".js", ".mjs", ".cjs"):
        stem = base.with_suffix("")
        for alt in (".ts", ".tsx", ".jsx", ".mts", ".cts"):
            cand = stem.with_suffix(alt)
            if cand.is_file():
                return cand
    # Always try appending extensions (handles dotted names like './u.service' -> './u.service.ts')
    for ext in (*JS_EXTS, ".json"):
        cand = Path(str(base) + ext)
        if cand.is_file():
            return cand
    if base.is_dir():
        for ext in JS_EXTS:
            cand = base / f"index{ext}"
            if cand.is_file():
                return cand
    return None


def _top_level_comma_parts(expr: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(expr):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append(expr[start:idx])
            start = idx + 1
    parts.append(expr[start:])
    return parts


def _js_exports(target: Path, cache: dict[Path, set[str] | None]) -> set[str] | None:
    key = target.resolve()
    if key in cache:
        return cache[key]
    raw = _read_small(target)
    if raw is None:
        cache[key] = None
        return None
    text = _strip_js_comments_and_templates(raw)
    if JS_WILDCARD_EXPORT_RE.search(text):
        cache[key] = None
        return None
    names: set[str] = set()
    if re.search(r"^[ \t]*export[ \t]+default\b", text, re.M):
        names.add("default")
    names.update(JS_EXPORT_DECL_RE.findall(text))
    names.update(JS_EXPORT_NS_RE.findall(text))
    # Handle multi-declarator statements like `export const a = 1, b = 2`
    for stmt in JS_EXPORT_VAR_STMT_RE.findall(text):
        for part in _top_level_comma_parts(stmt):
            m = re.match(r"^\s*([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=", part)
            if m:
                names.add(m.group(1))
    for grp in JS_EXPORT_DESTRUCT_RE.findall(text):
        for part in grp.split(","):
            tok = part.split(":")[-1].split("=")[0].strip()
            if re.fullmatch(r"[A-Za-z_$][\w$]*", tok):
                names.add(tok)
    for grp in JS_EXPORT_LIST_RE.findall(text):
        for part in grp.split(","):
            part = re.sub(r"^\s*type\s+", "", part.strip())
            if not part:
                continue
            exported = part.split(" as ")[-1].strip()
            if re.fullmatch(r"[A-Za-z_$][\w$]*", exported):
                names.add(exported)
    names.update(JS_EXPORTS_PROP_RE.findall(text))
    cache[key] = names
    return names


def _parse_named_imports(clause: str) -> list[str]:
    m = re.search(r"\{([^}]+)\}", clause)
    if not m:
        return []
    out: list[str] = []
    for part in m.group(1).split(","):
        part = part.strip()
        if not part or part.startswith("type "):
            continue
        orig = part.split(" as ")[0].strip()
        if re.fullmatch(r"[A-Za-z_$][\w$]*", orig):
            out.append(orig)
    return out


def check_js_file(
    path: Path,
    check_missing_files: bool = True,
    cache: dict[Path, set[str] | None] | None = None,
) -> list[str]:
    raw = _read_small(path)
    if not raw or ("import" not in raw and "export" not in raw and "require(" not in raw):
        return []
    text = _strip_js_comments_and_templates(raw)
    exp_cache = cache if cache is not None else {}
    issues: list[str] = []

    if "from" in text:
        for m in JS_IMPORT_FROM_RE.finditer(text):
            kind, clause, spec = m.group(1), m.group(2), m.group(3)
            if not spec.startswith("."):
                continue
            line = text[: m.start()].count("\n") + 1
            target = _resolve_js_target(path, spec)
            if target is None:
                if check_missing_files:
                    issues.append(f"{path.name}:{line}: broken relative import '{spec}' (target not found)")
                continue
            if target.suffix.lower() in ASSET_EXTS:
                continue
            if kind == "import":
                wanted = _parse_named_imports(clause)
                if wanted:
                    exports = _js_exports(target, exp_cache)
                    if exports is not None:
                        for sym in wanted:
                            if sym not in exports:
                                issues.append(f"{path.name}:{line}: '{sym}' is not exported by '{spec}'")

    if check_missing_files:
        for m in JS_SIDE_EFFECT_IMPORT_RE.finditer(text):
            spec = m.group(1)
            if spec.startswith(".") and _resolve_js_target(path, spec) is None:
                line = text[: m.start()].count("\n") + 1
                issues.append(f"{path.name}:{line}: broken side-effect import '{spec}'")
        if "require(" in text:
            for m in JS_REQUIRE_RE.finditer(text):
                spec = m.group(1)
                if spec.startswith(".") and _resolve_js_target(path, spec) is None:
                    line = text[: m.start()].count("\n") + 1
                    issues.append(f"{path.name}:{line}: broken relative require '{spec}'")
    return issues


def _collect_assign_names(target: ast.AST, out: set[str]) -> None:
    if isinstance(target, ast.Name):
        out.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            _collect_assign_names(elt, out)
    elif isinstance(target, ast.Starred):
        _collect_assign_names(target.value, out)


def _walk_module_stmts(stmts: list[ast.stmt], syms: set[str]) -> bool:
    """Collect module-level symbols including inside if/try/with/match; return False to bail out."""
    for node in stmts:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == "__getattr__":
                return False
            syms.add(node.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                syms.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name == "*":
                    return False
                syms.add(a.asname or a.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                _collect_assign_names(t, syms)
                if isinstance(t, ast.Name) and t.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                    for elt in node.value.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            syms.add(elt.value)
        elif isinstance(node, ast.AnnAssign):
            _collect_assign_names(node.target, syms)
        elif isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
            if not _walk_module_stmts(node.body, syms):
                return False
            if hasattr(node, "orelse") and not _walk_module_stmts(node.orelse, syms):
                return False
        elif isinstance(node, ast.Try):
            for block in (node.body, node.orelse, node.finalbody):
                if not _walk_module_stmts(block, syms):
                    return False
            for h in node.handlers:
                if h.name:
                    syms.add(h.name)
                if not _walk_module_stmts(h.body, syms):
                    return False
    return True


def _py_symbols(target: Path, cache: dict[Path, set[str] | None]) -> set[str] | None:
    key = target.resolve()
    if key in cache:
        return cache[key]
    raw = _read_small(target)
    if raw is None:
        cache[key] = None
        return None
    try:
        tree = ast.parse(raw)
    except SyntaxError:
        cache[key] = None
        return None
    syms: set[str] = set()
    if not _walk_module_stmts(tree.body, syms):
        cache[key] = None
        return None
    cache[key] = syms
    return syms


def check_py_file(
    path: Path,
    check_missing_files: bool = True,
    cache: dict[Path, set[str] | None] | None = None,
) -> list[str]:
    raw = _read_small(path)
    if not raw or "from ." not in raw:
        return []
    try:
        tree = ast.parse(raw)
    except SyntaxError:
        return []
    sym_cache = cache if cache is not None else {}
    issues: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        base = path.parent
        for _ in range(node.level - 1):
            base = base.parent
        if node.module:
            mod_rel = Path(*node.module.split("."))
            cand_py = base / mod_rel.with_suffix(".py")
            cand_pkg = base / mod_rel / "__init__.py"
            target = cand_py if cand_py.is_file() else (cand_pkg if cand_pkg.is_file() else None)
            if target is None:
                if check_missing_files:
                    issues.append(f"{path.name}:{node.lineno}: broken relative import '{'.' * node.level}{node.module}'")
                continue
            syms = _py_symbols(target, sym_cache)
            if syms is not None:
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    sub_ok = target.name == "__init__.py" and (
                        (target.parent / f"{alias.name}.py").is_file()
                        or (target.parent / alias.name / "__init__.py").is_file()
                    )
                    if alias.name not in syms and not sub_ok:
                        issues.append(f"{path.name}:{node.lineno}: '{alias.name}' not found in '{'.' * node.level}{node.module}'")
        else:
            pkg_init = base / "__init__.py"
            pkg_syms = _py_symbols(pkg_init, sym_cache) if pkg_init.is_file() else set()
            for alias in node.names:
                if alias.name == "*":
                    continue
                sub_ok = (base / f"{alias.name}.py").is_file() or (base / alias.name / "__init__.py").is_file()
                if not sub_ok and (pkg_syms is not None and alias.name not in pkg_syms):
                    if check_missing_files:
                        issues.append(f"{path.name}:{node.lineno}: broken relative import '{'.' * node.level}{alias.name}'")
    return issues


def parse_html(path: Path) -> tuple[list[tuple[str, str, int]], set[str], list[str]]:
    raw = _read_small(path)
    if not raw:
        return [], set(), []
    parser = _HtmlRefParser()
    try:
        parser.feed(raw)
    except Exception:
        return [], set(), []
    return parser.refs, parser.ids, parser.inline_scripts


def check_html_file(path: Path, project_root: Path | None = None) -> tuple[list[str], set[str]]:
    refs, ids, _ = parse_html(path)
    root = project_root or path.parent
    has_bundler = any((root / cfg).exists() for cfg in BUNDLER_CONFIGS)
    issues: list[str] = []
    for tag, ref, line in refs:
        if re.match(r"^(https?:|//|data:|mailto:|tel:|#|javascript:)", ref, re.I):
            continue
        if any(tok in ref for tok in ("{{", "${", "%", "<%")):
            continue
        clean = ref.split("?", 1)[0].split("#", 1)[0]
        if not clean:
            continue
        rel = clean.lstrip("/")
        cands = [path.parent / rel, root / rel, root / "public" / rel, path.parent / "public" / rel]
        if clean.startswith("/"):
            if not any(c.exists() for c in cands) and not has_bundler:
                issues.append(f"{path.name}:{line}: missing <{tag}> asset '{ref}'")
        elif not any(c.exists() for c in (path.parent / clean, root / "public" / clean, path.parent / "public" / clean)):
            issues.append(f"{path.name}:{line}: missing <{tag}> asset '{ref}'")
    return issues, ids


def _find_web_root(path: Path) -> Path | None:
    cur = path.parent if path.is_file() else path
    for _ in range(4):
        if (cur / "index.html").is_file():
            return cur
        if (cur / ".git").exists() or cur.parent == cur:
            break
        cur = cur.parent
    return None


def _check_static_dom_ids(root: Path, target_js_files: list[Path]) -> list[str]:
    html_files: list[Path] = []
    all_js: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            ext = Path(fn).suffix.lower()
            if ext in (".jsx", ".tsx", ".vue", ".svelte"):
                return []  # Framework renders DOM dynamically; skip static ID check
            p = Path(dirpath) / fn
            if ext == ".html":
                html_files.append(p)
            elif ext in (".js", ".mjs", ".ts"):
                all_js.append(p)
    if not html_files:
        return []

    known_ids: set[str] = set()
    inline_js: list[str] = []
    for hf in html_files:
        _, ids, scripts = parse_html(hf)
        known_ids.update(ids)
        inline_js.extend(scripts)

    for script_text in inline_js:
        txt = _strip_js_comments_and_templates(script_text)
        if JS_DYNAMIC_ID_RE.search(txt):
            return []
        for m in JS_CREATED_ID_RE.finditer(txt):
            known_ids.add(next(g for g in m.groups() if g))

    for jf in all_js:
        if "test" in jf.name.lower() or "tests" in jf.parts:
            continue
        raw = _read_small(jf)
        if not raw:
            continue
        txt = _strip_js_comments_and_templates(raw)
        if JS_DYNAMIC_ID_RE.search(txt):
            return []
        for m in JS_CREATED_ID_RE.finditer(txt):
            known_ids.add(next(g for g in m.groups() if g))

    issues: list[str] = []
    for jf in target_js_files:
        if not jf.is_file() or "test" in jf.name.lower() or "tests" in jf.parts:
            continue
        raw = _read_small(jf)
        if not raw or "getElementById" not in raw:
            continue
        txt = _strip_js_comments_and_templates(raw)
        for m in DOM_GET_ID_RE.finditer(txt):
            dom_id = m.group(1)
            if dom_id not in known_ids:
                line = txt[: m.start()].count("\n") + 1
                issues.append(f"{jf.name}:{line}: getElementById('{dom_id}') not found in HTML")
    return issues


def check_file_wiring(
    path: Path,
    check_missing_files: bool = True,
    project_root: Path | None = None,
    cache: dict[Path, set[str] | None] | None = None,
) -> list[str]:
    if not path.is_file():
        return []
    ext = path.suffix.lower()
    if ext in JS_EXTS:
        return check_js_file(path, check_missing_files=check_missing_files, cache=cache)
    if ext == ".py":
        return check_py_file(path, check_missing_files=check_missing_files, cache=cache)
    if ext == ".html" and check_missing_files:
        iss, _ = check_html_file(path, project_root=project_root)
        return iss
    return []


def check_files_wiring(paths: list[Path]) -> list[str]:
    """Full cross-file check on a specific set of edited files (used by Stop gate)."""
    cache: dict[Path, set[str] | None] = {}
    issues: list[str] = []
    by_web_root: dict[Path, list[Path]] = {}
    seen: set[Path] = set()
    for p in paths:
        rp = p.resolve()
        if rp in seen or not rp.is_file():
            continue
        seen.add(rp)
        wroot = _find_web_root(rp)
        issues.extend(check_file_wiring(rp, check_missing_files=True, project_root=wroot, cache=cache))
        if wroot and rp.suffix.lower() in (".js", ".mjs", ".ts"):
            by_web_root.setdefault(wroot, []).append(rp)
        elif wroot and rp.suffix.lower() == ".html":
            for sub in ("src", "."):
                sd = wroot / sub
                if sd.is_dir():
                    for jf in sd.glob("*.js"):
                        by_web_root.setdefault(wroot, []).append(jf)
    for wroot, jfiles in by_web_root.items():
        dedup = list(dict.fromkeys(f.resolve() for f in jfiles))
        issues.extend(_check_static_dom_ids(wroot, dedup))
    return list(dict.fromkeys(issues))


def check_project_wiring(root: Path) -> dict:
    t0 = time.monotonic()
    root = root.resolve()
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix.lower() in (*JS_EXTS, ".py", ".html"):
                files.append(p)

    cache: dict[Path, set[str] | None] = {}
    issues: list[str] = []
    js_files: list[Path] = []
    for p in files:
        issues.extend(check_file_wiring(p, check_missing_files=True, project_root=root, cache=cache))
        if p.suffix.lower() in (".js", ".mjs", ".ts"):
            js_files.append(p)
    if (root / "index.html").is_file():
        issues.extend(_check_static_dom_ids(root, js_files))
    issues = list(dict.fromkeys(issues))
    return {
        "ok": not issues,
        "root": str(root),
        "files": len(files),
        "issues": issues,
        "ms": round((time.monotonic() - t0) * 1000, 2),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="codecraft wiring", description="Cross-file import, export, HTML asset, and DOM ID check")
    parser.add_argument("target", nargs="?", default=".", help="Directory or file to check")
    args = parser.parse_args(argv)
    p = Path(args.target).resolve()
    if p.is_file():
        t0 = time.monotonic()
        issues = check_files_wiring([p])
        res = {"ok": not issues, "target": str(p), "issues": issues, "ms": round((time.monotonic() - t0) * 1000, 2)}
    else:
        res = check_project_wiring(p)
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
