-- Snapshots and receipts survive session revocation and draft retention.
CREATE TABLE IF NOT EXISTS wf_assistant_review (
 review_id CHAR(36) PRIMARY KEY, owner_id BIGINT NOT NULL, session_id CHAR(36) NOT NULL,
 source_event_id CHAR(36) NOT NULL, draft_id CHAR(36) NOT NULL, revision_no BIGINT NOT NULL,
 deployment_id VARCHAR(64) NOT NULL, definition_id VARCHAR(128) NOT NULL,
 submission_snapshot LONGTEXT NOT NULL, display_snapshot LONGTEXT NOT NULL,
 created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6), expires_at TIMESTAMP(6) NOT NULL,
 invalidated_at TIMESTAMP(6) NULL, consumed_at TIMESTAMP(6) NULL, operation_id CHAR(36) UNIQUE,
 INDEX ix_review_draft (draft_id,operation_id), INDEX ix_review_session (session_id,source_event_id),
 CHECK (JSON_VALID(submission_snapshot) AND JSON_VALID(display_snapshot)),
 CHECK (consumed_at IS NULL OR (operation_id IS NOT NULL AND invalidated_at IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS wf_assistant_review_presentation (
 presentation_id CHAR(36) PRIMARY KEY, review_id CHAR(36) NOT NULL, input_id CHAR(36) NOT NULL,
 presented_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
 UNIQUE (review_id,input_id), FOREIGN KEY (review_id) REFERENCES wf_assistant_review(review_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS wf_assistant_submission_operation (
 operation_id CHAR(36) PRIMARY KEY, review_id CHAR(36) NOT NULL UNIQUE, authorization_event_id CHAR(36) NOT NULL UNIQUE,
 owner_id BIGINT NOT NULL, draft_id CHAR(36) NOT NULL,
 outcome VARCHAR(32) NOT NULL DEFAULT 'reserved', instance_id VARCHAR(64), result_code VARCHAR(64), message VARCHAR(512),
 created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6), claimed_at TIMESTAMP(6) NULL, resolved_at TIMESTAMP(6) NULL,
 INDEX ix_operation_draft (draft_id,owner_id), FOREIGN KEY (review_id) REFERENCES wf_assistant_review(review_id),
 CHECK (outcome IN ('reserved','succeeded','rejected','confirmed_not_started','superseded')),
 CHECK ((outcome IN ('succeeded','superseded')) = (instance_id IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

ALTER TABLE wf_assistant_event
 ADD COLUMN presentation_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 ADD COLUMN click_feedback JSON NULL;
