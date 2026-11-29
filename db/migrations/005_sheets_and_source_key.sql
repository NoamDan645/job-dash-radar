-- Google Sheets as a source, and source_key to tell apart sources of the same type
-- (two sheets are both ats_type = 'sheet', and neither has a company_id)
ALTER TABLE job_postings DROP CONSTRAINT job_postings_ats_type_check;
ALTER TABLE job_postings ADD CONSTRAINT job_postings_ats_type_check
    CHECK (ats_type IN ('greenhouse', 'comeet', 'techmap', 'excel', 'sheet'));
ALTER TABLE job_postings ADD COLUMN source_key TEXT;

ALTER TABLE scan_runs ADD COLUMN source_key TEXT;
