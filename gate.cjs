#!/usr/bin/env node
// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Project contributors
'use strict';
const fs=require('fs');
const G=require('./gate-core.js');
const L=G.LIMITS;
const USAGE='usage:\n  gate.cjs check --contract FILE --baseline FILE --candidate FILE   (pin from env CIGATE_PIN only)\n  gate.cjs approve --contract FILE --baseline FILE --human-approved   (prints pin on stdout)\n';
const SPECS={
  check:{val:['--contract','--baseline','--candidate'],flag:[]},
  approve:{val:['--contract','--baseline'],flag:['--human-approved']}
};
function parse(argv){
  const cmd=argv[0];
  if(typeof cmd!=='string'||!Object.hasOwn(SPECS,cmd))return null;
  const sp=SPECS[cmd],opt=new Map();
  for(let i=1;i<argv.length;i++){
    const a=argv[i];
    if(sp.flag.includes(a)){if(opt.has(a))return null;opt.set(a,true);}
    else if(sp.val.includes(a)){if(opt.has(a)||i+1>=argv.length)return null;opt.set(a,argv[++i]);}
    else return null;
  }
  for(const k of sp.val.concat(sp.flag))if(!opt.has(k))return null;
  return {cmd,opt};
}
// Regular files only, size checked on the opened descriptor, never blocks on FIFOs.
function readBounded(p,max){
  try{
    const fd=fs.openSync(p,fs.constants.O_RDONLY|(fs.constants.O_NONBLOCK||0));
    try{
      const st=fs.fstatSync(fd);
      if(!st.isFile()||st.size>max)return null;
      const b=Buffer.alloc(st.size);
      let off=0;
      while(off<b.length){
        const n=fs.readSync(fd,b,off,b.length-off,null);
        if(!n)break;
        off+=n;
      }
      return off===b.length?b:null;
    }finally{fs.closeSync(fd);}
  }catch(e){return null;}
}
const blob=b=>b?new Blob([b]):null;
async function main(argv){
  const a=parse(argv);
  if(!a){process.stderr.write(USAGE);return 2;}
  const contract=readBounded(a.opt.get('--contract'),L.contract);
  const baseline=blob(readBounded(a.opt.get('--baseline'),L.csv));
  if(a.cmd==='approve'){
    const r=await G.approve({contract,baseline});
    if(r.pin===null){process.stderr.write('cigate: '+r.code+'\n');return r.exit;}
    process.stdout.write(r.pin+'\n');
    return 0;
  }
  const candidate=blob(readBounded(a.opt.get('--candidate'),L.csv));
  const r=await G.run({contract,baseline,candidate,pin:process.env.CIGATE_PIN??null});
  process.stdout.write(r.report+'\n');
  return r.exit;
}
main(process.argv.slice(2)).then(
  c=>{process.exitCode=c;},
  ()=>{process.stderr.write('cigate: internal\n');process.exitCode=70;}
);
