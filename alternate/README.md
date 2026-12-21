# 青禾社区图书馆 · 借阅系统（v1）

社区图书馆的日常借阅工具：读者与馆藏管理、借出/归还、按读者类型限制借阅数量，以及一个浏览器操作界面。
本目录是 **v1 已上线版本**，也是本次功能开发的初始 workspace。

> 全部读者、书目、作者、借阅记录均为虚构示例数据，与任何真实个人或机构无关。

## 技术栈

- 语言：Python 3.11+（本机实测 3.14）
- 后端：FastAPI + Uvicorn；数据层为 Python 标准库 `sqlite3`（无 ORM，SQL 直写）
- 前端：原生 HTML / CSS / JavaScript（无构建步骤，由后端同源托管）
- 数据库：SQLite，文件位于 `data/library.db`

## 目录结构

```
app/
  main.py         FastAPI 入口：路由、异常信封、静态资源
  service.py      业务逻辑：读者、书目/副本、借阅、归还
  db.py           建表与连接（v1 表：members / books / copies / loans）
  config.py       配置加载（LIB_CONFIG / LIB_DATA_DIR / LIB_TODAY）
  clock.py        业务日期（LIB_TODAY 优先，便于固定日期复现）
  errors.py       统一错误信封 {code, message, details?}
  static/         单页界面：index.html / app.js / styles.css
config/library.json   借阅规则与闭馆日配置
data/library.db       数据快照（8 位读者、6 个题名、11 个副本、8 条借阅）
scripts/seed.py       重新生成数据快照
tests/                v1 行为回归用例（HTTP 黑盒）
run.py                启动入口
```

## 启动

```bash
pip install -r requirements.txt
python run.py --port 8000
# 打开 http://127.0.0.1:8000
```

可选环境变量：

| 变量 | 含义 | 默认 |
| --- | --- | --- |
| `LIB_CONFIG` | 配置文件路径 | `config/library.json` |
| `LIB_DATA_DIR` | 数据目录（库文件为 `<目录>/library.db`） | `data/` |
| `LIB_TODAY` | 业务日期 `YYYY-MM-DD`，固定“今天”用于复现 | 服务器本地日期 |

## 运行测试

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

用例通过公开 HTTP 接口造数；每个用例使用独立的临时数据目录，不会改动 `data/library.db`。

## 现有接口（v1）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 服务状态、业务日期、今日是否开馆 |
| GET | `/api/members` | 读者列表 |
| POST | `/api/admin/members` | 新建读者 `{card_no, name, tier}` |
| GET | `/api/books?q=&available=` | 馆藏列表（可按书名/作者/ISBN 搜索、按是否有可借副本筛选） |
| GET | `/api/books/{id}` | 单个题名 |
| POST | `/api/admin/books` | 新建题名 `{isbn, title, author, category, copies}` |
| POST | `/api/admin/books/{id}/copies` | 新增副本 `{barcode}` |
| GET | `/api/members/{id}/loans?status=` | 某读者的借阅（`all` / `active` / `returned`） |
| POST | `/api/loans` | 借阅 `{member_id, book_id}`，从在架副本中分配 |
| POST | `/api/loans/{id}/return` | 归还 |

业务错误统一返回 `{"code": "...", "message": "...", "details": {...}}`；参数校验失败返回 422 `VALIDATION_ERROR`。

## 现有规则（v1）

- 借阅上限按读者类型：学生 5 本、教师 8 本、访客 2 本（`config/library.json` 的 `tier_limits`）。
- 同一读者对同一题名未归还前不能重复借阅。
- 存在逾期未还借阅时不能继续借阅。
- 到期日 = 借出日 + `loan_days`（自然日）；v1 尚未按闭馆日顺延。
- 闭馆日配置（`closed_weekdays`、`holidays`）目前只用于界面上的“今日开馆/闭馆”提示。

## 已知待办（v2 需求）

见 `task/TASK.md`。
