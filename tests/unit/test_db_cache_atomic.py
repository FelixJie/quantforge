"""Atomic multi-key cache persistence tests."""
from __future__ import annotations

import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor

from quantforge.data.storage import db_cache


def _use_temp_db(monkeypatch, tmp_path):
    monkeypatch.setattr(db_cache, "_DB_DIR", tmp_path)
    monkeypatch.setattr(db_cache, "_DB_PATH", tmp_path / "cache.db")
    monkeypatch.setattr(db_cache, "_local", threading.local())


def test_set_many_commits_all_entries(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    ok = db_cache.set_many([
        ("portfolio", {"cash": 900.0}, 3600, "quant_paper"),
        ("trades", [{"side": "buy"}], 3600, "quant_paper"),
    ])
    assert ok is True
    assert db_cache.get("portfolio", 3600) == {"cash": 900.0}
    assert db_cache.get("trades", 3600) == [{"side": "buy"}]


def test_set_many_rolls_back_every_entry_when_one_write_fails(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    conn = db_cache._conn()
    conn.execute("""
        CREATE TRIGGER reject_bad_key BEFORE INSERT ON cache_entries
        WHEN NEW.key = 'bad'
        BEGIN SELECT RAISE(ABORT, 'forced test failure'); END;
    """)

    ok = db_cache.set_many([
        ("good", {"should": "rollback"}, 3600, "test"),
        ("bad", {"force": "failure"}, 3600, "test"),
    ])

    assert ok is False
    assert db_cache.get("good", 3600) is None
    assert db_cache.get("bad", 3600) is None


def _counter_update(current):
    current_value = (current.get("counter") or {}).get("value", 0)
    updated = {"counter": {"value": current_value + 1}}
    return updated, {"value": current_value + 1}


def _atomic_call(key: str, request_hash: str):
    return db_cache.atomic_update_json(
        ["counter"],
        _counter_update,
        idempotency_key=key,
        request_hash=request_hash,
        ttl_seconds=3600,
        category="test",
    )


def test_atomic_update_json_applies_once_and_returns_duplicate(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    digest = hashlib.sha256(b"order-1").hexdigest()

    first = _atomic_call("order-1", digest)
    retry = _atomic_call("order-1", digest)

    assert first["status"] == "applied"
    assert first["result"] == {"value": 1}
    assert retry["status"] == "duplicate"
    assert retry["result"] == {"value": 1}
    assert db_cache.get("counter", 3600) == {"value": 1}


def test_atomic_update_json_rejects_key_reuse_with_different_request(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    first_hash = hashlib.sha256(b"order-original").hexdigest()
    changed_hash = hashlib.sha256(b"order-changed").hexdigest()

    assert _atomic_call("stable-order-id", first_hash)["status"] == "applied"
    conflict = _atomic_call("stable-order-id", changed_hash)

    assert conflict["status"] == "conflict"
    assert db_cache.get("counter", 3600) == {"value": 1}


def test_atomic_update_json_serializes_concurrent_distinct_orders(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    calls = [
        (f"order-{i}", hashlib.sha256(f"order-{i}".encode()).hexdigest())
        for i in range(12)
    ]

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda args: _atomic_call(*args), calls))

    assert all(result["status"] == "applied" for result in results)
    assert db_cache.get("counter", 3600) == {"value": 12}


def test_atomic_update_json_deduplicates_concurrent_retries(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    digest = hashlib.sha256(b"same-order").hexdigest()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: _atomic_call("same-order", digest), range(12)))

    assert sum(result["status"] == "applied" for result in results) == 1
    assert sum(result["status"] == "duplicate" for result in results) == 11
    assert db_cache.get("counter", 3600) == {"value": 1}


def test_atomic_update_json_rolls_back_cache_write_if_idempotency_insert_fails(
    monkeypatch, tmp_path,
):
    _use_temp_db(monkeypatch, tmp_path)
    conn = db_cache._conn()
    conn.execute("""
        CREATE TRIGGER reject_order_ledger BEFORE INSERT ON quant_order_idempotency
        BEGIN SELECT RAISE(ABORT, 'forced idempotency ledger failure'); END;
    """)
    digest = hashlib.sha256(b"rollback-order").hexdigest()

    try:
        _atomic_call("rollback-order", digest)
    except Exception as exc:
        assert "forced idempotency ledger failure" in str(exc)
    else:
        raise AssertionError("expected atomic idempotency insert to fail")

    assert db_cache.get("counter", 3600) is None
    assert db_cache._conn().execute(
        "SELECT COUNT(*) FROM quant_order_idempotency"
    ).fetchone()[0] == 0


def test_atomic_update_json_can_read_multiple_keys_and_write_a_subset(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    db_cache.set("counter", {"value": 4}, 3600, "test")
    db_cache.set("untouched", {"keep": True}, 3600, "test")

    def update_one(current):
        return {"counter": {"value": current["counter"]["value"] + 1}}, {"ok": True}

    result = db_cache.atomic_update_json(
        ["counter", "untouched"],
        update_one,
        idempotency_key="subset-write",
        request_hash=hashlib.sha256(b"subset-write").hexdigest(),
        ttl_seconds=3600,
        category="test",
    )

    assert result["status"] == "applied"
    assert db_cache.get("counter", 3600) == {"value": 5}
    assert db_cache.get("untouched", 3600) == {"keep": True}


def test_order_event_audit_detects_request_or_result_tampering(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    digest = hashlib.sha256(b"audit-tamper").hexdigest()
    db_cache.atomic_update_json(
        ["counter"], _counter_update,
        idempotency_key="audit-tamper", request_hash=digest,
        ttl_seconds=3600, category="test", event_type="order",
        event_payload={"side": "buy"},
    )
    db_cache._conn().execute(
        "UPDATE quant_order_events SET result_payload='{}' "
        "WHERE idempotency_key='audit-tamper'"
    )

    report = db_cache.audit_quant_order_events()
    assert report["ok"] is False
    assert report["mismatches"] == 1


def test_order_event_audit_detects_event_payload_tampering(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    request = {"side": "buy", "code": "600519"}
    digest = hashlib.sha256(
        json.dumps(
            request, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    db_cache.atomic_update_json(
        ["counter"], _counter_update,
        idempotency_key="payload-tamper", request_hash=digest,
        ttl_seconds=3600, category="test",
        event_type="order", event_payload=request,
    )
    db_cache._conn().execute(
        "UPDATE quant_order_events SET event_payload=? WHERE idempotency_key=?",
        ('{"side":"sell"}', "payload-tamper"),
    )

    report = db_cache.audit_quant_order_events()
    assert report["ok"] is False
    assert report["payload_mismatches"] == 1


def test_backup_database_creates_verified_consistent_snapshot(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    db_cache.set("backup-key", {"value": 42}, 3600, "test")
    event_payload = {"side": "buy", "code": "600519"}
    digest = hashlib.sha256(
        json.dumps(
            event_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    db_cache.atomic_update_json(
        ["backup-counter"], _counter_update,
        idempotency_key="backup-event", request_hash=digest,
        ttl_seconds=3600, category="test", event_type="order",
        event_payload=event_payload,
    )

    backup = tmp_path / "backup.db"
    report = db_cache.backup_database(backup)

    assert report["ok"] is True
    assert report["counts"]["cache_entries"] >= 2
    assert report["counts"]["quant_order_idempotency"] == 1
    assert report["counts"]["quant_order_events"] == 1
    assert db_cache.verify_database_backup(backup, expected_sha256=report["sha256"])["ok"]


def test_verify_database_backup_rejects_wrong_checksum_and_corrupt_file(tmp_path):
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"not a sqlite database")

    report = db_cache.verify_database_backup(corrupt)
    assert report["ok"] is False
    assert report["error"] == "invalid_sqlite_backup"

    mismatch = db_cache.verify_database_backup(
        corrupt, expected_sha256="0" * 64,
    )
    assert mismatch["ok"] is False
    assert mismatch["error"] == "sha256_mismatch"


def test_restore_database_backup_requires_offline_confirmation(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    db_cache.set("restore-key", {"value": "from-backup"}, 3600, "test")
    backup = tmp_path / "restore-source.db"
    report = db_cache.backup_database(backup)

    try:
        db_cache.restore_database_backup(
            backup, tmp_path / "restored.db",
            expected_sha256=report["sha256"],
        )
    except RuntimeError as exc:
        assert "offline_confirmed" in str(exc)
    else:
        raise AssertionError("restore must require explicit offline confirmation")


def test_restore_database_backup_restores_only_verified_snapshot(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    db_cache.set("restore-key", {"value": "from-backup"}, 3600, "test")
    backup = tmp_path / "restore-source.db"
    report = db_cache.backup_database(backup)
    restored = tmp_path / "restored.db"

    result = db_cache.restore_database_backup(
        backup, restored,
        expected_sha256=report["sha256"],
        offline_confirmed=True,
    )

    assert result["ok"] is True
    conn = __import__("sqlite3").connect(restored)
    try:
        payload = conn.execute(
            "SELECT payload FROM cache_entries WHERE key='restore-key'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert json.loads(payload) == {"value": "from-backup"}


def test_backup_verification_detects_event_payload_tampering(monkeypatch, tmp_path):
    _use_temp_db(monkeypatch, tmp_path)
    request = {"side": "buy", "code": "600519"}
    digest = hashlib.sha256(
        json.dumps(
            request, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    db_cache.atomic_update_json(
        ["backup-counter"], _counter_update,
        idempotency_key="backup-payload-tamper", request_hash=digest,
        ttl_seconds=3600, category="test", event_type="order",
        event_payload=request,
    )
    backup = tmp_path / "tampered-event-backup.db"
    db_cache.backup_database(backup)
    conn = __import__("sqlite3").connect(backup)
    try:
        conn.execute(
            "UPDATE quant_order_events SET event_payload=? WHERE idempotency_key=?",
            ('{"side":"sell"}', "backup-payload-tamper"),
        )
        conn.commit()
    finally:
        conn.close()

    report = db_cache.verify_database_backup(backup)
    assert report["ok"] is False
    assert report["event_payload_mismatches"] == 1
