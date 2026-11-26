from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from difflib import SequenceMatcher
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from time import perf_counter

from log_corpus import DEFAULT_CORPUS, ROOT, log_path

sys.path.insert(0, str(ROOT / "source"))
from core.freeze import FreezeTracker, analyze_freeze, build_freeze_timeline
from core.log_parser import SERVER_ZONE
from core.parser import LogPageParser


RESULTS = {0: "stopped", 1: "draw", 2: "law", 3: "mafia", 4: "maniac", 5: "yakuza"}
RARE = {"auto_night", "auto_omon", "day_omon", "night_omon", "automatic_jail", "acquittal", "role_change", "freeze_failed", "immunity", "thaw", "timeout", "saved", "duration"}


def _matches(item, fields):
    for name, expected in fields.items():
        if name == "contains":
            if expected.casefold() not in item.text.casefold():
                return False
        elif getattr(item, name) != expected:
            return False
    return True


def _cases(log, case):
    failures = []
    for name, expected in case.get("fields", {}).items():
        actual = len(log.players) if name == "player_count" else getattr(log, name)
        if actual != expected:
            failures.append(f"{name}: expected {expected!r}, got {actual!r}")
    for check in case.get("counts", []):
        items = log.phases if check.get("phase") else log.events
        found = sum(_matches(item, check["match"]) for item in items)
        if found != check["count"]:
            failures.append(f"{check['match']}: expected {check['count']}, got {found}")
    for check in case.get("freezes", []):
        event = next((event for event in log.events if _matches(event, check["after"])), None)
        if event is None:
            failures.append(f"missing freeze checkpoint {check['after']}")
            continue
        assessment = analyze_freeze(log, event.index + 1, public_only=check.get("public_only", False))
        for field in ("confirmed", "possible", "eliminated"):
            if field in check:
                names = [player.name for player in getattr(assessment, field)]
                if names != check[field]:
                    failures.append(f"{event.clock} {field}: expected {check[field]}, got {names}")
        if "last_chat" in check:
            actual = {player.name: player.last_chat for player in assessment.eliminated}
            if actual != check["last_chat"]:
                failures.append(f"{event.clock} last chat: expected {check['last_chat']}, got {actual}")
    timelines = {}
    for check in case.get("find_freeze", []):
        public_only = check.get("public_only", False)
        if public_only not in timelines:
            timelines[public_only] = build_freeze_timeline(log, public_only=public_only)
        number = check["turn"]
        turn = next((
            turn for turn in timelines[public_only].turns
            if turn.first <= number <= turn.last and turn.kind == check.get("kind", "day")
        ), None)
        if turn is None:
            failures.append(f"FindFreeze turn {number}: missing snapshot")
            continue
        assessment = turn.view.assessment
        actual = {
            "status": turn.view.status,
            "at_boss_death": turn.view.at_boss_death,
            "role": assessment.role,
            "no_freeze": assessment.no_freeze,
            "confirmed": [p.name for p in assessment.confirmed if p.confirmed],
            "confirmed_eliminated": [p.name for p in assessment.eliminated if p.confirmed],
            "possible": [p.name for p in assessment.possible],
        }
        for name, value in check.items():
            if name in actual and actual[name] != value:
                failures.append(f"FindFreeze turn {number} {name}: expected {value!r}, got {actual[name]!r}")
    return failures


def _freeze_replay(log):
    archived, public = FreezeTracker(log), FreezeTracker(log)
    pictured = {player.name: player.role for player in log.picture_players}
    comparisons = set()
    comparable = set()
    incomplete = set()
    disagreements = []
    freeze_examples = []
    observed = {event.index for event in log.events if event.kind == "phase" and "boss" in event.roles}
    for event in log.events:
        previous_archived, previous_public = archived.window, public.window
        if event.kind == "timeout" and previous_archived and event.target in previous_archived.targets.values():
            freeze_examples.append(("timeout_in_freeze", event.turn, event.clock))
        archived.consume(event)
        if event.night_detail:
            continue
        public.consume(event)
        # The departure view uses evidence strictly before the release second.
        if public.departure:
            truth, window = previous_archived, previous_public
            prediction = public.departure.assessment
        else:
            truth, window = archived.window, public.window
            if window is None or not window.ended:
                continue
            prediction = public.assessment()
        if not truth or not window or truth.opening.index != window.opening.index or not truth.ended:
            continue
        episode = truth.opening.index
        targets = set(truth.targets.values())
        if truth.unresolved_target or not log.complete:
            incomplete.add((episode, "unresolved target" if truth.unresolved_target else "incomplete log"))
            continue
        if not (targets or truth.failed):
            elapsed = truth.evidence_after - truth.opening.at if truth.evidence_after is not None and truth.opening.at is not None else None
            if truth.interrupted or truth.unreliable or elapsed not in {58, 59, 60}:
                incomplete.add((episode, "unverified outcome"))
                continue
        comparable.add(episode)
        names = tuple(player.name for player in (*prediction.confirmed, *prediction.eliminated) if player.confirmed)
        actual = tuple(sorted(targets))
        checks = []
        if names:
            checks.append(("nick", names, actual, set(names) <= targets))
        if prediction.role:
            roles = {truth.roles.get(name) or pictured.get(name, "") for name in targets}
            if "" in roles:
                incomplete.add((episode, "unresolved role"))
            else:
                checks.append(("role", prediction.role, tuple(sorted(roles)), prediction.role in roles))
        if prediction.no_freeze or prediction.has_freeze:
            checks.append(("presence", prediction.has_freeze, bool(targets), prediction.has_freeze == bool(targets)))
        for category, predicted, recorded, match in checks:
            key = episode, category, predicted, recorded
            if key in comparisons:
                continue
            comparisons.add(key)
            if not match:
                opening = truth.opening
                disagreements.append(f"turn {opening.turn} boss {opening.clock}, at {event.clock}: {category} {predicted!r} versus {recorded!r}")
    unverified = observed - comparable - {episode for episode, _ in incomplete}
    incomplete.update((episode, "interrupted or missing transition") for episode in unverified)
    counts = Counter(category for _, category, _, _ in comparisons)
    counts["observed_windows"] = len(observed)
    counts["comparable_windows"] = len(comparable)
    return archived.assessment(), counts, Counter(reason for _, reason in incomplete), disagreements, freeze_examples


def _verify(task):
    root, row, case = task
    game_id, day, street, constructor, total_players, result, digest = row
    began = perf_counter()
    try:
        data = gzip.decompress(log_path(root, game_id).read_bytes())
        if sha256(data).hexdigest() != digest:
            raise ValueError("SHA-256 mismatch")
        log = LogPageParser.parse(data, compare_summary=True)
        if log.game_id != str(game_id):
            raise ValueError(f"HTML game ID {log.game_id} differs from manifest")
    except (OSError, EOFError, ValueError) as error:
        return {"id": game_id, "error": str(error)}

    if not log.is_over:
        return {"id": game_id, "error": "archive response has no game end"}
    assessment, compared_freezes, incomparable_freezes, freeze_disagreements, freeze_examples = _freeze_replay(log)
    counts = Counter(event.kind for event in log.events)
    diagnostics = Counter(reason for _, reason in log.diagnostics)
    if not log.complete:
        diagnostics["incomplete_transcript"] += 1
    if not log.outcome:
        diagnostics["no_outcome_text"] += 1
    if result in RESULTS and log.outcome != RESULTS[result]:
        diagnostics[f"outcome_vs_index/{RESULTS[result]}/{log.outcome or 'unknown'}"] += 1
    if street and log.street_code != street:
        diagnostics["street_differs_from_index"] += 1
    if constructor is not None and log.constructor != bool(constructor):
        diagnostics["constructor_differs_from_index"] += 1
    if total_players is not None and len(log.players) != total_players:
        diagnostics["roster_size_differs_from_index"] += 1
    if log.ended_at and day and log.ended_at.date().isoformat() != day:
        diagnostics["date_differs_from_index"] += 1
    unresolved = Counter(event.kind for event in log.events if event.unresolved)
    unresolved_examples = [(event.kind, event.turn, event.clock, event.text, event.unresolved) for event in log.events if event.unresolved]
    unknown = Counter(event.text for event in log.events if event.kind == "unknown_system")
    examples = [(event.kind, event.turn, event.clock) for event in log.events if event.kind in RARE]
    examples.extend((f"duration_{event.value}", event.turn, event.clock) for event in log.events if event.kind == "duration")
    examples.extend(freeze_examples)
    auto_nights = {event.turn for event in log.events if event.kind == "auto_night"}
    examples.extend(("night_omon_without_auto_night", event.turn, event.clock) for event in log.events if event.kind == "night_omon" and event.effective and event.turn not in auto_nights)
    examples.extend(("inferred_day", phase.turn, "") for phase in log.phases if phase.name == "day" and not phase.observed)
    examples.extend(("duplicate_death", event.turn, event.clock) for event in log.events if event.kind == "death" and not event.effective)
    examples.extend(("eliminated_candidate", 0, player.last_chat) for player in assessment.eliminated)
    timing = Counter()
    for index, phase in enumerate(log.phases):
        if phase.opened_at is not None and phase.closed_at is not None and phase.observed:
            timing[(log.duration_seconds, phase.name, phase.closed_at - phase.opened_at)] += 1
        if phase.closed_at is not None and phase.applied_at is not None:
            timing[(log.duration_seconds, "transition", phase.applied_at - phase.closed_at)] += 1
        if phase.closed_at is None and phase.opened_at is not None and phase.observed and index + 1 < len(log.phases):
            following = log.phases[index + 1]
            if following.observed and following.opened_at is not None:
                timing[(log.duration_seconds, f"{phase.name}_until_next", following.opened_at - phase.opened_at)] += 1
    return {
        "id": game_id,
        "day": day,
        "street": log.street_code or street or "unknown",
        "constructor": log.constructor,
        "counts": counts,
        "diagnostics": diagnostics,
        "unresolved": unresolved,
        "unresolved_examples": unresolved_examples,
        "unknown": unknown,
        "examples": examples,
        "duration": log.duration_seconds,
        "explicit_duration": log.duration_explicit,
        "cases": _cases(log, case),
        "compared_freezes": compared_freezes,
        "incomparable_freezes": incomparable_freezes,
        "freeze_disagreements": freeze_disagreements,
        "timing": timing,
        "ms": 1000 * (perf_counter() - began),
    }


def _saved_results(args):
    db_path = (args.corpus / "manifest.sqlite3").resolve()
    case_map = json.loads(args.cases.read_text(encoding="utf-8")) if args.cases.is_file() else {}
    with sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True) as db:
        db.execute("BEGIN")
        status = dict(db.execute("SELECT status, count(*) FROM logs GROUP BY status"))
        day_status = dict(db.execute("SELECT status, count(*) FROM days GROUP BY status"))
        download_errors = [{"id": gid, "status": state, "error": message} for gid, state, message in db.execute("SELECT id,status,error FROM logs WHERE status IN ('unavailable','retry') ORDER BY id")]
        index_errors = [{"day": day, "error": message} for day, message in db.execute("SELECT day,error FROM days WHERE status='retry' ORDER BY day")]
        rows = db.execute("SELECT id,day,street,constructor,players,result,sha256 FROM logs WHERE status='saved' ORDER BY id").fetchall()
    if baseline := getattr(args, "baseline", None):
        reference = json.loads(baseline.read_text(encoding="utf-8"))
        cutoff = datetime.fromisoformat(reference["snapshot_at"]).timestamp()
        rows = [row for row in rows if log_path(args.corpus, row[0]).stat().st_mtime <= cutoff]
        if len(rows) != reference["checked"]:
            raise ValueError(f"baseline has {reference['checked']} logs but {len(rows)} match its timestamp")
    if args.ids:
        wanted = set(args.ids)
        rows = [row for row in rows if row[0] in wanted]
    else:
        wanted = set(map(int, case_map))
    missing = sorted(wanted - {row[0] for row in rows})
    tasks = ((args.corpus, row, case_map.get(str(row[0]), {})) for row in rows)
    return (status, day_status, missing, tasks, download_errors, index_errors)


def _compare_snapshots(root):
    reports = []
    for before_path in sorted(root.glob("*-live.html.gz")):
        game_id = before_path.name.split("-", 1)[0]
        after_path = root / f"{game_id}-finished.html.gz"
        if not after_path.is_file():
            continue
        live, final = (LogPageParser.parse(gzip.decompress(path.read_bytes())) for path in (before_path, after_path))
        if live.game_id != final.game_id or live.is_over or not final.is_over:
            reports.append({"id": game_id, "error": "snapshot states do not match one live and one finished game"})
            continue
        def keys(log):
            return [(e.kind, e.clock, e.text, e.actor, e.target) for e in log.events]
        matcher = SequenceMatcher(a=keys(live), b=keys(final), autojunk=False)
        last_shared = max((match.b + match.size for match in matcher.get_matching_blocks() if match.size), default=0)
        inserted = []
        for operation, _, _, begin, end in matcher.get_opcodes():
            if operation in ("insert", "replace"):
                inserted.extend({"turn": e.turn, "clock": e.clock, "kind": e.kind} for e in final.events[begin:min(end, last_shared)] if e.night_detail)
        reports.append({"id": game_id, "live_events": len(live.events), "final_events": len(final.events), "inserted_night_actions": inserted})
    return reports


def check(args):
    if args.jobs < 1:
        raise ValueError("jobs must be positive")
    began = perf_counter()
    snapshot_at = datetime.now(SERVER_ZONE)
    status, day_status, missing, tasks, download_errors, index_errors = _saved_results(args)
    timings, failures = [], []
    counts, diagnostics, coverage, durations, phase_timing = (Counter() for _ in range(5))
    unknown, unknown_example, examples = Counter(), {}, defaultdict(list)
    unresolved = Counter()
    unresolved_examples = defaultdict(list)
    diagnostic_examples = defaultdict(list)
    compared_freezes = Counter()
    incomparable_freezes = []
    freeze_disagreements = []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for result in pool.map(_verify, tasks, chunksize=8):
            gid = result["id"]
            if "error" in result:
                failures.append((gid, result["error"]))
                continue
            timings.append(result["ms"])
            coverage[((result["day"] or "")[:4], result["street"], result["constructor"])] += 1
            durations[(result["duration"], result["explicit_duration"])] += 1
            counts.update(result["counts"])
            diagnostics.update(result["diagnostics"])
            unresolved.update(result["unresolved"])
            for kind, turn, clock, message, players in result["unresolved_examples"]:
                if len(unresolved_examples[kind]) < 12:
                    unresolved_examples[kind].append({"id": gid, "turn": turn, "clock": clock, "text": message, "players": players})
            for issue in result["diagnostics"]:
                if len(diagnostic_examples[issue]) < 8:
                    diagnostic_examples[issue].append(gid)
            unknown.update(result["unknown"])
            phase_timing.update(result["timing"])
            for text in result["unknown"]:
                unknown_example.setdefault(text, gid)
            for kind, turn, clock in result["examples"]:
                if len(examples[kind]) < 8:
                    examples[kind].append({"id": gid, "turn": turn, "clock": clock})
            if result["cases"]:
                failures.extend((gid, error) for error in result["cases"])
            compared_freezes.update(result["compared_freezes"])
            if result["incomparable_freezes"]:
                incomparable_freezes.append({"id": gid, "reasons": result["incomparable_freezes"]})
            freeze_disagreements.extend((gid, message) for message in result["freeze_disagreements"])
    timings.sort()
    elapsed = perf_counter() - began
    report = {
        "snapshot_at": snapshot_at.isoformat(timespec="seconds"),
        "days": day_status,
        "manifest": status,
        "checked": len(timings),
        "elapsed_seconds": round(elapsed, 2),
        "median_ms": round(timings[len(timings) // 2], 2) if timings else None,
        "p95_ms": round(timings[int(0.95 * (len(timings) - 1))], 2) if timings else None,
        "coverage": [{"year": year, "street": street, "constructor": constructor, "logs": n} for (year, street, constructor), n in sorted(coverage.items())],
        "events": counts,
        "diagnostics": diagnostics,
        "diagnostic_examples": diagnostic_examples,
        "unresolved_events": unresolved,
        "unresolved_examples": unresolved_examples,
        "durations": [{"seconds": seconds, "explicit": explicit, "logs": n} for (seconds, explicit), n in sorted(durations.items())],
        "phase_timing": [{"duration": duration, "phase": phase, "seconds": seconds, "observed": n} for (duration, phase, seconds), n in sorted(phase_timing.items())],
        "rare_examples": examples,
        "unknown_system_distinct": len(unknown),
        "unknown_system": [{"text": message, "occurrences": n, "example": unknown_example[message]} for message, n in unknown.most_common()],
        "snapshot_pairs": _compare_snapshots(args.corpus / "live"),
        "freeze_comparisons": sum(compared_freezes[kind] for kind in ("nick", "role", "presence")),
        "freeze_checks": compared_freezes,
        "freeze_incomplete_evidence": incomparable_freezes,
        "freeze_disagreements": freeze_disagreements,
        "missing_cases": missing,
        "failures": failures,
        "download_errors": download_errors,
        "index_errors": index_errors,
    }
    dest = args.report or args.corpus / "verification.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(dest)
    print(f"Verified {len(timings)} logs in {elapsed:.1f}s, {len(failures)} failures, {len(freeze_disagreements)} freeze disagreements, {len(missing)} missing IDs. {dest}")
    return int(not timings or bool(failures or missing or freeze_disagreements))


if __name__ == "__main__":
    parser = ArgumentParser(description="Verify saved HTML and FindFreeze against the archive.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--cases", type=Path, default=ROOT / "tests" / "log_cases.json")
    parser.add_argument("--baseline", type=Path, help="verify the saved files from this previous report")
    parser.add_argument("--ids", nargs="+", type=int)
    parser.add_argument("--jobs", type=int, default=4)
    arguments = parser.parse_args()
    if arguments.baseline and arguments.report is None:
        arguments.report = arguments.corpus / "findfreeze-verification.json"
    raise SystemExit(check(arguments))
