# 任务：青禾社区图书馆借阅系统 v2（预约排队 · 续借 · 逾期罚款 · 闭馆日顺延）

> 软件形态：Web 全栈应用（REST API + 同源托管浏览器单页界面）
> 语言 / 技术栈：Python 3.11+（FastAPI + Uvicorn + SQLite；前端原生 HTML/CSS/JS，无构建步骤）
> 应用领域：文化教育 / 社区图书馆流通管理
> 工作区：`starter/` 目录（已上线的 v1 项目）；评测时以该目录为候选解，独立 verifier 不在工作区内。
> 难度定位：强模型通过率不高、轻量模型通过率很低。难点不在代码量，而在三轮反馈叠加后的规则一致性、日期与队列的边界语义、并发/幂等/存量迁移，以及 API 与页面的联动。

---

## 0. 阅读顺序与冲突处理

1. 先读本文件第 1 节，了解 v1 现状和运行方式。
2. 本需求分 **三轮** 给出：**R1 初始需求**、**R2 试运行反馈**、**R3 上线前反馈**。三轮合并为最终需求。
3. **冲突时以较晚轮次为准**（R3 > R2 > R1 > v1）；晚轮次没有提到的 v1 行为必须保留。
4. 第 2 节把最终业务口径汇总成清单，第 3、4 节给出接口与页面契约。**实现只要满足最终口径与契约即可**，内部结构、表结构、模块划分不限。
5. 不要修改 `run.py` 的启动方式与 `LIB_CONFIG` / `LIB_DATA_DIR` / `LIB_TODAY` 三个环境变量的语义；不要删除既有数据。

---

## 1. 背景与初始 workspace

### 1.1 现状（v1，已上线）

青禾社区图书馆用一个内部工具管理日常借阅：读者与馆藏管理、借出/归还、按读者类型限制借阅数量，以及一个浏览器操作界面。全部数据在一个 SQLite 库 `data/library.db` 中，仓库自带一份业务快照（8 位读者、6 个题名、11 个副本、8 条借阅，均为虚构示例）。

v1 已有接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 服务状态、业务日期、今日是否开馆 |
| GET | `/api/members` | 读者列表 |
| POST | `/api/admin/members` | 新建读者 `{card_no, name, tier}` |
| GET | `/api/books?q=&available=` | 馆藏列表（书名/作者/ISBN 子串搜索；是否可借筛选） |
| GET | `/api/books/{id}` | 单个题名 |
| POST | `/api/admin/books` | 新建题名 `{isbn, title, author, category, copies}` |
| POST | `/api/admin/books/{id}/copies` | 新增副本 `{barcode}` |
| GET | `/api/members/{id}/loans?status=` | 某读者的借阅（`all` / `active` / `returned`） |
| POST | `/api/loans` | 借阅 `{member_id, book_id}`，从在架副本中分配 |
| POST | `/api/loans/{id}/return` | 归还 |

v1 已有规则（未被后续轮次覆盖的继续有效）：

- 借阅上限按读者类型：学生 5 本、教师 8 本、访客 2 本（`config/library.json` 的 `tier_limits`）。
- 同一读者对同一题名未归还前不能重复借阅（`ALREADY_BORROWED`）。
- 无在架副本时借阅返回 `NO_AVAILABLE_COPY`。
- 到期日 = 借出日 + `loan_days` 个自然日；v1 尚未按闭馆日顺延。
- 读者数据、书目/副本、借阅记录、错误信封 `{code, message, details?}` 与 422 `VALIDATION_ERROR` 的约定沿用。
- v1 页面：馆藏搜索 + 借阅 + 归还；v2 的页面改动见第 4 节。

### 1.2 运行方式与约束

```bash
pip install -r requirements.txt -r requirements-dev.txt
python run.py --port 8000          # http://127.0.0.1:8000
python -m pytest -q                # 既有回归用例（v1 行为）
```

- 环境变量：`LIB_CONFIG`（配置路径，默认 `config/library.json`）、`LIB_DATA_DIR`（数据目录，库文件为 `<目录>/library.db`，默认 `data/`）、`LIB_TODAY`（业务日期 `YYYY-MM-DD`，未设置时取服务器本地日期）。**所有日期计算必须走业务日期，不能直接取系统当天**，否则无法复现。
- 评测在**离线环境**执行：只保证 Python 3.11+、`fastapi`、`uvicorn`、`pytest`、`httpx`、`playwright`（Chromium）可用；不得新增需要联网安装的第三方依赖，不得依赖外部服务/数据库/Redis/浏览器 CDN。前端资源必须同源托管。
- 必须单进程即可运行（`python run.py --port <port>` 启动一个 Uvicorn 进程），会收到并发 HTTP 请求；不得要求多 worker 或额外进程。
- 评测会把 `starter/` 当作你的工作区，用 `python run.py --port <port>` 启动，并通过 HTTP 与浏览器访问。`verifier/` 不在工作区中，**不要试图修改或绕过评测**；评测数据由 verifier 随机/独立构造，不依赖 `data/library.db` 里的演示记录（存量迁移检查除外）。
- 评测可以替换 `LIB_CONFIG` 指向的配置文件（键名与含义见 1.3），**所有策略数值都必须从配置文件读取，不得写死**。
- `data/library.db` 是现有业务数据快照：可以加表加列、可以在启动时迁移，但不得删除/清空既有读者、书目、副本、借阅记录。`scripts/seed.py` 用来重建演示快照，可保留或扩展。
- 允许改 `tests/` 下的既有用例：与最终规则冲突的旧用例（v1 的“有逾期未还不可再借”用例）应按新规则更新，其余回归用例应继续通过。评测使用自己的回归用例，不读你的 `tests/`。

### 1.3 配置键（`config/library.json`）

v1 已有：`loan_days`、`closed_weekdays`（周一=0 … 周日=6）、`holidays`（`YYYY-MM-DD` 数组）、`tier_limits`。

v2 新增（评测会用不同数值覆盖，必须生效）：

| 键 | 含义 |
| --- | --- |
| `max_renewals` | 单笔借阅最多续借次数 |
| `renew_days` | 每次续借延长的自然日数 |
| `grace_days` | 逾期宽限天数（宽限期内的逾期天数不计费） |
| `fine_per_day_cents` | 超过宽限期后每天的罚款（分） |
| `fine_cap_cents` | 单笔借阅罚款上限（分） |
| `pickup_days` | 待取书副本的保留自然日数 |
| `hold_block_fine_cents` | 未缴罚款拦截阈值（分） |

闭馆日配置 v1 只用于界面提示；R2 起用于日期顺延（见 2.1）。

---

## R1 · 初始需求（v2 第一版设想）

R1 要把线下“预约排队、续借、逾期罚款”搬进系统，并让页面与接口联动：

1. **预约排队**：题名没有可借副本时，读者可以预约；同一读者对同一题名只能有一个有效预约；预约按先后顺序（先到先得）排队；归还副本或管理员新增副本时，副本自动分给队首；被分到副本的预约变成「待取书」，副本为其保留，读者在取书截止日前取书；超过截止日未取则预约失效、副本顺延给下一位；读者可取消预约；排队位置从 1 开始显示。
2. **续借**：借阅可以续借，上限 `max_renewals` 次，每次延长 `renew_days` 天（从当前到期日起算）；已逾期、题名有排队预约、已达上限时不可续借；续借后返回更新后的借阅。
3. **逾期罚款**：归还时核定罚款；有 `grace_days` 天宽限；超过宽限期后按 `fine_per_day_cents` 每天计费，单笔封顶 `fine_cap_cents`；未缴罚款累计；未缴罚款达到 `hold_block_fine_cents` 时禁止借阅、预约与取书；可一次缴清；页面显示在借借阅的预计罚款与未缴合计。
4. **页面联动**：馆藏页增加预约入口与排队人数；「我的借阅」增加续借、罚款、我的预约；新增「预约队列」页供馆员查看排队与待取情况。
5. **日期**：R1 先按自然日计算到期日与取书截止日（不做闭馆顺延）。
6. **保留 v1 规则**：包括“存在逾期未还借阅时不能继续借阅”。

---

## R2 · 试运行反馈（覆盖 R1 冲突项）

试运行两周后，馆方给出以下修改，**与 R1 冲突处以此为准**：

- **C1 闭馆日顺延**：新借阅的到期日 = `roll(借出日 + loan_days)`；续借后的到期日 = `roll(当前到期日 + renew_days)`；待取书截止日 = `roll(到书日 + pickup_days)`。`roll(d)` 表示：若 `d` 是闭馆日（`closed_weekdays` 中的星期几，或 `holidays` 中的日期），则逐日 +1，直到落在开馆日。**存量未还借阅**在升级时按同一规则顺延一次（只顺延已算出的 `due_on`，不按当前 `loan_days` 重算基础日期）；**已归还**的存量借阅不改到期日、不补记罚款。闭馆日只影响日期计算，不禁止接口调用。
- **C2 队列优先级**：排队顺序不再先到先得，改为**会员等级优先**：教师 > 学生 > 访客；同级按预约创建先后（id 升序）。该规则对**全部 waiting 预约动态生效**（包括此前已排队的），每次分配都按最新顺序取队首；已 `ready` 的预约不重排。
- **C3 取消逾期拦截**：取消 R1/v1 的“有逾期未还借阅不能继续借阅”。改为只按未缴罚款拦截：未缴罚款 `≥ hold_block_fine_cents`（且大于 0）时，禁止借阅、预约、取书；低于阈值不拦截，逾期未还本身不再阻止借阅。
- **C4 续借限制调整**：只有题名存在 **`waiting`** 预约时不可续借；存在 `ready` 预约不阻止续借。不可续借原因优先级：`OVERDUE`（已逾期）> `HOLD_QUEUED`（有排队预约）> `MAX_RENEWALS`（已达续借上限）。
- **C5 罚款口径**：罚款 = `min(fine_cap_cents, max(0, 逾期天数 − grace_days) × fine_per_day_cents)`；`逾期天数 = 归还日 − 到期日`（同日或提前归还为 0）。宽限期内的逾期天数不计费。
- **C6 新增副本即时分配**：管理员新增副本时，若该题名存在 `waiting` 预约，副本**立即**分给队首（不进入可借池）；否则进入可借池。
- **C7 借阅上限与预约**：保持 v1 的分层借阅上限；**预约时不检查借阅上限**，取书时才检查；预约与取书都要检查罚款拦截。
- **C8 存量数据**：v1 的读者、书目、副本、借阅一条不能少；升级可加表加列，不得删数据或重建库。升级后既有读者仍能正常借阅、归还、续借、预约。

---

## R3 · 上线前反馈（覆盖前两轮冲突项）

- **D1 幂等**：网络重试可能重复提交，所有读者写操作必须支持 `Idempotency-Key` 请求头：
  - 适用范围：`POST /api/loans`、`POST /api/loans/{id}/return`、`POST /api/loans/{id}/renew`、`POST /api/holds`、`POST /api/holds/{id}/cancel`、`POST /api/holds/{id}/fulfill`、`POST /api/members/{id}/fines/pay`。
  - 作用域：`(HTTP 方法, 请求路径, key)`。首次**成功**（2xx）时，记录状态码与响应体；同一作用域内相同 key 且请求体相同（按 JSON 语义比较，键顺序无关）的重放，直接返回首次的状态码与响应体，不产生第二次副作用。
  - 同一作用域、相同 key 但请求体不同 → `409 IDEMPOTENCY_KEY_REUSED`。
  - **失败响应（4xx/5xx）不缓存**：同一 key 重试时按当前状态重新执行。
  - 幂等记录必须持久化（服务重启后重放仍生效）。
  - key 格式：`[A-Za-z0-9._-]{1,64}`；请求头存在但格式非法（含空串）→ `422 VALIDATION_ERROR`，不执行动作。不带该请求头则按普通请求处理。管理端接口不要求幂等。
- **D2 并发**：同一副本被并发借阅时只能有一个成功，其余 `409`，**不得出现 5xx、不得超借/重复借出**；同一读者并发提交同一题名的预约只能成功一条；同一预约被并发取书只能成功一次；归还/取消/过期与取书交错时，副本与预约状态必须自洽（一份副本最多被一个有效借阅或一个 ready 预约占用）。评测会并发发请求验证。
- **D3 规模与响应**：在 1,500 个题名（每題 2 个副本）、300 位读者、约 200 条借阅、约 150 条预约的规模下，`GET /api/books` 与 `GET /api/holds/queue` 各自连续 20 次请求的 P95 均不超过 1000 ms，且返回的数量/顺序仍正确。评测数据由接口批量创建。
- **D4 界面状态**：审批/归还/续借/取书/缴罚款等操作成功后，页面自动刷新到最新状态（保持当前选中读者与当前标签页），不依赖手动刷新；失败时在 `[data-testid="toast"]` 给出非空错误提示；续借、预约、取书不可用时要展示 4.2 规定的原因文案，操作恢复可用后原因文案应消失/变为可续借。

---

## 2. 最终业务口径（R1 + R2 + R3 合并后的唯一口径）

> 实现以本节为准；第 3、4 节是接口与页面契约。若本节与 R1/R2/R3 叙述有出入，以更晚轮次与本节的明确表述为准。

### 2.1 日期与闭馆日

- 业务日期 `today` 来自 `LIB_TODAY`（未设置时取服务器本地日期）。
- 闭馆日 = 星期几在 `closed_weekdays` 中，或 `YYYY-MM-DD` 在 `holidays` 中。
- `roll(d)`：`d` 是闭馆日就 +1 天，直到开馆日；开馆日返回自身。
- 借阅到期日：`due_on = roll(borrowed_on + loan_days)`。
- 续借到期日：`due_on = roll(当前 due_on + renew_days)`。
- 到书日 `ready_on`：副本被分配给该预约时的**业务日期**；取书截止日 `pickup_deadline = roll(ready_on + pickup_days)`。
- 过期判定：`today > pickup_deadline` 即过期（`today == pickup_deadline` 仍可取书）。
- 惰性过期：**每个业务请求（含 GET）在处理前先处理所有过期待取书预约**；`expired_on` 记为处理当天的业务日期；过期后副本按队列顺序递给下一位 `waiting`（`ready_on` 记为当天，截止日 = `roll(当天 + pickup_days)`）；若无人排队，副本回到可借池。可连续传递（例如一次请求里处理多个过期/连锁过期）。
- 闭馆日仅用于日期计算，接口在任何日期（含闭馆日）都可调用。

### 2.2 借阅

- 一次借阅分配 1 个“可借副本”。**可借副本** = `copies.status = 'available'` 且**未被任何 `ready` 预约保留**的副本；`ready` 预约占用的副本对直接借阅不可见。
- 借阅失败按以下顺序返回错误码（多处同时不满足时，返回最靠前的）：
  1. `404 MEMBER_NOT_FOUND` / `404 BOOK_NOT_FOUND`
  2. `409 ALREADY_BORROWED`（该读者对该题名已有未归还借阅）
  3. `409 ACTIVE_HOLD_EXISTS`（该读者对该题名有 `waiting` 或 `ready` 预约；有预约必须走取书）
  4. `409 FINES_BLOCKED`（未缴罚款拦截）
  5. `409 BORROW_LIMIT_REACHED`（在借数 ≥ `tier_limits[tier]`；只数 `active` 借阅）
  6. `409 NO_AVAILABLE_COPY`
- 到期日按 2.1；响应返回 `Loan`（见 3.2）。借出后副本状态为借出，不再可借/可预约。

### 2.3 预约与队列

- 预约对象是**题名**。同一读者对同一题名最多一个 `waiting` 或 `ready` 预约；一个题名可有多个读者排队。
- 创建预约失败顺序：
  1. `404 MEMBER_NOT_FOUND` / `404 BOOK_NOT_FOUND`
  2. `409 ALREADY_BORROWED`
  3. `409 ACTIVE_HOLD_EXISTS`
  4. `409 HOLD_NOT_ALLOWED_AVAILABLE`（该题名当前存在可借副本；可借副本的定义见 2.2）
  5. `409 FINES_BLOCKED`
  - 预约**不检查**借阅上限。
- 队列顺序（`waiting`）：先按会员等级 `teacher > student > visitor`，同级按预约 `id` 升序。`position` 为 1 起的序号；**每次查询/每次操作都按当前全部 waiting 计算**（新来的教师会排到学生前面，原有 waiting 的位置随之变化）。
- 副本释放触发分配的场景：归还借阅、管理员新增副本、取消 `ready` 预约、`ready` 预约过期。分配时取该题名 `waiting` 队列的队首：预约变 `ready`，`copy_id` 指向该副本，`ready_on = 当天`，`pickup_deadline = roll(当天 + pickup_days)`，副本不再可借；若没有 waiting，副本留在可借池。
- 取消预约：`waiting` 或 `ready` 均可取消（`cancelled_on = 当天`）；取消 `ready` 预约时释放其副本，并按上一条规则分配给下一位 waiting。其它状态取消 → `409 HOLD_NOT_ACTIVE`。
- 取书 `POST /api/holds/{id}/fulfill`：仅 `ready` 可操作，否则 `409 HOLD_NOT_READY`；检查顺序：`HOLD_NOT_READY` → `FINES_BLOCKED` → `BORROW_LIMIT_REACHED` → `ALREADY_BORROWED`。成功后：该预约 `fulfilled`（`fulfilled_on = 当天`），其保留副本转借出，生成借阅（`borrowed_on = 当天`，`due_on = roll(当天 + loan_days)`，`renew_count = 0`），返回 `Loan`（201）。
- 同一读者对同一题名：有 `waiting`/`ready` 预约时不能直接借阅（`ACTIVE_HOLD_EXISTS`）；有未归还借阅时不能预约（`ALREADY_BORROWED`）。

### 2.4 续借

- 仅 `active` 借阅可续借；已归还 → `409 LOAN_NOT_ACTIVE`。
- 不可续借原因（优先级从高到低）：
  1. `OVERDUE`：`today > due_on`；
  2. `HOLD_QUEUED`：该题名存在**至少一条 `waiting` 预约**（`ready` 预约不算）；
  3. `MAX_RENEWALS`：`renew_count ≥ max_renewals`。
- 不可续借时返回 `409 RENEW_BLOCKED`，`details.reason` 为上述原因码之一。
- 可续借时：`renew_count += 1`，`due_on = roll(原 due_on + renew_days)`，返回更新后的 `Loan`。
- `Loan` 对象始终带 `renewable`（bool）与 `renew_block_reason`（可续借为 `null`；否则为 `OVERDUE` / `HOLD_QUEUED` / `MAX_RENEWALS`；已归还为 `LOAN_RETURNED`）。
- 未缴罚款不阻止续借。

### 2.5 归还与罚款

- 归还：仅 `active` 可归还；已归还 → `409 LOAN_NOT_ACTIVE`。
- 归还时按归还日核定罚款：`overdue_days = max(0, (归还日 − due_on).days)`；`fine = min(fine_cap_cents, max(0, overdue_days − grace_days) × fine_per_day_cents)`。`fine = 0` 不产生罚单；`fine > 0` 生成一条罚单（`assessed_on = 归还日`，未缴）。
- 归还后：`returned_on = 归还日`，副本空出并按 2.3 分配（若有 waiting 预约，会立即变成 `ready`）。
- 罚单与未缴合计：`未缴合计 = Σ 未缴罚单金额`。`未缴合计 ≥ hold_block_fine_cents`（且 > 0）时：借阅、预约、取书均返回 `409 FINES_BLOCKED`；续借与归还、取消预约不受罚款影响。
- 缴清：`POST /api/members/{id}/fines/pay` 一次缴清该读者全部未缴罚单（`paid_on = 当天`）；没有未缴罚单 → `409 NO_OUTSTANDING_FINES`。返回 `{member_id, paid_cents, outstanding_cents: 0, paid_on}`。
- `Loan` 中的罚款字段：
  - `fine_cents`：已核定罚款。`active` 恒为 0；`returned` 为归还时核定的金额（0 表示无罚款）。
  - `accrued_fine_cents`：`active` 时 = 按今天归还预计产生的罚款；`returned` 时 = `fine_cents`。
- 逾期未还本身不再阻止借阅/预约/取书（R2-C3）；只按未缴罚款拦截。

### 2.6 幂等（D1）

- 见 R3-D1。要点：作用域 `(method, path, key)`；2xx 才缓存；重放返回原状态码与响应体；同 key 不同请求体（同作用域）→ `409 IDEMPOTENCY_KEY_REUSED`；非法 key → `422 VALIDATION_ERROR`；记录落库、重启后仍生效；失败不缓存；键顺序不同但 JSON 语义相同的请求体视为同一请求体。
- 重放发生在业务校验之前：即使当前状态已经变化（例如借阅已归还），重放仍返回首次成功的响应，不报业务错误。
- 同 key 不同请求体判断也先于业务校验：只要与首次同作用域记录的请求体不同，就返回 `409 IDEMPOTENCY_KEY_REUSED`。

### 2.7 并发与规模（D2/D3）

- 并发语义见 R3-D2。实现可自行选择锁/事务/重试方案，但结果必须满足：不超借、不重复预约、不重复取书、无 5xx、不出现一份副本同时被两个有效借阅或两个 ready 预约占用。
- 规模与 P95 见 R3-D3；不得因慢查询超时或返回错误。

### 2.8 存量迁移（R2-C1/C8）

- 启动时若打开的是 v1 结构的库：自动迁移（幂等，可重复启动）。
  - 保留全部既有 `members` / `books` / `copies` / `loans` 记录；
  - 为借阅补 `renew_count = 0`；
  - 新增预约、罚款、幂等所需表；
  - 对 `returned_on IS NULL` 的既有借阅：`due_on = roll(原 due_on)`（只顺延，不按当前 `loan_days` 重算）；已归还借阅的 `due_on` 保持不变，不补记罚款；
  - 该顺延只执行一次：迁移完成后再启动、或之后配置变化，不应再次改动既有到期日。
- 迁移后既有读者/书目/副本/借阅的查询、借阅、归还、续借、预约、罚款都按 v2 规则工作。评测会拿一份 v1 数据快照 + 指定的配置启动你的应用来检查迁移结果。

---

## 3. 接口契约（最终）

所有接口无鉴权。请求/响应均为 JSON（UTF-8）。**响应可以包含本文档未列出的额外字段**；但本文档列出的字段必须存在且含义一致。列表接口返回 `{"items": [...]}`，除非另有说明。

错误响应统一：`HTTP 4xx/5xx` + `{"code": "大写错误码", "message": "可读说明", "details": {...}}`（`details` 可省略；`RENEW_BLOCKED` 必须含 `details.reason`）。参数校验失败（缺字段、类型错、非法枚举、非法 `Idempotency-Key` 等）→ `422 VALIDATION_ERROR`。

### 3.1 读者与书目

| 方法 | 路径 | 请求 | 成功 | 失败 |
| --- | --- | --- | --- | --- |
| GET | `/api/members` | — | 200 `{items: Member[]}`，id 升序 | — |
| POST | `/api/admin/members` | `{card_no, name, tier}` | 201 `Member` | 409 `CARD_NO_EXISTS`；422 `VALIDATION_ERROR` |
| GET | `/api/books` | `?q=&available=true\|false` | 200 `{items: Book[]}`，id 升序 | — |
| GET | `/api/books/{id}` | — | 200 `Book` | 404 `BOOK_NOT_FOUND` |
| POST | `/api/admin/books` | `{isbn, title, author, category, copies}`（`copies` 0–50，默认 1） | 201 `Book` | 409 `ISBN_EXISTS`；422 `VALIDATION_ERROR` |
| POST | `/api/admin/books/{id}/copies` | `{barcode}` | 201 `CopyAdded` | 404 `BOOK_NOT_FOUND`；409 `BARCODE_EXISTS`；422 `VALIDATION_ERROR` |
| GET | `/api/health` | — | 200 `{status: "ok", today: "YYYY-MM-DD", is_open_day: bool}` | — |

字段：

- `Member`：`{id, card_no, name, tier}`；`tier ∈ student|teacher|visitor`。
- `Book`：`{id, isbn, title, author, category, total_copies, available_copies, reserved_copies, waiting_holds}`。
  - `available_copies`：可借副本数（不含被 `ready` 预约保留的副本）；`reserved_copies`：当前 `ready` 预约数（即被保留的副本数）；`waiting_holds`：当前 `waiting` 预约数。
- `CopyAdded`：`{id, book_id, barcode, status, assigned_hold_id}`；`status` 为 `"reserved"`（立即分给了队首 waiting 预约）或 `"available"`；`assigned_hold_id` 为分到的预约 id 或 `null`。
- `q`：对 `title` / `author` / `isbn` 做大小写不敏感子串匹配；`available=true` 仅返回 `available_copies > 0`，`available=false` 仅返回 `available_copies == 0`。

### 3.2 借阅

| 方法 | 路径 | 请求 | 成功 | 失败 |
| --- | --- | --- | --- | --- |
| GET | `/api/members/{id}/loans` | `?status=all\|active\|returned`（默认 `all`） | 200 `{items: Loan[]}`，id 升序 | 404 `MEMBER_NOT_FOUND`；422 非法 status |
| POST | `/api/loans` | `{member_id, book_id}`（可带幂等键） | 201 `Loan` | 见 2.2；404/409/422 |
| POST | `/api/loans/{id}/return` | 无 body（可带幂等键） | 200 `Loan` | 404 `LOAN_NOT_FOUND`；409 `LOAN_NOT_ACTIVE` |
| POST | `/api/loans/{id}/renew` | 无 body（可带幂等键） | 200 `Loan` | 404 `LOAN_NOT_FOUND`；409 `LOAN_NOT_ACTIVE`；409 `RENEW_BLOCKED`（`details.reason`） |

`Loan`：

```json
{
  "id": 1, "copy_id": 3, "book_id": 2, "book_title": "雾港手记",
  "member_id": 5, "member_name": "林小满",
  "borrowed_on": "2026-12-14", "due_on": "2026-12-28", "returned_on": null,
  "status": "active",
  "renew_count": 0,
  "fine_cents": 0, "accrued_fine_cents": 0,
  "renewable": true, "renew_block_reason": null
}
```

- `status ∈ active|returned`；日期均为 `YYYY-MM-DD` 或 `null`。
- `renewable`、`renew_block_reason`、`fine_cents`、`accrued_fine_cents` 语义见 2.4 / 2.5。

### 3.3 预约与队列

| 方法 | 路径 | 请求 | 成功 | 失败 |
| --- | --- | --- | --- | --- |
| POST | `/api/holds` | `{member_id, book_id}`（可带幂等键） | 201 `Hold` | 见 2.3；404/409/422 |
| GET | `/api/members/{id}/holds` | — | 200 `{items: Hold[]}`，id 升序 | 404 `MEMBER_NOT_FOUND` |
| POST | `/api/holds/{id}/cancel` | 无 body（可带幂等键） | 200 `Hold` | 404 `HOLD_NOT_FOUND`；409 `HOLD_NOT_ACTIVE` |
| POST | `/api/holds/{id}/fulfill` | 无 body（可带幂等键） | 201 `Loan` | 404 `HOLD_NOT_FOUND`；409 `HOLD_NOT_READY`；409 `FINES_BLOCKED`；409 `BORROW_LIMIT_REACHED`；409 `ALREADY_BORROWED` |
| GET | `/api/holds/queue` | — | 200 `{items: QueueGroup[]}` | — |

`Hold`：

```json
{
  "id": 7, "book_id": 2, "book_title": "星轨下的邮差",
  "member_id": 5, "member_name": "林小满", "tier": "student",
  "status": "waiting",
  "created_on": "2026-12-14",
  "ready_on": null, "pickup_deadline": null,
  "fulfilled_on": null, "cancelled_on": null, "expired_on": null,
  "position": 1
}
```

- `status ∈ waiting|ready|fulfilled|cancelled|expired`。
- `position`：仅 `waiting` 时为 1 起的队列位置；其它状态为 `null`。
- `QueueGroup`：`{book_id, title, waiting: Hold[], ready: Hold[]}`。
  - 只包含当前有 `waiting` 或 `ready` 预约的题名，按 `book_id` 升序；
  - `waiting` 按 2.3 的队列顺序排列，`position` 依次为 1..n；
  - `ready` 按 `pickup_deadline` 升序、`id` 升序；
  - `waiting` / `ready` 中的 `Hold` 同样带 `member_name`、`tier`、`book_title`。

### 3.4 罚款

| 方法 | 路径 | 请求 | 成功 | 失败 |
| --- | --- | --- | --- | --- |
| GET | `/api/members/{id}/fines` | — | 200 `FinesSummary` | 404 `MEMBER_NOT_FOUND` |
| POST | `/api/members/{id}/fines/pay` | 无 body（可带幂等键） | 200 `{member_id, paid_cents, outstanding_cents, paid_on}` | 404 `MEMBER_NOT_FOUND`；409 `NO_OUTSTANDING_FINES` |

`FinesSummary`：`{member_id, outstanding_cents, blocked, items: [{id, loan_id, book_id, book_title, amount_cents, assessed_on, paid_on}]}`；`items` 按 `id` 升序；`blocked = (outstanding_cents > 0 且 outstanding_cents ≥ hold_block_fine_cents)`；`paid_on` 未缴为 `null`。

### 3.5 幂等键

- 请求头：`Idempotency-Key`（HTTP 头大小写不敏感）。
- 适用接口见 2.6；不带该头时按普通请求处理。
- 首次成功响应的状态码与完整 JSON 响应体会被保存；重放返回**相同状态码**与**等价响应体**（保存时的响应体原样返回，例如 `position` 也按保存时）。

---

## 4. 页面契约

页面：`GET /` 返回单页应用；前端资源由同源 `/static/*` 提供；不得依赖外网 CDN。页面初始加载时通过接口读取当前读者（`GET /api/members`）、馆藏、当前读者的借阅/预约/罚款与队列。切换读者或操作成功后要重新拉取相关数据并刷新界面。

### 4.1 布局与导航

- 顶部：`[data-testid="today"]`（文本 `今日 YYYY-MM-DD`）、`[data-testid="open-status"]`（`今日开馆` / `今日闭馆`）、`[data-testid="member-select"]`（`<select>`，`option` 的 `value` 为读者 id，文本包含读者姓名）。
- 三个标签按钮：`[data-testid="tab-catalog"]`「馆藏」、`[data-testid="tab-my"]`「我的借阅」、`[data-testid="tab-queue"]`「预约队列」。点击后显示对应面板（其它面板可隐藏或移除）。切换读者后保持当前标签页。
- `[data-testid="toast"]`：操作失败时必须显示非空文本（可见）；成功时可选。文案内容不限。

### 4.2 馆藏页（`tab-catalog`）

- 搜索框 `[data-testid="catalog-search"]`：输入即按 `q` 重新查询馆藏（无需回车）。
- 列表 `[data-testid="catalog-list"]`；每题名一张卡片 `[data-testid="book-card-{bookId}"]`，卡片内：
  - `[data-testid="book-title-{bookId}"]`：书名；
  - `[data-testid="book-available-{bookId}"]`：文本 `可借 {available_copies} / {total_copies}`；
  - `[data-testid="book-reserved-{bookId}"]`：文本 `待取 {reserved_copies}`；
  - `[data-testid="book-waiting-{bookId}"]`：文本 `排队 {waiting_holds} 人`；
  - `[data-testid="borrow-button-{bookId}"]`：**仅**在 `available_copies == 0` 时 disabled；`[data-testid="borrow-reason-{bookId}"]` 在禁用时显示 `暂无可借副本`，可借时为空。其它拦截（罚款达到上限、借阅上限、已有预约/借阅等）**不**禁用借阅按钮：点击后由接口返回错误并在 `[data-testid="toast"]` 给出非空提示（页面数据不变）；
  - `[data-testid="hold-button-{bookId}"]`：预约按钮，禁用规则与 `[data-testid="hold-reason-{bookId}"]` 文案如下（优先级从上到下；可用时按钮 enabled 且 reason 为空）：
    1. 当前读者对该题名有未归还借阅 → 禁用，`已借阅该书`
    2. 当前读者对该题名有 `waiting`/`ready` 预约 → 禁用，`已有有效预约`
    3. `available_copies > 0` → 禁用，`可借副本在架，无需预约`
    4. 当前读者被罚款拦截（`FinesSummary.blocked` 为真）→ 禁用，`未缴罚款达到上限`
    5. 否则可预约：按钮 enabled，reason 为空。
- 无匹配结果时显示 `[data-testid="catalog-empty"]`（非空文本）。
- 点击借阅/预约成功后：列表、当前读者的借阅/预约/罚款、队列状态自动刷新；失败时 toast 非空。

### 4.3 我的借阅页（`tab-my`）

**借阅列表** `[data-testid="my-loans"]`：每条借阅一行 `[data-testid="loan-row-{loanId}"]`（含已归还记录；顺序不限），行内：

- `[data-testid="loan-book-title-{loanId}"]`：书名；
- `[data-testid="loan-due-{loanId}"]`：`到期 {due_on}`；
- `[data-testid="loan-status-{loanId}"]`：`借阅中`（active 未逾期）/ `已逾期`（active 且 `today > due_on`）/ `已归还`；
- `[data-testid="loan-fine-{loanId}"]`：active 且预计罚款 > 0 → `预计罚款 ¥x.xx`；active 且无预计罚款 → `无罚款`；returned 且 `fine_cents > 0` → `罚款 ¥x.xx`；returned 且无罚款 → `无罚款`（金额两位小数，如 `¥5.50`）；
- 仅 active 借阅显示：`[data-testid="renew-button-{loanId}"]`（`renewable=false` 时 disabled）、`[data-testid="renew-reason-{loanId}"]`（可续借 → `可续借`；`OVERDUE` → `已逾期，不可续借`；`HOLD_QUEUED` → `有读者排队，不可续借`；`MAX_RENEWALS` → `已达续借上限`）、`[data-testid="return-button-{loanId}"]`；
- 空列表显示 `[data-testid="my-loans-empty"]`。

**我的预约** `[data-testid="my-holds"]`：每条预约一行 `[data-testid="hold-row-{holdId}"]`（含历史记录；顺序不限），行内：

- `[data-testid="hold-book-title-{holdId}"]`：书名；
- `[data-testid="hold-status-{holdId}"]`：`排队中` / `待取书` / `已取书` / `已取消` / `已过期`；
- `[data-testid="hold-position-{holdId}"]`：`waiting` 时文本 `第 {position} 位`；其它状态为空串；
- `[data-testid="hold-pickup-deadline-{holdId}"]`：`ready` 时文本 `取书截止 {pickup_deadline}`；其它状态为空串；
- `[data-testid="cancel-hold-button-{holdId}"]`：仅 `waiting` / `ready` 显示；
- `[data-testid="fulfill-hold-button-{holdId}"]`：仅 `ready` 显示（文本「取书」）；
- 空列表显示 `[data-testid="my-holds-empty"]`。

**罚款** `[data-testid="fines-panel"]`：

- `[data-testid="fines-total"]`：`未缴罚款 ¥x.xx`（两位小数，如 `未缴罚款 ¥0.00`）；
- `[data-testid="pay-fines-button"]`：未缴为 0 时 disabled；
- `[data-testid="fines-blocked-tip"]`：`blocked` 为真时文本 `未缴罚款已达上限，暂不能借阅、预约或取书`，否则为空串；
- 有罚单时每条 `[data-testid="fine-row-{fineId}"]`（文本含书名/金额/是否已缴即可）；无罚单时 `[data-testid="fines-empty"]`。

### 4.4 预约队列页（`tab-queue`）

- 列表 `[data-testid="queue-list"]`；无任何 waiting/ready 预约时显示 `[data-testid="queue-empty"]`。
- 每个有待取/排队预约的题名一个分组 `[data-testid="queue-book-{bookId}"]`，分组内：
  - `[data-testid="queue-book-title-{bookId}"]`：书名；
  - 先按队列顺序渲染 `waiting`：每行 `[data-testid="queue-row-{holdId}"]`，行内 `[data-testid="queue-position-{holdId}"]` 文本 `第 {position} 位`、`[data-testid="queue-member-{holdId}"]` 文本包含读者姓名；
  - 再渲染 `ready`：每行 `[data-testid="queue-ready-{holdId}"]`，行内 `[data-testid="queue-ready-deadline-{holdId}"]` 文本 `取书截止 {pickup_deadline}`；
  - 同一分组内 `queue-row-*` 在 DOM 中的先后顺序必须等于队列顺序（教师优先、同级先到先得）。

### 4.5 交互行为

- 点击借阅、归还、续借、预约、取消预约、取书、缴清罚款后：对应接口成功后自动刷新页面数据（不整页跳转、不需要手动刷新）；当前选中的读者与标签页保持不变；失败时 toast 显示非空错误信息且页面数据不被错误修改。
- 切换 `[data-testid="member-select"]` 后：我的借阅/我的预约/罚款与馆藏页的预约按钮状态都要按新读者刷新。
- 页面显示的所有日期为 `YYYY-MM-DD`，金额为 `¥x.xx`（两位小数）。

---

## 5. 验收与评分

评测由独立 verifier 完成（不在工作区）。verifier 会：

1. 用临时 `LIB_DATA_DIR` / `LIB_CONFIG` / `LIB_TODAY` 启动候选应用（`python run.py --port <port>`），通过真实 HTTP 与 Playwright（Chromium）访问；
2. 用**随机化的配置数值、随机读者/书目数据、固定种子的随机操作序列**对照独立 oracle 检查正确性（不是只跑固定示例）；
3. 覆盖：v1 回归、日期/闭馆顺延、借阅、预约排队与顺位、续借、罚款、存量 v1 库迁移、幂等（含重启后重放）、并发（不超借/不重复/无 5xx）、规模与 P95、页面与交互（馆藏/我的借阅/预约队列）；
4. 判定：**全部检查项通过才算通过**（`run_verifier.py` 退出码 0）；部分通过会给出得分与失败清单，供分析但不计为通过；
5. 判定不依赖你的内部实现、表结构、类名、函数名或 `tests/` 目录；只看本文档的接口行为、页面 DOM 契约与数据结果。因此，任何满足契约的实现都能通过；硬编码固定数据、只做页面或只做接口、忽略配置、修改/伪造证据、跳过并发与迁移等不完整实现都会在对应检查项失败。

### 5.1 交付物（评测对象）

- 修改后的 `starter/` 工作区（完整可运行；含 `app/`、`run.py`、`config/library.json`、`data/library.db` 保留、`requirements*.txt`、`tests/`、`README.md`）。
- 不需要提交 verifier、方案或报告；评测只看工作区。

### 5.2 建议自检清单

```bash
# 1) 既有回归 + 你补充的用例
python -m pytest -q

# 2) 固定业务日期手工冒烟（另开终端）
LIB_TODAY=2026-12-14 LIB_DATA_DIR=/tmp/lib-demo python run.py --port 8000
# 打开 http://127.0.0.1:8000：馆藏搜索→借阅→我的借阅→归还；借完最后一册→预约→（用另一读者归还）→待取书→取书；逾期→归还→罚款→缴清
```

- 至少手工验证：闭馆日顺延（如 `LIB_TODAY=2026-12-18` 借出，默认配置到期日应为 `2027-01-04`）、队列等级优先、待取书过期顺位、续借原因优先级、罚款封顶与拦截、幂等重放、并发借最后一册、v1 快照升级。
- 提醒：`tests/test_v1.py` 中旧规则用例需按 R2-C3 更新；其余 v1 回归行为（搜索、借还、上限、重复借阅、快照）不能被破坏。
