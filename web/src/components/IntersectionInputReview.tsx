// 文件用途：在生成 A03 前一次核对方剂和疾病两侧输入。
import { Alert, Button, Checkbox, Input, Skeleton, Space, Table } from 'antd';
import { useEffect, useState } from 'react';
import { api, errorText } from '../api/client';
import type { A02ScopeAdvice, A03InputPreview, ModuleView } from '../api/types';
import { useApp } from '../lib/appContext';
import { hrefFor } from '../lib/route';
import A01PendingInputs from './A01PendingInputs';
import DiseaseScopeReview from './DiseaseScopeReview';

/** 读取当前两侧，用户一次明确通过后沿后台入口生成图表。 */
export default function IntersectionInputReview({ studyId, planId, busy, inputViews, blockers, inputPreview }: { inputPreview?: A03InputPreview | null; blockers?: string[]; studyId: string; planId: string; busy: boolean; inputViews?: ModuleView[] }) {
  const app = useApp();
  const [fallbackViews, setViews] = useState<ModuleView[]>([]);
  const views = inputViews ?? fallbackViews;
  const [reviewer, setReviewer] = useState('');
  const [note, setNote] = useState('');
  const [feedback, setFeedback] = useState('');
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [remotePreview, setPreview] = useState<A03InputPreview | null>(null);
  const preview = inputPreview === undefined ? remotePreview : inputPreview;
  const [scopeDirty, setScopeDirty] = useState(false);
  const [accepted, setAccepted] = useState<string[]>([]);
  useEffect(() => {
    let current = true;
    if (!inputViews) Promise.all(['A01', 'A02'].map(id => api.module(studyId, id)))
      .then(items => { if (current) setViews(items); })
      .catch(error => { if (current) { setFailed(true); setFeedback(errorText(error)); } })
      .finally(() => { if (current) setLoaded(true); });
    if (inputPreview === undefined) api.a03InputPreview(studyId).then(result => {
      if (current) setPreview(previous => previous?.token === result.preview?.token ? previous : result.preview);
    }).catch(error => {
      if (current) { setFailed(true); setFeedback(errorText(error)); }
    });
    return () => { current = false; };
  }, [studyId, app.refreshTick, inputViews, inputPreview]);
  useEffect(() => setAccepted([]), [preview?.token]);
  const allApproved = views.length === 2 && views.every(item => item.review.already_approved);
  const ready = views.length === 2 && views.every(item => item.review.already_approved ||
    (item.review.can_review && item.review.allowed_decisions.includes('approved')));
  const required = (['A01', 'A02'] as const).filter(module => preview?.issues[module].length);
  const testPreview = preview?.purpose === 'workflow_test' ? preview : null;
  const formulaRun = views.find(view => view.module.module_id === 'A01')?.run?.run_id;
  const diseaseView = views.find(view => view.module.module_id === 'A02');
  const diseaseRun = diseaseView?.run?.run_id;
  const diseaseScope = diseaseView?.disease_scope;
  const pendingScope = diseaseScope?.items.some(row => row.scope === 'pending') ? diseaseScope : undefined;
  const { advice, error: adviceError } = useDiseaseScopeAdvice(studyId, pendingScope ? diseaseRun : undefined);
  const autoRunning = advice?.auto_state === 'running';
  const scopeLoading = !!pendingScope && !advice && !adviceError;
  const autoExcludedIds = new Set(advice?.suggestions.filter(row => row.auto_exclude).map(row => row.scope_id));
  const scopeRefreshing = advice?.auto_state === 'complete' &&
    !!pendingScope?.items.some(row => row.scope === 'pending' && autoExcludedIds.has(row.scope_id));
  const requireScopeDecision = (advice?.auto_state === 'complete' || advice?.auto_state === 'failed') && !!pendingScope;
  const canConfirm = !scopeDirty && !autoRunning && !scopeLoading && !scopeRefreshing && !requireScopeDecision &&
    (testPreview ? required.every(module => accepted.includes(module)) : ready);

  async function submit() {
    if (!canConfirm || allApproved || busy || saving || !reviewer.trim() || !note.trim()) return;
    setSaving(true); setFailed(false); setFeedback('');
    try {
      const entries = Object.fromEntries(views.map(view => [view.module.module_id, {
        run_id: view.review.run_id || '', expected_review_id: view.review.expected_review_id,
        action: view.review.already_approved ? 'preserve' as const : 'decide' as const,
        decision: view.review.already_approved ? '' as const : 'approved' as const,
        note: note.trim(),
      }]));
      const result = testPreview
        ? await api.confirmA03Input(studyId, { token: testPreview.token, reviewer: reviewer.trim(), note: note.trim(), omit: required, confirmed: true })
        : await api.batchReview(studyId, { reviewer: reviewer.trim(), entries, continue_to_a03: true, expected_plan_id: planId });
      setFeedback(result.message_zh);
      if (result.task) { app.trackTasks([result.task]); app.openTasks(result.task.task_id); }
      app.bumpRefresh();
    } catch (error) {
      setFailed(true); setFeedback(errorText(error));
    } finally { setSaving(false); }
  }

  if (allApproved && !pendingScope && !autoRunning && !feedback) return <section id="intersection-input-review" className="card">
    <h2>两侧输入已通过</h2>
    <p>{busy ? '后台正在处理，请查看任务进度。' : blockers?.join('；') || '请到计算工作台查看交集任务。'}</p>
    {busy ? <Button onClick={() => app.openTasks()}>查看任务进度</Button> :
      <Button href={hrefFor({page:'system-pipeline', studyId})}>打开计算工作台</Button>}
  </section>;
  return <section id="intersection-input-review" className="card stack" aria-label="A03 交集输入复核">
    <h2 style={{ margin: 0 }}>核对交集输入</h2>
    <p style={{ margin: 0 }}>一次核对两侧资料。已有通过决定会沿用。</p>
    {!inputViews && !loaded && <Skeleton active paragraph={{ rows: 2 }} />}
    {!testPreview && views.map(view => <div key={view.module.module_id}>
      <strong>{view.module.module_id} · {view.state.label_zh}</strong>
      {view.kpis.length > 0 && <div className="small muted">
        {view.kpis.slice(0, 4).map(item => `${item.label_zh} ${item.text}`).join(' · ')}
      </div>}
      {view.normalization?.preview?.modules.filter(item => item.module === view.module.module_id).map(item =>
        <p key={item.module} style={{margin:'4px 0'}}>身份预览 · 可匹配基因 {String(item.summary['标准化基因数'] ?? '未提供')} 个，待处理身份 {String(item.summary['身份问题组数'] ?? '未提供')} 组</p>)}
      {view.normalization?.requires_a01_approval && <p style={{margin:'4px 0'}}>生成疾病结果前，请先复核 A01。</p>}
      <div>{view.review.blockers?.map(item => item.title_zh).join('、') || view.state.reason_zh}</div>
      <Button size="small" href={hrefFor({ page: 'study', studyId, moduleId: view.module.module_id, focus: 'action' })}>{view.review.already_approved ? '查看' : view.review.allowed_decisions.includes('approved') && view.review.can_review ? '复核' : '处理'} {view.module.module_id} · {view.module.title_zh}</Button>
    </div>)}
    {formulaRun && <details>
      <summary>A01 待核与已处理记录</summary>
      <A01PendingInputs key={`${formulaRun}:${app.refreshTick}`} studyId={studyId} readOnly />
    </details>}
    {autoRunning && <Alert showIcon type="info" message={`A02 正在核验疾病范围，已核验 ${advice.auto_reviewed_count ?? 0} 组。完成后可在这里一次确认剩余条目。`} />}
    {pendingScope && advice?.auto_state === 'failed' && <Alert showIcon type="warning" message={advice.message_zh} />}
    {(scopeLoading || scopeRefreshing) && <Alert showIcon type="info" message="正在读取当前疾病范围与核验依据。" />}
    {adviceError && pendingScope && <Alert showIcon type="warning" message={adviceError} />}
    {pendingScope && !autoRunning && !scopeLoading && !scopeRefreshing &&
      <DiseaseScopeReview key={`${pendingScope.expected_run}:${pendingScope.expected_staging}`} studyId={studyId}
        info={pendingScope} pendingOnly onDirtyChange={setScopeDirty} suggestions={advice?.state === 'not_configured' ? undefined : advice?.suggestions}
        requireAll={requireScopeDecision} />}
    {scopeDirty && <Alert type="warning" message="请先保存修改的疾病范围，再核对交集。" />}
    {preview && <>
      <p style={{ margin: 0 }}>已核实方剂靶点 {preview.available_targets.A01} 个、疾病靶点 {preview.available_targets.A02} 个。待核条目和证据见下方。</p>
      {required.map(module => <div key={module}>
        <details>
          <summary>{module} · {preview.issues[module].length} {module === 'A01' ? '条记录待核' : '组身份待核'}</summary>
          <EvidenceTable rows={preview.issues[module]} />
        </details>
        {preview.purpose === 'workflow_test' && <Checkbox
          checked={accepted.includes(module)} disabled={busy || saving}
          onChange={event => setAccepted(old => event.target.checked ? [...old, module] : old.filter(item => item !== module))}>
          仅本次流程测试暂不采用 {module} 清单中的 {preview.issues[module].length} {module === 'A01' ? '条记录' : '组条目'}。保留原件和证据。
        </Checkbox>}
      </div>)}
      {!pendingScope && !!preview.issues.scope.length && <details>
        <summary>A02 · {preview.issues.scope.length} 组疾病条目范围待核，本次暂缓纳入</summary>
        <EvidenceTable rows={preview.issues.scope} scope />
      </details>}
      {preview.purpose !== 'workflow_test' && <Alert type="warning" message="请在上方对应阶段处理待核记录，再回到这里核对交集。" />}
    </>}
    {(ready || preview?.purpose === 'workflow_test') && !allApproved && <Space direction="vertical" style={{ width: '100%' }}>
      <Input aria-label="核验人" placeholder="填写姓名" value={reviewer} onChange={event => setReviewer(event.target.value)} maxLength={60} />
      <Input.TextArea aria-label="核验依据" placeholder="说明本次核验依据" value={note} onChange={event => setNote(event.target.value)} maxLength={2000} />
      <Button type="primary" loading={saving} disabled={busy || !canConfirm || !reviewer.trim() || !note.trim()} onClick={() => void submit()}>
        {testPreview ? '确认并生成交集图表' : '通过两侧输入并生成交集图表'}
      </Button>
    </Space>}
    {busy && <p className="small muted">后台任务完成后可提交。</p>}
    {feedback && <Alert type={failed ? 'error' : 'info'} showIcon message={feedback} action={failed && <Button onClick={app.bumpRefresh}>重新读取</Button>} />}
  </section>;
}

/** 读取当前批次，仅在后台核验仍运行时轮询。 */
export function useDiseaseScopeAdvice(studyId: string, runId?: string) {
  const { bumpRefresh, refreshTick, trackTasks, openTasks } = useApp();
  const [result, setResult] = useState<{ key: string; advice?: A02ScopeAdvice; error: string }>();
  const [loading, setLoading] = useState(false);
  const key = `${studyId}:${runId}`;
  const advice = result?.key === key ? result.advice : undefined;
  const error = result?.key === key ? result.error : '';
  useEffect(() => {
    if (!runId) return;
    let active = true;
    let timer: number | undefined;
    let running = false;
    async function refresh() {
      try {
        const value = await api.a02ScopeAdvice(studyId);
        if (!active) return;
        setResult({ key, advice: value, error: '' });
        if (value.auto_state === 'running') {
          running = true;
          timer = window.setTimeout(refresh, 2500);
        } else if (running) {
          bumpRefresh();
        }
      } catch (reason) {
        if (!active) return;
        setResult(old => ({ key, advice: old?.key === key ? old.advice : undefined, error: errorText(reason) }));
        if (running) timer = window.setTimeout(refresh, 2500);
      }
    }
    void refresh();
    return () => { active = false; window.clearTimeout(timer); };
  }, [studyId, runId, key, refreshTick, bumpRefresh]);

  /** 为已有待核条目登记后台任务。 */
  async function requestBatch() {
    if (!advice?.expected_input_hash || loading || advice.auto_state === 'running' || advice.auto_state === 'complete') return;
    setLoading(true);
    try {
      const result = await api.requestA02ScopeBatch(studyId, advice.expected_input_hash);
      trackTasks([result.task]);
      openTasks(result.task.task_id);
      setResult({ key, advice: { ...advice, auto_state: 'running', message_zh: result.message_zh }, error: '' });
      bumpRefresh();
    } catch (reason) {
      setResult({ key, advice, error: errorText(reason) });
    } finally { setLoading(false); }
  }

  return { advice, loading, error, requestBatch };
}

/** 展示 A02 核验进度、自动排除结果及人工复核入口。 */
export function DiseaseScopeAdvice({ studyId, busy, model }: {
  studyId: string; busy: boolean; model: ReturnType<typeof useDiseaseScopeAdvice>;
}) {
  const { advice, loading, error, requestBatch } = model;
  if (!advice) return error ? <Alert showIcon type="warning" message={error} /> : <Skeleton active paragraph={{ rows: 1 }} />;
  const automatic = advice.auto_state && advice.auto_state !== 'idle';
  const status = advice.auto_state === 'running' ? '后台正在分批核验'
    : advice.auto_state === 'complete' ? '后台核验完成' : '后台核验未完成';
  return <div className="stack" style={{ marginTop: 8 }}>
    <Alert showIcon type={advice.state === 'fallback' || advice.auto_state === 'failed' ? 'warning' : 'info'} message={advice.message_zh} />
    {error && <Alert showIcon type="warning" message={error} />}
    {advice.state === 'not_configured' && <span className="small">在本机运行 configure_a02_ai.cmd 配置模型和密钥，再运行 restart_v2.cmd。此功能仅辅助判断疾病范围。</span>}
    {!!advice.rule_verified_count && <span>本批现有规则已精确匹配 {advice.rule_verified_count} 组本病条目。</span>}
    {automatic ? <p role="status">{status}。已核验 {advice.auto_reviewed_count ?? 0} 组，已自动排除 {advice.auto_excluded_count ?? 0} 组，当前待人工确认 {advice.pending_count} 组。</p>
      : !!advice.pending_count && <span>待核 {advice.pending_count} 组。</span>}
    {!!advice.pending_count && (advice.auto_state === 'complete' || advice.auto_state === 'failed') &&
      <Button href={hrefFor({ page: 'study', studyId, moduleId: 'A03', focus:'action' })}>前往 A03 确认疾病范围</Button>}
    {!!advice.pending_count && advice.expected_input_hash && advice.state !== 'not_configured' &&
      (advice.auto_state === 'idle' || advice.auto_state === 'failed') &&
      <Button disabled={busy} loading={loading} onClick={() => void requestBatch()}>
        {advice.auto_state === 'failed' ? '重试后台范围核验' : '启动后台范围核验'}
      </Button>}
    {!!advice.suggestions.length && <details>
      <summary>查看疾病范围核验依据（{advice.suggestions.length} 组）</summary>
      <Table size="small" rowKey="scope_id" dataSource={advice.suggestions}
      pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 590 }} columns={[
        { title: '来源疾病条目', render: (_, row) => <>{[row.database, row.disease_term, row.disease_id].filter(Boolean).join(' · ')}
          {row.source_url && <><br /><a href={row.source_url}>查看原件</a></>}</> },
        { title: '核验结果', render: (_, row) => row.auto_exclude ? '已自动排除' : row.label_zh },
        { title: '核验依据', dataIndex: 'reason_zh' },
      ]} />
    </details>}
  </div>;
}

const reasons: Record<string, string> = {
  identity_verified_no_hgnc: '已有身份依据，缺 HGNC 对应',
  non_gene_object: '非单个基因',
  unmapped: '尚无可用映射',
  ambiguous_or_conflicting: '存在多候选或身份冲突',
};

function EvidenceTable({rows, scope = false}: {rows: A03InputPreview['issues']['A01']; scope?: boolean}) {
  const parts = (...values: (string | number | undefined)[]) => values.filter(Boolean).join(' · ') || '—';
  return <Table size="small" rowKey={(row, index) => String(row.issue_key || row.issue_id || row.scope_id || index)}
    dataSource={rows} pagination={{pageSize: 10, showSizeChanger: false}} scroll={{x: 670}} columns={[
      {title: '原始条目', render: (_, row) => scope ? parts(row.database, row.disease_term, row.disease_id)
        : parts(row.database, row.raw_symbol, row.raw_id || row.raw_target_id, row.raw_compound_id, row.herb)},
      {title: '原因', render: (_, row) => parts(row.reason_zh || row.reason ||
        reasons[String(row.status || row.identity_status)] || row.status || row.identity_status)},
      {title: '证据定位', render: (_, row) => parts(row.source_ref, row.source_line, row.candidate_ids,
        row.ncbi_gene_id && 'NCBI ' + row.ncbi_gene_id, row.target_name || row.disease_id)},
    ]} />;
}
