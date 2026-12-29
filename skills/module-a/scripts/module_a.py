"""Fixed local Module A compute client. Python 3.10+, standard library only."""
import argparse
import ctypes
import hashlib
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
import time
from uuid import uuid4
from zipfile import ZipFile, BadZipFile

PORT = 8780
API = '/api/v1'
MAX_UPLOAD = 16 * 1024 * 1024


def check(ok, message):
    if not ok:
        raise ValueError(message)


def identity():
    tid = os.environ.get('CODEX_THREAD_ID', '')
    check(re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', tid),
          '无法识别当前对话，只能查询。请在 Codex 本机对话中运行。')
    return hashlib.sha256(('modulea.compute.1:' + tid.lower()).encode()).hexdigest()


def send(method, path, body=None, headers=None, *, document=False):
    conn = HTTPConnection('127.0.0.1', PORT, timeout=120)
    try:
        conn.request(method, API + path, body, headers or {})
        reply = conn.getresponse()
        raw = reply.read()
        if reply.status not in (200, 201, 202):
            try:
                reason = json.loads(raw)['error']['message_zh']
            except (KeyError, ValueError, TypeError):
                reason = '工作台未返回有效结果'
            raise ValueError(f'HTTP {reply.status} {reason}')
        if document:
            digest = hashlib.sha256(raw).hexdigest()
            check(reply.getheader('X-Content-SHA256', digest) == digest, '下载指纹不同')
            with ZipFile(BytesIO(raw)) as doc:
                check('word/document.xml' in doc.namelist() and doc.testzip() is None, '报告不完整')
            return raw
        return json.loads(raw)
    finally:
        conn.close()


def submit(path, value, mime=None):
    headers = {'X-ModuleA-Scope': identity()}
    session = send('GET', '/compute/session', headers=headers)
    check(session.get('version') == 'modulea.compute.1', '请更新本机工作台')
    headers['X-ModuleA-Token'] = session['token']
    headers['Content-Type'] = mime or 'application/json'
    return send('POST', '/compute/'+path, value if mime else json.dumps(value).encode(), headers)


def read_config(name):
    data = json.load(sys.stdin) if name == '-' else json.loads(Path(name).read_text('utf-8-sig'))
    check(isinstance(data, dict), '需要一个 JSON 对象')
    return data


def source(sid, args):
    meta = read_config(args.metadata)
    fields = {'author','note','database','format','query','retrieved_at','version','encoding',
              'query_quoted','export_completeness'}
    check(set(meta)==fields and all(isinstance(x,str) for x in meta.values()), '原件说明字段不符')
    path = Path(args.file)
    allowed = {'genecards_csv':'.csv','omim_xlsx_v2':'.xlsx','tsv':'.tsv','detailed_txt':'.txt','omim':'.txt'}
    check(path.is_file() and path.suffix.lower()==allowed.get(meta['format']) and
          not re.search(r'["\r\n]',path.name) and 0 < path.stat().st_size <= MAX_UPLOAD, '文件格式或大小不符')
    state = send('GET', f'/studies/{sid}/analysis-plan/disease-manual-sources')
    check(state['enabled'], '；'.join(state['blockers']))
    check(meta['format'] in state['formats'].get(meta['database'], []), '原件来源与格式不符')
    check(not any(r['database']==meta['database'] for r in state['sources']), '此来源已有原件，不能覆盖')
    meta.update({k:state[k] for k in ('expected_a00','expected_plan_id','expected_input_hash')})
    meta.update(request_id='manualsourceq_'+uuid4().hex, confirmed='yes')
    boundary = uuid4().hex
    head = '--'+boundary+'\r\nContent-Disposition: form-data; name='
    data = ''.join(f'{head}"{k}"\r\n\r\n{v}\r\n' for k,v in meta.items())
    data += f'{head}"upload"; filename="{path.name}"\r\nContent-Type: application/octet-stream\r\n\r\n'
    raw = data.encode()+path.read_bytes()+f'\r\n--{boundary}--\r\n'.encode()
    return submit(sid+'/source',raw,'multipart/form-data; boundary='+boundary)


def save_document(path, raw):
    target = Path(path)
    check(target.is_absolute() and target.suffix.lower()=='.docx', '请提供新的 .docx 绝对路径')
    if os.name=='nt':
        serial = ctypes.c_ulong()
        check(ctypes.windll.kernel32.GetVolumeInformationW('E:\\',None,0,ctypes.byref(serial),None,None,None,0)
              and serial.value==3024484464, '请接入指定联想移动硬盘')
        check(target.resolve().is_relative_to(Path('E:/AI/Codex')) and target.parent.name=='outputs',
              '报告应保存至 E 盘对应项目 outputs 目录')
    target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('xb') as f:
        f.write(raw)
    check(target.read_bytes()==raw, '落盘核验失败')
    return {'file':str(target),'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}


def run(args):
    op = args.op
    if op=='list':
        return send('GET','/study-openings')
    if op=='preflight':
        result = submit('preflight',read_config(args.plan))
        return {k:result[k] for k in ('preflight_id','input_hash','expires_at','plan','materials')}
    if op=='create':
        return submit('create',dict(preflight_id=args.check,expected_input_hash=args.fingerprint,confirmed=True))
    sid = args.study
    check(re.fullmatch('study_[0-9a-f]{32}',sid), '研究编号无效')
    base = '/studies/'+sid+'/analysis-plan/'
    pipeline = base+'automatic-pipeline'
    pockets = base+'pocket-review'
    if op=='source':
        return source(sid,args)
    if op=='sources':
        return send('GET',base+'disease-manual-sources')
    if op=='card':
        return send('GET','/studies/'+sid+'/card')
    if op=='pockets':
        return send('GET',pockets)
    if op=='prepare':
        body = dict(action='prepare',context_hash=args.context,mode=args.mode,strategies=args.strategy)
        if args.previous:
            body['previous_job'] = args.previous
        return submit(sid+'/pockets',body)
    if op=='freeze':
        return submit(sid+'/pockets',dict(action='freeze',context_hash=args.context,
                      review_hash=args.review,choices=read_config(args.choices) if args.choices else {}))
    if op=='report':
        if args.job:
            check(re.fullmatch('[0-9a-f]{16}',args.job), '分层报告批次无效')
            path = pockets+'?job='+args.job+'&report='+args.kind
        else:
            check(re.fullmatch('autorun_[0-9a-f]{32}',args.run), '报告批次无效')
            path = pipeline+'/reports/'+args.run+'/files/'+('0' if args.kind=='main' else '1')
            check(any(r['url']==API+path for r in send('GET',pipeline)['downloads']), '请按当前可下载报告的批次选择')
        return save_document(args.output,send('GET',path,document=True))
    if op=='status':
        return send('GET', pipeline+('?stage='+args.stage if args.stage else ''))
    if op=='start':
        return submit(sid+'/start',{'expected_input_hash':args.fingerprint})
    if op=='wait':
        check(re.fullmatch('task_[0-9a-f]{32}',args.task), '任务编号无效')
        end = time.monotonic()+args.seconds
        while True:
            task = send('GET','/tasks/'+args.task)
            check(task['study_id']==sid, '任务与研究不匹配')
            left = end-time.monotonic()
            if task['state'] not in ('running','queued') or left<=0:
                return {k:task.get(k) for k in ('task_id','study_id','state','progress','error_zh','run_id')}
            time.sleep(min(5,left))
    raise ValueError('未知操作')

def parser():
    p = argparse.ArgumentParser(description='Module A 本机计算')
    sub = p.add_subparsers(dest='op',required=True)
    sub.add_parser('list')
    sub.add_parser('preflight').add_argument('plan')
    new = sub.add_parser('create')
    new.add_argument('check')
    new.add_argument('fingerprint')
    new.add_argument('--confirmed',action='store_true',required=True)
    for op in ('status','card','sources','source','pockets','prepare','freeze','report','start','wait'):
        cmd = sub.add_parser(op)
        cmd.add_argument('study')
        if op=='status':
            cmd.add_argument('--stage',choices=('A03','A04','A05','A06'))
        if op=='source':
            cmd.add_argument('metadata')
            cmd.add_argument('file')
        if op=='start':
            cmd.add_argument('fingerprint')
        if op in ('prepare','freeze'):
            cmd.add_argument('context')
        if op=='prepare':
            cmd.add_argument('--mode',choices=('strict','standard','extended'),required=True)
            cmd.add_argument('--strategy',nargs='+',choices=('experimental','priority','standard'),required=True)
            cmd.add_argument('--previous')
        if op=='freeze':
            cmd.add_argument('review')
            cmd.add_argument('--choices')
            cmd.add_argument('--confirmed',action='store_true',required=True)
        if op=='report':
            group = cmd.add_mutually_exclusive_group(required=True)
            group.add_argument('--run')
            group.add_argument('--job')
            cmd.add_argument('kind', choices=('main','brief'))
            cmd.add_argument('output')
        if op=='wait':
            cmd.add_argument('task')
            cmd.add_argument('--seconds',default=60,type=int)
    return p


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    try:
        value=run(parser().parse_args())
        if 'task' in value:
            value['task']={k:value['task'].get(k) for k in ('task_id','study_id','run_id','kind','state')}
        print(json.dumps(value,ensure_ascii=False))
    except (OSError, ValueError, KeyError, BadZipFile) as exc:
        print(json.dumps({'error':str(exc),'hint':'检查本机工作台和研究状态。请求超时先查进度，勿重复提交。'},ensure_ascii=False))
        sys.exit(1)
