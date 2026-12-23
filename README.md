# 每日更新仪表盘

首页使用原版五组指标、三张图表、阶段判定和八项清单，默认读取已发布的共同交易日。切换到历史预设时使用原版固定门槛。编辑每日行情时使用快照校准值，恢复按钮重新读取服务器。原始历史页面单独保留在 legacy.html。

每日模式沿用阶段优先级 3 → 1 → 4 → 2。GEX 用 P10/P20/P60，Dealer Gamma 用 P10/P1/P60，净 Delta 用 P40。若缺失的分位会改变判定，则显示待验证，不默认归入阶段二。日终摘要保留各来源实际日期。模型只按核心指标的最近共同交易日截取，NVDA、DSPX、DIX 各自用最新有效观测，缺失不阻塞模型，禁止不同日期混算，原始历史不截短。最新日未配对时不标记 Yahoo 最新日核验通过。

每次发布前 node verify.cjs 检查行情配对、分数和阶段边界，之后独立上传 market-history 快照（保留 90 天，每份包含滚动历史）。如果 Pages 数据丢失，在成功运行的 Artifacts 下载并解压 data.json 至工作目录，运行更新和验证后再恢复部署。不要用空占位覆盖存档。

前端本地依赖 Chart.js 4.4.3 和 Tailwind CSS 3.4.17（许可见同目录）。新增样式类后运行 npx tailwindcss@3.4.17 --content './index.html,./daily.js' -o dashboard.css --minify。

## 部署
1. Settings > Pages > Source 选择 GitHub Actions。
2. legacy.html 为原版 Google Sites 页面源码（历史情景模拟），已包含在仓库中。
3. Actions > Daily market dashboard > Run workflow。
4. 定时：周二至周六 UTC 01:30、07:30（香港 09:30、15:30）。GitHub 定时任务可能延迟；公开仓库 60 天无活动可能被停用。

## 本地运行
    pip install -r requirements.txt
    python update_data.py
    python -m http.server 8000

## 每日摘要
页面顶部的“每日摘要”由 update_data.py 按规则生成并写入 data.json 的 summary 字段：Put/Call 给出日变动、相对 20 日均值、近一年分位（≤25 偏低、≥75 偏高）与近 5 日均值变化；Dealer Gamma 给出日变动、5 个存档日走势（存档不足 5 天时不判断）、相对 Gamma Flip 的位置，并附 Squeezemetrics GEX 的 5 日走势、近一年分位及两者符号是否分歧。

## 压力分数门槛
原版 GEX 分项为 clamp((20 − GEX)/140 × 12, 0, 12)，阶段规则另用 −50B、−30B、+25B。Squeezemetrics 口径的 GEX 数值规模不同（近一年约 −7B 至 +21B），因此改为按近一年 252 个交易日滚动分位每日重算：P50 为 0 分点，P1 为满分点，−50B/−30B/+25B 分别对应 P10/P20/P60。其余已接入分项（VIX、VVIX、期限结构、Put/Call）沿用原版公式；Dealer Agg Gamma（10 分）用同样分位方法基于自算 Dealer Gamma 逐日存档计分（P50 为 0 分点、P1 为满分点，原 −4.5B/−8.6B/+1.5B 对应 P10/P1/P60），存档满 60 个交易日后自动计入，窗口最长 252 日滚动；读取线上上一份快照失败（非 404）时任务直接失败，防止空存档覆盖历史。净 Delta：两个口径逐日存档——Obelion 公开页面（读取网页描述文字，范围为 ≤180 天到期、行权价在现价 ±20% 内，不翻转符号）与 Cboe 期权链自算（全链，同样公式 Delta×OI×100×SPX）；自算时另按 Obelion 范围复现一次，每日与 Obelion 对比校验（2026-12-18 复现值与 Obelion 一致：看涨 1172.41B、看跌 −1280.63B）。Net Delta Flow（8 分）计分规则已写入：以 Obelion 净 DEX 每日水平值为主，Obelion 缺失日用自算复现值补齐；存档 P50 为 0 分点、P1 为满分点，原修复条件 netDelta ≥ 0 对应 P40；存档满 60 个交易日后自动启用，最长 252 日滚动。VIXEQ/VIX 离散度（15 分）沿用原版公式 clamp((2.5 − VIXEQ/VIX)/1.15 × 15, 0, 15)。Dealer Gamma 与 Net Delta 存档未满前，只显示“已接入分项得分 / 可得满分”，不折算百分制、不判定阶段。

## 数据边界
Cboe：VIX、VVIX、SKEW、VIX9D、VIX3M 日终 CSV。NVDA：Yahoo Finance 未复权日终收盘。Squeezemetrics：DIX 与 GEX 日终 CSV（其自有口径）。Dealer Gamma：由 Cboe SPX 延迟期权链自算——Cboe 返回的 gamma 只有 4 位小数，远月误差大，因此用各合约 IV 以 Black-Scholes（r=q=0）重算；假设做市商持有看涨多头、看跌空头，单位为每 1% 变动的美元敞口，并在 ±15% 区间扫描求 Gamma Flip。期权链无历史，每次运行先读取线上上一份 data.json 再追加当日记录，形成逐日存档。Put/Call：Cboe 每日期权统计 JSON（股票、总体、指数三种，成交量口径官方公布值）；首次运行回补约一年，之后从最近已存日期前 5 天起重抓，非交易日返回 403 并跳过。VIXEQ、DSPX：Cboe 官方历史 CSV 为主源（cdn.cboe.com 会 307 跳转到 cdn-api.cboe.com），Yahoo（yfinance ^VIXEQ / ^DSPX）对最近 5 个共同交易日逐日核验，偏差 > 0.5% 记为错误；Cboe 失败时不用 Yahoo 顶替，只保留旧值。DSPX 只展示、不计分。单个来源失败会保留旧值并显示其原日期，全部失败则任务失败。
