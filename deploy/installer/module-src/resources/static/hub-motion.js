/* Hub motion layer. Uses Motion (the vanilla Framer Motion engine, window.Motion) when
   /static/vendor/motion.js is loaded, and the Web Animations API otherwise, so pages behave
   the same either way. Everything here is cosmetic: failures never leave content hidden. */
(function () {
  "use strict";
  var reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var M = window.Motion || null;
  var EASE = [0.16, 1, 0.3, 1];

  function fadeUp(el, delay) {
    var done = function () { el.removeAttribute("data-motion-armed"); };
    try {
      var kf = { opacity: [0, 1], transform: ["translateY(14px) scale(.985)", "translateY(0) scale(1)"] };
      if (M && M.animate) {
        M.animate(el, kf, { duration: 0.55, delay: delay, ease: EASE }).finished.then(done, done);
      } else {
        el.animate(kf, { duration: 550, delay: delay * 1000, easing: "cubic-bezier(.16,1,.3,1)", fill: "backwards" })
          .finished.then(done, done);
      }
    } catch (e) { done(); }
  }

  function stagger(list, base) {
    list = Array.prototype.slice.call(list);
    if (reduce || !list.length) return;
    list.forEach(function (el, i) {
      if (el.__hubMotion) return;
      el.__hubMotion = true;
      el.setAttribute("data-motion-armed", "");
      fadeUp(el, (base || 0) + Math.min(i, 12) * 0.06);
    });
    setTimeout(function () { list.forEach(function (el) { el.removeAttribute("data-motion-armed"); }); }, 2500);
  }

  function countUp(el) {
    var txt = (el.textContent || "").trim();
    if (!/^\d[\d,]*$/.test(txt) || reduce || el.__hubCount) return;
    el.__hubCount = true;
    var target = parseInt(txt.replace(/,/g, ""), 10);
    if (!target || target > 1e7) return;
    var t0 = performance.now(), dur = 700;
    (function tick(now) {
      var p = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = Math.round(target * e).toLocaleString("en-US");
      if (p < 1) requestAnimationFrame(tick); else el.textContent = txt;
    })(t0);
  }

  // Tiles already have a CSS entrance (tileIn) and are rebuilt on every live refresh, so only
  // the number count-up is added here, and only on the first render.
  var tilesIntro = false;
  function decorateTiles(root) {
    root = root || document;
    if (tilesIntro || !root.querySelector(".tile")) return;
    tilesIntro = true;
    var host = document.getElementById("tiles");
    if (host) setTimeout(function () { host.classList.add("settled"); }, 900);
    root.querySelectorAll(".tile .n").forEach(countUp);
  }

  function boot() {
    decorateTiles();
    var host = document.getElementById("tiles");
    if (host && window.MutationObserver) {
      new MutationObserver(function () { decorateTiles(host); }).observe(host, { childList: true });
    }
    // Pages change by un-hiding sections: animate whatever just appeared.
    if (window.MutationObserver) {
      new MutationObserver(function (muts) {
        muts.forEach(function (m) {
          var el = m.target;
          if (m.attributeName === "hidden" && !el.hidden && el.matches &&
              el.matches(".hub-detail, #overviewOnly, .panel[data-em-group]")) {
            stagger(el.querySelectorAll(":scope > .panel, :scope > .tiles > .tile, :scope > .grid2 > *"), 0.02);
          }
        });
      }).observe(document.body, { attributes: true, attributeFilter: ["hidden"], subtree: true });
    }
    stagger(document.querySelectorAll(".hub-content .panel:not([hidden])"), 0.15);

    // Theme switch: ease colours for a moment.
    document.addEventListener("click", function (ev) {
      var t = ev.target.closest && ev.target.closest("#themeToggleBtn");
      if (!t) return;
      var root = document.documentElement;
      root.classList.add("theme-fade");
      setTimeout(function () { root.classList.remove("theme-fade"); }, 600);
    }, true);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
