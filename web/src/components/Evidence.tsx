import { operationLabel, statusLabel, type Key, type Translate, useT } from "../i18n";
import type { Snapshot } from "../model";

interface Goal {
  id: string;
  kind: string;
  order_id?: string | null;
  summary?: string;
  status: string;
}

interface OperationEvent {
  event_id: number;
  event_type: string;
  order_id?: string | null;
  op_id?: string | null;
  payload?: { reason?: string };
}

export function RequestPlan({ snapshot, projected }: { snapshot: Snapshot | null; projected?: boolean }) {
  const t = useT();
  const plan = snapshot?.state?.request_plan?.plan?.payload;
  const goals: Goal[] = plan?.goals ?? [];
  const unmatched = new Set<string>(
    (plan?.unmatched_operations ?? []).flatMap((record: { candidate_ids: string[] }) => record.candidate_ids),
  );
  return (
    <section className="request-plan" aria-labelledby="request-plan-title">
      <div className="evidence-heading">
        <h3 id="request-plan-title">{t("requestPlan")}</h3><span>{goals.length}</span>
      </div>
      {goals.length === 0 ? <p className="subtle">{t(projected && !plan ? "unknownRecording" : "noRequests")}</p> : (
        <ul className="goal-list">
          {goals.map((goal) => (
            <li key={goal.id} className="goal">
              <div>
                <strong>{operationLabel(goal.kind, t)}</strong>
                {goal.summary && <p>{goal.summary}</p>}
                <small><span className="mono">{goal.order_id || t("unlinked")}</span> · <code>{goal.id}</code></small>
              </div>
              <span className={"pill " + goal.status}>
                {unmatched.has(goal.id) ? t("orderMatchUnverified") : statusLabel(goal.status, t)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

const eventStages: Record<string, Key> = {
  executed: "eventExecuted", prepared: "eventPrepared", displayed: "eventDisplayed", cancelled: "cancelled",
};

function describe(event: OperationEvent, t: Translate) {
  const type = event.event_type;
  if (type === "identity_bound") return t("eventIdentity");
  if (type === "handoff_requested") return t("eventHandoff");
  if (type === "return_requested") return operationLabel("return", t) + " · " + t("toolRecorded");
  const cut = type.lastIndexOf("_");
  const stage = eventStages[type.slice(cut + 1)];
  if (!stage || cut < 0) return type.replace(/_/g, " ");
  const action = operationLabel(type.slice(0, cut), t);
  const label = stage === "cancelled" && event.payload?.reason === "user_withdrawal" ? "eventWithdrawn" : stage;
  return action + " " + t(label);
}

export function OperationEvents({ snapshot, onShowAll }: { snapshot: Snapshot | null; onShowAll: () => void }) {
  const t = useT();
  const events = (Object.values(snapshot?.state?.retail_events ?? {}) as OperationEvent[])
    .sort((a, b) => b.event_id - a.event_id);
  if (!events.length) return null;
  return (
    <section className="operation-events" aria-labelledby="operation-events-title">
      <div className="evidence-heading">
        <h3 id="operation-events-title">{t("operationEvents")}</h3>
        <button type="button" className="text-button" onClick={onShowAll}>{t("showMore")}</button>
      </div>
      <ul className="event-list">
        {events.slice(0, 3).map((event) => (
          <li key={event.event_id} data-event={event.event_type}>
            <strong>{describe(event, t)}</strong>
            <code>{[event.order_id, event.op_id].filter(Boolean).join(" · ")}</code>
          </li>
        ))}
      </ul>
    </section>
  );
}
