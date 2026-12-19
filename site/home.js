/* Home page scroll stages. One requestAnimationFrame loop; each stage reads its own progress and
   writes styles straight onto its elements. Without JavaScript, or with "reduce motion" on,
   <html> never gets .js-stage: every section lies flat and nothing moves by itself.
   - #hero: a pinned film. The pen draws its stroke, the camera moves in on it and the headline's
     words drift apart
   - [data-deck]: "What Vaundro does". Three index cards dealt from a face-down pile and flipped
   - [data-story]: the demo screens wipe in per step, the step cards are dealt in from the right,
     and a route inks itself down beside them with a rider at the step being read
   - .panels: each row lands from its side, then its ticks draw and its chips pop in
   - .plans: the plan cards start as a pile and spread out; launch prices get struck through
   - .film-frame: the explainer film tilts up as it arrives and plays only while it is on screen
   - .closing: the room photo moves at its own depth
   - [data-reveal]: blocks rise in once when they come into view
   - .top: clear over the hero photo, solid after it
   - .plan-pick: on phones, one plan's column of the comparison table at a time */
(function () {
  "use strict";
  var root = document.documentElement;
  var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- Scroll maths ---------- */
  function clamp(v, a, b) { return Math.min(b === undefined ? 1 : b, Math.max(a || 0, v)); }
  function lerp(a, b, t) { return a + (b - a) * t; }
  function range(v, a, b) { return clamp((v - a) / (b - a)); }       // where v sits in [a, b], 0–1
  function out(t) { return 1 - Math.pow(1 - t, 3); }                   // arrives and settles
  function smooth(t) { return t * t * (3 - 2 * t); }
  function pin(el) {                                                   // progress through a tall section
    var r = el.getBoundingClientRect(), vh = window.innerHeight;
    return { p: clamp(-r.top / Math.max(1, r.height - vh)), r: r, vh: vh };
  }
  // How far an element has come up the screen: 0 as its top enters at the bottom (plus lead
  // pixels), 1 once it has travelled `span` screen heights.
  function arrive(el, span, lead) {
    var r = el.getBoundingClientRect(), vh = window.innerHeight;
    return clamp((vh - r.top - (lead || 0)) / (vh * span));
  }
  function each(list, fn) { for (var i = 0; i < list.length; i++) fn(list[i], i); }
  function all(sel, el) { return [].slice.call((el || document).querySelectorAll(sel)); }

  /* ---------- One loop ---------- */
  var subs = [];
  function drive(section, render) {                                    // pinned stages
    var last = -1;
    subs.push(function () {
      var m = pin(section);
      if (m.r.bottom < 0 || m.r.top > m.vh) return;
      if (Math.abs(m.p - last) < 0.00005) return;
      last = m.p;
      render(m.p);
    });
  }
  function every(render) { subs.push(render); }                        // things that follow position
  function loop() { for (var i = 0; i < subs.length; i++) subs[i](); requestAnimationFrame(loop); }

  var stage = !still && window.CSS && CSS.supports("position", "sticky");
  if (stage) root.classList.add("js-stage");
  var wideStory = window.matchMedia("(min-width: 961px)");
  var wideDeck = window.matchMedia("(min-width: 861px)");

  /* ---------- Hero film ----------
     0.00–0.34  the pen draws the stroke along the paper; 0.34–0.44 it lifts. Nothing else moves yet
     0.00–1.00  the camera moves in on the pen's tip
     0.38–0.56  the line under the headline and the buttons fall away
     0.42–0.96  each word lifts and fades at its own speed, outer words first
     0.60–0.95  the room goes dark, ready for the film */
  var hero = document.getElementById("hero");
  if (stage && hero) {
    var photo = hero.querySelector(".hero-photo");
    var dark = hero.querySelector(".hero-dark");
    var copy = hero.querySelector(".hero-copy");
    var h1 = hero.querySelector("h1");
    var rest = all(".hero-sub, .cta, .cta-more", hero);
    // Wrap each word (keeping the <br>) so it can move on its own; the text itself is unchanged.
    var words = [];
    each([].slice.call(h1.childNodes), function (n) {
      if (n.nodeType !== 3) return;
      var frag = document.createDocumentFragment();
      n.textContent.split(/(\s+)/).forEach(function (part) {
        if (!part) return;
        if (/^\s+$/.test(part)) { frag.appendChild(document.createTextNode(part)); return; }
        var w = document.createElement("span"); w.className = "w"; w.textContent = part;
        frag.appendChild(w); words.push(w);
      });
      h1.replaceChild(frag, n);
    });
    var mid = (words.length - 1) / 2;

    // The pen draws the stroke. Both are full-size layers of the same 1672x941 photo, cropped like
    // the desk (cover, anchored bottom-centre); the tip runs along the stroke's centre line, from
    // (567, 925) to (1395, 857) in photo pixels.
    var pen = hero.querySelector(".hero-pen"), stroke = hero.querySelector(".hero-stroke");
    var drawn = [0, 0];
    function draw(t, lift) {
      drawn = [t, lift];
      if (!pen || pen.offsetWidth === 0) return;                       // phones: one still photo
      var W = photo.offsetWidth, H = photo.offsetHeight, k = Math.max(W / 1672, H / 941);
      var ox = (1672 * k - W) / 2, x = lerp(567, 1395, t), y = lerp(925, 857, t);
      // The pen's box is the whole photo, not the screen, so the photo's crop doesn't cut it as it moves.
      pen.style.cssText += ";inset:auto;left:" + -ox + "px;top:" + (H - 941 * k) + "px;width:" + 1672 * k + "px;height:" + 941 * k + "px";
      stroke.style.clipPath = "inset(0 " + Math.max(0, W - ((x + 6) * k - ox)) + "px 0 0)";
      pen.style.opacity = "1";
      pen.style.transform = "translate3d(" + (x - 1395) * k + "px," + ((y - 857) * k - lift * 26 * k) + "px,0) rotate(" + lift * -3 + "deg)";
    }
    window.addEventListener("resize", function () { draw(drawn[0], drawn[1]); });

    drive(hero, function (p) {
      draw(smooth(range(p, 0, 0.34)), out(range(p, 0.34, 0.44)));
      var cam = smooth(p);
      photo.style.transform = "translate3d(0," + (-cam * 3) + "vh,0) scale(" + lerp(1, 1.32, cam) + ")";
      var fall = out(range(p, 0.38, 0.56));
      each(rest, function (el, i) {
        el.style.opacity = String(1 - fall);
        el.style.transform = "translate3d(0," + fall * (24 + i * 14) + "px,0)";
      });
      each(words, function (w, i) {
        var d = Math.abs(i - mid) / (mid || 1);                        // 0 in the middle, 1 at the ends
        var t = smooth(range(p, 0.42 + (1 - d) * 0.12, 0.74 + (1 - d) * 0.22));
        var side = i < mid ? -1 : 1;
        w.style.transform = "translate3d(" + side * d * t * 6 + "vw," + (-t * (14 + d * 10)) + "vh,0) rotate(" + side * t * d * 4 + "deg)";
        w.style.opacity = String(1 - t);
        w.style.filter = t > 0.01 ? "blur(" + t * 10 + "px)" : "";
      });
      copy.style.visibility = p > 0.97 ? "hidden" : "";                // no invisible buttons to click
      dark.style.opacity = String(out(range(p, 0.6, 0.95)) * 0.92);
    });
  }

  /* ---------- What Vaundro does: the deck ----------
     0.00–0.10  three cards lie face down in a pile in the middle
     card i     dealt over [0.10 + 0.26i, 0.36 + 0.26i]: it rises off the pile, turns over and
                settles in its place */
  var deck = document.querySelector("[data-deck]");
  if (stage && deck) {
    var cardsBox = deck.querySelector(".what-cards");
    var cards = all(".what-card", deck);
    var home = [];
    var TILT = [-7, 3, 9];
    var measureDeck = function () {
      each(cards, function (c) { c.style.transform = "none"; });
      var b = cardsBox.getBoundingClientRect();
      home = cards.map(function (c, i) {
        var r = c.getBoundingClientRect();
        return { dx: b.left + b.width / 2 - (r.left + r.width / 2) + (i - 1) * 10, dy: b.top + b.height / 2 - (r.top + r.height / 2) + (i - 1) * 8 };
      });
    };
    measureDeck();
    window.addEventListener("resize", measureDeck);
    window.addEventListener("load", measureDeck);
    var renderDeck = function (p) {
      if (!wideDeck.matches) {                                         // phones: each card turns over as it arrives
        each(cards, function (c) {
          var t = out(arrive(c, 0.5, 40));
          c.style.transform = "rotateY(" + (1 - t) * 180 + "deg) translate3d(0," + (1 - t) * 30 + "px,0)";
          c.style.zIndex = "";
        });
        return;
      }
      each(cards, function (c, i) {
        var t = smooth(range(p, 0.1 + i * 0.26, 0.36 + i * 0.26));
        var lift = Math.sin(t * Math.PI);                              // highest half way through the deal
        var h = home[i] || { dx: 0, dy: 0 };
        c.style.transform = "translate3d(" + h.dx * (1 - t) + "px," + (h.dy * (1 - t) - lift * 40) + "px," + lift * 120 + "px)" +
          " rotateZ(" + TILT[i] * (1 - t) + "deg) rotateY(" + (1 - t) * 180 + "deg)";
        c.style.zIndex = String(t > 0 && t < 1 ? 20 : 10 - i);       // the card in hand is on top
      });
    };
    drive(deck, function (p) { if (wideDeck.matches) renderDeck(p); });
    every(function () { if (!wideDeck.matches) renderDeck(0); });
  }

  /* ---------- See it in the demo: screens, dealt step cards and the route ---------- */
  var story = document.querySelector("[data-story]");
  if (stage && story) {
    var steps = all(".story-step", story);
    var screens = all(".story-screen", story);
    var rail = document.createElement("div");
    rail.className = "rail"; rail.setAttribute("aria-hidden", "true");
    rail.innerHTML = "<i></i>" + steps.map(function () { return "<b></b>"; }).join("") + "<u></u>";
    story.appendChild(rail);
    var ink = rail.querySelector("i"), nodes = all("b", rail), rider = rail.querySelector("u");
    var railTop = 0, railLen = 1, nodeAt = [];
    var measureRail = function () {
      if (!wideStory.matches) return;
      each(steps, function (s) { s.style.transform = "none"; });
      var b = story.getBoundingClientRect();
      var first = steps[0].getBoundingClientRect(), last = steps[steps.length - 1].getBoundingClientRect();
      var scr = screens[0].getBoundingClientRect();
      railTop = first.top + first.height / 2 - b.top;
      railLen = Math.max(1, last.top + last.height / 2 - b.top - railTop);
      rail.style.left = ((scr.right + first.left) / 2 - b.left - 1) + "px";
      rail.style.top = railTop + "px";
      rail.style.height = railLen + "px";
      nodeAt = steps.map(function (s) { var r = s.getBoundingClientRect(); return (r.top + r.height / 2 - b.top - railTop); });
      each(nodes, function (nd, i) { nd.style.top = nodeAt[i] + "px"; });
    };
    measureRail();
    window.addEventListener("resize", measureRail);
    window.addEventListener("load", measureRail);
    var current = -1;
    every(function () {
      if (!wideStory.matches) {
        each(screens, function (s) { s.style.clipPath = ""; s.style.transform = ""; s.style.filter = ""; });
        each(steps, function (s) { s.style.transform = ""; s.style.opacity = ""; });
        return;
      }
      var r = story.getBoundingClientRect(), vh = window.innerHeight;
      if (r.bottom < -vh || r.top > vh * 2) return;
      // f: which step is at the middle of the screen, as a running number (1.5 = half way from
      // the second step to the third). Each next screen wipes up as its step arrives.
      var n = steps.length, midY = vh / 2;
      var c0 = steps[0].getBoundingClientRect(), c1 = steps[1].getBoundingClientRect();
      var f = clamp((midY - (c0.top + c0.height / 2)) / Math.max(1, c1.top - c0.top), 0, n - 1);
      for (var i = 1; i < screens.length; i++) {
        var w = smooth(range(f, i - 0.55, i - 0.05));
        screens[i].style.clipPath = "inset(" + ((1 - w) * 100).toFixed(2) + "% 0 0 0 round 12px)";
      }
      for (var j = 0; j < screens.length - 1; j++) {
        var gone = smooth(range(f, j + 0.45, j + 0.95));
        screens[j].style.transform = "scale(" + lerp(1, 0.965, gone) + ")";
        screens[j].style.filter = gone > 0.01 ? "brightness(" + lerp(1, 0.55, gone) + ")" : "";
      }
      // Step cards: dealt in from the right with a turn, then they settle.
      each(steps, function (s, k) {
        var q = out(arrive(s, 0.5));
        s.style.transform = "translate3d(" + (1 - q) * 30 + "vw,0,0) rotate(" + (1 - q) * (k % 2 ? -7 : 7) + "deg)";
        s.style.opacity = String(Math.max(0.12, q));
      });
      // The route: drawn down to the middle of the screen, with the rider on its tip.
      var y = clamp(midY - (r.top + railTop), 0, railLen);
      ink.style.transform = "scaleY(" + (y / railLen).toFixed(4) + ")";
      rider.style.top = y + "px";
      each(nodes, function (nd, k) { nd.classList.toggle("on", y >= nodeAt[k] - 1); });
      var on = Math.max(0, Math.min(n - 1, Math.round(f)));
      if (on !== current) {
        current = on;
        each(steps, function (s, x) { s.classList.toggle("on", x === on); });
      }
    });
  }

  /* ---------- Panels: each row lands from its side, then its details arrive ---------- */
  var panels = all(".panels > .panel");
  if (stage && panels.length) {
    var ticks = panels.map(function (p) {
      var paths = all(".facts-list path", p);
      paths.forEach(function (path) { path.setAttribute("pathLength", "1"); });
      return { paths: paths, chips: all(".chips li", p) };
    });
    every(function () {
      each(panels, function (p, i) {
        var q = out(arrive(p, 0.55));
        var side = i % 2 ? 1 : -1;
        p.style.transform = "translate3d(" + side * (1 - q) * 34 + "vw," + (1 - q) * 12 + "vh,0) rotate(" + side * (1 - q) * 6 + "deg)";
        p.style.opacity = String(Math.min(1, 0.1 + q * 1.2));
        var after = arrive(p, 0.5, window.innerHeight * 0.35);         // once it has landed
        each(ticks[i].paths, function (path, k) { path.style.setProperty("--d", String(1 - out(range(after, k * 0.18, k * 0.18 + 0.4)))); });
        each(ticks[i].chips, function (c, k) {
          var t = out(range(after, k * 0.05, k * 0.05 + 0.3));
          c.style.opacity = String(t);
          c.style.transform = "translate3d(0," + (1 - t) * 10 + "px,0) scale(" + lerp(0.8, 1, t) + ")";
        });
      });
    });
  }

  /* ---------- Plans: a pile that spreads out, then the launch prices are struck ---------- */
  var plans = document.querySelector(".plans");
  if (stage && plans) {
    var planCards = all(":scope > .plan", plans);
    var strikes = all(".price s", plans);
    var spot = [];
    var PTILT = [-6, 4, -3, 7];
    var measurePlans = function () {
      each(planCards, function (c) { c.style.transform = "none"; });
      var b = plans.getBoundingClientRect(), cy = Math.min(b.height / 2, window.innerHeight * 0.4);
      spot = planCards.map(function (c) {
        var r = c.getBoundingClientRect();
        return { dx: b.width / 2 - (r.left - b.left + r.width / 2), dy: cy - (r.top - b.top + r.height / 2) };
      });
    };
    measurePlans();
    window.addEventListener("resize", measurePlans);
    window.addEventListener("load", measurePlans);
    every(function () {
      var r = plans.getBoundingClientRect(), vh = window.innerHeight;
      if (r.bottom < 0 || r.top > vh) return;
      var p = smooth(range(vh * 0.95 - r.top, 0, vh * 0.6));
      each(planCards, function (c, i) {
        var o = spot[i]; if (!o) return;
        c.style.transform = "translate3d(" + o.dx * (1 - p) + "px," + o.dy * (1 - p) + "px,0) rotate(" + PTILT[i % 4] * (1 - p) + "deg) scale(" + lerp(0.92, 1, p) + ")";
        c.style.zIndex = String(10 - i);
      });
      var st = out(range(vh * 0.95 - r.top, vh * 0.55, vh * 0.85)) * 100;
      each(strikes, function (s) { s.style.setProperty("--st", st.toFixed(1) + "%"); });
    });
  }

  /* ---------- The explainer film ----------
     Plays while it is on screen (never with "reduce motion": then the button starts it) and pauses
     off screen. On arrival it tilts up from the table and grows to full size. */
  var film = document.querySelector(".film-frame");
  if (film) {
    var video = film.querySelector("video"), toggle = film.querySelector(".film-toggle");
    var wanted = !still;                                               // the visitor's choice wins once they press
    video.removeAttribute("controls");
    toggle.hidden = false;
    var show = function () {
      var on = !video.paused;
      toggle.classList.toggle("playing", on);
      toggle.setAttribute("aria-label", on ? "Pause the film" : "Play the film");
    };
    video.addEventListener("play", show);
    video.addEventListener("pause", show);
    toggle.addEventListener("click", function () {
      wanted = video.paused;
      if (wanted) video.play(); else video.pause();
    });
    var seen = false;
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (es) {
        seen = es[0].isIntersecting;
        if (seen && wanted) { var pr = video.play(); if (pr && pr.catch) pr.catch(function () {}); }
        else if (!seen) video.pause();
      }, { threshold: 0.35 }).observe(video);
    }
    if (stage) every(function () {
      var t = out(arrive(film, 0.75, 0));
      film.style.transform = "perspective(1400px) rotateX(" + (1 - t) * 24 + "deg) scale(" + lerp(0.84, 1, t) + ")";
      film.style.opacity = String(lerp(0.25, 1, t));
    });
  }

  /* ---------- Closing: the room photo moves at its own depth ---------- */
  var closing = document.querySelector(".closing");
  var room = closing && closing.querySelector(".closing-photo img");
  if (stage && room) {
    every(function () {
      var r = closing.getBoundingClientRect(), vh = window.innerHeight;
      if (r.bottom < 0 || r.top > vh) return;
      room.style.transform = "translate3d(0," + ((r.top + r.height / 2 - vh / 2) * -0.2).toFixed(1) + "px,0) scale(1.18)";
    });
  }

  if (subs.length) requestAnimationFrame(loop);

  /* ---------- Reveals ---------- */
  var targets = all("[data-reveal]");
  if (still || !("IntersectionObserver" in window)) {
    targets.forEach(function (el) { el.classList.add("is-in"); });
  } else {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        e.target.classList.add("is-in");
        io.unobserve(e.target);
      });
    }, { rootMargin: "0px 0px -10% 0px" });
    targets.forEach(function (el) { io.observe(el); });
    // If something stops the observer, show everything rather than leave blanks.
    setTimeout(function () { targets.forEach(function (el) { if (el.getBoundingClientRect().top < window.innerHeight) el.classList.add("is-in"); }); }, 2000);
  }

  /* ---------- Top bar ---------- */
  var top = document.querySelector(".top");
  if (top && hero) {
    // Solid once the hero's film is under way, so nothing slides under a clear bar.
    var setBar = function () { top.classList.toggle("solid", hero.getBoundingClientRect().top < -window.innerHeight * 0.5); };
    window.addEventListener("scroll", setBar, { passive: true });
    setBar();
  }

  /* ---------- One plan at a time in the table, on phones ---------- */
  var pick = document.querySelector(".plan-pick");
  var table = document.querySelector(".compare");
  if (pick && table) {
    var buttons = all("button", pick);
    var showCol = function (col) {
      table.setAttribute("data-col", col);
      buttons.forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-col") === col ? "true" : "false"); });
    };
    buttons.forEach(function (b) { b.addEventListener("click", function () { showCol(b.getAttribute("data-col")); }); });
    pick.hidden = false;
    root.classList.add("js-plan-pick");
    showCol("3");
  }
})();
