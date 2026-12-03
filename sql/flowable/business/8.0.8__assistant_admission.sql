-- Distinguish a first delivery from loss of an already accepted Thread checkpoint.
ALTER TABLE wf_assistant_event ADD COLUMN admitted_at TIMESTAMP(6) NULL;
ALTER TABLE wf_assistant_session ADD COLUMN revoked_at TIMESTAMP(6) NULL;
