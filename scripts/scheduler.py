"""Scheduler: once a day, writes a scan note for each company and each source.

    python scripts/scheduler.py                  keep running, scan every day at 19:00
                                                 (or as soon as the computer is on, if it was off then)
    python scripts/scheduler.py --now            send all the notes once and exit
    python scripts/scheduler.py --now sheet      only some types (comeet, greenhouse, techmap, sheet, excel,
                                                 telegram, eyeing, linkcheck)

It also watches the inbox/ folder: when a file there changes (the "Daily job scan" agent
writes its CSV at about 19:30), the Excel files are scanned within two minutes.
"""

import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pika
from apscheduler.schedulers.blocking import BlockingScheduler

from db import connect
from rabbit import connect as connect_rabbit, setup

# in the evening, together with the "Daily job scan" agent, when I apply for jobs
SCAN_HOUR = 19
TIMEZONE = "Asia/Jerusalem"
ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = ROOT / "config" / "sources.json"


def whole_sources():
    """Sources that are one big list rather than one list per company.
    Read on every run, so a new sheet in config/sources.json needs no restart."""
    config = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    notes = [{"company_id": None, "name": "Techmap", "ats_type": "techmap", "ats_id": "all"}]
    for sheet in config.get("sheets", []):
        notes.append({"company_id": None, "name": sheet["name"], "ats_type": "sheet",
                      "ats_id": sheet["url"], "source_key": sheet["name"]})
    if config.get("eyeing"):
        notes.append({"company_id": None, "name": "Eyeing", "ats_type": "eyeing", "ats_id": "all"})
    for channel in config.get("telegram_channels", []):
        notes.append({"company_id": None, "name": f"Telegram {channel}", "ats_type": "telegram",
                      "ats_id": channel, "source_key": channel})
    if config.get("excel_folder"):
        notes.append({"company_id": None, "name": "Excel files", "ats_type": "excel",
                      "ats_id": config["excel_folder"], "source_key": "excel"})
    # last in line: by the time a worker takes it, today's feeds are usually saved
    notes.append({"company_id": None, "name": "Link check", "ats_type": "linkcheck", "ats_id": "all"})
    return notes


def load_companies():
    with connect() as conn:
        return conn.execute(
            "SELECT company_id, name, ats_type, ats_id FROM companies WHERE is_active = TRUE"
        ).fetchall()


def publish_scan(channel, company):
    channel.basic_publish(
        exchange="scrape",
        routing_key=company["ats_type"],
        body=json.dumps(company),
        properties=pika.BasicProperties(delivery_mode=pika.spec.PERSISTENT_DELIVERY_MODE),
    )


def publish_all(only=None):
    notes = load_companies() + whole_sources()
    if only:
        notes = [note for note in notes if note["ats_type"] in only]

    connection = connect_rabbit()
    channel = connection.channel()
    setup(channel)
    channel.confirm_delivery()
    for note in notes:
        publish_scan(channel, note)
    connection.close()

    print("Sent:", len(notes), "scan notes")


def last_scan_time():
    """When the daily scan should have run last: today at SCAN_HOUR, or yesterday if it is not that hour yet."""
    now = datetime.now()
    slot = now.replace(hour=SCAN_HOUR, minute=0, second=0, microsecond=0)
    return slot if now >= slot else slot - timedelta(days=1)


def scanned_since(slot):
    """Techmap is part of every full scan, so its row in scan_runs shows a full scan ran
    (an Excel-only scan doesn't count)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT count(*) AS n FROM scan_runs WHERE ats_type = 'techmap' AND started_at >= %s",
            (slot.astimezone(),),
        ).fetchone()
    return row["n"] > 0


sent_for_slot = None


def daily_scan():
    """Runs every minute, and sends the full scan once a day: at SCAN_HOUR, or as soon as the
    computer wakes up or the scheduler starts after that hour, and again a minute later if
    sending failed (for example when the database is not reachable)."""
    global sent_for_slot
    slot = last_scan_time()
    if sent_for_slot == slot:
        return
    try:
        if not scanned_since(slot):
            publish_all()
        sent_for_slot = slot
    except Exception as error:
        print(f"Daily scan not sent, trying again in a minute: {error}")


# --- the inbox/ folder: scan it when a file there changes ---

def inbox_folder():
    folder = json.loads(SOURCES_FILE.read_text(encoding="utf-8")).get("excel_folder")
    return ROOT / folder if folder else None


def newest_inbox_change():
    """The time the newest file in inbox/ was last written (seconds), or None."""
    folder = inbox_folder()
    if not folder or not folder.is_dir():
        return None
    # only job tables count (followed-companies.json is written here by export_followed)
    times = [f.stat().st_mtime for f in folder.iterdir()
             if f.is_file() and f.suffix.lower() in (".xlsx", ".csv") and not f.name.startswith("~$")]
    return max(times, default=None)


def last_excel_scan():
    with connect() as conn:
        row = conn.execute(
            "SELECT max(started_at) AS at FROM scan_runs WHERE ats_type = 'excel'"
        ).fetchone()
    return row["at"].timestamp() if row["at"] else 0


sent_for_change = None


def watch_inbox():
    """Runs every minute. A file changed after the last Excel scan: scan the Excel files,
    but only once the file is a minute old, so we don't read it while it is being written."""
    global sent_for_change
    changed = newest_inbox_change()
    if changed is None or changed == sent_for_change:
        return
    if datetime.now().timestamp() - changed < 60:
        return
    try:
        if changed > last_excel_scan():
            print("A file in inbox/ changed, scanning the Excel files")
            publish_all(["excel"])
        sent_for_change = changed
    except Exception as error:
        print(f"Excel scan not sent, trying again in a minute: {error}")


# --- the companies I follow, for the "Daily job scan" agent ---

def export_followed():
    """Runs every minute. Writes the companies I follow (the site's ☆ button) to
    inbox/followed-companies.json, for the agent to search their career pages:
    [{"name": "Gett", "ats": "comeet", "board": "gett/A0.002"}, ...] (ats and board are null
    when we don't know the company's Comeet or Greenhouse board). JSON, not CSV, so the
    Excel scan doesn't read it as a jobs table. Written only when the list changed."""
    folder = inbox_folder()
    if not folder or not folder.is_dir():
        return
    try:
        with connect() as conn:
            rows = conn.execute(
                """
                SELECT f.name, c.ats_type AS ats, c.ats_id AS board
                FROM followed_companies f LEFT JOIN companies c ON c.company_id = f.company_id
                ORDER BY f.followed_at
                """
            ).fetchall()
    except Exception as error:
        print(f"Followed companies not exported, trying again in a minute: {error}")
        return
    path = folder / "followed-companies.json"
    text = json.dumps([dict(row) for row in rows], ensure_ascii=False, indent=2)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
        print(f"Exported {len(rows)} followed companies to {path.name}")


if __name__ == "__main__":
    # show APScheduler's warnings (such as a missed scan) in the container's log
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")

    if "--now" in sys.argv:
        publish_all([arg for arg in sys.argv[1:] if arg != "--now"])
        sys.exit()

    # Instead of one alarm at SCAN_HOUR (which a sleeping computer misses), look every minute:
    # is today's scan sent? did a file in inbox/ change? After a sleep, the first look
    # happens as soon as the computer wakes up.
    scheduler = BlockingScheduler(
        timezone=TIMEZONE, job_defaults={"coalesce": True, "misfire_grace_time": 300}
    )
    scheduler.add_job(daily_scan, "interval", minutes=1, next_run_time=datetime.now())
    scheduler.add_job(watch_inbox, "interval", minutes=1)
    scheduler.add_job(export_followed, "interval", minutes=1, next_run_time=datetime.now())
    print(f"Scheduler running, scans every day at {SCAN_HOUR:02d}:00 ({TIMEZONE}), watching inbox/")
    scheduler.start()
