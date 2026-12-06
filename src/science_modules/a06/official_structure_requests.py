"""自动结构准备的官方 HTTPS 请求和有界退避。"""
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

HOSTS = frozenset({'pubchem.ncbi.nlm.nih.gov', 'rest.genenames.org', 'rest.uniprot.org',
                   'search.rcsb.org', 'data.rcsb.org', 'files.rcsb.org',
                   'alphafold.ebi.ac.uk', 'old.tcmsp-e.com'})


def temporary(error):
    """临时失败可重试，实际无命中或请求被明确拒绝保留原原因。"""
    if isinstance(error, HTTPError):
        return error.code in (408, 429, 500, 502, 503, 504)
    return isinstance(error, (URLError, TimeoutError, ConnectionError))


def retry(request, action):
    """限流和网络故障退避两次；真实无结果和内容错误原样交给质控。"""
    url = urlsplit(request.full_url)
    if url.scheme != 'https' or url.hostname not in HOSTS or url.username or url.password:
        return action()
    for attempt in range(3):
        try:
            return action()
        except (URLError, TimeoutError, ConnectionError) as error:
            if attempt == 2 or not temporary(error):
                raise
            sleep(2 ** attempt)


def read_response(request, timeout):
    """对整个请求和响应读取一并重试，每次仍使用 Python 默认 HTTPS 校验。"""
    def read():
        with urlopen(request, timeout=timeout) as response:
            return response.status, response.read(20_000_001)

    return retry(request, read)
