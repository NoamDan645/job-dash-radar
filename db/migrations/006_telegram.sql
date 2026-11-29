-- Public Telegram channels that post job digests (for example Goozali's channels)
ALTER TABLE job_postings DROP CONSTRAINT job_postings_ats_type_check;
ALTER TABLE job_postings ADD CONSTRAINT job_postings_ats_type_check
    CHECK (ats_type IN ('greenhouse', 'comeet', 'techmap', 'excel', 'sheet', 'telegram'));
