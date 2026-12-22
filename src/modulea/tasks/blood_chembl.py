"""后台按结构查 ChEMBL，缺实测记录时才使用官方 CPU 模型。"""
import hashlib
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from contracts import ContractError, require
from storage import now, verified_file
from ..core import blood_chembl as science, blood_stp
from ..core.kernel import full_workflow

API = 'https://www.ebi.ac.uk/chembl/api/data/'
COMMIT = '872a38a6457364dd2478168a991fb1a7be0c811f'
MODEL = 'chembl_36_multitask.onnx'
LABELS = 'targets_36_all.json'
HASHES = {MODEL:'e52e8d1986e0d832ae5d113874dd95909f80732736e0a3f3fc5f7c9dc7bfe8a7',
          LABELS:'581d9cabb248d130cd48a25fc5f5734ff6b72a1f68b93d71d2e59eb05a579bf8'}


def _download(url):
    for retry in range(3):
        try:
            with urlopen(Request(url,headers={'User-Agent':'ModuleA/1.0'}),timeout=45) as response:
                raw = response.read(32 * 1024 * 1024)
                require(len(raw) < 32 * 1024 * 1024, '单页响应过大')
                return raw
        except OSError:
            if retry == 2:
                raise ContractError('ChEMBL 或模型下载失败，已保留本版本成功页，请稍后重试') from None
            time.sleep(2**retry)


def _write(path, raw):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp = path.with_name(uuid4().hex + '.tmp')
    tmp.write_bytes(raw)
    os.replace(tmp,path)


class Client:
    """复用同版本同 URL 的成功响应。首尾查版本，页码、总数和身份分别验证。"""
    def __init__(self, root):
        self.root = root
        self.raw = []
        self.version = self.status()

    def status(self):
        url = API+'status.json'
        raw = _download(url)
        data = json.loads(raw)
        require(data.get('status')=='UP' and re.fullmatch(r'ChEMBL_\d+',data.get('chembl_db_version','')),
                '无法确认 ChEMBL 数据版本')
        self.raw.append((url,raw))
        return data['chembl_db_version']

    def query(self, resource, field, values, size, **filters):
        values = sorted(set(values))
        name = {'activity':'activities','assay':'assays','target':'targets','molecule':'molecules'}[resource]
        items = []
        for start in range(0,len(values),size):
            group = values[start:start+size]
            offset, total = 0, None
            while True:
                params = {field+'__in':','.join(group), **filters, 'limit':100 if name=='molecules' else 1000}
                if offset:
                    params['offset']=offset
                url = API+resource+'.json?'+urlencode(params,safe=',')
                cache = self.root/'pages'/self.version/hashlib.sha256(url.encode()).hexdigest()
                digest = cache.with_suffix('.sha256')
                raw = cache.read_bytes() if cache.is_file() and digest.is_file() else None
                cached = raw and hashlib.sha256(raw).hexdigest() == digest.read_text('ascii')
                if not cached:
                    raw = _download(url)
                data = json.loads(raw)
                page, meta = data[name], data['page_meta']
                if total is None:
                    total = meta['total_count']
                require(meta['offset']==offset and total==meta['total_count'] and offset+len(page)<=total
                        and bool(meta['next'])==(offset+len(page)<total) and (page or total==0),
                        'ChEMBL 分页不完整，请重试')
                for item in page:
                    identifier = item['molecule_structures']['standard_inchi_key'] if name=='molecules' else item[field]
                    require(identifier in group,'ChEMBL 返回清单外编号')
                if not cached:
                    _write(cache,raw)
                    _write(digest,hashlib.sha256(raw).hexdigest().encode())
                self.raw.append((url,raw))
                items.extend(page)
                offset += len(page)
                if offset==total:
                    break
        return items

    def dictionary(self, resource, ids, only):
        key = resource+'_chembl_id'
        values = self.query(resource,key,ids,100,only=only)
        lookup = {r[key]:r for r in values}
        require(len(lookup)==len(values) and set(lookup)==set(ids),'ChEMBL 靶点或实验编号缺失、重复')
        return lookup


def _asset(root,name):
    path = root/name
    if not path.is_file():
        raw = _download('https://raw.githubusercontent.com/chembl/chembl_multitask_model/'+COMMIT+
                        '/trained_models/chembl_36_model/'+name)
        require(hashlib.sha256(raw).hexdigest()==HASHES[name], '模型下载指纹不符')
        _write(path,raw)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==HASHES[name], '模型或标签指纹不符')
    return raw


def predict(root, rows):
    if not rows:
        return {}, {}
    # 科学依赖只在独立 worker 加载，本机可使用工作台独立安装目录。
    sys.path.append(str(root/'deps'))
    import numpy as np
    import onnxruntime as ort
    from rdkit import Chem, rdBase
    from rdkit.Chem import rdFingerprintGenerator

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(_asset(root,MODEL),sess_options=options,providers=['CPUExecutionProvider'])
    ids = json.loads(_asset(root,LABELS))
    inputs = session.get_inputs()
    require(len(inputs)==1 and inputs[0].shape==[1024] and len(ids)==len(set(ids))==786
            and [v.name for v in session.get_outputs()]==ids, '模型输入或靶点顺序不符')
    generator = rdFingerprintGenerator.GetMorganGenerator(radius=2,fpSize=1024)
    scores = {}
    for row in rows:
        mol = Chem.MolFromSmiles(row['smiles'])
        require(mol is not None and Chem.MolToInchiKey(mol)==row['key'],'入血结构不对应，不能预测')
        fp = generator.GetFingerprintAsNumPy(mol).astype(np.float32)
        values = np.asarray(session.run(None,{inputs[0].name:fp})).reshape(-1)
        require(len(values)==len(ids) and all(math.isfinite(v) and 0<=v<=1 for v in values),'模型返回异常')
        scores[row['key']] = dict(zip(ids,map(float,values)))
    return scores, dict(commit=COMMIT, files=HASHES, fingerprint='Morgan radius=2, 1024 bits',
                        threshold='>0.5', rdkit=rdBase.rdkitVersion, runtime=ort.__version__, numpy=np.__version__)


def calculate(client, root, rows, hgnc, original, progress):
    molecules = client.query('molecule','molecule_structures__standard_inchi_key',[r['key'] for r in rows],20)
    keys = {m['molecule_chembl_id']:m['molecule_structures']['standard_inchi_key'] for m in molecules}
    require(len(keys)==len(set(keys.values()))==len(molecules),'完整结构键对应多个分子，请核对')
    progress(2,'核对人源结合实验与测量值')
    acts = client.query('activity','molecule_chembl_id',keys,30,target_tax_id=9606,assay_type='B')
    require(len({a['activity_id'] for a in acts})==len(acts),'ChEMBL 实验记录跨页重复')
    assays = client.dictionary('assay',{a['assay_chembl_id'] for a in acts},
                               'assay_chembl_id,assay_type,confidence_score,target_chembl_id,relationship_type')
    progress(3,'核对人类单蛋白和 HGNC 编号')
    exp_targets = {a['target_chembl_id'] for a in acts}
    fields = 'target_chembl_id,tax_id,target_components,target_type'
    targets = client.dictionary('target',exp_targets,fields)
    genes = science.target_genes(targets,hgnc)
    found, rejected = science.measurements(acts,assays,genes,keys)
    remaining = [r for r in rows if not found.get(r['key'])]
    progress(4,'本地预测缺少定量结合记录的 %d 个成分' % len(remaining))
    scores, model = predict(root,remaining)
    progress(5,'逐项核对模型靶点物种和基因身份')
    ids = set(next(iter(scores.values()),{}))
    targets.update(client.dictionary('target',ids-exp_targets,fields))
    genes = science.target_genes(targets,hgnc)
    require(client.status()==client.version,'ChEMBL 版本已变化，请重新查询')
    summary = science.summarize(rows,found,scores,genes,original,client.version)
    summary.update(activities=len(acts), measurements=sum(map(len,found.values())),
                   mapped_outputs=len(ids.intersection(genes)), model_outputs=len(ids))
    return summary, dict(version=client.version, model=model, scores=scores, excluded_activities=rejected,
                         molecules=keys, mappings=genes, inputs=rows, completed_at=now())


def run(settings,task,manager):
    sid, body = task['study_id'], json.loads(task['payload'])
    wf = full_workflow(settings.data_root)
    root = settings.runtime_dir/'chembl'

    def progress(step,text):
        manager.update(task['task_id'],progress={'step_zh':text,'done':step,'total':6})

    progress(0,'核对 A01、结构和入血证据')
    manifest,_,info,_ = blood_stp._view(wf,sid)
    require(body=={'binding':info['binding']}, 'A01 或入血证据已更新，请重新启动')
    if science.saved(wf,manifest,info):
        return '本批已完成，复用原结果'
    while any(r['cid'] in info['missing_cids'] and not r['known'] for r in info['rows']):
        blood_stp.prepare(wf,sid,info['binding'],'missing')
        manifest,_,fresh,_ = blood_stp._view(wf,sid)
        require((fresh['run_id'],fresh['revision_id'])==(info['run_id'],info['revision_id'])
                and len(fresh['missing_cids'])<len(info['missing_cids']), '入血证据已变更或结构核对未完成')
        info = fresh
    rows = science.candidates(info)
    if not rows:
        return '没有结构明确且缺少靶点的入血成分，请查看核对明细'
    rid = info['run_id']
    mapping = wf.run(manifest,rid)['inputs']['mapping']['mapping_file']
    hgnc = blood_stp._hgnc(verified_file(wf.location(sid),mapping))
    relations = wf.result(manifest,rid)['tables']['normalized_compound_targets']
    original = {r['target_id'] for r in relations if str(r['species'])=='9606' and re.fullmatch(r'HGNC:\d+',r['target_id'])}
    progress(1,'按完整结构键查询 ChEMBL')
    client = Client(root)
    summary, details = calculate(client,root,rows,hgnc,original,progress)
    science.publish(wf,sid,info,summary,client.raw,details,mapping)
    progress(6,'已保存实验记录与独立预测结果')
    return '已完成 %d 个入血成分，三库外 %d 个候选基因。原三库不变。' % (len(rows),summary['added'])
