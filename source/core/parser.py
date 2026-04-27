import re

from bs4 import BeautifulSoup, Comment, Declaration, NavigableString, ProcessingInstruction, Tag


class GamePageParser:

    @staticmethod
    def clean_text(text):
        return " ".join(text.split())

    @staticmethod
    def parse(page_html):
        soup = BeautifulSoup(page_html, "html.parser")
        game_id_field = soup.select_one('form[name="form1"] input[type="hidden"][name="id_game"]')

        in_game = game_id_field is not None
        game_id = game_id_field.get("value", "").strip() if game_id_field else ""
        role = ""
        options = []

        if in_game:
            role = GamePageParser.extract_role(soup)
            options = GamePageParser.extract_vote_options(soup)

        return {
            "in_game": in_game,
            "game_id": game_id,
            "role": role,
            "options": options,
            "can_vote": bool(options),
        }

    @staticmethod
    def extract_role(soup):
        # Primary extraction: top summary row has 3 label/value pairs,
        # where the last value is the player's current role.
        summary_row = soup.select_one("table.unselectable > tr, table.unselectable > tbody > tr")
        if summary_row is not None:
            tds = summary_row.find_all("td", recursive=False)
            if len(tds) >= 6:
                role_span = tds[5].select_one("span.game2")
                if role_span is not None:
                    role_text = GamePageParser.clean_text(role_span.get_text())
                    if role_text:
                        return role_text

        # Fallback extraction: search for a nearby label that resembles "role in game".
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
            if role_td is None:
                continue
            role_span = role_td.select_one("span.game2")
            if role_span is None:
                continue
            role_text = GamePageParser.clean_text(role_span.get_text())
            if role_text:
                return role_text
        return ""

    @staticmethod
    def extract_vote_options(soup):
        options = []
        inputs = soup.select('td.game_ramkab input[type="radio"][name="vote"][value]')
        for radio in inputs:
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
        party_id = raw_party if raw_party.isdigit() and int(raw_party) > 0 else ""
        in_party = bool(party_id)

        location = GamePageParser.clean_text(str(payload.get("ul", "")))
        location_origin = GamePageParser.clean_text(str(payload.get("ul_or", "")))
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


class LogPageParser:
    VOID_TAGS = {
        "br",
        "img",
        "hr",
        "meta",
        "link",
        "input",
        "area",
        "base",
        "col",
        "embed",
        "param",
        "source",
        "track",
        "wbr",
    }
    GAME_OVER_PHRASES = (
        "\u0437\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u0430",
        "\u00f0\u00b7\u00f0\u00b0\u00f0\u00b2\u00f0\u00b5\u00f1\u20ac\u00f1\u02c6\u00f0\u00b5\u00f0\u00bd\u00f0\u00b0",
    )

    @staticmethod
    def extract_players_list(page_html):
        soup = BeautifulSoup(page_html, "html.parser")
        players_list = {}
        for td in soup.select("td.align-middle.plus-size"):
            name = td.get_text(strip=True)
            if name:
                players_list[name] = -1
        return players_list

    @staticmethod
    def _format_start_tag(tag):
        if not tag.attrs:
            return f"<{tag.name}>"
        parts = []
        for key, value in tag.attrs.items():
            if isinstance(value, list):
                value = " ".join(value)
            parts.append(f'{key}="{value}"')
        return f"<{tag.name} {' '.join(parts)}>"

    @staticmethod
    def _process_nodes(nodes, result):
        for node in nodes:
            if isinstance(node, (Comment, Declaration, ProcessingInstruction)):
                result.append(str(node))
            elif isinstance(node, NavigableString):
                text = str(node)
                if text.strip():
                    result.append(text)
            elif isinstance(node, Tag):
                if node.name in LogPageParser.VOID_TAGS:
                    result.append(LogPageParser._format_start_tag(node))
                    if node.contents:
                        LogPageParser._process_nodes(node.contents, result)
                else:
                    result.append(str(node))

    @staticmethod
    def extract_is_over(page_html):
        soup = BeautifulSoup(page_html, "html.parser")
        root = soup.select_one("small")
        if root is None:
            return False

        result = []
        LogPageParser._process_nodes(root.contents, result)
        for item in result:
            lowered = item.lower()
            for phrase in LogPageParser.GAME_OVER_PHRASES:
                if phrase in lowered:
                    return True
        return False
