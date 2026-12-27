"""Local and remote Mac dashboards share one editor. Keep print files on the client."""

import json

STYLE = """
#supply-panel { min-width:0; grid-column:1/-1; margin: 0 0 14px; }
#supply-panel canvas {width:100%;max-width:560px;height:auto;}
#supply-panel:empty { display:none; }
#supply-panel .supply-box { padding:16px; border:1px solid #51515b; border-radius:14px; margin-top:10px; background:#303035; }
#supply-panel h3 { font-size:1rem; margin:0 0 8px; }
#supply-panel p { font-size:.88rem; line-height:1.55; margin:5px 0; overflow-wrap:anywhere; color:#cccbd4; }
#supply-panel .supply-warn { color:#ffd191; }
#supply-panel details { padding:12px 0; border-bottom:1px solid #46464d; }
#supply-panel summary { cursor:pointer; font-weight:600; overflow-wrap:anywhere; line-height:1.65; }
#supply-panel form { display:grid; gap:12px; grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr)); align-items:end; margin-top:10px; }
#supply-panel label { display:grid; gap:6px; font-size:.86rem; color:#cccbd4; min-width:0; }
#supply-panel input,#supply-panel select { min-width:0; width:100%; min-height:40px; box-sizing:border-box; border-radius:8px; border:1px solid #60606a; color:white; background:#242428; padding:8px; }
#supply-panel button { background:#6939ce; color:white; border:0; font-weight:bold; border-radius:9px; padding:10px; min-height:42px; cursor:pointer; }
#supply-panel button:disabled { opacity:.5; }
"""


SCRIPT = r"""
async function slicedWeight(file) {
  // Read only the directory and Metadata/slice_info.config from the selected ZIP.
  const read = async (offset, length) => {
    if (offset < 0 || offset + length > file.size) throw Error();
    return new DataView(await file.slice(offset, offset + length).arrayBuffer());
  };
  const tail = await read(Math.max(0,file.size-65557), Math.min(file.size,65557));
  let i=tail.byteLength-22;
  while (i>=0 && tail.getUint32(i,true)!==0x06054b50) --i;
  if (i<0 || tail.getUint16(i+10,true)>4096 || tail.getUint32(i+12,true)>4194304) throw Error();
  const dir = await read(tail.getUint32(i+16,true),tail.getUint32(i+12,true));
  let info;
  for (let j=0;j<dir.byteLength;) {
    if (dir.getUint32(j,true)!==0x02014b50) throw Error();
    const size=dir.getUint16(j+28,true);
    const name=new TextDecoder().decode(new Uint8Array(dir.buffer,j+46,size));
    if (name==='Metadata/slice_info.config') {
      if (info || dir.getUint32(j+20,true)>1048576 || dir.getUint32(j+24,true)>1048576) throw Error();
      info={offset:dir.getUint32(j+42,true),method:dir.getUint16(j+10,true),length:dir.getUint32(j+20,true)};
    }
    j+=46+size+dir.getUint16(j+30,true)+dir.getUint16(j+32,true);
  }
  if (!info || ![0,8].includes(info.method)) throw Error();
  const header=await read(info.offset,30);
  if (header.getUint32(0,true)!==0x04034b50) throw Error();
  const offset=info.offset+30+header.getUint16(26,true)+header.getUint16(28,true);
  let stream=file.slice(offset,offset+info.length).stream();
  if (info.method===8) stream=stream.pipeThrough(new DecompressionStream('deflate-raw'));
  const reader=stream.getReader(), chunks=[];
  let length=0;
  for (;;) {
    const {value,done}=await reader.read();
    if (done) break;
    if ((length+=value.length)>1048576) {await reader.cancel();throw Error();}
    chunks.push(value);
  }
  const xml=await new Blob(chunks).text();
  if (/<!DOCTYPE|<!ENTITY/i.test(xml)) throw Error();
  const doc=new DOMParser().parseFromString(xml,'application/xml');
  if (doc.querySelector('parsererror') || doc.querySelectorAll('plate').length!==1) throw Error();
  const masses=Array.from(doc.querySelectorAll('plate filament'), f=>f.getAttribute('used_g'));
  if (!masses.length || masses.some(v=>!v || !/^\d+(\.\d+)?$/.test(v))) throw Error();
  const valid=masses.map(Number).filter(v=>v>0);
  if (valid.length!==1 || valid[0]>100000) throw Error();
  return Number(valid[0].toFixed(3));
}

function renderSupplies(root, data, tab, save) {
  root.replaceChildren();
  const add=(parent,tag,text,cls)=>{
    const el=document.createElement(tag);
    if (text!=null) el.textContent=text;
    if (cls) el.className=cls;
    parent.append(el);
    return el;
  };
  const box=(title,hint)=>{
    const b=add(root,'div',null,'supply-box');
    add(b,'h3',title);add(b,'p',hint);return b;
  };
  const row=(container,title,description,warn)=>{
    const entry=add(container,'details');
    add(entry,'summary',title);
    add(entry,'p',description,warn?'supply-warn':'');
    return entry;
  };
  const input=(form,label,type,value='',min=0,max=100000)=>{
    const i=add(add(form,'label',label),'input');
    i.type=type;i.value=value;
    if (type==='number') {i.step='0.001';i.min=min;i.max=max;}
    i.maxLength=120;
    return i;
  };
  const select=(form,label,options,value)=>{
    const el=add(add(form,'label',label),'select');
    for (const [key,name] of options) el.add(new Option(name,key));
    el.value=value??'';
    return el;
  };
  const send=(form,title,get)=>{
    const button=add(form,'button',title);
    const message=add(form.parentElement,'p','');message.setAttribute('role','status');
    form.onsubmit=async event=>{
      event.preventDefault();
      button.disabled=true;
      try {await save(get());}
      catch (err) {message.textContent=err.status===409?'기록이 변경됐거나 이미 사용 중인 위치입니다. 새로고침 후 확인하세요.':'저장 실패 · 날짜, 잔량, 주기나 연결을 확인하세요.';}
      finally {button.disabled=false;}
    };
  };
  const slots=[['','위치 미지정'],['external','외부 스풀']];
  for(let a=1;a<=4;a++) for(let b=1;b<=4;b++) slots.push([a+'.'+b,'AMS '+a+' · 슬롯 '+b]);
  const channel=key=>slots.find(([k])=>k===key)?.[1]||'미확인';
  if (tab==='maintenance') {
    const b=box('부품별 정비 알림','직접 정한 주기입니다. 같은 부품과 작업 종류의 최근 정비를 기준으로 계산합니다. 0을 입력하면 알림이 꺼집니다.');
    if (!data.rules.length) add(b,'p','정비 이력을 먼저 등록하세요.');
    for(const r of data.rules) {
      const entry=row(b,r.part+' · '+r.kind+'　'+r.status,'최근 기록 '+r.basis+' · 사용자 설정',r.due);
      const f=add(entry,'form');
      const every=input(f,'알림 간격','number',r.every);every.step='1';every.required=true;
      const unit=select(f,'기준',[['hours','누적 가동시간 (시간)'],['days','정비일 (일)']],r.unit);
      send(f,'주기 저장',()=>({op:'service',record:r.record,version:r.version,revision:r.revision,every:Number(every.value),unit:unit.value}));
    }
    return;
  }
  for(const sensor of data.boxes||[]) {
    const latest=sensor.history.at(-1);
    const b=box(sensor.name+' · '+sensor.status, sensor.address+' · 경고 기준 '+sensor.ceiling+'% 초과');
    if(sensor.status!=='정상') b.querySelector('h3').className='supply-warn';
    if(latest) {
      add(b,'h2',latest.temp+' °C　'+latest.rh+' %');
      add(b,'p','마지막 수신 '+sensor.received+' KST'+(sensor.expected?' · 다음 예상 '+sensor.expected:'')+
        (latest.rssi==null?'':' · '+latest.rssi+' dBm'));
      const chart=add(b,'canvas');
      chart.width=640;chart.height=168;

      const g=chart.getContext('2d');
      const values=sensor.history;
      const start=values[0].received;
      const span=Math.max(1, latest.received-start);
      for(const [key,color] of [['rh','#46dfc5'],['temp','#ffc36b']]) {
        const series=values.map(v=>v[key]);
        const low=Math.min(...series), high=Math.max(...series);
        const base=key==='rh'?18:100;
        g.fillStyle=g.strokeStyle=color;g.font='21px sans-serif';
        g.fillText((key==='rh'?'습도 %':'온도 °C'),2,base+19);
        g.fillText(low+'–'+high,2,base+46);
        values.forEach((v,i)=>{
          const x=181+450*(v.received-start)/span;
          const y=base+48-48*(v[key]-low)/Math.max(1,high-low);
          if(i&&v.received-values[i-1].received<4500){g.lineTo(x,y);g.stroke();}
          g.beginPath();g.arc(x,y,4,0,2*Math.PI);g.fill();g.beginPath();g.moveTo(x,y);
        });
      }
      const log=add(b,'details');
      add(log,'summary','최근 '+values.length+'회 측정 기록 · 한국 시간');
      for(const v of [...values].reverse()) add(log,'p',new Date(v.received*1000).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})+' · '+v.temp+' °C · '+v.rh+'%');
    }
    add(b,'p','보관 스풀 · '+(data.spools.filter(s=>s.box===sensor.id).map(s=>s.label).join(', ')||'미지정'));
    const f=add(b,'form');
    const limit=input(f,'습도 경고 기준 (%)','number',sensor.ceiling,1,100);
    limit.step='1';
    send(f,'기준 저장',()=>({op:'drybox',address:sensor.address,ceiling:Number(limit.value),revision:data.revision}));
  }
  if(data.boxes && data.boxes.length<8){
    const b=add(root,'details',null,'supply-box');
    add(b,'summary','+ 보관함 센서 등록');
    const f=add(b,'form');
    const mac=input(f,'BLE 주소','text');
    mac.placeholder='AA:BB:CC:DD:EE:FF';
    const limit=input(f,'습도 경고 기준 (%)','number',40,1,100);
    limit.step='1';
    send(f,'센서 등록',()=>({op:'drybox',address:mac.value.trim(),ceiling:Number(limit.value),revision:data.revision}));
  }
  const runs=box('작업별 사용량','출력 중 슬라이서 예상량을 저장하면 완료 시 한 번 차감합니다. 완료 후 입력하면 즉시 차감합니다. 공급 변경 시 자동 차감은 보류됩니다.');
  if (!data.runs.length) add(runs,'p','업데이트 후 관측한 출력이 여기에 표시됩니다.');
  for(const r of data.runs) {
    const s=data.spools.find(s=>s.id===r.spool);
    const state=({PRINTING:'출력 중',PAUSED:'일시정지',COMPLETED:'완료',FAILED:'실패'})[r.state]||'종료 미확인';
    const entry=row(runs,state+' · '+r.label+' · '+r.receipt,[channel(r.channel),s?.label,r.assignment].filter(Boolean).join(' · '));
    if (!r.editable || !data.spools.length) continue;
    const f=add(entry,'form');
    const sp=select(f,'사용한 스풀',[['','스풀 선택'],...data.spools.map(s=>[s.id,s.label])],r.spool);
    sp.required=true;
    const grams=input(f,'사용량 (g) · 비워두면 연결만','number',r.grams??'',0.001);
    const types=[['슬라이서 예상','슬라이서 예상']];
    if (r.state==='COMPLETED') types.push(['저울 실측','저울 실측']);
    const basis=select(f,'사용량 출처',types,r.basis||types[0][0]);
    const file=input(f,'예상량 읽기 · 단일 플레이트 .3mf','file');
    file.accept='.3mf';
    const hint=add(entry,'p','선택한 파일의 예상량만 이 기기에서 읽습니다. 작업과 스풀을 확인한 뒤 저장하세요.');
    file.onchange=async()=>{
      if (!file.files[0]) return;
      grams.value=''; grams.required=true;
      try {
        grams.value=await slicedWeight(file.files[0]);basis.value=types[0][0];
        hint.textContent='슬라이서에서 '+grams.value+' g을 읽었습니다. 이 작업의 수치인지 확인하세요.';
      } catch {hint.textContent='단일 소재로 슬라이스한 .3mf 파일을 선택하거나 사용량을 직접 입력하세요.';}
    };
    send(f,r.state==='COMPLETED'?'저장 · 사용량 입력 시 즉시 차감':'스풀과 사용량 저장',()=>({op:'usage',id:r.id,revision:r.revision,spool:Number(sp.value),
      ...(grams.value?{grams:Number(grams.value),basis:basis.value}:{})}));
  }
  if (!data.spools.length) return;
  const b=box('스풀 위치와 보관 관리','공급 위치는 한 곳에 하나만 지정합니다. 위치를 옮길 때 기존 스풀을 먼저 해제하세요. 보관함 습도는 오늘 직접 측정한 값만 입력하세요.');
  for (const s of data.spools) {
    const entry=row(b,s.label+' · '+channel(s.channel)+' · '+(s.remaining==null?'잔량 미입력':s.remaining+' g'),s.verdict);
    const days=n=>n==null?'미확인':n+'일';
    add(entry,'p','개봉 후 '+days(s.age)+' · 건조 후 '+days(s.dry_age)+' · 보관함 습도 '+
        (s.rh==null?'미측정':s.rh+'% ('+s.sampled+')'));
    add(entry,'p',s.guide||'Bambu Lab PLA Basic, PETG HF, ASA는 제품명과 재질을 정확히 입력하세요.');
    const f=add(entry,'form');
    const slot=select(f,'공급 위치',slots,s.channel);
    const sensor=data.boxes?select(f,'보관함 센서',[['0','미지정'],...data.boxes.map(d=>[d.id,d.name])],s.box):null;
    const opened=input(f,'개봉일','date',s.opened);
    const dried=input(f,'마지막 건조일','date',s.dried);
    const storage=input(f,'보관 방식','text',s.storage);
    const rh=input(f,'오늘 측정한 보관함 습도 (%)','number','',0,100);
    const left=input(f,'잔량 보정 (g) · 선택','number');
    send(f,'스풀 정보 저장',()=>({op:'slot',id:s.id,revision:data.revision,channel:slot.value,...(sensor?{box:Number(sensor.value)}:{}),
      opened:opened.value,dried:dried.value,storage:storage.value,...(rh.value?{rh:Number(rh.value)}:{}),
      ...(left.value?{remaining:Number(left.value)}:{})}));
  }
}
"""


def local_panel(store, tab, context):
    from guardian.supplies import summary
    data = json.dumps(summary(store, tab), ensure_ascii=True).replace("<", "\\u003c")
    return f"""<style>{STYLE}</style><div id="supply-panel"></div>
    <form id="supply-save" hidden method="post" action="/supplies">{context}<input name="payload" type="hidden"></form>
    <script>{SCRIPT}
    renderSupplies(document.getElementById('supply-panel'),{data},'{tab}',data=>{{
      const form=document.getElementById('supply-save');
      form.elements.payload.value=JSON.stringify(data);form.submit();
    }});</script>"""
