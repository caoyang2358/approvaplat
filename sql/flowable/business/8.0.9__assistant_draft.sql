-- Existing events retain their original list-only ceiling.
ALTER TABLE wf_assistant_event ADD COLUMN tool_scope VARCHAR(255) NULL;

CREATE TABLE IF NOT EXISTS wf_assistant_write_receipt (
    owner_id BIGINT NOT NULL,
    tool VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    key_hash BINARY(32) NOT NULL,
    session_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    event_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    request_hash BINARY(32) NOT NULL,
    result_json JSON NULL,
    created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (owner_id, tool, key_hash)
) ENGINE=InnoDB;
