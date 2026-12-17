import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  Archive,
  ArrowUp,
  ArchiveRestore,
  LogOut,
  Menu,
  MessageSquare,
  PanelRight,
  Plus,
  ShieldCheck,
  Workflow,
  X,
} from "lucide-react";
import { api, ApiError, type StoredSession } from "./api";
import { emptyState, reducer, type PublishedTurn, type State } from "./model";
import { progressLabelForEvent } from "./customerText";
import { Chat, Developer, Order } from "./components/CustomerPanels";
import { LangContext } from "./i18n";
import "./customer.css";

type Account = Awaited<ReturnType<typeof api.currentAccount>>;
type Profile = Awaited<ReturnType<typeof api.profiles>>;
export type Room = {
  state: State;
  history: PublishedTurn[];
  draft: string;
  busy?: boolean;
  loading?: boolean;
  review?: boolean;
  error?: string;
  pending?: string;
  run?: string;
  progress?: string;
  readonly?: boolean;
};
const fresh = (): Room => ({ state: emptyState, history: [], draft: "" });
const brand = (
  <div className="brand">
    <img src="/logo.svg" alt="" />
    RetailResolve
  </div>
);
const sandbox = (
  <span className="sandbox">
    <ShieldCheck />
    合成数据沙箱
  </span>
);
const runSlot = (id: string) => "rr.run." + id;
function title(r?: Room) {
  const op = r?.history.flatMap((h) => h.previews).at(-1);
  if (op?.order_id && op.kind === "cancel") return "取消订单 " + op.order_id;
  return r?.busy ? "正在处理咨询" : undefined;
}
const day = (time: number | null) => {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return (time || 0) >= +today ? "今天" : (time || 0) >= +today - 86400000 ? "昨天" : "更早";
};
function errorText(e: unknown) {
  if (e instanceof ApiError) {
    if (e.status === 429) return "当前处理中的请求较多，请稍后重试。";
    if (e.detail === "SESSION_BUSY") return "此会话仍在处理中，请稍后刷新。";
    if (e.status === 404) return "无法访问此会话。";
    if (e.status === 409) return "会话状态已变化，请重新核对。";
  }
  return "连接中断，结果尚未核实。请恢复原请求。";
}
function clearLocal() {
  Object.keys(sessionStorage)
    .filter((k) => k.startsWith("rr.") || k.startsWith("turn:"))
    .forEach((k) => sessionStorage.removeItem(k));
}
export default function Customer({ profile }: { profile: Profile }) {
  const [account, set] = useState<Account | null>(),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  useEffect(() => {
    let active = true;
    api
      .currentAccount()
      .then((a) => {
        if (active) set(a);
      })
      .catch(() => {
        if (active) set(null);
      });
    return () => {
      active = false;
    };
  }, []);
  function expire() {
    clearLocal();
    set(null);
  }
  async function login(ev: FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    if (busy) return;
    wait(true);
    fail("");
    const data = new FormData(ev.currentTarget);
    try {
      set(await api.login(String(data.get("account")).trim(), String(data.get("password"))));
    } catch {
      fail("登录失败，请检查账号、密码和网络连接。");
    } finally {
      wait(false);
    }
  }
  if (account === undefined)
    return (
      <div className="cx">
        <div className="login">{brand}</div>
      </div>
    );
  if (!account)
    return (
      <div className="cx">
        <div className="login">
          <form className="box" onSubmit={login}>
            {brand}
            <h1>登录客服中心</h1>
            <p className="sub">查询订单、处理售后，或继续上次的对话。</p>
            <label>
              账号
              <input name="account" autoComplete="username" placeholder="输入沙箱账号" required />
            </label>
            <label>
              密码
              <input
                name="password"
                type="password"
                autoComplete="current-password"
                placeholder="输入密码"
                required
              />
            </label>
            {error && <p role="alert">{error}</p>}
            <button className="primary" disabled={busy}>
              {busy ? "登录中…" : "登录"}
              <ArrowUp style={{ transform: "rotate(90deg)" }} />
            </button>
            <div className="sandbox">
              <ShieldCheck />
              合成数据沙箱 · 操作不会影响真实订单
            </div>
          </form>
        </div>
      </div>
    );
  return (
    <LangContext.Provider value="zh">
      <Workspace key={account.account_id} account={account} profile={profile} expire={expire} />
    </LangContext.Provider>
  );
}

function Workspace({ account, profile, expire }: { account: Account; profile: Profile; expire: () => void }) {
  const [rows, list] = useState<StoredSession[]>([]),
    [rooms, render] = useState<Record<string, Room>>({ "": fresh() }),
    [id, select] = useState("");
  const data = useRef(rooms),
    alive = useRef(true),
    selection = useRef(""),
    generation = useRef(0);
  const [archived, showArchived] = useState(false),
    [menu, showMenu] = useState(false),
    [panel, showPanel] = useState(false),
    [tech, inspect] = useState(false),
    [notice, notify] = useState(""),
    [leaving, leave] = useState(false);
  const r = rooms[id] || fresh(),
    row = rows.find((x) => x.id === id);
  function patch(key: string, change: Partial<Room>) {
    if (!alive.current) return;
    data.current = { ...data.current, [key]: { ...(data.current[key] || fresh()), ...change } };
    render(data.current);
  }
  function problem(e: unknown) {
    if (!alive.current) return;
    if (e instanceof ApiError && e.status === 401) expire();
    else notify(errorText(e));
  }
  function choose(key: string) {
    selection.current = key;
    select(key);
    sessionStorage.setItem("rr.active", key);
    showMenu(false);
    inspect(false);
    showPanel(false);
    setSelected("");
    notify("");
  }
  async function refresh() {
    const seq = ++generation.current;
    // The registry verifies the full list again at delivery. A concurrent
    // admission can invalidate that read. Only repeat this read-only request.
    const items = await api.sessions().catch((e) => {
      if (e instanceof ApiError && e.status === 404) return api.sessions();
      throw e;
    });
    if (alive.current && seq === generation.current) list(items);
    return items;
  }
  useEffect(() => {
    alive.current = true;
    let mounted = true;
    refresh()
      .then((items) => {
        if (!mounted) return;
        const selected = items.find((x) => x.id === sessionStorage.getItem("rr.active"));
        if (selected && !selection.current) {
          showArchived(!!selected.archived);
          open(selected);
        }
        for (const item of items)
          if (item !== selected && sessionStorage.getItem(runSlot(item.id))) open(item, false);
      })
      .catch(problem);
    const check = () =>
      api
        .currentAccount()
        .then((a) => {
          if (mounted && a.account_id !== account.account_id) expire();
        })
        .catch((e) => {
          if (mounted && e instanceof ApiError && e.status === 401) expire();
        });
    const narrow = matchMedia("(max-width: 1100px)");
    const adapt = () => {
      showPanel(false);
      showMenu(false);
    };
    narrow.addEventListener("change", adapt);
    window.addEventListener("focus", check);
    return () => {
      narrow.removeEventListener("change", adapt);
      mounted = false;
      alive.current = false;
      window.removeEventListener("focus", check);
    };
  }, []);
  async function open(item: StoredSession, focus = true) {
    const key = item.id;
    if (focus) choose(key);
    if (data.current[key]?.busy || data.current[key]?.loading) return;
    const run = sessionStorage.getItem(runSlot(key)) || undefined;
    patch(key, {
      loading: true,
      error: "",
      readonly: item.archived || item.state === "legacy_readonly",
      run: run || data.current[key]?.run,
    });
    try {
      if (run) {
        const result = await api.run(key, run);
        if (result.status === "running") {
          patch(key, { loading: false, busy: true, progress: "客服正在处理，请稍候" });
          window.setTimeout(() => {
            if (alive.current) {
              patch(key, { busy: false });
              void open(item, false);
            }
          }, 1800);
          return;
        }
        if (!alive.current) return;
        sessionStorage.removeItem(runSlot(key));
        if (result.status === "completed") {
          api.clearRun(key, run);
          patch(key, { draft: "" });
        }
        item = { ...item, state: result.status === "completed" ? "ready" : "review_required" };
      }
      const [history, snapshot, graph] = await Promise.all([
        api.history(key),
        item.archived ? null : api.search(key, ""),
        api.graph(item.mode),
      ]);
      if (!alive.current) return;
      const prev = data.current[key].state;
      const state = reducer(emptyState, { type: "session", session: { ...item, graph }, history, snapshot });
      state.turns = state.turns.map(
        (t) =>
          prev.turns.find((x) => x.n === t.n && !x.interrupted && !x.running && x.response === t.response) ||
          t,
      );
      if (selection.current === key && innerWidth > 1100 && history.some((h) => h.previews.length))
        showPanel(true);
      const current =
        item.state === "review_required" && !run ? (await refresh()).find((x) => x.id === key) : item;
      patch(key, {
        state,
        history,
        loading: false,
        review: current?.state === "review_required",
        pending: undefined,
      });
    } catch (e) {
      patch(key, { loading: false, readonly: true, state: emptyState, history: [], error: errorText(e) });
      problem(e);
    }
  }
  async function send(message: string) {
    let key = id;
    const text = message.trim(),
      room = data.current[key];
    if (!room) return;
    if (room.error && room.run && row) {
      await open(row);
      return;
    }
    if (!text || room.busy || room.review || room.readonly || room.loading || leaving) return;
    patch(key, { busy: true, draft: "", pending: text, error: "", run: undefined, progress: "正在提交请求…" });
    try {
      if (!key) {
        const s = await api.createSession(profile.mode, "zh", profile.profile);
        if (!alive.current) return;
        key = s.id;
        patch(key, { ...data.current[""], state: { ...emptyState, session: s, snapshot: s.snapshot } });
        patch("", freshReset());
        if (selection.current === "") choose(key);
        await refresh().catch(problem);
      }
      if (!alive.current) return;
      await api.streamTurn(
        key,
        text,
        (event) => {
          if (!alive.current) return;
          const current = data.current[key];
          if (event.type === "turn_start") event = { ...event, message: text };
          const state = reducer(current.state, { type: "event", event });
          const pub = event.published_turn;
          if (pub && selection.current === key && innerWidth > 1100 && pub.previews.length) showPanel(true);
          const history = pub
            ? [...current.history.filter((x) => x.business_turn !== pub.business_turn), pub].sort(
                (a, b) => a.business_turn - b.business_turn,
              )
            : current.history;
          const nextProgress = progressLabelForEvent(event);
          patch(key, {
            state,
            history,
            progress: nextProgress || current.progress,
            pending: event.type === "turn_start" || pub ? undefined : current.pending,
            review: current.review || event.review_required || event.error === "review_required",
          });
        },
        (run) => {
          if (alive.current) {
            sessionStorage.setItem(runSlot(key), run);
            patch(key, { run });
          }
        },
      );
      if (!alive.current) return;
      const snapshot = await api.search(key, "");
      sessionStorage.removeItem(runSlot(key));
      if (
        selection.current === key &&
        innerWidth > 1100 &&
        Object.keys(snapshot.business.orders || {}).some((k) => text.includes(k))
      )
        showPanel(true);
      patch(key, { state: { ...data.current[key].state, snapshot }, pending: undefined });
    } catch (e) {
      const current = data.current[key];
      const review = String(e).includes("SESSION_REVIEW_REQUIRED");
      patch(key, {
        state: reducer(current.state, { type: "interrupted", error: "连接中断" }),
        draft: current.draft || text,
        pending: undefined,
        review: current.review || review,
        error: review ? "" : errorText(e),
      });
      if (e instanceof ApiError && e.status === 401) expire();
    } finally {
      patch(key, { busy: false });
      if (alive.current) void refresh().catch(problem);
    }
  }
  function freshReset() {
    return { ...fresh(), busy: false, pending: undefined, error: "", review: false };
  }
  async function logout() {
    leave(true);
    try {
      await api.logout();
      expire();
    } catch {
      notify("未能确认退出，请重试。");
      leave(false);
    }
  }
  async function archive() {
    if (!confirm("归档后只能查看历史，无法继续发送消息。确认归档？")) return;
    patch(id, { loading: true });
    try {
      await api.archiveSession(id);
      patch(id, { readonly: true });
      await refresh();
      if (selection.current === id) choose("");
    } catch (e) {
      problem(e);
    } finally {
      patch(id, { loading: false });
    }
  }
  const orders = r.state.snapshot?.business.orders || {};
  const order = [...r.history]
    .reverse()
    .map((h) => Object.keys(orders).find((k) => h.user_text.includes(k) || h.reply.includes(k)))
    .find(Boolean);
  const [selected, setSelected] = useState("");
  const orderKey = Object.hasOwn(orders, selected) ? selected : order || Object.keys(orders)[0];
  const filtered = rows.filter((x) => !!x.archived === archived);
  return (
    <div
      className="cx"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          showMenu(false);
          showPanel(false);
          inspect(false);
        }
      }}
    >
      <div className="shell">
        {menu && <button aria-label="关闭导航" className="veil" onClick={() => showMenu(false)} />}
        <aside className={"side " + (menu ? "open" : "")}>
          <div className="line">
            {brand}
            <button className="mobile" aria-label="收起" onClick={() => showMenu(false)}>
              <X />
            </button>
          </div>
          <button
            className="primary"
            disabled={!id && r.busy}
            onClick={() => {
              choose("");
              showArchived(false);
              setSelected("");
            }}
          >
            <Plus />
            新建会话
          </button>
          <nav>
            {["今天", "昨天", "更早"].map((group) => {
              const items = filtered.filter((x) => day(x.updated_at) === group);
              return items.length ? (
                <section key={group}>
                  <label>{group}</label>
                  {items.map((x) => {
                    const a = rooms[x.id],
                      pending = !x.archived && x.state === "ready" && (x.waiting_confirmation ?? Object.values(a?.state.snapshot?.state.pending_actions || {}).some(
                        (op) => op.status === "displayed",
                      ));
                    const status = a?.busy
                      ? "处理中"
                      : a?.review || x.state === "review_required"
                        ? "待核对"
                        : pending
                          ? "待确认"
                          : "";
                    return (
                      <button
                        key={x.id}
                        className={id === x.id ? "active" : ""}
                        aria-current={id === x.id ? "page" : undefined}
                        onClick={() => open(x)}
                      >
                        <MessageSquare />
                        <span>
                          {x.title || title(a) ||
                            "会话 " +
                              new Date(x.updated_at || 0).toLocaleString("zh-CN", {
                                month: "numeric",
                                day: "numeric",
                                hour: "2-digit",
                                minute: "2-digit",
                                second: "2-digit",
                              })}
                        </span>
                        {status ? <small>{status}</small> : x.title && x.updated_at ? (
                          <small>{new Date(x.updated_at).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })}</small>
                        ) : null}
                      </button>
                    );
                  })}
                </section>
              ) : null;
            })}
            {!filtered.length && <p className="sub">{archived ? "没有已归档会话" : "还没有历史会话"}</p>}
          </nav>
          <div className="foot">
            <button onClick={() => showArchived(!archived)}>
              {archived ? <ArchiveRestore /> : <Archive />}
              {archived ? "返回最近会话" : "已归档会话"}
            </button>
            <button
              onClick={() => {
                inspect(true);
                showMenu(false);
              }}
            >
              <Workflow />
              开发者工作台
            </button>
            <div className="row user">
              <div className="avatar">{account.account_id[0].toUpperCase()}</div>
              <div>
                沙箱账号
                <br />
                <small>{account.account_id.slice(0, 8)}</small>
              </div>
              <button
                className="tip-btn"
                aria-label="退出登录"
                data-tip="退出登录"
                data-tip-pos="top-right"
                onClick={logout}
                disabled={leaving}
              >
                <LogOut />
              </button>
            </div>
          </div>
        </aside>
        <main>
          <header>
            <div className="row">
              <button className="mobile" aria-label="会话列表" onClick={() => showMenu(true)}>
                <Menu />
              </button>
              <b>{tech ? "开发者工作台" : row?.title || title(r) || (id ? "客服会话" : "新会话")}</b>
            </div>
            <div className="row">
              <div className="desktop">{sandbox}</div>
              {tech ? (
                <button onClick={() => inspect(false)}>返回对话</button>
              ) : (
                <>
                  {!!Object.keys(orders).length && (
                    <button className="outline" onClick={() => showPanel(!panel)}>
                      <PanelRight />
                      订单详情
                    </button>
                  )}
                  {id && !r.readonly && (
                    <button
                      className="tip-btn"
                      aria-label="归档会话"
                      data-tip="归档会话"
                      data-tip-pos="bottom-right"
                      disabled={r.busy || r.loading}
                      onClick={archive}
                    >
                      <Archive />
                    </button>
                  )}
                </>
              )}
            </div>
          </header>
          {notice && (
            <div role="alert">
              {notice}
              <button aria-label="关闭提示" onClick={() => notify("")}>
                <X />
              </button>
            </div>
          )}
          {tech ? (
            <Developer key={id} room={r} />
          ) : (
            <div className="content">
              <Chat
                key={"chat-" + id}
                room={r}
                lite={profile.profile === "lite"}
                send={send}
                draft={(draft) => patch(id, { draft })}
                refresh={() => row && open(row)}
                show={() => showPanel(true)}
              />
              {panel && orderKey && (
                <button className="order-veil" aria-label="返回会话" onClick={() => showPanel(false)} />
              )}
              {panel && orderKey && (
                <Order
                  key={"order-" + id}
                  room={r}
                  orders={orders}
                  current={orderKey}
                  pick={setSelected}
                  close={() => showPanel(false)}
                />
              )}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
