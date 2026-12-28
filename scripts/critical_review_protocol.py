"""Read whole public games and record/evaluate independent semantic labels."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from critical_research_data import RUN, ROOT, file_hash


def split():
    return json.loads((RUN / "split.json").read_text(encoding="utf-8"))


def review_db(partition):
    if partition != "development":
        frozen = RUN / "algorithm-freeze.json"
        if not frozen.exists():
            raise ValueError("Control is closed until the algorithm and protocol are frozen")
        metadata = json.loads(frozen.read_text(encoding="utf-8"))
        for path, digest in metadata["files"].items():
            if file_hash(ROOT / path) != digest:
                raise ValueError(f"Frozen file changed: {path}")
    path = RUN / ("public-work.sqlite3" if partition == "development" else "public-sealed.sqlite3")
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def list_games(partition):
    chosen = split()["partitions"][partition]
    with closing(review_db(partition)) as db:
        for game in sorted(chosen, key=lambda g: (g["stratum"], g["day"])):
            gid = game["game_id"]
            info = db.execute("SELECT public_rows,chats,whispers FROM games WHERE id=?", (gid,)).fetchone()
            print(f"{gid} {game['day']} {game['stratum']} {game['street']} {info}")


def timeline(partition, gids):
    selected = {game["game_id"]: game for game in split()["partitions"][partition]}
    with closing(review_db(partition)) as db:
        for gid in gids:
            if gid not in selected:
                raise ValueError(f"Game {gid} does not belong to {partition}")
            game = selected[gid]
            row_count, chats, whispers = db.execute("SELECT public_rows,chats,whispers FROM games WHERE id=?", (gid,)).fetchone()
            print(f"\n=== {gid} {game['day']} {game['street']} | rows={row_count} chat={chats} whisper={whispers} ===")
            for idx, kind, clock, actor, text in db.execute(
                    "SELECT idx,kind,clock,actor,text FROM events WHERE game_id=? ORDER BY idx", (gid,)):
                prefix = f"{idx:>4} {clock or '-----'}"
                if kind == "chat":
                    print(f"{prefix} [{actor}] {text}")
                else:
                    print(f"{prefix} {{{kind}}} {text}")
            print(f"=== END {gid} {row_count} ===")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for action in ("list", "timeline"):
        command = sub.add_parser(action)
        command.add_argument("partition", choices=("development", "control", "rare", "reserve"))
        if action == "timeline":
            command.add_argument("ids", type=int, nargs="+")
    args = parser.parse_args()
    if args.command == "list":
        list_games(args.partition)
    else:
        timeline(args.partition, args.ids)


if __name__ == "__main__":
    main()
