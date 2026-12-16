// node tests/test_live_char.cjs  (Node 20+, no HTTP server or packages)
'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const { setImmediate: settle } = require('node:timers/promises');
const html = readFileSync(join(__dirname, '../am6h/client.html'), 'utf8');
const script = new vm.Script(html.match(/<script\b[^>]*>([\s\S]*?)<\/script>/)[1],
                             {filename: 'client.html'});
const frame = event => 'data: ' + JSON.stringify(event) + '\n\n';
const delta = text => frame({type:'delta', text});
const done = frame({type:'done', action:'answer', request_id:'local-test'});

class Element {
  children = [];
  attributes = new Map();
  dataset = {};
  get textContent() { return this.children.map(c => c.textContent ?? c).join(''); }
  set textContent(text) { this.children = [String(text)]; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(k, v) { this.attributes.set(k, String(v)); }
  removeAttribute(k) { this.attributes.delete(k); }
  toggleAttribute(k, on) { if (on) this.setAttribute(k, ''); else this.removeAttribute(k); }
  focus() {}
  scrollIntoView() {}
}

function page(reduced = false) {
  const ui = Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(m => [m[1], new Element()]));
  const document = {
    getElementById: id => ui[id], querySelectorAll: () => [],
    addEventListener(type, fn) { this[type] = fn; },
    createElement: () => new Element(),
    createTextNode: text => ({textContent:text, appendData(s) { this.textContent += s; }})
  };
  let now = 0, serial = 0, source, signal;
  const tasks = new Map();
  function schedule(callback, delay = 0) {
    tasks.set(++serial, {callback, due: now + Math.max(1, delay)});
    return serial;
  }
  const sandbox = {
    document, AbortController, TextDecoderStream, performance:{now: () => now},
    matchMedia: () => ({matches:reduced, addEventListener() {}}),
    requestAnimationFrame: fn => schedule(() => fn(now), 16), setTimeout: schedule,
    cancelAnimationFrame: id => tasks.delete(id), clearTimeout: id => tasks.delete(id),
    async fetch(url, options) {
      assert.equal(url, '/ask');
      signal = options.signal;
      const body = new ReadableStream({start(c) {
        source = c;
        signal.addEventListener('abort', () => c.error(signal.reason), {once:true});
      }});
      return new Response(body, {headers:{'Content-Type':'text/event-stream; charset=utf-8'}});
    }
  };
  sandbox.window = sandbox;
  script.runInNewContext(sandbox);
  ui.q.value = 'AM6H 電池與變壓器規格？';
  ui.submit.onclick = () => ui.form.onsubmit({preventDefault() {}});
  return {
    ui,
    get text() { return ui.out.textContent; },
    get aborted() { return signal.aborted; },
    async click(id) {
      assert.ok(!ui[id].disabled, id + ' disabled');
      ui[id].onclick();
      await settle();
    },
    async send(data) {
      // Split every UTF-8 codepoint and SSE boundary across network reads.
      for (const byte of Buffer.from(data)) source.enqueue(Uint8Array.of(byte));
      await settle();
    },
    async advance(ms, check = () => {}) {
      const end = now + ms;
      for (;;) {
        const next = [...tasks].sort((a,b) => a[1].due - b[1].due)[0];
        if (!next || next[1].due > end) break;
        const [id, task] = next;
        tasks.delete(id);
        now = task.due;
        task.callback();
        await settle();
        check(this.text);
      }
      now = end;
    }
  };
}

const first = '電👩🏽‍💻e\u0301池容量 99Wh。';
const second = '\n 變壓器 330W。';

test('typed output before done, complete graphemes and no unframed text', async () => {
  const p = page();
  await p.click('submit');
  await p.send(delta(first) + delta(second).slice(0, -1));
  assert.equal(p.text, '電');
  assert.equal(p.ui.timings.hidden, true);
  const steps = new Set([p.text]);
  await p.advance(32, s => steps.add(s));
  assert.ok(p.text && p.text !== first, 'expected a visible prefix within two frames');
  await p.advance(1500, s => steps.add(s));
  const prefixes = [...new Intl.Segmenter().segment(first)].map(x => first.slice(0, x.index + x.segment.length));
  assert.deepEqual([...steps].filter(Boolean), prefixes);
  assert.equal(p.text, first);
  assert.ok(p.ui.q.readOnly, 'still waiting for done');
  await p.send('\n' + done);
  assert.match(p.ui.timing.textContent, /接收完成/);
  assert.doesNotMatch(p.ui.timing.textContent, /顯示完成/);
  assert.notEqual(p.text, first + second);
  await p.advance(1500);
  assert.equal(p.text, first + second);
  assert.equal(p.ui.state.textContent, '已完成');
  assert.equal(p.ui.segments.children.length, 2);
  assert.equal(p.ui.timings.hidden, false);
  assert.match(p.ui.timing.textContent, /顯示完成/);
  assert.equal(p.ui.q.readOnly, false);
});

test('a broken stream does not display error payloads as answer text', async () => {
  const p = page();
  await p.click('submit');
  await p.send(delta(first));
  await p.advance(1500);
  await p.send(frame({type:'error', code:'stream_failed', text:'INTERNAL'}) + delta(second));
  await p.advance(1500);
  assert.equal(p.text, first);
  assert.ok(p.ui.state.attributes.has('data-alert'));
  assert.equal(p.ui.q.readOnly, false);
});

test('instant drains queued text and renders future deltas before done', async () => {
  const p = page();
  await p.click('submit');
  await p.send(delta(first));
  assert.notEqual(p.text, first);
  await p.click('instant');
  assert.equal(p.text, first);
  await p.send(delta(second));
  assert.equal(p.text, first + second);
  await p.click('typed');
  await p.send(delta(first));
  assert.notEqual(p.text, first + second + first);
  await p.advance(1500);
  assert.equal(p.text, first + second + first);
  await p.send(done);
  assert.equal(p.ui.q.readOnly, false);
});

test('stop aborts fetch, retains only complete frames and permits a clean retry', async () => {
  const p = page();
  await p.click('submit');
  await p.send(delta(first) + delta(second).slice(0, -1));
  await p.advance(50);
  const partial = p.text;
  assert.ok(partial && partial !== first);
  await p.click('submit');
  assert.equal(p.aborted, true);
  assert.equal(p.text, first);
  await p.advance(1500);
  assert.equal(p.text, first);
  assert.match(p.ui.state.textContent, /停止/);
  assert.equal(p.ui.q.readOnly, false);
  await p.click('submit');
  await p.send(delta(second) + done);
  await p.advance(1500);
  assert.equal(p.text, second);
});

test('done while typing changes submit to show all without aborting', async () => {
  const p = page();
  await p.click('submit');
  await p.send(delta(first) + delta(second) + done);
  assert.equal(p.text, '電');
  assert.equal(p.ui.submit.textContent, '顯示全部');
  await p.click('submit');
  assert.equal(p.aborted, false);
  assert.equal(p.text, first + second);
  assert.equal(p.ui.state.textContent, '已完成');
  await p.advance(1500);
  assert.equal(p.text, first + second);
});

test('reduced motion defaults to instant display', async () => {
  const p = page(true);
  assert.equal(p.ui.instant.attributes.get('aria-pressed'), 'true');
  await p.click('submit');
  await p.send(delta(first));
  assert.equal(p.text, first);
  await p.send(done);
  assert.equal(p.ui.q.readOnly, false);
});
