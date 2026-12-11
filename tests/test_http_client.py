from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import replace
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

import requests
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication
from urllib3.exceptions import MaxRetryError

from test_log_integration import response
from test_log_parser import page, system
from test_calc import game_html, hit, jail, listed
from core.client import MafiaClient
from core.http_policy import RequestBackoff, retry_after_seconds, transport_error
from core.parser import GamePageParser, LogPageParser
from core.turn_closures import TimingCsv
from core.turn_timing import Appearance, LogReceipt
from core.vote_openings import FILENAME as OPENINGS_CSV, VoteOpenings, match_buttons
from core.workers import FastVoteWorker, FinishOffWorker, LogMonitorWorker
from ui.main_window import MainWindow


def vote_form(party_id):
    return f'<form name="form1"><input type="hidden" name="id_game" value="{party_id}"></form>'


def day_form(enabled, status=None, *, include_form=True):
    disabled = "" if enabled else "disabled"
    controls = f"""<table><tr><td class="game_ramkat"><span>Анна</span></td></tr>
    <tr><td class="game_ramkab"><input type="radio" name="vote" value="7" {disabled}></td></tr></table>"""
    phase = "<table><tr><td>Чей ход:</td><td>Ход честных.</td></tr></table>"
    role = (f'<table><tr><td><span class="text">Роль в игре:</span></td><td>{role_image(status)}'
            '<span class="game2">Честный</span></td></tr></table>') if status else ""
    form = vote_form("101").replace("</form>", f"{controls}</form>") if include_form else ""
    return f"{form}{phase}{role}".encode()


def role_image(status):
    return f'<img src="https://st.mafiaonline.ru/images/roles_new/std/{status}/64/civilian_m.png">'


class OwnVotingEvidenceTests(unittest.TestCase):
    def test_role_icon_is_scoped_to_the_summary_or_the_authenticated_nickname(self):
        markup = day_form(False).decode()
        markup = markup.replace("<span>Анна</span>", f"<span>Анна</span>{role_image('alive')}")
        markup = markup.replace("</tr></table></form>",
                                f'</tr><tr><td class="game_ramkat"><span>Вера</span>{role_image("frozen")}</td></tr></table></form>')
        self.assertIsNone(GamePageParser.parse(markup)["own_status"])
        self.assertEqual(GamePageParser.parse(markup, display_name=" анна ")["own_status"], "alive")
        self.assertEqual(GamePageParser.parse(markup, display_name="Вера")["own_status"], "frozen")
        opponent = markup.replace(role_image("alive"), "")
        self.assertIsNone(GamePageParser.parse(opponent, display_name="Анна")["own_status"])
        for status in ("frozen", "dead", "jailed", "alive", "timeout", "left"):
            with self.subTest(status=status):
                form = day_form(False, status).decode().replace("roles_new", "roles/new")
                self.assertEqual(GamePageParser.parse(form)["own_status"], status)
        without_form = GamePageParser.parse(day_form(False, "frozen", include_form=False).decode())
        self.assertEqual(without_form["own_status"], "frozen")
        self.assertFalse(without_form["can_vote"])
        without_form = GamePageParser.parse(day_form(False, "alive", include_form=False).decode())
        self.assertEqual(without_form["own_status"], "alive")
        self.assertFalse(without_form["can_vote"])

    def test_delayed_recovery_is_excluded_and_a_later_day_can_be_measured(self):
        label = Appearance(LogReceipt(19.98, 4), LogReceipt(20.02, 4))
        next_day = Appearance(LogReceipt(139.98, 4), LogReceipt(140.02, 4))
        for status in ("frozen", "dead", "jailed"):
            with self.subTest(status=status):
                observed = VoteOpenings()
                def sample(at, own_status, can_vote=False, phase="day"):
                    observed.observe({"vote_phase": phase, "can_vote": can_vote, "own_status": own_status}, LogReceipt(at, 4), 50)

                sample(19.95, status, phase="night")
                sample(20.04, status)
                sample(25.02, "alive")
                sample(26.95, "alive")
                sample(27.02, "alive", True)
                self.assertEqual(len(observed.recent()), 1)
                self.assertIsNone(match_buttons(label, observed.recent(), require_role=False))
                late_label = Appearance(LogReceipt(27.45, 4), LogReceipt(27.50, 4))
                self.assertIsNone(match_buttons(late_label, observed.recent(), require_role=False))
                sample(139.93, "alive", phase="night")
                sample(139.97, "alive", phase="night")
                sample(140.01, "alive", True)
                self.assertIsNotNone(match_buttons(next_day, observed.recent(), require_role=True))

    def test_when_a_freeze_is_possible_the_role_must_show_liveness_before_the_label(self):
        label = Appearance(LogReceipt(19.98, 4), LogReceipt(20.02, 4))
        observed = VoteOpenings()
        for at, status, enabled in ((19.95, None, False), (20.04, "alive", False), (20.09, "alive", True)):
            observed.observe({"vote_phase": "day", "can_vote": enabled, "own_status": status}, LogReceipt(at, 4), 100)
        self.assertIsNone(match_buttons(label, observed.recent(), require_role=True))
        self.assertIsNotNone(match_buttons(label, observed.recent(), require_role=False))


class HttpPolicyTests(unittest.TestCase):
    def test_diagnostics_unwrap_transport_errors_without_exposing_details(self):
        dns = requests.ConnectionError(MaxRetryError(None, "/", reason=socket.gaierror(11001, "private hostname")))
        cases = (
            (dns, "dns"),
            (requests.ConnectTimeout("private URL"), "connect_timeout"),
            (requests.ReadTimeout("private URL"), "read_timeout"),
            (requests.exceptions.ProxyError("private proxy"), "proxy"),
            (requests.exceptions.SSLError("private certificate"), "tls"),
        )
        for exc, kind in cases:
            with self.subTest(kind=kind):
                actual, message = transport_error(exc)
                self.assertEqual(actual, kind)
                self.assertNotIn("private", message)

    def test_bounded_exponential_backoff_and_retry_after_date(self):
        schedule = RequestBackoff()
        with patch("core.http_policy.time.monotonic", return_value=120.0) as clock:
            self.assertEqual([schedule.fail("vote") for _ in range(8)], [0.5, 1, 2, 4, 8, 8, 8, 8])
            self.assertEqual(schedule.remaining("log"), 0)
            schedule.success("vote", 119.9)
            self.assertEqual(schedule.remaining("vote"), 8)
            clock.return_value += 8
            schedule.success("vote", clock.return_value)
            self.assertEqual(schedule.fail("vote"), 0.5)
            self.assertEqual(schedule.fail("log", status=429, retry_after=60), 60)
            self.assertEqual(schedule.remaining("presence"), 60)
        with patch("core.http_policy.time.time", return_value=0):
            self.assertEqual(retry_after_seconds("Thu, 01 Jan 1970 00:00:45 GMT"), 45)
        self.assertEqual(retry_after_seconds("12"), 12)
        self.assertEqual(retry_after_seconds("invalid"), 0)


class SharedPollTests(unittest.TestCase):
    def setUp(self):
        self.client = MafiaClient()
        self.addCleanup(self.client.close)
        self.client.session = Mock()
        self.client.presence_session = Mock()
        self.client.vote_session = Mock()
        self.client.log_session = Mock()

    def test_readers_share_a_single_vote_request_and_refresh_after_action_or_party_change(self):
        party = "101"
        started = threading.Event()
        release = threading.Event()
        self.client.session.post.return_value = response(200, "")

        def get(url, **kwargs):
            started.set()
            release.wait(1)
            return response(200, vote_form(party))

        self.client.presence_session.get.side_effect = lambda *a, **k: response(200, f'{{"n":{party},"u":[]}}')
        self.client.vote_session.get.side_effect = get
        self.client.fetch_presence_state()
        with ThreadPoolExecutor(2) as pool:
            fast = pool.submit(self.client.fetch_vote_state, reader="prefire", party_id=party)
            self.assertTrue(started.wait(1))
            monitor = pool.submit(self.client.fetch_game_state)
            release.set()
            self.assertEqual(fast.result()["game_id"], party)
            self.assertEqual(monitor.result()["game_id"], party)

        self.assertEqual(self.client.vote_session.get.call_count, 1)
        self.assertTrue(self.client.send_vote(party, "7")["ok"])
        self.client.fetch_vote_state(reader="prefire", party_id=party)
        self.assertEqual(self.client.vote_session.get.call_count, 2)
        party = "202"
        self.assertEqual(self.client.fetch_game_state()["game_id"], party)
        self.assertEqual(self.client.vote_session.get.call_count, 3)

    def test_same_reader_keeps_its_refresh_schedule(self):
        self.client.vote_session.get.return_value = response(200, vote_form("101"))
        for _ in range(2):
            self.client.fetch_vote_state(reader="prefire", party_id="101")
        self.assertEqual(self.client.vote_session.get.call_count, 2)

    def test_cached_form_breaks_the_observation_and_identical_html_is_parsed_once(self):
        self.client.presence_session.get.return_value = response(200, '{"n":101,"u":[]}')
        self.client.fetch_presence_state()
        closed = response(200, day_form(False).decode())
        opened = response(200, day_form(True).decode())
        cached = response(200, day_form(True).decode())
        cached.headers["Age"] = "0"
        self.client.vote_session.get.side_effect = [closed, closed, cached, opened, closed, opened]
        with patch.object(GamePageParser, "parse", wraps=GamePageParser.parse) as parse:
            self.client.fetch_vote_state()
            self.client.fetch_vote_state()
            self.assertEqual(parse.call_count, 1)
            self.assertFalse(self.client.fetch_vote_state()["ok"])
            self.client.fetch_vote_state()
            self.assertEqual(self.client.day_vote_openings("101"), ())
            self.client.fetch_vote_state()
            self.client.fetch_vote_state()
        _, = self.client.day_vote_openings("101")

    def test_vote_form_cache_checks_expiry_after_waiting_for_the_session(self):
        clock = [50.0]
        entering = threading.Event()
        self.client.vote_session.get.return_value = response(200, vote_form("101"))

        def wait_for_vote():
            entering.set()
            return self.client.fetch_vote_state(reader="monitor", party_id="101", reuse=True)

        with patch("core.client.time.monotonic", side_effect=lambda: clock[0]), ThreadPoolExecutor(1) as pool:
            first = self.client.fetch_vote_state(reader="monitor", party_id="101", reuse=True)
            self.assertIs(self.client.fetch_vote_state(reader="monitor", party_id="101", reuse=True), first)
            with self.client._vote_lock:
                pending = pool.submit(wait_for_vote)
                self.assertTrue(entering.wait(1))
                clock[0] += 0.3
            self.assertIsNot(pending.result(timeout=1), first)
        self.assertEqual(self.client.vote_session.get.call_count, 2)

    def test_slow_log_parse_keeps_network_lane_available(self):
        parsing = threading.Event()
        requested = threading.Event()
        release = threading.Event()
        original = LogPageParser.parse

        def get(url, **_):
            if url.endswith("/202"):
                requested.set()
                return response(200, page([], game_id=202))
            return response(200, page([]))

        def delayed(content):
            parsing.set()
            release.wait(1)
            return original(content)

        self.client.log_session.get.side_effect = get
        with patch.object(LogPageParser, "parse", side_effect=delayed), ThreadPoolExecutor(3) as pool:
            first = pool.submit(self.client.fetch_log_state, "101")
            self.assertTrue(parsing.wait(1))
            second = pool.submit(self.client.fetch_log_state, "202")
            closed = pool.submit(self.client.close)
            try:
                self.assertTrue(requested.wait(0.5))
                closed.result(timeout=0.5)
            finally:
                release.set()
            self.assertTrue(first.result()["ok"])
            self.assertTrue(second.result()["ok"])
        self.assertEqual({game_id: value[1].game_id for game_id, value in self.client._log_cache.items()}, {"101": "101", "202": "202"})

    def test_old_response_cannot_replace_the_finished_log_in_cache(self):
        live = response(200, page([]))
        finished = response(200, page([], finished=True))
        self.client.log_session.get.side_effect = [live, finished, finished]
        hashing = threading.Event()
        release = threading.Event()

        def digest(content):
            if content == live.content:
                hashing.set()
                release.wait(1)
            return sha256(content)

        with patch("core.client.sha256", side_effect=digest), ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.client.fetch_log_state, "101")
            try:
                self.assertTrue(hashing.wait(1))
                final = pool.submit(self.client.fetch_log_state, "101").result(timeout=0.5)
                self.assertTrue(final["is_over"])
            finally:
                release.set()
            self.assertIs(first.result()["log"], final["log"])
        self.assertIs(self.client.fetch_log_state("101")["log"], final["log"])


class LoopbackTests(unittest.TestCase):
    def setUp(self):
        self.client = MafiaClient()
        self.client.session.trust_env = False
        self.client.presence_session.trust_env = False
        self.client.vote_session.trust_env = False
        self.client.log_session.trust_env = False
        self.requests = []
        self.connections = []
        self.exchanges = []
        self.cookies = []
        self.posts = []
        self.stalled = False
        self.log_body_delay = 0
        self.release_stall = threading.Event()
        self.get_result = (200, b'{"n":101,"u":[]}', {})
        self.post_result = (200, b"", {})

        test = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

            def log_message(self, *args):
                pass

            def do_GET(self):
                test.cookies.append((self.path.split("?", 1)[0], self.headers.get("Cookie")))
                result = test.get_result
                self.reply(result(self.path.split("?", 1)[0]) if callable(result) else result)

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                test.posts.append((self.path, time.monotonic(), parse_qs(body.decode())))
                self.reply(test.post_result)

            def reply(self, result):
                test.requests.append((self.command, self.path.split("?", 1)[0]))
                test.connections.append(self.client_address[1])
                test.exchanges.append((self.command, self.path.split("?", 1)[0], self.client_address[1]))
                if test.stalled:
                    test.release_stall.wait(1)
                    self.close_connection = True
                    return
                if result is None:
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                status, data, headers = result
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                if self.path.startswith("/log/") and test.log_body_delay:
                    time.sleep(test.log_body_delay)
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.client.close)
        self.addCleanup(self.release_stall.set)
        self.client.site_url = f"http://127.0.0.1:{self.server.server_port}"
        self.client.ajax_url = f"{self.client.site_url}/presence"
        self.client.vote_url = f"{self.client.site_url}/vote"
        self.client.chat_page_url = f"{self.client.site_url}/chat"

    def test_log_receipt_separates_header_rtt_from_a_delayed_body(self):
        self.log_body_delay = 0.18
        self.get_result = (200, page([]).encode("utf-8"), {"Age": "2"})
        result = self.client.fetch_log_state("101")
        self.assertTrue(result["ok"])
        receipt = result["receipt"]
        self.assertTrue(receipt.cached)
        body_time = receipt.payload_at - receipt.sampled_at - receipt.rtt_ms / 2000
        self.assertGreater(body_time, 0.14)

    def test_presence_and_vote_rtt_use_their_own_header_exchange(self):
        def get(path):
            if path == "/vote":
                time.sleep(0.11)
                return 200, vote_form("101").encode(), {}
            return 200, b'{"n":101,"u":[]}', {}

        self.get_result = get
        state = self.client.fetch_game_state()
        self.assertTrue(state["ok"])
        self.assertGreater(state["vote_ping_ms"], 100)
        self.assertGreater(state["vote_ping_ms"] - state["ping_ms"], 65)
        self.assertEqual(self.requests, [("GET", "/presence"), ("GET", "/vote")])

    def start_log_monitor(self, interval_ms):
        monitor = LogMonitorWorker(self.client, interval_ms)
        states = []
        monitor.game_state.connect(states.append, Qt.DirectConnection)
        monitor.start()

        def cleanup():
            monitor.stop_thread()
            self.assertTrue(monitor.wait(4000))

        self.addCleanup(cleanup)
        return monitor, states

    def await_sample(self, condition, timeout=1.5):
        limit = time.monotonic() + timeout
        while time.monotonic() < limit:
            if condition():
                return
            time.sleep(0.004)
        self.assertTrue(condition())

    def test_vote_post_does_not_wait_for_busy_presence_or_form(self):
        self.assertTrue(self.client.fetch_presence_state()["ok"])
        self.get_result = (200, day_form(True), {})
        initial = self.client.fetch_vote_state()
        reading_presence, reading_vote, release = (threading.Event() for _ in range(3))

        def delayed(path):
            (reading_presence if path == "/presence" else reading_vote).set()
            release.wait(2)
            return (200, b'{"n":101,"u":[]}', {}) if path == "/presence" else (200, day_form(True), {})

        self.get_result = delayed
        with ThreadPoolExecutor(3) as pool:
            presence = pool.submit(self.client.fetch_presence_state)
            vote = pool.submit(self.client.fetch_vote_state)
            try:
                self.assertTrue(reading_presence.wait(1))
                self.assertTrue(reading_vote.wait(1))
                deadline = time.monotonic() + 0.4
                sent = pool.submit(self.client.send_vote, "101", "7", form_revision=initial["revision"],
                                   deadline=deadline, reuse_poll_connection=True)
                self.assertTrue(sent.result(timeout=0.5)["ok"])
            finally:
                release.set()
            self.assertTrue(presence.result(timeout=1)["ok"])
            self.assertEqual(vote.result(timeout=1)["error_kind"], "stale_form")
        self.assertEqual(self.client.send_vote("101", "7", form_revision=initial["revision"])["error"], "vote form changed")
        self.assertEqual(len(self.posts), 1)

    def test_authenticated_reads_share_cookies_and_late_presence_cannot_restore_expired_session(self):
        self.client.login_page = f"{self.client.site_url}/login"
        self.client.auth_url = f"{self.client.site_url}/auth"
        self.post_result = (200, b"", {"Set-Cookie": "local_session=test; Path=/"})
        self.assertTrue(self.client.signin("local", "local")["ok"])
        self.assertIn(("/presence", "local_session=test"), self.cookies)
        reading, release = threading.Event(), threading.Event()

        def reply(path):
            if path == "/presence":
                reading.set()
                release.wait(2)
                return 200, b'{"n":101,"u":[]}', {}
            return 401, b"", {}

        self.get_result = reply
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.client.fetch_presence_state)
            try:
                self.assertTrue(reading.wait(1))
                self.assertTrue(self.client.fetch_vote_state()["session_lost"])
                self.assertIn(("/vote", "local_session=test"), self.cookies)
            finally:
                release.set()
            self.assertTrue(pending.result(timeout=1)["session_lost"])
        self.assertTrue(self.client.send_vote("101", "7")["session_lost"])
        self.assertEqual([path for path, _, _ in self.posts], ["/auth"])

    def check_opening_order(self, *, buttons_first):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        location = patch("core.paths.get_portable_root", return_value=root)
        location.start()
        self.addCleanup(location.stop)
        output = root / "AppData" / OPENINGS_CSV
        label, buttons = threading.Event(), threading.Event()
        writing, release_writer = threading.Event(), threading.Event()
        if not buttons_first:
            append = TimingCsv._append

            def slow_append(journal, rows):
                if journal.filename == OPENINGS_CSV:
                    writing.set()
                    release_writer.wait(2)
                return append(journal, rows)

            writer = patch.object(TimingCsv, "_append", slow_append)
            writer.start()
            self.addCleanup(writer.stop)

        def get(path):
            if path == "/log/101":
                rows = ['<span class="label label-success">Ход №&nbsp;1.</span>'] if label.is_set() else []
                if rows and buttons_first:
                    rows.append(system("59:00", "Внимание, день начался!"))
                return 200, page(rows).encode(), {}
            if path == "/vote":
                return 200, day_form(buttons.is_set() and not self.posts), {"Content-Type": "text/html; charset=utf-8"}
            if path == "/chat":
                return 200, b'<script>const myName = "Local player";</script>', {}
            return 200, b'{"n":101,"u":[]}', {}

        self.get_result = get
        _, states = self.start_log_monitor(55)
        self.addCleanup(release_writer.set)
        self.await_sample(lambda: self.requests.count(("GET", "/vote")) >= 3
                          and self.requests.count(("GET", "/log/101")) >= 3)
        if buttons_first:
            prefire = FastVoteWorker(self.client)
            prefire.set_interval_ms(55)
            prefire.start_voting("A", ["Анна"], "101")
            prefire.start()

            def stop_prefire():
                prefire.stop_thread()
                self.assertTrue(prefire.wait(3000))

            self.addCleanup(stop_prefire)
            buttons_at = time.monotonic()
            buttons.set()
            self.await_sample(lambda: bool(self.posts))
            self.assertEqual(self.posts[0][2], {"id_game": ["101"], "vote": ["7"]})
            self.assertLess(self.posts[0][1] - buttons_at, 0.25)
            count = self.requests.count(("GET", "/log/101"))
            self.await_sample(lambda: self.requests.count(("GET", "/log/101")) >= count + 4)
            label_at = time.monotonic()
            label.set()
        else:
            label_at = time.monotonic()
            label.set()
            self.await_sample(lambda: any(state.get("turn_timing") and state["turn_timing"].phase.number == 1 for state in states))
            count = self.requests.count(("GET", "/vote"))
            self.await_sample(lambda: self.requests.count(("GET", "/vote")) >= count + 4)
            self.assertFalse(output.exists())
            buttons_at = time.monotonic()
            buttons.set()
            try:
                self.assertTrue(writing.wait(1))
                forms = self.requests.count(("GET", "/vote"))
                logs = self.requests.count(("GET", "/log/101"))
                self.await_sample(lambda: self.requests.count(("GET", "/vote")) >= forms + 3
                                  and self.requests.count(("GET", "/log/101")) >= logs + 3)
                self.assertFalse(output.exists())
            finally:
                release_writer.set()

        self.await_sample(output.exists)
        count = self.requests.count(("GET", "/vote"))
        self.await_sample(lambda: self.requests.count(("GET", "/vote")) >= count + 3)
        with output.open(encoding="utf-8", newline="") as file:
            row, = csv.DictReader(file)
        self.assertEqual((row["party_id"], row["turn"]), ("101", "1"))
        self.assertEqual(row["announcement_at_label"], "same_poll" if buttons_first else "absent_at_label")
        self.assertEqual(int(row["buttons_minus_label_ms"]) < 0, buttons_first)
        actual_delta = (buttons_at - label_at) * 1000
        self.assertLessEqual(int(row["delta_min_ms"]), actual_delta)
        self.assertGreaterEqual(int(row["delta_max_ms"]), actual_delta)
        self.assertEqual(len(self.posts), int(buttons_first))

    def test_buttons_open_first_and_prefire_uses_them_before_the_log_label(self):
        self.check_opening_order(buttons_first=True)

    def test_log_label_opens_first_without_a_day_announcement(self):
        self.check_opening_order(buttons_first=False)

    def check_opening_after_boss_turn(self, initial_status):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        location = patch("core.paths.get_portable_root", return_value=root)
        location.start()
        self.addCleanup(location.stop)
        output = root / "AppData" / OPENINGS_CSV
        first_day = ['<span class="label label-success">Ход №&nbsp;1.</span>', system("58:10", "День начался."),
                     system("58:35", "Внимание! Сейчас будет следующий ход."),
                     system("58:40", "Ход босса."), system("58:45", "Ход мафии.")]
        second_day = [*first_day, '<span class="label label-success">Ход №&nbsp;2.</span>', system("59:00", "День начался.")]
        rows, status, enabled = first_day, initial_status, False

        def get(path):
            if path == "/log/101":
                return 200, page(rows).encode(), {}
            if path == "/vote":
                return 200, day_form(enabled, status, include_form=status != "frozen"), {"Content-Type": "text/html; charset=utf-8"}
            if path == "/chat":
                return 200, '<script>const myName = "Анна";</script>'.encode(), {}
            return 200, b'{"n":101,"u":[]}', {}

        self.get_result = get
        monitor, states = self.start_log_monitor(55)
        self.await_sample(lambda: self.requests.count(("GET", "/vote")) >= 3
                          and any(state.get("own_status") == status and state.get("nickname") == "Анна" for state in states))
        rows = second_day
        self.await_sample(lambda: monitor._turn_tracker.day_label_opening is not None)
        if initial_status == "frozen":
            rows = [*second_day, system("59:05", "Босс Борис вышел из партии по таймауту.")]
            status = "alive"
            self.await_sample(lambda: states[-1].get("own_status") == "alive" and not states[-1].get("can_vote"))
        enabled = True
        self.await_sample(lambda: states[-1].get("can_vote") is True)
        if initial_status != "alive":
            logs = self.requests.count(("GET", "/log/101"))
            self.await_sample(lambda: self.requests.count(("GET", "/log/101")) >= logs + 3)
            self.assertFalse(output.exists())
        else:
            self.await_sample(output.exists)
            with output.open(encoding="utf-8", newline="") as file:
                row, = csv.DictReader(file)
            self.assertEqual((row["party_id"], row["turn"]), ("101", "2"))

    def test_late_thaw_when_boss_times_out_never_enters_opening_csv(self):
        self.check_opening_after_boss_turn(initial_status="frozen")

    def test_eligible_player_still_gets_an_opening_row_after_a_boss_turn(self):
        self.check_opening_after_boss_turn(initial_status="alive")

    def test_missing_personal_status_after_boss_turn_leaves_opening_unverified(self):
        self.check_opening_after_boss_turn(initial_status=None)

    def test_finish_off_sends_at_live_deadline_over_loopback(self):
        opened = threading.Event()

        def get(path):
            if path == "/log/101":
                day = ["Ход № 1.", system("59:00", "День начался.")] if opened.is_set() else []
                return 200, page(day).encode(), {}
            if path == "/vote":
                return 200, day_form(opened.is_set()), {"Content-Type": "text/html; charset=utf-8"}
            if path == "/chat":
                return 200, b'<script>const myName = "Local player";</script>', {}
            return 200, b'{"n":101,"u":[]}', {}

        self.get_result = get
        parse = LogPageParser.parse
        shorter_turns = patch.object(LogPageParser, "parse", side_effect=lambda *a, **k: replace(parse(*a, **k), duration_seconds=2))
        shorter_turns.start()
        self.addCleanup(shorter_turns.stop)
        monitor, states = self.start_log_monitor(45)
        worker = FinishOffWorker(self.client)
        plans, finished = [], []
        monitor.game_state.connect(worker.update_game_state, Qt.DirectConnection)
        worker.plan_changed.connect(lambda vote, at: plans.append(at), Qt.DirectConnection)
        worker.vote_finished.connect(lambda *args: finished.append(args), Qt.DirectConnection)
        worker.start()

        def stop_worker():
            worker.stop_thread()
            self.assertTrue(worker.wait(3000))
            monitor.game_state.disconnect(worker.update_game_state)

        self.addCleanup(stop_worker)
        self.await_sample(lambda: self.requests.count(("GET", "/log/101")) >= 3)
        opened.set()
        self.await_sample(lambda: states and states[-1].get("finish_off_targets") == ("Анна",))
        timing = states[-1]["turn_timing"]
        self.assertTrue(timing.observed_live)
        self.assertIsNotNone(worker.start_voting(timing, "Анна", -350))
        self.await_sample(lambda: bool(finished), timeout=3)
        self.assertFalse(finished[0][2], finished[0][1])
        _, sent_at, body = self.posts[0]
        self.assertEqual(body, {"id_game": ["101"], "vote": ["7"]})
        self.assertLess(abs(plans[-1] - (timing.started_at + 1.65)), 0.025)
        self.assertGreaterEqual(sent_at, plans[-1])
        self.assertLess(sent_at - plans[-1], 0.075)
        self.assertEqual(len(self.posts), 1)
        connection, = [peer for method, path, peer in self.exchanges if (method, path) == ("POST", "/vote")]
        self.assertIn(("GET", "/vote", connection), self.exchanges)

    @patch("core.workers.TurnClosureLog")
    def test_blocked_first_vote_form_leaves_live_opening_and_log_cadence_available(self, _closure_log):
        blocked, release = threading.Event(), threading.Event()
        opening = []

        def get(path):
            if path == "/chat":
                return 200, b'<script>const myName = "Local player";</script>', {}
            if path == "/vote":
                blocked.set()
                release.wait(3)
                return 200, vote_form("101").encode(), {}
            if path == "/log/101":
                return 200, page(opening).encode("utf-8"), {"Date": "Wed, 01 Jan 2003 00:00:00 GMT"}
            return 200, b'{"n":101,"u":[]}', {}

        self.get_result = get
        _, states = self.start_log_monitor(65)
        try:
            self.assertTrue(blocked.wait(1))
            self.await_sample(lambda: any(state.get("turn_timing") for state in states))
            opening.extend(["Ход № 1.", system("59:00", "День начался.")])
            self.await_sample(lambda: any(state.get("turn_timing") and state["turn_timing"].observed_live for state in states))
            timing = next(state["turn_timing"] for state in states if state.get("turn_timing") and state["turn_timing"].observed_live)
            self.assertLess(abs(time.monotonic() - timing.started_at), 0.25)
            self.assertEqual(self.requests.count(("GET", "/vote")), 0)
            self.await_sample(lambda: self.requests.count(("GET", "/log/101")) >= 5)
            self.await_sample(lambda: self.requests.count(("GET", "/presence")) >= 5)
        finally:
            release.set()
        self.await_sample(lambda: self.requests.count(("GET", "/vote")) >= 3)

    @patch("core.workers.TurnClosureLog")
    def test_previous_archive_and_presence_timeout_leave_current_public_log_available(self, _closure_log):
        archive_blocked, auth_blocked, release = threading.Event(), threading.Event(), threading.Event()
        reading_current = threading.Event()
        current_party = "101"
        hold_presence = False
        opening = []

        def get(path):
            if path == "/chat":
                return 200, b'<script>const myName = "Local player";</script>', {}
            if path == "/presence":
                if hold_presence:
                    auth_blocked.set()
                    release.wait(3)
                return 200, f'{{"n":{current_party},"u":[]}}'.encode(), {}
            if path == "/vote":
                return 200, vote_form(current_party).encode(), {}
            if path == "/log/202":
                reading_current.set()
            if path == "/log/101" and reading_current.is_set():
                archive_blocked.set()
                release.wait(3)
            party = int(path.rsplit("/", 1)[-1])
            rows = opening if party == 202 else []
            return 200, page(rows, game_id=party).encode("utf-8"), {}

        self.get_result = get
        _, states = self.start_log_monitor(70)
        try:
            self.await_sample(lambda: self.requests.count(("GET", "/log/101")) >= 2)
            current_party = "202"
            self.await_sample(lambda: any(
                state.get("turn_timing") and state["turn_timing"].party_id == "202" for state in states
            ))
            self.assertTrue(archive_blocked.wait(1))
            hold_presence = True
            self.assertTrue(auth_blocked.wait(1))
            before = self.requests.count(("GET", "/log/202"))
            opening.extend(["Ход № 1.", system("59:00", "День начался.")])
            self.await_sample(lambda: self.requests.count(("GET", "/log/202")) >= before + 4)
            self.assertTrue(any(
                state.get("turn_timing") and state["turn_timing"].party_id == "202" and state["turn_timing"].observed_live
                for state in states
            ))
        finally:
            release.set()

    def test_calc_window_replays_changing_http_log_on_shared_monitor(self):
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        self.client.api_url = f"{self.client.site_url}/current"
        self.client.chat_page_url = f"{self.client.site_url}/chat"
        names = ("Лера", "Паспорт", *(f"Игрок {i}" for i in range(20)))
        current = json.dumps({"r": "ok", "games": [listed(102, "Другой"), listed(101, "Паспорт")]})
        source = {
            "/presence": '{"n":0,"u":[]}',
            "/current": current,
            "/chat": "<script>const myName = 'Паспорт';</script>",
            "/log/101": game_html(hit("Лера", 29), players=names),
        }

        def get(path):
            return (200, source[path].encode("utf-8"), {"Content-Type": "text/html; charset=utf-8"})

        self.get_result = get
        with patch.object(MainWindow, "_ensure_user_json_defaults"), patch.object(MainWindow, "_load_auth"):
            window = MainWindow()
        window.client.close()
        window.client = self.client
        window._set_session_shell(True)
        window.show()
        window.start_workers()
        window.calc_action.trigger()
        model = window.calc_page.model

        def await_hp(expected):
            deadline = time.monotonic() + 2
            while model.index(0, 1).data() != expected and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertEqual(model.index(0, 1).data(), expected)

        def await_status(expected):
            deadline = time.monotonic() + 2
            while window.calc_page._view.status != expected and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertEqual(window.calc_page._view.status, expected)

        try:
            await_hp("1")
            self.assertEqual(model.index(21, 0).data(), "Паспорт")
            source["/log/101"] = game_html(players=names).replace('id="log_chat"', 'id="log_short"')
            await_status("stale")
            self.assertEqual(model.index(0, 1).data(), "1")
            source["/log/101"] = game_html(hit("Лера", 29), hit("Лера", 1, "00:13"), players=names)
            await_hp("0")
            await_status("ready")
            source["/log/101"] = game_html(hit("Лера", 29), hit("Лера", 1, "00:13"), jail("Лера", "Босс"), players=names)
            await_hp("#")
            self.assertTrue(all(method == "GET" for method, _ in self.requests))
            self.assertNotIn(("GET", "/log/102"), self.requests)
        finally:
            window.close()
            deadline = time.monotonic() + 2
            while window.isVisible() and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertFalse(window.isVisible())

    def test_slow_calculator_identity_read_does_not_hold_the_game_session(self):
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        self.client.chat_page_url = f"{self.client.site_url}/chat"
        self.client.api_url = f"{self.client.site_url}/current"
        blocked, release = threading.Event(), threading.Event()

        def get(path):
            if path == "/chat":
                blocked.set()
                release.wait(3)
                body = "<script>const myName = 'Лера';</script>"
            else:
                body = {
                    "/presence": '{"n":0,"u":[]}',
                    "/current": json.dumps({"r": "ok", "games": [listed(101, "Лера")]}),
                    "/log/101": game_html(),
                }[path]
            return 200, body.encode("utf-8"), {"Content-Type": "text/html; charset=utf-8"}

        self.get_result = get
        with patch.object(MainWindow, "_ensure_user_json_defaults"), patch.object(MainWindow, "_load_auth"):
            window = MainWindow()
        window.client.close()
        window.client = self.client
        window._set_session_shell(True)
        window.show()
        window.start_workers()
        calc = window._open_mode_window()
        calc.mode_picker_page.buttons["calc"].click()
        try:
            self.assertTrue(blocked.wait(1.5))
            checks = self.requests.count(("GET", "/presence"))
            limit = time.monotonic() + 1.5
            while self.requests.count(("GET", "/presence")) < checks + 3 and time.monotonic() < limit:
                app.processEvents()
                time.sleep(0.01)
            self.assertGreaterEqual(self.requests.count(("GET", "/presence")), checks + 3)
            self.assertNotIn(("GET", "/chat"), self.requests)
            calc.close()
            self.assertFalse(calc.isVisible())
        finally:
            release.set()
            window.close()
            limit = time.monotonic() + 2
            while window.isVisible() and time.monotonic() < limit:
                app.processEvents()
                time.sleep(0.01)
            self.assertFalse(window.isVisible())

    def test_two_modes_cannot_send_from_the_same_voting_form_revision(self):
        self.assertTrue(self.client.fetch_presence_state()["ok"])
        self.get_result = (200, vote_form("101").encode("utf-8"), {})
        form = self.client.fetch_vote_state()
        self.assertTrue(self.client.send_vote("101", "7", form_revision=form["revision"])["ok"])
        second = self.client.send_vote("101", "8", form_revision=form["revision"])
        self.assertEqual(second["error"], "vote form changed")
        self.assertEqual(self.requests.count(("POST", "/vote")), 1)

    def test_failed_socket_recovers_via_next_scheduled_get(self):
        self.assertTrue(self.client.fetch_presence_state()["ok"])
        self.assertTrue(self.client.fetch_presence_state()["ok"])
        self.assertEqual(len(set(self.connections)), 1)
        self.get_result = None
        with patch("core.http_policy.time.monotonic", return_value=100.0) as clock:
            failed = self.client.fetch_presence_state()
            self.assertEqual(failed["error_kind"], "disconnected")
            self.assertFalse(failed["session_lost"])
            self.assertEqual(len(self.requests), 3)
            self.assertEqual(self.client.fetch_presence_state()["error_kind"], "backoff")
            self.assertEqual(len(self.requests), 3)
            clock.return_value += 0.5
            self.get_result = (200, b'{"n":101,"u":[]}', {})
            self.assertTrue(self.client.fetch_presence_state()["ok"])
        self.assertEqual(len(set(self.connections)), 2)

    def test_retry_after_stops_traffic_on_both_lanes_and_auth_keeps_its_meaning(self):
        self.get_result = (429, b"", {"Retry-After": "24"})
        with patch("core.http_policy.time.monotonic", return_value=100.0) as clock:
            failed = self.client.fetch_presence_state()
            self.assertEqual((failed["http_status"], failed["retry_after"], failed["session_lost"]), (429, 24, False))
            self.assertEqual(self.client.fetch_log_state("101")["error_kind"], "backoff")
            self.assertEqual(self.client.fetch_vote_state()["error_kind"], "backoff")
            self.assertEqual(len(self.requests), 1)
            clock.return_value += 24
            self.get_result = (403, b"blocked", {})
            self.assertFalse(self.client.fetch_presence_state()["session_lost"])
            self.get_result = (401, b"", {})
            self.assertTrue(self.client.fetch_presence_state()["session_lost"])

    def test_read_timeout_is_classified_without_an_immediate_retry_or_signout(self):
        self.client.timeout = (1, 0.1)
        self.stalled = True
        checked = self.client.fetch_presence_state()
        self.assertEqual(checked["error_kind"], "read_timeout")
        self.assertAlmostEqual(checked["retry_after"], 0.5)
        self.assertFalse(checked["session_lost"])
        self.assertEqual(self.requests, [("GET", "/presence")])

    def test_post_redirect_and_disconnect_never_replay_the_body(self):
        self.assertTrue(self.client.fetch_presence_state()["ok"])
        for status in (307, 308):
            self.post_result = (status, b"", {"Location": "/unexpected"})
            self.assertTrue(self.client.send_vote("101", "7")["uncertain"])
        self.post_result = None
        self.assertTrue(self.client.send_vote("101", "7")["uncertain"])
        self.assertEqual(self.requests, [("GET", "/presence"), ("POST", "/vote"), ("POST", "/vote"), ("POST", "/vote")])

    def test_same_origin_302_is_followed_by_read_only_get(self):
        self.assertTrue(self.client.fetch_presence_state()["ok"])
        self.post_result = (302, b"", {"Location": "/result"})
        self.get_result = (200, b"ok", {})
        self.assertTrue(self.client.send_vote("101", "7")["ok"])
        self.assertEqual(self.requests, [("GET", "/presence"), ("POST", "/vote"), ("GET", "/result")])

    def test_invalid_redirect_does_not_escape_the_worker_or_replay_post(self):
        self.assertTrue(self.client.fetch_presence_state()["ok"])
        self.post_result = (302, b"", {"Location": "http://[invalid/"})
        result = self.client.send_vote("101", "7")
        self.assertEqual((result["error_kind"], result["uncertain"]), ("redirect", True))
        self.assertEqual(self.requests, [("GET", "/presence"), ("POST", "/vote")])

    def test_failure_reading_post_result_does_not_confirm_rejection(self):
        self.assertTrue(self.client.fetch_presence_state()["ok"])
        self.post_result = (302, b"", {"Location": "/result"})
        self.get_result = (404, b"", {})
        result = self.client.send_vote("101", "7")
        self.assertEqual((result["http_status"], result["uncertain"]), (404, True))
        self.assertEqual(self.requests, [("GET", "/presence"), ("POST", "/vote"), ("GET", "/result")])
