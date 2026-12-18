"""游资席位字典 _KNOWN_HOTMONEY 的单元测试（纯数据结构，不联网）。"""

from quantforge.api.routes import review_framework as rf


def test_hotmoney_dict_has_entries():
    assert isinstance(rf._KNOWN_HOTMONEY, dict)
    assert len(rf._KNOWN_HOTMONEY) >= 30  # 本轮扩充后覆盖度显著提升


def test_known_hotmoney_entries_present():
    # 验证本轮扩充新增的知名游资 / 地方系席位存在
    keys = list(rf._KNOWN_HOTMONEY.keys())
    joined = "|".join(keys)
    for kw in ["翠柏路", "延安路", "厦禾路", "蛇口", "体育场路", "凤起路"]:
        assert kw in joined, f"缺失席位关键字: {kw}"


def test_alias_is_nonempty_str():
    # 值为展示用别名（字符串），不能为空
    for kw, alias in rf._KNOWN_HOTMONEY.items():
        assert isinstance(alias, str), f"{kw} 别名必须是字符串"
        assert alias.strip(), f"{kw} 别名不能为空"


def test_tag_hotmoney_matches_known():
    # _tag_hotmoney 用子串匹配，席位名含关键字即标
    assert rf._tag_hotmoney("宁波翠柏路证券营业部") == "宁波翠柏路"
    assert rf._tag_hotmoney("东方财富证券股份有限公司厦门厦禾路证券营业部") == "厦门厦禾路(山东帮)"
    assert rf._tag_hotmoney("普通营业部无关键字") is None
