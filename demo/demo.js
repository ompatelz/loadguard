// Static demo: runs before app.js and answers its API calls from RECORDED (see build_demo.py).
// The review board really runs here, in memory; extraction and risk are lookups.
const board = [];
let nextId = 1;
const sameCounts = (a, b) => Object.keys(a).every(k => a[k] === b[k]);
const cardFor = text => RECORDED.samples.find(s => s.text === text)?.card;

function answer(url, body) {
  if (url === "/api/extract") return cardFor(body.text);
  if (url === "/api/risk") return RECORDED.risk.find(r => sameCounts(r.input, body))?.result;
  if (url === "/api/carriers") return RECORDED.carriers;
  if (url === "/api/model") return RECORDED.model;
  if (url === "/api/queue" && !body) return board;
  if (url === "/api/queue") {
    const card = cardFor(body.text);
    if (!card) return;
    board.unshift({ id:nextId, status:"pending", ...card });
    board.length = Math.min(board.length, 20);  // the server keeps 20 per visitor
    return { id:nextId++ };
  }
  const row = board.find(r => url === `/api/queue/${r.id}`);
  if (row) row.status = body.status;
  return row;
}
window.fetch = async (url, options) => {
  const found = answer(url, options?.body && JSON.parse(options.body));
  return new Response(JSON.stringify(found ?? {}), { status:found ? 200 : 404 });
};

// Deferred scripts all run before this event, so app.js has built the page by now.
addEventListener("DOMContentLoaded", () => {
  const byId = id => document.getElementById(id);
  const make = (tag, text, cls) => Object.assign(document.createElement(tag),
    { textContent:text, className:cls ?? "" });

  const email = byId("email"), label = document.querySelector("label[for=email]");
  const pick = make("select");
  pick.id = "pick";
  RECORDED.samples.forEach((s, i) => pick.append(new Option(s.label, i)));
  const key = make("p", RECORDED.samples[0].note, "note");
  key.setAttribute("aria-live", "polite");
  const choose = i => {
    pick.value = i;
    email.value = RECORDED.samples[i].text;
    key.textContent = RECORDED.samples[i].note;
    byId("extract").click();
  };
  pick.onchange = () => choose(pick.value);
  byId("try").addEventListener("click", () => choose(0));
  const pickLabel = make("label", "Synthetic email");
  pickLabel.htmlFor = "pick";
  label.before(pickLabel, pick, key);
  label.textContent = "Read-only here: reading your own email needs the server (run it from the code).";
  email.readOnly = true;
  byId("sample").hidden = true;

  for (const input of document.querySelectorAll("#fields input")) input.readOnly = true;
  const button = document.querySelector("#carrier button");
  button.hidden = true;
  button.before(make("p", "Counts are locked: scoring your own needs the model on the server. " +
    "Pick a demo carrier above.", "note"));

  byId("h-queue").after(make("p", "Works in this tab only. Reloading clears it.", "note"));
});
