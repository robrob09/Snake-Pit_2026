"""Show experimental information candidates from one archived game."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "AppData/critical-info/signals.sqlite3"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_id", type=int)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--context", action="store_true", help="include preceding public rows")
    args = parser.parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        game = db.execute("SELECT * FROM games WHERE id=?", (args.game_id,)).fetchone()
        if game is None:
            parser.error(f"game {args.game_id} is not in this index")
        rows = []
        for item in db.execute("SELECT * FROM signals WHERE game_id=? ORDER BY detected_index,source_index,id", (args.game_id,)):
            signal = dict(item)
            signal.pop("id")
            for name in ("targets", "result_cues"):
                signal[name] = json.loads(signal.pop(name + "_json"))
            context = json.loads(signal.pop("context_json"))
            if args.context:
                signal["context"] = context
            rows.append(signal)
        print(json.dumps({"game": dict(game), "signals": rows}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
