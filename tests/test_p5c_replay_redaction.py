import pytest

from web.export_p5c_replays import redact_text, tracking_ids


@pytest.mark.parametrize(("value", "expected"), [
    ("DEMO-TRACK-12", {"DEMO-TRACK-12"}),
    (["DEMO-TRACK-12", None, "", "   ", "DEMO-TRACK-12", "DEMO-TRACK-123"],
     {"DEMO-TRACK-12", "DEMO-TRACK-123"}),
    (None, set()),
    ("", set()),
    ([], set()),
])
def test_tracking_ids_extract_only_nonempty_strings(value, expected):
    assert tracking_ids(value) == expected


@pytest.mark.parametrize("value", [0, {"value": "DEMO-TRACK-12"}, [False], [["DEMO-TRACK-12"]]])
def test_unexpected_tracking_id_type_refuses_export(value):
    with pytest.raises(ValueError, match="Unexpected tracking_id value type"):
        tracking_ids(value)


def test_tracking_members_are_redacted_individually_and_longest_first():
    values = tracking_ids(["DEMO-TRACK-12", "DEMO-TRACK-123"])
    user_message = "What happened to DEMO-TRACK-12?"
    assistant_message = "Parcels DEMO-TRACK-123 and DEMO-TRACK-12. Order #W123, item 456, 226.49 USD."
    assert redact_text(user_message, values) == "What happened to [已脱敏]?"
    assert redact_text(assistant_message, values) == (
        "Parcels [已脱敏] and [已脱敏]. Order #W123, item 456, 226.49 USD."
    )


def test_existing_identity_email_and_payment_redaction_still_works():
    text = "Demo Customer, demo_customer, demo@example.test, paypal_5432"
    assert redact_text(text, {"Demo Customer", "demo_customer"}) == (
        "[已脱敏], [已脱敏], [邮箱已脱敏], [支付账户已脱敏]"
    )


def test_v120_exporter_partitions_turns_and_verifies_sha256sums(tmp_path):
    import hashlib
    from web.export_v120_replays import partition_settles, verify_sha256sums

    journal = [
        {"event": "INIT"},
        {"event": "SETTLE", "stage": "plan"},
        {"event": "SETTLE", "stage": "intent"},
        {"event": "SETTLE", "stage": "roles"},
        {"event": "SETTLE", "stage": "plan"},
        {"event": "SETTLE", "stage": "roles"},
        {"event": "SETTLE", "stage": "plan"},
        {"event": "SETTLE", "stage": "roles"},
        {"event": "SETTLE", "stage": "confirm"},
        {"event": "SETTLE", "stage": "plan"},
        {"event": "SETTLE", "stage": "roles"},
        {"event": "SETTLE", "stage": "plan"},
        {"event": "SETTLE", "stage": "retrieval"},
        {"event": "SETTLE", "stage": "roles"},
    ]
    r1_turns, k4_turns = partition_settles(journal)
    assert [len(t) for t in r1_turns] == [3, 2, 2, 3]
    assert [len(t) for t in k4_turns] == [3]

    sample = b'{"ok": true}\n'
    (tmp_path / "sample.json").write_bytes(sample)
    good = hashlib.sha256(sample).hexdigest()
    (tmp_path / "SHA256SUMS").write_text(f"{good}  sample.json\n", encoding="utf-8")
    _, verified = verify_sha256sums(tmp_path)
    assert verified == {"sample.json": good}

    (tmp_path / "sample.json").write_bytes(b'{"tampered": true}\n')
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_sha256sums(tmp_path)
