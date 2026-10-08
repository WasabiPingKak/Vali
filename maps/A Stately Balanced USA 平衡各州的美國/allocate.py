#!/usr/bin/env python3
"""A Stately Balanced USA 平衡各州的美國:分配腳本

從 locations/{州代碼小寫}.json 點池抽出各州配額,產出:
  - {地圖名}.json      合併匯入檔(檔名與 name 欄位取自資料夾名)
  - point-counts.md    點池與配額統計

不產生 distribution.json:行政區分佈由 CasualGuessr 匯入時自動計算。

分配規則:
  - 每州上限 CAP 點,點池不足者全收;個別州可用 CAP_OVERRIDES 調整
    (例如華盛頓特區只有一座城市,可視情況給較低配額)
  - 全圖總量須壓在 CasualGuessr 單張地圖上限 100,000 點以下
  - 波多黎各、關島、美屬維京群島等領地在 Vali 與 country-coder 都是獨立代碼,
    不在這張圖
  - 邊境過濾(單一國家地圖限定):剔除加拿大或墨西哥境內、以及距兩國邊界約 250m
    內的點,連美國側貼線點一起剔,避免外部工具的粗邊界資料誤判歸屬
  - 前端相容過濾:剔除 country-coder(CasualGuessr 前端判國套件)US 多邊形
    (本土、阿拉斯加、夏威夷)外的點,保證上傳後每點都判為美國
  - 船拍過濾:剔除不在美國陸地內且離岸超過約 400m 的點;400m 內的
    「離岸」點多是邊界資料精度問題(沿海道路、跨海橋、河中島),保留
  - 抽選走網格輪抽(約 11km 網格,跨格輪流取點),避免點位集中在都會區;
    格內新景(2020+)優先,不足配額才用舊景補位
  - 抽選用固定 seed,同輸入重跑結果相同
  - 匯入檔每點在 tags 追加州代碼(US-XX),方便在地圖編輯器中篩選

邊界資料:
scripts/gadm41_USA_0.json、scripts/gadm41_CAN_0.json(GADM 4.1,加拿大圖已在用)、
scripts/geoBoundaries-MEX-ADM0.geojson(geoBoundaries gbOpen,以 0.0003 度簡化)、
scripts/country-coder-borders.json(@rapideditor/country-coder 的 borders.json)
需要 shapely:pip install shapely

用法:
  python allocate.py
"""

import json
import math
import random
import sys
from datetime import date
from pathlib import Path

try:
    import shapely
    from shapely.geometry import shape
except ImportError:
    print("需要 shapely: pip install shapely", file=sys.stderr)
    sys.exit(1)

# Windows 主控台預設 cp950 可能印不出部分字元,避免統計印到一半崩潰
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

MAP_DIR = Path(__file__).parent
MAP_NAME = MAP_DIR.name
SCRIPTS_DIR = MAP_DIR.parent.parent / "scripts"
# CasualGuessr 單張地圖上限 100,000 點;原本 2,000 × 50 州 + 特區 1,000 = 101,000 超標,
# 按 100,000 / 101,000 等比壓縮:每州 1,980、特區 990,合計 99,990
CAP = 1_980
CAP_OVERRIDES: dict[str, int] = {"DC": 990}  # 華盛頓特區只有一座城市,減半
SEED = 42
NEW_YEAR = 2020  # 新景門檻
NEIGHBOR_FUZZ_DEG = 0.0025  # 距加拿大/墨西哥邊界約 250m 內視為模糊地帶,剔除
OFFSHORE_DEG = 0.004  # 離美國陸地約 400m 外視為船拍點,剔除
GRID_DEG = 0.1  # 抽選網格邊長,約 11km
US_LAND_FILE = "gadm41_USA_0.json"

STATES = {
    "AK": "阿拉斯加",
    "AL": "阿拉巴馬",
    "AR": "阿肯色",
    "AZ": "亞利桑那",
    "CA": "加利福尼亞",
    "CO": "科羅拉多",
    "CT": "康乃狄克",
    "DC": "華盛頓特區",
    "DE": "德拉瓦",
    "FL": "佛羅里達",
    "GA": "喬治亞",
    "HI": "夏威夷",
    "IA": "愛荷華",
    "ID": "愛達荷",
    "IL": "伊利諾",
    "IN": "印第安納",
    "KS": "堪薩斯",
    "KY": "肯塔基",
    "LA": "路易斯安那",
    "MA": "麻薩諸塞",
    "MD": "馬里蘭",
    "ME": "緬因",
    "MI": "密西根",
    "MN": "明尼蘇達",
    "MO": "密蘇里",
    "MS": "密西西比",
    "MT": "蒙大拿",
    "NC": "北卡羅來納",
    "ND": "北達科他",
    "NE": "內布拉斯加",
    "NH": "新罕布夏",
    "NJ": "紐澤西",
    "NM": "新墨西哥",
    "NV": "內華達",
    "NY": "紐約",
    "OH": "俄亥俄",
    "OK": "奧克拉荷馬",
    "OR": "奧勒岡",
    "PA": "賓夕法尼亞",
    "RI": "羅德島",
    "SC": "南卡羅來納",
    "SD": "南達科他",
    "TN": "田納西",
    "TX": "德克薩斯",
    "UT": "猶他",
    "VA": "維吉尼亞",
    "VT": "佛蒙特",
    "WA": "華盛頓",
    "WI": "威斯康辛",
    "WV": "西維吉尼亞",
    "WY": "懷俄明",
}


def load_boundary(name: str):
    path = SCRIPTS_DIR / name
    if not path.exists():
        sys.exit(
            f"找不到邊界資料 {path},下載連結可從 geoBoundaries API 取得:\n"
            f"https://www.geoboundaries.org/api/current/gbOpen/<ISO3>/ADM0/"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    return shape(data["features"][0]["geometry"])


def border_filter(pools: dict[str, list]) -> dict[str, list]:
    """剔除鄰國模糊地帶、前端判非美國的點與離岸船拍點。

    向量化 + prepared geometry:dwithin 含「在多邊形內」的情況
    (境內距離為 0),所以一個判斷式同時涵蓋境內與貼近邊界。
    """
    print("載入邊界資料...", flush=True)
    usa = load_boundary(US_LAND_FILE)
    neighbors = shapely.union_all([
        load_boundary("gadm41_CAN_0.json"),
        load_boundary("geoBoundaries-MEX-ADM0.geojson"),
    ])
    cc_borders = json.loads(
        (SCRIPTS_DIR / "country-coder-borders.json").read_text(encoding="utf-8")
    )
    # country-coder 的 US feature 沒有 geometry(虛擬分組),實際多邊形在
    # 「Contiguous United States」「Alaska」「Hawaii」三個子 feature
    # (country == "US"、無 iso1A2、無 level)。有 level 的是無人小島
    # (中途島、威克島等),有 iso1A2 的是領地(PR、GU、VI…),都不算進來
    cc_us = shapely.union_all([
        shape(f["geometry"]) for f in cc_borders["features"]
        if f.get("geometry")
        and f["properties"].get("country") == "US"
        and not f["properties"].get("iso1A2")
        and not f["properties"].get("level")
    ])
    shapely.prepare(usa)
    shapely.prepare(neighbors)
    shapely.prepare(cc_us)

    filtered = {}
    for st in sorted(pools):
        pool = pools[st]
        pts = shapely.points(
            [loc["lng"] for loc in pool], [loc["lat"] for loc in pool]
        )
        near_nb = shapely.dwithin(neighbors, pts, NEIGHBOR_FUZZ_DEG)
        cc_foreign = ~shapely.contains(cc_us, pts) & ~near_nb
        boat = ~shapely.dwithin(usa, pts, OFFSHORE_DEG) & ~near_nb & ~cc_foreign
        filtered[st] = [
            loc for loc, drop in zip(pool, near_nb | cc_foreign | boat) if not drop
        ]
        if near_nb.any() or cc_foreign.any() or boat.any():
            print(
                f"  US-{st}: 剔除鄰國模糊帶 {int(near_nb.sum())}、"
                f"前端判非US {int(cc_foreign.sum())}、"
                f"船拍/水上 {int(boat.sum())}",
                flush=True,
            )
    return filtered


def year(loc) -> int:
    tags = (loc.get("extra") or {}).get("tags") or []
    try:
        return int(tags[1])
    except (IndexError, ValueError):
        return 0


def grid_cell(loc) -> tuple[int, int]:
    """把座標歸進約 11km 見方的網格(經度隨緯度收斂,用 cos 補償)。"""
    lat = loc["lat"]
    lng_size = GRID_DEG / max(math.cos(math.radians(lat)), 0.15)
    return int(lat / GRID_DEG), int(loc["lng"] / lng_size)


def select_locations(st: str, pool: list, quota: int) -> list:
    """網格輪抽:點池切網格,跨網格一輪一輪各取一點,直到配額滿。

    均勻隨機抽會讓城市點數等比於街景密度,輪抽把每格點數拉平,
    都會區不再獨佔配額。格內排序為新景(2020+)優先、同組隨機,
    所以每格先貢獻最新的街景。結果維持點池原順序。
    """
    rng = random.Random(f"{SEED}:{st}")
    buckets: dict[tuple[int, int], list] = {}
    for i, loc in enumerate(pool):
        buckets.setdefault(grid_cell(loc), []).append((i, loc))
    for b in buckets.values():
        b.sort(key=lambda t: (year(t[1]) >= NEW_YEAR, rng.random()), reverse=True)

    keys = sorted(buckets)
    rng.shuffle(keys)  # 配額用罄時,決定哪些格子多拿一點的順序要隨機

    chosen, round_i = [], 0
    while len(chosen) < quota:
        progressed = False
        for k in keys:
            if round_i < len(buckets[k]):
                chosen.append(buckets[k][round_i])
                progressed = True
                if len(chosen) >= quota:
                    break
        if not progressed:  # 所有格子都取完仍不足配額
            break
        round_i += 1
    return [loc for _, loc in sorted(chosen, key=lambda t: t[0])]


def fmt(n: int) -> str:
    return f"{n:,}"


def write_point_counts(pools, quotas, new_counts, today):
    total_pool = sum(len(p) for p in pools.values())
    total_quota = sum(quotas.values())
    override_note = (
        ",個別調整:" + "、".join(
            f"{STATES[st]} {fmt(c)}" for st, c in CAP_OVERRIDES.items()
        )
        if CAP_OVERRIDES else ""
    )
    lines = [
        f"# {MAP_NAME}:各州點位統計",
        "",
        f"更新日期:{today}",
        "策略:`EvenlyByDistanceWithinCountry` + `fixedMinDistance: 100`,"
        "全州不框 geojson,輸出鎖定官方 panoId",
        "Filter:`Roads0 gt 2 or ArrowCount gte 3 or ClosestRiver lt 100 "
        "or ClosestRailway lt 100` + 預設 filter(排隧道、壞圖),不看建築密度",
        "邊境/船拍過濾:剔除距加拿大、墨西哥邊界約 250m 內的模糊帶點、"
        "country-coder(前端判國套件)US 多邊形外的點,與離美國陸地約 400m 外的"
        "船拍/水上點(本地 point-in-polygon)",
        "波多黎各、關島等領地是獨立代碼,不在這張圖",
        f"點池總量:**{len(pools)} 州/特區 / {fmt(total_pool)} 點**;"
        f"地圖配額:**{fmt(total_quota)} 點**"
        f"(每州上限 {fmt(CAP)}{override_note},點池不足者全收)",
        "抽選:約 11km 網格輪抽(跨格輪流取點,避免集中都會區),格內新景 2020+ 優先",
        "行政區分佈不輸出 distribution.json,由 CasualGuessr 匯入時自動計算",
        "依點池大小排序。",
        "",
        "| 排名 | 代碼 | 州 | 點池 | 配額 | 新景 | 佔全圖 |",
        "|---|---|---|---|---|---|---|",
    ]
    order = sorted(pools, key=lambda p: (-len(pools[p]), p))
    for rank, st in enumerate(order, 1):
        q = quotas[st]
        lines.append(
            f"| {rank} | US-{st} | {STATES[st]} | {fmt(len(pools[st]))} "
            f"| {fmt(q)} | {fmt(new_counts[st])} | {q / total_quota * 100:.2f}% |"
        )
    (MAP_DIR / "point-counts.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    today = date.today().isoformat()
    pools = {}
    for st in STATES:
        pools[st] = json.loads(
            (MAP_DIR / "locations" / f"{st.lower()}.json").read_text(encoding="utf-8")
        )
    pools = border_filter(pools)

    quotas = {
        st: min(len(pool), CAP_OVERRIDES.get(st, CAP)) for st, pool in pools.items()
    }
    merged, new_counts = [], {}
    for st in sorted(pools):
        chosen = select_locations(st, pools[st], quotas[st])
        new_counts[st] = sum(1 for loc in chosen if year(loc) >= NEW_YEAR)
        for loc in chosen:
            extra = dict(loc.get("extra") or {})
            extra["tags"] = list(extra.get("tags") or []) + [f"US-{st}"]
            merged.append({**loc, "extra": extra})

    (MAP_DIR / f"{MAP_NAME}.json").write_text(
        json.dumps({"name": MAP_NAME, "customCoordinates": merged},
                   ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    write_point_counts(pools, quotas, new_counts, today)

    print(f"合計 {fmt(len(merged))} 點")
    for st in sorted(quotas, key=lambda p: (-quotas[p], p)):
        print(f"  US-{st} {STATES[st]}: {fmt(quotas[st])} (點池 {fmt(len(pools[st]))})")


if __name__ == "__main__":
    main()
