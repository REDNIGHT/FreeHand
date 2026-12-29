"""Conversation layout is independent of timestamps, activity, pins and transcript contents."""
from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest

from freehand import attachments, cli, conversation_tree as tree, session


def saved(cwd, name, at, parent=None, worktree=None):
    d = session.create(cwd, interactive=True, metadata=tree.parent_metadata(parent), worktree=worktree)
    session.set_title(d, name)
    (d / 'messages.json').write_text(json.dumps([{'time': at}]))
    return d


def rows():
    return [(s['title'], p, d) for s, p, d in tree.layout().walk()]


def test_tree_metadata_and_hint_are_supplied_by_the_interactive_entry_points(tmp_path):
    source = session.create(tmp_path, interactive=True, metadata={'id': 'ignored', 'label': 'example'})
    assert session.info(source)['id'] == source.name and session.info(source)['label'] == 'example'
    assert 'tree_parent' not in session.info(session.fork(source))
    agent = SimpleNamespace(cfg={}, meta={}, notes=[])
    from freehand.extensions.context import interactive_context
    plain = session.context_block(tmp_path)
    assert 'tree --help' not in plain
    hint = tree.context_hint()
    expected = plain.replace('</environment>', '</environment>\n' + hint, 1)
    assert interactive_context(agent, tmp_path, fresh=True, project=True) == expected
    assert interactive_context(agent, tmp_path, fresh=False, project=True) == ''
    assert agent.notes == []


def test_cli_resume_fork_keeps_its_source_as_parent(tmp_path, monkeypatch):
    from freehand import ui

    source = session.create(tmp_path, interactive=True)
    opened = []
    monkeypatch.setattr(cli.sys.stdin, 'isatty', lambda: True)
    monkeypatch.setattr(ui.Interactive, 'run', lambda self: opened.append(self.dir) or 0)
    monkeypatch.chdir(tmp_path)
    assert cli.main(['--resume', source.name, '--fork']) == 0
    assert len(opened) == 1 and opened[0] != source
    assert session.info(opened[0])['tree_parent'] == source.name


def test_existing_reference_format_keeps_the_same_title_and_escapes_angle_brackets(tmp_path):
    a = saved(tmp_path, 'A <first>', 1)
    b = saved(tmp_path, 'B', 2)
    encoded = (r'<conversation_references>[{"id": "' + a.name + r'", "title": "A \u003cfirst\u003e"}, '
               '{"id": "' + b.name + '", "title": "B"}]</conversation_references>')
    assert tree.references([a.name, b.name], str(tmp_path)) == encoded
    d = session.create(tmp_path, interactive=True)
    (d / 'transcript.json').write_text(json.dumps([{'role': 'user', 'content': encoded}]))
    assert session.first_user_text(d) == 'A <first> · B'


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
    fork = tree.child(checkout, other)
    info = session.info(fork)
    assert session.project_path(info) == str(tmp_path) and info['tree_parent'] == checkout.name
    assert session.info(tree.fork(a))['tree_parent'] == a.name


def test_inline_references_use_project_members_and_unicode_positions(tmp_path):
    a = saved(tmp_path, 'A <first>', 1)
    b = saved(tmp_path, 'B', 2)
    scope = str(tmp_path)
    text = '🔍比较和。'
    result = tree.insert_references(text, [a.name, b.name], [3, 4], scope)
    assert result == '🔍比较' + tree.references([a.name], scope) + '和' + tree.references([b.name], scope) + '。'
    assert attachments.reference_titles(result) == '🔍比较A <first>和B。'
    for bad in ([-1, 2], [1], [3, 2], [1, 6], [1, False]):
        with pytest.raises(tree.TreeError):
            tree.insert_references(text, [a.name, b.name], bad, scope)
    other = saved(None, 'Other project', 3)
    with pytest.raises(tree.TreeError):
        tree.insert_references(text, [other.name], [0], scope)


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


def test_drop_between_promoted_children_never_adopts_the_dragged_conversation(tmp_path):
    a = saved(tmp_path, 'A', 4)
    b = saved(tmp_path, 'B', 3, a.name)
    c = saved(tmp_path, 'C', 2, a.name)
    d = saved(tmp_path, 'D', 1)
    session.set_flag(a, 'archived', True)
    op = dict(project=str(tmp_path), id=d.name, target=b.name, placement='after', revision=tree.layout().revision)
    tree.layout(move=op)
    assert rows() == [('B', '', 0), ('D', '', 0), ('C', '', 0)]
    restored = [('A', '', 0), ('B', a.name, 1), ('C', a.name, 1), ('D', '', 0)]
    assert [(s['title'], p, depth) for s, p, depth in tree.layout().walk(True)] == restored
    session.set_flag(a, 'archived', False)
    assert rows() == restored
    session.set_flag(a, 'archived', True)
    tree.layout(move=dict(op, id=c.name, placement='before', revision=tree.layout().revision))
    assert rows() == [('C', '', 0), ('B', '', 0), ('D', '', 0)]
    session.set_flag(a, 'archived', False)
    assert rows() == [('A', '', 0), ('B', a.name, 1), ('C', '', 0), ('D', '', 0)]


def test_relative_drop_uses_nearest_visible_ancestor_across_nested_archives(tmp_path):
    top = saved(tmp_path, 'top', 5)
    a = saved(tmp_path, 'A', 4, top.name)
    b = saved(tmp_path, 'B', 3, a.name)
    c = saved(tmp_path, 'C', 2, b.name)
    d = saved(tmp_path, 'D', 1)
    for parent in (a, b):
        session.set_flag(parent, 'archived', True)
    tree.layout(move=dict(project=str(tmp_path), id=d.name, target=c.name, placement='before',
                          revision=tree.layout().revision))
    assert rows() == [('top', '', 0), ('D', top.name, 1), ('C', top.name, 1)]
    session.set_flag(a, 'archived', False)
    assert rows() == [('top', '', 0), ('A', top.name, 1), ('C', a.name, 2), ('D', top.name, 1)]
    session.set_flag(b, 'archived', False)
    assert rows() == [('top', '', 0), ('A', top.name, 1), ('B', a.name, 2), ('C', b.name, 3), ('D', top.name, 1)]


@pytest.mark.parametrize('bad', [
    b'{bad json', b'\xff', b'[]', b'{"revision": "old"}',
    b'{"revision": 1, "projects": [], "children": {"": ["a", "a"]}}',
    b'{"revision": 1, "projects": [], "children": {"x": ["y"], "y": ["x"]}}',
    b'{"revision": 1, "projects": [], "children": {"": ["a"]}, "promoted": {"a": "b"}}',
])
def test_damaged_layout_is_preserved_and_rebuilt_from_session_metadata(tmp_path, bad):
    a = saved(tmp_path, 'parent', 2)
    b = saved(tmp_path, 'child', 1, a.name)
    path = session.sessions_dir().parent / 'conversation-tree.json'
    path.write_bytes(bad)
    expected = [('parent', '', 0), ('child', a.name, 1)]
    assert rows() == expected
    assert rows() == expected
    assert [p.read_bytes() for p in path.parent.glob(path.name + '.corrupt-*')] == [bad]
    assert json.loads(path.read_bytes())['children'][a.name] == [b.name]
    assert session.info(b)['tree_parent'] == a.name


def test_layout_cleanup_retains_unlisted_and_trashed_records_and_splices_permanent_deletions(tmp_path):
    top = saved(tmp_path, 'top', 6)
    saved(tmp_path, 'first', 5, top.name)
    a = saved(tmp_path, 'A', 4, top.name)
    b = saved(tmp_path, 'B', 3, a.name)
    saved(tmp_path, 'C', 2, b.name)
    saved(tmp_path, 'last', 1, top.name)
    layout = tree.layout()
    assert tree.layout(found=[]).children == layout.children
    trash = session.sessions_dir().parent / 'trash'
    trash.mkdir(exist_ok=True)
    a.rename(trash / a.name)
    b.rename(trash / f'{b.name}-1234567890')
    assert tree.layout().children == layout.children
    expected = [('top', '', 0), ('first', top.name, 1), ('C', top.name, 1), ('last', top.name, 1)]
    assert rows() == expected
    shutil.rmtree(trash / a.name)
    shutil.rmtree(trash / f'{b.name}-1234567890')
    assert rows() == expected
    stored = (trash.parent / 'conversation-tree.json').read_text()
    assert a.name not in stored and b.name not in stored
    assert rows() == expected


def test_stale_drop_cannot_overwrite_recovery_and_failed_backup_never_overwrites_original(tmp_path, monkeypatch):
    a = saved(tmp_path, 'A', 2)
    b = saved(tmp_path, 'B', 1, a.name)
    op = dict(project=str(tmp_path), id=b.name, placement='root', revision=tree.layout().revision)
    path = session.sessions_dir().parent / 'conversation-tree.json'
    path.write_bytes(b'incomplete')
    with monkeypatch.context() as m:
        def refuse_backup(*_):
            raise PermissionError()
        m.setattr(type(path), 'rename', refuse_backup)
        assert rows() == [('A', '', 0), ('B', a.name, 1)]
        assert path.read_bytes() == b'incomplete'
        with pytest.raises(tree.TreeError, match='Cannot read'):
            tree.layout(move=op)
    for _ in range(2):
        with pytest.raises(tree.TreeError, match='changed'):
            tree.layout(move=op)
    assert tree.layout().revision != op['revision']
    assert rows() == [('A', '', 0), ('B', a.name, 1)]


def test_empty_nodes_share_layout_but_not_sessions_or_references(tmp_path):
    project, other = str(tmp_path), str(tmp_path / 'other')
    start = tree.layout(projects=[project, other])
    create = dict(project=project, action='create', revision=start.revision)
    outer = tree.layout(node=create).created_id
    with pytest.raises(tree.TreeError, match='changed'):
        tree.layout(node=create)
    for invalid in [dict(parent=outer, project=other), dict(parent='empty-missing')]:
        with pytest.raises(tree.TreeError, match='empty node'):
            tree.layout(node=dict(create, revision=tree.layout().revision, **invalid))
    inner = tree.layout(node=dict(create, revision=tree.layout().revision)).created_id
    assert not session.all_sessions()
    with pytest.raises(tree.TreeError):
        tree.references([outer], project)
    a = saved(tmp_path, 'A', 1)
    for sid, target in [(inner, outer), (a.name, inner)]:
        tree.layout(move=dict(id=sid, target=target, project=project, placement='inside',
                              revision=tree.layout().revision))
    current = tree.layout()
    assert [(s['id'], p, d) for s, p, d in current.walk(include_empty=True)] == [
        (outer, '', 0), (inner, outer, 1), (a.name, inner, 2)]
    assert rows() == [('A', '', 0)]
    delete = dict(action='delete', id=inner, project=project, revision=current.revision)
    for invalid in [dict(project=other), dict(id=a.name), dict(action='rename', title=' ')]:
        with pytest.raises(tree.TreeError):
            tree.layout(node=dict(delete, **invalid))
    tree.layout(node=delete)
    assert tree.layout().children[outer] == [a.name]
    assert rows() == [('A', '', 0)]
