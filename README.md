# 美股科技、AI 算力與十年估值趨勢儀表板（每日自動更新）

🔗 **線上儀表板連結**：https://laowingkin.github.io/market-ai-dashboard/

## 自動每日更新機制
- 透過 [`.github/workflows/daily-update.yml`](.github/workflows/daily-update.yml) 於每日 **22:30 UTC（美股收盤後／香港時間翌晨 06:30）** 自動執行 `scripts/update_data.py`。
- 每次執行會自動抓取並將最新數值**追加進歷史序列**（[`data/dashboard_data.json`](data/dashboard_data.json)），保留 2015 年至今超過 10 年的歷史趨勢，並重新發布至 GitHub Pages。
- 您亦可隨時至 GitHub **Actions → Daily Market Dashboard Update & Deploy → Run workflow** 手動立即更新。

## 追蹤內容
1. **ETF 逾十年 NTM P/E 歷史趨勢（2015–最新）**：QQQ（納指 100）、SPMO（標普 500 動能）、USD 標的半導體指數（SOX）及 S&P 500 基準對比與百字極簡短評。
2. **FactSet《Earnings Insight》**：S&P 500 與資訊科技／半導體盈利及營收預估、企業指引、Forward P/E 十年軌跡與華爾街目標價。
3. **AI 行業與算力供需**：Tokens Per Day 兩年爆發曲線、OpenRouter 開源 vs 閉源量價結構、Epoch AI 算力縮放、Silicon Data／Vast.ai／RunPod GPU 租金走勢。
4. **過往與未來一週影響科技股大事**：宏觀經濟數據、FOMC 利率動向與重點晶片／科技財報。
5. **市場情緒追蹤**：AAII 連續週度散戶情緒趨勢與 CNN 恐懼與貪婪指數。

> 免責聲明：本專案僅供公開市場數據視覺化與研究參考，不構成任何投資建議。
