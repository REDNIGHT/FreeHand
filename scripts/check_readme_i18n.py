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
# Check the permissions note, not the delay example or the optional AI follow-up above it.
SCHEDULE_NOTES = {
    "README.md": ("conversation’s permissions", "local service", "Save and enable", "may incur costs",
                  "no separate daily cap", "Switching worktrees pauses"),
    "README.zh-CN.md": ("普通对话权限", "本地服务", "保存并启用", "可能产生费用", "不另设每日上限", "切换工作树会暂停"),
    "README.ja.md": ("通常の会話と同じ権限", "ローカルサービス", "Save and enable", "料金がかかる",
                     "日次上限はありません", "作業ツリーを切り替えると予約は一時停止"),
    "README.ko.md": ("일반 대화와 같은 권한", "로컬 서비스", "Save and enable", "요금이 발생",
                     "별도의 일일 한도는 없습니다", "작업 트리를 전환하면 예약이 일시 중지"),
    "README.fr.md": ("droits de la conversation", "service local", "Save and enable", "peuvent être facturés",
                     "n’ont pas de plafond quotidien", "Changer de répertoire de travail suspend le plan"),
    "README.es.md": ("permisos de la conversación", "servicio local", "Save and enable", "pueden tener coste",
                     "no tienen un límite diario", "cambias de árbol de trabajo, el plan se pausa"),
}
IMAGE = re.compile(r'(?:!\[[^\]\n]+\]\(|<img\b[^>]*?\bsrc=")(docs/assets/rednight/[^\s")]+)')
ASSET = re.compile(r"docs/assets/rednight/([a-z0-9-]+)-(?:zh|en)\.(png|gif)")
# Use the screenshots as language-independent identifiers, not the current chapter numbers.
SHORTCUTS = {"annotate", "library", "tasks", "bot", "board"}
FEATURE_TERMS = {
    "annotate": ("GIF", "WebP", "APNG"),
    "rules": ("AGENTS.md",),
    "library": ("`//`", "GitHub"),
    "tasks": (".tasks/",),
    "bot": ("Bot",),
    "worktrees": ("`git worktree list`", "`hg root`"),
}
FORK = "https://github.com/REDNIGHT/FreeHand"
UPSTREAM = "https://github.com/microsoft/FreeHand"
COMMANDS = f'''git clone {FORK}.git
cd FreeHand
uv sync --frozen
export FREEHAND_HOME="$HOME/.freehand-rednight"
uv run --frozen freehand web'''
PRIVATE_PATH = re.compile(r"file://|[/\\](?:Users|home|Volumes)[/\\]|/private/(?:tmp|var)/|~/|\.freehand-dev/", re.I)


def slug(title: str) -> str:
    # The numbered titles are unique plain text. GitHub keeps accents, CJK, underscores and hyphens.
    return re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")


def check_benchmark(number: str, section: str):
    # Normalize thousands before decimal commas, including French narrow spaces and East Asian ten-thousands.
    text = re.sub(r"(?<=\d)[., \u00a0\u202f](?=\d{3}(?!\d))", "", section)
    text = re.sub(r"(\d+)\s*[万만]", r"\g<1>0000", text)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    numbers = re.findall(r"\d+(?:\.\d+)?", text)
    for count in ("3520", "1600", "50000", "500"):
        if count not in numbers:
            yield f"{number}: restore benchmark count {count} (events, tool calls or switches)"

    if not all(token in section for token in ("Chrome", "Intel", "Mac")):
        yield f"{number}: specify Chrome on an Intel Mac for the local benchmark"

    units = {
        "seconds": "s", "secondes": "s", "segundos": "s", "秒": "s", "초": "s",
        "milliseconds": "ms", "millisecondes": "ms", "milisegundos": "ms",
        "毫秒": "ms", "ミリ秒": "ms", "밀리초": "ms", "Mo": "MB", "Ko": "KB",
    }
    pattern = r"(\d+(?:\.\d+)?)\s*(ms|s\b|MB|KB|" + "|".join(units) + ")"
    table, notes = [], []
    for line in text.splitlines():
        values = table if line.startswith("|") else notes
        for value, unit in re.findall(pattern, line):
            values.append(f"{value} {units.get(unit, unit)}")
    expected = ["39.47 s", "174 ms", "40.18 s", "62.5 ms", "11.83 MB", "13.16 KB"]
    if table != expected:
        yield f"{number}: check benchmark table values and units in order: " + ", ".join(expected)
    for value in ("39.47 s", "174 ms", "46.7 ms"):
        if value not in notes:
            yield f"{number}: restore {value} in the benchmark summary or index result"


def artwork(section: str) -> tuple[tuple[str, str], ...]:
    return tuple(m.groups() for path in IMAGE.findall(section) if (m := ASSET.fullmatch(path)))


def layout(text: str):
    # The first unnumbered section after the numbered guide contains the expandable extras.
    sections = re.split(r"(?m)^## ", text)[2:]
    modules = {}
    for section in sections:
        if not re.match(r"\d+\b", section):
            return modules, artwork(section)
        modules[f"{len(modules) + 1:02}"] = artwork(section)
    return modules, ()


def check_images(section: str, images: tuple[tuple[str, str], ...], language: str):
    paths = IMAGE.findall(section)
    expected = [f"docs/assets/rednight/{stem}-{language}.{ext}" for stem, ext in images]
    if not expected:
        yield "include a localized screenshot with a description"
        return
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
    note = " ".join(re.findall(r"^> (.+)", intro, re.M))
    if re.findall(r"`([^`]+)`", note) != ["local-dev"]:
        yield "identify `local-dev` as the default branch in the introduction"
    for token in ("`main`", f"[`local-dev`]({FORK}/tree/local-dev)", "`pr/729-svg-preview`"):
        if f"| {token} |" not in run:
            yield f"explain {token} in the branch table"


def check_page(name: str, text: str, modules: dict, extras_art: tuple):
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
    end = 1 + len(modules)
    if not modules or numbers != list(modules) or sections[1:end] != numbered:
        yield "restore modules 01 onward in the same order as README.zh-CN.md"
        return

    image_language = "zh" if name == "README.zh-CN.md" else "en"
    yield from check_images(intro, (("conversations", "png"),), image_language)
    contents = sections[0]
    links = re.findall(r"^\| *\[(\d+) [^\]\n]+\]\(#([^)]+)\)", contents, re.M)
    if [n for n, _ in links] != numbers:
        yield "list all modules in order in the overview table"
    for number, section in zip(numbers, numbered):
        title = section.partition("\n")[0]
        if (number, slug(title)) not in links:
            yield f"fix overview link {number}: use #{slug(title)}"
        for issue in check_images(section, modules[number], image_language):
            yield f"{number}: {issue}"

        stems = {stem for stem, _ in modules[number]}
        if stems & SHORTCUTS and f"](#{slug(title)})" not in intro:
            yield f"fix shortcut {number}: use #{slug(title)}"
        for stem, _ in modules[number]:
            for term in FEATURE_TERMS.get(stem, ()):
                if term not in section:
                    yield f"{number}: restore {term} in the feature description"
        if "timeline" in stems:
            yield from check_benchmark(number, section)
        if "schedule" in stems:
            warning = " ".join(re.findall(r"^> (.+)", section, re.M))
            for phrase in SCHEDULE_NOTES[name]:
                if phrase not in warning:
                    yield f"{number}: restore {phrase!r} in the scheduling permissions note"

    extras = sections[end] if len(sections) > end else ""
    title = extras.partition("\n")[0]
    if not title or f"](#{slug(title)})" not in contents:
        yield "link to the additional features after the last module"
    if extras.count("<details>") != len(extras_art) or extras.count("</details>") != len(extras_art):
        yield "give each additional feature its own expandable section"
    for issue in check_images(extras, extras_art, image_language):
        yield f"additional features: {issue}"

    run = next((section for section in sections if "```bash" in section), "")
    yield from check_run(intro, run)
    prose = " ".join(text.split())
    for token in ("OpenAI Responses", "HTTP 400"):
        if token not in prose:
            yield f"restore the note on {token}"
    for url in (
        UPSTREAM, f"{UPSTREAM}/blob/main/{name}", "https://microsoft.github.io/FreeHand/", "LICENSE",
        f"{FORK}/blob/local-dev/docs/scheduler.zh-CN.md", f"{FORK}/branches/all",
        f"{UPSTREAM}/pull/758", "docs/local-features.md", "docs/usage.md#undo",
    ):
        if f"]({url})" not in text:
            yield f"restore link to {url}"


def main() -> int:
    errors = []
    pages = {}
    for name in LANGUAGES:
        try:
            pages[name] = (ROOT / name).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            errors.append(f"{name}: restore the UTF-8 README file")
    if "README.zh-CN.md" in pages:
        modules, extras = layout(pages["README.zh-CN.md"])
        for name, text in pages.items():
            errors.extend(f"{name}: {problem}" for problem in check_page(name, text, modules, extras))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"Checked {len(LANGUAGES)} README translations.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
