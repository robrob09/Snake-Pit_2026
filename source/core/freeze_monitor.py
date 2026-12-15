from dataclasses import dataclass

from .freeze import FreezeTimeline, build_freeze_timeline, can_have_boss
from .log_parser import clean
from .parties import CATALOGUE_INTERVAL, CurrentParty


@dataclass(frozen=True)
class FreezeRequest:
    generation: int
    game_id: str = ""
    follow: bool = True


@dataclass(frozen=True)
class FreezePartyView:
    parties: tuple[CurrentParty, ...]
    game_id: str
    timeline: FreezeTimeline | None = None
    stale: bool = False
    status: str = ""
    catalogue_stale: bool = False


class FreezeMonitor:
    def __init__(self, client):
        self.client = client
        self._catalogue = ()
        self._catalogue_stale = False
        self._catalogue_at = 0
        self._eligibility = {}
        self._probe_at = {}
        self._nickname = ""
        self._identity_at = 0
        self._request = None
        self._own_id = ""
        self._selected = ""
        self._log = self._timeline = None
        self._log_at = 0
        self._stale = False
        self._status = ""

    def _refresh_catalogue(self, now):
        result = self.client.fetch_current_parties()
        parties = result.get("all_parties", result.get("parties")) if result["ok"] else None
        self._catalogue_stale = parties is None
        self._catalogue_at = now + max(CATALOGUE_INTERVAL, result.get("retry_after", 0))
        if parties is not None:
            self._catalogue = parties
            active = {party.game_id for party in parties}
            self._eligibility = {gid: value for gid, value in self._eligibility.items() if gid in active}
            self._probe_at = {gid: when for gid, when in self._probe_at.items() if gid in active}

    def _record_eligibility(self, log):
        allowed = False if log.is_over else can_have_boss(log)
        if allowed is not None:
            self._eligibility[log.game_id] = allowed

    def _probe_party(self, ordered, now):
        # The catalogue has no constructor flag. Resolve each party from
        # its log, spreading the initial reads across polls.
        for party in ordered:
            game_id = party.game_id
            if game_id == self._own_id or game_id in self._eligibility or now < self._probe_at.get(game_id, 0):
                continue
            result = self.client.fetch_log_state(game_id)
            if (result["ok"] and result["log"].game_id == game_id
                    and not getattr(result.get("receipt"), "cached", False)):
                self._record_eligibility(result["log"])
            self._probe_at[game_id] = now + max(CATALOGUE_INTERVAL, result.get("retry_after", 0))
            return

    def _accept_log(self, log, timeline):
        if self._log:
            if (self._log.complete and not log.complete) or (self._log.is_over and not log.is_over):
                self._stale = not self._log.is_over
                return
        if self._log is not log or timeline is not None and timeline is not self._timeline:
            self._log = log
            self._timeline = timeline if timeline is not None else build_freeze_timeline(log, public_only=not log.is_over)
        self._record_eligibility(log)
        self._status = ""
        self._stale = not log.complete

    def _refresh_log(self, now):
        result = self.client.fetch_log_state(self._selected)
        if result["ok"] and result["log"].game_id == self._selected:
            if getattr(result.get("receipt"), "cached", False):
                self._stale = True
            else:
                self._accept_log(result["log"], result.get("freeze_timeline"))
        elif self._log is None and result.get("http_status") in (404, 410):
            self._status = "Party log not found."
            self._log_at = float("inf") if not self._request.follow else now + CATALOGUE_INTERVAL
            return
        else:
            self._stale = True
        self._log_at = now + max(0.5, result.get("retry_after", 0)) if self._stale else 0

    def poll(self, request, presence, recent_own_id, finals, now, *, still_open):
        own_id = presence.get("party_id") or ""
        if own_id != self._own_id:
            self._own_id = own_id
            self._catalogue_at = self._identity_at = 0
            self._log_at = 0
        if request != self._request:
            self._request = request
            self._log_at = 0
        if now >= self._catalogue_at:
            self._refresh_catalogue(now)
        if not still_open():
            return None
        if nickname := presence.get("nickname"):
            self._nickname = nickname
        elif request.follow and not own_id and now >= self._identity_at and self._catalogue:
            identity = self.client.fetch_display_name()
            if identity["ok"]:
                self._nickname = identity["nickname"]
            self._identity_at = now + max(CATALOGUE_INTERVAL, identity.get("retry_after", 0))
        if not still_open():
            return None
        own_log = presence.get("log")
        if own_id and own_log and own_log.game_id == own_id:
            self._record_eligibility(own_log)
        for log, _ in finals.values():
            self._record_eligibility(log)
        nickname = clean(self._nickname).casefold()
        own_parties = tuple(p for p in self._catalogue if p.game_id == recent_own_id or nickname in p.names)
        own_ids = {party.game_id for party in own_parties}
        other_parties = tuple(p for p in self._catalogue if p.game_id not in own_ids)
        ordered = (*own_parties, *other_parties)

        selected = own_id if request.follow else request.game_id
        self._probe_party(ordered, now)
        if not still_open():
            return None
        if request.follow and not selected:
            selected = next((p.game_id for p in ordered if self._eligibility.get(p.game_id)), "")

        if selected != self._selected:
            self._selected = selected
            self._log = self._timeline = None
            self._log_at = 0
            self._stale = False
            self._status = ""
        if selected == own_id and selected:
            if own_log and own_log.game_id == selected:
                self._accept_log(own_log, presence.get("freeze_timeline"))
            self._stale = self._stale or bool(presence.get("stale"))
        elif selected in finals and (self._log is None or not self._log.is_over or not self._log.complete):
            self._accept_log(*finals[selected])
        elif selected and not (self._log and self._log.is_over and self._log.complete) and now >= self._log_at:
            self._refresh_log(now)

        if request.follow and selected and selected != own_id and self._eligibility.get(selected) is False:
            # The log can finish before the site updates its current games.
            # Reconsider the remaining parties on the next poll.
            selected, timeline, stale, status = "", None, False, ""
        else:
            timeline, stale, status = self._timeline, self._stale, self._status
        if stale and timeline is None:
            status = "The log is temporarily unavailable."
        elif request.follow and not selected and self._catalogue_stale:
            status = "The party list is out of date."
        parties = tuple(p for p in self._catalogue if self._eligibility.get(p.game_id))
        return FreezePartyView(parties, selected, timeline, stale, status, self._catalogue_stale)
