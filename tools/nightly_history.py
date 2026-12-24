#!/usr/bin/env python3
"""Archives the nightly crash-matrix runs and summarises them.

GitHub deletes workflow artifacts after 90 days. This downloads every nightly
result not archived yet (needs the `gh` CLI), then recomputes the totals from
the raw per-iteration records:

  python tools/nightly_history.py            # download new runs, summarise
  python tools/nightly_history.py --offline  # summarise the archive only

Raw files stay in the archive directory (git-ignored, ~77 KB a night). The
compact per-night history goes to results/nightly_history.json, which
bench/report.py reads.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULT = "crash_matrix_nightly.json"


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def fetch(archive: Path) -> None:
    """Records run metadata in archive/runs.json and downloads missing results."""
    index = archive / "runs.json"
    runs = json.loads(index.read_text()) if index.exists() else {}
    listed = json.loads(gh("run", "list", "--workflow", "nightly.yml", "--status", "completed",
                           "--limit", "1000", "--json", "databaseId,createdAt,headSha,conclusion"))
    for r in listed:
        runs[str(r["databaseId"])] = {"date": r["createdAt"][:10], "commit": r["headSha"][:7],
                                      "conclusion": r["conclusion"]}
    index.write_text(json.dumps(runs, indent=1, sort_keys=True))
    for run_id in sorted(runs):
        if any((archive / run_id).rglob(RESULT)):
            continue
        print(f"downloading run {run_id}")
        try:
            gh("run", "download", run_id, "--dir", str(archive / run_id))
        except subprocess.CalledProcessError as e:
            print(f"  no artifact: {e.stderr.strip()}", file=sys.stderr)


def summarise(archive: Path) -> dict:
    runs = json.loads((archive / "runs.json").read_text())
    nights, modes, missing = [], Counter(), []
    for run_id, meta in runs.items():
        path = next(iter((archive / run_id).rglob(RESULT)), None)
        if path is None:
            # A run without a result is reported, never silently skipped.
            missing.append({"run": run_id, **meta})
            continue
        data = json.loads(path.read_text())
        its = data["iterations"]
        modes.update(i["mode"] for i in its)
        nights.append({
            "date": meta["date"], "run": run_id, "commit": meta["commit"],
            "iterations": len(its),
            "failures": sum(not i["ok"] for i in its),
            "lost": sum(i.get("lost") or 0 for i in its),
            "corrupt": sum(i.get("corrupt") or 0 for i in its),
            "acknowledged_writes": sum(i.get("acks_this_run") or 0 for i in its),
            "recovery_p50_ms": data["summary"]["recovery_open_ms"]["p50"],
            "recovery_max_ms": data["summary"]["recovery_open_ms"]["max"],
        })
    nights.sort(key=lambda n: (n["date"], n["run"]))
    total = {k: sum(n[k] for n in nights)
             for k in ("iterations", "failures", "lost", "corrupt", "acknowledged_writes")}
    return {"nights": len(nights), "first": nights[0]["date"], "last": nights[-1]["date"],
            "commits": sorted({n["commit"] for n in nights}), **total,
            "iterations_by_mode": dict(sorted(modes.items())),
            "runs_without_result": missing, "runs": nights}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--archive", default="private/nightly-raw")
    p.add_argument("--out", default="results/nightly_history.json")
    p.add_argument("--offline", action="store_true", help="do not contact GitHub")
    args = p.parse_args()
    archive = ROOT / args.archive
    archive.mkdir(parents=True, exist_ok=True)
    if not args.offline:
        fetch(archive)
    history = summarise(archive)
    # One line per night keeps diffs readable.
    runs = history.pop("runs")
    text = json.dumps(history, indent=1)[:-2] + ',\n "runs": [\n  ' + \
        ",\n  ".join(json.dumps(r) for r in runs) + "\n ]\n}\n"
    json.loads(text)
    (ROOT / args.out).write_text(text, encoding="utf-8")
    print(json.dumps({k: v for k, v in history.items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
