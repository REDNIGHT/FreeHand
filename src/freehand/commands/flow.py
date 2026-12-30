"""On-demand project waterfall queries and task handoff from a pinned conversation."""
from __future__ import annotations

import argparse
import http.client
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError

from freehand import daemon, project_access, session, waterfall, workbench
from freehand.commands import dispatch, flow_config, worktree
from freehand.workbench import require


def inspect(hub, project, sid, data):
    flows = hub.waterfall.snapshot(project)['flows']
    current = {'id': sid, 'flow': None, 'stage': None}
    for flow in flows:
        for row in flow['rows'] + flow['archived']:
            if row['id'] == sid:
                current.update(flow=flow['id'], stage=row['stage'])
                break

    def summary(flow):
        return {k: flow[k] for k in ('id', 'title', 'worktree', 'branch', 'vcs', 'active', 'held', 'problem')}

    result = dict(project=project, current=current)
    if data['op'] == 'list':
        return dict(result, flows=[summary(f) for f in flows])
    fid = data.get('flow') or current['flow']
    flow = next((f for f in flows if f['id'] == fid), None)
    require(flow, 'Choose a flow in this project. See flow list.', 409)
    # The board reverses the queue for display. Keep execution order and omit run messages and pending questions.
    tasks = []
    position = 0
    for row in flow['rows']:
        task = {k: row[k] for k in ('id', 'title', 'stage', 'blocked', 'waiting') if k in row}
        task['status'] = dispatch.snapshot(hub, row['id'])['state']
        if row['stage'] == 'queued':
            position += 1
            task.update(position=position, queued_at=row['queued_at'])
        if row.get('stop'):
            task['reason'] = row['stop']['reason']
        tasks.append(task)
    if data.get('archived'):
        tasks.extend(flow['archived'])
    return dict(result, flow=summary(flow), tasks=tasks)


def operate(hub, parent, data):
    """Workbench holds the waterfall lock across membership checks and the requested change."""
    op, sid = data.get('op'), parent.dir.name
    info = session._header(parent.dir)
    project = session.project_path(info)
    require(project and info.get('interactive'), 'Choose a project conversation.', 409)
    if op in ('list', 'show'):
        return inspect(hub, project, sid, data)
    require(op in ('create', 'config', 'send', 'queue'), 'Unknown flow operation.')
    require(session.trust(Path(project)) is True and project_access.listed(hub, Path(project), sid),
            'Choose a trusted project.', 409)
    board = hub.waterfall
    tree = board.layout()
    fid = tree.parents.get(sid)
    require(info.get('flow_pinned_at') and not info.get('archived') and parent.waterfall_stage == 'prep'
            and fid and data.get('flow', fid) == fid, 'Only a pinned conversation can manage its own flow.', 409)
    flow = waterfall.node_for(tree, fid, project)['flow']
    with parent.lock:
        require(parent.busy and parent.checkout_turn is not None and not parent.closed and not parent.stopping
                and not parent.pending_checkout and not parent.waiting, 'Use an active desktop or web turn.', 409)
        parent.check_input()
        if op == 'create':
            title = data.get('title')
            require(isinstance(title, str) and title.strip() and len(title) <= 200, 'Supply a task title.')
            opts = flow_config.options(data)
            settings = flow_config.create(Path(flow['worktree']), parent.agent.cfg, opts)
            task = board.create(project, fid, flow, {}, session_options=settings,
                                run=opts.get('run', waterfall.RUN))['id']
            session.set_title(session.sessions_dir() / task, ' '.join(title.split()))
        else:
            task = data.get('target')
            rows = board.rows(tree, fid, archived=True)
            row = next((r for r in rows if r['id'] == task), None)
            require(row and not tree.nodes[task].get('archived') and not waterfall.pin_time(tree, row),
                    'Choose an unpinned, non-archived task in your flow.', 409)
            if op in ('send', 'config'):
                child = hub.controller(task)
                with child.lock:
                    if op == 'config':
                        return flow_config.update(board, child, flow_config.options(data))
                    child.check_input()
                    require(not child.stopping, 'Wait for the task to stop.', 409)
                    return dict(id=task, result=dispatch.send_message(child, data.get('text')))
            require(row['stage'] == 'prep', 'Only a preparation task can join the queue.', 409)
            board.change(tree, fid, rows, row, 'queued')
        board.notify(project)
        parent.emit({'type': 'waterfall_changed', 'project': project})
        return dict(id=task, stage='prep' if op == 'create' else 'queued')


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser('flow', help='inspect project flows or manage tasks from a pinned conversation',
                            description='Use conversation show/search for messages. Only manage tasks on '
                                        'explicit request, from a pinned conversation in the same flow.')
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    actions.add_parser('list', help='list project flows and identify the current conversation and stage')
    show = actions.add_parser('show', help='show tasks and queue positions in a flow (default: current)')
    show.add_argument('flow', nargs='?', help='flow ID from list')
    show.add_argument('--archived', action='store_true', help='include archived tasks')
    create = actions.add_parser('create', help='create a preparation task without starting it',
                                description='Defaults to the pinned conversation’s connection, model, effort and '
                                            'compaction settings. A new connection uses its own defaults.')
    create.add_argument('title')
    config = actions.add_parser('config', help='inspect or change a task in this flow',
                                description='No options: show configuration. Changes affect only this task. '
                                            'Model and compaction edits during a turn take effect after it.')
    config.add_argument('target', metavar='TASK')
    for command_parser in (create, config):
        command_parser.add_argument('--run', help='execution message for the next run; use - to read stdin')
        command_parser.add_argument('--connection', help='saved connection ID or unique name')
        command_parser.add_argument('--model', help='candidate on that connection (see freehand models --json)')
        command_parser.add_argument('--effort', help='reasoning level supported by the selected model')
        command_parser.add_argument('--compact', help='compaction threshold: tokens, percentage, auto or off')
    actions.add_parser('send', help='send stdin to an idle task now').add_argument('target', metavar='TASK')
    actions.add_parser('queue', help='append a preparation task; a running flow may execute it').add_argument(
        'target', metavar='TASK')


def command(args: argparse.Namespace) -> int:
    try:
        current = os.environ.get('FREEHAND_SESSION')
        require(current and Path(current).resolve().parent == session.sessions_dir().resolve(),
                'Run from a Freehand conversation.')
        body = dict(session=Path(current).name, op=args.operation)
        for key in ('flow', 'archived', 'title', 'target'):
            if hasattr(args, key):
                body[key] = getattr(args, key)
        if args.operation in ('create', 'config'):
            body.update({key: getattr(args, key) for key in flow_config.OPTIONS if getattr(args, key) is not None})
            if body.get('run') == '-':
                body['run'] = sys.stdin.read()
        if args.operation == 'send':
            body['text'] = sys.stdin.read(32001)
        result = daemon._call(worktree.local_service(), '/api/workbench/flow', body, timeout=30)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except workbench.WorkbenchError as exc:
        print(exc, file=sys.stderr)
    except HTTPError as exc:
        try:
            error = json.loads(exc.read(4096))
        except (OSError, ValueError, http.client.HTTPException):
            error = None
        problem = f'Flow request refused ({exc.code}). Check flow list and flow show.'
        if isinstance(error, dict) and error.get('code') in ('workbench', 'refused'):
            problem = error.get('error') or problem
        print(problem, file=sys.stderr)
    except (OSError, ValueError, http.client.HTTPException):
        print('Flow request unconfirmed. Check flow show before retrying.', file=sys.stderr)
    return 1
