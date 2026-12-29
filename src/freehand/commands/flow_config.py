"""Per-task choices made by a pinned conversation, never changes to saved connection defaults."""
from __future__ import annotations

from freehand import session, waterfall
from freehand.commands import model_selection
from freehand.extensions import compaction_settings
from freehand.workbench import WorkbenchError, require


OPTIONS = ('run', 'connection', 'model', 'effort', 'compact')


def options(data):
    result = {}
    for key in OPTIONS:
        if key in data:
            value = data[key]
            require(isinstance(value, str) and value.strip(), f'Supply a non-empty --{key}.')
            result[key] = value.strip()
    return result


def compression(saved, choice, target):
    if choice is None:
        return saved
    value = dict(saved, enabled=choice != 'off')
    if choice == 'off':
        return value
    # An explicit session threshold takes precedence over the current model, not unrelated models or budgets.
    key = f"{target['provider']}/{target['model']}"
    models = value.get('model_overrides', {})
    if 'threshold_tokens' in models.get(key, {}):
        override = dict(models[key])
        del override['threshold_tokens']
        value['model_overrides'] = {**models, key: override}
    value.pop('threshold_percent', None)
    value.pop('threshold_tokens', None)
    if choice == 'auto':
        value['threshold_tokens'] = None
    elif choice.endswith('%'):
        try:
            value['threshold_percent'] = float(choice[:-1])
        except ValueError:
            raise WorkbenchError('Supply a percentage such as 80%.') from None
        require(target.get('context_window'), 'Unknown context window. Supply a token count instead.')
    else:
        try:
            value['threshold_tokens'] = int(choice)
        except ValueError:
            raise WorkbenchError('Use a token count, a percentage, auto or off.') from None
    try:
        return compaction_settings.validate(value)
    except ValueError as exc:
        raise WorkbenchError(str(exc)) from None


def selection(cwd, cfg, opts):
    try:
        if 'connection' in opts:
            cfg = model_selection.resolve(cwd, opts['connection'], model_selection.profiles())
        overrides = model_selection.choose(cfg, opts.get('model'), opts.get('effort'))
    except model_selection.SelectionError as exc:
        raise WorkbenchError(str(exc)) from None
    target = session.new_config(cwd, interactive=True, connection=cfg, overrides=overrides)
    return cfg, overrides, target


def create(cwd, parent, opts):
    connection, overrides, target = selection(cwd, parent, opts)
    saved = compression(compaction_settings.editable(parent), opts.get('compact'), target)
    overrides['compaction'] = saved
    return dict(connection=connection, overrides=overrides)


def describe(child):
    cfg = child.agent.cfg
    task = waterfall.load_task(child.dir)
    result = dict(id=child.dir.name, title=session.info(child.dir).get('title'), stage=task['stage'],
                  connection=cfg['connection_id'], model=cfg['model'], run=task['run'],
                  effort=cfg.get('reasoning_effort') if session.model_efforts(cfg) else None,
                  compaction=compaction_settings.editable(cfg))
    pending = child.pending
    changes = {k: pending[k] for k in ('connection', 'model') if k in pending}
    if 'reasoning_effort' in pending:
        changes['effort'] = pending['reasoning_effort']
    if 'session_compaction' in pending or 'compaction' in pending:
        changes['compaction'] = pending.get('session_compaction', pending.get('compaction'))
    if changes:
        result['pending'] = changes
    return result


def update(board, child, opts):
    if not opts:
        return describe(child)
    cfg, pending = child.agent.cfg, child.pending
    change_model = 'model' in opts or 'connection' in opts
    if opts.keys() - {'run'}:
        # A second edit during the same turn targets the already scheduled model.
        requested = {k: pending[k] for k in ('connection', 'model') if k in pending}
        if 'connection' in opts:
            requested.clear()
        target = cfg
        if change_model or requested or 'effort' in opts:
            _, _, target = selection(child.cwd, cfg, {**requested, **opts})
        saved = pending.get('session_compaction') or pending.get('compaction') or compaction_settings.editable(cfg)
        compact = compression(saved, opts.get('compact'), target)
        if change_model:
            child.configure('model', target['model'], target['connection_id'], session_only=True)
        if 'effort' in opts or change_model:
            effort = target.get('reasoning_effort')
            if effort and session.model_efforts(target):
                child.configure('reasoning_effort', effort, session_only=True)
            elif change_model:
                pending.pop('reasoning_effort', None)
        if 'compact' in opts:
            child.configure('session_compaction', compact)
        child.emit({'type': 'config_changed', 'state': child.state()})
    if 'run' in opts:
        board.save(child, dict(waterfall.load_task(child.dir), run=opts['run']))
    return dict(id=child.dir.name, stage=child.waterfall_stage, pending=bool(pending))
