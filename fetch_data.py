import os
import re
import json
import time
import requests
import pandas as pd
from datetime import datetime

os.makedirs("data", exist_ok=True)

API_URL = "https://datacenter.taichung.gov.tw/swagger/OpenData/862594a7-2e4d-4361-a6e1-7c2f3430e481"
LOCAL_RAW_PATH = "data/raw_roadwork.json"
GEOCODE_CACHE_PATH = "data/geocode_cache.json"

# 是否啟用地址自動補全座標 (Nominatim)
ENABLE_GEOCODING = True
# 單次執行最多查詢幾筆新地址（設 None 表示全部查完）
MAX_NEW_GEOCODE = None

# 臺中市行政區代碼對照表 (AreaCode)
DIST_MAP = {
    "66000010": "中區", "66000020": "東區", "66000030": "南區", "66000040": "西區",
    "66000050": "北區", "66000060": "西屯區", "66000070": "南屯區", "66000080": "北屯區",
    "66000090": "豐原區", "66000100": "東勢區", "66000110": "大甲區", "66000120": "清水區",
    "66000130": "沙鹿區", "66000140": "梧棲區", "66000150": "后里區", "66000160": "神岡區",
    "66000170": "潭子區", "66000180": "大雅區", "66000190": "新社區", "66000200": "石岡區",
    "66000210": "外埔區", "66000220": "大安區", "66000230": "烏日區", "66000240": "大肚區",
    "66000250": "龍井區", "66000260": "霧峰區", "66000270": "太平區", "66000280": "大里區",
    "66000290": "和平區"
}

# 常見工程種類代碼對照
TYPE_MAP = {
    "1": "道路工程 (1)",
    "2": "管線挖掘 (2)",
    "3": "建築施工 (3)",
    "4": "臨時占路/其他 (4)",
}

def load_raw_data():
    try:
        print("正在嘗試呼叫台中市開放資料 API...")
        res = requests.get(API_URL, timeout=10)
        res.raise_for_status()
        print("API 呼叫成功！")
        return res.json()
    except Exception as e:
        print(f"API 無法連線 ({e.__class__.__name__})，改讀取本地檔案 {LOCAL_RAW_PATH}...")
        if not os.path.exists(LOCAL_RAW_PATH):
            raise FileNotFoundError(f"找不到本地檔案：{LOCAL_RAW_PATH}")
        with open(LOCAL_RAW_PATH, "r", encoding="utf-8-sig") as f:
            return json.load(f)

def parse_lat_lng(val):
    if pd.isna(val):
        return pd.Series([pd.NA, pd.NA])
    s = str(val)
    lat_match = re.search(r"lat\s*:\s*([0-9.\-]+)", s)
    lng_match = re.search(r"lng\s*:\s*([0-9.\-]+)", s)
    if lat_match and lng_match:
        return pd.Series([float(lat_match.group(1)), float(lng_match.group(1))])
    return pd.Series([pd.NA, pd.NA])

def load_geocode_cache():
    if os.path.exists(GEOCODE_CACHE_PATH):
        try:
            with open(GEOCODE_CACHE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_geocode_cache(cache):
    with open(GEOCODE_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)

def clean_address_for_geocode(address, district=""):
    """整理地址字串，提高 OpenStreetMap 地理編碼命中率"""
    if not isinstance(address, str) or not address.strip():
        return ""
    addr = address.strip()
    # 移除括號內的備註（例如：（近OO路口）、（單側施工））
    addr = re.sub(r"[（(].*?[）)]", "", addr).strip()
    # 補上臺中市與行政區
    if "台中" not in addr and "臺中" not in addr:
        if district and district not in addr:
            addr = f"臺中市{district}{addr}"
        else:
            addr = f"臺中市{addr}"
    return addr

def geocode_single(query):
    """呼叫 OpenStreetMap Nominatim 查詢單筆地址座標"""
    url = "https://nominatim.openstreetmap.org/search"
    params = {"q": query, "format": "json", "limit": 1}
    headers = {"User-Agent": "TaichungRoadworkDashboard/1.0"}
    try:
        res = requests.get(url, params=params, headers=headers, timeout=10)
        if res.status_code == 200:
            data = res.json()
            if data:
                lat = float(data[0]["lat"])
                lon = float(data[0]["lon"])
                # 確認結果落在台中市範圍內
                if 23.8 <= lat <= 24.5 and 120.4 <= lon <= 121.5:
                    return [lat, lon]
    except Exception:
        pass
    return None

def geocode_with_fallback(address, district=""):
    """先查完整地址，查不到則退回『去掉門牌號只留路段』再查一次"""
    full_query = clean_address_for_geocode(address, district)
    if not full_query:
        return None

    result = geocode_single(full_query)
    if result:
        return result

    # 退回機制：去掉「72-1號」或「之1」等細部門牌，保留路/街/段
    road_only = re.sub(r"\d+(?:[-之]\d+)?號.*$", "", full_query).strip()
    if road_only and road_only != full_query:
        time.sleep(1.05)
        result = geocode_single(road_only)
        if result:
            return result

    return None

def fetch_and_clean():
    raw_data = load_raw_data()
    df = pd.DataFrame(raw_data)
    print(f"原始資料筆數：{len(df)} 筆")

    # 1. 解析原始經緯度 (實際格式為 '{lat:24.1899653,lng:120.6859509}')
    if "LatLng" in df.columns:
        df[["lat", "lon"]] = df["LatLng"].apply(parse_lat_lng)
    else:
        df["lat"] = pd.NA
        df["lon"] = pd.NA

    lat_num = pd.to_numeric(df["lat"], errors="coerce")
    lon_num = pd.to_numeric(df["lon"], errors="coerce")
    invalid_coord = ~(lat_num.between(23.8, 24.5) & lon_num.between(120.4, 121.5))
    df["lat"] = lat_num.where(~invalid_coord, pd.NA)
    df["lon"] = lon_num.where(~invalid_coord, pd.NA)
    df["座標來源"] = df["lat"].notna().map({True: "原始資料", False: "待補全"})

    # 2. 行政區代碼轉中文
    df["AreaCode"] = df["AreaCode"].astype(str).str.strip()
    df["行政區"] = df["AreaCode"].map(DIST_MAP).fillna(df["AreaCode"])

    # 3. 工程種類轉換
    df["Type"] = df["Type"].astype(str).str.strip()
    df["工程種類"] = df["Type"].map(TYPE_MAP).fillna("類型 " + df["Type"])

    # 4. 處理空名稱（Name 若為空就用 Address 代替）
    df["工程名稱"] = df["Name"].fillna("").astype(str).str.strip()
    df.loc[df["工程名稱"] == "", "工程名稱"] = df["Address"].fillna("未提供名稱")

    # 5. 自動補全缺少座標的案件 (使用本地快取加速)
    if ENABLE_GEOCODING:
        cache = load_geocode_cache()
        missing_mask = df["lat"].isna() & df["Address"].notna()
        unique_missing = (
            df.loc[missing_mask, ["Address", "行政區"]]
            .drop_duplicates()
            .to_dict("records")
        )
        print(f"原本有效座標：{df['lat'].notna().sum()} 筆，缺少座標：{missing_mask.sum()} 筆（不重複地址 {len(unique_missing)} 筆）")

        new_queried = 0
        rescued_from_cache = 0
        rescued_from_api = 0

        for idx, item in enumerate(unique_missing, start=1):
            raw_addr = str(item["Address"]).strip()
            dist = str(item["行政區"]).strip()
            cache_key = clean_address_for_geocode(raw_addr, dist)
            if not cache_key:
                continue

            if cache_key in cache:
                if cache[cache_key] is not None:
                    rescued_from_cache += 1
                continue

            if MAX_NEW_GEOCODE is not None and new_queried >= MAX_NEW_GEOCODE:
                break

            print(f"[{idx}/{len(unique_missing)}] 補全座標中：{cache_key}")
            coords = geocode_with_fallback(raw_addr, dist)
            cache[cache_key] = coords
            new_queried += 1
            if coords:
                rescued_from_api += 1

            # 每 20 筆自動存檔快取，避免中斷白跑
            if new_queried % 20 == 0:
                save_geocode_cache(cache)

            # 遵守 Nominatim 免費 API 禮貌限制
            time.sleep(1.05)

        if new_queried > 0:
            save_geocode_cache(cache)

        # 將快取座標填回 DataFrame
        def apply_cache_row(row):
            if pd.notna(row["lat"]) and pd.notna(row["lon"]):
                return pd.Series([row["lat"], row["lon"], "原始資料"])
            key = clean_address_for_geocode(str(row["Address"]), str(row["行政區"]))
            coords = cache.get(key)
            if coords:
                return pd.Series([coords[0], coords[1], "地址補全"])
            return pd.Series([pd.NA, pd.NA, "無座標"])

        df[["lat", "lon", "座標來源"]] = df.apply(apply_cache_row, axis=1)
        print(f"補全統計：快取命中 {rescued_from_cache} 處、新查詢成功 {rescued_from_api}/{new_queried} 處。")

    # 6. 統一日期格式
    df["StartDate"] = pd.to_datetime(df["StartDate"], errors="coerce")
    df["EndDate"] = pd.to_datetime(df["EndDate"], errors="coerce")

    # 7. 加入擷取日期
    today_str = datetime.now().strftime("%Y-%m-%d")
    df["資料擷取日期"] = today_str

    # 儲存最新資料與當日備份
    latest_path = "data/latest_roadwork.csv"
    history_path = f"data/roadwork_{today_str}.csv"
    df.to_csv(latest_path, index=False, encoding="utf-8-sig")
    df.to_csv(history_path, index=False, encoding="utf-8-sig")

    valid_coords = df["lat"].notna().sum()
    geocoded_cnt = (df["座標來源"] == "地址補全").sum()
    print(f"清洗完成！共 {len(df)} 筆案件（總有效座標 {valid_coords} 筆，其中 {geocoded_cnt} 筆為地址自動補全）。")
    print(f"已儲存至：{latest_path}")

if __name__ == "__main__":
    fetch_and_clean()