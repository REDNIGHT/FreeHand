"""Web requests only edit plans. Dispatch stays in the local service."""
from .binding import check_project, directory, validate
from .storage import require


def handle(engine, action, data):
    store = engine.store
    if action == 'notices':
        return {'notices': store.notices(), 'markers': store.markers()}
    sid, token = data.get('session'), data.get('revision')
    folder = directory(sid)
    if action == 'save':
        store.change(sid, action, token, validate(folder, data))
    elif action != 'get':
        require(action in ('pause', 'run', 'delete') and token, '请选择当前会话的计划')
        if action == 'run':
            plan = store.get(sid)
            require(plan and plan['revision'] == token, '计划已变更，请刷新')
            require(plan['state'] != 'unconfirmed', '请编辑计划并确认使用当前对话权限')
            check_project(plan['spec'], folder)
        store.change(sid, action, token)
    if action != 'get':
        engine.changed.set()
    warning = ''
    if sid in store.failed_claims:
        warning = '定时任务未能启动，请检查计划文件权限和磁盘空间。'
    elif (store.home / 'scheduler.sqlite').exists():
        warning = '检测到旧版 scheduler.sqlite，旧计划未导入且不会执行。如需继续，请核对后重新创建。'
    return {'plan': store.get(sid), 'error': engine.error or warning}
