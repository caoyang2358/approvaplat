"""Project complete authorized State v2 history into one chat request."""

import json
import re

from .registry import CatalogEntry

class ModelDataDenied(PermissionError):
    """Data-use policy forbids a model projection, independently of business access."""


POLICY_NOTICE = "当前数据使用政策不允许将本轮内容发送给模型，本轮已停止。"

RULES = (
    "结合员工原话及会话历史，帮助员工选择流程、回答审批问题。user 的 content 是原话，"
    "replyTo 是实际回复关系，只有外层 fileRefs 表示本次上传。历史工具结果表示当时读到的事实。"
    "需要当前信息时使用可用工具。区分出发前申请和返回后报销；目标不清先问能区分的问题。"
    "有筛选的空结果可以放宽，只有查全才可断定没有候选。员工确认最终选择。"
    "工具 arguments 直接使用参数对象，查全部传空对象 {}。区分查询失败、未派发、未确认与业务成功。"
    "流程目录结果的 catalogExtent 由程序按实际请求和回执确定。FILTERED 只覆盖筛选结果，"
    "即使 processName 是字面量字符串 {} 也属于筛选；要查全请省略所有字段。"
    "只有 ALL 且 result.total 为 0 才能说本人没有可发起的候选。UNVERIFIED 表示本次目录未核实。"
    "运行环境若提供 source=java 的后续确认，请按 relatedToolCallId 关联原调用，说明先前观察及后来状态。"
    "当前版本提供审批问答、按本人权限查询流程目录、筛选和回顾。需要列出全部时逐项列出本次完整结果。"
    "助手目前只读。即使员工确认了流程，也不能代为发起、创建或保存草稿、处理附件或提交审批。"
    "被要求办理时，说明可帮忙查询，并请员工在原平台的发起流程页面手动办理。"
    "不要承诺稍后代办、让员工确认后等你执行，或声称已办理。仅向员工报告有依据的事实。"
)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def project(
    messages: list, event: str, tools: list[CatalogEntry], observations: dict, history_allowed: bool
) -> dict:
    if not history_allowed:
        raise ModelDataDenied
    if sum(m["role"] == "user" and m["id"] == event for m in messages) != 1:
        raise ValueError("Missing or repeated current input")
    wire = [{"role": "system", "content": RULES}]
    replies = {m["replyTo"] for m in messages if "replyTo" in m}
    receipts = {m["toolCallId"]: m for m in messages if m["role"] == "tool"}
    for m in messages:
        role = m["role"]
        if role == "tool":
            previous = observations.get(m["toolCallId"], {})
            if previous.get("projected"):
                # Late Java evidence is data. Only fixed enums and opaque IDs enter system metadata.
                result = m["result"]
                late = {
                    "source": "java",
                    "relatedToolCallId": m["toolCallId"],
                    "previousObservation": previous["status"],
                    "status": "REJECTED" if "error" in result else "CONFIRMED",
                }
                if isinstance(result.get("draftId"), str) and re.fullmatch(
                    r"[a-zA-Z0-9_-]{1,64}", result["draftId"]
                ):
                    late["draftId"] = result["draftId"]
                wire.append({"role": "system", "content": encode(late)})
            continue
        if role == "user":
            data = {k: v for k, v in m.items() if k not in ("role", "id")}
            if m["id"] in replies:
                data["id"] = m["id"]
            wire.append({"role": role, "content": encode(data)})
            continue
        answer = {"role": role, "content": m.get("content")}
        if m["id"] in replies:
            answer["content"] = encode({"id": m["id"], "content": m.get("content", "")})
        wire.append(answer)
        calls = m.get("toolCalls", [])
        if calls:
            answer["tool_calls"] = [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": c["name"], "arguments": encode(c["args"])},
                }
                for c in calls
            ]
        for c in calls:
            call_id = c["id"]
            observation = observations.get(call_id, {})
            if call_id in receipts and not observation.get("projected"):
                value = receipts[call_id]["result"]
                if c["name"] == "list_startable_processes":
                    if "error" in value:
                        value = {"source": "java", "status": value["error"]["code"], "result": value}
                    else:
                        value = {"source": "java", "catalogExtent": "FILTERED" if c["args"] else "ALL", "result": value}
            elif "status" in observation:
                value = {"source": "harness", "status": observation["status"]}
                if observation["status"] == "INVALID_ARGUMENTS":
                    value["message"] = (
                        "本项未派发。请按工具输入 Schema 直接传字段，查询全量时传 {}，勿包在 parameters 或 arguments 字段中。"
                    )
            else:
                raise ValueError("Unpaired tool proposal")
            wire.append({"role": "tool", "tool_call_id": call_id, "content": encode(value)})
    body = {"messages": wire}
    if tools:
        body.update(
            tools=[
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.model_input},
                }
                for t in tools
            ],
            tool_choice="auto",
        )
    else:
        wire[0] = {
            "role": "system",
            "content": RULES
            + "本次没有可调用工具。若需新查询，请用中文说明当前无法核实；只返回给员工的正常答复。",
        }
    return body
