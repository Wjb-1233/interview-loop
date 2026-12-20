# InterviewLoop · 言阶

言阶是一套支持文字、语音和视频的 AI 模拟面试系统。面试官结合岗位、简历和回答进行追问。训练报告将评分依据定位到具体轮次和原话，用户可以改写回答、学习微课，再按相同条件复测。

[![CI](https://github.com/Wjb-1233/interview-loop/actions/workflows/ci.yml/badge.svg)](https://github.com/Wjb-1233/interview-loop/actions/workflows/ci.yml)

## 一键体验文字面试

安装 Docker Compose 后，在仓库根目录运行下方命令。首次构建需要下载镜像及音视频依赖。

~~~bash
docker compose -f docker-compose.demo.yml up --build --wait
~~~

打开 [本地演示](http://127.0.0.1:18080)，注册账号，选择「后端开发技术面试」，回答两轮后结束并查看报告。

演示环境只监听本机，使用独立的 SQLite 数据库和本地模板，无需外部密钥。规则评分仅供体验，不计入正式成长趋势。运行 `docker compose -f docker-compose.demo.yml down` 会移除演示容器和其中的数据。

## 一次面试如何生成可追溯的报告

1. **选择追问**。文字面试通过 [LangGraph](backend/app/features/training/graph.py) 判断是否收尾。开启自适应模式后，系统会为未覆盖的必问题预留作答轮次，有余量时再根据[回答证据](backend/app/features/training/evidence.py)追问。
2. **校验评分**。系统检查引用是否逐字来自对应轮次的用户回答。默认请求三次独立评分，按维度取中位数，并记录分差和标准差。若仅成功采样一次，或同一维度最高与最低相差超过 1 分（满分 5 分），报告会提示重评。
3. **决定是否计入成长**。[报告与看板](backend/app/features/evaluations/quality.py) 都会排除降级、待重评、评分分歧过大、证据不足等记录。重评保留历史版本。同条件比较还会检查场景、面试方式、追问强度、岗位描述、简历和评分标准版本。

多次评分的一致程度只反映模型输出的稳定性。仓库提供了[人工盲评与校准脚本](backend/scripts/research.py)，尚未给出真人评分一致性结论。

### 证据追问和技术参考

带有岗位考察标准的自适应面试会从本场历史中重验原话、轮次和消息编号，最多为下一轮提供 16 条已核实的回答片段。遇到量化结果时，优先追问测试条件。报告可以从评分维度跳到对应原话，再定位整轮对话。

Python 后端面试试点使用[本地资料库](backend/app/features/evaluations/references.py)，按已作答的问题和回答匹配事务隔离、缓存一致性、阻塞 I/O 和执行计划四个主题。匹配结果随报告展示来源和轮次。检索采用关键词匹配，每轮最多选一条，资料版本与面试一起保存。

## 项目结构

| 目录 | 内容 |
| --- | --- |
| [frontend](frontend/) | Vue 3、TypeScript 和 Vite 实现的面试房间、报告、练习与成长看板 |
| [backend](backend/) | FastAPI 接口、LangGraph 面试流程、评分与训练计划、Alembic 数据库迁移 |
| [content](content/) | 面试场景和题库 |
| [video](video/) | 可选的 Remotion 微课视频渲染器 |
| [scripts](scripts/) | 本地启动、部署验证和备份脚本 |
| [deploy](deploy/) | Prometheus 监控配置和 systemd 定时备份 |

## 本地启动

准备 Python 3.11、Node.js 22 和 Docker Compose。以下命令在 Windows PowerShell 中执行。

### 1. 启动 MySQL 和 Redis

在项目根目录运行以下命令。

~~~powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --wait
docker compose cp mysql:/var/lib/mysql/public_key.pem backend/.mysql-public.pem
~~~

新建 MySQL 数据卷后需重新复制公钥。已有开发环境请对照模板补充 `MYSQL_SERVER_PUBLIC_KEY_FILE=backend/.mysql-public.pem`。

开发环境可以使用本地模板体验文字面试。要启用模型追问和评分，请在 `.env` 中设置 `LLM_API_KEY`、`LLM_BASE_URL` 和 `LLM_MODEL`。实时语音需要配置语音引擎，视频面试还需要 `SIMLI_API_KEY`。详见[环境变量模板](.env.example)。

### 2. 安装并启动后端

~~~powershell
Set-Location backend
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c constraints.txt -r requirements-dev.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
Set-Location ..
.\scripts\start-backend.cmd
~~~

启动后可查看 [API 文档](http://127.0.0.1:8081/docs)。

### 3. 启动前端

在项目根目录另开一个终端。

~~~powershell
Set-Location frontend
npm ci
npm run dev
~~~

打开 [本地应用](http://localhost:5173)，注册学员账号，选择岗位和面试场景即可开始训练。

## 测试与构建

在项目根目录运行以下命令。浏览器测试的服务配置见 [CI 工作流](.github/workflows/ci.yml)。

~~~powershell
Set-Location backend
.\.venv\Scripts\python.exe -m pytest -q
Set-Location ..\frontend
npm run build
~~~

### 性能与可观测性

[CI](.github/workflows/ci.yml) 使用 SQLite 和本地模拟模型，在同一测试账号下并发创建 10 场文字面试。每场提交一次回答，检查流式响应、降级标记与临时会话清理。首个 Token 的 P95 目标为 3 秒。结果见 GitHub Actions 运行摘要，仅用于发现应用性能回退。

后端 `/metrics` 提供 Prometheus 指标。`app_events_total` 中的 `interview_turn` 按追问策略计数，`evaluation_quality` 按报告质量状态计数。模型调用量与用量统计见 `llm_attempts` 和 `llm_tokens`。

### 评测复现

从 `backend/` 运行以下命令，生成 24 份开发样本和 24 份留出样本。两位评审独立填写盲评表后，可比较同一套评分标准下的两组模型结果。未提交人工评分时不会生成一致性结论。

~~~bash
python -m scripts.research prepare-calibration --out reports/calibration
python -m scripts.research analyze-calibration --pack reports/calibration --out reports/status.json
# 得到两份完整的模型 CSV 和人工标注后
python -m scripts.research compare-models --pack reports/calibration --baseline reports/a.csv --candidate reports/b.csv --out reports/compare.json
~~~

可选的 `python -m scripts.model_probe --live --out reports/live.json` 会向配置的模型发送最多 5 次可能计费的请求。只用合成数据，不自动重试。输出包含首个 Token 延迟、评分耗时、可核验维度数和同题分差。

### 运行监控

在本机设置 `GRAFANA_ADMIN_PASSWORD` 后，运行以下命令启动带监控的演示环境。打开 [Grafana 面试服务看板](http://127.0.0.1:13000/d/interview-loop)，使用 `admin` 和设置的密码登录。Prometheus 每 30 秒采集一次，速率和分位数需要多次采样。

~~~bash
docker compose -f docker-compose.demo.yml -f docker-compose.monitor.yml up --build --wait
~~~

生产部署可在生产编排文件后追加同一监控文件。调用指标来自 API 进程，队列状态来自数据库。模型并发和熔断阈值按进程生效，见[配置示例](.env.production.example)。

## 生产部署

升级前请备份数据库并执行下方迁移，新增提交去重表、任务租约字段和队列索引。演示环境如需保留旧数据，也应先完成迁移。

同机部署时，API 和微课渲染进程共用后端镜像，通过共享的 Unix 套接字连接 MySQL。生产环境由独立的 `lesson-worker` 从 MySQL 领取任务，渲染结果存入共享卷。开发环境默认在 API 进程内处理同一队列。

在部署主机上根据[生产环境模板](.env.production.example) 创建 `.env`，填写域名、数据库和 Redis 密码、签名密钥及模型配置。配置好 HTTPS 反向代理后，使用[生产编排文件](docker-compose.prod.yml) 启动服务。

~~~bash
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d --wait mysql redis
docker compose -f docker-compose.prod.yml run --rm backend alembic upgrade head
docker compose -f docker-compose.prod.yml up -d --wait
python3 scripts/smoke_test.py --base https://your-domain.com
~~~
