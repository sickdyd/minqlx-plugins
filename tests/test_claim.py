from minqlx_plugin_test import setup_plugin, setup_cvars, fake_player, assert_player_was_told, unstub, \
    connected_players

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
        when(self.plugin).is_vote_active().thenReturn(False)
        minqlx.next_frame_tasks.clear()
        # minqlx.delay runs right away here; the delay itself is checked in TestJoinMessageDelay.
        # (minqlx.delay calls frame_tasks.enter(time, priority, func, args, kwargs) positionally.)
        when(minqlx.frame_tasks).enter(any_, any_, any_, any_, any_).thenAnswer(
            lambda _time, _priority, func, args, kwargs: func(*args, **kwargs))
        self.connected = {}
        self.connect(self.player)

    def tearDown(self):
        for event, handler, priority in list(getattr(self.plugin, "_hooks", [])):
            self.plugin.remove_hook(event, handler, priority)
        for cmd in list(getattr(self.plugin, "_commands", [])):
            minqlx.COMMANDS.remove_command(cmd)
        unstub()

    def connect(self, *players):
        """Makes Plugin.player(steam_id) find these players (latest wins)."""
        self.connected = {**self.connected, **{p.steam_id: p for p in players}}
        connected_players(*self.connected.values())

    def disconnect_all(self):
        for steam_id in self.connected:
            when2(minqlx.Plugin.player, steam_id).thenReturn(None)
        self.connected = {}
        connected_players()

    @staticmethod
    def run_frame():
        """Runs what the plugin queued with minqlx.next_frame (main thread)."""
        while minqlx.next_frame_tasks:
            func, args, kwargs = minqlx.next_frame_tasks.popleft()
            func(*args, **kwargs)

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
        self.run_frame()

        assert_player_was_told(self.player, message)

    def test_200_tells_signed_in(self):
        self.stub_post(200)

        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)
        self.run_frame()

        assert_player_was_told(self.player, "^2Signed in on the website as you.^7 Go back to your browser.")
        assert_player_was_told(self.player, "^7Only use codes you got yourself on ^5shanghaiql.netlify.app^7.")
        assert_player_was_told(self.player, "^1Never type codes from other people.^7")

    def test_usage_points_to_the_site_and_warns_against_other_peoples_codes(self):
        self.plugin.cmd_claim(self.player, ["!claim"], minqlx.CHAT_CHANNEL)

        assert_player_was_told(self.player, "^7Usage: ^6!claim CODE^7 - get your code on ^5shanghaiql.netlify.app^7 (sign in).")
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
        self.run_frame()

        assert_player_was_told(self.player, claim_module.MSG_UNAVAILABLE)

    def test_timeout_tells_unavailable(self):
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenRaise(requests.Timeout("slow"))

        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)
        self.run_frame()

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

    # --- join and sign in (password cvar + !yes) -----------------------------

    def joined_player(self, password, steam_id=HUMAN_STEAM_ID, name="Joiner", id=6):
        player = fake_player(steam_id, name, "spectator", id=id)
        player.cvars = {} if password is None else {"password": password, "name": name}
        when(player).tell(any_).thenReturn(None)
        when(player).center_print(any_).thenReturn(None)
        self.connect(player)
        return player

    def test_prompt_on_load_with_valid_password_cvar(self):
        player = self.joined_player(" abc234 ")

        minqlx.EVENT_DISPATCHERS["player_loaded"].dispatch(player)

        for line in claim_module.MSG_JOIN_PROMPT:
            assert_player_was_told(player, line)
        verify(player).center_print(claim_module.MSG_JOIN_CENTER)
        self.assertEqual(self.plugin.pending, {HUMAN_STEAM_ID: (VALID_CODE, self.now)})

    def test_prompt_wording_warns_against_other_peoples_links(self):
        self.assertEqual(claim_module.MSG_JOIN_PROMPT, (
            "^3Website sign-in:^7 type ^2!yes^7 to sign in to ^5shanghaiql.netlify.app^7.",
            "^7Only do this if YOU just clicked ^6Join and sign in^7 there.",
            "^1Never for links from other people.^7",
        ))

    def test_no_prompt_for_invalid_or_missing_password(self):
        for password in (None, "", "secretpw", "ABC23", "ABCDE1", "ABC 234"):
            player = self.joined_player(password)

            self.plugin.handle_player_loaded(player)

            verify(player, times=0).tell(any_)
            verify(player, times=0).center_print(any_)
        self.assertEqual(self.plugin.pending, {})

    def test_no_prompt_for_bots(self):
        bot = self.joined_player(VALID_CODE, steam_id=0, name="Anarki")
        flagged = self.joined_player(VALID_CODE, steam_id=HUMAN_STEAM_ID + 5, name="Flagged")
        flagged.is_bot = True

        self.plugin.handle_player_loaded(bot)
        self.plugin.handle_player_loaded(flagged)

        verify(bot, times=0).tell(any_)
        verify(flagged, times=0).tell(any_)
        self.assertEqual(self.plugin.pending, {})

    def test_no_second_prompt_for_same_pair_on_map_change(self):
        player = self.joined_player(VALID_CODE)

        self.plugin.handle_player_loaded(player)
        self.plugin.handle_player_loaded(player)  # map change: no disconnect
        self.plugin.handle_player_loaded(player)

        assert_player_was_told(player, claim_module.MSG_JOIN_PROMPT[0], times=1)

    def test_reconnect_with_the_same_code_prompts_again(self):
        player = self.joined_player(VALID_CODE)
        other = self.joined_player("HJKMNP", steam_id=HUMAN_STEAM_ID + 1, name="Other", id=7)
        self.plugin.handle_player_loaded(player)
        self.plugin.handle_player_loaded(other)

        self.plugin.handle_player_disconnect(player, "disconnected")

        self.assertEqual(list(self.plugin.prompted), [(HUMAN_STEAM_ID + 1, "HJKMNP")])
        self.plugin.handle_player_loaded(player)  # the site's "try again" link reuses the code
        assert_player_was_told(player, claim_module.MSG_JOIN_PROMPT[0], times=2)
        self.assertEqual(self.plugin.pending[HUMAN_STEAM_ID], (VALID_CODE, self.now))

    def test_new_code_for_same_player_prompts_again(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        player.cvars = {"password": "HJKMNP"}

        self.plugin.handle_player_loaded(player)

        assert_player_was_told(player, claim_module.MSG_JOIN_PROMPT[0], times=2)
        self.assertEqual(self.plugin.pending, {HUMAN_STEAM_ID: ("HJKMNP", self.now)})

    def test_prompted_pairs_are_bounded(self):
        for i in range(claim_module.PROMPTED_MAX + 5):
            self.plugin.remember_prompted((HUMAN_STEAM_ID + i, VALID_CODE))

        self.assertEqual(len(self.plugin.prompted), claim_module.PROMPTED_MAX)
        self.assertNotIn((HUMAN_STEAM_ID, VALID_CODE), self.plugin.prompted)
        self.assertIn((HUMAN_STEAM_ID + claim_module.PROMPTED_MAX + 4, VALID_CODE), self.plugin.prompted)

    def test_prompt_log_never_contains_the_code(self):
        player = self.joined_player(VALID_CODE)
        messages = []
        when(self.plugin.logger).debug(any_).thenAnswer(lambda m: messages.append(m))
        when(self.plugin.logger).info(any_).thenAnswer(lambda m: messages.append(m))

        self.plugin.handle_player_loaded(player)

        self.assertTrue(messages)
        for message in messages:
            self.assertNotIn(VALID_CODE, message)

    def test_yes_claims_stored_code_with_the_same_http_call(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        when(self.plugin).submit(any_, any_, any_, any_).thenAnswer(self.plugin.post_claim)
        self.stub_post(200)

        result = self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)
        self.run_frame()

        self.assertEqual(result, minqlx.RET_STOP_ALL)
        verify(requests).post(
            HOST + "/api/v1/auth/game_login/claim",
            json={"code": VALID_CODE, "steam_id": str(HUMAN_STEAM_ID), "name": "Joiner"},
            headers={"X-Game-Claim-Secret": SECRET},
            timeout=5,
        )
        for line in claim_module.MSG_SUCCESS:
            assert_player_was_told(player, line)
        self.assertEqual(self.plugin.pending, {})
        self.assertIn((HUMAN_STEAM_ID, VALID_CODE), self.plugin.prompted)

    def test_yes_is_stopped_by_the_real_minqlx_dispatch(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        self.stub_submit()

        result = minqlx.EVENT_DISPATCHERS["chat"].dispatch(player, "!yes", minqlx.CHAT_CHANNEL)

        self.assertIs(result, False)
        verify(self.plugin).submit(player, HOST, SECRET, VALID_CODE)

    def test_yes_twice_claims_once_after_a_final_answer(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        when(self.plugin).submit(any_, any_, any_, any_).thenAnswer(self.plugin.post_claim)
        self.stub_post(200)

        self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)
        self.run_frame()
        self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)

        verify(self.plugin, times=1).submit(any_, any_, any_, any_)
        assert_player_was_told(player, claim_module.MSG_NOTHING_TO_CONFIRM[0])

    def test_yes_without_pending_gives_hint(self):
        self.stub_submit()

        result = self.plugin.cmd_yes(self.player, ["!yes"], minqlx.CHAT_CHANNEL)

        self.assertEqual(result, minqlx.RET_STOP_ALL)
        assert_player_was_told(self.player, "^7Nothing to confirm.")
        assert_player_was_told(
            self.player, "^7To sign in on the website, get a code there and type ^6!claim CODE^7.")
        verify(self.plugin, times=0).submit(any_, any_, any_, any_)

    def test_yes_without_pending_during_a_vote_passes_through_to_essentials(self):
        when(self.plugin).is_vote_active().thenReturn(True)

        result = self.plugin.cmd_yes(self.player, ["!yes"], minqlx.CHAT_CHANNEL)

        self.assertEqual(result, minqlx.RET_NONE)
        verify(self.player, times=0).tell(any_)

    def test_yes_with_pending_during_a_vote_still_claims(self):
        when(self.plugin).is_vote_active().thenReturn(True)
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        self.stub_submit()

        result = self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)

        self.assertEqual(result, minqlx.RET_STOP_ALL)
        verify(self.plugin).submit(player, HOST, SECRET, VALID_CODE)

    def test_yes_after_pending_expired_gives_hint(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        self.stub_submit()
        self.now += claim_module.PENDING_TTL_SECONDS + 1

        result = self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)

        self.assertEqual(result, minqlx.RET_STOP_ALL)
        verify(self.plugin, times=0).submit(any_, any_, any_, any_)
        assert_player_was_told(player, claim_module.MSG_NOTHING_TO_CONFIRM[0])
        self.assertEqual(self.plugin.pending, {})

    def test_yes_just_before_expiry_still_claims(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        self.stub_submit()
        self.now += claim_module.PENDING_TTL_SECONDS - 1

        self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)

        verify(self.plugin).submit(player, HOST, SECRET, VALID_CODE)

    def test_yes_uses_the_same_rate_limit_as_claim(self):
        player = self.joined_player(VALID_CODE)
        self.stub_submit()
        for _ in range(claim_module.RATE_LIMIT_ATTEMPTS):
            self.plugin.cmd_claim(player, ["!claim", "bad"], minqlx.CHAT_CHANNEL)
        self.plugin.handle_player_loaded(player)

        self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)

        verify(self.plugin, times=0).submit(any_, any_, any_, any_)
        assert_player_was_told(player, claim_module.MSG_RATE_LIMITED)
        self.assertEqual(self.plugin.peek_pending(HUMAN_STEAM_ID), VALID_CODE)

        self.now += claim_module.RATE_LIMIT_WINDOW_SECONDS + 1
        self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)

        verify(self.plugin).submit(player, HOST, SECRET, VALID_CODE)

    def test_yes_with_empty_secret_tells_not_set_up(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        self.stub_submit()
        setup_cvars({"qlx_qloveClaimSecret": ""})
        when(self.plugin.logger).warning(any_).thenReturn(None)

        self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)

        assert_player_was_told(player, claim_module.MSG_NOT_SET_UP)
        verify(self.plugin, times=0).submit(any_, any_, any_, any_)
        self.assertEqual(self.plugin.peek_pending(HUMAN_STEAM_ID), VALID_CODE)

    def test_yes_is_stopped_even_if_processing_raises(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        when(self.plugin).process(any_, any_).thenRaise(RuntimeError("boom"))
        when2(minqlx.log_exception, any_).thenReturn(None)

        result = self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)

        self.assertEqual(result, minqlx.RET_STOP_ALL)
        assert_player_was_told(player, claim_module.MSG_UNAVAILABLE)
        self.assertEqual(self.plugin.peek_pending(HUMAN_STEAM_ID), VALID_CODE)

    def test_disconnect_clears_pending_for_that_player_only(self):
        player = self.joined_player(VALID_CODE)
        other = self.joined_player("HJKMNP", steam_id=HUMAN_STEAM_ID + 1, name="Other", id=7)
        self.plugin.handle_player_loaded(player)
        self.plugin.handle_player_loaded(other)

        self.plugin.handle_player_disconnect(player, "disconnected")

        self.assertEqual(self.plugin.pending, {HUMAN_STEAM_ID + 1: ("HJKMNP", self.now)})

    # --- !yes keeps the pending code until a final answer -------------------

    def yes_with_http(self, status_code=None, error=None):
        """Prompts a joined player, types !yes and runs the HTTP call and the
        main-thread reply synchronously. Returns the player."""
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        when(self.plugin).submit(any_, any_, any_, any_).thenAnswer(self.plugin.post_claim)
        when(self.plugin.logger).warning(any_).thenReturn(None)
        if error is not None:
            when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenRaise(error)
        else:
            self.stub_post(status_code)

        result = self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)
        self.assertEqual(result, minqlx.RET_STOP_ALL)
        self.run_frame()
        return player

    def test_final_answers_clear_the_pending_code(self):
        for status_code, message in ((200, claim_module.MSG_SUCCESS[0]), (404, claim_module.MSG_UNKNOWN),
                                     (409, claim_module.MSG_USED), (422, claim_module.MSG_REFUSED)):
            self.plugin.pending = {}
            self.plugin.prompted = claim_module.OrderedDict()

            player = self.yes_with_http(status_code)

            assert_player_was_told(player, message)
            self.assertEqual(self.plugin.pending, {}, status_code)

    def test_temporary_failures_keep_the_pending_code(self):
        cases = ((429, claim_module.MSG_RATE_LIMITED), (401, claim_module.MSG_UNAVAILABLE),
                 (500, claim_module.MSG_UNAVAILABLE), (503, claim_module.MSG_UNAVAILABLE))
        for status_code, message in cases:
            self.plugin.pending = {}
            self.plugin.prompted = claim_module.OrderedDict()

            player = self.yes_with_http(status_code)

            assert_player_was_told(player, message)
            self.assertEqual(self.plugin.peek_pending(HUMAN_STEAM_ID), VALID_CODE, status_code)

    def test_network_errors_keep_the_pending_code_and_yes_can_retry(self):
        player = self.yes_with_http(error=requests.ConnectionError("refused"))

        assert_player_was_told(player, claim_module.MSG_UNAVAILABLE)
        self.assertEqual(self.plugin.peek_pending(HUMAN_STEAM_ID), VALID_CODE)

        self.stub_post(200)
        self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)
        self.run_frame()

        assert_player_was_told(player, claim_module.MSG_SUCCESS[0])
        self.assertEqual(self.plugin.pending, {})

    def test_bot_refusal_clears_the_pending_code(self):
        bot = self.joined_player(None, steam_id=0, name="Anarki", id=8)
        self.plugin.pending = {0: (VALID_CODE, self.now)}
        self.stub_submit()

        self.plugin.cmd_yes(bot, ["!yes"], minqlx.CHAT_CHANNEL)

        assert_player_was_told(bot, claim_module.MSG_BOT)
        self.assertEqual(self.plugin.pending, {})

    def test_claim_with_the_pending_code_settles_it_too(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        when(self.plugin).submit(any_, any_, any_, any_).thenAnswer(self.plugin.post_claim)
        self.stub_post(200)

        self.plugin.cmd_claim(player, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)
        self.run_frame()

        self.assertEqual(self.plugin.pending, {})

    def test_final_answer_for_another_code_keeps_the_pending_code(self):
        self.plugin.pending = {HUMAN_STEAM_ID: (VALID_CODE, self.now)}

        self.plugin.deliver(HUMAN_STEAM_ID, "HJKMNP", claim_module.MSG_USED, True)
        self.run_frame()

        self.assertEqual(self.plugin.peek_pending(HUMAN_STEAM_ID), VALID_CODE)

    # --- threading: replies go back on the main thread ----------------------

    def test_submit_is_a_minqlx_thread(self):
        when(self.plugin).post_claim(any_, any_, any_, any_).thenReturn(None)

        thread = self.plugin.submit(self.player, HOST, SECRET, VALID_CODE)
        thread.join(2)

        self.assertTrue(thread.name.endswith("minqlxthread"), thread.name)
        verify(self.plugin).post_claim(self.player, HOST, SECRET, VALID_CODE)

    def test_replies_wait_for_the_next_frame(self):
        self.stub_post(200)

        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)

        verify(self.player, times=0).tell(any_)
        self.run_frame()
        assert_player_was_told(self.player, claim_module.MSG_SUCCESS[0])

    def test_reply_is_dropped_when_the_player_left(self):
        self.stub_post(200)
        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)
        self.disconnect_all()

        self.run_frame()

        verify(self.player, times=0).tell(any_)

    def test_reply_goes_to_the_steam_id_not_the_old_player_object(self):
        self.stub_post(404)
        self.plugin.post_claim(self.player, HOST, SECRET, VALID_CODE)
        rejoined = fake_player(HUMAN_STEAM_ID, "Player", "spectator", id=9)
        when(rejoined).tell(any_).thenReturn(None)
        self.connect(rejoined)

        self.run_frame()

        verify(self.player, times=0).tell(any_)
        assert_player_was_told(rejoined, claim_module.MSG_UNKNOWN)

    # --- global rate limit ---------------------------------------------------

    def test_global_limit_across_players(self):
        self.stub_submit()
        per_player = claim_module.RATE_LIMIT_ATTEMPTS
        players = []
        for i in range(claim_module.GLOBAL_RATE_LIMIT_ATTEMPTS // per_player + 1):
            p = fake_player(HUMAN_STEAM_ID + 100 + i, f"P{i}", "red", id=10 + i)
            when(p).tell(any_).thenReturn(None)
            players.append(p)

        for p in players[:-1]:
            for _ in range(per_player):
                self.plugin.cmd_claim(p, ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)
        result = self.plugin.cmd_claim(players[-1], ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)

        self.assertEqual(result, minqlx.RET_STOP_ALL)
        verify(self.plugin, times=claim_module.GLOBAL_RATE_LIMIT_ATTEMPTS).submit(any_, any_, any_, any_)
        assert_player_was_told(players[-1], claim_module.MSG_RATE_LIMITED)

        self.now += claim_module.RATE_LIMIT_WINDOW_SECONDS + 1
        self.plugin.cmd_claim(players[-1], ["!claim", VALID_CODE], minqlx.CHAT_CHANNEL)
        verify(self.plugin, times=claim_module.GLOBAL_RATE_LIMIT_ATTEMPTS + 1).submit(any_, any_, any_, any_)

    # --- automatic IP-bound claim on load ----------------------------------

    PLAYER_IP = "203.0.113.7"

    def auto_player(self, ip=PLAYER_IP + ":27960"):
        player = self.joined_player(VALID_CODE)
        player.ip = ip
        return player

    def stub_auto_post(self, status_code, body=None):
        response = fake_response(status_code)
        when(response).json().thenReturn(body or {})
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenReturn(response)

    def load_with_auto(self, player):
        """Loads the player with submit_auto running synchronously, then runs
        the main-thread reply."""
        when(self.plugin).submit_auto(any_, any_, any_, any_, any_).thenAnswer(self.plugin.post_auto_claim)
        when(self.plugin.logger).warning(any_).thenReturn(None)
        self.plugin.handle_player_loaded(player)
        self.run_frame()

    def assert_prompted(self, player):
        for line in claim_module.MSG_JOIN_PROMPT:
            assert_player_was_told(player, line)
        verify(player).center_print(claim_module.MSG_JOIN_CENTER)
        self.assertEqual(self.plugin.peek_pending(player.steam_id), VALID_CODE)

    def test_auto_payload_has_auto_flag_and_ip_without_port(self):
        player = self.auto_player()
        self.stub_auto_post(200)

        self.load_with_auto(player)

        verify(requests).post(
            HOST + "/api/v1/auth/game_login/claim",
            json={"code": VALID_CODE, "steam_id": str(HUMAN_STEAM_ID), "name": "Joiner",
                  "auto": True, "ip": self.PLAYER_IP},
            headers={"X-Game-Claim-Secret": SECRET},
            timeout=5,
        )

    def test_auto_success_signs_in_without_a_prompt(self):
        player = self.auto_player()
        self.stub_auto_post(200)

        self.load_with_auto(player)

        assert_player_was_told(player, "^2Signed in on the website^7 as Joiner^7.")
        assert_player_was_told(player, "^7Only use ^6Join and sign in^7 on ^5shanghaiql.netlify.app^7 yourself.")
        assert_player_was_told(player, claim_module.MSG_JOIN_PROMPT[0], times=0)
        verify(player, times=0).center_print(any_)
        self.assertEqual(self.plugin.pending, {})
        self.assertIn((HUMAN_STEAM_ID, VALID_CODE), self.plugin.used)

    def test_auto_success_is_not_retried_after_reconnect(self):
        player = self.auto_player()
        self.stub_auto_post(200)
        self.load_with_auto(player)

        self.plugin.handle_player_disconnect(player, "disconnected")
        self.load_with_auto(player)

        verify(requests, times=1).post(any_, json=any_, headers=any_, timeout=any_)

    def test_auto_reply_waits_for_the_next_frame_and_needs_the_player(self):
        player = self.auto_player()
        self.stub_auto_post(200)
        when(self.plugin).submit_auto(any_, any_, any_, any_, any_).thenAnswer(self.plugin.post_auto_claim)

        self.plugin.handle_player_loaded(player)
        verify(player, times=0).tell(any_)
        self.disconnect_all()
        self.run_frame()

        verify(player, times=0).tell(any_)
        self.assertIn((HUMAN_STEAM_ID, VALID_CODE), self.plugin.used)

    def test_ip_mismatch_falls_back_to_prompt_then_yes_claims_without_auto(self):
        player = self.auto_player()
        self.stub_auto_post(409, {"error": "ip_mismatch"})

        self.load_with_auto(player)

        self.assert_prompted(player)
        self.assertNotIn((HUMAN_STEAM_ID, VALID_CODE), self.plugin.used)

        when(self.plugin).submit(any_, any_, any_, any_).thenAnswer(self.plugin.post_claim)
        self.stub_post(200)
        self.plugin.cmd_yes(player, ["!yes"], minqlx.CHAT_CHANNEL)
        self.run_frame()

        verify(requests).post(
            HOST + "/api/v1/auth/game_login/claim",
            json={"code": VALID_CODE, "steam_id": str(HUMAN_STEAM_ID), "name": "Joiner"},
            headers={"X-Game-Claim-Secret": SECRET},
            timeout=5,
        )
        assert_player_was_told(player, claim_module.MSG_SUCCESS[0])
        self.assertEqual(self.plugin.pending, {})

    def test_stale_codes_are_silent_and_marked_used(self):
        cases = ((404, {"error": "unknown"}), (409, {"error": "code already claimed"}), (422, {}))
        for status_code, body in cases:
            self.plugin.used = claim_module.OrderedDict()
            self.plugin.prompted = claim_module.OrderedDict()
            player = self.auto_player()
            self.stub_auto_post(status_code, body)

            self.load_with_auto(player)

            verify(player, times=0).tell(any_)
            verify(player, times=0).center_print(any_)
            self.assertEqual(self.plugin.pending, {}, status_code)
            self.assertIn((HUMAN_STEAM_ID, VALID_CODE), self.plugin.used, status_code)

    def test_transient_failures_fall_back_to_prompt(self):
        for status_code in (429, 500, 503, 401):
            self.plugin.pending = {}
            self.plugin.prompted = claim_module.OrderedDict()
            player = self.auto_player()
            self.stub_auto_post(status_code)

            self.load_with_auto(player)

            self.assert_prompted(player)

    def test_unreadable_409_falls_back_to_prompt(self):
        player = self.auto_player()
        response = fake_response(409)
        when(response).json().thenRaise(ValueError("not json"))
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenReturn(response)

        self.load_with_auto(player)

        self.assert_prompted(player)

    def test_network_error_falls_back_to_prompt(self):
        player = self.auto_player()
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenRaise(requests.Timeout("slow"))

        self.load_with_auto(player)

        self.assert_prompted(player)

    def test_no_ip_goes_straight_to_prompt(self):
        for ip in (None, "", "   "):
            self.plugin.pending = {}
            self.plugin.prompted = claim_module.OrderedDict()
            player = self.auto_player(ip=ip)
            when(self.plugin).submit_auto(any_, any_, any_, any_, any_).thenReturn(None)

            self.plugin.handle_player_loaded(player)

            verify(self.plugin, times=0).submit_auto(any_, any_, any_, any_, any_)
            self.assert_prompted(player)

    def test_empty_secret_goes_straight_to_prompt(self):
        setup_cvars({"qlx_qloveClaimSecret": ""})
        player = self.auto_player()
        when(self.plugin).submit_auto(any_, any_, any_, any_, any_).thenReturn(None)

        self.plugin.handle_player_loaded(player)

        verify(self.plugin, times=0).submit_auto(any_, any_, any_, any_, any_)
        self.assert_prompted(player)

    def test_auto_uses_the_rate_limit_and_falls_back_to_prompt(self):
        player = self.auto_player()
        self.stub_submit()
        for _ in range(claim_module.RATE_LIMIT_ATTEMPTS):
            self.plugin.cmd_claim(player, ["!claim", "bad"], minqlx.CHAT_CHANNEL)
        when(self.plugin).submit_auto(any_, any_, any_, any_, any_).thenReturn(None)

        self.plugin.handle_player_loaded(player)

        verify(self.plugin, times=0).submit_auto(any_, any_, any_, any_, any_)
        self.assert_prompted(player)

    def test_auto_attempt_counts_towards_the_rate_limit(self):
        player = self.auto_player()
        when(self.plugin).submit_auto(any_, any_, any_, any_, any_).thenReturn(None)

        self.plugin.handle_player_loaded(player)

        self.assertEqual(len(self.plugin.attempts[HUMAN_STEAM_ID]), 1)
        verify(self.plugin).submit_auto(player, HOST, SECRET, VALID_CODE, self.PLAYER_IP)

    def test_auto_logs_never_contain_the_code_or_ip(self):
        messages = []
        for status_code in (200, 503):
            self.plugin.prompted = claim_module.OrderedDict()
            self.plugin.used = claim_module.OrderedDict()
            player = self.auto_player()
            self.stub_auto_post(status_code)
            when(self.plugin).submit_auto(any_, any_, any_, any_, any_).thenAnswer(self.plugin.post_auto_claim)
            for level in ("debug", "info", "warning"):
                when2(getattr(self.plugin.logger, level), any_).thenAnswer(lambda m: messages.append(m))
            self.plugin.handle_player_loaded(player)
            self.run_frame()
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenRaise(requests.ConnectionError("x"))
        self.plugin.post_auto_claim(self.auto_player(), HOST, SECRET, VALID_CODE, self.PLAYER_IP)

        self.assertTrue(messages)
        for message in messages:
            self.assertNotIn(VALID_CODE, message)
            self.assertNotIn(self.PLAYER_IP, message)
            self.assertNotIn(SECRET, message)

    def test_auto_messages_fit_the_chat_width(self):
        long_name = "N" * 30
        for line in (claim_module.MSG_AUTO_SUCCESS_NAME.format(name=long_name),
                     claim_module.MSG_AUTO_SUCCESS_WARNING):
            self.assertLessEqual(len(re.sub(r"\^[0-9]", "", line)), 80, line)

    def test_load_errors_are_logged_not_raised(self):
        player = self.joined_player(VALID_CODE)
        when(self.plugin).prompt_join_sign_in(any_).thenRaise(RuntimeError("boom"))
        when2(minqlx.log_exception, any_).thenReturn(None)

        self.plugin.handle_player_loaded(player)

        verify(minqlx).log_exception(self.plugin)

    def test_join_messages_fit_the_chat_width(self):
        for line in claim_module.MSG_JOIN_PROMPT + claim_module.MSG_NOTHING_TO_CONFIRM:
            self.assertLessEqual(len(re.sub(r"\^[0-9]", "", line)), 80, line)

    def setUp_player(self):
        self.player = fake_player(HUMAN_STEAM_ID, "Player", "red", id=3)
        when(self.player).tell(any_).thenReturn(None)
        self.connect(self.player)


class TestJoinMessageDelay(TestClaim):
    """The join sign-in messages wait JOIN_MESSAGE_DELAY_SECONDS, so they show after the
    message of the day (motd.py tells it 2 s after the player loaded) instead of under it."""

    def setUp(self):
        super().setUp()
        self.scheduled = []
        when(minqlx.frame_tasks).enter(any_, any_, any_, any_, any_).thenAnswer(
            lambda time, _priority, func, args, kwargs: self.scheduled.append((time, func, args, kwargs)))

    def run_scheduled(self):
        while self.scheduled:
            _time, func, args, kwargs = self.scheduled.pop(0)
            func(*args, **kwargs)

    def test_delay_is_after_the_motd(self):
        self.assertGreater(claim_module.JOIN_MESSAGE_DELAY_SECONDS, 2)

    def test_prompt_waits_but_yes_works_at_once(self):
        player = self.joined_player(VALID_CODE)

        self.plugin.handle_player_loaded(player)

        verify(player, times=0).tell(any_)
        verify(player, times=0).center_print(any_)
        self.assertEqual([t[0] for t in self.scheduled], [claim_module.JOIN_MESSAGE_DELAY_SECONDS])
        self.assertEqual(self.plugin.pending, {HUMAN_STEAM_ID: (VALID_CODE, self.now)})
        self.run_scheduled()
        for line in claim_module.MSG_JOIN_PROMPT:
            assert_player_was_told(player, line)
        verify(player).center_print(claim_module.MSG_JOIN_CENTER)

    def test_auto_sign_in_message_waits(self):
        player = self.joined_player(VALID_CODE)

        self.plugin.deliver_auto(HUMAN_STEAM_ID, VALID_CODE, "signed_in")   # queued for the next frame
        self.run_frame()

        verify(player, times=0).tell(any_)
        self.assertEqual(len(self.scheduled), 1)
        self.run_scheduled()
        assert_player_was_told(player, claim_module.MSG_AUTO_SUCCESS_NAME.format(name=player.clean_name))
        assert_player_was_told(player, claim_module.MSG_AUTO_SUCCESS_WARNING)

    def test_nothing_told_if_the_player_left_before_the_delay(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)

        self.disconnect_all()
        self.run_scheduled()

        verify(player, times=0).tell(any_)
        verify(player, times=0).center_print(any_)

    def test_no_stale_prompt_after_a_rejoin(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        self.plugin.handle_player_disconnect(player, "disconnected")
        newcomer = self.joined_player(None, name="Rejoined")   # same Steam ID, no code this time

        self.run_scheduled()

        verify(player, times=0).tell(any_)
        verify(newcomer, times=0).tell(any_)

    def test_no_prompt_once_the_code_was_settled(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.handle_player_loaded(player)
        self.plugin.settle_pending(HUMAN_STEAM_ID, VALID_CODE)   # e.g. !yes signed in before the prompt showed

        self.run_scheduled()

        verify(player, times=0).tell(any_)
        verify(player, times=0).center_print(any_)

    def test_sign_in_confirmation_goes_to_whoever_has_the_steam_id_then(self):
        player = self.joined_player(VALID_CODE)
        self.plugin.deliver_auto(HUMAN_STEAM_ID, VALID_CODE, "signed_in")
        self.run_frame()
        newcomer = self.joined_player(None, name="Rejoined")   # same Steam ID, new player object

        self.run_scheduled()

        verify(player, times=0).tell(any_)
        assert_player_was_told(newcomer, claim_module.MSG_AUTO_SUCCESS_WARNING)


# TestJoinMessageDelay reuses TestClaim's fixture only, not its tests.
for _name in [n for n in vars(TestClaim) if n.startswith("test_")]:
    if _name not in vars(TestJoinMessageDelay):
        setattr(TestJoinMessageDelay, _name, None)
