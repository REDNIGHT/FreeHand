"""Check the six REDNIGHT landing pages offline: python3 scripts/check_readme_i18n.py."""
from __future__ import annotations

from pathlib import Path
import re
import sys
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
LANGUAGES = {
    "README.md": "English",
    "README.zh-CN.md": "简体中文",
    "README.ja.md": "日本語",
    "README.ko.md": "한국어",
    "README.fr.md": "Français",
    "README.es.md": "Español",
}
# Each module has distinctive artwork, so renumbering a misplaced section cannot hide the move.
ARTWORK = {
    "01": ("tree", "reference"),
    "02": ("timeline",),
    "03": ("worktrees",),
    "04": ("git", "hg"),
    "05": ("schedule",),
    "06": ("before", "after", "viewer"),
}
FORK = "https://github.com/REDNIGHT/FreeHand"
UPSTREAM = "https://github.com/microsoft/FreeHand"
COMMANDS = f'''git clone --branch local-dev {FORK}.git freehand-rednight
cd freehand-rednight
uv sync --frozen
export FREEHAND_HOME="$HOME/.freehand-rednight"
uv run --frozen freehand web'''
PRIVATE_PATH = re.compile(r"file://|[/\\](?:Users|home|Volumes)[/\\]|/private/(?:tmp|var)/|~/|\.freehand-dev/", re.I)


def slug(title: str) -> str:
    # The numbered titles are unique plain text. GitHub keeps accents, CJK, underscores and hyphens.
    return re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")


def check_benchmark(section: str):
    # Normalize thousands before decimal commas, including French narrow spaces and East Asian ten-thousands.
    text = re.sub(r"(?<=\d)[., \u00a0\u202f](?=\d{3}(?!\d))", "", section)
    text = re.sub(r"(\d+)\s*[万만]", r"\g<1>0000", text)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    numbers = re.findall(r"\d+(?:\.\d+)?", text)
    for count in ("3520", "1600", "50000", "500"):
        if count not in numbers:
            yield f"02: restore benchmark count {count} (events, tool calls or switches)"

    if not all(token in section for token in ("Chrome", "Intel", "Mac")):
        yield "02: specify Chrome on an Intel Mac for the local benchmark"

    units = {
        "seconds": "s", "secondes": "s", "segundos": "s", "秒": "s", "초": "s",
        "milliseconds": "ms", "millisecondes": "ms", "milisegundos": "ms",
        "毫秒": "ms", "ミリ秒": "ms", "밀리초": "ms", "Mo": "MB", "Ko": "KB",
    }
    pattern = r"(\d+(?:\.\d+)?)\s*(ms|s\b|MB|KB|" + "|".join(units) + ")"
    table, notes = [], []
    for line in text.splitlines():
        values = table if line.startswith("|") else notes
        for number, unit in re.findall(pattern, line):
            values.append(f"{number} {units.get(unit, unit)}")
    expected = ["39.47 s", "174 ms", "40.18 s", "62.5 ms", "11.83 MB", "13.16 KB"]
    if table != expected:
        yield "02: check benchmark table values and units in order: " + ", ".join(expected)
    for value in ("39.47 s", "174 ms", "46.7 ms"):
        if value not in notes:
            yield f"02: restore {value} in the benchmark summary or index result"


def check_images(section: str, stems: tuple[str, ...], language: str):
    paths = re.findall(r'(?:!\[[^\]\n]+\]\(|<img\b[^>]*?\bsrc=")(docs/assets/rednight/[^\s")]+)', section)
    expected = [f"docs/assets/rednight/{stem}-{language}.{'gif' if stem == 'timeline' else 'png'}" for stem in stems]
    if paths != expected or re.search(r'<img\b(?![^>]*\balt="[^"]+")', section):
        yield f"use these images in order with descriptions: {', '.join(expected)}"
    for path in expected:
        if not (ROOT / path).is_file():
            yield f"restore missing image: {path}"


def check_run(intro: str, run: str):
    title = run.partition("\n")[0]
    shortcuts = intro.partition("\n# ")[0]
    if f"]({FORK}/tree/local-dev)" not in shortcuts:
        yield "point the source link at the local-dev branch"
    if not title or f"](#{slug(title)})" not in shortcuts:
        yield "point the launch link at the section with the bash commands"
    if f"```bash\n{COMMANDS}\n```" not in run or "`uv run --frozen freehand`" not in run:
        yield "restore the local-dev clone, setup and launch commands (web and terminal)"
    warning = " ".join(re.findall(r"^> (.+)", intro, re.M))
    if set(re.findall(r"`([^`]+)`", warning)) != {"main", "local-dev"}:
        yield "name only `main` and `local-dev` in the introductory branch warning"
    for token in ("`main`", f"[`local-dev`]({FORK}/tree/local-dev)"):
        if token not in warning or f"| {token} |" not in run:
            yield f"explain {token} in the introduction and branch table"
    for token in ("`feature/*`", "`fix/*`", "`refactor/*`", "`pr/*`"):
        if token not in run:
            yield f"restore {token} in the branch table"


def check_page(name: str, text: str):
    for line, value in enumerate(text.splitlines(), 1):
        if PRIVATE_PATH.search(unquote(value)):
            yield f"line {line}: replace private path with a relative path or $HOME"
        if len(value) > 120:
            yield f"line {line}: wrap to 120 characters"

    navigation = [f"**{label}**" if name == path else f"[{label}]({path})" for path, label in LANGUAGES.items()]
    if text.partition("\n\n")[0].split() != " · ".join(navigation).split():
        yield "fix language navigation at the top: " + " · ".join(navigation)

    intro, *sections = re.split(r"(?m)^## ", text)
    numbered = [section for section in sections if re.match(r"\d+\b", section)]
    numbers = [section.split()[0] for section in numbered]
    if numbers != list(ARTWORK):
        yield "restore modules 01–06 in order: conversations, history, worktrees, Git/Hg, schedules, SVG"
        return

    image_language = "zh" if name == "README.zh-CN.md" else "en"
    yield from check_images(intro, ("conversations",), image_language)
    contents = sections[0]
    links = re.findall(r"^\| *\[(\d+) [^\]\n]+\]\(#([^)]+)\)", contents, re.M)
    if [n for n, _ in links] != list(ARTWORK):
        yield "list all six modules in order in the overview table"
    modules = dict(zip(numbers, numbered))
    for number, section in modules.items():
        title = section.partition("\n")[0]
        if (number, slug(title)) not in links:
            yield f"fix overview link {number}: use #{slug(title)}"
        for issue in check_images(section, ARTWORK[number], image_language):
            yield f"{number}: {issue}"

    yield from check_benchmark(modules["02"])
    for command in ("freehand worktree list", "freehand worktree current"):
        if f"`{command}`" not in modules["03"]:
            yield f"03: restore `{command}`"
    scheduling = modules["05"]
    warning = " ".join(re.findall(r"^> (.+)", scheduling, re.M))
    if "macOS" not in scheduling or "UTC" not in warning or not re.search(r"(?<!\d)30(?!\d)", warning):
        yield "05: document macOS file events and the 30-call UTC budget in the permissions note"

    run = next((section for section in sections if "```bash" in section), "")
    yield from check_run(intro, run)
    prose = " ".join(text.split())
    for token in ("OpenAI Responses", "HTTP 400", "GPUI"):
        if token not in prose:
            yield f"restore the note on {token}"
    for url in (
        UPSTREAM, f"{UPSTREAM}/blob/main/{name}", "https://microsoft.github.io/FreeHand/", "LICENSE",
        f"{FORK}/blob/local-dev/docs/scheduler.zh-CN.md", f"{FORK}/branches/all",
        f"{FORK}/tree/feature/gpui-desktop/desktop-native", f"{UPSTREAM}/pull/758",
    ):
        if f"]({url})" not in text:
            yield f"restore link to {url}"


def main() -> int:
    errors = []
    for name in LANGUAGES:
        try:
            text = (ROOT / name).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            errors.append(f"{name}: restore the UTF-8 README file")
            continue
        errors.extend(f"{name}: {problem}" for problem in check_page(name, text))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"Checked {len(LANGUAGES)} README translations.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
