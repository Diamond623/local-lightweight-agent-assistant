const assert = require('node:assert/strict');
const vm = require('node:vm');
const {context, node} = require('./test_chat_ui.cjs');

const run = code => vm.runInContext(code, context);
const tick = () => new Promise(setImmediate);
async function until(check, message) {
  for (let i = 0; i < 60; i++) {
    if (check()) return;
    await tick();
  }
  assert.fail(message);
}

const rooms = [
  {id: 7, title: '聊天笔记', conversation_mode: 'chat', archived: 0},
  {id: 8, title: '工作甲', conversation_mode: 'work', archived: 0},
  {id: 9, title: '工作乙', conversation_mode: 'work', archived: 0}
];
const message = (role, content) => ({role, content, image: '', sources: '[]'});
const history = new Map(rooms.map(room => [room.id, [message('user', room.title + '的旧消息')]]));
const saved = new Map();
const activeRoom = {chat: 7, work: 8};
const requests = [];
const cancelled = [];
let holdHistory = null;
const json = value => ({ok: true, json: async () => value});
context.sessionStorage = {
  getItem: key => saved.get(key) ?? null,
  setItem: (key, value) => saved.set(key, value),
  removeItem: key => saved.delete(key)
};

context.fetch = async (url, options) => {
  const data = JSON.parse(options.body);
  switch (url) {
    case '/api/sessions':
      return json(rooms.filter(room => room.conversation_mode === data.conversation_mode && !data.archived));
    case '/api/new': {
      const room = {id: 10, title: '新对话', conversation_mode: data.conversation_mode, archived: 0};
      rooms.push(room);
      history.set(room.id, []);
      return json(room);
    }
    case '/api/active-session':
      if (data.session) activeRoom[data.conversation_mode] = data.session;
      return json({session: activeRoom[data.conversation_mode]});
    case '/api/messages': {
      const snapshot = history.get(data.session).slice();
      if (holdHistory?.session === data.session) {
        return new Promise(resolve => {
          holdHistory.release = () => {holdHistory = null; resolve(json(snapshot));};
        });
      }
      return json(snapshot);
    }
    case '/api/chat': {
      let writer;
      const body = new ReadableStream({start(controller) {writer = controller;}});
      const emit = event => writer.enqueue(new TextEncoder().encode(JSON.stringify(event) + '\n'));
      requests.push({
        data, emit,
        complete(answer) {
          history.get(data.session).push(message('user', data.text), message('assistant', answer));
          emit({type: 'result', answer, sources: []});
          writer.close();
        },
        fail(reason, stopped = false) {
          emit({type: 'error', message: reason, cancelled: stopped});
          writer.close();
        }
      });
      return {ok: true, body};
    }
    case '/api/cancel': {
      cancelled.push(data);
      const turn = requests.find(turn => turn.data.request === data.request && turn.data.session === data.session);
      assert.ok(turn, 'Stop must address a specific, existing request in its original conversation');
      turn.fail('已停止', true);
      return json({cancelled: true});
    }
    default:
      return json({});
  }
};

function type(text) {
  node('input').value = text;
  node('input').handlers.input();
}

async function visit(id) {
  const room = rooms.find(room => room.id === id);
  const button = node('sessions').children.map(row => row.children[0]).find(b => b.title === room.title);
  assert.ok(button, 'Missing conversation button for ' + room.title);
  assert.ok(!button.disabled, 'Conversation button disabled for ' + room.title);
  button.onclick();
  await until(() => run('session') === id && !run('sessionLoading'), '无法在任务运行时切换到' + room.title);
}

function start(text) {
  type(text);
  assert.ok(!node('send').disabled && !node('send').hidden, 'Owner must be able to start a reply');
  return node('send').onclick();
}

function visibleMessages(role) {
  return node('chat').children.filter(child => child.className === 'message ' + role).map(child => child._rawText);
}

async function main() {
  run("currentAccountKey='background-test';supportsModeViews=true");
  await run('openModeView(false)');
  await node('workmode').onclick();
  assert.equal(run('session'), 8);
  const pending = start('甲的第一问');
  await until(() => requests.length === 1, 'First request never reached the server');
  const first = requests[0];
  first.emit({type: 'delta', text: '甲的部分回答'});
  await until(() => node('chat').textContent.includes('甲的部分回答'), 'Missing initial stream');

  await visit(9);
  type('乙待发送的草稿');
  assert.ok(node('stop').hidden || node('stop').disabled, '乙不能停止甲的生成');
  first.emit({type: 'delta', text: '，后台补充'});
  await tick();
  assert.doesNotMatch(node('chat').textContent, /甲的第一问|甲的部分回答|后台补充/);
  await visit(8);
  assert.deepEqual(visibleMessages('assistant'), ['甲的部分回答，后台补充']);
  assert.equal(visibleMessages('user').filter(text => text === '甲的第一问').length, 1);
  assert.ok(!node('stop').hidden && !node('stop').disabled);

  await visit(9);
  first.complete('甲的最终答案');
  await pending;
  assert.equal(node('input').value, '乙待发送的草稿');
  assert.doesNotMatch(node('chat').textContent, /甲的最终答案/);
  await visit(8);
  assert.deepEqual(visibleMessages('assistant'), ['甲的最终答案']);
  assert.equal(visibleMessages('user').filter(text => text === '甲的第一问').length, 1);

  const failing = start('甲的失败问题');
  await until(() => requests.length === 2, 'Second request never started');
  await visit(9);
  assert.equal(node('input').value, '乙待发送的草稿');
  type('');
  requests[1].fail('模拟的断流');
  await failing;
  assert.equal(node('input').value, '', '后台出错时不能把原问题填进另一段对话的空输入框');
  assert.doesNotMatch(node('chat').textContent, /模拟的断流|甲的失败问题/);
  await visit(8);
  assert.match(node('chat').textContent, /模拟的断流/);
  assert.equal(node('input').value, '甲的失败问题');

  let locate;
  context.window.webkit = {messageHandlers: {auroraLocation: {postMessage: () => new Promise(resolve => {locate = resolve;})}}};
  node('online').checked = true;
  const locating = start('附近的餐厅');
  await until(() => typeof locate === 'function', 'Location request did not start');
  assert.equal(node('chatmode').disabled, false, '工作模式运行中应能查看普通聊天');
  await node('chatmode').onclick();
  assert.equal(run('session'), 7);
  type('普通聊天的新草稿');
  locate({city: '测试区'});
  await until(() => requests.length === 3, 'Background request never reached the server');
  const third = requests[2].data;
  assert.equal(third.session, 8);
  assert.equal(third.work_mode, true);
  assert.equal(third.conversation_mode, 'work');
  assert.equal(third.agent, true);
  assert.equal(third.current_city, '测试区');
  assert.ok(node('stop').hidden || node('stop').disabled);
  await node('workmode').onclick();
  assert.equal(run('session'), 8);
  await node('stop').onclick();
  await locating;
  assert.equal(cancelled.length, 1);
  assert.equal(cancelled[0].request, third.request);
  assert.equal(cancelled[0].session, 8);
  assert.match(node('chat').textContent, /已停止/);
  await node('chatmode').onclick();
  assert.equal(node('input').value, '普通聊天的新草稿');
  assert.doesNotMatch(node('chat').textContent, /已停止|模拟的断流|甲的最终答案/);

  // The server may take its history snapshot just before a streaming result is committed.
  const racing = start('历史载入时完成的问题');
  await until(() => requests.length === 4, 'Fourth request never started');
  await node('workmode').onclick();
  holdHistory = {session: 7};
  const returning = node('chatmode').onclick();
  await until(() => !!holdHistory.release || run('session') === 7, '无法切回即将完成的对话');
  requests[3].complete('在切回途中完成的答案');
  await tick();
  if (holdHistory.release) holdHistory.release();
  else holdHistory = null;
  await Promise.all([returning, racing]);
  assert.equal(run('session'), 7);
  assert.equal(visibleMessages('user').filter(text => text === '历史载入时完成的问题').length, 1);
  assert.equal(visibleMessages('assistant').filter(text => text === '在切回途中完成的答案').length, 1);

  const creating = start('建新对话时仍在回答的问题');
  await until(() => requests.length === 5, 'Fifth request never started');
  assert.equal(node('new').disabled, false);
  await node('new').onclick();
  assert.equal(run('session'), 10);
  type('新对话的草稿');
  assert.ok(!node('send').disabled && !node('send').hidden, '新对话可以立即发送');
  assert.equal(node('backToReply').hidden, false);
  await node('backToReply').onclick();
  await until(() => run('session') === 7 && !run('sessionLoading'), '返回生成对话无效');
  assert.match(node('chat').textContent, /建新对话时仍在回答的问题/);
  await node('stop').onclick();
  await creating;
  await visit(10);
  assert.equal(node('input').value, '新对话的草稿');
  assert.equal(node('send').disabled, false);

  // These fixtures represent already-decoded attachments. File chooser and drop decoding
  // are covered by test_attachments.cjs.
  run("attachedDoc={name:'工作材料.txt',text:'测试材料',images:[]}");
  node('attachment').textContent = '工作材料.txt';
  const withDocument = start('阅读附件');
  await until(() => requests.length === 6, 'Missing document request');
  assert.equal(requests[5].data.document.name, '工作材料.txt');
  await visit(7);
  requests[5].complete('文件的摘要');
  await withDocument;
  assert.equal(run('attachedDoc'), null);
  assert.equal(node('attachment').textContent, '');
  await visit(10);
  assert.equal(run('attachedDoc.name'), '工作材料.txt');
  assert.match(node('attachment').textContent, /可继续提问/);
  await node('remove').onclick();

  const image = 'data:image/jpeg;base64,c3ludGhldGlj';
  context.sampleImage = image;
  run('attached=sampleImage');
  node('attachment').textContent = '样图.jpg';
  const withImage = start('看看样图');
  await until(() => requests.length === 7, 'Missing image request');
  assert.equal(requests[6].data.image, image);
  await visit(7);
  requests[6].fail('图片测试中断');
  await withImage;
  assert.equal(run('attached'), '');
  assert.doesNotMatch(node('chat').textContent, /图片测试中断/);
  await visit(10);
  assert.equal(run('attached'), image);
  assert.match(node('attachment').textContent, /样图.jpg/);
  assert.equal(node('input').value, '看看样图');
  const retry = start('重试看图');
  await until(() => requests.length === 8, 'Missing image retry');
  assert.equal(requests[7].data.image, image);
  await visit(7);
  requests[7].complete('重试成功');
  await retry;
  await visit(10);
  assert.equal(run('attached'), '');
  assert.equal(node('attachment').textContent, '');
  const uncertain = start('后台断开这次连接');
  await until(() => requests.length === 9, 'Missing disconnected request');
  await visit(7);
  history.get(10).push({...message('user', '后台断开这次连接'), id: 400},
                       {...message('assistant', '已经写入数据库的回答'), id: 401});
  requests[8].fail('连接中断');
  await uncertain;
  await visit(10);
  assert.equal(visibleMessages('user').filter(text => text === '后台断开这次连接').length, 1);
  assert.equal(visibleMessages('assistant').at(-1), '已经写入数据库的回答');
  assert.equal(node('input').value, '');

  const firstConcurrent = start('第一个并行问题');
  await until(() => requests.length === 10, 'Missing first parallel request');
  await visit(7);
  const secondConcurrent = start('第二个并行问题');
  await until(() => requests.length === 11, 'Second request must start before the first finishes');
  const firstTurn = requests[9], secondTurn = requests[10];
  assert.equal(firstTurn.data.session, 10);
  assert.equal(secondTurn.data.session, 7);
  secondTurn.emit({type: 'status', queued: true, message: '已发送，正在等待模型空闲…'});
  await tick();
  assert.match(node('chat').textContent, /等待模型空闲/);
  firstTurn.emit({type: 'delta', text: '第一个对话的片段'});
  await tick();
  assert.doesNotMatch(node('chat').textContent, /第一个对话的片段/);
  await node('stop').onclick();
  await secondConcurrent;
  assert.equal(cancelled.at(-1).request, secondTurn.data.request);
  assert.equal(cancelled.at(-1).session, 7);
  firstTurn.complete('第一个并行答案');
  await firstConcurrent;
  assert.match(node('chat').textContent, /已停止/);
  await visit(10);
  assert.equal(visibleMessages('assistant').at(-1), '第一个并行答案');
  const chat = node('chat');
  chat.scrollHeight = 1800;
  chat.clientHeight = 500;
  chat.scrollTop = 215;
  chat.handlers.scroll();
  run("attachedDoc={name:'未发送.txt',text:'仅在当前对话使用',images:[]}");
  node('attachment').textContent = '未发送.txt · 文档已就绪';
  type('还在写的问题');
  await node('workmode').onclick();
  assert.equal(run('attachedDoc'), null);
  run('attached=sampleImage');
  node('attachment').textContent = '独立的图片.jpg';
  await node('chatmode').onclick();
  assert.equal(run('session'), 10);
  assert.equal(node('input').value, '还在写的问题');
  assert.equal(run('attachedDoc?.name'), '未发送.txt', '切换模式后应保留未发送的附件');
  assert.equal(run('attached'), '');
  assert.match(node('attachment').textContent, /未发送.txt/);
  assert.equal(node('remove').hidden, false);
  assert.equal(chat.scrollTop, 215, '切回来时应能从原来的位置继续阅读');
  assert.equal(node('latestReply').hidden, false);
  await node('remove').onclick();
  await node('workmode').onclick();
  assert.equal(run('attached'), image);
  assert.equal(run('attachedDoc'), null);
  await node('chatmode').onclick();
  assert.equal(run('attachedDoc'), null, '手动移除的草稿附件不能再次出现');
  assert.equal(node('remove').hidden, true);
  assert.equal([...saved.values()].some(value => value.includes(image) || value.includes('仅在当前对话使用')), false);
  // A full or unavailable WebKit store must not roll a draft back to an older edit.
  const storage = context.sessionStorage;
  const unavailable = () => {throw Error('QuotaExceededError');};
  const draftKey = run("viewStorageKey()+':draft:'+session");
  assert.equal(saved.get(draftKey), '还在写的问题');
  context.sessionStorage = {...storage, setItem: unavailable, removeItem: unavailable};
  type('还在写的问题，附上刚写完的最后一段');
  await visit(7);
  assert.equal(run('sessionHasDraft(10)'), true);
  await visit(10);
  assert.equal(node('input').value, '还在写的问题，附上刚写完的最后一段');
  type('');
  await visit(7);
  assert.equal(run('sessionHasDraft(10)'), false, '清空草稿后不能显示旧的草稿标记');
  await visit(10);
  assert.equal(node('input').value, '', '清空过的草稿不应从旧存储中恢复');
  context.sessionStorage.getItem = unavailable;
  type('仅本窗口保存的新内容');
  await visit(7);
  assert.equal(run('sessionHasDraft(10)'), true);
  run("currentAccountKey='other-account'");
  assert.equal(run('draftForSession(10)'), '', '草稿不能跨账号');
  run("currentAccountKey='background-test'");
  context.sessionStorage = storage;
  await visit(10);
  assert.equal(node('input').value, '仅本窗口保存的新内容');
  assert.equal(saved.get(draftKey), '仅本窗口保存的新内容', '存储恢复后应重新保存最新稿件');
  context.sessionStorage = {...storage, setItem: unavailable};
  type('即将删除的草稿');
  await visit(7);
  run('discardSessionDraft(10)');
  assert.equal(run('draftForSession(10)'), '');
  assert.equal(run('sessionHasDraft(10)'), false);
  context.sessionStorage = storage;
  await visit(10);
  run('attached=sampleImage');
  node('attachment').textContent='失败图.jpg';
  const pendingImage=start('原图问题');
  await until(()=>requests.at(-1).data.text==='原图问题','missing image');
  type('另一个不带图的新问题');
  await visit(7);
  requests.at(-1).fail('生成中断');
  await pendingImage;
  await visit(10);
  assert.equal(node('input').value,'另一个不带图的新问题');
  assert.equal(run('attached'),'','新草稿不能自动带上失败轮次的图片');
  await visit(7);
  await visit(10);
  const failedReply=node('chat').children.at(-1);
  assert.match(failedReply._rawText,/生成中断/);
  const recover=failedReply._actionsElement.children.find(b=>b.textContent==='恢复原问题');
  recover.onclick();
  assert.equal(node('input').value,'原图问题');
  assert.equal(run('attached'),image);
  recover.onclick();
  assert.equal(node('input').value,'另一个不带图的新问题');
  assert.equal(run('attached'),'');
  const retryNew=start('另一个不带图的新问题');
  await until(()=>requests.at(-1).data.text==='另一个不带图的新问题','missing new question');
  assert.ok(!requests.at(-1).data.image);
  requests.at(-1).complete('已收到');
  await retryNew;
  await visit(7);await visit(10);
  assert.doesNotMatch(node('chat').textContent,/生成中断/);
  const lost=start('前台断开连接');
  await until(()=>requests.at(-1).data.text==='前台断开连接','missing foreground turn');
  history.get(10).push({...message('user','前台断开连接'),id:500},{...message('assistant','实际已完成'),id:501});
  requests.at(-1).fail('连接中断');
  await lost;
  await visit(7);await visit(10);
  assert.equal(visibleMessages('assistant').at(-1),'实际已完成');
  assert.equal(node('input').value,'','已经保存的原问题不应留在输入框里等待重复发送');
  console.log('Background conversation switching passed for streaming, completion, failure, cancellation, drafts and delayed location across modes.');
}

const watchdog = setTimeout(() => {throw Error('Background conversation test timed out');}, 5000);
main().catch(error => {console.error(error); process.exitCode = 1;}).finally(() => clearTimeout(watchdog));
