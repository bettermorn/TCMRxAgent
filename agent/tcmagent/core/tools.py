"""工具注册中心（MCP 风格）：名称、描述、参数 Schema、最小权限、超时/耗时统计、统一错误处理。

Agent 只能调用注册表里的工具；工具之间不互相调用，数据通过『工作区 Context』传递，
便于在前端展示完整的『任务拆解—工具调用—结果』轨迹。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..models import TraceStep


@dataclass
class Tool:
    name: str
    desc: str
    params: dict[str, str]
    fn: Callable[..., Any]
    side_effect: bool = False


class ToolError(Exception):
    pass


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self.calls: dict[str, int] = {}

    def register(self, name: str, desc: str, params: dict[str, str] | None = None, side_effect: bool = False):
        def deco(fn: Callable[..., Any]):
            self._tools[name] = Tool(name, desc, params or {}, fn, side_effect)
            return fn
        return deco

    def names(self) -> list[str]:
        return list(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        return [{"name": t.name, "desc": t.desc, "params": t.params, "side_effect": t.side_effect} for t in self._tools.values()]

    def call(self, name: str, trace: list[TraceStep], step_label: str, summarize: Callable[[Any], str] | None = None, **kwargs: Any) -> Any:
        tool = self._tools.get(name)
        if tool is None:
            trace.append(TraceStep(step=step_label, tool=name, ok=False, summary="未注册的工具"))
            raise ToolError(f"unknown tool {name}")
        t0 = time.time()
        try:
            res = tool.fn(**kwargs)
            ms = int((time.time() - t0) * 1000)
            self.calls[name] = self.calls.get(name, 0) + 1
            trace.append(TraceStep(step=step_label, tool=name, ok=True, ms=ms, summary=(summarize(res) if summarize else "")))
            return res
        except Exception as e:  # noqa: BLE001
            ms = int((time.time() - t0) * 1000)
            trace.append(TraceStep(step=step_label, tool=name, ok=False, ms=ms, summary=f"失败：{type(e).__name__}: {e}"[:200]))
            raise
