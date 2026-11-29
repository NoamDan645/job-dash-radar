-- The day the source says the job was posted. Aggregators (Secret Hunter, Telegram, Excel)
-- keep old jobs around, so the Matcher hides those older than the profile allows.
ALTER TABLE job_postings ADD COLUMN posted_at DATE;
