# ML Deadlines

Submission deadlines, review phases, dates and locations of the main A*/A conferences (ICORE 2026) in machine learning, AI, NLP, computer vision, robotics, fairness, data mining, information retrieval and databases.

**Site:** https://ambress92.github.io/ml-deadlines/

- **Timeline view.** Every venue on one 12-month axis starting today: abstract and paper deadlines, review period, rebuttal, ARR commitment, notification, camera-ready and the conference itself.
- **List view.** Live countdowns in your local time, with the official time (usually AoE) next to each one.
- **Your conferences.** Pick whole areas or single conferences in the menu at the top. Your browser remembers the choice, and "Copy link to this choice" gives a link that opens the site with it, on another device or for a colleague.
- **Calendar sync.** Subscribe to the venues you care about in Google Calendar, Apple Calendar or Outlook. Subscribed calendars update when dates change.
- **Estimated dates.** When a venue has not announced its next edition yet, the site shows last year's dates shifted forward, clearly marked as estimated.
- **Rolling deadlines.** Venues with frequent deadlines, VLDB (monthly) and SIGMOD (four rounds a year), appear in a separate strip, so they do not always sit at the top of the list.

Every date comes from the official conference website, which each conference's page links to, together with the date it was last checked.

## Use it in Claude

The same data is available to Claude through a connector, so Claude can answer questions such as "When is the CVPR 2027 deadline?" with the official dates. Setup, tools and privacy are in [connector/README.md](connector/README.md).

## Venues

| Area | Venues |
|---|---|
| Core ML | NeurIPS, ICML, ICLR, AISTATS, UAI, COLT |
| General AI | AAAI, IJCAI, ECAI, AAMAS |
| CV | CVPR, ICCV, ECCV, WACV, BMVC, MICCAI |
| NLP | ACL, EMNLP, NAACL, COLM |
| Data mining & IR | KDD, ICDM, WSDM, SIGIR, WWW, CIKM, ECML-PKDD |
| Databases | SIGMOD, ICDE, VLDB |
| Robotics | ICRA, IROS, CoRL, RSS |
| Fairness & ethics | FAccT, AIES, EAAMO |

Ranks come from ICORE 2026, the current edition of the CORE ranking. A few major venues are listed although ICORE 2026 does not rank them A* or A: COLM (first held in 2024), CoRL (listed as unranked), RSS (ranked A* by CORE in 2018, no longer listed), FAccT and EAAMO (not listed), and AIES (ranked C). They are shown without a rank badge.

## Contributing

- **A date is wrong or new dates are out:** open a [Report a wrong date](../../issues/new?template=update-dates.yml) issue with a link to the official page, or edit the venue's file in `data/venues/` and open a pull request.
- **A conference is missing:** open a [Suggest a conference](../../issues/new?template=add-conference.yml) issue. The site covers ICORE A* and A venues in the areas above.

The file format is described in [data/SCHEMA.md](data/SCHEMA.md). Pull requests are validated automatically.

## Running it locally

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/build.py --serve        # build and preview on http://localhost:8000
.venv/bin/python scripts/build.py --check        # validate the data only
.venv/bin/python scripts/new_venue.py --help     # start a file for a new venue
.venv/bin/python scripts/check_updates.py        # report official pages whose dates changed
```

The build is a single Python script with no framework. It writes a static page, a JSON file, one `.ics` calendar per venue and one plain page per venue (`dist/<id>/index.html`, for search engines) into `dist/`, which GitHub Actions deploys to GitHub Pages on every push and once a day.

## License

The code and the data are released under the [MIT License](LICENSE). Dates come from the conferences' official pages, which remain the authoritative source.
