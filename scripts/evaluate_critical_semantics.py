"""Replay whole games and compare meaning, targets and usable alert times."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
import gzip
import importlib.util
import json
from pathlib import Path
import random
from statistics import median
import sys
from time import perf_counter_ns
import unicodedata
import zipfile

from critical_research_data import ARCHIVE, PARSER, ROOT, RUN, file_hash, html_name, is_public, write_json
from critical_review_protocol import review_db, split
from core.log_parser import LogPageParser

DECISIONS = {"vote", "day_hit", "close", "phase", "auto_night", "end"}
CHECK_KINDS = {"check_claim", "possible_check", "weak_check", "retrospective_check_candidate"}
UNKNOWN = "?"


def canonical(name):
    return unicodedata.normalize("NFKC", name).casefold().replace("ё", "е")


@dataclass(frozen=True)
class Gold:
    first: int
    category: str
    subjects: tuple
    value: str
    polarity: str
    origin: str
    evidence: tuple
    note: str


def indices(text):
    return tuple(int(item) for item in text.split(",") if item.strip())


def read_labels(path):
    games = {}
    current = None
    for line_number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("@"):
            gid, rows = map(int, line[1:].split())
            if gid in games:
                raise ValueError(f"{path}:{line_number}: duplicate game")
            current = games[gid] = {"rows": rows, "gold": [], "uncertain": set(), "repeats": {}}
        elif current is None:
            raise ValueError(f"{path}:{line_number}: missing game header")
        elif line.startswith("?"):
            current["uncertain"].update(indices(line[1:]))
        elif line.startswith("="):
            for item in line[1:].split(","):
                repeat, first = map(int, item.split(":"))
                current["repeats"][repeat] = first
        else:
            parts = [part.strip() for part in line.split("|", 7)]
            if len(parts) != 8:
                raise ValueError(f"{path}:{line_number}: expected 8 fields")
            first, category, subjects, value, polarity, origin, evidence, note = parts
            current["gold"].append(Gold(int(first), category, tuple(subjects.split("&")), value, polarity,
                                        origin, indices(evidence), note))
    return games


def factory(engine):
    if engine == "baseline":
        path = RUN / "baseline/critical_info.py"
        module_spec = importlib.util.spec_from_file_location("critical_info_terra_snapshot", path)
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[module_spec.name] = module
        module_spec.loader.exec_module(module)
        return module.CriticalInfoDetector, {"detector": file_hash(path)}
    from core.critical_decisions import CriticalDecisionDetector
    return CriticalDecisionDetector, {"detector": file_hash(ROOT / "source/core/critical_info.py"),
                                      "decision_policy": file_hash(ROOT / "source/core/critical_decisions.py")}


def replay(log, build, timed=False):
    detector = build(())
    signals, times = [], []
    roster_seen = False
    for event in log.events:
        if not is_public(event):
            continue
        if event.kind == "start" and not roster_seen:
            # The parser obtained this roster from the public start row.
            detector = build(log.players)
            roster_seen = True
        start = perf_counter_ns() if timed else 0
        emitted = tuple(detector.feed(event))
        if timed:
            times.append(perf_counter_ns()-start)
        for signal in emitted:
            if signal.detected_index != event.index or signal.event_index > event.index:
                raise ValueError("Noncausal emission")
        signals.extend(emitted)
    if not roster_seen:
        raise ValueError("Completed game lacks a public roster")
    return signals, times


def semantics(signal, events):
    """Map original and new signal fields to the predeclared semantic classes."""
    kind, role, actor = signal.kind, signal.role, signal.actor
    targets = tuple(canonical(name) for name in signal.targets)
    own = (canonical(actor),)
    # Origin is a public claim source, never a final-game role.
    reported_origin = getattr(signal, "origin", "")
    linked = events.get(signal.linked_index)
    explicit_origin = canonical(reported_origin) if reported_origin else ""
    origin = explicit_origin or canonical(actor)
    value = role or UNKNOWN
    polarity = "+"
    cues = tuple((cue.family, "-" if cue.negated else "+") for cue in signal.result_cues
                 if cue.family != "ambiguous")
    clue_values = {item[0] for item in cues}
    if kind in {"role_claim", "role_denial", "possible_role", "possible_role_denial"}:
        polarity = "-" if kind.endswith("denial") else "+"
        if role == "freeze":
            category = "freeze"
            targets = targets or own
        else:
            category = "role" if kind in {"role_claim", "role_denial"} or not targets or targets == own else "role_report"
            if category == "role":
                targets = own
    elif kind in {"role_report", "role_dispute", "ambiguous_dispute"}:
        category = "role_report" if kind == "role_report" else "dispute"
        polarity = "+" if kind == "role_report" else "-"
        if not explicit_origin and linked is not None and linked.actor and canonical(linked.actor) != canonical(actor):
            origin = canonical(linked.actor) if kind == "role_report" else origin
    elif kind in {"role_retraction", "ambiguous_retraction"}:
        category, polarity = "role_retract", "-"
        targets = targets or own
    elif kind in {"role_history", "role_history_denial"}:
        category, polarity = "role_history", "-" if kind.endswith("denial") else "+"
        targets = targets or own
    elif kind in {"role_disclosure_denial", "ambiguous_disclosure"}:
        category, polarity = "disclosure_denial", "-" if kind.endswith("denial") else UNKNOWN
    elif kind in CHECK_KINDS or kind in {"check_report", "structured_check"}:
        category = "check_report" if kind == "check_report" else "check"
        value = next(iter(clue_values)) if len(clue_values) == 1 else UNKNOWN
        polarity = cues[0][1] if len(set(cues)) == 1 else "+"
        if category == "check_report" and not explicit_origin:
            origin = canonical(linked.actor) if linked and linked.actor else UNKNOWN
    elif kind == "check_mention":
        category = "check_report"
        value = next(iter(clue_values)) if len(clue_values) == 1 else UNKNOWN
        polarity = cues[0][1] if len(set(cues)) == 1 else "+"
        origin = explicit_origin or (canonical(linked.actor) if linked and linked.actor else UNKNOWN)
    elif kind in {"check_action_denial", "check_dispute", "check_denial", "check_retraction", "check_retract"}:
        category = "check_retract" if kind in {"check_retraction", "check_retract"} else "check_denial"
        polarity, value = "-", UNKNOWN
        if kind in {"check_dispute", "check_denial", "check_retract"} and not explicit_origin:
            origin = UNKNOWN
    elif kind in {"freeze_report", "freeze_dispute", "freeze_ended", "freeze_history", "freeze_history_denial"}:
        category = "freeze_history" if "history" in kind else "freeze"
        value = "freeze"
        polarity = "-" if kind in {"freeze_dispute", "freeze_ended", "freeze_history_denial"} else "+"
        if not targets and (kind == "freeze_ended" or "self" in signal.reason.casefold()):
            targets = own
    elif kind in {"healing_report", "healing_denial"}:
        category, value = "heal", "heal"
        polarity = "-" if kind == "healing_denial" else "+"
    elif kind == "protection_request":
        category, value = "protection", UNKNOWN
    elif kind == "transition_whisper":
        category, value = "whisper", UNKNOWN
    else:
        category = kind
    return {"category": category, "subjects": targets, "value": value, "polarity": polarity,
            "origin": origin, "speaker": canonical(actor), "cues": cues,
            "source": signal.event_index, "detected": signal.detected_index, "level": signal.level,
            "kind": signal.kind, "linked": signal.linked_index, "reason": signal.reason,
            "target_basis": signal.target_basis, "text": signal.text}


def matches(gold, prediction, events):
    source = events[gold.first]
    subjects = tuple(canonical(source.actor if name == "@" else name)
                     for name in gold.subjects if name != UNKNOWN)
    origin = canonical(source.actor if gold.origin == "@" else gold.origin)
    category_equal = prediction["category"] == gold.category
    if gold.category == "role_report" and gold.polarity == "-":
        category_equal |= prediction["category"] == "dispute"
    if gold.category == "check_retract":
        category_equal |= prediction["category"] == "check_denial"
    # A generic check mention is enough only for an explicitly annotated
    # report without a known result, provided source and target agree.
    value_equal = gold.value == UNKNOWN or prediction["value"] == gold.value
    if gold.value == UNKNOWN and gold.category in {"check", "check_report"}:
        value_equal = prediction["value"] == UNKNOWN
    if gold.category in {"check", "check_report"} and gold.value != UNKNOWN:
        value_equal = (gold.value, gold.polarity) in prediction["cues"]
        if len(set(prediction["cues"])) > 1:
            value_equal = False
    return {
        "category": bool(category_equal),
        "speaker": prediction["speaker"] == canonical(source.actor),
        "subject": set(prediction["subjects"]) == set(subjects),
        "value": value_equal,
        "polarity": gold.polarity == UNKNOWN or prediction["polarity"] == gold.polarity,
        "origin": origin == UNKNOWN or prediction["origin"] == origin,
    }


def deadline(gold, public):
    first = next(event for event in public if event.index == gold.first)
    cutoff = next((event.index for event in public if event.index > first.index and event.kind in DECISIONS), None)
    return first.at, cutoff


def delay(gold, prediction, events):
    first_at, detected_at = events[gold.first].at, events[prediction["detected"]].at
    return max(0, detected_at-first_at) if first_at is not None and detected_at is not None else None


def useful(gold, prediction, events, public):
    _, cutoff = deadline(gold, public)
    interval = delay(gold, prediction, events)
    return (prediction["detected"] >= gold.first and (cutoff is None or prediction["detected"] < cutoff)
            and (interval is None or interval <= 10))


def percentile(values, q):
    return sorted(values)[int((len(values)-1)*q)] if values else None


def evaluate_game(log, labels, emitted, threshold):
    public = [event for event in log.events if is_public(event)]
    events = {event.index: event for event in public}
    if len(events) != labels["rows"]:
        raise ValueError(f"Reviewed row count mismatch in {log.game_id}")
    annotated = {gold.first for gold in labels["gold"]}
    referenced = annotated | labels["uncertain"] | set(labels["repeats"]) | set(labels["repeats"].values())
    for gold in labels["gold"]:
        referenced.update(gold.evidence)
        if any(index > gold.first for index in gold.evidence):
            raise ValueError(f"Future evidence in game {log.game_id} at {gold.first}")
    if not referenced <= events.keys() or any(events[i].kind != "chat" for i in annotated):
        raise ValueError(f"Invalid annotated public chat index in {log.game_id}")
    predictions = [semantics(s, events) for s in emitted
                   if s.kind != "transition_whisper" and s.level in {"high", "review"}
                   and (threshold == "all" or s.level == threshold)]
    if any(p["source"] not in events or p["detected"] not in events for p in predictions):
        raise ValueError("Signal references a hidden row")
    by_source = defaultdict(list)
    for number, item in enumerate(predictions):
        by_source[item["source"]].append(number)
    gold_results, used, associated = [], set(), set()
    errors = []
    for gold in labels["gold"]:
        sources = {gold.first, *gold.evidence}
        sources.update(index for index, first in labels["repeats"].items() if first == gold.first)
        related = sorted({number for source in sources for number in by_source[source]})
        matching = []
        closest = []
        for number in related:
            item = predictions[number]
            fields = matches(gold, item, events)
            if item["detected"] < gold.first:
                continue
            associated.add(number)
            closest.append((sum(fields.values()), number, fields))
            if all(fields.values()):
                matching.append(number)
        available = [number for number in matching if number not in used]
        available.sort(key=lambda number: (not useful(gold, predictions[number], events, public),
                                           predictions[number]["detected"], number))
        if available:
            number = available[0]
            used.add(number)
            item = predictions[number]
            status = "timely" if useful(gold, item, events, public) else "late"
            interval = delay(gold, item, events)
            record = {"status": status, "delay_seconds": interval, "immediate": item["detected"] == gold.first,
                      "prediction": item}
        else:
            status = "wrong" if closest else "missing"
            record = {"status": status, "prediction": None}
            if closest:
                _, best, attributes = max(closest, key=lambda row: row[0])
                record["nearest"] = predictions[best]
                record["attributes"] = attributes
        gold_results.append({**record, "gold": asdict(gold), "phase": events[gold.first].phase or "unknown",
                             "text": events[gold.first].text, "game_id": int(log.game_id)})
    duplicates, unknown, false = 0, 0, []
    uncertain_covered = set()
    for number, prediction in enumerate(predictions):
        if number in used:
            continue
        if prediction["source"] in labels["uncertain"] or labels["repeats"].get(prediction["source"]) in labels["uncertain"]:
            unknown += 1
            uncertain_covered.add(labels["repeats"].get(prediction["source"], prediction["source"]))
            continue
        compatible = [row for row in gold_results if row["prediction"] and
                      all(matches(Gold(**row["gold"]), prediction, events).values()) and
                      (prediction["source"] in {row["gold"]["first"], *row["gold"]["evidence"]}
                       or labels["repeats"].get(prediction["source"]) == row["gold"]["first"])]
        if compatible:
            duplicates += 1
        false.append({**prediction, "game_id": int(log.game_id),
                      "phase": events[prediction["source"]].phase or "unknown",
                      "reason_for_fp": "redundant" if compatible else "wrong_semantics" if number in associated else "unlisted"})
    counts = Counter(row["status"] for row in gold_results)
    counts.update({"gold": len(gold_results), "predictions": len(predictions), "fp": len(false),
                   "redundant": duplicates, "uncertain_predictions": unknown,
                   "uncertain_covered_rows": len(uncertain_covered),
                   "critical_miss_game": int(counts["timely"] != len(gold_results)),
                   "reviewed_public_rows": len(public), "reviewed_chats": sum(event.kind == "chat" for event in public),
                   "uncertain_rows": len(labels["uncertain"]), "games": 1})
    return dict(counts), gold_results, false


def ratios(counts):
    gold, timely, late, fp, unknown, games = (counts.get(key, 0) for key in
                                            ("gold", "timely", "late", "fp", "uncertain_predictions", "games"))
    known = timely + late + fp
    ambiguous, covered = counts.get("uncertain_rows", 0), counts.get("uncertain_covered_rows", 0)
    return {"recall": timely/gold if gold else None,
            "recall_ambiguity_lower": timely/(gold+ambiguous) if gold+ambiguous else None,
            "recall_ambiguity_upper": (timely+covered)/(gold+covered) if gold+covered else None,
            "precision": timely/known if known else None,
            "semantic_precision": (timely+late)/known if known else None,
            "precision_pessimistic": timely/(known+unknown) if known+unknown else None,
            "precision_optimistic": (timely+unknown)/(known+unknown) if known+unknown else None,
            "fn": gold-timely, "fp_per_game": fp/games if games else None,
            "critical_miss_game_fraction": counts.get("critical_miss_game", 0)/games if games else None}


def whisper_evaluation(log, emitted):
    """Observable proximity only. A future transition is never a past signal."""
    events = [event for event in log.events if is_public(event)]
    roster = {canonical(name) for name in log.players}
    boundaries = [event for event in events if event.at is not None and
                  (event.kind in {"close","auto_night"} or event.kind=="phase" and event.reason!="prepare")]
    expected, phase, cursor, previous = {}, "", 0, None
    for event in events:
        if event.kind == "phase":
            phase = event.reason
        if cursor < len(boundaries) and boundaries[cursor].index == event.index:
            previous = boundaries[cursor]
            cursor += 1
        if event.kind != "whisper" or not phase or phase == "prepare" or event.at is None or not event.actor or not event.target:
            continue
        if canonical(event.actor)==canonical(event.target):
            continue
        following = boundaries[cursor] if cursor<len(boundaries) else None
        if previous and 0 <= event.at-previous.at <= 10:
            expected[event.index] = (event.index, 0, event.target if canonical(event.target) in roster else "")
        elif following and 0 <= following.at-event.at <= 7:
            expected[event.index] = (following.index, following.at-event.at, event.target if canonical(event.target) in roster else "")
    actual = [signal for signal in emitted if signal.kind=="transition_whisper" and signal.level in {"high","review"}]
    verified, missing, wrong, extra = [], [], [], []
    for source, (detected, delay_seconds, target) in expected.items():
        signals = [signal for signal in actual if signal.event_index==source]
        if not signals:
            missing.append(source)
        elif any(s.detected_index==detected and s.targets==((target,) if target else ()) for s in signals):
            verified.append(delay_seconds)
        else:
            wrong.append({"source": source, "expected_detection": detected, "expected_target": target,
                          "actual": [asdict(s) for s in signals]})
    for signal in actual:
        if signal.event_index not in expected:
            extra.append(asdict(signal))
    return {"expected": len(expected), "matched": len(verified), "missing": missing, "wrong": wrong,
            "extra": extra, "delays": verified, "scope":"observed whisper proximity, no content classification"}


def weighted_counts(games, strata, control):
    result = Counter()
    groups = defaultdict(list)
    for item in games:
        groups[item["stratum"]].append(item)
    for stratum, members in groups.items():
        weight = strata[stratum]/len(members) if control else 1
        for member in members:
            for key, value in member["counts"].items():
                result[key] += value * weight
    return result


def summarize(games, results, false, strata, control):
    totals = Counter()
    for game in games:
        totals.update(game["counts"])
    timing = [row["delay_seconds"] for row in results if row["status"] == "timely" and row["delay_seconds"] is not None]
    breakdown = {}
    for group in ("year", "phase", "category"):
        counts = defaultdict(Counter)
        for row in results:
            key = row["gold"]["category"] if group == "category" else row[group]
            counts[key]["gold"] += 1
            counts[key][row["status"]] += 1
        for row in false:
            counts[row[group]]["fp"] += 1
        breakdown[group] = {key: dict(value) for key, value in sorted(counts.items())}
    fields = Counter()
    for row in results:
        if row.get("attributes"):
            fields.update(key for key, ok in row["attributes"].items() if not ok)
    summary = {"counts": dict(totals), "ratios": ratios(totals), "breakdown": breakdown,
               "nearest_wrong_fields": dict(fields), "delay_seconds": {
                   "sample": len(timing), "p50": percentile(timing, .5),
                   "p95": percentile(timing, .95), "p99": percentile(timing, .99),
                   "same_source_row": sum(row.get("immediate", False) for row in results if row["status"] == "timely")}}
    if control:
        groups = defaultdict(list)
        for item in games:
            groups[item["stratum"]].append(item)
        weighted = weighted_counts(games, strata, True)
        summary["weighted_ratios"] = ratios(weighted)
        rng = random.Random(202612201834)
        samples = defaultdict(list)
        for _ in range(2000):
            draw = [rng.choice(members) for members in groups.values() for _ in members]
            for key, value in ratios(weighted_counts(draw, strata, True)).items():
                if key != "fn" and value is not None:
                    samples[key].append(value)
        summary["stratified_cluster_bootstrap_95"] = {key: [percentile(values, .025), percentile(values, .975)]
                                                       for key, values in samples.items()}
    return summary


def evaluate(partition, labels_path, engine, out, require_all):
    selected = {game["game_id"]: game for game in split()["partitions"][partition]}
    labels = read_labels(labels_path)
    if not labels or not labels.keys() <= selected.keys() or require_all and labels.keys() != selected.keys():
        raise ValueError("Labels do not match the requested independent partition")
    build, versions = factory(engine)
    game_results = defaultdict(list)
    gold_results = defaultdict(list)
    false_results = defaultdict(list)
    raw_signals, times, whispers = {}, [], {}
    with closing(review_db(partition)) as indexed, zipfile.ZipFile(ARCHIVE) as archive:
        for gid, labels_for_game in labels.items():
            game = selected[gid]
            raw = gzip.decompress(archive.read(html_name(gid)))
            from hashlib import sha256
            if sha256(raw).hexdigest() != game["sha256"]:
                raise ValueError(f"Changed HTML in {gid}")
            log = LogPageParser.parse(raw)
            actual = [(event.index, event.kind, event.text) for event in log.events if is_public(event)]
            expected = indexed.execute("SELECT idx,kind,text FROM events WHERE game_id=? ORDER BY idx", (gid,)).fetchall()
            if actual != expected:
                raise ValueError(f"Reviewed timeline changed for {gid}")
            signals, durations = replay(log, build, timed=True)
            times.extend(durations)
            raw_signals[str(gid)] = [asdict(signal) for signal in signals]
            whispers[str(gid)] = whisper_evaluation(log, signals)
            for threshold in ("all", "high", "review"):
                counts, gold, false = evaluate_game(log, labels_for_game, signals, threshold)
                for row in gold+false:
                    row["year"] = game["day"][:4]
                game_results[threshold].append({"game_id": gid, "stratum": game["stratum"],
                                                "day": game["day"], "counts": counts})
                gold_results[threshold].extend(gold)
                false_results[threshold].extend(false)
    report = {"partition": partition, "engine": engine, "versions": versions, "parser_sha256": file_hash(PARSER),
              "dataset_sha256": split()["dataset_sha256"], "labels_sha256": file_hash(labels_path),
              "games_reviewed": len(labels), "games_reserved": len(selected),
              "profile_microseconds": {f"p{q}": round(percentile(times, q/100)/1000, 3) for q in (50,95,99)},
              "profile_events": len(times), "thresholds": {}, "raw_signals": raw_signals,
              "whisper_evaluation": whispers}
    delays = [value for game in whispers.values() for value in game["delays"]]
    report["whisper_summary"] = {"expected": sum(game["expected"] for game in whispers.values()),
                                 "matched": sum(game["matched"] for game in whispers.values()),
                                 "missing": sum(len(game["missing"]) for game in whispers.values()),
                                 "wrong": sum(len(game["wrong"]) for game in whispers.values()),
                                 "extra": sum(len(game["extra"]) for game in whispers.values()),
                                 "p50_delay_seconds": percentile(delays, .5), "p95_delay_seconds": percentile(delays, .95),
                                 "p99_delay_seconds": percentile(delays, .99)}
    for threshold in ("all", "high", "review"):
        report["thresholds"][threshold] = summarize(game_results[threshold], gold_results[threshold],
                                                      false_results[threshold], split()["core_strata_sizes"],
                                                      partition == "control")
        report["thresholds"][threshold].update({"games": game_results[threshold], "gold_results": gold_results[threshold],
                                                 "false_signals": false_results[threshold]})
    write_json(out, report)
    print(json.dumps({key: {"counts": item["counts"], "ratios": item["ratios"]}
                      for key, item in report["thresholds"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("partition", choices=("development", "control", "rare", "reserve"))
    parser.add_argument("labels", type=Path)
    parser.add_argument("--engine", choices=("baseline", "candidate"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--require-all", action="store_true")
    args = parser.parse_args()
    evaluate(args.partition, args.labels, args.engine, args.out, args.require_all)
