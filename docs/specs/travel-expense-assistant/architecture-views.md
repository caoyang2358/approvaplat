# 三种架构视图（早期评审记录）

本页保留 TDEC-004～012 时期的视图。下图中的工作台直达 Python 连线仅反映早期方案。V1 由 Java 核验并交付真实事件，点击须先登记原 Review 与 Operation。实施以[受控事件入口](detailed-design.md#controlled-subprocesses)、[员工身份与 MCP](detailed-design.md#mcp-registry-identity)及[签收的 M/P/X/F 主图](agent-loop-langgraph.md#main-graph)为准。

## 组件

```mermaid
flowchart TD
    UI["Vue 工作台：对话、附件、审阅与授权"]
    MODEL["LLM：理解多笔申请、选择对象与动作或澄清"]
    subgraph H["独立助手服务：业务 Harness"]
        LOOP["Agent Loop：上下文、当前工具"]
        GATE["确定性检查：归属、动作限定、前置条件、确定性冲突"]
        WF["受控事件处理：非独立 Submission Graph"]
        CLIENT["MCP Client"]
        CK["原生 Checkpointer：每 Session 一个主 Thread"]
    end
    subgraph P["ApprovaPlat Java 后端"]
        MCP["MCP Server"]
        BIZ["Java：真实权限、业务规则、事务、结果"]
    end
    UI -->|"消息或附件事件"| LOOP
    LOOP <-->|"上下文与提议"| MODEL
    LOOP --> GATE
    UI -->|"本人点击已展示卡片的确认提交按钮"| GATE
    GATE -->|"合法普通动作"| CLIENT
    GATE -->|"受控动作"| WF
    WF --> CLIENT
    CLIENT <-->|"MCP"| MCP
    MCP --> BIZ
    CLIENT -->|"工具结果"| LOOP
    LOOP -->|"澄清，或按实际对象与回执反馈"| UI
    WF -->|"审阅或结果"| UI
    CK -.- LOOP
    BIZ -->|"按 Operation 核对，不靠原 run"| WF
```

## 一轮执行

```mermaid
flowchart TD
    E["输入或恢复事件"] --> C["投影获权消息与当前允许的工具"]
    C --> L["LLM 选择目标并提议动作，语义有歧义时追问"]
    L -->|"回答、追问或暂停"| U["回复员工，结束本轮或等待事件"]
    L -->|"工具或审阅动作"| G{"归属、动作限定与执行条件通过？"}
    G -->|"拒绝且无写入"| N{"有新信息且预算允许？"}
    G -->|"普通动作"| T["Java 经 MCP 校验业务并返回回执"]
    T --> N
    N -->|"是"| C
    N -->|"否"| U
    G -->|"准备审阅"| T
    B["已展示卡片的真实按钮点击"] --> W["受控提交，Java 核验 Review 与版本"]
    W -->|"提交结果未知"| F["LLM 根据待确认事实组织回复，结束本轮"]
    T -->|"展示审阅卡或待补事项"| U
    W -->|"确定结果"| R["报告结果"]
```

每个 Session 的新输入有序进入唯一主 Thread，同时最多一个 Run。保留杭州的原提问及回复依据，普通回复关系由 LLM 解释。苏州提交结果未知时，Harness 只让 LLM 组织回复并结束本轮。员工回来查苏州或准备对其执行依赖动作时，程序按原 Operation 核对。Java 独立保证已受理工作的可靠执行。

普通写入成功后员工看到实际对象和已确认结果。合法对象被语义误选时仍按端到端失败处理。正式提交只接受已展示卡片的本人点击，并核验对应 Review 和当前版本，按原 Operation 核对结果。

## 单笔申请的业务状态约束

```mermaid
stateDiagram-v2
    state "未绑定草稿" as NoDraft
    state "已有草稿、尚无有效审阅" as Draft
    state "已展示当前版本、等待授权" as Reviewed
    state "已授权、执行中" as Sending
    state "原操作结果未知" as Unknown
    state "当前流程不能提交" as Blocked
    state "有正式实例" as Submitted
    [*] --> NoDraft
    NoDraft --> Draft: 明确续办或首次保存内容
    Draft --> Draft: 查问、补件或修改
    Draft --> Reviewed: 齐全且展示当前版本
    Reviewed --> Reviewed: 仅解释、内容未变
    Reviewed --> Draft: 改稿或撤回排除决定，旧审阅失效
    Reviewed --> Sending: 本人点击该张有效卡片的确认提交按钮
    Sending --> Submitted: 平台确认实例
    Sending --> Draft: 版本冲突或可修正的明确失败
    Sending --> Blocked: 明确拒绝且不能继续
    Sending --> Unknown: 超时或回执丢失
    Unknown --> Submitted: 员工查询或有依赖动作时查到原实例
    Unknown --> Draft: 已证实未发起且旧请求不能生效，员工选择重新审阅
    Blocked --> NoDraft: 流程换版需重新选择
```

待确认期间查询仅按原 Operation 读取。员工明确要继续改稿或重审时，Java 在原提交锁内核实并封闭未发起的预留，原 Review 失效后才放行。迟到包不能启动；已提交或证据仍不足时按原操作处理。[按需关闭](detailed-design.md#on-demand-close)

Unknown 没有直接提交的出边。退出会话不删除草稿；员工暂停沟通与实例是否已发起是不同维度。
