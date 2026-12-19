'use strict';
const perfUI=(()=>{
 const reasons={
  sim:'Симуляция. Для измерения I/O нужен Linux LIO.',
  unmapped:'Нет экспортированных LUN.',
  warming:'Сбор данных. Скорость появится после второго замера.',
  unavailable:'Счётчики недоступны или получены не для всех LUN.',
  reset:'Счётчики сброшены. Ожидание следующего замера.'
 };
 const faults={invalid_crc_count:'CRC',link_failure_count:'Отказы линии',loss_of_signal_count:'Потери сигнала',
  loss_of_sync_count:'Потери синхронизации',invalid_tx_word_count:'Ошибки слов',error_frames:'Ошибочные кадры',dumped_frames:'Отброшенные кадры'};
 const describe=counts=>Object.entries(counts).map(([k,v])=>' · '+esc(faults[k]||k)+' +'+fmt(v)).join('');
 const number=x=>Number.isFinite(x)?fmt(x):'—';
 const triplet=(total,read,write)=>[[total,'Всего'],[read,'Чтение'],[write,'Запись']];
 let scope='array',options='';
 function query(){return page==='performance'?'?performance='+scope:''}
 function summary(s){
  const a=s.performance?.array;
  if(!a)return '';
  const text=reasons[a.status]||`${number(a.mib_s)} МиБ/с · ${number(a.scsi_ops_s)} команд/с`;
  return `<button class="perfSummary" data-page="performance">${icon('performance')}<strong>Производительность</strong>
   <span>${text}</span>${icon('arrow')}</button>`;
 }
 function plot(title,unit,fields,row,points,end){
  const samples=points.filter(p=>p.at>=end-360&&p.at<=end);
  const x=t=>600-(end-t)*600/360;
  const max=Math.max(.01,...samples.flatMap(p=>fields.map(([k])=>p[k]||0)));
  const top=max<=.01?1:Number(max.toPrecision(3));
  const legend=fields.map(([k,label],i)=>`<span class="legend line${i%6}">${label} <b>${number(row[k])}</b></span>`).join('');
  let lines='',targets='';
  fields.forEach(([key,label],i)=>{
   let path='',prev=null;
   for(const p of samples){
    if(!Number.isFinite(p[key])){prev=null;continue}
    const connect=prev!==null&&p.at>prev&&p.at-prev<=15;
    path+=(connect?'L':'M')+x(p.at).toFixed(2)+' '+(120-118*p[key]/top).toFixed(2)+(connect?'':'h.01');
    prev=p.at;
   }
   if(path)lines+=`<path class="trace line${i%6}" d="${path}" vector-effect="non-scaling-stroke"/>`;
  });
  for(const p of samples){
   const info=fields.map(([k,label])=>label+' '+number(p[k])).join(' · ');
   targets+=`<rect x="${x(p.at)-3}" width="6" height="120" fill="transparent" stroke="none"><title>${time(p.at)} · ${info} ${unit}</title></rect>`;
  }
  const graph=lines?`<div class="graph">
   <span>${number(top)}</span><span>${number(top/2)}</span><span>0</span>
   <svg class="plot" viewBox="0 0 600 120" preserveAspectRatio="none" role="img" aria-label="${title}, ${unit}">
    <path d="M0 0H600M0 60H600M0 120H600" stroke="#dfe8ec" stroke-dasharray="4 4"/>
    ${lines}${targets}
   </svg></div><div class="axis"><span>−6 мин</span><span>−4 мин</span><span>−2 мин</span><span>${time(end)}</span></div>`:
    empty((paused&&!points.length?'Для загрузки истории снимите паузу.':reasons[row.status])||'Нет измерений за этот период.');
  return `<section>${heading(title,`<small>${unit}</small>`)}<div class="perfLegend">${legend}</div><div class="chart">${graph}</div></section>`;
 }
 function increment(e){
  return e?.delta>0?tag('+'+fmt(e.delta),'bad'):number(e?.delta);
 }
 function errors(row){
  const rows=Object.entries(faults).map(([k,label])=>{
   const e=row.errors?.[k];
   return `<tr><td>${label}</td><td>${number(e?.total)}</td><td>${increment(e)}</td></tr>`;
  }).join('');
  return `<section class="perfErrors">${heading('Ошибки FC')}${table(['Счётчик HBA','Всего','За интервал'],rows)}</section>`;
 }
 function compare(s,row){
  const list=s.ports.filter(p=>p.protocol==='FC');
  if(!list.length||s.mode==='sim')return '';
  const lun=scope.startsWith('lun:');
  const heads=['WWPN target','Линия','SCSI, команд/с','Чтение, МиБ/с','Запись, МиБ/с','RX / TX, кадр/с','Δ CRC','Δ отказов'];
  const body=list.map(p=>{
   const key='fc:'+p.address, h=s.performance[key]||{}, r=lun?row.fc?.[p.address]:h;
   return `<tr class="${key===scope?'perfSelected':''}"><td><button data-scope="${esc(key)}">${esc(p.address)}</button></td>
    <td>${portTag(p)} ${esc(p.speed||'')}</td><td>${number(r?.scsi_ops_s)}</td>
    <td>${number(r?.read_mib_s)}</td><td>${number(r?.write_mib_s)}</td><td>${number(h.rx_fps)} / ${number(h.tx_fps)}</td>
    <td>${increment(h.errors?.invalid_crc_count)}</td><td>${increment(h.errors?.link_failure_count)}</td></tr>`;
  }).join('');
  return `<section>${heading('Порты Fibre Channel',tag(lun?'I/O выбранного LUN':'I/O всех LUN','neutral'))}
    ${table(heads,body)}<p class="netHint">Выберите WWPN для графиков порта. Кадры и ошибки относятся ко всему порту HBA. Δ показывает прирост за интервал. Прочерк означает, что измерения нет.</p></section>`;
 }
 function render(s){
  if(!s.performance){$('perfInfo').textContent='Обновите службу мониторинга.';return}
  const choices=[['array','Массив · все LUN'],['disk','Устройство пула · '+(s.performance.disk.name||'Linux')]];
  if(s.mode!=='sim'){
   if(s.performance.fc)choices.push(['fc','Fibre Channel · все порты']);
   for(const p of s.ports)if(p.protocol==='FC')choices.push(['fc:'+p.address,'FC · '+p.address]);
   for(const v of s.volumes)choices.push(['lun:'+v.wwn,`LUN ${v.slot} · ${v.name}`]);
  }
  const markup=choices.map(([id,label])=>`<option value="${esc(id)}">${esc(label)}</option>`).join('');
  if(markup!==options){$('perfScope').innerHTML=markup;options=markup}
  if(!s.performance[scope])scope='array';
  $('perfScope').value=scope;
  const row=s.performance[scope],disk=scope==='disk',fc=scope.startsWith('fc:');
  const points=s.trend?.scope===scope?s.trend.points:[];
  const note=disk?'Вся нагрузка устройства с файлами пула, включая другие процессы. Задержка учитывает очередь Linux.':
   'LIO учитывает все команды SCSI, включая служебные. Объём округляется вниз до целых МиБ. Чтение и запись указаны со стороны хоста.';
  $('perfInfo').textContent=[reasons[row.status],s.mode==='sim'?'':note].filter(Boolean).join(' ');
  const chart=(title,unit,fields)=>plot(title,unit,fields,row,points,s.at);
  let charts=chart('Пропускная способность','МиБ/с',triplet('mib_s','read_mib_s','write_mib_s'));
  if(disk){
   charts+=chart('IOPS','операций/с',triplet('iops','read_iops','write_iops'));
   charts+=chart('Задержка I/O','мс',triplet('await_ms','read_await_ms','write_await_ms'));
   charts+=chart('Размер I/O','КиБ',[['io_kib','Средний']]);
   charts+=chart('Очередь I/O','запросов',[['queue_depth','В среднем'],['in_flight','В работе']]);
   charts+=chart('Занятость устройства','%',[['util_pct','Занято']]);
  }else{
   charts+=chart('IOPS · SCSI','команд/с',[['scsi_ops_s','Всего']]);
   if(scope==='fc'){
    const fields=Object.keys(row.ports).map(port=>[port,esc(port)]);
    for(const [key,title,unit] of [['mib_s','Трафик по WWPN','МиБ/с'],['scsi_ops_s','Команды по WWPN','команд/с']]){
     const split=p=>Object.fromEntries(fields.map(([id])=>[id,p.ports[id]?.[key]]));
     charts+=plot(title,unit,fields,split(row),points.map(p=>({at:p.at,...split(p)})),s.at);
    }
   }
   if(fc)charts+=plot('Кадры FC','кадр/с',[['rx_fps','RX'],['tx_fps','TX']],
    {...row,status:row.errors?'':'unavailable'},points,s.at)+errors(row);
  }
  $('perfCharts').innerHTML=charts;
  const old=$('perfPorts').querySelector('.table')?.scrollLeft||0;
  $('perfPorts').innerHTML=compare(s,row);
  if(old)$('perfPorts').querySelector('.table')?.scrollTo(old,0);
 }
 function select(key){
  scope=key;render(state);
  if(!paused)update();
 }
 function init(){
  $('perfScope').onchange=e=>select(e.target.value);
  $('perfPorts').onclick=e=>{
   const button=e.target.closest('[data-scope]');
   if(button){select(button.dataset.scope);$('perfScope').focus()}
  };
 }
 function clear(){
  scope='array';options='';
  for(const id of ['perfInfo','perfCharts','perfScope','perfPorts'])$(id).replaceChildren();
 }
 return {render,summary,init,query,clear,describe};
})();
