"""User-level browser input: hit-test real controls before sending pointer and keyboard events."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path


def click(page, selector, *, button="left"):
    page.actions.append({"click" if button == "left" else "rightClick": selector})
    hit_test = """(async () => {
      let node = document.querySelector(SELECTOR);
      if (!node || !node.checkVisibility() || node.disabled) return null;
      // Wait only for short transform animations (e.g. drawer slide-in) so the control does not move under the pointer.
      const settling = document.getAnimations().filter(a => {
        const end = a.effect?.getComputedTiming().endTime;
        const target = a.effect?.target;
        return a.playState === 'running' && Number.isFinite(end) && end <= 1000
          && target?.contains?.(node) && getComputedStyle(target).transform !== 'none';
      });
      if (settling.length) await Promise.all(settling.map(a => a.finished.catch(() => {})));
      node = document.querySelector(SELECTOR);
      if (!node || !node.checkVisibility() || node.disabled) return null;
      node.scrollIntoView({block: 'nearest', inline: 'nearest'});
      const r = node.getBoundingClientRect();
      for (const fx of [.5, .1, .9]) for (const fy of [.5, .1, .9]) {
        const x = r.x + r.width * fx, y = r.y + r.height * fy;
        if (node.contains(document.elementFromPoint(x, y))) return [x, y];
      }
      return null;
    })()""".replace("SELECTOR", json.dumps(selector))
    # Hover can reposition a control or replace it during rendering. Only move the pointer again, never replay a press.
    for _ in range(3):
        point = page.eval(hit_test)
        assert point, f"Control is hidden, disabled or covered: {selector}"
        x, y = point
        page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        if page.eval(f"((n) => n && !n.disabled && n.contains(document.elementFromPoint({x}, {y})))"
                     f"(document.querySelector({json.dumps(selector)}))"):
            break
    else:
        raise AssertionError(f"Control moved away from the pointer: {selector}")
    for kind in ("mousePressed", "mouseReleased"):
        page.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": button, "clickCount": 1})


def hover_worktree(page, selector):
    node = f'document.querySelector({json.dumps(selector)})'
    x, y = page.eval(f"""(() => {{
      const row = {node}.closest('.worktree-row');
      row.scrollIntoView({{block: 'nearest'}});
      const rect = row.getBoundingClientRect();
      return [rect.left + 12, rect.top + rect.height / 2];
    }})()""")
    page.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y})
    page.wait_for(f"getComputedStyle({node}).pointerEvents !== 'none'")


def click_worktree(page, selector):
    hover_worktree(page, selector)
    click(page, selector)


def key(page, name, modifiers=0):
    page.actions.append({"key": name, "modifiers": modifiers})
    special = {"Tab": 9, "Enter": 13, "Escape": 27, "Home": 36, "End": 35,
               "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40}
    code = special.get(name, ord(name.upper()) if len(name) == 1 else 0)
    physical = f"Key{name.upper()}" if len(name) == 1 and name.isalpha() else name
    for kind in ("keyDown", "keyUp"):
        event = {"type": kind, "key": name, "code": physical, "windowsVirtualKeyCode": code, "modifiers": modifiers}
        if kind == "keyDown" and not modifiers & (2 | 4 | 1):
            if name == "Enter":
                event["text"] = "\r"
            elif len(name) == 1:
                event["text"] = name
        page.call("Input.dispatchKeyEvent", event)


def review_screenshots(page, name):
    directory = os.environ.get("FREEHAND_UI_SCREENSHOTS")
    if not directory:
        return
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    theme = page.eval("document.documentElement.dataset.theme || 'system'")
    try:
        for variant in ("light", "dark"):
            page.eval(f"applyTheme({json.dumps(variant)})")
            page.eval("Promise.all(document.getAnimations().filter(a => a.playState === 'running' "
                      "&& Number.isFinite(a.effect?.getComputedTiming().endTime))"
                      ".map(a => a.finished.catch(() => {}))).then(() => true)")
            image = page.call("Page.captureScreenshot", {"format": "png"})
            (folder / f"{name}-{variant}.png").write_bytes(base64.b64decode(image["data"]))
    finally:
        page.eval(f"applyTheme({json.dumps(theme)})")


def check_checkout_times(page):
    assert page.eval("""(() => {
        const dates = [...document.querySelectorAll('.git-content .checkout-time')];
        return dates.length > 0 && dates.every(date => {
            const name = date.previousElementSibling?.getBoundingClientRect();
            const rect = date.getBoundingClientRect();
            if (date.closest('.checkout-ref')) {
                const tools = date.nextElementSibling.getBoundingClientRect();
                const center = box => box.top + box.height / 2;
                return name.width > 0 && rect.width > 0 && rect.left >= name.right && rect.right <= tools.left + 1
                    && Math.abs(center(rect) - center(name)) < 1 && Math.abs(center(rect) - center(tools)) < 1;
            }
            return name && name.width > 0 && rect.width > 0 && Math.abs(rect.left - name.right - 8) < 1
                && Math.abs(rect.top + rect.height / 2 - name.top - name.height / 2) < 1;
        });
    })()""")


def refresh_worktrees(page, selector='#drawer .refresh'):
    """Explicitly refresh a visible worktree surface and wait for the full snapshot, not just paths."""
    page.wait_for(f"document.querySelector({selector!r})?.checkVisibility() && "
                  "!!document.querySelector('[data-tree-project]')", timeout=35)
    page.eval(f"window.refreshControl = document.querySelector({selector!r}); refreshControl.click()")
    page.wait_for("!refreshControl.disabled && !document.querySelector('[data-refreshing]')", timeout=45)


def save_worktrees(client, folder=None):
    """Prepare a previously saved snapshot when testing actions other than refresh."""
    from freehand.worktree_snapshot import refresh
    assert list(refresh(client.hub.workbench, folder or client.hub.cwd))[-1]['stage'] == 'done'
