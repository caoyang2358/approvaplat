-- The first message may be retried before the browser knows the server-assigned session ID.
ALTER TABLE wf_assistant_session
    ADD COLUMN title VARCHAR(80) NULL,
    ADD COLUMN first_input_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
    ADD UNIQUE KEY uq_assistant_first_input (owner_id, first_input_id);
