// 联合来源试跑和正式 A06 共用同一审核流程，读取、核查和确认冻结相互独立。
import { Alert, Button, Checkbox, Radio, Skeleton } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { API_BASE, api, ApiError, errorText } from '../api/client';
import LayerMatrix from './LayerMatrix';
import type { DockingMode, PocketRequest, PocketReviewInfo, PocketStrategy } from '../api/types';
import { useApp } from '../lib/appContext';
import PocketReviewTable, { strategies } from './PocketReviewTable';

type Props = {studyId:string; trialId?:string};
type Choices = Record<string,string>;

/** 表单只核对是否选齐、版本是否匹配。科学资格、排除原因和数量均由后端提供。 */
export function ReviewForm({info, pending, submit}: {
  info:PocketReviewInfo; pending?:PocketRequest['action']; submit:(body:PocketRequest)=>void;
}) {
  const [mode,setMode]=useState<DockingMode>(info.mode ?? 'strict');
  const layered=!!info.layered_version;
  const frozen = info.state === 'frozen';
  const completed = info.state==='completed';
  const levels:DockingMode[]=['strict','standard','extended'];
  const next=levels.slice(levels.indexOf(info.mode!)+1);
  const supplement=(value:DockingMode)=>submit({action:'prepare',context_hash:info.context_hash,
    strategies:info.strategies,mode:value,previous_job:info.job});
  const reviewed = info.state === 'review' || frozen || info.state === 'completed';
  // 新批次不预选策略；已产生审核表时仅回显该表实际绑定的策略。
  const [checked, setChecked] = useState<PocketStrategy[]>(reviewed || info.state==='running' ? info.strategies : []);
  const [choices, setChoices] = useState<Choices>(frozen || info.state === 'completed' ? info.choices : info.fixed_choices??{});
  const same = checked.length === info.strategies.length && checked.every(key=>info.strategies.includes(key));
  const current = reviewed && same && (info.mode ? mode===info.mode : !layered || mode==='strict') && !!info.review_hash;
  const canPrepare = ['ready','failed','historical','review'].includes(info.state) && !!info.context_hash;
  const locked = !!pending || !!info.active || info.state === 'running' || completed || frozen;
  const missing = info.required_choices.filter(id=>!choices[id]);
  const needed = missing.map(id=>info.rows.find(row=>row.target_id===id)?.symbol || id);
  const prepareReason = !canPrepare ? info.reason_zh || '请等待本批资料就绪。'
    : !checked.length ? '请至少选择一种结合口袋筛选策略。'
    : current && info.counts.included > 0 ? '已核查当前策略，请查看审核表。' : '';
  const freezeReason = !checked.length ? '未选策略，不能启动对接。'
    : !current || !info.context_hash ? '请先按当前策略核查候选口袋。'
    : needed.length && !frozen ? '请为以下蛋白各选一个位点。' + needed.join('、')
    : !info.can_freeze ? info.reason_zh || '本批尚不具备冻结条件。' : '';

  /** 策略变更后不得沿用上次尚未提交的人工选择。 */
  function change(key:PocketStrategy, selected:boolean) {
    setChecked(previous=>selected ? [...previous,key] : previous.filter(value=>value!==key));
    setChoices({});
  }

  return <>
    {(info.historical || info.state === 'historical') && <Alert type="warning" showIcon
      message="旧规则下的结果需重新复核。原记录和下载保留，新一轮按本次审核表执行。" />}
    {layered && <><Radio.Group aria-label="计算范围" value={mode} disabled={locked || info.supplement}
        onChange={e=>{setMode(e.target.value);setChoices({});}}>
      <Radio.Button value="strict">严格筛选</Radio.Button>
      <Radio.Button value="standard">标准探索</Radio.Button>
      <Radio.Button value="extended">扩展探索</Radio.Button>
    </Radio.Group>
    <span className="small">{mode==='strict'?'仅 A/B 实验位点。':mode==='standard'?
      '补充概率 ≥50% 的纯预测位点，预测结构 PAE ≤10 Å。':'纯预测位点可放宽至 PAE ≤15 Å，其他质控不变。'}</span></>}
    <p className="small">下列选项用于 A/B 级位点，可多选。{layered && mode!=='strict' && '所选探索模式还会核查无实验定位依据的预测口袋。'}位点有实验依据，不能证明本次成分与蛋白结合。</p>
    <div className="pocket-options" role="group" aria-label="结合口袋筛选策略">
      {strategies.map(({key,name,detail})=><Checkbox key={key} aria-label={name} checked={checked.includes(key)}
        disabled={locked || info.supplement} onChange={event=>change(key,event.target.checked)}>
        <strong>{name}</strong><span className="small muted">{detail}</span>
      </Checkbox>)}
    </div>
    {completed && info.extendable && info.counts.excluded>0 && <div className="pocket-actions">
      {next.length>0 && <span className="small">探索只补未纳入的蛋白。纯预测口袋概率须 ≥50%，标准和扩展模式的 PAE 上限分别为 10 Å 和 15 Å。</span>}
      {next.map(v=><Button key={v} disabled={!!pending || info.active} onClick={()=>supplement(v)}>
        {v==='standard'?'补算标准探索':'补算扩展探索'}</Button>)}
      {missing.length>0 && <Button disabled={!!pending || info.active} onClick={()=>supplement(info.mode!)}>处理待选位点</Button>}
      {(next.length>0 || missing.length>0) && <span className="small muted">保留已冻结位点和原报告。</span>}
    </div>}
    {info.reason_zh && <p role="status">{info.reason_zh}</p>}
    {!frozen && info.state !== 'completed' && info.state !== 'running' && <div className="pocket-actions">
      <Button loading={pending==='prepare'} disabled={locked || !canPrepare || !!prepareReason}
        type={current ? 'default' : 'primary'} onClick={()=>submit({
          action:'prepare',context_hash:info.context_hash,strategies:checked,...(layered?{mode}:{}),
        })}>{layered ? '核查并自动对接' : current && !info.counts.included ? '重新核查候选口袋（不对接）' : '核查候选口袋（不对接）'}</Button>
      <span className="small muted">{prepareReason && prepareReason !== info.reason_zh ? prepareReason : ''}</span>
    </div>}
    {current && <>
      {info.required_choices.length > 0 && info.state==='review' &&
        <Alert type="info" showIcon message="部分蛋白有多个可选位点。请对照来源、链号、配体和残基，在表内为每个蛋白选择一个位点。" />}
      <PocketReviewTable info={info} choices={choices} onChoose={locked ? undefined :
        (id,row)=>setChoices(previous=>({...previous,[id]:row}))}/>
    </>}
    {(!layered || (reviewed && !info.active && info.counts.included>0)) && info.state !== 'completed' && info.state !== 'running' && <div className="pocket-actions">
      <Button type="primary" disabled={!!pending || !!freezeReason} loading={pending==='freeze'}
        onClick={()=>submit({action:'freeze',context_hash:info.context_hash,review_hash:info.review_hash,choices})}>
        {frozen ? '按已冻结位点继续对接' : '确认冻结并启动对接'}
      </Button>
      <span className="small muted" role="status">{freezeReason ||
        '同一蛋白的全部成分使用相同位点。对接结果另行复核。'}</span>
    </div>}
  </>;
}

/** 后台任务沿全局任务面板跟踪。版本冲突只刷新，不重发写请求。 */
export function LayerReports({studyId,trialId,review}:Props & {review?:PocketReviewInfo}) {
  const [results,setResults]=useState<PocketReviewInfo['reports']>();
  const [error,setError]=useState('');
  const {refreshTick}=useApp();
  useEffect(()=>{
    if(review) return;
    let active=true;
    api.pocketReview(studyId,trialId).then(data=>{
      if(active){setResults(data.reports); setError('');}
    }).catch(reason=>{if(active){setResults(undefined);setError(errorText(reason));}});
    return ()=>{active=false;};
  },[studyId,trialId,review,refreshTick]);
  const reports=review ? review.reports : results;
  if(!review && error)return <Alert type="warning" message={'分层报告读取失败。'+error}/>;
  if(!reports?.length)return null;
  const modes={strict:'严格筛选',standard:'标准探索',extended:'扩展探索'};
  return <section className={review ? "stack" : "card stack"} aria-label="A07 分层对接报告">
    <strong>A07 分层对接报告</strong>
    {reports.map(({job,mode,summary})=>{
      const params=new URLSearchParams({job});
      if(trialId) params.set('trial_id',trialId);
      const url=API_BASE+'/studies/'+studyId+'/analysis-plan/pocket-review?'+params.toString();
      return <div key={job} className="pocket-actions" data-mode={mode}>
        <strong>{modes[mode]}</strong><span>{summary}</span>
        <a href={url+'&report=main'} download>下载主报告</a>
        <a href={url+'&report=brief'} download>下载简略版</a>
      </div>;
    })}
  </section>;
}

export default function PocketReview({studyId,trialId}:Props) {
  const {refreshTick,bumpRefresh,openTasks,trackTasks} = useApp();
  const [info,setInfo] = useState<PocketReviewInfo>();
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const [tick,setTick] = useState(0);
  const [pending,setPending] = useState<PocketRequest['action']>();
  const lock = useRef(false);
  const active = useRef(true);
  useEffect(()=>{
    active.current=true;
    return ()=>{ active.current=false; };
  },[]);
  useEffect(()=>{
    let current=true;
    api.pocketReview(studyId,trialId).then(value=>{
      if (current) {setInfo(value); setError('');}
    }).catch(reason=>{
      if (current) {setInfo(undefined); setError(errorText(reason));}
    });
    return ()=>{current=false;};
  },[studyId,trialId,refreshTick,tick]);

  useEffect(()=>{
    if(!info?.active && info?.state!=='running')return;
    const timer=setTimeout(()=>setTick(n=>n+1),3000);
    return ()=>clearTimeout(timer);
  },[info]);
  async function control(){
    if(!info?.job || lock.current)return;
    lock.current=true;
    try {
      await api.controlPocket(studyId,{job:info.job,context_hash:info.context_hash,
        trial_id:trialId,action:info.paused?'resume':'pause'});
      setTick(n=>n+1);
    } catch(e){setNotice(errorText(e))} finally{lock.current=false}
  }

  /** 显式点击才提交，提交期间关闭重复入口，失败后保留原说明。 */
  async function submit(body:PocketRequest) {
    if (lock.current || !info) return;
    lock.current=true;
    setPending(body.action);
    setNotice('');
    try {
      const {task}=await api.submitPocketReview(studyId,trialId ? {...body,trial_id:trialId} : body);
      trackTasks([task]);
      if (active.current) {
        setInfo(undefined);
        if (task.state==='failed') setNotice(task.error_zh || '任务未启动，请查看后台任务。');
        openTasks(task.task_id);
      }
      bumpRefresh();
    } catch (reason) {
      if (active.current) {
        const stale = reason instanceof ApiError && reason.status===409;
        setNotice((stale ? '状态已更新，请核对最新资料。' : '') + errorText(reason));
        if (stale) {setInfo(undefined); bumpRefresh();}
      }
    } finally {
      lock.current=false;
      if (active.current) setPending(undefined);
    }
  }

  return <section className="card stack pocket-review" id={trialId ? 'trial-pocket-review' : 'a06-pocket-review'}>
    <div className="pocket-actions">
      <h2>结合口袋筛选策略</h2>
      <Button size="small" disabled={!!pending} onClick={()=>{setTick(n=>n+1);setNotice('');}}>刷新审核状态</Button>
      {info?.state==='running' && <Button size="small" onClick={()=>openTasks()}>查看后台进度</Button>}
    </div>
    {error && <Alert type="error" showIcon message={error}/>}
    {notice && <Alert type="warning" showIcon message={notice}/>}
    {!info && !error && <Skeleton active title={false} paragraph={{rows:2}}/>}
    {info?.archive && <span>历史输入独立试跑 · 仅用 A04 第二轮子集，原研究不变。</span>}
    {info?.reports?.length ? <LayerReports studyId={studyId} trialId={trialId} review={info}/> : null}
    {info?.live && <LayerMatrix key={info.job} info={info} control={control}/>}
    {info && <ReviewForm key={[studyId,trialId,info.context_hash,info.review_hash,info.state].join(':')}
      info={info} pending={pending} submit={submit}/>}
  </section>;
}
