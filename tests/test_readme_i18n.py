"""Exercise the offline checker against the published pages and deliberately broken copies."""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path("scripts/check_readme_i18n.py")
ASSETS = Path("docs/assets/rednight")


def check(root):
    return subprocess.run([sys.executable, "-I", "-S", str(root / SCRIPT)], capture_output=True, encoding="utf-8")


def test_landing_pages_are_consistent_without_site_packages():
    result = check(ROOT)
    assert result.returncode == 0, result.stderr
    assert "6 README" in result.stdout


@pytest.fixture
def pages(tmp_path):
    (tmp_path / SCRIPT.parent).mkdir()
    shutil.copy(ROOT / SCRIPT, tmp_path / SCRIPT)
    for page in ROOT.glob("README*.md"):
        shutil.copy(page, tmp_path)
    (tmp_path / ASSETS).mkdir(parents=True)
    for image in (ROOT / ASSETS).iterdir():
        (tmp_path / ASSETS / image.name).touch()
    return tmp_path


def test_local_number_formats_and_reworded_heading(pages):
    page = pages / "README.fr.md"
    text = page.read_text(encoding="utf-8")
    text = text.replace("3 520", "3.520").replace("1 600", "1 600").replace("50 000", "50\u00a0000")
    text = text.replace("39,47 s", "39.47 secondes").replace("13,16 Ko", "13.16 KB")
    text = text.replace("03 Aperçu et annotation des images", "03 Voir les SVG !")
    text = text.replace("#03-aperçu-et-annotation-des-images", "#03-voir-les-svg-")
    page.write_text(text, encoding="utf-8")
    result = check(pages)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name,old,new,hint", [
    ("README.md", "(README.ko.md)", "(README.ja.md)", "language navigation"),
    ("README.ja.md", "**日本語**", "[日本語](README.ja.md)", "language navigation"),
    ("README.fr.md", "#08-tâches-planifiées", "#08-taches-planifiees", "#08-tâches-planifiées"),
    ("README.es.md", "#cómo-ejecutar-esta-versión", "#run", "launch link"),
    ("README.zh-CN.md", "| [02 ", "| [03 ", "overview table"),
    ("README.ko.md", "## 03 ", "### 03 ", "modules 01"),
    ("README.md", "#10-waterfall", "#wrong", "shortcut 10"),
    ("README.ja.md", "board-en.png", "board-zh.png", "board-en.png"),
    ("README.zh-CN.md", "memory-zh.png", "memory-en.png", "memory-zh.png"),
    ("README.fr.md", "region-en.png", "region-zh.png", "region-en.png"),
    ("README.es.md", "`//`", "`/`", "restore `//`"),
    ("README.md", "#other-features", "#other", "additional features"),
    ("README.ja.md", "flow-notes-en.png", "bot-en.png", "flow-notes-en.png"),
    ("README.zh-CN.md", "bookmarks-zh.png", "bookmarks-en.png", "bookmarks-zh.png"),
    ("README.zh-CN.md", "slider-zh.png", "slider-en.png", "slider-zh.png"),
    ("README.zh-CN.md", "<details>\n<summary>对话模式", "<summary>对话模式", "expandable"),
    ("README.es.md", "`.tasks/`", "`tasks`", "restore .tasks/"),
    ("README.fr.md", "AGENTS.md", "AGENT.md", "restore AGENTS.md"),
    ("README.ko.md", "APNG", "PNG", "APNG"),
    ("README.zh-CN.md", "`pr/729-svg-preview`", "`pr/*`", "branch table"),
    ("README.md", "tree-en.png", "tree-zh.png", "tree-en.png"),
    ("README.zh-CN.md", "timeline-zh.gif", "timeline-en.gif", "timeline-zh.gif"),
    ("README.zh-CN.md", "picker-zh.png", "picker-en.png", "picker-zh.png"),
    ("README.es.md", "git-en.png", "hg-en.png", "git-en.png"),
    ("README.zh-CN.md", "/tree/local-dev", "/tree/main", "source link"),
    ("README.ja.md", "git clone https://", "git clone --branch main https://", "clone"),
    ("README.ko.md", "uv sync --frozen", "uv sync", "setup"),
    ("README.fr.md", "`local-dev`", "`main`", "default branch"),
    ("README.fr.md", "| `main` |", "| `master` |", "branch table"),
    ("README.md", "git worktree list", "git list", "git worktree list"),
    ("README.md", "no separate daily cap", "a limit of 30 per conversation per UTC day", "no separate daily cap"),
    ("README.zh-CN.md", "保存并启用", "保存", "保存并启用"),
    ("README.ja.md", "通常の会話と同じ権限", "別の権限", "通常の会話と同じ権限"),
    ("README.ko.md", "로컬 서비스", "외부 서비스", "로컬 서비스"),
    ("README.fr.md", "peuvent être facturés", "sont gratuits", "peuvent être facturés"),
    ("README.es.md", "el plan se pausa", "el plan sigue activo", "el plan se pausa"),
    ("README.zh-CN.md", "5 万", "6 万", "50000"),
    ("README.es.md", "1600", "16000", "1600"),
    ("README.fr.md", "39,47 s", "39,7 s", "39.47 s"),
    ("README.ko.md", "62.5밀리초", "62.5초", "62.5 ms"),
    ("README.fr.md", "13,16 Ko", "13,16 Mo", "13.16 KB"),
    ("README.ja.md", "46.7 ミリ秒", "146.7 ミリ秒", "46.7 ms"),
    ("README.fr.md", "(LICENSE)", "(MISSING)", "link to LICENSE"),
])
def test_reports_file_and_suggests_repair(pages, name, old, new, hint):
    page = pages / name
    text = page.read_text(encoding="utf-8")
    assert old in text
    page.write_text(text.replace(old, new, 1), encoding="utf-8")
    result = check(pages)
    assert result.returncode == 1
    assert name in result.stderr and hint in result.stderr, result.stderr


def test_reordered_modules_with_renumbered_headings(pages):
    page = pages / "README.md"
    before, history = page.read_text(encoding="utf-8").split("## 01 ")
    history, worktrees = history.split("## 02 ")
    worktrees, after = worktrees.split("## 03 ")
    page.write_text(f"{before}## 01 {worktrees}## 02 {history}## 03 {after}", encoding="utf-8")
    result = check(pages)
    assert result.returncode == 1
    assert "README.md: 01:" in result.stderr and "timeline-en.gif" in result.stderr


def test_missing_readme_screenshot_and_animation(pages):
    (pages / "README.ko.md").unlink()
    (pages / ASSETS / "reference-zh.png").unlink()
    (pages / ASSETS / "timeline-en.gif").unlink()
    result = check(pages)
    assert result.returncode == 1
    assert "README.ko.md: restore" in result.stderr
    assert "README.zh-CN.md: 06: restore missing image" in result.stderr
    assert "README.es.md: 01: restore missing image" in result.stderr


@pytest.mark.parametrize("path", ["/Users/example/code", "/home/example/code", r"C:\Users\example\code", "~/example"])
def test_reports_private_paths_without_echoing_them(pages, path):
    with (pages / "README.es.md").open("a", encoding="utf-8") as page:
        page.write(f"\n`{path}`\n")
    result = check(pages)
    assert result.returncode == 1
    assert "README.es.md: line" in result.stderr and "private path" in result.stderr
    assert path not in result.stderr
