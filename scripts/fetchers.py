import csv
import io
import json
import re
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT = 30
MIN_SECONDS_BETWEEN_REQUESTS = 1.0
TECHMAP_CATEGORIES = ["software", "devops", "data-science", "frontend"]

_last_request = 0.0


def polite_get(url):
    """GET with at most one request per second from this worker."""
    global _last_request
    wait = MIN_SECONDS_BETWEEN_REQUESTS - (time.monotonic() - _last_request)
    if wait > 0:
        time.sleep(wait)
    try:
        response = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": "job-radar/0.1"})
    finally:
        _last_request = time.monotonic()
    response.raise_for_status()
    return response


def fetch_greenhouse(ats_id):
    url = f"https://boards-api.greenhouse.io/v1/boards/{ats_id}/jobs?content=true"
    return polite_get(url).json()["jobs"]


def fetch_comeet(ats_id):
    # ats_id looks like "gett/A0.002" (company slug / company code)
    page = polite_get(f"https://www.comeet.com/jobs/{ats_id}").text

    # the jobs are a JSON list inside the page, right after this variable name
    marker = page.find("COMPANY_POSITIONS_DATA =")
    if marker == -1:
        raise ValueError("no jobs data in the Comeet page (the company may have left Comeet)")
    start = page.index("[", marker)
    positions, _ = json.JSONDecoder().raw_decode(page, start)
    return positions


def fetch_techmap(ats_id=None):
    # Techmap publishes the jobs it collects as one CSV per category, updated daily
    rows = []
    for category in TECHMAP_CATEGORIES:
        url = f"https://raw.githubusercontent.com/mluggy/techmap/main/jobs/{category}.csv"
        text = polite_get(url).content.decode("utf-8-sig")
        rows.extend(csv.DictReader(io.StringIO(text)))
    return rows


SHEET_ID_RE = re.compile(r"/spreadsheets/d/([\w-]+)")
GID_RE = re.compile(r"[#&?]gid=(\d+)")


def sheet_csv_url(url):
    """Turn a Google Sheets link into the link that downloads it as CSV."""
    gid = GID_RE.search(url)
    tab = f"&gid={gid.group(1)}" if gid else ""
    if "/spreadsheets/d/e/" in url:  # a "Publish to web" link
        return url.split("/pub")[0] + "/pub?output=csv" + tab
    sheet_id = SHEET_ID_RE.search(url)
    if not sheet_id:
        raise ValueError(f"not a Google Sheets link: {url}")
    return f"https://docs.google.com/spreadsheets/d/{sheet_id.group(1)}/export?format=csv{tab}"


# Sheets and Excel files are returned as a list of tables, each a list of rows (lists of cells).
# The header row is found later, because some sheets have a title block above the table.

def fetch_sheet(url):
    response = polite_get(sheet_csv_url(url))
    # a private sheet answers with Google's login page instead of CSV
    if "text/csv" not in response.headers.get("Content-Type", ""):
        raise ValueError("the sheet is not shared as 'anyone with the link can view'")
    return [list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))]


def fetch_excel(folder):
    """Every .xlsx and .csv file in the folder (first tab of each workbook)."""
    tables = []
    for path in sorted((ROOT / folder).glob("*")):
        if path.name.startswith("~$"):  # Excel's lock file while the workbook is open
            continue
        if path.suffix.lower() == ".xlsx":
            table = pd.read_excel(path, dtype=str, header=None)
            tables.append(table.astype(object).where(table.notna(), None).values.tolist())
        elif path.suffix.lower() == ".csv":
            tables.append(list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig")))))
    return tables


TELEGRAM_TEXT_RE = re.compile(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)
TELEGRAM_TIME_RE = re.compile(r'<time datetime="([^"]+)"')


def fetch_telegram(channel):
    """The last ~20 posts of a public channel, from Telegram's public web preview (t.me/s/...),
    as (post html, post time) pairs."""
    page = polite_get(f"https://t.me/s/{channel}").text
    posts = []
    for message in page.split('class="tgme_widget_message_wrap')[1:]:
        text = TELEGRAM_TEXT_RE.search(message)
        posted = TELEGRAM_TIME_RE.search(message)
        if text:
            posts.append((text.group(1), posted.group(1) if posted else None))
    return posts


EYEING_JOB_URL_RE = re.compile(r"<loc>(https://eyeing\.app/jobs/([a-z0-9-]+)-(\d+))</loc>")
EYEING_MAX_PAGES_PER_SCAN = 400


def fetch_eyeing(ats_id=None):
    """eyeing.app lists ~5,000 jobs. Its robots.txt allows the job pages but not its API, so:
    read the sitemap (one request), guess from each address's title whether the job may fit,
    and open only those we have never opened, newest first, at most 400 per scan.
    Job pages show no publish date, but the numbers in the addresses only grow: a job whose
    number is above every number we opened before was added since the last scan."""
    # imported here: the matcher's rules decide which pages are worth opening
    from db import connect
    from matcher import PROFILE
    from normalize import SENIOR_TITLE, classify_role

    sitemap = polite_get("https://eyeing.app/sitemap.xml").text
    with connect() as conn:
        opened_before = {row["external_id"] for row in conn.execute(
            "SELECT external_id FROM job_postings WHERE ats_type = 'eyeing'")}

    candidates = []
    for url, slug, job_id in EYEING_JOB_URL_RE.findall(sitemap):
        title = slug.replace("-", " ")
        if job_id in opened_before or SENIOR_TITLE.search(title):
            continue
        if classify_role(title) in PROFILE["roles"]:
            candidates.append((int(job_id), url))

    newest_before = max((int(i) for i in opened_before), default=None)
    pages = []
    for job_id, url in sorted(candidates, reverse=True)[:EYEING_MAX_PAGES_PER_SCAN]:
        try:
            pages.append({"id": str(job_id), "url": url, "html": polite_get(url).text,
                          "is_new": newest_before is not None and job_id > newest_before})
        except requests.HTTPError:
            continue  # removed since the sitemap was built
    print(f"Eyeing: {len(candidates)} pages to open, opened {len(pages)}")
    return pages


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "comeet": fetch_comeet,
    "techmap": fetch_techmap,
    "sheet": fetch_sheet,
    "excel": fetch_excel,
    "telegram": fetch_telegram,
    "eyeing": fetch_eyeing,
}
