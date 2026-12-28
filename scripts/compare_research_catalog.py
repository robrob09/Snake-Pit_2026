"""Compare independently selected lexical samples with frozen Terra signals."""

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from critical_research_data import RUN, file_hash, write_json


def compare(catalog, index, out):
    definitions = json.loads(catalog.read_text(encoding="utf-8"))
    if catalog == RUN / "catalog-counts.json":
        frozen = json.loads((RUN / "discovery-freeze.json").read_text(encoding="utf-8"))
        if file_hash(catalog) != frozen[catalog.name]:
            raise ValueError("The independent catalog has changed")
    results = {}
    with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        if metadata["detector_sha256"] != file_hash(RUN / "baseline/critical_info.py"):
            raise ValueError("The index does not belong to the saved Terra detector")
        if metadata["dataset_sha256"] != definitions["metadata"]["dataset_sha256"]:
            raise ValueError("The catalog and index describe different datasets")
        for pattern in definitions["patterns"]:
            counts, examples = Counter(), []
            for sample in pattern["samples"]:
                gid, idx = sample["game_id"], sample["idx"]
                signals = db.execute(
                    "SELECT kind,level,detected_index,targets_json,result_cues_json FROM signals "
                    "WHERE game_id=? AND source_index=? ORDER BY id", (gid, idx)
                ).fetchall()
                counts["samples"] += 1
                if any(signal[1] == "high" for signal in signals):
                    counts["high"] += 1
                elif signals:
                    counts["review_only"] += 1
                else:
                    counts["no_candidate"] += 1
                examples.append({"game_id": gid, "idx": idx, "signals": signals})
            results[pattern["id"]] = {"counts": dict(counts), "examples": examples}
    write_json(out, results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=RUN / "catalog-counts.json")
    parser.add_argument("--index", type=Path, default=RUN / "baseline/signals.sqlite3")
    parser.add_argument("--out", type=Path, default=RUN / "catalog-terra-comparison-reproduced.json")
    args = parser.parse_args()
    compare(args.catalog.resolve(), args.index, args.out)
