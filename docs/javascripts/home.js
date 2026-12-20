// The home page: the scene at the top, the theme button, copying a command. Without this file the page is complete and still.
(() => {
  const root = document.documentElement;

  // ---- the scene. Every moving part says when it comes (data-at, in ms) and, if it goes again, when (data-until).
  const scene = document.getElementById("scene"), again = scene.querySelector(".replay"), hand = scene.querySelector(".hand");
  const nova = scene.querySelector(".here"), parts = [...scene.querySelectorAll("[data-at], [data-until]")];
  const END = 9600;
  const path = [   // when Nova's pointer sets off, and for what: an element, and where in it
    [0, ".chat .field", .8, .55], [1150, ".sheet", .42, .3], [3000, ".new td:nth-child(2)", .3, .45], [4050, ".new td:nth-child(3)", .55, .45],
    [4950, ".chat .field", .3, .5], [7000, ".chat .field", .88, .55]];
  const presses = [3480, 5520, 6420];
  let now = END, last = 0, step = -1, playing = false, raf = 0;

  const moveTo = ([, what, x, y]) => {
    const a = scene.querySelector(what), s = hand.parentElement.getBoundingClientRect(), r = a.getBoundingClientRect();
    hand.style.setProperty("--x", `${r.left - s.left + r.width * x}px`);
    hand.style.setProperty("--y", `${r.top - s.top + r.height * y}px`);
    look(r.left + r.width * x, r.top + r.height * y);
  };
  // Nova looks where something happens: at its own pointer, and at yours when the scene is over
  const look = (x, y) => {
    const r = nova.querySelector(".mascot").getBoundingClientRect(), dx = x - r.left - r.width / 2, dy = y - r.top - r.height * .62;
    const far = Math.hypot(dx, dy) || 1, much = Math.min(1, far / 160);
    nova.style.setProperty("--look-x", `${(dx / far * 2.4 * much).toFixed(2)}px`);
    nova.style.setProperty("--look-y", `${(dy / far * 1.9 * much).toFixed(2)}px`);
  };
  const draw = () => {
    for (const p of parts) p.classList.toggle("on", now >= (p.dataset.at || 0) && now < (p.dataset.until || Infinity));
    const next = path.findLastIndex(([t]) => now >= t);
    if (next !== step) { step = next; moveTo(path[step]); }
    hand.classList.toggle("press", presses.some((t) => now >= t && now < t + 260));
    nova.classList.toggle("working", now > 1400 && now < 6700);
    nova.classList.toggle("talking", now > 7000 && now < 9300);
  };
  const tick = (t) => {
    now += Math.max(0, Math.min(50, t - last)); last = t; draw();      // the first frame can be older than the press
    if (now >= END) return stop();
    raf = requestAnimationFrame(tick);
  };
  const label = () => {
    scene.classList.toggle("playing", playing);
    again.querySelector("span").textContent = playing ? "Pause" : now >= END ? "Play again" : "Go on";
  };
  const stop = () => { cancelAnimationFrame(raf); playing = false; label(); };
  const play = () => {
    if (now >= END) { now = 0; step = -1; }
    scene.classList.add("live"); playing = true; label(); last = performance.now(); raf = requestAnimationFrame(tick);
  };
  if (matchMedia("(hover: hover) and (prefers-reduced-motion: no-preference)").matches)
    document.querySelector(".desk").addEventListener("pointermove", (e) => playing || look(e.clientX, e.clientY), { passive: true });
  again.hidden = false;
  again.addEventListener("click", () => (playing ? stop() : play()));
  addEventListener("resize", () => step >= 0 && moveTo(path[step]), { passive: true });
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) { moveTo(path.at(-1)); label(); } else {
    now = 0; scene.classList.add("live"); draw(); label();
    const seen = new IntersectionObserver((e) => { if (e.some((x) => x.isIntersecting)) { seen.disconnect(); play(); } }, { threshold: .35 });
    document.fonts.ready.then(() => seen.observe(scene.querySelector(".talk")));
  }

  // ---- the bar gets its glass once the page moves under it
  const bar = document.querySelector(".bar"), mark = document.createElement("i");
  mark.style.cssText = "position:absolute;top:0;height:24px;width:1px";
  document.body.prepend(mark);
  new IntersectionObserver(([e]) => bar.classList.toggle("off-top", !e.isIntersecting)).observe(mark);

  // ---- light or dark, kept where the documentation looks for it too
  const button = document.querySelector(".theme"), colour = document.querySelector("meta[name=theme-color]");
  const name = () => button.setAttribute("aria-label", root.dataset.theme === "dark" ? "Use light colours" : "Use dark colours");
  name();
  button.addEventListener("click", () => {
    const dark = root.dataset.theme !== "dark";
    root.dataset.theme = dark ? "dark" : "light"; colour.content = dark ? "#14121f" : "#e3ddfb"; name();
    try {
      localStorage.setItem(root.dataset.key, JSON.stringify({ index: dark ? 1 : 0, color: {
        media: `(prefers-color-scheme: ${dark ? "dark" : "light"})`, scheme: dark ? "slate" : "default", primary: "custom", accent: "custom" } }));
    } catch (e) { /* private window: the choice lasts for this page */ }
  });

  // ---- what you point at on the form lights up in the list, and the other way round
  const reading = document.getElementById("reading");
  const light = (n) => reading.querySelectorAll("[data-e]").forEach((el) => el.classList.toggle("lit", el.dataset.e === n));
  reading.addEventListener("pointerover", (e) => light(e.target.closest("[data-e]")?.dataset.e));
  reading.addEventListener("pointerleave", () => light());

  // ---- the times: each bar fills in exactly the time it stands for
  const times = document.getElementById("times");
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const run = () => { times.classList.remove("run"); void times.offsetWidth; times.classList.add("run"); };
    const b = times.querySelector(".replay");
    b.hidden = false; b.addEventListener("click", run);
  }

  // ---- a film: one clear button, then the Mac's own controls. Nothing is loaded before that
  for (const start of document.querySelectorAll(".start")) {
    const film = start.parentElement.querySelector("video");
    film.controls = false; start.hidden = false;
    start.addEventListener("click", () => { start.hidden = true; film.controls = true; film.focus(); film.play(); });
  }

  // ---- copy a command
  for (const b of document.querySelectorAll(".copy")) b.addEventListener("click", async () => {
    const pre = document.getElementById(b.dataset.copy), word = b.querySelector("span");
    try { await navigator.clipboard.writeText(pre.textContent); word.textContent = "Copied"; } catch (e) {
      getSelection().selectAllChildren(pre); word.textContent = "Press ⌘C";
    }
    b.setAttribute("aria-label", word.textContent);
    setTimeout(() => { word.textContent = "Copy"; b.setAttribute("aria-label", "Copy the command"); }, 1800);
  });
})();
