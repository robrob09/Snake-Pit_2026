"""Summarize manually reviewed strata; this does not create labels or run an LLM."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path


def wilson(successes, total, z=1.959963984540054):
    if not total:
        return None
    proportion = successes / total
    denominator = 1 + z * z / total
    midpoint = (proportion + z * z / (2 * total)) / denominator
    half_width = z * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total * total)) / denominator
    return [round(max(0, midpoint - half_width), 4), round(min(1, midpoint + half_width), 4)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    source = json.loads(args.review.read_text(encoding="utf-8"))
    result = {"metadata": source["metadata"], "selection": source.get("selection"), "sampling": source["sampling"], "strata": {}}
    for name, stratum in source["strata"].items():
        counts = Counter()
        target = Counter()
        for row in stratum["sample"]:
            annotation = row.get("annotation", {})
            value = annotation.get("importance")
            if value not in (None, "yes", "no", "uncertain"):
                raise ValueError(f"Invalid importance in {name}, game {row['game_id']}: {value!r}")
            counts[value or "unlabelled"] += 1
            target_value = annotation.get("target_correct")
            if target_value is not None and type(target_value) is not bool:
                raise ValueError(f"Invalid target_correct in {name}, game {row['game_id']}")
            if target_value is not None and not row.get("targets"):
                raise ValueError(f"Cannot rate an absent target in {name}, game {row['game_id']}")
            if target_value is not None:
                target["correct" if target_value else "incorrect"] += 1
        decisive = counts["yes"] + counts["no"]
        target_total = target["correct"] + target["incorrect"]
        result["strata"][name] = {"population_games": stratum["population_games"], "sampled": len(stratum["sample"]),
                                  "labels": counts, "yes_among_decisive": round(counts["yes"] / decisive, 4) if decisive else None,
                                  "yes_wilson_95": wilson(counts["yes"], decisive), "target_labels": target,
                                  "target_correct_wilson_95": wilson(target["correct"], target_total)}
    output = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output, encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
