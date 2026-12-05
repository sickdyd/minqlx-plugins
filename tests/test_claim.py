from minqlx_plugin_test import setup_plugin, setup_cvars, fake_player, assert_player_was_told, unstub

import re
import unittest

import minqlx
import requests
from mockito import mock, when, when2, verify, any as any_

import claim as claim_module
from claim import claim

SECRET = "s3cret-value"
HOST = "http://qlove.test:3000"
HUMAN_STEAM_ID = 76561198000000001
VALID_CODE = "ABC234"


def fake_response(status_code):
    response = mock()
    response.status_code = status_code
    return response


class TestClaim(unittest.TestCase):

    def setUp(self):
        setup_plugin()
        when2(minqlx.set_cvar_once, any_, any_, any_).thenReturn(False)
        setup_cvars({
            "qlx_owner": "76561198999999999",
            "qlx_commandPrefix": "!",
            "qlx_qloveLeaderboardsHost": HOST + "/",
            "qlx_qloveClaimSecret": SECRET,
            "qlx_perm_claim": "",
            "qlx_ccmd_perm_claim": "",
        })
        self.plugin = claim()
        self.player = fake_player(HUMAN_STEAM_ID, "Player", "red", id=3)
        self.player.clean_name = "Player"
        when(self.player).tell(any_).thenReturn(None)
        self.now = 1000.0
        when(self.plugin).now().thenAnswer(lambda: self.now)

    def tearDown(self):
        for event, handler, priority in list(getattr(self.plugin, "_hooks", [])):
            self.plugin.remove_hook(event, handler, priority)
        for cmd in list(getattr(self.plugin, "_commands", [])):
            minqlx.COMMANDS.remove_command(cmd)
        unstub()

    def stub_submit(self):
        when(self.plugin).submit(any_, any_, any_, any_).thenReturn(None)

    def stub_post(self, status_code):
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenReturn(fake_response(status_code))

    # --- code validation ---------------------------------------------------

    def test_normalize_code_accepts_valid_codes_case_insensitively(self):
        self.assertEqual(claim.normalize_code("abc234"), "ABC234")
        self.assertEqual(claim.normalize_code("  HJKMNP "), "HJKMNP")

    def test_normalize_code_rejects_bad_codes(self):
        for bad in ["", "ABC23", "ABC2345", "ABC 23", "ABCDE1", "ABCDEO", "ABCDEI", "ABCDEL", "ABC23!", None]:
            self.assertIsNone(claim.normalize_code(bad), bad)

    def test_invalid_code_tells_usage_and_does_not_submit(self):
        self.stub_submit()

        result = self.plugin.cmd_claim(self.player, ["!claim", "nope"], minqlx.CHAT_CHANNEL)

        self.assertEqual(result, minqlx.RET_STOP_ALL)
        assert_player_was_told(self.player, claim_module.MSG_USAGE[0])
        verify(self.plugin, times=0).submit(any_, any_, any_, any_)

    def test_missing_code_tells_usage(self):
        self.stub_submit()

        self.plugin.cmd_claim(self.player, ["!claim"], minqlx.CHAT_CHANNEL)

        assert_player_was_told(self.player, claim_module.MSG_USAGE[0])

    def test_valid_code_submits_upper_cased_code_with_host_and_secret(self):
        self.stub_submit()

        self.plugin.cmd_claim(self.player, ["!claim", "abc234"], minqlx.CHAT_CHANNEL)

        verify(self.plugin).submit(self.player, HOST, SECRET, VALID_CODE)

    # --- broadcast suppression ---------------------------------------------

    def test_chat_with_claim_is_stopped_by_the_real_minqlx_dispatch(self):
        self.stub_submit()

        result = minqlx.EVENT_DISPATCHERS["chat"].dispatch(self.player, "!claim abc234", minqlx.CHAT_CHANNEL)

        self.assertIs(result, False)
        verify(self.plugin).submit(self.player, HOST, SECRET, VALID_CODE)

    def test_team_chat_with_claim_is_stopped(self):
        self.stub_submit()

        result = minqlx.EVENT_DISPATCHERS["chat"].dispatch(self.player, "!claim ABC234", minqlx.RED_TEAM_CHAT_CHANNEL)

        self.assertIs(result, False)

    def test_chat_with_invalid_claim_is_still_stopped(self):
        result = minqlx.EVENT_DISPATCHERS["chat"].dispatch(self.player, "!claim ABC 234 extra", minqlx.CHAT_CHANNEL)

        self.assertIs(result, False)
        assert_player_was_told(self.player, claim_module.MSG_USAGE[0])

    def test_chat_is_stopped_even_if_processing_raises(self):
        when(self.plugin).process(any_, any_).thenRaise(RuntimeError("boom"))
        when2(minqlx.log_exception, any_).thenReturn(None)

        result = minqlx.EVENT_DISPATCHERS["chat"].dispatch(self.player, "!claim ABC234", minqlx.CHAT_CHANNEL)

        self.assertIs(result, False)
        assert_player_was_told(self.player, claim_module.MSG_UNAVAILABLE)

    def test_chat_hook_stops_claim_glued_to_code(self):
        self.stub_submit()

        result = minqlx.EVENT_DISPATCHERS["chat"].dispatch(self.player, "!claimABC234", minqlx.CHAT_CHANNEL)

        self.assertIs(result, False)
        verify(self.plugin).submit(self.player, HOST, SECRET, VALID_CODE)

    def test_chat_hook_stops_claim_when_command_permission_is_overridden(self):
        self.stub_submit()
        setup_cvars({"qlx_perm_claim": "5"})
        db = mock()
        when(db).get_permission(any_).thenReturn(0)
        self.plugin.database = object
        self.plugin._db_instance = db

        result = minqlx.EVENT_DISPATCHERS["chat"].dispatch(self.player, "!claim ABC234", minqlx.CHAT_CHANNEL)

        self.assertIs(result, False)

    def test_unrelated_chat_passes_through(self):
        self.assertIsNone(self.plugin.handle_chat(self.player, "gg claim later", minqlx.CHAT_CHANNEL))
        self.assertIsNone(self.plugin.handle_chat(self.player, "!clai ABC234", minqlx.CHAT_CHANNEL))

    def test_command_hook_hides_claim_from_later_command_hooks(self):
        cmd = mock()
        cmd.plugin = self.plugin
        other = mock()
        other.plugin = object()

        self.assertEqual(self.plugin.handle_command(self.player, cmd, "!claim ABC234"), minqlx.RET_STOP)
        self.assertIsNone(self.plugin.handle_command(self.player, other, "!help"))

    # --- HTTP call shape and responses -------------------------------------

    def test_post_shape(self):
        self.stub_post(200)

        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)

        verify(requests).post(
            HOST + "/api/v1/auth/game_login/claim",
            json={"code": VALID_CODE, "steam_id": str(HUMAN_STEAM_ID), "name": "Player"},
            headers={"X-Game-Claim-Secret": SECRET},
            timeout=5,
        )

    def assert_status_tells(self, status_code, message):
        self.stub_post(status_code)

        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)

        assert_player_was_told(self.player, message)

    def test_200_tells_signed_in(self):
        self.stub_post(200)

        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)

        assert_player_was_told(self.player, "^2Signed in on the website as you.^7 Go back to your browser.")
        assert_player_was_told(self.player, "^7Only use codes you got yourself on ^5voxac10.netlify.app^7.")
        assert_player_was_told(self.player, "^1Never type codes from other people.^7")

    def test_usage_points_to_the_site_and_warns_against_other_peoples_codes(self):
        self.plugin.cmd_claim(self.player, ["!claim"], minqlx.CHAT_CHANNEL)

        assert_player_was_told(self.player, "^7Usage: ^6!claim CODE^7 - get your code on ^5voxac10.netlify.app^7 (sign in).")
        assert_player_was_told(self.player, "^1Never type codes from other people.^7")

    def test_multi_line_messages_fit_the_chat_width(self):
        for line in claim_module.MSG_USAGE + claim_module.MSG_SUCCESS:
            self.assertLessEqual(len(re.sub(r"\^[0-9]", "", line)), 80, line)

    def test_404_tells_unknown(self):
        self.assert_status_tells(404, claim_module.MSG_UNKNOWN)

    def test_409_tells_already_used(self):
        self.assert_status_tells(409, claim_module.MSG_USED)

    def test_422_tells_refused(self):
        self.assert_status_tells(422, claim_module.MSG_REFUSED)

    def test_401_503_and_other_statuses_tell_unavailable(self):
        for status_code in (401, 503, 500, 302):
            self.setUp_player()
            self.assert_status_tells(status_code, claim_module.MSG_UNAVAILABLE)

    def test_unavailable_log_never_contains_the_secret_or_code(self):
        self.stub_post(401)
        messages = []
        when(self.plugin.logger).warning(any_).thenAnswer(lambda m: messages.append(m))

        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)

        self.assertEqual(len(messages), 1)
        self.assertIn("401", messages[0])
        self.assertNotIn(SECRET, messages[0])
        self.assertNotIn(VALID_CODE, messages[0])

    def test_network_error_tells_unavailable(self):
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenRaise(
            requests.ConnectionError("connection refused"))

        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)

        assert_player_was_told(self.player, claim_module.MSG_UNAVAILABLE)

    def test_timeout_tells_unavailable(self):
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenRaise(requests.Timeout("slow"))

        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)

        assert_player_was_told(self.player, claim_module.MSG_UNAVAILABLE)

    # --- rate limit ---------------------------------------------------------

    def test_sixth_attempt_within_a_minute_is_refused(self):
        self.stub_submit()

        for _ in range(5):
            self.plugin.cmd_claim(self.player, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)
        self.plugin.cmd_claim(self.player, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)

        verify(self.plugin, times=5).submit(any_, any_, any_, any_)
        assert_player_was_told(self.player, claim_module.MSG_RATE_LIMITED)

    def test_invalid_attempts_count_towards_the_limit(self):
        self.stub_submit()

        for _ in range(5):
            self.plugin.cmd_claim(self.player, ["!claim", "bad"], minqlx.CHAT_CHANNEL)
        self.plugin.cmd_claim(self.player, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)

        verify(self.plugin, times=0).submit(any_, any_, any_, any_)
        assert_player_was_told(self.player, claim_module.MSG_RATE_LIMITED)

    def test_rate_limit_resets_after_the_window(self):
        self.stub_submit()

        for _ in range(5):
            self.plugin.cmd_claim(self.player, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)
        self.now += 61
        self.plugin.cmd_claim(self.player, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)

        verify(self.plugin, times=6).submit(any_, any_, any_, any_)
        assert_player_was_told(self.player, claim_module.MSG_RATE_LIMITED, times=0)

    def test_rate_limit_is_per_player_and_prunes_idle_players(self):
        self.stub_submit()
        other = fake_player(HUMAN_STEAM_ID + 1, "Other", "blue", id=4)
        when(other).tell(any_).thenReturn(None)

        for _ in range(5):
            self.plugin.cmd_claim(self.player, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)
        self.plugin.cmd_claim(other, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)
        self.assertEqual(set(self.plugin.attempts), {HUMAN_STEAM_ID, HUMAN_STEAM_ID + 1})

        self.now += 61
        self.plugin.cmd_claim(other, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)

        verify(self.plugin, times=7).submit(any_, any_, any_, any_)
        self.assertEqual(set(self.plugin.attempts), {HUMAN_STEAM_ID + 1})

    # --- bots and configuration ---------------------------------------------

    def test_bot_with_steam_id_zero_is_refused(self):
        self.stub_submit()
        bot = fake_player(0, "Anarki", "blue", id=5)
        when(bot).tell(any_).thenReturn(None)

        result = self.plugin.cmd_claim(bot, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)

        self.assertEqual(result, minqlx.RET_STOP_ALL)
        assert_player_was_told(bot, claim_module.MSG_BOT)
        verify(self.plugin, times=0).submit(any_, any_, any_, any_)

    def test_player_flagged_is_bot_is_refused(self):
        self.stub_submit()
        self.player.is_bot = True

        self.plugin.cmd_claim(self.player, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)

        assert_player_was_told(self.player, claim_module.MSG_BOT)
        verify(self.plugin, times=0).submit(any_, any_, any_, any_)

    def test_empty_secret_tells_not_set_up_and_logs_warning(self):
        self.stub_submit()
        setup_cvars({"qlx_qloveClaimSecret": ""})
        warnings = []
        when(self.plugin.logger).warning(any_).thenAnswer(lambda m: warnings.append(m))

        self.plugin.cmd_claim(self.player, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)

        assert_player_was_told(self.player, claim_module.MSG_NOT_SET_UP)
        verify(self.plugin, times=0).submit(any_, any_, any_, any_)
        self.assertEqual(len(warnings), 1)
        self.assertIn("qlx_qloveClaimSecret", warnings[0])

    def setUp_player(self):
        self.player = fake_player(HUMAN_STEAM_ID, "Player", "red", id=3)
        when(self.player).tell(any_).thenReturn(None)
