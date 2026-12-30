# Muse 同步升级包（2026-12-29）

> 用途：把独立盯盘系统最近已实现的代码能力，移植到 Muse 盯盘项目。请按模块移植，不要整仓覆盖；先备份 Muse 当前版本，并在独立分支调试。

## 1. 本次同步范围

### A. 多源新闻与事件采集
文件：
- `monitor/events.py`
- `tests/test_events.py`

已纳入的公开来源：
- SEC EDGAR：候选股票的 8-K、10-Q、10-K、S-1/S-3、424B2/424B5、Form 4、13D/13G 等申报
- 官方宏观/监管RSS：Federal Reserve、BLS CPI/就业/PPI、BEA、SEC新闻稿、EIA
- Google News RSS：候选ticker新闻和宏观新闻
- CNBC、MarketWatch RSS
- GDELT补充发现

能力：
- RSS 2.0 / Atom解析、发布时间统一为UTC、HTTP重试
- 按URL去重，保留来源、标题、时间、域名、标签
- 输出各源成功/失败状态和错误明细
- 宏观新闻独立于个股候选列表采集
- 事件仅作为背景和风险上下文，不直接触发交易；不输出未经验证的胜率

边界：
- 个股新闻当前最多关联当轮18个候选，不等于全市场逐ticker新闻覆盖
- 公司IR尚未逐家公司接入
- RSS可访问性必须在目标运行环境实测，不能仅凭代码存在认定数据源可用

### B. 新闻与行情分析联动
文件：
- `monitor/analyze.py`

新闻上下文接入分析报告，保留事件来源信息。Muse移植时要检查它自己的分析JSON schema，不能假设字段完全一致。

### C. 行情采集和数据质量修复
文件：
- `monitor/collector.py`
- `tests/test_collector.py`

已包含：
- 新浪批量行情为主要公开行情源，Yahoo Finance作为补充/回退
- provider timestamp优先于本地抓取时间进行新鲜度判断
- 重复代码去重，优先选择状态有效且时间戳更新的报价
- 未来时间戳/缺失时间戳拒绝进入有效新鲜行情
- Nasdaq 23/5隔夜交易时段边界修复（包括周日夜盘开始）
- 轮转抽样检查陈旧报价

注意：不要启用IEX/Alpaca。不要把“请求成功率”当作“有效新鲜行情覆盖率”。

### D. 定时调度和静态数据保留
文件：
- `.github/workflows/monitor.yml`

调度：
- 工作日每5分钟行情主流程
- 每6小时历史数据维护
- 每半小时新闻更新

半小时新闻专用run应跳过证券池刷新、行情采集和常规基础分析；先从已发布Pages恢复 market.json / analysis.json，再采集新闻并重建事件分析。部署前保留历史已发布的数据文件，避免某个维护步骤失败就把已有JSON从Pages中清空。

## 2. 本轮额外修复的两个缺陷

1. `monitor/events.py`：官方RSS循环把新闻追加到尚未初始化的 `macro_docs`，会触发运行时异常；Google宏观新闻原先还会覆盖前面采集到的官方宏观新闻。已改为先初始化列表，再将Google宏观新闻追加，保留官方RSS结果。
2. `.github/workflows/monitor.yml`：数据保留步骤的 `working-directory: source` 下又使用了 `source/docs/data` 相对路径，实际会写到错误的二级目录。已修正为 `docs/data`，与Pages上传目录一致。

## 3. Muse移植步骤

1. 先备份Muse仓库，建立 `sync/2026-12-29-market-upgrades` 分支。
2. 对照Muse现有行情字段、分析报告字段、数据目录、工作流触发器；逐项适配，不要直接覆盖Muse配置。
3. 先移植 `events.py` 和测试，再接入分析模块。
4. 再移植行情时间戳/去重/交易时段修复；保留Muse已有可用数据源，不新增付费或需要密钥的数据源。
5. 移植工作流时，确认工作目录和Pages产物目录一致；新闻专用run不得重复触发全市场行情抓取。
6. 运行 `python -m unittest discover -s tests -v`。
7. 在GitHub Actions中至少验收：新闻半小时run、行情五分钟run、六小时历史run各一次；检查事件源状态、macro_headlines数量、symbol_headlines数量、JSON有效性、Pages数据保留。
8. 若某源报错，记录真实HTTP状态/错误原因；不要把continue-on-error或空数组视为成功。
9. 先以只读观察模式运行。不得打开券商下单、不得发布未经历史样本外验证的买入概率。

## 4. 上游代码位置

仓库： https://github.com/rucizheban0-code/independent-us-market-monitor

最新相关文件：
- https://github.com/rucizheban0-code/independent-us-market-monitor/blob/main/monitor/events.py
- https://github.com/rucizheban0-code/independent-us-market-monitor/blob/main/monitor/analyze.py
- https://github.com/rucizheban0-code/independent-us-market-monitor/blob/main/monitor/collector.py
- https://github.com/rucizheban0-code/independent-us-market-monitor/blob/main/tests/test_events.py
- https://github.com/rucizheban0-code/independent-us-market-monitor/blob/main/tests/test_collector.py
- https://github.com/rucizheban0-code/independent-us-market-monitor/blob/main/.github/workflows/monitor.yml

关键提交：
- 多源新闻采集器：`4a6e299a6dd9773d58b0d646ad3fbf291408acc9106b27caadf4cc16ce075ee8`
- 官方RSS：`3c2df72daa7db02afbf12f28f2d207077d1f850e94a50770ffa90fd96dd96e63`
- 新闻半小时调度及隔离：`2258fd21cbf318bb094fbbdac9f068fe64391efa985fd465639d266f0d5c6690`
- 宏观新闻聚合缺陷修复：`1a27d4f662c8882d33cce46b58bd1890b406ac11261269a443ef02c2e80f1810`
- 数据保留路径修复：`80b3ec0e1a42cd3d385d0dc802a0bea5b49e37967f5195b9b712cf2a6f306b6e`

## 5. 验收状态声明

代码已提交到上游main分支；但本轮最后两次push触发的Actions运行尚未完成成功验收（前一次运行被后续push取消，最新push运行尚未返回）。因此，Muse调试时必须重新跑完整测试和Actions，不能把“已提交”表述成“线上数据源已全部正常”。

## 2026-12-29 follow-up hardening (latest main)

The following four changes were committed after the initial handoff and are included in the race-copy branch:

1. `monitor/events.py`: a failed Google News macro request no longer clears official macro headlines already collected from Federal Reserve, BLS, BEA, SEC and EIA. Google News source status is marked PARTIAL when other news data remains.
2. `.github/workflows/monitor.yml`: news-only half-hour runs now restore `history_analysis.json` together with `market.json` and `analysis.json` before rebuilding analysis. This prevents news refreshes from silently rebuilding candidate decisions without the previously published historical-analysis context.
3. `monitor/collector.py`: removed the optional Alpaca snapshot integration and its environment-secret activation path. Quote collection now uses the public Sina primary source and bounded Yahoo fallback/cross-check only; no IEX request is made.
4. `tests/test_collector.py`: removed the obsolete IEX integration test so the suite no longer asserts that IEX is an active provider.

Commits:
- `9aa34c89eda2b22e0bc958805c3191b9389f9301f9ec1039a13488787f3cd34a`
- `244469724901106584414fc5a153053b7457d0f1a0d95bdf40babd6390f73d7d`
- `8698d93099e5d55995d00e3bd4bb4341dd1c5888d8940ab89c4fcda698238513`
- `0a08a61d5bb36f741d5ffbfcef0859ffd52a733d887e167f9bef17ebde39dd45`

Validation status: GitHub Actions run #223 was created for the latest commit but was still pending when this note was written. Do not describe the new changes as runtime-validated until the workflow completes successfully and the published JSON/source-status fields are inspected.

## 2026-12-30 UI 动效升级补充

本次 UI 升级不是新建赛马系统，也不改变 Muse 原有三套系统及其赛马、评估、历史记录。它只是当前胜出系统的前端体验升级，供 Muse 决定是否复制到自己的目标系统。

### 技术适配原则
- 当前看板为原生 HTML/CSS/JavaScript，无 React、无 package.json。
- 不要为引入 React 动效库而整体迁移技术栈，也不要一次性安装全部 8 个库。
- 只移植适合当前原生前端的交互模式，保持零新增运行时依赖。

### 已实现的交互参考
- Liquid Glass：备选区三个分类按钮采用轻量半透明渐层、背景模糊和细边框高光；保持文字与数字对比度，不做大面积玻璃化。
- Motion：分类内容面板切换采用短时淡入、轻微位移和缩放；候选详情展开采用轻量入场过渡。
- NumberFlow：三个分类的数量采用数字缓动滚动更新，避免计数瞬间跳变。
- Bézier Easing：统一使用 cubic-bezier(.22,1,.36,1) 作为主要入场/回弹节奏。
- Accessibility：尊重 prefers-reduced-motion，用户系统设置减少动态效果时关闭主要动效。
- dnd-kit、Animate UI、React Bits、Magic UI 暂未引入；当前没有明确拖拽排序需求，避免引入不必要依赖。

### 文件与提交
- `docs/index.html`：轻量玻璃按钮、分类面板入场、数字滚动和减少动态效果支持。
- `tests/test_frontend.py`：增加动效与三分类数据路由的静态回归测试。
- UI代码提交：`b3aacd1adbf35994517bda043316832433c373df9aa79cc9407438b629664f0f`
- UI测试提交：`0a4b4f615542ecec23df07f0efaed3b95fcce9ee58c7541c6da8457aa8e50a3d`
- CI运行：GitHub Actions #238，当前待执行/排队，须以完成后的测试与 Pages 部署结果为准。

### 验收要求
1. 进入观察区、等待确认、日线覆盖标的三个分类均能切换，内容和计数匹配。
2. 面板切换有轻量入场过渡，快速连续点击时不能出现重叠内容或错误面板。
3. 数字更新平滑，数字位宽稳定，不影响手机端布局。
4. 候选卡片详情展开/收起不跳版、不遮挡关键价格。
5. iPhone Safari 与桌面浏览器均可用；系统启用减少动态效果时应降低/关闭动画。
6. 动效不得影响行情时间戳、候选排序、买卖参考价、风险提示和数据准确性。
