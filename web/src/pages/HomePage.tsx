// 文件用途：首页。显示研究卡片（进度、下一步、待办数、继续按钮）、全局待办、回收站（列表与恢复）。
import { Alert, Button, Empty, Skeleton } from 'antd';
import { lazy, Suspense, useEffect, useState } from 'react';
import { api, errorText } from '../api/client';
import type { GlobalInboxEntry, StudyCard, StudyInfo } from '../api/types';
import { ArchiveAlert, KindTag, ProgressSegs, PurposeTag, StatusPill } from '../components/common';
import { useApp } from '../lib/appContext';
import { fmtDate } from '../lib/format';
import { hrefFor, navigate } from '../lib/route';
import { taskColor } from '../lib/theme';

const ManageStudyModal = lazy(() => import('../components/ManageStudyModal'));

/** 首页 */
export default function HomePage() {
  const app = useApp(); // 全局上下文
  const [openings, setOpenings] = useState<StudyInfo[] | null>(null);
  const [showStatus, setShowStatus] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [cards, setCards] = useState<Record<string,StudyCard>>({});
  const [remaining,setRemaining] = useState(0); // 研究卡片
  const [error, setError] = useState<string | null>(null); // 读取失败说明
  const [inbox, setInbox] = useState<GlobalInboxEntry[]>([]); // 全局待办
  const [showTrash, setShowTrash] = useState(false); // 是否展开回收站
  const [trash, setTrash] = useState<StudyCard[] | null>(null); // 回收站研究
  const [restoring, setRestoring] = useState<StudyCard | null>(null); // 正在恢复的研究

  // 进入首页时清空顶栏研究名
  const { setCrumb } = app; // 设置顶栏研究名的函数
  useEffect(() => setCrumb(null), [setCrumb]);

  // 首先显示已登记的研究入口。
  useEffect(() => {
    let current = true;
    api.studyOpenings().then(({items}) => {
      if (current) { setOpenings(items); setError(null); }
    }).catch((e) => { if (current) setError(errorText(e)); });
    return () => { current = false; };
  }, [app.refreshTick]);

  // 每项研究只取一次完整状态和待办。慢研究核验期间，其他入口可以照常使用。
  useEffect(() => {
    if (!showStatus || !openings) return;
    let current = true;
    setCards({});
    setRemaining(openings.length);
    setStatusError(null);
    setInbox([]);
    const queue = openings.slice();
    async function read() {
      while (current && queue.length) {
        const study = queue.shift()!;
        try {
          const {card,inbox} = await api.studyCard(study.study_id);
          if (!current) return;
          setCards(prev=>({...prev,[study.study_id]:card}));
          setInbox(prev=>prev.concat(inbox));
          app.trackTasks([card.active_task]);
        } catch (e) {
          if (current) setStatusError(prev=>[prev,study.title_zh+' · '+errorText(e)].filter(Boolean).join('；'));
        } finally {
          if (current) setRemaining(n=>n-1);
        }
      }
    }
    for(let i=0;i<Math.min(3,openings.length);i++) void read();
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showStatus, openings]);

  // 展开回收站时读取列表
  useEffect(() => {
    if (!showTrash) return;
    let current = true;
    api.trash().then((r) => { if (current) setTrash(r.items); }).catch((e) => { if (current) setError(errorText(e)); });
    return () => { current = false; };
  }, [showTrash, app.refreshTick]);

  return (
    <div className="home">
      {/* 标题与新建按钮 */}
      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'flex-end', gap: 16 }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 26 }}>我的研究</h1>
          <p className="muted small" style={{ margin: '4px 0 0' }}>一项研究对应一个方剂和一个疾病。点击研究进入工作页。</p>
        </div>
        <div style={{display: 'flex', flexWrap: 'wrap', gap: 10}}>
          <Button size="large" href={hrefFor({page: 'parameters-preview'})}>预览参数（不建档）</Button>
          <Button size="large" type="primary" href={hrefFor({page:'new-plan-study'})}>新建研究（标准/个性化）</Button>
          <Button type="primary" size="large" disabled={!app.session?.capabilities.create_study} onClick={app.openNewStudy}>新建研究（旧入口）</Button>
        </div>
      </div>
      <div className="small muted" style={{ marginTop: -12 }}>每项研究的资料、结果、复核记录和报告分别保存。</div>

      {error && <Alert type="error" showIcon message={error} />}

      {/* 全局待办 */}
      {showStatus && inbox.length > 0 && (
        <section className="card" aria-label="待你处理" style={{ borderColor: '#E9B872' }}>
          <h2 style={{ margin: '0 0 10px', fontSize: 16 }}>待你处理（{inbox.length}）</h2>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {inbox.map((e) => (
              <a
                key={e.study_id + e.module_id}
                href={hrefFor({ page: 'study', studyId: e.study_id, moduleId: e.module_id, focus: 'action' })}
                style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '4px 12px', color: '#17212B', textDecoration: 'none', padding: '6px 0', borderBottom: '1px solid #ECEFF1' }}
              >
                <StatusPill code={e.code} label={e.label_zh} />
                <span style={{ flex: 1, minWidth: 200 }}>{e.text_zh}</span>
                <span className="small muted">{e.study_title_zh}</span>
              </a>
            ))}
          </div>
        </section>
      )}

      {/* 研究卡片 */}
      {!!openings?.length && <Button style={{ alignSelf: 'flex-start' }} aria-expanded={showStatus}
        onClick={() => setShowStatus((open) => !open)}>{showStatus ? '收起详细状态' : '核验研究状态与待办'}</Button>}
      {showStatus && statusError && <Alert type="error" showIcon message={statusError} />}
      {showStatus && remaining>0 && <p role="status">还有 {remaining} 项研究正在核验…</p>}
      {openings === null ? (!error && <Skeleton active />) : openings.length === 0 ? <Empty description="还没有研究。点上方按钮新建。" /> :
          openings.map((study) => showStatus && cards[study.study_id]
            ? <StudyCardView key={study.study_id} card={cards[study.study_id]} />
            : <article className="card study-card" key={study.study_id}>
            <h2 style={{margin:0,fontSize:19}}>{study.title_zh} <KindTag kind={study.kind} /></h2>
            {study.has_analysis_plan && app.session?.capabilities.system_pipeline
              ? <Button type="primary" href={hrefFor({ page: 'system-pipeline', studyId: study.study_id })}>打开计算工作台</Button>
              : <Button type="primary" href={hrefFor({ page: 'study', studyId: study.study_id })}>打开研究</Button>}
          </article>)}

      {/* 回收站入口与列表 */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <Button type="link" style={{ alignSelf: 'flex-start', padding: 0 }} onClick={() => setShowTrash(!showTrash)}>
          {showTrash ? '收起回收站' : `查看回收站${trash ? `（${trash.length}）` : ''}`}
        </Button>
        {showTrash && (
          <div style={{ background: '#FFFFFF', border: '1px dashed #A9B5BF', borderRadius: 12, padding: '14px 20px', display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div className="small muted">回收站里的研究只读、可恢复，资料全部保留；暂不提供永久删除。</div>
            {trash === null ? (
              <Skeleton active paragraph={{ rows: 1 }} />
            ) : trash.length === 0 ? (
              <div className="small">回收站是空的。</div>
            ) : (
              trash.map((c) => (
                <div key={c.study.study_id} style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <span style={{ minWidth: 0 }}>
                    {/* 研究名与编号 */}
                    <a href={hrefFor({ page: 'study', studyId: c.study.study_id })}>{c.study.title_zh}</a>{' '}
                    <span className="mono tiny muted">{c.study.study_id}</span>
                  </span>
                  <Button size="small" onClick={() => setRestoring(c)}>恢复…</Button>
                </div>
              ))
            )}
          </div>
        )}
      </div>

      {/* 恢复对话框 */}
      {restoring && (
        <Suspense fallback={null}>
        <ManageStudyModal
          open={!!restoring}
          mode="restore"
          studyId={restoring.study.study_id}
          title={restoring.study.title_zh}
          onClose={() => setRestoring(null)}
          onDone={app.bumpRefresh}
        />
        </Suspense>
      )}
    </div>
  );
}

/** 单张研究卡片 */
function StudyCardView({ card }: { card: StudyCard }) {
  const { session } = useApp();
  const s = card.study; // 研究信息
  const mesh = s.disease.mesh_ui ? `MeSH ${s.disease.mesh_ui}${s.disease.mesh_term ? `（${s.disease.mesh_term}）` : ''}` : ''; // MeSH 显示
  const meta = [s.herbs_zh.join('、'), mesh, s.updated_at ? `更新于 ${fmtDate(s.updated_at)}` : ''].filter(Boolean).join(' · '); // 副标题
  const next = card.next_step; // 下一步
  const done = next?.code === 'done'; // 是否全部完成
  // 现行分析研究默认进入计算工作台，旧研究继续定位到原下一步。
  const useWorkbench = s.has_analysis_plan && session?.capabilities.system_pipeline;
  const open = () => navigate(useWorkbench ? { page: 'system-pipeline', studyId: s.study_id } :
    { page: 'study', studyId: s.study_id, moduleId: next?.module_id || undefined });
  const t = card.active_task; // 活动任务
  return (
    <article className="card study-card">
      <div className="left">
        {/* 标题与标签 */}
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
          <h2 style={{ margin: 0, fontSize: 19 }}>{s.title_zh}</h2>
          <PurposeTag purpose={card.purpose} />
          <KindTag kind={s.kind} />
        </div>
        <div className="small muted">{meta}</div>
        <div className="small muted" style={{ overflowWrap: 'anywhere' }}>项目编号：<span className="mono">{s.study_id}</span></div>
        {/* 归档未就绪时显示原因 */}
        {!card.archive_ok && <ArchiveAlert error={card.archive_error_zh} compact />}
        {/* 进度分段条 */}
        <ProgressSegs segments={card.progress.segments} />
        <div className="small muted">{card.progress.scope_confirmed ? <>{card.progress.completed} / {card.progress.total} 关口已完成 · {card.progress.approved}项正式通过 · {card.progress.scope_confirmed}项准备已核查</> : <>{card.progress.approved} / {card.progress.total} 已通过</>}</div>
        {/* 活动任务 */}
        {t && (
          <div className="small">
            <span className="pill" style={{ background: taskColor(t.state).bg, color: taskColor(t.state).fg }}>{t.state_zh}</span>{' '}
            后台任务：{t.kind_zh}
          </div>
        )}
      </div>
      <div className="right">
        {/* 下一步提示 */}
        {next && <span style={{ fontSize: 14, fontWeight: 500, color: done ? '#17633F' : '#7A4100' }}>{next.text_zh}</span>}
        {/* 待办数 */}
        <span className="small muted">待办 {card.todo_count} 项</span>
        <Button type="primary" size="large" onClick={open}>
          {useWorkbench ? '打开计算工作台' : card.todo_count > 0 ? '继续' : '查看研究'}
        </Button>
      </div>
    </article>
  );
}
