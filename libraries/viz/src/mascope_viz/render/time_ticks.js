/*
 * The tick rule of a time axis (mascope_viz.render.common.time_ticks), for
 * a page: a saved plotly figure ticks again by it when the reader zooms,
 * since plotly.js keeps a list of ticks as it is. It follows the Python
 * rule line for line, and libraries/viz/tests/fixtures/time_ticks.json
 * pins both.
 *
 * MascopeTimeTicks.ticks(low, high, zone, length) gives the ticks from
 * low to high (milliseconds since 1970 UTC) of an axis length CSS pixels
 * long in zone (an IANA name, "UTC" or "+05:30"): [{at, label}, ...].
 * MascopeTimeTicks.context(low, high, zone) names the days that range
 * shows ("Oct 25, 2026", "Oct 24 - 25, 2026"), which follow writes under
 * an axis' first tick.
 * MascopeTimeTicks.follow(plot) ticks a drawn figure's time axes, named
 * with their zones in layout.meta.mascope_time_axes, and again whenever
 * their range changes; it names the days of the part of the range the
 * marks reach, layout.meta.mascope_time_reach ({axis: [low, high]}).
 */
var MascopeTimeTicks = (function () {
  "use strict";
  var TICK_SPACING = 110;
  var SECOND = 1000;
  var DAY = 86400000;
  var UNIT_MS = {
    second: SECOND,
    minute: 60 * SECOND,
    hour: 3600 * SECOND,
    day: DAY,
    month: DAY * 365.25 / 12,
    year: DAY * 365.25
  };
  var STEPS = [];
  [["second", [1, 2, 5, 10, 15, 30]], ["minute", [1, 2, 5, 10, 15, 30]],
   ["hour", [1, 2, 3, 4, 6, 12]], ["day", [1, 2, 7, 14]], ["month", [1, 2, 3, 6]],
   ["year", [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000]]].forEach(function (pair) {
    pair[1].forEach(function (count) { STEPS.push([pair[0], count]); });
  });
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var formats = {};

  function floorDiv(a, b) { return Math.floor(a / b); }
  function pad(n) { return (n < 10 ? "0" : "") + n; }

  // The zone's UTC offset at the instant ms, in milliseconds.
  function offset(zone, ms) {
    if (zone === "UTC") { return 0; }
    var fixed = /^([+-])(\d\d):(\d\d)$/.exec(zone);
    if (fixed) {
      return (fixed[1] === "-" ? -1 : 1) * (Number(fixed[2]) * 60 + Number(fixed[3])) * 60000;
    }
    var format = formats[zone];
    if (!format) {
      format = formats[zone] = new Intl.DateTimeFormat("en-US", {
        timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric",
        day: "numeric", hour: "numeric", minute: "numeric", second: "numeric"
      });
    }
    var whole = floorDiv(ms, SECOND) * SECOND;
    var parts = {};
    format.formatToParts(new Date(whole)).forEach(function (p) { parts[p.type] = p.value; });
    var wall = new Date(0);
    wall.setUTCFullYear(Number(parts.year), Number(parts.month) - 1, Number(parts.day));
    wall.setUTCHours(Number(parts.hour) % 24, Number(parts.minute), Number(parts.second), 0);
    return wall.getTime() - whole;
  }

  // A wall-clock time held as milliseconds, as if it were UTC.
  function fields(wall) {
    var t = new Date(wall);
    return {
      year: t.getUTCFullYear(), month: t.getUTCMonth() + 1, day: t.getUTCDate(),
      hour: t.getUTCHours(), minute: t.getUTCMinutes(), second: t.getUTCSeconds()
    };
  }
  function wallOf(year, month, day) {
    var t = new Date(0);
    t.setUTCFullYear(year, month - 1, day || 1);
    return t.getTime();
  }

  // The instants at which the zone's clock reads wall: two where clocks go
  // back, none where they go forward.
  function instants(zone, wall) {
    var offsets = [offset(zone, wall - DAY), offset(zone, wall + DAY)];
    if (offsets[0] === offsets[1]) { offsets.pop(); }
    var found = [];
    offsets.forEach(function (o) {
      if (offset(zone, wall - o) === o) { found.push(wall - o); }
    });
    return found.sort(function (a, b) { return a - b; });
  }

  // The round wall-clock times of a step from start to end.
  function rounds(start, end, unit, count) {
    var walls = [];
    var w;
    if (unit === "second" || unit === "minute" || unit === "hour") {
      var size = UNIT_MS[unit] * count;
      for (w = -floorDiv(-start, size) * size; w <= end; w += size) { walls.push(w); }
      return walls;
    }
    var first = fields(start);
    var last = fields(end);
    if (unit === "day") {
      for (w = wallOf(first.year, first.month, first.day); w <= end; w += DAY) {
        var day = fields(w).day;
        if ((day - 1) % count === 0 && day + count <= 32) { walls.push(w); }
      }
    } else if (unit === "month") {
      var year = first.year;
      var month = first.month;
      while (year < last.year || (year === last.year && month <= last.month)) {
        if ((month - 1) % count === 0) { walls.push(wallOf(year, month)); }
        if (month === 12) { year += 1; month = 1; } else { month += 1; }
      }
    } else {
      for (var y = first.year; y <= last.year; y += 1) {
        if (((y % count) + count) % count === 0) { walls.push(wallOf(y, 1)); }
      }
    }
    return walls.filter(function (v) { return v >= start && v <= end; });
  }

  function label(wall, unit) {
    var t = fields(wall);
    if (unit === "year") { return String(t.year); }
    if (unit === "month") { return t.month === 1 ? String(t.year) : MONTHS[t.month - 1]; }
    if (unit === "day") { return t.day === 1 ? MONTHS[t.month - 1] : pad(t.day); }
    if (t.hour === 0 && t.minute === 0 && t.second === 0) {
      return MONTHS[t.month - 1] + "-" + pad(t.day);
    }
    var text = pad(t.hour) + ":" + pad(t.minute);
    return unit === "second" ? text + ":" + pad(t.second) : text;
  }

  // The instants from low to high of the round times of a step on the
  // zone's wall clock: each wall-clock time at each instant it names.
  function ticksBy(low, high, zone, unit, count) {
    var lows = low + offset(zone, low);
    var highs = high + offset(zone, high);
    // The wall clock runs back over a fold: widen its range by as much.
    var margin = high - low > DAY ? DAY : Math.abs(highs - lows - (high - low)) + Math.trunc(UNIT_MS[unit] * count);
    var seen = {};
    var found = [];
    rounds(Math.min(lows, highs) - margin, Math.max(lows, highs) + margin, unit, count).forEach(function (wall) {
      instants(zone, wall).forEach(function (t) {
        if (t >= low && t <= high && !seen[t]) { seen[t] = true; found.push(t); }
      });
    });
    return found.sort(function (a, b) { return a - b; });
  }

  function ticks(low, high, zone, length) {
    low = Math.trunc(low);
    high = Math.trunc(high);
    if (high < low) { var swap = low; low = high; high = swap; }
    var most = Math.max(3, Math.floor(length / TICK_SPACING));
    var found = [];
    var unit = STEPS[STEPS.length - 1][0];
    for (var i = 0; i < STEPS.length; i += 1) {
      unit = STEPS[i][0];
      var count = STEPS[i][1];
      // A step whose ticks would number twice too many, by its length, is
      // passed over without counting them.
      if (high - low > UNIT_MS[unit] * count * (2 * most - 1)) { continue; }
      found = ticksBy(low, high, zone, unit, count);
      if (found.length <= most) { break; }
    }
    return found.map(function (t) { return { at: t, label: label(t + offset(zone, t), unit) }; });
  }

  function dayText(t, year) {
    var text = MONTHS[t.month - 1] + " " + t.day;
    return year ? text + ", " + t.year : text;
  }

  // The days a range from low to high shows on the zone's wall clock
  // (mascope_viz.render.common.time_context): one day, or the span.
  function context(low, high, zone) {
    low = Math.trunc(low);
    high = Math.trunc(high);
    if (high < low) { var swap = low; low = high; high = swap; }
    var a = fields(low + offset(zone, low));
    var b = fields(high + offset(zone, high));
    var first = a;
    var last = b;
    if (wallOf(b.year, b.month, b.day) < wallOf(a.year, a.month, a.day)) { first = b; last = a; }
    if (first.year === last.year && first.month === last.month && first.day === last.day) {
      return dayText(first, true);
    }
    if (first.year !== last.year) { return dayText(first, true) + " - " + dayText(last, true); }
    if (first.month !== last.month) { return dayText(first, false) + " - " + dayText(last, true); }
    return dayText(first, false) + " - " + last.day + ", " + last.year;
  }

  // A time as plotly.js reads one here: its UTC time, without an offset.
  function iso(ms) {
    var t = fields(ms);
    return String(t.year) + "-" + pad(t.month) + "-" + pad(t.day) + "T" +
      pad(t.hour) + ":" + pad(t.minute) + ":" + pad(t.second);
  }
  // An end of a plotly.js date axis' range, which it gives as its UTC time.
  function parse(value) {
    if (typeof value === "number") { return value; }
    var m = /^(-?\d+)-(\d\d)-(\d\d)(?:[ T](\d\d)(?::(\d\d)(?::(\d\d)(\.\d+)?)?)?)?/.exec(String(value));
    if (!m) { return NaN; }
    var t = new Date(0);
    t.setUTCFullYear(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    t.setUTCHours(Number(m[4] || 0), Number(m[5] || 0), Number(m[6] || 0), Math.round(Number(m[7] || 0) * 1000));
    return t.getTime();
  }

  function follow(plot) {
    var meta = plot.layout && plot.layout.meta;
    var axes = meta && meta.mascope_time_axes;
    var reaches = meta && meta.mascope_time_reach;
    if (!axes || typeof Plotly === "undefined") { return; }
    function update() {
      var full = plot._fullLayout;
      if (!full) { return; }
      var patch = {};
      var changed = false;
      Object.keys(axes).forEach(function (name) {
        var axis = full[name];
        if (!axis || !axis.range || !axis._length) { return; }
        var low = parse(axis.range[0]);
        var high = parse(axis.range[1]);
        if (!isFinite(low) || !isFinite(high)) { return; }
        var found = ticks(low, high, axes[name], axis._length);
        patch[name + ".tickmode"] = "array";
        patch[name + ".tickvals"] = found.map(function (t) { return iso(t.at); });
        var texts = found.map(function (t) { return t.label; });
        // The days the range shows, under the first tick: those its marks
        // and its ticks reach, since plotly pads an autorange beyond the
        // marks, or the whole range when the reader panned off the marks.
        var shown = [Math.min(low, high), Math.max(low, high)];
        var reach = reaches && reaches[name];
        if (reach && Math.max(shown[0], reach[0]) <= Math.min(shown[1], reach[1])) {
          shown = [Math.max(shown[0], reach[0]), Math.min(shown[1], reach[1])];
        }
        if (texts.length) {
          // A reader who zooms out or pans past the marks has ticks there.
          shown = [Math.min(shown[0], found[0].at), Math.max(shown[1], found[found.length - 1].at)];
          texts[0] += "<br>" + context(shown[0], shown[1], axes[name]);
        }
        patch[name + ".ticktext"] = texts;
        changed = true;
      });
      if (changed) { Plotly.relayout(plot, patch); }
    }
    if (!plot.__mascopeTimeTicks) {
      plot.__mascopeTimeTicks = true;
      plot.on("plotly_relayout", function (event) {
        var keys = Object.keys(event || {});
        var ours = keys.length > 0 && keys.every(function (key) {
          return /\.(tickmode|tickvals|ticktext)$/.test(key);
        });
        if (!ours) { update(); }
      });
    }
    update();
  }

  return { ticks: ticks, context: context, follow: follow, iso: iso, parse: parse };
})();
