"""DeepSeek Chat Completions protocol probe. No workflow service or real employee data.

Use --live to send the synthetic conversations to api.deepseek.com with DEEPSEEK_API_KEY.
Default mode captures the actual SDK HTTP requests on loopback and returns fixtures.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from threading import Thread

from openai import APIError, OpenAI, __version__


MODEL = "deepseek-flash"
RULE = {"role": "system", "content": "本次只测试虚构草稿。区分尚未确认与成功。分别说明相关草稿的结果，不重复建稿。"}
NAMES = ("test_hangzhou", "test_suzhou")


def tool(name):
    return {"type": "function", "function": {"name": name, "description": "取得该城市的虚构测试操作。",
            "parameters": {"type": "object", "properties": {}}}}


def result(call_id, outcome, draft_id=None):
    payload = {"source": "harness" if outcome == "UNKNOWN" else "java", "status": outcome}
    if draft_id is not None:
        payload["draftId"] = draft_id
    return {"role": "tool", "tool_call_id": call_id, "content": json.dumps(payload)}


@contextmanager
def loopback(captured):
    class Capture(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            captured.append(body)
            functions = [t["function"]["name"] for t in body.get("tools", [])]
            answer = {"role": "assistant", "content": "Local fixture response"}
            if functions:
                answer.update(content=None, tool_calls=[
                    {"id": f"call_{name}", "type": "function", "function": {"name": name, "arguments": "{}"}}
                    for name in functions
                ])
            wire = json.dumps({"id": "local-test", "model": MODEL, "created": 1, "object": "chat.completion",
                               "choices": [{"index": 0, "message": answer,
                                            "finish_reason": "tool_calls" if functions else "stop"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(wire)))
            self.end_headers()
            self.wfile.write(wire)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Capture) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def exercise(client, local_capture=None):
    def send(messages, **kwargs):
        raw = client.chat.completions.with_raw_response.create(
            model=MODEL, messages=messages, max_tokens=220, stream=False,
            extra_body={"thinking": {"type": "disabled"}}, **kwargs)
        completion = raw.parse()
        if local_capture is None:
            print("response", raw.status_code, completion.model, completion.choices[0].finish_reason)
        return completion.choices[0].message

    def begin(names):
        prompt = "请在同一个工具调用批次中调用这些测试工具，每个恰好一次：" + "、".join(names)
        history = [RULE, {"role": "user", "content": prompt}]
        answer = send(history, tools=[tool(n) for n in names])
        calls = answer.tool_calls or []
        if local_capture is None:
            print("model tool calls", [(c.function.name, c.id) for c in calls])
        if Counter(c.function.name for c in calls) != Counter(names) or len({c.id for c in calls}) != len(calls):
            return None, None
        turn = {"role": "assistant", "content": answer.content,
                "tool_calls": [c.model_dump(exclude_none=True) for c in calls]}
        return history + [turn], {c.function.name: c.id for c in calls}

    def probe(label, messages, expected_counts):
        start = len(local_capture) if local_capture is not None else None
        try:
            answer = send(messages)
        except APIError as exc:
            print(label, type(exc).__name__, getattr(exc, "status_code", None))
            return None
        if local_capture is not None:
            assert len(local_capture) == start + 1
            wire = local_capture[-1]["messages"]
            assert wire == messages
            seen = Counter(m["tool_call_id"] for m in wire if m["role"] == "tool")
            assert seen == expected_counts, (seen, expected_counts)
        print(label, "local HTTP capture" if local_capture is not None else "DeepSeek accepted",
              answer.content if local_capture is None else dict(expected_counts))
        return {"role": "assistant", "content": answer.content or ""}

    one, ids = begin(NAMES[:1])
    if one is None:
        print("single: no expected model tool call; dependent scenarios not exercised")
    else:
        cid = ids[NAMES[0]]
        success = result(cid, "SUCCESS", "D001")
        unknown = result(cid, "UNKNOWN")
        probe("normal", one + [success], {cid: 1})
        pending = one + [unknown]
        told = probe("unknown", pending, {cid: 1})
        if told is not None:
            # The test environment message uses a fixed enum and opaque test identifiers only.
            event = json.dumps({"source": "java", "relatedToolCallId": cid, "status": "SUCCESS", "draftId": "D001"})
            later = pending + [
                told,
                {"role": "user", "content": "苏州那笔先放一放。"},
                {"role": "assistant", "content": "好的，苏州这笔先放一放。"},
                {"role": "system", "content": "Trusted recovery metadata: " + event},
                {"role": "user", "content": "杭州上次是什么状态？后来确认了什么，草稿号是多少？"},
            ]
            probe("recovery", later, {cid: 1})
        question = {"role": "user", "content": "现在知道什么？"}
        probe("negative_missing", one + [question], {})
        probe("negative_duplicate", one + [unknown, success, question], {cid: 2})

    both, ids = begin(NAMES)
    if both is None:
        print("batch: model did not return both calls in one assistant message; unverified")
    else:
        replies = [result(c["id"], "UNKNOWN") if c["function"]["name"] == NAMES[0]
                   else result(c["id"], "SUCCESS", "D002") for c in both[-1]["tool_calls"]]
        probe("batch", both + replies, {cid: 1 for cid in ids.values()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    live = parser.parse_args().live
    print("SDK", __version__, "model", MODEL, "mode", "live" if live else "loopback")
    if live:
        if not os.environ.get("DEEPSEEK_API_KEY"):
            parser.exit(2, "DEEPSEEK_API_KEY is not configured. No remote request sent.\n")
        with OpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url="https://api.deepseek.com",
                    timeout=30, max_retries=0) as client:
            try:
                exercise(client)
            except APIError as exc:
                parser.exit(1, f"Live request stopped: {type(exc).__name__} HTTP {getattr(exc, 'status_code', None)}\n")
    else:
        captured = []
        with loopback(captured) as url, OpenAI(api_key="local-fixture-only", base_url=url,
                                               timeout=10, max_retries=0) as client:
            exercise(client, captured)
        print("HTTP requests captured:", len(captured))
