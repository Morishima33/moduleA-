// 文件用途：展示后台自动分析的进度、阶段结果与报告下载。
import { Alert, Button, Skeleton } from 'antd';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { api, ApiError, apiUrl, errorText } from '../api/client';
import type { AutomaticPipelineInfo, AutomaticPipelineStage, AutomaticPreviewStage } from '../api/types';
import { useApp } from '../lib/appContext';
import { hrefFor } from '../lib/route';
import { stateStyle } from '../lib/theme';

const SystemPipelinePage = lazy(() => import('./SystemPipelinePage'));
const pipelineStates = {
  idle: { label: '待开始', tone: 'idle' },
  running: { label: '分析中', tone: 'running' },
  complete: { label: '分析完成', tone: 'published' },
  partial: { label: '部分结果', tone: 'review' },
  paused: { label: '已暂停', tone: 'waiting' },
  failed: { label: '分析失败', tone: 'failed' },
};
const stageStates: Record<string, string> = {
  idle: '未开始', waiting: '等待上游', pending: '等待执行', queued: '已排队', running: '进行中',
  complete: '完成', completed: '完成', reused: '已复用', partial: '部分结果',
  not_applicable: '不适用', skipped: '已跳过', blocked: '条件不足', failed: '失败', paused: '已暂停', unchanged: '沿用原状态',
};
const stageNames: Record<string, string> = {
  A00: '研究登记', A01: '方剂靶点', A02: '疾病靶点', A03: '交集',
  A03_SELECT: '成分筛选', A04: '网络分析', A04_SELECTION: '受体筛选', A05: '富集分析',
  A06_INPUT: '对接资料', A06_PREP: '结构准备', A06_QUALIFY: '结构质控', A06: '分子对接', A07: '报告',
};
const resultModules = new Set(['A00', 'A01', 'A02', 'A03', 'A03_SELECT', 'A04', 'A05', 'A06_PREP', 'A06', 'A07']);
const previewStates = new Set(['complete', 'completed', 'reused', 'partial']);
const stageGroups = [
  ['A00'], ['A01'], ['A02'], ['A03', 'A03_SELECT'], ['A04', 'A04_SELECTION'], ['A05'],
  ['A06', 'A06_INPUT', 'A06_PREP', 'A06_QUALIFY'], ['A07'],
];
function hasPreview(stage: string): stage is AutomaticPreviewStage {
  return stage === 'A03' || stage === 'A04' || stage === 'A05' || stage === 'A06';
}
const countNames: Record<string, string> = {
  pair_count: '对接组合', ready_pairs: '通过准备与质控', scored_pairs: '已评分',
  na_pairs: '未取得评分（NA）', failed_pairs: '评分失败',
};

/** 优先采用接口给出的阶段名称。 */
function stageLabel(stage: AutomaticPipelineStage) {
  return stage.stage_label_zh ?? stageNames[stage.stage] ?? stage.stage;
}

/** 首批评分按归档原顺序显示，缺失值保留为 NA。 */
function MatrixPreview({ preview }: { preview: NonNullable<AutomaticPipelineStage['preview']> }) {
  return <div className="automatic-matrix-preview" tabIndex={0} role="region" aria-label="对接结果预览">
    <table>
      <caption>已归档 {preview.total} 个组合，当前显示 {preview.rows.length} 个</caption>
      <thead><tr>
        <th scope="col">成分</th><th scope="col">受体</th><th scope="col">评分</th><th scope="col">状态</th><th scope="col">说明</th>
      </tr></thead>
      <tbody>{preview.rows.map((row, index) => <tr key={index}>
        <td>{row.compound}</td><td>{row.receptor}</td><td>{row.score ?? 'NA'}</td><td>{row.state_zh}</td>
        <td>{row.reason_zh.includes('SSL: CERTIFICATE_VERIFY_FAILED')
          ? <span title={row.reason_zh}>受体结构下载失败，证书校验未通过</span> : row.reason_zh}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function ResultPreview({ preview }: { preview: NonNullable<AutomaticPipelineStage['result_preview']>[number] }) {
  return <div className="automatic-matrix-preview" tabIndex={0} role="region" aria-label={`${preview.title_zh}预览`}>
    <table>
      <caption>{preview.title_zh} · {preview.total} 条归档记录，显示前 {preview.rows.length} 条</caption>
      <thead><tr>{preview.columns.map(column => <th scope="col" key={column}>{column}</th>)}</tr></thead>
      <tbody>{preview.rows.map((row, index) => <tr key={index}>
        {row.map((cell, column) => <td key={preview.columns[column]}>{cell ?? '—'}</td>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

/** 滚到本阶段才读取少量归档记录，锁定在页面当前展示的运行。 */
function ReadStagePreview({ studyId, stage, runId }: { studyId: string; stage: AutomaticPreviewStage; runId: string }) {
  const marker = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [result, setResult] = useState<AutomaticPipelineStage>();
  const [error, setError] = useState('');
  useEffect(() => {
    const element = marker.current;
    if (!element) return;
    if (typeof IntersectionObserver === 'undefined') { setVisible(true); return; }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { setVisible(true); observer.disconnect(); }
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (!visible) return;
    let active = true;
    api.automaticPipeline(studyId, stage).then(value => {
      if (!active) return;
      const row = value.stages.find(item => item.stage === stage);
      if (row?.run_id !== runId) {
        setError('结果已更新，请刷新页面。');
      } else {
        setResult(row);
      }
    }).catch(cause => { if (active) setError(errorText(cause)); });
    return () => { active = false; };
  }, [visible, studyId, stage, runId]);
  return <div ref={marker} className="automatic-result-previews">
    {error && <Alert type="warning" showIcon message={error} />}
    {visible && !error && !result && <p role="status" className="small muted">正在读取结果…</p>}
    {result?.preview && <MatrixPreview preview={result.preview} />}
    {result?.result_preview?.map(preview => <ResultPreview key={preview.title_zh} preview={preview} />)}
  </div>;
}

/** 显示数量、原因及入口，运行编号和原件随阶段按需查看。 */
function StageResult({ studyId, stage, primary }: {
  studyId: string; stage: AutomaticPipelineStage; primary: boolean;
}) {
  const moduleId = stage.module_id ?? stage.stage;
  const counts = Object.entries(stage.counts ?? {});
  const Heading = primary ? 'h3' : 'h4';
  const archived = stage.reason_zh === '已归档' || stage.reason_zh === '等待后台执行';
  return <div className={primary ? 'automatic-stage' : 'automatic-stage automatic-substage'} data-stage={stage.stage}>
    <div className="automatic-stage-head">
      <Heading>{stage.stage === 'A06' ? 'A06 分子对接' : `${primary ? `${stage.stage} ` : ''}${stageLabel(stage)}`}</Heading>
      <span className="small muted">{stage.state_label_zh ?? stageStates[stage.state] ?? stage.state}</span>
    </div>
    {stage.reason_zh && !archived && <p>{stage.reason_zh}</p>}
    {counts.length > 0 && <dl className="automatic-stage-counts">
      {counts.map(([label, count]) => <div key={label}><dt>{countNames[label] ?? label}</dt><dd>{count}</dd></div>)}
    </dl>}
    {stage.run_id && previewStates.has(stage.state) && hasPreview(stage.stage) &&
      <ReadStagePreview key={`${studyId}:${stage.exploratory_id ?? stage.run_id}`} studyId={studyId} stage={stage.stage} runId={stage.run_id} />}
    {stage.run_id && !stage.exploratory_id && resultModules.has(moduleId) && <div>
      <a href={hrefFor({ page: 'study', studyId, moduleId, runId: stage.run_id })}>
        {stage.stage === 'A06' ? (moduleId === 'A06_PREP' ? '查看准备结果和缺项' : '查看完整矩阵')
          : ['A03', 'A04', 'A05'].includes(stage.stage) ? '查看完整图表' : '查看本次结果'}
      </a>
    </div>}
    {!!stage.downloads?.length && <div className="automatic-stage-head">
      {stage.downloads.map(file => <a key={file.url} href={apiUrl(file.url)}>{file.label_zh}</a>)}
    </div>}
    {stage.heatmap_url && <img src={apiUrl(stage.heatmap_url)} alt="本批探索补算后的完整 A06 热图"
      loading="lazy" style={{maxWidth:'100%',height:'auto',display:'block'}} />}
    {!!stage.evidence?.length && <details>
      <summary>核验记录</summary>
      <ul>{stage.evidence.map((item, index) => <li key={index}>
        {item.url ? <a href={apiUrl(item.url)}>{item.label_zh}</a> : item.label_zh}
        {(item.text_zh || item.text) && <> · {item.text_zh ?? item.text}</>}
      </li>)}</ul>
    </details>}
  </div>;
}

/** 主入口仅读轻量进度。开始分析由用户点击触发，后续操作由后台接续。 */
export default function AutomaticPipelinePage({ studyId }: { studyId: string }) {
  const { refreshTick, bumpRefresh, trackTasks, openTasks } = useApp();
  const [info, setInfo] = useState<AutomaticPipelineInfo | null>(null);
  const [readError, setReadError] = useState('');
  const [startError, setStartError] = useState('');
  const [legacy, setLegacy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [reload, setReload] = useState(0);
  const startLock = useRef(false);
  const running = useRef(false);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;

    /** 请求完成后再安排下一次读取，切走页面时暂停轮询。 */
    async function read() {
      if (document.visibilityState !== 'hidden') {
        try {
          const value = await api.automaticPipeline(studyId);
          if (!active) return;
          running.current = value.state === 'running';
          setLegacy(!value.supported);
          setInfo(value);
          setReadError('');
        } catch (error) {
          if (!active) return;
          if (error instanceof ApiError && error.status === 404) {
            setLegacy(true);
            return;
          }
          setReadError(errorText(error));
        }
      }
      if (active && running.current) timer = window.setTimeout(() => { void read(); }, 4000);
    }

    void read();
    return () => { active = false; window.clearTimeout(timer); };
  }, [studyId, refreshTick, reload]);

  /** 提交时绑定当前版本，失败或版本变化后先读取服务器实际状态。 */
  async function start() {
    const hash = info?.expected_input_hash;
    if (!info?.can_start || !hash || readError || startLock.current) return;
    startLock.current = true;
    setStarting(true);
    setStartError('');
    try {
      const result = await api.startAutomaticPipeline(studyId, hash);
      trackTasks([result.task]);
      if (result.task.state === 'running' || result.task.state === 'queued') {
        running.current = true;
        setInfo(old => old && ({
          ...old, state: 'running', can_start: false, task_id: result.task.task_id,
          message_zh: result.message_zh,
        }));
      } else if (result.task.state === 'failed') {
        setStartError(result.task.error_zh ?? result.message_zh);
      }
    } catch (error) {
      setStartError(errorText(error));
    } finally {
      bumpRefresh();
      startLock.current = false;
      setStarting(false);
    }
  }

  if (legacy) return <Suspense fallback={<Skeleton active />}><SystemPipelinePage studyId={studyId} /></Suspense>;

  const status = info ? pipelineStates[info.state] : null;
  const statusColors = stateStyle(status?.tone);
  const activeStages = info?.stages.filter(stage => stage.state === 'running').map(stageLabel) ?? [];
  const stages = new Map(info?.stages.map(stage => [stage.stage, stage]));
  return <main className="stack" style={{ maxWidth: 960, margin: '24px auto', padding: '0 16px', overflowWrap: 'anywhere' }}>
    <section className="card stack">
      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', gap: 12 }}>
        <h1 style={{ margin: 0, fontSize: 24 }}>{info?.study_label_zh || '自动分析'}</h1>
        <div className="automatic-stage-head">
          <Button href={hrefFor({ page: 'study', studyId, moduleId: 'A00' })}>研究登记</Button>
          <Button onClick={() => openTasks(info?.task_id ?? undefined)}>后台任务</Button>
        </div>
      </div>
      {status && <div className="stack" role="status">
        <div><span className="pill" style={{ background: statusColors.bg, color: statusColors.fg }}>{status.label}</span></div>
        {info?.state === 'running' && activeStages.length > 0 && <strong>正在运行 · {activeStages.join('、')}</strong>}
        {info?.message_zh && <p style={{ margin: 0 }}>{info.message_zh}</p>}
      </div>}
      {!info && !readError && <Skeleton active title={false} paragraph={{ rows: 2 }} />}
      {readError && <Alert type="error" showIcon message={readError}
        action={<Button onClick={() => setReload(value => value + 1)}>刷新状态</Button>} />}
      {startError && <Alert type="error" showIcon message={startError} />}
      {!!info?.blockers?.length && <ul style={{ margin: 0, paddingInlineStart: 22 }}>
        {info.blockers.map((reason, index) => <li key={index}>{reason}</li>)}
      </ul>}
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        {info?.can_start && <Button type="primary" loading={starting}
          disabled={!info.expected_input_hash || !!readError} onClick={() => { void start(); }}>
          {info.state === 'partial' ? '补算缺项' : '开始分析'}
        </Button>}
        {!!info?.blockers?.length && <Button href={hrefFor({ page: 'creation-sources', studyId, sourceSection: 'disease' })}>查看研究资料</Button>}
      </div>
    </section>
    {!!info?.downloads?.length && <section className="card stack">
      <h2 style={{ margin: 0, fontSize: 18 }}>{info.state === 'partial' ? '下载部分结果报告' : '下载报告'}</h2>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        {info.downloads.map(file => <Button key={file.url} href={apiUrl(file.url)} title={file.name}>
          {file.label_zh || file.name}
        </Button>)}
      </div>
    </section>}
    {!!stages.size && <section className="stack" aria-labelledby="analysis-results">
      <h2 id="analysis-results" style={{ margin: 0, fontSize: 20 }}>分析结果</h2>
      {stageGroups.map(group => <section className="card automatic-stage-group" key={group[0]}>
        {group.map((key, index) => {
          const stage = stages.get(key);
          return stage && <StageResult key={key} studyId={studyId} stage={stage} primary={index === 0} />;
        })}
      </section>)}
    </section>}
  </main>;
}
