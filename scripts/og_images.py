"""Draws the link preview image of each conference page, dist/og/<id>.png, after build.py has run.

The image is what Google, LinkedIn, Slack and other sites show next to a link to the page: the
conference's name and year, its dates and place, and its dates drawn as on the page's timeline
strip, in the dark colours of the site's own preview image (site/og.png). Each card is an HTML page
styled by style.css, photographed by headless Chrome. When Chrome is missing or fails, the card
falls back to site/og.png, so every page that points to an image has one.

    python scripts/og_images.py
"""
from __future__ import annotations

import datetime as dt
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import DIST, FONTS, SITE_DIR, _card_edition, _fmt_range, _mini_timeline, h  # noqa: E402
from venues import load_all, resolve  # noqa: E402

CARD = """<!doctype html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
{fonts}
<link rel="stylesheet" href="../style.css">
<style>
  body {{ width: 1200px; height: 630px; overflow: hidden; background: var(--bg); position: relative; }}
  .eyebrow {{ position: absolute; left: 84px; right: 84px; top: 70px; font: 600 {eyebrow}px var(--mono); letter-spacing: .14em;
             text-transform: uppercase; color: var(--accent); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  h1 {{ position: absolute; left: 80px; top: 108px; font: 800 {title}px/1 var(--display); letter-spacing: -.035em; margin: 0; white-space: nowrap; }}
  h1 span {{ color: var(--accent); }}
  .when {{ position: absolute; left: 84px; right: 84px; top: 268px; font-size: 30px; line-height: 1.35; color: #AEB7C3; }}
  .strip {{ position: absolute; left: 84px; right: 84px; bottom: 118px; }}
  /* the strip of the page, 1.6 times larger and without what changes every day (today's line, faded
     past dates). Up to 9 months the labels are those of a wide page ("Jul 2026 ... Jan 2027"); longer
     strips put the year in January's place */
  .strip .mini {{ zoom: 1.6; margin: 0; background: var(--surface); }}
  .strip .now, .strip .today {{ display: none; }}
  .strip .past {{ opacity: 1; }}
  .strip .mini.mid .mo:not(.jan) .yr, .strip .mini.mid .mo.jan .m {{ display: none; }}
  .brand {{ position: absolute; left: 84px; bottom: 38px; font: 800 24px var(--display); letter-spacing: -.02em; }}
  .brand span {{ color: var(--accent); }}
  .url {{ position: absolute; right: 84px; bottom: 42px; font: 500 18px var(--mono); color: var(--faint); }}
</style>
</head>
<body>
<div class="eyebrow">{full_name}</div>
<h1>{name} <span>{year}</span></h1>
<p class="when">{when}</p>
<div class="strip">{strip}</div>
<div class="brand">ML <span>Deadlines</span></div>
<div class="url">ambress92.github.io/ml-deadlines/{id}</div>
</body>
</html>
"""


def card(v: dict, ed: dict, now: dt.datetime) -> str:
    events = [e for e in v["events"] if e["edition"] == ed["year"]]
    if ed["start"]:
        when = _fmt_range(ed["start"], ed["end"]) + (f" · {ed['location']}" if ed["location"] else "")
        when += " (estimated)" if ed["estimated"] else ""
    else:
        when = "Conference dates not announced yet"
    # long names get smaller type, so that the title and the full name fit on one line in the 1032px between the margins
    title = min(132, int(1032 / (0.72 * len(f"{v['name']} {ed['year']}"))))
    eyebrow = max(13, min(19, int(1032 / (0.74 * len(v["full_name"])))))
    return CARD.format(fonts=FONTS, title=title, eyebrow=eyebrow, full_name=h(v["full_name"]), name=h(v["name"]),
                       year=ed["year"], when=h(when),
                       strip=_mini_timeline(v, ed, events, now, from_today=False), id=v["id"])


def find_chrome() -> str | None:
    for c in (os.environ.get("CHROME"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("google-chrome-stable"),
              shutil.which("chromium"), shutil.which("chromium-browser")):
        if c and Path(c).exists():
            return c
    return None


def main() -> int:
    now = dt.datetime.now(dt.timezone.utc)
    raw, errors = load_all()
    if errors:
        print("Data errors: run build.py first", file=sys.stderr)
        return 1
    out = DIST / "og"
    out.mkdir(parents=True, exist_ok=True)
    chrome = find_chrome()
    if not chrome:
        print("Chrome not found: every conference page gets the site's own preview image", file=sys.stderr)
    made, fallback = 0, []
    with tempfile.TemporaryDirectory() as profile:
        for v in (resolve(r, now) for r in raw):
            ed = _card_edition(v, now)
            if not ed:
                continue
            page, png = out / f"{v['id']}.html", out / f"{v['id']}.png"
            page.write_text(card(v, ed, now), encoding="utf-8")
            png.unlink(missing_ok=True)
            if chrome:
                cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                       f"--user-data-dir={profile}", "--window-size=1200,630", "--virtual-time-budget=5000",
                       f"--screenshot={png}", page.as_uri()]
                if platform.system() == "Linux":
                    cmd.insert(1, "--no-sandbox")  # CI runners have no user namespaces; the pages are our own
                try:
                    subprocess.run(cmd, capture_output=True, timeout=90)
                except subprocess.TimeoutExpired:
                    pass
            page.unlink()
            if png.exists():
                made += 1
            else:
                shutil.copy(SITE_DIR / "og.png", png)
                fallback.append(v["id"])
    print(f"Drew {made} preview images into dist/og/" + (f"; used the site image for {', '.join(fallback)}" if fallback else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
