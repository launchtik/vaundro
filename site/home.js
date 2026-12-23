/* Home page scroll stages. One requestAnimationFrame loop; each stage reads its own progress and
   writes styles straight onto its elements. Without JavaScript, or with "reduce motion" on,
   <html> never gets .js-stage: every section lies flat and nothing moves by itself.
   - #hero: a pinned film. The pen draws its stroke, the camera moves in on it and the headline's
     words drift apart
   - [data-story]: "What Vaundro does". Each step's cards wipe in and land as it is read, the step
     cards are dealt in from the right, and a route inks itself down beside them with a rider
   - [data-chapters]: the route carries on as one thread through the next three sections; in each,
     a recording goes into your server, the import formats line up, and the assistant's answer writes itself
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
  var wideChapters = window.matchMedia("(min-width: 861px)");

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

  /* ---------- What Vaundro does: card sets, dealt step cards and the route ---------- */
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
        var w = smooth(range(f, i - 0.8, i - 0.3));
        screens[i].style.clipPath = "inset(" + ((1 - w) * 100).toFixed(2) + "% 0 0 0 round 12px)";
      }
      for (var j = 0; j < screens.length - 1; j++) {
        var gone = smooth(range(f, j + 0.2, j + 0.7));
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
      var on = Math.max(0, Math.min(n - 1, Math.floor(f + 0.6)));    // switches as the next set wipes in
      if (on !== current) {
        current = on;
        each(steps, function (s, x) { s.classList.toggle("on", x === on); });
        each(screens, function (s, x) { s.classList.toggle("on", x === on); });
      }
    });
  }

  /* ---------- Ownership, moving in, assistants: three sections on one thread ---------- */
  var chapterBox = document.querySelector("[data-chapters]");
  if (stage && chapterBox) {
    var chapters = all(".chapter", chapterBox);

    // own: the recording goes into the server and is gone; what stays fills in.
    var ownArt = chapterBox.querySelector(".own-art"), rec = ownArt.querySelector(".rec"), rows = all(".rows li", ownArt);
    every(function () {
      var p = arrive(ownArt, 0.6), a = out(range(p, 0.15, 0.6));
      rec.style.transform = "translate3d(" + (wideChapters.matches ? a * 140 : 0) + "px,0,0) scale(" + (1 - a * 0.5) + ")";
      rec.style.opacity = String(1 - range(p, 0.45, 0.65));
      each(rows, function (r, k) {
        var t = out(range(p, 0.45 + k * 0.1, 0.7 + k * 0.1));
        r.style.opacity = String(t);
        r.style.transform = "translate3d(" + (1 - t) * 20 + "px,0,0)";
      });
    });

    // move: the formats drift in from scattered places and line up.
    var moveArt = chapterBox.querySelector(".move-art"), chips = all(".flow-chips li", moveArt);
    var scatter = chips.map(function (c, k) { return [Math.sin(k * 2.1) * 220 - 120, Math.cos(k * 1.7) * 160, Math.sin(k * 3.3) * 25]; });
    every(function () {
      var p = arrive(moveArt, 0.5), wide = wideChapters.matches;
      each(chips, function (c, k) {
        var t = out(range(p, 0.1 + k * 0.03, 0.55 + k * 0.03)), d = scatter[k], m = wide ? 1 - t : (1 - t) * 0.3;
        c.style.transform = "translate3d(" + d[0] * m + "px," + d[1] * m + "px,0) rotate(" + d[2] * m + "deg)";
        c.style.opacity = String(0.15 + t * 0.85);
      });
    });

    // ask: the tool call shows, then the answer writes itself, then its sources.
    var chat = chapterBox.querySelector(".chat"), answer = chat.querySelector(".msg.bot p:not(.who)");
    var call = chat.querySelector(".tool-call"), refs = chat.querySelector(".refs"), reply = answer.textContent, shown = -1;
    answer.textContent = "";                                           // screen readers get it whole, at once
    var whole = document.createElement("span"), typed = document.createElement("span");
    whole.className = "sr"; whole.textContent = reply; typed.setAttribute("aria-hidden", "true");
    answer.appendChild(whole); answer.appendChild(typed);
    every(function () {
      var p = arrive(chat, 0.8);
      call.style.opacity = String(range(p, 0.2, 0.3));
      var n = Math.round(reply.length * range(p, 0.3, 0.8));
      if (n !== shown) { shown = n; typed.textContent = reply.slice(0, n); }
      refs.style.opacity = String(range(p, 0.8, 0.9));
    });

    // The thread: from the end of the route above, swinging between the three, drawn to the reading line.
    var NS = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "thread-svg"); svg.setAttribute("aria-hidden", "true");
    var base = document.createElementNS(NS, "path"), thread = document.createElementNS(NS, "path"), tip = document.createElementNS(NS, "circle");
    base.setAttribute("class", "base"); thread.setAttribute("class", "ink"); tip.setAttribute("class", "tip"); tip.setAttribute("r", "4");
    svg.appendChild(base); svg.appendChild(thread);
    var knots = chapters.map(function () { var c = document.createElementNS(NS, "circle"); c.setAttribute("class", "knot"); c.setAttribute("r", "7"); svg.appendChild(c); return c; });
    svg.appendChild(tip);
    chapterBox.insertBefore(svg, chapterBox.firstChild);
    var threadLen = 1, knotAt = [];
    var measureThread = function () {
      if (!wideChapters.matches) return;
      var b = chapterBox.getBoundingClientRect();
      svg.setAttribute("viewBox", "0 0 " + b.width + " " + b.height);
      knotAt = chapters.map(function (c) {                             // the gap between words and picture, level with the heading
        var t = c.querySelector(".ch-text").getBoundingClientRect(), a = c.querySelector(".ch-art").getBoundingClientRect();
        return [(Math.min(t.right, a.right) + Math.max(t.left, a.left)) / 2 - b.left, t.top + 6 - b.top];
      });
      var routeEnd = document.querySelector("[data-story] .rail"), rr = routeEnd && routeEnd.getBoundingClientRect();
      var s0 = rr && rr.height ? [rr.left + 1 - b.left, rr.bottom - b.top] : [knotAt[0][0], knotAt[0][1] - window.innerHeight * 0.5];
      var h0 = knotAt[0][1] - s0[1];
      var d = "M" + s0[0] + " " + s0[1] + " C" + s0[0] + " " + (s0[1] + h0 * 0.5) + " " + knotAt[0][0] + " " + (knotAt[0][1] - h0 * 0.5) + " " + knotAt[0][0] + " " + knotAt[0][1];
      for (var i = 1; i < knotAt.length; i++) {
        var p0 = knotAt[i - 1], p1 = knotAt[i], h = p1[1] - p0[1], swing = (i % 2 ? 1 : -1) * Math.min(260, b.width * 0.2);
        d += " C" + (p0[0] + swing) + " " + (p0[1] + h * 0.45) + " " + (p1[0] - swing) + " " + (p1[1] - h * 0.45) + " " + p1[0] + " " + p1[1];
      }
      d += " L" + knotAt[knotAt.length - 1][0] + " " + (b.height - 40);
      base.setAttribute("d", d); thread.setAttribute("d", d);
      threadLen = thread.getTotalLength();
      thread.style.strokeDasharray = threadLen + " " + threadLen;
      each(knots, function (k, i) { k.setAttribute("cx", knotAt[i][0]); k.setAttribute("cy", knotAt[i][1]); });
    };
    measureThread();
    window.addEventListener("resize", measureThread);
    window.addEventListener("load", measureThread);
    every(function () {
      if (!wideChapters.matches || !knotAt.length) return;
      var b = chapterBox.getBoundingClientRect(), vh = window.innerHeight;
      if (b.bottom < -vh || b.top > vh * 2) return;
      var target = vh * 0.55 - b.top, lo = 0, hi = threadLen;
      for (var i = 0; i < 18; i++) { var mid = (lo + hi) / 2; if (thread.getPointAtLength(mid).y < target) lo = mid; else hi = mid; }
      thread.style.strokeDashoffset = String(threadLen - lo);
      var pt = thread.getPointAtLength(lo);
      tip.setAttribute("cx", pt.x); tip.setAttribute("cy", pt.y);
      each(knots, function (k, i) { k.classList.toggle("on", target >= knotAt[i][1]); });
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
      var p = smooth(range(vh - r.top, 0, vh * 0.4));
      each(planCards, function (c, i) {
        var o = spot[i]; if (!o) return;
        c.style.transform = "translate3d(" + o.dx * (1 - p) + "px," + o.dy * (1 - p) + "px,0) rotate(" + PTILT[i % 4] * (1 - p) + "deg) scale(" + lerp(0.92, 1, p) + ")";
        c.style.zIndex = String(10 - i);
      });
      var st = out(range(vh - r.top, vh * 0.35, vh * 0.6)) * 100;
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
      toggle.setAttribute("aria-label", on ? toggle.dataset.tPause : toggle.dataset.tPlay);  // words in the page, so /ko/ has them in Korean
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
