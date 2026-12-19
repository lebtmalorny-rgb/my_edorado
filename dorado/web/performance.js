'use strict';
const perfUI=(()=>{
 const reasons={
  sim:'Симуляция. Для измерения скорости и IOPS нужен Linux LIO.',
  unmapped:'Нет экспортированных LUN.',
  warming:'Сбор данных. Скорость появится после второго замера.',
  unavailable:'Счётчики недоступны или получены не для всех LUN.',
  reset:'Счётчики сброшены. Ожидание следующего замера.'
 };
 const faults={invalid_crc_count:'CRC',link_failure_count:'Отказы линии',loss_of_signal_count:'Потери сигнала',
  loss_of_sync_count:'Потери синхронизации',invalid_tx_word_count:'Ошибки слов',error_frames:'Ошибочные кадры',dumped_frames:'Отброшенные кадры'};
 const describe=counts=>Object.entries(counts).map(([k,v])=>' · '+esc(faults[k]||k)+' +'+fmt(v)).join('');
 const valueText=x=>!Number.isFinite(x)?'—':x>0&&x<.01?'<0,01':fmt(x);
 const number=x=>esc(valueText(x));
 const triplet=(total,read,write,label='Всего')=>[[total,label],[read,'Чтение'],[write,'Запись']];
 const line=(key,index)=>key.startsWith('read_')?1:key.startsWith('write_')?2:index%6;
 const lastPoll=at=>'Последний опрос · '+time(at)+' '+zone(at);
 let scope='array',options='',selectedAt=null,zoomUtil=false;
 const mainScope=s=>poolId?'pool:'+poolId:s?.performance?.array.status==='unmapped'&&!(s.pools?.length>1)?'disk':'array';
 function query(s){
  if(page==='dashboard')return '?performance='+mainScope(s);
  return page==='performance'?'?performance='+scope:'';
 }
 function faultsFor(s,p){
  const errors=s.performance?.['fc:'+p.address]?.errors||{};
  return describe(Object.fromEntries(Object.entries(errors).filter(([,e])=>e.delta>0).map(([k,e])=>[k,e.delta])));
 }
 function summary(s){
  const key=mainScope(s),disk=key==='disk',row=s.performance?.[key];
  if(!row)return heading('Нагрузка')+empty('Обновите службу мониторинга.');
  const source=disk?'Диск пула · '+esc(row.name||'Linux'):poolId?'Нагрузка пула':'Нагрузка массива';
  const detail=`<button class="more" data-scope="${key}">Графики ${icon('arrow')}</button>`;
  const head=heading(source,detail);
  const points=s.trend?.scope===key?s.trend.points:[];
  if(row.status==='sim')return head+empty(reasons.sim);
  const metric=(label,k)=>`<div><span class="legend line${line(k,0)}"><span>${label} <span class="unit">МиБ/с</span></span></span><b>${number(row[k])}</b></div>`;
  const fields=[['read_mib_s','Чтение'],['write_mib_s','Запись']];
  const graph=disk&&row.status==='unavailable'?empty('Статистика диска недоступна.'):
   plot('Чтение и запись','МиБ/с',fields,row,points,s.at);
  const info=disk?'Нет экспортированных LUN. Учтены все процессы на диске.':poolId?'LIO · экспортированные LUN пула':'LIO · все экспортированные LUN';
  return head+`<div class="rates">${metric('Чтение,','read_mib_s')}${metric('Запись,','write_mib_s')}
   <div><small>${disk?'IOPS':'Команд <span class="unit">SCSI/с</span>'}</small><b>${number(row[disk?'iops':'scsi_ops_s'])}</b></div></div>
   <div class="chart">${graph}</div><div class="footline">${info}<span>6 мин</span></div>`;
 }
 function missing(sample,key){
  if(sample?.status==='unavailable')return 'нет данных счётчика';
  if(sample?.status==='reset')return 'сброс счётчика';
  if(sample?.status==='warming')return 'сбор данных';
  if((key==='await_ms'||key==='io_kib')&&sample?.iops===0)return 'нет операций';
  if(key==='read_await_ms'&&sample?.read_iops===0)return 'нет чтения';
  if(key==='write_await_ms'&&sample?.write_iops===0)return 'нет записи';
  return 'нет замера';
 }
 function emptyReason(row,samples,key){
  if(!samples.length)return reasons[row.status]||(paused?'Для загрузки истории снимите паузу.':'Ожидание истории…');
  if(row.status==='unavailable')return 'Нет данных счётчика.';
  if(reasons[row.status])return reasons[row.status];
  if(key==='await_ms'||key==='io_kib'){
   const idle=samples.filter(p=>missing(p,key)==='нет операций').length;
   if(idle===samples.length)return 'Нет завершённых операций.';
   if(idle)return 'Нет завершённых операций в доступных замерах. Есть пропуски данных.';
  }
  return 'Нет измерений за этот период.';
 }
 function plot(title,unit,fields,row,points,end,series=null){
  const compact=!series;
  const samples=points.filter(p=>p.at>=end-360&&p.at<=end);
  const x=t=>600-(end-t)*600/360;
  const key=fields[0][0],util=key==='util_pct';
  const peak=Math.max(0,...samples.flatMap(p=>fields.map(([k])=>p[k]||0)));
  const max=Math.max(.01,peak);
  const precision=10**(2-Math.floor(Math.log10(max)));
  const auto=max<=.01?1:Math.ceil(max*precision)/precision;
  const top=util&&!zoomUtil?100:auto;
  const legend=fields.map(([k,label],i)=>`<span class="legend line${line(k,i)}">${esc(label)} <b>${number(row[k])}</b></span>`).join('');
  let lines='',targets='';
  fields.forEach(([key,label],i)=>{
   let path='',prev=null;
   for(const p of samples){
    if(!Number.isFinite(p[key])){prev=null;continue}
    const connect=prev!==null&&p.at>prev&&p.at-prev<=15;
    path+=(connect?'L':'M')+x(p.at).toFixed(2)+' '+(120-118*p[key]/top).toFixed(2)+(connect?'':'h.01');
    prev=p.at;
   }
   if(path)lines+=`<path class="trace line${line(key,i)}" d="${path}" vector-effect="non-scaling-stroke"/>`;
  });
  for(const p of samples){
   const info=fields.map(([k,label])=>esc(label)+' '+(Number.isFinite(p[k])?number(p[k]):missing(p,k))).join(' · ');
   targets+=`<rect x="${x(p.at)-3}" width="6" height="120" fill="transparent" stroke="none"><title>${time(p.at)} · ${info} ${unit}</title></rect>`;
  }
  const graph=lines?`<div class="graph">
   <span>${number(top)}</span><span>${number(top/2)}</span><span>0</span>
   <svg class="plot" viewBox="0 0 600 120" preserveAspectRatio="none" role="img" aria-label="${title}, ${unit}">
    <path d="M0 0H600M0 60H600M0 120H600" stroke="#dfe8ec" stroke-dasharray="4 4"/>
    ${lines}${targets}${compact?'':'<line class="cursor" y1="0" y2="120" vector-effect="non-scaling-stroke"/>'}
   </svg></div><div class="axis"><span>${time(end-360)}</span><span>${time(end-180)}</span><span>${time(end)}</span></div>`:
    empty(emptyReason(row,samples,key));
  if(compact)return graph;
  series.push({title,unit,fields,samples,hasLine:Boolean(lines)});
  const scale=util&&lines?`<div class="utilTools">
   <span>Пик ${number(peak)} % · шкала 0–${number(top)} %</span>
   <button type="button" class="netAction" id="utilScale" data-action="scale" aria-pressed="${zoomUtil}"
    ${!zoomUtil&&(!peak||auto>=100)?'disabled':''}>${zoomUtil?'Вернуть 0–100 %':peak&&auto<100?'Увеличить до '+number(auto)+' %':'Весь диапазон'}</button></div>`:'';
  return `<section class="metricChart">${heading(title,`<small>${unit}</small>`)}<div class="perfLegend"${lines?'':' hidden'}>${legend}</div><div class="chart">${graph}</div>${scale}</section>`;
 }
 function increment(e){
  return e?.delta>0?tag('+'+fmt(e.delta),'bad'):number(e?.delta);
 }
 function errors(row,at){
  const rows=Object.entries(faults).map(([k,label])=>{
   const e=row.errors?.[k];
   return `<tr><td>${label}</td><td>${number(e?.total)}</td><td>${increment(e)}</td></tr>`;
  }).join('');
  return `<section class="perfErrors">${heading('Ошибки FC','<small>'+lastPoll(at)+'</small>')}${table(['Счётчик HBA','Всего','Δ за последний интервал'],rows)}</section>`;
 }
 function compare(s,row){
  const list=s.ports.filter(p=>p.protocol==='FC');
  if(!list.length||s.mode==='sim')return '';
  const lun=scope.startsWith('lun:'),pool=scope.startsWith('pool:');
  const heads=['WWPN target','Линия','SCSI, команд/с','Чтение, МиБ/с','Запись, МиБ/с','RX / TX, кадр/с','Δ CRC','Δ отказов'];
  const body=list.map(p=>{
   const key='fc:'+p.address, h=s.performance[key]||{}, r=lun||pool?row.fc?.[p.address]:h;
   return `<tr class="${key===scope?'perfSelected':''}"><td><button data-scope="${esc(key)}" ${key===scope?'aria-current="true"':''}>${esc(p.address)}</button></td>
    <td>${portTag(p)} ${esc(p.speed||'')}</td><td>${number(r?.scsi_ops_s)}</td>
    <td>${number(r?.read_mib_s)}</td><td>${number(r?.write_mib_s)}</td><td>${number(h.rx_fps)} / ${number(h.tx_fps)}</td>
    <td>${increment(h.errors?.invalid_crc_count)}</td><td>${increment(h.errors?.link_failure_count)}</td></tr>`;
  }).join('');
  return `<section>${heading('Порты Fibre Channel',tag(lun?'I/O выбранного LUN':pool?'I/O выбранного пула':'I/O всех LUN','neutral'))}
    <p class="portPoll">${lastPoll(s.at)}</p>${table(heads,body)}<p class="netHint">Выберите WWPN для графиков порта. Кадры и ошибки относятся ко всему порту HBA. Δ — прирост за последний интервал. Прочерк означает, что измерения нет.</p></section>`;
 }
 function showPoint(s,points,series){
  const slider=$('perfPoint');
  const index=selectedAt===null?points.length-1:points.findIndex(p=>p.at===selectedAt);
  slider.max=points.length-1;
  slider.value=index<0?points.length-1:index;
  const point=points[index];
  const info=[];
  const graphs=$('perfCharts').querySelectorAll('.metricChart');
  for(const [i,{title,unit,fields,samples}] of series.entries()){
   const legend=graphs[i].querySelectorAll('.perfLegend b');
   const values=fields.map(([key,label],j)=>{
    const sample=samples[index],value=sample?.[key];
    const text=Number.isFinite(value)?valueText(value):missing(sample,key);
    legend[j].textContent=point?text:'—';
    return label+' — '+text;
   });
   const cursor=graphs[i].querySelector('.cursor');
   if(cursor){
    cursor.setAttribute('visibility',point?'visible':'hidden');
    if(point){
     const x=600-(s.at-point.at)*600/360;
     cursor.setAttribute('x1',x);cursor.setAttribute('x2',x);
    }
   }
   if(point)info.push([title+', '+unit,values.join(' · ')]);
  }
  const stamp=point?(selectedAt===null?'Последний замер':'Выбран замер')+' · '+time(point.at)+' '+zone(point.at):
   'Замер '+time(selectedAt)+' вышел за пределы истории. Выберите другую точку.';
  $('pointTime').textContent=stamp;
  $('latestPoint').hidden=selectedAt===null;
  slider.setAttribute('aria-valuetext',[stamp,...info.map(row=>row.join(' · '))].join(' / '));
  $('pointDetails').hidden=!point;
  repaint($('pointValues'),dl(info));
 }
 function emptyArray(s,pools){
  const selected=scope.startsWith('pool:')?scope.slice(5):null;
  const targets=pools.length>1?pools.filter(p=>!selected||p.id===selected).map(p=>['disk:'+p.id,p.name]):[['disk','']];
  const available=targets.filter(([key])=>s.performance[key]&&s.performance[key].status!=='unavailable');
  const buttons=available.map(([key,name])=>`<button type="button" data-scope="${esc(key)}" class="netAction">Показать диск пула${name?' · '+esc(name):''}</button>`);
  $('perfInfo').textContent='Нет экспортированных LUN.';
  $('perfEmpty').hidden=false;
  repaint($('perfEmpty'),`<section class="emptyDisk"><p>${buttons.length?'На диске пула видна нагрузка всех процессов, включая ОС.':'Статистика устройства пула недоступна.'}</p>${buttons.join('')}</section>`);
 }
 function render(s){
  $('perfEmpty').hidden=true;
  if(!s.performance){
   $('pointTools').hidden=true;
   $('perfCharts').replaceChildren();$('perfPorts').replaceChildren();
   $('perfInfo').textContent='Обновите службу мониторинга.';return;
  }
  const choices=[['array','Массив · все LUN']];
  const pools=s.pools||[];
  for(const p of pools)choices.push(['pool:'+p.id,'Пул · '+p.name+' · ID '+p.id]);
  if(pools.length>1||scope.startsWith('disk:')){
   for(const p of pools){
    const key='disk:'+p.id;
    choices.push([key,`Диск · ${p.name} · ${s.performance[key]?.name||'Linux'}`]);
   }
  }
  if(pools.length<2||scope==='disk'){
   const label=pools.length>1?pools[0].name:'Устройство пула';
   choices.push(['disk',label+' · '+(s.performance.disk.name||'Linux')]);
  }
  if(s.mode!=='sim'){
   if(s.performance.fc)choices.push(['fc','Fibre Channel · все порты']);
   for(const p of s.ports)if(p.protocol==='FC')choices.push(['fc:'+p.address,'FC · '+p.address]);
   for(const v of s.volumes)choices.push(['lun:'+v.wwn,`LUN ${v.slot} · ${v.name}`+(pools.length>1?' · '+v.pool_name:'')]);
  }
  $('perfWindow').textContent=time(s.at-360)+' – '+time(s.at)+' '+zone(s.at)+' · 6 мин';
  if(!s.performance[scope])choices.push([scope,'Недоступен · '+scope]);
  const markup=choices.map(([id,label])=>`<option value="${esc(id)}">${esc(label)}</option>`).join('');
  if(markup!==options){$('perfScope').innerHTML=markup;options=markup}
  $('perfScope').value=scope;
  if(!s.performance[scope]){
   $('pointTools').hidden=true;
   $('perfInfo').textContent='Объект недоступен. Проверьте подключение или выберите другой объект.';
   $('perfCharts').replaceChildren();$('perfPorts').replaceChildren();
   return;
  }
  const row=s.performance[scope],disk=scope==='disk'||scope.startsWith('disk:'),fc=scope.startsWith('fc:');
  const points=s.trend?.scope===scope?s.trend.points.filter(p=>p.at>=s.at-360&&p.at<=s.at):[];
  const note=disk?'Вся нагрузка устройства с файлами пула, включая другие процессы. Задержка учитывает очередь Linux.':
   'LIO учитывает все команды SCSI, включая служебные. Объём округляется вниз до целых МиБ. Чтение и запись указаны со стороны хоста.';
  const reason=disk&&row.status==='unavailable'?'Нет доступа к статистике устройства.':reasons[row.status];
  const diskPool=disk&&pools.find(p=>p.id===(scope.split(':')[1]||'0'));
  const shared=diskPool?.shared_with?.length?'Общая файловая система с пулами '+pools.filter(p=>diskPool.shared_with.includes(p.id)).map(p=>p.name).join(', ')+'.':'';
  $('perfInfo').textContent=[reason,shared,s.mode==='sim'?'':note].filter(Boolean).join(' ');

  const showEmpty=row.status==='unmapped'&&(scope==='array'||scope.startsWith('pool:'))&&
   !points.some(p=>Number.isFinite(p.mib_s)||Number.isFinite(p.scsi_ops_s));
  if(showEmpty){
   emptyArray(s,pools);
   $('perfCharts').replaceChildren();
   $('pointTools').hidden=true;
   repaint($('perfPorts'),compare(s,row));
   return;
  }
  const series=[];
  const chart=(title,unit,fields,current=row,samples=points)=>plot(title,unit,fields,current,samples,s.at,series);
  let charts=chart('Пропускная способность','МиБ/с',triplet('mib_s','read_mib_s','write_mib_s'));
  if(disk){
   charts+=chart('IOPS','операций/с',triplet('iops','read_iops','write_iops'));
   charts+=chart('Средняя задержка I/O','мс',triplet('await_ms','read_await_ms','write_await_ms','Все операции'));
   charts+=chart('Размер I/O','КиБ',[['io_kib','Средний']]);
   charts+=chart('Очередь I/O','запросов',[['queue_depth','В среднем'],['in_flight','В работе']]);
   charts+=chart('Занятость устройства','%',[['util_pct','Занято']]);
  }else{
   charts+=chart('Команды SCSI','команд/с',[['scsi_ops_s','Всего']]);
   const splitBy=scope==='fc'?'ports':scope.startsWith('pool:')?'fc':null;
   if(splitBy&&Object.keys(row[splitBy]||{}).length){
    const fields=Object.keys(row[splitBy]).map(port=>[port,port]);
    for(const [key,title,unit] of [['mib_s','Трафик по WWPN','МиБ/с'],['scsi_ops_s','Команды по WWPN','команд/с']]){
     const split=p=>Object.fromEntries(fields.map(([id])=>[id,p[splitBy]?.[id]?.[key]]));
     charts+=chart(title,unit,fields,split(row),points.map(p=>({at:p.at,...split(p)})));
    }
   }
   if(fc)charts+=chart('Кадры FC','кадр/с',[['rx_fps','RX'],['tx_fps','TX']],
    {...row,status:row.errors?'':'unavailable'})+errors(row,s.at);
  }
  repaint($('perfCharts'),charts);
  const hasGraph=series.some(item=>item.hasLine);
  $('pointTools').hidden=!hasGraph&&!fc;
  $('pointPick').hidden=$('pointDetails').hidden=!hasGraph;
  $('portEvents').hidden=!fc;
  $('portEvents').onclick=()=>{location.hash='events/fc/'+scope.slice(3)+'/'+(s.at-360)+'/'+s.at};
  if(hasGraph){
   showPoint(s,points,series);
   $('latestPoint').onclick=()=>{
    selectedAt=null;
    showPoint(s,points,series);
    $('perfPoint').focus();
   };
   $('perfPoint').oninput=e=>{
    const index=Number(e.target.value);
    selectedAt=index===points.length-1?null:points[index].at;
    showPoint(s,points,series);
   };
  }
  repaint($('perfPorts'),compare(s,row));
 }
 function select(key){
  if(scope!==key){selectedAt=null;zoomUtil=false}
  scope=/^(array|disk|(?:pool|disk):[0-9]{1,9}|fc|fc:[0-9a-f]{16}|lun:[0-9a-f]{32})$/.test(key)?key:'array';
 }
 function change(key){
  select(key);
  history.replaceState(null,'','#performance/'+scope);
  render(state);
  if(!paused)update();
 }
 function init(){
  $('perfScope').onchange=e=>change(e.target.value);
  $('perfCharts').onclick=e=>{
   if(!e.target.closest('#utilScale'))return;
   zoomUtil=!zoomUtil;
   render(state);
  };
  $('perfEmpty').onclick=$('perfPorts').onclick=e=>{
   const button=e.target.closest('[data-scope]');
   if(button){change(button.dataset.scope);$('perfScope').focus()}
  };
 }
 function clear(){
  scope='array';options='';selectedAt=null;zoomUtil=false;
  $('pointDetails').open=false;
  $('pointTime').textContent='Замер';
  $('latestPoint').onclick=null;
  $('perfEmpty').replaceChildren();
  $('pointTools').hidden=true;
  $('perfPoint').oninput=$('portEvents').onclick=null;
  $('perfPoint').removeAttribute('aria-valuetext');
  $('pointValues').textContent='';
  for(const id of ['perfInfo','perfCharts','perfScope','perfPorts'])$(id).replaceChildren();
 }
 return {render,summary,init,query,clear,describe,number,faultsFor,select};
})();
