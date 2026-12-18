"""global-stock-data 新浪源单元测试:报文解析/时间戳转换(纯计算,不联网)。

fixture 为 2026-08-26 抓的真实报文(GBK 解码后);新浪 gb_ 批量行情对
美股/美指($dji)/美股 ETF 同构,日K为 JSONP 全量历史(此处只嵌尾部)。
"""

from quantforge.data.feed.global_stock import (
    parse_sina_us_kline, parse_sina_us_quotes,
)

# 美股(aapl/nvda) + 美指($dji) + 美股 ETF(xlk) 真实报文;下标 26=昨收,
# 现价-涨跌额=昨收,三段均可自洽核验。
_SINA_QUOTES = (
    'var hq_str_gb_aapl="苹果,309.9000,-0.14,2026-08-26 09:39:51,-0.4400,310.7900,313.5900,308.2100,344.5700,223.9000,25869807,41232192,4522736382000,8.30,37.340000,0.00,0.00,0.00,0.00,14594180000,63,309.1600,-0.24,-0.74,Aug 25 08:01PM EDT,Aug 25 04:00PM EDT,310.3400,2381421,1,2026,8015970755.0000,311.7200,290.4636,737691000.8471,309.9000,310.3400";\n'
    'var hq_str_gb_nvda="英伟达,213.0500,2.19,2026-08-26 09:49:18,4.5700,211.0250,214.7300,210.1100,236.2900,163.7900,122309019,100472209,5160956913458,6.57,32.430000,0.00,0.00,0.00,0.00,24224158242,69,213.6700,0.29,0.62,Aug 25 07:59PM EDT,Aug 25 04:00PM EDT,208.4800,19430917,1,2026,25977440489.0000,222.2900,200.1337,4143255172.2629,212.9600,208.4800";\n'
    'var hq_str_gb_$dji="道琼斯,53577.3984,0.30,2026-08-26 04:20:24,160.2400,53594.9219,53675.3203,53386.3711,54744.3281,44948.1602,392918065,414231580,0,0.00,--,0.00,0.00,0.00,0.00,0,0,0.0000,0.00,0.0000,,Aug 25 04:20PM EDT,53417.1602,0,1,2026";\n'
    'var hq_str_gb_xlk="SPDR科技ETF,181.7400,0.94,2026-08-26 09:48:49,1.6900,182.1100,183.0200,180.5900,198.5020,126.4520,5430821,5933895,118542058441,0.00,--,0.00,0.00,0.00,0.00,652261794,0,181.3500,-0.21,-0.39,Aug 25 07:59PM EDT,Aug 25 04:00PM EDT,180.0500,402407,1,2026,986738841.0000,182.1000,180.6052,73112948.9703,181.7400,180.0500";\n'
)

# 新浪美股日K JSONP 真实报文尾部 3 根(接口恒返回 1984 年起全量,num 被忽略)
_SINA_KLINE = (
    "/*<script>location.href='//sina.com';</script>*/\n"
    'var([{"d":"2026-08-21","o":"312.05","h":"312.38","l":"307.01","c":"309.35","v":"46876815","a":"14694100000"},'
    '{"d":"2026-08-24","o":"311.47","h":"313.36","l":"309.97","c":"310.34","v":"34673550","a":"10793900000"},'
    '{"d":"2026-08-25","o":"310.79","h":"313.59","l":"308.21","c":"309.90","v":"25869807","a":"8015970000"}]);'
)


def test_parse_sina_us_quotes_stocks():
    quotes = parse_sina_us_quotes(_SINA_QUOTES)
    aapl = quotes["AAPL"]
    assert aapl["name"] == "苹果"
    assert aapl["close"] == 309.90
    assert aapl["prev_close"] == 310.34          # 309.90 - (-0.44) 自洽
    assert aapl["change_pct"] == -0.14
    nvda = quotes["NVDA"]
    assert nvda["close"] == 213.05 and nvda["prev_close"] == 208.48
    assert nvda["change_pct"] == 2.19
    # 结构与 us_sectors.parse_tencent_quotes 同构(六个核心字段)
    for q in (aapl, nvda):
        assert set(q) == {"etf", "name", "close", "prev_close", "change_pct", "trade_date"}
        assert q["etf"] in quotes


def test_parse_sina_us_quotes_trade_date_beijing_to_et():
    """北京时间戳转美东交易日:上午(=美东前日盘后)与凌晨(=美东前日收盘)同日。"""
    quotes = parse_sina_us_quotes(_SINA_QUOTES)
    assert quotes["AAPL"]["trade_date"] == "2026-08-25"   # 北京 08-26 09:39 = 美东 08-25 21:39
    assert quotes["$DJI"]["trade_date"] == "2026-08-25"   # 北京 08-26 04:20 = 美东 08-25 16:20
    assert quotes["XLK"]["trade_date"] == "2026-08-25"


def test_parse_sina_us_quotes_index_and_etf():
    quotes = parse_sina_us_quotes(_SINA_QUOTES)
    dji = quotes["$DJI"]
    assert dji["name"] == "道琼斯"
    assert dji["close"] == 53577.3984
    assert dji["prev_close"] == 53417.1602        # 53577.40 - 160.24 自洽
    assert dji["change_pct"] == 0.30
    xlk = quotes["XLK"]
    assert xlk["name"] == "SPDR科技ETF"
    assert xlk["prev_close"] == 180.05            # 181.74 - 1.69 自洽
    assert xlk["change_pct"] == 0.94


def test_parse_sina_us_quotes_skips_invalid():
    # 缺失代码新浪直接不返回该行;空报文/残行(字段不足27)自然跳过
    assert parse_sina_us_quotes("") == {}
    bad = 'var hq_str_gb_smh="";\nvar hq_str_gb_bad="只,有,三,段";\n'
    assert parse_sina_us_quotes(bad) == {}


def test_parse_sina_us_kline():
    bars = parse_sina_us_kline(_SINA_KLINE)
    assert len(bars) == 3
    assert bars[0] == {"datetime": "2026-08-21", "open": 312.05, "close": 309.35,
                       "high": 312.38, "low": 307.01, "volume": 46876815.0}
    assert bars[-1]["datetime"] == "2026-08-25" and bars[-1]["close"] == 309.90
    # 无数据(指数/无效代码)返回 var(null); -> 空表
    assert parse_sina_us_kline("var(null);") == []
    assert parse_sina_us_kline("") == []
