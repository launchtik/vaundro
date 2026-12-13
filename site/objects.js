/* Moving objects for the landing page hero. The stage's data-objects picks one set:
   tools (drafting tools), sheet (live transcript), cards (quote cards to throw), nodes (grid nodes).
   Everything is decorative; with "reduce motion" on, each set is drawn still. */
(function () {
  "use strict";
  var stage = document.getElementById("stage");
  if (!stage) return;
  var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var stop = null; // cleanup for the running set

  function el(tag, cls, html) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html != null) e.innerHTML = html;
    return e;
  }
  function cap(text) { stage.appendChild(el("p", "stage-cap", text)); }

  /* ---------- A: drafting tools that drift and follow the scroll ---------- */
  function tools() {
    var ticks = "";
    for (var i = 0; i <= 30; i++) {
      var x = 8 + i * 10, h = i % 5 === 0 ? 14 : 7;
      ticks += '<line x1="' + x + '" y1="2" x2="' + x + '" y2="' + (2 + h) + '"/>';
      if (i % 5 === 0) ticks += '<text x="' + (x + 2) + '" y="28" font-size="8" fill="currentColor" stroke="none" font-family="IBM Plex Mono, monospace">' + i / 5 + "</text>";
    }
    var parts = [
      { // ruler
        svg: '<svg class="tool" viewBox="0 0 316 36" width="316" height="36"><g fill="none" stroke="currentColor" stroke-width="1.2"><rect x=".5" y=".5" width="315" height="35" style="fill:var(--card)"/>' + ticks + "</g></svg>",
        x: .08, y: .12, r: -8, depth: .35, drift: [0, 10, 2]
      },
      { // set square
        svg: '<svg class="tool" viewBox="0 0 200 200" width="200" height="200"><g fill="none" stroke="currentColor" stroke-width="1.3"><path d="M4 196V4L196 196Z" style="fill:color-mix(in srgb, var(--accent) 6%, var(--card))"/><path d="M34 166V76L124 166Z"/><path d="M4 30h8M4 60h8M4 90h8M4 120h8M4 150h8"/></g></svg>',
        x: .55, y: .38, r: 12, depth: -.25, drift: [8, -6, -3]
      },
      { // compass drawing a circle
        svg: '<svg class="tool" viewBox="0 0 220 240" width="220" height="240"><g fill="none" stroke="currentColor" stroke-width="1.3">' +
          '<circle class="arc" cx="60" cy="200" r="96" stroke-dasharray="604" stroke-dashoffset="604" stroke-width="1" opacity=".55"/>' +
          '<g class="arm"><circle cx="60" cy="40" r="9" style="fill:var(--card)"/><path d="M60 31v-18M54 13h12"/><path d="M56 48L60 200L64 48"/>' +
          '<path d="M64 46L150 192M57 46L144 195" /><path d="M147 193l9 14"/></g></g></svg>',
        x: .1, y: .4, r: 0, depth: .15, drift: [-6, 8, 2]
      },
      { // small protractor
        svg: '<svg class="tool" viewBox="0 0 140 76" width="140" height="76"><g fill="none" stroke="currentColor" stroke-width="1.2"><path d="M2 74a68 68 0 0 1 136 0Z" style="fill:var(--card)"/><path d="M40 74a30 30 0 0 1 60 0"/><path d="M70 74V12M70 74L22 26M70 74L118 26"/></g></svg>',
        x: .62, y: .06, r: 6, depth: .5, drift: [5, 6, -4]
      }
    ];
    var nodes = parts.map(function (p) {
      var wrap = el("div", null, p.svg);
      var svg = wrap.firstChild;
      stage.appendChild(svg);
      return { svg: svg, p: p };
    });
    var arc = stage.querySelector(".arc");
    var t0 = performance.now(), raf = 0, mx = 0, my = 0;
    function place(now) {
      var W = stage.clientWidth, H = stage.clientHeight;
      var rect = stage.getBoundingClientRect();
      var scroll = (window.innerHeight / 2 - (rect.top + rect.height / 2));
      var t = (now - t0) / 1000;
      nodes.forEach(function (n, i) {
        var p = n.p, d = p.drift;
        var s = still ? 0 : Math.sin(t * .35 + i * 1.7);
        var x = p.x * W + d[0] * s + mx * p.depth * 18;
        var y = p.y * H + d[1] * s - (still ? 0 : scroll * p.depth * .6) + my * p.depth * 18;
        n.svg.style.transform = "translate(" + x + "px," + y + "px) rotate(" + (p.r + d[2] * s) + "deg)";
      });
      if (arc) {
        var k = still ? .7 : (Math.sin(t * .4 - 1.5) + 1) / 2; // the compass draws, then erases
        arc.setAttribute("stroke-dashoffset", String(604 * (1 - k)));
      }
      if (!still) raf = requestAnimationFrame(place);
    }
    function move(e) {
      var r = stage.getBoundingClientRect();
      mx = (e.clientX - r.left) / r.width - .5; my = (e.clientY - r.top) / r.height - .5;
    }
    window.addEventListener("pointermove", move);
    raf = requestAnimationFrame(place);
    if (still) window.addEventListener("resize", function () { requestAnimationFrame(place); });
    return function () { cancelAnimationFrame(raf); window.removeEventListener("pointermove", move); };
  }

  /* ---------- B: a transcript that highlights and tags itself ---------- */
  var LINES = [
    ["Interviewer", "How do you share what customers said with your team?"],
    ["Priya", "I paste quotes into Slack and <mark>nobody finds them a week later</mark>.", "Findability", "--c1"],
    ["Priya", "On pricing, <mark>I'd pay more if it worked with our notes</mark>.", "Pricing", "--c2"],
    ["Priya", "And <mark>exporting is a nightmare</mark>. We lost a year of notes once.", "Export", "--c3"]
  ];
  function sheet() {
    var box = el("div", "sheet");
    box.appendChild(el("div", "sheet-head", "<span>Interview · Priya N., agency owner</span><span>00:14:02</span>"));
    var marks = [];
    LINES.forEach(function (l) {
      var p = el("p", null, '<span class="spk">' + l[0] + "</span>" + l[1]);
      if (l[2]) {
        var st = el("span", "stamp", l[2]);
        st.style.setProperty("--t", "var(" + l[3] + ")");
        p.appendChild(st);
        marks.push({ mark: p.querySelector("mark"), stamp: st, tag: l[2], c: l[3], text: p.querySelector("mark").textContent });
      }
      box.appendChild(p);
    });
    stage.appendChild(box);
    var pile = el("div", "pile");
    stage.appendChild(pile);
    var count = el("p", "count", "Highlights <b>0</b>");
    stage.appendChild(count);
    cap("Sample interview");
    var n = 0, timers = [];
    function later(fn, ms) { timers.push(setTimeout(fn, ms)); }
    function file(m) {
      var card = el("div", "card", '<span class="stamp" style="--t:var(' + m.c + ')">' + m.tag + "</span>“" + m.text + "”");
      card.style.transform = still ? "none" : "translateY(-140px)";
      card.style.opacity = still ? "1" : "0";
      pile.appendChild(card);
      var cards = pile.children;
      for (var i = 0; i < cards.length; i++) {
        var depth = cards.length - 1 - i;
        cards[i].style.zIndex = String(i);
        if (cards[i] !== card || still) cards[i].style.transform = "translateY(" + (-depth * 12) + "px) scale(" + (1 - depth * .04) + ")";
        if (depth > 2) cards[i].style.opacity = "0";
      }
      if (!still) requestAnimationFrame(function () { requestAnimationFrame(function () { card.style.transform = "none"; card.style.opacity = "1"; }); });
      n += 1; count.innerHTML = "Highlights <b>" + n + "</b>";
    }
    if (still) {
      marks.forEach(function (m) { m.mark.classList.add("on"); m.stamp.classList.add("down"); file(m); });
      return function () {};
    }
    function run(i) {
      if (i === marks.length) { // start over
        later(function () {
          marks.forEach(function (m) { m.mark.classList.remove("on"); m.stamp.classList.remove("down"); });
          pile.innerHTML = ""; n = 0; count.innerHTML = "Highlights <b>0</b>";
          later(function () { run(0); }, 900);
        }, 2600);
        return;
      }
      var m = marks[i];
      m.mark.classList.add("on");
      later(function () { m.stamp.classList.add("down"); }, 950);
      later(function () { file(m); }, 1500);
      later(function () { run(i + 1); }, 2700);
    }
    later(function () { run(0); }, 700);
    return function () { timers.forEach(clearTimeout); };
  }

  /* ---------- C: quote cards you can pick up and throw ---------- */
  var QUOTES = [
    ["Onboarding", "--c1", "I gave up on setup after the second screen.", "Hana, bakery owner"],
    ["Pricing", "--c2", "Per seat pricing punishes us for growing.", "Marco, designer"],
    ["Export", "--c3", "I need to know I can take my data and leave.", "Aisha, accountant"],
    ["Search", "--c4", "Finding that one quote takes me an hour.", "Tom, plumbing firm"],
    ["Pricing", "--c2", "Annual billing would make this an easy yes.", "Lucas, café"],
    ["Onboarding", "--c1", "Show me an example project first.", "Priya, agency"]
  ];
  function cards() {
    var W = stage.clientWidth, H = stage.clientHeight, list = [], raf = 0, last = performance.now(), top = 1;
    QUOTES.forEach(function (q, i) {
      var c = el("div", "qcard", '<span class="stamp" style="--t:var(' + q[1] + ')">' + q[0] + "</span><q>" + q[2] + "</q><small>" + q[3] + "</small>");
      stage.appendChild(c);
      var w = c.offsetWidth, h = c.offsetHeight;
      var cols = W > 520 ? 3 : 2, col = i % cols, rowi = Math.floor(i / cols);
      var o = {
        el: c, w: w, h: h,
        x: Math.min(W - w - 8, 14 + col * (W - w - 28) / (cols - 1) + (rowi % 2 ? 18 : -6)),
        y: Math.min(H - h - 26, 18 + rowi * (H - h - 50) / Math.max(1, Math.ceil(QUOTES.length / cols) - 1)),
        r: (i % 2 ? 1 : -1) * (2 + i % 3 * 2), vx: 0, vy: 0, vr: 0, held: false, ph: i * 1.3
      };
      list.push(o);
      c.addEventListener("pointerdown", function (e) {
        e.preventDefault(); c.setPointerCapture(e.pointerId);
        o.held = true; o.vx = o.vy = 0; o.gx = e.clientX - o.x; o.gy = e.clientY - o.y; o.lx = e.clientX; o.ly = e.clientY; o.lt = performance.now();
        c.classList.add("held"); c.style.zIndex = String(++top);
      });
      c.addEventListener("pointermove", function (e) {
        if (!o.held) return;
        var now = performance.now(), dt = Math.max(8, now - o.lt);
        o.vx = (e.clientX - o.lx) / dt * 16; o.vy = (e.clientY - o.ly) / dt * 16;
        o.lx = e.clientX; o.ly = e.clientY; o.lt = now;
        o.x = e.clientX - o.gx; o.y = e.clientY - o.gy; o.vr = o.vx * .4;
        if (still) draw(o);
      });
      function drop() { o.held = false; c.classList.remove("held"); if (still) { o.vx = o.vy = 0; } }
      c.addEventListener("pointerup", drop);
      c.addEventListener("pointercancel", drop);
    });
    cap("Sample quotes · drag them around");
    function draw(o) {
      o.el.style.transform = "translate(" + o.x + "px," + o.y + "px) rotate(" + o.r + "deg)";
    }
    function step(now) {
      var dt = Math.min(2, (now - last) / 16); last = now;
      W = stage.clientWidth; H = stage.clientHeight;
      list.forEach(function (o) {
        if (!o.held) {
          o.x += o.vx * dt; o.y += o.vy * dt; o.r += o.vr * dt * .1;
          o.vx *= Math.pow(.92, dt); o.vy *= Math.pow(.92, dt); o.vr *= Math.pow(.9, dt);
          if (o.x < 0) { o.x = 0; o.vx = Math.abs(o.vx) * .5; }
          if (o.x > W - o.w) { o.x = W - o.w; o.vx = -Math.abs(o.vx) * .5; }
          if (o.y < 0) { o.y = 0; o.vy = Math.abs(o.vy) * .5; }
          if (o.y > H - o.h) { o.y = H - o.h; o.vy = -Math.abs(o.vy) * .5; }
          o.r = Math.max(-14, Math.min(14, o.r));
          // a slow idle float, so the cards never sit dead still
          o.y += Math.sin(now / 1400 + o.ph) * .12 * dt;
        }
        draw(o);
      });
      raf = requestAnimationFrame(step);
    }
    list.forEach(draw);
    if (!still) raf = requestAnimationFrame(step);
    return function () { cancelAnimationFrame(raf); };
  }

  /* ---------- D: grid nodes that wake up around the pointer and trace the V ---------- */
  function nodes() {
    var cv = el("canvas"), ctx = cv.getContext("2d");
    stage.appendChild(cv);
    var G = 32, W = 0, H = 0, ox = 0, oy = 0, dpr = 1, raf = 0, px = -999, py = -999, lastMove = -1e9, heat = {};
    function color() { return getComputedStyle(stage).getPropertyValue("--accent").trim() || "#1a43d4"; }
    function size() {
      var r = stage.getBoundingClientRect();
      dpr = window.devicePixelRatio || 1; W = r.width; H = r.height;
      cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      // line the nodes up with the page's own background grid
      ox = (G - ((r.left + window.scrollX) % G)) % G; oy = (G - ((r.top + window.scrollY) % G)) % G;
    }
    // the V notch of the logo, in grid cells, traced when nobody is pointing
    function vPath(t) {
      var cx = W / 2, cy = H / 2, s = Math.min(W, H) / 2.6;
      var pts = [[-1, -1], [-.38, -1], [0, .16], [.38, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]];
      var seg = pts.length - 1, k = (t % 1) * seg, i = Math.floor(k), f = k - i;
      var a = pts[i], b = pts[i + 1];
      return [cx + (a[0] + (b[0] - a[0]) * f) * s, cy + (a[1] + (b[1] - a[1]) * f) * s];
    }
    function frame(now) {
      var col = color(), auto = still || now - lastMove > 1800;
      var p = auto ? vPath(now / 9000) : [px, py];
      ctx.clearRect(0, 0, W, H);
      var R = 120, hot = [];
      for (var y = oy; y < H; y += G) {
        for (var x = ox; x < W; x += G) {
          var key = x + "," + y, d = Math.hypot(x - p[0], y - p[1]);
          var target = Math.max(0, 1 - d / R);
          var h = heat[key] || 0;
          h = Math.max(target, h * (auto ? .985 : .95)); // leave a fading trail
          if (still) h = target;
          heat[key] = h;
          var s = 2 + h * 7;
          ctx.globalAlpha = .18 + h * .82;
          ctx.fillStyle = col;
          if (h > .02) ctx.fillRect(x - s / 2, y - s / 2, s, s);
          else { ctx.globalAlpha = .22; ctx.fillRect(x - 1, y - 1, 2, 2); }
          if (target > .45) hot.push([x, y, target]);
        }
      }
      ctx.strokeStyle = col; ctx.lineWidth = 1;
      hot.forEach(function (n) {
        ctx.globalAlpha = n[2] * .7;
        ctx.beginPath(); ctx.moveTo(n[0], n[1]); ctx.lineTo(p[0], p[1]); ctx.stroke();
      });
      ctx.globalAlpha = 1;
      ctx.strokeRect(p[0] - 6, p[1] - 6, 12, 12);
      ctx.fillStyle = col; ctx.font = "11px 'IBM Plex Mono', monospace";
      ctx.fillText(Math.round(p[0]) + ", " + Math.round(p[1]), p[0] + 12, p[1] - 10);
      if (!still) raf = requestAnimationFrame(frame);
    }
    function move(e) {
      var r = stage.getBoundingClientRect();
      px = e.clientX - r.left; py = e.clientY - r.top; lastMove = performance.now();
      if (still) requestAnimationFrame(frame);
    }
    var ro = new ResizeObserver(function () { size(); if (still) requestAnimationFrame(frame); });
    ro.observe(stage);
    size();
    stage.addEventListener("pointermove", move);
    raf = requestAnimationFrame(frame);
    return function () { cancelAnimationFrame(raf); ro.disconnect(); stage.removeEventListener("pointermove", move); };
  }

  var SETS = { tools: tools, sheet: sheet, cards: cards, nodes: nodes };
  function start(name) {
    if (stop) stop();
    stage.innerHTML = "";
    stage.setAttribute("data-objects", name);
    stop = (SETS[name] || tools)();
  }
  window.VaundroObjects = { start: start };
  start(stage.getAttribute("data-objects") || "tools");
})();
