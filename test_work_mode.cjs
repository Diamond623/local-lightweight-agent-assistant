const assert=require('node:assert/strict'),vm=require('node:vm');
const {context,node}=require('./test_chat_ui.cjs');
const run=s=>vm.runInContext(s,context);
async function waitFor(predicate){
 for(let i=0;i<30;i++){if(predicate())return;await new Promise(setImmediate)}
 assert.fail('Expected request did not arrive');
}
let sent;const rooms=[{id:7,title:'聊天草稿',conversation_mode:'chat',archived:0}];
const active={};let count=7;
const storage=new Map();context.sessionStorage={setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k)||null,removeItem:k=>storage.delete(k)};
run("currentAccountKey='test-account';supportsModeViews=true");
context.fetch=async(url,options)=>{
 const data=JSON.parse(options.body);
 if(url==='/api/sessions')return {ok:true,json:async()=>rooms.filter(r=>r.conversation_mode===data.conversation_mode&&r.archived===Number(data.archived===true))};
 if(url==='/api/new'){const room={id:++count,title:'新对话',conversation_mode:data.conversation_mode,archived:0};rooms.push(room);return {ok:true,json:async()=>room};}
 if(url==='/api/messages')return {ok:true,json:async()=>[]};
 if(url==='/api/active-session'){if(data.session)active[data.conversation_mode]=data.session;return {ok:true,json:async()=>({session:active[data.conversation_mode]})};}
 if(url==='/api/chat'){
  sent=data;let done=false;
  return {ok:true,body:{getReader:()=>({read:async()=>done?{done:true}:(done=true,{value:new TextEncoder().encode(JSON.stringify({type:'result',answer:'任务结果',agent_trace:{steps:['读取资料']}})+'\n'),done:false}),releaseLock(){}})}};
 }
 return {ok:true,json:async()=>[]};
};
(async()=>{
 node('input').value='保留的草稿';
 node('agent').checked=false;
 await Promise.all([node('workmode').onclick(),node('workmode').onclick()]);
 assert.equal(count,8,'A double click creates just one work conversation');
 assert.equal(run('workMode'),true);
 assert.equal(run('sidebarCollapsed'),true);
 assert.equal(node('agent').checked,true);
 assert.equal(node('agent').disabled,true);
 assert.equal(node('input').value,'');
 assert.equal(run('session'),8);
 assert.equal(run('sessionList.length'),1);
 node('input').value='独立的工作问题';
 await node('send').onclick();
 assert.equal(sent.work_mode,true);
 assert.equal(sent.agent,true);
 assert.equal(node('chat').children.at(-1)._agentPanel.open,true);
 await node('chatmode').onclick();
 assert.equal(run('workMode'),false);
 assert.equal(run('session'),7);
 assert.equal(node('input').value,'保留的草稿');
 node('input').value='新的聊天草稿';run('saveViewState()');
 await node('workmode').onclick();
 assert.equal(run('session'),8);
 assert.equal(node('input').value,'');
 await node('chatmode').onclick();
 assert.equal(node('input').value,'新的聊天草稿');
 assert.equal(run('sidebarCollapsed'),false);
 assert.equal(node('agent').checked,false);
 // A slow switch leaves the visible conversation editable until its replacement is ready.
 const respond=context.fetch;
 let finishHistory, newRequests=0;
 context.fetch=async(url,options)=>{
  const body=JSON.parse(options.body);
  if(url==='/api/new')newRequests++;
  if(url==='/api/messages'&&body.conversation_mode==='work')
   return new Promise(resolve=>{finishHistory=resolve});
  return respond(url,options);
 };
 node('chat').textContent='还在读的聊天';
 node('sessionfilter').value='我的筛选';
 run("attachedDoc={name:'未发的附件.txt'}");
 const switching=node('workmode').onclick();
 await waitFor(()=>finishHistory);
 assert.equal(run('workMode'),false);
 assert.equal(run('session'),7);
 assert.equal(node('sessionfilter').value,'我的筛选');
 assert.equal(node('chat').textContent,'还在读的聊天');
 await node('workmode').onclick();
 node('input').value='切换途中又写了一句';node('input').handlers.input();
 finishHistory({ok:false,json:async()=>({error:'测试读取失败'})});await switching;
 assert.equal(run('attachedDoc.name'),'未发的附件.txt');
 assert.equal(run('session'),7);assert.equal(node('send').disabled,false);
 assert.equal(node('sessionfilter').value,'我的筛选');
 assert.equal(node('chat').textContent,'还在读的聊天');
 assert.equal(node('input').value,'切换途中又写了一句');
 assert.match(node('hint').textContent,/测试读取失败/);
 finishHistory=null;
 const retry=node('workmode').onclick();
 await waitFor(()=>finishHistory);
 node('input').value='成功切换前的最后一句';node('input').handlers.input();
 finishHistory({ok:true,json:async()=>[{role:'user',content:'工作资料',image:'',sources:'[]'}]});await retry;
 assert.equal(run('session'),8);assert.equal(run('workMode'),true);
 assert.match(node('chat').textContent,/工作资料/);
 assert.equal(run('attachedDoc'),null);assert.equal(node('input').value,'');
 assert.equal(newRequests,0);
 context.fetch=respond;
 await node('chatmode').onclick();
 assert.equal(node('input').value,'成功切换前的最后一句');
 run("attached='fixture-image'");
 node('attachment').textContent='待发图片';
 node('sessionfilter').value='保留筛选';
 context.fetch=async(url,options)=>url==='/api/messages'?{ok:false,json:async()=>({error:'暂时无法读取'})}:respond(url,options);
 await node('workmode').onclick();
 assert.equal(run('workMode'),false);assert.equal(run('session'),7);
 assert.equal(node('input').value,'成功切换前的最后一句');assert.equal(node('sessionfilter').value,'保留筛选');
 assert.equal(run('attached'),'fixture-image');assert.equal(node('attachment').textContent,'待发图片');
 assert.equal(node('send').disabled,false);assert.match(node('hint').textContent,/暂时无法读取/);
 run('supportsModeViews=false');
 let calls=0;context.fetch=async()=>{calls++;throw Error('应在请求前提示重开')};
 await node('workmode').onclick();
 assert.equal(calls,0);assert.equal(run('session'),7);assert.match(node('hint').textContent,/重新打开/);

 const html=require('node:fs').readFileSync(require('node:path').join(__dirname,'index.html'),'utf8');
 const script=html.split('<script>')[1].split('</script>')[0];
 const boot=script.slice(script.lastIndexOf('(async()=>{try{const info='));
 const account='aurora-view:local:1';
 storage.set(account+':mode','work');
 storage.set(account+':work',JSON.stringify({session:8,draft:'刷新前的工作草稿'}));
 let accountId=1;const opened=[];
 context.fetch=async(url,options)=>{
  const body=JSON.parse(options.body);
  if(url==='/api/info')return {ok:true,json:async()=>({session_modes:true})};
  if(url==='/api/auth/state')return {ok:true,json:async()=>({user:{id:accountId}})};
  if(url==='/api/preferences')return {ok:true,json:async()=>({mode:'gemma',auto_start:false})};
  if(url==='/api/messages')opened.push(body.conversation_mode);
  return respond(url,options);
 };
 run("session=null;currentAccountKey=''");run(boot);
 await waitFor(()=>run('session===8&&!sessionLoading'));
 assert.equal(node('input').value,'刷新前的工作草稿');assert.deepEqual(opened,['work']);
 accountId=2;run("session=null;currentAccountKey=''");run(boot);
 await waitFor(()=>run('session===7&&!sessionLoading'));
 assert.equal(node('input').value,'');assert.deepEqual(opened,['work','chat']);
 rooms.find(room=>room.id===7).archived=1;
 rooms.push({id:20,title:'另一段聊天',conversation_mode:'chat',archived:0});
 node('input').value='归档草稿';run('saveViewState()');
 await run('openModeView(false)');
 assert.equal(run('session'),7);assert.equal(run('showArchived'),true);
 assert.equal(node('input').value,'归档草稿');
 const key=run('viewStorageKey()');
 const currentFetch=context.fetch;let failList=false;
 context.confirm=()=>true;
 context.fetch=async(url,options)=>{
  if(url==='/api/delete-session'){
   assert.equal(JSON.parse(options.body).session,7);
   rooms.splice(rooms.findIndex(room=>room.id===7),1);delete active.chat;failList=true;
   return {ok:true,json:async()=>({ok:true})};
  }
  if(url==='/api/sessions'&&failList)throw Error('临时断开');
  return currentFetch(url,options);
 };
 await node('delete').onclick();
 assert.equal(run('session'),null);assert.equal(node('send').disabled,true);
 assert.equal(node('input').readOnly,true);assert.equal(node('input').value,'');
 assert.equal(storage.has(key+':draft:7'),false);
 assert.match(node('chat').textContent,/已删除.*重新打开对话/);
 failList=false;await run('openModeView(false)');
 assert.equal(run('session'),20);assert.equal(run('showArchived'),false);
 assert.equal(node('input').value,'');
 console.log('Work mode passed: focus, agent request, visible task progress and restoration.');
})().catch(e=>{console.error(e);process.exitCode=1});
