'use strict';
const netUI=(()=>{
 const tabs={ether:'Интерфейсы',virtual:'VLAN и bond',routes:'Маршруты',fc:'Fibre Channel',iscsi:'iSCSI',cinder:'Cinder'};
 let tab='ether', previous='', request=null;
 const note=t=>`<p class="netHint">${t}</p>`;
 const chip=(name,value,sub)=>`<div class="netStat"><small>${name}</small><strong>${esc(value)}</strong>${sub}</div>`;
 const action=(kind,label,device='')=>`<button class="netAction" data-net-action="${kind}" data-name="${esc(device)}">${label}</button>`;
 const button=(k,label)=>`<button data-net-tab="${k}">${label}</button>`;
 const ipv4=l=>l.addresses.find(a=>!a.includes(':'))||'';
 const key=(k,s)=>s.network.links.find(x=>x.name===k);
 const fcPorts=s=>Object.entries(s.network.fc);
 const targets=s=>s.ports.filter(x=>x.protocol==='iSCSI');
 function render(s){
  const n=s.network;
  if(!n){$('netPanel').innerHTML=empty('Для просмотра сети обновите приложение и службу наблюдения.');return}
  const active=n.links.filter(d=>d.carrier).length, iscsi=targets(s);
  const limited=s.preview?'Снимок':n.container?'Сеть контейнера':n.editable?'NetworkManager':'Только просмотр';
  $('view').textContent=limited;
  const local=n.listen.startsWith('127.');
  const live=iscsi.filter(p=>p.sessions!==null).flatMap(p=>p.sessions);
  const sim=s.mode==='sim';
  const summary=`<section class="netStats">
   ${chip('REST · управление',n.listen+':'+n.port,tag(local?'Только локально':n.listen==='0.0.0.0'?'Все адреса':'Привязка к IP',local?'neutral':'sim'))}
   ${chip('Сетевые интерфейсы',active+' из '+n.links.length,'с сигналом')}
   ${chip('Fibre Channel',fcPorts(s).length,'портов Linux')}
   ${chip('Сеансы iSCSI',sim||!iscsi.length||iscsi.some(p=>p.sessions===null)?'—':live.length,sim?'Симуляция':!iscsi.length?'Нет порталов':iscsi.some(p=>p.sessions===null)?'Неполные данные':'по ACL в LIO')}
  </section>`;
  const can=n.editable&&!s.preview&&!s.occupied&&!n.pending&&s.up;
  const warning=n.pending?`<div class="netPending"><div><strong>${esc(n.pending.device)} · Изменение ожидает подтверждения</strong>
    <p>Проверьте связь с узлами. Автооткат в ${time(n.pending.until)} по часам браузера.</p></div>
    <div>${action('rollback','Вернуть настройки')}${action('confirm','Подтвердить')}</div></div>`:'';
  const panel=tab==='ether'||tab==='virtual'?interfaces(s,can):tab==='routes'?routing(n):
         tab==='fc'?fibre(s):tab==='iscsi'?storage(s):cinder(s);
  const current=summary+warning+panel;
  if(previous!==current){
   repaint($('netSummary'),summary+warning);
   repaint($('netPanel'),panel);
   previous=current;
  }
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
  const tools=can&&names.length?`<div>${action('vlan','+ VLAN')}${names.filter(d=>d.kind==='ether').length>1?action('bond','+ Bond'):''}</div>`:'';
  const description=s.preview?'Это снимок панели. Для изменения настроек войдите на сервер.':
   n.container?'Видна только сеть контейнера. Сетью хоста управляет его операционная система.':
   !n.editable?'Режим просмотра. Для изменений нужна установка на Rocky Linux с NetworkManager и обновлёнными службами.':
   s.occupied?'Изменение сети заблокировано. Настройте её на пустом массиве до подключения хостов и создания томов.':
   !s.up?'Для изменения сети требуется связь с массивом.':
   n.pending?'Сначала подтвердите или отмените предыдущее изменение.':
   'Порты с привязкой к REST или iSCSI защищены от изменения настроек через панель.';
  const editable=d=>can&&!d.master&&!d.roles.length&&!n.links.some(l=>l.parent===d.name)&&['ether','vlan','bond'].includes(d.kind);
  const actions=data.some(editable);
  const body=data.map(d=>{
   const type=d.master?'В составе '+esc(d.master):d.vlan?'VLAN '+esc(d.vlan)+' · '+esc(d.parent):d.bond?'Bond · '+esc(d.bond):esc(d.driver||d.kind);
   const roles=d.roles.map(r=>tag(r,'sim')).join(' ')||'—';
   const edit=editable(d)?action('edit','Настроить',d.name):'';
   return `<tr><td><strong>${esc(d.name)}</strong><small>${type}</small></td>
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
 function form(kind,name){
  const n=state.network;
  const edit=kind==='edit', bond=kind==='bond', vlan=kind==='vlan';
  const d=key(name,state);
  const selectable=n.links.filter(l=>!l.master&&(l.kind==='ether'||(vlan&&l.kind==='bond')));
  const options=selectable.map(l=>`<option value="${esc(l.name)}">${esc(l.name)} · ${esc(l.mac)}</option>`).join('');
  const gw=n.routes.find(r=>r.dev===name&&r.dst==='default')?.gateway||'';
  const initial=edit?ipv4(d):'';
  const select=(id,title,values)=>`<label>${title}<select id="${id}">${values}</select></label>`;
  const input=(id,title,value,attrs)=>`<label>${title}<input id="${id}" value="${esc(value)}" ${attrs}></label>`;
  $('netFields').innerHTML=`<div class="netInputs">
   ${edit?'':select('netDevice',vlan?'Родительский интерфейс':'Первый порт',options)}
   ${vlan?input('netVlan','VLAN ID','', 'type="number" min="1" max="4094" required'):''}
   ${bond?select('netSecond','Второй порт',options)+input('netName','Имя bond','bond0','pattern="bond[0-9]{1,3}" required'):''}
   ${select('netRole','Назначение сети','<option value="iscsi">iSCSI · без шлюза</option><option value="management">Управление</option>')}
   ${select('netMethod','Адрес IPv4','<option value="manual">Вручную</option><option value="auto">DHCP</option>')}
   ${input('netMtu','MTU',edit?d.mtu:1500,'type="number" min="1280" max="9216" required')}
   ${input('netIP','IPv4 и префикс',initial,'placeholder="198.51.100.10/24" maxlength="18" required')}
   ${input('netGateway','Шлюз IPv4',gw,'placeholder="Без шлюза" maxlength="15"')}
   ${input('netRoute','Добавить маршрут через шлюз','','placeholder="203.0.113.0/24 198.51.100.1" maxlength="40"')}
   </div>`;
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
  }
  $('netRole').onchange=sync;
  $('netMethod').onchange=sync;
  sync();
  $('netHelp').textContent=(bond?'Bond active-backup займёт оба порта. ':'')+
   'Убедитесь, что есть доступ к консоли. Профиль IPv4 будет заменён, связь по SSH может прерваться. Подтвердите результат в течение 120 секунд, иначе NetworkManager вернёт прежние настройки. Привязки в config.json сохранятся.';
 }
 function open(kind,name){
  const n=state.network, p=n.pending;
  if(!n.editable||state.preview)return;
  const finish=['confirm','rollback'].includes(kind);
  if(finish?!p:p||state.occupied||!state.up)return;
  const labels={edit:'Настройка '+name,vlan:'Создать VLAN',bond:'Создать bond',confirm:'Сохранить настройки',rollback:'Вернуть настройки'};
  $('netTitle').textContent=labels[kind];
  request={kind,name,links:n.links,id:p?.id};
  $('netError').textContent='';$('netKey').value='';
  $('netApply').textContent=finish?labels[kind]:'Применить на 120 с';
  if(finish){
   $('netFields').replaceChildren();
   $('netHelp').textContent=p.device+' · '+(kind==='confirm'?'Подтверждайте только после проверки связи с узлами.':'NetworkManager восстановит состояние сети до изменения.');
  }else form(kind,name);
  $('netDialog').showModal();
 }
 function payload(r){
  if(r.id)return {action:r.kind,id:r.id};
  const val=id=>$(id).disabled?'':$(id).value.trim();
  const device=r.name||val('netDevice'), source=r.links.find(l=>l.name===device);
  const spec={kind:r.kind,device,uuid:source.uuid,role:val('netRole'),address:val('netIP'),
              gateway:val('netGateway'),mtu:Number(val('netMtu')),route:val('netRoute')};
  if(r.kind==='vlan')spec.vlan=Number(val('netVlan'));
  if(r.kind==='bond')Object.assign(spec,{second:val('netSecond'),name:val('netName')});
  return {action:'apply',spec};
 }
 async function submit(e){
  e.preventDefault();
  if(!request||$('netApply').disabled)return;
  const r=request,current=seq;
  $('netApply').disabled=true;$('netError').textContent='';
  try{
   const call=post('network',JSON.stringify({...payload(r),password:$('netKey').value}));
   $('netKey').value='';
   const response=await call;
   if(current!==seq)return;
   if(response.status===401){showAuth();return}
   if(!response.ok){
    const errors={400:'Проверьте адреса, префикс, MTU, имена портов и привязки. Обновите страницу при изменении профиля.',
     403:'Проверьте отдельный пароль управления сетью и права службы.',409:'Состояние изменилось. Обновите данные массива.',429:'Повторите через минуту.'};
    if(request===r)$('netError').textContent=errors[response.status]||'Ошибка NetworkManager. Проверьте сеть на консоли.';
   }else{
    $('netDialog').close();
    $('netStatus').textContent=r.kind==='confirm'?'Настройки сети сохранены.':r.kind==='rollback'?'Запрошено восстановление сети. Проверьте адреса.':'Запрошена временная настройка. Проверьте соединение и статус подтверждения.';
    $('netStatus').hidden=!r.id;
   }
   await update();
  }catch{
   if(r===request)$('netError').textContent='Связь прервана. Проверьте результат с консоли сервера.';
  }finally{$('netApply').disabled=false}
 }
 function clear(){
  $('netDialog').close();request=null;tab='ether';previous='';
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
  $('netDialog').onclose=()=>{$('netKey').value='';request=null};
  $('netForm').onsubmit=submit;
 }
 return {init,render,clear};
})();
