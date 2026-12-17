"""Conversation layout is independent of timestamps, activity, pins and transcript contents."""
from __future__ import annotations

import json

import pytest

from freehand import cli, conversation_tree as tree, session


def saved(cwd, name, at, parent=None, worktree=None):
    d = session.create(cwd, interactive=True, parent=parent, worktree=worktree)
    session.set_title(d, name)
    (d / 'messages.json').write_text(json.dumps([{'time': at}]))
    return d


def rows():
    return [(s['title'], p, d) for s, p, d in tree.layout().walk()]


def test_layout_is_persistent_not_recency_ordered(tmp_path):
    a = saved(tmp_path, 'parent', 3)
    b = saved(tmp_path, 'other', 1)
    c = saved(tmp_path, 'child', 2, a.name)
    start = [('parent', '', 0), ('child', a.name, 1), ('other', '', 0)]
    assert rows() == start
    (b / 'messages.json').write_text('[{"time": 42}]')
    session.set_flag(b, 'pinned', True)
    assert rows() == start
    session.set_flag(a, 'archived', True)
    assert rows() == [('child', '', 0), ('other', '', 0)]
    session.set_flag(a, 'archived', False)
    assert rows() == start
    op = dict(id=a.name, target=b.name, project=str(tmp_path), placement='inside', revision=tree.layout().revision)
    tree.layout(move=op)
    assert rows() == [('other', '', 0), ('parent', b.name, 1), ('child', a.name, 2)]
    with pytest.raises(tree.TreeError, match='changed'):
        tree.layout(move=op)
    with pytest.raises(tree.TreeError, match='subtree'):
        tree.layout(move=dict(op, id=b.name, target=c.name, revision=tree.layout().revision))
    tree.layout(move=dict(op, placement='before', revision=tree.layout().revision))
    assert rows() == start
    (a / 'session.json').unlink()
    assert rows() == [('child', '', 0), ('other', '', 0)]
    tree.layout(move=dict(op, id=c.name, placement='after', revision=tree.layout().revision))
    assert rows() == [('other', '', 0), ('child', '', 0)]


def test_project_moves_only_reorder_known_projects_and_keep_session_edges(tmp_path):
    a, b, empty, new = [str(tmp_path / name) for name in ('a', 'b', 'empty', 'new')]
    parent = saved(tmp_path / 'a', 'Parent', 2)
    saved(tmp_path / 'a', 'Child', 1, parent.name)
    saved(tmp_path / 'b', 'Other', 3)
    initial = tree.layout(projects=[a, b, empty])
    op = dict(kind='project', id=empty, target=a, placement='before', revision=initial.revision)
    moved = tree.layout(move=op)
    assert moved.projects == [empty, a, b]
    assert moved.children == initial.children
    with pytest.raises(tree.TreeError, match='changed'):
        tree.layout(move=op)
    for invalid in (dict(id=None), dict(id=new), dict(target=new), dict(target=empty), dict(placement='inside')):
        with pytest.raises(tree.TreeError):
            tree.layout(move=dict(op, revision=moved.revision, **invalid))
    tree.layout(move=dict(op, id=a, target=b, placement='after', revision=moved.revision))
    restored = tree.layout(projects=[new, b, a, empty])
    assert restored.projects == [empty, b, a, new]
    assert restored.children == initial.children


def test_tree_scopes_moves_and_references_to_the_project(tmp_path):
    a = saved(tmp_path, 'A', 1)
    other = tmp_path / 'other'
    other.mkdir()
    b = saved(other, 'B', 2)
    c = saved(None, 'No project', 3)
    checkout = saved(other, 'C', 4, a.name, {'project': str(tmp_path), 'branch': 'topic'})
    for path in (b, c):
        with pytest.raises(tree.TreeError):
            tree.layout().move(a.name, path.name, 'inside', str(tmp_path))
        with pytest.raises(tree.TreeError):
            tree.references([a.name, path.name], str(tmp_path))
    assert ('C', a.name, 1) in rows()
    assert tree.references([checkout.name] * 2, str(tmp_path)).count(checkout.name) == 1
    fork = session.child(checkout, other, interactive=True)
    info = session.info(fork)
    assert session.project_path(info) == str(tmp_path) and info['tree_parent'] == checkout.name
    assert session.info(session.fork(a))['tree_parent'] == a.name


def test_cli_current_session_scoping_and_management(tmp_path, monkeypatch, capsys):
    a = saved(tmp_path, 'A', 1)
    b = saved(tmp_path, 'B', 2, a.name)
    foreign = saved(None, 'foreign', 3)
    monkeypatch.setenv('FREEHAND_SESSION', str(b))
    assert cli.main(['tree', '--parent']) == 0
    assert json.loads(capsys.readouterr().out)['id'] == a.name
    assert cli.main(['tree', '--current']) == 0
    assert json.loads(capsys.readouterr().out)['parent'] == a.name
    assert cli.main(['conversation', 'show', foreign.name]) == 1
    assert cli.main(['tree', 'move', b.name, 'root']) == 0
    assert cli.main(['conversation', 'rename', b.name, 'Updated']) == 0
    assert ('Updated', '', 0) in rows()
    assert cli.main(['conversation', 'archive', b.name]) == 0
    assert ('Updated', '', 0) not in rows()
    assert cli.main(['conversation', 'unarchive', b.name]) == 0
    assert ('Updated', '', 0) in rows()
    monkeypatch.setattr(tree.export, 'timeline', lambda p: [
        {'kind': 'user', 'text': 'first'}, {'kind': 'assistant', 'text': 'reply'},
        {'kind': 'user', 'text': 'next'}, {'kind': 'tool', 'text': 'not a message'}])
    assert cli.main(['conversation', 'show', a.name, '--last', '1']) == 0
    assert json.loads(capsys.readouterr().out) == [{'role': 'user', 'text': 'next'}]
    assert cli.main(['conversation', 'search', a.name, 'reply']) == 0
    assert json.loads(capsys.readouterr().out)[0]['text'] == 'first'
