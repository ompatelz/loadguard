const $ = id => document.getElementById(id);
const still = matchMedia("(prefers-reduced-motion: reduce)");
const SAMPLE = `FW: FW: urgent!! need a truck

hey - got one for u, details are messy sorry
PU Dallas, TX 1/6 (dock 4, call ahead)
DEL: Atlanta, GA 1/8

53' reefer, produce. 42,000 lbs
note: 2nd sheet says 44,500 lbs??
no rate from shipper yet, send me your number
thx`;
const BATCH_SAMPLE = `${SAMPLE}
---
Load available
Pickup: Chicago, IL 1/7
Delivery: Columbus, OH 1/8
Dry van, 38,000 lbs
Rate $1,450
---
can you cover this?
Memphis, TN to Tulsa, OK
flatbed, pickup 1/9
paying $2.40/mile`;
const LABELS = { inspections:"Inspections", states:"States inspected in", violations:"Violations",
  oos:"Out-of-service orders", driver_oos:"Driver OOS", vehicle_oos:"Vehicle OOS",
  prior_crashes:"Prior crashes", prior_fatalities:"Prior fatalities",
  prior_injuries:"Prior injuries" };

// textContent only: email text is untrusted and must never become HTML.
function el(tag, text, cls) {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function svg(tag, attrs = {}, text) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
}
async function call(url, body) {
  const res = await fetch(url, body && { method:"POST",
    headers:{ "Content-Type":"application/json" }, body:JSON.stringify(body) });
  if (res.status === 429) throw new Error("Too many requests. Wait a minute and try again.");
  if (res.status === 413) throw new Error("Too much to read at once. Try fewer or smaller emails.");
  if (!res.ok) {
    const { detail } = await res.json().catch(() => ({}));
    throw new Error(typeof detail === "string" ? detail
      : `Request failed (${res.status}). Check the input.`);
  }
  return res.json();
}
const show = v => v === null ? "Missing" : typeof v === "object"
  ? `$${v.amount.toLocaleString("en-US")}${v.type === "per_mile" ? " /mile" : " flat"}`
  : typeof v === "number" ? `${v.toLocaleString("en-US")} lbs` : String(v);
const pct = x => `${(x * 100).toFixed(1)}%`;
const dp3 = x => (x + 1e-9).toFixed(3);  // half-up, so 0.4275 reads 0.428 like the README
const lane = f => `${f.origin ?? "Unknown origin"} to ${f.destination ?? "unknown destination"}`;
const fail = target => e => $(target).replaceChildren(el("p", e.message, "empty"));

/* load ticket */
function laneRoad() {
  const road = svg("svg", { class:"lane-road", "aria-hidden":"true" });
  for (const cls of ["base", "mid"]) {
    road.append(svg("line", { class:cls, x1:"2%", x2:"98%", y1:22, y2:22 }));
  }
  road.append(svg("circle", { cx:"3%", cy:22, r:11 }), svg("circle", { cx:"97%", cy:22, r:11 }));
  return road;
}
function renderCard(card) {
  if (card.is_load === false) {
    $("card").replaceChildren(el("p", "Not a load", "stamp"), el("p", card.flags[0].message, "note"));
    if (card.source) $("card").prepend(el("p", card.source, "note"));
    $("reply").textContent = "No reply drafted.";
    return;
  }
  const warned = new Set(card.flags.map(f => f.field));
  const f = card.fields;
  const sign = el("div", undefined, "sign");
  for (const [label, city, date] of [["From", f.origin, f.pickup_date],
                                     ["To", f.destination, f.delivery_date]]) {
    const side = el("div");
    side.append(el("span", label), el("strong", city ?? "Unknown"),
      el("span", date ?? "No date found"));
    sign.append(side);
  }
  const fields = el("dl", undefined, "fields");
  for (const [k, v] of Object.entries(f)) {
    const box = el("div", undefined, warned.has(k) ? "field flagged" : "field");
    if (k === "rate") box.classList.add("wide-field");
    const name = k.replace("_lbs", "").replaceAll("_", " ");
    box.append(el("dt", name[0].toUpperCase() + name.slice(1) + (warned.has(k) ? " (check)" : "")),
      // Two rates: show both rather than "Missing".
      el("dd", v === null && card.flags.find(x => x.field === k && x.kind === "conflict")
        ?.message.replace(/^Conflicting \w+: |\.$/g, "") || show(v)));
    fields.append(box);
  }
  const n = card.flags.length;
  const flags = el("ul", undefined, "flags");
  card.flags.forEach(x => flags.append(el("li", x.message)));
  if (!n) flags.append(el("li", "No missing or conflicting fields.", "ok"));
  $("card").replaceChildren(sign, laneRoad(), fields,
    el("p", n ? `${n} to confirm` : "Complete", n ? "stamp" : "stamp ok"), flags);
  if (card.source) $("card").prepend(el("p", card.source, "note"));  // set by the static demo
  $("reply").textContent = card.reply;
}
// A shown ticket must always belong to the email on screen: edits clear it, late answers are dropped.
let latest = 0;
function stale(message) {
  latest++;
  $("card").replaceChildren(el("p", message, "empty"));
  $("reply").textContent = "";
}
function extract() {
  stale("Reading the email.");
  const mine = latest;
  return call("/api/extract", { text:$("email").value })
    .then(card => mine === latest && renderCard(card))
    .catch(e => mine === latest && stale(e.message));
}

/* many emails to CSV */
let csv = "", batchRun = 0;
function clearBatch(message) {
  batchRun++;
  csv = "";
  $("download").disabled = true;
  $("rows").replaceChildren();
  $("batch-status").textContent = message;
}
function renderRows(rows) {
  const table = el("table");
  table.insertRow().append(...["Email", "From", "To", "Pickup", "Delivery", "Equipment", "Weight",
    "Rate", "To check"].map(h => el("th", h)));
  for (const r of rows) {
    const rate = r.rate === null ? null : { amount:r.rate, type:r.rate_type };
    const row = table.insertRow();
    row.append(...[r.source, r.origin, r.destination, r.pickup_date, r.delivery_date,
      r.equipment, r.weight_lbs, rate].map(v => el("td", v === null ? "" : show(v))),
      el("td", r.to_check || "Nothing flagged"));
    [...row.cells].forEach((cell, i) => cell.dataset.label = table.rows[0].cells[i].textContent);
  }
  const box = $("rows");
  box.replaceChildren(table);
  box.tabIndex = box.scrollWidth > box.clientWidth ? 0 : -1;  // a tab stop only if it scrolls
}
async function runBatch() {
  clearBatch("Reading the emails.");
  const mine = batchRun;
  try {
    const picked = [...$("files").files];
    if (picked.length > 50) throw new Error("Choose 50 files or fewer.");
    if (picked.some(f => f.size > 1e6)) throw new Error("Each file must be under 1 MB.");
    const files = await Promise.all(picked.map(async f => ({ name:f.name, text:await f.text() })));
    const result = await call("/api/batch", { pasted:$("pasted").value, files });
    if (mine !== batchRun) return;
    csv = result.csv;
    renderRows(result.rows);
    $("download").disabled = false;
    const flagged = result.rows.filter(r => r.to_check).length;
    $("batch-status").textContent = (result.source ? `${result.source} ` : "") +
      `${result.rows.length} rows, ${flagged} with something to check. ` +
      "A row with nothing flagged can still be wrong.";
  } catch (e) {
    if (mine === batchRun) clearBatch(e.message);
  }
}
function download() {
  // The byte order mark makes Excel read the file as UTF-8.
  const a = el("a");
  a.href = URL.createObjectURL(new Blob(["\ufeff", csv], { type:"text/csv" }));
  a.download = "loads.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/* review board */
async function loadQueue() {
  const rows = await call("/api/queue");
  const focused = document.activeElement?.getAttribute("aria-label");
  const columns = [["pending", "Pending"], ["approved", "Approved"], ["rejected", "Rejected"]]
    .map(([status, title]) => {
      const column = el("div", undefined, `column ${status}`);
      const mine = rows.filter(r => r.status === status);
      const heading = el("h3", title);
      heading.append(el("span", mine.length));
      column.append(heading);
      if (!mine.length) column.append(el("p", status === "pending"
        ? "Nothing waiting. Send a load from the ticket." : `No ${status} loads.`, "empty"));
      for (const r of mine) {
        const item = el("article", undefined, "load");
        const flags = r.flags.length;
        item.append(el("strong", lane(r.fields)),
          el("p", `#${r.id} · ${r.fields.equipment ?? "Equipment missing"} · ` +
            `rate ${r.fields.rate ? show(r.fields.rate) : "missing"} · ` +
            `${flags} ${flags === 1 ? "flag" : "flags"}`));
        for (const [next, text] of [["approved", "Approve"], ["rejected", "Reject"]]) {
          if (next === r.status) continue;
          const b = el("button", text);
          b.setAttribute("aria-label", `${text} load ${r.id}`);
          b.onclick = () => call(`/api/queue/${r.id}`, { status:next })
            .then(loadQueue).catch(fail("queue"));
          item.append(b);
        }
        column.append(item);
      }
      return column;
    });
  $("queue").replaceChildren(...columns);
  if (focused) {
    // The clicked button is gone after a move; keep the keyboard on the same load.
    const id = focused.split(" ").pop();
    $("queue").querySelector(`[aria-label$=" load ${CSS.escape(id)}"]`)?.focus();
  }
}

/* risk gauge: 0 to 100%, with a tick at the sample average */
function gauge(p, average) {
  const at = (x, r) => [180 - r * Math.cos(Math.PI * x), 180 - r * Math.sin(Math.PI * x)];
  const root = svg("svg", { class:"gauge", viewBox:"0 0 360 200", role:"img",
    "aria-label":`Gauge from 0 to 100 percent reading ${pct(p)}; sample average ${pct(average)}` });
  const [inner, outer] = [at(average, 124), at(average, 156)];
  root.append(svg("path", { d:`M${at(0, 140)}A140 140 0 0 1 ${at(1, 140)}` }),
    svg("line", { class:"average", x1:inner[0], y1:inner[1], x2:outer[0], y2:outer[1] }));
  const needle = svg("line", { class:"needle", x1:180, y1:180, x2:180, y2:58 });
  needle.style.transform = `rotate(${p * 180 - 90}deg)`;
  root.append(needle, svg("circle", { cx:180, cy:180, r:10 }),
    svg("text", { x:40, y:198, "text-anchor":"middle" }, "0%"),
    svg("text", { x:320, y:198, "text-anchor":"middle" }, "100%"));
  return root;
}
function renderRisk(r) {
  if (r.probability === null) return $("risk").replaceChildren(el("p", r.message, "empty"));
  const reading = el("div", undefined, "reading");
  reading.append(el("span", pct(r.probability), "big"));
  const factors = el("ul", undefined, "factors");
  r.drivers.forEach(d => {
    const item = el("li");
    item.append(el("span", d.factor[0].toUpperCase() + d.factor.slice(1)),
      el("span", `${d.effect} the estimate`));
    factors.append(item);
  });
  $("risk").replaceChildren(gauge(r.probability, r.sample_average), reading,
    el("p", "Estimated chance of at least one reported crash in the next 12 months. " +
      `Sample average: ${pct(r.sample_average)}.`, "note"),
    el("p", r.disclaimer, "note"), el("h3", "What moved the number"), factors);
}
function estimate() {
  const body = Object.fromEntries([...new FormData($("carrier"))].map(([k, v]) => [k, Number(v)]));
  return call("/api/risk", body).then(renderRisk).catch(fail("risk"));
}

/* measured results */
function calibration(deciles) {
  const max = 0.5, x = v => 46 + v / max * 260, y = v => 270 - v / max * 260;
  const root = svg("svg", { class:"chart", viewBox:"0 0 320 312", role:"img",
    "aria-label":"Observed against predicted crash rate for ten equal groups of test carriers" });
  for (const v of [0, 0.1, 0.2, 0.3, 0.4, 0.5]) {
    root.append(svg("line", { class:"grid", x1:46, x2:306, y1:y(v), y2:y(v) }),
      svg("text", { x:40, y:y(v) + 4, "text-anchor":"end" }, `${v * 100}%`),
      svg("text", { x:x(v), y:288, "text-anchor":"middle" }, `${v * 100}%`));
  }
  root.append(svg("line", { class:"ideal", x1:x(0), y1:y(0), x2:x(max), y2:y(max) }),
    svg("text", { x:176, y:308, "text-anchor":"middle" }, "Predicted (dashed line is perfect)"));
  for (const d of deciles) {
    const dot = svg("circle", { cx:x(d.predicted), cy:y(d.observed), r:5 });
    dot.append(svg("title", {}, `Predicted ${pct(d.predicted)}, observed ${pct(d.observed)}`));
    root.append(dot);
  }
  return root;
}
function renderResults(m) {
  const table = el("table");
  table.insertRow().append(...["Model", "ROC AUC", "PR AUC", "Brier (lower is better)",
    "Precision in top 10%"].map(h => el("th", h)));
  const best = m.baselines.logistic_inspections_and_prior_crashes;
  for (const [name, s] of [
    ["Always predict the average", m.baselines.base_rate],
    ["Logistic: inspection count only", m.baselines.logistic_inspections_only],
    ["Logistic: inspections + prior crashes", best],
    ["LightGBM (shipped)", m.lightgbm]]) {
    const row = table.insertRow();
    if (s === m.lightgbm) row.className = "shipped";
    row.append(el("td", name), el("td", dp3(s.roc_auc)), el("td", dp3(s.pr_auc)),
      el("td", s.brier.toFixed(4)), el("td", pct(s.top_decile_precision)));
  }
  const [low, high] = m.auc_gain_over_best_baseline_95ci;
  const gain = (m.lightgbm.roc_auc - best.roc_auc).toFixed(3);
  const wrap = el("div", undefined, "scroll");
  wrap.tabIndex = 0;
  wrap.append(table);
  const left = el("div"), right = el("div"), grid = el("div", undefined, "results-grid");
  left.append(wrap, el("p",
    `The model barely beats a two-feature logistic regression: ROC AUC +${gain} ` +
    `(95% interval ${low} to ${high}).`, "verdict"),
    el("p", `${m.test.toLocaleString("en-US")} test carriers out of ` +
      `${m.carriers.toLocaleString("en-US")}; crashes counted ${m.label_window}.`, "note"));
  right.append(calibration(m.calibration_by_decile),
    el("p", "Each dot is a tenth of the test carriers: predicted against observed crash rate.", "note"));
  grid.append(left, right);
  const emails = el("table");
  emails.insertRow().append(...["Synthetic emails", "Fields right", "Wrong value", "Not found",
    "Emails fully right"].map(h => el("th", h)));
  for (const [name, s] of [["Development (rules tuned on these)", m.extraction.development],
                           ["Held out (rules not tuned on these)", m.extraction.held_out]]) {
    emails.insertRow().append(...[name, `${s.correct} of ${s.fields}`, s.wrong_value, s.not_found,
      `${s.emails_fully_correct} of ${s.emails}`].map(v => el("td", v)));
  }
  const emailWrap = el("div", undefined, "scroll");
  emailWrap.tabIndex = 0;
  emailWrap.append(emails);
  const limits = el("ul", undefined, "limits");
  [
    "Mostly exposure: fleets inspected more are on the road more. It does not measure safety per mile.",
    "No fleet size or company age. Only carriers with at least one inspection are covered.",
    "One time split: different test carriers, same label period. Late crash reports may be missing.",
    "One author wrote the rules and both email sets, so the held-out score is optimistic. " +
      "Real broker email is messier.",
    "Extraction handles one load per email, English, US dates, and City, ST places.",
    "The review board has no login; a browser cookie only keeps visitors apart.",
  ].forEach(text => limits.append(el("li", text)));
  $("results").replaceChildren(grid, el("h3", "Email extraction"), emailWrap,
    el("h3", "Limitations"), limits);
}

/* hero: the truck drives the route once */
function drive() {
  const route = document.querySelector("#hero-map .route");
  const truck = document.querySelector("#hero-map .truck");
  const length = route.getTotalLength();
  const place = t => {
    const d = t * length, p = route.getPointAtLength(d);
    const q = route.getPointAtLength(Math.min(d + 2, length));
    const angle = Math.atan2(q.y - p.y, q.x - p.x) * 180 / Math.PI;
    truck.setAttribute("transform", `translate(${p.x} ${p.y}) rotate(${angle})`);
    route.style.strokeDasharray = `${d} ${length}`;
  };
  if (still.matches) return place(0.62);
  const start = performance.now();
  const step = now => {
    const t = Math.min((now - start) / 2600, 1);
    place(0.92 * t * t * (3 - 2 * t));
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

const edited = () => stale("Email changed. Press Extract load.");
$("email").oninput = edited;
$("sample").onclick = () => { $("email").value = SAMPLE; edited(); };
$("extract").onclick = extract;
$("try").onclick = () => {
  $("files").value = "";
  $("pasted").value = BATCH_SAMPLE;
  $("batch").focus({ preventScroll:true });
  $("download").scrollIntoView();  // the result, not the input, is what was asked for
  runBatch().then(() => {
    if (csv && document.activeElement === $("batch")) $("download").focus({ preventScroll:true });
  });
};
$("batch").onclick = runBatch;
$("download").onclick = download;
$("pasted").oninput = $("files").onchange = () => clearBatch("Input changed. Press Read emails.");
$("save").onclick = () => call("/api/queue", { text:$("email").value })
  .then(loadQueue).then(() => {
    $("h-queue").tabIndex = -1;  // the keyboard follows the page to the board
    $("h-queue").focus({ preventScroll:true });
    $("s-queue").scrollIntoView();
  })
  .catch(fail("card"));

for (const [name, label] of Object.entries(LABELS)) {
  const wrap = el("label", label), input = el("input");
  Object.assign(input, { name, type:"number", min:0, required:true, step:1 });
  wrap.append(input);
  $("fields").append(wrap);
}
call("/api/carriers").then(carriers => {
  for (const name of Object.keys(carriers)) $("demo").append(el("option", name));
  const fill = () => {
    for (const [k, v] of Object.entries(carriers[$("demo").value])) $("carrier").elements[k].value = v;
    return estimate();
  };
  $("demo").onchange = fill;
  $("demo").selectedIndex = 1;
  fill();
}).catch(fail("risk"));
$("carrier").onsubmit = e => { e.preventDefault(); estimate(); };
// A shown estimate must always belong to the counts on screen.
$("carrier").oninput = () => $("risk").replaceChildren(
  el("p", "Counts changed. Press Estimate risk.", "empty"));

drive();
$("email").value = SAMPLE;
extract();
// The queue call sets the visitor cookie, so it runs once at load before any save.
loadQueue().catch(fail("queue"));
call("/api/model").then(renderResults).catch(fail("results"));
