// Render only known sandbox labels. Keep the signed publication and confirmation input unchanged.
const products: Record<string, string> = {
  "LED Light Bulb": "LED 灯泡", "Garden Hose": "花园水管",
  "Office Chair": "办公椅", "Digital Camera": "数码相机", "Wireless Earbuds": "无线耳机",
  "Bluetooth Speaker": "蓝牙音箱", "Smart Watch": "智能手表", "Coffee Maker": "咖啡机",
};
export const productName = (name: string) => Object.hasOwn(products, name) ? products[name] : name;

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
