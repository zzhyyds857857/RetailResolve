import { useState, type ReactNode } from "react";
import type { Retrieval, TraceNode, Turn, Usage } from "../model";
import { countKinds } from "../model";
import { useT, type Key, type Translate } from "../i18n";
import { Code } from "./Json";

const STAGE: Record<string, string> = {
  plan: "request-plan extraction", intent: "intent recognition", roles: "role model", agent: "agent model",
  confirm: "confirmation classifier", composer: "composer", compact: "context compaction", extract: "fact extraction",
  memory: "memory", retrieval: "retrieval rerank",
};

const DOT: Record<string, [string, string]> = {
  node: ["d-node", "◆"], model: ["d-model", "M"], tool: ["d-tool", "T"], guard: ["d-guard", "!"],
  step: ["d-step", "≡"], check: ["d-step", "✓"], context: ["d-context", "⌘"], route: ["d-route", "→"],
  agent: ["d-agent", "A"], revision: ["d-guard", "↺"],
};

function snippet(value: unknown, n = 90): string {
  const text = typeof value === "string" ? value : JSON.stringify(value ?? "");
  return text.length > n ? text.slice(0, n) + "…" : text;
}

function modelOutput(node: TraceNode): string {
  const blocks: any[] = node.end?.output || [];
  const calls = blocks.filter((b) => b.type === "tool_use").map((b) => b.name);
  if (calls.length) return "→ " + calls.join(", ");
  const text = blocks.find((b) => b.type === "text")?.text;
  return text ? snippet(text.replace(/\s+/g, " "), 110) : "";
}

function summary(node: TraceNode, turn: Turn, t: Translate): ReactNode {
  const s = node.start || {};
  const e = node.end || {};
  switch (node.kind) {
    case "node": {
      const kids = node.children.map((id) => turn.nodes[id]).filter(Boolean);
      const route = kids.find((k) => k.kind === "route");
      if (route) return <>primary <b>{route.start.primary}</b>{route.start.supporting?.length ? ` + ${route.start.supporting.join(", ")}` : ""} · {snippet(route.start.reason, 60)}</>;
      if (e.route && node.name === "route_agent") return <>route = <b>{e.route}</b></>;
      if (node.status === "waiting") return t("waitingReply");
      const parts = [e.phase, e.next_role && `next → ${e.next_role}`, e.waiting_reason].filter(Boolean);
      return parts.join(" · ");
    }
    case "model": return modelOutput(node) || (node.status === "running" ? "…" : "");
    case "tool": {
      if (s.blocked_by) return <><b className="tool-error">{t("toolBlocked")}</b> · {s.blocked_by} · {snippet(s.error, 70)}</>;
      if (s.success === false || s.result_success === false) return <><b className="tool-error">{t("toolFailed")}</b> · {snippet(s.error || s.result?.error, 70)}</>;
      return snippet(s.input, 90);
    }
    case "agent": return node.status === "running" ? `${(s.tools || []).length} tools available` : snippet(e.content, 100);
    case "route": return <>primary <b>{s.primary}</b> · {snippet(s.reason, 70)}</>;
    case "guard": {
      const findings: string[] = s.record?.findings || [];
      return findings.length ? <><b>{findings.length}</b> finding(s) · {findings.join(", ")}</> : <>mode {s.record?.mode || "pass"} · no findings</>;
    }
    case "check": return `${(s.accepted || []).length} accepted · ${(s.rejected || []).length} rejected`;
    case "context":
      if (node.name === "task_selection") return `${s.input_before} → ${s.input_after} est. · ${s.estimator}`;
      if (node.name === "compile" && !s.user_blocks) return s.compaction?.tokens_before ? `${s.compaction.tokens_before} → ${s.compaction.tokens_after} est.` : "";
      return `${(s.user_blocks || []).length} user blocks · turn ${s.state?.turn ?? ""}`;
    case "step":
      if (node.name === "confirmation_judge") {
        const d: any[] = e.decisions || [];
        return d.length ? d.map((x) => `${x.op_id ?? ""} → ${x.approved ? "approved" : "not approved"}`).join(" · ") : "…";
      }
      return e.ops ? snippet(e.ops, 100) : "…";
    case "retrieval": return node.name === "adaptive_rag"
      ? `${s.evidence_status} · ${s.recall_calls} recall · rerank ${s.rerank_status}` : "";
    case "revision": return snippet(s.feedback, 100);
  }
  return "";
}

function Details({ node }: { node: TraceNode }) {
  const t = useT();
  const s = node.start || {};
  const e = node.end || {};
  if (node.kind === "model") {
    const u = e.usage;
    const totalIn = u?.input == null ? null : u.input + (u.cache_read ?? 0) + (u.cache_write ?? 0);
    return (
      <>
        {(e.response_model || s.model) && <p className="sec model-id mono">{e.response_model || s.model}</p>}
        <div className="sec usage">
          {totalIn != null && <span>{t("in")} <b>{totalIn.toLocaleString()}</b></span>}
          {totalIn != null && totalIn > 0 && u.cache_read != null && <span>{t("cacheHit")} <b>{Math.round(u.cache_read / totalIn * 100)}%</b></span>}
          {u?.output != null && <span>{t("out")} <b>{u.output.toLocaleString()}</b></span>}
          {e.cost_cny != null && <span>{t("ledgerCharge")} <b>¥{e.cost_cny.toFixed(6)}</b></span>}
          {s.tools?.length ? <span>{t("tools")} <b>{s.tools.length}</b></span> : null}
        </div>
        {e.token_estimate && (
          <div className="sec usage">
            {e.token_estimate.tokens != null && <span>{t("estimatedInput")} <b>{e.token_estimate.tokens.toLocaleString()}</b></span>}
            <span>{t("costUpperBound")} <b>{e.token_estimate.conservative_upper_tokens.toLocaleString()}</b></span>
            <span>{e.token_estimate.estimator} {e.token_estimate.fallback && t("estimateFallback")}</span>
          </div>
        )}
        {e.error && <Code title={t("error")} value={e.error} />}
      </>
    );
  }
  if (node.kind === "retrieval") return <RetrievalEvidence retrieval={s} />;
  if (node.kind === "tool") {
    return (
      <>
        {s.result?.retrieval && <RetrievalEvidence retrieval={s.result.retrieval} />}
        <Code title={t("input")} value={s.input} fold />
        <Code title={t("result")} value={s.result} fold />
      </>
    );
  }
  if (node.kind === "guard") {
    return (
      <>
        {s.draft !== s.final ? (
          <div className="vs">
            <Code title={t("draft")} value={s.draft} />
            <Code title={t("final")} value={s.final} />
          </div>
        ) : (
          <Code title={t("final")} value={s.final} fold />
        )}
        <Code title={t("evidenceRecord")} value={s.record} fold />
      </>
    );
  }
  if (node.kind === "agent") {
    return (
      <>
        <div className="sec">
          <h5>{t("tools")} · {(s.tools || []).length}</h5>
          <div className="usage">{(s.tools || []).map((name: string) => <span key={name} className="chip tool">{name}</span>)}</div>
        </div>
        {(s.hooks || []).length > 0 && (
          <div className="sec">
            <h5>hooks</h5>
            <div className="usage">{s.hooks.map((name: string) => <span key={name} className="chip guard">{name}</span>)}</div>
          </div>
        )}
        {e.content != null && <Code title={t("output")} value={e.content} />}
      </>
    );
  }
  if (node.kind === "check") {
    return (
      <>
        <Code title={t("accepted")} value={s.accepted} />
        <Code title={t("rejected")} value={s.rejected} />
      </>
    );
  }
  if (node.kind === "context") {
    return (
      <>
        {node.name === "task_selection" && <Code title={t("estimatedInput")} value={s} fold />}
        {s.state && <Code title="state" value={s.state} fold />}
        {s.user_blocks && <Code title="user blocks" value={s.user_blocks} fold />}
        {s.compaction && Object.keys(s.compaction).length > 0 && <Code title="compaction" value={s.compaction} fold />}
      </>
    );
  }
  const startKeys = Object.keys(s).length > 0;
  const endKeys = Object.keys(e).length > 0;
  return (
    <>
      {startKeys && <Code title={node.point ? "data" : t("input")} value={s} fold={node.kind === "node"} />}
      {endKeys && <Code title={t("output")} value={e} fold={node.kind === "node" || node.kind === "agent"} />}
    </>
  );
}

function Card({ id, turn, open, toggle, onJump }: { id: string; turn: Turn; open: Record<string, boolean>; toggle: (id: string) => void; onJump: () => void }) {
  const t = useT();
  const node = turn.nodes[id];
  if (!node) return null;
  const [cls, glyph] = DOT[node.kind] || ["d-step", "•"];
  const isOpen = open[id] ?? (node.status === "running" && node.kind !== "model");
  const name = node.name === "response_guard" ? t("replyGuard") : node.name === "load_skill" ? t("skillLoad") : node.kind === "model" ? STAGE[node.name] || node.name : node.kind === "check" ? node.name.replace(/_/g, " ") : node.name;
  const kids = node.children;
  return (
    <div className={"card" + (node.status === "waiting" ? " waiting" : "") + (isOpen ? " open" : "") + (node.status === "running" ? " running" : "") + (node.status === "error" ? " err" : "")}>
      <div className="card-h">
        <button type="button" className="trace-toggle" aria-expanded={isOpen} onClick={() => toggle(id)}>
          <span className={"dot " + cls}>{glyph}</span>
          <span className="name">{name}</span>
          <span className="sub">{summary(node, turn, t)}</span>
          <span className="caret" aria-hidden="true">›</span>
        </button>
        {node.dbChanges > 0 && (
          <button className="jump" onClick={(ev) => { ev.stopPropagation(); onJump(); }}>→ {node.dbChanges} {t("dbChanges")}</button>
        )}
        {kids.length > 0 && !isOpen && <span className="chip plain">{kids.length} {t("children")}</span>}
        <span className="ms mono">{node.status === "running" ? <span className="spinner" /> : node.ms != null ? fmtMs(node.ms) : ""}</span>
      </div>
      {isOpen && (
        <div className="card-b">
          {kids.length > 0 && (
            <div className="nest">
              {kids.map((k) => <Card key={k} id={k} turn={turn} open={open} toggle={toggle} onJump={onJump} />)}
            </div>
          )}
          {(node.kind !== "node" || !kids.length) && <Details node={node} />}
          {node.kind === "node" && kids.length > 0 && Object.keys(node.end || {}).length > 0 && (
            <Code title={t("output")} value={node.end} fold />
          )}
        </div>
      )}
    </div>
  );
}

function toolOutcome(node: TraceNode): [Key, string] {
  const data = node.start;
  if (data.blocked_by || data.skipped || data.not_executed) return ["toolBlocked", "guard"];
  if (data.success === false || data.result_success === false) return ["toolFailed", "guard"];
  if (data.result?.action_status === "pending_confirmation") return ["awaitingConfirmation", "wait"];
  if (data.success === true) return ["toolSuccess", "write"];
  return ["toolRecorded", "plain"];
}

function ToolResults({ turn }: { turn: Turn }) {
  const t = useT();
  const [expanded, setExpanded] = useState<string | null>(null);
  const tools = Object.values(turn.nodes).filter((node) => node.kind === "tool");
  if (!tools.length) return null;
  return (
    <section className="tool-results" aria-labelledby="tool-results-title">
      <div className="evidence-heading"><h3 id="tool-results-title">{t("mcpResults")}</h3><span>{tools.length}</span></div>
      {tools.map((node) => {
        const [label, tone] = toolOutcome(node);
        const open = expanded === node.id;
        const businessOperation = !node.start.blocked_by && !node.start.not_executed && node.start.result?.op_id;
        return (
          <div className="tool-result" key={node.id}>
            <button type="button" aria-expanded={open} onClick={() => setExpanded(open ? null : node.id)}>
              <code>{node.name === "load_skill" ? t("skillLoad") : node.name}</code>{businessOperation && <span className="chip tool">MCP</span>}<span className={"chip " + tone}>{t(label)}</span>
              <span aria-hidden="true">{open ? "−" : "+"}</span>
            </button>
            {open && <div className="tool-detail"><Details node={node} /></div>}
          </div>
        );
      })}
    </section>
  );
}

export function RetrievalEvidence({ retrieval }: { retrieval: Retrieval }) {
  const t = useT();
  return (
    <div className="retrieval-evidence">
      <div className="evidence-heading">
        <h3>{retrieval.strategy ?? t("runtimeRetrieval")}</h3>
        {retrieval.required_groups?.length ? <span>{retrieval.covered_groups?.length ?? 0}/{retrieval.required_groups.length} {t("policyGroups")}</span> : null}
      </div>
      <div className="usage">
        {retrieval.recall_calls != null && <span>{t("recallCount")} <b>{retrieval.recall_calls}</b></span>}
        {retrieval.rerank_calls != null && <span>{t("rerankCount")} <b>{retrieval.rerank_calls}</b>{retrieval.rerank_status ? " · " + retrieval.rerank_status : ""}</span>}
      </div>
      {retrieval.required_groups?.length ? <ul className="policy-groups">
        {retrieval.required_groups.map((group) => <li key={group}>
          <span>{group}</span><b>{retrieval.covered_groups?.includes(group) ? (t("completed")) : t("unknownRecording")}</b>
        </li>)}
      </ul> : null}
      {retrieval.final_ids?.length ? <div className="usage evidence-ids">
        {retrieval.final_ids.map((id) => <code className="chip plain" key={id}>{id}</code>)}
      </div> : null}
      <Code title={t("raw")} value={retrieval} fold />
    </div>
  );
}

function UsageSummary({ usage }: { usage: Usage }) {
  const t = useT();
  return <div className="sec usage">
    <span>{t("in")} <b>{usage.input_tokens.toLocaleString()}</b></span>
    <span>{t("cacheRead")} <b>{usage.cache_read_input_tokens.toLocaleString()}</b></span>
    <span>{t("cacheWrite")} <b>{usage.cache_creation_input_tokens.toLocaleString()}</b></span>
    <span>{t("out")} <b>{usage.output_tokens.toLocaleString()}</b></span>
  </div>;
}

function EvaluationTrace({ turn }: { turn: Turn }) {
  const t = useT();
  const evidence = turn.evaluation;
  if (!evidence) return null;
  const handoffs = evidence.workflow.handoffs?.filter((h) => h.from_role && h.from_role !== h.to_role);
  return (
    <section className="evaluation-trace" aria-label={t("traceProjection")}>
      <div className="evidence-heading"><h3>{t("traceProjection")}</h3></div>
      {handoffs?.map((h) => <div key={h.from_role + h.to_role} className="trace-role">
        <code>{h.from_role} → {h.to_role}</code>
      </div>)}
      <UsageSummary usage={evidence.usage} />
      {evidence.tools.some((tool) => tool.source === "policy_evidence_gate") &&
        <div className="usage" aria-label="Policy Evidence Gate">
          <span>{t("privateReads")} <b>{evidence.private_reads}</b></span>
          <span>{t("transactions")} <b>{evidence.transactions}</b></span>
        </div>}
      {evidence.tools.map((tool, index) => (
        <div className="eval-tool" key={index}>
          <div className="usage">
            <code>{tool.name}</code>
            <span className={"chip " + (tool.blocked ? "guard" : "plain")}>
              {t(tool.blocked ? "toolBlocked" : tool.success === true ? "toolSuccess" : tool.success === false ? "toolFailed" : "toolRecorded")}
            </span>
            {tool.role && <span>{tool.role}</span>}
            {tool.skill && <code>{tool.skill}</code>}
            {tool.op_id && <code>{tool.op_id}</code>}
          </div>
          {tool.source === "policy_evidence_gate" && <span className="chip tool">Policy Evidence Gate</span>}
          {tool.retrieval && <RetrievalEvidence retrieval={tool.retrieval} />}
        </div>
      ))}
    </section>
  );
}

export function fmtMs(ms: number) {
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`;
}

export function TraceTree({ turn, onJump }: { turn: Turn; onJump: () => void }) {
  const t = useT();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const toggle = (id: string) => setOpen((o) => {
    const node = turn.nodes[id];
    const current = o[id] ?? (node?.status === "running" && node.kind !== "model");
    return { ...o, [id]: !current };
  });
  const kinds = countKinds(turn);
  const role = Object.values(turn.nodes).reverse().find((node) => node.kind === "agent");
  return (
    <div>
      <div className="turn-h">
        <span className="q">“{turn.message}”</span>
        <span className="stat mono">
          {kinds.model || 0} {t("legendModel")} · {kinds.tool || 0} {t("legendTool")}
          {turn.latency != null && ` · ${fmtMs(turn.latency)}`}
          {turn.cost != null && ` · ¥${turn.cost.toFixed(6)}`}
        </span>
      </div>
      {(turn.primaryAgent || role) && <div className="trace-role"><span>{t("activeRole")}</span><code>{turn.primaryAgent ?? role?.name}</code></div>}
      <EvaluationTrace turn={turn} />
      <ToolResults turn={turn} />
      {turn.roots.map((id) => (
        <div className="mod" key={id}>
          <Card id={id} turn={turn} open={open} toggle={toggle} onJump={onJump} />
        </div>
      ))}
      {!turn.running && (turn.response || turn.error) && (
        <div className="final-reply">
          <h5>{turn.interrupted ? t("connectionInterrupted") : turn.error ? t("error") : t("final")}</h5>
          {turn.error || turn.response}
          {turn.replyEvidence?.mode && (
            <Code title={t("replyEvidence")} value={turn.replyEvidence} fold />
          )}
        </div>
      )}
    </div>
  );
}
