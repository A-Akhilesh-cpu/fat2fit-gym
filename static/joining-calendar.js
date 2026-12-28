for (const calendar of document.querySelectorAll("[data-calendar]")) {
  const input = calendar.previousElementSibling.querySelector("input");
  const label = calendar.dataset.calendar;
  const selected = () => input.valueAsDate || new Date();
  let month = selected();
  function button(text, name, action) {
    const key = document.createElement("button");
    key.type = "button";
    key.className = "cal-key";
    key.textContent = text;
    key.setAttribute("aria-label", name);
    key.addEventListener("click", action);
    return key;
  }
  function render(focus) {
    const year = month.getUTCFullYear(), index = month.getUTCMonth();
    const first = new Date(month);
    first.setUTCDate(1);
    const nav = document.createElement("div");
    nav.className = "joining-month";
    const title = first.toLocaleDateString("en-GB", {month:"long", year:"numeric", timeZone:"UTC"});
    function move(offset) {
      first.setUTCMonth(index + offset);
      month = first;
      render(offset < 0 ? "previous" : "next");
    }
    const prev = button("‹", label + " previous month", () => move(-1));
    const next = button("›", label + " next month", () => move(1));
    nav.append(prev, title, next);
    const days = document.createElement("div");
    days.className = "joining-days";
    for (const name of ["Mo","Tu","We","Th","Fr","Sa","Su"]) {
      const header = document.createElement("small");
      header.textContent = name;
      days.append(header);
    }
    let active;
    const date = new Date(first);
    while (date.getUTCMonth() === index) {
      const iso = date.toISOString().slice(0,10);
      const day = date.getUTCDate();
      const key = button(day, label + " " + day + " " + title, () => {
        input.value = iso;
        render("selected");
      });
      if (day === 1) key.style.gridColumnStart = (date.getUTCDay() + 6) % 7 + 1;
      key.setAttribute("aria-pressed", String(input.value === iso));
      if (input.value === iso) active = key;
      days.append(key);
      date.setUTCDate(day + 1);
    }
    calendar.replaceChildren(nav, days);
    if (focus) ({previous:prev, next, selected:active})[focus]?.focus();
  }
  input.addEventListener("change", () => {month = selected(); render();});
  render();
}
