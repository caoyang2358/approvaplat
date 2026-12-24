# ApprovaPlat · AI 审批助手

员工可以用自然语言查找能发起的流程、填写申请、续办草稿。**正式提交前，员工必须在审阅卡上核对内容并亲自点击「确认提交」。** 发起后，审批人仍在原有工作流平台办理任务。

**中文** · [English](README_EN.md)　|　[请假示例](#用助手请假) · [快速开始](#快速开始) · [助手架构](#助手架构) · [工作流平台](#工作流平台) · [验证结果](#验证结果)

[![Status](https://img.shields.io/badge/Status-Early%20Stage-f59e0b?style=flat-square)](#生产验收边界)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.0.5-136f63?style=flat-square)](assistant/graph.py)
[![MCP](https://img.shields.io/badge/MCP%20contract-v2-345a85?style=flat-square)](docs/specs/travel-expense-assistant/tool-contracts.json)
[![Flowable](https://img.shields.io/badge/Flowable-8.0.0-2f855a?style=flat-square)](pom.xml)
[![MIT License](https://img.shields.io/badge/License-MIT-1f2937?style=flat-square)](LICENSE)

## 用助手请假

假设你有权发起一条无需附件、无需手动选人的请假流程。可以分几次告诉助手你的安排。

| 你可以这样说 | 接下来做什么 |
| --- | --- |
| “我可以发起哪些请假流程？” | 从本人可用的流程中选择一项，查看表单要求。 |
| “我要请两天假去参加婚礼，日期还没定，先存个草稿。” | 保存已知信息，稍后从对话或「申请草稿」继续填写。 |
| “继续刚才的请假申请，12 月 19 日到 20 日，已完成工作交接。给我看一下申请。” | 补齐必填项后，在审阅卡上核对日期、天数和事由。 |

![请假审阅卡示例，展示姓名、天数、日期范围、事由、有效期和确认提交按钮](docs/assets/readme/assistant-leave-review.png)

*上图来自[合成数据页面回放](docs/verification/travel-expense-assistant/t5.md)，示例日期仅用于演示。*

- **提交**　聊天中回复“确认”不会发起审批。本人点击有效卡片后，后端再次校验内容与权限。提交成功表示流程已发起，审批进度可在「我的流程」查看。
- **改稿**　卡片默认有效 30 分钟。若你在原表单或对话中改过申请，需要重新审阅。提交结果待确认时，先点「核对提交结果」，避免重复发起。
- **转回原表单**　需要手动选择审批人，或申请已有附件、必须上传附件、无法确认附件状态时，请在原平台办理。

## 快速开始

### 在 Windows 启动完整平台

准备 Git、JDK 17+、Maven 3.9+、Node.js 20+、npm 10+、Python（项目验证使用 3.13）、Docker Desktop（Linux 容器）和 PowerShell 7.4+。已有数据库请先备份并查看[升级说明](deploy/README.md)。

```powershell
git clone https://github.com/caoyang2358/approvaplat.git
Set-Location approvaplat
pwsh -File .\deploy\Start-Local.ps1
```

首次启动需要联网。脚本为全新环境生成 `.env` 和数据库密码，初始化 MySQL 和 Redis，构建并启动 Java 后端、Python 助手和 Vue 页面。请保留与数据卷配套的 `.env`。

访问 [本地首页](http://127.0.0.1:1024)，用平台账号和页面验证码登录，点击 [审批助手](http://127.0.0.1:1024/assistant)。全新本地库的初始账号为 `admin`，密码为 `wang`，仅限本机开发。已有库沿用原账号。

### 启用模型对话（可选）

新环境默认关闭向模型发送数据。此时可以进入助手查看本人会话。若要体验对话，请在获准向 DeepSeek 发送测试数据的环境中使用合成样例，避免输入真实员工信息、业务资料或凭据。

1. 在仓库根目录执行 `pwsh -File .\deploy\Stop-Local.ps1`。
2. 在已生成的 `.env` 中设置 `ASSISTANT_HISTORY_ALLOWED=true`，保留原有数据库配置。
3. 在同一个 PowerShell 7 窗口中输入密钥并启动。已有受 Windows 保护的本地密钥时，脚本优先使用该密钥，可跳过第一行。

```powershell
$env:DEEPSEEK_API_KEY = Read-Host 'DeepSeek API Key' -MaskInput
pwsh -File .\deploy\Start-Local.ps1
```

登录后先试 **“我可以发起哪些审批流程？”** 返回的候选取决于已发布的流程和当前账号权限。体验时可以停在审阅卡，点击确认会在当前数据库中真实发起流程。

### 停止与重新构建

```powershell
pwsh -File .\deploy\Stop-Local.ps1
# 修改源码后，使用 -Build 重新构建并启动
pwsh -File .\deploy\Start-Local.ps1 -Build
```

停止脚本保留数据。服务端口、日志、模型数据范围和已有库升级步骤见 [Windows 部署指南](deploy/README.md)。只调试 Java 和 Vue 时可用下方的[手动启动方式](#手动启动工作流平台)。

## 助手架构

```mermaid
flowchart LR
    UI["Vue 对话与审阅卡"] -->|消息或本人点击| J["Java 会话与权限校验"]
    J -->|已核验事件| P["Python · LangGraph"]
    P <-->|允许发送的上下文与工具提议| M["DeepSeek"]
    P <-->|MCP 工具调用与回执| B["Java 业务服务"]
    B -->|校验并发起| F["Flowable 8"]
    B -->|草稿、审阅记录与回执| DB[(MySQL)]
```

| 组件 | 关键职责 | 源码 |
| --- | --- | --- |
| Vue 3 | 展示会话、申请字段和有效期，接收员工点击 | [对话页](ruoyi-ui/src/views/AssistantConversation.vue) · [审阅卡](ruoyi-ui/src/views/assistant/ReviewCard.vue) |
| Python / LangGraph | 组织上下文、执行工具调用，用 SQLite 保存会话检查点 | [主图](assistant/graph.py) · [工具注册](assistant/registry.py) · [检查点](assistant/checkpoint.py) |
| Spring Boot / MCP | 核验员工身份，按权限提供流程、草稿与审阅工具 | [事件入口](ruoyi-admin/src/main/java/com/ruoyi/web/assistant/AssistantWeb.java) · [工具实现](ruoyi-admin/src/main/java/com/ruoyi/web/assistant/AssistantMcp.java) |
| Flowable / MySQL | 核对草稿版本与审阅内容，在事务中发起实例并记录回执 | [审阅服务](ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/AssistantReviewService.java) · [提交服务](ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/AssistantSubmissionService.java) |

[工具契约 v2](docs/specs/travel-expense-assistant/tool-contracts.json) 定义了 9 个 MCP 工具。模型可以提议建稿、改稿和准备审阅。正式提交工具 `submit_reviewed` 和结果查询工具 `get_submission_result` 只供内部调用。修改契约后请同步重建 Java 并重启 Python。

## 验证结果

- [人工审阅与正式提交](docs/verification/travel-expense-assistant/t5.md)记录了无附件申请的审阅、旧卡失效、事务回滚和提交结果核对。含附件申请和跨进程故障恢复仍需单独验证。
- [模型评测](docs/verification/travel-expense-assistant/t7.md#dev-results)使用真实模型和模拟业务数据，23 个文本场景中有 17 个在所有已运行轮次中通过。已发现模型可能把历史值当成当前值，或在版本冲突后未再次询问就覆盖同一字段。12 个保留场景尚未运行，这组结果不能用于推算线上成功率。

## 工作流平台

本仓库基于 [feng-shan-jian/ApprovaPlat](https://github.com/feng-shan-jian/ApprovaPlat) 扩展员工审批助手。原有平台使用 RuoYi、Spring Boot 4、Flowable 8 和 Vue 3，员工仍可通过表单独立发起申请。

| 环节 | 平台能力 |
| --- | --- |
| 设计与发布 | 动态表单、BPMN.js 建模与模拟、部署校验、版本管理、表单与决策快照 |
| 发起与办理 | 草稿、附件、待办、认领、退回、撤回、转办、委派、会签、或签和动态加减签 |
| 流程与集成 | 网关、定时器、业务日历、SLA、DMN、受控整改循环、多池协作、HTTP / SQL 连接器 |
| 权限与审计 | 对象级授权、办理意见、历史轨迹、运行快照、健康检查和监控指标 |

![动态多人会签流程设计器](docs/assets/readme/workflow-designer.png)

<details>
<summary>展开查看采购表单、流程设计、办理记录与执行轨迹</summary>

### 采购申请表单

采购事项、金额、到货日期和报价附件，可在表单设计器中配置。

![采购申请表单设计：组件选择、画布与字段属性](docs/assets/readme/form-designer.png)

### 采购审批流程

采购初审、财务与法务并审、金额分支、定时等待和归档子流程。

![综合采购 BPMN 设计：并行审批、条件分支、定时等待与子流程](docs/assets/readme/procurement-designer.png)

### 发起表单与实例列表

填写采购申请，保存草稿或提交审批。

![流程发起：部署表单快照与采购金额填写示例](docs/assets/readme/process-start.png)

在“我的流程”中查询申请，查看当前环节和审批状态。

![我的流程：复杂审批实例的查询与完成状态](docs/assets/readme/process-instances.png)

### 流程执行轨迹

这条采购申请金额为 **3,000**，经财务与法务并审、大额审批、税务复核后归档。绿色标出实际经过的节点与连线。

![已完成的 3000 金额采购审批：大额分支与实际执行路径](docs/assets/readme/procurement-trace.png)

### 审批记录

按节点查看办理人、耗时、认领记录和审批意见。

![审批流转记录：采购初审、候选认领与审批意见](docs/assets/readme/approval-history.png)

### 动态多人会签

![ApprovaPlat 已完成动态多人会签实例](docs/assets/readme/process-trace.png)

</details>

## 手动启动工作流平台

使用与上文相同的 JDK、Maven、Node.js、npm、Docker Compose 和 PowerShell 环境。以下方式只启动基础平台。需要 Python 助手时请使用[完整启动脚本](#快速开始)。

<details>
<summary>展开查看 MySQL、Redis、Java 和 Vue 分步启动说明</summary>

### 1. 启动 MySQL 和 Redis

先在当前 PowerShell 进程中配置已有开发环境的连接信息，再在仓库根目录执行启动命令。

```powershell
$env:APPROVAPLAT_MYSQL_VOLUME = '<已有数据卷名称，首次使用时选择新卷名>'
$env:APPROVAPLAT_MYSQL_ROOT_PASSWORD = '<该实例的管理员密码>'
$env:RUOYI_DB_USERNAME = '<开发账号，不能是 root>'
$env:RUOYI_DB_PASSWORD = '<开发账号密码>'
```

已有数据卷应使用原账号和密码。这些变量只在空卷初始化时创建账号，不会修改已有 MySQL 账号。

```powershell
docker compose up -d
docker compose ps
```

首次创建空卷时，MySQL 会执行[初始化脚本](docker/mysql/init.sh)。已有数据卷不会重复初始化。等待 MySQL 和 Redis 均显示 `healthy` 后再继续。

### 2. 安装前端依赖

```powershell
Set-Location ruoyi-ui
npm ci
```

### 3. 启动后端

在 IDEA 中打开仓库根目录并导入根 `pom.xml`。在运行配置中设置同一组 `RUOYI_DB_USERNAME`、`RUOYI_DB_PASSWORD`，然后运行 `ruoyi-admin` 模块的 `RuoYiApplication`。已打开的 IDEA 不会继承后来在 PowerShell 中设置的环境变量。

### 4. 启动前端

```powershell
npm run dev
```

打开 [本地首页](http://127.0.0.1:1024)，使用上文的本地账号登录。日常开发先在仓库根目录执行 `docker compose up -d`，再分别运行 `RuoYiApplication` 和 `npm run dev`。

### 日常停止与本地默认值

停止 IDEA 和前端开发进程后，执行以下命令停止容器。

```powershell
docker compose down
```

应用与验收共用本地 MySQL `127.0.0.1:13306/approvaplat`。应用账号和密码由当前进程的 `RUOYI_DB_USERNAME`、`RUOYI_DB_PASSWORD` 提供。Compose 还需明确指定已批准的 `APPROVAPLAT_MYSQL_VOLUME` 和 `APPROVAPLAT_MYSQL_ROOT_PASSWORD`。初始化只用于批准的空卷，不能重放到已有数据的库。Redis 使用 `127.0.0.1:6379` 且无密码。上传目录默认为 `${user.home}/.approvaplat/uploads`。数据库验收需先按 [CONTRIBUTING.md](CONTRIBUTING.md) 登记实例并显式授权本轮测试。

Druid Monitor 默认关闭。需要临时启用时设置 `DRUID_MONITOR_ENABLED=true`，访问 `http://localhost:8080/druid/`，本地默认账号为 `ap`、密码为 `123456`。

### 升级已有数据

当前运行时只读取 v2 工作流制品。包含 v1 部署资源的旧库应先停服，按[工作流制品迁移指南](docs/workflow-artifact-v2-migration.md)检查、备份并迁移，再启动新版本。不要用空库初始化 SQL 覆盖已有业务数据。

当前模块职责与必须保留的事务、权限和并发边界见[架构说明](docs/architecture.md)，已执行验证及适用范围见[验收记录](docs/verification-history.md)。

</details>

## 生产验收边界

项目仍处于早期阶段。上线前需要在目标环境完成以下验证。

* 异步执行器、定时器与 SLA 的执行协调和监控
* 多节点部署与故障恢复
* 共享附件存储
* HTTP / SQL 等外部调用的幂等与异常恢复
* 容量、备份恢复与长时间稳定性

生产环境使用 `flowable.database-schema-update=false`，数据库结构由仓库 SQL 维护。异步执行器默认关闭，在数据库、拓扑、容量、监控和执行协调验收通过后启用。业务重复审批使用受控整改循环。标准循环保留 XML 往返能力。

## 开发与测试

在 `ruoyi-ui` 中执行过 `npm ci` 后，可从仓库根目录离线检查助手工具契约。第二条命令运行审阅和草稿单测。若配置了 `ASSISTANT_PYTHON`，请将解释器路径换成该配置的值。

```powershell
node .\bin\verify-assistant-contracts.cjs
& .\.local\assistant\venv\Scripts\python.exe -B -X utf8 -m unittest assistant.tests.test_review assistant.tests.test_draft
```

在仓库根目录执行日常快速检查。

```powershell
pwsh -NoProfile -File ./bin/verify-rules.ps1 -Mode Quick
```

`Quick` 包含后端本地/H2 测试、前端 lint/契约/构建，以及架构和 diff 检查。它在 Maven 子进程中移除外部 MySQL/Redis 测试环境变量。真实 MySQL/Redis 和浏览器验收需使用各自入口及前置条件。直接执行 `mvn clean verify` 时，数据库测试仍按当前环境变量选择，详见 [CONTRIBUTING.md](CONTRIBUTING.md#验证)。

如果只改动了前端，可以单独运行以下检查。

```powershell
Set-Location ruoyi-ui
npm run lint
npm run test:contracts
npm run build:prod
```

现有测试覆盖 Flowable 核心流程、事务、权限、幂等与并发冲突、前端请求契约及浏览器场景。

MySQL 集成测试和浏览器回归的运行方式见 [CONTRIBUTING.md](CONTRIBUTING.md#验证)。

## 技术栈

| 领域     | 技术                                         |
| ------ | ------------------------------------------ |
| 助手     | Python、FastAPI、LangGraph、SQLite、MCP、DeepSeek |
| 后端     | Java 17、Spring Boot 4.0.6                  |
| 流程与决策  | Flowable 8.0.0 Process / DMN               |
| 数据     | MyBatis、MySQL 8、Redis                      |
| 前端     | Vue 3.5.26、Vite 6.4.3、Element Plus 2.13.1  |
| 设计器    | BPMN.js 18.22.0                            |
| 规则与连接器 | CEL、JSqlParser、受控 Java / HTTP / SQL        |
| 可观测性   | Spring Boot Actuator、Micrometer、Prometheus |
| 测试     | JUnit Jupiter 6.0.3、前端 Contract Test、Browser E2E       |

## 仓库结构

```text
ApprovaPlat/
├── assistant/     Python 助手、LangGraph 主图、工具和测试
├── deploy/        Windows 本地启动、停止与数据库升级脚本
├── pom.xml        Maven 聚合入口
├── ruoyi-*/       Spring Boot 后端与 Flowable 领域模块
├── ruoyi-ui/      Vue 3 前端、流程设计器与前端测试
├── sql/           数据库基线、业务结构与菜单权限
├── bin/           正式验证、环境登记与制品迁移工具
└── docs/          架构、验收、迁移说明及 README 图片
```

## 参与项目

欢迎提交 Issue 和 Pull Request。

Bug 建议附上运行环境、复现步骤、预期结果和实际结果。功能建议可以直接描述具体的审批场景。

开发规范、验证入口和提交要求见 [CONTRIBUTING.md](CONTRIBUTING.md)。

增加新的 BPMN 元素或审批动作时，请同时说明它如何配置、如何执行、谁能操作、数据保存在哪里，以及如何验证。

## 上游项目与许可证

感谢 [ApprovaPlat 原项目](https://github.com/feng-shan-jian/ApprovaPlat)、[RuoYi-Vue](https://github.com/yangzongzhuan/RuoYi-Vue)、[Flowable](https://github.com/flowable/flowable-engine) 和 [bpmn.io](https://github.com/bpmn-io/bpmn-js) 的贡献者。

本项目沿用 [MIT License](LICENSE)，保留上游版权声明。
