// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Project contributors
//
// engine.cjs - Node adapter around the offline browser CSV engine.
//
// This file is a TEMPLATE. The standalone marker line below is mechanically
// replaced with the already-working browser engine ("the core"). The core is
// expected to define: LIM, LvErr, loadCsv, lvMig, quality, diff, mkPin,
// verifyPin. Everything after the marker is the adapter and uses only those
// definitions plus Node built-ins. No eval, no dynamic code, no dependencies.

function prog() {}
function live(op) {}
async function yieldUi() { await new Promise(r => setImmediate(r)); }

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

const ROWBOOK_ENGINE_ADAPTER = (() => {
  const nodeCrypto = require('node:crypto');
  const ENGINE_ID = 'rowbook-engine-adapter/1';

  class AdapterErr extends Error {
    constructor(code, message, detail) {
      super(message);
      this.name = 'AdapterErr';
      this.code = code;
      if (detail !== undefined) this.detail = detail;
    }
  }

  const isEngineError = (e) =>
    e instanceof AdapterErr || (typeof LvErr === 'function' && e instanceof LvErr);

  const fail = (code, message, detail) => { throw new AdapterErr(code, message, detail); };
  const plain = (v) => JSON.parse(JSON.stringify(v));
  const msgOf = (x) =>
    typeof x === 'string' ? x : (x && typeof x.message === 'string' ? x.message : JSON.stringify(x));
  const sha256Hex = (s) => nodeCrypto.createHash('sha256').update(s, 'utf8').digest('hex');

  function toBytes(v, what) {
    if (!(v instanceof Uint8Array)) fail('BAD_REQUEST', what + ' must be a Buffer or Uint8Array');
    if (v.byteLength > LIM.bytes) {
      fail('BYTE_LIMIT', what + ' is ' + v.byteLength + ' bytes; limit is ' + LIM.bytes);
    }
    return v;
  }

  // Exact, case-sensitive header lookup in the revision; ambiguous names are refused.
  function colIndex(hdr, name, what) {
    let at = -1;
    let n = 0;
    for (let i = 0; i < hdr.length; i++) {
      if (hdr[i] === name) { if (at < 0) at = i; n++; }
    }
    if (n === 0) fail('BAD_' + what.toUpperCase(), what + ' column "' + name + '" is not an exact header name in the revision');
    if (n > 1) fail('BAD_' + what.toUpperCase(), what + ' column "' + name + '" appears ' + n + ' times in the revision header');
    return at;
  }

  function baseIndex(mig, revIdx, baseLen, what) {
    const b = mig.bmap[revIdx];
    if (!Number.isInteger(b) || b < 0 || b >= baseLen) {
      fail('UNMAPPED_' + what.toUpperCase(), what + ' column has no baseline source column under this migration');
    }
    return b;
  }

  async function loadSide(bytes, label) {
    const side = await loadCsv(new Blob([bytes]), {}, label, 0, 100);
    if (!side || !Array.isArray(side.hdr) || !Array.isArray(side.rows)) {
      fail('BAD_ENGINE_OUTPUT', 'loadCsv returned an unexpected shape for ' + label);
    }
    if (side.rows.length > LIM.rows) {
      fail('ROW_LIMIT', label + ' has ' + side.rows.length + ' rows; limit is ' + LIM.rows);
    }
    return side;
  }

  function gate(q, side) {
    if (!q || typeof q.blocking !== 'number' || !Number.isFinite(q.blocking)) {
      fail('BAD_ENGINE_OUTPUT', 'quality returned an unexpected shape for ' + side);
    }
    if (q.blocking !== 0) {
      fail('BLOCKING_QUALITY', side + ' has ' + q.blocking + ' blocking quality issue(s)',
        { side, blocking: q.blocking, issues: plain(q.g || {}) });
    }
  }

  function sideInfo(s) {
    return { sha: s.sha, size: s.size, rows: s.rows.length, columns: s.hdr.length };
  }

  // req: { op: 'compare'|'validate', base, rev?, key, numeric?, migrationText?,
  //        confirmMigration?, expectedPin?, includeSamples? }
  async function run(req) {
    if (!req || typeof req !== 'object') fail('BAD_REQUEST', 'request object required');
    const op = req.op;
    if (op !== 'compare' && op !== 'validate') fail('BAD_OP', 'op must be "compare" or "validate"');
    const key = req.key;
    const numeric = req.numeric == null ? '' : req.numeric;
    if (typeof key !== 'string' || key === '') fail('BAD_KEY', 'key column name is required');
    if (typeof numeric !== 'string') fail('BAD_NUMERIC', 'numeric column name must be a string');
    if (req.migrationText != null && typeof req.migrationText !== 'string') {
      fail('BAD_REQUEST', 'migrationText must be a string');
    }
    const migrationText = req.migrationText == null ? '' : req.migrationText;
    const expected = req.expectedPin == null ? null : req.expectedPin;
    if (expected !== null && (typeof expected !== 'string' || expected === '')) {
      fail('BAD_REQUEST', 'expectedPin must be a non-empty string when given');
    }
    const confirmed = req.confirmMigration === true;

    const baseBytes = toBytes(req.base, 'base');
    let revBytes;
    if (op === 'validate') {
      if (req.rev != null) fail('BAD_REQUEST', 'validate compares a file with itself; rev is not allowed');
      if (migrationText !== '') fail('BAD_REQUEST', 'validate compares a file with itself; a migration is not applicable');
      revBytes = baseBytes;
    } else {
      revBytes = toBytes(req.rev, 'revision');
    }

    const base = await loadSide(baseBytes, 'base');
    const rev = await loadSide(revBytes, 'revision');

    const revKey = colIndex(rev.hdr, key, 'key');
    const revNum = numeric ? colIndex(rev.hdr, numeric, 'numeric') : -1;

    const mig = await lvMig(base.hdr, rev.hdr, migrationText, confirmed);
    if (!mig || !Array.isArray(mig.errors)) fail('BAD_ENGINE_OUTPUT', 'lvMig returned an unexpected shape');
    if (mig.errors.length > 0) {
      const errs = mig.errors.map(msgOf);
      fail('BAD_MIGRATION', 'migration rejected: ' + errs.join('; '), { errors: errs });
    }
    if (!Array.isArray(mig.bmap) || mig.bmap.length !== rev.hdr.length) {
      fail('BAD_ENGINE_OUTPUT', 'migration bmap does not cover the revision header');
    }

    const bKey = baseIndex(mig, revKey, base.hdr.length, 'key');
    const bNum = revNum >= 0 ? baseIndex(mig, revNum, base.hdr.length, 'numeric') : -1;

    const bq = await quality(base, bKey, bNum, {}, 0, 100);
    const rq = await quality(rev, revKey, revNum, {}, 0, 100);
    gate(bq, 'base');
    gate(rq, 'revision');

    const d = await diff(base, rev, mig.bmap, bq, rq, {});
    if (!d || !d.c || typeof d.c !== 'object' || Array.isArray(d.c)) {
      fail('BAD_ENGINE_OUTPUT', 'diff returned an unexpected summary');
    }
    for (const k of Object.keys(d.c)) {
      if (!Number.isSafeInteger(d.c[k])) fail('BAD_ENGINE_OUTPUT', 'summary value "' + k + '" is not an integer');
    }

    const pin = await mkPin(base, rev, mig, key, numeric);
    if (!pin || typeof pin.text !== 'string' || pin.text === '') fail('BAD_ENGINE_OUTPUT', 'mkPin returned no pin text');

    let pinCheck = 'not-checked';
    if (expected !== null) {
      const v = await verifyPin(expected, pin);
      if (!v || typeof v !== 'object') fail('BAD_ENGINE_OUTPUT', 'verifyPin returned an unexpected shape');
      if (v.bad) fail('PIN_INVALID', 'expected pin rejected: ' + msgOf(v.bad));
      if (!Array.isArray(v.mism)) fail('BAD_ENGINE_OUTPUT', 'verifyPin returned neither bad nor mism');
      if (v.mism.length > 0) {
        fail('PIN_MISMATCH', 'expected pin does not match the computed pin (' + v.mism.length + ' mismatch(es))',
          { mism: plain(v.mism) });
      }
      pinCheck = 'matched';
    }

    const result = {
      engine: { id: ENGINE_ID },
      op,
      summary: plain(d.c),
      pin: pin.text,
      pinCheck,
      data: { base: sideInfo(base), rev: sideInfo(rev) },
      contract: {
        adapter: ENGINE_ID,
        op,
        selfCompare: op === 'validate',
        key,
        numeric,
        confirmedMigration: confirmed,
        migrationSha256: sha256Hex(migrationText),
        bmap: mig.bmap.slice(),
        limits: { bytes: LIM.bytes, rows: LIM.rows },
        qualityGate: { blockingMustBeZero: true, duplicateKeysBlocking: false },
        quality: { base: plain(bq.g || {}), rev: plain(rq.g || {}) }
      }
    };
    if (req.includeSamples === true) result.samples = plain(d.S === undefined ? null : d.S);
    return result;
  }

  return { ENGINE_ID, LIM, LvErr, AdapterErr, isEngineError, run };
})();

module.exports = ROWBOOK_ENGINE_ADAPTER;
