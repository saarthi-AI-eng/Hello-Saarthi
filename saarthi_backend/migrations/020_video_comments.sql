CREATE TABLE IF NOT EXISTS saarthi_video_comments (
    id SERIAL PRIMARY KEY,
    video_id INTEGER NOT NULL REFERENCES saarthi_videos(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES saarthi_users(id) ON DELETE CASCADE,
    author VARCHAR(255) NOT NULL,
    body TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_saarthi_video_comments_video_id ON saarthi_video_comments (video_id);
CREATE INDEX IF NOT EXISTS ix_saarthi_video_comments_user_id ON saarthi_video_comments (user_id);
