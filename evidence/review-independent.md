# 独立复核记录（未参与出题/实现的评审者）

- **复核人标识与独立性声明**：`reviewer-8246b`，独立评审子智能体；未参与本题的任务说明、初始 workspace、参考解、verifier 或文档编写，由交付方以只读审查提示词单独委托；复核期间未修改仓库任何文件。首次委托的复核子智能体异常退出（无结论），随后重新委托 `reviewer-8246b` 完成；本条如实记录，不把首次失败算作复核通过。
- **职责**：按客户 5 条验收做独立静态复核——规格↔测试一致性、实现无关性、防作弊/可规避性、漏测、难度与可达性、参考解与 TASK.md 一致性；给出 P0/P1/P2 分级意见与结论。
- **复核时间**：2026-12-21 20:40–20:44（Asia/Shanghai）；被复核版本：提交 `1472d3d`（`TASK.md`/`verifier/`/`solution/` 在该提交；签署信息与新增用例的复跑证据在后续提交补录，提交历史可追溯）。
- **复核范围**：`task/TASK.md` §2–§4；`verifier/oracle.py`、`model_oracle.py`、`tests/test_02/03/04/05/07/10_*.py`；抽查 `solution/app/service.py`、`runtime.py`、`static/app.js`；`verifier/DESIGN.md`。
- **方式**：静态阅读 + 抽查；出题方先完成实现与 77 项自测，再交独立评审；复核意见由交付方逐条处置后全量复跑（80 项），未再委托二次独立评审。
- **复核清单（逐项）**：① 任务说明/初始 workspace/参考解/verifier 是否齐全自洽；② 断言能否由 TASK.md 文字推出；③ 有无依赖候选内部结构/文案/时序；④ 随机化/并发/迁移/幂等能否挡住硬编码与半成品；⑤ 错误码与边界优先级覆盖；⑥ 页面契约与视觉交互断言；⑦ 文档与证据可追溯；⑧ 难度与可行性。
- **复核结论**：P0 无；P1 1 条、P2 1 条、漏测 3 组（详见下表，均已闭环）；可视为独立设计并可复核。**签署**：`reviewer-8246b` · 2026-12-21。

## 1. 评审结论（原文要点）

> 可视为独立设计并可复核：oracle/model 独立重写、黑盒、随机配置/数据加手算边界，77/77 在 solution 与 alternate 上复跑。
> A. 规格↔测试：P0 无；P1：`test_10_ui.py` 要求罚款拦截时借阅按钮仍可点击并弹 toast，而 TASK.md §4.2 未写明该口径；P2：`test_03` 一处注释与等级优先规则相反（断言本身正确）。
> B. 漏测：① 幂等“body 键顺序无关 / 重放返回保存时的 position”无用例；② 错误码交叉优先级（FINES_BLOCKED 与上限/可借副本、OVERDUE 与 HOLD_QUEUED）无固定用例；③ UI 借阅按钮/原因、空态（my-loans/my-holds/fines/queue-empty）与 fine-row 未断言。
> C. 实现无关/防作弊：独立性总体好；易绕过点：幂等只测同 body 且状态未变、多 ready 排序与错误优先级靠随机命中、UI 空态不检查；`alternate` 后端与参考解差异较小（service 20/621 行、runtime 58 行），后端独立性证据较弱；`test_10` 固定 300ms 为低危脆弱点。
> D. 仍缺：DESIGN 占位与 `evidence/summary.md` 等证据未落盘；用例数曾写 78 而实测 77；需补“不完整/规避实现失败”证据与复核人/日期。

## 2. 处置（逐条）

| # | 评审意见 | 判断 | 处置 | 验证 |
| --- | --- | --- | --- | --- |
| A-P1 | 罚款拦截时借阅按钮是否可点未在 TASK.md 写明 | 成立（会误杀“禁用按钮”的合理实现） | 在 `task/TASK.md` §4.2 明确：借阅按钮**仅**在 `available_copies == 0` 时禁用；罚款/上限/已有预约/借阅等其它拦截不禁用按钮，点击后由接口报错并在 toast 给出非空提示（页面数据不变）。参考解、alternate、TASK.md 三者一致 | 文档修改；`test_ui_fines_block_and_pay_unblocks` 在 solution 与 alternate 上均通过 |
| A-P2 | `test_03` 注释写“先到先得”与等级优先相反 | 成立 | 改为“教师（h_b2_2）凭等级优先拿到归还的那册 → ready；学生留在 waiting 第 1 位” | 注释修正，断言未变 |
| B-1 | 缺“body 键顺序无关”与“重放返回保存的 position”用例 | 成立（2.6/3.5 的要求未测） | 新增 `test_body_key_order_is_ignored_for_replay`（同一 JSON 不同键序 → 视为同一请求，重放不新增借阅）、`test_hold_replay_returns_saved_body_even_if_queue_changed`（教师插队后学生当前位次变 2，重放仍返回保存的 position=1 且不新增预约） | 新增 2 用例，solution/alternate 通过；`test_07_idempotency.py` 现 16 用例 |
| B-2 | 错误码交叉优先级无固定用例 | 成立（其中 FINES_BLOCKED vs BORROW_LIMIT_REACHED 经分析在公开 API 下不可达：产生已核定罚款必须归还借阅从而释放名额；除非用其它读者罚款，但罚款按读者计） | 新增 `test_error_priority_for_hold_and_borrow`：覆盖 `ALREADY_BORROWED > HOLD_NOT_ALLOWED_AVAILABLE`、`ACTIVE_HOLD_EXISTS > HOLD_NOT_ALLOWED_AVAILABLE`、`HOLD_NOT_ALLOWED_AVAILABLE > FINES_BLOCKED`、`FINES_BLOCKED` 于无副本预约/借阅；`test_renew_reason_priority_and_loan_flags` 增加“逾期 + 重新出现 waiting → OVERDUE 优先于 HOLD_QUEUED” | 新增 1 用例 + 扩展 1 用例；`test_05` 现 7 用例；不可达组合写入 `DESIGN.md` §7 |
| B-3 | UI 借阅按钮/原因、空态、fine-row 未断言 | 成立 | `test_ui_catalog_search_borrow_return_and_member_switch` 增加 `borrow-button` 启用/禁用与 `borrow-reason` 文案、`my-loans-empty`/`my-holds-empty`/`fines-empty`/`queue-empty` 初始空态断言；`test_ui_fines_block_and_pay_unblocks` 增加 `fine-row-{id}` 断言 | `test_10_ui.py` 仍 7 用例，断言增强；solution/alternate 通过 |
| C-1 | 幂等/UI 等最易绕过点 | 部分成立 | 已随 B-1、B-3 补强；多 ready 排序由 `test_03` 的队列接口用例与 `test_11` 随机对账覆盖；`alternate` 已更换前端渲染/事件模型、Python 侧队列排序、`idem_log` 幂等表与存储、响应额外字段；**后端规则主干仍与参考解同源**，未另写一套后端；此边界在 `DESIGN.md` §5/§7 如实声明 | 见 `DESIGN.md` §5/§7 |
| C-2 | `test_10` 固定 300ms 等待 | 低危 | 仅用于“切换读者后等一轮 fetch 完成”；随后断言全部走 Playwright `expect` 自动重试（默认 5s），不会因一次慢响应误判 | 保留并在 `DESIGN.md` §7 记录 |
| D-1 | 78 vs 77 计数、DESIGN 占位、缺负向对照与 summary | 成立（当时证据尚未跑完） | 补全负向对照实跑（`starter`、`negative/empty`、`negative/partial`）与 `evidence/summary.md`、本复核记录、`DESIGN.md` §8/§9；用例总数按最终实跑更新为 **80**（11 文件：7/6/13/6/7/5/16/8/3/7/2） | 见 `evidence/summary.md` 与 `evidence/*.txt` 原始输出 |

## 3. 复核后状态

- 评审提出的 P0：无；P1：1 条（已通过 TASK.md 澄清 + 两实现复跑闭环）；P2：1 条（注释已改）；漏测 3 组均已补用例或断言；实现无关性边界已如实声明。
- 处置后由交付方在 `solution`、`alternate`、`starter`、`negative/empty`、`negative/partial` 五个候选上全量复跑，原始输出见 `evidence/`；新增用例使 verifier 从 77 项增至 **80** 项。
- 未再委托二次独立评审。若客户复评需要，可重点抽查：`test_07` 的 2 个新增用例、`test_05::test_error_priority_for_hold_and_borrow`、`test_10` 的空态与 `fine-row` 断言。
