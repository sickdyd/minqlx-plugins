from minqlx_plugin_test import setup_plugin, setup_cvars, fake_player, unstub

import unittest

import minqlx
import requests
from mockito import mock, when, when2, verify, any as any_

from webchat import webchat

SECRET = "chat-secret"
HOST = "http://qlove.test:3000"
HUMAN = 76561198000000001
OTHER = 76561198000000002


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def fake_response(status_code):
    response = mock()
    response.status_code = status_code
    return response


class TestWebchat(unittest.TestCase):

    def setUp(self):
        setup_plugin()
        when2(minqlx.set_cvar_once, any_, any_, any_).thenReturn(False)
        setup_cvars({
            "qlx_qloveLeaderboardsHost": HOST + "/",
            "qlx_webchatSecret": SECRET,
            "sv_hostname": "-= Shanghai.CA.5v5.TERMINATOR =-",
            "qlx_commandPrefix": "!",
        })
        minqlx.EVENT_DISPATCHERS["chat"].return_value = True
        self.clock = FakeClock()
        self.plugin = webchat(clock=self.clock)
        self.sent = []
        when(self.plugin).send(any_, any_, any_).thenAnswer(lambda *args: self.sent.append(args))
        self.player = fake_player(HUMAN, "^1Fyre", "red")

    def tearDown(self):
        unstub()

    def say(self, msg, player=None, channel=None):
        return self.plugin.handle_chat(player or self.player, msg, channel or minqlx.CHAT_CHANNEL)

    def test_sends_a_public_line(self):
        self.say("gg wp")

        self.assertEqual(self.sent, [(HOST + "/", SECRET, {
            "name": "^1Fyre", "message": "gg wp", "steam_id": str(HUMAN),
            "server": "-= Shanghai.CA.5v5.TERMINATOR =-",
        })])

    def test_never_sends_team_or_spectator_chat(self):
        for channel in (minqlx.RED_TEAM_CHAT_CHANNEL, minqlx.BLUE_TEAM_CHAT_CHANNEL,
                        minqlx.SPECTATOR_CHAT_CHANNEL, minqlx.FREE_CHAT_CHANNEL):
            self.say("rush b", channel=channel)

        self.assertEqual(self.sent, [])

    def test_never_sends_commands(self):
        for msg in ("!claim ABC234", " /kill", "^7!elo", "^1 !yes", "^7 ^7!elo", " ^2 /kill"):
            self.clock.now += 10
            self.say(msg)

        self.assertEqual(self.sent, [])

    def test_never_sends_a_command_with_a_custom_prefix(self):
        setup_cvars({"qlx_qloveLeaderboardsHost": HOST, "qlx_webchatSecret": SECRET,
                     "sv_hostname": "x", "qlx_commandPrefix": "."})

        self.say(".elo")

        self.assertEqual(self.sent, [])

    def test_never_sends_anything_that_may_carry_a_sign_in_code(self):
        for msg in ("claim K7M2QX", "how do I CLAIM", "K7M2QX", " ^3k7m2qx "):
            self.clock.now += 10
            self.say(msg)

        self.assertEqual(self.sent, [])

    def test_still_sends_ordinary_six_letter_words_in_a_sentence(self):
        self.say("STREAM is up")

        self.assertEqual(len(self.sent), 1)

    def test_never_sends_a_line_an_earlier_plugin_hid(self):
        minqlx.EVENT_DISPATCHERS["chat"].return_value = False   # RET_STOP_EVENT

        self.say("muted words")

        self.assertEqual(self.sent, [])

    def test_never_sends_bots_or_blank_lines(self):
        self.say("hi", player=fake_player(0, "Anarki", "blue"))
        self.say("   ")

        self.assertEqual(self.sent, [])

    def test_sends_nothing_without_a_secret(self):
        setup_cvars({"qlx_qloveLeaderboardsHost": HOST, "qlx_webchatSecret": "", "sv_hostname": "x"})

        self.say("gg")

        self.assertEqual(self.sent, [])

    def test_one_line_per_player_every_two_seconds(self):
        self.say("one")
        self.clock.now += 1
        self.say("two")
        self.say("other", player=fake_player(OTHER, "Ghost", "blue"))
        self.clock.now += 1.5
        self.say("three")

        self.assertEqual([args[2]["message"] for args in self.sent], ["one", "other", "three"])

    def test_cuts_long_lines(self):
        self.say("x" * 400)

        self.assertEqual(len(self.sent[0][2]["message"]), 150)

    def test_post_shape(self):
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenReturn(fake_response(201))

        self.plugin.post(HOST + "/", SECRET, {"message": "gg"})

        verify(requests).post(HOST + "/api/v1/live_chat", json={"message": "gg"},
                              headers={"X-Live-Chat-Secret": SECRET}, timeout=(1, 2))

    def test_post_logs_failures_and_never_raises(self):
        messages = []
        when(self.plugin.logger).warning(any_).thenAnswer(lambda m: messages.append(m))
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenRaise(requests.ConnectionError("down"))
        self.plugin.post(HOST, SECRET, {})
        when(requests).post(any_, json=any_, headers=any_, timeout=any_).thenReturn(fake_response(401))
        self.plugin.post(HOST, SECRET, {})

        self.assertEqual(len(messages), 2)
        self.assertNotIn(SECRET, " ".join(messages))
