"""A Starter World 入門的世界:國家清單與分配規則的 HTML 頁面

由 allocate.py 在分配完成後呼叫 write_html(),輸出 `A Starter World 入門的世界.html`。
這份 HTML 是本圖唯一的國家清單與點數統計,不另外維護 md 檔。
"""

import html
import json
from pathlib import Path

import shapely
from shapely.geometry import shape

MAP_DIR = Path(__file__).parent
MAP_NAME = MAP_DIR.name
OUT = MAP_DIR / f"{MAP_NAME}.html"
CONTINENT_DIRS = ["歐洲", "亞洲", "非洲", "北美洲", "南美洲", "大洋洲"]
FILE_CC = {"uk": "GB"}
KM_PER_DEG = 111
CITY_GAP_KM = 8  # 範圍框邊界相距小於此值視為同一城市
CITY_GAP_OVERRIDE_KM = {"US": 30}  # 洛杉磯市區框與聖費爾南多谷框相距約 26 km
HANDPICK_CITIES = {"BR": 1, "EG": 1, "BM": 1}  # 只靠手選的城市(巴西利亞、開羅、哈密爾頓)
WHOLE_REGION = {"AD", "LI", "LU", "MC", "SM", "HK", "MO", "SG", "CX"}  # 整國/整區收錄


def count_cities() -> dict[str, int]:
    """從各國範圍框算城市數。

    相近的框(邊界距離 < CITY_GAP_KM)合併成同一城市,
    框內沒有任何候選點的框不算(例如誤夾的他國框)。
    """
    result = {}
    for cont in CONTINENT_DIRS:
        for f in (MAP_DIR / cont).glob("*.geojson"):
            cc = FILE_CC.get(f.stem, f.stem.upper())
            data = json.loads(f.read_text(encoding="utf-8"))
            geoms = [shape(x["geometry"]) for x in data.get("features", [data])]
            pool_file = MAP_DIR / "locations" / f"{f.stem}.json"
            pts = json.loads(pool_file.read_text(encoding="utf-8")) if pool_file.exists() else []
            xs, ys = [p["lng"] for p in pts], [p["lat"] for p in pts]
            geoms = [g for g in geoms if xs and shapely.contains_xy(g, xs, ys).any()]
            gap = CITY_GAP_OVERRIDE_KM.get(cc, CITY_GAP_KM) / KM_PER_DEG
            parent = list(range(len(geoms)))

            def root(i: int) -> int:
                while parent[i] != i:
                    i = parent[i]
                return i

            for i in range(len(geoms)):
                for j in range(i + 1, len(geoms)):
                    if geoms[i].distance(geoms[j]) < gap:
                        parent[root(i)] = root(j)
            result[cc] = len({root(i) for i in range(len(geoms))})
    for cc, n in HANDPICK_CITIES.items():
        result[cc] = result.get(cc, 0) + n
    return result


def status(cc: str, pools: dict, quotas: dict) -> tuple[str, str]:
    if cc not in pools:
        return "t3", "全部手選"
    if quotas[cc] < pools[cc]:
        return "t1", "抽到上限"
    return "t2", "候選點全收"


def write_html(pools: dict[str, int], quotas: dict[str, int], auto_counts: dict[str, int],
               handpick_counts: dict[str, int], names: dict[str, str],
               continent_of: dict[str, str], group_of: dict[str, str],
               grand: int, today: str) -> None:
    """輸出 HTML。pools 為各國候選點數,continent_of 需含只有手選點的國家。"""
    snap = today
    all_ccs = (set(auto_counts) | set(handpick_counts)) - {"??"}
    unmapped = sorted(cc for cc in all_ccs if cc not in continent_of)
    if unmapped:
        print(f"警告:{unmapped} 無洲別歸屬,HTML 未列入")
    if handpick_counts.get("??"):
        print(f"警告:{handpick_counts['??']} 個手選點國別未歸屬(用 --geocode 補)")
    conts = []
    for cont in CONTINENT_DIRS:
        rows = [
            {"cc": cc, "name": names.get(cc, cc), "auto": auto_counts.get(cc, 0),
             "hand": handpick_counts.get(cc, 0)}
            for cc in all_ccs if continent_of.get(cc) == cont
        ]
        for r in rows:
            r["total"] = r["auto"] + r["hand"]
        rows.sort(key=lambda r: (-r["total"], r["cc"]))
        conts.append({"name": cont, "countries": rows})
    # 各組未封頂國家的配額即均等值
    base = {}
    for group in ("歐洲", "亞洲", "其他洲"):
        uncapped = [quotas[cc] for cc in pools
                    if group_of[cc] == group and quotas[cc] < pools[cc]]
        base[group] = min(uncapped, default=0)
    pool_count, pool_points = len(pools), f"{sum(pools.values()):,}"
    n_countries = sum(len(c["countries"]) for c in conts)
    auto_total = sum(x["auto"] for c in conts for x in c["countries"])
    hand_total = sum(x["hand"] for c in conts for x in c["countries"])
    max_total = max(x["total"] for c in conts for x in c["countries"])
    cities = count_cities()
    city_total = sum(cities.get(x["cc"], 0) for c in conts for x in c["countries"]
                     if x["cc"] not in WHOLE_REGION)
    whole_total = sum(1 for c in conts for x in c["countries"] if x["cc"] in WHOLE_REGION)
    e = html.escape

    nav = "".join(
        f'<a href="#c{i}">{e(c["name"])}<span>{len(c["countries"])}</span></a>'
        for i, c in enumerate(conts)
    )
    sections = []
    for i, c in enumerate(conts):
        cont_total = sum(x["total"] for x in c["countries"])
        cont_cities = sum(cities.get(x["cc"], 0) for x in c["countries"]
                          if x["cc"] not in WHOLE_REGION)
        rows = []
        for x in c["countries"]:
            cls, label = status(x["cc"], pools, quotas)
            pool = f"{pools[x['cc']]:,}" if x["cc"] in pools else "–"
            width = x["total"] / max_total * 100
            if x["cc"] in WHOLE_REGION:
                city = '<span class="whole">全境</span>'
            else:
                city = str(cities.get(x["cc"], "–"))
            rows.append(
                f'<tr><td class="cd">{x["cc"]}</td><td>{e(x["name"])}</td>'
                f'<td class="n">{city}</td>'
                f'<td class="n">{pool}</td><td class="n">{x["auto"]:,}</td>'
                f'<td class="n">{x["hand"] or ""}</td>'
                f'<td class="n b">{x["total"]:,}</td>'
                f'<td class="bar"><i style="width:{width:.1f}%"></i></td>'
                f'<td class="n">{x["total"] / grand * 100:.2f}%</td>'
                f'<td><span class="pill {cls}">{label}</span></td></tr>'
            )
        sections.append(
            f'<section id="c{i}"><h2>{e(c["name"])}<small>{len(c["countries"])} 國,'
            f'{cont_cities} 座城市,{cont_total:,} 點,佔 {cont_total / grand * 100:.1f}%'
            '</small></h2>'
            '<div class="tw"><table><thead><tr><th>代碼</th><th>國家</th>'
            '<th class="n">城市</th>'
            '<th class="n">候選點</th><th class="n">自動</th><th class="n">手選</th>'
            '<th class="n">合計</th><th></th><th class="n">佔全圖</th><th>狀態</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>'
        )

    OUT.write_text(f"""<!doctype html>
<html lang="zh-Hant-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(MAP_NAME)}:國家清單與分配規則</title>
<style>
:root {{
  --bg:#f7f7f5; --card:#fff; --fg:#1f2328; --mute:#6b7280; --line:#e5e7eb;
  --t1:#dcfce7; --t1f:#166534; --t2:#e0f2fe; --t2f:#075985;
  --t3:#fef3c7; --t3f:#92400e; --accent:#2563eb;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg:#111317; --card:#1a1d23; --fg:#e6e8eb; --mute:#9aa1ab; --line:#2a2f37;
    --t1:#14361f; --t1f:#86efac; --t2:#0c2e44; --t2f:#7dd3fc;
    --t3:#3b2a0a; --t3f:#fcd34d; --accent:#60a5fa;
  }}
}}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--fg);
  font:15px/1.6 system-ui,"Noto Sans TC","Microsoft JhengHei",sans-serif; }}
main {{ max-width:960px; margin:0 auto; padding:32px 20px 64px; }}
h1 {{ margin:0 0 4px; font-size:26px; }}
.sub {{ color:var(--mute); margin:0 0 20px; }}
.stats {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
  gap:12px; margin-bottom:20px; }}
.stat {{ background:var(--card); border:1px solid var(--line); border-radius:10px;
  padding:12px 16px; }}
.stat b {{ display:block; font-size:24px; font-variant-numeric:tabular-nums; }}
.stat span {{ color:var(--mute); font-size:13px; }}
.info {{ background:var(--card); border:1px solid var(--line); border-radius:10px;
  padding:6px 22px 14px; margin-bottom:20px; }}
.info h3 {{ font-size:16px; margin:16px 0 6px; }}
.info p, .info li {{ margin:4px 0; }}
.info ul {{ padding-left:20px; margin:4px 0; }}
.split {{ display:flex; height:28px; border-radius:6px; overflow:hidden; margin:8px 0;
  font-size:13px; }}
.split div {{ display:flex; align-items:center; justify-content:center; }}
nav {{ position:sticky; top:0; z-index:2; background:var(--bg); padding:10px 0;
  display:flex; gap:8px; flex-wrap:wrap; border-bottom:1px solid var(--line); }}
nav a {{ color:var(--fg); text-decoration:none; padding:4px 12px; border-radius:999px;
  border:1px solid var(--line); background:var(--card); }}
nav a:hover {{ border-color:var(--accent); }}
nav span {{ color:var(--mute); margin-left:6px; font-size:13px; }}
section {{ margin-top:28px; scroll-margin-top:60px; }}
h2 {{ font-size:20px; margin:0 0 10px; }}
h2 small {{ color:var(--mute); font-weight:normal; font-size:14px; margin-left:8px; }}
.tw {{ overflow-x:auto; background:var(--card); border:1px solid var(--line);
  border-radius:10px; }}
table {{ width:100%; border-collapse:collapse; }}
th, td {{ padding:7px 12px; text-align:left; border-bottom:1px solid var(--line);
  white-space:nowrap; }}
th {{ font-size:13px; color:var(--mute); font-weight:600; }}
tbody tr:last-child td {{ border-bottom:none; }}
tbody tr:hover {{ background:color-mix(in srgb, var(--accent) 6%, transparent); }}
.cd {{ font-family:ui-monospace,Consolas,monospace; color:var(--mute); }}
.n {{ text-align:right; font-variant-numeric:tabular-nums; }}
.b {{ font-weight:600; }}
.whole {{ color:var(--mute); font-size:13px; }}
.bar {{ width:22%; min-width:100px; }}
.bar i {{ display:block; height:8px; border-radius:4px; background:var(--accent);
  opacity:.75; }}
.pill {{ display:inline-block; padding:1px 10px; border-radius:999px; font-size:13px; }}
.t1 {{ background:var(--t1); color:var(--t1f); }}
.t2 {{ background:var(--t2); color:var(--t2f); }}
.t3 {{ background:var(--t3); color:var(--t3f); }}
</style>
</head>
<body>
<main>
<h1>{e(MAP_NAME)}</h1>
<p class="sub">國家清單與點數分配規則 · 更新日期 {snap}</p>

<div class="stats">
  <div class="stat"><b>{grand:,}</b><span>全圖點數</span></div>
  <div class="stat"><b>{n_countries}</b><span>國家與地區</span></div>
  <div class="stat"><b>{city_total}</b><span>城市(另有 {whole_total} 處全境收錄)</span></div>
  <div class="stat"><b>{auto_total:,}</b><span>自動挑選</span></div>
  <div class="stat"><b>{hand_total:,}</b><span>手動挑選</span></div>
</div>

<div class="info">
  <h3>這張圖在玩什麼</h3>
  <p>每個國家只框出 1 到 7 個主要城市，點位都在市區裡。適合初學者在熟悉的城市景觀中練習認國家。</p>

  <h3>候選點怎麼來</h3>
  <ul>
    <li>只在每國框好的城市範圍內找點。小國和城邦直接收錄全境，表格裡標成「全境」。</li>
    <li>只挑有線索的位置，像是十字路口、街景上有三個以上前進方向的地方，或靠近河流、鐵路的地方。</li>
    <li>點跟點至少相隔 100 公尺，避免擠在同一條街。</li>
    <li>排除隧道和畫質太差的街景。</li>
    <li>目前 {pool_count} 國共有 {pool_points} 個候選點。</li>
  </ul>

  <h3>規則一：先把全圖切成三塊</h3>
  <p>自動挑選的點固定 40,000 個。歐洲和亞洲國家很多，全部一起平分的話會佔掉大半張圖，所以各鎖 30%。</p>
  <div class="split">
    <div class="t1" style="width:30%">歐洲 12,000</div>
    <div class="t2" style="width:30%">亞洲 12,000</div>
    <div class="t3" style="width:40%">其他各洲 16,000</div>
  </div>

  <h3>規則二：同一塊裡各國平分</h3>
  <ul>
    <li>每塊的點數平均分給該塊的國家。</li>
    <li>候選點不夠平均數的國家，全部收進來，標成 <span class="pill t2">候選點全收</span>。</li>
    <li>這些國家用不完的份額，再分給其他國家，直到剩下的國家都能吃滿。吃滿的國家標成 <span class="pill t1">抽到上限</span>。</li>
    <li>目前每國上限：歐洲約 {base.get("歐洲", "?")} 點，亞洲約 {base.get("亞洲", "?")} 點，其他各洲約 {base.get("其他洲", "?")} 點。</li>
  </ul>

  <h3>規則三：國家內部新景優先</h3>
  <ul>
    <li>從該國候選點裡抽，先抽 2020 年以後拍的街景，新景不夠才用舊景補。</li>
    <li>每次重抽的結果都一樣，方便比對修改前後的差異。</li>
    <li>同一國的幾個城市之間沒有另外平分，範圍大、街景多的城市會分到比較多點。</li>
  </ul>

  <h3>手動挑選的點</h3>
  <ul>
    <li>世界知名地標，例如雪梨歌劇院、自由女神、泰姬瑪哈陵。</li>
    <li>程式挑不出來的地方，例如埃及、百慕達、聖誕島、巴西利亞，以及不丹的補點。</li>
    <li>手選點另外加在 40,000 點之外，跟自動點重複的照片會去掉。只有手選點的國家標成 <span class="pill t3">全部手選</span>。</li>
  </ul>
</div>

<nav>{nav}</nav>
{"".join(sections)}
</main>
</body>
</html>
""", encoding="utf-8")
