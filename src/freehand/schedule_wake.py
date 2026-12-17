"""Opt-in macOS login agent. The plist contains no prompts, shell, credentials or inherited environment."""
from __future__ import annotations

import hashlib
import os
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path

from freehand.runtime import pylaunch
from freehand.schedule_store import require


def command(action):
    if getattr(sys, 'frozen', False):
        return [sys.executable, '_schedule', action]
    return pylaunch.module_command('freehand.scheduler', action)


class Wake:
    def __init__(self, home):
        self.home = home.resolve()
        digest = hashlib.sha256(os.fsencode(self.home)).hexdigest()[:16]
        self.label = 'ai.freehand.scheduler.' + digest
        self.path = Path.home() / 'Library' / 'LaunchAgents' / (self.label + '.plist')
        self.disabled = home / (self.label + '.disabled')

    def state(self):
        if sys.platform != 'darwin':
            return None
        return 'enabled' if self.path.exists() else 'disabled' if self.disabled.exists() else 'absent'

    def definition(self):
        env = {'FREEHAND_HOME': str(self.home), 'PATH': '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin'}
        if not getattr(sys, 'frozen', False):
            env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])
        return {'Label': self.label, 'ProgramArguments': command('wake'), 'EnvironmentVariables': env,
                'RunAtLoad': True, 'StartInterval': 60, 'ProcessType': 'Background', 'WorkingDirectory': str(self.home)}

    def launchctl(self, *args):
        try:
            result = subprocess.run(['/bin/launchctl', *args], timeout=15, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError('无法连接 launchd，请检查登录状态') from None
        return result.returncode

    def change(self, action):
        require(sys.platform == 'darwin' and action in ('enable', 'disable', 'remove'), '仅支持 macOS 登录用户')
        domain = f'gui/{os.getuid()}'
        service = domain + '/' + self.label
        require(not self.path.is_symlink(), '启动项路径无效')
        if self.path.exists():
            require(plistlib.loads(self.path.read_bytes()).get('Label') == self.label, '启动项与当前目录不匹配')
        if not self.launchctl('print', service):
            require(not self.launchctl('bootout', service), '无法停用启动项')
        if action == 'enable':
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as tmp:
                plistlib.dump(self.definition(), tmp)
            os.replace(tmp.name, self.path)
            if self.launchctl('bootstrap', domain, str(self.path)):
                self.path.unlink(missing_ok=True)
                raise ValueError('启动项启用失败，请检查 macOS 后台项目权限')
            self.disabled.unlink(missing_ok=True)
        else:
            self.path.unlink(missing_ok=True)
            if action == 'disable':
                self.disabled.touch(mode=0o600)
            else:
                self.disabled.unlink(missing_ok=True)
