#!/usr/bin/env python3
"""A Regionally Balanced Iceland 平衡大區的冰島:分配腳本

從 locations/is-{大區編號}.json(標準 filter 池)與 locations/is-{大區編號}-curve.json
(彎道池)合併出各大區點池,抽出配額,產出:
  - {地圖名}.json      合併匯入檔(檔名與 name 欄位取自資料夾名)
  - point-counts.md    點池與配額統計

不產生 distribution.json:行政區分佈由 CasualGuessr 匯入時自動計算。

分配規則:
  - 兩段式 filter:冰島路網稀疏、沒有鐵路,標準 filter(路口、三岔以上、河邊、鐵路邊)
    會砍掉八成點,所以 run-all.sh 每區另跑一個彎道 pass(neighbor filter:60m 內有鄰點
    車頭方向差超過 20°,modulo 180 處理雙向道路反向經過)。Vali 的 neighbor filter 跟
    globalLocationFilter 是 AND,做不到 OR,所以在這裡合併:標準池優先,彎道池只補
    panoId 不重複、且離已收點超過 MERGE_MIN_DIST_M 的點(兩池各自稀疏過 100m,
    聯集會出現相距不到 100m 的點對)
  - 冰島沒有一級行政區政府,唯一的地方政府是 64 個市鎮;這 8 個大區(landshlutar)
    是統計與郵政用分區,ISO 3166-2:IS 與 geoBoundaries ADM1 都採用,所以拿來當
    平衡單位。市鎮不跨大區,Vali「整個市鎮歸一區」的標記理論上不會錯區,
    但分配前仍用 geoBoundaries ADM1 逐點重新歸區驗證一次,配額與 tags 以重歸區後為準
  - 每個大區上限 CAP 點,點池不足者全收;CAP 設 None 表示不設上限、全收。
    個別大區可用 CAP_OVERRIDES 調整(例如首都區面積小、點池卻最大)
  - 冰島沒有陸地鄰國,不做鄰國模糊帶過濾
  - 前端相容過濾:剔除 country-coder(CasualGuessr 前端判國套件)IS 多邊形
    外的點,保證上傳後每點都判為冰島
  - 船拍過濾:剔除不在冰島陸地內且離岸超過約 400m 的點;400m 內的
    「離岸」點多是邊界資料精度問題(沿海道路、跨海橋、河中島),保留
  - 抽選走網格輪抽(約 11km 網格,跨格輪流取點),避免點位集中在都會區;
    格內新景(2020+)優先,不足配額才用舊景補位
  - 抽選用固定 seed,同輸入重跑結果相同
  - 匯入檔每點在 tags 追加大區代碼(IS-N),方便在地圖編輯器中篩選

邊界資料:
scripts/geoBoundaries-ISL-ADM0.geojson(geoBoundaries gbOpen,來源為冰島國家
地理資料入口 Lýsigagnagátt 2020 年版,1.9MB、104 個多邊形,夠小不另外簡化)、
scripts/geoBoundaries-ISL-ADM1.geojson(同來源,OSM 2017 年版 8 大區,3.0MB,
shapeISO 已是 ISO 代碼 IS-1 ~ IS-8)、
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
CAP: int | None = 1_200  # None = 不設上限,各區全收;西北區、南半島點池不足 1,200,全收
CAP_OVERRIDES: dict[str, int] = {}
SEED = 42
NEW_YEAR = 2020  # 新景門檻
OFFSHORE_DEG = 0.004  # 離冰島陸地約 400m 外視為船拍點,剔除
GRID_DEG = 0.1  # 抽選網格邊長,約 11km
MERGE_MIN_DIST_M = 100  # 合併彎道池時,離已收點不到這個距離的點不補,維持 100m 稀疏

REGIONS = {
    "1": "首都區",
    "2": "南半島",
    "3": "西部區",
    "4": "西峽灣區",
    "5": "西北區",
    "6": "東北區",
    "7": "東部區",
    "8": "南部區",
}


def load_geojson(name: str) -> dict:
    path = SCRIPTS_DIR / name
    if not path.exists():
        sys.exit(
            f"找不到邊界資料 {path},下載連結可從 geoBoundaries API 取得:\n"
            f"https://www.geoboundaries.org/api/current/gbOpen/<ISO3>/<ADM0|ADM1>/"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def load_boundary(name: str):
    return shape(load_geojson(name)["features"][0]["geometry"])


def merge_pools(std: list, curve: list) -> tuple[list, int]:
    """標準池全收,彎道池補進 panoId 不重複、且離已收點 >= MERGE_MIN_DIST_M 的點。

    距離判斷用本地等距近似:經度乘 cos(緯度)後,1 度 ≈ 111.32km。
    以 100m 見方的網格雜湊做鄰近查詢,逐點插入,所以彎道池內部也會互相稀疏。
    回傳 (合併後點池, 實際補進的彎道點數)。
    """
    cell = MERGE_MIN_DIST_M / 111_320  # 100m 對應的緯度度數
    cos_lat = math.cos(math.radians(sum(l["lat"] for l in std + curve) / max(len(std) + len(curve), 1)))

    def key(loc):
        return int(loc["lat"] / cell), int(loc["lng"] * cos_lat / cell)

    def too_close(loc, grid):
        ky, kx = key(loc)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for other in grid.get((ky + dy, kx + dx), ()):
                    dlat = (loc["lat"] - other["lat"]) * 111_320
                    dlng = (loc["lng"] - other["lng"]) * cos_lat * 111_320
                    if dlat * dlat + dlng * dlng < MERGE_MIN_DIST_M ** 2:
                        return True
        return False

    grid: dict[tuple[int, int], list] = {}
    merged = []
    for loc in std:
        grid.setdefault(key(loc), []).append(loc)
        merged.append(loc)
    seen = {loc["panoId"] for loc in std}
    added = 0
    for loc in curve:
        if loc["panoId"] in seen or too_close(loc, grid):
            continue
        seen.add(loc["panoId"])
        grid.setdefault(key(loc), []).append(loc)
        merged.append(loc)
        added += 1
    return merged, added


def retag_regions(pools: dict[str, list]) -> dict[str, list]:
    """把所有點池合併後,用 geoBoundaries 大區邊界逐點重新歸區。

    落在所有大區多邊形外的點(海岸簡化縫隙)歸給最近的大區;
    歸到 REGIONS 以外的區直接丟掉(冰島應該不會發生)。
    """
    print("以大區邊界重新歸區...", flush=True)
    feats = load_geojson("geoBoundaries-ISL-ADM1.geojson")["features"]
    codes, geoms = [], []
    for f in feats:
        codes.append(f["properties"]["shapeISO"].removeprefix("IS-"))
        geoms.append(shape(f["geometry"]))
    for g in geoms:
        shapely.prepare(g)

    all_pts = [loc for rg in sorted(pools) for loc in pools[rg]]
    pts = shapely.points(
        [loc["lng"] for loc in all_pts], [loc["lat"] for loc in all_pts]
    )
    assigned = [None] * len(all_pts)
    for code, g in zip(codes, geoms):
        for i in shapely.contains(g, pts).nonzero()[0]:
            assigned[i] = code
    gaps = [i for i, a in enumerate(assigned) if a is None]
    if gaps:
        gap_pts = pts[gaps]
        dists = [shapely.distance(g, gap_pts) for g in geoms]
        for k, i in enumerate(gaps):
            assigned[i] = codes[min(range(len(geoms)), key=lambda j: dists[j][k])]

    retagged: dict[str, list] = {rg: [] for rg in REGIONS}
    dropped = 0
    for loc, code in zip(all_pts, assigned):
        if code not in retagged:
            dropped += 1
            continue
        retagged[code].append(loc)
    before = {rg: len(pools[rg]) for rg in pools}
    for rg in sorted(retagged):
        diff = len(retagged[rg]) - before.get(rg, 0)
        if diff:
            print(
                f"  IS-{rg}: {before.get(rg, 0):,} → {len(retagged[rg]):,} ({diff:+,})",
                flush=True,
            )
    if gaps:
        print(f"  邊界縫隙歸最近大區:{len(gaps)} 點", flush=True)
    if dropped:
        print(f"  歸到 REGIONS 以外的區,丟棄:{dropped} 點", flush=True)
    return retagged


def border_filter(pools: dict[str, list]) -> dict[str, list]:
    """剔除前端判非冰島的點與離岸船拍點。

    向量化 + prepared geometry:dwithin 含「在多邊形內」的情況
    (境內距離為 0),所以一個判斷式同時涵蓋境內與貼近海岸。
    """
    print("載入邊界資料...", flush=True)
    iceland = load_boundary("geoBoundaries-ISL-ADM0.geojson")
    cc_borders = json.loads(
        (SCRIPTS_DIR / "country-coder-borders.json").read_text(encoding="utf-8")
    )
    # country-coder 的 IS feature 自己就帶多邊形(沒有子 feature),直接取用
    cc_is = shapely.union_all([
        shape(f["geometry"]) for f in cc_borders["features"]
        if f.get("geometry") and f["properties"].get("iso1A2") == "IS"
    ])
    shapely.prepare(iceland)
    shapely.prepare(cc_is)

    filtered = {}
    for rg in sorted(pools):
        pool = pools[rg]
        pts = shapely.points(
            [loc["lng"] for loc in pool], [loc["lat"] for loc in pool]
        )
        cc_foreign = ~shapely.contains(cc_is, pts)
        boat = ~shapely.dwithin(iceland, pts, OFFSHORE_DEG) & ~cc_foreign
        filtered[rg] = [
            loc for loc, drop in zip(pool, cc_foreign | boat) if not drop
        ]
        if cc_foreign.any() or boat.any():
            print(
                f"  IS-{rg}: 剔除前端判非IS {int(cc_foreign.sum())}、"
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


def select_locations(rg: str, pool: list, quota: int) -> list:
    """網格輪抽:點池切網格,跨網格一輪一輪各取一點,直到配額滿。

    均勻隨機抽會讓城市點數等比於街景密度,輪抽把每格點數拉平,
    都會區不再獨佔配額。格內排序為新景(2020+)優先、同組隨機,
    所以每格先貢獻最新的街景。結果維持點池原順序。
    """
    rng = random.Random(f"{SEED}:{rg}")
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


def quota_for(rg: str, pool_size: int) -> int:
    cap = CAP_OVERRIDES.get(rg, CAP)
    return pool_size if cap is None else min(pool_size, cap)


def write_point_counts(pools, quotas, new_counts, curve_added, today):
    total_pool = sum(len(p) for p in pools.values())
    total_quota = sum(quotas.values())
    override_note = (
        ",個別調整:" + "、".join(
            f"{REGIONS[rg]} {fmt(c)}" for rg, c in CAP_OVERRIDES.items()
        )
        if CAP_OVERRIDES else ""
    )
    cap_note = (
        f"不設上限,各區全收{override_note}" if CAP is None
        else f"每區上限 {fmt(CAP)}{override_note},點池不足者全收"
    )
    lines = [
        f"# {MAP_NAME}:各大區點位統計",
        "",
        f"更新日期:{today}",
        "策略:`EvenlyByDistanceWithinCountry` + `fixedMinDistance: 100`,"
        "全區不框 geojson,輸出鎖定官方 panoId",
        "Filter:兩段式。標準 pass `Roads0 gt 2 or ArrowCount gte 3 or ClosestRiver lt 100 "
        "or ClosestRailway lt 100`,加上彎道 pass(neighbor filter:60m 內有鄰點車頭方向差超過 20°),"
        "兩池以 panoId 與 100m 距離去重合併;都加預設 filter(排隧道、壞圖),不看建築密度。"
        "冰島路網稀疏、無鐵路,只用標準 filter 會砍掉八成點,所以補彎道",
        f"彎道補點:合計 {fmt(sum(curve_added.values()))} 點來自彎道 pass",
        "邊境/船拍過濾:冰島沒有陸地鄰國,只剔除 country-coder(前端判國套件)"
        "IS 多邊形外的點,與離冰島陸地約 400m 外的船拍/水上點(本地 point-in-polygon)",
        "大區歸屬:8 個大區(landshlutar)是統計分區,不是行政區政府;分配前以 geoBoundaries "
        "ADM1 邊界逐點重新歸區驗證",
        f"點池總量:**{len(pools)} 大區 / {fmt(total_pool)} 點**;"
        f"地圖配額:**{fmt(total_quota)} 點**({cap_note})",
        "抽選:約 11km 網格輪抽(跨格輪流取點,避免集中都會區),格內新景 2020+ 優先",
        "行政區分佈不輸出 distribution.json,由 CasualGuessr 匯入時自動計算",
        "依點池大小排序。",
        "",
        "| 排名 | 代碼 | 大區 | 點池 | 配額 | 新景 | 佔全圖 |",
        "|---|---|---|---|---|---|---|",
    ]
    order = sorted(pools, key=lambda p: (-len(pools[p]), p))
    for rank, rg in enumerate(order, 1):
        q = quotas[rg]
        lines.append(
            f"| {rank} | IS-{rg} | {REGIONS[rg]} | {fmt(len(pools[rg]))} "
            f"| {fmt(q)} | {fmt(new_counts[rg])} | {q / total_quota * 100:.2f}% |"
        )
    (MAP_DIR / "point-counts.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    today = date.today().isoformat()
    pools, curve_added = {}, {}
    print("合併標準池與彎道池...", flush=True)
    for rg in REGIONS:
        std = json.loads(
            (MAP_DIR / "locations" / f"is-{rg}.json").read_text(encoding="utf-8")
        )
        curve = json.loads(
            (MAP_DIR / "locations" / f"is-{rg}-curve.json").read_text(encoding="utf-8")
        )
        pools[rg], curve_added[rg] = merge_pools(std, curve)
        print(
            f"  IS-{rg}: 標準 {len(std):,} + 彎道 {len(curve):,} → 補進 {curve_added[rg]:,},"
            f"合併 {len(pools[rg]):,}",
            flush=True,
        )
    pools = retag_regions(pools)
    pools = border_filter(pools)

    quotas = {rg: quota_for(rg, len(pool)) for rg, pool in pools.items()}
    merged, new_counts = [], {}
    for rg in sorted(pools):
        chosen = select_locations(rg, pools[rg], quotas[rg])
        new_counts[rg] = sum(1 for loc in chosen if year(loc) >= NEW_YEAR)
        for loc in chosen:
            extra = dict(loc.get("extra") or {})
            extra["tags"] = list(extra.get("tags") or []) + [f"IS-{rg}"]
            merged.append({**loc, "extra": extra})

    (MAP_DIR / f"{MAP_NAME}.json").write_text(
        json.dumps({"name": MAP_NAME, "customCoordinates": merged},
                   ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    write_point_counts(pools, quotas, new_counts, curve_added, today)

    print(f"合計 {fmt(len(merged))} 點")
    for rg in sorted(quotas, key=lambda p: (-quotas[p], p)):
        print(f"  IS-{rg} {REGIONS[rg]}: {fmt(quotas[rg])} (點池 {fmt(len(pools[rg]))})")


if __name__ == "__main__":
    main()
