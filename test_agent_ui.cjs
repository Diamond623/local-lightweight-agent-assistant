const assert=require('node:assert/strict'),vm=require('node:vm');
const {context,node,all}=require('./test_chat_ui.cjs');
const trace={plan:['读取预算','核对金额'],status:'ready',steps:['计算：18*3 = 54'],trace:[{tool:'calculate',status:'completed',input:'18*3',summary:'计算：18*3 = 54'}]};
let events,afterStep;
context.fetch=async(url,options)=>{
 if(url==='/api/sessions')return {ok:true,json:async()=>[{id:9,title:'预算'}]};
 if(url==='/api/messages')return {ok:true,json:async()=>[{role:'assistant',content:'结果是54。',image:'',sources:'[]',agent_trace:JSON.stringify(trace)}]};
 if(url==='/api/chat'){
  assert.equal(JSON.parse(options.body).agent,true);
  let i=0;return {ok:true,body:{getReader:()=>({async read(){
   if(i>0&&events[i-1].type==='agent_step')afterStep?.(i,node('chat').children.at(-1)._agentPanel);
   return i<events.length?{value:new TextEncoder().encode(JSON.stringify(events[i++])+'\n'),done:false}:{done:true};
  },releaseLock(){},async cancel(){}})}};
 }
 return {ok:true,json:async()=>({})};
};
(async()=>{
 const step={type:'agent_step',step:trace.trace[0]},result={type:'result',answer:'结果是54。',sources:[],agent_trace:trace};
 events=[step,result];afterStep=(_i,panel)=>assert.match(panel.textContent,/Agent 执行中.*已完成.*54/s);
 vm.runInContext('session=9',context);node('agent').checked=true;node('input').value='每本18元买3本';await node('send').onclick();
 assert.match(node('chat').textContent,/Agent 执行记录/);
 assert.equal(all(node('chat')).filter(x=>x.className==='agent-panel').length,1);
 assert.equal(node('chat').children.at(-1)._agentPanel.open,false,'Chat mode folds the finished record by default');
 vm.runInContext('applyWorkMode(true)',context);
 let foldedPanel;
 events=[step,{type:'agent_step',step:{summary:'核对完成',status:'completed'}},result];
 afterStep=(index,panel)=>{
  if(index===1){
   assert.equal(panel.open,true);foldedPanel=panel;
   panel.children[0].handlers.click();panel.open=false;
  }else{
   assert.equal(panel,foldedPanel);assert.equal(panel.open,false);
   assert.match(panel.textContent,/核对完成/);
  }
 };
 node('input').value='请在工作模式核对';await node('send').onclick();
 assert.equal(node('chat').children.at(-1)._agentPanel,foldedPanel);
 assert.equal(foldedPanel.open,false);assert.equal(foldedPanel.children[0].textContent,'Agent 执行记录');
 afterStep=null;events=[step,{type:'result',answer:'已处理'}];
 node('input').value='只返回最终答复';await node('send').onclick();
 const noFinalTrace=node('chat').children.at(-1)._agentPanel;
 assert.equal(noFinalTrace.open,true);assert.match(noFinalTrace.textContent,/Agent 执行记录.*54/s);
 for(const [problem,title] of [[{type:'error',message:'已停止',cancelled:true},'Agent 已停止'],[{type:'error',message:'工具掉线'},'Agent 本轮未完成']]){
  events=[step,problem];node('input').value='测试中断';await node('send').onclick();
  const panel=node('chat').children.at(-1)._agentPanel;
  assert.equal(panel.children[0].textContent,title);assert.match(panel.textContent,/已完成.*54/);
 }
 vm.runInContext('applyWorkMode(false)',context);
 await vm.runInContext('load(9)',context);
 assert.match(node('chat').textContent,/计划（模型提出）.*读取预算/s);
 assert.match(node('chat').textContent,/已完成.*54/s);
 const bubble=node('chat').children[0];context.testBubble=bubble;
 vm.runInContext('renderAgentTrace(testBubble,{trace:[{status:"error",summary:"<script>bad()</script>"}],status:"limit"})',context);
 assert.equal(all(bubble).some(x=>x.tagName==='SCRIPT'),false);
 assert.match(bubble.textContent,/失败.*<script>/s);assert.match(bubble.textContent,/步数上限/);
 console.log('Agent UI checks passed for progress, folding, completion, interruption and history.');
})().catch(e=>{console.error(e);process.exitCode=1});
