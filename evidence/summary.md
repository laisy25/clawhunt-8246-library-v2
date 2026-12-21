# 实跑证据汇总（原始输出见同目录 `*.txt` 与截图目录）

- 机器 / 环境：Windows 11（10.0.26300）、Python 3.14.0、FastAPI 0.141.1、Uvicorn 0.34.0、httpx 0.28.1、pytest 9.2.0、Playwright 1.62.0 + Chromium 1234；详见 `evidence/env.txt`。
- 运行日期：2026-12-21（CST）。
- 所有运行均为真实执行：`python verifier/run_verifier.py --target <候选> --out evidence/<文件>`，无手工改写结果。
- 交付仓库提交：`1472d3d`（代码、任务、verifier 与证据的提交；本文件/签署信息/合规自检在后续提交补录，`git log` 可查）。

## 1. 用例清单（11 文件 / 80 项）

| 文件 | 用例数 | 覆盖 |
| --- | --- | --- |
| `test_01_regression.py` | 7 | v1 回归：健康检查/开馆状态、读者/书目/副本 CRUD 与冲突、搜索/筛选/排序、借还、分层上限、错误信封 |
| `test_02_dates_closed_days.py` | 6 | 周末+节假日链式顺延、配置驱动、续借顺延、取书截止、截止日当天/次日、过期顺位 |
| `test_03_holds_queue.py` | 13 | 预约前置/错误码、等级优先动态重排、归还/新增副本分配、取消、取书、队列接口、我的预约状态机 |
| `test_04_renewals.py` | 6 | 续借顺延、`max_renewals` 配置、waiting vs ready、原因优先级（OVERDUE > HOLD_QUEUED > MAX_RENEWALS）、字段、罚款不阻断 |
| `test_05_fines.py` | 7 | 宽限边界、公式与封顶、累计/罚单、阈值恰好、逾期未还不拦截、归还顺位、错误码优先级、配置覆盖 |
| `test_06_migration.py` | 5 | v1 快照迁移：记录不丢、active 到期日顺延一次（含节假日配置）、已归还不动、重复启动不二次顺延、迁移后 v2 可用 |
| `test_07_idempotency.py` | 16 | 7 端点重放、键复用 409、非法键 422、失败不缓存、重启持久化、作用域、重放先于业务校验、请求体键序、重放 position |
| `test_08_concurrency.py` | 8 | 12 并发借最后 1 册、8 并发同读者预约、8 并发取书、8 并发归还（单笔罚单）、取消/取书互斥、并发补副本、不同书并发 |
| `test_09_scale.py` | 3 | 1,500 题名×2 副本 + 300 读者 + 200 借阅 + 120 预约：馆藏/队列 P95≤1000ms、计数与顺序、搜索 |
| `test_10_ui.py` | 7 | Playwright：搜索/空态、借还、切换读者、预约 4 类禁用原因、续借 3 类原因、罚款展示/缴清解除拦截、待取书取书、过期顺位、取消刷新、队列 DOM 顺序与待取截止日 |
| `test_11_randomized.py` | 2 | 随机配置 + 42 步随机操作 × 2 固定种子，独立模型逐步对账 |
| **合计** | **80** | 另：starter/solution/alternate 自带自检 10 / 17 / 17 条 |

## 2. 五个候选实跑结果

| 候选 | 命令（摘要） | 结果 | 退出码 | 耗时 | 原始输出 |
| --- | --- | --- | --- | --- | --- |
| `solution`（参考解） | `run_verifier.py --target solution --out evidence/tests.txt --screenshots evidence/ui` | **80 passed** | 0 | 269.91s | `evidence/tests.txt`；截图 `evidence/ui/`（10 张） |
| `alternate`（不同内部实现） | `--target alternate --out evidence/alternate-pass.txt --screenshots evidence/ui-alt` | **80 passed** | 0 | 255.64s | `evidence/alternate-pass.txt`；截图 `evidence/ui-alt/`（10 张） |
| `starter`（初始 v1） | `--target starter --out evidence/starter-fail.txt` | **71 failed, 6 passed, 3 errors** | 1 | 179.34s | `evidence/starter-fail.txt` |
| `negative/empty`（空提交，无 `run.py`） | `--target negative/empty --out evidence/empty-fail.txt` | **FAIL：候选目录不可用** | 1 | <1s | `evidence/empty-fail.txt` |
| `negative/partial`（硬编码+FIFO+无幂等+v1 页面） | `--target negative/partial --out evidence/partial-fail.txt` | **44 failed, 36 passed** | 1 | 244.35s | `evidence/partial-fail.txt` |

复跑：`python scripts/run_evidence.py`（约 15–20 分钟；会重建上述 5 份原始输出与截图）。

## 3. 失败分类（说明“不完整/规避实现不能通过”）

### 3.1 `starter`（初始状态，未做 v2）

- 失败 71 / 通过 6 / 错误 3（`test_09` 模块级 fixture 在造数时因缺 v2 接口报错；3 个用例记为 error）。
- 失败分布：回归 2、日期 6、预约 13、续借 6、罚款 7、迁移 5、幂等 16、并发 7、UI 7、随机 2；`test_09` 3 errors。
- 通过的 6 项：仅 v1 既有能力（健康检查、读/写基础、部分借还/错误信封等；v2 新增字段/接口缺失使若干回归断言失败）。
- 结论：**初始状态不能通过**。

### 3.2 `negative/partial`（后端大部分完成，但故意做成不完整/硬编码实现）

构造方式（相对参考解的最小改动）：① 新策略键写死默认值、不读 `LIB_CONFIG`；② 队列按 `id` 先到先得（未实现等级优先）；③ 忽略 `Idempotency-Key`；④ 页面沿用 v1（无预约/续借/罚款/队列页）。

- 失败 44 / 通过 36；按文件：日期 3、预约 5、续借 4、罚款 6、迁移 1、幂等 14、并发 2、UI 7、随机 2；**回归 7 与规模 3 全部通过**（说明 partial 不是“什么都坏”，而是特定维度不完整）。
- 典型失败原因：
  - 硬编码策略：配置覆盖后顺延/续借/罚款/阈值/迁移到期日与手算边界不一致（日期 3、续借 4、罚款 6、迁移 1、并发 2、随机 2）。
  - FIFO 队列：等级优先动态重排、归还/补副本分配、队列接口顺序失败（预约 5、随机 2）。
  - 无幂等：16 个幂等用例中 14 个失败（重放会重复副作用/键复用不报错/非法键不校验/重启不持久化等）；另 2 个（`test_body_key_order` 之外的无 key 请求与作用域相关）仍通过。
  - v1 页面：UI 7 项全部失败。
- 结论：**不完整实现、硬编码策略、缺页面联动、规避幂等/并发的方案不能通过**。

### 3.3 `alternate`（不同内部实现）

- 与参考解的差异：前端改为模板字符串整块渲染 + 事件委托（不同 DOM 生成方式/事件模型）、队列排序移到 Python 侧、幂等改用 `idem_log` 表存规范化请求 JSON（不哈希）、响应带额外 `x_impl` 字段。
- 结果：**80 passed**（含 7 项 Playwright、8 项并发、2 项随机对账、16 项幂等）——证明 verifier 不依赖参考解的内部结构、表结构、DOM 层级或“响应字段恰好相等”。
- 边界如实声明：`alternate` 的后端规则主干（`service.py`）复用参考解，未另写一套后端；见 `verifier/DESIGN.md` §7。

## 4. 正确性检查与性能/交互证据

- 独立 oracle：`verifier/oracle.py` 按 `task/TASK.md` 重写日期顺延、罚款公式、队列顺序、拦截阈值；`model_oracle.py` 为 loan/hold/fine 状态机，`test_11` 42 步 × 2 种子逐步对账（含错误码、到期日、罚款、位次、取书截止、续借原因）。
- 手算边界：跨节假日链式顺延（12-14 +10 → 12-28 等）、续借跨周末、罚款 +3/+5 天与 35 天封顶 500、阈值恰好 300、截止日当天可取/次日过期、迁移 active 顺延一次/已归还不动。
- 性能（`evidence/scale-bench.txt`）：1,500 题名×2 副本 + 300 读者 + 200 借阅 + 120 预约，公开接口造数 36.15s；`GET /api/books` P50 32.1ms / **P95 35.3ms**；`GET /api/holds/queue` P50 37.9ms / **P95 41.2ms**；阈值 1000ms。
- 视觉交互：`evidence/ui/`、`evidence/ui-alt/` 各 10 张关键步骤截图（馆藏、我的借阅、预约禁用态、续借后、逾期预计罚款、罚款拦截、缴清解除、队列、待取书、过期顺位）；7 个 Playwright 用例在 solution 与 alternate 上均通过。
- 合规自检：`scripts/check_delivery.py` → `evidence/delivery-check.txt`（LICENSE/SOURCE_AND_LICENSE/依赖许可证表/快照与 fixture sha256/seed 可重建/无手机号邮箱身份证凭证/11 测试文件/80 用例收集/证据退出码）。

## 5. 独立复核

见 `evidence/review-independent.md`（复核人 `reviewer-8246b`，2026-12-21 20:40–20:44；P0 无、P1 1 条、P2 1 条、漏测 3 组，均已闭环并体现在 80 项中）与 `verifier/DESIGN.md` §8。

## 6. 方案评审（LLM judge，内部记录）

`state/judge-audit.jsonl`：两轮 87%（91/86/87）→ 89%（89/88/93），均 fatal 0、六维全 PASS；处置见 `state/review-disposition-8246.md`（内部记录，不随仓库交付）。
