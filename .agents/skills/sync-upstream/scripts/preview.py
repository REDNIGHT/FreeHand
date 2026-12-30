"""Inspect Microsoft main or preview a return to local-dev. No checkout, ref, index or FETCH_HEAD updates."""
import argparse
import os
import re
import subprocess
import tempfile

OFFICIAL = 'https://github.com/microsoft/FreeHand.git'


def git(*args, env, accept=(0,)):
    run = subprocess.run(['git', *args], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if run.returncode not in accept:
        raise SystemExit(f'Git 操作失败（{run.returncode}），停止检查。请核对仓库、网络和 Git 版本。')
    if args[0] == 'merge-tree' and run.returncode == 1 and b'\0' not in run.stdout.rstrip(b'\0'):
        raise SystemExit('试合并报告冲突但无文件列表，请人工复核。')
    return run.stdout.decode('utf-8', 'replace').rstrip('\n')


def official_tip(env):
    # Do not let an insteadOf rule or the fork's tracking branch silently select a different source.
    if git('ls-remote', '--get-url', OFFICIAL, env=env) != OFFICIAL:
        raise SystemExit('微软仓库 URL 被重写，停止。')
    remote = ('-c', 'credential.helper=', '-c', 'http.followRedirects=false')
    line = git(*remote, 'ls-remote', '--exit-code', OFFICIAL, 'refs/heads/main', env=env)
    if not re.fullmatch(r'[0-9a-f]{40}\trefs/heads/main', line):
        raise SystemExit('无法确认官方 main 的提交。')
    sha = line.split()[0]
    git(*remote, 'fetch', '--no-tags', '--no-write-fetch-head', '--no-recurse-submodules',
        '--no-auto-maintenance', OFFICIAL, sha, env=env)
    return sha


def compare(left, right, env):
    bases = git('merge-base', '--all', left, right, env=env, accept=(0, 1)).splitlines()
    if len(bases) != 1:
        raise SystemExit('没有唯一共同祖先，请人工核对历史。')
    base = bases[0]
    print(f'共同祖先 {base}')
    print('接收方独有 / 待合入：', git('rev-list', '--left-right', '--count', f'{left}...{right}', env=env))
    if base == right:
        print('接收方已包含目标，无需合并。')
        return
    print(git('log', '--reverse', '--topo-order', '--format=%h %s', f'{base}..{right}', env=env))
    print(git('diff', '--shortstat', base, right, env=env))

    def paths(side):
        names = git('diff', '--name-only', '--no-renames', '-z', base, side, env=env)
        return set(names.split('\0')) - {''}

    shared = paths(left) & paths(right)
    print('双方均改动：', '、'.join(sorted(shared)) or '无')
    raw = git('merge-tree', '--write-tree', '--name-only', '--no-messages', '-z', left, right,
              env=env, accept=(0, 1))
    tree, *conflicts = raw.rstrip('\0').split('\0')
    if not tree:
        raise SystemExit('未生成合并树，停止。')
    if conflicts:
        print(f'冲突文件 {len(conflicts)} 个，需人工解决：', '、'.join(conflicts))
    elif base == left:
        if tree != git('rev-parse', f'{right}^{{tree}}', env=env):
            raise SystemExit('预演树与目标提交不一致，请人工复核。')
        print('可快进，树：', tree)
    else:
        print('非快进，无文本冲突，仍需验证双方行为。树：', tree)


def preview(mode):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1')

    def pointers():
        return (git('symbolic-ref', '-q', 'HEAD', env=env), git('rev-parse', '--verify', 'HEAD', env=env),
                git('rev-parse', '--verify', 'refs/heads/local-dev', env=env))

    branch, start, main = pointers()
    if branch in ('refs/heads/local-dev', 'refs/heads/main') or branch.startswith('refs/heads/pr/'):
        raise SystemExit('请在用户指定的开发分支检查。')
    if git('rev-parse', '--is-shallow-repository', env=env) != 'false':
        raise SystemExit('浅克隆不足以核实官方同步历史。')
    print(f'当前分支 {branch} {start}\n本地主线 local-dev {main}')
    if git('status', '--porcelain', '--untracked-files=all', env=env):
        print('注意：工作区不干净，以下仅比较已提交内容，不能直接合并。')
    objects = git('rev-parse', '--path-format=absolute', '--git-path', 'objects', env=env)
    with tempfile.TemporaryDirectory(prefix='fh-preview-') as tmp:
        # merge-tree writes objects even on conflict. Isolate those and the fetched packs together.
        scratch = dict(env, GIT_OBJECT_DIRECTORY=tmp, GIT_ALTERNATE_OBJECT_DIRECTORIES=objects)
        if mode == 'upstream':
            target = official_tip(scratch)
            print(f'微软 main → 当前分支，目标 {target}')
            compare(start, target, scratch)
        else:
            print('当前分支 → 本地 local-dev（只预演）')
            compare(main, start, scratch)
    if pointers() != (branch, start, main):
        raise SystemExit('检查期间分支或提交已变化，请重新检查。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('upstream', 'return'))
    preview(parser.parse_args().mode)
