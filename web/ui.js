// 前端总流程：维护页面内存状态 → 调用本地 API → 展示答案、来源和核验记录。
// state.settings 保存已应用配置，API Key 不写入 localStorage 或 sessionStorage。
const $ = id => document.getElementById(id);
const state = {documents:[],selected:new Set(),history:[],result:null,busy:false,
  settings:{live:false,base_url:'https://api.deepseek.com',model:'deepseek-flash',api_key:'',scope:'',vision_enabled:true,vision_model:''}};
const labels={answer:'已通过检查',review:'需核对原文',clarify:'需要补充信息',not_found:'依据不足',out_of_scope:'范围外判断'};
// 创建 DOM 元素，文字通过 textContent 填入，避免把文档中的 HTML 当代码执行。
function el(tag,text,cls) {
  const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;
}
// 用本地图标库替换按钮图标；按钮的名称和提示由页面属性提供。
function icon(node,name) {
  const i=el('i');i.dataset.lucide=name;node.replaceChildren(i);lucide.createIcons({nodes:[i]});
}
for(const [id,name] of Object.entries({clear:'rotate-ccw',send:'arrow-up',export:'download','close-settings':'x','close-inspector':'x'}))icon($(id),name);
// 短暂展示错误或操作提示，不写入聊天历史。
function toast(text) {
  $('toast').textContent=text;$('toast').hidden=false;setTimeout(()=>$('toast').hidden=true,5500);
}
// 统一发送后端请求；HTTP 错误转为界面可展示的异常。
async function api(path,options={}) {
  const response=await fetch(path,options);const type=response.headers.get('content-type')||'';
  const data=type.includes('application/json')?await response.json():{};
  if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:`请求失败（HTTP ${response.status}）。`);
  return data;
}
const jsonPost=body=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
// 读取弹窗当前输入；测试连接使用草稿，只有点击应用才写入 state.settings。
function draftSettings() {
  return {live:$('live').checked,base_url:$('base-url').value.trim(),model:$('model').value.trim(),api_key:$('api-key').value,scope:$('scope').value,
    vision_enabled:$('vision-enabled').checked,vision_model:$('vision-model').value.trim()};
}
const modelConfig=s=>({base_url:s.base_url,model:s.model,api_key:s.api_key,vision_enabled:s.vision_enabled,vision_model:s.vision_model});
// 刷新资料数量和本次勾选数量。
function counts() {
  $('doc-count').textContent=state.documents.length;$('selection-count').textContent=`已选择 ${state.selected.size} 份文档`;
}
// 问答和上传期间锁定相关控件，防止处理中切换资料或改配置。
function busy(value) {
  state.busy=value;for(const id of ['send','clear','files','settings-button'])$(id).disabled=value;
  document.querySelectorAll('.doc input,.doc .delete').forEach(n=>n.disabled=value);
}
// 重新加载文档列表，保留仍存在的选择，绑定查看、勾选及删除事件。
async function refresh() {
  state.documents=await api('/api/documents');const available=new Set(state.documents.map(d=>d.id));
  state.selected=new Set([...state.selected].filter(id=>available.has(id)));$('documents').replaceChildren();
  for(const doc of state.documents) {
    const row=el('div',undefined,'doc');const check=el('input');check.type='checkbox';
    check.checked=state.selected.has(doc.id);check.disabled=state.busy;check.ariaLabel=`选择 ${doc.name}`;
    check.onchange=()=>{if(check.checked)state.selected.add(doc.id);else state.selected.delete(doc.id);state.history=[];counts();};
    const info=el('div');const name=el('button',doc.name,'doc-name');name.title='查看解析结果';name.onclick=()=>inspect(doc);
    info.append(name,el('small',`${doc.count} 个片段 · ${doc.risky} 个待核对`));
    const del=el('button',undefined,'delete');icon(del,'x');del.disabled=state.busy;
    del.title='删除文档';del.ariaLabel=`删除 ${doc.name}`;
    del.onclick=async()=>{
      if(state.busy||!confirm(`删除“${doc.name}”？`))return;
      try {await api(`/api/documents/${doc.id}`,{method:'DELETE'});state.selected.delete(doc.id);state.history=[];await refresh();}
      catch(e){toast(e.message);}
    };
    row.append(check,info,del);$('documents').append(row);
  }
  counts();
}
// 依次上传文件；每次成功后选择新资料并清除旧上下文，最后恢复控件。
$('files').onchange=async event=>{
  const files=[...event.target.files];busy(true);
  try {
    for(const file of files) {
      $('upload-status').textContent=`正在解析 ${file.name}…`;
      try {
        const data=new FormData();data.append('file',file);const doc=await api('/api/documents',{method:'POST',body:data});
        state.selected.add(doc.id);state.history=[];await refresh();$('upload-status').textContent=`已导入 ${doc.name}`;
      } catch(e){toast(`${file.name}: ${e.message}`);$('upload-status').textContent=e.message;}
    }
  } finally {busy(false);$('files').value='';}
};
// 将来源片段渲染为文字、风险、下载链接及可选 PDF 原图。
function sourceNode(b,withImage=true) {
  const node=el('article',undefined,'source');node.append(el('h3',b.name),el('div',b.location,'loc'),el('pre',b.text));
  if(b.risks.length)node.append(el('div',`待核对：${b.risks.join(' · ')}`,'risk'));
  const a=el('a','下载原文件');a.href=`/api/documents/${b.doc_id}/source`;node.append(a);
  if(b.page) {
    const page=el('a',' · 查看整页与脚注');page.href=`/api/documents/${b.doc_id}/pages/${b.page}`;
    page.target='_blank';page.rel='noopener';node.append(page);
    if(withImage) {
      const link=el('a');link.href=b.kind==='table'?`/api/documents/${b.doc_id}/blocks/${b.id}/image`:page.href;
      link.target='_blank';link.rel='noopener';const img=el('img');img.src=link.href;img.loading='lazy';
      img.alt=`${b.name} 第 ${b.page} 页${b.kind==='table'?'表格':'原图'}`;link.append(img);node.append(link);
    }
  }
  return node;
}
// 更新右侧证据与执行记录；历史消息按钮也可重新展示旧结果。
function renderResult(result) {
  state.result=result;$('export').disabled=false;$('sources').replaceChildren();const seen=new Set();
  const visual=result.visual_verification;
  if(visual){
    const names={passed:'原页视觉核验通过',failed:'原页视觉核验未通过',not_applicable:'本次无 PDF 引用',not_requested:'未启用视觉核验',not_run:'未执行视觉核验'};
    const summary=el('div',undefined,'vision-result');summary.append(el('strong',names[visual.status]||visual.status));
    if(visual.reason)summary.append(el('p',visual.reason));
    if(visual.images?.length)summary.append(el('small',`${visual.images.length} 张实际渲染图像 · 文件及图像指纹已记录`));
    $('sources').append(summary);
  }
  for(const b of result.evidence) {
    const key=b.doc_id+':'+b.page;$('sources').append(sourceNode(b,!seen.has(key)));seen.add(key);
  }
  if(!result.evidence.length)$('sources').append(el('p','没有可展示的证据','placeholder'));
  $('trace').replaceChildren();
  for(const t of result.trace) {
    const n=el('div',undefined,'trace-step');n.append(el('small',`${t.ms} ms`),el('strong',t.stage),el('p',t.detail));$('trace').append(n);
  }
  if(result.diagnostics?.length || visual?.diagnostics){
    const details=el('details',undefined,'failure-diagnostics');
    details.append(el('summary','失败诊断（未核验信息，不是答案）'));
    details.append(el('pre',JSON.stringify({checks:result.diagnostics||[],visual:visual?.diagnostics||null},null,2)));
    $('trace').append(details);
  }
}
// 创建聊天消息；直接回答额外展示原文引句，其他分支不展示候选草稿。
function message(text,cls,result) {
  $('messages').querySelector('.empty')?.remove();const n=el('article',undefined,`message ${cls}`);
  if(result)n.append(el('span',`${labels[result.status]||result.status} · ${result.mode==='offline'?'离线':'模型调用'}`,'status'));
  n.append(el('p',text));
  if(result) {
    if(result.status==='answer') {
      const citations=el('details',undefined,'citations');citations.append(el('summary','原文引句'));
      for(const [i,claim] of result.claims.entries())for(const ref of claim.citations) {
        const block=result.evidence.find(b=>b.id===ref.id);
        citations.append(el('small',`结论 ${i+1} · ${block?.name||ref.id} · ${block?.location||''}`),el('blockquote',ref.quote));
      }
      n.append(citations);
    }
    const btn=el('button','查看证据与记录','view-record');btn.onclick=()=>renderResult(result);n.append(btn);
  }
  $('messages').append(n);$('messages').scrollTop=$('messages').scrollHeight;return n;
}
// 提交问题及所选资料、已应用配置和最多六条历史；保存已交付答案及追问。
$('ask-form').onsubmit=async event=>{
  event.preventDefault();if(state.busy)return;const question=$('question').value.trim();if(!question)return;
  if(!state.selected.size){toast('请先导入并选择文档。');return;}
  const payload={question,document_ids:[...state.selected],config:modelConfig(state.settings),
    offline:!state.settings.live,history:state.history.slice(-6),scope:state.settings.scope};
  busy(true);message(question,'user');$('question').value='';const pending=message('正在检索与核验…','pending');
  try {
    const data=await api('/api/ask',jsonPost(payload));const result={...data,question};pending.remove();
    message(result.message,result.status,result);renderResult(result);
    const turn={role:'user',content:question};
    if(result.resolved_question && result.resolved_question!==question)turn.context=result.resolved_question.slice(0,1500);
    state.history.push(turn);
    if (['answer', 'clarify'].includes(result.status)) {
      state.history.push({role:'assistant',status:result.status,content:result.message.slice(0,4000)});
    }
    state.history=state.history.slice(-6);
  } catch(e){pending.remove();message(e.message,'review');}finally{busy(false);}
};
// 打开弹窗时从已应用配置回填，取消不会保存草稿修改。
$('settings-button').onclick=()=>{
  $('live').checked=state.settings.live;$('base-url').value=state.settings.base_url;$('model').value=state.settings.model;
  $('api-key').value=state.settings.api_key;$('scope').value=state.settings.scope;$('test-status').textContent='';$('settings').showModal();
  $('vision-enabled').checked=state.settings.vision_enabled;$('vision-model').value=state.settings.vision_model;
};
$('close-settings').onclick=()=>$('settings').close();
// 点击应用才生效；配置变化后清空后续历史，避免混用上下文。
$('settings-form').onsubmit=e=>{
  e.preventDefault();const next=draftSettings();if(next.live&&!next.model){toast('请填写模型名称。');return;}
  state.settings=next;state.history=[];$('mode-label').textContent=next.live?'模型已启用':'离线检索';$('settings').close();
};
// 测试文字接口；调用的是弹窗草稿配置，不改变当前问答配置。
$('test-model').onclick=async()=>{
  $('test-model').disabled=true;$('test-status').textContent='正在连接…';
  try{await api('/api/model/test',jsonPost(modelConfig(draftSettings())));$('test-status').textContent='连接成功';}
  catch(e){$('test-status').textContent=e.message;}finally{$('test-model').disabled=false;}
};
// 调用随机图片读取测试；成功仅说明简单图片链路可用。
$('test-vision').onclick=async()=>{
  $('test-vision').disabled=true;$('test-status').textContent='正在读取随机测试图片…';
  try{const result=await api('/api/model/test-vision',jsonPost(modelConfig(draftSettings())));$('test-status').textContent='图片读取成功。'+result.note;}
  catch(e){$('test-status').textContent=e.message;}finally{$('test-vision').disabled=false;}
};
// 清空页面对话和当前导出记录，不删除文档库中的原件。
$('clear').onclick=()=>{
  state.history=[];state.result=null;$('messages').replaceChildren();$('sources').replaceChildren(el('p','等待检索结果','placeholder'));
  $('trace').replaceChildren();$('export').disabled=true;
};
// 在原文证据与执行记录之间切换，只改变可见区域。
document.querySelectorAll('[data-tab]').forEach(button=>button.onclick=()=>{
  document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('active',b===button));
  $('sources').hidden=button.dataset.tab!=='sources';$('trace').hidden=button.dataset.tab!=='trace';
});
// 把所选回答记录导出为 JSON；模型密钥只在设置中，不拼入导出对象。
$('export').onclick=()=>{
  if(!state.result)return;const url=URL.createObjectURL(new Blob([JSON.stringify(state.result,null,2)],{type:'application/json'}));
  const a=el('a');a.href=url;a.download='answer-record.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
};
// 读取单份文档的全部片段和解析警告，显示在检查弹窗中。
async function inspect(doc) {
  try {
    const detail=await api(`/api/documents/${doc.id}`);$('inspector-title').textContent=doc.name;$('inspector-body').replaceChildren();
    for(const warning of detail.warnings)$('inspector-body').append(el('p',warning,'risk'));
    for(const b of detail.blocks)$('inspector-body').append(sourceNode(b,false));$('inspector').showModal();
  } catch(e){toast(e.message);}
}
$('close-inspector').onclick=()=>$('inspector').close();
// 页面加载后默认选择全部已有资料；资料和密钥不会靠浏览器存储恢复。
refresh().then(()=>{state.documents.forEach(d=>state.selected.add(d.id));return refresh();}).catch(e=>toast(e.message));
