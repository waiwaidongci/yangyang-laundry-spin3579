-- Pure-DP monthly privacy budget ledger and the outsourcing dispatches.
-- The two shifts share one row per calendar month; issuance takes a row lock
-- so concurrent sign-off is serialized against the remaining budget.
CREATE TABLE dp_budget_periods (
    period text PRIMARY KEY CHECK (period ~ '^[0-9]{4}-[0-9]{2}$'),
    total_epsilon numeric(12, 6) NOT NULL CHECK (total_epsilon >= 0),
    spent_epsilon numeric(12, 6) NOT NULL DEFAULT 0 CHECK (spent_epsilon >= 0),
    CHECK (spent_epsilon <= total_epsilon),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dispatches (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL UNIQUE REFERENCES runs(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    dataset_sha256 char(64) NOT NULL,
    period text NOT NULL,
    shift text NOT NULL CHECK (shift IN ('day', 'night')),
    request_key text,
    epsilon_cost numeric(12, 6) NOT NULL CHECK (epsilon_cost > 0),
    seed bigint NOT NULL,
    mechanism jsonb NOT NULL,
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'array'),
    machine_count integer NOT NULL CHECK (machine_count >= 1),
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (created_by, request_key)
);

CREATE INDEX dispatches_period ON dispatches (period, created_at DESC);
CREATE INDEX dispatches_run ON dispatches (run_id);
