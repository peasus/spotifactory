# Sonos Integration Status

## Playing directly on the Sonos (December 2026, untested on a real Sonos yet)

`src/spotifactory/sonos_direct.py`. **Choose Speaker** lists every Sonos room on
the network. When one is chosen, a tag's album or playlist is queued **on the Sonos
itself** over the local network, in the form the Sonos app uses for Spotify (SoCo's
ShareLink plugin: `AddURIToQueue` with `x-rincon-cpcontainer:…spotify%3aalbum%3a…`
and a `SA_RINCON3079_X_#Svc3079-0-Token` / `2311` descriptor). The Sonos then
streams Spotify with the account linked in the Sonos app. The box only sends
commands, so no audio goes over its Wi-Fi: no AirPlay dropouts, one volume.

- One method for every Sonos: UPnP is on S1 and S2 speakers alike. The local
  WebSocket API (`wss://<ip>:1443`, its undocumented `loadContent`) is S2-only, so it
  isn't used.
- Evidence so far, none of it ours: single Spotify tracks sent with the household's
  account details played on Era 100, Play:5, Play:1, Playbar and Roam (SoCo PR #1010,
  Aug 2026). That isn't quite what we send: ShareLink queues a whole album or playlist
  with a generic account descriptor. Home Assistant users play Spotify playlists that
  way, and a Sonos-side fault broke it for them for a few days in December 2024.
- **Era 100 is the open question.** In July 2026 ours accepted Spotify in its queue,
  then stopped after about 24 seconds (see below). Service type 3079 is service id 12
  (12 x 256 + 7), so the newer reports use the same service and don't explain that
  failure. Other recent models (Era 300, Arc Ultra, Move 2) have no reports either way.
- Works in every Spotify mode, with no Spotify login: nothing goes through the
  Web API or the developer app.
- Buttons go to the Sonos too: play/pause, next/previous, seek, shuffle/repeat
  (Sonos play modes) and volume (the group's). The home screen reads what's
  playing from the Sonos; the album link and a 640 px cover come from the track's
  public open.spotify.com page, so Print Album and Write Tag work.
- Placing the same tag again resumes, unless other music was put on the Sonos since:
  then the tag starts from the top. Another tag replaces the Sonos queue.
- Choose Speaker leaves out a room's other entries (its AirPlay one, and the one
  Spotify lists while it plays Spotify), so each room appears once.
- Not in Music Assistant mode: Music Assistant plays to Sonos itself.

What the household needs, and what the box says otherwise:

| Needed | Box shows |
|---|---|
| Spotify added in the Sonos app (Settings > Services & Voice) | `add Spotify in Sonos` (UPnP error 800/402) |
| UPnP left on, the default (Sonos app > Account > Privacy & Security > Connection Security) | `turn on UPnP` (HTTP 403) |
| The room awake on the network (a Move or Roam on Wi-Fi, not asleep or on Bluetooth) | `not found` |

To test on a real Sonos: choose the room, place an album tag, then a playlist tag,
and watch `journalctl -u spotifactory -f` for `[sonos] queued …`, then what
the Sonos does in the first minute (it should reach and stay `PLAYING`), or the error.
With more than one Spotify account in the Sonos app, the first one is used.

## Which route, and why (research, December 2026; not yet tested on our own Sonos)

| Route | Verdict |
|---|---|
| **Queue on the Sonos over UPnP** (what we built) | Use this. Home Assistant documents it (it needs Spotify added in the Sonos app and UPnP on), and x2rock measured Spotify queueing working in October 2026 in a household with Beam, One SL and older players. S1 and S2. |
| **Local `playback:1 loadContent`** (port 1443) | Backup, S2 only, undocumented. Reported working for Spotify on S2 when `accountId` (`sn_N`) is sent (spotatui #391, sonos-swift-sdk #1); one project that left it out got `Failed to enqueue track`. Picks the account and doesn't use UPnP. x2rock saw it restart a speaker on Mixcloud, and x2rocktv saw `play` sent straight after it hang one. |
| **Sonos's official cloud API** | Can't start a Spotify album by id: only Sonos favorites, Sonos playlists, a partner's own queue, or live radio. Also needs a Sonos login. |
| **Spotify Web API** | Refuses Sonos (403, restricted device). |
| **Spotify Connect's internal commands** | Work on S2, and show in the Spotify app, but use private Spotify endpoints. Not for gifts. |
| **AirPlay or an HTTP stream from the box** | Only for a Sonos without Spotify added: all the audio crosses the box's Wi-Fi. |

Good to know:

- UPnP queueing uses the first Spotify account linked in Sonos. If that person is also
  listening elsewhere, the two streams compete: one tester's Sonos stopped after ~30 s.
- Music queued this way isn't a Connect session, so it doesn't show in the Spotify app.
- Error 800 means the player has no account for the service (x2rock). That, or the shared
  account, may explain our July 2026 failures; neither is confirmed.
- The July conclusion below that S2 firmware 82.2 disabled this route for good is out of
  date: users reported it working again by 13 December 2024, most after a reboot or update.

## Playing through the Connect route (experimental, superseded by the above)

> **Since the switch to Spotify Soloist (December 2026) this route is off on
> new boxes:** the helper signs in with the login Raspotify saved, and boxes no
> longer run Raspotify. Boxes that still have `~/.cache/librespot` keep it.
> Sonos rooms Spotify lists itself (while something plays on them) still work.

Spotify's own apps start music on Sonos through Spotify's internal Connect state
service, not the Web API. A librespot session can call that service too, which is how
[Spotifast](https://github.com/crmne/spotifast/pull/823) started playlists and tracks on a
Sonos Move and Arc (S2) in October 2026. Spotifactory does the same:

- `connect-helper/` is a small Rust program (`spotifactory-connect`) built on
  `librespot-core`. It signs in with the login Raspotify saved in `~/.cache/librespot` and
  sends `POST /connect-state/v1/player/command/from/<its device>/to/<the Sonos>` with
  bodies like `{"command": {"endpoint": "play", "context": {"uri": "spotify:album:…"}}}`.
- `src/spotifactory/connect.py` keeps one helper running and builds the commands (play,
  resume, pause, skip, seek, shuffle, repeat).
- **Choose Speaker** lists Sonos rooms found on the network (port 1400, `/spotifyzc`), since
  Spotify leaves idle Sonos speakers out of its device list. A chosen Sonos is saved with
  `SPOTIFACTORY_DEVICE_RESTRICTED=1`, and tags and buttons for it go through the helper.
  Volume is set on the speaker itself with SoCo.
- What's playing (the screen, Print Album) still comes from the Web API, which can read a
  Sonos's playback even though it can't control it.

The Sonos needs Spotify linked to the same account in the Sonos app. Without the helper
installed, nothing changes from the pause-only behaviour below.

### Installing the helper on a box

Build it for the Pi (the **Connect helper** GitHub workflow uploads an arm64 build as an
artifact, or `cargo build --release` in `connect-helper/` on an arm64 Linux machine), then:

```
scp spotifactory-connect spotifactory@spotifactory.local:~/.local/bin/
ssh spotifactory@spotifactory.local 'chmod +x ~/.local/bin/spotifactory-connect && sudo systemctl restart spotifactory'
```

The app looks for it in `$SPOTIFACTORY_CONNECT_HELPER`, `~/.local/bin/spotifactory-connect`,
then `connect-helper/target/release/spotifactory-connect`.

### Testing it

1. Pick the Sonos in **Choose Speaker**, place a tag, and watch `journalctl -u spotifactory -f`
   for `[connect] play → …` and any error the helper passes back.
2. If Spotify refuses commands sent from the helper's own session, try sending them from
   Raspotify's device instead: set `SPOTIFACTORY_CONNECT_FROM` in `.env` to the
   "Spotifactory" device id (`scripts/list_spotify_devices.py` prints it) and restart.
3. Things to check: an idle Sonos waking up for a tag, lift-to-pause, the buttons, and
   playback after a Sonos firmware update.

## What works

**Pause / resume via SoCo UPnP** — reliable on all Sonos hardware during an active Spotify
Connect session. `coordinator.pause()` and `coordinator.play()` work regardless of firmware.
This is what Spotifactory uses without the Connect helper: tag removed → SoCo pause; tag
placed again → SoCo resume (if the user has already started playback manually).

## What doesn't work and why

### Starting playback programmatically

Two paths were exhaustively tested and both are blocked:

**Path 1 — Spotify Web API (`start_playback`, `transfer_playback`):**
All Sonos speakers return `"is_restricted": true` in the Spotify devices API. Spotify rejects
every Web API command to a restricted device with HTTP 403, regardless of OAuth scopes or
whether a device_id is specified. This applies to all Sonos hardware on all firmware versions.

**Path 2 — SoCo native SMAPI streaming (`AddURIToQueue` + `x-sonos-spotify:` URIs):**
Sonos S2 firmware 82.2-59204 (released December 2024) disabled this path. Calling
`avTransport.AddURIToQueue` with a Spotify URI returns UPnP Error 800 on all S2 hardware.
This was confirmed on ERA 100, Beam, and Arc Ultra — the error is S2-wide, not model-specific.
S1 hardware is unaffected, but no S1 speakers were available to test against.

The root cause is Sonos progressively moving S2 to Spotify Connect as the only supported
integration path, with the December 2024 firmware completing that transition.

### Detection note

`systemProperties.GetString("R_Svc3079_SerialNum")` returns Error 800 (variable not found) on
all speakers in this household. This variable would contain the SMAPI credential serial number
if native streaming were provisioned. Its absence confirms that SMAPI Spotify is not available,
regardless of hardware model.

## Approaches investigated but not implemented

### Spotify Zeroconf `addUser`

Sonos speakers advertise a `_spotify-connect._tcp` service (port 1400, path `/spotifyzc`).
The `getInfo` endpoint returns `"tokenType": "authorization_code"`, which means `addUser`
requires a Spotify Desktop App OAuth token (client_id `65b708073fc0480ea92a077233ca87bd`),
not a standard third-party PKCE token. Exchanging our token via RFC 8693 token-exchange was
rejected. Even if `addUser` succeeded and put the speaker in Connect mode, we still have no
way to load specific content — both the Web API and SMAPI paths are blocked.

The `spotifywebapipython` library (`pip install spotifywebapipython`) implements this full flow
and would be the starting point if this becomes unblocked.

### sp_dc cookie + TOTP elevated token

Spotify's internal web player API (`open.spotify.com/get_access_token`) issues tokens with
broader scope that may bypass the `is_restricted` check. Since March 2025 this requires a
TOTP value derived from a cipher embedded in Spotify's JavaScript bundle. Libraries that
implement this: `spotifywebapipython` (`SpotifyWebPlayerToken` class).

Not implemented for Spotifactory because:
- `sp_dc` cookies expire annually and require manual browser extraction to refresh
- The TOTP cipher rotates when Spotify updates their web player JS bundle
- Spotify has issued C&Ds to projects publishing the cipher and broken the flow multiple times
- Not a stable foundation for a gift device

Even with an elevated token, loading specific content to a Sonos speaker requires the
internal `spclient connect-state/v1/connect/transfer` endpoint — not the public API.

## What to watch for

This situation could change if:
- Sonos re-enables SMAPI Spotify on S2 firmware (they control this server-side, no code change needed)
- Spotify exposes a public API endpoint for Connect content control that works on restricted devices
- Sonos exposes a documented local HTTP API for content loading (they have one at port 1443 but it requires full OAuth)

The `pause_speaker()` function in `src/spotifactory/hardware/sonos.py` uses SoCo and will
continue to work through any of these changes. Play support can be added back by implementing
`play_spotify_uri()` once a viable path exists.

## References

- [SoCo issue #969](https://github.com/SoCo/SoCo/issues/969) — S2 Error 800 on AddURIToQueue
- [HA core issue #133052](https://github.com/home-assistant/core/issues/133052) — Dec 2024 S2 regression
- [SoCo issue #557](https://github.com/SoCo/SoCo/issues/557) — ShareLinkPlugin background
- [spotifywebapipython](https://github.com/thlucas1/SpotifyWebApiPython) — Zeroconf + elevated token implementation
- [homeassistantcomponent_spotifyplus](https://github.com/thlucas1/homeassistantcomponent_spotifyplus) — HA component that wraps it
