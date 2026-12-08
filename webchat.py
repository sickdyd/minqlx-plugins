# webchat.py
#
# Sends this server's public chat to qlove, which shows it on the website as
# a batched toast. Only what everyone in the game can already read leaves the
# server:
#   - public chat only (never team or spectator chat),
#   - no bots, and no commands (lines starting with "!", "/" or the server's
#     qlx_commandPrefix; claim.py also stops !claim lines at PRI_HIGHEST),
#   - nothing that may carry a sign-in code: no line mentioning "claim" and
#     no line that is a lone 6-character code,
#   - at most one line per player every PLAYER_GAP_SECONDS.
#
# The hook runs at PRI_LOWEST, after every plugin that may stop a line (mutes,
# filters). RET_STOP and RET_STOP_ALL keep a line from reaching it; RET_STOP_EVENT
# hides the line in the game but still runs later hooks, so the hook also reads
# the dispatcher's return_value and sends nothing once an earlier handler has
# stopped the event. (A plugin hooked at PRI_LOWEST and loaded after this one
# can still stop a line it has already sent.)
#
# The HTTP request runs on a minqlx thread so chat never waits for qlove.
#
# Uses:
# - set qlx_qloveLeaderboardsHost "http://localhost:3000"   (shared with leaderboards.py / claim.py)
# - set qlx_webchatSecret ""   (must match the qlove API's LIVE_CHAT_SECRET;
#                               empty sends nothing)
#
# Install: copy this file into the minqlx plugins folder, add "webchat" to
# qlx_plugins in the server cfg, then "!load webchat" or restart the server.

import re
import time

import minqlx
import requests

VERSION = "v1.0"

CHAT_PATH = "/api/v1/live_chat"
SECRET_HEADER = "X-Live-Chat-Secret"
REQUEST_TIMEOUT = (1, 2)   # connect, read: a hung qlove never piles up threads for long
PLAYER_GAP_SECONDS = 2
MAX_MESSAGE = 150
REMEMBERED_PLAYERS = 256

# Every real (individual) SteamID64 is at least this; bots have 0.
STEAM_ID64_BASE = 76561197960265728
COLOUR = re.compile(r"\^\d")
# the characters of a !claim sign-in code (see claim.py)
LONE_CODE = re.compile(r"^[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{6}$", re.IGNORECASE)


class webchat(minqlx.Plugin):
    def __init__(self, clock=time.monotonic):
        super().__init__()
        self.set_cvar_once("qlx_qloveLeaderboardsHost", "http://localhost:3000")
        self.set_cvar_once("qlx_webchatSecret", "")

        self._clock = clock
        self._last_line = {}

        self.add_hook("chat", self.handle_chat, priority=minqlx.PRI_LOWEST)

    def handle_chat(self, player, msg, channel):
        if channel != minqlx.CHAT_CHANNEL or self.stopped() or not self.shareable(player, msg):
            return
        secret = self.get_cvar("qlx_webchatSecret")
        if not secret or self.too_soon(player.steam_id):
            return

        payload = {
            "name": player.name,
            "message": msg.strip()[:MAX_MESSAGE],
            "steam_id": str(player.steam_id),
            "server": self.get_cvar("sv_hostname"),
        }
        self.send(self.get_cvar("qlx_qloveLeaderboardsHost"), secret, payload)

    @staticmethod
    def stopped():
        """True when an earlier chat handler returned RET_STOP_EVENT: the
        line is hidden in the game, so it must not reach the website."""
        return getattr(minqlx.EVENT_DISPATCHERS["chat"], "return_value", True) is False

    def shareable(self, player, msg):
        if player is None or player.steam_id < STEAM_ID64_BASE:
            return False
        text = COLOUR.sub("", msg or "").strip()
        prefixes = ("!", "/", self.get_cvar("qlx_commandPrefix") or "!")
        return (bool(text) and not text.startswith(prefixes)
                and "claim" not in text.lower() and not LONE_CODE.match(text))

    def too_soon(self, steam_id):
        """True when this player's last line was sent under PLAYER_GAP_SECONDS
        ago; otherwise remembers now as their last line."""
        now = self._clock()
        last = self._last_line.pop(steam_id, None)
        if last is not None and now - last < PLAYER_GAP_SECONDS:
            self._last_line[steam_id] = last
            return True
        self._last_line[steam_id] = now
        while len(self._last_line) > REMEMBERED_PLAYERS:
            del self._last_line[next(iter(self._last_line))]
        return False

    @minqlx.thread
    def send(self, host, secret, payload):
        self.post(host, secret, payload)

    def post(self, host, secret, payload):
        """Runs off the main thread. Failures are logged and dropped: chat on
        the website is best effort."""
        url = f"{(host or '').rstrip('/')}{CHAT_PATH}"
        try:
            response = requests.post(url, json=payload, headers={SECRET_HEADER: secret},
                                     timeout=REQUEST_TIMEOUT)
        except requests.RequestException as e:
            self.logger.warning(f"webchat: {CHAT_PATH} failed: {e}")
            return
        if response.status_code >= 400:
            self.logger.warning(f"webchat: {CHAT_PATH} returned {response.status_code}")
