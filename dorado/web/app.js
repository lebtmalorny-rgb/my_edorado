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
  warning:'M12 3 1.8 21h20.4L12 3zM12 9v5m0 3v.1',
  arrow:'M4 12h15m-6-6 6 6-6 6'
};
paths.pools=paths.pool;
const pages={dashboard:'Обзор',performance:'Производительность',pools:'Пулы хранения',volumes:'Тома',snapshots:'Снимки',hosts:'Хосты',ports:'Порты',network:'Сеть',events:'Журнал событий',profiles:'Профиль массива'};
const icon=k=>`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[k]}"/></svg>`;
const esc=x=>String(x??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=x=>Number(x).toLocaleString('ru-RU',{maximumFractionDigits:2});
const size=x=>x>0&&x<2**30?fmt(x/2**20)+' МиБ':fmt(x/2**30)+' ГиБ';
const time=(t,full=false)=>new Date(t*1000).toLocaleTimeString('ru-RU',full?{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'}:undefined);
const tag=(x,kind='')=>`<span class="tag ${kind}">${esc(x)}</span>`;
const more=(k,text='Все')=>`<button class="more" data-page="${k}" aria-label="${esc(text+' · '+(pages[k.split('/')[0]]||'Пул'))}">${text} ${icon('arrow')}</button>`;
const heading=(label,extra='')=>`<div class="paneltitle"><h2>${label}</h2>${extra}</div>`;
const empty=x=>`<div class="empty">${esc(x)}</div>`;
const verbs={create:'Создан',delete:'Удалён',attach:'Назначение создано',detach:'Назначение снято',resize:'Расширен',rename:'Переименован',replace:'Обновлён',status:'Изменён',link:'Изменилось состояние',errors:'Ошибки FC',switch:'Изменён'};
const nouns={lun:'том',snapshot:'снимок',host:'хост',mapping:'том',port:'порта',profile:'профиль'};
const status={Online:'В сети',Disabled:'Отключён',Offline:'Нет связи',Enabled:'Включён',Simulated:'Симуляция',Unknown:'Нет данных',Missing:'Не найден',Linkdown:'Нет сигнала'};
let state=null, paused=false, reading=null, rows=new Map(), page='dashboard', seq=0;
$('nav').innerHTML=Object.entries(pages).map(([k,v])=>`<a href="#${k}" id="link-${k}">${icon(k)}${v}</a>`).join('');
for(const k of ['refresh','pause','logout']) $(k).innerHTML=icon(k);
const objectKey=r=>r.protocol?r.protocol+':'+r.address:r.kind?r.kind+':'+r.wwn:'host:'+r.id;
const filters=new Map(),states=new Map();
let poolId='',context=null;
function selectedPool(s){return s?.pools?.find(p=>p.id===poolId)}
function poolFilter(s){
 const pools=s.pools||[];
 const enabled=['dashboard','volumes','snapshots'].includes(page);
 const absent=enabled&&poolId&&!selectedPool(s);
 $('link-pools').hidden=!pools.length;
 $('poolTools').hidden=!enabled||(!poolId&&pools.length<2);
 $('poolMissing').hidden=!absent;
 if(!$('poolTools').hidden){
  const list=[['','Весь массив'],...pools.map(p=>[p.id,p.name+' · ID '+p.id])];
  if(absent)list.push([poolId,'Недоступен · ID '+poolId]);
  const options=list.map(([id,name])=>`<option value="${esc(id)}">${esc(name)}</option>`).join('');
  if($('poolSelector').innerHTML!==options)$('poolSelector').innerHTML=options;
  $('poolSelector').value=poolId;
  $('poolContext').textContent=poolId&&page==='dashboard'?'Хосты, сеть, сеансы iSCSI, события и предупреждения показаны для всего массива.':'';
 }
 return !absent;
}
function poolRows(s,list){
 const body=list.map(p=>{
  const members=s.volumes.filter(v=>v.pool_id===p.id);
  const stats=s.performance?.['pool:'+p.id],pct=p.used/p.total*100;
  const counts=kind=>members.filter(v=>v.kind===kind).length;
  const disk=s.performance?.['disk:'+p.id]?.name;
  const diskLabel=disk?esc(disk):'Диск';
  const shared=p.shared_with?.length?' · общая ФС':'';
  return `<tr><td><button data-page="dashboard/${p.id}">${esc(p.name)}</button><small>ID ${p.id}</small></td>
   <td>${size(p.total)}</td><td><div class="fill"><meter min="0" max="${p.total}" value="${p.used}" aria-label="Занято в ${esc(p.name)}"></meter>${fmt(pct)}%</div></td>
   <td>${size(p.total-p.used)}</td><td>${counts('lun')} / ${counts('snapshot')}</td>
   <td>${perfUI.number(stats?.mib_s)}</td><td>${perfUI.number(stats?.scsi_ops_s)}</td>
   <td><button data-page="performance/pool:${p.id}" aria-label="Графики · ${esc(p.name)} · ID ${p.id}">Графики ${icon('arrow')}</button>
   ${s.mode==='lio'?`<button data-page="performance/disk:${p.id}" aria-label="${diskLabel}${shared} · ${esc(p.name)} · ID ${p.id}">${diskLabel}${shared}</button>`:''}</td></tr>`;
 }).join('');
 return `<div class="poolList">${table(['Пул','Ёмкость','Занято','Свободно','Тома / снимки','МиБ/с','Команд/с','Показатели'],body)}
  <p class="netHint">Скорости учитывают экспортированные LUN. Прочерк означает отсутствие замера. Диск учитывает все процессы на устройстве.</p></div>`;
}
function scoped(s,pool){
 if(!pool)return s;
 const history=s.trend?.scope==='pool:'+pool.id?s.trend.points:[];
 const series=history.filter(p=>Number.isFinite(p.used_bytes)).map(p=>[p.at,p.used_bytes]);
 return {...s,...pool,pool:pool.name,series:series.length?series:[[s.at,pool.used]],
  volumes:s.volumes.filter(v=>v.pool_id===pool.id)};
}
function scopedRoute(name){return poolId?name+'/'+poolId:name}
$('poolSelector').onchange=e=>{
 poolId=e.target.value;
 context=null;
 history.replaceState(null,'','#'+scopedRoute(page));
 render();
 if(!paused)update();
};

const zone=t=>new Intl.DateTimeFormat('ru-RU',{timeZoneName:'shortOffset'})
 .formatToParts(new Date(t*1000)).find(x=>x.type==='timeZoneName').value;
function repaint(element,html){
 if(element.innerHTML===html)return;
 const active=document.activeElement;
 const keep=element.contains(active)?active:null;
 const scroll=Array.from(element.querySelectorAll('.table'),t=>t.scrollLeft);
 element.innerHTML=html;
 element.querySelectorAll('.table').forEach((t,i)=>{if(scroll[i])t.scrollLeft=scroll[i]});
 if(!keep)return;
 // Match by object identifier even if a new row was inserted ahead of the old one.
 const match=Array.from(element.querySelectorAll('button')).find(b=>
  Object.keys(keep.dataset).length&&Object.entries(keep.dataset).every(([k,v])=>b.dataset[k]===v));
 (match||$('title')).focus({preventScroll:true});
}
function chart(s){
 const max=s.total,end=s.at;
 let prev=null, line='';
 for(const [t,u] of s.series){
  if(t<end-360||t>end||!Number.isFinite(u))continue;
  const join=prev!==null&&t>prev&&t-prev<=15;
  line+=(join?'L':'M')+(600-(end-t)*600/360).toFixed(2)+' '+(118-116*u/max).toFixed(2)+(join?'':'h.01');
  prev=t;
 }
 return `${heading(s.pool_stats?'Занято в пуле':'Занято во всех пулах','<span class="legend">'+size(s.used)+' из '+size(max)+'</span>')}
  <div class="chart"><div class="graph">
  <span>${size(max)}</span><span>${size(max/2)}</span><span>0</span>
  <svg class="plot" preserveAspectRatio="none" viewBox="0 0 600 120" role="img" aria-label="Использование пула за шесть минут">
  <path d="M0 0H600M0 60H600M0 120H600" stroke="#dfe8ec" stroke-dasharray="4 4"/>
  <path class="trace line0" d="${line}" vector-effect="non-scaling-stroke"/>
  </svg></div><div class="axis"><span>${time(end-360)}</span><span>${time(end-180)}</span><span>${time(end)}</span></div></div>`;
}
function table(labels,body){
 return `<div class="table"><table><thead><tr>${labels.map(l=>'<th>'+l+'</th>').join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
}
function eventTitle(e){
 if(e.action==='errors')return 'Ошибки порта FC';
 if(e.kind==='mapping')return verbs[e.action];
 return (verbs[e.action]||e.action)+' '+(nouns[e.kind]||e.kind);
}
function events(items,full){
 return items.map(e=>`<div class="event"><b class="dot ${esc(e.action)}"></b><div><strong>${esc(eventTitle(e))}</strong><small>${esc(e.name)}${e.counters?perfUI.describe(e.counters):''}${e.host?' → '+esc(e.host):''}${e.status?' · '+esc(status[e.status]||e.status):''}${e.size?' · '+size(e.size):''}</small></div><time>${time(e.at,full)}</time></div>`).join('') || empty('Пока нет событий');
}
function volumeStatus(r){
 if(!r.healthy)return 'Ошибка';
 if(r.kind==='snapshot')return r.status==='43'?'Активен':'Снимок';
 return r.hosts.length?'Назначен':'Свободен';
}
function stateLabel(r){
 return page==='ports'?(status[r.status]||r.status):volumeStatus(r);
}
function stateFilter(items){
 const select=$('statusFilter');
 select.hidden=Boolean(context)||!['ports','volumes','snapshots'].includes(page);
 if(select.hidden)return '';
 const active=states.get(page)||'';
 const counts=new Map();
 for(const item of items){
  const label=stateLabel(item);
  counts.set(label,(counts.get(label)||0)+1);
 }
 if(active&&!counts.has(active))counts.set(active,0);
 const options=[['','Все состояния',items.length],...Array.from(counts,([label,n])=>[label,label,n])];
 const markup=options.map(([id,label,n])=>`<option value="${esc(id)}">${esc(label)} · ${n}</option>`).join('');
 if(select.innerHTML!==markup)select.innerHTML=markup;
 select.value=active;
 return active;
}
function searchable(r){
 // Include identifiers and path values from the detail view, without JSON property names.
 const labels=[status[r.status]];
 function add(value){
  if(typeof value==='number'||typeof value==='string')labels.push(value);
  else if(value&&typeof value==='object')Object.values(value).forEach(add);
 }
 add(r);
 if(page==='events')labels.push(eventTitle(r),time(r.at,true),r.counters&&perfUI.describe(r.counters));
 if(page==='volumes'||page==='snapshots')labels.push(volumeStatus(r),size(r.size));
 if(page==='pools')labels.push(size(r.total),size(r.total-r.used));
 if(r.size&&page==='events')labels.push(size(r.size));
 return labels.join(' ').toLowerCase();
}
function portTag(p){
 const cls=p.status==='Simulated'?'sim':(['Online','Enabled'].includes(p.status)?'':'bad');
 return tag(status[p.status]||p.status,cls);
}
function rowButton(r,title){
 return `<button data-item="${esc(objectKey(r))}"><span>${esc(title)}</span></button>`;
}
function showRows(k,list,short=false){
 if(k==='events')return events(list,!short);
 if(!list.length)return empty('Здесь пока нет записей');
 if(k==='pools')return poolRows(state,list);
 if(k==='ports')return list.map(p=>`<div class="port"><i class="badge ${p.protocol==='FC'?'fc':''}">${icon('ports')}</i><div><strong>${p.protocol}${p.speed?' · '+esc(p.speed):''}</strong><button class="portlink" data-item="${esc(objectKey(p))}">${esc(p.address)}</button></div>${portTag(p)}</div>`).join('');
 if(k==='hosts')return table(['Хост','Инициаторы','LUN ID'],list.map(r=>`<tr data-item="${esc(objectKey(r))}"><td>${rowButton(r,r.name)}</td><td>${r.initiators.map(esc).join('<br>')||'—'}</td><td>${r.slots.join(', ')||'—'}</td></tr>`).join(''));
 const snap=k==='snapshots';
 let heads=['Имя','Размер','LUN ID','Состояние'];
 const showPool=state.pools?.length>1&&!poolId;
 if(showPool)heads.push('Пул');
 if(!short)heads.push(snap?'Источник':'Хосты','WWN');
 return table(heads,list.map(r=>{
  const label=volumeStatus(r),st=tag(label,!r.healthy?'bad':['Свободен','Снимок'].includes(label)?'neutral':'');
  return `<tr data-item="${esc(objectKey(r))}"><td>${rowButton(r,r.name)}</td><td>${size(r.size)}</td><td>${r.slot}</td><td>${st}</td>${showPool?`<td>${esc(r.pool_name)}</td>`:''}${short?'':`<td>${esc(snap?r.parent:r.hosts.join(', ')||'—')}</td><td>${esc(r.wwn)}</td>`}</tr>`;
 }).join(''));
}
function card(k,label,value,desc){
 return `<button class="card" data-page="${k}"><span class="chipIcon">${icon(k.split('/')[0])}</span>
   <span><span class="cardName">${label}</span><strong>${value}</strong><span class="sub">${esc(desc)}</span></span></button>`;
}
function capacity(s){
 const used=s.used/s.total*100,volumes=s.provisioned/s.total*100;
 const portions=[volumes,used-volumes,100-used].filter(p=>p>0);
 let offset=0;
 const dividers=portions.length<2?'':portions.map((part,i)=>{
  const angle=offset*3.6;
  offset+=part;
  // Keep the gap smaller than either neighbour, even for a tiny snapshot.
  const width=Math.min(1.8,part,portions[(i+portions.length-1)%portions.length]);
  return `<line class="ringDivider" x1="107" y1="60" x2="119" y2="60" stroke-width="${width}" transform="rotate(${angle} 60 60)"/>`;
 }).join('');
 const metric=(label,n,key)=>`<div><i class="${key}"></i>${label}<b>${size(n)}</b></div>`;
 const all=s.pools?.length>1&&!poolId;
 const disk=s.shared_with?.length?'Свободно в общей ФС':'Свободно в файловой системе';
 const foot=all?`Пулы хранения <b>${s.pools.length}</b>`:`${disk} <b>${size(s.free_disk)}</b>`;
 return `${heading(all?'Ёмкость всех пулов':'Ёмкость пула',all?more('pools','Все пулы'):more('pool','Сведения'))}
  <div class="capacityBody">
   <div class="ring">
    <svg viewBox="0 0 120 120" aria-hidden="true">
     ${used<100?'<circle cx="60" cy="60" r="53" class="freeEdge"/>':''}
     <circle cx="60" cy="60" r="53" class="free"/>
     <circle cx="60" cy="60" r="53" class="snap" pathLength="100" stroke-dasharray="${used} 100"/>
     <circle cx="60" cy="60" r="53" class="allocated" pathLength="100" stroke-dasharray="${volumes} 100"/>
     ${dividers}
    </svg><strong>${used>0&&used<.01?'&lt;0,01':fmt(used)}%</strong><small>занято</small>
   </div>
   <div class="breakdown">
    <div>Всего<b>${size(s.total)}</b></div>
    ${metric('Тома',s.provisioned,'allocated')}${metric('Снимки',s.used-s.provisioned,'snap')}${metric('Свободно',s.total-s.used,'free')}
   </div>
  </div>
  <div class="footline">${foot}</div>`;
}
function issues(s){
 const items=[];
 function add(k,msg){items.push(`<button data-page="${k}">${esc(msg)} ${icon('arrow')}</button>`)}
 if(!s.up)add('events','REST недоступен');
 if(s.network?.pending)add('network',s.network.pending.device+' · сеть ждёт подтверждения до '+time(s.network.pending.until));
 for(const link of s.network?.links||[]){
  if(link.roles?.length&&!link.carrier)add('network',link.name+' · '+link.roles.join(', ')+' · нет сигнала');
 }
 const failed=s.volumes.filter(v=>!v.healthy);
 for(const kind of ['lun','snapshot']){
  const group=failed.filter(v=>v.kind===kind);
  if(group.length)add(kind==='lun'?'volumes/errors':'snapshots/errors',(kind==='lun'?'Тома':'Снимки')+' с ошибками · '+group.length);
 }
 for(const p of s.ports){
  if(p.enabled&&!['Online','Enabled','Simulated'].includes(p.status))
   add('ports/alert/'+encodeURIComponent(objectKey(p)),p.protocol+' '+p.address+' · '+(status[p.status]||p.status));
  if(p.protocol==='FC'){
   const event=s.events.find(e=>e.action==='errors'&&e.name===p.address&&e.at<=s.at&&e.at>=s.at-360);
   const note=event?perfUI.describe(event.counters)+' · '+time(event.at):perfUI.faultsFor(s,p);
   if(note)items.push(`<button data-scope="fc:${esc(p.address)}">FC ${esc(p.address)}${note} ${icon('arrow')}</button>`);
  }
 }
 if(!items.length)return '';
 return `${icon('warning')}<strong>Требует внимания</strong><div>${items.join('')}</div>`;
}
function storagePorts(s){
 const fc=s.ports.filter(p=>p.protocol==='FC');
 const iscsi=s.ports.filter(p=>p.protocol==='iSCSI');
 const summary=fc.length&&s.mode==='lio'?`<button class="more" data-scope="${poolId?'pool:'+poolId:'fc'}">Сравнить FC ${icon('arrow')}</button>`:'';
 const port=p=>{
  const key='fc:'+p.address,metrics=poolId?s.performance?.['pool:'+poolId]?.fc?.[p.address]:s.performance?.[key], isFC=p.protocol==='FC';
  const target=isFC&&metrics?`data-scope="${esc(key)}"`:`data-item="${esc(objectKey(p))}"`;
  const value=isFC&&metrics?`${perfUI.number(metrics.mib_s)} МиБ/с`:
   isFC||s.mode==='sim'?'':p.sessions==null?'Сеансы неизвестны':'Сеансы · '+p.sessions.length;
  return `<div class="port"><i class="badge ${isFC?'fc':''}">${icon('ports')}</i>
    <div><strong>${esc(p.protocol)}${p.speed?' · '+esc(p.speed):''}</strong>
     <button class="portlink" ${target}>${esc(p.address)}</button></div>
    <span class="portValue">${value}</span>${portTag(p)}</div>`;
 };
 // Reserve space for each protocol even when the other has many targets.
 const groups=[fc,iscsi].map(list=>list.slice(0,2).map(port).join('')).join('');
 const extra=s.ports.length-Math.min(fc.length,2)-Math.min(iscsi.length,2);
 const notes=[!fc.length?'Нет портов FC':'',!iscsi.length?'Нет порталов iSCSI':'',extra?'Ещё '+extra:''].filter(Boolean);
 return `${heading('Порты хранения',`<div>${summary}${more('ports')}</div>`)}
  ${groups}${notes.length?`<div class="footline">${notes.join(' · ')}</div>`:''}`;
}
function overview(s,volumes,snapshots,mapped){
 const multiple=s.pools?.length>1;
 const [signals,signalLabel]=netUI.signalCount(s.network);
 const alerts=issues(state);
 $('issues').hidden=!alerts;
 repaint($('issues'),alerts);
 repaint($('inventory'),[
  card(scopedRoute('volumes'),'Тома',volumes.length,`${mapped} назначено хостам`),
  card(scopedRoute('snapshots'),'Снимки',snapshots.length,size(s.used-s.provisioned)+(multiple&&!poolId?' во всех пулах':' в пуле')),
  card('hosts','Хосты',s.hosts.length,'Назначения LUN · '+s.mappings),
  card('network','Сеть',signals,signalLabel)
 ].join(''));
 repaint($('capacity'),capacity(s));
 repaint($('workload'),perfUI.summary(s));
 $('poolTable').hidden=!multiple||Boolean(poolId);
 if(!$('poolTable').hidden)repaint($('poolTable'),heading('Пулы хранения',more('pools'))+poolRows(s,s.pools));
 repaint($('storagePorts'),storagePorts(s));

 repaint($('recentEvents'),heading('Последние события',more('events'))+events(s.events.slice(0,5),false));
 repaint($('recentVolumes'),heading('Тома',more(scopedRoute('volumes')))+showRows('volumes',volumes.slice(-6).reverse(),true));
 repaint($('spaceHistory'),chart(s));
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
 return `<button class="profileBar" title="Профиль и драйверы" data-page="profiles">${icon('profiles')}<strong>${esc(p.model)}</strong>
  <span>${esc(p.version)} · ${esc(p.reference)} · ${esc(p.copy)}</span>
  ${icon('arrow')}</button>`;
}
let lastChoices='';
function isStale(){
 return Boolean(failure||!state||(!state.preview&&performance.now()-observed>15000));
}
function profileBlocked(s){
 return s.preview||s.occupied||!s.up||Boolean(s.network?.pending||unverified)||isStale();
}
function renderProfiles(s){
 const net=s.network?.pending;
 const reason=s.preview?'Снимок интерфейса. Управление доступно в работающей панели.':
  net?'Сначала завершите изменение сети '+net.device+'.':
  unverified?'Проверьте, какой профиль активен, прежде чем повторять смену.':
  isStale()?'Обновите состояние массива перед сменой профиля.':
  s.occupied?'Смена заблокирована. Нужен пустой массив без томов, снимков, хостов, групп и назначений.':
  !s.up?'Для смены профиля требуется связь с REST.':
  'Смена доступна на пустом массиве с отдельным паролем администратора.';
 const cards=Object.entries(s.profiles).map(([id,p])=>{
  const active=id===s.profile;
  const action=active?tag('Активен'):`<button class="primary" data-select="${esc(id)}" ${profileBlocked(s)?'disabled':''}>Выбрать ${esc(id.toUpperCase())}</button>`;
  return `<section class="choice ${active?'active':''}">${heading(esc(p.model),action)}
   ${dl([['Ориентир',p.reference],['PRODUCTVERSION',p.version],['Клонирование',p.copy],['XML для Cinder','<Product>'+s.product+'</Product>']])}</section>`;
 }).join('');
 const check=net?' <button class="netAction" data-page="network">К проверке сети</button>':
  unverified?' <button class="netAction" id="checkActive">Проверить профиль</button>':'';
 const markup=`<div class="pair">${cards}</div><p class="explain">${esc(reason)}${check}</p>`;
 if(lastChoices!==markup){$('choices').innerHTML=markup;lastChoices=markup}
 if(!$('matrix').hasChildNodes())$('matrix').innerHTML=table(['Источник','Ветка или сборка','Версия драйвера','V3 · LUNCopy','V6 · ClonePair'],
  checks.map(row=>'<tr>'+row.map(x=>'<td>'+esc(x)+'</td>').join('')+'<td>'+tag('FC и iSCSI')+'</td><td>'+tag('FC и iSCSI')+'</td></tr>').join(''));
}
let failure='',observed=0;
function freshness(){
 const s=state;
 const stale=failure||(s&&isStale()?'Нет нового замера более 15 с.':'');
 const message=stale+(stale&&s?' Показаны последние данные. Обновите для проверки.':'');
 if($('notice').textContent!==message)$('notice').textContent=message;
 $('notice').hidden=!stale;
 $('app').classList.toggle('stale',Boolean(stale));
 $('pause').disabled=!s;
 if(!s)return;
 $('health').innerHTML=stale?tag('REST не проверен','neutral'):s.up?tag('REST доступен'):tag('REST недоступен','bad');
 const prefix=stale?'Устарело':paused?'Пауза':s.preview?'Снимок':'Замер';
 $('clock').textContent=prefix+' · '+time(s.at,Boolean(stale||paused))+' '+zone(s.at);
 $('clock').classList.toggle('frozen',Boolean(paused||stale));
 profileGuard();
 if(stale){
  if(page==='profiles')renderProfiles(s);
  if(page==='network')netUI.render(s);
 }
}
function render(){
 if(!state)return;
 const s=state;
 $('title').textContent=page==='dashboard'?'Обзор системы':pages[page];
 document.title=pages[page]+' · '+s.pool+' · Dorado Lab';
 for(const k of Object.keys(pages)){
  const link=$('link-'+k);
  if(['dashboard','volumes','snapshots'].includes(k))link.hash=scopedRoute(k);
  link.classList.toggle('current',k===page);
  if(k===page)link.setAttribute('aria-current','page');
  else link.removeAttribute('aria-current');
 }
 $('pool').innerHTML=icon('pool')+`<span>${esc(s.pool)}<small>${s.mode==='sim'?'Симуляция':'Linux LIO'} · ${esc(s.device)}</small></span>`;
 $('mode').textContent=s.preview?'Снимок':paused?'Обновление приостановлено':'Опрос каждые 3 с';
 $('device').textContent='Dorado Lab · '+s.profile.toUpperCase();
 $('profileLink').hidden=page!=='dashboard';
 if(page==='dashboard')repaint($('profileLink'),profileBar(s));
 freshness();
 if($('details').open)return;
 const valid=poolFilter(s),view=scoped(s,selectedPool(s));
 const volumes=view.volumes.filter(v=>v.kind==='lun'),snapshots=view.volumes.filter(v=>v.kind==='snapshot');
 const mapped=volumes.filter(v=>v.hosts.length).length;
 const lists={pools:s.pools||[],volumes,snapshots,ports:s.ports,hosts:s.hosts,events:s.events};
 rows=new Map([...s.volumes,...s.hosts,...s.ports].map(r=>[objectKey(r),r]));
 $('overview').hidden=!valid||page!=='dashboard';
 $('profiles').hidden=page!=='profiles';
 $('network').hidden=page!=='network';
 $('performance').hidden=page!=='performance';
 $('list').hidden=!valid||['dashboard','profiles','network','performance'].includes(page);
 $('view').textContent=s.preview?'Снимок':page==='profiles'?'Эмуляция REST':'Наблюдатель';
 if(!valid)return;
 if(page==='performance'){perfUI.render(s);return}
 if(page==='network'){netUI.render(s);return}
 if(page==='profiles'){renderProfiles(s);return}
 if(page==='dashboard')overview(view,volumes,snapshots,mapped);
 else{
  const q=$('filter').value.toLowerCase().trim();
  const candidates=context?lists[page].filter(context.match):lists[page];
  const choice=stateFilter(candidates);
  const filtered=candidates.filter(r=>(!choice||stateLabel(r)===choice)&&(!q||searchable(r).includes(q)));
  $('listContext').hidden=!context;
  if(context){
   const previous=filters.get(page),previousState=states.get(page);
   let label=context.label;
   if(context.port){
    const p=candidates[0];
    label+=' · '+(p?(status[p.status]||p.status):'Порт отсутствует')+' · '+context.port;
   }
   if($('contextText').textContent!==label)$('contextText').textContent=label;
   $('contextAt').textContent=' · '+time(s.at)+' '+zone(s.at);
   $('restoreFilter').textContent=(previous?'Вернуть поиск «'+previous+'»':previousState?'Вернуть фильтр':'Показать все')+
    (previousState?' · '+previousState:'');
  }
  $('matches').textContent=filtered.length+' из '+candidates.length;
  repaint($('results'),filtered.length?showRows(page,filtered):empty(q||choice?'Совпадений нет':context?.missing||'Здесь пока нет записей'));
 }
}
function details(r){
 let entries=[],title='',extra='';
 if(!r){
  const pool=selectedPool(state)||state.pools?.[0]||state;
  title=pool.name||state.pool;
  entries=[['Серийный номер',state.device],['ID пула',pool.id],['Тома без снимков',size(pool.provisioned)],['Снимки',size(pool.used-pool.provisioned)],['Свободно в ФС',size(pool.free_disk)],...Object.entries(pool.pool_stats)];

 }else if(r.kind){
  title=r.name;
  entries=[['Пул',r.pool_name],['ID пула',r.pool_id],['ID объекта',r.id],['WWN',r.wwn],['UUID из описания',r.uuid],['LUN ID',r.slot],['Размер',size(r.size)],['Тип',r.kind==='lun'?'Thin':'Снимок'],['Источник',r.parent],['Хосты',r.hosts.join(', ')||'—']];
  if(r.hosts.length)entries.push(['Доступность на хосте','Не проверена']);
  for(const p of r.paths)extra+=`<h2>${p.protocol} · ${esc(p.host)}</h2>${dl(Object.entries(p).filter(([k])=>k!=='host'&&k!=='protocol'))}`;
 }else if(r.protocol){
  title=r.protocol+' · '+r.address;
  entries=[['Состояние',status[r.status]||r.status],['Настроен',r.enabled?'Да':'Нет'],[r.protocol==='FC'?'WWPN':'Портал',r.address],['IQN',r.iqn],['PCI',r.pci],['PCI ID',r.model],['Драйвер',r.driver],['Скорость',r.speed],['Разрешены',r.allowed.join(', ')]];
 }else{
  title=r.name;entries=[['Инициаторы',r.initiators.join(', ')],['LUN ID',r.slots.join(', ')]];
 }
 const key=r?.kind?'lun:'+r.wwn:r?.protocol==='FC'?'fc:'+r.address:null;
 const link=key&&state.performance?.[key]?`<a href="#performance/${esc(key)}">Производительность ${icon('arrow')}</a>`:'';
 $('detailBody').innerHTML=`<h2 id="detailTitle">${esc(title)}</h2><small>Снимок · ${time(state.at,true)} ${zone(state.at)}</small>${dl(entries)}${extra}${link}`;

 $('details').showModal();
}
function dl(data){return '<dl>'+data.filter(([,v])=>v!=null).map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl>'}
function listContext(scope,key,from,until){
 if(scope==='errors'&&['volumes','snapshots'].includes(page)){
  return {label:'Из предупреждения · Ошибка · Весь массив',match:r=>!r.healthy,missing:'В последнем замере ошибок нет'};
 }
 if(page==='ports'&&scope==='alert'&&key){
  let port;
  try{port=decodeURIComponent(key).replace(':',' ')}catch{return null}
  return {label:'Из предупреждения',port,match:r=>encodeURIComponent(objectKey(r))===key,
          missing:'В последнем замере этот порт отсутствует'};
 }
 if(page==='events'&&scope==='fc'&&/^[a-f0-9]{16}$/.test(key)&&Number.isFinite(+until)&&
    Number.isFinite(+from)&&+from>=0&&+until>=+from&&+until<8640000000000){
  return {label:'FC '+key+' · '+time(+from,true)+' – '+time(+until,true)+' '+zone(+until)+' · Замер',
          match:r=>r.kind==='port'&&r.name===key&&r.at>=+from&&r.at<=+until,
          missing:'В доступной истории нет событий порта за этот интервал'};
 }
 return null;
}
$('restoreFilter').onclick=()=>{location.hash=page};
function route(event){
 $('netDialog').close();$('switch').close();$('details').close();
 if(!context)filters.set(page,$('filter').value);
 const [hash,scope,...args]=location.hash.slice(1).split('/');
 page=Object.hasOwn(pages,hash)?hash:'dashboard';
 context=listContext(scope,...args);
 poolId=['dashboard','volumes','snapshots'].includes(page)&&/^[0-9]{1,9}$/.test(scope)?scope:'';
 if(page==='performance')perfUI.select(scope);
 $('filter').value=context?'':filters.get(page)||'';
 render();
 if(event&&state){
  window.scrollTo(0,0);
  const origin=history.state?.issue;
  const focus=page==='dashboard'&&origin&&Array.from($('issues').querySelectorAll('button')).find(b=>b.dataset.page===origin);
  (focus||$('title')).focus({preventScroll:true});
  if(!paused)update();
 }
}
function pause(value){
 paused=value;
 $('pause').innerHTML=icon(paused?'play':'pause');
 $('pause').title=paused?'Продолжить обновление':'Приостановить обновление';
 if(paused)reading=null;
}
function showAuth(){
 netUI.clear();perfUI.clear();filters.clear();states.clear();$('filter').value='';
 $('switch').close();$('profileMessage').hidden=true;pending=null;unverified=null;
 seq++;state=null;rows.clear();reading=null;failure='';pause(false);
 $('app').hidden=true;$('auth').hidden=false;$('password').focus();
 document.title='Dorado Lab · Мониторинг';
 $('details').close();
 for(const id of ['poolTable','poolSelector','issues','inventory','capacity','workload','storagePorts','recentVolumes','recentEvents','spaceHistory','profileLink',
  'contextText','contextAt','restoreFilter','statusFilter','profileMessage','results','detailBody','pool','mode','device','health','clock','choices','notice'])$(id).replaceChildren();
 lastChoices='';
 for(const id of ['poolTools','poolMissing','list','overview','performance','network','profiles'])$(id).hidden=true;
}
async function update(force=false){
 const query=perfUI.query(state);
 if(force!==true&&reading?.query===query)return;
 const request=reading={query};
 try{
  const resp=await fetch('/api/state'+query,{cache:'no-store',signal:AbortSignal.timeout(7500)});
  if(reading!==request)return;
  if(resp.status===401){showAuth();return}
  if(!resp.ok){
   failure=resp.status===503?'Нет свежего замера от наблюдателя.':resp.status===403?'Нет доступа к данным.':'Ошибка чтения данных.';
   return;
  }
  const data=await resp.json();if(reading!==request)return;
  if(state?.at!==data.at){
   // The guest and browser clocks can differ. Use the server clock for sample age.
   const server=Date.parse(resp.headers.get('Date'));
   observed=performance.now()-(Number.isFinite(server)?Math.max(0,server-data.at*1000):0);
  }
  if(!state||state.device!==data.device){
   filters.clear();states.clear();$('filter').value='';
   if(page==='performance')perfUI.select(location.hash.split('/')[1]);
  }
  state=data;failure='';
 }catch{
  if(reading===request)failure='Связь с наблюдателем прервана.';
 }finally{
  if(reading===request){
   reading=null;
   $('auth').hidden=true;$('app').hidden=false;
   if(failure)freshness();
   else{
    render();
    if(!paused&&query!==perfUI.query(state))update();
   }
  }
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
$('pause').onclick=()=>{pause(!paused);render();if(!paused)update()};
$('details').onclose=render;
$('refresh').onclick=update;
let pending=null,unverified=null;
function profileMessage(text,warning=false){
 $('profileMessage').textContent=text;
 $('profileMessage').classList.toggle('warning',warning);
 $('profileMessage').hidden=false;
}
function profileGuard(){
 if(!pending||!state)return;
 const blocked=profileBlocked(state)||state.profile!==pending.expected||pending.device!==state.device;
 if(blocked)pending.review=true;
 const verify=pending.unknown||pending.review;
 $('apply').disabled=Boolean(pending.busy||verify);
 $('apply').hidden=Boolean(verify);
 $('verifyProfile').hidden=!verify;
 $('verifyProfile').disabled=Boolean(pending.busy);
 $('adminKey').disabled=Boolean(verify);
 $('profileAuth').hidden=Boolean(verify);
 $('cancel').textContent=verify||pending.busy?'Закрыть':'Отмена';
 if(verify){
  $('adminKey').value='';
  const message=pending.unknown?'Исход смены неизвестен. Проверьте активный профиль перед повтором.':
   'Состояние изменилось или данные устарели. Проверьте профиль.';
  if(pending.guardMessage!==message){
   pending.guardMessage=message;
   $('switchTitle').textContent='Проверка профиля '+pending.expected.toUpperCase()+' → '+pending.profile.toUpperCase();
   $('switchError').textContent=message;
  }
 }
}
$('choices').onclick=e=>{
 if(e.target.closest('#checkActive')){verifyActive();return}
 const id=e.target.closest('[data-select]')?.dataset.select;
 if(!id||!state||profileBlocked(state))return;
 const target=state.profiles[id];
 pending={expected:state.profile,profile:id,device:state.device};
 $('profileMessage').hidden=true;
 $('switchTitle').textContent='Перейти на '+target.model+'?';
 $('transition').textContent=state.profiles[state.profile].version+' → '+target.version+' · '+target.copy;
 $('switchError').textContent='';
 profileGuard();
 $('switch').showModal();$('adminKey').focus();
};
$('cancel').onclick=()=>$('switch').close();
$('switch').onclose=()=>{$('adminKey').value='';pending=null};
$('verifyProfile').onclick=verifyActive;
async function verifyActive(){
 const r=pending||unverified;
 if(!r||r.busy)return;
 r.busy=true;profileGuard();
 await update(true);
 r.busy=false;
 if((pending!==r&&unverified!==r)||!state)return;
 if(isStale()||state.device!==r.device){
  profileGuard();
  const message='Не удалось получить свежие данные этого массива. Проверьте связь.';
  if(pending===r)$('switchError').textContent=message;
  else profileMessage(message,true);
  return;
 }
 const active=state.profiles[state.profile].model;
 unverified=null;
 $('switch').close();
 renderProfiles(state);
 const changed=state.profile===r.profile;
 profileMessage('Активен '+active+'. '+(changed?'Повторная смена не требуется. Заново запустите тестовый backend Cinder.':
  'Переход не подтверждён. Сверьте журнал перед новой командой.'),!changed);
}
$('switchForm').onsubmit=async e=>{
 e.preventDefault();
 profileGuard();
 if(!pending||$('apply').disabled)return;
 const request=pending,current=seq;
 request.busy=true;profileGuard();$('switchError').textContent='';
 try{
  const {expected,profile}=request;
  const response=post('profile',JSON.stringify({expected,profile,password:$('adminKey').value}));
  $('adminKey').value='';
  const result=await response;
  if(seq!==current)return;
  if(result.status===401){showAuth();return}
  if(result.ok||result.status===409){
   if(pending===request)$('switch').close();
   await update(true);
   if(seq!==current||!state)return;
   if(result.ok){
    const verified=!isStale()&&state.device===request.device&&state.profile===profile;
    profileMessage(verified?'Профиль изменён на '+state.profiles[profile].model+'. Заново запустите тестовый backend Cinder.':
     'Сервер принял смену. Обновите данные для проверки активного профиля.',!verified);
   }else{
    profileMessage(state.network?.pending?'Сначала завершите изменение сети '+state.network.pending.device+'.':
      'Массив занят или профиль уже изменился. Проверьте состояние.',true);
   }
  }else if(result.status>=500)request.unknown=true;
  else if(pending===request){
   $('switchError').textContent=({403:'Проверьте пароль смены профиля.',429:'Повторите через минуту.'})[result.status]||'Не удалось применить профиль. Проверьте состояние массива.';
   $('adminKey').focus();
  }
 }catch{request.unknown=true}
 finally{
  request.busy=false;
  if(request.unknown&&seq===current){
   unverified=request;
   profileMessage('Исход смены неизвестен. Сверьте активный профиль и журнал.',true);
   renderProfiles(state);
  }
  if(pending===request){
   profileGuard();
   if(request.unknown)$('verifyProfile').focus();
  }
 }
};
$('filter').oninput=render;
$('statusFilter').onchange=e=>{states.set(page,e.target.value);render()};
$('app').onclick=e=>{
 const button=e.target.closest('[data-page],[data-item],#overview [data-scope]');
 if(!button||!state)return;
 if(button.dataset.item!==undefined){
  const item=rows.get(button.dataset.item);
  if(item)details(item);
 }else if(button.dataset.page==='pool')details();
 else if(button.dataset.scope)location.hash='performance/'+button.dataset.scope;
 else{
  if($('issues').contains(button))history.replaceState({issue:button.dataset.page},'');
  location.hash=button.dataset.page;
 }
};
netUI.init();perfUI.init();
window.addEventListener('hashchange',route);
route();update();
const poll=()=>{
 if(!$('auth').hidden||document.hidden)return;
 freshness();
 if(!paused)update();
};
document.addEventListener('visibilitychange',poll);
setInterval(poll,3000);
