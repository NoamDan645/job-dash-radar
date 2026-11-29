"""Matcher: does a job fit my profile, and how well (0 to 100)?

Run it directly to match all open jobs again, for example after changing config/profile.json:
    python scripts/matcher.py
"""

import json
from datetime import date
from pathlib import Path

from db import connect
from normalize import word_pattern

CONFIG = Path(__file__).resolve().parent.parent / "config"
PROFILE = json.loads((CONFIG / "profile.json").read_text(encoding="utf-8"))


def unfiltered_sources():
    """Sources whose jobs were already picked for me (by me or an agent): show them all."""
    sources = json.loads((CONFIG / "sources.json").read_text(encoding="utf-8"))
    names = {s["name"] for s in sources.get("sheets", []) if s.get("filter") is False}
    if sources.get("excel_filter") is False:
        names.add("excel")
    return names

SENIOR_TITLE = word_pattern([
    "senior", "sr", "sr.", "lead", "leader", "staff", "principal", "manager", "management",
    "head", "director", "architect", "vp", "chief", "expert", "distinguished", "fellow", "iii",
    "experienced", "experience", "vice president", "president", "phd", "בכיר", "בכירה", "ראש צוות", "מנהל", "מנהלת", "ארכיטקט", "מנוסה", "מנוסה/ת",
])
JUNIOR_TITLE = word_pattern([
    "junior", "jr", "jr.", "entry level", "entry-level", "graduate", "new grad", "ג'וניור",
    "גוניור", "בוגר", "בוגרת", "ללא ניסיון", "מתחיל", "מתחילה",
])
STUDENT_TITLE = word_pattern(["student", "intern", "internship", "סטודנט", "סטודנטית"])
# Levels come from many sources: "Senior", "Entry-level", "ג'וניור (0–2 שנות ניסיון)",
# or a mix like "junior; senior" (Secret Hunter). A mix with junior counts as junior.
SENIOR_LEVEL = word_pattern([
    "senior", "executive", "manager", "director", "architect", "tech lead", "techlead", "lead",
    "teamleader", "team leader", "principal", "staff", "בכיר",
])
JUNIOR_LEVEL = word_pattern([
    "entry-level", "entry level", "entry", "junior", "student", "intern", "ג'וניור", "סטודנט",
])
MID_LEVEL = word_pattern(["intermediate", "mid-level", "mid level", "mid"])
EXCLUDED_CITY = word_pattern(PROFILE["excluded_cities"])

ROLE_NAMES = {
    "data": "Data", "backend": "Backend", "devops": "DevOps", "fullstack": "Full Stack",
    "qa": "QA", "analyst": "Data Analyst / BI", "ai": "AI", "embedded": "Embedded",
}

# Lists that only hold open jobs (a closed job disappears from them), so an old date there
# still means the job is open. Aggregators keep old jobs, so there the date matters.
LIVE_SOURCES = {"comeet", "greenhouse", "techmap"}


def score_job(job, unfiltered=frozenset()):
    """Return (score, reason), or None when the job doesn't fit."""
    title = job["title"]
    level = job["level"] or ""
    junior_level = bool(JUNIOR_LEVEL.search(level))
    years = job["min_years_experience"]

    posted = job.get("posted_at")
    if posted and job["ats_type"] not in LIVE_SOURCES:
        if (date.today() - posted).days > PROFILE["max_age_days"]:
            return None

    if job.get("source_key") not in unfiltered:
        if job["role_family"] not in PROFILE["roles"]:
            return None
        if SENIOR_TITLE.search(title) or (SENIOR_LEVEL.search(level) and not junior_level):
            return None
        if years is not None and years > PROFILE["max_years_experience"]:
            return None
        if job["city"] and EXCLUDED_CITY.search(job["city"]):
            return None

    score = 50
    reasons = [ROLE_NAMES.get(job["role_family"], "תפקיד אחר")]

    if STUDENT_TITLE.search(title):
        score += 20
        reasons.append("משרת סטודנט")
    elif JUNIOR_TITLE.search(title):
        score += 30
        reasons.append("ג'וניור בכותרת")

    if junior_level:
        score += 20
        reasons.append("רמת כניסה")
    elif MID_LEVEL.search(level):
        score -= 10
        reasons.append("רמת Mid")

    if years is None:
        reasons.append("שנות ניסיון לא צוינו")
    elif years <= 1:
        score += 20
        reasons.append(f"דורשת {years} שנים")
    else:
        score += 5
        reasons.append(f"דורשת {years} שנים")

    return max(0, min(100, score)), " · ".join(reasons)


def match_jobs(conn, job_ids):
    if not job_ids:
        return 0
    user_id = PROFILE["user_id"]
    unfiltered = unfiltered_sources()
    jobs = conn.execute(
        """
        SELECT job_id, title, level, role_family, city, min_years_experience, source_key,
               ats_type, posted_at
        FROM job_postings WHERE job_id = ANY(%s::text[])
        """,
        (list(job_ids),),
    ).fetchall()

    matched = 0
    for job in jobs:
        result = score_job(job, unfiltered)
        if result is None:
            conn.execute("DELETE FROM job_matches WHERE user_id = %s AND job_id = %s", (user_id, job["job_id"]))
            continue
        score, reason = result
        conn.execute(
            """
            INSERT INTO job_matches (user_id, job_id, score, reason) VALUES (%s, %s, %s, %s)
            ON CONFLICT (user_id, job_id) DO UPDATE SET score = EXCLUDED.score, reason = EXCLUDED.reason
            """,
            (user_id, job["job_id"], score, reason),
        )
        matched += 1
    return matched


if __name__ == "__main__":
    with connect() as conn:
        ids = [row["job_id"] for row in conn.execute("SELECT job_id FROM job_postings WHERE status = 'open'")]
        print("Open jobs:", len(ids))
        print("Matched:", match_jobs(conn, ids))
