# forum-arastirma — Forum & Reddit research tool

Collects every comment from the forum threads that match your keywords and merges them into **one clean file** you can hand to any AI tool or read yourself.

Sources: **Reddit**, **Hacker News**, **XenForo forums** (Technopat, Techolay, ShiftDelete…) and **DonanımHaber**. Windows desktop app with a local web panel; the UI is in Turkish.

![Overview](docs/1_genel.png)

## What it does

- **Search → threads → all comments → one file.** Each keyword is searched on the source itself, every matching thread is opened, all pages and comments are collected.
- **Cleans the data:** removes duplicate threads and comments, bot and deleted messages, filters by minimum comment count, date range and excluded words. Turkish-aware matching (`kanalları` ↔ `kanal`, `ı/i` folding).
- **Four outputs per run:** Markdown (split into parts for large runs, with a token estimate), Word with a comment tree, a single-file HTML report with charts and searchable topic list, and a short read-me.
- **Shared links section:** YouTube channels, sites and accounts recommended in comments, ranked by how many different people shared them.
- **Follow mode:** watches sources in the background (Windows Task Scheduler) and writes only the new threads and comments since the last scan.
- **Polite and resilient:** reads `robots.txt` (with `*` and `$` patterns), waits between requests, retries on 429/busy, can stop and resume where it left off, tells "no internet" from "site down".
- **Usernames masked** by default (`Kullanıcı 1, 2…`).

| New research | Report | Follow mode |
|---|---|---|
| ![](docs/2_yeni.png) | ![](docs/3_rapor.png) | ![](docs/4_takip.png) |

## Run

Python 3.13, Windows 10/11.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python arastirma_araci.py                 # opens the panel in the browser
.venv\Scripts\python arastirma_araci.py --hepsi --sessiz  # run all active research from ayarlar.yaml
```

Settings live in `ayarlar.yaml` (the panel edits it for you). Build a standalone `.exe` with `python araclar\paketle.py` (PyInstaller).

## Stack

Python · requests · BeautifulSoup · RapidFuzz · Jinja2 · python-docx · PyYAML · PyInstaller

## Structure

```
arastirma_araci.py     entry point (panel or CLI)
arastirma/reddit.py    Reddit source        arastirma/hackernews.py   Hacker News source
arastirma/xenforo.py   XenForo forums       arastirma/donanimhaber.py DonanımHaber
arastirma/filtre.py    matching, scoring    arastirma/isle.py         dedupe, cleanup
arastirma/cikti_*.py   md / docx / html     arastirma/takip.py        follow mode
arastirma/panel.py     local web panel      arastirma/robots.py       robots.txt rules
araclar/               packaging and user-guide builder
```

Detailed notes in Turkish: [README.tr.md](README.tr.md)

## License

MIT
