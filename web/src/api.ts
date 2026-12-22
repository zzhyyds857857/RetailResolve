import type { GraphSpec, LiveEvent, PublishedTurn, RuntimeProfile, SessionInfo, Snapshot, Usage } from "./model";
import type { Lang } from "./i18n";

export interface Scenario {
  id: string;
  kind: string;
  title: { en: string; zh: string };
  persona: { name: string; zip: string; email: string };
  focus: string;
  messages: string[];
}

export interface StoredSession {
  title?: string;
  waiting_confirmation?: boolean;
  id: string;
  mode: string;
  language: Lang;
  updated_at: number | null;
  archived: boolean;
  state: "ready" | "review_required" | "legacy_readonly";
}

export interface ReplayMetadata {
  provider: string;
  model: string;
  recorded_at: string;
  git_sha: string;
  status: "success" | "failure";
  model_calls: number;
  cost_cny?: number;
  sha256: string;
  capture?: "evaluation_trace";
  scenario?: "S12" | "H09" | "R1" | "K4" | "C16" | "C18";
  usage?: Usage;
  evidence_index_sha256?: string;
}

export interface KnowledgeSourceRef {
  source_id: string;
  path: string;
  locator: string;
  accessed: string;
}

export interface KnowledgeItem {
  evidence_id: string;
  category: string;
  brand: string;
  model: string;
  issue: string;
  title: string;
  content: string;
  policy_release: string;
  source_refs: KnowledgeSourceRef[];
}

export interface KnowledgeCatalog {
  corpus_id: string;
  total: number;
  models: string[];
  items: KnowledgeItem[];
}

export interface ReplayItem {
  source: "builtin" | "recorded";
  name: string;
  turns: number;
  modified: number;
  mode?: "single" | "multi";
  origin?: "scripted" | "real";
  metadata?: ReplayMetadata;
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(status + " " + detail);
    this.status = status;
    this.detail = detail;
  }
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail || detail;
    } catch {
      /* 保留状态文本 */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

interface Account {
  account_id: string;
  role: "customer" | "admin";
  csrf_token: string;
}

let csrf = "";
const writeHeaders = () => ({ "Content-Type": "application/json", "X-CSRF-Token": csrf });

async function currentAccount(): Promise<Account> {
  const account = await fetch("/api/web/auth/me").then(json<Account>);
  csrf = account.csrf_token;
  return account;
}

export const api = {
  currentAccount,
  async login(username: string, password: string): Promise<Account> {
    await fetch("/api/web/auth/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    }).then(json<{ csrf_token: string }>);
    return currentAccount();
  },
  async logout(): Promise<void> {
    try {
      const response = await fetch("/api/web/auth/logout", {
        method: "POST", headers: writeHeaders(), redirect: "error",
      });
      if (!response.ok) await json(response);
      if (response.status !== 204) throw new Error("Logout was not confirmed");
    } catch (error) {
      const current = await fetch("/api/web/auth/me", { cache: "no-store", redirect: "error" });
      if (current.status !== 401) throw error;
    }
    csrf = "";
  },
  scenarios: (language: Lang) => fetch("/api/web/scenarios?language=" + language)
    .then((r) => json<{ greeting: string; items: Scenario[] }>(r)),
  graph: (mode: string, signal?: AbortSignal) => fetch(`/api/web/graph?mode=${mode}`, { signal }).then((r) => json<GraphSpec>(r)),
  replays: (signal?: AbortSignal) => fetch("/api/web/replays", { signal }).then((r) => json<{ items: ReplayItem[] }>(r)),
  async replay(recording: ReplayItem, signal: AbortSignal): Promise<LiveEvent[]> {
    const { source, name, metadata, turns } = recording;
    const res = await fetch(`/api/web/replays/${source}/${encodeURIComponent(name)}`, { signal });
    if (!res.ok) throw new Error(`${res.status} replay not found`);
    const bytes = await res.arrayBuffer();
    if (metadata) {
      if (!globalThis.crypto?.subtle) throw new Error("SHA-256 verification requires HTTPS or localhost");
      const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
      const sha256 = Array.from(hash, (byte) => byte.toString(16).padStart(2, "0")).join("");
      if (sha256 !== metadata.sha256) throw new Error("Recording SHA-256 mismatch");
    }
    const events = new TextDecoder("utf-8", { fatal: true }).decode(bytes).split("\n").flatMap((line, index) => {
      if (!line.trim()) return [];
      try {
        const event = JSON.parse(line) as LiveEvent;
        if (!event || typeof event.type !== "string") throw new Error("Missing event type");
        return [event];
      } catch {
        throw new Error(`Invalid JSONL at line ${index + 1}`);
      }
    });
    if (events[0]?.type === "session" && source === "recorded") {
      events[0].graph = await api.graph(events[0].mode, signal);
    }
    if (events[0]?.type !== "session" || !Array.isArray(events[0].graph?.nodes)
      || !Array.isArray(events[0].graph?.edges)) throw new Error("Missing recording session or graph");
    let activeTurn: number | undefined;
    let finishedTurns = 0;
    for (const event of events.slice(1)) {
      if (event.type === "turn_start") {
        if (activeTurn !== undefined || event.turn !== finishedTurns + 1) {
          throw new Error("Invalid recording turn start");
        }
        activeTurn = event.turn;
      } else if (activeTurn === undefined || event.turn !== activeTurn || event.type === "session") {
        throw new Error("Invalid recording turn sequence");
      } else if (event.type === "turn_end" || event.type === "turn_error") {
        if (metadata?.capture === "evaluation_trace" && (!event.evaluation?.workflow
          || !Array.isArray(event.evaluation.tools) || !Array.isArray(event.evaluation.changes)))
          throw new Error("Invalid evaluation trace");
        activeTurn = undefined;
        finishedTurns += 1;
      } else if (event.type === "db" && (!Array.isArray(event.changes) || !event.snapshot?.state)) {
        throw new Error("Invalid recorded SQLite snapshot");
      }
    }
    if (finishedTurns !== turns || activeTurn !== undefined) throw new Error("Incomplete recording");
    return events;
  },
  profiles: (signal?: AbortSignal) => fetch("/api/web/profiles", { signal })
    .then((r) => json<{ profile: RuntimeProfile; mode: string; language: Lang; database?: "postgresql" }>(r)),
  knowledge: (signal?: AbortSignal) => fetch("/api/web/knowledge", { signal, cache: "no-store" })
    .then((r) => json<KnowledgeCatalog>(r)),
  createSession: (mode: string, language: Lang, profile: RuntimeProfile) =>
    fetch("/api/web/sessions", {
      method: "POST",
      headers: writeHeaders(),
      body: JSON.stringify({ mode, language, profile }),
    }).then((r) => json<SessionInfo & { snapshot: Snapshot }>(r)),
  async sessions(): Promise<StoredSession[]> {
    const items: StoredSession[] = [];
    let cursor: string | null = "";
    while (cursor !== null) {
      const page: { items: StoredSession[]; next_cursor: string | null } = await fetch(
        "/api/web/sessions?include_archived=true&cursor=" + encodeURIComponent(cursor),
      ).then(json<{ items: StoredSession[]; next_cursor: string | null }>);
      items.push(...page.items);
      cursor = page.next_cursor;
    }
    return items;
  },
  async history(id: string): Promise<PublishedTurn[]> {
    const items: PublishedTurn[] = [];
    let cursor: number | null = 0;
    while (cursor !== null) {
      const page: { items: Array<PublishedTurn | LiveEvent>; next_cursor: number | null } = await fetch(
        "/api/web/sessions/" + encodeURIComponent(id) + "/history?cursor=" + cursor,
      ).then(json<{ items: Array<PublishedTurn | LiveEvent>; next_cursor: number | null }>);
      for (const item of page.items) {
        items.push("type" in item ? {
          version: 1, business_turn: item.turn ?? 0, committed_at: (item.ts ?? 0) * 1000,
          user_text: "", reply: item.response ?? "", operation_states: item.operation_outcomes ?? [], previews: [],
        } : item);
      }
      cursor = page.next_cursor;
    }
    return items;
  },
  openSession: (id: string) => fetch("/api/web/sessions/" + encodeURIComponent(id) + "/open", {
    method: "POST", headers: writeHeaders(),
  }).then(json<SessionInfo & { snapshot: Snapshot; waiting_confirmation: boolean }>),
  archiveSession: (id: string) => fetch("/api/web/sessions/" + encodeURIComponent(id) + "/archive", {
    method: "POST", headers: writeHeaders(),
  }).then(json<{ closed: string }>),
  search: (id: string, q: string) =>
    fetch(`/api/web/sessions/${id}/db?q=${encodeURIComponent(q)}`).then((r) => json<any>(r)),

  /** POST 后读取 SSE 流，逐条回调事件。 */
  run: (id: string, run: string) => fetch("/api/web/sessions/" + encodeURIComponent(id) + "/runs/" + encodeURIComponent(run), { cache: "no-store" }).then(json<{status: string}>),
  clearRun(id: string, run: string) {
    for (const slot of Object.keys(sessionStorage)) {
      if (slot.startsWith("turn:" + id + ":") && slot.endsWith(":run") && sessionStorage.getItem(slot) === run) {
        sessionStorage.removeItem(slot);
        sessionStorage.removeItem(slot.slice(0, -4));
      }
    }
  },
  async streamTurn(id: string, message: string, onEvent: (event: LiveEvent) => void, onRun?: (id:string)=>void): Promise<void> {
    // Only persist the request identity, never the customer message.
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(message.trim()));
    const slot = "turn:" + id + ":" + Array.from(new Uint8Array(digest)).join(".");
    const key = sessionStorage.getItem(slot) || crypto.randomUUID();
    sessionStorage.setItem(slot, key);
    const run = sessionStorage.getItem(slot + ":run");
    const clear = () => {
      sessionStorage.removeItem(slot);
      sessionStorage.removeItem(slot + ":run");
    };
    const path = `/api/web/sessions/${id}`;
    const res = run ? await fetch(path + "/runs/" + encodeURIComponent(run), { cache: "no-store" }) :
      await fetch(path + "/turns", {
        method: "POST",
        headers: { ...writeHeaders(), "Idempotency-Key": key },
        body: JSON.stringify({ message }),
      });
    if (!res.ok) await json(res);
    const accepted = res.headers.get("X-Run-Id");
    if (accepted) {
      sessionStorage.setItem(slot + ":run", accepted);
      onRun?.(accepted);
    }
    if (res.headers.get("Content-Type")?.includes("application/json")) {
      const result = await res.json();
      if (result.status === "running") throw new Error("SESSION_BUSY");
      const turn: PublishedTurn | undefined = result.published_turn;
      if (result.status !== "completed" || !turn) throw new Error("SESSION_REVIEW_REQUIRED");
      const snapshot = await fetch(path + "/db", { cache: "no-store" }).then(json<Snapshot>);
      onEvent({ type: "turn_end", snapshot, turn: turn.business_turn, response: turn.reply, published_turn: turn,
        operation_outcomes: turn.operation_states });
      clear();
      return;
    }
    if (!res.body) throw new Error("Missing SSE response body");
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finished = false;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut: number;
      while ((cut = buffer.indexOf("\n\n")) >= 0) {
        const chunk = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        const line = chunk.split("\n").find((l) => l.startsWith("data: "));
        if (line) {
          const event: LiveEvent = JSON.parse(line.slice(6));
          if (event.type === "text_delta" &&
              (!accepted || event.run_id !== accepted || event.session_id !== id)) continue;
          onEvent(event);
          if (event.type === "turn_end" || event.type === "turn_error") finished = true;
        }
      }
    }
    if (!finished) throw new Error("SSE stream closed before the turn ended");
    clear();
  },
};
