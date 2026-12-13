CREATE TABLE IF NOT EXISTS saarthi_evaluation_runs (
    id SERIAL PRIMARY KEY,
    created_by INTEGER REFERENCES saarthi_users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    data JSONB NOT NULL
);

ALTER TABLE saarthi_chat_messages ADD COLUMN IF NOT EXISTS first_rated_at TIMESTAMPTZ;
