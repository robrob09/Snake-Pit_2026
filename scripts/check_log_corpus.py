from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from difflib import SequenceMatcher
from functools import lru_cache
import gzip
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import sqlite3
import sys
from time import perf_counter

from log_corpus import DEFAULT_CORPUS, ROOT, log_path
from selectolax.lexbor import LexborHTMLParser

sys.path.insert(0, str(ROOT / "source"))
from core.calc import TWILIGHT, calculate_day_lives
from core.finish_off import phase_duration, read_turn_phase
from core.freeze import BOSS_TIMEOUT_END, BOSS_TIMEOUT_START, FreezeTracker, _FreezeHistory, analyze_freeze, build_freeze_timeline
from core.log_parser import SERVER_ZONE
from core.parser import LogPageParser
from core.turn_closures import timeout_candidates
from core.turn_timing import turn_boundary


RESULTS = {0: "stopped", 1: "draw", 2: "law", 3: "mafia", 4: "maniac", 5: "yakuza"}
RARE = {"auto_night", "auto_omon", "day_omon", "night_omon", "automatic_jail", "acquittal", "role_change", "freeze_failed", "immunity", "thaw", "timeout", "saved", "duration"}
FREEZE_CHECKPOINTS = {"phase", "turn", "close", "death", "jail", "automatic_jail", "timeout", "exit", "thaw", "end"} | RARE
DAY_ACTIONS = {"vote", "day_hit"}
NIGHT_ACTIONS = {"attack", "night_hit", "check", "heal", "guard", "freeze", "freeze_failed", "lawyer", "hooligan"}
SHORT_ROWS = re.compile(r"<br\b[^>]*>", re.I)
HTML_TAG = re.compile(r"<[^>]+>")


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
            "absence_possible": assessment.absence_possible,
            "confirmed": [p.name for p in assessment.confirmed if p.confirmed],
            "confirmed_eliminated": [p.name for p in assessment.eliminated if p.confirmed],
            "possible": [p.name for p in assessment.possible],
            "eliminated": [p.name for p in assessment.eliminated],
        }
        for name, value in check.items():
            if name in actual and actual[name] != value:
                failures.append(f"FindFreeze turn {number} {name}: expected {value!r}, got {actual[name]!r}")
    return failures


@lru_cache(maxsize=1)
def _freeze_presenters():
    from ui.find_freeze_page import _summary
    from ui.language import Language

    return _summary, (Language("en"), Language("ru"))


def _check_freeze_text(view, players):
    summary, languages = _freeze_presenters()
    a = view.assessment
    exact = {p.name for p in a.confirmed}
    historical = {p.name for p in a.eliminated if p.confirmed}
    possible = {p.name for p in a.possible}
    possible_deaths = {p.name for p in a.eliminated if not p.confirmed and p.reason == "death"}
    possible.update(possible_deaths)
    if view.departure_snapshot:
        historical.update(exact)
        exact.clear()
    certain = exact | historical
    green = certain if len(certain) == 1 and not (
        possible or a.absence_possible or any(not player.confirmed for player in a.eliminated)
    ) else set()
    for language in languages:
        tr = language.text
        text, cards = summary(view, players, tr)
        if set(cards) != exact | possible | historical or any(f"[{name}]" not in text for name in cards):
            yield f"{language.code}: summary and cards disagree about who belongs in this turn"
        if {name for name, (state, _) in cards.items() if state == "confirmed"} != green:
            yield f"{language.code}: incorrect highlighted freeze"
        if {name for name, (state, _) in cards.items() if state == "historical"} != historical - green:
            yield f"{language.code}: a concluded freeze looks active"
        note = tr("may have died while frozen")
        if any(f"({note}) [{name}]" not in text or cards.get(name) != ("possible", note) for name in possible_deaths):
            yield f"{language.code}: a possible death is missing its qualification"
        if view.status != "uncertain" and tr("Boss may not have acted") in text:
            yield f"{language.code}: boss timing contradicts the summary"
        if view.status == "acted" and tr("No freeze this turn") in text:
            yield f"{language.code}: the summary denies an observed boss action"


def _public_freeze_transitions(log):
    # Derive the boundary from the parser's phase sequence, independently of
    # the detector's activity cutoff and the archive's hidden freeze action.
    return {
        after.open_index: boss.open_index
        for boss, after in zip(log.phases, log.phases[1:])
        if boss.name == "boss" and after.turn == boss.turn and after.observed
        and after.name in {"night", "commissioner", "yakuza", "lawyer"}
    }


def _shown_candidates(timeline, *, upcoming):
    if upcoming:
        view = timeline.upcoming.view if timeline.upcoming else None
    else:
        view = timeline.current
    if view is None:
        return set()
    a = view.assessment
    return {player.name for player in (*a.confirmed, *a.possible, *a.eliminated)}


def _freeze_replay(log, *, check_turns=False):
    archived, public = FreezeTracker(log), FreezeTracker(log)
    history = _FreezeHistory() if check_turns else None
    active_log = replace(log, state="active") if check_turns else None
    presentation = set()
    replay_checks = Counter()
    last_prediction = None
    pictured = {player.name: player.role for player in log.picture_players}
    comparisons = set()
    comparable = set()
    incomplete = set()
    disagreements = []
    freeze_examples = []
    observed = {event.index: event for event in log.events if event.kind == "phase" and "boss" in event.roles}
    transitions = _public_freeze_transitions(log) if check_turns else {}
    disordered = {index for index, reason in log.diagnostics if reason == "timestamp_out_of_order"}
    public_moves = {"chat", "whisper", "vote", "day_hit"}
    witnesses = {}
    impossible = set()
    transition = timeline = None
    for event in log.events:
        previous_archived, previous_public = archived.window, public.window
        if event.kind == "timeout" and previous_archived and event.target in previous_archived.targets.values():
            freeze_examples.append(("timeout_in_freeze", event.turn, event.clock))
        archived.consume(event)
        if event.night_detail:
            continue
        if history is None:
            public.consume(event)
        else:
            day = public.day
            vote_targets = previous_public.vote_targets if previous_public else None
            vote_excluded = len(previous_public.vote_excluded) if previous_public else 0
            history.consume(event, public)
            if previous_public is not None and event.kind in FREEZE_CHECKPOINTS:
                street = "twilight" if log.street_code == TWILIGHT else "vote"
                if previous_public.vote_targets is not None and previous_public.vote_targets != vote_targets:
                    replay_checks[f"closure/{street}/early"] += 1
                if len(previous_public.vote_excluded) > vote_excluded:
                    replay_checks[f"closure/{street}/timeout"] += 1
                    if day is not None:
                        ballots = Counter(action.target for action in day.actions.values())
                        uncast = len(day.players - day.actions.keys())
                        if day.could_close(ballots, uncast, twilight=log.street_code == TWILIGHT):
                            replay_checks[f"closure/{street}/timeout_with_majority"] += 1
                            freeze_examples.append(("timeout_with_majority", event.turn, event.clock))
        assessment = public.assessment()
        if event.index in transitions:
            transition = event
            witnesses.clear()
        window = public.window
        window_matches = (
            transition is not None and window is not None and window.opening.index == transitions[transition.index]
            and not (window.released or window.interrupted)
        )
        observed_activity = (
            window_matches and event.kind in public_moves and event.actor in public.alive
            and event.clock and transition.clock and event.at >= transition.at and event.index not in disordered
        )
        if observed_activity:
            witnesses.setdefault(event.actor, event.at)
            position = "same_second" if transition.at == event.at else event.phase
            replay_checks[f"activity/{position}/{event.kind}"] += 1
        changed = history is not None and (event.kind in FREEZE_CHECKPOINTS or assessment != last_prediction)
        if changed:
            timeline = history.timeline(active_log, public)
            last_prediction = assessment
        # Also check messages that did not trigger a refresh of the view.
        if (changed or observed_activity) and window_matches and witnesses:
            shown = _shown_candidates(timeline, upcoming=history.night_boss)
            for name in shown & witnesses.keys():
                departure = window.eliminated.get(name)
                key = transition.index, name
                if key not in impossible and (departure is None or departure.clock and witnesses[name] < departure.at):
                    disagreements.append(f"turn {event.turn} at {event.clock}: active player {name!r} in the displayed freeze candidates")
                    impossible.add(key)
        if changed:
            if event.kind == "turn" and (timeline.turns[-1].last != event.value or timeline.upcoming is not None):
                disagreements.append(f"turn {event.turn}: turn marker did not promote the current day")
            if upcoming := timeline.upcoming:
                replay_checks[f"upcoming/{timeline.night_status}"] += event.kind in FREEZE_CHECKPOINTS
                if upcoming.first != timeline.turns[-1].last + 1 or upcoming.view.status == "boss_turn":
                    disagreements.append(f"turn {event.turn} at {event.clock}: premature or misnumbered upcoming turn")
            views = (timeline.current, upcoming.view) if upcoming else (timeline.current,)
            if (
                previous_public is not None and public.window is previous_public
                and previous_public.opening.turn < event.turn and not history.night_boss
                and history.day_departure is None
            ):
                replay_checks["current_window"] += 1
                if timeline.current != public.view():
                    disagreements.append(f"turn {event.turn} at {event.clock}: the current freeze stopped updating before the next boss turn")
            for view in views:
                if view in presentation:
                    continue
                presentation.add(view)
                replay_checks[f"summary/{view.status}"] += 1
                disagreements.extend(f"turn {event.turn} at {event.clock}: {issue}" for issue in _check_freeze_text(view, log.players))
        # The departure view uses evidence strictly before the release second.
        if public.departure:
            truth, window = previous_archived, previous_public
            prediction = public.departure.assessment
        else:
            truth, window = archived.window, public.window
            if window is None or not window.ended:
                continue
            prediction = assessment
        if not truth or not window or truth.opening.index != window.opening.index or not truth.ended:
            continue
        episode = truth.opening.index
        targets = set(truth.targets.values())
        if truth.released:
            continue
        if truth.unresolved_target or not log.complete:
            incomplete.add((episode, "unresolved target" if truth.unresolved_target else "incomplete log"))
            continue
        if not (targets or truth.failed):
            elapsed = truth.evidence_after - truth.opening.at if truth.evidence_after is not None and truth.opening.at is not None else None
            if truth.interrupted or truth.unreliable or elapsed is None or not BOSS_TIMEOUT_START <= elapsed <= BOSS_TIMEOUT_END:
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
        if check_turns and not public.departure:
            alive_targets = targets & public.alive
            if alive_targets:
                kept = alive_targets & {p.name for p in (*prediction.confirmed, *prediction.possible)}
                checks.append(("candidate", tuple(sorted(kept)), tuple(sorted(alive_targets)), kept == alive_targets))
            deaths = {name for name in targets if name in window.eliminated and window.eliminated[name].kind == "death"}
            if deaths:
                kept = deaths & {p.name for p in prediction.eliminated}
                checks.append(("death", tuple(sorted(kept)), tuple(sorted(deaths)), kept == deaths))
        for category, predicted, recorded, match in checks:
            key = episode, category, predicted, recorded
            if key in comparisons:
                continue
            comparisons.add(key)
            if not match:
                opening = truth.opening
                disagreements.append(f"turn {opening.turn} boss {opening.clock}, at {event.clock}: {category} {predicted!r} versus {recorded!r}")
    unverified = observed.keys() - comparable - {episode for episode, _ in incomplete}
    incomplete.update((episode, "interrupted or missing transition") for episode in unverified)
    if history is not None:
        timeline = history.timeline(log, public)
        if timeline.turns and timeline.turns[-1].kind == "night_result":
            replay_checks["summary/night_result"] += 1
            disagreements.extend(f"night result: {issue}" for issue in _check_freeze_text(timeline.turns[-1].view, log.players))
    counts = Counter(category for _, category, _, _ in comparisons)
    counts.update(replay_checks)
    counts["observed_windows"] = len(observed)
    counts["comparable_windows"] = len(comparable)
    unknown_windows = [
        {"turn": event.turn, "clock": event.clock, "reason": reason}
        for index, reason in sorted(incomplete) if (event := observed.get(index)) is not None
    ]
    return archived.assessment(), counts, unknown_windows, disagreements, freeze_examples


def _short_log_damage(data):
    tree = LexborHTMLParser(data)
    short = tree.css_first("#log_short")
    if short is None:
        for heading in tree.css("h4"):
            if heading.text(strip=True).casefold() == "краткий лог игры":
                short = heading.parent.next
                while short is not None and (short.tag != "div" or "panel-body" not in short.attrs.get("class", "").split()):
                    short = short.next
                break
    if short is None:
        raise ValueError("short log missing")

    damage = Counter()
    for row in SHORT_ROWS.split(short.inner_html):
        text = " ".join(unescape(HTML_TAG.sub("", row)).split())
        _, marker, tail = text.partition("удар по репутации жителя города ")
        if marker:
            name, amount = tail.rsplit(" ", 1)
            damage[(name.casefold(), abs(int(amount.rstrip(".").replace("−", "-").replace("–", "-"))))] += 1
    return damage


def _verify_calc(data, log):
    rows = {player.name: player for player in calculate_day_lives(log)}
    if log.street_code != TWILIGHT:
        return Counter(skipped=1), ["Calc accepted a non-Twilight log"] if rows else []

    counts = Counter(twilight_logs=1)
    problems = []
    if set(rows) != set(log.players):
        problems.append("Calc roster differs from the declared participants")
    size = len(log.players)
    counts[f"roster/{size}"] += 1
    starting_hp = 20 if size < 9 else 25 if size < 12 else 30
    try:
        expected_hits = _short_log_damage(data)
    except ValueError as error:
        return counts, [f"cannot verify short log hits ({error})"]
    actual_hits = Counter((event.target.casefold(), abs(event.value)) for event in log.events if event.kind == "day_hit")
    if expected_hits != actual_hits:
        problems.append("day hits differ from the short log")
    counts["day_hits"] += expected_hits.total()
    totals = Counter()
    for (name, hit), count in expected_hits.items():
        totals[name] += hit * count

    promoted = any(event.kind == "role_change" and event.role == "sergeant" for event in log.events)
    for picture in log.picture_players:
        player = rows.get(picture.name)
        if player is None:
            problems.append(f"{picture.name} missing from Calc roster")
            continue
        counts[f"status/{player.status}"] += 1
        if player.role:
            counts[f"role/{player.role}"] += 1
        if player.status != picture.status:
            problems.append(f"{picture.name} status differs from picture ({player.status}/{picture.status})")
        if player.role != picture.role:
            if promoted and picture.role == "sergeant" and player.role == "commissioner":
                counts["promoted_sergeants"] += 1
            else:
                problems.append(f"{picture.name} role differs from picture ({player.role}/{picture.role})")
        expected_hp = max(0, starting_hp - totals[picture.name.casefold()]) if picture.status == "alive" else None
        if player.hp != expected_hp:
            problems.append(f"{picture.name} lives differ from the short log ({player.hp}/{expected_hp})")

    cumulative = Counter()
    for event in log.events:
        if event.kind == "day_hit":
            cumulative[event.target] += abs(event.value)
        elif event.kind == "jail" and event.reason == "reputation":
            counts["reputation_jails"] += 1
            if event.target in event.unresolved:
                counts["unresolved_reputation_jails"] += 1
                continue
            damage = cumulative[event.target]
            if size == 22 and damage == 30:
                counts["22_players_jailed_at_30"] += 1
            before_jail = replace(log, state="active", events=log.events[:event.index], picture_players=())
            player = next((row for row in calculate_day_lives(before_jail) if row.name == event.target), None)
            if damage < starting_hp or player is None or (player.hp, player.status) != (0, "pending_jail"):
                problems.append(f"incorrect lives before reputation jail of {event.target} at event {event.index}")
    return counts, problems


def _verify_turns(log):
    counts = Counter()
    problems = []
    numbered_days = {
        event.turn for event in log.events
        if event.turn > 0 and (event.kind == "auto_night" or event.kind == "phase" and event.reason == "day")
    }
    for public in (False, True):
        label = "public" if public else "archive"
        timeline = build_freeze_timeline(log, public_only=public)
        covered = set()
        last = 0
        for index, turn in enumerate(timeline.turns):
            counts[f"{label}/{turn.kind}"] += 1
            if turn.kind == "night_result":
                if index != len(timeline.turns) - 1 or turn.first < last or turn.last != turn.first:
                    problems.append(f"{label}: misplaced night result for turn {turn.first}")
                continue
            if not last < turn.first <= turn.last:
                problems.append(f"{label}: out-of-order interval {turn.first}–{turn.last}")
            last = turn.last
            covered.update(range(turn.first, turn.last + 1))
            if turn.last > turn.first:
                counts[f"{label}/merged"] += 1
        if missing := numbered_days - covered:
            problems.append(f"{label}: numbered days without a selectable turn: {sorted(missing)}")
    return counts, problems


def _verify_runtime(log):
    counts = Counter()
    problems = []
    if not log.complete:
        return counts, problems
    counts["logs"] += 1
    replay = replace(log, state="active")
    entries = list(timeout_candidates(log))
    rows = {(entry.turn, entry.name, entry.occurrence): entry for entry in entries}
    if len(rows) != len(entries):
        problems.append("duplicate timer candidate")
    occurrences = Counter()
    for phase, next_phase in zip(log.phases, (*log.phases[1:], None)):
        key = phase.turn, phase.name
        occurrences[key] += 1
        if phase.name == "prepare" or not phase.turn or not phase.observed:
            continue
        opening = log.events[phase.open_index]
        row = rows.pop((*key, occurrences[key]), None)
        active = read_turn_phase(replace(replay, events=log.events[:phase.open_index + 1]))
        expected = phase.name
        counts[f"finishoff/{expected}_opens"] += 1
        if active.name != expected:
            problems.append(f"FinishOff shows {active.name} at the opening of {phase.name} in turn {phase.turn}, row {opening.index}")
        boundary = turn_boundary(log, phase, next_phase)
        duration = phase_duration(log, phase.name)
        if boundary is not None and boundary.clock:
            late_actions = []
            if boundary.kind == "close":
                counts[f"finishoff/{phase.name}_closes"] += 1
                ended = read_turn_phase(replace(replay, events=log.events[:boundary.index + 1]))
                if ended.is_open:
                    problems.append(f"FinishOff kept voting open after the warning in turn {phase.turn}, row {boundary.index}")
                end = next_phase.open_index if next_phase else len(log.events)
                applied = phase.applied_index
                if applied is not None and boundary.index < applied < end:
                    end = applied
                moves = DAY_ACTIONS if phase.name == "day" else NIGHT_ACTIONS
                late_actions = [
                    event for event in log.events[boundary.index + 1:end] if event.kind in moves and event.clock
                ]
                for event in late_actions:
                    counts[f"finishoff/late/{phase.name}/{event.kind}/{event.at - boundary.at}"] += 1
                    if (event.turn, event.phase) != key:
                        problems.append(f"Action after the warning left its phase in turn {phase.turn}, row {event.index}")
                    if read_turn_phase(replace(replay, events=log.events[:event.index + 1])).is_open:
                        problems.append(f"FinishOff reopened after a late action in turn {phase.turn}, row {event.index}")
            if opening.clock:
                elapsed = boundary.at - opening.at
                if elapsed < duration - 2:
                    counts[f"journal/early/{phase.name}"] += 1
                    if row is not None:
                        problems.append(f"accepted early boundary at {boundary.index}")
                elif boundary.kind == "close" and phase.name in {"day", "night", "yakuza"}:
                    between = log.events[phase.open_index + 1:boundary.index]
                    no_play = all(event.kind in {"chat", "private_chat", "whisper", "notice"} for event in between)
                    following = log.events[boundary.index + 1:boundary.index + 5]
                    clean_boundary = any(event.kind == "phase" or event.kind == "turn" for event in following) and not any(
                        event.kind in {"end", "exit", "timeout", "day_hit", "vote", "attack", "night_hit", "check", "heal", "guard", "freeze", "freeze_failed", "lawyer", "hooligan"}
                        and event.at is not None and event.at <= boundary.at
                        for event in following
                    )
                    if no_play and clean_boundary and not late_actions:
                        counts[f"journal/no_actions/{phase.name}"] += 1
                        if row is None:
                            problems.append(f"omitted timed-out {phase.name} without actions in turn {phase.turn}, row {boundary.index}")
        if row is not None:
            counts[f"journal/eligible/{phase.name}"] += 1
            if phase.name == "auto_night" or row.opening is not opening or row.duration != duration or row.warning is not boundary:
                problems.append(f"inconsistent timer candidate in turn {phase.turn}, row {opening.index}")
    if rows:
        problems.append(f"timer candidates without matching phases: {list(rows)}")
    return counts, problems


def _verify(task):
    root, row, case, check_calc, check_turns, check_runtime = task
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
    assessment, compared_freezes, incomparable_freezes, freeze_disagreements, freeze_examples = _freeze_replay(
        log, check_turns=check_turns,
    )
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
    if log.ended_at:
        final_event = next((event for event in reversed(log.events) if event.kind == "end" and event.clock), None)
        if final_event is not None:
            clock_second = log.ended_at.minute * 60 + log.ended_at.second
            difference = (clock_second - final_event.at + 1800) % 3600 - 1800
            timing[(log.duration_seconds, "header_minus_log_end", difference)] += 1
    for index, phase in enumerate(log.phases):
        if phase.opened_at is not None and phase.closed_at is not None and phase.observed:
            timing[(log.duration_seconds, phase.name, phase.closed_at - phase.opened_at)] += 1
            if phase.closed_at < phase.opened_at:
                diagnostics["phase_closed_before_opening"] += 1
        if phase.closed_at is not None and phase.applied_at is not None:
            timing[(log.duration_seconds, "transition", phase.applied_at - phase.closed_at)] += 1
            if phase.applied_at < phase.closed_at:
                diagnostics["phase_applied_before_close"] += 1
        if phase.closed_at is None and phase.opened_at is not None and phase.observed and index + 1 < len(log.phases):
            following = log.phases[index + 1]
            if following.observed and following.opened_at is not None:
                timing[(log.duration_seconds, f"{phase.name}_until_next", following.opened_at - phase.opened_at)] += 1
    calc = _verify_calc(data, log) if check_calc else (Counter(), [])
    if unmatched := calc[0]["unresolved_reputation_jails"]:
        diagnostics["calc_unresolved_reputation_jail"] += unmatched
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
        "calc": calc,
        "turns": _verify_turns(log) if check_turns else (Counter(), []),
        "runtime": _verify_runtime(log) if check_runtime else (Counter(), []),
        "ms": 1000 * (perf_counter() - began),
    }


def _saved_results(args):
    db_path = (args.corpus / "manifest.sqlite3").resolve()
    case_map = json.loads(args.cases.read_text(encoding="utf-8")) if args.cases.is_file() else {}
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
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
    tasks = ((args.corpus, row, case_map.get(str(row[0]), {}), args.calc, args.turns, getattr(args, "runtime", False)) for row in rows)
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
    calc_counts = Counter()
    calc_problems = []
    turn_counts = Counter()
    turn_problems = []
    runtime_counts = Counter()
    runtime_problems = []
    extra_logs = []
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
                windows = result["incomparable_freezes"]
                incomparable_freezes.append({"id": gid, "reasons": Counter(x["reason"] for x in windows), "windows": windows})
            freeze_disagreements.extend((gid, message) for message in result["freeze_disagreements"])
            calc_checks, problems = result["calc"]
            calc_counts.update(calc_checks)
            calc_problems.extend((gid, message) for message in problems)
            turn_checks, problems = result["turns"]
            turn_counts.update(turn_checks)
            turn_problems.extend((gid, message) for message in problems)
            runtime_checks, problems = result["runtime"]
            runtime_counts.update(runtime_checks)
            runtime_problems.extend((gid, message) for message in problems)
    for path in args.extra_calc_log:
        try:
            data = path.read_bytes()
            if path.suffix == ".gz":
                data = gzip.decompress(data)
            log = LogPageParser.parse(data)
            if not log.is_over or log.street_code != TWILIGHT:
                raise ValueError("expected a completed Twilight game")
            keep, problems = _verify_calc(data, log)
        except (OSError, EOFError, ValueError) as error:
            calc_problems.append((path.name, str(error)))
            continue
        calc_counts.update(keep)
        calc_problems.extend((log.game_id, message) for message in problems)
        _, checks, windows, problems, _ = _freeze_replay(log, check_turns=args.turns)
        compared_freezes.update(checks)
        if windows:
            incomparable_freezes.append({"id": log.game_id, "reasons": Counter(x["reason"] for x in windows), "windows": windows})
        freeze_disagreements.extend((log.game_id, message) for message in problems)
        if args.turns:
            turn_checks, problems = _verify_turns(log)
            turn_counts.update(turn_checks)
            turn_problems.extend((log.game_id, message) for message in problems)
        if getattr(args, "runtime", False):
            runtime_checks, problems = _verify_runtime(log)
            runtime_counts.update(runtime_checks)
            runtime_problems.extend((log.game_id, message) for message in problems)
        extra_logs.append(log.game_id)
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
    if args.calc:
        report["calc"] = {"checks": calc_counts, "extra_logs": extra_logs, "disagreements": calc_problems}
    if args.turns:
        report["turn_history"] = {"choices": turn_counts, "disagreements": turn_problems}
    if getattr(args, "runtime", False):
        report["runtime"] = {"checks": runtime_counts, "disagreements": runtime_problems}
    dest = args.report or args.corpus / ("calc-verification.json" if args.calc else "verification.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(dest)
    print(f"Verified {len(timings)} logs in {elapsed:.1f}s, {len(failures)} failures, {len(freeze_disagreements)} freeze disagreements, {len(missing)} missing IDs. {dest}")
    if args.calc:
        print(f"Calc checked {calc_counts['twilight_logs']} Twilight logs ({len(extra_logs)} extra), "
              f"{calc_counts['reputation_jails']} reputation jails, {len(calc_problems)} disagreements.")
    if args.turns:
        choices = sum(count for key, count in turn_counts.items() if not key.endswith("/merged"))
        print(f"FindFreeze checked {choices} turn choices across archive and public views, {len(turn_problems)} disagreements.")
    if getattr(args, "runtime", False):
        print(f"FinishOff and turn journal checked {runtime_counts['logs']} logs, {len(runtime_problems)} disagreements.")
    return int(not timings or bool(failures or missing or freeze_disagreements or calc_problems or turn_problems or runtime_problems))


if __name__ == "__main__":
    parser = ArgumentParser(description="Verify saved HTML and FindFreeze against the archive.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--cases", type=Path, default=ROOT / "tests" / "log_cases.json")
    parser.add_argument("--baseline", type=Path, help="verify the saved files from this previous report")
    parser.add_argument("--ids", nargs="+", type=int)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--calc", action="store_true", help="verify Calc lives, roles and statuses against the archive")
    parser.add_argument("--turns", action="store_true", help="verify FindFreeze's turn history and summaries during public replay")
    parser.add_argument("--runtime", action="store_true", help="verify FinishOff turn boundaries and eligibility for the live timer journal")
    parser.add_argument("--extra-calc-log", action="append", type=Path, default=[], help="also verify a standalone Twilight HTML or HTML.GZ log")
    arguments = parser.parse_args()
    if arguments.extra_calc_log:
        arguments.calc = True
    if arguments.baseline and not arguments.calc and arguments.report is None:
        arguments.report = arguments.corpus / "findfreeze-verification.json"
    raise SystemExit(check(arguments))
