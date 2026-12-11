const assert = require('node:assert/strict');
const vm = require('node:vm');
const {context, node} = require('./test_chat_ui.cjs');

const chat = node('chat');
const jump = node('latestReply');
chat.clientHeight = 500;
const reply = vm.runInContext("showMessage('assistant', '')", context);
context.fixtureReply = reply;

// Simulate browser scroll clamping and growing text without any real chat data.
let scrollTop = 0;
Object.defineProperties(chat, {
  scrollHeight: {get: () => 1400 + reply._textElement.textContent.length * 8},
  scrollTop: {
    get: () => scrollTop,
    set: value => {scrollTop = Math.max(0, Math.min(value, chat.scrollHeight - chat.clientHeight));},
  },
});
chat.scrollTo = (options, y) => {chat.scrollTop = typeof options === 'number' ? y : options.top;};
function scrollTo(top) {
  chat.scrollTop = top;
  const onScroll = chat.handlers.scroll || chat.onscroll;
  assert.equal(typeof onScroll, 'function', 'Listen for the reader scrolling');
  onScroll.call(chat, {target: chat});
}

scrollTo(chat.scrollHeight);
assert.equal(jump.hidden, true, 'No shortcut is needed at the latest reply');
scrollTo(200);
assert.equal(jump.hidden, false, 'Show the shortcut while reading earlier messages');
vm.runInContext("updateMessage(fixtureReply, '新的测试内容'.repeat(12), false)", context);
assert.equal(chat.scrollTop, 200, 'Incoming text preserves the reading position');
assert.equal(jump.hidden, false);

const onJump = jump.handlers.click || jump.onclick;
assert.equal(typeof onJump, 'function', 'The shortcut must respond to a click');
onJump.call(jump, {target: jump});
assert.equal(chat.scrollTop, chat.scrollHeight - chat.clientHeight);
scrollTo(chat.scrollTop);
assert.equal(jump.hidden, true);
vm.runInContext("updateMessage(fixtureReply, '新的测试内容'.repeat(24), false)", context);
assert.equal(chat.scrollTop, chat.scrollHeight - chat.clientHeight, 'Follow the stream again after jumping');
console.log('Reading position passed: scroll away, read during streaming, jump back and follow.');
