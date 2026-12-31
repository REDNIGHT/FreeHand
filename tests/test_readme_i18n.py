"""Exercise the offline checker against the published pages and deliberately broken copies."""
from pathlib import Path
import re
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


def test_insert_feature_before_existing_modules(pages):
    for page in pages.glob("README*.md"):
        text = page.read_text(encoding="utf-8")
        text = re.sub(r"(?m)(^## |^\| \[|\]\(#)(\d+)(?=[ -])",
                      lambda m: f"{m[1]}{int(m[2]) + 1:02}", text)
        language = "zh" if page.name == "README.zh-CN.md" else "en"
        image = f"example-{language}.gif"
        (pages / ASSETS / image).touch()
        text = text.replace("| [02 ", "| [01 Example](#01-example) | Example |\n| [02 ", 1)
        text = text.replace("## 02 ", f"## 01 Example\n\n![Example]({ASSETS.as_posix()}/{image})\n\n## 02 ", 1)
        page.write_text(text, encoding="utf-8")
    result = check(pages)
    assert result.returncode == 0, result.stderr

    page = pages / "README.md"
    text = page.read_text(encoding="utf-8").replace("no separate daily cap", "a daily cap")
    page.write_text(text, encoding="utf-8")
    result = check(pages)
    assert result.returncode == 1
    section = re.search(r"^## (\d+) Scheduled tasks$", text, re.M)[1]
    assert f"{section}: restore 'no separate daily cap'" in result.stderr


def test_fewer_features_and_more_expandable_items(pages):
    for page in pages.glob("README*.md"):
        text = page.read_text(encoding="utf-8")
        # Drop the last section and its links, then add a small feature after the existing extras.
        last = re.findall(r"^## (\d+) ", text, re.M)[-1]
        text = re.sub(rf"^## {last} .*?(?=^## )", "", text, flags=re.M | re.S)
        text = re.sub(rf"^(?:\| )?\[.*?\]\(#{last}-.*\n", "", text, flags=re.M)
        language = "zh" if page.name == "README.zh-CN.md" else "en"
        image = f"extra-{language}.png"
        (pages / ASSETS / image).touch()
        extra = f"<details>\n<summary>Extra</summary>\n\n![Extra]({ASSETS.as_posix()}/{image})\n\n</details>"
        run = text.rindex("\n## ", 0, text.index("```bash"))
        page.write_text(text[:run] + "\n" + extra + "\n" + text[run:], encoding="utf-8")
    result = check(pages)
    assert result.returncode == 0, result.stderr


def test_extra_module_in_one_language_is_rejected(pages):
    page = pages / "README.es.md"
    text = page.read_text(encoding="utf-8")
    last = int(re.findall(r"^## (\d+) ", text, re.M)[-1])
    text = text.replace("## Otras funciones", f"## {last + 1:02} Extra\n\n## Otras funciones")
    page.write_text(text, encoding="utf-8")
    result = check(pages)
    assert result.returncode == 1
    assert "README.es.md: restore modules" in result.stderr


def test_local_number_formats_and_reworded_heading(pages):
    page = pages / "README.fr.md"
    text = page.read_text(encoding="utf-8")
    text = text.replace("3 520", "3.520").replace("1 600", "1 600").replace("50 000", "50\u00a0000")
    text = text.replace("39,47 s", "39.47 secondes").replace("13,16 Ko", "13.16 KB")
    text = text.replace("Aperçu et annotation des images", "Voir les SVG !")
    text = text.replace("-aperçu-et-annotation-des-images", "-voir-les-svg-")
    page.write_text(text, encoding="utf-8")
    result = check(pages)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name,old,new,hint", [
    ("README.md", "(README.ko.md)", "(README.ja.md)", "language navigation"),
    ("README.ja.md", "**日本語**", "[日本語](README.ja.md)", "language navigation"),
    ("README.fr.md", "-tâches-planifiées", "-taches-planifiees", "-tâches-planifiées"),
    ("README.es.md", "#cómo-ejecutar-esta-versión", "#run", "launch link"),
    ("README.zh-CN.md", "| [02 ", "| [03 ", "overview table"),
    ("README.ko.md", "## 03 ", "### 03 ", "modules 01"),
    ("README.md", "-waterfall)", "-wrong)", "shortcut "),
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
    before, first = page.read_text(encoding="utf-8").split("## 01 ")
    first, second = first.split("## 02 ")
    second, after = second.split("## 03 ")
    page.write_text(f"{before}## 01 {second}## 02 {first}## 03 {after}", encoding="utf-8")
    result = check(pages)
    assert result.returncode == 1
    assert "README.md: 01: use these images in order" in result.stderr


def test_missing_readme_screenshot_and_animation(pages):
    (pages / "README.ko.md").unlink()
    (pages / ASSETS / "reference-zh.png").unlink()
    (pages / ASSETS / "timeline-en.gif").unlink()
    result = check(pages)
    assert result.returncode == 1
    assert "README.ko.md: restore" in result.stderr
    assert re.search(r"README\.zh-CN\.md: \d+: restore missing image: .*reference-zh.png", result.stderr)
    assert re.search(r"README\.es\.md: \d+: restore missing image: .*timeline-en.gif", result.stderr)


@pytest.mark.parametrize("path", ["/Users/example/code", "/home/example/code", r"C:\Users\example\code", "~/example"])
def test_reports_private_paths_without_echoing_them(pages, path):
    with (pages / "README.es.md").open("a", encoding="utf-8") as page:
        page.write(f"\n`{path}`\n")
    result = check(pages)
    assert result.returncode == 1
    assert "README.es.md: line" in result.stderr and "private path" in result.stderr
    assert path not in result.stderr
