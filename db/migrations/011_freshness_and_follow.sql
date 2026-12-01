-- Why a job was closed: 'missing' (gone from the source's full list), 'source' (the source
-- page says it is no longer active) or 'link' (our link checker found the ad is gone).
-- A job closed by the link checker stays closed when a feed (Telegram, the agent's Excel)
-- shows the same old post again.
ALTER TABLE job_postings ADD COLUMN closed_reason VARCHAR(10)
    CHECK (closed_reason IN ('missing', 'source', 'link'));
UPDATE job_postings SET closed_reason = 'missing' WHERE status = 'closed';

-- When the link checker last opened the job's link
ALTER TABLE job_postings ADD COLUMN link_checked_at TIMESTAMPTZ;

-- 'reposted': the source shows the job again with a publish date weeks after the first one
ALTER TABLE job_events DROP CONSTRAINT job_events_event_type_check;
ALTER TABLE job_events ADD CONSTRAINT job_events_event_type_check
    CHECK (event_type IN ('opened', 'changed', 'closed', 'reopened', 'reposted'));

-- Companies I follow. company_key is the company part of dedupe_key (lowercase, without
-- "Ltd", "Technologies"...), so every source's spelling of the name finds the same row.
-- company_id is set when we found the company's Comeet or Greenhouse board: from then on
-- the daily scan reads that board directly.
CREATE TABLE followed_companies (
    user_id INT NOT NULL DEFAULT 1,
    company_key TEXT NOT NULL,
    name TEXT NOT NULL,
    company_id TEXT REFERENCES companies (company_id),
    followed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, company_key)
);

CREATE INDEX job_postings_posted_at_idx ON job_postings (posted_at DESC);
