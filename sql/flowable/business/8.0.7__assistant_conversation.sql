-- Text events share the T1 event identity. Apply once after 8.0.6.
ALTER TABLE wf_assistant_event
    ADD COLUMN session_seq BIGINT NULL,
    ADD COLUMN input_text MEDIUMTEXT NULL,
    ADD COLUMN first_dispatch TIMESTAMP(6) NULL,
    ADD COLUMN result_ref VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    ADD COLUMN result_text MEDIUMTEXT NULL,
    ADD UNIQUE KEY uq_assistant_session_seq (session_id, session_seq),
    ADD INDEX ix_assistant_pending (event_kind, closed_at, session_id, session_seq);
