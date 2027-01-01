CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE snapshots (
    id         text PRIMARY KEY,
    source     text NOT NULL,
    commit_sha text,
    tar        bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE runs (
    id          text PRIMARY KEY,
    request     jsonb NOT NULL,
    status      text NOT NULL DEFAULT 'queued',
    snapshot_id text REFERENCES snapshots (id),
    detail      jsonb NOT NULL DEFAULT '{}',
    provider    text NOT NULL,
    cost_usd    double precision NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);

CREATE TABLE step_results (
    run_id  text NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    attempt int NOT NULL,
    ordinal int NOT NULL,
    data    jsonb NOT NULL,
    PRIMARY KEY (run_id, attempt, ordinal)
);

CREATE TABLE run_events (
    run_id text NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    seq    int NOT NULL,
    type   text NOT NULL,
    data   jsonb NOT NULL,
    at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE llm_calls (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id        text NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    node          text NOT NULL,
    model         text NOT NULL,
    tier          text NOT NULL,
    input_tokens  int NOT NULL,
    cached_tokens int NOT NULL,
    output_tokens int NOT NULL,
    cost_usd      double precision NOT NULL,
    latency_ms    int NOT NULL,
    status        text NOT NULL,
    cache_hit     boolean NOT NULL,
    at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE llm_cache (
    key      text PRIMARY KEY,
    response jsonb NOT NULL,
    usage    jsonb NOT NULL,
    at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE chunks (
    snapshot_id text NOT NULL REFERENCES snapshots (id) ON DELETE CASCADE,
    path        text NOT NULL,
    start_line  int NOT NULL,
    end_line    int NOT NULL,
    content     text NOT NULL,
    -- Punctuation is split so that "app.py" and "python_dotenv" are found by their parts.
    tsv         tsvector GENERATED ALWAYS AS (
        to_tsvector('simple', regexp_replace(path || ' ' || content, '[^[:alnum:]]+', ' ', 'g'))
    ) STORED,
    embedding   vector,
    PRIMARY KEY (snapshot_id, path, start_line)
);

CREATE INDEX chunks_tsv ON chunks USING gin (tsv);
