# votedelay: no callvotes for the first seconds after a map loads.
#
# The Quake Live engine can segfault when a vote passes and starts a second
# map load right after the first (minqlx issues #40 and #76; TERMINATOR crashed
# this way on 2026-12-07: the game ended, the next map loaded, a map vote
# passed seconds later). The engine bug cannot be fixed, so this keeps votes
# out of that window instead.
#
# Votes are refused:
#   - from the end of a game until the next map has loaded, since the server
#     loads the next map on its own then (aborted games stay on the map, so
#     they don't count, and the block gives up after END_OF_GAME_LIMIT
#     seconds in case no map ever loads);
#   - for qlx_votedelay seconds after any map load (and after this plugin
#     loads, which happens when the server starts).
#
# Cvars:
#   qlx_votedelay  seconds to refuse votes after a map loads (default 30, 0 = off)

import math
import time

import minqlx

DEFAULT_DELAY = "30"
END_OF_GAME_LIMIT = 90


class votedelay(minqlx.Plugin):
    def __init__(self, clock=time.monotonic):
        super().__init__()
        self.set_cvar_once("qlx_votedelay", DEFAULT_DELAY)

        self._clock = clock
        self._map_loaded_at = clock()
        self._game_ended_at = None

        self.add_hook("map", self.handle_map)
        self.add_hook("game_end", self.handle_game_end)
        self.add_hook("vote_called", self.handle_vote_called, priority=minqlx.PRI_HIGH)

    def handle_map(self, mapname, factory):
        self._map_loaded_at = self._clock()
        self._game_ended_at = None

    def handle_game_end(self, data):
        if not data.get("ABORTED"):
            self._game_ended_at = self._clock()

    def handle_vote_called(self, caller, vote, args):
        if self._waiting_for_next_map():
            caller.tell("^3Votes are off until the next map has loaded.")
            return minqlx.RET_STOP_ALL

        remaining = self._seconds_left()
        if remaining <= 0:
            return None

        unit = "second" if remaining == 1 else "seconds"
        caller.tell("^3Votes open {:g} seconds after the map loads. Try again in {} {}.".format(
            self._delay(), remaining, unit))
        return minqlx.RET_STOP_ALL

    def _waiting_for_next_map(self):
        if self._game_ended_at is None:
            return False
        return self._clock() - self._game_ended_at < END_OF_GAME_LIMIT

    def _delay(self):
        try:
            return max(0.0, float(self.get_cvar("qlx_votedelay") or 0))
        except ValueError:
            return float(DEFAULT_DELAY)

    def _seconds_left(self):
        left = self._delay() - (self._clock() - self._map_loaded_at)
        return math.ceil(left) if left > 0 else 0
