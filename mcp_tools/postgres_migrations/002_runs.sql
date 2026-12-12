CREATE SEQUENCE retail.executor_ids AS integer;
CREATE TABLE retail.web_runs (
    run_id text PRIMARY KEY,
    account_id text NOT NULL REFERENCES retail.auth_accounts(id),
    session_id text NOT NULL REFERENCES retail.web_session_recovery(session_id),
    entry text NOT NULL DEFAULT 'web.turns',
    idempotency_key text NOT NULL,
    request_hash text NOT NULL,
    attempt_id text NOT NULL UNIQUE,
    executor_id integer NOT NULL,
    status text NOT NULL CHECK (status IN ('running','completed','review_required')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(account_id,session_id,entry,idempotency_key)
);
CREATE UNIQUE INDEX web_active_session ON retail.web_runs(session_id) WHERE status='running';

CREATE FUNCTION retail.executor_live(integer) RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT EXISTS (SELECT FROM pg_catalog.pg_locks
        WHERE locktype='advisory' AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
        AND classid=183320711 AND objid=$1::oid AND objsubid=2 AND granted AND mode='ExclusiveLock')
$$;
