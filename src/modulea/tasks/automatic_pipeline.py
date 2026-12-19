"""用原计算预算、取消和日志启动已授权的全自动分析。"""
import json
import os
import subprocess
from tempfile import mkdtemp
from pathlib import Path

from contracts import require, safe_id


def run(settings, task, manager):
    """本任务每次启动保留独立诊断，科学进程从同一研究授权读取输入。"""
    payload = json.loads(task['payload'])
    joint = task['kind'] == 'joint_trial'
    fields={'run_id','key'} if joint else {'run_id'}
    if 'site_job' in payload:
        fields.update(('site_job','site_action'))
        if payload.get('site_action')=='freeze':
            fields.add('site_resume')
    require(set(payload) == fields, '自动分析任务只接受本研究登记编号。')
    system_job='site_job' in payload and payload['run_id'].startswith('systembatch_')
    safe_id(payload['run_id'], 'task' if joint else 'systembatch' if system_job else 'autorun')
    folder = settings.runtime_dir / 'automatic_pipeline_requests' / task['task_id']
    folder.mkdir(parents=True, exist_ok=True)
    attempt = Path(mkdtemp(prefix='attempt_', dir=folder))
    request, output = attempt / 'request.json', attempt / 'result.json'
    request.write_text(json.dumps(payload), encoding='utf-8')
    command = [
        settings.science_python, '-I', '-S', '-B', '-X', 'utf8',
        str(settings.project_root / 'tools/run_automatic_pipeline.py'),
        '--request-file', str(request), '--result-file', str(output),
        '--data-root', str(settings.data_root), '--study', task['study_id'],
    ]
    if joint or 'site_job' in payload:
        command.extend(('--joint-runtime', str(settings.runtime_dir)))
    if settings.science_tools_root is not None:
        command.extend(('--tools-root', str(settings.science_tools_root)))
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
        errors='replace', env=dict(os.environ, TEMP=str(attempt), TMP=str(attempt), PYTHONUTF8='1'),
    ) as child:
        for line in child.stdout:
            print(line, end='', flush=True)
            if line.startswith('PROGRESS '):
                manager.update(task['task_id'], progress={'step_zh': line[9:].strip(), 'done': 0, 'total': 1})
        require(child.wait() == 0 and output.is_file(), '自动分析未完成，请查看任务日志中的阶段原因。')
    result = json.loads(output.read_text('utf-8'))
    message = {
        'complete': '自动分析完成，报告可下载。',
        'partial': '可用结果及缺项说明已归档，报告可下载。',
        'paused': result.get('message_zh') or '请查看阶段记录。',
    }.get(result.get('state'))
    require(result.get('run_id') == payload['run_id'], '自动分析结果与登记任务不一致。')
    require(message, result.get('message_zh') or '自动分析未形成已登记的终态，请查看阶段记录。')
    manager.update(task['task_id'], progress={'step_zh': message, 'done': 1, 'total': 1})
    return message
