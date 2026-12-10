export const SESSION_KEY = "my_rag_chatbot_user";
const assignmentViews = new Map();
let assignmentVersion = 0;
const viewKey = path => `${session()?.access_token || ""}:${path}`;
const isAssignmentView = path => /^\/platform\/assignments(?:\?.*|\/[^/?]+)?$/.test(path);
export function cachedAssignmentView(path) {
  const entry=assignmentViews.get(viewKey(path));
  return entry && entry.expires > Date.now() ? entry.data : null;
}
const preloads = new Map();
export function pendingAssignmentDetail(id) {
  const path=`/platform/assignments/${id}`;
  const pending=preloads.get(viewKey(path));
  return pending?.then(data=>data || api(path));
}
export function preloadAssignment(id) {
  const path=`/platform/assignments/${id}`, key=viewKey(path);
  if(cachedAssignmentView(path))return Promise.resolve();
  if(preloads.has(key))return preloads.get(key);
  const request=api(path).catch(()=>null).finally(()=>preloads.delete(key));
  preloads.set(key,request);
  return request;
}
export function session() {
  try {
    return JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
  } catch {
    return null;
  }
}
export function logout() {
  localStorage.removeItem(SESSION_KEY);
  location.assign("/");
}
export async function api(path, options = {}) {
  const key=viewKey(path), version=assignmentVersion;
  const read=(options.method || "GET").toUpperCase()==="GET";
  if(!read && path.startsWith("/platform/")) {
    assignmentVersion++;
    assignmentViews.clear();
  }
  const saved = session();
  const headers = {
    ...options.headers,
    Authorization: `Bearer ${saved?.access_token || ""}`,
  };
  let body = options.body;
  if (body && !(body instanceof FormData)) {
    body = JSON.stringify(body);
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(`/api${path}`, { ...options, headers, body });
  if (res.status === 401) {
    logout();
    throw new Error("Your session expired. Please sign in again.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = data?.detail;
    const error = new Error(
      Array.isArray(detail)
        ? detail.map((e) => `${e.loc?.slice(1).join(".")}: ${e.msg}`).join("; ")
        : typeof detail === "string"
          ? detail
          : "The request could not be completed. Please retry.",
    );
    error.status = res.status;
    throw error;
  }
  if(read && isAssignmentView(path) && version===assignmentVersion) {
    const expires=Date.now()+60000;
    assignmentViews.set(key,{data,expires});
    // Instructor list responses already contain the complete editable draft.
    // Render it immediately while the detail endpoint revalidates access and status.
    if(Array.isArray(data)) for(const item of data) {
      if(item.id && item.can_manage !== false && (item.status==="draft" || !item.config)) assignmentViews.set(`${saved?.access_token || ""}:/platform/assignments/${item.id}`,{data:item,expires});
    }
  }
  return data;
}

export async function streamApi(path, body, onStatus) {
  if (path.startsWith("/platform/")) {
    assignmentVersion++;
    assignmentViews.clear();
  }
  const saved = session();
  const res = await fetch(`/api${path}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${saved?.access_token || ""}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  if (res.status === 401) {
    logout();
    throw new Error("Your session expired. Please sign in again.");
  }
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw new Error(typeof data?.detail === "string" ? data.detail : "The request could not be completed. Please retry.");
  }
  // Test doubles may return an ordinary JSON response. The live route streams NDJSON.
  if (!res.body) return res.json();
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result;
  const accept = (line) => {
    if (!line.trim()) return;
    const event = JSON.parse(line);
    if (event.type === "status") onStatus?.(event);
    if (event.type === "error") {
      const error = new Error(event.message || "The guide could not complete this reply. Please retry.");
      error.code = event.code;
      throw error;
    }
    if (event.type === "result") result = event.data;
  };
  try {
    while (result === undefined) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      lines.forEach(accept);
      if (done) {
        accept(buffer);
        break;
      }
    }
  } finally {
    reader.releaseLock();
  }
  if (result === undefined) throw new Error("The connection ended before the guide’s reply was ready. Please retry.");
  return result;
}
export const ACTIVITY_TYPES = [
  "socratic",
  "reflections",
  "self-directed-learning",
  "debate",
  "aiducate",
];
export const TOOLS = {
  socratic: {
    name: "Socratic Chat",
    short: "SC",
    mode: "Guide",
    description:
      "Guide students through questions grounded in your course materials.",
    color: "#4f5ee8",
  },
  reflections: {
    name: "Reflections",
    short: "RF",
    mode: "Reflect",
    description:
      "Create structured moments for students to connect ideas and reflect.",
    color: "#8b5cc7",
  },
  "student-agent": {
    name: "Student Agent Bot",
    short: "SA",
    mode: "Practice",
    description:
      "Turn course concepts into guided practice and active learning.",
    color: "#138b80",
  },
  debate: {
    name: "Debate",
    short: "DB",
    mode: "Challenge",
    description:
      "Help students build and defend arguments through focused AI challenges.",
    color: "#d15b39",
  },
  "self-directed-learning": {
    name: "Self Directed Learning",
    short: "SDL",
    mode: "Explore",
    description: "Guide students through an adaptive learning activity.",
    color: "#138b80",
  },
  aiducate: {
    name: "AIducate",
    short: "AI",
    mode: "Create",
    description: "Analyze saved Reflection responses in the instructor workspace.",
    color: "#b34e80",
  },
};
export const date = (value) =>
  value
    ? new Date(value).toLocaleString([], {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "No due date";
export const label = (value) =>
  ({
    not_started: "Not started",
    in_progress: "In progress",
    completed: "Completed",
    draft: "Draft",
    published: "Published",
    archived: "Archived",
    bin: "Bin",
  })[value] || value;
