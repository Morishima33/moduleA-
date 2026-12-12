"""Bind blood-detection literature to A01 evidence without modifying its scientific run."""
import hashlib
from collections import defaultdict
from urllib.parse import urlsplit

from contracts import fingerprint, require, safe_id
from storage import file_record, new_id, now, read_json, verified_file, write_json, write_lock


VERSION = 'A01.blood_component_evidence.1'
INDEX = 'a01_blood_component_evidence'
FIELDS = {'index', 'name', 'source_rows', 'literature', 'reason', 'archive_sources', 'pubchem_cids', 'links'}


def _record(workflow, manifest, ref):
    home = workflow.location(manifest['study_id'])
    value = read_json(verified_file(home, ref))
    require(value['schema_version'] == VERSION and value['study_id'] == manifest['study_id']
            and value['a01_result'] == manifest['runs'].get(value['a01_run_id'], {}).get('result_file'),
            '入血证据与 A01 运行不一致')
    verified_file(home, value['source_workbook'])
    return value


def register(workflow, study_id, expected_a01, original, entries, *, allow_unresolved=False):
    """Append one qualified import with source and A01 fingerprints, or reuse the same import."""
    safe_id(expected_a01, 'run')
    require(isinstance(original, bytes) and original and isinstance(entries, list) and entries, '缺少入血原件或明细')
    submission = fingerprint({'source_sha256': hashlib.sha256(original).hexdigest(), 'entries': entries})
    with write_lock(workflow.root):
        manifest = workflow.load(study_id)
        require(not manifest.get('trashed') and manifest['current'].get('A01') == expected_a01,
                'A01 已更新或研究只读，请重新核对入血证据')
        for ref in manifest.get(INDEX, {}).get(expected_a01, []):
            record = _record(workflow, manifest, ref)
            if record['submission'] == submission:
                return record['revision_id']
        result = workflow.result(manifest, expected_a01)
        source_index = defaultdict(set)
        for item in (result or {}).get('tables', {}).get('component_sources', []):
            source_index[item['source'], item['source_id']].add(item['compound_id'])
        require(bool(source_index), '当前 A01 没有可核对的成分来源记录')
        values = [_entry(row, source_index, allow_unresolved=allow_unresolved) for row in entries]
        require(len({row['index'] for row in values}) == len(values)
                and len({row['name'] for row in values}) == len(values), '入血证据有重复成分')
        revision_id = new_id('bloodevidence')
        home = workflow.location(study_id)
        directory = home / 'decisions' / 'a01_blood_component_evidence' / revision_id
        directory.mkdir(parents=True, exist_ok=False)
        workbook = directory / 'original.xlsx'
        workbook.write_bytes(original)
        record_file = directory / 'record.json'
        write_json(record_file, {'schema_version': VERSION, 'study_id': study_id, 'a01_run_id': expected_a01,
                                 'a01_result': manifest['runs'][expected_a01]['result_file'], 'revision_id': revision_id,
                                 'submission': submission, 'created_at': now(), 'entries': values,
                                 'source_workbook': file_record(home, workbook, 'a01_blood_original')})
        manifest.setdefault(INDEX, {}).setdefault(expected_a01, []).append(file_record(home, record_file, 'a01_blood_evidence'))
        workflow.save(manifest)
        return revision_id


def _entry(row, source_index, *, allow_unresolved=False):
    require(isinstance(row, dict) and set(row) == FIELDS and type(row['index']) is int and row['index'] > 0,
            '入血证据行格式不符')
    require(all(isinstance(row[key], str) and row[key].strip() for key in ('name', 'literature', 'reason'))
            and isinstance(row['source_rows'], list) and row['source_rows']
            and all(type(index) is int and index >= 2 for index in row['source_rows']), '入血证据缺少原文定位')
    require(isinstance(row['pubchem_cids'], list) and all(isinstance(cid, str) and cid.isascii() and cid.isdigit()
                for cid in row['pubchem_cids']), 'PubChem 编号格式不符')
    require(isinstance(row['links'], list) and all(isinstance(link, str) and urlsplit(link).scheme == 'https'
                and urlsplit(link).hostname for link in row['links']), '入血证据原文链接无效')
    refs = []
    for source in row['archive_sources']:
        linked = source_index.get((source['database'], source['source_id']))
        require(linked and len(linked) == 1, '入血条目所关联的成分编号未在本批 A01 唯一匹配')
        refs.append(dict(source, compound_id=next(iter(linked))))
    require(allow_unresolved or refs or row['pubchem_cids'], '新增入血候选缺少已核对的结构编号线索')
    return dict(row, archive_sources=refs, status='linked' if refs else 'candidate' if row['pubchem_cids'] else 'pending')


def references(workflow, manifest, run_id):
    refs = manifest.get(INDEX, {}).get(run_id, [])
    if not refs and run_id in manifest['runs']:
        from . import a01_formal_exclusions
        run = workflow.run(manifest, run_id)
        if run.get('config', {}).get('version') == a01_formal_exclusions.VERSION:
            original, _, _ = a01_formal_exclusions.binding(workflow.location(manifest['study_id']), run)
            refs = manifest.get(INDEX, {}).get(original['run_id'], [])
    return refs

def context(workflow, manifest, run_id):
    refs = references(workflow, manifest, run_id)
    if not refs:
        return None
    value = _record(workflow, manifest, refs[-1])
    entries = value['entries']
    linked_count = sum(row['status'] == 'linked' for row in entries)
    return {'revision_id': value['revision_id'], 'a01_run_id': run_id, 'linked_count': linked_count,
            'added_count': sum(row['status'] == 'candidate' for row in entries),
            'pending_count': sum(row['status'] == 'pending' for row in entries), 'entries': entries}
