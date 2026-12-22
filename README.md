# 台中市道路施工互動式儀表板

以臺中市政府資料開放平臺的「臺中市交通維持計畫資料集」為基礎建立的互動式儀表板，支援多維度篩選、地圖叢集檢視、路線施工影響評估與多路線比較[cite: 3]。

- **線上展示**：https://taichung-roadwork-dashboard-gflmwewurniiisyguwa2fktj.streamlit.app[cite: 3]
- **儲存庫**：https://github.com/leo7696/taichung-roadwork-dashboard.git[cite: 3]

## 主要功能

- **資料擷取與座標補全（`fetch_data.py`）**：串接 API（含本地備援），解析經緯度並透過 Nominatim 與本地快取補全缺漏座標，輸出清洗後的 CSV[cite: 3]。
- **互動式儀表板（`app.py`）**：提供行政區、工程種類與日期範圍篩選、KPI 卡片、Esri 圖磚與標記叢集、各行政區長條圖、關鍵字搜尋與 CSV 匯出[cite: 3]。
- **路線施工查詢與多路線比較**：整合 Nominatim 與 OSRM（含快取與替代路線），依距離分為「位於路線上（≤ 50m）」、「疑似附近」與「未影響路線」，並標示施工較少的推薦路線[cite: 3]。
- **底部互動桌寵**：內建像素風小工人與包工頭，支援點擊對話與側邊欄獨立開關[cite: 3]。

## 本機執行

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
python fetch_data.py
streamlit run app.py
