'use strict';
const token = document.querySelector('meta[name="workbench-token"]').content;
const h = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const localTime = value => {const date=new Date(value);return Number.isNaN(date.getTime())?'时间待核对':date.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})+'（北京时间）';};
const icon = name => `<svg aria-hidden="true"><use href="#${name}"/></svg>`;
const tag = (text, tone='gray') => `<span class="tag ${tone}">${h(text)}</span>`;
let state = {projects:[], requirements:[], iterations:[], tasks:[], validations:[], decisions:[], deployments:[], deliveries:[], activity:[], tree:[], unmapped_candidates:[]};
let view='home', busy=false, preview=null, rebindTarget=null, lastSave='', taskFilter='全部';
let portfolio={projects:[]}, portfolioError='', stageFilter='全部';
let projectImport=[];
let projectCreatePreview=null, projectCreateDraft={parent_path:'',name:''}, projectRemovalTarget=null;
let projectInitializePreview=null, projectInitializePath='';
const globalViews=['home','all_projects','project_management','all_actions','attention','review','methods'];
const isGlobal=()=>globalViews.includes(view);
const stageOutputs=['问题与边界','方案与取舍','可运行实现','输出与阻塞','运行与恢复','使用与反馈','组件与边界'];
const stages=['调查与范围','技术策略与系统设计','编写与集成','验证与解除阻塞','生产部署','推动采用','沉淀复用'];
const dialog = document.getElementById('detail');
const lists = name => Array.isArray(state[name]) ? state[name] : [];
const versions = () => lists('requirements').flatMap(r => (r.versions||[]).map(v=>({...v, requirement:r.name})));
const builds = () => lists('iterations').flatMap(i => (i.builds||[]).map(b=>({...b, iteration:i.name})));
const vname = id => {const v=versions().find(x=>x.id===id);return v ? `${v.requirement} · ${v.name}` : '未指定需求版本';};
const bname = id => builds().find(b=>b.id===id)?.name || '尚未指定构建';
const projectId = () => state.active_project?.id;
const statuses=['待处理','进行中','等待他人','等待实现','受阻','已完成','取消'];

async function api(path, body){
  const response = await fetch(path, {method:body===undefined?'GET':'POST',headers:{'X-Workbench-Token':token,...(body===undefined?{}:{'Content-Type':'application/json'})},body:body===undefined?undefined:JSON.stringify(body)});
  let value; try {value=await response.json();} catch {throw new Error('本地服务没有返回有效结果，请检查服务是否仍在运行。');}
  if(!response.ok){const message=typeof value.error==='string'?value.error:(value.error?.message||value.message||'保存失败，请核对输入后重试。');const error=new Error(message);error.status=response.status;throw error;}
  return value.state||value;
}
function notify(message,error=false){const el=document.getElementById('toast');el.className=error?'toast error':'toast';el.textContent=message;}
function show(title,body,kicker='PROJECT ACTION'){document.getElementById('detail-title').textContent=title;document.getElementById('detail-kicker').textContent=kicker;document.getElementById('detail-body').innerHTML=body;if(!dialog.open)dialog.showModal();}
function formError(message){let box=document.getElementById('form-error');if(box){box.textContent=message;box.hidden=false;}else notify(message,true);}
function empty(message='当前还没有记录。'){return `<div class="empty">${h(message)}</div>`;}
function cardHead(title,caption=''){return `<div class="card-head"><h2>${icon('file')}${h(title)}</h2>${caption?`<small>${h(caption)}</small>`:''}</div>`;}
function sourceButton(path,label='查看本地记录'){return path?`<button class="linked" data-file="${h(path)}">${h(label)} ↗</button>`:'';}
function requireProject(){if(projectId())return true;openConnect();return false;}
async function refreshPortfolio(){try{portfolio=await api('/api/portfolio');portfolioError='';}catch(error){portfolioError=error.message;}}
async function loadProject(id){const results=await Promise.allSettled([api('/api/state'+(id?'?project_id='+encodeURIComponent(id):'')),refreshPortfolio()]);if(results[0].status==='fulfilled')state=results[0].value;else{state={...state,active_project:null,projects:portfolio.projects||[]};if(!isGlobal())view='home';notify(results[0].reason.message,true);}render();}
async function saveAction(type,payload){
  if(busy)return;busy=true;setFormBusy(true);
  try{state=await api('/api/action',{project_id:projectId(),revision:state.revision,type,payload});lastSave=`管理状态已保存 · 记录批次 ${state.revision}${state.save_status==='pending_files'?' · 文件输出待重试':''}`;dialog.close();await refreshPortfolio();render();notify(lastSave,state.save_status==='pending_files');}
  catch(error){formError(error.status===409&&/其他页面更新|记录已被/.test(error.message)?error.message+'。请关闭窗口，点击“重新读取”，核对后再保存。':error.message);}
  finally{busy=false;setFormBusy(false);}
}
function setFormBusy(value){dialog.querySelectorAll('button[type="submit"]').forEach(b=>{b.disabled=value;b.textContent=value?'正在保存…':(b.dataset.label||'保存到本地');});}
const headings={project_management:['项目管理','持续接入多个项目，分别管理目录、版本和行动；在总览统一查看。'],methods:['工作方法','把工作中的判断，变成可追溯的记录和可以继续推进的动作。'],home:['工作总览','先看全局，再进入项目；每一项推进都能回到依据。'],all_projects:['全部项目','业务目标、当前阶段、风险与下一检查点，分别看清。'],all_actions:['跨项目行动','从所有已接入项目汇总；每项行动仍保存在所属项目。'],attention:['等待与决定','集中跟进受阻行动、等待事项和还未取得的客户决定。'],review:['工作回顾','回看所有项目已保存的结果和管理动作，再安排下一轮。'],overview:['项目概览','从目标和证据出发，沿具体版本把工作继续推进。'],tasks:['行动推进','明确要做什么、找谁、关联哪一版，以及完成后留下什么。'],relations:['需求、迭代与构建','分别管理版本，确认关联；不让新版自动改写历史。'],validations:['验证记录','选择本次实际检查的构建、需求、资料、配置和环境。'],decisions:['客户决定','记录有权角色的决定、范围与来源；会议和演示不自动等于批准。'],delivery:['部署与交付','登记实际发生的发布和交付；计划、部署、采用和验收分别核对。'],activity:['操作记录','这里显示已经保存的管理动作，关闭网页后仍可重新读取。']};
function header(){const root=state.active_project?.root;return `<div class="header"><div><div class="eyebrow">${state.runtime?.mode==='demo'?'DEMO':'PERSONAL'} / ${isGlobal()?'WORKSPACE':'LOCAL PROJECT'} / ${view.toUpperCase()}</div><h1>${h(headings[view][0])}</h1><p class="subtitle">${h(headings[view][1])}</p></div><button class="outline-button" data-reload>${icon('route')}重新读取</button></div>${root&&!isGlobal()?`<div class="save-strip"><span>${lastSave?'● '+h(lastSave):'● 已连接本地项目 · 记录批次 '+h(state.revision)}</span><button class="linked" data-location>保存位置与写入范围 ↗</button></div>`:''}`;}
function welcome(){const demo=state.runtime?.mode==='demo';return `<section class="welcome card"><div class="eyebrow">FDE / LOCAL WORKSPACE</div><h1>从项目目标，推进到有证据的下一步。</h1><p>保留你的交付目录，分别记录需求、迭代、构建和验证。关闭后可继续工作。</p><div class="welcome-buttons"><button class="primary" data-create-project>新建项目 ${icon('arrow')}</button><button class="outline-button" data-initialize-project>项目初始化</button><button class="outline-button" data-connect>接入已有项目</button>${demo?'<button class="outline-button" data-demo>读取演示项目</button>':''}</div><p class="small">新建会创建并接入项目；项目初始化可补齐指定目录的标准结构和文件，已有内容保留。已有旧版管理记录时，先按使用说明预览迁移。</p>${archivedProjects().length?`<button class="linked" data-view="project_management">查看并恢复已移除的 ${archivedProjects().length} 个项目 →</button>`:''}</section>`;}
function runtimeStrip(){const r=state.runtime||portfolio.runtime||{};return `<div class="runtime-strip"><span>应用 ${h(r.app_version||'读取中')} · 结构 ${h(r.schema_version||'读取中')} · ${r.mode==='demo'?'演示模式':'个人模式'}</span><button class="linked" data-location>数据位置与备份 ↗</button></div>`;}
function outputWarnings(){const warnings=state.warnings||[];if(!warnings.length)return '';return `<div class="warning" role="status">${warnings.map(h).join('<br>')}${state.save_status==='pending_files'?'<p><button class="outline-button" data-retry-exports>重试文件输出</button></p>':''}</div>`;}
const projects=()=>Array.isArray(portfolio.projects)?portfolio.projects:[];
const archivedProjects=()=>Array.isArray(portfolio.archived_projects)?portfolio.archived_projects:[];
const readableProjects=()=>projects().filter(p=>p.available!==false&&!p.error);
const projectItems=(p,key)=>Array.isArray(p[key])?p[key]:[];
const allItems=key=>readableProjects().flatMap(p=>projectItems(p,key).map(item=>({...item,project:p})));
const openTasks=()=>allItems('tasks').filter(t=>!['已完成','取消'].includes(t.status));
const waitingTasks=()=>openTasks().filter(t=>['等待他人','等待实现','受阻'].includes(t.status));
const pendingDecisions=()=>allItems('decisions').filter(d=>!['已确认','不通过'].includes(d.status));
const toneHealth=value=>value==='受阻'?'red':value==='需关注'?'amber':value==='平稳'?'green':'gray';
function globalTaskRows(items){return items.length?`<div class="task-rows">${items.map(t=>`<article class="task-row"><div class="task-title"><b>${h(t.title)}</b>${tag(t.status,t.status==='受阻'?'red':t.status==='进行中'?'blue':t.status==='已完成'?'green':'amber')}</div><p><button class="project-inline" data-open-project="${h(t.project.id)}">${h(t.project.name)}</button> · ${h(t.owner||'负责人待确认')}${t.due?' · '+h(t.due):''}</p>${t.note?`<div class="task-note">${h(t.note)}</div>`:''}<button class="linked" data-project-task="${h(t.project.id)}" data-task-id="${h(t.id)}">更新进展 / 状态 →</button></article>`).join('')}</div>`:empty('当前没有这类行动。可进入项目新建推进动作。');}
function stageRail(global=false){const selected=global?stageFilter:(state.context?.stage||'待确认');return `<div class="fde-rail" aria-label="FDE 交付主线">${stages.map((s,i)=>`<button ${global?`data-stage-filter="${h(s)}"`:`data-fde-stage="${h(s)}"`} class="${selected===s?'active':''}"><span class="stage-number">${String(i+1).padStart(2,'0')}</span><b>${h(s)}</b><small>${global?projects().filter(p=>p.context?.stage===s).length+' 个项目':stageOutputs[i]}</small></button>`).join('')}</div>`;}
function demoLead(){return `<section class="demo-lead"><div><div class="demo-lead-label"><span class="live-dot"></span>${state.runtime?.mode==='demo'?'模拟项目 · 演示模式':'个人项目 · 本机保存'}</div><h2>让每个项目，都有清楚的下一步。</h2><p>目标、证据、版本和行动，连成一条能继续交付的工作线。</p></div><button class="outline-button" data-tour>从一个项目开始体验 ${icon('arrow')}</button></section>`;}
function workMethods(){const steps=[
 ['业务发现','先查清谁的什么工作值得改善。','客户原话、现状观察与样本','分清事实、推断与待核实','业务目标、证据与调查动作','项目摘要 · 来源入口 · 待确认事项'],
 ['方案设计','确定当前最小、可检查的一段。','已核对问题、约束与可行方案','范围、人机分工、停止与恢复条件','有效范围与验证约定','需求版本 · 客户决定 · 下一检查点'],
 ['数据与系统接入','把约定接成具体系统行为。','资料、接口、权限与实现说明','依赖是否具备，输入输出怎样衔接','固定实现与可运行入口','开发迭代 · 构建版本 · 接入材料'],
 ['概念验证（PoC）','用固定条件检查实际结果。','构建、案例、资料、配置与环境','结果能证明什么，失败要回到哪里','实际输出、差距与修订动作','验证批次 · 失败证据 · 复测行动'],
 ['生产化交付','让获准的使用者能够继续运行。','发布条件、支持责任与运行资料','上线范围、恢复与接手条件是否具备','发布、交接与采用记录','部署与交付 · 采用情况 · 待决定'],
 ['运营迭代','将有来源的反馈变成下一轮改进。','使用反馈、故障与范围变化','改哪一层，影响哪些版本，谁确认','变更、回归检查与复用候选','版本关联 · 进展记录 · 工作回顾']
 ];const p=state.active_project||readableProjects()[0];return `<section class="method-intro card"><div class="pad"><div class="eyebrow">WORK → SOP → WORKSPACE</div><h2>先有工作中的判断，再有工作台里的字段。</h2><p>SOP 是可重复使用的工作步骤。这里用六阶段说明 FDE 怎样推进项目；项目中的具体环节可以往返，继续条件要由成果和证据支持。</p><div class="method-bridge"><span>实际工作与材料</span>${icon('arrow')}<span>人工判断与工作约定</span>${icon('arrow')}<span>记录、视图与管理动作</span></div></div></section><div class="method-grid">${steps.map((a,i)=>`<section class="card method-step"><div class="method-step-head"><span class="method-number">${String(i+1).padStart(2,'0')}</span><div><h2>${h(a[0])}</h2><p>${h(a[1])}</p></div></div><dl><div><dt>输入</dt><dd>${h(a[2])}</dd></div><div><dt>判断</dt><dd>${h(a[3])}</dd></div><div><dt>留下</dt><dd>${h(a[4])}</dd></div></dl><div class="method-support"><span>工作台支持</span><b>${h(a[5])}</b></div></section>`).join('')}</div><section class="card method-bottom"><div><h2>AI 帮助梳理，人负责核对与决定。</h2><p>AI 可以提出流程和更新候选；采用哪些内容、是否取得授权、能否进入下一步，仍回到指定材料与有权角色核对。当前版本未连接模型或生产系统。</p></div>${p?`<button class="primary" data-open-project="${h(p.id)}">打开一个项目看对应记录 ${icon('arrow')}</button>`:''}</section>`;}
function openTour(){const p=readableProjects()[0];show('从总体，走到一次实际推进',`<p>沿一个项目查看三件事。管理动作保存在本机；客户系统的运行、批准和采用仍以证据为准。</p><div class="tour-steps"><button data-view="home"><span>01</span><div><b>先看总体</b><p>找到项目风险、等待事项和下一检查点。</p></div>${icon('arrow')}</button>${p?`<button data-open-project="${h(p.id)}"><span>02</span><div><b>进入项目</b><p>查看业务目标、FDE 环节和已有证据。</p></div>${icon('arrow')}</button><button data-open-project="${h(p.id)}" data-target-view="relations"><span>03</span><div><b>找到版本与行动</b><p>需求与迭代独立管理，更新进展后重新读取。</p></div>${icon('arrow')}</button>`:''}</div><div class="tour-foot"><span>想知道这些页面从哪里来？</span><button class="linked" data-view="methods">看工作方法怎样变成工作台 →</button></div>`,'WORKSPACE WALKTHROUGH');}
function projectTable(){const items=projects().filter(p=>stageFilter==='全部'||p.context?.stage===stageFilter);return `<section class="card">${cardHead('多项目推进','当前阶段与风险由你核对记录')}<div class="project-tools"><div class="pill-row"><button class="filter-chip ${stageFilter==='全部'?'active':''}" data-stage-filter="全部">全部项目</button>${stageFilter!=='全部'?tag(stageFilter,'green'):''}</div><button class="linked" data-connect>＋ 接入项目</button></div><div class="table-wrap"><table class="portfolio-table"><thead><tr><th>项目 / 要解决的问题</th><th>当前 FDE 阶段</th><th>项目风险</th><th>下一检查点</th><th>继续推进</th></tr></thead><tbody>${items.map(p=>{const c=p.context||{};const n=projectItems(p,'tasks').filter(t=>!['已完成','取消'].includes(t.status)).length;return `<tr><td><button class="name-button" data-open-project="${h(p.id)}">${h(p.name)}</button>${p.demo?'<div class="small">独立演练项目</div>':''}<div class="project-goal">${h(c.goal||'业务目标待补充')}</div></td><td>${tag(c.stage||'待确认',c.stage&&c.stage!=='待确认'?'blue':'gray')}</td><td>${tag(c.health||'待确认',toneHealth(c.health))}</td><td>${h(c.next_milestone||'下一检查点待补充')}</td><td>${p.available===false||p.error?`<div class="read-error">暂时无法读取<br>${h(p.error||'请检查项目目录')}</div>`:`<p class="small">${n} 项未完成行动</p><button class="linked" data-open-project="${h(p.id)}">进入项目 →</button>`}</td></tr>`;}).join('')||'<tr><td colspan="5">这个阶段还没有项目。点击“全部项目”返回。</td></tr>'}</tbody></table></div></section>`;}
function globalDecisions(limit){const ds=pendingDecisions();return (limit?ds.slice(0,limit):ds).map(d=>`<div class="management-entry"><div class="task-title"><b>${h(d.name)}</b>${tag(d.status||'待确认','amber')}</div><p>${h(d.project.name)} · ${h(d.decider||'决定角色待确认')}<br>${h(d.scope||'适用范围待补充')}</p><button class="linked" data-open-project="${h(d.project.id)}" data-target-view="decisions">查看决定与依据 →</button></div>`).join('');}
function globalOverview(){const pending=openTasks(),waiting=waitingTasks(),decisions=pendingDecisions();return demoLead()+`<div class="metric-row portfolio-metrics"><div class="metric"><span>已接入项目</span><b>${projects().length}<small>个</small></b></div><div class="metric"><span>待推进的行动</span><b>${pending.length}<small>项</small></b></div><div class="metric"><span>受阻 / 等待跟进</span><b>${waiting.length}<small>项</small></b></div><div class="metric"><span>待确认 / 附条件决定</span><b>${decisions.length}<small>项</small></b></div></div><div class="section-heading"><div><h2>FDE 交付主线</h2><p>按当前关注阶段查看项目；每个阶段都要留下可继续交付的成果。</p></div><button class="linked" data-view="all_projects">全部项目 →</button></div>${stageRail(true)}${projectTable()}<div class="management-grid global-panels"><section class="card">${cardHead('现在从哪一项继续','跨项目 · 未完成行动')}<div class="pad"><div class="action-toolbar"><button class="primary" data-new-task>＋ 新建行动</button><button class="linked" data-view="all_actions">全部行动 →</button></div>${globalTaskRows(pending.slice(0,4))}${pending.length>4?'<button class="linked" data-view="all_actions">查看其余行动 →</button>':''}</div></section><section class="card">${cardHead('等待、阻塞与客户决定')}<div class="pad">${globalTaskRows(waiting.slice(0,2))}${globalDecisions(2)}<button class="linked" data-view="attention">集中跟进 →</button></div></section></div>`;}
function allProjects(){return stageRail(true)+projectTable();}
function allActions(){return `<section class="card">${cardHead('所有项目的行动','状态保存回所属项目')}<div class="pad"><div class="action-toolbar"><button class="primary" data-new-task>＋ 新建行动</button><label class="inline-filter">查看状态<select id="task-filter" aria-label="查看行动状态">${['全部',...statuses].map(s=>`<option ${s===taskFilter?'selected':''}>${s}</option>`).join('')}</select></label></div>${globalTaskRows(allItems('tasks').filter(t=>taskFilter==='全部'||t.status===taskFilter))}</div></section>`;}
function attention(){return `<div class="management-grid"><section class="card">${cardHead('等待与阻塞','点开行动，更新缺口与下一步')}<div class="pad">${globalTaskRows(waitingTasks())}</div></section><section class="card">${cardHead('需要客户继续确认','已附条件确认的事项仍需核对条件')}<div class="pad">${globalDecisions()||empty('没有待确认的决定记录。')}</div></section></div>`;}
function workReview(){return `<section class="card">${cardHead('已有完成记录的行动','完成状态与证据可回到所属项目核对')}<div class="pad">${globalTaskRows(allItems('tasks').filter(t=>t.status==='已完成'))}</div></section><section class="card">${cardHead('各项目最近保存的动作','按项目分组，不推断跨项目发生顺序')}<div class="pad">${readableProjects().map(p=>`<div class="review-project"><button class="name-button" data-open-project="${h(p.id)}" data-target-view="activity">${h(p.name)} →</button>${projectItems(p,'activity').slice(-4).reverse().map(a=>`<div class="activity-item"><b>${h(a.summary||a.type)}</b><p>记录批次 ${h(a.revision??'接入')} · ${h(a.detail||'')}</p></div>`).join('')||empty('尚无保存的动作。')}</div>`).join('')}</div></section>`;}
function projectContext(){const c=state.context||{};return `<section class="card project-summary">${cardHead(state.active_project?.name||'项目摘要','目标、阶段、风险与行动状态分别记录')}<div class="pad"><div class="context-lead"><div><span class="context-label">要解决的业务问题</span><h3>${h(c.goal||'先补充项目目标，让后续动作有共同方向。')}</h3></div><button class="outline-button" data-context>编辑项目摘要</button></div><div class="context-grid"><div><span class="context-label">当前 FDE 阶段</span>${tag(c.stage||'待确认','blue')}</div><div><span class="context-label">项目风险</span>${tag(c.health||'待确认',toneHealth(c.health))}</div><div class="context-checkpoint"><span class="context-label">下一检查点 / 通过条件</span><p>${h(c.next_milestone||'待明确要交付什么、由谁核对，以及何时继续。')}</p></div></div>${stageRail()}<div class="context-outcomes"><div><b>客户采用</b><p>${h(c.adoption||'待补充实际使用、独立运行或客户反馈的证据。')}</p></div><div><b>可复用能力</b><p>${h(c.reuse||'待记录可带到下个项目的组件、方法和适用边界。')}</p></div></div><p class="context-evidence">当前判断的依据：${h(c.evidence||'待补充。阶段不会根据任务数量或文件名称自动推进。')}</p></div></section>`;}
function overview(){const tasks=lists('tasks'),blocked=tasks.filter(t=>['等待他人','等待实现','受阻'].includes(t.status)),completed=tasks.filter(t=>t.status==='已完成');return `<div class="metric-row"><div class="metric"><span>未完成行动</span><b>${tasks.filter(t=>!['已完成','取消'].includes(t.status)).length}<small>项</small></b></div><div class="metric"><span>受阻 / 等待跟进</span><b>${blocked.length}<small>项</small></b></div><div class="metric"><span>有完成记录</span><b>${completed.length}<small>项</small></b></div></div><div class="management-grid"><section class="card">${cardHead('从这几项动作继续','当前项目')}<div class="pad"><div class="action-toolbar"><button class="primary" data-new-task>＋ 新建行动</button><button class="linked" data-view="tasks">全部行动 →</button></div>${taskRows(tasks.filter(t=>!['已完成','取消'].includes(t.status)).slice(0,5))}</div></section><section class="card">${cardHead('把交付证据接完整')}<div class="pad"><div class="management-entry"><b>需求与迭代版本</b><p>${versions().length} 个需求版本，${lists('iterations').length} 个迭代，${builds().length} 个构建记录。</p><button class="linked" data-view="relations">确认关联 / 新增版本 →</button></div><div class="management-entry"><b>验证和客户决定</b><p>${lists('validations').length} 次验证，${lists('decisions').length} 项决定。缺少依据的状态继续保留待确认。</p><button class="linked" data-new-validation>登记一次验证 →</button></div><div class="management-entry"><b>接入候选</b><p>${lists('unmapped_candidates').length} 项目录线索待你确认，不自动视作需求已确认或开发完成。</p><button class="linked" data-view="relations">查看候选 →</button></div></div></section></div>`;}
function taskRows(items){return items.length?`<div class="task-rows">${items.map(t=>`<article class="task-row"><div class="task-title"><b>${h(t.title)}</b>${tag(t.status,t.status==='已完成'?'green':t.status==='进行中'?'blue':'amber')}</div><p>${h(t.owner||'负责人待确认')} · ${(t.requirement_version_ids||[]).map(vname).map(h).join('；')||'未关联需求版本'}${t.due?' · '+h(t.due):''}</p>${t.note?`<div class="task-note">${h(t.note)}</div>`:''}${t.evidence?`<div class="small">结果 / 证据：${h(t.evidence)}</div>`:''}<button class="linked" data-update-task="${h(t.id)}">更新进展 / 状态 →</button></article>`).join('')}</div>`:empty('还没有行动。新建一项有负责人和交付结果的动作。');}
function tasks(){const items=lists('tasks').filter(t=>taskFilter==='全部'||t.status===taskFilter);return `<section class="card">${cardHead('可推进的具体行动','一个行动只维护一份正式状态')}<div class="pad"><div class="action-toolbar"><button class="primary" data-new-task>＋ 新建行动</button><label class="inline-filter">查看状态<select id="task-filter" aria-label="查看行动状态">${['全部',...statuses].map(s=>`<option ${s===taskFilter?'selected':''}>${s}</option>`).join('')}</select></label></div>${taskRows(items)}</div></section>`;}
function candidates(){const c=lists('unmapped_candidates');return `<section class="card">${cardHead('已有目录，等待你确认关联','只按文件位置提出候选')}<div class="pad">${c.length?c.slice(0,60).map((x,i)=>{const path=typeof x==='string'?x:(x.path||'');return `<div class="candidate-row"><div><b>${h(x.name||path.split('/').filter(Boolean).pop()||path)}</b><div class="small">${h(path)}</div></div><button class="outline-button" data-candidate="${i}">确认关联</button></div>`;}).join(''):empty('没有待确认的目录候选。你也可以用“关联已有文件”手动指定。')}</div></section>`;}
function relations(){return `<div class="record-toolbar"><button class="primary" data-new-requirement>＋ 新需求版本</button><button class="outline-button" data-new-iteration>建立开发迭代</button><button class="outline-button" data-new-build>登记构建版本</button><button class="outline-button" data-link-existing>关联已有文件</button></div><section class="card">${cardHead('需求版本 → 迭代 → 构建 → 验证')}<div class="table-wrap"><table><thead><tr><th>需求与版本</th><th>明确纳入的迭代</th><th>固定版本的构建</th><th>记录</th></tr></thead><tbody>${versions().map(v=>{const its=lists('iterations').filter(i=>(i.requirementVersions||[]).includes(v.id)||(i.builds||[]).some(b=>(b.requirementVersions||[]).includes(v.id)));return `<tr><td><b>${h(v.requirement)} · ${h(v.name)}</b><div class="small">${h(v.status)}</div></td><td>${its.map(i=>h(i.name)).join('<br>')||'尚未纳入迭代'}</td><td>${its.flatMap(i=>i.builds||[]).filter(b=>(b.requirementVersions||[]).includes(v.id)).map(b=>h(b.name)).join('<br>')||'尚无构建'}</td><td>${sourceButton(v.path)}</td></tr>`;}).join('')||'<tr><td colspan="4">尚无明确关联。先确认已有目录，或新建需求版本。</td></tr>'}</tbody></table></div></section><section class="card">${cardHead('迭代与固定构建版本')}<div class="pad">${lists('iterations').map(i=>`<div class="management-entry"><b>${h(i.name)} · ${h(i.scopeVersion||'范围版本待补')}</b><p>${h(i.scope||'范围内容待补')}</p><div class="pill-row">${(i.requirementVersions||[]).map(id=>tag(vname(id),'green')).join('')}</div><p>构建：${(i.builds||[]).map(b=>h(b.name)).join('；')||'尚未登记'}</p><div class="line-links">${sourceButton(i.path,'查看迭代范围')}<button class="linked" data-build-for="${h(i.id)}">登记本轮构建 →</button></div></div>`).join('')||empty('尚未建立迭代。')}</div></section>${candidates()}`;}
function validations(){return `<div class="record-toolbar"><button class="primary" data-new-validation>＋ 记录验证结果</button></div><section class="card">${cardHead('每次验证都有明确的版本和条件')}<div class="pad">${lists('validations').map(c=>`<div class="management-entry"><div class="task-title"><b>${h(c.name)}</b>${tag(c.result||c.status||'待核对',/通过|符合/.test(c.result||'')&&!/未通过/.test(c.result||'')?'green':'amber')}</div><p>构建：${h(bname(c.build))}<br>需求：${(c.requirementVersions||[]).map(vname).map(h).join('；')}<br>环境：${h(c.environment)} · 资料：${h(c.dataVersion)} · 配置：${h(c.configVersion)}</p>${c.note?`<p>${h(c.note)}</p>`:''}${c.evidence?`<p>证据：${h(c.evidence)}</p>`:''}${sourceButton(c.path,'查看本次验证记录')}</div>`).join('')||empty('没有验证记录。选择实际检查的构建并记录结果。')}</div></section>`;}
function decisions(){return `<div class="record-toolbar"><button class="primary" data-new-decision>＋ 记录客户决定</button></div><section class="card">${cardHead('决定对象、角色、范围与来源')}<div class="pad">${lists('decisions').map(d=>`<div class="management-entry"><div class="task-title"><b>${h(d.name)}</b>${tag(d.status,'blue')}</div><p>决定人：${h(d.decider)}<br>范围：${h(d.scope)}<br>来源：${h(d.evidence)}</p>${sourceButton(d.path)}</div>`).join('')||empty('尚无客户决定。未回复或未取得批准时保持待确认。')}</div></section>`;}
function delivery(){return `<div class="record-toolbar"><button class="primary" data-new-deployment>登记部署记录</button><button class="outline-button" data-new-delivery>登记交付批次</button></div><section class="card">${cardHead('部署记录','记录实际发生的事，不执行发布命令')}<div class="pad">${lists('deployments').map(r=>`<div class="management-entry"><div class="task-title"><b>${h(r.name)}</b>${tag(r.status,'amber')}</div><p>构建：${h(bname(r.build_id||r.build||r.actualBuild||r.candidateBuild))}<br>环境：${h(r.environment)}<br>依据：${h(r.evidence||'待补')}</p>${sourceButton(r.path)}</div>`).join('')||empty('没有实际部署记录。部署计划不能代替运行和回滚证据。')}</div></section><section class="card">${cardHead('交付批次','版本与范围固定留存')}<div class="pad">${lists('deliveries').map(d=>`<div class="management-entry"><div class="task-title"><b>${h(d.name)}</b>${tag(d.status,'amber')}</div><p>构建：${h(bname(d.build_id||d.build||d.actualBuild))}<br>需求：${(d.requirement_version_ids||d.requirementVersions||[]).map(vname).map(h).join('；')||'待明确'}<br>依据：${h(d.evidence||'待补')}</p>${sourceButton(d.path)}</div>`).join('')||empty('还没有交付批次。发送文件、客户确认与独立运行分别留证据。')}</div></section>`;}
function activity(){return `<section class="card">${cardHead('已落盘的操作','以项目管理记录为准')}<div class="pad">${lists('activity').slice().reverse().map(a=>`<div class="activity-item"><b>${h(a.summary||a.message||a.action||a.type||'管理操作')}</b><p>${h(a.time||a.created_at||a.timestamp||'')} ${a.revision?' · 记录批次 '+h(a.revision):''}</p>${a.detail?`<p>${h(a.detail)}</p>`:''}</div>`).join('')||empty('接入和管理动作保存后会出现在这里。')}</div></section>`;}
function render(){
  document.querySelector('.demo-chip').innerHTML='<i></i>'+(state.runtime?.mode==='demo'?'演示模式':'个人模式');
  document.getElementById('project-nav-context').textContent=state.active_project?.name||'选择一个项目';
  document.querySelectorAll('.nav button').forEach(b=>{b.classList.toggle('active',b.dataset.view===view);if(b.dataset.view===view)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});
  document.querySelector('.current-project>span').textContent=isGlobal()?'工作范围':'当前项目';
  document.getElementById('sidebar-project').textContent=isGlobal()?`${projects().length} 个已接入项目`:(state.active_project?.name||'尚未接入');document.getElementById('sidebar-save').textContent=isGlobal()?'总览汇总各项目已保存的记录。进入项目后继续推进。':projectId()?'管理记录保存在独立用户数据目录，交付材料沿用项目目录。':'从目录预览开始，再确认接入。';
  document.querySelector('label[for="project-picker"]').textContent=isGlobal()?'工作范围':'当前项目';
  document.getElementById('project-picker').innerHTML=`<option value="" ${isGlobal()?'selected':''}>全部项目 · 工作总览</option>`+(state.projects||[]).map(p=>`<option value="${h(p.id)}" ${!isGlobal()&&p.id===projectId()?'selected':''}>${h(p.name)}</option>`).join('')+'<option value="__new_project__">＋ 新建项目…</option><option value="__add_project__">＋ 接入另一个项目…</option>';
  document.querySelectorAll('[data-new-task],[data-record]').forEach(b=>b.disabled=!projects().length&&!projectId());
  const portfolioWarning=portfolioError?`<div class="warning">总览读取未完成：${h(portfolioError)}。请重新读取后再核对。</div>`:projects().some(p=>p.available===false||p.error)?`<div class="warning">有 ${projects().filter(p=>p.available===false||p.error).length} 个项目暂时无法读取，行动与决定统计仅包含可读取的项目。请在全部项目中核对目录位置。</div>`:'';
  let content=header()+portfolioWarning+welcome();if(isGlobal()&&(projects().length||['methods','project_management'].includes(view))){const views={home:globalOverview,all_projects:allProjects,project_management:projectManagement,all_actions:allActions,attention,review:workReview,methods:workMethods};content=header()+portfolioWarning+views[view]()+`<footer class="footer"><span>项目阶段、风险和行动状态分别记录；需求与构建版本保持独立。</span><button class="linked" data-view="project_management">管理多个项目 →</button></footer>`;}else if(projectId()&&!isGlobal()){const views={overview,tasks,relations,validations,decisions,delivery,activity};content=header()+(view==='overview'?projectContext():'')+views[view]()+`<footer class="footer"><span>已连接：${h(state.active_project.root)}<br>管理状态保存到独立 SQLite；需求与构建版本不自动跟随最新版。</span><button class="linked" data-location>查看保存位置 →</button></footer>`;}
  document.getElementById('main').innerHTML=runtimeStrip()+outputWarnings()+content;
}
const input=(name,label,value='',required=true,placeholder='')=>`<label class="form-field">${h(label)}<input aria-label="${h(label)}" name="${h(name)}" value="${h(value)}" ${required?'required':''} maxlength="500" placeholder="${h(placeholder)}"></label>`;
const area=(name,label,value='',required=true)=>`<label class="form-field wide">${h(label)}<textarea aria-label="${h(label)}" name="${h(name)}" rows="3" ${required?'required':''} maxlength="10000">${h(value)}</textarea></label>`;
function select(name,label,options,selected='',required=true){return `<label class="form-field">${h(label)}<select aria-label="${h(label)}" name="${h(name)}" ${required?'required':''}>${options.map(x=>{const value=typeof x==='string'?x:x.value,text=typeof x==='string'?x:x.label;return `<option value="${h(value)}" ${value===selected?'selected':''}>${h(text)}</option>`;}).join('')}</select></label>`;}
function versionChecks(name='requirement_versions',selected=[]){return `<fieldset class="version-checks wide"><legend>关联需求版本</legend>${versions().length?versions().map(v=>`<label><input type="checkbox" name="${h(name)}" value="${h(v.id)}" ${selected.includes(v.id)?'checked':''}>${h(v.requirement)} · ${h(v.name)} <span>${h(v.status||'')}</span></label>`).join(''):'<p>尚无需求版本，先确认关联或新建。</p>'}</fieldset>`;}
function form(type,fields,extra=''){return `<form id="action-form" data-type="${h(type)}"><div class="form-project-context"><span>保存到项目</span><b>${h(state.active_project?.name||'尚未选择')}</b></div><div class="form-grid">${fields}</div>${extra}<div id="form-error" class="form-error" hidden role="alert"></div><div class="form-footer"><p>保存会更新本项目的管理记录；新建版本文件保留原件，已有历史引用不变。</p><button type="submit" class="primary" data-label="保存到本地">保存到本地</button></div></form>`;}
function projectDirectoryList(){
 return projects().map(p=>`<article><div><b>${h(p.name)}</b><p>${h(p.root)}</p>${p.available===false?`<p class="read-error">${h(p.error||'项目目录暂时无法读取')}</p>`:''}</div><div class="project-directory-actions"><button class="outline-button" data-open-project="${h(p.id)}">进入项目</button><button class="linked" data-initialize-project="${h(p.root)}" aria-label="初始化 ${h(p.name)}">补齐初始化文件</button><button class="linked" data-rebind="${h(p.id)}">重新定位</button><button class="linked project-remove" data-remove-project="${h(p.id)}" aria-label="移除 ${h(p.name)}">移除</button></div></article>`).join('');
}
function archivedProjectList(){
 return archivedProjects().map(p=>`<article><div><b>${h(p.name)}</b><p>${h(p.root)}</p><p>项目文件和历史记录已保留${p.archived_at?' · 移除时间：'+h(localTime(p.archived_at)):''}</p></div><button class="outline-button" data-restore-project="${h(p.id)}" aria-label="恢复 ${h(p.name)}">恢复项目</button></article>`).join('');
}
function projectManagement(){
 return `<section class="card">${cardHead('已接入项目 · '+projects().length+' 个','每个项目保留独立的目录、记录和版本关系')}<div class="pad"><div class="action-toolbar project-management-tools"><p>新建项目、补齐标准结构，或接入已有目录。</p><button class="primary" data-create-project>新建项目</button><button class="outline-button" data-initialize-project>项目初始化</button><button class="outline-button" data-connect>＋ 接入项目</button></div><div class="demo-directory-list">${projectDirectoryList()||empty('还没有使用中的项目。可以新建、接入已有目录，或恢复下方已移除的项目。')}</div></div></section><section class="card removed-projects">${cardHead('已移除项目 · '+archivedProjects().length+' 个','不计入当前总览；全部历史保留，可恢复继续工作')}<div class="pad"><div class="demo-directory-list">${archivedProjectList()||empty('没有已移除项目。')}</div></div></section>`;
}
function setProjectDialogBusy(value){
 dialog.querySelectorAll('button,input,select,textarea').forEach(el=>{el.disabled=value||(el.hasAttribute('data-confirm-create-project')&&!projectCreatePreview)||(el.hasAttribute('data-confirm-initialize-project')&&!projectInitializePreview?.can_apply);});
}
function applyProjectState(next){
 const prior=new Map(projects().map(p=>[p.id,p]));
 state=next;
 portfolio={...portfolio,projects:(next.projects||[]).map(p=>{
  const item={...prior.get(p.id),...p};
  if(p.id===next.active_project?.id){for(const key of ['context','requirements','iterations','tasks','validations','decisions','deployments','deliveries','revision','activity'])item[key]=next[key];}
  return item;
 }),archived_projects:next.archived_projects||archivedProjects()};
 lastSave='';
}
function openCreateProject(draft={parent_path:'',name:''}){
 if(busy)return;
 projectCreatePreview=null;
 projectCreateDraft={parent_path:draft.parent_path||'',name:draft.name||''};
 show('新建项目',`<p>新项目将按仓库内的 FDE 项目初始化规范建立交付目录、项目说明和协作约定。选择已有父目录并命名，先预览，再确认创建。</p><form id="create-project-preview-form"><div class="form-grid"><label class="form-field wide">父目录的完整路径<input name="parent_path" aria-label="父目录的完整路径" value="${h(projectCreateDraft.parent_path)}" required maxlength="4096" placeholder="例如 /Users/you/Projects"></label><label class="form-field wide">新项目名称<input name="name" aria-label="新项目名称" value="${h(projectCreateDraft.name)}" required maxlength="100" placeholder="例如 客服知识助手"></label></div><p class="small">已有项目目录请使用“接入已有项目”。新建不会替换同名目录。</p><div id="form-error" class="form-error" hidden role="alert"></div><div class="form-footer"><button class="outline-button" type="button" data-connect>接入已有项目</button><button class="primary" type="submit">预览新项目</button></div></form>`,'CREATE PROJECT');
}
function createProjectReview(value){
 const template=value.template;
 const documents=Array.isArray(value.documents)?value.documents:[];
 const templateReady=template&&['id','name','version','digest','skill_path'].every(key=>typeof template[key]==='string'&&template[key].trim())&&documents.length>0&&documents.every(path=>typeof path==='string'&&path.trim());
 projectCreatePreview=templateReady?value:null;
 const purposes=new Map((Array.isArray(value.folder_purposes)?value.folder_purposes:[]).map(folder=>[folder.path,folder.purpose]));
 const rules=Array.isArray(value.workflow_rules)?value.workflow_rules:[];
 show('确认新建项目',`<p><b>${h(value.name)}</b></p><p class="project-location">${h(value.root)}</p>${templateReady?`<div class="project-template-heading"><span>初始化规范</span><b>${h(template.name)} · ${h(template.version)}</b></div><div class="connect-summary"><b>将创建的标准交付目录</b><ul class="project-folder-list">${(value.folders||[]).map(folder=>`<li><b>${h(folder)}</b>${purposes.get(folder)?`<span>${h(purposes.get(folder))}</span>`:''}</li>`).join('')}</ul><b>将生成的项目协作文件</b><ul class="project-document-list">${documents.map(path=>`<li>${h(path)}</li>`).join('')}</ul><details class="project-template-details"><summary>查看项目初始化约定</summary>${template.summary?`<p>${h(template.summary)}</p>`:''}${rules.length?`<ol>${rules.map(rule=>`<li>${h(rule)}</li>`).join('')}</ol>`:''}<p class="small">规范来源：<code>${h(template.skill_path)}</code><br>模板标识：${h(template.id)} · ${h(template.version)}</p></details><p>确认后建立目录和协作规范，并将项目接入工作台。业务目标、需求、构建与验证结果在工作台后续录入。</p>${(value.warnings||[]).map(w=>`<p>${h(w)}</p>`).join('')}</div>`:''}<div id="form-error" class="form-error" ${templateReady?'hidden':''} role="alert">${templateReady?'':'当前服务尚未加载项目初始化规范。请停止并重新启动当前工作台，再重新预览。'}</div><div class="form-footer"><button class="outline-button" data-edit-create-project>返回修改</button><button class="primary" data-confirm-create-project ${templateReady?'':'disabled'}>确认新建项目</button></div>`,'CREATE REVIEW');
}
async function confirmCreateProject(){
 if(busy||!projectCreatePreview)return;
 busy=true;setProjectDialogBusy(true);
 try{
  const next=await api('/api/projects/create',{preview_token:projectCreatePreview.preview_token});
  applyProjectState(next);projectCreatePreview=null;
  await refreshPortfolio();dialog.close();view=projectId()?'overview':'project_management';render();window.scrollTo(0,0);
  notify(next.save_status==='pending_files'?'项目已登记，目录或文件创建待重试，请按页面提示处理。':'项目已创建，可填写业务目标并安排下一步。',next.save_status==='pending_files');
 }catch(error){formError(error.message);}
 finally{busy=false;setProjectDialogBusy(false);}
}
function openInitializeProject(path=''){
 if(busy)return;
 projectInitializePreview=null;projectInitializePath=path;
 show('项目初始化',`<p>指定项目目录，按 FDE 规范补齐八个交付目录，以及项目说明、协作约定、需求和技术设计的待填写文档。</p><form id="initialize-project-preview-form"><label class="form-field">项目目录的完整路径<input name="path" aria-label="项目目录的完整路径" value="${h(path)}" required maxlength="4096" placeholder="例如 /Users/you/Projects/客户项目"></label><p class="small">可以填写已有目录；项目目录尚不存在时，父目录须已存在。先预览新增和保留清单，确认后仅创建缺少的内容。</p><p class="small">已有目录和文件保留。初始化完成后，可另行接入工作台。</p><div id="form-error" class="form-error" hidden role="alert"></div><div class="form-footer"><button class="outline-button" type="button" data-close-initialize-project>取消</button><button class="primary" type="submit">预览初始化</button></div></form>`,'INITIALIZE PROJECT');
}
function initializationEntries(title,entries,tone=''){
 return `<section class="initialization-group ${tone}"><h3>${h(title)} <span>${entries.length}</span></h3>${entries.length?`<ul>${entries.map(entry=>`<li><span class="initialization-kind">${entry.kind==='directory'?'目录':'文件'}</span><div><span class="initialization-path">${h(entry.path)}</span>${entry.reason?`<p>${h(entry.reason)}</p>`:''}</div></li>`).join('')}</ul>`:'<p class="small">无</p>'}</section>`;
}
function initializationWarnings(value){
 const warnings=Array.isArray(value.warnings)?value.warnings.filter(item=>typeof item==='string'&&item):[];
 return warnings.length?`<div class="warning" role="status">${warnings.map(h).join('<br>')}</div>`:'';
}
function initializeProjectReview(value){
 const entries=Array.isArray(value.entries)?value.entries:[];
 const valid=typeof value.preview_token==='string'&&value.preview_token&&typeof value.root==='string'&&value.root&&entries.length>0&&entries.every(entry=>entry&&typeof entry.path==='string'&&['directory','file'].includes(entry.kind)&&['create','keep','conflict'].includes(entry.status));
 const conflicts=entries.filter(entry=>entry.status==='conflict');
 const canApply=Boolean(valid&&value.can_apply===true&&!conflicts.length);
 projectInitializePath=value.root||projectInitializePath;
 projectInitializePreview=canApply?value:null;
 const error=!valid?'初始化预览信息不完整，请重新预览或重新启动当前工作台。':conflicts.length?'存在路径冲突，请核对清单后重新预览。现有内容未改动。':!canApply?'当前目录无法初始化，请核对提示后重新预览。':'';
 show('确认项目初始化',`<p><b>${h(value.name||'项目')}</b></p><p class="project-location">${h(projectInitializePath)}</p>${value.template?.name?`<div class="project-template-heading"><span>初始化规范</span><b>${h(value.template.name)} · ${h(value.template.version)}</b></div>`:''}<p>只补齐缺少的目录和文件，保留全部已有内容。</p>${initializationWarnings(value)}${conflicts.length?initializationEntries('需要处理的冲突',conflicts,'is-conflict'):''}${initializationEntries('将新增',entries.filter(entry=>entry.status==='create'),'is-create')}${initializationEntries('已有，保留',entries.filter(entry=>entry.status==='keep'))}${value.note?`<p class="small">${h(value.note)}</p>`:''}<div id="form-error" class="form-error" ${error?'':'hidden'} role="alert">${h(error)}</div><div class="form-footer project-import-footer"><button class="outline-button" data-edit-initialize-project>返回修改路径</button><button class="outline-button" data-preview-initialize-project>重新预览</button><button class="primary" data-confirm-initialize-project ${canApply?'':'disabled'}>确认初始化</button></div>`,'INITIALIZE REVIEW');
}
async function previewInitializeProject(path){
 if(busy)return;
 projectInitializePreview=null;projectInitializePath=path;
 busy=true;setProjectDialogBusy(true);
 try{initializeProjectReview(await api('/api/projects/initialize-preview',{path}));}
 catch(error){formError(error.message);}
 finally{busy=false;setProjectDialogBusy(false);}
}
function initializeProjectResult(value){
 const created=Array.isArray(value.created)?value.created:[];
 const kept=Array.isArray(value.kept)?value.kept:[];
 const errors=Array.isArray(value.errors)?value.errors:[];
 const complete=['initialized','unchanged'].includes(value.status)&&!errors.length;
 const title=complete?(value.status==='unchanged'?'项目结构已齐全':'项目初始化完成'):'项目初始化尚未完成';
 projectInitializePreview=null;projectInitializePath=value.root||projectInitializePath;
 const existing=projects().find(project=>project.root===projectInitializePath);
 show(title,`<p><b>${h(value.name||'项目')}</b></p><p class="project-location">${h(projectInitializePath)}</p><p>${complete?(value.status==='unchanged'?'所有目录和文件均已存在，本次未创建或修改内容。':`已新增 ${created.length} 项，保留已有 ${kept.length} 项。`):'本次已生成的内容保留。请核对失败项，再重新预览补齐剩余内容。'}</p>${initializationWarnings(value)}${created.length?initializationEntries('本次已新增',created.map(path=>({path,kind:path.endsWith('.md')||path.endsWith('.html')?'file':'directory'})),'is-create'):''}${kept.length?`<details class="initialization-kept"><summary>查看保留的 ${kept.length} 项</summary>${initializationEntries('已有，保留',kept.map(path=>({path,kind:path.endsWith('.md')||path.endsWith('.html')?'file':'directory'})))}</details>`:''}${errors.length?initializationEntries('未完成',errors.map(item=>({path:item.path,reason:item.error,kind:'file'})),'is-conflict'):''}${value.note?`<p class="small">${h(value.note)}</p>`:''}<div id="form-error" class="form-error" hidden role="alert"></div><div class="form-footer project-import-footer"><button class="outline-button" data-close-initialize-project>关闭</button><button class="outline-button" data-preview-initialize-project>重新预览</button>${complete?(existing?`<button class="primary" data-open-project="${h(existing.id)}">进入项目</button>`:'<button class="primary" data-connect-initialized-project>接入此项目</button>'):''}</div>`,'INITIALIZE RESULT');
}
async function confirmInitializeProject(){
 if(busy||!projectInitializePreview?.can_apply)return;
 busy=true;setProjectDialogBusy(true);
 try{
  const value=await api('/api/projects/initialize',{preview_token:projectInitializePreview.preview_token});
  initializeProjectResult(value);setProjectDialogBusy(true);
  let refreshError='';
  try{await refreshPortfolio();refreshError=portfolioError;}
  catch(error){refreshError=error.message;}
  if(refreshError){
   const warnings=Array.isArray(value.warnings)?value.warnings:[];
   initializeProjectResult({...value,warnings:[...warnings,'初始化结果已保留；工作台项目列表暂未刷新：'+refreshError+'。关闭窗口后可点击“重新读取”。']});
  }else initializeProjectResult(value);
 }catch(error){projectInitializePreview=null;formError(error.message+'。请重新预览后核对。');}
 finally{busy=false;setProjectDialogBusy(false);}
}
function openRemoveProject(id){
 if(busy)return;
 const project=projects().find(p=>p.id===id);
 if(!project||!Number.isInteger(project.revision)){notify('请重新读取项目管理，再移除所选项目。',true);return;}
 projectRemovalTarget={...project};
 show('从工作台移除项目',`<p>将移除 <b>${h(project.name)}</b>：</p><p class="project-location">${h(project.root)}</p><div class="project-removal-note"><p>项目将从当前总览、项目选择器和跨项目行动中移除。</p><p><b>项目文件与全部历史记录保留，可在“项目管理 → 已移除项目”恢复。</b></p></div><div id="form-error" class="form-error" hidden role="alert"></div><div class="form-footer"><button class="outline-button" data-cancel-project-removal>保留项目</button><button class="outline-button project-remove" data-confirm-remove-project>确认移除项目</button></div>`,'REMOVE PROJECT');
}
async function removeProject(){
 if(busy||!projectRemovalTarget)return;
 busy=true;setProjectDialogBusy(true);
 const target=projectRemovalTarget;
 try{
  const next=await api('/api/projects/remove',{project_id:target.id,revision:target.revision});
  applyProjectState(next);await refreshPortfolio();dialog.close();projectRemovalTarget=null;view='project_management';render();window.scrollTo(0,0);
  notify('已从工作台移除“'+target.name+'”，文件和历史记录已保留，可在下方恢复。');
 }catch(error){formError(error.message+(error.status===409?'。请核对提示；记录已变化时关闭窗口并重新读取。':''));}
 finally{busy=false;setProjectDialogBusy(false);}
}
async function restoreProject(id,button){
 if(busy)return;
 const target=archivedProjects().find(p=>p.id===id);
 if(!target||!Number.isInteger(target.revision)){notify('请重新读取已移除项目列表，再恢复所选项目。',true);return;}
 busy=true;button.disabled=true;
 try{
  const next=await api('/api/projects/restore',{project_id:target.id,revision:target.revision});
  applyProjectState(next);await refreshPortfolio();if(dialog.open)dialog.close();view='project_management';render();window.scrollTo(0,0);
  notify('已恢复“'+target.name+'”，原有记录和版本关系继续保留。');
 }catch(error){notify(error.message+(error.status===409?'。请重新读取后核对。':''),true);}
 finally{busy=false;button.disabled=false;dialog.querySelector('.dialog-close').disabled=false;}
}
function openConnect(targetId=null,initialPaths=''){
 if(busy)return;preview=null;rebindTarget=targetId;
 if(targetId){show('重新定位项目目录',`<p>为此项目指定新目录，保留对象标识和固定版本关系。</p><form id="preview-form"><label class="form-field">项目目录的完整路径<input name="path" required maxlength="4096" placeholder="例如 /Users/you/Projects/客户项目"></label><div id="form-error" class="form-error" hidden role="alert"></div><div class="form-footer"><p>将核对已有需求、迭代与证据的相对路径。</p><button class="primary" type="submit">预览新位置</button></div></form>`,'RELOCATE PROJECT');return;}
 projectImport=[];
 show('接入更多项目',`<p>已接入 <b>${projects().length}</b> 个项目，可以继续添加。每行填写一个具体项目目录；可以一次预览多个项目，之后勾选确认。</p><form id="project-import-form"><label class="form-field">项目目录路径（每行一个）<textarea name="paths" aria-label="项目目录路径（每行一个）" rows="5" required maxlength="82000" placeholder="/Users/you/Projects/项目A&#10;/Users/you/Projects/项目B">${h(initialPaths)}</textarea></label><p class="small">每个项目需包含“02需求”或“04开发情况”。最多一次预览 20 个；只检查填写的目录，不扫描其他项目。合同和发票正文不读取。</p><div id="form-error" class="form-error" hidden role="alert"></div><div class="form-footer"><p>已有项目及其记录会保留。旧版管理记录.json 仍需先迁移。</p><button class="primary" type="submit">预览这些项目</button></div></form>`,'ADD PROJECTS');
}
function importReview(){
 const added=projectImport.filter(p=>p.status==='connected').length;
 const known=projectImport.filter(p=>p.status==='existing').length;
 const selectable=projectImport.some(p=>p.value&&['ready','error'].includes(p.status));
 show('逐项确认接入项目',`<p>本次 ${projectImport.length} 个目录；已接入 ${added} 个，已有 ${known} 个。每个项目独立处理，失败项会保留错误提示，已成功的项目不受影响。</p><div class="project-import-list">${projectImport.map((p,i)=>`<article class="project-import-row"><div class="project-import-choice">${p.value&&['ready','error'].includes(p.status)?`<input type="checkbox" aria-label="接入 ${h(p.value.name)}" name="connect-project" value="${i}" checked>`:''}<div><b>${h(p.value?.name||p.path.split('/').pop())}</b><p>${h(p.value?.root||p.path)}</p><p>${p.status==='connected'?'已成功接入':p.status==='existing'?'已在工作台中，无需重复接入':p.error?h(p.error):`预览成功 · ${p.value.tree.length} 个目录 / 文件条目`}</p>${p.value?(p.value.warnings||[]).map(w=>`<p class="read-error">${h(w)}</p>`).join(''):''}</div></div>${p.project_id?`<button class="linked" data-open-project="${h(p.project_id)}">进入项目 →</button>`:''}</article>`).join('')}</div><p class="small">接入只登记 SQLite；原有目录和记录不会被替换。需求和迭代候选需在各项目中另行核对。</p><div id="form-error" class="form-error" hidden role="alert"></div><div class="form-footer project-import-footer"><button class="outline-button" data-edit-project-paths>修改路径 / 重新预览</button><button class="outline-button" data-connect>继续接入其他项目</button>${selectable?'<button class="primary" data-confirm-projects>确认接入选中的项目</button>':'<button class="primary" data-view="project_management">查看项目管理</button>'}</div>`,'PROJECT REVIEW');
}
async function previewProjects(paths){
 const results=await Promise.allSettled(paths.map(path=>api('/api/preview',{path})));
 projectImport=results.map((result,i)=>{if(result.status==='rejected')return {path:paths[i],status:'error',error:result.reason.message};const value=result.value;const existing=projects().find(p=>p.root===value.root);return {path:paths[i],value,status:existing?'existing':'ready',project_id:existing?.id};});
 importReview();
}
async function connectProjects(){
 if(busy)return;const selected=[...dialog.querySelectorAll('[name="connect-project"]:checked')].map(el=>projectImport[Number(el.value)]);
 if(!selected.length){formError('请至少勾选一个待接入项目。');return;}
 busy=true;dialog.querySelectorAll('button,input').forEach(el=>el.disabled=true);let added=0;
 try{for(const item of selected){try{state=await api('/api/connect',{preview_token:item.value.preview_token,name:item.value.name});item.status='connected';item.project_id=state.active_project.id;item.error='';added++;}catch(error){item.status='error';item.error=error.message;}}await refreshPortfolio();view='project_management';lastSave='';render();importReview();const errors=selected.filter(p=>p.status==='error').length;notify(`已接入 ${added} 个项目，现有项目已保留${errors?'；'+errors+' 个项目未接入，请核对提示':''}。`,errors>0);}finally{busy=false;dialog.querySelector('.dialog-close').disabled=false;}
}
function previewView(value){preview=value;const root=value.root||value.path;const candidates=value.candidates||value.unmapped_candidates||[];show(rebindTarget?'确认项目新位置':'确认接入范围',`<p><b>${h(value.name||root?.split('/').pop()||'项目')}</b><br>${h(root)}</p><div class="connect-summary"><b>预览结果</b><p>${(value.tree||[]).length} 个目录 / 文件条目，${candidates.length} 项需求或迭代候选。候选不自动成为已确认需求或已完成开发。</p><b>将使用的管理记录位置</b><ul>${(Array.isArray(value.will_create)?value.will_create:[value.will_create||'SQLite 管理记录与用户数据目录下的导出阅读稿']).map(x=>`<li>${h(typeof x==='string'?x:JSON.stringify(x))}</li>`).join('')}</ul><p>原有项目状态 JSON、需求原件和历史版本不覆盖。</p>${(value.warnings||[]).map(x=>`<p>${h(x)}</p>`).join('')}</div><div id="form-error" class="form-error" hidden role="alert"></div><div class="form-footer"><button class="outline-button" ${rebindTarget?`data-rebind="${h(rebindTarget)}"`:"data-connect"}>返回修改路径</button><button class="primary" data-confirm-connect>${rebindTarget?"确认重新定位":"确认接入项目"}</button></div>`,'CONNECT REVIEW');}
function openTask(){if(!requireProject())return;show('新建推进动作',form('create_task',input('title','具体要做什么','',true,'例如：复现政策冲突并保留两个来源')+input('owner','唯一负责人')+select('status','当前状态',statuses.filter(x=>x!=='已完成'),'待处理')+input('due','期限或业务节点','',false,'没有约定就留空')+versionChecks('requirement_version_ids')+select('iteration_id','关联开发迭代',[{value:'',label:'暂不关联'},...lists('iterations').map(i=>({value:i.id,label:i.name}))],'',false)+area('note','要交付什么 / 当前已知情况','',false)),'CREATE ACTION');}
function openTaskUpdate(id){const t=lists('tasks').find(x=>x.id===id);if(!t)return;show('更新进展：'+t.title,form('update_task',`<input type="hidden" name="task_id" value="${h(t.id)}">`+select('status','更新后的状态',statuses,statuses.includes(t.status)?t.status:'待处理')+area('note','这次推进了什么、还缺什么',t.note||'',true)+area('evidence','完成结果 / 证据位置',t.evidence||'',false),'<p class="small">完成时写清实际结果和可追溯证据；记录进展不等于客户批准或项目验收。</p>'),'UPDATE PROGRESS');}
function openContext(){if(!requireProject())return;const c=state.context||{};show('编辑项目摘要',form('update_context',area('goal','要解决的业务问题',c.goal||'')+select('stage','当前 FDE 阶段',['待确认',...stages],c.stage||'待确认')+select('health','当前项目风险',['待确认','平稳','需关注','受阻'],c.health||'待确认')+area('next_milestone','下一检查点 / 交付物 / 核对人',c.next_milestone||'',false)+area('adoption','客户实际采用情况与待核实项',c.adoption||'',false)+area('reuse','可复用成果与适用边界',c.reuse||'',false)+area('evidence','当前阶段与风险判断的依据',c.evidence||'',false),'<p class="small">明确阶段或风险判断时需填写依据。记录当前主要关注的阶段；其它阶段的完成情况继续由具体成果和证据核对。</p>'),'PROJECT CONTEXT');}
function openStage(stage){const i=stages.indexOf(stage);if(i<0||!requireProject())return;const c=state.context||{};const targets=['relations','relations','relations','validations','delivery','delivery','overview'];const descriptions=['从客户近期实例核对问题、边界、验收要点与决定权限。','保留技术方案、系统接口、取舍与本轮约束，把调查所得交给实现。','固定本轮需求与迭代范围，登记具体实现和运行入口。','针对固定构建和相同条件核对真实输出，复现失败并解除阻塞。','确认目标环境、发布范围、运行核对和恢复依据。','核对客户实际使用、独立运行与反馈；上线记录只提供其中一部分依据。','记录下个项目能复用什么、适用边界和仍需验证的条件。'];let evidence='';if(i<2)evidence=versions().map(v=>`<div class="management-entry"><b>${h(v.requirement)} · ${h(v.name)}</b><p>${h(v.status)}</p>${sourceButton(v.path)}</div>`).join('');if(i===1){const designPaths=[['04开发情况/技术策略与系统设计.md','查看技术策略与系统设计'],['03接口文档','查看接口与设计材料目录']].filter(([path])=>lists('tree').some(entry=>entry.path===path));evidence=`<div class="line-links">${designPaths.map(([path,label])=>sourceButton(path,label)).join('')}</div>`+evidence;}if(i===2)evidence=lists('iterations').map(it=>`<div class="management-entry"><b>${h(it.name)}</b><p>${h(it.scope||'范围待补')}<br>构建：${(it.builds||[]).map(b=>h(b.name)).join('；')||'尚无构建'}</p>${sourceButton(it.path)}</div>`).join('');if(i===3)evidence=lists('validations').map(v=>`<div class="management-entry"><b>${h(v.name)}</b> ${tag(v.result||v.status||'待核对','amber')}<p>构建：${h(bname(v.build))}<br>${h(v.evidence||v.note||'实际运行证据待补充')}</p>${sourceButton(v.path)}</div>`).join('');if(i===4)evidence=lists('deployments').map(d=>`<div class="management-entry"><b>${h(d.name)}</b> ${tag(d.status,'amber')}<p>${h(d.environment)}<br>${h(d.evidence||'实际运行与恢复依据待补充')}</p>${sourceButton(d.path)}</div>`).join('');if(i===5||i===6)evidence=`<div class="task-note">${h((i===5?c.adoption:c.reuse)||'尚未记录实际结果。请补充结果、依据及待核实项。')}</div><button class="linked" data-context>补充项目摘要与依据 →</button>`;show(stage,`<p>${h(descriptions[i])}</p><h3>已有材料与记录</h3>${evidence||empty('还没有关联的记录，可从下方入口继续补齐。')}<h3>下一检查点</h3><p>${h(c.next_milestone||'待在项目摘要中明确交付物、核对人和继续条件。')}</p><div class="line-links"><button class="primary" data-view="${targets[i]}">进入相关项目记录 →</button><button class="outline-button" data-new-task>新建推进动作</button></div><p class="small">可以回到前面任何环节补调查或修订实现；当前阶段不代表其余环节已经完成。</p>`,'FDE DELIVERY LINE');}
async function selectProject(id,target='overview'){state=await api('/api/select',{project_id:id});lastSave='';view=target;render();window.scrollTo(0,0);}
function chooseActionProject(action){const ps=readableProjects();if(!isGlobal()&&projectId())return action==='task'?openTask():openRecordMenu();if(!ps.length)return openConnect();if(ps.length===1){return selectProject(ps[0].id).then(()=>action==='task'?openTask():openRecordMenu()).catch(e=>notify(e.message,true));}show('先选择动作所属项目',`<p>管理动作会保存回你选择的项目。</p><div class="record-menu">${ps.map(p=>`<button data-action-project="${h(p.id)}" data-project-action="${action}"><b>${h(p.name)}</b><span>${h(p.context?.goal||'项目目标待补充')}</span></button>`).join('')}</div>`,'SELECT PROJECT');}
function openRequirement(existing){if(!requireProject())return;show(existing?'关联已有需求版本':'新建需求版本',form(existing?'link_requirement':'create_requirement',input('name','需求名称',existing?.name||'')+input('version','独立版本名称',existing?(existing.version?.startsWith('待确认')?'':existing.version||''):'v1')+(existing?input('path','现有文件或版本目录',existing.path||''):'')+input('status','当前确认状态','待确认')+area('summary','本版本的范围与验收要点')),'REQUIREMENT VERSION');}
function openIteration(existing){if(!requireProject())return;show(existing?'关联已有开发迭代':'建立开发迭代',form(existing?'link_iteration':'create_iteration',input('name','迭代名称',existing?.name||'')+input('scope_version','本轮范围版本',existing?(existing.version||''):'v1')+(existing?input('path','现有迭代目录或文件',existing.path||''):'')+versionChecks()+area('scope','本轮要实现什么、哪些暂不覆盖')),'ITERATION SCOPE');}
function openBuild(iterationId='',existing){if(!requireProject())return;if(!lists('iterations').length){notify('先建立或关联一个开发迭代。',true);return;}const selected=lists('iterations').find(i=>i.id===iterationId)||lists('iterations')[0];show(existing?'关联已有构建版本':'登记构建版本',form(existing?'link_build':'create_build',select('iteration_id','所属迭代',lists('iterations').map(i=>({value:i.id,label:i.name})),selected.id)+input('name','构建 / 实现版本名称',existing?.name||'')+(existing?input('path','已有实现记录或构建路径',existing.path||''):'')+versionChecks('requirement_versions',selected.requirementVersions||[])+area('summary','本版本改动、代码位置与运行方式')),'BUILD VERSION');}
function openValidation(){if(!requireProject())return;if(!builds().length){notify('先登记具体构建版本，再记录针对它的验证。',true);return;}const b=builds()[0];show('记录一次验证',form('record_validation',input('name','验证名称')+select('build_id','本次检查的构建',builds().map(x=>({value:x.id,label:x.iteration+' · '+x.name})),b.id)+versionChecks('requirement_version_ids',b.requirementVersions||[])+input('environment','实际验证环境')+input('data_version','输入资料版本')+input('config_version','配置版本')+select('result','人工核对结论',['未运行','未通过','通过'],'未运行')+area('evidence','实际输出、运行记录或证据位置（未运行时可留空）','',false)+area('note','发现什么、下一步做什么','',false),'<label class="check-line"><input type="checkbox" name="actual_run" value="true">我已实际运行本次构建，并核对未经人工修改的输出。只有这样才能记录为通过。</label>'),'VALIDATION RECORD');}
function openDecision(){if(!requireProject())return;show('记录客户决定',form('record_decision',input('name','要决定什么')+select('status','决定状态',['待确认','已确认','不通过','附条件确认'],'待确认')+input('decider','决定人或待确认角色')+area('scope','适用范围与条件')+area('evidence','确认来源或当前待补依据')),'CUSTOMER DECISION');}
function openDeployment(){if(!requireProject())return;if(!builds().length){notify('先登记构建版本。',true);return;}show('登记部署记录',form('record_deployment',input('name','发布 / 部署记录名称')+select('build_id','对应构建版本',builds().map(b=>({value:b.id,label:bname(b.id)})))+input('environment','目标 / 实际环境')+select('status','当前部署状态',['计划','未部署','已部署','已回滚'],'计划')+area('evidence','批准范围、运行核对与恢复依据')),'DEPLOYMENT RECORD');}
function openDelivery(){if(!requireProject())return;if(!builds().length){notify('先登记构建版本。',true);return;}const b=builds()[0];show('登记交付批次',form('record_delivery',input('name','交付批次名称')+select('build_id','本批次固定构建',builds().map(x=>({value:x.id,label:x.name})),b.id)+versionChecks('requirement_version_ids',b.requirementVersions||[])+select('status','交付状态',['待组包','已提交','客户已确认'],'待组包')+area('evidence','交付清单、确认与运行交接依据')),'DELIVERY BATCH');}
function openRecordMenu(){if(!requireProject())return;show('新增一项项目记录',`<div class="record-menu"><button data-new-requirement><b>需求版本</b><span>调查、范围与验收要点</span></button><button data-new-iteration><b>开发迭代</b><span>固定本轮覆盖的需求版本</span></button><button data-new-build><b>构建版本</b><span>实现、代码与运行入口</span></button><button data-new-validation><b>验证记录</b><span>固定案例与实际输出</span></button><button data-new-decision><b>客户决定</b><span>有权角色、范围与依据</span></button><button data-new-deployment><b>部署记录</b><span>版本、环境、发布和恢复</span></button><button data-new-delivery><b>交付批次</b><span>固定范围与客户接手证据</span></button><button data-link-existing><b>关联已有文件</b><span>保留原目录，不重建历史材料</span></button></div>`);}
function openLink(candidate){show('确认已有材料的关联方式',`<p>路径只负责定位材料，范围和版本关系由你确认。</p><form id="link-choice"><div class="form-grid">${select('kind','这是什么记录',[{value:'requirement',label:'需求版本'},{value:'iteration',label:'开发迭代'},{value:'build',label:'构建版本'}],candidate?.kind||'requirement')}${input('path','现有文件或目录路径',candidate?.path||'')}${input('name','业务名称',candidate?.name||'')}${input('version','版本名称',candidate?.version?.startsWith('待确认')?'':candidate?.version||'',false)}</div><div class="form-footer"><p>仅新增关联，不修改现有材料正文。</p><button class="primary" type="submit">继续核对关系</button></div></form>`,'LINK EXISTING FILE');}
async function openFile(path){try{const value=await api('/api/file?project_id='+encodeURIComponent(projectId())+'&path='+encodeURIComponent(path));show(path.split('/').pop(),`<p class="small">${h(value.path||path)}</p><pre class="source-preview">${h(value.content||'')}</pre>`,'LOCAL PROJECT FILE');}catch(error){notify(error.message,true);}}
function locationInfo(){const r=state.runtime||portfolio.runtime||{};show('数据位置与恢复入口',`<p><b>用户数据目录：</b>${h(r.data_root||'读取中')}</p><p><b>管理主存：</b>workbench.sqlite3<br><b>当前项目原件：</b>${h(state.active_project?.root||'尚未接入')}</p><p>新需求、迭代和构建会在项目目录建立独立文件；管理状态保存后，若文件输出失败，页面会显示待重试。旧 JSON 是迁移原件，导出阅读稿不接受回写。</p><p>备份包含数据库、托管附件和托管项目副本。外部项目原件需另行备份。恢复命令只接受尚不存在的新目标目录。</p><button class="outline-button" data-backup>创建并校验备份</button><div id="backup-result" role="status"></div>`,'LOCAL DATA');}

document.addEventListener('click',async event=>{
 const b=event.target.closest('button');if(!b)return;
 if(b.classList.contains('dialog-close')){if(!busy)dialog.close();return;}
 if(b.dataset.view){if(!projectId()&&!globalViews.includes(b.dataset.view)){chooseActionProject('record');return;}view=b.dataset.view;if(view==='home')stageFilter='全部';if(dialog.open)dialog.close();render();window.scrollTo(0,0);return;}
 if(b.dataset.stageFilter){stageFilter=b.dataset.stageFilter;view='all_projects';render();return;}
 if(b.dataset.openProject){if(dialog.open)dialog.close();try{await selectProject(b.dataset.openProject,b.dataset.targetView||'overview');}catch(e){notify(e.message,true);}return;}
 if(b.dataset.projectTask){try{await selectProject(b.dataset.projectTask,'tasks');openTaskUpdate(b.dataset.taskId);}catch(e){notify(e.message,true);}return;}
 if(b.dataset.actionProject){try{await selectProject(b.dataset.actionProject);if(b.dataset.projectAction==='task')openTask();else openRecordMenu();}catch(e){notify(e.message,true);}return;}
 if(b.hasAttribute('data-context'))return openContext();
 if(b.dataset.fdeStage)return openStage(b.dataset.fdeStage);
 if(b.hasAttribute('data-tour'))return openTour();
 if(b.hasAttribute('data-confirm-projects'))return connectProjects();
 if(b.hasAttribute('data-edit-project-paths'))return openConnect(null,projectImport.map(p=>p.path).join('\n'));
 if(b.hasAttribute('data-initialize-project'))return openInitializeProject(b.dataset.initializeProject||'');
 if(b.hasAttribute('data-edit-initialize-project'))return openInitializeProject(projectInitializePath);
 if(b.hasAttribute('data-preview-initialize-project'))return previewInitializeProject(projectInitializePath);
 if(b.hasAttribute('data-confirm-initialize-project'))return confirmInitializeProject();
 if(b.hasAttribute('data-close-initialize-project')){if(!busy)dialog.close();return;}
 if(b.hasAttribute('data-connect-initialized-project'))return openConnect(null,projectInitializePath);
 if(b.hasAttribute('data-create-project'))return openCreateProject();
 if(b.hasAttribute('data-edit-create-project'))return openCreateProject(projectCreateDraft);
 if(b.hasAttribute('data-confirm-create-project'))return confirmCreateProject();
 if(b.dataset.removeProject)return openRemoveProject(b.dataset.removeProject);
 if(b.hasAttribute('data-cancel-project-removal')){if(!busy)dialog.close();return;}
 if(b.hasAttribute('data-confirm-remove-project'))return removeProject();
 if(b.dataset.restoreProject)return restoreProject(b.dataset.restoreProject,b);
 if(b.hasAttribute('data-connect'))return openConnect();
 if(b.dataset.rebind)return openConnect(b.dataset.rebind);
 if(b.hasAttribute('data-retry-exports')){if(busy)return;busy=true;try{state=await api('/api/retry-exports',{project_id:projectId()});render();notify(state.save_status==='pending_files'?'仍有文件输出待重试，请核对提示。':'文件输出已完成。',state.save_status==='pending_files');}catch(e){notify(e.message,true);}finally{busy=false;}return;}
 if(b.hasAttribute('data-backup')){if(busy)return;busy=true;b.disabled=true;try{const value=await api('/api/backup',{});document.getElementById('backup-result').textContent='备份已校验：'+value.backup;}catch(e){formError(e.message);}finally{busy=false;b.disabled=false;}return;}
 if(b.hasAttribute('data-demo')){if(busy)return;busy=true;b.disabled=true;try{state=await api('/api/demo',{});dialog.close();view='home';await refreshPortfolio();render();notify('演示副本已载入，可以保存管理动作。');}catch(e){formError(e.message);}finally{busy=false;b.disabled=false;}return;}
 if(b.hasAttribute('data-confirm-connect')){if(busy||!preview)return;busy=true;b.disabled=true;try{state=await api(rebindTarget?'/api/rebind':'/api/connect',rebindTarget?{project_id:rebindTarget,preview_token:preview.preview_token}:{preview_token:preview.preview_token,name:preview.name});dialog.close();view='relations';await refreshPortfolio();render();notify('项目目录已登记。请确认已有需求和迭代的版本关系。');}catch(e){formError(e.message);}finally{busy=false;b.disabled=false;}return;}
 if(b.hasAttribute('data-record'))return chooseActionProject('record');if(b.hasAttribute('data-new-task'))return chooseActionProject('task');if(b.dataset.updateTask)return openTaskUpdate(b.dataset.updateTask);
 if(b.hasAttribute('data-new-requirement'))return openRequirement();if(b.hasAttribute('data-new-iteration'))return openIteration();if(b.hasAttribute('data-new-build'))return openBuild();if(b.dataset.buildFor)return openBuild(b.dataset.buildFor);
 if(b.hasAttribute('data-new-validation'))return openValidation();if(b.hasAttribute('data-new-decision'))return openDecision();if(b.hasAttribute('data-new-deployment'))return openDeployment();if(b.hasAttribute('data-new-delivery'))return openDelivery();
 if(b.hasAttribute('data-link-existing'))return openLink();if(b.dataset.candidate!==undefined){const candidate=lists('unmapped_candidates')[Number(b.dataset.candidate)];return openLink(typeof candidate==='string'?{path:candidate}:candidate);}
 if(b.dataset.file)return openFile(b.dataset.file);if(b.hasAttribute('data-location'))return locationInfo();
 if(b.hasAttribute('data-reload')){try{await loadProject(projectId());notify('已从 SQLite 重新读取。');}catch(e){notify(e.message,true);}}
});
document.addEventListener('submit',async event=>{
 const f=event.target;if(!(f instanceof HTMLFormElement))return;event.preventDefault();const fd=new FormData(f);
 if(f.id==='initialize-project-preview-form'){
  if(busy)return;
  const path=String(fd.get('path')||'').trim().replace(/^(["'])(.*)\1$/,'$2');
  if(!path){formError('请填写项目目录的完整路径。');return;}
  await previewInitializeProject(path);return;
 }
 if(f.id==='create-project-preview-form'){
  if(busy)return;
  projectCreateDraft={parent_path:String(fd.get('parent_path')).trim(),name:String(fd.get('name')).trim()};
  if(!projectCreateDraft.parent_path||!projectCreateDraft.name){formError('请填写父目录的完整路径和新项目名称。');return;}
  busy=true;setProjectDialogBusy(true);
  try{createProjectReview(await api('/api/projects/create-preview',projectCreateDraft));}
  catch(error){formError(error.message);}
  finally{busy=false;setProjectDialogBusy(false);}
  return;
 }
 if(f.id==='project-import-form'){if(busy)return;const paths=[...new Set(String(fd.get('paths')).split(/\r?\n/).map(p=>p.trim().replace(/^(["'])(.*)\1$/,'$2')).filter(Boolean))];if(!paths.length||paths.length>20||paths.some(p=>p.length>4096)){formError('请填写 1–20 个具体项目路径，每行一个，每个路径不超过 4096 字符。');return;}busy=true;const b=f.querySelector('button[type="submit"]');b.disabled=true;try{await previewProjects(paths);}catch(error){formError(error.message);}finally{busy=false;b.disabled=false;}return;}
 if(f.id==='preview-form'){if(busy)return;busy=true;const b=f.querySelector('button[type="submit"]');b.disabled=true;try{previewView(await api('/api/preview',{path:String(fd.get('path')).trim()}));}catch(e){formError(e.message);}finally{busy=false;b.disabled=false;}return;}
 if(f.id==='link-choice'){const entry={path:String(fd.get('path')),name:String(fd.get('name')),version:String(fd.get('version')||'')};if(fd.get('kind')==='iteration')openIteration(entry);else if(fd.get('kind')==='build')openBuild('',entry);else openRequirement(entry);return;}
 if(f.id!=='action-form')return;const payload={};for(const [key,value] of fd.entries()){if(['requirement_versions','requirement_version_ids'].includes(key))continue;payload[key]=String(value).trim();}
 for(const key of ['requirement_versions','requirement_version_ids'])if(f.querySelector(`[name="${key}"]`))payload[key]=fd.getAll(key).map(String);
 if(payload.status==='已完成'&&(!payload.note||!payload.evidence)){formError('完成前请填写实际结果和可追溯的证据位置。');return;}
 if(f.dataset.type==='record_validation'){payload.actual_run=fd.get('actual_run')==='true';if(payload.result==='通过'&&!payload.actual_run){formError('请先实际运行并核对原始输出；结果样例不能记录为通过。');return;}}
 await saveAction(f.dataset.type,payload);
});
document.addEventListener('change',async event=>{
 if(event.target.id==='project-picker'){if(event.target.value==='__new_project__'){event.target.value=isGlobal()?'':projectId()||'';openCreateProject();return;}if(event.target.value==='__add_project__'){event.target.value=isGlobal()?'':projectId()||'';openConnect();return;}if(!event.target.value){view='home';stageFilter='全部';render();window.scrollTo(0,0);return;}try{await selectProject(event.target.value);notify('已切换到所选项目。');}catch(e){render();notify(e.message,true);}}
 if(event.target.id==='task-filter'){taskFilter=event.target.value;render();}
 if(event.target.name==='iteration_id'&&event.target.closest('#action-form')?.dataset.type.includes('build')){const i=lists('iterations').find(x=>x.id===event.target.value);dialog.querySelectorAll('[name="requirement_versions"]').forEach(c=>c.checked=(i?.requirementVersions||[]).includes(c.value));}
 if(event.target.name==='build_id'){const b=builds().find(x=>x.id===event.target.value);dialog.querySelectorAll('[name="requirement_version_ids"]').forEach(c=>c.checked=(b?.requirementVersions||[]).includes(c.value));}
});
dialog.addEventListener('cancel',event=>{if(busy)event.preventDefault();});
dialog.addEventListener('click',event=>{if(event.target===dialog&&!busy)dialog.close();});
if(location.protocol==='file:'){document.querySelectorAll('button').forEach(b=>b.disabled=true);document.getElementById('main').innerHTML='<section class="welcome card"><h1>从本地服务打开，才能读取和保存。</h1><p>返回产品根目录，双击“启动工作台.command”，然后进入下面的地址。</p><a class="primary" href="http://127.0.0.1:8776/">打开可操作工作台 →</a></section>';}
else loadProject().catch(error=>{document.getElementById('main').innerHTML=empty(error.message);notify(error.message,true);});
