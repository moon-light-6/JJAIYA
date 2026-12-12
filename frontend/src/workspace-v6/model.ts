export type AgentStatus = "idle" | "working" | "waiting" | "done" | "blocked";

export type WorkspaceNode = {
  id: string;
  label: string;
  role: "user" | "leader" | "head" | "member" | "guard" | string;
  team?: string;
};

export type WorkspaceEvent = {
  t: string;
  type: string;
  from?: string;
  to?: string | string[];
  participants?: string[];
  target?: string[];
  text?: string;
  id?: string;
  point?: number;
  result?: string;
  python?: unknown;
  llm?: unknown;
  leader_judgment?: string;
  bookmark?: boolean;
  stageIndex?: number;
  seq?: number;
  created_at?: string;
  raw?: Record<string, unknown>;
  [key: string]: unknown;
};

export type RunData = {
  run: { id: string; condition?: string; request: string; total?: string; mode?: string };
  nodes: WorkspaceNode[];
  edges?: Array<{ from: string; to: string }>;
  events: WorkspaceEvent[];
};

export type NodeActivity = {
  status: AgentStatus;
  work: string;
  lastMessage: string;
  lastReport: string;
  tools: string[];
};

export type ActivityState = {
  nodes: Record<string, NodeActivity>;
  stageIndex: number;
  guardPoint: number | null;
  retryCount: number;
  currentEvent: WorkspaceEvent | null;
};
