from minqlx_plugin_test import (setup_plugin, setup_cvars, setup_game_in_progress,
                                connected_players, fake_player, unstub,
                                assert_plugin_sent_to_console,
                                assert_player_received_center_print)

import unittest

from mockito import verify
from mockito.matchers import any as any_matcher
from minqlx import Plugin

from thanks import thanks

TANC = 76561199864767452
SOMEBODY_ELSE = 76561197998172344
MESSAGE = "^3thanks tanc"


class TestThanks(unittest.TestCase):

    def setUp(self):
        setup_plugin()
        setup_cvars({
            "qlx_thanks_steam_id": str(TANC),
            "qlx_thanks_message": MESSAGE,
        })
        setup_game_in_progress()
        connected_players()
        self.plugin = thanks()

    def tearDown(self):
        unstub()

    def test_everyone_sees_it_when_he_arrives(self):
        # The chat line is the point: it is a joke at his expense and the room
        # has to see it.
        tanc = fake_player(TANC, "tanc")
        connected_players(tanc)

        self.plugin.greet(tanc)

        assert_plugin_sent_to_console(MESSAGE)

    def test_he_gets_it_on_his_own_screen_too(self):
        # ...and the target should not miss his own ribbing while the map is
        # still finishing loading.
        tanc = fake_player(TANC, "tanc")
        connected_players(tanc)

        self.plugin.greet(tanc)

        assert_player_received_center_print(tanc, MESSAGE)

    def test_says_nothing_if_he_leaves_during_the_delay(self):
        gone = fake_player(TANC, "tanc")

        def vanished():
            raise Exception("no such player")
        gone.update = vanished

        self.plugin.greet(gone)

        verify(Plugin, times=0).msg(any_matcher(str))

    def test_says_nothing_for_anybody_else(self):
        self.plugin.handle_player_loaded(fake_player(SOMEBODY_ELSE, "someone"))

        verify(Plugin, times=0).msg(any_matcher(str))

    def test_thanks_him_at_the_end_of_a_game_he_played(self):
        tanc = fake_player(TANC, "tanc", "red")
        connected_players(tanc, fake_player(SOMEBODY_ELSE, "someone", "blue"))
        self.plugin.handle_game_countdown()

        self.plugin.handle_game_end({})

        assert_plugin_sent_to_console(MESSAGE)

    def test_counts_him_as_playing_if_he_joins_mid_match(self):
        connected_players(fake_player(SOMEBODY_ELSE, "someone", "blue"))
        self.plugin.handle_game_countdown()

        self.plugin.handle_team_switch(fake_player(TANC, "tanc"), "spectator", "red")
        self.plugin.handle_game_end({})

        assert_plugin_sent_to_console(MESSAGE)

    def test_a_game_he_only_watched_is_not_a_game_he_played(self):
        connected_players(fake_player(TANC, "tanc", "spectator"),
                          fake_player(SOMEBODY_ELSE, "someone", "red"))
        self.plugin.handle_game_countdown()

        self.plugin.handle_game_end({})

        verify(Plugin, times=0).msg(any_matcher(str))

    def test_thanks_once_per_game_not_once_per_game_forever(self):
        tanc = fake_player(TANC, "tanc", "red")
        connected_players(tanc)
        self.plugin.handle_game_countdown()
        self.plugin.handle_game_end({})

        # A second game he sat out entirely.
        connected_players(fake_player(SOMEBODY_ELSE, "someone", "red"))
        self.plugin.handle_game_countdown()
        self.plugin.handle_game_end({})

        verify(Plugin, times=1).msg(MESSAGE)

    def test_survives_the_dispatcher_handing_us_nobody(self):
        self.plugin.handle_player_loaded(None)
        self.plugin.handle_team_switch(None, "spectator", "red")

        verify(Plugin, times=0).msg(any_matcher(str))
