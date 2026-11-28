from typing import Annotated, Literal
from contextlib import aclosing, nullcontext

from fastapi import APIRouter, HTTPException, Path, Request
from app.schemas import AgentRequest, ChatResponse
from app.agent.loop import agent_loop, agent_loop_stream
from app.canvas_chat import CanvasTurn, active_turns, update_reference
from app.report_store import ReportStore
from starlette.responses import StreamingResponse
from app.session_store import create_session, session_exists, load_history, save_messages
from app.chat_context import build_chat_context
from app.chat_tracing import observation_trace_id, trace_chat_request
from app.prompts import SYSTEM_PROMPT
from app.agent.tools import get_tool_schema
from weakref import WeakValueDictionary
from app.runtime_instructions import InstructionInput, InstructionStore, InstructionRejected, InstructionPending

import asyncio
import json
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])
session_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def get_session_lock(session_id: str) -> asyncio.Lock:
    lock = session_locks.get(session_id)
    if lock is None:
        lock = asyncio.Lock()
        session_locks[session_id] = lock
    return lock


async def prepare_session(session_id: str | None) -> str:
    if session_id is None:
        return await asyncio.to_thread(create_session)
    if not await asyncio.to_thread(session_exists, session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    return session_id


async def resolve_session(req: AgentRequest, request: Request) -> str:
    if req.session_id is None and req.request_id:
        store = ReportStore(request.app.state.settings.SESSION_DB_PATH)
        existing = await asyncio.to_thread(store.turn, req.request_id)
        if existing and existing["session_id"]:
            return await prepare_session(existing["session_id"])
    return await prepare_session(req.session_id)


def prepare_context(history: list[dict], new_messages: list[dict], request: Request, turn=None):
    settings = request.app.state.settings
    try:
        return build_chat_context(
            history,
            turn.messages(new_messages) if turn else new_messages,
            SYSTEM_PROMPT,
            get_tool_schema(),
            settings.CHAT_HISTORY_MAX_TURNS,
            settings.CHAT_CONTEXT_TOKEN_BUDGET,
        )
    except ValueError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error


@router.post("/turns/{request_id}/cancel")
async def cancel_turn(request_id: Annotated[str, Path(pattern=r"^[a-fA-F0-9-]{32,36}$")], request: Request):
    store = ReportStore(request.app.state.settings.SESSION_DB_PATH)
    row = await asyncio.to_thread(store.cancel_turn, request_id)
    turn = active_turns.get(request_id)
    if turn is not None and turn.task is not None and row["status"] == "cancelled" and not turn.stop_requested:
        turn.stop_requested = True
        turn.task.cancel()
    return {"status": row["status"], "report_updated": update_reference(row)}


@router.post('/turns/{request_id}/instructions',status_code=202)
async def add_turn_instruction(request_id: Annotated[str,Path(pattern=r'^[a-fA-F0-9-]{32,36}$')], body:InstructionInput, request:Request):
    store=InstructionStore(request.app.state.settings.SESSION_DB_PATH)
    await asyncio.to_thread(store.init)
    try:
        row=await asyncio.to_thread(store.add,'chat',request_id,body.content,body.scope,body.instruction_id)
    except InstructionRejected as error:
        raise HTTPException(error.status,str(error)) from None
    return {'status':'accepted','request_id':request_id,'revision':row['revision']}


def sse(event):
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


async def heartbeat_events(events,interval=10):
    queue=asyncio.Queue(maxsize=8)
    async def pump():
        try:
            async with aclosing(events):
                async for event in events:
                    await queue.put((event,None))
        except Exception as error:
            await queue.put((None,error))
        else:
            await queue.put((None,None))
    task=asyncio.create_task(pump())
    try:
        while True:
            try: event,error=await asyncio.wait_for(queue.get(),timeout=interval)
            except TimeoutError:
                yield {'type':'heartbeat'}
                continue
            if event is None:
                if error: raise error
                return
            yield event
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)


async def committed_chat_stream(request,messages,turn,generated_messages,strategy):
    for attempt in range(3):
        retry=False
        async with aclosing(agent_loop_stream(
            client=request.app.state.llm_client,model_name=request.app.state.model_name,messages=messages,
            max_steps=request.app.state.max_steps,mode='final_stream' if strategy=='A' else 'all_stream',
            output_messages=generated_messages,langfuse_client=getattr(request.app.state,'langfuse',None),
        )) as events:
            async for event in events:
                if event['type']=='done':
                    try:
                        event['_committed_update']=await turn.finish() if turn else None
                    except InstructionPending:
                        if attempt==2:
                            raise HTTPException(409,'补充指令过于频繁，请另开一轮。') from None
                        messages=[*messages,*generated_messages]
                        generated_messages.clear()
                        retry=True
                        yield {'type':'instructions_applied','revision':turn.inbox.latest()}
                        break
                yield event
        if not retry:
            return


@router.post("", response_model=ChatResponse)
async def chat(req: AgentRequest, request: Request):
    session_id = await resolve_session(req, request)
    turn = await CanvasTurn.start(req, request, session_id)
    if turn and turn.replay:
        return ChatResponse(reply="此轮已停止或完成。", steps=0, session_id=turn.replay["session_id"],
                            report_updated=update_reference(turn.replay))
    new_messages = [m.model_dump() for m in req.messages]
    metadata = {"model": request.app.state.model_name}
    if turn:
        metadata.update(request_id=turn.request_id, report_id=req.report_id, version_id=req.version_id)
    with (turn.bind() if turn else nullcontext()), trace_chat_request(
        request, "chat", session_id, new_messages, metadata
    ) as span:
        try:
            async with get_session_lock(session_id):
                if turn and (await asyncio.to_thread(turn.store.turn, turn.request_id))["status"] == "cancelled":
                    return ChatResponse(reply="本轮已停止。", steps=0, session_id=session_id)
                history = await asyncio.to_thread(load_history, session_id)
                messages = prepare_context(history, new_messages, request, turn)
                generated_messages = []
                for finish_attempt in range(3):
                    reply, steps, _ = await agent_loop(
                        client=request.app.state.llm_client, model_name=request.app.state.model_name,
                        messages=messages, max_steps=request.app.state.max_steps, mode="chat",
                        output_messages=generated_messages, langfuse_client=getattr(request.app.state, "langfuse", None),
                    )
                    try:
                        updated = await turn.finish() if turn else None
                        break
                    except InstructionPending:
                        if finish_attempt == 2:
                            raise HTTPException(409,'补充指令过于频繁，请另开一轮。') from None
                        messages = [*messages,*generated_messages]
                        generated_messages = []
                if generated_messages:
                    saved = turn.history_messages(new_messages, generated_messages, updated) if turn else new_messages + generated_messages
                    await asyncio.to_thread(save_messages, session_id, saved)
                if span is not None:
                    span.update(output=reply if not turn or not turn.report else updated,
                                metadata={**metadata, "steps": steps, "report_updated": bool(updated)})
        except asyncio.CancelledError:
            if not turn or not turn.stop_requested:
                raise
            row = await asyncio.to_thread(turn.store.turn, turn.request_id)
            return ChatResponse(reply="本轮已停止。", steps=0, session_id=session_id,
                                trace_id=observation_trace_id(span), report_updated=update_reference(row))
        finally:
            if turn:
                await asyncio.shield(turn.close())
    return ChatResponse(reply=reply, steps=steps, session_id=session_id, trace_id=observation_trace_id(span),
                        report_updated=updated)

# @router.post("/stream")
# async def chat_sse(req: AgentRequest, request: Request):
#     async def generate():
#         try:
#             async for chunk in chat_stream(
#                         client=request.app.state.llm_client,
#                         model_name=request.app.state.model_name,
#                         messages = [m.model_dump() for m in req.messages]
#                     ):
#                 yield f"data: {json.dumps({'delta': chunk}, ensure_ascii=False)}\n\n"
#
#             yield f"data: [DONE]\n\n"
#         except Exception as e:
#             yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"
#
#     return StreamingResponse(
#         generate(),
#         media_type="text/event-stream",
#     )

@router.post("/stream")
async def chat_sse(
    req: AgentRequest, request: Request, strategy: Literal["A", "B"] = "B"
):
    session_id = await resolve_session(req, request)
    turn = await CanvasTurn.start(req, request, session_id)
    lock = get_session_lock(session_id)
    new_messages = [m.model_dump() for m in req.messages]

    async def generate_locked():
        try:
            metadata = {"model": request.app.state.model_name, "strategy": strategy}
            if turn:
                metadata.update(request_id=turn.request_id, report_id=req.report_id, version_id=req.version_id)
            with (turn.bind() if turn else nullcontext()), trace_chat_request(
                request, "chat-stream", session_id, new_messages, metadata
            ) as span:
                history = await asyncio.to_thread(load_history, session_id)
                messages = prepare_context(history, new_messages, request, turn)
                session_event = {"type": "session", "session_id": session_id}
                if trace_id := observation_trace_id(span):
                    session_event["trace_id"] = trace_id
                if turn:
                    session_event["request_id"] = turn.request_id
                yield f"data: {json.dumps(session_event, ensure_ascii=False)}\n\n"
                generated_messages = []
                steps = 0
                async with aclosing(heartbeat_events(committed_chat_stream(request,messages,turn,generated_messages,strategy))) as agent_events:
                    async for event in agent_events:
                        if event["type"] == "step":
                            steps = event["step"]
                        if event["type"] == "error" and span is not None:
                            span.update(
                                level="ERROR",
                                status_message=event.get("message", "Agent execution failed"),
                                metadata={**metadata, "steps": steps, "error_type": "AgentError"},
                            )
                        if event["type"] == "done":
                            updated = event.pop('_committed_update',None)
                            saved = turn.history_messages(new_messages, generated_messages, updated) if turn else new_messages + generated_messages
                            await asyncio.to_thread(
                                save_messages, session_id, saved
                            )
                            if span is not None:
                                span.update(
                                    output=updated if turn and turn.report else generated_messages[-1]["content"],
                                    metadata={**metadata, "steps": event["steps"], "report_updated": bool(updated)},
                                )
                        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except HTTPException as error:
            event = {"type": "error", "message": error.detail}
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception:
            logger.exception("流式聊天执行失败，session_id=%s", session_id)
            error = {"type": "error", "message": "生成回答时错误"}
            yield f"data: {json.dumps(error, ensure_ascii=False)}\n\n"

    async def generate():
        if turn and turn.replay:
            if turn.replay["session_id"]:
                yield sse({"type": "session", "session_id": turn.replay["session_id"], "request_id": turn.request_id})
            if update := update_reference(turn.replay):
                yield sse({"type": "report_updated", **update})
            yield sse({"type": "done", "steps": 0, "status": turn.replay["status"]})
            return
        try:
            async with lock:
                if turn and (await asyncio.to_thread(turn.store.turn, turn.request_id))["status"] == "cancelled":
                    yield sse({"type": "done", "steps": 0, "status": "cancelled"})
                    return
                async with aclosing(generate_locked()) as events:
                    async for chunk in events:
                        yield chunk
        except asyncio.CancelledError:
            if not turn or not turn.stop_requested:
                raise
            if update := update_reference(await asyncio.to_thread(turn.store.turn, turn.request_id)):
                yield sse({"type": "report_updated", **update})
            yield sse({"type": "done", "steps": 0, "status": "cancelled"})
        finally:
            if turn:
                await asyncio.shield(turn.close())

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
    )
