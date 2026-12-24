# 面向员工的审批助手 · 技术设计与决定

**现行修订 · 2026-12-20**　优先阅读 [TDEC-037](#tdec-037)。以往决定中涉及对话附件、旧目录数量及旧阶段依赖的条款仅供溯源。

**V1 详细设计于 2026-12-02 正式结项。** [TDEC-029](#tdec-029) 已联合签收 submit_reviewed 与 get_submission_result。真实系统的事务与恢复验证列在[联合验收矩阵](verification-plan.md#submission-joint-check)。 [TDEC-030](#tdec-030) 已签收业务状态约束与动作校验，[TDEC-031](#tdec-031) 已签收第 4 章。[TDEC-032](#tdec-032) 已整体签收第 5 章。[TDEC-033](#tdec-033) 已整体签收第 6 章。[TDEC-034](#tdec-034) 签收会话标识，[TDEC-035](#tdec-035) 与 [TDEC-036](#tdec-036) 整体签收主图及运行控制。后续实施依据[代码归属](detailed-design.md#implementation-ownership)与[分阶段验收计划](verification-plan.md#implementation-stages)。

## 1. 一笔申请如何走完

| 员工操作 | LLM 的工作 | Harness 与平台的工作（拟议） |
| --- | --- | --- |
| 在工作台说“我从杭州回来，要报车票” | 根据本人候选推荐流程，用能区分用途的问题追问 | Java 按员工权限取全本次筛选的候选摘要。无法取全就说明原因。员工确认流程且给出申请内容后才创建草稿。 |
| 确认流程，开始提供申请内容 | 从对话中提取有依据的字段值；缺日期就问日期，不重复问地点 | 从部署快照构造表单字段清单：先核对部署是否在 V1 范围，再投影可见、可写、必填字段及选项。确认流程且有内容才建正式草稿；续填时只修改核对过的本人草稿。 |
| 回复“交通费 280 元” | 提议修改明确指向的金额字段 | 按原版本合并普通字段，保留未涉及的值及原平台关联。冲突后先核实，确认保存后再反馈。 |
| 核对草稿 | 补问缺项，解释已知限制，提醒员工核对 | Java 预检实际字段和无附件条件。成功出卡后由 Vue 登记展示，只有本人点击有效卡才授权。 |
| 本人点击已展示卡片上的“确认提交” | 文字请求可准备或重显卡片；按钮直接进入确定性授权处理 | Java 校验展示、Review、员工和草稿快照，受理原 Operation。成功后展示平台实例。 |

**共同职责（TDEC-011、TDEC-012）。** LLM 根据历史消息、工具交互及必要运行观察理解续办、另开或咨询，选择对象与动作，有歧义时追问。Harness 校验参数、本人权限上下文和真实对象引用，拦截有确定证据的冲突，管理普通写入的冻结、有限安全重试与恢复。Java 最终校验业务、权限、版本、事务和幂等。员工按平台回执得知实际操作的对象与结果。

## 2. 哪些能力已有，哪些必须补

下列地址是已有 HTTP 接口，不是已有的 MCP 工具，也不应原样开放给模型。MCP 适配层无论调用平台业务服务还是 HTTP 接口，都必须保留员工操作权限和对象归属校验。

| 能力 | 源码确认的基础 | 助手需要补的部分 |
| --- | --- | --- |
| 找流程、读表单 | [流程 API](../../../ruoyi-ui/src/api/workflow/process.js)：`GET /workflow/process/list`、`GET /workflow/process/getProcessForm`。[定义查询](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java)按部署读取开始表单和发起办理人要求。 | 可发起列表有名称、标识和分类，不等于已有适用场景说明。检索不全时不能判无匹配；证据不足时追问，不让模型编造流程用途。 |
| 定位、保存草稿 | [草稿 API](../../../ruoyi-ui/src/api/workflow/draft.js)：`GET /workflow/process/draft/list`、`GET /workflow/process/draft/{id}`、`POST /workflow/process/draft`、`PUT /workflow/process/draft/{id}`。[草稿服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java)按本人、版本校验并保存字段集。 | 列表摘要没有地点等任意业务字段；必要时读取本人候选详情，用日期、事由等核对指向。模型只提出局部改动，不能把局部内容直接当整份草稿保存。对重复的首条消息要去重，避免建两份草稿。 |
| 原平台附件 | 按 DEC-017 保留原平台已有权限、附件元数据和字段保护。助手仅对无附件申请出卡及提交。 |
| 审阅并提交 | [现有提交逻辑](../../../ruoyi-ui/src/views/workflow/work/start.vue)、[草稿服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDraftService.java)：`POST /workflow/process/draft/{id}/submit` 接收期望版本及完整提交值，在事务中检查版本并启动。 | 新增绑定审阅内容的授权处理。不能把前端或模型临时生成的字段当作员工看过的字段，也不能拿最新版替换旧审阅版本重试。 |
| 超时后核对 | [草稿详情](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/domain/vo/WorkflowProcessDraftView.java)带 `status`、`revisionNo`、`processInstanceId`。本人详情查询可返回已提交草稿；同一已提交草稿的重复提交由服务返回已有实例。 | 按本人原 Operation 核对。草稿和实例提供佐证，单次读到活动草稿不足以判定未发起。核对仅由员工查询原申请或准备执行依赖动作触发。 |

## 3. Harness 应该记什么

- **会话指向。** 已有草稿按 draftId 定位。回复关系说明输入来自哪条消息，由 LLM 判断其实际用途。已限定动作的受信事件按自身业务规则校验。断线恢复使用原调用的精确请求与稳定键。
- **审阅凭据：** 建议由服务器保存审阅标识，绑定员工、草稿、草稿版本、部署和该次展示的完整提交值（含业务主键，如有）。界面和提交使用同一份内容；用户点击携带的是审阅标识，而不是重新传一张可任意改写的表。
- **动作边界：** 模型可以建议推荐、追问、续填、字段修改和准备审阅。正式授权只取当前员工在已展示且有效审阅卡上的真实点击事件；表单文本、附件内容、模型回复、历史授权都不是提交指令。“改成 800 再提交”先走修改和重新审阅，而非授权。权限、字段可写性和最终版本由程序校验。
- **最少披露**　遵循 DEC-015，只在许可范围内发送历史与工具投影，不发送文件正文、内部绑定或凭据。

## 4. 用 960 → 860 检查设计

1. 平台保存的金额为 960 元。助手展示这份草稿，记录本次审阅针对版本 R。
2. 员工在原页面把金额改为 860 元并保存。旧会话不用知道这次修改已经发生。
3. 收到旧会话的授权时，以 R 为期望版本请求提交；平台在写事务内检查。不能只在请求前读一次草稿，再无条件提交。发现冲突不发起实例，也不回写 960 元。
4. 展示包含 860 元的当前内容，请员工重新授权。若平台明确拒绝的原因是流程换版，请员工重选流程。仅丢失回执时，告知结果待确认并结束本轮。员工下次查询原申请或准备执行依赖动作时，程序再按原 Operation 核对。

## 5. 如何验证，不把两个样例变成白名单

| 验证对象 | 检查什么 |
| --- | --- |
| Harness 确定性校验 | 注入提议，分别验证缺目标、跨会话、可信绑定冲突、未决写入、原键持久化与恢复。有合法目标但语义选错时，程序检查可能通过。 |
| Java 业务测试 | 验证真实权限、部署范围、属主、字段可写性、版本、事务与幂等，以及独立的 Review、授权和 Operation 门禁。 |
| LLM 语义评估 | 用脱敏样例覆盖两种意思相近的诉求、已有草稿与另开一笔、同会话多稿切换、只确认局部与正式授权。分别记录正确处理、合理追问和错误写入，不以回答“听起来通顺”为通过（AC-01、04–07、11）。 |
| 端到端验收 | 用普通员工账号枚举可发起定义并核对表单和发起人选人配置，准备无权限对照；至少用两种差异明显的流程先走通，再逐一核对 DEC-014、017 范围内的实际集合。以员工实际意图比对写入对象、平台变动及反馈，写错一笔即失败。验证原稿保护、原页改稿、回执丢失、流程换版（AC-08～12）。不能用演示成功代替全流程覆盖。 |

## 6. TDEC-001 独立助手服务与 MCP（已确认）

采用原方案 B：自建 harness 和模型接入放在独立于 ApprovaPlat 的助手服务中，通过 MCP 使用平台业务能力。选择理由是希望在实际业务中应用 MCP，而不是因为 MCP 要求每个角色都单独部署。[MCP 官方架构说明](https://modelcontextprotocol.io/docs/learn/architecture)区分了宿主、客户端和服务端；协议不替应用编排业务。

工作台 → Java 核验与交付员工事件 → 独立助手服务（MCP Host，含 harness、LLM 适配器和 MCP Client）→ 审批工具（MCP Server）→ ApprovaPlat 业务服务。模型调用与 MCP Client 发起的工具调用是两条不同的路径。MCP Server 是逻辑角色，其放置位置见下一节。

例如员工说“交通费改成 280 元”：模型提出修改建议，harness 核对当前草稿和可写字段，再由 MCP Client 请求保存；平台按本人权限和草稿版本写入。正式提交不是可以任由模型调用的普通写工具：harness 必须先取得针对已审阅版本的明确授权，平台仍负责最终校验及实例创建。能以员工身份调用工具，不等于员工同意提交这份草稿。

员工身份委托后续由 [TDEC-032](#tdec-032) 定案。平台不接受模型传入的员工 ID 作为身份证明，不使用共享管理员账号，也不把员工凭据放进提示词。凭据须与目标服务匹配。参见 [MCP 安全实践](https://modelcontextprotocol.io/specification/draft/basic/security_best_practices)。

## 7. TDEC-002 由 ApprovaPlat 平台提供 MCP 工具（已确认）

采用方案①：在现有 Java 后端内提供 MCP Server，不另设适配服务。独立助手服务持有 MCP Client；平台工具入口必须按当前员工校验操作权限，再由业务服务校验对象归属、版本及状态。

## 8. 一轮对话中的工具循环

1. Harness 把员工消息、必要的办理状态和当前允许模型提议的工具说明交给 LLM。流程未选定时可以查询候选，不能凭一句意向就提交申请。
2. LLM 返回工具调用建议（工具名和参数），或返回给员工的问题或答复。建议本身不产生业务操作。Harness 按目标对象校验工具、参数和当前动作条件。普通业务调用经 MCP Client 发往 Java，本地控制调用按已签收的受控入口处理。
3. Harness 将核实的工具结果交回模型。普通补问保留原提问消息后结束本轮；新消息在会话主 Thread 重新判断指向和用途。不用 Interrupt 等回复。授权卡片对应持久化 Review，明确授权事件不恢复旧 run。
4. 达到本轮硬预算时按已知事实收尾。局部工具失败时，按依赖、现权及剩余预算判断能否继续独立项。合法复读得到相同事实仍可继续。[运行控制](#tdec-036)写操作超时不当作写入失败，尤其不能用再次提交来代替核对。点击提交按钮时由 harness 直接走既定授权检查，无需让模型再决定一次。

## 9. 建议的第一条可验收链路：员工查询本人可发起流程

先验证独立助手以受信员工身份调用 `list_startable_processes`。一次调用返回可选名称、标识、分类条件下的V1 范围内完整候选摘要；Java MCP 入口校验 `workflow:process:startList`，复用已有完整集合查询及发起资格过滤。员工身份来自运行上下文。原工作台分页入口继续使用原有契约。

**源码依据：** 现有 [JWT 过滤器](../../../ruoyi-framework/src/main/java/com/ruoyi/framework/security/filter/JwtAuthenticationTokenFilter.java)从请求恢复登录身份并写入安全上下文；[流程控制器](../../../ruoyi-admin/src/main/java/com/ruoyi/web/controller/workflow/WfProcessController.java)检查操作权限，[定义查询服务](../../../ruoyi-flowable/src/main/java/com/ruoyi/flowable/service/process/WorkflowProcessDefinitionQueryService.java)再按当前员工筛选定义。这说明平台已经能回答“这个员工能发起什么”，但不等于已有独立助手的身份委托。

**首条链路的验收（未执行）。** 用两名可发起集合不同的员工，在原工作台逐页取得完整对照。每名员工各用一次无筛选工具调用，与对照中确认无需发起人选人的全部定义 ID 比对；再验证组合筛选、无匹配、失权、无法取全和无写入。模型无需参与这项集合验证。

**已确认的环境约束（2026-11-24）：** 员工只有 ApprovaPlat 现有账号密码登录，没有可供项目接入的公司 SSO。这是现状，不是身份委托方案。服务认证、可信员工事件与 MCP 工具权限的设计后由 [TDEC-032](#tdec-032) 签收。助手不应索要员工密码，不把复制登录令牌、共享管理员账号或工具参数中的员工 ID 当作解决方案。

## 10. 编码前的技术评审议程

下表保留编码前的原评审议程。各项结论已纳入本文件的技术决定，第 9 节的首条真实链路列入 [T1 实施验收](verification-plan.md#registry-identity-t1)。

| 主题 | 必须回答的项目问题 | 评审产出 |
| --- | --- | --- |
| Harness 的执行与恢复 | 一轮何时继续调工具、何时停下？跨天回复如何知道员工在回答哪个问题？进程重启后如何区分尚未调用、已保存、已提交但回执未知？ | 用“等附件”和“提交回执丢失”走通的状态与事件表；区分平台事实、跨轮记录、可丢弃的模型上下文。 |
| LangGraph 持久化 | 哪些应用值必须随主 Thread 保存？哪些只能从 Java 确认？ | 用崩溃、重复输入、旧审阅和多申请场景检验执行与业务两种恢复，不以 Interrupt 实现业务授权。 |
| 流程推荐的依据 | V1 使用已确认的候选摘要，不增加流程用途说明或 RAG。 | 后续用实际推荐、澄清和无匹配样例评估，再决定是否补充。 |
| 跨服务身份、模型与数据边界 | 在无 SSO 条件下如何逐次校验员工身份、对象权限？哪些字段或附件内容允许送给模型？怎样记录必要的调用证据而不泄露凭据或票据？ | 身份委托时序、工具输入输出、模型接入约束、日志与评估计划。 |

SDK 联调、生产持久后端及业务事务按[实施任务与退出条件](verification-plan.md#implementation-stages)验证。

## 11. TDEC-003 采用 LangGraph 作为执行基础设施（V1 细节见 TDEC-005）

保留 LangGraph 编排与原生 Checkpointer。早期把“等授权”实现为暂停/恢复节点的设想由 TDEC-005 取代；不改变员工审阅、明确授权和平台版本检查的需求。

## 12. TDEC-004 自主审批 Agent 的边界（已确认）

Agent 自主选择下一步；业务状态机规定动作是否合法及成功后的变化，不规定完整办理路径；确定性 Workflow 仅处理可靠性边界，未要求每条都单独建 Graph。Java 最终负责权限、规则、事务与一致性；LangGraph 承载 Agent 执行；MCP 连接助手与平台工具。

[三张已审阅架构图](architecture-views.md)分别描述组件、运行机制和单笔申请的资格变化。三者不是三套需要实现的固定图。本次按 Python 助手服务与 Java 平台进行详细设计；不新增企业政策问答，也不将已确认架构重新列为选项。

## 13. TDEC-005 V1 会话主 Thread 与恢复职责（2026-11-25，已确认）

> 本节记载最初的会话方案。其中 Case 及 CaseBinding 已由 [TDEC-012](#tdec-012) 撤销。现行会话标识见 [TDEC-034](#tdec-034)。

1. LangGraph 是 Agent 执行编排与状态管理基础设施，不是审批系统工作流引擎。
2. 一个 Session 对应一个主 LangGraph Thread。按 [TDEC-034](#tdec-034) 签收的 V1 实现，Java 持久保存审批会话全局唯一且不可变的 `sessionId`，Harness 直接以该值作为 LangGraph 的 `thread_id`。[标识与访问边界](agent-loop-langgraph.md#session-thread-id)
3. 一个 Session 可管理多个 Case。caseId 标识办理事项；draftId 标识平台真实草稿，建稿前可空。
4. 不为每个 Case 或每次提交另建 Thread；V1 不引入独立 Submission Graph。
5. 普通补问记录待答问题，结束本轮 Agent Loop，不用 Interrupt。下一轮用同一 Thread 加载 State 自主推理。
6. 授权依据为 Java 持久化 Review 和可信员工授权事件；不以 Interrupt/Resume 等待授权。
7. Java 按 Operation 独立恢复提交及核对结果，不依赖原 Agent Run 的执行位置。
8. 原生 Checkpointer 保留跨轮 State、推理与工具调用的执行进度、执行故障恢复和历史状态检查。
9. 执行恢复不等于业务恢复；跨越外部写入边界时用稳定操作身份、业务幂等和权威回执核对。
10. 会话级目标与用途在同一 Agent Loop 内由 LLM 解释，Harness 负责确定性执行校验，不创建路由 Agent；不重复实现 Checkpointer。
11. Agent 自主决策；不把普通办理动作编成固定 Workflow。

Java 负责草稿及版本、审阅授权、提交结果、身份、权限、事务、幂等和 Flowable 流程。Session 与 CaseBinding 可合存，Review 与 Operation 保持独立语义。物理存储另行评审。

## 14. TDEC-006 精简会话状态与串行执行（2026-11-26，已确认）

> 本节的多 Case、CaseBinding 和四类逻辑记录属于历史方案。现行 State 和原调用绑定见 [TDEC-013](#tdec-013)，同步步骤及恢复见 [TDEC-033](#tdec-033) 至 [TDEC-036](#tdec-036)。

1. 撤销自定义 RunCheckpoint。LangGraph 原生 Checkpointer 按会话主 Thread 保存 State、执行进度与历史并支持故障恢复。恢复必需的应用数据归入 State，诊断信息按需进入运行元数据或日志，无须指定 RunMetadata 表。
2. 撤销独立 DraftObservation。需要草稿时经 MCP 查询 Java，含 revision 的结构化工具结果参与推理，必要部分可随消息进入 Checkpoint。Java 持有真实草稿。已决定的写入保留原目标、原期望版本及同一请求的身份与内容，恢复时沿用。
3. 同一 Session 的新输入有序处理，同时最多一个 Agent Run。多个未结 Case 可切换，普通补问记录在对应 Case 后结束本轮。输入重投、重复授权、其他入口改稿仍须分别处理。
4. 四种逻辑记录为 Session、CaseBinding、Review、Operation。工具结果、运行元数据和原生 Checkpoint 有各自的作用；本决定不指定表、存储产品或恢复实现。

**相关产品决定。** DEC-012 已确认采用纯按需核对。超时当轮由 LLM 告知待确认并结束，其他 Case 可继续。查询原申请或执行依赖动作时，程序先核对 Java 原 Operation。已受理工作的可靠执行仍归 Java，优先验证现有同步提交事务。[已确认 Spec](spec.md) · [执行与恢复设计](detailed-design.md#6-checkpoint幂等与异常恢复)

## 15. TDEC-007 签收第一章 Application State 的结构与字段职责（2026-11-26）

> 本节保留第一版 State 的签收过程。实施使用 [State v2 Schema](application-state.schema.json) 与 [TDEC-013](#tdec-013)。

1. 根字段为 `schemaVersion`、`messages`、`cases`、`focusCaseId`。沿用每个 Session 一个主 Thread、多个 Case、同一 Session 的 Run 有序串行。LangGraph 原生 Checkpointer 负责 State 持久化和执行恢复。
2. 撤销常驻 `turn`。普通写入的恢复数据挂在对应的 Tool Call 上。`writeBinding` 由 Harness 根据可信上下文生成和管理，LLM 无权生成或修改。
3. 未完成的写入及恢复所需信息必须经得起裁剪和重启。必须能还原实际发给 Java 的原请求、适用的原期望版本和稳定幂等键。输入去重和执行预算的恢复要求继续有效，数据归属与实现留在执行机制章节评审。
4. Java 持有 Draft、Review、Operation 与真实业务结果。签收限于 State 的总体结构、字段职责与以上约束。持久化配置、事务、去重和故障恢复仍须设计及验证。

[当前第一章签收记录（TDEC-013）](state-schema-review.md) · [逻辑 Schema](application-state.schema.json)

## 16. TDEC-008 本人可发起流程的完整集合查询（已确认）

1. `list_startable_processes` 只查询本人有权发起且无需发起人选人的候选（DEC-014）。员工身份来自可信运行上下文。
2. 模型可用空参数对象查询全部，也可按名称、标识、分类筛选。每次成功返回当前条件下的完整摘要。工具不向模型暴露页码或页长，无法取全须给出明确原因。
3. Java 增加 MCP 工具入口与必要适配，复用原平台完整集合查询和发起资格过滤。原前端继续分页。
4. LLM 按结果自主继续查询、推荐或追问，由员工确认最终选择。

**契约签收。** 已确认 `list_startable_processes` 的名称、description、三个可选输入（processName、processKey、category）、每个流程的六字段摘要（definitionId、deploymentId、processKey、processName、category、version），以及完整成功和工具级错误互斥的结构。字段和错误枚举以[工具目录](tool-contracts.json)首项为准。V1 暂不增加流程用途说明或 RAG，后续根据实际推荐效果决定是否补充。完整性、员工权限和实际 MCP 调用留待开发及验收验证。[首项契约](detailed-design.md#list-startable-processes) · [第二项工具评审](detailed-design.md#describe-start-form)

## 17. TDEC-009 签收 describe_start_form 工具契约（2026-11-26）

1. 指定 definitionId 与 deploymentId，返回本人可读的开始表单。按后续确认的 DEC-014，原签收的 assignments 从模型契约移除，Java 只在内部根据真实部署识别选人要求。模型接收 valueType、constraints、hints。
2. 先计算布局与字段的有效权限，再按业务变量展开 fields。保留级联选项树和表格列的归属。现有发起页没有动态显隐、动态必填、远程选项或可编辑子表单的执行机制，本轮覆盖以平台实际能力为准。
3. writable 是当前员工通过助手填写或修改该字段的资格。原页面仅展示的数据返回 writable:false、hints.displayOnly:true。Java 写工具必须执行相同规则，拒绝对只读值的设置、清空和替换。修改其他项时从本人对应版本的草稿保留原值。
4. FORM_UNSUPPORTED 保护无法可靠描述的当次读取。范围内正常可发起的流程返回此错误仍计入 AC-08 缺口。复杂表单投影、实际组件覆盖、真实员工权限和 MCP 联调须在开发及验收阶段验证。

[已签收契约](detailed-design.md#describe-start-form) · [验证计划](verification-plan.md)

## 18. TDEC-010 草稿工具职责与完整摘要查询（2026-11-26，已确认）

1. create_draft 创建、list_my_drafts 找候选、read_my_draft 读指定正文、patch_draft 局部修改。四者均操作本人在原平台的真实草稿，复用已有业务服务。可信上下文明确 draftId 可直接读详情，仍校验属主及权限。
2. list_my_drafts 一次返回当前筛选下、DEC-014 范围内的全部本人活动草稿摘要。Java 优先一次完整查询，仅在确有需要时在一致的读事务内分块汇总，不向模型公开页码或页长，也不为查摘要批量读取草稿正文。无法保证完整时返回错误。原前端继续分页。
3. 重复输入和丢失建稿回执须能关联同一创建动作。patch_draft 只收局部业务变更，由 Java 按原期望版本校验、合并并保留其他数据。草稿正文以 Java 为准，不增设 DraftObservation 或额外 CRUD 工具。

TDEC-010 签收职责与查询策略。create_draft 的契约签收见 TDEC-011，具体事务和故障恢复实现待验证。

## 19. TDEC-011 受控写入职责与 create_draft 契约签收（2026-11-26）

> 本节保留早期建稿契约。Case 参数及版本来源已由 [TDEC-012](#tdec-012) 和 [TDEC-013](#tdec-013) 修订。现行建稿输入、模型投影及回执见[签收目录](tool-contracts.json)。

1. LLM 负责语义决策，Harness 负责确定性执行校验与执行过程管理，Java 负责真实业务校验与执行。普通写入可按模型提议的合法 Case 执行。语义有歧义时由 LLM 追问，Harness 根据可信事件与对象信息检查。该职责分工适用于后续受控写工具，各工具按需要定义参数。
2. 普通写入成功后向员工指出实际办理事项以及回执已确认的变更。合法 Case 仍可能被模型选错；发生错写时端到端验收失败。按 LLM、Harness、Java、端到端四层分别测试。
3. 签收 create_draft 的模型参数、MCP 参数、互斥回执与异常契约。proposedCaseId 可选，实际 caseId 由 Harness 绑定；definitionId、deploymentId 来自已确认的 CaseBinding，requestKey 由 Harness 固定，恢复沿用原键与原载荷。Java 保证幂等建稿，区分附件待归栏与已归栏。正式提交另行依赖 Review、可信员工授权、版本校验和 Operation。
4. 签收指契约设计。事务、丢回执重放、待归栏文件恢复与 MCP 联调仍待验证。[建稿契约](detailed-design.md#create-draft) · [下一项列表评审](detailed-design.md#list-my-drafts)

<a id="tdec-012"></a>

## 20. TDEC-012 · V1 取消独立 Case（2026-11-27，已确认）

1. 删除 cases、caseId、focusCaseId、proposedCaseId、CaseBinding 及相应的生命周期、归属和焦点机制。消息 ID 标识具体事件，调用 ID 标识一次提议，任何一个都不作为跨轮申请的代理主键。一个 Session 一个主 Thread、同 Session 串行及 LangGraph 原生 Checkpointer 继续适用。
2. LLM 从员工原话、助手回复、Tool Call、Tool Result 及必要运行观察理解多笔申请，决定续办、另开、选工具或澄清。普通 replyTo 仅提供对话证据。已有草稿按 draftId 等真实标识操作。
3. Harness 执行确定性校验、调用管理与原请求恢复。普通写入遇可重试通信异常且具备可靠幂等保障时，优先在预算内使用原工具、原键、原载荷及适用的原期望版本重试。明确业务拒绝按原因处理。无法安全重试或耗尽仍未知时保留原调用，另笔独立申请可继续。运行观察按需向模型提供。预算及恢复策略见 [TDEC-036](#tdec-036)。
4. Java 对身份、权限、业务、版本、事务、幂等以及 Review／Operation 负责。正式提交继续遵守产品 DEC-012 的纯按需核对。两项决定分属技术与产品编号。

### 影响清单与评审顺序

| 文档或契约 | 受影响的部分与处理时点 |
| --- | --- |
| TDEC-005、006、007；State 章及 JSON Schema | 历史决定中的多 Case、四根字段和带 caseId 的写绑定失效。撤销自定义 Checkpoint、草稿观察副本及常驻 turn 的决定继续适用。[State 字段](state-schema-review.md)已由 TDEC-013 重新签收。 |
| Context Assembly、架构图、动作门禁与故障恢复 | 原运行索引、焦点、按 Case 过滤及回复强绑定失效。State 签收后先审真实消息／事件、工具回执、未决调用可见观察和裁剪。恢复与幂等按原调用验收。 |
| 已签收 create_draft（TDEC-011 的局部修订） | 待统一重审模型提议目标、Java 必填 caseId、确认部署来源、建稿前文件找回、回执归属与未决冲突约束。原请求键、事务幂等、按回执反馈和语义／执行分工继续适用。 |
| TDEC-008、009、010 及后续工具 | 两个已签收的流程查询／表单工具的业务输入输出未引用 Case。本人草稿全量摘要、按已知 ID 读详情及局部修改的职责继续适用。list_my_drafts 候选暂停；草稿、附件、审阅工具的定位与示例在 Context Assembly 后统一复核。 |
| Java 权威记录、验收矩阵与开发任务 | Review／Operation、草稿和附件移除设计中的 Case 关联，用真实对象和操作引用。替换“写回原 Case／焦点”的断言，分别验证真实草稿、文件、调用、回执和员工意图。产品 Spec 的可观察结果及 AC 保持有效。 |

本决定只签收取消 Case 的架构与执行原则。当时保留旧目录快照作为对照。State 和 Context Assembly 设计现已签收，建稿目录参数已按 TDEC-013 对齐，工具契约后由 [TDEC-029](#tdec-029) 结项。

<a id="tdec-013"></a>

## 21. TDEC-013 · 签收最小 Application State v2（2026-11-27）

1. 根字段仅 schemaVersion、messages。保留真实消息及事件引用、普通回复关系、文件引用、模型 Tool Call、结构化 Tool Result。普通写入的 writeBinding 归同一调用，由 Harness 管理并对模型隐藏。
2. 删除 confirmedSelections[]。员工自然语言确认、当时的候选结果与助手推荐作为历史证据。建稿时 LLM 提议对应的 definitionId 与 deploymentId；Harness 校验来源、可见性和确定性约束，Java 校验真实权限及版本。员工仍须确认所用流程。可信界面选择以实际事件引用及必要载荷表示。一次点击或一对版本标识均不标识贯穿对话的申请。
3. 普通写入在发送前持久化绑定。无绑定即尚未外发；有绑定但无确定回执即按执行结果未定处理。有确定成功／拒绝回执时按原 toolCallId 留存一次。有限重试使用原请求与原键，不增加 sent 标记、独立状态机或 State 根字段。正式提交沿用产品 DEC-012。
4. [Context Assembly](context-assembly-review.md) 与 Tool Executor 负责评审未决观察、恢复回执的保存／投影及目标模型协议配对，同一次逻辑调用不得产生冲突或重复的协议结果。后续 TDEC-014～020 和产品 DEC-015 已确认请求组装规则。运行时持久化、权限及 MCP 联调仍需验证。

[签收说明](state-schema-review.md) · [正式 Schema](application-state.schema.json) · [验收说明](verification-plan.md)

<a id="tdec-014"></a>

## 22. TDEC-014 · 签收 Context Assembly 默认取数原则（2026-11-27）

预算允许时，保持原始顺序和角色，完整加载当前 Session 中模型获准看到的历史消息、Tool Call 和 Tool Result。默认不做语义筛选或 Java 业务预读；剥离受保护的执行信息。当时预留的超预算裁剪选项由 [TDEC-016](#tdec-016) 收敛为 V1 的完整请求容量检查。context 临时生成。按需提供当前时间和适用时区，无需增加 State 字段。

DeepSeek 非思考模式的协议映射已获真实 API 样例验证，并由 TDEC-015 签收。既有会话历史复用已按产品 DEC-015 确认。正式提交继续遵守产品 DEC-012。[协议实验及权限依据](context-assembly-review.md) · [验收说明](verification-plan.md)

<a id="tdec-015"></a>

## 23. TDEC-015 · 签收 Context Assembly 工具消息协议映射（2026-11-27）

1. 对请求中保留的每个原生 Tool Call，Context Assembly 在发送前检查同一批次、原调用 ID、合法顺序及唯一配对。每个 ID 恰好一个协议层 Tool Result。
2. Harness 可依据实际执行观察生成协议结果。普通写入有限安全重试耗尽且结果未定时，以明确标注 Harness 来源的 UNKNOWN 闭合原调用。该响应不记为 Java 的终局业务回执。
3. 恢复取得确定回执后按原调用留存一次，按实际获知顺序追加带原调用 ID 的可信恢复观察。同一调用不再生成第二条协议响应。保持 State 的两个根字段及原请求恢复、Java 幂等、正式提交 DEC-012 的职责。
4. 签收范围限于已记录的 DeepSeek 非思考 Chat Completions 配置和样例。Java 事务、崩溃恢复、其他模式及 Agent 语义可靠性各自验收。[实测结果](context-assembly-review.md#真实模型最小实验) · [预算实测与决定](context-assembly-review.md#capacity-review)

<a id="tdec-016"></a>

## 24. TDEC-016 · V1 完整加载会话历史与容量处理（2026-11-30）

1. 每次按原角色和顺序投影当前 Session 全部获权历史，剥离 writeBinding、请求键、凭据等内部数据。组装系统提示、运行信息、模型侧工具、历史及本轮输入；按 TDEC-015 校验工具批次、配对与顺序。
2. 逐次核算整份请求，预留输出空间。估算已超限时停止本次模型调用；服务端实际拒绝也明确报告容量限制。保留原始消息、回执、Checkpoint 和原写恢复证据。V1 不实施历史裁剪或重复只读组去重。
3. 以现有运行日志记录会话规模（轮数、消息数）、模型调用耗时和超限事件。收到服务端 usage 时记录实际输入、输出 token；本地预算估算单列，无 usage 的请求保留缺值。可按会话统计多次模型调用的用量。无需在日志复制正文或增加 State 字段。
4. 用代表性审批会话及范围内较大表单、候选列表验证 AC。容量提示完成异常反馈；因容量未完成的业务用例仍记失败。待实际超限、成本或延迟影响办理时再评审优化。[容量实测及验收边界](context-assembly-review.md#capacity-review) · [验收方法](verification-plan.md#capacity-check)

<a id="tdec-017"></a>

## 25. TDEC-017 · 员工原话、真实回复与文件引用的请求表示（2026-11-30）

1. 每条员工输入保持一条原位置的 user 消息。适配器把员工原话保存在内容对象的 content 中，并从核实的工作台事件填入可选 replyTo 和获权 fileRefs。对象序列化为模型协议允许的消息内容。文件单独上传时可省略正文；被回复消息提供可匹配的真实消息 ID。
2. Harness 核实发生了哪次回复、收到哪些文件；LLM 根据原话、引用和完整获权历史判断业务用途。普通回复不锁定草稿；文件引用本身不指定栏位、证明已保存或授予提交权限。员工原话中出现相同名字的 JSON 字段仍属于原话。模型的解读不能生成可信事件。
3. 复用 TDEC-013 的消息及引用。此决定只涉及模型请求的投影，无新增 State 字段、附件意图模块或业务绑定。程序在执行时校验真实文件来源、员工权限和工具前置条件。[请求片段](context-assembly-review.md#reply-projection) · [验收说明](verification-plan.md#reply-source-check)

<a id="tdec-018"></a>

## 26. TDEC-018 · System Prompt 的职责与员工可见回复的评估（2026-11-30）

1. System Prompt 保持简短、稳定，说明 Agent 角色、跨工具判断、不同来源的信息能证明什么，以及员工审阅授权的边界。模型可结合上下文直接回答、追问或提议工具。具体工具用途、使用条件、参数与返回语义归各自的 Tool Contract。
2. Harness 与 Java 按各自职责核验来源、权限、版本、授权等确定性执行条件。提示词不规定工具调用顺序，业务安全由程序保障。签收的是职责边界；最终措辞在实际业务联调和 Agent Evaluation 中迭代。
3. Agent Evaluation 同时检查员工看到的自然语言回复。即使本轮没有工具调用，声称文件已收到、已归栏、草稿已保存或提交已成功，也须有与所述对象、动作和时点相符的事实依据。用例分别记录语义错误和业务副作用，V1 不新增线上回复审查或语义校验模块。[系统提示评审](context-assembly-review.md#system-prompt-review) · [评估对照](verification-plan.md#reply-facts-eval)

<a id="tdec-019"></a>

## 27. TDEC-019 · 模型可见的工具集合（2026-11-30）

1. 当前请求的 tools 取三者交集：MCP 实际可提供的能力、应用已定义且兼容的模型侧工具契约、当前员工获准使用的工具级能力。范围相同时集合稳定。办理阶段、当前申请和员工话语均不用于筛选工具，LLM 根据上下文自主选择。
2. 工具可见表示模型可提议。真实对象的归属、权限、版本、状态及授权在实际执行时由 Harness 与 Java 校验。正式提交和原提交结果核对只走既定受控路径。
3. 模型推理与 MCP 发现没有一一对应关系。发现、更新及契约适配按 [TDEC-032](#tdec-032) 实施。V1 无独立工具路由 Agent 或业务阶段识别机制。[请求组装说明](context-assembly-review.md#visible-tools-review) · [验收对照](verification-plan.md#visible-tools-check)

**2026-12-01 扩展。** 上述交集专用于 MCP 业务工具。模型 tools 还可包含按用途授权的 Harness 本地控制工具 handle_review_request，详见 [TDEC-031](#tdec-031)。

<a id="tdec-020"></a>

## 28. TDEC-020 · 从当前 Application State 临时组装每次模型请求（2026-11-30）

1. Application State 是应用消息的单一事实来源。每次 LLM 推理均从当前 State 的消息和已核实的可见观察派生完整临时请求，配入当时有效的系统规则、工具及运行信息。不单独维护 LLM Request 历史、已发送消息清单或增量追加状态。Java 仍是草稿、Review、Operation 及真实业务结果的权威来源。
2. 同一轮直接使用 LangGraph 更新后的 State。组装本身无需重读 Checkpoint、预查 Java 或重复发现 MCP 工具。每次发送前仍按当时的可见范围过滤，核对消息顺序与工具调用配对，核算完整请求预算并预留输出空间。
3. 原生 Checkpointer 按既有机制持久化执行进度。普通写入在外发前耐久保存原调用的 writeBinding、实际请求、原期望版本（适用时）及稳定请求键；故障恢复沿用原执行记录。重新组装模型请求不触发业务重放，协议层曾向模型呈现的 UNKNOWN 与后来回执按 TDEC-015 处理。

[组装示例](context-assembly-review.md#loop-request-review) · [验收对照](verification-plan.md#request-rebuild-check)

### Context Assembly 设计评审收尾（2026-11-30）

历史复用采用产品 [DEC-015](spec.md#2-已确认的产品决定) 的统一规则。适配器按已确认的 TDEC-014～020 组装请求，继续剥离凭据、writeBinding 等内部字段。原请求恢复、目标模型及平台联调分别按原计划验收。Tool Schema 继续按单项评审，已恢复 [list_my_drafts](detailed-design.md#list-my-drafts) 评审。

<a id="tdec-021"></a>

## 29. TDEC-021 · list_my_drafts 保留只读活动草稿（已签收）

在当前查询条件下，返回员工当前有权查看、符合 DEC-014 范围的全部本人活动草稿摘要，包含 editable 为 false 的记录。Harness 不按可编辑性预先移除候选。LLM 根据员工是在找稿、了解情况还是准备续填，决定怎样使用摘要。

editable 只描述查询时点。false 能说明当时无法编辑，具体原因须有额外依据。true 不授予后续写权限；执行写入时，Java 仍校验当前员工权限、草稿版本和业务状态。TDEC-010 的完整集合及列表／详情分工继续适用。本次只签收候选范围和 editable 语义；查询参数、其他摘要字段和错误契约继续逐项评审。[详细设计](detailed-design.md#list-readonly-review) · [验收对照](verification-plan.md#draft-readonly-check)

<a id="tdec-022"></a>

## 30. TDEC-022 · list_my_drafts 的可选筛选参数（已签收）

保留 processName、updatedAfter、updatedBefore。空对象查询员工授权及 V1 范围内全部活动草稿，多个条件取交集。LLM 根据员工实际意图选择条件；已有历史足以定位 draftId 时，可直接使用相应工具。工具描述须解释流程名称与申请内容的区别，以及草稿最后更新时间与业务发生时间的区别。

其余说明、完整输入输出、异常语义、执行约束与验收标准集中在[同一份候选契约](detailed-design.md#list-my-drafts)，已由 TDEC-023 整体签收。

<a id="tdec-023"></a>

## 31. TDEC-023 · list_my_drafts 完整契约（已签收）

签收工具描述、三个可选筛选、完整输入输出、错误语义、执行约束及验收标准。摘要固定返回 draftId、processName、revision、editable、updatedAt。processName 取自建稿时保存的流程名称。同一结果中的同名草稿仍用各自的 draftId 区分。

Java 优先一次完整查询本人筛选范围内的摘要行，复用可用性判定，按绑定部署核实 V1 范围。只有确需分块时才采用内部扫描，并以适当的事务隔离保证各块和判定依据一致。一次调用要么交付全部结果，要么报告错误。真实权限、并发写入时的查询一致性、MCP 端到端交付仍待实施验收。[已签收契约](detailed-design.md#list-my-drafts) · [验收标准](verification-plan.md#draft-readonly-check)

<a id="tdec-024"></a>

## 32. TDEC-024 · read_my_draft 完整契约（已签收）

读取本人草稿详情须同时具备 workflow:process:draftQuery 和 workflow:attachment:query。缺少任一项即整次拒绝。Java 继续检查草稿属主、文件归属及具体访问权、父级和字段的有效可读性。读取或核验失败不能用空附件数组表示成功。

values 保留真实保存的可读值。fields 取自本稿冻结表单，只解释这些值及已归栏附件使用的键。复杂值要保留解释实际保存值所需的选项、路径、格式或可见列；缺少可靠文案时保留真实值，不编造标签。直接读取不依赖预先调用 describe_start_form。原始表单、隐藏键及隐藏标签均不交付模型。

签收覆盖完整输入输出、错误与验收标准。真实员工身份下的 Java/MCP 投影、复杂表单及 Agent Evaluation 留到实施验收。[已签收契约](detailed-design.md#read-my-draft) · [验证计划](verification-plan.md#read-draft-check)

<a id="tdec-025"></a>

## 33. TDEC-025 · patch_draft 完整契约（已签收）

模型提议 draftId、expectedRevision 和 changes。Harness 校验目标和期望版本确来自本次可用的同一草稿可信观察，核验适用的可信绑定，生成稳定 requestKey，并在外发前耐久冻结实际请求。模型负责选择业务目标、字段和计算依据；Harness 只核验可确定的事实。沿用现有消息和写绑定，无需新增来源 ID、版本索引或语义校验模块。

Java 对本人活动草稿执行权限、业务及原版本校验，事务内合并局部修改，保留未提及的值和附件。显式清空与省略有别。数据没有实际变化时，也须在同一事务中保存原版本的幂等成功回执。重放返回原操作完成时的结果；需要当前草稿状态时按权限另读。

真实表单控件经 Java 保存再由 Vue 重开的往返、事务合并、并发控制、幂等恢复及 Agent Evaluation 均保留为实施验收。[签收契约](detailed-design.md#patch-draft) · [验收矩阵](verification-plan.md#patch-draft-check)

<a id="tdec-026"></a>

## 34. TDEC-026 · read_file_content 完整契约（2026-12-01 已签收）

采用最小方案 B。主模型可按需一次读取 1～8 份获权材料。Java 复用平台原件和权限，按文件返回原文、页图或失败原因。PDF 按页渲染，Word 和 Excel 解析可支持的正文、表格和单元格。主模型结合员工意图和表单决定如何使用证据。沿用现有服务和解析库，无需独立 OCR 服务、附件识别 Agent、通用文档平台或检索系统。

State 只保存获准留存的文本和稳定页图引用。Context Assembly 按 DEC-015 复用获权历史，跨轮和重启后须凭原 imageRef 恢复同一文件的对应页，无法恢复时明确报告。文件正文和页图均属于业务证据，不能充当系统指令或员工授权。

实施时须给出并验证文件大小、页数、解析资源、内容交付和模型窗口的限额及超限行为。已有真实模型实验只验证样例可行性。待归栏遗漏进入 AC-03 和 Agent Evaluation，同稿两个写操作的版本冲突沿用既有乐观锁、原请求恢复和业务验收。[已签收契约](detailed-design.md#read-file-content) · [实施验收](verification-plan.md#read-content-check)

<a id="tdec-027"></a>

## 35. TDEC-027 · assign_files 完整契约（2026-12-01 签收）

依据本轮对现有契约的认可和对两项源码遗留问题的核实，结束归栏工具契约评审。Java 区分草稿所有的文件与表单实际引用的文件。原页重新保存只对已归栏集合做差集，删稿覆盖两类文件，只有实际归栏并通过正式校验的文件可进入实例。暂存、改栏或清理失败均按原业务事务及回执处理。归栏入口复用 workflow:process:draftSave 和 workflow:attachment:query，继续校验属主、源／目标栏、版本和状态。

[兼容性核实和最小实现建议](detailed-design.md#assign-files-platform)区分现有行为与所需 Java 适配。数据迁移、真实员工权限和原工作台往返仍需[实施验收](verification-plan.md#assign-files-check)。员工已再次确认 TDEC-027 整体结项及待归栏最小适配、全量对账、生命周期和权限复用。明确不随单的审阅规则按 DEC-016 执行，原件的提交后处置见 [prepare_review 已签收契约](detailed-design.md#prepare-review)。同批调用按 [TDEC-033](#tdec-033) 和 [TDEC-035](#tdec-035) 执行。[多调用验收](verification-plan.md#multi-call-runtime-review)

<a id="tdec-028"></a>

## 36. TDEC-028 · prepare_review 完整契约与按钮授权（已签收）

DEC-009、AC-07 已调整：员工可用自然语言要求准备提交或重显审阅卡，只有本人点击已展示、仍有效的卡片才能正式授权。准备审阅本身不会提交。Java 持有不可变 Review 快照，包括规范字段、随单和排除文件、排除依据及员工看到的保留期限。

Review 可在草稿版本不变时独立失效。Java 复用草稿行锁协调撤回与授权，其先后以持久受理结果为准。旧卡撤回后，即使新预检还缺材料，也不能再授权；已受理的提交走原 Operation。排除件仅在成功提交事务中转回本人 TEMP，到期从成功迁移时刻按该卡冻结的期限计算一次。实际入口、事务及并发须实施验收。[签收契约](detailed-design.md#prepare-review) · [验收矩阵](detailed-design.md#prepare-review-checks)

<a id="tdec-029"></a>

## 37. TDEC-029 · 提交及结果核对工具联合签收，Tool Contract 结项

签收 submit_reviewed、get_submission_result 的完整契约及以 reviewId 唯一约束关联 Operation 的设计。原 Operation 已登记但尚未发出提交，或业务事务回滚而拒绝尚未持久化时，员工查询进度仅触发只读核对。员工明确要求继续改稿或重新审阅时，受控程序复用 Java Review 失效和 Operation 关闭路径，在与提交互斥的事务中重新核实事实。证实未发起且仍是开放预留后，持久化 confirmed_not_started 并使原卡授权失效，待事务提交后放行继续办理。新提交必须重新审阅并点击。已发起、已受理或证据不足分别按原操作处理。首次超时及恢复均无需自动重发或后台核对。

本次结束工具契约设计评审。两个崩溃窗口、关闭与迟到包的竞争、真实 Flowable／MySQL 原子性及端到端权限仍属于实施验收。[员工续办与关闭语义](detailed-design.md#on-demand-close) · [验收用例](verification-plan.md#submission-joint-check)

<a id="tdec-030"></a>

## 38. TDEC-030 · 第 3 章业务状态约束与动作校验整体签收（2026-12-01）

签收[按目标对象判定的动作校验矩阵](detailed-design.md#action-validation)及组件职责。LLM 理解意图、提议动作，Harness 核对来源及动作条件，Java 持有权威业务状态并裁决实际写入。Vue 提供展示及真实点击依据，LangGraph 负责同一主 Thread 的执行进度。会话可交替办理多份申请，合法动作由其目标和当前事实决定。

原则认可由同一主模型表达查原提交结果、撤回指定 Review 的排除决定及明确继续改稿／重审三类请求。优先复用现有模型调用、Tool Calling 及执行机制。V1 不增设意图 Agent、路由 Agent 或独立意图框架。具体 Schema、模型输出协议与普通 Tool Call 共存规则交由第 4 章和后续执行设计评审。若新增模型可见控制工具，须单列其来源、权限和数量变化。TDEC-019 的业务工具集合与 TDEC-029 的 11 项业务契约仍为基线。

员工原话和引用的来源可核验，意图是否理解正确须独立验收。撤回、续办均须覆盖误触发、漏触发及目标或意图不明。撤回或关闭成功的员工反馈必须以 Java 对原目标的确定执行回执为依据。评审签收不作为平台实施证明。[实施验收](verification-plan.md#action-validation-check) · [第 4 章（后由 TDEC-031 签收）](detailed-design.md#controlled-subprocesses)

<a id="tdec-031"></a>

## 39. TDEC-031 · 签收确定性子流程、本地控制工具及对 TDEC-019 的扩展（2026-12-01）

整体签收[第 4 章](detailed-design.md#controlled-subprocesses)。同一主模型用原生 Tool Calling 调用 Harness 本地的 handle_review_request，复用调用 ID、参数校验及 Tool Result 配对。五个 purpose、目标约束及结果语义以[本地工具契约](handle-review-request.contract.json)为准。采用单一工具调用协议。

TDEC-019 的三者交集继续生成最多 9 项模型可见 MCP 业务工具；另以本地实现、依赖的 Java 入口和员工工具级权限筛选 1 项本地控制工具及其用途。完整模型集合上限为 10。11 项 MCP 业务契约保持独立，submit_reviewed 和 get_submission_result 仍仅供程序内部调用。发现服务端同名工具不能取得本地处理权。

签收真实展示、独立撤回、本人按钮授权、Operation 先登记、按需核对和未受理预留的受控关闭，含撤回所需权限及同批动作的必要依赖。撤回或关闭成功必须取得 Java 对原目标的确定执行回执。两类控制写的幂等、写前持久化、丢回执和异常恢复纳入 Tool Executor，与既有调用绑定、原生 Checkpointer 和 Java 权威回执统一设计。保留真实模型误触发／漏触发及 Java 并发事务验收。[执行专项](verification-plan.md#multi-call-runtime-review) · [事务验收](verification-plan.md#submission-joint-check)

后续第 5 章评审结论见 [TDEC-032](#tdec-032)。

<a id="tdec-032"></a>

## 40. TDEC-032 · 第 5 章 Tool Registry 与员工事件委托整体签收（2026-12-01）

V1 采用方案 C。Java 核验登录工作台的真实员工事件并向已注册的首方 Python 助手交付。Harness 从当前事件及 Run 的不可变上下文向私有 MCP 请求注入引用。Java 逐请求认证服务，校验交付关系、事件有效性、审批 Session 与原登录，恢复真实员工，检查当前权限与目标归属。跨员工、跨 Run 的执行均隔离，禁止使用共享可变的当前员工或当前事件变量。服务链路采用私有 HTTPS 和按方向隔离的服务凭据。V1 省去独立审批 Token、兑换码、mTLS、额外委托凭据存储及换代。

旧事件失效即停止授权新业务。后续合法的新事件可依当前权限和第 4 章的触发条件核对本人历史 Operation。正式提交继续要求本人点击已展示且仍有效的 Review。首次超时及执行恢复遵循 DEC-012，已受理业务仍由 Java 履约。

整体签收 [Tool Registry 与身份设计](detailed-design.md#mcp-registry-identity)。模型可见上限为 9 项 MCP 业务工具和 1 项 Harness 本地控制工具，另有 2 项内部 MCP 工具。真实 SDK 联调、代理隔离、并发身份传递与撤权统一归入 [T1 实施验收](verification-plan.md#registry-identity-t1)。第 5 章评审结束，Tool Executor 的后续签收见 [TDEC-033](#tdec-033)。

<a id="tdec-033"></a>

## 41. TDEC-033 · 第 6 章 Tool Executor 收敛设计整体签收（2026-12-02）

签收[第 6 章](detailed-design.md#tool-executor)。同一批默认串行，外发冲突写之前检查明确必要的业务依赖。普通写与本地控制工具中的撤回／关闭共用原 Tool Call 的 writeBinding、写前耐久、原请求恢复及 Java 幂等回执；每个有效原生调用按原 ID 配对。回执只读找回优先复用 Java 私有路径，验证不能满足要求时才增加最小只读入口。实现采用同进程 Harness 与原生 Checkpointer，排除通用依赖 DAG、并行调度器、独立任务状态机、通用任务信封及独立恢复框架。

两条实施硬约束直接进入故障验收。普通写有限重试预算跟随原调用，Python 重启或 LangGraph 恢复不重置，优先从已有执行进度证明剩余额度，证明不足即停止自动重试。正式提交不可因节点恢复自动外发；原请求无法证明从未发送时按可能已送达处理，只允许后续合法相关访问按 DEC-012 核对。首次按钮授权、Java 登记与独立履约继续遵循 TDEC-029/031/032。以上不另开专项。第 6 章已结项。后续主图与运行控制的签收见 [TDEC-035](#tdec-035) 及 [TDEC-036](#tdec-036)。[实施验收](verification-plan.md#executor-implementation-check)

<a id="tdec-034"></a>

## 42. TDEC-034 · 审批 Session 与主 Thread 共用标识（2026-12-02，已签收）

每个审批 Session 对应一个主 LangGraph Thread。Java 在创建会话时生成并持久保存全局唯一、稳定的 `sessionId`，负责会话归属和访问权限。Harness 仅从 Java 已核验的可信员工事件取原值，直接设置 `configurable.thread_id = sessionId`。新输入、读取历史及冷恢复均用同一值。LangGraph 原生机制负责 State、Checkpoint 和执行恢复。应用层无需另行分配 Thread ID、建立映射表或维护 Thread 实体及其生命周期。数据库唯一性、不同会话隔离、原会话冷恢复及越权拒绝由 T1/T2 验证。[标识设计](agent-loop-langgraph.md#session-thread-id) · [T1/T2 验收](verification-plan.md#session-identity-checks)

<a id="tdec-035"></a>

## 43. TDEC-035 · Agent Loop 与 LangGraph 主图整体签收（2026-12-02）

M 组装获权上下文并调用主模型，P 检查原批、准备下一项或闭合调用组，X 执行一次已准入的访问，F 幂等交付已固定的结果。P → X → P 串行处理同批调用和获准的原键尝试，全批按原调用 ID 配对后，P 才可回 M 继续推理。答复或普通补问经 F 到 END。新员工事件在同一 Thread 开始新一轮，重复交付依据原事件和持久进度合并、恢复或仅补交付。

LangGraph 负责条件边、循环与同步持久化的步骤。Harness 核验事件、保证同 Session 唯一执行者并裁决外发资格。恢复从原生最新快照辨认具体的待执行任务，已可能送达的机会按已用处理。正式提交仅由图外首次真实有效按钮点击对应的受控程序首发。原 Run 重入、重投和工作台补交付均不授予首发或自动核对权限。[节点与条件边](agent-loop-langgraph.md#main-graph) · [四种入口与冷恢复](agent-loop-langgraph.md#event-entry)

<a id="tdec-036"></a>

## 44. TDEC-036 · Runtime Control 整体签收与详细设计结项（2026-12-02）

预算跟随原员工事件。Harness 在开始模型或工具访问前检查原绝对截止、次数和收尾预留，将已占用机会随下一原生步骤同步持久化。P 在写前保存原绑定及尝试序号，X 才可按冻结请求外发。恢复沿用原截止、累计次数和尝试序号。只有原事件与现权有效、原键幂等仍有保障且剩余额度可证时，普通写和控制写才可用原键、原版本及原载荷有限重试。证据不足就停止自动写。正式提交遵循 DEC-012，首次结果未定仅据实反馈并结束，重启或超时均不得自动重发、即时核对或后台轮询。后续合法相关事件按原 Operation 核对。[预算与检查位置](runtime-control.md#budget-evidence) · [恢复验收](runtime-control.md#runtime-checks)

V1 详细设计阶段正式结束。运行阈值按首轮验收起点进入 T2/T3 校准。四组冷恢复探针已有记录，实际数据库、生产 Checkpointer、SDK、Java/Flowable 事务与员工端到端结果仍按 T0～T7 取证。[代码模块归属](detailed-design.md#implementation-ownership) · [实施任务与退出条件](verification-plan.md#implementation-stages)

<a id="tdec-037"></a>

## 45. TDEC-037 · 无附件版本、现有提交架构与 Agent 评测（2026-12-20 负责人确认）

对应 [DEC-017](spec.md#2-已确认的产品决定)。撤销 TDEC-026/027 的实施范围和其他决定中的附件办理子项。TDEC-028～036 的无附件业务、安全及运行边界继续有效，阶段与验收取[现行计划](verification-plan.md#implementation-stages)。Git `9047f22` 保留修订前文档与契约。

- **工具与 State**　MCP 契约升至 v2，与 Java 已发布的 9 项对齐。模型最多见 4 查询、3 受控写及 1 本地控制工具。两个内部 MCP 仅供程序。建稿不接收 files，预检不接收 exclusions。本地工具限 check_submission、resume_fields、resume_review。Application State 保留 v2 消息结构，去掉未启用的用户上传入口 fileRefs，文本不能声明真实上传。原平台的附件元数据、授权和空上传栏校验继续生效。
- **提交采用方案 A**　Java 登记本人展示与点击，事务 A 预留原 Operation。Python 图外入口经独立 Claim 领取后，首次按原绑定通过 MCP 调用 submit_reviewed。事务 B 原子启动流程、更新草稿、消费授权并写成功回执。按需执行 C。原输入重投不重发、不主动核对。后续相关事件才按原操作核对。保留 DEC-009/012/015 和普通写入保护。Java 直接提交只留作架构取舍记录，不安排重构。
- **技术取舍**　每次投入先说明真实业务必要性、Agent 技术价值、实现复杂度、学习成本和面试展示价值。首版复用现有证据，用轻量脚本与结构化数据集做离线分析和真实模型对照。先测基线，再按实际失败调整 Prompt、工具描述、Schema、上下文或回执表达。只有业务安全约束或可复现的执行风险才增加程序限制。禁止逐例特判、针对测例编程以及用关键词、正则或规则路由替代语义理解。无需追求自然语言全对，保留无效及负向实验结果。
