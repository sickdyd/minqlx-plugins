# seasons.py
#
# The seasons in game, in chat only (never centre-print):
#   !tier [name]   your place on the current season's board (or another player's), from qlove
#   cards earned   when a match ends, the cards its players just earned are told in chat, one short line
#                  each, for the players on this server only
#
# qlove holds the rules and the cards (GET /api/v1/seasons/tier and /api/v1/seasons/announcements); this
# plugin only asks and prints. The HTTP requests run on minqlx threads, so the game never waits for qlove,
# and their replies are printed back on the game's thread (minqlx.next_frame).
#
# Uses:
# - set qlx_qloveLeaderboardsHost "http://localhost:3000"   (shared with leaderboards.py / claim.py / webchat.py)
#
# Install: copy this file into the minqlx plugins folder, add "seasons" to qlx_plugins in the server cfg,
# then "!load seasons" or restart the server.

import re
import threading
import time
from datetime import datetime, timedelta, timezone

import minqlx
import requests

VERSION = "v1.0"

TIER_PATH = "/api/v1/seasons/tier"
ANNOUNCE_PATH = "/api/v1/seasons/announcements"
REQUEST_TIMEOUT = (1, 3)   # connect, read
ANNOUNCE_DELAY = 30        # seconds after a match ends: qlove counts the match first
TIER_COOLDOWN = 10         # seconds between one player's !tier
MAX_NAME = 32
MAX_LINES = 6              # cards told after one match at most (the rest: "and N more")
REMEMBERED = 512

TIERS = {"king": "Nightmare", "diamond": "Hardcore", "gold": "Hurt Me Plenty", "silver": "Bring It On", "bronze": "I Can Win"}
TIER_COLOURS = {"king": "^1", "diamond": "^5", "gold": "^3", "silver": "^7", "bronze": "^8"}
# colour codes and characters that could break or fake a chat line
COLOURS = re.compile(r"\^.")
UNSAFE = re.compile(r"[\x00-\x1f\x7f\"]")


def plain(text, limit=MAX_NAME):
    """A name from the API for a chat line: no colours, no control characters, not too long."""
    cleaned = UNSAFE.sub("", COLOURS.sub("", str(text or ""))).strip()
    return (cleaned[:limit - 1] + "…") if len(cleaned) > limit else (cleaned or "?")


def place_line(name, data):
    """The !tier reply for a player's place (qlove's seasons/tier answer)."""
    season = data.get("season")
    if not season:
        return "^7The seasons start on 1 January."
    if "rank" in data:
        tier = data.get("tier", "")
        colour = TIER_COLOURS.get(tier, "^7")
        return "{}^7: {}{}^7, #{} of {} in {} ({} games)".format(
            name, colour, TIERS.get(tier, tier), data["rank"], data["of"], season, data.get("games", 0))
    return "{}^7: {}/{} games to be ranked in {}.".format(name, data.get("placement", 0), data.get("needs", 10), season)


def card_lines(cards, here):
    """The chat lines for newly earned cards, of the players on this server only (steam ids in `here`)."""
    mine = [c for c in cards if str(c.get("steam_id")) in here]
    lines = ["^7{} earned ^3{}^7.".format(plain(c.get("name")), plain(c.get("title") or c.get("badge"), 48)) for c in mine[:MAX_LINES]]
    if len(mine) > MAX_LINES:
        lines.append("^7...and {} more cards.".format(len(mine) - MAX_LINES))
    return lines


class seasons(minqlx.Plugin):
    def __init__(self):
        super().__init__()
        self.set_cvar_once("qlx_qloveLeaderboardsHost", "http://localhost:3000")
        self._told = []                       # (steam id, card, period) already told, oldest first
        self._since = datetime.now(timezone.utc) - timedelta(minutes=1)
        self._asked = {}                      # steam id -> when they last asked !tier
        self._lock = threading.Lock()         # _told and _since: the threads that ask qlove share them

        self.add_command("tier", self.cmd_tier, usage="[name]")
        self.add_hook("game_end", self.handle_game_end)

    def host(self):
        return (self.get_cvar("qlx_qloveLeaderboardsHost") or "").rstrip("/")

    # ---- !tier -------------------------------------------------------------------------------
    def cmd_tier(self, player, msg, channel):
        target = player
        if len(msg) > 1:
            target = self.find_one(" ".join(msg[1:]))
            if target is None:
                channel.reply("^7No player matches that name.")
                return minqlx.RET_STOP_ALL
        now = time.monotonic()
        if now - self._asked.get(player.steam_id, -TIER_COOLDOWN) < TIER_COOLDOWN:
            return minqlx.RET_STOP_ALL   # once every TIER_COOLDOWN seconds: one player can't flood qlove
        self._asked[player.steam_id] = now
        self.ask_tier(self.host(), str(target.steam_id), target.name, channel)
        return minqlx.RET_STOP_ALL

    def find_one(self, text):
        found = self.find_player(text)
        return found[0] if len(found) == 1 else None

    @minqlx.thread
    def ask_tier(self, host, steam_id, name, channel):
        data = self.get(host, TIER_PATH, {"steam_id": steam_id})
        line = place_line(name, data) if data is not None else "^7The seasons can't be reached right now."
        minqlx.next_frame(channel.reply)(line)

    # ---- cards earned ------------------------------------------------------------------------
    def handle_game_end(self, data):
        here = {str(p.steam_id) for p in self.players()}
        self.announce_later(here)

    @minqlx.delay(ANNOUNCE_DELAY)
    def announce_later(self, here):
        self.ask_cards(self.host(), here)   # the cvar is read here, on the game's thread

    @minqlx.thread
    def ask_cards(self, host, here):
        with self._lock:
            since = self._since
        cards = self.get(host, ANNOUNCE_PATH, {"since": since.isoformat()})
        if not cards:
            return
        with self._lock:
            fresh = [c for c in cards if self.remember((str(c.get("steam_id")), c.get("badge"), c.get("period")))]
            self._since = max([self._since] + [parse_time(c.get("at")) for c in cards])
        lines = card_lines(fresh, here)
        if lines:
            minqlx.next_frame(self.tell_all)(lines)

    def tell_all(self, lines):
        for line in lines:
            self.msg(line)

    def remember(self, key):
        """True the first time a card is seen (so a card is told once, however often it's asked for)."""
        if key in self._told:
            return False
        self._told.append(key)
        del self._told[:-REMEMBERED]
        return True

    # ---- qlove -------------------------------------------------------------------------------
    def get(self, host, path, params):
        """qlove's `data`, or None when it can't be reached or answers badly (logged, never raised)."""
        try:
            response = requests.get(host + path, params=params, timeout=REQUEST_TIMEOUT)
            if response.status_code != 200:
                self.logger.warning("seasons: %s answered %s", path, response.status_code)
                return None
            return response.json().get("data")
        except (requests.RequestException, ValueError) as e:
            self.logger.warning("seasons: %s failed: %s", path, e)
            return None


def parse_time(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc) - timedelta(minutes=1)
