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

UPDATE_SQL = f"""
    UPDATE job_postings
    SET {", ".join(f"{c} = %({c})s" for c in COLUMNS if c != "job_id")},
        status = 'open', closed_at = NULL, last_seen_at = now()
    WHERE job_id = %(job_id)s
"""


# Sources that don't hand us their full list on every scan (a stream of posts, or Eyeing,
# where we open only pages we haven't seen): a job missing from a scan is not closed.
FEED_SOURCES = {"telegram", "eyeing"}


def add_event(conn, job_id, event_type):
    conn.execute("INSERT INTO job_events (job_id, event_type) VALUES (%s, %s)", (job_id, event_type))


def save_scan(conn, ats_type, company_id, jobs, source_key=None):
    jobs = list({job["job_id"]: job for job in jobs}.values())
    opened, changed = [], []

    for job in jobs:
        old = conn.execute(
            "SELECT content_hash, status FROM job_postings WHERE job_id = %s", (job["job_id"],)
        ).fetchone()

        if old is None and job.get("is_closed"):
            # a page we opened says the job is no longer active: keep it, so we don't open it again
            conn.execute(INSERT_SQL, job)
            conn.execute("UPDATE job_postings SET status = 'closed', closed_at = now() WHERE job_id = %s",
                         (job["job_id"],))
        elif old is None:
            conn.execute(INSERT_SQL, job)
            add_event(conn, job["job_id"], "opened")
            opened.append(job["job_id"])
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
                    posted_at = COALESCE(posted_at, %(posted_at)s)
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
            UPDATE job_postings SET status = 'closed', closed_at = now()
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
