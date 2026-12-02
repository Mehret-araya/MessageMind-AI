-- MessageMind AI
-- Migration: 005_classification_results
-- Purpose: Store validated classification dimensions and evidence

BEGIN;

ALTER TABLE message_analysis
    ADD COLUMN priority TEXT
        CHECK (priority IN ('URGENT', 'NORMAL', 'LOW')),
    ADD COLUMN action_required BOOLEAN,
    ADD COLUMN response_evidence_message_id UUID
        REFERENCES gmail_messages(id) ON DELETE SET NULL,
    ADD COLUMN response_evidence_text TEXT,
    ADD COLUMN action_evidence_message_id UUID
        REFERENCES gmail_messages(id) ON DELETE SET NULL,
    ADD COLUMN action_evidence_text TEXT,
    ADD COLUMN priority_evidence_message_id UUID
        REFERENCES gmail_messages(id) ON DELETE SET NULL,
    ADD COLUMN priority_evidence_text TEXT,
    ADD COLUMN review_flags TEXT[] NOT NULL DEFAULT '{}',
    ADD COLUMN classification_source TEXT
        CHECK (classification_source IN ('rules', 'local'));

CREATE UNIQUE INDEX uq_background_jobs_active_classification_message
    ON background_jobs ((payload ->> 'message_id'))
    WHERE job_type = 'classification'
      AND status IN ('pending', 'processing');

COMMIT;
