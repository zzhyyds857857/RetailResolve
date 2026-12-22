import Customer from "./Customer";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { ApiError, api, type ReplayItem, type Scenario, type StoredSession } from "./api";
import { LangContext, type Lang, turnLabel, useT } from "./i18n";
import { countKinds, emptyState, pendingActions, reducer, type GraphSpec, type LiveEvent, type PendingAction } from "./model";
import { ChatPanel } from "./components/ChatPanel";
import { DbPanel } from "./components/DbPanel";
import { GraphView } from "./components/GraphView";
import { TraceTree } from "./components/TraceTree";
import { UiSelect } from "./components/UiSelect";

type Source = "live" | "replay";

const REAL_ZH_REPLAY = "07-p5c-s12-multi";
const HISTORICAL_ZH_REPLAY = "06-real-cancel-order-zh";
const POLICY_REPLAY = "08-p5c-h09-policy";
const V120_R1_REPLAY = "09-v120-r1-airpods-return";
const V120_K4_REPLAY = "10-v120-k4-hybrid-rag";
const V180_C16_REPLAY = "11-v180-c16-homepod-return";
const V180_C18_REPLAY = "12-v180-c18-ax55-hybrid-rag";
const SCRIPTED_ZH_REPLAY = "00-cancel-order-zh";
const replayKeyOf = (recording: ReplayItem) => `${recording.source}/${recording.name}`;
const isRealChineseDemo = (recording: ReplayItem) =>
  recording.source === "builtin" && [V180_C16_REPLAY, V180_C18_REPLAY, V120_R1_REPLAY, V120_K4_REPLAY, REAL_ZH_REPLAY, HISTORICAL_ZH_REPLAY, POLICY_REPLAY].includes(recording.name);

function isVerifiedDemo(recording: ReplayItem) {
  return recording.origin === "real" && recording.metadata?.status === "success"
    && /^[a-f0-9]{64}$/.test(recording.metadata.sha256);
}

function capabilityLabels(values: Record<string, boolean> | undefined, t: ReturnType<typeof useT>) {
  if (!values) return t("unknownRecording");
  const on = Object.keys(values).filter((key) => values[key]);
  const off = Object.keys(values).filter((key) => !values[key]);
  return [on.join(", ") || t("noneRecorded"), off.length && (t("capabilitiesOff") + " " + off.join(", "))].filter(Boolean).join(" · ");
}

function readPref<T extends string>(key: string, fallback: T): T {
  try { return (localStorage.getItem(key) as T) || fallback; } catch { return fallback; }
}
function writePref(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* 隐私模式下忽略 */ }
}

/** 回放：按录制时间间隔重放事件，间隔压缩到可观看的范围。 */
function useReplay(dispatch: (e: LiveEvent) => void, reset: () => void) {
  const [events, setEvents] = useState<LiveEvent[]>([]);
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  useEffect(() => {
    if (!playing || index >= events.length) { if (index >= events.length) setPlaying(false); return; }
    const ev = events[index];
    const prev = events[index - 1];
    let delay = prev?.ts && ev.ts ? Math.min(1400, Math.max(40, (ev.ts - prev.ts) * 1000)) : 0;
    if (ev.type === "turn_start") delay = Math.max(delay, 1100);
    if (prev?.type === "turn_end") delay = Math.max(delay, 1600);
    const timer = setTimeout(() => { dispatch(ev); setIndex((i) => i + 1); }, delay / speed);
    return () => clearTimeout(timer);
  }, [playing, index, events, speed, dispatch]);
  const load = useCallback((list: LiveEvent[]) => {
    reset();
    setEvents(list);
    setIndex(0);
    setPlaying(true);
  }, [reset]);
  const clear = useCallback(() => {
    setPlaying(false);
    setEvents([]);
    setIndex(0);
    reset();
  }, [reset]);
  const restart = () => { reset(); setIndex(0); setPlaying(true); };
  return { events, index, playing, setPlaying, speed, setSpeed, load, clear, restart };
}

export default function App() {
  const [profile, load] = useState<Awaited<ReturnType<typeof api.profiles>> | null>();
  useEffect(() => { api.profiles().then(load).catch(() => load(null)); }, []);
  if (profile === undefined) return null;
  if (!profile) return <button onClick={() => location.reload()}>连接失败，重新加载</button>;
  if (profile.database === "postgresql" && !new URLSearchParams(location.search).has("workbench"))
    return <Customer profile={profile} />;
  return <Workbench />;
}

function Workbench() {
  const [lang, setLang] = useState<Lang>(() => readPref<string>("ow.lang", "zh") === "en" ? "en" : "zh");
  return (
    <LangContext.Provider value={lang}>
      <Console lang={lang} setLang={(l) => { setLang(l); writePref("ow.lang", l); }} />
    </LangContext.Provider>
  );
}

function Console({ lang, setLang }: { lang: Lang; setLang: (l: Lang) => void }) {
  const t = useT();
  useEffect(() => {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    document.title = "RetailResolve · " + t("brandSubtitle");
  }, [lang]);
  const [state, rawDispatch] = useReducer(reducer, emptyState);
  const dispatch = useCallback((event: LiveEvent) => rawDispatch({ type: "event", event }), []);
  const reset = useCallback(() => rawDispatch({ type: "reset" }), []);
  const [account, setAccount] = useState<Awaited<ReturnType<typeof api.currentAccount>> | null>(null);
  const [authPending, setAuthPending] = useState(true);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  useEffect(() => {
    let active = true;
    api.currentAccount().then((current) => { if (active) setAccount(current); })
      .catch(() => undefined).finally(() => { if (active) setAuthPending(false); });
    return () => { active = false; };
  }, []);
  const [source, setSource] = useState<Source>(() => readPref("ow.source", "replay"));
  const [panel, setPanel] = useState("conversation");
  const [agentMode, setAgentMode] = useState<string>(() => readPref<string>("ow.mode", "multi"));
  const [profile, setProfile] = useState<"lite" | "full">("lite");
  const chosenProfile = useRef(false);
  const [postgres, setPostgres] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api.profiles(controller.signal).then((defaults) => {
      setPostgres(defaults.database === "postgresql");
      if (!chosenProfile.current && !sessionRef.current) {
        setProfile(defaults.profile);
        if (readPref<string>("ow.mode", "") === "") setAgentMode(defaults.mode);
        if (readPref<string>("ow.lang", "") === "") setLang(defaults.language);
      }
    }).catch(() => undefined);
    return () => controller.abort();
  // Product defaults are loaded once; saved choices and established sessions take precedence.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [scenario, setScenario] = useState<Scenario | null>(null);
  const [replays, setReplays] = useState<ReplayItem[]>([]);
  const [replayKey, setReplayKey] = useState("");
  const [replayStatus, setReplayStatus] = useState<"loading" | "ready" | "error">("loading");
  const [replayError, setReplayError] = useState("");
  const [showReplayFallback, setShowReplayFallback] = useState(false);
  const tryingDefaultRealReplay = useRef(false);
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [toast, setToast] = useState("");
  const [pinnedTurn, setPinnedTurn] = useState<number | null>(null);
  const [pinnedSnap, setPinnedSnap] = useState<number | null>(null);
  const [flashSeq, setFlashSeq] = useState(0);
  const [pendingMessage, setPendingMessage] = useState("");
  const [idleGraph, setIdleGraph] = useState<GraphSpec | null>(null);
  const sessionRef = useRef<string | null>(null);
  const [storedSessions, setStoredSessions] = useState<StoredSession[]>([]);
  const [viewStatus, setViewStatus] = useState<"ready" | "readonly" | "review_required">("ready");
  const [publishedPreviews, setPublishedPreviews] = useState<Record<string, PendingAction>>({});

  useEffect(() => {
    let current = true;
    if (account && source === "live") {
      api.sessions().then((items) => { if (current) setStoredSessions(items); })
        .catch((error) => { if (current) setToast(String(error)); });
    }
    return () => { current = false; };
  }, [account, source, state.session?.id]);
  const inFlight = useRef(false);
  const replay = useReplay(dispatch, reset);
  const { load: loadReplay, clear: clearReplay } = replay;
  const recording = replays.find((item) => replayKeyOf(item) === replayKey);
  const chineseFallback = replays.find((item) => item.source === "builtin" && item.name === SCRIPTED_ZH_REPLAY);
  const conversationLanguage = state.session?.language === "en" ? "en" : state.session?.language === "zh" ? "zh" : lang;

  useEffect(() => {
    let current = true;
    setScenarios([]);
    setScenario(null);
    api.scenarios(conversationLanguage).then((r) => { if (current) setScenarios(r.items); })
      .catch((e) => { if (current) setToast(String(e)); });
    return () => { current = false; };
  }, [conversationLanguage]);
  useEffect(() => {
    if (source !== "replay") return;
    const controller = new AbortController();
    setReplayError("");
    api.replays(controller.signal).then((r) => {
      if (controller.signal.aborted) return;
      const available = r.items.filter((item) => !isRealChineseDemo(item) || isVerifiedDemo(item));
      setReplays(available);
      if (!available.length) setReplayStatus("ready");
    }).catch((error) => {
      if (!controller.signal.aborted) {
        setReplayStatus("error");
        setReplayError(String(error));
      }
    });
    return () => controller.abort();
  }, [source, account]);

  useEffect(() => { setFlashSeq((n) => n + 1); }, [state.snapshot]);
  // 会话创建前也显示所选模式的骨架图。
  useEffect(() => {
    const controller = new AbortController();
    setIdleGraph(null);
    api.graph(agentMode, controller.signal).then(setIdleGraph).catch(() => undefined);
    return () => controller.abort();
  }, [agentMode]);
  useEffect(() => { if (toast) { const id = setTimeout(() => setToast(""), 6000); return () => clearTimeout(id); } }, [toast]);

  useEffect(() => {
    if (source !== "replay" || !replays.length || replayKey) return;
    const realDemo = lang === "zh" ? [REAL_ZH_REPLAY, HISTORICAL_ZH_REPLAY]
      .map((name) => replays.find((item) => item.source === "builtin" && item.name === name))
      .find(Boolean) : undefined;
    const englishDemo = replays.find((item) => item.source === "builtin" && item.name === "01-cancel-order");
    const first = lang === "zh" ? realDemo ?? chineseFallback : englishDemo ?? replays[0];
    if (!first) {
      setReplayStatus("error");
      setReplayError("noChineseRecording");
      return;
    }
    tryingDefaultRealReplay.current = first === realDemo;
    setShowReplayFallback(lang === "zh" && first === chineseFallback);
    setReplayKey(replayKeyOf(first));
  }, [source, replays, replayKey, lang, chineseFallback]);
  useEffect(() => {
    if (source !== "replay" || !recording) return;
    const controller = new AbortController();
    setReplayStatus("loading");
    setReplayError("");
    clearReplay();
    setPinnedTurn(null);
    setPinnedSnap(null);
    api.replay(recording, controller.signal).then((events) => {
      if (controller.signal.aborted) return;
      loadReplay(events);
      setReplayStatus("ready");
    }).catch((error) => {
      if (controller.signal.aborted) return;
      if (tryingDefaultRealReplay.current && isRealChineseDemo(recording) && chineseFallback) {
        tryingDefaultRealReplay.current = false;
        setShowReplayFallback(true);
        setReplayKey(replayKeyOf(chineseFallback));
        return;
      }
      setShowReplayFallback(false);
      setReplayStatus("error");
      setReplayError(String(error));
    });
    return () => controller.abort();
  }, [source, recording, chineseFallback, loadReplay, clearReplay]);

  async function signIn() {
    setAuthPending(true);
    try {
      setAccount(await api.login(username, password));
      setToast("");
    } catch (error) {
      setToast(String(error));
    } finally {
      setPassword("");
      setAuthPending(false);
    }
  }

  async function signOut() {
    if (inFlight.current || authPending) return;
    inFlight.current = true;
    setAuthPending(true);
    try {
      await api.logout();
      setToast("");
      setAccount(null);
      sessionRef.current = null;
      setStoredSessions([]);
      setPublishedPreviews({});
      setViewStatus("ready");
      setReplayKey("");
      clearReplay();
      reset();
    } catch {
      setToast(lang === "zh" ? "\u672a\u786e\u8ba4\u9000\u51fa\uff0c\u8bf7\u91cd\u8bd5\u3002" : "Sign-out could not be confirmed. Try again.");
    } finally {
      inFlight.current = false;
      setAuthPending(false);
    }
  }

  function clearLiveSelection() {
    sessionRef.current = null;
    setViewStatus("ready");
    setPublishedPreviews({});
  }

  async function openStored(row: StoredSession) {
    if (inFlight.current || authPending) return;
    inFlight.current = true;
    setStarting(true);
    setToast("");
    try {
      let opened: Awaited<ReturnType<typeof api.openSession>> | null = null;
      let status: "ready" | "readonly" | "review_required" = "readonly";
      if (!row.archived && row.state !== "legacy_readonly") {
        try {
          opened = await api.openSession(row.id);
          status = "ready";
        } catch (error) {
          if (!(error instanceof ApiError) || error.status !== 409) throw error;
          if (error.detail === "SESSION_REVIEW_REQUIRED") status = "review_required";
          else if (error.detail !== "SESSION_RECOVERY_DISABLED" && error.detail !== "SESSION_RECOVERY_UNAVAILABLE") {
            throw error;
          }
        }
      }
      const history = await api.history(row.id);
      const session = opened ?? { ...row, graph: await api.graph(row.mode) };
      const snapshot = opened?.snapshot ?? { bound_user: null, business: {}, state: {} };
      setPublishedPreviews(Object.fromEntries(history.flatMap((item) => item.previews).map((item) => [item.op_id, item])));
      sessionRef.current = opened?.id ?? null;
      setViewStatus(status);
      setScenario(null);
      setPinnedTurn(null);
      setPinnedSnap(null);
      rawDispatch({ type: "session", session, snapshot, history });
    } catch (error) {
      setToast(String(error));
    } finally {
      setStarting(false);
      inFlight.current = false;
    }
  }

  async function archiveSelected() {
    const id = state.session?.id;
    if (!id || inFlight.current) return;
    inFlight.current = true;
    setStarting(true);
    try {
      await api.archiveSession(id);
      sessionRef.current = null;
      setViewStatus("readonly");
      setStoredSessions(await api.sessions());
    } catch (error) {
      setToast(String(error));
    } finally {
      setStarting(false);
      inFlight.current = false;
    }
  }

  async function ensureSession(): Promise<string> {
    if (sessionRef.current) return sessionRef.current;
    setStarting(true);
    try {
      const s = await api.createSession(agentMode, lang, profile);
      sessionRef.current = s.id;
      rawDispatch({ type: "session", session: s, snapshot: s.snapshot });
      return s.id;
    } finally {
      setStarting(false);
    }
  }

  async function send(text: string) {
    if (source !== "live" || !account || viewStatus !== "ready" || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setToast("");
    setPinnedTurn(null); setPinnedSnap(null);
    // 会话启动需要几秒，先把用户消息显示出来。
    setPendingMessage(text);
    try {
      const id = await ensureSession();
      await api.streamTurn(id, text, (event) => {
        if (event.type === "turn_start") {
          setPendingMessage("");
          dispatch({ ...event, message: text });
        } else {
          if (event.review_required || event.error === "review_required") setViewStatus("review_required");
          const previews = event.published_turn?.previews;
          if (previews?.length) {
            setPublishedPreviews((previous) => ({
              ...previous, ...Object.fromEntries(previews.map((item) => [item.op_id, item])),
            }));
          }
          dispatch(event);
        }
      });
    } catch (e) {
      const error = String(e);
      if (error.includes("SESSION_REVIEW_REQUIRED")) setViewStatus("review_required");
      rawDispatch({ type: "interrupted", error });
      setToast(error);
    } finally {
      inFlight.current = false;
      setPendingMessage("");
      setBusy(false);
    }
  }

  function switchSource(next: Source) {
    if (next === source || inFlight.current || starting) return;
    clearReplay();
    setScenario(null); setPinnedTurn(null); setPinnedSnap(null);
    if (next === "replay") {
      clearLiveSelection();
      setReplayKey("");
      setShowReplayFallback(false);
      setReplays([]);
      setReplayStatus("loading");
    }
    setSource(next);
    writePref("ow.source", next);
  }

  function newSession(mode: string = agentMode) {
    if (inFlight.current) return;
    clearLiveSelection(); reset(); setScenario(null); setPinnedTurn(null); setPinnedSnap(null);
    setAgentMode(mode); writePref("ow.mode", mode);
  }

  function chooseProfile(next: "lite" | "full") {
    if (inFlight.current || next === profile) return;
    chosenProfile.current = true;
    newSession();
    setProfile(next);
    if (next === "full") setLang("zh");
  }

  const capabilities = state.session?.capabilities?.profile ? state.session.capabilities : undefined;
  const turns = state.turns;
  const last = turns[turns.length - 1];
  const traceTurn = turns.find((x) => x.n === pinnedTurn) || last;
  const liveTurn = last?.n ?? 0;
  const snapTurns = [0, ...turns.filter((x) => !x.running || state.snapshots[x.n]).map((x) => x.n)];
  const viewSnap = pinnedSnap ?? liveTurn;
  const viewSnapshot = viewSnap === liveTurn ? state.snapshot : state.snapshots[viewSnap] || state.snapshot;
  const viewChanges = turns.find((x) => x.n === viewSnap)?.changes || [];
  const modelCalls = useMemo(() => turns.reduce((s, x) => s + (countKinds(x).model || 0), 0), [turns]);
  const graph = state.session?.graph || idleGraph || { mode: agentMode, nodes: [], edges: [] };
  const selectedSession = storedSessions.find((row) => row.id === state.session?.id);
  const pending = pendingActions(source === "replay" ? viewSnapshot : state.snapshot).map((item) => ({
    ...item, display_text: source === "live" ? publishedPreviews[item.op_id]?.display_text : undefined,
  }));
  const running = !!last?.running;
  const mode = state.session?.mode || (source === "replay" ? recording?.mode : undefined) || agentMode;
  const hasReplay = replayStatus === "ready" && replay.events.length > 0;
  const atEnd = hasReplay && replay.index === replay.events.length;
  const status = source === "live"
    ? starting ? t("starting") : busy && last?.running ? `${turnLabel(lang, last.n)} · ${t("running")}`
      : busy ? t("running") : t("ready")
    : replayStatus === "loading" ? t("loadingRecording") : replayStatus === "error" ? t("recordingFailed")
      : replay.playing ? t("replaying") : atEnd ? t("replayFinished") : hasReplay ? t("replayPaused") : t("noRecordings");
  const active = source === "live" ? busy : replay.playing && hasReplay;
  const metadata = hasReplay ? recording?.metadata : undefined;

  function restartReplay() {
    setPinnedTurn(null);
    setPinnedSnap(null);
    replay.restart();
  }

  const replayBar = (
    <div className="replay-bar">
      <button className="btn primary" disabled={!hasReplay}
        onClick={() => atEnd ? restartReplay() : replay.setPlaying(!replay.playing)}>
        <span aria-hidden="true">{replay.playing && hasReplay ? "Ⅱ" : "▶"}</span> {t(replay.playing && hasReplay ? "pause" : "play")}
      </button>
      <button className="btn replay-restart" aria-label={t("restart")} title={t("restart")} disabled={!hasReplay} onClick={restartReplay}>↺</button>
      <progress className="progress" aria-label={t("replayProgress")} max={Math.max(replay.events.length, 1)} value={replay.index} />
      <div className="seg" role="group" aria-label={t("speed")}>
        {[1, 2, 4].map((s) => <button key={s} className={replay.speed === s ? "on" : ""} aria-pressed={replay.speed === s} disabled={!hasReplay} onClick={() => replay.setSpeed(s)}>{s}×</button>)}
      </div>
    </div>
  );

  return (
    <div className="app" data-panel={panel}>
      <header className="topbar">
        <a className="brand" href="#conversation">
          <img src="/logo.svg" alt="" width="40" height="40" />
          <div><h1>RetailResolve</h1><small>{t("brandSubtitle")}</small></div>
        </a>
        <nav className="workspace-nav" aria-label={t("workspace")}>
          {([["conversation", "conversation"], ["business-evidence", "database"], ["execution-trace", "trace"]] as const).map(([id, label]) => (
            <a key={id} href={"#" + id} aria-current={panel === id ? "location" : undefined}
              onClick={() => setPanel(id)}>{t(label)}</a>
          ))}
        </nav>
        <div className="seg language-switch" role="group" aria-label={t("language")}>
          <button className={lang === "en" ? "on" : ""} aria-pressed={lang === "en"} onClick={() => setLang("en")}>EN</button>
          <button className={lang === "zh" ? "on" : ""} aria-pressed={lang === "zh"} onClick={() => setLang("zh")}>中文</button>
        </div>
      </header>

      <div className="workspace-toolbar">
        <div className="toolbar-controls">
          <div className="control">
            <span>{t("source")}</span>
            <div className="seg" role="group" aria-label={t("source")}>
              <button className={source === "live" ? "on" : ""} aria-pressed={source === "live"} disabled={busy} onClick={() => switchSource("live")}>{t("live")}</button>
              <button className={source === "replay" ? "on" : ""} aria-pressed={source === "replay"} disabled={busy} onClick={() => switchSource("replay")}>{t("replay")}</button>
            </div>
          </div>
          {source === "live" && (
            <div className="control">
              <span>{t("runtimeProfile")}</span>
              <UiSelect
                variant="workbench"
                className="wb-select-compact"
                ariaLabel={t("runtimeProfile")}
                value={profile}
                disabled={busy}
                onChange={(val) => chooseProfile(val === "full" ? "full" : "lite")}
                options={[
                  { value: "lite", label: "Lite" },
                  { value: "full", label: "Full" },
                ]}
              />
            </div>
          )}
          <div className="control">
            <span>{t("agentMode")}</span>
            {source === "live" ? (
              <div className="seg" role="group" aria-label={t("agentMode")} aria-describedby="architecture-hint">
                {(["single", "multi"] as const).map((item) => (
                  <button key={item} className={mode === item ? "on" : ""} aria-pressed={mode === item}
                    disabled={busy} onClick={() => { if (item !== mode) newSession(item); }}>{t(item)}</button>
                ))}
              </div>
            ) : <span className="architecture-value">{recording?.mode || state.session?.mode ? t(mode === "single" ? "single" : "multi") : "—"}</span>}
          </div>
          {source === "replay" && (
            <div className="control recording-control">
              <span>{t("replayPick")}</span>
              <UiSelect
                variant="workbench"
                ariaLabel={t("replayPick")}
                placeholder={t("replayPick")}
                value={replayKey}
                disabled={!replays.length}
                onChange={(val) => {
                  tryingDefaultRealReplay.current = false;
                  setShowReplayFallback(false);
                  setReplayKey(val);
                  setReplayStatus("loading");
                }}
                options={replays.map((r) => ({
                  value: r.source + "/" + r.name,
                  label: `${t(r.origin === "scripted" ? "scriptedRecording" : r.origin === "real" ? "realRecording" : r.source)} · ${r.source === "builtin" && r.name === SCRIPTED_ZH_REPLAY ? t("chineseRecording") : r.name === V180_C16_REPLAY ? t("c16Recording") : r.name === V180_C18_REPLAY ? t("c18Recording") : r.name === V120_R1_REPLAY ? t("r1Recording") : r.name === V120_K4_REPLAY ? t("k4Recording") : r.name === REAL_ZH_REPLAY ? t("s12Recording") : r.name === POLICY_REPLAY ? t("h09Recording") : r.name === HISTORICAL_ZH_REPLAY ? t("realCancelRecording") : r.name}`,
                }))}
              />
            </div>
          )}
        </div>
        <div className="toolbar-status">
          <div className={"status-dot" + (active ? "" : " idle")} role="status"><i aria-hidden="true" />{status}</div>
          <dl className="meter">
            <div><dt>{t("turns")}</dt><dd>{turns.length}</dd></div>
            <div><dt>{t("modelCalls")}</dt><dd>{modelCalls}</dd></div>
            <div><dt>{t("ledgerCharge")}</dt><dd className="mono">{state.cost == null ? "—" : `¥${state.cost.toFixed(6)}`}</dd></div>
          </dl>
          {source === "live" && <button className="btn primary" disabled={busy} onClick={() => newSession()}>+ {t("newSession")}</button>}
        </div>
        <p className="control-hint" id="architecture-hint">{t(source === "live" ? "liveArchitectureHint" : "replayArchitectureHint")}</p>
        {capabilities && (
          <details className="recording-details runtime-details">
            <summary>{capabilities.profile?.toUpperCase()} · {capabilities.model ?? t("unknownRecording")} · {capabilities.retrieval?.strategy ?? t("unknownRecording")}</summary>
            <dl className="runtime-capabilities">
            <div><dt>{t("runtimeProfile")}</dt><dd>{capabilities.profile.toUpperCase()} · {t(capabilities.agent_mode === "single" ? "single" : "multi")}</dd></div>
            <div><dt>{t("runtimePipeline")}</dt><dd>{capabilities.workflow} · {capabilities.context} / {capabilities.context_strategy ?? t("unknownRecording")} · {capabilities.skills}</dd></div>
            <div><dt>Memory Recall</dt><dd>{capabilities.memory_recall ?? t("unknownRecording")}</dd></div>
            <div><dt>{t("localBudget")}</dt><dd>{capabilities.budget_cny == null ? t("unknownRecording") : "CNY " + capabilities.budget_cny.toFixed(2)} · {capabilities.pricing_policy ?? t("unknownRecording")}</dd></div>
            {capabilities.retrieval && (
              <div><dt>{t("runtimeRetrieval")}</dt><dd>{[capabilities.retrieval.embedding, capabilities.retrieval.mode, capabilities.retrieval.strategy, capabilities.retrieval.reranker].filter(Boolean).join(" / ")}</dd></div>
            )}
            <div><dt>{t("runtimeConfigured")}</dt><dd>{capabilityLabels(capabilities.configured, t)}</dd></div>
            <div><dt>{t("runtimeInitialized")}</dt><dd>{capabilityLabels(capabilities.initialized, t)}</dd></div>
            <div><dt>{t("runtimeUsed")}</dt><dd>{traceTurn?.capabilitiesUsed === undefined ? t("unknownRecording") : traceTurn.capabilitiesUsed.join(", ") || t("noneRecorded")}</dd></div>
            <div><dt>{t("runtimeDegraded")}</dt><dd>{traceTurn?.capabilitiesDegraded === undefined ? t("unknownRecording")
              : traceTurn.capabilitiesDegraded.join(", ") || t("noneRecorded")}</dd></div>
            </dl>
          </details>
        )}
        {source === "replay" && showReplayFallback && <p className="recording-error" role="status">{t("recordingFallback")}</p>}
        {source === "replay" && replayError && (
          <p className="recording-error" role="alert">
            {t("recordingFailed")} · {replayError === "noChineseRecording" ? t("noChineseRecording") : replayError}
          </p>
        )}
        {source === "replay" && metadata && (
          <details className="recording-details">
            <summary>{t(metadata.capture === "evaluation_trace" ? "evaluationRecording" : "recordingDetails")} · {metadata.provider} / {metadata.model}</summary>
            <dl>
              {metadata.capture === "evaluation_trace" && <div><dt>{metadata.scenario}</dt><dd>{t("evaluationRecordingNote")}</dd></div>}
              {metadata.usage && <div><dt>Usage</dt><dd>{t("in")} {metadata.usage.input_tokens} · {t("cacheRead")} {metadata.usage.cache_read_input_tokens} · {t("cacheWrite")} {metadata.usage.cache_creation_input_tokens} · {t("out")} {metadata.usage.output_tokens}</dd></div>}
              {!capabilities && <div><dt>{t("runtimeProfile")}</dt><dd>{t("unknownRecording")}</dd></div>}
              <div><dt>{t("recordedAt")}</dt><dd>{metadata.recorded_at}</dd></div>
              <div><dt>{t("recordingResult")}</dt><dd>{t(metadata.status === "success" ? "completed" : "toolFailed")}</dd></div>
              <div><dt>{t("modelCalls")}</dt><dd>{metadata.model_calls}</dd></div>
              <div><dt>{t("cost")}</dt><dd>{metadata.cost_cny == null ? "—" : `¥${metadata.cost_cny.toFixed(6)}`}</dd></div>
              <div><dt>Git SHA</dt><dd><code>{metadata.git_sha}</code></dd></div>
              <div><dt>SHA-256</dt><dd><code>{metadata.sha256}</code></dd></div>
            </dl>
          </details>
        )}
      </div>

      {source === "live" && account && (
        <div className="toolbar-status">
          <div className="control">
            <span>{lang === "zh" ? "\u4f1a\u8bdd" : "Sessions"}</span>
            <UiSelect
              variant="workbench"
              ariaLabel={lang === "zh" ? "\u4f1a\u8bdd" : "Sessions"}
              placeholder={lang === "zh" ? "\u6253\u5f00\u5386\u53f2\u4f1a\u8bdd" : "Open a previous session"}
              disabled={busy || starting || !storedSessions.length}
              value={selectedSession?.id ?? ""}
              onChange={(val) => {
                const row = storedSessions.find((item) => item.id === val);
                if (row) void openStored(row);
              }}
              options={storedSessions.map((row) => ({
                value: row.id,
                label:
                  (row.updated_at ? new Date(row.updated_at).toLocaleString() : row.id) +
                  " \u00b7 " +
                  t(row.mode === "single" ? "single" : "multi") +
                  (row.archived ? (lang === "zh" ? " \u00b7 \u5df2\u5f52\u6863" : " \u00b7 Archived") : ""),
              }))}
            />
          </div>
          {state.session && !selectedSession?.archived && selectedSession?.state !== "legacy_readonly"
            && <button type="button" className="btn" disabled={busy || starting}
              onClick={() => void archiveSelected()}>{lang === "zh" ? "\u5f52\u6863" : "Archive"}</button>}
          {viewStatus !== "ready" && <span role="status">
            {viewStatus === "review_required"
              ? (lang === "zh" ? "\u5f85\u6838\u5bf9" : "Needs review")
              : (lang === "zh" ? "\u53ea\u8bfb" : "Read only")}
          </span>}
        </div>
      )}
      {account && <button className="btn" type="button" disabled={busy || starting || authPending}
        onClick={() => void signOut()}>{lang === "zh" ? "退出登录" : "Sign out"}</button>}
      {source === "live" && !account && (
        <form className="composer" onSubmit={(event) => { event.preventDefault(); void signIn(); }}>
          <input autoComplete="username" aria-label={lang === "zh" ? "账号" : "Account"} required
            value={username} onChange={(event) => setUsername(event.target.value)} />
          <input type="password" autoComplete="current-password" aria-label={lang === "zh" ? "密码" : "Password"} required
            value={password} onChange={(event) => setPassword(event.target.value)} />
          <button className="send" type="submit" disabled={authPending}>{lang === "zh" ? "登录" : "Sign in"}</button>
        </form>
      )}
      <main className="columns">
        <ChatPanel greeting={state.session ? state.session.greeting ?? "" : t("welcome")} sessionLanguage={state.session ? conversationLanguage : null}
          turns={turns} live={source === "live" && account !== null && viewStatus === "ready"} busy={busy || running}
          starting={starting} scenarios={scenarios} scenario={scenario} onScenario={setScenario} onSend={send}
          selected={traceTurn?.n ?? 0} onSelect={(n) => { setPinnedTurn(n === liveTurn ? null : n); setPinnedSnap(n === liveTurn ? null : n); }}
          pending={source === "live" && viewStatus !== "ready" ? [] : pending} replayBar={replayBar} pendingMessage={pendingMessage} />

        <DbPanel key={state.session?.id || source} snapshot={viewSnapshot} changes={viewChanges} turns={snapTurns} viewTurn={viewSnap}
          onViewTurn={(n) => setPinnedSnap(n === liveTurn ? null : n)} liveTurn={liveTurn}
          postgres={source === "live" && postgres} sessionId={source === "live" ? state.session?.id : undefined} projected={metadata?.capture === "evaluation_trace"} flashSeq={flashSeq} />

        <section className="col trace-panel" id="execution-trace" aria-labelledby="trace-title">
          <div className="col-h">
            <span className="panel-icon trace-icon" aria-hidden="true">↳</span>
            <div><h2 id="trace-title">{t("trace")}</h2><small>LangGraph · {t(mode === "single" ? "single" : "multi")}</small></div>
          </div>
          <GraphView graph={graph} turn={traceTurn} />
          {turns.length > 0 && (
            <div className="turn-tabs">
              {turns.map((x) => (
                <button key={x.n} className={x.n === traceTurn?.n ? "on" : ""} aria-pressed={x.n === traceTurn?.n} onClick={() => setPinnedTurn(x.n === liveTurn ? null : x.n)}>
                  {x.running && <span className="spin" />}{turnLabel(lang, x.n)}
                </button>
              ))}
            </div>
          )}
          <div className="col-b">
            {traceTurn ? <TraceTree key={traceTurn.n} turn={traceTurn} onJump={() => setPinnedSnap(traceTurn.n === liveTurn ? null : traceTurn.n)} />
              : <div className="empty">{t(source === "live" ? "noTurn" : "noReplayTurn")}</div>}
          </div>
        </section>
      </main>
      {toast && <div className="toast" role="alert">{toast}</div>}
    </div>
  );
}
