const assert = require('node:assert/strict');
const {context, node} = require('./test_chat_ui.cjs');
let receive;
const encode = event => new TextEncoder().encode(JSON.stringify(event) + '\n');
context.fetch = async (url) => {
  if (url === '/api/chat') {
    return {ok: true, body: {getReader: () => ({
      read: () => new Promise(resolve => {receive = resolve;}),
      releaseLock() {}, async cancel() {}
    })}};
  }
  if (url === '/api/cancel') {
    receive({done: false, value: encode({type: 'error', message: '已停止', cancelled: true})});
    receive = null;
    return {ok: true, json: async () => ({cancelled: true})};
  }
  return {ok: true, json: async () => []};
};
async function ready() {
  for (let i = 0; !receive && i < 30; i++) await new Promise(resolve => setImmediate(resolve));
  assert.ok(receive);
}
async function emit(event) {
  await ready();
  const resolve = receive;
  receive = null;
  resolve({done: false, value: encode(event)});
  await new Promise(resolve => setImmediate(resolve));
}
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => {resolve = yes; reject = no;});
  return {promise, resolve, reject};
}
const nextTick = () => new Promise(resolve => setImmediate(resolve));
const json = data => ({ok: true, json: async () => data});
async function earlyStops() {
  const location = deferred(), headers = deferred(), oldCancel = deferred(), sidebar = deferred();
  const streams = [], calls = [];
  context.window.webkit = {messageHandlers: {auroraLocation: {postMessage: () => location.promise}}};
  context.fetch = async (url, options) => {
    const body = JSON.parse(options.body);
    calls.push({url, body});
    if (url === '/api/chat') {
      const chunk = deferred();
      streams.push(chunk);
      if (streams.length === 1) await headers.promise;
      let read = false;
      return {ok: true, body: {getReader: () => ({
        read() {
          if (read) return Promise.resolve({done: true});
          read = true;
          return chunk.promise.then(event => ({done: false, value: encode(event)}));
        },
        releaseLock() {}, async cancel() {}
      })}};
    }
    if (url === '/api/cancel') return oldCancel.promise;
    if (url === '/api/sessions') return sidebar.promise;
    throw Error('Unexpected route: ' + url);
  };
  node('input').value = '附近的餐厅';
  node('online').checked = true;
  const locating = node('send').onclick();
  assert.match(node('chat').children.at(-1)._statusElement.textContent, /获取本次位置/);
  await node('stop').onclick();
  await nextTick();
  assert.equal(node('send').disabled, false, 'Stopping location must release the composer immediately');
  await locating;
  assert.equal(node('input').value, '附近的餐厅');
  location.resolve({city: '虚构城市'});
  await nextTick();
  assert.equal(calls.length, 0, 'A late location must not send the stopped question');

  node('input').value = '第一问';
  const first = node('send').onclick();
  await node('stop').onclick();
  await node('stop').onclick();
  assert.deepEqual(calls.map(c => c.url), ['/api/chat']);
  headers.resolve();
  await nextTick();
  assert.deepEqual(calls.map(c => c.url), ['/api/chat', '/api/cancel']);
  assert.deepEqual(calls[1].body, {request: calls[0].body.request, session: calls[0].body.session});
  streams[0].resolve({type: 'error', message: '已停止', cancelled: true});
  await first;

  node('input').value = '第二问';
  const second = node('send').onclick();
  await nextTick();
  const secondReply = node('chat').children.at(-1);
  oldCancel.reject(Error('迟到的上一轮网络错误'));
  await nextTick();
  assert.equal(secondReply._statusElement.textContent, '正在准备回答…');
  assert.equal(node('stop').disabled, false);
  streams[1].resolve({type: 'result', answer: '第二个答案', sources: []});
  await nextTick();
  assert.equal(secondReply._rawText, '第二个答案');
  node('input').value='第三问';node('input').handlers.input();
  assert.equal(node('send').disabled, false, 'A sidebar refresh must not hold the composer');
  assert.equal(node('stop').hidden, true);
  sidebar.resolve(json([]));
  await second;
}
const watchdog = setTimeout(() => {throw Error('The chat controls did not settle');}, 5000);
(async () => {
  node('input').value = '请解释一下';
  const request = node('send').onclick();
  await ready();
  const reply = node('chat').children.at(-1);
  assert.equal(reply.children[0].textContent, 'Aurora');
  assert.equal(reply.children[1], reply._statusElement);
  assert.equal(reply._statusElement.hidden, false);
  assert.equal(reply._actionsElement.hidden, true);
  await emit({type: 'status', message: '模型正在思考，等待正文…'});
  assert.match(reply._statusElement.textContent, /正在思考/);
  assert.doesNotMatch(node('hint').textContent, /正在思考/);
  await emit({type: 'delta', text: '答案'});
  assert.equal(reply._statusElement.hidden, true);
  assert.equal(reply._actionsElement.hidden, false);
  await emit({type: 'result', answer: '答案', sources: []});
  await ready();
  receive({done: true});
  receive = null;
  await request;
  assert.equal(reply._statusElement.hidden, true);
  assert.equal(reply._statusElement.textContent, '');
  assert.equal(node('stop').hidden, true);

  node('input').value = '再解释一下';
  const stopped = node('send').onclick();
  await ready();
  const second = node('chat').children.at(-1);
  await emit({type: 'status', message: '正在思考…'});
  await node('stop').onclick();
  await stopped;
  assert.equal(second._statusElement.hidden, true);
  assert.match(second._rawText, /已停止/);

  node('input').value = '会出错的问题';
  const failed = node('send').onclick();
  await ready();
  const third = node('chat').children.at(-1);
  await emit({type: 'error', message: '测试连接失败'});
  await failed;
  assert.equal(third._statusElement.hidden, true);
  assert.match(third._rawText, /测试连接失败/);
  await earlyStops();
  let delivered=false;
  context.fetch=async url=>url==='/api/chat'?{ok:true,body:{getReader:()=>({
    async read(){if(delivered)throw Error('连接尾部断开');delivered=true;return {done:false,value:encode({type:'result',answer:'已保存的完整回复'})}},
    async cancel(){},releaseLock(){}
  })}}:json([]);
  node('input').value='确认末尾断流';
  await node('send').onclick();
  assert.equal(node('chat').children.at(-1)._rawText,'已保存的完整回复');
  assert.equal(node('input').value,'');
  context.fetch = async url => url === '/api/chat'
    ? {ok: true, text: async () => JSON.stringify({type: 'result', answer: '完整回复'}) + '\n'}
    : json([]);
  node('input').value = '测试兼容读取';
  await node('send').onclick();
  assert.equal(node('chat').children.at(-1)._rawText, '完整回复');
  console.log('Reply status and stop passed, including pending location, delayed headers and stale cancellation.');
})().catch(error => {console.error(error); process.exitCode = 1;}).finally(() => clearTimeout(watchdog));
