# 每日更新仪表盘

每日行情层 + 原版历史情景模拟。

## 部署
1. Settings > Pages > Source 选择 GitHub Actions。
2. legacy.html 为原版 Google Sites 页面源码（历史情景模拟），已包含在仓库中。
3. Actions > Daily market dashboard > Run workflow。
4. 定时：周二至周六 UTC 01:30、07:30（香港 09:30、15:30）。GitHub 定时任务可能延迟；公开仓库 60 天无活动可能被停用。

## 本地运行
    pip install -r requirements.txt
    python update_data.py
    python -m http.server 8000

## 数据边界
Cboe：VIX、VVIX、SKEW、VIX9D、VIX3M 日终 CSV。NVDA：Yahoo Finance 未复权日终收盘。GEX、Dealer Gamma、Net Delta、VIXEQ、DSPX、Put/Call 未接入。单个来源失败会保留旧值并显示其原日期，全部失败则任务失败。尚未端到端验证数据源与部署。
