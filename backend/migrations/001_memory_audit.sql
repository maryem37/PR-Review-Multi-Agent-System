-- Extensions live in public so dropping an integration-test schema does not remove them.

CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE EXTENSION IF NOT EXISTS vector;

CREATE EXTENSION IF NOT EXISTS vectorscale;

CREATE TABLE IF NOT EXISTS code_chunks (
    chunk_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    repository text NOT NULL,
    source_revision text NOT NULL,
    path text NOT NULL,
    chunk_index integer NOT NULL,
    content text NOT NULL,
    embedding vector(256) NOT NULL,
    search_document tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    last_indexed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (repository, source_revision, path, chunk_index)
);

CREATE INDEX IF NOT EXISTS code_chunks_embedding_diskann_idx
    ON code_chunks USING diskann (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS code_chunks_search_gin_idx
    ON code_chunks USING gin (search_document);

CREATE TABLE IF NOT EXISTS agent_events (
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    event_id bigint GENERATED ALWAYS AS IDENTITY,
    repository text NOT NULL,
    review_id text NOT NULL,
    pull_request_number integer NOT NULL,
    event_type text NOT NULL,
    agent_type text,
    provider text,
    model text,
    input_tokens bigint NOT NULL DEFAULT 0,
    output_tokens bigint NOT NULL DEFAULT 0,
    cost_usd numeric(12, 6) NOT NULL DEFAULT 0,
    PRIMARY KEY (occurred_at, event_id)
);

SELECT create_hypertable(
    'agent_events', 'occurred_at',
    chunk_time_interval => INTERVAL '1 day',
    if_not_exists => TRUE
);

CREATE OR REPLACE FUNCTION reject_agent_event_update()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'agent_events is append-only';
END;
$$;

DROP TRIGGER IF EXISTS agent_events_no_update ON agent_events;

CREATE TRIGGER agent_events_no_update
BEFORE UPDATE ON agent_events
FOR EACH ROW EXECUTE FUNCTION reject_agent_event_update();

DROP TRIGGER IF EXISTS agent_events_no_truncate ON agent_events;

CREATE TRIGGER agent_events_no_truncate
BEFORE TRUNCATE ON agent_events
FOR EACH STATEMENT EXECUTE FUNCTION reject_agent_event_update();

SELECT add_retention_policy(
    'agent_events', drop_after => INTERVAL '30 days',
    schedule_interval => INTERVAL '1 day', if_not_exists => TRUE
);

CREATE MATERIALIZED VIEW IF NOT EXISTS agent_event_cost_monthly
WITH (timescaledb.continuous) AS
SELECT time_bucket(INTERVAL '1 month', occurred_at) AS month_start,
       repository, provider, model,
       sum(cost_usd) AS total_cost_usd,
       count(*) AS event_count
FROM agent_events
GROUP BY month_start, repository, provider, model
WITH NO DATA;

SELECT add_continuous_aggregate_policy(
    'agent_event_cost_monthly',
    start_offset => INTERVAL '12 months',
    end_offset => INTERVAL '1 hour',
    schedule_interval => INTERVAL '1 hour',
    if_not_exists => TRUE
);

CREATE OR REPLACE FUNCTION purge_expired_code_chunks(job_id integer, config jsonb)
RETURNS void
LANGUAGE plpgsql
SET search_path FROM CURRENT
AS $$
BEGIN
    DELETE FROM code_chunks
    WHERE last_indexed_at < clock_timestamp() - INTERVAL '30 days';
END;
$$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM timescaledb_information.jobs
        WHERE proc_schema = current_schema()
          AND proc_name = 'purge_expired_code_chunks'
    ) THEN
        PERFORM add_job(
            (format('%I.%I', current_schema(), 'purge_expired_code_chunks'))::regproc,
            INTERVAL '1 day'
        );
    END IF;
END;
$$;
