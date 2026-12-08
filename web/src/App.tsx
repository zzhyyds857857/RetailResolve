import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { api, type ReplayItem, type Scenario } from "./api";
import { LangContext, type Lang, turnLabel, useT } from "./i18n";
import { countKinds, emptyState, pendingActions, reducer, type GraphSpec, type LiveEvent } from "./model";
import { ChatPanel } from "./components/ChatPanel";
import { DbPanel } from "./components/DbPanel";
import { GraphView } from "./components/GraphView";
import { TraceTree } from "./components/TraceTree";

type Source = "live" | "replay";

const REAL_ZH_REPLAY = "06-real-cancel-order-zh";
const SCRIPTED_ZH_REPLAY = "00-cancel-order-zh";
const replayKeyOf = (recording: ReplayItem) => `${recording.source}/${recording.name}`;
const isRealChineseDemo = (recording: ReplayItem) =>
  recording.source === "builtin" && recording.name === REAL_ZH_REPLAY;

function isVerifiedDemo(recording: ReplayItem) {
  return recording.origin === "real" && recording.metadata?.status === "success"
    && /^[a-f0-9]{64}$/.test(recording.metadata.sha256);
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
  const [source, setSource] = useState<Source>(() => readPref("ow.source", "replay"));
  const [agentMode, setAgentMode] = useState<string>(() => readPref<string>("ow.mode", "multi"));
  const [profile, setProfile] = useState<"lite" | "full">("lite");
  const chosenProfile = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    api.profiles(controller.signal).then((defaults) => {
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
  }, [source]);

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
    const realDemo = lang === "zh" ? replays.find(isRealChineseDemo) : undefined;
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

  function closeLive() {
    const id = sessionRef.current;
    sessionRef.current = null;
    if (id) api.closeSession(id).catch(() => undefined);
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
    if (source !== "live" || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setToast("");
    setPinnedTurn(null); setPinnedSnap(null);
    // 会话启动需要几秒，先把用户消息显示出来。
    setPendingMessage(text);
    try {
      const id = await ensureSession();
      await api.streamTurn(id, text, (event) => {
        if (event.type === "turn_start") setPendingMessage("");
        dispatch(event);
      });
    } catch (e) {
      const error = String(e);
      rawDispatch({ type: "interrupted", error });
      setToast(error);
    } finally {
      inFlight.current = false;
      setPendingMessage("");
      setBusy(false);
    }
  }

  function switchSource(next: Source) {
    if (next === source || inFlight.current) return;
    clearReplay();
    setScenario(null); setPinnedTurn(null); setPinnedSnap(null);
    if (next === "replay") {
      closeLive();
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
    closeLive(); reset(); setScenario(null); setPinnedTurn(null); setPinnedSnap(null);
    setAgentMode(mode); writePref("ow.mode", mode);
  }

  function chooseProfile(next: "lite" | "full") {
    if (inFlight.current || next === profile) return;
    chosenProfile.current = true;
    newSession();
    setProfile(next);
    if (next === "full") setLang("zh");
  }

  const capabilities = state.session?.capabilities;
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
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#conversation">
          <img src="/logo.svg" alt="" width="40" height="40" />
          <div><h1>RetailResolve</h1><small>{t("brandSubtitle")}</small></div>
        </a>
        <nav className="workspace-nav" aria-label={t("workspace")}>
          <a href="#conversation">{t("conversation")}</a>
          <a href="#business-evidence">{t("database")}</a>
          <a href="#execution-trace">{t("trace")}</a>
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
            <label className="control">
              <span>{t("runtimeProfile")}</span>
              <select className="select" value={profile} disabled={busy}
                onChange={(event) => chooseProfile(event.target.value === "full" ? "full" : "lite")}>
                <option value="lite">Lite</option>
                <option value="full">Full</option>
              </select>
            </label>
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
            <label className="control recording-control">
              <span>{t("replayPick")}</span>
              <select className="select" value={replayKey} onChange={(e) => {
                tryingDefaultRealReplay.current = false;
                setShowReplayFallback(false);
                setReplayKey(e.target.value);
                setReplayStatus("loading");
              }} disabled={!replays.length} title={t("replayHint")}>
                {!replayKey && <option value="">{t("replayPick")}</option>}
                {replays.map((r) => (
                  <option key={r.source + "/" + r.name} value={r.source + "/" + r.name}>
                    {t(r.origin === "scripted" ? "scriptedRecording" : r.origin === "real" ? "realRecording" : r.source)} · {r.source === "builtin" && r.name === SCRIPTED_ZH_REPLAY ? t("chineseRecording") : isRealChineseDemo(r) ? t("realCancelRecording") : r.name}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        <div className="toolbar-status">
          <div className={"status-dot" + (active ? "" : " idle")} role="status"><i aria-hidden="true" />{status}</div>
          <dl className="meter">
            <div><dt>{t("turns")}</dt><dd>{turns.length}</dd></div>
            <div><dt>{t("modelCalls")}</dt><dd>{modelCalls}</dd></div>
            <div><dt>{t("cost")}</dt><dd className="mono" title={t("ledgerCharge")}>{state.cost == null ? "—" : `¥${state.cost.toFixed(6)}`}</dd></div>
          </dl>
          {source === "live" && <button className="btn primary" disabled={busy} onClick={() => newSession()}>+ {t("newSession")}</button>}
        </div>
        <p className="control-hint" id="architecture-hint">{t(source === "live" ? "liveArchitectureHint" : "replayArchitectureHint")}</p>
        {source === "live" && capabilities && (
          <dl className="runtime-capabilities">
            <div><dt>{t("runtimeProfile")}</dt><dd>{capabilities.profile.toUpperCase()} · {t(capabilities.agent_mode === "single" ? "single" : "multi")}</dd></div>
            <div><dt>{t("runtimePipeline")}</dt><dd>LangGraph · {capabilities.context} · {capabilities.skills}</dd></div>
            {capabilities.retrieval && (
              <div><dt>{t("runtimeRetrieval")}</dt><dd>{Object.values(capabilities.retrieval).join(" / ")}</dd></div>
            )}
            <div><dt>{t("runtimeConfigured")}</dt><dd>{Object.keys(capabilities.configured).filter((key) => capabilities.configured[key]).join(", ") || "—"}</dd></div>
            <div><dt>{t("runtimeInitialized")}</dt><dd>{Object.keys(capabilities.initialized).filter((key) => capabilities.initialized[key]).join(", ") || "—"}</dd></div>
            <div><dt>{t("runtimeUsed")}</dt><dd>{traceTurn?.capabilitiesUsed?.join(", ") || "—"}</dd></div>
            {!!traceTurn?.capabilitiesDegraded?.length &&
              <div><dt>{t("runtimeDegraded")}</dt><dd>{traceTurn.capabilitiesDegraded.join(", ")}</dd></div>}
          </dl>
        )}
        {source === "replay" && showReplayFallback && <p className="recording-error" role="status">{t("recordingFallback")}</p>}
        {source === "replay" && replayError && (
          <p className="recording-error" role="alert">
            {t("recordingFailed")} · {replayError === "noChineseRecording" ? t("noChineseRecording") : replayError}
          </p>
        )}
        {source === "replay" && metadata && (
          <details className="recording-details">
            <summary>{t("recordingDetails")} · {metadata.provider} / {metadata.model}</summary>
            <dl>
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

      <main className="columns">
        <ChatPanel greeting={state.session?.greeting || t("welcome")} sessionLanguage={state.session ? conversationLanguage : null}
          turns={turns} live={source === "live"} busy={busy || running}
          starting={starting} scenarios={scenarios} scenario={scenario} onScenario={setScenario} onSend={send}
          selected={traceTurn?.n ?? 0} onSelect={(n) => { setPinnedTurn(n === liveTurn ? null : n); setPinnedSnap(n === liveTurn ? null : n); }}
          pending={pendingActions(state.snapshot)} replayBar={replayBar} pendingMessage={pendingMessage} />

        <DbPanel key={state.session?.id || source} snapshot={viewSnapshot} changes={viewChanges} turns={snapTurns} viewTurn={viewSnap}
          onViewTurn={(n) => setPinnedSnap(n === liveTurn ? null : n)} liveTurn={liveTurn}
          sessionId={source === "live" ? state.session?.id : undefined} flashSeq={flashSeq} />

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
