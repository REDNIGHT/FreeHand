"""On-demand project workflow queries and task handoff from a pinned conversation."""
from __future__ import annotations

import argparse
import http.client
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError

from freehand import daemon, project_access, session, workflow, workbench
from freehand.commands import dispatch, flow_config, flow_doc, flow_task, worktree
from freehand.workbench import require


def inspect(hub, project, sid, data):
    flows = hub.workflow.snapshot(project)['flows']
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


DESTINATIONS = ('prep', 'queued', 'done')
CONTROLS = ('start', 'pause', 'resume')


def move_task(board, tree, fid, rows, row, data):
    stage = 'queued' if data['op'] == 'queue' else data.get('stage')
    require(row['stage'] in DESTINATIONS and stage in DESTINATIONS,
            'Only preparation, queued and done tasks can be moved.', 409)
    positions = [key for key in ('front', 'back', 'before', 'after') if key in data]
    require(len(positions) <= 1 and (not positions or stage == 'queued'), 'Choose one queue position.')
    require(stage != row['stage'] or positions, 'Task already in this stage. Queue a preparation or done task, '
            'or specify a queue position.', 409)
    where = positions[0] if positions else None
    after = where in ('back', 'after')
    anchor = None
    if where in ('front', 'back'):
        ordered = reversed(rows) if after else rows
        anchor = next((r['id'] for r in ordered if r['stage'] == 'queued' and r is not row), None)
    elif where:
        anchor = data[where]
        require(anchor, 'Supply a queued task ID.')
    if 'run' in data:
        require(stage == 'queued' and row['stage'] != 'queued', 'Use config --run for a task already queued.')
        # Save the next message with the stage, after the scheduler checks that the task may join the queue.
        row['run'] = flow_config.options(data)['run']
    board.move(tree, fid, rows, row, stage, anchor=anchor, after=after)
    return stage


def operate(hub, parent, data):
    """Workbench holds the workflow lock across membership checks and the requested change."""
    op, sid = data.get('op'), parent.dir.name
    info = session._header(parent.dir)
    project = session.project_path(info)
    require(project and info.get('interactive'), 'Choose a project conversation.', 409)
    if op in ('list', 'show'):
        return inspect(hub, project, sid, data)
    require(op in ('create', 'config', 'send', 'queue', 'move', 'doc', 'task', *CONTROLS), 'Unknown flow operation.')
    require(session.trust(Path(project)) is True and project_access.listed(hub, Path(project), sid),
            'Choose a trusted project.', 409)
    board = hub.workflow
    fid = info.get('tree_parent')
    with board.modifying(fid) as locks:
        tree = board.layout()
        info = tree.nodes.get(sid, {})
        require(info.get('flow_pinned_at') and not info.get('archived') and parent.workflow_stage == 'prep'
                and fid and tree.parents.get(sid) == fid and data.get('flow', fid) == fid,
                'Only a pinned conversation can manage its own flow.', 409)
        flow = workflow.node_for(tree, fid, project)['flow']
        with parent.lock:
            require(parent.busy and parent.checkout_turn is not None and not parent.closed and not parent.stopping
                    and not parent.pending_checkout and not parent.waiting, 'Use an active desktop or web turn.', 409)
            parent.check_input()
        if op == 'task':
            return flow_task.operate(tree, project, data)
        if op == 'doc':
            return flow_doc.operate(parent, project, flow, data)
        if op in CONTROLS:
            if op == 'resume':
                require(flow['held'] or fid in board.problems, 'This flow is not paused.', 409)
            board.control(tree, fid, op, locks)
            board.notify(project, tree)
            active = board.active.get(fid)
            return dict(flow=fid, active=active is not None, running=active.sid if active else None)
        if op == 'create':
            stage = 'prep'
            title = data.get('title')
            require(isinstance(title, str) and title.strip() and len(title) <= 200, 'Supply a task title.')
            opts = flow_config.options(data)
            settings = flow_config.create(Path(flow['worktree']), parent.agent.cfg, opts)
            task = board.create(project, fid, flow, {}, session_options=settings,
                                run=opts.get('run', workflow.RUN))['id']
            session.set_title(session.sessions_dir() / task, ' '.join(title.split()))
        else:
            task = data.get('target')
            rows = board.rows(tree, fid)
            row = next((r for r in rows if r['id'] == task), None)
            require(row and not workflow.pin_time(tree, row),
                    'Choose an unpinned, non-archived task in your flow.', 409)
            if op in ('send', 'config'):
                child = hub.controller(task)
                with child.lock:
                    if op == 'config':
                        return flow_config.update(board, child, flow_config.options(data))
                    child.check_input()
                    require(not child.stopping, 'Wait for the task to stop.', 409)
                    return dict(id=task, result=dispatch.send_message(child, data.get('text')))
            stage = move_task(board, tree, fid, rows, row, data)
        board.notify(project, tree)
        return dict(id=task, stage=stage)


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser('flow', help='inspect project flows or manage tasks from a pinned conversation',
                            description='Use conversation show/search for messages. Only manage tasks on '
                                        'explicit request from a pinned conversation. Only task panel queries '
                                        'and new to-dos can target another flow in this project.')
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    actions.add_parser('list', help='list project flows and identify the current conversation and stage')
    show = actions.add_parser('show', help='show tasks and queue positions in a flow (default: current)')
    show.add_argument('flow', nargs='?', help='flow ID from list')
    show.add_argument('--archived', action='store_true', help='include archived tasks')
    doc = actions.add_parser('doc', help='list task source folders or read/write a Markdown document',
                            description='Pinned managers only. Omit PATH to list configured folders. Read PATH first '
                                        'for its version. Writes take effect immediately, even during execution; '
                                        'nothing is staged or committed.')
    doc.add_argument('document', metavar='PATH', nargs='?', help='worktree-relative .md file in a task source folder')
    doc.add_argument('--write', metavar='VERSION', help='replace from stdin using the read version; new creates only')
    flow_task.register(actions)
    create = actions.add_parser('create', help='create a preparation conversation in this flow',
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
    move = actions.add_parser('move', help='move a task between prep, queued and done; never starts an idle flow')
    move.add_argument('target', metavar='TASK')
    move.add_argument('stage', choices=DESTINATIONS)
    queue = actions.add_parser('queue', help='enqueue prep/done or reorder queued tasks in execution order',
                               description='Defaults to the back. An active flow may execute the task immediately.')
    queue.add_argument('target', metavar='TASK')
    queue.add_argument('--run', help='replace execution message when entering the queue; - reads stdin')
    position = queue.add_mutually_exclusive_group()
    position.add_argument('--first', dest='front', action='store_true', default=None, help='execute first')
    position.add_argument('--last', dest='back', action='store_true', default=None, help='execute last')
    position.add_argument('--before', metavar='TASK', help='execute before this queued task')
    position.add_argument('--after', metavar='TASK', help='execute after this queued task')
    actions.add_parser('start', help='start scheduling this flow now')
    actions.add_parser('pause', help='pause this flow and interrupt its current execution')
    actions.add_parser('resume', help='continue this paused flow, resuming stopped work first')


def command(args: argparse.Namespace) -> int:
    try:
        current = os.environ.get('FREEHAND_SESSION')
        require(current and Path(current).resolve().parent == session.sessions_dir().resolve(),
                'Run from a Freehand conversation.')
        body = dict(session=Path(current).name, op=args.operation)
        for key in ('flow', 'archived', 'title', 'target', 'stage', 'front', 'back', 'before', 'after',
                    'document', 'write', 'task_action', 'target_flow', *flow_config.OPTIONS):
            if getattr(args, key, None) is not None:
                body[key] = getattr(args, key)
        if args.operation == 'task' and args.task_action == 'create':
            try:
                body['item'] = json.loads(sys.stdin.read() if args.payload == '-' else args.payload)
            except ValueError:
                raise workbench.WorkbenchError('Supply one JSON task object with --json.') from None
        if body.get('run') == '-':
            body['run'] = sys.stdin.read()
        if args.operation == 'doc' and 'write' in body:
            body['text'] = sys.stdin.read()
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
