"""分层组合执行。全局只索引原始计算，复用时在当前冻结位点重新分级。"""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path
from time import monotonic
from threading import Lock
import os
from contracts import require, fingerprint
from storage import verified_file, file_record, read_json, write_json, new_id
from . import layered, plan_score_pair as pair
from .protein_heatmap import identifiers, protein_info
from .plan_scoring_inputs import ligand_record

_LOCKS=[Lock() for _ in range(32)]


def paused(path):
    file=path/'pause.json'
    return file.exists() and read_json(file)['paused']


def status(ctx,state):
    path=ctx['base']/state['job']
    out=dict(paused=paused(path))
    if (path/'progress.json').exists() and state.get('lock'):
        bundle=read_json(path/'progress.json')
        require(bundle['lock']==state['lock']['sha256'] and fingerprint(bundle['view'])==bundle['hash'],'分层进度与本批不符')
        out['live']=bundle['view']
    return out


def identity(binary_hash,ligand,site,box,config,compound):
    return fingerprint([layered.VERSION,layered.ligand_key(compound),binary_hash,ligand['sha256'],site['receptor']['sha256'],
                        site['uniprot'],site['structure'],site['chains'],site['physical_site'],
                        box,config['vina_parameters'],config['vina_version'],config['cpu_per_pair']])


def root_for(home):
    return home.parent.parent if home.parent.name in ('studies','joint_trials') else home


def next_box(site,first,home,ligand,config):
    if first['failure_kind'] in ('timeout','launch_error','tool_error'):
        return site['box']
    if (first['failure_kind']!='invalid_output' or not site['limits']['max_expansions']
            or not site['geometry']['expansion_ok'] or not first.get('pose')):
        return None
    box=dict(site['box'],size=[v+2*site['limits']['padding_step'] for v in site['box']['size']])
    if 'padding_angstrom' in box:
        box['padding_angstrom']+=site['limits']['padding_step']
    try:
        # 仅当原输出已通过原子检查且扩大一次就可完整容纳，才是单纯边界失败。
        pair.top_pose(verified_file(home,ligand).read_text('ascii'),
                      verified_file(home,first['pose']).read_text('ascii'),box,config)
    except ValueError:
        return None
    return box


def cached(home,folder,key,command,ligand,site,box,config,source):
    """另存原始命令与实际输出，不生成虚构的本批 Vina 调用。"""
    src=verified_file(home,ligand).read_text('ascii')
    require(command['ligand']['sha256']==ligand['sha256'] and
            command['receptor']['sha256']==site['receptor']['sha256'] and command['box']==box and
            all(command['configuration'][k]==config[k] for k in ('cpu_per_pair','vina_parameters','vina_version')),
            '原命令与本批不一致')
    folder.mkdir(parents=True,exist_ok=False)
    files=[]
    for name,content in source['contents'].items():
        require(name in ('command.json','stdout.txt','stderr.txt','poses.pdbqt'),'原执行文件异常')
        p=folder/name
        p.write_bytes(content)
        files.append(file_record(home,p,'scoring_'+p.stem))
    pose=next(f for f in files if f['path'].endswith('/poses.pdbqt'))
    value=dict(pair.top_pose(src,verified_file(home,pose).read_text('ascii'),box,config),
               reuse=source['index'],key=key,state='completed',reason_zh='',failure_kind=None,pose=pose,files=files)
    write_json(folder/'execution.json',value)
    return file_record(home,folder/'execution.json','scoring_execution')


def check(home,ref,binary,ligand,site,box,config,key):
    value=read_json(verified_file(home,ref))
    if 'reuse' not in value:
        return pair.validate(home,ref,binary,ligand,site['receptor'],box,config)
    origin=value['reuse']
    files=value['files']
    require(value['key']==origin['key']==key and value['state']=='completed' and
            value['pose'] in files and value['pose']['path'].endswith('/poses.pdbqt') and
            value['failure_kind'] is None and len(files)==4,'复用评分凭据不一致')
    actual={}
    for f in files:
        path=verified_file(home,f)
        require(path.parent==verified_file(home,ref).parent,'复用文件不属于本次归档')
        actual[path.name]=f['sha256']
    require(actual==origin['files'],'复用文件已改变')
    verified_file(home,site['receptor'])
    result=pair.top_pose(verified_file(home,ligand).read_text('ascii'),
                         verified_file(home,value['pose']).read_text('ascii'),box,config)
    require(all(value[k]==v for k,v in result.items()),'复用的 Top-1 不一致')
    return value


def execute_one(home,folder,binary,binary_hash,ligand,site,box,config,permit_cache,compound):
    key=identity(binary_hash,ligand,site,box,config,compound)
    root=root_for(home)
    index=root/'layered_cache'/key[:2]/(key+'.json')
    with _LOCKS[int(key[:4],16)%len(_LOCKS)]:
        existing=list(folder.glob('*/execution.json'))
        require(len(existing)<=1,'同次尝试存在多个评分，不能择优')
        dest=folder/new_id('try')
        reused=bool(existing)
        ref=None
        if existing:
            ref=file_record(home,existing[0],'scoring_execution')
        elif permit_cache and index.exists():
            old=read_json(index)
            require(old['key']==key and old['home'] and '..' not in Path(old['home']).parts,'复用索引无效')
            previous=(root/old['home']).resolve()
            require(previous.is_relative_to(root.resolve()),'复用目录不属于工作台')
            if previous.is_dir() and (previous/old['execution']['path']).is_file():
                prior=read_json(verified_file(previous,old['execution']))
                require(prior['state']=='completed' and not prior.get('reuse'),'不能转借未验证的评分')
                paths={Path(f['path']).name:verified_file(previous,f) for f in prior['files']}
                command=read_json(paths['command.json'])
                executable=verified_file(previous,command['executable'])
                require(command['executable']['sha256']==binary_hash,'Vina 版本不同')
                pair.validate(previous,old['execution'],executable,command['ligand'],command['receptor'],box,command['configuration'])
                ref=cached(home,dest,key,command,ligand,site,box,config,
                           dict(index=old,contents={k:p.read_bytes() for k,p in paths.items()}))
                reused=True
        if ref is None:
            ref=pair.execute(home,dest,binary,ligand,site['receptor'],box,config)
        value=check(home,ref,binary,ligand,site,box,config,key)
        if value['state']=='completed' and 'reuse' not in value:
            write_json(index,dict(key=key,home=home.relative_to(root).as_posix(),execution=ref,
                       files={Path(f['path']).name:f['sha256'] for f in value['files']}),replace=True)
        return ref,value,reused


def result(home,row,site,ref,value,history,ligand,config):
    audit=layered.audit_pose(home,value,site)
    raw=value['score']
    if value['failure_kind']=='invalid_output' and value.get('pose'):
        text=verified_file(home,value['pose']).read_text('ascii',errors='replace')
        try:
            pair.top_pose(verified_file(home,ligand).read_text('ascii'),text,history[-1]['box'],config)
        except ValueError as exc:
            # 身份、模式和分数已通过，仅最后的空间限制失败。原分只供核查。
            if str(exc)=='Top-1姿势超出已复核搜索盒':
                raw=pair._poses(text)[0]['score_kcal_mol']
                audit.update(grade='D',pose_grade='P3',reason=str(exc))
    audit.update(raw_score=raw,attempts=history,physical_site=site['physical_site'],
                 expanded=history[-1]['box']!=site['box'])
    accepted=audit['included']
    return dict(row,audit=audit,execution=ref,score=value['score'] if accepted else None,
                state='completed' if accepted else 'failed',reason_zh=audit['reason'])


def verify(home,folder,binary,config,row,ligand,site,supplied,compound=None):
    history=supplied['audit']['attempts']
    require(1<=len(history)<=2,'尝试次数不符')
    box=site['box']
    sha=file_record(home,binary,'vina')['sha256']
    for i,item in enumerate(history):
        ref=item['execution']
        path=verified_file(home,ref)
        require(path.parent.parent==folder/str(i) and path.name=='execution.json'
                and item['box']==box,'评分位置、组合或补救范围不符')
        value=check(home,ref,binary,ligand,site,box,config,identity(sha,ligand,site,box,config,compound or row))
        if not i:
            box=next_box(site,value,home,ligand,config)
            require((box is not None)==(len(history)==2),'补算条件不符')
    checked=result(home,row,site,ref,value,history,ligand,config)
    if checked['audit']['site_grade'] in ('A','B') and checked['audit']['grade'] in ('C','C*'):
        checked['quality']='探索'
    return checked


def workers(count):
    try:
        import psutil
        memory=psutil.virtual_memory().available//(1024**3)
    except (ImportError,OSError):
        memory=2
        if os.name=='nt':
            import ctypes
            data=(ctypes.c_ulonglong*8)()
            data[0]=ctypes.sizeof(data)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(data)):
                memory=data[2]//(1024**3)
    return max(1,min(count,4,(os.cpu_count() or 1)//2,int(memory)-1))


def run(home,folder,compounds,receptors,planned,config,binary,progress,active,*,retained=None,origins=None):
    """只在后台工作线程中运行工具，调度线程单独检查研究状态和写进度。"""
    lock=receptors[0]['freeze']
    path=verified_file(home,lock).parent
    frozen=read_json(verified_file(home,lock))
    require(frozen['version']==layered.VERSION and all(r['freeze']==lock and
            frozen['pockets'].get(r['target_id'])==r.get('accepted') for r in receptors),'受体与冻结口袋不一致')
    tools_sha=file_record(home,binary,'vina')['sha256']
    cs={r['compound_id']:r for r in compounds}
    rs={r['target_id']:r for r in receptors}
    output=[None]*len(planned)
    reused=0
    started=monotonic()
    width=workers(len(output))
    retained=retained or {}
    def job(i):
        p=planned[i]
        c=cs[p['compound_id']]
        r=rs[p['target_id']]
        if i in retained:
            previous=retained[i]
            require(all(previous[k]==p[k] for k in ('target_id','compound_id')),'继承组合顺序不一致')
            return previous,True
        row=dict(p,quality=r['quality'],execution=None)
        if p['state']!='ready':
            return row,False
        site=r['accepted']
        ligand=ligand_record(c)
        dest=folder/f'pair_{i+1:06d}'
        history=[]
        box=site['box']
        for step in range(2):
            ref,value,hit=execute_one(home,dest/str(step),binary,tools_sha,ligand,site,box,config,True,c)
            history.append(dict(box=box,execution=ref))
            box=next_box(site,value,home,ligand,config)
            if not box:
                break
        output_row=result(home,row,site,ref,value,history,ligand,config)
        if output_row['audit']['site_grade'] in ('A','B') and output_row['audit']['grade'] in ('C','C*'):
            output_row['quality']='探索'
        return output_row,hit

    def publish(done):
        elapsed=monotonic()-started
        items=[]
        for row in output:
            if row is None:
                continue
            c,r=cs[row['compound_id']],rs[row['target_id']]
            audit=row.get('audit',{})
            accession, group = protein_info(r)
            items.append(dict(compound=c.get('name_zh') or c.get('name') or c['compound_id'],compound_id=c['compound_id'],
                 cid=identifiers(c),uniprot=accession,protein_group=group,
                 parent=layered.parent_id(c),symbol=r['symbol'],target_id=r['target_id'],
                 attempts=len(audit.get('attempts',[])),
                 site_grade=audit.get('site_grade',r.get('site_grade','U')),
                 score=audit.get('raw_score'),grade=audit.get('grade','NA'),layer=audit.get('layer'),
                 structure_grade=audit.get('structure_grade',r.get('structure_grade','待核')),pose_grade=audit.get('pose_grade','NA'),
                 contacts=audit.get('contacts',[]),expanded=audit.get('expanded',False),reason=row['reason_zh']))
        view=dict(total=len(output),done=done,reused=reused,workers=width,items=items,
                  remaining_s=round(elapsed*(len(output)-done)/done) if done else None)
        write_json(path/'progress.json',dict(lock=lock['sha256'],view=view,hash=fingerprint(view)),replace=True)
    done=cursor=0
    pending={}
    publish(0)
    last=0
    with ThreadPoolExecutor(max_workers=width) as pool:
        while cursor<len(output) or pending:
            active()
            while cursor<len(output) and len(pending)<width and not paused(path):
                pending[pool.submit(job,cursor)]=cursor
                cursor+=1
            if not pending:
                from time import sleep
                sleep(1)
                continue
            finished,_=wait(pending,timeout=1,return_when=FIRST_COMPLETED)
            for future in finished:
                row,hit=future.result()
                output[pending.pop(future)]=row
                done+=1
                reused+=int(hit)
            if finished and (done==len(output) or monotonic()-last>=1):
                publish(done)
                progress(f'对接 {done}/{len(output)}，复用 {reused}')
                last=monotonic()
    active()
    # 为后续补层保留原始执行和完整输入。派生结果另存，不替换归档。
    manifest=dict(origins=origins or {},lock=lock,compounds=compounds,receptors=receptors,planned=planned,rows=output,
                  config=config,binary=file_record(home,binary,'vina'),workers=width,reused=reused,
                  folders=[str(Path(row['execution']['path']).parents[2].as_posix()) if row.get('execution')
                           else None for row in output])
    write_json(path/'completed.json',dict(data=manifest,digest=fingerprint(manifest)),replace=True)
    return output
