"""The per-session bookmark endpoint accepts display coordinates, never transcript content."""
import test_server

client = test_server.client


def test_reading_position_is_scoped_to_one_recent_page_and_can_be_cleared(client):
    sid, other = [client.request('/api/sessions', {'project': None})[1]['id'] for _ in range(2)]
    path = f'/api/sessions/{sid}'
    recent = path + '?page=recent'
    endpoint = path + '/reading-position'
    data = dict(turn=3, at=1234000, block=1, offset=54, top=-21, line=30, total=9, tail=20)
    assert 'reading' not in client.request(recent)[1]
    assert client.request(endpoint, data)[0] == 200
    for invalid in [dict(data, text='not a coordinate'), dict(data, offset='invalid'), dict(data, turn=9)]:
        assert client.request(endpoint, invalid)[0] == 409
    assert client.request(recent)[1]['reading'] == data
    assert 'reading' not in client.request(path)[1]
    assert 'reading' not in client.request(f'/api/sessions/{other}?page=recent')[1]
    assert client.request(endpoint, {'bottom': True})[0] == 200
    assert 'reading' not in client.request(recent)[1]


def test_unreadable_bookmark_is_reported_without_hiding_conversation(client):
    sid = client.request('/api/sessions', {'project': None})[1]['id']
    path = client.hub.controller(sid).dir / 'reading-position.json'
    path.write_text('broken')
    status, page = client.request(f'/api/sessions/{sid}?page=recent')
    assert status == 200 and 'history' in page and page['reading_error']
    assert path.read_text() == 'broken'
