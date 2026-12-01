-- MessageMind AI
-- Migration: 003_oauth_browser_binding_and_account_guard
-- Purpose: Bind OAuth callbacks to the initiating browser and enforce one active account

BEGIN;

ALTER TABLE oauth_authorization_states
    ADD COLUMN IF NOT EXISTS browser_binding_hash TEXT;

CREATE INDEX IF NOT EXISTS idx_oauth_authorization_states_callback
    ON oauth_authorization_states (state_hash, expires_at)
    WHERE consumed_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_gmail_accounts_single_active
    ON gmail_accounts ((is_active))
    WHERE is_active = TRUE;

COMMIT;
