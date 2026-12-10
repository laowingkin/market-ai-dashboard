# 個人 ETF 持倉、AI 算力與市場趨勢儀表板（每日自動更新）

**線上連結（GitHub Pages）：** https://laowingkin.github.io/market-ai-dashboard/

## 核心架構（v2）
- **⚡ 頂部 30 秒大總結**：沒時間細讀全頁時，一眼掌握市場格局、持倉估值定位、AI 算力供需、重大催化與情緒／VIX 風險警示。
- **1. 持倉 ETF 估值與深度板塊研究**：
  - 預設追蹤 **`QQQ`**、**`SPMO`**、**`USD`** 與市場基準 **`VOO`**。
  - 支援前端即時 **新增／移除 ETF**（內建 `SMH`、`SOXX`、`XLK`、`SPY`、`MAGS` 十年歷史 NTM P/E 資料庫＋自訂代號，設定儲存在 `localStorage`）與 **🔄 立即刷新按鈕**。
  - **逾 60 個細部時序點（2015 – 最新）NTM P/E 走勢圖**，支援 **`10Y+` / `5Y` / `3Y` / `1Y` / `YTD` / `6M`** 時間切換、10 年均值參考線及 `QQQ/VOO` 相對溢價追蹤。
  - 針對 `QQQ / SPMO / USD / VOO` 的 **持倉重疊診斷**、半導體成分股 P/E 分化及 **FactSet《Earnings Insight》** 盈利／營收／IT 子板塊深度整合。
- **2. AI 算力需求最新變化**：Tokens Per Day 兩年曲線、OpenRouter Rankings、Epoch AI、Silicon Data / Vast.ai / RunPod 每日與兩年 GPU 租金走勢及開源／閉源結構分化。
- **3. 市場重點新聞與催化劑**：過去一週落地事件與未來一週宏觀／科技財報日程，標註對持倉 ETF 的直接影響。
- **4. 市場情緒追蹤（含 VIX）**：**Cboe VIX 波動率指數（2026 歷史走勢＋每日自動追加）**、**AAII 散戶調查（22 週連續趨勢）** 與 **CNN 恐懼與貪婪指數**。

## 自動更新機制
- 透過 [`.github/workflows/daily-update.yml`](.github/workflows/daily-update.yml) 於每日 **22:30 UTC（香港時間翌晨 06:30）** 自動執行 [`scripts/update_data.py`](scripts/update_data.py)，抓取最新報價（含 `^VIX`、`VOO`、`QQQ`、`SPMO`、`USD`、`SMH`、`SOXX`、`XLK`、`SPY`、`MAGS`）、共識 NTM P/E、CNN Fear & Greed、AAII、Silicon Data 與 Tokens Per Day 並追加寫入 [`data/dashboard_data.json`](data/dashboard_data.json)。
- 也可隨時在 GitHub Actions 頁面點擊 **Run workflow** 手動觸發更新。
