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
#   Join and sign in     (website button; automatic, or !yes in game)
#
# The website can also offer a Steam link of the form
#   steam://run/282440//+password CODE +connect ip:port
# The client then sends "password CODE" in its userinfo (our servers have
# no g_password, so it does nothing for access) and minqlx exposes it as
# player.cvars["password"]. When such a player has loaded, the plugin first
# tries an automatic claim bound to the player's IP ({auto: true, ip}): the
# API only accepts it when the browser that created the code had the same
# IP, so a link carrying someone else's code cannot sign THEIR browser in
# as this player. Outcomes:
#   200                    -> signed in, the player is told privately.
#   409 ip_mismatch        -> fall back to the !yes prompt.
#   404, 409 (other), 422  -> silent: a stale code from an earlier session.
#   429, 5xx, network, no IP, rate limited, no secret -> the !yes prompt.
# With the prompt the player types !yes, which claims the code through the
# exact same (non-automatic) path as "!claim CODE". The password stays set
# for the whole client session, so each (steam_id, code) pair is handled
# at most once per connection; codes that were signed in or turned out
# stale are remembered across reconnects and never tried again.
# The join messages (prompt and automatic sign-in confirmation) are shown
# JOIN_MESSAGE_DELAY_SECONDS after they are ready, after the message of the
# day, to whoever has the Steam ID by then.
# A prompt expires after 10 minutes or when the player disconnects. A
# disconnect also forgets the player's prompted pairs (map changes do not
# fire player_disconnect), so rejoining with the same code prompts again.
# !yes keeps the pending code until the claim reaches a final answer
# (signed in, unknown/expired, already used, refused, bot), so after a
# rate limit, an outage or a network error the player can just type !yes
# again.
#
# The HTTP request runs on a minqlx thread; its reply is delivered on the
# main thread (minqlx.next_frame) to whoever has that Steam ID at that
# moment, so a reply never goes to a different player who took the slot.
#
# essentials.py also has !yes (permission 2, passes the current vote).
# When the player has nothing to confirm and a vote is active, cmd_yes lets
# the command through untouched so that one keeps working.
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
from collections import OrderedDict

import minqlx
import requests

VERSION = "v1.3"

CLAIM_PATH = "/api/v1/auth/game_login/claim"
SECRET_HEADER = "X-Game-Claim-Secret"
REQUEST_TIMEOUT = 5

COMMAND_NAME = "claim"
DEFAULT_COMMAND_PREFIX = "!"
CODE_PATTERN = re.compile(r"^[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{6}$")

YES_COMMAND_NAME = "yes"
PASSWORD_CVAR = "password"
PENDING_TTL_SECONDS = 10 * 60
# The join sign-in messages (the !yes prompt, the automatic sign-in confirmation)
# wait this long, so they show after the message of the day (motd.py tells it 2 s
# after the player loaded) instead of being buried under it. Signing in and !yes
# themselves are not delayed.
JOIN_MESSAGE_DELAY_SECONDS = 4
PROMPTED_MAX = 1000
IP_MISMATCH_ERROR = "ip_mismatch"

RATE_LIMIT_ATTEMPTS = 5
RATE_LIMIT_WINDOW_SECONDS = 60
# Across all players, on top of the per-player limit.
GLOBAL_RATE_LIMIT_ATTEMPTS = 20

# Every real (individual) SteamID64 is at least this; bots have 0.
STEAM_ID64_BASE = 76561197960265728

SITE = "shanghaiql.netlify.app"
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

MSG_JOIN_PROMPT = (
    f"^3Website sign-in:^7 type ^2!yes^7 to sign in to ^5{SITE}^7.",
    "^7Only do this if YOU just clicked ^6Join and sign in^7 there.",
    "^1Never for links from other people.^7",
)
MSG_JOIN_CENTER = "^3Website sign-in:^7 type ^2!yes^7 in chat to confirm"
MSG_AUTO_SUCCESS_NAME = "^2Signed in on the website^7 as {name}^7."
MSG_AUTO_SUCCESS_WARNING = f"^7Only use ^6Join and sign in^7 on ^5{SITE}^7 yourself."
MSG_NOTHING_TO_CONFIRM = (
    "^7Nothing to confirm.",
    "^7To sign in on the website, get a code there and type ^6!claim CODE^7.",
)

RESPONSE_MESSAGES = {
    200: MSG_SUCCESS,
    404: MSG_UNKNOWN,
    409: MSG_USED,
    422: MSG_REFUSED,
    429: MSG_RATE_LIMITED,
}

# HTTP statuses that settle a code for good: a pending join sign-in is
# dropped. Anything else (429, 401, 5xx, network errors) keeps it.
FINAL_STATUSES = frozenset((200, 404, 409, 422))


class claim(minqlx.Plugin):
    def __init__(self):
        super().__init__()

        self.set_cvar_once("qlx_qloveLeaderboardsHost", "http://localhost:3000")
        self.set_cvar_once("qlx_qloveClaimSecret", "")

        # steam_id -> tuple of monotonic timestamps of recent attempts.
        self.attempts = {}
        # steam_id -> (code, monotonic timestamp) of a join sign-in waiting for !yes.
        self.pending = {}
        # (steam_id, code) pairs already prompted, oldest first, at most PROMPTED_MAX.
        self.prompted = OrderedDict()
        # (steam_id, code) pairs signed in or found stale by an automatic
        # claim; kept across reconnects, at most PROMPTED_MAX.
        self.used = OrderedDict()

        self.add_command(COMMAND_NAME, self.cmd_claim, permission=0, client_cmd_perm=0,
                         priority=minqlx.PRI_HIGHEST, usage="<CODE>")
        self.add_command(YES_COMMAND_NAME, self.cmd_yes, permission=0, client_cmd_perm=0,
                         priority=minqlx.PRI_HIGHEST)
        self.add_hook("player_loaded", self.handle_player_loaded)
        self.add_hook("player_disconnect", self.handle_player_disconnect)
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

    def cmd_yes(self, player, msg, channel):
        """Confirms a pending join sign-in. Stops the chat line, except when
        there is nothing to confirm and a vote is active (essentials' !yes)."""
        try:
            code = self.peek_pending(player.steam_id)
            if code is None:
                if self.is_vote_active():
                    return minqlx.RET_NONE
                self.tell_lines(player, MSG_NOTHING_TO_CONFIRM)
            else:
                self.process(player, code)
        except Exception:
            minqlx.log_exception(self)
            self.safe_tell(player, MSG_UNAVAILABLE)
        return minqlx.RET_STOP_ALL

    def handle_player_loaded(self, player):
        try:
            self.prompt_join_sign_in(player)
        except Exception:
            minqlx.log_exception(self)

    def handle_player_disconnect(self, player, reason):
        steam_id = getattr(player, "steam_id", None)
        self.pending = {sid: entry for sid, entry in self.pending.items() if sid != steam_id}
        self.prompted = OrderedDict((key, None) for key in self.prompted if key[0] != steam_id)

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
            self.settle_pending(player.steam_id, self.normalize_code(raw_code))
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

    def prompt_join_sign_in(self, player):
        """Handles a player who joined with a code in their password cvar:
        automatic IP-bound claim first, the !yes prompt as fallback. Each
        (steam_id, code) pair is handled once."""
        if self.is_bot(player):
            return

        cvars = getattr(player, "cvars", None) or {}
        code = self.normalize_code(cvars.get(PASSWORD_CVAR))
        if code is None:
            return

        key = (player.steam_id, code)
        if key in self.prompted or key in self.used:
            return

        self.remember_prompted(key)
        self.try_auto_claim(player, code)

    def try_auto_claim(self, player, code):
        """Starts the IP-bound automatic claim, or shows the !yes prompt
        when it can't be tried (no IP, rate limited, not set up)."""
        ip = self.player_ip(player)
        secret = self.get_cvar("qlx_qloveClaimSecret") or ""
        if not ip or not secret or not self.allow_attempt(player.steam_id):
            self.show_prompt(player, code)
            return

        host = (self.get_cvar("qlx_qloveLeaderboardsHost") or "").rstrip("/")
        self.submit_auto(player, host, secret, code, ip)

    def show_prompt(self, player, code):
        self.pending = {**self.live_pending(), player.steam_id: (code, self.now())}
        self.logger.debug(f"claim: join sign-in prompt for {player.steam_id}")
        self.tell_join(player.steam_id, MSG_JOIN_PROMPT, MSG_JOIN_CENTER, needs_pending=True)

    @minqlx.delay(JOIN_MESSAGE_DELAY_SECONDS)
    def tell_join(self, steam_id, lines, center=None, needs_pending=False):
        """Main thread, after the message of the day: tells a join sign-in
        message to whoever has this Steam ID now, if they are still here.
        needs_pending (the !yes prompt): only if there is still something to
        confirm (not after a disconnect, or once the code was settled). The
        sign-in confirmation goes to whoever has the Steam ID: it is true for
        that account whichever session reads it."""
        try:
            if needs_pending and self.peek_pending(steam_id) is None:
                return
            player = self.player(steam_id)
            if player is None:
                return
            self.tell_lines(player, lines)
            if center:
                player.center_print(center)
        except Exception:
            minqlx.log_exception(self)

    @staticmethod
    def player_ip(player):
        """The player's IP without a port, or "" when unknown."""
        ip = getattr(player, "ip", "") or ""
        if not isinstance(ip, str):
            return ""
        return ip.strip().split(":")[0]

    def remember_prompted(self, key):
        self.prompted = self.bounded_add(self.prompted, key)

    def remember_used(self, key):
        self.used = self.bounded_add(self.used, key)

    @staticmethod
    def bounded_add(pairs, key):
        """A copy of pairs with key added, keeping the newest PROMPTED_MAX."""
        updated = OrderedDict(pairs)
        updated[key] = None
        while len(updated) > PROMPTED_MAX:
            updated.popitem(last=False)
        return updated

    def live_pending(self):
        """Pending entries younger than PENDING_TTL_SECONDS."""
        cutoff = self.now() - PENDING_TTL_SECONDS
        return {sid: entry for sid, entry in self.pending.items() if entry[1] > cutoff}

    def peek_pending(self, steam_id):
        """Returns the player's pending code without removing it, or None
        when there is none or it expired. Expired entries are dropped."""
        self.pending = self.live_pending()
        entry = self.pending.get(steam_id)
        return entry[0] if entry else None

    def settle_pending(self, steam_id, code):
        """Drops the player's pending join sign-in if it is for this code."""
        self.pending = {
            sid: entry for sid, entry in self.pending.items()
            if not (sid == steam_id and entry[0] == code)
        }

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
        total = sum(len(stamps) for stamps in recent.values())
        allowed = len(mine) < RATE_LIMIT_ATTEMPTS and total < GLOBAL_RATE_LIMIT_ATTEMPTS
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
        """POSTs the claim (on the minqlx thread) and hands the outcome to
        the main thread. Never logs the secret or the code."""
        url = f"{host}{CLAIM_PATH}"
        steam_id = player.steam_id
        payload = {"code": code, "steam_id": str(steam_id), "name": player.clean_name}

        try:
            response = requests.post(url, json=payload, headers={SECRET_HEADER: secret},
                                     timeout=REQUEST_TIMEOUT)
        except requests.RequestException as e:
            self.logger.warning(f"claim: POST {url} for {steam_id} failed: {type(e).__name__}")
            self.deliver(steam_id, code, MSG_UNAVAILABLE, False)
            return

        status = response.status_code
        message = RESPONSE_MESSAGES.get(status)
        if message is None:
            hint = " (check qlx_qloveClaimSecret)" if status == 401 else ""
            self.logger.warning(f"claim: POST {url} for {steam_id} returned {status}{hint}")
            message = MSG_UNAVAILABLE

        if status == 200:
            self.logger.info(f"claim: {steam_id} signed in on the website")
        self.deliver(steam_id, code, message, status in FINAL_STATUSES)

    @minqlx.next_frame
    def deliver(self, steam_id, code, message, final):
        """Main thread: settles the pending join sign-in on a final answer
        and tells the player, if they are still on the server."""
        try:
            if final:
                self.settle_pending(steam_id, code)
            player = self.player(steam_id)
            if player is not None:
                self.tell_lines(player, message)
        except Exception:
            minqlx.log_exception(self)

    @minqlx.thread
    def submit_auto(self, player, host, secret, code, ip):
        self.post_auto_claim(player, host, secret, code, ip)

    def post_auto_claim(self, player, host, secret, code, ip):
        """POSTs the IP-bound automatic claim (on the minqlx thread) and
        hands the outcome ("signed_in", "prompt" or "stale") to the main
        thread. Never logs the secret, the code or the IP."""
        url = f"{host}{CLAIM_PATH}"
        steam_id = player.steam_id
        payload = {"code": code, "steam_id": str(steam_id), "name": player.clean_name,
                   "auto": True, "ip": ip}

        try:
            response = requests.post(url, json=payload, headers={SECRET_HEADER: secret},
                                     timeout=REQUEST_TIMEOUT)
        except requests.RequestException as e:
            self.logger.warning(f"claim: auto POST {url} for {steam_id} failed: {type(e).__name__}")
            self.deliver_auto(steam_id, code, "prompt")
            return

        outcome = self.auto_outcome(response)
        if outcome == "signed_in":
            self.logger.info(f"claim: {steam_id} signed in on the website (auto)")
        elif outcome == "prompt" and response.status_code != 409:
            hint = " (check qlx_qloveClaimSecret)" if response.status_code == 401 else ""
            self.logger.warning(f"claim: auto POST {url} for {steam_id} returned {response.status_code}{hint}")
        self.deliver_auto(steam_id, code, outcome)

    @staticmethod
    def auto_outcome(response):
        status = response.status_code
        if status == 200:
            return "signed_in"
        if status in (404, 422):
            return "stale"
        if status == 409:
            try:
                error = (response.json() or {}).get("error")
            except (ValueError, AttributeError):
                error = None
            # Unreadable 409: prompt, so the player can still confirm.
            return "stale" if error and error != IP_MISMATCH_ERROR else "prompt"
        return "prompt"

    @minqlx.next_frame
    def deliver_auto(self, steam_id, code, outcome):
        """Main thread: acts on the automatic claim's outcome for whoever has
        this Steam ID now, if they are still on the server."""
        try:
            if outcome in ("signed_in", "stale"):
                self.remember_used((steam_id, code))
                self.settle_pending(steam_id, code)
            player = self.player(steam_id)
            if player is None:
                return
            if outcome == "signed_in":
                self.tell_join(steam_id, (MSG_AUTO_SUCCESS_NAME.format(name=player.clean_name),
                                          MSG_AUTO_SUCCESS_WARNING))
            elif outcome == "prompt":
                self.show_prompt(player, code)
        except Exception:
            minqlx.log_exception(self)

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
