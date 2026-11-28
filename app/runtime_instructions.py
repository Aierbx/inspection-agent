"""Bounded, durable user steering. Never edit an in-flight model payload."""
from contextlib import closing
from contextvars import ContextVar
import json
import sqlite3
from uuid import uuid4

from pydantic import BaseModel, Field
from typing import Literal

current_instructions = ContextVar('runtime_instructions',default=None)


class InstructionPending(Exception):
    """The accepted instruction revision changed before a result could commit."""


class InstructionRejected(Exception):
    def __init__(self,message,status=409):
        super().__init__(message)
        self.status=status


class InstructionInput(BaseModel):
    content: str = Field(min_length=1,max_length=2000)
    scope: Literal['auto','wording','replan'] = 'auto'
    instruction_id: str | None = Field(default=None,pattern=r'^[a-fA-F0-9-]{32,36}$')


def revision_in(connection,kind,target):
    return connection.execute('SELECT COALESCE(MAX(revision),0) FROM task_instructions WHERE kind=? AND target=?',
                              (kind,target)).fetchone()[0]


def check_revision(connection,kind,target,expected):
    if expected is not None and revision_in(connection,kind,target) != expected:
        raise InstructionPending('有新补充指令，需应用后再保存。')


class InstructionStore:
    def __init__(self,path):
        self.path=path

    def connect(self):
        connection=sqlite3.connect(self.path,timeout=10)
        connection.row_factory=sqlite3.Row
        return closing(connection)

    def init(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as conn,conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS task_instructions (
                kind TEXT NOT NULL, target TEXT NOT NULL, revision INTEGER NOT NULL,
                content TEXT NOT NULL, scope TEXT NOT NULL, client_id TEXT NOT NULL,
                PRIMARY KEY(kind,target,revision), UNIQUE(kind,target,client_id))''')

    def add(self,kind,target,content,scope='auto',client_id=None):
        content=content.strip()
        if not content or len(content)>2000:
            raise InstructionRejected('补充指令须为 1–2000 字。',422)
        client_id=client_id or uuid4().hex
        with self.connect() as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            prior=conn.execute('SELECT * FROM task_instructions WHERE kind=? AND target=? AND client_id=?',
                               (kind,target,client_id)).fetchone()
            if prior:
                if prior['content']!=content or prior['scope']!=scope:
                    raise InstructionRejected('同一补充指令 ID 不能更换内容。')
                return dict(prior)
            if kind=='chat':
                task=conn.execute('SELECT status,new_version FROM chat_turns WHERE request_id=?',(target,)).fetchone()
                active=task and task['status']=='running' and task['new_version'] is None
            elif kind=='report':
                task=conn.execute('SELECT status FROM report_jobs WHERE id=?',(target,)).fetchone()
                active=task and task['status'] in {'queued','running'}
            else:
                raise InstructionRejected('未知任务类型',422)
            if not task:
                raise InstructionRejected('任务尚未建立或不存在，请稍后重试。',404)
            if not active:
                raise InstructionRejected('任务已结束或报告已保存；请发送新一轮问题或修改。')
            count,chars=conn.execute('SELECT COUNT(*),COALESCE(SUM(LENGTH(content)),0) FROM task_instructions WHERE kind=? AND target=?',
                                    (kind,target)).fetchone()
            if count>=8 or chars+len(content)>12000:
                raise InstructionRejected('本轮补充指令已达上限（8 条 / 12000 字），请结束后另开一轮。',429)
            revision=revision_in(conn,kind,target)+1
            conn.execute('INSERT INTO task_instructions VALUES (?,?,?,?,?,?)',(kind,target,revision,content,scope,client_id))
            return {'kind':kind,'target':target,'revision':revision,'content':content,'scope':scope,'client_id':client_id}

    def rows(self,kind,target,after=0):
        with self.connect() as conn:
            return [dict(row) for row in conn.execute('SELECT * FROM task_instructions WHERE kind=? AND target=? AND revision>? ORDER BY revision',
                                                     (kind,target,after))]

    def latest(self,kind,target):
        with self.connect() as conn:
            return revision_in(conn,kind,target)


class InstructionSession:
    def __init__(self,store,kind,target):
        self.store,self.kind,self.target=store,kind,target
        self.seen=0
        self.seen_by_role={}

    def inject(self,conversation,cursor,role):
        rows=self.store.rows(self.kind,self.target,cursor)
        for row in rows:
            conversation.append({'role':'user','content':f"补充要求（第 {row['revision']} 条，范围 {row['scope']}）：\n"+row['content']})
        revision=rows[-1]['revision'] if rows else cursor
        self.seen=max(self.seen,revision)
        self.seen_by_role[role]=revision
        return revision,rows

    def latest(self):
        return self.store.latest(self.kind,self.target)


def steering_checkpoint(conversation,cursor,role):
    inbox=current_instructions.get()
    return inbox.inject(conversation,cursor,role) if inbox else (cursor,[])
