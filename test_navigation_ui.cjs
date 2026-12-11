const assert=require('node:assert/strict'),vm=require('node:vm');
const {context,node}=require('./test_chat_ui.cjs');
const run=code=>vm.runInContext(code,context);
const pending=new Map();let listFails=false,chatCalls=0;
context.fetch=async(url,options)=>{
 const data=JSON.parse(options.body);
 if(url==='/api/messages')return new Promise(resolve=>pending.set(data.session,resolve));
 if(url==='/api/sessions'){if(listFails)throw Error('列表暂时不可用');return {ok:true,json:async()=>[]};}
 if(url==='/api/chat'){chatCalls++;return {ok:true,body:{getReader:()=>{
  let sent=false;return {read:async()=>sent?{done:true}:(sent=true,{done:false,value:new TextEncoder().encode(JSON.stringify({type:'result',answer:'已保存的完整回答',sources:[]})+'\n')}),releaseLock(){},async cancel(){}};
 }}};}
 return {ok:true,json:async()=>({})};
};
const resolve=(id,text)=>pending.get(id)({ok:true,json:async()=>[{role:'user',content:text,image:'',sources:'[]'}]});
async function testArchiveNavigationAndRename(){
 const previous=context.fetch,requests=[];
 context.fetch=(url,options)=>new Promise(resolve=>{
  requests.push({url,body:JSON.parse(options.body),ok:data=>resolve({ok:true,json:async()=>data}),fail:message=>resolve({ok:false,json:async()=>({error:message})})});
 });
 try{
  const recent=[{id:12,title:'正在写的对话',archived:0}],archived=[{id:9,title:'旧笔记',archived:1}];
  context.recentFixture=recent;
  run('session=12;showArchived=false;sessionList=recentFixture;updateArchiveView();renderSessions()');
  const chat=node('chat').textContent;
  node('input').value='保留我的草稿';
  const failed=node('archiveview').onclick();
  assert.equal(requests[0].body.archived,true);
  assert.equal(node('sessionlabel').textContent,'最近对话');assert.equal(node('sessions').textContent.includes('正在写的对话'),true);
  requests.shift().fail('无法读取列表');await failed;
  assert.equal(node('archiveview').textContent,'已归档');assert.equal(run('showArchived'),false);
  assert.match(node('sessionlistfeedback').textContent,/无法读取/);
  assert.equal(node('chat').textContent,chat);assert.equal(node('input').value,'保留我的草稿');

  const late=node('archiveview').onclick(),outdated=requests.shift();
  assert.equal(node('archiveview').textContent,'取消切换');
  await node('archiveview').onclick();
  assert.equal(requests.length,0);assert.equal(run('showArchived'),false);
  const next=node('archiveview').onclick();requests.shift().ok(archived);await next;
  assert.equal(node('sessionlabel').textContent,'已归档');assert.match(node('sessions').textContent,/旧笔记/);
  outdated.ok([{id:8,title:'过时的列表',archived:1}]);await late;
  assert.match(node('sessions').textContent,/旧笔记/);assert.doesNotMatch(node('sessions').textContent,/过时/);
  assert.equal(node('sessionlistfeedback').textContent,'');
  const returning=node('archiveview').onclick(),staleError=requests.shift();
  await node('archiveview').onclick();staleError.fail('过期请求');await returning;
  assert.equal(node('sessionlistfeedback').textContent,'');assert.equal(run('showArchived'),true);

  node('rename').onclick();assert.equal(node('renametitle').value,'正在写的对话');
  node('renametitle').value='  改过的名称  ';
  const denied=node('saverename').onclick();requests.shift().fail('名称保存失败');await denied;
  assert.equal(node('renamedialog').open,true);assert.equal(node('renamefeedback').textContent,'名称保存失败');
  assert.equal(node('conversationTitle').textContent,'正在写的对话');assert.equal(node('chat').textContent,chat);
  const saved=node('saverename').onclick(),rename=requests.shift();
  assert.equal(rename.body.session,12);assert.equal(rename.body.title,'改过的名称');rename.ok({ok:true});
  await new Promise(setImmediate);
  assert.equal(node('renamedialog').open,false);assert.equal(node('conversationTitle').textContent,'改过的名称');
  const refresh=requests.shift();assert.equal(refresh.url,'/api/sessions');assert.equal(refresh.body.archived,true);
  refresh.fail('暂时无法刷新');await saved;
  assert.match(node('sessionlistfeedback').textContent,/名称已保存/);assert.match(node('sessions').textContent,/旧笔记/);
  assert.equal(node('conversationTitle').textContent,'改过的名称');assert.equal(node('input').value,'保留我的草稿');
 }finally{context.fetch=previous;delete context.recentFixture;}
}
async function testCreatingSession(){
 const previousFetch=context.fetch;
 let respond,createCalls=0,projectCreates=0;
 context.fetch=(url,options)=>{
  if(url==='/api/new')createCalls++;
  else if(url==='/api/projects'&&JSON.parse(options.body).action==='new-chat')projectCreates++;
  else return previousFetch(url,options);
  return new Promise(resolve=>{respond=resolve});
 };
 try{
  run("sessionList=[{id:12,title:'当前对话'},{id:88,title:'另一段对话'}];renderSessions()");
  node('input').value='当前对话的草稿';
  const creating=node('new').onclick();
  assert.equal(node('send').disabled,true,'Lock the composer before the server assigns the new ID');
  assert.equal(node('new').disabled,true);
  const duplicate=node('new').onclick();
  assert.equal(createCalls,1);await duplicate;await node('send').onclick();
  node('sessions').children[1].children[0].onclick();
  assert.equal(chatCalls,0);assert.equal(pending.has(88),false);
  const other=run('load(88)');assert.equal(pending.has(88),false);
  await assert.rejects(other,/稍后/);
  await assert.rejects(run("acceptAttachment({name:'draft.txt',size:8})"),/稍后/);
  respond({ok:false,json:async()=>({error:'新建失败'})});await creating;
  assert.equal(run('session'),12);assert.equal(node('input').value,'当前对话的草稿');
  assert.equal(node('send').disabled,false);assert.equal(node('new').disabled,false);
  const retry=node('new').onclick();assert.equal(createCalls,2);
  respond({ok:true,json:async()=>({id:14})});
  await new Promise(resolve=>setImmediate(resolve));
  assert.ok(pending.has(14));assert.equal(node('send').disabled,true);
  const duplicateLoad=node('new').onclick();assert.equal(createCalls,2);await duplicateLoad;
  resolve(14,'新建的对话');await retry;
  assert.equal(run('session'),14);assert.equal(node('send').disabled,true);assert.equal(node('new').disabled,false);
  run('selectedProject=1;projectControls()');
  const projectChat=node('projectnewchat').onclick();
  assert.equal(projectCreates,1);assert.equal(node('new').disabled,true);
  const ordinaryChat=node('new').onclick();assert.equal(createCalls,2);await ordinaryChat;
  respond({ok:true,json:async()=>({id:15})});
  await new Promise(resolve=>setImmediate(resolve));assert.ok(pending.has(15));
  resolve(15,'项目对话');await projectChat;
  assert.equal(run('session'),15);assert.equal(node('agent').checked,true);assert.equal(node('send').disabled,true);
 }finally{context.fetch=previousFetch}
}
async function testActiveSessionWrites(){
 const previousFetch=context.fetch,previousAccount=run('currentAccountKey');
 const writes=[],reads=[],pendingWrites=new Map();
 const tick=()=>new Promise(setImmediate),ok=value=>({ok:true,json:async()=>value});
 context.fetch=async(url,options)=>{
  const data=JSON.parse(options.body);
  if(url==='/api/messages'){
   reads.push(data.session);
   return ok([{role:'user',content:'历史 '+data.session,image:'',sources:'[]'}]);
  }
  if(url==='/api/active-session'&&data.session){
   writes.push([data.session,data.conversation_mode]);
   return new Promise((resolve,reject)=>pendingWrites.set(data.session,{complete:()=>resolve(ok({})),reject}));
  }
  return ok([]);
 };
 try{
  run("currentAccountKey='user-one'");
  const first=run('load(81)');await tick();
  const second=run('load(82)');await tick();
  assert.deepEqual(reads,[81,82]);
  assert.match(node('chat').textContent,/历史 82/);
  assert.deepEqual(writes,[[81,'chat']],'A slow save must not be overtaken by a later save in the same mode');
  const work=run('saveActiveSession(90,true)');
  assert.deepEqual(writes.at(-1),[90,'work'],'Independent modes can save immediately');
  pendingWrites.get(90).complete();await work;
  pendingWrites.get(81).reject(Error('临时无法保存'));await first;await tick();
  assert.deepEqual(writes.at(-1),[82,'chat']);
  pendingWrites.get(82).complete();await second;

  const old=run('saveActiveSession(83,false)'),queued=run('saveActiveSession(84,false)');
  run("currentAccountKey='user-two'");const fresh=run('saveActiveSession(93,false)');
  assert.deepEqual(writes.at(-1),[93,'chat']);
  pendingWrites.get(93).complete();await fresh;
  pendingWrites.get(83).complete();await Promise.all([old,queued]);
  assert.equal(pendingWrites.has(84),false,'Never submit an old selection with the new account');
 }finally{context.fetch=previousFetch;context.previousAccount=previousAccount;run('currentAccountKey=previousAccount');delete context.previousAccount;}
}
(async()=>{
 const a=run('load(11)'),b=run('load(12)');
 node('input').value='加载时不能发出的草稿';await node('send').onclick();
 assert.equal(chatCalls,0,'Do not send into a conversation still loading');
 resolve(12,'新对话');await b;resolve(11,'过时对话');await a;
 assert.equal(run('session'),12);assert.match(node('chat').textContent,/新对话/);assert.doesNotMatch(node('chat').textContent,/过时对话/);
 assert.equal(node('send').disabled,true,'Newly opened empty drafts cannot send');
 node('input').value='当前窗口的新草稿';node('input').handlers.input();
 assert.equal(node('send').disabled,false);
 const failed=run('load(13)');pending.get(13)({ok:false,json:async()=>({error:'读取失败'})});
 await assert.rejects(failed,/读取失败/);assert.equal(run('session'),12);assert.match(node('chat').textContent,/新对话/);
 assert.equal(node('send').disabled,false);
 await testCreatingSession();
 listFails=true;node('input').value='正常问题';await node('send').onclick();
 assert.match(node('chat').textContent,/已保存的完整回答/);
 assert.doesNotMatch(node('chat').textContent,/本轮未完成/);
 assert.equal(node('input').value,'','A saved question must not become a retry draft');
 assert.match(node('hint').textContent,/已保存.*列表/);
 const storage=new Map();context.sessionStorage={setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k)||null};
 run("currentAccountKey='aurora-view:local:1';session=12");node('input').value='返回后保留的草稿';run('saveViewState()');
 assert.equal(JSON.parse(storage.get('aurora-view:local:1')).session,12);
 assert.equal(JSON.parse(storage.get('aurora-view:local:1')).draft,'返回后保留的草稿');
 run("currentAccountKey='aurora-view:local:2'");assert.equal(run('readViewState().draft'),undefined,'Drafts remain account scoped');
 assert.match(require('node:fs').readFileSync(require('node:path').join(__dirname,'admin.html'),'utf8'),/id="backtochat" href="\/"/);
 // Invalid persisted state must not break startup restoration.
 for(const raw of ['null','[]','42','"bad"','{broken']){storage.set('aurora-view:local:2',raw);assert.equal(run('JSON.stringify(readViewState())'),'{}');}
 // A narrow drawer must close on resize, then restore the desktop choice.
 run('desktopSidebarCollapsed=false;syncSidebarViewport(true)');assert.equal(node('sidebarToggle').ariaExpanded,'false');
 run('syncSidebarViewport(false)');assert.equal(node('sidebarToggle').ariaExpanded,'true');
 run('desktopSidebarCollapsed=true;syncSidebarViewport(true);syncSidebarViewport(false)');assert.equal(node('sidebarToggle').ariaExpanded,'false');
 // The narrow overlay owns keyboard focus. A native dialog and a session menu get Escape first.
 const sidebar=node('sidebar'),main=node('main'),menu=node('sessionmenu'),doc=context.document;
 const ids=['brandmotion','new','projects','sessionfilter','settingsbutton'],controls=ids.map(node);
 const originalQuery=doc.querySelector,oldActive=doc.activeElement,oldFocus=new Map();
 const oldHidden=menu.hidden;
 let modal=false;
 try{
  doc.querySelector=selector=>selector==='dialog[open]'?(modal?node('settingsdialog'):null):originalQuery(selector);
  sidebar.contains=el=>controls.includes(el);
  sidebar.querySelectorAll=()=>controls.filter(el=>!el.disabled);
  for(const el of [...controls,node('sidebarToggle')]){
   oldFocus.set(el,el.focus);el.focus=()=>{doc.activeElement=el};el.tabIndex=0;el.getClientRects=()=>[{}];
  }
  menu.hidden=true;
  run('syncSidebarViewport(true)');node('sidebarToggle').onclick();
  assert.equal(main.inert,true);assert.equal(doc.activeElement,node('new'));
  const key=(key,shiftKey=false)=>{
   const event={key,shiftKey,preventDefault(){this.defaultPrevented=true}};
   context.testSidebarKey=event;run('handleSidebarKey(testSidebarKey)');return !!event.defaultPrevented;
  };
  node('settingsbutton').focus();assert.equal(key('Tab'),true);assert.equal(doc.activeElement,node('brandmotion'));
  assert.equal(key('Tab',true),true);assert.equal(doc.activeElement,node('settingsbutton'));
  modal=true;assert.equal(key('Escape'),false);assert.equal(main.inert,true);
  modal=false;menu.hidden=false;assert.equal(key('Escape'),false);assert.equal(main.inert,true);
  menu.hidden=true;assert.equal(key('Escape'),true);assert.equal(main.inert,false);
  assert.equal(doc.activeElement,node('sidebarToggle'));
  node('sidebarToggle').onclick();run('desktopSidebarCollapsed=false;syncSidebarViewport(false)');
  assert.equal(main.inert,false);assert.equal(node('sidebarToggle').ariaExpanded,'true');
 }finally{
  for(const [el,focus] of oldFocus){el.focus=focus;delete el.tabIndex;delete el.getClientRects}
  delete sidebar.contains;delete sidebar.querySelectorAll;delete context.testSidebarKey;
  doc.querySelector=originalQuery;doc.activeElement=oldActive;menu.hidden=oldHidden;
 }
 // Pause preference survives rebuilt welcome panels and stays account scoped.
 context.localStorage={setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k)||null};
 const panel=run('createWelcomePanel()');panel.children[0].children[0].onclick();assert.match(panel.className,/stellar-paused/);
 const rebuilt=run('createWelcomePanel()');assert.match(rebuilt.className,/stellar-paused/);assert.equal(rebuilt.children[0].children[0].title,'继续星轨');
 run("currentAccountKey='aurora-view:local:3'");assert.doesNotMatch(run('createWelcomePanel()').className,/stellar-paused/);
 context.localStorage={getItem(){throw Error('storage blocked')},setItem(){throw Error('storage blocked')}};
 const blocked=run('createWelcomePanel()');blocked.children[0].children[0].onclick();assert.match(blocked.className,/stellar-paused/);
 // Right-click targets the clicked card, without switching the active chat.
 const menuCalls=[];context.fetch=async(url,options)=>{const data=JSON.parse(options.body);menuCalls.push({url,data});return {ok:true,json:async()=>url==='/api/sessions'?[{id:12,title:'当前',archived:0},{id:99,title:'另一段',archived:0}]:{ok:true}}};
 run("session=12;sessionList=[{id:12,title:'当前',archived:0},{id:99,title:'另一段',archived:0}];renderSessions()");
 const row=node('sessions').children[1];row.oncontextmenu({preventDefault(){},clientX:30,clientY:40});
 node('menurename').onclick();node('renametitle').value='新名称';await node('saverename').onclick();
 assert.equal(menuCalls.find(x=>x.url==='/api/rename-session').data.session,99);assert.equal(run('session'),12);
 row.oncontextmenu({preventDefault(){},clientX:30,clientY:40});await node('menuarchive').onclick();
 assert.equal(menuCalls.find(x=>x.url==='/api/archive-session').data.session,99);assert.equal(menuCalls.find(x=>x.url==='/api/archive-session').data.archived,true);
 run("openSessionMenu({id:99,title:'归档',archived:1},{preventDefault(){},clientX:30,clientY:40},null)");await node('menuarchive').onclick();assert.equal(menuCalls.filter(x=>x.url==='/api/archive-session').at(-1).data.archived,false);
 await testArchiveNavigationAndRename();
 run("openSettingsPage('memdialog')");assert.equal(node('settingsdialog').open,true);assert.equal(node('memdialog').open,true);assert.equal(node('resourcedialog').open,false);
 run("openSettingsPage('resourcedialog')");assert.equal(node('memdialog').open,false);assert.equal(node('resourcedialog').open,true);node('closesettings').onclick();assert.equal(node('resourcedialog').open,false);
 // Brand and welcome graphic must operate the same pause state.
 context.localStorage={setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k)||null};run("currentAccountKey='aurora-view:local:7'");
 const emblemPanel=run('createWelcomePanel()');node('chat').replaceChildren(emblemPanel);
 emblemPanel.children[0].children[0].onclick();assert.match(emblemPanel.className,/stellar-paused/);
 node('brandmotion').onclick();assert.doesNotMatch(emblemPanel.className,/stellar-paused/);assert.doesNotMatch(context.document.body.className,/stellar-paused/);
 node('brandmotion').onclick();assert.match(emblemPanel.className,/stellar-paused/);
 // Attachment and permission menus are mutually exclusive, dismissible, and preserve focus.
 node('tooloptions').open=true;node('attachoptions').open=true;node('attachoptions').handlers.toggle();
 assert.equal(node('tooloptions').open,false);assert.equal(node('attachoptions').open,true);
 node('tooloptions').open=true;node('tooloptions').handlers.toggle();assert.equal(node('attachoptions').open,false);
 let focusCount=0;node('toolsummary').focus=()=>focusCount++;run('closeComposerMenus(true)');
 assert.equal(node('tooloptions').open,false);assert.equal(focusCount,1);
 let imageClicks=0,documentClicks=0;node('file').click=()=>imageClicks++;node('docfile').click=()=>documentClicks++;
 node('attachoptions').open=true;node('attach').onclick();assert.equal(imageClicks,1);assert.equal(node('attachoptions').open,false);
 node('attachoptions').open=true;node('attachdoc').onclick();assert.equal(documentClicks,1);assert.equal(node('attachoptions').open,false);
 await testActiveSessionWrites();
 console.log('Navigation regression checks passed: conversation creation races, failure recovery, out-of-order loads, ordered session saves and saved reply with sidebar failure.');
})().catch(e=>{console.error(e);process.exitCode=1});
