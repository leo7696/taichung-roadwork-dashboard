import os
import math
import json
import requests
import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import folium
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium
import plotly.express as px
from datetime import datetime, timedelta

st.set_page_config(page_title="台中市道路施工互動式儀表板", layout="wide")
st.title("台中市道路施工互動式儀表板")
st.caption("資料來源：臺中市政府資料開放平臺（臺中市交通維持計畫資料集）")

# 定義「位於路線上」的距離門檻（公尺）
ON_ROUTE_THRESHOLD_M = 50

# --- 路線規劃與地理編碼函式 (免費免 API Key + 快取) ---
@st.cache_data(ttl=3600, show_spinner=False)
def geocode_address(address: str):
    """使用 OpenStreetMap Nominatim 將地址/地標轉為 (lat, lon)，結果快取 1 小時"""
    query = address.strip()
    if "台中" not in query and "臺中" not in query:
        query = f"台中市 {query}"
    url = "https://nominatim.openstreetmap.org/search"
    params = {"q": query, "format": "json", "limit": 1}
    headers = {"User-Agent": "TaichungRoadworkDashboard/1.0"}
    try:
        res = requests.get(url, params=params, headers=headers, timeout=8)
        res.raise_for_status()
        data = res.json()
        if data:
            return float(data[0]["lat"]), float(data[0]["lon"]), data[0].get("display_name", address)
    except Exception:
        pass
    return None, None, None

@st.cache_data(ttl=3600, show_spinner=False)
def get_routes(start_lat, start_lon, end_lat, end_lon):
    """使用 OSRM 取得多條實際道路行駛軌跡（含距離與預估時間），結果快取 1 小時"""
    url = f"https://router.project-osrm.org/route/v1/driving/{start_lon},{start_lat};{end_lon},{end_lat}"
    params = {
        "overview": "full",
        "geometries": "geojson",
        "alternatives": "true"
    }
    try:
        res = requests.get(url, params=params, timeout=10)
        res.raise_for_status()
        data = res.json()
        routes = data.get("routes", [])
        if routes:
            parsed = []
            for r in routes[:3]:
                coords = [(c[1], c[0]) for c in r["geometry"]["coordinates"]]
                dist_km = r.get("distance", 0.0) / 1000.0
                dur_min = r.get("duration", 0.0) / 60.0
                parsed.append({
                    "coords": coords,
                    "distance_km": dist_km,
                    "duration_min": dur_min
                })
            return parsed
    except Exception:
        pass
    return [{
        "coords": [(start_lat, start_lon), (end_lat, end_lon)],
        "distance_km": None,
        "duration_min": None
    }]

def point_to_segment_distance_m(px, py, ax, ay, bx, by):
    """計算點 (lat, lon) 到線段 A-B 的近似距離（公尺）"""
    lat_scale = 110750.0
    lon_scale = 101700.0
    p_x, p_y = py * lon_scale, px * lat_scale
    a_x, a_y = ay * lon_scale, ax * lat_scale
    b_x, b_y = by * lon_scale, bx * lat_scale

    abx, aby = b_x - a_x, b_y - a_y
    ab_len_sq = abx * abx + aby * aby
    if ab_len_sq == 0:
        return math.hypot(p_x - a_x, p_y - a_y)
    t = max(0.0, min(1.0, ((p_x - a_x) * abx + (p_y - a_y) * aby) / ab_len_sq))
    proj_x = a_x + t * abx
    proj_y = a_y + t * aby
    return math.hypot(p_x - proj_x, p_y - proj_y)

def min_distance_to_route_m(lat, lon, route_coords):
    """計算施工點到整條路線的最短距離（公尺）"""
    min_dist = float("inf")
    step = 1 if len(route_coords) < 150 else 2
    pts = route_coords[::step]
    if pts[-1] != route_coords[-1]:
        pts.append(route_coords[-1])
    for i in range(len(pts) - 1):
        d = point_to_segment_distance_m(lat, lon, pts[i][0], pts[i][1], pts[i+1][0], pts[i+1][1])
        if d < min_dist:
            min_dist = d
    return min_dist

def classify_route_impact(dist_m, buffer_m):
    """依距離分類施工點對行進路線的影響"""
    if pd.isna(dist_m):
        return "無座標資料"
    if dist_m <= ON_ROUTE_THRESHOLD_M:
        return "位於路線上"
    elif dist_m <= buffer_m:
        return "疑似附近"
    else:
        return "未影響路線"

def evaluate_route_impacts(df_candidates, route_coords, buffer_m):
    """計算某條路線對應所有施工點的距離與影響分級"""
    def calc_dist_row(r):
        if pd.isna(r["lat"]) or pd.isna(r["lon"]):
            return pd.NA
        return round(min_distance_to_route_m(r["lat"], r["lon"], route_coords))

    dists = df_candidates.apply(calc_dist_row, axis=1)
    impacts = dists.apply(lambda d: classify_route_impact(d, buffer_m))
    on_cnt = int((impacts == "位於路線上").sum())
    near_cnt = int((impacts == "疑似附近").sum())
    return dists, impacts, on_cnt, near_cnt

# --- 像素風 Q 版桌寵（施工工人 + 包工頭） ---
def render_pixel_pets(show_worker, show_foreman, total_active, top_dist, ending_soon, on_route_count=None):
    worker_quotes = [
        "施工中，經過請慢行！",
        f"目前共有 {total_active} 筆施工案件喔。",
        f"現在施工最集中的是 {top_dist}！",
        "出門前可以先查一下路線。",
        "戴好安全帽，平安最重要！",
        "點我可以跟我打招呼喔。",
    ]
    foreman_quotes = [
        f"大家抓緊進度，本週有 {ending_soon} 筆將結束！",
        f"{top_dist} 是目前的重點施工區。",
        "圖面確認好了再動工，安全第一！",
        "我是包工頭，有狀況隨時回報。",
        f"目前場上總共列管 {total_active} 件案子。",
        "提醒用路人提前改道，別塞在車陣裡！",
    ]
    if on_route_count is not None:
        if on_route_count > 0:
            worker_quotes.insert(0, f"注意！路線上有 {on_route_count} 處施工！")
            foreman_quotes.insert(0, f"回報：路線上有 {on_route_count} 處施工要留意！")
        else:
            worker_quotes.insert(0, "這條路線目前很順暢喔！")
            foreman_quotes.insert(0, "這條路線沒問題，可以安心出發！")

    pets_config = []
    if show_worker:
        pets_config.append({
            "id": "pixel-worker",
            "quotes": worker_quotes,
            "startX": 40,
            "dir": 1,
            "speed": 1.4,
            "pauseChance": 0.25,
            "svg": """
              <svg viewBox="0 0 16 16" width="56" height="56" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges">
                <rect x="5" y="1" width="6" height="1" fill="#FACC15"/>
                <rect x="4" y="2" width="8" height="2" fill="#FACC15"/>
                <rect x="5" y="2" width="2" height="1" fill="#FEF08A"/>
                <rect x="7" y="1" width="2" height="2" fill="#EAB308"/>
                <rect x="3" y="4" width="10" height="1" fill="#EAB308"/>
                <rect x="4" y="5" width="8" height="4" fill="#FDE6C4"/>
                <rect x="5" y="6" width="1" height="2" fill="#1F2937"/>
                <rect x="10" y="6" width="1" height="2" fill="#1F2937"/>
                <rect x="4" y="7" width="1" height="1" fill="#FCA5A5"/>
                <rect x="11" y="7" width="1" height="1" fill="#FCA5A5"/>
                <rect x="7" y="8" width="2" height="1" fill="#DC2626"/>
                <rect x="4" y="9" width="8" height="4" fill="#F97316"/>
                <rect x="4" y="11" width="8" height="1" fill="#FDE047"/>
                <rect x="6" y="9" width="1" height="4" fill="#FDE047"/>
                <rect x="9" y="9" width="1" height="4" fill="#FDE047"/>
                <rect x="3" y="9" width="1" height="3" fill="#3B82F6"/>
                <rect x="12" y="9" width="1" height="3" fill="#3B82F6"/>
                <rect x="3" y="12" width="1" height="1" fill="#FDE6C4"/>
                <rect x="12" y="12" width="1" height="1" fill="#FDE6C4"/>
                <rect x="5" y="13" width="2" height="2" fill="#1E3A8A"/>
                <rect x="9" y="13" width="2" height="2" fill="#1E3A8A"/>
                <rect x="4" y="15" width="3" height="1" fill="#111827"/>
                <rect x="9" y="15" width="3" height="1" fill="#111827"/>
              </svg>
            """
        })
    if show_foreman:
        pets_config.append({
            "id": "pixel-foreman",
            "quotes": foreman_quotes,
            "startX": 320,
            "dir": -1,
            "speed": 1.0,
            "pauseChance": 0.35,
            "svg": """
              <svg viewBox="0 0 16 16" width="58" height="58" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges">
                <rect x="5" y="1" width="6" height="1" fill="#F8FAFC"/>
                <rect x="4" y="2" width="8" height="2" fill="#F1F5F9"/>
                <rect x="7" y="1" width="2" height="2" fill="#CBD5E1"/>
                <rect x="3" y="4" width="10" height="1" fill="#94A3B8"/>
                <rect x="4" y="5" width="8" height="4" fill="#F5D0A9"/>
                <rect x="5" y="6" width="1" height="1" fill="#1F2937"/>
                <rect x="10" y="6" width="1" height="1" fill="#1F2937"/>
                <rect x="5" y="5" width="2" height="1" fill="#475569"/>
                <rect x="9" y="5" width="2" height="1" fill="#475569"/>
                <rect x="6" y="8" width="4" height="1" fill="#334155"/>
                <rect x="4" y="9" width="8" height="4" fill="#334155"/>
                <rect x="7" y="9" width="2" height="4" fill="#F8FAFC"/>
                <rect x="7" y="9" width="1" height="3" fill="#DC2626"/>
                <rect x="3" y="9" width="1" height="3" fill="#475569"/>
                <rect x="12" y="9" width="1" height="2" fill="#475569"/>
                <rect x="12" y="11" width="1" height="1" fill="#F5D0A9"/>
                <rect x="12" y="8" width="3" height="3" fill="#3B82F6"/>
                <rect x="13" y="9" width="1" height="1" fill="#BFDBFE"/>
                <rect x="3" y="12" width="1" height="1" fill="#F5D0A9"/>
                <rect x="5" y="13" width="2" height="2" fill="#0F172A"/>
                <rect x="9" y="13" width="2" height="2" fill="#0F172A"/>
                <rect x="4" y="15" width="3" height="1" fill="#1E293B"/>
                <rect x="9" y="15" width="3" height="1" fill="#1E293B"/>
              </svg>
            """
        })

    pets_json = json.dumps(pets_config, ensure_ascii=False)

    pets_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
      html, body {{
        margin: 0;
        padding: 0;
        background: transparent;
        overflow: hidden;
      }}
    </style>
    </head>
    <body>
    <script>
      (function() {{
        const parentDoc = window.parent.document;

        if (window.parent._petLoops) {{
          window.parent._petLoops.forEach(id => clearInterval(id));
        }}
        window.parent._petLoops = [];
        parentDoc.querySelectorAll('.pixel-pet-container').forEach(el => el.remove());

        const styleId = 'pixel-pet-style';
        if (!parentDoc.getElementById(styleId)) {{
          const style = parentDoc.createElement('style');
          style.id = styleId;
          style.innerHTML = `
            .pixel-pet-container {{
              position: fixed;
              bottom: 10px;
              left: 20px;
              z-index: 999999;
              display: flex;
              flex-direction: column;
              align-items: center;
              pointer-events: none;
              user-select: none;
            }}
            .pixel-pet-bubble {{
              background: #FFFFFF;
              color: #111827;
              border: 2px solid #111827;
              border-radius: 6px;
              padding: 4px 10px;
              font-size: 12px;
              font-family: "Microsoft JhengHei", sans-serif;
              font-weight: 600;
              white-space: nowrap;
              margin-bottom: 4px;
              box-shadow: 2px 2px 0px #111827;
              opacity: 0;
              transform: translateY(4px);
              transition: opacity 0.2s, transform 0.2s;
            }}
            .pixel-pet-bubble.show {{
              opacity: 1;
              transform: translateY(0);
            }}
            .pixel-pet-sprite {{
              width: 58px;
              height: 58px;
              cursor: pointer;
              pointer-events: auto;
              image-rendering: pixelated;
              transform-origin: center bottom;
              transition: transform 0.1s;
            }}
            @keyframes petWalk {{
              0%, 100% {{ transform: translateY(0px) rotate(0deg); }}
              25% {{ transform: translateY(-4px) rotate(-3deg); }}
              50% {{ transform: translateY(0px) rotate(0deg); }}
              75% {{ transform: translateY(-4px) rotate(3deg); }}
            }}
            @keyframes petJump {{
              0% {{ transform: translateY(0px) scale(1); }}
              40% {{ transform: translateY(-18px) scale(1.08); }}
              70% {{ transform: translateY(-6px) scale(0.98); }}
              100% {{ transform: translateY(0px) scale(1); }}
            }}
            .pet-walking {{
              animation: petWalk 0.55s steps(4, end) infinite;
            }}
            .pet-jumping {{
              animation: petJump 0.45s ease-out;
            }}
          `;
          parentDoc.head.appendChild(style);
        }}

        const pets = {pets_json};
        pets.forEach((cfg) => {{
          const container = parentDoc.createElement('div');
          container.id = cfg.id + '-container';
          container.className = 'pixel-pet-container';

          const bubble = parentDoc.createElement('div');
          bubble.className = 'pixel-pet-bubble';

          const spriteWrap = parentDoc.createElement('div');
          spriteWrap.className = 'pixel-pet-sprite pet-walking';
          spriteWrap.innerHTML = cfg.svg;

          container.appendChild(bubble);
          container.appendChild(spriteWrap);
          parentDoc.body.appendChild(container);

          let posX = Math.min(cfg.startX, Math.max(20, window.parent.innerWidth - 110));
          let dir = cfg.dir;
          let paused = false;
          let bubbleTimer = null;

          function showBubble(text, ms = 3200) {{
            bubble.textContent = text;
            bubble.classList.add('show');
            if (bubbleTimer) clearTimeout(bubbleTimer);
            bubbleTimer = setTimeout(() => {{
              bubble.classList.remove('show');
            }}, ms);
          }}

          spriteWrap.addEventListener('click', () => {{
            const msg = cfg.quotes[Math.floor(Math.random() * cfg.quotes.length)];
            showBubble(msg, 3500);
            spriteWrap.classList.remove('pet-walking');
            spriteWrap.classList.remove('pet-jumping');
            void spriteWrap.offsetWidth;
            spriteWrap.classList.add('pet-jumping');
            paused = true;
            setTimeout(() => {{
              spriteWrap.classList.remove('pet-jumping');
              spriteWrap.classList.add('pet-walking');
              paused = false;
            }}, 600);
          }});

          const pauseLoop = setInterval(() => {{
            if (!paused && Math.random() < cfg.pauseChance) {{
              paused = true;
              spriteWrap.classList.remove('pet-walking');
              setTimeout(() => {{
                paused = false;
                spriteWrap.classList.add('pet-walking');
              }}, 1800);
            }}
          }}, 4200);
          window.parent._petLoops.push(pauseLoop);

          const moveLoop = setInterval(() => {{
            const el = parentDoc.getElementById(cfg.id + '-container');
            if (!el) {{
              clearInterval(moveLoop);
              return;
            }}
            if (paused) return;
            const maxW = window.parent.innerWidth - 90;
            posX += cfg.speed * dir;
            if (posX >= maxW) {{
              posX = maxW;
              dir = -1;
            }} else if (posX <= 16) {{
              posX = 16;
              dir = 1;
            }}
            el.style.left = posX + 'px';
            const svg = spriteWrap.querySelector('svg');
            if (svg) {{
              svg.style.transform = dir === 1 ? 'scaleX(1)' : 'scaleX(-1)';
            }}
          }}, 30);
          window.parent._petLoops.push(moveLoop);
        }});
      }})();
    </script>
    </body>
    </html>
    """
    components.html(pets_html, height=0, width=0)

# --- 讀取資料 ---
@st.cache_data(ttl=3600)
def load_data():
    path = "data/latest_roadwork.csv"
    if not os.path.exists(path):
        return pd.DataFrame()
    df = pd.read_csv(path)
    df["StartDate"] = pd.to_datetime(df["StartDate"], errors="coerce")
    df["EndDate"] = pd.to_datetime(df["EndDate"], errors="coerce")
    return df

df = load_data()

if df.empty:
    st.warning("尚未找到清洗後的資料，請先在終端機執行 `python fetch_data.py`。")
    st.stop()

# --- 側邊欄篩選 ---
st.sidebar.header("篩選條件")

all_dists = sorted(df["行政區"].dropna().unique().tolist())
selected_dists = st.sidebar.multiselect("行政區", options=all_dists, default=all_dists)

all_types = sorted(df["工程種類"].dropna().unique().tolist())
selected_types = st.sidebar.multiselect("工程種類", options=all_types, default=all_types)

min_date = df["StartDate"].dropna().min()
max_date = df["EndDate"].dropna().max()
date_range = None
if pd.notna(min_date) and pd.notna(max_date):
    default_start = datetime.today().date() - timedelta(days=7)
    default_end = datetime.today().date() + timedelta(days=30)
    date_range = st.sidebar.date_input(
        "施工日期範圍",
        value=(max(min_date.date(), default_start), min(max_date.date(), default_end)),
        min_value=min_date.date(),
        max_value=max_date.date()
    )

st.sidebar.divider()
st.sidebar.subheader("桌寵開關")
show_worker = st.sidebar.checkbox("顯示巡邏小工人", value=True)
show_foreman = st.sidebar.checkbox("顯示巡邏包工頭", value=True)

# 套用篩選
filtered_df = df.copy()
if selected_dists:
    filtered_df = filtered_df[filtered_df["行政區"].isin(selected_dists)]
if selected_types:
    filtered_df = filtered_df[filtered_df["工程種類"].isin(selected_types)]
if date_range and len(date_range) == 2:
    start_sel, end_sel = pd.to_datetime(date_range[0]), pd.to_datetime(date_range[1])
    filtered_df = filtered_df[(filtered_df["EndDate"] >= start_sel) & (filtered_df["StartDate"] <= end_sel)]

# --- 路線施工警示查詢區塊 ---
st.subheader("路線施工查詢與多路線比較")
with st.form("route_form"):
    r1, r2, r3, r4 = st.columns([2, 2, 1.2, 0.8])
    with r1:
        start_input = st.text_input("出發點", placeholder="例如：東海大學")
    with r2:
        end_input = st.text_input("目的地", placeholder="例如：台中火車站")
    with r3:
        buffer_m = st.slider("疑似附近範圍（公尺）", min_value=100, max_value=500, value=200, step=50)
    with r4:
        st.write("")
        st.write("")
        search_route = st.form_submit_button("查詢路線", use_container_width=True)

if "route_result" not in st.session_state:
    st.session_state.route_result = None

if search_route:
    if not start_input.strip() or not end_input.strip():
        st.warning("請同時輸入出發點與目的地。")
    else:
        with st.spinner("正在規劃路線並比對沿途施工路段..."):
            s_lat, s_lon, s_name = geocode_address(start_input)
            e_lat, e_lon, e_name = geocode_address(end_input)
            if s_lat is None:
                st.error(f"找不到出發點「{start_input}」，請嘗試輸入更完整的路名或地標。")
                st.session_state.route_result = None
            elif e_lat is None:
                st.error(f"找不到目的地「{end_input}」，請嘗試輸入更完整的路名或地標。")
                st.session_state.route_result = None
            else:
                routes = get_routes(s_lat, s_lon, e_lat, e_lon)
                st.session_state.route_result = {
                    "start_label": start_input.strip(),
                    "end_label": end_input.strip(),
                    "start": (s_lat, s_lon),
                    "end": (e_lat, e_lon),
                    "routes": routes,
                    "buffer_m": buffer_m
                }

# 計算多條路線的施工影響並選出推薦路線
route_info = st.session_state.route_result
selected_route = None
other_routes = []
on_route_df = pd.DataFrame()
nearby_df = pd.DataFrame()

if route_info:
    route_stats = []
    for idx, r in enumerate(route_info["routes"]):
        dists, impacts, on_cnt, near_cnt = evaluate_route_impacts(
            filtered_df, r["coords"], route_info["buffer_m"]
        )
        route_stats.append({
            "orig_idx": idx,
            "name": f"路線 {idx + 1}",
            "coords": r["coords"],
            "distance_km": r["distance_km"],
            "duration_min": r["duration_min"],
            "on_cnt": on_cnt,
            "near_cnt": near_cnt,
            "dists": dists,
            "impacts": impacts
        })

    route_stats_sorted = sorted(
        route_stats,
        key=lambda x: (
            x["on_cnt"],
            x["near_cnt"],
            x["distance_km"] if x["distance_km"] is not None else float("inf")
        )
    )
    best_orig_idx = route_stats_sorted[0]["orig_idx"]

    compare_rows = []
    radio_labels = []
    label_to_stat = {}
    for s in route_stats:
        is_best = (s["orig_idx"] == best_orig_idx) and (len(route_stats) > 1)
        tag = "（推薦：施工最少）" if is_best else ""
        dist_str = f"{s['distance_km']:.1f} 公里" if s["distance_km"] is not None else "未知"
        dur_str = f"{round(s['duration_min'])} 分鐘" if s["duration_min"] is not None else "未知"
        compare_rows.append({
            "路線": f"{s['name']}{tag}",
            "距離": dist_str,
            "預估時間": dur_str,
            "位於路線上": f"{s['on_cnt']} 處",
            "疑似附近": f"{s['near_cnt']} 處"
        })
        label = f"{s['name']}{tag}｜{dist_str}、路線上 {s['on_cnt']} 處 / 附近 {s['near_cnt']} 處"
        radio_labels.append(label)
        label_to_stat[label] = s

    if len(route_stats) > 1:
        st.markdown("**替代路線施工比較**")
        st.dataframe(pd.DataFrame(compare_rows), use_container_width=True, hide_index=True)
        default_radio_idx = next(
            (i for i, s in enumerate(route_stats) if s["orig_idx"] == best_orig_idx), 0
        )
        chosen_label = st.radio(
            "選擇要在地圖與清單中檢視的路線：",
            options=radio_labels,
            index=default_radio_idx,
            horizontal=False
        )
        selected_route = label_to_stat[chosen_label]
    else:
        selected_route = route_stats[0]

    other_routes = [s for s in route_stats if s["orig_idx"] != selected_route["orig_idx"]]

    filtered_df = filtered_df.copy()
    filtered_df["距路線公尺"] = selected_route["dists"]
    filtered_df["路線影響"] = selected_route["impacts"]

    on_route_df = filtered_df[filtered_df["路線影響"] == "位於路線上"].sort_values("距路線公尺")
    nearby_df = filtered_df[filtered_df["路線影響"] == "疑似附近"].sort_values("距路線公尺")

    dist_text = f"（約 {selected_route['distance_km']:.1f} 公里）" if selected_route["distance_km"] is not None else ""
    if not on_route_df.empty:
        st.error(
            f"目前檢視【{selected_route['name']}】從「{route_info['start_label']}」前往「{route_info['end_label']}」{dist_text}："
            f"有 {len(on_route_df)} 處施工「位於路線上」（{ON_ROUTE_THRESHOLD_M} 公尺內），"
            f"另有 {len(nearby_df)} 處施工「疑似附近」（{ON_ROUTE_THRESHOLD_M + 1}～{route_info['buffer_m']} 公尺），建議留意改道。"
        )
    elif not nearby_df.empty:
        st.warning(
            f"目前檢視【{selected_route['name']}】從「{route_info['start_label']}」前往「{route_info['end_label']}」{dist_text}："
            f"目前沒有施工直接位於路線上，但有 {len(nearby_df)} 處施工「疑似附近」（{route_info['buffer_m']} 公尺內），行經時請留意周邊車流。"
        )
    else:
        st.success(
            f"目前檢視【{selected_route['name']}】從「{route_info['start_label']}」前往「{route_info['end_label']}」{dist_text}："
            f"目前篩選條件下，沒有影響到行進路線的施工路段。"
        )

    if not on_route_df.empty or not nearby_df.empty:
        with st.expander("查看「位於路線上」與「疑似附近」施工清單", expanded=True):
            impact_df = pd.concat([on_route_df, nearby_df], ignore_index=True)
            hit_cols = ["路線影響", "距路線公尺", "行政區", "工程種類", "工程名稱", "Address", "StartDate", "EndDate"]
            show_hits = impact_df[hit_cols].copy()
            show_hits.columns = ["路線影響", "距路線(公尺)", "行政區", "工程種類", "工程名稱", "地點", "開始日期", "結束日期"]
            st.dataframe(show_hits, use_container_width=True, height=220)

    if st.button("清除路線查詢"):
        st.session_state.route_result = None
        st.rerun()

st.divider()

# --- 統計卡片 (KPI) ---
today = pd.to_datetime(datetime.today().date())
next_week = today + timedelta(days=7)

total_active = len(filtered_df)
new_today = len(filtered_df[filtered_df["StartDate"] == today])
ending_soon = len(filtered_df[(filtered_df["EndDate"] >= today) & (filtered_df["EndDate"] <= next_week)])
top_dist = filtered_df["行政區"].value_counts().idxmax() if not filtered_df.empty else "無"

k1, k2, k3, k4 = st.columns(4)
k1.metric("篩選後施工案件數", f"{total_active} 筆")
k2.metric("今日新開工", f"{new_today} 筆")
k3.metric("本週將結束", f"{ending_soon} 筆")
k4.metric("施工最集中行政區", top_dist)

st.divider()

# --- 地圖 & 圖表 ---
col_map, col_chart = st.columns([3, 2])

with col_map:
    map_df = filtered_df.dropna(subset=["lat", "lon"])
    st.subheader(f"施工位置地圖（含座標 {len(map_df)} 筆）")
    st.caption("圖例：藍實線＝選定路線｜灰虛線＝替代路線｜綠起點／紅終點｜紅驚嘆號＝位於路線上｜淺紅警示＝疑似附近｜橘色群聚＝其餘施工")

    if route_info:
        center_lat = (route_info["start"][0] + route_info["end"][0]) / 2
        center_lon = (route_info["start"][1] + route_info["end"][1]) / 2
        zoom = 12
    else:
        center_lat, center_lon, zoom = 24.1618, 120.6469, 12

    m = folium.Map(
        location=[center_lat, center_lon],
        zoom_start=zoom,
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        attr="Esri"
    )

    if route_info and selected_route:
        for alt in other_routes:
            folium.PolyLine(
                locations=alt["coords"],
                color="#64748B",
                weight=4,
                opacity=0.6,
                dash_array="8, 8",
                tooltip=f"替代{alt['name']}（路線上 {alt['on_cnt']} 處）"
            ).add_to(m)

        folium.PolyLine(
            locations=selected_route["coords"],
            color="#2563EB",
            weight=5,
            opacity=0.9,
            tooltip=f"{selected_route['name']}：{route_info['start_label']} → {route_info['end_label']}"
        ).add_to(m)

        folium.Marker(
            location=route_info["start"],
            popup=f"出發點：{route_info['start_label']}",
            icon=folium.Icon(color="green", icon="play", prefix="fa")
        ).add_to(m)

        folium.Marker(
            location=route_info["end"],
            popup=f"目的地：{route_info['end_label']}",
            icon=folium.Icon(color="red", icon="flag", prefix="fa")
        ).add_to(m)

        m.fit_bounds([route_info["start"], route_info["end"]])

    on_route_ids = set(on_route_df.index.tolist()) if not on_route_df.empty else set()
    nearby_ids = set(nearby_df.index.tolist()) if not nearby_df.empty else set()
    marker_cluster = MarkerCluster().add_to(m)

    for idx, row in map_df.iterrows():
        status_line = ""
        if route_info and "路線影響" in row:
            dist_val = f"（距路線 {row['距路線公尺']} 公尺）" if pd.notna(row["距路線公尺"]) else ""
            status_line = f"<b>狀態：</b>{row['路線影響']}{dist_val}<br>"

        popup_html = f"""
        <div style="width:240px; color:#111827;">
            <b>{row['工程名稱']}</b><br>
            {status_line}
            <b>地址：</b>{row['Address']}<br>
            <b>行政區：</b>{row['行政區']}<br>
            <b>種類：</b>{row['工程種類']}<br>
            <b>單位：</b>{row['Company']}<br>
            <b>日期：</b>{str(row['StartDate'])[:10]} ～ {str(row['EndDate'])[:10]}<br>
            <b>時段：</b>{row['StartTime']}:00 ～ {row['EndTime']}:00
        </div>
        """
        if idx in on_route_ids:
            folium.Marker(
                location=[row["lat"], row["lon"]],
                popup=folium.Popup(popup_html, max_width=260),
                tooltip="位於路線上",
                icon=folium.Icon(color="red", icon="exclamation", prefix="fa")
            ).add_to(m)
        elif idx in nearby_ids:
            folium.Marker(
                location=[row["lat"], row["lon"]],
                popup=folium.Popup(popup_html, max_width=260),
                tooltip="疑似附近",
                icon=folium.Icon(color="lightred", icon="warning", prefix="fa")
            ).add_to(m)
        else:
            folium.Marker(
                location=[row["lat"], row["lon"]],
                popup=folium.Popup(popup_html, max_width=260),
                icon=folium.Icon(color="orange", icon="wrench", prefix="fa")
            ).add_to(marker_cluster)

    st_folium(m, width=None, height=500, returned_objects=[])

with col_chart:
    st.subheader("各行政區施工數量")
    if not filtered_df.empty:
        dist_counts = filtered_df["行政區"].value_counts().reset_index()
        dist_counts.columns = ["行政區", "案件數"]
        fig = px.bar(
            dist_counts.head(15),
            x="案件數",
            y="行政區",
            orientation="h",
            text="案件數",
            color="案件數",
            color_continuous_scale=["#FDBA74", "#EA580C", "#7C2D12"]
        )
        fig.update_layout(
            plot_bgcolor="#FFFFFF",
            paper_bgcolor="#FFFFFF",
            font=dict(color="#111827", size=12),
            yaxis=dict(autorange="reversed"),
            height=500,
            margin=dict(l=0, r=0, t=20, b=0)
        )
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("無足夠資料繪製統計圖表。")

# --- 施工清單明細 ---
hdr_col, dl_col = st.columns([4, 1])
with hdr_col:
    st.subheader("施工清單明細")

search_kw = st.text_input("關鍵字搜尋（輸入路名、行政區或執行單位）", "")

if route_info and "路線影響" in filtered_df.columns:
    display_cols = ["路線影響", "距路線公尺", "行政區", "工程種類", "工程名稱", "Address", "Company", "StartDate", "EndDate", "StartTime", "EndTime", "Telephone"]
    display_df = filtered_df[display_cols].copy()
    display_df.columns = ["路線影響", "距路線(公尺)", "行政區", "工程種類", "工程名稱", "地點", "執行單位", "開始日期", "結束日期", "開始時段", "結束時段", "聯絡電話"]
else:
    display_cols = ["行政區", "工程種類", "工程名稱", "Address", "Company", "StartDate", "EndDate", "StartTime", "EndTime", "Telephone"]
    display_df = filtered_df[display_cols].copy()
    display_df.columns = ["行政區", "工程種類", "工程名稱", "地點", "執行單位", "開始日期", "結束日期", "開始時段", "結束時段", "聯絡電話"]

if search_kw:
    mask = display_df.astype(str).apply(lambda x: x.str.contains(search_kw, case=False, na=False)).any(axis=1)
    display_df = display_df[mask]

with dl_col:
    st.write("")
    csv_bytes = display_df.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label="下載 CSV",
        data=csv_bytes,
        file_name=f"taichung_roadwork_{datetime.now().strftime('%Y%m%d')}.csv",
        mime="text/csv",
        use_container_width=True
    )

st.dataframe(display_df, use_container_width=True, height=350)

# --- 渲染底部巡邏桌寵 ---
on_route_cnt = len(on_route_df) if route_info else None
render_pixel_pets(show_worker, show_foreman, total_active, top_dist, ending_soon, on_route_cnt)