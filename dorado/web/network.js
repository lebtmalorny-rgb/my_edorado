'use strict';
const netUI=(()=>{
 const tabs={ether:'Интерфейсы',virtual:'VLAN и bond',routes:'Маршруты',fc:'Fibre Channel',iscsi:'iSCSI',cinder:'Cinder'};
 let tab='ether', previous='', request=null, waiting=null;
 const note=t=>`<p class="netHint">${t}</p>`;
 const chip=(name,value,sub)=>`<div class="netStat"><small>${name}</small><strong>${esc(value)}</strong>${sub}</div>`;
 const action=(kind,label,device='')=>`<button class="netAction" data-net-action="${kind}" data-name="${esc(device)}"${device?' aria-label="'+esc(label+' '+device)+'"':''}>${esc(label)}</button>`;
 const button=(k,label)=>`<button data-net-tab="${k}">${label}</button>`;
 const ipv4=l=>l.addresses.find(a=>!a.includes(':'))||'';
 const key=(k,s)=>s.network.links.find(x=>x.name===k);
 const fcPorts=s=>Object.entries(s.network.fc);
 const targets=s=>s.ports.filter(x=>x.protocol==='iSCSI');
 function signalCount(n){
  if(!n||(!n.links.length&&n.limited))return ['Нет данных','Неполный опрос'];
  if(!n.links.length)return ['—','Интерфейсы не найдены'];
  const count=n.links.filter(d=>d.carrier).length+' / '+n.links.length;
  return [count,n.limited?'С сигналом · неполные данные':'Интерфейсы с сигналом'];
 }
 function restriction(d){
  if(d.addresses.filter(a=>!a.includes(':')).length>1)return 'несколько IPv4';
  if(d.profile_issue==='addresses')return 'проверьте список IPv4 профиля';
  return d.profile_issue?'упрощённая правка недоступна':'';
 }
 function pendingLabel(p){
  const parts=[p.kind==='vlan'?'VLAN '+p.device.slice(4)+' · '+p.device:p.device];
  if(p.members?.length)parts.push(p.members.join(' + '));
  if(p.address!=null)parts.push(p.address||'DHCP');
  if(p.mtu)parts.push('MTU '+p.mtu);
  return parts.join(' · ');
 }
 const roleName=role=>role==='iscsi'?'iSCSI':role==='management'?'Управление':'Назначение не выбрано';
 const routeName=route=>route.trim().split(/\s+/).join(' через ');
 function comparison(p,n){
  const d=n.links.find(link=>link.name===p.device);
  const routes=n.routes.filter(route=>route.dev===p.device);
  const requested=[pendingLabel(p)],live=[],diff=[];
  const addresses=d?.addresses.filter(ip=>!ip.includes(':'))||[];
  const gateways=routes.filter(r=>r.dst==='default').map(r=>r.gateway||'напрямую');
  if(d){
   live.push(d.name,addresses.join(', ')||'без IPv4','MTU '+d.mtu);
   if(d.mtu!==p.mtu)diff.push('MTU');
  }else diff.push('интерфейс отсутствует');
  if(p.role){
   requested.push(roleName(p.role));
   if(p.address){
    requested.push('Шлюз '+(p.gateway||'не задан'));
    if(!addresses.includes(p.address))diff.push('IPv4');
    if(p.gateway?!gateways.includes(p.gateway):gateways.length)diff.push('шлюз');
   }else if(!addresses.length||!d?.dynamic)diff.push('DHCP');
   if(d)live.push(gateways.length?'Шлюз '+gateways.join(', '):'Без шлюза');
   if(p.route){
    const [dst,via]=p.route.split(' ');
    requested.push('Маршрут '+routeName(p.route));
    const found=routes.filter(r=>r.dst===dst||r.dst+'/32'===dst);
    if(!found.some(r=>r.gateway===via))diff.push('маршрут');
    live.push(found.length?found.map(r=>r.dst+' через '+(r.gateway||'напрямую')).join(', '):'Маршрут не найден');
   }
  }else if(p.kind!=='mtu')requested.push('Сверьте маршруты на консоли');
  return `<div class="netCompare"><div><b>Запрошено</b> ${esc(requested.join(' · '))}</div>
   <div><b>Сейчас на узле</b> ${esc(live.join(' · ')||'Нет данных')}</div>
   ${diff.length?'<div class="netMismatch">Расхождение · '+esc(diff.join(', '))+'. Проверьте сеть до сохранения.</div>':''}</div>`;
 }
 const deadline=p=>'Автооткат в '+time(p.until)+' '+zone(p.until)+'.';
 function countdown(){
  const p=state?.network?.pending,clock=$('netCountdown');
  if(!p||!clock)return;
  const seconds=Math.ceil(p.until-state.at-(performance.now()-observed)/1000);
  clock.textContent=seconds>0?'Осталось около '+seconds+' с.':'Срок истёк. Обновите данные и проверьте адреса.';
 }
 function render(s){
  const n=s.network;
  if(!n){$('netPanel').innerHTML=empty('Для просмотра сети обновите приложение и службу наблюдения.');return}
  const [active,signalLabel]=signalCount(n), iscsi=targets(s);
  const limited=s.preview?'Снимок':n.container?'Сеть контейнера':n.editable?'NetworkManager':'Только просмотр';
  $('view').textContent=limited;
  if(waiting&&!n.pending&&s.at>=waiting.until){
   $('netStatus').hidden=false;
   $('netStatus').textContent='Срок подтверждения '+waiting.device+' истёк. Проверьте адреса, маршруты и связь с узлами.';
  }
  waiting=n.pending;
  const local=n.listen.startsWith('127.');
  const live=iscsi.filter(p=>p.sessions!==null).flatMap(p=>p.sessions);
  const sim=s.mode==='sim';
  const summary=`<section class="netStats">
   ${chip('REST · управление',n.listen+':'+n.port,tag(local?'Только локально':n.listen==='0.0.0.0'?'Все адреса':'Привязка к IP',local?'neutral':'sim'))}
   ${chip('Сетевые интерфейсы',active,signalLabel)}
   ${chip('Fibre Channel',fcPorts(s).length,'портов Linux')}
   ${chip('Сеансы iSCSI',sim||!iscsi.length||iscsi.some(p=>p.sessions===null)?'—':live.length,sim?'Симуляция':!iscsi.length?'Нет порталов':iscsi.some(p=>p.sessions===null)?'Неполные данные':'по ACL в LIO')}
  </section>`;
  const can=n.editable&&n.revisions&&!s.preview&&!s.occupied&&!n.pending&&s.up&&!isStale();
  const warning=n.pending?`<div class="netPending"><div><strong>${esc(n.pending.device)} · Изменение ожидает подтверждения</strong>
    ${comparison(n.pending,n)}
    <p>Проверьте связь с узлами. ${deadline(n.pending)} <span id="netCountdown"></span></p></div>
    <div>${action('rollback','Вернуть настройки')}${action('confirm','Сохранить '+n.pending.device)}</div></div>`:'';
  const panel=tab==='ether'||tab==='virtual'?interfaces(s,can):tab==='routes'?routing(n):
         tab==='fc'?fibre(s):tab==='iscsi'?storage(s):cinder(s);
  const current=summary+warning+panel;
  if(previous!==current){
   repaint($('netSummary'),summary+warning);
   repaint($('netPanel'),panel);
   previous=current;
  }
  countdown();
  checkDraft();
  for(const b of $('netTabs').children)b.setAttribute('aria-pressed',String(b.dataset.netTab===tab));
 }
 function addresses(d){
  const v4=d.addresses.filter(a=>!a.includes(':'));
  const v6=d.addresses.filter(a=>a.includes(':'));
  const line=(label,cls,values,extra='')=>`<dt>${label}</dt><dd class="${cls}">${values.map(v=>`<code>${esc(v)}</code>`).join('<br>')||'—'}${extra}</dd>`;
  // The IPv4 flag is per interface. It does not identify a lease for a particular address.
  const dynamic=d.dynamic&&v4.length?tag(v4.length===1?'Динамический':'Есть динамический','neutral'):'';
  return `<dl class="addresses">${line('IPv4','ipv4',v4,dynamic)}${line('MAC','mac',[d.mac])}${v6.length?line('IPv6','ipv6',v6):''}</dl>`;
 }
 function interfaces(s,can){
  const n=s.network, virtual=tab==='virtual';
  const data=n.links.filter(d=>!virtual||['vlan','bond'].includes(d.kind)||d.master);
  const names=n.links.filter(d=>['bond','ether'].includes(d.kind)&&!d.master);
  const tools=can&&names.length?`<div>${action('vlan','+ VLAN')}${names.filter(d=>bondMember(n,d)).length>1?action('bond','+ Bond'):''}</div>`:'';
  const description=s.preview?'Это снимок панели. Для изменения настроек войдите на сервер.':
   n.container?'Видна только сеть контейнера. Сетью хоста управляет его операционная система.':
   !n.editable?'Режим просмотра. Для изменений нужна установка на Rocky Linux с NetworkManager и обновлёнными службами.':
   !n.revisions?'Для записи обновите службы массива и мониторинга.':
   isStale()?'Обновите состояние сети перед изменением настроек.':
   s.occupied?'Изменение сети заблокировано. Настройте её на пустом массиве до подключения хостов и создания томов.':
   !s.up?'Для изменения сети требуется связь с массивом.':
   n.pending?'Сначала подтвердите или отмените предыдущее изменение.':
   'Порты с привязкой к REST или iSCSI защищены от изменения настроек через панель.';
  const editable=d=>can&&!restriction(d)&&!d.master&&!d.roles.length&&!n.links.some(l=>l.parent===d.name)&&['ether','vlan','bond'].includes(d.kind);
  const actions=data.some(editable);
  const body=data.map(d=>{
   const type=d.master?'В составе '+esc(d.master):d.vlan?'VLAN '+esc(d.vlan)+' · '+esc(d.parent):d.bond?'Bond · '+esc(d.bond):esc(d.driver||d.kind);
   const roles=d.roles.map(r=>tag(r,'sim')).join(' ')||'—';
   const edit=editable(d)?action('edit','Настроить',d.name):'';
   const reason=restriction(d);
   return `<tr><td><strong>${esc(d.name)}</strong><small>${type}</small>
    ${reason&&n.editable?`<small class="netLimit">Только просмотр · ${reason}. Измените профиль с консоли узла.</small>`:''}</td>
    <td>${addresses(d)}</td>
    <td>${!d.admin?tag('Отключён','neutral'):d.carrier?tag('Есть сигнал'):tag('Нет сигнала','bad')}<small>${d.speed?fmt(d.speed)+' Мбит/с':''}</small></td>
    <td><span class="compactLabel">MTU </span>${esc(d.mtu)}</td><td><span class="compactLabel">Службы </span>${roles}</td>
    ${actions?'<td>'+edit+'</td>':''}</tr>`;
  }).join('');
  const heads=['Интерфейс','Адреса','Линия','MTU','Службы'];
  if(actions)heads.push('Действие');
  const content=body?table(heads,body):empty(virtual?'VLAN и объединённых портов пока нет':'Нет доступных сетевых интерфейсов Linux');
  return `<section class="netLinks">${heading(virtual?'VLAN и bond':'Сетевые интерфейсы',tools)}${content}${note(description)}
   ${n.limited?note('Доступны только основные адреса IPv4 и маршруты из сетевого пространства процесса.'):
    data.some(d=>d.addresses.some(a=>a.includes(':')))?note('Локальные адреса канала IPv6 (fe80::/10) скрыты.') : ''}</section>
   <section class="netGuide">${icon('network')}<div><strong>${virtual?'Два независимых пути iSCSI':'Связь с OpenStack'}</strong>
   <p>${virtual?'Для multipath используйте отдельные сети. Bond active-backup объединяет два интерфейса в один логический.':'Сначала назначьте адреса в Linux. Затем укажите адрес управления и порталы хранения в конфигурации Dorado Lab.'}</p></div>
   ${button('cinder','Схема Cinder →')}</section>`;
 }
 function routing(n){
  return `<section>${heading('Маршруты IPv4',tag('Основная таблица','neutral'))}
   ${n.routes.length?table(['Назначение','Шлюз','Интерфейс','Метрика','Источник'],n.routes.map(r=>`<tr><td>${esc(r.dst)}</td><td>${esc(r.gateway||'Напрямую')}</td><td>${esc(r.dev)}</td><td>${esc(r.metric)}</td><td>${esc(r.protocol)}</td></tr>`).join('')):empty('Нет записей в основной таблице IPv4')}
   ${note('Шлюз по умолчанию обычно задают только для управления. Статический маршрут можно добавить в настройках интерфейса. '+button('ether','К интерфейсам →'))}</section>`;
 }
 function fibre(s){
  const list=fcPorts(s);
  const hw=list.map(([wwpn,h])=>`<tr><td>${esc(h.host)}<small>${esc(h.pci)}</small></td><td>${esc(wwpn)}</td><td>${esc(h.driver)}<small>${esc(h.pci_id)}</small></td>
   <td>${tag(h.state,h.state==='Online'?'':'bad')}</td><td>${esc(h.speed)}</td>
   <td>${s.mode==='lio'&&s.ports.some(p=>p.protocol==='FC'&&p.enabled&&p.address===wwpn)?tag('Настроен'):tag('Нет','neutral')}</td></tr>`).join('');
  return `<section>${heading('HBA в Linux',tag('WWPN · sysfs','neutral'))}
   ${hw?table(['Порт / PCI','WWPN','Драйвер','Состояние','Скорость','В LIO'],hw):empty('В системе не обнаружены доступные FC-порты.')}
   ${note('Для FC нужны WWPN инициаторов, целевые порты QLogic ISP2532 и zoning в фабрике. IP на HBA не назначается.')}</section>
   <section>${heading('Целевые порты Dorado',s.mode==='sim'?tag('Симуляция','sim'):'')}${showRows('ports',s.ports.filter(x=>x.protocol==='FC'))}</section>`;
 }
 function storage(s){
  const list=targets(s);
  return `<section>${heading('Порталы и сеансы iSCSI',s.mode==='sim'?tag('Симуляция','sim'):tag('LIO'))}
   ${list.length?table(['Портал / IQN','Группа LIO','Вошедшие инициаторы'],list.map(p=>`<tr>
    <td>${rowButton(p,p.address)}<small>${esc(p.iqn)}</small></td><td>${portTag(p)}</td>
    <td>${p.sessions===null?s.mode==='sim'?'Симуляция':'Нет данных':p.sessions.map(esc).join('<br>')||'Нет сеансов'}</td></tr>`).join('')):empty('Порталы iSCSI не настроены')}
   ${note('Нажмите на портал, чтобы увидеть разрешённые IQN. Отдельно показаны активные входы по данным ACL. Работу multipath проверяйте на инициаторе.')}</section>`;
 }
 function cinder(s){
  const cfg={listen:s.network.listen,port:s.network.port,iscsi:targets(s).map(p=>p.address.split(':')[0])};
  return `<section>${heading('Как подключается том',tag('OpenStack','sim'))}
    <div class="netFlow"><b>cinder-volume</b><span>HTTPS · ${esc(cfg.port)}<br>REST API →</span><b>Dorado Lab</b><span>iSCSI · 3260 или FC<br>↔ данные</span><b>nova-compute</b></div>
    ${note('Драйвер Huawei создаёт LUN и назначает его хосту через REST. На compute-узле os-brick подключает диск по iSCSI или FC. Для копирования образа Glance через cinder-volume этому узлу тоже нужен доступ к данным.')}</section>
    <section>${heading('Привязки в config.json',s.mode==='sim'?tag('Порталы смоделированы','sim'):tag('LIO'))}
    <pre>${esc(JSON.stringify(cfg,null,2))}</pre>
    ${note('Показана часть /var/lib/dorado/config.json. Изменение адреса в Linux не меняет этот файл. Для удалённого Cinder задайте доступный IP в listen и RestURL. Для реального iSCSI укажите локальные адреса порталов и разрешённые IQN в режиме lio. Для FC задайте WWPN в fc.')}</section>`;
 }
 function bondMember(n,d){
  return d.kind==='ether'&&!d.master&&!restriction(d)&&!d.roles.length&&!n.links.some(l=>l.parent===d.name);
 }
 function form(kind,name){
  const n=state.network;
  const edit=kind==='edit', bond=kind==='bond', vlan=kind==='vlan';
  const d=key(name,state);
  const selectable=n.links.filter(l=>bond?bondMember(n,l):!l.master&&['ether','bond'].includes(l.kind));
  const options=selectable.map(l=>`<option value="${esc(l.name)}">${esc(l.name)} · ${esc(l.mac)}</option>`).join('');
  const gw=n.routes.find(r=>r.dev===name&&r.dst==='default')?.gateway||'';
  const initial=edit?ipv4(d):'';
  const ambiguous=edit&&!d.dynamic&&!gw;
  const select=(id,title,values)=>`<div><label for="${id}">${title}</label><select id="${id}">${values}</select></div>`;
  const input=(id,title,value,attrs)=>`<div><label for="${id}">${title}</label><input id="${id}" value="${esc(value)}" ${attrs}></div>`;
  $('netFields').innerHTML=`<div class="netInputs">
   ${edit?'':select('netDevice',vlan?'Родительский интерфейс':'Первый порт',options)}
   ${vlan?input('netVlan','ID VLAN · 1–4094','', 'type="number" min="1" max="4094" required'):''}
   ${bond?select('netSecond','Второй порт',options)+input('netName','Имя bond','bond0','pattern="bond[0-9]{1,3}" required'):''}
   ${select('netRole','Назначение сети',(ambiguous?'<option value="">Выберите назначение</option>':'')+
     '<option value="iscsi">iSCSI · без шлюза</option><option value="management">Управление</option>')}
   ${select('netMethod','Способ получения IPv4','<option value="manual">Вручную</option><option value="auto">DHCP</option>')}
   ${input('netMtu','MTU, байт · 1280–9216',edit?d.mtu:1500,'type="number" min="1280" max="9216" required')}
   ${input('netIP','Адрес IPv4 с префиксом',initial,'placeholder="198.51.100.10/24" required')}
   ${input('netGateway','Шлюз IPv4',gw,'placeholder="Без шлюза"')}
   ${input('netRoute','Добавить маршрут через шлюз','','placeholder="203.0.113.0/24 198.51.100.1"')}
   </div><small id="netModeNote"></small>`;
  if(bond)$('netSecond').selectedIndex=1;
  if(gw||d?.dynamic)$('netRole').value='management';
  if(d?.dynamic)$('netMethod').value='auto';
  function sync(){
   const data=$('netRole').value==='iscsi';
   if(data)$('netMethod').value='manual';
   const auto=$('netMethod').value==='auto';
   $('netMethod').disabled=data;
   $('netIP').disabled=auto;
   $('netRoute').disabled=auto;
   $('netGateway').disabled=data||auto;
   $('netModeNote').textContent=data?'Для iSCSI нужен статический IPv4 без шлюза по умолчанию.':
    auto?'Адрес и маршруты определит DHCP.':!$('netRole').value?'Для правки только MTU назначение можно оставить пустым.':'';
  }
  $('netRole').onchange=sync;
  $('netMethod').onchange=sync;
  sync();
  $('netHelp').textContent=(bond?'Bond active-backup займёт оба порта. ':'')+
   'Проверьте доступ к консоли. Замена профиля IPv4 может прервать SSH. Через 120 с без подтверждения начнётся откат. Привязки в config.json сохранятся.';
 }
 function start(kind,name){
  const n=state.network;
  request={kind,name,array:state.device,links:n.links,revisions:n.revisions,id:n.pending?.id};
  clearError();
  $('netKey').value='';
  if(!request.id){
   form(kind,name);
   request.initial=values();
   request.method=$('netMethod').value;
   request.help=$('netHelp').textContent;
  }
  checkDraft();
 }
 function open(kind,name){
  const n=state.network, p=n.pending;
  if(!n.editable||state.preview)return;
  const finish=['confirm','rollback'].includes(kind);
  if(finish?!p:p||state.occupied||!state.up||!n.revisions||isStale())return;
  const labels={edit:'Настройка '+name,vlan:'Создать VLAN',bond:'Создать bond',
    confirm:'Сохранить '+p?.device,rollback:'Вернуть настройки'};
  $('netTitle').textContent=labels[kind];
  $('netApply').textContent=finish?labels[kind]:'Применить на 120 с';
  $('netStatus').hidden=true;
  if(finish){
   clearError();
   $('netFields').replaceChildren();
   $('netHelp').textContent=deadline(p)+' '+(kind==='confirm'?'Сначала проверьте связь с узлами.':'Будут восстановлены прежние настройки сети.');
  }
  start(kind,name);
  $('netDialog').showModal();
 }
 const val=id=>$(id).disabled?'':$(id).value.trim();
 function values(){
  return {role:val('netRole'),address:val('netIP'),gateway:val('netGateway'),
          mtu:Number(val('netMtu')),route:val('netRoute')};
 }
 function onlyMtu(r){
  if(r.kind!=='edit'||!r.links.find(d=>d.name===r.name)?.uuid)return false;
  const fields=values();
  return fields.mtu!==r.initial.mtu&&r.method===$('netMethod').value&&
    Object.keys(fields).every(k=>k==='mtu'||fields[k]===r.initial[k]);
 }
 function unchanged(r){
  if(r.kind!=='edit'||!r.links.find(d=>d.name===r.name)?.uuid||r.method!==$('netMethod').value)return false;
  const next=values();
  return Object.keys(next).every(k=>next[k]===r.initial[k]);
 }
 function planText(r){
  if(unchanged(r))return 'Изменений нет';
  const v=values(),prev=r.initial;
  const addr=v.address||($('netIP').disabled?'DHCP':'адрес не задан');
  const old=prev.address||(r.method==='auto'?'DHCP':'без IPv4');
  const parts=[devices(r).join(' + ')];
  if(r.kind==='vlan'&&val('netVlan'))parts.push('VLAN '+val('netVlan'));
  if(r.kind==='bond')parts.push(val('netName'));
  if(!onlyMtu(r)){
   parts.push(roleName(v.role),r.kind==='edit'&&old!==addr?old+' → '+addr:addr);
   if(!$('netIP').disabled){
    const gateway=v.gateway||'без шлюза';
    parts.push(prev.gateway&&prev.gateway!==v.gateway?'Шлюз '+prev.gateway+' → '+gateway:
     v.gateway?'Шлюз '+v.gateway:gateway);
    if(v.route)parts.push('Маршрут '+routeName(v.route));
   }
  }
  parts.push('MTU '+(r.kind==='edit'&&prev.mtu!==v.mtu?prev.mtu+' → ':'')+(val('netMtu')||'—'));
  return parts.join(' · ');
 }
 function devices(r){
  return r.kind==='bond'?[val('netDevice'),val('netSecond')]:[r.name||val('netDevice')];
 }
 function payload(r){
  if(r.id)return {action:r.kind,id:r.id};
  const names=devices(r),device=names[0],source=r.links.find(l=>l.name===device);
  const expected=Object.fromEntries(names.map(k=>[k,r.revisions[k]]));
  const spec=onlyMtu(r)?{kind:'mtu',device,uuid:source.uuid,mtu:Number(val('netMtu'))}:
    {kind:r.kind,device,uuid:source.uuid,...values()};
  if(r.kind==='vlan')spec.vlan=Number(val('netVlan'));
  if(r.kind==='bond')Object.assign(spec,{second:val('netSecond'),name:val('netName')});
  return {action:'apply',spec,expected};
 }
 function checkDraft(){
  const r=request,n=state?.network;
  if(!r)return;
  let warning='',rebase=false;
  if(r.uncertain)warning='Исход неизвестен. Проверьте состояние сети и адреса с консоли узла.';
  else if(!n?.editable||state.preview||r.array!==state.device)warning='Управление сетью этого массива сейчас недоступно.';
  else if(r.id&&r.id!==n.pending?.id)warning='Ожидание завершено или изменилось. Проверьте актуальные адреса.';
  else if(r.kind!=='rollback'&&isStale())warning='Перед записью обновите данные массива.';
  else if(!r.id){
   const changed=devices(r).find(name=>!r.revisions[name]||n.revisions?.[name]!==r.revisions[name]);
   if(n.pending||state.occupied||!state.up)warning='Запись заблокирована. Проверьте доступность массива и ожидающие изменения сети.';
   else if(changed){
    const before=r.links.find(d=>d.name===changed), now=key(changed,state);
    const describe=d=>d?(d.addresses.filter(a=>!a.includes(':')).join(', ')||'без IPv4')+' · MTU '+d.mtu:'нет интерфейса';
    warning='Настройки '+changed+' изменились. Проверьте черновик.'+
     '\nПри открытии — '+describe(before)+'\nСейчас — '+describe(now);
    if(r.kind==='edit')warning+='\nВ форме — '+(values().address||($('netIP').disabled?'DHCP':'без IPv4'))+' · MTU '+values().mtu;
    if(describe(before)===describe(now))warning+='\nСверьте профиль подключения и маршруты.';
    rebase=Boolean(now&&onlyMtu(r)&&before.uuid===now.uuid&&before.mac===now.mac&&!restriction(now)&&
                    !now.master&&!now.roles.length&&!n.links.some(d=>d.parent===now.name)&&now.mtu===before.mtu);
   }
   if(r.kind==='edit'){
    $('netHelp').textContent=onlyMtu(r)?'Изменится только MTU. Профиль будет активирован повторно, связь может прерваться. Проверьте связь до автоотката.':r.help;
   }
  }
  if(warning){
   $('netKey').value='';
   if($('netError').textContent&&!$('netFields').contains($('netError')))clearError();
  }
  const preview=$('netPlan');
  preview.hidden=false;
  if(r.id){
   if(n?.pending?.id===r.id)repaint(preview,comparison(n.pending,n));
   else preview.hidden=true;
  }else{
   const plan=planText(r);
   if(preview.textContent!==plan)preview.textContent=plan;
  }
  $('netKey').disabled=Boolean(warning);
  $('netConflict').hidden=!warning;
  if($('netDiff').textContent!==warning)$('netDiff').textContent=warning;
  $('netRebase').hidden=!rebase;
  $('netCheck').hidden=!warning||rebase;
  $('netCheck').disabled=Boolean(r.busy);
  $('netApply').disabled=Boolean(r.busy||warning||(!r.id&&unchanged(r)));
  $('netCancel').textContent=r.busy||r.uncertain?'Закрыть':'Отмена';
 }
 function clearError(){
  const bad=$('netFields').querySelector('[aria-invalid]');
  if(bad){
   bad.removeAttribute('aria-invalid');
   bad.removeAttribute('aria-describedby');
  }
  $('netError').textContent='';
  $('netForm').insertBefore($('netError'),$('netForm').querySelector('.actions'));
 }
 function invalid(id,message){
  const field=$(id);
  field.setAttribute('aria-invalid','true');
  field.setAttribute('aria-describedby','netError');
  $('netError').textContent=message;
  field.after($('netError'));
  field.focus();
  return false;
 }
 const fieldErrors={
  address:['netIP','Проверьте адрес узла, префикс и совпадения с другими интерфейсами.'],
  gateway:['netGateway','Укажите адрес другого узла в этой же подсети.'],
  route:['netRoute','Проверьте адрес сети, префикс и шлюз маршрута.'],
  role:['netRole','Выберите назначение сети.'],
  mtu:['netMtu','Допустимы целые значения MTU · 1280–9216 байт.'],
  vlan:['netVlan','Укажите свободный ID VLAN в диапазоне 1–4094.'],
  name:['netName','Укажите свободное имя bond с одной, двумя или тремя цифрами.'],
  second:['netSecond','Выберите другой порт для bond.']
 };
 function ipNumber(value){
  const parts=value.split('.');
  if(parts.length!==4||!parts.every(v=>/^(0|[1-9]\d{0,2})$/.test(v)&&Number(v)<=255))return null;
  return parts.reduce((sum,v)=>sum*256+Number(v),0);
 }
 const dotted=ip=>[24,16,8,0].map(n=>(ip>>>n)&255).join('.');
 function subnet(text){
  const [addr,prefix,...tail]=text.split('/'),host=ipNumber(addr);
  if(tail.length||host===null||!/^([1-9]|[12]\d|3[0-2])$/.test(prefix))return null;
  const size=2**(32-Number(prefix)),first=host-host%size;
  const last=first+size-1;
  return {host,first,last,name:dotted(first)+'/'+prefix,reserved:v=>size>2&&(v===first||v===last)};
 }
 function checkHop(value,net,id){
  const ip=ipNumber(value);
  if(ip===null)return invalid(id,'Укажите IPv4 шлюза без префикса.');
  if(ip<net.first||ip>net.last)return invalid(id,'Шлюз должен входить в '+net.name+'.');
  if(ip===net.host)return invalid(id,'Шлюз совпадает с адресом интерфейса.');
  if(net.reserved(ip))return invalid(id,'Используйте адрес узла, а не адрес сети или широковещательный адрес.');
  return true;
 }
 function validate(r){
  const integer=(id,min,max)=>/^\d+$/.test(val(id))&&Number(val(id))>=min&&Number(val(id))<=max;
  if(!r.id){
   if(r.kind==='bond'&&val('netDevice')===val('netSecond'))return invalid(...fieldErrors.second);
   if(r.kind==='bond'&&!/^bond[0-9]{1,3}$/.test(val('netName')))return invalid(...fieldErrors.name);
   if(r.kind==='vlan'&&!integer('netVlan',1,4094))return invalid(...fieldErrors.vlan);
   if(!integer('netMtu',1280,9216))return invalid(...fieldErrors.mtu);
   if(onlyMtu(r))return $('netKey').reportValidity();
   const {role,address,gateway,route}=values();
   if(!role)return invalid(...fieldErrors.role);
   if(!$('netIP').disabled){
    const net=subnet(address);
    if(!net)return invalid('netIP','Введите IPv4 с префиксом 1–32. Каждое число адреса должно быть от 0 до 255.');
    if(net.reserved(net.host))return invalid('netIP',net.host===net.first?
     'Это адрес сети. Укажите адрес узла.':'Это широковещательный адрес. Укажите адрес узла.');
    if(r.links.some(l=>(r.kind!=='edit'||l.name!==r.name)&&l.addresses.some(a=>a.split('/')[0]===address.split('/')[0])))
     return invalid('netIP','Этот IPv4 уже используется другим интерфейсом.');
    if(gateway&&!checkHop(gateway,net,'netGateway'))return false;
    if(route){
     const parts=route.split(/\s+/),dst=subnet(parts[0]);
     if(parts.length!==2||!dst)return invalid('netRoute','Укажите сеть с префиксом и IPv4 шлюза через пробел.');
     if(dst.first!==dst.host)return invalid('netRoute','Для этого префикса адрес сети — '+dst.name+'.');
     if(!checkHop(parts[1],net,'netRoute'))return false;
    }
   }
  }
  return $('netForm').reportValidity();
 }
 async function submit(e){
  e.preventDefault();
  checkDraft();
  if(!request||$('netApply').disabled)return;
  const r=request,current=seq;
  clearError();
  if(!validate(r)){$('netKey').value='';return}
  r.busy=true;
  checkDraft();
  try{
   const call=post('network',JSON.stringify({...payload(r),password:$('netKey').value}));
   $('netKey').value='';
   const response=await call;
   if(current!==seq)return;
   if(response.status===401){showAuth();return}
   if(!response.ok){
    const errors={400:'Проверьте адрес сети, шлюз и ограничения профиля. Перечитайте данные перед повтором.',
     403:'Проверьте отдельный пароль управления сетью и права службы.',409:'Состояние изменилось. Сверьте настройки сети.',429:'Повторите через минуту.'};
    const detail=response.status===400?await response.json().catch(()=>null):null;
    if(request===r){
     const field=Object.hasOwn(fieldErrors,detail?.field)?fieldErrors[detail.field]:null;
     if(field&&!r.id&&$(field[0])&&!$(field[0]).disabled)invalid(...field);
     else if(response.status>=500)r.uncertain=true;
     else $('netError').textContent=errors[response.status]||'Ошибка настройки сети.';
     if(response.status===403)$('netKey').focus();
    }
   }else{
    if(request===r)$('netDialog').close();
    $('netStatus').textContent=r.kind==='confirm'?'Настройки сети сохранены.':r.kind==='rollback'?'Запрошено восстановление сети. Проверьте адреса.':'Запрошена временная настройка. Проверьте соединение и статус подтверждения.';
    $('netStatus').hidden=false;
   }
   await update(true);
   if(!r.id&&state?.network?.pending)$('netStatus').hidden=true;
  }catch{
   if(r===request)r.uncertain=true;
  }finally{
   r.busy=false;
   checkDraft();
  }
 }
 async function verify(){
  const r=request;
  if(!r||r.busy)return;
  r.busy=true;
  checkDraft();
  await update(true);
  r.busy=false;
  if(request!==r)return;
  if(r.uncertain&&!isStale()){
   $('netDialog').close();
   $('netStatus').hidden=false;
   $('netStatus').textContent=state.network.pending?'Есть ожидающее изменение. Сверьте интерфейс и адреса.':
    'Подтверждения не ожидается. Проверьте фактические адреса и маршруты перед новой командой.';
  }
  checkDraft();
 }
 function clear(){
  clearError();
  $('netDialog').close();request=null;tab='ether';previous='';waiting=null;
  $('netKey').value='';$('netFields').replaceChildren();
  $('netPanel').replaceChildren();$('netSummary').replaceChildren();$('netStatus').hidden=true;
 }
 function init(){
  $('netTabs').innerHTML=Object.entries(tabs).map(([k,v])=>button(k,v)).join('');
  $('network').onclick=e=>{
   const b=e.target.closest('button');
   if(!b||!state)return;
   if(b.dataset.netTab){tab=b.dataset.netTab;render(state)}
   if(b.dataset.netAction)open(b.dataset.netAction,b.dataset.name);
  };
  $('netCancel').onclick=()=>$('netDialog').close();
  $('netDialog').onclose=()=>{
   if($('netDialog').open)return;
   clearError();$('netKey').value='';$('netPlan').replaceChildren();request=null;
  };
  $('netForm').noValidate=true;
  $('netForm').onsubmit=submit;
  $('netFields').oninput=()=>{clearError();checkDraft()};
  $('netFields').onchange=checkDraft;
  $('netCheck').onclick=verify;
  $('netRebase').onclick=()=>{
   checkDraft();
   if($('netRebase').hidden)return;
   const mtu=val('netMtu');
   start('edit',request.name);
   $('netMtu').value=mtu;
   checkDraft();
   $('netMtu').focus();
  };
  setInterval(countdown,1000);
 }
 return {init,render,clear,signalCount,checkDraft};
})();
