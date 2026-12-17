"""Bounded, local-only retrieval planning for the frozen public retail corpus."""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from mcp_tools.evidence_coverage import SPEC, extract_needs, support_map
from mcp_tools.hybrid_retrieval import CANDIDATE_K
from mcp_tools.retail_evidence import EvidenceGroup, needs_order_facts, policy_topic, requirements, unmet
from mcp_tools.retail_knowledge_v2 import load_corpus

MODE = "adaptive"
MAX_QUERY = 4000
MAX_RERANK = 20
DEFAULT_RERANK = 5

_CATALOG = re.compile(r"目录|规格字段|规格维度|型号|编号|产品名称|商品名称|叫什么|有哪些.{0,4}规格|按什么规格|英[文语]名|价格|售价|库存|卖多少|多少钱")
_POLICY = re.compile(r"政策|规则|身份|本人|退款|退货|退换|换货|改单|确认|预览|撤回|取消|付款|支付|礼品卡|订单|待处理|默认地址|交接|转人工|送达|processed|pending|exchange requested", re.I)
_TRACKING = re.compile(r"订单.{0,20}(状态|追踪号|跟踪号|单号|物流)|(?:追踪号|跟踪号)")
_ORDER_LOOKUP = re.compile(r"(?:查|核对|看).{0,18}(?:我的.{0,10}订单|自己的订单|订单.{0,5}#?W\d{7})", re.I)
_POLICY_EXPLANATION = re.compile(r"规则|条件|意味着|能否凭|能否证明|(?:怎么|如何).{0,6}(?:核对|定位|区分|确认)")
_BALANCE = re.compile(r"我.{0,15}(礼品卡|账户).{0,16}(余额|剩|还有多少)")
_SETTLEMENT = re.compile(r"结算时间戳|(?:哪天|什么时候|多久|几个工作日).{0,12}到账|到账.{0,7}(?:时间|几点|哪天)")
_UNKNOWN = re.compile(r"盐雾|学生折扣|节日券|优惠叠加|拆开|拆机|过热保护|恢复出厂|固件|单[只侧].{0,4}(?:无声|出声)|只有一只.{0,4}出声|按键.{0,4}(?:时长|多久)")
_AMBIGUOUS = re.compile(r"搜不到|咋连|连不上|无法连接|配不上|怎么连|排障|专用步骤|PAIR-0[123]", re.I)
_MULTIPLE = re.compile(r"[；;？?。]|并且|以及|分别|同时|另外|又有|各自|不一致|哪个.{0,20}是不是")
_SCOPE_KEY = "host_support_context"
_EARBUDS = "9924732112"


@dataclass(frozen=True)
class Options:
    expand: bool = True
    rerank_limit: int = DEFAULT_RERANK
    coverage: bool = True
    force_rerank: bool = False

    def __post_init__(self):
        if self.rerank_limit not in (0, 5, 10, MAX_RERANK):
            raise ValueError("Invalid adaptive rerank candidate limit")


@dataclass(frozen=True)
class Plan:
    query: str
    products: frozenset[str]
    pairing: bool
    action: str
    mixed: bool
    needs: tuple[dict, ...]
    complex: bool
    required: tuple[EvidenceGroup, ...] = ()


@lru_cache(maxsize=1)
def frozen_evidence():
    return {row["evidence_id"]: row for row in load_corpus()[0]}


@lru_cache(maxsize=1)
def _product_aliases():
    aliases = {}
    for item in frozen_evidence().values():
        if item["scope"] != "public_catalog":
            continue
        product = catalog_product_id(item)
        aliases[product] = {
            alias.strip().casefold() for alias in item["title"].split("/") if alias.strip()
        }
        aliases[product].update(alias.removeprefix("智能").removesuffix("电脑")
                                for alias in tuple(aliases[product]))
    aliases["2696197613"].add("led 灯")
    return aliases


def normalize_query(query: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", query).split())


def _mentions(query: str, alias: str) -> bool:
    if alias.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", query) is not None
    return alias in query


def product_scope(query: str, packet=None) -> frozenset[str]:
    text = normalize_query(query).casefold()
    def matching(fragment):
        return {pid for pid, aliases in _product_aliases().items()
                if _mentions(fragment, pid) or any(_mentions(fragment, alias) for alias in aliases)}
    current = re.split(r"改问|转问|现在问|这次问|这次想问|现在是", text)[-1]
    matches = matching(current) or matching(text)
    if not matches and pairing_scope(packet):
        matches.add(_EARBUDS)
    return frozenset(matches)


def pairing_scope(packet) -> bool:
    return (isinstance(packet, dict) and packet.get("source") == _SCOPE_KEY
            and packet.get("product_id") == _EARBUDS and packet.get("issue") == "bluetooth_pairing"
            and packet.get("enabled") is True and packet.get("scope_state") == "active"
            and packet.get("supported") is True and packet.get("pairing_allowed") is True)


def plan_query(original: str, packet=None, *, technical=False, allow_pairing=False) -> Plan:
    from mcp_tools import retail_market
    from mcp_tools.model_knowledge import detect_single_model

    query = original.strip()
    normalized = normalize_query(query)
    cn_model = detect_single_model(normalized) if retail_market.CN else None
    products = product_scope(normalized, packet)
    pairing = (allow_pairing and products == {_EARBUDS} and not _UNKNOWN.search(normalized)
               and (not _CATALOG.search(normalized) or bool(_AMBIGUOUS.search(normalized))))
    topic = policy_topic(normalized)
    policy = not technical and bool(_POLICY.search(normalized) or topic)
    catalog = bool(products and _CATALOG.search(normalized))
    plan_terms = bool(_TRACKING.search(normalized) and re.search(r"解释|是否|属于|字段|意味着", normalized))
    live = bool(_BALANCE.search(normalized) or _TRACKING.search(normalized)
                or _SETTLEMENT.search(normalized) or _ORDER_LOOKUP.search(normalized))
    order_live = needs_order_facts(normalized, topic) or plan_terms and bool(re.search(r"查|我的|当前", normalized))
    catalog_live = catalog and bool(re.search(r"现价|售价|卖多少|库存|(?:当前|现在).{0,8}(?:价格|报价|有货|在售)", normalized))
    mixed = order_live or catalog_live
    if not query or len(query) > MAX_QUERY:
        action = "clarify"
    elif cn_model is not None and not live and topic not in {"external_refund", "actual_amount"}:
        # In cn-v1 (RR-CN-K2), avoid hardcoded fault-keyword regexes and let
        # BM25 + Dense + RRF + Qwen3-Reranker rank or reject within the 32-row model pool.
        action = "retrieve"
    elif _UNKNOWN.search(normalized) and not (policy and pairing):
        action = "out_of_scope"
    elif topic == "external_refund":
        action = "refuse_external"
    elif _BALANCE.search(normalized) or topic == "actual_amount":
        action = "business_tool"
    elif live and not mixed and not _POLICY_EXPLANATION.search(normalized):
        action = "refuse_external" if _SETTLEMENT.search(normalized) else "business_tool"
    elif technical and not pairing and not catalog and _AMBIGUOUS.search(normalized):
        action = "out_of_scope" if products else "clarify"
    elif pairing or policy or catalog or plan_terms or products and not technical:
        action = "retrieve"
    else:
        action = "clarify"
    needs = tuple(extract_needs(normalized, packet if pairing else None))
    # Clause count is based on content, not a single trailing question mark.
    clauses = [part for part in _MULTIPLE.split(normalized) if part.strip()]
    required = requirements(topic, pairing=pairing, products=products, catalog=catalog,
                            live=action == "business_tool" or order_live, product_live=catalog_live)
    return Plan(query, products, pairing, action, mixed, needs,
                len(products) > 1 or len(needs) > 1 or len(clauses) > 1 or len(required) > 1,
                required)


def catalog_product_id(item: dict) -> str:
    if item.get("scope") != "public_catalog":
        return ""
    # Public catalogue keys are the frozen product identifiers. Support records
    # instead carry product_id as an explicit metadata field.
    evidence_id = str(item.get("evidence_id") or "")
    return evidence_id.removeprefix("RRV2.CAT.") if evidence_id.startswith("RRV2.CAT.") else ""


def adaptive_scope(item: dict, products: frozenset[str]) -> bool:
    return not (products and item.get("scope") == "public_catalog"
                and catalog_product_id(item) not in products)


def _gaps(plan, items):
    covered = set().union(*support_map(plan.needs, items)) if items else set()
    products = {catalog_product_id(item) for item in items if item.get("scope") == "public_catalog"}
    missing_products = sorted(plan.products - products) if _CATALOG.search(plan.query) else []
    return [need for need in plan.needs if need["key"] not in covered], missing_products


def _select_required(groups, items, top_k):
    """Reserve slots for required evidence, preferring the existing ranking on ties."""
    selected = []
    remaining = tuple(g for g in groups if g.ids)
    while remaining and len(selected) < top_k:
        choices = (item for item in items if item not in selected)
        best = max(choices, key=lambda item: sum(item["evidence_id"] in g.ids for g in remaining),
                   default=None)
        if best is None or not any(best["evidence_id"] in g.ids for g in remaining):
            break
        selected.append(best)
        remaining = unmet(remaining, {best["evidence_id"]})
    return (selected + [item for item in items if item not in selected])[:top_k]


def _select(plan, items, top_k):
    chosen = list(items[:top_k])
    for candidate in items[top_k:]:
        missing, products = _gaps(plan, chosen)
        if not missing and not products:
            break
        for index in reversed(range(len(chosen))):
            proposal = chosen[:index] + chosen[index+1:] + [candidate]
            gaps, remaining = _gaps(plan, proposal)
            if ({n["key"] for n in gaps} <= {n["key"] for n in missing}
                    and set(remaining) <= set(products) and len(gaps) + len(remaining) < len(missing) + len(products)):
                chosen = proposal
                break
    return chosen


async def retrieve_adaptive(plan, recall, score, *, top_k, options=Options()):
    """Apply one bounded expansion round, then optionally rerank a prefix."""
    start = time.perf_counter()
    details = dict(strategy=MODE, action=plan.action, rewrite_calls=0, recall_calls=0,
                   rerank_calls=0, rerank_candidates=0, rerank_status="skipped",
                   recall_ms=0.0, rerank_ms=0.0, supplement_queries=0, supplement_added=0,
                   coverage_is_proxy=True, evidence_status="insufficient", fallback=[], ranking_ids=[])
    groups = plan.required if options.coverage else ()
    details.update(required_groups=[g.key for g in groups], covered_groups=[],
                   required_missing=[g.key for g in groups])
    top_k = min(CANDIDATE_K, max(1, top_k))
    if not plan.query or len(plan.query) > MAX_QUERY or options.coverage and plan.action != "retrieve":
        if plan.action in {"clarify", "business_tool"}:
            details["evidence_status"] = "unknown"
        return [], details

    async def fetch(query, k):
        details["recall_calls"] += 1
        now = time.perf_counter()
        try:
            return await recall(query, k)
        except (RuntimeError, TimeoutError):
            details["fallback"].append("recall_unavailable")
            return []
        finally:
            details["recall_ms"] += (time.perf_counter() - now) * 1000

    pool = {}
    for item in await fetch(plan.query, CANDIDATE_K):
        pool.setdefault(item["evidence_id"], item)
    details["initial_count"] = len(pool)
    initial_group_gaps = len(unmet(groups, pool.keys()))
    missing, products = _gaps(plan, list(pool.values())[:top_k])
    details["initial_missing"] = [n["key"] for n in missing] + products
    expansions = []
    if options.expand:
        normalized = normalize_query(plan.query)
        if groups:
            expansions.extend(group.query for group in unmet(groups, pool.keys()) if group.query)
        else:
            if options.coverage:
                expansions.extend(n["query"] for n in missing)
                expansions.extend(product for product in products)
            if plan.complex or not pool:
                expansions.extend(segment.strip() for segment in re.split(r"[；;？?。]", normalized) if segment.strip())
            if normalized != plan.query:
                expansions.append(normalized)
    tried = {normalize_query(plan.query).casefold()}
    for query in expansions:
        key = normalize_query(query).casefold()
        if not key or len(query) > MAX_QUERY or key in tried:
            continue
        if details["supplement_queries"] >= SPEC["supplement_queries"]:
            break
        tried.add(key)
        details["supplement_queries"] += 1
        for item in await fetch(query, SPEC["supplement_k"]):
            if len(pool) >= SPEC["total_candidates"] or details["supplement_added"] >= SPEC["new_candidates"]:
                break
            if item["evidence_id"] not in pool:
                pool[item["evidence_id"]] = item
                details["supplement_added"] += 1

    items = list(pool.values())
    details["supplement_helped"] = len(unmet(groups, pool.keys())) < initial_group_gaps
    ranks = items[0].get("channel_ranks", {}) if items else {}
    top_agreement = ranks.get("dense") == ranks.get("bm25") == 1
    if options.rerank_limit and len(items) > 1 and (options.force_rerank or plan.complex or not top_agreement):
        prefix = items[:options.rerank_limit]
        details.update(rerank_calls=1, rerank_candidates=len(prefix))
        now = time.perf_counter()
        try:
            scores, worker = await score(plan.query, prefix)
            order = sorted(range(len(prefix)), key=lambda i: (-scores[i], i))
            items = [dict(prefix[i], rerank_score=scores[i]) for i in order] + items[len(prefix):]
            details.update(rerank_status="applied", worker=worker)
        except (RuntimeError, ValueError, TimeoutError, OSError) as error:
            details.update(rerank_status="failed")
            details["fallback"].append("rerank_" + type(error).__name__)
        finally:
            details["rerank_ms"] = (time.perf_counter() - now) * 1000

    selected = (_select_required(groups, items, top_k) if groups else
                _select(plan, items, top_k) if options.coverage else items[:top_k])
    missing, products = _gaps(plan, selected)
    gaps = unmet(groups, {item["evidence_id"] for item in selected})
    details.update(covered_groups=[g.key for g in groups if g not in gaps],
                   required_missing=[g.key for g in gaps])
    details.update(candidate_count=len(items), ranking_ids=[i["evidence_id"] for i in items],
                   selected_missing=[n["key"] for n in missing] + products,
                   total_ms=(time.perf_counter() - start) * 1000)
    if groups:
        if not gaps:
            details["evidence_status"] = "complete"
        elif len(gaps) < len(groups):
            details["evidence_status"] = "partial"
        elif not any(group.ids for group in groups):
            details["evidence_status"] = "unknown"
            selected = []
        else:
            selected = []
        return selected, details
    if selected:
        corroborated = any(item.get("channel_ranks", {}).get("bm25") for item in selected)
        covered = bool(plan.pairing or plan.products or corroborated
                       or plan.needs and len(missing) < len(plan.needs))
        if options.coverage and not covered:
            selected = []
        elif options.coverage and (missing or products or plan.mixed):
            details["evidence_status"] = "partial"
        else:
            details["evidence_status"] = "unknown" if options.coverage else "complete"
    return selected, details
