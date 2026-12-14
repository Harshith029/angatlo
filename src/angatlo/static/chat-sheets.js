/* What opens over the chat page (chat.js uses it): the menu, the guide, the languages, a new chat, the example, the code
   for her phone and a photo seen large; and the picture of her voice while it is recorded. All of it is on the page already:
   nothing here asks the server for anything or writes a line of her chat. */
window.AngatloSheets = (word, wordInto) => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function outside(event, box) {
    const area = box.getBoundingClientRect();
    return event.clientX < area.left || event.clientX > area.right || event.clientY < area.top || event.clientY > area.bottom;
  }

  function connectSheet(prefix, sheet, prepare) {
    if (!sheet) return; // the QR code exists at a public address only
    document.querySelectorAll(`button[aria-controls="${sheet.id}"]`).forEach((opener) => opener.addEventListener("click", () => {
      const under = opener.closest("dialog");
      if (under) under.close(); // one sheet at a time, so closing this one brings her back to her chat
      if (prepare) prepare();
      sheet.showModal();
      sheet.scrollTop = 0;
    }));
    $(prefix + "-close").addEventListener("click", () => sheet.close());
    sheet.addEventListener("click", (event) => {
      if (event.target === sheet && outside(event, sheet)) sheet.close();
    });
  }

  // ---------- the languages ----------

  function listLanguages() {
    // in her chat she may change to any of them; her first screen has four itself, so there it lists the others
    const chatting = document.body.dataset.view === "chat";
    wordInto($("more-title"), chatting ? "change_language" : "more_title");
    wordInto($("more-lead"), chatting ? "change_language_lead" : "more_languages_lead");
    $("more").querySelectorAll(".row:not([data-first])").forEach((row) => { row.hidden = !chatting; });
    $("more-new-chat").hidden = !chatting;
  }

  // ---------- the example: three pictures ----------

  const example = $("example");
  const scenes = Array.from(example.querySelectorAll("[data-scene]"));
  let scene = 0;
  function exampleAt(index) {
    if (index === scenes.length) {
      example.close();
      return;
    }
    scene = Math.max(index, 0);
    scenes.forEach((page, at) => { page.hidden = at !== scene; });
    $("example-at").textContent = `${scene + 1} / ${scenes.length}`;
    if (scene === 0 && document.activeElement === $("example-back")) $("example-next").focus();
    $("example-back").disabled = scene === 0;
    wordInto($("example-next"), scene === scenes.length - 1 ? "done" : "next");
    example.scrollTop = 0;
  }

  // ---------- a photo, seen large ----------

  function openPicture(source, description) {
    wordInto($("viewer-title"), description);
    $("zoom-photo").src = source;
    $("zoom-photo").alt = word(description);
    $("original").href = source;
    $("zoom-frame").dataset.turn = "0";
    $("viewer").showModal();
    zoomPicture(false);
  }

  function closePicture() {
    if ($("viewer").open) $("viewer").close();
    clearPicture();
  }

  function zoomPicture(enlarge) {
    const frame = $("zoom-frame");
    frame.classList.toggle("enlarged", enlarge);
    $("zoom").setAttribute("aria-pressed", String(enlarge));
    centrePicture();
    if (enlarge) frame.focus({ preventScroll: true }); // arrow keys pan the enlarged photo
  }

  function centrePicture() {
    const frame = $("zoom-frame");
    frame.scrollLeft = (frame.scrollWidth - frame.clientWidth) / 2;
    frame.scrollTop = (frame.scrollHeight - frame.clientHeight) / 2;
  }

  function clearPicture() {
    $("zoom-photo").removeAttribute("src");
    $("original").removeAttribute("href");
  }

  // ---------- her voice, drawn as she speaks ----------

  // Read from the existing microphone stream only. No second permission prompt or speaker
  // output. A phone without Web Audio can record normally with just the timer.
  function levels(stream) {
    const canvas = $("levels");
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    if (motion.matches || !window.AudioContext) return () => {};
    let context;
    let frame;
    function close() {
      cancelAnimationFrame(frame);
      canvas.hidden = true;
      if (context) context.close().catch(() => {});
    }
    try {
      const pen = canvas.getContext("2d");
      if (!pen) return () => {};
      context = new AudioContext();
      const analyser = context.createAnalyser();
      analyser.fftSize = 1024;
      context.createMediaStreamSource(stream).connect(analyser);
      const samples = new Uint8Array(analyser.fftSize);
      const history = Array(24).fill(0);
      let last = -Infinity;
      pen.strokeStyle = getComputedStyle(canvas).color;
      pen.lineWidth = 5;
      pen.lineCap = "round";
      function update(now) {
        if (motion.matches) {
          canvas.hidden = true;
          return;
        }
        frame = requestAnimationFrame(update);
        if (now - last < 65) return;
        last = now;
        analyser.getByteTimeDomainData(samples);
        let peak = 0;
        for (const sample of samples) peak = Math.max(peak, Math.abs(sample - 128));
        history.shift();
        history.push(1 + 21 * Math.sqrt(peak / 128));
        pen.clearRect(0, 0, canvas.width, canvas.height);
        pen.beginPath();
        history.forEach((value, i) => {
          pen.moveTo(4 + i * 8, 26 - value);
          pen.lineTo(4 + i * 8, 26 + value);
        });
        pen.stroke();
      }
      canvas.hidden = false;
      frame = requestAnimationFrame(update);
      return close;
    } catch (error) {
      close();
      return () => {};
    }
  }

  connectSheet("more", $("more"), listLanguages);
  connectSheet("new-chat", $("new-chat"));
  connectSheet("menu", $("menu"));
  connectSheet("help", $("guide"));
  connectSheet("scan", $("qr"));
  connectSheet("example", example, () => exampleAt(0));
  $("example-back").addEventListener("click", () => exampleAt(scene - 1));
  $("example-next").addEventListener("click", () => exampleAt(scene + 1));
  $("zoom").addEventListener("click", () => zoomPicture($("zoom").getAttribute("aria-pressed") === "false"));
  $("rotate").addEventListener("click", () => {
    const frame = $("zoom-frame");
    frame.dataset.turn = String((Number(frame.dataset.turn) + 1) % 4);
    centrePicture(); // the focus stays on this button, so Enter turns it again
  });
  $("viewer-close").addEventListener("click", () => $("viewer").close());
  $("viewer").addEventListener("close", clearPicture);
  $("viewer").addEventListener("click", (event) => {
    if (event.target === $("viewer") && outside(event, $("viewer"))) $("viewer").close();
  });

  return Object.freeze({ openPicture, closePicture, levels });
};
