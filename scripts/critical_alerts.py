"""Local console prototype: replay a saved game or inspect successive HTML snapshots."""

import argparse
from dataclasses import asdict
import gzip
import json
from pathlib import Path
import sys
import time
import zipfile

from critical_research_data import ARCHIVE, html_name, is_public
from core.critical_monitor import CriticalDecisionMonitor
from core.log_parser import LogPageParser


def display(items, weak, public_indices):
    for item in items:
        signal = item.signal
        if signal.level == "high" or weak and signal.level == "review":
            # The monitor feeds compact public positions to the detector. Its
            # observation indices refer to the original parsed snapshot.
            output = asdict(signal)
            output.update(source_index=item.source_index, event_index=item.source_index,
                          detected_index=item.detected_index,
                          linked_index=public_indices[signal.linked_index] if signal.linked_index is not None else None)
            print(json.dumps(output, ensure_ascii=False), flush=True)


def replay(gid, weak=False, speed=0.0):
    with zipfile.ZipFile(ARCHIVE) as archive:
        html = gzip.decompress(archive.read(html_name(gid)))
    log = LogPageParser.parse(html)
    if not log.complete or log.game_id != str(gid):
        raise ValueError(f"Incomplete or wrong game {gid}")
    from core.critical_decisions import CriticalDecisionDetector
    detector = CriticalDecisionDetector(())
    previous_at = None
    roster_seen = False
    for event in log.events:
        if not is_public(event):
            continue
        if event.kind == "start" and not roster_seen:
            detector = CriticalDecisionDetector(log.players)
            roster_seen = True
        if speed and previous_at is not None and event.at is not None:
            time.sleep(max(0, event.at-previous_at)/speed)
        if event.at is not None:
            previous_at = event.at
        for signal in detector.feed(event):
            if signal.level == "high" or weak and signal.level == "review":
                print(json.dumps(asdict(signal), ensure_ascii=False), flush=True)


def snapshots(paths, weak=False, history=False):
    monitor = CriticalDecisionMonitor()
    for path in paths:
        raw = path.read_bytes()
        if path.suffix==".gz":
            raw = gzip.decompress(raw)
        snapshot = LogPageParser.parse(raw)
        result = monitor.update(snapshot)
        print(f"{path.name}: {result.status}, {len(result.warnings)} new warnings, "
              f"{len(result.candidates)} new weak candidates", file=sys.stderr)
        public_indices = tuple(event.index for event in snapshot.events if is_public(event))
        display(result.history if history and result.status=="initial" else result.notifications, weak, public_indices)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--game", type=int)
    mode.add_argument("--snapshots", type=Path, nargs="+")
    parser.add_argument("--weak", action="store_true", help="include ambiguous candidates")
    parser.add_argument("--history", action="store_true", help="show initial snapshot history")
    parser.add_argument("--speed", type=float, default=0, help="replay time multiplier; 0 means no waiting")
    args = parser.parse_args()
    if args.speed < 0:
        parser.error("--speed must be nonnegative")
    if args.game:
        replay(args.game, args.weak, args.speed)
    else:
        snapshots(args.snapshots, args.weak, args.history)
