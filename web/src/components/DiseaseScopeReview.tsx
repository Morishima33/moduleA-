// A02前置范围核验：完整清单由后端提供，决定由用户明确选择，不自动判断本病。
import { Alert, Button, Checkbox, Input, Select, Space, Table, Typography } from 'antd';
import { useEffect, useState } from 'react';
import { api, errorText } from '../api/client';
import type { A02ScopeAdviceRow, DiseaseScopeInfo } from '../api/types';
import { useApp } from '../lib/appContext';

/** 默认展开核验表；翻页不丢决定，提交完整清单并绑定当前版本。 */
export default function DiseaseScopeReview({ studyId, info, onDirtyChange, pendingOnly = false, suggestions, requireAll = false }: {
  studyId: string; info: DiseaseScopeInfo; onDirtyChange?: (dirty: boolean) => void; pendingOnly?: boolean;
  suggestions?: A02ScopeAdviceRow[]; requireAll?: boolean;
}) {
  const app = useApp();
  const [decisions, setDecisions] = useState<Record<string, string>>(() => Object.fromEntries(info.items.map(r => [r.scope_id, r.scope])));
  const [bulk, setBulk] = useState<string>();
  const [query, setQuery] = useState('');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [reviewer, setReviewer] = useState('');
  const [note, setNote] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const options = info.choices.map(c => ({ value: c.value, label: c.label_zh, disabled: requireAll && c.value === 'pending' }));
  const disabled = !info.enabled || busy;
  const items = pendingOnly ? info.items.filter(row => row.scope === 'pending') : info.items;
  const remaining = requireAll ? items.filter(row => decisions[row.scope_id] === 'pending').length : 0;
  const adviceById = new Map(suggestions?.map(row => [row.scope_id, row]));
  const dirty = info.items.some(row => decisions[row.scope_id] !== row.scope);
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);

  async function submit() {
    setBusy(true); setNotice(null);
    try {
      const r = await api.reviewDiseaseScope(studyId, { expected_a00: info.expected_a00, expected_run: info.expected_run, expected_staging: info.expected_staging,
        decisions: info.items.map(row => ({ scope_id: row.scope_id, scope: decisions[row.scope_id] })), reviewer, note, confirmed });
      setNotice(r.message_zh); app.trackTasks([r.task]); app.openTasks(r.task.task_id); app.bumpRefresh();
    } catch (e) { setNotice(errorText(e)); app.bumpRefresh(); }
    finally { setBusy(false); }
  }

  return <section className="card" id="disease-scope-review" style={{ border: '2px solid #D28A19', padding: 20 }}>
    <h2 style={{ marginTop: 0 }}>{pendingOnly ? '确认疾病范围待核条目' : '第 2 步：确认疾病范围'}</h2>
    <p>{pendingOnly ? `剩余 ${items.length} 组。按原始病名和来源证据判断是否属于本研究疾病。` : '每行是一组疾病资料，可能含多条原始记录。只纳入本病直接条目；排除亚型和范围外条目；待核条目须继续处理。'}</p>
    {!pendingOnly && info.saved_counts && <p className="small muted">已保存的范围：{info.saved_counts.map(row => `${row.label_zh} ${row.count}组`).join('；')}。表内修改后需点击下方保存。</p>}
    {dirty && <Alert type="warning" showIcon message="范围有未保存的修改，请先保存本批范围决定，再核查基因身份。" style={{marginBottom: 12}} />}
    {!info.enabled && <Alert showIcon type="info" message={info.disabled_reason_zh} />}
    <Space wrap style={{ marginBottom: 12 }}>
      {!pendingOnly && <Button disabled={disabled || !info.items.some(row => decisions[row.scope_id] === 'pending')} onClick={() => {
        setDecisions(old => Object.fromEntries(info.items.map(row => [row.scope_id, old[row.scope_id] === 'pending' ? 'outside' : old[row.scope_id]])));
        setConfirmed(false);
      }}>只排除待核条目</Button>}
      <Button disabled={disabled || selectedIds.length === items.length} onClick={() => setSelectedIds(items.map(row => row.scope_id))}>全选（含其他页）</Button>
      <Button disabled={disabled || !selectedIds.length} onClick={() => setSelectedIds([])}>取消选择</Button>
      <span role="status">已选 {selectedIds.length} 项</span>
      <Select aria-label="统一范围选择" placeholder="选择统一处理方式" value={bulk} options={options} onChange={setBulk} disabled={disabled} style={{ minWidth: 200 }} />
      <Button disabled={disabled || !bulk || !selectedIds.length} onClick={() => {
        setDecisions(old => Object.fromEntries(info.items.map(row => [row.scope_id, !selectedIds.includes(row.scope_id) || (bulk === 'direct' && !row.direct_allowed) ? old[row.scope_id] : bulk!])));
        setConfirmed(false);
      }}>应用到已选条目</Button>
      <span className="small muted">{pendingOnly ? '全选涵盖全部待核条目。' : '全选覆盖完整清单，不受搜索或分页影响。选择本身不改变范围；来源身份不符的条目不会设为本病。'}</span>
    </Space>
    {!pendingOnly && <p className="small muted">“仅排除待核验条目”只修改待核验行的本地草稿，保留已确认的本病条目；填写依据并保存后才生效。</p>}
    <Input aria-label="查找范围条目" allowClear placeholder="按来源、疾病名称或编号查找" value={query} onChange={e => setQuery(e.target.value)} style={{ marginBottom: 12 }} />
    <Table rowKey="scope_id" size="small" rowSelection={{ selectedRowKeys: selectedIds, preserveSelectedRowKeys: true, onChange: keys => setSelectedIds(keys.map(String)), getCheckboxProps: () => ({ disabled }), columnTitle: '选择', columnWidth: 50 }} dataSource={items.filter(row => [row.database, row.disease_term, row.disease_id].some(value => value.toLowerCase().includes(query.trim().toLowerCase())))} scroll={{ x: suggestions ? 990 : 770 }} pagination={{ defaultPageSize: 10, showSizeChanger: true }} columns={[
      { title: '来源与原文件', key: 'source', width: 125, render: (_, row) => <><strong>{row.database}</strong><br /><a href={row.source_url}>查看原文件</a><Typography.Text type="secondary" ellipsis={{ tooltip: row.source_name }} style={{ fontSize: 12, maxWidth: 109, display: 'block' }}>{row.source_name}</Typography.Text></> },
      { title: '原始疾病条目与身份提示', key: 'disease', render: (_, row) => {
        const omimNumber = row.database === 'OMIM' ? /^(?:OMIM\s*:?\s*)?(\d{6})$/i.exec(row.disease_id)?.[1] : undefined;
        return <><div>{row.disease_term || '原文件未提供疾病名称'}</div><div className="small muted">{omimNumber ? <a href={`https://omim.org/entry/${omimNumber}`} target="_blank" rel="noreferrer">OMIM {omimNumber}</a> : row.disease_id}</div>{row.identity_warning && <Alert type={row.direct_allowed ? 'info' : 'error'} showIcon message={row.identity_warning} style={{ marginTop: 6 }} />}</>;
      } },
      { title: '候选记录数', dataIndex: 'records', width: 95 },
      ...(suggestions ? [{ title: '核验建议与依据', key: 'advice', width: 245,
        render: (_: unknown, row: DiseaseScopeInfo['items'][number]) => {
          const advice = adviceById.get(row.scope_id);
          return advice ? <><strong>{advice.label_zh}</strong><div>{advice.reason_zh}</div>
            {advice.source_url && <a href={advice.source_url}>查看来源</a>}</>
            : <span className="muted">此条暂无模型建议，请核对原始来源。</span>;
        } }] : []),
      { title: '我的范围决定', key: 'scope', width: 170, render: (_, row) => <Select aria-label={row.database + ' ' + (row.disease_id || row.scope_id) + ' 范围决定'} value={decisions[row.scope_id]} disabled={disabled} options={options.map(c => ({ ...c, disabled: c.disabled || (c.value === 'direct' && !row.direct_allowed) }))} style={{ width: '100%' }} onChange={value => { setDecisions(old => ({ ...old, [row.scope_id]: value })); setConfirmed(false); }} /> },
    ]} />
    <label>本批核验人<Input aria-label="范围核验人" value={reviewer} maxLength={200} onChange={e => { setReviewer(e.target.value); setConfirmed(false); }} disabled={disabled} /></label>
    <label>范围核验依据<Input.TextArea aria-label="范围核验依据" value={note} rows={3} maxLength={4000} placeholder="说明本批判断依据；特殊条目请注明名称或编号。" onChange={e => { setNote(e.target.value); setConfirmed(false); }} disabled={disabled} /></label>
    <p><Checkbox checked={confirmed} disabled={disabled} onChange={e => setConfirmed(e.target.checked)}>{pendingOnly ? '确认保存本次范围决定' : '我已核对完整清单及例外，确认保存这些范围决定'}</Checkbox></p>
    {!!remaining && <p role="status">还有 {remaining} 组未选择范围决定。</p>}
    <Button type="primary" loading={busy} disabled={disabled || !!remaining || (pendingOnly && !dirty) || !confirmed || !reviewer.trim() || !note.trim()} onClick={submit}>保存本批范围决定</Button>
    {notice && <Alert showIcon message={notice} style={{ marginTop: 10 }} />}
    {!pendingOnly && <p className="small muted">保存成功后，请到下方“基因身份核查与标准化”生成标准化结果，再进行A02整体复核。</p>}
  </section>;
}
