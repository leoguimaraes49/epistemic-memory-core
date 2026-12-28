#!/usr/bin/env python3
"""A source changes, and the conclusions that depended on it leave the agent's memory.

    python examples/quickstart.py

Standard library only: no API key, no model download, nothing to install.
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from apps.agent_memory_sdk import EpistemicMemoryClient  # noqa: E402


def titles(memory, query):
    return [hit["record"]["title"] for hit in memory.recall_context(query)["results"]]


def run(workspace):
    memory = EpistemicMemoryClient.from_workspace(workspace, enable_embeddings=False)

    # 1. The agent reads a quote and draws two conclusions, one on top of the other.
    quote = memory.remember_source("Vendor quote", "GPU cluster, first year: 225,000 USD.")
    fits = memory.synthesize(
        "Cluster fits the budget",
        content="The cluster costs 225,000 USD, under the 240,000 USD cap.",
        scope="2027 budget", limitations=["Considers the first year only."],
        basis_refs=[{"record_id": quote["id"], "revision": 1}],
    )
    memory.synthesize(
        "Approve the vendor",
        content="Approve the cluster vendor, since the cost is within budget.",
        scope="2027 budget", limitations=["Price is the only criterion."],
        basis_refs=[{"record_id": fits["id"], "revision": 1}],
    )
    before = titles(memory, "cluster vendor budget cost")

    # 2. The vendor raises the price. Nobody tells the agent to forget anything.
    memory.rectify_source(quote["id"], 1, "GPU cluster, first year: 261,000 USD.", reason="Vendor sent a new price")

    # 3. Both conclusions are gone from recall. The new quote is still there.
    after = titles(memory, "cluster vendor budget cost")
    impact = memory.blast_radius(quote["id"])
    return {"before": before, "after": after, "impact": impact}


if __name__ == "__main__":
    scratch = ROOT / "testes_temporarios"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch, prefix="quickstart-", ignore_cleanup_errors=True) as folder:
        result = run(folder)
    print("Recalled before the price change:")
    for title in result["before"]:
        print("  ", title)
    print("Recalled after:")
    for title in result["after"]:
        print("  ", title)
