import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { normalizeLiveEvents, replayStateAt } from "../../frontend/src/workspace-v6/state.ts";

const demoPath = fileURLToPath(new URL("../../frontend/public/data/demo-run.json", import.meta.url));
const demo = JSON.parse(await readFile(demoPath, "utf8"));

test("seeking recomputes node activity from the event prefix", () => {
  const beforeRetry = replayStateAt(demo.events, 11, demo.nodes);
  const atRetry = replayStateAt(demo.events, 12, demo.nodes);
  const afterRetry = replayStateAt(demo.events, 15, demo.nodes);

  assert.equal(beforeRetry.nodes.c_m2.status, "waiting");
  assert.equal(atRetry.nodes.c_head.status, "blocked");
  assert.equal(atRetry.nodes.leader.status, "blocked");
  assert.equal(atRetry.retryCount, 1);
  assert.equal(afterRetry.nodes.c_m2.status, "waiting");
  assert.equal(afterRetry.stageIndex, 2);
});

test("bookmark includes both Guard checks and the recorded leader decision", () => {
  const event = demo.events.find((item) => item.bookmark);
  assert.ok(event);
  assert.match(event.python, /4\.1%/);
  assert.match(event.llm, /2024/);
  assert.match(event.leader_judgment, /재수집/);
});

test("live adapter preserves actual sender data and does not invent recipients", () => {
  const events = normalizeLiveEvents([
    { seq: 2, created_at: "2026-12-12T00:00:02Z", kind: "agent_message", agent_id: "C", message: { speech: "조사 결과 보고" } },
    { seq: 1, created_at: "2026-12-12T00:00:01Z", kind: "request_received", mode: "mock" },
    { seq: 3, created_at: "2026-12-12T00:00:03Z", kind: "guard_checked", stage: "collection", passed: false, python: { passed: false }, llm: { passed: false } },
  ]);

  assert.deepEqual(events.map((event) => event.seq), [1, 2, 3]);
  assert.equal(events[0].type, "request");
  assert.equal(events[1].from, "C");
  assert.equal(events[1].to, undefined);
  assert.equal(events[1].text, "조사 결과 보고");
  assert.equal(events[2].type, "guard");
  assert.equal(events[2].point, 2);
  assert.equal(events[2].bookmark, true);
});
