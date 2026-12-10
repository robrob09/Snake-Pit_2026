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
        if own_status is None and display_name:
            own_status = GamePageParser.player_status(form if form is not None else soup, display_name)
        options = GamePageParser.extract_vote_options(form) if form is not None else []

        return {
            "in_game": in_game,
            "game_id": game_id,
            "role": role if in_game else "",
            "own_status": own_status if game_id or own_status != "alive" else None,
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
    def _role_image_status(node):
        statuses = set()
        for img in node.select("img[src]"):
            try:
                src = urlsplit(img["src"].strip())
                if src.hostname in _ROLE_IMAGE_HOSTS and (image := _ROLE_IMAGE.fullmatch(src.path)):
                    statuses.add(image[1].casefold())
            except ValueError:
                continue
        return next(iter(statuses)) if len(statuses) == 1 else None

    @staticmethod
    def player_status(form, display_name):
        nickname = GamePageParser.clean_text(display_name).casefold()
        names = [name for name in form.select("td.game_ramkat > span")
                 if GamePageParser.clean_text(name.get_text()).casefold() == nickname]
        if len(names) == 1 and (row := names[0].find_parent("tr")) is not None:
            if len(row.select("td.game_ramkat")) == 1:
                return GamePageParser._role_image_status(names[0].parent) or GamePageParser._role_image_status(row)
        return None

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
