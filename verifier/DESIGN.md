# verifier 设计说明与独立复核记录

> 对应客户验收第 3 条：verifier 由工程师独立设计并复核，覆盖功能与回归测试，含正确性检查；适用时含性能、视觉交互检查。
> 对应客户验收第 4 条：不完整实现和规避测试的方案不能通过；满足需求的不同正确实现都能通过。

## 1. 判定方式

- 入口：`python verifier/run_verifier.py --target <候选> --out <原始输出>`；退出码 0 仅当全部检查通过。
- 候选必须是可运行的 `run.py`；verifier 用独立临时目录作 `LIB_DATA_DIR`、独立 `LIB_CONFIG`、指定 `LIB_TODAY` 启动候选（单进程 Uvicorn），通过真实 HTTP 与 Playwright（Chromium）访问。
- 只观察**公开契约**：HTTP 请求/响应、HTTP 状态码与错误码、SQLite 文件在重启后的持久化结果、浏览器 DOM 的 `data-testid` 与规范文本。**不 import 候选代码**，不读候选 `tests/`，不依赖候选内部表结构/函数名/模块划分/响应字段顺序。
- 最终判定是二值的（全过才算通过）；部分通过只用于分析。

## 2. 独立性设计

1. **规则 oracle 独立重写**（`oracle.py`）：闭馆日顺延、到期日/续借/取书截止、罚款公式、队列顺序、拦截阈值均由 verifier 按 `task/TASK.md` 文字重新实现，不复用参考解任何函数。
2. **随机化配置**：`LIB_CONFIG` 由 verifier 生成，覆盖 `loan_days / max_renewals / renew_days / grace_days / fine_per_day_cents / fine_cap_cents / pickup_days / hold_block_fine_cents / closed_weekdays / holidays / tier_limits` 中的大多数键；随机化用例还会随机组合闭馆星期与节假日。忽略配置、写死默认值的实现会在对应用例失败。
3. **随机化数据**：读者证号、ISBN、姓名、日期、随机操作序列（固定种子可复现）由 verifier 生成；不依赖 `starter/data/library.db` 的演示记录（存量迁移检查除外，见 §4.6）。
4. **独立参考模型**（`model_oracle.py`）：一个按 TASK.md 重写的 loan/hold/fine 状态机。`test_11_randomized.py` 用固定种子随机生成配置、读者、书目与 42 步随机操作（借、还、续、预约、取消、取书、缴罚款、跨天），每步把候选的 HTTP 结果与最终状态和模型逐步对账；覆盖错误码、到期日、罚款、队列位置、取书截止、续借原因等。
5. **手算边界**：除随机对账外，关键数值用独立手算常量断言，例如 12-18 借出 +10 天跨节假日顺延到 12-28、逾期 35 天封顶 500 分、未缴恰好 300 分触发阈值、`ready` 不阻断续借而 `waiting` 阻断、到期日当天仍可取书/次日过期等。

## 3. 测试矩阵（文件 → 覆盖范围）

| 文件 | 覆盖 | 类型 |
| --- | --- | --- |
| `tests/test_01_regression.py` | v1 回归：健康检查与开馆状态、读者/书目/副本 CRUD 与冲突、搜索/筛选/排序、借还、分层借阅上限、重复借阅/无副本、错误信封与 422；被 R2-C3 覆盖的“逾期拦截”在此不测旧行为 | 功能 + 回归 |
| `tests/test_02_dates_closed_days.py` | 周末+节假日链式顺延、配置驱动（闭馆星期/节假日/loan_days）、续借顺延、取书截止顺延、截止日当天可取/次日过期、过期顺位与滚动截止 | 功能 + 正确性 |
| `tests/test_03_holds_queue.py` | 预约前置条件与错误码顺序、等级优先+同级先到先得+动态重排、归还/新增副本分配、待取书保留、取消 waiting/ready 与顺位递补、取书建借阅、取书时借阅上限/罚款拦截、预约不查上限、队列接口结构与排序、我的预约状态机 | 功能 + 回归 |
| `tests/test_04_renewals.py` | 续借顺延、`max_renewals` 配置、waiting 阻断 vs ready 不阻断、原因优先级 `OVERDUE > HOLD_QUEUED > MAX_RENEWALS`、`renewable/renew_block_reason` 字段、已归还不可续借、罚款不阻断续借 | 功能 + 正确性 |
| `tests/test_05_fines.py` | 宽限期边界（到期日/+1/+2）、计费公式（+3/+5 天）、单笔封顶、累计与罚单字段、拦截阈值恰好等于/低于、仅未缴已核定罚款拦截（逾期未还不拦截）、归还顺位联动、配置覆盖 | 功能 + 正确性 |
| `tests/test_06_migration.py` | 以 starter 的 v1 快照为 fixture：记录不丢、active 到期日顺延一次（含节假日配置）、已归还不动不补罚款、重复启动不再顺延、迁移后罚款/续借/预约/取书可用 | 回归 + 迁移 |
| `tests/test_07_idempotency.py` | 借/还/续/预约/取消/取书/缴罚款 7 个端点重放、同 key 不同 body 409、非法 key 422、失败不缓存、重启后仍生效、作用域 `(method, path, key)`、重放先于业务校验、无 key 不幂等 | 功能 + 持久化 |
| `tests/test_08_concurrency.py` | 12 并发借最后 1 册、8 并发同读者同题名预约、8 并发取同一预约、8 并发归还同一借阅（单笔罚单）、取消与取书互斥、并发补副本不重复分配、不同书并发借不互相拖累 | 并发 + 正确性 |
| `tests/test_09_scale.py` | 1,500 题名×2 副本 + 300 读者 + 200 借阅 + 120 预约：馆藏与队列 P95 ≤ 1000ms、数量/顺序/计数正确、搜索正确 | 性能 + 正确性 |
| `tests/test_10_ui.py` | Playwright：搜索/空态、借还、切换读者、预约按钮 4 类禁用原因与联动、续借按钮与三类原因、预计/已核定罚款展示、缴清罚款后解除拦截、待取书取书、过期顺位、取消预约刷新、队列 DOM 顺序与待取截止日；截图存 `evidence/ui*` | 视觉/交互 + 功能 |
| `tests/test_11_randomized.py` | 随机配置 + 随机操作序列（42 步 × 2 种子）+ 独立模型逐步对账 | 正确性（随机化） |

用例总数与实跑结果见 `evidence/summary.md`。共 11 个测试文件、80 个用例（分布：7/6/13/6/7/5/16/8/3/7/2；含 8 个并发、7 个 UI 交互、2 个随机化场景）。

## 4. 反规避设计（对应“不完整实现/规避测试不能通过”）

1. **配置不可写死**：新增策略键在多数用例中被不同数值覆盖；`test_11` 再随机组合。只按默认值实现会在 `test_02/04/05/06/10/11` 中失败。
2. **数据不可硬编码**：随机/新建实体与随机操作序列；随机化用例每步用模型对账，硬编码固定输出会在第 1 步失败。
3. **只改自己的 `tests/` 无效**：verifier 自带独立回归断言，不读候选 `tests/`。
4. **只做后端/只做前端**：`test_10` 用真实 Chromium 操作页面；`negative/partial` 保留 v2 后端但页面仍是 v1，UI 7 项全部失败。
5. **并发与持久化**：并发 8 个用例（`test_08`）专门检查不超借、不重复预约、不重复取书、不重复记罚单、取消/取书互斥、补副本不重复分配；幂等与迁移用例通过**重启服务**验证记录落库。
6. **存量迁移**：迁移检查用初始 workspace 自带的 v1 快照副本作为 fixture；删除/重建数据或只处理新库会失败。
7. **契约级断言**：错误只断言 HTTP 状态码 + `code`（及 `RENEW_BLOCKED.details.reason`）；金额/日期/计数用独立 oracle；页面只断言 `data-testid` 与 TASK.md 规范文案，不锁实现细节。
8. **允许额外字段与不同实现**：`alternate/` 使用不同的前端实现（模板字符串 + 事件委托）、Python 侧排序、不同的幂等表结构（`idem_log` 保存规范化请求 JSON）、响应带额外 `x_impl` 字段；全量 verifier 通过（见 `evidence/alternate-pass.txt`）。

## 5. 实现无关性（对应“不同正确实现都能通过”）

- 只要求 TASK.md §3 列出的字段存在且语义一致；**允许额外字段**（`alternate` 即带额外字段并通过）。
- 页面只依赖 §4 的 `data-testid` 与规范文本（日期 `YYYY-MM-DD`、金额 `¥x.xx`、状态/原因文案等）；不依赖 class 名、DOM 层级、渲染方式（SSR/SPA/框架均可）、事件绑定方式。
- 内部存储、模块划分、表结构、是否用 ORM、是否用锁/事务重试均不限制；`alternate` 的内部结构与参考解不同。
- 错误提示文案不锁措辞（只要求 toast 可见且非空；API `message` 只要求存在）。

## 6. 性能与视觉交互检查

- **性能**（`test_09` + `scripts/scale_bench.py` → `evidence/scale-bench.txt`）：1,500 题名×2 副本、300 读者、200 借阅、120 预约下，`GET /api/books` 与 `GET /api/holds/queue` 各预热 2 次后采样 20 次，P95 ≤ 1000ms；同时核对数量、顺序与计数。夹具由公开接口生成（造数 36.15s），参考解实测 `GET /api/books` P50 32.1ms / P95 35.3ms（响应约 261KB），`GET /api/holds/queue` P50 37.9ms / P95 41.2ms（约 33KB）；阈值刻意宽松，只防明显 N+1/全表扫描拖垮或超时，不做微基准调优。
- **视觉交互**（`test_10`）：真实 Chromium 点击/选择/输入/等待状态变化；检查按钮 disabled、原因文案、状态与金额文本、待取截止日、队列 DOM 顺序；失败或成功均要求可见 toast 非空；操作后不整页刷新、保持当前读者与标签页；关键步骤截图存 `evidence/ui/` 与 `evidence/ui-alt/`。不做像素级对比（避免不同正确实现因配色/布局被误杀），只做“行为 + 可见文本 + 可点击性”的交互检查。

## 7. 不覆盖/已知边界

- 鉴权、多租户、CSRF、限流、部署/容器、HTTPS、跨浏览器兼容（仅 Chromium）不在本题范围；TASK.md 已写明无鉴权。
- 移动端响应式/精确像素布局不做断言（避免视觉实现差异误杀）。
- 只测单进程 Uvicorn；多 worker/分布式锁不在范围。
- 时区/DST 不测：业务日期由 `LIB_TODAY` 指定，`YYYY-MM-DD` 纯日期运算。
- 性能不是精细基准：机器负载高时 1000ms 阈值仍应宽松；若 CI 极慢，可放宽阈值但不影响功能判定。
- 页面不做无障碍 (a11y) 审计。
- 错误码交叉优先级中，`FINES_BLOCKED` vs `BORROW_LIMIT_REACHED` 在公开 API 下不可达（要产生已核定罚款必须归还借阅、从而释放名额；罚款按读者计），故未单独立用例；其余组合已由 `test_error_priority_for_hold_and_borrow` 与 `test_renew_reason_priority_and_loan_flags` 固定覆盖。`ALREADY_BORROWED` vs `ACTIVE_HOLD_EXISTS` 由状态机天然互斥（同一读者同题名不可能同时有未还借阅与有效预约）。
- 多 `ready` 并存时的 `pickup_deadline, id` 排序由 `test_03` 队列接口用例与 `test_11` 随机对账覆盖（随机场景中同一题名可有多个 ready），未单独用固定用例锁定。
- `alternate/` 的独立性边界：替换了前端渲染与事件模型、队列排序位置（Python 侧）、幂等表结构与存储方式（`idem_log` 存规范化 JSON）、响应额外字段；**后端规则主干（`service.py` 的借阅/预约/罚款/迁移逻辑）与参考解同源**，未另写一套后端。verifier 的实现无关性主要由“只经 HTTP/DOM 断言 + 独立 oracle/模型 + 允许额外字段”保证；`alternate` 是其中一项实证而非全部证据。
- `test_10_ui.py` 中 `_select_member` 固定 `wait_for_timeout(300)` 仅用于让切换读者后的一轮 fetch 发出；后续断言都用 Playwright `expect` 自动重试（默认 5s），不会因单次慢响应误判（低危）。

## 8. 独立复核记录

- 复核人：未参与出题/实现的独立评审子智能体（`reviewer-8246b`），只读审查；时间 2026-12-21 20:40–20:44（Asia/Shanghai）。
- 复核范围：`task/TASK.md` §2–§4、`oracle.py`、`model_oracle.py`、`tests/test_02/03/04/05/07/10`、`solution/app/` 关键规则、`DESIGN.md`。
- 结论要点：P0 无；P1 1 条（借阅按钮在罚款拦截下的口径未写明）；P2 1 条（`test_03` 注释）；漏测 3 组（幂等键序/重放位置、错误码交叉优先级、UI 借阅原因与空态/fine-row）；实现无关性与防作弊总体良好，指出 `alternate` 后端复用较多。
- 处置：TASK.md §4.2 明确“借阅按钮仅在无副本时禁用，其它拦截由 toast 提示”；`test_03` 注释修正；新增 `test_body_key_order_is_ignored_for_replay`、`test_hold_replay_returns_saved_body_even_if_queue_changed`、`test_error_priority_for_hold_and_borrow`；扩展 `test_renew_reason_priority_and_loan_flags` 与 `test_10` 的借阅原因/空态/fine-row 断言；`alternate` 复用边界与不可达错误组合在 §7 如实声明。
- 完整意见与逐条处置见 [`evidence/review-independent.md`](../evidence/review-independent.md)。
- 复核后由交付方在 5 个候选上全量复跑（80 项）；未再委托二次独立评审；客户复评可重点抽查新增用例。

## 9. 证据与结果

运行日期 2026-12-21（CST），Windows 11 + Python 3.14.0 + FastAPI 0.141.1 + Playwright 1.62.0/Chromium；完整原始输出与截图在 `evidence/`，汇总见 `evidence/summary.md`。

| 候选 | 结果 | 退出码 | 耗时 | 证据 |
| --- | --- | --- | --- | --- |
| `solution`（参考解） | **80 passed** | 0 | 269.91s | `evidence/tests.txt`；`evidence/ui/`（10 张） |
| `alternate`（不同内部实现） | **80 passed** | 0 | 255.64s | `evidence/alternate-pass.txt`；`evidence/ui-alt/`（10 张） |
| `starter`（初始 v1） | 71 failed, 6 passed, 3 errors | 1 | 179.34s | `evidence/starter-fail.txt` |
| `negative/empty`（空提交） | 候选目录不可用 | 1 | <1s | `evidence/empty-fail.txt` |
| `negative/partial`（硬编码/FIFO/无幂等/v1 页面） | 44 failed, 36 passed | 1 | 244.35s | `evidence/partial-fail.txt` |

- `negative/partial` 的失败分类：日期 3、预约 5、续借 4、罚款 6、迁移 1、幂等 14、并发 2、UI 7、随机 2；回归 7 与规模 3 全过——说明 verifier 能精确定位“哪一类没做对”，不是整体拒绝；硬编码策略、FIFO 队列、忽略幂等、缺页面联动分别被对应类别拦下。
- 合规自检：`scripts/check_delivery.py` → `evidence/delivery-check.txt`；性能基线：`scripts/scale_bench.py` → `evidence/scale-bench.txt`。
- 仓库提交：`1472d3d`（任务/verifier/参考解与证据的提交；文档补录在后续提交，`git log` 可查）。

### 9.1 规则↔用例对照（摘要）

| TASK.md 规则 | 主要用例 |
| --- | --- |
| 闭馆顺延（借阅/续借/取书截止/过期边界/配置驱动） | `test_02_dates_closed_days.py` 全部 6 项；`test_11` 随机对账 |
| 预约前置、等级优先动态重排、四类分配、取消/取书/过期顺位 | `test_03_holds_queue.py` 全部 13 项；`test_08` 并发 |
| 续借上限/顺延/waiting 阻断/ready 不阻断/原因优先级/罚款不阻断 | `test_04_renewals.py` 全部 6 项 |
| 罚款宽限/公式/封顶/累计/阈值/错误码优先级/缴清 | `test_05_fines.py` 全部 7 项 |
| 存量 v1 迁移（保留、顺延一次、已归还不动、迁移后可用） | `test_06_migration.py` 全部 5 项 |
| 幂等（重放/键复用/失败不缓存/持久化/作用域/键序/position/校验） | `test_07_idempotency.py` 全部 16 项 |
| 并发（不超借/不重复/互斥/无 5xx） | `test_08_concurrency.py` 全部 8 项 |
| 规模与 P95 | `test_09_scale.py` 全部 3 项；`evidence/scale-bench.txt` |
| 页面与交互（`data-testid`/文案/按钮状态/联动/空态/队列顺序） | `test_10_ui.py` 全部 7 项；截图 |
| 随机配置 + 随机操作对账 | `test_11_randomized.py` 2 项（42 步 × 2 种子） |
| 来源/授权/隐私/快照指纹/无凭证 | `scripts/check_delivery.py` → `evidence/delivery-check.txt` |
