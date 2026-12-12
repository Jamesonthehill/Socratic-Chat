from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictInt,
    field_validator,
    model_validator,
)


class SelfDirectedResearchChoice(BaseModel):
    choice: Literal['yes', 'no']
    notice_version: str = Field(min_length=1, max_length=80)


class ApplicationInterviewTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal['start', 'answer', 'stop']
    turn_id: str = Field(min_length=1, max_length=100)
    question_id: str | None = Field(default=None, max_length=80)
    content: str = Field(default='', max_length=8000)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SocraticStepCheck(StrictModel):
    scenario: str = Field(min_length=12, max_length=700)
    question: str = Field(min_length=10, max_length=500)
    options: list[str] = Field(min_length=3, max_length=4)
    incorrect_option_index: int = Field(ge=0, le=3)
    expected_reason: str = Field(min_length=12, max_length=500)

    @model_validator(mode="after")
    def validate_options(self):
        if self.incorrect_option_index >= len(self.options) or any(not option.strip() for option in self.options):
            raise ValueError("Choose one incorrect option among the available answers.")
        if len({option.strip().casefold() for option in self.options}) != len(self.options):
            raise ValueError("Check options must be distinct.")
        return self


class SocraticLearningStep(StrictModel):
    title: str = Field(min_length=3, max_length=120)
    goal: str = Field(min_length=8, max_length=500)
    objectives: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("objectives")
    @classmethod
    def validate_objectives(cls, values):
        cleaned = [value.strip() for value in values if value.strip()]
        if any(not 8 <= len(value) <= 300 for value in cleaned):
            raise ValueError("Each task objective needs 8 to 300 characters.")
        if len({value.casefold() for value in cleaned}) != len(cleaned):
            raise ValueError("Task objectives must be distinct.")
        return cleaned
    scenario: str = Field(default="", max_length=700)
    question: str = Field(default="", max_length=500)
    evidence_quote: str = Field(default="", max_length=350)
    source_chunk_id: str = Field(default="", max_length=150)
    source_file: str = Field(default="", max_length=255)
    checks: list[SocraticStepCheck] = Field(default_factory=list, max_length=2)

RETIRED_SOCRATIC_SETTINGS = frozenset({
    "minimum_messages", "minimum_step_questions", "learning_path_minutes",
    "learning_path_time_limit_seconds", "learning_plan",
})


def current_socratic_config(config: dict) -> dict:
    """Copy current settings while accepting retired keys in older saved drafts."""
    return {key: value for key, value in config.items() if key not in RETIRED_SOCRATIC_SETTINGS}


class SocraticConfig(StrictModel):
    scope_mode: Literal["assignment", "keywords"] = "assignment"
    guidance_mode: Literal["basic", "guided"] = "guided"
    tutor_mode: Literal["jarvis", "socrates"] = "socrates"
    step_surveys: dict[str, dict] = Field(default_factory=dict, max_length=100)
    keywords: list[str] = Field(default_factory=list, max_length=8)
    optional_keywords: list[str] = Field(default_factory=list, max_length=48)
    dismissed_keywords: list[str] = Field(default_factory=list, max_length=500)
    learning_objective_id: UUID | None = None
    document_ids: list[str] = Field(default_factory=list, max_length=100)
    learning_steps: list[SocraticLearningStep] = Field(default_factory=list, max_length=10)
    prompt: str = Field(default="", max_length=10000)

    @model_validator(mode="before")
    @classmethod
    def infer_legacy_guidance_mode(cls, data):
        if isinstance(data, dict):
            # Older drafts remain readable without recreating retired runtime settings.
            data = current_socratic_config(data)
            if data.get("tutor_mode") == "javis":
                data["tutor_mode"] = "jarvis"
            if "guidance_mode" not in data:
                data["guidance_mode"] = "guided" if data.get("learning_steps") else "basic"
        return data


    @model_validator(mode="after")
    def validate_keywords(self):
        from app.instructor.objective_extraction import _clean_keywords
        # Accept older saved drafts, but every newly saved Socratic activity
        # now uses its selected indexed materials as the teaching boundary.
        self.scope_mode = "assignment"
        if any(not item.strip() or len(item) > 120 for item in self.keywords):
            raise ValueError("Keywords must contain 1 to 120 characters each.")
        self.keywords = _clean_keywords(self.keywords)
        seen = set()
        optional = []
        for item in self.optional_keywords:
            word = " ".join(item.split())
            if not word or len(word) > 120:
                raise ValueError("Optional keywords must contain 1 to 120 characters each.")
            if word.casefold() not in seen:
                seen.add(word.casefold())
                optional.append(word)
        self.optional_keywords = optional
        dismissed = []
        seen.clear()
        for item in self.dismissed_keywords:
            word = " ".join(item.split())
            if not word or len(word) > 120:
                raise ValueError("Dismissed keywords must contain 1 to 120 characters each.")
            if word.casefold() not in seen:
                seen.add(word.casefold())
                dismissed.append(word)
        self.dismissed_keywords = dismissed
        return self


class SocraticSetupInput(StrictModel):
    document_ids: list[str] = Field(min_length=1, max_length=12)
    title: str = Field(min_length=1, max_length=200)
    assignment_instructions: str = Field(default="", max_length=10000)


class DebateConfig(StrictModel):
    document_ids: list[str] = Field(default_factory=list, max_length=100)
    scenario: str = Field(min_length=10, max_length=10000)
    opening_prompt: str = Field(default="", max_length=2000)
    minimum_messages: int = Field(default=3, ge=1, le=100)
    reflection_prompt: str = Field(
        default=(
            "What changed or became more nuanced in your thinking, which "
            "counterargument or tradeoff mattered most, and what would you "
            "revise in your final position?"
        ),
        min_length=10,
        max_length=2000,
    )


class SelfDirectedConfig(StrictModel):
    additional_instructions: str = Field(default="", max_length=10000)
    starting_point: str = Field(default="", max_length=2000)
    ending_point: str = Field(default="", max_length=4000)
    custom_questions: list[str] = Field(default_factory=list, max_length=50)
    document_ids: list[str] = Field(default_factory=list, max_length=100)
    prompt: str = Field(default="", max_length=10000)
    learning_plan: dict = Field(default_factory=dict)
    material_expansion: str = Field(default="", max_length=12000)
    expansion_approved: bool = False
    expansion_source_hash: str = Field(default="", max_length=64)


class ReflectionConfig(StrictModel):
    step_surveys: dict[str, dict] = Field(default_factory=dict, max_length=100)
    document_ids: list[str] = Field(default_factory=list, max_length=100)
    module_type: Literal["topic_based", "milestone_based"] = "topic_based"
    required_topics: list[str] = Field(default_factory=list, max_length=100)
    sub_topics: list[str] = Field(default_factory=list, max_length=100)
    expected_depth: Literal["surface", "applied", "analytical"] = "surface"
    probing_style: Literal["supportive", "socratic"] = "supportive"
    must_include_application: bool = False
    custom_notes: str = Field(default="", max_length=10000)
    milestone_prompt: str = Field(default="", max_length=10000)
    historical_data: str = Field(default="", max_length=2_000_000)

    def validate_publish(self):
        if self.module_type == "topic_based":
            if not any(t.strip() for t in self.sub_topics):
                raise ValueError("Add at least one reflection sub-topic before publishing.")
        else:
            if not self.milestone_prompt or not self.historical_data:
                raise ValueError("Milestone reflections require a prompt and historical CSV.")
            reader = csv.DictReader(io.StringIO(self.historical_data))
            if not {"name", "challenge", "solution"}.issubset(reader.fieldnames or []):
                raise ValueError("Historical CSV must contain name, challenge, and solution columns.")
            if not any(all((row.get(k) or "").strip() for k in ("name", "challenge", "solution")) for row in reader):
                raise ValueError("Historical CSV must contain at least one complete row.")


def _copilot_document_ids(values):
    # Canonical UUID strings keep request, retrieval, and response boundaries equal.
    return list(dict.fromkeys(str(UUID(value.strip())) for value in values))


class ReflectionCopilotCurrentDraft(StrictModel):
    title: str = Field(default="", max_length=200)
    instructions: str = Field(default="", max_length=10000)
    module_type: Literal["topic_based", "milestone_based"] = "topic_based"


class ReflectionCopilotRequest(StrictModel):
    course_id: UUID
    goal: str = Field(min_length=10, max_length=2000)
    document_ids: list[str] = Field(min_length=1, max_length=100)
    current: ReflectionCopilotCurrentDraft = Field(default_factory=ReflectionCopilotCurrentDraft)

    _normalize_ids = field_validator("document_ids")(_copilot_document_ids)


class ReflectionCopilotEvidence(StrictModel):
    document_id: str = Field(min_length=1, max_length=36)
    title: str = Field(min_length=1, max_length=300)
    excerpt: str = Field(min_length=1, max_length=1200)


class ReflectionCopilotProposal(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    instructions: str = Field(min_length=1, max_length=10000)
    config: ReflectionConfig
    rationale: str = Field(min_length=1, max_length=2000)

    @field_validator("config", mode="before")
    @classmethod
    def strict_config(cls, value):
        if isinstance(value, ReflectionConfig):
            value = value.model_dump()
        return ReflectionConfig.model_validate(value, strict=True)

    @model_validator(mode="after")
    def validate_proposal(self):
        self.config.document_ids = _copilot_document_ids(self.config.document_ids)
        for field in ("required_topics", "sub_topics"):
            cleaned, seen = [], set()
            for item in getattr(self.config, field):
                item = " ".join(item.split())
                if not item or len(item) > 300:
                    raise ValueError("Reflection topics must contain 1 to 300 characters.")
                if item.casefold() not in seen:
                    cleaned.append(item)
                    seen.add(item.casefold())
            setattr(self.config, field, cleaned)
        if self.config.historical_data:
            raise ValueError("Copilot proposals cannot contain historical responses.")
        if self.config.module_type == "topic_based":
            if not self.config.required_topics or not self.config.sub_topics:
                raise ValueError("Propose at least one learning topic and sub-topic.")
        elif not self.config.milestone_prompt.strip():
            raise ValueError("Propose a milestone prompt; historical CSV is attached manually.")
        return self


class ReflectionCopilotResponse(StrictModel):
    proposal: ReflectionCopilotProposal
    evidence: list[ReflectionCopilotEvidence] = Field(min_length=1, max_length=36)


class ListSelectedDocumentsInput(StrictModel):
    pass


class SearchSelectedCourseMaterialsInput(StrictModel):
    query: str = Field(min_length=3, max_length=500)
    limit: StrictInt = Field(default=4, ge=1, le=6)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value):
        value = " ".join(value.split())
        if len(value) < 3:
            raise ValueError("Search for at least three non-blank characters.")
        return value


class ActivityDraftConfig(StrictModel):
    document_ids: list[str] = Field(default_factory=list, max_length=100)
    prompt: str = Field(default="", max_length=10000)
    scenario: str = Field(default="", max_length=10000)
    minimum_messages: int = Field(default=3, ge=1, le=100)


CONFIG_MODELS = {
    "self-directed-learning": SelfDirectedConfig,
    "debate": DebateConfig,
    "aiducate": ActivityDraftConfig,
    "socratic": SocraticConfig,
    "reflections": ReflectionConfig,
}


class AssignmentInput(StrictModel):
    course_id: UUID
    tool: Literal[
        "socratic",
        "reflections",
        "self-directed-learning",
        "debate",
        "aiducate",
    ] | None
    title: str = Field(min_length=1, max_length=200)
    instructions: str = Field(default="", max_length=10000)
    due_at: datetime | None = None
    audience: Literal["course", "selected"] = "course"
    recipient_ids: list[UUID] = Field(default_factory=list, max_length=10000)
    config: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_config(self):
        if self.tool is None:
            if self.config:
                raise ValueError("Choose a chatbot before adding its settings.")
        else:
            self.config = CONFIG_MODELS[self.tool].model_validate(self.config).model_dump(mode="json")
        if self.due_at and self.due_at.tzinfo is None:
            raise ValueError("Due date must include a time zone.")
        if self.audience == "selected" and not self.recipient_ids:
            raise ValueError("Select at least one student.")
        return self


MAX_ASSIGNMENT_MESSAGE_CHARACTERS = 20_000


class MessageInput(StrictModel):
    message: str = Field(min_length=1, max_length=MAX_ASSIGNMENT_MESSAGE_CHARACTERS)
    request_id: UUID
    clarification_index: int | None = Field(default=None, ge=0, le=2)
    clarification_text: bool = False
    concept_check_option: int | None = Field(default=None, ge=0, le=2)
    intent_confirmed: bool = False


class SocraticReflectionInput(StrictModel):
    summary: str = Field(min_length=1, max_length=4000)
    request_id: UUID
    regenerate_feedback: bool = False


class ActionInput(StrictModel):
    action: Literal["navigate", "scenario"]
    value: str = Field(min_length=1, max_length=1000)
    request_id: UUID


class GenerateSubtopicsInput(StrictModel):
    main_topics: list[str] = Field(min_length=1, max_length=50)

class SelfDirectedStudyInput(StrictModel):
    message: str = Field(default="I've finished studying", min_length=1, max_length=300)



class SelfDirectedQuizInput(StrictModel):
    answers: list[int] = Field(min_length=5, max_length=5)


class CanvasCredentials(StrictModel):
    access_token: SecretStr = Field(min_length=10, max_length=4096)


class CanvasCourseRequest(CanvasCredentials):
    course_id: int = Field(gt=0)


class CanvasImportRequest(CanvasCourseRequest):
    assignment_id: int = Field(gt=0)
    platform_course_id: UUID
    tool: Literal["socratic", "reflections", "debate"] = "socratic"


class CanvasDeleteRequest(CanvasCredentials):
    course_id: int | None = Field(default=None, gt=0)


class SelfDirectedMessageInput(StrictModel):
    content: str = Field(min_length=1, max_length=8000)



class SelfDirectedTaskInput(StrictModel):
    content: str = Field(min_length=1, max_length=20000)



class SelfDirectedLearningTurn(StrictModel):
    action: Literal["message", "answer", "hint", "continue", "choice", "pause", "resume"] = "message"
    content: str = Field(default="", max_length=8000)
    question_id: str | None = Field(default=None, max_length=80)
    option_index: StrictInt | None = Field(default=None, ge=0, le=3)
    confidence: Literal["low", "medium", "high"] | None = None
    explanation: str | None = Field(default=None, max_length=3000)
    turn_id: str = Field(min_length=1, max_length=100)


class LearningObjectiveUpdate(StrictModel):
    keywords: list[str] | None = Field(default=None, min_length=1, max_length=8)
    objective: str | None = Field(default=None, min_length=1, max_length=500)
    prerequisites: list[str] | None = Field(default=None, max_length=5)
    success_criteria: list[str] | None = Field(default=None, max_length=5)
    common_misconceptions: list[str] | None = Field(default=None, max_length=4)
    diagnostic_question: str | None = Field(default=None, min_length=1, max_length=300)
    status: Literal["draft", "approved", "rejected"] | None = None

    @model_validator(mode="after")
    def validate_lists(self):
        for name in ("prerequisites", "success_criteria", "common_misconceptions"):
            values = getattr(self, name)
            if values is not None:
                if any(not isinstance(item, str) or not item.strip() or len(item) > 240 for item in values):
                    raise ValueError("Planning details must contain non-empty items of at most 240 characters.")
                setattr(self, name, list(dict.fromkeys(item.strip() for item in values)))
        if self.keywords is not None:
            from app.instructor.objective_extraction import _clean_keywords
            if any(not item.strip() or len(item) > 120 for item in self.keywords):
                raise ValueError("Keywords must contain 1 to 120 characters each.")
            self.keywords = _clean_keywords(self.keywords)
        return self
