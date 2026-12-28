"""Summarize offline police-roster utterances against a matching causal index.

Final roles are retrospective proxies; word matches and detector candidates
are not accuracy labels. A candidate may have the wrong meaning or target.
"""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from hashlib import sha256

from index_critical_role_utterances import feature_fingerprint

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROLES = ROOT / "AppData/critical-info/police-public-utterances.sqlite3"
DEFAULT_SIGNALS = ROOT / "AppData/critical-info/signals.sqlite3"
CHECK_KINDS = ("check_claim", "check_mention", "possible_check", "weak_check", "check_dispute", "check_retraction",
               "retrospective_check_candidate", "check_conflict")
ACTIVITY_KINDS = ("check_plan", "check_plan_denial", "check_request")


def phase_rows(db):
    placeholders = ",".join("?" for _ in CHECK_KINDS)
    activity_placeholders = ",".join("?" for _ in ACTIVITY_KINDS)
    sql = f"""
        WITH signal_rows AS (
            SELECT game_id, source_index,
                MAX(detected_index = source_index) AS immediate_any,
                MAX(detected_index > source_index) AS delayed_any,
                MAX(detected_index = source_index AND kind IN ({placeholders})) AS immediate_check,
                MAX(detected_index > source_index AND kind IN ({placeholders})) AS delayed_check,
                MAX(detected_index = source_index AND kind IN ({activity_placeholders})) AS immediate_activity
            FROM candidates.signals GROUP BY game_id,source_index
        ), sliced AS (
            SELECT u.*,
              CASE WHEN since_boundary IS NULL THEN 'unknown'
                   WHEN since_boundary <= 10 THEN '0-10'
                   WHEN since_boundary <= 30 THEN '11-30'
                   WHEN since_boundary <= 60 THEN '31-60' ELSE '61+' END AS age,
              COALESCE(s.immediate_any,0) AS immediate_any,
              COALESCE(s.delayed_any,0) AS delayed_any,
              COALESCE(s.immediate_check,0) AS immediate_check,
              COALESCE(s.delayed_check,0) AS delayed_check,
              COALESCE(s.immediate_activity,0) AS immediate_activity
            FROM utterances u LEFT JOIN signal_rows s
              ON s.game_id=u.game_id AND s.source_index=u.source_index
            WHERE u.kind='chat'
        )
        SELECT final_role_proxy,phase,age,count(*),
               sum(check_word OR result_word),sum(immediate_any),sum(delayed_any),
               sum(immediate_check),sum(delayed_check),
               sum((check_word OR result_word) AND immediate_check),sum(immediate_activity)
        FROM sliced GROUP BY final_role_proxy,phase,age ORDER BY final_role_proxy,phase,age
    """
    columns = ("final_role_proxy", "phase", "seconds_since_boundary", "public_chat_rows",
               "lexical_check_or_result_rows", "immediate_any_candidate_rows", "later_any_candidate_rows",
               "immediate_check_candidate_rows", "later_check_candidate_rows", "lexical_rows_with_immediate_check_candidate",
               "immediate_check_plan_request_or_denial_rows")
    return [dict(zip(columns, row)) for row in db.execute(sql, CHECK_KINDS + CHECK_KINDS + ACTIVITY_KINDS)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roles", type=Path, default=DEFAULT_ROLES)
    parser.add_argument("--signals", type=Path, default=DEFAULT_SIGNALS)
    parser.add_argument("--baseline-feature-source", type=Path,
                        help="when detector versions differ, verify this exact old source and identical normalization/lexical features")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    with closing(sqlite3.connect(args.roles.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("ATTACH DATABASE ? AS candidates", (args.signals.resolve().as_uri() + "?mode=ro",))
        role_meta = dict(db.execute("SELECT key,value FROM metadata"))
        signal_meta = dict(db.execute("SELECT key,value FROM candidates.metadata"))
        for key in ("dataset_sha256", "parser_sha256", "selected"):
            if role_meta.get(key) != signal_meta.get(key):
                raise ValueError(f"Role utterances and candidate index differ: {key}")
        detector_file = ROOT / "source/core/critical_info.py"
        if sha256(detector_file.read_bytes()).hexdigest() != signal_meta.get("detector_sha256"):
            raise ValueError("Current detector does not match the candidate index")
        if role_meta.get("detector_sha256") != signal_meta.get("detector_sha256"):
            if not args.baseline_feature_source or sha256(args.baseline_feature_source.read_bytes()).hexdigest() != role_meta.get("detector_sha256"):
                raise ValueError("Different detector versions require the exact baseline feature source")
            if feature_fingerprint(args.baseline_feature_source) != feature_fingerprint(detector_file):
                raise ValueError("The archived normalizer or lexical features have changed; rebuild the role index")
        feature_hash = feature_fingerprint(detector_file)
        if role_meta.get("complete_corpus") != "true":
            raise ValueError("Role utterance index does not represent the full corpus")
        slices = phase_rows(db)
        totals = dict(db.execute("SELECT kind,count(*) FROM utterances GROUP BY kind"))
        vocabulary = [{"phase": phase, "token": token, "messages": count}
                      for phase, token, count in db.execute("SELECT phase,token,messages FROM vocabulary ORDER BY messages DESC,phase,token LIMIT 250")]
        selected_games = db.execute("SELECT count(*) FROM games").fetchone()[0]
        if selected_games != int(role_meta["selected"]):
            raise ValueError("Role utterance game count does not match metadata")
    result = {"generated_at_utc": datetime.now(timezone.utc).isoformat(),
              "metadata": {"dataset_sha256": role_meta["dataset_sha256"], "parser_sha256": role_meta["parser_sha256"],
                           "selected": role_meta["selected"], "role_index_detector_sha256": role_meta["detector_sha256"],
                           "detector_sha256": signal_meta["detector_sha256"], "feature_sha256": feature_hash},
              "public_rows_by_final_police_proxy": totals, "slices": slices, "top_vocabulary": vocabulary,
              "note": "Final roster role is a retrospective proxy and may differ at the time of speech. Lexical hits include ordinary speech. Candidate counts do not measure correctness, false positives, or missed checks. A row can have both immediate and later candidates."}
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    print(json.dumps({"games": selected_games, "rows": totals, "slices": len(slices)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
