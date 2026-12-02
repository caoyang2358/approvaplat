# 第一章 · 最小 Application State v2（已签收）

**2026-11-27 正式签收。** 两个根字段及消息职责见 [TDEC-013](design.md#tdec-013) 和[逻辑 JSON Schema](application-state.schema.json)。自然语言流程确认保留原对话证据。普通写入由原调用、受保护的绑定和确定回执表示。模型请求投影见已评审的 [Context Assembly](context-assembly-review.md)，会话历史复用按产品 DEC-015 执行。

## 1. 最小根结构

```json
{"schemaVersion":2,"messages":[]}
```

版本 2 区分已撤销的四根字段旧格式。每个已鉴权 Session 定位一个主 Thread，输入串行。LangGraph 原生 Checkpointer 保存 State 及执行进度。每一条消息描述一次实际输入、输出或工具交互；草稿存在后按真实 draftId 办理。一条消息可涉及两笔申请，两笔申请也可以选择同一部署。没有贯穿各轮的申请代号、焦点、待办表、全局选中流程或常驻 turn。

## 2. 字段、来源与可见性

“可见”指允许按本次需要及员工访问范围投影给模型。下表的写入者指实际写入 State 的一方。所有留存字段随原生 Checkpoint 持久化；“持久化要求”列注明最短的业务保留边界，具体期限待定。

| 字段 | 含义与来源 → 写入者 | 持久化要求 | LLM 可见性 |
| --- | --- | --- | --- |
| schemaVersion | State 格式版本，由 Harness 标记 | 始终随载荷 | 内部 |
| messages | 有序消息，由 Harness 追加或按确定回执合并，Checkpointer 保存 | V1 不因模型预算删减会话记录，数据保留期限另定 | 完整投影获权历史，超限按 [TDEC-016](design.md#tdec-016) 提示 |
| id、role | 用户消息 id 复用经鉴权的输入事件标识。助手消息、工具消息有独立消息 ID。Harness 核验或分配标识并指定角色 | 与消息同寿命，被引用时保留 | 角色可见，ID 按引用需要可见 |
| user.content、assistant.content | 员工原话／助手实际回复 → Harness。不要求选择或上传事件再附一段文字 | 保住未答问题、有关的员工依据与必要答复 | 原角色、按需可见 |
| user.replyTo（可选） | 界面实际回复的消息 ID，经员工及会话归属检查 → Harness | 保留关系与仍需引用的原问题或可找回证据 | 可见。关系真实，用途由 LLM 理解；普通回复不强制绑定写入对象 |
| user.fileRefs[]（可选） | Java 已接收且允许本人使用的文件引用 → Harness | 原件及暂存归属由 Java 持久保存，State 留引用；尚待处理时保留 | 可见获权引用及必要文件信息。原件和凭据不入 State |
| user.uiEvent（仅实际界面事件，按需） | 工作台真实流程选择，由入口验证事件来源及本人归属。user.id 标识原事件；uiEvent.type 标明含义。可选 definitionId 和 deploymentId 成对保存 | 能耐久找回同一实际事件时可只存引用及类型，否则保存必要的当时载荷 | 按权限呈现事件事实。普通自然语言消息不得生成 uiEvent |
| assistant.toolCalls[].id、name、args | 模型提议的工具名和参数 → Harness 归一化调用 ID 并记录。一次回复可有多个调用 | 保留调用及其配对结果，恢复时沿用原调用 ID | 可见模型侧参数；提议本身没有执行证明 |
| tool.toolCallId、tool.result | MCP 返回经工具契约验证的结构化结果 → Harness 按原调用 ID 写入。创建成功回执含 draftId 和当时的 revision | 仍需辨认草稿、解释历史或完成恢复时保留配对证据 | 仅展示获权结果。历史值表示读取或执行当时的事实 |
| toolCalls[].writeBinding（普通写入及 TDEC-031/033 的撤回、关闭写入）、inputEventId | 当前调用所在位置给出调用 ID 和工具名；inputEventId 指向实际触发这次动作的员工输入 → Harness | 外发前耐久，同一输入可以触发多个有不同调用 ID 的动作 | 整个绑定对模型隐藏 |
| writeBinding.request 及其中的 requestKey | Harness 冻结实际业务请求，包括稳定请求键、适用的真实目标、原期望版本及规范化载荷。键与版本在最终请求中各存一次 | 外发前可恢复。直到原动作结论和去重保障均得到妥善保留，禁止裁剪。不得用最新值重建请求 | 冻结请求整体隐藏。事后可单独投影工具名、调用 ID、员工已给出的字段和“结果尚未确认”等必要观察 |

员工可以用自然语言确认流程。保留获权查询的定义与部署、助手实际推荐及员工原话。需要建稿时，LLM 从这些证据提议 definitionId 和 deploymentId。Harness 核验引用的来源、可见范围、版本配对和实际事件的限定，由 Java 校验当前发起资格及版本。Harness 不重新判读自然语言。只有推荐或单纯读表单不足以建稿，只确认流程时也不建空稿。旧部署失效时按已确认的版本规则处理。[产品决定 DEC-004、DEC-010](spec.md#2-已确认的产品决定)

真实点击和员工在文本中说“我点了”有不同来源。uiEvent 由经鉴权的界面事件生成，同一条真实消息 id 可引用原事件。引用形态要求所需的当时选项能够按权限可靠取回；若无该能力，在入口保存必要载荷。无需新增选择按钮或事件存储服务。

Java 是审阅卡、针对该版的员工授权和提交结果的权威来源。员工的提交原话可作为 user.content 用于准备或重显卡片。正式授权仅取本人在已展示卡片上的可信按钮点击，Java 核验展示、Review 及原事件；State 只需保留必要引用。Java 核验审批 Session 归属；Harness 从可信运行上下文取 `sessionId` 原值作为 `thread_id`。该定位配置留在 State 之外，员工身份不作为模型参数。

## 3. 用真实事件和调用衔接两笔申请

同一 Session 先查苏州 D002，随后员工确认杭州的报销流程。下例展示状态结构及证据链，草稿读取结果节选；建稿参数示例用于解释已签收的参数职责，实际参数以[已签收工具契约](tool-contracts.json)为准。

```json
{
  "schemaVersion": 2,
  "messages": [
    {"id":"U39","role":"user","content":"看一下苏州的 D002。"},
    {"id":"A39","role":"assistant","toolCalls":[{"id":"C12","name":"read_my_draft","args":{"draftId":"D002"}}]},
    {"id":"R12","role":"tool","toolCallId":"C12","result":{"draftId":"D002","revision":4,"values":{"destination":"苏州"}}},
    {"id":"U38","role":"user","content":"杭州这次回来想报车费。"},
    {"id":"A38","role":"assistant","toolCalls":[{"id":"C13","name":"list_startable_processes","args":{"processName":"差旅报销"}}]},
    {"id":"R13","role":"tool","toolCallId":"C13","result":{"items":[{"definitionId":"travel:2:17","deploymentId":"dep-9","processKey":"travel","processName":"差旅报销","category":null,"version":2}],"total":1}},
    {"id":"A40","role":"assistant","content":"杭州这次可以用差旅报销流程。"},
    {"id":"U40","role":"user","content":"杭州这笔就用你刚推荐的差旅报销。"},
    {"id":"U41","role":"user","content":"杭州的车费是 860 元。","fileRefs":["F17"]},
    {"id":"A41","role":"assistant","toolCalls":[{
      "id":"C17","name":"create_draft","args":{"definitionId":"travel:2:17","deploymentId":"dep-9","fields":{"amount":860},"files":[{"fileRef":"F17"}]},
      "writeBinding":{"inputEventId":"U41","request":{"definitionId":"travel:2:17","deploymentId":"dep-9","fields":{"amount":860},"files":[{"fileRef":"F17"}],"requestKey":"K17"}}
    }]}
  ]
}
```

示例读结果仅列与状态评审有关的字段。真实结果按最终工具契约保存或投影。C17 有写绑定且无确定回执，只能判定“须按原调用恢复”，尚不能判明请求是否到达。可安全重试时 Harness 重用同一请求和 K17；若 Java 回原成功回执，再追加一条角色为 tool、toolCallId 为 C17、result 含原 draftId 与创建时 revision 的消息。重复回执不生成第二个逻辑结果。超时、未知或重放时暂时失权均不能伪造原操作的失败回执。这类必要运行观察可由 Harness 投影给 LLM。后来上传的文件有自己的事件与引用，不能并入 K17；员工可在此期间继续操作独立的 D002。

## 4. 持久化边界

- 真实草稿、当前版本、文件、Review、可信授权、Operation 和正式实例归 Java。正式提交遵循产品 DEC-012。必要时 Java 按原 Review、授权或草稿关联找回 Operation。系统 Prompt、完整模型请求、权限凭据、执行预算计数和诊断日志均无须成为此 State 的业务根字段。运行预算、事件去重与受理恢复的耐久实现留给 Runtime Control。
- 未答问题、仍需识别的多笔申请、流程确认、被引用的材料和未决写入所需证据不能因裁剪丢失。若本轮窗口容纳不下，按 TDEC-016 报告容量限制并保留原始记录。写入终结后仍由持久回执和事件去重保证历史重投安全。
- JSON Schema 校验形状。程序另验消息和调用 ID 的唯一性、引用存在与归属、每个结果与原调用配对、结果的来源和终局性、写前持久化、实际请求与原键保持一致。未决调用的局部错误或超时不得被当作 Java 终局结果。
- 旧设计的四根字段格式属于版本 1。若开发时遇到旧载荷，应按版本识别，先保全未决写入的原请求与原键，禁止用 v2 猜测、重写或重放 v1 请求。是否存在真实旧快照及适配需求尚未验证。
- 本章签收逻辑 State。物理存储、运行时预算、跨进程故障注入及 Java 原子回执仍待实现验证。

## 5. 普通写入的执行证据

下表以最新耐久状态、严格写前绑定及完整保留调用／结果为前提。

| 可见证据 | 能判定的结论 |
| --- | --- |
| 只有模型提议，无 writeBinding、无回执 | 这条普通写调用尚未获准外发。若 Harness 已本地拒绝，原图执行进度或本地观察用于区分原因；仅凭该形状无法识别拒绝原因。 |
| 有 writeBinding，无确定回执 | 已准备，可按原请求恢复。尚未发送即崩溃、途中超时、Java 执行成功但回执丢失，都可能留下同一形状。统一按结果未定处理。 |
| 有配对的确定成功回执 | 已成功；回执中的业务 ID 和版本属于原调用执行时点。 |
| 有配对的确定业务拒绝回执 | 原操作已被明确拒绝。必须能判定拒绝针对原操作；恢复时新出现的权限错误、通用超时均不足以推出这个结论。 |

恢复取得确定回执后，Harness 按原 toolCallId 幂等保存一条 tool 消息并纳入 Checkpoint。相同回执复用，矛盾回执核实 Java 记录。写绑定仍隐藏，LLM 只接收必要的执行观察。限次重试耗尽可以依据“有绑定、无确定回执”派生待确认观察；已经告诉员工的提示保留为实际助手消息。两者都不能构成 Java 终局回执。查询工具没有 writeBinding，单凭结果缺失不能推断查询是否发过。正式提交继续遵循产品 DEC-012。

[Context Assembly](context-assembly-review.md) 规定未决、迟到与同批调用的消息投影。[Tool Executor](design.md#tdec-033) 规定写前持久化及幂等合并，[Runtime Control](design.md#tdec-036) 规定预算和恢复时的准入。实施验收分别检查 State、发送给模型的请求及 Java 权威事实。
