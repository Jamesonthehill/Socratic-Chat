import { Fragment, useEffect, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { api, cachedAssignmentView, pendingAssignmentDetail, date, TOOLS } from "./api";
import { Notice, Badge } from "./ui";
import { loadCourseContext, cachedCourseContext } from "./courseContext";
import CreateActivity from "./CreateActivity";
import { StudentActivityPreview } from "./StudentActivityPreview";
import AiducateWorkspace from "./AiducateWorkspace";
import SocraticAssignmentAnalysis from "./SocraticAssignmentAnalysis";
import InstructorAssignmentDetails from "./InstructorAssignmentDetails";
import ApplicationInterviewReports from './ApplicationInterviewReports';

export function progressMetrics(students = []) {
  const assigned = students.length;
  const completed = students.filter(s => s.progress === "completed").length;
  const inProgress = students.filter(s => s.progress === "in_progress").length;
  // Scores are displayed only when an engine supplies an explicit percentage.
  const grades = students.map(s => s.result?.grade_percent ?? s.result?.score_percent)
    .filter(v => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 100);
  return {assigned,completed,inProgress,pending:assigned-completed,started:completed+inProgress,
    completionRate:assigned ? Math.round(completed/assigned*100) : 0,
    averageGrade:grades.length ? Math.round(grades.reduce((a,b)=>a+b,0)/grades.length) : null};
}

export default function InstructorActivityPage() {
  const {id} = useParams();
  const location = useLocation();
  const [showPreview,setShowPreview] = useState(Boolean(location.state?.showStudentPreview));
  useEffect(()=>setShowPreview(Boolean(location.state?.showStudentPreview)),[id,location.state]);
  const [item,setItem] = useState(()=>cachedAssignmentView(`/platform/assignments/${id}`));
  const [context,setContext]=useState(()=>{
    const cached=cachedCourseContext();
    return cached?.course_id===cachedAssignmentView(`/platform/assignments/${id}`)?.course_id ? cached : null;
  });
  const [files,setFiles] = useState(null);
  const [debateReview,setDebateReview] = useState(null);
  const [error,setError] = useState("");
  useEffect(()=>{
    let active=true;
    setItem(cachedAssignmentView(`/platform/assignments/${id}`));setFiles(null);setDebateReview(null);setError("");
    if(id === "new") return;
    const load=async()=>{
      const activity=await (pendingAssignmentDetail(id) || api(`/platform/assignments/${id}`));
      const context=await loadCourseContext(activity.course_id);
      if(String(activity.course_id)!==String(context.course_id)) throw Error("Open this activity from its Canvas course.");
      if(!active)return;
      setContext(context);setItem(activity);
      if(activity.tool === "debate" && activity.status !== "draft") {
        const review=await api(`/platform/assignments/${id}/debate-review`);
        if(active)setDebateReview(review);
      }
      const documentIds = activity.config?.document_ids;
      if(activity.status !== "draft" && documentIds?.length) {
        const data=await api(`/platform/courses/${activity.course_id}/documents`);
        if(active)setFiles(data.files.filter(file => documentIds.includes(file.document_id)));
      }
    };
    load().catch(e=>active&&setError(e.message));
    return()=>{active=false;};
  },[id]);
  if(id === "new") return <CreateActivity/>;
  if(error) return <><Link className="back" to="/professor">← All assignments</Link><Notice error={error}/></>;
  if(!item) return <p role="status">Opening activity…</p>;
  if(item.status === "draft") return context ? <CreateActivity initialActivity={item} initialContext={context}/> : <p role="status">Opening activity…</p>;
  const metrics=progressMetrics(item.students);
  const materialFiles = item.config?.document_ids?.length ? files : [];
  const progressValue=value=>item.progress_unavailable ? "Not available" : value;
  const DetailShell = item.tool === 'self-directed-learning' ? 'div' : Fragment;
  if (showPreview && item.tool === "socratic") return <>
    <div className="activity-detail-nav"><Link className="back" to="/professor">← All assignments</Link>
      <button type="button" className="secondary" aria-expanded="true" aria-controls="student-activity-preview" onClick={() => setShowPreview(false)}>Hide student preview</button></div>
    <StudentActivityPreview item={item} files={materialFiles || []} />
  </>;
  return <DetailShell {...(item.tool === 'self-directed-learning' ? {className:'sdl-teaching-ui sdl-instructor-ui'} : {})}>
    <div className="activity-detail-nav"><Link className="back" to="/professor">← All assignments</Link><button type="button" className="secondary" aria-expanded={showPreview} aria-controls="student-activity-preview" onClick={()=>setShowPreview(value=>!value)}>{showPreview ? "Hide student preview" : "Preview as student"}</button></div>
    <div className="page-heading"><div><p className="context">{TOOLS[item.tool]?.name || item.tool}</p><h1>{item.title}</h1></div><Badge value={item.status}/></div>
    {showPreview && <StudentActivityPreview item={item} files={materialFiles || []}/>}
    <section className="panel" aria-labelledby="activity-progress-title"><div className="activity-glance-heading"><h2 id="activity-progress-title">At a glance</h2><Link className="button compact" to="/professor/analytics">Detailed Insights →</Link></div><div className="activity-kpis">{[
      ["Assigned students",metrics.assigned],["Students started",progressValue(metrics.started)],["Completed",progressValue(metrics.completed)],["Pending",progressValue(metrics.pending)],["Completion rate",progressValue(`${metrics.completionRate}%`)],["Average grade",metrics.averageGrade===null ? "Not available" : `${metrics.averageGrade}%`]
    ].map(([label,value])=><div className="activity-kpi" key={label}><span>{label}</span><strong>{value}</strong></div>)}</div><p className="help">Pending includes students who have not finished. Grades appear when the chatbot supplies percentage scores.</p></section>
    {item.tool === "socratic" && <SocraticAssignmentAnalysis key={item.id} assignmentId={item.id} />}
    <InstructorAssignmentDetails assignment={item} assignedStudents={metrics.assigned} files={materialFiles} />

    {item.tool === 'self-directed-learning' && <ApplicationInterviewReports key={id} assignmentId={id}/>}
    {item.tool === 'debate' && <section className="panel" aria-labelledby="debate-review-title">
      <h2 id="debate-review-title">Student debate work</h2>
      <p className="help">Review saved conversations and required final reflections. Debate does not assign an automatic grade.</p>
      {!debateReview ? <p role="status">Loading student work…</p> : debateReview.students.length ?
        <div className="debate-review-list">{debateReview.students.map(student=><details key={student.student_id}>
          <summary><strong>{student.name || "Assigned student"}</strong> · {(student.status || student.progress || "not_started").replaceAll("_", " ")} · {student.student_turns || 0} response{student.student_turns===1?"":"s"}</summary>
          {student.messages?.length ? <ol className="debate-review-transcript">{student.messages.map((message,index)=><li key={index}><strong>{message.role === "user" ? (student.name || "Student") : "Debate"}:</strong> {message.content}</li>)}</ol> : <p>No conversation started.</p>}
          <h3>Final reflection</h3><p>{student.student_reflection || "Not submitted."}</p>
          {student.completed_at && <p className="help">Completed {date(student.completed_at)}</p>}
        </details>)}</div> : <p>No students are assigned.</p>}
    </section>}
  </DetailShell>;
}

export function AnalyticsPage() {
  return <AiducateWorkspace/>;
}
