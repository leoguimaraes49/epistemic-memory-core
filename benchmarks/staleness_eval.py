#!/usr/bin/env python3
"""What happens to an agent's conclusions when one of its sources changes?

    python benchmarks/staleness_eval.py            # table
    python benchmarks/staleness_eval.py --json

Each trial builds a small random graph: sources, conclusions drawn from them, and
conclusions drawn from other conclusions, down to four levels. One source is then
edited, and we ask which conclusions each strategy would still hand to the agent.

  upsert         replace the source text and touch nothing else
  version check  also drop conclusions whose *direct* reference changed
  engine         this project, through its public SDK, on a real workspace

Half of the edits change a fact the conclusions rely on. The other half are
cosmetic (a typo), and no conclusion should be dropped. The engine does not read
meaning, so it is expected to do badly there; that column is the price of the rest.

Standard library only, fixed seed, no language model.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from apps.agent_memory_sdk import EpistemicMemoryClient  # noqa: E402

DEPTH = 4
STRATEGIES = ("upsert", "version check", "engine")


def build_graph(rng: random.Random) -> dict:
    """Two sources and two conclusions per level; each conclusion cites one or two nodes of the level above."""
    levels = [["s0", "s1"]]
    parents: dict[str, list[str]] = {}
    for depth in range(1, DEPTH + 1):
        level = [f"c{depth}{i}" for i in range(2)]
        for node in level:
            parents[node] = rng.sample(levels[-1], rng.choice((1, 2)))
        levels.append(level)
    return {"parents": parents, "edited": rng.choice(levels[0])}


def dependents(parents: dict[str, list[str]], source: str) -> set[str]:
    found: set[str] = set()
    for node, cited in parents.items():        # inserted level by level, so one pass is enough
        if source in cited or found & set(cited):
            found.add(node)
    return found


def dropped_by_engine(graph: dict, material: bool, workspace: str) -> tuple[set[str], list[float], float]:
    memory = EpistemicMemoryClient.from_workspace(workspace, enable_embeddings=False)
    ids, writes = {}, []

    def timed(call):
        start = time.perf_counter()
        out = call()
        writes.append((time.perf_counter() - start) * 1000)
        return out
    for source in ("s0", "s1"):
        ids[source] = timed(lambda: memory.remember_source(f"Source {source}", f"Report {source}. The limit is 10 units."))["id"]
    for node, cited in graph["parents"].items():
        ids[node] = timed(lambda: memory.synthesize(
            f"Conclusion {node}", content=f"Conclusion {node}: the plan stays under the limit.", scope="eval",
            limitations=["Synthetic record."], basis_refs=[{"record_id": ids[c], "revision": 1} for c in cited]))["id"]
    new_text = "The limit is 7 units." if material else "The limit is 10 units"
    memory.rectify_source(ids[graph["edited"]], 1, f"Report {graph['edited']}. {new_text}", reason="new version")
    start = time.perf_counter()
    served = {hit["id"] for hit in memory.recall_context("conclusion plan limit report", limit=30)["results"]}
    recall_ms = (time.perf_counter() - start) * 1000
    return {node for node in graph["parents"] if ids[node] not in served}, writes, recall_ms


def evaluate(trials: int, seed: int) -> dict:
    rng = random.Random(seed)
    leaked = {s: [0] * (DEPTH + 1) for s in STRATEGIES}
    outdated_by_depth = [0] * (DEPTH + 1)
    needless = dict.fromkeys(STRATEGIES, 0)
    still_valid, unrelated, unrelated_dropped = 0, 0, 0
    writes, recalls = [], []
    scratch = ROOT / "testes_temporarios"
    scratch.mkdir(exist_ok=True)
    for trial in range(trials):
        graph, material = build_graph(rng), trial % 2 == 0
        reached = dependents(graph["parents"], graph["edited"])
        with tempfile.TemporaryDirectory(dir=scratch, prefix="staleness-", ignore_cleanup_errors=True) as folder:
            engine, w, r = dropped_by_engine(graph, material, folder)
        writes += w
        recalls.append(r)
        dropped = {"upsert": set(), "engine": engine,
                   "version check": {n for n, cited in graph["parents"].items() if graph["edited"] in cited}}
        unrelated += len(graph["parents"]) - len(reached)
        unrelated_dropped += len(engine - reached)
        if material:
            for node in reached:
                depth = int(node[1])
                outdated_by_depth[depth] += 1
                for s in STRATEGIES:
                    leaked[s][depth] += node not in dropped[s]
        else:
            still_valid += len(reached)
            for s in STRATEGIES:
                needless[s] += len(dropped[s] & reached)
    return {
        "trials": trials, "seed": seed, "outdated_by_depth": outdated_by_depth[1:],
        "leaked_by_depth": {s: leaked[s][1:] for s in STRATEGIES},
        "cosmetic_edits": {"dependent_conclusions": still_valid, "dropped": needless},
        "unrelated": {"conclusions": unrelated, "dropped_by_engine": unrelated_dropped},
        "engine_ms": {"write_p50": round(statistics.median(writes), 1), "recall_p50": round(statistics.median(recalls), 1)},
    }


def render(r: dict) -> str:
    total = sum(r["outdated_by_depth"])
    lines = ["| Outdated conclusions still served | " + " | ".join(STRATEGIES) + " |", "| :--- | ---: | ---: | ---: |"]
    for depth in range(DEPTH):
        name = "Drawn directly from the source" if depth == 0 else f"{depth + 1} steps away"
        lines.append(f"| {name} | " + " | ".join(
            f"{r['leaked_by_depth'][s][depth]} of {r['outdated_by_depth'][depth]}" for s in STRATEGIES) + " |")
    lines.append("| **All** | " + " | ".join(f"**{sum(r['leaked_by_depth'][s])} of {total}**" for s in STRATEGIES) + " |")
    c = r["cosmetic_edits"]
    lines.append("| Valid conclusions dropped after a typo fix | " + " | ".join(
        f"{c['dropped'][s]} of {c['dependent_conclusions']}" for s in STRATEGIES) + " |")
    lines += ["", f"{r['trials']} random graphs, seed {r['seed']}. Unrelated conclusions dropped by the engine: "
              f"{r['unrelated']['dropped_by_engine']} of {r['unrelated']['conclusions']}. "
              f"Median time in the engine: {r['engine_ms']['write_p50']} ms per write, {r['engine_ms']['recall_p50']} ms per search."]
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Compare three ways of handling a changed source")
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    result = evaluate(args.trials, args.seed)
    print(json.dumps(result, indent=2) if args.json else render(result))
