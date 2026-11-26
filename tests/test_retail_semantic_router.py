"""The optional router uses the configured worker without taking shared ownership."""
from __future__ import annotations

import json

import numpy as np
import pytest

from core import retail_semantic_router as routing


@pytest.mark.parametrize("shared", [False, True])
def test_semantic_worker_paths_and_lifecycle(tmp_path, monkeypatch, shared):
    created = []

    class Encoder:
        def __init__(self, **settings):
            self.settings = settings
            self.closed = False
            created.append(self)

        def __call__(self, inputs):
            assert inputs == ["用户消息：查看政策"]
            return np.eye(1, 1024)

        def close(self):
            self.closed = True

    monkeypatch.setattr(routing, "QwenEmbeddingFunction", Encoder)
    labels = list(routing.LABEL_ROLES)
    bias = [float(label == "query") for label in labels]
    artifact = tmp_path / "model.json"
    artifact.write_text(json.dumps({
        "version": "unit", "format_version": routing.MESSAGE_FORMAT_VERSION,
        "encoder_identity": routing.IDENTITY, "labels": labels, "accepted_labels": ["query"],
        "weights": np.zeros((1024, len(labels))).tolist(), "bias": bias,
        "reference_labels": labels, "reference_vectors": np.tile(np.eye(1, 1024), (len(labels), 1)).tolist(),
        "score_threshold": 0.75, "margin_threshold": 0.5, "similarity_threshold": 0.8,
    }), encoding="utf-8")
    expected = {"python": tmp_path / "bin/python", "model_path": tmp_path / "snapshot", "timeout": 90}
    worker = Encoder(**expected) if shared else None
    router = routing.RetailSemanticRouter(artifact, encoder=worker, owns_encoder=not shared,
                                          qwen_python=expected["python"], qwen_model_path=expected["model_path"])

    assert len(created) == int(shared)
    assert router.classify("查看政策")["path"] == "local"
    assert router.classify("查看政策", state={"pending": True})["reason"] == "state_conflict"
    assert len(created) == 1 and created[0].settings == expected
    router.close()
    assert created[0].closed != shared
