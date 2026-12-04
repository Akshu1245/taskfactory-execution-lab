import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawn} from 'node-pty';
import {randomUUID} from 'node:crypto';
import {safeRead,traceName,EventTail} from './observer.mjs';
import {WebSocketServer} from 'ws';
const here=path.dirname(fileURLToPath(import.meta.url)), root=path.dirname(here);
const args=process.argv.slice(2), work=path.resolve(root,process.env.TF_WORKDIR||'.run-workspace-challenger');
const runId=randomUUID(), trace=path.join(work,'trace',runId), evidence=path.join(work,'raw-evidence',runId);
fs.mkdirSync(trace,{recursive:true});
const tail=new EventTail(trace);let eventHistory=[];
if(args.some(x=>x==='--workdir'||x.startsWith('--workdir=')||x==='--studio')) throw Error('Workspace owns --workdir; do not pass --studio');
const port=8877, origin=`http://127.0.0.1:${port}`;
const routes={'/':'index.html','/xterm.js':'node_modules/@xterm/xterm/lib/xterm.js','/xterm.css':'node_modules/@xterm/xterm/css/xterm.css','/fit.js':'node_modules/@xterm/addon-fit/lib/addon-fit.js','/app.js':'app.js'};
let terminal, exit=null, history=[], size=0, clients=new Set(), timer;
let alive=false;
function publish(obj){const s=JSON.stringify(obj);for(const c of clients){if(c.readyState===1){if(c.bufferedAmount>2*1024*1024)c.close(1013,'slow observer');else c.send(s);}}}
const server=http.createServer((req,res)=>{
 if(req.headers.host!==`127.0.0.1:${port}`||req.method!=='GET'){res.writeHead(403).end();return;}
 const u=new URL(req.url,origin);let rel=routes[u.pathname];
 if(u.pathname==='/trace-file'){try{const n=u.searchParams.get('name');if(!traceName(n||''))throw Error();const data=safeRead(trace,n);res.writeHead(200,{'Content-Type':'application/json','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}).end(JSON.stringify(data));}catch{res.writeHead(404).end();}return;}
 if(u.pathname.startsWith('/vs/')){const p=u.pathname.slice(4);if(!/^[\w./-]+$/.test(p)||p.split('/').includes('..')){res.writeHead(400).end();return;}rel='node_modules/monaco-editor/min/vs/'+p;}
 if(u.pathname==='/files'||u.pathname==='/file'){
  try{const base=path.join(work,'out');const allowed=new Set(['idea.json','review.json','ref.diff','feature_test.py','report.json','instruction.md','task.toml','harbor_validation.json','regression_calibration.json']);
   function scan(dir,depth=0){if(depth>4||!fs.existsSync(dir)||fs.lstatSync(dir).isSymbolicLink())return [];return fs.readdirSync(dir,{withFileTypes:true}).flatMap(e=>e.isSymbolicLink()?[]:e.isDirectory()?scan(path.join(dir,e.name),depth+1):e.isFile()&&allowed.has(e.name)?[path.relative(base,path.join(dir,e.name)).split(path.sep).join('/')]:[]).slice(0,500);}
   const files=[...scan(path.join(base,'candidates')),...scan(path.join(base,'tasks'))];let data=files;
   if(u.pathname==='/file'){const f=u.searchParams.get('name');if(!files.includes(f))throw Error('not allowed');data=safeRead(base,f,262144);}
   res.writeHead(200,{'Content-Type':'application/json','Cache-Control':'no-store'}).end(JSON.stringify(data));
  }catch{res.writeHead(404).end();}return;
 }
 if(!rel){res.writeHead(404).end();return;}const p=path.join(here,rel);const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.ttf':'font/ttf','.json':'application/json'}[path.extname(p)]||'application/octet-stream';
 fs.readFile(p,(err,data)=>{if(err){res.writeHead(404).end();return;}res.writeHead(200,{'Content-Type':mime,'X-Content-Type-Options':'nosniff','Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; worker-src 'self' blob:; connect-src 'self' ws://127.0.0.1:8877; frame-ancestors 'none'"}).end(data);});
});
const wss=new WebSocketServer({noServer:true,maxPayload:1024});server.on('upgrade',(req,socket,head)=>{if(req.headers.origin!==origin||req.headers.host!==`127.0.0.1:${port}`||req.url!=='/stream'){socket.destroy();return;}wss.handleUpgrade(req,socket,head,c=>wss.emit('connection',c));});
wss.on('connection',c=>{clients.add(c);c.send(JSON.stringify({type:'reset',data:history.join(''),exit,alive,events:eventHistory,runId}));c.on('close',()=>clients.delete(c));c.on('error',()=>clients.delete(c));c.on('message',()=>c.close(1008,'read only'));});
server.listen(port,'127.0.0.1',()=>{timer=setInterval(()=>{try{const events=tail.read();if(events.length){eventHistory.push(...events);eventHistory=eventHistory.slice(-400);publish({type:'events',events});}}catch{}},300);console.log(`Workspace: ${origin} (open in browser; terminal output may contain sensitive data)`);try{terminal=spawn(process.env.TF_PYTHON||'python',['-u','-m','tf.run_factory','--workdir',work,'--strict-validation',...args],{cwd:root,env:{...process.env,PYTHONUNBUFFERED:'1',TF_TRACE_DIR:trace,TF_EVIDENCE_DIR:evidence},cols:120,rows:35,name:'xterm-256color'});alive=true;}catch(e){exit={exitCode:null,error:String(e)};publish({type:'exit',data:exit});console.error(e);return;}terminal.onData(data=>{history.push(data);size+=data.length;while(size>1024*1024&&history.length)size-=history.shift().length;publish({type:'output',data});});terminal.onExit(e=>{alive=false;exit=e;publish({type:'exit',data:e});console.log('Pipeline exited',e);});});
function shutdown(code){clearInterval(timer);if(terminal&&exit===null)terminal.kill();for(const c of clients)c.terminate();server.close(()=>process.exit(code));}
process.on('SIGINT',()=>shutdown(130));process.on('SIGTERM',()=>shutdown(143));
server.on('error',e=>{console.error(e);process.exitCode=1;});
