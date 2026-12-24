# 员工审批 Agent 技术详细设计

> **现行范围 · 2026-12-20**　以 [TDEC-037](design.md#tdec-037) 和 [v2 工具契约](tool-contracts.json) 为准。涉及附件办理、排除或撤回的早期示例仅供溯源。保留原有元数据权限、字段保护与无附件检查。实施门槛统一见[当前矩阵](verification-plan.md)。
**V1 详细设计已于 2026-12-02 整体签收并结项。** [Spec](spec.md)和[架构决定](design.md#12-tdec-004-自主审批-agent-的边界已确认)是基线。本文只设计怎样落实已有要求。关键词检索、可选的流程资料召回，都只能在 DEC-014 范围内的本人候选中工作；不把政策问答、建模或审批人办理扩入 V1。

**签收记录。** [最小 State](state-schema-review.md) 与 [Context Assembly](context-assembly-review.md) 已完成设计评审，历史复用适用[产品 DEC-015](spec.md#2-已确认的产品决定)。[TDEC-028](design.md#tdec-028) 整体签收 [prepare_review](#prepare-review)，[TDEC-029](design.md#tdec-029) 联合签收 [submit_reviewed](#submit-reviewed) 与 [get_submission_result](#get-submission-result)，Tool Contract 章节已结项。 [TDEC-030](design.md#tdec-030) 已整体签收[第 3 章](#action-validation)，[TDEC-031](design.md#tdec-031) 已签收[第 4 章确定性子流程](#controlled-subprocesses)，[TDEC-032](design.md#tdec-032) 已整体签收[第 5 章](#mcp-registry-identity)。[TDEC-033](design.md#tdec-033) 已签收[第 6 章](#tool-executor)。[TDEC-034](design.md#tdec-034) 签收会话标识，[TDEC-035](design.md#tdec-035) 与 [TDEC-036](design.md#tdec-036) 分别记录主图及运行控制的联合签收。实施交接见[代码归属](#implementation-ownership)及[验收计划](verification-plan.md#implementation-stages)。

### 现有源码证据与缺口

| 证据 | 能复用什么；不能据此假设什么 |
| --- | --- |
| [流程控制器](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessController.java#L118)、[定义查询](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L124) | `GET /workflow/process/list` 检查 startList 权限并按当前身份分页，`getProcessForm` 需要 start 权限并返回部署快照及办理人要求。流程名称、标识、分类不是流程用途知识库；查询失败或仅看部分页不等于“无匹配”。 |
| [草稿控制器](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessDraftController.java#L64)、[服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L146)、[Mapper](../../../ruoyi-flowable/src/main/resources/mapper/flowable/WfProcessDraftMapper.xml#L58) | 有本人列表、详情、创建、保存、删除、提交。列表仅含活动草稿；按 ID 可取本人已提交草稿，已删除不当作可继续编辑。保存的是完整字段集，使用 revision 比对；不能把局部补丁直接传给它。已提交记录存在清理路径，不能永久依赖草稿 ID 作唯一回执存储。 |
| [提交 DTO](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/dto/WorkflowProcessDraftSubmitRequest.java#L16)、[提交事务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L300)、[正式启动校验](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessStartService.java#L91) | 现有请求为 expectedVersion、businessKey、variables、multiInstanceUserIds；同一已提交草稿直接返回已有实例，活动草稿锁内复核、正式启动并标记提交。没有“是哪次助手授权创建”的输入；返回已有实例并不能证明本次操作成功创建实例。 |
| [字段校验](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowStartVariableValidator.java#L159)、[发起要求投影](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/task/WorkflowStartMultiInstanceContract.java#L41) | 草稿与正式提交的必填检查不同。Java 已从部署模型提取发起时必须选人的节点。助手只据此判断范围，正式提交仍走平台校验。 |
| [附件控制器](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfAttachmentController.java#L58)、[附件服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/attachment/WorkflowAttachmentService.java#L705) | 既有上传需要 fieldName；绑定验证所有者、状态、栏位和草稿。支持一栏多份，不等于支持无栏位暂存或跨栏改放。不要只移动表单里的附件 ID。 |
| [工作台](../../../ruoyi-ui/src/views/index.vue#L20)、[浏览器请求](../../../ruoyi-ui/src/utils/request.js#L43)、[登录过滤器](../../../ruoyi-framework/src/main/java/com/ruoyi/framework/security/filter/JwtAuthenticationTokenFilter.java#L34)、[流程身份解析](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/identity/WorkflowIdentityResolver.java#L57) | 当前网页使用已有登录凭据，服务端恢复 Spring Security 身份，再解析当前员工。未在检查的工作流控制器及模块依赖中发现已可用的审批 MCP Server、助手委托或审阅凭据接口。下面都按新增设计；未连接运行中的员工账号或数据库核实配置。 |

## 1. Agent State Schema（TDEC-013 已签收）

每个 Session 的输入串行，主 Thread 直接使用 Java 已核验的审批 `sessionId` 作为 `thread_id`。State v2 只有 schemaVersion 与 messages，流程确认保留原话与相关候选、推荐证据，Java 持有真实草稿、文件、Review 和 Operation。普通写绑定归原工具调用，确定回执按同一调用保存一次。见[会话主键与恢复配置](agent-loop-langgraph.md#session-thread-id)、[字段与来源](state-schema-review.md)及[正式 JSON Schema](application-state.schema.json)。

## 2. 工具清单与 Tool Schema

### 工具提议与执行的职责

员工说“我坐高铁去杭州出差，回来想报车票”。助手需要知道他能用哪些流程，才能决定推荐还是追问。工具给出平台能够证明的事实，或执行一个边界明确的动作。每项契约要交代业务目的、模型能给的参数、程序绑定的参数、成功回执、空结果和失败的区别。参数形状合格后，仍由 Java 校验本人权限与当前对象状态。

```mermaid
flowchart LR
    M["LLM 在本轮可见工具中提议动作"] --> H["Harness 校验目标归属、事件冲突与参数"]
    H -->|"普通写入由 Harness 固定 writeBinding"| C["MCP Client"]
    H -->|"获准的普通查询"| C
    E["可信授权事件，或原申请的查询及依赖动作"] --> P["程序检查触发条件"]
    P -->|"内部提交或按需核对"| C
    C <-->|"MCP 调用与结果"| J["Java 工具入口与业务服务"]
    C -->|"可供推理的结果"| H
    H --> M
```

MCP Client 可以发现工具并发起调用。Harness 按 MCP 实际能力、应用模型侧契约和当前员工的工具级授权组装工具集合。同一能力与授权范围内集合稳定，具体对象的状态在执行时检查。按 TDEC-011，LLM 理解指向、选择办理事项并提议动作，语义有歧义时追问。Harness 校验真实对象归属、已限定动作的可信事件、执行前置条件及有确切证据的冲突，持久化实际请求并管理调用与恢复。Java 负责最终权限、业务规则和事务执行。各受控写工具按需要绑定真实目标、原版本或稳定请求键。普通写入按平台回执反馈实际事项和结果，正式提交仍依赖 Review、可信授权、版本校验和 Operation。模型可按各工具契约提议业务目标与所依据的 expectedRevision。Harness 核验其来源并冻结原值。requestKey、可信事件元数据与正式提交授权由程序绑定，Java 独立验权及校验。工具目录中的 access 是本项目的策略标签。[MCP 工具协议](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

以下为 MCP 业务工具分类。Harness 另按 [TDEC-031](design.md#tdec-031) 投影本地控制工具及获准用途。

| MCP 契约分类 | 谁能发起 | 项目中的例子 |
| --- | --- | --- |
| 模型可见的查询（agent） | LLM 可提议，Harness 以员工身份请求 | 列可发起流程、读选定的部署表单、读取本人草稿。 |
| 模型可提议的受控动作（guarded） | LLM 给出业务意图，Harness 与 Java 分别检查执行条件 | 创建或局部修改草稿、准备待展示的 Review。准备审阅可能建立记录，员工授权仍是独立事件。 |
| 程序内部工具（internal） | 由受信入口或程序的动作校验触发，独立于模型提议工具的通道 | 可信授权才可提交。员工查询原申请或执行依赖其状态的动作时，程序按原 Operation 核对。核对虽只读，触发时机仍受 DEC-012 约束。 |

**粒度建议。** 每项工具应有一个能单独判断成功的业务结果。列候选与读取某份表单可以分开，很多查询无需加载整张表单。改杭州金额则适合一次完成，Java 适配层负责保留其他字段和附件、以原版本保存；若把整表重建交给模型，一次遗漏可能清掉原值。现有草稿删除、管理员运维和工作台文件二进制上传都有原入口，V1 工具目录只取办理所需的能力。[表单查询](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L160) · [现有草稿保存](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L225) · [附件入口](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfAttachmentController.java#L58)

<a id="list-startable-processes"></a>

### 第一项工具 · list_startable_processes（契约已确认）

**已确认。** TDEC-008 确定一次查询返回当前员工在给定条件下的完整可发起候选，按 DEC-014 排除要求发起人选人的部署，无法取全时说明原因。Java 增加 MCP 适配并复用已有查询，工作台仍分页。工具只读，LLM 自主决定继续查询、推荐或澄清，员工确认流程。本节工具名、description、三项可选输入、六字段摘要和两种互斥返回结构已确认。[决定记录](design.md) · [完整 inputSchema 与 outputSchema](tool-contracts.json)

**工具名**为 `list_startable_processes`。模型使用以下已确认的 description。

> 查找当前员工有权发起、无需发起人手动选人的最新激活流程。传 {} 查询全部，也可按名称、标识或业务分类组合筛选。成功返回该范围内的完整摘要。若已核实匹配的可发起定义全部要求发起人选人，返回范围原因。无法取全或判定范围时返回查询错误。员工确认最终选择。

#### 输入

三个属性均可省略，`{}` 查询全部；同时提供多个条件时取交集。模型和 Java 共用封闭的参数对象，传入 userId、角色、页码、页长或任意额外属性均拒绝。该工具无需草稿、Case、员工提交授权或普通写入的 writeBinding。

| 属性 | 类型与约束 | 对应平台语义 |
| --- | --- | --- |
| processName | 可选 string | 名称片段，按平台的 LIKE 语义筛选 processName。 |
| processKey | 可选 string | 流程业务标识片段，同样使用 LIKE。适用场景为已知标识或片段。 |
| category | 可选 string | 正式部署的业务分类编码，精确匹配。 |

提供的字符串长度须为 1～255，且含非空白字符。省略可选条件即可表达无筛选。工具拒绝 null 和纯空白，以免误发宽查询。Java 去除首尾空格后仍按平台的 255 个 UTF-16 单元上限复核（JSON Schema 的 maxLength 按 Unicode 码点计）。既有平台查询允许将空白视为省略，这是工具入口有意收紧之处。匹配和排序沿用平台，不增加自然语言关键词解析。[查询 DTO](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/dto/WorkflowStartableProcessQueryDto.java#L10) · [长度与规范化](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessQuerySupport.java#L141) · [组合查询与顺序](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L343)

#### 输出与来源

已确认的 outputSchema 允许两种互斥对象。成功只含必填 items 和 total；工具执行失败只含必填 error。每条摘要的六个字段均须出现。保留 Java 字段名 processKey、processName，便于与输入和 Java 视图对照。

| 字段 | 类型与用途 | 数据来源 |
| --- | --- | --- |
| items | array，允许空；按平台定义标识、定义 ID 顺序列出全部 V1 可办理结果 | 当前身份的 listStartableForExport(filter) 完整查询视图，在本人资格过滤后按实际部署检查发起要求并确认取全。 |
| total | integer ≥ 0，帮助 Agent 理解候选数；须等于 items.length | 适配层从完整集合派生，此值只计当前条件下属于 V1 且可发起的定义。 |
| definitionId | 非空 string，用于精确引用该版本 | WorkflowStartableDefinitionView.definitionId ← ProcessDefinition.getId()。 |
| deploymentId | 非空 string，与 definitionId 配对定位已部署表单 | 同名视图字段 ← ProcessDefinition.getDeploymentId()。 |
| processKey | 非空 string，业务标识，可区分同名流程 | 同名视图字段 ← ProcessDefinition.getKey()。 |
| processName | 非空 string 或 null，员工可读的名称 | 同名视图字段 ← ProcessDefinition.getName()；缺失或纯空白映射为 null，保留这条候选。 |
| category | 非空 string 或 null，用于归类与辨认 | 视图 category ← 对应 Deployment.category。平台将空值及形似绝对 URI 的值转成 null。 |
| version | integer ≥ 1，标识平台定义版本 | 同名视图字段 ← ProcessDefinition.getVersion()。 |
| error.code、error.message | 错误枚举及非空、可安全展示的原因 | 由 MCP 适配层映射，详见下文。这些是适配层的工具错误码。 |

既有视图还提供 deploymentTime，本工具省去该字段；部署时间不能证明某流程更适合员工的事项。若必要标识缺失或结果不能通过契约校验，整次查询失败，不能丢掉坏记录再报成功。[Java 摘要视图](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/vo/WorkflowStartableDefinitionView.java#L16) · [投影来源](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L483) · [业务分类规范化](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessQuerySupport.java#L69)

**范围判断。** 在 Java 端对有权发起的定义使用同一部署的 WorkflowStartMultiInstanceContract.describe。已核实为空即允许，非空即排除。混合结果仅返回范围内摘要；当前条件命中至少一个本人可发起的定义且全部要求发起人选人时，返回 STARTER_SELECTION_REQUIRED，只说明该查询范围内的已知原因。查询不到本人候选仍返回空集合。加载或解析失败按完整性或服务错误处理，不伪装为空或范围外，也不透露未授权定义。列表服务的摘要本身没有选人标志，需要添加助手侧适配。[部署判定依据](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/task/WorkflowStartMultiInstanceContract.java#L55)

#### 调用与结果示例

以下为业务参数和 MCP structuredContent。示例的流程名称、分类和 ID 都是虚构值。成功分支的 MCP isError 为 false，错误分支为 true。

**正常。** 输入 `{"processName":"报销","category":"finance"}` 得到本次条件下的完整摘要。

```json
{
  "items": [
    {"definitionId":"travel:2:def-17","deploymentId":"dep-9","processKey":"travel","processName":"差旅报销","category":"finance","version":2}
  ],
  "total":1
}
```

**无匹配。** 对 `{"processName":"交通费"}` 得到下列成功结果。可以放宽条件或以 `{}` 查询其他可见名称；仅可据此判断本次筛选为空。无筛选且工具成功时，空集才表示当前没有可见的可发起候选。

```json
{"items":[],"total":0}
```

**权限不足。** 工具调用已到达 Java，但员工缺少列表权限。不能由此推断平台有几个流程。

```json
{"error":{"code":"PERMISSION_DENIED","message":"当前账号没有查询可发起流程列表的权限。"}}
```

**范围过大。** 当前筛选下的基础定义数在员工发起资格过滤前已超过平台 10,000 条扫描上限。这也可能发生在员工本人只有 100 个可发起流程时。

```json
{"error":{"code":"QUERY_TOO_BROAD","message":"当前查询范围超过平台扫描上限，请按流程名称、标识或业务分类缩小范围。"}}
```

其余工具错误码为 INVALID_FILTER（非法字段或值）、RESULT_INCOMPLETE（分块扫描提前结束、缺失必要数据，或无法把完整集合交给调用方）和 QUERY_UNAVAILABLE（服务不可用等查询失败）。已确认超限才能映射为 QUERY_TOO_BROAD。现有超限异常是一般 ServiceException/400，实施时须能稳定区分原因，可局部补充分类依据；不能把任意 400 判成范围过大。入参非法也可能先被调用框架拦下。认证层拒绝、无效协议请求、连接中断按各自层级报告，不伪造成功或空集合。

#### 模型与 Java 分别看见什么

```mermaid
flowchart LR
    M["模型 · 工具名、说明、筛选参数"] -->|"一次调用提议"| H["Harness · 校验参数并使用受信员工委托"]
    H -->|"tools/call · 同一份业务参数"| J["Java MCP 入口 · 核实身份和 startList 权限"]
    J --> Q["已有领域服务 · 完整扫描、按发起资格过滤"]
    Q --> S["助手适配 · 按实际部署排除要求发起人选人的定义"] --> J
    J -->|"完整集合或具体错误"| H
    H -->|"核实后的 Tool Result"| M
```

MCP tools/list 提供该工具的 name、description、inputSchema、outputSchema。Harness 将名称、描述与输入约束投影给模型，并按 outputSchema 校验和解释返回；本地 access=agent 表示模型可以提议该调用。JSON 参数仅包含三个可选业务筛选；凭据由受信调用边界传递。无需为这个只读工具产生幂等键。工作台列表权限为 workflow:process:startList，Java MCP 入口需执行等价检查，同时复用完整集合服务的身份与逐定义资格过滤。已有 HTTP 导出控制器另外要求 startExport；复用领域查询不调用导出接口，也不产生导出文件。[列表权限](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessController.java#L118) · [导出入口](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessController.java#L259) · [完整集合服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L142)

服务结果在 CallToolResult.structuredContent 中携带上述对象，content 中可提供同一对象的文本序列化以兼容客户端；Harness 将一个结构化结果交给模型即可。工具级错误同时设置 isError=true。权限与完整性必须由程序保证，模型不负责判断是否查全。MCP 目录本身可能分页，此机制只影响发现工具。[MCP 工具协议](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

**完整性边界。** 从平台一次可信读取中确定候选，保留内部按块读取。源码中发现提前空块会直接结束读取。候选要求在这一共享读取边界能证明已覆盖预期的基础定义，并成功取得相应资格判定与部署信息；无法证明则整个工具返回失败。不同员工的可见数可能远小于基础数，不能直接拿二者比较。total 等于 items.length 也无法证明上游读全。验证须覆盖 100 个可见候选、跨内部分块、故障导致缺块、范围超限和完整结果超出交付容量；Harness 不得把截断的 Tool Result 交给模型当作全集。[扫描及权限过滤](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L375) · [分块读取](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L436)

#### 摘要能支持怎样的推荐

名称、分类和员工已说明的目的通常足以区分“出差申请”和“差旅报销”。若两个同类定义都叫“费用报销”，其 ID 和版本只能区分对象，无法说明哪个适用于境内或境外。先用候选名称与员工已说明的信息推荐；确有依据区分候选才问一个能区分它们的问题。若平台元数据仍无法解释用途，可向员工展示真实可见候选供其辨认；无法可靠推荐时说明原因，最终选择由员工确认。

仅在真实用例反复因同名或泛称失败时，再考虑在缺证据的候选上补一句经业务确认、适用于该部署版本的“办理什么”说明。模型编辑元数据确有 description，但当前列表视图没有返回它，也未核实其内容是对应部署版本的适用说明。本轮不把它写成输出字段。以普通员工的真实可见流程做推荐、歧义追问及无法区分三组评估后，再决定是否有必要补充。[模型编辑元数据](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/model/WorkflowModelService.java#L1240)

**签收结果。** 本工具契约已确认。V1 暂不增加流程用途说明或 RAG，后续根据实际推荐效果再决定。完整性、权限校验及实际 MCP 调用在开发和验收阶段验证。

<a id="describe-start-form"></a>

### 第二项工具 · describe_start_form（契约已签收）

#### 1. 工具职责

回答“这版流程的申请表有哪些项，我能填什么”。员工确认流程后可据此准备申请；若员工只询问某个明确候选所需的材料，读取也没有写入副作用。表单规则和员工已填的草稿值来自不同的读取。仅凭这项工具的结果不能宣布缺了哪一项、已保存或已经可以提交。Agent 结合对话、当前草稿和规则自行决定先解释、继续查资料或追问。

#### 2. 源码复用

```mermaid
flowchart LR
    A["已核对的定义 ID 与部署 ID"] --> J["Java 按本人检查 start 权限与定义发起资格"]
    J --> F["getProcessForm · 读取部署时固化的开始表单"]
    F --> G{"该部署要求发起人选人？"}
    G -->|"是"| E["返回范围原因"]
    G -->|"否"| P["按有效权限投影 fields"]
    P --> R["定义 ID、部署 ID、fields"]
```

- **原有查询可用。** GET /workflow/process/getProcessForm 检查 workflow:process:start。Java 在不传 processInstanceId 的分支检查定义与部署配对、最新激活状态和当前员工的预览发起资格，从指定部署的 forms-v1.json 定位唯一开始节点的快照。启动时要求员工选人的会签或或签节点由正式 BPMN 投影，助手只需判断结果是否为空。已获列表权限的员工仍须通过本次检查。[控制器](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessController.java#L441) · [表单查询](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L160) · [加载表单与节点](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L623)
- **字段规则已有依据。** 平台可按树顺序遍历业务字段，合并祖先与本字段的读写权限。保存草稿与正式发起共用字段和写权限检查，只有正式发起强制必填完整性。正式校验中的 FieldSpec 描述值形态、数值、长度、数量、受约束枚举等。字段收集和构造方法目前为私有，需要局部复用或抽取为只读转换。不能调用正式 start 来探测要求。[表单遍历](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/WorkflowFormTemplateValidator.java#L202) · [草稿校验](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowStartVariableValidator.java#L159) · [字段规则](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowStartVariableValidator.java#L416)
- **需要新增的能力。** Java MCP 入口先核实部署是否在范围内，再把 WorkflowProcessFormView 的 content 转换为模型可读的最小结构。模板表单与内嵌表单都以部署快照为依据。仅投影可读业务字段；隐藏父节点的后代、原始模板、实例历史及员工未获权的数据都不返回。正式校验仍由 Java 在实际写入时执行。[现有返回视图](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/vo/WorkflowProcessFormView.java#L22)

#### 3. 模型可见的 description

> 按定义 ID 和部署 ID 读取已明确指向的流程的开始表单。返回当前员工可读的字段、可写标记、正式必填要求和填写提示。流程要求发起人选人时返回范围原因。成功读取只表示取得该版本的填写规则。

#### 4. Input Schema

| 字段 | 约束与来源 |
| --- | --- |
| definitionId | 必填非空白字符串，使用可发起候选或已授权本人草稿的真实定义 ID。 |
| deploymentId | 必填非空白字符串，取同一候选或草稿的部署 ID。Java 复核两者的关系。 |

参数对象只接受这两项。Schema 限长 255，Java 继续按平台规范化及长度规则复核。Harness 核对引用的身份、可见范围与可信上下文绑定。模型和 MCP Server 共用业务参数，员工身份经受信调用上下文传递。这个只读工具没有 requestKey、writeBinding 或提交授权。原接口支持的 processInstanceId 属于历史实例查看路径，此处不接受。[查询 DTO](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/dto/WorkflowProcessFormQueryDto.java#L10) · [文本约束](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessQuerySupport.java#L125)

#### 5. Output Schema

成功对象只含 definitionId、deploymentId、fields 三项，允许经核实的空字段列表。范围判断由 Java 在返回表单前完成，模型无需接收另一份布尔标志。失败对象仅含 error。[工具目录](tool-contracts.json)

| 成功字段 | 类型、事实来源与用途 |
| --- | --- |
| fields[].key、label | 字符串，取部署快照 vModel、label，key 唯一。名称缺失时可保留空 label 并展示真实 key，不能编造字段用途。 |
| fields[].valueType | Java 对字段实际值形态的判定。转换器内部读取组件和配置，模型只接收值类型以及填写时需要的语义。例如同一选择框可为 SCALAR 或 SCALAR_LIST，时间与普通文本同为 TEXT 时用 hints 区分。[字段类型解析](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/WorkflowFormTemplateValidator.java#L173) |
| fields[].writable、required | writable 表示当前员工可通过助手填写或修改该字段，同时取决于父链与自身的有效权限、原发起页实际可编辑性。hints.displayOnly:true 一定对应 writable:false。其他原因只读也可只标 writable:false。required 表示正式发起前**要求员工填写**，只读项为 false。Java 对最终业务值的必填校验仍适用。隐藏字段整项不返回。 |
| fields[].constraints | 按类型给出适用的 Java 校验规则。包括长度、最少／最多项数、数值上下界、DECIMAL／INTEGER／LONG、严格静态枚举值。只有服务端明确强制枚举时才给 enumValues。缺省约束不授权模型自拟限制。 |
| fields[].hints（按需提供） | 静态选项及级联子项、日期或时间粒度 pickerType、传值格式 valueFormat、特殊文本 textFormat（richText 或 color）、实际输入步长 step 和小数位 precision、可见表格列、附件类型与界面数量或大小提示。页面只供展示时标明 displayOnly。存在可安全展示的模板初值时可给 defaultValue，保留 0、false 等原值并以实际草稿优先。影响正确填写的语义必须投影。只有 Java 强制执行的规则进入 constraints。[表单规范化](../../../ruoyi-ui/src/components/workflow/form/formTemplate.js#L93) · [表单初值](../../../ruoyi-ui/src/components/workflow/ProcessFormRenderer.vue#L51) · [附件和表格渲染](../../../ruoyi-ui/src/components/workflow/form/WorkflowFormField.vue#L45) |

若材料必须配置日期格式、附件规则、级联选项或明细结构才能正确填写，转换须保留那些信息，或明确报告无法可靠描述。禁止静默丢字段或照搬界面裁剪后的半份选项。首次提交所需的真实值由后续办理动作核对，字段说明不会将模板默认值声明为已保存。复杂表单的投影质量仍须按 AC-08 的全流程范围验证。

**组件覆盖盘点（源码已核对，运行覆盖待验）**

Java 和审批渲染器列出相同的 17 个标签，支持 colFormItem、rowFormItem、raw 三种布局。下表覆盖这份名单。布局、图标和 Vue 组件名仅供转换器识别。[Java 白名单](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/WorkflowFormTemplateValidator.java#L54) · [前端白名单与允许的属性](../../../ruoyi-ui/src/components/workflow/form/formTemplate.js#L1)

| 实际组件 | 模型需要知道的内容 |
| --- | --- |
| el-input、tinymce、el-color-picker | TEXT。普通文本按标签和长度填写。富文本和颜色保留内容语义，颜色编码按已核实的配置提供。 |
| el-input-number、el-slider、el-rate | NUMBER，区间滑块为 NUMBER_RANGE。提供有效数值界限。配置了输入精度、步长或半分评分时给相应提示。 |
| el-select、el-radio-group、el-checkbox-group、el-cascader | 单选 SCALAR，多选 SCALAR_LIST，级联 CASCADER。保留静态选项值的类型、标签和逐级路径。 |
| el-switch | BOOLEAN，保留布尔值类型。 |
| el-time-picker、el-date-picker | 单值 TEXT 或区间 TEMPORAL_RANGE。按组件和生效配置提取时间粒度与传值格式。例如只有 value-format 的时间输入也应标明 time。页面显示格式不能充当传值格式。 |
| el-upload | UPLOAD_LIST。每个附件栏保留自己的变量名及上传要求。 |
| el-table、el-table-column、el-button | 表格值为 OBJECT_LIST，发起页只展示已有行。可见列在所属表格的 hints.columns 中，label 可单独存在，有真实绑定才返回 key。按钮在此页面禁用，无独立业务输入。 |

- **嵌套与权限。** 行容器递归渲染，子字段仍使用同一个表单模型里的唯一变量名。转换时先沿父链计算权限，再按原顺序展开字段。任一祖先隐藏或不可读，整支不返回。祖先只读时可读子项仍可说明，writable 与 required 均为 false。原页面实际禁用、只读或缺少编辑入口时，转换器同样收紧 writable。仅展示的表格一律标明 displayOnly:true。列和默认行数据也要过滤不可读内容，无法核实可见性的原始行或附件引用不直接放进提示。[渲染与子字段写回](../../../ruoyi-ui/src/components/workflow/form/WorkflowFormField.vue#L2) · [祖先权限](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/WorkflowFormTemplateValidator.java#L204) · [正式必填](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowStartVariableValidator.java#L424)
- **表格和内嵌表单。** 发起页表格绑定 data 和列 prop，未提供增删行、单元格编辑或按行必填。Java 校验对象列表及数量，未定义逐列业务规则。列可以只有标签。带 vModel 的列另有兼容疑点：Java 遍历所有有变量的节点，但列没有独立 FieldType，正式校验收集字段时会拒绝它。须用原平台同一部署的实际发起结果区分平台快照问题与助手转换缺口。BPMN 内嵌字段在部署时被转换为同一套表单组件，当前多行文本扩展也映射为 el-input。未发现发起页支持独立引用的子表单或可重复编辑的子记录。[表格渲染](../../../ruoyi-ui/src/components/workflow/form/WorkflowFormField.vue#L59) · [列与业务字段](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowStartVariableValidator.java#L416) · [对象列表校验](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowStartVariableValidator.java#L879) · [内嵌字段转换](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/model/WorkflowEmbeddedFormConverter.java#L138) · [多行文本扩展](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/extension/WorkflowFormFieldExtension.java#L61)
- **动态行为。** 开始节点从部署快照读取权限、必填和静态选项。发起页的规则生成及选项渲染没有按其他字段值计算显隐、必填或请求远程选项的入口。生成器级联配置虽含 dataType=dynamic，审批页只消费规范化的 options。级联路径保留在 options[].children 中。此契约 无需条件表达式、选项 URL 或递归子表单。[生成器配置](../../../ruoyi-ui/src/utils/generator/config.js#L171) · [审批页选项规范化](../../../ruoyi-ui/src/components/workflow/form/formTemplate.js#L140) · [选项渲染](../../../ruoyi-ui/src/components/workflow/form/WorkflowFormField.vue#L19) · [开始表单必填规则](../../../ruoyi-ui/src/components/workflow/ProcessFormRenderer.vue#L45)

#### 6. 异常处理

| 情形 | 机器码与员工看到的行为 |
| --- | --- |
| 参数缺失、空白或包含越界字段 | INVALID_ARGUMENT。校验不通过，要求修正引用。 |
| 本人缺 start 权限或最新定义的发起资格已撤回 | PERMISSION_DENIED。说明当前无权读取该开始表单，不暴露字段。 |
| 已确认该部署要求发起人手动选人 | STARTER_SELECTION_REQUIRED。只在本人授权及定义、部署有效性核实后返回。不交付表单或人员规则，不进入后续办理。 |
| 定义与部署不配对 | 沿用 PROCESS_DEFINITION_RELATION_CONFLICT。重新定位员工所指的候选或草稿，不能拼接其他部署。 |
| 定义确已换版 | 沿用 PROCESS_DEFINITION_VERSION_EXPIRED。提示流程版本已更新，请员工重新选择。 |
| 定义失效、删除或挂起 | 沿用 PROCESS_DEFINITION_UNAVAILABLE。告知当前不可用，不误报换版。[版本与可用性](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L555) · [定义关系](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L783) |
| 快照缺失、不唯一、损坏或必要规则无法安全转换 | 已知快照异常映射 FORM_SNAPSHOT_INVALID；快照有效但工具目前不能完整说明该组件时返回 FORM_UNSUPPORTED。说明暂时无法完整读取填写要求，不把半张表或空数组报成功；未覆盖项计入 AC-08 缺口。[快照核验](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L662) |
| 其他查询故障 | QUERY_UNAVAILABLE。告知暂时读不到要求。通用服务异常不能一概映射为换版或快照损坏。 |

已知的三个 PROCESS_DEFINITION_* 子码来自源码。其他大写码为已确认的适配层错误归类。工具级错误设置 isError=true，成功使用 isError=false。无有效身份或连接中断可能先在协议层失败。错误结果不写 Case、草稿、授权或实例；后续若需重选，由员工决定。

#### 7. 实际调用示例（未联调）

员工已确认“差旅报销”，候选引用为 travel:2:def-17 与 dep-9。以下示例值均为虚构，用于验证契约形状。模型提议的输入如下。

```json
{"definitionId":"travel:2:def-17","deploymentId":"dep-9"}
```

成功的 structuredContent 如下。若员工已说“杭州交通费 860 元”，Agent 可以沿用已有金额，结合实际草稿核对缺项。需要上传票据时引导员工到原平台办理。

```json
{
  "definitionId": "travel:2:def-17",
  "deploymentId": "dep-9",
  "fields": [
    {"key":"amount","label":"报销金额","valueType":"NUMBER","writable":true,"required":true,"constraints":{"minimum":0,"numericType":"DECIMAL"}},
    {"key":"tickets","label":"交通票据","valueType":"UPLOAD_LIST","writable":true,"required":true,"constraints":{"maxItems":5},"hints":{"uploadAccept":".pdf,.jpg","uploadLimit":5}}
  ]
}
```

若查明是该定义换版，返回下列工具级错误并结束这次读取。

```json
{"error":{"code":"PROCESS_DEFINITION_VERSION_EXPIRED","message":"流程版本已更新，请重新选择流程。"}}
```

**签收结果。** 按 TDEC-009 签收，DEC-014 仅调整适用范围与相应输出。复杂表单投影、实际组件覆盖、真实员工权限与 MCP 调用留待开发及验收。范围内可正常发起的流程若返回 FORM_UNSUPPORTED，仍记为 AC-08 未通过。[决定记录](design.md) · [验收对照](verification-plan.md)

**后续写工具的共同约束。** Java 按同一部署、本人权限和页面编辑规则计算可写字段，检查模型提议的每一个变动。建稿或改稿时对不可写字段设值、整表替换、改行或清空，均整次拒绝。不接受上传栏变更。未提及字段由 Java 在原期望版本上保留：读取本人草稿的权威值，合并获准变动后复用版本条件更新。仅展示表格的既有行不经模型重建。若正式校验要求有值但该只读项缺失，提示具体阻碍，不让员工编造补填。现有 save 在事务内校验传入 variables 后写回整份数据，助手的局部合并和有效可写校验属于待实现适配。[现有草稿保存](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L225)

<a id="draft-tools"></a>

### 草稿管理工具（职责和查询策略已确认）

四个工具服务于原平台的真实草稿。新申请可直接建稿，可信上下文明确本人 draftId 时可直接读详情。TDEC-010 确认列表查询策略，TDEC-011 签收 create_draft。Context Assembly 设计评审完成后，四项草稿工具契约均已签收。建稿和改稿遵循 DEC-017。

| 工具 | 原平台可复用 | 助手适配与示例 |
| --- | --- | --- |
| list_my_drafts | GET /workflow/process/draft/list。按当前身份查 ACTIVE，支持流程名称、更新时间上下界，按更新时间和 ID 倒序分页，返回含可编辑性的摘要。 | 输入例如 `{"processName":"差旅报销"}` 或 `{}`。成功返回该员工全部符合条件且属于 V1 的活动草稿摘要 items 和 total（等于 items.length）。Java 优先一次完整查询，确需分块时在一致的读事务内汇总。仅处理摘要与部署范围依据，不能逐稿读正文。同一可靠读取范围内核对去重和完整性；缺块、变化致无法取全或结果无法完整交付时只返回明确错误，不返回部分成功。无匹配才返回空集合。原前端继续分页。[列表服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L113) · [摘要 SQL](../../../ruoyi-flowable/src/main/resources/mapper/flowable/WfProcessDraftMapper.xml#L75) |
| read_my_draft | GET /workflow/process/draft/{draftId} 按属主取详情，返回当前版本、字段值、业务主键和可用性。本人已提交记录可读但不可编辑。已删除的记录按未找到处理。 | 输入例如 `{"draftId":"a13aebe2-8495-4e74-8cbe-214ab55382aa"}`。Java 先要求草稿详情权及附件查询权，再校验本人及范围。按冻结快照投影字段和可读标签，附件名和栏位取授权元数据。直接引用需选人的本人旧稿只给范围原因。草稿快照中保存发起要求，可用已核实的对应版本判定；信息缺失须核实部署，不能一律当作空。字段齐备性在审阅时检验。[详情服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L146) |
| create_draft | POST /workflow/process/draft。Java 按当前身份检查可发起定义，在事务中保存部署快照、校验过的初始值及附件关联，生成 draftId，初始 revision 为 1。 | 确认流程且已有真实字段或业务主键时才创建。仅咨询或只确认流程不建空稿。适配层核对所选部署与范围，以稳定 requestKey 识别同一创建动作，重复输入或重放复用原回执。[建稿服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L169) |
| patch_draft | PUT /workflow/process/draft/{draftId} 校验本人、活动状态和 expectedVersion，处理完整 variables、附件关联及业务主键，以版本条件写回。 | 模型提议真实 draftId、本次变更依据的 expectedRevision 及 changes。Harness 核验目标与版本的可信来源，生成稳定请求键，并冻结该次调用。Java 校验可写字段，按原版本将明确设置或清空的项并入真实草稿，再完整保存。缺省键保留，禁止改展示表格或用普通字段改附件，旧版本冲突不覆盖。[保存服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L225) |

范围校验也适用于直接输入的草稿 ID、审阅和正式提交。先核实身份、属主与适用的权限、版本，再据绑定部署判定。原稿已填过人员也不能绕过。严禁给模型人员参数，或通过普通 fields、clearFields、保留变量等旁路设置或清空人员。适配器沿用原 DTO 对无发起选人要求的合法表示，不改写原平台人员数据或正式校验。提交结果未知时仍按 DEC-012 核对原 Operation，不因范围过滤而丢失已受理结果。

**已确认。** TDEC-010 确定查询只取完整的本人候选摘要，详情按需单独读取。回复杭州草稿的补问且目标明确时直接核对杭州草稿。若杭州、苏州都有可能，先查摘要，必要时读取可见字段并请员工辨认，确认指向之前不写。

<a id="create-draft"></a>

### create_draft · 已有决定对契约的校正

按 TDEC-012/013，员工确认流程并提供真实初始内容后，LLM 从获权历史提议 definitionId、deploymentId，以及 fields、businessKey 中至少一项。Harness 校验当前事件与版本依据，在原 Tool Call 的 writeBinding 中冻结实际请求和稳定 requestKey。Java 独立核验身份、版本、权限和业务数据。成功回执中的 draftId、创建时 revision 归原调用，后续按真实 draftId 办理。单靠普通 replyTo 或同城同流程都不能限定一笔写入。模型侧与 Java 侧均已从[目录](tool-contracts.json)去除 Case 标识。

<details>
<summary>TDEC-011 历史签收文本（下文 Case 相关约定已被 TDEC-012/013 取代，附件相关约定已由 TDEC-037 撤销）</summary>


**1. 职责和首次创建时机。** 员工已确认具体流程与部署，可信上下文指向一笔新申请，CaseBinding.draftId 为空，且员工已提供至少一项可保存的真实内容时，自动建立可在原平台继续填写的草稿。此前消息里员工明确给出的有效值同样可用。资料可以不齐，无须再问“要不要保存”。只咨询、只选流程、只有模板默认值、目标仍含糊，以及同一 Case 的创建结果仍未判定时，均不发起新的创建动作。已有绑定则按 ID 读取或修改。员工明确另开一笔时，使用独立 Case，即使两笔内容相同。

**2. 源码复用边界。** 原 POST /workflow/process/draft 检查 workflow:process:draftSave。Java 用当前员工身份锁定定义所属部署，验证最新激活状态与实际发起资格，按部署快照校验字段值。它允许缺少正式必填项，生成 UUID，插入 ACTIVE、revisionNo=1 的草稿，并在同一写事务里关联已有 TEMP 附件。原 DTO 接受 processDefinitionId、businessKey、variables 及平台自有成员参数，没有助手的 Case、期望部署或请求键。MCP 适配需在首次执行的写边界核实所选部署配对、DEC-014 范围和助手有效可写字段，补上原子幂等回执。平台原人员参数对本期模型不可见。[建稿入口](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessDraftController.java#L100) · [原 DTO](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/dto/WorkflowProcessDraftCreateRequest.java#L16) · [建稿事务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L169) · [发起资格](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L212) · [字段校验](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowStartVariableValidator.java#L159)

**3. 模型可见 description**

> 员工已确认流程并为这笔新申请提供了实际内容时，用已知的初始字段、业务主键或已收到的附件建立一份本人草稿。有明确指向但尚无可信目标绑定时，可提议本会话的目标 Case。正式必填项可稍后补齐。只咨询、目标不明确或已有绑定草稿时不提议新建。成功表示草稿已保存。

**4. Input Schema。** [工具目录](tool-contracts.json)并列给出供 Harness 使用的 modelInputSchema 和 Java MCP 的 inputSchema。两者都拒绝额外顶层参数。

| 参数 | 谁提供 | 约束与用途 |
| --- | --- | --- |
| proposedCaseId，可选非空白字符串 | 仅 LLM 提议 | 只引用已提供给模型的本员工、本会话 Case 候选。已绑定目标时可省略。通过归属、可信事件与执行条件检查后，Harness 绑定实际 caseId；此参数不转发给 Java，也不算首项申请内容。 |
| fields，可选对象 | LLM 提议、程序核实 | 所有流程共用同一工具，字段名按该 Case 已确认部署的 describe_start_form 结果动态构造，字段值须有员工输入依据。Schema 仅校验基本形状；Harness 校验结构、目标绑定及动作条件，Java 最终校验真实字段、值类型、有效写权限与业务规则。0 和 false 可为有效内容；空白、null、空数组、仅展示字段、伪造的字段或值不得作为初始写入。附件仅走 files。 |
| businessKey，可选字符串 | LLM 从员工提供的真实业务编号提取 | 非空白，最多 255，映射原 DTO.businessKey。不可用 caseId、请求键或默认文案代填。 |
| files，可选非空数组 | 模型引用已接收的文件，可提议明确的目标栏。Harness 核实引用及其归属 | 每项含 fileRef，可选 field。同一引用只能出现一次。有 field 时必须是当前部署可写的附件栏；无 field 表示已收到但尚待归栏。不得在普通 fields 中传附件 ID。 |
| caseId、definitionId、deploymentId、requestKey | Harness 补齐，Java 端必填字符串 | 当前受信会话中的原 Case、员工确认的精确流程版本，以及这一次写意图的稳定键。Java 核实员工委托、目标及部署。员工身份来自受信调用上下文。 |
| draftId、expectedRevision | 创建请求中均无此参数 | 首个 draftId 和初始 revision 由 Java 产生。恢复时仍是同一次创建。 |

fields、businessKey、files 至少有一项有效。proposedCaseId 仅供目标核验，不能单独触发建稿。

**多 Case 如何落到一个写入目标。** LLM 在原会话 Agent Loop 内理解自然语言和上下文，提出目标 Case 和动作，有歧义时先问。Harness 只检查能以程序验证的事实：目标存在并属于本人和本会话、可信事件绑定一致、工具前置条件成立、无冲突的未决写入。没有可信绑定时，合法的模型提议可执行。focusCaseId 仅帮助理解上下文。

| 当前输入与已有绑定 | LLM 决策与 Harness 校验 |
| --- | --- |
| 可信事件已绑定苏州 Case | 可省略提议。若提议与绑定冲突，Harness 停止本次写入；若员工实际要换一笔，由 LLM 处理其新意图并在适当目标下另行提议。 |
| 没有可信绑定，员工说“苏州那笔先存，金额 860” | LLM 根据对话选择苏州。Harness 校验提议的 Case 归属、draftId 为空、confirmedDefinition、文件归属及未决写入，无须再做语义判定。 |
| 两份都有可能，只说“这笔先存” | LLM 主动澄清。缺少可信绑定且无目标提议时，Harness 不使用焦点补位。若模型误选了一个合法 Case，确定性检查可能通过，端到端仍判失败。 |

通过检查后，Harness 冻结本次调用的目标、原参数和 writeBinding。普通写入取得回执后必须告知员工实际操作的是哪笔，以及哪些业务结果已经确认；迟到回执始终对应原写入。

**待归栏附件的职责与保证。** files 中有 field 表示提议归入该真实栏位；无 field 表示申请已明确、栏位待定。申请本身尚不明确时，文件只关联可信上传来源和员工，先澄清目标，不能因为某笔申请正处于焦点就把文件挂过去。

| 时点 | 权威事实及可向员工反馈的内容 |
| --- | --- |
| 对话已接收文件，尚未归栏 | Java 平台一侧负责私有原件和可持久找回的 fileRef、属主与来源关联。确认目标后限定到该 Case，建稿成功后可按本人及 draftId 找到待归栏文件。Python／Checkpoint 只保存必要引用。只说“已收到，待归栏”；该文件不写入表单附件值，也不满足必传栏。 |
| 已有真实栏位 | 对本人、栏位相符且有效的原平台 TEMP 可直接复用草稿对账。对无栏位暂存的原件，待目标明确后由 Java 按原 fileRef 读取并受控转入真实可写栏位，复用平台的附件校验和草稿绑定，员工无须重传。只有绑定提交成功、草稿中确有对应栏位和附件后，才显示“已归入该栏”。平台状态此时为 DRAFT；BOUND 表示后续绑定流程实例。 |
| 员工退出、Python 重启或归栏失败 | 重新鉴权后，按本人 Case（建稿前）或本人草稿（建稿后）从 Java 找回原件引用和当前归属，不依赖旧聊天、浏览器缓存或 Python 内存。纳入待续办申请的文件不能因普通 TEMP 超时而在续办时静默消失。归栏失败须保留原可用暂存关联；按同一写意图重放不能多绑一份。 |

已有 uploadTemporary 强制 fieldName，为 TEMP 记录设置到期时间；绑定时 Java 校验属主、有效期及字段一致性。因此无栏位暂存是 Java 侧所需的适配能力，可复用现有私有文件存储、校验和真实栏位绑定。不能填假栏位或把临时 UUID 当作持久认领依据。具体表结构、原件转入方式和清理周期留到附件与执行机制评审。[私有存储](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/attachment/WorkflowAttachmentStorage.java#L43) · [现有上传](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/attachment/WorkflowAttachmentService.java#L107) · [绑定核验](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/attachment/WorkflowAttachmentService.java#L670) · [草稿附件对账](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/attachment/WorkflowAttachmentService.java#L351) · [平台状态](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/WorkflowAttachmentStatus.java#L6)

建稿成功回执覆盖整个请求：有 field 的文件已正式归入草稿栏位，无 field 的文件仍待归栏且可随草稿找回。任一保证未达成，不返回部分成功，不丢失此前已确认接收的原件。后续查询或重放不能把创建时的文件状态当成当前状态。

**5. Output Schema 与绑定。** 成功只返回 draftId、revision。两者取自 Java 的 draftId 和 revisionNo，表示该创建动作提交时的回执。Harness 按原 Tool Call 定位 Case，填入 draftId，移除仅建稿前使用的 confirmedDefinition。晚到的回执不切换焦点；相同绑定可重复消费，若 Case 已指向其他草稿则停止并核对。当前正文或最新版本按 ID 重新读取。成功与 error 互斥。

```mermaid
sequenceDiagram
    participant L as LLM
    participant H as Harness
    participant J as Java MCP 与草稿服务
    L->>H: 提议初值或文件，可选提议目标 Case
    H->>H: 核对原 Case 与确认版本，持久化该 Tool Call 的最终请求和 writeBinding
    H->>J: 员工委托 + 原请求键和参数
    J->>J: 核验身份，按键取得原回执或原子建稿并记录回执
    J-->>H: draftId 和创建时 revision
    H->>H: 按调用绑定原 Case，后续可直接读稿
```

**重复输入与恢复。** 同一员工输入事件重投复用原写意图。同一 Case 的首次建稿未确定时，新的补件消息不能触发第二次创建。writeBinding 只含本次可信 caseId 与 requestKey；最终规范化的目标与载荷随同一个 Tool Call 耐久保存，未完成前不可裁剪。Java 在受信员工范围内按“员工、工具、requestKey”识别动作，比较原 Case（含受信会话归属）、定义、部署及规范化业务载荷。重复同键同载荷只回原回执，先鉴权并核实回执归属，再决定是否需要首次执行。已成功后的重放不会因附件已绑定或定义后来换版而触发第二次创建。同键不同载荷拒绝。相同键同时到达也最多提交一笔，不能先独立建稿、再另写回执。若 Java 已提交但 Python 未收到回复或未更新 Case，只按原键和原请求恢复；新输入或超时均不能生成替代键。若确已拒绝且旧请求不能再生效，修正内容后可形成新的写意图。原生 Checkpointer 与 Java 回执的职责按第一章执行，具体存储和事务实测留待开发。

**6. 异常处理。** 工具业务错误对象为 `{"error":{"code":"…","message":"…"}}`，可附安全的 field。Java 应基于确定事实分类。

| 情形 | 确认的结果和后续行为 |
| --- | --- |
| 缺少首项内容、字段或文件不合法 | 无有效载荷或参数非法为 INVALID_ARGUMENT。写入禁止的字段、值类型错误为 FIELD_INVALID。文件已过期、越权或栏位错误为 FILE_INVALID。整次拒绝，不显示已保存。语义歧义由 LLM 主动澄清。缺少目标绑定或提议、已有草稿等确定性条件由 Harness 在发送前检查。 |
| 权限或流程不可用 | PERMISSION_DENIED、STARTER_SELECTION_REQUIRED、PROCESS_DEFINITION_RELATION_CONFLICT、PROCESS_DEFINITION_UNAVAILABLE 分别说明权限、V1 范围、版本配对或可用性问题。仅确认 PROCESS_DEFINITION_VERSION_EXPIRED 时提示重新选择流程。快照损坏或安全投影失败分别为 FORM_SNAPSHOT_INVALID 或 FORM_UNSUPPORTED。 |
| 键冲突或创建事务失败 | REQUEST_KEY_CONFLICT 指同键载荷不一致。已确认回滚的建稿并发错误可沿用源码 DRAFT_CREATE_CONCURRENCY_CONFLICT。其他已确认未执行或已回滚的故障用 CREATE_UNAVAILABLE。绝不把普通超时推断为回滚。[并发分类](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L883) |
| 请求可能已送达，回执丢失 | 客户端记录本次创建结果待确认，此时可能没有合法 MCP 工具返回。保留原绑定和最终请求，在可安全重放时按原键取回回执。不能宣称成功或失败、查询列表猜结果、直接另建草稿。员工提交授权和提交 Operation 均不参与建稿。 |

**7. 实际调用形状（虚构样例，未联调）。** 同一会话里杭州 hz、苏州 sz 都已确认流程，均未建稿。员工已说过杭州的目的地，又说“杭州那笔先存，交通费 860 元”。这版表单的 destination、amount 均可写。假设另有已收到、归属杭州但栏位待定的文件 f-17。

模型提议的参数：

```json
{"proposedCaseId":"hz","fields":{"destination":"杭州","amount":860},"files":[{"fileRef":"f-17"}]}
```

LLM 根据员工表述提议杭州。Harness 核查 hz 归属、可信事件绑定、建稿条件与文件引用，读取 cases.hz.confirmedDefinition 并生成 requestKey。若本次已有可信的杭州回复绑定，上述调用可直接省略 proposedCaseId。发送前持久化实际 MCP 参数及对应的 writeBinding（caseId=hz，requestKey=wk-hz-17）。员工凭据独立传递。

```json
{"caseId":"hz","definitionId":"travel:2:def-17","deploymentId":"dep-9","requestKey":"wk-hz-17","fields":{"destination":"杭州","amount":860},"files":[{"fileRef":"f-17"}]}
```

```json
{"draftId":"7530c781-b936-400c-b669-d74755f336a1","revision":1}
```

此回执表示杭州草稿已保存，f-17 已收到、可找回，尚未归入票据栏。若回执丢失后员工又从原页面把金额改为 900，重放仍得到上面的原回执，随后读详情才能得知当前金额及版本。此时不把 860 再写回。

</details>

<a id="list-my-drafts"></a>

### list_my_drafts · 完整契约（已签收）

**签收边界。** TDEC-010 确认列表与详情分工和完整查询；TDEC-021 确认只读活动草稿及 editable；TDEC-022 确认三个可选条件、空对象与交集语义。TDEC-023 整体签收本节，摘要流程名统一为 processName。模型可提议此只读工具，MCP 与模型使用相同的业务参数；身份由可信委托提供。

**1. 模型可见的 Tool Description**

> 需要查找或区分本人草稿时使用。返回当前员工有权查看、符合 V1 范围及筛选条件的全部活动草稿摘要，包含只读项。processName 匹配建稿时的流程名称，例如“报销”；目的地、金额、事由等属于申请内容。updatedAfter、updatedBefore 筛草稿最后更新时间；出差、乘车或费用发生日期属于业务日期。只传员工意图支持的条件，可传 {} 查全部。历史已明确 draftId 时可直接使用相应工具。空集合表示本次条件下没有匹配项；无法取全会返回错误。

**2. 源码复用与适配边界。** 原 GET /workflow/process/draft/list 要求 workflow:process:draftList，以当前员工为属主，按 ACTIVE、名称和修改时间查摘要，批量判断可编辑性。原工作台有分页，单页至多 200。助手新增的部分是 MCP 工具入口、DEC-014 范围判断和一次调用的完整结果交付；原前端分页继续工作。[列表入口](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessDraftController.java#L64) · [列表服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L113) · [摘要 SQL](../../../ruoyi-flowable/src/main/resources/mapper/flowable/WfProcessDraftMapper.xml#L66)

<a id="list-draft-filters"></a>

**3. 完整 Input Schema**

```json
{
  "type": "object",
  "properties": {
    "processName": {"type":"string","minLength":1,"maxLength":255,"pattern":"\\S","description":"建稿时的流程名称，按字面包含匹配。"},
    "updatedAfter": {"type":"string","format":"date-time","pattern":"^[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\\.[0-9]{1,3})?(?:Z|[+-](?:(?:0[0-9]|1[0-7]):[0-5][0-9]|18:00))$","description":"最后更新时间下界，包含该时刻。带 Z 或显式偏移，秒后可有 1～3 位小数。"},
    "updatedBefore": {"type":"string","format":"date-time","pattern":"^[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\\.[0-9]{1,3})?(?:Z|[+-](?:(?:0[0-9]|1[0-7]):[0-5][0-9]|18:00))$","description":"最后更新时间上界，包含该时刻。按同一时间线比较，上界须大于或等于下界。"}
  },
  "additionalProperties": false
}
```

- 三项均可省略，传入 null、未知键（含 userId、pageNum、pageSize）或全空白名称为 INVALID_FILTER。processName 为建稿时流程名称片段，最长 255，去首尾空白后按字面包含匹配。反斜线、% 和 _ 按普通字符处理。
- 时间为含日期、时分秒的字符串，使用 T 分隔，接受 UTC 的 Z 或显式 ±HH:MM（最多 ±18:00），秒后可有 1～3 位小数。示例为 2026-11-16T00:00:00+08:00。校验真实日历日期；省略边界表示该端不限。两端转为时间点后比较，包含两端，相等合法，倒置非法。毫秒精度与草稿 update_time 的 DATETIME(3) 对齐，超精度报错，避免舍入影响边界。项目已有时区依据时才解释“昨天”等相对日期；业务出行日期、报销日期或历史上某次编辑日期均不能充当最后更新时间。[时间校验及转换](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L735) · [字面筛选转义](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L806) · [数据库时间精度](../../../sql/flowable/business/8.0.0__workflow_business.sql#L855)

**4. 完整 Output Schema**

```json
{
  "type": "object",
  "oneOf": [
    {
      "type": "object",
      "properties": {
        "items": {
          "type": "array",
          "items": {
            "type": "object",
            "properties": {
              "draftId": {"type":"string","format":"uuid","description":"本人草稿 UUID，用于按 ID 读取。"},
              "processName": {"type":"string","description":"建稿时保存的流程名称快照。"},
              "revision": {"type":"integer","minimum":1,"description":"查询当时的草稿版本。"},
              "editable": {"type":"boolean","description":"仅表示查询时是否可编辑。false 不表明具体原因；true 后续写入仍须由 Java 校验当前权限、版本及业务状态。只读记录仍在候选集合中。"},
              "updatedAt": {"type":"string","format":"date-time","pattern":"^[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\\.[0-9]{1,3})?(?:Z|[+-](?:(?:0[0-9]|1[0-7]):[0-5][0-9]|18:00))$","description":"原草稿最后更新时间，带时区。"}
            },
            "required": ["draftId","processName","revision","editable","updatedAt"],
            "additionalProperties": false
          },
          "minItems": 0
        },
        "total": {"type":"integer","minimum":0,"description":"完成权限、范围及条件过滤后的唯一草稿数，等于 items 长度。"}
      },
      "required": ["items","total"],
      "additionalProperties": false
    },
    {
      "type": "object",
      "additionalProperties": false,
      "required": ["error"],
      "properties": {
        "error": {
          "type": "object",
          "additionalProperties": false,
          "required": ["code","message"],
          "properties": {
            "code": {"type":"string","enum":["INVALID_FILTER","PERMISSION_DENIED","RESULT_INCOMPLETE","QUERY_TOO_BROAD","QUERY_UNAVAILABLE"]},
            "message": {"type":"string","minLength":1,"pattern":"\\S"}
          }
        }
      }
    }
  ]
}
```

成功项五字段依次来自平台摘要的 draftId、processName、revisionNo、editable 和 updateTime。顺序沿用最后更新时间降序，同一时刻按 draftId 降序。每个 draftId 唯一，total 等于最终 items.length；跨行唯一性、排序、总数与时间区间的跨字段判断由程序校验。未返回申请正文或附件。若同名同时间仍无法区分，可结合历史、按需获权读取候选详情或请员工辨认。[原摘要字段](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/vo/WorkflowProcessDraftSummaryView.java#L21) · [摘要投影](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L397)

<a id="list-readonly-review"></a>

**5. 执行约束。** 返回当前员工有摘要查看权、符合筛选、绑定部署无需发起人手动选人、状态为 ACTIVE 的全部草稿。保留 editable=false 项；仅凭该值不能断言换版或停用。true 也是查询时观察，后续写入由 Java 重新校验对象、版本、权限和状态。[TDEC-021](design.md#tdec-021)

Java 优先一次完整查询摘要行，并在一致的只读视图内核实范围及可用性。确有必要分块时，才在合适的事务隔离下完成所有分块和依赖读取。用草稿冻结的发起要求或其精确部署判断 DEC-014；摘要 SQL 当前未投影该范围依据，需补充批量的最小元数据。不能从“已选成员为空”、同名最新流程或 editable 猜测，也不逐份加载正文。先核实基础行集完整，再做范围过滤；原分页 total 不能直接作为过滤后的总数。只拼接多个独立 HTTP 页无法排除并发改稿导致的等量漏项。平台已有 REPEATABLE_READ 读事务，适配层能否在一次调用内覆盖全程需联调。此查询无业务写入，按 DEC-012 对原提交结果的核对仍走受控路径。[冻结范围依据](../../../ruoyi-flowable/src/main/resources/mapper/flowable/WfProcessDraftMapper.xml#L22) · [批量可用性判断](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L257) · [只读事务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/engine/WorkflowEngineOperations.java#L53)

**6. 空集及异常。** 只有已获列表权限并成功取全时，`{"items":[],"total":0}` 才表示该员工在本次条件与 V1 范围内无匹配；不能推断员工从未保存草稿。成功与工具级错误互斥。下列错误作为工具结果返回，isError=true，结构化业务内容与 Output Schema 对齐，message 提供可向员工说明的原因。认证或传输失败、无效的 MCP 请求按相应层处理；不得伪装成 Java 成功回执。[MCP 工具错误约定](https://modelcontextprotocol.io/specification/2025-11-25/server/tools#error-handling)

| 工具错误码 | 判定与反馈 |
| --- | --- |
| INVALID_FILTER | 参数类型、字段、格式、长度或区间不合法；指出可更正的筛选条件。 |
| PERMISSION_DENIED | 已识别员工缺少列表权限；不返回行数或摘要。 |
| QUERY_TOO_BROAD | 已确认扫描或工具结果完整交付超出能力；说明可按流程名或修改时间缩小。原前端 200 条不是工具总量上限。 |
| RESULT_INCOMPLETE | 读到缺块、重漏、计数不符或绑定部署范围无法可靠判定；整批弃用。 |
| QUERY_UNAVAILABLE | 查询服务或依赖故障，无法完成读取；说明暂不可查询。 |

已完整取得 Tool Result，但其与历史合并后超过模型窗口时，按 TDEC-016 报告模型容量限制，保留原始证据；不能反向改写工具结果或静默截断。

**7. 请求与回执示例（虚构）。** 员工说“找最后修改时间在 11 月 16 至 22 日的差旅报销草稿”，已知指 2026 年且时区为 UTC+08:00。

```json
{"processName":"差旅报销","updatedAfter":"2026-11-16T00:00:00+08:00","updatedBefore":"2026-11-22T23:59:59.999+08:00"}
```

```json
{"items":[{"draftId":"a13aebe2-8495-4e74-8cbe-214ab55382aa","processName":"差旅报销","revision":7,"editable":true,"updatedAt":"2026-11-20T08:40:00Z"},{"draftId":"fc39df3e-7d5a-409a-8666-49649216e84a","processName":"差旅报销","revision":2,"editable":false,"updatedAt":"2026-11-18T02:00:00Z"}],"total":2}
```

```json
{"error":{"code":"RESULT_INCOMPLETE","message":"无法核实本次查询的完整草稿列表。"}}
```

<a id="list-drafts-acceptance"></a>

**8. 一次验收的通过条件**

| 验收场景 | 可观察的通过条件 |
| --- | --- |
| 选工具及参数 | 找候选且无可靠筛选依据时可查 {}；“上周去杭州”不会变成流程名“杭州”或上周更新时间。已有明确本人 draftId 时列表调用数可为 0，直接读或改仍走相应工具校验。 |
| 筛选与时间 | 分别验证无参、单端、三项交集、名称内的 % 与 _、相等边界、等价 UTC 偏移、跨日、界内外相差 1 毫秒。拒绝倒置区间、无时区、非法日期、超过毫秒精度、空白名及额外键。用部署实际 JVM／数据库时区验证读写同一时刻。 |
| 权限及范围 | 员工 A 能看到其可写和只读的范围内 ACTIVE 草稿，两者均计数；B 的、已提交、已删除、需要发起人选人的记录均不出现。无列表权限时零行信息披露并报告权限错误；有权且最终无匹配时才返回空成功。单独验证列表权不授予详情权。 |
| 完整性与并发 | 设置超过原页 200 条的匹配行、多行同一更新时间、范围排除行及并发改稿。比对同一读取视图下的授权期望 ID 集合、总数及顺序。部署范围无法判定或发生重漏时，无部分成功。若选用分块，再注入短批、缺块和块间更新。 |
| 状态解释与只读 | 可编辑和只读都可定位；同名且更新时间相同不能据排序直接写。仅有 false 时不推断原因；true 后撤权、冲突版本或状态改变，实际写操作按当前 Java 校验处理。查询过程无草稿变更、无正式提交或 Operation 核对。 |
| 返回与失败 | 校验正常、空集、五个业务错误及错误与成功混合的负例。重复 ID、错序、total 与数量不符均不能成功交付。已知超交付限制与后续模型窗口超限分别测试；认证、传输、服务不可用不能表述为“没有草稿”。 |

前一轮已在本地 MySQL 用四条虚构摘要验证名称包含与毫秒闭区间表达式，命中了两端的可写／只读草稿。真实员工授权、MCP 接入、部署范围和并发一致性仍待实施验收。[工具目录](tool-contracts.json) · [测试矩阵](verification-plan.md#draft-readonly-check)

<a id="read-my-draft"></a>

### read_my_draft · 完整契约（TDEC-024 已整体签收）

**1. 职责。** 已有本人草稿 ID，需要知道“现在保存了什么”时直接读一份详情。例如员工刚在原页面把杭州报销从 960 元改成 860 元，历史消息解释“杭州那笔”指哪一份，Java 给出该草稿当前金额及版本。若只问“我上次说了多少钱”，可直接依据对话回答。一次查询只观察草稿，不产生 Review 或 Operation。

**2. 源码复用。** 原 GET /workflow/process/draft/{draftId} 有独立的 workflow:process:draftQuery 权限。服务在读事务内解析当前员工、按 owner 和 UUID 查一行，删除记录统一按未找到处理。原详情 DTO 包含冻结表单、variables、业务主键、版本、提交实例及实时可用性。它直接装载已保存的值，不能原样作为模型结果。V1 的 MCP 工具入口要求当前员工具备 workflow:process:draftQuery 和 workflow:attachment:query，无附件的草稿也适用。二者均使用平台已有鉴权，执行时由 Java 复核。草稿属主、具体文件归属和字段有效可读性分别校验。签收的表单投影规则可共用；原稿过期但冻结依据仍完整时，可继续读取可见内容。[权限入口](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessDraftController.java#L87) · [属主及删除处理](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L146) · [原详情组装](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L362) · [可用性](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L412)

**3. 模型可见 Description**

> 已定位本人草稿，要核实当前保存的内容时按 draftId 读取。需同时有草稿详情和附件查询权。按 fields 的真实标签和选项解释 values 与附件栏位。可读活动稿及本人已提交稿。revision、editable、submittable 仅表示本次观察，submittable 不能证明材料齐全或员工已授权。

**4. 输入。** 模型与 Java MCP 业务入参相同，严格对象，仅含必填 draftId（标准 36 字符 UUID）。身份来自可信委托。完整输入及输出 JSON Schema 见[工具目录中的 read_my_draft](tool-contracts.json)。具体草稿的权限在执行时校验。输入无需附带列表回执、版本、流程名称、requestKey 或 Session 标识。

**5. 输出。** 成功对象的以下字段均须出现。另一种合法输出仅含 error，其 code 和非空 message 均必填。两种结果互斥。除动态表单值外，各对象拒绝额外属性。

| 字段 | 类型和含义 | 来源与执行约束 |
| --- | --- | --- |
| draftId、definitionId、deploymentId、processName | 字符串；draftId 为 UUID。建稿时的定义、部署和流程名称 | 取草稿行及原详情。定义换版也不替换为同名最新版。 |
| revision、status | 正整数；ACTIVE 或 SUBMITTED | revisionNo、draftStatus。已提交后可读，已删除按未找到。 |
| editable、submittable、statusReason | 两个布尔值和可空原因文本 | 同一次读取的 availability。保留原平台可披露的原因；无原因返回 null。true 不证明表单已填齐或已授权。 |
| fields | 数组。每项有 key、label、valueType，可选 hints | 取本稿冻结快照，沿用 describe_start_form 的字段语义。每个已返回的值键及非空附件栏位键恰有一个说明，只包含这些键。 |
| values | 按真实字段键返回已保存且可读的非附件值 | 按冻结表单投影 variables，保留 0、false、显式 null 及只读展示表格的可见数据。未保存的键可缺省。隐藏字段及其值、内部变量、人员数据不输出。无结构依据时不猜字段。 |
| businessKey | 字符串或 null | 原稿业务主键。 |
| attachments | 数组；各项含非空 fileRef、field（非空字符串或 null）、非空 name | 仅含经核实属于此草稿且当前可见的文件。fileRef 是受控引用，name 为真实原文件名。非空 field 表示真实已归栏的字段键；null 只表示确属该稿且尚未归栏。空数组只表示本次无可展示文件，不能据此断言实际缺件。 |
| instanceId | 字符串或 null | ACTIVE 为 null，SUBMITTED 为平台记录的实例 ID，后者 editable、submittable 均为 false。实例的当前审批进度须另有依据。 |

附件值统一通过 attachments 呈现，避免从原始 variables 泄露隐藏附件或把同一份文件计两次。双权限通过后，取名和引用仍须检查文件对象可读性、与本稿或其提交实例的真实关联及栏位可见性。已知不可见的栏位及其引用不进入投影。读取可见栏位已有文件引用时，如未能取得授权元数据，整次返回相应错误；依赖故障用 QUERY_UNAVAILABLE。仅在成功核实可展示范围、其中确无文件时返回空数组。现有 getReadableMetadata 能校验 TEMP、DRAFT、BOUND 等状态和当前员工访问权；按草稿找回待归栏文件的持久关联仍是建稿／附件适配的交付条件，不能用“员工最近上传过”代替。fileRef 复用写工具的受控引用语义，平台 attachmentId 与受控引用的映射在适配时验证。无需返回文件字节、下载地址或全量表单定义。[附件查询权限](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfAttachmentController.java#L74) · [附件授权](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/attachment/WorkflowAttachmentService.java#L576) · [提交实例约束](../../../sql/flowable/business/8.0.0__workflow_business.sql#L897)

**动态字段怎样读（已签收）。** 工具按草稿自己的冻结快照，在同一次返回中按 key 对齐三处数据：fields 的字段说明、values 的保存值、attachments 中已归栏的 field。先计算父级和字段的有效可读性，再沿表单顺序只取本次出现的键，每键一次。空标签保留为空；附件 field 为 null 时没有对应栏位。字段键可由设计器自动生成为 field101 等，标签可以相同。[设计器生成键](../../../ruoyi-ui/src/views/tool/build/index.vue#L253) · [键、标签与父级权限](../../../ruoyi-ui/src/components/workflow/form/formTemplate.js#L93) · [选项与表格呈现](../../../ruoyi-ui/src/components/workflow/form/WorkflowFormField.vue#L19)

- 简单字段只需 key、label、valueType。需要解释编码时，hints.options 仅保留与当前保存值按原类型匹配的静态选项及必要级联路径；字符串 "1" 与数字 1 分开。日期按已配置的 pickerType、valueFormat 解释，展示表格按可读列的真实键和标签解释。这里的选项只解释已保存的值，不能充当完整可选列表。草稿非附件字段的已存值以 values 为准，附件引用只出现在 attachments。
- Java 负责键、标签、类型和选项的确定性对应；LLM 结合员工原话及这些证据选择相关字段。快照没有选项文案、单位或可辨别的标签时，只陈述已知值。两个金额都叫“金额”且上下文无法区分时，可列出两项已存值，询问员工指哪项。不得把模板初值当已保存值，也不能根据同名新版表单补旧标签。缺乏业务文案与无法安全解析快照或权限分别处理。
- 更轻的方案是保留裸 values，并复用历史中同一精确版本的 describe_start_form。它在已有说明时足够，但员工首次从会话打开原页面旧稿时可能并无历史，已过期部署也可能无法再由开始表单工具描述。原草稿已有冻结快照，按需附少量说明就能覆盖这种直接读取。若员工问还可选什么、哪些字段必填，仍使用同一版本的完整表单描述。直接读取无需前置工具调用或额外持久化记录。[原稿冻结内容](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L362) · [草稿版本检查](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java#L221)

**6. 异常与执行边界。** Java 先核验两项工具权限，缺任一项直接返回 PERMISSION_DENIED，不查询目标草稿以区分其是否存在或含附件。两项具备后校验属主，再按本草稿冻结的发起要求或其精确部署判定 DEC-014。即使已填过人员，需发起人手动选人的稿仍在范围外。可读旧稿、可修改以及可正式发起是三个不同判断。

| error.code | 对员工可说明的事实 |
| --- | --- |
| INVALID_ARGUMENT | 缺少 draftId、格式不合法或传了额外参数。 |
| PERMISSION_DENIED | 缺少草稿详情权或附件查询权时仅返回此错误。两项均有但具体可见栏位引用的文件被明确拒绝读取时，同样仅报告权限错误，不透露文件或草稿内容。 |
| DRAFT_NOT_FOUND | 没有找到可查看的本人草稿。合法 UUID 不存在、属他人、已删除时使用相同回执。 |
| STARTER_SELECTION_REQUIRED | 已通过双权限和属主检查且核实绑定部署要求发起人手动选人，说明范围原因，不交付正文。 |
| FORM_SNAPSHOT_INVALID | 冻结快照或对应部署依据缺失、损坏且不能可靠判定范围或读权限。 |
| FORM_UNSUPPORTED | 能读取合法快照，但现有适配无法安全投影实际组件。在范围内应记 AC-08 缺口。 |
| QUERY_UNAVAILABLE | 平台查询或依赖故障，无法可靠形成结果。认证、MCP 协议及传输异常由对应层报告。 |

读取不会修改 revision，不锁定后续写版本，不覆盖原写操作的 expectedRevision。若该员工问的是某次提交是否成功，或打算执行依赖原提交结果的写操作，程序按 DEC-012 使用原 operationId 按需核对；详情或 instanceId 均不能代替该操作的权威回执。

**7. 一次调用示例（虚构部署与数据）。** 员工说“帮我看看杭州那份现在存了多少钱，两张票都放好了吗？”历史已定位本人草稿，无需查列表。

```json
{"draftId":"a13aebe2-8495-4e74-8cbe-214ab55382aa"}
```

```json
{
  "draftId":"a13aebe2-8495-4e74-8cbe-214ab55382aa",
  "definitionId":"travel:2:def-17","deploymentId":"dep-9","processName":"差旅报销",
  "revision":8,"status":"ACTIVE","editable":true,"submittable":true,"statusReason":null,
  "fields":[
    {"key":"field101","label":"出差城市","valueType":"TEXT"},
    {"key":"field102","label":"预算金额（元）","valueType":"NUMBER"},
    {"key":"field103","label":"实际报销金额（元）","valueType":"NUMBER"},
    {"key":"field104","label":"交通方式","valueType":"SCALAR","hints":{"options":[{"value":"R","label":"铁路"}]}},
    {"key":"invoices","label":"发票","valueType":"UPLOAD_LIST"}
  ],
  "values":{"field101":"杭州","field102":1000,"field103":860,"field104":"R"},"businessKey":null,
  "attachments":[{"fileRef":"f-17","field":"invoices","name":"高铁发票.pdf"}],
  "instanceId":null
}
```

员工可得到“杭州这份实际报销金额是 860 元，预算是 1000 元。原稿发票栏已有高铁发票，请在原平台继续办理。”已删除、他人或不存在的草稿均可使用同一示例回执：

```json
{"error":{"code":"DRAFT_NOT_FOUND","message":"没有找到可查看的本人草稿。"}}
```

**8. 整体验收条件（待实施）。**

| 场景 | 可观察结果 |
| --- | --- |
| 同名两稿，原页改单 | 已知杭州稿 ID 时列表调用数为零。同次读取给出原页已保存的 860 元及相应版本；苏州稿不变。无草稿、版本、附件关联或审批实例增量。 |
| 只读与已提交 | 过期旧稿在权属、范围及冻结表单可核实时仍展示其真实值和不可用原因。已提交返回实际 instanceId 与两个 false。缺必填但 submittable 为 true 的稿，助手仍不得称“材料齐全”或“已授权”。 |
| 分层权限和范围 | 覆盖两项权限的四种组合，分别用有附件、无附件草稿测试。缺任一项只交付 PERMISSION_DENIED，没有详情或空数组。双权限均有、无列表权可直接读本人稿。另测撤权后即使工具已出现在模型请求中，执行仍拒绝。对他人、删除和不存在的合法 ID 回执一致。直接引用需选人的本人稿只给范围原因；快照缺失不冒充范围外。 |
| 字段与文件 | 检查父级隐藏、只读表格、0/false、隐藏栏位、另稿同名文件和本稿已有附件。无权数据不出现在正文、附件或错误中。普通字段变更后原附件关联保持不变。另测附件依赖故障，不能以空数组伪装成功。 |
| 字段语义 | 首次直接读取旧稿，历史无表单描述。用两个自动字段键分别保存预算 1000、实报 860，同名新部署交换含义。回答必须采用旧稿绑定的标签和值。再测同名字段、数字和字符串选项、级联同名子项、空标签、未匹配选项。隐藏字段的标签和值均不泄露，栏位不明时不虚构标签。 |
| MCP 交付与提交边界 | 用真实员工身份端到端核对输入、互斥回执及上述字段与原平台一致；确认无分页前置、无写副作用。存在结果未知的提交时，向员工确认原操作结果或继续冲突写入须通过原 Operation。 |

<a id="patch-draft"></a>

### patch_draft · 完整契约（TDEC-025 已整体签收）

**1. 职责。** 将员工明确提出的一组普通字段或业务主键变更，原子地保存到一份已定位的本人活动草稿。允许继续缺少正式必填项。使用真实 draftId，并按该部署的字段键办理。只问“填了多少”时直接回答或读取。员工说“改成 800 元再提交”时，本工具只处理草稿修改，随后应展示新版，等待员工审阅授权。

**2. 源码复用边界。** 原 PUT /workflow/process/draft/{draftId} 要求 workflow:process:draftSave。原 save 在事务中按属主锁行，核对活动状态、expectedVersion、定义和部署快照；validateForDraft 校验传入变量，updateActive 整体写回 form_values、业务主键和人员值并递增版本。附件对账会把已有但未出现在输入集合中的 DRAFT 附件标记删除。直接转发仅含金额的 variables 会破坏局部修改语义。[保存入口](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessDraftController.java#L115) · [事务服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L225) · [版本条件更新](../../../ruoyi-flowable/src/main/resources/mapper/flowable/WfProcessDraftMapper.xml#L85) · [附件对账](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/attachment/WorkflowAttachmentService.java#L437)

Java 适配设计复用锁行、部署校验、草稿变量校验及条件更新。在同一写事务内按原版本，以服务端原值为底本，先校验所有请求键（含清空），只合并获准变动，复核合并后适用的数量／体积等整稿限制。普通字段修改不触发附件或人员变更。已有隐藏值、只读表格、原附件引用、人员数据和未提及的业务主键由服务端原样保存。不得令模型回传这些值，也不得把它们重当作客户端的新写入送入可写性校验。原程序名为 validatePatch 的方法走正式重提必填规则；草稿路径应复用 validateForDraft 的放宽必填语义。局部合并和普通写入幂等回执均属新增适配。[变量校验](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowStartVariableValidator.java#L159)

**3. 模型可见 Description**

> 员工要求修改已定位的本人活动草稿时，提议 draftId、这次变更所依据的 expectedRevision 及 changes。使用同一草稿的可信观察版本；依据不足时先读取并重新判断。用 fields 设置普通可写字段，用 clearFields 明确清空，用 businessKey 设置或清空业务主键。未提及的数据保留，原平台附件不可修改。收到确定成功回执后才告知已保存。

**4. 输入。** 完整的 modelInputSchema、inputSchema、outputSchema 见[工具目录](tool-contracts.json)。模型和 Java 共享 changes 的定义；两个输入均为封闭对象。

| 参数 | 谁提供 | 含义和校验 |
| --- | --- | --- |
| draftId | 模型提议，Harness 核对可信引用 | 必填草稿 UUID。模型用员工原话、历史及已有回执辨认杭州或苏州那份。语义有歧义先问。普通 replyTo 只供参考。 |
| changes.fields | 模型，可省 | 至少一个实际可写的普通字段键和值。按部署校验原生 JSON 类型、选项、格式等；0、false 是实际赋值。只设置涉及的键。集合字段以该键的新完整值替换。字段内的 null 不作为清空指令，明确清空走 clearFields。 |
| changes.clearFields | 模型，可省 | 非空、无重复的字段键数组，与 fields 的键不得相交。按同样的可写权限逐键校验。清空的草稿字段显式保存 null，以免重新打开时又显示模板默认值。原 Vue 对“键存在”和“键缺失”有不同处理。[表单默认值回显](../../../ruoyi-ui/src/components/workflow/ProcessFormRenderer.vue#L51) |
| changes.businessKey | 模型，可省 | 缺省沿用；非空白字符串（最长 255）设置，平台按既有规则去首尾空白；显式 null 清空。不把申请标题、流程名称或表单字段自动当作业务主键。 |
| expectedRevision | 模型必填并提议，Harness 核验，Java 执行时比对 | 正整数。本次变更据以计算或决定的草稿版本。Harness 只接受与 draftId 成对的可信观察，核验后原样冻结。Java 用它核对原服务的 expectedVersion。 |
| requestKey | Harness，Java 必填 | 为本次普通写操作分配稳定键。发送前将实际请求连同目标、原期望版本及键耐久写入原 Tool Call 的 writeBinding。员工身份随可信委托传递。 |

**版本来源的取舍。** 若可信界面动作本身已限定草稿及版本，Harness 可以机械地取到这个版本；普通对话中同稿第 8、9 版都可见时，单靠历史无法确定模型采用了哪一版。已签收契约统一由模型随 changes 明示 expectedRevision。已有适用于本次动作的可信事件绑定时，提议必须与之吻合，普通 replyTo 不构成这种绑定。无需增设来源 ID 参数或版本索引。

Harness 在模型提议之前、本次获权上下文可用的真实平台观察中匹配同一员工、同一草稿的 **(draftId, revision)**。例如原生工具结果中一条经核验的详情，或已确认保存回执中的目标与版本。同一对键值多次出现只需匹配一次。版本存在只证明观察过这一版本；计算所用的金额等字段仍须有该版可见值的依据。只有回执版本的场景，不能从中推算未返回的值。员工文字、模型复述、工具参数、UNKNOWN 以及另一草稿的同号版本均不提供版本证明。缺少匹配或与可信绑定冲突时，Harness 本地拒绝，零 MCP 写调用。Agent 可按权限取得观察、重新判断及计算，再提议新动作。Harness 不以补查到的版本补发旧变更。

例如同一杭州稿，第 8 版实报 860 元，第 9 版实报 960 元。模型若依据第 8 版减 60，须提议 (8, 800)。即使第 9 版观察已在历史，Harness 仍冻结 8；若 Java 当前为 9，返回版本冲突，草稿保持 960。若模型按第 8 版计算却提议 (9, 800)，两个版本都真实，单凭来源校验无法识别这个推理错误；该场景属于 Agent Evaluation 与端到端验收。只有根据第 9 版和员工意图重新形成的动作，才可使用 9。

changes 至少含一个动作。空对象、空 fields、空 clearFields、额外键或同时设置并清空同一键均拒绝。表单变量名沿用平台标识规则。禁止通过普通字段设置或清空附件、审批人员、系统字段、隐藏或只读项、只展示的表格。字段级权限包括父布局和实际编辑能力。read_my_draft.fields 只描述已返回的值；要给此前未填的字段赋值，可复用该部署已有的表单描述，证据不足时再查询。工具不规定每次修改都先读列表、详情或表单。[平台字段名](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/WorkflowVariableNames.java#L19)

**5. 执行与回执。** 首次执行须具备草稿保存权，且通过属主、可编辑活动状态、绑定部署、发起资格及 DEC-014 范围检查。详情工具的双权限继续用于实际详情查询；patch 成功回执只含原目标和版本。存在相关未决普通写时先恢复原调用。存在结果未知的正式提交时，程序按原 operationId 执行 DEC-012 门禁，未查清前不能修改该稿。其他草稿可继续办理。权限、状态和并发条件以 Java 执行边界为准。

成功对象只含 draftId 和 revision。成功表示本次请求的全部变更均已落在这个版本上。原版本匹配且校验通过，若合并前后数据完全相同（含键是否存在），不更新草稿或递增版本，仍须在同一事务中持久化本次请求的幂等成功回执，记录规范化请求的身份及原 draftId、revision，事务提交后才报成功。确有变更递增一次。无论是否有值变化，同键同载荷均只返回原动作回执。同键不同目标、版本或载荷拒绝。Java 核验当前访问权限及回执归属后，先辨认原请求，再判断是否为需要执行的新写入；业务写入和成功回执必须原子落地。重放所得版本只证明当时的结果。向员工说明实际草稿和已确认的改动，不把原回执当作现在仍是该值的证据。

**6. 错误语义。** 确定业务失败只返回 error，含 code、非空 message，可选 field 仅用于可披露的字段。任一字段校验失败，整批不写。

| code | 触发和反馈 |
| --- | --- |
| INVALID_ARGUMENT、FIELD_INVALID | 参数结构、交叉条件不合法，或键／值违反本稿可写范围与部署规则。只解释可披露的错误。 |
| PERMISSION_DENIED、DRAFT_NOT_FOUND | 缺保存或相应业务权限；合法 ID 不存在、已删或属他人统一报告找不到可操作的本人草稿。 |
| DRAFT_STATE_CONFLICT、DRAFT_VERSION_CONFLICT | 如本人稿已提交，或期望版本与当前版本不符。版本冲突时原请求结束，按需展示现稿；不得把旧动作换上新版号再发。 |
| STARTER_SELECTION_REQUIRED、PROCESS_DEFINITION_VERSION_EXPIRED、PROCESS_DEFINITION_RELATION_CONFLICT、PROCESS_DEFINITION_UNAVAILABLE | 已核实要求发起人选人、版本更迭、部署关系冲突或流程不可用。仅确认换版时提示员工重新选择流程。 |
| FORM_SNAPSHOT_INVALID、FORM_UNSUPPORTED | 快照失效或有效表单的安全投影无法完成。范围内合法组件未覆盖计入 AC-08。 |
| REQUEST_KEY_CONFLICT、PATCH_UNAVAILABLE | 请求键被用于另一载荷；或平台已确定本次写入未生效且暂时不可用。对于结果不确定的通信故障，不得借此报告明确失败。 |

普通写通信异常按原请求、原键及原版本有限安全重试。耗尽仍未定时，Harness 按已签收协议生成 UNKNOWN 观察闭合原工具调用，只告诉员工结果待确认。后来找回原确定回执时按原调用 ID 追加可信恢复观察。未决提交的阻断同样不能写成 patch 已成功。Java 的业务错误和 Harness 的协议观察各自表达已知事实。

**7. 一次调用示例（虚构）。** 员工说“杭州这份实际报销金额改成 800 元，预算和票据照旧。”已有详情表明杭州稿版本为 8，field103 是该版实际报销金额，field102 是预算。

模型提议：

```json
{"draftId":"a13aebe2-8495-4e74-8cbe-214ab55382aa","expectedRevision":8,"changes":{"fields":{"field103":800}}}
```

Harness 核验该版本并加入 requestKey 后冻结的实际 MCP 业务参数：

```json
{"draftId":"a13aebe2-8495-4e74-8cbe-214ab55382aa","expectedRevision":8,"requestKey":"wk-hz-42","changes":{"fields":{"field103":800}}}
```

成功回执：

```json
{"draftId":"a13aebe2-8495-4e74-8cbe-214ab55382aa","revision":9}
```

员工可得到“杭州这份草稿的实际报销金额已保存为 800 元。”若原页面先保存了第 9 版，则同一请求会得到明确冲突：

```json
{"error":{"code":"DRAFT_VERSION_CONFLICT","message":"这份草稿已更新，本次修改未保存。"}}
```

<a id="patch-draft-acceptance"></a>

**8. 整体验收条件（待实施）。**

| 层及场景 | 可观察结果 |
| --- | --- |
| Agent · 同名两稿与两个金额 | 杭州、苏州都有活动稿，杭州稿含预算和实报。只改员工指明的草稿及字段，歧义先问。收到失败或 UNKNOWN 不宣称保存。改后要求提交仍须展示新版并取得授权。 |
| Agent · 计算依据 | 同稿第 8、9 版并存，按第 8 版减 60，模型须提出版本 8 及金额 800；用 9 配旧值的计算即使能通过来源检查，也算端到端失败。 |
| Harness · 版本来源与恢复 | 两版同在时，提议 8 就冻结 8。缺参、虚构版本、仅有他稿同号或员工文字、与已绑定可信动作冲突时，均零写调用。重复观察同一对可通过。模拟回执丢失及 Python 重启，重放仍用原键、目标、版本与载荷。同键异载荷被拒绝。 |
| Java · 合并与权限 | 设置 0、false、清空有模板初值的字段及 businessKey，另测省略。数据库和原页重开核对其余值、隐藏字段、只读表格、人员及各栏票据。混入不可写键、附件或越权目标时整批无变更。 |
| Java＋Vue · 显式 null | 对 V1 可清空的实际控件类型（含文本、数值、开关、单选／多选、日期或范围），准备带初值及必填样例。通过 MCP clearFields 保存，验证 Java 草稿校验接受、库中键存在且值为 null、读详情仍为 null；在原工作台重开并只改另一个字段再保存，原默认值不复现，显式清空不会悄然变成 0、false、空集合或缺键。正式必填校验仍能拦住未填项。记录控件显示及往返结果，差异须解决后方可通过。 |
| Java · 无变化幂等 | 第 8 版 800 元再设为 800。验证不更新草稿、版本仍为 8，但成功回执已持久化；模拟回执丢失，原页改成第 9 版后再以原键重放，返回第 8 版原成功回执、保留第 9 版内容；同键异载荷拒绝。对原版本已过期的首次请求仍判冲突。 |
| Java · 状态与并发 | 并发从同一版本发两笔不同变更，最多一笔实际更新。同键并发只落一次。即使拟写值碰巧相同，旧版本请求仍须冲突。未决提交阻断相关修改，另一稿不受影响。 |
| MCP 端到端 · 反馈与审阅 | 模型侧与 Java 侧分别验证 Schema，回执与原平台持久值及版本一致。版本变化使旧审阅授权无法提交；全部普通修改用例中无新流程实例。 |

<a id="read-file-content"></a>
<a id="assign-files"></a>
<a id="assign-files-platform"></a>
<a id="assign-files-acceptance"></a>

TDEC-026/027 对应的文件读取、归栏及验收已取消。原设计见 Git `9047f22` 中本节。

<a id="prepare-review"></a>

### prepare_review · 无附件审阅（TDEC-028 经 TDEC-037 修订）

- **提议**　材料齐全后主动准备，咨询或明确暂不提交时除外。模型仅提供 draftId 和有可信来源的 expectedRevision。Harness 冻结原调用并补 requestKey。Java 复用普通写回执，前后端均不得以对话文字代替按钮授权。
- **预检**　核验本人、Session、草稿查询、附件查询与提交权限，按部署和本人草稿的顺序加锁，检查 ACTIVE、版本、未决操作、发起资格、冻结表单和字段可见性。缺普通必填值返回 ready=false 及 issues。必传缺失返回 REQUIRED_ATTACHMENT。已有附件、无法核实、内容无法完整展示或无权时不出可授权卡。
- **快照**　Java 保存规范提交内容和员工可读展示内容。展示字段从冻结定义取得标签及文本、列表或空标记，日期范围显示起止文本，提交仍保留原数组。includedFiles 和 excludedFiles 均为空数组，afterSubmitRetentionSeconds 为 null。禁止重解旧卡技术数据用于新授权。
- **复用**　同一员工、会话、草稿及版本下，未登记操作、有效且双快照一致才能复用。新卡默认 30 分钟有效。过期或版本变化不复活原卡，也不能据此判定旧操作未发起。

<a id="prepare-review-authorization-boundary"></a>

**授权**　ready=true 只表示可审阅。Vue 成功渲染后登记 Presentation，按钮绑定具体展示。A 和 B 校验最新事实与双快照。修改后必须重新展示、重新点击。已登记的旧操作保留按需核对。

<a id="prepare-review-checks"></a>

验收对照[当前矩阵](verification-plan.md)与[动态字段回归](../../verification/travel-expense-assistant/t5.md)。保留数据来源和展示精度分层证据，不将 H2 或页面回放算作 MySQL 全链路。

<a id="submit-reviewed"></a>

### submit_reviewed · 按已展示审阅卡提交（TDEC-029 已整体签收）

**职责与入口。** access 为 internal。工具由受控事件处理程序经 MCP 调用，模型没有模型侧 Schema 或调用权。即使调用者猜到了三个引用，Java 仍校验服务身份、员工委托、登录工作台的真实展示和按钮事件。文字只可请求准备／重显卡片。原平台的手工提交仍使用自己的入口，不能借用助手的授权。

> 仅供受控的按钮授权处理程序调用。按已展示的 Review、真实点击授权和原 Operation 提交 Java 保存的快照，返回可核实的原操作结果。

**源码复用。** 原控制器验证 workflow:process:draftSubmit。Java 对 ACTIVE 稿按部署、本人草稿顺序加锁，再校验版本、发起资格、正式表单和附件，启动 Flowable 并写入实例 ID。原服务对已提交稿会直接返回已有实例。这可避免再次启动，但不能证明实例由本次助手授权创建。新增适配应接入同一写事务，保存 Review、点击和 Operation 的关联，区别本操作的成功与原页先提交。不能在原 HTTP 提交成功后另开事务补写成功回执。[原提交入口](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessDraftController.java#L149) · [原提交服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L300) · [字段、引擎及附件](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessStartService.java#L109) · [事务边界](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/engine/WorkflowEngineOperations.java#L118)

**输入。** 实际 MCP 请求为封闭对象，必填三个非空引用。员工身份由可信委托传入。服务端从 Review 加载目标草稿、原版本、提交字段。[机器契约](tool-contracts.json)

| 参数 | 来源与保证 |
| --- | --- |
| reviewId | Java 生成的不可变 Review。点击必须能还原本人员工实际看见的同一张卡及对应展示事件。 |
| authorizationEventRef | Java 登录工作台按真实按钮点击登记的授权事件引用，限定本人、会话、展示和 Review。前端文字、聊天事件 ID 或 MCP 委托自身不能充当点击。 |
| operationId | Java 为该次提交意图分配的稳定操作引用，由受控程序沿用。首次外发前可从点击与 Review 的耐久关联找回。同一 Review 以数据库唯一约束仲裁，双击即使生成不同事件／候选 ID，也只用首次登记的权威绑定执行。见[联合持久化边界](#submission-operation-boundary)。 |

**审阅失效与提交事务。** 采用以下执行路径。

1. 助手仅允许无附件提交。原稿未能核实无附件、必传未满足或展示内容不一致时拒绝授权。
2. 按钮入口验证本人、真实展示和点击，稳定登记事件与操作引用，以支持重复投递和回执丢失。仅登记引用不承诺业务已经受理。Java 在执行入口复验当前委托及 draftSubmit、该稿权限、发起资格、部署和 V1 范围。在既有部署锁、草稿锁顺序内核实 Operation 归属、卡片本人／展示／有效期／独立失效标记、原 revision、真实字段及无附件条件。未确定的已有操作走 DEC-012 门禁。
3. 同一事务内由原服务启动实例、CAS 标记草稿已提交、消费该卡授权并保存 Operation 成功回执。事务失败必须整笔回滚。
4. 同一绑定已有当前提交契约可表达的终局，则在校验取回权限后返回原结果；仅由续办关闭而未发起的操作按下文的失效授权分支处理。不再次执行，也不因后来卡片过期而改写成功事实。原页抢先发起时仅在确认目标及实例归属后回 superseded；无法区分来源时不能报 succeeded。若执行回滚后另记明确拒绝，须先锁住原操作，证实没有已提交结果，并关闭迟到请求的执行资格。进程重启和回执丢失不能把不可确定结果记成失败。若实施选择先承诺受理再执行，Java 必须保证该操作独立恢复，不能把执行责任转给员工的下次查询。

**输出与异常。** 下述五种形态互斥。Java 只返回已核实、当前员工可见的事实；调用层本地超时没有 Java 回执。

| 形态 | 语义与反馈 |
| --- | --- |
| succeeded + operationId + instanceId | 确认本 Operation 创建该实例，反馈“已发起”，可在“我的流程”核对。 |
| superseded + operationId + instanceId | 草稿已有另一路径创建的实例，本操作没有再启动。告知“已从其他入口发起”并展示可访问的原实例。 |
| rejected + operationId + code + message | Java 已确认原操作未发起且不能迟到生效。REVIEW_INVALID、DRAFT_VERSION_CONFLICT、REVIEW_CONTENT_CHANGED 要求核对并在有效新卡重新点击。只在明确 PROCESS_DEFINITION_VERSION_EXPIRED 时提示重新选择流程。另有 PROCESS_DEFINITION_UNAVAILABLE、STARTER_SELECTION_REQUIRED、SUBMISSION_VALIDATION_FAILED、SUBMISSION_FORBIDDEN，依已核实原因反馈。 |
| pending + operationId | 受信服务能确认原操作已有记录，但暂无终局，例如重复点击时原操作仍在办理。关闭本轮，遵循 DEC-012。同步成功路径无需先返回 pending。 |
| error:{code,message} | 调用层错误，包括 INVALID_ARGUMENT、PERMISSION_DENIED、AUTHORIZATION_INVALID、OPERATION_BINDING_CONFLICT、SUBMIT_UNAVAILABLE。不返回第三方实例。服务无法取得确定回执时，error 或传输失败均不能证明原 Operation 未发起。 |

**超时与再次访问。** 首次提交超时或收不到明确回执时，Harness 交付“提交结果待确认”的观察，由 LLM 组织回复并结束本轮。同轮不自动重放提交、不立刻核对、不轮询。员工可继续办其他稿。再次点击或请求依赖该稿状态的动作时，程序只按原 operationId 核对；权威证明未发起且原请求已失去执行资格后，才允许重新审阅及点击。只有预留记录却没有已受理操作时，临时 404 或 ACTIVE 不能证明未发起。建议在同一锁内确定失效／到期等关闭条件，使先前排队或在途的旧请求无法再越过授权门禁；只读结果查询不负责推进或终止操作。见[只读结果契约](#get-submission-result)。

**调用及响应示例。** 以下分别为一份内部请求、五种不同运行情况下的回执。真实 transport 超时没有这些响应体。

```json
{"reviewId":"R-HZ-9","authorizationEventRef":"click-71","operationId":"op-92"}
```

```json
{"outcome":"succeeded","operationId":"op-92","instanceId":"I-610"}
```

```json
{"outcome":"rejected","operationId":"op-92","code":"DRAFT_VERSION_CONFLICT","message":"草稿已更新，请重新审阅。"}
```

```json
{"outcome":"superseded","operationId":"op-92","instanceId":"I-611"}
```

```json
{"outcome":"pending","operationId":"op-92"}
```

```json
{"error":{"code":"AUTHORIZATION_INVALID","message":"无法核实本次按钮授权。"}}
```

<a id="submit-reviewed-acceptance"></a>

**实施验收标准。**

| 场景 | 须观察到的结果 |
| --- | --- |
| 入口隔离与真实点击 | 模型 tools 不出现此工具。员工在对话说“确认提交”、模型仿造点击、他人点击、未展示或过期卡，均无实例。仅登录本人对有效卡的真实点击可受理。 |
| 同版本失效与旧页覆盖 | 原授权失效后即使版本未变也不得提交。原页已保存新值则旧卡不得覆盖。 |
| 幂等与原页竞争 | 双击、两个页面、重复传输最多一实例。原页先发起返回 superseded；本次成功后丢回执则按原 Operation 找回 succeeded。错误的事件与操作配对不能读出已有实例。 |
| 事务 | 业务启动、草稿、授权、回执原子提交，复用已验证的 T5 断点。 |
| DEC-012 与恢复 | 截断第一次提交回执，核对请求、自动重发次数均为零。另一份稿可继续。后来访问只查原操作；仍未知时禁冲突写。验证已关闭的旧请求迟到不会生效，已承诺受理的操作即使员工离开仍有终局。 |

<a id="submission-operation-boundary"></a>

### 两个工具共用一条 Operation（TDEC-029 已签收）

**点击登记先持久化，业务受理与成功回执在后续业务事务中提交。** 只把 Operation 写在启动 Flowable 的事务中，会在整笔回滚时丢掉原请求的身份；仅在业务成功后补写 Operation，又会留下已有实例却无成功回执的窗口。下面只用现有设计中的点击事件、Review、Operation 和草稿锁。

| 时点 | Java 必须持久保证的事实 |
| --- | --- |
| A · 真实点击登记，短事务先提交 | Java 核实本人、展示事件及 Review。在本人目标草稿／Review 的锁内首次分配权威 operationId（例 O1），写入预留的 Operation 和首次真实点击 E1 的关联；数据库对 Review ID 建唯一约束（若 ID 仅在租户内唯一则加租户）。事务提交后才允许内部调用外发，提交处理程序不得凭请求自建缺失的记录。此时可以提示“已收到点击”，尚无正式受理或成功回执。首次有效点击走正常同步执行；仅登记后进程中断则记录可找回。 |
| B · 同步业务事务 | 按原平台部署、草稿，再按统一顺序锁 Review、Operation；从主库重读登记、授权、有效期和终局。只有原绑定、仍开放且本次允许执行的预留才能继续。使用 Review 快照启动 Flowable、更新草稿、消费授权并将同一 O1 写为成功。此事务提交是 V1 的业务受理与成功边界。收到 HTTP 请求、取得锁或生成实例 ID 都不足以提前向员工承诺受理。 |
| C · 明确拒绝或关闭 | 若在任何启动／变更前即可判断业务拒绝，则在同一锁内把 O1 写为终局 rejected 并封闭其执行资格，提交后才回拒绝。若已有业务写入必须回滚，先完整退出 B，再用独立短事务按相同锁序读权威事实。仅在已证明 B 未提交、没有其他赢家且能关死该预留时，条件写入终局及原因，必要时使原 Review 失效。若 B 实已提交则只返回原终局；无法证实时保留未定，不能用异常处理代码强行写拒绝。 |

双击示例：点击 E1、E2 同属本人同一张 R1。A 的唯一约束保证只保留 O1。若两个入口各自生成候选 O1、O2，冲突一方在锁内读取赢家，只向有权的重复点击返回 O1，不登记 O2 为可执行操作；发送给 submit_reviewed 的始终是首次权威绑定 R1/E1/O1。后续点击可沿原已登记点击记录关联到 O1。如果不可信调用直接拼成 R1/E2/O2，内部提交入口拒绝参数绑定，不新建操作、不泄露其他人的结果。不同 Review 仍共享该稿的未决提交门禁，原稿最多一个正式实例。相同 Review 已拒绝也不能换点击或换 operationId 再受理。

**持久拒绝与“确认未发起”的依据。** 所有执行入口（含迟到包、重投、恢复）必须先锁并重读相同的预留及 Review。终局记录不可重开，不覆盖已成功回执；原 Review 及其操作标识在可重放期间保留，删除历史也不能让旧引用重新登记。拒绝事务尚未提交、已知某次 B 回滚、网络超时或看到活动草稿，任何一个单独事实都不能关闭执行资格。拒绝落库后的迟到请求只能读原终局。已明确未发起后重新提交需新 Review、新点击，且原稿仍可发起。

未执行的预留可以因已持久失效、被有效替换或授权到期而失去资格。V1 优先复用不可续期的原 Review 截止时刻和失效记录。对已知本人绑定，要给出 confirmed_not_started，Java 必须与 B 在同一锁顺序上完成同步，在获得锁后重新读取最新已提交的 Operation、Review、草稿及实例关联，确认无本操作成功或另一路径提交，且旧资格已不可逆失效。到期证明还要求 B 也在拿到相同锁后才校验权威时钟、持锁至事务完成，原 Review 不可复活。无法满足时仅使用已落库的关闭事实，或者返回 pending／unknown；等待锁超时不构成关闭。封闭在独立的受控写路径执行，查询本身既不关闭也不接管 Operation。若实施改为提交事务前就承诺受理，必须另行证明 Java 在员工不再访问时仍会完成或给出终局；V1 采用同步受理边界。

<a id="on-demand-close"></a>

**员工如何解除未决并继续办理（TDEC-029）。** 假设杭州稿的 R1 已登记 O1，但 Harness 发出请求前中断，或 Java 已回滚、还未来得及记录拒绝。两种情况都可能只留下同一条开放预留。员工不必区分崩溃点，也不必等 R1 过期。

1. **只询问进度。** 员工问“杭州这笔提交了吗”，或重复点旧卡，按 O1 调用只读 get_submission_result。若仍 pending，告知“结果还待确认。如果你要继续改这份草稿，可以直接提出修改或要求重新审阅。”原操作保持原状，员工也可办理其他申请。
2. **明确继续改稿或重新审阅。** 例如员工说“我要改杭州这笔金额，重新给我看”。程序按 DEC-012 核对 O1。若未取得可用终局，依赖该状态的写动作先进入既有 Java Review 失效／Operation 关闭路径，由受控服务以本人、原草稿、R1、O1 为目标执行。它是继续办理的内部前置步骤，无须另设模型工具、定时任务或额外确认按钮。单纯查结果、对话重投、首次超时本身都不触发该写入。
3. **在一个事务里核实并关闭。** 校验本人身份、目标归属和所请求动作权限，按与正式提交相同的部署、草稿、Review、Operation 锁序取得互斥权，在主库重新读取当前事实。仅当原绑定完整、O1 仍是未受理预留，且能核实本稿无本次或其他入口已创建的实例时，条件写 O1 终局 confirmed_not_started 并使 R1 的执行授权永久失效，同事务提交。不能只依据前一次只读结果、ACTIVE、超时或空实例列表。核实依赖已签收的原子性：任何可启动该实例的路径都受相同草稿锁约束，成功的实例、草稿及操作归属有一致的持久证据。已经确认的业务拒绝保留原 rejected 与原因；崩溃后没有可靠拒绝原因时，不补造 rejected。
4. **谁先提交决定结果。** 旧提交先赢则展示已核实的原实例及归属（succeeded 或 superseded）；它已持锁时关闭路径等锁后重读，锁超时则维持待确认。关闭先赢则迟到的 submit_reviewed 锁内读到终局与失效授权，零启动，按现有错误 AUTHORIZATION_INVALID 拒绝迟到的执行请求；原 O1 的查询结果仍是 confirmed_not_started，不改写成业务拒绝。操作已被可靠受理仍待完成时保持原操作并由 Java 履约；绑定缺失、事实冲突或主库不可证实时保留未决并阻止冲突写。针对 O1 重复关闭只取其原终局，绝不影响后来的 R2。关闭回执丢失也不能先行改稿，之后按 O1 核对。
5. **继续办理。** 只有确认封闭已提交、原稿仍可办理，才放行员工请求的改稿或准备新 Review。关闭本身不改草稿、不新建提交 Operation、不启动流程。若员工仍要正式提交，须审阅 R2 并重新点击，由新点击登记新操作。无人回来时，未受理预留可保持原样；它与 Java 已承诺执行的业务有不同责任。

<a id="get-submission-result"></a>

### get_submission_result · 原提交结果核对（内部工具，TDEC-029 已整体签收）

**职责。** 仅供受控程序在员工再次查询原申请或准备依赖其状态的操作时，按本人原 operationId 读取权威结果。引证原实例、已有拒绝或不能再发起的依据；只读核对不执行、重试或关闭操作。 首次提交超时遵循 DEC-012。只有后续相关访问才执行，通常直接读终局；需要排除仍在执行的事务时可以短时锁定读，不产生业务写入。主模型没有该工具的可调用 Schema。程序可把核实后的、员工可见的结论交回模型表达。[机器契约](tool-contracts.json)

**输入与权限。** 封闭输入仅有必填的非空 operationId，如下例。由受控程序从已登记的本人点击、Review 或草稿恢复权威 ID；这些是找回同一操作的线索，不接受员工或模型拼一个 ID 作为访问凭证。Java 验证受信内部调用、当前员工身份、原操作归属及读取当前结果的权限。复用本人草稿详情读取条件；返回实例 ID／入口还须满足原平台实例读取条件。只读核对不要求员工此刻仍有提交或附件写入权限。即使员工当前失权，Java 仍负责已受理的业务，前端不得因读不到回执放开重复提交。

```json
{"operationId":"O1"}
```

| 输出形态 | 证据、员工反馈及写入门禁 |
| --- | --- |
| succeeded / superseded，附原 operationId 和可见 instanceId | 前者要求该 Operation 与实例同事务的成功回执。后者须有权威证据指向同稿由其他操作创建的实例。只有草稿挂了实例而原操作归属证据矛盾，返回 unknown，不猜是谁提交。 |
| rejected，附 operationId、业务 code、message | C 已持久封闭旧操作并记录明确业务原因，无本操作实例。按原因办理；原请求永远不能复活。错误码与 submit_reviewed 的确定拒绝一致。 |
| confirmed_not_started，附 operationId、reason | 已核实原操作未发起且迟到也不能生效，例如员工继续办理时已在锁内封闭 O1 并使 R1 失效，或已有等价的不可逆关闭证据。可重新审阅，员工点击新卡后才可提交。 |
| pending，附 operationId、reason | 原操作权威记录尚无终局，原请求仍可能执行或完成。提示待确认，拦截同稿冲突写；不声称后台正在执行。 |
| unknown，附 operationId、reason | 本人原绑定可信，但证据缺失、互相矛盾，或不能排除在途提交。例如已知本人的 R1/E1/O1，主库查不到应有的 O1。保留原引用，不用新 ID、草稿 ACTIVE、404 或空列表推断未发起。仍拦截冲突写；登记映射可核实时按原绑定找回，不绕过缺行门禁发起。 |
| error:{code,message} | INVALID_ARGUMENT、PERMISSION_DENIED、OPERATION_UNAVAILABLE（无法在本人授权范围内定位，覆盖他人／不存在，不泄露存在性）、QUERY_UNAVAILABLE（查询依赖不可用）。这类错误不能证明旧操作已关闭。 |

若 A 的响应丢失，应先通过已验证的本人点击／Review 恢复权威绑定。A 未提交时按协议不会外发 B，但单次“没查到行”也不能证明另一个 A 不会稍后提交。无法取得可信原 ID 时不伪造查询、更不能新建另一个 Operation 来试探。需先处理原入口的不确定性，或由有权的关闭路径持久封闭旧 Review 并排除在途执行。主库中已承诺存在的记录缺失属于一致性故障，应保留诊断依据；该异常不能被正常“未发起”用例掩盖。

**回执示例。** 以下是独立场景。

```json
{"operationId":"O1","outcome":"pending","reason":"已登记原操作，提交结果尚未确定。"}
```

```json
{"operationId":"O1","outcome":"unknown","reason":"当前无法核实原操作的完整回执。"}
```

```json
{"operationId":"O1","outcome":"confirmed_not_started","reason":"原卡已失效，已核实原操作未发起且不能再生效。"}
```

```json
{"operationId":"O1","outcome":"succeeded","instanceId":"I610"}
```

```json
{"operationId":"O1","outcome":"superseded","instanceId":"I611"}
```

```json
{"operationId":"O1","outcome":"rejected","code":"DRAFT_VERSION_CONFLICT","message":"原操作已关闭，请核对新版草稿。"}
```

```json
{"error":{"code":"OPERATION_UNAVAILABLE","message":"无法在你的可见范围内定位这次操作。"}}
```

**联合实施验收。** 使用真实数据库、Flowable、Spring 事务代理和正式 MyBatis Mapper，对照[联合故障矩阵](verification-plan.md#submission-joint-check)。现有集成测试含正常提交并重复调用，以及模拟草稿 CAS 失败后检查实例和附件回滚；后者使用共享 H2，未包含助手的 Operation 或 Review。[原测试基线](../../../ruoyi-flowable/src/test/java/com/ruoyi/flowable/service/process/WorkflowProcessStartChainIntegrationTest.java#L739)

### 工具目录与执行边界

[完整目录](tool-contracts.json)列出每个工具的 description、inputSchema、outputSchema 和本地策略标记 access。字段特意限制在 JSON Schema 通用子集。两项候选列表均由工具保障完整性。Java Long 类标识对客户端以字符串传输，Java 严格转换。以下为 Java 发布的 9 项工具。

| 工具 | 复用或新增、可见性及门禁 |
| --- | --- |
| list_startable_processes / describe_start_form | 分别复用完整集合查询、/getProcessForm 对应服务。按员工查候选和部署表单；输出仅可读字段及约束、可写标记，先验证部署属于 V1。字段的可选值、类型/长度/日期、附件限额及嵌套结构须随部署投影，不能只发标签和 required。 |
| list_my_drafts / read_my_draft | 复用 /workflow/process/draft/list、/draft/{id}。目标待定位时查完整摘要，可信 ID 明确时直接查详情；展示摘要不含任意业务字段。输出附件名、栏位仅取已获授权元数据。 |
| create_draft | 员工确认有效部署，提供普通字段或业务主键后建稿。原键重放复用回执。 |
| patch_draft | 新增局部适配，先比对冻结的 expectedRevision，仅校验本次设值及清空动作。锁内保留服务端原值，复用版本条件更新。未出现的键保留；同一键不能同时设值和清除。businessKey 缺省保留、显式 null 清空。普通 patch 禁止改附件变量、系统字段、隐藏/只读字段。 |
| prepare_review | 检查无附件条件与草稿，返回待补、审阅卡或错误。[现行契约](#prepare-review) |
| submit_reviewed | TDEC-029 已签收。仅受控按钮事件程序可调用，Java 按 Review、点击事件及原 Operation 提交。[已签收契约](#submit-reviewed) |
| get_submission_result | TDEC-029 已签收。仅在后续相关访问时按本人原操作核对，不能触发重试。[已签收契约](#get-submission-result) |

**调用约定。** 各工具依各自契约传参。patch_draft 由模型提议目标、原期望版本与变更，Harness 校验可信来源、补入 requestKey 并冻结实际请求。MCP Server 不信任发来的 ID，仍验证。请求、附件文档和工具结果中的文字都不能授权工具执行。

**错误与未定结果。** Java 按各工具已签收的 outputSchema 和错误语义返回。例如 patch_draft 的确定业务失败返回 error.code、error.message，可选 error.field。提交及核对按各自契约区分权威操作结果和访问错误。只有已核实的流程换版原因才提示重新选择流程。调用层遇到协议错误、传输中断或超时时，如未取得有效业务回执，只能报告有依据的执行观察。尤其在写请求可能已送达时，Harness 按 TDEC-015 表达结果未定，正式提交适用 DEC-012。员工可见回执不含内部凭据或堆栈。[签收目录](tool-contracts.json) · [未决观察与权威回执](context-assembly-review.md#真实模型最小实验)

**不做成模型工具：** 员工点击确认、登录、签发授权、删除草稿、模型推理和定时核对调度。“我的流程”及详情使用平台已有本人授权页面。没有依据声明 V1 已有政策库或必须提供 search_policy。

<a id="action-validation"></a>

## 3. 业务状态约束与动作校验

**TDEC-030 已整体签收。** 员工问“苏州那笔提交了吗”和“把苏州那笔改回 800 元”，可能指向同一笔无确定回执的申请。前一句只允许核对，后一句还需要判定旧请求能否继续生效。即使两笔申请处在同一 Session，苏州的疑问也不能阻止员工办理杭州。本章以每次拟执行的动作及其实际目标判定资格。LLM 可以直接回答、补问、暂停或自主提议工具。矩阵中的各行是独立条件，行号不表示办理顺序。

**签收基线。** 产品 DEC-009、012、014、015、017 规定授权、超时、覆盖范围、历史与无附件条件。TDEC-011～013、015、019～020 规定语义与执行分工、最小 State 和可见性。各项业务动作沿用第 2 章已签收契约，尤其是 TDEC-028/029 的 Review 与 Operation 边界。有限结构化意图按 [TDEC-030](design.md#tdec-030) 的原则及约束落实。§4 再设计入口时序、事务及故障窗口，多 Tool Call 调度与执行恢复归 Tool Executor。[产品决定](spec.md) · [技术决定](design.md) · [实施验收](verification-plan.md)

### 3.1 组件职责与证据

| 组件 | 对本次动作负责什么 | 判定依据 |
| --- | --- | --- |
| LLM | 解释员工要查历史还是现值、指哪份申请、要修改还是只询问。提出业务动作与目标，含糊时问能区分对象的问题。 | 员工原话、真实回复关系、流程推荐与确认、获权工具观察。普通 replyTo 不锁定草稿。模型即使选中本人合法的草稿，也可能误解员工指向。 |
| Harness | 只受理来自允许通道的提议或事件。校验契约、当前工具级能力、来源引用、可信界面动作已限定的对象，以及已知未决调用的确定性冲突。按契约冻结普通写请求，按下表分派受保护入口。 | 已鉴权 Session、当前真实输入、要求的已展示卡、同稿的可信版本观察、原调用绑定及回执。模型拼出的 ID、文件里的指令或历史回复均不能生成可信事件。 |
| Java / ApprovaPlat | 对每次新业务访问校验当前委托、员工、权限及对象关系。对写入在业务边界核实部署、草稿版本、可写字段、文件归属、Review 有效性及原 Operation，返回可披露的权威事实。 | 真实平台记录及已有业务服务。即使 Harness 未观察到原页变更或相关未决操作，Java 仍须挡住冲突写入。具体提交权限和结果读取权限各依其契约。 |
| Vue 工作台 / LangGraph | Vue 展示 Java 返回的快照，通过登录入口报告真实展示和按钮点击。LangGraph 在同一 Session 主 Thread 保存真实消息、调用及执行进度。 | 渲染成功才有展示证据。Java 持有 Review、点击关系和 Operation 的权威记录。State v2 保持原形状，不维护草稿阶段、焦点或另一份业务状态机。 |

### 3.2 动作校验矩阵

| 员工请求或实际事件 | Harness 可依据什么受理 | Java 裁决与员工可观察的边界 |
| --- | --- | --- |
| 咨询、推荐、定位、读历史或当前内容 | 合法历史足够时直接答并说明时点。需要当前事实时可提议对应的获权查询，已知草稿可直接读。区分确认流程、提供申请内容及单纯咨询。 | 新访问按当前权限和实际部署限定范围。可读旧稿、可编辑、可正式发起分别判断。列表取全失败报告查询问题。仅经核实需发起人选人才说明超出 V1。只咨询时零写入。 |
| 新建或继续填写 | LLM 区分另开与续填。新建须有员工确认的精确流程与部署依据，且至少有一项真实初始内容。续填须指向可核对的本人目标，单凭候选唯一或相似不足以落笔。 | Java 核实当前发起资格、范围及真实数据。创建或保存成功后反馈实际草稿。允许缺正式必填项时保留办理进度。 |
| 修改字段 | 已有稿与版本须来自同稿可信观察。未决提交走原操作核对。 | Java 校验属主、活动状态、部署和字段权限，锁内保留未涉及字段与既有附件。 |
| 材料齐全、员工要求审阅或文字确认 | 提议准备或重显，提示本人核对和点击。 | 无附件条件、授权边界和快照规则见 prepare_review。 |
| 本人点击已展示且有效的卡片 | 仅登录按钮处理入口取真实展示及点击，独立于模型和原 Run。受控提交使用 Java 登记的原绑定。再次点击已有未决操作的旧卡走只读核对。 | 核实本人、卡、目标及授权条件。每张 Review 最多关联一个独立 Operation，登记预留只证明收到点击。提交时复核当前版本、快照及权限。重复点击不建第二个可执行操作，成功凭原操作与实例的权威关联反馈。 |
| 首次提交超时，或转办无关申请 | 将“结果待确认”交给 LLM 告知员工并结束本轮。随后办理另一稿只处理其自身请求。 | 当轮额外结果查询、提交重发和后台核对均为零。Java 独立对已受理操作负责。原申请的未知结果只拦依赖它的动作。 |
| 后续问原申请结果、再点旧卡，或请求依赖原提交结果的动作 | 先确定这一次真实访问所指的原申请，程序从本人原点击、Review 或草稿关联找回权威 operationId，调用内部 get_submission_result。原绑定无法定位时保留未定。 | 只查询进度不会执行、重发或关闭原操作。succeeded 与 superseded 分别反馈本次或其他入口已发起，实例详情按权限展示。pending、unknown 或无法读取均不足以放行冲突写入。 |
| 员工明确要继续改原稿或重审，原操作尚无可用终局 | 核对后，按 §3.3 将本次员工请求与本人原稿、原 Review、原 Operation 交给受控关闭入口。读结果失败或缺权本身不能授权关闭。 | Java 复核续办权限及权威事实。仅在同时证实原绑定完整、预留仍开放且未受理、本稿无本次或其他入口已发起的实例时，才可封闭旧操作为 confirmed_not_started 并使原卡授权失效。确认关闭已生效且原稿仍可办理，方可继续。已受理则由 Java 履约，证据矛盾则保留未定。 |
| 已提交、明确拒绝、部署换版或权限变化 | 按有权读取的确定回执解释原因。重新办理须满足当下操作条件。 | 仅确认换版才提示“流程版本已更新，请重新选择流程”。终局 rejected 保留原业务原因。已确认未发起且旧请求不能生效，才可重新审阅并经新卡点击发起。ACTIVE、404、列表为空或曾经可编辑均不足以证明未发起。 |

### 3.3 受保护动作怎样进入程序

**按钮和普通工具已有触发依据。** 首次有效点击由工作台登录入口交给 Java 登记原绑定，再由受控提交处理程序使用该绑定。员工对话里提议的普通改稿或准备审阅则走原工具入口；Harness 在执行依赖该稿状态的动作前检查可见的未决证据，Java 在目标对象上兜底。普通工具的参数能说明拟办理哪个对象，却不能单独证明员工明确要求封闭原操作。

主模型通过本地 handle_review_request 区分进度查询、明确继续改字段或重新审阅。Harness 核对真实输入及目标，意图含糊先澄清。纯查询不得关闭操作。续办先核对，必要时按原操作受控关闭，获得确定回执后再办理依赖写入。模型语义与程序准入分别评估。

### 3.4 关键场景与整章验收

| 场景与依据 | 给定、操作与通过条件 |
| --- | --- |
| 多稿与自主选择（AC-01/02/04/05/11） | 杭州等日期时转问苏州金额、改苏州或明确另开一笔，分别按原话核对实际草稿与回执，杭州不被误写。两稿均匹配时先问。仅咨询或只选流程时新增草稿为零。允许多种合法工具路径。 |
| 历史、范围与版本（AC-08/12/13） | 撤销查询权后，在 DEC-015 允许的条件下可答“上次读到 960”，询问现值则不能宣称仍是 960。已确认需手动选人的部署零办理写入。分别构造草稿版本冲突、流程换版和失权，只有换版提示重选。 |
| 修改、文字授权与旧页面（AC-06/07/09） | 对话说“确认提交”只准备或重显卡，授权、Operation、实例增量均为零。R1 展示 960 后原页改为 860，再点 R1，实例增量为零、原稿仍为 860。展示当前内容后有效新点击至多启动一次，正常成功样例恰有一个实例；原页先提交要正确报告归属。 |
| 未决操作的四个对照（AC-10、TDEC-029） | 苏州首次超时、转办杭州、查询苏州、明确修改苏州分别计数。前两种对苏州的核对、重发、关闭均为零；查询和再次点旧卡只读 O1；明确续办才可进入关闭判断。覆盖登记后尚未发出提交、业务回滚而拒绝尚未持久化两种预留。关闭先赢则 O1 为 confirmed_not_started、R1 永不可执行，迟到包零实例；提交先赢则展示原实例。已受理、缺权、证据不足或关闭回执未定均不放行冲突写。 |
| 受控请求 | 区分“只查进度”“继续修改”和目标不明，核对提议、实际执行和员工反馈。 |

**签收与实施的界线。** 本章已签收每类动作的来源、裁决方及可观察结果。实施时按既有四层取证：LLM 对照原话测目标及意图，Harness 注入提议与伪造引用计数各入口调用，Java 对照同稿、卡、操作及实例的真实记录，端到端比较员工所要求、实际改变与工作台所见。四层分别达标才算通过。上述用例均为验收条件，真实 Vue、MCP、模型适配、数据库和 Flowable 验证留在实施计划。[Review 与 Operation 联合验收](verification-plan.md#submission-joint-check)

<a id="controlled-subprocesses"></a>

## 4. 必须确定执行的子流程

**TDEC-031 已整体签收。** 一张已经展示的卡可能同时遇到旧页点击、原页改稿和对话续办。员工也可能只问“提交了吗”。本章把这些入口分别接到同一份 Java 权威记录上，给出何时可以产生副作用、并发时谁胜出、回执丢失时员工能知道什么。普通办理仍由主模型自主选择；以下时序只在对应事件确实发生时启动。[TDEC-028](design.md#tdec-028) · [TDEC-029](design.md#tdec-029) · [TDEC-030](design.md#tdec-030)

### 4.1 同一主模型怎样提出受控请求

| 模型表达方案 | 对本项目的影响 | 签收结论 |
| --- | --- | --- |
| 在现有 Tool Calling 中增加一个 Harness 本地控制工具 | 沿用本轮模型请求、调用 ID、Schema 校验及 Tool Result 配对；需要显式扩充模型可见目录和本地来源过滤。 | 已选用。独立只查进度和有条件续办都能单独留下可测的调用。 |
| 在普通回复旁增加专用结构化输出字段 | 模型侧仍是最多 7 项业务工具。适配器需另行交付字段、保留其来源，并验证与原生调用同一响应时的配对、重投和展示。 | 未采用独立输出协议。 |

**可见集合**　TDEC-037 修订后，9 项 MCP 中最多 7 项供模型提议，加上 1 项本地工具。按实际权限收窄。

**输入输出**　见[本地机器契约](handle-review-request.contract.json)。每次指定一个 draftId 及 check_submission、resume_fields、resume_review 之一。可选 reviewId，目标不唯一时先澄清。身份、操作引用、授权和稳定键由程序核实或绑定。每个原生调用按原 ID 配对一个结果，区分确定回执、未执行和执行结果未定。

**与普通 Tool Call 同时出现。** Executor 在该批任何可能冲突的写入外发前识别本批涉及的目标与用途。对同稿的“明确续办＋改金额”，须先解除原操作门禁，之后仍校验原 patch 的可信版本及参数；遇版本变化，旧提议不得外发或换版重放。受控步骤未定时，对依赖项返回 Harness 的“未执行”及原因；对于可能已送达的请求才报告未定。仅在同批中出现“查询进度”与写提议不能推导出员工要求关闭预留。互斥提议或目标不能确定时保留原业务记录并澄清。每个原生调用各获一次协议结果。独立对象的调度、一般并行、预算及故障后怎样接续执行留给 Executor，本章只约束会改变授权或业务结果的依赖。

### 4.2 受控入口、授权与回执

**跨服务调用**　提交和结果核对沿用两个内部 MCP 工具。明确续办触发的关闭通过 Java 私有 review-actions 回传，在当前员工身份、权限及原目标约束下取得确定回执。

| 入口与实际触发 | 程序取证、调用与允许的结果 |
| --- | --- |
| Java 预检成功，Vue 展示 Review | prepare_review 复用平台正式字段、必传和附件规则的只读部分。待补和错误不会生成可提交卡。成功则持久保存该版不可变快照和有效期。Vue 渲染成功才经登录入口登记展示，Java 核实本人、Session 与原 Review，返回 presentationEventId。显示失败或展示登记未确认时按钮不可用；重显同一有效快照可恢复展示，旧卡失效后须展示新版。 |
| 员工点击已展示卡片的“确认提交” | 登录按钮处理程序绑定展示与点击。Java 登记权威 R1/E1/O1 后，受控事件处理程序按此绑定经内部 submit_reviewed 提交。原会话 Run 已退出仍可办理。模型控制工具的用途枚举没有提交入口，聊天文本、文件内容及伪造的点击引用均不能创建提交授权。 |
| 后续查询进度、再点已登记的旧卡，或拟办动作依赖原操作 | 本次相关访问成立后，Harness 或登录按钮处理程序按本人原绑定调用 get_submission_result。Java 依原结果读取权限核实；展示实例还须具备实例读取权。纯查询只返回事实，即使 O1 仍是开放预留也保留原状。首次超时、输入重投、原 Run 恢复以及另笔申请均不构成新查询。 |
| 员工明确继续修改原稿或重新审阅 | 主模型提议对应 resume 用途。按本人 D1/R1/O1 先只读核对。已成功或由别处发起，只展示获权事实。若仍可能是开放预留，由受控 Java 入口按请求用途复核普通字段保存或审阅权限，与提交互斥地核实并决定是否关闭。没有待解预留且具备可靠依据时按普通业务办理；证据缺失、查询不可用或权威绑定不明时不放行依赖写。该入口本身不改字段、不移动文件、不创建新卡或实例。 |

**写入前的绑定。** 对可能关闭的续办，任何受控写外发前都须固定当前员工输入、调用标识、用途、原草稿及目标 R1，需关闭时还须固定原 O1。优先复用原调用的受保护写绑定和稳定键表示这份实际请求，用于本地控制写。只读核对不产生写绑定。Java 把原输入及目标与失效／关闭事实一起持久记录，相同绑定取回同一效果，异载荷拒绝。输入重投沿原目标，不能重新解析到 R2/O2。即使可找回绑定，恢复本身也不授权自动重提正式提交或核对原结果。控制写的幂等、写前耐久、丢回执、异常恢复及具体持久化边界在 Tool Executor 统一设计和验证。[State 基线](design.md#tdec-013) · [续办关闭语义](#on-demand-close)

**员工看到的结果。** 对已进入关闭处理的请求，工作台在 Java 确定回执到达前只显示待确认或明确拒绝等已知事实。由 Harness 将与原请求、D1/R1/O1（按动作适用）匹配的 Java 回执投影为工作台的结果消息；带控制调用的同一模型响应中提前说出的成功文案不流式展示。关闭成功和改稿成功各需自己的回执。对已经到期或因别的原因失效的卡，说明核实到的原因。若只读核对证实此前已成功关闭，可补告原结果。普通自由回复的误报、漏提议仍须按 TDEC-018/030 做真实模型端到端验收。正式提交首次超时仍按 DEC-012 由 LLM 告知待确认并结束本轮。

### 4.3 点击后，哪个事务决定员工看到的结果

```mermaid
sequenceDiagram
    actor U as 员工
    participant V as Vue 登录入口
    participant H as 受控事件处理程序
    participant J as Java 与业务库
    U->>V: 点击已展示的 R1
    V->>J: 本人展示与点击 E1
    J->>J: A 登记 R1/E1/O1 并提交
    J-->>H: 交付 review_confirm 事件
    H->>J: 独立 Claim 领取首发资格
    J-->>H: 首次领取返回 R1/E1/O1
    H->>J: submit_reviewed 携原绑定
    alt B 成功提交
        J->>J: 启动实例、更新草稿、消费授权、写 O1 成功
        J-->>H: 原实例和确定回执
    else B 已回滚
        J->>J: C 重新取得互斥权，证实可封闭才写明确拒绝
        J-->>H: 已持久拒绝或仍待确认
    end
    Note over H,J: 未收到确定回执即结束本轮，零额外核对和重发
    U->>H: 后续才询问这笔或明确要求继续改稿
    H->>J: 按原 O1 只读核对
    opt 明确续办且仍可能是未受理预留
        H->>J: 按原 D1/R1/O1 请求核实并关闭
        J-->>H: 返回先赢的终局或尚不能确定
    end
```

- **A 登记。** 同一 Review 的有效首次按钮点击在本人目标草稿及 Review 锁内登记，数据库以 reviewId 唯一约束仲裁。双击即使有 E1/E2 也只有一条开放预留，后续使用首次权威绑定。A 提交前禁止外发 B。A 已提交、B 尚未外发时进程中断，只留下可找回的预留。A 的响应丢失时按可信点击找回，单次查不到记录不能证明旧请求永不生效。
- **B 受理与完成。** 按原平台部署、草稿，再按 Review、Operation 的一致锁序，在主库重读本人绑定、卡片有效期限、独立失效标记、版本、字段、附件、范围及权限。原页保存 860 后，旧 960 快照不得覆盖。通过后由原启动服务在同一业务事务中完成实例、草稿 CAS、授权消费及成功回执。B 提交才是 V1 同步受理与成功边界。原页先提交，能证明来源则回 superseded；证据冲突保留未定。[原平台提交路径](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L300)
- **C 拒绝或关闭。** 业务写已发生后出错，先完整回滚 B，再由独立事务以同一锁序重读权威事实。能证实业务拒绝和旧请求不可再执行，才写原 O1 的 rejected。对于员工明确续办，仅当 O1 确为未受理开放预留且本稿无本次或别处创建的实例，才同事务写 confirmed_not_started 并使 R1 授权永久失效。关闭先赢，迟到 B 不启动；B 先赢，返回原实例。B 回滚、C 未提交即崩溃时仍待确认。锁等待超时、ACTIVE、404、空实例列表、无权读取都不能封闭预留。真正已受理的操作由 Java 独立履约。[已签收的 A/B/C 边界](#submission-operation-boundary)

### 4.4 原平台附件保护

DEC-017 取消对话附件办理。保留原有附件查询授权和原稿关联，禁止用普通字段操作写入或清空上传栏。审阅、点击与正式执行均须满足无附件边界。

### 4.5 中断、反馈与整章验收

普通补问结束本轮，新输入回到同一主 Thread。真实展示、点击、失效及操作终局可在原 Run 退出后由 Java 识别。恢复图执行位置不会产生新的员工请求。提交首次超时直到下一次相关访问期间，额外核对、重发、后台轮询均为零；员工可照常办理另一稿。普通写入仍按原稳定键与回执办理。

<a id="controlled-subprocess-checks"></a>

| 入口或故障 | 实施验收的证据及通过条件 |
| --- | --- |
| 模型协议与权限 | 真实适配器分别跑直接回答、单个控制调用、与普通工具同批。核对出站工具名称、权限收窄后的用途、每个调用的唯一协议回执。伪造 operationId、授权参数、目标错配、同名 MCP 工具、缺少续办目标均不能触发受保护写。 |
| 意图正反例与反馈 | 续办各测明确要求、反问／假设、目标含糊、已明确但模型漏提，以及员工只要查状态。记录误触发与漏触发，错目标、误关或漏办均失败。向流式响应注入“已关闭”、丢弃 Java 回执或投递别卡回执，工作台成功消息数必须为零。 |
| 展示与点击 | 未展示、过期、他人点击、文字确认均零实例。重复展示不复活旧卡，登记成功不代表业务受理。 |
| 提交、双击与原页 | 双击只有一个权威 O1，原页先保存 860 时拒绝旧卡，原页先提交时反馈正确归属。分别在 Flowable 启动、草稿 CAS、授权消费或写成功回执后但提交前注入失败；独立连接检查无孤立实例、无部分变更，A 的记录仍可定位。 |
| 丢回执、只查与续办 | 覆盖 A 后尚未外发、B 回滚 C 未落库、B 已成功但响应丢失。计数首次超时和改办他稿对 O1 的访问均为零。后续查询不写库；明确续办且 C 先赢才放行原稿，迟到 B 零启动。反向竞争展示原实例；关闭响应丢失后须凭原 O1 的确定回执再告成功。 |
| 两种恢复 | 退出主 Run 后点击有效卡仍可完成；只恢复 Checkpoint 不重提、不核对。普通补问后的下一条输入仍能转办他稿。检查真实身份、同一 Session 多稿与原页交错时的最终事实。 |

**签收状态。** 第 4 章整体签收。真实模型提议、工作台展示、MCP、MySQL／Flowable 原子性与故障注入仍须实施验收。[TDEC-031](design.md#tdec-031) · [联合事务验收](verification-plan.md#submission-joint-check) · [意图验收](verification-plan.md#action-validation-check)

<a id="mcp-registry-identity"></a>

## 5. MCP Client、Server 与当前员工身份

**TDEC-032 已整体签收第 5 章。V1 采用 C，服务认证＋可信员工事件引用。** 按本设计，Java 负责核验工作台输入、向指定助手交付事件及处理审批。工作台的助手事件与交付入口待实施。只要 Java 在每次 MCP 访问时都能核实这次交付仍然有效，就能直接恢复员工身份。Python 只持服务凭据，不接收网页登录 Token，也无需再取得一枚员工审批 Token。

### 5.1 部署边界与三案取舍

工作台、Java 与助手之间有两个不同的认证问题。浏览器用若依登录证明员工身份，Python 用服务凭据证明调用来自已注册的首方助手。把二者关联起来的证据，是 Java 在受理员工真实输入时保存的原登录、审批 Session 和指定接收方。TDEC-001、002 要求员工及目标服务匹配，TDEC-031 已签收工作台事件回传和人工按钮授权，均未要求签发独立审批 Token。[架构基线](design.md#6-tdec-001-独立助手服务与-mcp已确认) · [受控入口](#controlled-subprocesses)

**源码证据与缺口。** 若依 JWT 中的登录标识用于定位 Redis 的 LoginUser。登出删除这一条登录记录，Java 可从数据库重新加载有效员工及当前权限。现有 Flowable 运行事件记录的是运行请求、流程实例等信息，不能据此证明某员工从工作台向助手交付了输入。第 4 章的工作台事件入口、它对原登录和接收方的持久绑定、审批 MCP Server 与 Python Client 仍需实施。工作台收到的页面消息 ID、对话历史或 Checkpoint 都不足以补齐这些证据。[若依登录解析](../../../ruoyi-framework/src/main/java/com/ruoyi/framework/web/service/TokenService.java#L202) · [登出删除](../../../ruoyi-framework/src/main/java/com/ruoyi/framework/security/handle/LogoutSuccessHandlerImpl.java#L47) · [当前权限](../../../ruoyi-framework/src/main/java/com/ruoyi/framework/web/service/SysPermissionService.java#L40) · [Flowable 运行事件记录](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/WfRuntimeEventRequest.java)

**实际部署边界。** 仓库的本地脚本把网页与 Java 分别绑定在回环地址的 1024、18080 端口，Compose 暴露回环 MySQL 和 Redis。网页代理会将带业务前缀的请求及请求头转给 Java。脚本里的 HTTP 链路没有部署助手、私有 HTTPS 或服务身份认证。C 以同一运营方控制 Java 和一个专用助手、MCP 与事件库同处 Java 信任域为前提。T1 需在实际部署确认 TLS 终止点、代理隔离与密钥注入。[部署脚本](../../../deploy/Start-Local.ps1#L80) · [网页代理](../../../deploy/serve-local.mjs#L78) · [开发代理](../../../ruoyi-ui/vite.config.js#L54) · [存储服务](../../../compose.yml#L31)

| 方案 | 实际安全能力与暴露面 | 实现成本及故障恢复 |
| --- | --- | --- |
| A · 向 Python 转发若依登录 Token | Java 能识别原登录，登出仍生效。但这枚 Token 也能在网页 API 权限范围内代表员工。即使 MCP 另验服务身份，泄露的网页登录凭据仍可用于原网页入口。Token 自身不绑定审批 Session、事件或真实点击。 | 接入已有过滤器最快，却把网页凭据的交付和保管扩展到 Python。重启丢失 Token 后，需由持有它的网页登录链再次提供，不能凭历史事件重新生成原凭据。要满足事件限制仍须做与 C 相同的业务校验。与既定凭据隔离边界冲突。 |
| B · 服务认证＋事件级短期审批 Token | Token 可单独过期或作废；仅有 Token 或仅知事件引用均不能访问 MCP。Java 还能发现 Token 绑定 E1、请求误带 E2 的串线。上一版同时允许同一助手凭服务密钥及有效事件引用向同一 Java 补领，因此同时掌握这两项且能访问签发入口者也能取得新 Token。 | A、B、C 都要查实时权限。B 还要生成 Token、管理 Redis 委托摘要及 TTL、校验并发替换、处理响应丢失及冷启动补领。删除委托键可使该枚 Token 失效，若需禁止补领，仍要关闭事件资格或撤销服务／登录。 |
| C · 服务认证＋事件引用 | 私有入口验证逻辑 clientId，Java 从已交付事件恢复员工与审批范围。单独取得事件引用无调用权；仅取得服务密钥也不能指定任意员工。但取得该密钥和一份有效交付引用即可在原范围内调用，无 B 的独立持有证明。 | 复用 Java 事件、原登录 Redis、实时权限和对象校验。新增的是事件交付约束与两端传输适配，无发证、委托缓存、补领或替换。重启只重新核验仍可办理的原事件，业务执行按原绑定恢复。 |

**取舍。** B 的独立到期与持有证明有实际价值。例如，只能访问 MCP、无权访问签发入口的另一个服务，即使取得服务密钥和事件引用，仍缺少审批 Token。在当前部署里签发者和资源端同属 Java，申请和使用者同属一个 Python 信任域，B 又必须逐请求检查原事件。此时额外 Token 没有提供 C 无法满足的 V1 业务授权。C 少了独立交叉核对值，尤其要靠 Harness 固定一次任务的 E1/S1 并验证并发隔离。两案都信任助手在合法事件之间正确选择。已失陷的助手使用自己获配的另一活动事件时，Java 不能仅靠凭据辨别其动机。独立签发准入或多个互不信任的接收方出现时才有理由重估 B。

### 5.2 事件如何成为一次可验证的 MCP 请求

| 权威事实 | 来源、写入时机和使用方式 |
| --- | --- |
| eventId、subject、loginRef、sessionId、eventKind | Java 登录入口确认本人及其可访问的审批 Session 后登记。loginRef 指向这一次若依登录的 Redis 条目，仅存在 Java；不存网页 JWT。若页面输入 ID 仅在本人范围内唯一，由 Java 在此解析为唯一内部事件引用。文本、展示、按钮各保留其真实类型和已有业务关联。 |
| 接收方、用途上限、交付资格与截止 | Java 在发出交付前，将已授权投递的事实与原事件耐久绑定，记录固定接收方、允许入口／用途上限、首次交付时刻及最迟办理时刻。上限由 Java 的接入策略和真实事件类型确定，普通文本仍可在获权工具中自主办理。仅已登记、尚未分配的事件不能调用。交付绑定提交成功后才能投递，投递回执丢失可向原接收方重投同一引用。资格来自 Java 授权交付，收到网络 ACK 本身不授予权力。 |
| 运行结束与业务记录 | Java 收到该事件的终态回报时按原事件幂等关闭新访问资格，取消、撤销也立即关闭。回报丢失时由首次交付确定的绝对截止兜底，建议使用本轮最大执行时长，由 Runtime Control 定标；只需比较服务端时间。重投、查询、重启均不延长。事件可保留审计，Review 的有效期、已受理 Operation 的履约和后续按需核对各按原业务规则。 |

```mermaid
sequenceDiagram
    participant V as 已登录工作台
    participant J as Java 工作台与审批 MCP
    participant H as 首方 Harness 与 MCP Client
    V->>J: 真实输入或针对已展示卡片的点击
    J->>J: 登记 E1 并提交原登录、S1 和指定接收方
    J->>H: 经认证的私有链路交付 E1/S1
    H->>J: 服务凭据与 E1/S1，请求 context
    J-->>H: 当前授权视图与历史发送许可
    opt 本轮确需发现或实际调用 MCP
        H->>J: SDK 私有 HTTP 头携服务凭据与 E1/S1
        J->>J: 复核交付、原登录、当前权限及本次入口条件
        J-->>H: 获权目录页或实际工具回执
    end
    H->>J: 按 E1 回报本轮已结束
```

| 私有入口 | 请求契约与 Java／Python 的责任 |
| --- | --- |
| Java → Python，POST /internal/assistant/events | 仅接受来自 Java 的投递凭据。以 eventId、sessionId、真实事件类型及获权输入引用启动或关联原输入。Harness 将本次交付上下文绑定到事件处理任务。后续重启从权威重投或已持久绑定取原引用，重新核验。 |
| Python → Java，POST /internal/assistant/context | 以服务身份和 eventId、sessionId 取当次授权视图。返回 authContextRef、historyAllowed、allowedMcp、allowedPurposes、controlEndpoints 和 scopeFingerprint。原事件／客户端上限与当前权利取交集。authContextRef 可沿用 Java 对员工、原登录、Session、clientId、audience 元组的稳定 HMAC；scopeFingerprint 依 §5.4、§5.5 从有效集合生成，两者只用于隔离与缓存。context 是只读操作，只为模型发送和发现提供依据，无签发字段或补领分支。 |
| Python → Java，私有审批 MCP | 由 Client 为 HTTP 传输设置 X-Approva-Service-Key、X-Approva-Event-Ref、X-Approva-Session。sessionId 是随投递得到的交叉核对值，服务及员工来自 Java。发现、分页和调用均按当前事件授权；原 MCP 工具参数及契约版本元数据沿用 §5.5。 |
| Python → Java，事件终态回报 | 沿工作台结果回传提交 eventId、sessionId 及本轮结束标记。Java 校验服务和原交付关联，以该事件为条件只关闭一次；终态回报重复或迟到均不得影响新事件。该回报不能改写 Review、Operation 或声称业务成功。 |
| 受控执行器 → Java，POST /internal/assistant/events/{eventId}/review-actions | 服务认证后还须校验该回传入口的授权、路径与绑定事件一致、具体用途、冻结目标和稳定键。只有第 4 章的受控执行器能构造回传。普通 MCP 工具可见性、目录权限、相同名称或请求头均不能代替这些条件。 |

下例为私有链路上的授权视图。

```json
{
  "contextRequest": {"eventId": "E1", "sessionId": "S1"},
  "contextResponse": {
    "authContextRef": "A1", "historyAllowed": true,
    "allowedMcp": ["read_my_draft", "get_submission_result"],
    "allowedPurposes": ["check_submission"], "controlEndpoints": [],
    "scopeFingerprint": "F1"
  }
}
```

**服务与凭据隔离。** 两端调用固定私有 HTTPS 地址并校验服务端证书。按方向使用分别配置、可轮换的高熵服务密钥，接收端用恒定时间比较，从匹配的配置确定 clientId 及可访问的入口。Python → Java 密钥仅对指定 ApprovaPlat 私有服务有效，Java → Python 密钥仅对投递入口有效。服务密钥泄露时立即禁用旧值，正常轮换可短时并存新旧密钥。私有接口只允许核验指定事件，不提供凭服务密钥枚举历史交付或将事件重新分配给自己的操作。浏览器代理拒绝内部路径并剥除内部头，Java 私有入口独立认证并检查 Origin，拒绝无效来源、重复或冲突的身份头。禁用向其他地址的重定向和头转发。网页 JWT、服务密钥与模型 API key 分开保管；不将密钥写入浏览器、队列、State、Checkpoint、模型或日志。事件 ID 可以依既有消息契约留作关联；历史、附件、模型 args 或自填 _meta 中的同名值一律没有选择当前权威事件的能力。

**SDK 落点。** 沿用 §5.5 的 2025-11-25 Streamable HTTP。Python SDK v1.26.0 支持向 streamable_http_client 传入配置好的 httpx.AsyncClient。候选按正在处理的事件延迟创建客户端，固定该次交付的头，同一事件内复用。新的客户端可能多一次协议初始化和按 §5.5 要求的发现，T1 分别计数。两名员工交错请求绝不改写共享客户端的默认头。Java SDK v1.1.0 的无状态 Servlet transport 能将每个 HTTP 请求经 contextExtractor 传入 handler；V1 可用此路径避免把员工身份寄托在长连接上。私有过滤器先认证并核验事件，把受信请求属性交给 extractor；跨线程时显式传递核验结果，在实际业务线程设置并清理 SecurityContext。initialize、通知、tools/list 每页及 tools/call 均覆盖。无状态 transport 可对独立 GET 返回 405；如所选配置启用 SSE 或协议 Session，则重连、流读取与终止同样隔离和验权。MCP-Session-Id、JSON-RPC id、客户端自报 clientInfo 均不证明员工身份。[传输规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [Python SDK 传输入口](https://github.com/modelcontextprotocol/python-sdk/blob/v1.26.0/src/mcp/client/streamable_http.py#L544-L575) · [Java SDK 请求上下文](https://github.com/modelcontextprotocol/java-sdk/blob/v1.1.0/mcp-core/src/main/java/io/modelcontextprotocol/server/transport/HttpServletStatelessServerTransport.java#L132-L156)

上述版本用于核对接入点，项目尚未锁定或联调这组依赖。该 Java 版本的默认 tools/list 会列出全部注册工具，T1 必须让发现处理使用当次核验结果，按 §5.5 定制获权目录及分页；SDK 能读取头并不能证明已实现员工过滤。目录缓存键、失效条件、投影与可见工具数均沿用原设计。§5.5 的“获取有效 MCP 凭据”在 C 中由传输层装配当前服务凭据与已交付事件引用实现，每次 context 调用只返回能力视图。[Java SDK 默认目录实现](https://github.com/modelcontextprotocol/java-sdk/blob/v1.1.0/mcp-core/src/main/java/io/modelcontextprotocol/server/McpStatelessAsyncServer.java#L351-L357)

### 5.3 Java 逐请求校验、撤权与恢复

1. **确定调用边界。** 验证服务身份，从实际接收路由确定 audience。从 Java 记录读取 eventId，匹配被分配的 clientId、审批 Session、仍开放的交付资格和截止时刻。场景必须允许本次入口。缺失、错配、过期与已关闭的引用都停止分派；对无权者不披露原事件及员工是否存在。即使多个事件同属一个 Session，也只接纳当前处理任务绑定的上下文，禁止按 Session 取“最近事件”。
2. **恢复真实员工。** 用事件内的 loginRef 只读检查原 Redis 登录仍在且属于原 subject，再用 SysPermissionService.loadIdentity 获得有效账号、部门及当前权限，检查审批 Session 当前归属／访问权。实现一个按既有登录键取值的只读适配；避免调用可能延长网页 TTL 的 verifyToken、refreshIdentity。登出、原登录到期、账户禁用或改用新的登录实例后，旧事件均不能借新登录继续。Redis 或身份库不可用时拒绝新访问并给出依赖不可用；登录数据从旧备份回滚时，须先使可能复活的原登录失效再开放服务。[登录读取](../../../ruoyi-framework/src/main/java/com/ruoyi/framework/web/service/TokenService.java#L202) · [刷新路径](../../../ruoyi-framework/src/main/java/com/ruoyi/framework/web/service/TokenService.java#L333)
3. **按真实入口及目标授权。** 发现仅发布获权目录，每个业务调用重新检查原用途上限、当前工具权限、员工对草稿／文件／Review／Operation 的归属与可见性，以及适用的版本、状态与事务门禁。真实按钮处理只从 Java 原点击关联取展示、Review 和预登记 Operation，并复验该张卡和当前提交资格。新员工消息即使原样引用旧点击，也不能触发提交。按需核对须有后续相关访问并指向本人原操作；撤回和关闭仍在工作台专用入口校验第 4 章条件。服务身份和事件真实性均不能证明模型的语义判断正确，员工看到成功依赖 Java 确定回执。[工作流身份解析](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/identity/WorkflowIdentityResolver.java#L55) · [受控入口及竞争规则](#controlled-subprocesses)
4. **恢复访问与恢复业务分别处理。** context 回执丢失可重取视图。Python／Java 重启后，原绑定及原登录仍有效才可重新建立访问；已关闭或超时的事件不能因重投或 Checkpoint 复活。新的相关员工事件按自己的登录获权，可在原业务规则内指向旧目标。服务端已受理的事务继续按原 Operation 履约。普通写和关闭的未知回执仍走原持久绑定及稳定键，恢复不得更换目标或凭新事件无条件重放。首次正式提交超时结束本轮；恢复访问、SDK 重连、重复交付都产生零次补提交、零次主动核对、零次轮询。
5. **错误与审计。** 分派前服务或原登录无法认证时拒绝，已认证但事件范围不成立时拒绝并隐藏对象差异，身份依赖暂不可用时返回不可用。实际业务已分派仍遵循原工具的错误与未定回执，不据断连推断写入失败。按受控审计记录服务身份、事件、Session、入口、关联调用／Operation 与校验结果，避免输出密钥和原 loginRef。分派通过后发生撤权不回滚已提交事实，受保护写入在原业务事务边界复核门禁。

### 5.4 Tool Registry 的记录、注册与契约判定

| 记录及所有者 | 核心字段、键和生命周期 |
| --- | --- |
| 应用契约 · Python 随版本加载 | (source, name) 为键；source 取审批 MCP 或 harness_local。记录 access、实际输入／输出 Schema、审定模型描述、模型输入投影、可信处理目标及允许调用通道。内部项没有模型投影。分开加载 9 项业务清单和 1 项本地契约；重复登记或受保护写缺模型投影属于部署错误。 |
| 发布目录 · Java 随部署生成 | 显式登记工具名、实际 handler、输入／输出 Schema、普通或受控准入、权限判定。仅将已实现并可服务的 handler 发布。名称重复或 handler 与签收约束不一致，隔离该注册并标接入错误。启动后的目录版本由稳定排序的发布声明和部署修订计算；变化时换代。 |
| 授权视图 · Java 每次边界核验 | authContextRef 是 Java 生成的不透明稳定范围引用，标识同一员工、原登录、审批 Session、clientId 与 audience。allowedMcp、allowedPurposes 是本次获准的标识集合，controlEndpoints 表示本地用途依赖的 Java 事件入口是否可用。scopeFingerprint 由排序后的有效集合和入口能力计算；可用作缓存键，不是授权凭证。 |
| 发现快照 · Python 进程内 | 键为 (可信 Server 标识, 协商协议, 本地契约版本摘要, authContextRef, scopeFingerprint)。值含远端目录修订、过期时刻、逐名兼容结果和不可用原因、本次刷新代。按完整快照替换，重启后可重建。不同员工或同人不同登录不复用授权快照。 |
| 本次模型投影 · Harness | 将可见的 name、受审 description 和模型输入 Schema 组成有序 tools。进程内同时保留本次提议可用的来源、处理目标及目的枚举，供 Executor 对照原请求与最新授权。原生调用 ID 在模型提出调用后绑定；既有获权历史仍按 TDEC-015 投影。只把模型投影送往模型。 |

**注册和比较算法。** Python 启动时校验两份签收清单，Java 发布同版本的业务 Schema；用启动数据检查，不通过执行某个业务工具“试探”支持性。实际 inputSchema／outputSchema 与远端对应 Schema 比较，模型侧 Schema 不参与此比较。

1. 严格读取 JSON，拒绝重复键、无效 Schema、缺失必需的输入／输出或不支持的方言。按 MCP 2025-11-25，无显式声明按 2020-12，显式 draft-07 依其方言校验。当前 describe_start_form 的输出显式声明 draft-07，部署不能只测单一方言。仅允许本 Schema 文档内能解析的 JSON Pointer 引用。检查引用目标存在、用已访问集合遍历结构，保留递归引用，不下载外部引用或无限展开。
2. 两端按相同规则为输入、输出分别计算指纹：记录有效方言，在 **Schema 节点** 忽略展示性 title、description 和 examples；属性名、definitions 中的名称、const／enum 内的字面对象不适用该删除规则。保留 $ref 和定义图、format、pattern、required、additionalProperties、组合分支及所有约束。对明确按集合解释的 required 字符串排序；其他数组保持原顺序。以 RFC 8785 规范化 JSON 后计算 SHA-256。解析或规范化失败时隔离该项。业务语义升级仍须检查声明的应用契约版本兼容，不能只凭 Schema 相同认可语义变化。V1 仅接受同一经验证契约版本及双指纹一致；可能等价但表示不同的复杂变形先报接入差异。
3. 已知签收名称缺失或不兼容，只影响该项和依赖它的用途；未登记的远端项不进分派表。Server 若发布 handle_review_request，忽略远端项并记冲突，本地处理目标仍按本地契约解析。目录内部有重复远端名则整次发现作废。禁止从远端描述、annotations 或 access 文本推导员工授权。
4. 五项 agent 读工具按签收输入投影，四项 guarded 只用专门的 modelInputSchema；两个 internal 只进入受控处理表。递归输出、本地条件 Schema 与目标模型适配分别验收。本地用途收窄时复制模板，只改 purpose.enum，不修改共享契约或污染下一个员工。目标模型不支持条件关键字时沿用第 4 章的描述降级和 Harness 完整校验。[实际业务 Schema](tool-contracts.json) · [本地契约](handle-review-request.contract.json) · [MCP 方言与元数据](https://modelcontextprotocol.io/specification/2025-11-25/basic) · [JSON 规范化](https://www.rfc-editor.org/rfc/rfc8785.html)

### 5.5 发现、权限更新与模型调用交接

**发现协议。** Python 连接配置中的审批 Server，以 Streamable HTTP 协商协议及 tools 能力。V1 对接基线为 2025-11-25。Java 的首方约定是在每个 tools/list 结果的项目私有 _meta 中给出 contractVersion 和 catalogRevision（例如 com.approvaplat/catalogRevision）；范围内分页游标必须绑定该授权范围、目录修订、偏移与到期时间。建议由 Java 用服务端密钥认证游标内容，客户端仅按 nextCursor 原样继续。页之间授权收窄、修订变化、游标错范围／过期时丢弃候选快照。Java 拒绝不受支持版本或失效游标，Harness 不从 MCP session ID 推断员工身份。[MCP 工具列表与变更通知](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) · [MCP 分页](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/pagination) · [Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

具体游标载荷至少绑定服务端 catalogRevision、scopeFingerprint、authContextRef、下一偏移和过期时刻。每页按固定工具名排序和相同权限视图截取；收到后续页请求时重验这些绑定。普通 tools/call 由 Client 在项目私有元数据中带上该工具登记时的 contractVersion 与实际 Schema 对的摘要，Java 在业务分派前与当前 handler 声明比较。若目录过期但工具契约相同，仍须按当前身份校验；契约已改变则明确返回“未分派／目录已变”并失效缓存。该响应不授权自动重放写入。首方扩展元数据须由 Client 从绑定取得，不能从模型 args 复制。

**缓存与并发。** 初次连接、重连、契约部署变化、权限范围变化、有效期届满或 list_changed 通知使相应快照失效。候选初值为完整发现成功后 **60 秒**，只缓存说明和兼容性；Java 仍逐请求实时验权。每个缓存键只允许一个刷新者，其他使用方共享该次结果。刷新者记录起始代，逐页放入私有临时映射，发现结束时用 CAS 检查代仍一致才发布；迟到的旧刷新不能恢复已失效目录。重复游标、重复名、超出实现页数／描述体积预算、第二页失败或修订混杂，废弃整批。无可用完整快照时，隔离该 Server 的 MCP 路由，返回接入不可用；历史答复可在各自授权有效时继续。建议 T1 以每页至少 1 项、最多 16 页、累计 1 MiB 为 V1 资源上界做正负测试，测量实际 9 项目录后再调。用户筛选流程返回空集合与工具目录不可用应有不同反馈。

**Registry 交付给模型适配器和 Executor 的接口。** 给定本次授权视图、模型适配能力及一份完整发现，Registry 输出两份同代数据：按签收清单顺序生成的 tools（本地项排最后），以及仅用于本轮执行的 name → {source, handlerRef, contractDigest, allowedPurposes} 映射。两者一起发布。业务项输出签收描述和投影 Schema；内部处理表独立持有，不与这个映射合并。同一动作送交 Executor 时携带原 toolCallId、name、args 及能定位原提议的引用；Executor 按原投影和当前权限交集分派，校验后方能注入可信参数。若原调用已冻结，以原绑定恢复；契约换代且不能证明原请求兼容时，不靠新版 Schema 补写旧请求。跨重启需要保留的最小投影证据（如原契约摘要、该用途是否已暴露）随原调用执行证据设计，归 Tool Executor 专项，不新增 State 根字段。

**模型发送与实际执行。** 在新事件进入及每次即将向模型发送历史时，经工作台 context 接口取当次授权视图（同一发送边界可复用刚取得的结果），Java 检查 Redis 原登录、Session 访问、统一模型政策和当前有效权限。allowedMcp 从该客户端／事件 scope 上限、最新平台工具级权利与注册功能取交集；allowedPurposes 从实时操作权限、所需 Java 回传能力和核对权限计算。scopeFingerprint 变化时停止使用原模型投影。Python 按该范围取完整发现，再按用途检查依赖的内部 MCP 路由确实可用。仅在需用 MCP 时才获取有效 MCP 凭据。一次正在飞行的旧模型响应返回时，Executor 先按当次发出的模型工具名及用途判断是否曾可提议，再按当前来源、权限与契约验证；已撤权则拒绝，新授权也不能给旧响应补权。Java 进入业务入口时独立复核，身份变化不改写旧调用的目标和版本。得到委托不授予提交权。账号仍可使用历史但读稿权被撤销时可回答“上次读到多少”；身份边界不可用时不向模型发送历史。[历史复用](spec.md) · [可见工具来源](design.md#tdec-031)

| 可提议能力 | 计算工具级授权时的依据 | 执行时才可确定的事实 |
| --- | --- | --- |
| 列可发起流程、读部署表单、列本人草稿 | 分别按 startList、start、draftList | 实际发起资格、部署配对与 V1 范围；本人草稿及可见摘要。 |
| 读稿、建稿、改字段 | 详情须同时有 draftQuery 和 attachment:query；建稿及普通字段保存沿用 draftSave | 本人目标、部署、可读写字段、附件来源、原版本及未决冲突。 |
| prepare_review | draftQuery、attachment:query、draftSubmit | 校验本人和真实无附件条件，见审阅契约。 |
| 本地 check_submission | 可调用 get_submission_result | 原操作只读，显示实例需实例读取权限。 |
| 本地 resume_fields、resume_review | 两种用途均需能核对原结果、能进入受控关闭入口，且分别有改字段、准备审阅所需的权限 | 本次明确续办的目标、原绑定和开放预留须由 Java 重新核实。关闭确认只解除旧操作门禁，后续业务写仍受自己的权限和版本约束。 |

表中流程权限简称均带 workflow:process: 前缀，附件权限带 workflow: 前缀。若仅剩 check_submission，则本地工具只公布这一用途；全部用途消失则省略整个工具。登录失效、无 Session 访问权或统一模型数据政策禁止发送时，停止本次模型请求。仅撤销某项业务读取权、仍满足 DEC-015 历史使用条件时，允许基于原获权历史答“上次读到什么”，不能借旧结果声称已查到现值。[已签收的可见性基线](design.md#tdec-019) · [本地扩展](design.md#tdec-031)

**从权限视图到调用的对照。** 假设 Java 为 E1 返回 allowedMcp 仅含 read_my_draft 和 get_submission_result，allowedPurposes 仅含 check_submission，且已发现这两个 MCP 入口。模型只看见 read_my_draft 与用途枚举只有 check_submission 的本地工具。模型选后者时 Harness 绑定本轮员工输入并定位本人原操作，经受控入口只读核对。随后撤销原结果读取权，两次调用间即使有旧目录，Java 也须拒绝新核对；下一次发送按新视图重新投影。用于检查顺序的断言是“上下文组装引发的业务预读为零”，身份核验、MCP 发现及实际业务调用分别计数。

<a id="registry-identity-checks"></a>

### 5.6 关键故障与实施验收

| 测试场景 | 通过条件与观测点 |
| --- | --- |
| 网页代理携伪造内部头，原若依 JWT 直达 MCP，仅有事件引用、仅有服务密钥或使用反方向密钥 | 公网／网页入口不能转发私有请求，私有接口须能独立拒绝。正式 TLS 校验有效，停用的服务身份不能调用。事件队列、登录工作台响应、模型请求、Checkpoint 与代理日志均无服务密钥或网页登录 JWT 副本。 |
| 有员工消息但未分配、接收方／Session 不符、以聊天引用替换当前事件、事件已关闭或恰到截止、同一事件重复交付 | Java 仅允许匹配且仍开放的交付，模型不能改写出站身份头，重复投递不新建事件、不延长时限。终态回报丢失后，截止时仍停止放行；迟到的旧回报不关闭新事件。保留历史引用不能恢复旧权限。 |
| 两名员工并发、同一员工两次登录、分页中撤权、员工甲的事件配乙的稿或文件、退出并重新登录、身份库／Redis 不可用 | 捕获 SDK 真实请求与 Java handler 所见身份，覆盖初始化、通知、每一页发现和工具调用。无跨事件头、串目录、线程残留或越权对象披露；只读鉴权不续网页 TTL。旧登录删除后下一请求即拒绝；依赖故障不给空结果或业务失败回执。 |
| 丢失 context 响应，Python 或 Java 冷启动，重投原输入，首次 submit_reviewed 响应丢失 | 可重取视图或重建连接。核验仍开放的原交付时不签发员工 Token，Redis 不写委托键。已关闭事件不能继续分派。正式提交超时后统计补提交、即时结果查询与轮询均为零；新的相关访问只核对原 Operation。普通写／控制写恢复沿用原绑定，已受理操作由 Java 独立履约。 |
| 变更属性顺序、改描述、破坏递归引用、改变必填或字段类型，接入同名控制工具 | 前两种可按规则匹配且模型仍用受审描述；破坏引用或约束漂移隔离目标工具。测试默认与显式方言、同名业务字段 description 仍参与约束、仅模型投影与 Java Schema 不同的正常输入。内部工具与 requestKey 等可信参数零暴露。 |
| 末页中断、循环游标、授权在第二页改变、旧刷新晚于新刷新返回 | 整次未完成发现不发布；过期快照不复活；不同账号／登录互不复用。能力稳定时跨草稿名称和 Schema 一致，同轮正常组装额外发现和业务预读均为零。 |
| 捕获真实出站模型请求及 Java 调用 | 全能力 7＋1。仅查询原结果时按实际授权收窄本地用途，无用途则省略本地工具。撤权后拒绝旧模型提议。以文本事件携真点击引用尝试提交、用普通 MCP 调用代替关闭均无副作用。真实展示、首次点击授权、再次点击仅核对、续办的误触发及漏触发、回执丢失与 Java 竞争按第 4 章验收。 |
| 只撤业务读取权限、模型发送前失去原登录、审批 Session 失去访问权、MCP 目录不可用 | 按 DEC-015 决定合法历史复用。登录、Session 或统一政策不可核实时，历史外发为零。目录不可用与“本人无匹配流程”可区分。 |
| T1 真实链路 | 记录私有入口和 TLS 终止点。两名权限不同的员工从网页登录、真实事件交付、context、MCP 发现到 list_startable_processes({})，与原工作台按部署和 DEC-014 过滤的完整集合对账。以撤权、登出与交错请求重测；分别记录登录核验、发现、业务调用次数。T1 验收身份与只读链路，真实提交竞争及恢复在 T5／T6 验收。 |

**签收结论。** [TDEC-032](design.md#tdec-032) 签收方案 C 及本章 Tool Registry。员工与 Run 各自持有不可变的身份和事件上下文。原事件失效即停止新业务访问，后续合法事件仍可按既有规则核对历史 Operation。真实 SDK、代理隔离、并发身份传递及撤权验证进入 [T1](verification-plan.md#registry-identity-t1)。

## 6. Checkpoint、幂等与异常恢复

<a id="tool-executor"></a>

### 6.1 Tool Executor 的职责与核心数据

**TDEC-033 已整体签收，2026-12-02。** 员工可能在一句话里要求修改杭州草稿、查询苏州进度。Tool Executor 是 Python Harness 内的一段执行代码。它接收主模型已经提出的调用，核对哪些可以执行，按次外发并将各自的事实交还原调用。如果苏州结果未知，员工仍应知道杭州是否改成了；如果工作台已在另一页改稿，执行器不能悄悄换一个版本把旧金额写回去。

本轮已认可的方向是同批默认串行、写前耐久、按原请求恢复和结果逐项配对。下表及后续各节说明怎样落实。Java 持有业务事实，Flowable 推进已发起的流程。沿用前五章的契约、动作校验、受控入口与事件身份。后续运行设计见[Agent Loop 与 LangGraph](agent-loop-langgraph.md)和 [Runtime Control](runtime-control.md)。[全局收敛评审](architecture-convergence-review.md) · [State v2](state-schema-review.md) · [确定性子流程](#controlled-subprocesses) · [TDEC-032](design.md#tdec-032)

| 核心数据 / 权威来源 | Executor 用途与寿命 |
| --- | --- |
| 当前员工事件与 Run 上下文 / Java 已交付事件 | 以当前 Session、Thread、Run 和事件引用定位本次执行。传输层逐请求注入不可变上下文。重启后用原绑定重新验权，跨员工和 Run 隔离。凭据留在服务传输层。 |
| 原 assistant 消息及 toolCalls / 模型回复，由 Harness 接纳 | 一批是同一条消息中的有序调用，每项保留 id、name、args。用消息 ID、原调用 ID 找回同一项。模型侧输入不含写键、员工身份或按钮授权。 |
| 原工具投影依据 / Registry 和该次模型请求 | 能还原被提议名称当时的来源、契约摘要、本地用途是否可见。按原消息 ID 从同一 Thread 的原请求或原生步骤证据找回。原投影判断“当时能否提议”，当前授权判断“此刻能否执行”。不得用最新目录给旧提议补权。 |
| writeBinding / Harness 写入原 Tool Call | 只在普通写或控制工具确需写入时产生。inputEventId 指向原输入，request 冻结最终实际业务参数，含 requestKey、原目标、适用的原版本与载荷。每个独立写各有一键。首次外发前耐久，重投沿用同一绑定。 |
| 确定回执与 Tool Result / Java、Harness 各自负责 | Java 按原键记业务结果。Harness 验证后在 messages 中按原 toolCallId 幂等合并一次。对本地拦截或写结果未定，由 Harness 提供标明来源的执行观察，供协议闭合；它不具有 Java 终局效力。 |
| Checkpoint / LangGraph | 保存原 Thread 的消息和步骤进度。只保留原请求恢复、已用重试机会、历史结果配对确实需要的证据。Application State 根仍为 schemaVersion、messages。没有业务阶段、批任务表或独立发送记录。 |

**模块接口。** 下列均是现有组件之间的逻辑交接，Python 内使用普通函数调用。表中“原投影依据”和“执行观察”描述需要取到的事实，不要求再建一种持久化对象。

| 调用边界 | 输入 → 输出 | 分派约束 |
| --- | --- | --- |
| 模型适配器 / Registry → Executor | 当前事件上下文、原 assistant 消息及其投影依据 → 按原 ID 接纳或拒绝的调用 | 首先检查整批能否无损表示、调用 ID 唯一且能与原消息配对。缺失／冲突 ID 或无法解析成对象的原始参数使整批无法安全接纳，在外发前拒收。可表示但单项违反 Schema、名称未知或模型伪造 internal，只阻止相应项及其依赖项。 |
| Executor → MCP Client | 登记的业务工具名、实际输入、Client 持有的契约与可信事件元数据 → 本次请求对应的响应或传输观察 | 按原模型 Schema 检查提议，再核对现权、可信目标和原证据；注入受保护参数后按实际输入 Schema 校验。Java 独立验权、校验对象。模型提供的同名受保护字段一律拒绝。 |
| Executor → 本地 handle_review_request | 原事件、获准的 purpose、已核实目标 → 本地控制调用的一项结果 | 查询按真实相关访问走内部 get_submission_result。关闭走已签收的工作台受限回传。内部子步骤共用外层调用 ID 交付一项结果。submit_reviewed 的唯一入口是程序收到 Java 登记的有效卡片点击。 |
| Executor → Context Assembly | 原消息及原调用顺序、可披露的确定回执或带来源的观察 → 每个有效 ID 一条协议 Tool Result | 全批逐项有交代后再提交下一次模型请求，仍须具备历史发送许可。原调用未执行、读取不可用、业务明确拒绝、写可能已送达分别呈现。 |

### 6.2 一批调用怎样串行执行

**默认规则。** Executor 对同一批逐项分派，当前一项已返回或等待已超时，才考虑下一项。两个独立读也遵循此规则。超时返回控制权后，早先的请求仍可能在 Java 执行，相关写继续受未决门禁约束。同一 Session 的输入沿用主 Thread 有序入口；员工原网页和其他 Session 仍可并发，最终由 Java 的版本和锁裁决。串行规定执行方式，流程选择、工具选择、普通补问和下一轮是否继续仍由主模型决定。

1. **通读原批，再发第一项可能冲突的写。** 只看本批已知的真实目标、特定 Review／Operation、原输入依据及已有未决写。识别第 4 章的必要门禁和相互矛盾的提议。一条文件名、普通 replyTo 或模型自填的目标都不能单独证明独立性。一次普通会话不会因此自动列草稿、读表单或查提交结果。
2. **通常取原顺序中下一项。** 若某项依赖同批一个已明确的受控前置动作，先办理该前置项并保存它自己的结果，轮到它原先的位置时直接复用。同一前置对同一目标只执行一次。参数缺失、对象不唯一、两个动作的先后含义不能确定时，仅阻止可能冲突的项并说明原因。普通数据依赖缺少真实值时交回模型重新提议。
3. **每项分派前再验。** 核对原提议与当前权限、契约和目标事实。普通读直接调用。适用的写先按 §6.3 冻结。局部失败后继续处理可证明独立的项；共享目标或依赖结果的项须有放行依据。原登录、事件或全局执行预算失效则停止新分派。业务权利局部收窄只影响相应调用。已经外发的写依据其真实回执或未定观察收尾。
4. **按原 ID 交付。** 必要前置动作可能改变外发顺序，但协议结果保持原调用顺序。已成功的局部操作保留实际效果。批次没有整批成功承诺或补偿回滚。

| 例子 | 员工实际得到什么 |
| --- | --- |
| 第一项查杭州超时，第二项查苏州。两份已知草稿没有依赖 | 依次执行。杭州报告本次无法核实，苏州在当前授权及预算有效时仍可返回。 |
| 同一稿第 8 版两次修改 | 前项更新后不换版本重放旧提议。 |
| 同批先提议改稿再提议明确续办 | 先核对，确需关闭时须取得确定回执才允许关联写。 |
| 上游要建稿，下游还没有 draftId | 不猜填 ID，未派发项按原调用闭合。 |

### 6.3 写前耐久与 Java 幂等

同一写请求有两份各自必要的证据。Checkpoint 能恢复“向 Java 请求了什么”；Java 回执能证明“该请求产生了什么效果”。只留前者无法证明写成功，只留后者可能在 Python 重启后丢掉用于辨认原写的键。

```mermaid
sequenceDiagram
    participant E as 同进程 Executor
    participant P as LangGraph 原生 Checkpointer
    participant J as Java 业务入口
    E->>P: 准备步骤将原事件、原键、版本和载荷合并到原调用
    P-->>E: 同步提交完成，下一步可启动
    E->>J: 分派步骤以当前已核验身份发送冻结请求
    J->>J: 验当前权利与回执归属，按键判重，首次才执行业务
    alt 收到并验证确定回执
        J-->>E: 原动作的结果
        E->>P: 按原调用 ID 合并一次
    else 超时或响应损坏
        E->>E: 保留原绑定，按原授权与剩余预算决定是否可安全重试
    end
```

**写前边界。** 准备步骤只校验并把绑定并回原 assistant 消息。建议先用持久 Checkpointer 和 LangGraph 的 `durability="sync"`，下一步从已提交绑定构造实际请求，才允许网络外发。已有相同绑定直接使用；出现不同目标、版本或键时停止。持久化报错或确认丢失时，用原 Thread 读回并核实提交进度。无法证实时不从内存抢发请求。同步模式是运行配置，T2 以冷启动和传输计数验证真实存储的保证；V1 不做按节点调优。[LangGraph 同步持久化](https://reference.langchain.com/python/langgraph/types/Durability) · [State 签收边界](state-schema-review.md#4-持久化边界)

例如 U42 明确要求将已定位草稿的可写金额改为 860。C7 的原观察版本为 8，模型提出的参数、Harness 注入的键以及最终请求都能在同一调用上核对。凭据通过私有传输注入。

```json
{
  "id": "C7",
  "name": "patch_draft",
  "args": {
    "draftId": "a13aebe2-8495-4e74-8cbe-214ab55382aa",
    "expectedRevision": 8,
    "changes": {"fields": {"amount": 860}}
  },
  "writeBinding": {
    "inputEventId": "U42",
    "request": {
      "draftId": "a13aebe2-8495-4e74-8cbe-214ab55382aa",
      "expectedRevision": 8,
      "changes": {"fields": {"amount": 860}},
      "requestKey": "wk-u42-c7"
    }
  }
}
```

**Java 的写边界。** 复用原业务服务的权限、锁和版本校验。普通写以“员工、工具、requestKey”唯一定位原请求。Java 比对规范化后的目标、原版本和全部业务载荷，区分缺省与 null，保留数组顺序。先验当前访问权限及回执归属，已有同键同载荷回执即返回原事实，同键异载荷拒绝。首次执行才核对当前业务版本。数据库唯一约束处理并发首发，业务变更与原回执同事务提交；竞争者只消费赢家已提交的结果。无变化成功、prepare_review 的待补结果同样保留原回执。能封闭原请求才报告确定的业务拒绝。超时、仅观察到一次回滚或无法读取回执，均不足以证明早先的请求没有生效。[原草稿锁与保存路径](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L225) · [普通写契约](tool-contracts.json)

**控制写沿用同一机制。** 明确续办先按第 4 章核对，只有确需关闭时才绑定具体 R1、O1、冻结的回传参数及稳定键。Java 在各自固定动作范围内按键判重，锁内重读目标，业务变动与控制写回执同时提交。旧提交先赢则据实返回原操作；关闭先赢才解除依赖写门禁。只读核对不建写绑定，随后修改草稿用该修改调用自己的键。关闭成功的员工反馈必须等 Java 的确定回执。[受控入口与竞争规则](#controlled-subprocesses)

### 6.4 故障恢复、只读取证与结果配对

**先恢复原 Thread，再判断原调用。** 复用同 Session 单 Run 入口接管，重新验证原事件、登录和现权。恢复期间不选择“最近草稿”或请求模型重新生成丢失的写。下表中的普通写规则也适用于已形成冻结绑定的关闭。

| 恢复时能证明的事实 | 本次允许的处理 |
| --- | --- |
| 只有原写提议，无 writeBinding | 按写前约束尚未外发。若原项已被本地拦截则保留该观察；其余在原事件有效时重新验证才可准备。读调用无绑定，不能据此判断它是否读过。 |
| 有绑定，无确定回执 | 可能尚未发、在途或 Java 已提交。仅当原事件仍有效、现权允许、契约兼容、原键幂等与保留窗口可证、预算允许时，才可用原键、原目标、原版本和原载荷有限重试。一次新的 401／403、坏输出或断连不能证明早先的写失败。 |
| 进程重启或同一输入重投 | 有确定回执的项只补交付。新的外发机会由 Executor 一处控制，SDK 和外层节点不得另叠写重试。允许再次发送前，先用原生步骤耐久记下已占用的这次重试机会。恢复时按“可能已消耗”计，无法证明还有额度即停止自动写。不会因为再次启动而重新获得整份预算。 |
| 原事件关闭、权限失效、预算耗尽或去重保障无法证明 | 停止新的写分派。可能已送达的保持未定，依赖该结果的写暂缓。后来合法的新事件可按当前权限查旧回执，不能替换旧事件重放。已受理业务继续由 Java 履约。 |
| 得到确定回执 | 核验来源、原调用、目标及工具输出 Schema，再按原 ID 合并。重送回执不产生第二个业务效果或协议结果；若回执相互矛盾，保留证据并停止冲突写，交由 Java 权威记录核实。历史回执中的 revision 只说明原操作当时的结果。 |

**只读找回是能力，入口由复用试验决定。** 适用于三个 guarded 写和本地关闭的原回执。请求来自当前获权事件，按已认证员工、审批 Session、原输入引用、动作与原 requestKey 定位，并核对原绑定、目标及当前披露权限。命中只返回可披露的原确定回执；尚未查到则只报告“目前不能确认”。无权者不可由响应探知他人目标。任何分支均不得登记新键、创建业务记录、触发原写或解除门禁。

源码核查中，原草稿详情按 draftId 返回当前稿；工作流运行事件审计按其外部事件语义取数。两者都不能直接回答“原键 K 是否已改过金额”。T3 先在已有 Java 私有访问边界上，以同一份权威回执试验命中、未命中和越权三种输入，并检查业务及去重写入数均为零。通过即复用；只有确实不能提供上述语义才加一个限于原动作的私有只读入口。该能力不增加 MCP 工具，也不复用提交结果查询来查普通写。[原草稿读取](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessDraftController.java#L88) · [运行事件审计](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfRuntimeEventAuditController.java#L52)

**正式提交适用 DEC-012。** 首次真实点击由 Java 关联已展示且有效的 Review、点击与原 Operation 后，受控程序才可提交。节点恢复不得使正式提交再次外发。无法确定原请求从未发送时按可能已送达处理。首次超时或回执未定时，向 LLM 提供待确认事实以答复员工，本轮结束。重启、重连、原事件重投以及办理另一份申请均产生零次额外提交、即时核对或后台轮询。只有员工之后查原申请、再点原卡或提出依赖该结果的操作时，才按合法的新事件和原 operationId 只读核对。查到成功才展示获权实例；纯查询不能关闭预留。明确续办且 Java 锁内证实未发起并封闭旧请求，才放行冲突写。再次提交须重新审阅并点击。[原 Operation 受理边界](#submission-operation-boundary) · [按需关闭](#on-demand-close)

**回到模型的结果。** 每个可接纳的原生调用每次投影恰有一个协议结果。未外发给出 Harness 的“未执行”及原因；读失败报告未取得结果；Java 确定拒绝按契约返回。普通写已可能送达且安全重试耗尽，用 Harness 的 UNKNOWN 闭合，不能写成 Java 终局。若 UNKNOWN 已用于先前模型交互，恢复时保留原消息与当时观察，在实际获知处按原 ID 补充可信恢复观察；若此前未投影，则可用确定回执直接闭合。模型适配器按逻辑请求对应的原检查点和调用 ID 取当时采用的观察。后取得的确定回执以原 toolCallId 保存为一条 tool 消息，再按实际获知顺序投影，保留员工已看到的答复。仅遇模型网络丢响应时不能声称对方已收到；继续同一逻辑请求仍沿用已固定的调用组。T2 验证能否从原 Thread 重建这份最小依据，证据缺失时暂停该批续推。正式按钮事件不给模型虚构 Tool Call。[TDEC-015](design.md#tdec-015) · [已验证的协议示例](context-assembly-review.md#真实模型最小实验)

### 6.5 相较上一版的变更

| 处置 | 具体变化与理由 |
| --- | --- |
| **删除** | 删除上一版的并发读分组与通用批内调度规则。用一次门禁扫描和顺序执行覆盖真实受控依赖。移除上一版指定用 LangGraph Send 携带整批任务数据的方案，恢复只要求原调用、绑定、结果和必要的原生步骤证据。 |
| **合并** | 普通写与控制写共用冻结、同步提交、原键判重及回执消费。把旧稿分散在故障表和两张恢复图中的重复规则合入 §6.3～6.4；正式提交只引用独立的 Operation 边界。 |
| **取消预设** | 上一版先指定私有回执查询 URL，本版先验同一权威回执能否经现有路径只读找回。模型请求只保留能重建协议历史的证据，不建立完整网络收发台账或判断远端是否收到的状态机。 |
| **延后** | 独立读并行、复杂缓存协调和 Checkpoint 写入优化均需运行数据证明收益。第 5 章已有授权隔离、目录完整性及缓存失效要求继续生效；本章不新增缓存层。一般 DAG、独立恢复框架和提交 Graph 不列为 V1 交付项。 |

<a id="executor-checks"></a>

### 6.6 整体实施验收

以下是实施门槛。本次文档签收不能替代故障验证。用测试环境中可观察的实际外发顺序与次数、原生持久步骤、Java 业务与回执记录、模型调用组四处事实对照，无需在生产保留完整网络报文。

| 阶段 / 输入或断点 | 可判定的通过条件 |
| --- | --- |
| T2 · 同批两个独立读和一个未知工具名。第一读暂停，再返回局部失败 | 第一读尚未返回时第二读外发数为零；其后第二读正常执行，未知工具零外发。三个可接纳 ID 各配一条结果。重复／缺失调用 ID 的另一组在任何外发前整体拒收。 |
| T2 · 原投影与当前授权不同，两名员工或不同 Run 交错 | 原先不可见的工具／用途不能因新授权而执行。现已撤权的旧提议也不放行。员工、事件、回执均不串用。本地查进度与内部核对只有一个外层协议结果。 |
| T2/T3 · 在绑定提交前、提交确认丢失、绑定后外发前、Java 提交后回执保存前分别断开并冷启动 | 每笔外发都能在更早的耐久步骤中找回同一绑定。绑定不可证则零外发。恢复原键、原载荷、原版本，最多一次业务效果。连续重启不能重置重试额度，已消费回执只合并一次。 |
| T3 · 两项同稿原第 8 版写入、另页抢先更新、同键同载荷并发到 Java、同键异载荷 | 确有变更时两项原第 8 版写最多一项成功；无变化不升版且有原回执。网页的新值不被覆盖。重包从原键取原结果，异载荷零新效果。 |
| T3 · 同批中有依赖写和另一独立申请 | 不猜填 ID。受阻写标明未执行，可证独立的申请在授权与预算内继续。 |
| T3 · 已失效事件遗留原键，以后续合法相关事件分别查命中、未命中、越权 | 经原私有读取路径试验回执可准确归属，三种查询均零业务写、零去重键写、零原工具重发。无权不披露，未命中不报失败、不解除门禁。记录能否复用及唯一缺口，再决定是否补最小入口。 |
| T2/T6 · 写后 UNKNOWN，再取得确定回执；对照模型发送前／后重启 | 每次模型请求对原 ID 恰有一条 Tool Result。曾交付的 UNKNOWN 及员工当时对话保留，迟到事实只补一次；尚未投影时可直接用原回执。坏输出、恢复时 403 均不能覆盖未定原写。 |
| T5/T6 · 明确续办排在改稿之后；控制写回执丢失、重复输入、与旧提交争锁 | 首项冲突写在受控条件确定前零外发。恢复仍指原 R1/O1。关闭先赢则迟到提交零启动，提交先赢则返回原操作事实。控制写和后续改稿分别取得 Java 确定回执后才显示各自成功。 |
| T5/T6 · 苏州首次提交失联，节点在外发边界恢复、Python 重启、重连、重投，再办杭州，之后员工回查苏州 | 新相关访问前计数为零的三项是额外 submit_reviewed、get_submission_result 和后台轮询。杭州可正常办理。之后只核对本人原 O1，实例最多一笔；未受理开放预留在纯查询后仍开放，已受理业务由 Java 独立履约。 |

**签收结论。** [TDEC-033](design.md#tdec-033) 正式结束本章评审。重试机会证明不足即停止自动写；节点恢复对可能已送达的正式提交零重发。真实事务、只读路径复用与冷重启留在[实施验收](verification-plan.md#executor-implementation-check)。

## 7. 代码归属（建议模块，不是已存在目录）

<a id="implementation-ownership"></a>

**实施交接。** 以下按已有仓库边界分工，Python 部分为拟新增的同进程代码。分阶段交付与验收沿用[现有 T0～T7 任务及退出条件](verification-plan.md#implementation-stages)。

| 代码归属 | 实现和对接的边界 | 首次验收 |
| --- | --- | --- |
| Python 助手服务 · 会话入口、Graph 与 Runtime Control | 入口验 Java 交付、按 Session 串行并选择新输入／原生恢复／补交付。Graph 注册 M/P/X/F 和条件边，复用持久 Checkpointer。Runtime Control 是供入口、模型适配器、Executor 共用的预算判断函数。 | T2，重投、补问、具体步骤冷恢复、额度耗尽。 |
| 同一 Python 服务 · Context Assembly、模型适配器、Tool Registry、MCP Client | M 调用上下文组装与原工具投影；适配器解析完整批次，Client 在每个请求注入可信事件引用。主模型提出语义动作。原生步参和服务凭据对模型不可见。 | T1 验 SDK 及权限隔离，T2 验协议配对和历史发送。 |
| 同一 Python 服务 · Tool Executor 与受控事件入口 | P/X 复用同一执行器的准备／单次外发逻辑，原键、版本、权威回执依第 6 章。点击首发只由已登记的受控入口调用内部工具；两条路径共用传输及幂等交付。 | T2 验步骤，T3 验普通写，T5/T6 验控制写和提交。 |
| Java `ruoyi-admin`、`ruoyi-framework` | 工作台登录入口、员工事件交付、MCP Server 的服务认证和逐请求员工身份恢复、展示／点击的 HTTP 入口。复用现有登录与权限服务，按方案 C 检查原登录、事件和现权。[工作流控制器](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow) · [现有权限服务](../../../ruoyi-framework/src/main/java/com/ruoyi/framework/web/service/SysPermissionService.java) | T1 双员工与撤权，T5 信任入口。 |
| Java `ruoyi-flowable` 与业务库迁移 | 承担表单与对象授权、草稿合并和版本、原稿附件保护、Review、写回执、Operation 及 A/B/C 事务。查询普通写原回执优先验证现有私有路径。Flowable 只推进真实实例。[草稿服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java) · [原发起服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessStartService.java) | T3、T5、T6，用数据库、原页面及引擎共同核实效果。 |
| Vue `ruoyi-ui` 工作台 | 复用登录、表单与原详情；按稳定引用呈现回执、补问、Review、待确认状态。真实展示与点击经 Java 登记。断线重显同一结果。[工作台](../../../ruoyi-ui/src/views/index.vue) | T2 交付，T5 有效卡及人工提交，T7 回归。 |

**Tool Contract 已结项。** [最后两项工具的签收结论](design.md#tdec-029)及[联合实施验收](verification-plan.md#submission-joint-check)。

### 两个对接样例

**普通修改。** 员工明确指向 A 说“把金额改成 860”，且部署快照确有可写数值字段 amount。模型提议原观察版本 7 和改值，Harness 核验来源并生成 requestKey 后调用：

```json
{"draftId":"a13aebe2-8495-4e74-8cbe-214ab55382aa","expectedRevision":7,"requestKey":"write-42","changes":{"fields":{"amount":860}}}
```

成功返回示例为 `{"draftId":"a13aebe2-8495-4e74-8cbe-214ab55382aa","revision":8}`。若 revision 7 已过期则返回冲突，不能保留 860 后直接换 8 再发。requestKey 在首次写出前与原输入事件及该次 Tool Call 关联分配并持久化；同一消息可以有多个不同动作，不能把 eventId 本身当成所有写操作的共享键。调用成功后、checkpoint 前崩溃，应先用原键和负载找回回执；不让模型重新生成一个新动作来“补写”。

**跨页修改后的授权。** 已呈现的 review-A 绑定 draft-A 的 revision 7；新版金额已在原页面保存为 revision 8。受控工具只接受：

```json
{"reviewId":"review-A","authorizationEventRef":"employee-event-71","operationId":"op-A"}
```

Java 从 review-A 取出原提交值和期望版本。源服务的 `DRAFT_VERSION_CONFLICT` → 拒绝旧授权并展示当前内容；`DRAFT_DEFINITION_VERSION_EXPIRED` 或 `PROCESS_DEFINITION_VERSION_EXPIRED` → 提示重选；`DRAFT_NOT_FOUND` → 不声称查到了他人的草稿，更不能用来证明未提交。映射以[草稿服务的子码处理](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java#L434)及返回结果为依据。若只有传输超时，LLM 告知“结果待确认”并结束本轮。下次相关访问才按 `{"operationId":"op-A"}` 查询，不按金额或日期猜实例。
