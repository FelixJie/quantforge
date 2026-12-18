"""etf_flow 纯函数单测（不打网络，照 test_national_team.py 模式）。

覆盖：宽基分类（顺序陷阱/策略词/主题词/短简称兜底）、双所归一（单位/LOF/
量纲自检）、净流入推导（基线/折算）、连续天数。
"""

from __future__ import annotations

import pytest

from quantforge.analysis import etf_flow as ef


# ── classify_index ─────────────────────────────────────────────────────────────

class TestClassifyIndex:
    def test_major_broad_etfs(self):
        # 天天全称名录风格（分类主源）
        assert ef.classify_index("沪深300ETF华泰柏瑞") == "csi300"
        assert ef.classify_index("上证50ETF华夏") == "sse50"
        assert ef.classify_index("中证500ETF南方") == "csi500"
        assert ef.classify_index("中证1000ETF南方") == "csi1000"
        assert ef.classify_index("中证2000ETF南方") == "csi2000"
        assert ef.classify_index("中证800ETF鹏华") == "csi800"
        assert ef.classify_index("上证180ETF华安") == "sse180"
        assert ef.classify_index("深证100ETF易方达") == "szse100"
        assert ef.classify_index("创业板ETF易方达") == "chinext"
        assert ef.classify_index("创业板50ETF华泰柏瑞") == "chinext"
        assert ef.classify_index("创业板综ETF华夏") == "chinext"
        assert ef.classify_index("科创50ETF华夏") == "star50"
        assert ef.classify_index("科创板50") == "star50"          # 别名归一
        assert ef.classify_index("科创100ETF") == "star100"
        assert ef.classify_index("双创50ETF国泰") == "dc50"
        assert ef.classify_index("北证50ETF") == "bse50"

    def test_a_series_order_trap(self):
        # 「A500」⊃「A50」子串——顺序错了 A50 组会吞掉所有 A500
        assert ef.classify_index("A500ETF华泰柏瑞") == "a500"
        assert ef.classify_index("中证A500ETF国泰") == "a500"
        assert ef.classify_index("A50ETF平安") == "a50"
        assert ef.classify_index("中证A100ETF大成") == "a100"

    def test_strategy_words_reject(self):
        assert ef.classify_index("沪深300价值ETF华夏") is None
        assert ef.classify_index("中证800增强ETF银华") is None
        assert ef.classify_index("创业板综增强ETF华宝") is None
        assert ef.classify_index("沪深300现金流ETF易方达") is None
        assert ef.classify_index("中证500现金流ETF华夏") is None
        assert ef.classify_index("科创50增") is None              # 「增」= 增强缩写
        assert ef.classify_index("上证50AH优选ETF") is None
        assert ef.classify_index("双创龙头ETF") is None

    def test_theme_words_reject(self):
        # 「宽基词 + 行业主题」命名——防创业板/沪深300 被行业主题误入
        assert ef.classify_index("创业板人工智能ETF华夏") is None
        assert ef.classify_index("创业板软件ETF富国") is None
        assert ef.classify_index("创业板算力ETF华夏") is None
        assert ef.classify_index("创业板新能源ETF天弘") is None
        assert ef.classify_index("创业板医药ETF国泰") is None
        assert ef.classify_index("创业板定开") is None            # 非ETF 场内定开
        assert ef.classify_index("AI双创ETF") is None
        assert ef.classify_index("双创AI") is None

    def test_non_broad_returns_none(self):
        assert ef.classify_index("黄金ETF华安") is None
        assert ef.classify_index("银华日利ETF") is None
        assert ef.classify_index("恒生互联网ETF华夏") is None
        assert ef.classify_index("证券ETF国泰") is None
        assert ef.classify_index("沪深300ETF联接") == "csi300"    # 联接不拦(场内无)
        assert ef.classify_index("") is None
        assert ef.classify_index(None) is None

    def test_exchange_short_alias_fallback(self):
        # 交易所短简称（上交所风格）确实匹配不到——这正是用天天全称做
        # 分类主源的原因；联接/兜底场景下不应误分类
        assert ef.classify_index("300ETF") is None
        assert ef.classify_index("50ETF") is None


# ── normalize ──────────────────────────────────────────────────────────────────

class TestNormalize:
    def _sse_df(self, rows):
        import pandas as pd
        return pd.DataFrame(rows, columns=["序号", "基金代码", "基金简称",
                                           "ETF类型", "统计日期", "基金份额"])

    def _szse_df(self, rows):
        import pandas as pd
        return pd.DataFrame(rows, columns=[
            "基金代码", "基金简称", "基金类别", "投资类别", "上市日期",
            "基金份额", "基金管理人", "基金发起人", "基金托管人", "净值"])

    def test_sse_units_and_skip(self):
        # akshare SSE 份额单位为「份」；NaN 行跳过
        df = self._sse_df([
            (1, "510300", "300ETF", "单市", "2026-09-16", 23794687700.0),
            (2, "510050", "50ETF", "单市", "2026-09-16", float("nan")),
        ])
        rows = ef.normalize_sse_rows(df)
        assert len(rows) == 1
        assert rows[0]["code"] == "510300"
        assert rows[0]["share_yi"] == pytest.approx(237.946877)

    def test_szse_filters_lof(self):
        # LOF/不动产基金必须被「基金类别==ETF」剔除（实测 1049 -> 736）
        df = self._szse_df([
            ("159915", "创业板ETF易方达", "ETF", "股票基金", "2011-12-09",
             122000000000.0, "易方达基金管理有限公司", "", "", 3.33),
            ("160806", "长盛中证800LOF", "LOF", "股票基金", "2002-10-08",
             500000000.0, "长盛基金", "", "", 1.0),
            ("508088", "某不动产基金", "不动产基金", "", "2021-01-01",
             100000000.0, "某公司", "", "", 5.0),
        ])
        rows = ef.normalize_szse_rows(df)
        assert len(rows) == 1 and rows[0]["code"] == "159915"
        assert rows[0]["share_yi"] == pytest.approx(1220.0)
        assert rows[0]["nav"] == pytest.approx(3.33)
        assert rows[0]["issuer"] == "易方达基金管理有限公司"
        assert rows[0]["listed"] == "2011-12-09"

    def test_scale_guard_rejects_bad_units(self):
        # 量纲自检：akshare 若改回万份口径，全表数字缩 1e4 倍
        # （实测中位数 2.5 亿份 -> 0.0025）→ 整批拒绝。构造按真实
        # 万份口径量级：大盘 240 万「万份」、中位 25 万、迷你 5 万。
        df = self._sse_df([
            (1, "510300", "300ETF", "单市", "2026-09-16", 2379468.77),
            (2, "510050", "50ETF", "单市", "2026-09-16", 1800000.0),
            (3, "159001", "中位", "单市", "2026-09-16", 250000.0),
            (4, "159002", "迷你A", "单市", "2026-09-16", 80000.0),
            (5, "159003", "迷你B", "单市", "2026-09-16", 50000.0),
        ])
        with pytest.raises(ValueError, match="单位"):
            ef.normalize_sse_rows(df)

    def test_scale_guard_allows_normal(self):
        # 正常份口径：中位数 ~亿份级，远在界内
        df = self._sse_df([
            (1, "510300", "300ETF", "单市", "2026-09-16", 23794687700.0),
            (2, "510050", "50ETF", "单市", "2026-09-16", 200000000.0),
            (3, "159001", "迷你A", "单市", "2026-09-16", 300000000.0),
        ])
        rows = ef.normalize_sse_rows(df)
        assert len(rows) == 3

    def test_missing_columns_reject(self):
        import pandas as pd
        with pytest.raises(ValueError, match="列缺失"):
            ef.normalize_sse_rows(pd.DataFrame({"基金代码": ["510300"]}))


# ── 净流入推导 ─────────────────────────────────────────────────────────────────

class TestFlows:
    def test_basic_flow(self):
        bars = [
            {"date": "09-15", "share_yi": 100.0, "close": 4.0},
            {"date": "09-16", "share_yi": 102.0, "close": 4.1},
        ]
        out = ef.compute_daily_flows(bars)
        assert out[0]["net_in_yi"] is None                    # 首日无基线
        assert out[1]["net_in_yi"] == pytest.approx(2.0 * 4.1)
        assert out[1]["chg_share_yi"] == pytest.approx(2.0)
        assert out[1]["split_flag"] is False

    def test_missing_prev_baseline(self):
        bars = [
            {"date": "09-15", "share_yi": None, "close": 4.0},   # 新上市/缺数据
            {"date": "09-16", "share_yi": 102.0, "close": 4.1},
        ]
        out = ef.compute_daily_flows(bars)
        assert out[1]["net_in_yi"] is None

    def test_split_detection(self):
        # 真折算（1:2 拆分）：份额翻倍、除权日不复权价格同步腰斩，规模守恒
        bars = [
            {"date": "09-15", "share_yi": 100.0, "close": 4.0},
            {"date": "09-16", "share_yi": 200.0, "close": 2.01},
        ]
        out = ef.compute_daily_flows(bars)
        assert out[1]["split_flag"] is True
        assert out[1]["net_in_yi"] is None                    # 折算日不算流入

    def test_split_missing_close_conservative(self):
        # 前日缺价格佐证（当日 close 必须有值才进差分门）→ 保守按折算处理
        bars = [
            {"date": "09-15", "share_yi": 100.0, "close": None},
            {"date": "09-16", "share_yi": 200.0, "close": 2.0},
        ]
        out = ef.compute_daily_flows(bars)
        assert out[1]["split_flag"] is True
        assert out[1]["net_in_yi"] is None

    def test_missing_close_no_flow(self):
        # 当日缺收盘价：进不了差分门，无净流入、无折算标记
        bars = [
            {"date": "09-15", "share_yi": 100.0, "close": 4.0},
            {"date": "09-16", "share_yi": 200.0, "close": None},
        ]
        out = ef.compute_daily_flows(bars)
        assert out[1]["split_flag"] is False
        assert out[1]["net_in_yi"] is None

    def test_big_subscription_stable_price_not_split(self):
        # 510310 2026-10-15 场景：份额 +38% 但价格平稳、规模同步跳变
        # ——真实巨额申购（国家队式扫货），旧版「价格平稳=折算」误杀
        bars = [
            {"date": "10-14", "share_yi": 121.57, "close": 4.170},
            {"date": "10-15", "share_yi": 167.26, "close": 4.113},
        ]
        out = ef.compute_daily_flows(bars)
        assert out[1]["split_flag"] is False
        assert out[1]["net_in_yi"] == pytest.approx(45.69 * 4.113, rel=1e-3)

    def test_big_real_move_not_split(self):
        # 份额暴增且价格也大涨（真申购）→ 不判折算
        bars = [
            {"date": "09-15", "share_yi": 100.0, "close": 4.0},
            {"date": "09-16", "share_yi": 200.0, "close": 4.9},
        ]
        out = ef.compute_daily_flows(bars)
        assert out[1]["split_flag"] is False
        assert out[1]["net_in_yi"] == pytest.approx(100.0 * 4.9)


class TestConsecutiveDays:
    def _fl(self, *vals):
        return [{"net_in_yi": v} for v in vals]

    def test_positive_streak(self):
        assert ef.consecutive_days(self._fl(-1, 1, 2, 3)) == 3
        assert ef.consecutive_days(self._fl(1, 2, 3, None)) == 3  # 尾部缺日跳过

    def test_negative_streak(self):
        assert ef.consecutive_days(self._fl(1, -1, -2)) == -2
        assert ef.consecutive_days(self._fl(1, 2, 3, -1)) == -1   # 带号：尾日转赎回

    def test_tail_none_skipped(self):
        # 尾部无数据日（新上市/折算）跳过，从最后一个有效值起算
        assert ef.consecutive_days(self._fl(1, 2, None)) == 2

    def test_zero_and_empty(self):
        assert ef.consecutive_days(self._fl(1, 0, 2)) == 1      # 0 打断
        assert ef.consecutive_days(self._fl()) == 0
        assert ef.consecutive_days(self._fl(None, None)) == 0


# ── 指数 K 线参考 ──────────────────────────────────────────────────────────────

class TestIndexKline:
    def test_secids_cover_all_broad_indexes(self):
        # 新增宽基指数必须同步配指数代码，否则 K 线参考图缺图
        assert set(ef.INDEX_SECIDS) == set(ef.BROAD_INDEXES)

    def test_sina_symbols_are_secid_code_subset(self):
        # 新浪符号的数字段必须与 INDEX_SECIDS 一致（防两表漂移）
        for k, sym in ef.INDEX_SINA_SYMBOLS.items():
            code = ef.INDEX_SECIDS[k].split(".", 1)[1]
            assert sym.endswith(code), (k, sym, code)
        # 93/94 段中证代码新浪不载，应直接走中证官网
        assert set(ef.BROAD_INDEXES) - set(ef.INDEX_SINA_SYMBOLS) == {"a50", "csi2000", "dc50"}

    def test_sina_row_to_bar(self):
        bar = ef._sina_row_to_bar({"day": "2026-10-12", "open": "1443.807",
                                   "high": "1473.443", "low": "1425.310", "close": "1426.722"})
        assert bar == {"date": "2026-10-12", "open": 1443.807, "close": 1426.722,
                       "high": 1473.443, "low": 1425.310}

    def test_sina_row_bad_lines_skipped(self):
        assert ef._sina_row_to_bar({"day": "", "open": "1"}) is None
        assert ef._sina_row_to_bar({"day": "2026-10-12", "open": "x", "high": "1",
                                    "low": "1", "close": "1"}) is None

    def test_csindex_row_to_bar(self):
        bar = ef._csindex_row_to_bar({"tradeDate": "20260901", "open": 1772.92,
                                      "high": 1784.28, "low": 1769.93, "close": 1774.4})
        assert bar == {"date": "2026-09-01", "open": 1772.92, "close": 1774.4,
                       "high": 1784.28, "low": 1769.93}
        assert ef._csindex_row_to_bar({"tradeDate": "bad", "open": 1}) is None
        assert ef._csindex_row_to_bar({"tradeDate": "20260901", "open": "x"}) is None
