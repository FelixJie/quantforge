"""Atomic multi-key cache persistence tests."""
from __future__ import annotations

import threading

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
