"""Explore all public work-set chats independently of the current detector.

Counts are game-level lexical/sequence associations and retrospective sampling
proxies, not labels of actual checks. The sealed database is never opened here.
"""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque
from contextlib import closing
from datetime import datetime, timezone
from itertools import groupby
import json
import math
from pathlib import Path
import pickle
import re
import sqlite3
import time
import unicodedata

from critical_research_data import ADDRESS, RUN, file_hash, rank, write_json

POLICE = {"commissioner", "sergeant"}
TOKEN = re.compile(r"\{[^{}\s]{1,24}\}|[^\W_]+|[^\w\s]+", re.UNICODE)
REACTIONS = {
    "missed": re.compile(r"\b(?:пропуст\w*|проморга\w*|прозев\w*|не\s+(?:замет\w*|увид\w*|прочит\w*|услыш\w*|понял\w*|поняла))\b"),
    "hidden": re.compile(r"\b(?:скрыт\w*|шифр\w*|зашифр\w*|намек\w*|намёк\w*|шепнул\w*|шепот\w*)\b"),
    "earlier": re.compile(r"\b(?:пров\w*|чек\w*|ком\w*|серж\w*)\b.{0,50}\b(?:был\w*|дав\w*|дал\w*|сказ\w*|писал\w*|кричал\w*|орал\w*)\b|\b(?:был\w*|дав\w*|дал\w*|сказ\w*|писал\w*)\b.{0,50}\b(?:пров\w*|чек\w*)\b"),
    "revision": re.compile(r"\b(?:откат\w*|лже\w*|пошут\w*|шутил\w*|соврал\w*|наврал\w*|передумал\w*|перепутал\w*|ошиб\w*|обманул\w*)\b"),
    "clarification": re.compile(r"\b(?:какая|какие|кого|где|когда|почему|что за|чья|чь[еи])\b.{0,40}\b(?:пров\w*|чек\w*|провер\w*|мороз\w*)\b"),
}
WINDOWS = (3, 5, 7, 10, 15, 20, 30, 60)


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().replace("ё", "е").split())


def role_group(role):
    if role in POLICE:
        return "police"
    if role in {"doctor", "boss"}:
        return role
    return "other"


def phase_group(phase):
    return phase if phase in {"prepare", "day", "boss", "commissioner", "night"} else "other"


def size_bucket(delta):
    if delta is None or delta < 0:
        return "unknown"
    return next((str(window) for window in WINDOWS if delta <= window), ">60")


def form(text, targets):
    return ("address:" if targets else "plain:") + (
        "empty" if not text else "symbol" if not any(char.isalnum() for char in text)
        else "single" if len(text.split()) == 1 else "short" if len(text.split()) <= 3 else "long")


def make_features(text, names):
    parts = TOKEN.findall(text)
    tokens = [part if part not in names else "[nick]" for part in parts if len(part) <= 24]
    found = {("word", part) for part in tokens}
    # Pairs from all utterances, with nicknames masked; long rare proper
    # nouns would otherwise dominate the tail of the vocabulary.
    found.update(("pair", first + " " + second) for first, second in zip(tokens, tokens[1:])
                 if len(first) <= 12 and len(second) <= 12)
    if 0 < len(text) <= 24 and len(parts) <= 4:
        found.add(("short", " ".join(tokens)))
    if 0 < len(text) <= 10:
        padded = "^" + text + "$"
        found.update(("char3", padded[i:i+3]) for i in range(len(padded)-2))
    return found


def add_example(samples, key, gid, index, details, limit=24):
    value = int.from_bytes(rank(202612201833, gid, f"{key}/{index}")[:8], "big")
    bucket = samples[key]
    if len(bucket) == limit and value >= max(item[0] for item in bucket):
        return
    bucket.append((value, {"game_id": gid, "idx": index, **details}))
    bucket.sort(key=lambda item: item[0])
    del bucket[limit:]


def row_excerpt(row):
    return dict(zip(("idx", "kind", "at", "clock", "phase", "actor", "target", "text"),
                    row[:8]))


def recent_delta(now, then):
    return now - then if now is not None and then is not None and now >= then else None


def timing_layers(rows, year, street, counters):
    """Same-phase, same-street, same-year, same local chat-activity strata."""
    at_by_index = {row[0]: row[2] for row in rows}
    kind_by_index = {row[0]: (row[8] if row[1] == "phase" else row[1]) for row in rows}
    boss = [row[0] for row in rows if row[1] == "phase" and row[8] == "boss" and row[2] is not None]
    chat_times = sorted(row[2] for row in rows if row[1] == "chat" and row[2] is not None)
    for row in rows:
        idx, kind, at, _, phase, actor, target, _, _, role, prev, following, checked, age = row
        if kind not in {"chat", "whisper"} or at is None or not phase or phase == "prepare":
            continue
        if kind == "whisper" and (not actor or not target or actor.casefold() == target.casefold()):
            continue
        activity = bisect_right(chat_times, at+15) - bisect_left(chat_times, at-15)
        active = "0-3" if activity <= 3 else "4-10" if activity <= 10 else "11+"
        layer = (year, street, phase_group(phase), active)
        after = recent_delta(at, at_by_index.get(prev))
        before = recent_delta(at_by_index.get(following), at)
        role_police = role in POLICE
        same_target = (bool(checked) and checked.casefold() == target.casefold() and age is not None and age <= 30)
        measurements = [
            ("after", kind_by_index.get(prev, "unknown"), size_bucket(after)),
            ("before", kind_by_index.get(following, "unknown"), size_bucket(before)),
        ]
        if after is not None and before is not None and min(after, before) > 30:
            measurements.append(("background", "far_both", ">30"))
        pointer = bisect_right(boss, idx)
        if pointer:
            measurements.append(("after_boss", "boss", size_bucket(recent_delta(at, at_by_index[boss[pointer-1]]))))
        if pointer < len(boss):
            measurements.append(("before_boss", "boss", size_bucket(recent_delta(at_by_index[boss[pointer]], at))))
        for direction, boundary, interval in measurements:
            stats = counters[(layer, direction, boundary, interval)]
            stats[0 if kind == "chat" else 1] += 1
            if kind == "whisper":
                stats[2] += role_police
                stats[3] += role_police and same_target


def summarize_timing(counters):
    aggregate = defaultdict(lambda: [0]*8)
    per_year = defaultdict(lambda: [0]*4)
    matched = defaultdict(lambda: [0.0]*6)
    for (layer, direction, boundary, interval), values in counters.items():
        key = (direction, boundary, interval)
        for i, count in enumerate(values):
            aggregate[key][i] += count
            per_year[(layer[0], *key)][i] += count
        background = counters.get((layer, "background", "far_both", ">30"), [0]*4)
        chats, whispers, police, checked = values
        if background[0] and background[1]:
            matched[key][0] += chats
            matched[key][1] += whispers
            matched[key][2] += police
            matched[key][3] += chats * background[1] / background[0]
            matched[key][4] += whispers * background[2] / background[1]
            matched[key][5] += 1
    result = []
    for key, counts in sorted(aggregate.items()):
        m = matched[key]
        result.append(dict(zip(("direction", "boundary", "seconds_le"), key),
                           chats=counts[0], whispers=counts[1], final_police=counts[2],
                           recent_same_target=counts[3], matched_chats=int(m[0]),
                           matched_whispers=int(m[1]), matched_police=int(m[2]),
                           expected_background_whispers=round(m[3], 2),
                           expected_background_police=round(m[4], 2), matched_strata=int(m[5])))
    years = [dict(zip(("year", "direction", "boundary", "seconds_le"), key),
                  chats=v[0], whispers=v[1], final_police=v[2], recent_same_target=v[3])
             for key, v in sorted(per_year.items())]
    return {"by_window": result, "by_year": years,
            "note": "All eligible chat and whisper rows; background farther than 30s from both adjacent observed boundaries. Expected counts standardize by year, street, observed phase and local chat activity +/-15s. Distances to future boundaries and final roles are offline only."}


def analyze_game(gid, rows, year, street, frequency, populations, sequences, proxy, examples, reactions, timing):
    names = {normalize(row[5]) for row in rows if row[5]}
    names.update(normalize(row[6]) for row in rows if row[6])
    names = {name for name in names if name and " " not in name}
    features_by_layer = defaultdict(set)
    sequences_seen, shapes_seen, reactions_seen, proxy_seen = set(), set(), set(), set()
    history = deque(maxlen=12)
    last_chat = {}
    for row in rows:
        idx, kind, at, _, phase, actor, _, text, _, role, _, _, checked, age = row
        if kind != "chat":
            if kind in {"phase", "close", "jail", "death", "whisper", "turn"}:
                history.append(row)
            continue
        phase = phase_group(phase)
        group = role_group(role)
        targets = tuple(normalize(name) for name in ADDRESS.findall(text))
        body = normalize(ADDRESS.sub(" ", text))
        layer = (phase, group)
        features_by_layer[layer].update(make_features(body, names))
        if not body and targets:
            features_by_layer[layer].add(("short", "[address-only]"))
        shape = form(body, targets)
        shapes_seen.add((phase, group, shape))
        sender = normalize(actor)
        old = last_chat.get(sender)
        if old is not None and recent_delta(at, old[0]) is not None and at - old[0] <= 20:
            sequence = old[1] + " -> " + shape
            sequences_seen.add((phase, group, sequence))
            if (old[1].endswith("empty") or shape.endswith("single") or shape.endswith("symbol")):
                add_example(examples, "sequence/" + group + "/" + sequence, gid, idx,
                            {"prior": old[2], "current": row_excerpt(row)}, limit=3)
        last_chat[sender] = (at, shape, row_excerpt(row))
        if checked and age is not None and age <= 30 and normalize(checked) in targets and role in POLICE:
            key = (phase, body[:100] or "[address-only]")
            proxy_seen.add(key)
            add_example(examples, "archived-target/" + key[1], gid, idx,
                        {"current": row_excerpt(row), "context": [row_excerpt(r) for r in history],
                         "hidden_check_age": age, "offline_target": checked}, limit=3)
        for name, pattern in REACTIONS.items():
            if not pattern.search(body):
                continue
            reactions_seen.add((name, year))
            addressed_prior = [last_chat[target][2] for target in targets if target in last_chat and target != sender]
            add_example(examples, "reaction/" + name, gid, idx,
                        {"current": row_excerpt(row), "context": [row_excerpt(r) for r in history],
                         "addressed_prior": addressed_prior}, limit=35)
        history.append(row)
    for (phase, group), features in features_by_layer.items():
        populations[(phase, group)] += 1
        frequency.update((phase, group, kind, value) for kind, value in features)
    sequences.update(sequences_seen)
    sequences.update((phase, group, "single/" + shape) for phase, group, shape in shapes_seen)
    proxy.update(proxy_seen)
    reactions.update(reactions_seen)
    timing_layers(rows, year, street, timing)


def lexical_report(frequency, populations):
    ranked = defaultdict(list)
    for (phase, group, kind, feature), count in frequency.items():
        if group == "other" or count < (8 if group == "police" else 5):
            continue
        reference = frequency.get((phase, "other", kind, feature), 0)
        n, m = populations[(phase, group)], populations[(phase, "other")]
        if not n or not m:
            continue
        expected = n * (reference + 0.5) / (m + 1)
        lift = (count + 0.5) / (expected + 0.5)
        score = math.log2(max(lift, 1)) * math.sqrt(count)
        ranked[(phase, group, kind)].append((score, feature, count, reference, round(lift, 3)))
    report = {}
    for key, values in ranked.items():
        top = sorted(values, reverse=True)[:60]
        frequent = sorted(values, key=lambda row: (-row[2], row[1]))[:30]
        report["/".join(key)] = {
            "contrast": [{"feature": x[1], "role_games": x[2], "other_games": x[3], "lift": x[4]} for x in top],
            "common": [{"feature": x[1], "role_games": x[2], "other_games": x[3], "lift": x[4]} for x in frequent],
        }
    return report


def mine(db_path, out):
    started = time.monotonic()
    frequency, populations, sequences, proxy, reactions = (Counter() for _ in range(5))
    examples = defaultdict(list)
    timing = defaultdict(timing_cell)
    checkpoint = out.with_suffix(".checkpoint")
    script_hash = file_hash(Path(__file__))
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        if metadata["partition"] != "public-work":
            raise ValueError("This research script must never use sealed control data")
        games = {gid: (day[:4], street) for gid, day, street in db.execute("SELECT id,day,street FROM games")}
        rows_total, chats_total, last_gid, processed = 0, 0, 0, 0
        if checkpoint.exists():
            with checkpoint.open("rb") as file:
                cached = pickle.load(file)
            if cached[:2] != (metadata, script_hash):
                raise ValueError("Mining checkpoint belongs to a different index or script")
            (frequency, populations, sequences, proxy, reactions, examples, timing,
             rows_total, chats_total, last_gid, processed) = cached[2:]
            print(f"Resuming after {processed} games (game {last_gid})", flush=True)
        cursor = db.execute("""SELECT game_id,idx,kind,at,clock,phase,actor,target,text,reason,final_role_proxy,
                               previous_boundary,next_boundary,hidden_check_target_proxy,hidden_check_age
                               FROM events WHERE game_id>? ORDER BY game_id,idx""", (last_gid,))
        for count, (gid, stream) in enumerate(groupby(cursor, key=lambda row: row[0]), processed+1):
            rows = [row[1:] for row in stream]
            rows_total += len(rows)
            chats_total += sum(row[1] == "chat" for row in rows)
            analyze_game(gid, rows, *games[gid], frequency, populations, sequences, proxy, examples, reactions, timing)
            if count % 10000 == 0:
                print(f"Mined {count}/{len(games)} games, {chats_total} chats, {len(frequency)} distinct feature cells in {time.monotonic()-started:.0f}s", flush=True)
            if count % 30000 == 0:
                temporary = checkpoint.with_suffix(".checkpoint.tmp")
                with temporary.open("wb") as file:
                    pickle.dump((metadata, script_hash, frequency, populations, sequences, proxy, reactions,
                                 examples, timing, rows_total, chats_total, gid, count), file, protocol=5)
                temporary.replace(checkpoint)
            processed = count
        if processed != len(games) or (rows_total, chats_total) != db.execute(
                "SELECT sum(public_rows),sum(chats) FROM games").fetchone():
            raise ValueError("Mining did not account for every indexed work-set chat and public row")
    top_proxy = proxy.most_common(1600)
    retained_bodies = {body for (_, body), _ in top_proxy}
    result = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "metadata": metadata, "mine_script_sha256": script_hash,
        "games": len(games), "rows": rows_total, "chats": chats_total,
        "role_phase_game_counts": {"/".join(key): value for key, value in populations.items()},
        "feature_cells": len(frequency), "lexical": lexical_report(frequency, populations),
        "sequences": [{"phase": key[0], "role_group": key[1], "sequence": key[2], "games": count}
                      for key, count in sequences.most_common()],
        "archived_target_short_phrases": [{"phase": key[0], "body": key[1], "games": count}
                                          for key, count in top_proxy],
        "reaction_games_by_year": {"/".join(key): value for key, value in reactions.items()},
        "examples": {key: [item[1] for item in values] for key, values in examples.items()
                     if not key.startswith("archived-target/") or key.split("/", 1)[1] in retained_bodies},
        "timing": summarize_timing(timing),
        "elapsed_seconds": round(time.monotonic()-started, 2),
    }
    write_json(out, result)
    if checkpoint.exists():
        checkpoint.unlink()
    print(f"Finished {len(games)} games, {chats_total} chats, {rows_total} public rows", flush=True)


def timing_cell():
    return [0, 0, 0, 0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=RUN / "public-work.sqlite3")
    parser.add_argument("--out", type=Path, default=RUN / "independent-mining.json")
    args = parser.parse_args()
    mine(args.db, args.out)


if __name__ == "__main__":
    main()
