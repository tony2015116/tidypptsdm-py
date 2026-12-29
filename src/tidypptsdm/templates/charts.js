/* The four charts of a station page, drawn as SVG from the numbers in the page (see
   _charts.py for the data). Drawn when they come into view, and all of them before printing. */
(function () {
  var PIGS = ["#A6CEE3", "#1F78B4", "#B2DF8A", "#33A02C", "#FB9A99", "#E31A1C", "#FDBF6F", "#FF7F00",
    "#CAB2D6", "#6A3D9A", "#B15928", "#8DD3C7", "#1B9E77", "#D95F02", "#7570B3", "#E7298A", "#66A61E",
    "#E6AB02", "#A6761D", "#666666"];
  var TREND = [["n_pigs", "猪数", "", "#0072B2"], ["n_visits", "访问次数", "", "#D55E00"],
    ["pct_unidentified", "未识别", "%", "#009E73"], ["occupation_h", "占用", "小时", "#CC79A7"],
    ["feed_kg", "采食", "kg", "#E69F00"], ["feed_per_pig_kg", "头均采食", "kg", "#56B4E9"],
    ["weight_kg", "体重", "kg", "#1B2A4A"]];
  var HOURS = [["n_visits", "访问次数", "", "#0072B2"], ["occupation_min", "占用", "分钟", "#D55E00"],
    ["feed_kg", "采食", "kg", "#009E73"]];
  var NAMES = { trend: "趋势", intake: "采食", weight: "体重", hours: "分小时" };
  var MARKS = { no_visit: " [未访问]", low_feed: " [低采食]" };
  function mark(p) { return p.now ? " [现在 " + p.now + "]" : MARKS[p.status] || ""; }
  var LEFT = 72, TOP = 58, DATES = 46;           // px around the panels
  var FONT = '"Microsoft YaHei","PingFang SC","Noto Sans CJK SC","WenQuanYi Zen Hei",system-ui,sans-serif';

  function esc(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  // an SVG element; `inside` is markup, so texts go through esc() first
  function el(name, attrs, inside) {
    var s = "<" + name;
    for (var k in attrs) s += " " + k + '="' + esc(attrs[k]) + '"';
    return s + ">" + (inside || "") + "</" + name + ">";
  }
  function text(x, y, s, attrs) {
    var a = { x: x, y: y };
    for (var k in attrs) a[k] = attrs[k];
    return el("text", a, esc(s));
  }
  function tip(s) { return el("title", {}, esc(s)); }
  function known(v) { return v !== null; }
  function low(a) { return a.reduce(function (m, v) { return Math.min(m, v); }, Infinity); }
  function high(a) { return a.reduce(function (m, v) { return Math.max(m, v); }, -Infinity); }

  // 1, 2 or 5 times a power of ten, for at most `n` steps over `range`
  function tickStep(range, n, whole) {
    var p = Math.pow(10, Math.floor(Math.log(range / n) / Math.LN10));
    var step = [1, 2, 5, 10].map(function (k) { return k * p; })
      .filter(function (s) { return range / s <= n + 1e-9; })[0];
    return whole ? Math.max(1, Math.round(step)) : step;
  }

  // One panel: grid, tick labels, frame and axis title. Returns the scale of its y axis.
  function panel(out, x, y, w, h, lo, hi, label, unit, opts) {
    opts = opts || {};
    var step = tickStep(hi - lo, opts.ticks || 5, opts.whole);
    var Y = function (v) { return y + h - (v - lo) / (hi - lo) * h; };
    out.push(el("rect", { x: x, y: y, width: w, height: h, fill: "#fff" }));
    if (opts.behind) opts.behind();
    for (var i = Math.ceil(lo / step - 1e-9); i * step <= hi + 1e-9 * step; i++) {
      var v = +(i * step).toPrecision(12);
      out.push(el("line", { x1: x, x2: x + w, y1: Y(v), y2: Y(v), stroke: "#EBEBEB" }));
      out.push(text(x - 6, Y(v) + 4, v, { "text-anchor": "end" }));
    }
    (opts.gridX || []).forEach(function (g) {
      out.push(el("line", { x1: g, x2: g, y1: y, y2: y + h, stroke: "#EBEBEB" }));
    });
    var mid = "translate(" + (x - (unit ? 58 : 48)) + "," + (y + h / 2) + ") rotate(-90)";
    out.push(el("text", { transform: mid, "text-anchor": "middle", fill: "#333" },
      unit ? esc(label) + el("tspan", { x: 0, dy: 14 }, "(" + esc(unit) + ")") : esc(label)));
    out.push(el("rect", { x: x, y: y, width: w, height: h, fill: "none", stroke: "#333", "stroke-width": 0.8 }));
    return Y;
  }
  function dates(out, days, X, y) {
    days.forEach(function (d, i) {
      out.push(el("text", { transform: "translate(" + (X(i) + 4) + "," + (y + 8) + ") rotate(-90)",
        "text-anchor": "end" }, esc(d)));
    });
  }
  function plotWidth(days) { return Math.max(560, 30 * days.length + 120); }
  function svg(w, h, title, sub, out) {
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + w + " " + h + '" width="' + w + '" height="' + h
      + '" font-family="' + esc(FONT) + '" font-size="12" fill="#4D4D4D">'
      + el("rect", { width: w, height: h, fill: "#fff" })
      + text(10, 24, title, { "font-size": 17, "font-weight": 600, fill: "#000" })
      + (sub ? text(10, 44, sub, { "font-size": 13, fill: "#667085" }) : "") + out.join("") + "</svg>";
  }
  function nothing(title, why) {
    return svg(680, 180, title, "", [text(340, 105, why, { "text-anchor": "middle", "font-size": 14, fill: "#667085" })]);
  }

  // colours of n pigs: the palette, or a ramp through it when there are more pigs than colours
  function pigColours(n) {
    if (n <= PIGS.length) return PIGS.slice(0, n);
    function rgb(c) { return [1, 3, 5].map(function (i) { return parseInt(c.substr(i, 2), 16); }); }
    var out = [];
    for (var i = 0; i < n; i++) {
      var at = i / (n - 1) * (PIGS.length - 1), k = Math.min(Math.floor(at), PIGS.length - 2);
      var a = rgb(PIGS[k]), b = rgb(PIGS[k + 1]);
      out.push("rgb(" + a.map(function (v, j) { return Math.round(v + (b[j] - v) * (at - k)); }).join(",") + ")");
    }
    return out;
  }

  var DRAW = {
    trend: function (loc, c) {
      var out = [], w = plotWidth(c.days), h = 92, gap = 9, b = w / c.days.length;
      var X = function (i) { return LEFT + b * (i + 0.5); };
      var off = c.days.map(function (_, i) { return i; }).filter(function (i) { return !c.trend.n_visits[i]; });
      TREND.forEach(function (t, k) {
        var y = TOP + k * (h + gap), v = c.trend[t[0]], all = v.filter(known);
        var band = t[0] === "weight_kg" ? c.band : null;
        if (band) all = all.concat(band[0].filter(known), band[1].filter(known));
        var lo = all.length ? low(all) : 0, hi = all.length ? high(all) : 1;
        var pad = (hi - lo) * 0.07 || Math.max(Math.abs(hi) * 0.05, 0.5);
        var Y = panel(out, LEFT, y, w, h, lo - pad, hi + pad, t[1], t[2], {
          whole: k < 2, gridX: c.days.map(function (_, i) { return X(i); }),
          behind: function () {
            off.forEach(function (i) {
              out.push(el("rect", { x: LEFT + b * i, y: y, width: b, height: h, fill: "#B42318", opacity: 0.15 }));
            });
          } });
        if (band) {
          var has = c.days.map(function (_, i) { return i; }).filter(function (i) { return known(band[0][i]); });
          out.push(el("polygon", { fill: "#999", opacity: 0.25, points:
            has.map(function (i) { return X(i) + "," + Y(band[1][i]); })
              .concat(has.slice().reverse().map(function (i) { return X(i) + "," + Y(band[0][i]); })).join(" ") }));
        }
        var path = "", pen = false;
        v.forEach(function (q, i) {
          if (known(q)) path += (pen ? "L" : "M") + X(i) + " " + Y(q);
          pen = known(q);
        });
        out.push(el("path", { d: path, fill: "none", stroke: t[3], "stroke-width": 1.7 }));
        v.forEach(function (q, i) {
          if (known(q)) out.push(el("circle", { cx: X(i), cy: Y(q), r: 3.4, fill: t[3] },
            tip(c.days[i] + "：" + t[1] + " " + q + (t[2] ? " " + t[2] : "") + (band && known(band[0][i])
              ? "（最轻 " + band[0][i] + "，最重 " + band[1][i] + "）" : ""))));
        });
      });
      var end = TOP + TREND.length * (h + gap) - gap;
      dates(out, c.days, X, end);
      return svg(LEFT + w + 14, end + DATES, "测定站 " + loc,
        c.from + " 至 " + c.to + "；灰色带：最轻到最重的猪" + (off.length ? "；红色：没有访问" : ""), out);
    },

    intake: function (loc, c) {
      var title = "测定站 " + loc + "：每头猪的采食量";
      if (!c.pigs.length) return nothing(title, "窗口内没有识别到的猪");
      var out = [], n = c.pigs.length, w = plotWidth(c.days), cols = Math.ceil(n / 25), rows = Math.ceil(n / cols);
      var h = Math.max(260, rows * 9 + 20), gap = 12, b = w / c.days.length;
      var X = function (i) { return LEFT + b * (i + 0.5); };
      var total = c.days.map(function (_, i) { return c.pigs.reduce(function (s, p) { return s + p.kg[i]; }, 0); });
      var colours = pigColours(n), top = Math.max(high(total), 0.1) * 1.1;
      [0, 1].forEach(function (k) {
        var y = TOP + k * (h + gap), hi = k ? top : 108;
        panel(out, LEFT, y, w, h, 0, hi, k ? "采食量" : "占全站采食", k ? "kg" : "%", { ticks: 6 });
        c.days.forEach(function (day, i) {
          var at = y + h;
          c.pigs.forEach(function (p, j) {
            var share = total[i] ? p.kg[i] / total[i] * 100 : 0, size = (k ? p.kg[i] : share) / hi * h;
            if (!size) return;
            at -= size;
            out.push(el("rect", { x: X(i) - b * 0.4, y: at, width: b * 0.8, height: size, fill: colours[j],
              stroke: "#fff", "stroke-width": 0.4 },
              tip(p.id + "　" + day + "：" + p.kg[i] + " kg，占 " + share.toFixed(1) + "%")));
          });
          if (k && total[i] && c.days.length <= 31)
            out.push(text(X(i), at - 4, total[i].toFixed(1), { "text-anchor": "middle", "font-size": 11, fill: "#1D2330" }));
        });
      });
      var end = TOP + 2 * h + gap;
      dates(out, c.days, X, end);
      // legend: as wide as its longest label
      var longest = high(c.pigs.map(function (p) { return p.id.length * 7.2 + (p.now ? 44 + p.now.length * 7.2 : mark(p) ? 54 : 0); }));
      var colW = longest + 32, x0 = LEFT + w + 18, y0 = Math.max(TOP + 14, (TOP + end - rows * 18) / 2);
      out.push(text(x0, y0 - 8, "猪", { "font-size": 13, fill: "#1D2330" }));
      c.pigs.forEach(function (p, j) {
        var x = x0 + Math.floor(j / rows) * colW, y = y0 + (j % rows) * 18;
        out.push(el("rect", { x: x, y: y, width: 14, height: 12, fill: colours[j] }));
        out.push(text(x + 20, y + 10, p.id + mark(p),
          !p.now && mark(p) ? { fill: "#B42318", "font-weight": 600 } : { fill: "#1D2330" }));
      });
      var marked = c.pigs.filter(function (p) { return !p.now && mark(p); }).length;
      return svg(x0 + cols * colW, end + DATES, title, n + " 头猪；下图柱顶为当天总量"
        + (marked ? "；图例中标出 " + marked + " 头猪（" + c.to + "）" : ""), out);
    },

    weight: function (loc, c) {
      var title = "测定站 " + loc + "：称到的体重";
      if (!c.boxes.length) return nothing(title, "窗口内没有体重记录");
      var out = [], w = plotWidth(c.days), h = 300, b = w / c.days.length, all = [], blue = "#0F6CBD";
      var X = function (i) { return LEFT + b * (i + 0.5); };
      c.boxes.forEach(function (q) { all.push(q.whiskers[0], q.whiskers[1]); all = all.concat(q.outside); });
      var lo = low(all), hi = high(all), pad = (hi - lo) * 0.05 || 1;
      var Y = panel(out, LEFT, TOP, w, h, lo - pad, hi + pad, "体重", "kg",
        { ticks: 6, gridX: c.days.map(function (_, i) { return X(i); }) });
      c.boxes.forEach(function (q) {
        var m = X(q.day), r = Math.min(b * 0.35, 40), wh = q.whiskers, box = q.box;
        out.push(el("path", { stroke: blue, d: "M" + m + " " + Y(wh[0]) + "V" + Y(box[0]) + "M" + m + " " + Y(box[2])
          + "V" + Y(wh[1]) }));
        out.push(el("rect", { x: m - r, y: Y(box[2]), width: 2 * r, height: Y(box[0]) - Y(box[2]), fill: "#E6F0FA",
          stroke: blue }, tip(c.days[q.day] + "：中位数 " + box[1] + " kg，一半的体重在 " + box[0] + " 至 " + box[2]
          + " kg，共 " + q.n + " 次称重")));
        out.push(el("line", { x1: m - r, x2: m + r, y1: Y(box[1]), y2: Y(box[1]), stroke: blue, "stroke-width": 2 }));
        q.outside.forEach(function (v) {
          out.push(el("circle", { cx: m, cy: Y(v), r: 2.6, fill: "#B42318" }, tip(c.days[q.day] + "：" + v + " kg")));
        });
      });
      dates(out, c.days, X, TOP + h);
      return svg(LEFT + w + 14, TOP + h + DATES, title, "识别到的访问的全部体重；红点：须线以外", out);
    },

    hours: function (loc, c) {
      var out = [], w = 640, h = 110, gap = 10, b = w / 24;
      var X = function (i) { return LEFT + b * (i + 0.5); };
      HOURS.forEach(function (t, k) {
        var y = TOP - 16 + k * (h + gap), v = c.hours[t[0]], hi = (high(v) || 1) * 1.05;
        panel(out, LEFT, y, w, h, 0, hi, t[1], t[2], { whole: k === 0 });
        v.forEach(function (q, i) {
          if (q) out.push(el("rect", { x: X(i) - b * 0.4, y: y + h - q / hi * h, width: b * 0.8, height: q / hi * h,
            fill: t[3] }, tip(i + " 时：" + t[1] + " " + q + (t[2] ? " " + t[2] : ""))));
        });
      });
      var end = TOP - 16 + 3 * (h + gap) - gap;
      for (var i = 0; i < 24; i++) out.push(text(X(i), end + 16, i, { "text-anchor": "middle" }));
      out.push(text(LEFT + w / 2, end + 36, "时（按进站时间）", { "text-anchor": "middle", "font-size": 13 }));
      return svg(LEFT + w + 14, end + 46, "测定站 " + loc + "：" + c.to + " 各小时", "", out);
    }
  };

  // Save the chart as a PNG, at twice its size on the page's own grid.
  function save(box) {
    var pic = box.querySelector("svg"), img = new Image(), k = 2;
    img.onload = function () {
      var canvas = document.createElement("canvas");
      canvas.width = pic.viewBox.baseVal.width * k;
      canvas.height = pic.viewBox.baseVal.height * k;
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      canvas.toBlob(function (blob) {
        var a = document.createElement("a"), url = URL.createObjectURL(blob);
        a.download = "测定站" + box.dataset.loc + "_" + NAMES[box.dataset.chart] + "_" + CHARTS[box.dataset.loc].to + ".png";
        a.href = url;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 10000);
      }, "image/png");
    };
    img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(pic.outerHTML);
  }

  var boxes = Array.prototype.slice.call(document.querySelectorAll("[data-chart]"));
  function draw(box) {
    if (box.firstChild) return;
    box.innerHTML = DRAW[box.dataset.chart](box.dataset.loc, CHARTS[box.dataset.loc]);
    var button = document.createElement("button");
    button.className = "save";
    button.textContent = "另存为图片";
    button.onclick = function () { save(box); };
    box.appendChild(button);
  }
  if (window.IntersectionObserver) {
    var seen = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (e.isIntersecting) { seen.unobserve(e.target); draw(e.target); }
      });
    }, { rootMargin: "800px" });
    boxes.forEach(function (b) { seen.observe(b); });
    window.addEventListener("beforeprint", function () { boxes.forEach(draw); });
  } else boxes.forEach(draw);
})();
