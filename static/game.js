// ---------- helpers ----------
const $ = id => document.getElementById(id);
const ROUND_NAMES = ["Round of 16", "Quarter-finals", "Semi-finals", "Final"];
const ROUND_SIZES = [8, 4, 2, 1];                          // matches per round

const esc = s => String(s).replace(/[&<>"']/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = v => Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const wait = ms => sleep($("fast").checked ? ms * 0.2 : ms);   // "Fast" shortens every pause

// ---------- state ----------
let state = { rounds: [], cards: {}, stats: [], champion: null, leaderboard: [], last: null };
let selected = null;                                       // {ri, i}: the match in the arena
let busy = false, auto = false;
let token = 0;                                             // bumped to cancel an unfinished animation

// Talk to the Flask server (GET if no body, POST if a body is given).
async function api(path, body) {
  const options = body === undefined ? {} :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}

// ---------- cards ----------
function flagHTML(card, extra = "") {
  if (!card.iso2) return `<div class="flag fallback ${extra}">${esc(card.iso3)}</div>`;
  return `<img class="flag ${extra}" src="https://flagcdn.com/w40/${card.iso2}.png" alt="" data-code="${esc(card.iso3)}">`;
}
// If a flag image cannot load (offline), show the country code in a box instead.
document.addEventListener("error", e => {
  const img = e.target;
  if (img.tagName === "IMG" && img.classList.contains("flag")) {
    const box = document.createElement("div");
    box.className = img.className + " fallback";
    box.textContent = img.dataset.code;
    img.replaceWith(box);
  }
}, true);

function barHTML(score) {                                  // 10 little blocks, filled by the 0-100 score
  const filled = Math.round(score / 10);
  return Array.from({ length: 10 }, (_, k) => `<i class="${k < filled ? "on" : ""}"></i>`).join("");
}

function cardHTML(name, side, st) {
  const c = st.cards[name];
  const rows = st.stats.map(s => `
    <div class="stat" data-stat="${s.stat}" title="${esc(s.unit)}">
      <div class="stat-line"><span class="stat-name">${esc(s.label)}</span>
        <span class="stat-val">${fmt(c.values[s.stat])}</span></div>
      <div class="bar">${barHTML(c.scores[s.stat])}</div>
    </div>`).join("");
  return `<article class="card ${c.rarity} ${side}">
      <div class="card-head"><span class="rarity">${c.rarity}</span><span class="rank">#${c.overall_rank}</span></div>
      ${flagHTML(c)}
      <h3 class="country">${esc(name)}</h3>
      <p class="region">${esc(c.region)}</p>
      ${c.nickname ? `<p class="nick">"${esc(c.nickname)}"</p>` : ""}
      <div class="stats">${rows}</div>
    </article>`;
}

// ---------- the duel: cards face off, stat by stat ----------
async function typeText(el, text, animate, my) {
  if (!animate || $("fast").checked) { el.textContent = text; return; }
  for (let i = 1; i <= text.length; i++) {
    el.textContent = text.slice(0, i);
    await sleep(18);
    if (my !== token) return;
  }
}

async function showMatch(m, st, ri, animate) {
  const my = ++token;                                      // any older animation stops when it sees a new token
  const r = m.result;
  $("arena").innerHTML = `
    <div class="duel">
      ${cardHTML(m.a, "left", st)}
      <div class="vs">
        <div class="vs-round">${ROUND_NAMES[ri]}</div>
        <div class="vs-text">VS</div>
        <div class="score"><span id="scoreA">0</span> : <span id="scoreB">0</span></div>
      </div>
      ${cardHTML(m.b, "right", st)}
    </div>
    <div class="verdict" id="verdict">&nbsp;</div>
    <div class="commentary" id="commentary"></div>
    <div id="actions"></div>`;
  const [cardA, cardB] = $("arena").querySelectorAll(".card");
  if (animate) { await wait(600); if (my !== token) return; }   // let the cards slide in

  let a = 0, b = 0;
  for (const row of r.rows) {                              // one stat at a time
    const rowA = cardA.querySelector(`.stat[data-stat="${row.stat}"]`);
    const rowB = cardB.querySelector(`.stat[data-stat="${row.stat}"]`);
    if (animate) {
      rowA.classList.add("active"); rowB.classList.add("active");
      await wait(500); if (my !== token) return;
    }
    rowA.classList.remove("active"); rowB.classList.remove("active");
    const winRow = row.winner === m.a ? rowA : row.winner === m.b ? rowB : null;
    if (winRow) {
      const loseRow = winRow === rowA ? rowB : rowA;
      winRow.classList.add("win"); loseRow.classList.add("lose");
      winRow.querySelector(".stat-val").insertAdjacentHTML("beforeend", '<i class="plus">+1</i>');
      row.winner === m.a ? a++ : b++;
    } else {
      rowA.classList.add("tie"); rowB.classList.add("tie");
    }
    $("scoreA").textContent = a; $("scoreB").textContent = b;
    if (animate) { await wait(500); if (my !== token) return; }
  }

  (r.winner === m.a ? cardA : cardB).classList.add("winner");   // the verdict
  (r.winner === m.a ? cardB : cardA).classList.add("loser");
  $("verdict").innerHTML = `${esc(r.winner)} WINS!` +
    (r.tiebreak ? "<small>level on stats, decided by overall rank</small>" : "");
  if (animate) { await wait(500); if (my !== token) return; }

  await typeText($("commentary"), r.commentary, animate, my);
  if (my !== token) return;
  const how = r.judged_by === "llm" ? "AI commentary" :
              r.judged_by === "mock" ? "Template commentary" : "Fallback commentary (AI text was rejected)";
  $("actions").innerHTML = `<span class="tag">${how}</span><button class="small" id="replayBtn">Replay</button>`;
  $("replayBtn").onclick = () => { if (!busy) showMatch(m, st, ri, true); };
}

// ---------- bracket ----------
function teamRow(match, name) {
  const c = state.cards[name];
  let cls = "team " + c.rarity;
  if (match.result) cls += match.result.winner === name ? " winner" : " loser";
  return `<div class="${cls}">${flagHTML(c, "mini")}<span>${esc(name)}</span></div>`;
}

function renderBracket() {
  const bracket = $("bracket");
  bracket.innerHTML = "";
  ROUND_SIZES.forEach((size, ri) => {
    const column = document.createElement("div");
    column.className = "round";
    column.innerHTML = `<div class="round-name">${ROUND_NAMES[ri].toUpperCase()}</div>`;
    const matches = state.rounds[ri] || [];
    for (let i = 0; i < size; i++) {
      const match = matches[i];
      const box = document.createElement("div");
      box.className = "match";
      if (!match) {
        box.classList.add("empty");
        box.innerHTML = '<div class="team">TBD</div><div class="team">TBD</div>';
      } else {
        box.innerHTML = teamRow(match, match.a) + teamRow(match, match.b);
        if (selected && selected.ri === ri && selected.i === i) box.classList.add("selected");
        if (match.result) box.onclick = () => {            // click a finished match to view it again
          if (busy) return;
          selected = { ri, i };
          renderBracket();
          showMatch(match, state, ri, false);
        };
      }
      column.appendChild(box);
    }
    bracket.appendChild(column);
  });
}

// ---------- champion + leaderboard ----------
function renderFinale() {
  $("finale").hidden = !state.champion;
  if (!state.champion) return;
  $("champion").innerHTML = `<p class="champ-banner">CHAMPION</p>` + cardHTML(state.champion, "champ", state);
  $("leaderboard").innerHTML = `<h2>LEADERBOARD</h2><table>
    <tr><th>#</th><th>COUNTRY</th><th>MATCHES</th><th>WINS</th><th>STATS</th></tr>
    ${state.leaderboard.map((r, n) => `<tr><td>${n + 1}</td><td>${esc(r.country)}</td>
      <td>${r.matches_played}</td><td>${r.wins}</td><td>${r.stats_won}</td></tr>`).join("")}
  </table>`;
}

function updateButtons() {
  const playable = state.rounds.length > 0 && !state.champion;
  $("newBtn").disabled = busy || auto;
  $("nextBtn").disabled = busy || auto || !playable;
  $("autoBtn").disabled = (busy && !auto) || !playable;
  $("autoBtn").textContent = auto ? "Stop" : "Play all";
}

function render() { renderBracket(); renderFinale(); updateButtons(); }
function setMessage(text) { $("message").textContent = text; }
function arenaHint(text) { token++; $("arena").innerHTML = `<p class="hint">${text}</p>`; }

// ---------- actions ----------
async function newTournament() {
  busy = true; updateButtons(); setMessage("");
  try {
    state = await api("/api/new", { mock: !$("useAI").checked });
    selected = null;
    arenaHint("16 countries drawn! Press NEXT MATCH or PLAY ALL.");
  } catch (e) { setMessage(e.message); }
  busy = false; render();
}

async function playNext() {
  busy = true; updateButtons(); setMessage("");
  try {
    const next = await api("/api/next", {});               // the server plays the match (SQL + optional AI)
    if (next.last) {
      const { ri, i } = next.last;
      selected = { ri, i };
      renderBracket();                                      // outline the match; its result is still hidden
      await showMatch(next.rounds[ri][i], next, ri, true);  // animate the duel
    }
    state = next;                                           // only now reveal the result in the bracket
  } catch (e) { setMessage(e.message); auto = false; }
  busy = false; render();
}

async function playAll() {
  if (auto) { auto = false; updateButtons(); return; }      // the button acts as "Stop"
  auto = true; updateButtons();
  while (auto && !state.champion) {
    await playNext();
    if (auto && !state.champion) await wait(900);
  }
  auto = false; updateButtons();
}

$("newBtn").onclick = newTournament;
$("nextBtn").onclick = playNext;
$("autoBtn").onclick = playAll;

// On page load, show the tournament that is already running (if any).
api("/api/state").then(s => {
  state = s;
  if (s.last) {
    selected = { ri: s.last.ri, i: s.last.i };
    showMatch(s.rounds[s.last.ri][s.last.i], s, s.last.ri, false);
  } else {
    arenaHint(s.rounds.length ? "Press NEXT MATCH or PLAY ALL." : "Press NEW TOURNAMENT to draw 16 random countries.");
  }
  render();
}).catch(() => { arenaHint("Press NEW TOURNAMENT to draw 16 random countries."); render(); });
