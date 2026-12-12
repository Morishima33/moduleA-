// 在 A01 补充靶点，在 A03 查看独立预览和同批图表。
import { Alert, Button, Input, Space, Table } from 'antd';
import { useState } from 'react';
import { api, errorText } from '../api/client';
import { useApp } from '../lib/appContext';

interface Counts {formula: number; disease: number; intersection: number}
interface Target {input: string; target_id: string; symbol: string; in_disease: boolean; already_in_formula: boolean}
interface Pending {input: string; status: string; candidates: string}
export interface SupplementalResult {
  revision_id: string;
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

/** 用户打开后读取当前绑定，历史科学结果继续由原页面提供。 */
export default function SupplementalTargets({studyId, readOnly = false}: {studyId:string; readOnly?: boolean}) {
  const [info, setInfo] = useState<SupplementalInfo>();
  const [text, setText] = useState('');
  const [source, setSource] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const app = useApp();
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
      const latest = await api.prepareSupplementalTargets(studyId, { expected_input_hash: info.expected_input_hash, identifiers, source });
      setInfo({...info, latest}); app.bumpRefresh();
    } catch (error) { setMessage(errorText(error)); setInfo(undefined); }
    finally { setBusy(false); }
  }
  const result = info?.latest;
  return <section className="card stack" style={{gap: 8}} id="supplemental-targets">
    <div><Button loading={busy} onClick={() => void open()}>{info ? '收起补充靶点' : readOnly ? '查看补充靶点的交集预览' : '补充靶点'}</Button></div>
    {message && <Alert showIcon type="error" message={message} />}
    {info && !readOnly && <>
      <p className="small muted">从 Excel 复制基因列，只粘贴基因符号或 HGNC 编号。补充数据单独用于交集预览。</p>
      <Input aria-label="补充靶点来源" value={source} onChange={e => setSource(e.target.value)} placeholder="来源文件及工作表" maxLength={500}/>
      <Input.TextArea aria-label="补充基因清单" value={text} onChange={e => setText(e.target.value)} rows={3} maxLength={23000}/>
      <Button type="primary" loading={busy} disabled={!text.trim() || !source.trim() || !info.available} onClick={() => void run()}>核验并生成 A03 对照预览</Button>
      {!info.available && <p>请先补齐 A00、A01 和 A02。</p>}
    </>}
    {info && readOnly && !result && <p>当前没有与两侧结果对应的补充预览。</p>}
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
    </>}
  </section>;
}
