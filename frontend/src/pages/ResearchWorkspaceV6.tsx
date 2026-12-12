import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ActivityState, RunData, WorkspaceEvent, WorkspaceNode } from "../workspace-v6/model";
import { normalizeLiveEvents, replayStateAt } from "../workspace-v6/state";
import "../workspace-v6/workspace-v6.css";

type LiveRun = {
  run: RunData["run"];
  nodes: WorkspaceNode[];
  edges: NonNullable<RunData["edges"]>;
  events: WorkspaceEvent[];
  status: string;
  liveMode: string;
};

const STAGES = ["전체 회의", "부서별 실행", "중간 회의", "결과 생성 및 승인"];

function Icon({ name, size = 20 }: { name: string; size?: number }) {
  const base = { width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true as const };
  if (name === "crown") return <svg {...base}><path d="m2 8 5 4 5-7 5 7 5-4-2 12H4L2 8Z"/><path d="M4 16h16"/></svg>;
  if (name === "shield") return <svg {...base}><path d="M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11Z"/><path d="m9 12 2 2 4-4"/></svg>;
  if (name === "user") return <svg {...base}><circle cx="12" cy="8" r="3.5"/><path d="M5 21c.6-4 2.9-6 7-6s6.4 2 7 6"/></svg>;
  if (name === "play") return <svg {...base}><path d="m8 5 11 7-11 7V5Z"/></svg>;
  if (name === "pause") return <svg {...base}><path d="M8 5v14M16 5v14"/></svg>;
  if (name === "check") return <svg {...base}><path d="m5 12 4 4L19 6"/></svg>;
  if (name === "clock") return <svg {...base}><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>;
  if (name === "chevron") return <svg {...base}><path d="m9 18 6-6-6-6"/></svg>;
  if (name === "reset") return <svg {...base}><path d="M3 11a9 9 0 1 1 2 6"/><path d="M3 4v7h7"/></svg>;
  if (name === "close") return <svg {...base}><path d="m6 6 12 12M18 6 6 18"/></svg>;
  return <svg {...base}><circle cx="12" cy="12" r="8"/></svg>;
}

function layoutNodes(nodes: WorkspaceNode[]) {
  const teams = [...new Set(nodes.filter((node) => node.role === "head").map((node) => node.team ?? "기타"))];
  const teamCenter = (team?: string) => {
    const index = Math.max(0, teams.indexOf(team ?? "기타"));
    const count = Math.max(teams.length, 1);
    return 260 + ((index + 0.5) * 680) / count;
  };
  const positions: Record<string, { x: number; y: number }> = {};
  const groupedMembers = new Map<string, WorkspaceNode[]>();
  nodes.filter((node) => node.role === "member").forEach((node) => {
    const key = node.team ?? "기타";
    groupedMembers.set(key, [...(groupedMembers.get(key) ?? []), node]);
  });
  nodes.forEach((node) => {
    if (node.role === "user") positions[node.id] = { x: 550, y: 78 };
    else if (node.role === "leader") positions[node.id] = { x: 550, y: 218 };
    else if (node.role === "guard") positions[node.id] = { x: 1030, y: 218 };
    else if (node.role === "head") positions[node.id] = { x: teamCenter(node.team), y: 395 };
    else if (node.role === "member") {
      const siblings = groupedMembers.get(node.team ?? "기타") ?? [node];
      const siblingIndex = siblings.findIndex((item) => item.id === node.id);
      const spacing = Math.min(130, 360 / Math.max(siblings.length, 1));
      positions[node.id] = { x: teamCenter(node.team) + (siblingIndex - (siblings.length - 1) / 2) * spacing, y: 555 };
    } else {
      const index = nodes.indexOf(node);
      positions[node.id] = { x: 130 + (index % 5) * 210, y: 620 + Math.floor(index / 5) * 90 };
    }
  });
  return positions;
}

function buildLiveRun(run: Record<string, any>, rawEvents: Record<string, unknown>[]): LiveRun {
  const organization = run.organization && typeof run.organization === "object" ? run.organization : {};
  const humanManager = String(organization.human_manager ?? "A");
  const nodes: WorkspaceNode[] = [
    { id: "user", label: "사용자", role: "user" },
    { id: humanManager, label: `사람 총괄 ${humanManager}`, role: "leader" },
  ];
  const edges: Array<{ from: string; to: string }> = [{ from: "user", to: humanManager }];
  const agentLabels: Record<string, string> = {
    B: "계획 반장", C: "재무 조사 반장", D: "문서 조사 일꾼", E: "독립 검증 반장", F: "보고서 작성 반장",
  };
  const departments = organization.departments && typeof organization.departments === "object"
    ? Object.entries(organization.departments as Record<string, any>)
    : [];
  departments.forEach(([team, value]) => {
    const department = value ?? {};
    const head = String(department.leader ?? "");
    if (head && !nodes.some((node) => node.id === head)) {
      nodes.push({ id: head, label: agentLabels[head] ?? `${department.name ?? "부서"} 반장`, role: "head", team });
      edges.push({ from: humanManager, to: head });
    }
    (Array.isArray(department.members) ? department.members : []).forEach((member: unknown) => {
      const id = String(member);
      if (!nodes.some((node) => node.id === id)) nodes.push({ id, label: agentLabels[id] ?? `${department.name ?? "부서"} 일꾼`, role: "member", team });
      if (head) edges.push({ from: head, to: id });
    });
  });
  const events = normalizeLiveEvents(rawEvents, humanManager);
  const target = Array.isArray(run.request?.targets) ? run.request.targets[0] : undefined;
  const companyLabel = target ? `${target.company} · ${target.fiscal_year}년 · ${target.scope === "consolidated" ? "연결" : "별도"}` : "실행 조건 조회";
  return {
    run: {
      id: String(run.run_id ?? "실행"),
      condition: "LIVE",
      request: String(run.request?.request ?? "분석 요청 원문 없음"),
      total: events.at(-1)?.t ?? "00:00",
      mode: `${run.request?.mode === "live" ? "실제 실행" : "모의 실행"} · ${companyLabel}`,
    },
    nodes,
    edges,
    events,
    status: String(run.status ?? "상태 없음"),
    liveMode: String(run.request?.mode ?? "unknown"),
  };
}

function formatTime(value?: string) {
  if (!value) return "--:--";
  return value;
}

function eventCategory(event: WorkspaceEvent) {
  if (["guard", "approve", "decision"].includes(event.type)) return "검증·승인";
  if (["command", "tool", "retry"].includes(event.type)) return "업무·도구";
  if (["meeting", "report"].includes(event.type)) return "회의·보고";
  return "전체";
}

function eventLabel(event: WorkspaceEvent) {
  const labels: Record<string, string> = {
    request: "요청", meeting: "회의", decision: "결정", command: "지시", tool: "도구",
    report: "보고", guard: "Guard", retry: "재요청", approve: "승인", system: "기록",
  };
  return labels[event.type] ?? "기록";
}

function messageText(event: WorkspaceEvent) {
  return event.text?.trim() || "세부 내용이 저장되지 않은 이벤트입니다.";
}

function nodePoint(id: string, positions: Record<string, { x: number; y: number }>) {
  return positions[id];
}

function pathBetween(from: string, to: string, positions: Record<string, { x: number; y: number }>) {
  const a = nodePoint(from, positions);
  const b = nodePoint(to, positions);
  if (!a || !b) return "";
  const bendY = (a.y + b.y) / 2;
  return `M ${a.x} ${a.y} Q ${(a.x + b.x) / 2} ${bendY} ${b.x} ${b.y}`;
}

function eventRoutes(event: WorkspaceEvent | null, positions: Record<string, { x: number; y: number }>) {
  if (!event) return [] as Array<{ from: string; to: string; direction: string }>;
  if (event.type === "guard") {
    return (event.target ?? []).map((target) => ({ from: "guard", to: target, direction: "guard" }));
  }
  if (event.type === "meeting") {
    const people = event.participants ?? [];
    if (people.length < 2) return [];
    const anchor = people[0];
    return people.slice(1).map((person) => ({ from: anchor, to: person, direction: "meeting" }));
  }
  if (!event.from || !event.to) return [];
  return (Array.isArray(event.to) ? event.to : [event.to]).map((target) => event.type === "retry"
    ? { from: target, to: event.from as string, direction: "retry" }
    : { from: event.from as string, to: target, direction: event.type });
}

function nodeName(id: string | undefined, nodes: WorkspaceNode[]) {
  if (!id) return "";
  return nodes.find((node) => node.id === id)?.label ?? id;
}

function teamLabel(team?: string) {
  const labels: Record<string, string> = {
    collect: "수집팀", report: "작성팀", planning: "계획", research: "재무 조사",
    verification: "독립 검증", writing: "보고서 작성",
  };
  return labels[team ?? ""] ?? team ?? "";
}

function statusLabel(status?: string) {
  const labels: Record<string, string> = {
    planning: "계획 수립", awaiting_plan_approval: "계획 승인 대기", ready: "실행 준비",
    researching: "자료 조사", verifying: "검증 중", writing: "보고서 작성",
    awaiting_final_approval: "최종 승인 대기", needs_revision: "보완 필요", completed: "완료",
    budget_exhausted: "실행 한도 도달", guard_failed: "Guard 중단", failed: "실패", interrupted: "중단됨",
    standby: "대기", working: "작업 중", waiting: "보고 대기", done: "완료", idle: "대기",
  };
  return labels[status ?? ""] ?? status ?? "상태 없음";
}

function liveDetail(run: Record<string, any>, id: string) {
  const state = run.agent_states?.[id];
  if (!state || typeof state !== "object") return "저장된 상세 작업 정보가 없습니다.";
  const task = typeof state.current_task === "string" ? state.current_task : "";
  const status = typeof state.status === "string" ? state.status : "";
  return [status && `상태: ${statusLabel(status)}`, task && `업무: ${task}`].filter(Boolean).join(" · ") || "저장된 상세 작업 정보가 없습니다.";
}

export default function ResearchWorkspaceV6() {
  const [mode, setMode] = useState<"replay" | "live">("replay");
  const [demo, setDemo] = useState<RunData | null>(null);
  const [liveRuns, setLiveRuns] = useState<Array<{ run_id: string; status: string; request: string; mode: string }>>([]);
  const [liveRunId, setLiveRunId] = useState("");
  const [liveRun, setLiveRun] = useState<LiveRun | null>(null);
  const [liveRawRun, setLiveRawRun] = useState<Record<string, any> | null>(null);
  const [liveError, setLiveError] = useState("");
  const [replayIndex, setReplayIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [filter, setFilter] = useState("전체");
  const [selectedNode, setSelectedNode] = useState("");
  const [hoveredEvent, setHoveredEvent] = useState<WorkspaceEvent | null>(null);
  const [followLatest, setFollowLatest] = useState(true);
  const [reducedMotion, setReducedMotion] = useState(false);
  const eventsCursor = useRef(0);
  const liveEventsRef = useRef<Record<string, unknown>[]>([]);

  useEffect(() => {
    let active = true;
    fetch("/data/demo-run.json", { headers: { Accept: "application/json" } })
      .then((response) => {
        if (!response.ok) throw new Error(`시연 기록을 불러오지 못했습니다 (${response.status}).`);
        return response.json();
      })
      .then((data: RunData) => { if (active) setDemo(data); })
      .catch((error: Error) => { if (active) setLiveError(error.message); });
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const updateMotion = () => setReducedMotion(media.matches);
    updateMotion();
    media.addEventListener("change", updateMotion);
    return () => { active = false; media.removeEventListener("change", updateMotion); };
  }, []);

  useEffect(() => {
    if (mode !== "live") return;
    let cancelled = false;
    fetch("/api/office/runs", { headers: { Accept: "application/json" } })
      .then((response) => {
        if (!response.ok) throw new Error(`실행 목록 조회 실패: HTTP ${response.status}`);
        return response.json();
      })
      .then((runs) => {
        if (cancelled) return;
        const items = Array.isArray(runs) ? runs : [];
        setLiveRuns(items);
        setLiveError("");
        setLiveRunId((current) => current && items.some((item) => item.run_id === current) ? current : (items[0]?.run_id ?? ""));
        if (items.length === 0) setLiveError("저장된 실행 기록이 없습니다.");
      })
      .catch((error: Error) => { if (!cancelled) setLiveError(error.message); });
    return () => { cancelled = true; };
  }, [mode]);

  useEffect(() => {
    if (mode !== "live" || !liveRunId) return;
    let cancelled = false;
    liveEventsRef.current = [];
    eventsCursor.current = 0;
    const poll = async (initial = false) => {
      try {
        const root = `/api/office/runs/${encodeURIComponent(liveRunId)}`;
        const [runResponse, eventResponse] = await Promise.all([
          fetch(root, { headers: { Accept: "application/json" } }),
          fetch(`${root}/events${initial ? "" : `?after=${eventsCursor.current}`}`, { headers: { Accept: "application/json" } }),
        ]);
        if (!runResponse.ok) throw new Error(`실행 상세 조회 실패: HTTP ${runResponse.status}`);
        if (!eventResponse.ok) throw new Error(`실행 이벤트 조회 실패: HTTP ${eventResponse.status}`);
        const [runData, eventData] = await Promise.all([runResponse.json(), eventResponse.json()]);
        if (cancelled) return;
        const appended = Array.isArray(eventData) ? eventData : [];
        if (initial) liveEventsRef.current = appended;
        else liveEventsRef.current = [...liveEventsRef.current, ...appended];
        eventsCursor.current = liveEventsRef.current.reduce((cursor, event) => Math.max(cursor, Number(event.seq ?? 0)), 0);
        const workspace = buildLiveRun(runData, liveEventsRef.current);
        setLiveRawRun(runData);
        setLiveRun(workspace);
        setLiveError("");
        if (followLatest || initial) setReplayIndex(workspace.events.length - 1);
      } catch (error) {
        if (!cancelled) setLiveError(error instanceof Error ? error.message : "실행 기록을 불러오지 못했습니다.");
      }
    };
    poll(true);
    const timer = window.setInterval(() => poll(false), 2500);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [mode, liveRunId, followLatest]);

  const selectedRun = mode === "replay" ? demo : liveRun;
  const nodes = selectedRun?.nodes ?? [];
  const events = selectedRun?.events ?? [];
  const activeIndex = mode === "live" && followLatest ? events.length - 1 : replayIndex;
  const activity: ActivityState = useMemo(() => replayStateAt(events, activeIndex, nodes), [events, activeIndex, nodes]);
  const currentEvent = activeIndex >= 0 ? events[activeIndex] ?? null : null;
  const positions = useMemo(() => layoutNodes(nodes), [nodes]);
  const displayEvent = hoveredEvent ?? currentEvent;
  const routes = useMemo(() => eventRoutes(displayEvent, positions), [displayEvent, positions]);
  const edges = selectedRun?.edges ?? [];
  const selected = nodes.find((node) => node.id === selectedNode);
  const selectedEvents = selectedNode ? events.filter((event) => {
    const related = [event.from, ...(Array.isArray(event.to) ? event.to : event.to ? [event.to] : []), ...(event.participants ?? []), ...(event.target ?? [])];
    return related.includes(selectedNode);
  }) : [];
  const visibleEvents = events.filter((event) => {
    if (filter !== "전체" && eventCategory(event) !== filter) return false;
    if (selectedNode) {
      const related = [event.from, ...(Array.isArray(event.to) ? event.to : event.to ? [event.to] : []), ...(event.participants ?? []), ...(event.target ?? [])];
      return related.includes(selectedNode);
    }
    return true;
  }).slice().reverse();
  const bookmarkEvent = currentEvent?.bookmark ? currentEvent : null;
  const nodeStatuses = activity.nodes;
  const stageIndex = activity.stageIndex;
  const selectedLiveDetail = selected && mode === "live" && liveRawRun ? liveDetail(liveRawRun, selected.id) : "";
  const selectedWork = nodeStatuses[selectedNode]?.work ?? "";
  const selectedDetailText = selectedLiveDetail && selectedLiveDetail !== "저장된 상세 작업 정보가 없습니다."
    ? selectedLiveDetail
    : selectedWork || "현재 배정된 작업이 없습니다.";
  const retriesByPoint = useMemo(() => events.slice(0, activeIndex + 1).reduce((counts, event) => {
    if (event.type === "guard" && event.result === "retry" && Number.isInteger(event.point)) counts[event.point as number] = (counts[event.point as number] ?? 0) + 1;
    return counts;
  }, {} as Record<number, number>), [events, activeIndex]);
  const routesToDraw = routes.filter((route) => positions[route.from] && positions[route.to]);

  const togglePlayback = useCallback(() => {
    if (mode !== "replay" || !events.length) return;
    if (replayIndex >= events.length - 1) setReplayIndex(0);
    setPlaying((value) => !value);
  }, [mode, events.length, replayIndex]);

  useEffect(() => {
    if (!playing || mode !== "replay") return;
    const next = replayIndex + 1;
    if (next >= events.length) { setPlaying(false); return; }
    const priorTime = events[replayIndex]?.t ?? "00:00";
    const nextTime = events[next]?.t ?? priorTime;
    const seconds = (time: string) => {
      const [minute, second] = time.split(":").map(Number);
      return minute * 60 + second;
    };
    const compactedGap = Math.min(1.5, Math.max(0.08, seconds(nextTime) - seconds(priorTime)));
    const timer = window.setTimeout(() => {
      setReplayIndex(next);
      if (events[next]?.bookmark) setPlaying(false);
    }, compactedGap * 1000 / speed);
    return () => window.clearTimeout(timer);
  }, [playing, mode, replayIndex, events, speed]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.matches("input, select, textarea, button")) return;
      if (event.code === "Space") { event.preventDefault(); togglePlayback(); }
      if (event.key === "ArrowRight") { event.preventDefault(); setPlaying(false); setReplayIndex((index) => Math.min(events.length - 1, index + 1)); }
      if (event.key === "ArrowLeft") { event.preventDefault(); setPlaying(false); setReplayIndex((index) => Math.max(0, index - 1)); }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [events.length, togglePlayback]);

  const seek = (index: number) => {
    setPlaying(false);
    if (mode === "live") setFollowLatest(index >= events.length - 1);
    setReplayIndex(index);
  };

  const eventRouteLabel = (event: WorkspaceEvent) => {
    const receiver = Array.isArray(event.to) ? event.to.map((id) => nodeName(id, nodes)).join(", ") : nodeName(event.to, nodes);
    if (event.from && receiver) return `${nodeName(event.from, nodes)} → ${receiver}`;
    if (event.participants?.length) return event.participants.map((id) => nodeName(id, nodes)).join(" · ");
    if (event.from) return nodeName(event.from, nodes);
    return "관련 구성원 미기록";
  };

  return (
    <main className="v6-shell">
      <header className="v6-topbar">
        <div className="v6-brand"><span className="v6-brand-mark">S</span><div><strong>SAI Research Office</strong><small>에이전트 연구 워크스페이스</small></div></div>
        <div className="v6-run-meta">
          <span className="v6-meta-id">{selectedRun?.run.id ?? "실행 기록 불러오는 중"}</span>
          {mode === "replay" && <span className="v6-condition">조건 C</span>}
          <span className={`v6-run-state ${mode === "live" ? "is-live" : ""}`}>{mode === "live" ? statusLabel(liveRun?.status) : "기록 재생 · 실제 실행 아님"}</span>
        </div>
        <div className="v6-top-controls">
          {mode === "live" && <select className="v6-run-select" aria-label="실행 기록 선택" value={liveRunId} onChange={(event) => { setFollowLatest(true); setLiveRunId(event.target.value); }}>
            {liveRuns.map((run) => <option key={run.run_id} value={run.run_id}>{run.run_id} · {run.status}</option>)}
          </select>}
          <div className="v6-mode-switch" role="group" aria-label="표시 모드">
            <button className={mode === "replay" ? "active" : ""} type="button" onClick={() => { setPlaying(false); setMode("replay"); }}>기록 재생</button>
            <button className={mode === "live" ? "active" : ""} type="button" onClick={() => { setPlaying(false); setMode("live"); }}>라이브</button>
          </div>
          {mode === "replay" && <>
            <button className="v6-icon-button" type="button" aria-label={playing ? "일시정지" : "재생"} onClick={togglePlayback}><Icon name={playing ? "pause" : "play"} /></button>
            <div className="v6-speed" role="group" aria-label="재생 속도">{[1, 2, 4].map((value) => <button key={value} className={speed === value ? "active" : ""} type="button" onClick={() => setSpeed(value)}>{value}x</button>)}</div>
          </>}
          <div className="v6-clock"><Icon name="clock" size={16} /><span>{formatTime(currentEvent?.t)} <i>/</i> {selectedRun?.run.total ?? "--:--"}</span></div>
        </div>
      </header>

      <nav className="v6-stage-bar" aria-label="실행 단계">
        {STAGES.map((stage, index) => <div className={`v6-stage ${index === stageIndex ? "current" : index < stageIndex ? "passed" : "future"}`} key={stage}>
          <span className="v6-stage-index">{index < stageIndex ? <Icon name="check" size={15} /> : `0${index + 1}`}</span><span>{stage}</span>
          {index < 3 && <><span className={`v6-guard-marker ${activity.guardPoint === index + 1 ? "active" : ""}`} title={`Guard ${index + 1}`}><Icon name="shield" size={13} /><small>G{index + 1}</small>{retriesByPoint[index + 1] > 0 && <em>재요청 {retriesByPoint[index + 1]}</em>}</span><span className="v6-stage-connector" /></>}
        </div>)}
      </nav>

      {liveError && <div className="v6-error" role="alert">{liveError}</div>}

      <section className="v6-content">
        <div className="v6-panel v6-diagram-panel">
          <div className="v6-panel-heading">
            <div><p className="v6-eyebrow">실행 조직</p><h1>에이전트 활동</h1></div>
            <div className="v6-current-caption"><span className="v6-live-indicator" />{nodeStatuses[Object.keys(nodeStatuses).find((id) => nodeStatuses[id]?.status === "working") ?? ""] ? `${nodes.find((node) => node.id === Object.keys(nodeStatuses).find((id) => nodeStatuses[id]?.status === "working"))?.label ?? "에이전트"} 작업 중` : "대기 중인 기록"}</div>
          </div>
          <div className="v6-request-banner"><span>분석 요청</span><p>{selectedRun?.run.request ?? "실행 데이터 불러오는 중"}</p><small>{selectedRun?.run.mode ?? "시연 데이터"}</small></div>

          {bookmarkEvent && <aside className="v6-judgment" aria-live="assertive">
            <div className="v6-judgment-head"><Icon name="shield" /><strong>Guard {bookmarkEvent.point ?? ""} · 재요청 판정</strong><button type="button" aria-label="판정 카드 닫기" onClick={() => seek(Math.min(events.length - 1, activeIndex + 1))}><Icon name="close" size={17} /></button></div>
            <div className="v6-judgment-grid"><div><small>Python 판정</small><p>{String(bookmarkEvent.python ?? "저장된 판정 근거 없음")}</p></div><div><small>LLM 판정</small><p>{String(bookmarkEvent.llm ?? "저장된 판정 근거 없음")}</p></div><div className="leader-judgment"><small>리더 판단</small><p>{String(bookmarkEvent.leader_judgment ?? "이 이벤트에는 리더 판단 내용이 저장되지 않았습니다.")}</p></div></div>
          </aside>}

          <div className="v6-diagram-wrap">
            <svg className="v6-diagram" viewBox="0 0 1200 710" role="img" aria-label="실행 조직과 현재 이벤트 연결">
              <defs><marker id="v6-arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0 0 8 4 0 8" fill="none" stroke="currentColor" strokeWidth="1.4" /></marker></defs>
              {edges.map((edge, index) => {
                const path = pathBetween(edge.from, edge.to, positions);
                return path ? <path key={`org-${index}`} d={path} className="v6-org-edge" /> : null;
              })}
              {routesToDraw.map((route, index) => {
                const path = pathBetween(route.from, route.to, positions);
                return <g key={`route-${index}-${currentEvent?.seq ?? activeIndex}`} className={`v6-active-route ${route.direction}`}>
                  <path d={path} className="v6-route-line" markerEnd="url(#v6-arrow)" />
                  {!reducedMotion && <circle r="5" className="v6-route-dot"><animateMotion dur={`${700 / speed}ms`} path={path} fill="freeze" /></circle>}
                </g>;
              })}
              {nodes.map((node) => {
                const point = positions[node.id];
                if (!point) return null;
                const nodeState = nodeStatuses[node.id] ?? { status: "idle", work: "", lastMessage: "", lastReport: "", tools: [] };
                const highlighted = hoveredEvent && [hoveredEvent.from, ...(Array.isArray(hoveredEvent.to) ? hoveredEvent.to : hoveredEvent.to ? [hoveredEvent.to] : []), ...(hoveredEvent.participants ?? []), ...(hoveredEvent.target ?? [])].includes(node.id);
                return <g key={node.id} className={`v6-agent-node role-${node.role} status-${nodeState.status} ${selectedNode === node.id ? "selected" : ""} ${highlighted ? "highlighted" : ""}`} transform={`translate(${point.x} ${point.y})`} role="button" tabIndex={0} aria-label={`${node.label}, ${nodeState.status}`} onClick={() => setSelectedNode((current) => current === node.id ? "" : node.id)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") setSelectedNode((current) => current === node.id ? "" : node.id); }}>
                  <circle className="v6-node-ring" r="42" />
                  <circle className="v6-node-icon-bg" r="29" />
                  <foreignObject x="-12" y="-12" width="24" height="24"><div className="v6-node-icon"><Icon name={node.role === "leader" ? "crown" : node.role === "guard" ? "shield" : "user"} size={23} /></div></foreignObject>
                  {nodeState.status === "done" && <g className="v6-done-check" transform="translate(30 -30)"><circle r="11"/><foreignObject x="-7" y="-7" width="14" height="14"><div><Icon name="check" size={14} /></div></foreignObject></g>}
                  <text className="v6-node-label" x="0" y="58" textAnchor="middle">{node.label}</text>
                  {nodeState.status === "working" && <text className="v6-node-work" x="0" y="77" textAnchor="middle">{(nodeState.work || "업무 수행 중").slice(0, 19)}</text>}
                  {nodeState.status === "waiting" && <text className="v6-node-state-text" x="0" y="77" textAnchor="middle">보고 대기</text>}
                  {nodeState.status === "blocked" && <text className="v6-node-blocked-text" x="0" y="77" textAnchor="middle">재작업 요청</text>}
                  {nodeState.status === "idle" && node.team && <text className="v6-node-team" x="0" y="77" textAnchor="middle">{teamLabel(node.team)}</text>}
                </g>;
              })}
              {currentEvent?.type === "guard" && currentEvent.result === "pass" && positions.guard && <g className="v6-guard-pass" transform={`translate(${positions.guard.x + 31} ${positions.guard.y - 31})`}><circle r="13"/><foreignObject x="-8" y="-8" width="16" height="16"><div><Icon name="check" size={16} /></div></foreignObject></g>}
              {currentEvent?.type === "meeting" && currentEvent.participants?.length ? (() => {
                const point = positions[currentEvent.participants[0]];
                return point ? <g className="v6-meeting-bubble" transform={`translate(${point.x} ${point.y - 70})`}><rect x="-96" y="-22" width="192" height="30" rx="15"/><text textAnchor="middle" y="-2">{messageText(currentEvent).slice(0, 20)}</text></g> : null;
              })() : null}
              {currentEvent?.type === "decision" && positions[currentEvent.from ?? "leader"] && (() => {
                const point = positions[currentEvent.from ?? "leader"];
                return <g className="v6-meeting-bubble decision" transform={`translate(${point.x} ${point.y - 70})`}><rect x="-96" y="-22" width="192" height="30" rx="15"/><text textAnchor="middle" y="-2">{messageText(currentEvent).slice(0, 20)}</text></g>;
              })()}
            </svg>
          </div>
          <div className="v6-diagram-footer"><span><i className="state-dot working" />현재 작업</span><span><i className="state-dot waiting" />보고 대기</span><span><i className="state-dot done" />완료</span><span><i className="state-dot blocked" />Guard 재요청</span></div>
        </div>

        <aside className="v6-panel v6-log-panel">
          {selected ? <div className="v6-detail-card">
            <div className="v6-detail-heading"><div><p className="v6-eyebrow">구성원 상세</p><h2>{selected.label}</h2></div><button className="v6-icon-button small" type="button" aria-label="상세 닫기" onClick={() => setSelectedNode("")}><Icon name="close" size={17} /></button></div>
            <div className="v6-detail-status"><span className={`state-dot ${nodeStatuses[selected.id]?.status ?? "idle"}`} />{statusLabel(nodeStatuses[selected.id]?.status)}</div>
            <p className="v6-detail-copy">{selectedDetailText}</p>
            <div className="v6-detail-section"><small>사용 도구</small><p>{nodeStatuses[selected.id]?.tools.join(" · ") || "저장된 도구 사용 기록 없음"}</p></div>
            <div className="v6-detail-section"><small>최근 보고</small><p>{nodeStatuses[selected.id]?.lastReport || "저장된 보고 없음"}</p></div>
            <div className="v6-detail-section"><small>관련 실행 기록</small><p>{selectedEvents.length}건</p></div>
          </div> : <>
            <div className="v6-panel-heading log-heading"><div><p className="v6-eyebrow">순서 기록</p><h2>실행 로그</h2></div><span className="v6-log-count">{events.length}건</span></div>
            <div className="v6-filter-row" role="group" aria-label="실행 기록 필터">{["전체", "회의·보고", "업무·도구", "검증·승인"].map((item) => <button key={item} type="button" className={filter === item ? "active" : ""} onClick={() => setFilter(item)}>{item}</button>)}</div>
          </>}

          <div className={`v6-log-list ${selected ? "with-detail" : ""}`}>
            {visibleEvents.length ? visibleEvents.map((event, index) => {
              const isCurrent = event === currentEvent;
              const isRetry = event.type === "retry" || (event.type === "guard" && event.result === "retry");
              return <button key={`${event.seq ?? index}-${event.t}-${event.type}`} type="button" className={`v6-log-item ${isCurrent ? "current" : ""} ${isRetry ? "retry" : ""} ${event.type === "guard" ? "guard" : ""} ${event.type === "approve" ? "approval" : ""}`} onMouseEnter={() => setHoveredEvent(event)} onMouseLeave={() => setHoveredEvent(null)} onClick={() => { if (mode === "replay") seek(events.indexOf(event)); else { setFollowLatest(false); seek(events.indexOf(event)); } }}>
                <div className="v6-log-top"><time>{formatTime(event.t)}</time><span className="v6-event-tag">{eventLabel(event)}</span><span className="v6-log-id">{event.id ?? event.ref ?? (event.seq ? `#${event.seq}` : "")}</span></div>
                <div className="v6-log-route">{eventRouteLabel(event)}</div>
                <p>{messageText(event)}</p>
              </button>;
            }) : <div className="v6-log-empty">조건에 맞는 실행 기록이 없습니다.</div>}
          </div>
          {liveError && <p className="v6-log-error">{liveError}</p>}
          {mode === "live" && <div className="v6-live-note"><span className="v6-live-indicator" />실행 API 기록을 2.5초마다 확인합니다. 새 실행은 만들지 않습니다.</div>}
        </aside>
      </section>

      <footer className="v6-timeline-panel">
        <div className="v6-timeline-head"><div><p className="v6-eyebrow">시간순 재생</p><strong>{mode === "live" ? followLatest ? "최신 실행 기록을 따라가는 중" : "저장된 실행 기록 탐색" : "시연 기록 재생"}</strong></div><div className="v6-timeline-controls">
          {mode === "replay" && <><button type="button" className="v6-icon-button small" aria-label="처음부터" onClick={() => { setPlaying(false); setReplayIndex(0); }}><Icon name="reset" size={17} /></button><button type="button" className="v6-icon-button small" aria-label="이전 이벤트" onClick={() => seek(Math.max(0, activeIndex - 1))}><span className="v6-left-arrow">‹</span></button><button type="button" className="v6-icon-button" aria-label={playing ? "일시정지" : "재생"} onClick={togglePlayback}><Icon name={playing ? "pause" : "play"} size={18} /></button><button type="button" className="v6-icon-button small" aria-label="다음 이벤트" onClick={() => seek(Math.min(events.length - 1, activeIndex + 1))}><Icon name="chevron" size={17} /></button></>}
          {mode === "live" && <button type="button" className="v6-text-button" onClick={() => setFollowLatest(true)}>최신 기록으로 이동</button>}
          <span>{activeIndex + 1} / {events.length}</span>
        </div></div>
        <div className="v6-scrubber-wrap">
          <div className="v6-event-markers" aria-hidden="true">{events.map((event, index) => <i key={`${event.seq ?? index}-marker`} className={`marker-${event.type} ${event.type === "guard" ? "guard" : ""} ${event.type === "retry" || event.result === "retry" ? "retry" : ""} ${index <= activeIndex ? "passed" : ""}`} style={{ left: `${events.length <= 1 ? 0 : (index / (events.length - 1)) * 100}%` }} />)}</div>
          <input className="v6-scrubber" type="range" min="0" max={Math.max(0, events.length - 1)} value={Math.max(0, activeIndex)} aria-label="실행 시점 이동" onChange={(event) => seek(Number(event.target.value))} disabled={events.length === 0} />
        </div>
        <div className="v6-timeline-foot"><span>{events[0]?.t ?? "00:00"}</span><span>{currentEvent ? `${currentEvent.t} · ${eventLabel(currentEvent)} · ${messageText(currentEvent)}` : "이벤트를 선택해 상태를 확인하세요."}</span><span>{selectedRun?.run.total ?? "--:--"}</span></div>
      </footer>
      <p className="v6-shortcuts">Space 재생/일시정지 <b>←</b> 이전 <b>→</b> 다음 · {mode === "replay" ? "예시 데이터는 발표용 기록입니다." : "라이브 보기에는 기존 실행 기록만 사용됩니다."}</p>
    </main>
  );
}
