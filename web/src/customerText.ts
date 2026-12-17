// Render only known sandbox labels. Keep the signed publication and confirmation input unchanged.
const products: Record<string, string> = {
  "LED Light Bulb": "LED 灯泡", "Garden Hose": "花园水管",
  "Office Chair": "办公椅", "Digital Camera": "数码相机", "Wireless Earbuds": "无线耳机",
  "Bluetooth Speaker": "蓝牙音箱", "Smart Watch": "智能手表", "Coffee Maker": "咖啡机",
};
export const productName = (name: string) => Object.hasOwn(products, name) ? products[name] : name;

export const STAGE_PROGRESS_LABELS: Record<string, string> = {
  preparing: "正在读取会话状态…",
  routing: "正在识别问题并分配客服…",
  searching_knowledge: "正在检索商品与排障资料…",
  checking_order: "正在核对账户与订单信息…",
  preparing_preview: "正在生成待确认预览…",
  processing_action: "正在核对并处理操作请求…",
  withdrawing: "正在处理撤回申请…",
  handoff: "正在记录模拟人工交接…",
  verifying_reply: "正在核对发布结果…",
};

const NODE_PROGRESS_LABELS: Record<string, string> = {
  prepare_state: STAGE_PROGRESS_LABELS.preparing,
  resume_input: STAGE_PROGRESS_LABELS.preparing,
  route_agent: STAGE_PROGRESS_LABELS.routing,
  select_role: STAGE_PROGRESS_LABELS.routing,
  technical: STAGE_PROGRESS_LABELS.searching_knowledge,
  billing: STAGE_PROGRESS_LABELS.checking_order,
  general: STAGE_PROGRESS_LABELS.checking_order,
  run_agent: "正在分析问题并处理请求…",
  cancel_return: STAGE_PROGRESS_LABELS.withdrawing,
  escalation: STAGE_PROGRESS_LABELS.handoff,
  compose_roles: STAGE_PROGRESS_LABELS.verifying_reply,
  update_result: STAGE_PROGRESS_LABELS.verifying_reply,
};

export function progressLabelForEvent(event: { type?: string; stage?: string; name?: string }): string | undefined {
  if (event.type === "stage" && event.stage && Object.hasOwn(STAGE_PROGRESS_LABELS, event.stage)) {
    return STAGE_PROGRESS_LABELS[event.stage];
  }
  if (event.type === "start" && event.name && Object.hasOwn(NODE_PROGRESS_LABELS, event.name)) {
    return NODE_PROGRESS_LABELS[event.name];
  }
  return undefined;
}

export interface OrderAddress {
  country?: string;
  state?: string;
  city?: string;
  address1?: string;
  address2?: string;
  zip?: string;
}

export function formatOrderAddress(address: OrderAddress | null | undefined): string {
  if (!address) return "";
  const country = address.country?.trim() || "";
  const state = address.state?.trim() || "";
  const city = address.city?.trim() || "";
  const line1 = address.address1?.trim() || "";
  const line2 = address.address2?.trim() || "";
  const zip = address.zip?.trim() || "";
  if (country === "中国" || country === "China") {
    const region = [country, state, city && city !== state ? city : ""].filter(Boolean).join(" ");
    const street = [line1, line2].filter(Boolean).join(" ");
    const main = [region, street].filter(Boolean).join(" ");
    return zip ? `${main}（邮编 ${zip}）` : main;
  }
  return [line1, line2, city, state, zip, country].filter(Boolean).join(", ");
}

export function customerText(raw: string) {
  return raw
    .replace(/本轮无法核实操作与请求清单的一致性。/g, "暂时无法确认要办理哪项业务，请核对订单号和商品。")
    .replace(/return requested（已申请退货）/g, "已申请退货")
    .replace(/状态：delivered/g, "状态：已送达")
    .replace(/状态：pending/g, "状态：待处理")
    .replace(/（(?:credit_card|gift_card|paypal)_\d+）/gi, "")
    .replace(/item_id: \d+，/g, "")
    .replace(/brand: /g, "品牌 ").replace(/model: /g, "型号 ").replace(/bundle: /g, "组合 ")
    .replace(/resolution: /g, "分辨率 ").replace(/storage: /g, "存储 ").replace(/zoom: /g, "变焦 ")
    .replace(/Digital Camera|Wireless Earbuds|Office Chair/g, productName)
    .replace(/（操作号 OP-[\w-]+）/g, "")
    .replace(/^操作编号：OP-[\w-]+\n/gm, "")
    .replace(/退货商品（item_id × 数量）：(\d+) × (\d+)$/gm, "退货数量：$2 件")
    .replace(/^退货申请已提交，订单状态为 已申请退货。/m, "已申请退货。你可以在「我的订单」查看申请状态，请保留商品和订单信息。");
}
