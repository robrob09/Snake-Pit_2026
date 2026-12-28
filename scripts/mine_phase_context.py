"""Explore police-like statements throughout each day and night.

Final roles and hidden archive checks are weak, retrospective discovery aids
only. They are never detector inputs and do not establish the meaning or truth
of a message. The emitted examples contain public text and earlier context.
"""

import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import ADDRESS, CHECK, RESULT, CriticalInfoDetector, _plain, _result_cues
from core.log_parser import LogPageParser
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"
CHECK_KINDS = {"check_claim", "check_mention", "possible_check", "weak_check", "check_dispute", "check_retraction"}
POLICE = {"commissioner", "sergeant"}
PHASES = {"day", "commissioner", "boss", "night", "yakuza", "prepare"}


def interval(now, boundary):
    if now is None or boundary is None or now < boundary:
        return "unknown"
    seconds = now - boundary
    return "0-10" if seconds <= 10 else "11-30" if seconds <= 30 else "31-60" if seconds <= 60 else "61+"


def add(samples, category, item):
    item["rank"] = score(item["game_id"], item["index"], sum(map(ord, category)))
    entries = samples[category]
    entries.append(item)
    if len(entries) > 160:
        entries.sort(key=lambda row: row["rank"])
        del entries[100:]


def batch(rows):
    counts, examples, errors, phrase_counts = Counter(), defaultdict(list), [], Counter()
    for gid, checksum, day in rows:
        try:
            data = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
            if sha256(data).hexdigest() != checksum:
                raise ValueError("HTML SHA-256 differs from manifest")
            log = LogPageParser.parse(data)
            if log.game_id != str(gid) or not log.complete or not log.is_over:
                raise ValueError("Unexpected or incomplete game")
            final_police = {p.name.casefold(): p.role for p in log.picture_players if p.role in POLICE}
            detector = CriticalInfoDetector(log.players)
            latest_archival_check, last_boundary, phase = {}, None, ""
            context, recent_by_actor, versions = deque(maxlen=6), defaultdict(lambda: deque(maxlen=4)), {}
            counts["games"] += 1
            for event in log.events:
                if event.kind == "check" and event.role in POLICE and event.actor and event.target and event.at is not None:
                    latest_archival_check[event.actor.casefold()] = (event.at, event.target.casefold(), event.role)
                if event.kind == "phase":
                    phase = event.reason
                if event.kind in ("phase", "close", "auto_night") and event.at is not None and not (event.kind == "phase" and event.reason == "prepare"):
                    last_boundary = event.at
                actor = event.actor.casefold()
                prior_claim_roles = tuple(role for role in ("commissioner", "sergeant")
                                          if actor and detector.claims.get((actor, role), False))
                prior_claim = bool(prior_claim_roles)
                found = detector.feed(event)
                if event.kind == "chat" and event.actor and not event.night_detail:
                    text = _plain(event.text)
                    cue = bool(CHECK.search(text) or RESULT.search(text))
                    check_signal = any(s.kind in CHECK_KINDS and s.event_index == event.index for s in found)
                    visible_signals = [s.kind for s in found if s.event_index == event.index]
                    role = final_police.get(actor)
                    part = phase if phase in PHASES else "other"
                    age = interval(event.at, last_boundary)
                    for claimed_role in prior_claim_roles:
                        prefix = f"public_claim_{claimed_role}/{part}/{age}"
                        counts[prefix + "/messages"] += 1
                        if cue:
                            counts[prefix + "/lexical"] += 1
                            counts[prefix + "/lexical_with_check_candidate"] += bool(check_signal)
                        if cue and not check_signal and part in ("night", "boss", "commissioner", "yakuza", "day"):
                            category = "claimant_" + ("day" if part == "day" else "night") + ("_late" if age in ("31-60", "61+") else "_near_or_unknown") + "_unflagged"
                            add(examples, category, {"game_id": gid, "day": day, "index": event.index,
                                "clock": event.clock, "actor": event.actor, "text": event.text, "phase": part,
                                "seconds_after_boundary": None if last_boundary is None or event.at is None else event.at - last_boundary,
                                "claimed_role_before": claimed_role, "signals": visible_signals, "context": list(context)})
                    if role:
                        prefix = f"final_{role}/{part}/{age}"
                        counts[prefix + "/messages"] += 1
                        if cue:
                            counts[prefix + "/lexical"] += 1
                            counts[prefix + "/lexical_with_check_candidate"] += bool(check_signal)
                        if prior_claim:
                            counts[prefix + "/speaker_previously_claimed"] += 1
                        if cue and not check_signal and part in ("night", "boss", "commissioner", "yakuza", "day"):
                            category = ("day" if part == "day" else "night") + ("_late" if age in ("31-60", "61+") else "_near_or_unknown") + "_unflagged"
                            add(examples, category, {"game_id": gid, "day": day, "index": event.index,
                                "clock": event.clock, "actor": event.actor, "text": event.text, "phase": part,
                                "seconds_after_boundary": None if last_boundary is None or event.at is None else event.at - last_boundary,
                                "claimed_police_before": prior_claim, "final_role_proxy": role,
                                "signals": visible_signals, "context": list(context)})
                        check = latest_archival_check.get(actor)
                        addresses = {name.casefold() for name in ADDRESS.findall(event.text)}
                        if check and event.at is not None and 0 <= event.at - check[0] <= 180 and check[1] in addresses:
                            pfx = f"archival_same_target/{part}/{age}"
                            counts[pfx + "/messages"] += 1
                            counts[pfx + "/with_check_candidate"] += bool(check_signal)
                            phrase_counts[(part, age, text)] += 1
                            if age in ("31-60", "61+"):
                                add(examples, "archival_same_target_late", {"game_id": gid, "day": day, "index": event.index,
                                    "clock": event.clock, "actor": event.actor, "text": event.text, "phase": part,
                                    "seconds_after_boundary": None if last_boundary is None else event.at-last_boundary,
                                    "claimed_police_before": prior_claim, "signals": visible_signals,
                                    "context": list(context)})
                        cues = _result_cues(text)
                        if len(addresses) == 1 and len(cues) == 1 and cues[0].family in {"honest", "mafia"} and not cues[0].negated:
                            target = next(iter(addresses))
                            if target != actor and re.fullmatch(re.escape(cues[0].text) + r"[\s.!()]*", text):
                                key = (actor, target)
                                prior = versions.get(key)
                                if prior and prior[0] != cues[0].family:
                                    counts["opposed_short_results_by_same_final_police"] += 1
                                    add(examples, "opposed_short_results", {"game_id": gid, "day": day,
                                        "index": event.index, "clock": event.clock, "actor": event.actor, "text": event.text,
                                        "phase": part, "claimed_police_before": prior_claim, "signals": visible_signals,
                                        "previous": {"index": prior[1], "clock": prior[2], "text": prior[3], "phase": prior[4]},
                                        "context": list(context)})
                                versions[key] = (cues[0].family, event.index, event.clock, event.text, part)
                    recent_by_actor[actor].append((event, tuple(context), tuple(visible_signals), phase, last_boundary))
                if (event.kind in ("jail", "automatic_jail", "death", "timeout", "exit")
                        and event.role in POLICE and event.target and event.at is not None):
                    for prior, ctx, kinds, prior_phase, prior_boundary in recent_by_actor[event.target.casefold()]:
                        if prior.at is None or not 0 <= event.at - prior.at <= 30:
                            continue
                        counts["prior_to_police_departure/messages"] += 1
                        if not kinds:
                            counts["prior_to_police_departure/no_candidate"] += 1
                            add(examples, "police_departure_unflagged", {"game_id": gid, "day": day,
                                "index": prior.index, "clock": prior.clock, "actor": prior.actor, "text": prior.text,
                                "phase": prior_phase, "seconds_before_departure": event.at-prior.at,
                                "departure_kind": event.kind, "departure_role": event.role,
                                "signals": list(kinds), "context": list(ctx)})
                if event.kind in ("chat", "whisper", "phase", "close", "auto_night", "jail", "death") and not event.night_detail:
                    context.append([event.clock, event.kind, event.actor, event.text])
        except Exception as exc:
            errors.append([gid, str(exc)])
    return counts, dict(examples), errors, phrase_counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=10000)
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--seed", type=int, default=20271219)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.limit < 1 or args.jobs < 1:
        parser.error("--limit and --jobs must be positive")
    if args.out.exists():
        raise FileExistsError(args.out)
    detector_file, parser_file = ROOT / "source/core/critical_info.py", ROOT / "source/core/log_parser.py"
    detector_hash, parser_hash = sha256(detector_file.read_bytes()).hexdigest(), sha256(parser_file.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS / "manifest.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,sha256,day FROM logs WHERE status='saved' ORDER BY id").fetchall()
    rows.sort(key=lambda row: score(row[0], 0, args.seed))
    rows = rows[:args.limit]
    digest = sha256()
    for gid, checksum, day in sorted(rows):
        digest.update(f"{gid}\t{checksum}\t{day}\n".encode())
    tasks = [rows[i:i+100] for i in range(0, len(rows), 100)]
    counts, examples, errors, phrases = Counter(), defaultdict(list), [], Counter()
    with ProcessPoolExecutor(max_workers=args.jobs) as executor:
        for number, (a, b, c, d) in enumerate(executor.map(batch, tasks), 1):
            counts.update(a)
            errors.extend(c)
            phrases.update(d)
            for category, items in b.items():
                examples[category].extend(items)
                if len(examples[category]) > 300:
                    examples[category].sort(key=lambda row: row["rank"])
                    del examples[category][100:]
            if number % 20 == 0 or number == len(tasks):
                print(f"Mined {min(number * 100, len(rows))}/{len(rows)} games", flush=True)
    if sha256(detector_file.read_bytes()).hexdigest() != detector_hash or sha256(parser_file.read_bytes()).hexdigest() != parser_hash:
        raise RuntimeError("Parser or detector changed during mining")
    if errors or counts["games"] != len(rows):
        raise RuntimeError(f"Incomplete scan: {len(errors)} errors, {counts['games']}/{len(rows)} games")
    report = {"games": len(rows), "sample_sha256": digest.hexdigest(), "seed": args.seed,
              "detector_sha256": detector_hash, "parser_sha256": parser_hash, "counts": counts,
              "archival_same_target_phrases": [[list(k), v] for k, v in phrases.most_common(1000)],
              "examples": {k: sorted(v, key=lambda row: row["rank"])[:100] for k, v in examples.items()},
              "note": "Final roles, archive check targets and future departures are weak offline discovery proxies, not message labels. Check signals may have wrong meaning or target. Live detector never receives these proxies."}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.out.with_name(args.out.name + ".tmp")
    with temporary.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    os.replace(temporary, args.out)
    print(f"Wrote {args.out}; analyzed {len(rows)} games", flush=True)


if __name__ == "__main__":
    main()
