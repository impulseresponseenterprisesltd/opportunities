"use strict";

const PAGE = 30;
const DAY = 86400000;
const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);

// Compact header when shown inside another site, or when ?embed=1 is given.
let framed = true;
try { framed = window.self !== window.top; } catch { /* cross-origin parent: framed */ }
if (framed || params.get("embed") === "1") document.documentElement.classList.add("embedded");

const state = {
  items: [], categories: {}, shown: PAGE,
  category: params.get("category") || "",
  q: params.get("q") || "",
  when: params.get("when") || "",
  sort: params.get("sort") || "deadline",
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Listing dates are plain days ("2027-01-31"), read as days in the visitor's own calendar.
const toDay = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d); };
const today = () => { const n = new Date(); return new Date(n.getFullYear(), n.getMonth(), n.getDate()); };
const daysLeft = (iso) => Math.round((toDay(iso) - today()) / DAY);
const showDay = (iso, options) => toDay(iso).toLocaleDateString("en-GB", options);
const fold = (text) => text.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");

function externalLink(href, text) {
  const a = el("a", "", text);
  a.href = /^https?:/.test(href) ? href : "#";
  a.target = "_blank";
  a.rel = "noopener";
  return a;
}

function dueBox(item) {
  if (!item.deadline) {
    const box = el("div", "due none");
    box.append(el("b", "", "No date"), el("small", "", "see the post"));
    return box;
  }
  const left = daysLeft(item.deadline);
  const box = el("div", `due${left <= 3 ? " urgent" : left <= 14 ? " soon" : ""}`);
  const sameYear = toDay(item.deadline).getFullYear() === today().getFullYear();
  box.append(
    el("b", "", showDay(item.deadline, { day: "numeric", month: "short" })),
    el("small", "", left === 0 ? "closes today" : left === 1 ? "1 day left"
      : left <= 60 ? `${left} days left` : sameYear ? "deadline" : String(toDay(item.deadline).getFullYear())));
  return box;
}

function row(item) {
  const li = el("li", "item");
  const body = el("div");
  const heading = el("h2");
  const link = externalLink(item.url, item.title);
  link.setAttribute("aria-label", `${item.title} (opens in a new tab)`);
  heading.append(link);
  body.append(heading);
  const where = [item.organisation, item.location].filter(Boolean).join(", ");
  if (where) body.append(el("p", "where", where));
  if (item.summary) body.append(el("p", "about", item.summary));
  const meta = el("p", "meta");
  meta.append(el("strong", "", item.categories.map((c) => state.categories[c]).join(", ")), ` from ${item.source}`);
  if (item.posted) meta.append(`, posted ${showDay(item.posted, { day: "numeric", month: "short", year: "numeric" })}`);
  body.append(meta);
  li.append(dueBox(item), body);
  return li;
}

const compare = {
  deadline: (a, b) => (a.deadline || "9999").localeCompare(b.deadline || "9999"),
  later: (a, b) => (b.deadline || "").localeCompare(a.deadline || ""),
  newest: (a, b) => (b.posted || b.first_seen || "").localeCompare(a.posted || a.first_seen || ""),
};

/** Everything matching the search and deadline filter, before the category is applied. */
function matching() {
  const words = fold(state.q).split(/\s+/).filter(Boolean);
  return state.items.filter((item) => {
    if (state.when === "dated" && !item.deadline) return false;
    if (Number(state.when) && !(item.deadline && daysLeft(item.deadline) <= Number(state.when))) return false;
    return words.every((word) => item.text.includes(word));
  });
}

function render() {
  const found = matching();
  const counts = {};
  for (const item of found) for (const c of item.categories) counts[c] = (counts[c] || 0) + 1;
  for (const button of $("cats").children) {
    const key = button.dataset.category;
    button.setAttribute("aria-pressed", String(key === state.category));
    button.lastChild.textContent = (key ? counts[key] || 0 : found.length).toLocaleString("en");
  }

  const list = found.filter((i) => !state.category || i.categories.includes(state.category)).sort(compare[state.sort]);
  $("results").replaceChildren(...list.slice(0, state.shown).map(row));
  $("more").hidden = list.length <= state.shown;
  $("status").textContent = list.length
    ? `${list.length.toLocaleString("en")} ${list.length === 1 ? "listing" : "listings"}`
    : "Nothing matches. Try fewer words, another category or any deadline.";

  const query = new URLSearchParams();
  if (params.get("embed")) query.set("embed", params.get("embed"));
  for (const key of ["category", "q", "when", "sort"]) {
    if (state[key] && !(key === "sort" && state.sort === "deadline")) query.set(key, state[key]);
  }
  try { history.replaceState(null, "", query.size ? `?${query}` : location.pathname); } catch { /* sandboxed frame */ }
}

function update(changes) {
  Object.assign(state, { shown: PAGE }, changes);
  render();
}

function showUpdated(data) {
  const time = new Date(data.updated);
  const text = time.toLocaleString("en-GB", { day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" });
  const old = Date.now() - time > 4 * DAY;
  $("updated").textContent = `Last updated ${text}.${old ? " Updates seem to have stopped, so check each post carefully." : ""}`;
}

function showSources(sources) {
  $("source-list").replaceChildren(...sources.map((source) => {
    const li = el("li");
    li.append(externalLink(source.home, source.name), `: ${source.count.toLocaleString("en")}`);
    if (source.credit) li.append(` (${source.credit})`);
    if (!source.ok) li.append(source.count ? ", not reached last time, showing earlier listings" : ", not reached last time");
    return li;
  }));
}

async function start() {
  let data;
  try {
    const reply = await fetch("data/opportunities.json", { cache: "no-cache" });
    if (!reply.ok) throw new Error(reply.status);
    data = await reply.json();
  } catch {
    $("status").textContent = "The listings could not be loaded. Check your connection and reload the page.";
    return;
  }
  state.categories = data.categories;
  if (!data.categories[state.category]) state.category = "";
  if (!compare[state.sort]) state.sort = "deadline";
  state.items = data.items.filter((item) => !item.deadline || daysLeft(item.deadline) >= 0);
  for (const item of state.items) item.text = fold([item.title, item.organisation, item.location, item.summary, item.source].join(" "));

  for (const [key, label] of [["", "All"], ...Object.entries(data.categories)]) {
    const button = el("button", "", label);
    button.type = "button";
    button.dataset.category = key;
    button.append(el("span"));
    button.addEventListener("click", () => update({ category: key }));
    $("cats").append(button);
  }

  $("q").value = state.q;
  for (const key of ["when", "sort"]) {
    $(key).value = state[key];
    if ($(key).selectedIndex < 0) { $(key).selectedIndex = 0; state[key] = $(key).value; }
    $(key).addEventListener("change", () => update({ [key]: $(key).value }));
  }
  let timer;
  $("q").addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => update({ q: $("q").value.trim() }), 150);
  });
  $("controls").addEventListener("submit", (event) => { event.preventDefault(); $("results").focus(); });
  $("more").addEventListener("click", () => {
    const first = state.shown;
    state.shown += PAGE;
    render();
    $("results").children[first]?.querySelector("a").focus();
  });

  showUpdated(data);
  showSources(data.sources);
  render();
  $("cats").querySelector('[aria-pressed="true"]').scrollIntoView({ block: "nearest", inline: "center" });
}

start();
