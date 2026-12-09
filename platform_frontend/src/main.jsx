import StudentAssignmentBrowser from "./StudentAssignmentBrowser";
import SDLWorkspace from "./SDLWorkspace";
import React, { useEffect, useRef, useState } from "react";
import {
  BrowserRouter,
  Routes,
  Route,
  Navigate,
  Link,
  useNavigate,
  useLocation,
  useParams,
} from "react-router-dom";
import {
  api,
  cachedAssignmentView,
  preloadAssignment,
  session,
  logout,
  TOOLS,
  date,
  label,
  SESSION_KEY,
} from "./api";
import AssignmentEditor from "./AssignmentEditor";
import CreateActivity from "./CreateActivity";
import InstructorActivityPage, {
  AnalyticsPage,
} from "./InstructorActivityPage";
import { loadCourseContext, cachedCourseContext } from "./courseContext";
import StudentWorkspace from "./StudentWorkspace";
import StudentSharingSettings from "./StudentSharingSettings";
import PipelineLogs from "./PipelineLogs";
import "./styles.css";

import { Notice, Badge, GenerationStatus } from "./ui";

const THEME_KEY = "socratic_chat_theme";
const THEME_OPTIONS = ["light", "dark", "system"];

function getThemePreference() {
  const storedTheme = localStorage.getItem(THEME_KEY);
  return THEME_OPTIONS.includes(storedTheme) ? storedTheme : "light";
}

function ThemeSelector() {
  const [preference, setPreference] = useState(getThemePreference);

  useEffect(() => {
    const systemTheme = window.matchMedia?.("(prefers-color-scheme: dark)");
    const applyTheme = () => {
      const resolvedTheme =
        preference === "system" && systemTheme?.matches
          ? "dark"
          : preference === "dark"
            ? "dark"
            : "light";
      document.documentElement.dataset.theme = resolvedTheme;
      document.documentElement.dataset.themePreference = preference;
      document
        .querySelector('meta[name="theme-color"]')
        ?.setAttribute(
          "content",
          resolvedTheme === "dark" ? "#0c1020" : "#4f46e5",
        );
    };

    applyTheme();
    if (preference !== "system" || !systemTheme) return undefined;
    systemTheme.addEventListener("change", applyTheme);
    return () => systemTheme.removeEventListener("change", applyTheme);
  }, [preference]);

  return (
    <label className="platform-theme-picker">
      <span>Theme</span>
      <select
        aria-label="Choose color theme"
        value={preference}
        onChange={(event) => {
          localStorage.setItem(THEME_KEY, event.target.value);
          setPreference(event.target.value);
        }}
      >
        <option value="light">Light</option>
        <option value="dark">Dark</option>
        <option value="system">System</option>
      </select>
    </label>
  );
}

function BrandLockup({ compact = false }) {
  return (
    <span className={`brand-lockup${compact ? " compact-brand" : ""}`}>
      <svg className="brand-mark" viewBox="0 0 44 44" aria-hidden="true">
        <path d="M22 12c-2-3-7-3-9 0-4-1-7 2-6 6-3 2-3 6 0 8-1 4 2 7 5 7 2 4 7 4 10 0m0-21c2-3 7-3 9 0 4-1 7 2 6 6 3 2 3 6 0 8 1 4-2 7-5 7-2 4-7 4-10 0M22 12v21" />
        <path d="M13 17c3-1 5 1 5 4M9 25c3-2 6 0 6 4m16-12c-3-1-5 1-5 4m9 4c-3-2-6 0-6 4" />
      </svg>
      <span className="brand-name">
        Learning<span>Lab</span>
        {!compact && <small>Guide, Learn, Think!</small>}
      </span>
    </span>
  );
}

function ToolIcon({ tool }) {
  if (tool === "socratic") {
    return (
      <svg viewBox="0 0 32 32" aria-hidden="true">
        <path d="M6 7.5h14a4 4 0 0 1 4 4v5a4 4 0 0 1-4 4h-7l-5 4v-4H6a4 4 0 0 1-4-4v-5a4 4 0 0 1 4-4Z" />
        <path d="M15 24.5h8l4 3v-3h1a2 2 0 0 0 2-2v-7a2 2 0 0 0-2-2h-1" />
      </svg>
    );
  }
  if (tool === "reflections") {
    return (
      <svg viewBox="0 0 32 32" aria-hidden="true">
        <path d="M8 3.5h13l5 5v20H8a3 3 0 0 1-3-3v-19a3 3 0 0 1 3-3Z" />
        <path d="M21 3.5v6h5M10 15h11M10 20h8M10 25h6" />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true">
      <path d="M16 3.5 27 9.8v12.4L16 28.5 5 22.2V9.8Z" />
      <path d="m11 16 3 3 7-7M16 3.5v4M5 9.8l3.5 2M27 9.8l-3.5 2" />
    </svg>
  );
}

export function App() {
  const { pathname, search } = useLocation();
  const aiducatePage = ["/professor/analytics", "/professor/reflection-analysis"].includes(pathname);
  useEffect(() => {
    if (!aiducatePage) return;
    const previous = document.title;
    document.title = "AIDucate · Instructor workspace";
    return () => { document.title = previous; };
  }, [aiducatePage]);
  const [user, setUser] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!session()?.access_token) {
      location.replace("/");
      return;
    }
    api("/auth/me")
      .then(({ user }) => {
        if (!user.onboarding_complete) {
          location.replace("/");
          return;
        }
        setUser(user);
      })
      .catch((e) => setError(e.message));
    const id = setInterval(
      async () => {
        try {
          const refreshed = await api("/auth/session/refresh", {
            method: "POST",
          });
          localStorage.setItem(
            SESSION_KEY,
            JSON.stringify({
              ...session(),
              access_token: refreshed.access_token,
              expires_at: Date.now() + refreshed.expires_in_seconds * 1000,
            }),
          );
        } catch (e) {
          setError(e.message);
        }
      },
      20 * 60 * 1000,
    );
    return () => clearInterval(id);
  }, []);
  if (!user)
    return (
      <main className="loading">
        <BrandLockup />
        <Notice error={error} />
        {!error && <GenerationStatus message="Opening your workspace…" fullScreen />}
        {error && <a href="/">Return to sign in</a>}
      </main>
    );
  const isProfessor = user.authority_level <= 1;
  const home = isProfessor ? "/professor" : "/student";
  return (
    <>
      <header className="site-header">
        <Link className="brand" to={aiducatePage ? "/professor/analytics" : home}>
          {aiducatePage ? <strong className="aid-header-brand">AIDucate</strong> : <BrandLockup />}
        </Link>
        <nav aria-label="Main navigation">
          {isProfessor ? (
            <>
              <Link
                to={home}
                aria-current={pathname === "/professor" ? "page" : undefined}
              >
                Professor dashboard
              </Link>
              <Link to="/professor/logs" aria-current={pathname === "/professor/logs" ? "page" : undefined}>
                Pipeline logs
              </Link>
              <Link
                to="/professor/analytics"
                aria-current={
                  pathname === "/professor/analytics" ? "page" : undefined
                }
              >
                AIducate
              </Link>
            </>
          ) : (
            <>
              <Link to={home}>Dashboard</Link>
              <Link to="/student/sharing" aria-current={pathname === "/student/sharing" ? "page" : undefined}>
                Sharing settings
              </Link>
            </>
          )}
        </nav>
        <div className="identity">
          <ThemeSelector />
          <span>{user.display_name || user.username}</span>
          <button className="quiet" onClick={logout}>
            Log out
          </button>
        </div>
      </header>
      <main className="main">
        <Routes>
          <Route path="/" element={<Navigate to={home} replace />} />
          <Route
            path="/professor"
            element={
              isProfessor ? (
                <Dashboard professor />
              ) : (
                <Navigate to={home} replace />
              )
            }
          />
          <Route path="/professor/logs" element={isProfessor ? <PipelineLogs /> : <Navigate to={home} replace />} />
          <Route path="/professor/reflection-analysis" element={<Navigate to={isProfessor ? { pathname: "/professor/analytics", search } : home} replace />} />
          <Route
            path="/professor/analytics"
            element={
              isProfessor ? <AnalyticsPage /> : <Navigate to={home} replace />
            }
          />
          <Route
            path="/professor/activities/new"
            element={
              isProfessor ? <CreateActivity /> : <Navigate to={home} replace />
            }
          />
          <Route
            path="/professor/activities/:id"
            element={
              isProfessor ? (
                <InstructorActivityPage />
              ) : (
                <Navigate to={home} replace />
              )
            }
          />
          <Route
            path="/professor/activities/:id/settings"
            element={
              isProfessor ? <CreateActivity /> : <Navigate to={home} replace />
            }
          />
          <Route
            path="/professor/tools/:tool"
            element={
              isProfessor ? <ToolDashboard /> : <Navigate to={home} replace />
            }
          />
          <Route
            path="/professor/assignments/:id"
            element={
              isProfessor ? (
                <AssignmentEditor />
              ) : (
                <Navigate to={home} replace />
              )
            }
          />
          <Route
            path="/professor/tools/:tool/assignments/:id"
            element={
              isProfessor ? (
                <AssignmentEditorRoute />
              ) : (
                <Navigate to={home} replace />
              )
            }
          />
          <Route
            path="/student"
            element={
              !isProfessor ? <Dashboard /> : <Navigate to={home} replace />
            }
          />
          <Route
            path="/student/sharing"
            element={!isProfessor ? <StudentSharingSettings /> : <Navigate to={home} replace />}
          />
          <Route
            path="/student/assignments/:id"
            element={
              !isProfessor ? (
                <StudentAssignmentEntry user={user} />
              ) : (
                <Navigate to={home} replace />
              )
            }
          />
          <Route
            path="*"
            element={
              <div className="empty">
                <h1>Page not found</h1>
                <Link to={home}>Return to your dashboard</Link>
              </div>
            }
          />
        </Routes>
      </main>
      <footer>
        {aiducatePage ? <strong>AIDucate</strong> : <><BrandLockup compact /><span>Guide. Reflect. Practice.</span></>}
      </footer>
    </>
  );
}

function AssignmentEditorRoute() {
  return <InstructorActivityPage />;
}

function StudentAssignmentEntry({ user }) {
  const { id } = useParams();
  const [item, setItem] = useState(() =>
    cachedAssignmentView(`/platform/assignments/${id}`),
  );
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api(`/platform/assignments/${id}`)
      .then((value) => {
        if (!active) return;
        setItem(value);
      })
      .catch((e) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, [id]);
  if (error) return <Notice error={error} />;
  return item ? (
    item.tool === "self-directed-learning" ? (
      <SDLWorkspace key={id} assignmentId={id} />
    ) : (
      <StudentWorkspace user={user} />
    )
  ) : (
    <p role="status">Opening assignment…</p>
  );
}

function useAssignments({ allCourses = false } = {}) {
  const [items, setItems] = useState(() => {
    if (allCourses) return cachedAssignmentView("/platform/assignments");
    const context = cachedCourseContext();
    return context
      ? cachedAssignmentView(
          `/platform/assignments?course_id=${encodeURIComponent(context.course_id)}`,
        )
      : null;
  });
  const [error, setError] = useState("");
  const reload = () =>
    (allCourses
      ? api("/platform/assignments")
      : loadCourseContext().then((context) =>
          api(
            `/platform/assignments?course_id=${encodeURIComponent(context.course_id)}`,
          ),
        ))
      .then((data) => {
        setItems(data);
        setError("");
      })
      .catch((e) => setError(e.message));
  useEffect(() => {
    reload();
  }, [allCourses]);
  return { items, error, reload };
}

function useCourses() {
  const [courses, setCourses] = useState(null),
    [error, setError] = useState("");
  const reload = () =>
    api("/courses")
      .then(({ courses: loaded }) => {
        setCourses(loaded);
        setError("");
      })
      .catch((e) => setError(e.message));
  useEffect(() => {
    reload();
  }, []);
  return { courses, error, reload };
}

function AssignmentList({ items, professor, view = "list", highlightId = null, highlightRef = null, onChanged }) {
  const [deleteId, setDeleteId] = useState(null);
  const [canvasToken, setCanvasToken] = useState("");
  const [canvasCourseId, setCanvasCourseId] = useState("");
  const [deleteConfirm, setDeleteConfirm] = useState("");
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  async function deleteCanvasAssignment(item) {
    setDeleteBusy(true);
    setDeleteError("");
    try {
      await api(`/platform/assignments/${item.id}/delete-in-canvas`, {
        method: "POST",
        body: {
          access_token: canvasToken,
          ...(!item.canvas_course_id ? { course_id: Number(canvasCourseId) } : {}),
        },
      });
      setDeleteId(null);
      setCanvasToken("");
      setCanvasCourseId("");
      setDeleteConfirm("");
      await onChanged?.();
    } catch (error) {
      setDeleteError(error.message);
    } finally {
      setDeleteBusy(false);
    }
  }
  if (!items.length)
    return (
      <div className="empty">
        <h3>
          {professor
            ? "Assignments from all instructors will appear here"
            : "You’re all caught up here"}
        </h3>
        <p>
          {professor
            ? "No assignments have been created yet. Create an activity to get started."
            : "Published assignments appear here once your professor assigns them to you."}
        </p>
      </div>
    );
  return (
    <div
      className={`assignment-list${view === "cards" ? " assignment-cards" : ""}`}
    >
      {items
        .filter((item) => item.tool !== "student-agent")
        .map((item) => {
          const tool = TOOLS[item.tool];
          const canOpen = !professor || item.can_manage !== false;
          const justPublished = professor && item.id === highlightId;
          const pastDue = professor && item.status === "published" &&
            item.due_at && new Date(item.due_at).getTime() < Date.now();
          const professorPath = !tool
            ? `/professor/assignments/${item.id}`
            : item.status === "draft" || item.tool === "self-directed-learning"
              ? `/professor/activities/${item.id}`
              : `/professor/tools/${item.tool}/assignments/${item.id}`;
          return (
            <article
              className={`assignment-row${justPublished ? " is-just-published" : ""}`}
              style={{ "--tool-color": tool?.color || "#65708a" }}
              key={item.id}
              ref={justPublished ? highlightRef : null}
              onPointerEnter={() => professor && canOpen && preloadAssignment(item.id)}
              onFocus={() => professor && canOpen && preloadAssignment(item.id)}
            >
              <div
                className="tool-mark"
                style={{ "--tool-color": tool?.color || "#65708a" }}
                aria-label={tool?.name || "Choose an activity"}
              >
                {tool?.short || "?"}
              </div>
              <div className="assignment-name">
                <span className="subtle">
                  {item.course_title || item.course_code}
                  {item.course_title && item.course_code
                    ? ` (${item.course_code})`
                    : ""}
                  {" · "}
                  {tool?.name || "Choose an activity"}
                  {!professor && item.canvas_linked ? " · Canvas" : ""}
                </span>
                {justPublished && <span className="assignment-new-badge">Just published</span>}
                <h3>
                  {!canOpen ? item.title : <Link
                    className="button secondary compact"
                    to={
                      professor
                        ? professorPath
                        : `/student/assignments/${item.id}`
                    }
                  >
                    {item.title}
                  </Link>}
                </h3>
                {view === "cards" && item.instructions && (
                  <p className="assignment-card-description">
                    {item.instructions}
                  </p>
                )}
                <span className={pastDue ? "assignment-due-past" : "subtle"}>
                  {item.due_at ? `Due ${date(item.due_at)}` : "No due date"}
                </span>
              </div>
              <div className="assignment-state">
                <Badge value={professor ? item.status : item.progress} />
                {pastDue && <span className="assignment-past-due-badge">Past due</span>}
                {professor && item.status !== "draft" && (
                  <small>
                    {item.completed_count} of {item.recipient_count} completed
                  </small>
                )}
              </div>
              {!canOpen ? <span className="subtle">Course instructor access required to open</span> : (
                <div className="assignment-row-actions">
                  <Link className="button secondary compact" to={professor ? professorPath : `/student/assignments/${item.id}`}>
                    {professor ? "View" : item.progress === "completed" ? "View result" : item.progress === "in_progress" ? "Resume" : "Open assignment"}
                  </Link>
                  {professor && item.tool === "socratic" && item.status === "published" && item.config?.learning_steps?.length > 0 && (
                    <Link className="button compact" to={`/professor/activities/${item.id}/settings`}>Edit settings</Link>
                  )}
                  {justPublished && (
                    <Link className="button secondary compact" to={`/professor/activities/${item.id}`} state={{ showStudentPreview: true }}>
                      Preview as student
                    </Link>
                  )}
                  {professor && item.canvas_assignment_id && item.status !== "archived" && (
                    <button type="button" className="secondary compact" onClick={() => {
                      setDeleteId(item.id);
                      setCanvasToken("");
                      setCanvasCourseId("");
                      setDeleteConfirm("");
                      setDeleteError("");
                    }}>Delete in Canvas</button>
                  )}
                </div>
              )}
              {professor && deleteId === item.id && (
                <form className="canvas-delete-form" onSubmit={(event) => { event.preventDefault(); deleteCanvasAssignment(item); }}>
                  <strong>Delete “{item.title}” permanently from Canvas?</strong>
                  <p className="help">Canvas submissions and grades for this assignment may also be removed. LearningLab will archive the activity and retain its student records.</p>
                  <p className="help">Canvas assignment ID: {item.canvas_assignment_id}</p>
                  {!item.canvas_course_id && <label>Canvas course ID (number after /courses/ in the Canvas URL)<input type="number" min="1" required value={canvasCourseId} onChange={(event) => setCanvasCourseId(event.target.value)} /></label>}
                  <label>Instructor Canvas access token<input type="password" autoComplete="off" required minLength="10" value={canvasToken} onChange={(event) => setCanvasToken(event.target.value)} /></label>
                  <label>Type DELETE to confirm<input required value={deleteConfirm} onChange={(event) => setDeleteConfirm(event.target.value)} /></label>
                  <Notice error={deleteError} />
                  <div className="assignment-row-actions">
                    <button type="submit" disabled={deleteBusy || deleteConfirm !== "DELETE" || canvasToken.length < 10 || (!item.canvas_course_id && !canvasCourseId)}>{deleteBusy ? "Deleting…" : "Delete from Canvas and archive"}</button>
                    <button type="button" className="secondary" disabled={deleteBusy} onClick={() => { setDeleteId(null); setCanvasToken(""); setDeleteError(""); }}>Cancel</button>
                  </div>
                </form>
              )}
            </article>
          );
        })}
    </div>
  );
}

function StudentDashboard() {
  const assignments = useAssignments();
  const courseData = useCourses();
  const [expandedCourse, setExpandedCourse] = useState(
    () => new URLSearchParams(window.location.search).get("course") || "",
  );
  const [requestingCourse, setRequestingCourse] = useState("");
  const [actionError, setActionError] = useState("");

  async function requestAccess(courseId) {
    setRequestingCourse(courseId);
    setActionError("");
    try {
      await api(`/courses/${courseId}/request-access`, { method: "POST" });
      await courseData.reload();
    } catch (error) {
      setActionError(error.message);
    } finally {
      setRequestingCourse("");
    }
  }

  return (
    <>
      <div className="page-heading">
        <div>
          <p className="context">Student workspace</p>
          <h1>Chat dashboard</h1>
          <p>
            Open a course to see its assignments, or request access to another
            class.
          </p>
        </div>
        <button
          className="quiet dashboard-refresh"
          onClick={() => {
            assignments.reload();
            courseData.reload();
          }}
        >
          Refresh
        </button>
      </div>
      <Notice error={assignments.error || courseData.error || actionError} />
      <section className="section student-courses">
        <div className="section-heading">
          <h2>Your courses</h2>
        </div>
        {courseData.courses && assignments.items ? (
          courseData.courses.length ? (
            <div className="student-course-grid">
              {courseData.courses.map((course) => {
                const approved = course.membership_status === "approved";
                const expanded =
                  approved && expandedCourse === course.course_id;
                const courseAssignments = assignments.items.filter(
                  (item) => item.course_id === course.course_id,
                );
                return (
                  <article
                    className={`student-course-card${expanded ? " is-expanded" : ""}`}
                    key={course.course_id}
                  >
                    <div className="student-course-summary">
                      <div className="student-course-topline">
                        <span className="course-code">
                          {course.course_code}
                        </span>
                        <Badge
                          value={
                            course.membership_status ||
                            course.membership_role ||
                            "available"
                          }
                        />
                      </div>
                      <h3>{course.title}</h3>
                      <p>
                        {course.description ||
                          "No course description has been added yet."}
                      </p>
                      <div className="student-course-meta">
                        <span>Instructor: {course.instructor_name}</span>
                        <span>{course.document_count} document(s)</span>
                        {approved && (
                          <span>{courseAssignments.length} assignment(s)</span>
                        )}
                      </div>
                      <div className="student-course-actions">
                        {approved ? (
                          <button
                            type="button"
                            aria-expanded={expanded}
                            aria-controls={`course-assignments-${course.course_id}`}
                            onClick={() =>
                              setExpandedCourse((current) =>
                                current === course.course_id
                                  ? ""
                                  : course.course_id,
                              )
                            }
                          >
                            Assignments
                            <span aria-hidden="true">
                              {expanded ? "−" : "+"}
                            </span>
                          </button>
                        ) : course.membership_status === "pending" ? (
                          <button type="button" disabled>
                            Waiting for approval
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={requestingCourse === course.course_id}
                            onClick={() => requestAccess(course.course_id)}
                          >
                            {requestingCourse === course.course_id
                              ? "Requesting…"
                              : course.membership_status === "rejected"
                                ? "Request again"
                                : "Request access"}
                          </button>
                        )}
                      </div>
                    </div>
                    {expanded && (
                      <section
                        className="course-assignment-panel"
                        id={`course-assignments-${course.course_id}`}
                        aria-label={`${course.course_code} assignments`}
                      >
                        <div className="course-assignment-heading">
                          <div>
                            <span>{course.course_code}</span>
                            <h3>Assignments</h3>
                          </div>
                          <button
                            type="button"
                            className="quiet compact"
                            onClick={() => setExpandedCourse("")}
                          >
                            Collapse
                          </button>
                        </div>
                        <AssignmentList
                          items={courseAssignments}
                          professor={false}
                        />
                      </section>
                    )}
                  </article>
                );
              })}
            </div>
          ) : (
            <div className="empty">
              <h3>No courses are available yet</h3>
              <p>Your available and enrolled courses will appear here.</p>
            </div>
          )
        ) : (
          !assignments.error &&
          !courseData.error && <p role="status">Loading dashboard…</p>
        )}
      </section>
    </>
  );
}

function Dashboard({ professor = false }) {
  const { state: navigationState } = useLocation();
  const { items, error, reload } = useAssignments({ allCourses: true });
  const highlightedRowRef = useRef(null);
  const highlightId = professor ? navigationState?.highlightAssignmentId : null;
  const [status, setStatus] = useState("");
  useEffect(() => {
    if (!highlightId || !items?.some((item) => item.id === highlightId)) return undefined;
    const frame = requestAnimationFrame(() =>
      highlightedRowRef.current?.scrollIntoView?.({ behavior: "smooth", block: "center" }),
    );
    return () => cancelAnimationFrame(frame);
  }, [highlightId, items]);
  const filtered = (items || []).filter(
    (a) => !status || (professor ? a.status : a.progress) === status,
  );
  if (!professor)
    return (
      <StudentAssignmentBrowser
        items={items}
        error={error}
        reload={reload}
        renderItems={(filtered, view) => (
          <AssignmentList items={filtered} professor={false} view={view} />
        )}
      />
    );
  return (
    <>
      <div className="page-heading">
        <div>
          <p className="context">Professor studio</p>
          <h1>{professor ? "All assignments" : "Your assignments"}</h1>
        </div>
      </div>
      <section className="section">
        <div className="section-heading assignment-toolbar">
          {!professor && <h2>Assigned to you</h2>}
          <div className="filters">
            <select
              aria-label="Filter by status"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="">All statuses</option>
              {(professor
                ? ["draft", "published"]
                : ["not_started", "in_progress", "completed"]
              ).map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </select>
            <button
              className="quiet assignment-refresh"
              aria-label="Refresh assignments"
              title="Refresh assignments"
              onClick={reload}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M20 7v5h-5M4 17v-5h5" />
                <path d="M6.1 7a7 7 0 0 1 11.6-1L20 9M4 15l2.3 3A7 7 0 0 0 17.9 17" />
              </svg>
            </button>
          </div>
          {professor && (
            <Link
              className="button compact assignment-create"
              to="/professor/activities/new"
            >
              ＋ Create New Activity
            </Link>
          )}
        </div>
        <Notice>{navigationState?.notice}</Notice>
        <Notice error={error} />
        {items ? (
          <AssignmentList items={filtered} professor={professor} highlightId={highlightId} highlightRef={highlightedRowRef} onChanged={reload} />
        ) : (
          !error && <p role="status">Loading assignments…</p>
        )}
      </section>
    </>
  );
}

function ToolDashboard() {
  const { tool } = useParams(),
    navigate = useNavigate();
  const { items, error } = useAssignments();
  const [courses, setCourses] = useState([]),
    [course, setCourse] = useState(""),
    [courseError, setCourseError] = useState("");
  useEffect(() => {
    api("/courses")
      .then(({ courses }) =>
        setCourses(courses.filter((c) => c.membership_role === "instructor")),
      )
      .catch((e) => setCourseError(e.message));
  }, []);
  if (!TOOLS[tool]) return <Navigate to="/professor" replace />;
  const ToolShell = tool === "self-directed-learning" ? "div" : React.Fragment;
  return (
    <ToolShell {...(tool === "self-directed-learning" ? {className: "sdl-teaching-ui sdl-instructor-ui"} : {})}>
      <Link className="back" to="/professor">
        ← All tools
      </Link>
      <div className="page-heading">
        <div>
          <p className="context">{TOOLS[tool].name} workspace</p>
          <h1>Chat dashboard</h1>
          <p>{TOOLS[tool].description}</p>
        </div>
        <div className="create-controls">
          <label>
            Course
            <select value={course} onChange={(e) => setCourse(e.target.value)}>
              <option value="">Select a course</option>
              {courses.map((c) => (
                <option key={c.course_id} value={c.course_id}>
                  {c.course_code} — {c.title}
                </option>
              ))}
            </select>
          </label>
          <button
            disabled={!course}
            onClick={() =>
              navigate(
                `/professor/tools/${tool}/assignments/new?course=${course}`,
              )
            }
          >
            New assignment
          </button>
        </div>
      </div>
      <Notice error={error || courseError} />
      {!courses.length && !courseError && (
        <p className="notice">
          Open your Canvas course as an instructor to bring its assignments into LearningLab.
        </p>
      )}
      <p className="notice">
        Assignments linked from Canvas appear in their assigned chatbot. View an
        assignment’s details, finish its chatbot settings, then publish it for
        students.
      </p>
      <section className="section">
        <h2>{course ? "Course assignments" : "Assignments in this tool"}</h2>
        {items ? (
          <AssignmentList
            professor
            items={items.filter(
              (a) =>
                (a.tool === tool || !a.tool) &&
                (!course || a.course_id === course),
            )}
          />
        ) : (
          <p>Loading assignments…</p>
        )}
      </section>
    </ToolShell>
  );
}

class ErrorBoundary extends React.Component {
  state = { error: null };
  static getDerivedStateFromError(error) {
    return { error };
  }
  render() {
    return this.state.error ? (
      <main className="loading">
        <h1>This view could not load.</h1>
        <p>Your saved work is still available.</p>
        <button onClick={() => location.reload()}>Reload</button>
      </main>
    ) : (
      this.props.children
    );
  }
}

export function Root() {
  return (
    <ErrorBoundary>
      <BrowserRouter basename="/platform">
        <App />
      </BrowserRouter>
    </ErrorBoundary>
  );
}
