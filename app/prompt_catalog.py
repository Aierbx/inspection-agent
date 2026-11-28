"""Actual runtime prompt definitions and content-addressed local snapshots."""
from datetime import datetime, timezone
from contextlib import closing
import hashlib
import sqlite3


def snapshot_prompts(path, entries):
    with closing(sqlite3.connect(str(path), timeout=10)) as connection, connection:
        connection.execute('''CREATE TABLE IF NOT EXISTS prompt_snapshots (
            prompt_key TEXT NOT NULL, sha256 TEXT NOT NULL, content TEXT NOT NULL,
            first_seen TEXT NOT NULL, PRIMARY KEY (prompt_key, sha256))''')
        output = []
        for entry in entries:
            digest = hashlib.sha256(entry['content'].encode()).hexdigest()
            connection.execute('INSERT OR IGNORE INTO prompt_snapshots VALUES (?, ?, ?, ?)',
                               (entry['key'], digest, entry['content'], datetime.now(timezone.utc).isoformat()))
            rows = connection.execute('''SELECT sha256, content, first_seen FROM prompt_snapshots
                WHERE prompt_key=? ORDER BY (sha256=?) DESC, first_seen DESC LIMIT 20''',
                                      (entry['key'], digest)).fetchall()
            versions = [dict(sha256=sha, content=content, first_seen=seen,
                             label=('当前运行版' if sha == digest else '历史快照') + ' · ' + sha[:10],
                             tag='当前运行版' if sha == digest else '历史快照')
                        for sha, content, seen in rows]
            output.append({key: value for key, value in entry.items() if key != 'content'} | {'versions': versions})
        return output


def runtime_prompt_catalog(path):
    from app.prompts import SYSTEM_PROMPT, REPORT_SYSTEM_PROMPT
    from app.report_agents import FORMAT, PLANNER, RETRIEVER, WRITER, AUDITOR, CONTROLLER
    from app.agent.tools import TOOL_REGISTRY
    definitions = [
        ('chat', '对话与报告修改路由', '对话主 Agent，运行时按所选报告版本注入正文', SYSTEM_PROMPT),
        ('report', '报告生成基础提示词', '原有 generate 与报告修订链路', REPORT_SYSTEM_PROMPT),
        ('single', '单 Agent 报告生成', '检索、撰写及结构化输出约束', REPORT_SYSTEM_PROMPT+'\n'+FORMAT),
        ('controller', '多 Agent · 总调度', '依次调度分析、检索、撰写与审核工具', CONTROLLER),
        ('planner', '多 Agent · 分析规划', '解析检测 JSON，无工具权限', PLANNER),
        ('retriever', '多 Agent · 规范检索', '仅允许知识库检索工具', RETRIEVER),
        ('writer', '多 Agent · 报告撰写', '以原始事实和检索证据撰写，无工具权限', WRITER),
        ('auditor', '多 Agent · 质检审核', '核对原始数据、证据与初稿，无工具权限', AUDITOR),
    ]
    return {'prompts': snapshot_prompts(path, [dict(key=key, name=name, desc=desc, content=content.strip())
                                             for key, name, desc, content in definitions]),
            'tools': [tool['schema'] for tool in TOOL_REGISTRY.values()],
            'tool_availability': {'update_report': '仅挂载报告且用户明确要求修改时提供',
                                  'sync_knowledge_base_tool': '报告生成请求不授权知识库写入'},
            'history_note': '历史来自本工作台读取过的实际运行配置快照；不是 Langfuse Prompt 远端版本。'}
