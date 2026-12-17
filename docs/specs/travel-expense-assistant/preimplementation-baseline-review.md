# ApprovaPlat V1 审批助手实施前基线审查

2026-12-17 执行顺序调整见[正式计划 §9](verification-plan.md#implementation-stages)。本页保留原始评审。

**2026-12-02 · 可以启动 T0。** 产品边界、工具契约、会话与恢复、模块归属和验收路径可以互相追溯。本次审查未发现需要重新签收的设计冲突。T0 的隔离环境、账号、数据使用范围及原工作台对照仍需实际准备；T1 的准入条件见[验证计划](verification-plan.md#t0-handoff)。

## 1. 文档清单及采用顺序

产品行为和验收结果以 `spec.md` 最新有效 DEC、AC 为准，技术实现以 `design.md` 同一主题最后有效的签收决定及其引用的专项为准。机器契约决定线上可传的字段、方向和形状；跨消息配对、对象权限、事务及恢复条件还须遵循对应专项。正式材料之间如出现无法由签收记录解释的差异，应记录具体字段、决定编号与影响，交由负责人裁决。原平台源码能证明已有能力；上线结论还需要目标环境的运行证据。

下表按仓库中的原文件名列全审批助手规格目录。表中的实验结果已写在对应 Markdown 正文，包内同时提供脚本。

| 文件 | 职责、状态及关联 |
| --- | --- |
| [spec.md](spec.md) | 产品依据。DEC-004～016 和 AC-01～14 定义员工可见行为、范围和验收。第 6 节保留换版后旧内容复用、仅停用无新版等未约定行为。 |
| [design.md](design.md) | 技术决定账册，TDEC-001～036。包含决策演进；同一文件里的旧 Case 段落带有替代决定说明。 |
| [detailed-design.md](detailed-design.md) | 实施主文档。第 2 章对应工具契约，第 3～6 章规定合法动作、受控入口、身份／Registry、Executor，第 7 章是正式代码模块归属。可折叠的旧建稿契约仅供追溯。 |
| [state-schema-review.md](state-schema-review.md) | 已签收的 State v2 字段含义、所有者、写绑定和业务回执的边界，配合机器 Schema 阅读。 |
| [application-state.schema.json](application-state.schema.json) | 唯一现行 Application State 结构。根为 `schemaVersion` 和 `messages`。 |
| [context-assembly-review.md](context-assembly-review.md) | 已签收的模型请求投影、历史许可、容量与工具消息配对；同时保存协议、用量及语义实验。第 5 节的小窗口裁剪是历史对照。 |
| [tool-contracts.json](tool-contracts.json) | 11 项 MCP 业务工具的机器契约，内含 11 组输入／输出 Schema、4 份单列的受控写模型投影和局部定义。5 项读工具复用签收输入。2 项内部工具仅供程序。 |
| [handle-review-request.contract.json](handle-review-request.contract.json) | 单独签收的 Harness 本地控制工具。定义模型输入、5 个用途、目标绑定和结果语义。全权限时模型最多见 9 项 MCP 及 1 项本地工具。 |
| [agent-loop-langgraph.md](agent-loop-langgraph.md) | 已签收的主图、四类入口、执行证据与交付。TDEC-034/035 落实 `sessionId = thread_id` 与 M/P/X/F。 |
| [runtime-control.md](runtime-control.md) | TDEC-036 的预算、检查位置、停止、冷恢复实验及联合门槛。数值是实施校准起点。 |
| [verification-plan.md](verification-plan.md) | 正式 AC 矩阵、专项故障窗口、T0～T7 交付和依赖。已运行的实验有独立标注。 |
| [architecture-convergence-review.md](architecture-convergence-review.md) | 全局架构收敛的理由、组件／时序图及状态对象对照。记录评审时的备选项，最终机制落在 TDEC-033～036。 |
| [architecture-convergence-review.html](architecture-convergence-review.html) | 上述收敛稿的离线图示阅读版，沿用同一权威顺序。 |
| [architecture-views.md](architecture-views.md) | 早期三视图。工作台直接连 Python、按单笔申请画状态等内容仅解释历史，实施读现行图。 |
| [agent-state.schema.json](agent-state.schema.json) | 历史候选 Schema，含已撤销的 CaseBinding。保留作差异对照，不作为代码生成或验收输入。 |
| [experiments/deepseek_protocol_probe.py](experiments/deepseek_protocol_probe.py) | 协议实验。真实 SDK 的回环编码和外部服务接受是两类证据；结果见 Context Assembly 第 3 节。 |
| [experiments/context_budget_probe.py](experiments/context_budget_probe.py) | 合成的小窗口反例。解释截掉调用组或丢失目标的后果。结果见 Context Assembly 第 5 节。 |
| [experiments/context_token_probe.py](experiments/context_token_probe.py) | 容量采样。固定历史 8 个能力名称，离线构造样本，带 `--live` 才计量。历史服务端 usage 见 Context Assembly 第 6 节。 |
| [experiments/read_file_content_probe.py](experiments/read_file_content_probe.py) | 虚构附件的本地解析、可选 POI 验证及模型实验。结果和一个未通过的留存场景见验证计划的附件专项。 |
| [experiments/langgraph_recovery_probe.py](experiments/langgraph_recovery_probe.py) | 跨进程 SQLite 冷恢复对照，四组结果见 Runtime Control 第 4 节。 |
| 本审查稿 | 外审包索引、源码与证据盘点、T0 就绪结论。签收内容继续由以上对应正式文档维护。 |

**仓库级及仓库外材料**

| 文件 | 用途与外审处理 |
| --- | --- |
| [CONTRIBUTING.md](../../../CONTRIBUTING.md) | 开发与测试入口，已加入审批助手编码导航和证据规范。根 README 已指向此文件；工作区未发现现成的 AGENTS.md。 |
| [README.md](../../../README.md)、[README_EN.md](../../../README_EN.md)、[deploy/README.md](../../../deploy/README.md) | 原平台启动、环境及本地部署指南。外审副本保留路径，仅中英文根 README 各省去一行本地默认登录信息。部署说明描述当前平台。 |
| [docs/architecture.md](../../architecture.md)、[docs/verification-history.md](../../verification-history.md)、[docs/workflow-artifact-v2-migration.md](../../workflow-artifact-v2-migration.md) | 分别是原平台模块边界、历史测试证据和旧部署资源迁移指南。用于判断可复用范围与回归面。 |
| [sql/baseline-files.txt](../../../sql/baseline-files.txt)、[LICENSE](../../../LICENSE) | 平台空库脚本顺序索引和仓库许可。外审包只提供 SQL 文件名清单。 |
| 工作区上级的《FlowAgent_项目改造方案.docx》 | 早期立项背景，含 RAG、采购审查、P0～P2 及长任务设想。已核对内容，目录中登记，外审包省略原件。它的优先级与验收阶段不能替代已签收 DEC 或 T0～T7。 |

外审包按仓库相对路径白名单取自本次工作树。审查时 Git HEAD 为 `971d229`，规格目录尚未纳入该提交。交接以本包文件摘要定位本版；单独检出该提交不能还原本次设计。每个交付文件可按包根 `SHA256SUMS.txt` 核对。两份根 README 的摘要对应其外审副本。源码定位、原仓库截图、测试脚本和构建命令仍保留原引用，跟踪到文件或运行集成测试时需使用完整仓库。

## 2. 一致性检查与处置

| 可能误用的设计 | 已核对的现行依据及处置 |
| --- | --- |
| Case、CaseBinding、常驻焦点和四根 State | TDEC-012/013 已撤销。对照 State 两根字段、11 项 MCP 实际输入及模型投影。给 TDEC-005/006/007/011 原文就地标注历史边界，第 2 章旧建稿示例仍收在历史段。 |
| 单独发 Thread ID、应用层 Thread 表 | TDEC-034 与主图一致。Java 的全局稳定会话主键直接定位 Checkpoint，读取前先验事件和 Session 访问权。断线、登录变化或新 Run 不改变同会话键。T1/T2 对照数据库唯一性和串读。 |
| 原登录 Token 转发、独立审批 Token、兑换码或 mTLS | 第 5 章只实施方案 C。Java 认证首方服务，根据已交付事件恢复原登录，检查现权及对象。A/B 是对比项。已澄清工作台事件交付属于待建能力。 |
| 按模型顺序机械执行、通用 DAG 或并行调度 | TDEC-031/033/035。P 先检查同批的实际前置，X 串行外发，结果按原 ID 配对。普通写与撤回／关闭共用写前绑定；已将 State 字段说明同步至此扩展。 |
| Python 维护业务状态、固定办理图或按钮等待节点 | TDEC-030/035。模型选动作，Java 裁决目标对象，Flowable 推进正式实例。M/P/X/F 编排推理与执行，普通补问即 END。收敛图的业务状态说明和早期视图有历史标记。 |
| 以恢复授权首发、超时自动重提／即时查／轮询 | DEC-009/012、TDEC-029/031/036。只接受已展示的有效卡片上的真实点击。正式提交与普通写重试分开，后续合法相关事件才可按原 Operation 核对。 |
| 模型伪造可信参数或旧样本限定工具数 | 第 2 章总述已对齐机器契约，业务目标和适用的原版本可由模型提议，程序核验并冻结；员工身份、原键及授权由程序绑定。历史容量探针此前对当前目录报 8 项断言失败，已固定采样名称。重测采用现行字段定义，不能逐 token 复现旧版本 Schema 的历史结果。 |

本轮用仓库已有的 Ajv 离线编译 22 份业务入出参、4 份模型专用投影、控制工具模型输入和 State v2，校验局部引用可解析。对照了详设中 47 个现行输入／输出例子或嵌入 Schema，另按用途识别 3 个历史 Case 示例、1 个内部 context 示例和 1 个执行绑定示例。抽检合法／非法 State、撤回缺 Review、非法提交用途和模型伪造稳定键。这些检查覆盖结构；员工语义、对象归属和数据库并发需另行实测。

## 3. 实施范围与数据归属

| 端或存储 | 已有并复用 | 本期新增或修改 |
| --- | --- | --- |
| Java · ruoyi-admin / ruoyi-framework | 现有登录过滤器、TokenService、SysPermissionService、原工作台和工作流控制器。现有 Redis 保存原登录。 | 新增应用 Session、员工输入交付、原登录恢复及当前权限视图；Java 侧 MCP 注册／发现／调用和私有事件回传，逐请求校验服务身份、事件、Session、权限及对象。展示、点击与普通消息分别登记。 |
| Java · ruoyi-flowable | 复用部署定义查询、表单快照、WorkflowProcessDraftService、WorkflowAttachmentService、WorkflowProcessStartService、实例查询、Flowable 及原权限与版本检查。 | 补完整候选与表单投影、草稿局部写及幂等回执、无栏位暂存、归栏／改栏、审阅预检与冻结、回执只读取回。改原页共用的保存、删稿和提交路径，保护待归栏项与原草稿版本。接入 A 登记、B 提交、C 明确拒绝／关闭的锁与事务。 |
| Python · 拟新增同进程服务 | 原生 LangGraph 图、Checkpointer、MCP Client 与模型协议。仓库的五个实验脚本仅供取证。 | 员工事件入口、Session 串行、State reducer、Context Assembly、Registry、受限的本地控制工具、Executor、M/P/X/F 与 Runtime Control。图外受控点击首发，图内只交付已确认或明确未知的事实。 |
| Vue · ruoyi-ui | 既有工作台 `src/views/index.vue`、工作流表单渲染、附件、草稿编辑与“我的流程”详情。 | 在原工作台加入对话、真实上传与纠正、审阅卡和结果；渲染成功回报展示，确认按钮生成真实事件。重显按稳定结果引用，旧卡和失联状态按 Java 事实呈现。 |
| 业务库、附件与原生 Checkpointer | MySQL 已有 `wf_process_draft`、`wf_attachment`、`wf_attachment_upload`、部署及 Flowable 实例／历史表，已有私有附件存储。原 `wf_runtime_event_request` 是流程运行事件。 | 业务侧持久化会话／事件与交付、Review 快照及展示点击关联、独立 Operation、普通／控制写的原键回执和必要附件关联。Session 主键跨员工唯一，Review 与 Operation 独立，按 Review 唯一关联提交。逻辑记录的物理拆表留给实现。原生 Saver 保存 Thread 消息、同步写绑定与已用机会，T2 验所选持久后端。 |
| 部署与外部依赖 | 当前本地脚本提供 Vue／Java 回环服务，Compose 提供 MySQL／Redis。原页及原启动服务继续可独立使用。 | 接入首方 Python、模型端点、持久 Saver、Java/Python MCP SDK、私有 HTTPS 和按方向配置的服务凭据，检查代理路由与请求头隔离。按附件形态接入解析／页图能力。SQLite 是冷恢复探针的后端，生产选型以 T2 实测为准。 |

源码核查覆盖原模块和 POM、Vue 源目录、部署配置及 SQL。可从 `WfProcessController`、`WfProcessDraftController` 看原权限，从 `WorkflowProcessDraftService`、`WorkflowProcessStartService` 看原提交入口，从 `sql/flowable/business/` 看业务表。现有原页提交及运行事件不能直接证明助手的原键回执、Review 快照、事件委托或跨端原子性已经实现。源文件定位和责任交接集中在[详细设计第 7 章](detailed-design.md#implementation-ownership)。

## 4. 实验证据与关键风险

| 证据强度 | 实际观察 | 边界与验证阶段 |
| --- | --- | --- |
| 真实 SDK 与模型协议，已有实测 | 六组配对用例中正常、UNKNOWN、迟到和同批场景均为 HTTP 200，漏配及重复配对均为 400。回环试验表明 SDK 会发出错误形状。 | SDK、模型模式和样例均限定。T2 验真实适配器逐 ID 配对、历史许可和残缺流零分派；T7 验错误目标、误触发、漏触发。见[协议实验](context-assembly-review.md#真实模型最小实验)。 |
| 真实用量与语义对照，已有实测 | 10 次容量请求，历史最大样例为 116,066 输入 token；9 次来源提示对照中，正文伪造 F99 的三种提示均发生误判。本轮仅离线重建容量探针 10 组样本。 | 当时为 8 工具、合成历史、两种部署表单。实际完整工具集合、复杂表单、耗时及质量需 T2/T7 回放。容量不足保留历史并明示；证据缺失时不能凭模型自行授权。 |
| 真实文件库／模型配合夹具，已有实测 | PDFium 页图和 POI 读取虚构样本，真实模型能区分同名 PDF；空白 F19 未随稿留存，AC-03 未过全链路。本轮离线复跑文件夹具，3 张图片输出的断言通过。 | Java 权限、原件、待归栏跨轮留存、失败清理及原页对账为 T4/T5；模型效果在 T7 复核。[附件实验及限制](verification-plan.md#read-content-check) |
| 原生 LangGraph + SQLite + 模拟外发，本轮冷复跑 | 无保护 2 次、提交保护 1 次、普通写含唯一重试 2 次。复用同一 X 时 C7/K7 初发及重试各一次，随后 C8/K8 初发一次，逻辑机会序号为 1、1、2。小窗口反例也离线通过。 | 无生产库或 Java 事务。T2 在真实 Saver 验同步步、唯一处理者、原事件不重复；T3 验原键、版本和原子回执；T5/T6 验点击与丢回执后实际出站计数。[冷恢复结果](runtime-control.md#runtime-checks) |
| 原平台测试记录与静态源码 | 原平台已有 H2/MySQL/Redis、浏览器和事务回归记录。本轮静态核查工具、契约、示例、源入口及表，不使用真实员工数据。 | T1 必须确认两名员工和不同 Run 之间传递隔离、代理隔离、原登录撤权；T7 复跑原入口。平台历史通过率不能外推到助手。 |

**会影响架构成立的验证**有四项。T1 若无法从可信交付事件恢复当前员工且隔离网页代理，停止依赖该路径的 MCP 联调。T2 若实际 Saver 或部署拓扑不能证明先持久化后外发及同会话唯一接管，暂停受影响的写。T3 若原键与业务写不能原子提交，不接受重试路径；私有读取路径不足时只补签收范围内的最小只读入口。T5/T6 若 Flowable 启动、草稿、附件及 Operation 无法在承诺的边界内提交或明确回滚，须先报告事务证据，不能将登记 A 当作成功，也不能靠 Python 自动重发补救。各项先做签收范围内的最小验证。

## 5. 分阶段就绪与交接

| 阶段与依赖 | 本阶段可运行的成果 | 可观察的退出判据 |
| --- | --- | --- |
| T0 · 无 | 在隔离环境执行契约检查并重取两名员工的原页基准；形成样本、权限差异、观测办法和数据使用范围。 | 版本／摘要、检查结果、员工差异和按部署的基准可复现，具备对 T1 真实只读结果作比较的条件。 |
| T1 · T0 | Java 私有 MCP 与 Python Registry/Client，按可信员工事件发真实只读请求。 | 与各自原页全分页对照一致；撤权及错误 Session 被拒，跨员工／Run 无串用，故障不会返回假空集。 |
| T2 · T0；真实工具联调依赖 T1 | 同一主 Thread 接入真实模型适配、原生 Saver、Java 交付及 Vue，执行新输入、重投、补问与冷恢复。 | 单活动 Run、每个可接纳 Call 一项协议结果、恢复后已用机会未增加、越权历史零外发；强制耗尽预算后收尾。 |
| T3 · T1；客户端联调依赖 T2 | 用真实 Java/MySQL 建稿、读稿、局部写，在断点处重试和只读找回回执。 | 同键同载荷最多一次业务效果，异载荷被拒，原页并发改值不被覆盖；失权和未命中不能触发回写。 |
| T4 · T3、T0 文件数据使用范围 | 对获准测试附件执行上传、按需读、归栏、改栏与原页重开。 | AC-03/04 真实文件可复核，同名文件可区分，待归栏项保留，失败后原件与版本一致。 |
| T5 · T2、T3；含附件的整体验收依赖 T4 | 展示有效卡、真实点击、登记 Operation、执行／拒绝／关闭并核实 Flowable 实例。 | 文字、过期或已改版的旧卡零发起；两次真实点击同一 Review 只对应一笔原操作；实例与随单／排除件一致。 |
| T6 · T5 | 实际注入预留后、请求在途、已提交未得回执三个窗口故障。 | 相关新访问前额外提交、即时查、轮询各为零。新事件只查原 O，未决关闭与迟到提交互斥，其他草稿可办。 |
| T7 · T1～T6 | 在隔离环境从 Vue 到 Flowable 跑真实业务场景、模型评估和原页回归。 | AC-01～14 逐项留证，AC-08 覆盖该员工范围内完整部署集合。未覆盖、跳过和失败单列。 |

阶段的开发责任、详细用例及证据要求沿用[验证计划](verification-plan.md#implementation-stages)。T0 具体操作和进入 T1 的条件见[T0 交接](verification-plan.md#t0-handoff)。后续编码 Agent 从[贡献指南](../../../CONTRIBUTING.md)进入当前阶段，先尝试局部适配或故障试验。真实实现若迫使改变已签收的授权、事务或恢复保证，凭复现证据和编号提交裁决。本轮完成基线审查及外审归档，正式 T0 工作仍待启动。
