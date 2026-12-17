import { customerText, formatOrderAddress, productName } from "../customerText";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, ArrowDown, BookOpen, Check, CircleAlert, Clock3, Copy, CreditCard, ExternalLink, History, MapPin, Package, PackageSearch, PackageX, RotateCcw, Search, Wrench, X } from "lucide-react";
import { api, type KnowledgeCatalog } from "../api";
import type { Room } from "../Customer";
import type { PendingAction } from "../model";
import { operationLabel, statusLabel, useT } from "../i18n";
import { AgentReply } from "./AgentReply";
import { GraphView } from "./GraphView";
import { TraceTree } from "./TraceTree";
import { DbPanel } from "./DbPanel";
import { UiSelect } from "./UiSelect";

interface OrderPayment {
  transaction_type: "payment" | "refund";
  amount: number;
  currency: string;
  method_label: string;
}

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
  const order = orders[current] || {};
  const currency = order.currency || "CNY";
  const items: Array<{ name: string; price: number; options: Record<string, string> }> = order.items || [];
  const total = typeof order.total === "number"
    ? order.total
    : items.reduce((sum, item) => sum + (typeof item.price === "number" ? item.price : 0), 0);
  const payments: OrderPayment[] = Array.isArray(order.payments) ? order.payments : [];
  const paidEntries = payments.filter((p) => p.transaction_type === "payment");
  const refundEntries = payments.filter((p) => p.transaction_type === "refund");
  const addressText = formatOrderAddress(order.address);
  const ops = Object.values(room.state.snapshot?.state.pending_actions || {}).filter(
    (x) => x.order_id === current,
  );
  return (
    <aside className="panel open">
      <div className="line">
        <h3>订单详情</h3>
        <button
          className="tip-btn"
          aria-label="关闭订单"
          data-tip="关闭订单"
          data-tip-pos="bottom-right"
          onClick={close}
        >
          <X />
        </button>
      </div>
      <div className="order">
        <div className="order-picker-row">
          <Package className="order-picker-icon" aria-hidden="true" />
          <UiSelect
            variant="order"
            ariaLabel="选择订单"
            value={current}
            onChange={pick}
            options={Object.keys(orders).map((k) => {
              const item = orders[k];
              const itemTitle = item.items?.length
                ? productName(item.items[0].name) + (item.items.length > 1 ? ` 等 ${item.items.length} 件` : "")
                : k;
              return {
                value: k,
                label: itemTitle,
                meta: `${k} · ${statusLabel(item.status, t)}`,
              };
            })}
          />
        </div>
        <div className="order-status-line">
          <span className="order-status-text">{statusLabel(order.status, t)}</span>
          <code className="order-id-chip">{current}</code>
        </div>
      </div>
      {currency === "CNY" && <small>人民币沙箱 · 支付与退款均为模拟记录</small>}

      <section className="order-section" aria-label="订单总计与支付方式">
        <div className="line order-kv">
          <span className="sub">订单总计</span>
          <b>{total.toFixed(2)} {currency}</b>
        </div>
        {paidEntries.length > 0 && (
          <div className="order-pay-list">
            {paidEntries.map((entry, idx) => (
              <div className="line order-kv" key={`pay-${idx}`}>
                <span className="sub">{paidEntries.length === 1 ? "支付方式" : `支付记录 #${idx + 1}`}</span>
                <span>{entry.method_label}{paidEntries.length > 1 ? ` · ${entry.amount.toFixed(2)} ${entry.currency}` : ""}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      {addressText && (
        <section className="order-section" aria-label="收货地址">
          <div className="order-heading">
            <MapPin />
            <b>收货地址</b>
          </div>
          <p className="order-address">{addressText}</p>
        </section>
      )}

      {items.map((item, i) => (
        <div className="product-line" key={i}>
          <b>{productName(item.name)} × 1</b>
          <p className="sub">{Object.values(item.options || {}).join(" · ")}</p>
          {typeof item.price === "number" && <span>{item.price.toFixed(2)} {currency}</span>}
        </div>
      ))}

      <section className="order-section" aria-label="本地退款登记明细">
        <b>本地退款登记</b>
        {refundEntries.length > 0 ? (
          <>
            {refundEntries.map((entry, idx) => (
              <div className="refund-row" key={`ref-${idx}`}>
                <div className="line">
                  <span>{entry.method_label}</span>
                  <b>{entry.amount.toFixed(2)} {entry.currency}</b>
                </div>
              </div>
            ))}
            <p className="refund-note">模拟登记，不代表银行或支付渠道已到账</p>
          </>
        ) : order.return_summary ? (
          <>
            <p className="sub">已提交退货申请（{order.return_summary.item_count} 件）· 原路/指定方式：{order.return_summary.method_label}</p>
            <p className="refund-note">申请已提交，尚未登记退款（模拟登记，不代表已到账）</p>
          </>
        ) : order.exchange_summary ? (
          <>
            <p className="sub">
              已提交换货申请 · 差价 {order.exchange_summary.price_difference >= 0 ? "+" : ""}
              {Number(order.exchange_summary.price_difference).toFixed(2)} {currency}（{order.exchange_summary.method_label}）
            </p>
            <p className="refund-note">模拟登记，不代表已结算或到账</p>
          </>
        ) : (
          <p className="sub">暂无本地退款登记</p>
        )}
      </section>

      <section className="order-section" aria-label="售后进度">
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
      </section>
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
    copyTimer = useRef<number | null>(null),
    [up, lock] = useState(false),
    [copyState, setCopyState] = useState<{ turn: number; status: "copied" | "failed" } | null>(null);
  const turns = r.state.turns;
  useEffect(
    () => () => {
      if (copyTimer.current != null) window.clearTimeout(copyTimer.current);
    },
    [],
  );
  const handleCopy = async (turnNo: number, content: string) => {
    if (copyTimer.current != null) window.clearTimeout(copyTimer.current);
    try {
      if (!navigator.clipboard?.writeText) throw new Error("clipboard unavailable");
      await navigator.clipboard.writeText(content);
      setCopyState({ turn: turnNo, status: "copied" });
    } catch {
      setCopyState({ turn: turnNo, status: "failed" });
    }
    copyTimer.current = window.setTimeout(() => {
      setCopyState((prev) => (prev?.turn === turnNo ? null : prev));
      copyTimer.current = null;
    }, 2200);
  };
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
                        ) : <p className="stage-status" role="status"><span className="stage-dot" aria-hidden="true" />{r.progress || "客服正在处理…"}</p>
                      ) : turn.error ? (
                        <p>{turn.interrupted ? "接收中断，请核对原请求。" : "本次处理未完成。"}</p>
                      ) : (
                        <AgentReply text={text} />
                      )}
                      {pub?.previews.map((op) => <Preview key={op.op_id} op={op} room={r} send={send} />)}
                      {reply && (() => {
                        const isCopied = copyState?.turn === turn.n && copyState.status === "copied";
                        const isFailed = copyState?.turn === turn.n && copyState.status === "failed";
                        const labelText = isCopied ? "已复制" : isFailed ? "无法复制，请手动选择" : "复制回复";
                        return (
                          <div className="tools">
                            <button
                              type="button"
                              className={
                                "tip-btn copy-btn" +
                                (isCopied ? " is-copied" : "") +
                                (isFailed ? " is-failed" : "")
                              }
                              aria-label={labelText}
                              data-tip={isCopied || isFailed ? undefined : "复制回复"}
                              data-tip-pos="top"
                              onClick={() => void handleCopy(turn.n, reply)}
                            >
                              {isCopied ? <Check /> : <Copy />}
                              {isCopied && <span className="copy-label">已复制</span>}
                              {isFailed && <span className="copy-label">无法复制，请手动选择文字</span>}
                            </button>
                          </div>
                        );
                      })()}
                    </div>
                  </div>
                </article>
              );
            })}
            {r.pending && <div className="bubble">{r.pending}</div>}
            {r.busy && !turns.some((x) => x.running) && (
              <p className="stage-status" role="status"><span className="stage-dot" aria-hidden="true" />{r.progress || "客服正在处理…"}</p>
            )}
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
                    className="primary tip-btn"
                    data-tip="发送 (Enter)"
                    data-tip-pos="top-right"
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
function KnowledgeViewer({
  catalog,
  loading,
  error,
}: {
  catalog: KnowledgeCatalog | null;
  loading: boolean;
  error: string;
}) {
  const [model, setModel] = useState("");
  const [issue, setIssue] = useState("");
  const [query, setQuery] = useState("");

  const issues = useMemo(() => {
    if (!catalog) return [];
    const scoped = model ? catalog.items.filter((x) => x.model === model) : catalog.items;
    return Array.from(new Set(scoped.map((x) => x.issue)));
  }, [catalog, model]);

  useEffect(() => {
    if (issue && !issues.includes(issue)) setIssue("");
  }, [issue, issues]);

  const filtered = useMemo(() => {
    if (!catalog) return [];
    const needle = query.trim().toLowerCase();
    return catalog.items.filter((item) => {
      if (model && item.model !== model) return false;
      if (issue && item.issue !== issue) return false;
      if (!needle) return true;
      return (
        item.evidence_id.toLowerCase().includes(needle) ||
        item.model.toLowerCase().includes(needle) ||
        item.issue.toLowerCase().includes(needle) ||
        item.title.toLowerCase().includes(needle) ||
        item.content.toLowerCase().includes(needle)
      );
    });
  }, [catalog, model, issue, query]);

  if (loading) return <p role="status">正在加载公开知识库…</p>;
  if (error) return <p role="alert">读取知识库失败：{error}</p>;
  if (!catalog) return null;

  return (
    <section className="kb-panel" aria-label={`${catalog.corpus_id} 只读知识库`}>
      <div className="kb-banner">
        <BookOpen />
        <span>
          只读浏览 · <b>{catalog.corpus_id}</b> 公开排障摘要（共 {catalog.total} 条），仅开发者工作台可见，不提供上传或编辑。
        </span>
      </div>
      <div className="kb-filters">
        <UiSelect
          className="kb-select"
          ariaLabel="按型号筛选"
          value={model}
          onChange={setModel}
          options={[
            { value: "", label: `全部型号（${catalog.models.length}）` },
            ...catalog.models.map((m) => ({ value: m, label: m })),
          ]}
        />
        <UiSelect
          className="kb-select"
          ariaLabel="按故障类筛选"
          value={issue}
          onChange={setIssue}
          options={[
            { value: "", label: "全部故障类" },
            ...issues.map((item) => ({ value: item, label: item })),
          ]}
        />
        <label className="kb-search">
          <Search />
          <input
            aria-label="按证据 ID 或关键词筛选"
            placeholder={`搜索 ${catalog.corpus_id} 证据 ID 或关键词…`}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <small>显示 {filtered.length} / {catalog.total} 条</small>
      </div>
      {!filtered.length ? (
        <p className="sub">没有匹配的公开知识条目。</p>
      ) : (
        <div className="kb-list">
          {filtered.map((item) => (
            <article className="kb-card" key={item.evidence_id}>
              <div className="line kb-meta">
                <code className="kb-id">{item.evidence_id}</code>
                <span className="sub">{item.brand} · {item.model} · {item.category} / {item.issue}</span>
              </div>
              <p className="kb-content">{item.content}</p>
              {item.source_refs.length > 0 && (
                <div className="kb-refs">
                  {item.source_refs.map((ref, idx) => (
                    <a key={idx} href={ref.path} target="_blank" rel="noopener noreferrer">
                      <ExternalLink />
                      {ref.locator || ref.path}（核对日期 {ref.accessed}）
                    </a>
                  ))}
                </div>
              )}
            </article>
          ))}
        </div>
      )}
    </section>
  );
}

export function Developer({ room }: { room: Room }) {
  const [n, pin] = useState(0),
    [view, setView] = useState<"evidence" | "knowledge">("evidence"),
    [catalog, setCatalog] = useState<KnowledgeCatalog | null>(null),
    [kbLoading, setKbLoading] = useState(true),
    [kbError, setKbError] = useState(""),
    { state, run } = room;

  useEffect(() => {
    const controller = new AbortController();
    setKbLoading(true);
    setKbError("");
    api
      .knowledge(controller.signal)
      .then((res) => {
        setCatalog(res);
        setKbLoading(false);
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setKbError(err instanceof Error ? err.message : "无法读取知识库");
          setKbLoading(false);
        }
      });
    return () => controller.abort();
  }, []);

  const turn = state.turns.find((t) => t.n === n) || state.turns.at(-1);
  return (
    <div className="dev">
      <div className="row dev-tabs">
        <button className={view === "evidence" ? "active" : "outline"} onClick={() => setView("evidence")}>
          执行证据
        </button>
        <button className={view === "knowledge" ? "active" : "outline"} onClick={() => setView("knowledge")}>
          <BookOpen />
          {catalog ? `知识库（${catalog.corpus_id} · ${catalog.total}）` : "知识库"}
        </button>
        <a className="outline" href="?workbench" target="_blank" rel="noopener">
          <History />
          历史评测与原工作台
        </a>
        {run && <small>Run · {run}</small>}
      </div>
      {view === "knowledge" ? (
        <KnowledgeViewer catalog={catalog} loading={kbLoading} error={kbError} />
      ) : (
        <>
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
        </>
      )}
    </div>
  );
}
