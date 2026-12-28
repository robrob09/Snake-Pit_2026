"""Count and sample independently selected expressions on the complete work set."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import time

from critical_research_data import ADDRESS, RUN, file_hash, rank, write_json
from mine_public_critical import normalize


def catalog(db_path, definitions, out):
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        if metadata["partition"] != "public-work":
            raise ValueError("No control data in discovery")
        specs = json.loads(definitions.read_text(encoding="utf-8"))
        patterns = [(spec, re.compile(spec["regex"], re.I)) for spec in specs]
        # A combined prefilter avoids checking every individual regular
        # expression on most ordinary chat messages.
        prefilter = re.compile("|".join("(?:" + spec["regex"] + ")" for spec in specs), re.I)
        game_meta = {gid: (day[:4], street) for gid, day, street in db.execute("SELECT id,day,street FROM games")}
        counts = defaultdict(Counter)
        unique = defaultdict(set)
        candidates = defaultdict(dict)
        began = time.monotonic()
        for gid, idx, phase, actor, text, role in db.execute(
                "SELECT game_id,idx,phase,actor,text,final_role_proxy FROM events WHERE kind='chat' ORDER BY game_id,idx"):
            plain = normalize(ADDRESS.sub(" ", text))
            if not prefilter.search(plain):
                continue
            year, street = game_meta[gid]
            for spec, pattern in patterns:
                if not pattern.search(plain):
                    continue
                key = spec["id"]
                if spec.get("address") and not ADDRESS.search(text):
                    continue
                counts[key]["messages"] += 1
                counts[key]["year/" + year] += 1
                counts[key]["phase/" + (phase or "unknown")] += 1
                counts[key]["street/" + (street or "unknown")] += 1
                counts[key]["role_proxy/" + (role or "unknown")] += 1
                unique[key].add(gid)
                bucket = candidates[(key, year)]
                score = rank(202612201833, gid, f"{key}/{idx}")
                if gid in bucket and bucket[gid][0] <= score:
                    continue
                if len(bucket) >= 8 and gid not in bucket:
                    worst = max(bucket, key=lambda g: bucket[g][0])
                    if bucket[worst][0] <= score:
                        continue
                    del bucket[worst]
                bucket[gid] = (score, idx)
        result = []
        for spec, _ in patterns:
            key = spec["id"]
            games_per_year = Counter(game_meta[gid][0] for gid in unique[key])
            samples = []
            for (name, year), examples in sorted(candidates.items()):
                if name != key:
                    continue
                for gid, (_, idx) in sorted(examples.items()):
                    lines = db.execute("""SELECT idx,kind,clock,phase,actor,text FROM events
                        WHERE game_id=? AND idx BETWEEN ? AND ? ORDER BY idx""", (gid, max(0, idx-14), idx+10))
                    samples.append({"game_id": gid, "idx": idx, "year": year,
                                    "context": [dict(zip(("idx","kind","clock","phase","actor","text"), row)) for row in lines]})
            result.append({**spec, "games": len(unique[key]), "games_per_year": games_per_year,
                           "counts": counts[key], "samples": samples})
    write_json(out, {"metadata": metadata, "definitions_sha256": file_hash(definitions),
                     "catalog_script_sha256": file_hash(Path(__file__)),
                     "elapsed_seconds": round(time.monotonic()-began, 2), "patterns": result})
    for item in result:
        print(f"{item['id']}: {item['games']} games, {item['counts']['messages']} messages")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("definitions", type=Path)
    parser.add_argument("--db", type=Path, default=RUN / "public-work.sqlite3")
    parser.add_argument("--out", type=Path, default=RUN / "catalog-counts.json")
    args = parser.parse_args()
    catalog(args.db, args.definitions, args.out)
