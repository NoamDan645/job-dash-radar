"""Worker: takes a scan note from RabbitMQ, fetches the jobs, saves them and matches them.

    python scripts/worker.py comeet
    python scripts/worker.py sheet excel     one worker can listen to several queues
    python scripts/worker.py linkcheck       the daily link check (see check_links.py)
"""

import json
import sys

import pika

from check_links import check_links
from db import connect
from fetchers import FETCHERS
from matcher import match_jobs
from normalize import NORMALIZERS
from rabbit import connect as connect_rabbit, setup
from store import save_scan

MAX_FAILURES = 3


def send(channel, queue, body, headers):
    # exchange="" is the default exchange: routing_key is the queue name itself.
    # With confirm_delivery on, this raises if RabbitMQ didn't take the message,
    # so we never ack the original before its copy is safe.
    channel.basic_publish(
        exchange="",
        routing_key=queue,
        body=body,
        properties=pika.BasicProperties(
            delivery_mode=pika.spec.PERSISTENT_DELIVERY_MODE,
            headers=headers,
        ),
        mandatory=True,
    )


def handle_failure(channel, ats_type, body, properties, error):
    headers = dict(properties.headers or {})
    failures = headers.get("retry_count", 0) + 1
    headers["retry_count"] = failures
    headers["last_error"] = str(error)[:500]

    if failures >= MAX_FAILURES:
        send(channel, "scrape.dlq", body, headers)
        print(f"Failed {failures} times, sent to DLQ:", body[:200], error)
    else:
        send(channel, f"scrape.{ats_type}.wait", body, headers)
        print(f"Failed ({failures}/{MAX_FAILURES}), retry in a minute:", body[:200], error)


def record_failure(company, error):
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO scan_runs (ats_type, company_id, source_key, finished_at, error)
            VALUES (%s, %s, %s, now(), %s)
            """,
            (company["ats_type"], company.get("company_id"), company.get("source_key"), str(error)[:1000]),
        )


def run_link_check():
    with connect() as conn:
        started = conn.execute("SELECT now() AS t").fetchone()["t"]
    closed = check_links()
    with connect() as conn:
        conn.execute(
            "INSERT INTO scan_runs (ats_type, started_at, finished_at, jobs_closed) VALUES ('linkcheck', %s, now(), %s)",
            (started, closed),
        )


def scan(company):
    ats_type = company["ats_type"]
    if ats_type == "linkcheck":
        return run_link_check()
    company_id, source_key = company.get("company_id"), company.get("source_key")
    raw = FETCHERS[ats_type](company["ats_id"])
    jobs = NORMALIZERS[ats_type](raw, company)

    with connect() as conn:
        started = conn.execute("SELECT now() AS t").fetchone()["t"]
        opened, changed, closed = save_scan(conn, ats_type, company_id, jobs, source_key)
        matched = match_jobs(conn, opened + changed)
        conn.execute(
            """
            INSERT INTO scan_runs (ats_type, company_id, source_key, started_at, finished_at,
                                   jobs_seen, jobs_opened, jobs_closed)
            VALUES (%s, %s, %s, %s, now(), %s, %s, %s)
            """,
            (ats_type, company_id, source_key, started, len(jobs), len(opened), len(closed)),
        )

    print(f"{company.get('name')}: {len(raw)} raw, {len(jobs)} kept, "
          f"{len(opened)} new, {len(changed)} changed, {len(closed)} closed, {matched} matched")


def on_message(channel, method, properties, body):
    ats_type = method.routing_key
    try:
        company = json.loads(body)
        ats_type = company["ats_type"]
        scan(company)
    except Exception as error:
        # a copy goes onward (wait queue or DLQ), so the original is acked below
        handle_failure(channel, ats_type, body, properties, error)
        try:
            record_failure(company, error)
        except Exception:
            pass

    channel.basic_ack(delivery_tag=method.delivery_tag)


if __name__ == "__main__":
    ats_types = sys.argv[1:]

    connection = connect_rabbit()
    channel = connection.channel()
    setup(channel)
    channel.confirm_delivery()

    channel.basic_qos(prefetch_count=1)
    for ats_type in ats_types:
        channel.basic_consume(queue=f"scrape.{ats_type}", on_message_callback=on_message)

    print(f"Waiting for notes on {', '.join('scrape.' + a for a in ats_types)}. Press Ctrl+C to stop")
    channel.start_consuming()
