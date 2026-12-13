CREATE TABLE IF NOT EXISTS saarthi_saved_code_versions (
    id SERIAL PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES saarthi_courses(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES saarthi_users(id) ON DELETE CASCADE,
    title VARCHAR(200) NOT NULL,
    language VARCHAR(32) NOT NULL,
    code TEXT NOT NULL,
    status VARCHAR(16) NOT NULL CHECK (status IN ('draft', 'submitted')),
    feedback JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_saarthi_saved_code_versions_course_id ON saarthi_saved_code_versions(course_id);
CREATE INDEX IF NOT EXISTS ix_saarthi_saved_code_versions_student_id ON saarthi_saved_code_versions(student_id);
