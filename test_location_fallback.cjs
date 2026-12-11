const assert = require('node:assert/strict');
const vm = require('node:vm');
const {context, node} = require('./test_chat_ui.cjs');
const run = code => vm.runInContext(code, context);
const requests = [];
let attempts = 0;
context.window.webkit = {messageHandlers: {auroraLocation: {postMessage: async () => {
  attempts++;
  throw Error('位置已获取，但无法识别城市');
}}}};
context.fetch = async (url, options) => {
  const data = JSON.parse(options.body);
  if (url === '/api/chat') {
    requests.push(data);
    let sent = false;
    return {ok: true, body: {getReader: () => ({read: async () => {
      if (sent) return {done: true};
      sent = true;
      return {done: false, value: new TextEncoder().encode(JSON.stringify({type: 'result', answer: '请告诉我城市名。', sources: []}) + '\n')};
    }, releaseLock() {}})}};
  }
  return {ok: true, json: async () => []};
};
(async () => {
  assert.equal(run("needsCurrentLocation('今天广州天气怎么样',true)"), false);
  assert.equal(run("needsCurrentLocation('广州今天天气',true)"), false);
  assert.equal(run("needsCurrentLocation('今天天气怎么样',true)"), true);
  assert.equal(run("needsCurrentLocation('我这边心情不好',true)"), false);
  assert.equal(run("needsCurrentLocation('今天天气怎么样',false)"), false);
  for (const text of ['我这现在多少度', '今晚冷不冷？', '明晚会不会下雨', '现在气温是多少度']) {
    context.weatherQuestion = text;
    assert.equal(run('needsCurrentLocation(weatherQuestion,true)'), true, text);
    assert.equal(run('needsCurrentLocation(weatherQuestion,false)'), false, text);
  }
  for (const text of ['广州今晚冷不冷', '解释一下为什么会下雨', '我这里的天气模型原理是什么', '不联网，附近的天气怎么样']) {
    context.weatherQuestion = text;
    assert.equal(run('needsCurrentLocation(weatherQuestion,true)'), false, text);
  }
  node('input').value = '今晚冷不冷？';
  node('online').checked = true;
  await node('send').onclick();
  assert.equal(attempts, 1);
  assert.equal(requests[0].current_city, '');
  assert.match(node('chat').textContent, /请告诉我城市名/);
  assert.doesNotMatch(node('chat').textContent, /本轮未完成/);
  node('input').value = '广州今天天气';
  await node('send').onclick();
  assert.equal(attempts, 1);
  assert.equal(requests[1].text, '广州今天天气');
  context.window.webkit.messageHandlers.auroraLocation.postMessage = async () => ({city: '成都市武侯区'});
  node('input').value = '我这现在多少度';
  await node('send').onclick();
  assert.equal(requests[2].current_city, '成都市武侯区');
  console.log('Location fallback passed: explicit city skips geolocation; failed geocoding keeps chat usable.');
})().catch(error => {console.error(error); process.exitCode = 1;});
