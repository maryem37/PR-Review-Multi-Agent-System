-- Link approval records to immutable audit events by the hypertable key.
CREATE UNIQUE INDEX IF NOT EXISTS agent_events_review_time_event_key
    ON agent_events (review_id, occurred_at, event_id);

CREATE TABLE IF NOT EXISTS approval_requests (
    review_id text PRIMARY KEY,
    repository text NOT NULL,
    pull_request_number integer NOT NULL CHECK (pull_request_number > 0),
    findings jsonb NOT NULL,
    global_confidence double precision NOT NULL
        CHECK (global_confidence >= 0 AND global_confidence <= 1),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    queue_event_at timestamptz NOT NULL,
    queue_event_id bigint NOT NULL,
    CONSTRAINT approval_requests_queue_event_fk
        FOREIGN KEY (review_id, queue_event_at, queue_event_id)
        REFERENCES agent_events (review_id, occurred_at, event_id)
);

CREATE INDEX IF NOT EXISTS approval_requests_pending_idx
    ON approval_requests (created_at, review_id)
    WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS approval_decisions (
    review_id text PRIMARY KEY
        REFERENCES approval_requests (review_id) ON DELETE CASCADE,
    decision text NOT NULL CHECK (decision IN ('approved', 'rejected')),
    actor text NOT NULL CHECK (length(btrim(actor)) > 0),
    decided_at timestamptz NOT NULL,
    reason text NOT NULL CHECK (length(btrim(reason)) > 0),
    audit_event_at timestamptz NOT NULL,
    audit_event_id bigint NOT NULL,
    CONSTRAINT approval_decisions_audit_event_fk
        FOREIGN KEY (review_id, audit_event_at, audit_event_id)
        REFERENCES agent_events (review_id, occurred_at, event_id)
);
