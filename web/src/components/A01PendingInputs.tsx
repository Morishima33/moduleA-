// 在 A01 查看本批待核关系，在 A03 追溯已保存的处理决定。
import { Alert, App, Button, Input, Modal, Space, Table } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { api, errorText } from '../api/client';
import type { A01PendingInputsInfo, Task } from '../api/types';
import { useApp } from '../lib/appContext';

/** 按需读取和显示当前版本，只有明确确认后才登记排除。 */
export default function A01PendingInputs({ studyId, readOnly = false }: { studyId: string; readOnly?: boolean }) {
  const { bumpRefresh, trackTasks, openTasks } = useApp();
  const { message } = App.useApp();
  const [info, setInfo] = useState<A01PendingInputsInfo>();
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [taskId, setTaskId] = useState<string>();

  /** 任务真正发表后再清除依据，失败则在原表单内显示原因。 */
  const finish = useCallback((task: Task) => {
    setTaskId(undefined);
    if (task.state === 'succeeded') {
      setOpen(false);
      setNote('');
      setError('');
      message.success(task.message_zh || '本批排除决定已保存');
      bumpRefresh();
    } else {
      setError(task.error_zh || `排除任务${task.state_zh}，请核对后重新提交。`);
    }
  }, [bumpRefresh, message]);

  useEffect(() => {
    if (!taskId) return;
    let active = true;
    let timer: number | undefined;
    // 串行查询任务进度，不让较早响应覆盖任务的终态。
    async function poll(id: string) {
      try {
        const task = await api.task(id);
        if (!active) return;
        if (task.state !== 'queued' && task.state !== 'running') {
          finish(task);
          return;
        }
        setError('');
      } catch (reason) {
        if (!active) return;
        setError(errorText(reason));
      }
      timer = window.setTimeout(() => void poll(id), 2000);
    }
    void poll(taskId);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [finish, taskId]);

  /** 打开或明确刷新清单，保留当前输入的排除依据。 */
  async function load() {
    setBusy(true); setError('');
    try { setInfo(await api.a01PendingInputs(studyId)); setOpen(true); }
    catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }

  /** 按所核对的运行提交排除任务。 */
  async function exclude() {
    if (!info?.can_exclude || !note.trim() || taskId) return;
    setBusy(true);
    setError('');
    try {
      const r = await api.excludeA01Pending(studyId, { expected_a01: info.expected_a01,
        expected_result_sha256: info.expected_result_sha256,
        issue_keys: info.pending.map(row => row.issue_key), note: note.trim(), confirmed: true });
      if (r.task.state === 'queued' || r.task.state === 'running') {
        setTaskId(r.task.task_id);
        trackTasks([r.task]);
      } else {
        finish(r.task);
      }
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }
  return <section id="a01-pending-inputs" className="card">
    <Space wrap><Button onClick={load} loading={busy}>{readOnly ? '查看 A01 核验记录' : '查看待核记录'}</Button>
      {!open && error && <Alert type="error" showIcon message={error} />}</Space>
    <Modal title="A01 待核与已处理记录" open={open} onCancel={() => setOpen(false)} footer={null} width={860}>
      {error && <Alert type="error" showIcon message={error} action={!taskId &&
        <Button size="small" loading={busy} onClick={() => void load()}>刷新待核记录</Button>} />}
      {taskId && <Alert type="info" showIcon message="后台正在核验并保存本批排除决定" action={
        <Button size="small" onClick={() => openTasks(taskId)}>查看后台任务</Button>} />}
      {info && <>
        <p>待核 {info.pending.length} 条 · 已处理 {info.decisions.length} 条</p>
        <Table size="small" rowKey="issue_key" scroll={{x: 650}} pagination={{defaultPageSize: 10}}
          dataSource={[...info.pending, ...info.decisions]} columns={[
            { title: '来源', render: (_, row) => row.database || 'TCMSP' },
            { title: '药味或成分', render: (_, row) => [row.herb, row.compound_id].filter(Boolean).join(' · ') || '—' },
            { title: '原始记录', render: (_, row) => row.source_ref || (row.source_line ? '第 ' + row.source_line + ' 行' : '—') },
            { title: '核验原因', render: (_, row) => row.reason || row.identity_status || '—' },
            { title: '决定', dataIndex: 'decision' },
          ]} />
        {!readOnly && (info.can_exclude || note) && <div className="stack" style={{gap: 8}}>
          <Input aria-label="本批排除依据" value={note} maxLength={2000} disabled={busy || !!taskId} onChange={e => setNote(e.target.value)} placeholder="本批全部待核记录不采用的依据" />
          <Button danger disabled={!note.trim() || !info.can_exclude} loading={busy || !!taskId} onClick={() => void exclude()}>确认排除本批 {info.pending.length} 条待核关系</Button>
        </div>}
        {!readOnly && !!info.pending.length && <p className="small muted">官方编号补查和原件见「来源证据」。</p>}
      </>}
    </Modal>
  </section>;
}
