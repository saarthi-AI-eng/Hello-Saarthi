ALTER TABLE saarthi_answer_reviews ADD COLUMN IF NOT EXISTS chat_message_id INTEGER
    REFERENCES saarthi_chat_messages(id) ON DELETE SET NULL;
ALTER TABLE saarthi_answer_reviews ADD COLUMN IF NOT EXISTS student_concern TEXT;
ALTER TABLE saarthi_answer_reviews ADD COLUMN IF NOT EXISTS source_reference TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ix_saarthi_answer_reviews_chat_message ON saarthi_answer_reviews(chat_message_id);
