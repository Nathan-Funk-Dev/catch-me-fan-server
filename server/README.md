# Catch Me server

Replacement for the dead official servers (`catchme-server-{global,china}.com:42788`), rebuilt by studying the game client.

## Run

```powershell
python catchme_server.py            # listens on 0.0.0.0:42788, saves to .\data\players\<steamid>.json
python catchme_server.py -v         # also logs every decrypted message
python catchme_server.py --codes    # invite-only: players need an access code
```

Needs `websockets` and `pycryptodome` (`pip install -r requirements.txt`).

## Who can log in

Anyone with the patched game can join. The patched game makes a random key on first run, and the server ties it to the Steam ID on first login, so nobody can log in as a player who has already joined. There is no check that a first-time Steam ID really belongs to that player.

A player on a new PC has a new key and is turned away until you reset it:

```powershell
python accounts.py reset STEAMID
```

Keys are stored as hashes in `data/keys.json`. The connection is not properly encrypted (the game's own scheme uses a fixed key), and the game writes the login line, key included, to `CatchMe_Data/output_log.txt`. Tell players not to post that file publicly.

### Invite-only (`--codes`)

With `--codes`, every player needs an access code, which is tied to the first Steam account that uses it.

```powershell
python accounts.py new --note "a friend"   # prints a new code
python accounts.py list
python accounts.py revoke CODE
python accounts.py unbind CODE             # player changed Steam account
```

Codes are in `data/accounts.json`. The server re-reads both files on every login, so it doesn't need a restart.

### Duplicate logins

An account can be online in only one place. If a second client logs in while the first is still connected, the server boots both and locks the account for 5 minutes (`DUPLICATE_LOCKOUT`). The game shows the reason and goes back to the login screen. If the first connection is dead (a crash or dropped network), the new login simply replaces it. Locks are kept in memory, so restarting the server clears them.

## Point the game at it (players)

`../client-mod/dist/` is what players get: `CatchMeRevivalPatcher.exe` plus `server.txt` with your address (`host:port`, no length limit). Running the exe:

- finds the game in the usual Steam folders (or pass the folder as the first argument)
- keeps `Assembly-CSharp.dll.orig` as a backup
- points both server addresses at `server.txt`
- replaces the Steam Web API login with a local one (the persona name comes from the Steam client, so the developer's API key is never used)
- sends the player key, and shows a code prompt if the server uses access codes
- skips the intro movie, which is missing from the Steam build and otherwise stops the first tutorial level from loading

`CatchMeRevivalPatcher.exe --restore` undoes it, and so does Steam's "Verify integrity". Source is in `../client-mod` (`CatchMeRevival` is the in-game login code, `Patcher` is the exe). Rebuild with `dotnet build -c Release` in each, CatchMeRevival first.

To host for others, open TCP 42788 (or run it on a VPS) and put the public address in `server.txt`.

## Protocol

- WebSocket text frames. Each frame is `base64(DES-CBC-PKCS7(utf8(msg)))` with key = IV = `ZuoBuLai`.
- `msg` = `command|arg|arg...`. A player record is 36 `&`-separated fields (`pack_info`, mirrors `PlayerInfo.StealingInfo`).
- Login: client sends `login|name|steamid|0.2.0|code|key` (the last two are added by the revival patch). Server replies `login|ok`, `revival_code|<message>` (asks for a code), or `login|version_error` (unpatched client). Then the client sends `self_stealing_info`, `Friends|ids...`, and the `download_buildings/replays/clouds/friends/ranks` requests. The client waits for `download_ranks_over`.
- PvE levels are client resources `pve_0..pve_37`. Random levels use `MyMaze_N` with random guards. The server only hands out targets.

## Game rules the server decides

Some values come from 2016 gameplay videos (Casual Gamer Thrai's "First Map Area Full Playthrough", Sir Spence's "CATCH ME GAMEPLAY"). The rest are my own choices.

Tunables are at the top of `catchme_server.py`:

- 25 city buildings. 0–2 are open; 3–24 are under 9 clouds. Cloud prices 3000, 5000, 8000, 12000, 16000, 20000, 25000, 30000, 40000 for clouds 0–8 are all **from the videos** (clouds 4 and 6 from Remsirp Prismer's part 2, LPh8pJGjqu4 at ~608s, where the map is scrolled left).
- Target names come from the original pool (keys in the client's text table, e.g. `gun_point`, `staring`), **from the videos**. New players' first targets are all Lv.1.
- At most one story target at a time (`pve_<progress>`). Other targets are random-level bots, or real players on this server (50%).
- Perfect PvE heist: the building becomes a rose building that lasts 10 min and grows 3 roses (at 0, 4 and 8 min), **from the videos**. Story progress advances on the story level.
- Anything else, or a used-up rose building, goes empty, then a new target appears after 2 min.
- Guard income drops cash in your maze every 10 min (up to 36 drops while offline).
- PvP: the victim loses the safebox cash taken and gets a replay ("revenge" works). If the guards win, the victim gets +2 roses.
- Every player on the server shows up as a friend (`ALL_PLAYERS_ARE_FRIENDS`).

## Known limits

The game client decides its own cash and heist results and the server believes it, as the protocol was designed. A modified client can cheat.

## Tests

Use a throwaway `--data` folder; the tests create players. `test_client.py <url>` runs a scripted two-player session against a live server. For a server started with `--codes`, use `test_client.py <url> <data dir>`. `test_duplicate.py <url> <data dir>` (also `--codes`) tests the duplicate-login kick, the lockout and reconnects.
