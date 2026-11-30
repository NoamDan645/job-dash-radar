-- 'junior', 'mid', 'senior' or 'unknown', from the title, the level and the years asked for.
-- The site shows it as a tag and can show only jobs known to be junior.
ALTER TABLE job_postings ADD COLUMN seniority VARCHAR(10);
CREATE INDEX job_postings_seniority_idx ON job_postings (seniority);
