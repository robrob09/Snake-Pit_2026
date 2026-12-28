"""Audit prefix causality, hidden-row invariance and measured local feed time."""

import argparse
from collections import Counter
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import random
from time import perf_counter_ns, monotonic
import zipfile

from critical_research_data import ARCHIVE, PARSER, ROOT, RUN, file_hash, html_name, is_public, write_json
from evaluate_critical_semantics import factory, percentile
from core.critical_monitor import CriticalDecisionMonitor
from core.log_parser import LogPageParser


def feed(rows, roster, build, profile=False):
    detector = build(())
    signals, times = [], []
    started = False
    for event in rows:
        if event.kind=="start" and not started and is_public(event):
            detector = build(roster)
            started = True
        begin = perf_counter_ns() if profile else 0
        emitted = tuple(detector.feed(event))
        if profile and is_public(event):
            times.append((event.kind, perf_counter_ns()-begin))
        if any(s.detected_index != event.index or s.event_index>event.index
               or s.linked_index is not None and s.linked_index>event.index for s in emitted):
            raise ValueError("A signal references a future event")
        signals.extend(emitted)
    return signals, times


def main(args):
    from contextlib import closing
    import sqlite3
    split = json.loads((RUN / "split.json").read_text(encoding="utf-8"))
    baseline, base_versions = factory("baseline")
    candidate, new_versions = factory("candidate")
    with closing(sqlite3.connect((RUN / "public-work.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
        all_games = db.execute("SELECT id,sha256 FROM games ORDER BY id").fetchall()
    chosen = random.Random(args.seed).sample(all_games, min(args.games,len(all_games)))
    errors, counts = [], Counter()
    duration = {"baseline": [], "candidate": []}
    began = monotonic()
    with zipfile.ZipFile(ARCHIVE) as archive:
        for gid, checksum in chosen:
            raw = gzip.decompress(archive.read(html_name(gid)))
            if sha256(raw).hexdigest()!=checksum:
                raise ValueError(f"Hash mismatch: {gid}")
            log = LogPageParser.parse(raw)
            rows = list(log.events)
            public = [event for event in rows if is_public(event)]
            public_indices = {event.index for event in public}
            current, times = feed(public, log.players, candidate, profile=True)
            old, old_times = feed(public, log.players, baseline, profile=True)
            duration["candidate"].extend(times)
            duration["baseline"].extend(old_times)
            counts.update({"games":1,"public_events":len(public),"hidden_rows":len(rows)-len(public),
                           "candidate_signals":len(current),"baseline_signals":len(old)})
            if any(s.event_index not in public_indices or s.detected_index not in public_indices
                   or s.linked_index is not None and s.linked_index not in public_indices for s in current):
                errors.append({"game_id":gid,"type":"hidden_reference"})
            with_hidden, _ = feed(rows, log.players, candidate)
            if with_hidden != current:
                errors.append({"game_id":gid,"type":"hidden_changed_output"})
            cuts = {max(1,int(len(public)*fraction)) for fraction in (.25,.5,.75)}
            for position in range(1,len(public)):
                if public[position-1].kind=="whisper" and public[position].kind in {"phase","close","auto_night"}:
                    cuts.add(position)
                    cuts.add(position+1)
            for cut in sorted(cuts):
                before, _ = feed(public[:cut], log.players, candidate)
                expected = [s for s in current if s.detected_index<=public[cut-1].index]
                counts["prefixes"] += 1
                if before != expected:
                    errors.append({"game_id":gid,"type":"prefix_changed_output","cut":public[cut-1].index})
            if counts["games"] <= 40:
                monitor = CriticalDecisionMonitor()
                for cut in sorted(cuts | {len(public)}):
                    partial = replace(log, events=tuple(public[:cut]), picture_players=())
                    observed = monitor.update(partial)
                    fresh = CriticalDecisionMonitor().update(partial)
                    counts["monitor_updates"] += 1
                    if observed.history != fresh.history:
                        errors.append({"game_id":gid,"type":"snapshot_history_changed","cut":public[cut-1].index})
                reconciled = monitor.update(log)
                if reconciled.notifications:
                    errors.append({"game_id":gid,"type":"hidden_snapshot_realert"})
            if counts["games"]%100==0:
                print(f"Audited {counts['games']}/{len(chosen)} games, {len(errors)} errors",flush=True)
    profile = {}
    for name, values in duration.items():
        timings = [elapsed for _,elapsed in values]
        chats = [elapsed for kind,elapsed in values if kind=="chat"]
        profile[name] = {"events":len(timings),
                         "microseconds":{f"p{q}":round(percentile(timings,q/100)/1000,3) for q in (50,95,99)},
                         "chat_microseconds":{f"p{q}":round(percentile(chats,q/100)/1000,3) for q in (50,95,99)}}
    result = {"dataset_sha256":split["dataset_sha256"],"parser_sha256":file_hash(PARSER),
              "versions":{"baseline":base_versions,"candidate":new_versions,
                          "monitor":file_hash(ROOT/"source/core/critical_monitor.py")},
              "seed":args.seed, "sample_sha256":sha256("".join(f"{gid}\t{digest}\n" for gid,digest in chosen).encode()).hexdigest(),
              "counts":dict(counts),"errors":errors,"profile":profile,
              "elapsed_seconds":round(monotonic()-began,2),
              "scope":"public detector.feed including alert policy; excludes polling, HTML parsing, UI and sound"}
    write_json(args.out,result)
    print(json.dumps(result,ensure_ascii=False))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games",type=int,default=500)
    parser.add_argument("--seed",type=int,default=202612201840)
    parser.add_argument("--out",type=Path,default=RUN/"causality-and-timing.json")
    main(parser.parse_args())
