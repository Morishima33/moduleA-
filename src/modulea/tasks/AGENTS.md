# tasks/ — 后台任务

## 个性化方案 A03、A04 接续

A03 通过后由后台复用有效 A04、A05 和成分名单，缺失时按原方案生成。A04 的身份补查只使用原交集和官方稳定编号，复用参数完全相同的归档响应。只有证据唯一且一致的身份自动采用。已有本批明确暂不采用决定且全部编号均查无结果时才按决定处理，其他问题保留待核。新 A04 保留原置信度与筛选规则，原运行与人工复核记录不覆盖。A04 通过后，后台按绑定方案生成待复核受体名单。

## 2026-11-28 A03 集中核验

新版 A01、A02 并行形成原规则可核实集合。身份待决时，A00 接续计算归档供 A03 核验的精确清单，原模块结果和人工决定保持。集中确认仅对流程测试提供本批暂不采用，绑定 A00、方案、两侧运行、当前原件、同一映射证据及完整清单。用户确认后按原件复算并以既有 A03 入口生成表和图。旧清单、正式研究、来源完整性及人工暂存退回仍阻断。真实数据可在隔离副本验证，生产研究的人工决定由实际使用者提交。

## 2026-11-22 Windows 后台 R 退出

TaskManager 启动 worker 时复用统一子环境校验，只给 Windows 子进程补齐缺失或空白的真实架构信息。直接启动服务也能保护实际 R 子进程。保持父进程环境、固定 R/包与科学脚本，R 非零退出仍失败。

## 2026-11-22 个性化分支并行

`plan_a00_followup` 将新版个性化 A01、A02 分别绑定到当前已通过的 A00 和各自原件，资料就绪即独立计算。独立 A02 使用 `A02.system_normalization.6`，按原五库标准化规则及完整 HGNC 证据执行。现代五库来源的明确接续可为未完成的分支另建独立批次，保留早先串行批次及其结果。旧版 A02 原候选与明确研究例外沿原协议。A03 核对两侧共同映射及人工决定。

`plan_a03_followup` 绑定个性化方案和当前通过的 A03，复用原 PPI、富集及不适用判定。一侧失败保留另一侧已完成结果。两组分别共用原计算位、任务进程及取消入口，分支可并行计算，发布使用原跨进程写锁。重试核对并复用同方案已完成结果。GET 与服务重启不启动计算。

## 2026-11-18 新后台任务的UTF8日志

TaskManager._spawn为Python子进程明确传入-X utf8，并仅在child环境副本固定PYTHONIOENCODING=utf-8，
和原log接口的UTF8读取保持一致；Windows默认代码页、父PYTHONUTF8/PYTHONIOENCODING覆盖不能使中文错误或路径乱码。
不改父环境或已归档日志字节、
解释器路径、任务命令入口、科学参数、预算、进程树及旧协议；真实SCI活跃时不热换其实现或重启。
验证须含生产TaskManager→实际CLI→原handler的中文失败日志，不以SQLite error_zh正常代称日志正常。
真实CLI的拒绝/等待取消通过仍不代表成功完整包发表、实际病例或Mac实机已验。

## 2026-11-18 同图表修订完整验收包

原plan_rescue_presentation重任务追加archive阶段，payload仍只{stage,request}，不进LIGHTWEIGHT。
archive请求严格9字段固定run/revision/receipt/input/来源指纹和登记人说明，磁盘余量只取服务器配置；
Kernel公开Workflow落盘完整ZIP，源校验/打包在锁外，短锁前核原task/pid/出生/单研究任务/取消和manifest。
完整候选恢复不重包，坏包/换源/换实现/人工暂停阻断，历史仅只读；不改原科学result/reviews/Word。
真实科学活跃时不向实际研究追加完整包字段；实际病例任务执行与合成handler验证分别报告。

## 2026-11-17 补救名称许可与独立图表

plan_rescue_presentation是原预算关口的重任务，不加入LIGHTWEIGHT；私有payload严格为
{stage:original_name|publish,request:公开Workflow严格请求}，不接浏览器字体/工具路径或科学参数。
字体仅取服务器font_regular，缺失时按原本机现有默认路径核验，Mac需配置可用中文字体。
当前task_id、study/kind、实际pid/出生、resource_owner、payload、running和同研究唯一活动任务
在开始及每次登记短锁前重核；取消/中断/替换后不能发表成功候选或回执。
仅调用公开register_rescue_original_name_decision或publish_rescue_presentation，不执行对接、
统计、Word或人工科研复核。未完整归档的科学运行先阻断，真实计算活跃时不提交此任务。
队列/状态标记合成验证与真实CLI预算、进程树取消及实际病例发表分开报告。

## 2026-11-16 明确原生执行

`native_a06`只接受明确prepare/qualify/score请求，沿原TaskManager与计算位执行。
`tools/run_native_execution.py execute`须核对原任务PID、研究、payload、配置SHA及资源位；拒绝直接并发执行。
新平台科学进程使用`-I -B`且固定依赖完整SHA；其子进程继承本任务进程树，取消不触及其他任务。
分对象检查点仍在同研究manifest登记，完整成功对象与稳定NA复用，未登记残件保留且不能认作成功。
qualify仅形成可人工复核的新准备，评分须原review入口实际批准；GET、启动、刷新均不执行。

## 2026-11-11 已登记官方原件与补救第二轮

`plan_system_receptor_rescue_v2` 仍为原预算内重任务，保持单研究任务、磁盘余量、实际日志和整进程树取消；不增加并行科学执行或轻任务通道。七字段请求及服务器工具配置保持，独立runner经公开`execute_analysis_plan_receptor_rescue_v2`追加`A06.system_rescue.2`。原第一版未完成请求不自动升级；完整第一版的成功受体和成功评分整对象复用，只补原固定范围内仍缺失受体。本次官方原件复用先验证精确归档来源包及原HTTP凭据；原完整实验路线已经走完才接续其模型补救，不通过略去科学条件消除NA。请求、实现、工具、来源及人工意见全绑定；旧运行和检查点不覆盖，新结果不代签批准，不启动Word或报告。

明确新第二版也可绑定同原PREP与原路径评分的最新未发表第一版。内部`source_binding.partial_recovery`固定为`{run_files,run_id,checkpoint_refs}`，没有适用记录或基线为完整第一版时为null。选择按原运行created_at及run_id确定，不依赖第一版仍为current；全部登记检查点的对象、原配置、previous链及证据SHA重新核验，成功对象不可覆盖，孤立执行目录不认作成功。当前指针转到第二版后仍从相同历史来源重建绑定；来源、人工意见、检查点或原件改变均阻断。只读复用已核验准备及实际登记区域，未登记执行保留为诊断；科学第二版仍需完整复验，不能从ready标记直接放行。

官方来源包管理登记允许当前为同源、有效、未人工退回且未发表的第一版，此时明确请求的expected_scoring_run_id仍为原路径评分；不伪造第一版成功，不给其他历史或未完成第二版相同例外。实际登记只走公开Workflow、原写锁与原队列忙碌保护，旧运行、CP及HTTP日期保持，不隐式启动任务。

## 2026-11-11 当前受体的独立补救

plan_system_receptor_rescue沿既有重任务预算、同研究单任务、磁盘余量、真实日志及整进程树取消，不加入轻任务集合。请求只含request_id、expected_preparation_run_id、expected_scoring_run_id、expected_input_hash、author、note、confirmed七字段；工具及有限修补依赖只取服务器配置。隔离科学进程经公开execute_analysis_plan_receptor_rescue追加正常A06.system_rescue.1，父运行仍为原当前已实际人工批准A06_PREP；原评分作为不可变输入引用，不更换或批准准备、不写人工reviews、不启动报告。

开始、逐对象登记和发表前重核原来源、最新人工意见、代码、实际工具及配置。对象检查点只认本研究索引中登记的不可变记录：成功及稳定科学NA只复用原件，明确retryable临时失败可追加新尝试并保留链。相同请求只恢复同一未完成运行且输入、工具、配置及代码完全一致；已发布请求只返回原结果。软件或工具修正后，另一次明确新请求可在相同原准备、原评分及来源绑定下建立新运行，旧未完成运行和检查点保持；这不授权改变科学阈值。人工暂停、过期或回收站研究拒绝；GET、刷新及服务重启不自动执行。

## 2026-11-07 同批展示修订（不生成Word）

plan_display_revision沿原重任务预算、单研究任务、进程树取消及真实日志，不能加入轻任务集合。只接严格五字段明确请求；worker调用公开publish_analysis_plan_display_revision，复用本批原来源、分类和统计，另存PNG/SVG/CSV/JSON及核译依据，不启动R/Vina、生成Word或写人工reviews。开始和发表前完整核对原附件SHA、来源链、最新人工意见、明确实现及字体指纹；失败保存诊断，新尝试另目录，已登记成功candidate经核验恢复，不覆盖历史。HTTP GET/刷新/重启不自动执行。

## 2026-11-07 报告二版网页接入

沿用plan_report原任务类型及预算。新二版HTTP任务由服务端固定payload为{report_protocol:A07.plan_report.2,request:原严格请求}，worker经report_registry调用公开publish_analysis_plan_report_revision；原扁平payload仍调用一版publish_analysis_plan_report。字段、当前输入、实际依赖和科学/人工门控均由原生产发布器重新核验；不因排队期间默认变化升级协议，不签reviews、不重算统计评分。

## 2026-11-03 受体目录错误的独立技术修订

plan_system_receptor_path_repair沿既有重任务预算和同研究单任务。明确四字段batch_id、expected_preparation_run_id、expected_result_sha256、request_id；工具目录仅来自服务器配置。核验同批已完成原资格，仅对已满足原口袋与环境检查的WinError 267候选，以相同输入和参数补执行Meeko；其他失败、原受体与成分顺序、原下载/预测均保持。新资格不写人工复核、不评分；重试复用完整已核验尝试。无HTTP入口，GET与重启不启动。

plan_system_receptor_path_scoring是独立重任务，严格接受batch_id、expected_preparation_run_id、expected_scoring_run_id，必须绑定当前真实技术修订资格。沿用冻结Vina工具、参数、第一姿势复验及逐组合恢复；全NA不评分，零成功保留真实失败且任务失败。不写人工复核或启动报告。

## 2026-11-02 系统同批导出

新明确导出调用独立A06.system_exports.2；只有Excel列宽/行高/换行和说明区排版改变。旧请求按原版本精确复用，原实施字节和文件不得回写；科学来源、七字段、重任务资源和人工暂停规则保持。

plan_system_exports沿重任务资源预算、同研究单任务、磁盘、取消和日志，经公开export_analysis_plan_system_results严格消费七字段明确请求。只从本批有效评分或全NA准备归档派生六件Excel/CSV/重点与完整PNG/SVG；不执行Vina、不改科学运行或reviews。输入、人工暂停、固定范围和实现字节在开始及发表前重核；成功检查点原字节恢复，损坏不得重生成掩盖，失败留诊断。GET/重启不自动生成。

## 2026-11-02 获准PPI精确清单的补查与新网络

plan_ppi_identity_probe与plan_ppi_identity_revision均为既有重任务，沿全局计算位、磁盘、同研究单任务、进程树取消和失败日志，不加入轻任务集合。仅消费公开Workflow登记的本研究workflow_test、原A04/A03/批次/方案/HGNC及精确原提案，不注入URL、编号、参数、路径或通过标记。前者逐原稳定编号留成功/失败原字节，完整请求幂等、显式重试只补失败项；partial_failure任务必须failed，不视为查无结果。后者要求完整成功补查，按原唯一一致/反证/碰撞规则派生映射并新取全部核实节点的完整网络，生产规范复算后追加A04.plan_network.2和同批最新完成事件。原A04、原A03/A05、STRING参数及reviews保持；只对明确omit_ids内仍未解决项暂不纳入PPI，未获准项继续阻断。开始与发布前重核输入、原件、人工暂停和实现快照，失败不发布占位或回退旧边。GET/重启不启动补查，真实审批限制期间不提交这两种联网任务。

## 2026-11-01 A05中文原因的离线修订

plan_a05_text_revision属于重任务，沿原全局计算位、磁盘余量、进程树取消和失败日志。后台只经公开revise_analysis_plan_a05_text消费严格六字段request_id/expected_a05/expected_input_hash/author/note/confirmed；只对本批仍有效的第一版系统统计修订。独立第二版实际R复算，原背景/命中/P值/BH/全统计必须完全一致，仅修复中文原因和记录新协议；原运行、原件及人工reviews不改。排队后及发布前重核原A05、同批方案/交集和人工意见。每次尝试独立保存脚本与R日志，失败不覆盖原结果，相同明确请求可核对恢复；已发布重试只读返回原修订。GET/重启不自动修订，不联网或提供科学参数覆盖。

## 2026-11-01 单研究历史疾病版本例外

plan_historical_disease_sources仅消费严格明确请求及真实用户决定，经公开publish_analysis_plan_historical_disease_candidates处理。绑定原A00/方案、GeneCards和OMIM精确SHA及同登记三库成功原件；只允许workflow_test，正式研究拒绝，不伪造发布版本。后台按原解析/来源身份/候选算法发布historical_collection.1，保存实际实现快照和不可变例外，不联网重下成功原件、不写模块reviews、不启动标准化或下游。开始/发布前重核原件及人工暂停，失败或中断保留原件与决定；同请求相同孤立决定可核验恢复，不覆盖历史。沿用资源位、同研究单任务、取消进程树和日志。系统来源复用3和标准化4须同一方案/原件，其他科学规则与版本保持。

## 2026-11-01 A01官方精确编号补查

plan_component_identity_probe经公开probe_analysis_plan_component_identities执行。HTTP仅预检与排队；科学worker按本版原HERB关系精确编号获取固定官方HERB/HGNC/NCBI原文并保存查询、失败和实现快照。开始与发布前重核当前A01/来源/科研意见，原件不一致或人工暂停不能发布回执。同请求完整结果只读返回，部分失败任务failed，明确重试仅复用指纹核验成功原文；每次失败与原获取时间保持。来源非人类或稳定编号一致均只作为未采用凭据，不写reviews/current/runs、不自动排除或启动下游。沿用同研究单任务、全局资源位、进程树取消及日志；GET/重启不自动获取。

## 2026-10-31 新登记疾病手动原件预上传

plan_system_disease_manual_source只消费严格请求和队列固定文件名/SHA/长度，排队后重新核对当前新方案、未批准登记、原件版本与人工暂停，实际调用公开stage_analysis_plan_system_disease_source。复用冻结intake_sources.stage原格式解析、同研究原件保存和暂存规则，并校验明确疾病标题；在原stage写锁内重核输入，原件、暂存与新明确上传回执由同一次Workflow.save发布，禁止嵌套同根非重入锁。只保存GeneCards/OMIM本研究原件，不签A00、不生成A02。沿用原16MiB边界、同研究单任务、重任务预算、取消与真实失败日志；不在HTTP解析。原已批准A00仍沿旧A02上传行为，旧协议不改。

## 2026-10-31 结构准备逐对象恢复

新明确系统批次固定preparation_protocol=A06.system_preparation.2，旧批保持1。科学worker在锁外连接/准备每个固定成分、受体及原顺序结构尝试，短锁将不可变会话与对象检查点写入本研究。会话绑定batch/system_input/input_key、实际完整参数、Vina字节及科学实现快照；已完成成功对象只验原件，不重下或重做。损坏或条件变化阻断，未完成半成品原样留存且新尝试不覆盖。逐对象恢复不写人工批准，不用低排名受体补位，不改变冻结质控或评分规则；最终经新版本完整生产规范复算。系统资格2与评分2只消费该明确新批来源，旧资格/评分1保持。

## 2026-10-31 疾病完整原件发布候选

plan_system_disease_publication使用既有独立科学worker和重任务资源位，执行公开publish_analysis_plan_system_disease_candidates。排队后重新校验明确发布确认、当前实际获取记录/登记/方案与人工暂停，不在HTTP导入科学依赖或整理候选。只有完整五库及生产校验通过才成功；原始候选handoff_blocked=true，不写人工批准、不启动标准化或A03。成功同请求只返回原结果，原件、旧运行和复核保持；过期和排队期间人工暂停必须failed。沿用磁盘、全局资源预算、取消进程树和日志，GET/重启不自动发布。

启动器保留Popen句柄至实际进程退出，以等待线程回收系统资源；线程只调用wait，不写任务状态、不重新派发、不另占计算位。避免启动后立即丢弃句柄导致ResourceWarning及进程资源未回收。

## 2026-10-31 疾病五库系统原件获取

plan_system_disease_acquisition在既有独立科学worker内调用公开acquire_analysis_plan_system_disease_sources，原确认、当前登记/A02/手动原件与人工意见排队后重核，真实A00生产规范回执授权而非伪approved。复用原公共采集器/解析和有效本研究原件，逐库成功立即检查点，失败/缺失与有效0条分列。部分incomplete必须任务failed，原件和诊断留存，明确原请求重试只补缺库；补上传后新确认可复用同A00已成功系统原文。完整请求只核验，旧current/runs/reviews/手动暂存保持，不发布A02。重任务沿用计算位、磁盘、取消进程树与日志，GET和重启不自动获取。

## 2026-10-30 系统三库获取与恢复

plan_system_source_binding经既有独立科学worker进程调用公开bind_analysis_plan_system_a01_sources，先重核原确认/最新完整原件/当前方案和人工意见，再从原ZIP重建与核验所有解析产物后发布独立科学输入。HTTP不解包。任务沿用全局资源位、磁盘余量、取消进程树和日志；绑定不是轻任务。只追加独立来源索引/指针，旧上传、科学current/runs和reviews保持，不发布A01或自动计算。成功同内容重试返回原指纹，过期输入和排队期间的人工暂停失败，不写成功来源。

plan_system_acquisition只消费严格systemacqreq确认，经`-I -S -B tools/run_system_acquisition.py`先重核当前输入，再调用公开Workflow按真实A00系统回执获取同研究三库原件。解释器由服务器配置，浏览器不能传路径/URL/参数/通过标记。原采集器与ZIP核验完整复用，成功库即时检查点归档，中断后明确重试只补缺失库；旧人工approved不伪造、明确人工暂停仍否决。部分失败必须任务failed，成功证据保留，绝不将缺库当0或完整。完成同请求只核验归档，不重新获取，不切换旧暂存、不发布科学A01。沿用计算资源位、进程树取消及同研究单任务，GET/服务重启不自动重跑。

## 2026-10-30 统一系统批次

plan_system_pipeline消费严格batch_id/expected_input_hash，独立`-I -S -B tools/run_system_pipeline.py`先核对实际排队输入，再经公开Workflow依次执行已授权批次适用阶段。解释器、R与固定工具只来自服务器配置；科学代码不在HTTP或GET执行。任务占既有全局计算位，同研究只允许一个写任务；取消时沿用进程树保护，不新增守护或自动重跑。逐阶段流水、失败和不适用归档为ModuleA.system_pipeline.1；已完成有效科学阶段和报告只核对复用。空交集不启动不适用下游，未纳入富集不运行R，全NA不运行Vina；最终待报告结论复核，不生成reviews或假parent_review_ids。原三库/现代五库/HGNC仍为前置输入，资料获取接续后续单独补齐。

## 2026-10-29 新方案同批双报告

`plan_report`只接收明确报告请求，经公开`publish_analysis_plan_report`调用独立`A07.plan_report.1`。报告事实从本研究实际新A01/A02/A03及适用A04/A05/PREP/A06重建，按实际已登记规范回执核验全部依赖；不将技术一致性替代科学成功，不写人工reviews，不重算R或Vina。合法空交集不启动不适用下游，非空但适用分支未完继续等待。保存主报告、简略版、同批PNG/SVG、参数、生成代码和原件指纹，发布前再次核对实际输入。运行中新草稿不替换已绑定方案；相关来源或复核变化拒绝发布，报告自身后续人工复核不使上游失效。失败诊断及已产生文件保留，新明确请求可重试，历史及未完成版本不覆盖。

## 2026-10-29 新三库到疾病标准化修复

既有normalization_preview/normalization_publish仅在真实当前A01.plan_publication.1时选择局部A02.plan_normalization_bridge.1适配。生产A01验证器复验完整三库原件和参数后复用当前已批准结果，HGNC/补充证据或批准变动拒绝；A02计算及发布仍执行原冻结函数，调用时的独立命名空间不修改模块全局。只新增A02待复核，原A01方案、来源、结果、人工复核保持，不启动A03；旧任务分支不变。接口仅显示资格，不做科学计算。

## 2026-10-29 新方案独立系统校验

plan_system_validation只消费严格的request_id/expected_run_id/expected_input_hash，经公开Workflow调用生产注册的真实规范验证器；A00补充原登记契约核查。校验前后核对完整祖先运行/结果、原人工记录和指纹；不接受调用者lambda或客户端passed。锁外复算、锁内追加不可变请求/回执及验证器源码SHA，不写reviews/current、不授予旧批准。证据不一致或工具不可用保存失败回执且任务失败；科学计算自身失败但诊断经规范验证器确认一致，可以生成一致性通过回执，同时明确保留result_outcome=failed、handoff_blocked及ready_for_successor:false，不能以系统通过冒充科学成功。GET/重启不执行，旧请求回执幂等；未完整请求保留，新的明确核对使用新请求号。

## 2026-10-29 A05新方案展示资料

a05_plan_display消费严格prepare/confirm请求，经公开Workflow追加分类与完整显著范围译名快照、明确决定及本方案数量图表。不调用R、重算ORA/BH、替换A05/current或写reviews。图件在科学worker生成，发布前重新核对全部预期输入/复核/展示；未决分类及缺译保持，未知项可明确留因暂缓；展示可用与科学批准分开。失败保留明确请求和未发布资料，重试不偷换后来草稿，旧展示/统计协议保持。

## 2026-10-29 全局计算资源关口

独立CLI task-run先经resource_runner等待同runtime的计算位；仅元数据轻任务豁免。默认1位及16MiB基础运行余量，服务器可配置，不能从浏览器注入，也不估算整个科学任务体积。等待仍queued，显示尚未计算，取消后不能认领；预检失败不开始科学运行。Windows实际worker先进入自身具KILL_ON_JOB_CLOSE的独立Job，记录命名Job后才科学执行；worker结束时系统终止其后代，下一持锁者只读确认旧Job已无活动进程才复用资源位。不可按父PID消失就放行；权限/记录未知须报错。POSIX只接受独立进程组，旧组仍存活不放行。服务重启/GET不自动重跑，研究事实、审批和旧运行不变。

a06_plan_preparation_ui在后台开始时核对固定输入、当前准备及全部复核快照，经公开Workflow归档明确请求，再将严格原五字段请求交给现有a06_plan_preparation隔离子进程。该子进程实际使用plan_preparation_v2和本方案参数；成功后公开Workflow追加与真实事实包/运行一致的回执。失败只有请求与已有原件，不写成功回执。重复已有有效准备拒绝；失败/中断后若准备指针已改变，旧任务请求过期，刷新后按当前版本重新明确执行，不自动重启。旧任务接口和科学协议保持，不代签或评分。

a03_plan_selection经公开publish_analysis_plan_compounds写锁核验明确请求，从原A03和绑定方案复算完整成分名单，保存A03.plan_selection.1。任务不接收名单或数量、指标覆盖，不代签人工reviews、不启动A06；实际入选对象身份待补时拒绝，不换低排名补足。历史a03_selection及固定五项规则保持。

## 2026-10-29 新方案阶段任务

plan_stage 仅消费明确确认的 A02/A03/A04 请求，后台重新核验当前方案、输入与复核指纹，经公开 Workflow 追加不可变请求、科学运行及成功回执。A03 使用 A03.plan_intersection.1；A04 在锁外真实获取，发布前复查原 A03 批准与 A04 版本；A02 仅初始化五库候选。成功不写人工 reviews、不自动运行下游；失败留请求/来源/诊断且无成功回执。旧 continue 不用于新方案交集，取消/中断不自动恢复，过期重试拒绝。

## 2026-10-29 新方案A05实际R富集

a05_plan_enrichment显式绑定A00、当前已批准A03、A05和方案草稿，经Workflow公开入口锁外获取固定注释、HGNC映射和实际R ORA，锁内核验原A03批准及版本后完整复算发布。science_rscript由服务器配置/环境传入，HTTP不启动R或接受路径。固定R包版本、GO三族/KEGG独立BH、各自背景保持，新协议实际读取include_go/include_kegg、条目大小和BH阈值、图表独立数量；双不纳入方案不创建任务。开始后新草稿不更换本批参数；上游或批准变化不能发布。原始注释、方案、R脚本、命令和Rscript指纹、完整R日志及PNG/SVG随本研究本运行留存。失败/超时保留完整输入输出诊断，失败不是空显著；任务成功不代签、不接旧continue或报告。取消/中断不自动重跑，旧请求过期须从页面重新明确提交。

## 2026-10-28 新方案A01生产入口

新增a01_plan_acquire/a01_plan_publish，经独立显式POST和run_a01_plan调用公开Workflow方法。任务开始重新核对A00批准、A01、最新方案、来源清单；采集网络期间沿用原函数固定本批草稿，后加草稿不更换门槛。获取只留原件，部分失败使任务失败，保留成功库及失败轨迹；来源已变化时刷新后按当前绑定重新提交所需库。发布用A01.plan_publication.1完整复算和HGNC校验，仍待独立复核，不运行旧continue，不改变A02。旧固定任务对新建协议继续拒绝。取消/中断、日志、人工重试共用原任务管理，GET和重启不自行续取，过期重试不能换成新草稿。

## 新方案预测口袋明确核查

`a06_plan_reference_qualification_v2`通过隔离科学子进程复算已归档参考并追加`A06.plan_reference_preparation.2`，固定研究、准备、输入及参考决定；不改旧准备、不自动批准、不评分。第一版任务继续使用原脚本和协议。

`a06_plan_pocket_review`复用配置的科学解释器和`-I -S`子进程，只核验原第二版准备、两次预测及本次完整决定，追加`A06.plan_preparation.3`。允许真实Meeko对原配体参数化作只读复算，不重新下载来源、不重跑P2Rank、结构准备或Vina，不生成评分。决定绑定研究、固定输入、原准备运行和口袋键；当前版本、上游复核或原件变化时拒绝。缺证据仍NA，明确采用的有效预测口袋只标探索，第三版仍不可批准为评分授权。任务成功也不写模块reviews；重复已归档请求只返回同一结果，未完整任务使用新请求号重试。

`a06_plan_reference_review`复用配置的科学解释器和`-I -S`子进程，只处理当前新版准备事实包中的明确共晶稳定键；重新核对CCD、序列、Meeko、搜索盒和参考重对接，追加`A06.plan_reference_review.1`证据决定。空选择可记录为明确不采用参考；失败保留NA及原因。任务不切换当前准备、不写模块reviews、不计算成分×受体组合；研究版本、上游复核、原件或候选指纹变化时拒绝。

`a06_plan_reference_preparation`只消费当前准备版本和已归档的`A06.plan_reference_review.1`，追加`A06.plan_reference_preparation.1`准备版本并完整绑定原准备结果、参考证据包和指纹。任务不重新下载、预测或评分；新版本继续保留`handoff_blocked`，须后续整体复核才能进入任何正式下游。当前指针变化或参考证据失效时拒绝，旧准备和参考决定保留。

## 2026-10-27 新方案A06真实准备

`a06_plan_preparation`由显式POST提交，使用本机`science_tools_root`的固定科学工具及隔离`-I -S`子进程，绑定当前`A06.plan_preparation_input.1`。第二版按方案传入Vina参数和搜索盒外扩，严格RMSD同时符合默认2 Å及方案较严格上限；失败留因及NA。第二版自动检索只产生未确认预测口袋，后续采用由本文件前节第三版处理。源码、软件、来源请求和产物保存在同研究本次运行并带指纹；发布前复核当前上游和固定输入。结果不可自动批准或进入A06评分，GET不执行。个人工具目录不得放入GitHub。

## 2026-10-27 新方案A06准备输入

`a06_plan_input`只调用Workflow公开方法归档同研究、同当前上游的A03_SELECT已批准成分与A04已独立复核受体；任务自身不签复核、不取结构、不运行Vina，也不建立A06_PREP科学运行。失败在任务日志保留具体原因；已有归档按请求编号幂等，版本或复核变化须重新建立输入。A04选择的复核由独立POST接口同步保存，不能由任务或GET代签。

## 2026-10-23 HERB显式补取与进度

`continue`与`a01_acquire`都向页面及日志报告采集库、成分详情序号/总数、已复用原件数、临时错误和重试间隔。再次明确采集HERB时，仅当前研究同A00/A01及药味绑定的成功原响应可按请求和SHA复用；旧版采集须有同绑定结束记录。后台HERB包独立64MiB容量，只走原stage；网页上传仍16MiB。传输失败保留断点，不自动签署或改变A02，不修改TCMSP药味对应，不在GET/重启自动续取。旧任务失败保留，新任务的成功不覆盖它。

## 2026-10-22 三库采集与疾病映射预览

a01_acquire只取固定官方原件并调用原stage校验，新任务有独立acquisition_id；显式重试复用同请求缓存且验证SHA，不自动跨研究复用。逐库失败留存，成功包不撤销；缺库不能整理成完整结果。a01_sources现调用独立collect.1完整性发布，新结果不代签；旧upload.1校验及历史保持。a01_resolve只处理本研究来源未变的完整性/身份例外，A02保持。a02_mapping_preview只在raw/A02_mapping_previews追加原响应、候选及索引，不改变当前A02。continue仅局部绑定新run_components，新登记按A00协议，旧研究仍按原版本；没有GET采集或启动时自动重跑。

## 2026-10-22 明确继续后的中断原件恢复

用户本次要求继续已授权研究，新增内部a06_resume任务及隔离工具resume模式，仅恢复当前A06.automatic.3未完成且原授权/批准仍完全一致的探索批次。任务查询、服务重启及GET不自动恢复；已完成、取消或改变范围不适用。此窄范围例外替代下文对本轮中断批次的“一律不可复用”，常规旧任务行为保持。

准备从本研究已落盘官方响应、实际修补和两次预测重核，不重新联网选结构；已完成区域要求工具、输入、区域、指纹、实际命令及姿势原分值一致，原执行文件不覆盖。未落盘的半成品目录先留存，再仅运行缺失区域。结果仍经过原第三版公开完成校验和独立复核；不降低科学质控，不借用其他研究资料。未提供公共HTTP自动恢复入口。

## 2026-10-14 A05排名首位命中图

`a05_pathway_maps`仅接收当前A05版本，从已确认的统计显著性/Count排名提取首位及原命中Entrez身份，使用pathview1.46.0制作两张原生定位图。Rscript读取`MODULEA_RSCRIPT`或runtime/pathway_runtime.json；原件、命中表、节点映射和软件日志全部另存，经Workflow公开方法锁内绑定并追加索引。统计、正式运行、复核及机制推荐审批保持原记录；失败草案保留不作为成品下载。

## 2026-10-14 对接出图附件

`a06_figure`验证私有暂存SHA-256，完整解码PNG/JPEG并检查16MiB/4000万像素限制，然后通过Workflow追加图片和索引。`a06_pair_packages`复用旧PyMOL脚本，只制作页面明确选中且原始评分≤−8的组合，并自动形成所选下载合集；不运行Vina、不预先批量制作。必须带接口登记的`A06.drawing.on_demand.2`请求标记，旧批量请求拒绝重试。逐项发布后可安全复用，失败/取消草案保留。`a06_pair_bundle`只汇集本版本已准备的所选包。三项均绑定当前有效A06、锁内重验、回收站只读，不改科研运行、复核及报告。PyMOL位置读取环境变量或runtime/drawing_runtime.json；个人路径不上传。

- 任务在子进程中执行：`python -m modulea task-run <task_id>`，解释器取 `config/local.toml` 的 `science_python`（默认与工作台相同）。
- 状态：`queued → running → succeeded | failed | cancelled | interrupted`。索引在 `<runtime_dir>/tasks.sqlite`，日志在 `<runtime_dir>/task_logs/`；二者都是运行时信息，可删除，研究事实以 `studies/` 为准。

## 规则

1. 同一研究同一时刻只有一个写入型任务；重复提交返回已有任务（`submit` 内部去重）。
2. 取消会结束子进程；被取消或中断的运行不可复用，原文件全部保留，内核会把它显示为“未完整提交”。
3. 服务重启、任务查询或新提交时，将进程已不存在的 running，以及超过 30 秒启动宽限且无存活进程的 queued，标记为 interrupted，**不自动重跑**，由用户点“重试”。启动失败立即记为 failed 并记录原因，不能留下永久排队任务。
   Windows 进程存活通过只读句柄查询，禁止使用 `os.kill(pid, 0)`。子进程原子认领 queued 并登记自身 PID，取消后的任务不能认领；完成回写不能覆盖取消决定。
   SQLite 连接上下文必须提交/回滚后立即关闭，日志文件在启动成功与失败时均关闭。
4. 任务只能通过科学内核的生产入口产生结果（例如 `auto_continue.continue_after_review`），不得绕过 `Workflow.begin/finish` 直接写文件；任务从不代签复核。
5. 失败要写明原因（`error_zh`），缺科学依赖时说明缺哪个包、如何配置；联网失败与“0 条结果”严格区分。
6. 新增任务类型：在 `manager.KINDS` 登记中文名，在 `worker.HANDLERS` 登记执行函数，并在 `api/AGENTS.md` 说明触发方式。

## 分库资料任务

`source_upload`解析A01来源包或调用既有A02候选入口，`a01_sources`显式整理完整三库。任务payload存私有SQLite，不进入公开任务响应；原始字节暂存于runtime/upload_queue并校验指纹，失败/取消后保留供人工重试。重试保留原版本绑定；版本过期须重新上传。所有写入仍使用Workflow和研究锁，不代签。

A04专用任务a04_ppi完成后停在A04。助手修复图件时可通过私有任务payload提供reuse_source_run，必须等于expected_a04，且原run同研究、同A03；使用指纹核验的原始STRING包归档新A04版本，不覆盖旧文件。公开页面按钮默认重新获取来源，不提供该私有参数。图元数据采用degree_network单行平面表，与结果files中的SVG/PNG指纹绑定，遵守既有表格契约。

## A05独立根目录运行接入

continue后台使用science_modules/a05/flow.run_enrichment，full_workflow登记同适配层的validator。自动接续旧编排仍冻结，仅在本科学子进程绑定新PPI及A05入口；当前双分支对接来源未定时只可按原逻辑生成缺失或失效的A05，不进入A06。A05成功归档后进度1/1且结果待复核，R或来源失败保持失败，不能解释为无显著。

## A05第二版展示及人工确认

现行continue使用science_modules/a05/display_flow.run_enrichment：冻结A05.1统计完成后生成A05.display.2待确认预览。新增a05_display任务接收明确清单或版式确认，归档用户决定和新展示，失败保留记录、重试复用，统计不重算，绝不自动批准A05或启动A06。full_workflow登记display_flow.validator，旧版委托flow.validator。公开接口绑定研究、A03、A05及最新决定，历史/回收站/过期/忙碌状态拒绝。

## 2026-10-11 A05第三版展示入口

现行continue及a05_display使用science_modules/a05/compact_flow，full_workflow登记其validator并委托旧版历史核验。用户要求的版式修订通过revise_layout复用原统计、译名和排除范围，生成A05.display.3；新版式待用户确认，不运行R、不代签A05或启动A06。未新增公开任务类型或后台监听。

## A06候选分组
新增a06_candidates：只经DockingWorkflow.generate_candidates读取当前已批准A04归档并追加分组，不重算PPI、不下载结构、不启动Vina、不代签。continue仍停在A06来源/结构准备关口，不能将分组生成视为结构质控通过。

已有有效两梯队归档时，continue准确提示“结构方案待微调与核查”，不再称候选来源未确定；A05独立分支仍保留。此入口不会调用旧第一轮准备、不会启动真实对接。


## A06第四版覆盖核查与集中采用

a06_coverage按已登记授权执行资料质控或final_audit证据审计；审计不重算评分，追加新版技术准备。a06_coverage_confirm只留存用户选择与采用范围，不代签模块。continue对本版本停在明确批量计算授权关口；草案同步登记，确认返回202并可跟踪后台成功/失败。


## A06扩展结果接续（2026-10-14）
continue识别A06.trial.handoff.1：未正式批准时停止；A05已批准且所需首位命中图已准备时，经report_dispatch仅补充缺失或失效的第23版双报告，停在A07待复核；已有有效A07则保留版本，已发布时返回流程完成。缺少A05复核或显著KEGG所需图件时明确提示等待，无显著KEGG不补图。不运行旧严格准备或Vina。第22版及更早协议保留。该显式版本分支先于旧coverage/candidates阻断，旧协议行为保持。报告绑定本批评分、核查、名称证据及当前排名通路图，新来源改变时须重新生成；不自动批准A06或A07。
## 2026-10-28 新方案正式评分

`a06_plan_scoring` 仅由新版评分明确POST提交，绑定当前可复核准备、人工批准、固定输入及当前A06编号。`tools/run_a06_plan_scoring.py` 在配置科学环境复验后，按原Vina参数、一CPU顺序执行完整固定组合；NA不运行，失败保留空评分和诊断。发布前复查批准，结果待A06独立人工复核，不接旧报告。全部可用组合失败时结果和任务均失败；中断、过期不自动恢复，旧原件和输出保留，明确重试使用新请求、新运行。标准库HTTP进程不执行科学计算。
