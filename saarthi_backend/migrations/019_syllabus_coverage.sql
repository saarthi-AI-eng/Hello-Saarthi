CREATE TABLE IF NOT EXISTS saarthi_course_syllabi (
    course_id INTEGER PRIMARY KEY REFERENCES saarthi_courses(id) ON DELETE CASCADE,
    version INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS saarthi_syllabus_units (
    id SERIAL PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES saarthi_course_syllabi(course_id) ON DELETE CASCADE,
    title VARCHAR(160) NOT NULL,
    description TEXT NOT NULL,
    position INTEGER NOT NULL,
    UNIQUE (id, course_id)
);

CREATE INDEX IF NOT EXISTS ix_saarthi_syllabus_units_course_id ON saarthi_syllabus_units(course_id);

CREATE TABLE IF NOT EXISTS saarthi_syllabus_activities (
    id SERIAL PRIMARY KEY,
    unit_id INTEGER NOT NULL,
    course_id INTEGER NOT NULL,
    kind VARCHAR(12) NOT NULL CHECK (kind IN ('reading', 'video', 'quiz', 'assignment')),
    resource_id INTEGER NOT NULL,
    last_known_title VARCHAR(255) NOT NULL,
    required BOOLEAN NOT NULL,
    position INTEGER NOT NULL,
    FOREIGN KEY (unit_id, course_id) REFERENCES saarthi_syllabus_units(id, course_id) ON DELETE CASCADE,
    UNIQUE (course_id, kind, resource_id)
);

CREATE INDEX IF NOT EXISTS ix_saarthi_syllabus_activities_unit_id ON saarthi_syllabus_activities(unit_id);

CREATE TABLE IF NOT EXISTS saarthi_syllabus_checkoffs (
    course_id INTEGER NOT NULL REFERENCES saarthi_course_syllabi(course_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES saarthi_users(id) ON DELETE CASCADE,
    kind VARCHAR(12) NOT NULL CHECK (kind IN ('reading', 'video')),
    resource_id INTEGER NOT NULL,
    PRIMARY KEY (course_id, user_id, kind, resource_id)
);
