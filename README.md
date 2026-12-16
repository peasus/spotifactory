# Spotifactory

[spotifactory.com](https://spotifactory.com) · [setup guide](https://spotifactory.com/setup) · [build guide](https://spotifactory.com/build) · [gallery](https://spotifactory.com/gallery) · website source in `site/` (see `docs/website.md`)

A Raspberry Pi music box that plays albums from instant photos. Print an
album's cover on an Instax Square printer, stick an NFC tag on the back, and
from then on standing that photo on Spotifactory plays the album; lifting it
off pauses.

Setting up a finished box (WiFi, Spotify, printer, speakers, first photo) is
covered step by step on the [setup guide](https://spotifactory.com/setup),
which also comes as a one-page sheet to print and put in the box
(`site/setup-sheet.pdf`). This README is for building and developing one.

## How it works

- **Raspberry Pi Zero 2 W** with a **SeenGreat 1.3" OLED HAT** ([this one](https://a.co/d/09jW1LQh); SH1106 screen,
  5-way joystick) runs the app (`spotifactory.startup`) as a systemd service.
  Waveshare's 1.3inch OLED HAT also works: set `SPOTIFACTORY_HAT=waveshare`
  in `.env` (or `deploy/provision.env`).
- A **PN532 NFC reader** (USB-C, CH340 serial; [this one](https://a.co/d/0b7JEN1F)) behind the photo reads the
  tag's album or playlist link and starts playback through the Spotify Web API.
- New tags hold an `https://open.spotify.com/...` link, so tapping one with a
  phone opens the album in Spotify too. Older tags with a `spotify:` URI still
  play on the box, and printing that album again rewrites them in the new form.
  (Phone tapping hasn't been tried on a real tag yet.)
- Music plays on whichever speaker you pick in **Choose Speaker** (remembered
  across restarts). That can be:
  - the box itself, via **Spotify Soloist** (Spotify's own headless Spotify
    Connect player, shown in the Spotify app as "Spotifactory") and a paired
    **Bluetooth** speaker;
  - anything the Spotify app lists for your account (phones, computers,
    Spotify Connect speakers);
  - **Sonos** rooms, played directly on the Sonos with the Spotify account
    linked in the Sonos app (see `docs/sonos.md`);
  - **Google Cast** speakers and groups, and **AirPlay 2** speakers, which the
    box finds on the network itself and streams to through OwnTone (see
    `docs/cast-airplay.md`). AirPlay speakers have been seen in the list on a
    real box; playing to a Cast speaker hasn't been confirmed yet.

  Which speakers work, and how well tested each is, is in the setup guide's
  [supported speakers](https://spotifactory.com/setup#speakers) list.
- **Print Album / Print Playlist** prints the current artwork on a paired
  **Instax Square Link** and then writes the tag. **Settings > Film Left** asks the
  printer how many shots are left in the pack (and its battery). Instax Mini
  Link and Wide Link printers work too: the square art is fitted to their film
  with white bands instead of being stretched (the stand is sized for Square
  prints). Set `INSTAX_PRINT_UPSIDE_DOWN=1` in `.env` if your printer prints
  upside down (reported for the Mini Link 3).
- **Pair Speaker** lists only speakers and headphones in range (the printer,
  phones and TVs are behind "Not listed? All"); **Pair Printer** finds the
  Instax by itself and pairs it, no list. First-run setup asks for both after
  the speaker key, each with Skip, and skips one the box already has.
- The main menu is the everyday things (Print Album, Print Playlist, Choose
  Speaker, Pair Speaker, Pair Printer); the rest is under **Settings**: Film
  Left, Speaker Types, Music Source, Connect Spotify / Set Up Speaker, WiFi
  Setup, **Bluetooth Devices** (paired devices, which is connected, connect or
  forget them), Check for Updates, Write Tag, and Power (reboot or shut down).
- First-run setup needs no keyboard:
  - **WiFi:** with no known network the box opens its own open hotspot,
    **Spotifactory**, and shows a QR code to join it. Phones then open the setup
    page by themselves (`deploy/portal/`, served by the app at `10.42.0.1`).
    Pick your network (WPA2 and WPA3 work), and if it fails the screen and the
    page say why. Menu still works throughout, and **WiFi Setup** in the menu
    brings it back later. The app does this itself through NetworkManager
    (`src/spotifactory/wifi.py`, `tasks/wifi_setup/`); it no longer uses
    Balena WiFi Connect.
  - **Spotify:** a QR code logs in to Spotify through a small Cloudflare Worker
    relay at `auth.spotifactory.com` (`deploy/relay/`, PKCE: no client secret
    on the device). The old `auth.spotifactory.workers.dev` address stays live
    for boxes set up with it.
  - **The box's own player** is [Spotify Soloist](https://github.com/spotify/soloist)
    (`player_login.py`). It replaced Raspotify in December 2026, when Spotify
    stopped letting librespot play for accounts that hadn't used it before.
    Soloist needs an API key, which Spotify issues per household from a
    Premium account and asks people not to share: after the Spotify login, the
    same page on the phone asks for one ("Get my speaker key" opens Spotify's
    key page: log in, Generate, Copy, then paste). Then the box asks for
    "Spotifactory" to be picked once in the Spotify app's speaker list, the
    only way Soloist signs in (so the phone must see the box on the WiFi).
    Spotify doesn't allow passing Soloist builds on, and each one stops
    working after 90 days, so every box downloads its own from Spotify and the
    nightly update check fetches new builds (`deploy/soloist-install.sh`).

  The menu button leaves the QR codes for the main menu.

## Controls

| Screen | Up | Down | Left / Right | Press |
|---|---|---|---|---|
| Home (now playing) | repeat: off → album → track | shuffle on/off | tap: previous / next track; hold: scrub through the track | display: now playing → time → album |
| Menus | move | move | back / select | select |
| Running tasks | — | — | Left cancels where possible | — |

The three buttons beside the screen, top to bottom: volume up, volume down
(both repeat when held), and menu, which opens the menu from home and goes
straight back to home from anywhere in it (over a prompt it's Back). There's
no pause button: lift the album off to pause, put it back to carry on.

Menus return to the home screen after a minute idle (tags only work there),
and the screen sleeps after ten minutes with nothing playing.

## Setting up a Pi

Once, on your computer: copy `deploy/provision.env.example` to
`deploy/provision.env` (git-ignored) and fill in your Spotify client ID. Setup
merges it into each box's `.env`, so nothing needs editing on the Pi.

1. Flash Raspberry Pi OS Lite (64-bit) with hostname `spotifactory`, user
   `spotifactory`, SSH and WiFi set in Imager. Setting up more than one box on
   the same network? Give each its own hostname (`spotifactory-2`, ...) and use
   that in place of `spotifactory.local` below; setup keeps it.
2. From your computer, copy your values over:
   ```
   scp deploy/provision.env spotifactory@spotifactory.local:~/spotifactory-provision.env
   ```
3. On the Pi:
   ```
   sudo apt-get update && sudo apt-get install -y git
   git clone https://github.com/peasus/spotifactory.git ~/spotifactory
   cd ~/spotifactory && bash deploy/setup.sh
   ```
4. Reboot, scan the QR code to log in, paste the speaker key on the same
   page, then pick "Spotifactory" in the Spotify app. Use **Bluetooth** to pair the
   speaker and printer, and to see, connect or forget paired devices. The rest
   is the same as for anyone receiving a box: see the
   [setup guide](https://spotifactory.com/setup).

Taking a box somewhere new (a gift, a friend's house)? Run **Check for
Updates** first while it's still on your WiFi, so it has the current WiFi
setup. On its new network it opens the **Spotifactory** hotspot by itself.

Logs: `journalctl -u spotifactory -f`. They're kept across reboots
(`deploy/journald.conf`), so a box that failed elsewhere still has them when
it comes back.

### Simple mode (no developer app)

`MUSIC_BACKEND=soloist` in `deploy/provision.env` (or turning Spotify Connect
off in **Menu > Settings > Speaker Types** on the box) runs everything through the box's own Soloist
player: tags, buttons, the screen, Print Album and Print Playlist. There's no
Spotify developer app and no Connect Spotify login, so new owners don't count
toward the app's 5 users. Setup is WiFi, the speaker key, then picking
Spotifactory once in the Spotify app.

It plays on the box's Bluetooth speaker, Sonos rooms (played directly) and,
in beta, Cast and AirPlay speakers. Spotify Connect speakers (Echos, Alexa
groups, TVs) need `MUSIC_BACKEND=spotify`: tick Spotify Connect in
**Menu > Settings > Speaker Types** and the box shows the Connect Spotify sign-in. During a playlist Soloist doesn't report each track's artist and
album or the playlist's cover, so the box reads them from Spotify's public
pages (`spotify_public.py`, no login).

### Speaker Types

**Menu > Settings > Speaker Types** picks which kinds of speaker Choose Speaker lists:
Bluetooth, Sonos, Spotify Connect, AirPlay (beta) and Cast (beta). It's kept
in `.env` as `SPOTIFACTORY_SPEAKER_TYPES` (e.g. `bluetooth,sonos`). New boxes
list Bluetooth only; Sonos turns itself on the first time the box finds one,
unless someone has turned it off by hand. A box with no such line keeps what
it listed before (Bluetooth, Sonos, Spotify Connect unless in simple mode,
Cast and AirPlay only with `SPOTIFACTORY_NETWORK_SPEAKERS=1`). The menu is
hidden in Music Assistant mode, whose speakers come from the server.

### Music Assistant (advanced)

Not yet tried against a real Music Assistant server. If you run your own
[Music Assistant](https://music-assistant.io) server,
**Menu > Settings > Music Source > Music Assistant** switches the box over to it. The box
shows a QR code for a page it serves on your network (port 8080), where you
enter the server address and a long-lived access token (made under your user profile in Music
Assistant). After that nothing on the box talks to Spotify:

- Home shows whatever is playing on the chosen Music Assistant player, and
  Print Album prints that.
- Choose Speaker lists Music Assistant's players. The box itself runs
  **Squeezelite** instead of Soloist, so its Bluetooth speaker appears in
  Music Assistant as **Spotifactory**.
- Tags hold the album's share links (Spotify, Apple Music, Qobuz, ...), and the
  server plays the first one it has a provider for. Print Playlist and Connect
  Spotify are hidden.

**Music Source > Spotify** switches back; **Change MA Server** re-enters the
address. The settings land in `.env` as `MUSIC_BACKEND`, `MA_URL`, `MA_TOKEN`
and `MA_SERVER_HOST`. The first-boot Spotify QR code also has Menu, so a new
box can go straight to Music Assistant without a Spotify login.

### Updates

Boxes update themselves from the **`stable`** branch: each night around 3:30
(skipped while someone's using it), or from the menu with **Check for
Updates**. To release, try it on your own box first, then:

```
git push origin main:stable
```

Each update pulls the code, reinstalls Python packages if `pyproject.toml`
changed, runs `deploy/upgrade.sh` (service files and the sudo rule, so those
reach boxes in the field too), and restarts the app. If the app doesn't come
back within two minutes it rolls back, and won't try that release again. To
update one now over SSH: `sudo systemctl start spotifactory-update`; to see what
happened: `journalctl -u spotifactory-update -n 30`.

Your development box can follow `main` (`SPOTIFACTORY_UPDATE_BRANCH=main` in
`.env`) or skip the nightly run (`SPOTIFACTORY_AUTO_UPDATE=0`). Note that a box
that has updated is on a detached checkout, not a branch: update it with the
updater rather than `git pull`.

A Pi set up before the updater existed needs the system part installed once
(asks for your password): `cd ~/spotifactory && git pull && sudo bash deploy/upgrade.sh`

## Development (Mac)

```
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -q          # tests
.venv/bin/spotifactory --sim           # Tk simulator (arrow keys, Enter, T = fake tag)
```

On a Mac, put `SPOTIPY_CLIENT_SECRET` and `SPOTIPY_REDIRECT_URI` in `.env` to
log in through the browser instead of the relay.

## Enclosure

`enclosure/` holds a parametric build123d model of the case: a body, a
faceplate, a base plate, spacers and two reader keepers, all designed to print
without supports. There are also models for a print crate (`crate.py`) and a
tag-sticker dispenser (`dispenser.py`), and small fit-test prints
(`keeper_test.py`, `crate_test.py`). `vinyl_stencil.py` makes a dummy print with a window
where the photo's picture is: a guide for cutting a vinyl square and for
sticking it on the panel behind the photo.

```
python3 -m venv enclosure/.venv && enclosure/.venv/bin/pip install build123d trimesh matplotlib networkx
enclosure/.venv/bin/python enclosure/easel.py   # renders + STL/STEP into enclosure/out/
enclosure/.venv/bin/python enclosure/check.py   # fit, assembly and printability checks
```

### Printing

Printed in PLA on a Bambu P1S (0.4 mm nozzle) with Bambu Studio's Generic PLA
filament profile, at 0.12 mm layers. The STLs come out already oriented for
the bed. Settings that matter:

- **Wall loops 4–5** (body especially). The screw posts have about 1.7 mm of
  plastic round each pilot hole; with 4 walls that's solid plastic rather
  than infill, so screws hold instead of stripping.
- **Body: brim ears on the back corners.** It stands on its thin walls and is
  tall, so the back corners tend to lift. Brim type "Painted", with ears
  (the Brim Ears tool) around the back corners only: they touch the
  outer chamfer at a point and trim off with a knife. A brim-object gap of
  0.1 mm makes them peel off easily.
- **Against warping:** auxiliary part cooling fan 0% (on a P1S it blows across
  the left of the bed), door and lid closed, no cooling for the first 3
  layers, bed 60 °C (65 °C first layer), and the part in the middle of the
  plate. Wash the plate with dish soap first.
- **Screws into printed plastic:** stop as soon as the head is snug. A
  quarter-turn more strips PLA.

Parts to buy are in `enclosure/BOM.md`, with DigiKey and Mouser part numbers
and what neither distributor carries. `enclosure/bom_digikey.csv` and
`enclosure/bom_mouser.csv` import straight into either cart. The screws:

- 4× M2.5×14 pan or button head: up through the Pi, spacers and HAT into the
  faceplate. M2.5×16 also works with one of the printed 2 mm washers (second
  row of the spacers print) under each head. The heads sit in the pockets on
  top of the base plate's posts, which are 5.5 mm wide and 4 mm deep. Pan or
  button heads only: don't use countersunk heads.
- 4× M2.5×8: USB-C power board to its bracket.
- 2× M2.5×20 (pan or button head): the reader keepers into their posts.
  That gives about 8 mm of thread in the post; 18 gives about 6, 16 only
  about 4. Not 22 or longer (runs past the pilot hole). The post has a
  straight clearance bore up to a flat seat, so the screw meets the pilot
  square-on rather than on the sloped underside.

The reader's cable (USB-C at the reader, micro-USB at the Pi) can be a regular
straight cable: a USB-C plug up to 12.5 mm wide and 6.5 mm thick (plug and
strain relief up to 28 mm long), and any straight micro-USB plug at the Pi.

Before assembly, set the SeenGreat HAT to I2C: both switches on its back (SW1,
SW2) to 0. The app talks to it over I2C (at 400 kHz, which setup configures).
The Waveshare HAT can stay as it comes (SPI): with `SPOTIFACTORY_HAT=waveshare`
the app uses I2C if the HAT has been switched to it, and SPI otherwise.

Assembly order, with the body upside down or on its back:

1. Plug the right-angle USB-C cable into the reader. Bring the reader in from
   below, antenna side to the panel. Slide it about 4 mm up the panel until its
   top corners are in the caps.
2. Put a keeper under each bottom corner and drive an M2.5×20 straight up
   through it into the post.
3. Screw the Pi stack to the faceplate. Plug in its cables, then fit it from
   below into the pocket under the screen window.
4. Fit the base plate (with the power board on its bracket) and screw it into
   the corner inserts.

### Black square behind the photo (optional)

A square of black self-adhesive vinyl on the panel, exactly where the photo's
picture sits. `enclosure/vinyl_stencil.py` writes `out/print/vinyl_stencil.stl`:
a dummy Instax Square print (72 × 86 × 1.6 mm) with a 62 × 62 window where
the picture is, and BOTTOM engraved below it. It stands in the groove like a
real print. Print it flat; it needs no supports.

1. **Cut:** lay the stencil on the vinyl and run a knife round the inside of
   the window, blade against the wall, in a few light passes. That gives a
   62 mm square.
2. **Stick:** stand the stencil in the groove, peel the square and lay it into
   the window bottom edge first, smoothing upward. Lift the stencil off.

The top few mm of the square wrap over the panel's rounded top edge; press
that edge down firmly. The stencil assumes the picture starts 6 mm below the
print's top edge (`TOP_BORDER`); if yours differs, change it and re-run.

## Layout

| Path | What |
|---|---|
| `src/spotifactory/runner.py` | Platform-independent UI loop: input, tasks, rendering |
| `src/spotifactory/tasks/` | Home screen, printing, speakers, Bluetooth, WiFi setup, Spotify login, music source |
| `src/spotifactory/backend/` | The music service the UI talks to (`spotify.py` or `music_assistant.py`, chosen by `MUSIC_BACKEND`); never import either from the UI |
| `src/spotifactory/services.py` | Swaps the box's receiver: Soloist (Spotify) or Squeezelite (Music Assistant) |
| `src/spotifactory/wifi.py` | NetworkManager: the setup hotspot, scanning and joining |
| `src/spotifactory/player_login.py` | The box's player, Spotify Soloist: its API key and sign-in |
| `src/spotifactory/network_speakers.py` | Cast (`cast_direct.py`) and AirPlay (`owntone.py`) speakers for Choose Speaker; `audio_route.py` points the box's audio at them |
| `src/spotifactory/hardware/` | NFC reader, Instax printer, Bluetooth, Sonos |
| `src/spotifactory/platforms/` | SeenGreat HAT, Adafruit OLED and simulator front ends |
| `deploy/` | Pi setup and update scripts, systemd units, WiFi setup page (`portal/`), auth relay Worker (`relay/`), OwnTone config |
| `site/` | spotifactory.com: home, build guide, setup guide and sheet, gallery, why Spotify |
| `enclosure/` | Case model, checks and parts list |
| `connect-helper/` | Rust helper that plays Spotify on Sonos speakers (experimental) |
| `docs/sonos.md` | What does and doesn't work with Sonos speakers |
| `docs/cast-airplay.md` | How Cast and AirPlay speakers work, limits, debugging |
| `docs/website.md` | How the website is laid out and hosted |
| `docs/setup-sheet/` | Source of the printable setup sheet (`node docs/setup-sheet/make-pdf.js`) |

## License

Spotifactory, the app and the enclosure, is © 2025–2026 Joe Pease, under the
[PolyForm Noncommercial License 1.0.0](LICENSE.md): free to use, change and
share for personal and other noncommercial purposes. Selling it, or using it
commercially, needs permission: ask at hello@spotifactory.com.

`src/spotifactory/vendor/instax/` is from
[InstaxBLE](https://github.com/javl/InstaxBLE) by Jasper van Loenen, under its
own [MIT license](src/spotifactory/vendor/instax/LICENSE.md).
