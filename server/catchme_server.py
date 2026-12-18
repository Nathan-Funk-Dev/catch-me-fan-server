"""
Catch Me (Steam app 421030) replacement server.

Rebuilt from the decompiled client (Assembly-CSharp: ClientSocket, PlayerInfo,
StealingLevelController, SafeHouse ...). The official servers
(catchme-server-{global,china}.com:42788) are gone.

Wire protocol
-------------
* WebSocket (websocket-sharp client), text frames, path "/".
* Every frame = base64( DES-CBC-PKCS7( utf8(message) ) ), key = IV = b"ZuoBuLai".
* message = "command|arg1|arg2|..."  (Globals.self.separator == "|").
* A player record ("StealingInfo") is 36 fields joined with "&" (see pack_info).

Run:  python catchme_server.py [--host 0.0.0.0] [--port 42788] [--data DIR] [-v]
"""

import argparse
import asyncio
import base64
import json
import logging
import math
import os
import random
import re
import time

from Crypto.Cipher import DES
from Crypto.Util.Padding import pad, unpad
import websockets

from accounts import Accounts, PlayerKeys

log = logging.getLogger("catchme")

SEP = "|"
DES_KEY = b"ZuoBuLai"

# ---------------------------------------------------------------- tunables --
BUILDING_COUNT = 25          # building_0 .. building_24 in the Safehouse scene
# Scene hierarchy (level1): clouds_k covers these buildings. 0-2 are always open.
CLOUD_BUILDINGS = [[3, 4], [5, 6], [7, 8], [9, 10, 11], [12, 13, 14],
                   [15, 16, 17], [18, 19], [20, 21], [22, 23, 24]]
CLOUD_PRICES = [3000, 5000, 8000, 12000, 16000, 20000, 25000, 30000, 40000]  # all from 2016 videos
PVE_LEVEL_COUNT = 38         # Resources pve_0 .. pve_37
NEW_TARGET_DELAY = 120       # seconds a "None" building waits before a new target
# Videos: a fresh rose building shows ~10 min left with 1 rose, 2 roses by 4m20s, still 2
# at 5m13s, 3 at 9m49s. 600/240 fits all of that: roses at 0, 4 and 8 minutes.
ROSE_CYCLE = 240             # seconds between roses on a rose building
ROSE_TOTAL = 600             # lifetime of a rose building (=> total/cycle + 1 roses)
INCOME_INTERVAL = 600        # guards' "performing income" drop every N seconds
MAX_OFFLINE_INCOME_DROPS = 36
MAX_CASH_ON_FLOOR = 500
MAX_REPLAYS = 30
MAX_DROPPED_ITEMS = 200
MIN_KEY_LEN = 16
STEAM_ID = re.compile(r"7656119[0-9]{10}")   # also used as a file name
PVP_TARGET_CHANCE = 0.5      # chance a new target is a real player (if any exist)
DEFENSE_REWARD_ROSES = 2     # roses for a defender whose guards stopped the thief
ALL_PLAYERS_ARE_FRIENDS = True  # list every player on this server as a friend
DUPLICATE_LOCKOUT = 300      # seconds an account is locked after being logged in twice at once
ALIVE_TIMEOUT = 3            # seconds to wait for the old connection's pong on a second login

TRICKS = ["hypnosis", "flashGrenade", "dove", "unlocker", "disguise", "shotLight", "flyUp"]
START_INVENTORY = {"hypnosis": 5, "flashGrenade": 10, "dove": 5}
MAGES = ["Rosa", "Walter", "Perona"]
TUTORIAL = ["GetChest", "Sneaking_intro", "Hypnosis_intro", "FlashGrenade", "InitMyMaze", "Over"]
# Target names are keys in the client's MultiLanguageTable; nothing in the client uses them,
# so they were the original server's pool. Videos show e.g. "Lv.1 GunPoint", "Lv.1 Staring".
BOT_NAMES = ["poker_face", "cat_eye_lady", "cash_eye", "kaitokid", "magic_thief", "silver_wing",
             "staring", "under_moon", "in_the_shadow", "quitely", "gambling", "cover_truth",
             "secret_keeper", "now_you_see_me", "COC", "boom_beach", "spy_mouse", "VR",
             "mark_of_the_ninja", "stealth_inc", "crap_game", "gun_point", "Nights Chapter VII",
             "Toichi_Kuroba", "Arsène Lupin", "Maurice Leblanc"]


# ------------------------------------------------------------------ crypto --
def encrypt(text: str) -> str:
    c = DES.new(DES_KEY, DES.MODE_CBC, iv=DES_KEY)
    return base64.b64encode(c.encrypt(pad(text.encode("utf-8"), 8))).decode("ascii")


def decrypt(data: str):
    try:
        c = DES.new(DES_KEY, DES.MODE_CBC, iv=DES_KEY)
        raw = unpad(c.decrypt(base64.b64decode(data)), 8)
        return raw.decode("utf-8-sig")
    except Exception:
        return None


# ----------------------------------------------------------------- helpers --
def b(v) -> str:
    return "True" if v else "False"


def to_bool(s) -> bool:
    return str(s).strip().lower() == "true"


def to_num(s, default=0.0) -> float:
    try:
        v = float(str(s).strip().replace(",", "."))
    except ValueError:
        return default
    return v if math.isfinite(v) else default


def num_str(v) -> str:
    """Culture-safe number for the client's float.Parse/int.Parse: an integer."""
    return str(int(round(v)))


def rand_unit() -> str:
    return "%.7f" % random.random()


def now() -> float:
    return time.time()


# ------------------------------------------------------------ player model --
def new_building(pos: int) -> dict:
    return {"posID": str(pos), "type": "None", "unpickedRose": 0, "everClicked": False,
            "targetName": "", "isPvP": False, "seed": 0, "pveIdx": 0,
            "roseStart": 0.0, "roseEnd": 0.0, "roseTotal": ROSE_TOTAL, "roseCycle": ROSE_CYCLE,
            "roseGrown": 0, "bornEnd": 0.0, "mazeLv": 1, "randomLevel": False,
            "targetSteamID": "0", "targetNote": ""}


def new_player(steam_id: str, name: str) -> dict:
    p = {
        "steamID": steam_id, "name": name, "tutorial": "GetChest",
        "cash": 0.0, "rose": 0, "roseLast": 0,
        "mazeLevel": 0, "mazeSeed": random.randint(1, 2**31 - 1),
        "mage": "Rosa", "slots": ["0", "-1", "-1"],
        "safeboxIni": "", "guardsHired": [], "summonedIni": "", "income": 0,
        "magicians": {"Rosa": True, "Walter": False, "Perona": False},
        "tricks": {t: {"inv": START_INVENTORY.get(t, 0), "slot": -1} for t in TRICKS},
        "pveProgress": 0, "strength": 0, "agility": 0, "wisdom": 0,
        "dropped": [], "cashOnFloor": [],
        "fullscreen": "False", "resolution": "3", "mute": "False",
        "sfx": "1", "bgm": "1", "language": "-1", "sneakingKey": "Ctrl",
        "mouse": "True", "voice": "True", "restrictCam": "True", "note": "",
        "sparseness": "-1", "changeDir": "-1",
        "buildings": [new_building(i) for i in range(BUILDING_COUNT)],
        "clouds": [{"price": CLOUD_PRICES[i], "locked": True} for i in range(len(CLOUD_BUILDINGS))],
        "defReplays": [], "atkReplays": [], "steamFriends": [],
        "lastIncome": now(),
    }
    locked = {i for grp in CLOUD_BUILDINGS for i in grp}
    for bd in p["buildings"]:
        if int(bd["posID"]) in locked:
            bd["type"] = "locked"
    return p


def pack_info(p: dict, *, is_bot=False) -> str:
    """PlayerInfo.StealingInfo() format: 36 '&'-separated fields."""
    tricks = "".join("%s,True,%d,%d," % (t, p["tricks"][t]["inv"], p["tricks"][t]["slot"])
                     for t in TRICKS if t in p["tricks"])
    mages = "".join("%s,%s," % (m, b(p["magicians"].get(m, False))) for m in MAGES)
    f = [
        p["tutorial"],                                  # 0 TutorialLevel
        num_str(p["cash"]),                             # 1 cashAmount
        str(p["rose"]),                                 # 2 roseCount
        str(p["roseLast"]),                             # 3 roseLast (unassigned roses)
        str(p["mazeLevel"]),                            # 4 currentMazeLevel
        str(p["mazeSeed"]),                             # 5 currentMazeRandSeedCache
        p["mage"],                                      # 6 selectedMagician
        "," + ",".join(p["slots"]),                     # 7 trick slot status (-1 locked, 0 bought)
        p["safeboxIni"],                                # 8 safebox ini (ChestCount + pos=Lv)
        "".join("," + g for g in p["guardsHired"]),     # 9 hired guards
        p["summonedIni"],                               # 10 placed guards ini
        mages,                                          # 11 name,invited,...
        tricks,                                         # 12 name,unlocked,inventory,slot,...
        b(is_bot),                                      # 13 isBot
        p["name"],                                      # 14 name
        str(p["pveProgress"]),                          # 15 pveProgress
        "0",                                            # 16 (unused)
        str(p["strength"]), str(p["agility"]), str(p["wisdom"]),   # 17-19 rose allot
        "".join("_" + d for d in p["dropped"]),         # 20 items dropped by thieves
        "".join("_" + c for c in p["cashOnFloor"]),     # 21 cash lying in the maze
        p["fullscreen"], p["resolution"], p["mute"],    # 22-24
        p["sfx"], p["bgm"],                             # 25-26
        str(p["steamID"]),                              # 27
        p["language"], p["sneakingKey"], p["mouse"],    # 28-30
        p["voice"], p["restrictCam"], p["note"],        # 31-33
        p["sparseness"], p["changeDir"],                # 34-35
    ]
    return "&".join(f)


def bot_info(name: str, steam_id: str, maze_lv: int, seed: int) -> str:
    bot = new_player(steam_id or "0", name or "Bot")
    bot["tutorial"] = "Over"
    bot["mazeLevel"] = maze_lv
    bot["mazeSeed"] = seed
    bot["slots"] = ["0", "0", "0"]
    bot["tricks"] = {t: {"inv": 0, "slot": -1} for t in TRICKS}
    return pack_info(bot, is_bot=True)


def pack_building(bd: dict, t: float) -> list:
    return [bd["posID"], bd["type"], str(bd["unpickedRose"]), b(bd["everClicked"]),
            bd["targetName"], b(bd["isPvP"]), str(bd["seed"]), str(bd["pveIdx"]),
            num_str(max(0.0, bd["roseEnd"] - t)), num_str(bd["roseTotal"]),
            num_str(bd["roseCycle"]), num_str(max(0.0, bd["bornEnd"] - t)),
            str(bd["mazeLv"]), b(bd["randomLevel"]), str(bd["targetSteamID"]),
            bd["targetNote"]]


def pack_replay(r: dict) -> list:
    return [r["date"], num_str(r["safe"]), num_str(r["picked"]), str(int(r["fee"])),
            r["ini"], b(r["everClicked"]), r["thief"], r["guard"], str(r["rewardRose"]),
            b(r["roseAccepted"]), b(r["feeAccepted"]), r["letter"], b(r["revenged"])]


# ------------------------------------------------------------------ server --
def clean_name(name: str) -> str:
    """Strip characters that break the client's record format or its name check."""
    s = "".join(c for c in name if c not in '&|/\\*?<>:"' and c.isprintable()).strip()[:32]
    return s or "Thief"


class Server:
    def __init__(self, data_dir: str, require_code: bool = False):
        self.data_dir = data_dir
        self.accounts = Accounts(data_dir) if require_code else None
        self.keys = PlayerKeys(data_dir)
        os.makedirs(os.path.join(data_dir, "players"), exist_ok=True)
        self.players = {}      # steamID -> dict
        self.online = {}       # steamID -> Session
        self.lockouts = {}     # steamID -> time the duplicate-login lock ends
        for fn in os.listdir(os.path.join(data_dir, "players")):
            if fn.endswith(".json"):
                with open(os.path.join(data_dir, "players", fn), encoding="utf-8") as fh:
                    p = json.load(fh)
                for i, c in enumerate(p.get("clouds", [])):
                    if c["locked"] and i < len(CLOUD_PRICES):
                        c["price"] = CLOUD_PRICES[i]     # pick up price changes for locked clouds
                self.players[p["steamID"]] = p
        log.info("loaded %d player(s) from %s", len(self.players), data_dir)

    def save(self, p: dict):
        path = os.path.join(self.data_dir, "players", "%s.json" % p["steamID"])
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(p, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    # ---- city / targets ----
    def make_target(self, p: dict, bd: dict):
        t = now()
        bd.update(type="Target", everClicked=False, unpickedRose=0, roseEnd=0.0, bornEnd=0.0,
                  seed=random.randint(1, 2**31 - 1), targetNote="", targetSteamID="0",
                  isPvP=False, randomLevel=False)
        story_busy = any(o is not bd and o["type"] == "Target" and not o["isPvP"]
                         and not o["randomLevel"] and o["pveIdx"] == p["pveProgress"]
                         for o in p["buildings"])
        victims = [v for v in self.players.values()
                   if v["steamID"] != p["steamID"] and v["tutorial"] == "Over" and v["summonedIni"]]
        if not story_busy and p["pveProgress"] < PVE_LEVEL_COUNT:
            bd.update(targetName=random.choice(BOT_NAMES), pveIdx=p["pveProgress"],
                      mazeLv=min(10, 1 + p["pveProgress"] // 4))
        elif victims and random.random() < PVP_TARGET_CHANCE:
            v = random.choice(victims)
            bd.update(targetName=v["name"], isPvP=True, targetSteamID=v["steamID"],
                      seed=v["mazeSeed"], mazeLv=max(1, v["mazeLevel"]), targetNote=v["note"],
                      pveIdx=0)
        else:
            bd.update(targetName=random.choice(BOT_NAMES), randomLevel=True,
                      pveIdx=random.randrange(PVE_LEVEL_COUNT),
                      # videos: all three first targets are Lv.1
                      mazeLv=max(1, min(10, 1 + p["rose"] // 10 + random.randint(-1, 0))))
        log.info("[%s] new target at %s: %s pvp=%s random=%s pve=%s lv=%s", p["name"], bd["posID"],
                 bd["targetName"], bd["isPvP"], bd["randomLevel"], bd["pveIdx"], bd["mazeLv"])
        return ["new_target", bd["posID"], bd["targetName"], b(bd["isPvP"]), str(bd["seed"]),
                str(bd["pveIdx"]), b(bd["randomLevel"]), str(p["pveProgress"]), str(bd["mazeLv"]),
                str(bd["targetSteamID"]), bd["targetNote"]]

    def make_none(self, bd: dict, delay=NEW_TARGET_DELAY):
        bd.update(type="None", targetName="", unpickedRose=0, bornEnd=now() + delay,
                  isPvP=False, targetSteamID="0", targetNote="")

    def make_rose(self, bd: dict):
        t = now()
        bd.update(type="Rose", unpickedRose=1, roseStart=t, roseEnd=t + ROSE_TOTAL,
                  roseTotal=ROSE_TOTAL, roseCycle=ROSE_CYCLE, roseGrown=0, targetName="",
                  isPvP=False, targetSteamID="0")
        return ["new_rosebuilding", bd["posID"], "1", num_str(ROSE_TOTAL), num_str(ROSE_TOTAL),
                num_str(ROSE_CYCLE)]

    def tick_player(self, p: dict) -> list:
        """Advance timers; returns push messages (lists of fields)."""
        out = []
        if p["tutorial"] != "Over":
            return out
        t = now()
        for bd in p["buildings"]:
            if bd["type"] == "Rose":
                want = min(int((min(t, bd["roseEnd"]) - bd["roseStart"]) // bd["roseCycle"]),
                           int(bd["roseTotal"] // bd["roseCycle"]))
                while bd["roseGrown"] < want:
                    bd["roseGrown"] += 1
                    bd["unpickedRose"] += 1
                    out.append(["rose_grow", bd["posID"]])
            elif bd["type"] == "None" and t >= bd["bornEnd"]:
                out.append(self.make_target(p, bd))
        if p["income"] > 0:
            drops = int((t - p["lastIncome"]) // INCOME_INTERVAL)
            if drops > 0:
                p["lastIncome"] += drops * INCOME_INTERVAL
                amount = max(1, int(p["income"] * INCOME_INTERVAL / 3600))
                for _ in range(min(drops, MAX_OFFLINE_INCOME_DROPS)):
                    if len(p["cashOnFloor"]) >= MAX_CASH_ON_FLOOR:
                        break
                    piece = "%s,%s,%d" % (rand_unit(), rand_unit(), amount)
                    p["cashOnFloor"].append(piece)
                    out.append(["performing_income", piece])
        else:
            p["lastIncome"] = t
        return out

    async def ticker(self):
        while True:
            await asyncio.sleep(5)
            for sid, sess in list(self.online.items()):
                p = self.players.get(sid)
                if p is None:
                    continue
                msgs = self.tick_player(p)
                if msgs:
                    for m in msgs:
                        await sess.send(*m)
                    self.save(p)

    async def push(self, steam_id: str, *fields):
        sess = self.online.get(steam_id)
        if sess:
            await sess.send(*fields)

    async def handle(self, ws):
        sess = Session(self, ws)
        addr = ws.remote_address
        log.info("connect %s", addr)
        try:
            async for frame in ws:
                if isinstance(frame, bytes):
                    frame = frame.decode("utf-8", "replace")
                msg = decrypt(frame)
                if msg is None:
                    msg = frame  # tolerate unencrypted clients
                await sess.dispatch(msg)
        except websockets.ConnectionClosed:
            pass
        finally:
            if sess.player and self.online.get(sess.player["steamID"]) is sess:
                del self.online[sess.player["steamID"]]
                self.save(sess.player)
            log.info("disconnect %s (%s)", addr, sess.player and sess.player["name"])


class Session:
    def __init__(self, server: Server, ws):
        self.srv = server
        self.ws = ws
        self.player = None
        self.heist = None      # {"victim": steamID|None, "guard": info, "thief": info}

    async def kick(self, reason: str):
        """Close the connection; the game shows the reason and returns to the login screen."""
        await self.ws.close(code=4000, reason=reason.encode("utf-8")[:120].decode("utf-8", "ignore"))

    async def alive(self) -> bool:
        try:
            await asyncio.wait_for(await self.ws.ping(), ALIVE_TIMEOUT)
            return True
        except Exception:
            return False

    async def send(self, *fields):
        text = SEP.join(str(f) for f in fields)
        log.debug("-> %s", text[:300])
        try:
            await self.ws.send(encrypt(text))
        except websockets.ConnectionClosed:
            pass    # handle() cleans up; don't let one dropped player break the ticker or a robber

    async def dispatch(self, msg: str):
        parts = msg.split(SEP)
        cmd, args = parts[0], parts[1:]
        log.debug("<- %s", msg[:300])
        if cmd != "login" and self.player is None:
            log.warning("command before login: %s", cmd)
            return
        fn = getattr(self, "c_" + cmd, None)
        if fn is None:
            log.warning("unhandled command %r args=%r", cmd, args[:4])
            return
        try:
            await fn(args)
        except Exception:
            log.exception("error handling %r", msg[:200])
        if self.player:
            self.srv.save(self.player)

    # helpers
    @property
    def p(self):
        return self.player

    def building(self, pos):
        try:
            return self.p["buildings"][int(pos)]
        except (ValueError, IndexError, TypeError):
            return None

    def victim(self):
        if self.heist and self.heist.get("victim"):
            return self.srv.players.get(self.heist["victim"])
        return None

    async def flush_tick(self):
        for m in self.srv.tick_player(self.p):
            await self.send(*m)

    # ---------------------------------------------------------- session --
    async def c_login(self, a):
        # Revival client: login|name|steamid|version|code|key. Unpatched client: no code or key.
        if len(a) < 3 or not STEAM_ID.fullmatch(a[1]):
            return
        if self.player is not None and self.player["steamID"] != a[1]:
            return
        name, steam_id = clean_name(a[0]), a[1]
        if self.srv.accounts is not None:
            if len(a) < 4:
                log.info("rejected unpatched client %s (%s)", name, steam_id)
                await self.send("login", "version_error")
                return
            ok, why = self.srv.accounts.check(a[3], steam_id)
            if not ok:
                log.info("rejected %s (%s): %s", name, steam_id, why)
                await asyncio.sleep(1)       # slow down code guessing
                await self.send("revival_code", why)
                return
            if why == "redeemed":
                log.info("code redeemed by %s (%s)", name, steam_id)
        else:
            key = a[4] if len(a) > 4 else ""
            if len(key) < MIN_KEY_LEN:
                log.info("rejected client without a key: %s (%s)", name, steam_id)
                await self.send("login", "version_error")
                return
            if not self.srv.keys.check(steam_id, key):
                log.info("rejected %s (%s): wrong key", name, steam_id)
                await asyncio.sleep(1)
                await self.kick("This Steam account was first used on another PC. "
                                "Ask the server owner to reset it.")
                return
        locked = self.srv.lockouts.get(steam_id, 0) - now()
        if locked > 0:
            log.info("refused %s (%s): locked for %ds", name, steam_id, locked)
            await self.kick("This account is locked for %d more min because it was logged in "
                            "from two places at once." % math.ceil(locked / 60))
            return
        old = self.srv.online.get(steam_id)
        if old and old is not self:
            if await old.alive():
                # Same account playing in two places at once: boot both and lock it, so the
                # two clients' automatic re-logins don't just keep kicking each other.
                self.srv.lockouts[steam_id] = now() + DUPLICATE_LOCKOUT
                log.warning("duplicate login for %s (%s) from %s and %s; both kicked",
                            name, steam_id, old.ws.remote_address, self.ws.remote_address)
                msg = ("Kicked: this account logged in from two places at once. "
                       "Locked for %d min." % (DUPLICATE_LOCKOUT // 60))
                await asyncio.gather(old.kick(msg), self.kick(msg))
                return
            # The old connection is dead (crash, dropped network): this is a reconnect.
            # Drop it without a close handshake, which a dead peer would never answer.
            log.info("replacing dead connection for %s (%s)", name, steam_id)
            old.ws.transport.abort()
        p = self.srv.players.get(steam_id)
        if p is None:
            p = new_player(steam_id, name)
            self.srv.players[steam_id] = p
            log.info("new player %s (%s)", name, steam_id)
        p["name"] = name
        self.player = p
        self.srv.online[steam_id] = self
        log.info("login %s (%s) client ver %s", name, steam_id, a[2] if len(a) > 2 else "?")
        await self.send("login", "ok")

    async def c_self_stealing_info(self, a=None):
        self.heist = None
        self.srv.tick_player(self.p)  # catch up offline timers silently
        await self.send("self_stealing_info", pack_info(self.p))

    async def c_Friends(self, a=None):
        self.p["steamFriends"] = list(a or [])

    async def c_download_buildings(self, a=None):
        t = now()
        for bd in self.p["buildings"]:
            await self.send("building", *pack_building(bd, t))
        await self.send("buildings_ready")

    async def c_download_replays(self, a=None):
        for r in self.p["defReplays"]:
            await self.send("replay", *pack_replay(r))
        for r in self.p["atkReplays"]:
            await self.send("atk_replay", *pack_replay(r))
        await self.send("replays_ready")

    async def c_download_clouds(self, a=None):
        for i, c in enumerate(self.p["clouds"]):
            await self.send("one_cloud", str(i), num_str(c["price"]), b(c["locked"]))
        await self.send("clouds_ready")

    async def c_download_friends(self, a=None):
        ids = set(self.p.get("steamFriends", []))
        for v in self.srv.players.values():
            if v["steamID"] == self.p["steamID"]:
                continue
            if ALL_PLAYERS_ARE_FRIENDS or v["steamID"] in ids:
                await self.send("download_one_friend", v["name"], v["steamID"], v["tutorial"],
                                str(v["rose"]), str(v["mazeSeed"]), v["note"])

    async def c_download_ranks(self, a=None):
        ranked = sorted((v for v in self.srv.players.values() if v["tutorial"] == "Over"),
                        key=lambda v: v["rose"])[-50:]
        for v in ranked:
            await self.send("download_one_rank", v["name"], str(v["rose"]), v["mage"], v["steamID"])
        await self.send("download_ranks_over")

    async def c_download_other_replays(self, a):
        v = self.srv.players.get(a[0])
        for r in (v["atkReplays"] if v else []):
            await self.send("download_one_other_replay", *pack_replay(r))
        await self.send("download_other_replays_over")

    async def c_download_target(self, a):
        steam_id, name, is_bot, pos = (a + ["", "", "False", "-1"])[:4]
        bd = self.building(pos)
        v = self.srv.players.get(steam_id) if not to_bool(is_bot) else None
        if v is not None and v["steamID"] != self.p["steamID"]:
            info = pack_info(v)
            self.heist = {"victim": v["steamID"], "guard": info, "thief": pack_info(self.p), "pos": pos}
        else:
            lv = 1
            seed = random.randint(1, 2**31 - 1)
            if bd is not None:
                seed = bd["seed"]
                lv = bd["mazeLv"] if bd["randomLevel"] else 1
            info = bot_info(name, steam_id, lv, seed)
            self.heist = {"victim": None, "guard": info, "thief": pack_info(self.p), "pos": pos}
        log.info("[%s] heist on %s (%s)", self.p["name"], name, "player" if self.heist["victim"] else "bot")
        await self.send("download_target", info)

    # ------------------------------------------------------- heist flow --
    async def c_record_thief(self, a=None):
        if self.heist:
            self.heist["thief"] = pack_info(self.p)

    async def c_stealing_over(self, a):
        a = a + [""] * 10
        date, safe, picked, fee, ini, clicked, letter, perfect, guard_cash, pos = a[:10]
        safe, picked, fee = to_num(safe), to_num(picked), to_num(fee)
        perfect = to_bool(perfect)
        heist = self.heist or {"victim": None, "guard": "", "thief": pack_info(self.p), "pos": pos}
        victim = self.victim()
        rec = {"date": date, "safe": safe, "picked": picked, "fee": fee, "ini": ini,
               "everClicked": False, "thief": heist["thief"], "guard": heist["guard"],
               "rewardRose": 0, "roseAccepted": False, "feeAccepted": False,
               "letter": letter, "revenged": False}
        self.p["atkReplays"] = (self.p["atkReplays"] + [dict(rec, everClicked=True)])[-MAX_REPLAYS:]
        if victim is not None:
            victim["cash"] = max(0.0, victim["cash"] - safe)
            drec = dict(rec, rewardRose=DEFENSE_REWARD_ROSES if safe < 1 else 0)
            victim["defReplays"] = (victim["defReplays"] + [drec])[-MAX_REPLAYS:]
            self.srv.save(victim)
            await self.srv.push(victim["steamID"], "been_stolen", *pack_replay(drec))
            log.info("[%s] robbed %s: safe=%d picked=%d perfect=%s", self.p["name"], victim["name"],
                     safe, picked, perfect)
        bd = self.building(pos)
        if bd is not None and bd["type"] == "Target":
            if not bd["isPvP"] and perfect:
                if not bd["randomLevel"] and bd["pveIdx"] == self.p["pveProgress"]:
                    self.p["pveProgress"] += 1
                await self.send(*self.srv.make_rose(bd))
            else:
                self.srv.make_none(bd)
        self.heist = None

    async def c_calc_stealing_data_over(self, a=None):
        pass

    async def c_giveUp_PvP_Target(self, a):
        bd = self.building(a[0])
        if bd is not None:
            self.srv.make_none(bd)

    # ------------------------------------------------------------ city --
    async def c_click_target(self, a):
        bd = self.building(a[0])
        if bd is not None:
            bd["everClicked"] = True

    async def c_pick_rose(self, a):
        delta = int(to_num(a[0]))
        self.p["rose"] += delta
        self.p["roseLast"] += delta
        bd = self.building(a[1]) if len(a) > 1 else None
        if bd is not None:
            bd["unpickedRose"] = 0

    async def c_change_rose(self, a):
        delta = int(to_num(a[0]))
        self.p["rose"] = max(0, self.p["rose"] + delta)

    async def c_UploadRoseAllot(self, a):
        self.p["roseLast"], self.p["strength"], self.p["agility"], self.p["wisdom"] = \
            [int(to_num(x)) for x in (a + ["0"] * 4)[:4]]

    async def c_turn_to_none(self, a):
        bd = self.building(a[0])
        if bd is not None and bd["type"] == "Rose":
            self.srv.make_none(bd)
            await self.send("roseBuildingEnd", bd["posID"], num_str(NEW_TARGET_DELAY))

    async def c_poor_turn_to_rose(self, a):
        bd = self.building(a[0])
        if bd is not None:
            await self.send(*self.srv.make_rose(bd))

    async def c_cloud_unlock(self, a):
        i = int(to_num(a[0]))
        if 0 <= i < len(self.p["clouds"]):
            self.p["clouds"][i]["locked"] = False

    async def c_building_unlock(self, a):
        bd = self.building(a[0])
        if bd is not None and bd["type"] == "locked":
            await self.send(*self.srv.make_target(self.p, bd))

    # --------------------------------------------------------- economy --
    async def c_cash(self, a):
        self.p["cash"] = max(0.0, to_num(a[0], self.p["cash"]))

    async def c_add_trickitem(self, a):
        t = self.p["tricks"].get(a[0])
        if t:
            t["inv"] += 1

    async def c_consume_trickitem(self, a):
        t = self.p["tricks"].get(a[0])
        if t:
            t["inv"] = max(0, t["inv"] - 1)

    async def c_drop_trickitem(self, a):
        item = a[0]
        name = item.split(",")[-1]
        t = self.p["tricks"].get(name)
        if t:
            t["inv"] = max(0, t["inv"] - 1)
        v = self.victim()
        if v is not None and len(v["dropped"]) < MAX_DROPPED_ITEMS:
            v["dropped"].append(item)
            self.srv.save(v)
            await self.srv.push(v["steamID"], "items_on_floor_been_stolen",
                                "".join("_" + d for d in v["dropped"]))

    async def c_using_trick(self, a):
        t = self.p["tricks"].get(a[0])
        if t:
            t["slot"] = int(to_num(a[1], -1))

    async def c_unuse_trick(self, a):
        t = self.p["tricks"].get(a[0])
        if t:
            t["slot"] = -1

    async def c_slot_bought(self, a):
        i = int(to_num(a[0]))
        if 0 <= i < len(self.p["slots"]):
            self.p["slots"][i] = "0"

    async def _remove_floor(self, key, item, push_cmd):
        v = self.victim()
        if v is not None and item in v[key]:
            v[key].remove(item)
            self.srv.save(v)
            await self.srv.push(v["steamID"], push_cmd, "".join("_" + x for x in v[key]))
        elif item in self.p[key]:
            self.p[key].remove(item)

    async def c_RemoveCashOnFloor(self, a):
        await self._remove_floor("cashOnFloor", a[0], "cash_on_floor_been_stolen")

    async def c_RemoveDroppedItem(self, a):
        await self._remove_floor("dropped", a[0], "items_on_floor_been_stolen")

    # ------------------------------------------------------------ maze --
    async def c_advance_tutorial(self, a):
        if a[0] in TUTORIAL:
            self.p["tutorial"] = a[0]
            log.info("[%s] tutorial -> %s", self.p["name"], a[0])
            if a[0] == "Over":
                t = now()
                for i in (0, 1, 2):
                    self.srv.make_target(self.p, self.p["buildings"][i])
                self.p["lastIncome"] = t

    async def c_upgrade_maze(self, a):
        self.p["mazeLevel"] = int(to_num(a[0], self.p["mazeLevel"]))
        if len(a) > 1:
            self.p["mazeSeed"] = int(to_num(a[1], self.p["mazeSeed"]))

    async def c_UploadSafebox(self, a):
        self.p["safeboxIni"] = a[0]

    async def c_hire_guard(self, a):
        if a[0] not in self.p["guardsHired"]:
            self.p["guardsHired"].append(a[0])

    async def c_upload_summoned_guards(self, a):
        self.p["summonedIni"] = a[0]
        if len(a) > 1:
            self.p["income"] = int(to_num(a[1]))

    async def c_MazeSparseness(self, a):
        self.p["sparseness"] = a[0]

    async def c_MazeChangeDir(self, a):
        self.p["changeDir"] = a[0]

    async def c_WriteNoteDone(self, a):
        self.p["note"] = SEP.join(a)

    # -------------------------------------------------------- magicians --
    async def c_select_magician(self, a):
        if a[0] in MAGES:
            self.p["mage"] = a[0]

    async def c_invite_mage(self, a):
        if a[0] in MAGES:
            self.p["magicians"][a[0]] = True

    # ---------------------------------------------------------- replays --
    def _replay(self, date):
        for r in self.p["defReplays"] + self.p["atkReplays"]:
            if r["date"] == date:
                yield r

    async def c_click_replay(self, a):
        for r in self._replay(a[0]):
            r["everClicked"] = True

    async def c_rose_reward_accepted(self, a):
        for r in self._replay(a[0]):
            r["roseAccepted"] = True

    async def c_rehearsalFeeAccepted(self, a):
        for r in self._replay(a[0]):
            r["feeAccepted"] = True

    async def c_revenged(self, a):
        for r in self._replay(a[0]):
            r["revenged"] = True

    # --------------------------------------------------------- settings --
    async def _set(self, key, a):
        self.p[key] = a[0] if a else ""

    async def c_full_screen(self, a): await self._set("fullscreen", a)
    async def c_ResolutionIdx(self, a): await self._set("resolution", a)
    async def c_SneakingControl(self, a): await self._set("sneakingKey", a)
    async def c_mute(self, a): await self._set("mute", a)
    async def c_RestrictCameraWhenUsingKeyToMove(self, a): await self._set("restrictCam", a)
    async def c_magician_voice(self, a): await self._set("voice", a)
    async def c_sound_effect_volume(self, a): await self._set("sfx", a)
    async def c_bgm_volume(self, a): await self._set("bgm", a)
    async def c_language(self, a): await self._set("language", a)
    async def c_mouse_operate(self, a): await self._set("mouse", a)

    # ------------------------------------------------- dev/admin no-ops --
    async def c_report_online_players(self, a=None):
        log.info("online: %s", ", ".join(self.srv.players[s]["name"] for s in self.srv.online))

    async def c_save_all_files(self, a=None):
        for p in self.srv.players.values():
            self.srv.save(p)

    async def c_ReadPlayerFile(self, a=None):
        pass


async def main():
    ap = argparse.ArgumentParser(description="Catch Me replacement server")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=42788)
    ap.add_argument("--data", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
    ap.add_argument("-v", "--verbose", action="store_true", help="log every decrypted message")
    ap.add_argument("--codes", action="store_true",
                    help="invite-only: every player needs an access code from accounts.py")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    srv = Server(args.data, require_code=args.codes)
    log.info("access codes %s", "required (manage with accounts.py)" if args.codes else "off: anyone can join")
    async with websockets.serve(srv.handle, args.host, args.port, max_size=4 * 1024 * 1024):
        log.info("Catch Me server listening on ws://%s:%d", args.host, args.port)
        await srv.ticker()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
