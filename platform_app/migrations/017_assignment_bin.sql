ALTER TABLE assignments_platform
    ADD COLUMN purge_at TIMESTAMPTZ,
    ADD COLUMN status_before_trash TEXT CHECK (status_before_trash IN ('draft', 'published'));

CREATE INDEX platform_assignments_purge_at ON assignments_platform(purge_at)
    WHERE status = 'archived' AND purge_at IS NOT NULL;

CREATE INDEX platform_assessments_assignment ON assignment_assessments_platform(assignment_id);

-- Keep only identifiers needed to prevent a stale Canvas link or SDL lesson
-- from exposing or recreating a purged assignment.
CREATE TABLE deleted_assignment_links_platform (
    assignment_id UUID PRIMARY KEY,
    issuer TEXT,
    deployment_id TEXT,
    context_id TEXT,
    resource_link_id TEXT,
    UNIQUE (issuer, deployment_id, context_id, resource_link_id)
);
