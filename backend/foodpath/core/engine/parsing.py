"""Lenient JSON / tool-call parsing (port of rclup.roles). Every role emits a Qwen-style tool call; adapters that
receive structured tool use (Bedrock Converse) render it back to `<tool_call>` text so this is the single parser."""
from __future__ import annotations

import json
import re

TOOL_BLOCK = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def repair_json(text: str) -> str:
    """Close unbalanced brackets (truncation) and fix a missing ']' before a top-level key."""
    out, stack, in_str, esc = [], [], False, False
    for ch in text:
        out.append(ch)
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "[{":
            stack.append(ch)
        elif ch in "]}":
            if stack and ((ch == "]" and stack[-1] == "[") or (ch == "}" and stack[-1] == "{")):
                stack.pop()
            elif stack and stack[-1] == "[" and ch == "}":
                # a '}' while a list is open: the model forgot ']' -> close the list first
                out.insert(len(out) - 1, "]")
                stack.pop()
                if stack and stack[-1] == "{":
                    stack.pop()
    if in_str:
        out.append('"')
    while stack:
        out.append("]" if stack.pop() == "[" else "}")
    return "".join(out)


def _fix_common_slips(text: str) -> str:
    text = re.sub(r'\{\s*"(unknown|none|empty)"\s*\}', r'"\1"', text)
    text = re.sub(r",\s*([\]}])", r"\1", text)
    text = re.sub(r"\}\s*,\s*\"sources\"\s*:\s*(\[[^\]]*\])\s*\}?\s*\]", lambda m: "}], \"sources\": " + m.group(1), text)
    return text


def parse_json_object(text: str):
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
    start = text.find("{")
    if start < 0:
        return None
    body = text[start:]
    fixed = _fix_common_slips(body)
    for candidate in (body, fixed, repair_json(body), repair_json(fixed)):
        try:
            obj, _ = json.JSONDecoder().raw_decode(candidate)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return _salvage_truncated(fixed)


def _salvage_truncated(body: str, max_cuts: int = 80):
    """Last resort for an output cut off by the token limit: step back to the last structural boundary before the cut,
    drop the unfinished element, close the brackets and parse again."""
    cuts, in_str, esc = [], False, False
    for i, ch in enumerate(body):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in ",:":
            cuts.append(i)
    for pos in reversed(cuts[-max_cuts:]):
        head = body[:pos]
        if body[pos] == ":":
            q = head.rstrip().rfind('"', 0, len(head.rstrip()) - 1)
            head = head[:q] if q > 0 else head
            head = head.rstrip().rstrip(",")
        try:
            obj, _ = json.JSONDecoder().raw_decode(repair_json(re.sub(r",\s*$", "", head)))
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def parse_tool_calls(text: str) -> list[tuple[str, dict]]:
    """All <tool_call> blocks as (name, arguments); falls back to a bare JSON object."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    calls = []
    for m in TOOL_BLOCK.finditer(text):
        obj = parse_json_object(m.group(1))
        if isinstance(obj, dict) and isinstance(obj.get("arguments"), dict) and isinstance(obj.get("name"), str):
            calls.append((obj["name"], obj["arguments"]))
    if calls:
        return calls
    obj = parse_json_object(text)
    if isinstance(obj, dict) and isinstance(obj.get("arguments"), dict) and isinstance(obj.get("name"), str):
        return [(obj["name"], obj["arguments"])]
    if isinstance(obj, dict):
        return [("__bare__", obj)]
    return []


def tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required}}}


def tool_call_text(name: str, arguments: dict) -> str:
    return "<tool_call>\n" + json.dumps({"name": name, "arguments": arguments}, ensure_ascii=False) + "\n</tool_call>"
