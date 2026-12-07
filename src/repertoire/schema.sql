CREATE TABLE IF NOT EXISTS repertoire_runs (
 id INTEGER PRIMARY KEY, started_at REAL NOT NULL, ended_at REAL, outcome TEXT NOT NULL,
 source_rebuild_id TEXT, corpus_version TEXT, matcher_version TEXT, matcher_settings TEXT,
 rule_version TEXT, scoring_settings TEXT, changed_sessions INTEGER, skipped_sessions INTEGER,
 import_report TEXT, failure_detail TEXT
);
CREATE TABLE IF NOT EXISTS works (
 work_id TEXT PRIMARY KEY, source_file TEXT UNIQUE, title TEXT, display_title TEXT, page INTEGER, fingerprint TEXT
);
CREATE TABLE IF NOT EXISTS matched_sessions (
 session_id TEXT PRIMARY KEY, fingerprint TEXT, started_at REAL, ended_at REAL, matcher_version TEXT, outcome TEXT
);
CREATE TABLE IF NOT EXISTS practice_streams (
 stream_id TEXT PRIMARY KEY, session_id TEXT REFERENCES matched_sessions ON DELETE CASCADE, onsets TEXT
);
CREATE INDEX IF NOT EXISTS streams_session ON practice_streams(session_id);
CREATE TABLE IF NOT EXISTS song_match_candidates (
 candidate_id TEXT PRIMARY KEY, stream_id TEXT REFERENCES practice_streams ON DELETE CASCADE,
 method TEXT, work_id TEXT REFERENCES works, captured_start REAL, captured_end REAL,
 score_start_beat REAL, score_end_beat REAL, confidence REAL, runner_up_score REAL, margin REAL,
 aligned_notes INTEGER, missed_notes INTEGER, extra_notes INTEGER, tempo_ratio REAL, evidence TEXT,
 UNIQUE(stream_id, method)
);
CREATE TABLE IF NOT EXISTS recognized_song_spans (
 span_id INTEGER PRIMARY KEY, session_id TEXT REFERENCES matched_sessions ON DELETE CASCADE,
 work_id TEXT REFERENCES works, started_at REAL, ended_at REAL, seconds REAL CHECK(seconds>0),
 local_date TEXT, agreeing_methods INTEGER, strict INTEGER, rule_version TEXT
);
CREATE INDEX IF NOT EXISTS spans_session ON recognized_song_spans(session_id);
CREATE INDEX IF NOT EXISTS spans_month ON recognized_song_spans(substr(local_date,1,7),work_id);
CREATE TABLE IF NOT EXISTS span_candidates (
 span_id INTEGER REFERENCES recognized_song_spans ON DELETE CASCADE,
 candidate_id TEXT REFERENCES song_match_candidates ON DELETE CASCADE, PRIMARY KEY(span_id,candidate_id)
);
CREATE INDEX IF NOT EXISTS supporting_spans ON span_candidates(candidate_id);
CREATE VIEW IF NOT EXISTS monthly_song_practice AS
WITH totals AS (
 SELECT substr(local_date,1,7) AS month_key, work_id, display_title,
 sum(seconds) AS recognized_seconds, sum(seconds*strict) AS strict_seconds,
 count(DISTINCT local_date) AS days_heard, count(DISTINCT session_id) AS sessions_heard, rule_version
 FROM recognized_song_spans JOIN works USING(work_id) GROUP BY month_key,work_id
)
SELECT *, row_number() OVER (PARTITION BY month_key ORDER BY
 CASE WHEN (SELECT json_extract(scoring_settings,'$.rank_by') FROM repertoire_runs
 WHERE outcome='published' ORDER BY id DESC LIMIT 1)='days_heard' THEN days_heard END DESC,
 recognized_seconds DESC, strict_seconds DESC, days_heard DESC, work_id) AS month_rank FROM totals;
CREATE VIEW IF NOT EXISTS monthly_top_song AS SELECT * FROM monthly_song_practice WHERE month_rank=1;
