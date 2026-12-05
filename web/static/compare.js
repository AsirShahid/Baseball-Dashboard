/* Compare page: the Share button (templates/_compare_board.html). Its image is the hidden SVG card
 * the server drew (web/compareboard.py), made into a PNG by chartimage.js under the comparison's
 * title, the season and view line, and the data source. The same file runs on both sites. */
(function () {
  "use strict";
  var button = document.getElementById("cmp-share"), card = document.getElementById("cmp-card");
  if (!button || !card || !window.ChartImage) return;
  var about = card.parentNode.dataset;
  ChartImage.attach({
    button: button, svg: card,
    title: function () { return about.title; },
    sub: function () { return about.sub; },
    name: function () { return location.host.split(".")[0] + " " + about.title + " " + about.sub.split(" \u00b7 ")[0]; },
    footer: function () { return location.host + (about.source ? " \u00b7 " + about.source : ""); },
    link: function () { return location.href; }
  });
})();
