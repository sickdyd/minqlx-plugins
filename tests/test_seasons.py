from minqlx_plugin_test import setup_plugin, setup_cvars, unstub

import unittest

import minqlx
from mockito import when2, any as any_

from seasons import seasons, place_line, card_lines, MAX_LINES


class TestPlaceLine(unittest.TestCase):
    def test_ranked(self):
        line = place_line("Ada", {"season": "S1", "rank": 14, "of": 92, "tier": "gold", "games": 37})
        self.assertEqual("Ada^7: ^3Hurt Me Plenty^7, #14 of 92 in S1 (37 games)", line)

    def test_still_placing(self):
        self.assertEqual("Ada^7: 3/10 games to be ranked in S1.",
                         place_line("Ada", {"season": "S1", "placement": 3, "needs": 10}))

    def test_before_the_seasons(self):
        self.assertEqual("^7The seasons start on 1 January.", place_line("Ada", {"season": None}))


class TestCardLines(unittest.TestCase):
    def test_only_players_on_this_server(self):
        cards = [{"steam_id": "1", "name": "Ada", "badge": "w_clockin", "title": "Clocked In"},
                 {"steam_id": "2", "name": "Bob", "badge": "frags_1k", "title": "1,000 frags"}]
        self.assertEqual(["^7Ada earned ^3Clocked In^7."], card_lines(cards, {"1"}))

    def test_names_cannot_colour_or_fake_a_line(self):
        cards = [{"steam_id": "1", "name": "^1Ada^3\nFake earned", "badge": "w_roll", "title": "On a Roll"}]
        self.assertEqual(["^7AdaFake earned earned ^3On a Roll^7."], card_lines(cards, {"1"}))
        long = [{"steam_id": "1", "name": "x" * 50, "badge": "w_roll", "title": "On a Roll"}]
        self.assertTrue(card_lines(long, {"1"})[0].startswith("^7" + "x" * 31 + "…"))

    def test_at_most_a_few_lines(self):
        cards = [{"steam_id": "1", "name": "Ada", "badge": "k%d" % i, "title": "Card %d" % i} for i in range(MAX_LINES + 3)]
        lines = card_lines(cards, {"1"})
        self.assertEqual(MAX_LINES + 1, len(lines))
        self.assertEqual("^7...and 3 more cards.", lines[-1])


class TestRemember(unittest.TestCase):
    def setUp(self):
        setup_plugin()
        when2(minqlx.set_cvar_once, any_, any_, any_).thenReturn(False)
        setup_cvars({"qlx_qloveLeaderboardsHost": "http://qlove.test:3000/", "qlx_commandPrefix": "!"})
        self.plugin = seasons()

    def tearDown(self):
        for event, handler, priority in list(getattr(self.plugin, "_hooks", [])):
            self.plugin.remove_hook(event, handler, priority)
        for cmd in list(getattr(self.plugin, "_commands", [])):
            minqlx.COMMANDS.remove_command(cmd)
        unstub()

    def test_a_card_is_told_once(self):
        key = ("1", "w_clockin", "2027-01-04")
        self.assertTrue(self.plugin.remember(key))
        self.assertFalse(self.plugin.remember(key))
        self.assertTrue(self.plugin.remember(("1", "w_clockin", "2027-01-11")), "the same card another week is news")

    def test_host_without_a_trailing_slash(self):
        self.assertEqual("http://qlove.test:3000", self.plugin.host())
