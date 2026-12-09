import React from "react";
import { expect, test, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import {api} from "./api";
import InstructorActivityPage, { AnalyticsPage, progressMetrics } from "./InstructorActivityPage";
vi.mock("./PdfMaterialPreview", () => ({default: () => <div>PDF viewer</div>}));
vi.mock("./courseContext",()=>({cachedCourseContext:()=>null,loadCourseContext:async()=>({course_id:"course1"})}));
vi.mock("./api",async original=>({...await original(),api:vi.fn(async path=>{
 if(path.includes("/documents"))return {files:[
   {file_id:"file-1",document_id:"doc-1",filename:"Scrum Essentials.pdf",file_size:100929},
   {file_id:"file-2",document_id:"doc-2",filename:"Unselected document.pdf",file_size:4096},
 ]};
 if(path==="/courses")return {courses:[{course_id:"course1",course_code:"SE101",title:"Software Engineering",membership_role:"instructor",membership_status:"approved"}]};
 if(path==="/platform/assignments")return [{id:"r1",course_id:"course1",course_code:"SE101",course_title:"Software Engineering",tool:"reflections",status:"published",title:"Project check-in",can_manage:true}];
 if(path.includes("reflection-analysis"))return {assignment:{id:"r1",title:"Project check-in"},summary:{assigned:1,started:1,completed:1,responses:1},students:[{student_id:"s1",name:"Student One",status:"completed",response_count:1,responses:["I want to study campus transit."]}]};
 if(path==="/platform/assignments/sc-analysis")return {
   id:"sc-analysis",course_id:"course1",tool:"socratic",status:"published",title:"Inspect feedback",
   due_at:"2026-12-10T22:45:00Z", instructions:"Discuss how the team should act on feedback.",
   config:{document_ids:["doc-1"],prompt:"Apply Scrum principles to the campus registration app."},
   students:[{progress:"completed"},{progress:"completed"}],
 };
 if(path==="/platform/assignments/sc-analysis/socratic-analysis")return {
   average_elapsed_seconds:600,timed_submissions:2,
   steps:[
     {step_index:0,title:"Interpret evidence",responses:3,counts:{easy:2,hard:1}},
     {step_index:1,title:"Revise the plan",responses:1,counts:{moderate:1}},
   ],
   submissions:[
     {student_id:"s1",student_name:"Student One",question_attempts:4,elapsed_seconds:300},
     {student_id:"s2",student_name:"Student Two",question_attempts:6,elapsed_seconds:900},
   ],
 };
 if(path.endsWith("/socratic-analysis"))return {average_elapsed_seconds:null,timed_submissions:0,steps:[],submissions:[]};
 return {id:"a1",course_id:"course1",tool:"debate",status:"published",title:"Design tradeoffs",instructions:"Defend a position",config:{scenario:"Should teams favor simple design?"},students:[{progress:"completed",result:{score_percent:80}},{progress:"in_progress"},{progress:"not_started"}]};
})}));

test("published assignment opens summary and KPIs with navigation to Analytics",async()=>{
 render(<MemoryRouter initialEntries={["/professor/activities/a1"]}><Routes><Route path="/professor/activities/:id" element={<InstructorActivityPage/>}/><Route path="/professor/analytics" element={<AnalyticsPage/>}/></Routes></MemoryRouter>);
 expect(await screen.findByRole("heading",{name:"Design tradeoffs"})).toBeInTheDocument();
 expect(screen.getByRole("heading",{name:"At a glance"})).toBeInTheDocument();
 expect(screen.getByText("Students started").parentElement).toHaveTextContent("2");
 expect(screen.getByText("Average grade").parentElement).toHaveTextContent("80%");
 expect(screen.queryByRole("heading",{name:"Select activity"})).not.toBeInTheDocument();
 await userEvent.setup().click(screen.getByRole("link",{name:"Detailed Insights →"}));
 expect(await screen.findByRole("heading",{name:"Dashboard"})).toBeInTheDocument();
});

test("Socratic View shows rating counts, submission question attempts, and average time", async () => {
  render(<MemoryRouter initialEntries={["/professor/tools/socratic/assignments/sc-analysis"]}>
    <Routes><Route path="/professor/tools/:tool/assignments/:id" element={<InstructorActivityPage />} /></Routes>
  </MemoryRouter>);
  const analysis = within(await screen.findByRole("region", { name: "Socratic assignment analysis" }));
  expect(await analysis.findByText("10 min")).toBeInTheDocument();
  expect(analysis.getByText("Average question attempts").parentElement).toHaveTextContent("5");
  expect(analysis.getByText("Step ratings").parentElement).toHaveTextContent("4");
  const firstBar = within(analysis.getByRole("img", { name: /Interpret evidence.*Easy: 2.*Hard: 1/ }));
  const secondBar = within(analysis.getByRole("img", { name: /Revise the plan.*Moderate: 1/ }));
  expect(firstBar.getByTitle("Hard: 1").style.width).toBe(secondBar.getByTitle("Moderate: 1").style.width);
  await userEvent.setup().click(analysis.getByText("View rating counts"));
  const ratings = within(analysis.getByRole("table", { name: "Difficulty ratings by step" }));
  expect(ratings.getAllByRole("columnheader").map(cell => cell.textContent))
    .toEqual(["Learning step", "Easy", "Somewhat easy", "Moderate", "Somewhat hard", "Hard", "Students rated"]);
  expect(within(ratings.getByRole("row", { name: /Interpret evidence/ })).getAllByRole("cell").map(cell => cell.textContent))
    .toEqual(["2", "0", "0", "0", "1", "3"]);
  const submissions = within(analysis.getByRole("table", { name: "Completed submissions" }));
  const firstSubmission = submissions.getByRole("row", { name: /Student One/ });
  const secondSubmission = submissions.getByRole("row", { name: /Student Two/ });
  expect(firstSubmission).toHaveTextContent(/Student One\s*4\s*5 min/);
  expect(secondSubmission).toHaveTextContent(/Student Two\s*6\s*15 min/);
  expect([...firstSubmission.querySelectorAll(".socratic-submission-bar-track > span")]
    .map(bar => Math.round(parseFloat(bar.style.width)))).toEqual([67, 33]);
  expect([...secondSubmission.querySelectorAll(".socratic-submission-bar-track > span")]
    .map(bar => bar.style.width)).toEqual(["100%", "100%"]);

  const details = within(screen.getByRole("region", { name: "Assignment details" }));
  expect(details.getByText("2 assigned students")).toBeVisible();
  expect(details.getByText("Due date").nextElementSibling.querySelector("time"))
    .toHaveAttribute("datetime", "2026-12-10T22:45:00Z");
  expect(details.getByText("Discuss how the team should act on feedback.")).toBeVisible();
  expect(details.getByText("Apply Scrum principles to the campus registration app.")).toBeVisible();
  expect(await details.findByText("Scrum Essentials.pdf")).toBeVisible();
  expect(details.getByText("99 KB")).toBeVisible();
  expect(details.queryByText("Unselected document.pdf")).not.toBeInTheDocument();
});
test("instructor selects a Reflection assignment and opens saved responses",async()=>{
 render(<MemoryRouter><AnalyticsPage/></MemoryRouter>);
 const user=userEvent.setup();
 await user.click(await screen.findByRole("button",{name:/Software Engineering/}));
 await user.click(screen.getByRole("button",{name:/Project check-in/}));
 await user.click(screen.getByRole("button",{name:"Run analysis"}));
 await user.click(await screen.findByRole("tab",{name:"Students"}));
 expect(screen.getByRole("heading",{name:"Student Profiles"})).toBeInTheDocument();
 await user.click(screen.getByRole("button", {name:"View reflections for Student One"}));
 expect(screen.getByText("I want to study campus transit.")).toBeInTheDocument();
});
test("published assignment can preview the student start without creating an attempt",async()=>{
 api.mockClear();
 render(<MemoryRouter initialEntries={[{pathname:"/professor/activities/a1",state:{showStudentPreview:true}}]}><Routes><Route path="/professor/activities/:id" element={<InstructorActivityPage/>}/></Routes></MemoryRouter>);
 const preview=await screen.findByRole("region",{name:"Student-view preview"});
 expect(preview).toHaveTextContent("Design tradeoffs");
 expect(preview).toHaveTextContent("read only");
 expect(screen.queryByRole("complementary",{name:"Instructor quick guide"})).not.toBeInTheDocument();
 await userEvent.setup().click(screen.getByRole("button",{name:"Preview start"}));
 expect(preview).toHaveTextContent("Should teams favor simple design?");
 expect(screen.getByLabelText("Your response")).toBeDisabled();
 expect(api.mock.calls.some(([path])=>path.includes("/start") || path.includes("/attempt"))).toBe(false);
 await userEvent.setup().click(screen.getByRole("button",{name:"Hide student preview"}));
 expect(screen.queryByRole("region",{name:"Student-view preview"})).not.toBeInTheDocument();
});
test("missing grade data is unavailable rather than a fabricated score",()=>{
 expect(progressMetrics([{progress:"completed",result:{message_count:4}},{progress:"not_started"}])).toMatchObject({assigned:2,started:1,completed:1,pending:1,completionRate:50,averageGrade:null});
});

test("draft editor reuses the loaded assignment instead of fetching it twice",async()=>{
 api.mockClear();
 api.mockImplementationOnce(async()=>({id:"draft1",course_id:"course1",tool:"self-directed-learning",status:"draft",title:"Saved draft",instructions:"Saved description",config:{document_ids:[],prompt:"Saved focus",custom_questions:[]}}));
 render(<MemoryRouter initialEntries={["/professor/activities/draft1"]}><Routes><Route path="/professor/activities/:id" element={<InstructorActivityPage/>}/></Routes></MemoryRouter>);
 expect(await screen.findByLabelText("Assignment title")).toHaveValue("Saved draft");
 expect(screen.getByLabelText("Learning focus")).toHaveValue("Saved focus");
 expect(api.mock.calls.filter(([path])=>path==="/platform/assignments/draft1")).toHaveLength(1);
});

test('Socratic Preview as student opens the shared chat workspace and closes back to the instructor summary', async () => {
 const original = api.getMockImplementation();
 const activity = {id:'sc-preview',course_id:'course1',tool:'socratic',status:'published',title:'Inspect feedback',
   config:{learning_steps:[{title:'Inspect evidence',goal:'Use evidence',scenario:'Students report a slow form.',question:'What should the team inspect?'}]},students:[]};
 const preview = {assignment:{...activity,student_config:{learning_steps:activity.config.learning_steps}},opening:{id:'preview-only',status:'in_progress',
   engine_state:{socratic:{phase:'teaching',learning_step_index:0,next_thinking_step:'What should the team inspect?'}},
   messages:[{role:'assistant',content:'Students report a slow form.',next_thinking_step:'What should the team inspect?'}]}};
 api.mockImplementation(async (path, options) => {
   if(path.endsWith('/student-preview')) return preview;
   if(path.endsWith('/materials')) return {materials:[]};
   if(path==='/platform/assignments/sc-preview') return activity;
   return original(path, options);
 });
 try {
   render(<MemoryRouter initialEntries={['/professor/activities/sc-preview']}><Routes><Route path='/professor/activities/:id' element={<InstructorActivityPage/>}/></Routes></MemoryRouter>);
   const user=userEvent.setup();
   expect(await screen.findByRole('heading',{name:'At a glance'})).toBeInTheDocument();
   await user.click(screen.getByRole('button',{name:'Preview as student'}));
   expect(await screen.findByRole('button',{name:'Start assignment'})).toBeInTheDocument();
   expect(screen.getByRole('heading',{name:'Your learning path'})).toBeInTheDocument();
   expect(screen.queryByRole('heading',{name:'At a glance'})).not.toBeInTheDocument();
   await user.click(screen.getByRole('button',{name:'Hide student preview'}));
   expect(await screen.findByRole('heading',{name:'At a glance'})).toBeInTheDocument();
   expect(screen.queryByRole('region',{name:'Student-view preview'})).not.toBeInTheDocument();
 } finally { api.mockImplementation(original); }
});
