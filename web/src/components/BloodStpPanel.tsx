// 入血证据独立补充。按需读取，避免 A01 首屏重复核验。
import { Alert, Button, Checkbox, Modal, Radio, Space, Table } from 'antd';
import BloodChemblPanel from './BloodChemblPanel';
import { useState } from 'react';
import { api, errorText } from '../api/client';
import type { BloodStp, BloodStpRow } from '../api/types';

function download(rows: BloodStpRow[]) {
  const lines = [['序号','入血成分','PubChem CID','InChIKey','SMILES','物种'],
    ...rows.map(r => [String(r.index), r.name, r.cid, r.key, r.smiles, 'Homo sapiens'])];
  const csv = lines.map(line => line.map(v => '"' + (/^\s*[=+\-@]/.test(v) ? "'" : '') + v.replace(/"/g, '""') + '"').join(',')).join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff', csv], {type:'text/csv;charset=utf-8'}));
  a.download = '入血成分_STP待查询.csv';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export default function BloodStpPanel({sid,runId,revision}:{sid:string;runId:string;revision:string}) {
  const [data,setData] = useState<BloodStp>();
  const [mode,setMode] = useState<'missing'|'all'|'off'>('missing');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [selected,setSelected] = useState<BloodStpRow>();
  const [file,setFile] = useState<File>();
  const [confirmed,setConfirmed] = useState(false);
  const [copied,setCopied] = useState('');
  const [allRows,setAllRows] = useState(false);

  async function load(body?: FormData | {binding: string; mode: string}) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const info = body ? await api.updateBloodStp(sid,body) : await api.bloodStp(sid);
      if (info.run_id !== runId || info.revision_id !== revision) {
        setData(undefined);
        throw new Error('入血证据已更新，请刷新页面');
      }
      setData(info);
      setSelected(undefined);
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  }
  function upload() {
    if (!file || !selected || !confirmed || !data) return;
    const body = new FormData();
    body.append('binding',data.binding);
    body.append('mode',mode);
    body.append('key',selected.key);
    body.append('confirmed','human_and_structure');
    body.append('upload',file);
    void load(body);
  }
  const rows = data?.rows ?? [];
  const eligible = (r: BloodStpRow) => mode !== 'off' && (r.state === 'ready' || (mode === 'all' && r.state === 'known' && !!r.key));
  const queue = rows.filter(eligible);
  const pending = rows.filter(r => data?.missing_cids.includes(r.cid) && (mode === 'all' || !r.known));
  const imports = rows.filter(r => r.prediction);
  return <details id="blood-stp" onToggle={e => {
    if (e.currentTarget.open && !data && !busy) void load();
  }}>
    <summary>入血成分靶点 · 实验与预测</summary>
    {busy && <p role="status">正在核对本批原件…</p>}
    {error && !selected && <Alert type="error" message={error} action={<Button onClick={()=>void load()}>重新读取</Button>} />}
    {data && <BloodChemblPanel key={data.binding} sid={sid} info={data} reload={()=>load()} />}
    <details id="manual-stp">
    <summary>核对清单与手动 STP 补充</summary>
    <Radio.Group value={mode} disabled={busy} onChange={e => {
      setMode(e.target.value);
      setAllRows(false);
      if (!data && e.target.value !== 'off') void load();
    }}>
      <Radio value="missing">只补缺少人类靶点的成分</Radio>
      <Radio value="all">全部结构明确的入血成分</Radio>
      <Radio value="off">本次不预测</Radio>
    </Radio.Group>
    {mode !== 'off' && <>

      {data && <>
        <p id="stp-counts">入血 {rows.length} 项 · 已有人类靶点 {rows.filter(r=>r.state==='known').length} 项 · 暂不预测 {rows.filter(r=>r.state==='blocked').length} 项 · 已导入 {imports.length} 项 · 可手动查 STP {queue.length} 项</p>
        <p>三库原有 {data.original_gene_count.toLocaleString()} 个基因。{data.added_genes === null ? '尚未导入 STP 文件。' :
          '已补充 '+data.supplemented_count+' 个成分，预测基因 '+data.predicted_genes+' 个，三库以外 '+data.added_genes+' 个。'}预测结果单列，不改三库和交集。</p>
        <Space wrap>
          {!!pending.length && <Button disabled={busy} onClick={()=>void load({binding:data.binding,mode})}>核对 PubChem 结构（{pending.length} 项）</Button>}
          <Button id="stp-export" disabled={!queue.length || busy} onClick={()=>download(queue)}>导出待查询清单</Button>
          <Button type="link" id="stp-all" onClick={()=>setAllRows(!allRows)}>{allRows?'只看待查询和已导入':'查看全部及原因'}</Button>
        </Space>
        {!!queue.length && <p>复制结构，到 <a href="https://www.swisstargetprediction.ch/" target="_blank" rel="noreferrer">SwissTargetPrediction 官网</a> 选择人类（Homo sapiens），下载 CSV 后在对应行导入。</p>}
        <Table<BloodStpRow> rowKey="index" size="small" scroll={{x:650}} pagination={{defaultPageSize:12,hideOnSinglePage:true}}
          dataSource={allRows ? rows : [...queue,...imports]} locale={{emptyText:'当前没有可查询或已导入的成分，点「查看全部及原因」查看详情'}}
          columns={[
            {title:'序号',dataIndex:'index',width:62},
            {title:'入血成分',width:220,render:(_,r)=><>{r.name}{r.cid && <div><a target="_blank" rel="noreferrer" href={'https://pubchem.ncbi.nlm.nih.gov/compound/'+r.cid}>CID {r.cid}</a></div>}</>},
            {title:'核对结果',render:(_,r)=><>
              {!!r.known && <div>已有人类靶点 {r.known} 个</div>}
              {r.reason || (eligible(r) ? '结构已核对' : '')}
              {r.source && <div className="small muted">{r.source}</div>}
              {r.prediction && <details><summary>预测基因 {Object.keys(r.prediction.genes).length} 个 · 待核 {r.prediction.unresolved} 条 · 零概率 {r.prediction.zero} 条</summary>
                {r.prediction.details.map((v,i)=><div key={i}>{v.symbol} · {v.accession} · {v.probability} · {v.status}</div>)}</details>}
            </>},
            {title:'操作',width:195,render:(_,r)=>eligible(r) && <>
              <Button size="small" disabled={busy} onClick={async()=>{
                try { await navigator.clipboard.writeText(r.smiles); setCopied(r.key); }
                catch { setError('无法复制，请展开结构手动复制 SMILES'); }
              }}>{copied===r.key?'已复制':'复制结构'}</Button>{' '}
              <Button size="small" disabled={busy} onClick={()=>{setFile(undefined);setConfirmed(false);setSelected(r);setError('');}}>导入 CSV</Button>
              <details><summary>结构</summary><code style={{overflowWrap:'anywhere'}}>{r.smiles}</code></details>
            </>},
          ]} />
      </>}
    </>}
    </details>
    <Modal title={'导入 STP 结果 · '+(selected?.name??'')} open={!!selected} okText="保存预测结果" cancelText="取消"
      onOk={upload} confirmLoading={busy} okButtonProps={{disabled:!confirmed||!file}} onCancel={()=>{if(!busy){setSelected(undefined);setError('');}}}>
      <p>CID {selected?.cid} · {selected?.key}</p>
      {selected && <input type="file" accept=".csv" aria-label="STP 原始 CSV" disabled={busy} onChange={e=>{setFile(e.target.files?.[0]);setConfirmed(false);}}/>}
      <p><Checkbox disabled={!file||busy} checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}>已核对查询结构和物种（人类），文件与本行一致</Checkbox></p>
      {error && <Alert type="error" message={error}/>}
    </Modal>
  </details>;
}
