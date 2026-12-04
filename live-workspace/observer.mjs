import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
export const MAX_READ=512*1024;
export function safeRead(root, rel, limit=MAX_READ){
  if(typeof rel!=='string'||!rel||rel.includes('\\')||rel.split('/').some(p=>!p||p==='.'||p==='..')||path.isAbsolute(rel)) throw Error('invalid path');
  let p=root;
  if(fs.lstatSync(root).isSymbolicLink()) throw Error('symlink root');
  const base=fs.realpathSync(root);
  for(const part of rel.split('/')){p=path.join(p,part);if(fs.lstatSync(p).isSymbolicLink())throw Error('symlink');}
  const real=fs.realpathSync(p), relative=path.relative(base,real);
  if(relative.startsWith('..'+path.sep)||relative==='..'||path.isAbsolute(relative))throw Error('outside root');
  if(!fs.statSync(real).isFile())throw Error('not file');
  const fd=fs.openSync(real,'r');try{const st=fs.fstatSync(fd);if(!st.isFile()||st.size>limit)throw Error('too large');const buf=Buffer.alloc(st.size);let n=0;while(n<buf.length){const read=fs.readSync(fd,buf,n,buf.length-n,null);if(!read)break;n+=read;}const b=buf.subarray(0,n);return {text:b.toString('utf8'),sha256:crypto.createHash('sha256').update(b).digest('hex')};}finally{fs.closeSync(fd);}
}
export function traceName(s){return /^[a-f0-9]{32}\.(?:stdout\.log|stderr\.log|source-\d+(?:-before)?\.txt)$/.test(s);}
export class EventTail {
  constructor(root){this.root=root;this.offsets=new Map();}
  read(){const events=[];let budget=512*1024;for(const name of fs.readdirSync(this.root).sort()){
    if(budget<=0)break;if(!/^events-\d+\.jsonl$/.test(name))continue;
    const file=path.join(this.root,name);try{const st=fs.lstatSync(file);if(!st.isFile()||st.isSymbolicLink())continue;let offset=this.offsets.get(name)||0;if(st.size<offset)offset=0;if(st.size===offset)continue;
    const n=Math.min(st.size-offset,64*1024,budget), b=Buffer.alloc(n);const fd=fs.openSync(file,'r');let read;try{read=fs.readSync(fd,b,0,n,offset);}finally{fs.closeSync(fd);}budget-=read;
    const chunk=b.subarray(0,read);const end=chunk.lastIndexOf(10);if(end<0){if(n===64*1024){this.offsets.set(name,offset+read);}continue;}
    this.offsets.set(name,offset+end+1);for(const line of chunk.subarray(0,end).toString('utf8').split('\n')){try{const e=JSON.parse(line);if(e&&typeof e.kind==='string'&&Number.isFinite(e.ts))events.push(e);}catch{}}
    }catch{}}
    return events.sort((a,b)=>a.ts-b.ts);
  }
}
