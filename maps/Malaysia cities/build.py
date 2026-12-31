#!/usr/bin/env python3
"""Malaysia cities：從 my_city.geojson 的城市框選點

直接讀 Vali 資料檔（data/Vali/MY/*.bin），每個城市框依配額選點，產出：
  - Malaysia cities.json   匯入檔，tags 為 [MY, 年份, 州代碼, 城市]
  - point-counts.md        各城市點數統計

選點規則：
  - 同一城市內任兩點至少相距 MIN_DIST 公尺，湊不滿配額的城市就選到選不出來為止
  - 最遠點抽樣讓點位在框內均勻散開，新畫質（解析度 8192）優先，不足才用舊畫質補
  - 剔除隧道、沒有地點描述、背包拍攝、解析度異常與不屬於該州的點
  - 剔除鄰國邊界 250m 內、country-coder 判非馬來西亞、離岸 400m 外的點
  - 固定 seed，同輸入重跑結果相同

用法：python build.py（需要 shapely、numpy）
"""

import json
import math
import os
import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import shape

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

MAP_DIR = Path(__file__).resolve().parent
MAP_NAME = MAP_DIR.name
REPO = MAP_DIR.parent.parent
SCRIPTS_DIR = REPO / "scripts"
DATA_DIR = Path(os.environ.get("VALI_DOWNLOAD_FOLDER", REPO / "data")) / "Vali" / "MY"
QUOTA = 150
# 配額不同的州與城市，其餘用 QUOTA
STATE_QUOTA = {"03": 125, "04": 175, "07": 175, "09": 175}  # 吉蘭丹、馬六甲、檳城、玻璃市
CITY_QUOTA = {"Langkawi": 175}
MIN_DIST = 50
SEED = 42
NEW_RES = 8192
NEIGHBOR_FUZZ_DEG = 0.0025
OFFSHORE_DEG = 0.004

# (州代碼, 城市, 概略緯度, 概略經度)：用來把沒有名稱的框對上城市
CITIES = [
    ("01", "Johor Bahru", 1.496, 103.753), ("01", "Kluang", 2.033, 103.324),
    ("01", "Muar", 2.049, 102.572), ("01", "Batu Pahat", 1.858, 102.942),
    ("01", "Mersing", 2.429, 103.839), ("01", "Endau", 2.654, 103.624),
    ("02", "Langkawi", 6.322, 99.841), ("02", "Alor Setar", 6.122, 100.364),
    ("02", "Sungai Petani", 5.649, 100.491), ("02", "Kulim", 5.379, 100.555),
    ("02", "Bukit Kayu Hitam", 6.498, 100.420),
    ("03", "Rantau Panjang", 6.017, 101.979), ("03", "Pengkalan Kubor", 6.223, 102.109),
    ("03", "Kota Bharu", 6.116, 102.242), ("03", "Tanah Merah", 5.813, 102.149),
    ("03", "Pasir Puteh", 5.836, 102.394), ("03", "Machang", 5.768, 102.218),
    ("03", "Gua Musang", 4.870, 101.959), ("04", "Melaka", 2.192, 102.248),
    ("04", "Alor Gajah", 2.374, 102.208), ("04", "Ayer Keroh", 2.254, 102.286),
    ("05", "Seremban", 2.707, 101.937), ("05", "Port Dickson", 2.542, 101.804),
    ("06", "Kuantan", 3.805, 103.316), ("06", "Temerloh", 3.445, 102.411),
    ("06", "Bentong", 3.506, 101.918), ("06", "Cameron Highlands", 4.472, 101.380),
    ("06", "Pekan", 3.526, 103.387), ("06", "Kuala Lipis", 4.181, 102.045),
    ("07", "George Town", 5.403, 100.321),
    ("07", "Bukit Mertajam", 5.351, 100.444),
    ("07", "Bayan Lepas", 5.311, 100.281), ("08", "Ipoh", 4.605, 101.092),
    ("08", "Sitiawan", 4.203, 100.675), ("08", "Teluk Intan", 4.008, 101.019),
    ("08", "Taiping", 4.860, 100.722), ("09", "Kangar", 6.438, 100.198),
    ("09", "Padang Besar", 6.657, 100.312), ("09", "Arau", 6.435, 100.274),
    ("09", "Kuala Perlis", 6.398, 100.134), ("10", "Klang", 3.055, 101.444),
    ("10", "Petaling Jaya", 3.096, 101.624), ("10", "Kuala Selangor", 3.332, 101.255),
    ("10", "Rawang", 3.314, 101.575), ("11", "Kuala Terengganu", 5.327, 103.136),
    ("11", "Dungun", 4.749, 103.418), ("11", "Chukai", 4.238, 103.423),
    ("11", "Jerteh", 5.737, 102.496), ("11", "Kuala Besut", 5.820, 102.563),
    ("12", "Kota Kinabalu", 5.972, 116.090), ("12", "Sandakan", 5.840, 118.088),
    ("12", "Lahad Datu", 5.028, 118.335), ("12", "Kudat", 6.895, 116.850),
    ("12", "Tawau", 4.262, 117.887), ("12", "Semporna", 4.475, 118.612),
    ("13", "Kuching", 1.546, 110.354),
    ("13", "Sibu", 2.314, 111.839), ("13", "Bintulu", 3.189, 113.061),
    ("13", "Miri", 4.408, 113.996), ("13", "Limbang", 4.753, 115.012),
    ("14", "Kuala Lumpur", 3.149, 101.692), ("15", "Labuan", 5.280, 115.243),
    ("04", "Jasin", 2.293, 102.412), ("05", "Bahau", 2.805, 102.398),
    ("07", "Nibong Tebal", 5.173, 100.481), ("08", "Gerik", 5.438, 101.131),
    ("10", "Kajang", 2.991, 101.795),
    ("16", "Putrajaya", 2.931, 101.690),
]


def varint(b, p):
    r = s = 0
    while True:
        c = b[p]
        p += 1
        r |= (c & 127) << s
        if c < 128:
            return r, p
        s += 7


def fields(b, p, e):
    """解一層 protobuf 訊息，回傳 {欄位編號: 值}，巢狀訊息與字串回傳 (起, 迄)。"""
    o = {}
    while p < e:
        k, p = varint(b, p)
        w = k & 7
        if w == 0:
            v, p = varint(b, p)
        elif w == 1:
            v = struct.unpack_from("<d", b, p)[0]
            p += 8
        elif w == 2:
            n, p = varint(b, p)
            v = (p, p + n)
            p += n
        else:
            raise ValueError(f"未預期的 wire type {w}")
        o[k >> 3] = v
    return o


def load_state(args):
    """讀一州的資料檔，只留下落在任一城市框外接矩形內的點。欄位編號見 Location.cs。"""
    path, boxes = args
    b = Path(path).read_bytes()
    out, p = [], 0
    while p < len(b):
        if b[p] != 10:
            raise ValueError(f"{path} 格式不符")
        n, p = varint(b, p + 1)
        loc = fields(b, p, p + n)
        p += n
        g = fields(b, *loc[4])
        lat, lng = g[2], g[3]
        if not any(x0 <= lng <= x1 and y0 <= lat <= y1 for x0, y0, x1, y1 in boxes):
            continue
        osm = fields(b, *loc[5])
        # 同 Vali 預設篩選：排除隧道、沒有地點描述與背包拍攝的點
        if osm.get(10, 0) or g.get(12) == 0 or g.get(13, 0):
            continue
        out.append({
            "lat": lat, "lng": lng, "pano": b[g[1][0]:g[1][1]].decode(),
            "heading": round(g.get(4, 0.0)) % 360,
            "year": g.get(7, 0), "month": g.get(8, 0), "res": g.get(14, 0),
            "state": path[-6:-4],
        })
    return out


def boundary(name):
    data = json.loads((SCRIPTS_DIR / name).read_text(encoding="utf-8"))
    return shape(data["features"][0]["geometry"])


def geo_keep(pts):
    """回傳通過邊境、前端判國與離岸檢查的遮罩。"""
    malaysia = boundary("geoBoundaries-MYS-ADM0.geojson")
    neighbors = shapely.union_all(
        [boundary(f"geoBoundaries-{c}-ADM0.geojson") for c in ("THA", "IDN", "BRN", "SGP")]
    )
    cc = json.loads((SCRIPTS_DIR / "country-coder-borders.json").read_text(encoding="utf-8"))
    cc_my = shapely.union_all([
        shape(f["geometry"]) for f in cc["features"]
        if f.get("geometry") and "MY" in (f["properties"].get("iso1A2"),
                                          f["properties"].get("country"))
    ])
    for g in (malaysia, neighbors, cc_my):
        shapely.prepare(g)
    return (~shapely.dwithin(neighbors, pts, NEIGHBOR_FUZZ_DEG)
            & shapely.contains(cc_my, pts)
            & shapely.dwithin(malaysia, pts, OFFSHORE_DEG))


def pick(xy, is_new, quota, rng):
    """最遠點抽樣：先從新畫質選，選不出間隔足夠的點才輪到舊畫質。"""
    chosen, dist = [], np.full(len(xy), np.inf)
    for mask in (is_new, ~is_new):
        idx = np.flatnonzero(mask)
        while len(idx) and len(chosen) < quota:
            i = int(rng.choice(idx)) if not chosen else int(idx[np.argmax(dist[idx])])
            if dist[i] < MIN_DIST:
                break
            chosen.append(i)
            dist = np.minimum(dist, np.hypot(*(xy - xy[i]).T))
    return chosen


def main():
    geo = json.loads((MAP_DIR / "my_city.geojson").read_text(encoding="utf-8"))
    boxes = [shape(f["geometry"]) for f in geo["features"]]
    matched = []
    for st, name, lat, lng in sorted(CITIES, key=lambda c: c[0]):
        # 用框的中心比對，凹形的框中心可能落在框外，不能用 contains
        hit = [g for g in boxes if g.centroid.distance(shapely.Point(lng, lat)) < 0.01]
        if len(hit) != 1:
            sys.exit(f"{name} 對到 {len(hit)} 個框，請更新 CITIES")
        matched.append((st, name, hit[0]))
    if len({id(g) for *_, g in matched}) != len(boxes):
        sys.exit("有框沒對到城市，請更新 CITIES")

    files = sorted(DATA_DIR.glob("*.bin"), key=lambda f: -f.stat().st_size)
    bounds = [g.bounds for g in boxes]
    with ProcessPoolExecutor(6) as ex:
        parts = ex.map(load_state, [(str(f), bounds) for f in files])
        locs = list({r["pano"]: r for part in parts for r in part}.values())
    pts = shapely.points([r["lng"] for r in locs], [r["lat"] for r in locs])
    ok = np.array([r["res"] in (6656, 8192) for r in locs])
    ok &= geo_keep(pts)
    state = np.array([r["state"] for r in locs])

    merged, rows = [], []
    for st, name, g in matched:
        inside = shapely.contains(g, pts)
        idx = np.flatnonzero(inside & ok & (state == st))
        pool = sorted((locs[i] for i in idx), key=lambda r: r["pano"])
        k = 111_320 * math.cos(math.radians(g.centroid.y))
        xy = np.array([(r["lng"] * k, r["lat"] * 110_574) for r in pool])
        quota = CITY_QUOTA.get(name, STATE_QUOTA.get(st, QUOTA))
        is_new = np.array([r["res"] == NEW_RES for r in pool])
        sel = pick(xy, is_new, quota, np.random.default_rng(SEED))
        rows.append((st, name, int(inside.sum()), len(pool), quota, len(sel), int(is_new[sel].sum())))
        for i in sel:
            r = pool[i]
            merged.append({
                "lat": r["lat"], "lng": r["lng"], "heading": r["heading"],
                "pitch": 0, "zoom": 0, "panoId": r["pano"],
                "extra": {"tags": ["MY", str(r["year"]), f"MY-{st}", name],
                          "panoDate": f"{r['year']}-{r['month']:02d}"},
            })

    body = ",\n".join(json.dumps(m, ensure_ascii=False, separators=(",", ":")) for m in merged)
    (MAP_DIR / f"{MAP_NAME}.json").write_text(
        f'{{"name":{json.dumps(MAP_NAME)},"customCoordinates":[\n{body}\n]}}\n',
        encoding="utf-8", newline="\n")
    md = [f"# {MAP_NAME}：各城市點數", "",
          f"共 {len(rows)} 個城市、{len(merged):,} 點。每城最多選到配額，"
          f"同城任兩點至少相距 {MIN_DIST}m，新畫質優先。", "",
          "| 州 | 城市 | 框內可用 | 過濾後 | 配額 | 選取 | 其中新畫質 |",
          "|---|---|---:|---:|---:|---:|---:|"]
    md += [f"| MY-{s} | {n} | {a:,} | {b:,} | {q} | {c} | {d} |"
           for s, n, a, b, q, c, d in rows]
    (MAP_DIR / "point-counts.md").write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(md[2:]))


if __name__ == "__main__":
    main()
