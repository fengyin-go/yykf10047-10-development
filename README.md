# 实验记录协作台

实验室人员协同管理实验方案、试剂配制批次和观测记录，按项目归属核对实验结论。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├─�� frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/SigningView.vue        审签委派独立业务页
│   ├── src/data/modules.ts              20个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/signing.py   审签委派接口（委派/受理/批准/核验/启用清单）
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/signing.py  审签委派领域逻辑（受理冻结、幂等重放）
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 实验项目 | `project` | 实验项目 | 项目名称、立项日期、研究目标 |
| 实验方案 | `protocol` | 实验方案 | 方案编号、方案版本、适用范围（甲/乙示例共用 `PROT-V3`） |
| 试剂配制 | `reagent` | 试剂配制 | 试剂名称、配制日期、批次编号 |
| 样本登记 | `sample` | 样本 | 样本编号、样本类型、采集日期 |
| 观测记录 | `observation` | 观测记录 | 观测时间、观测指标、测量数值 |
| 仪器校准 | `instrument` | 仪器校准 | 仪器名称、校准日期、校准结果 |
| 实验结论 | `conclusion` | 实验结论 | 结论编号、关联方案、结论摘要 |
| 偏差记录 | `deviation` | 偏差记录 | 偏差描述、发现时间、影响评估 |
| 温控日志 | `temperature` | 温控日志 | 记录时间、设定温度、实际温度 |
| 耗材领用 | `consumable` | 耗材领用 | 耗材名称、领用数量、领用日期 |
| 标本制作 | `specimen` | 标本制作 | 标本编号、来源样本、制作方法 |
| 培养监测 | `culture` | 培养监测 | 培养基批号、接种日期、生长状态 |
| 灭菌记录 | `sterilization` | 灭菌记录 | 灭菌方法、灭菌温度、持续时间 |
| 溶液标定 | `solution` | 溶液标定 | 溶液名称、标定日期、标定浓度 |
| 检测方法 | `method` | 检测方法 | 方法编号、方法来源、适用范围 |
| 方法验证 | `validation` | 方法验证 | 验证方法、验证参数、回收率值 |
| 废液处理 | `waste` | 废液处理 | 废液类型、产生日期、处理方式 |
| 安全巡检 | `safety` | 安全巡检 | 巡检日期、巡检区域、隐患描述 |
| 标准物质 | `reference` | 标准物质 | 物质名称、证书编号、定值日期 |
| 同行评审 | `review` | 同行评审 | 评审编号、评审意见、评审日期 |

## 审签委派

实验项目自身没有临时委派方案审批的权限。为项目负责人登记**有起止日期**的
审签代理，代理人只能批准委派范围内的方案：

- 委派必须挂在项目负责人名下；正向的委派范围为 `方案id` 列表，同名编号的
  不同项目方案按 `方案id` 区分（示例数据中甲、乙项目共用 `PROT-V3`）。
- 受理办件时冻结渠道（`委派审签`）、委派编号和授权起止日期。凭受理凭证才能
  核验资格；普通打开的页面或口头委托不能推断审签资格。
- 批准按**受理时点**核验授权：受理后收回不追溯否定已受理的办件；收回生效
  时点晚于受理时点的新受理一律拒绝。
- 每次批准带 `请求编号`。回包中断后用同一编号重试，只返回原决定及其冻结的
  授权依据，不会重新解析或引用后来新增的委派。
- 审批结果同步到方案状态和项目启用清单（`项目启用清单`，接口返回
  `本次启用结果` 与 `历史授权`，可区分不同审批人的历史授权与本次启用结果）。

主要接口（`app/routers/signing.py`，均返回 `{ ok, message, code?, ... }`）：

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/signing/delegations` | 登记委派（项目、代理人、方案id、起止日期） |
| `GET /api/signing/delegations` | 按项目/代理人/状态查询委派 |
| `POST /api/signing/delegations/{id}/revoke` | 收回委派，可带 `生效时点` |
| `POST /api/signing/work-items` | 受理办件（项目、方案id、签署者），返回受理凭证 |
| `GET /api/signing/work-items/{id}` | 查办件，收回后仍可看到渠道与授权期限 |
| `POST /api/signing/work-items/{id}/approve` | 凭受理凭证批准（需 `请求编号`） |
| `GET /api/signing/decisions/{请求编号}` | 按请求编号查原决定 |
| `POST /api/signing/qualification` | 按受理凭证/签署者核验本次权限，说明 V3 是否可启用 |
| `GET /api/signing/projects/{项目}/enablement` | 项目启用清单（本次启用结果 + 历史授权） |

前端访问 `/signing` 进入独立的审签委派页。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
