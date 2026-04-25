#!/usr/bin/env python3
import csv
import curses
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import textwrap
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

APP_NAME = "FB Bulk Downloader"
VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DOWNLOAD_DIR = ROOT / "downloads"
LOG_DIR = DATA_DIR / "logs"
CONFIG_FILE = DATA_DIR / "config.json"
LINKS_FILE = DATA_DIR / "links.txt"
FAILED_FILE = DATA_DIR / "failed.txt"
ARCHIVE_FILE = DATA_DIR / "archive.txt"
CSV_INDEX = DATA_DIR / "index.csv"
DB_FILE = DATA_DIR / "index.db"
RUN_LOG = LOG_DIR / "run.log"

DEFAULT_CONFIG = {
    "download_dir": str(DOWNLOAD_DIR),
    "cookies_file": "",
    "default_format": "bv*+ba/b",
    "write_thumbnail": True,
    "write_info_json": True,
    "merge_output_format": "mp4",
    "restrict_filenames": False,
    "facebook_only": True,
}


def ensure_dirs():
    for p in [DATA_DIR, DOWNLOAD_DIR, LOG_DIR]:
        p.mkdir(parents=True, exist_ok=True)
    for f in [LINKS_FILE, FAILED_FILE, ARCHIVE_FILE, RUN_LOG]:
        f.touch(exist_ok=True)
    if not CONFIG_FILE.exists():
        CONFIG_FILE.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
    init_db()
    ensure_csv_header()


def resolve_path_value(path_str: str) -> str:
    p = Path(path_str).expanduser()
    if not p.is_absolute():
        p = (ROOT / path_str).resolve()
    return str(p)

def load_config():
    ensure_dirs()
    try:
        cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        cfg = DEFAULT_CONFIG.copy()
        save_config(cfg)
    changed = False
    for k, v in DEFAULT_CONFIG.items():
        if k not in cfg:
            cfg[k] = v
            changed = True
    if changed:
        save_config(cfg)
    cfg["download_dir"] = resolve_path_value(cfg.get("download_dir", str(DOWNLOAD_DIR)))
    if cfg.get("cookies_file"):
        cfg["cookies_file"] = resolve_path_value(cfg["cookies_file"])
    return cfg


def save_config(cfg):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def init_db():
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS videos (
            id TEXT PRIMARY KEY,
            extractor TEXT,
            webpage_url TEXT,
            title TEXT,
            uploader TEXT,
            upload_date TEXT,
            filepath TEXT,
            downloaded_at TEXT,
            file_exists INTEGER DEFAULT 1
        )
        """
    )
    con.commit()
    con.close()


def ensure_csv_header():
    if not CSV_INDEX.exists() or CSV_INDEX.stat().st_size == 0:
        with CSV_INDEX.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                "video_id", "extractor", "webpage_url", "title", "uploader",
                "upload_date", "filepath", "downloaded_at"
            ])


def log(msg: str):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with RUN_LOG.open("a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {msg}\n")


def shell_run(cmd, cwd=None, capture=True):
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=capture)


def command_exists(name: str) -> bool:
    return subprocess.run(["sh", "-c", f"command -v {shlex.quote(name)} >/dev/null 2>&1"]).returncode == 0


def parse_video_id_from_path(path: Path) -> Optional[str]:
    m = re.search(r"\[([^\[\]]+)\]\.[^.]+$", path.name)
    return m.group(1).strip() if m else None


def add_link(url: str):
    url = url.strip()
    if not url:
        return False, "Empty URL"
    current = LINKS_FILE.read_text(encoding="utf-8").splitlines()
    if url in [x.strip() for x in current]:
        return False, "URL already queued"
    with LINKS_FILE.open("a", encoding="utf-8") as f:
        f.write(url + "\n")
    return True, "URL added"


def import_links_from_file(path: str):
    p = Path(path).expanduser()
    if not p.exists():
        return 0, 0, f"File not found: {p}"
    added = 0
    skipped = 0
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        ok, _ = add_link(line)
        if ok:
            added += 1
        else:
            skipped += 1
    return added, skipped, "Done"


def queued_links():
    return [x.strip() for x in LINKS_FILE.read_text(encoding="utf-8", errors="ignore").splitlines() if x.strip() and not x.strip().startswith("#")]


def count_failed():
    return len([x for x in FAILED_FILE.read_text(encoding="utf-8", errors="ignore").splitlines() if x.strip()])


def get_db_count():
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("SELECT COUNT(*) FROM videos")
    n = cur.fetchone()[0]
    con.close()
    return n


def library_file_count(download_dir: Path):
    if not download_dir.exists():
        return 0
    return sum(1 for p in download_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"})


def upsert_video(meta: dict, filepath: str):
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute(
        """
        INSERT INTO videos (id, extractor, webpage_url, title, uploader, upload_date, filepath, downloaded_at, file_exists)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        ON CONFLICT(id) DO UPDATE SET
            extractor=excluded.extractor,
            webpage_url=excluded.webpage_url,
            title=excluded.title,
            uploader=excluded.uploader,
            upload_date=excluded.upload_date,
            filepath=excluded.filepath,
            downloaded_at=excluded.downloaded_at,
            file_exists=1
        """,
        (
            meta.get("id", ""),
            meta.get("extractor_key", ""),
            meta.get("webpage_url", ""),
            meta.get("title", ""),
            meta.get("uploader", ""),
            meta.get("upload_date", ""),
            filepath,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
    )
    con.commit()
    con.close()


def export_csv_from_db():
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("SELECT id, extractor, webpage_url, title, uploader, upload_date, filepath, downloaded_at FROM videos ORDER BY downloaded_at DESC")
    rows = cur.fetchall()
    con.close()
    ensure_csv_header()
    with CSV_INDEX.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "video_id", "extractor", "webpage_url", "title", "uploader",
            "upload_date", "filepath", "downloaded_at"
        ])
        writer.writerows(rows)


def find_existing_file_by_id(download_dir: Path, video_id: str) -> Optional[Path]:
    pattern = f"[{video_id}]"
    for p in download_dir.rglob("*"):
        if p.is_file() and pattern in p.name:
            return p
    return None


def search_db(keyword: str):
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    q = f"%{keyword}%"
    cur.execute(
        """
        SELECT id, title, uploader, filepath, downloaded_at
        FROM videos
        WHERE id LIKE ? OR title LIKE ? OR uploader LIKE ? OR webpage_url LIKE ?
        ORDER BY downloaded_at DESC LIMIT 50
        """,
        (q, q, q, q)
    )
    rows = cur.fetchall()
    con.close()
    return rows


def get_meta_json(url: str, cfg: dict):
    cmd = ["yt-dlp", "--skip-download", "--dump-single-json", "--no-warnings", "--", url]
    if cfg.get("cookies_file"):
        cmd[1:1] = ["--cookies", cfg["cookies_file"]]
    res = shell_run(cmd)
    if res.returncode != 0:
        return None, (res.stderr or res.stdout or "Metadata fetch failed").strip()
    try:
        return json.loads(res.stdout), ""
    except Exception as e:
        return None, f"JSON parse failed: {e}"


def build_ytdlp_download_cmd(url: str, cfg: dict):
    download_dir = Path(cfg["download_dir"]).expanduser()
    download_dir.mkdir(parents=True, exist_ok=True)
    outtmpl = str(download_dir / "%(uploader|UnknownUploader)s" / "%(title).150B [%(id)s].%(ext)s")
    cmd = [
        "yt-dlp",
        "--download-archive", str(ARCHIVE_FILE),
        "-P", str(download_dir),
        "-o", outtmpl,
        "-f", cfg.get("default_format", "bv*+ba/b"),
        "--continue",
        "--no-overwrites",
        "--embed-metadata",
        "--write-info-json",
        "--merge-output-format", cfg.get("merge_output_format", "mp4"),
        "--concurrent-fragments", "4",
    ]
    if cfg.get("restrict_filenames"):
        cmd.append("--restrict-filenames")
    if cfg.get("write_thumbnail"):
        cmd += ["--write-thumbnail"]
    if cfg.get("cookies_file"):
        cmd += ["--cookies", cfg["cookies_file"]]
    cmd += ["--", url]
    return cmd


def process_downloads(status_cb=None):
    cfg = load_config()
    download_dir = Path(cfg["download_dir"]).expanduser()
    download_dir.mkdir(parents=True, exist_ok=True)
    links = queued_links()
    if not links:
        return {"total": 0, "success": 0, "failed": 0, "messages": ["Queue is empty"]}

    remaining = []
    success = 0
    failed = 0
    messages = []

    for idx, url in enumerate(links, start=1):
        if status_cb:
            status_cb(f"[{idx}/{len(links)}] Checking metadata...\n{url}")
        log(f"Checking URL: {url}")

        meta, err = get_meta_json(url, cfg)
        if meta is None:
            failed += 1
            messages.append(f"META FAIL: {url} | {err}")
            with FAILED_FILE.open("a", encoding="utf-8") as f:
                f.write(url + "\n")
            continue

        vid = str(meta.get("id", "")).strip()
        if not vid:
            failed += 1
            messages.append(f"NO ID: {url}")
            with FAILED_FILE.open("a", encoding="utf-8") as f:
                f.write(url + "\n")
            continue

        existing = find_existing_file_by_id(download_dir, vid)
        if existing:
            upsert_video(meta, str(existing))
            export_csv_from_db()
            success += 1
            messages.append(f"SKIP EXISTING: {meta.get('title','Untitled')} [{vid}]")
            log(f"Skip existing: {url} -> {existing}")
            continue

        if status_cb:
            status_cb(f"[{idx}/{len(links)}] Downloading...\n{meta.get('title','Untitled')}\nID: {vid}")
        cmd = build_ytdlp_download_cmd(url, cfg)
        log("Running: " + " ".join(shlex.quote(x) for x in cmd))
        res = shell_run(cmd)

        if res.returncode == 0:
            filepath = find_existing_file_by_id(download_dir, vid)
            upsert_video(meta, str(filepath) if filepath else "")
            export_csv_from_db()
            success += 1
            messages.append(f"OK: {meta.get('title','Untitled')} [{vid}]")
            log(f"Downloaded: {url}")
        else:
            failed += 1
            with FAILED_FILE.open("a", encoding="utf-8") as f:
                f.write(url + "\n")
            short_err = (res.stderr or res.stdout or "Download failed").strip().splitlines()[-1][:220]
            messages.append(f"DL FAIL: {url} | {short_err}")
            log(f"Download failed: {url} | {short_err}")
            remaining.append(url)

    # Keep only failed/remaining URLs in queue after a run
    LINKS_FILE.write_text("\n".join(remaining) + ("\n" if remaining else ""), encoding="utf-8")

    return {"total": len(links), "success": success, "failed": failed, "messages": messages[-20:]}


def retry_failed_queue():
    failed_urls = [x.strip() for x in FAILED_FILE.read_text(encoding="utf-8", errors="ignore").splitlines() if x.strip()]
    if not failed_urls:
        return 0
    existing = set(queued_links())
    with LINKS_FILE.open("a", encoding="utf-8") as f:
        for url in failed_urls:
            if url not in existing:
                f.write(url + "\n")
    FAILED_FILE.write_text("", encoding="utf-8")
    return len(failed_urls)


def rescan_library():
    cfg = load_config()
    download_dir = Path(cfg["download_dir"]).expanduser()
    scanned = 0
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute("UPDATE videos SET file_exists=0")
    con.commit()
    con.close()

    for p in download_dir.rglob("*.info.json"):
        scanned += 1
        try:
            meta = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        vid = str(meta.get("id", "")).strip()
        if not vid:
            continue
        media = find_existing_file_by_id(download_dir, vid)
        upsert_video(meta, str(media) if media else "")

    # fallback: files that have [id] but no info json
    for p in download_dir.rglob("*"):
        if not p.is_file() or p.suffix.lower() in {".json", ".part", ".temp"}:
            continue
        vid = parse_video_id_from_path(p)
        if not vid:
            continue
        meta = {
            "id": vid,
            "extractor_key": "",
            "webpage_url": "",
            "title": p.stem,
            "uploader": p.parent.name,
            "upload_date": "",
        }
        upsert_video(meta, str(p))

    export_csv_from_db()
    return scanned


def dependency_report():
    items = []
    for cmd in ["python", "yt-dlp", "ffmpeg"]:
        items.append((cmd, command_exists(cmd)))
    return items


def draw_box(stdscr, title, lines, footer="Press any key"):
    stdscr.clear()
    h, w = stdscr.getmaxyx()
    curses.textpad = None
    stdscr.border()
    stdscr.addnstr(0, 2, f" {title} ", w - 4, curses.A_BOLD)
    y = 2
    for line in lines:
        wrapped = textwrap.wrap(line, w - 4) or [""]
        for part in wrapped:
            if y >= h - 2:
                break
            stdscr.addnstr(y, 2, part, w - 4)
            y += 1
        if y >= h - 2:
            break
    stdscr.addnstr(h - 1, 2, footer, w - 4, curses.A_DIM)
    stdscr.refresh()
    stdscr.getch()


def prompt_input(stdscr, title, prompt, initial=""):
    curses.echo()
    stdscr.clear()
    h, w = stdscr.getmaxyx()
    stdscr.border()
    stdscr.addnstr(0, 2, f" {title} ", w - 4, curses.A_BOLD)
    stdscr.addnstr(2, 2, prompt, w - 4)
    stdscr.addnstr(4, 2, initial, w - 4)
    stdscr.move(4, 2 + len(initial))
    stdscr.refresh()
    try:
        value = stdscr.getstr(4, 2 + len(initial), w - 4 - len(initial)).decode("utf-8", errors="ignore")
    except Exception:
        value = ""
    curses.noecho()
    return (initial + value).strip()


def select_menu(stdscr, title, items, subtitle="Use ↑↓ and Enter"):
    idx = 0
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        stdscr.border()
        stdscr.addnstr(0, 2, f" {title} ", w - 4, curses.A_BOLD)
        stdscr.addnstr(1, 2, subtitle, w - 4, curses.A_DIM)
        for i, item in enumerate(items):
            attr = curses.A_REVERSE if i == idx else curses.A_NORMAL
            stdscr.addnstr(3 + i, 4, item, w - 8, attr)
        stdscr.refresh()
        key = stdscr.getch()
        if key in (curses.KEY_UP, ord('k')):
            idx = (idx - 1) % len(items)
        elif key in (curses.KEY_DOWN, ord('j')):
            idx = (idx + 1) % len(items)
        elif key in (10, 13):
            return idx
        elif key in (27, ord('q')):
            return None


def show_status(stdscr):
    cfg = load_config()
    lines = [
        f"App: {APP_NAME} v{VERSION}",
        f"Download dir: {cfg['download_dir']}",
        f"Cookies file: {cfg['cookies_file'] or '(none)'}",
        f"Queued URLs: {len(queued_links())}",
        f"Failed URLs: {count_failed()}",
        f"Indexed videos: {get_db_count()}",
        f"Media files in library: {library_file_count(Path(cfg['download_dir']).expanduser())}",
        f"Archive file: {ARCHIVE_FILE}",
        f"CSV index: {CSV_INDEX}",
        f"SQLite DB: {DB_FILE}",
        "",
        "Dependencies:"
    ]
    for name, ok in dependency_report():
        lines.append(f"- {name}: {'OK' if ok else 'MISSING'}")
    draw_box(stdscr, "Status", lines)


def do_download_screen(stdscr):
    messages = []
    def status_cb(text):
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        stdscr.border()
        stdscr.addnstr(0, 2, " Bulk Download ", w - 4, curses.A_BOLD)
        y = 2
        for line in text.splitlines():
            stdscr.addnstr(y, 2, line, w - 4)
            y += 1
        stdscr.addnstr(h - 2, 2, "Downloading... do not close this screen.", w - 4, curses.A_DIM)
        stdscr.refresh()
    result = process_downloads(status_cb)
    messages.append(f"Total: {result['total']}")
    messages.append(f"Success: {result['success']}")
    messages.append(f"Failed: {result['failed']}")
    messages.append("")
    messages.extend(result["messages"])
    draw_box(stdscr, "Run Result", messages)


def settings_menu(stdscr):
    while True:
        cfg = load_config()
        items = [
            f"1) Set download directory   [{cfg['download_dir']}]",
            f"2) Set cookies.txt path     [{cfg['cookies_file'] or 'none'}]",
            f"3) Toggle write thumbnail   [{'ON' if cfg['write_thumbnail'] else 'OFF'}]",
            f"4) Toggle restrict names    [{'ON' if cfg['restrict_filenames'] else 'OFF'}]",
            f"5) Set merge format         [{cfg['merge_output_format']}]",
            "6) Back",
        ]
        choice = select_menu(stdscr, "Settings", items)
        if choice is None or choice == 5:
            return
        if choice == 0:
            val = prompt_input(stdscr, "Settings", "Enter full download directory path:", cfg['download_dir'])
            if val:
                cfg['download_dir'] = val
                save_config(cfg)
        elif choice == 1:
            val = prompt_input(stdscr, "Settings", "Enter cookies.txt path (empty to disable):", cfg['cookies_file'])
            cfg['cookies_file'] = val
            save_config(cfg)
        elif choice == 2:
            cfg['write_thumbnail'] = not cfg['write_thumbnail']
            save_config(cfg)
        elif choice == 3:
            cfg['restrict_filenames'] = not cfg['restrict_filenames']
            save_config(cfg)
        elif choice == 4:
            val = prompt_input(stdscr, "Settings", "Set merge format (mp4/mkv/webm):", cfg['merge_output_format'])
            if val:
                cfg['merge_output_format'] = val
                save_config(cfg)


def search_screen(stdscr):
    keyword = prompt_input(stdscr, "Search", "Enter keyword / ID / uploader:")
    if not keyword:
        return
    rows = search_db(keyword)
    if not rows:
        draw_box(stdscr, "Search", ["No results found"])
        return
    lines = []
    for vid, title, uploader, filepath, downloaded_at in rows:
        lines.append(f"[{vid}] {title}")
        lines.append(f"Uploader: {uploader} | At: {downloaded_at}")
        lines.append(f"Path: {filepath}")
        lines.append("")
    draw_box(stdscr, "Search Results", lines, footer="Press any key")


def show_help(stdscr):
    lines = [
        "What this tool does:",
        "- Bulk downloads Facebook video URLs using yt-dlp",
        "- Prevents duplicates using archive.txt + file ID scan + index.db",
        "- Writes .info.json for each video so other workflows can inspect metadata",
        "- Keeps video filenames in the form: title [video_id].ext",
        "",
        "Important note:",
        "No tool can force every other downloader to recognize existing videos automatically.",
        "But this layout is the most compatible approach: ID in filename + info.json + CSV/DB index.",
        "",
        "Facebook caveat:",
        "Some Facebook URLs need cookies.txt due to privacy/login/region restrictions.",
        "Set cookies in Settings if a public URL fails.",
    ]
    draw_box(stdscr, "Help", lines)


def main_tui(stdscr):
    curses.curs_set(0)
    stdscr.keypad(True)
    ensure_dirs()
    while True:
        cfg = load_config()
        items = [
            "1) Add Facebook URL",
            "2) Import URLs from text file",
            "3) Start bulk download",
            "4) Retry failed URLs",
            "5) Rescan library / rebuild index",
            "6) Search archive",
            "7) Status",
            "8) Settings",
            "9) Help",
            "0) Exit",
        ]
        choice = select_menu(stdscr, f"{APP_NAME} v{VERSION}", items, subtitle=f"Queue={len(queued_links())} | Failed={count_failed()} | Indexed={get_db_count()}")
        if choice is None or choice == 9:
            break
        elif choice == 0:
            url = prompt_input(stdscr, "Add URL", "Paste Facebook video/reel/watch URL:")
            if url:
                ok, msg = add_link(url)
                draw_box(stdscr, "Add URL", [msg])
        elif choice == 1:
            path = prompt_input(stdscr, "Import", "Enter path to txt file with URLs:")
            if path:
                added, skipped, msg = import_links_from_file(path)
                draw_box(stdscr, "Import", [msg, f"Added: {added}", f"Skipped: {skipped}"])
        elif choice == 2:
            do_download_screen(stdscr)
        elif choice == 3:
            n = retry_failed_queue()
            draw_box(stdscr, "Retry Failed", [f"Moved {n} failed URLs back into queue"])
        elif choice == 4:
            scanned = rescan_library()
            draw_box(stdscr, "Rescan", [f"Rescan completed", f"Info JSON scanned: {scanned}", f"Indexed videos: {get_db_count()}" ])
        elif choice == 5:
            search_screen(stdscr)
        elif choice == 6:
            show_status(stdscr)
        elif choice == 7:
            settings_menu(stdscr)
        elif choice == 8:
            show_help(stdscr)


def run_cli(argv):
    ensure_dirs()
    if len(argv) < 2:
        return curses.wrapper(main_tui)
    cmd = argv[1]
    if cmd == "add" and len(argv) >= 3:
        ok, msg = add_link(argv[2])
        print(msg)
    elif cmd == "import" and len(argv) >= 3:
        added, skipped, msg = import_links_from_file(argv[2])
        print(msg, f"added={added}", f"skipped={skipped}")
    elif cmd == "run":
        result = process_downloads(lambda s: print(s))
        print(json.dumps(result, indent=2))
    elif cmd == "retry":
        print(retry_failed_queue())
    elif cmd == "rescan":
        print(rescan_library())
    elif cmd == "search" and len(argv) >= 3:
        for row in search_db(argv[2]):
            print(" | ".join(str(x) for x in row))
    elif cmd == "status":
        cfg = load_config()
        print(json.dumps({
            "queue": len(queued_links()),
            "failed": count_failed(),
            "indexed": get_db_count(),
            "download_dir": cfg["download_dir"],
            "cookies_file": cfg["cookies_file"],
        }, indent=2))
    else:
        print("Usage: fb_bulk_tool.py [add URL | import FILE | run | retry | rescan | search KEY | status]")


if __name__ == "__main__":
    run_cli(sys.argv)
