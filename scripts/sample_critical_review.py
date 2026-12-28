"""Create a reproducible, unlabelled audit sample from the local candidate index.

Each stratum samples games uniformly, then one message per selected game.
Only context preceding a message is included. This is a review aid, not a
gold standard and not an estimate of detector accuracy by itself.
"""

import argparse
from collections import defaultdict, deque
from contextlib import closing
from datetime import date
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source"))
from core.critical_info import SCREEN, _plain
from core.log_parser import LogPageParser
from analyze_critical_corpus import score

CORPUS = ROOT / "AppData/parser-corpus"
DATABASE = ROOT / "AppData/critical-info/signals.sqlite3"
OUTPUT = ROOT / "AppData/critical-info/review-sample.json"
STRATA = {
    "role_claim_high": ("role_claim", "high"),
    "role_claim_review": ("role_claim", "review"),
    "role_denial": ("role_denial", None),
    "role_disclosure_denial": ("role_disclosure_denial", None),
    "role_report": ("role_report", None),
    "role_dispute": ("role_dispute", None),
    "possible_role": ("possible_role", None),
    "possible_role_denial": ("possible_role_denial", None),
    "check_claim_high": ("check_claim", "high"),
    "check_claim_review": ("check_claim", "review"),
    "check_plan": ("check_plan", None),
    "check_request": ("check_request", None),
    "check_plan_denial": ("check_plan_denial", None),
    "check_mention": ("check_mention", None),
    "possible_check": ("possible_check", None),
    "weak_check": ("weak_check", None),
    "protection_request": ("protection_request", None),
    "check_dispute": ("check_dispute", None),
    "check_action_denial": ("check_action_denial", None),
    "check_retraction": ("check_retraction", None),
    "role_retraction": ("role_retraction", None),
    "ambiguous_retraction": ("ambiguous_retraction", None),
    "ambiguous_dispute": ("ambiguous_dispute", None),
    "ambiguous_answer": ("ambiguous_answer", None),
    "ambiguous_disclosure": ("ambiguous_disclosure", None),
    "freeze_report": ("freeze_report", None),
    "freeze_forecast": ("freeze_forecast", None),
    "freeze_candidates": ("freeze_candidates", None),
    "freeze_dispute": ("freeze_dispute", None),
    "freeze_history": ("freeze_history", None),
    "freeze_history_denial": ("freeze_history_denial", None),
    "freeze_ended": ("freeze_ended", None),
    "healing_report": ("healing_report", None),
    "healing_denial": ("healing_denial", None),
    "quoted_information": ("quoted_information", None),
    "role_icon_reference": ("role_icon_reference", None),
    "transition_whisper": ("transition_whisper", None),
}


def salt(name, seed):
    return seed + sum((index + 1) * ord(char) for index, char in enumerate(name))


def game_day_filter(first, last):
    clauses, params = [], []
    if first:
        clauses.append("g.day >= ?")
        params.append(first)
    if last:
        clauses.append("g.day <= ?")
        params.append(last)
    return " AND ".join(clauses), params


def reviewed_game_ids(paths):
    excluded = set()
    for path in paths:
        review = json.loads(path.read_text(encoding="utf-8"))
        for stratum in review["strata"].values():
            excluded.update(int(row["game_id"]) for row in stratum["sample"])
    return excluded


def choose_event(groups, category, gid, row, index, seed):
    priority = score(gid, index, salt(category, seed) + 1)
    previous = groups[category].get(gid)
    if previous is None or priority < previous[0]:
        groups[category][gid] = (priority, row)


def linked_public_event(log, linked, source):
    if linked is None or linked >= source:
        return None
    related = log.events[linked]
    if related.index != linked or related.night_detail or related.kind == "private_chat":
        raise ValueError(f"Linked event is not a public earlier row: {linked}")
    return [related.index, related.clock, related.kind, related.actor, related.text]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    parser.add_argument("--per-stratum", type=int, default=25)
    parser.add_argument("--negative-games", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261215)
    parser.add_argument("--from-day", help="inclusive game day, YYYY-MM-DD")
    parser.add_argument("--to-day", help="inclusive game day, YYYY-MM-DD")
    parser.add_argument("--exclude-review", type=Path, action="append", default=[],
                        help="exclude every game appearing in this development review; repeatable")
    args = parser.parse_args()
    if args.per_stratum < 1 or args.negative_games < 1:
        parser.error("sample sizes must be positive")
    try:
        first = date.fromisoformat(args.from_day) if args.from_day else None
        last = date.fromisoformat(args.to_day) if args.to_day else None
    except ValueError:
        parser.error("game days must have ISO format YYYY-MM-DD")
    if first and first.isoformat() != args.from_day or last and last.isoformat() != args.to_day:
        parser.error("game days must have ISO format YYYY-MM-DD")
    if first and last and first > last:
        parser.error("--from-day cannot be later than --to-day")
    day_where, day_params = game_day_filter(args.from_day, args.to_day)
    exclusions = reviewed_game_ids(args.exclude_review)
    if args.out.exists():
        raise FileExistsError(f"Review file already exists: {args.out}")
    groups = defaultdict(dict)
    populations = {}
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if exclusions:
            db.execute("CREATE TEMP TABLE excluded_games(id INTEGER PRIMARY KEY)")
            db.executemany("INSERT INTO excluded_games VALUES (?)", ((gid,) for gid in exclusions))
            day_where = " AND ".join(part for part in (day_where, "NOT EXISTS (SELECT 1 FROM excluded_games e WHERE e.id=g.id)") if part)
        metadata = dict(db.execute("SELECT key, value FROM metadata"))
        for key, path in (("detector_sha256", ROOT / "source/core/critical_info.py"),
                          ("parser_sha256", ROOT / "source/core/log_parser.py")):
            if metadata.get(key) != sha256(path.read_bytes()).hexdigest():
                raise ValueError(f"{key} does not match the candidate index; rebuild it before sampling")
        for category, (kind, level) in STRATA.items():
            where = "s.kind=?" + (" AND s.level=?" if level else "")
            params = [kind] + ([level] if level else [])
            joined_where = where + (" AND " + day_where if day_where else "")
            eligible = [row[0] for row in db.execute("SELECT DISTINCT s.game_id FROM signals s JOIN games g ON g.id=s.game_id WHERE " + joined_where, [*params, *day_params])]
            populations[category] = len(eligible)
            eligible.sort(key=lambda gid: score(gid, 0, salt(category, args.seed)))
            query = """SELECT game_id, source_index, detected_index, source_at, detected_at, clock, actor, text, kind, role,
                              targets_json, level, linked_index, reason, target_basis, result_cues_json, context_json
                       FROM signals s WHERE """ + where + " AND s.game_id=?"
            for gid in eligible[:args.per_stratum]:
                game = db.execute("SELECT day,street_code FROM games WHERE id=?", (gid,)).fetchone()
                for entry in db.execute(query, [*params, gid]):
                    row = dict(entry)
                    row["day"], row["street_code"] = game[0], game[1]
                    choose_event(groups, category, gid, row, row["source_index"], args.seed)

        selection_query = "SELECT g.id, g.sha256, g.day FROM games g" + (" WHERE " + day_where if day_where else "")
        selected_games = list(db.execute(selection_query, day_params))
        if not selected_games:
            raise ValueError("No games in the selected date range")
        game_digests = {row[0]: row[1] for row in selected_games}
        game_days = {row[0]: row[2] for row in selected_games}
        game_ids = list(game_digests)
        game_ids.sort(key=lambda gid: score(gid, 0, salt("negative_games", args.seed)))
        for number, gid in enumerate(game_ids[:args.negative_games], 1):
            signaled = {row[0] for row in db.execute("SELECT DISTINCT source_index FROM signals WHERE game_id=?", (gid,))}
            path = CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz"
            html = gzip.decompress(path.read_bytes())
            if sha256(html).hexdigest() != game_digests[gid]:
                raise ValueError(f"Game {gid} no longer matches the candidate index")
            log = LogPageParser.parse(html)
            next_boundaries = {}
            following = None
            for event in reversed(log.events):
                if event.kind in ("phase", "close", "auto_night") and event.at is not None and not event.night_detail and not (event.kind == "phase" and event.reason == "prepare"):
                    following = event.at
                elif event.kind == "chat" and following is not None and event.at is not None and 0 <= following - event.at <= 7:
                    next_boundaries[event.index] = following
            context = deque(maxlen=5)
            boundary = None
            phase = ""
            boss_opened = None
            for event in log.events:
                if event.kind in ("phase", "close", "auto_night") and event.at is not None and not event.night_detail and not (event.kind == "phase" and event.reason == "prepare"):
                    boundary = event.at
                if event.kind == "phase":
                    phase = event.reason
                    if phase == "boss":
                        boss_opened = event.at
                if event.kind == "chat" and event.index not in signaled:
                    plain = _plain(event.text)
                    row = {"game_id": gid, "source_index": event.index, "detected_index": None,
                           "source_at": event.at, "detected_at": None, "clock": event.clock,
                           "actor": event.actor, "text": event.text, "day": game_days[gid], "street_code": log.street_code,
                           "kind": "no_signal", "role": "", "targets_json": "[]", "level": "", "linked_index": None,
                           "reason": "", "target_basis": "", "result_cues_json": "[]",
                           "context_json": json.dumps(list(context), ensure_ascii=False)}
                    if SCREEN.search(plain):
                        choose_event(groups, "unflagged_keyword", gid, row, event.index, args.seed)
                    if boundary is not None and event.at is not None and 0 <= event.at - boundary <= 10:
                        choose_event(groups, "unflagged_after_boundary", gid, row, event.index, args.seed)
                    if event.index in next_boundaries:
                        choose_event(groups, "unflagged_before_boundary", gid, row, event.index, args.seed)
                    if phase == "boss" and boss_opened is not None and event.at is not None and 0 <= event.at - boss_opened <= 15:
                        choose_event(groups, "unflagged_boss_opening", gid, row, event.index, args.seed)
                if event.kind in ("chat", "whisper", "phase", "close", "jail", "death") and not event.night_detail:
                    context.append([event.clock, event.kind, event.actor, event.text])
            if number % 250 == 0:
                print(f"Sampled negatives from {number}/{min(args.negative_games, len(game_ids))} games", flush=True)

    output = {"metadata": metadata, "selection": {"from_day": args.from_day, "to_day": args.to_day,
              "excluded_review_files": [str(path) for path in args.exclude_review], "excluded_game_ids": len(exclusions), "games": len(game_ids)},
              "seed": args.seed, "negative_games": min(args.negative_games, len(game_ids)),
              "sampling": "uniform games within each stratum; one deterministic message per selected game",
              "note": "The before-boundary stratum uses the next boundary only for offline sampling; shown context contains no future rows.",
              "strata": {}}
    linked_games = {}
    for category, games in groups.items():
        selected = sorted(games, key=lambda gid: score(gid, 0, salt(category, args.seed)))[:args.per_stratum]
        rows = []
        for gid in selected:
            row = games[gid][1]
            for field in ("targets_json", "result_cues_json", "context_json"):
                row[field.removesuffix("_json")] = json.loads(row.pop(field))
            linked = row.get("linked_index")
            if linked is not None and linked < row["source_index"]:
                if gid not in linked_games:
                    html = gzip.decompress((CORPUS / "html" / str(gid // 1000) / f"{gid}.html.gz").read_bytes())
                    if sha256(html).hexdigest() != game_digests[gid]:
                        raise ValueError(f"Game {gid} no longer matches the candidate index")
                    linked_games[gid] = LogPageParser.parse(html)
                row["linked_public_event"] = linked_public_event(linked_games[gid], linked, row["source_index"])
            row["annotation"] = {"importance": None, "semantic": None, "target_correct": None, "notes": ""}
            rows.append(row)
        output["strata"][category] = {"population_games": populations.get(category, len(games)), "sample": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(output, file, ensure_ascii=False, indent=2)
    print(f"Wrote {args.out}; samples need independent annotations", flush=True)


if __name__ == "__main__":
    main()
