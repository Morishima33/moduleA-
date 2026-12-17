import { Alert, Button, Space } from 'antd';
import { useEffect, useState } from 'react';
import { api, errorText } from '../api/client';
import { useApp } from '../lib/appContext';
import type { Task } from '../api/types';

export type TrialView = {
  key: string; task?: Task | null;
  result?: { scored: number; pending: number; notes: string[];
    pairs: {compound:string; receptor:string; score:number|null; reason_zh:string}[];
    files: Record<string, string> } | null;
};

/** 只在本批独立富集下启动，不改变正式流程的设置或复核。 */
export default function JointTrial({sid, tid}: {sid:string; tid:string}) {
  const app = useApp();
  const [view, setView] = useState<TrialView>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const active = view?.task && ['queued','running'].includes(view.task.state);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let live = true;
    let timer: number | undefined;
    async function read() {
      try {
        const data = await api.jointTrial(sid, tid);
        if (!live) return;
        setView(data); setError('');
        if (data.task && ['queued','running'].includes(data.task.state)) timer = window.setTimeout(read, 5000);
      } catch (reason) {
        if (live) setError(errorText(reason));
      }
    }
    void read();
    return () => {live = false; window.clearTimeout(timer);};
  }, [sid,tid,refresh]);
  async function start() {
    if (!view || busy || active) return;
    setBusy(true);
    try {
      const {task} = await api.startJointTrial(sid,tid,view.key);
      app.trackTasks([task]); app.openTasks(task.task_id);
      setView({...view,task}); setRefresh(n=>n+1);
    } catch(reason) {setError(errorText(reason));}
    finally {setBusy(false);}
  }
  const result=view?.result;
  return <section id="joint-trial">
    <h4>联合来源分析 · 独立试跑</h4>
    {error && <Alert type="warning" message={error} action={<Button onClick={()=>setRefresh(n=>n+1)}>刷新</Button>}/>}
    {result ? <>
      <p>已评分 {result.scored}/4 组。仅供流程测试，正式研究保持不变。</p>
      {result.notes.map(note=><p key={note}>{note}</p>)}
      <Space wrap><Button type="primary" href={result.files.report}>下载 A07 试跑报告</Button>
        <Button href={result.files.matrix}>下载评分表</Button>
        <Button href={result.files.heatmap}>下载热图</Button>
        <Button href={result.files.issues}>查看 STRING 未匹配项（{result.pending}）</Button></Space>
      <img src={result.files.heatmap} alt="联合来源独立试跑评分矩阵，单位 kcal/mol" style={{display:'block',maxWidth:'100%'}}/>
      {result.pairs.filter(p=>p.score===null).map(p=><p key={p.compound+p.receptor}>{p.compound} / {p.receptor} 未评分。{p.reason_zh}</p>)}
    </> : active && view?.task ? <Button onClick={()=>app.openTasks(view.task!.task_id)}>查看试跑进度</Button> : view && !error ? <>
      <p>按原排序取前 2 个成分和前 2 个受体。复用本次富集，保留正式研究和待核条目。</p>
      {view.task?.error_zh && <p>{view.task.error_zh}</p>}
      <Button type="primary" loading={busy} onClick={()=>void start()}>{view.task?'继续 2×2 试跑':'开始 2×2 试跑'}</Button>
    </> : !error && <p>读取试跑记录…</p>}
  </section>;
}
