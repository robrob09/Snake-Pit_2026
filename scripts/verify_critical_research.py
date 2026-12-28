"""Verify the frozen research artifacts, selection and corpus indexes."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from critical_research_data import ARCHIVE, CORPUS, PARSER, ROOT, RUN, dataset_hash, file_hash, manifest_rows, rank, write_json


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def db_readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def check_hashes(directory, entries):
    for name, digest in entries.items():
        require(file_hash(directory / name) == digest, f"Frozen file changed: {name}")


def verify_algorithm_freeze(algorithm, labels):
    actual = file_hash(RUN / "algorithm-freeze.json")
    original_digest = labels["algorithm_freeze_sha256"]
    if actual == original_digest:
        return {"original_sha256": actual, "current_sha256": actual}
    fix = algorithm["presentation_fix"]
    original_path = RUN / fix["original_freeze"]
    original = read_json(original_path)
    require(file_hash(original_path) == fix["original_freeze_sha256"] == original_digest, "Original algorithm freeze changed")
    cli = "scripts/critical_alerts.py"
    require(fix["file"] == cli and original["frozen_utc"] == algorithm["frozen_utc"], "Unexpected freeze amendment")
    require(original["files"].keys() == algorithm["files"].keys() and
            {name for name, digest in original["files"].items() if algorithm["files"][name] != digest} == {cli},
            "Changes beyond the documented console serialization fix")
    require(file_hash(RUN / fix["original_cli"]) == fix["original_cli_sha256"] == original["files"][cli],
            "The archived console version changed")
    return {"original_sha256": original_digest, "current_sha256": actual, "presentation_fix": fix}


def verify_split(rows, split):
    """Use the recorded prior IDs; later research files cannot alter the selection."""
    previous = set(split["previous_ids"])
    require(len(previous) == len(split["previous_ids"]) and previous <= {row[0] for row in rows}, "Invalid prior IDs")
    require(len(rows) == len({row[1] for row in rows}), "Duplicate HTML hashes")
    eligible = [row for row in rows if row[0] not in previous]
    strata = defaultdict(list)
    for row in eligible:
        day = row[2]
        strata[f"{day[:4]}Q{(int(day[5:7])-1)//3+1}"].append(row)
    require(len(eligible) == split["eligible"], "Eligible population changed")
    require({key: len(members) for key, members in strata.items()} == split["core_strata_sizes"], "Strata changed")
    selected, used = defaultdict(list), set()

    def select(group, members, count, stratum):
        pool = [row for row in members if row[0] not in used]
        chosen = sorted(pool, key=lambda row: rank(split["seed"], row[0], group + stratum))[:count]
        require(len(chosen) == count, f"Insufficient games in {stratum}")
        for gid, digest, day, street, constructor, players, result, _ in chosen:
            selected[group].append({"game_id": gid, "sha256": digest, "day": day, "street": street,
                                    "constructor": constructor, "players": players, "result": result,
                                    "stratum": stratum, "pool_size": len(pool)})
            used.add(gid)

    for stratum, members in sorted(strata.items()):
        select("control", members, 2, stratum)
        select("reserve", members, 2, stratum)
        select("development", members, 1, stratum)
    for name, members in (
        ("ul4", [row for row in eligible if row[3] == "ul4"]),
        ("ul5", [row for row in eligible if row[3] == "ul5"]),
        ("constructor", [row for row in eligible if row[4]]),
        ("large", [row for row in eligible if (row[5] or 0) >= 15]),
    ):
        select("rare", members, 2, name)
    require(dict(selected) == split["partitions"], "Reconstructed selection differs from the frozen selection")
    return {name: len(members) for name, members in selected.items()}


def verify_prior_pilots(split):
    # Full-corpus indexes contain every archived game. Prior individual output
    # IDs were excluded by the frozen text scan; check the smaller pilot DBs too.
    directory = ROOT / "AppData/critical-info"
    paths = sorted(directory.glob("index-pilot*.sqlite3"))
    smoke = directory / "police-public-utterances-smoke.sqlite3"
    if smoke.exists():
        paths.append(smoke)
    groups = {name: {game["game_id"] for game in members} for name, members in split["partitions"].items()}
    result = {}
    for path in paths:
        with closing(db_readonly(path)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(games)")}
            id_column = "id" if "id" in columns else "game_id"
            ids = {int(row[0]) for row in db.execute(f"SELECT {id_column} FROM games")}
        intersections = {name: sorted(ids & members) for name, members in groups.items()}
        require(not intersections["control"] and not intersections["rare"], f"Prior pilot overlaps evaluation: {path.name}")
        result[path.name] = {"games": len(ids), "overlaps": intersections}
    return result


def verify_index(path, expected, metadata, table=None):
    with closing(db_readonly(path)) as db:
        actual_meta = dict(db.execute("SELECT key,value FROM metadata"))
        for key, value in metadata.items():
            require(actual_meta.get(key) == value, f"{path.name}: metadata mismatch on {key}")
        actual = dict(db.execute("SELECT id,sha256 FROM games"))
        require(actual == expected, f"{path.name}: game IDs or HTML hashes differ")
        status = db.execute("PRAGMA quick_check").fetchone()[0]
        require(status == "ok", f"{path.name}: {status}")
        result = {"games": len(actual), "integrity": status}
        if table:
            result[table] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        if table == "events":
            public_rows, chats, whispers = db.execute("SELECT sum(public_rows),sum(chats),sum(whispers) FROM games").fetchone()
            require(public_rows == result[table], f"{path.name}: public count mismatch")
            result.update(public_rows=public_rows, chats=chats, whispers=whispers)
        elif table == "signals":
            count, complete, finished, messages = db.execute(
                "SELECT sum(signals),sum(complete),sum(finished),sum(public_messages) FROM games"
            ).fetchone()
            require(count == result[table] and complete == finished == len(expected), f"{path.name}: signal or completion mismatch")
            result.update(public_messages=messages, levels=dict(db.execute("SELECT level,count(*) FROM signals GROUP BY level")))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='errors'").fetchone():
            require(db.execute("SELECT count(*) FROM errors").fetchone()[0] == 0, f"{path.name}: errors")
    return result


def run(out):
    split = read_json(RUN / "split.json")
    archive = read_json(RUN / "archive-verification.json")
    discovery = read_json(RUN / "discovery-freeze.json")
    algorithm = read_json(RUN / "algorithm-freeze.json")
    labels = read_json(RUN / "control-labels-freeze.json")
    final = read_json(RUN / "final-corpus-analysis.json")
    baseline = read_json(RUN / "baseline/corpus-analysis-updated.json")
    index = read_json(RUN / "public-index-report.json")
    paired = read_json(RUN / "paired-comparison.json")
    check_hashes(RUN, {name: digest for name, digest in discovery.items() if name != "frozen_utc"})
    check_hashes(ROOT, algorithm["files"])
    freeze_history = verify_algorithm_freeze(algorithm, labels)
    require(file_hash(RUN / "split.json") == labels["split_sha256"], "Split freeze changed")
    require(file_hash(ARCHIVE) == archive["archive_sha256"] and archive["live_manifest_equal"], "Archive changed")
    require(not archive["missing_or_failed_days"], "Missing day indexes")
    with closing(db_readonly(CORPUS / "manifest.sqlite3")) as manifest:
        rows = manifest_rows(manifest)
        day_status = dict(manifest.execute("SELECT status,count(*) FROM days GROUP BY status"))
        log_status = dict(manifest.execute("SELECT status,count(*) FROM logs GROUP BY status"))
    require(day_status == archive["day_status"] and log_status == archive["log_status"], "Manifest status changed")
    expected = {gid: digest for gid, digest, *_ in rows}
    dataset = dataset_hash(rows)
    require(all(report["dataset_sha256"] == dataset for report in (split, archive, final, baseline, index, paired)), "Dataset mismatch")
    require(len(expected) == archive["games"] and final["verified"] and not final["missing_ids"] and not final["errors"], "Full replay incomplete")
    sizes = verify_split(rows, split)
    prior_pilots = verify_prior_pilots(split)
    common = {"dataset_sha256": dataset, "parser_sha256": file_hash(PARSER)}
    archived = dict(common, archive_sha256=archive["archive_sha256"])
    terra_hash = file_hash(RUN / "baseline/critical_info.py")
    decision_hash = file_hash(ROOT / "source/core/critical_decisions.py")
    require(terra_hash == file_hash(ROOT / "source/core/critical_info.py"), "Terra source was changed")
    require(baseline["detector_sha256"] == terra_hash and final["detector_sha256"] == terra_hash
            and final["decision_sha256"] == decision_hash, "Report versions mismatch")
    sealed = {g["game_id"] for kind in ("control", "reserve", "rare") for g in split["partitions"][kind]}
    indexes = {}
    for name, population in (("public-work", expected.keys() - sealed), ("public-sealed", sealed)):
        indexes[name] = verify_index(RUN / f"{name}.sqlite3", {gid: expected[gid] for gid in population},
                                     dict(archived, split_sha256=labels["split_sha256"], partition=name), "events")
        require(all(indexes[name][key] == index[name][key] for key in ("games", "public_rows", "chats", "whispers")),
                f"Index report mismatch for {name}")
    indexes["baseline"] = verify_index(RUN / "baseline/signals.sqlite3", expected,
                                        dict(common, detector_sha256=terra_hash), "signals")
    indexes["final"] = verify_index(RUN / "final-signals.sqlite3", expected,
                                     dict(archived, detector_sha256=terra_hash, decision_sha256=decision_hash), "signals")
    require(indexes["baseline"]["public_messages"] == baseline["counts"]["public_messages"], "Terra public count mismatch")
    require(indexes["baseline"]["levels"] == {name: baseline["counts"][f"signal_level/{name}"] for name in ("high", "review")},
            "Terra signal count mismatch")
    for name in ("games", "public_messages", "signals"):
        require(indexes["final"][name] == final["counts"][name], f"Final count mismatch for {name}")
    require(indexes["final"]["levels"] == {name: final["counts"][name] for name in ("high", "review", "context")}, "Final level mismatch")
    require(final["counts"]["public_rows"] == sum(index[name]["public_rows"] for name in ("public-work", "public-sealed")), "Final public count mismatch")
    for partition, frozen in labels["partitions"].items():
        require(file_hash(RUN / frozen["file"]) == frozen["sha256"], f"Labels changed for {partition}")
        comparison = paired["partitions"][partition]
        for version, engine in (("terra", "baseline"), ("final", "candidate")):
            path = RUN / f"{partition}-{version}.json"
            require(file_hash(path) == comparison[f"{version}_report_sha256"], f"Report changed: {path.name}")
            report = read_json(path)
            require(report["labels_sha256"] == frozen["sha256"] and report["dataset_sha256"] == dataset
                    and report["engine"] == engine and report["games_reviewed"] == frozen["games"], f"Evaluation mismatch: {path.name}")
            require(report["versions"]["detector"] == terra_hash and (version == "terra" or
                    report["versions"]["decision_policy"] == decision_hash), f"Evaluation version mismatch: {path.name}")
            require(report["thresholds"]["all"]["counts"]["gold"] == frozen["gold"], f"Gold count mismatch: {path.name}")
    if "presentation_fix" in freeze_history:
        repeated = read_json(RUN / "evaluation-replay-after-cli-fix.json")["reports"]
        require(set(repeated) == {f"{part}-{version}.json" for part in ("control", "rare") for version in ("terra", "final")},
                "Missing comparison after the console fix")
        for name, metadata in repeated.items():
            old_path, new_path = RUN / name, RUN / "serialization-check" / name
            require(file_hash(old_path) == metadata["original_sha256"] and file_hash(new_path) == metadata["replayed_sha256"],
                    f"Repeated report changed: {name}")
            old, new = read_json(old_path), read_json(new_path)
            old.pop("profile_microseconds")
            new.pop("profile_microseconds")
            require(old == new and metadata["semantic_and_raw_output_equal"], f"Repeated evaluation differs: {name}")
        freeze_history["post_fix_evaluation_reports_equal"] = len(repeated)
    require(read_json(RUN / "catalog-terra-comparison-reproduced.json") == read_json(RUN / "catalog-terra-comparison.json"), "Catalog comparison reproduction differs")
    coverage = Counter((day[:4], street or "unknown") for _, _, day, street, *_ in rows)
    result = {"verified": True, "utc": datetime.now(timezone.utc).isoformat(), "dataset_sha256": dataset,
              "archive_sha256": archive["archive_sha256"], "partitions": sizes, "prior_excluded": len(split["previous_ids"]),
              "versions": {"parser": common["parser_sha256"], "terra": terra_hash, "candidate": decision_hash},
              "indexes": indexes, "manifest_days": day_status, "manifest_logs": log_status,
              "prior_pilot_indexes": prior_pilots,
              "coverage": [{"year": year, "street": street, "games": count} for (year, street), count in sorted(coverage.items())],
              "constructor_games": sum(bool(row[4]) for row in rows), "at_least_15_players": sum((row[5] or 0) >= 15 for row in rows),
              "frozen_discovery_files": len(discovery) - 1, "frozen_algorithm_files": len(algorithm["files"]),
              "algorithm_freeze_history": freeze_history,
              "frozen_evaluation_reports": 4, "catalog_reproduction_identical": True}
    write_json(out, result)
    print(json.dumps({"verified": True, "dataset_sha256": dataset, "partitions": sizes, "indexes": indexes}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=RUN / "final-verification.json")
    args = parser.parse_args()
    run(args.out)
