"""美股映射板块单元测试：报文解析 / 盘中判断 / 映射表对齐 / 个股排名（纯计算，不联网）。"""

from datetime import datetime
from zoneinfo import ZoneInfo
import re

from quantforge.data.feed.us_sectors import (
    US_SECTOR_ETFS, US_ETF_CONFIG, US_ETF_CODES, parse_tencent_quotes, us_market_open_et,
    US_STOCK_LEADERS, US_LEADER_TICKERS, US_LEADER_A_CODES,
)
from quantforge.api.routes.us_map import _pick_stocks

# 腾讯真实报文样例（GBK 解码后，截取 4 只；时间戳=美东 2026-08-21 16:00 收盘）
_TX_SAMPLE = (
    'v_usXLK="200~科技行业精选ETF-SPDR~XLK.AM~183.31~183.10~184.42~5781767~0~0~183.31~400'
    '~0~0~0~0~0~0~0~0~184.00~100~0~0~0~0~0~0~0~0~~2026-08-21 16:00:01~0.21~0.11~184.56~181.90'
    '~USD~5781767~1059360468~~~~~~1.45~~~Select Sector Spdr~~198.49~126.53~300~~~~27.63~-3.53'
    '~GP-ETF~~~-2.48~4.22~-0.49~~~0.95~~~183.22~~~";\n'
    'v_usXLF="200~金融行业ETF-SPDR~XLF.AM~57.48~56.95~57.32~27277760~0~0~57.48~100'
    '~0~0~0~0~0~0~0~0~57.51~2000~0~0~0~0~0~0~0~0~~2026-08-21 16:00:01~0.53~0.93~57.70~57.25'
    '~USD~27277760~1567700843~~~~~~0.79~~~State Street~~58.41~47.50~-1900~~~~5.86~-1.17'
    '~GP-ETF~~~-0.21~2.08~12.18~~~0.82~~~57.47~~~";\n'
    'v_usXLE="200~能源精选ETF-SPDR~XLE.AM~63.64~63.75~63.91~27798587~0~0~63.55~200'
    '~0~0~0~0~0~0~0~0~63.69~100~0~0~0~0~0~0~0~0~~2026-08-21 16:00:01~-0.11~-0.17~64.30~63.35'
    '~USD~27798587~1772947829~~~~~~1.49~~~Select Sector~~64.70~41.42~100~~~~44.31~2.79'
    '~GP-ETF~~~10.68~6.74~12.48~~~1.13~~~63.78~~~";\n'
    'v_usXLV="200~医疗保健精选行业ETF-SPDR~XLV.AM~174.62~172.39~171.91~10172127~0~0~174.75~100'
    '~0~0~0~0~0~0~0~0~174.99~1700~0~0~0~0~0~0~0~0~~2026-08-21 16:00:01~2.23~1.29~175.60~171.79'
    '~USD~10172127~1775131607~~~~~~2.21~~~Select~~176.60~132.04~-1600~~~~13.77~4.33'
    '~GP-ETF~~~5.40~7.41~17.88~~~1.11~~~174.51~~~";\n'
)

# 同花顺行业板块词条快照(2026-11-23,映射表 a_boards 实际引用的全集)。
# 若同花顺改名导致此处断言失败，说明映射表 US_SECTOR_ETFS[*].a_boards
# 需要同步更新——这是有意的护栏。
_THS_INDUSTRY_NAMES = {
    "IT服务",
    "专用设备",
    "中药",
    "互联网电商",
    "保险",
    "元件",
    "光伏设备",
    "光学光电子",
    "公路铁路运输",
    "其他电源设备",
    "养殖业",
    "军工电子",
    "军工装备",
    "农产品加工",
    "农化制品",
    "化学制品",
    "化学制药",
    "化学原料",
    "化学纤维",
    "医疗器械",
    "医疗服务",
    "半导体",
    "厨卫电器",
    "塑料制品",
    "多元金融",
    "家居用品",
    "小家电",
    "小金属",
    "工业金属",
    "工程机械",
    "建筑材料",
    "建筑装饰",
    "影视院线",
    "房地产",
    "文化传媒",
    "旅游及酒店",
    "服装家纺",
    "机场航运",
    "橡胶制品",
    "汽车整车",
    "汽车服务及其他",
    "汽车零部件",
    "油气开采及服务",
    "消费电子",
    "港口航运",
    "游戏",
    "煤炭开采加工",
    "燃气",
    "物流",
    "环保设备",
    "环境治理",
    "生物制品",
    "电力",
    "电网设备",
    "白色家电",
    "白酒",
    "石油加工贸易",
    "种植业与林业",
    "能源金属",
    "自动化设备",
    "计算机设备",
    "证券",
    "贵金属",
    "贸易",
    "轨交设备",
    "软件开发",
    "通信服务",
    "通信设备",
    "通用设备",
    "造纸",
    "金属新材料",
    "钢铁",
    "银行",
    "零售",
    "非金属材料",
    "风电设备",
    "食品加工制造",
    "饮料制造",
    "黑色家电",
}


_THS_CONCEPT_NAMES = {
    "AI应用",
    "AI智能体",
    "PCB概念",
    "云计算",
    "人形机器人",
    "信创",
    "光伏概念",
    "共封装光学(CPO)",
    "军工",
    "创新药",
    "卫星导航",
    "商业航天",
    "基因测序",
    "多模态AI",
    "大飞机",
    "存储芯片",
    "手机游戏",
    "数字货币",
    "数据中心(AIDC)",
    "无线耳机",
    "智能电网",
    "智能穿戴",
    "机器人概念",
    "核电",
    "特斯拉概念",
    "盐湖提锂",
    "移动支付",
    "稀土永磁",
    "网络安全",
    "网络游戏",
    "苹果概念",
    "超导概念",
    "跨境电商",
    "锂电池概念",
    "风电",
    "黄金概念",
}

# 主题 ETF 快照：A股联动最紧的跨市场主题。第一批（用户点名黄金/铜/光模块等 6 个）
# + 第二批（2026-08 扩容：中概/生科/软件/AI/云/机器人/网安/稀土/油服/天然气/
# 清洁能源/光伏/风电/电网/房屋建筑/基建/运输/钢铁/农业/游戏/基因 21 个）。
_THEME_ETFS = {
    "GDX", "COPX", "SLV", "SMH", "URA", "LIT",
    "KWEB", "XBI", "IGV", "AIQ", "SKYY", "BOTZ", "HACK", "REMX", "OIH", "FCG",
    "ICLN", "TAN", "FAN", "GRID", "ITB", "PAVE", "IYT", "SLX", "MOO", "ESPO", "ARKG",
}


def test_parse_tencent_quotes():
    quotes = parse_tencent_quotes(_TX_SAMPLE)
    assert len(quotes) == 4
    by = {q["etf"]: q for q in quotes}
    # change_pct 自算：XLK (183.31-183.10)/183.10 = +0.11%
    assert by["XLK"]["change_pct"] == 0.11
    assert by["XLF"]["change_pct"] == 0.93
    assert by["XLE"]["change_pct"] == -0.17
    assert by["XLV"]["change_pct"] == 1.29
    # 美东时间戳 -> 交易日
    assert all(q["trade_date"] == "2026-08-21" for q in quotes)
    assert by["XLK"]["close"] == 183.31 and by["XLK"]["prev_close"] == 183.10


def test_parse_tencent_garbage():
    """残缺报文（字段不足/非数字）跳过而非抛错。"""
    assert parse_tencent_quotes('v_usXX="1~broken"') == []
    assert parse_tencent_quotes("not a quote payload") == []


def test_us_market_open_et():
    et = ZoneInfo("America/New_York")
    # 周一盘中 / 周一开盘前 / 周一收盘后 / 周六
    assert us_market_open_et(datetime(2026, 8, 24, 10, 0, tzinfo=et)) is True
    assert us_market_open_et(datetime(2026, 8, 24, 9, 0, tzinfo=et)) is False
    assert us_market_open_et(datetime(2026, 8, 24, 17, 0, tzinfo=et)) is False
    assert us_market_open_et(datetime(2026, 8, 22, 12, 0, tzinfo=et)) is False


def test_config_complete():
    """11 大行业 + 27 主题 ETF、配置齐全、映射板块名都在同花顺词条快照内。"""
    assert len(US_SECTOR_ETFS) == 38 and US_ETF_CODES
    themes = {c["etf"] for c in US_SECTOR_ETFS if c.get("group") == "theme"}
    assert themes == _THEME_ETFS, f"主题 ETF 名单变动: {themes ^ _THEME_ETFS}"
    for cfg in US_SECTOR_ETFS:
        assert cfg["etf"] and cfg["name"] and cfg["note"]
        unknown = [b for b in cfg["a_boards"]
                   if b not in _THS_INDUSTRY_NAMES | _THS_CONCEPT_NAMES]
        assert not unknown, f"{cfg['etf']} 映射了同花顺不存在的板块: {unknown}"
        # board_notes 的键必须是该 ETF 精确映射的板块（理由要与板块一一对应）
        if cfg.get("board_notes"):
            assert set(cfg["board_notes"]) <= set(cfg["a_boards"]), \
                f"{cfg['etf']} board_notes 含未映射板块: {set(cfg['board_notes']) - set(cfg['a_boards'])}"
        # 无板块映射的主题（如白银/AI/云）必须有精选个股兜底
        if not cfg["a_boards"]:
            picks = cfg.get("a_stock_picks") or {}
            codes = picks.get("codes") or []
            assert picks.get("name") and len(codes) >= 3, f"{cfg['etf']} 空 a_boards 且无精选兜底"
        for picks in [cfg.get("a_stock_picks")] if cfg.get("a_stock_picks") else []:
            assert picks["name"] and all(len(c) == 6 and c.isdigit() for c in picks["codes"]), \
                f"{cfg['etf']} 精选代码须为 6 位数字: {picks}"
            # reason_map 与精选代码一一对应（前端映射关系列的数据源，缺了列就空）
            rmap = picks.get("reason_map") or {}
            assert set(rmap) == set(picks["codes"]), \
                f"{cfg['etf']} reason_map 与 codes 不对齐: {set(rmap) ^ set(picks['codes'])}"
            assert all(v for v in rmap.values()), f"{cfg['etf']} reason_map 有空理由"
    # 同 group 内精确映射不重叠；跨 group 允许（铜(COPX)本就是材料(XLB)子集）
    for group in ("sector", "theme"):
        seen = {}
        for cfg in US_SECTOR_ETFS:
            if cfg.get("group", "sector") != group:
                continue
            for b in cfg["a_boards"]:
                assert b not in seen, f"{b} 同时映射到 {seen.get(b)} 和 {cfg['etf']}"
                seen[b] = cfg["etf"]


def test_theme_etfs_parse():
    """主题 ETF 报文与行业 ETF 同构，解析应直接可用（GDX 真实样例）。"""
    gdx = ('v_usGDX="200~金矿开采商ETF-VanEck~GDX.AM~102.83~99.85~102.65~33601603~0~0'
           '~102.58~100~0~0~0~0~0~0~0~0~102.86~200~0~0~0~0~0~0~0~0~~2026-08-21 16:00:01'
           '~2.98~2.98~103.25~101.77~USD~33601603~3450122655~~~~~~1.48~~~Vaneck~~~";')
    quotes = parse_tencent_quotes(gdx)
    assert len(quotes) == 1
    q = quotes[0]
    assert q["etf"] == "GDX" and q["close"] == 102.83 and q["prev_close"] == 99.85
    assert q["change_pct"] == 2.98 and q["trade_date"] == "2026-08-21"


def test_pick_stocks_ranking():
    """综合排名：涨幅名次 55% + 成交额名次 45%，剔 ST。"""
    stocks = [
        {"code": "1", "name": "ST差", "change_pct": 10.0, "turnover": 9e8},   # 被剔
        {"code": "2", "name": "高涨幅低成交", "change_pct": 9.0, "turnover": 1e6},
        {"code": "3", "name": "中涨幅高成交", "change_pct": 5.0, "turnover": 9e8},
        {"code": "4", "name": "低涨幅中成交", "change_pct": 1.0, "turnover": 5e7},
    ]
    out = _pick_stocks(stocks, 3)
    # 综合分：code3=0.55(涨幅rank1+成交额rank0) < code2=0.90 < code4=1.55；ST 剔除
    assert [s["code"] for s in out] == ["3", "2", "4"]
    assert set(out[0].keys()) >= {"code", "name", "price", "change_pct", "turnover"}


def test_stock_leaders_config():
    """个股映射护栏：id 唯一 / ticker 大写 / 映射股 6 位码且带理由 / 派生列表对齐 / 板块名存在于新浪快照。"""
    ids = [l["id"] for l in US_STOCK_LEADERS]
    assert len(ids) == len(set(ids)), "龙头 id 必须唯一"
    # 全量覆盖：A股交易员隔夜盯的主要美股方向都要有（47 家 / 65 只 ticker 量级）
    assert len(US_STOCK_LEADERS) >= 45
    assert len(US_LEADER_TICKERS) >= 60
    board_pool = _THS_INDUSTRY_NAMES | _THS_CONCEPT_NAMES
    all_tickers, all_codes, all_boards = set(), set(), set()
    for l in US_STOCK_LEADERS:
        assert l["tickers"], f"{l['id']} 缺 tickers"
        assert l["group"] and l["note"], f"{l['id']} 缺 group/note"
        assert len(set(l["tickers"])) == len(l["tickers"]), f"{l['id']} tickers 重复"
        for t in l["tickers"]:
            assert t == t.upper() and t.isalpha() and 1 <= len(t) <= 5, f"非法 ticker: {t}"
        assert len(l["a_stocks"]) >= 2, f"{l['id']} 映射股过少"
        for code, reason in l["a_stocks"]:
            assert re.fullmatch(r"\d{6}", code), f"{l['id']} 非法 A股代码: {code}"
            assert reason, f"{l['id']}/{code} 缺映射理由"
            all_codes.add(code)
        for b in l.get("a_boards") or []:
            assert b in board_pool, f"{l['id']} 板块不在同花顺行业/概念快照: {b}"
            all_boards.add(b)
        all_tickers.update(l["tickers"])
    assert set(US_LEADER_TICKERS) == all_tickers, "US_LEADER_TICKERS 须与表内 tickers 对齐"
    assert set(US_LEADER_A_CODES) == all_codes, "US_LEADER_A_CODES 须与表内映射码对齐"
    # 全量成分板块覆盖面：至少 15 家龙头挂了板块卡
    assert sum(1 for l in US_STOCK_LEADERS if l.get("a_boards")) >= 15
    assert len(all_boards) >= 15
