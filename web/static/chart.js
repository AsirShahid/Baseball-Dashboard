// The chart explorer: an SVG scatter (or a rotatable 3D cloud) drawn from /api/chart.
// No dependencies.
(function () {
  "use strict";
  var root = document.getElementById("explorer");
  if (!root) return;

  var NS = "http://www.w3.org/2000/svg";
  var svg = document.getElementById("c-svg");
  var plot = document.getElementById("plot");
  var tip = document.getElementById("tip");
  var $ = function (id) { return document.getElementById("c-" + id); };
  var ranged = false;        // Range shows both season menus; Season one (#c-span)
  var MENUS = JSON.parse(document.getElementById("c-menus").textContent);
  var PRESETS = JSON.parse(document.getElementById("c-presets-data").textContent);
  var init = JSON.parse(document.getElementById("c-state").textContent);
  var DEFAULTS = { team: ["pit:ERA+", "bat:wRC+"], bat: ["wRC+", "WAR"], pit: ["FIP", "ERA"] };
  var LATEST = root.dataset.latest;
  var LADDER = [0, 1, 5, 10];
  (function () {
    var n;
    for (n = 20; n <= 250; n += 10) LADDER.push(n);
    for (n = 300; n <= 1000; n += 50) LADDER.push(n);
    for (n = 1500; n <= 10000; n += 500) LADDER.push(n);
  })();

  var state = {
    view: init.view, kind: init.kind, x: init.x, y: init.y, z: init.z || "",
    season: init.season || LATEST, to: init.to || init.season || LATEST,
    split: init.split === "season" || init.path === "1", path: init.path === "1", era: init.era === "1",
    trend: init.trend === "1", color: init.rank === "1" ? "rank" : (init.color || "rank"),
    logos: init.logos !== "0", mean: init.mean !== "0", min: init.min || "q",
    team: init.team || "", league: init.league || "", pos: init.pos || "",
    age_min: init.age_min || "", age_max: init.age_max || "",
    // Career year (1 is his first season, -1 his last) and rookie (db.ROOKIE: "1" AL/NL, "mlb" all majors, "0" past it).
    yr_min: yearEnd(init.yr_min), yr_max: yearEnd(init.yr_max),
    rookie: ["1", "mlb", "0"].indexOf(init.rookie) !== -1 ? init.rookie : "",
    find: "", picks: [].concat(init.find || []).map(function (v) { return String(v).trim(); }).filter(Boolean), labels: init.labels || "standouts", only: init.only === "1" && !!init.team,
    ranges: parseRanges(init.f)
  };
  var data = null, shown = [], pinned = null, hovered = null, loads = 0, labelShort = "";
  // ------------------------------------------------------------ career year (Stathead's "Year (of player's career)")
  function yearEnd(raw) { var n = parseInt(raw, 10); return n && n >= -40 && n <= 40 ? String(n) : ""; }
  function nth(n) { var t = n % 100; return n + (t >= 11 && t <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" })[n % 10] || "th"); }
  function yearName(v) { v = +v; return v > 0 ? nth(v) : v === -1 ? "last" : nth(-v) + "-to-last"; }
  function yearOptions() {
    var out = [["", "Any"]], n;
    for (n = 1; n <= 25; n++) out.push([String(n), nth(n)]);
    out.push(["-1", "Last"]);
    for (n = 2; n <= 10; n++) out.push([String(-n), nth(n) + "-to-last"]);
    return out;
  }
  function careerOn() { return state.yr_min !== "" || state.yr_max !== "" || !!state.rookie; }
  function careerText() {   // "from his 1st season to his 5th, in his rookie season (AL/NL)", as charts._bio_text
    var lo = state.yr_min, hi = state.yr_max, out = [];
    if (lo !== "" && lo === hi) out.push("in their " + yearName(lo) + " season");
    else if (lo !== "" && hi !== "") out.push("from their " + yearName(lo) + " season to their " + yearName(hi));
    else if (lo !== "") out.push("from their " + yearName(lo) + " season on");
    else if (hi !== "") out.push("up to their " + yearName(hi) + " season");
    var rk = { "1": "in their rookie season (AL/NL)", mlb: "in their rookie season (all majors)", "0": "after their rookie season (AL/NL)" }[state.rookie];
    if (rk) out.push(rk);
    return out.join(", ");
  }
  // The Team menu's clubs: code -> {name, franchise id} (a player's rows carry franchise ids, fids).
  var TEAMS = {};
  // Leagues and divisions in the same menu (data-group): a dot carries the ones he played in (lgs).
  var GROUPS = {};
  Array.prototype.forEach.call($("team").options, function (o) {
    if (o.value && o.hasAttribute("data-group")) GROUPS[o.value] = o.textContent;
    else if (o.value) TEAMS[o.value] = { name: o.textContent, fid: o.dataset.fid ? +o.dataset.fid : null };
  });
  // Team charts: players whose name matches Find, and the clubs they played for.
  var clubCache = {}, typedFetch = null;   // a name -> the clubs he played for, from /api/chart/find
  var rot = { yaw: -0.6, pitch: 0.35, zoom: 1 };
  // Zoom: a 2D window in data units ({x: [lo, hi], y: [lo, hi]}) or null for
  // everything; geo is the last 2D geometry, for turning screen points into data.
  var zoom = null, geo = null, dragMode = "box";
  var pointers = {}, gesture = null, lastTap = null, frame = 0;
  function schedule() {
    if (frame) return;
    frame = requestAnimationFrame(function () { frame = 0; draw(); });
  }

  // ------------------------------------------------------------ helpers
  function make(tag, attrs, parent) {
    var node = document.createElementNS(NS, tag);
    for (var key in attrs) node.setAttribute(key, attrs[key]);
    if (parent) parent.appendChild(node);
    return node;
  }
  function fold(text) {
    return String(text || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }
  function show(v, kind) {
    if (v == null) return "";
    if (kind === "pct1") return (v * 100).toFixed(1) + "%";
    if (kind === "avg") return v.toFixed(3).replace(/^(-?)0\./, "$1.");
    if (kind === "d0") return Math.round(v).toLocaleString();
    if (kind === "d1") return v.toFixed(1);
    if (kind === "ip") { var outs = Math.round(v * 3); return Math.floor(outs / 3).toLocaleString() + "." + (outs % 3); }
    if (kind === "pctl") return Math.round(v) + "th pct";
    return v.toFixed(2);
  }
  function tickText(v, kind, step) {
    if (kind === "pct1") return (v * 100).toFixed(step * 100 < 1 ? 1 : 0) + "%";
    if (kind === "avg") return v.toFixed(step < 0.01 ? 3 : 2).replace(/^(-?)0\./, "$1.");
    if (kind === "ip") return Math.round(v).toLocaleString();
    if (kind === "pctl") return Math.round(v);
    var d = step < 0.1 ? 2 : step < 1 ? 1 : 0;
    return Math.abs(v) >= 1000 ? Math.round(v).toLocaleString() : v.toFixed(d);
  }
  function ticks(lo, hi, want) {
    var raw = (hi - lo) / Math.max(want, 1);
    if (!(raw > 0) || !isFinite(raw)) return { values: [], step: 1 };
    var power = Math.pow(10, Math.floor(Math.log10(raw)));
    var step = [1, 2, 2.5, 5, 10].map(function (m) { return m * power; })
      .filter(function (s) { return s >= raw; })[0] || raw;
    var out = [];
    for (var v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(+v.toFixed(10));
    return { values: out, step: step };
  }
  function ramp(t) {
    var stops = [[229, 72, 77], [249, 115, 22], [70, 167, 88]];
    t = Math.max(0, Math.min(1, t));
    var i = t < 0.5 ? 0 : 1, k = (t - i * 0.5) / 0.5;
    var c = stops[i].map(function (a, j) { return Math.round(a + (stops[i + 1][j] - a) * k); });
    return "rgb(" + c.join(",") + ")";
  }
  function percentile(rows, key, better) {
    var sorted = rows.map(function (r) { return r[key]; }).sort(function (a, b) { return a - b; });
    var n = sorted.length;
    rows.forEach(function (row) {
      var lo = 0, hi = n;
      while (lo < hi) { var mid = (lo + hi) >> 1; if (sorted[mid] < row[key]) lo = mid + 1; else hi = mid; }
      var below = lo, end = lo;
      while (end < n && sorted[end] === row[key]) end++;
      var share = n > 1 ? (below + (end - below - 1) / 2) / (n - 1) : 0.5;
      row["_p" + key] = better ? share : 1 - share;
    });
  }
  // Stat ranges (?f=HR:30:,K%::20; team charts bat:HR:200:), the Players and Teams tables'
  // parameter. The server keeps a point when its value, as the table shows it, is inside every
  // range (charts.chart_ranges); this keeps the list, the chips and the form. At most 8.
  function rangeNumber(text) {
    text = String(text == null ? "" : text).trim();
    if (!text) return null;
    var v = Number(text);
    return isFinite(v) ? v : null;
  }
  function parseRanges(raw) {
    var found = [];
    String(raw || "").split(",").forEach(function (part) {
      var bits = part.trim().split(":");
      if (bits.length < 3) return;
      var hi = rangeNumber(bits.pop()), lo = rangeNumber(bits.pop()), k = bits.join(":");
      if (!k || (lo === null && hi === null)) return;
      if (lo !== null && hi !== null && lo > hi) { var t = lo; lo = hi; hi = t; }
      found = found.filter(function (r) { return r.key !== k; });
      found.push({ key: k, lo: lo, hi: hi });
    });
    return found.slice(-8);
  }
  function rangePart(r) { return r.key + ":" + (r.lo === null ? "" : r.lo) + ":" + (r.hi === null ? "" : r.hi); }
  function rangeLabel(k) {
    var c = COLS[k];
    if (!c) return k;
    var head = c[4] || c[0];
    return state.view === "team" ? (k.indexOf("pit:") === 0 ? "Pitching " : "Hitting ") + head : head;
  }
  function rangeNum(v, k) {
    var c = COLS[k];
    return c && (c[2] === "avg" || c[2] === "p3") ? v.toFixed(3).replace(/^(-?)0\./, "$1.") : String(v);
  }
  function rangeText(r) {   // "HR \u2265 30", "K% \u2264 20", "ERA 2.5\u20133.5", as on the tables
    var name = rangeLabel(r.key);
    if (r.lo !== null && r.hi !== null) return name + " " + rangeNum(r.lo, r.key) + "\u2013" + rangeNum(r.hi, r.key);
    if (r.lo !== null) return name + " \u2265 " + rangeNum(r.lo, r.key);
    return name + " \u2264 " + rangeNum(r.hi, r.key);
  }
  function key() { return state.view === "team" ? "team" : state.kind; }
  // "107 catchers", not "107 hitters", when the Position filter is on: the chart title line (and the
  // saved image's subtitle) must say who is on the chart.
  var POS_WORDS = {
    C: ["catchers", "catcher"], "1B": ["first basemen", "first baseman"], "2B": ["second basemen", "second baseman"],
    "3B": ["third basemen", "third baseman"], SS: ["shortstops", "shortstop"], OF: ["outfielders", "outfielder"],
    DH: ["designated hitters", "designated hitter"], SP: ["starting pitchers", "starting pitcher"],
    RP: ["relief pitchers", "relief pitcher"]
  };
  function whoLabel(kind, pos, single) {
    var w = POS_WORDS[pos || ""];
    if (w) return w[single ? 1 : 0];
    return kind === "pit" ? (single ? "pitcher" : "pitchers") : (single ? "hitter" : "hitters");
  }
  function menu() {
    if (state.view === "player") return MENUS[state.kind].map(function (g) { return [g[0], g[1], ""]; });
    var out = [];
    MENUS.bat.forEach(function (g) { out.push(["Hitting: " + g[0], g[1], "bat:"]); });
    MENUS.pit.forEach(function (g) { out.push(["Pitching: " + g[0], g[1], "pit:"]); });
    return out;
  }
  var COLS = {};
  function indexColumns() {
    COLS = {};
    menu().forEach(function (g) { g[1].forEach(function (c) { COLS[g[2] + c[0]] = c; }); });
  }
  var TEAM_COLORS = {};

  // ------------------------------------------------------------ controls
  function fillSelect(select, options, value) {
    select.textContent = "";
    options.forEach(function (o) { select.appendChild(new Option(o[1], o[0])); });
    select.value = value;
  }
  function fillStats() {
    indexColumns();
    ["x", "y", "z"].forEach(function (id) {
      var select = $(id);
      select.textContent = "";
      if (id === "z") select.appendChild(new Option("None (2D)", ""));
      menu().forEach(function (g) {
        var box = document.createElement("optgroup");
        box.label = g[0];
        g[1].forEach(function (c) {
          var head = c[4] || c[0];
          var label = head + (c[1] && c[1] !== head ? "  \u00b7  " + c[1] : "");
          box.appendChild(new Option(label, g[2] + c[0]));
        });
        select.appendChild(box);
      });
      if (id === "z" ? state.z && !COLS[state.z] : !COLS[state[id]]) state[id] = id === "z" ? "" : DEFAULTS[key()][id === "x" ? 0 : 1];
      select.value = state[id];
    });
    var presets = $("presets");
    presets.textContent = "";
    PRESETS[key()].forEach(function (p) {
      var b = document.createElement("button");
      b.type = "button"; b.textContent = p[0];
      b.addEventListener("click", function () { state.x = p[1]; state.y = p[2]; state.z = ""; fillStats(); load(); });
      presets.appendChild(b);
    });
  }
  function syncControls() {
    Array.prototype.forEach.call($("view").children, function (b) { b.classList.toggle("on", b.dataset.v === state.view); });
    Array.prototype.forEach.call($("kind").children, function (b) { b.classList.toggle("on", b.dataset.v === state.kind); });
    var players = state.view === "player";
    $("kind").hidden = !players;
    // Rows and sections for one view only (data-only="player" or "team").
    Array.prototype.forEach.call(root.querySelectorAll("[data-only]"), function (el) { el.hidden = el.dataset.only !== state.view; });
    $("find").placeholder = players ? "Player name" : "Team name";   // one, for the view on show
    $("only").disabled = !state.team;
    $("season").value = state.season; $("to").value = state.to;
    if (state.to !== state.season) ranged = true;
    $("span").dataset.mode = ranged ? "range" : "one";
    Array.prototype.forEach.call($("span").querySelectorAll("[data-set]"), function (b) {
      b.classList.toggle("on", (b.dataset.set === "range") === ranged);
    });
    // Latest / Last 5 / All time and the eras (Stathead's quick picks, always shown): the one matching the seasons is lit.
    $("eras").hidden = false;
    [$("quick"), $("eras")].forEach(function (box) {
      Array.prototype.forEach.call(box.querySelectorAll("[data-lo]"), function (b) {
        b.classList.toggle("on", b.dataset.lo === String(state.season) && b.dataset.hi === String(state.to));
      });
    });
    var unit = state.kind === "pit" ? "IP" : "PA";
    $("min-label").textContent = "Min " + unit;
    var span = +state.to !== +state.season;
    // FanGraphs' ladder (62 options with Qualified), for seasons and spans alike.
    var nums = LADDER.slice();
    if (state.min !== "q" && nums.indexOf(+state.min) === -1) nums.push(+state.min);
    nums.sort(function (a, b) { return a - b; });
    var opts = [["q", "Qualified"]].concat(nums.map(function (n) { return [String(n), n.toLocaleString()]; }));
    opts.push(["__custom", "Other number\u2026"]);
    fillSelect($("min"), opts, state.min);
    var pos = state.kind === "pit" ? [["", "All"], ["SP", "Starters"], ["RP", "Relievers"]]
      : [["", "All"], ["C", "C"], ["1B", "1B"], ["2B", "2B"], ["3B", "3B"], ["SS", "SS"], ["OF", "OF"], ["DH", "DH"]];
    fillSelect($("pos"), pos, state.pos);
    var ages = [["", "Any"]];
    for (var age = 17; age <= 50; age++) ages.push([String(age), String(age)]);
    fillSelect($("age_min"), ages, state.age_min); fillSelect($("age_max"), ages, state.age_max);
    Array.prototype.forEach.call($("age-quick").children, function (b) { b.classList.toggle("on", b.dataset.ages === state.age_min + ":" + state.age_max); });
    fillSelect($("yr_min"), yearOptions(), state.yr_min); fillSelect($("yr_max"), yearOptions(), state.yr_max);
    Array.prototype.forEach.call($("yr-quick").children, function (b) { b.classList.toggle("on", b.dataset.yrs === state.yr_min + ":" + state.yr_max); });
    $("rookie").value = state.rookie; $("rookie-note").hidden = !state.rookie || state.rookie === "0";
    $("split").closest(".crow").hidden = !span;   // Season by season and Trajectories mean something over a range only
    $("team").value = state.team; $("league").value = state.league; $("only").checked = state.only;
    $("split").checked = state.split; $("path").checked = state.path; $("era").checked = state.era;
    $("split").disabled = !span; $("path").disabled = !span || !!state.z;
    // Trend line, logos and trajectories are drawn on 2D charts only.
    ["trend", "logos", "path"].forEach(function (id) {
      var label = $(id).parentNode;
      if (label.dataset.title === undefined) label.dataset.title = label.title || "";
      if (state.z) $(id).disabled = true; else if (id !== "path") $(id).disabled = false;
      label.title = state.z ? "2D charts only (clear Depth to use it)" : label.dataset.title;
    });
    $("find").value = state.find; $("labels").value = state.labels; $("color").value = state.color;
    renderChips(); renderRanges();
    $("mean").checked = state.mean; $("trend").checked = state.trend; $("logos").checked = state.logos;
  }
  function params(forUrl) {
    var out = new URLSearchParams();
    var d = DEFAULTS[key()];
    if (state.view !== "team") out.set("view", state.view);
    if (state.view === "player" && state.kind !== "bat") out.set("kind", state.kind);
    if (!forUrl || state.season !== LATEST || state.to !== LATEST) out.set("season", state.season);
    if (state.to !== state.season) out.set("to", state.to);
    if (!forUrl || state.x !== d[0]) out.set("x", state.x);
    if (!forUrl || state.y !== d[1]) out.set("y", state.y);
    if (state.z) out.set("z", state.z);
    var span = state.to !== state.season;
    if (span && (state.split || state.path)) out.set("split", "season");
    if (span && state.path && forUrl) out.set("path", "1");   // drawn on the season-by-season data: no refetch
    if (state.era) out.set("era", "1");
    if (state.view === "player") {
      if (state.min !== "q") out.set("min", state.min);
      if (state.pos) out.set("pos", state.pos);
      if (state.age_min) out.set("age_min", state.age_min);
      if (state.age_max) out.set("age_max", state.age_max);
      if (state.yr_min) out.set("yr_min", state.yr_min);
      if (state.yr_max) out.set("yr_max", state.yr_max);
      if (state.rookie) out.set("rookie", state.rookie);
    }
    if (state.league) out.set("league", state.league);
    if (state.ranges.length) out.set("f", state.ranges.map(rangePart).join(","));
    if (forUrl) {
      // The Team menu highlights on the chart; the data stays the whole league, so it is not an API parameter.
      if (state.view === "player" && state.team) { out.set("team", state.team); if (state.only) out.set("only", "1"); }
      if (state.trend) out.set("trend", "1");
      if (state.color !== "rank") out.set("color", state.color);
      if (!state.mean) out.set("mean", "0");
      if (!state.logos) out.set("logos", "0");
      if (state.labels !== "standouts") out.set("labels", state.labels);
      findList().forEach(function (name) { out.append("find", name); });
    }
    return out.toString();
  }
  function writeUrl() {
    var text = params(true).replace(/%2C/g, ",").replace(/%3A/g, ":");
    history.replaceState(null, "", window.location.pathname + (text ? "?" + text : ""));
  }

  // ---------------------------------------------------------------- data
  function load() {
    var ticket = ++loads;
    $("count").textContent = "Loading\u2026";
    writeUrl();
    fetch("/api/chart?" + params(false)).then(function (r) { return r.json(); }).then(function (payload) {
      if (ticket !== loads) return;
      if (payload.error) { data = null; drawMessage(payload.error); return; }
      data = payload;
      data.rows = payload.rows.map(function (values) {
        var row = {};
        payload.fields.forEach(function (f, i) { row[f] = values[i]; });
        return row;
      });
      // Only the ranges the server took (a stat this view lacks, from an old or hand-made link, goes).
      var took = (payload.ranges || []).map(function (r) { return r.key; });
      if (state.ranges.some(function (r) { return took.indexOf(r.key) === -1; })) {
        state.ranges = state.ranges.filter(function (r) { return took.indexOf(r.key) !== -1; });
        writeUrl();
      }
      renderRanges();
      pinned = null; hovered = null; tip.hidden = true;
      zoom = null; rot.zoom = 1;
      table.dirty = true; table.page = 1;
      draw();
    }).catch(function () { drawMessage("Could not load the data. Reload to try again."); });
  }
  function drawMessage(text) {
    svg.textContent = "";
    var width = Math.max(300, Math.floor(plot.clientWidth - 20)), height = 320;
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.setAttribute("width", width); svg.setAttribute("height", height);
    make("text", { x: width / 2, y: height / 2, "text-anchor": "middle", class: "axis-title" }, svg).textContent = text;
    $("count").textContent = ""; $("title").textContent = "";
    // An empty chart still says what was searched; an error (no data) says only the error.
    if (data) { renderSearch(); renderResults(); } else { $("search-text").textContent = text; table.dirty = true; renderResults(); }
  }

  // ---------------------------------------------------------------- draw
  function update() { pinned = null; hovered = null; tip.hidden = true; table.dirty = true; table.page = 1; writeUrl(); draw(); }

  function draw() {
    if (!data) return;
    var ax = data.axes.x, ay = data.axes.y, az = data.axes.z;
    shown = data.rows;
    var players = data.view === "player";
    // Players: the Team menu lights a club's players, everyone else stays (faded); "Only show" hides them.
    var teamOn = players && !!state.team;
    if (teamOn && state.only) {
      // "Only" keeps the club's players plus anyone searched by name, so a player from another club
      // (Arraez beside the Yankees) can be put on the chart for comparison.
      var named = findTerms().map(function (t) { return matcher(t, function (r) { return r.name + " " + r.team + (r.season ? " " + r.season : ""); }); });
      shown = shown.filter(function (r) { return teamHas(r) || named.some(function (f) { return f(r); }); });
    }
    var width = Math.max(300, Math.floor(plot.clientWidth - 20));
    var narrow = width < 560;
    var height = Math.round(Math.max(320, Math.min(660, width * (narrow ? 0.95 : 0.6))));
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.setAttribute("width", width); svg.setAttribute("height", height);
    svg.textContent = "";
    $("title").textContent = ay.label + " against " + ax.label + (az ? " and " + az.label : "") + (data.era ? " (season percentiles)" : "");
    var who = players ? whoLabel(data.kind, data.pos, false) : "teams";
    // Stat ranges are named too: "41 hitters · HR ≥ 30 · 2024".
    var rangeLine = (data.ranges || []).length ? state.ranges.map(rangeText).join(", ") : "";
    $("count").textContent = shown.length.toLocaleString() + " " + (data.split ? (players ? whoLabel(data.kind, data.pos, true) : "team") + "-seasons" : who) +
      (rangeLine ? " \u00b7 " + rangeLine : "") +
      " \u00b7 " + data.label + (data.need ? " \u00b7 " + data.need : "") + (data.notes.length ? " \u00b7 " + data.notes.join(" ") : "");
    if (!shown.length) {
      drawMessage(rangeLine ? "Nothing matches. Widen or remove a stat range" + (players ? ", or lower the minimum." : ".")
        : players ? "No players match. Lower the minimum or widen the filters." : "No teams match.");
      teamNote(players);
      return;
    }
    if (data.era) {
      // Era values are already season percentiles (100 = best) against the full
      // pool; re-ranking the visible points would undo the filters fix.
      shown.forEach(function (r) {
        r._px = r.x / 100; r._py = r.y / 100;
        if (az) r._pz = r.z / 100;
      });
    } else {
      percentile(shown, "x", ax.better);
      percentile(shown, "y", ay.better);
      if (az) percentile(shown, "z", az.better);
    }
    shown.forEach(function (r) { r._score = az ? (r._px + r._py + r._pz) / 3 : (r._px + r._py) / 2; });
    var terms = findTerms();
    // A team and names: any of them lights a dot (the club's players, plus whoever matches a name
    // on any club). ("Only show" has already removed everyone else, so the club needs no highlight there.)
    var lit = teamOn && !state.only;
    var focus = terms.length > 0 || lit;
    svg.classList.toggle("team-on", lit);
    var match = terms.map(function (t) { return matcher(t, function (r) { return r.name + " " + r.team + (r.season ? " " + r.season : ""); }); });
    shown.forEach(function (r) {
      r._found = match.some(function (f) { return f(r); });
      r._hit = r._found || (lit && teamHas(r));
    });
    // A team chart and a player's name: no club is called that, so light up his clubs (each name's own).
    var via = [];
    if (!players) terms.forEach(function (t, i) {
      if (shown.some(match[i])) return;
      var clubs = playerClubs(t.folded, t.typed);
      via.push({ term: t, clubs: clubs });
      if (clubs) shown.forEach(function (r) {
        if (r.season ? clubs.seasons[r.season + ":" + r.team] : clubs.franchises[r.id]) r._hit = true;
      });
    });
    if (az) draw3d(width, height, narrow); else draw2d(width, height, narrow, players, focus);
    // The search sentence, and the results table when the points changed (not on every zoom, pan or turn).
    renderSearch();
    if (table.dirty) renderResults();
    findNote(players, terms, match, via);
    teamNote(players);
    var zoomed = az ? rot.zoom !== 1 : !!zoom;
    $("zreset").classList.toggle("on", zoomed);
    $("zmode").hidden = !!az;
    $("hint").textContent = az
      ? "Drag to rotate \u00b7 pinch, Ctrl + scroll or +/\u2212 to zoom \u00b7 double-tap to reset"
      : labelShort + (dragMode === "box" ? "Drag a box to zoom" : "Drag to pan") +
        " \u00b7 pinch or Ctrl + scroll to zoom \u00b7 double-tap to reset \u00b7 tap a dot for details";
  }

  // ------------------------------------------------------------- team highlight
  // Did he play for the highlighted club in the seasons shown? By franchise (rows carry fids), else by
  // the code on his line (an old link to a club the menu no longer lists).
  function teamHas(r) {
    if (GROUPS[state.team]) return !!r.lgs && r.lgs.indexOf(state.team) !== -1;   // a league or division
    var t = TEAMS[state.team];
    return t && t.fid != null ? !!r.fids && r.fids.indexOf(t.fid) !== -1 : r.team === state.team;
  }
  function teamLabel() { return GROUPS[state.team] || (TEAMS[state.team] ? TEAMS[state.team].name : state.team); }
  // One line under the menu: how many players are lit, or why none are.
  function teamNote(players) {
    var note = $("team-note");
    if (!players || !state.team || !data) { note.hidden = true; return; }
    var rows = data.rows.filter(teamHas).length, who = whoLabel(data.kind, data.pos, false);
    var unit = data.split ? whoLabel(data.kind, data.pos, true) + "-seasons" : who;
    var lit = shown.filter(teamHas);
    var lost = !data.axes.z && lit.length && !lit.some(function (r) { return r._in !== false; });
    var t = TEAMS[state.team], span = data.lo === data.hi ? String(data.lo) : data.lo + "\u2013" + data.hi;
    // A club outside the chosen league (the Red Sox on an NL chart): the data has none of its play.
    var away = state.league && data.league_fids && t && t.fid != null && data.league_fids.indexOf(t.fid) === -1;
    // A league or division the filter leaves out (the AL on an NL-only chart).
    var outside = GROUPS[state.team] && state.league && !rows;
    note.textContent = outside ? "The chart counts " + state.league + " play only. Set Count play in to All of MLB to light the " + teamLabel() + "'s " + who + "."
      : away ? "The " + teamLabel() + " did not play in the " + state.league + " in " + span + ". Set Count play in to All of MLB or the " +
        (state.league.slice(0, 2) === "NL" ? "AL" : "NL") + " to light their " + who + "."
      : rows ? teamLabel() + ": " + rows.toLocaleString() + " of " + data.rows.length.toLocaleString() + " " + unit +
        (state.league ? " (" + state.league + " play only)" : "") + "." + (lost ? " Outside the zoomed area: tap Reset." : "")
      : "No " + teamLabel() + " " + who + " on this chart. The minimum, position or league may leave them out.";
    if (away || outside) { note.hidden = false; return; }
    if (rows && state.min === "q") note.textContent += " Qualified " + who + " only: lower Min " + (data.kind === "pit" ? "IP" : "PA") + " for more.";
    note.hidden = false;
  }

  // ------------------------------------------------------------- find
  // ------------------------------------------------------------- several names
  // Find and highlight keeps a list: each pick (or Enter) becomes a chip with an x, and the box
  // clears for the next name. What is typed but not picked yet lights up too, as before.
  // Links repeat the parameter (find=Aaron Judge&find=Juan Soto); an old find=Arraez still works.
  function findTerms() {
    var out = state.picks.map(function (s) { return { text: s, folded: fold(s), typed: false }; });
    var typed = state.find.trim();
    if (typed && !out.some(function (t) { return t.folded === fold(typed); })) out.push({ text: typed, folded: fold(typed), typed: true });
    return out.filter(function (t) { return t.folded; });
  }
  function findList() { return findTerms().map(function (t) { return t.text; }); }
  // A picked name lights exactly that name when someone on the chart has it ("Ken Griffey" is not
  // "Ken Griffey Jr."); typed text, or a name nobody has, matches anywhere, as Find always did.
  function matcher(term, text) {
    shown.forEach(function (r) {
      if (r._fn === undefined) r._fn = fold(r.name || "");
      if (r._ft === undefined) r._ft = fold(text(r));
    });
    var exact = !term.typed && shown.some(function (r) { return r._fn === term.folded; });
    return exact ? function (r) { return r._fn === term.folded; } : function (r) { return r._ft.indexOf(term.folded) !== -1; };
  }
  function joinNames(list) {
    return list.length < 2 ? list.join("") : list.slice(0, -1).join(", ") + " or " + list[list.length - 1];
  }
  function addPick(text) {
    text = String(text || "").trim();
    clearTimeout(findTimer);
    if (text && !state.picks.some(function (s) { return fold(s) === fold(text); })) state.picks.push(text);
    state.find = ""; $("find").value = "";
    renderChips(); update();
  }
  function dropPick(name) {
    state.picks = state.picks.filter(function (s) { return s !== name; });
    renderChips(); update();
  }
  function renderChips() {
    var box = $("find-chips");
    box.textContent = "";
    state.picks.forEach(function (name) {
      var chip = document.createElement("span"), text = document.createElement("span"), x = document.createElement("button");
      chip.className = "fchip"; text.textContent = name;
      x.type = "button"; x.textContent = "\u00d7"; x.title = "Remove"; x.setAttribute("aria-label", "Remove " + name);
      x.addEventListener("click", function () { dropPick(name); });
      chip.appendChild(text); chip.appendChild(x); box.appendChild(chip);
    });
    if (state.picks.length > 1) {
      var all = document.createElement("button");
      all.type = "button"; all.className = "fchip-clear"; all.textContent = "Clear all";
      all.addEventListener("click", function () { state.picks = []; renderChips(); update(); });
      box.appendChild(all);
    }
    box.hidden = !state.picks.length;
    $("find").placeholder = state.picks.length ? "Add another name" : state.view === "player" ? "Player name" : "Team name";
  }

  // ------------------------------------------------------------- find
  // Team charts: the clubs of the players whose name matches, from /api/chart/find (one lookup per
  // name; what is being typed waits for a pause).
  function playerClubs(needle, typed) {
    var key = needle + "|" + data.lo + "|" + data.hi;
    if (!(key in clubCache)) {
      if (needle.length < 3) return null;
      var go = function () {
        if (key in clubCache) return;
        clubCache[key] = null;
        fetch("/api/chart/find?q=" + encodeURIComponent(needle) + "&season=" + data.lo + "&to=" + data.hi)
          .then(function (r) { return r.json(); })
          .then(function (payload) { clubCache[key] = payload.players || []; schedule(); })
          .catch(function () { clubCache[key] = []; schedule(); });
      };
      if (typed) { clearTimeout(typedFetch); typedFetch = setTimeout(go, 120); } else go();
      return null;
    }
    var found = clubCache[key];
    if (!found) return null;
    var played = found.filter(function (p) { return p.stints.length; });
    if (!played.length) return { players: [], also: [], others: found, seasons: {}, franchises: {} };
    // The best-known match only: "Soto" lighting three players' clubs would light half the league.
    var use = played.slice(0, 1), seasons = {}, franchises = {};
    use.forEach(function (p) { p.stints.forEach(function (s) { seasons[s[0] + ":" + s[1]] = true; franchises[s[2]] = true; }); });
    return { players: use, also: played.slice(1, 4), others: [], seasons: seasons, franchises: franchises };
  }
  // One line under the Find box, so a name that lights nothing up says why
  // (on a phone the chart is a screen above the box).
  function findNote(players, terms, match, via) {
    var note = $("find-note"), parts = [], showPlayers = false;
    note.textContent = "";
    if (!terms.length) { note.hidden = true; return; }
    // Players: what the names found (a highlighted club lights dots of its own). Team charts: what lit up.
    var hits = shown.filter(function (r) { return players ? r._found : r._hit; });
    if (players) {
      var none = terms.filter(function (t, i) { return !shown.some(match[i]); }).map(function (t) { return "\u201c" + t.text + "\u201d"; });
      if (none.length) parts.push("No one on this chart matches " + joinNames(none) + ". The minimum or a filter may leave " + (none.length === 1 ? "him" : "them") + " out.");
    } else {
      via.forEach(function (v) {
        var t = v.term, c = v.clubs;
        if (!c) parts.push(t.folded.length < 3 ? "Type at least 3 letters to find a player\u2019s team." : "Looking for \u201c" + t.text + "\u201d\u2026");
        else if (c.players.length) {
          showPlayers = true;
          parts.push(c.players.map(function (p) {
            var clubs = [];
            p.stints.forEach(function (s) { if (clubs.indexOf(s[1]) === -1) clubs.push(s[1]); });
            return p.name + ": " + clubs.join(", ");
          }).join("; ") + "." + (t.typed && c.also.length ? " Also " + c.also.map(function (p) { return p.name; }).join(", ") +
            ": type more of the name." : ""));
        } else if (c.others.length) parts.push(c.others[0].name + " did not play in " + data.label + ".");
        else parts.push("No team or player matches \u201c" + t.text + "\u201d.");
      });
    }
    if (hits.length && !data.axes.z && !hits.some(function (r) { return r._in !== false; })) {
      parts.push("Outside the zoomed area: tap Reset to see " + (hits.length === 1 ? "it" : "them") + ".");
    }
    if (!parts.length) { note.hidden = true; return; }
    note.appendChild(document.createTextNode(parts.join(" ")));
    if (showPlayers) {
      var button = document.createElement("button");
      button.type = "button"; button.textContent = "Show players";
      button.addEventListener("click", function () { switchView("player", true); });
      note.appendChild(button);
    }
    note.hidden = false;
  }

  function seasonTag(r) { return r.season ? " \u2019" + String(r.season).slice(2) : ""; }

  function draw2d(width, height, narrow, players, focus) {
    var ax = data.axes.x, ay = data.axes.y;
    var m = { l: narrow ? 42 : 56, r: 14, t: 10, b: narrow ? 38 : 44 };
    function extent(k) {
      var lo = Infinity, hi = -Infinity;
      shown.forEach(function (r) { lo = Math.min(lo, r[k]); hi = Math.max(hi, r[k]); });
      var pad = (hi - lo) * 0.07 || Math.abs(hi) * 0.05 || 1;
      return [lo - pad, hi + pad];
    }
    var full = { x: extent("x"), y: extent("y") };
    var ex = zoom ? zoom.x.slice() : full.x, ey = zoom ? zoom.y.slice() : full.y;
    var pw = width - m.l - m.r, ph = height - m.t - m.b;
    geo = { m: m, pw: pw, ph: ph, ex: ex, ey: ey, bx: ax.better, by: ay.better, full: full };
    var clipId = "c-plotclip";
    var clipPath = make("clipPath", { id: clipId }, make("defs", {}, svg));
    make("rect", { x: m.l, y: m.t, width: pw, height: ph }, clipPath);
    var inner = make("g", { "clip-path": "url(#" + clipId + ")" }, svg);
    // "Better" points right and up: lower-is-better axes are flipped.
    function sx(v) { var t = (v - ex[0]) / (ex[1] - ex[0]); return m.l + (ax.better ? t : 1 - t) * pw; }
    function sy(v) { var t = (v - ey[0]) / (ey[1] - ey[0]); return m.t + (ay.better ? 1 - t : t) * ph; }
    var tx = ticks(ex[0], ex[1], narrow ? 4 : 7), ty = ticks(ey[0], ey[1], narrow ? 5 : 6);
    tx.values.forEach(function (v) {
      make("line", { class: "gridline", x1: sx(v), x2: sx(v), y1: m.t, y2: m.t + ph }, svg);
      make("text", { class: "axis", x: sx(v), y: m.t + ph + 14, "text-anchor": "middle" }, svg).textContent = tickText(v, ax.fmt, tx.step);
    });
    ty.values.forEach(function (v) {
      make("line", { class: "gridline", x1: m.l, x2: m.l + pw, y1: sy(v), y2: sy(v) }, svg);
      make("text", { class: "axis", x: m.l - 6, y: sy(v) + 3.5, "text-anchor": "end" }, svg).textContent = tickText(v, ay.fmt, ty.step);
    });
    make("text", { class: "axis-title", x: m.l + pw / 2, y: height - 6, "text-anchor": "middle" }, svg)
      .textContent = ax.label + (ax.better ? "" : "  (lower is better, axis flipped)");
    make("text", { class: "axis-title", "text-anchor": "middle", transform: "translate(12," + (m.t + ph / 2) + ") rotate(-90)" }, svg)
      .textContent = ay.label + (ay.better ? "" : "  (flipped)");

    if (state.mean) {
      var mx = 0, my = 0;
      shown.forEach(function (r) { mx += r.x; my += r.y; });
      mx /= shown.length; my /= shown.length;
      make("line", { class: "mean", x1: sx(mx), x2: sx(mx), y1: m.t, y2: m.t + ph }, inner);
      make("line", { class: "mean", x1: m.l, x2: m.l + pw, y1: sy(my), y2: sy(my) }, inner);
      if (mx >= ex[0] && mx <= ex[1]) make("text", { class: "axis", x: sx(mx) + 4, y: m.t + 10 }, svg).textContent = "avg " + show(mx, ax.fmt);
      if (my >= ey[0] && my <= ey[1]) make("text", { class: "axis", x: m.l + pw - 4, y: sy(my) - 4, "text-anchor": "end" }, svg).textContent = "avg " + show(my, ay.fmt);
    }
    if (state.trend && shown.length > 2) {
      var n = shown.length, sxv = 0, syv = 0, sxx = 0, sxy = 0, syy = 0;
      shown.forEach(function (r) { sxv += r.x; syv += r.y; sxx += r.x * r.x; sxy += r.x * r.y; syy += r.y * r.y; });
      var vx = sxx - sxv * sxv / n, vy = syy - syv * syv / n, cxy = sxy - sxv * syv / n;
      if (vx > 0 && vy > 0) {
        var slope = cxy / vx, icpt = (syv - slope * sxv) / n, r2 = cxy * cxy / (vx * vy);
        var x0 = ex[0], x1 = ex[1];
        var y0 = slope * x0 + icpt, y1 = slope * x1 + icpt;
        make("line", { class: "trend", x1: sx(x0), y1: sy(y0), x2: sx(x1), y2: sy(y1) }, inner);
        make("text", { class: "axis trend-label", x: m.l + 6, y: m.t + ph - 8 }, svg)
          .textContent = "trend r\u00b2 = " + r2.toFixed(2) + (cxy < 0 ? " (negative)" : "");
      }
    }
    shown.forEach(function (r) {
      r._x = sx(r.x); r._y = sy(r.y);
      r._in = r._x >= m.l - 1 && r._x <= m.l + pw + 1 && r._y >= m.t - 1 && r._y <= m.t + ph + 1;
    });
    // Dot size: smaller when crowded, larger as you zoom in.
    var visible = zoom ? shown.filter(function (r) { return r._in; }).length : shown.length;
    shown.forEach(function (r) { r._r = players ? (visible > 1500 ? 3 : visible > 300 ? 4.4 : 5.5) : 7; });

    // Trajectories: each one's seasons in order. With a team highlighted (or shown alone) the lines
    // are its players' seasons with that team; with a name searched, his whole run. The players
    // chosen are the ones who stand out most (their best seasons, a long good run counting more),
    // never the first few in data order.
    shown.forEach(function (r) { r._path = null; r._end = false; });
    var trails = [];
    if (data.split && state.path) {
      var groups = {};
      var teamOn = players && !!state.team;   // highlighted, or "Only show" (shown is then its seasons)
      shown.forEach(function (r) {
        if ((focus || teamOn) && !(r._found || (teamOn && teamHas(r)))) return;
        (groups[r.id] = groups[r.id] || []).push(r);
      });
      var ids = Object.keys(groups).filter(function (id) { return groups[id].length > 1; });
      var weight = function (id) {
        var g = groups[id].map(function (r) { return r._score; }).sort(function (a, b) { return b - a; });
        var top = g.slice(0, 6), total = 0;
        top.forEach(function (v) { total += v; });
        return total / top.length * Math.min(g.length, 6) + (groups[id].some(function (r) { return r._found; }) ? 100 : 0);
      };
      var cap = focus && !teamOn ? 24 : players ? (narrow ? 6 : 10) : 8;
      var chosen = ids.map(function (id) { return [id, weight(id)]; })
        .sort(function (a, b) { return b[1] - a[1]; }).slice(0, cap).map(function (p) { return p[0]; });
      chosen.forEach(function (id, i) {
        var g = groups[id].sort(function (a, b) { return a.season - b.season; });
        var color = ["#f97316", "#60a5fa", "#3ecf8e", "#e879f9", "#facc15", "#f2555a", "#22d3ee", "#a3e635", "#fb7185", "#c4b5fd"][i % 10];
        make("polyline", { class: "path", points: g.map(function (r) { return r._x + "," + r._y; }).join(" "), stroke: color }, inner);
        g.forEach(function (r) { r._path = color; });
        var last = g[g.length - 1];
        last._end = true; trails.push(last);
      });
    }

    var logos = !players && state.logos;
    var layer = make("g", {}, inner);
    var faded = focus || (data.split && state.path);
    shown.filter(function (r) { return r._in; }).sort(function (a, b) { return (a._hit - b._hit) || (!!a._path - !!b._path); }).forEach(function (r) {
      var on = r._hit || r._path;
      var group = make("g", { class: "pt" + (faded && !on ? " faded" : "") + (r._hit ? " hit" : "") }, layer);
      var size = narrow ? 22 : 28;
      if (logos && r.logo) {
        make("image", { href: r.logo, x: r._x - size / 2, y: r._y - size / 2, width: size, height: size, preserveAspectRatio: "xMidYMid meet" }, group);
        r._r = size / 2;
      } else if (logos) {
        // No logo that season: a square with the club's code, in its color when known.
        var side = size * 0.8, code = String(r.team || "").slice(0, 4);
        var color = TEAM_COLORS[r.team] || "#334155";
        make("rect", { x: r._x - side / 2, y: r._y - side / 2, width: side, height: side, rx: 4, fill: color, stroke: "rgba(255,255,255,0.35)", "stroke-width": 1 }, group);
        make("text", { x: r._x, y: r._y + 3.2, "text-anchor": "middle", class: "codesq", "font-size": code.length > 3 ? 7.5 : 9 }, group).textContent = code;
        r._r = side / 2;
      } else {
        var fill = r._path ? r._path : state.color === "rank" ? ramp(r._score)
          : state.color === "team" ? teamColor(r.team) : "#7fa3d9";
        make("circle", { cx: r._x, cy: r._y, r: r._r, fill: fill, "fill-opacity": players ? 0.85 : 1 }, group);
      }
    });
    labels2d(width, height, narrow, players, m, ph, logos, trails);
  }

  function labels2d(width, height, narrow, players, m, ph, logos, trails) {
    trails = trails || [];
    var want = state.labels === "none" ? 0 : state.labels === "all" ? shown.length
      : state.labels === "more" ? (narrow ? 16 : 36) : (narrow ? 8 : 16);
    // The menu means the same on every chart: Standouts a handful, More about twice that, All every
    // dot that has room. Exceptions: a team chart of 40 or fewer dots names every team (logos name
    // them under Standouts), and a highlighted club (not "only") names its players and no others.
    // "Only" no longer names every club dot under Standouts, which made all three settings the same.
    if (!players && !logos && state.labels !== "none" && shown.length <= 40) want = shown.length;
    if (!players && logos && state.labels === "standouts") want = 0;
    // A highlighted club or league (not "only"): its dots are named first, and under Standouts only
    // its dots are named. The setting still sets how many (8/16, 16/36, all that fit), so the club
    // no longer takes a fixed 24 that filled a phone whatever the setting.
    var hitsOnly = players && state.team && !state.only && state.labels === "standouts";
    var visible = shown.filter(function (r) { return r._in; });
    // The club's dots in order of how much they stand out on the whole chart (Ruth before a bench
    // player), a searched name first. Data order would name an arbitrary 24 of a club's hundreds.
    // With trajectories each line is named once, at its last season in its color; its other seasons
    // get no second label, and other standouts fill in around them.
    if (trails.length) visible = visible.filter(function (r) { return !r._path || r._end; });
    // Always ranked: when every dot is wanted, the ones that stand out still get first pick of the free space.
    var ranked = standoutOrder(visible, m, width - m.l - m.r, ph);
    var ends = trails.filter(function (r) { return r._in; });
    var hitList = ranked.filter(function (r) { return r._hit && !r._end; });
    hitList.sort(function (a, b) { return !!b._found - !!a._found; });
    hitList = ends.concat(hitList);
    // Trajectory lines and searched names are named whatever the setting (up to 24).
    var must = hitList.filter(function (r) { return r._end || r._found; }).length;
    var order = hitsOnly ? hitList : hitList.concat(ranked.filter(function (r) { return !r._hit && !r._end; }));
    var boxes = [];
    function free(box) {
      if (box.x < m.l - 2 || box.x + box.w > width - 2 || box.y < m.t - 2 || box.y + box.h > m.t + ph + 2) return false;
      return !boxes.some(function (o) { return box.x < o.x + o.w && box.x + box.w > o.x && box.y < o.y + o.h && box.y + box.h > o.y; });
    }
    // Place labels down the list until enough fit; a dot whose label has no
    // room gives its turn to the next one.
    var limit = Math.max(want, Math.min(must, 24)), placed = 0;
    order.slice(0, limit * 8).forEach(function (r) {
      if (placed >= limit) return;
      var text = (players ? shortName(r.name, narrow) : r.team) + (data.split ? seasonTag(r) : "");
      var w = text.length * 6.1 + 4, h = 13, gap = r._r + 3;
      var spots = [
        { x: r._x + gap, y: r._y - h / 2 }, { x: r._x - gap - w, y: r._y - h / 2 },
        { x: r._x - w / 2, y: r._y - gap - h }, { x: r._x - w / 2, y: r._y + gap },
        { x: r._x + gap * 0.7, y: r._y - gap - h * 0.6 }, { x: r._x - gap * 0.7 - w, y: r._y + gap * 0.4 }
      ];
      for (var i = 0; i < spots.length; i++) {
        var box = { x: spots[i].x, y: spots[i].y, w: w, h: h };
        if (free(box)) {
          boxes.push(box);
          var node = make("text", { class: "lbl" + (r._hit ? " hit" : ""), x: box.x + 2, y: box.y + h - 3 }, svg);
          if (r._end) node.style.fill = r._path;
          node.textContent = text;
          placed++;
          break;
        }
      }
    });
    // Say when names ran out of room, so All naming 23 of 53 dots is not a mystery.
    var target = Math.min(limit, order.length);
    labelShort = state.labels !== "none" && placed < target
      ? placed + " of " + target.toLocaleString() + " names fit, zoom in for the rest \u00b7 " : "";
  }

  // Which dots get a name. Candidates come in turn from several lists, so the
  // labels mix kinds of standout instead of only the good-at-both corner:
  // best on both axes, the loneliest dots on screen, each axis's leader, the
  // furthest above and below the trend, and the furthest from the middle.
  // Positions are robust z-scores of where the dot sits on screen (better is
  // right and up), so a far outlier counts as far, unlike a percentile rank.
  function standoutOrder(points, m, pw, ph) {
    var n = points.length;
    if (n < 3) return points.slice();
    var u = [], v = [];
    points.forEach(function (r) { u.push((r._x - m.l) / pw); v.push(1 - (r._y - m.t) / ph); });
    function scaled(a) {
      var s = a.slice().sort(function (p, q) { return p - q; });
      function q(f) { var i = f * (n - 1), lo = Math.floor(i); return s[lo] + (s[Math.min(n - 1, lo + 1)] - s[lo]) * (i - lo); }
      var mid = q(0.5), spread = (q(0.75) - q(0.25)) / 1.349;
      if (!(spread > 1e-9)) {
        var mean = a.reduce(function (t, x) { return t + x; }, 0) / n;
        spread = Math.sqrt(a.reduce(function (t, x) { return t + (x - mean) * (x - mean); }, 0) / n) || 1;
      }
      return a.map(function (x) { return (x - mid) / spread; });
    }
    var zu = scaled(u), zv = scaled(v);
    var mu = 0, mv = 0, cov = 0, vu = 0, i;
    for (i = 0; i < n; i++) { mu += zu[i]; mv += zv[i]; }
    mu /= n; mv /= n;
    for (i = 0; i < n; i++) { cov += (zu[i] - mu) * (zv[i] - mv); vu += (zu[i] - mu) * (zu[i] - mu); }
    var slope = vu > 0 ? cov / vu : 0;
    // Loneliness: distance on screen to the second-nearest dot. Dots in a
    // crowded grid cell are not lonely, so only the sparse ones are measured.
    var C = 24, R = 3, grid = {}, lonely = [];
    points.forEach(function (r, k) {
      var key = Math.floor(r._x / C) + "," + Math.floor(r._y / C);
      (grid[key] = grid[key] || []).push(k);
    });
    points.forEach(function (r, k) {
      var gx = Math.floor(r._x / C), gy = Math.floor(r._y / C);
      if (grid[gx + "," + gy].length >= 4) { lonely.push(0); return; }
      var d1 = Infinity, d2 = Infinity;
      for (var a = -R; a <= R; a++) for (var b = -R; b <= R; b++) {
        (grid[(gx + a) + "," + (gy + b)] || []).forEach(function (j) {
          if (j === k) return;
          var d = Math.hypot(points[j]._x - r._x, points[j]._y - r._y);
          if (d < d1) { d2 = d1; d1 = d; } else if (d < d2) d2 = d;
        });
      }
      lonely.push(Math.min(d2, C * (R + 1)) + (d2 === Infinity ? Math.hypot(zu[k], zv[k]) : 0));
    });
    var keys = {
      both: function (k) { return zu[k] + zv[k]; },
      lonely: function (k) { return lonely[k]; },
      y: function (k) { return zv[k]; },
      x: function (k) { return zu[k]; },
      above: function (k) { return zv[k] - (mv + slope * (zu[k] - mu)); },
      below: function (k) { return (mv + slope * (zu[k] - mu)) - zv[k]; },
      far: function (k) { return zu[k] * zu[k] + zv[k] * zv[k]; }
    };
    var turns = ["both", "lonely", "y", "x", "above", "below", "far"];
    var lists = turns.map(function (name) {
      var f = keys[name], idx = [];
      for (var k = 0; k < n; k++) idx.push(k);
      var val = idx.map(f);
      return idx.sort(function (a, b) { return val[b] - val[a]; });
    });
    var at = turns.map(function () { return 0; }), taken = {}, out = [];
    while (out.length < n) {
      for (var t = 0; t < lists.length && out.length < n; t++) {
        var list = lists[t];
        while (at[t] < n && taken[list[at[t]]]) at[t]++;
        if (at[t] < n) { taken[list[at[t]]] = true; out.push(points[list[at[t]]]); }
      }
    }
    return out;
  }

  // 3D: an orthographic projection of the unit cube; drag to rotate.
  function draw3d(width, height, narrow) {
    var axes = data.axes;
    var ext = {};
    ["x", "y", "z"].forEach(function (k) {
      var lo = Infinity, hi = -Infinity;
      shown.forEach(function (r) { lo = Math.min(lo, r[k]); hi = Math.max(hi, r[k]); });
      if (hi === lo) { hi += 1; lo -= 1; }
      ext[k] = [lo, hi];
    });
    function unit(r, k, field) { var t = (r[field || k] - ext[k][0]) / (ext[k][1] - ext[k][0]); return (axes[k].better ? t : 1 - t) * 2 - 1; }
    var cy = Math.cos(rot.yaw), sy = Math.sin(rot.yaw), cp = Math.cos(rot.pitch), sp = Math.sin(rot.pitch);
    var scale = Math.min(width, height) * (narrow ? 0.26 : 0.3) * rot.zoom, ox = width / 2, oy = height / 2 + 10;
    function project(x, y, z) {   // x right, y up, z depth
      var x1 = x * cy + z * sy, z1 = -x * sy + z * cy;
      var y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp;
      return [ox + x1 * scale, oy - y2 * scale, z2];
    }
    var corners = [];
    [-1, 1].forEach(function (a) { [-1, 1].forEach(function (b) { [-1, 1].forEach(function (c) { corners.push([a, b, c]); }); }); });
    corners.forEach(function (p, i) {
      corners.forEach(function (q, j) {
        if (j <= i) return;
        var diff = Math.abs(p[0] - q[0]) + Math.abs(p[1] - q[1]) + Math.abs(p[2] - q[2]);
        if (diff !== 2) return;
        var a = project(p[0], p[1], p[2]), b = project(q[0], q[1], q[2]);
        make("line", { class: "gridline", x1: a[0], y1: a[1], x2: b[0], y2: b[1] }, svg);
      });
    });
    // Text boxes already used (ticks, titles, averages, names), so labels do not collide.
    var boxes3 = [];
    function inside(b) { return b.x >= 2 && b.x + b.w <= width - 2 && b.y >= 2 && b.y + b.h <= height - 2; }
    function clear3(b) { return inside(b) && !boxes3.some(function (o) { return b.x < o.x + o.w && b.x + b.w > o.x && b.y < o.y + o.h && b.y + b.h > o.y; }); }
    // Shift a text's x so its box stays on the chart.
    function fitX(x, b) { return x + Math.max(0, 4 - b.x) - Math.max(0, b.x + b.w - (width - 4)); }
    function textBox(x, y, text, anchor, size) {
      var w = String(text).length * (size || 6.1) + 4;
      return { x: anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w : x, y: y - 10, w: w, h: 13 };
    }
    // Tick values along the three labelled edges, pushed away from the centre.
    var centre = project(0, 0, 0);
    var edges = { x: function (u) { return [u, -1, -1]; }, y: function (u) { return [-1, u, -1]; }, z: function (u) { return [-1, -1, u]; } };
    ["x", "y", "z"].forEach(function (k) {
      var t = ticks(ext[k][0], ext[k][1], narrow ? 3 : 4);
      t.values.forEach(function (v) {
        var f = (v - ext[k][0]) / (ext[k][1] - ext[k][0]);
        var e = edges[k]((axes[k].better ? f : 1 - f) * 2 - 1);
        var p = project(e[0], e[1], e[2]);
        var dx = p[0] - centre[0], dy = p[1] - centre[1], len = Math.hypot(dx, dy) || 1;
        make("circle", { class: "tick3d", cx: p[0], cy: p[1], r: 1.8 }, svg);
        var label = tickText(v, data.era ? "pctl" : axes[k].fmt, t.step);
        var tx = p[0] + dx / len * 15, ty = p[1] + dy / len * 15 + 3.5;
        make("text", { class: "axis", x: tx, y: ty, "text-anchor": "middle" }, svg).textContent = label;
        boxes3.push(textBox(tx, ty, label, "middle", 6));
      });
    });
    // Axis titles first, so the average labels keep clear of them.
    [["x", [1.25, -1, -1]], ["y", [-1, 1.2, -1]], ["z", [-1, -1, 1.3]]].forEach(function (e) {
      var p = project(e[1][0], e[1][1], e[1][2]);
      var b = textBox(p[0], p[1], axes[e[0]].label, "middle", 7), x = fitX(p[0], b);
      b.x += x - p[0];
      // Nudge the title up or down off any tick value it would sit on.
      var dy = [0, 13, -13, 26, -26].filter(function (d) { return clear3({ x: b.x, y: b.y + d, w: b.w, h: b.h }); })[0] || 0;
      b.y += dy;
      make("text", { class: "axis-title", x: x, y: p[1] + dy, "text-anchor": "middle" }, svg).textContent = axes[e[0]].label;
      boxes3.push(b);
    });
    // Average lines: in 3D an axis's average is a plane through the cube. Each
    // plane's outline is dashed; its value sits at the middle of one of its
    // edges, the outermost one on screen that is clear of other text.
    if (state.mean && shown.length) {
      var square = [[-1, -1], [1, -1], [1, 1], [-1, 1]];
      ["x", "y", "z"].forEach(function (k) {
        var mean = 0;
        shown.forEach(function (r) { mean += r[k]; });
        mean /= shown.length;
        var u = unit({ v: mean }, k, "v");
        var pts = square.map(function (c) {
          return k === "x" ? project(u, c[0], c[1]) : k === "y" ? project(c[0], u, c[1]) : project(c[0], c[1], u);
        });
        make("polygon", { class: "mean mean3d", points: pts.map(function (p) { return p[0] + "," + p[1]; }).join(" ") }, svg);
        var text = "avg " + axes[k].label + " " + show(mean, data.era ? "pctl" : axes[k].fmt);
        var mid = project(0, 0, 0);
        var spots = pts.map(function (a, i) {
          var b = pts[(i + 1) % 4], x = (a[0] + b[0]) / 2, y = (a[1] + b[1]) / 2;
          var dx = x - mid[0], dy = y - mid[1], len = Math.hypot(dx, dy) || 1;
          var anchor = Math.abs(dx) < 0.3 * len ? "middle" : dx > 0 ? "start" : "end";
          var lx = x + dx / len * 8, ly = y + dy / len * 8 + 3.5;
          return { x: lx, y: ly, anchor: anchor, far: len, box: textBox(lx, ly, text, anchor, 5.6) };
        }).sort(function (a, b) { return b.far - a.far; });
        var spot = spots.filter(function (c) { return clear3(c.box); })[0] || spots[0];
        var shifted = fitX(spot.x, spot.box);
        spot.box.x += shifted - spot.x; spot.x = shifted;
        boxes3.push(spot.box);
        make("text", { class: "axis mean3d-label", x: spot.x, y: spot.y, "text-anchor": spot.anchor }, svg).textContent = text;
      });
    }
    shown.forEach(function (r) {
      var p = project(unit(r, "x"), unit(r, "y"), unit(r, "z"));
      r._x = p[0]; r._y = p[1]; r._d = p[2]; r._r = data.view === "player" ? 4 : 6;
    });
    var faded = shown.some(function (r) { return r._hit; });
    shown.slice().sort(function (a, b) { return a._d - b._d; }).forEach(function (r) {
      var g = make("g", { class: "pt" + (faded && !r._hit ? " faded" : "") + (r._hit ? " hit" : "") }, svg);
      var depth = 0.55 + 0.45 * (r._d + 1.8) / 3.6;
      var fill = state.color === "team" ? teamColor(r.team) : state.color === "plain" ? "#7fa3d9" : ramp(r._score);
      make("circle", { cx: r._x, cy: r._y, r: r._r * depth + 1, fill: fill, "fill-opacity": 0.9 }, g);
    });
    // Labels: the best overall and each axis's leaders, in turn.
    var named = [], seen = {};
    if (state.labels !== "none" && !faded) {
      var lists3 = ["_score", "_px", "_py", "_pz"].map(function (k) { return shown.slice().sort(function (a, b) { return b[k] - a[k]; }); });
      var cap = Math.min(shown.length, state.labels === "all" ? shown.length : state.labels === "more" ? (narrow ? 10 : 20) : (narrow ? 5 : 10));
      for (var round = 0; named.length < cap && round < shown.length; round++) {
        lists3.forEach(function (list) {
          var r = list[round];
          if (r && !seen[shown.indexOf(r)] && named.length < cap) { seen[shown.indexOf(r)] = true; named.push(r); }
        });
      }
    }
    // Each label goes right of its dot, else left; a standout whose label would
    // overlap another is skipped (searched names are always drawn).
    var toName = shown.filter(function (r) { return r._hit; }).sort(function (a, b) { return !!b._found - !!a._found; }).slice(0, 20).concat(named.filter(function (r) { return !r._hit; }));
    toName.forEach(function (r) {     // a name must not cover another named dot
      var d = r._r + 1;
      boxes3.push({ x: r._x - d, y: r._y - d, w: 2 * d, h: 2 * d });
    });
    toName.forEach(function (r) {
      var text = (data.view === "player" ? shortName(r.name, narrow) : r.team) + (data.split ? seasonTag(r) : "");
      var w = text.length * 6.1 + 4, h = 13, gap = r._r + 3;
      var spots = [{ x: r._x + gap, y: r._y - h / 2 }, { x: r._x - gap - w, y: r._y - h / 2 },
                   { x: r._x - w / 2, y: r._y - gap - h }, { x: r._x - w / 2, y: r._y + gap }];
      var spot = spots.filter(function (b) { return clear3({ x: b.x - 1, y: b.y, w: w + 2, h: h }); })[0] || (r._hit ? spots[0] : null);
      if (!spot) return;
      boxes3.push({ x: spot.x, y: spot.y, w: w, h: h });
      make("text", { class: "lbl" + (r._hit ? " hit" : ""), x: spot.x + 2, y: spot.y + h - 3 }, svg).textContent = text;
    });
    make("text", { class: "axis", x: 8, y: height - 8 }, svg).textContent = "Better is right, up and toward you.";
  }

  function teamColor(code) { return TEAM_COLORS[code] || "#7fa3d9"; }

  function shortName(name, narrow) {
    var parts = String(name).split(" ");
    if (parts.length < 2) return name;
    return narrow || name.length > 16 ? parts[0].charAt(0) + ". " + parts.slice(1).join(" ") : name;
  }

  // -------------------------------------------------------------- pointer
  function nearest(event) {
    var box = svg.getBoundingClientRect();
    var scale = (svg.viewBox.baseVal.width || box.width) / box.width;
    var px = (event.clientX - box.left) * scale, py = (event.clientY - box.top) * scale;
    var best = null, bestD = Infinity;
    shown.forEach(function (r) {
      if (r._in === false) return;
      var d = Math.hypot(r._x - px, r._y - py) - r._r * 0.6;
      if (d < bestD) { bestD = d; best = r; }
    });
    return bestD <= 22 ? best : null;
  }
  function line(label, value) {
    var row = document.createElement("span");
    var a = document.createElement("i"); a.textContent = label; a.style.fontStyle = "normal";
    var b = document.createElement("strong"); b.textContent = value; b.style.color = "var(--text)";
    row.appendChild(a); row.appendChild(b);
    return row;
  }
  function showTip(r, pin) {
    if (!r || !data) { tip.hidden = true; return; }
    tip.textContent = "";
    var name = document.createElement("b");
    var span = r.season ? r.season : (r.first && r.last && r.first !== r.last ? r.first + "\u2013" + r.last : (r.first || ""));
    name.textContent = r.name + "  " + (data.view === "player" ? (r.team === "- - -" ? "2+ teams" : r.team) + " " : "") + span;
    tip.appendChild(name);
    if (data.view === "team" && r.lg) {   // "Chicago Pirates (1890, Players' League)"
      var lgline = document.createElement("span");
      lgline.textContent = r.team + " \u00b7 " + r.lg;
      lgline.style.cssText = "display:block;color:var(--muted);font-size:12px";
      tip.appendChild(lgline);
    }
    ["y", "x", "z"].forEach(function (k) {
      var a = data.axes[k];
      if (a) tip.appendChild(line(a.label, show(r[k], a.fmt)));
    });
    (data.ranges || []).forEach(function (g) {   // each ranged stat not already on an axis
      var onAxis = ["x", "y", "z"].some(function (k) { return data.axes[k] && (data.view === "team" ? data.axes[k].kind + ":" : "") + data.axes[k].key === g.key; });
      if (!onAxis) tip.appendChild(line(g.label, show(r[g.field], g.fmt)));
    });
    if (data.view === "player" && r.age != null) tip.appendChild(line("Age", String(r.age)));
    if (data.view === "player" && r.yr != null) tip.appendChild(line("Career year", nth(r.yr)));
    if (data.view === "player" && r.w != null) tip.appendChild(line(data.kind === "pit" ? "IP" : "PA", show(r.w, data.kind === "pit" ? "ip" : "d0")));
    if (pin) {
      var link = document.createElement("a");
      link.href = data.view === "player" ? "/player/" + r.id : "/team/" + r.team + "?season=" + (r.season || r.last || data.hi);
      link.textContent = "Open " + (data.view === "player" ? "player" : "team") + " page";
      link.style.cssText = "display:block;margin-top:6px;color:var(--accent);font-weight:600";
      tip.appendChild(link);
    }
    tip.style.pointerEvents = pin ? "auto" : "none";
    tip.hidden = false;
    var box = svg.getBoundingClientRect(), host = plot.getBoundingClientRect();
    var scale = box.width / (svg.viewBox.baseVal.width || box.width);
    var left = box.left - host.left + r._x * scale + 14, top = box.top - host.top + r._y * scale - 10;
    if (left + tip.offsetWidth > host.width - 6) left -= tip.offsetWidth + 28;
    if (top + tip.offsetHeight > host.height - 6) top = host.height - tip.offsetHeight - 6;
    tip.style.left = Math.max(4, left) + "px";
    tip.style.top = Math.max(4, top) + "px";
  }
  // Gestures. One pointer: rotate (3D), drag a zoom box or pan (2D); a short
  // press is a tap (pin a dot). Two pointers: pinch to zoom, and move to pan.
  function svgPoint(event) {
    var box = svg.getBoundingClientRect(), k = (svg.viewBox.baseVal.width || box.width) / box.width;
    return [(event.clientX - box.left) * k, (event.clientY - box.top) * k];
  }
  function toData(p, g) {
    var tx = (p[0] - g.m.l) / g.pw, ty = (p[1] - g.m.t) / g.ph;
    var fx = g.bx ? tx : 1 - tx, fy = g.by ? 1 - ty : ty;
    return [g.ex[0] + fx * (g.ex[1] - g.ex[0]), g.ey[0] + fy * (g.ey[1] - g.ey[0])];
  }
  // A window of size f times the start window that keeps the data point `anchor`
  // under the screen point p.
  function windowAt(g, anchor, p, f) {
    var tx = (p[0] - g.m.l) / g.pw, ty = (p[1] - g.m.t) / g.ph;
    var fx = g.bx ? tx : 1 - tx, fy = g.by ? 1 - ty : ty;
    var wx = (g.ex[1] - g.ex[0]) * f, wy = (g.ey[1] - g.ey[0]) * f;
    var x0 = anchor[0] - fx * wx, y0 = anchor[1] - fy * wy;
    return { x: [x0, x0 + wx], y: [y0, y0 + wy] };
  }
  function setZoom(w) {
    if (!w || !geo || !(w.x[1] > w.x[0]) || !(w.y[1] > w.y[0]) || !isFinite(w.x[0] + w.x[1] + w.y[0] + w.y[1])) { zoom = null; return; }
    var fx = geo.full.x, fy = geo.full.y;
    zoom = (w.x[0] <= fx[0] && w.x[1] >= fx[1] && w.y[0] <= fy[0] && w.y[1] >= fy[1]) ? null : w;
  }
  function zoomBy(f, p) {
    if (!data) return;
    if (data.axes.z) { rot.zoom = Math.max(0.5, Math.min(8, rot.zoom / f)); schedule(); return; }
    if (!geo) return;
    p = p || [geo.m.l + geo.pw / 2, geo.m.t + geo.ph / 2];
    setZoom(windowAt(geo, toData(p, geo), p, f));
    tip.hidden = true; pinned = null;
    schedule();
  }
  function resetZoom() {
    zoom = null; rot.zoom = 1; rot.yaw = -0.6; rot.pitch = 0.35;
    tip.hidden = true; pinned = null;
    schedule();
  }
  function freeze() {   // the geometry at the start of a gesture
    return geo && { m: geo.m, pw: geo.pw, ph: geo.ph, ex: geo.ex.slice(), ey: geo.ey.slice(), bx: geo.bx, by: geo.by };
  }
  function startGesture() {
    var ids = Object.keys(pointers);
    if (!data) { gesture = null; return; }
    if (ids.length >= 2) {
      var a = pointers[ids[0]], b = pointers[ids[1]];
      var mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      var g = freeze();
      gesture = { type: "pinch", d0: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, g: g, zoom0: rot.zoom,
                  anchor: g ? toData(mid, g) : null, moved: true };
      removeBox();
    } else if (ids.length === 1) {
      var p = pointers[ids[0]];
      var type = data.axes.z ? "rotate" : (dragMode === "pan" || gesture && gesture.shift ? "pan" : "box");
      var g1 = freeze();
      gesture = { type: type, start: p, yaw: rot.yaw, pitch: rot.pitch, g: g1, anchor: g1 ? toData(p, g1) : null, moved: false };
    }
  }
  var boxNode = null;
  function removeBox() { if (boxNode) { boxNode.remove(); boxNode = null; } }
  svg.addEventListener("pointerdown", function (event) {
    if (!data) return;
    pointers[event.pointerId] = svgPoint(event);
    try { svg.setPointerCapture(event.pointerId); } catch (e) { /* ignore */ }
    gesture = { shift: event.shiftKey };
    startGesture();
    if (event.pointerType !== "mouse") event.preventDefault();
  });
  svg.addEventListener("pointermove", function (event) {
    if (pointers[event.pointerId] && gesture) {
      var p = svgPoint(event);
      pointers[event.pointerId] = p;
      if (gesture.type === "pinch") {
        var ids = Object.keys(pointers);
        if (ids.length < 2) return;
        var a = pointers[ids[0]], b = pointers[ids[1]];
        var d = Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
        if (data.axes.z) rot.zoom = Math.max(0.5, Math.min(8, gesture.zoom0 * d / gesture.d0));
        else if (gesture.g) setZoom(windowAt(gesture.g, gesture.anchor, mid, gesture.d0 / d));
        tip.hidden = true;
        schedule();
        return;
      }
      if (!gesture.start) return;
      var dx = p[0] - gesture.start[0], dy = p[1] - gesture.start[1];
      if (!gesture.moved && Math.abs(dx) + Math.abs(dy) < 6) return;
      gesture.moved = true;
      tip.hidden = true;
      if (gesture.type === "rotate") {
        rot.yaw = gesture.yaw + dx * 0.01;
        rot.pitch = Math.max(-1.4, Math.min(1.4, gesture.pitch + dy * 0.01));
        schedule();
      } else if (gesture.type === "pan" && gesture.g) {
        setZoom(windowAt(gesture.g, gesture.anchor, p, 1));
        schedule();
      } else if (gesture.type === "box") {
        if (!boxNode) boxNode = make("rect", { class: "zoombox" }, svg);
        boxNode.setAttribute("x", Math.min(p[0], gesture.start[0]));
        boxNode.setAttribute("y", Math.min(p[1], gesture.start[1]));
        boxNode.setAttribute("width", Math.abs(dx));
        boxNode.setAttribute("height", Math.abs(dy));
      }
      return;
    }
    if (pinned || event.pointerType !== "mouse" || !data) return;
    var r = nearest(event);
    if (r !== hovered) { hovered = r; showTip(r, false); }
    svg.style.cursor = r ? "pointer" : (data.axes.z ? "grab" : (dragMode === "pan" ? "move" : "crosshair"));
  });
  function endPointer(event, cancelled) {
    if (!pointers[event.pointerId]) return;
    var p = svgPoint(event);
    delete pointers[event.pointerId];
    var g = gesture;
    if (Object.keys(pointers).length) { startGesture(); return; }   // a pinch became a one-finger drag
    gesture = null;
    if (!g || cancelled) { removeBox(); return; }
    if (g.type === "box" && g.moved && g.g) {
      var a = toData(g.start, g.g), b = toData(p, g.g);
      var wide = Math.abs(p[0] - g.start[0]) > 8, tall = Math.abs(p[1] - g.start[1]) > 8;
      removeBox();
      if (wide || tall) {
        setZoom({ x: wide ? [Math.min(a[0], b[0]), Math.max(a[0], b[0])] : g.g.ex.slice(),
                  y: tall ? [Math.min(a[1], b[1]), Math.max(a[1], b[1])] : g.g.ey.slice() });
        pinned = null;
        schedule();
      }
      return;
    }
    removeBox();
    if (g.moved || g.type === "pinch") return;
    // A tap: twice in a row resets the zoom; once pins the nearest dot.
    var now = Date.now();
    if (lastTap && now - lastTap.t < 320 && Math.hypot(p[0] - lastTap.p[0], p[1] - lastTap.p[1]) < 30) {
      lastTap = null;
      resetZoom();
      return;
    }
    lastTap = { t: now, p: p };
    var r = nearest(event);
    pinned = r && r !== pinned ? r : null;
    showTip(pinned, true);
  }
  svg.addEventListener("pointerup", function (event) { endPointer(event, false); });
  svg.addEventListener("pointercancel", function (event) { endPointer(event, true); });
  svg.addEventListener("pointerleave", function () { if (!pinned && !gesture) { hovered = null; tip.hidden = true; } });
  svg.addEventListener("wheel", function (event) {
    // Trackpad pinches arrive as Ctrl + wheel; plain scrolling still scrolls the page.
    if (!data || !(event.ctrlKey || event.metaKey)) return;
    event.preventDefault();
    zoomBy(Math.exp(event.deltaY * 0.01), data.axes.z ? null : svgPoint(event));
  }, { passive: false });
  svg.addEventListener("contextmenu", function (event) { if (event.pointerType !== "mouse") event.preventDefault(); });
  $("zin").addEventListener("click", function () { zoomBy(1 / 1.6); });
  $("zout").addEventListener("click", function () { zoomBy(1.6); });
  $("zreset").addEventListener("click", resetZoom);
  $("zmode").addEventListener("click", function (event) {
    var v = event.target.dataset.v;
    if (!v) return;
    dragMode = v;
    Array.prototype.forEach.call(this.children, function (b) { b.classList.toggle("on", b.dataset.v === dragMode); });
    draw();
  });

  // -------------------------------------------------------------- CSV
  function csv() {
    if (!data) return;
    var a = data.axes, head = ["name", "team", "season", "first", "last", data.kind === "pit" && data.view === "player" ? "IP" : "PA"];
    if (data.view === "player") head.splice(2, 0, "age");
    ["x", "y", "z"].forEach(function (k) { if (a[k]) head.push(a[k].label + (data.era ? " (percentile)" : "")); });
    (data.ranges || []).forEach(function (g) { head.push(g.label); });
    head.push("composite percentile");
    var lines = [head];
    // Rounded like the screen (FanGraphs' precision); percentages stay fractions, as FanGraphs exports them.
    function round(v, kind) {
      if (v == null) return "";
      if (kind === "pct1") return +v.toFixed(3);
      if (kind === "avg") return +v.toFixed(3);
      if (kind === "d0" || kind === "pctl") return Math.round(v);
      if (kind === "d1") return +v.toFixed(1);
      if (kind === "ip") return show(v, "ip");
      return +v.toFixed(2);
    }
    var unit = data.kind === "pit" && data.view === "player" ? "ip" : "d0";
    sortedRows().forEach(function (r) {   // in the results table's order
      var row = [r.name, r.team, r.season || "", r.first || "", r.last || "", round(r.w, unit)];
      if (data.view === "player") row.splice(2, 0, r.age == null ? "" : r.age);
      ["x", "y", "z"].forEach(function (k) { if (a[k]) row.push(round(r[k], a[k].fmt)); });
      (data.ranges || []).forEach(function (g) { row.push(round(r[g.field], g.fmt)); });
      row.push(Math.round(r._score * 100));
      lines.push(row);
    });
    var text = lines.map(function (row) {
      return row.map(function (v) { v = String(v == null ? "" : v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }).join(",");
    }).join("\n");
    var link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
    link.download = "baseball-" + (data.view === "player" ? data.kind : "teams") + "-" + data.lo + (data.hi !== data.lo ? "-" + data.hi : "") + ".csv";
    document.body.appendChild(link); link.click(); link.remove();
  }

  // ------------------------------------------------------------- statistical filters
  // Stathead's rows: a stat, >= / <= / =, a value. Rows on one stat make one range (?f=HR:30:, the
  // tables' parameter; team charts name the side, bat:HR:200:): >= sets the low end, <= the high end,
  // = both. The server filters (charts.chart_ranges). A blank row waits at the end for the next filter.
  // Typing applies after a pause; Enter, a pick or leaving the box applies at once.
  var RANGE_HINTS = {
    pct1: "In percent, as the table shows it: 25 means 25.0%.",
    avg: "As the table shows it: .300.",
    p3: "As the table shows it: .550.",
    ip: "Innings as box scores write them: 150.1 is 150 1/3.",
    s0: "Negative numbers work: -5 for a minus.",
    s1: "Negative numbers work: -2.5 for a minus."
  };
  var rows = [], rowsView = "", rowTimer = null, focusRow = null, optCache = {};
  function activeRanges() { return state.ranges.filter(function (g) { return !!COLS[g.key]; }); }
  function statOptions(select) {   // "Choose a stat" and every stat the axes offer (built once a view)
    var k = key();
    if (!optCache[k]) {
      var frag = document.createDocumentFragment();
      menu().forEach(function (g) {
        var box = document.createElement("optgroup");
        box.label = g[0];
        g[1].forEach(function (c) {
          var head = c[4] || c[0];
          box.appendChild(new Option(head + (c[1] && c[1] !== head ? "  \u00b7  " + c[1] : ""), g[2] + c[0]));
        });
        frag.appendChild(box);
      });
      optCache[k] = frag;
    }
    select.textContent = "";
    select.appendChild(new Option("Choose a stat", ""));
    select.appendChild(optCache[k].cloneNode(true));
  }
  function rowRule(row) {
    var k = row.stat.value, v = rangeNumber(row.val.value);
    if (!k || !COLS[k] || v === null || !row.val.checkValidity()) return null;
    return { key: k, op: row.op.value, v: v };
  }
  function rangesFromRows() {
    var out = [], at = {};
    rows.forEach(function (row) {
      var r = rowRule(row);
      if (!r) return;
      var g = at[r.key];
      if (!g) { g = at[r.key] = { key: r.key, lo: null, hi: null }; out.push(g); }
      if (r.op !== "le") g.lo = g.lo === null ? r.v : Math.max(g.lo, r.v);
      if (r.op !== "ge") g.hi = g.hi === null ? r.v : Math.min(g.hi, r.v);
    });
    out.forEach(function (g) { if (g.lo !== null && g.hi !== null && g.lo > g.hi) { var t = g.lo; g.lo = g.hi; g.hi = t; } });
    return out.slice(0, 8);
  }
  function rulesFromRanges(list) {
    var out = [];
    list.forEach(function (g) {
      if (g.lo !== null && g.lo === g.hi) { out.push({ key: g.key, op: "eq", v: g.lo }); return; }
      if (g.lo !== null) out.push({ key: g.key, op: "ge", v: g.lo });
      if (g.hi !== null) out.push({ key: g.key, op: "le", v: g.hi });
    });
    return out;
  }
  function sig(list) { return list.map(rangePart).join(","); }
  function markRow(row) {
    row.el.classList.toggle("blank", !row.stat.value && row.val.value === "");
    row.el.classList.toggle("off", !!row.stat.value && !rowRule(row));
  }
  function makeRow(rule) {
    var el = document.createElement("div"), stat = document.createElement("select"), op = document.createElement("select");
    var val = document.createElement("input"), x = document.createElement("button");
    el.className = "frow";
    stat.className = "f-stat"; stat.setAttribute("aria-label", "Stat");
    statOptions(stat);
    op.className = "f-op"; op.setAttribute("aria-label", "Comparison");
    [["ge", "\u2265"], ["le", "\u2264"], ["eq", "="]].forEach(function (o) { op.appendChild(new Option(o[1], o[0])); });
    val.type = "number"; val.step = "any"; val.className = "f-val"; val.placeholder = "Value";
    val.setAttribute("inputmode", "decimal"); val.setAttribute("aria-label", "Value"); val.setAttribute("enterkeyhint", "done");
    x.type = "button"; x.className = "f-x"; x.textContent = "\u00d7"; x.title = "Remove this filter"; x.setAttribute("aria-label", "Remove this filter");
    el.appendChild(stat); el.appendChild(op); el.appendChild(val); el.appendChild(x);
    $("range-rows").appendChild(el);
    var row = { el: el, stat: stat, op: op, val: val };
    if (rule) { stat.value = rule.key; op.value = rule.op; val.value = rule.v; }
    if (window.StatPick) StatPick.attach(stat);
    stat.addEventListener("change", function () {
      focusRow = row; tidyRows(); applyRows(true);
      if (stat.value && row.val.value === "" && window.matchMedia && window.matchMedia("(pointer: fine)").matches) row.val.focus();
    });
    op.addEventListener("change", function () { focusRow = row; applyRows(true); });
    val.addEventListener("input", function () { focusRow = row; applyRows(false); });
    val.addEventListener("change", function () { applyRows(true); });
    val.addEventListener("focus", function () { focusRow = row; rowHint(); });
    val.addEventListener("keydown", function (event) { if (event.key === "Enter") { event.preventDefault(); applyRows(true); val.blur(); } });
    x.addEventListener("click", function () {
      el.remove(); rows = rows.filter(function (o) { return o !== row; });
      if (focusRow === row) focusRow = null;
      tidyRows(); applyRows(true);
    });
    rows.push(row);
    markRow(row);
    return row;
  }
  // One blank row, at the end.
  function tidyRows() {
    rows.slice(0, -1).forEach(function (row) {
      if (!row.stat.value && row.val.value === "" && row !== focusRow) { row.el.remove(); rows = rows.filter(function (o) { return o !== row; }); }
    });
    var last = rows[rows.length - 1];
    if ((!last || last.stat.value || last.val.value !== "") && rows.length < 16) makeRow(null);
    rows.forEach(markRow);
  }
  // From syncControls and after a load: rows follow the state when it changed elsewhere (a link,
  // Teams/Players, Hitters/Pitchers, a stat the server did not take).
  function renderRanges() {
    if (rowsView !== key() || sig(rangesFromRows()) !== sig(activeRanges())) {
      rows.forEach(function (row) { row.el.remove(); });
      rows = []; focusRow = null; rowsView = key();
      rulesFromRanges(activeRanges()).forEach(makeRow);
    }
    tidyRows();
    rowHint();
  }
  function applyRows(now) {
    clearTimeout(rowTimer);
    rows.forEach(markRow);
    var go = function () {
      var list = rangesFromRows();
      if (sig(list) !== sig(state.ranges)) { state.ranges = list; load(); }   // the server filters
      rowHint();
    };
    if (now) go(); else rowTimer = setTimeout(go, 450);
  }
  function rowHint() {
    var row = focusRow && rows.indexOf(focusRow) !== -1 ? focusRow : null;
    var c = row ? COLS[row.stat.value] : null;
    $("range-hint").textContent = c ? RANGE_HINTS[c[2]] || "" : "";
  }

  // ------------------------------------------------------------- current search
  // Stathead's "Current Search": the whole query in a sentence, filters in bold.
  function renderSearch() {
    var out = $("search-text");
    if (!data) return;
    out.textContent = "";
    var add = function (text, strong) {
      var node = strong ? document.createElement("b") : document.createTextNode(text);
      if (strong) node.textContent = text;
      out.appendChild(node);
    };
    var players = data.view === "player", span = data.lo !== data.hi;
    var parts = [[span && !data.split ? "For combined seasons" : "For single seasons"]];
    parts.push([(players ? whoLabel(data.kind, data.pos, false) : "teams") + " " + (span ? "from " + data.lo + " to " + data.hi : "in " + data.label)]);
    if (state.league) parts.push(["in the " + state.league]);
    if (players) {
      if (state.min === "q") parts.push(["qualified" + (data.need ? " (" + data.need.replace(/^Qualified: /, "") + ")" : "")]);
      else parts.push(["with at least " + Number(state.min).toLocaleString() + " " + (data.kind === "pit" ? "IP" : "PA")]);
      var lo = state.age_min, hi = state.age_max;
      if (lo || hi) parts.push([lo && hi ? (lo === hi ? "age " + lo : "ages " + lo + " to " + hi) : lo ? "age " + lo + " and over" : "age " + hi + " and under"]);
      if (careerOn()) parts.push([careerText()]);
    }
    if (data.era) parts.push(["era-adjusted (season percentiles)"]);
    var list = (data.ranges || []).length ? activeRanges() : [];
    if (list.length) {
      var bit = ["with "];
      list.forEach(function (g, i) { bit.push({ b: rangeText(g) }); if (i < list.length - 1) bit.push(i === list.length - 2 ? " and " : ", "); });
      parts.push(bit);
    }
    if (players && state.team) parts.push(state.only ? ["on the ", { b: teamLabel() }, " only" + (findTerms().length ? ", plus the names you searched" : "")] : [{ b: teamLabel() }, " highlighted"]);
    var picks = findList();
    if (picks.length) parts.push(["highlighting ", { b: joinNames(picks) }]);
    var sc = resultCols().filter(function (c) { return c.k === table.key; })[0];
    if (sc) parts.push(["sorted by " + (table.asc ? "ascending " : "descending ") + (sc.long || sc.head)]);
    parts.forEach(function (p, i) {
      if (i) add(", ");
      p.forEach(function (piece) { if (typeof piece === "string") add(piece); else add(piece.b, true); });
    });
    var a = data.axes;
    add(". " + a.y.label + " against " + a.x.label + (a.z ? " and " + a.z.label : "") + ": " + shown.length.toLocaleString() + " " +
      (data.split ? (players ? whoLabel(data.kind, data.pos, true) : "team") + "-seasons" : players ? whoLabel(data.kind, data.pos, shown.length === 1) : "teams") + ".");
  }

  // ------------------------------------------------------------- results table
  // Stathead's "Query Results Table": every point on the chart, ranked, sortable, paged (200 a page).
  var table = { key: "_score", asc: false, page: 1, per: 200, dirty: true };
  function axisKey(a) { var ax = data.axes[a]; return ax ? (data.view === "team" ? ax.kind + ":" : "") + ax.key : ""; }
  function resultCols() {
    if (!data) return [];
    var players = data.view === "player", span = data.lo !== data.hi, out = [];
    out.push({ k: "name", head: players ? "Player" : "Team", cls: "name t", text: true, long: "name" });
    if (span) out.push({ k: data.split ? "season" : "first", head: data.split ? "Season" : "Seasons", cls: "t", season: true, long: "season" });
    if (players && data.rows.some(function (r) { return r.age != null; })) out.push({ k: "age", head: "Age", fmt: "d0", long: "age" });
    // With a career filter on, which year of his career each season was.
    if (players && careerOn() && data.rows.some(function (r) { return r.yr != null; })) out.push({ k: "yr", head: "Yr", fmt: "d0", long: "career year", title: "Year of his career (1 is his first season in the majors)" });
    if (players) out.push({ k: "team", head: "Team", cls: "t", text: true, long: "team" });
    if (!players && data.rows.some(function (r) { return r.lg; })) out.push({ k: "lg", head: "Lg", cls: "t", text: true, long: "league" });
    if (players) out.push({ k: "w", head: data.kind === "pit" ? "IP" : "PA", fmt: data.kind === "pit" ? "ip" : "d0", long: data.kind === "pit" ? "IP" : "PA" });
    var seen = {};
    ["x", "y", "z"].forEach(function (a) {
      var ax = data.axes[a];
      if (!ax) return;
      seen[axisKey(a)] = true;
      out.push({ k: a, head: ax.label, title: ax.name, fmt: ax.fmt, long: ax.label });
    });
    (data.ranges || []).forEach(function (g) {
      if (seen[g.key] && !data.era) return;   // on an axis already (with era on, the axis is a percentile)
      out.push({ k: g.field, head: g.label, title: g.name, fmt: g.fmt, long: g.label });
    });
    out.push({ k: "_score", head: "Score", fmt: "score", cls: "score", long: "Score",
      title: data.axes.z ? "Average of the three axis percentiles (depth included), lower-is-better stats turned round" : "Average of the two axis percentiles, lower-is-better stats turned round" });
    return out;
  }
  function cellValue(r, c) {
    if (c.k === "_score") return r._score;
    if (c.k === "team") return r.team === "- - -" ? "2+ teams" : r.team;
    return r[c.k];
  }
  function cellText(r, c) {
    var v = cellValue(r, c);
    if (v == null || v === "") return "";
    if (c.fmt === "score") return String(Math.round(v * 100));
    if (c.season) return data.split ? String(r.season || "") : r.first && r.last && r.first !== r.last ? r.first + "\u2013" + r.last : String(r.first || "");
    if (c.text) return String(v);
    return show(v, c.fmt);
  }
  function sortedRows() {
    var cols = resultCols(), c = cols.filter(function (o) { return o.k === table.key; })[0] || cols[cols.length - 1];
    table.key = c.k;
    var dir = table.asc ? 1 : -1;
    return shown.slice().sort(function (a, b) {
      var x = cellValue(a, c), y = cellValue(b, c);
      if (x == null || x === "") return (y == null || y === "") ? 0 : 1;   // blanks last either way
      if (y == null || y === "") return -1;
      if (c.text) return dir * String(x).localeCompare(String(y));
      return dir * (x - y) || (b._score || 0) - (a._score || 0);
    });
  }
  function pageOf(r) {
    return data.view === "player" ? "/player/" + r.id : "/team/" + r.team + "?season=" + (r.season || r.last || data.hi);
  }
  function renderResults() {
    table.dirty = false;
    var head = $("res").tHead, body = $("res").tBodies[0];
    head.textContent = ""; body.textContent = "";
    $("res-pager-top").textContent = ""; $("res-pager").textContent = ""; $("res-count").textContent = ""; $("res-note").textContent = "";
    if (!data) return;
    var cols = resultCols(), players = data.view === "player", list = sortedRows();
    var pages = Math.max(1, Math.ceil(list.length / table.per));
    table.page = Math.min(table.page, pages);
    var start = (table.page - 1) * table.per, page = list.slice(start, start + table.per);
    var tr = document.createElement("tr"), rk = document.createElement("th");
    rk.className = "rank"; rk.textContent = "Rk"; tr.appendChild(rk);
    cols.forEach(function (c) {
      var th = document.createElement("th");
      th.textContent = c.head; th.dataset.k = c.k;
      if (c.title) th.title = c.title + ". Tap to sort.";
      th.className = (c.cls || "").replace("name", "") + (c.k === table.key ? " sorted" + (table.asc ? " asc" : "") : "");
      tr.appendChild(th);
    });
    head.appendChild(tr);
    if (!page.length) {
      var none = document.createElement("tr"), td = document.createElement("td");
      none.className = "empty-row"; td.colSpan = cols.length + 1;
      td.textContent = players ? "No players match these filters." : "No teams match these filters.";
      none.appendChild(td); body.appendChild(none);
    }
    page.forEach(function (r, i) {
      var row = document.createElement("tr");
      if (r._hit) row.className = "hit";
      var n = document.createElement("td");
      n.className = "rank"; n.textContent = start + i + 1; row.appendChild(n);
      cols.forEach(function (c) {
        var td = document.createElement("td");
        td.className = (c.cls || "") + (c.k === table.key && c.k !== "_score" ? " sorted" : "");
        if (c.k === "name") {
          var a = document.createElement("a");
          a.href = pageOf(r); a.textContent = r.name;
          td.appendChild(a);
        } else td.textContent = cellText(r, c);
        row.appendChild(td);
      });
      body.appendChild(row);
    });
    $("res-count").textContent = list.length.toLocaleString() + " " + (data.split ? (players ? whoLabel(data.kind, data.pos, true) : "team") + "-seasons" : players ? whoLabel(data.kind, data.pos, false) : "teams");
    if (pages > 1 || list.length > 50) [$("res-pager-top"), $("res-pager")].forEach(function (box, bottom) { pager(box, list.length, pages, start, page.length, bottom); });
    $("res-note").textContent = "Every point on the chart. Tap a column to sort; tap again to turn it round. Score: the average of the " +
      (data.axes.z ? "three axis percentiles (depth included)" : "two axis percentiles") + ", lower-is-better stats (ERA, K% for hitters) turned round." +
      (data.era ? " Era-adjusted: the axis values are season percentiles; filtered stats are the stats themselves." : "");
  }
  function pager(box, total, pages, start, count, bottom) {
    var text = document.createElement("span");
    text.className = "pager-count";
    text.textContent = (start + 1).toLocaleString() + "\u2013" + (start + count).toLocaleString() + " of " + total.toLocaleString();
    box.appendChild(text);
    if (pages > 1) {
      var nav = document.createElement("span"), prev = document.createElement("button"), at = document.createElement("span"), next = document.createElement("button");
      nav.className = "pager-nav";
      prev.type = next.type = "button";
      prev.className = "btn" + (table.page > 1 ? "" : " off"); prev.textContent = "\u2039 Prev";
      next.className = "btn" + (table.page < pages ? "" : " off"); next.textContent = "Next \u203a";
      at.className = "pager-at"; at.textContent = "Page " + table.page + " of " + pages;
      prev.addEventListener("click", function () { if (table.page > 1) { table.page--; renderResults(); if (bottom) $("results").scrollIntoView({ block: "start" }); } });
      next.addEventListener("click", function () { if (table.page < pages) { table.page++; renderResults(); if (bottom) $("results").scrollIntoView({ block: "start" }); } });
      nav.appendChild(prev); nav.appendChild(at); nav.appendChild(next); box.appendChild(nav);
    }
    if (bottom) {
      var label = document.createElement("label"), sel = document.createElement("select");
      label.className = "pager-per"; label.textContent = "Per page ";
      [50, 100, 200, 500].forEach(function (n) { sel.appendChild(new Option(n, n)); });
      sel.value = String(table.per);
      sel.addEventListener("change", function () { table.per = +this.value; table.page = 1; renderResults(); });
      label.appendChild(sel); box.appendChild(label);
    }
  }
  $("res").tHead.addEventListener("click", function (event) {
    var th = event.target.closest("th[data-k]");
    if (!th) return;
    var c = resultCols().filter(function (o) { return o.k === th.dataset.k; })[0];
    if (!c) return;
    if (table.key === c.k) table.asc = !table.asc;
    else { table.key = c.k; table.asc = !!c.text; }   // numbers biggest first, names A to Z
    table.page = 1;
    renderResults(); renderSearch();
  });

  // ------------------------------------------------------------- show / hide criteria
  // Remembered on this device; phones start with the criteria folded so the chart comes first.
  (function () {
    var button = $("criteria-toggle"), saved = null;
    try { saved = localStorage.getItem("chart-criteria"); } catch (e) { /* private mode */ }
    function set(open, remember) {
      $("criteria").hidden = !open;
      button.textContent = open ? "Hide criteria" : "Show criteria";
      button.setAttribute("aria-expanded", open ? "true" : "false");
      if (remember) try { localStorage.setItem("chart-criteria", open ? "open" : "closed"); } catch (e) { /* private mode */ }
    }
    set(saved ? saved === "open" : window.innerWidth >= 600, false);
    button.addEventListener("click", function () { set($("criteria").hidden, true); });
  })();
  // Age quick picks: Any, Teens, 20s, 30s, 40s.
  $("age-quick").addEventListener("click", function (event) {
    var b = event.target.closest("[data-ages]");
    if (!b) return;
    var ends = b.dataset.ages.split(":");
    state.age_min = ends[0]; state.age_max = ends[1];
    syncControls(); load();
  });
  // Career year quick picks: Any, First year, First 5, Last 5 (Stathead's).
  $("yr-quick").addEventListener("click", function (event) {
    var b = event.target.closest("[data-yrs]");
    if (!b) return;
    var ends = b.dataset.yrs.split(":");
    state.yr_min = ends[0]; state.yr_max = ends[1];
    syncControls(); load();
  });

  // -------------------------------------------------------------- wiring
  // Teams <-> Players keeps the stats on the axes: "K%" for hitters is "bat:K%" for teams. Both X and Y
  // must exist in the other view, else both go back to its default pair (never half of each).
  function switchView(v, keepFind) {
    var axes = [state.x, state.y, state.z];
    if (v === "team") {
      axes = axes.map(function (s) { return s ? state.kind + ":" + s : ""; });
    } else {
      var at = function (s) { return s.indexOf(":"); };
      var named = axes.filter(function (s) { return at(s) > 0; }).map(function (s) { return s.slice(0, at(s)); });
      // Hitters unless every stat named is a pitching one: Teams' default pair (pit:ERA+ against
      // bat:wRC+) used to open Players on pitchers.
      var kind = named.length && named.every(function (n) { return n === "pit"; }) ? "pit" : "bat";
      if (kind !== state.kind) { state.pos = ""; state.min = "q"; }
      state.kind = kind;
      axes = axes.map(function (s) { return at(s) > 0 && s.slice(0, at(s)) === kind ? s.slice(at(s) + 1) : ""; });
    }
    state.view = v;
    if (!keepFind) { state.find = ""; state.picks = []; }
    state.ranges = [];   // 30 HR means nothing for a club: ranges belong to their view
    indexColumns();
    var ok = axes[0] && axes[1] && COLS[axes[0]] && COLS[axes[1]];
    state.x = ok ? axes[0] : DEFAULTS[key()][0];
    state.y = ok ? axes[1] : DEFAULTS[key()][1];
    state.z = ok && axes[2] && COLS[axes[2]] ? axes[2] : "";
    fillStats(); syncControls(); load();
  }
  $("view").addEventListener("click", function (event) {
    var v = event.target.dataset.v;
    if (!v || v === state.view) return;
    switchView(v, false);
  });
  $("kind").addEventListener("click", function (event) {
    var v = event.target.dataset.v;
    if (!v || v === state.kind) return;
    state.kind = v; state.x = DEFAULTS[v][0]; state.y = DEFAULTS[v][1]; state.z = ""; state.pos = ""; state.min = "q";
    state.ranges = [];
    fillStats(); syncControls(); load();
  });
  $("span").addEventListener("click", function (event) {
    var button = event.target.closest("[data-set]");
    if (!button) return;
    if (button.dataset.set === "range") { ranged = true; syncControls(); return; }
    if (!ranged) return;
    ranged = false;
    state.season = state.to;                                    // the range's last season on its own
    state.split = false; state.path = false;
    if (state.min !== "q" && +state.min >= 1000) state.min = "q";
    syncControls(); load();
  });
  ["season", "to"].forEach(function (id) {
    $(id).addEventListener("change", function () {
      // One end changes and the other stays, unless the pick passes it (app.js, .spanpick).
      var value = +this.value, first = +(state.season || value), last = +(state.to || state.season || value);
      if (id === "season") { first = value; if (!ranged || first > last) last = first; }
      else { last = value; if (last < first) first = last; }
      state.season = String(first); state.to = String(last);
      if (state.to === state.season) { state.split = false; state.path = false; }
      if (state.min !== "q" && +state.min >= 1000 && state.to === state.season) state.min = "q";
      syncControls(); load();
    });
  });
  // One tap sets both ends: Latest, Last 5, All time and the eras (web/eras.py).
  function pickRange(event) {
    var button = event.target.closest("[data-lo]");
    if (!button) return;
    state.season = button.dataset.lo; state.to = button.dataset.hi;
    ranged = state.season !== state.to;
    if (!ranged) {
      state.split = false; state.path = false;
      if (state.min !== "q" && +state.min >= 1000) state.min = "q";
    }
    syncControls(); load();
  }
  $("quick").addEventListener("click", pickRange);
  $("eras").addEventListener("click", pickRange);
  // Min and Max age: one end never passes the other.
  ["age_min", "age_max"].forEach(function (id) {
    $(id).addEventListener("change", function () {
      state[id] = this.value;
      if (state.age_min && state.age_max && +state.age_min > +state.age_max) {
        if (id === "age_min") state.age_max = state.age_min; else state.age_min = state.age_max;
      }
      syncControls(); load();
    });
  });
  // Career year ends (one never passes the other when both count the same way) and rookie.
  ["yr_min", "yr_max", "rookie"].forEach(function (id) {
    $(id).addEventListener("change", function () {
      state[id] = this.value;
      var a = +state.yr_min, b = +state.yr_max;
      if (state.yr_min && state.yr_max && (a > 0) === (b > 0) && a > b) {
        if (id === "yr_min") state.yr_max = state.yr_min; else state.yr_min = state.yr_max;
      }
      syncControls(); load();
    });
  });
  ["x", "y", "z", "pos", "league"].forEach(function (id) {
    $(id).addEventListener("change", function () { state[id] = this.value; if (id === "z") syncControls(); load(); });
  });
  // Team and "Only show that team" work on the data already loaded: no refetch.
  $("team").addEventListener("change", function () {
    state.team = this.value;
    if (!state.team) state.only = false;
    if (state.only) zoom = null;
    syncControls(); update();
  });
  $("only").addEventListener("change", function () {
    state.only = this.checked && !!state.team;
    zoom = null;
    update();
  });
  $("min").addEventListener("change", function () {
    if (this.value === "__custom") {
      var typed = window.prompt("Minimum " + (state.kind === "pit" ? "IP" : "PA"), "");
      var n = typed == null ? NaN : parseFloat(String(typed).replace(/,/g, ""));
      if (isNaN(n) || n < 0) { this.value = state.min; return; }
      state.min = String(Math.round(n));
      syncControls();
    } else {
      state.min = this.value;
    }
    load();
  });
  $("split").addEventListener("change", function () { state.split = this.checked; if (!this.checked) state.path = false; syncControls(); load(); });
  $("path").addEventListener("change", function () {
    var had = state.split && data && data.split;
    state.path = this.checked; if (this.checked) state.split = true;
    syncControls();
    if (had) update(); else load();   // lines over the season-by-season dots already loaded
  });
  $("era").addEventListener("change", function () { state.era = this.checked; load(); });
  ["color", "labels"].forEach(function (id) { $(id).addEventListener("change", function () { state[id] = this.value; update(); }); });
  // ------------------------------------------------------------- find suggestions
  // A dropdown under Find and highlight: the names on the chart that match what is typed (team
  // charts add players from /api/chart/find). Picking one fills the box, lights it up and brings
  // the chart back into view.
  function suggestBox(input, source, pick, enter) {
    var field = input.closest(".field"), wrap = document.createElement("div"), box = document.createElement("div");
    wrap.className = "find-wrap"; box.className = "results find-results"; box.hidden = true;
    box.id = input.id + "-list"; box.setAttribute("role", "listbox");
    input.setAttribute("role", "combobox"); input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", box.id); input.setAttribute("aria-expanded", "false");
    field.parentNode.insertBefore(wrap, field); wrap.appendChild(field); wrap.appendChild(box);
    var items = [], active = -1, ticket = 0;
    function close() { box.hidden = true; box.textContent = ""; items = []; active = -1; input.setAttribute("aria-expanded", "false"); }
    function render() {
      box.textContent = "";
      if (!items.length) { close(); return; }
      items.forEach(function (item, i) {
        var row = document.createElement("div"), text = document.createElement("span");
        var name = document.createElement("b"), sub = document.createElement("small");
        row.className = "find-opt" + (i === active ? " on" : ""); row.setAttribute("role", "option");
        if (item.logo) {
          var img = document.createElement("img");
          img.src = item.logo; img.alt = ""; img.width = 22; img.height = 22; img.loading = "lazy";
          row.appendChild(img);
        }
        name.textContent = item.label; text.appendChild(name);
        if (item.sub) { sub.textContent = item.sub; text.appendChild(sub); }
        row.appendChild(text);
        row.addEventListener("mousedown", function (event) { event.preventDefault(); });   // keep focus until the click
        row.addEventListener("click", function () { choose(item); });
        box.appendChild(row);
      });
      // Fit the space above an on-screen keyboard.
      var room = (window.visualViewport ? window.visualViewport.height : window.innerHeight) - input.getBoundingClientRect().bottom - 12;
      box.style.maxHeight = Math.max(160, Math.min(340, room)) + "px";
      box.hidden = false; input.setAttribute("aria-expanded", "true");
      var on = box.querySelector(".on");
      if (on && on.scrollIntoView) on.scrollIntoView({ block: "nearest" });
    }
    function choose(item) { ticket++; close(); input.value = item.value; pick(item); }
    function refresh() {
      var text = input.value.trim(), mine = ++ticket;
      if (!text || document.activeElement !== input) { close(); return; }
      source(text, function (list) {
        if (mine !== ticket || document.activeElement !== input) return;
        items = list.slice(0, 8);
        if (active >= items.length) active = -1;
        render();
      });
    }
    input.addEventListener("input", function () { active = -1; refresh(); });
    input.addEventListener("focus", refresh);
    input.addEventListener("blur", function () { setTimeout(function () { if (document.activeElement !== input) { ticket++; close(); } }, 150); });
    input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        var only = items.length === 1 ? items[0] : items[active];
        if (only) { event.preventDefault(); choose(only); return; }
        if (enter && input.value.trim()) { event.preventDefault(); ticket++; close(); enter(input.value.trim()); return; }
        close(); input.blur(); return;
      }
      if (box.hidden || !items.length) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        active = (active + (event.key === "ArrowDown" ? 1 : -1) + items.length + 1) % (items.length + 1);
        if (active === items.length) active = -1;
        render();
      } else if (event.key === "Escape") {
        event.preventDefault(); ticket++; close();
      }
    });
    return { refresh: refresh };
  }
  // Rank a match: the whole name starts with it, then a word does, then anywhere.
  function matchTier(name, needle) {
    var folded = fold(name);
    return folded.indexOf(needle) === 0 ? 0 : (" " + folded.replace(/[-.'\u2019]/g, " ")).indexOf(" " + needle) !== -1 ? 1 : 2;
  }
  function spanText(seasons) {
    if (!seasons.length) return "";
    var lo = Math.min.apply(null, seasons), hi = Math.max.apply(null, seasons);
    return lo === hi ? String(lo) : lo + "\u2013" + hi;
  }
  function listClubs(codes) {
    return codes.slice(0, 3).join(", ") + (codes.length > 3 ? " +" + (codes.length - 3) : "");
  }
  // After a pick: the keyboard goes away and, on a phone, the chart (a screen up) comes back into view.
  function revealHits() {
    if (!shown.some(function (r) { return r._hit; })) return;
    setTimeout(function () {
      var box = plot.getBoundingClientRect(), tall = window.visualViewport ? window.visualViewport.height : window.innerHeight;
      if (box.bottom < 120 || box.top > tall - 120) plot.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 250);
  }
  // What the Find box suggests: names on the chart (grouped, so a player over many seasons is one
  // line), best match first, then the most playing time.
  var FID_CODE = {};
  Object.keys(TEAMS).forEach(function (code) { if (TEAMS[code].fid != null) FID_CODE[TEAMS[code].fid] = code; });
  function findSource(text, done) {
    if (!data) { done([]); return; }
    var needle = fold(text), players = data.view === "player" || state.view === "player", groups = {}, list = [];
    shown.forEach(function (r) {
      if (!r.name || fold(r.name).indexOf(needle) === -1) return;
      var key = players ? "p" + r.id : "t" + r.name, g = groups[key];
      if (!g) { g = groups[key] = { name: r.name, tier: matchTier(r.name, needle), w: 0, n: 0, teams: [], seasons: [], logo: r.logo || "" }; list.push(g); }
      g.w += r.w || 0; g.n++;
      // A traded player's combined line is "- - -": name his clubs from the franchise ids instead.
      var codes = /^[-\s]+$/.test(r.team || "") ? (r.fids || []).map(function (f) { return FID_CODE[f]; }).filter(Boolean) : [r.team];
      codes.forEach(function (c) { if (c && g.teams.indexOf(c) === -1) g.teams.push(c); });
      if (r.season && g.seasons.indexOf(r.season) === -1) g.seasons.push(r.season);
    });
    var picked = state.picks.map(fold);
    list = list.filter(function (g) { return picked.indexOf(fold(g.name)) === -1; });
    list.sort(function (a, b) { return a.tier - b.tier || b.w - a.w || b.n - a.n || (a.name < b.name ? -1 : 1); });
    var items = list.slice(0, 8).map(function (g) {
      return { label: g.name, value: g.name, logo: g.logo, sub: players ? listClubs(g.teams.filter(function (t) { return t && !/^[-\s]+$/.test(t); })) + (data.split || g.seasons.length > 1 ? (g.teams.length ? " \u00b7 " : "") + spanText(g.seasons) : "") : g.teams[0] + (g.seasons.length ? " \u00b7 " + spanText(g.seasons) : "") };
    });
    done(items);
    // Team charts: a player's name lights up his clubs, so offer players too.
    if (players || needle.length < 3 || items.length >= 8) return;
    var lo = data.lo, hi = data.hi;
    fetch("/api/chart/find?q=" + encodeURIComponent(needle) + "&season=" + data.lo + "&to=" + data.hi)
      .then(function (r) { return r.json(); })
      .then(function (payload) {
        if (!data || data.lo !== lo || data.hi !== hi) return;
        var more = (payload.players || []).filter(function (p) { return p.stints && p.stints.length && picked.indexOf(fold(p.name)) === -1; }).slice(0, 8 - items.length).map(function (p) {
          var clubs = [];
          p.stints.forEach(function (s) { if (clubs.indexOf(s[1]) === -1) clubs.push(s[1]); });
          return { label: p.name, value: p.name, sub: "Player \u00b7 " + listClubs(clubs) };
        });
        if (more.length) done(items.concat(more));
      }).catch(function () {});
  }
  // A pick joins the list. On a touch screen the keyboard goes so the chart shows; with a mouse the
  // box keeps focus for the next name.
  suggestBox($("find"), findSource, function (item) {
    addPick(item.value);
    if (!(window.matchMedia && window.matchMedia("(pointer: fine)").matches)) $("find").blur();
    revealHits();
  }, addPick);
  $("find").addEventListener("keydown", function (event) {
    if (event.key === "Backspace" && !this.value && state.picks.length) dropPick(state.picks[state.picks.length - 1]);
  });
  var findTimer = null;
  $("find").addEventListener("input", function () {
    var value = this.value;
    clearTimeout(findTimer);
    findTimer = setTimeout(function () { state.find = value; update(); }, shown.length > 3000 ? 200 : 60);
  });
  ["mean", "trend", "logos"].forEach(function (id) { $(id).addEventListener("change", function () { state[id] = this.checked; update(); }); });
  $("csv").addEventListener("click", csv);
  $("copy").addEventListener("click", function () {
    var button = this, done = function () { button.textContent = "Link copied"; setTimeout(function () { button.textContent = "Copy link"; }, 1600); };
    if (navigator.clipboard) navigator.clipboard.writeText(window.location.href).then(done, done); else done();
  });
  var timer = null;
  if (window.ResizeObserver) new ResizeObserver(function () { clearTimeout(timer); timer = setTimeout(draw, 60); }).observe(plot);
  else window.addEventListener("resize", draw);
  try { TEAM_COLORS = JSON.parse(root.dataset.colors || "{}"); } catch (e) { TEAM_COLORS = {}; }
  fillStats(); syncControls(); load();
  // Camera button: Download PNG, Copy image, Share (static/chartimage.js).
  if (window.ChartImage) ChartImage.attach({
    button: $("img"), svg: svg,
    title: function () { return $("title").textContent; },
    sub: function () { return $("count").textContent; },
    name: function () { return location.host.split(".")[0] + " " + $("title").textContent + " " + (data ? data.label : ""); },
    footer: "Data: FanGraphs, Baseball-Reference (bWAR), Baseball Savant"
  });
})();
