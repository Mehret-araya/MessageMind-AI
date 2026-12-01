-- MessageMind AI
-- Migration: 004_oauth_binding_not_null
-- Purpose: Enforce browser-binding data for OAuth callback state

BEGIN;

UPDATE oauth_authorization_states
SET
    consumed_at = COALESCE(consumed_at, NOW()),
    browser_binding_hash = encode(gen_random_bytes(32), 'hex')
WHERE browser_binding_hash IS NULL;

ALTER TABLE oauth_authorization_states
    ALTER COLUMN browser_binding_hash SET NOT NULL;

ALTER TABLE oauth_authorization_states
    ADD CONSTRAINT chk_oauth_browser_binding_hash_format
    CHECK (
        browser_binding_hash ~ '^[0-9a-f]{64}$'
    );

COMMIT;
