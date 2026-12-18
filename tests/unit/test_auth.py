"""鉴权模块纯逻辑回归测试。

只覆盖 src/quantforge/api/routes/auth.py 里不依赖网络/数据库的纯函数：
密码哈希与校验、JWT 生成/解码/过期、管理员判定。
不发起任何网络或 LLM 调用，也不读写真实 users.json。
"""

from __future__ import annotations

import time
from datetime import timedelta

import pytest
from jose import jwt

from quantforge.api.routes import auth


# ── 密码哈希与校验 ──────────────────────────────────────────────────────────
def test_password_hash_roundtrip():
    """_get_password_hash 生成的哈希能被 _verify_password 验证通过。"""
    plain = "S3cret-pw"
    hashed = auth._get_password_hash(plain)
    # bcrypt 哈希不应等于明文
    assert hashed != plain
    assert auth._verify_password(plain, hashed) is True


def test_password_verify_wrong_password_fails():
    """错误密码验证失败。"""
    hashed = auth._get_password_hash("correct-horse")
    assert auth._verify_password("wrong-horse", hashed) is False


def test_password_hash_is_salted():
    """同一明文两次哈希结果不同（加盐），但都能各自验证通过。"""
    plain = "same-input"
    h1 = auth._get_password_hash(plain)
    h2 = auth._get_password_hash(plain)
    assert h1 != h2
    assert auth._verify_password(plain, h1)
    assert auth._verify_password(plain, h2)


# ── JWT ────────────────────────────────────────────────────────────────────
def test_create_access_token_decodes_username():
    """_create_access_token 生成的 token 能被 jwt.decode 用同一 secret 解出用户名。

    注意：payload 里用户名放在 'sub' 字段（见 login/register 的 data={"sub": ...}）。
    测试直接 import 模块里的 _SECRET_KEY，不依赖固定密钥值。
    """
    token = auth._create_access_token(data={"sub": "alice"})
    payload = jwt.decode(token, auth._SECRET_KEY, algorithms=[auth._ALGORITHM])
    assert payload["sub"] == "alice"
    assert "exp" in payload


def test_expired_token_is_rejected():
    """过期 token 被拒（jwt.decode 抛 ExpiredSignatureError / JWTError）。"""
    token = auth._create_access_token(
        data={"sub": "bob"},
        expires_delta=timedelta(seconds=-1),  # 立即过期
    )
    with pytest.raises(jwt.JWTError):
        jwt.decode(token, auth._SECRET_KEY, algorithms=[auth._ALGORITHM])


def test_token_wrong_secret_is_rejected():
    """用错误密钥解 token 失败。"""
    token = auth._create_access_token(data={"sub": "carol"})
    with pytest.raises(jwt.JWTError):
        jwt.decode(token, "definitely-not-the-secret", algorithms=[auth._ALGORITHM])


# ── 管理员判定 ──────────────────────────────────────────────────────────────
def test_admin_usernames_contains_defaults():
    """默认管理员（_DEFAULT_ADMINS）始终在 _admin_usernames() 中。"""
    names = auth._admin_usernames()
    assert auth._DEFAULT_ADMINS.issubset(names)


def test_admin_usernames_extends_via_env(monkeypatch):
    """通过 QF_ADMIN_USERS 环境变量可追加管理员（逗号分隔，去空白）。"""
    monkeypatch.setenv("QF_ADMIN_USERS", "newadmin, spaced_admin ")
    names = auth._admin_usernames()
    assert "newadmin" in names
    assert "spaced_admin" in names
    # 默认管理员仍在
    assert auth._DEFAULT_ADMINS.issubset(names)


def test_is_admin_by_role():
    """role=='admin' 即为管理员，不区分大小写。"""
    assert auth.is_admin({"username": "nobody", "role": "Admin"}) is True
    assert auth.is_admin({"username": "nobody", "role": "user"}) is False


def test_is_admin_by_username(monkeypatch):
    """用户名落在 _admin_usernames() 里即为管理员。"""
    monkeypatch.setenv("QF_ADMIN_USERS", "envadmin")
    assert auth.is_admin({"username": "envadmin"}) is True
    assert auth.is_admin({"username": "randomuser"}) is False


def test_is_admin_empty_user():
    """空 user 不是管理员。"""
    assert auth.is_admin({}) is False
    assert auth.is_admin(None) is False


# ── 手机号校验与查找 ────────────────────────────────────────────────────────
def test_phone_regex_accepts_valid_mainland_mobile():
    """11 位大陆手机号（1 开头，第二位 3-9）通过校验。"""
    assert auth._PHONE_RE.match("13800138000")
    assert auth._PHONE_RE.match("19912345678")
    assert auth._PHONE_RE.match("17012345678")


def test_phone_regex_rejects_invalid():
    """位数不对/非 1 开头/第二位越界/含非数字都拒绝。"""
    assert not auth._PHONE_RE.match("12345678901")       # 第二位 2
    assert not auth._PHONE_RE.match("1380013800")        # 10 位
    assert not auth._PHONE_RE.match("138001380001")      # 12 位
    assert not auth._PHONE_RE.match("23800138000")       # 非 1 开头
    assert not auth._PHONE_RE.match("1380013800a")       # 含字母
    assert not auth._PHONE_RE.match("")                  # 空


def test_get_user_by_phone(monkeypatch):
    """_get_user_by_phone 按手机号命中用户；旧格式用户（无 phone）不误命中。"""
    users = {"users": [
        {"username": "alice", "phone": "13800138000"},
        {"username": "legacy", "email": "legacy@x.com"},  # 历史用户无 phone
    ]}
    monkeypatch.setattr(auth, "_load_users", lambda: users)
    assert auth._get_user_by_phone("13800138000")["username"] == "alice"
    assert auth._get_user_by_phone("13900139000") is None


# ── 登录失败限流 ────────────────────────────────────────────────────────────
def test_login_lockout_after_max_fails(monkeypatch):
    """连续失败达到上限后被锁；锁定期内 _login_gate 抛 429。"""
    monkeypatch.setattr(auth, "_login_fails", {})
    key_ip, key_user = "1.2.3.4", "bruteforce"
    for _ in range(auth._LOGIN_MAX_FAILS):
        auth._login_record_fail(key_ip, key_user)
    with pytest.raises(Exception) as exc:
        auth._login_gate(key_ip, key_user)
    assert getattr(exc.value, "status_code", None) == 429


def test_login_lockout_expires(monkeypatch):
    """锁定期过后 _login_gate 放行，计数已清零可重新累计。"""
    monkeypatch.setattr(auth, "_login_fails", {})
    for _ in range(auth._LOGIN_MAX_FAILS):
        auth._login_record_fail("5.6.7.8", "expired")
    # 把锁定截止时间拨到过去，模拟时间流逝
    auth._login_fails["5.6.7.8|expired"][1] = time.time() - 1
    auth._login_gate("5.6.7.8", "expired")  # 不应抛异常


def test_login_failures_below_limit_do_not_lock(monkeypatch):
    """失败次数未达上限时不锁定，成功登录后计数清零由调用方负责（此处验证不抛 429）。"""
    monkeypatch.setattr(auth, "_login_fails", {})
    for _ in range(auth._LOGIN_MAX_FAILS - 1):
        auth._login_record_fail("9.9.9.9", "ok")
    auth._login_gate("9.9.9.9", "ok")  # 不应抛异常
