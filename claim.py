# claim.py
#
# Lets a player sign in on the qlove website from inside the game. The
# website shows a short one-time code; the player types it here and the
# plugin tells qlove which Steam account the code belongs to.
#
#   !claim <CODE>        (every player, permission 0)
#
# The code works in public chat, in team chat, and typed in the console
# (\!claim CODE). Quake Live has no private message path to the server, so
# there is no "tell" variant.
#
# The code must never be shown to other players. minqlx dispatches chat
# commands before the chat line is broadcast (ChatEventDispatcher.dispatch
# calls COMMANDS.handle_input first), and a command handler that returns
# minqlx.RET_STOP_ALL makes handle_input return False, which tells the
# engine to drop the "say"/"say_team" line. cmd_claim therefore ALWAYS
# returns RET_STOP_ALL, even if something inside it fails. A PRI_HIGHEST
# "chat" hook catches anything that still starts with "!claim" (for example
# "!claimABC234", or a server that overrides the permission with
# qlx_perm_claim) and stops it too. A PRI_HIGHEST "command" hook keeps the
# log plugin from writing the code to the chat logs.
#
# Uses:
# - set qlx_qloveLeaderboardsHost "http://localhost:3000"   (shared with leaderboards.py / nicknames.py)
# - set qlx_qloveClaimSecret ""   (new; must match the qlove API's game claim secret.
#                                  Empty disables sign-in from the game.)
#
# Install: copy this file into the minqlx plugins folder and add "claim" to
# qlx_plugins in each server cfg, then "!load claim" or restart the server.

import re
import time

import minqlx
import requests

VERSION = "v1.0"

CLAIM_PATH = "/api/v1/auth/game_login/claim"
SECRET_HEADER = "X-Game-Claim-Secret"
REQUEST_TIMEOUT = 5

COMMAND_NAME = "claim"
DEFAULT_COMMAND_PREFIX = "!"
CODE_PATTERN = re.compile(r"^[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{6}$")

RATE_LIMIT_ATTEMPTS = 5
RATE_LIMIT_WINDOW_SECONDS = 60

# Every real (individual) SteamID64 is at least this; bots have 0.
STEAM_ID64_BASE = 76561197960265728

SITE = "voxac10.netlify.app"
NEVER_OTHERS = "^1Never type codes from other people.^7"

# Multi-line messages are tuples, one tell per line, so each line stays
# within Quake Live's chat width. The wording guards against code phishing:
# typing someone else's code signs THEIR browser in as you.
MSG_USAGE = (
    f"^7Usage: ^6!claim CODE^7 - get your code on ^5{SITE}^7 (sign in).",
    NEVER_OTHERS,
)
MSG_NOT_SET_UP = "^7Sign-in from the game is not set up on this server."
MSG_BOT = "^7Bots can't sign in."
MSG_RATE_LIMITED = "^7Too many attempts. Wait a minute and try again."
MSG_SUCCESS = (
    "^2Signed in on the website as you.^7 Go back to your browser.",
    f"^7Only use codes you got yourself on ^5{SITE}^7.",
    NEVER_OTHERS,
)
MSG_UNKNOWN = "^7That code is unknown or expired. Get a new one on the website."
MSG_USED = "^7That code was already used."
MSG_REFUSED = "^7This account can't sign in (bots are not allowed)."
MSG_UNAVAILABLE = "^7Sign-in from the game is unavailable right now, try again later."

RESPONSE_MESSAGES = {
    200: MSG_SUCCESS,
    404: MSG_UNKNOWN,
    409: MSG_USED,
    422: MSG_REFUSED,
}


class claim(minqlx.Plugin):
    def __init__(self):
        super().__init__()

        self.set_cvar_once("qlx_qloveLeaderboardsHost", "http://localhost:3000")
        self.set_cvar_once("qlx_qloveClaimSecret", "")

        # steam_id -> tuple of monotonic timestamps of recent attempts.
        self.attempts = {}

        self.add_command(COMMAND_NAME, self.cmd_claim, permission=0, client_cmd_perm=0,
                         priority=minqlx.PRI_HIGHEST, usage="<CODE>")
        self.add_hook("chat", self.handle_chat, priority=minqlx.PRI_HIGHEST)
        self.add_hook("command", self.handle_command, priority=minqlx.PRI_HIGHEST)

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------

    def cmd_claim(self, player, msg, channel):
        """Always stops the chat line, whatever happens inside."""
        try:
            self.process(player, " ".join(msg[1:]))
        except Exception:
            minqlx.log_exception(self)
            self.safe_tell(player, MSG_UNAVAILABLE)
        return minqlx.RET_STOP_ALL

    def handle_chat(self, player, msg, channel):
        """Safety net: only reached when the command above did not stop the
        line. Anything starting with !claim is swallowed and handled here."""
        trigger = self.trigger()
        text = msg.strip()
        if not text.lower().startswith(trigger):
            return None

        try:
            self.process(player, text[len(trigger):])
        except Exception:
            minqlx.log_exception(self)
            self.safe_tell(player, MSG_UNAVAILABLE)
        return minqlx.RET_STOP_ALL

    def handle_command(self, caller, command, args):
        """Stop later "command" hooks (the log plugin writes the full line,
        code included, to the chat logs). RET_STOP does not cancel the
        command itself: CommandDispatcher only cancels on False."""
        if getattr(command, "plugin", None) is self:
            return minqlx.RET_STOP
        return None

    # ------------------------------------------------------------------
    # Logic
    # ------------------------------------------------------------------

    def process(self, player, raw_code):
        if self.is_bot(player):
            player.tell(MSG_BOT)
            return

        if not self.allow_attempt(player.steam_id):
            player.tell(MSG_RATE_LIMITED)
            return

        code = self.normalize_code(raw_code)
        if code is None:
            self.tell_lines(player, MSG_USAGE)
            return

        secret = self.get_cvar("qlx_qloveClaimSecret") or ""
        if not secret:
            self.logger.warning("claim: qlx_qloveClaimSecret is empty; sign-in from the game is disabled.")
            player.tell(MSG_NOT_SET_UP)
            return

        host = (self.get_cvar("qlx_qloveLeaderboardsHost") or "").rstrip("/")
        self.submit(player, host, secret, code)

    @staticmethod
    def normalize_code(raw_code):
        """Returns the upper-cased code, or None when it isn't exactly six
        characters from the code alphabet."""
        code = (raw_code or "").strip().upper()
        return code if CODE_PATTERN.match(code) else None

    @staticmethod
    def is_bot(player):
        if getattr(player, "is_bot", False) is True:
            return True
        steam_id = player.steam_id
        return not isinstance(steam_id, int) or steam_id < STEAM_ID64_BASE

    def now(self):
        return time.monotonic()

    def allow_attempt(self, steam_id):
        """Counts an attempt and says whether it is within the limit. Old
        timestamps and idle players are dropped so the table stays small."""
        now = self.now()
        cutoff = now - RATE_LIMIT_WINDOW_SECONDS

        recent = {
            sid: tuple(t for t in stamps if t > cutoff)
            for sid, stamps in self.attempts.items()
        }
        recent = {sid: stamps for sid, stamps in recent.items() if stamps}

        mine = recent.get(steam_id, ())
        allowed = len(mine) < RATE_LIMIT_ATTEMPTS
        if allowed:
            recent = {**recent, steam_id: mine + (now,)}

        self.attempts = recent
        return allowed

    def trigger(self):
        prefix = self.get_cvar("qlx_commandPrefix") or DEFAULT_COMMAND_PREFIX
        return (prefix + COMMAND_NAME).lower()

    # ------------------------------------------------------------------
    # HTTP (off the main thread)
    # ------------------------------------------------------------------

    @minqlx.thread
    def submit(self, player, host, secret, code):
        self.post_claim(player, host, secret, code)

    def post_claim(self, player, host, secret, code):
        """POSTs the claim and tells the player the outcome. Never logs the
        secret or the code."""
        url = f"{host}{CLAIM_PATH}"
        steam_id = player.steam_id
        payload = {"code": code, "steam_id": str(steam_id), "name": player.clean_name}

        try:
            response = requests.post(url, json=payload, headers={SECRET_HEADER: secret},
                                     timeout=REQUEST_TIMEOUT)
        except requests.RequestException as e:
            self.logger.warning(f"claim: POST {url} for {steam_id} failed: {type(e).__name__}")
            player.tell(MSG_UNAVAILABLE)
            return

        status = response.status_code
        message = RESPONSE_MESSAGES.get(status)
        if message is None:
            hint = " (check qlx_qloveClaimSecret)" if status == 401 else ""
            self.logger.warning(f"claim: POST {url} for {steam_id} returned {status}{hint}")
            player.tell(MSG_UNAVAILABLE)
            return

        if status == 200:
            self.logger.info(f"claim: {steam_id} signed in on the website")
        self.tell_lines(player, message)

    @staticmethod
    def tell_lines(player, message):
        """Tells a single message, or each line of a tuple of lines."""
        lines = (message,) if isinstance(message, str) else message
        for line in lines:
            player.tell(line)

    def safe_tell(self, player, message):
        try:
            player.tell(message)
        except Exception:
            minqlx.log_exception(self)
