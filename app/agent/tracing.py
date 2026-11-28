import asyncio
import json
from functools import wraps

from app.agent.tools import dispatch_tool
from app.chat_tracing import record_trace_payloads, trace_operation, executed_tool_names


def record_generation(span, output=None, usage=None):
    if span is None:
        return
    fields = {}
    if output is not None and record_trace_payloads.get():
        fields["output"] = output
    if usage is not None:
        fields["usage_details"] = {
            key: value
            for key, value in (
                ("input", getattr(usage, "prompt_tokens", None)),
                ("output", getattr(usage, "completion_tokens", None)),
                ("total", getattr(usage, "total_tokens", None)),
            )
            if value is not None
        }
    span.update(**fields)


def trace_tool(function):
    @wraps(function)
    async def traced(name, raw_arguments, timeout, langfuse_client, step):
        if (names := executed_tool_names.get()) is not None:
            names.append(name)
        metadata = {"step": step}
        with trace_operation(langfuse_client, name, "tool", raw_arguments, metadata) as span:
            result = await function(name, raw_arguments, timeout, span)
            if span is not None:
                success = result.get("success", result.get("found", True))
                fields = {"metadata": {**metadata, "success": success}}
                if record_trace_payloads.get() or name == "update_report":
                    fields["output"] = result
                span.update(**fields)
                if not success:
                    span.update(level="ERROR", status_message=result.get("error", result.get("message", "Tool failed")))
            return result
    return traced


@trace_tool
async def execute_tool(name, raw_arguments, timeout, span):
    try:
        arguments = json.loads(raw_arguments)
        if span is not None and record_trace_payloads.get():
            span.update(input=arguments)
        # Report writes use their own version and cancellation checks. The turn owns their lifetime.
        if name == "update_report":
            return await dispatch_tool(name, arguments)
        return await asyncio.wait_for(dispatch_tool(name, arguments), timeout=timeout)
    except json.JSONDecodeError:
        return {"success": False, "error": "invalid_tool_arguments_json"}
    except asyncio.TimeoutError:
        return {"success": False, "error": "tool_timeout"}
