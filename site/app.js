// Plays the recordings in runs.js. All decisions were made by the Python program.
{
const { orders, products, scenarios } = window.RECORDED;
const $ = id => document.getElementById(id);
const byNumber = Object.fromEntries(orders.map(o => [o.order_no, o]));
const short = number => number.slice(-2);
const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
const pawn = () => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), u = document.createElementNS(s.namespaceURI, 'use'); u.setAttribute('href', '#pawn'); s.append(u); return s; };

// The browser can remember another choice when the page is loaded again.
let inProgress = false, name = document.querySelector('input[name=scenario]:checked').value, turn = 0, playing = 0, skipping = false, chosen = 'W10007', shown = [];
const chosenByScenario = { lost: 'W10007', unchecked: 'W10007', down: 'W10007', changed: 'W10003', fine: 'W10010' };

/* ---------- the boards ---------- */
for (let i = 0; i < 24; i++) {
  for (const id of ['shop', 'erp']) {
    const b = el('button', null, 'sq'); b.type = 'button'; b.tabIndex = -1;
    b.addEventListener('click', () => { if (b.dataset.order) pick(b.dataset.order); });
    $(id).append(b);
  }
}
function put(square, number, what) {
  square.replaceChildren(pawn(), el('i', short(number)));
  square.dataset.order = number; square.className = 'sq has' + (number === chosen ? ' on' : ''); square.tabIndex = 0;
  square.setAttribute('aria-label', `Order ${number}, ${what}`);
}
function clear(square) { square.replaceChildren(); square.className = 'sq'; square.tabIndex = -1; delete square.dataset.order; square.removeAttribute('aria-label'); }
const shopSquare = number => $('shop').children[orders.findIndex(o => o.order_no === number)];
const labels = { gone: 'arrived in Business Central', stopped: 'stopped, needs a person' };
function mark(number, cls) {
  const square = shopSquare(number);
  square.classList.remove('gone', 'stopped'); square.classList.add(cls); square.setAttribute('aria-label', `Order ${number}, ${labels[cls]}`);
}
let erpCount = 0;
function arrive(number) {
  const before = [...$('erp').children].filter(s => s.dataset.order === number), square = $('erp').children[erpCount++];
  put(square, number, 'in Business Central');
  if (before.length) [...before, square].forEach(s => s.classList.add('twice'));
  $('arrived').textContent = erpCount; $('left').textContent = 24 - new Set([...$('erp').children].map(s => s.dataset.order).filter(Boolean)).size;
  mark(number, 'gone'); highlight();
}
function highlight() { for (const s of document.querySelectorAll('.sq')) s.classList.toggle('on', s.dataset.order === chosen); }

function reset() {
  playing++; hurry(); turn = 0; erpCount = 0; shown = [];
  for (const s of $('erp').children) clear(s);
  for (const o of orders) put(shopSquare(o.order_no), o.order_no, 'in the web shop');
  document.querySelectorAll('.fly,.answer').forEach(e => e.remove());
  $('left').textContent = 24; $('arrived').textContent = 0; $('result').hidden = true;
  chosen = chosenByScenario[name]; highlight(); say('Ready. Select an order to see what is in it.');
  buttons(false); describe();
}
function buttons(busy) {
  inProgress = busy; $('run').hidden = busy; $('skip').hidden = !busy;
  $('run').textContent = turn === 0 ? 'Send the orders' : turn === 1 ? (name === 'changed' ? 'Change W10003 and run it again' : 'Run it again') : 'Start over';
}
function say(text, broken = false) { if ($('now').textContent !== text) $('now').textContent = text; document.querySelector('.middle').classList.toggle('broken', broken); }

/* ---------- movement ---------- */
const pauses = new Set();
const wait = ms => skipping || still ? Promise.resolve() : new Promise(done => {
  const end = () => { clearTimeout(timer); pauses.delete(end); done(); }, timer = setTimeout(end, ms);
  pauses.add(end);
});
// Ends every pause and movement at once.
function hurry() { for (const end of [...pauses]) end(); document.getAnimations().forEach(a => { try { a.finish(); } catch { /* not a movement */ } }); }
function box(square) { const a = square.getBoundingClientRect(), t = $('table').getBoundingClientRect(); return { x: a.left - t.left, y: a.top - t.top, w: a.width, h: a.height }; }
async function move(node, from, to, ms, part = 1) {
  if (skipping || still) return;
  Object.assign(node.style, { left: from.x + 'px', top: from.y + 'px' }); $('table').append(node);
  const dx = (to.x - from.x) * part, dy = (to.y - from.y) * part;
  await node.animate([{ transform: 'none' }, { transform: `translate(${dx}px,${dy}px)` }], { duration: ms, easing: 'ease-in-out', fill: 'forwards' }).finished;
}
async function flyOut(number, ms, part = 1) {
  const from = box(shopSquare(number)), to = box($('erp').children[Math.min(erpCount, 23)]), piece = el('div', null, 'fly');
  Object.assign(piece.style, { width: from.w + 'px', height: from.h + 'px' }); piece.append(pawn());
  await move(piece, from, to, ms, part); piece.remove();
}
async function flyBack(number, ms, part = 1) {
  const middle = b => ({ x: b.x + b.w / 2 - 8, y: b.y + b.h / 2 - 8 }), dot = el('div', null, 'answer');
  await move(dot, middle(box($('erp').children[Math.max(erpCount - 1, 0)])), middle(box(shopSquare(number))), ms, part);
  if (part < 1 && !skipping && !still) { dot.style.background = 'var(--bad)'; await wait(500); }
  dot.remove();
}

/* ---------- playing one run ---------- */
const STOPPED = Symbol('another choice was made');
async function play() {
  const me = ++playing;
  // After every pause and movement: stop if the board now belongs to another run.
  const on = async promise => { await promise; if (me !== playing) throw STOPPED; };
  try { await show(scenarios[name][turn], on); } catch (error) { if (error !== STOPPED) throw error; }
}
async function show(run, on) {
  const steps = run.steps;
  skipping = false; buttons(true); $('result').hidden = true;
  if (turn === 1 && name === 'changed') { say('A customer adds one more item to W10003, which Business Central already has.'); await on(wait(2200)); }
  shown.push({ run: turn + 1, steps: [] });
  const failed = new Set(steps.filter(s => s.do === 'send' && s.status >= 500).map(s => s.order));
  for (let i = 0; i < steps.length; i++) {
    const s = steps[i], n = s.order, slow = failed.has(n) && !(name === 'down' && n !== 'W10007'), ms = slow ? 900 : failed.size && !steps.slice(i).some(x => failed.has(x.order)) ? 80 : 140;
    shown.at(-1).steps.push(s); if (n === chosen) describe();
    if (s.do === 'fetch') { say(turn === 0 ? 'Fetching new orders from the web shop.' : 'Asking the web shop for new orders.'); await on(wait(250)); }
    if (s.do === 'look') {
      const again = i > 0 && steps.slice(0, i).some(x => x.order === n && x.do === 'send');
      if (s.found) { say(`Is ${n} already in Business Central? Yes. It is not sent again.`); await on(wait(slow ? 2200 : 100)); mark(n, 'gone'); }
      else if (slow) { say(`Is ${n} already in Business Central? No.`); await on(wait(again ? 500 : 900)); }
      else say(`Sending the orders, one at a time.`);
    }
    if (s.do === 'send') {
      if (slow) say(`Sending ${n}.`); else if (name === 'down' && s.status === 503) say(`${n} gets no further either.`, true);
      if (s.status === 201) { await on(flyOut(n, ms)); const twice = [...$('erp').children].some(x => x.dataset.order === n); arrive(n); await on(flyBack(n, ms * .7)); if (twice) { say(`${n} was sent again. Business Central now has it twice.`, true); await on(wait(2400)); } }
      else if (s.status === 500) { await on(flyOut(n, ms)); arrive(n); say(`Business Central saved ${n}, but the answer got lost.`, true); await on(flyBack(n, 900, .3)); await on(wait(1700)); say('The program cannot know if it arrived.'); await on(wait(1300)); }
      else if (s.status === 503) { say(`Business Central does not answer. ${n} has to wait.`, true); await on(flyOut(n, slow ? 500 : 160, .5)); await on(wait(slow ? 300 : 40)); }
      else { await on(flyOut(n, ms)); mark(n, 'stopped'); }
    }
    if (s.do === 'wait') await on(wait(slow ? 350 * s.seconds : 50));
    if (s.do === 'compare') { say('Comparing the two systems.'); await on(wait(300)); }
  }
  for (const [number, [status]] of Object.entries(run.orders)) if (status === 'review') mark(number, 'stopped');
  finish(run);
}
function finish(run) {
  const two = turn === 1, twice = run.erp.length > 22, left = run.summary ? run.summary.waiting : 0, waiting = left > 0;
  const text = {
    lost: [['No order was lost or sent twice.', 'The answer to W10007 got lost, so the program looked for the order before trying again. It was there, and was not sent a second time.'],
      ['Nothing was sent again.', 'The program remembers how far it came, so a second run changes nothing.']],
    unchecked: [['W10007 was sent twice.', 'Business Central accepts two orders with the same order number. Without the check, the customer could get two deliveries. The comparison found it, and the program stopped.'],
      ['Still stopped.', 'A person has to remove the extra order. The program does not guess which one is right.']],
    down: [['It stopped, and no order was lost.', `After three failures in a row the program stopped trying. ${left} orders wait for the next run. Three of them may have arrived, so the next run looks for them first.`],
      ['The rest arrived, once each.', 'The second run sent only the orders that were waiting.']],
    changed: [['The orders are in Business Central.', 'Now see what happens when a customer changes an order that is already in Business Central.'],
      ['W10003 goes to a person.', 'The program does not overwrite an order someone may already be working on. It shows that the two systems disagree, and why.']],
    fine: [['22 orders arrived. Two were stopped.', 'The two had mistakes on purpose. Select 10 or 18 to see why they were stopped.'],
      ['Nothing was sent again.', 'The program remembers how far it came, so a second run changes nothing.']],
  }[name][turn];
  const stopped = Object.values(run.orders).filter(o => o[0] === 'review').length;
  $('verdict').textContent = text[0]; $('why').textContent = text[1]; $('result').className = 'result' + (twice ? ' bad' : '');
  $('numbers').replaceChildren(...[['sent in this run', run.erp.length - (two ? scenarios[name][0].erp.length : 0)], waiting ? ['waiting', left] : null, ['for a person', stopped + (twice ? 1 : 0)]]
    .filter(Boolean).map(([k, v]) => { const d = el('div'); d.append(el('dt', k), el('dd', v)); return d; }));
  $('result').hidden = false; if (innerWidth < 820) $('result').scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'nearest' });
  say(twice ? 'Stopped. One order is there twice.' : waiting ? 'Stopped for now.' : 'Done.', twice);
  turn++; buttons(false); describe();
}

/* ---------- one order ---------- */
function pick(number) { chosen = number; highlight(); describe(); if (innerWidth < 820) $('order').scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'nearest' }); }
// Whole øre, because 3 × 0.10 is not exactly 0.30 in ordinary decimals.
const ore = text => Math.round(Number(text) * 100);
const kr = amount => (amount / 100).toLocaleString('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' kr';
function stepText(s) {
  if (s.do === 'look') return s.found ? ['Looked in Business Central: it is already there.'] : ['Looked in Business Central: not there.'];
  if (s.status === 201) return [`Sent it. Business Central gave it number ${s.number}.`];
  if (s.status === 500) return ['Sent it, but got an error instead of an answer.', true];
  if (s.status === 503) return ['Tried to send it, but Business Central was down.', true];
  return ['Sent it, but Business Central refused it.', true];
}
function describe() {
  const change = turn > 1 && scenarios[name][1].changed_order, isNew = change && change.order_no === chosen;
  const o = isNew ? change : byNumber[chosen], state = turn ? scenarios[name][turn - 1].orders[chosen] : null;
  const copies = turn ? scenarios[name][turn - 1].erp.filter(([n]) => n === chosen).length : 0;
  $('o-title').textContent = 'Order ' + chosen;
  const last = inProgress ? shown.at(-1)?.steps.findLast(s => s.order === chosen && s.do !== 'wait') : null;
  const now = !last ? null : last.status === 201 ? [`In Business Central as ${last.number}.`] : last.found ? ['In Business Central.']
    : last.do === 'send' && last.status < 500 ? ['Needs a person: Business Central refused it.', true] : ['On its way.'];
  const [text, bad] = now ? now : !state ? ['In the web shop. Nothing is sent yet.'] : copies > 1 ? ['Twice in Business Central.', true]
    : state[0] === 'sent' ? [`In Business Central as ${state[2]}.`] : state[0] === 'ready' ? ['Waiting for the next run.'] : state[0] === 'uncertain' ? ['Waiting. It may have arrived, so the next run looks for it first.'] : [`Needs a person: ${state[1]}.`.replace('..', '.'), true];
  $('o-status').textContent = text; $('o-status').className = bad ? 'bad' : '';
  const row = (a, b) => { const li = el('li'); li.append(el('span', a), el('span', b)); return li; };
  $('o-lines').replaceChildren(...o.lines.map(l => row(`${l.quantity} × ${products[l.sku] ? products[l.sku].name : l.sku + ' (does not exist)'}`, kr(l.quantity * ore(l.unit_price)))), row(isNew ? `Total after the change (was ${kr(ore(byNumber[chosen].total))})` : 'Total from the shop', kr(ore(o.total))));
  const list = shown.flatMap(r => {
    const mine = r.steps.filter(s => s.order === chosen && s.do !== 'wait'), down = mine.filter(s => s.status === 503).length;
    return down > 1 ? [[r.run, `Tried ${down} times, and looked for it first each time. Business Central was down.`, true]] : mine.map(s => [r.run, ...stepText(s)]);
  });
  if (state && state[0] === 'review' && !list.some(l => l[2])) list.push([0, list.length ? 'Saw that it was changed, and left it for a person.' : 'Checked it, and did not send it.']);
  if (!list.length) list.push([0, turn ? 'Nothing. It is still waiting.' : 'Nothing yet.']);
  $('o-steps').replaceChildren(...list.map(([, t, b]) => el('li', t, b ? 'bad' : '')));
}

$('choices').addEventListener('submit', e => { e.preventDefault(); if (inProgress) return; if (turn > 1) { reset(); return; } play(); if (innerWidth < 820) $('table').scrollIntoView({ behavior: still ? 'auto' : 'smooth' }); });
$('skip').addEventListener('click', () => { skipping = true; hurry(); });
$('choices').addEventListener('change', e => { name = e.target.value; reset(); });
reset();
}
