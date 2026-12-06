CREATE TABLE socratic_sharing_preferences_platform (
    student_id UUID PRIMARY KEY REFERENCES users_platform(id) ON DELETE CASCADE,
    allowed BOOLEAN NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    notice_version TEXT NOT NULL,
    notice TEXT NOT NULL
);
