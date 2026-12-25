"""同一数据根内复用已验证的科学对象。保留相同的相对路径及原始命令。"""
from hashlib import sha256
from pathlib import Path
import sys
from time import time
from contracts import require, fingerprint
from storage import verified_file, read_json, write_json, file_record
from .layer_runner import root_for
from .layered import VERSION


def tool_signature(tools, *, ligand=False):
    from importlib.metadata import version, PackageNotFoundError
    packages={}
    for name in ('meeko','gemmi','rdkit','numpy'):
        try:
            packages[name]=version(name)
        except PackageNotFoundError:
            packages[name]=None
    folder=Path(tools)/'environments/p2rank_2.5'
    hashes={}
    for f in (() if ligand else folder.rglob('*')):
        if f.is_file() and f.suffix in ('.groovy','.model','.jar','.bat','.gz'):
            hashes[f.relative_to(folder).as_posix()]=sha256(f.read_bytes()).hexdigest()
    return fingerprint([sys.version,packages,hashes])


def snapshot(home,kind,inputs,produce,valid,progress):
    """源记录在24小时内可直接复用。任何文件不符时阻断；没有原件才重新获取。"""
    key=fingerprint([VERSION,kind,inputs])
    root=root_for(home)
    index=root/'layered_cache'/kind/(key+'.json')
    if index.is_file():
        entry=read_json(index)
        require(fingerprint(entry['value'])==entry['digest'],'共享对象索引已改变')
        doc=entry['value']
        source=(root/doc['source']).resolve()
        require(source.is_relative_to(root.resolve()) and doc['key']==key,'共享对象归属不符')
        if source.is_dir() and 0<=time()-doc['created']<=86400:
            for ref in doc['files']:
                old=verified_file(source,ref)
                dest=(home/ref['path']).resolve()
                require(dest.is_relative_to(home.resolve()) and old.relative_to(source)==dest.relative_to(home.resolve()),
                        '共享对象路径不一致')
                if not dest.exists():
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    with dest.open('xb') as stream:
                        stream.write(old.read_bytes())
                verified_file(home,ref)
            progress('已核验并复用'+{'site':'口袋及结构','source':'官方原件','ligand':'配体准备'}[kind])
            return doc['data'],doc['files']
    data,folder=produce()
    refs=[file_record(home,p,'layer_cache_evidence') for p in sorted(folder.rglob('*')) if p.is_file()]
    if valid(data) and refs:
        doc=dict(source=home.relative_to(root).as_posix(),key=key,files=refs,data=data,created=time())
        write_json(index,dict(value=doc,digest=fingerprint(doc)),replace=True)
    return data,refs
