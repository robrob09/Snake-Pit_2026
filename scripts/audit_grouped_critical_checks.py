"""Post-hoc sensitivity: score same-result check groups as individual targets.

Keep the predeclared whole-event evaluation unchanged. A grouped gold event can
be represented by one multi-target signal or by several single-target signals.
This diagnostic counts a target/result pair as one unit for both engines.
"""

from collections import Counter
from dataclasses import replace
import gzip
from hashlib import sha256
import json
import zipfile

from critical_research_data import ARCHIVE, RUN, file_hash, html_name, is_public, write_json
from critical_review_protocol import split
from evaluate_critical_semantics import evaluate_game, factory, ratios, read_labels, replay, semantics
from core.log_parser import LogPageParser


CHECK_CATEGORIES = {"check", "check_report", "check_denial", "check_retract"}


def expand_labels(labels):
    expanded = []
    for gold in labels["gold"]:
        if gold.category in CHECK_CATEGORIES and len(gold.subjects) > 1:
            expanded.extend(replace(gold, subjects=(target,)) for target in gold.subjects)
        else:
            expanded.append(gold)
    return dict(labels, gold=expanded)


def expand_signals(log, signals):
    expanded = []
    events = {event.index: event for event in log.events if is_public(event)}
    for signal in signals:
        if len(signal.targets) > 1 and semantics(signal, events)["category"] in CHECK_CATEGORIES:
            expanded.extend(replace(signal, targets=(target,)) for target in signal.targets)
        else:
            expanded.append(signal)
    return expanded


def run():
    frozen = json.loads((RUN / "control-labels-freeze.json").read_text(encoding="utf-8"))
    result = {"scope": "Post-hoc target-pair sensitivity only. Frozen whole-event scores remain primary.",
              "partitions": {}}
    with zipfile.ZipFile(ARCHIVE) as archive:
        for partition in ("control", "rare"):
            path = RUN / frozen["partitions"][partition]["file"]
            if file_hash(path) != frozen["partitions"][partition]["sha256"]:
                raise ValueError(f"Changed labels for {partition}")
            labels = read_labels(path)
            selected = {game["game_id"]: game for game in split()["partitions"][partition]}
            if labels.keys() != selected.keys():
                raise ValueError(f"Wrong games for {partition}")
            groups = [{"game_id": gid, "source_index": gold.first, "subjects": gold.subjects, "value": gold.value}
                      for gid, game in labels.items() for gold in game["gold"]
                      if len(gold.subjects) > 1 and gold.category in CHECK_CATEGORIES]
            report = {"grouped_gold": groups, "engines": {}}
            for engine in ("baseline", "candidate"):
                new_detector, versions = factory(engine)
                totals = {threshold: Counter() for threshold in ("all", "high", "review")}
                for gid, game in labels.items():
                    raw = gzip.decompress(archive.read(html_name(gid)))
                    if sha256(raw).hexdigest() != selected[gid]["sha256"]:
                        raise ValueError(f"Changed HTML for {gid}")
                    log = LogPageParser.parse(raw)
                    signals, _ = replay(log, new_detector)
                    pair_signals = expand_signals(log, signals)
                    pair_labels = expand_labels(game)
                    for threshold in totals:
                        counts, _, _ = evaluate_game(log, pair_labels, pair_signals, threshold)
                        totals[threshold].update(counts)
                report["engines"][engine] = {"versions": versions, "thresholds": {
                    threshold: {"counts": dict(counts), "ratios": ratios(counts)} for threshold, counts in totals.items()
                }}
            result["partitions"][partition] = report
    write_json(RUN / "grouped-check-sensitivity.json", result)
    print(json.dumps({partition: {engine: value["thresholds"]["all"]["counts"]
                                  for engine, value in item["engines"].items()}
                      for partition, item in result["partitions"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    run()
