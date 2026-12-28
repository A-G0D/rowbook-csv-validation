// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Project contributors
globalThis.CIGate=(function(){
function prog(){}
function live(op){}
async function yieldUi(){await new Promise(r=>setTimeout(r,0))}
const LIM={bytes:16777216,rows:50000,cols:64,cells:1000000,field:8192,chunk:131072};
const SAMPLE=20,QS=5;
class LvErr extends Error{}
class LvStop extends Error{}
const cut=(s,n)=>{s=String(s);return s.length>n?s.slice(0,n)+'\u2026':s;};
const q=s=>JSON.stringify(cut(s,60));
// ---- incremental SHA-256 ----
const K=new Uint32Array([0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2]);
const R=(x,n)=>(x>>>n)|(x<<(32-n));
function Sha(){
 const h=new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]);
 const buf=new Uint8Array(64),w=new Uint32Array(64);let bl=0,len=0;
 function blk(b,o){
  for(let i=0;i<16;i++){const j=o+i*4;w[i]=(b[j]<<24)|(b[j+1]<<16)|(b[j+2]<<8)|b[j+3];}
  for(let i=16;i<64;i++){const x=w[i-15],y=w[i-2];w[i]=w[i-16]+(R(x,7)^R(x,18)^(x>>>3))+w[i-7]+(R(y,17)^R(y,19)^(y>>>10));}
  let a=h[0],b1=h[1],c=h[2],d=h[3],e=h[4],f=h[5],g=h[6],hh=h[7];
  for(let i=0;i<64;i++){
   const t1=hh+(R(e,6)^R(e,11)^R(e,25))+((e&f)^(~e&g))+K[i]+w[i];
   const t2=(R(a,2)^R(a,13)^R(a,22))+((a&b1)^(a&c)^(b1&c));
   hh=g;g=f;f=e;e=(d+t1)|0;d=c;c=b1;b1=a;a=(t1+t2)|0;
  }
  h[0]+=a;h[1]+=b1;h[2]+=c;h[3]+=d;h[4]+=e;h[5]+=f;h[6]+=g;h[7]+=hh;
 }
 return{
  update(u){let i=0;len+=u.length;
   if(bl){while(i<u.length&&bl<64)buf[bl++]=u[i++];if(bl===64){blk(buf,0);bl=0;}}
   while(i+64<=u.length){blk(u,i);i+=64;}
   while(i<u.length)buf[bl++]=u[i++];},
  hex(){buf[bl++]=0x80;
   if(bl>56){buf.fill(0,bl,64);blk(buf,0);bl=0;}
   buf.fill(0,bl,56);
   const hi=Math.floor(len*8/4294967296),lo=(len*8)>>>0;
   for(let i=0;i<4;i++){buf[56+i]=(hi>>>(24-8*i))&255;buf[60+i]=(lo>>>(24-8*i))&255;}
   blk(buf,0);
   return Array.from(h,x=>x.toString(16).padStart(8,'0')).join('');}
 };
}
const hashStr=s=>{const h=Sha();h.update(new TextEncoder().encode(s));return h.hex();};
// ---- strict streaming CSV parser ----
function Parser(label){
 let st=0,cr=false,f='',row=[],hdr=null,rec=0,cells=0;const rows=[];
 // st: 0 field start, 1 unquoted, 2 quoted, 3 just after closing quote
 const fail=m=>{throw new LvErr(label+': '+m+' at record '+(rec+1));};
 function endField(){row.push(f);f='';st=0;if(row.length>LIM.cols)fail('more than '+LIM.cols+' columns');}
 function endRow(){
  if(st===0&&!row.length)fail('blank line');
  endField();const r=row;row=[];
  if(!hdr){
   if(new Set(r).size!==r.length)fail('duplicate header names');
   if(r.some(n=>n===''))fail('empty header name');
   hdr=r;
  }else{
   if(r.length!==hdr.length)fail('expected '+hdr.length+' fields, got '+r.length);
   if(rows.length>=LIM.rows)fail('more than '+LIM.rows+' data rows');
   cells+=r.length;if(cells>LIM.cells)fail('more than '+LIM.cells+' cells');
   rows.push(r);
  }
  rec++;
 }
 return{
  feed(s){
   for(let i=0;i<s.length;i++){
    const c=s[i];
    if(cr){if(c!=='\n')fail('bare CR');cr=false;endRow();continue;}
    if(st===2){if(c==='"')st=3;else{f+=c;if(f.length>LIM.field)fail('field longer than '+LIM.field);}continue;}
    if(st===3&&c==='"'){f+='"';st=2;continue;}
    if(c===','){endField();continue;}
    if(c==='\n'){endRow();continue;}
    if(c==='\r'){cr=true;continue;}
    if(c==='"'){if(st===0){st=2;continue;}fail('unexpected quote');}
    if(st===3)fail('data after closing quote');
    st=1;f+=c;if(f.length>LIM.field)fail('field longer than '+LIM.field);
   }
  },
  end(){
   if(cr)fail('bare CR at end');
   if(st===2)fail('unterminated quoted field');
   if(st!==0||row.length)endRow();
   if(!hdr)fail('no header');
   return{hdr,rows};
  }
 };
}
async function loadCsv(file,op,label,p0,span){
 if(file.size===0)throw new LvErr(label+': file is empty');
 if(file.size>LIM.bytes)throw new LvErr(label+': '+file.size+' bytes exceeds limit '+LIM.bytes);
 const dec=new TextDecoder('utf-8',{fatal:true}),h=Sha(),P=Parser(label);
 for(let off=0;off<file.size;off+=LIM.chunk){
  const end=Math.min(off+LIM.chunk,file.size);
  const u=new Uint8Array(await file.slice(off,end).arrayBuffer());
  live(op);h.update(u);
  let t;try{t=dec.decode(u,{stream:true});}catch(_){throw new LvErr(label+': invalid UTF-8 in bytes '+off+'-'+end);}
  P.feed(t);
  prog(p0+span*end/file.size,label+' '+Math.floor(100*end/file.size)+'%');
  await yieldUi();live(op);
 }
 let t;try{t=dec.decode();}catch(_){throw new LvErr(label+': file ends inside a UTF-8 sequence');}
 P.feed(t);const o=P.end();
 return{size:file.size,sha:h.hex(),hdr:o.hdr,rows:o.rows};
}
// ---- migration ----
function lvMig(bh,rh,text,conf){
 const errs=[],map=new Map(),tg=new Set(),rset=new Set(rh),bset=new Set(bh);
 const lines=text.split('\n').map(s=>s.replace(/\r$/,'')).filter(s=>s.trim()!=='');
 if(lines.length>LIM.cols)errs.push('too many mapping lines (max '+LIM.cols+')');
 else lines.forEach((ln,i)=>{
  const p=ln.split('=>');
  if(p.length!==2||!p[0]||!p[1]){errs.push('line '+(i+1)+': expected old=>new');return;}
  const a=p[0],b=p[1];
  if(!bset.has(a))errs.push('unknown baseline column '+q(a));
  if(!rset.has(b))errs.push('unknown revision column '+q(b));
  if(map.has(a))errs.push('baseline column '+q(a)+' mapped twice');
  if(tg.has(b))errs.push('target collision on '+q(b));
  map.set(a,b);tg.add(b);
 });
 const eff=bh.map(n=>map.has(n)?map.get(n):n),seen=new Set();
 for(const n of eff){if(seen.has(n))errs.push('collision: '+q(n)+' is produced by more than one baseline column');seen.add(n);}
 for(const n of eff)if(!rset.has(n))errs.push('incomplete: baseline column '+q(n)+' has no revision counterpart');
 for(const n of rh)if(!seen.has(n))errs.push('incomplete: revision column '+q(n)+' has no baseline source');
 const sameSet=bh.length===rh.length&&bh.every(n=>rset.has(n));
 const used=lines.length>0||!sameSet;
 if(used&&!errs.length&&!conf)errs.push('confirm the migration (checkbox) before it is applied');
 const pos=new Map(eff.map((n,i)=>[n,i]));
 const audit=used?bh.map((n,i)=>[n,eff[i],map.has(n)?'renamed':(rset.has(n)?'same name':'no revision column')]).concat(rh.filter(n=>!seen.has(n)).map(n=>['(none)',n,'no baseline source'])):[];
 return{errors:errs,bmap:rh.map(n=>pos.get(n)),pairs:[...map].sort((x,y)=>x[0]<y[0]?-1:x[0]>y[0]?1:0),audit};
}
const NUM=/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;
const sameRow=(x,y)=>x.length===y.length&&x.every((v,i)=>v===y[i]);
async function quality(inp,ki,ni,op,p0,span){
 const idx=new Map(),g={},rows=inp.rows;
 const add=(n,s)=>{const o=g[n]||(g[n]={n:0,s:[]});o.n++;if(o.s.length<QS)o.s.push(s);};
 for(let i=0;i<rows.length;i++){
  const rw=rows[i],k=rw[ki];
  if(k==='')add('empty-key','record '+(i+2));
  else{const a=idx.get(k);if(a)a.push(i);else idx.set(k,[i]);}
  if(ni>=0&&!(NUM.test(rw[ni])&&Number.isFinite(+rw[ni])))add('numeric-invalid','record '+(i+2)+' '+q(rw[ni]));
  if((i&4095)===4095){live(op);prog(p0+span*i/rows.length,'checking quality');await yieldUi();live(op);}
 }
 for(const[k,a]of idx)if(a.length>1){
  const ex=a.every(i=>sameRow(rows[i],rows[a[0]]));
  add(ex?'dup-key-exact':'dup-key-conflict',q(k)+' x'+a.length);
 }
 return{idx,g,blocking:((g['empty-key']||{}).n||0)+((g['numeric-invalid']||{}).n||0)};
}
// ---- diff ----
async function diff(b,r,bmap,qb,qr,op){
 const c={identical:0,changed:0,added:0,removed:0,'dup-identical':0,ambiguous:0,'field-changes':0};
 const S={changed:[],added:[],removed:[],ambiguous:[]};
 const push=(a,s)=>{if(a.length<SAMPLE)a.push(s);};
 const H=r.hdr,nC=H.length;
 const mapRow=br=>{const o=new Array(nC);for(let j=0;j<nC;j++)o[j]=br[bmap[j]];return o;};
 let n=0;
 for(const[k,bi]of qb.idx){
  const ri=qr.idx.get(k);
  if(!ri){c.removed+=bi.length;push(S.removed,q(k)+(bi.length>1?' x'+bi.length:''));}
  else if(bi.length===1&&ri.length===1){
   const x=mapRow(b.rows[bi[0]]),y=r.rows[ri[0]];let ch=0;
   for(let j=0;j<nC;j++)if(x[j]!==y[j]){ch++;c['field-changes']++;push(S.changed,q(k)+' | '+cut(H[j],40)+': '+q(x[j])+' -> '+q(y[j]));}
   if(ch)c.changed++;else c.identical++;
  }else{
   const sa=bi.map(i=>JSON.stringify(mapRow(b.rows[i]))).sort(),sb=ri.map(i=>JSON.stringify(r.rows[i])).sort();
   if(sa.length===sb.length&&sa.every((v,i)=>v===sb[i]))c['dup-identical']++;
   else{c.ambiguous++;push(S.ambiguous,q(k)+' baseline x'+bi.length+', revision x'+ri.length+' (not paired)');}
  }
  if((++n&2047)===0){live(op);prog(90+4*Math.min(1,n/qb.idx.size),'diffing');await yieldUi();live(op);}
 }
 for(const[k,ri]of qr.idx)if(!qb.idx.has(k)){c.added+=ri.length;push(S.added,q(k)+(ri.length>1?' x'+ri.length:''));}
 return{c,S};
}
// ---- pin ----
function mkPin(b,r,m,key,num){
 const contract=JSON.stringify({v:1,columns:r.hdr,key:key,numeric:num||null,limits:{bytes:LIM.bytes,rows:LIM.rows,cols:LIM.cols,cells:LIM.cells,field:LIM.field}});
 const cs=hashStr(contract),ms=hashStr(JSON.stringify({base:b.hdr,pairs:m.pairs}));
 const ls=hashStr(['lvlineage1',b.sha,r.sha,cs,ms].join('\n'));
 const f=[['rev-sha256',r.sha],['rev-bytes',r.size],['rev-rows',r.rows.length],['base-sha256',b.sha],['base-bytes',b.size],['base-rows',b.rows.length],['contract-sha256',cs],['migration-sha256',ms],['lineage-sha256',ls]];
 const body='LVPIN1\n'+f.map(x=>x[0]+': '+x[1]).join('\n')+'\n';
 return{f,text:body+'pin-sha256: '+hashStr(body)+'\n'};
}
function verifyPin(exp,pin){
 const L=exp.replace(/\r\n/g,'\n').trim().split('\n');
 const names=pin.f.map(x=>x[0]).concat('pin-sha256');
 if(L[0]!=='LVPIN1'||L.length!==names.length+1)return{bad:'expected pin is malformed (header or line count)'};
 const got={};
 for(let i=0;i<names.length;i++){
  if(!L[i+1].startsWith(names[i]+': '))return{bad:'expected pin is malformed (field '+(i+1)+')'};
  got[names[i]]=L[i+1].slice(names[i].length+2);
 }
 if(got['pin-sha256']!==hashStr(L.slice(0,-1).join('\n')+'\n'))return{bad:'expected pin fails its own checksum (altered or corrupt)'};
 return{mism:pin.f.filter(x=>got[x[0]]!==String(x[1])).map(x=>x[0])};
}
const CG_SCHEMA='cigate.contract',CG_PINP='cigate-pin/1';
const CG_RULES=['added','removed','changed','ambiguous','empty-key','numeric-invalid','dup-key-exact','dup-key-conflict'];
const CG_EXITS=Object.freeze({'ok':0,'warnings':10,'policy-violation':20,'pin-missing':30,'pin-malformed':31,'pin-stale':32,'pin-untrusted':33,'contract-invalid':40,'baseline-invalid':41,'candidate-invalid':42,'internal':70});
const CG_LIMITS=Object.freeze({contract:8192,csv:16*1024*1024,pin:300,maxThreshold:1000000});
class CGErr extends Error{constructor(code){super(code);this.code=code;}}

// Strict JSON subset: objects, arrays, strings, safe integers, null. Rejects duplicate keys.
function cgParse(s){
  let i=0;
  const bad=()=>{throw new CGErr('contract-invalid')};
  const ws=()=>{while(i<s.length&&' \n\r\t'.includes(s[i]))i++};
  const esc={'"':'"','\\':'\\','/':'/',b:'\b',f:'\f',n:'\n',r:'\r',t:'\t'};
  const str=()=>{
    i++;let o='';
    for(;;){
      if(i>=s.length)bad();
      const c=s[i++];
      if(c==='"')return o;
      if(c<' ')bad();
      if(c!=='\\'){o+=c;continue;}
      const e=s[i++];
      if(e!==undefined&&Object.hasOwn(esc,e)){o+=esc[e];continue;}
      if(e==='u'){const h=s.slice(i,i+4);if(!/^[0-9a-fA-F]{4}$/.test(h))bad();o+=String.fromCharCode(parseInt(h,16));i+=4;continue;}
      bad();
    }
  };
  const val=d=>{
    if(d>5)bad();
    ws();
    const c=s[i];
    if(c==='{'){
      i++;const o=Object.create(null);ws();
      if(s[i]==='}'){i++;return o;}
      for(;;){
        ws();if(s[i]!=='"')bad();
        const k=str();if(k in o)bad();
        ws();if(s[i++]!==':')bad();
        o[k]=val(d+1);ws();
        const t=s[i++];
        if(t==='}')return o;
        if(t!==',')bad();
      }
    }
    if(c==='['){
      i++;const a=[];ws();
      if(s[i]===']'){i++;return a;}
      for(;;){
        a.push(val(d+1));if(a.length>64)bad();
        ws();const t=s[i++];
        if(t===']')return a;
        if(t!==',')bad();
      }
    }
    if(c==='"')return str();
    if(s.startsWith('null',i)){i+=4;return null;}
    const m=/-?(?:0|[1-9][0-9]{0,15})(?![0-9.eE])/y;
    m.lastIndex=i;
    const x=m.exec(s);
    if(!x||x[0]==='-0')bad();
    i+=x[0].length;
    const n=Number(x[0]);
    if(!Number.isSafeInteger(n))bad();
    return n;
  };
  const v=val(0);ws();
  if(i!==s.length)bad();
  return v;
}
function cgExact(o,keys){
  if(o===null||typeof o!=='object'||Array.isArray(o))throw new CGErr('contract-invalid');
  const k=Object.keys(o);
  if(k.length!==keys.length||!keys.every(x=>k.includes(x)))throw new CGErr('contract-invalid');
}
function cgContract(text){
  const bad=()=>{throw new CGErr('contract-invalid')};
  const o=cgParse(text);
  cgExact(o,['schema','version','columns','key','numeric','thresholds']);
  if(o.schema!==CG_SCHEMA||o.version!==1)bad();
  const cols=o.columns;
  if(!Array.isArray(cols)||cols.length<2||cols.length>64)bad();
  for(const c of cols)if(typeof c!=='string'||c.length<1||c.length>64||/[\u0000-\u001f\u007f]/.test(c))bad();
  if(new Set(cols).size!==cols.length)bad();
  if(typeof o.key!=='string'||!cols.includes(o.key))bad();
  if(o.numeric!==null&&(typeof o.numeric!=='string'||!cols.includes(o.numeric)||o.numeric===o.key))bad();
  cgExact(o.thresholds,CG_RULES);
  const th={};
  for(const r of CG_RULES){
    const t=o.thresholds[r];
    cgExact(t,['max','severity']);
    if(!Number.isSafeInteger(t.max)||t.max<0||t.max>CG_LIMITS.maxThreshold||(t.severity!=='warning'&&t.severity!=='error'))bad();
    th[r]={max:t.max,severity:t.severity};
  }
  return {schema:o.schema,version:o.version,columns:cols.slice(),key:o.key,numeric:o.numeric,thresholds:th};
}
function cgDecode(b){
  if(!(b instanceof Uint8Array)||b.length>CG_LIMITS.contract)throw new CGErr('contract-invalid');
  try{return new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(b);}
  catch(e){throw new CGErr('contract-invalid');}
}
async function cgSum(v,b,p){return hashStr(CG_PINP+'\n'+CG_SCHEMA+'\n'+v+'\n'+b+'\n'+p);}
async function cgPin(p){
  const t=typeof p==='string'?p.trim():'';
  if(!t)throw new CGErr('pin-missing');
  const m=t.length<=CG_LIMITS.pin?/^cigate-pin\/1:v([1-9][0-9]{0,2}):([0-9a-f]{64}):([0-9a-f]{64}):([0-9a-f]{64})$/.exec(t):null;
  if(!m||await cgSum(m[1],m[2],m[3])!==m[4])throw new CGErr('pin-malformed');
  return {v:m[1],base:m[2],policy:m[3]};
}
const cgN=x=>{if(x===undefined)return 0;if(!Number.isSafeInteger(x)||x<0)throw new Error('count');return x;};
const cgG=(g,k)=>cgN(g&&g[k]?g[k].n:undefined);
const cgSame=(a,b)=>a.length===b.length&&a.every((x,i)=>x===b[i]);
async function cgLoad(blob,role){
  if(!blob)throw new CGErr(role+'-invalid');
  try{return await loadCsv(blob,{},role,0,100);}
  catch(e){if(e instanceof LvErr)throw new CGErr(role+'-invalid');throw e;}
}
async function cgQuality(t,c,role){
  if(!cgSame(t.hdr,c.columns))throw new CGErr(role+'-invalid');
  try{return await quality(t,c.columns.indexOf(c.key),c.numeric===null?-1:c.columns.indexOf(c.numeric),{},0,100);}
  catch(e){if(e instanceof LvErr)throw new CGErr(role+'-invalid');throw e;}
}
const cgDirty=qr=>CG_RULES.slice(4).some(r=>cgG(qr.g,r)>0)||cgN(qr.blocking)>0;
function cgReport(code,policy,base,counts,viol){
  const exit=CG_EXITS[code];
  const outcome=exit===0?'pass':exit===10?'pass-with-warnings':exit===20?'fail':'error';
  return {exit,code,report:JSON.stringify({schema:'cigate.report',version:1,outcome,code,exit,policy,baseline:base,counts:counts||null,violations:viol||[]})};
}
// Order is fixed: contract -> pin syntax -> policy binding -> baseline bytes binding -> baseline validity -> candidate -> compare.
async function cgRun(inp){
  inp=inp||{};
  let policy=null,base=null;
  try{
    const c=cgContract(cgDecode(inp.contract));
    policy=await hashStr(JSON.stringify(c));
    const p=await cgPin(inp.pin);
    if(p.v!==String(c.version)||p.policy!==policy)throw new CGErr('pin-untrusted');
    const b=await cgLoad(inp.baseline,'baseline');
    if(b.sha!==p.base)throw new CGErr('pin-stale');
    base=b.sha;
    const qb=await cgQuality(b,c,'baseline');
    if(cgDirty(qb))throw new CGErr('baseline-invalid');
    const r=await cgLoad(inp.candidate,'candidate');
    const qr=await cgQuality(r,c,'candidate');
    const d=await diff(b,r,c.columns.map((x,i)=>i),qb,qr,{});
    const dc=d.c||{},df={},cq={};
    for(const k of ['added','removed','changed','identical','ambiguous','dup-identical','field-changes'])df[k]=cgN(dc[k]);
    for(const k of CG_RULES.slice(4))cq[k]=cgG(qr.g,k);
    const all=Object.assign({},df,cq),viol=[];
    let err=false,warn=false;
    for(const k of CG_RULES){
      const t=c.thresholds[k];
      if(all[k]>t.max){viol.push({code:k,severity:t.severity,count:all[k],max:t.max});if(t.severity==='error')err=true;else warn=true;}
    }
    return cgReport(err?'policy-violation':warn?'warnings':'ok',policy,base,{diff:df,candidate:cq},viol);
  }catch(e){
    return cgReport(e instanceof CGErr?e.code:'internal',policy,base,null,[]);
  }
}
async function cgApprove(inp){
  inp=inp||{};
  try{
    const c=cgContract(cgDecode(inp.contract));
    const policy=await hashStr(JSON.stringify(c));
    const b=await cgLoad(inp.baseline,'baseline');
    const qb=await cgQuality(b,c,'baseline');
    if(cgDirty(qb))throw new CGErr('baseline-invalid');
    const v=String(c.version);
    return {exit:0,code:'ok',pin:CG_PINP+':v'+v+':'+b.sha+':'+policy+':'+await cgSum(v,b.sha,policy)};
  }catch(e){
    const code=e instanceof CGErr?e.code:'internal';
    return {exit:CG_EXITS[code],code,pin:null};
  }
}
const api=Object.freeze({
  run:cgRun,approve:cgApprove,
  fail:code=>cgReport(Object.hasOwn(CG_EXITS,code)?code:'internal',null,null,null,[]),
  EXITS:CG_EXITS,LIMITS:CG_LIMITS
});
if(typeof module==='object'&&module&&module.exports)module.exports=api;
return api;
})();
