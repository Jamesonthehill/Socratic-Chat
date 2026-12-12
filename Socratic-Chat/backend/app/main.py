from __future__ import annotations

import json
import logging
import re
from pathlib import Path
import secrets
import smtplib
import uuid
from email.message import EmailMessage
from urllib.parse import quote, urlencode

import requests
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from app import auth, settings
from app.storage import db
from app.rag import (
    EmbeddingError,
    DocumentTextError,
    RAG_DOCUMENT_SUFFIXES,
    ingest_file,
    ingest_text,
    scan_raw_docs,
)
from app.materials.office_documents import OfficeParserUnavailable
from app.schemas import (
    AuthorityUpdateRequest,
    AuthConfigResponse,
    AuthResponse,
    ChatRequest,
    ChatResponse,
    ConversationListResponse,
    ConversationResponse,
    CourseAccessRequestResponse,
    CourseAccessReviewRequest,
    CourseCreateRequest,
    CourseDeleteResponse,
    CourseListResponse,
    CourseMembership,
    CourseSummary,
    CurrentUserResponse,
    DatabaseStatus,
    EmailCodeRequest,
    EmailCodeResponse,
    GitHubAuthorizeResponse,
    GitHubExchangeRequest,
    GoogleAuthRequest,
    GoogleClientConfigResponse,
    IngestResponse,
    LoginRequest,
    OnboardingRequest,
    RagFileListResponse,
    RegisterRequest,
    PublicSocraticRequest,
    PublicSocraticResponse,
    SampleAnswerRequest,
    SampleAnswerResponse,
    SessionRefreshResponse,
    TextDocumentRequest,
    UserProfile,
)

app = FastAPI(title="Socratic-Chat")

EXPLICIT_TOPIC_CHANGE = re.compile(
    r"^\s*(?:let(?:'s| us)\s+)?(?:change (?:the )?topic(?: to)?|switch (?:the )?topic to|"
    r"switch to|move on to|talk about|now (?:talk about|discuss))\b",
    re.IGNORECASE,
)
OPENING_LEARNING_QUESTION = re.compile(
    r"^(?:what|why|how|can (?:you|we) (?:explain|discuss|learn)|could you explain|"
    r"define|explain|tell me about|help me understand|"
    r"i (?:want|need) to (?:learn|understand))\b",
    re.IGNORECASE,
)


def _learning_topic_from_history(history: list[object]) -> str | None:
    """Old standalone transcripts have only message text. Use the first topic-like opening."""
    for item in history:
        if getattr(item, "role", None) != "user":
            continue
        content = str(getattr(item, "content", "")).strip()
        if OPENING_LEARNING_QUESTION.match(content) or EXPLICIT_TOPIC_CHANGE.match(content):
            return " ".join(content.split())[:500]
    return None


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ALLOWED_ORIGINS or ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup() -> None:
    missing = []
    if settings.SCHOOL_GOOGLE_AUTH_ENABLED:
        if not settings.GOOGLE_CLIENT_ID:
            missing.append("GOOGLE_CLIENT_ID")
        if not settings.ALLOWED_GOOGLE_DOMAINS:
            missing.append("ALLOWED_GOOGLE_DOMAINS")
        if not settings.AUTH_SESSION_SECRET:
            missing.append("AUTH_SESSION_SECRET")
    if settings.SCHOOL_GITHUB_AUTH_ENABLED and not settings.ALLOW_PASSWORD_LOGIN:
        if not settings.ALLOWED_GITHUB_EMAIL_DOMAINS:
            missing.append("ALLOWED_GITHUB_EMAIL_DOMAINS")
        if not settings.AUTH_SESSION_SECRET:
            missing.append("AUTH_SESSION_SECRET")
    if settings.REQUIRE_GITHUB_ACCOUNT or settings.SCHOOL_GITHUB_AUTH_ENABLED:
        if not settings.GITHUB_CLIENT_ID:
            missing.append("GITHUB_CLIENT_ID")
        if not settings.GITHUB_CLIENT_SECRET:
            missing.append("GITHUB_CLIENT_SECRET")
        if not settings.GITHUB_CALLBACK_URL:
            missing.append("GITHUB_CALLBACK_URL")
    if missing:
        raise RuntimeError(f"Authentication is enabled, but {', '.join(missing)} is not configured.")
    db.init_db()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/db/status", response_model=DatabaseStatus)
async def database_status() -> DatabaseStatus:
    connected, message = db.check_status()
    return DatabaseStatus(enabled=db.is_enabled(), connected=connected, message=message)


def _session_user_id(request: Request) -> str:
    return auth.current_user_id(request, required=True) or ""


def _current_user_id(request: Request) -> str:
    user_id = _session_user_id(request)
    user = db.get_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Account was not found.")
    if not user.get("onboarding_complete"):
        raise HTTPException(status_code=403, detail="Complete your one-time account setup to continue.")
    if (settings.REQUIRE_GITHUB_ACCOUNT or settings.SCHOOL_GITHUB_AUTH_ENABLED) and not db.user_has_github(user_id):
        raise HTTPException(status_code=403, detail="Connect your GitHub account to continue.")
    return user_id


def _require_authority(request: Request, highest_level: int) -> dict[str, object]:
    user_id = _current_user_id(request)
    user = db.get_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Account was not found.")
    user = auth.account_for_session(user, auth.request_session(request))
    if int(user.get("authority_level", 2)) > highest_level:
        role = "administrator" if highest_level == 0 else "instructor"
        raise HTTPException(status_code=403, detail=f"This action requires {role} permission.")
    return user


def _require_course_access(request: Request, course_id: str, manage: bool = False) -> dict[str, object]:
    user_id = _current_user_id(request)
    user = db.get_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Account was not found.")
    user = auth.account_for_session(user, auth.request_session(request))
    allowed = (
        int(user["authority_level"]) <= 1 and db.user_manages_course(course_id, user_id)
        if manage
        else db.user_can_access_course(course_id, user_id)
    )
    if not allowed:
        detail = (
            "Only the instructor who manages this course can perform that action."
            if manage
            else "Your course access request must be approved before you can use this class."
        )
        raise HTTPException(status_code=403, detail=detail)
    return user


def _auth_response(user: dict[str, object]) -> AuthResponse:
    access_token, expires_in_seconds = auth.issue_session(str(user["user_id"]))
    return AuthResponse(
        user=user,
        access_token=access_token,
        expires_in_seconds=expires_in_seconds,
    )


@app.get("/api/auth/config", response_model=AuthConfigResponse)
async def auth_config() -> AuthConfigResponse:
    allowed_domains = (
        settings.ALLOWED_GITHUB_EMAIL_DOMAINS
        if settings.SCHOOL_GITHUB_AUTH_ENABLED
        else settings.ALLOWED_GOOGLE_DOMAINS
    )
    school_domain = sorted(allowed_domains)[0] if allowed_domains else None
    return AuthConfigResponse(
        email_verification_required=(
            settings.REQUIRE_EMAIL_VERIFICATION and not settings.SCHOOL_GOOGLE_AUTH_ENABLED
        ),
        auth_mode=settings.AUTH_MODE,
        password_auth_enabled=settings.ALLOW_PASSWORD_LOGIN,
        registration_enabled=not settings.RESTRICTED_SCHOOL_AUTH_ENABLED,
        school_domain=school_domain,
        github_account_required=settings.REQUIRE_GITHUB_ACCOUNT or settings.SCHOOL_GITHUB_AUTH_ENABLED,
        github_oauth_configured=bool(settings.GITHUB_CLIENT_ID and settings.GITHUB_CLIENT_SECRET),
    )


def _send_verification_email(email: str, code: str) -> None:
    if not settings.SMTP_HOST or not settings.SMTP_FROM_EMAIL:
        raise HTTPException(
            status_code=503,
            detail="Email verification is enabled, but SMTP is not configured.",
        )

    message = EmailMessage()
    message["Subject"] = "Your Socratic-Chat verification code"
    message["From"] = settings.SMTP_FROM_EMAIL
    message["To"] = email
    message.set_content(
        f"Your verification code is {code}.\n\n"
        f"This code expires in {settings.EMAIL_CODE_EXPIRY_MINUTES} minutes."
    )

    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as smtp:
            if settings.SMTP_USE_TLS:
                smtp.starttls()
            if settings.SMTP_USERNAME:
                smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
            smtp.send_message(message)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not send verification email: {exc}") from exc


@app.post("/api/auth/send-verification-code", response_model=EmailCodeResponse)
async def send_verification_code(payload: EmailCodeRequest) -> EmailCodeResponse:
    if settings.RESTRICTED_SCHOOL_AUTH_ENABLED:
        raise HTTPException(status_code=403, detail="Use the configured school account provider to sign in.")
    if not settings.REQUIRE_EMAIL_VERIFICATION:
        raise HTTPException(status_code=409, detail="Email verification is disabled.")
    if not db.is_enabled():
        raise HTTPException(status_code=503, detail="PostgreSQL is not connected.")

    code = f"{secrets.randbelow(1_000_000):06d}"
    db.save_email_verification_code(payload.email, code, settings.EMAIL_CODE_EXPIRY_MINUTES)
    _send_verification_email(payload.email, code)
    return EmailCodeResponse(
        message="Verification code sent. Please check your email.",
        expires_in_minutes=settings.EMAIL_CODE_EXPIRY_MINUTES,
    )


@app.post("/api/auth/register", response_model=AuthResponse)
async def register(payload: RegisterRequest) -> AuthResponse:
    if settings.RESTRICTED_SCHOOL_AUTH_ENABLED:
        raise HTTPException(status_code=403, detail="Registration is limited to verified school accounts.")
    if not db.is_enabled():
        raise HTTPException(status_code=503, detail="PostgreSQL is not connected.")
    if settings.REQUIRE_EMAIL_VERIFICATION:
        if not payload.verification_code or not db.verify_email_code(payload.email, payload.verification_code):
            raise HTTPException(status_code=400, detail="Verification code is wrong or expired.")
    try:
        user = db.create_user(payload.username, payload.email, payload.password)
    except Exception as exc:
        detail = str(exc)
        if "users_username_key" in detail or "users_email_key" in detail or "duplicate key" in detail:
            raise HTTPException(status_code=409, detail="That username or email is already registered.") from exc
        raise
    return _auth_response(user)


@app.get("/api/auth/google/config", response_model=GoogleClientConfigResponse)
async def google_client_config() -> GoogleClientConfigResponse:
    if settings.SCHOOL_GITHUB_AUTH_ENABLED:
        return GoogleClientConfigResponse(client_id="", hosted_domain=None)
    hosted_domain = sorted(settings.ALLOWED_GOOGLE_DOMAINS)[0] if settings.ALLOWED_GOOGLE_DOMAINS else None
    return GoogleClientConfigResponse(client_id=settings.GOOGLE_CLIENT_ID, hosted_domain=hosted_domain)


def _verify_google_credential(credential: str) -> dict[str, str]:
    if not settings.GOOGLE_CLIENT_ID:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured.")

    try:
        data = google_id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            settings.GOOGLE_CLIENT_ID,
        )
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Could not verify Google sign-in.") from exc

    if data.get("iss") not in {"accounts.google.com", "https://accounts.google.com"}:
        raise HTTPException(status_code=401, detail="Google sign-in issuer is invalid.")
    if data.get("email_verified") is not True:
        raise HTTPException(status_code=401, detail="Google email is not verified.")
    if not data.get("email") or not data.get("sub"):
        raise HTTPException(status_code=401, detail="Google sign-in response is missing account details.")

    hosted_domain = str(data.get("hd") or "").lower()
    if settings.SCHOOL_GOOGLE_AUTH_ENABLED and hosted_domain not in settings.ALLOWED_GOOGLE_DOMAINS:
        allowed = " or ".join(f"@{domain}" for domain in sorted(settings.ALLOWED_GOOGLE_DOMAINS))
        raise HTTPException(
            status_code=403,
            detail=(
                f"Please choose your UNC Charlotte Google account ({allowed}). "
                "Personal Google accounts cannot access Socratic-Chat."
            ),
        )

    return {
        "email": str(data["email"]),
        "sub": str(data["sub"]),
        "name": str(data.get("name") or str(data["email"]).split("@", 1)[0]),
    }


@app.post("/api/auth/google", response_model=AuthResponse)
async def google_auth(payload: GoogleAuthRequest) -> AuthResponse:
    if settings.SCHOOL_GITHUB_AUTH_ENABLED:
        raise HTTPException(status_code=403, detail="Sign in with a verified school email through GitHub.")
    if not db.is_enabled():
        raise HTTPException(status_code=503, detail="PostgreSQL is not connected.")

    profile = _verify_google_credential(payload.credential)
    user = db.find_or_create_google_user(profile["email"], profile["sub"], profile.get("name"))
    return _auth_response(user)


@app.post("/api/auth/login", response_model=AuthResponse)
async def login(payload: LoginRequest) -> AuthResponse:
    if not settings.ALLOW_PASSWORD_LOGIN:
        raise HTTPException(status_code=403, detail="ID and password sign-in is disabled.")
    if not db.is_enabled():
        raise HTTPException(status_code=503, detail="PostgreSQL is not connected.")
    user = db.authenticate_user(
        payload.identifier,
        payload.password,
        require_google=settings.SCHOOL_GOOGLE_AUTH_ENABLED,
        require_github=settings.SCHOOL_GITHUB_AUTH_ENABLED,
    )
    if not user:
        detail = "Socratic-Chat ID/email or password is incorrect."
        if settings.RESTRICTED_SCHOOL_AUTH_ENABLED:
            detail += " New users must complete school verification first."
        raise HTTPException(status_code=401, detail=detail)
    return _auth_response(user)


@app.post("/api/auth/session/refresh", response_model=SessionRefreshResponse)
async def refresh_session(request: Request) -> SessionRefreshResponse:
    user_id = _session_user_id(request)
    session = auth.request_session(request) or {}
    access_token, expires_in_seconds = auth.issue_session(user_id, canvas_course_id=session.get("canvas_course_id"))
    return SessionRefreshResponse(access_token=access_token, expires_in_seconds=expires_in_seconds)


@app.post("/api/auth/onboarding", response_model=CurrentUserResponse)
async def complete_account_setup(payload: OnboardingRequest, request: Request) -> CurrentUserResponse:
    user_id = _session_user_id(request)
    if settings.SCHOOL_GITHUB_AUTH_ENABLED:
        password = secrets.token_urlsafe(32)
    elif not payload.password or payload.password != payload.password_confirmation:
        raise HTTPException(status_code=400, detail="Password and password confirmation must match.")
    else:
        password = payload.password
    try:
        user = db.complete_onboarding(user_id, payload.username, password, payload.position)
    except ValueError as exc:
        detail = str(exc)
        status_code = 409 if "already" in detail.lower() or "in use" in detail.lower() else 400
        raise HTTPException(status_code=status_code, detail=detail) from exc
    return CurrentUserResponse(user=user)


@app.get("/api/auth/me", response_model=CurrentUserResponse)
async def current_user(request: Request) -> CurrentUserResponse:
    user_id = _session_user_id(request)
    user = db.get_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Account was not found.")
    from app.monitoring.pipeline_diagnostics import enabled as pipeline_logs_enabled

    account = auth.account_for_session(user, auth.request_session(request))
    return CurrentUserResponse(
        user=account, pipeline_logs_enabled=pipeline_logs_enabled() and int(account["authority_level"]) <= 1,
    )


@app.get("/api/admin/instructor-requests", response_model=list[UserProfile])
async def instructor_requests(request: Request) -> list[dict[str, object]]:
    _require_authority(request, 0)
    return db.list_pending_instructor_requests()


@app.post("/api/admin/users/{user_id}/authority", response_model=CurrentUserResponse)
async def update_user_authority(
    user_id: str, payload: AuthorityUpdateRequest, request: Request
) -> CurrentUserResponse:
    admin = _require_authority(request, 0)
    if str(admin["user_id"]) == user_id:
        raise HTTPException(status_code=400, detail="Administrators cannot change their own authority here.")
    try:
        user = db.set_user_authority(user_id, payload.authority_level)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CurrentUserResponse(user=user)


@app.get("/api/courses", response_model=CourseListResponse)
async def list_courses(request: Request) -> CourseListResponse:
    user_id = _current_user_id(request)
    return CourseListResponse(courses=db.list_courses_for_user(user_id))


@app.post("/api/courses", response_model=CourseSummary)
async def create_course(payload: CourseCreateRequest, request: Request) -> CourseSummary:
    instructor = _require_authority(request, 1)
    try:
        course = db.create_course(
            str(instructor["user_id"]),
            payload.course_code,
            payload.title,
            payload.description,
        )
    except Exception as exc:
        detail = str(exc)
        if "courses_instructor_id_course_code_key" in detail or "duplicate key" in detail:
            raise HTTPException(status_code=409, detail="You already have a course with that code.") from exc
        raise
    course["membership_role"] = "instructor"
    course["membership_status"] = "approved"
    return CourseSummary(**course)


@app.delete("/api/courses/{course_id}", response_model=CourseDeleteResponse)
async def delete_course(course_id: str, request: Request) -> CourseDeleteResponse:
    instructor = _require_authority(request, 1)
    deleted_course = db.delete_course(str(instructor["user_id"]), course_id)
    if deleted_course is None:
        raise HTTPException(status_code=404, detail="Course not found or you do not manage it.")
    return CourseDeleteResponse(
        **deleted_course,
        message=f"{deleted_course['course_code']} was permanently deleted.",
    )


@app.post("/api/courses/{course_id}/request-access", response_model=CourseAccessRequestResponse)
async def request_course_access(course_id: str, request: Request) -> CourseAccessRequestResponse:
    user_id = _current_user_id(request)
    try:
        membership = db.request_course_access(course_id, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    message = (
        "You already have access to this course."
        if membership["status"] == "approved"
        else "Access request sent to the instructor."
    )
    return CourseAccessRequestResponse(membership=membership, message=message)


@app.get("/api/instructor/access-requests", response_model=list[CourseMembership])
async def list_course_access_requests(request: Request, course_id: str | None = None) -> list[dict[str, object]]:
    instructor = _require_authority(request, 1)
    return db.list_pending_course_requests(str(instructor["user_id"]), course_id=course_id)


@app.post("/api/instructor/access-requests/{membership_id}/review", response_model=CourseMembership)
async def review_course_access_request(
    membership_id: str,
    payload: CourseAccessReviewRequest,
    request: Request,
) -> CourseMembership:
    instructor = _require_authority(request, 1)
    try:
        membership = db.review_course_request(
            str(instructor["user_id"]),
            membership_id,
            payload.decision,
            payload.rejection_reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CourseMembership(**membership)


@app.get("/api/instructor/enrolled-students", response_model=list[CourseMembership])
async def list_enrolled_course_students(request: Request, course_id: str) -> list[dict[str, object]]:
    instructor = _require_authority(request, 1)
    return db.list_approved_course_students(str(instructor["user_id"]), course_id)


@app.delete("/api/instructor/enrolled-students/{membership_id}", response_model=CourseMembership)
async def remove_enrolled_course_student(membership_id: str, request: Request) -> CourseMembership:
    instructor = _require_authority(request, 1)
    try:
        membership = db.remove_course_student(str(instructor["user_id"]), membership_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return CourseMembership(**membership)


@app.post("/api/auth/github/start", response_model=GitHubAuthorizeResponse)
async def github_start(request: Request) -> GitHubAuthorizeResponse:
    if not settings.GITHUB_CLIENT_ID or not settings.GITHUB_CLIENT_SECRET or not settings.GITHUB_CALLBACK_URL:
        raise HTTPException(status_code=503, detail="GitHub sign-in is not configured.")
    user_id = (
        None
        if settings.SCHOOL_GITHUB_AUTH_ENABLED
        else auth.current_user_id(request, required=False)
    )
    state = db.create_github_oauth_state(user_id)
    query = urlencode(
        {
            "client_id": settings.GITHUB_CLIENT_ID,
            "redirect_uri": settings.GITHUB_CALLBACK_URL,
            "state": state,
            "scope": "user:email",
        }
    )
    return GitHubAuthorizeResponse(authorize_url=f"https://github.com/login/oauth/authorize?{query}")


def _frontend_github_redirect(result: str, code: str | None = None) -> RedirectResponse:
    separator = "&" if "?" in settings.FRONTEND_URL else "?"
    destination = f"{settings.FRONTEND_URL}{separator}github={quote(result)}"
    if code:
        destination += f"&code={quote(code)}"
    return RedirectResponse(destination, status_code=303)


@app.get("/api/auth/github/callback")
async def github_callback(code: str = "", state: str = "", error: str = "") -> RedirectResponse:
    if error or not code or not state:
        return _frontend_github_redirect("cancelled")

    state_record = db.consume_github_oauth_state(state)
    if state_record is None:
        return _frontend_github_redirect("invalid_state")

    try:
        token_response = requests.post(
            "https://github.com/login/oauth/access_token",
            data={
                "client_id": settings.GITHUB_CLIENT_ID,
                "client_secret": settings.GITHUB_CLIENT_SECRET,
                "code": code,
                "redirect_uri": settings.GITHUB_CALLBACK_URL,
            },
            headers={"Accept": "application/json"},
            timeout=15,
        )
        token_response.raise_for_status()
        access_token = token_response.json().get("access_token")
        if not access_token:
            return _frontend_github_redirect("token_error")

        profile_response = requests.get(
            "https://api.github.com/user",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {access_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=15,
        )
        profile_response.raise_for_status()
        profile = profile_response.json()
        github_id = int(profile["id"])
        github_username = str(profile["login"])
        user_id = state_record.get("user_id")
        if settings.SCHOOL_GITHUB_AUTH_ENABLED or not user_id:
            emails_response = requests.get(
                "https://api.github.com/user/emails",
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {access_token}",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                timeout=15,
            )
            emails_response.raise_for_status()
            verified_emails = [
                item for item in emails_response.json()
                if item.get("verified") is True
                and item.get("email")
            ]
            if settings.SCHOOL_GITHUB_AUTH_ENABLED:
                verified_emails = [
                    item
                    for item in verified_emails
                    if str(item["email"]).rsplit("@", 1)[-1].lower()
                    in settings.ALLOWED_GITHUB_EMAIL_DOMAINS
                ]
            if not verified_emails:
                return _frontend_github_redirect(
                    "school_email_required"
                    if settings.SCHOOL_GITHUB_AUTH_ENABLED
                    else "verified_email_required"
                )
            verified_email = str(
                sorted(
                    verified_emails,
                    key=lambda item: not bool(item.get("primary")),
                )[0]["email"]
            ).lower()
            user = db.find_or_create_github_user(
                verified_email,
                github_id,
                github_username,
                str(profile.get("name") or github_username),
            )
            login_code = db.create_github_login_code(str(user["user_id"]))
            return _frontend_github_redirect("verified", login_code)

        db.link_github_account(user_id, github_id, github_username)
    except (AttributeError, KeyError, TypeError, ValueError, requests.RequestException):
        return _frontend_github_redirect("error")

    return _frontend_github_redirect("connected")


@app.post("/api/auth/github/exchange", response_model=AuthResponse)
async def github_exchange(payload: GitHubExchangeRequest) -> AuthResponse:
    user_id = db.consume_github_login_code(payload.code)
    if not user_id:
        raise HTTPException(status_code=401, detail="GitHub sign-in expired or was already used.")
    user = db.get_user_by_id(user_id)
    if user is None or not user.get("github_connected"):
        raise HTTPException(status_code=401, detail="Verified GitHub account was not found.")
    return _auth_response(user)


@app.get("/api/conversations", response_model=ConversationListResponse)
async def list_conversations(request: Request) -> ConversationListResponse:
    user_id = _current_user_id(request)
    if not db.is_enabled():
        return ConversationListResponse(conversations=[])
    course_id = request.query_params.get("course_id")
    if course_id:
        _require_course_access(request, course_id)
    return ConversationListResponse(
        conversations=db.list_conversations(user_id=user_id, course_id=course_id)
    )


@app.get("/api/conversations/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(conversation_id: str, request: Request) -> ConversationResponse:
    user_id = _current_user_id(request)
    if not db.is_enabled():
        return ConversationResponse(conversation_id=conversation_id, messages=[])
    if not db.conversation_belongs_to(conversation_id, user_id):
        raise HTTPException(status_code=404, detail="Chat not found.")
    all_messages = db.get_messages(conversation_id, limit=None)
    return ConversationResponse(
        conversation_id=conversation_id,
        messages=all_messages[-50:],
        learning_topic=_learning_topic_from_history(all_messages),
    )


@app.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str, request: Request) -> dict[str, bool]:
    user_id = _current_user_id(request)
    if not db.is_enabled():
        return {"deleted": False}
    if not db.conversation_belongs_to(conversation_id, user_id):
        return {"deleted": False}
    return {"deleted": db.delete_conversation(conversation_id)}


@app.get("/api/documents/files", response_model=RagFileListResponse)
async def list_uploaded_files(request: Request) -> RagFileListResponse:
    user_id = _current_user_id(request)
    if not db.is_enabled():
        return RagFileListResponse(files=[])
    conversation_id = request.query_params.get("conversation_id")
    try:
        files = db.list_rag_files(conversation_id=conversation_id, user_id=user_id)
    except TypeError:
        files = db.list_rag_files(conversation_id=conversation_id)
    return RagFileListResponse(files=files)


@app.get("/api/documents/files/{file_id}/download")
async def download_uploaded_file(file_id: str, request: Request) -> Response:
    user_id = _current_user_id(request)
    if not db.is_enabled():
        raise HTTPException(status_code=503, detail="PostgreSQL is not connected.")

    file = db.get_rag_file(file_id, user_id=user_id)
    if not file:
        raise HTTPException(status_code=404, detail="File not found.")

    filename = str(file["filename"])
    content_type = str(file["content_type"] or "application/octet-stream")
    quoted_filename = quote(filename)
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quoted_filename}",
        "Content-Length": str(file["file_size"]),
    }
    return Response(content=file["content"], media_type=content_type, headers=headers)


@app.post("/api/documents/text", response_model=IngestResponse)
async def add_text_document(payload: TextDocumentRequest, request: Request) -> IngestResponse:
    user = _require_authority(request, 1)
    content = payload.text.encode("utf-8")
    file_id = db.save_rag_file(
        payload.title, "text/plain; charset=utf-8", content, user_id=str(user["user_id"]),
    )
    if not file_id:
        raise HTTPException(status_code=503, detail="PostgreSQL is required to index documents.")
    doc_id, chunks_added = ingest_text(payload.title, payload.text, file_id=file_id)
    message = "Text added to the knowledge base." if chunks_added else "That text was already indexed."
    return IngestResponse(document_id=doc_id, chunks_added=chunks_added, documents_scanned=1, message=message)


@app.post("/api/documents/scan", response_model=IngestResponse)
async def scan_documents(request: Request) -> IngestResponse:
    _require_authority(request, 1)
    documents_scanned, chunks_added, skipped_files = scan_raw_docs()
    if documents_scanned == 0:
        message = "No .txt, .md, .pdf, .tex, .html, or .htm files found in backend/data/raw_docs."
    elif chunks_added == 0:
        message = "Documents were found, but no new chunks were added. They may already be indexed."
    else:
        message = "Documents scanned successfully."
    return IngestResponse(
        chunks_added=chunks_added,
        documents_scanned=documents_scanned,
        skipped_files=skipped_files,
        message=message,
    )


def _chat_title_from_uploads(files: list[object]) -> str:
    filenames: list[str] = []
    seen = set()
    for upload in files:
        filename = Path(getattr(upload, "filename", "") or "upload.txt").name
        if not filename or filename in seen:
            continue
        seen.add(filename)
        filenames.append(filename)

    if not filenames:
        return "Uploaded documents"

    if len(filenames) == 1:
        return filenames[0]

    return f"{filenames[0]} + {len(filenames) - 1} more"


@app.post("/api/documents/upload", response_model=IngestResponse)
async def upload_document(request: Request) -> IngestResponse:
    user = _require_authority(request, 1)
    user_id = str(user["user_id"])
    try:
        form = await request.form()
    except (AssertionError, RuntimeError) as exc:
        raise HTTPException(status_code=501, detail="Install python-multipart to upload files.") from exc

    files = form.getlist("files") or form.getlist("file")
    if not files:
        raise HTTPException(status_code=400, detail="Choose at least one file to upload.")

    conversation_id = form.get("conversation_id")
    chat_title = _chat_title_from_uploads(files)
    if conversation_id and db.is_enabled():
        db.ensure_conversation(str(conversation_id), chat_title, user_id=user_id)
        if hasattr(db, "set_conversation_title"):
            db.set_conversation_title(str(conversation_id), chat_title, user_id=user_id)

    settings.RAW_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    chunks_added = 0
    documents_scanned = 0
    files_stored = 0
    skipped_files: list[str] = []

    store_suffixes = RAG_DOCUMENT_SUFFIXES | {".png", ".jpg", ".jpeg", ".gif", ".webp"}
    rag_suffixes = RAG_DOCUMENT_SUFFIXES

    for upload in files:
        filename = Path(getattr(upload, "filename", "") or "upload.txt").name
        suffix = Path(filename).suffix.lower()
        if suffix not in store_suffixes:
            skipped_files.append(filename)
            continue

        content = upload.file.read()
        target = settings.RAW_DOCS_DIR / filename
        target.write_bytes(content)

        file_id = None
        if db.is_enabled():
            file_id = db.save_rag_file(
                filename,
                getattr(upload, "content_type", "") or "application/octet-stream",
                content,
                str(conversation_id) if conversation_id else None,
                user_id=user_id,
            )
            files_stored += 1

        added = 0
        if suffix in rag_suffixes:
            if not file_id:
                raise HTTPException(status_code=503, detail="PostgreSQL is required to index documents.")
            try:
                _, added = ingest_file(
                    target, str(conversation_id) if conversation_id else None, file_id=file_id,
                )
            except EmbeddingError as error:
                raise HTTPException(status_code=503, detail=str(error)) from error
            except DocumentTextError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            except OfficeParserUnavailable as error:
                raise HTTPException(status_code=503, detail=str(error)) from error
            documents_scanned += 1
        chunks_added += added

    if documents_scanned == 0:
        message = "No supported files were uploaded. Use text, PDF, HTML, Word, PowerPoint, or common image files."
    elif chunks_added == 0:
        message = "Uploaded file(s) were already indexed."
    else:
        message = "Uploaded file(s) added to the knowledge base."

    return IngestResponse(
        chunks_added=chunks_added,
        documents_scanned=documents_scanned,
        files_stored=files_stored,
        skipped_files=skipped_files,
        message=message,
    )


@app.get("/api/courses/{course_id}/documents", response_model=RagFileListResponse)
async def list_course_documents(course_id: str, request: Request) -> RagFileListResponse:
    _require_course_access(request, course_id, manage=True)
    return RagFileListResponse(files=db.list_rag_files(course_id=course_id))


@app.post("/api/courses/{course_id}/documents/upload", response_model=IngestResponse)
async def upload_course_documents(course_id: str, request: Request) -> IngestResponse:
    instructor = _require_course_access(request, course_id, manage=True)
    instructor_id = str(instructor["user_id"])
    try:
        form = await request.form()
    except (AssertionError, RuntimeError) as exc:
        raise HTTPException(status_code=501, detail="Install python-multipart to upload files.") from exc

    files = form.getlist("files") or form.getlist("file")
    if not files:
        raise HTTPException(status_code=400, detail="Choose at least one file to upload.")

    chunks_added = 0
    documents_scanned = 0
    files_stored = 0
    skipped_files: list[str] = []
    supported_suffixes = RAG_DOCUMENT_SUFFIXES

    for upload in files:
        filename = Path(getattr(upload, "filename", "") or "upload.txt").name
        suffix = Path(filename).suffix.lower()
        if suffix not in supported_suffixes:
            skipped_files.append(filename)
            continue

        content = upload.file.read()
        upload_dir = settings.RAW_DOCS_DIR / course_id / secrets.token_hex(8)
        upload_dir.mkdir(parents=True, exist_ok=True)
        target = upload_dir / filename
        target.write_bytes(content)

        file_id = db.save_rag_file(
            filename,
            getattr(upload, "content_type", "") or "application/octet-stream",
            content,
            user_id=instructor_id,
            course_id=course_id,
        )
        if not file_id:
            raise HTTPException(status_code=503, detail="PostgreSQL is required to index documents.")
        try:
            _, added = ingest_file(target, course_id=course_id, file_id=file_id)
        except EmbeddingError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except DocumentTextError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except OfficeParserUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        chunks_added += added
        documents_scanned += 1
        files_stored += 1

    if documents_scanned == 0:
        message = "No course documents were uploaded. Use text, PDF, HTML, Word, or PowerPoint files."
    elif chunks_added == 0:
        message = "The course documents were stored; matching content was already indexed."
    else:
        message = "Course documents were published to the student knowledge base."

    return IngestResponse(
        chunks_added=chunks_added,
        documents_scanned=documents_scanned,
        files_stored=files_stored,
        skipped_files=skipped_files,
        message=message,
    )


@app.delete("/api/courses/{course_id}/documents/{file_id}")
async def delete_course_document(course_id: str, file_id: str, request: Request) -> dict[str, object]:
    _require_course_access(request, course_id, manage=True)
    removed = db.delete_course_document(file_id, course_id)
    if removed is None:
        raise HTTPException(status_code=404, detail="Course document was not found.")
    return {
        "deleted": True,
        "filename": removed["filename"],
        "chunks_removed": int(removed.get("chunks_removed") or 0),
    }


RETIRED_CHAT_MESSAGE = (
    "General chat is retired. Open a published Socratic assignment and work through its task objectives."
)


@app.post("/api/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest, request: Request) -> ChatResponse:
    raise HTTPException(410, RETIRED_CHAT_MESSAGE)


@app.post("/api/chat/stream")
async def chat_stream(payload: ChatRequest, request: Request):
    raise HTTPException(410, RETIRED_CHAT_MESSAGE)


@app.post("/api/public/socratic", response_model=PublicSocraticResponse)
async def public_socratic_chat(payload: PublicSocraticRequest) -> PublicSocraticResponse:
    raise HTTPException(410, RETIRED_CHAT_MESSAGE)


@app.post("/api/chat/sample-answer", response_model=SampleAnswerResponse)
async def sample_answer(payload: SampleAnswerRequest, request: Request) -> SampleAnswerResponse:
    raise HTTPException(410, RETIRED_CHAT_MESSAGE)


app.mount("/", StaticFiles(directory=settings.FRONTEND_DIR, html=True), name="frontend")
