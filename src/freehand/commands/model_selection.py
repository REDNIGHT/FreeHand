"""Local model choices for explicit handoffs. The initiating model assesses the task."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

from freehand import connections, modelmetadata, session
from freehand.runtime.agent import PRICING, base_model


class SelectionError(ValueError):
    pass


def current(cwd: Path) -> dict:
    """Use the sender's actual connection, even when the default changed in another conversation."""
    path = os.environ.get('FREEHAND_SESSION')
    if not path:
        return session.new_config(cwd, interactive=True)
    folder = Path(path).resolve()
    config = folder / 'config.json'
    if folder.parent != session.sessions_dir().resolve() or config.is_symlink() or not config.is_file():
        raise SelectionError('The current conversation is not available in this Freehand instance.')
    cfg = json.loads(config.read_text(encoding='utf-8'))
    if not isinstance(cfg, dict) or not cfg.get('connection_id') or not isinstance(cfg.get('model_defaults'), dict):
        raise SelectionError('Cannot identify the current conversation’s connection.')
    return cfg


def resolve(cwd: Path, selector: str, profiles: dict) -> dict:
    """Use a saved profile without activating it or borrowing the parent conversation's model options."""
    cid = selector.strip()
    if cid not in profiles:
        matches = [key for key, profile in profiles.items() if profile['name'] == cid]
        if not matches:
            raise SelectionError('Connection not found. Check freehand models --json.')
        if len(matches) > 1:
            raise SelectionError('Several connections have this name. Use the connection ID instead.')
        cid = matches[0]
    profile = dict(profiles[cid]['config'], connection_id=cid, model_defaults={})
    return session.new_config(cwd, interactive=True, connection=profile)


def profiles() -> dict:
    return connections.materialize(session.read_settings())['connections']


def candidates(cfg: dict) -> list[str]:
    # models.json contains metadata from many services. It is not a list of authorized models.
    saved = connections.clean_models(connections.saved_models(cfg) or [])
    current = connections.clean_models([cfg['model']]) if cfg.get('model') else []
    return list(dict.fromkeys(current + saved))


def describe(cwd: Path, connection: str | None = None) -> dict:
    saved = profiles()
    cfg = current(cwd) if connection is None else resolve(cwd, connection, saved)
    cache = session.models_cache()
    tables = [modelmetadata.clean_efforts(cache.get('efforts')), modelmetadata.bundled_efforts()]
    known = cache.get('models') or {}
    defaults = modelmetadata.clean(cfg['model_defaults'])
    rows = []
    current_effort = cfg.get('reasoning_effort')
    for model in candidates(cfg):
        route = session.gateway_route(model, cfg['gateway']) if cfg.get('gateway') else cfg
        levels = modelmetadata.efforts(tables, route.get('api_base'), model)
        if model == cfg.get('model') and levels == []:
            current_effort = None
        metadata = session.model_metadata(model, cache=known)
        metadata.update(defaults)
        metadata.update(modelmetadata.clean((cfg.get('model_options') or {}).get(model)))
        entry = known.get(model) or {}
        price = PRICING.get(base_model(model)) or entry.get('pricing')
        if isinstance(price, dict) and all(type(price.get(k)) in (int, float) and math.isfinite(price[k])
                                           and price[k] >= 0 for k in ('input', 'output')):
            metadata['estimated_usd_per_million'] = {k: price[k] * 1_000_000 for k in ('input', 'output')}
        rows.append({'model': model, 'efforts': list(modelmetadata.DEFAULT_EFFORTS) if levels is None else levels,
                     'efforts_known': levels is not None, **metadata})
    cid = cfg['connection_id']
    return {'current': {'connection': cid, 'name': saved.get(cid, {}).get('name'), 'model': cfg.get('model'),
                        'effort': current_effort if cfg.get('model') else None},
            'connections': [{'id': key, 'name': item['name']} for key, item in saved.items()], 'models': rows}


def select(cwd: Path, model: str | None, effort: str | None, *, manual: str | None = None,
           connection: str | None = None) -> tuple[dict, dict]:
    cfg = current(cwd) if connection is None else resolve(cwd, connection, profiles())
    return cfg, choose(cfg, model, effort, manual=manual)


def choose(cfg: dict, model: str | None, effort: str | None, *, manual: str | None = None) -> dict:
    chosen = cfg.get('model') if model is None else model
    if manual is not None:
        if not manual or connections.clean_models([manual]) != [manual]:
            raise SelectionError('Supply a valid model ID.')
        chosen = manual
    elif not chosen:
        raise SelectionError('This connection has no default model. Specify --model or --manual-model.')
    elif model != cfg.get('model') and model is not None and model not in candidates(cfg):
        raise SelectionError('Model not available on this connection. Check freehand models --json.')
    route = session.gateway_route(chosen, cfg['gateway']) if cfg.get('gateway') else cfg
    offered = session.model_efforts(route, chosen)
    if effort is not None and effort not in offered:
        if not offered:
            raise SelectionError('This model has no adjustable reasoning effort. Omit --effort.')
        raise SelectionError('Unsupported reasoning effort. Choose one of: ' + ', '.join(offered) + '.')
    overrides = {'model': chosen}
    if effort is not None:
        overrides['reasoning_effort'] = effort
    elif chosen == cfg.get('model') and offered:
        overrides['reasoning_effort'] = cfg['reasoning_effort']
    return overrides
