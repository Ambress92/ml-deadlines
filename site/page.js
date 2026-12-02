// Conference pages (<id>/index.html). scripts/build.py writes the dates as plain text; this script adds
// what depends on the moment the page is read: how far away each date is, what has passed since the
// page was built, which date comes next, and that date in the reader's own time zone.
(function () {
  const now = Date.now(), DAY = 864e5, HOUR = 36e5;
  // "Tue, Dec 15, 12:59", in the format of the dates on the page
  const fmt = new Intl.DateTimeFormat("en-US", {weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
  const local = t => `${fmt.format(new Date(t))} your time`;

  // each date's last cell carries its start (data-t) and end (data-e) in milliseconds; a deadline has both equal
  let next = null, nextAt = Infinity;
  document.querySelectorAll("td[data-t]").forEach(el => {
    const t = +el.dataset.t, end = +el.dataset.e, row = el.parentNode, left = t - now;
    const est = "est" in el.dataset ? "~" : "";  // an estimated date: "in ~152 days", as on the home page
    row.classList.toggle("past", now > end);
    if (now > end) { el.textContent = "passed"; return; }
    if (now >= t) el.textContent = "under way";
    else {
      const hours = Math.floor(left / HOUR);
      el.textContent = left >= 2 * DAY ? `in ${est}${Math.floor(left / DAY)} days`
        : hours >= 1 ? `in ${est}${hours} hour${hours > 1 ? "s" : ""}` : "in less than an hour";
      // the warning colours of the home page, for the dates the author has to act on
      if ("act" in el.dataset && left < 30 * DAY) el.classList.add(left < 7 * DAY ? "urgent" : "soon");
      if (t === end && !est) row.children[1].title = local(t);
    }
    // the next date is the one under way, or else the soonest to come
    const at = Math.max(t, now);
    if (at < nextAt) { next = el; nextAt = at; }
  });
  if (next) {
    const row = next.parentNode, t = +next.dataset.t;
    row.classList.add("next");
    // a deadline also shows when it is for the reader, right under the official time
    const time = row.querySelector(".tm");
    if (time && t === +next.dataset.e && t > now && !("est" in next.dataset)) time.insertAdjacentHTML("afterend", `<span class="local">${local(t)}</span>`);
  }
})();
