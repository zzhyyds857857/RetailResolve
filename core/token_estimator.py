"""Local context estimates. The retail ledger owns the independent cost upper bound."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit

MODEL = "deepseek-flash"
REVISION = "314113f8a7dadb388215396ba5fbee2c610a04d6"
TOKENIZER_SHA256 = "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b"
ADAPTER = f"deepseek-v4.1-flash@{REVISION}:anthropic-semantic-json-v1"
DEFAULT_RATIO = 3.0


def input_parts(body):
    # Include all text, content blocks and schema. This is an approximation of
    # the hosted endpoint's server-side message rendering.
    return [body.get("system") or "", body.get("messages") or [], body.get("tools") or []]


def input_characters(body):
    return len(json.dumps(input_parts(body), ensure_ascii=False))


def input_usage(usage):
    def read(name, default=None):
        return usage.get(name, default) if isinstance(usage, dict) else getattr(usage, name, default)

    parts = (read("input_tokens"), read("cache_read_input_tokens", 0) or 0,
             read("cache_creation_input_tokens", 0) or 0)
    if not all(type(x) is int and x >= 0 for x in parts) or not sum(parts):
        return None
    return sum(parts)


@dataclass(frozen=True)
class TokenEstimate:
    tokens: int
    estimator: str
    adapter: str
    calibration: str | None
    fallback: str | None
    elapsed_ms: float
    soft_tokens: int | None = None


class CharacterEstimator:
    def __init__(self, ratio=DEFAULT_RATIO, fallback=None):
        if not math.isfinite(ratio) or ratio <= 0:
            raise ValueError("invalid character ratio")
        self.ratio = ratio
        self.fallback = fallback

    def estimate(self, body):
        start = perf_counter()
        count = max(1, int(input_characters(body) / self.ratio))
        return TokenEstimate(count, "characters", "anthropic-input-fields", None, self.fallback,
                             (perf_counter() - start) * 1000)


class ModelTokenizerEstimator:
    identity = ADAPTER

    def __init__(self, path: Path):
        from tokenizers import Tokenizer

        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != TOKENIZER_SHA256:
                raise ValueError("tokenizer digest mismatch")
        self._tokenizer = Tokenizer.from_file(str(path))

    def estimate(self, body):
        start = perf_counter()
        if body.get("model") != MODEL:
            return CharacterEstimator(fallback="model_mismatch").estimate(body)
        try:
            payload = json.dumps(input_parts(body), ensure_ascii=False, separators=(",", ":"))
            # No executable upstream template, profile-specific calibrated overhead
            # accounts for the observed difference to provider Usage.
            count = len(self._tokenizer.encode(payload, add_special_tokens=False).ids)
            if count <= 0:
                raise ValueError("nonpositive token count")
        except Exception:
            return CharacterEstimator(fallback="tokenization_failed").estimate(body)
        return TokenEstimate(count, "tokenizer_approximate", self.identity, None, None,
                             (perf_counter() - start) * 1000)


@dataclass(frozen=True)
class Calibration:
    model: str
    adapter: str
    version: str
    factor: float
    upper_factor: float
    max_raw_tokens: int | None = None


class CalibratedTokenizerEstimator:
    def __init__(self, tokenizer, calibration: Calibration):
        if (calibration.model != MODEL or getattr(tokenizer, "identity", None) != calibration.adapter
                or not calibration.version or not 0 < calibration.factor <= calibration.upper_factor
                or not math.isfinite(calibration.upper_factor)):
            raise ValueError("calibration is invalid or incompatible")
        self.tokenizer, self.calibration = tokenizer, calibration

    def estimate(self, body):
        start = perf_counter()
        raw = self.tokenizer.estimate(body)
        if raw.fallback:
            return raw
        count = math.ceil(raw.tokens * self.calibration.factor)
        upper = math.ceil(raw.tokens * self.calibration.upper_factor)
        if self.calibration.max_raw_tokens is not None and raw.tokens > self.calibration.max_raw_tokens:
            return TokenEstimate(raw.tokens, raw.estimator, raw.adapter, self.calibration.version,
                                 "outside_calibration_length", (perf_counter() - start) * 1000)
        return TokenEstimate(count, "calibrated_tokenizer_approximate", raw.adapter,
                             self.calibration.version, None, (perf_counter() - start) * 1000, upper)


def product_estimator(model, base_url, path):
    try:
        url = urlsplit(base_url or "")
    except ValueError:
        return CharacterEstimator(fallback="unsupported_endpoint_or_model")
    if (model != MODEL or url.scheme != "https" or url.netloc != "api.deepseek.com"
            or url.path.rstrip("/") != "/anthropic"):
        return CharacterEstimator(fallback="unsupported_endpoint_or_model")
    if not path:
        return CharacterEstimator(fallback="tokenizer_not_configured")
    try:
        return ModelTokenizerEstimator(Path(path))
    except (ImportError, OSError, ValueError):
        return CharacterEstimator(fallback="tokenizer_unavailable_or_unverified")


def qualified_estimator(estimator):
    # Frozen 2,205-row grouped benchmark. Product defaults remain legacy.
    if not isinstance(estimator, ModelTokenizerEstimator):
        return None
    return CalibratedTokenizerEstimator(estimator, Calibration(
        MODEL, ADAPTER, "p2-scenario-holdout-v1", 0.9396782009070013, 1.0698757763975155,
        max_raw_tokens=12785,
    ))
