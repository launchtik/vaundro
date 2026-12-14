/* Moving objects on the landing page. All decorative and hidden from screen readers;
   with "reduce motion" turned on, everything is drawn still.
   - #stage (hero): a sample interview that highlights and tags itself, then files the quote
   - #quotes: quote cards from the sample interviews that visitors can pick up and throw
   - #backdrop (behind the whole page): faint drafting tools that follow the scroll, and
     grid points that wake up around the pointer. Its strength is set in style.css (--backdrop). */
(function () {
  "use strict";
  var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function el(tag, cls, html) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html != null) e.innerHTML = html;
    return e;
  }
  function accent() {
    return getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#1a43d4";
  }

  /* ---------- Hero: a transcript that highlights and tags itself ----------
     Lines are from examples/sample-interviews/05-priya-nair-agency.docx.
     Pace: data-pace on #stage (1 = about three seconds per quote). */
  var LINES = [
    ["Priya Nair", "Project invoices are painful because <mark>we pull hours from our time tracker by hand</mark>.", "Integrations", "--c1"],
    ["Interviewer", "And pricing?"],
    ["Priya Nair", "We pay for twelve seats but only two of us ever touch invoices. <mark>Per-seat pricing punishes us for hiring.</mark>", "Pricing", "--c2"],
    ["Interviewer", "Anything you like?"],
    ["Priya Nair", "<mark>Late payment reminders.</mark> Our average days to pay dropped from forty to twenty-six.", "Reminders", "--c3"]
  ];
  function transcript(stage) {
    var box = el("div", "sheet");
    box.appendChild(el("div", "sheet-head", "<span>Priya Nair · agency operations</span><span>00:00:19</span>"));
    var marks = [];
    LINES.forEach(function (l) {
      var p = el("p", null, '<span class="spk">' + l[0] + "</span>" + l[1]);
      if (l[2]) {
        var st = el("span", "stamp", l[2]);
        st.style.setProperty("--t", "var(" + l[3] + ")");
        p.appendChild(st);
        var m = p.querySelector("mark");
        marks.push({ mark: m, stamp: st, tag: l[2], c: l[3], text: m.textContent });
      }
      box.appendChild(p);
    });
    stage.appendChild(box);
    var pile = el("div", "pile");
    stage.appendChild(pile);
    var count = el("p", "count", "Highlights <b>0</b>");
    stage.appendChild(count);
    stage.appendChild(el("p", "stage-cap", "Sample interview"));
    var n = 0, timers = [];
    // data-pace on #stage stretches (above 1) or shortens (below 1) every step
    function later(fn, ms) { timers.push(setTimeout(fn, ms * (parseFloat(stage.getAttribute("data-pace")) || 1))); }
    function file(m) {
      var card = el("div", "card", '<span class="stamp" style="--t:var(' + m.c + ')">' + m.tag + "</span>“" + m.text.replace(/\.$/, "") + "”");
      card.style.transform = still ? "none" : "translateY(-140px)";
      card.style.opacity = still ? "1" : "0";
      pile.appendChild(card);
      var cards = pile.children;
      for (var i = 0; i < cards.length; i++) {
        var depth = cards.length - 1 - i;
        cards[i].style.zIndex = String(i);
        if (cards[i] !== card || still) cards[i].style.transform = "translateY(" + (-depth * 12) + "px) scale(" + (1 - depth * .04) + ")";
      }
      if (!still) requestAnimationFrame(function () { requestAnimationFrame(function () { card.style.transform = "none"; card.style.opacity = "1"; }); });
      n += 1; count.innerHTML = "Highlights <b>" + n + "</b>";
    }
    if (still) {
      marks.forEach(function (m) { m.mark.classList.add("on"); m.stamp.classList.add("down"); file(m); });
      return;
    }
    function run(i) {
      if (i === marks.length) { // start over
        later(function () {
          marks.forEach(function (m) { m.mark.classList.remove("on"); m.stamp.classList.remove("down"); });
          pile.innerHTML = ""; n = 0; count.innerHTML = "Highlights <b>0</b>";
          later(function () { run(0); }, 900);
        }, 3200);
        return;
      }
      var m = marks[i];
      m.mark.style.transitionDuration = (.9 * (parseFloat(stage.getAttribute("data-pace")) || 1)) + "s";
      m.mark.classList.add("on");
      later(function () { m.stamp.classList.add("down"); }, 950);
      later(function () { file(m); }, 1500);
      later(function () { run(i + 1); }, 2900);
    }
    later(function () { run(0); }, 700);
  }

  /* ---------- Quote cards you can pick up and throw ----------
     Every quote is a line from examples/sample-interviews/. */
  var QUOTES = [
    ["Onboarding", "--c1", "The setup took me almost two weeks.", "Hana Kim, bakery"],
    ["Pricing", "--c2", "I pay the same per seat as an agency with fifty people.", "Marco Rossi, designer"],
    ["Bank sync", "--c3", "No warning at all. The client thinks everything is reconciled.", "Aisha Bello, accountant"],
    ["Mobile", "--c4", "The lads should send the invoice from the van when the job is done.", "Tom Becker, plumbing"],
    ["Onboarding", "--c1", "It asked me for tax settings I didn’t understand on the first screen.", "Lucas Silva, café"],
    ["Reminders", "--c3", "I’d love automatic reminders that sound polite.", "Hana Kim, bakery"]
  ];
  function quoteCards(stage) {
    var W = stage.clientWidth, H = stage.clientHeight, list = [], raf = 0, last = performance.now(), top = 1;
    QUOTES.forEach(function (q, i) {
      var c = el("div", "qcard", '<span class="stamp" style="--t:var(' + q[1] + ')">' + q[0] + "</span><q>" + q[2] + "</q><small>" + q[3] + "</small>");
      stage.appendChild(c);
      var w = c.offsetWidth, h = c.offsetHeight;
      var cols = W > 900 ? 3 : 2, col = i % cols, rowi = Math.floor(i / cols), rows = Math.ceil(QUOTES.length / cols);
      var o = {
        el: c, w: w, h: h,
        x: Math.max(0, Math.min(W - w, 16 + col * (W - w - 32) / (cols - 1) + (rowi % 2 ? 22 : -10))),
        y: Math.max(0, Math.min(H - h - 24, 14 + rowi * (H - h - 44) / Math.max(1, rows - 1))),
        r: (i % 2 ? 1 : -1) * (2 + (i % 3) * 2), vx: 0, vy: 0, vr: 0, held: false, ph: i * 1.3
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
    stage.appendChild(el("p", "stage-cap", "From the sample interviews · drag them around"));
    function draw(o) { o.el.style.transform = "translate(" + o.x + "px," + o.y + "px) rotate(" + o.r + "deg)"; }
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
          o.y += Math.sin(now / 1400 + o.ph) * .12 * dt; // a slow float, so they never sit dead still
        }
        draw(o);
      });
      raf = requestAnimationFrame(step);
    }
    list.forEach(draw);
    if (!still) {
      // only animate while the cards are on screen
      new IntersectionObserver(function (es) {
        cancelAnimationFrame(raf);
        if (es[0].isIntersecting) { last = performance.now(); raf = requestAnimationFrame(step); }
      }).observe(stage);
    }
  }

  /* ---------- Backdrop: faint drafting tools that follow the scroll ---------- */
  function rulerSvg(len) {
    var ticks = "", n = Math.floor((len - 16) / 10);
    for (var i = 0; i <= n; i++) {
      var x = 8 + i * 10, h = i % 5 === 0 ? 14 : 7;
      ticks += '<line x1="' + x + '" y1="2" x2="' + x + '" y2="' + (2 + h) + '"/>';
    }
    return '<svg class="tool" viewBox="0 0 ' + len + ' 36" width="' + len + '" height="36"><g fill="none" stroke="currentColor" stroke-width="1.2"><rect x=".5" y=".5" width="' + (len - 1) + '" height="35"/>' + ticks + "</g></svg>";
  }
  var TOOLS = [
    // edge: on phones and tablets the headline runs nearly edge to edge, so this ruler stands
    // upright at the right edge instead of lying across it (len = its width in px)
    { svg: rulerSvg(360), x: -.06, y: .12, r: -8, depth: .25, edge: 360 },
    { svg: '<svg class="tool" viewBox="0 0 200 200" width="200" height="200"><g fill="none" stroke="currentColor" stroke-width="1.3"><path d="M4 196V4L196 196Z"/><path d="M34 166V76L124 166Z"/><path d="M4 30h8M4 60h8M4 90h8M4 120h8M4 150h8"/></g></svg>', x: .86, y: .55, r: 14, depth: -.2 },
    { svg: '<svg class="tool" viewBox="0 0 220 240" width="220" height="240"><g fill="none" stroke="currentColor" stroke-width="1.3"><circle class="arc" cx="60" cy="200" r="96" stroke-dasharray="604" stroke-dashoffset="604" stroke-width="1"/><circle cx="60" cy="40" r="9"/><path d="M60 31v-18M54 13h12"/><path d="M56 48L60 200L64 48"/><path d="M64 46L150 192M57 46L144 195"/><path d="M147 193l9 14"/></g></svg>', x: -.04, y: 1.15, r: -6, depth: .3 },
    { svg: '<svg class="tool" viewBox="0 0 140 76" width="140" height="76"><g fill="none" stroke="currentColor" stroke-width="1.2"><path d="M2 74a68 68 0 0 1 136 0Z"/><path d="M40 74a30 30 0 0 1 60 0"/><path d="M70 74V12M70 74L22 26M70 74L118 26"/></g></svg>', x: .9, y: 1.6, r: 8, depth: .4 },
    { svg: rulerSvg(280), x: .84, y: 2.35, r: 76, depth: -.15 },
    { svg: '<svg class="tool" viewBox="0 0 200 200" width="170" height="170"><g fill="none" stroke="currentColor" stroke-width="1.3"><path d="M4 196V4L196 196Z"/><path d="M34 166V76L124 166Z"/></g></svg>', x: -.03, y: 2.9, r: -18, depth: .2 }
  ];
  function tools(layer) {
    var items = TOOLS.map(function (t) {
      var svg = el("div", null, t.svg).firstChild;
      layer.appendChild(svg);
      return { svg: svg, t: t };
    });
    var arc = layer.querySelector(".arc"), t0 = performance.now();
    function place(now) {
      var W = window.innerWidth, H = window.innerHeight, sy = window.scrollY, t = (now - t0) / 1000;
      var narrow = W < 700;
      items.forEach(function (it, i) {
        var p = it.t, s = still ? 0 : Math.sin(t * .3 + i * 1.7);
        var x = p.x * W + (narrow && p.x > .5 ? 60 : 0) + 6 * s, r = p.r;
        // only the ticked half shows: its centre sits just past the right edge, inside the page margin
        if (p.edge && W < 1000) { x = W + 8 - p.edge / 2 + 2 * s; r = -89; }
        // y is in screen heights down the page; each tool scrolls at its own speed
        var y = p.y * H - sy * (1 - p.depth) + 8 * s;
        it.svg.style.transform = "translate(" + x + "px," + y + "px) rotate(" + (r + 2 * s) + "deg)";
      });
      if (arc) arc.setAttribute("stroke-dashoffset", String(604 * (1 - (still ? .7 : (Math.sin(t * .35 - 1.5) + 1) / 2))));
      if (!still) requestAnimationFrame(place);
    }
    requestAnimationFrame(place);
    if (still) {
      window.addEventListener("scroll", function () { requestAnimationFrame(place); }, { passive: true });
      window.addEventListener("resize", function () { requestAnimationFrame(place); });
    }
  }

  /* ---------- Backdrop: grid points that wake up around the pointer ---------- */
  function nodes(layer) {
    if (still) return; // nothing to show without motion: the page's own grid stays
    var cv = el("canvas"), ctx = cv.getContext("2d");
    layer.appendChild(cv);
    var G = 32, W = 0, H = 0, dpr = 1, px = -999, py = -999, moved = -1e9, heat = new Map(), col = accent(), frame = 0;
    function size() {
      dpr = window.devicePixelRatio || 1; W = window.innerWidth; H = window.innerHeight;
      cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    function draw(now) {
      if (++frame % 30 === 0) col = accent();
      var idle = now - moved > 2500;
      // with no pointer (phones, or a still mouse) a point wanders slowly across the screen
      var p = idle ? [W * (.5 + .42 * Math.sin(now / 7300)), H * (.5 + .38 * Math.sin(now / 5100 + 1))] : [px, py];
      ctx.clearRect(0, 0, W, H);
      ctx.fillStyle = col; ctx.strokeStyle = col; ctx.lineWidth = 1;
      // the page's background grid is anchored to the top of the page, so shift by the scroll
      var ox = -(window.scrollX % G), oy = -(window.scrollY % G), R = idle ? 90 : 130;
      var gx0 = Math.floor(window.scrollX / G), gy0 = Math.floor(window.scrollY / G);
      var next = new Map();
      for (var j = 0, y = oy; y < H + G; y += G, j++) {
        for (var i = 0, x = ox; x < W + G; x += G, i++) {
          var key = (gx0 + i) * 100000 + (gy0 + j);
          var target = Math.max(0, 1 - Math.hypot(x - p[0], y - p[1]) / R);
          var h = Math.max(target, (heat.get(key) || 0) * .96); // leave a fading trail
          if (h < .02) continue;
          next.set(key, h);
          var s = 2 + h * 6;
          ctx.globalAlpha = h;
          ctx.fillRect(x - s / 2, y - s / 2, s, s);
          if (target > .55) { ctx.globalAlpha = target * .5; ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(p[0], p[1]); ctx.stroke(); }
        }
      }
      heat = next;
      ctx.globalAlpha = 1;
      requestAnimationFrame(draw);
    }
    window.addEventListener("pointermove", function (e) {
      if (e.pointerType === "mouse") { px = e.clientX; py = e.clientY; moved = performance.now(); }
    }, { passive: true });
    window.addEventListener("resize", size);
    size();
    requestAnimationFrame(draw);
  }

  var stage = document.getElementById("stage");
  var quotes = document.getElementById("quotes");
  var backdrop = document.getElementById("backdrop");
  if (backdrop) { nodes(backdrop); tools(backdrop); }
  if (stage) transcript(stage);
  if (quotes) quoteCards(quotes);
})();
