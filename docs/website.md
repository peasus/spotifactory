# spotifactory.com

The website is the static pages in `site/`: the home page (`index.html`),
`why-spotify.html` (served at /why-spotify), `build.html` (served at /build),
`setup.html` (/setup, the guide for whoever receives a box), `gallery.html`
(/gallery) and their shared `style.css`, plus the favicon, the link-preview
image (`og.png`), the setup-portal screenshot and the printable setup sheet
(`setup-sheet.pdf`). There is no build step: Cloudflare Pages serves `/build`
from `build.html` (and so on) on its own.

The brand colour is avocado green, `#A9C23F` (`--green` in `style.css`); the
logo is the "instant" photo mark, also used on the box's boot splash and the
WiFi setup page.

## Setup guide and sheet

`site/setup.html` walks through the box's buttons, the **Spotifactory** setup
WiFi, the speaker key, the guided Pair Speaker and Pair Printer steps,
picking the box in the Spotify app, the menu (Main Menu and Settings), the
first photo, and troubleshooting. Its screen images (`site/img/setup-*.png`) are
drawn with the app's own render code, with the Spotify QR codes scrambled so
they don't open dead links; redo them if those screens change.

`site/setup-sheet.pdf` is the same steps on one US Letter page, for the box.
Its source is `docs/setup-sheet/sheet.html`; rebuild the PDF with
`node docs/setup-sheet/make-pdf.js`.

## Case files and screen images

The build guide links the case STLs, a zip of them, and the two case renders
straight from the rolling **case-files** GitHub release
(`https://github.com/peasus/spotifactory/releases/download/case-files/<file>`).
The `Case files` workflow (`.github/workflows/case-files.yml`) rebuilds them
from `enclosure/easel.py` and re-uploads them whenever `enclosure/` changes on
`main`, so nothing in `site/` needs regenerating. To rebuild by hand, run the
workflow from the Actions tab.

`site/img/oled-*.png` are the home screen drawn with the app's own layout and
icons, so redo them if the now-playing screen changes.

## Gallery

`site/gallery.html` shows the photos in `site/img/gallery/` (each as a 1600 px
`name.jpg` for the lightbox and a 720 px `name-sm.jpg` for the grid; most are
stills from the demo video) and three 3D models with
[`<model-viewer>`](https://modelviewer.dev). The models in `site/models/*.glb`
are the assembled easel, tag dispenser and crate, coloured like the real build
and exported by `enclosure/web_models.py` (same build123d setup as the case
files). Unlike the STLs they are committed, so rerun it if the case changes:

    enclosure/.venv/bin/python enclosure/web_models.py

## Stylesheet version

The pages link `/style.css?v=<hash>` so browsers (iPhone Safari especially)
never pair a new page with an old cached stylesheet. After changing
`site/style.css`, update the hash in every page:

```sh
H=$(sha1sum site/style.css | cut -c1-8)
sed -i -E "s#/style.css(\?v=[0-9a-f]+)?\"#/style.css?v=$H\"#" site/*.html
```

## Hosting (Cloudflare Pages, free tier)

One-time setup in the Cloudflare dashboard:

1. **Workers & Pages → Create → Pages → Connect to Git**, and pick
   `peasus/spotifactory`.
2. Production branch: `main`. Framework preset: **None**. Build command:
   leave empty. Build output directory: `site`.
3. Under **Settings → Build → Build watch paths**, include `site/*` so code
   changes elsewhere in the repo don't redeploy the site.
4. **Custom domains → Set up a domain**: add `spotifactory.com`, then
   `www.spotifactory.com`. If the domain's DNS is already on Cloudflare the
   records are created for you; otherwise Cloudflare shows the CNAME to add.

After that, every merge to `main` that touches `site/` publishes the page,
and each pull request gets its own preview URL.

## Linking it from GitHub

- Repo: on the repository page, the gear next to **About** → Website:
  `https://spotifactory.com`.
- Profile: **Edit profile** → Website: `https://spotifactory.com`, and pin the
  repository under **Customize your pins**.

## Colours

Ink `#191414` and avocado chartreuse `#A9C23F` (on light backgrounds
`#5C6B1C`). The accent was moved off Spotify's brand green on purpose.

## Setup guide and printable sheet

`site/setup.html` is the end-user setup guide (WiFi, the speaker key,
Bluetooth speaker, printer, picking the box in Spotify, the menu). Its screen pictures (`site/img/setup-*.png`)
are drawn with the app's own `Runner` render code, so re-render them when
those screens change. `site/setup-sheet.pdf` is the one-page version to put
in the box; edit `docs/setup-sheet/sheet.html` and run
`node docs/setup-sheet/make-pdf.js` to rebuild it.
