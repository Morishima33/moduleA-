import {Button, InputNumber, Progress, Select} from 'antd';
import {useState} from 'react';
import type {LayerPair,PocketReviewInfo} from '../api/types';

const groups=[['A','B'],['A','B','C'],['A','B','C','C*']];
const levels=['strict','standard','extended'];
export function countHits(rows:LayerPair[], grades:string[], cutoff:number){
  return new Set(rows.filter(r=>grades.includes(r.grade) && r.score!=null && r.score<cutoff).map(r=>r.parent)).size;
}
function csv(rows:LayerPair[]){
  const quote=(s:unknown)=>{
    const raw=String(s??'');
    const value=typeof s==='string' && /^[=+@\-\t\r]/.test(raw) ? "'"+raw : raw;
    return '"'+value.replace(/"/g,'""')+'"';
  };
  const lines=[['母体','成分','成分编号','蛋白','靶点编号','计算层','位点依据','尝试次数','等级','结构','构象','原始评分','接触残基','扩盒','原因'],
    ...rows.map(r=>[r.parent,r.compound,r.compound_id,r.symbol,r.target_id,r.layer,r.site_grade,r.attempts,r.grade,r.structure_grade,
      r.pose_grade,r.score??'NA',r.contacts.join('/'),r.expanded?'是':'否',r.reason])];
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob(['\ufeff',lines.map(line=>line.map(quote).join(',')).join('\r\n')],{type:'text/csv'}));
  link.download='A06_当前筛选结果.csv';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}

export default function LayerMatrix({info,control}:{info:PocketReviewInfo;control:()=>void}){
  const [group,setGroup]=useState(3);
  const [level,setLevel]=useState(2);
  const [cutoff,setCutoff]=useState<number|null>(null);
  const [filter,setFilter]=useState('');
  const [path,setPath]=useState('');
  const [custom,setCustom]=useState('');
  const [selected,setSelected]=useState('');
  const live=info.live!;
  const pathways=info.pathways||{};
  const genes=new Set(path==='custom'?custom.trim().split(/[,，;\s/]+/):pathways[path]||[]);
  const all=live.items.filter(r=>(!path || genes.has(r.symbol)) &&
    (!r.layer || levels.indexOf(r.layer)<=level) &&
    [r.compound,r.symbol,r.compound_id,r.target_id].some(s=>s.toLowerCase().includes(filter.toLowerCase())));
  const rows=all.filter(r=>(group===3 || groups[group].includes(r.grade)) &&
    (cutoff==null || (r.score!=null && r.score<cutoff && !['D','NA'].includes(r.grade))));
  const targets=[...new Set(rows.map(r=>r.symbol))];
  const names=new Map(rows.map(r=>[r.compound_id,r.compound]));
  const cells=new Map(rows.map(r=>[JSON.stringify([r.compound_id,r.symbol]),r]));
  const pick=cells.get(selected);
  const scored=live.items.filter(r=>r.score!=null).length;
  const excluded=live.items.filter(r=>r.grade==='D').length;
  return <div className="stack">
    <div className="pocket-actions"><strong>已处理 {live.done}/{live.total} 组</strong>
      <span>取得评分 {scored} 组{excluded ? '（含 D 级 '+excluded+' 组）' : ''} · NA {live.items.filter(r=>r.grade==='NA').length} 组 · 复用 {live.reused} 组</span>
      {live.done<live.total && <span>剩余 {live.total-live.done} 组 · 并发上限 {live.workers} 组</span>}
      {info.active && info.state==='frozen' && <>
        {live.remaining_s!=null && !info.paused && <span>约剩 {Math.ceil(live.remaining_s/60)} 分钟</span>}
        <Button onClick={control}>{info.paused?'继续计算':'暂停后续组合'}</Button></>}
    </div>
    <Progress percent={Math.floor(100*live.done/Math.max(live.total,1))}/>
    <div style={{display:'flex',gap:8,flexWrap:'wrap'}}>
      <Select aria-label="累计计算层" style={{width:148}} value={Math.min(level,levels.indexOf(info.mode!))} onChange={setLevel}
        options={['严格','含标准探索','含扩展探索'].slice(0,levels.indexOf(info.mode!)+1).map((label,value)=>({label,value}))}/>
      <Select aria-label="证据等级" value={group} onChange={setGroup} style={{width:156}}
        options={['仅 A/B','A/B/C','A/B/C/C*','全部含异常'].map((label,value)=>({label,value}))}/>
      <InputNumber aria-label="评分严格小于" placeholder="评分 <" value={cutoff} onChange={setCutoff}/>
      <input type="search" placeholder="成分或靶点" value={filter} onChange={e=>setFilter(e.target.value)}/>
      <Select showSearch optionFilterProp="label" aria-label="通路" style={{width:218}} value={path} onChange={setPath}
        options={[{value:'',label:'所有通路'},{value:'custom',label:'自定义基因集'},
          ...Object.keys(pathways).map(value=>({value,label:value}))]}/>
      <Button disabled={!rows.length} onClick={()=>csv(rows)}>下载当前明细</Button>
    </div>
    {path==='custom' && <><input type="file" aria-label="导入基因集" accept=".txt,.csv,.tsv"
      onChange={async e=>{const file=e.target.files?.[0];if(file)setCustom(await file.text())}}/><textarea placeholder="粘贴 Gene Symbol，用逗号或换行分隔" value={custom} onChange={e=>setCustom(e.target.value)}/></>}
    <div className="small">可评价靶点 {new Set(all.filter(r=>groups[2].includes(r.grade)).map(r=>r.target_id)).size} 个 · 独立成分按母体去重（以下固定阈值，不含 D 和 NA）</div>
    <div style={{display:'flex',flexWrap:'wrap',gap:16}}>
      {groups.map(g=><span key={g.length}><strong>{g.join('/')}</strong>　&lt; −6　{countHits(all,g,-6)}　&lt; −8　{countHits(all,g,-8)}</span>)}
    </div>
    <div style={{overflow:'auto',maxHeight:400}}>
      {!rows.length?'当前筛选范围内暂无结果':
      <table style={{borderSpacing:3,whiteSpace:'nowrap'}}><thead><tr><th>成分 / 蛋白</th>{targets.map(t=><th key={t}>{t}</th>)}</tr></thead>
      <tbody>{[...names].map(([id,name])=><tr key={id}><th style={{textAlign:'left',maxWidth:200,overflow:'hidden',textOverflow:'ellipsis'}} title={id}>{name}</th>
        {targets.map(t=>{
          const key=JSON.stringify([id,t]),r=cells.get(key);
          return <td key={key}>{r?<button type="button" onClick={()=>setSelected(key)} title={r.reason}
            style={{padding:'7px 10px',width:'100%',cursor:'pointer',border:0,borderRadius:4,color:'#102837',
              background:['D','NA'].includes(r.grade)?'#ebedef':'rgba(20,155,148,'+Math.min(.74,Math.max(.08,-(r.score??0)/15))+')'}}>
            {r.score??''} {r.grade}</button>:'—'}</td>;
        })}</tr>)}</tbody></table>}
    </div>
    {pick && <div role="status">{pick.compound} · {pick.symbol} · {pick.grade} {pick.structure_grade} {pick.pose_grade}
      · 尝试 {pick.attempts??0} 次 · 位点 {pick.site_grade??'—'} {pick.expanded?' · 已扩盒一次':''} · 接触残基 {pick.contacts.join('、')||'无'} {pick.reason}</div>}
    <span className="small muted">点击格子看依据。颜色越深，原始评分越低。灰格仅供核查，C* 表示定位存疑。</span>
  </div>;
}
