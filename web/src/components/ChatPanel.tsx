import { useContext, useEffect, useRef, useState, type ReactNode } from "react";
import type { PendingAction, Turn } from "../model";
import { countKinds } from "../model";
import type { Scenario } from "../api";
import { LangContext, operationLabel, turnLabel, useT, type Lang } from "../i18n";

/** 打字机效果：新到达的回复逐字显示；回放或历史消息直接完整显示。 */
function Reveal({ text, animate }: { text: string; animate: boolean }) {
  const [shown, setShown] = useState(animate ? 0 : text.length);
  useEffect(() => {
    if (!animate) { setShown(text.length); return; }
    setShown(0);
    const step = Math.max(2, Math.round(text.length / 120));
    const timer = setInterval(() => setShown((n) => {
      if (n + step >= text.length) { clearInterval(timer); return text.length; }
      return n + step;
    }), 16);
    return () => clearInterval(timer);
  }, [text, animate]);
  return <span className={shown < text.length ? "caret-blink" : ""}>{text.slice(0, shown)}</span>;
}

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
  const [animated, setAnimated] = useState<Set<number>>(new Set());

  useEffect(() => {
    body.current?.scrollTo({ top: body.current.scrollHeight, behavior: "smooth" });
  }, [props.turns.length, lastTurn?.response, lastTurn?.running]);

  // 只对刚完成的那一轮做打字效果。
  useEffect(() => {
    if (lastTurn && !lastTurn.running && lastTurn.response && !animated.has(lastTurn.n)) {
      setAnimated((s) => new Set(s).add(lastTurn.n));
    }
  }, [lastTurn?.running]); // eslint-disable-line

  const sent = new Set(props.turns.map((x) => x.message));
  const suggestions = props.live && props.scenario ? props.scenario.messages.filter((m) => !sent.has(m)) : [];
  const send = (text: string) => {
    if (!text.trim() || props.busy || props.starting) return;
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
      <div className="col-b chat-log" ref={body}>
        {props.scenario && (
          <div className="persona">
            <div className="avatar">{props.scenario.persona.name.split(" ").map((w) => w[0]).join("")}</div>
            <div><b>{props.scenario.persona.name}</b><p>{t("zip")} {props.scenario.persona.zip} · {props.scenario.persona.email}</p></div>
          </div>
        )}
        <p className="speaker">{t("agent")}</p>
        <div className="msg bot">{props.greeting}</div>
        {props.live && !props.turns.length && !props.scenario && (
          <>
            <p className="start-hint">{t("startHint")}</p>
            <div className="scenarios">
              {props.scenarios.map((s) => (
                <button key={s.id} className="scenario" onClick={() => props.onScenario(s)}>
                  <b>{s.title[lang]}</b><span>{s.persona.name}</span>
                </button>
              ))}
            </div>
          </>
        )}
        {props.turns.map((turn) => {
          const kinds = countKinds(turn);
          const isLast = turn.n === lastTurn?.n;
          const mode = turn.replyEvidence?.mode;
          return (
            <div key={turn.n} className="chat-turn">
              <p className="speaker customer">{t("customer")}</p>
              <div className="msg user">{turn.message}</div>
              <p className="speaker">{t("agent")}</p>
              {turn.running ? (
                <div className="msg bot typing" role="status" aria-label={t("thinking")}><i /><i /><i /></div>
              ) : (
                <div className={"msg bot" + (turn.error ? " error" : "") + (props.selected === turn.n ? " selected" : "")}>
                  {turn.error ? t("error") + ": " + turn.error : <Reveal text={turn.response || ""} animate={isLast && animated.has(turn.n) && props.live && !props.pending.length} />}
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
                    {turn.cost != null && <span className="chip plain mono">¥{turn.cost.toFixed(4)}</span>}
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
          <div className="composer">
            <textarea aria-label={t("placeholder")} placeholder={t("placeholder")} value={draft} onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(draft); } }} />
            <button className="send" disabled={!draft.trim() || props.busy || props.starting} onClick={() => send(draft)}>{t("send")} <span aria-hidden="true">↑</span></button>
          </div>
        </>
      ) : props.replayBar}
    </section>
  );
}
