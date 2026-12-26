"""One-time offline extraction of flow state. Close Freehand and its scheduler before running."""
import argparse
import json
import os
from pathlib import Path

from freehand import session, waterfall


def split(folder):
    source = folder / 'config.json'
    target = folder / waterfall.FILE
    config = json.loads(source.read_text(encoding='utf-8'))
    if 'waterfall' not in config:
        return False
    with session.locked(folder):
        config = json.loads(source.read_text(encoding='utf-8'))
        task = config.pop('waterfall')
        if task is not None:
            waterfall.validate_task(task, folder)
        if target.exists():
            # Resume if an earlier run wrote the task but did not yet remove the original field.
            if waterfall.load_task(folder) != task:
                raise ValueError(f'{target} 与 config.json 不一致，未覆盖。')
        elif task is None:
            session.set_flag(folder, 'keep_empty', True)
        else:
            session._atomic_write_json(target, task)
        session._atomic_write_json(source, config)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, required=True, help='Freehand data directory containing sessions/')
    args = parser.parse_args()
    root = args.home.resolve() / 'sessions'
    if not root.is_dir():
        parser.error(f'找不到会话目录：{root}')
    os.environ['FREEHAND_HOME'] = str(root.parent)
    count = sum(split(folder) for folder in root.iterdir() if not folder.is_symlink()
                and (folder / 'session.json').is_file() and (folder / 'config.json').is_file())
    print(f'已转换 {count} 个会话。')


if __name__ == '__main__':
    main()
