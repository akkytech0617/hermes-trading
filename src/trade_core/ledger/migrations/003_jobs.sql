-- WP6: Job execution tracking and research read helpers

CREATE TABLE job_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_name    TEXT NOT NULL CHECK (job_name IN ('research','policy','measure','improve')),
    run_id      TEXT NOT NULL,
    started_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    finished_at TEXT NULL,
    status      TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running','success','failed')),
    error_json  TEXT NULL
);
CREATE INDEX idx_job_runs_run_id ON job_runs(run_id);
CREATE INDEX idx_job_runs_job_name_status ON job_runs(job_name, status);

INSERT INTO schema_version (version) VALUES (3);
