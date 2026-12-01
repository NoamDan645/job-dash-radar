"""Link checker: is a job from a feed still open?

Telegram posts, the agent's Excel file and community sheets never tell us when a job closes,
so once a day we open the link of each such job I could still apply to, and close it when:
  - the page is gone (404 / 410),
  - the site sent us up to its jobs list instead of the job (the ad was taken down), or
  - the page says so ("no longer accepting applications", "המשרה אינה פעילה"...).
A job that also comes from a source that knows when it closes (Comeet, Greenhouse, Techmap,
Eyeing) is left alone: that source answers for it.

    python scripts/check_links.py              check up to 300 links
    python scripts/check_links.py --dry-run    only print what would be closed
"""

import re
import sys
from urllib import robotparser
from urllib.parse import urlsplit

import requests

from db import connect
from fetchers import polite_get

# feeds that keep a job after it closes
FEED_TYPES = ("telegram", "excel", "sheet")
# sources that close their jobs themselves (a job missing from their list is closed)
KNOWING_TYPES = ("comeet", "greenhouse", "techmap", "eyeing")
# sites whose terms don't allow bots, or that need a login: never opened
SKIP_HOSTS = ("linkedin.com", "facebook.com", "instagram.com", "t.me", "secrethunter.io")
MAX_LINKS_PER_RUN = 300
CHECK_EVERY_DAYS = 2

CLOSED_TEXT = re.compile(
    r"no longer accepting applications|(?:job|position|posting|role) is no longer available|position (?:has been|was) filled"
    r"|job (?:is|has been) closed|this job (?:is )?(?:closed|expired)|job not found"
    r"|position is closed|posting (?:has )?expired|המשרה אינה פעילה|המשרה לא פעילה"
    r"|המשרה (?:כבר )?(?:אינה|לא) (?:רלוונטית|זמינה|קיימת)|המשרה הוסרה|המשרה נסגרה"
    r"|משרה זו (?:אינה|לא) (?:פעילה|זמינה|קיימת)",
    re.IGNORECASE,
)

_robots = {}


def allowed(url):
    """Respect each site's robots.txt (read once per site)."""
    parts = urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}"
    if root not in _robots:
        parser = robotparser.RobotFileParser()
        try:
            response = requests.get(root + "/robots.txt", timeout=10, headers={"User-Agent": "job-radar/0.1"})
            parser.parse(response.text.splitlines() if response.ok else [])
        except requests.RequestException:
            parser.parse([])
        _robots[root] = parser
    return _robots[root].can_fetch("job-radar/0.1", url)


def simple(url):
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.")
    return host, parts.path.rstrip("/").lower()


def link_status(url):
    """'closed', 'open' or None (couldn't tell: site down, blocked, not allowed)."""
    try:
        if not allowed(url):
            return None
        response = polite_get(url)
    except requests.HTTPError as error:
        code = error.response.status_code if error.response is not None else None
        return "closed" if code in (404, 410) else None
    except requests.RequestException:
        return None

    (host, path), (final_host, final_path) = simple(url), simple(response.url)
    # sent up to the jobs list: /careers/job/123 -> /careers
    if final_host == host and final_path != path and path.startswith(final_path):
        return "closed"
    if CLOSED_TEXT.search(response.text[:300_000]):
        return "closed"
    return "open"


def jobs_to_check(conn, limit):
    """Open feed jobs that fit me, newest first, whose job no knowing source covers."""
    return conn.execute(
        f"""
        SELECT j.job_id, j.url, j.title, coalesce(j.company_name, '') AS company
        FROM job_postings j
        JOIN job_matches m ON m.job_id = j.job_id
        WHERE j.status = 'open' AND j.ats_type IN {FEED_TYPES} AND j.url ~* '^https?://'
          AND (j.link_checked_at IS NULL OR j.link_checked_at < now() - make_interval(days => %s))
          AND NOT EXISTS (SELECT 1 FROM job_postings k
                          WHERE k.dedupe_key = j.dedupe_key AND k.ats_type IN {KNOWING_TYPES})
        ORDER BY j.posted_at DESC NULLS LAST
        LIMIT %s
        """,
        (CHECK_EVERY_DAYS, limit),
    ).fetchall()


def check_links(limit=MAX_LINKS_PER_RUN, dry_run=False):
    with connect() as conn:
        jobs = jobs_to_check(conn, limit)
    counts = {"open": 0, "closed": 0, None: 0, "skipped": 0}

    for job in jobs:
        skip = any(simple(job["url"])[0].endswith(host) for host in SKIP_HOSTS)
        status = None if skip else link_status(job["url"])
        if skip:
            counts["skipped"] += 1
        else:
            counts[status] += 1
        if dry_run:
            if status == "closed":
                print("closed:", job["company"], "|", job["title"], "|", job["url"])
            continue
        # one short transaction per job, so a long run doesn't hold the database.
        # A skipped link is marked checked too, so it doesn't take a place in every run.
        with connect() as conn:
            conn.execute("UPDATE job_postings SET link_checked_at = now() WHERE job_id = %s", (job["job_id"],))
            if status == "closed":
                conn.execute(
                    """
                    UPDATE job_postings SET status = 'closed', closed_at = now(), closed_reason = 'link'
                    WHERE job_id = %s AND status = 'open'
                    """,
                    (job["job_id"],),
                )
                conn.execute("INSERT INTO job_events (job_id, event_type) VALUES (%s, 'closed')", (job["job_id"],))

    print(f"Link check: {len(jobs)} jobs, {counts['open']} open, {counts['closed']} closed, "
          f"{counts[None]} couldn't tell, {counts['skipped']} skipped (LinkedIn, Facebook...)")
    return counts["closed"]


if __name__ == "__main__":
    check_links(dry_run="--dry-run" in sys.argv)
