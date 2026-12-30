"""Thumbnails are only a display derivative of an already authorized image."""
from io import BytesIO

import pytest

from test_workbench import client as isolated_server

Image = pytest.importorskip('PIL.Image')
project = isolated_server


def test_large_reply_thumbnail_is_cached_and_original_is_still_frozen(project, monkeypatch):
    from freehand import thumbnails

    root = project.hub.cwd
    source = root / 'chart.png'
    Image.new('RGBA', (2000, 1600), (255, 0, 0, 128)).save(source)
    initial = source.read_bytes()
    c = project.hub.create(root)
    url = f'/api/sessions/{c.dir.name}/file?path=chart.png'
    original = url + '&reply=1'
    preview = original + '&thumbnail=1'
    headers, small = project.raw(preview)
    assert headers['Content-Type'] == 'image/png'
    with Image.open(BytesIO(small)) as img:
        assert img.size == (500, 400) and img.getpixel((0, 0))[3] == 128
    source.unlink()
    with monkeypatch.context() as patch:
        patch.setattr(thumbnails, '_resize', lambda *args: pytest.fail('cached thumbnail decoded again'))
        assert project.raw(preview)[1] == small
    assert project.raw(original)[1] == initial
    assert project.request(url + '&thumbnail=1')[0] == 404
    Image.new('RGB', (2000, 1600), 'blue').save(source)
    assert project.raw(url + '&reply=2&thumbnail=1')[1] != small
    assert project.raw(original)[1] == initial
    assert project.request(url + '&thumbnail=1', token=False)[0] in (401, 403)


def test_history_and_queue_use_small_previews_without_changing_the_attachment(project):
    c = project.hub.create(project.hub.cwd)
    for path, route in [(c.dir, 'images'), (c.dir / '.state/queue', 'queued-images')]:
        folder = path / 'images'
        folder.mkdir(parents=True, exist_ok=True)
        image = folder / '0001.jpg'
        Image.new('RGB', (1600, 800), 'orange').save(image)
        raw = image.read_bytes()
        url = f'/api/sessions/{c.dir.name}/{route}/0001.jpg'
        headers, small = project.raw(url + '?thumbnail=1')
        assert headers['Content-Type'] == 'image/jpeg'
        assert Image.open(BytesIO(small)).size == (336, 168)
        assert project.raw(url)[1] == raw == image.read_bytes()
        Image.new('RGB', (1600, 800), 'green').save(image)
        assert project.raw(url + '?thumbnail=1')[1] != small


def test_animated_small_or_unreadable_images_are_not_reencoded(tmp_path):
    from freehand import thumbnails

    data = BytesIO()
    Image.new('RGB', (900, 500), 'red').save(data, 'GIF', save_all=True,
                                               append_images=[Image.new('RGB', (900, 500), 'green')])
    tiny = BytesIO()
    Image.new('RGB', (32, 16)).save(tiny, 'PNG')
    for raw, kind in [(data.getvalue(), 'image/gif'), (tiny.getvalue(), 'image/png'), (b'invalid', 'image/jpeg')]:
        assert thumbnails.thumbnail(tmp_path, raw, kind) == (raw, kind)


def test_thumbnail_cache_is_bounded_and_optional(tmp_path, monkeypatch):
    from freehand import thumbnails

    monkeypatch.setattr(thumbnails, 'CACHE_LIMIT', 2)
    cache = tmp_path / '.state' / 'thumbnails'
    cache.mkdir(parents=True)
    for color in ('blue', 'green', 'red'):
        data = BytesIO()
        Image.new('RGB', (1920, 1080), color).save(data, 'JPEG')
        small, kind = thumbnails.thumbnail(tmp_path, data.getvalue(), 'image/jpeg')
        assert kind == 'image/jpeg' and Image.open(BytesIO(small)).height == 400
    assert len(list(cache.glob('*.thumb'))) == 2
    for file in cache.iterdir():
        file.write_bytes(b'not an image')
    assert thumbnails.thumbnail(tmp_path, data.getvalue(), 'image/jpeg')[0] == small
    # A missing session must not be recreated by a late thumbnail request.
    missing = tmp_path / 'deleted'
    assert thumbnails.thumbnail(missing, data.getvalue(), 'image/jpeg')[0] == small
    assert not missing.exists()
    for file in cache.iterdir():
        file.unlink()
    cache.rmdir()
    cache.touch()
    assert thumbnails.thumbnail(tmp_path, data.getvalue(), 'image/jpeg')[0] == small
