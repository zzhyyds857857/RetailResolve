import { useContext, useEffect, useRef, useState, type ReactNode } from "react";
import type { PendingAction, Turn } from "../model";
import { countKinds } from "../model";
import type { Scenario } from "../api";
import { LangContext, operationLabel, turnLabel, useT, type Lang } from "../i18n";
import { AgentReply } from "./AgentReply";

export function ChatPanel(props: {
  greeting: string; sessionLanguage: Lang | null; turns: Turn[]; live: boolean; busy: boolean; starting: boolean;
  scenarios: Scenario[]; scenario: Scenario | null; onScenario: (s: Scenario) => void;
  onSend: (text: string) => void; selected: number; onSelect: (n: number) => void;
  pending: PendingAction[]; replayBar?: ReactNode; pendingMessage?: string;
}) {
  const t = useT();
  const lang = useContext(LangContext);
  const [draft, setDraft] = useState("");
  const body = useRef<HTMLDivElement>(null);
  const lastTurn = props.turns[props.turns.length - 1];
  const follow = useRef(true);

  useEffect(() => {
    if (!props.turns.length) follow.current = true;
    if (body.current && follow.current) body.current.scrollTop = body.current.scrollHeight;
  }, [props.turns.length, lastTurn?.response, lastTurn?.error, lastTurn?.running, props.pendingMessage]);

  useEffect(() => {
    const viewport = body.current;
    const row = viewport?.querySelector('[data-turn="' + props.selected + '"]');
    if (viewport && row && props.selected !== lastTurn?.n) {
      viewport.scrollTop += row.getBoundingClientRect().top - viewport.getBoundingClientRect().top;
      follow.current = false;
    }
  }, [props.selected, lastTurn?.n]);

  const sent = new Set(props.turns.map((x) => x.message));
  const suggestions = props.live && props.scenario ? props.scenario.messages.filter((m) => !sent.has(m)) : [];
  const send = (text: string) => {
    if (!text.trim() || props.busy || props.starting) return;
    follow.current = true;
    props.onSend(text.trim());
    setDraft("");
  };

  return (
    <section className="col chat-panel" id="conversation" aria-labelledby="conversation-title">
      <div className="col-h">
        <span className="panel-icon chat-icon" aria-hidden="true">···</span>
        <div><h2 id="conversation-title">{t("conversation")}</h2><small>
          {props.scenario?.title[lang] ?? t("sandbox")}
          {props.sessionLanguage && " · " + t("sessionLanguage") + " " + t(props.sessionLanguage === "zh" ? "chinese" : "english")}
        </small></div>
        <span className="chip plain panel-meta">{t(props.live ? "live" : "replay")}</span>
      </div>
      <div className="col-b chat-log" ref={body} onScroll={(event) => {
        const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
        follow.current = scrollHeight - scrollTop - clientHeight < 48;
      }}>
        {props.scenario && (
          <div className="persona">
            <div className="avatar">{props.scenario.persona.name.split(" ").map((w) => w[0]).join("")}</div>
            <div><b>{props.scenario.persona.name}</b><p>{t("zip")} {props.scenario.persona.zip} · {props.scenario.persona.email}</p></div>
          </div>
        )}
        {props.greeting && <><p className="speaker">{t("agent")}</p><div className="msg bot">{props.greeting}</div></>}
        {props.live && !props.turns.length && !props.scenario && (
          <>
            <p className="start-hint">{t("startHint")}</p>
            <div className="scenarios">
              {props.scenarios.map((s) => (
                <button key={s.id} className="scenario" disabled={props.busy} onClick={() => props.onScenario(s)}>
                  <b>{s.title[lang]}</b><span>{s.persona.name}</span>
                </button>
              ))}
            </div>
          </>
        )}
        {props.turns.map((turn) => {
          const kinds = countKinds(turn);
          const failed = !turn.interrupted && (Boolean(turn.error) || turn.success === false);
          const mode = turn.replyEvidence?.mode;
          return (
            <div key={turn.n} className="chat-turn" data-turn={turn.n}>
              {turn.message && <><p className="speaker customer">{t("customer")}</p>
                <div className="msg user">{turn.message}</div></>}
              <p className="speaker">{t("agent")}{turn.primaryAgent ? " · " + turn.primaryAgent : ""}</p>
              {turn.running ? (
                <div className="msg bot typing" role="status" aria-label={t("thinking")}><i /><i /><i /></div>
              ) : (
                <div className={"msg bot" + (failed ? " error" : turn.interrupted ? " interrupted" : "") + (props.selected === turn.n ? " selected" : "")}>
                  <AgentReply text={turn.error || turn.response || ""} />
                  {turn.costStopReason && <p className="reply-status">{t("budgetStopped")} · {turn.costStopReason}</p>}
                  {turn.reservedCny != null && turn.reservedCny > 0 && <p className="reply-status">{t("localBudget")} · {t("unknownRecording")} CNY {turn.reservedCny.toFixed(6)}</p>}
                  <div className="meta">
                    <button type="button" className="chip turn-link" aria-pressed={props.selected === turn.n} title={t("trace")} onClick={() => props.onSelect(turn.n)}>{turnLabel(lang, turn.n)} ↗</button>
                    {kinds.model > 0 && <span className="chip model">{kinds.model} {t("legendModel")}</span>}
                    {kinds.tool > 0 && <span className="chip tool">{kinds.tool} {t("legendTool")}</span>}
                    {turn.changes.some((c) => c.group === "business") && <span className="chip write">{t("dbChanges")}</span>}
                    {(mode === "checked" || mode === "controlled") && (
                      <span className={"chip reply-evidence " + (mode === "checked" ? "write" : "wait")}>
                        {t(mode === "checked" ? "evidenceChecked" : "evidenceAdjusted")}
                      </span>
                    )}
                    {turn.operationOutcomes.includes("displayed") && <span className="chip wait">{t("awaitingConfirmation")}</span>}
                    {turn.operationOutcomes.includes("executed") && <span className="chip write">{t("eventExecuted")}</span>}
                    {turn.operationOutcomes.includes("withdrawn") && <span className="chip step">{t("withdrawn")}</span>}
                    {turn.operationOutcomes.includes("unknown") && <span className="chip wait">
                      {lang === "zh" ? "操作结果待核对" : "Operation outcome requires verification"}
                    </span>}
                    {failed && <span className="chip error">{t("executionFailed")}</span>}
                    {turn.interrupted && <span className="chip wait">{t("connectionInterrupted")}</span>}
                    {turn.cost != null && <span className="chip plain mono">¥{turn.cost.toFixed(6)}</span>}
                  </div>
                </div>
              )}
            </div>
          );
        })}
        {props.pendingMessage && (
          <>
            <p className="speaker customer">{t("customer")}</p>
            <div className="msg user">{props.pendingMessage}</div>
            <div className="msg bot typing" role="status" aria-label={t("thinking")}><i /><i /><i /></div>
          </>
        )}
        {props.starting && <div className="empty">{t("starting")}</div>}
      </div>
      {!props.busy && props.pending.length > 0 && (
        <aside className="confirm-card" aria-label={t("awaiting")}>
          <div className="confirm-heading"><span aria-hidden="true">!</span><h3>{t("awaiting")}</h3><b>{props.pending.length}</b></div>
          <ul>
            {props.pending.map((p) => (
              <li key={p.op_id}>
                <strong>{operationLabel(p.kind, t)}</strong>
                <span className="mono">{p.order_id || p.target_key}</span>
                <code title={t("operation")}>{p.op_id}</code>
                {typeof p.amount === "number" && <span className="mono">USD {p.amount.toFixed(2)}</span>}
                {p.display_text && <p className="confirm-preview">{p.display_text}</p>}
              </li>
            ))}
          </ul>
          {props.live && <p>{t("pendingHint")}</p>}
        </aside>
      )}
      {props.live ? (
        <>
          {suggestions.length > 0 && (
            <div className="suggest">
              {suggestions.map((m) => <button key={m} onClick={() => send(m)} disabled={props.busy}>{m}</button>)}
            </div>
          )}
          <form className="composer" onSubmit={(e) => { e.preventDefault(); send(draft); }}>
            <textarea aria-label={t("placeholder")} placeholder={t("placeholder")} value={draft} maxLength={4000}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  send(draft);
                }
              }} />
            <button type="submit" className="send" disabled={!draft.trim() || props.busy || props.starting}>{t("send")} <span aria-hidden="true">➤</span></button>
          </form>
        </>
      ) : props.replayBar}
    </section>
  );
}
