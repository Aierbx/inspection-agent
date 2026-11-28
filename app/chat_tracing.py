import asyncio
from contextlib import contextmanager
from contextvars import ContextVar

from langfuse import propagate_attributes

record_trace_payloads = ContextVar("record_trace_payloads", default=True)
executed_tool_names = ContextVar("executed_tool_names", default=None)


def observation_trace_id(span) -> str | None:
    trace_id = getattr(span, "trace_id", None)
    return trace_id if isinstance(trace_id, str) and trace_id else None


@contextmanager
def trace_operation(client, name, as_type, input, metadata, **kwargs):
    if client is None:
        yield None
        return

    with client.start_as_current_observation(
        name=name, as_type=as_type, input=input if record_trace_payloads.get() else None, metadata=metadata, **kwargs
    ) as span:
        try:
            yield span
        except BaseException as error:
            cancelled = isinstance(error, (asyncio.CancelledError, GeneratorExit))
            span.update(
                level="WARNING" if cancelled else "ERROR",
                status_message=str(error) or type(error).__name__,
                metadata={
                    **metadata,
                    "error_type": type(error).__name__,
                    "status": "cancelled" if cancelled else "error",
                },
            )
            raise


@contextmanager
def trace_chat_request(request, name, session_id, messages, metadata):
    metadata = {**metadata, "execution_source": getattr(request, "headers", {}).get("x-execution-source", "user")}
    client = getattr(request.app.state, "langfuse", None)
    if client is None:
        yield None
        return
    with propagate_attributes(session_id=session_id):
        with trace_operation(
            client, name, "span", messages, metadata
        ) as span:
            yield span
