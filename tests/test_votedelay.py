from minqlx_plugin_test import (setup_plugin, setup_cvars, setup_game_in_progress,
                                fake_player, unstub, assert_player_was_told)

import unittest

from mockito.matchers import matches
import minqlx

from votedelay import votedelay

CALLER = 76561198000000001


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class TestVotedelay(unittest.TestCase):

    def setUp(self):
        setup_plugin()
        setup_cvars({"qlx_votedelay": "30"})
        setup_game_in_progress()
        self.clock = FakeClock()
        self.plugin = votedelay(clock=self.clock)
        self.caller = fake_player(CALLER, "caller")

    def tearDown(self):
        unstub()

    def call_vote(self, vote="map", args="almostlost"):
        return self.plugin.handle_vote_called(self.caller, vote, args)

    def test_blocks_a_map_vote_seconds_after_the_map_loaded(self):
        # The crash on 2026-12-07: a map vote passed right after the next map
        # had loaded, and the second load segfaulted the server.
        self.plugin.handle_map("cannedheat", "ca")
        self.clock.now += 10

        self.assertEqual(self.call_vote(), minqlx.RET_STOP_ALL)

    def test_tells_the_caller_how_long_to_wait(self):
        self.plugin.handle_map("cannedheat", "ca")
        self.clock.now += 10

        self.call_vote()

        assert_player_was_told(self.caller, matches(r".*20 seconds.*"))

    def test_blocks_every_kind_of_vote_not_only_map(self):
        self.plugin.handle_map("cannedheat", "ca")

        self.assertEqual(self.call_vote("map_restart", ""), minqlx.RET_STOP_ALL)
        self.assertEqual(self.call_vote("kick", "someone"), minqlx.RET_STOP_ALL)

    def test_allows_votes_once_the_delay_is_over(self):
        self.plugin.handle_map("cannedheat", "ca")
        self.clock.now += 30

        self.assertIsNone(self.call_vote())

    def test_blocks_right_after_the_plugin_loads(self):
        # Loading the plugin means the server just started, so a map just loaded.
        self.clock.now += 5

        self.assertEqual(self.call_vote(), minqlx.RET_STOP_ALL)

    def test_blocks_between_the_end_of_a_game_and_the_next_map(self):
        # After a game ends the server loads the next map on its own; a vote
        # passing then races that load.
        self.clock.now += 600
        self.plugin.handle_game_end({"ABORTED": False})
        self.clock.now += 60

        self.assertEqual(self.call_vote(), minqlx.RET_STOP_ALL)

    def test_the_next_map_restarts_the_delay_after_a_game_end(self):
        self.plugin.handle_game_end({"ABORTED": False})
        self.clock.now += 20
        self.plugin.handle_map("cannedheat", "ca")
        self.clock.now += 31

        self.assertIsNone(self.call_vote())

    def test_an_aborted_game_does_not_block_votes(self):
        # An abort goes back to warmup on the same map: no map load follows.
        self.clock.now += 600
        self.plugin.handle_game_end({"ABORTED": True})

        self.assertIsNone(self.call_vote())

    def test_gives_up_waiting_if_no_map_loads_after_a_game_end(self):
        self.clock.now += 600
        self.plugin.handle_game_end({"ABORTED": False})
        self.clock.now += 91

        self.assertIsNone(self.call_vote())

    def test_zero_turns_it_off(self):
        setup_cvars({"qlx_votedelay": "0"})
        self.plugin.handle_map("cannedheat", "ca")

        self.assertIsNone(self.call_vote())

    def test_rounds_the_wait_up_so_it_never_says_zero(self):
        self.plugin.handle_map("cannedheat", "ca")
        self.clock.now += 29.5

        self.call_vote()

        assert_player_was_told(self.caller, matches(r".*Try again in 1 second\.$"))
