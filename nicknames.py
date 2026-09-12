# nicknames.py
#
# Lets an admin see every nickname a player has used on this server, as
# recorded by qlove from the PLAYER_CONNECT and PLAYER_STATS events.
#
# Uses:
# - set qlx_qloveLeaderboardsHost "http://localhost:3000"   (shared with leaderboards.py)
#
# Commands:
# - !nicks <steam_id | client id | part of a name>   (admin, permission 3)

import minqlx
import requests

VERSION = "v1.0"

STEAM_ID_LENGTH = 17
REQUEST_TIMEOUT = 5
PERMISSION_LEVEL = 3


class nicknames(minqlx.Plugin):
    def __init__(self):
        super().__init__()

        self.set_cvar_once("qlx_qloveLeaderboardsHost", "http://localhost:3000")

        self.add_command("nicks", self.cmd_nicks, permission=PERMISSION_LEVEL,
                         usage="<steam_id | client id | name>")

    def cmd_nicks(self, player, msg, channel):
        if len(msg) < 2:
            return minqlx.RET_USAGE

        query = " ".join(msg[1:])
        steam_id = self.resolve_steam_id(query)
        if steam_id is None:
            player.tell(f"^7No connected player matches ^2{query}^7. Use a full steam id for players who are offline.")
            return

        self.fetch_nicknames(player, steam_id)

    def resolve_steam_id(self, query):
        """A 17-digit number is a steam id; a shorter number is a client id;
        anything else is part of a name. Returns None when nobody matches
        or more than one connected player does."""
        query = query.strip()

        if query.isdigit() and len(query) == STEAM_ID_LENGTH:
            return int(query)

        if query.isdigit():
            target = self.player(int(query))
            return target.steam_id if target else None

        matches = self.find_player(query)
        if len(matches) != 1:
            return None
        return matches[0].steam_id

    @minqlx.thread
    def fetch_nicknames(self, player, steam_id):
        self.lookup(player, steam_id)

    def lookup(self, player, steam_id):
        """Ask qlove for the nick history and tell the caller. Runs off the
        main thread; everything here is safe to call from one."""
        host = self.get_cvar("qlx_qloveLeaderboardsHost")
        url = f"{host}/api/v1/players/nicknames?steam_id={steam_id}"

        try:
            response = requests.get(url, timeout=REQUEST_TIMEOUT)
        except requests.RequestException as e:
            self.logger.warning(f"nicknames: {url} failed: {e}")
            player.tell("^1Could not reach qlove^7 to look up nicknames. Try again in a moment.")
            return

        if response.status_code == 404:
            player.tell(f"^7Steam id ^5{steam_id}^7 is not known to qlove.")
            return

        if response.status_code != 200:
            self.logger.warning(f"nicknames: {url} returned {response.status_code}")
            player.tell(f"^1qlove answered {response.status_code}^7 while looking up nicknames.")
            return

        try:
            data = response.json().get("data") or {}
        except ValueError as e:
            self.logger.warning(f"nicknames: {url} returned an unreadable body: {e}")
            player.tell("^1qlove gave an unreadable answer^7 while looking up nicknames.")
            return

        self.show(player, data)

    def show(self, player, data):
        nicks = data.get("nicknames") or []
        name = data.get("name", "?")
        steam_id = data.get("steam_id", "?")

        if not nicks:
            player.tell(f"^7No nicknames recorded for ^2{name}^7 (^5{steam_id}^7) yet.")
            return

        player.tell(f"^7Nicknames for {name}^7 (^5{steam_id}^7), most recent first:")
        for nick in nicks:
            player.tell(f"  {nick.get('name', '?')}^7  {self.day(nick.get('first_seen_at'))} → {self.day(nick.get('last_seen_at'))}  ^3x{nick.get('times_seen', '?')}")

    @staticmethod
    def day(timestamp):
        """'2026-09-10T10:00:00.000Z' -> '2026-09-10'. The API always sends
        ISO 8601, so the date is the first ten characters."""
        return (timestamp or "")[:10] or "?"
