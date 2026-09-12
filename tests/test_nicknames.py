from minqlx_plugin_test import (setup_plugin, setup_cvars, connected_players,
                                fake_player, unstub, assert_player_was_told)

import unittest

import requests
from mockito import mock, when, verify, when2
from mockito.matchers import any as any_matcher, contains
from minqlx import Plugin
import minqlx

from nicknames import nicknames

HOST = "http://localhost:3000"
ADMIN = 76561198000000001
TARGET = 76561198000000002
OTHER = 76561198000000003

PAYLOAD = {
    "data": {
        "steam_id": str(TARGET),
        "name": "^1Alpha",
        "nicknames": [
            {"name": "^1Alpha", "first_seen_at": "2026-09-10T10:00:00.000Z",
             "last_seen_at": "2026-09-11T10:00:00.000Z", "times_seen": 2},
            {"name": "Bravo", "first_seen_at": "2026-09-01T10:00:00.000Z",
             "last_seen_at": "2026-09-01T10:00:00.000Z", "times_seen": 1},
        ],
    }
}


def api_response(status_code, payload=None):
    response = mock(strict=False)
    response.status_code = status_code
    when(response).json().thenReturn(payload)
    return response


class TestNicknames(unittest.TestCase):

    def setUp(self):
        setup_plugin()
        setup_cvars({"qlx_qloveLeaderboardsHost": HOST})
        self.admin = fake_player(ADMIN, "admin")
        self.target = fake_player(TARGET, "^1Alpha", id=3)
        connected_players(self.admin, self.target, fake_player(OTHER, "Alphonse"))
        self.plugin = nicknames()

    def tearDown(self):
        unstub()

    def stub_api(self, response):
        when(requests).get(f"{HOST}/api/v1/players/nicknames?steam_id={TARGET}", timeout=5).thenReturn(response)

    # Resolving who the admin means

    def test_a_full_steam_id_is_taken_as_is(self):
        self.assertEqual(TARGET, self.plugin.resolve_steam_id(str(TARGET)))

    def test_a_client_id_is_looked_up_among_connected_players(self):
        when2(Plugin.player, 3).thenReturn(self.target)
        self.assertEqual(TARGET, self.plugin.resolve_steam_id("3"))

    def test_an_unknown_client_id_resolves_to_nobody(self):
        when2(Plugin.player, 9).thenReturn(None)
        self.assertIsNone(self.plugin.resolve_steam_id("9"))

    def test_a_unique_partial_name_resolves_to_that_player(self):
        self.assertEqual(TARGET, self.plugin.resolve_steam_id("alpha"))
        self.assertEqual(OTHER, self.plugin.resolve_steam_id("alphonse"))

    def test_an_ambiguous_partial_name_resolves_to_nobody(self):
        self.assertIsNone(self.plugin.resolve_steam_id("alph"))

    # The command

    def test_no_argument_shows_usage(self):
        self.assertEqual(minqlx.RET_USAGE, self.plugin.cmd_nicks(self.admin, ["!nicks"], None))

    def test_tells_the_admin_when_nobody_matches(self):
        when(requests).get(any_matcher(str), timeout=any_matcher()).thenReturn(None)

        self.plugin.cmd_nicks(self.admin, ["!nicks", "zzz"], None)

        assert_player_was_told(self.admin, contains("No connected player matches"))
        verify(requests, times=0).get(any_matcher(str), timeout=any_matcher())

    def test_command_looks_up_the_resolved_player(self):
        looked_up = []
        self.plugin.fetch_nicknames = lambda player, steam_id: looked_up.append((player, steam_id))

        self.plugin.cmd_nicks(self.admin, ["!nicks", "bravo", "alpha"], None)

        self.assertEqual([], looked_up)  # "bravo alpha" matches nobody
        self.plugin.cmd_nicks(self.admin, ["!nicks", "alpha"], None)
        self.assertEqual([(self.admin, TARGET)], looked_up)

    # Showing the result

    def test_tells_the_admin_every_nick_with_dates_and_count(self):
        self.stub_api(api_response(200, PAYLOAD))

        self.plugin.lookup(self.admin, TARGET)

        assert_player_was_told(self.admin, contains(f"^1Alpha^7 (^5{TARGET}^7)"))
        assert_player_was_told(self.admin, contains("^1Alpha^7  2026-09-10 → 2026-09-11  ^3x2"))
        assert_player_was_told(self.admin, contains("Bravo^7  2026-09-01 → 2026-09-01  ^3x1"))

    def test_tells_the_admin_when_the_player_is_unknown_to_qlove(self):
        self.stub_api(api_response(404, {"error": "Player not found"}))

        self.plugin.lookup(self.admin, TARGET)

        assert_player_was_told(self.admin, contains("not known to qlove"))

    def test_tells_the_admin_when_the_api_is_unreachable(self):
        when(requests).get(any_matcher(str), timeout=any_matcher()).thenRaise(requests.ConnectionError("down"))

        self.plugin.lookup(self.admin, TARGET)

        assert_player_was_told(self.admin, contains("Could not reach qlove"))

    def test_tells_the_admin_when_the_answer_is_not_json(self):
        broken = api_response(200)
        when(broken).json().thenRaise(ValueError("Expecting value"))
        self.stub_api(broken)

        self.plugin.lookup(self.admin, TARGET)

        assert_player_was_told(self.admin, contains("unreadable answer"))

    def test_tells_the_admin_when_there_is_no_history_yet(self):
        empty = {"data": {"steam_id": str(TARGET), "name": "^1Alpha", "nicknames": []}}
        self.stub_api(api_response(200, empty))

        self.plugin.lookup(self.admin, TARGET)

        assert_player_was_told(self.admin, contains("No nicknames recorded"))
