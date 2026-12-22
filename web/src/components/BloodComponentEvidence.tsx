// 上传或追溯本批已登记的入血成分证据。
import { Alert, Button, Checkbox, Table } from 'antd';
import { useRef, useState } from 'react';
import BloodStpPanel from './BloodStpPanel';
import { api, errorText } from '../api/client';
import { useApp } from '../lib/appContext';
import type { BloodComponentEvidence as Evidence } from '../api/types';

/** 当前研究可上传证据，历史结果仍显示自己的已登记清单。 */
export default function BloodComponentEvidence({ evidence, studyId, runId }: { evidence?: Evidence; studyId?: string; runId?: string }) {
  const app = useApp();
  const [auto,setAuto] = useState(true);
  const fileInput = useRef<HTMLInputElement>(null);
  const [input, setInput] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ message: string; error: boolean }>();
  /** 每次上传结束后清空原生输入，下一次可以重新选择同一文件。 */
  async function upload() {
    if (!input || !studyId || !runId) return;
    const body = new FormData();
    body.append('expected_a01', runId);
    body.append('upload', input);
    if(auto) body.append('auto_chembl','1');
    setBusy(true);
    try {
      const result = await api.uploadA01BloodEvidence(studyId, body);
      setStatus({message: result.message_zh, error: false});
      app.bumpRefresh();
    } catch (error) { setStatus({message: errorText(error), error: true}); }
    finally {
      if (fileInput.current) fileInput.current.value = '';
      setInput(undefined);
      setBusy(false);
    }
  }
  return <section className="card" id="blood-component-evidence">
    <h2 style={{ marginTop: 0 }}>入血成分证据</h2>
        {studyId && runId && <details id="blood-upload">
      <summary>上传入血成分表</summary>
      <p>Excel 第一行填「入血成分」「文献来源」。可选填「来源库」「来源编号」「PubChem CID」供核对。</p>
      <input ref={fileInput} aria-label="入血成分 Excel" type="file" accept=".xlsx" disabled={busy} onChange={e => setInput(e.target.files?.[0])} />
      <p><Checkbox checked={auto} disabled={busy} onChange={e=>setAuto(e.target.checked)}>上传后自动补查缺少人类靶点的入血成分（ChEMBL 实验与本地预测）</Checkbox></p>
      <Button disabled={!input} loading={busy} onClick={() => void upload()}>上传证据</Button>
      {status && <Alert showIcon type={status.error ? 'error' : 'success'} message={status.message} />}
    </details>}
    {evidence && <>
    <p>已关联 {evidence.linked_count} 项 · 新增候选 {evidence.added_count} 项 · 待核 {evidence.pending_count ?? 0} 项</p>
    {studyId && runId && <BloodStpPanel key={evidence.revision_id} sid={studyId} runId={runId} revision={evidence.revision_id} />}
    <details>
      <summary>查看成分和来源</summary>
      <Table rowKey="index" size="small" dataSource={evidence.entries} pagination={{ defaultPageSize: 10 }} scroll={{ x: 760 }} columns={[
        { title: '成分', dataIndex: 'name', width: 220, filters: [
          { text: '关联已有成分', value: 'linked' }, { text: '新增候选', value: 'candidate' }, { text: '待核', value: 'pending' },
        ], onFilter: (value, row) => row.status === value,
        render: (_, row) => <><strong>{row.name}</strong><div className="small muted">{row.status === 'linked' ? '关联已有成分' : row.status === 'candidate' ? '新增候选' : '待核'}</div></> },
        { title: 'A01 关联或结构线索', width: 220, render: (_, row) => <>
          {row.archive_sources.map(item => <div key={`${item.database}:${item.source_id}:${item.compound_id}`} title={item.compound_id}>{item.database} {item.source_id}</div>)}
          {row.pubchem_cids.map(cid => <div key={cid}><a href={`https://pubchem.ncbi.nlm.nih.gov/compound/${cid}`} target="_blank" rel="noreferrer">PubChem {cid}</a></div>)}
        </> },
        { title: '入血证据', render: (_, row) => <>
          <div>{row.literature} · 原表第 {row.source_rows.join('、')} 行</div>
          <details><summary>核对依据</summary><p>{row.reason}</p>
            {row.links.map((link, index) => <div key={link}><a href={link} target="_blank" rel="noreferrer">查看来源 {index + 1}</a></div>)}
          </details>
        </> },
      ]} />
    </details>
    </>}
  </section>;
}
