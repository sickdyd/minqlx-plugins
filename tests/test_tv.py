from minqlx_plugin_test import (setup_plugin, setup_cvars, setup_game_in_progress, setup_game_in_warmup,
                                connected_players, fake_player, unstub, mocked_channel,
                                assert_channel_was_replied)

import json
import os
import tempfile
import unittest

import minqlx
from mockito import when2, verify
from mockito.matchers import any as any_matcher

from tv import model_of, tv, BOT_STEAM_ID_BASE

HUMAN = 76561197998172344
OTHER = 76561198000000001


def bot(name="TV", id=5, team="spectator"):
    return fake_player(BOT_STEAM_ID_BASE + id, name, team, id=id)


class TestTv(unittest.TestCase):

    def setUp(self):
        setup_plugin()
        self.cvars = {
            "qlx_tvEnabled": "1",
            "qlx_tvBotName": "TV",
            "qlx_tvBotModel": "crash",
            "qlx_tvSwitchSeconds": "8",
            "qlx_tvFps": "20",      # registered by tv.c: the server runs minqlx-tv
            "qlx_tvActive": "1",
            "bot_enable": "1",
            "qlx_tvAutoReady": "0",
        }
        setup_cvars(self.cvars)
        when2(minqlx.console_command, any_matcher()).thenReturn(None)
        when2(minqlx.client_command, any_matcher(), any_matcher()).thenReturn(None)
        when2(minqlx.console_print, any_matcher()).thenReturn(None)
        setup_game_in_progress()
        connected_players()
        self.plugin = tv()

    def tearDown(self):
        unstub()

    def test_adds_the_bot_when_it_is_missing(self):
        self.plugin.check()

        verify(minqlx).console_command("addbot crash 1 spectator 0 TV")

    def test_adds_it_only_once_while_it_is_joining(self):
        self.plugin.check()
        self.plugin.check()

        verify(minqlx, times=1).console_command("addbot crash 1 spectator 0 TV")

    def test_does_nothing_on_stock_minqlx(self):
        setup_cvars({**self.cvars, "qlx_tvFps": None})

        self.plugin.check()

        verify(minqlx, times=0).console_command(any_matcher())

    def test_does_nothing_when_turned_off(self):
        setup_cvars({**self.cvars, "qlx_tvEnabled": "0"})

        self.plugin.check()

        verify(minqlx, times=0).console_command(any_matcher())

    def test_says_bots_must_be_enabled_instead_of_adding_one(self):
        setup_cvars({**self.cvars, "bot_enable": "0"})

        self.plugin.check()

        verify(minqlx, times=0).console_command(any_matcher())

    def test_starts_streaming_the_bot_and_follows_the_top_scorer(self):
        tv_bot = bot()
        leader = fake_player(HUMAN, "leader", "red", id=1, score=12)
        connected_players(tv_bot, fake_player(OTHER, "other", "blue", id=2, score=3), leader)

        self.plugin.check()

        verify(minqlx).console_command("tv_start 5")
        verify(minqlx).client_command(5, "follow 1")

    def test_restarts_the_stream_when_the_server_side_stopped(self):
        connected_players(bot(), fake_player(HUMAN, "p", "red", id=1))
        self.plugin.check()
        setup_cvars({**self.cvars, "qlx_tvActive": "0"})

        self.plugin.check()
        verify(minqlx, times=1).console_command("tv_start 5")   # not again right away

        self.plugin.started_at -= 60
        self.plugin.check()
        verify(minqlx, times=2).console_command("tv_start 5")

    def test_follows_kills_when_the_tv_bot_is_client_zero(self):
        connected_players(bot(id=0), fake_player(HUMAN, "a", "red", id=1, score=5), fake_player(OTHER, "b", "blue", id=2))
        self.plugin.check()
        self.plugin.switched_at = 0

        self.plugin.handle_kill(fake_player(HUMAN, "a", "red", id=1), fake_player(OTHER, "b", "blue", id=2), {})

        verify(minqlx).client_command(0, "follow 2")

    def test_refuses_a_bot_name_that_could_add_commands(self):
        setup_cvars({**self.cvars, "qlx_tvBotName": "TV;quit"})

        self.plugin.check()

        verify(minqlx, times=0).console_command(any_matcher())

    def test_puts_the_bot_back_in_spectator(self):
        tv_bot = bot(team="red")
        connected_players(tv_bot)

        self.plugin.check()

        verify(tv_bot).put("spectator")

    def test_a_player_named_tv_is_not_mistaken_for_the_bot(self):
        connected_players(fake_player(HUMAN, "TV", "spectator", id=3))

        self.plugin.check()

        verify(minqlx).console_command("addbot crash 1 spectator 0 TV")
        verify(minqlx, times=0).console_command("tv_start 3")

    def test_kicks_extra_tv_bots(self):
        connected_players(bot(id=5), bot(id=6), fake_player(HUMAN, "p", "red", id=1))

        self.plugin.check()

        verify(minqlx).console_command("kick 6")

    def test_switches_to_the_killer(self):
        connected_players(bot(), fake_player(HUMAN, "a", "red", id=1, score=5), fake_player(OTHER, "b", "blue", id=2))
        self.plugin.check()
        self.plugin.switched_at = 0

        self.plugin.handle_kill(fake_player(HUMAN, "a", "red", id=1), fake_player(OTHER, "b", "blue", id=2), {})

        verify(minqlx).client_command(5, "follow 2")

    def test_does_not_switch_again_too_soon(self):
        connected_players(bot(), fake_player(HUMAN, "a", "red", id=1, score=5), fake_player(OTHER, "b", "blue", id=2))
        self.plugin.check()

        self.plugin.handle_kill(fake_player(HUMAN, "a", "red", id=1), fake_player(OTHER, "b", "blue", id=2), {})

        verify(minqlx, times=0).client_command(5, "follow 2")

    def test_a_map_change_restarts_the_stream(self):
        connected_players(bot(), fake_player(HUMAN, "p", "red", id=1))
        self.plugin.check()

        self.plugin.handle_map("campgrounds", "ca")
        self.plugin.check()

        verify(minqlx, times=2).console_command("tv_start 5")

    def test_unloading_this_plugin_ends_its_check_loop(self):
        self.plugin.handle_unload("balance")
        assert not self.plugin.unloaded

        self.plugin.handle_unload("tv")
        assert self.plugin.unloaded

    def test_status_command(self):
        connected_players(bot(), fake_player(HUMAN, "leader", "red", id=1))
        self.plugin.check()
        channel = mocked_channel()

        self.plugin.cmd_tv(None, ["!tv"], channel)

        assert_channel_was_replied(channel, any_matcher(str))

    def test_turning_it_off_stops_the_stream_and_removes_the_bot(self):
        connected_players(bot())
        channel = mocked_channel()

        self.plugin.cmd_tv(None, ["!tv", "off"], channel)

        verify(minqlx).console_command("tv_stop")
        verify(minqlx).console_command("kick 5")


class TestTvAutoReady(unittest.TestCase):
    """qlx_tvAutoReady: a bots-only test server starts its own matches."""

    def setUp(self):
        setup_plugin()
        self.cvars = {
            "qlx_tvEnabled": "1", "qlx_tvBotName": "TV", "qlx_tvBotModel": "crash",
            "qlx_tvSwitchSeconds": "8", "qlx_tvFps": "20", "qlx_tvActive": "1",
            "bot_enable": "1", "qlx_tvAutoReady": "1",
        }
        setup_cvars(self.cvars)
        when2(minqlx.console_command, any_matcher()).thenReturn(None)
        when2(minqlx.client_command, any_matcher(), any_matcher()).thenReturn(None)
        when2(minqlx.console_print, any_matcher()).thenReturn(None)
        setup_game_in_warmup()
        self.plugin = tv()

    def tearDown(self):
        unstub()

    def bots_playing(self, *extra):
        connected_players(bot(), bot("Keel", 1, "red"), bot("Sarge", 2, "blue"), *extra)

    def test_readies_a_bots_only_warmup(self):
        self.bots_playing()

        self.plugin.check()

        verify(minqlx).console_command("allready")

    def test_never_while_a_human_plays(self):
        self.bots_playing(fake_player(HUMAN, "human", "red", id=3))

        self.plugin.check()

        verify(minqlx, times=0).console_command("allready")

    def test_off_by_default(self):
        setup_cvars({**self.cvars, "qlx_tvAutoReady": "0"})
        self.bots_playing()

        self.plugin.check()

        verify(minqlx, times=0).console_command("allready")

    def test_not_again_right_away(self):
        self.bots_playing()

        self.plugin.check()
        self.plugin.check()

        verify(minqlx, times=1).console_command("allready")

    def test_not_outside_warmup(self):
        setup_game_in_progress()
        self.bots_playing()

        self.plugin.check()

        verify(minqlx, times=0).console_command("allready")


class TestTvStatus(unittest.TestCase):
    """The status file next to the stream: score, players and kills for the live page."""

    def setUp(self):
        setup_plugin()
        self.dir = tempfile.mkdtemp()
        self.cvars = {
            "qlx_tvEnabled": "1", "qlx_tvBotName": "TV", "qlx_tvBotModel": "crash",
            "qlx_tvSwitchSeconds": "8", "qlx_tvFps": "20", "qlx_tvActive": "1",
            "bot_enable": "1", "qlx_tvAutoReady": "0",
            "qlx_tvFile": os.path.join(self.dir, "alien.tvs"),
        }
        setup_cvars(self.cvars)
        when2(minqlx.console_command, any_matcher()).thenReturn(None)
        when2(minqlx.client_command, any_matcher(), any_matcher()).thenReturn(None)
        when2(minqlx.console_print, any_matcher()).thenReturn(None)
        setup_game_in_progress(mapname="tornado", red_score=3, blue_score=5)
        self.plugin = tv()

    def tearDown(self):
        unstub()

    def test_a_player_whose_model_cannot_be_read_has_none(self):
        class NoUserinfo:
            @property
            def model(self):
                raise KeyError("model")

        self.assertEqual(model_of(NoUserinfo()), "")

    def test_status_has_the_map_score_and_players_without_the_tv_bot(self):
        red_guy = fake_player(HUMAN, "^1Red^7Guy", "red", id=1, score=12)
        red_guy.model = "sarge/blue"
        connected_players(bot(), red_guy, fake_player(OTHER, "blue", "blue", id=2, score=4))

        status = self.plugin.build_status()

        self.assertEqual(status["map"], "tornado")
        self.assertEqual(status["state"], "in_progress")
        self.assertEqual((status["red"], status["blue"]), (3, 5))
        self.assertEqual([p["id"] for p in status["players"]], [1, 2])
        self.assertEqual(status["players"][0],
                         {"id": 1, "name": "^1Red^7Guy", "team": "red", "score": 12,
                          "steam_id": str(HUMAN), "model": "sarge/blue"})
        self.assertEqual(status["tv"], 5)
        self.assertIsNone(status["follow"])

    def test_status_says_whom_the_tv_bot_follows(self):
        connected_players(bot(), fake_player(HUMAN, "leader", "red", id=1, score=12))
        self.plugin.check()   # starts the stream and follows the top scorer

        self.assertEqual(self.plugin.build_status()["follow"], 1)

    def test_kills_are_kept_newest_last_and_capped(self):
        a, b = fake_player(HUMAN, "a", "red", id=1), fake_player(OTHER, "b", "blue", id=2)
        for _ in range(12):
            self.plugin.handle_kill(b, a, {"MOD": "ROCKET"})

        kills = self.plugin.build_status()["kills"]

        self.assertEqual(len(kills), 8)
        self.assertEqual({k: kills[-1][k] for k in ("killer", "victim", "weapon")}, {"killer": "a", "victim": "b", "weapon": "ROCKET"})

    def test_a_team_switch_is_not_a_kill(self):
        a = fake_player(HUMAN, "a", "red", id=1)
        self.plugin.handle_kill(a, a, {"MOD": "SWITCHTEAM"})

        self.assertEqual(self.plugin.build_status()["kills"], [])

    def test_a_new_match_starts_with_no_round_and_no_kills(self):
        a, b = fake_player(HUMAN, "a", "red", id=1), fake_player(OTHER, "b", "blue", id=2)
        self.plugin.handle_round_start(5)
        self.plugin.handle_kill(b, a, {"MOD": "ROCKET"})

        self.plugin.handle_game_start({})

        status = self.plugin.build_status()
        self.assertEqual((status["round"], status["kills"]), (0, []))

    def test_round_number_comes_from_round_start(self):
        self.plugin.handle_round_start(4)

        self.assertEqual(self.plugin.build_status()["round"], 4)

    def test_writes_the_status_next_to_the_stream_atomically(self):
        connected_players(bot(), fake_player(HUMAN, "p", "red", id=1))

        self.plugin.write_status()

        path = os.path.join(self.dir, "alien.json")
        with open(path) as f:
            self.assertEqual(json.load(f)["map"], "tornado")
        self.assertEqual(os.listdir(self.dir), ["alien.json"])   # no temp file left behind

    def test_no_status_without_a_stream_file(self):
        setup_cvars({**self.cvars, "qlx_tvFile": ""})

        self.plugin.write_status()

        self.assertEqual(os.listdir(self.dir), [])
