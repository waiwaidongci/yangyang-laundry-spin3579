# 共享洗衣房脱水空转巡检

桥厂公寓设备服务班的纯后端工作流。结合带载抖动、电流和升速时延学习无标签脱水工况，将有限巡检名额排到疑似空转。给维修调度交接异常批次、越界主信号和相对得分。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18248/healthz
curl --fail http://127.0.0.1:18248/api/workflow
```

直接访问 API 使用端口 19248，通过网关使用 18248，PostgreSQL 映射至 17748。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `laundry-bldg7-cycle.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-laundry-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/spin-cycles` 定位 `laundry-bldg7-cycle.csv`。自有批次通过 `POST /api/spin-cycles` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/spin-cycles/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 隔离森林异常检测 指标 `score_separation`。门槛为 ≥ 0.04，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18248/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-laundry-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 观测与算法

每行均需提供批次内唯一的 `id` 与固定机号 `machine_no`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `machine_no` | 1–32 位，`A-Za-z0-9._-` |
| `rms_mm_s` | 0–40 |
| `amps` | 0–60 |
| `spin_up_s` | 0–240 |
| `load_kg` | 0–25 |

调优字段为 `contamination`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 外包视图与纯差分隐私

班组（analyst/reviewer/reader）继续通过隔离森林看到完整原始得分、越界主信号和相对得分；**外包只看固定机号、脱水排修顺序和首查信号**，原始得分与测量值不出服务。外发文档的每个条目仅含：

```json
{"rank": 1, "machine_no": "M03", "first_signal": "out_of_bound"}
```

隐私定义在 `backend/src/domain/privacy.py`。邻接关系为「增删任一台机器的整组观测」，在该邻接下满足纯 (ε, δ=0) 差分隐私：

- 排修顺序由**指数机制**生成，效用为每台机器的最高裁剪异常分（裁剪到 `[0,1]`，敏感度 1），异常分高的机器更可能排前；
- 每台机器的首查信号由**拉普拉斯机制**对裁剪后的越界指示量加噪并按 0.5 阈值发布；各机器用互不相交的观测，按并行组合整向量只花一次 `signal_epsilon`；
- 单张外发单固定成本 `ranking_epsilon(0.6) + signal_epsilon(0.4) = 1.0`，月度纯 ε 预算为 `4.0`，即每月最多四张单。预算常数见 `/api/workflow` 的 `privacy` 段。

### 签发、预算与回执

只有 `reviewer` 能签发，且对应运行必须 `succeeded` 并已 `approve`。

1. `POST /api/dispatches` 携带 `run_id`、`shift`（`day`/`night`）和必带的 `Idempotency-Key` 头。
2. 两班共用当月唯一一条预算账，签发在该行上加锁串行；剩余额度不足一张单（`< 1.0`）时返回 `409 monthly_budget_exhausted`，停发新单，且不写单、不扣额度。
3. 新观测要外发，须先导入新批次、跑出**新的 run** 并重新审核签发；同一 run 不能重复外发（`409 dispatch_already_issued`）。
4. 回执丢失后用**同一个** `Idempotency-Key` 重试：返回原单（HTTP 200），不重复扣额度；不同 run 复用同一键返回 `409 request_key_conflict`。
5. 班组可回读用量：`GET /api/dispatches/budget?period=YYYY-MM`（默认当月）查看总额、已用与剩余 ε；`GET /api/dispatches` 分页列单；`GET /api/dispatches/{id}` 取含机制说明的明细。
6. 外包取件走 `GET /api/dispatches/run/{run_id}/document`（JSON）或同前缀 `document.csv`，只含机号、顺序、首查信号三列。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛、样本以及外包视图的纯差分隐私机制（`privacy.py`）。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询；外发单与月度预算见 `dispatches.py` 同名文件。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束，`003_dispatches.sql` 建立月度预算账与外发单表。角色、作业状态、审核及班次枚举同时见 `backend/src/enums.py`。
- `backend/tests/` 用不依赖数据库的属性测试验证纯 DP 机制（确定性、指数机制倾向、邻接 ε 界、拉普拉斯阈值、并行组合）、机号契约与预算/幂等业务规则：

```bash
cd backend && python3 -m pytest tests/ -q
```

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
