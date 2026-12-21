# verifier · 青禾社区图书馆 v2 独立评测

本目录是 ClawHunt #8246 交付的**独立 verifier**：不 import 候选应用代码，只通过
`python run.py --port <port>` 启动候选工作区，用真实 HTTP 请求、Playwright（Chromium）浏览器
与 SQLite 持久化重启来验证 `task/TASK.md` 的最终口径。

## 运行

```bash
# 在交付仓库根目录（需 Python 3.11+、fastapi、uvicorn、pytest、httpx、playwright + chromium）
python verifier/run_verifier.py --target solution --out evidence/tests.txt --screenshots evidence/ui
python verifier/run_verifier.py --target starter  --out evidence/starter-fail.txt
python verifier/run_verifier.py --target negative/empty --out evidence/empty-fail.txt
python verifier/run_verifier.py --target negative/partial --out evidence/partial-fail.txt
python verifier/run_verifier.py --target alternate --out evidence/alternate-pass.txt
```

参数：

| 参数 | 说明 |
| --- | --- |
| `--target <dir>` | 候选工作区（必须含 `run.py`；不存在或为空则直接判失败并给出原因） |
| `--out <file>` | 把完整原始输出（含退出码与结论）写入 UTF-8 文件 |
| `--screenshots <dir>` | 保存 UI 关键交互截图（视觉交互证据） |
| `--keyword <expr>` | 只跑匹配的 pytest 用例（调试用；完整判定必须不带此参数） |
| `--timeout <s>` | 整体超时，默认 1200 秒 |

退出码：`0` = 全部检查通过；`1` = 有失败或候选不可用；`2` = 用法错误。

## 目录

```
run_verifier.py        入口：校验候选、起 pytest、收集原始输出、给出结论
verifier_harness.py    起停候选进程（LIB_DATA_DIR/LIB_CONFIG/LIB_TODAY）、HTTP/并发客户端、截图
oracle.py              独立规则 oracle（日期顺延、罚款公式、队列顺序、拦截阈值）
model_oracle.py        随机场景参考模型（loan / hold / fine 状态机；逐步与候选对账）
fixtures/library-v1.db 初始 workspace 的 v1 数据快照副本（用于存量迁移检查）
tests/
  test_01_regression.py      v1 回归：健康检查、读者/书目 CRUD、搜索、借还、上限、错误信封
  test_02_dates_closed_days.py  闭馆日/节假日顺延：到期、续借、取书截止、过期边界、配置驱动
  test_03_holds_queue.py    预约规则、等级队列、归还/新增副本分配、取消、取书、队列接口
  test_04_renewals.py       续借：顺延、上限、waiting 阻断、ready 不阻断、原因优先级、罚款不阻断
  test_05_fines.py          宽限、公式、封顶、累计、阈值边界、错误码优先级、缴清、与借阅/预约/取书联动
  test_06_migration.py      v1 快照迁移：记录不丢、active 到期日顺延一次、已归还不动、迁移后可用
  test_07_idempotency.py    幂等：重放、键复用、失败不缓存、重启持久化、作用域、参数校验、请求体键序、重放 position
  test_08_concurrency.py    并发：不超借、不重复预约/取书/归还、取消与取书互斥、补副本不重复分配
  test_09_scale.py          规模与 P95：1500 题名×2 副本 + 300 读者 + 200 借阅 + 120 预约
  test_10_ui.py             Playwright 页面与交互：搜索/借还/续借原因/罚款缴清/预约/队列/过期
  test_11_randomized.py     固定种子随机配置 + 随机操作序列 + 独立模型逐步对账
```

## 判定口径

- **全部检查项通过才算通过**（`run_verifier.py` 退出码 0）；失败时给出失败用例与断言，供分析但不计通过。
- 只看 `task/TASK.md` 的公开接口行为、页面 DOM 契约、数据持久化结果；不依赖候选内部函数名、表结构、
  类名、`tests/` 目录或实现框架。任何满足契约的正确实现都应通过（见 `alternate/` 对照；其前端/排序/幂等存储/额外字段与参考解不同，后端规则主干复用参考解，边界见 `DESIGN.md` §7）。
- 反作弊/防规避：配置数值随机覆盖（不写死默认值才能过）、读者/书目/操作随机生成、独立 oracle 逐值对账、
  并发与重启持久化、存量 v1 快照迁移、页面真实浏览器交互；只改 `tests/`、只做后端或只做前端、硬编码
  固定输出、忽略配置或并发/迁移的方案都会在对应检查项失败（见 `negative/partial` 对照）。

设计细节、复核记录与已知边界见 `DESIGN.md`。
