from __future__ import annotations

from typing import Any, Literal, cast, get_args

from pydantic import BaseModel, Field, model_validator


Role = Literal["system", "user", "assistant"]


class Source(BaseModel):
    document_id: str
    chunk_id: str
    title: str
    text: str
    score: float
    dense_similarity: float | None = None
    sparse_score: float | None = None


class ChatMessage(BaseModel):
    role: Role
    content: str = Field(min_length=1)
    created_at: str | None = None
    total_score: float | None = None
    sources: list[Source] = Field(default_factory=list)



ConversationAction = Literal[
    "continue", "give_support", "evaluate_answer",
    "verify_understanding", "complete", "change_topic",
]


_LEGACY_ROLE_ACTIONS: dict[str, ConversationAction] = {
    "learning_question": "continue",
    "student_answer": "evaluate_answer",
    "support_request": "give_support",
    "follow_up": "give_support",
    "confirmation_request": "verify_understanding",
    "understanding_claim": "verify_understanding",
    "direct_answer_request": "give_support",
    "administrative": "give_support",
    "acknowledgement": "continue",
    "closing": "complete",
    "topic_change": "change_topic",
}


_LEGACY_ACTION_ALIASES = {"direct": "give_support", "verify_claim": "verify_understanding"}


def normalize_conversation_action(value: object) -> ConversationAction | None:
    """Read current or historical action labels without accepting arbitrary values."""
    if not isinstance(value, str):
        return None
    action = _LEGACY_ACTION_ALIASES.get(value, value)
    return cast(ConversationAction, action) if action in get_args(ConversationAction) else None


def action_from_legacy_role(role: object) -> ConversationAction | None:
    """Translate the role used by attempts saved before direct action selection."""
    return _LEGACY_ROLE_ACTIONS.get(role) if isinstance(role, str) else None


ClarificationAction = Literal["evaluate_answer", "give_support", "verify_understanding"]


class ClarificationOption(BaseModel):
    """One plain-language interpretation the student can select."""

    label: str = Field(min_length=1, max_length=60)
    conversation_action: ClarificationAction
    resolved_message: str = Field(min_length=1, max_length=500)

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_role(cls, value: Any) -> Any:
        if isinstance(value, dict):
            action = normalize_conversation_action(value.get("conversation_action"))
            if action is not None:
                return {**value, "conversation_action": action}
            if "conversation_action" not in value and "message_role" in value:
                return {**value, "conversation_action": action_from_legacy_role(value["message_role"])}
        return value


class ConceptToRevisit(BaseModel):
    student_quote: str
    correction: str
    source_title: str | None = None


class LearningFinding(BaseModel):
    explanation: str
    student_quotes: list[str] = Field(default_factory=list)


class LearningStepReview(BaseModel):
    step_index: int
    title: str
    understood: list[LearningFinding] = Field(default_factory=list)
    clarified: list[LearningFinding] = Field(default_factory=list)
    revisit: list[LearningFinding] = Field(default_factory=list)


class CompletionSummary(BaseModel):
    step_reviews: list[LearningStepReview] = Field(default_factory=list)
    next_action: str = ""

    original_question: str
    student_reflection: str = ""
    demonstrated: list[str] = Field(default_factory=list)
    final_comment: str
    misconception_correction: str | None = None
    concepts_to_revisit: list[ConceptToRevisit] = Field(default_factory=list)
    scenario_wrap_up: str
    opening_answer: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    conversation_id: str | None = None
    course_id: str | None = None
    history: list[ChatMessage] = Field(default_factory=list)
    top_k: int = Field(default=4, ge=1, le=10)
    learning_topic: str | None = Field(default=None, max_length=500)


class ChatResponse(BaseModel):
    answer: str
    conversation_id: str
    sources: list[Source] = Field(default_factory=list)
    total_score: float | None = None
    learning_topic: str | None = None


class PublicSocraticRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(default=None, max_length=100)
    history: list[ChatMessage] = Field(default_factory=list, max_length=20)
    learning_topic: str | None = Field(default=None, max_length=500)
    engine_state: dict[str, Any] = Field(default_factory=dict)


class PublicSocraticResponse(BaseModel):
    answer: str
    conversation_id: str
    learning_topic: str
    socratic: dict[str, Any] = Field(default_factory=dict)


class SampleAnswerRequest(BaseModel):
    course_id: str = Field(min_length=1)
    conversation_id: str | None = None
    tutor_question: str = Field(min_length=1, max_length=4000)
    history: list[ChatMessage] = Field(default_factory=list)


class SampleAnswerResponse(BaseModel):
    answer: str


class TextDocumentRequest(BaseModel):
    title: str = Field(min_length=1)
    text: str = Field(min_length=1)


class IngestResponse(BaseModel):
    document_id: str | None = None
    chunks_added: int
    documents_scanned: int = 0
    files_stored: int = 0
    skipped_files: list[str] = Field(default_factory=list)
    message: str = ""


class ConversationSummary(BaseModel):
    conversation_id: str
    course_id: str | None = None
    title: str
    created_at: str
    updated_at: str
    message_count: int = 0


class ConversationListResponse(BaseModel):
    conversations: list[ConversationSummary] = Field(default_factory=list)


class ConversationResponse(BaseModel):
    conversation_id: str
    messages: list[ChatMessage] = Field(default_factory=list)
    learning_topic: str | None = None


class DatabaseStatus(BaseModel):
    enabled: bool
    connected: bool
    message: str


class RagFileSummary(BaseModel):
    file_id: str
    document_id: str | None = None
    filename: str
    content_type: str
    file_size: int
    created_at: str


class RagFileListResponse(BaseModel):
    files: list[RagFileSummary] = Field(default_factory=list)


class AuthConfigResponse(BaseModel):
    email_verification_required: bool
    auth_mode: str
    password_auth_enabled: bool
    registration_enabled: bool
    school_domain: str | None = None
    github_account_required: bool = False
    github_oauth_configured: bool = False


class EmailCodeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)


class EmailCodeResponse(BaseModel):
    message: str
    expires_in_minutes: int


class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=80)
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=6, max_length=200)
    verification_code: str | None = Field(default=None, min_length=6, max_length=6)


class GoogleClientConfigResponse(BaseModel):
    client_id: str
    hosted_domain: str | None = None


class GoogleAuthRequest(BaseModel):
    credential: str = Field(min_length=20)


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=1, max_length=200)


class OnboardingRequest(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    password: str | None = Field(default=None, min_length=8, max_length=200)
    password_confirmation: str | None = Field(default=None, min_length=8, max_length=200)
    position: Literal["student", "instructor"]


class AuthorityUpdateRequest(BaseModel):
    authority_level: int = Field(ge=1, le=2)


class CourseCreateRequest(BaseModel):
    course_code: str = Field(min_length=2, max_length=40)
    title: str = Field(min_length=2, max_length=160)
    description: str = Field(default="", max_length=2000)


class CourseSummary(BaseModel):
    course_id: str
    course_code: str
    title: str
    description: str = ""
    instructor_id: str
    instructor_name: str
    membership_role: Literal["instructor", "student"] | None = None
    membership_status: Literal["pending", "approved", "rejected"] | None = None
    document_count: int = 0
    pending_request_count: int = 0


class CourseListResponse(BaseModel):
    courses: list[CourseSummary] = Field(default_factory=list)


class CourseDeleteResponse(BaseModel):
    course_id: str
    course_code: str
    title: str
    message: str


class CourseMembership(BaseModel):
    membership_id: str
    course_id: str
    user_id: str
    display_name: str
    email: str
    course_role: Literal["instructor", "student"]
    status: Literal["pending", "approved", "rejected"]
    requested_at: str


class CourseAccessRequestResponse(BaseModel):
    membership: CourseMembership
    message: str


class CourseAccessReviewRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    rejection_reason: str | None = Field(default=None, max_length=500)


class UserProfile(BaseModel):
    user_id: str
    username: str
    display_name: str | None = None
    email: str
    github_connected: bool = False
    github_username: str | None = None
    authority_level: int = 2
    role: Literal["admin", "instructor", "student"] = "student"
    requested_role: Literal["instructor"] | None = None
    role_status: Literal["active", "pending", "onboarding_required"] = "onboarding_required"
    onboarding_complete: bool = False


class AuthResponse(BaseModel):
    user: UserProfile
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int


class SessionRefreshResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int


class CurrentUserResponse(BaseModel):
    user: UserProfile
    pipeline_logs_enabled: bool = False


class GitHubAuthorizeResponse(BaseModel):
    authorize_url: str


class GitHubExchangeRequest(BaseModel):
    code: str = Field(min_length=20, max_length=512)
