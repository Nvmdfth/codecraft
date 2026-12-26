#!/usr/bin/env python3
"""CodeCraft Repo DNA: mines git co-change couplings and directory layer-import boundaries in <1s."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import skeleton  # noqa: E402

JS_IMP_RE = re.compile(r"""(?:import\s+[^'"]*?from|require\s*\()\s*['"](\.[^'"]+)['"]""")
PY_FROM_RE = re.compile(r"^\s*from\s+([A-Za-z_][\w.]*)\s+import\b", re.MULTILINE)
PY_IMP_RE = re.compile(r"^\s*import\s+([A-Za-z_][\w.]*)", re.MULTILINE)


def mine_cochange(
    repo: Path,
    max_commits: int = 300,
    max_files_per_commit: int = 18,
    min_support: int = 3,
    min_confidence: float = 0.5,
    skip_recent: int = 0,
) -> dict:
    """Mine historical co-change pairs P(B | A) from git log (ignoring bulk commits > max_files_per_commit)."""
    cmd = ["git", "log", f"-n{max_commits + skip_recent}", "--name-only", "--pretty=format:===COMMIT==="]
    proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=10)
    if proc.returncode != 0:
        return {"commits_analyzed": 0, "couplings": {}}

    raw_commits: list[list[str]] = []
    cur: list[str] = []
    for line in proc.stdout.splitlines():
        if line == "===COMMIT===":
            if cur:
                raw_commits.append(cur)
                cur = []
        elif line.strip():
            cur.append(line.strip())
    if cur:
        raw_commits.append(cur)

    # Optionally skip N newest commits (used for hold-out temporal validation)
    commits = raw_commits[skip_recent : skip_recent + max_commits]

    file_freq: Counter[str] = Counter()
    pair_freq: Counter[tuple[str, str]] = Counter()
    used_commits = 0

    for files in commits:
        uniq = sorted(set(files))
        if len(uniq) < 2 or len(uniq) > max_files_per_commit:
            continue
        used_commits += 1
        for f in uniq:
            file_freq[f] += 1
        for i in range(len(uniq)):
            for j in range(i + 1, len(uniq)):
                pair_freq[(uniq[i], uniq[j])] += 1

    couplings: dict[str, list[dict]] = defaultdict(list)
    for (a, b), cnt in pair_freq.items():
        if cnt < min_support:
            continue
        conf_ab = cnt / file_freq[a]
        conf_ba = cnt / file_freq[b]
        if conf_ab >= min_confidence:
            couplings[a].append({"companion": b, "confidence": round(conf_ab, 2), "co_changes": cnt, "base_changes": file_freq[a]})
        if conf_ba >= min_confidence:
            couplings[b].append({"companion": a, "confidence": round(conf_ba, 2), "co_changes": cnt, "base_changes": file_freq[b]})

    for k in couplings:
        couplings[k].sort(key=lambda x: (-x["confidence"], -x["co_changes"]))
        couplings[k] = couplings[k][:6]

    return {"commits_analyzed": used_commits, "couplings": dict(couplings)}


def _layer_of(rel_path: str) -> str:
    parts = Path(rel_path).parts
    if len(parts) <= 1:
        return "(root)"
    if parts[0] in ("src", "lib", "app", "apps", "packages") and len(parts) >= 3:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def mine_layer_boundaries(repo: Path) -> dict:
    """Infer architectural layer dependency directions and detect one-way layer invariants."""
    repo = repo.resolve()
    files = skeleton.collect_paths(repo)
    rel_set = {str(p.relative_to(repo)) for p in files}
    top_dirs = {Path(rp).parts[0] for rp in rel_set if len(Path(rp).parts) > 1}

    edge_counts: Counter[tuple[str, str]] = Counter()
    edge_examples: dict[tuple[str, str], list[str]] = defaultdict(list)

    for p in files:
        rel = str(p.relative_to(repo))
        src_layer = _layer_of(rel)
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        ext = p.suffix.lower()
        targets: list[str] = []
        if ext in (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"):
            for m in JS_IMP_RE.finditer(text):
                spec = m.group(1)
                resolved = (p.parent / spec).resolve()
                try:
                    t_rel = str(resolved.relative_to(repo))
                    targets.append(_layer_of(t_rel))
                except ValueError:
                    pass
        elif ext == ".py":
            for m in list(PY_FROM_RE.finditer(text)) + list(PY_IMP_RE.finditer(text)):
                mod = m.group(1)
                root_pkg = mod.split(".")[0]
                if root_pkg in top_dirs:
                    parts = mod.split(".")
                    t_layer = f"{parts[0]}/{parts[1]}" if parts[0] in ("src", "lib", "app", "apps", "packages") and len(parts) >= 2 else parts[0]
                    targets.append(t_layer)

        for dst_layer in set(targets):
            if dst_layer != src_layer:
                edge_counts[(src_layer, dst_layer)] += 1
                if len(edge_examples[(src_layer, dst_layer)]) < 3:
                    edge_examples[(src_layer, dst_layer)].append(rel)

    # One-way invariants: A -> B observed >= 3 times while B -> A is 0 (or <= 1 outlier!)
    one_way: list[dict] = []
    outliers: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()
    for (a, b), cnt_ab in edge_counts.items():
        pair = tuple(sorted((a, b)))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        cnt_ba = edge_counts.get((b, a), 0)
        if cnt_ab >= 3 and cnt_ba == 0:
            one_way.append({"from": a, "to": b, "edges": cnt_ab, "forbidden_reverse": f"{b} -/-> {a}"})
        elif cnt_ba >= 3 and cnt_ab == 0:
            one_way.append({"from": b, "to": a, "edges": cnt_ba, "forbidden_reverse": f"{a} -/-> {b}"})
        elif cnt_ab >= 5 and cnt_ba == 1:
            outliers.append({"rule": f"{b} -/-> {a}", "dominant_edges": cnt_ab, "outlier_files": edge_examples[(b, a)]})
        elif cnt_ba >= 5 and cnt_ab == 1:
            outliers.append({"rule": f"{a} -/-> {b}", "dominant_edges": cnt_ba, "outlier_files": edge_examples[(a, b)]})

    one_way.sort(key=lambda x: -x["edges"])
    return {
        "layer_edges": [{"from": a, "to": b, "count": c} for (a, b), c in edge_counts.most_common(20)],
        "inferred_boundaries": one_way[:15],
        "potential_violations": outliers,
    }


def analyze_repo_dna(repo: Path, target_file: str | None = None, max_commits: int = 300) -> dict:
    t0 = time.monotonic()
    repo = repo.resolve()
    co = mine_cochange(repo, max_commits=max_commits)
    layers = mine_layer_boundaries(repo)

    out = {
        "repo": str(repo),
        "commits_analyzed": co["commits_analyzed"],
        "cochange_file_count": len(co["couplings"]),
        "inferred_boundaries": layers["inferred_boundaries"],
        "potential_violations": layers["potential_violations"],
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
    }
    if target_file:
        out["target_file"] = target_file
        out["expected_companions"] = co["couplings"].get(target_file, [])
    else:
        # Top strongest couplings in repo
        top = []
        for src, comps in co["couplings"].items():
            for c in comps:
                top.append({"file": src, **c})
        top.sort(key=lambda x: (-x["co_changes"], -x["confidence"]))
        out["top_couplings"] = top[:12]
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft Repo DNA & co-change architecture miner")
    parser.add_argument("repo", nargs="?", default=".")
    parser.add_argument("--file", dest="target_file", default=None, help="Check co-change companions for a specific relative path")
    parser.add_argument("--commits", type=int, default=300)
    args = parser.parse_args(argv)
    print(json.dumps(analyze_repo_dna(Path(args.repo), target_file=args.target_file, max_commits=args.commits), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
