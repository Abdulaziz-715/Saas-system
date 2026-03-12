(function () {
  const rid = window.__RID__ || 1;
  const cardsEl = document.getElementById("cards");
  const emptyEl = document.getElementById("empty");
  if (!cardsEl) return;

  // --- simple beep without any mp3 files (works on most browsers after 1 user interaction)
  // let audioCtx = null;
  // function beep() {
  //   try {
  //     if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  //     // If browser blocks autoplay, resume will succeed after first click anywhere.
  //     if (audioCtx.state === "suspended") audioCtx.resume();
  //     const o = audioCtx.createOscillator();
  //     const g = audioCtx.createGain();
  //     o.type = "sine";
  //     o.frequency.value = 880;
  //     g.gain.value = 0.06;
  //     o.connect(g);
  //     g.connect(audioCtx.destination);
  //     o.start();
  //     setTimeout(() => { o.stop(); }, 120);
  //   } catch (e) {
  //     // ignore
  //   }
  // }

    function playDing(){
    const audio = new Audio('/static/sounds/ding.mp3');
    audio.volume = 0.8;
    audio.play().catch(()=>{});
  }

  // Resume audio context on first user gesture so beep works later.
  window.addEventListener("pointerdown", () => {
    try {
      if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      if (audioCtx.state === "suspended") audioCtx.resume();
    } catch (e) {}
  }, { once: true });

  function statusClass(statusRaw) {
    const st = (statusRaw || "").toString().trim().toLowerCase();
    if (["new","pending","created",""].includes(st)) return "card-red";
    if (st === "in_progress") return "card-green";
    return "card-neutral";
  }

  function isDone(statusRaw) {
    const st = (statusRaw || "").toString().trim().toLowerCase();
    return st === "done" || st === "готово" || st === "closed" || st === "закрыт" || st === "закрыто";
  }

  function cardHtml(o) {
    const cls = statusClass(o.status);
    const badge = (o.status && o.status.trim()) ? o.status : "new";
    return `
      <a class="card ${cls}" data-id="${o.id}" data-status="${badge}"
         href="/kitchen/order?rid=${rid}&id=${o.id}">
        <div class="card-head">
          <div class="card-title">Заказ #${o.id}</div>
          <div class="badge">${badge}</div>
        </div>
        <div class="card-body">
          <div><b>Клиент:</b> ${o.customer || ""}</div>
          <div><b>Тип:</b> ${o.order_type || ""} <span class="dot">•</span> <b>Оплата:</b> ${o.payment || ""}</div>
        </div>
        <div class="card-foot">
          <div class="total">${o.total || 0} сом</div>
          <div class="time">${o.created_at || ""}</div>
        </div>
      </a>
    `;
  }

  function setEmptyState() {
    if (!emptyEl) return;
    const hasCards = cardsEl.querySelectorAll(".card").length > 0;
    emptyEl.style.display = hasCards ? "none" : "block";
  }

  async function tick() {
    try {
      const r = await fetch(`/api/kitchen/orders?rid=${rid}`, { cache: "no-store" });
      const data = await r.json();
      const orders = (data.orders || []).filter(o => !isDone(o.status));

      // existing cards index
      const existing = new Map();
      cardsEl.querySelectorAll(".card").forEach(el => {
        existing.set(parseInt(el.dataset.id, 10), el);
      });

      const seen = new Set();
      let addedAny = false;

      for (const o of orders) {
        seen.add(o.id);
        const el = existing.get(o.id);

        if (!el) {
          playDing();
          // new card -> animate + beep
          addedAny = true;
          const wrap = document.createElement("div");
          wrap.innerHTML = cardHtml(o);
          const newEl = wrap.firstElementChild;

          newEl.classList.add("card-enter");
          cardsEl.prepend(newEl);
          requestAnimationFrame(() => newEl.classList.add("card-enter-active"));
          setTimeout(() => newEl.classList.remove("card-enter", "card-enter-active"), 450);
        } else {
          // update class/badge if status changed
          const cls = statusClass(o.status);
          el.classList.remove("card-red","card-green","card-neutral");
          el.classList.add(cls);
          el.dataset.status = o.status || "";
          const badge = el.querySelector(".badge");
          if (badge) badge.textContent = (o.status && o.status.trim()) ? o.status : "new";
        }
      }

      // remove cards that disappeared (e.g., done)
      existing.forEach((el, id) => {
        if (!seen.has(id)) {
          el.classList.add("card-leave");
          requestAnimationFrame(() => el.classList.add("card-leave-active"));
          setTimeout(() => el.remove(), 240);
        }
      });

      if (addedAny) beep();
      setEmptyState();
    } catch (e) {
      // silent (API may be temporarily unavailable)
    }
  }

  setEmptyState();
  tick();
  setInterval(tick, 2500);
})();