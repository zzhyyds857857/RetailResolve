"""One explicitly approved DeepSeek connectivity probe, separate from Agent code."""
from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
import importlib.metadata
import json
import logging
import os
import socket
import ssl

from anthropic import AsyncAnthropic
import certifi
import httpx

from evaluation.harness import final_live_recovery as recovery
from evaluation.harness.final_live_transport import (
    ENDPOINT, MODEL, RESPONSE_MODELS, Observation, ProviderFailure, new_http, new_transport,
)


PROMPT = "Reply exactly OK."
MAX_TOKENS = 8
INPUT_UPPER = 512
RESERVED = Decimal("0.001088")
VERSIONS = {"anthropic": "0.40.0", "httpx": "0.28.1", "httpcore": "1.0.9", "certifi": "2026.7.22"}


class DiagnosticWire(httpx.AsyncBaseTransport):
    def __init__(self, delegate, observation, key):
        self.delegate, self.observation, self.key = delegate, observation, key

    async def handle_async_request(self, request):
        expected = {
            "model": MODEL, "max_tokens": MAX_TOKENS, "temperature": 0,
            "messages": [{"role": "user", "content": PROMPT}], "thinking": {"type": "disabled"},
        }
        recovery.require(not self.observation.transport_calls and request.method == "POST"
                         and str(request.url) == ENDPOINT + "/v1/messages"
                         and request.headers.get("x-api-key") == self.key and "authorization" not in request.headers
                         and json.loads(request.content) == expected, "diagnostic_request_outside_scope")
        response, _, _ = await self.observation.read(self.delegate, request, self.key)
        self.observation.stage = "sdk_response"
        return response

    async def aclose(self):
        await self.delegate.aclose()


def empty_ledger(folder, proof, simulated):
    folder.mkdir(mode=0o700)
    recovery.sync(folder.parent)
    recovery.save(folder / "reserved.json", {
        "case": "D0", "proof": proof, "simulation": simulated, "model": MODEL,
        "max_tokens": MAX_TOKENS, "input_upper": INPUT_UPPER, "reserved_cny": str(RESERVED),
        "slot_cap_cny": str(recovery.CAPS["D0"]),
    })


async def diagnostic(folder, proof, key, delegate, *, simulated):
    recovery.require(simulated == isinstance(delegate, httpx.MockTransport), "invalid_diagnostic_transport")
    empty_ledger(folder, proof, simulated)
    observation = Observation()
    wire = DiagnosticWire(delegate, observation, key)
    result = {"case": "D0", "simulation": simulated, "status": "FAIL", "text": None,
              "usage": None, "local_cny": str(RESERVED), "supplier_accounting_complete": False}
    error = None
    accounting = "conservative_upper_bound"
    try:
        async with new_http(wire) as http:
            async with AsyncAnthropic(api_key=key, auth_token="", base_url=ENDPOINT, max_retries=0,
                                      http_client=http) as client:
                reply = await client.messages.create(model=MODEL, max_tokens=MAX_TOKENS, temperature=0,
                                                     messages=[{"role": "user", "content": PROMPT}],
                                                     extra_body={"thinking": {"type": "disabled"}})
        usage = observation.usage
        result["usage"] = usage
        # Only the fixed, approved synthetic response can enter the diagnostic log.
        text_blocks = [getattr(block, "text", "") for block in reply.content if block.type == "text"]
        text = "".join(text_blocks).strip()
        if text == "OK":
            result["text"] = text
        if (text != "OK" or len(text_blocks) != len(reply.content) or str(reply.model).lower() not in RESPONSE_MODELS
                or reply.stop_reason != "end_turn" or not usage or
                usage["input_tokens"] + usage["cache_read_input_tokens"] > INPUT_UPPER
                or not 0 < usage["output_tokens"] <= MAX_TOKENS):
            observation.failure = "diagnostic_response_outside_scope"
            raise ProviderFailure(observation.failure)
        peak = (Decimal(2) * usage["input_tokens"] + Decimal("0.04") * usage["cache_read_input_tokens"]
                + Decimal(8) * usage["output_tokens"]) / 1_000_000
        result.update(status="VALID_RESPONSE_PENDING_SUPPLIER", local_cny=format(peak, "f"))
        accounting = "verified_usage_peak_estimate"
    except (Exception, asyncio.CancelledError) as exc:
        error = exc
        if observation.failure is None:
            observation.failure = "diagnostic_cancelled" if isinstance(exc, asyncio.CancelledError) else "sdk_failure_unknown"
        if observation.usage is not None:
            result["usage"] = observation.usage
        if isinstance(exc, asyncio.CancelledError):
            raise
    finally:
        result["sdk_transport_attempts"] = observation.transport_calls
        result["diagnostics"] = observation.audit(error, accounting=accounting)
        recovery.save(folder / "result.json", result)
    return result


def preflight():
    versions = {name: importlib.metadata.version(name) for name in VERSIONS}
    recovery.require(versions == VERSIONS, "diagnostic_dependency_mismatch")
    host = httpx.URL(ENDPOINT).host
    try:
        with socket.create_connection((host, 443), timeout=8) as stream:
            with ssl.create_default_context(cafile=certifi.where()).wrap_socket(stream, server_hostname=host):
                pass
    except OSError:
        raise recovery.RecoveryDenied("diagnostic_tls_preflight_failed") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviewed-sha", required=True)
    parser.add_argument("--reviewed-tree", required=True)
    parser.add_argument("--check-recovery", action="store_true")
    recovery.evidence_arguments(parser)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        proof = recovery.checkout(args.reviewed_sha, args.reviewed_tree)
        if args.check_recovery:
            with recovery.admit("D0", proof, args.history, args.reconciliations, None, check_only=True) as (_, report):
                print(json.dumps(report))
            return 0
        recovery.same_day(args.price_checked_on, args.price_table)
        recovery.require(not any(os.getenv(n) for n in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "DEEPSEEK_API_KEY")),
                         "unset_ambient_provider_credentials")
        key = os.environ.pop(recovery.KEY_ENV, "").strip()
        recovery.require(bool(key), "missing_secure_provider_key")
        preflight()
        with recovery.admit("D0", proof, args.history, args.reconciliations, args.approve_paid) as (root, slot):
            folder = root / "D0"
            result = asyncio.run(diagnostic(folder, proof, key, new_transport(), simulated=False))
            usable = result["status"] == "VALID_RESPONSE_PENDING_SUPPLIER" and result["sdk_transport_attempts"] == 1
            recovery.save(slot / "outcome.json", {
                "case": "D0", "usable": usable, "local_cny": result["local_cny"],
                "result_sha256": recovery.digest(folder / "result.json"),
            })
        print(json.dumps({"case": "D0", "status": result["status"],
                          "sdk_transport_attempts": result["sdk_transport_attempts"]}))
        return 0 if usable else 1
    except recovery.RecoveryDenied as error:
        print(json.dumps({"status": "BLOCKED", "reason": str(error)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
