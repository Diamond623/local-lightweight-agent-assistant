const assert = require('node:assert/strict');
const vm = require('node:vm');
const {context, node} = require('./test_chat_ui.cjs');

const messages = Array.from({length: 240}, (_, i) => ({
  role: i % 2 ? 'assistant' : 'user',
  content: '测试消息 ' + i,
  sources: '[]',
}));
messages[0].image = 'data:image/png;base64,dGVzdA==';
messages[1].sources = JSON.stringify([{title: '示例来源', url: 'https://example.org'}]);
messages[1].agent_trace = JSON.stringify({steps: ['测试步骤']});
context.fetch = async (url, options) => ({
  ok: true,
  json: async () => url === '/api/messages' && JSON.parse(options.body).session === 8 ? messages : [],
});

(async () => {
  const chat = node('chat');
  let heightReads = 0, scrollWrites = 0;
  Object.defineProperty(chat, 'scrollHeight', {get() {heightReads++; return 14400;}});
  Object.defineProperty(chat, 'scrollTop', {set(value) {assert.equal(value, 14400); scrollWrites++;}});

  await vm.runInContext('load(8)', context);
  assert.equal(heightReads, 1, 'Read the chat height once after all messages are present');
  assert.equal(scrollWrites, 1, 'Scroll to the latest message once');
  assert.deepEqual(chat.children.map(row => row._rawText), messages.map(row => row.content));
  assert.equal(chat.children[0].querySelector('.image').src, messages[0].image);
  assert.equal(chat.children[1].querySelector('.sources').children[0].href, 'https://example.org');
  assert.match(chat.children[1]._agentPanel.textContent, /测试步骤/);
  assert.equal(chat.children[1]._statusElement.hidden, true);

  await vm.runInContext('load(9)', context);
  assert.equal(chat.children.length, 1);
  assert.ok(chat.querySelector('.welcome'));
  assert.equal(heightReads, 1);
  console.log('History rendering passed for a 240-message chat and an empty chat.');
})().catch(error => {console.error(error); process.exitCode = 1;});
