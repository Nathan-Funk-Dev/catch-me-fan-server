"""
Protocol test: plays the game's message sequence against a running server and
parses replies with the same rules as the decompiled client (PlayerInfo.cs).

    python test_client.py [ws://127.0.0.1:42788] [server data dir]

Give the data dir only for a server started with --codes; it then tests the codes too.
Otherwise it tests player keys. Use a throwaway --data dir: it creates test players.
"""
import asyncio
import sys

import websockets

from accounts import Accounts
from catchme_server import encrypt, decrypt

URL = sys.argv[1] if len(sys.argv) > 1 else "ws://127.0.0.1:42788"
DATA = sys.argv[2] if len(sys.argv) > 2 else None   # server's --data dir; codes are made there
TUT = ["GetChest", "Sneaking_intro", "Hypnosis_intro", "FlashGrenade", "InitMyMaze", "Over"]


def check_info(info: str):
    """Mirror of PlayerInfo.StealingInfo parsing; raises on anything the C# would choke on."""
    a = info.split("&")
    assert len(a) >= 36, "info has %d fields" % len(a)
    assert a[0] in TUT
    float(a[1]); int(a[2]); int(a[3]); int(a[4]); int(a[5])
    assert a[6] in ("Rosa", "Walter", "Perona")
    slots = a[7].split(",")
    assert len(slots) >= 4
    if a[0] == "Over" and a[8]:
        lines = [l for l in a[8].split("\n") if "=" in l]
        assert lines[0].startswith("ChestCount=")
    m = a[11].split(",")
    i = 0
    while i < len(m) - 1:
        assert m[i] in ("Rosa", "Walter", "Perona"); assert m[i + 1] in ("True", "False"); i += 2
    t = a[12].split(",")
    i = 0
    while i < len(t) - 1:
        assert t[i + 1] in ("True", "False"); int(t[i + 2]); int(t[i + 3]); i += 4
    assert a[13] in ("True", "False")
    int(a[15]); int(a[16]); int(a[17]); int(a[18]); int(a[19])
    for c in a[21].split("_")[1:]:
        x, y, n = c.split(","); float(x); float(y); int(n)
    assert a[22] in ("True", "False"); int(a[23]); assert a[24] in ("True", "False")
    float(a[25]); float(a[26]); int(a[27])
    return a


def check_building(r):
    assert len(r) >= 16
    int(r[0]); assert r[1] in ("None", "Target", "Rose", "locked")
    int(r[2]); r[3] in ("True", "False"); int(r[6]); int(r[7])
    float(r[8]); float(r[9]); float(r[10]); float(r[11]); int(r[12]); int(r[14])
    if r[1] == "Target":
        assert r[4], "target without name"
        if r[5] == "False" and r[13] == "False":
            assert 0 <= int(r[7]) < 38
        assert 1 <= int(r[12]) <= 10


class Client:
    def __init__(self, name, steam_id, code=""):
        self.name, self.sid, self.code = name, steam_id, code
        self.inbox = []

    async def __aenter__(self):
        self.ws = await websockets.connect(URL)
        return self

    async def __aexit__(self, *e):
        await self.ws.close()

    async def send(self, *f):
        await self.ws.send(encrypt("|".join(f)))

    async def until(self, cmd, timeout=3):
        """Collect messages until `cmd` arrives; returns all collected [fields]."""
        got = []
        while True:
            m = decrypt(await asyncio.wait_for(self.ws.recv(), timeout))
            f = m.split("|")
            got.append(f)
            if f[0] == cmd:
                return got

    async def login(self):
        await self.send("login", self.name, self.sid, "0.2.0", self.code, "testkey-" + self.sid)
        r = await self.until("login")
        assert r[-1] == ["login", "ok"], r

    async def login_rejected(self, *fields, expect="revival_code"):
        await self.send("login", *fields)
        r = await self.until(expect)
        return r[-1]

    async def sync(self):
        await self.send("self_stealing_info", self.name)
        info = check_info((await self.until("self_stealing_info"))[-1][1])
        await self.send("Friends", "76561199000000099")
        for c in ("download_buildings", "download_replays", "download_clouds",
                  "download_friends", "download_ranks"):
            await self.send(c)
        msgs = await self.until("download_ranks_over")
        bs = [m[1:] for m in msgs if m[0] == "building"]
        assert len(bs) == 25, len(bs)
        for bd in bs:
            check_building(bd)
        clouds = [m for m in msgs if m[0] == "one_cloud"]
        assert [int(c[1]) for c in clouds] == list(range(9))
        return info, bs, msgs


async def check_codes(acc):
    code = acc.new("test")
    async with Client("X", "76561199000000009") as X:
        print("no code      ->", await X.login_rejected("X", X.sid, "0.2.0", ""))
        print("bad code     ->", await X.login_rejected("X", X.sid, "0.2.0", "NOTACODE22"))
        print("old client   ->", await X.login_rejected("X", X.sid, "0.2.0", expect="login"))
        X.code = code.lower()  # codes are case-insensitive
        await X.login()
        print("good code    -> login ok")
    async with Client("Y", "76561199000000010") as Y:
        r = await Y.login_rejected("Y", Y.sid, "0.2.0", code)
        assert "another" in r[1], r
        print("shared code  ->", r)
    return acc.new("alice"), acc.new("bob")


async def check_keys():
    sid = "76561199000000011"
    async with Client("K", sid) as K:
        print("no key       ->", await K.login_rejected("K", sid, "0.2.0", "", expect="login"))
        await K.login()
    async with Client("Thief", sid) as T:
        await T.send("login", "Thief", sid, "0.2.0", "", "some-other-key-123")
        try:
            await T.until("login")
            raise AssertionError("wrong key was accepted")
        except websockets.ConnectionClosed as e:
            print("wrong key    ->", e.rcvd.code, e.rcvd.reason)
    async with Client("K", sid) as K:
        await K.login()
        await K.send("cash", "inf")             # must not poison the record
        await K.sync()
        print("right key    -> login ok")
    async with Client("Path", "../../evil") as P:
        await P.send("login", "Path", "../../evil", "0.2.0", "", "x" * 32)
        try:
            await P.until("login", 1)
            raise AssertionError("bad steam id was accepted")
        except asyncio.TimeoutError:
            print("bad steam id -> ignored")


async def main():
    ca = cb = ""
    if not DATA:
        await check_keys()
    if DATA:
        ca, cb = await check_codes(Accounts(DATA))
    async with Client("Alice", "76561199000000001", ca) as A:
        await A.login()
        info, bs, _ = await A.sync()
        print("Alice new player: tutorial=%s cash=%s fields=%d" % (info[0], info[1], len(info)))
        assert info[0] == "GetChest"
        for lv in TUT[1:]:
            await A.send("advance_tutorial", lv)
        await A.send("UploadSafebox", "ChestCount=2\n(100.0000, 200.0000, 0.0000)=0\n(300.0000, 200.0000, 0.0000)=0\n")
        await A.send("upload_summoned_guards", "GuardCount=1\n(10.0000, 20.0000, 0.1000)=Police_1\n", "150")
        await A.send("upgrade_maze", "1", "12345")
        await A.send("cash", "5000")
        await A.send("hire_guard", "Police")
        await A.send("WriteNoteDone", "catch me if you can")
        info, bs, _ = await A.sync()
        targets = [b for b in bs if b[1] == "Target"]
        print("Alice after tutorial: tutorial=%s cash=%s targets=%s" % (
            info[0], info[1], [(t[0], t[4], "pve_" + t[7], "random" if t[13] == "True" else "story") for t in targets]))
        assert info[0] == "Over" and len(targets) == 3
        story = [t for t in targets if t[13] == "False" and t[5] == "False"]
        assert len(story) == 1 and story[0][7] == "0"

        # PvE heist on the story target, perfect -> pve progress 1 and a rose building
        t = story[0]
        await A.send("click_target", t[0])
        await A.send("download_target", "0", t[4], "True", t[0])
        bot = check_info((await A.until("download_target"))[-1][1])
        assert bot[13] == "True" and bot[4] == "1"
        await A.send("record_thief")
        await A.send("stealing_over", "11/22/2026 8:00:00 PM", "900", "50", "0", "frame=1\n",
                     "False", "", "True", "0", t[0])
        r = await A.until("new_rosebuilding")
        print("Alice PvE perfect steal ->", r[-1][:3])
        await A.send("pick_rose", "1", t[0])
        info, bs, _ = await A.sync()
        assert info[15] == "1" and info[2] == "1", (info[15], info[2])
        print("Alice pveProgress=%s roses=%s" % (info[15], info[2]))
        await A.send("cloud_unlock", "0")
        await A.send("building_unlock", "3")
        r = await A.until("new_target")
        check_building([r[-1][1], "Target", "0", "False", r[-1][2], r[-1][3], r[-1][4], r[-1][5],
                        "0", "0", "0", "0", r[-1][8], r[-1][6], r[-1][9], ""])
        print("Alice unlocked cloud 0, building 3 ->", r[-1][2])

        # Bob robs Alice (friend visit / PvP); Alice is online and gets been_stolen
        async with Client("Bob", "76561199000000002", cb) as B:
            await B.login()
            await B.sync()
            for lv in TUT[1:]:
                await B.send("advance_tutorial", lv)
            _, _, msgs = await B.sync()
            friends = [m for m in msgs if m[0] == "download_one_friend"]
            assert any(f[1] == "Alice" for f in friends), friends
            await B.send("download_target", "76561199000000001", "Alice", "False", "")
            vic = check_info((await B.until("download_target"))[-1][1])
            assert vic[14] == "Alice" and vic[13] == "False" and vic[33] == "catch me if you can"
            await B.send("record_thief")
            await B.send("drop_trickitem", "0.5,0.5,dove")
            await B.send("stealing_over", "11/22/2026 8:05:00 PM", "1200", "0", "100", "frame=1\n",
                         "False", "nice maze", "True", "5000", "")
            got = await A.until("been_stolen")
            bs_ = [g for g in got if g[0] == "been_stolen"][-1]
            print("Alice got been_stolen: thief=%s safe=%s letter=%r" % (
                bs_[7].split("&")[14], bs_[2], bs_[12]))
            items = [g for g in got if g[0] == "items_on_floor_been_stolen"]
            assert items and "dove" in items[-1][1]
        info, _, msgs = await A.sync()
        assert int(info[1]) == 3800, info[1]
        assert any(m[0] == "replay" for m in msgs)
        ranks = [m for m in msgs if m[0] == "download_one_rank"]
        print("Alice cash after robbery=%s, def replays=%d, ranks=%s" % (
            info[1], sum(m[0] == "replay" for m in msgs), [(r[1], r[2]) for r in ranks]))
    print("ALL CHECKS PASSED")


asyncio.run(main())
