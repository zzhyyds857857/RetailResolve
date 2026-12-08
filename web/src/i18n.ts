import { createContext, useContext } from "react";

export type Lang = "en" | "zh";

const dict = {
  en: {
    console: "Console", live: "Live", replay: "Replay", single: "Single agent", multi: "Multi-agent",
    newSession: "New session", turns: "Turns", modelCalls: "Model calls", cost: "Cost",
    conversation: "Conversation",
    business: "Business", sessionState: "Session state", snapshot: "Snapshot", latestSnapshot: "latest",
    searchAll: "Search available data…", changesThisTurn: "Changes in this turn", noChanges: "No data changed in this turn.",
    noEntities: "Nothing bound yet. Once the agent authenticates a customer, their profile and orders appear here.",
    placeholder: "Message the agent…", startHint: "Pick a scenario to start, or type your own message.",
    awaiting: "Awaiting your confirmation", running: "running", thinking: "Agent is working…",
    turn: "Turn", waiting: "waiting for user", expand: "expand", collapse: "collapse",
    systemPrompt: "System prompt", recentMessages: "Recent messages", output: "Output", input: "Input", result: "Result",
    usage: "Usage", dbChanges: "DB changes", graph: "Workflow", legendNode: "node", legendModel: "model",
    legendTool: "tool", legendGuard: "guard", legendConfirm: "confirm", replayPick: "Choose a recording",
    play: "Play", pause: "Pause", restart: "Restart", speed: "Speed", noTurn: "Send a message to see the agent's path.",
    starting: "Starting a sandbox session…", error: "Error", cacheHit: "cache hit", out: "out", in: "in",
    users: "Users", orders: "Orders", products: "Products", raw: "Raw JSON", entered: "in view",
    bound: "bound this session", results: "Search results", clear: "Clear", draft: "Draft", final: "Published",
    findings: "Findings", accepted: "Accepted", rejected: "Rejected", decisions: "Decisions", ops: "Proposed ops",
    brandSubtitle: "Retail Support Agent Workbench", workspace: "Workspace",
    runtimeProfile: "Runtime profile", runtimePipeline: "Workflow / context / skills",
    runtimeRetrieval: "Embedding / retrieval / reranker", runtimeConfigured: "Configured",
    runtimeInitialized: "Initialized", runtimeUsed: "Used this turn", runtimeDegraded: "Degraded this turn",
    source: "Session source", agentMode: "Agent architecture",
    liveArchitectureHint: "Changing the architecture starts a new session.",
    replayArchitectureHint: "Switch to Live to choose a single-agent or multi-agent session.",
    loadingRecording: "Loading recording…", recordingFailed: "Could not load recording",
    recordingFallback: "The verified demo is unavailable. Playing the fixed scripted demo.",
    noChineseRecording: "No Chinese demo could be selected. Choose another recording.",
    replayFinished: "Playback complete", noRecordings: "No recordings available", replayPaused: "Playback paused",
    replayProgress: "Playback progress", noReplayTurn: "The trace appears when the first recorded turn starts.",
    scriptedRecording: "Scripted demo", realRecording: "Verified model recording", realCancelRecording: "Three-turn order cancellation",
    recordingDetails: "Recording details", recordedAt: "Recorded at", recordingResult: "Result",
    estimatedInput: "Estimated input", costUpperBound: "Cost upper bound", estimateFallback: "Fallback",
    executionFailed: "Execution failed", connectionInterrupted: "Connection interrupted · outcome unknown", activeRole: "Latest agent role", ledgerCharge: "Ledger charge",
    replyGuard: "Response Guard", skillLoad: "Load Skill",
    language: "Interface language", ready: "Ready",
    welcome: "Hi! How can I help you today?", sessionLanguage: "Session language",
    chinese: "Simplified Chinese", english: "English", chineseRecording: "Cancel a pending order (Chinese, offline)",
    replaying: "Replaying", database: "Business evidence",
    trace: "Execution trace", sandbox: "Sandbox session",
    customer: "Customer", agent: "RetailResolve Agent",
    send: "Send", evidenceChecked: "Evidence checked",
    evidenceAdjusted: "Reply adjusted", evidenceFacts: "facts checked",
    pendingHint: "Review the operation details in the reply and use the conversation to confirm or withdraw.", operation: "Operation",
    order: "Order", user: "Customer",
    product: "Product", requestPlan: "Request Plan",
    noRequests: "No write requests in this snapshot.", open: "Open",
    awaitingConfirmation: "Awaiting confirmation", completed: "Completed",
    withdrawn: "Withdrawn", unlinked: "Order not linked",
    orderMatchUnverified: "Order match unverified",
    cancel: "Cancellation", return: "Return",
    exchange: "Exchange", modifyItems: "Item change",
    modifyAddress: "Shipping address change", modifyPayment: "Payment change",
    modifyUserAddress: "Account address change", operationEvents: "Operation events",
    showMore: "View all events", eventExecuted: "executed",
    eventPrepared: "prepared", eventDisplayed: "shown for confirmation",
    eventWithdrawn: "withdrawn", eventIdentity: "Identity verified",
    eventHandoff: "Simulated handoff recorded", before: "Before",
    after: "After", added: "Added",
    removed: "Removed", pending: "Pending",
    cancelled: "Cancelled", delivered: "Delivered",
    processed: "Processed", approved: "Approved",
    superseded: "Superseded", confirmationDecisions: "Confirmation decisions",
    pendingActions: "Pending operations", taskFacts: "Task facts",
    context: "Context", session: "Session",
    firstSnapshot: "Initial state", builtin: "Built-in",
    recorded: "Recorded", replyEvidence: "Reply evidence",
    evidenceRecord: "Evidence record", mcpResults: "Tool results",
    toolSuccess: "Succeeded", toolFailed: "Failed",
    toolBlocked: "Blocked", toolRecorded: "Recorded",
    waitingReply: "Waiting for a customer reply", roleLane: "Roles",
    graphInput: "Input", graphReply: "Reply", graphScrollHint: "Scroll the workflow horizontally to view all nodes.",
    runs: "Runs", zip: "ZIP",
    tools: "Tools", children: "steps", greeting: "Greeting", replayHint: "Recorded sessions replay the exact event stream — no model calls.",
  },
  zh: {
    runtimeProfile: "运行配置", runtimePipeline: "工作流 / 上下文 / Skill",
    runtimeRetrieval: "向量 / 检索 / 重排", runtimeConfigured: "已配置",
    runtimeInitialized: "已初始化", runtimeUsed: "本轮调用", runtimeDegraded: "本轮降级",
    console: "控制台", live: "实时", replay: "录制回放", single: "单 Agent", multi: "多 Agent",
    newSession: "新建会话", turns: "轮次", modelCalls: "模型调用", cost: "费用",
    conversation: "对话",
    business: "业务数据", sessionState: "会话状态", snapshot: "快照", latestSnapshot: "最新",
    searchAll: "搜索会话可见数据…", changesThisTurn: "本轮变更", noChanges: "本轮没有数据变化。",
    noEntities: "尚未绑定用户。Agent 完成身份核验后，这里会出现该用户的资料与订单。",
    placeholder: "给客服 Agent 发消息…", startHint: "选择一个场景开始，或直接输入。",
    awaiting: "等待你的确认", running: "进行中", thinking: "Agent 处理中…",
    turn: "第", waiting: "等待用户", expand: "展开", collapse: "收起",
    systemPrompt: "系统提示", recentMessages: "最近消息", output: "输出", input: "输入", result: "结果",
    usage: "用量", dbChanges: "处数据变更", graph: "工作图", legendNode: "节点", legendModel: "模型",
    legendTool: "工具", legendGuard: "守卫", legendConfirm: "确认", replayPick: "选择录制",
    play: "播放", pause: "暂停", restart: "重播", speed: "速度", noTurn: "发送消息后，这里会展示 Agent 的执行路径。",
    starting: "正在启动沙箱会话…", error: "错误", cacheHit: "缓存命中", out: "输出", in: "输入",
    users: "用户", orders: "订单", products: "商品", raw: "原始 JSON", entered: "进入视图",
    bound: "本会话已绑定", results: "搜索结果", clear: "清除", draft: "草稿", final: "发布",
    findings: "发现", accepted: "接受", rejected: "拒绝", decisions: "判定", ops: "提议操作",
    brandSubtitle: "零售 Agent 工作台", workspace: "工作台",
    source: "会话来源", agentMode: "Agent 架构",
    liveArchitectureHint: "切换 Agent 架构会创建新会话。",
    replayArchitectureHint: "切换到实时后可选择单 Agent 或多 Agent。",
    loadingRecording: "正在读取录制…", recordingFailed: "录制读取失败",
    recordingFallback: "真实录制不可用或未通过校验，已切换到固定脚本录制。",
    noChineseRecording: "找不到可用的中文演示。请选择其他录制。",
    replayFinished: "播放完成", noRecordings: "暂无可用录制", replayPaused: "播放已暂停",
    replayProgress: "播放进度", noReplayTurn: "录制的首轮对话开始后将在这里显示轨迹。",
    scriptedRecording: "脚本模型演示", realRecording: "真实模型录制", realCancelRecording: "三轮取消订单",
    recordingDetails: "录制来源", recordedAt: "录制时间", recordingResult: "执行结果",
    estimatedInput: "输入估算", costUpperBound: "费用上界", estimateFallback: "已回退",
    executionFailed: "执行失败", connectionInterrupted: "连接中断 · 执行结果未知", activeRole: "最近运行角色", ledgerCharge: "本地账本费用",
    replyGuard: "Response Guard 回复检查", skillLoad: "加载 Skill",
    language: "界面语言", ready: "就绪",
    welcome: "您好，请问有什么可以帮您？", sessionLanguage: "会话语言",
    chinese: "简体中文", english: "英语", chineseRecording: "取消待处理订单（中文离线演示）",
    replaying: "回放中", database: "业务证据",
    trace: "执行轨迹", sandbox: "沙盒会话",
    customer: "客户", agent: "RetailResolve Agent",
    send: "发送", evidenceChecked: "已核对业务证据",
    evidenceAdjusted: "已依据证据修正回复", evidenceFacts: "项已核对事实",
    pendingHint: "请查看回复中的操作详情，在对话中明确确认或撤回。", operation: "操作",
    order: "订单", user: "客户",
    product: "商品", requestPlan: "Request Plan 任务清单",
    noRequests: "此快照中没有写操作任务。", open: "待处理",
    awaitingConfirmation: "待确认", completed: "已完成",
    withdrawn: "已撤回", unlinked: "未关联订单",
    orderMatchUnverified: "对应订单待核实",
    cancel: "取消订单", return: "退货",
    exchange: "换货", modifyItems: "修改订单商品",
    modifyAddress: "修改配送地址", modifyPayment: "修改支付方式",
    modifyUserAddress: "修改账户地址", operationEvents: "操作事件",
    showMore: "查看全部事件", eventExecuted: "已执行",
    eventPrepared: "已准备", eventDisplayed: "已展示待确认",
    eventWithdrawn: "已撤回", eventIdentity: "身份已核验",
    eventHandoff: "已记录模拟人工交接", before: "变更前",
    after: "变更后", added: "新增",
    removed: "移除", pending: "待处理",
    cancelled: "已取消", delivered: "已送达",
    processed: "已处理", approved: "已批准",
    superseded: "已替代", confirmationDecisions: "确认判定",
    pendingActions: "待确认操作", taskFacts: "任务事实",
    context: "上下文", session: "会话",
    firstSnapshot: "初始状态", builtin: "内置",
    recorded: "已录制", replyEvidence: "回复证据",
    evidenceRecord: "证据记录", mcpResults: "工具结果",
    toolSuccess: "成功", toolFailed: "失败",
    toolBlocked: "已拦截", toolRecorded: "已记录",
    waitingReply: "等待客户回复", roleLane: "角色",
    graphInput: "输入", graphReply: "回复", graphScrollHint: "横向滚动可查看工作流的全部节点。",
    runs: "次", zip: "邮编",
    tools: "工具", children: "步", greeting: "问候", replayHint: "回放会原样重放录制的事件流，不调用模型。",
  },
};

export type Key = keyof typeof dict.en;
export const LangContext = createContext<Lang>("zh");

export function useT() {
  const lang = useContext(LangContext);
  return (key: Key) => dict[lang][key] || dict.en[key];
}

export function turnLabel(lang: Lang, n: number) {
  return lang === "zh" ? `第 ${n} 轮` : `Turn ${n}`;
}

export type Translate = (key: Key) => string;

const operationKeys: Record<string, Key> = {
  cancel: "cancel", return: "return", exchange: "exchange", modify_items: "modifyItems",
  modify_address: "modifyAddress", modify_payment: "modifyPayment", modify_user_address: "modifyUserAddress",
};

const statusKeys: Record<string, Key> = {
  open: "open", awaiting_confirmation: "awaitingConfirmation", displayed: "awaitingConfirmation",
  prepared: "eventPrepared", dropped: "withdrawn", done: "completed", pending: "pending",
  cancelled: "cancelled", delivered: "delivered", processed: "processed", approved: "approved",
  superseded: "superseded", consumed: "completed", rejected: "rejected",
};

const tableKeys: Record<string, Key> = {
  users: "users", orders: "orders", products: "products", pending_actions: "pendingActions",
  confirmation_decisions: "confirmationDecisions", request_plan: "requestPlan", retail_events: "operationEvents",
  task_facts: "taskFacts", context_state: "context", sessions: "session",
};

function label(value: string, keys: Record<string, Key>, t: Translate) {
  const key = keys[value];
  return typeof key === "string" ? t(key) : value.replace(/_/g, " ");
}

export const operationLabel = (value: string, t: Translate) => label(value, operationKeys, t);
export const statusLabel = (value: string, t: Translate) => label(value, statusKeys, t);
export const tableLabel = (value: string, t: Translate) => label(value, tableKeys, t);
