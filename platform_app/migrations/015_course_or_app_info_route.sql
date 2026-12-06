UPDATE assignment_attempts_platform
SET engine_state = jsonb_set(
    engine_state, '{socratic,classification,route}', '"course_or_app_info"'::jsonb, false
)
WHERE engine_state #>> '{socratic,classification,route}' = 'administrative';
