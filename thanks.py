# thanks.py
#
# Says thank you to one particular player: when they arrive, and at the end of
# every game they took part in.
#
# The player and the wording are cvars rather than literals, so this needs no
# editing to thank somebody else, or to stop.
#
# Uses:
# - set qlx_thanks_steam_id "76561199864767452"
# - set qlx_thanks_message "^3thanks tanc"

import minqlx

VERSION = "v1.1"

# Wait this long after they load before saying it. A message sent the instant
# player_loaded fires arrives while the client is still settling, and the one
# person it is aimed at is the one most likely to miss it.
GREETING_DELAY = 3.0


class thanks(minqlx.Plugin):
    def __init__(self):
        super().__init__()

        self.set_cvar_once("qlx_thanks_steam_id", "76561199864767452")
        self.set_cvar_once("qlx_thanks_message", "^3thanks tanc")

        # Whether they have been on a team at any point this match. A game they
        # sat out in spectator is not a game they played.
        self.played_this_game = False

        self.add_hook("player_loaded", self.handle_player_loaded)
        self.add_hook("team_switch", self.handle_team_switch)
        self.add_hook("game_countdown", self.handle_game_countdown)
        self.add_hook("game_end", self.handle_game_end)

    def honoured_steam_id(self):
        try:
            return int(self.get_cvar("qlx_thanks_steam_id"))
        except (TypeError, ValueError):
            return 0

    def is_honoured(self, player):
        if player is None:
            return False
        return getattr(player, "steam_id", 0) == self.honoured_steam_id()

    def say_thanks(self):
        message = self.get_cvar("qlx_thanks_message")
        if message:
            self.msg(message)

    def handle_player_loaded(self, player):
        # player_loaded rather than player_connect: connect fires while they are
        # still loading the map, so the one person the message is for would be
        # the one person who never sees it.
        if self.is_honoured(player):
            self.greet_after_delay(player)

    @minqlx.delay(GREETING_DELAY)
    def greet_after_delay(self, player):
        self.greet(player)

    def greet(self, player):
        """Say it to everyone, and put it in front of him as well.

        The chat line is the point -- it is a joke at his expense and the room
        has to see it. The centre print is so the target cannot miss his own
        ribbing while his screen is still filling in.
        """
        try:
            player.update()
        except Exception:
            return  # left again during the delay

        self.say_thanks()
        player.center_print(self.get_cvar("qlx_thanks_message"))

    def handle_team_switch(self, player, old, new):
        # The dispatcher hands us None for clients it cannot resolve yet.
        if self.is_honoured(player) and new in ("red", "blue", "free"):
            self.played_this_game = True

    def handle_game_countdown(self):
        # A match is starting. They may already be on a team without switching
        # during it, so take the roster as it stands rather than waiting for an
        # event that will not come.
        teams = self.teams()
        self.played_this_game = any(
            self.is_honoured(player) for player in teams["red"] + teams["blue"]
        )

    def handle_game_end(self, data):
        if self.played_this_game:
            self.say_thanks()
        self.played_this_game = False
