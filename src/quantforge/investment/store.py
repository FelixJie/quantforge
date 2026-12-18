"""Investment ledger. All timestamps are UTC epoch seconds, market calendars define the session date."""

import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

ROOT = Path(__file__).resolve().parents[3]
Symbol = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, pattern=r"(?i)^[A-Z][A-Z0-9]{0,5}([.-][A-Z])?$"
    ),
]
WEIGHTS = dict(event=25, mood=20, trend=15, opinion=15, volume=10, earnings=10, macro=5)
NAMES = {
    "cache": "原工作台 · 收盘快照",
    "daily": "新浪 · 历史日线",
    "official": "企业公告 / 美联储",
    "alpaca": "Alpaca · 行情",
    "finnhub": "Finnhub · 新闻与财报",
    "sec": "SEC EDGAR",
    "x": "X",
    "reddit": "Reddit",
    "youtube": "YouTube",
}
KEYS = {
    "alpaca": ["APCA_API_KEY_ID", "APCA_API_SECRET_KEY"],
    "finnhub": ["FINNHUB_API_KEY"],
    "sec": ["SEC_USER_AGENT"],
    "x": ["X_BEARER_TOKEN"],
    "reddit": ["REDDIT_ACCESS_TOKEN", "REDDIT_USER_AGENT"],
}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Author(Input):
    platform: Literal["x", "reddit", "youtube"]
    handle: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    focus: str = Field(default="", max_length=60)
    conflict: bool = False
    priority: int = Field(default=1, ge=1, le=3)


class Policy(Input):
    pool: list[Symbol] = Field(
        default_factory=lambda: (
            "NVDA AMD AAPL MSFT AVGO AMZN META TSLA GOOG TSM ARM INTC MU PLTR QCOM ORCL".split()
        ),
        min_length=1,
        max_length=60,
    )
    authors: list[Author] = Field(default_factory=list, max_length=30)
    sources: list[str] = Field(default_factory=lambda: ["cache", "daily", "official"])
    weights: dict[str, int] = Field(default_factory=lambda: WEIGHTS.copy())
    threshold: int = Field(70, ge=50, le=95)
    max_gain: float = Field(5, ge=1, le=15)
    min_volume: int = Field(100000, ge=1000, le=1000000000)
    fee_bps: float = Field(2, ge=0, le=100)
    slip_bps: float = Field(5, ge=0, le=200)
    refresh_minutes: int = Field(15, ge=5, le=240)
    model: Literal["off", "glm5.3f", "kimi3", "openai"] = "off"
    calls_day: int = Field(0, ge=0, le=200)

    @model_validator(mode="after")
    def check(self):
        if (
            set(self.weights) != set(WEIGHTS)
            or sum(self.weights.values()) != 100
            or min(self.weights.values()) < 0
        ):
            raise ValueError("七项非负权重之和必须为 100")
        if set(self.sources) - NAMES.keys() or len(set(self.sources)) != len(self.sources):
            raise ValueError("来源无效或重复")
        if len(set(self.pool)) != len(self.pool) or len(
            {(a.platform, a.handle) for a in self.authors}
        ) != len(self.authors):
            raise ValueError("股票代码或账号重复")
        return self


class Holding(Input):
    symbol: Symbol
    shares: float = Field(gt=0, le=1e10)
    cost: float = Field(gt=0, le=1e7)
    stop: float = Field(gt=0, le=1e7)
    target: float = Field(gt=0, le=1e7)
    thesis: str = Field(min_length=2, max_length=600)
    invalidation: str = Field(min_length=2, max_length=400)
    horizon: int = Field(20, ge=1, le=500)

    @model_validator(mode="after")
    def check(self):
        if not self.stop < self.cost < self.target:
            raise ValueError("失效价、持仓成本和目标价须依次递增")
        return self


class Subscription(Input):
    opportunities: bool = True
    risks: bool = True
    telegram: bool = False
    email: bool = False
    cooldown: int = Field(60, ge=5, le=1440)


SCHEMA = """
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence(
 id INTEGER PRIMARY KEY, symbol TEXT, source TEXT, author TEXT, kind TEXT, url TEXT,
 title TEXT, body TEXT, published INTEGER, collected INTEGER, analyzed INTEGER,
 direction INTEGER, cluster TEXT, facts TEXT, model TEXT, UNIQUE(symbol,source,url,title));
CREATE INDEX IF NOT EXISTS ev_symbol ON evidence(symbol,published DESC);
CREATE INDEX IF NOT EXISTS ev_time ON evidence(published DESC);
CREATE TABLE IF NOT EXISTS reviews(
 id INTEGER PRIMARY KEY, evidence_id INTEGER REFERENCES evidence, user TEXT, ts INTEGER,
 verdict TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS holdings(
 id INTEGER PRIMARY KEY, user TEXT, symbol TEXT, opened INTEGER, data TEXT, closed INTEGER,
 invalidated INTEGER, reason TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS held ON holdings(user,symbol) WHERE closed IS NULL;
CREATE TABLE IF NOT EXISTS signals(
 id INTEGER PRIMARY KEY, user TEXT, symbol TEXT, ts INTEGER, day TEXT, fingerprint TEXT,
 action TEXT, strategy TEXT, data_version TEXT, model TEXT, snapshot TEXT);
CREATE INDEX IF NOT EXISTS signal_user ON signals(user,symbol,id DESC);
CREATE INDEX IF NOT EXISTS signal_day ON signals(day,action);
CREATE TABLE IF NOT EXISTS results(
 kind TEXT, ref INTEGER, horizon INTEGER, symbol TEXT, attribution TEXT, settled INTEGER,
 data TEXT, PRIMARY KEY(kind,ref,horizon));
CREATE TABLE IF NOT EXISTS reports(
 id INTEGER PRIMARY KEY, user TEXT, day TEXT, phase TEXT, ts INTEGER, data TEXT,
 UNIQUE(user,day,phase));
CREATE TABLE IF NOT EXISTS notices(
 id INTEGER PRIMARY KEY, user TEXT, ts INTEGER, signal INTEGER REFERENCES signals,
 topic TEXT, severity TEXT, message TEXT, seen INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS notice_user ON notices(user,topic,ts);
CREATE TABLE IF NOT EXISTS deliveries(
 notice INTEGER REFERENCES notices, channel TEXT, attempts INTEGER DEFAULT 0,
 due INTEGER, status TEXT DEFAULT 'pending', PRIMARY KEY(notice,channel));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts INTEGER, user TEXT, event TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, day TEXT, model TEXT, tokens INTEGER, status TEXT);
"""


def dumps(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(v):
    return hashlib.sha256(dumps(v).encode()).hexdigest()[:20]


def path():
    return Path(os.getenv("ST3_CN_DB", ROOT / "data/investment-cn.db"))


@contextmanager
def connect():
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(file, timeout=8)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            file.chmod(0o600)
            db.execute("PRAGMA journal_mode=WAL")
            sql = SCHEMA
            for table in ("signals", "evidence", "audit", "results", "reviews", "reports"):
                for verb in ("UPDATE", "DELETE"):
                    sql += f"""CREATE TRIGGER IF NOT EXISTS lock_{table}_{verb}
                       BEFORE {verb} ON {table} BEGIN SELECT RAISE(ABORT,'immutable'); END;\n"""
            db.executescript("BEGIN IMMEDIATE;\n" + sql + "PRAGMA user_version=1; COMMIT;")
        elif version != 1:
            raise RuntimeError("Unknown investment ledger version")
        with db:
            yield db
    finally:
        db.close()


def get(db, key, default=None):
    row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, key, value):
    db.execute(
        "INSERT INTO state VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, dumps(value)),
    )


def audit(db, uid, event, detail):
    db.execute(
        "INSERT INTO audit(ts,user,event,detail) VALUES(?,?,?,?)",
        (int(time.time()), uid, event, dumps(detail)),
    )


def policy(db):
    return Policy.model_validate(get(db, "policy", {}))


def prefs(db, uid):
    return Subscription.model_validate(get(db, "prefs:" + uid, {}))


def ready(name):
    return all(os.getenv(k, "").strip() for k in KEYS.get(name, []))


def record_status(db, name, ts, status, count=0, error=""):
    prior = get(db, "job:" + name, {})
    put(
        db,
        "job:" + name,
        dict(
            ts=ts,
            status=status,
            count=count,
            error=error,
            success=ts if status == "ok" else prior.get("success"),
            failures=prior.get("failures", 0) + 1 if status == "failed" else 0,
        ),
    )


def backup(dest):
    with connect() as db:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.touch(mode=0o600, exist_ok=False)
        other = sqlite3.connect(dest)
        try:
            db.backup(other)
            if other.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Backup verification failed")
        finally:
            other.close()
