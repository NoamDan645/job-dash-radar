"""PG Writer: save one scan and work out which jobs opened, changed or closed."""

COLUMNS = [
    "job_id", "company_id", "company_name", "ats_type", "source_key", "external_id", "title",
    "level", "role_family", "seniority", "city", "work_mode", "url", "description",
    "min_years_experience", "posted_at", "content_hash",
]

INSERT_SQL = f"""
    INSERT INTO job_postings ({", ".join(COLUMNS)})
    VALUES ({", ".join(f"%({c})s" for c in COLUMNS)})
"""

# posted_at keeps the earliest date any scan gave (the original publish date):
# a company editing its ad, or a channel posting it again, doesn't make the job new
UPDATE_SQL = f"""
    UPDATE job_postings
    SET {", ".join(f"{c} = %({c})s" for c in COLUMNS if c not in ("job_id", "posted_at"))},
        posted_at = LEAST(posted_at, %(posted_at)s),
        status = 'open', closed_at = NULL, closed_reason = NULL, last_seen_at = now()
    WHERE job_id = %(job_id)s
"""

# a publish date this many days after the first one means the job was posted again
REPOST_AFTER_DAYS = 21


# Sources that don't hand us their full list on every scan (a stream of posts, or Eyeing,
# where we open only pages we haven't seen): a job missing from a scan is not closed.
FEED_SOURCES = {"telegram", "eyeing"}


def add_event(conn, job_id, event_type):
    conn.execute("INSERT INTO job_events (job_id, event_type) VALUES (%s, %s)", (job_id, event_type))


def is_repost(old, job):
    old_date, new_date = old["posted_at"], job.get("posted_at")
    return bool(old_date and new_date and (new_date - old_date).days >= REPOST_AFTER_DAYS)


def save_scan(conn, ats_type, company_id, jobs, source_key=None):
    jobs = list({job["job_id"]: job for job in jobs}.values())
    opened, changed = [], []

    for job in jobs:
        old = conn.execute(
            "SELECT content_hash, status, closed_reason, posted_at FROM job_postings WHERE job_id = %s",
            (job["job_id"],),
        ).fetchone()

        if old is not None and is_repost(old, job) and not conn.execute(
            # once per repost: the same new date shows on every scan after it
            "SELECT 1 FROM job_events WHERE job_id = %s AND event_type = 'reposted' "
            "AND happened_at > now() - make_interval(days => %s)",
            (job["job_id"], REPOST_AFTER_DAYS),
        ).fetchone():
            add_event(conn, job["job_id"], "reposted")

        if old is None and job.get("is_closed"):
            # a page we opened says the job is no longer active: keep it, so we don't open it again
            conn.execute(INSERT_SQL, job)
            conn.execute("UPDATE job_postings SET status = 'closed', closed_at = now(), closed_reason = 'source' "
                         "WHERE job_id = %s", (job["job_id"],))
        elif old is None:
            conn.execute(INSERT_SQL, job)
            add_event(conn, job["job_id"], "opened")
            opened.append(job["job_id"])
        elif job.get("is_closed"):
            # the source itself says it closed (Eyeing's page, the agent's status column)
            if old["status"] == "open":
                conn.execute("UPDATE job_postings SET status = 'closed', closed_at = now(), closed_reason = 'source', "
                             "last_seen_at = now() WHERE job_id = %s", (job["job_id"],))
                add_event(conn, job["job_id"], "closed")
            else:
                conn.execute("UPDATE job_postings SET last_seen_at = now() WHERE job_id = %s", (job["job_id"],))
        elif old["status"] == "closed" and old["closed_reason"] == "link":
            # the link checker found the ad gone: the same old post or file row doesn't reopen it
            conn.execute("UPDATE job_postings SET last_seen_at = now() WHERE job_id = %s", (job["job_id"],))
        elif old["status"] == "closed":
            conn.execute(UPDATE_SQL, job)
            add_event(conn, job["job_id"], "reopened")
            changed.append(job["job_id"])
        elif old["content_hash"] != job["content_hash"]:
            conn.execute(UPDATE_SQL, job)
            add_event(conn, job["job_id"], "changed")
            changed.append(job["job_id"])
        else:
            # same content: refresh what we compute ourselves (the role rules may have improved)
            conn.execute(
                """
                UPDATE job_postings
                SET last_seen_at = now(), role_family = %(role_family)s,
                    seniority = %(seniority)s, min_years_experience = %(min_years_experience)s,
                    posted_at = LEAST(posted_at, %(posted_at)s)
                WHERE job_id = %(job_id)s
                """,
                job,
            )

    closed = []
    # A scan returns the full list for the company (or the source), so an open job
    # that is missing was taken down. An empty list from a whole source (Techmap, a sheet)
    # is more likely a broken download than "every job closed", so we don't close then.
    whole_source = company_id is None
    if ats_type not in FEED_SOURCES and (jobs or not whole_source):
        rows = conn.execute(
            """
            UPDATE job_postings SET status = 'closed', closed_at = now(), closed_reason = 'missing'
            WHERE ats_type = %s AND company_id IS NOT DISTINCT FROM %s
              AND source_key IS NOT DISTINCT FROM %s
              AND status = 'open' AND job_id <> ALL(%s::text[])
            RETURNING job_id
            """,
            (ats_type, company_id, source_key, [job["job_id"] for job in jobs]),
        ).fetchall()
        closed = [row["job_id"] for row in rows]
        for job_id in closed:
            add_event(conn, job_id, "closed")

    return opened, changed, closed
