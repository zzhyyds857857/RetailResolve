"""Unit tests for Stage 3 isolated acceptance admission guards (deploy/acceptance/verify_multi.py)."""
from __future__ import annotations

import pytest

from deploy.acceptance.verify_multi import (
    DEFAULT_DB,
    DEFAULT_PROJECT,
    EXPECTED_BACKEND_IMAGE,
    EXPECTED_DATASET,
    EXPECTED_FIXTURE_BASE_URL,
    EXPECTED_SEED_SHA256,
    EXPECTED_TEST_API_KEY,
    AdmissionGuardError,
    MultiAcceptance,
    validate_container_specs,
)


def _valid_specs():
    net_internal = "retailresolve-multi-acceptance-internal"
    net_edge = "retailresolve-multi-acceptance-edge"

    def _backend(vol_name: str) -> dict:
        return {
            "State": {"Running": True},
            "Config": {
                "Image": EXPECTED_BACKEND_IMAGE,
                "Labels": {"com.docker.compose.project": DEFAULT_PROJECT},
                "Env": [
                    f"RETAIL_DATASET={EXPECTED_DATASET}",
                    "RETAIL_RUNTIME_PROFILE=lite",
                    "RETAIL_POSTGRES_EXECUTOR=1",
                    f"ANTHROPIC_BASE_URL={EXPECTED_FIXTURE_BASE_URL}",
                    f"ANTHROPIC_API_KEY={EXPECTED_TEST_API_KEY}",
                    "LANGSMITH_TRACING=false",
                    "LANGCHAIN_TRACING_V2=false",
                    f"RETAIL_POSTGRES_DSN=postgresql://retailresolve:pg-secret-pw@postgres:5432/{DEFAULT_DB}",
                ],
            },
            "NetworkSettings": {"Networks": {net_internal: {}}},
            "Mounts": [
                {"Type": "volume", "Name": vol_name, "Destination": "/app/runtime"},
            ],
        }

    containers = {
        "postgres": {
            "State": {"Running": True},
            "Config": {
                "Labels": {"com.docker.compose.project": DEFAULT_PROJECT},
                "Env": [
                    f"POSTGRES_DB={DEFAULT_DB}",
                    "POSTGRES_USER=retailresolve",
                    "POSTGRES_PASSWORD=pg-secret-pw",
                ],
            },
            "NetworkSettings": {"Networks": {net_internal: {}}},
            "Mounts": [
                {
                    "Type": "volume",
                    "Name": "retailresolve-multi-acceptance-pgdata",
                    "Destination": "/var/lib/postgresql/data",
                }
            ],
        },
        "backend-a": _backend("retailresolve-multi-acceptance-runtime-a"),
        "backend-b": _backend("retailresolve-multi-acceptance-runtime-b"),
        "frontend": {
            "State": {"Running": True},
            "Config": {"Labels": {"com.docker.compose.project": DEFAULT_PROJECT}},
            "NetworkSettings": {
                "Networks": {net_internal: {}, net_edge: {}},
                "Ports": {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8083"}]},
            },
        },
        "llm-fixture": {
            "State": {"Running": True},
            "Config": {"Labels": {"com.docker.compose.project": DEFAULT_PROJECT}},
            "NetworkSettings": {
                "Networks": {net_internal: {}, net_edge: {}},
                "Ports": {"9000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "19091"}]},
            },
        },
    }
    networks = {net_internal: True, net_edge: False}
    return containers, networks


def test_valid_isolated_acceptance_specs_pass():
    containers, networks = _valid_specs()
    summary = validate_container_specs(
        containers=containers,
        network_internal=networks,
        base_url="http://127.0.0.1:8083",
        fixture_url="http://127.0.0.1:19091",
    )
    assert summary["project"] == DEFAULT_PROJECT
    assert summary["db"] == DEFAULT_DB
    assert summary["web_port"] == 8083
    assert summary["fixture_port"] == 19091


@pytest.mark.parametrize(
    "formal_project",
    ["retailresolve-product-lite", "retailresolve-product-full", "retailresolve-product-multi"],
)
def test_rejects_formal_project_and_protects_from_kill(formal_project):
    containers, networks = _valid_specs()
    containers["backend-a"]["Config"]["Labels"]["com.docker.compose.project"] = formal_project
    with pytest.raises(AdmissionGuardError, match="formal deployment project"):
        validate_container_specs(
            containers=containers,
            network_internal=networks,
            base_url="http://127.0.0.1:8083",
            fixture_url="http://127.0.0.1:19091",
        )


@pytest.mark.parametrize("formal_db", ["retailresolve", "retailresolve_cn", "retailresolve_cn_full", "retailresolve_cn_multi"])
def test_rejects_formal_database(formal_db):
    containers, networks = _valid_specs()
    containers["postgres"]["Config"]["Env"] = [f"POSTGRES_DB={formal_db}", "POSTGRES_USER=retailresolve"]
    with pytest.raises(AdmissionGuardError, match="isolated acceptance database"):
        validate_container_specs(
            containers=containers,
            network_internal=networks,
            base_url="http://127.0.0.1:8083",
            fixture_url="http://127.0.0.1:19091",
        )


def test_rejects_formal_volumes():
    containers, networks = _valid_specs()
    containers["postgres"]["Mounts"][0]["Name"] = "retailresolve-product-multi-pgdata"
    with pytest.raises(AdmissionGuardError, match="forbidden formal/protected volume"):
        validate_container_specs(
            containers=containers,
            network_internal=networks,
            base_url="http://127.0.0.1:8083",
            fixture_url="http://127.0.0.1:19091",
        )


def test_rejects_real_model_url_without_leaking_credentials():
    containers, networks = _valid_specs()
    secret_url = "https://billing-user:TOP_SECRET_PASS_991@api.deepseek.com/anthropic?token=LEAK_TOKEN_882"
    containers["backend-a"]["Config"]["Env"] = [
        f"ANTHROPIC_BASE_URL={secret_url}" if e.startswith("ANTHROPIC_BASE_URL=") else e
        for e in containers["backend-a"]["Config"]["Env"]
    ]
    with pytest.raises(AdmissionGuardError) as exc_info:
        validate_container_specs(
            containers=containers,
            network_internal=networks,
            base_url="http://127.0.0.1:8083",
            fixture_url="http://127.0.0.1:19091",
        )
    msg = str(exc_info.value)
    assert "api.deepseek.com" in msg
    assert "TOP_SECRET_PASS_991" not in msg
    assert "billing-user" not in msg
    assert "LEAK_TOKEN_882" not in msg


def test_rejects_real_api_key_without_leaking_key():
    containers, networks = _valid_specs()
    fake_real_key = "sk-live-do-not-print-secret-12345"
    containers["backend-b"]["Config"]["Env"] = [
        f"ANTHROPIC_API_KEY={fake_real_key}" if e.startswith("ANTHROPIC_API_KEY=") else e
        for e in containers["backend-b"]["Config"]["Env"]
    ]
    with pytest.raises(AdmissionGuardError) as exc_info:
        validate_container_specs(
            containers=containers,
            network_internal=networks,
            base_url="http://127.0.0.1:8083",
            fixture_url="http://127.0.0.1:19091",
        )
    assert fake_real_key not in str(exc_info.value)


def test_rejects_wrong_target_urls_without_leaking_credentials():
    containers, networks = _valid_specs()
    with pytest.raises(AdmissionGuardError) as exc_info:
        validate_container_specs(
            containers=containers,
            network_internal=networks,
            base_url="http://admin:WEB_SECRET_777@127.0.0.1:8082?k=QS_SECRET",
            fixture_url="http://127.0.0.1:19091",
        )
    msg = str(exc_info.value)
    assert "WEB_SECRET_777" not in msg
    assert "QS_SECRET" not in msg

    with pytest.raises(AdmissionGuardError) as exc_info2:
        validate_container_specs(
            containers=containers,
            network_internal=networks,
            base_url="http://127.0.0.1:8083",
            fixture_url="http://ops:FIX_SECRET_555@127.0.0.1:19090?k=QS_FIX",
        )
    msg2 = str(exc_info2.value)
    assert "FIX_SECRET_555" not in msg2
    assert "QS_FIX" not in msg2


def test_rejects_non_internal_backend_network():
    containers, networks = _valid_specs()
    networks["retailresolve-multi-acceptance-internal"] = False
    with pytest.raises(AdmissionGuardError, match="non-internal network"):
        validate_container_specs(
            containers=containers,
            network_internal=networks,
            base_url="http://127.0.0.1:8083",
            fixture_url="http://127.0.0.1:19091",
        )


def test_preflight_guard_rejects_non_initial_business_state_before_writes(monkeypatch):
    containers, networks = _valid_specs()
    runner = MultiAcceptance(
        env_file=".env.acceptance.dummy",
        base_url="http://127.0.0.1:8083",
        fixture_url="http://127.0.0.1:19091",
    )
    monkeypatch.setattr(runner, "_inspect_service", lambda svc: containers[svc])
    monkeypatch.setattr(runner, "_inspect_network_internal", lambda name: networks[name])

    class _HealthResp:
        status_code = 200

        @staticmethod
        def json():
            return {"status": "ok"}

    monkeypatch.setattr(runner.fixture, "get", lambda path: _HealthResp())

    def fake_psql(query: str) -> str:
        if "retail.meta" in query:
            return f"dataset_id=cn-v1\ncurrency=CNY\nseed_sha256={EXPECTED_SEED_SHA256}"
        if "#W8770097" in query and "status || '|' || version" in query:
            return "cancelled|2"
        return "0"

    monkeypatch.setattr(runner, "psql", fake_psql)
    with pytest.raises(AdmissionGuardError, match="not in clean initial state"):
        runner.preflight_guard()
    runner.fixture.close()
