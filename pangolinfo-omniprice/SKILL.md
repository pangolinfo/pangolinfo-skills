---
name: pangolinfo-omniprice
description: |
  跨平台电商搜索、全网同款比价、异品价格带分析与真实买家评论（VOC）推荐技能（Pangolinfo OmniPrice Radar）。
  Use when: 用户需要跨 Amazon、Walmart、Best Buy、Shopify 品牌独立站、Target、Costco、Sam's Club、TikTok Shop、Naver、Home Depot、Loewe 官网等平台搜索商品、对比全网同款全新底价、分析品类价格带（P25/P50/P75）、查看买家真实优缺点评价避坑、做跨境多渠道选品调研、渠道破价（MAP）监控或导购下单推荐 / compare prices across Amazon, Walmart, Best Buy, Target, Costco, Home Depot, Loewe, Shopify, find cheapest brand-new price, cross-channel price band analysis, or multi-platform review VOC.
  NOT for: 纯 Amazon 底层类目树/利基筛选（用 pangolinfo-amazon-niche）/ 纯 Amazon Listing 文案改写（用 amazon-listing-optimization）/ 纯 Google AI Overview 与站外趋势检索（用 pangolinfo-ai-serp）。
version: 1.1.0
mcp_tools_used:
  - pangolinfo_scrape
  - collect_ecommerce_data
  - keyword_trends
  - calculate_amazon_profit
  - get_amazon_alexa_questions
applies_to: [claude-code, workbuddy, cursor, cline, windsurf, codex, openclaw]
---

# Pangolinfo OmniPrice Radar（穿山甲全网比价雷达）

基于 [Pangolinfo 实时数据采集底座](https://docs.pangolinfo.com/) 的跨 11 大电商平台（Amazon / Walmart / Best Buy / Shopify 独立站 / Target / Costco / Sam's Club / TikTok Shop / Naver Shopping / Home Depot / Loewe 官网）智能检索、同品比价、异品比类与评论 VOC 决策技能。

> **安全与零依赖声明**：`scripts/omni_search.py`、`scripts/omni_voc.py` 与 `scripts/omni_b2b.py` 仅使用 Python 3.9+ 标准库（零第三方包），仅向 `https://scrapeapi.pangolinfo.com` 发起 HTTPS 请求，所有请求自动携带 `X-Pangolinfo-Client-Source: skill`。

---

## 1. 前置鉴权检查（Auth Check）

运行脚本前确认已配置 `PANGOLINFO_API_KEY`（环境变量，或在技能目录 `pangolinfo-omniprice/.env` 中写入 `PANGOLINFO_API_KEY=<your_token>`）。
- 若脚本返回 `MISSING_API_KEY`，停止调用并直接引导用户前往 <https://www.pangolinfo.com> 控制台获取 API Key（新用户赠送免费体验积点），不要编造任何商品数据。
- 若当前运行环境为无本地 Python 沙箱的纯聊天端（如 Claude Web / Desktop），且已挂载 Pangolinfo 远程 MCP，可按下方相同的五步漏斗 SOP 调用远程 MCP 工具（`pangolinfo_scrape`、`collect_ecommerce_data` 等，每次调用在顶层参数中传 `"clientSource": "skill"`）。

---

## 2. 积点预算护栏（Credit Circuit-Breaker）

严格按渐进式漏斗控制单次任务耗时与积点，硬熔断上限 **`MAX_POINT_BUDGET = 35` 积点**（超限前必须先征得用户确认）：

| 档位 | 适用场景 | 触发方式与超时档位 | 目标积点 |
| --- | --- | --- | --- |
| **极速比价档（默认）** | 用户快速比底价 / 快速扫价格带 | `omni_search.py --mode quick`（默认单平台 `15s` 超时，不调详情与评论） | **4–6 积点** |
| **标准推荐档（C 端深评）** | 用户问“买哪款最稳 / 看看评论避坑” | `omni_search.py --mode quick`（`15s`）+ `omni_voc.py --mode standard`（`25s`，Top 2–3 候选） | **10–16 积点** |
| **B 端深度选品档** | 跨渠道选品、破价监控、VOC 痛点改良、趋势/利润/Q&A 测算 | `omni_search.py --mode full`（`45s`）+ `omni_voc.py --mode full --include-detail`（`60s`）+ 按需 `omni_b2b.py` | **18–30 积点** |

---

## 3. 五步执行工作流（Execution Workflow）

### Step 1 — 意图识别与参数归一化（Intent & Scope Router）

先从用户提问中确定 3 个维度（不要反复追问，有默认值直接跑）：
1. **角色模式**：
   - **C 端买手比价模式**：含“买哪个 / 最便宜 / 底价 / 划算 / 避坑 / 推荐 / 链接”或只丢出一个具体商品型号。
   - **B 端选品监控模式**：含“选品 / 价格带 / P50 / 竞品监控 / 破价 / MAP / 广告占比 / 市场格局 / 差评改良”。
2. **站点国家**：默认 `US`（支持 `CA / EU / GB / DE / FR / IT / ES / JP / AU / KR`；搜索韩国 Naver 时自动用 `KR`；搜索欧洲奢品 Loewe 官网时支持 `US / EU / DE / FR / ES / IT / GB`）。
3. **垂直/品牌渠道智能路由**：
   - **Shopify 独立站**：显式给出域名（如 `us.roborock.com`）→ 传 `--shopify-domain`；含知名 DTC 品牌名 → 自动查 `references/brand_domains.json` 回填 `domain`；纯泛品类词不强行传 `domain`。
   - **Home Depot（US）**：`--mode full` 自动包含；`--mode quick` 下若搜索词命中工具/建材/家电/家居品牌或品类（如 DeWalt / Milwaukee / drill / faucet / appliance）也会自动纳入，或显式传 `--platforms ...,homedepot`。
   - **Loewe 官网（US/EU/DE/FR/ES/IT/GB）**：搜索词含 `Loewe` / `罗意威` / 标志性包款（如 Puzzle / Flamenco / Hammock）或 `--country EU` 时自动纳入，或显式传 `--platforms ...,loewe`；避免对普通日用品词白耗积点。

### Step 2 — 多平台并发采集与清洗（Concurrent Fetch & Sanitizer）

执行并发搜索脚本（相对路径基于本技能目录；Windows PowerShell 可用 `python` 替代 `python3`）：

```bash
# C 端极速比价 / 标准推荐（--mode quick 自动使用 15s 单平台超时，约 4-6 积点）
python3 scripts/omni_search.py --query "<关键词>" --country "US" --limit 10 --mode quick

# B 端全渠道选品监控（--mode full 自动使用 45s 单平台超时，覆盖 Amazon/Walmart/BestBuy/Target/Costco/SamsClub/TikTok/HomeDepot + 可选 Shopify/Loewe）
python3 scripts/omni_search.py --query "<关键词>" --country "US" --limit 15 --mode full

# 指定独立站或垂直/奢品平台组合
python3 scripts/omni_search.py --query "Roborock Qrevo" --country "US" --shopify-domain "us.roborock.com"
python3 scripts/omni_search.py --query "DeWalt 20V cordless drill" --country "US" --platforms amazon,walmart,homedepot --mode full
python3 scripts/omni_search.py --query "Loewe Puzzle bag" --country "DE" --platforms amazon,loewe --mode quick
```

脚本已确定性完成以下清洗，直接读取其 JSON 输出中的 `platform_stats` 和 `normalized_items`：
- `condition`: `"new"`（全新）vs `"refurbished"`（翻新/官翻/开箱/二手）。**严禁将 `refurbished` 混入“全网全新最低价”**，只可在文末作为“官翻省钱备选”单独提示。
- `item_type`: `"main_product"` / `"bundle"` / `"accessory"`。主比价池与价格带四分位仅统计 `condition == "new"` 且 `item_type == "main_product"` 的商品。
- 若个别平台 `status` 为 `timeout` 或 `error`，在报告中如实标注，**不得编造该平台价格**。

> 若用户只要求“快速比一下价格”，跳过 Step 4，直接基于 Step 2–3 输出最终报告。

### Step 3 — 同品对齐 vs 异品比类双引擎分析（Dual Comparison Engine）

根据 `mode_hint` 和 `normalized_items` 的实际分布自动选用对应引擎（两者并存时输出**混合视图**：上半同款比价 + 下半品类价格带）：

1. **引擎 A：同品跨平台比价（Same-SKU Entity Resolution）**
   - 对齐指纹：`Normalized Brand` + `Core Model Code`（参考 `model_tokens`）+ `Key Variant Spec`（容量/颜色/套装）+ `condition == "new"`。
   - **强制规格校验**：表格必须包含**「规格/版本说明」**列（如 `单机` vs `含基站套装`、`128GB` vs `256GB`）。若规格不一致，必须高亮标注，严禁制造虚假价差。
   - 计算全网全新最低价、最高/最低价差额与差价率 `(Max - Min) / Max`。
   - **B 端破价（MAP）预警**：若某平台全新价低于主流平台/官网指导价 **> 10%**，标记为 `⚠️ 疑似破价`。

2. **引擎 B：异品同品类比类与价格带分析（Cross-Brand Category Benchmarking）**
   - 直接读取 `platform_stats` 中的 `min / p25 / p50 / p75 / max` 与 `sponsored_ratio`。
   - 横向对比各平台主推价格带、头部品牌差异与广告坑位密度，提炼 B 端差异化切入区间或 C 端性价比平替/升级款。

### Step 4 — Top 2–3 决胜商品评论 VOC 下钻（按需触发）

仅当用户需要“推荐买哪款 / 看看评论怎么说 / 差评避坑 / 竞品痛点改良”时，从 Step 3 精选 **2–3 个最关键候选商品** 并发调用 `omni_voc.py`：

```bash
# macOS / Linux（Windows PowerShell 推荐用 --targets - 通过管道传入或 --targets-file 避免引号转义问题）
# C 端默认 --mode standard (25s)；B 端深度调研传 --mode full (60s)
python3 scripts/omni_voc.py \
  --targets '[{"platform":"amazon","country":"US","product_id":"B09XS7JWHH"},{"platform":"walmart","country":"US","product_id":"17835006350","product_url":"https://www.walmart.com/ip/..."}]' \
  --max-reviews 8 --mode standard

# Windows PowerShell 推荐写法（stdin 管道）：
# '[{"platform":"walmart","country":"US","product_id":"17835006350"}]' | python scripts/omni_voc.py --targets - --max-reviews 8
```

- 需要补齐 Target / Costco / Shopify / Home Depot / Loewe 等平台实时价格与库存时，加 `--include-detail`（或仅查详情不抓评论时加 `--detail-only`）。
- **平台特性边界**：
  - **Home Depot**：支持 `product-detail`（自动合并评分汇总）与 `reviews`（按 `--max-reviews` 精确传 `pageSize` 控费）。
  - **Loewe**：官网无买家评论体系，脚本会自动跳过 `/reviews`、仅拉取 `product-detail`（`0.8` 积点），并将 `DE/FR/ES/IT/GB` 自动映射为详情支持的 `EU` 站点。
- **严格边界**：
  - Amazon 返回 `status: "redirected"`（`code: 9206`）时**严禁自动重试原 ASIN**，如实提示或换备选 ASIN。
  - 非 Amazon 返回 `status: "not_found"`（HTTP 404 `PRODUCT_NOT_FOUND`）时直接标注商品已下架失效，**绝不重试**。
- 优先提炼已验证购买（`verified: true`）评论，归纳 **Top 3 真实爽点（Pros）**、**Top 3 高频槽点/质量雷区（Cons & Dealbreakers）** 与尺码/版本避坑提示。

### Step 4.5 — B 端深度选品增值模块（按需触发，`omni_b2b.py`）

仅在 **B 端选品/调研/测利润/挖趋势/看买家高频疑问** 场景下按需调用 `scripts/omni_b2b.py`（注意将消耗计入总积点预算 `MAX_POINT_BUDGET = 35`）：

```bash
# 1. 关键词 12 个月搜索热度与上升/Breakout 词（~1.5 积点，默认 30s 超时）
python3 scripts/omni_b2b.py trends --keywords "roborock qrevo,dreame l20" --region US --time-range "today 12-m"

# 2. Amazon US/JP FBA 与自配送（MFN）费用、净利与利润率测算（固定 5 积点，默认 105s 超时）
python3 scripts/omni_b2b.py profit --asin B09XS7JWHH --country US --fba-price 299.99

# 3. Amazon 商品页 Alexa / Rufus 买家高频预设问题（默认仅取问题 5 积点，120s 超时；加 --include-answers 含答案最高 45 积点，需先征得用户确认）
python3 scripts/omni_b2b.py alexa --asin B09XS7JWHH
```

- **严格边界**：
  - `profit` 返回 `status: "outcome_unknown"`（超时或 5xx）时，后端扣费状态未知，**严禁自动重试**；返回 `status: "not_found"`（`code: 8000`）表示未找到商品且未计费，核对 ASIN 与站点。
  - `alexa` 默认不带 `--include-answers`（仅 5 积点）；若需同时拉取 Rufus 完整回答（`region=all` 最高 45 积点），必须先向用户说明积点并获确认后再传 `--include-answers --max-budget 45`。

### Step 5 — B/C 双模结构化交付规范（Output Templates）

**硬性铁律**：
- 严禁编造任何价格、评分、评论数或 URL；每个推荐商品必须附带脚本返回的真实可点击直达链接。
- 涉及美国站点价格时，小字注明“基于标准美国邮编（如 `10041`）实时不含税标价”。
- 报告末尾必须透明展示本次消耗总积点，并附一行轻量署名。

#### C 端输出模板（买手比价与避坑导购）
1. **一句话最优结论**：直接说明哪家平台全新价最低、省多少钱、买哪款最稳。
2. **同款跨平台全新比价表**：
   `| 平台 | 商品与规格/版本说明 | 全新价 | 评分 (评论数) | 成色/状态 | 直达购买链接 |`
   （每行链接格式 `[去 Amazon 购买](url)`；如有官翻低价，在表下单独一行说明“官翻备选与避坑提示”）
3. **同品类平替 / 升级款对比**（若为泛品类或混合查询）。
4. **真实买家评论红黑榜**（若触发了 Step 4）：Top 3 爽点 + Top 3 雷区 + 下单建议。
5. **底部信息**：标注超时/未覆盖平台（如有）+ `*数据由 Pangolinfo OmniPrice 实时跨平台引擎驱动（覆盖 11 大北美/欧洲/全球电商渠道，本次耗时 Xs，消耗 Y 积点）*`。

#### B 端输出模板（跨渠道选品、价格带与破价监控）
1. **核心市场格局结论**：3 点以内直击价格带错位、竞争密度与切入机会。
2. **跨平台价格带分布与广告密度表**：
   `| 平台 | 有效主商品数 | Min | P25 (入门) | P50 (主流) | P75 (中高端) | Max | 广告占比 | 采集通道/状态 |`
3. **重点同款 SKU 跨渠道价差与破价监控表**：
   `| 品牌/型号与规格 | 最高价平台 | 最低价平台 | 价差额 / 差价率 | 破价预警 | 链接 |`
4. **头部竞品 VOC 痛点与微创新机会矩阵**（若触发 Step 4）：`| 竞品 | 高频差评痛点 | 影响维度 | 可落地改良方向 |`。
5. **B 端增值决策卡片**（若触发 Step 4.5）：按需输出 **12 个月搜索趋势与 Breakout 上升词**、**Amazon FBA/MFN 净利率测算表**、**Alexa/Rufus 买家高频疑问清单**。
6. **下一步行动引导**：提示用户可导出本地 `.csv` / `.html` 选品简报，或针对特定 SKU 追查详情/评论/利润测算；底部附耗时、总消耗积点与轻量署名。
