"""按已登记的历史原件开展独立分层试跑。只接受研究内的固定输入，不改正式阶段。"""
import shutil
from pathlib import Path

from contracts import fingerprint, require
from storage import file_record, read_json, verified_file
from science_modules.a06 import layered


def check_sources(home, conn):
    from science_modules.a06.official_structure_backups import validate

    target = conn['receptors'][0]
    for candidate in target['candidates']:
        require(candidate['spec']['uniprot'] == target['uniprot'] and candidate['cif'] in conn['files']
                and candidate.get('backup_basis', {}).get('entity') in conn['files'],
                '结构未绑定本批官方实体')
    validate(home, target)
    if 'model_archive' not in conn:
        return
    archive = conn['model_archive']
    require(archive in conn['files'], '缺少本批模型记录')
    origin = read_json(verified_file(home, archive))
    refs = {Path(f['path']).name: f for f in origin['files']}
    require(len(refs) == len(origin['files']) and all(f in conn['files'] for f in origin['files'])
            and origin['file']['sha256'] == refs['model.cif']['sha256']
            and origin['file']['path'] == refs['model.cif']['path'], '模型原件或凭据不符')
    accession = target['uniprot']
    metadata = read_json(verified_file(home, refs['model_metadata.json']))
    hits = [r for r in metadata if r['uniprotAccession'] == accession]
    require(len(hits) == 1 and origin['spec']['model_id'] == hits[0]['entryId']
            and origin['spec']['uniprot'] == accession and origin['spec']['source_type']=='alphafold'
            and origin['spec']['sequence_start'] == hits[0]['uniprotStart']
            and origin['spec']['sequence_end'] == hits[0]['uniprotEnd'], '模型来源、编号或范围不同')
    urls = {'model_metadata.json': 'https://alphafold.ebi.ac.uk/api/prediction/'+accession,
            'uniprot.json': 'https://rest.uniprot.org/uniprotkb/'+accession+'.json',
            'model.cif': hits[0]['cifUrl'], 'pae.json': hits[0]['paeDocUrl']}
    for name, url in urls.items():
        receipt = read_json(verified_file(home, refs[name+'.source.json']))
        require(receipt['url'] == url and receipt['sha256'] == refs[name]['sha256'], '官方来源回执不一致')


def context(w, manifest, home, full):
    from contracts import safe_id

    ref = manifest['layer_trials'][-1]
    scope = read_json(verified_file(home, ref))
    sid, current = manifest['study_id'], manifest['current']
    run = scope['run_id']
    safe_id(run, 'autorun')
    require(scope['version'] == layered.VERSION and sid == scope['study_id'] == home.name
            and scope['current'] == current and not manifest.get('trashed')
            and scope['packet'] in manifest['analysis_plan_system_preparation_packets'],
            '历史试跑的来源、版本或当前研究已改变')
    key = fingerprint([sid, ref, layered.VERSION])
    ctx = dict(w=w, home=home, base=home/'layer_trials'/run/'sites',
               run_id=run, historical=False, preferences={}, context_hash=key, archive=True)
    if not full:
        return ctx
    from science_modules.a06.pure_sites import verified_accession
    from science_modules.a06.plan_scoring_inputs import ligand_record
    from science_modules.a06.system_preparation_sources import configuration

    packet = read_json(verified_file(home, scope['packet']))
    fact = read_json(verified_file(home, packet['fact']))
    fixed = read_json(verified_file(home, fact['system_input_ref']))['payload']
    plan = read_json(verified_file(home, fixed['plan_ref']))['plan']
    require(fact['study_id'] == fixed['study_id'] == sid and fixed['input_key'] == fact['input_key']
            and all(current.get(k) == v for k, v in fixed['runs'].items())
            and plan['parameter_hash'] == fixed['analysis_parameter_hash']
            and configuration(plan)['vina_parameters'] == fact['config']['vina_parameters'],
            '准备原件与本研究输入或对接参数不符')
    names = {r['compound_id']: r['name'] for r in fixed['compounds']}
    records = {r['compound_id']: r for r in fact['compounds']}
    compounds = []
    for cid in scope['compounds']:
        require(cid in names and cid in records, '成分不属于本批固定输入')
        compound = dict(records[cid], name=names[cid])
        verified_file(home, ligand_record(compound))
        for f in compound['files']:
            verified_file(home, f)
        compounds.append(compound)
    rid = current['A04']
    # 两个并行分支共享上游。只在本次只读检查内复用已验证的 A01–A03。
    with w.coverage_read_scope():
        require(w.active(manifest, rid), 'A04 结果已失效')
        targets = {r['target_id']: r for r in w.result(manifest, rid)['tables']['round2']}
        enrichment = current.get('A05')
        ctx['pathway_tables'] = (w.result(manifest, enrichment)['tables']
                                 if enrichment and w.active(manifest, enrichment) else {})
    sources = {}
    for source in scope['sources']:
        conn = read_json(verified_file(home, source))
        require(len(conn['receptors']) == 1 and not conn['compounds'], '受体档案不唯一')
        target = conn['receptors'][0]
        tid = target['target_id']
        require(tid in targets and targets[tid]['symbol'] == target['symbol'] and tid not in sources
                and verified_accession(home, conn) == target['uniprot'], '受体不属于本批或身份不一致')
        for f in conn['files']:
            verified_file(home, f)
        check_sources(home, conn)
        sources[tid] = conn
    require(compounds and sources and len(compounds) == len(set(scope['compounds'])), '试跑输入为空或重复')
    return dict(ctx, plan=plan, sources=sources, packet=dict(input_key=key, compounds=compounds,
                receptors=[dict(target_id=k, symbol=targets[k]['symbol']) for k in sources]))


def score(ctx, state, progress, tools):
    from . import site_review
    from .plan_scoring import configuration
    from science_modules.a06 import layer_runner, site_screen, source_preparation, system_preparation_sources

    home, packet, plan = ctx['home'], ctx['packet'], ctx['plan']
    folder = verified_file(home, state['lock']).parent
    source = source_preparation._version(tools)
    config = system_preparation_sources.configuration(plan)
    _, receptors = site_screen.verified(home, state['lock'], packet['input_key'], config, packet['receptors'], source)
    binary = folder/source.name
    if not binary.exists():
        shutil.copy2(source, binary)
    require(binary.read_bytes() == source.read_bytes(), '试跑工具已变化')
    settings = configuration(dict(parameters=config['vina_parameters'],
        packet=dict(analysis_parameter_hash=plan['parameter_hash']), source=dict(config_hash=fingerprint(config))))
    planned = [dict(compound=c['name'], receptor=r['symbol'], quality=r['quality'], score=None,
                    state=r['state'], compound_id=c['compound_id'], target_id=r['target_id'],
                    reason_zh='' if r['state']=='ready' else r['reason_zh'])
               for c in packet['compounds'] for r in receptors]

    def active():
        current = context(ctx['w'], ctx['w'].load(home.name), home, False)
        require(current['context_hash'] == ctx['context_hash'] and site_review.load(current)['lock'] == state['lock'],
                '试跑输入已变化')
    active()
    rows = layer_runner.run(home, folder/'scores', packet['compounds'], receptors, planned,
                            settings, binary, progress, active)
    return dict(run_id=ctx['run_id'], state='complete' if all(r['score'] is not None for r in rows) else 'partial')
