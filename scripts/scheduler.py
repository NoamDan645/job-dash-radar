"""Scheduler: every 6 hours, writes a scan note for each company and each source.

    python scripts/scheduler.py                  keep running, scan at 01:00, 07:00, 13:00, 19:00
    python scripts/scheduler.py --now            send all the notes once and exit
    python scripts/scheduler.py --now sheet      only some types (comeet, greenhouse, techmap, sheet, excel)
"""

import json
import logging
import sys
from pathlib import Path

import pika
from apscheduler.schedulers.blocking import BlockingScheduler

from db import connect
from rabbit import connect as connect_rabbit, setup

SCAN_HOURS = "1,7,13,19"
AGENT_PICKUP_HOUR = 10
TIMEZONE = "Asia/Jerusalem"
SOURCES_FILE = Path(__file__).resolve().parent.parent / "config" / "sources.json"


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


def scanned_recently(hours=5):
    with connect() as conn:
        row = conn.execute(
            "SELECT count(*) AS n FROM scan_runs WHERE started_at > now() - make_interval(hours => %s)",
            (hours,),
        ).fetchone()
    return row["n"] > 0


if __name__ == "__main__":
    # show APScheduler's warnings (such as a missed scan) in the container's log
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")

    if "--now" in sys.argv:
        publish_all([arg for arg in sys.argv[1:] if arg != "--now"])
        sys.exit()

    # the computer may have been off at scan time, so catch up on start
    if not scanned_recently():
        publish_all()

    # When the computer sleeps, a wait for the next scan can end hours late, and a scan that
    # is late by more than a second used to be skipped. Now a missed scan runs as soon as the
    # computer wakes up (once, even if several were missed), up to 6 hours late.
    scheduler = BlockingScheduler(
        timezone=TIMEZONE, job_defaults={"coalesce": True, "misfire_grace_time": 6 * 3600}
    )
    # wake up every minute to look at the real clock, so a sleep is noticed right away
    scheduler.add_job(lambda: None, "interval", minutes=1, id="heartbeat")
    scheduler.add_job(publish_all, "cron", hour=SCAN_HOURS, minute=0)
    # the "Daily job scan" agent runs at 09:00 and takes about half an hour:
    # pick up the file it writes to inbox/ without waiting for 13:00
    scheduler.add_job(publish_all, "cron", hour=AGENT_PICKUP_HOUR, minute=0, args=[["excel"]])
    print(f"Scheduler running, scans at {SCAN_HOURS}, Excel files also at {AGENT_PICKUP_HOUR} ({TIMEZONE})")
    scheduler.start()
