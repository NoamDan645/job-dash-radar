"""Turn raw jobs from each source into one shape that the rest of the system understands."""

import hashlib
import html
import re
from datetime import date, datetime

YEARS_RE = re.compile(r"(\d+)(?:\s*[-–]\s*\d+)?\+?\s*years?", re.IGNORECASE)

# Greenhouse boards are worldwide, so we keep only jobs that look like Israel
ISRAEL_PLACES = [
    "israel", "tel aviv", "tel-aviv", "herzliya", "herzelia", "haifa", "jerusalem", "petah tikva",
    "petach tikva", "petah tiqva", "ramat gan", "raanana", "ra'anana", "netanya", "kfar saba",
    "hod hasharon", "rehovot", "yokneam", "yoqneam", "beer sheva", "be'er sheva", "rosh haayin",
    "rosh ha'ayin", "modiin", "caesarea", "airport city", "ness ziona", "givatayim", "holon",
    "bnei brak", "or yehuda", "yehud", "ramat hasharon",
]


def word_pattern(words):
    """A regex that finds any of the words as whole words ("sre" but not inside "presales")."""
    parts = []
    for word in words:
        part = re.escape(word)
        if word[0].isalnum():
            part = r"(?<!\w)" + part
        if word[-1].isalnum():
            part = part + r"(?!\w)"
        parts.append(part)
    return re.compile("|".join(parts), re.IGNORECASE)


ROLE_PATTERNS = [
    ("fullstack", word_pattern([
        "full stack", "fullstack", "full-stack", "פול סטאק", "פולסטאק", "פול-סטאק",
    ])),
    ("data", word_pattern([
        "data engineer", "data engineering", "data platform", "data infrastructure", "big data",
        "etl", "analytics engineer", "data developer", "dataops", "data integration",
        "data pipeline", "מהנדס דאטה", "מהנדסת דאטה", "הנדסת נתונים",
    ])),
    ("analyst", word_pattern([
        "data analyst", "data analytics", "bi", "business intelligence", "power bi", "tableau",
        "product analyst", "אנליסט נתונים", "אנליסט/ית נתונים", "אנליסט דאטה", "אנליסט/ית דאטה",
        "דאטה אנליסט", "מנתח נתונים", "מנתח/ת נתונים",
    ])),
    ("devops", word_pattern([
        "devops", "dev ops", "devsecops", "sre", "site reliability", "cloud engineer",
        "cloud developer", "cloud operations", "platform engineer", "infrastructure engineer",
        "infra engineer", "production engineer", "kubernetes", "noc", "דבאופס", "דב אופס",
    ])),
    ("qa", word_pattern([
        "qa", "quality assurance", "tester", "testing", "test engineer", "test automation",
        "automation engineer", "automation developer", "sdet", "בודק", "בודקת", "בודק/ת",
        "בודקי/ות", "בדיקות", "בדיקות תוכנה", "מפתח/ת אוטומציה", "מפתח אוטומציה",
    ])),
    ("embedded", word_pattern([
        "embedded", "firmware", "low level", "low-level", "rtos", "bsp", "linux kernel",
        "device drivers", "אמבדד",
    ])),
    ("ai", word_pattern([
        "ai", "genai", "gen ai", "generative ai", "llm", "machine learning", "ml engineer",
        "mlops", "deep learning", "nlp", "forward deployed", "בינה מלאכותית",
    ])),
]

# Not a tech role at all, whatever else the title says ("AI Sales Manager", "Help Desk")
NOT_TECH = word_pattern([
    "sales", "marketing", "recruiter", "recruitment", "talent", "hr", "human resources",
    "finance", "legal", "counsel", "accountant", "bookkeeper", "account executive",
    "account manager", "customer success", "help desk", "helpdesk", "service desk",
    "social media", "copywriter", "content", "designer", "creative", "clinical", "medical",
    "מכירות", "שיווק", "גיוס", "משאבי אנוש", "כספים",
    "הנהלת חשבונות", "שירות לקוחות", "הלפ דסק",
])

# A generic "developer" title is backend only if it isn't one of these
NOT_BACKEND = word_pattern([
    "frontend", "front-end", "front end", "react", "angular", "vue", "mobile", "ios", "android",
    "embedded", "firmware",
    "hardware", "fpga", "asic", "chip", "vlsi", "rtl", "dsp", "rf", "verification", "validation",
    "qa", "test", "tester", "testing", "automation", "algo", "algorithm", "algorithms", "research",
    "researcher", "scientist", "analyst", "designer", "ux", "ui", "product", "sales", "presales",
    "pre-sales", "support", "solutions", "customer", "implementation", "integration", "bi",
    "salesforce", "sap", "erp", "crm", "game", "unity", "computer vision", "machine learning",
    "ml", "deep learning", "nlp", "kernel", "drivers", "security researcher", "penetration",
    "helpdesk", "technician", "בודק", "בודקת", "בדיקות", "חומרה", "אנליסט", "מעצב", "תמיכה",
    "מכירות", "הטמעה", "אלגוריתמים",
])

BACKEND = word_pattern([
    "backend", "back-end", "back end", "server side", "server-side", "software engineer",
    "software developer", "software engineering", "software development", "software", "sde",
    "developer", "programmer", "python", "java",
    "golang", "node", "node.js", "nodejs", ".net", "c#", "c++", "scala", "rust", "ruby", "php",
    "microservices", "מפתח", "מפתחת", "מתכנת", "מתכנתת", "תוכנה",
])


# Seniority, from the title, the level the source gives and the years the text asks for
SENIOR_TITLE = word_pattern([
    "senior", "sr", "sr.", "lead", "leader", "staff", "principal", "manager", "management",
    "head", "director", "architect", "vp", "chief", "expert", "distinguished", "fellow", "iii",
    "experienced", "vice president", "president", "phd", "בכיר", "בכירה", "ראש צוות", "מנהל",
    "מנהלת", "ארכיטקט", "מנוסה", "מנוסה/ת",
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


def seniority_of(title, level, years):
    """'senior', 'junior', 'mid' (2 years or a mid level) or 'unknown' (nothing says)."""
    level = level or ""
    junior_level = bool(JUNIOR_LEVEL.search(level))
    if (SENIOR_TITLE.search(title) or (SENIOR_LEVEL.search(level) and not junior_level)
            or (years is not None and years >= 3)):
        return "senior"
    if (JUNIOR_TITLE.search(title) or STUDENT_TITLE.search(title) or junior_level
            or (years is not None and years <= 1)):
        return "junior"
    if years == 2 or MID_LEVEL.search(level):
        return "mid"
    return "unknown"


def classify_role(title):
    if NOT_TECH.search(title):
        return None
    for role, pattern in ROLE_PATTERNS:
        if pattern.search(title):
            return role
    if NOT_BACKEND.search(title):
        return None
    if BACKEND.search(title):
        return "backend"
    return None


def html_to_text(raw):
    text = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", html.unescape(text))


HEBREW_YEARS_RE = re.compile(r"(\d+)(?:\s*(?:[-–]|עד)\s*\d+)?\s*\+?\s*(?:שנות|שנים|שנ['׳])")
HEBREW_TWO_YEARS_RE = re.compile(r"שנתיים")
HEBREW_ONE_YEAR_RE = re.compile(r"(?:שנת|שנה)\s+(?:ניסיון|נסיון)|ניסיון\s+של\s+שנה")
NO_EXPERIENCE_RE = re.compile(
    r"ללא ניסיון|ללא צורך בניסיון|אין צורך בניסיון|no (?:prior |previous )?experience",
    re.IGNORECASE,
)


def extract_min_years(text):
    """The years of experience the text asks for, in English or Hebrew: "3+ years",
    "2-3 שנות ניסיון", "שנתיים", "ללא ניסיון" (0). The first one mentioned wins,
    since an ad usually opens with its main requirement."""
    if not text:
        return None
    found = [(m.start(), int(m.group(1))) for m in YEARS_RE.finditer(text)]
    found += [(m.start(), int(m.group(1))) for m in HEBREW_YEARS_RE.finditer(text)]
    found += [(m.start(), 2) for m in HEBREW_TWO_YEARS_RE.finditer(text)]
    found += [(m.start(), 1) for m in HEBREW_ONE_YEAR_RE.finditer(text)]
    found += [(m.start(), 0) for m in NO_EXPERIENCE_RE.finditer(text)]
    # "founded 20 years ago" is not a requirement
    found = [(position, years) for position, years in found if years <= 15]
    return min(found)[1] if found else None


DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%m/%d/%Y"]


def parse_date(value):
    """The day a job was posted, from "2026-11-29", "2026-11-29 16:03:58", "29/11/2026"..."""
    text = cell(value)
    if not text:
        return None
    text = text[:10]
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def is_israel(location):
    location = location.lower()
    return any(place in location for place in ISRAEL_PLACES)


def make_content_hash(job):
    text = "|".join(str(job[k] or "") for k in ("title", "city", "description"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def finish(job):
    """Add the fields that every source computes the same way."""
    job.setdefault("source_key", None)
    job.setdefault("posted_at", None)
    job["title"] = job["title"].strip()
    job["min_years_experience"] = extract_min_years(html_to_text(job["description"]))
    job["role_family"] = classify_role(job["title"])
    job["seniority"] = seniority_of(job["title"], job["level"], job["min_years_experience"])
    if job["company_id"]:
        job["job_id"] = f"{job['ats_type']}:{job['company_id']}:{job['external_id']}"
    elif job["source_key"]:
        job["job_id"] = f"{job['ats_type']}:{job['source_key']}:{job['external_id']}"
    else:
        job["job_id"] = f"{job['ats_type']}:{job['external_id']}"
    job["content_hash"] = make_content_hash(job)
    return job


def comeet_description(details):
    return "".join(f"<h3>{s.get('name')}</h3>{s['value']}" for s in details or [] if s.get("value"))


def normalize_greenhouse(raw_jobs, company):
    jobs = []
    for raw in raw_jobs:
        location = ((raw.get("location") or {}).get("name") or "").strip()
        if not is_israel(location):
            continue
        jobs.append(finish({
            "ats_type": "greenhouse",
            "company_id": company["company_id"],
            "company_name": company.get("name"),
            "external_id": str(raw["id"]),
            "title": raw["title"],
            "city": location.split(",")[0].strip(),
            "level": None,
            "work_mode": "Remote" if "remote" in location.lower() else None,
            "url": raw["absolute_url"],
            "description": html.unescape(raw.get("content") or ""),
            "posted_at": parse_date(raw.get("first_published")),
        }))
    return jobs


def normalize_comeet(raw_jobs, company):
    jobs = []
    for raw in raw_jobs:
        location = raw.get("location") or {}
        if location.get("country") != "IL":
            continue
        jobs.append(finish({
            "ats_type": "comeet",
            "company_id": company["company_id"],
            "company_name": raw.get("company_name") or company.get("name"),
            "external_id": raw["uid"],
            "title": raw["name"],
            "city": location.get("city"),
            "level": raw.get("experience_level"),
            "work_mode": raw.get("workplace_type"),
            "url": raw.get("url_active_page") or raw.get("url_comeet_hosted_page"),
            "description": comeet_description((raw.get("custom_fields") or {}).get("details")),
            "posted_at": parse_date(raw.get("time_updated")),
        }))
    return jobs


def normalize_techmap(rows, company=None):
    jobs = []
    for row in rows:
        clean_url = row["url"].split("?")[0]
        # Comeet jobs come from our own Comeet worker, with the full description
        if "comeet.com" in clean_url:
            continue
        jobs.append(finish({
            "ats_type": "techmap",
            "company_id": None,
            "company_name": row["company"],
            "external_id": hashlib.sha1(clean_url.encode("utf-8")).hexdigest()[:16],
            "title": row["title"],
            "city": row["city"],
            "level": row["level"],
            "work_mode": None,
            "url": row["url"],
            "description": None,
            "posted_at": parse_date(row.get("updated")),
        }))
    return jobs


# Sheets and Excel files have whatever headers their author chose, in Hebrew or English.
# We look for these names: first an exact match, then a header that contains one of them.
COLUMN_ALIASES = {
    "url": ["url", "link", "apply", "apply link", "apply url", "job link", "job url", "לינק",
            "קישור", "קישור למשרה", "לינק למשרה", "קישור להגשה", "לינק להגשה"],
    "title": ["title", "job title", "position", "role", "job", "job name", "תפקיד", "משרה",
              "שם משרה", "שם המשרה", "כותרת", "שם תפקיד", "שם התפקיד"],
    "company": ["company", "company name", "employer", "organization", "חברה", "שם חברה",
                "שם החברה", "מעסיק", "ארגון"],
    "city": ["city", "location", "עיר", "מיקום", "אזור", "כתובת"],
    "description": ["description", "details", "job description", "requirements", "skills",
                    "תיאור", "תיאור משרה", "תיאור המשרה", "פרטים", "דרישות", "כישורים"],
    "level": ["level", "seniority", "experience level", "רמה", "ותק", "רמת ניסיון"],
    "posted": ["date", "posted", "posted time", "posted date", "date posted", "publish date",
               "תאריך", "תאריך פרסום", "פורסם"],
    # "open" or "closed": the daily agent checks whether each job is still open
    "status": ["status", "job status", "סטטוס", "מצב"],
    # the day the agent found the job (not its publish date)
    "found": ["found_date", "found date", "found", "נמצא", "תאריך מציאה"],
}


def cell(value):
    text = str(value).strip() if value is not None else ""
    return None if text.lower() in ("", "nan", "none") else text


def find_columns(headers):
    """Map each field to the index of its column, e.g. {"title": 0, "url": 6}."""
    names = [(cell(h) or "").lower() for h in headers]
    found = {}
    for exact in (True, False):
        for field, aliases in COLUMN_ALIASES.items():
            if field in found:
                continue
            for index, name in enumerate(names):
                if not name or index in found.values():
                    continue
                if (name in aliases) if exact else any(len(a) > 3 and a in name for a in aliases):
                    found[field] = index
                    break
    return found


def find_header(table):
    """The first row that names a title column and a link or company column."""
    for index, row in enumerate(table[:50]):
        columns = find_columns(row)
        if "title" in columns and ("url" in columns or "company" in columns):
            return index, columns
    return None, None


def normalize_table(tables, company, ats_type):
    source = company["source_key"]
    jobs = []
    found_any_header = False
    for table in tables:
        header_index, columns = find_header(table)
        if header_index is None:
            print(f"{source}: skipped a table with no header row (title + link or company)")
            continue
        found_any_header = True
        for row in table[header_index + 1:]:
            jobs.extend(table_row_to_job(row, columns, source, ats_type))
    if tables and not found_any_header:
        raise ValueError("no header row found: need a title column and a link or company column")
    return jobs


def table_row_to_job(row, columns, source, ats_type):
    def get(field):
        index = columns.get(field)
        return cell(row[index]) if index is not None and index < len(row) else None

    title = get("title")
    if not title:
        return []
    url = get("url")
    if url and not re.match(r"https?://", url, re.IGNORECASE):
        url = None
    key = url or f"{get('company')}|{title}|{get('city')}"
    return [finish({
        "ats_type": ats_type,
        "company_id": None,
        "company_name": get("company"),
        "source_key": source,
        "external_id": hashlib.sha1(key.encode("utf-8")).hexdigest()[:16],
        "title": title,
        "city": get("city"),
        "level": get("level"),
        "work_mode": None,
        "url": url,
        "description": get("description"),
        "posted_at": parse_date(get("posted")),
        "is_closed": (get("status") or "").lower() in ("closed", "סגורה", "סגור"),
    })]


def strip_tags(raw):
    return html.unescape(re.sub(r"<[^>]+>", "", raw or "")).replace("‎", "").strip()


def normalize_telegram(posts, company):
    """Goozali-style digest posts: one item per job, each starting with 🔹:
        🔹 <a href="job link">Title</a>
        🏢 Company · 📍 City · 🧑 No experience required
    """
    # one source_key for every channel, so a job posted in two channels is saved once
    source = "telegram"
    jobs = []
    for post, posted in posts:
        for item in post.split("🔹")[1:]:
            lines = [strip_tags(line) for line in re.split(r"<br\s*/?>", item)]
            title = lines[0] if lines else None
            if not title:
                continue
            link = re.search(r'href="([^"]+)"', item.split("<br")[0])
            url = html.unescape(link.group(1)) if link else None
            details = next((line for line in lines[1:] if "🏢" in line or "📍" in line), "")
            company_name = re.search(r"🏢\s*([^·📍🧑]+)", details)
            city = re.search(r"📍\s*([^·🧑]+)", details)
            jobs.append(finish({
                "ats_type": "telegram",
                "company_id": None,
                "company_name": company_name.group(1).strip() if company_name else None,
                "source_key": source,
                "external_id": hashlib.sha1((url or title + details).encode("utf-8")).hexdigest()[:16],
                "title": title,
                "city": city.group(1).strip() if city else None,
                "level": "entry" if "no experience" in details.lower() else None,
                "work_mode": None,
                "url": url,
                "description": None,
                "posted_at": parse_date(posted),
            }))
    return jobs


EYEING_LABELS = ["Status", "Employment type", "Workplace", "Location", "Requirements",
                 "Sign in to apply"]


def normalize_eyeing(pages, company=None):
    """A job page reads: <title>Junior Software Engineer at Riverside.fm | Eyeing</title> and
    "Status active Employment type full time Workplace on site Location Israel Requirements ..."."""
    jobs = []
    for page in pages:
        title_tag = re.search(r"<title>(.*?) \| Eyeing</title>", page["html"], re.S)
        if not title_tag:
            continue
        title, _, company_name = html.unescape(title_tag.group(1)).rpartition(" at ")
        text = html_to_text(re.sub(r"<script.*?</script>|<style.*?</style>", " ", page["html"], flags=re.S))
        fields = {}
        for label, next_label in zip(EYEING_LABELS, EYEING_LABELS[1:]):
            found = re.search(re.escape(label) + r" (.*?) " + re.escape(next_label), text)
            fields[label] = cell(found.group(1)) if found else None
        jobs.append(finish({
            "ats_type": "eyeing",
            "company_id": None,
            "company_name": company_name or None,
            "external_id": page["id"],
            "title": title or company_name,
            "city": fields["Location"],
            "level": None,
            "work_mode": fields["Workplace"] if fields["Workplace"] != "—" else None,
            "url": page["url"],
            "description": fields["Requirements"],
            "is_closed": (fields["Status"] or "active") != "active",
            # added to Eyeing since the last scan (see fetch_eyeing); older ones stay unknown
            "posted_at": date.today() if page.get("is_new") else None,
        }))
    return jobs


NORMALIZERS = {
    "greenhouse": normalize_greenhouse,
    "comeet": normalize_comeet,
    "techmap": normalize_techmap,
    "telegram": normalize_telegram,
    "eyeing": normalize_eyeing,
    "sheet": lambda tables, company: normalize_table(tables, company, "sheet"),
    "excel": lambda tables, company: normalize_table(tables, company, "excel"),
}
