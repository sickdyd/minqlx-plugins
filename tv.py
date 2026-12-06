# tv.py - live view of the match for the website, from a spectator bot.
#
# Needs minqlx-tv (the minqlx build with tv.c, branch tv of the minqlx fork): its tv_start command writes the bot's
# snapshots to qlx_tvFile as demo records, which the tv relay serves to the site.
# On a stock minqlx the plugin loads, says so once, and does nothing.
#
# The bot sits in spectator and follows a player: whoever made the last kill, at most
# every qlx_tvSwitchSeconds, and someone else when that player leaves the game.
#
# Uses:
# - set qlx_tvEnabled "1"          "0" removes the bot and stops the stream
# - set qlx_tvBotName "TV"         name the bot shows on the scoreboard
# - set qlx_tvBotModel "crash"     bot character used by addbot
# - set qlx_tvSwitchSeconds "8"    least time on one player before switching to a killer
# - set qlx_tvAutoReady "0"        "1" on a bots-only test server: start the match in warmup
#                                  (bots never ready up); never while a human plays
#
# Next to the stream (qlx_tvFile with .json instead of .tvs) it writes the game's status every
# STATUS_SECONDS for the live page: map, state, round, score, players and the last kills.
#
# Commands (admin): !tv [on|off|status]

import collections
import json
import os
import re
import time

import minqlx

VERSION = "v1.0"
STEAM_ID64_BASE = 76561197960265728
BOT_STEAM_ID_BASE = 90071996842377216   # Quake Live gives bots this plus their slot
PLAYING_TEAMS = ("free", "red", "blue")
CHECK_SECONDS = 5
START_DELAY = 3
RESTART_SECONDS = 15        # least time between two tv_start (each one restarts every viewer)
SAFE_NAME = re.compile(r"^[\w.-]{1,32}$")   # what may go into the addbot command
AUTO_READY_SECONDS = 30
STATUS_SECONDS = 2
KILLS_KEPT = 8
NOT_KILLS = ("SWITCHTEAM",)   # a team switch (balancing) is reported as a death



def model_of(player):
    """The player's model ("sarge/blue"), "" when their userinfo can't be read."""
    try:
        return str(player.model or "")
    except (KeyError, ValueError, AttributeError, TypeError):
        return ""

class tv(minqlx.Plugin):
    def __init__(self):
        super().__init__()
        self.set_cvar_once("qlx_tvEnabled", "1")
        self.set_cvar_once("qlx_tvBotName", "TV")
        self.set_cvar_once("qlx_tvBotModel", "crash")
        self.set_cvar_once("qlx_tvSwitchSeconds", "8")
        self.set_cvar_once("qlx_tvAutoReady", "0")

        self.streaming_id = None   # client id tv_start was given, until the map changes
        self.target_id = None      # who the bot follows
        self.switched_at = 0.0
        self.adding_since = 0.0    # addbot sent, waiting for the bot to appear
        self.readied_at = 0.0      # last allready (qlx_tvAutoReady)
        self.started_at = 0.0      # last tv_start
        self.round = 0             # current round (round_start)
        self.kills = collections.deque(maxlen=KILLS_KEPT)
        self.status_warned = False
        self.warned_unavailable = False

        self.unloaded = False
        self.add_hook("unload", self.handle_unload)
        self.add_hook("map", self.handle_map)
        self.add_hook("player_disconnect", self.handle_player_disconnect)
        self.add_hook("team_switch", self.handle_team_switch)
        self.add_hook("kill", self.handle_kill)
        self.add_hook("round_start", self.handle_round_start)
        self.add_hook("game_start", self.handle_game_start)
        self.add_command("tv", self.cmd_tv, 3, usage="[on|off|status]")

        self.check_loop()
        self.status_loop()

    def available(self):
        # qlx_tvFps is registered by tv.c (minqlx-tv); stock minqlx has no tv_start
        if self.get_cvar("qlx_tvFps") is not None:
            return True
        if not self.warned_unavailable:
            self.warned_unavailable = True
            minqlx.console_print("^3tv:^7 this server runs stock minqlx (no tv_start); the plugin is idle.\n")
        return False

    # ------------------------------------------------------------------ events

    def handle_unload(self, plugin):
        # a reload makes a new instance; this one's check loop must end with it
        if plugin == self.__class__.__name__:
            self.unloaded = True

    def handle_map(self, mapname, factory):
        # tv.c stops on a map change; the bot re-enters the new map by itself
        self.streaming_id = None
        self.target_id = None
        self.started_at = 0.0
        self.round = 0
        self.kills.clear()

    def handle_game_start(self, data):
        # a new match on the same map: last match's round and kills don't carry over
        self.round = 0
        self.kills.clear()

    def handle_round_start(self, round_number):
        self.round = round_number

    def handle_player_disconnect(self, player, reason):
        if player.id == self.streaming_id:
            self.streaming_id = None
        if player.id == self.target_id:
            self.target_id = None
            self.follow_someone_next_frame()

    def handle_team_switch(self, player, old_team, new_team):
        if player.id == self.target_id and new_team not in PLAYING_TEAMS:
            self.target_id = None
            self.follow_someone_next_frame()
        bot = self.find_bot()
        if bot and player.id == bot.id and new_team != "spectator":
            bot.put("spectator")   # a teamplay plugin or a vote moved it

    def handle_kill(self, victim, killer, data):
        if victim and killer and (data or {}).get("MOD") not in NOT_KILLS:
            self.kills.append({"t": int(time.time()), "killer": killer.name, "victim": victim.name,
                               "weapon": (data or {}).get("MOD", "")})
        if not killer or self.streaming_id is None:
            return
        if killer.id == self.target_id:
            return
        if time.time() - self.switched_at < self.get_cvar("qlx_tvSwitchSeconds", int):
            return
        self.follow(killer)

    # ------------------------------------------------------------------ command

    def cmd_tv(self, player, msg, channel):
        if len(msg) > 1 and msg[1].lower() in ("on", "off"):
            on = msg[1].lower() == "on"
            self.set_cvar("qlx_tvEnabled", "1" if on else "0")
            if not on:
                self.stop()
            channel.reply("^3TV is {}^7.".format("on" if on else "off"))
            return
        bot = self.find_bot()
        target = self.by_id(self.target_id)
        channel.reply("^3TV:^7 {}, bot {}, streaming {}, following {}".format(
            "on" if self.get_cvar("qlx_tvEnabled", bool) else "off",
            bot.id if bot else "none",
            "yes" if self.streaming_id is not None else "no",
            target.clean_name if target else "nobody"))

    # ------------------------------------------------------------------ loop

    @minqlx.delay(CHECK_SECONDS)
    def check_loop(self):
        if self.unloaded:
            return
        try:
            self.check()
        except Exception as e:   # one bad tick must not end the loop
            minqlx.console_print("^1tv:^7 check failed: {}\n".format(e))
        self.check_loop()

    @minqlx.delay(STATUS_SECONDS)
    def status_loop(self):
        if self.unloaded:
            return
        try:
            self.write_status()
        except Exception as e:   # keep the loop going
            minqlx.console_print("^1tv:^7 status failed: {}\n".format(e))
        self.status_loop()

    def status_path(self):
        stream = self.get_cvar("qlx_tvFile") or ""
        if not stream.endswith(".tvs"):
            return None
        return stream[:-len(".tvs")] + ".json"

    def build_status(self):
        game = self.game
        bot = self.find_bot()
        players = sorted((p for p in self.all_players() if not (bot and p.id == bot.id) and not self.is_bot_tv(p)),
                         key=lambda p: p.id)
        return {
            "time": int(time.time()),
            "map": game.map if game else "",
            "state": game.state if game else "",
            "round": self.round if game and game.state == "in_progress" else 0,
            "red": game.red_score if game else 0,
            "blue": game.blue_score if game else 0,
            "tv": bot.id if bot else None,
            "follow": self.target_id,   # whom the TV bot follows (the page's "Director")
            "players": [{"id": p.id, "name": p.name, "team": p.team, "score": p.score,
                         "steam_id": str(p.steam_id), "model": model_of(p)} for p in players],
            "kills": list(self.kills),
        }

    # written to a temp file and renamed: the API never reads half a file
    def write_status(self):
        path = self.status_path()
        if not path:
            return
        tmp = path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(self.build_status(), f, separators=(",", ":"))
            os.replace(tmp, path)
        except OSError as e:
            if not self.status_warned:
                self.status_warned = True
                minqlx.console_print("^1tv:^7 can't write {}: {}\n".format(path, e))

    def check(self):
        if not self.get_cvar("qlx_tvEnabled", bool) or not self.available():
            return
        self.auto_ready()
        bot = self.find_bot()
        if not bot:
            self.streaming_id = None
            self.add_bot()
            return
        self.adding_since = 0.0
        for extra in self.tv_bots()[1:]:
            minqlx.console_command("kick {}".format(extra.id))
        if bot.team != "spectator":
            bot.put("spectator")
            return
        if self.streaming_id != bot.id or not self.get_cvar("qlx_tvActive", bool):
            if time.time() - self.started_at >= RESTART_SECONDS:
                self.start(bot)
            return
        target = self.by_id(self.target_id)
        if not target or target.team not in PLAYING_TEAMS:
            self.follow_someone()

    def auto_ready(self):
        if not self.get_cvar("qlx_tvAutoReady", bool):
            return
        game = self.game
        if not game or game.state != "warmup":
            return
        playing = [p for p in self.all_players() if p.team in PLAYING_TEAMS]
        if len(playing) < 2 or any(not self.is_bot(p) for p in playing):
            return
        if time.time() - self.readied_at < AUTO_READY_SECONDS:
            return
        self.readied_at = time.time()
        minqlx.console_command("allready")

    # ------------------------------------------------------------------ bot

    def tv_bots(self):
        name = self.get_cvar("qlx_tvBotName").lower()
        return sorted((p for p in self.all_players() if self.is_bot(p) and p.clean_name.lower() == name),
                      key=lambda p: p.id)

    def all_players(self):
        return self.players() or []

    def by_id(self, client_id):
        if client_id is None:
            return None
        return next((p for p in self.all_players() if p.id == client_id), None)

    def find_bot(self):
        bots = self.tv_bots()
        return bots[0] if bots else None

    @staticmethod
    def is_bot(player):
        sid = getattr(player, "steam_id", 0)
        if not isinstance(sid, int):
            return True
        return sid < STEAM_ID64_BASE or BOT_STEAM_ID_BASE <= sid < BOT_STEAM_ID_BASE + 64

    def add_bot(self):
        if self.adding_since and time.time() - self.adding_since < 20:
            return
        if not self.get_cvar("bot_enable", bool):
            minqlx.console_print("^3tv:^7 bot_enable is 0; set it to 1 (needs a map change) for the TV bot.\n")
            self.adding_since = time.time()
            return
        self.adding_since = time.time()
        model, name = self.get_cvar("qlx_tvBotModel"), self.get_cvar("qlx_tvBotName")
        if not (SAFE_NAME.match(model or "") and SAFE_NAME.match(name or "")):
            minqlx.console_print("^1tv:^7 qlx_tvBotModel and qlx_tvBotName may only use letters, digits, . and -.\n")
            return
        minqlx.console_command("addbot {} 1 spectator 0 {}".format(model, name))

    def start(self, bot):
        self.started_at = time.time()
        minqlx.console_command("tv_start {}".format(bot.id))
        self.streaming_id = bot.id
        self.target_id = None
        self.follow_someone()

    def stop(self):
        minqlx.console_command("tv_stop")
        self.streaming_id = None
        self.target_id = None
        bot = self.find_bot()
        if bot:
            minqlx.console_command("kick {}".format(bot.id))

    # ------------------------------------------------------------------ following

    @minqlx.next_frame
    def follow_someone_next_frame(self):
        self.follow_someone()

    def follow_someone(self):
        playing = [p for p in self.all_players() if p.team in PLAYING_TEAMS and not self.is_bot_tv(p)]
        if not playing:
            self.target_id = None
            return
        # the best score first: usually where the action is
        playing.sort(key=lambda p: p.score, reverse=True)
        self.follow(playing[0])

    def is_bot_tv(self, player):
        bot = self.find_bot()
        return bot is not None and player.id == bot.id

    def follow(self, target):
        bot = self.find_bot()
        if not bot or target.id == bot.id:
            return
        minqlx.client_command(bot.id, "follow {}".format(target.id))
        self.target_id = target.id
        self.switched_at = time.time()
