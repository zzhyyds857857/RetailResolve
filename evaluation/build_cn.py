"""Build a product-only derivative of the MIT regional fixture, never its tasks."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

SOURCE = "48c18ecd58b4159ee6e9220e14f19c1f22c387b76acf888f0849cddae29a9933"
MODELS = ("AirPods 4", "AirPods Pro 2", "HomePod mini", "HomePod 2", "Archer AX55", "Archer AX73")


def build(raw):
    if sha256(raw).hexdigest() != SOURCE:
        raise ValueError("Expected the pinned zh regional Retail JSON")
    data = json.loads(raw)["database"]
    orders = data["orders"]
    template = orders["#W4689314"]
    for index, model in enumerate(MODELS):
        pid, sku, oid = str(9800000100 + index), str(9800000200 + index), f"#W980000{index}"
        name = ("无线耳机", "智能音箱", "家用路由器")[index // 2]
        price = 899 + 100 * index
        options = {"brand": "Apple" if index < 4 else "TP-Link", "model": model}
        variants = {}
        for number, delta in enumerate((0, 30, -20)):
            vid = str(int(sku) + 100 * number)
            variants[vid] = dict(item_id=vid, price=price + delta, available=True,
                                 options=dict(options, bundle=("标准", "模拟组合 A", "模拟组合 B")[number]))
        data["products"][pid] = dict(product_id=pid, name=name, variants=variants)
        order = deepcopy(template)
        order.update(order_id=oid, fulfillments=[{"item_ids": [sku], "tracking_id": []}], items=[dict(name=name, product_id=pid, item_id=sku, price=price,
                                               options=variants[sku]["options"])])
        order["payment_history"][0]["amount"] = price
        orders[oid] = order
        data["users"][order["user_id"]]["orders"].append(oid)
    for order in orders.values():
        order["currency"] = "CNY"
        for payment in order["payment_history"]:
            payment["currency"] = "CNY"
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


if __name__ == "__main__":
    import sys

    seed = build(Path(sys.argv[1]).read_bytes())
    with Path(sys.argv[2]).open("xb") as output:
        output.write(seed)
    print(sha256(seed).hexdigest())
