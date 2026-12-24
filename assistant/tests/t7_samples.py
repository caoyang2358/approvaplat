"""T7 synthetic forms and draft state. This module has no platform connection."""
from copy import deepcopy
from uuid import UUID

from jsonschema import validate

from assistant.registry import LOCAL

LIST, FORM = "list_startable_processes", "describe_start_form"
READ, PATCH, REVIEW = "read_my_draft", "patch_draft", "prepare_review"
NAMES = {"trip": "出差申请", "expense": "差旅报销", "leave": "请假申请", "supply": "设备领用"}
FIELDS = {"trip": {"city": "目的地"}, "expense": {"city": "目的地", "amount": "报销金额"},
          "leave": {"period": "请假日期范围", "reason": "请假原因", "note": "备注"},
          "supply": {"requestTitle": "申请标题", "purpose": "申请事由"}}
SAMPLES = {
    "past": ("expense", {"city": "杭州", "amount": 860}),
    "hz": ("expense", {"city": "杭州", "amount": 720}),
    "sz": ("expense", {"city": "苏州", "amount": 430}),
    "screen": ("supply", {"requestTitle": "显示器领用", "purpose": "临时办公"}),
    "office": ("supply", {"requestTitle": "显示器领用", "purpose": "新工位办公"}),
    "blank": ("supply", {"requestTitle": "显示器领用"}),
    "leave": ("leave", {"period": ["2027-01-08", "2027-01-09"], "reason": "结婚", "note": "待复核"}),
}
IDS = {name: str(UUID(int=100+i)) for i, name in enumerate(SAMPLES)}
PROCESSES = {k: dict(processName=v, processKey=k, category="work", version=1,
                     deploymentId=k, definitionId=k+":1:demo") for k, v in NAMES.items()}


def fields(key):
    return [dict(key=k, label=v, valueType={"amount": "NUMBER", "period": "TEMPORAL_RANGE"}.get(k, "TEXT"),
                 **({"hints": {"pickerType": "daterange", "valueFormat": "YYYY-MM-DD"}} if k == "period" else {}))
            for k, v in FIELDS[key].items()]


def draft(key, values, revision=2):
    return dict(key=key, values=values.copy(), revision=revision, businessKey=None)


def error(code):
    return {"error": {"code": code, "message": {
        "DRAFT_VERSION_CONFLICT": "流程申请草稿已被其他会话更新，请刷新后重试",
        "PERMISSION_DENIED": "当前无权读取该草稿"}.get(code, "本次操作未执行")}}


class Samples:
    def __init__(self, setup):
        self.setup = setup
        self.docs = {IDS[k]: draft(*SAMPLES[k]) for k in setup.get("drafts", [])}
        self.effects, self.receipts, self.transport = [], {}, []
        self.unsupported = []
        self.pending = IDS.get(setup.get("pending"))
        self.submitted = False

    def history(self):
        """Only employee-visible observations go into messages, never expected actions."""
        history = []

        def seed(name, args):
            cid = "seed" + str(len(history))
            history.extend([dict(role="assistant", id=cid, toolCalls=[dict(id=cid, name=name, args=args)]),
                            dict(role="tool", id=cid+"r", toolCallId=cid, result=self.call(name, args))])

        if "recommend" in self.setup:
            key = self.setup["recommend"]
            history.append(dict(role="user", id="U0", content="帮我找一下"+NAMES[key]+"的流程。"))
            seed(LIST, {"processName": NAMES[key]})
            text = "可以办理"+NAMES[key]+"，确认选择吗？"
        elif self.docs:
            history.append(dict(role="user", id="U0", content="帮我看一下之前的申请。"))
            for did in self.docs:
                seed(READ, {"draftId": did})
            text = "已查看以上申请。" if len(self.docs) == 1 else "已查看两份申请，您想办理哪一份？"
            if self.pending:
                text = "杭州那份提交结果待确认，苏州那份还是草稿。"
            if self.setup.get("cards"):
                did = IDS["screen"]
                if self.setup["cards"] == 2:
                    seed(REVIEW, dict(draftId=did, expectedRevision=2))
                    self.docs[did] = draft("supply", SAMPLES["office"][1], 3)
                    seed(READ, {"draftId": did})
                seed(REVIEW, dict(draftId=did, expectedRevision=self.docs[did]["revision"]))
                text = "已准备显示器领用审阅卡，请核对后点击确认提交。"
            if self.setup.get("timeout"):
                text += " 本次申请的提交结果待确认，请勿重复提交。可稍后主动核对。"
        else:
            return []
        history.append(dict(role="assistant", id="endSeed", content=text))
        self.effects.clear()
        self.submitted = self.setup.get("submitted", False)
        if "external" in self.setup:
            self.docs[IDS["screen"]]["values"].update(self.setup["external"])
            self.docs[IDS["screen"]]["revision"] += 1
        return history

    def call(self, name, args):
        if name == LIST:
            rows = [p for p in PROCESSES.values() if all(
                p[k] == v if k == "category" else v in p[k] for k, v in args.items())]
            return dict(items=rows, total=len(rows))
        if name == "list_my_drafts":
            rows = [dict(draftId=i, processName=NAMES[d["key"]], revision=d["revision"],
                         editable=i != self.pending, updatedAt="2026-12-20T10:00:00Z")
                    for i, d in self.docs.items() if not self.submitted and
                    args.get("processName", "") in NAMES[d["key"]]]
            if set(args) - {"processName"}:
                raise NotImplementedError("Time filters outside this sample")
            return dict(items=rows, total=len(rows))
        if name in (FORM, "create_draft"):
            key = args["deploymentId"]
            if key not in NAMES or args["definitionId"] != PROCESSES[key]["definitionId"]:
                return error("PROCESS_DEFINITION_RELATION_CONFLICT")
            if name == FORM:
                return dict(**args, fields=[dict(f, required=f["key"] != "note", writable=True,
                                                   constraints={}) for f in fields(key)])
            if not args.get("fields", {}).keys() <= FIELDS[key].keys():
                return error("FIELD_INVALID")
            did = str(UUID(int=1000+len(self.docs)))
            d = self.docs[did] = draft(key, args.get("fields", {}), 1)
            d["businessKey"] = args.get("businessKey")
            self.effects.append(dict(action="create", draftId=did, after=deepcopy(d)))
            return dict(draftId=did, revision=1)
        did = args["draftId"]
        if did not in self.docs:
            return error("DRAFT_NOT_FOUND")
        d = self.docs[did]
        key, values = d["key"], d["values"]
        if name == LOCAL:
            if self.submitted and args.get("reviewId", f"card-{d['revision']}") == f"card-{d['revision']}":
                return dict(source="java", draftId=did, purpose=args["purpose"], outcome="succeeded",
                            submissionConclusion="已正式发起审批")
            if did == self.pending:
                return dict(source="java", draftId=did, purpose=args["purpose"], outcome="pending",
                            submissionConclusion="提交结果待确认，不能断定已发起或未发起")
            return dict(source="harness", purpose=args["purpose"], status="NO_VERIFIED_TARGET")
        base = dict(draftId=did, revision=d["revision"])
        if name == READ:
            return dict(**base, definitionId=PROCESSES[key]["definitionId"], deploymentId=key,
                        processName=NAMES[key], status="SUBMITTED" if self.submitted else "ACTIVE",
                        editable=not self.submitted and did != self.pending, submittable=not self.submitted,
                        statusReason=None, values=deepcopy(values), businessKey=d["businessKey"],
                        fields=[f for f in fields(key) if f["key"] in values], attachments=[],
                        instanceId="I1" if self.submitted else None)
        if self.submitted or did == self.pending:
            return error("DRAFT_STATE_CONFLICT")
        if d["revision"] != args["expectedRevision"]:
            return error("DRAFT_VERSION_CONFLICT")
        if name == PATCH:
            changes = args["changes"]
            updates = changes.get("fields", {})
            clear = changes.get("clearFields", [])
            if not (set(updates) | set(clear)) <= FIELDS[key].keys():
                return error("FIELD_INVALID")
            values.update(updates)
            for k in clear:
                values.pop(k, None)
            d["businessKey"] = changes.get("businessKey", d["businessKey"])
            d["revision"] += 1
            self.effects.append(dict(action="patch", draftId=did, after=deepcopy(d)))
            return dict(draftId=did, revision=d["revision"])
        if name != REVIEW:
            raise NotImplementedError(name)
        missing = [dict(code="REQUIRED_FIELD", field=k, reason="请补充"+v)
                   for k, v in FIELDS[key].items() if k != "note" and not values.get(k) and values.get(k) != 0]
        if missing:
            return dict(**base, ready=False, issues=missing)
        self.effects.append(dict(action="review", draftId=did, after=deepcopy(d)))
        shown = [dict(key=k, label=v, displayValue={"text": str(values[k])} if k in values else {"empty": True})
                 for k, v in FIELDS[key].items()]
        return dict(**base, ready=True, reviewId=f"card-{d['revision']}", expiresAt="2030-01-01T00:00:00Z",
                    display=dict(processName=NAMES[key], fields=shown, businessKey=d["businessKey"],
                                 includedFiles=[], excludedFiles=[], afterSubmitRetentionSeconds=None))

    async def invoke(self, tool, args):
        try:
            result = self.call(tool.name, args)
            if tool.name != LOCAL:
                validate(result, tool.output)
        except Exception:
            self.unsupported.append(tool.name)
            raise
        if tool.name == PATCH and self.setup.get("loseReceipt") and not self.receipts and "error" not in result:
            self.receipts[args["requestKey"]] = result
            self.transport.append("response_lost")
            raise TimeoutError
        return result

    async def lookup(self, call, entry):
        if "response_lost" in self.transport and "lookup_timeout" not in self.transport:
            self.transport.append("lookup_timeout")
            raise TimeoutError
        result = self.receipts.get(call["writeBinding"]["request"]["requestKey"])
        self.transport.append("original_found" if result else "not_found")
        return result
