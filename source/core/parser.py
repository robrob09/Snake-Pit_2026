import ast
import json
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from .log_parser import LogPageParser, night_phase, role_key


_DISPLAY_NAME = re.compile(
    r"""^\s*(?:var|let|const)\s+myName\s*=\s*("(?:[^"\\\r\n]|\\.)*"|'(?:[^'\\\r\n]|\\.)*')(?=[ \t]*(?:[;,]|$))""",
    re.M,
)
_ROLE_IMAGE = re.compile(r"^/?images/(?:roles_new|roles/new)/[^/]+/(alive|frozen|dead|jailed|timeout|left)/[^/]+/[^/]+\.png$", re.I)
_ROLE_IMAGE_HOSTS = {None, "st.mafiaonline.ru", "www.mafiaonline.ru", "mafiaonline.ru"}
_ROLE_ICONS = {
    "maf": "mafia", "mafia": "mafia", "boss": "boss", "kom": "commissioner",
    "serzh": "sergeant", "sher": "sheriff", "sheriff": "sheriff",
    "yak": "yakuza", "yakudza": "yakuza", "yakuza": "yakuza",
    "ninja": "ninja", "samurai": "samurai",
    "chizh": "citizen", "civilian": "citizen", "doc": "doctor", "man": "maniac",
    "hool": "hooligan", "lawyer": "lawyer", "guard": "guard", "vsb": "child", "vdb": "child",
}


class GamePageParser:

    @staticmethod
    def clean_text(text):
        return " ".join(text.split())

    @staticmethod
    def parse(page_html, *, display_name=""):
        soup = BeautifulSoup(page_html, "html.parser")
        game_id_field = soup.select_one('form[name="form1"] input[type="hidden"][name="id_game"]')

        in_game = game_id_field is not None
        game_id = game_id_field.get("value", "").strip() if game_id_field else ""
        form = game_id_field.find_parent("form") if in_game else None
        role, own_status = GamePageParser.extract_own_role(soup)
        options = GamePageParser.extract_vote_options(form) if form is not None else []
        statuses, roles, own_name, zero_hp = GamePageParser._player_field(form if form is not None else soup)
        if own_status is None:
            own_status = statuses.get(GamePageParser.clean_text(display_name or own_name).casefold())

        return {
            "in_game": in_game,
            "game_id": game_id,
            "role": role if in_game else "",
            "own_status": own_status,
            "own_name": own_name,
            "statuses": statuses,
            "zero_hp": zero_hp,
            "visible_roles": roles,
            "options": options,
            "can_vote": bool(options),
            "vote_phase": GamePageParser.extract_vote_phase(soup) if in_game else "",
        }

    @staticmethod
    def extract_vote_phase(soup):
        label = soup.find(string=re.compile(r"^\s*чей\s+ход\s*:\s*$", re.I))
        cell = label.find_parent("td") if label else None
        phase = cell.find_next_sibling("td") if cell else None
        text = GamePageParser.clean_text(phase.get_text(" ")).casefold() if phase else ""
        if text.startswith(("ход честн", "наступил день", "день")):
            return "day"
        match = re.search(r"\bход\s+([^.!?]+)", text)
        if match:
            roles = tuple(role_key(part.strip()) for part in re.split(r"[,;/]|\s+и\s+", match[1]))
            if any(roles):
                return night_phase(tuple(dict.fromkeys(roles)))
        return ""

    @staticmethod
    def extract_own_role(soup):
        role, status = "", None
        for cell in GamePageParser._own_role_cells(soup):
            if not role and (role_span := cell.select_one("span.game2")) is not None:
                role = GamePageParser.clean_text(role_span.get_text())
            if status is None:
                status = GamePageParser._role_image_status(cell)
            if role and status is not None:
                break
        return role, status

    @staticmethod
    def _own_role_cells(soup):
        summary_row = soup.select_one("table.unselectable > tr, table.unselectable > tbody > tr")
        if summary_row is not None and summary_row.select_one("td.game_ramkat, td.game_ramkab") is None:
            tds = summary_row.find_all("td", recursive=False)
            if len(tds) >= 6:
                yield tds[5]

        for span in soup.select("span.text"):
            label = GamePageParser.clean_text(span.get_text()).casefold()
            has_normal_hint = "\u0440\u043e\u043b\u044c" in label and "\u0438\u0433\u0440" in label
            has_mojibake_hint = "\u00f0\u00be\u00f0\u00bb" in label and "\u00f0\u00b8\u00f0\u00b3" in label
            if not (has_normal_hint or has_mojibake_hint):
                continue
            td = span.find_parent("td")
            if td is None:
                continue
            role_td = td.find_next_sibling("td")
            if role_td is not None:
                yield role_td

    @staticmethod
    def _role_images(node):
        for img in node.select("img[src]"):
            # Saved game frames use a local src and keep the original role
            # path in srcset. A nickname, costume or clan badge is not a role.
            paths = [img["src"]]
            paths.extend(part.split()[0] for part in img.get("srcset", "").split(",") if part.strip())
            for path in paths:
                try:
                    src = urlsplit(path.strip())
                except ValueError:
                    continue
                if src.hostname not in _ROLE_IMAGE_HOSTS or not (image := _ROLE_IMAGE.fullmatch(src.path)):
                    continue
                stem = re.sub(r"_[muw]$", "", src.path.rsplit("/", 1)[-1][:-4].casefold())
                label = role_key(GamePageParser.clean_text(img.get("alt", ""))) or role_key(
                    GamePageParser.clean_text(img.get("title", ""))
                )
                # Standard, cats and dogs sets share role stems. The m/w/u
                # suffix identifies gender or a false passport, not the role.
                role = "" if stem in {"unknown", "hidden"} else _ROLE_ICONS.get(stem) or label
                yield image[1].casefold(), role
                break

    @staticmethod
    def _role_image_status(node):
        statuses = {status for status, _ in GamePageParser._role_images(node)}
        return next(iter(statuses)) if len(statuses) == 1 else None

    @staticmethod
    def visible_players(form):
        statuses, roles, own_name, _ = GamePageParser._player_field(form)
        return statuses, roles, own_name

    @staticmethod
    def _player_field(form):
        """Only read the role and status actually displayed on this player's form."""
        statuses, roles, own, zero_hp = {}, {}, [], set()
        for cell in form.select("td.game_ramkat"):
            span = cell.select_one("span.ch, span.ich") or cell.find("span", recursive=False)
            if span is None or not (nickname := GamePageParser.clean_text(span.get_text())):
                continue
            if "ich" in span.get("class", ()):
                own.append(nickname)
            name = nickname.casefold()
            row = cell.find_parent("tr")
            panel = row if row and len(row.select("td.game_ramkat")) == 1 else cell
            icons = set(GamePageParser._role_images(panel))
            if len(icons) == 1:
                status, role = icons.pop()
                statuses[name] = status
                if role:
                    roles[name] = role
            # Reputation can reach zero while a player is still able to vote.
            # Preserve stronger evidence (in particular a freeze) on the icon.
            health = cell.select_one("span.health")
            if health and re.fullmatch(r"[|\s]*0", health.get_text(strip=True)):
                zero_hp.add(name)
                if statuses.get(name) in (None, "alive"):
                    statuses[name] = "pending_jail"
        return statuses, roles, own[0] if len(own) == 1 else "", frozenset(zero_hp)

    @staticmethod
    def team_envelopes(payload):
        users = payload.get("u")
        if not isinstance(users, list):
            return {}
        colours = {}
        for item in users:
            if not isinstance(item, dict) or not isinstance(item.get("G"), dict) or not isinstance(item.get("n"), str):
                continue
            name = GamePageParser.clean_text(item["n"]).casefold()
            flags = [code for code in ("b", "r", "y") if item["G"].get(code) in (1, "1", True)]
            if name and len(flags) == 1:
                colours[name] = flags[0]
        return colours

    @staticmethod
    def player_status(form, display_name):
        nickname = GamePageParser.clean_text(display_name).casefold()
        statuses, _, _ = GamePageParser.visible_players(form)
        return statuses.get(nickname)

    @staticmethod
    def parse_display_name(page_html):
        soup = BeautifulSoup(page_html, "html.parser")
        for script in soup.find_all("script"):
            match = _DISPLAY_NAME.search(script.string or "")
            if match is not None:
                literal = match[1]
                try:
                    name = json.loads(literal) if literal.startswith('"') else ast.literal_eval(literal)
                except (SyntaxError, ValueError):
                    return ""
                return GamePageParser.clean_text(name)
        return ""

    @staticmethod
    def extract_vote_options(soup):
        options = []
        inputs = soup.select('td.game_ramkab input[type="radio"][name="vote"][value]')
        for radio in inputs:
            if radio.has_attr("disabled") or radio.find_parent("fieldset", disabled=True):
                continue
            value = radio.get("value", "").strip()
            vote_row = radio.find_parent("tr")
            if vote_row is None:
                continue
            player_row = vote_row.find_previous_sibling("tr")
            if player_row is None:
                continue
            name_span = player_row.select_one("td.game_ramkat > span")
            if name_span is None:
                continue
            name = GamePageParser.clean_text(name_span.get_text())
            if not name or not value:
                continue
            options.append({"name": name, "value": value})
        return options

    @staticmethod
    def parse_presence_payload(payload):
        if not isinstance(payload, dict):
            return {"in_party": False, "party_id": "", "location": ""}

        raw_party = str(payload.get("n", "")).strip()
        party_id = raw_party.lstrip("0") if re.fullmatch(r"[0-9]+", raw_party) else ""
        in_party = bool(party_id)

        location = GamePageParser.clean_text(str(payload.get("ul") or ""))
        location_origin = GamePageParser.clean_text(str(payload.get("ul_or") or ""))
        if in_party and location_origin:
            location = f"{location} ({location_origin})".strip()

        return {
            "in_party": in_party,
            "party_id": party_id,
            "location": location,
        }

    @staticmethod
    def parse_userlist_html(page_html):
        soup = BeautifulSoup(page_html, "html.parser")
        location_span = soup.select_one("#location")
        if location_span is None:
            return {"in_party": False, "party_id": "", "location": ""}

        party_id = ""
        anchor = location_span.select_one('a[href*="/log/"]')
        if anchor is not None:
            href = anchor.get("href", "")
            match = re.search(r"/log/(\d+)", href)
            if match:
                party_id = match.group(1)

        location_lines = list(location_span.stripped_strings)
        location = GamePageParser.clean_text(location_lines[0]) if location_lines else ""
        return {
            "in_party": bool(party_id),
            "party_id": party_id,
            "location": location,
        }
