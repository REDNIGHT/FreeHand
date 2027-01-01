"""Task panel access for pinned managers; no workflow conversations or scheduling changes."""
from pathlib import Path

from freehand import conflicts, hgflow, task_panel, workflow, workflow_checkout
from freehand.workbench import WorkbenchError, require


NEW_FIELDS = task_panel.DETAILS | {'title', 'description', 'priority', 'value', 'difficulty', 'user_note', 'status'}


def register(actions):
    parser = actions.add_parser('task', help='inspect a task panel or add a to-do by project flow ID',
                                description='Pinned managers only. Use a flow ID from flow list, not a path. '
                                            'Creating a to-do never queues or executes a conversation.')
    commands = parser.add_subparsers(dest='task_action', required=True)

    def action(name, help_text):
        command = commands.add_parser(name, help=help_text)
        command.add_argument('target_flow', metavar='FLOW', help='flow ID in this project')
        return command

    action('list', 'list active task files without archiving')
    action('show', 'read a task by full ID').add_argument('target', metavar='TASK')
    create = action('create', 'add one to-do from --json OBJECT or --json - (stdin)')
    create.add_argument('--json', dest='payload', required=True,
                        help='one object with title, optional description, priority (P0–P3), acceptance (array), etc.')


def summary(task):
    return {k: task[k] for k in ('id', 'title', 'status', 'priority', 'progress') if k in task}


def operate(tree, project, data):
    fid, action = data.get('target_flow'), data.get('task_action')
    require(action in ('list', 'show', 'create'), 'Unknown task panel operation.')
    node = workflow.node_for(tree, fid, project)
    flow = node['flow']
    cwd = Path(flow['worktree'])
    workflow_checkout.check_binding(Path(project), cwd, flow)
    result = {'flow': {'id': fid, 'title': node['title']}}
    if action == 'create':
        item = data.get('item')
        require(isinstance(item, dict) and item.keys() <= NEW_FIELDS and item.get('status', 'todo') == 'todo',
                'Only new to-dos are allowed. Do not supply an ID or execution results.')
        unresolved = hgflow.unresolved(cwd) if flow['vcs'] == 'hg' else conflicts.unresolved(cwd)
        require(not unresolved, 'Resolve merge conflicts before adding tasks.', 409)
    try:
        with task_panel.locked():
            root = task_panel.folder(cwd, '.tasks')
            if action == 'show':
                task_panel.ensure_root(root)
                key = data.get('target')
                return dict(result, task=task_panel.load_task(task_panel.active_path(root, key), key))
            board = task_panel.Board(root)
            if action == 'list':
                # Board.refresh() would move completed tasks on disk.
                return dict(result, tasks=[summary(t) for t in board.items], issues=board.issues)
            created, = board.add([item])
            return dict(result, task=summary(created))
    except OSError as exc:
        raise WorkbenchError(str(exc), 409) from exc
