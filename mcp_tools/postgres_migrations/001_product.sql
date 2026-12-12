-- RetailResolve product schema. Apply through the PostgreSQL initializer.
CREATE SCHEMA retail;
CREATE SCHEMA retail_budget;
SET LOCAL search_path TO retail, pg_catalog;
CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY);

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE users (
    user_id TEXT PRIMARY KEY,
    email_lower TEXT NOT NULL,
    first_lower TEXT NOT NULL,
    last_lower TEXT NOT NULL,
    zip TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX idx_users_email ON users(email_lower);
CREATE INDEX idx_users_name_zip
    ON users(first_lower, last_lower, zip);
CREATE TABLE orders (
    order_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id),
    status TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
    payload TEXT NOT NULL
);
CREATE INDEX idx_orders_user ON orders(user_id);
CREATE INDEX idx_orders_status ON orders(status);
CREATE TABLE products (
    product_id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);

CREATE TABLE auth_accounts (
    id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, role TEXT NOT NULL,
    salt TEXT NOT NULL, password_hash TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE auth_customer_grants (
    account_id TEXT NOT NULL REFERENCES auth_accounts(id), customer_id TEXT NOT NULL REFERENCES users(user_id),
    PRIMARY KEY(account_id, customer_id)
);
CREATE TABLE auth_sessions (
    id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL,
    account_id TEXT NOT NULL REFERENCES auth_accounts(id),
    transport TEXT NOT NULL, expires_at BIGINT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE auth_attempts (
    bucket TEXT PRIMARY KEY, window_start BIGINT NOT NULL, count INTEGER NOT NULL
);
CREATE TABLE product_sessions (
    id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES auth_accounts(id),
    entry TEXT NOT NULL, grant_hash TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE sessions (
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL REFERENCES product_sessions(id),
    retail_user_id TEXT,
    turn_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_user_id, conv_id)
);
CREATE TABLE session_customer_grants (
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    PRIMARY KEY (client_user_id, conv_id, customer_id)
);
CREATE TABLE pending_returns (
    op_id TEXT PRIMARY KEY,
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    retail_user_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    items_json TEXT NOT NULL,
    payment_method_id TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    display_text TEXT NOT NULL,
    status TEXT NOT NULL,
    prepared_turn INTEGER NOT NULL,
    displayed_turn INTEGER,
    display_appended INTEGER NOT NULL DEFAULT 0,
    order_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    consumed_at TEXT,
    superseded_by TEXT,
    note TEXT
);
CREATE INDEX idx_pending_session
    ON pending_returns(client_user_id, conv_id, status);
CREATE TABLE return_operations (
    op_id TEXT PRIMARY KEY,
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    retail_user_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    items_json TEXT NOT NULL,
    payment_method_id TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE retail_events (
    event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    retail_user_id TEXT,
    event_type TEXT NOT NULL,
    order_id TEXT,
    op_id TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_events_session
    ON retail_events(client_user_id, conv_id, event_id);
CREATE TABLE retail_support_state (
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    format_version INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_user_id, conv_id)
);
CREATE TABLE retail_dialogue (
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (client_user_id, conv_id)
);
CREATE TABLE pending_actions (
    op_id TEXT PRIMARY KEY,
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    retail_user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    target_key TEXT NOT NULL,
    order_id TEXT,
    args_json TEXT NOT NULL,
    preview_json TEXT NOT NULL,
    amount_cents INTEGER,
    display_text TEXT NOT NULL,
    status TEXT NOT NULL,
    prepared_turn INTEGER NOT NULL,
    displayed_turn INTEGER,
    display_appended INTEGER NOT NULL DEFAULT 0,
    base_fingerprint TEXT NOT NULL,
    base_order_version INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    consumed_at TEXT,
    superseded_by TEXT,
    note TEXT
);
CREATE FUNCTION capture_pending_order_version() RETURNS trigger
LANGUAGE plpgsql SET search_path TO retail, pg_catalog AS $$
BEGIN
    SELECT version INTO NEW.base_order_version FROM orders
    WHERE order_id = NEW.order_id AND user_id = NEW.retail_user_id;
    RETURN NEW;
END
$$;

CREATE TRIGGER pending_order_version BEFORE INSERT OR UPDATE OF base_fingerprint ON pending_actions
    FOR EACH ROW EXECUTE FUNCTION capture_pending_order_version();

CREATE INDEX idx_pending_actions_session
    ON pending_actions(client_user_id, conv_id, status);
CREATE TABLE action_operations (
    op_id TEXT PRIMARY KEY,
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    retail_user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    order_id TEXT,
    args_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE confirmation_decisions (
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    turn INTEGER NOT NULL,
    op_id TEXT NOT NULL,
    approved INTEGER NOT NULL,
    source TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_user_id, conv_id, turn, op_id)
);
CREATE TABLE conversation_log (
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    turn INTEGER NOT NULL,
    role TEXT NOT NULL,
    kind TEXT NOT NULL,
    agent TEXT,
    content_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_user_id, conv_id, seq)
);
CREATE TABLE task_facts (
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    processed_turn INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_user_id, conv_id)
);
CREATE TABLE context_state (
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_user_id, conv_id)
);
CREATE TABLE request_plan (
    client_user_id TEXT NOT NULL,
    conv_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    processed_turn INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_user_id, conv_id)
);

CREATE TABLE web_grant_epochs (
        account_id TEXT PRIMARY KEY REFERENCES auth_accounts(id),
        epoch INTEGER NOT NULL DEFAULT 0 CHECK (epoch >= 0)
    );

CREATE TABLE web_session_recovery (
        session_id TEXT PRIMARY KEY REFERENCES product_sessions(id),
        storage_id TEXT NOT NULL UNIQUE,
        runtime_profile TEXT NOT NULL,
        agent_mode TEXT NOT NULL,
        language TEXT NOT NULL,
        recipe_version INTEGER NOT NULL,
        recipe_fingerprint TEXT NOT NULL,
        init_state TEXT NOT NULL CHECK (init_state IN ('provisioning','ready')),
        recovery_state TEXT NOT NULL CHECK (recovery_state IN ('clean','dirty','review_required')),
        registered_grant_epoch INTEGER NOT NULL CHECK (registered_grant_epoch >= 0),
        attempt_seq INTEGER NOT NULL DEFAULT 0 CHECK (attempt_seq >= 0),
        attempt_id TEXT UNIQUE,
        thread_id TEXT NOT NULL UNIQUE,
        safe_attempt_id TEXT,
        safe_attempt_seq INTEGER,
        safe_checkpoint_id TEXT,
        safe_previous_checkpoint_id TEXT,
        safe_business_turn INTEGER,
        safe_evidence_version INTEGER,
        safe_evidence_digest TEXT,
        block_reason TEXT,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL
    );

CREATE TABLE web_dispatches (
        dispatch_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES web_session_recovery(session_id),
        attempt_id TEXT NOT NULL,
        dispatch_seq INTEGER NOT NULL CHECK (dispatch_seq > 0),
        account_id TEXT NOT NULL REFERENCES auth_accounts(id),
        credential_id TEXT NOT NULL,
        grant_hash TEXT NOT NULL,
        grant_epoch INTEGER NOT NULL,
        generation TEXT NOT NULL,
        action TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        op_id TEXT,
        status TEXT NOT NULL CHECK (status IN ('pending','executed','not_executed','unknown')),
        authorized_at BIGINT NOT NULL,
        UNIQUE(attempt_id, dispatch_seq)
    );

CREATE TABLE web_published_turns (
        actor TEXT NOT NULL, session_id TEXT NOT NULL, business_turn INTEGER NOT NULL,
        payload TEXT NOT NULL, manifest TEXT NOT NULL,
        PRIMARY KEY(actor, session_id, business_turn)
    );

CREATE TABLE web_business_turns (
        actor TEXT NOT NULL, session_id TEXT NOT NULL, business_turn INTEGER NOT NULL,
        attempt_id TEXT NOT NULL UNIQUE, attempt_seq INTEGER NOT NULL,
        thread_id TEXT NOT NULL, request_id TEXT NOT NULL,
        prior_event_id INTEGER NOT NULL,
        PRIMARY KEY(actor,session_id,business_turn)
    );

CREATE TABLE retail_budget.metadata (
    session_id TEXT NOT NULL DEFAULT current_setting('retail.ledger_session') REFERENCES product_sessions(id),
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY(session_id, key)
);
CREATE TABLE retail_budget.requests (
    session_id TEXT NOT NULL DEFAULT current_setting('retail.ledger_session') REFERENCES product_sessions(id),
    request_id TEXT PRIMARY KEY,
    stage TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL,
    reserved_cny DOUBLE PRECISION NOT NULL,
    actual_cny DOUBLE PRECISION,
    input_tokens_upper INTEGER NOT NULL,
    max_tokens INTEGER NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    input_tokens_main INTEGER,
    cache_read_tokens INTEGER,
    cache_write_tokens INTEGER,
    usage_present INTEGER NOT NULL DEFAULT 0,
    bound_violation TEXT,
    request_sha256 TEXT NOT NULL,
    request_bytes INTEGER NOT NULL,
    latency_ms DOUBLE PRECISION,
    error TEXT,
    created_at TEXT NOT NULL,
    settled_at TEXT
);
CREATE INDEX idx_entries_status
    ON retail_budget.requests(session_id, status);
CREATE TABLE retail_budget.reservations (
    session_id TEXT NOT NULL DEFAULT current_setting('retail.ledger_session') REFERENCES product_sessions(id),
    request_id TEXT PRIMARY KEY REFERENCES retail_budget.requests(request_id),
    attempt_id TEXT NOT NULL,
    dispatch_seq INTEGER NOT NULL,
    UNIQUE(session_id, attempt_id, dispatch_seq)
);

-- The budget code uses these updatable views through a session-bound connection.
CREATE VIEW retail_budget.meta AS
    SELECT key, value FROM retail_budget.metadata
    WHERE session_id = current_setting('retail.ledger_session') WITH LOCAL CHECK OPTION;
CREATE VIEW retail_budget.entries AS
    SELECT request_id, stage, model, status, reserved_cny, actual_cny, input_tokens_upper, max_tokens,
           input_tokens, output_tokens, input_tokens_main, cache_read_tokens, cache_write_tokens,
           usage_present, bound_violation, request_sha256, request_bytes, latency_ms, error, created_at, settled_at
    FROM retail_budget.requests WHERE session_id = current_setting('retail.ledger_session') WITH LOCAL CHECK OPTION;
CREATE VIEW retail_budget.web_model_reservations AS
    SELECT request_id, attempt_id, dispatch_seq FROM retail_budget.reservations
    WHERE session_id = current_setting('retail.ledger_session') WITH LOCAL CHECK OPTION;
