import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import gzip
from hashlib import sha256
from html.parser import HTMLParser
from itertools import islice
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

import requests


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = ROOT / "AppData" / "parser-corpus"
FIRST_DAY = date(2022, 1, 1)
SITE = "https://www.mafiaonline.ru"
FORUMS = {5, 38, 61}
TOPICS = {528588, 529381, 529393, 532464, 532952, 533304, 534121, 534311, 534349, 534387}
SEEDS = {4542964, 4579148, 4580314, 4580324, 4580330, 4580343, 4582641, 4609881, 4678967, 4679833, 4699462, 4699467, 4699953, 4699957, 4699964, 4700178, 4700189, 4704162, 4704168, 4704291, 4704949, 4711619}
SCHEMA = """
CREATE TABLE IF NOT EXISTS days (
    day TEXT PRIMARY KEY, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY, day TEXT, street TEXT, constructor INTEGER, players INTEGER, result INTEGER,
    url TEXT NOT NULL, source TEXT, status TEXT NOT NULL DEFAULT 'pending',
    sha256 TEXT, bytes INTEGER, error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS logs_status ON logs(status, day);
"""


class DownloadError(Exception):
    def __init__(self, message, permanent=False):
        super().__init__(message)
        self.permanent = permanent


class Downloader:
    def __init__(self, rate):
        self.rate = rate
        self.next_start = 0.0
        self.paused_until = 0.0
        self.lock = threading.Lock()
        self.local = threading.local()
        self.stopping = threading.Event()

    def _pace(self):
        while not self.stopping.is_set():
            with self.lock:
                now = time.monotonic()
                delay = max(self.next_start, self.paused_until) - now
                if delay <= 0:
                    self.next_start = now + 1 / self.rate
                    return
            self.stopping.wait(delay)
        raise DownloadError("interrupted")

    def _backoff(self, retry_after, attempt):
        try:
            delay = float(retry_after)
        except (TypeError, ValueError):
            try:
                delay = parsedate_to_datetime(retry_after).timestamp() - time.time()
            except (TypeError, ValueError, AttributeError):
                delay = 2 ** (attempt + 1)
        with self.lock:
            self.rate = max(min(self.rate, 0.5), self.rate / 2)
            self.paused_until = max(self.paused_until, time.monotonic() + max(1, delay))

    def get(self, path, **params):
        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
            self.local.session.headers["User-Agent"] = "SnakePit archive verification/0.1"
        for attempt in range(3):
            self._pace()
            try:
                with self.local.session.get(SITE + path, params=params, timeout=(5, 15), allow_redirects=False) as response:
                    if response.ok and response.status_code == 200:
                        return response.content
                    code = response.status_code
                    if code in (429, 503):
                        self._backoff(response.headers.get("Retry-After"), attempt)
                    if code < 500 and code not in (408, 429):
                        raise DownloadError(f"HTTP {code}", permanent=code in (404, 410))
                    error = f"HTTP {code}"
            except requests.RequestException as exc:
                error = type(exc).__name__
            if self.stopping.wait(0.5 * 2 ** attempt):
                break
        raise DownloadError(error)

    def batch(self, pool, items, operation):
        source = iter(items)
        try:
            while chunk := list(islice(source, 64)):
                tasks = {pool.submit(operation, item): item for item in chunk}
                for task in as_completed(tasks):
                    item = tasks[task]
                    try:
                        yield item, task.result(), None
                    except (DownloadError, OSError, ValueError) as exc:
                        yield item, None, exc
        except BaseException:
            self.stopping.set()
            raise


class ForumLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.games = set()
        self.topics = set()
        self.pages = set()

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href") if tag == "a" else None
        if not href:
            return
        url = urlsplit(href)
        if url.hostname and not (url.hostname == "mafiaonline.ru" or url.hostname.endswith(".mafiaonline.ru")):
            return
        game = re.fullmatch(r"/log/(\d+)/?", url.path)
        if game:
            self.games.add(int(game[1]))
        params = parse_qs(url.query)
        if url.path.endswith("viewtopic.php") and params.get("id", [""])[0].isdigit():
            self.topics.add(int(params["id"][0]))
            if params.get("p", [""])[0].isdigit():
                self.pages.add((int(params["id"][0]), int(params["p"][0])))


def forum_games(downloader, pool):
    def get_links(item):
        page_type, number, page = item
        links = ForumLinks()
        links.feed(downloader.get(f"/forum/view{page_type}.php", id=number, p=page).decode("utf-8", "replace"))
        return links

    games = {}
    topics = TOPICS.copy()
    seen = set()
    queries = [("forum", number, 1) for number in sorted(FORUMS)]
    for query, links, error in downloader.batch(pool, queries, get_links):
        if error:
            print(f"Forum {query[1]}: {error}", flush=True)
        elif query[1] == 61:
            topics.update(links.topics)
    queries = [("topic", number, 1) for number in sorted(topics)]
    while queries:
        seen.update(queries)
        more = set()
        for query, links, error in downloader.batch(pool, queries, get_links):
            _, number, page = query
            if error:
                print(f"Forum topic {number}/{page}: {error}", flush=True)
                continue
            for game_id in links.games:
                games.setdefault(game_id, f"{SITE}/forum/viewtopic.php?id={number}&p={page}")
            more.update(("topic", tid, index) for tid, index in links.pages if tid == number and 1 <= index <= 12)
        queries = sorted(more - seen)
    return games


def log_path(root, game_id):
    return root / "html" / str(game_id // 1000) / f"{game_id}.html.gz"


def _log_metadata(content, game_id):
    number = str(game_id).encode("ascii")
    if not re.search(rb"<title>[^<]*" + rb"(?<![0-9])" + number + rb"(?![0-9])[^<]*</title>", content, re.I):
        raise DownloadError("unexpected log title")
    if not re.search(rb"\bid=['\"]log_(?:chat|short|game)['\"]", content) and "Краткий лог игры".encode() not in content:
        raise DownloadError("log containers missing")
    heading = re.search(rb"<h3\b[^>]*>(.*?)</h3>", content, re.I | re.S)
    archived = re.search(rb"\b(20[0-9]{2}-[0-9]{2}-[0-9]{2}) [0-9]{2}:[0-9]{2}:[0-9]{2}\b", heading[1] if heading else b"")
    if not archived:
        raise DownloadError("date missing from log")
    return date.fromisoformat(archived[1].decode())


def save_log(downloader, root, game_id, first, last):
    path = log_path(root, game_id)
    try:
        existing = gzip.decompress(path.read_bytes()) if path.is_file() else None
        day = _log_metadata(existing, game_id) if existing else None
    except (OSError, EOFError, DownloadError, ValueError):
        existing, day = None, None
    content = existing or downloader.get(f"/log/{game_id}")
    day = day or _log_metadata(content, game_id)
    if not first <= day <= last:
        return day.isoformat(), None, 0
    if existing is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        partial.write_bytes(gzip.compress(content, compresslevel=5, mtime=0))
        partial.replace(path)
    return day.isoformat(), sha256(content).hexdigest(), len(content)


def read_day(downloader, day):
    payload = json.loads(downloader.get("/api/api.php", action="log", param="list", date=day.strftime("%Y%m%d")))
    if not isinstance(payload, dict) or payload.get("r") != "ok" or not isinstance(payload.get("games"), list):
        raise DownloadError("unexpected day index")
    games = payload["games"]
    if any(not isinstance(game, dict) or type(game.get("id")) is not int or game["id"] <= 0 for game in games):
        raise DownloadError("invalid game ID in index")
    return games


def register_day(db, day, games, error):
    if not error:
        db.executemany(
            """INSERT INTO logs(id,day,street,constructor,players,result,url) VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET day=excluded.day, street=excluded.street, constructor=excluded.constructor,
               players=excluded.players, result=excluded.result""",
            [(g["id"], day.isoformat(), g.get("ul"), g.get("constructor"), g.get("player_count"), g.get("result"), f"{SITE}/log/{g['id']}") for g in games],
        )
    db.execute("INSERT OR REPLACE INTO days VALUES(?,?,?)", (day.isoformat(), "retry" if error else "saved", str(error or "")))
    db.commit()


def download_logs(db, downloader, pool, args, ids):
    started = time.monotonic()
    failures = 0
    for count, (game_id, result, error) in enumerate(downloader.batch(pool, ids, lambda gid: save_log(downloader, args.corpus, gid, args.first, args.last)), 1):
        if error:
            status = "unavailable" if isinstance(error, DownloadError) and error.permanent else "retry"
            db.execute("UPDATE logs SET status=?, error=? WHERE id=?", (status, str(error), game_id))
        else:
            day, digest, size = result
            status = "saved" if digest else "outside"
            db.execute("UPDATE logs SET day=coalesce(day,?), status=?, sha256=?, bytes=?, error='' WHERE id=?", (day, status, digest, size, game_id))
        db.commit()
        failures = failures + 1 if status == "retry" else 0
        if failures >= 24:
            downloader.stopping.set()
            raise DownloadError(f"repeated log download failures, latest: {error}")
        if count % 100 == 0 or count == len(ids):
            print(f"HTML {count}/{len(ids)} attempted in {time.monotonic() - started:.1f}s", flush=True)
    return len(ids)


def current_date():
    return datetime.now(timezone(timedelta(hours=3))).date()


def fetch(args):
    args.corpus.mkdir(parents=True, exist_ok=True)
    downloader = Downloader(args.rate)
    with closing(sqlite3.connect(args.corpus / "fetch.lock", timeout=0)) as guard:
        try:
            guard.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            raise DownloadError(f"cannot lock corpus for download: {error}") from error
        with closing(sqlite3.connect(args.corpus / "manifest.sqlite3")) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                try:
                    _fetch(db, downloader, pool, args)
                finally:
                    downloader.stopping.set()


def _fetch(db, downloader, pool, args):
    limit = args.limit
    if not args.index_only:
        db.executemany("INSERT OR IGNORE INTO logs(id,url,source) VALUES(?,?,'reference')", [(gid, f"{SITE}/log/{gid}") for gid in sorted(SEEDS)])
        db.commit()
        dates = (args.first.isoformat(), args.last.isoformat())
        seeds = [gid for (gid,) in db.execute("SELECT id FROM logs WHERE source IS NOT NULL AND status IN ('pending','retry') AND (day IS NULL OR day BETWEEN ? AND ?) ORDER BY id", dates)]
        attempted = download_logs(db, downloader, pool, args, seeds[:limit])
        if limit is not None:
            limit -= attempted
        if args.discover and not args.seeds_only:
            first = read_day(downloader, args.first)
            lower_id = min((g["id"] for g in first), default=min(SEEDS))
            games = forum_games(downloader, pool)
            db.executemany(
                "INSERT INTO logs(id,url,source) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET source=excluded.source",
                [(gid, f"{SITE}/log/{gid}", url) for gid, url in sorted(games.items()) if gid >= lower_id],
            )
            db.commit()
            print(f"Forum: {sum(gid >= lower_id for gid in games)} log references", flush=True)
            discovered = [gid for (gid,) in db.execute("SELECT id FROM logs WHERE source IS NOT NULL AND status='pending' ORDER BY id DESC")]
            attempted = download_logs(db, downloader, pool, args, discovered[:limit])
            if limit is not None:
                limit -= attempted
        if args.seeds_only:
            return

    saved = {date.fromisoformat(day) for (day,) in db.execute("SELECT day FROM days WHERE status='saved'")}
    days = [args.last - timedelta(days=i) for i in range((args.last - args.first).days + 1)]
    failures = 0
    for count, (day, games, error) in enumerate(downloader.batch(pool, (d for d in days if args.refresh_index or d not in saved or d == current_date()), lambda day: read_day(downloader, day)), 1):
        register_day(db, day, games, error)
        failures = failures + 1 if error else 0
        if failures >= 24:
            downloader.stopping.set()
            raise DownloadError(f"repeated day index failures, latest: {error}")
        if count % 100 == 0:
            print(f"Index: {count} day requests processed", flush=True)

    if args.index_only:
        return
    rows = db.execute(
        """WITH ranked AS (
               SELECT *, row_number() OVER (PARTITION BY substr(day,1,7), street, constructor, players, result ORDER BY id) AS sample
               FROM logs WHERE (day BETWEEN ? AND ? OR (day IS NULL AND source IS NOT NULL))
           )
           SELECT id FROM ranked WHERE status IN ('pending','retry')
           ORDER BY CASE WHEN source IS NOT NULL THEN 0 WHEN street='ul5' OR constructor=1 OR sample=1 THEN 1 ELSE 2 END,
               (id * 2654435761) % 2147483647""",
        (args.first.isoformat(), args.last.isoformat()),
    )
    download_logs(db, downloader, pool, args, [gid for (gid,) in rows][:limit])


def status(root):
    with closing(sqlite3.connect((root / "manifest.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for table in ("days", "logs"):
            rows = db.execute(f"SELECT status, count(*) FROM {table} GROUP BY status")
            print(f"{table}: " + ", ".join(f"{name}={count}" for name, count in rows))
        total = db.execute("SELECT coalesce(sum(bytes),0) FROM logs WHERE status='saved'").fetchone()[0]
        print(f"HTML: {total / (1024 * 1024):.1f} MiB before compression")


def main():
    parser = argparse.ArgumentParser(description="Download or verify the Mafia Online HTML archive.")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    commands = parser.add_subparsers(dest="command", required=True)
    fetch_args = commands.add_parser("fetch")
    fetch_args.add_argument("--from", type=date.fromisoformat, default=FIRST_DAY, dest="first")
    fetch_args.add_argument("--to", type=date.fromisoformat, default=current_date(), dest="last")
    fetch_args.add_argument("--workers", type=int, default=4)
    fetch_args.add_argument("--rate", type=float, default=2.0)
    fetch_args.add_argument("--limit", type=int)
    fetch_args.add_argument("--discover", action="store_true")
    fetch_args.add_argument("--refresh-index", action="store_true", help="re-read all daily indexes in the selected date range")
    stage = fetch_args.add_mutually_exclusive_group()
    stage.add_argument("--seeds-only", action="store_true")
    stage.add_argument("--index-only", action="store_true")
    commands.add_parser("status")
    check_args = commands.add_parser("check")
    check_args.add_argument("--jobs", type=int, default=4)
    check_args.add_argument("--report", type=Path)
    check_args.add_argument("--cases", type=Path, default=ROOT / "tests" / "log_cases.json")
    check_args.add_argument("--ids", nargs="+", type=int)
    check_args.set_defaults(calc=False, turns=False, extra_calc_log=())
    args = parser.parse_args()
    try:
        if args.command == "fetch":
            if not FIRST_DAY <= args.first <= args.last <= current_date():
                parser.error("dates must be ordered, from 2022-01-01 through today in Moscow")
            if args.workers < 1 or not math.isfinite(args.rate) or args.rate <= 0 or (args.limit is not None and args.limit < 1):
                parser.error("workers, rate and limit must be positive")
            fetch(args)
        elif args.command == "check":
            from check_log_corpus import check

            return check(args)
        else:
            status(args.corpus)
    except (OSError, sqlite3.Error, DownloadError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
