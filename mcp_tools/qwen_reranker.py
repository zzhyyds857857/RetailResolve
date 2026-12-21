"""在既有独立推理环境中运行固定版本的本地相关性模型。"""
from __future__ import annotations

import atexit
import hashlib
import json
import math
import os
import queue
from collections.abc import Mapping
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

if __package__:
    from mcp_tools.qwen_embedding import QwenEmbeddingFunction, ROOT
else:
    from qwen_embedding import QwenEmbeddingFunction, ROOT

REVISION = "e61197ed45024b0ed8a2d74b80b4d909f1255473"
MODEL_FILES = {
    "README.md": (14742, "5bba8c734f6dd3ae48317b4139317e45a7fce48fc55e15670b23a0dd15492ab6"),
    "config.json": (727, "d479c427a9ca5295218063d4f9aca4f297ab4ac27487cca7af42c84643d51ef0"),
    "model.safetensors": (1191588280, "27cd75a405b9c1b46b59abfd88aaa209e6fed2a1972cde9b70e7659537c5e65b"),
    "tokenizer.json": (11422654, "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4"),
    "tokenizer_config.json": (9706, "253153d0738ceb4c668d2eff957714dd2bea0b56de772a9fdccd96cbf517e6a0"),
}
INSTRUCTION = "Given a customer support question in Chinese, retrieve relevant policy or help passages that answer the question"
PREFIX = '<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n'
SUFFIX = '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'


def memory_peak() -> dict[str, float]:
    """读取本进程内存。Linux 的 RSS/PSS 样本来自同一份 smaps_rollup。"""
    if sys.platform == "linux":
        import resource

        stats = {"rss_peak_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024}
        try:
            with Path("/proc/self/smaps_rollup").open(encoding="ascii") as source:
                for line in source:
                    if line.startswith(("Rss:", "Pss:")):
                        stats[line.split(":")[0].lower() + "_mib"] = int(line.split()[1]) / 1024
        except OSError:
            # Some Linux hosts restrict access to smaps. The kernel peak remains available.
            pass
        return stats
    if sys.platform != "win32":
        return {}
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage",
            )
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return {"rss_peak_mib": counters.PeakWorkingSetSize / 2**20,
            "private_peak_mib": counters.PeakPagefileUsage / 2**20}
ALLOWED_DTYPES = ("float32", "bfloat16")
DEFAULT_DTYPE = "float32"
DEFAULT_ATTN = "sdpa"
DEFAULT_BATCH_SIZE = 8
DEFAULT_PREFIX_KV = True
PREFIX_KV_MIN_SHARED_TOKENS = 16


def _default_cpu_threads() -> int:
    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 4
    return min(16, max(1, min(cpus, max(4, cpus // 2))))


def _parse_bounded_int(source: Mapping[str, str], key: str, default: int, *, low: int, high: int) -> int:
    raw = str(source.get(key, "")).strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{key} 必须为 {low} 至 {high} 的整数") from exc
    if not (low <= value <= high):
        raise ValueError(f"{key} 必须为 {low} 至 {high} 的整数")
    return value


def _parse_bool(source: Mapping[str, str], key: str, default: bool) -> bool:
    raw = str(source.get(key, "")).strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{key} 必须为布尔值 (true/false/1/0)")


def resolve_runtime_config(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """解析并校验本地重排推理参数，支持环境变量显式覆盖。"""
    source = os.environ if env is None else env
    dtype = str(source.get("RETAIL_QWEN_DTYPE", "")).strip().lower() or DEFAULT_DTYPE
    if dtype not in ALLOWED_DTYPES:
        raise ValueError(f"RETAIL_QWEN_DTYPE 仅支持 {' / '.join(ALLOWED_DTYPES)}")
    threads = _parse_bounded_int(source, "RETAIL_QWEN_THREADS", _default_cpu_threads(), low=1, high=64)
    batch_size = _parse_bounded_int(source, "RETAIL_QWEN_BATCH_SIZE", DEFAULT_BATCH_SIZE, low=1, high=32)
    prefix_kv = _parse_bool(source, "RETAIL_QWEN_PREFIX_KV", DEFAULT_PREFIX_KV)
    return {
        "dtype": dtype,
        "attn": DEFAULT_ATTN,
        "threads": threads,
        "batch_size": batch_size,
        "prefix_kv": prefix_kv,
    }


def build_spec(runtime: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = dict(runtime) if runtime is not None else resolve_runtime_config()
    return {
        "model": "Qwen/Qwen3-Reranker-0.6B",
        "revision": REVISION,
        "files": MODEL_FILES,
        "instruction": INSTRUCTION,
        "max_length": 1024,
        "dtype": cfg["dtype"],
        "attn": cfg["attn"],
        "threads": cfg["threads"],
        "batch_size": cfg["batch_size"],
        "prefix_kv": cfg["prefix_kv"],
        "scoring": "softmax_no_yes_last_token",
        "prefix": PREFIX,
        "suffix": SUFFIX,
    }


def compute_identity(runtime: Mapping[str, Any] | None = None) -> str:
    return hashlib.sha256(json.dumps(build_spec(runtime), sort_keys=True).encode()).hexdigest()


def longest_common_prefix_length(sequences: list[list[int]]) -> int:
    """计算候选 token 序列的严格公共前缀长度，至少为每条尾部保留 1 个 token。"""
    if len(sequences) < 2:
        return 0
    limit = min(len(seq) for seq in sequences) - 1
    shared = 0
    first = sequences[0]
    while shared < limit and all(seq[shared] == first[shared] for seq in sequences[1:]):
        shared += 1
    return shared


SPEC = build_spec()
IDENTITY = compute_identity()


def verify_model(path: Path) -> None:
    for name, (size, digest) in MODEL_FILES.items():
        target = path / name
        if not target.is_file() or target.stat().st_size != size:
            raise RuntimeError(f"重排模型缓存缺失或大小不符：{name}")
        with target.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                raise RuntimeError(f"重排模型文件哈希不符：{name}")


def validate_scores(scores, count: int) -> list[float]:
    if (not isinstance(scores, list) or len(scores) != count
            or any(type(x) not in (float, int) or not math.isfinite(x) or not 0 <= x <= 1 for x in scores)):
        raise ValueError("重排分数数量或数值无效")
    return scores


def passage_text(item: dict) -> str:
    return str(item.get("title") or "") + "\n" + str(item.get("content") or "")


class QwenReranker(QwenEmbeddingFunction):
    """复用向量进程的串行传输和退出清理，不共享模型权重。"""

    identity = IDENTITY

    def __init__(self, python=None, model_path=None, timeout=180):
        super().__init__(python=python, model_path=model_path or ROOT / "data/models/qwen3-reranker-0.6b", timeout=timeout)

    def score(self, query: str, items: list[dict]) -> list[float]:
        return self._score(query, items, recover=False)[0]

    def score_with_diagnostics(self, query: str, items: list[dict]) -> tuple[list[float], dict]:
        return self._score(query, items, recover=True)

    def _score(self, query: str, items: list[dict], *, recover: bool) -> tuple[list[float], dict]:
        started = time.perf_counter()
        if not isinstance(query, str) or not query.strip() or len(query) > 4000:
            raise ValueError("重排问题必须为1至4000字文本")
        if (len(items) > 80 or any(not isinstance(item, dict) or not str(item.get("content") or "").strip()
                                  or len(passage_text(item)) > 12000 for item in items)):
            raise ValueError("重排候选必须有正文，最多80条且每条不超过12000字")
        with self._lock:
            if self._closed:
                raise RuntimeError("重排器已关闭")
            if not items:
                return [], {}
            acquired = time.perf_counter()
            startup_ms = None
            try:
                if self._process is None:
                    if not self.python.is_file():
                        raise RuntimeError("Qwen独立推理环境不存在")
                    expected_identity = compute_identity(resolve_runtime_config())
                    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                               PYTHONUTF8="1", TOKENIZERS_PARALLELISM="false")
                    self._process = subprocess.Popen(
                        [str(self.python), "-u", str(Path(__file__).resolve()), str(self.model_path)],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        text=True, encoding="utf-8", env=env, cwd=ROOT,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    self._reader = threading.Thread(target=self._read, args=(self._process.stdout,), daemon=True)
                    self._reader.start()
                    if self._receive().get("identity") != expected_identity:
                        raise RuntimeError("重排进程身份不符")
                    startup_ms = (time.perf_counter() - acquired) * 1000
                self._process.stdin.write(json.dumps({"query": query, "passages": [passage_text(i) for i in items]}, ensure_ascii=False) + "\n")
                self._process.stdin.flush()
                reply = self._receive()
                scores = validate_scores(reply.get("scores"), len(items))
                if not recover:
                    return scores, {}
                stats = reply.get("stats")
                diagnostics = dict(stats) if isinstance(stats, dict) else {}
                diagnostics.update(queue_ms=(acquired-started)*1000,
                                   startup_ms=startup_ms, elapsed_ms=(time.perf_counter()-acquired)*1000)
                return scores, diagnostics
            except Exception:
                self._stop()
                if recover:
                    # The previous reader owns its old pipe and has been joined by _stop.
                    self._process = self._reader = None
                    self._replies = queue.Queue()
                    self._closed = False
                    atexit.register(self.close)
                raise


def _extract_kv_pairs(past_kv: Any) -> list[tuple[Any, Any]]:
    if hasattr(past_kv, "layers"):
        return [(layer.keys, layer.values) for layer in past_kv.layers]
    return [past_kv[i] for i in range(len(past_kv))]


def serve(path: Path) -> None:
    runtime = resolve_runtime_config()
    verify_model(path)
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from transformers.cache_utils import DynamicCache

    torch.set_num_threads(runtime["threads"])
    tokenizer = AutoTokenizer.from_pretrained(str(path), local_files_only=True, trust_remote_code=False, padding_side="left")
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token_id = tokenizer.eos_token_id
    dtype = getattr(torch, runtime["dtype"])
    model = AutoModelForCausalLM.from_pretrained(
        str(path),
        local_files_only=True,
        trust_remote_code=False,
        dtype=dtype,
        attn_implementation=runtime["attn"],
    ).eval()
    prefix = tokenizer.encode(PREFIX, add_special_tokens=False)
    suffix = tokenizer.encode(SUFFIX, add_special_tokens=False)
    labels = [tokenizer.convert_tokens_to_ids("no"), tokenizer.convert_tokens_to_ids("yes")]
    limit = SPEC["max_length"] - len(prefix) - len(suffix)
    pad_id = tokenizer.pad_token_id
    batch_size = runtime["batch_size"]
    use_prefix_kv = runtime["prefix_kv"]
    # 仅保留 "no"/"yes" 两行词表投影权重，避免为 15 万词表计算冗余输出。
    label_weight = model.lm_head.weight[labels].detach().to(torch.float32)
    label_bias = model.lm_head.bias[labels].detach().to(torch.float32) if model.lm_head.bias is not None else None

    def project_labels(hidden_2d: Any) -> list[float]:
        logits = torch.nn.functional.linear(hidden_2d.float(), label_weight, label_bias)
        return torch.softmax(logits, dim=-1)[:, 1].tolist()

    def score_batched(encoded: list[list[int]]) -> list[float]:
        out_scores: list[float] = []
        for start in range(0, len(encoded), batch_size):
            chunk = encoded[start : start + batch_size]
            max_len = max(len(seq) for seq in chunk)
            input_ids = torch.full((len(chunk), max_len), pad_id, dtype=torch.long)
            attn_mask = torch.zeros((len(chunk), max_len), dtype=torch.long)
            for idx, seq in enumerate(chunk):
                seq_len = len(seq)
                input_ids[idx, max_len - seq_len :] = torch.tensor(seq, dtype=torch.long)
                attn_mask[idx, max_len - seq_len :] = 1
            with torch.inference_mode():
                hidden = model.model(
                    input_ids=input_ids,
                    attention_mask=attn_mask,
                    use_cache=False,
                ).last_hidden_state[:, -1, :]
                out_scores.extend(project_labels(hidden))
        return out_scores

    def score_with_prefix_kv(encoded: list[list[int]]) -> list[float]:
        shared_len = longest_common_prefix_length(encoded)
        if shared_len < PREFIX_KV_MIN_SHARED_TOKENS:
            return score_batched(encoded)
        shared_ids = torch.tensor([encoded[0][:shared_len]], dtype=torch.long)
        with torch.inference_mode():
            base_out = model.model(
                input_ids=shared_ids,
                attention_mask=torch.ones_like(shared_ids),
                use_cache=True,
            )
            base_pairs = _extract_kv_pairs(base_out.past_key_values)

        out_scores: list[float] = []
        tails = [seq[shared_len:] for seq in encoded]
        for start in range(0, len(tails), batch_size):
            chunk = tails[start : start + batch_size]
            bsz = len(chunk)
            max_tail = max(len(tail) for tail in chunk)
            tail_ids = torch.full((bsz, max_tail), pad_id, dtype=torch.long)
            tail_mask = torch.zeros((bsz, shared_len + max_tail), dtype=torch.long)
            tail_mask[:, :shared_len] = 1
            last_indices: list[int] = []
            for idx, tail in enumerate(chunk):
                tail_len = len(tail)
                tail_ids[idx, :tail_len] = torch.tensor(tail, dtype=torch.long)
                tail_mask[idx, shared_len : shared_len + tail_len] = 1
                last_indices.append(tail_len - 1)

            cache = DynamicCache()
            for layer_idx, (k, v) in enumerate(base_pairs):
                cache.update(
                    k.expand(bsz, -1, -1, -1).contiguous(),
                    v.expand(bsz, -1, -1, -1).contiguous(),
                    layer_idx,
                )
            pos_ids = torch.arange(shared_len, shared_len + max_tail, dtype=torch.long).unsqueeze(0).expand(bsz, -1)
            with torch.inference_mode():
                hidden = model.model(
                    input_ids=tail_ids,
                    attention_mask=tail_mask,
                    position_ids=pos_ids,
                    past_key_values=cache,
                    use_cache=False,
                ).last_hidden_state
                row_idx = torch.arange(bsz, dtype=torch.long)
                col_idx = torch.tensor(last_indices, dtype=torch.long)
                out_scores.extend(project_labels(hidden[row_idx, col_idx]))
        return out_scores

    print(json.dumps({"identity": compute_identity(runtime)}), flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            passages = request["passages"]
            encoded, truncated, lengths = [], 0, []
            for passage in passages:
                text = f'<Instruct>: {INSTRUCTION}\n<Query>: {request["query"]}\n<Document>: {passage}'
                tokens = tokenizer.encode(text, add_special_tokens=False)
                truncated += int(len(tokens) > limit)
                seq = prefix + tokens[:limit] + suffix
                encoded.append(seq)
                lengths.append(len(seq))
            scores = score_with_prefix_kv(encoded) if (use_prefix_kv and len(encoded) >= 2) else score_batched(encoded)
            stats = {"truncated_pairs": truncated, "token_lengths": lengths, "runtime": runtime}
            stats.update(memory_peak())
            print(json.dumps({"scores": validate_scores(scores, len(passages)), "stats": stats}), flush=True)
        except Exception as exc:
            print(json.dumps({"error": str(exc)}), flush=True)
            return


if __name__ == "__main__":
    try:
        serve(Path(sys.argv[1]))
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), flush=True)
        sys.exit(1)
