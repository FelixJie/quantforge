"""reconcile 按应用归属判定失效 + 群偏好保存防丢（10-06 vv UAT 过期丢 29 群事故回归）。"""
from quantforge.api.routes import feishu as fs
from quantforge.data.storage import db_cache


def _stub_chats(monkeypatch, rows):
    monkeypatch.setattr(db_cache, "feishu_list_chats", lambda: list(rows))
    deleted = []
    monkeypatch.setattr(db_cache, "feishu_delete_chats", lambda ids: deleted.extend(ids) or len(ids))
    pruned = []
    monkeypatch.setattr(fs, "_prune_prefs", lambda stale: pruned.append(set(stale)))
    return deleted, pruned


def test_reconcile_keeps_groups_of_failed_app(monkeypatch):
    """vv 拉取失败（不在 live_by_app）时，其 29 群一律保留——事故场景复现。"""
    rows = ([{"chat_id": f"oc_vv{i}", "app_id": "vv"} for i in range(3)]
            + [{"chat_id": "oc_xin1", "app_id": "xin"}])
    deleted, pruned = _stub_chats(monkeypatch, rows)
    # 只有 xin 成功拉到（vv token 过期没拉到）
    res = fs._reconcile_chats({"xin": {"oc_xin1"}})
    assert res["removed"] == 0 and deleted == [] and pruned == []


def test_reconcile_deletes_only_when_owner_fetched(monkeypatch):
    """归属应用成功拉到、且没有任何成功应用还看得到该群 -> 才删。"""
    rows = [{"chat_id": "oc_dead", "app_id": "vv"},
            {"chat_id": "oc_alive", "app_id": "vv"},
            {"chat_id": "oc_shared", "app_id": "vv"},   # vv 没看到但 xin 还看得到 -> 保留
            {"chat_id": "oc_xin1", "app_id": "xin"}]
    deleted, pruned = _stub_chats(monkeypatch, rows)
    res = fs._reconcile_chats({"vv": {"oc_alive"}, "xin": {"oc_xin1", "oc_shared"}})
    assert res["removed"] == 1 and deleted == ["oc_dead"]
    assert pruned == [{"oc_dead"}]


def test_reconcile_no_app_fetched_noop(monkeypatch):
    """所有应用都没拉到 -> 绝不清理（原有兜底语义保留）。"""
    rows = [{"chat_id": "oc_a", "app_id": "vv"}]
    deleted, pruned = _stub_chats(monkeypatch, rows)
    res = fs._reconcile_chats({})
    assert res["removed"] == 0 and deleted == [] and pruned == []


def test_set_group_prefs_preserves_invisible(monkeypatch):
    """保存面板偏好时，当前群列表之外的群其既有勾选/置顶/排序/标记一律保留。"""
    chats = [{"chat_id": "oc_vis1", "name": "可见群1"}, {"chat_id": "oc_vis2", "name": "可见群2"}]
    monkeypatch.setattr(db_cache, "feishu_list_chats", lambda: list(chats))
    saved = {}
    monkeypatch.setattr(fs, "_load_prefs", lambda: {
        "order": ["oc_vis1", "oc_gone"], "summary": ["oc_vis1", "oc_gone"],
        "pinned": ["oc_gone"], "markers": {"oc_gone": ["3："]}})
    monkeypatch.setattr(fs, "_save_prefs", lambda p: saved.update(p))
    p = fs.GroupPrefs(order=["oc_vis2", "oc_vis1"], summary=["oc_vis2"],
                      pinned=[], markers={})
    fs.set_group_prefs(p, _user={})
    assert saved["summary"] == ["oc_vis2", "oc_gone"]
    assert saved["order"] == ["oc_vis2", "oc_vis1", "oc_gone"]
    assert saved["pinned"] == ["oc_gone"]
    assert saved["markers"] == {"oc_gone": ["3："]}
