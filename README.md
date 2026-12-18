# Catch Me fan server

Catch Me (ZuoBuLaiGame, 2016) needs an online server, and the official ones have been offline since around 2019. This is a free replacement server, plus a small patcher that connects your copy of the game to it. Heists, maze building, robbing other players, replays and the story levels work again.

**You need your own copy of Catch Me on Steam.** No game files are included here.

This is an unofficial fan project. It isn't connected to or endorsed by the game's developer or publisher. All rights to Catch Me belong to them.

## Join a server

Get `CatchMe-fan-server.zip` from the [Releases page](https://github.com/Nathan-Funk-Dev/catch-me-fan-server/releases/latest) and unzip it.

1. Open `player/server.txt` and put in the server's address, e.g. `play.example.com:42788`.
2. Run `player/CatchMeRevivalPatcher.exe`. If it can't find the game, drag your `Catch Me` game folder onto it.
3. Start Catch Me from Steam.

Windows may warn that the patcher isn't signed. Its full source is in `client-mod/`.

To undo the patch, run `CatchMeRevivalPatcher.exe --restore`, or use Steam's "Verify integrity of game files".

Your login is tied to this PC. If you move to another one, ask the server owner to reset you. Don't post `CatchMe_Data/output_log.txt` publicly, because it contains your login key.

## Run a server

You need Python 3.10 or newer.

```powershell
cd server
pip install -r requirements.txt
python catchme_server.py
```

To play alone on the same PC, leave `server.txt` as it is (`127.0.0.1:42788`). To host for others, open TCP port 42788 and share your public address. `server/README.md` has the details.

## What's different from the original

The original server was never released, so some balance values are rebuilt. Cloud prices and rose timing come from 2016 gameplay videos. The delay before new targets and the rewards for defending are guesses. The intro movie is missing from the Steam version, so it's skipped.

## Third-party

The patcher includes Mono.Cecil (MIT licence, see `THIRD-PARTY.txt`).
