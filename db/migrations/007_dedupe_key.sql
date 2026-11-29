-- The same job often arrives from several sources (Comeet, Techmap, Telegram...).
-- dedupe_key = company (without "Ltd", "Technologies"...) + title, both lowercase.
-- The site shows one job per key and hides all of them once I acted on one.
ALTER TABLE job_postings ADD COLUMN dedupe_key TEXT GENERATED ALWAYS AS (
    lower(regexp_replace(coalesce(company_name, ''),
                         '[\s,]*(ltd|inc|technologies|technology|systems|group|israel)\.?\s*$', '', 'i'))
    || '|' || lower(regexp_replace(trim(title), '\s+', ' ', 'g'))
) STORED;

CREATE INDEX job_postings_dedupe_key_idx ON job_postings (dedupe_key);
