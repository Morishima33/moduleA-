"""第三版准备的来源适配；科学准备与质控复用冻结第二版。"""
from . import plan_preparation_v2 as original
from .compound_sources_v2 import resolve, diagnosis, SourceFailure
from .source_context import Fetcher


class RetryingFetcher(Fetcher):
    """只给已登记的后台自动准备启用有界请求重试。"""
    def __init__(self, root, folder):
        super().__init__(root, folder)
        self.exhausted = []

    def read_response(self, request):
        from .official_structure_requests import read_response, temporary
        try:
            return read_response(request, timeout=60)
        except OSError as error:
            if temporary(error):self.exhausted.append(error)
            raise


def connect(root, packet, folder, progress, *, retry_requests=False, backup_options=None, backup_only=False, backup_skip=()):
    """逐项请求精确官方身份；保留固定对象、实际失败阶段与全部来源。"""
    fetch = (RetryingFetcher if retry_requests else Fetcher)(root, folder)
    compounds, receptors = [], []
    identities = packet.get('source_identities', {})
    for row in packet['compounds']:
        event_start = len(fetch.events)
        progress('连接成分来源：' + row['compound_id'])
        try:
            compounds.append(resolve(row, fetch, identities.get(row['compound_id'], [])))
        except (ValueError, KeyError, TypeError, OSError) as error:
            compounds.append(dict(row, state='NA', **diagnosis(error, 'identity')))
        compounds[-1]['source_requests'] = fetch.events[event_start:]
    for row in packet['receptors']:
        if retry_requests:fetch.exhausted.clear()
        progress('连接受体来源：' + row['symbol'])
        connected = None
        error = None
        try:
            if not backup_only:
                connected = original.receptor_sources(row, fetch, progress)
        except (ValueError, KeyError, TypeError, OSError) as failure:
            error = failure
        if backup_options is not None:
            from .official_structure_backups import connect as connect_backups
            connected = connect_backups(row,fetch,progress,backup_options,previous=connected,skip=backup_skip)
        if connected is None or connected['state']=='NA':
            if retry_requests and fetch.exhausted:
                failure=SourceFailure('receptor_source','request_failed',
                    '官方结构请求重试后仍失败，保留候选的原核查记录。'+str(fetch.exhausted[-1]),True)
                connected=dict(connected or row, state='NA', candidates=[], **diagnosis(failure, 'receptor_source'))
            elif connected is None:
                connected=dict(row,state='NA',candidates=[],**diagnosis(error,'receptor_source'))
        receptors.append(connected)
    return {'id': folder.parent.parent.name, 'compounds': compounds, 'receptors': receptors, 'files': fetch.records}


# 原参数化、候选顺序、口袋/环境和参考Top-1质控函数不复制、不改规则。
prepare = original.prepare
preparation_source = original.preparation_source
prepare_compounds = original.prepare_compounds
target_folder = original.target_folder
attempt = original.attempt
assess_plan_attempt = original.assess_plan_attempt
_version = original._version
