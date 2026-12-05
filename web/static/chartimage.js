/* Chart image: save, copy or share the chart on show as a PNG, like Plotly's camera button.
 *
 * The same file runs on the baseball and basketball sites. A chart page calls
 *   ChartImage.attach({button, svg, title(), sub(), name(), footer (text or a function)})
 * and the button opens a small menu: Download PNG, Copy image and, where the browser can share
 * files (Safari on iPad and iPhone, Chrome on Android), Share..., which offers Save to Photos.
 * With link() (the Compare page: its address is the comparison) the menu ends with Copy link,
 * and a browser that shares text but not files (Firefox on Android) gets Share link... instead.
 *
 * An SVG drawn into a canvas cannot load anything itself, so the copy that is drawn carries
 * everything inline: every element's computed style (the page's CSS variables resolved), team
 * logos as data URLs and the Geist font as a data URL. The PNG is rendered when the menu opens,
 * so a tap on Share or Copy still counts as the tap that Safari requires for them.
 */
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  var PROPS = ["fill", "fill-opacity", "stroke", "stroke-width", "stroke-dasharray", "stroke-opacity",
    "stroke-linecap", "stroke-linejoin", "opacity", "font-size", "font-weight", "font-family", "font-style",
    "paint-order", "text-anchor", "dominant-baseline", "letter-spacing", "visibility", "display"];
  var cache = {};

  function asDataUrl(url) {
    if (!cache[url]) {
      cache[url] = fetch(url).then(function (r) {
        if (!r.ok) throw new Error(r.status);
        return r.blob();
      }).then(function (blob) {
        return new Promise(function (resolve, reject) {
          var reader = new FileReader();
          reader.onload = function () { resolve(reader.result); };
          reader.onerror = reject;
          reader.readAsDataURL(blob);
        });
      }).catch(function () { delete cache[url]; return null; });
    }
    return cache[url];
  }

  function fontUrl() {
    var link = Array.prototype.find.call(document.styleSheets, function (s) { return s.href && /app\.css/.test(s.href); });
    return new URL("fonts/geist-latin.woff2", link ? link.href : location.origin + "/static/").href;
  }

  // The SVG as standalone markup: styles inlined, images and font embedded.
  function markup(svg) {
    var clone = svg.cloneNode(true);
    var from = [svg].concat(Array.prototype.slice.call(svg.querySelectorAll("*")));
    var to = [clone].concat(Array.prototype.slice.call(clone.querySelectorAll("*")));
    for (var i = 0; i < from.length; i++) {
      var tag = from[i].tagName.toLowerCase();
      if (tag === "defs" || tag === "clippath") continue;
      var cs = getComputedStyle(from[i]), parts = [];
      PROPS.forEach(function (p) {
        var v = cs.getPropertyValue(p);
        if (v !== "" && v != null) parts.push(p + ":" + v);
      });
      to[i].setAttribute("style", parts.join(";"));
      to[i].removeAttribute("class");
    }
    var box = svg.viewBox.baseVal, width = box && box.width ? box.width : svg.clientWidth;
    var height = box && box.height ? box.height : svg.clientHeight;
    clone.setAttribute("xmlns", NS);
    clone.setAttribute("width", width);
    clone.setAttribute("height", height);
    var hrefs = {};
    Array.prototype.forEach.call(clone.querySelectorAll("image"), function (img) {
      var href = img.getAttribute("href") || img.getAttribute("xlink:href");
      if (href && !/^data:/.test(href)) hrefs[new URL(href, location.href).href] = true;
    });
    var urls = Object.keys(hrefs);
    return Promise.all([asDataUrl(fontUrl())].concat(urls.map(asDataUrl))).then(function (got) {
      var font = got[0], inline = {};
      urls.forEach(function (u, k) { inline[u] = got[k + 1]; });
      Array.prototype.forEach.call(clone.querySelectorAll("image"), function (img) {
        var href = img.getAttribute("href") || img.getAttribute("xlink:href");
        var data = href && inline[new URL(href, location.href).href];
        if (data) { img.setAttribute("href", data); img.removeAttribute("xlink:href"); }
      });
      if (font) {
        var style = document.createElementNS(NS, "style");
        style.textContent = "@font-face{font-family:'Geist';src:url(" + font + ") format('woff2');font-weight:100 900}";
        clone.insertBefore(style, clone.firstChild);
      }
      return { text: new XMLSerializer().serializeToString(clone), width: width, height: height };
    });
  }

  function loadImage(src) {
    return new Promise(function (resolve, reject) {
      var img = new Image();
      img.onload = function () { resolve(img); };
      img.onerror = function () { reject(new Error("The chart could not be drawn as an image.")); };
      img.src = src;
    });
  }

  function wrap(ctx, text, maxWidth) {
    var words = String(text || "").split(/\s+/), lines = [], line = "";
    words.forEach(function (w) {
      var next = line ? line + " " + w : w;
      if (ctx.measureText(next).width > maxWidth && line) { lines.push(line); line = w; } else line = next;
    });
    if (line) lines.push(line);
    return lines;
  }

  // The PNG: the chart's title and count line above the chart, the source below.
  function render(o) {
    return markup(o.svg).then(function (m) {
      var url = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(m.text);
      return loadImage(url).then(function (img) {
        var root = getComputedStyle(document.documentElement);
        var bg = root.getPropertyValue("--surface").trim() || "#111722";
        var text = root.getPropertyValue("--text").trim() || "#e5e7eb";
        var muted = root.getPropertyValue("--muted").trim() || "#94a3b8";
        var font = getComputedStyle(document.body).fontFamily || "system-ui, sans-serif";
        var pad = 18, scale = Math.min(3, Math.max(2, window.devicePixelRatio || 1));
        // iOS caps a canvas at about 16.7 million pixels.
        var probe = document.createElement("canvas").getContext("2d");
        probe.font = "600 17px " + font;
        var titleLines = wrap(probe, o.title(), m.width - 2 * pad);
        probe.font = "12px " + font;
        var subLines = wrap(probe, o.sub(), m.width - 2 * pad);
        // The source line wraps like the title (a long one was cut off at the image's edge).
        probe.font = "11px " + font;
        var footLines = wrap(probe, (typeof o.footer === "function" ? o.footer() : o.footer) || "", m.width - 2 * pad);
        var head = pad + titleLines.length * 22 + subLines.length * 16 + 8, foot = footLines.length ? 12 + footLines.length * 14 : 10;
        var W = m.width, H = head + m.height + foot;
        while (W * H * scale * scale > 16e6 && scale > 1) scale -= 0.5;
        var canvas = document.createElement("canvas");
        canvas.width = Math.round(W * scale); canvas.height = Math.round(H * scale);
        var ctx = canvas.getContext("2d");
        ctx.scale(scale, scale);
        ctx.fillStyle = bg; ctx.fillRect(0, 0, W, H);
        var y = pad + 15;
        ctx.fillStyle = text; ctx.font = "600 17px " + font;
        titleLines.forEach(function (line) { ctx.fillText(line, pad, y); y += 22; });
        ctx.fillStyle = muted; ctx.font = "12px " + font;
        subLines.forEach(function (line) { ctx.fillText(line, pad, y - 4); y += 16; });
        ctx.drawImage(img, 0, head, m.width, m.height);
        ctx.font = "11px " + font; ctx.fillStyle = muted;
        footLines.forEach(function (line, i) { ctx.fillText(line, pad, head + m.height + 16 + i * 14); });
        return new Promise(function (resolve, reject) {
          canvas.toBlob(function (blob) { blob ? resolve(blob) : reject(new Error("No image")); }, "image/png");
        });
      });
    });
  }

  function canShareFiles() {
    try {
      return !!(navigator.canShare && navigator.share &&
        navigator.canShare({ files: [new File(["x"], "x.png", { type: "image/png" })] }));
    } catch (e) { return false; }
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text);
    return new Promise(function (resolve, reject) {   // no async clipboard (an http page, an old browser)
      var box = document.createElement("textarea");
      box.value = text; box.setAttribute("readonly", ""); box.style.position = "fixed"; box.style.opacity = "0";
      document.body.appendChild(box); box.select();
      var done = false;
      try { done = document.execCommand("copy"); } catch (e) { done = false; }
      box.remove();
      done ? resolve() : reject(new Error("copy"));
    });
  }

  function attach(o) {
    var button = o.button, menu = document.createElement("div"), job = null, ready = null;
    var address = typeof o.link === "function" ? o.link : null;   // not "link": the download below makes one
    menu.className = "imgmenu"; menu.hidden = true; menu.setAttribute("role", "menu");
    button.parentNode.style.position = "relative";
    button.parentNode.appendChild(menu);
    button.setAttribute("aria-haspopup", "menu"); button.setAttribute("aria-expanded", "false");
    var items = [["download", "Download PNG"], ["copy", "Copy image"]];
    if (canShareFiles()) items.push(["share", "Share\u2026"]);
    else if (address && navigator.share) items.push(["sharelink", "Share link\u2026"]);
    if (address) items.push(["link", "Copy link"]);
    var status = document.createElement("div");
    status.className = "imgmenu-status";
    items.forEach(function (it) {
      var b = document.createElement("button");
      b.type = "button"; b.dataset.act = it[0]; b.textContent = it[1]; b.setAttribute("role", "menuitem");
      menu.appendChild(b);
    });
    menu.appendChild(status);
    function say(text) { status.textContent = text || ""; }
    function close() { menu.hidden = true; button.setAttribute("aria-expanded", "false"); }
    function open() {
      menu.hidden = false; button.setAttribute("aria-expanded", "true"); say("Preparing\u2026");
      ready = null;
      job = render(o).then(function (blob) { ready = blob; say(""); return blob; },
        function (err) { say(err.message || "Could not make the image."); throw err; });
      job.catch(function () {});
    }
    function fileName() { return (o.name() || "chart").replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").toLowerCase() + ".png"; }
    button.addEventListener("click", function (e) {
      e.stopPropagation();
      if (menu.hidden) open(); else close();
    });
    document.addEventListener("click", function (e) { if (!menu.hidden && !menu.contains(e.target)) close(); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
    menu.addEventListener("click", function (e) {
      var act = e.target.dataset && e.target.dataset.act;
      if (!act || !job) return;
      e.stopPropagation();
      if (act === "link") {
        copyText(address()).then(function () { say("Link copied"); setTimeout(close, 900); },
          function () { say("Copy was blocked; copy the address instead."); });
        return;
      }
      if (act === "sharelink") {
        navigator.share({ title: o.title(), url: address() }).then(close, function (err) {
          if (err && err.name !== "AbortError") say("Sharing failed; use Copy link.");
        });
        return;
      }
      if (act === "copy") {
        if (!navigator.clipboard || !window.ClipboardItem) { say("This browser cannot copy images; use Download."); return; }
        // Safari wants the ClipboardItem made inside the tap, holding a promise of the image.
        navigator.clipboard.write([new ClipboardItem({ "image/png": job })])
          .then(function () { say("Copied"); setTimeout(close, 900); },
            function () { say("Copy was blocked; use Download or Share."); });
        return;
      }
      if (!ready) { say("Still preparing\u2026 tap again in a moment."); return; }
      if (act === "share") {
        var file = new File([ready], fileName(), { type: "image/png" });
        navigator.share({ files: [file], title: o.title() }).then(close, function (err) {
          if (err && err.name !== "AbortError") say("Sharing failed; use Download.");
        });
        return;
      }
      var link = document.createElement("a");
      link.href = URL.createObjectURL(ready);
      link.download = fileName();
      document.body.appendChild(link); link.click(); link.remove();
      setTimeout(function () { URL.revokeObjectURL(link.href); }, 60000);
      say("Saved"); setTimeout(close, 900);
    });
    return { render: function () { return render(o); }, open: open, close: close };
  }

  window.ChartImage = { attach: attach, render: render };
})();
