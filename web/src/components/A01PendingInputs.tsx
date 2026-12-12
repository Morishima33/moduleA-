// 在 A01 查看本批待核关系，在 A03 追溯已保存的处理决定。
import { Alert, Button, Input, Modal, Space, Table } from 'antd';
import { useState } from 'react';
import { api, errorText } from '../api/client';
import type { A01PendingInputsInfo } from '../api/types';
import { useApp } from '../lib/appContext';

/** 按需读取和显示当前版本，只有明确确认后才登记排除。 */
export default function A01PendingInputs({ studyId, readOnly = false }: { studyId: string; readOnly?: boolean }) {
  const app = useApp();
  const [info, setInfo] = useState<A01PendingInputsInfo>();
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  async function load() {
    setBusy(true); setMessage('');
    try { setInfo(await api.a01PendingInputs(studyId)); setOpen(true); }
    catch (error) { setInfo(undefined); setMessage(errorText(error)); }
    finally { setBusy(false); }
  }
  async function exclude() {
    if (!info || !note.trim()) return;
    setBusy(true);
    try {
      const r = await api.excludeA01Pending(studyId, { expected_a01: info.expected_a01,
        expected_result_sha256: info.expected_result_sha256,
        issue_keys: info.pending.map(row => row.issue_key), note: note.trim(), confirmed: true });
      setOpen(false); setMessage(r.message_zh); setNote(''); app.bumpRefresh();
    } catch (error) { setMessage(errorText(error)); setOpen(false); app.bumpRefresh(); }
    finally { setBusy(false); }
  }
  return <section id="a01-pending-inputs" className="card">
    <Space wrap><Button onClick={load} loading={busy}>{readOnly ? '查看 A01 核验记录' : '查看待核记录'}</Button>
      {message && <Alert showIcon message={message} />}</Space>
    <Modal title="A01 待核与已处理记录" open={open} onCancel={() => setOpen(false)} footer={null} width={860}>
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
        {!readOnly && info.can_exclude && <div className="stack" style={{gap: 8}}>
          <Input aria-label="本批排除依据" value={note} maxLength={2000} onChange={e => setNote(e.target.value)} placeholder="本批全部待核记录不采用的依据" />
          <Button danger disabled={!note.trim()} loading={busy} onClick={() => void exclude()}>确认排除本批 {info.pending.length} 条待核关系</Button>
        </div>}
        {!readOnly && !!info.pending.length && <p className="small muted">官方编号补查和原件见「来源证据」。</p>}
      </>}
    </Modal>
  </section>;
}
