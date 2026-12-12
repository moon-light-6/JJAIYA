import type { ActivityState, NodeActivity, WorkspaceEvent, WorkspaceNode } from "./model.ts";

const emptyActivity = (): NodeActivity => ({
  status: "idle",
  work: "",
  lastMessage: "",
  lastReport: "",
  tools: [],
});

export function initialActivityState(nodes: WorkspaceNode[]): ActivityState {
  return {
    nodes: Object.fromEntries(nodes.map((node) => [node.id, emptyActivity()])),
    stageIndex: 0,
    guardPoint: null,
    retryCount: 0,
    currentEvent: null,
  };
}

function ids(value?: string | string[]): string[] {
  if (Array.isArray(value)) return value.filter(Boolean);
  return value ? [value] : [];
}

function updateNode(
  nodes: Record<string, NodeActivity>,
  id: string,
  patch: Partial<NodeActivity>,
) {
  if (!nodes[id]) return;
  nodes[id] = { ...nodes[id], ...patch };
}

function inferStage(event: WorkspaceEvent, fallback: number) {
  if (Number.isInteger(event.stageIndex)) return Math.max(0, Math.min(3, event.stageIndex as number));
  if (event.type === "guard" && event.point === 1) return 0;
  if (event.type === "guard" && event.point === 2) return 1;
  if (event.type === "guard" && event.point === 3) return 3;
  if (event.type === "meeting" && fallback >= 1) return 2;
  if (event.type === "command" && ids(event.to).some((id) => id.startsWith("r_"))) return 3;
  if (["command", "tool", "report", "retry"].includes(event.type)) return Math.max(1, fallback);
  if (event.type === "approve") return 3;
  return fallback;
}

export function reduceActivity(
  state: ActivityState,
  event: WorkspaceEvent,
  nodes: WorkspaceNode[],
): ActivityState {
  const activity = { ...state.nodes };
  const from = event.from;
  const recipients = ids(event.to);
  const text = typeof event.text === "string" ? event.text : "";
  const eventType = event.type;

  if (eventType === "request") {
    if (from) updateNode(activity, from, { status: "done", lastMessage: text });
    recipients.forEach((id) => updateNode(activity, id, { status: "working", work: text, lastMessage: text }));
  } else if (eventType === "meeting") {
    (event.participants ?? []).forEach((id) => updateNode(activity, id, { status: "working", lastMessage: text }));
  } else if (eventType === "decision") {
    if (from) updateNode(activity, from, { status: "done", work: "", lastMessage: text });
  } else if (eventType === "command") {
    if (from) updateNode(activity, from, { status: "waiting", work: "" });
    recipients.forEach((id) => updateNode(activity, id, { status: "working", work: text, lastMessage: text }));
  } else if (eventType === "tool") {
    if (from) {
      const prior = activity[from];
      updateNode(activity, from, {
        status: "working",
        work: text,
        tools: event.tool && !prior?.tools.includes(String(event.tool))
          ? [...(prior?.tools ?? []), String(event.tool)]
          : prior?.tools ?? [],
      });
    }
  } else if (eventType === "report") {
    if (from) updateNode(activity, from, { status: "waiting", work: "", lastReport: text, lastMessage: text });
    recipients.forEach((id) => updateNode(activity, id, { status: "working", work: "보고 검토", lastMessage: text }));
  } else if (eventType === "guard") {
    const guard = nodes.find((node) => node.role === "guard");
    if (guard) updateNode(activity, guard.id, { status: "done", work: "" });
    const blocked = event.result === "retry";
    (event.target ?? []).forEach((id) => updateNode(activity, id, {
      status: blocked ? "blocked" : "waiting",
      work: blocked ? "Guard 재요청 확인" : "",
    }));
  } else if (eventType === "retry") {
    if (from) updateNode(activity, from, { status: "waiting", work: "" });
    recipients.forEach((id) => updateNode(activity, id, { status: "working", work: text, lastMessage: text }));
  } else if (eventType === "approve") {
    if (from) updateNode(activity, from, { status: "done", work: "", lastMessage: text });
    recipients.forEach((id) => updateNode(activity, id, { status: "done", work: "", lastMessage: text }));
  }

  return {
    nodes: activity,
    stageIndex: inferStage(event, state.stageIndex),
    guardPoint: eventType === "guard" ? Number(event.point) || null : null,
    retryCount: eventType === "guard" && event.result === "retry" ? state.retryCount + 1 : state.retryCount,
    currentEvent: event,
  };
}

export function replayStateAt(
  events: WorkspaceEvent[],
  index: number,
  nodes: WorkspaceNode[],
): ActivityState {
  let state = initialActivityState(nodes);
  for (let cursor = 0; cursor <= index && cursor < events.length; cursor += 1) {
    state = reduceActivity(state, events[cursor], nodes);
  }
  return state;
}

function formatElapsed(milliseconds: number) {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000));
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function agentSpeech(payload: Record<string, unknown>) {
  const message = payload.message;
  if (typeof message === "string") return message;
  if (message && typeof message === "object") {
    const value = message as Record<string, unknown>;
    return String(value.speech ?? value.text ?? "");
  }
  return "";
}

export function normalizeLiveEvents(rawEvents: Record<string, unknown>[], humanManager = "A"): WorkspaceEvent[] {
  const ordered = [...rawEvents].sort((left, right) => Number(left.seq ?? 0) - Number(right.seq ?? 0));
  const firstStamp = ordered.map((event) => Date.parse(String(event.created_at ?? ""))).find(Number.isFinite) ?? 0;
  return ordered.map((raw) => {
    const kind = String(raw.kind ?? "event");
    const elapsed = Date.parse(String(raw.created_at ?? "")) - firstStamp;
    const payload = raw as Record<string, unknown>;
    const event: WorkspaceEvent = {
      t: formatElapsed(Number.isFinite(elapsed) ? elapsed : 0),
      type: "system",
      text: "",
      seq: Number(raw.seq ?? 0),
      created_at: String(raw.created_at ?? ""),
      raw: payload,
    };

    if (kind === "request_received") {
      event.type = "request";
      event.from = "user";
      event.to = humanManager;
      event.text = "분석 요청 접수";
    } else if (kind === "meeting" || kind === "meeting_started" || kind === "meeting_completed") {
      event.type = "meeting";
      event.participants = Array.isArray(raw.participants)
        ? raw.participants.map(String)
        : Array.isArray(raw.speakers) ? raw.speakers.map(String) : [];
      event.text = String(raw.detail ?? raw.phase ?? raw.record_type ?? "회의 기록");
      event.id = String(raw.meeting_id ?? "");
    } else if (kind === "task_started") {
      event.type = "command";
      event.from = String(raw.actor ?? "");
      event.to = Array.isArray(raw.assignees) ? raw.assignees.map(String) : [];
      event.text = String(raw.work ?? "업무 지시");
    } else if (kind === "agent_message") {
      event.type = "report";
      event.from = String(raw.agent_id ?? "");
      event.text = agentSpeech(payload);
    } else if (kind === "tool_progress" || kind === "tool_task_started") {
      event.type = "tool";
      event.from = typeof raw.actor === "string" ? raw.actor : undefined;
      event.text = String(raw.message ?? raw.subtopic_id ?? "도구 작업 진행");
      event.tool = raw.tool;
    } else if (kind === "guard_checked") {
      const stagePoints: Record<string, number> = { plan: 1, collection: 2, report: 3 };
      event.type = "guard";
      event.point = stagePoints[String(raw.stage)] ?? 0;
      event.result = raw.passed === false ? "retry" : "pass";
      event.python = raw.python;
      event.llm = raw.llm;
      event.bookmark = raw.passed === false;
      event.text = raw.passed === false ? "Guard 재요청" : "Guard 검증";
    } else if (kind === "guard_rollback" || kind === "guard_exhausted") {
      event.type = "retry";
      event.text = String(raw.feedback ?? raw.stage ?? "Guard 재요청");
      event.bookmark = kind === "guard_rollback";
    } else if (kind === "human_decision") {
      event.type = raw.approve === true ? "approve" : "decision";
      event.from = typeof raw.actor === "string" ? raw.actor : undefined;
      event.text = String(raw.comment ?? (raw.approve === true ? "사람 승인" : "사람 검토"));
    } else if (kind === "human_question" || kind === "question_deferred") {
      event.type = "command";
      event.from = typeof raw.from === "string" ? raw.from : undefined;
      event.to = typeof raw.to === "string" ? raw.to : undefined;
      event.text = String(raw.text ?? "사람 질의");
    } else if (kind === "agent_task_started") {
      event.type = "tool";
      event.from = typeof raw.agent_id === "string" ? raw.agent_id : undefined;
      event.text = "업무 수행 시작";
    } else if (kind === "agent_task_completed" || kind === "task_completed") {
      event.type = "report";
      event.from = typeof raw.agent_id === "string" ? raw.agent_id : undefined;
      event.text = String(raw.work ?? raw.task_id ?? "업무 완료");
    } else if (kind.includes("failed") || kind.includes("stopped")) {
      event.type = "system";
      event.text = String(raw.error_message ?? raw.error_type ?? raw.status ?? kind);
    } else {
      event.type = "system";
      event.text = kind;
    }

    return event;
  });
}
