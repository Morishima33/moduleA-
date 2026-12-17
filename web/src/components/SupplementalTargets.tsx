// 在 A01 补充靶点，在 A03 查看独立预览和同批图表。
import { Alert, Button, Input, Space, Table } from 'antd';
import { useEffect, useState } from 'react';
import { api, errorText } from '../api/client';
import { useApp } from '../lib/appContext';
import { hrefFor } from '../lib/route';
import JointTrial from './JointTrial';
import { Results, type IndependentA05Result } from './IndependentA05';

interface Counts {formula: number; disease: number; intersection: number}
interface Target {input: string; target_id: string; symbol: string; in_disease: boolean; already_in_formula: boolean}
interface Pending {input: string; status: string; candidates: string}
export interface SupplementalResult {
  revision_id: string;
  a05_task?: string | null;
  source: string;
  original: Counts;
  extended: Counts;
  rows: Target[];
  pending: Pending[];
  venn_url: string;
  intersection_url: string;
}
export interface SupplementalInfo {
  expected_input_hash: string;
  available: boolean;
  latest: SupplementalResult | null;
}

function SupplementAnalysis({studyId, result}: {studyId: string; result: SupplementalResult}) {
  const app = useApp();
  const [task, setTask] = useState(result.a05_task);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [report, setReport] = useState<IndependentA05Result>();
  useEffect(() => {
    if (!task || report) return;
    let current = true;
    // 重新打开时，补充交集接口已核实该任务完成且属于本版本。
    const status = task === result.a05_task ? Promise.resolve({state:'succeeded'}) :
      api.independentA05(studyId).then(info => info.tasks.find(item => item.task_id === task));
    status.then(async job => {
      if (!current) return;
      if (!job) throw Error('未找到这次任务，请收起后重新打开预览');
      if (job.state === 'succeeded') {
        const value = await api.independentA05Result(studyId, task);
        if (!current) return;
        if (value.input.revision_id !== result.revision_id) throw Error('任务与本批预览不符，请刷新');
        setReport(value); setError('');
      } else if (['failed', 'cancelled', 'canceled', 'interrupted'].includes(job.state)) {
        setError('上次任务未完成，请在后台任务中查看原因后重试');
        setTask(null);
      }
    }).catch(reason => { if (current) setError(errorText(reason)); });
    return () => { current = false; };
  }, [studyId, task, app.refreshTick, report, result.revision_id, result.a05_task]);
  async function start() {
    setBusy(true); setError('');
    try {
      const {task: job} = await api.runIndependentA05(studyId, {mode:'supplement', revision_id:result.revision_id});
      setTask(job.task_id); app.trackTasks([job]); app.openTasks(job.task_id); app.bumpRefresh();
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }
  const edit = <a href={hrefFor({page:'study', studyId, moduleId:'A01', focus:'supplement'})}>到 A01 补充靶点</a>;
  if (result.pending.length) return <p>请先{edit}，核对待核编号后重新预览。</p>;
  if (!result.extended.intersection) return <p>交集为空，无法富集。{edit}</p>;
  return <>
    {error && <Alert showIcon type="error" message={error} />}
    {task && (report || task === result.a05_task) && <JointTrial key={task} sid={studyId} tid={task}/>}
    {report ? <><strong>补充交集 · 独立 A05 结果</strong><Results value={report}/></> : task ?
      <Button onClick={() => app.openTasks(task)}>查看本批独立 A05 任务</Button> :
      <Space wrap><Button type="primary" loading={busy} onClick={() => void start()}>用补充后的交集运行独立 A05</Button>
        <span className="small muted">只分析这批交集，保留正式结果。</span></Space>}
  </>;
}

/** 用户打开后读取当前绑定，历史科学结果继续由原页面提供。 */
export default function SupplementalTargets({studyId, readOnly = false, showSupplement, openRequest}: {studyId:string; readOnly?: boolean; showSupplement?: boolean; openRequest: number}) {
  const [info, setInfo] = useState<SupplementalInfo>();
  const [text, setText] = useState('');
  const [source, setSource] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const app = useApp();
  useEffect(() => {
    if ((showSupplement || openRequest) && !info && !busy) void open();
  }, [showSupplement, openRequest]);
  async function open() {
    if (info) { setInfo(undefined); return; }
    setBusy(true); setMessage('');
    try { setInfo(await api.supplementalTargets(studyId)); }
    catch (error) { setMessage(errorText(error)); }
    finally { setBusy(false); }
  }
  async function run() {
    if (!info?.available) return;
    setBusy(true); setMessage('');
    try {
      const identifiers = [...new Set(text.split(/[\s,，;；]+/).filter(Boolean))];
      await api.prepareSupplementalTargets(studyId, { expected_input_hash: info.expected_input_hash, identifiers, source });
      setInfo(await api.supplementalTargets(studyId)); app.bumpRefresh();
    } catch (error) { setMessage(errorText(error)); setInfo(undefined); }
    finally { setBusy(false); }
  }
  const result = info?.latest;
  return <section className="card stack" style={{gap: 8}} id="supplemental-targets">
    <div><Button loading={busy} onClick={() => void open()}>{info ? '收起补充靶点' : readOnly ? '查看补充靶点的交集预览' : '补充靶点'}</Button></div>
    {message && <Alert showIcon type="error" message={message} />}
    {info && !readOnly && <>
      <p className="small muted">从 Excel 复制基因列，只粘贴基因符号或 HGNC 编号。补充交集可单独做富集分析。</p>
      <Input aria-label="补充靶点来源" value={source} onChange={e => setSource(e.target.value)} placeholder="来源文件及工作表" maxLength={500}/>
      <Input.TextArea aria-label="补充基因清单" value={text} onChange={e => setText(e.target.value)} rows={3} maxLength={23000}/>
      <Button type="primary" loading={busy} disabled={!text.trim() || !source.trim() || !info.available} onClick={() => void run()}>核验并生成 A03 对照预览</Button>
      {!info.available && <p>请先补齐 A00、A01 和 A02。</p>}
    </>}
    {info && readOnly && !result && <p>本批还没有补充预览。<a href={hrefFor({page:'study',studyId,moduleId:'A01',focus:'supplement'})}>到 A01 补充靶点</a></p>}
    {result && <>
      <p>交集原有 {result.original.intersection.toLocaleString()} 个，补充预览 {result.extended.intersection.toLocaleString()} 个。</p>
      <p className="small muted">补充来源 {result.source}</p>
      <Table size="small" rowKey="target_id" scroll={{x: 450}} dataSource={result.rows} pagination={{defaultPageSize: 10}} columns={[
        { title: 'HGNC', dataIndex: 'target_id' }, { title: '基因', dataIndex: 'symbol' },
        { title: '在原方剂集合', render: (_, row) => row.already_in_formula ? '是' : '否' },
        { title: '进入扩展交集', render: (_, row) => row.in_disease ? '是' : '否' },
      ]}/>
      {!!result.pending.length && <p>待核 {result.pending.length} 项。{result.pending.map(row => row.input).join('、')}</p>}
      <Space wrap><Button href={result.venn_url}>下载补充韦恩图</Button><Button href={result.intersection_url}>下载交集基因表</Button></Space>
      <SupplementAnalysis key={result.revision_id} studyId={studyId} result={result}/>
    </>}
  </section>;
}
