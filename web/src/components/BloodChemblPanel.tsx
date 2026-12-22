// 后台任务自行续跑，页面只在用户发起时写入，刷新后按任务编号恢复查看。
import { Alert, Button, Grid, Space, Table } from 'antd';
import { useEffect, useState } from 'react';
import { api, errorText } from '../api/client';
import type { BloodStp, ChemblResult, Task } from '../api/types';

function download(result: ChemblResult) {
  const rows = [['入血成分','PubChem CID','完整结构键','证据','基因','HGNC','UniProt','三库外','ChEMBL靶点','指标','实测值 nM','实验编号','文献编号','模型分数','实验库版本','模型版本']];
  for (const row of result.rows) {
    const exp = row.source === 'experiment';
    for (const item of row.details) {
      rows.push([row.name,row.cid,row.key,exp?'结合实验测量':'模型预测',item.symbol,item.gene,item.uniprot,item.new?'是':'否',item.target,
        item.measure||'',String(item.value??''),item.assay||'',item.document||'',String(item.score??''),result.db,exp?'':result.model]);
    }
  }
  const csv = rows.map(line=>line.map(v=>'"'+(/^\s*[=+\-@]/.test(v)?"'":'')+v.replace(/"/g,'""')+'"').join(',')).join('\r\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'}));
  link.download = '入血成分_ChEMBL实验与预测.csv';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}

export default function BloodChemblPanel({sid,info,reload}:{sid:string;info:BloodStp;reload:()=>Promise<void>}) {
  const [task,setTask] = useState<Task|null>(info.chembl_task);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [onlyNew,setOnlyNew] = useState(false);
  const narrow = !Grid.useBreakpoint().sm;
  const result = info.chembl;
  const pending = info.rows.some(r=>r.state==='ready'||(!r.known&&info.missing_cids.includes(r.cid)));
  useEffect(()=>{
    if(!task || result) return;
    let cancelled=false;
    const timer=setTimeout(async()=>{
      try {
        const next=await api.task(task.task_id);
        if(cancelled) return;
        if(next.state==='running'||next.state==='queued') {setTask(next);return;}
        if(next.state!=='succeeded') setError(next.error_zh || next.state_zh);
        await reload();
        if(!cancelled) setTask(null);
      } catch(e) {if(!cancelled){setTask(null);setError(errorText(e));}}
    },2200);
    return ()=>{cancelled=true;clearTimeout(timer);};
  },[task,result,sid]);

  async function start() {
    setBusy(true);
    setError('');
    try {
      const response = await api.startBloodChembl(sid,info.binding);
      setTask(response.task);
    } catch(e) {setError(errorText(e));}
    finally {setBusy(false);}
  }
  if(!result) return <div style={{marginBlock:10}}>
    <Space wrap>
      <Button type="primary" id="chembl-start" disabled={!pending||!!task} loading={busy||!!task} onClick={()=>void start()}>
        {task?'后台核对中':'自动补查并预测'}
      </Button>
      {task?.progress?.step_zh || (pending?'仅补缺少人类靶点的入血成分。先查 ChEMBL 实验记录，仍缺时在本机预测。':'暂无符合条件的结构，见下方核对明细。')}
    </Space>
    {error && <Alert type="error" message={error} action={<Button onClick={()=>void reload()}>刷新</Button>}/>}
  </div>;

  return <section id="chembl-result">
    <p id="chembl-counts"><strong>共 {result.total} 个候选基因，其中 {result.added} 个在原三库以外</strong></p>
    <p>实验测量 {result.experimental_components} 个成分、{result.experimental} 个基因。模型预测 {result.predicted_components} 个成分、{result.predicted} 个基因。两类重合 {result.overlap} 个基因。</p>
    <p>三库外新增中，{result.experimental_new} 个有实验测量，{result.prediction_only_new} 个仅有预测。原三库 {result.original.toLocaleString()} 个基因与 A03 交集保持不变。</p>
    <Space wrap>
      <Button id="chembl-export" onClick={()=>download(result)}>下载实验与预测明细</Button>
      <Button type="link" onClick={()=>setOnlyNew(!onlyNew)}>{onlyNew?'显示全部基因':'只看三库外基因'}</Button>
    </Space>
    <Table rowKey="key" tableLayout="fixed" size="small" pagination={{defaultPageSize:12,hideOnSinglePage:true}} dataSource={result.rows}
      columns={[
        {title:'入血成分',render:(_,r)=><div style={{overflowWrap:'anywhere'}}>{r.name}
          {narrow && <div className="small muted">{r.source==='experiment'?'实验测量':'模型预测'} · 三库外 {r.added}</div>}</div>},
        {title:'依据',responsive:['sm'],width:100,render:(_,r)=>r.source==='experiment'?'实验测量':'模型预测'},
        {title:onlyNew?'三库外':'基因数',width:76,render:(_,r)=>onlyNew?r.added:r.count},
        {title:'三库外',responsive:['sm'],hidden:onlyNew,width:75,dataIndex:'added'},
      ]}
      expandable={{expandRowByClick:true,expandedRowRender:r=><div style={{maxWidth:'100%',overflowX:'auto'}}>
        <Table rowKey={item=>item.activity?String(item.activity):item.target} size="small" scroll={{x:500}}
          locale={{emptyText:'当前范围无候选基因'}} dataSource={r.details.filter(d=>!onlyNew||d.new)}
          pagination={{pageSize:8,showSizeChanger:false,hideOnSinglePage:true,simple:true}} columns={[
            {title:'基因',render:(_,v)=><>{v.symbol} {v.new?'· 新增':''}</>},
            {title:'UniProt',dataIndex:'uniprot'},
            {title:r.source==='experiment'?'实测值':'模型分数',render:(_,v)=>v.measure?v.measure+' '+v.value+' nM':v.score?.toFixed(4)},
            {title:'查看来源',render:(_,v)=><a target="_blank" rel="noreferrer" href={'https://www.ebi.ac.uk/chembl/explore/'+(v.assay?'assay/'+v.assay:'target/'+v.target)}>{v.assay||v.target}</a>},
          ]}/></div>}}/>
    <details><summary>计算依据和限制</summary>
      <p>{result.db} 返回 {result.activities} 条人源结合记录，保留 {result.measurements} 条直接对应单蛋白、有 pChEMBL 的定量测量。测量值须结合单位和浓度判断，不代表有效。</p>
      <p>{result.model} 官方模型按分数大于 0.5 列出候选。{result.model_outputs} 个输出中有 {result.mapped_outputs} 个能唯一对应人类基因。分数不代表结合概率，天然产物尤其是大分子皂苷仍需实验验证。</p>
    </details>
  </section>;
}
