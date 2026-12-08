(() => {
'use strict';

const $ = s => document.querySelector(s);
const state = { data:null, analytics:null, replay:null, portfolioReplay:null, optimizer:null, filter:{ram:new Set(),disk:new Set()}, ui:{settingsInitialized:false,dirtySections:new Set(),stateRefresh:null,ecoCatalogRefresh:null,ecoPricingRefresh:null,productCatalogRefresh:null,productPricingRefresh:null,analyticsRefresh:null,lastStateError:'',pendingTargets:new Map()}, auth:{required:null,authenticated:false,role:'',capabilities:[],baseToken:'',adminToken:'',waitPromise:null,waitResolve:null,dialogMandatory:false,storedTokenInvalid:false,adminAvailable:false,authMode:'',elevationPromise:null,elevationResolve:null,elevationReject:null,elevationContext:null} };
const diskLabels = {nvme:'NVMe',ssd:'SATA SSD',hdd:'HDD',other:'Other'};
const categoryLabels = {kimsufi:'Kimsufi',soyoustart:'So you Start',rise:'Rise'};
const productFamilyLabels = {eco:'OVH Eco',vps:'OVH VPS',baremetalServers:'OVH Bare Metal',publicCloud:'Public Cloud Compute/GPU'};
const notificationEventLabels = {
  AVAILABLE:'库存出现', DC_CHANGE:'机房变化', SOLD_OUT:'售罄', ORDER_SUCCESS:'下单成功',
  ORDER_MISS:'库存竞争失败', ORDER_REVIEW:'需要复核', BUDGET_BLOCKED:'预算阻止',
  PRICE_BLOCKED:'付款策略阻止', CREDENTIALS_MISSING:'OVH 凭证缺失', POLL_ERROR:'轮询错误', HEARTBEAT:'心跳'
};

function legacyStoredCredential(){
  const session=sessionStorage.getItem('kscApiToken')||'', local=localStorage.getItem('kscApiToken')||'';
  if(session)return {token:session,remember:false,legacy:true};
  if(local)return {token:local,remember:true,legacy:true};
  return {token:'',remember:false,legacy:true};
}
function storedReadCredential(){
  const session=sessionStorage.getItem('kscReadToken')||'', local=localStorage.getItem('kscReadToken')||'';
  if(session)return {token:session,remember:false,legacy:false};
  if(local)return {token:local,remember:true,legacy:false};
  return legacyStoredCredential();
}
function storedAdminToken(){return sessionStorage.getItem('kscAdminToken')||''}
function clearLegacyToken(){sessionStorage.removeItem('kscApiToken');localStorage.removeItem('kscApiToken')}
function setStoredReadToken(token,remember){
  sessionStorage.removeItem('kscReadToken');localStorage.removeItem('kscReadToken');clearLegacyToken();
  if(!token)return;
  (remember?localStorage:sessionStorage).setItem('kscReadToken',token);
}
function setStoredLegacyToken(token,remember){
  clearLegacyToken();
  if(!token)return;
  (remember?localStorage:sessionStorage).setItem('kscApiToken',token);
}
function setAdminSessionToken(token){
  sessionStorage.removeItem('kscAdminToken');
  if(token)sessionStorage.setItem('kscAdminToken',token);
}
function hasStoredBaseToken(){return !!storedReadCredential().token}
function setAuthMessage(text='',kind='status'){
  const el=$('#authMessage'); if(!el)return;
  el.textContent=text; el.classList.toggle('error',kind==='error'); el.classList.toggle('success',kind==='success');
}
function setAdminMessage(text='',kind='status'){
  const el=$('#adminAuthMessage'); if(!el)return;
  el.textContent=text; el.classList.toggle('error',kind==='error'); el.classList.toggle('success',kind==='success');
}
function syncAuthConnectButton(){
  const b=$('#authConnect'),i=$('#apiTokenInput'); if(!b||!i)return;
  b.disabled=!i.value.trim();
}
function syncAdminButtons(){
  const v=!!$('#adminTokenInput')?.value.trim();
  if($('#adminOnce'))$('#adminOnce').disabled=!v;
  if($('#adminSession'))$('#adminSession').disabled=!v;
}
function effectiveApiToken(){
  if(state.auth.role==='admin'&&state.auth.adminToken)return state.auth.adminToken;
  return state.auth.baseToken||'';
}
function authHeaders(token=effectiveApiToken()){ return token?{'Authorization':`Bearer ${token}`}:{ }; }
function hasCapability(cap){return state.auth.role==='admin'||(state.auth.capabilities||[]).includes(cap)}
function adminActionLabel(path){
  const labels={
    '/api/settings':'修改 Commander 设置','/api/catalog/refresh':'刷新服务器目录','/api/poll':'立即执行库存轮询',
    '/api/notifications/test':'发送测试通知','/api/target':'修改监控/自动下单目标','/api/target/remove':'删除监控目标',
    '/api/target/resolve-options':'解析并写入下单选项','/api/prices/scan':'扫描付款组合','/api/prices/config-scan':'扫描配置价格',
    '/api/target/clear-review':'清除订单 REVIEW 安全锁'
  };
  return labels[path]||'执行管理员操作';
}
function updateAdminControlMarkers(){
  const role=state.auth.required===false?'admin':state.auth.role;
  document.body.classList.toggle('auth-read-role',role==='read');
  document.body.classList.toggle('auth-admin-role',role==='admin');
  document.body.classList.toggle('auth-anonymous-role',!role);
  document.querySelectorAll('[data-admin-action]').forEach(el=>{
    const action=el.dataset.adminAction||'管理员操作';
    el.title=role==='read'?`🛡 ${action} · 点击后请求 Admin 授权`:`🛡 ${action} · Admin 功能`;
  });
}
function renderAuthDialogState(message=''){
  const authenticated=!!state.auth.authenticated,role=state.auth.role,stored=hasStoredBaseToken();
  const connect=$('#authConnect'),forget=$('#authForget'),remember=$('#rememberApiToken'),elevate=$('#authElevate'),down=$('#authDowngrade');
  if(connect)connect.textContent=authenticated?'更换访问 Token':(state.auth.storedTokenInvalid?'重新认证':'连接');
  if(forget){
    forget.hidden=!authenticated&&!stored;
    forget.textContent=authenticated?'注销并清除本地 Token':'清除已保存 Token';
  }
  if(remember){
    remember.checked=!!localStorage.getItem('kscReadToken')||!!localStorage.getItem('kscApiToken');
    remember.closest('.auth-remember').hidden=false;
  }
  if(elevate)elevate.hidden=!(authenticated&&role==='read'&&state.auth.adminAvailable);
  if(down)down.hidden=!(authenticated&&role==='admin'&&!!state.auth.baseToken&&state.auth.adminToken!==state.auth.baseToken);
  if(message)setAuthMessage(message);
  else if(role==='admin')setAuthMessage(state.auth.authMode==='legacy-single'?'当前为单 Token 全权限模式。':'当前为 Admin（本次会话）。可主动降回 Read。','success');
  else if(role==='read')setAuthMessage('当前为 Read。🛡 管理员操作会在点击时请求临时授权。','success');
  else if(state.auth.storedTokenInvalid)setAuthMessage('已保存的访问 Token 无效或服务器 Token 已变更。请输入新 Token，或清除已保存 Token。','error');
  else setAuthMessage('当前未认证，浏览器未保存访问 Token。请输入 Read Token（推荐）或 Admin Token。');
  syncAuthConnectButton();
}
function updateAuthUi(){
  const b=$('#authStatusBtn'); if(!b)return;
  b.classList.remove('auth-ok','auth-bad','auth-read','auth-admin');
  if(state.auth.required===false){b.textContent='🔓 API 鉴权未启用';b.classList.add('auth-ok');updateAdminControlMarkers();return}
  if(state.auth.role==='admin'){b.textContent='🔓 API 全权限';b.classList.add('auth-ok','auth-admin')}
  else if(state.auth.role==='read'){b.textContent='👁 Read';b.classList.add('auth-ok','auth-read')}
  else{b.textContent='🔒 API 未认证';b.classList.add('auth-bad')}
  updateAdminControlMarkers();
}
function beginAuthWait(){
  if(!state.auth.waitPromise)state.auth.waitPromise=new Promise(resolve=>{state.auth.waitResolve=resolve});
  return state.auth.waitPromise;
}
function finishAuthWait(){
  const r=state.auth.waitResolve;state.auth.waitResolve=null;state.auth.waitPromise=null;if(r)r(true);
}
function setAuthDialogMandatory(mandatory){
  state.auth.dialogMandatory=!!mandatory;
  const close=$('#authClose'),cancel=$('#authCancel');
  if(close)close.hidden=state.auth.dialogMandatory;
  if(cancel)cancel.hidden=state.auth.dialogMandatory;
}
function closeAuthDialog(){
  if(state.auth.dialogMandatory)return false;
  const d=$('#authDialog'); if(d?.open)d.close();
  return true;
}
function setPasswordToggle(inputId,buttonId,showing){
  const i=$(inputId),b=$(buttonId); if(!i||!b)return;
  i.type=showing?'text':'password'; b.textContent=showing?'🙈':'👁';
  b.setAttribute('aria-label',showing?'隐藏 Token':'显示 Token'); b.title=showing?'隐藏 Token':'显示 Token';
}
function showAuthDialog(message='',mandatory=false){
  const d=$('#authDialog'); if(!d)return;
  setAuthDialogMandatory(mandatory); setPasswordToggle('#apiTokenInput','#authTokenToggle',false);
  renderAuthDialogState(message);
  $('#authHttpWarning').textContent=(location.protocol==='http:'&&!['127.0.0.1','localhost','::1'].includes(location.hostname))?'⚠ 当前使用 HTTP，Token 会以明文经过网络；建议仅用于可信 LAN/VPN，跨不可信网络请使用 HTTPS/WireGuard/Tailscale。':'';
  if(!d.open)d.showModal(); setTimeout(()=>$('#apiTokenInput')?.focus(),0);
}
async function validateApiToken(token){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),8000);
  try{
    const r=await fetch('/api/auth/check',{headers:{...authHeaders(token)},signal:controller.signal,cache:'no-store'});
    let data;
    try{data=await r.json()}catch(e){return {ok:false,error:e,status:r.status}}
    return {ok:r.ok&&data.authenticated===true,data,status:r.status};
  }catch(e){return {ok:false,error:e};}finally{clearTimeout(timer)}
}
function applyValidatedIdentity(token,data,{remember=false,source='manual'}={}){
  const role=data.role||'admin';
  state.auth.required=true;state.auth.authenticated=true;state.auth.role=role;state.auth.capabilities=data.capabilities||[];
  state.auth.adminAvailable=data.adminAvailable!==false;state.auth.authMode=data.authMode||'';state.auth.storedTokenInvalid=false;
  if(role==='read'){
    state.auth.baseToken=token;state.auth.adminToken='';setAdminSessionToken('');
    if(source==='manual'||source==='legacy-migration')setStoredReadToken(token,remember);
  }else{
    if(data.authMode==='single-full-control'||data.authMode==='legacy-single'){
      state.auth.baseToken=token;state.auth.adminToken=token;
      setAdminSessionToken('');
      if(source==='manual'||source==='legacy-migration')setStoredReadToken(token,remember);
    }else{
      state.auth.adminToken=token;setAdminSessionToken(token);
      if(source==='legacy-migration')clearLegacyToken();
    }
  }
  updateAuthUi();
}
async function initAuth(){
  const r=await fetch('/api/health',{cache:'no-store'}); const h=await r.json();
  state.auth.required=!!h.authRequired;
  if(!state.auth.required){state.auth.authenticated=true;state.auth.role='admin';state.auth.capabilities=[];state.auth.adminAvailable=true;state.auth.authMode='disabled';updateAuthUi();return true}

  // Session Admin always wins, but a stored Read token is retained underneath so
  // the user can explicitly downgrade without logging in again.
  const base=storedReadCredential();
  const admin=storedAdminToken();
  if(admin){
    const av=await validateApiToken(admin);
    if(av.ok&&av.data.role==='admin'){
      if(base.token){const bv=await validateApiToken(base.token);if(bv.ok&&bv.data.role==='read')state.auth.baseToken=base.token}
      applyValidatedIdentity(admin,av.data,{source:'session-admin'});return true;
    }
    setAdminSessionToken('');
  }

  state.auth.storedTokenInvalid=false;
  if(base.token){
    const v=await validateApiToken(base.token);
    if(v.ok){
      const source=base.legacy?'legacy-migration':'stored';
      applyValidatedIdentity(base.token,v.data,{remember:base.remember,source});
      return true;
    }
    state.auth.storedTokenInvalid=true;
  }
  state.auth.authenticated=false;state.auth.role='';state.auth.baseToken='';state.auth.adminToken='';updateAuthUi();beginAuthWait();showAuthDialog('',true);
  await state.auth.waitPromise;return true;
}
function clearAdminElevation(){
  setAdminSessionToken('');state.auth.adminToken='';
  if(state.auth.baseToken){state.auth.role='read';state.auth.authenticated=true;state.auth.capabilities=[]}
  else{state.auth.role='';state.auth.authenticated=false}
  updateAuthUi();
}
function handleUnauthorized(){
  state.auth.required=true;state.auth.authenticated=false;state.auth.role='';state.auth.baseToken='';state.auth.adminToken='';state.auth.capabilities=[];setAdminSessionToken('');
  state.auth.storedTokenInvalid=hasStoredBaseToken();updateAuthUi();beginAuthWait();showAuthDialog('',true);
}
function showAdminDialog(action,capability,{forceSession=false}={}){
  const d=$('#adminAuthDialog'); if(!d)return Promise.reject(new Error('管理员授权窗口不可用'));
  if(state.auth.elevationPromise)return state.auth.elevationPromise;
  state.auth.elevationContext={action,capability,forceSession};
  $('#adminActionText').textContent=`“${action}”需要 Admin 权限。`;
  $('#adminCapabilityText').textContent=capability?`所需能力：${capability}`:'';
  $('#adminTokenInput').value=''; setPasswordToggle('#adminTokenInput','#adminTokenToggle',false); setAdminMessage('Admin Token 不会写入 localStorage。');syncAdminButtons();
  $('#adminOnce').hidden=!!forceSession;
  $('#adminSession').textContent=forceSession?'提升为 Admin（本次会话）':'提升为 Admin（本次会话）';
  $('#adminHttpWarning').textContent=(location.protocol==='http:'&&!['127.0.0.1','localhost','::1'].includes(location.hostname))?'⚠ 当前使用 HTTP，Admin Token 会以明文经过网络。':'';
  state.auth.elevationPromise=new Promise((resolve,reject)=>{state.auth.elevationResolve=resolve;state.auth.elevationReject=reject});
  d.showModal();setTimeout(()=>$('#adminTokenInput')?.focus(),0);return state.auth.elevationPromise;
}
function finishElevation(grant=null,error=null){
  const resolve=state.auth.elevationResolve,reject=state.auth.elevationReject;
  state.auth.elevationPromise=null;state.auth.elevationResolve=null;state.auth.elevationReject=null;state.auth.elevationContext=null;
  const d=$('#adminAuthDialog');if(d?.open)d.close();$('#adminTokenInput').value='';syncAdminButtons();
  if(error){if(reject)reject(error)}else if(resolve)resolve(grant);
}
async function submitAdminElevation(sessionMode){
  const token=$('#adminTokenInput').value.trim();if(!token){setAdminMessage('Admin Token 不能为空。','error');return}
  setAdminMessage('正在验证 Admin Token…');
  const v=await validateApiToken(token);
  if(!v.ok||v.data.role!=='admin'){setAdminMessage(v.data?.role==='read'?'这是 Read Token，不具备 Admin 权限。':'Admin Token 无效，请检查后重试。','error');return}
  state.auth.adminAvailable=v.data.adminAvailable!==false;state.auth.authMode=v.data.authMode||state.auth.authMode;
  if(sessionMode){
    state.auth.adminToken=token;state.auth.role='admin';state.auth.authenticated=true;state.auth.capabilities=v.data.capabilities||[];setAdminSessionToken(token);updateAuthUi();
    finishElevation({token,session:true});toast('已提升为 Admin（本次会话）');
  }else finishElevation({token,session:false});
}
async function requestAdminAuthorization(path,capability,action=''){
  if(state.auth.required===false||state.auth.role==='admin'||state.auth.authMode==='single-full-control'){
    return {token:effectiveApiToken(),session:true};
  }
  // Compatibility check for a browser tab that survived a server restart from
  // the old split-role build. Never invent an Admin-token requirement locally.
  try{
    const r=await fetch('/api/health',{cache:'no-store'});
    const h=await r.json();
    if(!h.authRequired||h.role==='admin'||h.authMode==='single-full-control'){
      state.auth.required=!!h.authRequired;state.auth.authenticated=true;state.auth.role='admin';
      state.auth.capabilities=h.capabilities||[];state.auth.adminAvailable=true;state.auth.authMode=h.authMode||'disabled';
      updateAuthUi();return {token:effectiveApiToken(),session:true};
    }
  }catch(e){}
  throw new Error('服务器仍处于旧版 Read/Admin 分级模式；请重启到当前 Commander 后再操作。');
}
async function api(path, method='GET', body=null, timeoutMs=30000, options={}){
  if(state.auth.required&&!state.auth.authenticated)await beginAuthWait();
  const token=options.token||effectiveApiToken();
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),timeoutMs);
  try{
    const headers={'Content-Type':'application/json',...authHeaders(token)};
    const r=await fetch(path,{method,headers,body:body?JSON.stringify(body):null,signal:controller.signal,cache:'no-store'});
    let data;
    try{
      data=await r.json();
    }catch(parseError){
      if(parseError?.name==='AbortError')throw parseError;
      if(!r.ok)data={};
      else throw new Error(path+' 返回了不完整或无效的 JSON 响应');
    }
    if(r.status===401){
      // A one-shot Admin credential is independent of the base Read identity.
      if(options.token)throw new Error('临时 Admin Token 已失效，请重新授权');
      // Expired/changed Admin session: fall back to the still-valid Read token,
      // then let the normal 403 step-up flow ask again if this is an Admin action.
      if(state.auth.role==='admin'&&state.auth.baseToken&&state.auth.adminToken&&state.auth.adminToken!==state.auth.baseToken&&!options._downgraded){
        clearAdminElevation();
        return await api(path,method,body,timeoutMs,{...options,_downgraded:true});
      }
      handleUnauthorized();throw new Error('API 未认证');
    }
    if(r.status===403&&data.error==='admin_required'){
      if(options.noElevation)throw new Error('Admin 权限不足');
      if(data.adminAvailable===false)throw new Error('此 Commander 未配置 Admin Token；当前是只读服务器。');
      const grant=await requestAdminAuthorization(path,data.requiredCapability,options.actionLabel||adminActionLabel(path));
      return await api(path,method,body,timeoutMs,{...options,token:grant.session?undefined:grant.token,noElevation:true});
    }
    if(!r.ok)throw new Error(data.error||`${r.status} ${r.statusText}`);
    return data;
  }catch(e){
    if(e?.name==='AbortError')throw new Error(`${path} 请求超时（${Math.round(timeoutMs/1000)}s）`);
    throw e;
  }finally{clearTimeout(timer)}
}
async function apiBlob(path,timeoutMs=30000){
  if(state.auth.required&&!state.auth.authenticated)await beginAuthWait();
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),timeoutMs);
  try{
    const r=await fetch(path,{headers:{...authHeaders()},signal:controller.signal,cache:'no-store'});
    if(r.status===401){handleUnauthorized();throw new Error('API 未认证')}
    if(!r.ok){
      let data={};
      try{data=await r.json()}catch{}
      throw new Error(data.error||`${r.status} ${r.statusText}`)
    }
    return await r.blob();
  }finally{clearTimeout(timer)}
}

function applySavedSettings(result,section){
  if(result?.settings&&state.data)state.data.settings=result.settings;
  if(section==='runtime')clearSettingsDirty();else clearSectionDirty(section);
  renderSettings(false);
}
function toast(msg){
  const el=$('#toast'); el.textContent=msg; el.classList.add('show');
  clearTimeout(el._t); el._t=setTimeout(()=>el.classList.remove('show'),3500);
}
function esc(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function n(v,d=0){const x=Number(v);return Number.isFinite(x)?x:d}
function fmtTime(s){if(!s)return '—';try{return new Date(s).toLocaleString()}catch{return s}}
function fmtDuration(seconds){
  if(seconds===null||seconds===undefined||!Number.isFinite(Number(seconds)))return '—';
  let s=Math.max(0,Math.round(Number(seconds))); const d=Math.floor(s/86400);s%=86400;const h=Math.floor(s/3600);s%=3600;const m=Math.floor(s/60);s%=60;
  if(d)return `${d}天 ${h}时`; if(h)return `${h}时 ${m}分`; if(m)return `${m}分 ${s}秒`; return `${s}秒`;
}
const weekdayNames=['周一','周二','周三','周四','周五','周六','周日'];
function analyticsTargetLabel(id){
  const row=(state.analytics?.targets||[]).find(x=>x.id===id); return row?.label||id||'—';
}
function predictionFor(id){ return (state.analytics?.predictions||[]).find(x=>x.targetId===id)||null; }
function fmtUtcHour(epoch){
  if(!epoch)return '—'; const d=new Date(Number(epoch)*1000);
  return `${String(d.getUTCMonth()+1).padStart(2,'0')}-${String(d.getUTCDate()).padStart(2,'0')} ${String(d.getUTCHours()).padStart(2,'0')}:00Z`;
}
function fmtPercent(v){ return Number.isFinite(Number(v))?`${Number(v).toFixed(1)}%`:'—'; }

function pendingTargetEntry(id){ return state.ui.pendingTargets.get(id)||null; }
function targetById(id){
  const base=state.data?.targets?.[id]||null, pending=pendingTargetEntry(id);
  if(!base&&!pending)return null;
  return Object.assign({},base||{},pending?.patch||{});
}
function targetFor(row){ return targetById(row.id); }
function setTargetPending(id,patch){
  const prev=pendingTargetEntry(id);
  state.ui.pendingTargets.set(id,{patch:Object.assign({},prev?.patch||{},patch||{}),since:prev?.since||Date.now()});
}
function clearTargetPending(id){ state.ui.pendingTargets.delete(id); }
function targetPatchMatches(target,patch){
  if(!target)return false;
  return Object.entries(patch||{}).every(([k,v])=>{
    const actual=target[k];
    if(typeof v==='boolean')return Boolean(actual)===v;
    if(typeof v==='number')return Number(actual)===v;
    return String(actual??'')===String(v??'');
  });
}
function reconcilePendingTargets(fresh){
  if(!fresh?.targets)return;
  for(const [id,p] of [...state.ui.pendingTargets.entries()]){
    if(targetPatchMatches(fresh.targets[id],p.patch)){ state.ui.pendingTargets.delete(id); continue; }
    // A pending edit is a UI overlay, not a permanent fork. If the backend has
    // not acknowledged it within 45s, stop masking server truth and surface it.
    if(Date.now()-p.since>45000){ state.ui.pendingTargets.delete(id); toast(`目标 ${id} 的保存确认超时，已恢复服务器状态`); }
  }
}
function mergedTargets(){
  const out=Object.assign({},state.data?.targets||{});
  for(const [id,p] of state.ui.pendingTargets.entries())out[id]=Object.assign({},out[id]||{},p.patch||{});
  return out;
}
function orderabilityFor(row){
  return (state.data?.orderability||{})[row.id] || {status:'unknown',orderable:null,reason:'尚未扫描 cart options'};
}
function orderabilityHtml(row){
  const o=orderabilityFor(row);
  if(o.status==='orderable')return '<span class="orderability yes">✓ 订单配置有效</span>';
  if(o.status==='availability_only')return `<span class="orderability ghost">⚠ 仅 Availability</span><div class="muted">cart 缺少 ${esc((o.missingFamilies||[]).join(', ')||'配置 option')}</div>`;
  return '<span class="orderability unknown">○ 配置待确认</span>';
}
function effectiveStockDatacenters(row){
  const o=orderabilityFor(row);
  if(o.status!=='orderable'||row.status!=='available')return [];
  return (row.datacenters||[]).map(x=>String(x).toLowerCase());
}
function rawAvailabilitySummary(row){
  return (row.rawAvailability||[]).map(x=>{
    const dc=String(x?.code||x?.datacenter||'').toUpperCase();
    const s=String(x?.availability||'unknown');
    return dc?`${dc}=${s}`:s;
  }).join(', ');
}
function currentStockHtml(row){
  const effective=effectiveStockDatacenters(row);
  if(effective.length)return `<span class="stock yes">● ${effective.map(x=>x.toUpperCase()).join(', ')}</span>`;
  const rawImmediate=(row.rawStockDatacenters||row.datacenters||[]).map(x=>String(x).toUpperCase());
  const ord=orderabilityFor(row), cls=String(row.rawAvailabilityClass||'').toLowerCase();
  const raw=rawAvailabilitySummary(row);
  if(rawImmediate.length&&ord.status!=='orderable'){
    return `<span class="stock no">○ 非可售候选</span><div class="ghost-note">Raw 1H: ${esc(rawImmediate.join(', '))}；订单配置 ${esc(ord.status||'unknown')}</div>`;
  }
  const label=cls==='unknown'?'Unknown'
    :cls==='delayed'?'延迟交付'
    :cls==='coming_soon'?'Coming soon'
    :cls==='error'?'Availability error'
    :cls==='missing'?'无对应 raw 记录'
    :'Sold out';
  return `<span class="stock no">○ ${esc(label)}</span>${raw?`<div class="ghost-note">${esc(raw)}</div>`:''}`;
}

function effectivePayment(row,target){
  if(target && target.inheritPrice===false)return {duration:target.priceDuration||'',mode:target.priceMode||''};
  const d=state.data?.settings?.orderDefaults||{};return {duration:d.priceDuration||'',mode:d.priceMode||''};
}
function durationMonths(duration){
  const m=String(duration||'').toUpperCase().match(/^P(?:(\d+)Y)?(?:(\d+)M)?$/);if(!m)return null;
  const months=(Number(m[1]||0)*12)+Number(m[2]||0);return months>0?months:null;
}
function cachedBillingPrice(row,target){
  const pp=state.data?.paymentProfiles||{}, by=pp.byPlan||{}, rows=by[row.planCode]||[];
  const cfg=effectivePayment(row,target);
  const hit=rows.find(x=>x.duration===cfg.duration&&x.mode===cfg.mode);
  return {cfg,hit,cached:rows.length>0};
}
function billingPreviewHtml(row,target){
  const cfg=effectivePayment(row,target);
  const ord=orderabilityFor(row);
  if(ord.status==='availability_only'){
    const base=cachedBillingPrice(row,target);
    if(base.hit){
      const amount=Number(base.hit.amount||0), cur=base.hit.currency||row.currency||'EUR', months=durationMonths(base.hit.duration);
      const eff=(months&&amount>0)?`<div class="muted">≈ ${esc(cur)} ${(amount/months).toFixed(2)}/mo</div>`:'';
      return `<div class="billing-preview"><strong>${esc(base.hit.price||`${cur} ${amount.toFixed(2)}`)}</strong><div class="muted">${esc(base.hit.duration)} / ${esc(base.hit.mode)}</div>${eff}<div class="price-unsupported">仅基础 Plan；该 availability 配置当前不可下单</div></div>`;
    }
    return '<span class="price-unsupported">Availability-only；无可下单配置周期价</span>';
  }
  const preview=(state.data?.configurationPricePreviews||{})[row.id]||null;
  const same=preview&&preview.duration===cfg.duration&&preview.mode===cfg.mode;
  if(same&&preview.complete){
    const amount=Number(preview.amount||0), cur=preview.currency||row.currency||'EUR', months=durationMonths(preview.duration);
    const eff=(months&&amount>0)?`<div class="muted">≈ ${esc(cur)} ${(amount/months).toFixed(2)}/mo</div>`:'';
    const breakdown=`<div class="muted">Plan ${Number(preview.baseAmount||0).toFixed(2)} + 配置 ${Number(preview.optionAmount||0).toFixed(2)}</div>`;
    return `<div class="billing-preview"><strong>${esc(cur)} ${amount.toFixed(2)}</strong><div class="muted">${esc(preview.duration)} / ${esc(preview.mode)}</div>${eff}${breakdown}<div class="muted">未税 · setup/一次性费另计</div></div>`;
  }
  const base=cachedBillingPrice(row,target);
  if(!base.cached)return '<span class="muted">待读取付款价</span>';
  if(!base.hit)return `<span class="price-unsupported">不支持 ${esc(cfg.duration)}/${esc(cfg.mode)}</span>`;
  const months=durationMonths(base.hit.duration), amount=Number(base.hit.amount||0), cur=base.hit.currency||row.currency||'EUR';
  const eff=(months&&amount>0)?`<div class="muted">≈ ${esc(cur)} ${(amount/months).toFixed(2)}/mo</div>`:'';
  return `<div class="billing-preview"><strong>${esc(base.hit.price||`${cur} ${amount.toFixed(2)}`)}</strong><div class="muted">${esc(base.hit.duration)} / ${esc(base.hit.mode)}</div>${eff}<div class="price-unsupported">仅基础 Plan；配置加价待读取</div></div>`;
}
function monthlyPreview(row){
  return (state.data?.configurationMonthlyPricePreviews||{})[row.id]||null;
}
function configurationMonthlyAmount(row){
  const p=monthlyPreview(row);
  return p&&p.complete&&p.amount!==null&&p.amount!==undefined?Number(p.amount):null;
}
function monthlyPriceHtml(row){
  const ord=orderabilityFor(row);
  if(ord.status==='availability_only'){
    return `<div class="billing-preview"><strong>${esc(row.currency||'EUR')} ${Number(row.price||0).toFixed(2)}</strong>/mo<div class="price-unsupported">仅基础 Plan；availability 配置当前不可下单</div><div class="muted">${esc(ord.reason||'cart option 不存在')}</div></div>`;
  }
  const p=monthlyPreview(row);
  if(p&&p.complete&&p.amount!==null&&p.amount!==undefined){
    const cur=p.currency||row.currency||'EUR', amount=Number(p.amount||0);
    return `<div class="billing-preview"><strong>${esc(cur)} ${amount.toFixed(2)}</strong>/mo<div class="muted">Plan ${Number(p.baseAmount||0).toFixed(2)} + 配置 ${Number(p.optionAmount||0).toFixed(2)}</div><div class="muted">P1M / default · 未税</div></div>`;
  }
  if(p){
    const base=p.baseAmount!==null&&p.baseAmount!==undefined?Number(p.baseAmount):Number(row.price||0);
    return `<div class="billing-preview"><strong>${esc(row.currency||'EUR')} ${base.toFixed(2)}</strong>/mo<div class="price-unsupported">仅基础 Plan；配置月价未知</div><div class="muted">${esc(p.reason||'等待价格扫描')}</div></div>`;
  }
  return `<div class="billing-preview"><strong>${esc(row.currency||'EUR')} ${Number(row.price||0).toFixed(2)}</strong>/mo<div class="price-unsupported">仅基础 Plan；等待价格扫描</div></div>`;
}

function updatePaymentScanButton(){
  const btn=$('#scanPaymentProfiles'); if(!btn||!state.data)return;
  const ready=(state.data.catalog||[]).length>0&&!state.data.runtime?.catalogRefreshing;
  if(btn.dataset.busy==='1')return;
  btn.disabled=!ready;
  btn.textContent=ready?'扫描 OVH 付款组合 + 配置价格':'等待服务器目录…';
}

function datacenterStrategyDecision(datacenters){
  const st=state.data.settings.dcStrategy, av=(datacenters||[]).map(x=>String(x).toLowerCase());
  const selected=(st.selected||[]).map(x=>x.toLowerCase());
  const priority=(st.priority||[]).map(x=>x.toLowerCase());
  const ordered = xs => [...priority.filter(x=>xs.includes(x)),...xs.filter(x=>!priority.includes(x))];
  if(!av.length)return {dc:'',reason:'缺货'};
  if(st.mode==='any')return {dc:ordered(av)[0],reason:'任意机房'};
  if(st.mode==='fixed')return av.includes(st.fixed)?{dc:st.fixed,reason:'固定机房命中'}:{dc:'',reason:`等待 ${String(st.fixed).toUpperCase()}`};
  if(st.mode==='exclude'){
    const xs=av.filter(x=>!selected.includes(x)); return xs.length?{dc:ordered(xs)[0],reason:'已避开排除机房'}:{dc:'',reason:'仅排除机房有货'};
  }
  if(st.mode==='whitelist'||st.mode==='priority'){
    const xs=ordered(selected).filter(x=>av.includes(x));
    if(xs.length)return {dc:xs[0],reason:'首选命中'};
    if(st.fallback==='any')return {dc:ordered(av)[0],reason:'回退'};
    return {dc:'',reason:'首选无库存'};
  }
  return {dc:'',reason:'策略未命中'};
}
function strategyDecision(row){
  return datacenterStrategyDecision(effectiveStockDatacenters(row));
}

function buildFilterControls(){
  const rows=state.data.catalog||[];
  const rams=[...new Set(rows.map(x=>x.ramGB).filter(x=>Number.isFinite(x)))].sort((a,b)=>a-b);
  $('#ramFilters').innerHTML=rams.map(x=>`<label class="chip"><input type="checkbox" class="ram-filter" value="${x}"> ${x} GB</label>`).join('') || '<span class="muted">暂无内存数据</span>';
  const disks=[...new Set(rows.flatMap(x=>x.diskTypes||[]))];
  $('#diskFilters').innerHTML=disks.map(x=>`<label class="chip"><input type="checkbox" class="disk-filter" value="${esc(x)}"> ${esc(diskLabels[x]||x)}</label>`).join('') || '<span class="muted">暂无硬盘数据</span>';
  document.querySelectorAll('.ram-filter').forEach(x=>{x.checked=state.filter.ram.has(Number(x.value));x.addEventListener('change',()=>{x.checked?state.filter.ram.add(Number(x.value)):state.filter.ram.delete(Number(x.value));renderTable()})});
  document.querySelectorAll('.disk-filter').forEach(x=>{x.checked=state.filter.disk.has(x.value);x.addEventListener('change',()=>{x.checked?state.filter.disk.add(x.value):state.filter.disk.delete(x.value);renderTable()})});
}

function filteredRows(){
  const q=$('#search').value.trim().toLowerCase(), cf=$('#categoryFilter').value, sf=$('#stockFilter').value, of=$('#orderabilityFilter').value;
  const pmin=$('#priceMin').value===''?null:n($('#priceMin').value), pmax=$('#priceMax').value===''?null:n($('#priceMax').value);
  const diskMode=$('#diskMode').value;
  return (state.data.catalog||[]).filter(r=>{
    const category=r.categoryKey||'kimsufi';
    const text=`${r.name} ${r.planCode} ${r.category||''} ${categoryLabels[category]||category} ${r.memory} ${r.storage} ${r.diskLabel}`.toLowerCase();
    if(q&&!text.includes(q))return false;
    if(cf!=='all'&&category!==cf)return false;
    const isAvail=effectiveStockDatacenters(r).length>0;
    if(sf==='available'&&!isAvail)return false;
    if(sf==='unavailable'&&isAvail)return false;
    const ord=orderabilityFor(r);
    if(of!=='all'&&ord.status!==of)return false;
    if(state.filter.ram.size && !state.filter.ram.has(r.ramGB))return false;
    if(state.filter.disk.size){
      const types=r.diskTypes||[], chosen=[...state.filter.disk];
      const ok=diskMode==='all'?chosen.every(x=>types.includes(x)):chosen.some(x=>types.includes(x));
      if(!ok)return false;
    }
    const cfgMonthly=configurationMonthlyAmount(r);
    if((pmin!==null||pmax!==null)&&cfgMonthly===null)return false;
    const priceForFilter=cfgMonthly;
    if(pmin!==null&&priceForFilter<pmin)return false;
    if(pmax!==null&&priceForFilter>pmax)return false;
    return true;
  });
}

function orphanTargetRows(){
  if(!state.data)return [];
  const ids=new Set((state.data.catalog||[]).map(x=>String(x.id||'')));
  for(const family of ['vps','baremetalServers']){
    for(const row of (state.data.productCatalogs?.[family]||[]))ids.add(String(row.id||''));
  }
  return Object.entries(mergedTargets())
    .filter(([id])=>!ids.has(String(id)))
    .sort((a,b)=>{
      const ar=a[1]?.review?0:1, br=b[1]?.review?0:1;
      if(ar!==br)return ar-br;
      return String(a[1]?.name||a[0]).localeCompare(String(b[1]?.name||b[0]));
    });
}

function renderOrphanTargetRows(){
  const rows=orphanTargetRows();
  return rows.map(([id,t])=>{
    const dcs=(t.lastDatacenters||[]).map(x=>String(x).toUpperCase());
    const available=t.lastState==='available'&&dcs.length>0;
    const rawSummary=(t.rawAvailability||[]).map(x=>{
      const dc=String(x?.code||x?.datacenter||'').toUpperCase();
      return dc?`${dc}=${String(x?.availability||'unknown')}`:String(x?.availability||'unknown');
    }).join(', ');
    const rawClass=String(t.rawAvailabilityClass||'unknown');
    const review=!!t.review;
    const family=t.productFamily||'eco';
    const familyName=productFamilyLabels[family]||categoryLabels[t.category||'kimsufi']||family;
    const payment=t.inheritPrice!==false
      ? `继承 ${esc(state.data.settings.orderDefaults.priceDuration)}/${esc(state.data.settings.orderDefaults.priceMode)}`
      : `${esc(t.priceDuration||'—')}/${esc(t.priceMode||'—')}`;
    const p=predictionFor(id);
    const result=review?'REVIEW':(t.lastOrderResult||t.lastState||'目录外目标');
    const reason=review?String(t.reviewReason||'REVIEW').replace(/\s+/g,' ').slice(0,180):'';
    return `<tr class="orphan-target-row">
      <td><strong>${esc(t.name||t.planCode||id)}</strong><div class="mono muted">${esc(familyName)} · ${esc(t.planCode||'')}</div><div class="decision review">⚠ 当前产品目录已无此目标</div></td>
      <td>${esc(t.memory||'—')}</td>
      <td>${esc(t.storage||'—')}</td>
      <td><span class="muted">目录外目标</span></td>
      <td>${payment}</td>
      <td><span class="muted">当前目录无法重新计算</span></td>
      <td>${available?`<span class="stock yes">● ${esc(dcs.join(', '))}</span>`:`<span class="stock no">○ ${esc(rawClass)}</span>`}<div class="ghost-note">${rawSummary?`Raw: ${esc(rawSummary)} · `:''}目录外 raw availability 仅作诊断，不计入当前库存</div></td>
      <td><span class="orderability ghost">⚠ 目录缺失</span><div class="muted">availability ≠ 当前可购买</div></td>
      <td class="decision no">○ 自动下单暂停<div class="muted">目标回到当前目录后才允许自动购买</div></td>
      <td>${p?`<span class="watch-pill band-${esc(p.band)}">${Number(p.watchIndex).toFixed(1)}</span>`:'—'}</td>
      <td><span class="admin-input-wrap" data-admin-action="修改目录外目标监控状态"><input type="checkbox" class="watch admin-control" data-id="${esc(id)}" ${t.watch?'checked':''}><i class="admin-mini-shield">🛡</i></span></td>
      <td><span class="admin-input-wrap" data-admin-action="预设目录外目标自动下单"><input type="checkbox" class="auto admin-control" data-id="${esc(id)}" ${t.autoOrder?'checked':''} ${review?'disabled':''}><i class="admin-mini-shield">🛡</i></span><div class="ghost-note">${t.autoOrder?'已预设；等待目录恢复':'可提前预设'}</div></td>
      <td><span class="admin-input-wrap admin-input-number" data-admin-action="修改目录外目标优先级"><input type="number" class="priority-input priority admin-control" data-id="${esc(id)}" min="0" max="100" value="${Number(t.orderPriority??50)}"><i class="admin-mini-shield">🛡</i></span></td>
      <td><span class="admin-input-wrap admin-input-number" data-admin-action="修改目录外目标数量"><input type="number" class="qty admin-control" data-id="${esc(id)}" min="1" max="50" value="${Number(t.desiredQty||1)}"><i class="admin-mini-shield">🛡</i></span> / ${Number(t.completedQty||0)}</td>
      <td>${t.budgetReserveAmount!=null?`${esc(t.budgetCurrency||state.data.budget.currency)} ${Number(t.budgetReserveAmount).toFixed(2)}`:'—'}</td>
      <td class="decision ${review?'review':''}">${esc(result)}${reason?`<div class="ghost-note">${esc(reason)}</div>`:''}</td>
      <td><button class="advanced" data-id="${esc(id)}">${review?'审核 / 设置':'设置'}</button> <button class="remove-orphan" data-id="${esc(id)}" ${review?'disabled title="先进入审核 / 设置并清除 REVIEW"':''}>删除旧目标</button></td>
    </tr>`;
  }).join('');
}

function renderTable(){
  if(!state.data)return;
  const rows=filteredRows(), cap=n(state.data.settings.orderDefaults.catalogMonthlyPriceCap,0);
  const catalogRowsHtml=rows.map(r=>{
    const t=targetFor(r), d=strategyDecision(r), cfgMonthly=configurationMonthlyAmount(r), ord=orderabilityFor(r);
    const priceKnown=cfgMonthly!==null;
    const priceOk=!cap||(priceKnown&&cfgMonthly<=cap);
    const canOrder=ord.status==='orderable';
    const eligible=d.dc&&priceOk&&canOrder;
    const review=t?.review;
    const status=review?'REVIEW':(t?.completedQty>=t?.desiredQty&&t?.autoOrder?'完成':(t?.lastState||'—'));
    return `<tr>
      <td><strong>${esc(r.name)}</strong><div class="mono muted">${esc(categoryLabels[r.categoryKey||'kimsufi']||r.category||'Kimsufi')} · ${esc(r.planCode)}</div></td>
      <td>${esc(r.memoryLabel||r.memory||'—')}<div class="mono muted">${esc(r.memory||'')}</div></td>
      <td>${esc(r.diskLabel||r.storage||'—')}<div class="mono muted">${esc(r.storage||'')}</div></td>
      <td>${monthlyPriceHtml(r)}</td>
      <td>${t?(t.inheritPrice!==false?`继承 ${esc(state.data.settings.orderDefaults.priceDuration)}/${esc(state.data.settings.orderDefaults.priceMode)}`:`${esc(t.priceDuration)}/${esc(t.priceMode)}`):`全局 ${esc(state.data.settings.orderDefaults.priceDuration)}/${esc(state.data.settings.orderDefaults.priceMode)}`}${t?.priceValidation==='blocked'?'<div class="decision review">周期不支持</div>':''}</td>
      <td>${billingPreviewHtml(r,t)}</td>
      <td>${currentStockHtml(r)}</td>
      <td>${orderabilityHtml(r)}</td>
      <td class="decision ${eligible?'yes':'no'}">${eligible?'✓ '+d.dc.toUpperCase():'○ '+esc(!canOrder?(ord.status==='availability_only'?'availability-only，不参与自动下单':'订单配置待确认'):(!priceOk?(priceKnown?'超出配置月价上限':'配置月价未知'):d.reason))}</td>
      <td>${(()=>{const p=predictionFor(r.id);return p?`<span class="watch-pill band-${esc(p.band)}">${Number(p.watchIndex).toFixed(1)}</span><div class="muted">置信 ${Number(p.confidence).toFixed(0)}%</div>`:'—'})()}</td>
      <td><span class="admin-input-wrap" data-admin-action="修改监控状态"><input type="checkbox" class="watch admin-control" data-id="${esc(r.id)}" ${t?.watch?'checked':''}><i class="admin-mini-shield">🛡</i></span></td>
      <td><span class="admin-input-wrap" data-admin-action="修改自动下单目标"><input type="checkbox" class="auto admin-control" data-id="${esc(r.id)}" ${t?.autoOrder?'checked':''} ${(review||!canOrder)?'disabled':''}><i class="admin-mini-shield">🛡</i></span></td>
      <td><span class="admin-input-wrap admin-input-number" data-admin-action="修改抢购优先级"><input type="number" class="priority-input priority admin-control" data-id="${esc(r.id)}" min="0" max="100" value="${t?.orderPriority??50}" ${t?'':'disabled'}><i class="admin-mini-shield">🛡</i></span></td>
      <td><span class="admin-input-wrap admin-input-number" data-admin-action="修改目标数量"><input type="number" class="qty admin-control" data-id="${esc(r.id)}" min="1" max="50" value="${t?.desiredQty||1}" ${t?'':'disabled'}><i class="admin-mini-shield">🛡</i></span> / ${t?.completedQty||0}</td>
      <td>${t?.budgetReserveAmount!=null?`${esc(t.budgetCurrency||state.data.budget.currency)} ${Number(t.budgetReserveAmount).toFixed(2)}`:'—'}${t?.budgetValidation==='blocked'?`<div class="budget-block">${esc(t.budgetValidationReason||'预算阻止')}</div>`:''}</td>
      <td class="decision ${review?'review':''}">${esc(status)}${ord.status==='availability_only'?'<div class="ghost-note">Availability-only</div>':(t?.optionResolutionError?'<div class="muted">下单选项待确认</div>':'')}</td>
      <td><button class="advanced" data-id="${esc(r.id)}" ${t?'':'disabled'}>设置</button> <button class="diagnose" data-id="${esc(r.id)}">诊断</button></td>
    </tr>`;
  }).join('');
  const orphanHtml=renderOrphanTargetRows();
  $('#serverRows').innerHTML=catalogRowsHtml+orphanHtml;
  const targetView=mergedTargets();
  const watched=Object.values(targetView).filter(x=>x.watch).length;
  const autos=Object.values(targetView).filter(x=>x.autoOrder).length;
  const wanted=Object.values(targetView).filter(x=>x.autoOrder).reduce((a,x)=>a+n(x.desiredQty,1),0);
  const b=state.data.budget||{};
  const orphanCount=orphanTargetRows().length;
  $('#stats').innerHTML=`<div class="stat">匹配 <strong>${rows.length}</strong> 个配置</div>${orphanCount?`<div class="stat">目录外目标 <strong>${orphanCount}</strong></div>`:''}<div class="stat">监控 <strong>${watched}</strong></div><div class="stat">自动下单目标 <strong>${autos}</strong></div><div class="stat">目标总数 <strong>${wanted}</strong> 台</div><div class="stat">预算占用 <strong>${esc(b.currency||'')} ${Number(b.usedReserved||0).toFixed(2)}</strong></div>`;

  document.querySelectorAll('.watch').forEach(el=>el.addEventListener('change',()=>toggleTarget(el.dataset.id,'watch',el.checked)));
  document.querySelectorAll('.auto').forEach(el=>el.addEventListener('change',()=>toggleTarget(el.dataset.id,'autoOrder',el.checked)));
  document.querySelectorAll('.qty').forEach(el=>el.addEventListener('change',()=>updateQty(el.dataset.id,el.value)));
  document.querySelectorAll('.priority').forEach(el=>el.addEventListener('change',()=>updatePriority(el.dataset.id,el.value)));
  document.querySelectorAll('.advanced').forEach(el=>el.addEventListener('click',()=>openAdvanced(el.dataset.id)));
  document.querySelectorAll('.diagnose').forEach(el=>el.addEventListener('click',()=>openDiagnostics(el.dataset.id)));
  document.querySelectorAll('.remove-orphan').forEach(el=>el.addEventListener('click',()=>removeOrphanTarget(el.dataset.id)));
  updateAdminControlMarkers();
}
async function removeOrphanTarget(id){
  const t=targetById(id); if(!t)return;
  if(t.review){toast('该目标处于 REVIEW；请先点“审核 / 设置”查看原因并清除 REVIEW');return}
  if(!confirm(`删除目录外监控目标“${t.name||t.planCode||id}”？历史统计不会被删除。`))return;
  try{
    await api('/api/target/remove','POST',{id});
    clearTargetPending(id);
    await refreshState(true);
    toast('目录外目标已删除');
  }catch(e){toast(e.message)}
}
async function openDiagnostics(id){
  const row=state.data.catalog.find(x=>x.id===id);
  $('#diagnosticTitle').textContent=`价格 / Option 诊断 · ${row?.name||id}`;
  $('#diagnosticText').textContent='读取中…'; $('#diagnosticDialog').showModal();
  try{const r=await api('/api/pricing/diagnostics','POST',{id,force:false});$('#diagnosticText').textContent=JSON.stringify(r,null,2)}catch(e){$('#diagnosticText').textContent='诊断读取失败：'+e.message}
}

function ecoTargetSource(id){
  const row=(state.data?.catalog||[]).find(x=>x.id===id);
  if(row)return {id,planCode:row.planCode,category:row.categoryKey||'kimsufi',name:row.name,memory:row.memory,storage:row.storage,price:row.price};
  const t=targetById(id);
  if(!t||String(t.productFamily||'eco')!=='eco')return null;
  return {id,planCode:t.planCode,category:t.category||'kimsufi',name:t.name||t.planCode,memory:t.memory||'',storage:t.storage||'',price:t.price||0};
}
async function toggleTarget(id,field,value){
  const src=ecoTargetSource(id), t=targetById(id); if(!src)return;
  const payload={...src};
  payload.watch=t?.watch||false; payload.autoOrder=t?.autoOrder||false; payload.desiredQty=t?.desiredQty||1;
  if(t?.orderPriority!=null)payload.orderPriority=t.orderPriority;
  if(t?.budgetReserveOverride!=null)payload.budgetReserveOverride=t.budgetReserveOverride;
  if(t?.orderMemoryOption)payload.orderMemoryOption=t.orderMemoryOption;
  if(t?.orderStorageOption)payload.orderStorageOption=t.orderStorageOption;
  payload[field]=value;
  if(field==='autoOrder'&&value)payload.watch=true;
  if(field==='watch'&&!value)payload.autoOrder=false;
  const optimistic={watch:Boolean(payload.watch),autoOrder:Boolean(payload.autoOrder),desiredQty:Number(payload.desiredQty||1)};
  setTargetPending(id,optimistic); renderTable();
  try{
    const result=await api('/api/target','POST',payload);
    if(result?.target)state.data.targets[id]=result.target;
    await refreshState(false);
    toast(field==='watch'?'监控设置已更新':(value?'自动下单已预设；当前不可买时会等待目录恢复':'自动下单目标已关闭'));
  }catch(e){
    clearTargetPending(id); toast(e.message); await refreshState(false);
  }
}
async function updateQty(id,value){
  const src=ecoTargetSource(id), t=targetById(id); if(!src||!t)return;
  const desiredQty=Math.max(1,Math.min(50,Math.floor(n(value,1))));
  setTargetPending(id,{desiredQty}); renderTable();
  try{
    const result=await api('/api/target','POST',{...src,watch:t.watch,autoOrder:t.autoOrder,desiredQty,orderPriority:t.orderPriority??50,budgetReserveOverride:t.budgetReserveOverride||0,orderMemoryOption:t.orderMemoryOption||'',orderStorageOption:t.orderStorageOption||''});
    if(result?.target)state.data.targets[id]=result.target;
    await refreshState(false);
  }catch(e){clearTargetPending(id);toast(e.message);await refreshState(false)}
}
async function updatePriority(id,value){
  const src=ecoTargetSource(id), t=targetById(id); if(!src||!t)return;
  const p=Math.max(0,Math.min(100,Math.floor(n(value,50))));
  setTargetPending(id,{orderPriority:p}); renderTable();
  try{
    const result=await api('/api/target','POST',{...src,watch:t.watch,autoOrder:t.autoOrder,desiredQty:t.desiredQty,orderPriority:p,budgetReserveOverride:t.budgetReserveOverride||0,orderMemoryOption:t.orderMemoryOption||'',orderStorageOption:t.orderStorageOption||''});
    if(result?.target)state.data.targets[id]=result.target;
    await refreshState(false);
  }catch(e){clearTargetPending(id);toast(e.message);await refreshState(false)}
}

function productTargetId(row){
  if((row.productFamily||'')==='vps')return 'vps|'+String(row.planCode||'');
  if((row.productFamily||'')==='baremetalServers')return String(row.id||'');
  return '';
}
function productTargetFor(row){
  const id=productTargetId(row); return id?(state.data?.targets?.[id]||null):null;
}
function productTargetPayload(row,t={}){
  const family=row.productFamily||'';
  if(family==='vps')return {productFamily:'vps',planCode:row.planCode,name:row.name||row.planCode,vpsOs:t.vpsOs||'',watch:!!t.watch,autoOrder:!!t.autoOrder,desiredQty:t.desiredQty||1,orderPriority:t.orderPriority??50};
  if(family==='baremetalServers')return {productFamily:'baremetalServers',catalogId:row.id,name:row.name||row.planCode,dedicatedOs:t.dedicatedOs||'',allowDelayedAvailability:!!t.allowDelayedAvailability,watch:!!t.watch,autoOrder:!!t.autoOrder,desiredQty:t.desiredQty||1,orderPriority:t.orderPriority??50};
  return null;
}
function productPaymentHtml(row,target){
  if((row.productFamily||'')==='publicCloud')return '—';
  const d=state.data?.settings?.orderDefaults||{};
  const duration=target?.inheritPrice===false?(target.priceDuration||'—'):(d.priceDuration||'—');
  const mode=target?.inheritPrice===false?(target.priceMode||'—'):(d.priceMode||'—');
  const prefix=target?(target.inheritPrice===false?'':'继承 '):'全局 ';
  const autoPay=target?Boolean(target.autoPay??d.autoPay):Boolean(d.autoPay);
  return `${prefix}${esc(duration)}/${esc(mode)}<div class="muted">${autoPay?'AutoPay':'手动支付'}</div>`;
}
function productPeriodEstimateHtml(row,target){
  if((row.productFamily||'')==='publicCloud')return '—';
  const cfg=effectivePayment(row,target||{});
  const auto=(state.data?.productPricingEstimates||{})[row.id]||null;
  const targetEstimate=(target?.resolvedCheckoutEstimateAmount!==null
    && target?.resolvedCheckoutEstimateAmount!==undefined)
    ? {complete:!!target.resolvedCheckoutEstimateComplete,
       estimateOnly:!!target.resolvedCheckoutEstimateOnly||(!target.resolvedCheckoutEstimateComplete&&target.resolvedCheckoutEstimateReason==='checkout_profile_unavailable_projected'),
       reason:target.resolvedCheckoutEstimateReason||'',
       amount:target.resolvedCheckoutEstimateAmount,
       currency:target.resolvedCheckoutEstimateCurrency||target.resolvedPriceCurrency||row.currency||'',
       duration:target.effectivePriceDuration||cfg.duration,mode:target.effectivePriceMode||cfg.mode,
       baseAmount:target.resolvedPriceAmount,optionAmount:target.resolvedOptionPriceAmount,
       projectionMonths:target.resolvedCheckoutProjectionMonths,
       projectionSource:target.resolvedCheckoutProjectionSource||'',
       projectionSourceDuration:target.resolvedCheckoutProjectionSourceDuration||'',
       projectionSourceMode:target.resolvedCheckoutProjectionSourceMode||'',
       optionEstimateComplete:target.resolvedCheckoutOptionEstimateComplete,
       incompleteOptionFamilies:target.resolvedCheckoutIncompleteOptionFamilies||[]}
    : null;
  const estimate=(targetEstimate&&targetEstimate.duration===cfg.duration&&targetEstimate.mode===cfg.mode)
    ? targetEstimate
    : (auto&&auto.duration===cfg.duration&&auto.mode===cfg.mode?auto:null);
  if(estimate?.complete&&estimate.amount!==null&&estimate.amount!==undefined){
    const cur=estimate.currency||row.currency||'';
    const amount=Number(estimate.amount||0);
    const months=durationMonths(cfg.duration);
    const monthly=months&&amount>0?`<div class="muted">≈ ${esc(cur)} ${(amount/months).toFixed(2)}/mo</div>`:'';
    const breakdown=(estimate.baseAmount!==undefined&&estimate.baseAmount!==null)
      ?`<div class="muted">Plan ${Number(estimate.baseAmount||0).toFixed(2)} + 配置 ${Number(estimate.optionAmount||0).toFixed(2)}</div>`:'';
    return `<strong>${esc(cur)} ${amount.toFixed(2)}</strong><div class="muted">${esc(cfg.duration||'—')} / ${esc(cfg.mode||'—')}</div>${monthly}${breakdown}`;
  }
  if(estimate?.estimateOnly&&estimate.amount!==null&&estimate.amount!==undefined){
    const cur=estimate.currency||row.currency||'';
    const amount=Number(estimate.amount||0);
    const months=Number(estimate.projectionMonths||durationMonths(cfg.duration)||0);
    const monthly=Number(estimate.monthlyEquivalent||((months>0)?amount/months:0));
    const partial=estimate.optionEstimateComplete===false
      ?`<div class="price-unsupported">附加项价格不完整：${esc((estimate.incompleteOptionFamilies||[]).join(', ')||'unknown')}</div>`
      :'';
    return `<strong>≈ ${esc(cur)} ${amount.toFixed(2)}</strong>
      <div class="muted">${esc(cfg.duration||'—')} 参考估算 · ${esc(estimate.projectionSourceDuration||'P1M')}/${esc(estimate.projectionSourceMode||'default')} × ${months||'?'}</div>
      ${monthly>0?`<div class="muted">月等值 ≈ ${esc(cur)} ${monthly.toFixed(2)}</div>`:''}
      <div class="muted">该付款组合未获 checkout 价确认；仅用于比较，不代表可按 ${esc(cfg.duration||'—')}/${esc(cfg.mode||'—')} 下单。</div>
      ${partial}`;
  }
  if(auto&&!auto.complete){
    return `<span class="price-unsupported">估算不可用</span><div class="muted">${esc(auto.reason||'pricing incomplete')}</div>`;
  }
  if(target?.priceValidation==='blocked'){
    return `<span class="price-unsupported">周期/配置不可用</span><div class="muted">${esc(target.priceValidationMessage||target.lastOrderResult||'price preflight blocked')}</div>`;
  }
  return `<span class="muted">${state.ui.productPricingRefresh?'自动估算中…':'等待自动估算'}</span><div class="muted">${esc(cfg.duration||'—')} / ${esc(cfg.mode||'—')}</div>`;
}
function productAvailableLocations(row){
  const family=row.productFamily||'';
  if(family==='publicCloud')return `${row.region||'—'}${row.availabilityZone?` / ${row.availabilityZone}`:''}`;
  const catalog=(row.catalogDatacenters||[]).map(x=>String(x).toUpperCase());
  if(catalog.length)return catalog.join(', ');
  if(family==='vps'){
    const xs=(row.datacenterRules||[]).map(x=>String(x?.code||x?.rawCode||'').toUpperCase()).filter(Boolean);
    return [...new Set(xs)].join(', ')||'—';
  }
  const xs=(row.availability||[]).map(x=>String(x?.code||x?.datacenter||'').toUpperCase()).filter(Boolean);
  return [...new Set(xs)].join(', ')||'—';
}
function productRawAvailabilitySummary(row){
  return (row.availability||[]).map(x=>{
    const dc=String(x?.code||x?.datacenter||'').toUpperCase();
    const v=String(x?.availability||x?.status||'unknown');
    return dc?`${dc}=${v}`:v;
  }).join(', ');
}
function productStockHtml(row){
  const family=row.productFamily||'', status=String(row.status||'unknown');
  const dcs=(row.datacenters||[]).map(x=>String(x).toUpperCase());
  const err=row.availabilityError||'';
  if(family==='vps'){
    if(status==='available'&&dcs.length)return `<span class="stock yes">● ${esc(dcs.join(', '))}</span>`;
    if(status==='unavailable')return '<span class="stock no">○ Sold out</span>';
    return `<span class="stock no">○ Unknown</span>${err?`<div class="ghost-note">${esc(err)}</div>`:''}`;
  }
  if(family==='baremetalServers'){
    if(status==='in_stock'&&dcs.length)return `<span class="stock yes">● ${esc(dcs.join(', '))}</span>`;
    const raw=productRawAvailabilitySummary(row);
    if(status==='orderable')return `<span class="stock no">○ 延迟交付</span>${raw?`<div class="ghost-note">${esc(raw)}</div>`:''}`;
    if(status==='unavailable')return `<span class="stock no">○ Sold out</span>${raw?`<div class="ghost-note">${esc(raw)}</div>`:''}`;
    return `<span class="stock no">○ Unknown</span>${raw?`<div class="ghost-note">${esc(raw)}</div>`:''}${err?`<div class="ghost-note">${esc(err)}</div>`:''}`;
  }
  const loc=`${row.region||''}${row.availabilityZone?`/${row.availabilityZone}`:''}`;
  const yes=['available','in_stock'].includes(status);
  return `<span class="stock ${yes?'yes':'no'}">${yes?'●':'○'} ${esc(status||'unknown')}</span>${loc?`<div class="muted">${esc(loc)}</div>`:''}`;
}
function productOrderConfigHtml(row,target){
  const family=row.productFamily||'';
  if(family==='publicCloud')return '<span class="muted">只读</span>';
  const choices=row.osChoices||[];
  if(!choices.length)return '<span class="orderability ghost">⚠ OS 目录缺失</span>';
  const os=family==='vps'?target?.vpsOs:target?.dedicatedOs;
  if(!target)return '<span class="orderability unknown">○ 待设置目标</span>';
  if(!os)return '<span class="orderability ghost">⚠ 待选择 OS</span>';
  const safe=family==='vps'?target.vpsPreflightStatus==='safe':target.baremetalPreflightStatus==='safe';
  return safe
    ? `<span class="orderability yes">✓ 订单配置有效</span><div class="muted">${esc(os)}</div>`
    : `<span class="orderability unknown">○ 待下单预检</span><div class="muted">${esc(os)}</div>`;
}
function productAvailabilityTokenOrderable(value){
  const s=String(value||'').trim().toLowerCase();
  return Boolean(s)&&!['unavailable','unknown','comingsoon','coming_soon','none','null'].includes(s);
}
function productAvailabilityTokenImmediate(value){
  return /^1h(?:-|$)/i.test(String(value||'').trim());
}
function productEligibleDatacenters(row,target){
  const family=row.productFamily||'';
  if(family==='vps'){
    if(target?.lastCheckAt&&Array.isArray(target.lastDatacenters))return target.lastDatacenters.map(x=>String(x).toLowerCase());
    return row.status==='available'?(row.datacenters||[]).map(x=>String(x).toLowerCase()):[];
  }
  if(family==='baremetalServers'){
    if(target?.lastCheckAt&&Array.isArray(target.baremetalEligibleDatacenters))return target.baremetalEligibleDatacenters.map(x=>String(x).toLowerCase());
    const raw=row.availability||[];
    const allowDelayed=Boolean(target?.allowDelayedAvailability);
    return raw.filter(x=>allowDelayed
        ?productAvailabilityTokenOrderable(x?.availability)
        :productAvailabilityTokenImmediate(x?.availability))
      .map(x=>String(x?.code||x?.datacenter||'').toLowerCase()).filter(Boolean);
  }
  return [];
}
function productStrategyHtml(row,target){
  if((row.productFamily||'')==='publicCloud')return '—';
  const av=productEligibleDatacenters(row,target);
  const d=datacenterStrategyDecision(av);
  if(d.dc)return `<span class="decision yes">✓ ${esc(d.dc.toUpperCase())}</span>`;
  let reason=d.reason;
  if(!av.length && row.productFamily==='baremetalServers' && row.status==='orderable' && !target?.allowDelayedAvailability)reason='仅延迟交付';
  else if(!av.length && row.status==='unknown')reason='库存未知';
  return `<span class="decision no">○ ${esc(reason)}</span>`;
}
function productWatchIndexHtml(targetId){
  const p=predictionFor(targetId);
  return p?`<span class="watch-pill band-${esc(p.band)}">${Number(p.watchIndex).toFixed(1)}</span><div class="muted">置信 ${Number(p.confidence).toFixed(0)}%</div>`:'—';
}
function productBudgetHtml(target){
  if(!target||target.budgetReserveAmount===null||target.budgetReserveAmount===undefined)return '—';
  return `${esc(target.budgetCurrency||state.data?.budget?.currency||'')} ${Number(target.budgetReserveAmount).toFixed(2)}${target.budgetValidation==='blocked'?`<div class="budget-block">${esc(target.budgetValidationReason||'预算阻止')}</div>`:''}`;
}
function renderProductCatalogs(){
  if(!state.data)return;
  const catalogs=state.data.productCatalogs||{}, rt=state.data.runtime||{};
  const rows=[];
  for(const family of ['vps','baremetalServers','publicCloud']){
    for(const row of (catalogs[family]||[]))rows.push(row);
  }
  const counts={
    vps:(catalogs.vps||[]).length,
    baremetalServers:(catalogs.baremetalServers||[]).length,
    publicCloud:(catalogs.publicCloud||[]).length
  };
  const gpuRows=(catalogs.publicCloud||[]).filter(x=>Number(x.gpus||0)>0);
  const immediateRows=rows.filter(x=>['available','in_stock'].includes(String(x.status||''))).length;
  $('#productCatalogSummary').innerHTML=[
    `<div class="stat"><span>VPS</span><strong>${counts.vps}</strong></div>`,
    `<div class="stat"><span>标准 Bare Metal 配置</span><strong>${counts.baremetalServers}</strong></div>`,
    `<div class="stat"><span>Public Cloud AZ 行</span><strong>${counts.publicCloud}</strong></div>`,
    `<div class="stat"><span>GPU AZ 行</span><strong>${gpuRows.length}</strong></div>`,
    `<div class="stat"><span>即时库存行</span><strong>${immediateRows}</strong></div>`
  ].join('');
  const shown=rows.slice(0,600);
  $('#productRows').innerHTML=shown.length?shown.map(r=>{
    const family=r.productFamily||'', t=productTargetFor(r), tid=productTargetId(r);
    const config=family==='vps'
      ? `OS ${Number((r.osChoices||[]).length)} 种 · Catalog DC ${Number((r.catalogDatacenters||[]).length)}${t?.vpsOs?`<div class="muted">目标 OS：${esc(t.vpsOs)}</div>`:''}`
      :(family==='publicCloud'
        ? `${Number(r.vcpus||0)} vCPU · ${Math.round(Number(r.ramMB||0)/1024)} GB RAM · ${Number(r.diskGB||0)} GB${Number(r.gpus||0)>0?` · GPU×${Number(r.gpus)}`:''}`
        :`${esc(r.memory||'默认内存')} · ${esc(r.storage||r.systemStorage||'默认存储')}${t?.dedicatedOs?`<div class="muted">目标 OS：${esc(t.dedicatedOs)}</div>`:''}`);
    const price=r.monthlyPrice===null||r.monthlyPrice===undefined?(family==='publicCloud'?'按用量':'—'):`${esc(r.currency||'')} ${Number(r.monthlyPrice).toFixed(2)}`;
    const targetState=t?.review?'REVIEW':(t?.lastState||t?.lastOrderResult||(t?'已配置':'—'));
    const isOrderableFamily=family==='vps'||family==='baremetalServers';
    const watchCell=isOrderableFamily?`<span class="admin-input-wrap" data-admin-action="修改${esc(productFamilyLabels[family]||family)}监控状态"><input type="checkbox" class="product-watch admin-control" data-target-id="${esc(tid)}" ${t?.watch?'checked':''}><i class="admin-mini-shield">🛡</i></span>`:'—';
    const autoCell=isOrderableFamily?`<span class="admin-input-wrap" data-admin-action="修改${esc(productFamilyLabels[family]||family)}自动下单"><input type="checkbox" class="product-auto admin-control" data-target-id="${esc(tid)}" ${t?.autoOrder?'checked':''} ${t?.review?'disabled':''}><i class="admin-mini-shield">🛡</i></span>`:'—';
    const priorityCell=isOrderableFamily?`<span class="admin-input-wrap admin-input-number"><input type="number" class="product-priority admin-control" data-target-id="${esc(tid)}" min="0" max="100" value="${t?.orderPriority??50}" ${t?'':'disabled'}><i class="admin-mini-shield">🛡</i></span>`:'—';
    const qtyCell=isOrderableFamily?`<span class="admin-input-wrap admin-input-number"><input type="number" class="product-qty admin-control" data-target-id="${esc(tid)}" min="1" max="50" value="${t?.desiredQty||1}" ${t?'':'disabled'}><i class="admin-mini-shield">🛡</i></span> / ${t?.completedQty||0}`:'—';
    const action=family==='vps'
      ? `<button class="vps-target-btn" data-plan="${esc(r.planCode)}">${t?'设置':'监控 / 抢购'}</button>`
      :(family==='baremetalServers'?`<button class="baremetal-target-btn" data-id="${esc(r.id)}">${t?'设置':'监控 / 抢购'}</button>`:'<span class="muted">只读库存</span>');
    return `<tr>
      <td>${esc(productFamilyLabels[family]||family)}</td>
      <td><strong>${esc(r.name||r.planCode)}</strong><div class="mono muted">${esc(r.range?`${r.range} · ${r.planCode}`:r.planCode)}</div></td>
      <td>${config}</td>
      <td>${price}</td>
      <td>${productPaymentHtml(r,t)}</td>
      <td>${productPeriodEstimateHtml(r,t)}</td>
      <td>${esc(productAvailableLocations(r))}</td>
      <td>${productStockHtml(r)}</td>
      <td>${productOrderConfigHtml(r,t)}</td>
      <td>${productStrategyHtml(r,t)}</td>
      <td>${isOrderableFamily?productWatchIndexHtml(tid):'—'}</td>
      <td>${watchCell}</td>
      <td>${autoCell}</td>
      <td>${priorityCell}</td>
      <td>${qtyCell}</td>
      <td>${isOrderableFamily?productBudgetHtml(t):'—'}</td>
      <td class="decision ${t?.review?'review':''}">${esc(targetState)}</td>
      <td>${action}</td>
    </tr>`;
  }).join(''):'<tr><td colspan="18" class="muted">暂无附加产品目录。请在运行参数启用 VPS / 标准 Bare Metal / Public Cloud。</td></tr>';
  const errors=rt.productCatalogErrors||{};
  const notes=[];
  if(Object.keys(errors).length)notes.push('目录错误：'+Object.entries(errors).map(([k,v])=>`${productFamilyLabels[k]||k}: ${v}`).join(' | '));
  const enabledFamilies=new Set(state.data?.settings?.productFamilies||['eco']);
  if(enabledFamilies.has('publicCloud')&&!state.data?.settings?.cloudProjectService&&counts.publicCloud===0&&!errors.publicCloud){
    notes.push('Public Cloud：未配置 Project ID，已跳过（也可通过 OVH_CLOUD_PROJECT_SERVICE 提供）。');
  }
  if(rows.length>shown.length)notes.push(`UI 仅显示前 ${shown.length}/${rows.length} 行；后端缓存保留全部结果。`);
  $('#productCatalogNote').textContent=notes.join(' ');
  document.querySelectorAll('.vps-target-btn').forEach(b=>b.addEventListener('click',()=>openVpsTarget(b.dataset.plan)));
  document.querySelectorAll('.baremetal-target-btn').forEach(b=>b.addEventListener('click',()=>openBaremetalTarget(b.dataset.id)));
  document.querySelectorAll('.product-watch').forEach(x=>x.addEventListener('change',()=>updateProductTargetField(x.dataset.targetId,'watch',x.checked)));
  document.querySelectorAll('.product-auto').forEach(x=>x.addEventListener('change',()=>updateProductTargetField(x.dataset.targetId,'autoOrder',x.checked)));
  document.querySelectorAll('.product-priority').forEach(x=>x.addEventListener('change',()=>updateProductTargetField(x.dataset.targetId,'orderPriority',Math.max(0,Math.min(100,Math.floor(n(x.value,50)))))));
  document.querySelectorAll('.product-qty').forEach(x=>x.addEventListener('change',()=>updateProductTargetField(x.dataset.targetId,'desiredQty',Math.max(1,Math.min(50,Math.floor(n(x.value,1)))))));
  updateAdminControlMarkers();
}
function productRowByTargetId(targetId){
  if(String(targetId).startsWith('vps|')){
    const plan=String(targetId).slice(4); return (state.data?.productCatalogs?.vps||[]).find(x=>x.planCode===plan)||null;
  }
  return (state.data?.productCatalogs?.baremetalServers||[]).find(x=>x.id===targetId)||null;
}
async function updateProductTargetField(targetId,field,value){
  const row=productRowByTargetId(targetId); if(!row)return;
  const existing=state.data?.targets?.[targetId]||{};
  if(field==='autoOrder'&&value){
    if((row.productFamily==='vps'&&!existing.vpsOs)||(row.productFamily==='baremetalServers'&&!existing.dedicatedOs)){
      toast('启用自动下单前先在“设置”里选择操作系统。');
      if(row.productFamily==='vps')openVpsTarget(row.planCode);else openBaremetalTarget(row.id);
      renderProductCatalogs(); return;
    }
  }
  const draft={...existing}; draft[field]=value;
  if(field==='autoOrder'&&value)draft.watch=true;
  if(field==='watch'&&!value)draft.autoOrder=false;
  const payload=productTargetPayload(row,draft);
  try{
    const result=await api('/api/target','POST',payload,180000);
    if(result?.target)state.data.targets[targetId]=result.target;
    await refreshState(false); renderProductCatalogs();
    toast(field==='watch'?'监控设置已更新':field==='autoOrder'?'自动下单设置已更新':'目标参数已更新');
  }catch(e){toast(e.message);await refreshState(false);renderProductCatalogs()}
}

function openBaremetalTarget(rowId){
  const row=(state.data?.productCatalogs?.baremetalServers||[]).find(x=>x.id===rowId); if(!row)return;
  const t=state.data?.targets?.[rowId]||{};
  $('#baremetalTargetId').value=rowId; $('#baremetalTargetPlanLabel').value=`${row.name||row.planCode} · ${row.planCode}`;
  $('#baremetalTargetConfig').value=`${row.memory||'默认内存'} · ${row.storage||row.systemStorage||'默认存储'} · ${(row.datacenters||[]).map(x=>String(x).toUpperCase()).join(', ')||'当前无现货位置'}`;
  const os=[...(row.osChoices||[])]; if(t.dedicatedOs&&!os.includes(t.dedicatedOs))os.unshift(t.dedicatedOs);
  $('#baremetalTargetOs').innerHTML=os.length?os.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join(''):'<option value="">OS 目录尚未解析</option>';
  if(t.dedicatedOs)$('#baremetalTargetOs').value=t.dedicatedOs;
  $('#baremetalTargetQty').value=t.desiredQty||1; $('#baremetalTargetPriority').value=t.orderPriority??50;
  $('#baremetalTargetWatch').checked=t.watch!==false; $('#baremetalTargetAuto').checked=!!t.autoOrder;
  $('#baremetalTargetDelayed').checked=!!t.allowDelayedAvailability;
  $('#baremetalTargetDialog').showModal();
}
function openVpsTarget(planCode){
  const row=(state.data?.productCatalogs?.vps||[]).find(x=>x.planCode===planCode); if(!row)return;
  const id='vps|'+planCode, t=state.data?.targets?.[id]||{};
  $('#vpsTargetPlan').value=planCode; $('#vpsTargetPlanLabel').value=`${row.name||planCode} · ${planCode}`;
  $('#vpsTargetConfig').value=`OS ${(row.osChoices||[]).length} 种 · Catalog DC ${(row.catalogDatacenters||[]).length} · ${(row.datacenters||[]).map(x=>String(x).toUpperCase()).join(', ')||'当前无现货位置'}`;
  const os=[...(row.osChoices||[])]; if(t.vpsOs&&!os.includes(t.vpsOs))os.unshift(t.vpsOs);
  $('#vpsTargetOs').innerHTML=os.length?os.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join(''):'<option value="">OS 目录尚未解析</option>';
  if(t.vpsOs)$('#vpsTargetOs').value=t.vpsOs;
  $('#vpsTargetQty').value=t.desiredQty||1; $('#vpsTargetPriority').value=t.orderPriority??50;
  $('#vpsTargetWatch').checked=t.watch!==false; $('#vpsTargetAuto').checked=!!t.autoOrder;
  $('#vpsTargetDialog').showModal();
}

function openManualEcoTarget(){
  $('#manualEcoCategory').value='kimsufi'; $('#manualEcoPlan').value=''; $('#manualEcoName').value='';
  $('#manualEcoMemory').value=''; $('#manualEcoStorage').value=''; $('#manualEcoOrderMemory').value=''; $('#manualEcoOrderStorage').value='';
  $('#manualEcoQty').value='1'; $('#manualEcoPriority').value='50'; $('#manualEcoWatch').checked=true; $('#manualEcoAuto').checked=false;
  $('#manualEcoTargetDialog').showModal();
}
async function saveManualEcoTarget(){
  const plan=$('#manualEcoPlan').value.trim(), memory=$('#manualEcoMemory').value.trim(), storage=$('#manualEcoStorage').value.trim();
  if(!plan){toast('Plan Code 不能为空');return}
  const autoOrder=$('#manualEcoAuto').checked;
  if(autoOrder&&(!memory||!storage)){toast('预设自动下单需要填写精确 Memory 与 Storage 配置；只监控时可以留空。');return}
  const payload={
    productFamily:'eco',category:$('#manualEcoCategory').value,planCode:plan,name:$('#manualEcoName').value.trim()||plan,
    memory,storage,orderMemoryOption:$('#manualEcoOrderMemory').value.trim(),orderStorageOption:$('#manualEcoOrderStorage').value.trim(),
    watch:$('#manualEcoWatch').checked||autoOrder,autoOrder,desiredQty:Math.max(1,Math.min(50,Math.floor(n($('#manualEcoQty').value,1)))),
    orderPriority:Math.max(0,Math.min(100,Math.floor(n($('#manualEcoPriority').value,50))))
  };
  try{
    const result=await api('/api/target','POST',payload,180000);
    if(result?.target)state.data.targets[result.target.id]=result.target;
    $('#manualEcoTargetDialog').close(); await refreshState(true);
    toast(autoOrder?'目录外目标已预设并武装；等待目录恢复':'监控目标已预设');
  }catch(e){toast(e.message)}
}
function renderStatus(){
  const d=state.data;
  if(!d?.runtime||!d?.settings)return;
  const rt=d.runtime, s=d.settings;
  const arm=$('#globalArm'); arm.checked=!!s.autoOrderArmed; arm.closest('.arm-switch').classList.toggle('armed',arm.checked);
  const bp=s.budgetPolicy||{}, autoPay=!!s.orderDefaults?.autoPay;
  const finiteBudgetSafe=!autoPay||bp.requireFiniteForAutoPay===false||(!!bp.enabled&&Number(bp.totalLimit||0)>0);
  const caps=rt.cliCapabilities||{}, multi=caps.multiCategoryStatus||'not_probed';
  const multiSelected=(s.categories||[s.category||'kimsufi']).some(x=>x!=='kimsufi');
  let cliClass=rt.cliFound?'good':'bad', cliText=rt.cliFound?'CLI ✓':'CLI ✕';
  if(rt.cliFound){
    const ver=caps.version?(' '+caps.version):(caps.status==='not_probed'?'':' 版本未知');
    if(caps.status==='incompatible'||multi==='unsupported'){
      cliClass='bad'; cliText=`CLI${ver} · 能力不兼容`;
    }else if(multi==='known_old'){
      cliClass=multiSelected?'bad':'warn'; cliText=`CLI${ver} · 多系列需 ≥1.3.0`;
    }else if(multi==='unknown_version'){
      cliClass='warn'; cliText='CLI 版本未知 · 多系列能力已探测';
    }else if(multi==='trusted'){
      cliClass='good'; cliText=`CLI${ver} · Multi-category ✓`;
    }else{
      cliClass='warn'; cliText=`CLI${ver||''} · 能力待探测`;
    }
  }
  const cliTitle=(caps.errors||[]).join(' | ')||caps.versionText||'';
  $('#statusStrip').innerHTML=[
    `<div class="badge ${cliClass}" title="${esc(cliTitle)}">${esc(cliText)}</div>`,
    `<div class="badge ${rt.authReady?'good':'warn'}">OVH 凭证 ${rt.authReady?'✓':'缺 '+rt.missingCredentials.join(', ')}</div>`,
    `<div class="badge ${rt.catalogRefreshing?'warn':'good'}">目录 ${rt.catalogRefreshing?'刷新中':'已缓存'}</div>`,
    `<div class="badge">目录时间 ${esc(fmtTime(rt.catalogUpdatedAt))}</div>`,
    `<div class="badge">最近轮询 ${esc(fmtTime(rt.lastPollAt))}</div>`,
    `<div class="badge ${rt.workerAlive?'good':'bad'}">Worker ${rt.workerAlive?'✓':'已停止'}</div>`,
    `<div class="badge ${rt.storageWritable?'good':'bad'}" title="${esc(rt.storageError||'')}">存储 ${rt.storageWritable?'✓':'不可写 · 自动下单已解除武装'}</div>`,
    `<div class="badge ${rt.memoryDegraded?'bad':(rt.pythonBits===32?'warn':'good')}" title="${esc(rt.memoryError||'')}">内存 ${rt.memoryDegraded?'压力故障 · 自动下单已解除武装':(rt.pythonBits===32?'32-bit Python ⚠':'✓')}</div>`,
    autoPay?`<div class="badge ${finiteBudgetSafe?'good':'bad'}">AutoPay 预算 ${finiteBudgetSafe?'✓':'未设置有限总预算'}</div>`:'',
    s.notifications?.telegramEnabled?`<div class="badge ${rt.telegramTokenReady?'good':'warn'}">Telegram Token ${rt.telegramTokenReady?'✓':'未提供'}</div>`:'',
    rt.notificationLastError?`<div class="badge bad">通知错误：${esc(rt.notificationLastError)}</div>`:'',
    d.demo?'<div class="badge warn">DEMO：下单被后端阻止</div>':''
  ].join('');
  updatePaymentScanButton();
}
function sectionDirty(section){ return state.ui.dirtySections.has(section); }
function dirtyHintId(section){
  return ({runtime:'settingsDirtyHint',budget:'budgetDirtyHint',notifications:'notificationDirtyHint',strategy:'strategyDirtyHint'})[section]||'';
}
function updateDirtyHint(section){
  const id=dirtyHintId(section); if(!id)return;
  const h=$('#'+id); if(!h)return;
  if(sectionDirty(section)){
    h.textContent=section==='strategy'?'● 正在保存…':'● 有未保存修改';
    h.classList.add('settings-dirty');
  }else{
    h.textContent=''; h.classList.remove('settings-dirty');
  }
}
function markSectionDirty(section){ state.ui.dirtySections.add(section); updateDirtyHint(section); }
function clearSectionDirty(section){ state.ui.dirtySections.delete(section); updateDirtyHint(section); }
function markSettingsDirty(){ markSectionDirty('runtime'); }
function clearSettingsDirty(){ clearSectionDirty('runtime'); }

function renderSettings(force=false){
  const s=state.data.settings, st=s.dcStrategy, dcs=state.data.runtime.knownDatacenters||[];
  const initial=!state.ui.settingsInitialized;

  if(force||initial||!sectionDirty('runtime')){
    $('#exePath').value=s.exe||''; $('#endpoint').value=s.endpoint; $('#country').value=s.country;
    const categories=new Set(s.categories||[s.category||'kimsufi']);
    document.querySelectorAll('.category-setting').forEach(x=>{x.checked=categories.has(x.value)});
    const productFamilies=new Set(s.productFamilies||['eco']);
    document.querySelectorAll('.product-family-setting').forEach(x=>{x.checked=x.value==='eco'||productFamilies.has(x.value)});
    $('#cloudProjectService').value=s.cloudProjectService||'';
    $('#pollInterval').value=s.pollIntervalSeconds; $('#catalogInterval').value=s.catalogRefreshSeconds;
    $('#priceDuration').value=s.orderDefaults.priceDuration||''; $('#priceMode').value=s.orderDefaults.priceMode||'';
    renderGlobalPaymentProfiles(s.orderDefaults.priceDuration||'',s.orderDefaults.priceMode||'');
    syncPaymentPresetUi(false);
    $('#autoPay').checked=!!s.orderDefaults.autoPay; $('#orderPriceCap').value=s.orderDefaults.catalogMonthlyPriceCap??'';
  }

  const bp=s.budgetPolicy||{};
  if(force||initial||!sectionDirty('budget')){
    $('#budgetEnabled').checked=!!bp.enabled; $('#budgetCurrency').value=bp.currency||'EUR';
    $('#budgetTotal').value=bp.totalLimit??0; $('#budgetBaseline').value=bp.baselineReserved??0;
    $('#budgetPerOrderCap').value=bp.perOrderReserveCap??0; $('#budgetBufferPercent').value=bp.bufferPercent??10;
    $('#budgetBufferFixed').value=bp.bufferFixed??0;
  }
  renderBudgetSummary();

  const nt=s.notifications||{};
  if(force||initial||!sectionDirty('notifications')){
    $('#notifyEnabled').checked=nt.enabled!==false; $('#notifyDesktop').checked=nt.desktop!==false;
    $('#telegramEnabled').checked=!!nt.telegramEnabled; $('#telegramChatId').value=nt.telegramChatId||'';
    $('#telegramTokenEnv').value=nt.telegramTokenEnv||'KSC_TELEGRAM_BOT_TOKEN'; $('#heartbeatHours').value=nt.heartbeatHours??6;
    renderNotificationControls();
  }
  renderNotificationSummary();

  if(force||initial||!sectionDirty('strategy')){
    $('#dcMode').value=st.mode; $('#fallback').value=st.fallback;
    $('#fixedDc').innerHTML=dcs.map(x=>`<option value="${esc(x)}">${esc(x.toUpperCase())}</option>`).join('');
    $('#fixedDc').value=st.fixed;
    renderDcControls();
  }

  state.ui.settingsInitialized=true;
}
function renderBudgetSummary(){
  const b=state.data.budget||{}, rem=b.remaining==null?'不限':`${esc(b.currency)} ${Number(b.remaining).toFixed(2)}`;
  const bp=state.data.settings?.budgetPolicy||{};
  const autoPaySafety=bp.requireFiniteForAutoPay!==false?' · 🛡 AutoPay 要求有限总预算':'';
  $('#budgetSummary').innerHTML=`${b.enabled?'🟠 已启用':'⚪ 未启用'} · 币种 ${esc(b.currency||'EUR')} · 已占用 <strong>${Number(b.usedReserved||0).toFixed(2)}</strong> · 剩余 <strong>${rem}</strong>${autoPaySafety}${b.foreignEntryCount?` · <span class="budget-block">${b.foreignEntryCount} 条其他币种账本未计入</span>`:''}`;
  const rows=b.entries||[];
  $('#budgetLedger').innerHTML=rows.length?rows.map(x=>`<div class="ledger-row"><span>${esc(fmtTime(x.time))}</span><span class="mono">${esc(x.targetId)}</span><span>基础 ${esc(x.currency)} ${Number(x.baseAmount||0).toFixed(2)}</span><span>占用 ${esc(x.currency)} ${Number(x.reservedAmount||0).toFixed(2)}</span></div>`).join(''):'<div class="muted">暂无 v0.3 预算账本记录</div>';
}
function renderNotificationControls(){
  const nt=state.data.settings.notifications||{}, enabled=new Set(nt.events||[]);
  $('#notificationEvents').innerHTML=Object.entries(notificationEventLabels).map(([k,v])=>`<label class="chip"><input class="notify-event" type="checkbox" value="${k}" ${enabled.has(k)?'checked':''}> ${esc(v)}</label>`).join('');
  document.querySelectorAll('.notify-event').forEach(x=>x.addEventListener('change',()=>markSectionDirty('notifications')));
}
function renderNotificationSummary(){
  const nt=state.data.settings.notifications||{}, rt=state.data.runtime||{};
  $('#notificationSummary').innerHTML=`${nt.enabled!==false?'🟢 通知启用':'⚪ 通知关闭'} · 桌面 ${nt.desktop!==false?'开启':'关闭'} · Telegram ${nt.telegramEnabled?'开启':'关闭'} · Token ${rt.telegramTokenReady?'已加载':'未加载'}${rt.notificationLastError?` · <span class="budget-block">${esc(rt.notificationLastError)}</span>`:''}`;
  const rows=state.data.notifications||[];
  $('#notificationHistory').innerHTML=rows.length?rows.slice(0,20).map(x=>`<div class="notify-history-row ${esc(x.severity||'')}"><span>${esc(fmtTime(x.time))}</span><strong>${esc(x.event)}</strong><span>${esc(x.title)} · ${esc(x.message)}</span></div>`).join(''):'<div class="muted">暂无通知记录</div>';
}
function selectedNotificationEvents(){ return [...document.querySelectorAll('.notify-event:checked')].map(x=>x.value); }

function renderGlobalPaymentProfiles(currentDuration,currentMode){
  const data=state.data?.paymentProfiles||{}, profiles=data.profiles||[], sel=$('#paymentPreset');
  const currentKey=`${currentDuration}|||${currentMode}`;
  let options=profiles.map(x=>`<option value="${esc(x.duration)}|||${esc(x.mode)}">${esc(x.duration)} / ${esc(x.mode)} · ${x.supportCount}/${data.catalogPlanCount||'?'} plans${x.sampleDescription?' · '+esc(x.sampleDescription):''}</option>`);
  if(!profiles.some(x=>`${x.duration}|||${x.mode}`===currentKey) && currentDuration && currentMode){
    options.unshift(`<option value="${esc(currentKey)}">当前 ${esc(currentDuration)} / ${esc(currentMode)}（缓存中未发现）</option>`);
  }
  options.push('<option value="custom">自定义 duration / mode</option>');
  sel.innerHTML=options.join('');
  sel.value=[...sel.options].some(o=>o.value===currentKey)?currentKey:'custom';
  const custom=sel.value==='custom'; $('#priceDuration').disabled=!custom; $('#priceMode').disabled=!custom;
  $('#paymentScanStatus').textContent=`已缓存 ${data.cachedPlanCount||0}/${data.catalogPlanCount||0} 个 Plan 的付款价；扫描后会汇总当前目录全部实际组合。`;
}
function syncPaymentPresetUi(applyPreset=true){
  const preset=$('#paymentPreset').value;
  if(applyPreset&&preset!=='custom'){
    const [duration,mode]=preset.split('|||'); $('#priceDuration').value=duration||''; $('#priceMode').value=mode||'';
  }
  const custom=preset==='custom'; $('#priceDuration').disabled=!custom; $('#priceMode').disabled=!custom;
}

function renderDcControls(){
  const st=state.data.settings.dcStrategy, dcs=state.data.runtime.knownDatacenters||[];
  $('#fixedWrap').style.display=st.mode==='fixed'?'flex':'none';
  $('#fallback').disabled=!(st.mode==='priority'||st.mode==='whitelist');
  $('#dcChecks').style.display=(st.mode==='any'||st.mode==='fixed')?'none':'flex';
  $('#priorityBox').style.display=st.mode==='priority'?'block':'none';
  $('#dcChecks').innerHTML=dcs.map(dc=>`<label class="chip"><input class="dc-check" type="checkbox" value="${esc(dc)}" ${(st.selected||[]).includes(dc)?'checked':''}> ${esc(dc.toUpperCase())}</label>`).join('');
  document.querySelectorAll('.dc-check').forEach(x=>x.addEventListener('change',saveStrategyFromUi));
  const pri=(st.priority||[]).filter(x=>dcs.includes(x)); dcs.forEach(x=>{if(!pri.includes(x))pri.push(x)});
  $('#priorityList').innerHTML=pri.map((dc,i)=>`<div class="priority-item"><strong>${esc(dc.toUpperCase())}</strong><button class="pup" data-dc="${dc}" ${i===0?'disabled':''}>↑</button><button class="pdown" data-dc="${dc}" ${i===pri.length-1?'disabled':''}>↓</button></div>`).join('');
  document.querySelectorAll('.pup,.pdown').forEach(b=>b.addEventListener('click',async e=>{e.preventDefault();const cur=[...(state.data.settings.dcStrategy.priority||[])],i=cur.indexOf(b.dataset.dc),j=b.classList.contains('pup')?i-1:i+1;if(i>=0&&j>=0&&j<cur.length){[cur[i],cur[j]]=[cur[j],cur[i]];state.data.settings.dcStrategy.priority=cur;await saveStrategyFromUi()}}));
  let summary=`当前：${st.mode}`;
  if(st.mode==='fixed')summary+=` · 只接受 ${String(st.fixed).toUpperCase()}`;
  if(['priority','whitelist','exclude'].includes(st.mode))summary+=` · 选择 ${((st.selected||[]).map(x=>x.toUpperCase()).join(', ')||'无')}`;
  if(['priority','whitelist'].includes(st.mode))summary+=` · ${st.fallback==='any'?'允许回退':'不回退'}`;
  $('#strategySummary').textContent=summary;
}
async function saveStrategyFromUi(){
  const st=JSON.parse(JSON.stringify(state.data.settings.dcStrategy));
  st.mode=$('#dcMode').value; st.fixed=$('#fixedDc').value; st.fallback=$('#fallback').value;
  st.selected=[...document.querySelectorAll('.dc-check:checked')].map(x=>x.value);
  markSectionDirty('strategy');
  try{
    const result=await api('/api/settings','POST',{dcStrategy:st,orderDefaults:{catalogMonthlyPriceCap:n($('#orderPriceCap').value,0)}},12000);
    // Apply the POST response directly. Do not clear the draft and then wait on
    // /api/state; that was the v0.16 window where old values could redraw.
    applySavedSettings(result,'strategy');
    toast('机房策略已保存');
    void refreshAnalytics();
  }catch(e){
    // Keep the section dirty so the user's current selections are not overwritten.
    toast(e.message);
  }
}

function setPriceProfileOptions(prices,currentDuration='',currentMode=''){
  const sel=$('#priceProfile');
  const rows=prices||[];
  sel.innerHTML=rows.length?rows.map((x,i)=>`<option value="${i}" data-duration="${esc(x.duration)}" data-mode="${esc(x.mode)}" data-price="${esc(x.price||'')}" data-desc="${esc(x.description||'')}">${esc(x.duration)} / ${esc(x.mode)} · ${esc(x.price||'')}</option>`).join(''):'<option value="">没有可用付款组合</option>';
  const hit=rows.findIndex(x=>x.duration===currentDuration&&x.mode===currentMode);
  if(hit>=0)sel.value=String(hit);
  updatePriceProfileDetail();
}
function updatePriceProfileDetail(){
  const opt=$('#priceProfile').selectedOptions[0];
  if($('#inheritPrice').checked){
    const d=state.data.settings.orderDefaults; $('#priceProfileDetail').textContent=`继承全局：${d.priceDuration} / ${d.priceMode}。真实下单前仍会检查该 Plan 是否支持。`; return;
  }
  if(!opt||opt.value===''){ $('#priceProfileDetail').textContent='尚未读取/选择本型号付款组合。'; return; }
  $('#priceProfileDetail').textContent=`${opt.dataset.duration} / ${opt.dataset.mode} · ${opt.dataset.price||''}${opt.dataset.desc?' · '+opt.dataset.desc:''}`;
}
async function loadPricesForDialog(){
  const id=$('#dialogTargetId').value,t=targetById(id); if(!t)return;
  try{
    $('#loadPrices').disabled=true; $('#loadPrices').textContent='读取中...';
    const r=await api('/api/prices','POST',{planCode:t.planCode});
    setPriceProfileOptions(r.prices,t.priceDuration||'',t.priceMode||'');
    await refreshEcoPricingSection(); renderTable();
    toast(`读取到 ${r.prices.length} 个付款组合`);
  }catch(e){toast(e.message)}finally{$('#loadPrices').disabled=false;$('#loadPrices').textContent='读取付款周期'}
}
function openAdvanced(id){
  const t=targetById(id); if(!t)return;
  $('#dialogTargetId').value=id; $('#dialogTitle').textContent=`高级设置 · ${t.name}`;
  $('#orderMemoryOption').value=t.orderMemoryOption||''; $('#orderStorageOption').value=t.orderStorageOption||'';
  $('#inheritPrice').checked=t.inheritPrice!==false;
  $('#priceProfile').innerHTML=`<option value="">${t.inheritPrice!==false?'继承全局':'当前 '+esc(t.priceDuration||'')+' / '+esc(t.priceMode||'')+'（点读取付款周期校验）'}</option>`;
  $('#priceProfile').disabled=$('#inheritPrice').checked;
  $('#targetAutoPay').checked=!!t.autoPay; $('#targetPriority').value=t.orderPriority??50; $('#targetBudgetReserve').value=t.budgetReserveOverride??0;
  $('#reviewText').textContent=t.review?String(t.reviewReason||'REVIEW'):'';
  $('#clearReview').disabled=!t.review; updatePriceProfileDetail();
  $('#advancedDialog').showModal();
}
async function saveAdvanced(){
  const id=$('#dialogTargetId').value,t=targetById(id); if(!t)return;
  const inherit=$('#inheritPrice').checked;
  let duration=t.priceDuration||'', mode=t.priceMode||'';
  if(!inherit){
    const opt=$('#priceProfile').selectedOptions[0];
    if(!opt||!opt.dataset.duration||!opt.dataset.mode){toast('请先读取并选择该型号的付款周期');return}
    duration=opt.dataset.duration; mode=opt.dataset.mode;
  }
  const patch={orderPriority:Math.max(0,Math.min(100,Math.floor(n($('#targetPriority').value,50)))),budgetReserveOverride:Math.max(0,n($('#targetBudgetReserve').value,0)),orderMemoryOption:$('#orderMemoryOption').value.trim(),orderStorageOption:$('#orderStorageOption').value.trim(),inheritPrice:inherit,priceDuration:duration,priceMode:mode,autoPay:$('#targetAutoPay').checked};
  setTargetPending(id,patch);
  try{
    const result=await api('/api/target','POST',{planCode:t.planCode,category:t.category||'kimsufi',name:t.name,memory:t.memory,storage:t.storage,price:t.price,watch:t.watch,autoOrder:t.autoOrder,desiredQty:t.desiredQty,...patch});
    if(result?.target)state.data.targets[id]=result.target;
    $('#advancedDialog').close(); await refreshState(true); toast('高级设置已保存');
  }catch(e){clearTargetPending(id);toast(e.message);await refreshState(false)}
}
function renderPrediction(){
  const a=state.analytics;if(!a)return;
  const p=a.selectedPrediction;
  if(!p){
    $('#watchIndexSummary').innerHTML='<div class="muted">当前范围没有足够的补货历史。</div>';
    $('#watchComponents').innerHTML=''; $('#watchForecast').innerHTML='<div class="muted">暂无预测曲线</div>';
  }else{
    const peak=p.nextPeak;
    $('#watchIndexSummary').innerHTML=`<div class="watch-score"><strong>${Number(p.watchIndex).toFixed(1)}</strong><span>/100</span></div><div><div class="watch-label">${esc(p.label||p.targetId)}</div><div class="muted">${esc(p.band)} · 置信度 ${Number(p.confidence).toFixed(1)}% · ${p.sampleCount} 个窗口</div><div class="muted">${peak?`未来峰值 ${fmtUtcHour(peak.epoch)} · ${Number(peak.watchIndex).toFixed(1)}`:'未来峰值 —'}</div></div>`;
    const c=p.components||{};
    const comps=[['时段活跃度',c.slotActivity],['补货到点程度',c.cadenceDue],['机房策略匹配',c.dcFit],['捕获余量',c.captureMargin]];
    $('#watchComponents').innerHTML=comps.map(([name,val])=>`<div class="watch-comp"><span>${esc(name)}</span><div class="watch-comp-bar"><i style="width:${Math.max(0,Math.min(100,Number(val)||0))}%"></i></div><strong>${Number(val||0).toFixed(1)}</strong></div>`).join('')+`<div class="watch-meta">中位补货间隔：${esc(fmtDuration(p.medianGapSeconds))} · 距上次补货：${esc(fmtDuration(p.elapsedSinceLastStartSeconds))} · 中位观测窗口：${esc(fmtDuration(p.medianObservedSeconds))} · 衰减半衰期：${esc(p.halfLifeDays)} 天</div>`;
    const fc=p.forecast||[],max=Math.max(1,...fc.map(x=>Number(x.watchIndex)||0));
    $('#watchForecast').innerHTML=fc.length?`<div class="forecast-bars">${fc.map((x,i)=>`<div class="forecast-col" title="${fmtUtcHour(x.epoch)} · Watch ${Number(x.watchIndex).toFixed(1)} · 时段 ${Number(x.slotActivity).toFixed(1)} · 到点 ${Number(x.cadenceDue).toFixed(1)}"><div class="forecast-bar"><i style="height:${Math.max(4,100*Number(x.watchIndex)/max)}%"></i></div><span>${i%3===0?String(new Date(Number(x.epoch)*1000).getUTCHours()).padStart(2,'0'):''}</span></div>`).join('')}</div><div class="forecast-axis">UTC 小时 · 相对曲线高度按当前 24h 峰值归一</div>`:'<div class="muted">暂无预测曲线</div>';
  }
  const rows=a.predictions||[];
  $('#predictionRows').innerHTML=rows.length?rows.map(x=>{const c=x.components||{},peak=x.nextPeak;return `<tr><td>${x.rank}</td><td>${esc(x.label||x.targetId)}</td><td><strong>${Number(x.watchIndex).toFixed(1)}</strong><div class="muted">${esc(x.band)}</div></td><td>${Number(x.confidence).toFixed(1)}%</td><td>${Number(c.slotActivity||0).toFixed(1)}</td><td>${Number(c.cadenceDue||0).toFixed(1)}</td><td>${Number(c.dcFit||0).toFixed(1)}</td><td>${Number(c.captureMargin||0).toFixed(1)}</td><td>${peak?`${fmtUtcHour(peak.epoch)} · ${Number(peak.watchIndex).toFixed(1)}`:'—'}</td></tr>`}).join(''):'<tr><td colspan="9" class="muted">当前范围没有预测样本</td></tr>';
}

function renderAnalytics(){
  const a=state.analytics;if(!a)return;
  const s=a.summary||{}, hot=s.hottestSlot;
  const cards=[
    ['补货窗口',s.episodeCount??0],['已闭合窗口',s.closedEpisodeCount??0],['当前开放',s.currentlyOpenCount??0],
    ['中位观测时长',fmtDuration(s.medianObservedSeconds)],['可用于时长统计',s.durationEligibleCount??0],
    ['跨重启不连续',s.continuityUncertainClosedCount??0],['最活跃机房',s.mostActiveDatacenter?String(s.mostActiveDatacenter).toUpperCase():'—'],
    ['高频时段',hot?`${weekdayNames[hot.weekday]} ${String(hot.hour).padStart(2,'0')}:00 · ${hot.count}次`:'—']
  ];
  $('#analyticsStats').innerHTML=cards.map(x=>`<div class="analytics-stat"><span>${esc(x[0])}</span><strong>${esc(x[1])}</strong></div>`).join('');
  renderPrediction();

  const targetSel=$('#analyticsTarget'), current=targetSel.value;
  const opts=['<option value="">全部历史目标</option>',...(a.targets||[]).map(x=>`<option value="${esc(x.id)}">${esc(x.label)} · ${x.episodeCount}次</option>`)].join('');
  if(targetSel.dataset.optionsKey!==opts){targetSel.innerHTML=opts;targetSel.dataset.optionsKey=opts;targetSel.value=[...targetSel.options].some(o=>o.value===current)?current:'';}

  const heat=a.heatmap||Array.from({length:7},()=>Array(24).fill(0));
  const max=Math.max(1,...heat.flat().map(x=>Number(x)||0)); let cells='<div></div>';
  for(let h=0;h<24;h++)cells+=`<div class="heat-label">${h}</div>`;
  for(let d=0;d<7;d++){
    cells+=`<div class="heat-label">${weekdayNames[d]}</div>`;
    for(let h=0;h<24;h++){const v=Number(heat[d]?.[h]||0),alpha=v?Math.min(.92,.12+.8*v/max):.035;cells+=`<div class="heat-cell" style="--heat-alpha:${alpha}" title="${weekdayNames[d]} ${String(h).padStart(2,'0')}:00 · ${v} 次">${v||''}</div>`;}
  }
  $('#stockHeatmap').innerHTML=cells;

  const dc=Object.entries(a.datacenterCounts||{}),dcMax=Math.max(1,...dc.map(x=>Number(x[1])||0));
  $('#dcFrequency').innerHTML=dc.length?dc.map(([name,count])=>`<div class="dc-row"><strong>${esc(String(name).toUpperCase())}</strong><div class="dc-bar"><i style="width:${Math.max(3,100*Number(count)/dcMax)}%"></i></div><span>${count}</span></div>`).join(''):'<div class="muted">当前范围没有机房出现记录</div>';

  const rows=a.recentEpisodes||[];
  $('#episodeRows').innerHTML=rows.length?rows.map(ep=>{
    const dur=ep.closed?fmtDuration(ep.observedSeconds):fmtDuration(ep.currentObservedSeconds);
    const cls=ep.closed?'duration-closed':'duration-open';
    const minus=ep.uncertaintyMinusSeconds,plus=ep.uncertaintyPlusSeconds;
    let unc=(minus||plus)?`-${minus??'?'}s / +${plus??'?'}s`:'历史未知';
    if(ep.continuityUncertain)unc+=` · 跨重启，不计时长统计`;
    return `<tr><td>${esc(analyticsTargetLabel(ep.targetId))}</td><td>${esc(fmtTime(ep.start))}</td><td>${ep.closed?esc(fmtTime(ep.end)):'<span class="duration-open">仍在开放/未观测到关闭</span>'}</td><td class="${cls}">${esc(dur)}</td><td>${esc((ep.datacenters||[]).map(x=>String(x).toUpperCase()).join(', ')||'—')}</td><td>${esc(unc)}</td><td>${(ep.dcTransitions||[]).length}</td></tr>`;
  }).join(''):'<tr><td colspan="7" class="muted">当前范围没有可重建的补货窗口</td></tr>';
  $('#analyticsNote').textContent=`时长统计只使用已经检测到 SOLD_OUT 且没有跨越 Commander 重启盲区的窗口。Watch Index 是历史经验排序，不是补货概率，也不会触发下单；模型时钟固定使用 UTC。v0.5 起每个边界记录轮询间隔。当前轮询间隔 ${a.currentPollIntervalSeconds||'—'} 秒。`;
  syncReplayTargets();
}
async function refreshAnalytics(){
  if(state.ui.analyticsRefresh)return state.ui.analyticsRefresh;
  const target=$('#analyticsTarget').value||'',days=$('#analyticsLookback').value||'30';
  const task=(async()=>{
    try{
      state.analytics=await api(`/api/analytics?targetId=${encodeURIComponent(target)}&lookbackDays=${encodeURIComponent(days)}`,'GET',null,30000);
      renderAnalytics();renderTable();return state.analytics;
    }catch(e){
      $('#analyticsStats').innerHTML=`<div class="budget-block">统计读取失败：${esc(e.message)}</div>`;
      return null;
    }
  })();
  state.ui.analyticsRefresh=task;
  try{return await task}finally{if(state.ui.analyticsRefresh===task)state.ui.analyticsRefresh=null}
}
async function exportAnalytics(){
  const target=$('#analyticsTarget').value||'',days=$('#analyticsLookback').value||'30';
  try{
    const blob=await apiBlob(`/api/analytics/export?targetId=${encodeURIComponent(target)}&lookbackDays=${encodeURIComponent(days)}`,30000);
    const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`kimsufi-stock-history-${new Date().toISOString().replace(/[:.]/g,'-')}.csv`;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(e){toast(e.message)}
}

function syncReplayTargets(){
  if(!state.analytics)return;
  const sel=$('#replayTarget'), current=sel.value;
  const opts=['<option value="">请选择目标</option>',...(state.analytics.targets||[]).map(x=>`<option value="${esc(x.id)}">${esc(x.label)} · ${x.episodeCount}次</option>`)].join('');
  if(sel.dataset.optionsKey!==opts){
    sel.innerHTML=opts;sel.dataset.optionsKey=opts;
    if([...sel.options].some(o=>o.value===current))sel.value=current;
    else if($('#analyticsTarget').value && [...sel.options].some(o=>o.value===$('#analyticsTarget').value))sel.value=$('#analyticsTarget').value;
    else if(sel.options.length>1)sel.selectedIndex=1;
  }
  const dcs=state.data?.runtime?.knownDatacenters||[];
  const fixed=$('#replayFixedDc'), old=fixed.value;
  fixed.innerHTML=dcs.map(x=>`<option value="${esc(x)}">${esc(String(x).toUpperCase())}</option>`).join('');
  if(dcs.includes(old))fixed.value=old;
  else if(dcs.includes('gra'))fixed.value='gra';
  updateReplayDcUi();
}
function updateReplayDcUi(){
  const mode=$('#replayDcMode').value;
  $('#replayFixedWrap').style.display=mode==='fixed'?'flex':'none';
  $('#replaySelectedWrap').style.display=['whitelist','priority','exclude'].includes(mode)?'flex':'none';
  $('#replayFallbackWrap').style.display=['whitelist','priority'].includes(mode)?'flex':'none';
}
function parseReplayIntervals(){
  const vals=$('#replayIntervals').value.split(/[，,\s]+/).map(x=>Math.floor(Number(x))).filter(x=>Number.isFinite(x)&&x>=1&&x<=3600);
  return [...new Set(vals)].sort((a,b)=>a-b).slice(0,20);
}
function replayDcPayload(){
  const mode=$('#replayDcMode').value;
  if(mode==='current')return {mode:'current'};
  const selected=$('#replaySelectedDcs').value.split(/[，,\s]+/).map(x=>x.trim().toLowerCase()).filter(Boolean);
  return {mode,fixed:$('#replayFixedDc').value,selected,priority:selected,fallback:$('#replayFallback').value};
}
function replayRateClass(v){v=Number(v);return v>=90?'replay-good':v>=65?'replay-warn':'replay-bad'}
function renderReplay(){
  const r=state.replay;
  if(!r){$('#replayRows').innerHTML='<tr><td colspan="9" class="muted">暂无回放结果</td></tr>';return}
  const rec=r.recommendation||{};
  const cards=[
    ['原始闭合窗口',r.episodeCountRaw??0],['可比较窗口',r.comparableEpisodeCount??0],['跨重启跳过',r.skippedContinuityUncertain??0],
    ['DC 证据未知跳过',r.dcUnknownExcluded??0],['最佳名义捕获',fmtPercent(r.bestNominalCaptureRatePercent)],['模型','解析相位回放']
  ];
  $('#replaySummary').innerHTML=cards.map(x=>`<div class="analytics-stat"><span>${esc(x[0])}</span><strong>${esc(x[1])}</strong></div>`).join('');
  if(rec.intervalSeconds){
    $('#replayRecommendation').innerHTML=`推荐 <strong>${rec.intervalSeconds} 秒</strong> · 名义捕获 ${fmtPercent(rec.nominalCaptureRatePercent)} · ${Number(rec.callsPerDayPerTarget||0).toLocaleString()} 次/天/目标。判据：选择仍保留最佳名义捕获率至少 ${Number(rec.retainPercent||0).toFixed(1)}% 的最慢测试间隔${r.maxCallsPerDay?`，并满足 ≤ ${Number(r.maxCallsPerDay).toLocaleString()} 次/天`:''}。`;
  }else{
    $('#replayRecommendation').innerHTML=`<span class="replay-bad">没有测试间隔满足当前 API 调用上限。</span>`;
  }
  const rows=r.rows||[];
  $('#replayRows').innerHTML=rows.length?rows.map(x=>`<tr class="${x.recommended?'replay-recommended':''}"><td><strong>${x.intervalSeconds}s</strong></td><td>${Number(x.callsPerDayPerTarget).toLocaleString()}</td><td>${x.comparableEpisodeCount}</td><td>${x.dcEligibleEpisodeCount} · ${fmtPercent(x.dcEligibleRatePercent)}</td><td class="${x.conservativeCaptureRatePercent==null?'muted':replayRateClass(x.conservativeCaptureRatePercent)}">${x.conservativeCaptureRatePercent==null?'—':fmtPercent(x.conservativeCaptureRatePercent)}</td><td class="${replayRateClass(x.nominalCaptureRatePercent)}"><strong>${fmtPercent(x.nominalCaptureRatePercent)}</strong><div class="muted">≈ ${Number(x.nominalExpectedCaptureCount||0).toFixed(2)} 窗口</div></td><td class="${x.optimisticCaptureRatePercent==null?'muted':replayRateClass(x.optimisticCaptureRatePercent)}">${x.optimisticCaptureRatePercent==null?'—':fmtPercent(x.optimisticCaptureRatePercent)}</td><td>${fmtPercent(x.boundCoveragePercent)} · ${x.boundKnownEpisodeCount}/${x.comparableEpisodeCount}</td><td>${x.recommended?'⭐ 推荐':''}</td></tr>`).join(''):'<tr><td colspan="9" class="muted">当前条件没有可比较窗口</td></tr>';
  const selected=rows.find(x=>x.recommended)||rows[0];
  const details=selected?.details||[];
  $('#replayDetailRows').innerHTML=details.length?details.map(x=>`<tr><td>${esc(fmtTime(x.start))}</td><td>${esc(fmtDuration(x.observedSeconds))}</td><td>${esc((x.datacenters||[]).map(d=>String(d).toUpperCase()).join(', ')||'—')}</td><td class="${x.dcEligible?'replay-good':'replay-bad'}">${x.dcUnknown?'证据未知':x.dcEligible?'可用':'不匹配'}</td><td>${x.conservativeCapturePercent==null?'—':fmtPercent(x.conservativeCapturePercent)}</td><td><strong>${fmtPercent(x.nominalCapturePercent)}</strong></td><td>${x.optimisticCapturePercent==null?'—':fmtPercent(x.optimisticCapturePercent)}</td><td>${x.startPollSeconds??'?'}s / ${x.endPollSeconds??'?'}s</td></tr>`).join(''):'<tr><td colspan="8" class="muted">暂无窗口明细</td></tr>';
  $('#replayNote').textContent=`回放模型 ${r.model?.name||'strategy-replay'}：对固定轮询周期内所有可能相位做解析计算；DC_CHANGE 会按时间段参与计算。保守/乐观边界仅在历史记录含轮询周期元数据时可用。回放只覆盖已观测窗口，不能恢复历史 watcher 从未发现的补货。`;
}
async function runReplay(){
  const target=$('#replayTarget').value;
  if(!target){toast('请先选择一个有历史样本的目标');return}
  const intervals=parseReplayIntervals();
  if(!intervals.length){toast('至少输入一个 1–3600 秒的轮询间隔');return}
  const payload={targetId:target,lookbackDays:Math.max(0,Math.floor(n($('#replayLookback').value,30))),intervals,retainPercent:Math.max(50,Math.min(100,n($('#replayRetain').value,95))),maxCallsPerDay:Math.max(0,Math.floor(n($('#replayMaxCalls').value,0))),dcStrategy:replayDcPayload()};
  $('#replayRecommendation').textContent='正在回放…';
  try{state.replay=await api('/api/replay','POST',payload);renderReplay()}
  catch(e){toast(e.message);$('#replayRecommendation').innerHTML=`<span class="replay-bad">回放失败：${esc(e.message)}</span>`}
}
function renderPortfolioReplay(){
  const r=state.portfolioReplay;
  if(!r){$('#portfolioRows').innerHTML='<tr><td colspan="9" class="muted">暂无组合回放结果</td></tr>';return}
  const cards=[
    ['模拟目标',r.simulatedTargetCount??0],['轮询相位',r.phaseCount??0],['平均采购',Number(r.averagePortfolioPurchases||0).toFixed(2)],
    ['平均预算使用',r.budget>0?`${esc(r.currency)} ${Number(r.averagePortfolioBudgetUsed||0).toFixed(2)}`:'无限预算'],['平均捕获机会',Number(r.averageCapturedOpportunities||0).toFixed(2)],['同周期竞争组',Number(r.averageSameCycleCompetitionGroups||0).toFixed(2)]
  ];
  $('#portfolioSummary').innerHTML=cards.map(x=>`<div class="analytics-stat"><span>${esc(x[0])}</span><strong>${esc(x[1])}</strong></div>`).join('');
  const rows=r.targets||[];
  $('#portfolioRows').innerHTML=rows.length?rows.map(x=>`<tr><td>${esc(x.label||x.id)}</td><td><strong>${x.priority}</strong></td><td>${x.desiredQty}</td><td>${x.reserveAmount==null?'<span class="replay-warn">未知</span>':`${esc(r.currency)} ${Number(x.reserveAmount).toFixed(2)}`}</td><td>${x.historicalEpisodeCount}</td><td><strong>${Number(x.averagePurchases||0).toFixed(3)}</strong></td><td>${fmtPercent(x.purchasePhaseRatePercent)}</td><td>${Number(x.averageBudgetBlocked||0).toFixed(3)}</td><td>${Number(x.averageReserveUnknownBlocked||0).toFixed(3)}</td></tr>`).join(''):'<tr><td colspan="9" class="muted">没有同时满足“当前自动下单目标 + 有历史窗口”的目标。</td></tr>';
  const skipped=(r.skippedNoHistory||[]).length;
  $('#portfolioNote').textContent=`模型 ${r.model?.name||'portfolio-replay'}：使用当前 DC 策略、priority 与 desiredQty；预算来源 ${r.budgetSource}，${r.budget>0?`${r.currency} ${Number(r.budget).toFixed(2)}`:'无限'}。同一轮询时刻的机会按 priority 从高到低处理；更早发生的低优先级历史机会仍可能先消耗预算。${skipped?`另有 ${skipped} 个自动下单目标因没有该历史范围内的窗口而跳过。`:''}`;
}
async function runPortfolioReplay(){
  const raw=$('#portfolioBudget').value.trim();
  const payload={intervalSeconds:Math.max(1,Math.min(3600,Math.floor(n($('#portfolioInterval').value,30)))),lookbackDays:Math.max(0,Math.floor(n($('#portfolioLookback').value,30)))};
  if(raw!=='')payload.budget=Math.max(0,n(raw,0));
  try{state.portfolioReplay=await api('/api/replay/portfolio','POST',payload);renderPortfolioReplay()}
  catch(e){toast(e.message);$('#portfolioNote').innerHTML=`<span class="replay-bad">组合回放失败：${esc(e.message)}</span>`}
}

function csvCell(v){const s=String(v??'');return /[",\n]/.test(s)?`"${s.replace(/"/g,'""')}"`:s}
function parseNumberList(text,min=0,max=1e9){
  return [...new Set(String(text||'').split(/[，,\s]+/).map(x=>Number(x)).filter(x=>Number.isFinite(x)&&x>=min&&x<=max))];
}
function optimizerBudgetLabel(v,currency){return Number(v)>0?`${currency} ${Number(v).toFixed(2)}`:'不限'}
function renderOptimizer(){
  const r=state.optimizer;
  if(!r){$('#optimizerRows').innerHTML='<tr><td colspan="10" class="muted">暂无优化结果</td></tr>';return}
  const cards=[
    ['理论组合',Number(r.theoreticalCandidateCount||0).toLocaleString()],
    ['实际评估',Number(r.evaluatedCandidateCount||0).toLocaleString()],
    ['Pareto 前沿',Number(r.paretoCount||0).toLocaleString()],
    ['目标数',`${r.simulatedTargetCount}/${r.autoOrderTargetCount}`],
    ['最佳加权完成度',fmtPercent(r.bestWeightedFulfillmentPercent)]
  ];
  $('#optimizerSummary').innerHTML=cards.map(x=>`<div class="analytics-stat"><span>${esc(x[0])}</span><strong>${esc(x[1])}</strong></div>`).join('');
  const rec=r.recommendation;
  if(rec){
    $('#optimizerRecommendation').innerHTML=`推荐：<strong>${rec.intervalSeconds}s</strong> · ${esc(rec.dcLabel)} · ${esc(rec.priorityProfile)} · 预算 ${esc(rec.budgetLabel)} · 加权完成度 <strong>${fmtPercent(rec.weightedFulfillmentPercent)}</strong> · 平均买到 ${Number(rec.averagePortfolioPurchases||0).toFixed(3)} 台 · ${Number(rec.callsPerDayTotal||0).toLocaleString()} API/天。它保留至少 ${Number(rec.retainPercent||0).toFixed(1)}% 的最佳加权完成度后，优先选择调用更少、预算占用更低的 Pareto 点。`;
  }else $('#optimizerRecommendation').innerHTML='<span class="replay-bad">没有可推荐方案。</span>';
  const rows=r.pareto||[];
  const recId=rec?.id;
  $('#optimizerRows').innerHTML=rows.length?rows.map((x,i)=>`<tr class="${x.id===recId?'replay-recommended':''}"><td>${i+1}</td><td><strong>${x.intervalSeconds}s</strong></td><td>${esc(x.dcLabel)}</td><td><span title="${esc((x.priorityOrder||[]).join(' > '))}">${esc(x.priorityProfile)}</span></td><td>${esc(x.budgetLabel||optimizerBudgetLabel(x.budget,r.currency))}</td><td class="${replayRateClass(x.weightedFulfillmentPercent)}"><strong>${fmtPercent(x.weightedFulfillmentPercent)}</strong></td><td>${Number(x.averagePortfolioPurchases||0).toFixed(3)}</td><td>${Number(x.callsPerDayTotal||0).toLocaleString()}</td><td>${esc(r.currency)} ${Number(x.averageBudgetUsed||0).toFixed(2)}</td><td>${x.id===recId?'⭐ 推荐':'Pareto'}</td></tr>`).join(''):'<tr><td colspan="10" class="muted">没有 Pareto 结果</td></tr>';
  const skipped=(r.skippedNoHistory||[]).length;
  $('#optimizerNote').textContent=`模型 ${r.model?.name||'strategy-optimizer'}：搜索 ${r.dcCandidateCount} 个 DC 策略 × ${r.priorityProfileCount} 个 priority profile × ${r.budgetCandidates?.length||0} 个预算 × ${r.intervals?.length||0} 个轮询间隔。${r.searchTruncated?'候选空间超过上限，本轮已截断；提高“最大评估候选数”可继续搜索。':'候选空间未截断。'}${skipped?` ${skipped} 个自动下单目标因没有该范围内的历史窗口未参与。`:''} 只重放已观察到的库存窗口，不修改真实设置。`;
}
async function runOptimizer(){
  const intervals=parseNumberList($('#optimizerIntervals').value,1,3600).map(x=>Math.floor(x));
  if(!intervals.length){toast('至少输入一个有效轮询间隔');return}
  const budgets=parseNumberList($('#optimizerBudgets').value,0,1e9);
  const payload={
    lookbackDays:Math.max(0,Math.floor(n($('#optimizerLookback').value,30))),
    intervals,
    dcSearch:$('#optimizerDcSearch').value,
    prioritySearch:$('#optimizerPrioritySearch').value,
    retainPercent:Math.max(50,Math.min(100,n($('#optimizerRetain').value,95))),
    maxCandidates:Math.max(50,Math.min(20000,Math.floor(n($('#optimizerMaxCandidates').value,5000))))
  };
  if($('#optimizerBudgets').value.trim()!=='')payload.budgets=budgets;
  $('#optimizerRecommendation').textContent='正在搜索策略空间…';
  try{state.optimizer=await api('/api/optimizer','POST',payload);renderOptimizer()}
  catch(e){toast(e.message);$('#optimizerRecommendation').innerHTML=`<span class="replay-bad">优化失败：${esc(e.message)}</span>`}
}
function exportOptimizer(){
  const r=state.optimizer;if(!r){toast('请先运行优化器');return}
  const rows=r.pareto||[];
  const cols=['intervalSeconds','dcLabel','priorityProfile','budgetLabel','weightedFulfillmentPercent','averagePortfolioPurchases','callsPerDayTotal','averageBudgetUsed'];
  const csv=[cols.join(',')].concat(rows.map(x=>cols.map(k=>`"${String(x[k]??'').replace(/"/g,'""')}"`).join(','))).join('\r\n');
  const blob=new Blob(['\ufeff'+csv],{type:'text/csv;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`kimsufi-pareto-${new Date().toISOString().replace(/[:.]/g,'-')}.csv`;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function exportReplay(){
  const r=state.replay;if(!r){toast('请先运行回放');return}
  const head=['IntervalSeconds','CallsPerDayPerTarget','ComparableEpisodes','DcEligibleEpisodes','DcEligibleRatePercent','ConservativeCaptureRatePercent','NominalCaptureRatePercent','OptimisticCaptureRatePercent','BoundCoveragePercent','Recommended'];
  const lines=[head.join(','),...(r.rows||[]).map(x=>[x.intervalSeconds,x.callsPerDayPerTarget,x.comparableEpisodeCount,x.dcEligibleEpisodeCount,x.dcEligibleRatePercent,x.conservativeCaptureRatePercent??'',x.nominalCaptureRatePercent,x.optimisticCaptureRatePercent??'',x.boundCoveragePercent,x.recommended?'yes':'no'].map(csvCell).join(','))];
  const blob=new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`kimsufi-strategy-replay-${new Date().toISOString().replace(/[:.]/g,'-')}.csv`;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
}


function assertStatePayload(payload,{light=false}={}){
  if(!payload||typeof payload!=='object')throw new Error('状态接口返回了空响应');
  if(!payload.settings||typeof payload.settings!=='object')throw new Error('核心状态响应缺少 settings，已保留上一份状态');
  if(!payload.runtime||typeof payload.runtime!=='object')throw new Error('核心状态响应缺少 runtime，已保留上一份状态');
  if(!payload.targets||typeof payload.targets!=='object')throw new Error('核心状态响应缺少 targets，已保留上一份状态');
  if(light&&payload.light!==true)throw new Error('核心状态接口返回了错误响应类型');
  return payload;
}
function ensureSectionDefaults(data){
  const d=data||{};
  if(!Array.isArray(d.catalog))d.catalog=[];
  if(!d.productCatalogs)d.productCatalogs={vps:[],baremetalServers:[],publicCloud:[]};
  for(const fam of ['vps','baremetalServers','publicCloud'])if(!Array.isArray(d.productCatalogs[fam]))d.productCatalogs[fam]=[];
  if(!d.paymentProfiles)d.paymentProfiles={profiles:[],byPlan:{}};
  if(!d.configurationPricePreviews)d.configurationPricePreviews={};
  if(!d.configurationMonthlyPricePreviews)d.configurationMonthlyPricePreviews={};
  if(!d.orderability)d.orderability={};
  if(!d.productPricingEstimates)d.productPricingEstimates={};
  if(!d.productPricingErrors)d.productPricingErrors={};
  return d;
}
async function refreshEcoCatalogSection(){
  if(state.ui.ecoCatalogRefresh)return state.ui.ecoCatalogRefresh;
  const task=(async()=>{
    try{
      const r=await api('/api/catalog/eco','GET',null,45000);
      if(!state.data)return r;
      state.data.catalog=Array.isArray(r.catalog)?r.catalog:[];
      state.data.orderability={...(state.data.orderability||{}),...(r.orderability||{})};
      state.data.runtime={...(state.data.runtime||{}),...(r.runtime||{})};
      buildFilterControls();renderTable();updatePaymentScanButton();
      return r;
    }catch(e){toast('Eco 目录读取失败：'+e.message);return null}
  })();
  state.ui.ecoCatalogRefresh=task;
  try{return await task}finally{if(state.ui.ecoCatalogRefresh===task)state.ui.ecoCatalogRefresh=null}
}
async function refreshEcoPricingSection(){
  if(state.ui.ecoPricingRefresh)return state.ui.ecoPricingRefresh;
  const task=(async()=>{
    try{
      const r=await api('/api/pricing/eco','GET',null,90000);
      if(!state.data)return r;
      state.data.paymentProfiles=r.paymentProfiles||{profiles:[],byPlan:{}};
      state.data.configurationPricePreviews=r.configurationPricePreviews||{};
      state.data.configurationMonthlyPricePreviews=r.configurationMonthlyPricePreviews||{};
      state.data.orderability={...(state.data.orderability||{}),...(r.orderability||{})};
      renderGlobalPaymentProfiles($('#priceDuration')?.value||'', $('#priceMode')?.value||'');
      renderTable();return r;
    }catch(e){toast('Eco 价格读取失败：'+e.message);return null}
  })();
  state.ui.ecoPricingRefresh=task;
  try{return await task}finally{if(state.ui.ecoPricingRefresh===task)state.ui.ecoPricingRefresh=null}
}
async function refreshOneProductCatalog(family){
  try{
    const r=await api(`/api/catalog/products?family=${encodeURIComponent(family)}`,'GET',null,90000);
    if(!state.data)return r;
    const rows=r.productCatalogs?.[family]||[];
    state.data.productCatalogs[family]=Array.isArray(rows)?rows:[];
    state.data.runtime.productCatalogUpdatedAt={
      ...(state.data.runtime.productCatalogUpdatedAt||{}),
      ...(r.runtime?.productCatalogUpdatedAt||{})
    };
    state.data.runtime.productCatalogErrors={...(state.data.runtime.productCatalogErrors||{})};
    if(r.runtime?.productCatalogErrors?.[family])state.data.runtime.productCatalogErrors[family]=r.runtime.productCatalogErrors[family];
    else delete state.data.runtime.productCatalogErrors[family];
    renderProductCatalogs();return r;
  }catch(e){toast(`${productFamilyLabels[family]||family} 目录读取失败：${e.message}`);return null}
}
async function refreshProductCatalogSections(){
  if(state.ui.productCatalogRefresh)return state.ui.productCatalogRefresh;
  const task=Promise.allSettled([
    refreshOneProductCatalog('vps'),
    refreshOneProductCatalog('baremetalServers'),
    refreshOneProductCatalog('publicCloud'),
  ]);
  state.ui.productCatalogRefresh=task;
  try{
    const result=await task;
    void refreshProductPricingEstimates();
    return result;
  }finally{if(state.ui.productCatalogRefresh===task)state.ui.productCatalogRefresh=null}
}
async function refreshProductPricingEstimates(){
  if(state.ui.productPricingRefresh)return state.ui.productPricingRefresh;
  if(!state.data)return null;
  const rows=[];
  const enabled=new Set(state.data?.settings?.productFamilies||['eco']);
  for(const fam of ['vps','baremetalServers']){
    if(!enabled.has(fam))continue;
    for(const row of (state.data.productCatalogs?.[fam]||[]))rows.push(row);
  }
  const ids=rows.slice(0,600).map(x=>x.id).filter(Boolean);
  if(!ids.length)return null;
  const task=(async()=>{
    try{
      renderProductCatalogs();
      const r=await api('/api/pricing/products','POST',{ids},180000);
      if(!state.data)return r;
      state.data.productPricingEstimates={...(state.data.productPricingEstimates||{}),...(r.estimates||{})};
      state.data.productPricingErrors={...(state.data.productPricingErrors||{}),...(r.errors||{})};
      renderProductCatalogs();return r;
    }catch(e){toast('VPS/Bare Metal 自动价格估算失败：'+e.message);return null}
  })();
  state.ui.productPricingRefresh=task;
  try{return await task}finally{
    if(state.ui.productPricingRefresh===task)state.ui.productPricingRefresh=null;
    if(state.data)renderProductCatalogs();
  }
}
async function refreshState(rebuild=true,forceSettings=false){
  if(state.ui.stateRefresh)return state.ui.stateRefresh;
  const task=(async()=>{
    try{
      const previous=state.data;
      const prevCatalogAt=previous?.runtime?.catalogUpdatedAt||'';
      const prevProducts=JSON.stringify(previous?.runtime?.productCatalogUpdatedAt||{});
      const prevOrderDefaults=JSON.stringify(previous?.settings?.orderDefaults||{});
      const prevHistoryBytes=Number(previous?.runtime?.stockHistoryFileBytes||0);
      const core=assertStatePayload(await api('/api/state/core','GET',null,12000),{light:true});
      const fresh=ensureSectionDefaults(previous?{
        ...previous,...core,
        catalog:previous.catalog,
        productCatalogs:previous.productCatalogs,
        paymentProfiles:previous.paymentProfiles,
        configurationPricePreviews:previous.configurationPricePreviews,
        configurationMonthlyPricePreviews:previous.configurationMonthlyPricePreviews,
        orderability:previous.orderability,
        productPricingEstimates:previous.productPricingEstimates,
        productPricingErrors:previous.productPricingErrors,
      }:core);
      reconcilePendingTargets(fresh);
      state.data=fresh;state.ui.lastStateError='';
      renderStatus();renderSettings(forceSettings);renderTable();renderProductCatalogs();
      const ecoChanged=(core.runtime?.catalogUpdatedAt||'')!==prevCatalogAt;
      const productsChanged=JSON.stringify(core.runtime?.productCatalogUpdatedAt||{})!==prevProducts;
      const pricingPolicyChanged=JSON.stringify(core.settings?.orderDefaults||{})!==prevOrderDefaults;
      if(rebuild||!previous||ecoChanged||pricingPolicyChanged){
        void refreshEcoCatalogSection();
        void refreshEcoPricingSection();
      }
      if(rebuild||!previous||productsChanged)void refreshProductCatalogSections();
      else if(pricingPolicyChanged)void refreshProductPricingEstimates();
      if(previous&&Number(core.runtime?.stockHistoryFileBytes||0)!==prevHistoryBytes)void refreshAnalytics();
      if(state.data.runtime.catalogError)toast('目录错误：'+state.data.runtime.catalogError);
      return fresh;
    }catch(e){
      const msg=String(e?.message||e);
      if(state.ui.lastStateError!==msg){state.ui.lastStateError=msg;toast(msg)}
      return null;
    }
  })();
  state.ui.stateRefresh=task;
  try{return await task}finally{if(state.ui.stateRefresh===task)state.ui.stateRefresh=null}
}

$('#openManualEcoTarget').addEventListener('click',openManualEcoTarget);
$('#saveManualEcoTarget').addEventListener('click',saveManualEcoTarget);
$('#saveBaremetalTarget').addEventListener('click',async()=>{try{
  const id=$('#baremetalTargetId').value,row=(state.data?.productCatalogs?.baremetalServers||[]).find(x=>x.id===id);
  const payload={productFamily:'baremetalServers',catalogId:id,name:row?.name||row?.planCode||id,dedicatedOs:$('#baremetalTargetOs').value,
    watch:$('#baremetalTargetWatch').checked,autoOrder:$('#baremetalTargetAuto').checked,
    allowDelayedAvailability:$('#baremetalTargetDelayed').checked,
    desiredQty:n($('#baremetalTargetQty').value,1),orderPriority:n($('#baremetalTargetPriority').value,50)};
  const result=await api('/api/target','POST',payload,180000);
  if(result?.target)state.data.targets[result.target.id]=result.target;
  $('#baremetalTargetDialog').close();await refreshState(false);renderProductCatalogs();toast('Bare Metal 目标已保存');
}catch(e){toast(e.message)}});
$('#saveVpsTarget').addEventListener('click',async()=>{try{
  const plan=$('#vpsTargetPlan').value, row=(state.data?.productCatalogs?.vps||[]).find(x=>x.planCode===plan);
  const payload={productFamily:'vps',planCode:plan,name:row?.name||plan,vpsOs:$('#vpsTargetOs').value,
    watch:$('#vpsTargetWatch').checked,autoOrder:$('#vpsTargetAuto').checked,
    desiredQty:n($('#vpsTargetQty').value,1),orderPriority:n($('#vpsTargetPriority').value,50)};
  const result=await api('/api/target','POST',payload,180000);
  if(result?.target)state.data.targets[result.target.id]=result.target;
  $('#vpsTargetDialog').close();await refreshState(false);renderProductCatalogs();toast('VPS 目标已保存');
}catch(e){toast(e.message)}});
$('#refreshProductCatalogs').addEventListener('click',async()=>{try{await api('/api/catalog/refresh','POST',{});toast('已请求刷新全部产品目录');setTimeout(()=>refreshState(true),1200)}catch(e){toast(e.message)}});
$('#search').addEventListener('input',renderTable); $('#categoryFilter').addEventListener('change',renderTable); $('#stockFilter').addEventListener('change',renderTable); $('#orderabilityFilter').addEventListener('change',renderTable);
$('#priceMin').addEventListener('input',renderTable); $('#priceMax').addEventListener('input',renderTable); $('#diskMode').addEventListener('change',renderTable);
$('#resetFilters').addEventListener('click',()=>{$('#search').value='';$('#categoryFilter').value='all';$('#stockFilter').value='all';$('#orderabilityFilter').value='all';$('#priceMin').value='';$('#priceMax').value='';state.filter.ram.clear();state.filter.disk.clear();buildFilterControls();renderTable()});
$('#refreshCatalog').addEventListener('click',async()=>{await api('/api/catalog/refresh','POST',{});toast('已请求刷新目录');setTimeout(()=>refreshState(true),800)});
$('#pollNow').addEventListener('click',async()=>{await api('/api/poll','POST',{});toast('已请求立即轮询');setTimeout(()=>refreshState(false),700)});
$('#globalArm').addEventListener('change',async e=>{
  if(e.target.checked && !confirm('确认武装自动下单？命中库存、机房策略和价格上限后，后台会调用 --auto-pay（若目标启用）并真实提交订单。')){e.target.checked=false;return}
  try{await api('/api/settings','POST',{autoOrderArmed:e.target.checked});await refreshState(false);toast(e.target.checked?'自动下单已武装':'自动下单已解除')}
  catch(err){toast(err.message);await refreshState(false)}
});
$('#paymentPreset').addEventListener('change',()=>{syncPaymentPresetUi(true);markSettingsDirty()});
$('#scanPaymentProfiles').addEventListener('click',async()=>{
  const btn=$('#scanPaymentProfiles'),draftD=$('#priceDuration').value.trim(),draftM=$('#priceMode').value.trim();
  try{
    btn.dataset.busy='1';btn.disabled=true;btn.textContent='扫描付款组合与配置价格…';
    const r=await api('/api/prices/scan','POST',{force:true},180000);
    await refreshEcoPricingSection();renderGlobalPaymentProfiles(draftD,draftM);syncPaymentPresetUi(false);markSettingsDirty();renderTable();
    const cs=r.configurationScan||{};
    toast(`发现 ${r.profiles.length} 种付款组合；Plan ${r.cachedPlanCount}/${r.catalogPlanCount}；配置价格 ${cs.cachedPairCount||0}/${cs.pairCount||0}`);
  }
  catch(e){toast(e.message)}finally{btn.dataset.busy='0';updatePaymentScanButton()}
});
$('#runtimeSettingsPanel').addEventListener('input',e=>{if(e.target.id!=='paymentPreset')markSettingsDirty()});
$('#runtimeSettingsPanel').addEventListener('change',e=>{if(!['paymentPreset'].includes(e.target.id))markSettingsDirty()});
$('#budgetSettingsPanel').addEventListener('input',()=>markSectionDirty('budget'));
$('#budgetSettingsPanel').addEventListener('change',()=>markSectionDirty('budget'));
$('#notificationSettingsPanel').addEventListener('input',e=>{
  if(!['saveNotifications','testNotifications'].includes(e.target.id))markSectionDirty('notifications');
});
$('#notificationSettingsPanel').addEventListener('change',e=>{
  if(!['saveNotifications','testNotifications'].includes(e.target.id))markSectionDirty('notifications');
});
$('#dcMode').addEventListener('change',saveStrategyFromUi); $('#fixedDc').addEventListener('change',saveStrategyFromUi); $('#fallback').addEventListener('change',saveStrategyFromUi); $('#orderPriceCap').addEventListener('change',saveStrategyFromUi);
$('#saveNotifications').addEventListener('click',async()=>{
  try{
    const result=await api('/api/settings','POST',{notifications:{
      enabled:$('#notifyEnabled').checked, desktop:$('#notifyDesktop').checked,
      telegramEnabled:$('#telegramEnabled').checked, telegramChatId:$('#telegramChatId').value.trim(),
      telegramTokenEnv:($('#telegramTokenEnv').value.trim()||'KSC_TELEGRAM_BOT_TOKEN'),
      heartbeatHours:Math.max(0,n($('#heartbeatHours').value,6)), events:selectedNotificationEvents(), silentEvents:['HEARTBEAT']
    }},12000);
    applySavedSettings(result,'notifications');
    toast('通知设置已保存');
  }catch(e){toast(e.message)}
});
$('#testNotifications').addEventListener('click',async()=>{
  try{await api('/api/notifications/test','POST',{message:'来自 Web 控制台的测试通知'});await refreshState(false);toast('测试通知已生成')}
  catch(e){toast(e.message)}
});
$('#saveBudget').addEventListener('click',async()=>{
  try{
    const result=await api('/api/settings','POST',{budgetPolicy:{
      enabled:$('#budgetEnabled').checked,
      currency:($('#budgetCurrency').value.trim()||'EUR').toUpperCase(),
      totalLimit:Math.max(0,n($('#budgetTotal').value,0)),
      baselineReserved:Math.max(0,n($('#budgetBaseline').value,0)),
      perOrderReserveCap:Math.max(0,n($('#budgetPerOrderCap').value,0)),
      bufferPercent:Math.max(0,n($('#budgetBufferPercent').value,0)),
      bufferFixed:Math.max(0,n($('#budgetBufferFixed').value,0))
    }},12000);
    applySavedSettings(result,'budget');
    toast('预算策略已保存');
  }catch(e){toast(e.message)}
});
$('#runCloudCompatAudit').addEventListener('click',async()=>{
  const btn=$('#runCloudCompatAudit');
  $('#diagnosticTitle').textContent='Public Cloud 项目兼容性自检';
  $('#diagnosticText').textContent='正在读取项目 availability / flavor / image…\n\n只执行 signed GET，不会创建、修改或删除 instance。';
  $('#diagnosticDialog').showModal();
  try{
    btn.disabled=true;btn.textContent='Public Cloud 自检中…';
    const report=await api('/api/diagnostics/public-cloud-compat','POST',{},180000);
    $('#diagnosticText').textContent=JSON.stringify(report,null,2);
    const s=report.summary||{};
    toast('Cloud 自检：可行动 '+Number(s.actionableCandidateRows||0)+' · GPU 可用 '+Number(s.availableGpuRows||0)+' · quota 阻断 '+Number(s.quotaBlockedRows||0));
  }catch(e){
    $('#diagnosticText').textContent='Public Cloud 自检失败：\n'+String(e?.message||e);
    toast('Public Cloud 自检失败：'+String(e?.message||e));
  }finally{
    btn.disabled=false;btn.textContent='运行 Public Cloud 项目兼容性自检';
  }
});
$('#runEcoCompatAudit').addEventListener('click',async()=>{
  const btn=$('#runEcoCompatAudit');
  const categories=state.data?.settings?.categories||[state.data?.settings?.category||'kimsufi'];
  $('#diagnosticTitle').textContent='OVH Eco 真实兼容性自检';
  $('#diagnosticText').textContent='正在使用已保存运行参数执行只读兼容性审计…\n\n不会读取 OVH 凭证，不会 assign cart，不会 checkout 或支付。';
  $('#diagnosticDialog').showModal();
  try{
    btn.disabled=true;btn.textContent='兼容性自检中…';
    const report=await api('/api/diagnostics/eco-compat','POST',{categories,samplePerCategory:1},180000);
    $('#diagnosticText').textContent=JSON.stringify(report,null,2);
    const s=report.summary||{};
    toast(`兼容性自检：${report.status} · 系列 OK ${s.categoriesOk||0}/${s.categoriesRequested||0} · 样本 OK ${s.samplesOk||0}/${s.samplesChecked||0}`);
    await refreshState(false);
  }catch(e){
    $('#diagnosticText').textContent='兼容性自检失败：\n'+String(e?.message||e);
    toast('兼容性自检失败：'+String(e?.message||e));
  }finally{
    btn.disabled=false;btn.textContent='运行 OVH Eco 真实兼容性自检';
  }
});
$('#saveSettings').addEventListener('click',async()=>{
  try{
    const oldExe=state.data?.settings?.exe||'';
    const oldEndpoint=state.data?.settings?.endpoint,oldCountry=state.data?.settings?.country;
    const oldCategories=(state.data?.settings?.categories||[state.data?.settings?.category||'kimsufi']).join(',');
    const oldProductFamilies=(state.data?.settings?.productFamilies||['eco']).join(',');
    const oldCloudProject=state.data?.settings?.cloudProjectService||'';
    const hadProfiles=(state.data?.paymentProfiles?.cachedPlanCount||0)>0;
    const newExe=$('#exePath').value.trim();
    const newEndpoint=$('#endpoint').value,newCountry=$('#country').value.trim().toUpperCase();
    const newCategories=[...document.querySelectorAll('.category-setting:checked')].map(x=>x.value);
    const newProductFamilies=['eco',...document.querySelectorAll('.product-family-setting:checked')].map(x=>x.value).filter(x=>x!=='eco');
    const newCloudProject=$('#cloudProjectService').value.trim();
    if(!newCategories.length){toast('至少选择一个 OVH Eco 产品系列');return}
    const result=await api('/api/settings','POST',{exe:newExe,endpoint:newEndpoint,country:newCountry,categories:newCategories,productFamilies:newProductFamilies,cloudProjectService:newCloudProject,pollIntervalSeconds:n($('#pollInterval').value,30),catalogRefreshSeconds:n($('#catalogInterval').value,900),orderDefaults:{priceDuration:$('#priceDuration').value.trim(),priceMode:$('#priceMode').value.trim(),autoPay:$('#autoPay').checked,catalogMonthlyPriceCap:n($('#orderPriceCap').value,0)}},12000);
    applySavedSettings(result,'runtime');
    if(oldExe===newExe&&oldEndpoint===newEndpoint&&oldCountry===newCountry&&oldCategories===newCategories.join(',')&&oldProductFamilies===newProductFamilies.join(',')&&oldCloudProject===newCloudProject&&hadProfiles){
      try{await api('/api/prices/config-scan','POST',{force:true},180000)}catch(e){toast('运行参数已保存；配置价格刷新失败：'+e.message)}
    }
    setTimeout(()=>{void refreshState(true)},1200);
    const scopeChanged=oldExe!==newExe||oldEndpoint!==newEndpoint||oldCountry!==newCountry||oldCategories!==newCategories.join(',')||oldProductFamilies!==newProductFamilies.join(',')||oldCloudProject!==newCloudProject;
    toast(scopeChanged?'运行参数已保存；产品目录范围已变化，正在刷新目录':'运行参数已保存');
  }catch(e){toast(e.message)}
});
$('#saveAdvanced').addEventListener('click',saveAdvanced);
$('#loadPrices').addEventListener('click',loadPricesForDialog);
$('#inheritPrice').addEventListener('change',()=>{$('#priceProfile').disabled=$('#inheritPrice').checked;updatePriceProfileDetail()});
$('#priceProfile').addEventListener('change',updatePriceProfileDetail);
$('#resolveOptions').addEventListener('click',async()=>{try{const id=$('#dialogTargetId').value;await api('/api/target/resolve-options','POST',{id});await refreshState(false);openAdvanced(id);toast('已重新解析下单选项')}catch(e){toast(e.message)}});
$('#clearReview').addEventListener('click',async()=>{if(!confirm('确认已人工核对 OVH 订单/支付状态，并清除该目标 REVIEW 锁？'))return;try{const id=$('#dialogTargetId').value;await api('/api/target/clear-review','POST',{id});$('#advancedDialog').close();await refreshState(false);toast('REVIEW 已清除')}catch(e){toast(e.message)}});
$('#analyticsTarget').addEventListener('change',refreshAnalytics); $('#analyticsLookback').addEventListener('change',refreshAnalytics);
$('#replayDcMode').addEventListener('change',updateReplayDcUi); $('#runReplay').addEventListener('click',runReplay); $('#exportReplay').addEventListener('click',exportReplay); $('#runPortfolioReplay').addEventListener('click',runPortfolioReplay); $('#runOptimizer').addEventListener('click',runOptimizer); $('#exportOptimizer').addEventListener('click',exportOptimizer);
$('#refreshAnalytics').addEventListener('click',refreshAnalytics); $('#exportAnalytics').addEventListener('click',exportAnalytics);

$('#authConnect').addEventListener('click',async()=>{
  const token=$('#apiTokenInput').value.trim(); if(!token){setAuthMessage('Token 不能为空。','error');syncAuthConnectButton();return}
  setAuthMessage('正在验证…');
  const v=await validateApiToken(token);
  if(!v.ok){setAuthMessage(v.status===401?'Token 无效，请检查后重试。':'无法验证 Token，请检查网络或后端状态。','error');return}
  const remember=$('#rememberApiToken').checked;
  applyValidatedIdentity(token,v.data,{remember,source:'manual'});
  if(v.data.role==='admin'&&v.data.authMode!=='legacy-single'&&remember)toast('Admin Token 仅保存到本次会话，不会写入 localStorage');
  $('#apiTokenInput').value='';syncAuthConnectButton();setAuthMessage('');updateAuthUi();$('#authDialog').close();finishAuthWait();
  void refreshState(true);void refreshAnalytics();
});
$('#authForget').addEventListener('click',()=>{
  const wasAuthenticated=state.auth.authenticated;
  setStoredReadToken('',false);setStoredLegacyToken('',false);setAdminSessionToken('');
  state.auth.baseToken='';state.auth.adminToken='';state.auth.role='';state.auth.authenticated=!state.auth.required;state.auth.capabilities=[];state.auth.storedTokenInvalid=false;updateAuthUi();
  $('#apiTokenInput').value='';syncAuthConnectButton();
  if(state.auth.required){beginAuthWait();showAuthDialog(wasAuthenticated?'已注销并清除本地 Token。请输入 Read Token 或 Admin Token 重新认证。':'已保存 Token 已清除，请重新认证。',true)}
});
$('#authStatusBtn').addEventListener('click',()=>{
  if(state.auth.required){state.auth.storedTokenInvalid=!state.auth.authenticated&&hasStoredBaseToken();showAuthDialog('',!state.auth.authenticated)}
});
$('#authElevate').addEventListener('click',()=>{
  closeAuthDialog();
  showAdminDialog('将当前浏览器会话提升为 Admin','session:elevate',{forceSession:true}).catch(e=>{if(e?.message!=='管理员授权已取消')toast(e.message)});
});
$('#authDowngrade').addEventListener('click',()=>{
  clearAdminElevation();closeAuthDialog();toast('已降回 Read 权限');
});
$('#authClose').addEventListener('click',()=>closeAuthDialog());
$('#authCancel').addEventListener('click',()=>closeAuthDialog());
$('#authDialog').addEventListener('cancel',e=>{e.preventDefault();closeAuthDialog()});
$('#authDialog').addEventListener('click',e=>{if(e.target===$('#authDialog'))closeAuthDialog()});
$('#apiTokenInput').addEventListener('input',syncAuthConnectButton);
$('#apiTokenInput').addEventListener('keydown',e=>{if(e.key==='Enter'&&!$('#authConnect').disabled){e.preventDefault();$('#authConnect').click()}});
$('#authTokenToggle').addEventListener('click',()=>{
  const i=$('#apiTokenInput');const showing=i.type==='text';setPasswordToggle('#apiTokenInput','#authTokenToggle',!showing);i.focus();
});

$('#adminAuthDialog').addEventListener('submit',e=>e.preventDefault());
$('#adminTokenInput').addEventListener('input',syncAdminButtons);
$('#adminTokenInput').addEventListener('keydown',e=>{
  if(e.key!=='Enter')return;
  e.preventDefault();
  if(!$('#adminOnce').hidden&&!$('#adminOnce').disabled)$('#adminOnce').click();
  else if(!$('#adminSession').hidden&&!$('#adminSession').disabled)$('#adminSession').click();
  else setAdminMessage('当前没有需要输入的 Admin Token。','error');
});
$('#adminTokenToggle').addEventListener('click',()=>{const i=$('#adminTokenInput');const showing=i.type==='text';setPasswordToggle('#adminTokenInput','#adminTokenToggle',!showing);i.focus()});
$('#adminOnce').addEventListener('click',()=>submitAdminElevation(false));
$('#adminSession').addEventListener('click',()=>submitAdminElevation(true));
$('#adminCancel').addEventListener('click',()=>{if(state.auth.elevationPromise)finishElevation(null,new Error('管理员授权已取消'));else $('#adminAuthDialog').close()});
$('#adminAuthDialog').addEventListener('cancel',e=>{e.preventDefault();if(state.auth.elevationPromise)finishElevation(null,new Error('管理员授权已取消'));else $('#adminAuthDialog').close()});
$('#adminAuthDialog').addEventListener('click',e=>{if(e.target===$('#adminAuthDialog')){if(state.auth.elevationPromise)finishElevation(null,new Error('管理员授权已取消'));else e.target.close()}});

(async()=>{
  try{await initAuth();await refreshState(true);await refreshAnalytics();}
  catch(e){toast('初始化失败：'+e.message);return}
  setInterval(()=>{void refreshState(false)},3000);
  setInterval(()=>{if(!document.hidden)void refreshAnalytics()},60000);
})();
})();