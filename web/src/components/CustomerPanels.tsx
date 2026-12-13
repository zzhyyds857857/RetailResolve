import { customerText, productName } from "../customerText";
import { useEffect, useRef, useState } from "react";
import { ArrowUp, ArrowDown, Check, CircleAlert, Clock3, Copy, CreditCard, History, Package, PackageSearch, PackageX, RotateCcw, Wrench, X } from "lucide-react";
import type { Room } from "../Customer";
import type { PendingAction } from "../model";
import { operationLabel, statusLabel, useT } from "../i18n";
import { AgentReply } from "./AgentReply";
import { GraphView } from "./GraphView";
import { TraceTree } from "./TraceTree";
import { DbPanel } from "./DbPanel";

export function Order({
  room,
  orders,
  current,
  pick,
  close,
}: {
  room: Room;
  orders: Record<string, any>;
  current: string;
  pick: (id: string) => void;
  close: () => void;
}) {
  const t = useT();
  const ops = Object.values(room.state.snapshot?.state.pending_actions || {}).filter(
    (x) => x.order_id === current,
  );
  return (
    <aside className="panel open">
      <div className="line">
        <h3>订单详情</h3>
        <button aria-label="关闭订单" onClick={close}>
          <X />
        </button>
      </div>
      <div className="order">
        <div className="row">
          <Package />
          <select aria-label="选择订单" value={current} onChange={(e) => pick(e.target.value)}>
            {Object.keys(orders).map((k) => (
              <option key={k} value={k}>{orders[k].items?.length ? productName(orders[k].items[0].name) + (orders[k].items.length > 1 ? " 等 · " : " · ") : ""}{k}</option>
            ))}
          </select>
        </div>
        <p>{statusLabel(orders[current].status, t)}</p>
      </div>
      {orders[current].currency === "CNY" && <small>人民币沙箱 · 支付与退款均为模拟记录</small>}
      {orders[current].items?.map((item: {name: string; price: number; options: Record<string,string>}, i: number) => (
        <div className="product-line" key={i}>
          <b>{productName(item.name)} × 1</b>
          <p className="sub">{Object.values(item.options).join(" · ")}</p>
          {typeof item.price === "number" && <span>{item.price.toFixed(2)} {orders[current].currency}</span>}
        </div>
      ))}
      <b>售后进度</b>
      {!ops.length && <p className="sub">本会话暂无相关售后操作</p>}
      {ops.map((op) => (
        <div className="row step" key={op.op_id}>
          <Clock3 />
          <div>
            {operationLabel(op.kind, t)}
            <p>{room.review && op.status === "displayed" ? "待核对" : opStatus(op.status)}</p>
          </div>
        </div>
      ))}
    </aside>
  );
}
function opStatus(status: string) {
  return (
    (
      {
        displayed: "待确认",
        consumed: "已提交",
        withdrawn: "已撤回",
        expired: "已过期",
        superseded: "已被新申请替代",
        cancelled: "已失效",
        unknown: "待核对",
      } as Record<string, string>
    )[status] || "请核对当前状态"
  );
}
function Preview({ op, room, send }: { op: PendingAction; room: Room; send: (s: string) => void }) {
  const t = useT(),
    [defer, hide] = useState(false);
  const ops = room.state.snapshot?.state.pending_actions || {},
    entry = ops[op.op_id];
  const active = entry?.status === "displayed" && !room.readonly && !room.review && !room.error;
  const only = Object.values(ops).filter((x) => x.status === "displayed").length === 1;
  const name = operationLabel(op.kind, t);
  const cancel = (op.kind === "cancel" ? op.display_text : undefined)?.match(
    /取消原因：([^\n]+)\n退款金额：[^\n，]+，([^\n]+)/,
  );
  const reason = cancel?.[1] === "ordered by mistake" ? "误下单" : cancel?.[1];
  return (
    <section className="card">
      <div className="line">
        <h3 className="row">
          <PackageX />
          {name}
        </h3>
        <span className={room.review || entry?.status === "displayed" || entry?.status === "unknown" ? "tag" : entry?.status === "consumed" ? "tag done" : "tag inactive"}>{room.review ? "待核对" : entry ? opStatus(entry.status) : "历史预览"}</span>
      </div>
      <div className="sep" />
      {op.order_id && (
        <div className="line detail">
          <span className="sub">订单编号</span>
          {op.order_id}
        </div>
      )}
      {cancel && (
        <>
          <div className="line detail">
            <span className="sub">取消原因</span>
            {reason}
          </div>
          <div className="line detail">
            <span className="sub">退款方式</span>
            {customerText(cancel[2])}
          </div>
        </>
      )}
      {op.amount_cents != null && op.currency && (
        <div className="line">
          <span className="sub">{op.kind === "cancel" ? "预计退款金额" : "预览金额"}</span>
          <div className="amount">
            {(op.amount_cents / 100).toFixed(2)} <small>{op.currency}</small>
          </div>
        </div>
      )}
      {cancel || !active ? (
        <details className="original">
          <summary>查看确认详情</summary>
          {customerText(op.display_text ?? "")}
        </details>
      ) : (
        <div className="original">{customerText(op.display_text ?? "")}</div>
      )}
      {active &&
        (!only ? (
          <small>当前有多项申请，请在对话中明确指定要处理的操作。</small>
        ) : defer ? (
          <button onClick={() => hide(false)}>继续核对</button>
        ) : (
          <>
            <div className="sep" />
            <small>请核对以上详情。退款登记不代表款项已到账。</small>
            <div className="row action">
              <button
                className="primary"
                disabled={room.busy}
                onClick={() =>
                  send(
                    op.kind === "cancel" && op.order_id
                      ? `确认取消订单 ${op.order_id}。`
                      : "确认，按这些办理。",
                  )
                }
              >
                确认{name}
              </button>
              <button className="outline" disabled={room.busy} onClick={() => hide(true)}>
                暂不处理
              </button>
              <button
                disabled={room.busy}
                onClick={() =>
                  send(
                    op.kind === "cancel" && op.order_id
                      ? `请撤回订单 ${op.order_id} 的取消申请。`
                      : op.kind === "return" && op.order_id
                        ? `请撤回退货 ${op.order_id}。`
                        : "请撤回刚才的待确认操作。",
                  )
                }
              >
                撤回申请
              </button>
            </div>
          </>
        ))}
    </section>
  );
}
export function Chat({
  room: r,
  lite,
  send,
  draft,
  show,
  refresh,
}: {
  room: Room;
  lite: boolean;
  send: (s: string) => void;
  draft: (s: string) => void;
  show: () => void;
  refresh: () => void;
}) {
  const scroll = useRef<HTMLDivElement>(null),
    input = useRef<HTMLTextAreaElement>(null),
    [up, lock] = useState(false),
    [copied, copy] = useState("");
  const turns = r.state.turns;
  const bottom = () => {
    const el = scroll.current;
    if (el) el.scrollTop = el.scrollHeight;
    lock(false);
  };
  useEffect(() => {
    if (!up) bottom();
  }, [turns, r.pending, r.progress]);
  const fill = (s: string) => {
    draft(s);
    input.current?.focus();
  };
  const blocked = r.review || r.readonly || r.loading;
  return (
    <div className="chat">
      {r.loading ? (
        <div className="welcome" role="status">
          正在读取会话…
        </div>
      ) : !turns.length && !r.busy && !blocked && !r.error ? (
        <div className="welcome">
          <svg viewBox="0 0 124 76" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round" aria-hidden="true">
            <ellipse cx="65" cy="66" rx="55" ry="6" stroke="none" fill="#f5eae2" />
            <path d="M12 24 44 10l34 13v31L45 68 12 54Z" fill="#f8f7f4" />
            <path d="m12 24 33 14 33-15M45 38v30" />
            <path d="m26 18 33 14v12l7-3V29L33 15Z" fill="#f5eae2" stroke="#ad6849" />
            <path d="m19 46 10 4" />
            <g transform="translate(66 17) rotate(7 23 24)">
              <path d="M5 26V20a18 18 0 0 1 36 0v6" strokeWidth="4" stroke="#ad6849" />
              <rect x="0" y="21" width="14" height="23" rx="6" fill="white" />
              <rect x="32" y="21" width="14" height="23" rx="6" fill="white" />
              <path d="M8 25v15m30-15v15" />
            </g>
          </svg>
          <h1>你好，今天需要什么帮助？</h1>
          <p>{lite ? "可查询订单、办理售后，或咨询无线耳机配对。当前未启用完整知识库。" : "耳机连不上、商品使用有疑问，或需要办理售后？"}</p>
          <div className="grid">
            {[
              [PackageSearch, "查询订单", "请帮我查询订单 "],
              [RotateCcw, "退货或换货", "我想申请退货或换货，订单号是 "],
              [CreditCard, "查询退款进度", "请帮我查询退款进度，订单号是 "],
              [Wrench, "商品使用与排障", "我在使用商品时遇到了以下问题："],
            ].map(([Icon, text, value]) => (
              <button className="outline" key={String(text)} onClick={() => fill(String(value))}>
                <Icon />
                {String(text)}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div
          className="messages"
          ref={scroll}
          onScroll={(e) => {
            const el = e.currentTarget;
            lock(el.scrollHeight - el.scrollTop - el.clientHeight > 65);
          }}
        >
          <div className="column">
            {turns.map((turn) => {
              const pub = r.history.find((x) => x.business_turn === turn.n),
                reply = pub?.reply || turn.response || "";
              let text = reply;
              for (const op of pub?.previews || [])
                if (op.display_text) text = text.replace(op.display_text, "").trim();
              text = customerText(text);
              return (
                <article key={turn.n}>
                  <div className="time">
                    {new Date(turn.startedAt * 1000).toLocaleString("zh-CN", {
                      month: "long",
                      day: "numeric",
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </div>
                  <div className="bubble">{turn.message}</div>
                  <div className="agent">
                    <img src="/logo.svg" alt="" />
                    <div className="reply">
                      <b>RetailResolve</b>
                      {turn.running ? (
                        turn.partial ? (
                          <>
                            <div style={{ whiteSpace: "pre-wrap" }}>{turn.partial}</div>
                            <small>正在生成 · 尚未正式发布</small>
                          </>
                        ) : <p role="status">{r.progress}</p>
                      ) : turn.error ? (
                        <p>{turn.interrupted ? "接收中断，请核对原请求。" : "本次处理未完成。"}</p>
                      ) : (
                        <AgentReply text={text} />
                      )}
                      {pub?.previews.map((op) => <Preview key={op.op_id} op={op} room={r} send={send} />)}
                      {reply && (
                        <div className="tools">
                          <button
                            aria-label="复制回复"
                            title="复制回复"
                            onClick={async () => {
                              try {
                                await navigator.clipboard.writeText(reply);
                                copy(reply);
                              } catch {
                                copy("failed");
                              }
                            }}
                          >
                            {copied === reply ? <Check /> : <Copy />}
                            {copied === "failed" ? "无法复制，请手动选择文字" : ""}
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                </article>
              );
            })}
            {r.pending && <div className="bubble">{r.pending}</div>}
            {r.busy && !turns.some((x) => x.running) && <p role="status">{r.progress}</p>}
          </div>
        </div>
      )}
      <footer>
        {up && (
          <button className="outline bottom" onClick={bottom}>
            <ArrowDown />
            返回底部
          </button>
        )}
        {r.review ? (
          <div className="row">
            <CircleAlert />
            本会话有未核实的结果，请勿重复提交。<button onClick={refresh}>重新核对</button>
          </div>
        ) : r.readonly ? (
          <p>
            {r.error || "只读历史会话"}
            {r.error && <button onClick={refresh}>重新读取</button>}
          </p>
        ) : (
          !r.loading && (
            <>
              {r.error && (
                <div role="alert">
                  {r.error}
                  <button onClick={r.run ? refresh : () => send(r.draft)}>
                    {r.run ? "查询原请求" : "重试"}
                  </button>
                </div>
              )}
              <div className="input">
                <textarea
                  ref={input}
                  rows={2}
                  maxLength={4000}
                  aria-label="输入消息"
                  placeholder={turns.length ? "输入你的问题…" : "例如：Wireless Earbuds 蓝牙连接失败怎么办？"}
                  value={r.draft}
                  onChange={(e) => draft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                      e.preventDefault();
                      send(r.draft);
                    }
                  }}
                />
                <div className="line">
                  <button
                    onClick={
                      Object.keys(r.state.snapshot?.business.orders || {}).length
                        ? show
                        : () => fill("请查询我的订单")
                    }
                  >
                    <Package />
                    我的订单
                  </button>
                  <button
                    aria-label="发送"
                    className="primary"
                    disabled={r.busy || !r.draft.trim()}
                    onClick={() => send(r.draft)}
                  >
                    <ArrowUp />
                  </button>
                </div>
              </div>
              <div className="hint">AI 客服 · 重要操作需你确认 · Shift + Enter 换行</div>
            </>
          )
        )}
      </footer>
    </div>
  );
}
export function Developer({ room }: { room: Room }) {
  const [n, pin] = useState(0),
    { state, run } = room;
  const turn = state.turns.find((t) => t.n === n) || state.turns.at(-1);
  return (
    <div className="dev">
      <div className="row">
        <a className="outline" href="?workbench" target="_blank" rel="noopener">
          <History />
          历史评测与原工作台
        </a>
        {run && <small>Run · {run}</small>}
      </div>
      <div className="row">
        {state.turns.map((t) => (
          <button key={t.n} className={turn === t ? "active" : ""} onClick={() => pin(t.n)}>
            第 {t.n} 轮
          </button>
        ))}
      </div>
      {state.session ? (
        <div className="evidence">
          <section className="col">
            <h2>LangGraph · {state.session.mode}</h2>
            <GraphView graph={state.session.graph} turn={turn} />
            <div className="col-b">
              {turn && Object.keys(turn.nodes).length ? (
                <TraceTree turn={turn} onJump={() => pin(turn.n)} />
              ) : (
                <p>仅实时回合提供节点轨迹，历史记录只含正式回复。</p>
              )}
            </div>
          </section>
          <DbPanel
            snapshot={state.snapshot}
            changes={turn?.changes || []}
            turns={[]}
            viewTurn={0}
            onViewTurn={() => {}}
            liveTurn={0}
            sessionId={state.session.id}
            projected={false}
            postgres
            flashSeq={state.turns.length}
          />
        </div>
      ) : (
        <p>选择客服会话查看授权业务证据，或打开历史回放查看完整演示。</p>
      )}
    </div>
  );
}
