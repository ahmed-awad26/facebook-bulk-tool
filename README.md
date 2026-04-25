# FB Bulk Downloader for Termux

A Termux-ready bulk Facebook video downloader with a curses TUI, duplicate prevention, and a reusable local archive/index.

## Features

- Bulk download Facebook video/reel/watch links
- TUI menu inside Termux
- Prevents duplicates using **three layers**:
  1. `data/archive.txt` via `yt-dlp --download-archive`
  2. filename scan by `[video_id]`
  3. local database `data/index.db`
- Writes `.info.json` next to downloaded videos
- Maintains `data/index.csv` and `data/index.db`
- Keeps failed links in `data/failed.txt`
- Supports optional `cookies.txt` for restricted/private/login-required Facebook URLs
- Rescan mode to rebuild the index from existing files

## Important limitation

No downloader can force **all** other download tools to detect existing videos automatically.

This project uses the most compatible layout possible:
- video filename contains `[video_id]`
- `.info.json` metadata file
- `index.csv` and `index.db`

That means any other workflow or script that checks filenames or metadata can avoid re-downloading.

## Install

```bash
cd ~/facebook_bulk_termux_tool
bash install.sh
```

## Run

```bash
cd ~/facebook_bulk_termux_tool
bash start.sh
```

## CLI commands

```bash
python app/fb_bulk_tool.py add "https://www.facebook.com/..."
python app/fb_bulk_tool.py import /sdcard/Download/fb_links.txt
python app/fb_bulk_tool.py run
python app/fb_bulk_tool.py retry
python app/fb_bulk_tool.py rescan
python app/fb_bulk_tool.py search keyword
python app/fb_bulk_tool.py status
```

## Project layout

```text
facebook_bulk_termux_tool/
├── app/
│   └── fb_bulk_tool.py
├── downloads/
├── data/
│   ├── archive.txt
│   ├── config.json
│   ├── failed.txt
│   ├── index.csv
│   ├── index.db
│   ├── links.txt
│   └── logs/
│       └── run.log
├── install.sh
├── start.sh
└── README.md
```

## Cookies note

Some Facebook URLs are not downloadable without authentication. In that case:
1. export cookies to a `cookies.txt` file
2. open **Settings** in the TUI
3. set the full path to `cookies.txt`

## Recommended Termux storage access

```bash
termux-setup-storage
```

## Current backend

- `yt-dlp`
- `ffmpeg`
- Python standard library (`curses`, `sqlite3`, etc.)
