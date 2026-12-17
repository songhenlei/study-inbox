"""Phone task snapshots and queued operations; shares Agent write authentication."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from adapters.registry import ADAPTERS
from core.store import AgentValidationError, FIELDS, make_id, normalize_due
from server.agent_api import _require_agent_write_auth


def invalid(message):
    raise HTTPException(422, detail={'code': 'validation_error', 'message': message})


async def read_payload(request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 2 * 1024 * 1024:
            raise HTTPException(413, detail={'code': 'payload_too_large'})
        body.extend(chunk)
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        invalid('请求体必须是合法 JSON')
    if not isinstance(payload, dict):
        invalid('请求体必须是对象')
    return payload


def create_device_router(*, get_store, get_root, notify_change, task_model):
    router = APIRouter(tags=['device-sync'])

    @router.post('/api/device/sync')
    async def sync(request: Request):
        _require_agent_write_auth(request, get_root())
        payload = await read_payload(request)
        if set(payload) - {'device_id', 'platform', 'claim', 'items', 'ops', 'client_time'}:
            invalid('请求包含未知字段')
        platform = payload.get('platform')
        if not isinstance(platform, str) or platform not in ADAPTERS:
            invalid('无效 platform')
        if not isinstance(payload.get('device_id'), str) or not payload['device_id'].strip():
            invalid('device_id 必须是非空字符串')
        if not isinstance(payload.get('claim', False), bool):
            invalid('claim 必须是布尔值')
        try:
            if not isinstance(payload.get('client_time'), str):
                raise ValueError
            datetime.fromisoformat(payload['client_time'].replace('Z', '+00:00'))
        except ValueError:
            invalid('client_time 必须是 ISO 时间')
        items, ops = payload.get('items'), payload.get('ops')
        if not isinstance(items, list) or not isinstance(ops, list):
            invalid('items 和 ops 必须是数组')
        validated, seen = [], set()
        for raw in items:
            if not isinstance(raw, dict) or set(raw) - set(FIELDS) or raw.get('source') != platform:
                invalid('任务字段或 source 无效')
            if any(value is not None and not isinstance(value, str) for value in raw.values()):
                invalid('Task fields must be strings or null')
            if raw.get('type') not in {'homework', 'exam', 'notice'}:
                invalid('v1 仅支持作业、考试、通知')
            if not isinstance(raw.get('title'), str) or not raw['title'].strip():
                invalid('任务 title 必须非空')
            if not isinstance(raw.get('id'), str) or raw['id'] != make_id(raw) or raw['id'] in seen:
                invalid('任务 id 不符合 make_id 或重复')
            # TaskInput validates the same enums/dates as PC platform adapters.
            try:
                task = task_model.model_validate(raw).model_dump()
                for key in ('last_synced_at', 'confirmed_at', 'created_at', 'updated_at'):
                    if task.get(key) is not None:
                        task[key] = normalize_due(task[key])
            except (ValueError, TypeError, ValidationError):
                invalid('任务数据无效')
            if task['status'] != 'done' and task.get('confirmed_at'):
                invalid('非 done 任务不能带 confirmed_at')
            seen.add(task['id'])
            validated.append(task)
        for op in ops:
            if not isinstance(op, dict) or not isinstance(op.get('op'), str) or op.get('op') not in {'status', 'ignore', 'unignore', 'delete'}:
                invalid('无效 op')
            allowed = {'op', 'id', 'status'} if op['op'] == 'status' else {'op', 'id'}
            if set(op) - allowed or not isinstance(op.get('id'), str) or not op['id'].strip():
                invalid('操作字段无效')
            if op['op'] == 'status' and (not isinstance(op.get('status'), str) or op.get('status') not in {'done', 'todo', 'unknown'}):
                invalid('无效 status')
        try:
            result = await run_in_threadpool(get_store().device_sync, platform, validated, ops, claim=payload.get('claim', False))
        except AgentValidationError as exc:
            raise HTTPException(422, detail=exc.to_detail()) from None
        except sqlite3.Error:
            raise HTTPException(503, detail={'code': 'db_error', 'message': '写入失败，整批已回滚'}) from None
        notify_change('tasks')
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    @router.put('/api/platform-owner/{platform}')
    async def owner(platform: str, request: Request):
        _require_agent_write_auth(request, get_root())
        payload = await read_payload(request)
        if platform not in ADAPTERS or set(payload) != {'owner'} or payload['owner'] not in ('pc', 'phone'):
            invalid('platform 或 owner 无效')
        try:
            await run_in_threadpool(get_store().set_platform_owner, platform, payload['owner'])
        except sqlite3.Error:
            raise HTTPException(503, detail={'code': 'db_error'}) from None
        notify_change('tasks')
        return {'platform': platform, 'owner': payload['owner']}

    return router

