"""Paired comparison of the two frozen semantic evaluation reports."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import random

from critical_research_data import RUN, file_hash, write_json
from evaluate_critical_semantics import percentile, ratios, weighted_counts


METRICS = ("recall", "precision", "fp_per_game", "critical_miss_game_fraction")


def delta(terra, final):
    return {key: final[key] - terra[key] for key in METRICS
            if terra[key] is not None and final[key] is not None}


def pair_key(row):
    return row["game_id"], json.dumps(row["gold"], sort_keys=True, ensure_ascii=False)


def compare_pair(terra, final, strata=None, iterations=4000, seed=202612201934):
    for key in ("partition", "dataset_sha256", "parser_sha256", "labels_sha256", "games_reviewed"):
        if terra[key] != final[key]:
            raise ValueError(f"Evaluation reports differ on {key}")
    result = {}
    for threshold in ("all", "high", "review"):
        base, candidate = terra["thresholds"][threshold], final["thresholds"][threshold]
        base_gold = {pair_key(row): row["status"] for row in base["gold_results"]}
        candidate_gold = {pair_key(row): row["status"] for row in candidate["gold_results"]}
        if len(base_gold) != len(base["gold_results"]) or base_gold.keys() != candidate_gold.keys():
            raise ValueError("The two reports do not contain the same gold events")
        statuses = Counter(f"{base_gold[key]} -> {candidate_gold[key]}" for key in base_gold)
        base_games = {row["game_id"]: row for row in base["games"]}
        candidate_games = {row["game_id"]: row for row in candidate["games"]}
        if base_games.keys() != candidate_games.keys():
            raise ValueError("The two reports do not contain the same games")
        paired = {"gold_status_transitions": dict(sorted(statuses.items())),
                  "unweighted_delta": delta(base["ratios"], candidate["ratios"])}
        if strata is not None:
            groups = defaultdict(list)
            for gid, game in base_games.items():
                if game["stratum"] != candidate_games[gid]["stratum"]:
                    raise ValueError(f"Stratum mismatch for {gid}")
                groups[game["stratum"]].append(gid)
            rng = random.Random(seed)
            samples = defaultdict(list)
            for _ in range(iterations):
                ids = [rng.choice(members) for members in groups.values() for _ in members]
                a = ratios(weighted_counts([base_games[gid] for gid in ids], strata, True))
                b = ratios(weighted_counts([candidate_games[gid] for gid in ids], strata, True))
                for key, value in delta(a, b).items():
                    samples[key].append(value)
            paired["weighted_delta"] = delta(base["weighted_ratios"], candidate["weighted_ratios"])
            paired["paired_stratified_cluster_bootstrap_95"] = {
                key: [percentile(values, .025), percentile(values, .975)] for key, values in samples.items()
            }
        result[threshold] = paired
    return result


def run(directory, out):
    freeze = json.loads((directory / "control-labels-freeze.json").read_text(encoding="utf-8"))
    split = json.loads((directory / "split.json").read_text(encoding="utf-8"))
    if freeze["split_sha256"] != file_hash(directory / "split.json"):
        raise ValueError("Frozen split changed")
    result = {"seed": 202612201934, "iterations": 4000, "dataset_sha256": split["dataset_sha256"],
              "note": "Final minus Terra. Draw the same whole games for both engines. "
                      "The rare supplement has no population weights or confidence intervals.", "partitions": {}}
    for partition in ("control", "rare"):
        baseline_path = directory / f"{partition}-terra.json"
        final_path = directory / f"{partition}-final.json"
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        final = json.loads(final_path.read_text(encoding="utf-8"))
        if final["labels_sha256"] != freeze["partitions"][partition]["sha256"]:
            raise ValueError(f"Labels changed for {partition}")
        if final["dataset_sha256"] != split["dataset_sha256"]:
            raise ValueError(f"Dataset changed for {partition}")
        result["partitions"][partition] = {
            "terra_report_sha256": file_hash(baseline_path), "final_report_sha256": file_hash(final_path),
            "thresholds": compare_pair(baseline, final, split["core_strata_sizes"] if partition == "control" else None)
        }
    write_json(out, result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=RUN)
    parser.add_argument("--out", type=Path, default=RUN / "paired-comparison.json")
    args = parser.parse_args()
    run(args.directory, args.out)
