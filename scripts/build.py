"""Build the static site into dist/.

    python scripts/build.py            validate the data and build dist/
    python scripts/build.py --check    validate only
    python scripts/build.py --serve    build, then serve dist/ on localhost:8000
    python scripts/build.py --serve --lan   same, reachable from a phone on the same Wi-Fi

Output: dist/index.html (data embedded), dist/data.json, dist/ics/<id>.ics
for each venue and dist/ics/all.ics, and dist/<id>/index.html, one plain page
per conference for search engines.
"""
from __future__ import annotations

import argparse
import datetime as dt
import functools
import hashlib
import http.server
import json
import re
import shutil
import sys
import urllib.parse
from html import escape as h

from venues import BADGE_RANKS, PHASE_LABELS, ROOT, load_all, resolve

SITE_DIR = ROOT / "site"
DIST = ROOT / "dist"
REPO_URL = "https://github.com/Ambress92/ml-deadlines"
SITE_URL = "https://ambress92.github.io/ml-deadlines/"
KEEP_PAST_DAYS = 120  # editions whose conference ended longer ago are dropped from the site


def ms(when: dt.datetime) -> int:
    return int(when.timestamp() * 1000)


# ------------------------------------------------------------------- json

def to_json(venues: list[dict], now: dt.datetime) -> dict:
    cutoff = now.date() - dt.timedelta(days=KEEP_PAST_DAYS)
    out = []
    for v in venues:
        keep = {e["year"] for e in v["editions"] if not e["end"] or e["end"] >= cutoff}
        if not keep:
            keep = {v["editions"][-1]["year"]}
        events = []
        for e in v["events"]:
            if e["edition"] not in keep:
                continue
            item = {k: e[k] for k in ("type", "edition", "round", "estimated")}
            if e["note"] and e["type"] in ("abstract", "paper"):
                item["note"] = e["note"]
            if "at" in e:
                item["t"] = ms(e["at"])
                item["when"] = f"{e['at']:%b} {e['at'].day}, {e['at']:%H:%M} {e['tz']}"
                item["local"] = f"{e['at']:%Y-%m-%d %H:%M} {e['tz']}"  # with the year, for the Claude connector
            else:
                item["start"], item["end"] = e["start"].isoformat(), e["end"].isoformat()
                if e["type"] == "conference":
                    item["location"], item["city"] = e["location"], e["city"]
            events.append(item)
        editions = [
            {**{k: e[k] for k in ("year", "url", "cfp_url", "location", "city", "format", "estimated", "based_on", "source", "notes")},
             # an announced edition whose dates are estimated has them only in its conference event, which
             # is marked as estimated, so that no reader of data.json takes them for official ones
             **{k: e[k].isoformat() if e[k] and (e["estimated"] or not e["dates_estimated"]) else None for k in ("start", "end")},
             "last_verified": e["last_verified"] and e["last_verified"].isoformat()}
            for e in v["editions"] if e["year"] in keep
        ]
        rolling = None
        if v["rolling"]:
            rolling = {**v["rolling"], "dates": [ms(d) for d in v["rolling"]["dates"]]}
            if "abstracts" in rolling:
                rolling["abstracts"] = [d and ms(d) for d in rolling["abstracts"]]
        out.append({**{k: v[k] for k in ("id", "name", "full_name", "area", "area_label", "rank", "url", "notes")},
                    "editions": editions, "events": events, "rolling": rolling})
    return {"generated": now.isoformat(timespec="minutes"), "repo": REPO_URL, "venues": out}


# ----------------------------------------------------------- static text

def _fmt_range(start: dt.date, end: dt.date) -> str:
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}, {end.year}"
    return f"{start:%b} {start.day} – {end:%b} {end.day}, {end.year}"


def static_html(venues: list[dict], now: dt.datetime) -> str:
    """A plain list of the same data, rendered into the page at build time.
    Search engines and readers without JavaScript see it; app.js replaces it."""
    rows = []
    for v in venues:
        subs = sorted((e for e in v["events"] if e["type"] in ("abstract", "paper") and e["at"] > now),
                      key=lambda e: e["at"])
        conf = next((e for e in sorted((e for e in v["events"] if e["type"] == "conference"),
                                       key=lambda e: e["start"]) if e["end"] >= now.date()), None)
        parts = []
        for e in subs[:2]:
            label = f"{e['round']} {PHASE_LABELS[e['type']].lower()}" if e["round"] else PHASE_LABELS[e["type"]].lower()
            est = " (estimated)" if e["estimated"] else ""
            parts.append(f"{label} {e['at']:%b} {e['at'].day}, {e['at'].year} {e['tz']}{est}")
        if v["rolling"]:
            parts.append(v["rolling"]["label"].lower())
        if conf:
            where = f", {conf['location']}" if conf["location"] else ""
            parts.append(f"conference {_fmt_range(conf['start'], conf['end'])}{where}{' (estimated)' if conf['estimated'] else ''}")
        year = subs[0]["edition"] if subs else (conf["edition"] if conf else v["editions"][-1]["year"])
        rank = f"{v['rank']}, " if v["rank"] in BADGE_RANKS else ""
        rows.append((subs[0]["at"] if subs else now + dt.timedelta(days=4000),
                     f"<li><a href=\"{v['id']}/\">{v['name']} {year}</a> ({rank}{v['area_label']}): "
                     f"{'; '.join(parts) or 'dates not announced'}.</li>"))
    items = "\n".join(html for _, html in sorted(rows, key=lambda r: r[0]))
    return ('<noscript><p>This page uses JavaScript for the timeline and the countdowns. '
            'The dates below are the same data.</p></noscript>\n'
            f'<ul class="static-list">\n{items}\n</ul>')


# ------------------------------------------------------ conference pages
# One page per conference, at <id>/, with every date as plain text. People search for
# "CVPR 2027 deadline", and these pages give search engines (and Claude's web search) a
# page that answers exactly that.

PAGE_PHASES = {"abstract": "Abstract deadline", "paper": "Paper deadline", "rebuttal": "Rebuttal",
               "commitment": "ARR commitment deadline", "notification": "Notification",
               "camera_ready": "Camera-ready deadline", "conference": "Conference"}
# the shapes of the home page's timeline: as the icon of a row (the legend's swatches) and as a mark on a card's strip
PAGE_ICONS = {"abstract": "dia hollow", "paper": "dia", "rebuttal": "bar reb", "commitment": "ring",
              "notification": "dot", "camera_ready": "sq", "conference": "bar conf"}
PAGE_MARKS = {"abstract": "sub hollow", "paper": "sub", "commitment": "commit", "notification": "notif",
              "camera_ready": "camera"}
ACTIONABLE = ("abstract", "paper", "rebuttal", "commitment", "camera_ready")  # the author has to act: these get warning colours
FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">\n'
         '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
         '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@600;700;800'
         '&family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500;600&display=swap">')
GOATCOUNTER = '<script data-goatcounter="https://ml-deadlines.goatcounter.com/count" async src="https://gc.zgo.at/count.js"></script>'
NEW_TAB = 'target="_blank" rel="noopener"'
ARROW = '<span aria-hidden="true">↗</span>'


def _span(e: dict) -> tuple[dt.datetime, dt.datetime]:
    """When an event starts and ends. A deadline is one moment; a range runs to the end of its last day."""
    if "at" in e:
        return e["at"], e["at"]
    return (dt.datetime.combine(e["start"], dt.time(), dt.timezone.utc),
            dt.datetime.combine(e["end"], dt.time(23, 59, 59), dt.timezone.utc))


def _when(e: dict) -> str:
    """An event's date as one line of text."""
    if "at" in e:
        at = e["at"]
        return f"{at:%a}, {at:%b} {at.day}, {at.year}, {at:%H:%M} {e['tz']}"
    return _fmt_range(e["start"], e["end"])


def _page_editions(v: dict, now: dt.datetime) -> list[dict]:
    """The editions a page shows: those not over yet (the next one is often an estimate)."""
    today = now.date()
    def upcoming(ed):
        if ed["end"]:
            return ed["end"] >= today
        return any(e["edition"] == ed["year"] and "at" in e and e["at"] > now for e in v["events"])
    return sorted((ed for ed in v["editions"] if upcoming(ed)), key=lambda ed: ed["year"]) or [v["editions"][-1]]


def _card_edition(v: dict, now: dt.datetime) -> dict | None:
    """The edition drawn on the page's link preview image (scripts/og_images.py): the first one the page
    shows that has dates to draw on a strip. None when there is none (VLDB), so the page uses site/og.png."""
    for ed in _page_editions(v, now):
        if any(e["edition"] == ed["year"] and e["type"] != "conference" for e in v["events"]):
            return ed
    return None


def _date_row(e: dict, now: dt.datetime, note: str = "", est: bool = False) -> str:
    """One line of a dates table: the phase with its timeline shape, the date, and how far away it is.
    page.js fills in the last cell in the reader's browser, so a page never shows a stale count."""
    t0, t1 = _span(e)
    past = t1 < now
    # an estimated date starts with a tilde, as on the home page, and has no weekday: it is last year's
    # date moved forward, so only the day and the time of day are likely to hold
    est_mark = "~" if e["estimated"] else ""
    if "at" in e:
        at = e["at"]
        day = f"{at:%b} {at.day}, {at.year}" if e["estimated"] else f"{at:%a}, {at:%b} {at.day}, {at.year}"
        date = f'{est_mark}{day} <span class="tm">{at:%H:%M} {h(e["tz"])}</span>'
    else:
        date = est_mark + h(_fmt_range(e["start"], e["end"]))
    state = "passed" if past else "under way" if t0 <= now else ""
    icon = PAGE_ICONS[e["type"]] + (" est" if e["estimated"] else "")
    row = '<tr class="past">' if past else "<tr>"
    mark = ' <span class="est">estimated</span>' if est else ""
    act = " data-act" if e["type"] in ACTIONABLE else ""
    act += " data-est" if e["estimated"] else ""
    return (f'{row}<th><span class="ic"><i class="sw {icon}"></i></span>{PAGE_PHASES[e["type"]]}{mark}</th>'
            f'<td>{date}{note}</td><td class="left" data-t="{ms(t0)}" data-e="{ms(t1)}"{act}>{state}</td></tr>')


def _mini_timeline(v: dict, ed: dict, events: list[dict], now: dt.datetime, from_today: bool = True) -> str:
    """An edition's dates drawn as on the home page's timeline, with the same shapes: whole months,
    from the month of the first date (usually the abstract deadline) to the month of the conference.
    When the first date is still to come, the strip starts with the current month instead, so it shows
    how far away the deadline is; from_today=False leaves today out (the link preview images).
    Every month has a label. The table below it is the text version, so the strip is hidden from screen readers."""
    if not any(e["type"] != "conference" for e in events):
        return ""
    first, last = min(_span(e)[0] for e in events), max(_span(e)[1] for e in events)
    if from_today and now < first:
        first = now
    # months are counted in each date's own time zone, so a strip starts with the month its first deadline names
    count = (last.year - first.year) * 12 + last.month - first.month + 1
    def month(k):  # the first day of the month k months after the month of the first date
        y, m = divmod(first.year * 12 + first.month - 1 + k, 12)
        return dt.datetime(y, m + 1, 1, tzinfo=dt.timezone.utc)
    months = [month(k) for k in range(count)]
    a, b = months[0], month(count)
    pct = lambda t: (t - a) / (b - a) * 100

    labels, lines = [], []
    for i, d in enumerate(months):
        x, name, jan = pct(d), f"{d:%b}", d.month == 1
        if i:
            lines.append(f'<i class="ln" style="left:{x:.2f}%"></i>')
        # style.css shows the form that fits: "Jul 2026", "Jul" with the year in January's place, or "J"
        yr = f'<span class="yr">{d.year}</span>' if jan or not i else ""
        labels.append(f'<span class="mo{" jan" if jan else ""}" style="left:{x:.2f}%">'
                      f'<span class="m">{name[0]}<span class="r">{name[1:]}</span> </span>{yr}</span>')

    cls = lambda e: (" est" if e["estimated"] else "") + (" past" if _span(e)[1] < now else "")
    def at(x):  # a mark in the first or last days of the strip is drawn whole, 9px inside the edge
        return f"max({x:.2f}%, 9px)" if x < 4 else f"min({x:.2f}%, calc(100% - 9px))" if x > 96 else f"{x:.2f}%"
    def band(kind, e, t0, t1, tip):
        return (f'<span class="band {kind}{cls(e)}" style="left:{pct(t0):.2f}%;width:{pct(t1) - pct(t0):.2f}%" '
                f'title="{h(tip)}"></span>')
    marks = []
    for p in (e for e in events if e["type"] == "paper"):
        n = min((q for q in events if q["type"] == "notification" and q["round"] == p["round"] and q["at"] > p["at"]),
                key=lambda q: q["at"], default=None)
        if n:
            end = n["at"]
            marks.append(band("review", n, p["at"], end, f"Under review until {end:%b} {end.day}, {end.year}"))
    for e in events:
        t0, t1 = _span(e)
        rnd = f" ({e['round']})" if e["round"] else ""
        est = " (estimated)" if e["estimated"] else ""
        if e["type"] == "conference":
            where = f", {e['location']}" if e["location"] else ""
            marks.append(band("conf", e, t0, t1, f"{v['name']} {ed['year']}: {_when(e)}{where}{est}"))
        elif e["type"] == "rebuttal":
            marks.append(band("rebuttal", e, t0, t1, f"Rebuttal{rnd}: {_when(e)}{est}"))
        else:
            tip = f"{PAGE_PHASES[e['type']]}{rnd}: {_when(e)}{est}"
            marks.append(f'<span class="mk {PAGE_MARKS[e["type"]]}{cls(e)}" style="left:{at(pct(t0))}" title="{h(tip)}"></span>')

    today = ""
    if a <= now <= b:
        x = pct(now)
        side = " l" if x < 6 else " r" if x > 94 else ""
        today = f'<i class="now" style="left:{x:.2f}%"></i><span class="today{side}" style="left:{x:.2f}%">today</span>'
    return (f'<div class="mini{" long xl" if count > 18 else " long" if count > 12 else " mid" if count > 9 else ""}{" has-now" if today else ""}" aria-hidden="true">'
            f'<div class="mini-axis">{"".join(labels)}</div>{"".join(lines)}'
            f'<div class="track mini-track">{"".join(marks)}</div>{today}</div>\n')


def _edition_section(v: dict, ed: dict, now: dt.datetime) -> str:
    name = f"{v['name']} {ed['year']}"
    when = (("~" if ed["dates_estimated"] else "") + _fmt_range(ed["start"], ed["end"])) if ed["start"] else "Dates not announced"
    meta = f"{when} · {ed['location'] or 'location not announced'}" + (f" · {ed['format']}" if ed.get("format") else "")
    events = [e for e in v["events"] if e["edition"] == ed["year"]]
    conf = next((e for e in events if e["type"] == "conference"), None)
    phases = sorted((e for e in events if e["type"] != "conference"), key=lambda e: _span(e)[0])
    rounds = list(dict.fromkeys(e["round"] for e in phases))  # in the order of their first date

    def group(rnd) -> str:
        """The rows of one round. A named round (KDD's cycles, SIGMOD's rounds) gets a heading that
        carries its note; an unnamed one shows the note under the date of its paper deadline."""
        rows = [e for e in phases if e["round"] == rnd]
        est = rows[0]["estimated"] and not ed["estimated"]
        note = f'<span class="note">{h(rows[0]["note"])}</span>' if rows[0]["note"] else ""
        out = []
        if rnd:
            tag = ' <span class="est-tag">estimated</span>' if est else ""
            out.append(f'<tr class="rh"><th colspan="3">{h(rnd)}{tag}{note}</th></tr>')
        holder = next((e for e in rows if e["type"] == "paper"), rows[0])
        out += [_date_row(e, now, note if not rnd and e is holder else "", est and not rnd) for e in rows]
        return "\n".join(out)

    # with several rounds, those whose every date has passed fold away, so the page starts at what is still open
    done = [r for r in rounds if all(_span(e)[1] < now for e in phases if e["round"] == r)] if len(rounds) > 1 else []
    folded = ""
    if done:
        label = done[0] if len(done) == 1 else f"{done[0]} and {done[1]}" if len(done) == 2 else f"{done[0]} to {done[-1]}"
        folded = (f'<details class="pastr"><summary>{h(label)}: all dates passed</summary>\n<table class="dates"><tbody>\n'
                  + "\n".join(group(r) for r in done) + '\n</tbody></table>\n</details>\n')

    body = [group(r) for r in rounds if r not in done]
    if not phases and not v["rolling"]:  # a monthly venue's deadlines are in the section above
        body.append('<tr><th><span class="ic"></span>Deadlines</th><td>Not announced yet</td><td class="left"></td></tr>')
    if len(rounds) > 1 or (rounds and rounds[0]):
        body.append('<tr class="gap"><td colspan="3"></td></tr>')  # sets the conference apart from the last round
    body.append(_date_row(conf, now, "", conf["estimated"] and not ed["estimated"]) if conf else
                '<tr><th><span class="ic"><i class="sw bar conf"></i></span>Conference</th><td>Dates not announced</td><td class="left"></td></tr>')

    if ed["estimated"]:
        base = ed.get("based_on") or ed["year"] - 1
        gap = ed["year"] - base
        src = (f"Not announced yet. These dates are estimated from {h(v['name'])} {base}, shifted forward by "
               f"{'a year' if gap == 1 else f'{gap} years'}, and will be replaced by the official ones.")
        site, site_name = v["url"], v["name"]
    else:
        src = (f"The dates marked estimated are those of {h(v['name'])} {ed.get('based_on') or ed['year'] - 1}, shifted forward."
               if any(e["estimated"] for e in events) else "")
        if ed.get("notes"):
            src = f"{src} {h(ed['notes'])}".strip()
        site, site_name = (ed["url"], name) if ed["url"] else (v["url"], v["name"])
    links = f'<a class="lnk" href="{h(site)}" {NEW_TAB}>{h(site_name)} website {ARROW}</a>'
    if ed.get("cfp_url") and ed["cfp_url"] != site:
        links += f'<a class="lnk" href="{h(ed["cfp_url"])}" {NEW_TAB}>Call for papers {ARROW}</a>'

    tag = ' <span class="est-tag">estimated</span>' if ed["estimated"] else ""
    return (f'<section class="ved" id="{ed["year"]}">\n'
            f'<div class="vedhead"><div><h2>{h(name)}{tag}</h2>\n<p class="meta">{h(meta)}</p></div>\n'
            f'<p class="vlinks">{links}</p></div>\n'
            f'{_mini_timeline(v, ed, events, now)}{folded}'
            '<table class="dates"><tbody>\n' + "\n".join(body) + '\n</tbody></table>\n' + (f'<p class="src">{src}</p>\n' if src else "") + '</section>')


def _rolling_section(v: dict, now: dt.datetime) -> str:
    """Monthly venues (VLDB) have a deadline rule instead of rounds."""
    r = v["rolling"]
    dates = [d for d in r["dates"] if d > now][:6]
    rows = "\n".join(f'<tr><th><span class="ic"><i class="sw dia"></i></span>Submission deadline</th>'
                     f'<td>{d:%a}, {d:%b} {d.day}, {d.year} <span class="tm">{d:%H:%M} {h(d.tzname())}</span></td>'
                     f'<td class="left" data-t="{ms(d)}" data-e="{ms(d)}" data-act></td></tr>' for d in dates)
    note = f'<p class="src">{h(r["note"])}</p>' if r.get("note") else ""
    return (f'<section class="ved">\n<div class="vedhead"><div><h2>Rolling submissions</h2>\n<p class="meta">{h(r["label"])}</p></div></div>\n'
            f'<table class="dates"><tbody>\n{rows}\n</tbody></table>\n{note}\n</section>')


def _description(v: dict, eds: list[dict], now: dt.datetime) -> str:
    """The text under the page's title in search results. Google shows about 155 characters, so it
    starts with what people search for, each date with its label: the next submission deadline (with
    the abstract deadline before it and the notification after it) and the next conference. When the
    deadline is only an estimate, the official conference dates come first."""
    shown = {ed["year"] for ed in eds}
    def day(t, year=True):
        return f"{t:%b} {t.day}" + (f", {t.year}" if year else "")
    def upcoming(kinds, ed=None, rnd=None, after=now):
        return min((e for e in v["events"] if e["edition"] in shown and e["type"] in kinds and "at" in e and e["at"] > after
                    and (ed is None or e["edition"] == ed) and (rnd is None or e["round"] == rnd)),
                   key=lambda e: e["at"], default=None)

    deadline = ""
    monthly = bool(v["rolling"]) and "rounds" not in v["rolling"]
    sub = None if monthly else upcoming(("paper", "commitment"))
    if monthly:
        nxt = next((d for d in v["rolling"]["dates"] if d > now), None)
        if nxt:
            deadline = f"{v['name']} takes submissions every month, next deadline {day(nxt)}"
    elif sub:
        t, kind = sub["at"], "paper deadline" if sub["type"] == "paper" else "ARR commitment deadline"
        name = f"{v['name']} {sub['edition']}" + (f", {sub['round'].lower()}" if sub["round"] else "")
        if sub["estimated"]:
            deadline = f"{name} {kind}: around {day(t)}, estimated from last year"
        else:
            abstract = upcoming(("abstract",), sub["edition"], sub["round"]) if sub["type"] == "paper" else None
            if abstract and abstract["at"] < t and not abstract["estimated"]:
                deadline = f"{name}: abstract {day(abstract['at'], abstract['at'].year != t.year)}, {kind} {day(t)} ({sub['tz']})"
            else:
                deadline = f"{name} {kind}: {day(t)} ({sub['tz']})"
            notif = upcoming(("notification",), sub["edition"], sub["round"], after=t)
            if notif and not notif["estimated"]:
                deadline += f", notification {day(notif['at'], notif['at'].year != t.year)}"

    conference = ""
    conf = next((ed for ed in eds if ed["start"] and ed["end"] >= now.date()), None)
    where = f" in {conf['location']}" if conf and conf["location"] else ""
    official_first = conf and not conf["dates_estimated"] and sub and sub["estimated"]
    if conf:
        # "Conference ..." only right after a deadline of the same edition, which already names it
        same = sub and sub["edition"] == conf["year"] and not monthly and not official_first
        lead = "Conference" if same else f"{v['name']} {conf['year']} takes place"
        conference = f"{lead} {_fmt_range(conf['start'], conf['end'])}{where}" + (" (estimated)" if conf["dates_estimated"] else "")

    bits = [b for b in ((conference, deadline) if official_first else (deadline, conference)) if b]
    if not bits:
        years = " and ".join(str(ed["year"]) for ed in eds[:2])
        bits = [f"{v['name']} {years}: dates not announced yet"]
    return ". ".join(bits) + f". From the official {v['name']} pages."


def venue_page(v: dict, venues: list[dict], now: dt.datetime, tags: dict) -> str:
    eds = _page_editions(v, now)
    years = " and ".join(str(ed["year"]) for ed in eds[:2])
    url = f"{SITE_URL}{v['id']}/"
    title = f"{v['name']} {years} deadlines and dates | ML Deadlines"

    desc = _description(v, eds, now)

    sections = [_edition_section(v, ed, now) for ed in eds]
    if v["rolling"] and "rounds" not in v["rolling"]:  # a monthly venue's deadlines come first
        sections.insert(0, _rolling_section(v, now))

    ics = f"{SITE_URL}ics/{v['id']}.ics"
    webcal = "webcal:" + ics.split(":", 1)[1]
    cal = (f'<section class="vsec">\n<h2>Add {h(v["name"])} to your calendar</h2>\n<p class="vbtns">'
           f'<a class="lnk" href="https://calendar.google.com/calendar/r?cid={urllib.parse.quote(webcal, safe="")}" {NEW_TAB}>Google Calendar</a>'
           f'<a class="lnk" href="{h(webcal)}">Apple Calendar or Outlook</a>'
           f'<a class="lnk" href="{h(ics)}" download>Download .ics</a></p>\n'
           '<p class="small">A subscription updates itself when dates change or are announced.</p>\n</section>')
    others = [o for o in venues if o["area"] == v["area"] and o["id"] != v["id"]]
    home = f'<p><a class="btn" href="../">All conferences on one timeline <span aria-hidden="true">→</span></a></p>'
    related = (f'<section class="vsec">\n<h2>Other {h(v["area_label"])} conferences</h2>\n<p class="vbtns">'
               + "".join(f'<a class="lnk" href="../{o["id"]}/">{h(o["name"])}</a>' for o in others) + f'</p>\n{home}\n</section>'
               ) if others else f'<section class="vsec">\n<h2>More conferences</h2>\n{home}\n</section>'

    # schema.org events for announced editions with a known place, which search engines can read
    card = _card_edition(v, now)
    image = f"{SITE_URL}og/{v['id']}.png" if card else f"{SITE_URL}og.png"
    ld = []
    for ed in eds:
        if ed["dates_estimated"] or not ed["start"] or not ed["location"]:
            continue
        item = {"@context": "https://schema.org", "@type": "Event", "name": f"{v['name']} {ed['year']}",
                "description": f"{v['full_name']} {ed['year']}", "startDate": ed["start"].isoformat(),
                "endDate": ed["end"].isoformat(), "eventStatus": "https://schema.org/EventScheduled",
                "location": {"@type": "Place", "name": ed["city"] or ed["location"], "address": ed["location"]}}
        if ed.get("url"):
            item["url"] = ed["url"]
        mode = {"in-person": "Offline", "hybrid": "Mixed", "virtual": "Online"}.get(ed.get("format") or "")
        if mode:
            item["eventAttendanceMode"] = f"https://schema.org/{mode}EventAttendanceMode"
        if card:
            item["image"] = [image]
        ld.append(item)
    ld_html = (f'<script type="application/ld+json">{json.dumps(ld if len(ld) > 1 else ld[0]).replace("</", "<\\/")}</script>\n'
               if ld else "")

    # one title with the short name and the subject of the conference: "NeurIPS: Neural Information Processing
    # Systems". The words up to "Conference on" are dropped ("IEEE/CVF International Conference on");
    # names without such words stay whole ("BMVC: British Machine Vision Conference")
    subject = re.sub(r"^.*?\b(Conference on|Conference of the|Meeting of the) ", "", v["full_name"], count=1)
    heading = f"{v['name']}: {subject}"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{h(title)}</title>
<meta name="description" content="{h(desc)}">
<link rel="canonical" href="{url}">
<link rel="icon" href="../favicon.svg" type="image/svg+xml">
<meta property="og:type" content="website">
<meta property="og:site_name" content="ML Deadlines">
<meta property="og:title" content="{h(v['name'])} {years} deadlines and dates">
<meta property="og:description" content="{h(desc)}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{image}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
{FONTS}
<link rel="stylesheet" href="../style.css?v={tags['style.css']}">
{ld_html}</head>
<body>
<div class="wrap vpage">
<nav class="vnav" aria-label="ML Deadlines">
<a class="back" href="../"><span aria-hidden="true">←</span> All conferences</a>
<a class="brand" href="../">ML Deadlines</a>
</nav>
<header class="vhead">
<h1>{h(heading)}</h1>
</header>
{chr(10).join(sections)}
<div class="vgrid">
{cal}
{related}
</div>
<footer><span>Every date comes from the conference's official page. Data updated {now:%b} {now.day}, {now.year}.</span>
<a href="{REPO_URL}/issues/new?template=update-dates.yml">Report a wrong date</a>
<a href="{REPO_URL}">Source on GitHub</a></footer>
</div>
<script src="../page.js?v={tags['page.js']}"></script>
{GOATCOUNTER}
</body>
</html>
"""


def conference_nav(venues: list[dict]) -> str:
    """Links to every conference page, at the bottom of the home page."""
    links = " ".join(f'<a href="{v["id"]}/">{h(v["name"])}</a>' for v in sorted(venues, key=lambda v: v["name"].lower()))
    return f'<nav class="confnav" aria-label="Conference pages"><span>Conference pages:</span> {links}</nav>'


# -------------------------------------------------------------------- ics

def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """RFC 5545: lines longer than 75 octets continue with a leading space."""
    raw = line.encode()
    if len(raw) <= 75:
        return line
    parts, cur = [], b""
    for ch in line:
        b = ch.encode()
        if len(cur) + len(b) > (75 if not parts else 74):
            parts.append(cur.decode())
            cur = b""
        cur += b
    parts.append(cur.decode())
    return "\r\n ".join(parts)


def _utc(when: dt.datetime) -> str:
    return when.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def ics_events(v: dict, stamp: str) -> list[list[str]]:
    eds = {e["year"]: e for e in v["editions"]}
    out = []
    for e in v["events"]:
        ed = eds[e["edition"]]
        est = " (estimated)" if e["estimated"] else ""
        rnd = f" {e['round']}" if e["round"] else ""
        name = f"{v['name']} {e['edition']}"
        uid = f"{v['id']}-{e['edition']}-{(e['round'] or 'main').lower().replace(' ', '-')}-{e['type']}@ml-deadlines"
        desc = [v["full_name"]]
        if e["estimated"]:
            base = ed.get("based_on") or e["edition"] - 1
            desc.append(f"Estimated from the {base} dates. Not announced yet.")
        if ed.get("url"):
            desc.append(ed["url"])
        lines = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}"]
        if "at" in e:
            lines += [f"DTSTART:{_utc(e['at'] - dt.timedelta(minutes=30))}", f"DTEND:{_utc(e['at'])}",
                      f"SUMMARY:{_esc(f'{name}{rnd} {PHASE_LABELS[e['type']].lower()} deadline{est}')}"]
            desc.insert(1, f"Deadline: {e['at']:%Y-%m-%d %H:%M} {e['tz']}")
        else:
            end = e["end"] + dt.timedelta(days=1)  # DTEND is exclusive for all-day events
            lines += [f"DTSTART;VALUE=DATE:{e['start']:%Y%m%d}", f"DTEND;VALUE=DATE:{end:%Y%m%d}",
                      "TRANSP:TRANSPARENT"]
            if e["type"] == "conference":
                lines.append(f"SUMMARY:{_esc(f'{name}{est}')}")
                if e.get("location"):
                    lines.append(f"LOCATION:{_esc(e['location'])}")
            else:
                lines.append(f"SUMMARY:{_esc(f'{name}{rnd} rebuttal period{est}')}")
        if ed.get("url"):
            lines.append(f"URL:{ed['url']}")
        lines += [f"DESCRIPTION:{_esc(chr(10).join(desc))}", "END:VEVENT"]
        out.append(lines)
    return out


def ics_calendar(name: str, events: list[list[str]]) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ml-deadlines//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_esc(name)}", "X-PUBLISHED-TTL:PT12H",
             "REFRESH-INTERVAL;VALUE=DURATION:PT12H"]
    for ev in events:
        lines += ev
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


# ------------------------------------------------------------------ build

def build(now: dt.datetime) -> int:
    raw, errors = load_all()
    if errors:
        print("Data errors:\n  " + "\n  ".join(errors), file=sys.stderr)
        return 1
    venues = [resolve(v, now) for v in raw]
    data = to_json(venues, now)

    if DIST.exists():
        shutil.rmtree(DIST)
    (DIST / "ics").mkdir(parents=True)
    (DIST / "data.json").write_text(json.dumps(data, separators=(",", ":")))

    stamp = _utc(now)
    everything = []
    for v in venues:
        evs = ics_events(v, stamp)
        everything += evs
        (DIST / "ics" / f"{v['id']}.ics").write_text(ics_calendar(f"{v['name']} deadlines", evs), newline="")
    (DIST / "ics" / "all.ics").write_text(ics_calendar("ML conference deadlines", everything), newline="")

    page = (SITE_DIR / "index.html").read_text()
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    page = page.replace("/*__DATA__*/null", blob)
    page = page.replace('<main id="view"></main>', f'<main id="view">\n{static_html(venues, now)}\n</main>')
    page = page.replace('<nav id="confnav"></nav>', conference_nav(venues))
    # version tags make browsers fetch changed assets instead of a cached copy
    tags = {asset: hashlib.sha1((SITE_DIR / asset).read_bytes()).hexdigest()[:8] for asset in ("style.css", "app.js", "page.js")}
    for asset in ("style.css", "app.js"):
        page = page.replace(f'"{asset}"', f'"{asset}?v={tags[asset]}"')
    (DIST / "index.html").write_text(page)
    for v in venues:
        (DIST / v["id"]).mkdir()
        (DIST / v["id"] / "index.html").write_text(venue_page(v, venues, now, tags))
    for asset in ("style.css", "app.js", "page.js", "favicon.svg", "og.png"):
        shutil.copy(SITE_DIR / asset, DIST / asset)
    (DIST / ".nojekyll").write_text("")
    (DIST / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{SITE_URL}</loc><lastmod>{now:%Y-%m-%d}</lastmod></url>\n"
        + "".join(f"  <url><loc>{SITE_URL}{v['id']}/</loc><lastmod>{now:%Y-%m-%d}</lastmod></url>\n" for v in venues)
        + "</urlset>\n")

    n_est = sum(1 for v in venues for e in v["editions"] if e["estimated"])
    print(f"Built {len(venues)} venues ({n_est} estimated editions) and their pages into {DIST.relative_to(ROOT)}/")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="validate the data only")
    ap.add_argument("--serve", action="store_true", help="serve dist/ on localhost after building")
    ap.add_argument("--lan", action="store_true", help="with --serve: listen on the local network, not only localhost")
    ap.add_argument("--today", help="pretend it is this date (YYYY-MM-DD), for testing")
    args = ap.parse_args()

    now = dt.datetime.now(dt.timezone.utc)
    if args.today:
        now = dt.datetime.combine(dt.date.fromisoformat(args.today), dt.time(12), dt.timezone.utc)
    if args.check:
        _, errors = load_all()
        if errors:
            print("Data errors:\n  " + "\n  ".join(errors), file=sys.stderr)
            return 1
        print("Data is valid.")
        return 0
    code = build(now)
    if code == 0 and args.serve:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(DIST))
        host = "0.0.0.0" if args.lan else "127.0.0.1"
        print(f"Serving on http://{'<this computer IP>' if args.lan else 'localhost'}:8000 (Ctrl+C to stop)")
        http.server.ThreadingHTTPServer((host, 8000), handler).serve_forever()
    return code


if __name__ == "__main__":
    sys.exit(main())
