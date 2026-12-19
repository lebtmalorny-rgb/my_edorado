'use strict';
const $ = id => document.getElementById(id);
const paths = {
  dashboard:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  performance:'M3 3v17h18M6 14l4-5 4 3 6-8',
  volumes:'M4 6a8 3 0 1 1 16 0a8 3 0 1 1-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0',
  snapshots:'M8 3h12v13H8zM4 8v13h12M11 9h6M14 6v6',
  ports:'M7 4v6m10-6v6M5 10h14v3a7 7 0 0 1-14 0zM12 20v2',
  network:'M9 3h6v5H9zM12 8v5m-7 3v-3h14v3M2 16h6v5H2zM16 16h6v5h-6z',
  hosts:'M3 4h18v6H3zM3 14h18v6H3zM6 7h1M6 17h1',
  events:'M4 5v5h5M4 10a8.5 8.5 0 1 1 1 7M12 7v6l3 2',
  pool:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  profiles:'M3 7h4m4 0h10M3 17h10m4 0h4M7 4h4v6H7zM13 14h4v6h-4z',
  refresh:'M20 4v6h-6M4 20v-6h6M4 9a8 8 0 0 1 15-1M20 15a8 8 0 0 1-15 1',
  pause:'M8 5v14M16 5v14',play:'M6 4l13 8-13 8z',
  logout:'M10 4H4v16h6M10 12h11M16 7l5 5-5 5',
  arrow:'M4 12h15m-6-6 6 6-6 6'
};
const pages={dashboard:'Обзор',performance:'Производительность',volumes:'Тома',snapshots:'Снимки',hosts:'Хосты',ports:'Порты',network:'Сеть',events:'Журнал событий',profiles:'Профиль массива'};
const icon=k=>`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[k]}"/></svg>`;
const esc=x=>String(x??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=x=>Number(x).toLocaleString('ru-RU',{maximumFractionDigits:2});
const size=x=>x>0&&x<2**30?fmt(x/2**20)+' МиБ':fmt(x/2**30)+' ГиБ';
const time=(t,full=false)=>new Date(t*1000).toLocaleTimeString('ru-RU',full?{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'}:undefined);
const tag=(x,kind='')=>`<span class="tag ${kind}">${esc(x)}</span>`;
const more=k=>`<button class="more" data-page="${k}">Все ${icon('arrow')}</button>`;
const heading=(label,extra='')=>`<div class="paneltitle"><h2>${label}</h2>${extra}</div>`;
const empty=x=>`<div class="empty">${esc(x)}</div>`;
const verbs={create:'Создан',delete:'Удалён',attach:'Подключён',detach:'Отключён',resize:'Расширен',rename:'Переименован',replace:'Обновлён',status:'Изменён',link:'Изменилось состояние',errors:'Ошибки FC',switch:'Изменён'};
const nouns={lun:'том',snapshot:'снимок',host:'хост',mapping:'том',port:'порта',profile:'профиль'};
const status={Online:'В сети',Disabled:'Отключён',Offline:'Нет связи',Enabled:'Включён',Simulated:'Симуляция',Unknown:'Нет данных',Missing:'Не найден',Linkdown:'Нет сигнала'};
let state=null, paused=false, loading=false, rows=[], page='dashboard', seq=0;
$('nav').innerHTML=Object.entries(pages).map(([k,v])=>`<a href="#${k}" id="link-${k}">${icon(k)}${v}</a>`).join('');
for(const k of ['refresh','pause','logout']) $(k).innerHTML=icon(k);
function chart(s){
  const series=s.series, end=series[series.length-1][0], max=s.total;
  const points=series.map(([t,u])=>[Math.max(0,600-(end-t)*600/360),120-118*u/max]);
  const line=points.map(p=>p.join(',')).join(' '), [x,y]=points[points.length-1];
  return `<section>${heading('Занято в пуле','<span class="legend">'+size(s.used)+' из '+size(max)+'</span>')}
   <div class="chart"><div class="graph">
   <span>${size(max)}</span><span>${size(max/2)}</span><span>0</span>
   <svg class="plot" preserveAspectRatio="none" viewBox="0 0 600 120" role="img" aria-label="Использование пула за шесть минут">
   <defs><linearGradient id="fill" x2="0" y2="1"><stop stop-color="#00b2ac" stop-opacity=".22"/><stop offset="1" stop-color="#00b2ac" stop-opacity=".02"/></linearGradient></defs>
   <path d="M0 0H600M0 60H600M0 120H600" stroke="#dfe8ec" stroke-dasharray="4 4"/>
   <polygon points="${points[0][0]},120 ${line} 600,120" stroke="none" fill="url(#fill)"/>
   <polyline points="${line}" stroke="#079e99" stroke-width="2.5" vector-effect="non-scaling-stroke"/>
   <circle cx="${x}" cy="${y}" r="4" fill="#079e99" stroke="white" stroke-width="2"/>
   </svg></div><div class="axis"><span>−6 мин</span><span>−4 мин</span><span>−2 мин</span><span>Сейчас</span></div></div></section>`;
}
function table(labels,body){
 return `<div class="table"><table><thead><tr>${labels.map(l=>'<th>'+l+'</th>').join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
}
function events(items,full){
 return items.map(e=>`<div class="event"><b class="dot ${esc(e.action)}"></b><div><strong>${esc(verbs[e.action])} ${esc(nouns[e.kind])}</strong><small>${esc(e.name)}${e.counters?perfUI.describe(e.counters):''}${e.host?' → '+esc(e.host):''}${e.status?' · '+esc(status[e.status]||e.status):''}${e.size?' · '+size(e.size):''}</small></div><time>${time(e.at,full)}</time></div>`).join('') || empty('Пока нет событий');
}
function portTag(p){
 const cls=p.status==='Simulated'?'sim':(['Online','Enabled'].includes(p.status)?'':'bad');
 return tag(status[p.status]||p.status,cls);
}
function rowButton(r,title){
 return `<button data-item="${rows.indexOf(r)}"><span>${esc(title)}</span></button>`;
}
function showRows(k,list,short=false){
 if(k==='events')return events(list,!short);
 if(!list.length)return empty('Здесь пока нет записей');
 if(k==='ports')return list.map(p=>`<div class="port"><i class="badge ${p.protocol==='FC'?'fc':''}">${icon('ports')}</i><div><strong>${p.protocol}${p.speed?' · '+esc(p.speed):''}</strong><button class="portlink" data-item="${rows.indexOf(p)}">${esc(p.address)}</button></div>${portTag(p)}</div>`).join('');
 if(k==='hosts')return table(['Хост','Инициаторы','LUN ID'],list.map(r=>`<tr data-item="${rows.indexOf(r)}"><td>${rowButton(r,r.name)}</td><td>${r.initiators.map(esc).join('<br>')||'—'}</td><td>${r.slots.join(', ')||'—'}</td></tr>`).join(''));
 const snap=k==='snapshots';
 let heads=['Имя','Размер','LUN ID','Состояние'];
 if(!short)heads.push(snap?'Источник':'Хосты','WWN');
 return table(heads,list.map(r=>{
  let st=!r.healthy?tag('Ошибка','bad'):snap?(r.status==='43'?tag('Активен'):tag('Снимок','neutral')):r.hosts.length?tag('Назначен'):tag('Свободен','neutral');
  return `<tr data-item="${rows.indexOf(r)}"><td>${rowButton(r,r.name)}</td><td>${size(r.size)}</td><td>${r.slot}</td><td>${st}</td>${short?'':`<td>${esc(snap?r.parent:r.hosts.join(', ')||'—')}</td><td>${esc(r.wwn)}</td>`}</tr>`;
 }).join(''));
}
function card(k,label,value,desc){
 return `<button class="card" data-page="${k}"><div class="row">${label}${icon(k)}</div><strong>${value}</strong><div class="sub">${desc}</div></button>`;
}
const checks=[
 ['OpenStack upstream','2025.1 · Epoxy','2.0.9'],
 ['OpenStack upstream','2025.2 · Flamingo','2.0.9'],
 ['OpenStack upstream','2026.1 · Gazpacho','2.0.9'],
 ['OpenStack upstream','2026.2 · Hibiscus','2.0.9'],
 ['PVS','Cinder PVS','26.2.0'],
 ['KeyStack','2025.2.2 · Caracal','2.7.RC3'],
 ['KeyStack','2026.2','25.4.0']
];
function profileBar(s){
 const p=s.profiles[s.profile];
 return `<button class="profileBar" data-page="profiles">${icon('profiles')}<strong>${esc(p.model)}</strong>
  <span>${esc(p.version)} · ${esc(p.reference)} · ${esc(p.copy)}</span>
  <b>Профиль и драйверы ${icon('arrow')}</b></button>`;
}
let lastChoices='';
function renderProfiles(s){
 const reason=s.preview?'Снимок интерфейса. Управление доступно в работающей панели.':
  s.occupied?'Смена заблокирована. Нужен пустой массив без томов, снимков, хостов, групп и назначений.':
  !s.up?'Для смены профиля требуется связь с REST.':
  'Смена доступна на пустом массиве с отдельным паролем администратора.';
 const cards=Object.entries(s.profiles).map(([id,p])=>{
  const active=id===s.profile;
  const action=active?tag('Активен'):`<button class="primary" data-select="${esc(id)}" ${s.preview||s.occupied||!s.up?'disabled':''}>Выбрать ${esc(id.toUpperCase())}</button>`;
  return `<section class="choice ${active?'active':''}">${heading(esc(p.model),action)}
   ${dl([['Ориентир',p.reference],['PRODUCTVERSION',p.version],['Клонирование',p.copy],['XML для Cinder','<Product>'+s.product+'</Product>']])}</section>`;
 }).join('');
 const markup=`<div class="pair">${cards}</div><p class="explain">${esc(reason)}</p>`;
 if(lastChoices!==markup){$('choices').innerHTML=markup;lastChoices=markup}
 if(!$('matrix').hasChildNodes())$('matrix').innerHTML=table(['Источник','Ветка или сборка','Версия драйвера','V3 · LUNCopy','V6 · ClonePair'],
  checks.map(row=>'<tr>'+row.map(x=>'<td>'+esc(x)+'</td>').join('')+'<td>'+tag('FC и iSCSI')+'</td><td>'+tag('FC и iSCSI')+'</td></tr>').join(''));
}
function render(){
 if(!state)return;
 const s=state;
 $('title').textContent=pages[page];
 for(const k of Object.keys(pages))$('link-'+k).classList.toggle('current',k===page);
 $('pool').innerHTML=icon('pool')+esc(s.pool);
 $('health').innerHTML=s.up?tag('REST доступен'):tag('REST недоступен','bad');
 $('device').textContent=s.device;
 $('mode').innerHTML=(s.mode==='sim'?tag('Симуляция','sim'):tag('Linux LIO'))+' · '+(paused?'Пауза':'3 с');
 $('clock').textContent=(paused?'Пауза · ':'Обновлено ')+time(s.at);
 const volumes=s.volumes.filter(v=>v.kind==='lun'),snapshots=s.volumes.filter(v=>v.kind==='snapshot');
 const mapped=volumes.filter(v=>v.hosts.length).length;
 const lists={volumes,snapshots,ports:s.ports,hosts:s.hosts,events:s.events};
 rows=[...s.volumes,...s.hosts,...s.ports];
 $('overview').hidden=page!=='dashboard';
 $('profiles').hidden=page!=='profiles';
 $('network').hidden=page!=='network';
 $('performance').hidden=page!=='performance';
 $('list').hidden=['dashboard','profiles','network','performance'].includes(page);
 $('view').textContent=s.preview?'Снимок':page==='profiles'?'Эмуляция REST':'Наблюдатель';
 if(page==='performance'){perfUI.render(s);return}
 if(page==='network'){netUI.render(s);return}
 if(page==='profiles'){renderProfiles(s);return}
 if(page==='dashboard'){
  const cards=[card('pool','Свободно в пуле',size(s.total-s.used),fmt(s.used/s.total*100)+'% занято'),
   card('volumes','Тома',volumes.length+' <span>· '+size(s.provisioned)+'</span>',mapped+' назначено хостам'),
   card('snapshots','Снимки',snapshots.length+' <span>· '+size(s.used-s.provisioned)+'</span>','Учтены в пуле'),
   card('hosts','Хосты',s.hosts.length,'Назначений LUN · '+s.mappings)];
  $('overview').innerHTML=profileBar(s)+`<div class="cards">${cards.join('')}</div>${perfUI.summary(s)}<div class="board">
   <div class="column">${chart(s)}<section>${heading('Тома',more('volumes'))}${showRows('volumes',volumes.slice(-6).reverse(),true)}</section></div>
   <div class="column"><section>${heading('Порты',more('ports'))}${showRows('ports',s.ports.slice(0,4),true)}</section>
   <section>${heading('Последние события',more('events'))}${events(s.events.slice(0,5),false)}</section></div></div>`;
 }else{
  const q=$('filter').value.toLowerCase().trim();
  const filtered=lists[page].filter(r=>(JSON.stringify(r)+' '+(verbs[r.action]||'')+' '+(nouns[r.kind]||'')).toLowerCase().includes(q));
  $('matches').textContent=filtered.length+' из '+lists[page].length;
  $('results').innerHTML=filtered.length?showRows(page,filtered):empty(q?'Совпадений нет':'Здесь пока нет записей');
 }
}
function details(r){
 let entries=[],title='',extra='';
 if(!r){
  title=state.pool;
  entries=[['Серийный номер',state.device],['Тома без снимков',size(state.provisioned)],['Снимки',size(state.used-state.provisioned)],['Свободно в ФС',size(state.free_disk)],...Object.entries(state.pool_stats)];
 }else if(r.kind){
  title=r.name;
  entries=[['ID объекта',r.id],['WWN',r.wwn],['UUID из описания',r.uuid],['LUN ID',r.slot],['Размер',size(r.size)],['Тип',r.kind==='lun'?'Thin':'Снимок'],['Источник',r.parent],['Хосты',r.hosts.join(', ')||'—']];
  for(const p of r.paths)extra+=`<h2>${p.protocol} · ${esc(p.host)}</h2>${dl(Object.entries(p).filter(([k])=>k!=='host'&&k!=='protocol'))}`;
 }else if(r.protocol){
  title=r.protocol+' · '+r.address;
  entries=[['Состояние',status[r.status]||r.status],['Настроен',r.enabled?'Да':'Нет'],[r.protocol==='FC'?'WWPN':'Портал',r.address],['IQN',r.iqn],['PCI',r.pci],['PCI ID',r.model],['Драйвер',r.driver],['Скорость',r.speed],['Разрешены',r.allowed.join(', ')]];
 }else{
  title=r.name;entries=[['Инициаторы',r.initiators.join(', ')],['LUN ID',r.slots.join(', ')]];
 }
 $('detailBody').innerHTML='<h2>'+esc(title)+'</h2>'+dl(entries)+extra;
 $('details').showModal();
}
function dl(data){return '<dl>'+data.filter(([,v])=>v!=null).map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl>'}
function route(){
 $('netDialog').close();
 $('switch').close();
 const hash=location.hash.slice(1);
 page=Object.hasOwn(pages,hash)?hash:'dashboard';
 $('filter').value='';render();
 if(page==='performance'&&state&&!paused)update();
}
function showAuth(){
 netUI.clear();perfUI.clear();
 $('switch').close();$('profileMessage').hidden=true;
 seq++;state=null;rows=[];$('app').hidden=true;$('auth').hidden=false;$('password').focus();
 $('details').close();$('overview').replaceChildren();$('results').replaceChildren();$('detailBody').replaceChildren();
}
async function update(){
 if(loading)return;
 loading=true;
 const current=seq, query=perfUI.query();
 try{
  const resp=await fetch('/api/state'+query,{cache:'no-store',signal:AbortSignal.timeout(7500)});
  if(current!==seq)return;
  if(resp.status===401){showAuth();return}
  if(!resp.ok)throw Error();
  const data=await resp.json();if(current!==seq)return;
  state=data;$('auth').hidden=true;$('app').hidden=false;$('notice').hidden=true;
  render();
 }catch{
  if(current!==seq)return;
  $('app').hidden=false;$('auth').hidden=true;
  $('notice').textContent=state?'Связь с сервером прервана. Показаны последние полученные данные.':'Нет свежих данных массива. Повторяем подключение…';
  $('notice').hidden=false;
 }finally{
  loading=false;
  if(current===seq&&state&&!paused&&page==='performance'&&query!==perfUI.query())update();
 }
}
const post=(action,body='')=>fetch('/api/'+action,{method:'POST',headers:{'X-Dorado':'monitor'},body});
$('login').onsubmit=async e=>{
 e.preventDefault();
 try{
  const response=await post('login',$('password').value);
  $('password').value='';
  if(!response.ok){$('error').textContent=response.status===429?'Повторите через минуту':'Проверьте пароль';return}
  $('error').textContent='';await update();
 }catch{$('error').textContent='Нет связи с сервером'}
};
$('logout').onclick=async()=>{showAuth();await post('logout')};
$('pause').onclick=()=>{paused=!paused;$('pause').innerHTML=icon(paused?'play':'pause');$('pause').title=paused?'Продолжить обновление':'Приостановить обновление';render();if(!paused)update()};
$('refresh').onclick=update;
let pending;
$('choices').onclick=e=>{
 const id=e.target.closest('[data-select]')?.dataset.select;
 if(!id||!state||state.preview||state.occupied||!state.up)return;
 const target=state.profiles[id];
 pending={expected:state.profile,profile:id};
 $('profileMessage').hidden=true;
 $('switchTitle').textContent='Перейти на '+target.model+'?';
 $('transition').textContent=state.profiles[state.profile].version+' → '+target.version+' · '+target.copy;
 $('switchError').textContent='';
 $('switch').showModal();$('adminKey').focus();
};
$('cancel').onclick=()=>$('switch').close();
$('switch').onclose=()=>{$('adminKey').value='';pending=null};
$('switchForm').onsubmit=async e=>{
 e.preventDefault();
 if(!pending||$('apply').disabled)return;
 const request=pending,current=seq;
 $('apply').disabled=true;$('switchError').textContent='';
 try{
  const response=post('profile',JSON.stringify({...request,password:$('adminKey').value}));
  $('adminKey').value='';
  const result=await response;
  if(seq!==current)return;
  if(result.status===401){showAuth();return}
  if(result.ok||result.status===409){
   $('switch').close();
   $('profileMessage').textContent=result.ok?'Профиль изменён на '+state.profiles[request.profile].model+'. Заново запустите тестовый backend Cinder.':'Массив занят или профиль уже изменился. Проверьте состояние.';
   $('profileMessage').hidden=false;
   await update();
  }else if(pending===request){
   $('switchError').textContent=({403:'Проверьте пароль смены профиля.',429:'Повторите через минуту.'})[result.status]||'Не удалось применить профиль. Проверьте состояние массива.';
   $('adminKey').focus();
  }
 }catch{if(pending===request)$('switchError').textContent='Нет связи. Обновите состояние перед повтором.'}
 finally{$('apply').disabled=false}
};
$('filter').oninput=render;
$('app').onclick=e=>{
 const button=e.target.closest('[data-page],[data-item]');
 if(!button)return;
 if(button.dataset.item!==undefined)details(rows[Number(button.dataset.item)]);
 else if(button.dataset.page==='pool')details();
 else location.hash=button.dataset.page;
};
netUI.init();perfUI.init();
window.addEventListener('hashchange',route);
route();update();
setInterval(()=>{if(!paused&&$('auth').hidden&&!document.hidden)update()},3000);
