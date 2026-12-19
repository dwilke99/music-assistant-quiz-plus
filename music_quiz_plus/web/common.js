/* Shared helpers of the Musikquiz Plus pages, in the style of the Music Assistant Music Quiz. */
"use strict";
// Icons: Lucide (https://lucide.dev), ISC License, Copyright (c) Lucide Icons and Contributors
const ICONS = {"music":"<path d=\"M21 16V3a1 1 0 0 0-1.28-.96l-10 2.917a1 1 0 0 0-.72.96V19\"/><circle cx=\"18\" cy=\"16\" r=\"3\"/><circle cx=\"6\" cy=\"19\" r=\"3\"/>","mic-vocal":"<path d=\"m11 7.601-5.994 8.19a1 1 0 0 0 .1 1.298l.817.818a1 1 0 0 0 1.314.087L15.09 12\"/><path d=\"M16.5 21.174C15.5 20.5 14.372 20 13 20c-2.058 0-3.928 2.356-6 2s-2.775-3.369-1.5-4.5\"/><circle cx=\"16\" cy=\"7\" r=\"5\"/>","calendar-clock":"<path d=\"M16 2v3\"/><path d=\"M17 15.5v1.7l1 .625\"/><path d=\"M21 8.936V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h3.935\"/><path d=\"M3 9h9.873\"/><path d=\"M8 2v3\"/><circle cx=\"17\" cy=\"17\" r=\"5\"/>","timer":"<line x1=\"10\" x2=\"14\" y1=\"2\" y2=\"2\"/><line x1=\"12\" x2=\"15\" y1=\"14\" y2=\"11\"/><circle cx=\"12\" cy=\"14\" r=\"8\"/>","users":"<path d=\"M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2\"/><path d=\"M16 3.128a4 4 0 0 1 0 7.744\"/><path d=\"M22 21v-2a4 4 0 0 0-3-3.87\"/><circle cx=\"9\" cy=\"7\" r=\"4\"/>","play":"<path d=\"M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z\"/>","eye":"<path d=\"M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0\"/><circle cx=\"12\" cy=\"12\" r=\"3\"/>","skip-forward":"<path d=\"M21 4v16\"/><path d=\"M6.029 4.285A2 2 0 0 0 3 6v12a2 2 0 0 0 3.029 1.715l9.997-5.998a2 2 0 0 0 .003-3.432z\"/>","qr-code":"<rect width=\"5\" height=\"5\" x=\"3\" y=\"3\" rx=\"1\"/><rect width=\"5\" height=\"5\" x=\"16\" y=\"3\" rx=\"1\"/><rect width=\"5\" height=\"5\" x=\"3\" y=\"16\" rx=\"1\"/><path d=\"M21 16h-3a2 2 0 0 0-2 2v3\"/><path d=\"M21 21v.01\"/><path d=\"M12 7v3a2 2 0 0 1-2 2H7\"/><path d=\"M3 12h.01\"/><path d=\"M12 3h.01\"/><path d=\"M12 16v.01\"/><path d=\"M16 12h1\"/><path d=\"M21 12v.01\"/><path d=\"M12 21v-1\"/>","trophy":"<path d=\"M10 14.66V17a1 1 0 0 1-1 1 2 2 0 0 0-2 2v2\"/><path d=\"M14 14.66V17a1 1 0 0 0 1 1 2 2 0 0 1 2 2v2\"/><path d=\"M17.916 10H19.5A2.5 2.5 0 0 0 22 7.5V5a1 1 0 0 0-1-1h-3\"/><path d=\"M4 22h16\"/><path d=\"M6 9a6 6 0 0 0 12 0V3a1 1 0 0 0-1-1H7a1 1 0 0 0-1 1z\"/><path d=\"M6.084 10H4.5A2.5 2.5 0 0 1 2 7.5V5a1 1 0 0 1 1-1h3\"/>","zap":"<path d=\"M15.914 4a1.5 1.5 0 0 0-2.474-1.561l-9 9A1.5 1.5 0 0 0 5.5 14h4.002a.5.5 0 0 1 .471.666L8.086 20a1.5 1.5 0 0 0 2.475 1.56l9-9A1.5 1.5 0 0 0 18.5 10h-3.997a.5.5 0 0 1-.472-.667z\"/>","check":"<path d=\"M20 6 9 17l-5-5\"/>","x":"<path d=\"M18 6 6 18\"/><path d=\"m6 6 12 12\"/>","circle-help":"<circle cx=\"12\" cy=\"12\" r=\"10\"/><path d=\"M9 9.5a3 2.5 0 0 1 6 0c0 2-2 2-3 3.5\"/><path d=\"M12 17h.01\"/>","disc-3":"<circle cx=\"12\" cy=\"12\" r=\"10\"/><path d=\"M6 12c0-1.7.7-3.2 1.8-4.2\"/><circle cx=\"12\" cy=\"12\" r=\"2\"/><path d=\"M18 12c0 1.7-.7 3.2-1.8 4.2\"/>","rewind":"<path d=\"M12 6a2 2 0 0 0-3.414-1.414l-6 6a2 2 0 0 0 0 2.828l6 6A2 2 0 0 0 12 18z\"/><path d=\"M22 6a2 2 0 0 0-3.414-1.414l-6 6a2 2 0 0 0 0 2.828l6 6A2 2 0 0 0 22 18z\"/>","audio-waveform":"<path d=\"M2 13a2 2 0 0 0 2-2V7a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0V4a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0v-4a2 2 0 0 1 2-2\"/>","text-cursor-input":"<path d=\"M12 20h-1a2 2 0 0 1-2-2 2 2 0 0 1-2 2H6\"/><path d=\"M13 8h7a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2h-7\"/><path d=\"M5 16H4a2 2 0 0 1-2-2v-4a2 2 0 0 1 2-2h1\"/><path d=\"M6 4h1a2 2 0 0 1 2 2 2 2 0 0 1 2-2h1\"/><path d=\"M9 6v12\"/>","sparkles":"<path d=\"M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z\"/><path d=\"M20 2v4\"/><path d=\"M22 4h-4\"/><circle cx=\"4\" cy=\"20\" r=\"2\"/>","flag":"<path d=\"M4 22V4a1 1 0 0 1 .4-.8A6 6 0 0 1 8 2c3 0 5 2 7.333 2q2 0 3.067-.8A1 1 0 0 1 20 4v10a1 1 0 0 1-.4.8A6 6 0 0 1 16 16c-3 0-5-2-8-2a6 6 0 0 0-4 1.528\"/>","square":"<rect width=\"18\" height=\"18\" x=\"3\" y=\"3\" rx=\"2\"/>","plus":"<path d=\"M5 12h14\"/><path d=\"M12 5v14\"/>","circle-check":"<circle cx=\"12\" cy=\"12\" r=\"10\"/><path d=\"m16 9-5.5 5.5L8 12\"/>","hourglass":"<path d=\"M5 22h14\"/><path d=\"M5 2h14\"/><path d=\"M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22\"/><path d=\"M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2\"/>","layers":"<path d=\"M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z\"/><path d=\"M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12\"/><path d=\"M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17\"/>","clock":"<circle cx=\"12\" cy=\"12\" r=\"10\"/><path d=\"M12 6v6l4 2\"/>","tv":"<path d=\"m17 2-5 5-5-5\"/><rect width=\"20\" height=\"15\" x=\"2\" y=\"7\" rx=\"2\"/>","arrow-left":"<path d=\"m12 19-7-7 7-7\"/><path d=\"M19 12H5\"/>","arrow-right":"<path d=\"M5 12h14\"/><path d=\"m12 5 7 7-7 7\"/>","copy":"<rect width=\"14\" height=\"14\" x=\"8\" y=\"8\" rx=\"2\" ry=\"2\"/><path d=\"M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2\"/>","log-in":"<path d=\"m10 17 5-5-5-5\"/><path d=\"M15 12H3\"/><path d=\"M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4\"/>","ellipsis-vertical":"<circle cx=\"12\" cy=\"12\" r=\"1\"/><circle cx=\"12\" cy=\"5\" r=\"1\"/><circle cx=\"12\" cy=\"19\" r=\"1\"/>","timer-off":"<path d=\"M10 2h4\"/><path d=\"M4.6 11a8 8 0 0 0 1.7 8.7 8 8 0 0 0 8.7 1.7\"/><path d=\"M7.4 7.4a8 8 0 0 1 10.3 1 8 8 0 0 1 .9 10.2\"/><path d=\"m2 2 20 20\"/><path d=\"M12 12v-2\"/>","circle-x":"<circle cx=\"12\" cy=\"12\" r=\"10\"/><path d=\"m15 9-6 6\"/><path d=\"m9 9 6 6\"/>","target":"<circle cx=\"12\" cy=\"12\" r=\"10\"/><circle cx=\"12\" cy=\"12\" r=\"6\"/><circle cx=\"12\" cy=\"12\" r=\"2\"/>","history":"<path d=\"M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8\"/><path d=\"M3 3v5h5\"/><path d=\"M12 7v5l4 2\"/>","party-popper":"<path d=\"M10 2.015a3 3 0 0 1 .836 3.216\"/><path d=\"M14.53 8.849c0-.798.37-1.596 1.755-1.596 1.126 0 1.855-.515 1.855-1.684C18.153 2.948 20.6 2 22 2\"/><path d=\"M15 2h.01\"/><path d=\"M21 16h.01\"/><path d=\"M22 11.764a3 3 0 0 0-4.246.247\"/><path d=\"M22 7h.01\"/><path d=\"M3.828 15.828 8.13 20.13\"/><path d=\"m5.46 11.462 7.001 7\"/><path d=\"M6 3h.01\"/><path d=\"M6.591 8.465a1 1 0 0 1 1.585-.249l7.595 7.454a1 1 0 0 1-.341 1.646l-12.134 4.68A1 1 0 0 1 2 20.713L6.54 8.579z\"/>","music-4":"<path d=\"M21 16V3a1 1 0 0 0-1.28-.96l-10 2.917a1 1 0 0 0-.72.96V19\"/><path d=\"M21 6 9 9.5\"/><circle cx=\"18\" cy=\"16\" r=\"3\"/><circle cx=\"6\" cy=\"19\" r=\"3\"/>","list-music":"<path d=\"M16 5H3\"/><path d=\"M11 12H3\"/><path d=\"M11 19H3\"/><path d=\"M21 16V5\"/><circle cx=\"18\" cy=\"16\" r=\"3\"/>","search":"<path d=\"m21 21-4.34-4.34\"/><circle cx=\"11\" cy=\"11\" r=\"8\"/>"};
const MODE_ICONS = {
  year_guess: "calendar-clock", facts: "sparkles", who_sings: "mic-vocal", intro_blitz: "zap",
  effects: "audio-waveform", lyrics: "text-cursor-input", guess_the_song: "music", music_timeline: "history",
  trivia: "circle-help", title_reveal: "text-cursor-input", title_guess: "music-4", artist_guess: "users",
  mixed: "layers",
};
const QUIZ_NAMES = {
  guess_the_song: "Errate den Song", music_timeline: "Musik-Zeitstrahl", trivia: "Musik-Trivia",
  title_reveal: "Titelenthüllung", year_guess: "Jahr raten", facts: "Hintergrundfragen",
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (name, cls = "") => `<svg class="ic ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
const modeName = (s) => s.mode_label || QUIZ_NAMES[s.quiz_type] || "Musikquiz";
const modeIcon = (s) => MODE_ICONS[s.quiz_type] || "music";

// The clock of the server, so that every screen counts down the same.
let clockOffset = 0;
const syncClock = (s) => { if (typeof s.server_time === "number") clockOffset = s.server_time - Date.now() / 1000; };
const serverNow = () => Date.now() / 1000 + clockOffset;

// Avatars as in Music Assistant: initials on a color that follows from the name.
function initials(name) {
  const words = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  const text = words.length > 1 ? [...words[0]][0] + [...words[words.length - 1]][0] : [...words[0]].slice(0, 2).join("");
  return text.toUpperCase();
}
function hue(name) {
  let hash = 0;
  for (const ch of String(name || "").trim()) hash = (hash * 31 + ch.codePointAt(0)) % 360;
  return hash;
}
const avatar = (name, size = "") => `<span class="avatar ${size}" style="background:hsl(${hue(name)} 60% 45%)">${esc(initials(name))}</span>`;
const teamDot = (team) => (team ? `<i class="team-dot" style="background:${esc(team.color)}" title="Team ${esc(team.name)}"></i>` : "");
const teamOf = (s, p) => (s.teams && s.teams.length && p.team !== undefined && p.team !== null ? s.teams[p.team] : null);

// Players ranked by score; players with the same score share a place.
function rankList(s, opts = {}) {
  const players = [...(s.players || [])].sort((a, b) => b.score - a.score);
  if (!players.length) return `<p class="muted" style="margin-top:10px">Noch keine Spieler</p>`;
  let place = 0, last = null;
  return `<div class="rank-list${opts.cols ? " cols" : ""}">${players.map((p, i) => {
    if (p.score !== last) { place = i + 1; last = p.score; }
    if (opts.skip && opts.skip.has(p.name)) return "";
    const delta = opts.delta ? `<span class="delta">(+${p.points || 0})</span>` : "";
    const me = opts.me && p.name === opts.me ? " me" : "";
    return `<div class="rank-row${me}"><span class="pos">${place}</span>${avatar(p.name)}<span class="name">${esc(p.name)}</span>${teamDot(teamOf(s, p))}<span class="score">${p.score}${delta}</span></div>`;
  }).join("")}</div>`;
}

// The team scores, best first.
function teamList(s) {
  if (!s.teams || !s.teams.length) return "";
  const teams = [...s.teams].sort((a, b) => b.score - a.score);
  return `<div class="rank-list">${teams.map((t, i) => `<div class="rank-row"><span class="pos">${i + 1}</span><span class="avatar" style="background:${esc(t.color)}">${esc(initials(t.name))}</span><span class="name">Team ${esc(t.name)}<span class="muted" style="font-weight:400"> · ${(t.members || []).length}</span></span><span class="score">${t.score}</span></div>`).join("")}</div>`;
}

// Player tiles that show who has answered.
function playerTiles(s, opts = {}) {
  const players = s.players || [];
  if (!players.length) return `<p class="muted" style="margin-top:10px">Noch keine Spieler</p>`;
  return `<div class="tiles" style="margin-top:12px">${players.map((p) => {
    const cls = ["tile"];
    if (opts.answers && p.answered) cls.push("done");
    if (opts.me && p.name === opts.me) cls.push("me");
    const state = opts.answers ? `<span class="state">${icon(p.answered ? "circle-check" : "clock")}</span>` : teamDot(teamOf(s, p));
    return `<div class="${cls.join(" ")}">${avatar(p.name)}<span class="name">${esc(p.name)}</span>${state}</div>`;
  }).join("")}</div>`;
}
const answeredCount = (s) => (s.players || []).filter((p) => p.answered).length;

// The countdown ring; tickRing() keeps it moving.
const RING = 282.7;
const ringHtml = (size = "") => `<div class="ring ${size}"><svg viewBox="0 0 100 100"><circle class="track" cx="50" cy="50" r="45" fill="none" stroke-width="8"/><circle class="arc" cx="50" cy="50" r="45" fill="none" stroke-width="8" stroke-linecap="round" stroke-dasharray="${RING}" stroke-dashoffset="0"/></svg><div class="num"></div></div>`;

// Start and end of what is counted down now, or null.
function countdown(s) {
  const round = s.current_round;
  if (s.phase === "lobby" && s.auto_start_at) return { from: s.auto_start_at - 10, to: s.auto_start_at };
  if (!round) return null;
  if (s.phase === "listening" && round.listen_until) return { from: round.listen_started_at || round.started_at, to: round.listen_until };
  if (s.phase === "answering") {
    if (round.stage && round.stage.until) return { from: round.stage.until - round.stage.seconds - 4, to: round.stage.until };
    if (round.deadline) return { from: round.started_at, to: round.deadline };
  }
  if (s.phase === "reveal" && round.auto_advance_at) return { from: round.auto_advance_at - 15, to: round.auto_advance_at };
  return null;
}
function tickTimers(s) {
  const c = countdown(s);
  const left = c ? Math.max(0, c.to - serverNow()) : 0;
  const part = c ? Math.min(1, left / Math.max(1, c.to - c.from)) : 0;
  document.querySelectorAll(".ring").forEach((r) => {
    r.querySelector(".num").textContent = c ? `${Math.ceil(left)}s` : "";
    r.querySelector(".arc").setAttribute("stroke-dashoffset", String(RING * (1 - part)));
  });
  document.querySelectorAll(".timer-bar > div").forEach((b) => { b.style.width = `${(part * 100).toFixed(1)}%`; });
  document.querySelectorAll("[data-count]").forEach((e) => { e.textContent = c ? `${Math.ceil(left)}s` : ""; });
}
const eqHtml = () => `<div class="eq"><span></span><span></span><span></span><span></span><span></span></div>`;
const roundLabel = (s) => (s.current_round && s.round_count ? `Runde ${s.current_round.round_index + 1} / ${s.round_count}` : "");

// What a round asks, the same words on every screen.
function roundPrompt(s) {
  const round = s.current_round || {};
  if (s.phase === "listening") return s.quiz_type === "lyrics" ? "Hör genau hin, gleich stoppt die Musik" : "Hör genau hin, gleich kommt die Frage";
  if (round.lead_in) return "Wie geht es weiter?";
  if (round.question) return round.question;
  if (s.quiz_type === "year_guess") return "Aus welchem Jahr ist der Song?";
  return "Hör genau hin";
}
// Extra hints of a round: stage of the intro blitz, effect.
function roundHints(s) {
  const round = s.current_round || {};
  const hints = [];
  if (s.round_mode_label && s.round_mode_label !== s.mode_label) hints.push(`<span class="chip primary">${icon(modeIcon(s))}${esc(s.round_mode_label)}</span>`);
  if (round.stage) hints.push(`<span class="chip">${icon("timer")}Stufe ${round.stage.index + 1} / ${round.stage.count} · ${round.stage.seconds} s</span><span class="chip primary">${round.stage.points} Punkte</span>`);
  if (round.effect) hints.push(`<span class="chip">${icon("audio-waveform")}${esc(round.effect)}</span>`);
  if (round.hints && round.hints.count) hints.push(`<span class="chip">${icon("text-cursor-input")}${round.hints.shown} von ${round.hints.count} Hinweisen</span>`);
  return hints.join("");
}

// The answer to type, with its hidden letters as empty boxes and its words kept together.
function maskHtml(mask) {
  const words = [];
  let word = [];
  for (const c of mask) {
    if (c === " ") { words.push(word); word = []; continue; }
    word.push(c === null ? `<span class="tile"></span>` : /[\p{L}\p{N}]/u.test(c) ? `<span class="tile on">${esc(c)}</span>` : `<span class="tile sep">${esc(c)}</span>`);
  }
  words.push(word);
  return `<div class="letters">${words.map((w) => `<span class="word">${w.join("")}</span>`).join("")}</div>`;
}

const OPTION_KEYS = "ABCDEFGH";

// What each game mode is about, for the setup and the join screen.
const MODE_TEXT = {
  year_guess: "Song hören und auf dem Handy das Erscheinungsjahr wählen. Punkte nach Abstand.",
  facts: "Song hören, danach eine KI-Frage zu Song oder Künstler.",
  who_sings: "Eine Coverversion läuft: Wer hat das Original gesungen?",
  intro_blitz: "2, dann 5, dann 10 Sekunden vom Songanfang. Wer früher richtig tippt, bekommt mehr Punkte.",
  effects: "Der Song läuft rückwärts, schneller, als Mickymaus oder nur mit Bass. Welcher Song ist es?",
  lyrics: "Die Musik stoppt mitten im Text, alle tippen die nächsten Worte.",
  title_guess: "Song hören und den Titel erraten: aus den Antworten wählen oder eintippen, während nach und nach Buchstaben erscheinen.",
  artist_guess: "Song hören und erraten, wer singt: aus den Antworten wählen oder eintippen, während nach und nach Buchstaben erscheinen.",
  mixed: "Jede Runde eine andere Spielart: Titel, Interpret, Jahr, Intro-Blitz, Verfremdet und Lyrics.",
};

// ---- the award ceremony ----

// The ranking of the game: teams when there are teams, else players; equal scores share a place.
function standings(s) {
  const teams = s.teams && s.teams.length;
  const list = teams
    ? s.teams.map((t) => ({ name: `Team ${t.name}`, short: t.name, score: t.score, color: t.color, members: t.members || [], team: true }))
    : (s.players || []).map((p) => ({ name: p.name, short: p.name, score: p.score }));
  list.sort((a, b) => b.score - a.score);
  let place = 0, last = null;
  list.forEach((e, i) => { if (e.score !== last) { place = i + 1; last = e.score; } e.place = place; });
  return list;
}

function winnerText(s) {
  const list = standings(s);
  const top = list.filter((e) => e.place === 1 && e.score > 0);
  if (!top.length) return "Diesmal gab es keinen Gewinner";
  if (top.length > 1) return `Unentschieden: ${top.map((e) => e.name).join(" und ")}`;
  return `${top[0].name} gewinnt!`;
}

// The podium: second, first and third place side by side, the winner in the middle and highest.
function podiumHtml(s) {
  const list = standings(s).filter((e) => e.score > 0);
  if (!list.length) return "";
  const shown = list.filter((e) => e.place <= 3).slice(0, 3);
  const order = shown.length >= 2 ? [shown[1], shown[0], shown[2]].filter(Boolean) : [shown[0]];
  return `<div class="podium">${order.map((e) => {
    const face = e.team ? `<span class="avatar lg" style="background:${esc(e.color)}">${esc(initials(e.short))}</span>` : avatar(e.name, "lg");
    const who = e.team && e.members.length ? `<small>${esc(e.members.join(", "))}</small>` : "";
    return `<div class="step p${e.place}"><div class="who">${face}<b>${esc(e.name)}</b>${who}<span class="pts">${e.score} Punkte</span></div><div class="block">${e.place}</div></div>`;
  }).join("")}</div>`;
}

// Confetti for the winner, drawn once.
function confettiHtml(count = 60) {
  const colors = ["#03a9f4", "#f5b301", "#4caf50", "#ef4444", "#9c27b0", "#ff9800"];
  let html = "";
  for (let i = 0; i < count; i++) {
    const left = (i * 37) % 100, delay = ((i * 53) % 30) / 10, dur = 3 + ((i * 17) % 20) / 10;
    html += `<i style="left:${left}%;background:${colors[i % colors.length]};animation-delay:${delay}s;animation-duration:${dur}s"></i>`;
  }
  return `<div class="confetti" aria-hidden="true">${html}</div>`;
}
