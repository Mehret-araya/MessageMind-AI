-- MessageMind AI
-- Migration: 002_oauth_state
-- Purpose: OAuth callback state and account revocation support

BEGIN;

CREATE TABLE oauth_authorization_states (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    state_hash TEXT NOT NULL UNIQUE,
    redirect_uri TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_oauth_authorization_states_expiry
    ON oauth_authorization_states (expires_at)
    WHERE consumed_at IS NULL;

COMMIT;
