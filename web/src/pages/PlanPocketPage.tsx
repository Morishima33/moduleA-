// 保留旧预测口袋的原始资料和已存选择，统一回到 A06_PREP 核查新策略。
import { Alert, Button, Collapse, Skeleton } from 'antd';
import { useEffect, useState } from 'react';
import { api, errorText } from '../api/client';
import type { PlanPocketInfo } from '../api/types';
import { useApp } from '../lib/appContext';
import { hrefFor } from '../lib/route';

/** 旧链接只读，按研究与准备运行显示证据，不再允许采用旧版探索位点。 */
export default function PlanPocketPage({ studyId }: {studyId: string}) {
  const {refreshTick} = useApp();
  const [info, setInfo] = useState<PlanPocketInfo | null>(null);
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let current = true;
    setInfo(null);
    setError('');
    api.planPockets(studyId).then(value => {
      if (current) setInfo(value);
    }).catch(reason => { if (current) setError(errorText(reason)); });
    return () => { current = false; };
  }, [studyId, refreshTick, tick]);
  const decisions = new Map(info?.saved_decisions?.map(row => [row.target_id, row.pocket_key]));

  return <main className="stack" style={{maxWidth:1100, margin:'24px auto', padding:'0 16px', overflowWrap:'anywhere'}}>
    <section className="card stack">
      <h1 style={{margin:0, fontSize:22}}>旧版预测口袋证据（只读）</h1>
      <Alert type="warning" showIcon message="旧规则下的位点需重新复核。请回到对接准备页选择结合口袋筛选策略。" />
      <Button href={hrefFor({page:'study',studyId,moduleId:'A06_PREP'})}>返回对接准备</Button>
    </section>
    {error && <Alert type="error" showIcon message={error} action={<Button onClick={() => setTick(n => n + 1)}>重新加载</Button>}/>}
    {!info ? (error ? null : <Skeleton active/>) : !info.supported ? <Alert type="warning" showIcon message={info.reason_zh}/> : <>
      <section className="card" style={{overflowWrap: 'anywhere'}}>
        <Alert type={info.testing ? 'warning' : 'info'} showIcon message={info.study_label_zh} description={info.purpose_zh}/>
        <p className="small muted">当前准备版本 {info.expected_preparation_run_id}<br/>证据版本 {info.source_preparation_run_id}</p>
        {info.current_summary && <Alert type="info" message={`可用 ${info.current_summary.ready_pairs} 组，NA ${info.current_summary.na_pairs} 组，已评分 ${info.current_summary.scored_pairs} 组`}
          description={info.current_summary.message_zh}/>}
      </section>
      {info.items.map(row => <section className="card" key={row.target_id}>
        <h2>{row.symbol} <span className="small muted">{row.target_id}</span></h2>
        <p className="small muted">原准备记录 {row.state} · {row.reason_zh}</p>
        <Collapse items={row.options.map((option, i) => ({key:String(i),
          label: <span>{option.pdb_id} · {option.reason_zh}
            {option.pocket_key && decisions.get(row.target_id) === option.pocket_key && '（旧版已选）'}</span>,
          children: <div className="small" style={{overflowWrap: 'anywhere'}}>
            <p>{option.reason_zh}</p><p>UniProt 编号 {option.uniprot || '—'} · 结构链 {option.chains?.join(', ') || '—'}</p>
            <p>预测位点残基 {option.mapped_residues?.join(' ') || '—'}</p>
            <p>搜索范围中心 {option.box?.center.join(', ') || '—'} · 尺寸（Å）{option.box?.size.join(', ') || '—'}</p>
            <p>口袋校验值 {option.pocket_key || '未形成'}</p>
            {option.prediction_files?.map(file => <p key={file.path}>原始预测文件 {file.path}<br/>SHA-256 {file.sha256}</p>)}
          </div>}))}/>
      </section>)}
    </>}
  </main>;
}
