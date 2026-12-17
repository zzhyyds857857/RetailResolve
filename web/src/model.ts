// 事件流 → 界面状态。实时与回放共用同一个 reducer。

export type Json = any;

export interface LiveEvent {
  type: "session" | "text_delta" | "stage" | "turn_start" | "start" | "end" | "point" | "db" | "turn_end" | "turn_error";
  seq?: number;
  run_id?: string;
  session_id?: string;
  text?: string;
  stage?: string;
  published_turn?: PublishedTurn;
  review_required?: boolean;
  turn?: number;
  id?: string;
  parent?: string | null;
  kind?: string;
  name?: string;
  ts?: number;
  ms?: number;
  status?: string;
  data?: Json;
  [key: string]: Json;
}

export interface Change {
  group: "business" | "state";
  table: string;
  key: string;
  op: "added" | "removed" | "changed";
  fields?: { path: string; before: Json; after: Json }[];
}

export interface PublishedTurn {
  version: number;
  business_turn: number;
  committed_at: number;
  user_text: string;
  reply: string;
  operation_states: OperationOutcome[];
  previews: PendingAction[];
}

export interface Snapshot {
  bound_user: string | null;
  business: Record<string, Record<string, Json>>;
  state: Record<string, Record<string, Json>>;
}

export interface TraceNode {
  id: string;
  parent: string | null;
  kind: string;
  name: string;
  point: boolean;
  status: "running" | "ok" | "error" | "waiting";
  start: Json;
  end: Json;
  ms?: number;
  ts: number;
  children: string[];
  dbChanges: number;
}

export interface ReplyEvidence {
  mode?: string;
  facts?: Json[];
  findings?: string[];
}

export interface PendingAction {
  op_id: string;
  kind: string;
  order_id?: string | null;
  target_key?: string;
  amount?: number;
  display_text?: string;
  amount_cents?: number;
  currency?: string;
}

export type OperationOutcome = "displayed" | "executed" | "withdrawn" | "not_executed" | "unknown";

export interface Usage {
  input_tokens: number;
  cache_read_input_tokens: number;
  cache_creation_input_tokens: number;
  output_tokens: number;
}

export interface Retrieval {
  strategy?: string;
  configured_strategy?: string;
  recall_calls?: number;
  rewrite_calls?: number;
  rerank_calls?: number;
  rerank_status?: string;
  supplement_queries?: number;
  required_groups?: string[];
  covered_groups?: string[];
  required_missing?: string[];
  final_ids?: string[];
  evidence_status?: string;
}

export interface EvaluationTool {
  name: string;
  role?: string;
  source?: string;
  blocked?: boolean;
  success?: boolean;
  retrieval?: Retrieval;
  skill?: string;
  op_id?: string;
  order_id?: string;
}

export interface EvaluationTurn {
  captured_at: string;
  model_requests: number;
  private_reads?: number;
  transactions?: number;
  usage: Usage;
  tools: EvaluationTool[];
  workflow: {
    node_path: string[];
    phase?: string;
    handoffs?: { from_role: string; to_role: string }[];
  };
  snapshot: Snapshot;
  changes: Change[];
}

export interface Turn {
  n: number;
  message: string;
  nodes: Record<string, TraceNode>;
  roots: string[];
  path: string[];
  running: boolean;
  streamRun?: string;
  lastSeq?: number;
  partial?: string;
  response?: string;
  success?: boolean;
  interrupted?: boolean;
  operationOutcomes: OperationOutcome[];
  replyEvidence?: ReplyEvidence;
  error?: string;
  cost?: number;
  latency?: number;
  primaryAgent?: string;
  evaluation?: EvaluationTurn;
  costStopReason?: string;
  reservedCny?: number;
  capabilitiesUsed?: string[];
  capabilitiesDegraded?: string[];
  changes: Change[];
  startedAt: number;
}

export interface GraphSpec {
  mode: string;
  nodes: string[];
  edges: { source: string; target: string; label: string }[];
}

export type RuntimeProfile = "lite" | "full";

export interface RuntimeCapabilities {
  profile: RuntimeProfile;
  agent_mode: string;
  workflow: string;
  context: string;
  skills: string;
  configured: Record<string, boolean>;
  initialized: Record<string, boolean>;
  model?: string;
  context_strategy?: string;
  memory_recall?: string | null;
  budget_cny?: number;
  pricing_policy?: string;
  retrieval?: { embedding?: string; mode?: string; reranker?: string; strategy?: string } | null;
}

export interface SessionInfo {
  id: string;
  mode: string;
  language: string;
  greeting?: string;
  graph: GraphSpec;
  capabilities?: RuntimeCapabilities;
}

export interface State {
  session: SessionInfo | null;
  turns: Turn[];
  snapshot: Snapshot | null;
  snapshots: Record<number, Snapshot>;
  cost: number | null;
}

export const emptyState: State = { session: null, turns: [], snapshot: null, snapshots: {}, cost: null };

export type Action = { type: "event"; event: LiveEvent } | { type: "reset" }
  | { type: "session"; session: SessionInfo; snapshot: Snapshot; history?: PublishedTurn[] } | { type: "interrupted"; error: string };

function mergeChanges(list: Change[], incoming: Change[]): Change[] {
  // 同一实体在一轮内多次变化时合并：保留最早的 before、最新的 after。
  const out = list.map((c) => ({ ...c, fields: c.fields ? [...c.fields] : undefined }));
  for (const change of incoming) {
    const hit = out.find((c) => c.group === change.group && c.table === change.table && c.key === change.key);
    if (!hit) {
      out.push({ ...change, fields: change.fields ? [...change.fields] : undefined });
      continue;
    }
    if (hit.op === "added") continue;
    if (change.op !== "changed") {
      hit.op = change.op;
      continue;
    }
    hit.fields = hit.fields || [];
    for (const field of change.fields || []) {
      const old = hit.fields.find((f) => f.path === field.path);
      if (old) old.after = field.after;
      else hit.fields.push({ ...field });
    }
  }
  return out;
}

function updateTurn(state: State, n: number, fn: (turn: Turn) => Turn): State {
  return { ...state, turns: state.turns.map((t) => (t.n === n ? fn(t) : t)) };
}

function publishedTurn(item: PublishedTurn): Turn {
  return {
    n: item.business_turn, message: item.user_text, response: item.reply, nodes: {}, roots: [], path: [],
    running: false, changes: [], operationOutcomes: item.operation_states, startedAt: item.committed_at / 1000,
  };
}

export function reducer(state: State, action: Action): State {
  if (action.type === "reset") return emptyState;
  if (action.type === "interrupted") {
    const last = state.turns[state.turns.length - 1];
    return last?.running ? updateTurn(state, last.n, (turn) => ({ ...turn, partial: undefined, running: false, interrupted: true, error: action.error })) : state;
  }
  if (action.type === "session") {
    const turns = (action.history ?? []).map(publishedTurn);
    return { ...emptyState, session: action.session, turns, snapshot: action.snapshot, snapshots: { 0: action.snapshot } };
  }
  const ev = action.event;
  switch (ev.type) {
    case "session":
      return {
        ...emptyState,
        session: { id: ev.id as string, mode: ev.mode, language: ev.language, greeting: ev.greeting, graph: ev.graph, capabilities: ev.capabilities },
        snapshot: ev.snapshot,
        snapshots: { 0: ev.snapshot },
      };
    case "text_delta":
      if (!ev.run_id || !ev.text || !ev.seq || ev.session_id !== state.session?.id) return state;
      return updateTurn(state, ev.turn!, (turn) =>
        turn.running && turn.streamRun === ev.run_id && ev.seq! > (turn.lastSeq ?? 0)
          ? { ...turn, lastSeq: ev.seq, partial: (turn.partial ?? "") + ev.text }
          : turn);
    case "turn_start": {
      const turn: Turn = {
        streamRun: ev.run_id, lastSeq: ev.seq,
        n: ev.turn!, message: ev.message ?? "", nodes: {}, roots: [], path: [], running: true, changes: [], operationOutcomes: [],
        startedAt: ev.ts ?? 0,
      };
      return { ...state, turns: [...state.turns.filter((t) => t.n !== turn.n), turn] };
    }
    case "start":
    case "point":
      return updateTurn(state, ev.turn!, (turn) => {
        const node: TraceNode = {
          id: ev.id!, parent: ev.parent ?? null, kind: ev.kind!, name: ev.name!, point: ev.type === "point",
          status: ev.type === "point" ? "ok" : "running", start: ev.data || {}, end: {}, ts: ev.ts || 0,
          children: [], dbChanges: 0,
        };
        const nodes = { ...turn.nodes, [node.id]: node };
        let roots = turn.roots;
        if (node.parent && nodes[node.parent]) {
          nodes[node.parent] = { ...nodes[node.parent], children: [...nodes[node.parent].children, node.id] };
        } else {
          roots = [...roots, node.id];
        }
        const path = node.kind === "node" ? [...turn.path, node.name] : turn.path;
        return { ...turn, nodes, roots, path };
      });
    case "end":
      return updateTurn(state, ev.turn!, (turn) => {
        const node = turn.nodes[ev.id!];
        if (!node) return turn;
        const status = (ev.status === "error" || ev.status === "waiting" ? ev.status : "ok") as TraceNode["status"];
        return { ...turn, nodes: { ...turn.nodes, [node.id]: { ...node, status, end: ev.data || {}, ms: ev.ms } } };
      });
    case "db": {
      const next = updateTurn(state, ev.turn!, (turn) => {
        const nodes = { ...turn.nodes };
        const toolId = ev.trigger?.event as string | undefined;
        if (toolId && nodes[toolId]) nodes[toolId] = { ...nodes[toolId], dbChanges: nodes[toolId].dbChanges + ev.changes.length };
        const operationOutcomes = new Set(turn.operationOutcomes);
        for (const change of ev.changes as Change[]) {
          if (change.table !== "retail_events" || change.op !== "added") continue;
          const event = ev.snapshot.state.retail_events?.[change.key];
          const type = event?.event_type;
          if (typeof type !== "string") continue;
          if (type.endsWith("_displayed")) operationOutcomes.add("displayed");
          if (type.endsWith("_executed") || type === "return_requested") operationOutcomes.add("executed");
          if (type.endsWith("_cancelled") && event.payload?.reason === "user_withdrawal") operationOutcomes.add("withdrawn");
        }
        return { ...turn, nodes, changes: mergeChanges(turn.changes, ev.changes), operationOutcomes: [...operationOutcomes] };
      });
      return { ...next, snapshot: ev.snapshot, snapshots: { ...next.snapshots, [ev.turn!]: ev.snapshot } };
    }
    case "turn_end":
    case "turn_error": {
      // A retry may recover a publication without ever receiving turn_start.
      if (ev.published_turn && !state.turns.some((turn) => turn.n === ev.turn)) {
        state = { ...state, turns: [...state.turns, publishedTurn(ev.published_turn)].sort((a, b) => a.n - b.n) };
      }
      const next = updateTurn(state, ev.turn!, (turn) => ({
        ...turn, partial: undefined, running: false, interrupted: false, message: ev.published_turn?.user_text ?? turn.message,
        response: ev.published_turn?.reply ?? ev.response, success: ev.success, replyEvidence: ev.response_guard,
        error: ev.error, cost: ev.cost_cny, latency: ev.latency_ms,
        primaryAgent: ev.primary_agent, evaluation: ev.evaluation,
        costStopReason: ev.cost_stop_reason, reservedCny: ev.reserved_cny,
        path: ev.evaluation?.workflow.node_path ?? turn.path,
        changes: ev.evaluation?.changes ?? turn.changes,
        operationOutcomes: ev.operation_outcomes ?? turn.operationOutcomes,
        capabilitiesUsed: ev.capabilities_used, capabilitiesDegraded: ev.capabilities_degraded,
      }));
      const snaps = { ...next.snapshots };
      const snapshot: Snapshot | null = ev.snapshot ?? ev.evaluation?.snapshot ?? next.snapshot;
      if (!snaps[ev.turn!] && snapshot) snaps[ev.turn!] = snapshot;
      const cost = ev.session_cost_cny ?? (ev.cost_cny == null ? next.cost : (next.cost ?? 0) + ev.cost_cny);
      return { ...next, snapshot, snapshots: snaps, cost };
    }
  }
  return state;
}

export function countKinds(turn: Turn): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const node of Object.values(turn.nodes)) counts[node.kind] = (counts[node.kind] || 0) + 1;
  if (turn.evaluation) {
    counts.model = turn.evaluation.model_requests;
    counts.tool = turn.evaluation.tools.filter((tool) => !tool.blocked).length;
  }
  return counts;
}

/** 本轮走过的边：按节点顺序相邻成对，加上入口与出口。 */
export function walkedEdges(turn: Turn | undefined): Set<string> {
  const edges = new Set<string>();
  if (!turn || !turn.path.length) return edges;
  const first = turn.path[0];
  if (first !== "wait_user") edges.add(`__start__>${first}`);
  for (let i = 1; i < turn.path.length; i++) edges.add(`${turn.path[i - 1]}>${turn.path[i]}`);
  const last = turn.path[turn.path.length - 1];
  if (!turn.running && !turn.interrupted && last !== "wait_user") edges.add(`${last}>__end__`);
  return edges;
}

export function nodeStatus(turn: Turn | undefined): Record<string, TraceNode["status"]> {
  const out: Record<string, TraceNode["status"]> = {};
  if (!turn) return out;
  for (const node of Object.values(turn.nodes)) {
    if (node.kind !== "node") continue;
    out[node.name] = node.status;
  }
  if (turn.evaluation) {
    for (const node of turn.path) out[node] = node === "wait_user" ? "waiting" : "ok";
    if (turn.evaluation.workflow.phase === "waiting") out.wait_user = "waiting";
  }
  if (turn.path.length) out["__start__"] = "ok";
  if (!turn.running && !turn.interrupted && turn.path[turn.path.length - 1] !== "wait_user") {
    out["__end__"] = turn.error || turn.success === false ? "error" : "ok";
  }
  return out;
}

export function pendingActions(snapshot: Snapshot | null): PendingAction[] {
  const rows = snapshot?.state?.pending_actions || {};
  return Object.values(rows).filter((row: Json) => row.status === "displayed");
}
