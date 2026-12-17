const root = document.documentElement;
const theme = document.getElementById("theme");
theme.hidden = false;
theme.addEventListener("click", () => {
  root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light";
  try { localStorage.setItem("nd-docs-theme", root.dataset.theme); } catch {}
});

for (const group of document.querySelectorAll(".switcher")) {
  const buttons = group.querySelectorAll("button");
  function select(active) {
    for (const button of buttons) {
      button.setAttribute("aria-pressed", button === active);
      document.getElementById(button.getAttribute("aria-controls")).hidden = button !== active;
    }
  }
  for (const button of buttons) button.addEventListener("click", () => select(button));
  select(buttons[0]);
}

for (const id of ["menu", "contents"]) {
  const button = document.getElementById(id);
  const panel = document.getElementById(button.getAttribute("aria-controls"));
  function expand(open) {
    button.setAttribute("aria-expanded", open);
    panel.classList.toggle("open", open);
  }
  button.hidden = false;
  button.addEventListener("click", () => expand(button.getAttribute("aria-expanded") === "false"));
  document.addEventListener("click", e => {
    if (!button.contains(e.target)) expand(false);
  });
  document.addEventListener("focusin", e => {
    if (e.target !== button && !panel.contains(e.target)) expand(false);
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && panel.classList.contains("open")) {
      expand(false);
      button.focus();
    }
  });
}

for (const block of document.querySelectorAll("pre")) {
  const wrap = document.createElement("div");
  wrap.className = "codeblock";
  const copy = document.createElement("button");
  copy.textContent = "Copy";
  copy.className = "copy";
  copy.setAttribute("aria-live", "polite");
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(block.textContent.trimEnd());
      copy.textContent = "Copied";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(block);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      copy.textContent = "Selected";
    }
    setTimeout(() => { copy.textContent = "Copy"; }, 1800);
  });
  block.before(wrap);
  wrap.append(block, copy);
}
root.classList.add("ready");

// Expand just the current reference chapter in the navigation.
const links = new Map([...document.querySelectorAll(".toc a")].map(a => [a.hash.slice(1), a]));
const headings = document.querySelectorAll("article h2, article h3");
let previous;
function highlight() {
  let current = headings[0];
  const offset = matchMedia("(max-width: 900px)").matches ? 155 : 115;
  for (const heading of headings) {
    if (heading.getBoundingClientRect().top > offset) break;
    current = heading;
  }
  if (previous === current) return;
  previous = current;
  document.querySelector(".toc .active")?.classList.remove("active");
  document.querySelector(".toc li.open")?.classList.remove("open");
  const link = links.get(current.id);
  link.classList.add("active");
  link.closest(".toc > li").classList.add("open");
  const toc = document.getElementById("toc");
  const pos = link.getBoundingClientRect().top - toc.getBoundingClientRect().top;
  if (pos < 0 || pos > toc.clientHeight - 45) toc.scrollTop += pos - toc.clientHeight / 2;
}
addEventListener("scroll", highlight, { passive: true });
highlight();
