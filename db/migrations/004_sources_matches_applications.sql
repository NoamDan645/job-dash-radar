-- Jobs can come from sources that are not an ATS (Techmap job lists, Excel files).
-- Those jobs have a company name but no row in companies.
ALTER TABLE job_postings DROP CONSTRAINT job_postings_ats_type_check;
ALTER TABLE job_postings ADD CONSTRAINT job_postings_ats_type_check
    CHECK (ats_type IN ('greenhouse', 'comeet', 'techmap', 'excel'));
ALTER TABLE job_postings ALTER COLUMN company_id DROP NOT NULL;
ALTER TABLE job_postings ADD COLUMN company_name TEXT;

CREATE INDEX job_postings_status_idx ON job_postings (status, first_seen_at DESC);

-- History: opened, changed, closed, reopened
CREATE TABLE job_events (
    event_id BIGSERIAL PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES job_postings (job_id),
    event_type VARCHAR(20) NOT NULL CHECK (event_type IN ('opened', 'changed', 'closed', 'reopened')),
    happened_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per scan of one company (or of a whole source like Techmap)
CREATE TABLE scan_runs (
    scan_id BIGSERIAL PRIMARY KEY,
    ats_type VARCHAR(50) NOT NULL,
    company_id TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    jobs_seen INT,
    jobs_opened INT,
    jobs_closed INT,
    error TEXT
);

-- Jobs that fit the user's profile, with a score and the reason for it
CREATE TABLE job_matches (
    user_id INT NOT NULL DEFAULT 1,
    job_id TEXT NOT NULL REFERENCES job_postings (job_id),
    score SMALLINT NOT NULL,
    reason TEXT,
    matched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, job_id)
);

-- What the user did with a job: saved it, applied, got an interview...
CREATE TABLE applications (
    user_id INT NOT NULL DEFAULT 1,
    job_id TEXT NOT NULL REFERENCES job_postings (job_id),
    status VARCHAR(20) NOT NULL
        CHECK (status IN ('saved', 'applied', 'interview', 'offer', 'rejected', 'not_relevant')),
    notes TEXT,
    applied_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, job_id)
);
