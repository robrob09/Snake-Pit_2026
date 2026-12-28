"""Compare a blind whole-game review with an index of the same frozen detector.

Row presence alone does not establish a correct meaning or target. Optional
semantic_groups in annotations evaluate labelled meanings and possible targets
separately. A small, single-reviewer sample is not a quality guarantee; hidden
whisper contents are never evaluated.
"""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from statistics import median

ROOT = Path(__file__).resolve().parents[1]


def evaluate(sample, db, replay_development=False, allow_corpus_extension=False):
    metadata = dict(db.execute("SELECT key,value FROM metadata"))
    for key in ("dataset_sha256", "detector_sha256", "parser_sha256"):
        allowed = key == "detector_sha256" and replay_development or key == "dataset_sha256" and allow_corpus_extension
        if sample[key] != metadata.get(key) and not allowed:
            raise ValueError(f"Sample and index disagree on {key}")
    sample_hash = sha256()
    for game in sample["games"]:
        item = db.execute("SELECT sha256,day FROM games WHERE id=?", (game["game_id"],)).fetchone()
        if item is None or item[1] != game["day"]:
            raise ValueError(f"Reviewed game {game['game_id']} is missing or changed")
        sample_hash.update(f"{game['game_id']}\t{item[0]}\t{item[1]}\n".encode())
    if sample_hash.hexdigest() != sample["sample_sha256"]:
        raise ValueError("The reviewed games no longer match their sampled hashes")
    has_semantics = any(item.get("semantic_groups") for game in sample["games"] for item in game["annotations"])
    columns = {row[1] for row in db.execute("PRAGMA table_info(signals)")}
    if has_semantics and not {"role", "targets_json", "target_basis", "result_cues_json"} <= columns:
        raise ValueError("Semantic evaluation requires signal role, targets, target-basis and result-cue columns")
    counts = Counter()
    semantic_counts, semantic_missing, semantic_target_missing = Counter(), [], []
    misses, signalled_unlisted = [], []
    delayed_seconds = defaultdict(list)
    for game in sample["games"]:
        if not game["reviewed"]:
            raise ValueError(f"Game {game['game_id']} has not been fully reviewed")
        counts["games"] += 1
        events = {event["index"]: event for event in game["events"]}
        if len(events) != len(game["events"]):
            raise ValueError("Duplicated public source index")
        annotations = {}
        for item in game["annotations"]:
            index = item["index"]
            if index in annotations or index not in events or events[index]["kind"] not in ("chat", "whisper"):
                raise ValueError(f"Invalid annotation in game {game['game_id']} at {index}")
            if item["importance"] not in ("yes", "uncertain"):
                raise ValueError("Invalid annotation importance")
            annotations[index] = item
        found = defaultdict(list)
        signal_query = "SELECT source_index,detected_index,kind,level" + (",role,targets_json,target_basis,result_cues_json" if has_semantics else "") + " FROM signals WHERE game_id=?"
        for row in db.execute(signal_query, (game["game_id"],)):
            index, detected_index, kind, level = row[:4]
            if index not in events:
                raise ValueError(f"A signal refers to a hidden or missing row: {game['game_id']}/{index}")
            if detected_index not in events or detected_index < index:
                raise ValueError(f"A signal has a hidden, missing or earlier detection row: {game['game_id']}/{index}/{detected_index}")
            source_at, detected_at = events[index].get("at"), events[detected_index].get("at")
            delay = detected_at - source_at if source_at is not None and detected_at is not None and detected_at >= source_at else None
            item = {"kind": kind, "level": level, "detected_index": detected_index, "delay_seconds": delay}
            if has_semantics:
                item.update(role=row[4], targets=json.loads(row[5] or "[]"), target_basis=row[6], result_cues=json.loads(row[7] or "[]"))
            found[index].append(item)
        for index, event in events.items():
            if event["kind"] not in ("chat", "whisper"):
                continue
            counts[event["kind"] + "_rows"] += 1
            label = annotations.get(index, {}).get("importance", "unlisted")
            counts[label] += 1
            if label == "yes":
                semantic_counts["yes_rows"] += 1
                semantic_counts["yes_rows_with_groups" if annotations[index].get("semantic_groups") else "yes_rows_without_groups"] += 1
            if found[index]:
                counts[label + "_any_candidate"] += 1
                if any(signal["detected_index"] == index for signal in found[index]):
                    counts[label + "_immediate_candidate"] += 1
                else:
                    counts[label + "_delayed_only"] += 1
                    observed = [signal["delay_seconds"] for signal in found[index] if signal["delay_seconds"] is not None]
                    if observed:
                        delayed_seconds[label].append(min(observed))
            if any(signal["level"] == "high" for signal in found[index]):
                counts[label + "_high_candidate"] += 1
            if label == "yes" and not found[index]:
                misses.append({"game_id": game["game_id"], "index": index, "text": event["text"],
                               "meaning": annotations[index]["meaning"]})
            if label == "unlisted" and found[index]:
                signalled_unlisted.append({"game_id": game["game_id"], "index": index,
                                          "text": event["text"], "signals": found[index]})
            for group in annotations.get(index, {}).get("semantic_groups", []):
                if label != "yes" or not isinstance(group, dict) or not isinstance(group.get("kinds"), list) or not group["kinds"]:
                    raise ValueError(f"Invalid semantic group in game {game['game_id']} at {index}")
                if not all(isinstance(kind, str) and kind for kind in group["kinds"]):
                    raise ValueError(f"Invalid semantic kinds in game {game['game_id']} at {index}")
                expected_role = group.get("role")
                target = group.get("target")
                if expected_role is not None and not isinstance(expected_role, str) or target is not None and not isinstance(target, str):
                    raise ValueError(f"Invalid semantic role or target in game {game['game_id']} at {index}")
                families = group.get("result_families")
                negated = group.get("result_negated")
                if (families is not None and (not isinstance(families, list) or not families or not all(isinstance(value, str) and value for value in families))
                        or negated is not None and (not isinstance(negated, bool) or families is None)):
                    raise ValueError(f"Invalid expected result in game {game['game_id']} at {index}")
                semantic_counts["groups"] += 1
                matching = [signal for signal in found[index] if signal["kind"] in group["kinds"]
                            and (expected_role is None or signal["role"] == expected_role)
                            and (families is None or any(cue.get("family") in families
                                 and (negated is None or cue.get("negated") == negated) for cue in signal["result_cues"]))]
                reference = {"game_id": game["game_id"], "index": index, "text": event["text"],
                             "meaning": group.get("meaning", ""), "expected_kinds": group["kinds"],
                             "expected_role": expected_role, "expected_result_families": families,
                             "expected_result_negated": negated, "signals": found[index]}
                if matching:
                    semantic_counts["matched_groups"] += 1
                    if any(signal["detected_index"] == index for signal in matching):
                        semantic_counts["immediate_groups"] += 1
                    else:
                        semantic_counts["delayed_only_groups"] += 1
                else:
                    semantic_missing.append(reference)
                if target is not None:
                    semantic_counts["target_groups"] += 1
                    target_matching = [signal for signal in matching
                                       if target.casefold() in {str(name).casefold() for name in signal["targets"]}]
                    if target_matching:
                        semantic_counts["target_matched_groups"] += 1
                        if any(signal["detected_index"] == index for signal in target_matching):
                            semantic_counts["target_immediate_groups"] += 1
                        else:
                            semantic_counts["target_delayed_only_groups"] += 1
                    else:
                        semantic_target_missing.append({**reference, "expected_target": target})
    return {"metadata": {key: metadata[key] for key in ("dataset_sha256", "detector_sha256", "parser_sha256")},
            "source_detector_sha256": sample["detector_sha256"], "source_dataset_sha256": sample["dataset_sha256"],
            "replay_development": replay_development, "allow_corpus_extension": allow_corpus_extension,
            "sample_sha256": sample["sample_sha256"], "counts": counts, "misses": misses,
            "signalled_unlisted": signalled_unlisted,
            "delayed_only_seconds": {label: {"count_with_timestamps": len(values), "median": median(values), "max": max(values)}
                                     for label, values in delayed_seconds.items()},
            "semantic_groups": {"counts": semantic_counts, "missing": semantic_missing, "target_missing": semantic_target_missing,
                                "note": "Only explicitly annotated groups are evaluated. A matching kind and any specified role, result family or negation are needed; a possible target counts as identified but is not confirmed or proven true. Missing group labels are not negative labels."},
            "note": "Row-presence counts accept any candidate and do not check meaning, targets or truth. Semantic group counts apply only to explicitly annotated groups. Immediate means detected on the source row; delayed-only is first detected on a later public row. Unlisted rows reflect this reviewer's criteria, not verified false alarms. Whisper labels refer to proximity only."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("--db", type=Path, default=ROOT / "AppData/critical-info/signals.sqlite3")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--replay-development", action="store_true", help="compare fixed development labels after a detector change; this is not an independent evaluation")
    parser.add_argument("--allow-corpus-extension", action="store_true", help="allow a different corpus snapshot only when every reviewed game's sampled hash still matches")
    args = parser.parse_args()
    sample = json.loads(args.review.read_text(encoding="utf-8"))
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        result = evaluate(sample, db, replay_development=args.replay_development, allow_corpus_extension=args.allow_corpus_extension)
    output = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        if args.out.exists():
            raise FileExistsError(args.out)
        args.out.write_text(output, encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
