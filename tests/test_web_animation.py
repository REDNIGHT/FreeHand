"""Animated image playback in the fitted viewer, with local frames and a simulated model."""
import pytest

from browser_ui import click, key, review_screenshots
from fakes import FakeResponses, say
from test_web_text_quotes import drag_between
import test_web_e2e_more as e2e

page = e2e.page


def make_animation(path, fmt):
    from PIL import Image, ImageDraw

    frames = []
    for i, color in enumerate(['#e15850', '#1d9a63', '#3264df']):
        image = Image.new('RGB', (480, 240), color)
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((40, 40, 440, 200), 20, fill='#f5f6ff')
        x = 80 + 120 * i
        draw.ellipse((x, 80, x + 80, 160), fill=color)
        frames.append(image)
    frames[0].save(path, format=fmt, save_all=True, append_images=frames[1:], duration=[300, 700, 1200], loop=0)
    frames[0].save(path.with_name('still.png'))


@pytest.mark.parametrize('fmt', ['GIF', 'PNG', 'WEBP'])
def test_timed_preview_and_region_quote(page, tmp_path, fmt):
    name = 'motion.' + fmt.lower()
    make_animation(tmp_path / name, fmt)
    srv = FakeResponses([[say(f'![动图]({name}) ![静态图](still.png)')], [say('收到')]])
    httpd, hub = e2e.serve(tmp_path, srv.url, page)
    try:
        page.eval("freehandLanguage('zh')")
        e2e.send(page, '查看动画')
        page.wait_for("view.state && !view.state.busy && !!log.querySelector('.say img')?.naturalWidth")
        click(page, '.say img')
        page.wait_for("picture.querySelector('.animation-seek')?.valueAsNumber > 0", timeout=5)
        click(page, '.animation-toggle')
        assert page.eval("picture.querySelector('.animation-toggle').title") == '播放'
        assert page.eval("picture.querySelector('.animation-seek').max") == '2200'
        page.eval("""const slider = picture.querySelector('.animation-seek');
          for (const t of [1050, 50, 1900, 625]) { slider.value = t; slider.dispatchEvent(new Event('input')); }
          true""")
        page.wait_for("picture.querySelector('.animation-clock').textContent.startsWith('00:00.625')")
        pixel = "picture.querySelector('canvas').getContext('2d').getImageData(10,10,1,1).data"
        assert page.eval(f'{pixel}[1] > 130 && {pixel}[0] < 60')
        key(page, ' ')
        page.wait_for("input.value.includes('00:00.625')")
        assert page.eval("picture.open && !view.images.length")
        click(page, '.animation-toggle')
        page.wait_for('slider.valueAsNumber !== 625')
        x, y = page.eval("""(() => { const r = picture.querySelector('img').getBoundingClientRect();
          return [r.left, r.top]; })()""")
        drag_between(page, (x + 180, y + 60), (x + 300, y + 180), modifiers=1)
        assert page.eval("picture.querySelector('.animation-toggle').title") == '播放'
        page.eval("slider.value = 750; slider.dispatchEvent(new Event('input')); true")
        page.wait_for("picture.querySelector('.animation-clock').textContent.includes('00:00.750')")
        if fmt == 'GIF':
            review_screenshots(page, 'animation-quote')
        key(page, ' ')
        page.wait_for("input.value.includes('00:00.750')")
        assert page.eval("!picture.querySelector('.picture-region') && picture.open")
        if fmt == 'GIF':
            page.set_viewport(390, 700)
            page.wait_for("""(() => {
              const bounds = selector => picture.querySelector(selector).getBoundingClientRect();
              const canvas = bounds('canvas'), img = bounds('img'), bar = bounds('.animation-controls');
              return canvas.width < 390 && canvas.width === img.width && canvas.x === img.x && canvas.y === img.y
                && bar.top >= bounds('.picture-stage').bottom && bar.right <= innerWidth;
            })()""")
            x, y, end = page.eval("""(() => {
              const r = slider.getBoundingClientRect();
              return [r.left + 12, r.top + r.height / 2, r.right - 12];
            })()""")
            drag_between(page, (x, y), (end, y))
            page.wait_for(f'{pixel}[2] > 190 && {pixel}[1] < 120')
            assert page.eval('slider.valueAsNumber > 1500')
            review_screenshots(page, 'animation-mobile')
            click(page, '.picture-next')
        else:
            key(page, 'ArrowRight')
        page.wait_for("picture.querySelector('.picture-name').textContent === '静态图' && "
                      "picture.querySelector('img')?.naturalWidth === 480")
        assert not page.eval("!!picture.querySelector('.animation-controls')")
        key(page, 'Escape')
        click(page, '#input')
        key(page, 'Enter')
        page.wait_for("!view.state.busy && log.innerText.includes('收到')")
        folder = hub.controller(page.eval('view.session')).dir / 'image-blobs'
        saved = next(f for f in folder.glob('reply-1-*') if f.read_bytes() == (tmp_path / name).read_bytes())
        text = srv.requests[-1]['input'][-1]['content'][0]['text']
        assert '@ 00:00.625</q>' in text and '@ 00:00.750</q>' in text
        assert 'x=180, y=60, width=120, height=120' in text and text.count(str(saved)) == 2
        assert not page.exceptions
    finally:
        e2e.stop(httpd, srv)
