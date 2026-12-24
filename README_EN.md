# ApprovaPlat · AI Assistant for Approval Requests

Employees can find workflows, fill in forms, and resume drafts in chat. **Only the employee can start the workflow by clicking Confirm submission on a valid review card.** Approvers then handle the request in the existing workflow platform.

[中文](README.md) · **English**　|　[Leave example](#requesting-leave) · [Quick start](#quick-start) · [Architecture](#assistant-architecture) · [Platform](#workflow-platform) · [Evaluation](#evaluation)

[![Status](https://img.shields.io/badge/Status-Early%20Stage-f59e0b?style=flat-square)](#production-acceptance-boundary)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.0.5-136f63?style=flat-square)](assistant/graph.py)
[![MCP](https://img.shields.io/badge/MCP%20contract-v2-345a85?style=flat-square)](docs/specs/travel-expense-assistant/tool-contracts.json)
[![Flowable](https://img.shields.io/badge/Flowable-8.0.0-2f855a?style=flat-square)](pom.xml)
[![MIT License](https://img.shields.io/badge/License-MIT-1f2937?style=flat-square)](LICENSE)

## Requesting leave

Suppose you have access to a leave process that requires no attachments or manual selection of approvers. You can fill it in over several messages. The examples below translate the Chinese interface.

| Example message | What to do next |
| --- | --- |
| “Which leave requests can I start?” | Select an available workflow and check its required fields. |
| “I need two days off for a wedding. I’ll add the dates later. Save a draft.” | Resume the draft in chat or in the existing draft editor. |
| “Use December 19–20 for that request. I’ve handed over my work. Show me the form.” | Complete any missing fields and check the dates, duration, and reason on the review card. |

![Leave review card showing dates, duration, reason, expiry and the confirmation button](docs/assets/readme/assistant-leave-review.png)

*This screenshot comes from a [UI replay using synthetic data](docs/verification/travel-expense-assistant/t5.md).*

- **Submitting a request.** Typing “confirm” cannot start a workflow. When you click 确认提交, the backend checks your permissions and the reviewed content again. Track the resulting request in 我的流程 (My Requests).
- **Editing a draft.** Cards expire after 30 minutes by default. Review the form again after edits in chat or the original editor. If the outcome is uncertain, use 核对提交结果 (Check submission) before trying again.
- **Using the original form.** Switch to the platform when a workflow requires manual approver selection or when attachments are present, required, or cannot be verified.

## Quick start

### Run the full stack on Windows

Install Git, JDK 17+, Maven 3.9+, Node.js 20+, npm 10+, Python (tested with 3.13), Docker Desktop with Linux containers, and PowerShell 7.4+. Back up existing databases and read the [upgrade instructions in Chinese](deploy/README.md) before starting.

```powershell
git clone https://github.com/caoyang2358/approvaplat.git
Set-Location approvaplat
pwsh -File .\deploy\Start-Local.ps1
```

The first run needs internet access. On a fresh installation, the script generates `.env` with database credentials, initializes MySQL and Redis, and starts the Java backend, Python assistant, and Vue UI. Keep `.env` with its matching database volume.

Open the [local platform](http://127.0.0.1:1024), sign in with the on-screen verification code, and open [审批助手 (Approval Assistant)](http://127.0.0.1:1024/assistant). A fresh local database uses `admin` with password `wang` for development only. Existing installations keep their credentials.

### Enable model conversations (optional)

Fresh installations keep external model calls disabled. You can still open the assistant and view your own sessions. Only enable DeepSeek in an environment authorized to send synthetic test data. Keep real employee information, business records, and secrets out of chat.

1. Run `pwsh -File .\deploy\Stop-Local.ps1` from the repository root.
2. Set `ASSISTANT_HISTORY_ALLOWED=true` in the generated `.env`. Keep the database settings intact.
3. Run the commands below in the same PowerShell 7 window. Skip the first line if a Windows-protected local key is already configured. It takes precedence.

```powershell
$env:DEEPSEEK_API_KEY = Read-Host 'DeepSeek API Key' -MaskInput
pwsh -File .\deploy\Start-Local.ps1
```

Try **“我可以发起哪些审批流程？”** (Which workflows can I start?). Results depend on deployments and user permissions. For a preview, stop at the review card. Clicking the confirmation button starts a real workflow in the connected database.

### Stop and rebuild

```powershell
pwsh -File .\deploy\Stop-Local.ps1
# After source changes, rebuild and start again
pwsh -File .\deploy\Start-Local.ps1 -Build
```

Stopping keeps the data. See the [Windows deployment guide](deploy/README.md) for ports, logs, model data policy, and upgrades. For Java and Vue development alone, see [manual startup](#manual-platform-startup).

## Assistant architecture

```mermaid
flowchart LR
    UI["Vue chat and review card"] -->|Message or click| J["Java session and access checks"]
    J -->|Verified event| P["Python · LangGraph"]
    P <-->|Permitted context and proposals| M["DeepSeek"]
    P <-->|MCP calls and receipts| B["Java business services"]
    B -->|Validate and start| F["Flowable 8"]
    B -->|Drafts, reviews and receipts| DB[(MySQL)]
```

| Component | Responsibility | Code |
| --- | --- | --- |
| Vue 3 | Show conversations, fields and expiry, capture employee clicks | [Conversation](ruoyi-ui/src/views/AssistantConversation.vue) · [Card](ruoyi-ui/src/views/assistant/ReviewCard.vue) |
| Python / LangGraph | Assemble context, invoke tools, persist session checkpoints in SQLite | [Graph](assistant/graph.py) · [Registry](assistant/registry.py) · [Checkpoints](assistant/checkpoint.py) |
| Spring Boot / MCP | Verify identity and enforce access to processes, drafts and reviews | [Events](ruoyi-admin/src/main/java/com/ruoyi/web/assistant/AssistantWeb.java) · [Tools](ruoyi-admin/src/main/java/com/ruoyi/web/assistant/AssistantMcp.java) |
| Flowable / MySQL | Check the reviewed draft version, start the workflow and record a receipt in one transaction | [Review](ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/AssistantReviewService.java) · [Submission](ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/AssistantSubmissionService.java) |

The [v2 tool contract](docs/specs/travel-expense-assistant/tool-contracts.json) defines nine MCP tools. The model can propose creating or updating a draft and preparing a review. Only internal code can call `submit_reviewed` and `get_submission_result`. Rebuild Java and restart Python together after contract changes.

## Evaluation

- [Review and submission tests](docs/verification/travel-expense-assistant/t5.md) cover requests without attachments, stale cards, transaction rollback, and outcome checks. Attachment handling and recovery across processes need additional testing.
- [Model evaluation](docs/verification/travel-expense-assistant/t7.md#dev-results) used a live model with simulated business data. Of 23 text scenarios, 17 passed every recorded run. Failures included treating historical values as current and overwriting a field after a version conflict without asking again. The 12 held-out scenarios remain untested. These results do not estimate production accuracy.

## Workflow platform

This repository extends [feng-shan-jian/ApprovaPlat](https://github.com/feng-shan-jian/ApprovaPlat) with an employee assistant. The underlying RuoYi, Spring Boot 4, Flowable 8, and Vue 3 platform still supports direct form submission.

| Area | Features |
| --- | --- |
| Design and release | Dynamic forms, BPMN.js modeling and simulation, deployment validation, versions, form and decision snapshots |
| Requests and tasks | Drafts, attachments, claims, returns, withdrawals, transfers, delegation, multi-instance approvals, dynamic approver changes |
| Workflows and integration | Gateways, timers, calendars, SLA, DMN, controlled loops, pool collaboration, HTTP and SQL connectors |
| Access and audit | Object-level authorization, comments, execution history, runtime snapshots, health checks and metrics |

![Dynamic multi-instance workflow designer](docs/assets/readme/workflow-designer.png)

<details>
<summary>View procurement forms, process design, approval history and execution traces</summary>

### Purchase request form

Configure purchase details, amounts, delivery dates, and quotation attachments in the form designer.

![Purchase request form designer: components, canvas, and field properties](docs/assets/readme/form-designer.png)

### Procurement approval process

The process includes an initial procurement review, parallel finance and legal reviews, an amount-based branch, a timer wait, and an archiving subprocess.

![Procurement BPMN designer: parallel reviews, conditional branches, timer waits, and a subprocess](docs/assets/readme/procurement-designer.png)

### Submission form and instance list

Complete a purchase request, then save a draft or submit it for approval.

![Process submission: deployed form snapshot and purchase amount example](docs/assets/readme/process-start.png)

Use My Requests to find applications and check their current step and approval status.

![My Requests: querying complex approval instances and their completion status](docs/assets/readme/process-instances.png)

### Execution trace

This purchase request has an amount of **3,000**. It passes through parallel finance and legal reviews, large-amount approval, and tax review before archiving. Green highlights show the nodes and connections that actually ran.

![Completed procurement approval for an amount of 3000: large-amount branch and actual execution path](docs/assets/readme/procurement-trace.png)

### Approval history

View the handler, elapsed time, claim records, and approval comments for each step.

![Approval history: initial procurement review, candidate claiming, and comments](docs/assets/readme/approval-history.png)

### Dynamic multi-instance approval

The view below shows a dynamic multi-instance approval completed in a real frontend, backend, Flowable, MySQL, and Redis environment. The page reloads the instance state and deployed BPMN, then highlights the path that actually ran.

![ApprovaPlat completed dynamic multi-instance approval](docs/assets/readme/process-trace.png)

</details>

## Manual platform startup

Use the same Java, Maven, Node.js, npm, Docker Compose and PowerShell prerequisites as above. This path starts only the base platform. Use [Quick start](#quick-start) for the Python assistant.

<details>
<summary>Run MySQL, Redis, Java and Vue separately</summary>

### First-time development

Set the existing development environment's connection values in the current PowerShell process.

```powershell
$env:APPROVAPLAT_MYSQL_VOLUME = '<existing volume name, or a new name for first use>'
$env:APPROVAPLAT_MYSQL_ROOT_PASSWORD = '<administrator password for this instance>'
$env:RUOYI_DB_USERNAME = '<development account other than root>'
$env:RUOYI_DB_PASSWORD = '<development account password>'
```

For an existing volume, use its existing credentials. These variables create accounts only when initializing an empty volume. They do not change existing MySQL accounts. Start MySQL 8 and Redis from the repository root.

```powershell
docker compose up -d
docker compose ps
```

When the selected volume is initialized for the first time, MySQL runs the [initialization script](docker/mysql/init.sh). Wait until both MySQL and Redis report `healthy` in `docker compose ps` before starting the application. An existing volume is not initialized again.

Install the frontend dependencies.

```powershell
Set-Location ruoyi-ui
npm ci
```

Open the repository root in IDEA and import the root `pom.xml`. Set the same `RUOYI_DB_USERNAME` and `RUOYI_DB_PASSWORD` in the run configuration, then run `RuoYiApplication` from `ruoyi-admin`. An already running IDEA process does not inherit variables set later in PowerShell. Druid Monitor and the upload directory can use their defaults.

Start the frontend from `ruoyi-ui`.

```powershell
npm run dev
```

Open `http://127.0.0.1:1024`. The clean local baseline account is `admin` with initial password `wang`. Use it for local development and complete password rotation before exposing the service beyond your machine.

### Daily development

Run from the repository root.

```powershell
docker compose up -d
```

Then run `RuoYiApplication` in IDEA and execute the following command from `ruoyi-ui`.

```powershell
npm run dev
```

### Stop and local defaults

Stop the IDE application and Vite, then stop the containers.

```powershell
docker compose down
```

The application and verification share local MySQL at `127.0.0.1:13306/approvaplat`. Supply the application credentials through `RUOYI_DB_USERNAME` and `RUOYI_DB_PASSWORD` in the current process. Compose additionally requires the explicitly approved `APPROVAPLAT_MYSQL_VOLUME` and `APPROVAPLAT_MYSQL_ROOT_PASSWORD`. Initialization is for an approved empty volume only. Never replay it over existing data. Redis uses `127.0.0.1:6379` without a password. The default upload directory is `${user.home}/.approvaplat/uploads`. Database verification also requires the instance registration and explicit per-run opt-in described in [CONTRIBUTING.md](CONTRIBUTING.md).

Druid Monitor is disabled by default. To enable it temporarily, set `DRUID_MONITOR_ENABLED=true`, open `http://localhost:8080/druid/`, and sign in with local username `ap` and password `123456`.

### Upgrading existing data

The runtime reads only v2 workflow artifacts. If an existing database contains v1 deployment resources, stop the application and follow the [artifact migration guide (Chinese)](docs/workflow-artifact-v2-migration.md) to inspect, back up, and migrate them before starting the new version. Do not replay empty-database initialization SQL over business data.

See the [architecture guide](docs/architecture.md) for current module responsibilities and transaction boundaries, and the [verification history](docs/verification-history.md) for completed checks and their scope. Both documents are in Chinese.

</details>

## Production acceptance boundary

- Production fixes `flowable.database-schema-update=false`. Maintained repository SQL and runtime validation provide the schema update path.
- Controlled loops execute business repetition, while standard loops retain XML round-trip support.
- Async executors are disabled by default. Enable them only after validating the database, topology, capacity, monitoring, and execution coordination for timers, SLAs, and background work.
- Validate multi-node operation and failure recovery, shared attachment storage, idempotency and failure recovery for external HTTP/SQL calls, capacity, backup recovery, and long-duration stability in the target environment before production use.

## Development and testing

After running `npm ci` in `ruoyi-ui`, check the assistant contract from the repository root. The second command uses the default Python environment created by the Windows startup script. If you set `ASSISTANT_PYTHON`, use that interpreter instead.

```powershell
node .\bin\verify-assistant-contracts.cjs
& .\.local\assistant\venv\Scripts\python.exe -B -X utf8 -m unittest assistant.tests.test_review assistant.tests.test_draft
```

Run the daily quick checks from the repository root.

```powershell
pwsh -NoProfile -File ./bin/verify-rules.ps1 -Mode Quick
```

`Quick` runs backend local/H2 tests, frontend lint/contracts/build, and architecture and diff checks. It removes external MySQL/Redis test environment variables in the Maven child process. Real MySQL/Redis and browser acceptance require their own modes and prerequisites. Direct `mvn clean verify` still selects database tests from the current environment. See [CONTRIBUTING](CONTRIBUTING.md#验证).

Run these commands to check just the frontend.

```powershell
Set-Location ruoyi-ui
npm run lint
npm run test:contracts
npm run build:prod
```

Tests cover core Flowable workflow chains, transactions, authorization, idempotency and concurrency conflicts, runtime fact reuse, frontend request contracts, and browser scenarios for drafts and workflow observation. See [CONTRIBUTING](CONTRIBUTING.md#验证) for H2, optional MySQL, and browser prerequisites and coverage limits.

## Technology

| Area                  | Technology                                             |
| --------------------- | ------------------------------------------------------ |
| Assistant             | Python, FastAPI, LangGraph, SQLite, MCP, DeepSeek |
| Backend               | Java 17, Spring Boot 4.0.6                             |
| Workflow and decision | Flowable 8.0.0 Process / DMN                           |
| Data                  | MyBatis, MySQL 8, Redis                                |
| Frontend              | Vue 3.5.26, Vite 6.4.3, Element Plus 2.13.1            |
| Designer              | BPMN.js 18.22.0                                        |
| Rules and connectors  | CEL, JSqlParser, controlled Java / HTTP / SQL          |
| Observability         | Spring Boot Actuator, Micrometer, Prometheus           |
| Verification          | JUnit Jupiter 6.0.3, frontend contract tests, browser E2E, production builds |

## Repository layout

```text
ApprovaPlat/
|- assistant/    Python assistant, LangGraph, tools and tests
|- deploy/       Windows startup, shutdown and schema scripts
|- pom.xml       Maven reactor entry point
|- ruoyi-*/      Spring Boot backend modules and Flowable domain module
|- ruoyi-ui/     Vue 3 frontend, workflow designer, and frontend tests
|- sql/          Database baseline, business schema, and menu permissions
|- bin/          Formal verification, environment registration, and artifact migration tools
`- docs/         Architecture, verification, migration guides, and README image assets
```

## Contributing

Issues and pull requests are welcome, especially when they bring a real approval scenario, migration problem, or hard-earned lesson into the project. For bug reports, include the environment, reproduction steps, expected behavior, and actual behavior. Feature requests can describe a specific approval scenario.

See the [contribution guide (Chinese)](CONTRIBUTING.md) for development conventions, verification commands, and pull request requirements.

For a new BPMN element or approval action, explain how it is edited, how it runs, who may use it, where its data is stored, what remains after failure, and how it will be tested.

## Upstream projects and license

ApprovaPlat builds on open-source projects including [RuoYi-Vue](https://github.com/yangzongzhuan/RuoYi-Vue), [Flowable](https://github.com/flowable/flowable-engine), and [bpmn.io](https://github.com/bpmn-io/bpmn-js).

The [MIT License](LICENSE) retains the original copyright notice.
