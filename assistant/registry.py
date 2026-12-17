from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

import jsonschema
import rfc8785


class CatalogError(RuntimeError):
    pass


@dataclass(frozen=True)
class CatalogEntry:
    name: str
    source: str
    access: str
    description: str
    java_input: dict[str, Any]
    output: dict[str, Any]
    model_input: dict[str, Any]
    digest: str
    revision: str


LOCAL = "handle_review_request"
_LOCAL_SPEC = json.loads((Path(__file__).resolve().parents[1] /
    "docs/specs/travel-expense-assistant/handle-review-request.contract.json").read_text(encoding="utf-8"))


def local_control(policy, catalog):
    if "get_submission_result" not in catalog or "get_submission_result" not in policy["allowedMcp"]:
        return None
    permitted = policy.get("allowedPurposes", [])
    purposes = [p for p in ("check_submission", "resume_fields", "resume_review")
                if p in permitted and (p == "check_submission" or "review-actions" in policy.get("controlEndpoints", []))]
    if not purposes:
        return None
    schema = copy.deepcopy(_LOCAL_SPEC["modelInputSchema"])
    schema["properties"]["purpose"]["enum"] = purposes
    schema.pop("if")
    schema.pop("then")
    description = "仅限员工明确要求且目标确定。含糊先澄清，不提供提交授权。" + "".join(
        p + " " + _LOCAL_SPEC["purposes"][p] for p in purposes)
    return CatalogEntry(LOCAL, "harness_local", "local", description, {}, {}, schema,
                        ToolRegistry._fingerprint(schema), _LOCAL_SPEC["decision"])


class ToolRegistry:
    def __init__(self, signed_contract_path: str):
        try:
            with open(signed_contract_path, encoding="utf-8") as stream:
                contract = json.load(stream, object_pairs_hook=self._unique_object)
        except (OSError, json.JSONDecodeError, CatalogError) as error:
            raise CatalogError("Signed tool contract cannot be read") from error
        if contract.get("contractVersion") != 1:
            raise CatalogError("Unsupported signed contract version")
        self.signed_version = contract["contractVersion"]
        if not isinstance(contract.get("tools"), list):
            raise CatalogError("Signed tool inventory must be an array")
        self._contract = {
            tool["name"]: tool for tool in contract["tools"]
            if isinstance(tool, dict) and isinstance(tool.get("name"), str)
        }
        if len(self._contract) != len(contract["tools"]):
            raise CatalogError("Duplicate signed tool")
        self._validate_signed()

    @staticmethod
    def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, value in pairs:
            if key in result:
                raise CatalogError("Duplicate key in signed tool contract")
            result[key] = value
        return result

    def _validate_signed(self) -> None:
        names = set(self._contract)
        if len(names) != 11 or any(
            self._contract[name]["access"] != "internal"
            for name in ("submit_reviewed", "get_submission_result")
        ):
            raise CatalogError("Invalid signed MCP inventory")
        for tool in self._contract.values():
            self._validate_schema(tool.get("inputSchema"))
            self._validate_schema(tool.get("outputSchema"))
            if tool["access"] == "guarded":
                self._validate_schema(tool.get("modelInputSchema"))

    @staticmethod
    def _validate_schema(schema: Any) -> None:
        if not isinstance(schema, dict):
            raise CatalogError("Signed tool schema must be an object")
        dialect = schema.get("$schema")
        if dialect is None:
            validator = jsonschema.Draft202012Validator
        elif dialect in {
            "http://json-schema.org/draft-07/schema#",
            "http://json-schema.org/draft-07/schema",
        }:
            validator = jsonschema.Draft7Validator
        elif dialect in {
            "https://json-schema.org/draft/2020-12/schema",
            "https://json-schema.org/draft/2020-12/schema#",
        }:
            validator = jsonschema.Draft202012Validator
        else:
            raise CatalogError("Unsupported JSON Schema dialect")
        validator.check_schema(schema)
        ToolRegistry._validate_local_references(schema)

    @staticmethod
    def _validate_local_references(schema: dict[str, Any]) -> None:
        references = []

        def collect(node: Any) -> None:
            if isinstance(node, dict):
                reference = node.get("$ref")
                if reference is not None:
                    if not isinstance(reference, str) or not reference.startswith("#"):
                        raise CatalogError("External JSON Schema references are not allowed")
                    references.append(reference)
                for value in node.values():
                    collect(value)
            elif isinstance(node, list):
                for value in node:
                    collect(value)

        collect(schema)
        for reference in references:
            fragment = unquote(reference[1:])
            if fragment and not fragment.startswith("/"):
                raise CatalogError("Only JSON Pointer references are supported")
            target: Any = schema
            for raw_part in fragment.split("/")[1:] if fragment else ():
                part = raw_part.replace("~1", "/").replace("~0", "~")
                if isinstance(target, dict) and part in target:
                    target = target[part]
                elif isinstance(target, list) and part.isdigit() and int(part) < len(target):
                    target = target[int(part)]
                else:
                    raise CatalogError("JSON Schema reference target is missing")

    @staticmethod
    def _fingerprint(schema: dict[str, Any]) -> str:
        dialect = schema.get("$schema", "https://json-schema.org/draft/2020-12/schema")
        normalized = copy.deepcopy(schema)
        ToolRegistry._normalize(normalized)
        return hashlib.sha256(rfc8785.dumps([dialect, normalized])).hexdigest()

    @staticmethod
    def _normalize(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                ToolRegistry._normalize(item)
        if not isinstance(node, dict):
            return
        for display in ("title", "description", "examples"):
            node.pop(display, None)
        for keyword in ("properties", "patternProperties", "definitions", "$defs",
                        "dependentSchemas"):
            children = node.get(keyword)
            if isinstance(children, dict):
                for child in children.values():
                    ToolRegistry._normalize(child)
        required = node.get("required")
        if isinstance(required, list):
            node["required"] = sorted(required)
        for keyword in ("allOf", "anyOf", "oneOf", "prefixItems"):
            children = node.get(keyword)
            if isinstance(children, list):
                for child in children:
                    ToolRegistry._normalize(child)
        for keyword in ("items", "contains", "if", "then", "else", "not",
                        "propertyNames", "additionalProperties", "additionalItems",
                        "unevaluatedItems", "unevaluatedProperties"):
            child = node.get(keyword)
            if isinstance(child, (dict, list)):
                ToolRegistry._normalize(child)

    def discover(self, server_tools: list[dict[str, Any]], revision: str,
                 auth_ref: str, *, internal=False) -> list[CatalogEntry]:
        if not isinstance(revision, str) or not revision:
            raise CatalogError("Remote catalog revision is missing")
        remote: dict[str, dict[str, Any]] = {}
        for tool in server_tools:
            name = tool.get("name")
            if not isinstance(name, str) or name in remote:
                raise CatalogError("Invalid or duplicate remote tool name")
            remote[name] = tool
        result = []
        for name, tool in self._contract.items():
            if internal is not None and (tool["access"] == "internal") != internal:
                continue
            found = remote.get(name)
            if found is None:
                continue
            metadata = found.get("_meta") or {}
            if not isinstance(metadata, dict) or metadata.get(
                "com.approvaplat/contractVersion"
            ) != self.signed_version:
                continue
            try:
                actual_input = self._fingerprint(found.get("inputSchema", {}))
                expected_input = self._fingerprint(tool["inputSchema"])
                actual_output = self._fingerprint(found.get("outputSchema", {}))
                expected_output = self._fingerprint(tool["outputSchema"])
            except (TypeError, ValueError, CatalogError):
                continue
            if actual_input != expected_input or actual_output != expected_output:
                continue
            digest = f"{actual_input}.{actual_output}"
            if metadata.get("com.approvaplat/schemaDigest") != digest:
                continue
            result.append(CatalogEntry(
                name=name, source="approval-mcp", access=tool["access"],
                description=tool["description"], java_input=tool["inputSchema"],
                output=tool["outputSchema"],
                model_input=tool.get("modelInputSchema", tool["inputSchema"]),
                digest=digest, revision=revision,
            ))
        return result
