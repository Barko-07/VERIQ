"""Summarise bench/results/mrz.jsonl."""

import json
import sys
from collections import Counter, defaultdict

rows = [json.loads(line) for line in open(sys.argv[1] if len(sys.argv) > 1 else "bench/results/mrz.jsonl")]


def pct(n, d):
    return f"{100 * n / d:5.1f}%" if d else "  n/a"


def table(key):
    groups = defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)
    print(f"{'group':<14}{'n':>5}{'found':>8}{'valid':>8}{'exact':>8}{'silent':>8}{'sec':>7}")
    for g in sorted(groups):
        rs = groups[g]
        n = len(rs)
        print(f"{g:<14}{n:>5}{pct(sum(r['found'] for r in rs), n):>8}{pct(sum(r['valid'] for r in rs), n):>8}"
              f"{pct(sum(r['exact'] for r in rs), n):>8}{sum(r.get('silent_error', False) for r in rs):>8}"
              f"{sum(r['seconds'] for r in rs) / n:>7.1f}")


print(f"documents: {len(rows)}, issuing codes: {len({r['code'] for r in rows})}\n")
print("By format and photo quality:")
table(lambda r: f"{r['fmt']}/{r['level']}")
print("\nOverall:")
table(lambda r: "all")

fields = Counter()
for r in rows:
    for k, ok in r.get("fields_ok", {}).items():
        fields[k] += not ok
print("\nWrong field counts (among documents where an MRZ was found):", dict(fields))
codes_failed = sorted({r["code"] for r in rows if r["fmt"] in ("TD3", "TD1") and r["level"] == "phone" and not r["valid"]})
print(f"\nIssuing codes with a failed phone-quality TD3/TD1 read ({len(codes_failed)}):", " ".join(codes_failed))
silent = [r for r in rows if r.get("silent_error")]
for r in silent[:10]:
    print("SILENT", r["code"], r["fmt"], r["level"], r["got"], "!=", r["want"])
