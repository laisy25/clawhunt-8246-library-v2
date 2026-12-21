# ClawHunt #8246 · 全栈 Coding 复杂任务（功能开发）题库交付包

> **一句话选题**：在既有社区图书馆借阅系统上做一次 v2 功能开发——把「预约排队、续借、逾期罚款、闭馆日顺延」做进全栈应用，并叠加三轮客户反馈（含幂等、并发、存量迁移与页面联动）。

| 项目 | 内容 |
| --- | --- |
| 客户任务 | `[客户代发] 数据采集试点 B5-01/06｜全栈 Coding 复杂任务：功能开发（平台托管 $110）` |
| 语言 / 技术栈 | Python 3.11+（FastAPI + Uvicorn + SQLite；原生 HTML/CSS/JS，无构建步骤） |
| 软件形态 | Web 全栈应用（REST API + 同源托管的浏览器单页界面） |
| 应用领域 | 文化教育 / 社区图书馆流通管理（借阅、预约、续借、罚款） |
| 题目类型 | 在既有项目中完成的功能开发 + 多轮需求反馈（3 轮，后轮覆盖前轮冲突项）+ 回归 |
| 仓库地址 | https://github.com/laisy25/clawhunt-8246-library-v2 |
| 难度定位 | 强模型通过率不高、轻量模型通过率很低（设计分析见 §4 与 `verifier/DESIGN.md`） |
| 许可 | MIT（代码、题目、数据、verifier 同一许可；详见 `SOURCE_AND_LICENSE.md`） |

## 最短验收（复制即跑）

环境：Python 3.11+，已装 `fastapi uvicorn pytest httpx playwright` 与 Chromium（本机实测版本见 `evidence/env.txt`）。

```bash
# ① 初始 workspace 自检（v1）：10 passed
cd starter && python -m pytest -q && cd ..
# ② 参考解自检：17 passed
cd solution && python -m pytest -q && cd ..
# ③ 独立 verifier 对参考解：80 passed, exit 0（约 4.5 分钟；截图写入 evidence/ui）
python verifier/run_verifier.py --target solution --out evidence/tests.txt --screenshots evidence/ui
# ④ 启动后一步判定（可选，另开终端）：
#    LIB_TODAY=2026-12-14 python starter/run.py --port 8000
#    curl http://127.0.0.1:8000/api/health   → {"status":"ok","today":"2026-12-14","is_open_day":true}
# ⑤ 合规自检（授权/隐私/快照指纹/用例数/证据计数）：输出 evidence/delivery-check.txt
python scripts/check_delivery.py
```

---

## 1. 这道题是什么

`starter/` 是一个已上线的 v1 社区图书馆借阅系统（读者/书目/副本管理、借还、按读者类型限借、浏览器界面、SQLite 数据快照）。解题者要在它上面完成 v2：

- **R1 初始需求**：预约排队（到书保留、取书截止、过期顺位、取消、取书）、续借、逾期罚款（宽限/每日/封顶/累计/拦截/缴清）、页面与接口联动（馆藏预约入口、我的预约/罚款/续借、预约队列页）。
- **R2 试运行反馈**：闭馆日顺延（新借阅/续借/取书截止 + 存量未还借阅迁移）、队列改为会员等级优先（教师 > 学生 > 访客，动态重排）、取消“逾期未还不可再借”改为仅罚款阈值拦截、续借原因优先级（过期 > 有排队 > 达上限，ready 不阻止）、罚款口径明确、新增副本即时分配给队首、预约不查借阅上限而取书检查、存量数据保全。
- **R3 上线前反馈**：读者写操作全部支持 `Idempotency-Key`（重放、键复用 409、失败不缓存、重启持久化、作用域、非法键 422）；并发不超借/不重复/无 5xx/状态自洽；1,500 题名规模下馆藏与队列 P95 ≤ 1000ms；页面操作后自动刷新、原因文案与默认状态、失败 toast。

任务说明见 [`task/TASK.md`](task/TASK.md)，最终业务口径、接口契约（含错误码与检查顺序）、页面 DOM 契约都在其中。**冲突时以较晚轮次为准**，三轮合并为最终口径。

## 2. 仓库结构

```
task/TASK.md                给解题者的完整任务说明（R1/R2/R3 + 最终口径 + 接口/DOM 契约 + 评分）
starter/                    初始 workspace（v1 已上线应用，可独立启动；含数据快照与既有测试）
solution/                   参考解（在 starter 基础上完成全部需求；可独立启动）
verifier/                   独立 verifier（不 import 候选代码；oracle + 随机模型 + 80 个检查）
  README.md                 运行方式与目录说明
  DESIGN.md                 设计、反规避、实现无关性、独立复核记录、已知边界
  run_verifier.py           入口：--target <候选> --out <原始输出> [--screenshots <目录>]
  oracle.py                 独立规则 oracle（日期顺延/罚款/队列/阈值）
  model_oracle.py           随机场景参考模型（loan/hold/fine 状态机）
  tests/test_01..11_*.py    回归、日期、预约、续借、罚款、迁移、幂等、并发、规模、UI、随机对账
  fixtures/library-v1.db    v1 快照副本（迁移检查用）
negative/empty/             空提交（无应用代码）→ verifier 应失败
negative/partial/           部分实现 + 硬编码 + 缺页面联动 → verifier 应失败（反作弊对照）
alternate/                  不同内部实现（模板字符串前端 + Python 排序 + 不同幂等表 + 额外响应字段）→ 应通过
evidence/                   所有实跑原始输出、截图、环境指纹与汇总
scripts/                    复跑证据、造数等辅助脚本
```

`starter/` 与 `solution/` 都是可直接运行的完整项目：`pip install -r requirements.txt` 后 `python run.py --port 8000`。

## 3. 客户 5 条验收对照

| 客户验收 | 交付物与证据 |
| --- | --- |
| 1. 一道完整的题：任务说明、初始 workspace、参考解、verifier 齐全 | `task/TASK.md`（三轮需求 + 最终口径 + 接口/DOM 契约）；`starter/`（可独立运行的 v1 全栈应用 + 数据快照 + 既有测试 + README）；`solution/`（完整参考解）；`verifier/`（独立评测 + 设计文档）；`evidence/`（实跑原始输出） |
| 2. 环境能独立启动并稳定复现 | 纯 Python + SQLite，无外网/外部服务/构建步骤；`python run.py --port <port>` 单进程启动；`LIB_CONFIG`/`LIB_DATA_DIR`/`LIB_TODAY` 固定配置与业务日期；`starter/scripts/seed.py` 可重建数据快照；`verifier/run_verifier.py` 一键复跑；环境指纹见 `evidence/env.txt`，多次运行结果见 `evidence/summary.md` |
| 3. verifier 由工程师独立设计并复核，覆盖功能与回归、含正确性检查；适用时含性能、视觉交互检查 | 独立 oracle + 随机模型；11 个测试文件 / 80 个用例：v1 回归、日期/闭馆、预约队列、续借、罚款、存量迁移、幂等、并发、规模 P95、Playwright 视觉交互、随机对账；复核由未参与实现的独立评审完成（记录见 `verifier/DESIGN.md` §8 与 `evidence/review-independent.md`）；性能与交互检查说明见 `verifier/DESIGN.md` §6 |
| 4. 不完整实现和规避测试的方案不能通过；满足需求的不同正确实现都能通过 | 反作弊设计见 `verifier/DESIGN.md` §4：随机配置/数据、独立 oracle 逐步对账、并发、重启持久化、存量迁移、真实浏览器交互；实跑对照：`starter` 失败、`negative/empty` 失败、`negative/partial`（后端大部分完成但硬编码策略、FIFO 队列、无幂等、v1 页面）失败；`alternate`（不同内部实现）全量通过 |
| 5. 附来源与授权说明 | [`SOURCE_AND_LICENSE.md`](SOURCE_AND_LICENSE.md)：原创设计与实现、全部合成数据、无真实数据/凭证/隐私、无第三方素材、依赖许可证清单、MIT 授权且覆盖 AI 训练与评测及改写加工；[`LICENSE`](LICENSE)；`evidence/env.txt` 记录快照指纹 |

## 4. 为什么难（难度设计）

不是“实现一个 CRUD 页面”，而是**规则交互 + 跨轮覆盖 + 跨层一致性 + 非功能约束**同时成立：

1. **三轮覆盖**：R2/R3 明确推翻/修正 R1 与 v1 多条规则（逾期拦截取消、闭馆顺延、等级优先、续借原因优先级、罚款口径、幂等与并发）。只按 R1 或 v1 直觉写会大面积失败；需要读懂“较晚轮次为准”。
2. **日期边界**：到期日/续借/取书截止都要 `roll(闭馆日/节假日)`；过期判定 `today > deadline`（截止日当天有效）；过期顺位递补的 `ready_on` 用处理当天；迁移只顺延一次且已归还不动。
3. **队列语义**：`waiting` 动态按（等级, 创建先后）重排；`ready` 不重排；多个 `ready` 与多副本并存；分配触发点有 4 类（归还、新增副本、取消 ready、过期）；`ready` 预约占用副本对直接借阅不可见。
4. **续借原因优先级**：`OVERDUE > HOLD_QUEUED > MAX_RENEWALS`；`ready` 不阻止续借；已归还是 `LOAN_NOT_ACTIVE` 而非原因码；罚款拦截不阻止续借。
5. **罚款口径**：`min(cap, max(0, 逾期天数 − grace) × 每日)`；`fine_cents`（已核定）与 `accrued_fine_cents`（预计）区分；只有已核定的未缴罚款拦截，逾期未还本身不拦截；阈值取 `≥` 且 `> 0`。
6. **幂等与并发**：`(method, path, key)` 作用域、2xx 才缓存、失败不缓存、JSON 语义同 body、重启持久化、重放先于业务校验；并发下 12 借 1 册只 1 成功、8 预约只 1 条、8 取书只 1 次、8 归还只 1 笔罚单、取消/取书互斥、补副本不重复分配，且不得 5xx。
7. **存量迁移**：v1 快照升级后记录不丢、active 到期日顺延一次、已归还到期日与罚款不动、迁移后新功能可用。
8. **页面与接口联动**：`data-testid` 与规范文案严格对应；切换读者/操作成功后自动刷新；预约按钮 4 类禁用原因、续借按钮 3 类原因、罚款缴清后解除拦截、队列 DOM 顺序与待取截止日；真实 Chromium 交互断言。
9. **防硬编码**：verifier 用随机配置（7 个新策略键 + 闭馆星期 + 节假日）与随机实体/操作序列，独立 oracle 逐步对账；只写默认值、只做固定样例、删改自己的 tests 都无效。

**轻量模型**通常在“三轮覆盖 + 优先级 + 迁移 + 幂等/并发 + 页面联动”上只完成一部分；**强模型**即使理解规则，也常在以下边界失手：`ready` 与 `waiting` 对续借/分配的区别、`today > deadline` 与截止日当天、罚款 `grace` 与 `cap` 组合、幂等失败不缓存与重启持久化、并发互斥、迁移只顺延一次且已归还不动、页面刷新后的按钮/原因状态。这就是“强模型通过率不高、轻量模型通过率很低”的来源。

## 5. 运行与复跑

```bash
# 1) 初始 workspace（v1）可独立启动
cd starter && pip install -r requirements.txt -r requirements-dev.txt && python run.py --port 8000
python -m pytest -q                       # v1 既有回归：10 passed

# 2) 参考解可独立启动
cd ../solution && python run.py --port 8000
python -m pytest -q                       # 参考解自检：17 passed

# 3) 独立 verifier（在仓库根目录；需 fastapi/uvicorn/pytest/httpx/playwright+chromium）
python verifier/run_verifier.py --target solution --out evidence/tests.txt --screenshots evidence/ui
python verifier/run_verifier.py --target starter --out evidence/starter-fail.txt
python verifier/run_verifier.py --target negative/empty --out evidence/empty-fail.txt
python verifier/run_verifier.py --target negative/partial --out evidence/partial-fail.txt
python verifier/run_verifier.py --target alternate --out evidence/alternate-pass.txt --screenshots evidence/ui-alt

# 4) 一键复跑全部证据（约 15–20 分钟）
python scripts/run_evidence.py
```

## 6. 实跑证据（原始输出在 `evidence/`）

| 候选 | 说明 | verifier 结果 | 原始输出 |
| --- | --- | --- | --- |
| `solution` | 参考解（完成全部三轮需求） | **80 passed**，exit 0（269.91s） | [`evidence/tests.txt`](evidence/tests.txt)、截图 `evidence/ui/`（10 张） |
| `alternate` | 不同内部实现（模板字符串前端+事件委托、Python 侧排序、`idem_log` 幂等表、额外响应字段；后端规则主干复用参考解） | **80 passed**，exit 0（255.64s） | [`evidence/alternate-pass.txt`](evidence/alternate-pass.txt)、截图 `evidence/ui-alt/`（10 张） |
| `starter` | 初始 workspace（v1，未改造） | **71 failed, 6 passed, 3 errors**，exit 1（179.34s） | [`evidence/starter-fail.txt`](evidence/starter-fail.txt) |
| `negative/empty` | 空提交（无 `run.py`） | **候选目录不可用**，exit 1 | [`evidence/empty-fail.txt`](evidence/empty-fail.txt) |
| `negative/partial` | 后端大部分完成，但策略硬编码、FIFO 队列、无幂等、页面仍是 v1 | **44 failed, 36 passed**，exit 1（244.35s） | [`evidence/partial-fail.txt`](evidence/partial-fail.txt) |

> 逐项通过/失败数与失败分类、用例清单、性能基线与复核结论见 [`evidence/summary.md`](evidence/summary.md)、[`evidence/scale-bench.txt`](evidence/scale-bench.txt)、[`evidence/review-independent.md`](evidence/review-independent.md) 与 [`verifier/DESIGN.md`](verifier/DESIGN.md)；合规自检见 [`evidence/delivery-check.txt`](evidence/delivery-check.txt)。

### 干净机器从零复现

```bash
# 0) 依赖（Python 3.11+；Linux/macOS 把 python 换成 python3 即可）
#    本机实测锁定版本：fastapi==0.141.1 starlette==1.6.0 pydantic==2.13.5 uvicorn==0.34.0
#                    pytest==9.2.0 httpx==0.28.1 playwright==1.62.0 + chromium-1234
python -m pip install "fastapi==0.141.1" "uvicorn==0.34.0" "pytest==9.2.0" "httpx==0.28.1" "playwright==1.62.0"
python -m playwright install chromium          # 仅 UI 检查需要；Linux 无桌面环境可加 --with-deps

# 1) 初始 workspace 与参考解自检
cd starter && python -m pytest -q && cd ..      # 10 passed
cd solution && python -m pytest -q && cd ..     # 17 passed

# 2) 参考解独立启动（另开终端；预期 /api/health 返回 today=2026-12-14、is_open_day=true）
LIB_TODAY=2026-12-14 python starter/run.py --port 8000
# 浏览器打开 http://127.0.0.1:8000；或 curl http://127.0.0.1:8000/api/health

# 3) 独立 verifier（约 4.5 分钟；无网亦可运行，不访问外网）
python verifier/run_verifier.py --target solution --out evidence/tests.txt --screenshots evidence/ui

# 4) 合规自检（授权/隐私/快照/用例数/证据计数）
python scripts/check_delivery.py
```

本题不依赖 Docker/数据库服务/Redis/外网；若需容器化，只需在任意 Python 3.11+ 镜像中执行上述 0–3 步（未随包提供未经验证的 Dockerfile）。

**稳定性与可复现记录**：同一环境下 `solution` 两轮全量实跑均全过（旧版 77 项与最终 80 项）、`alternate` 80 passed、`partial`/`starter` 失败结果稳定；`starter/data/library.db` 与 `verifier/fixtures/library-v1.db` 的 sha256 均为 `2da5bc36…`，`seed.py` 重建后哈希一致（`evidence/env.txt`、`evidence/delivery-check.txt`）；性能基线的机器规格、预热 2 次 + 采样 20 次与阈值 1000ms 见 `evidence/scale-bench.txt`。逐条证据文件索引：`evidence/tests.txt`（参考解）、`evidence/alternate-pass.txt`（不同实现）、`evidence/starter-fail.txt`、`evidence/empty-fail.txt`、`evidence/partial-fail.txt`、`evidence/summary.md`（失败分类与行号）。

## 7. 来源与授权

- 题目、初始 workspace、参考解、verifier 均为交付方原创；读者/书目/作者/借阅记录全部为虚构合成数据，不含真实生产数据、有效凭证、个人隐私或第三方素材。
- 依赖（FastAPI/Starlette/Pydantic/Uvicorn/pytest/httpx/Playwright）仅作运行与测试环境，许可证清单见 `SOURCE_AND_LICENSE.md`。
- 交付物按 **MIT License** 授权，覆盖 AI 模型训练与评测，允许改写加工与再分发（保留版权与许可声明）。

## 8. 已知边界

见 `verifier/DESIGN.md` §7：无鉴权/多租户/部署/多浏览器；性能为宽松冒烟阈值；仅单进程 Uvicorn；页面不做像素级与 a11y 断言；时区/DST 不测（业务日期由 `LIB_TODAY` 指定）；将 `Book`/`Loan`/`Hold` 的额外字段、错误 `message` 措辞、内部表结构与前端实现方式留给实现者自由选择。
