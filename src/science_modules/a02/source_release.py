"""Release metadata and original snapshot evidence are tracked separately."""
from datetime import date, datetime
import re

from contracts import require


UNKNOWN = ('', 'unknown', '未知', '未注明')
FORMATS = {'GeneCards': {'genecards_csv', 'detailed_txt', 'tsv'},
           'OMIM': {'omim_xlsx_v2', 'omim', 'tsv'}}
NOTICE = '发布版本未记录，按实际检索词、获取日期和原件 SHA-256 追溯。'


def release_note(source, original):
    """Called after verification of the indexed original's bytes."""
    version = source.get('version')
    if isinstance(version, str) and version.strip().casefold() not in UNKNOWN:
        return None

    database = source.get('database')
    when = str(source.get('retrieved_at') or '').strip()
    try:
        if len(when) == 10:
            date.fromisoformat(when.replace('.', '-').replace('/', '-'))
        else:
            datetime.fromisoformat(when.replace('Z', '+00:00'))
    except ValueError:
        when = ''
    require(bool(when) and source.get('format') in FORMATS.get(database, ())
            and isinstance(source.get('query'), str) and source['query'].strip()
            and source.get('source_status') != 'query_failed'
            and re.fullmatch('[0-9a-f]{64}', str(original.get('sha256', '')))
            and type(original.get('bytes')) is int and original['bytes'] > 0,
            f'五库来源版本待核：{database}。缺少可接续的同批原件快照或获取记录。')
    return {'database': database, 'version': version or '未知', 'retrieved_at': when,
            'query': source['query'], 'source_sha256': original['sha256'], 'notice_zh': NOTICE}


def record_notes(notes, summary, tables):
    if notes:
        summary['source_snapshot_notice_zh'] = '、'.join(row['database'] for row in notes) + ' ' + NOTICE
        tables['source_snapshot_notes'] = notes
