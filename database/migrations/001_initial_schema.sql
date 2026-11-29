-- MessageMind AI
-- Migration: 001_initial_schema
-- Purpose: Core Gmail storage

BEGIN;

-- UUID generation
-- Required PostgreSQL extensions
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;
-- 1. Gmail accounts
CREATE TABLE gmail_accounts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email_address TEXT NOT NULL UNIQUE,
    encrypted_refresh_token TEXT NOT NULL,
    connected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_synced_at TIMESTAMPTZ,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Gmail threads
CREATE TABLE gmail_threads (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id UUID NOT NULL REFERENCES gmail_accounts(id) ON DELETE CASCADE,
    gmail_thread_id TEXT NOT NULL,
    subject TEXT,
    latest_message_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
UNIQUE (account_id, gmail_thread_id),
UNIQUE (account_id, id)
    
);

-- 3. Individual Gmail messages
CREATE TABLE gmail_messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    
account_id UUID NOT NULL REFERENCES gmail_accounts(id) ON DELETE CASCADE,
thread_id UUID NOT NULL,
    gmail_message_id TEXT NOT NULL,
    sender_email TEXT NOT NULL,
    recipient_emails TEXT[] NOT NULL DEFAULT '{}',
    subject TEXT,
    body_text TEXT,
    received_at TIMESTAMPTZ NOT NULL,
    is_sent_by_user BOOLEAN NOT NULL DEFAULT FALSE,
    is_unread BOOLEAN NOT NULL DEFAULT FALSE,
    gmail_labels TEXT[] NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
FOREIGN KEY (account_id, thread_id)
    REFERENCES gmail_threads(account_id, id)
    ON DELETE CASCADE,
    UNIQUE (account_id, gmail_message_id)
);
-- 4. AI message analysis
CREATE TABLE message_analysis (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id UUID NOT NULL REFERENCES gmail_messages(id) ON DELETE CASCADE,

    response_requirement TEXT NOT NULL DEFAULT 'Unclear'
        CHECK (response_requirement IN (
            'Required', 'Not required', 'Unclear'
        )),

    deadline_type TEXT NOT NULL DEFAULT 'None'
        CHECK (deadline_type IN (
            'Explicit', 'Implied', 'Date only', 'None'
        )),

    deadline_at TIMESTAMPTZ,
    deadline_timezone TEXT,
    deadline_evidence_message_id UUID
        REFERENCES gmail_messages(id) ON DELETE SET NULL,
    deadline_evidence_text TEXT,

    ai_provider TEXT,
    model_name TEXT,
    classification_confidence NUMERIC(5,4)
        CHECK (
            classification_confidence IS NULL
            OR classification_confidence BETWEEN 0 AND 1
        ),

    suspicious_for_review BOOLEAN NOT NULL DEFAULT FALSE,
    analyzed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    UNIQUE (message_id),

    CHECK (
        deadline_type <> 'None'
        OR (
            deadline_at IS NULL
            AND deadline_evidence_message_id IS NULL
            AND deadline_evidence_text IS NULL
        )
    )
);

-- 5. Message action state
CREATE TABLE message_action_states (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id UUID NOT NULL REFERENCES gmail_messages(id) ON DELETE CASCADE,

    completion_status TEXT NOT NULL DEFAULT 'Open'
        CHECK (completion_status IN (
            'Open', 'Replied', 'Done', 'Not applicable'
        )),

    manually_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    completed_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    UNIQUE (message_id)
);
-- 6. Gmail synchronization state
CREATE TABLE gmail_sync_state (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id UUID NOT NULL UNIQUE
        REFERENCES gmail_accounts(id) ON DELETE CASCADE,

    history_id TEXT,
    initial_backfill_completed BOOLEAN NOT NULL DEFAULT FALSE,
    last_successful_sync_at TIMESTAMPTZ,
    last_reconciliation_at TIMESTAMPTZ,
    last_error TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 7. Background jobs
CREATE TABLE background_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    job_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::JSONB,

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN (
            'pending', 'processing', 'completed',
            'failed', 'dead_letter'
        )),

    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 5 CHECK (max_attempts > 0),

    available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    locked_at TIMESTAMPTZ,
    locked_by TEXT,

    last_error TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

-- 8. Processing errors
CREATE TABLE processing_errors (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    job_id UUID REFERENCES background_jobs(id) ON DELETE SET NULL,
    message_id UUID REFERENCES gmail_messages(id) ON DELETE SET NULL,

    error_type TEXT NOT NULL,
    error_message TEXT NOT NULL,
    retryable BOOLEAN NOT NULL DEFAULT FALSE,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- 9. User corrections
CREATE TABLE user_corrections (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    message_id UUID NOT NULL
        REFERENCES gmail_messages(id) ON DELETE CASCADE,

    field_name TEXT NOT NULL
        CHECK (field_name IN (
            'response_requirement',
            'deadline_type',
            'deadline_at',
            'completion_status'
        )),

    original_value JSONB,
    corrected_value JSONB NOT NULL,
    correction_reason TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 10. AI usage monitoring
CREATE TABLE ai_usage_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    message_id UUID REFERENCES gmail_messages(id) ON DELETE SET NULL,

    provider TEXT NOT NULL,
    model_name TEXT NOT NULL,

    input_tokens INTEGER NOT NULL DEFAULT 0
        CHECK (input_tokens >= 0),

    output_tokens INTEGER NOT NULL DEFAULT 0
        CHECK (output_tokens >= 0),

    cost_usd NUMERIC(12,8) NOT NULL DEFAULT 0
        CHECK (cost_usd >= 0),

    processing_time_ms INTEGER
        CHECK (
            processing_time_ms IS NULL
            OR processing_time_ms >= 0
        ),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- 11. VIP senders
CREATE TABLE vip_senders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    account_id UUID NOT NULL
        REFERENCES gmail_accounts(id) ON DELETE CASCADE,

    sender_email TEXT NOT NULL,

    category TEXT NOT NULL
        CHECK (category IN (
            'academic',
            'internship',
            'work',
            'personal'
        )),

    notes TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    UNIQUE (account_id, sender_email)
);
-- 12. Performance indexes

-- Gmail messages
CREATE INDEX idx_gmail_messages_account_received
    ON gmail_messages (account_id, received_at DESC);

CREATE INDEX idx_gmail_messages_thread_received
    ON gmail_messages (thread_id, received_at);

CREATE INDEX idx_gmail_messages_unread
    ON gmail_messages (account_id, received_at DESC)
    WHERE is_unread = TRUE;

-- Gmail threads
CREATE INDEX idx_gmail_threads_account_latest
    ON gmail_threads (account_id, latest_message_at DESC);

-- Message deadlines
CREATE INDEX idx_message_analysis_deadline
    ON message_analysis (deadline_at)
    WHERE deadline_at IS NOT NULL;

-- Background jobs
CREATE INDEX idx_background_jobs_pending
    ON background_jobs (available_at)
    WHERE status = 'pending';

-- Processing errors
CREATE INDEX idx_processing_errors_created
    ON processing_errors (created_at DESC);

-- User corrections
CREATE INDEX idx_user_corrections_message
    ON user_corrections (message_id, created_at DESC);

-- AI usage monitoring
CREATE INDEX idx_ai_usage_events_created
    ON ai_usage_events (created_at DESC);

-- VIP senders
CREATE INDEX idx_vip_senders_account_active
    ON vip_senders (account_id, sender_email)
    WHERE is_active = TRUE;

COMMIT;
