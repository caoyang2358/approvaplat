-- Apply once to existing V1 development databases before enabling the assistant.
CREATE TABLE IF NOT EXISTS wf_assistant_session (
    session_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    owner_id BIGINT NOT NULL,
    created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS wf_assistant_event (
    event_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    session_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    input_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    login_ref VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    event_kind VARCHAR(32) NOT NULL,
    recipient VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    allow_list BOOLEAN NOT NULL,
    delivered_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    expires_at TIMESTAMP(6) NOT NULL,
    closed_at TIMESTAMP(6) NULL,
    UNIQUE KEY uq_assistant_input (session_id,input_id),
    FOREIGN KEY (session_id) REFERENCES wf_assistant_session(session_id)
) ENGINE=InnoDB;
