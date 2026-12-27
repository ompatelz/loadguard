// Static demo: runs before app.js and answers its API calls. Samples and risk scores are lookups in
// RECORDED (see build_demo.py). Any other email is read here by the real extract.py, in Pyodide.
// The review board really runs here, in memory.
const board = [];
let nextId = 1;
let engine;  // Promise of the Python reader; nothing is downloaded until a visitor's own email needs it
const realFetch = window.fetch.bind(window);  // Pyodide loads its own files through this
const sameCounts = (a, b) => Object.keys(a).every(k => a[k] === b[k]);

function python() {
  return engine ??= (async () => {
    const { loadPyodide } = await import("./pyodide/pyodide.mjs");
    const py = await loadPyodide();
    const source = await realFetch("extract.py");
    if (!source.ok) throw new Error(source.status);
    py.FS.writeFile("extract.py", await source.text());
    py.runPython(`
import json
from datetime import date
from extract import build_batch, build_card

def read(text, today):
    return json.dumps(build_card(text, date.fromisoformat(today)))

def read_batch(payload, today):
    emails = json.loads(payload)
    try:
        return json.dumps(build_batch(emails["pasted"], emails["files"], date.fromisoformat(today)))
    except ValueError as error:
        return json.dumps({"detail": str(error)})
`);
    return { card:py.globals.get("read"), batch:py.globals.get("read_batch") };
  })().catch(() => {
    engine = undefined;  // let the next press try again
    throw new Error("Could not load Python in this browser. Try again, or run the app from the code.");
  });
}

const localToday = () => new Date().toLocaleDateString("en-CA");  // the visitor's own YYYY-MM-DD

async function cardFor(text, loading) {
  const sample = RECORDED.samples.find(s => s.text === text);
  if (sample) return { ...sample.card, source:"Recorded result, not run just now." };
  if (!text.trim()) throw new Error("Paste an email first.");
  if (!engine) loading?.();
  const read = (await python()).card;
  const today = localToday();
  return { ...JSON.parse(read(text, today)),
    source:`Live: extract.py read this in your browser, as if today were ${today}.` };
}

async function answer(url, body) {
  if (url === "/api/extract") return cardFor(body.text, () => {
    const waiting = document.querySelector("#card .empty");
    if (waiting) waiting.textContent = "Downloading Python from this site (first time only).";
  });
  if (url === "/api/batch") {
    if (body.pasted === RECORDED.batch.pasted && !body.files.length) {
      return { ...RECORDED.batch.result, source:"Recorded result, not run just now." };
    }
    if (!engine) {
      document.querySelector("#batch-status").textContent =
        "Downloading Python from this site (first time only).";
    }
    return JSON.parse((await python()).batch(JSON.stringify(body), localToday()));
  }
  if (url === "/api/risk") return RECORDED.risk.find(r => sameCounts(r.input, body))?.result;
  if (url === "/api/carriers") return RECORDED.carriers;
  if (url === "/api/model") return RECORDED.model;
  if (url === "/api/queue" && !body) return board;
  if (url === "/api/queue") {
    const card = await cardFor(body.text);
    if (card.is_load === false) return { detail:card.flags[0].message };  // as the server does
    board.unshift({ id:nextId, status:"pending", ...card });
    board.length = Math.min(board.length, 20);  // the server keeps 20 per visitor
    return { id:nextId++ };
  }
  const row = board.find(r => url === `/api/queue/${r.id}`);
  if (row) row.status = body.status;
  return row;
}
window.fetch = async (url, options) => {
  if (!String(url).startsWith("/api/")) return realFetch(url, options);
  const found = await answer(url, options?.body && JSON.parse(options.body));
  const status = !found ? 404 : found.detail ? 422 : 200;
  return new Response(JSON.stringify(found ?? {}), { status });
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
  pick.append(new Option("My own email", "own"));
  const key = make("p", RECORDED.samples[0].note, "note");
  key.setAttribute("aria-live", "polite");
  const choose = (i, focus) => {
    pick.value = i;
    const sample = RECORDED.samples[i];
    email.value = sample?.text ?? "";
    email.dispatchEvent(new Event("input"));  // app.js clears the old ticket
    key.textContent = sample?.note ?? "";
    if (sample) byId("extract").click();
    else if (focus) email.focus();  // arrowing through the list must not move focus
  };
  pick.onchange = () => choose(pick.value);
  email.addEventListener("input", () => {
    const i = RECORDED.samples.findIndex(s => s.text === email.value);
    pick.value = i < 0 ? "own" : i;
    key.textContent = RECORDED.samples[i]?.note ?? "";
  });
  const pickLabel = make("label", "Synthetic email, or your own");
  pickLabel.htmlFor = "pick";
  label.before(pickLabel, pick, key);
  label.textContent = "Paste your own broker email over this one, then press Extract load.";
  const privacy = make("p", "Your text stays in this tab: it is not sent anywhere. The first time, " +
    "your browser downloads Python (several MB) from this site to run the project's extraction " +
    "code. The samples show recorded results.", "note");
  privacy.id = "privacy";
  email.setAttribute("aria-describedby", "privacy");
  email.after(privacy);
  byId("sample").textContent = "Clear and paste my own";
  byId("sample").onclick = () => choose("own", true);

  for (const input of document.querySelectorAll("#fields input")) input.readOnly = true;
  const button = document.querySelector("#carrier button");
  button.hidden = true;
  button.before(make("p", "Counts are locked: scoring your own needs the model on the server. " +
    "Pick a demo carrier above.", "note"));

  byId("h-queue").after(make("p", "Works in this tab only. Reloading clears it.", "note"));
});
