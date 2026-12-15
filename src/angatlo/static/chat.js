/* Angatlo's chat page (webchat.py serves it).
   Her messages go out one at a time, in order, each with an id of its own: one sent again after a dropped
   connection keeps its id, so the server shows it once. Her chat comes back by asking the server for the lines
   after the last one shown: every 2 seconds for a minute after she sends something, then every 10, and not
   at all while the page is hidden. Everything goes onto the page as text, never as markup. */
(() => {
  "use strict";

  const { make, chatIn, languageOf, write, minutes, openingGuide } = window.AngatloWords;
  const PAGE = JSON.parse(document.getElementById("page-data").textContent);
  const LIMITS = PAGE.limits;
  const sheets = window.AngatloSheets(word, wordInto); // chat-sheets.js: what opens over her chat
  const ENGLISH = "en-IN";
  const QUICK_MS = 2000;
  const QUICK_FOR_MS = 60000;
  const SLOW_MS = 10000;
  const READ_MS = 15000; // a read still not back by then counts as no connection
  const NOTICE_MS = 20000; // time to read it slowly
  const SAY_MS = 100;
  // A photo's longer side: 3072 keeps a small nutrition table readable (at 2048 it was not, live run, 4 Dec);
  // 2048, as WhatsApp sends a photo, for one too detailed to fit LIMITS.photo at 3072.
  const PHOTO_SIDES = [3072, 2048];
  const PHOTO_QUALITY = 0.85;
  const NEAR_BOTTOM_PX = 160;
  const COUNTER_FROM = 100; // the counter shows once she has fewer letters left than this
  const LANGUAGE_KEY = "angatlo-language";
  const RELOADED_KEY = "angatlo-reloaded";
  const SIDES = ["her", "angatlo", "helper"];
  const MEDIA = /^\/chat\/media\/[A-Za-z0-9_-]+$/;
  const NEW_CHAT = "/new"; // deletes her chat and all she gave, with no goodbye, once she has said yes to it here
  const COMMANDS = { "/start": "start", "/help": "help", "/helper": "helper", "/delete": "delete", [NEW_CHAT]: "new_chat" };
  const LANGUAGE_CHOICE = /^\/language ([a-z]{2}-IN)$/; // what choosing a language in her chat sends
  const STEPS = ["step_photos", "step_questions", "step_label", "step_online"]; // her four steps, by their words
  // the buttons that say yes, by their ids: to start, to what she said, to her label, her price and her listing
  const YES = /^(G0:yes|RB:yes|G1|G2|G3):/;
  const VOICE_TYPES = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus", "audio/webm"];

  const $ = (id) => document.getElementById(id);
  const view = {
    chat: $("chat"), log: $("log"), outbox: $("outbox"), welcome: $("welcome"), status: $("status"),
    notice: $("notice"), tools: $("tools"), recording: $("recording"), stop: $("stop"), write: $("write"),
    text: $("text"), counter: $("counter"), send: $("send"), menu: $("menu"), more: $("more"),
    camera: $("camera-input"), gallery: $("gallery-input"), steps: $("steps"), writing: $("writing"), timer: $("timer"),
    speak: $("speak"), spoken: $("spoken"), latest: $("latest"), fresh: $("new-chat"),
  };
  const state = {
    language: chosenLanguage(), // the page's own words
    replies: "", // the language Angatlo answers her in, any of the eleven; "" until her chat has started
    asked: "", // the language she chose last, until her chat is in it
    first: undefined, // her chat's first line at the last read: null while it is empty, undefined before a read
    last: 0, // the last line shown
    agreed: false, // whether she has agreed to start, which shows her the camera and the mic
    step: 0, // the step her case is on, 1 to 4, and 5 once all four are done (agent/progress.py); 0 before she starts
    online: true,
    quickUntil: 0,
    timer: 0,
    reading: false,
    sending: false,
    outbox: [], // her messages not yet read back from the server, oldest first
    take: null, // the voice note being recorded
    starting: null, // her mic while the phone starts it: { cancelled } until it answers
    noticeTimer: 0,
    pinned: true, // she is at the end of her chat, so new lines, and a smaller chat area, keep the end in view
  };

  // ---------- the page's words, in her language ----------

  function word(key, blanks = {}) {
    const words = PAGE.words[state.language] || PAGE.words[ENGLISH];
    let text = words[key] || PAGE.words[ENGLISH][key] || "";
    for (const [name, value] of Object.entries({ limit: LIMITS.text, ...blanks })) {
      text = text.split(`{${name}}`).join(String(value));
    }
    return text;
  }

  function wordInto(node, key) {
    node.dataset.word = key; // so it changes with the page's language
    node.textContent = word(key);
    return node;
  }

  function showWords() {
    document.documentElement.lang = state.language.slice(0, 2);
    document.querySelectorAll("[data-word]").forEach((node) => { node.textContent = word(node.dataset.word); });
    document.querySelectorAll("[data-word-label]").forEach((node) => {
      node.setAttribute("aria-label", word(node.dataset.wordLabel));
    });
    document.querySelectorAll("[data-word-alt]").forEach((node) => { node.alt = word(node.dataset.wordAlt); });
    document.querySelectorAll(".time[data-at]").forEach((stamp) => { stamp.textContent = timeOf(stamp.dataset.at); });
    markLanguage();
    promptText();
    view.send.setAttribute("aria-label", word("send"));
    showTop();
  }

  function markLanguage() {
    // in her chat, the language she is answered in; on her first screen the page's, which she can change there too
    const current = chatting() && state.replies ? state.replies : state.language;
    document.querySelectorAll("[data-page-language]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.pageLanguage === current));
    });
    view.more.querySelectorAll(".row").forEach((row) => {
      if (row.dataset.language === current) row.setAttribute("aria-current", "true");
      else row.removeAttribute("aria-current");
    });
    nameLanguage($("language-now"), current);
  }

  function nameLanguage(node, code) {
    // a language by its own name, in its own letters, as the list of them has it
    const name = view.more.querySelector(`[data-language="${code}"] .language-name`);
    if (name) [node.lang, node.textContent] = [name.lang, name.textContent];
    return Boolean(name);
  }

  function chatting() {
    return document.body.dataset.view === "chat";
  }

  function showTop() {
    // the line under the name: that she is offline, else her step, else what Angatlo is
    let words = word("subtitle");
    if (!state.online) words = word("offline");
    else if (state.step > STEPS.length) words = word("steps_done");
    else if (state.step > 0) words = word("step_now", { step: state.step, name: word(STEPS[state.step - 1]) });
    view.status.classList.toggle("offline", !state.online);
    if (view.status.textContent === words) return; // a screen reader says each change once
    const [now, name] = words.split(" · "); // a phone shows the step's name just below, so there it is only read aloud
    view.status.textContent = now;
    if (name) view.status.append(make("span", "status-name", ` · ${name}`));
  }

  function chosenLanguage() {
    const kept = remembered(LANGUAGE_KEY);
    if (PAGE.order.includes(kept)) return kept;
    const wanted = navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || ""];
    for (const tag of wanted) {
      const found = PAGE.order.find((code) => code.slice(0, 2) === String(tag).slice(0, 2).toLowerCase());
      if (found) return found;
    }
    return ENGLISH;
  }

  function useLanguage(code) {
    if (!PAGE.order.includes(code)) return;
    state.language = code;
    remember(LANGUAGE_KEY, code);
    showWords();
  }

  function remembered(key) {
    try {
      return localStorage.getItem(key);
    } catch (error) {
      return null;
    }
  }

  function remember(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (error) {
      // a private window keeps nothing: the page still works
    }
  }

  // ---------- her chat, read back from the server ----------

  async function read() {
    if (state.reading || state.sending || !$("cookie-error").hidden) return;
    state.reading = true;
    clearTimeout(state.timer);
    let reloading = false;
    try {
      for (;;) {
        const answer = await fetch(`/chat/lines?after=${state.last}`, { cache: "no-store", ...deadline() });
        if (answer.status === 401) {
          reloading = reloadOnce();
          if (!reloading) showCookieError();
          return;
        }
        if (!answer.ok) throw new Error(`lines: ${answer.status}`);
        const chat = await answer.json();
        if (state.first !== undefined && state.first !== null && chat.first !== state.first) {
          forgetChat(); // her data was deleted, so what the page showed goes too
          continue;
        }
        state.first = chat.first;
        if (chat.first === null) dropDelivered(); // her chat is empty, so what the server took of hers was deleted
        showReplies(chat.language);
        showLines(chat.lines);
        // a screen reader says the lines that come from now on, not her whole chat again each time she opens it
        if (!chat.more) setTimeout(() => view.log.setAttribute("aria-live", "polite"), SAY_MS);
        showAgreed(chat.agreed);
        showStep(chat.step);
        if (!chat.more) break;
      }
      showOnline(true);
      forgetReload();
    } catch (error) {
      showOnline(false);
    } finally {
      state.reading = false;
      showWriting();
      if (!reloading && $("cookie-error").hidden) {
        if (nextToSend()) pump(); else wait();
      }
    }
  }

  function deadline() {
    // a browser too old for this has only its own limit, as before
    return window.AbortSignal && AbortSignal.timeout ? { signal: AbortSignal.timeout(READ_MS) } : {};
  }

  function wait() {
    clearTimeout(state.timer);
    if (document.hidden) return;
    state.timer = setTimeout(read, Date.now() < state.quickUntil ? QUICK_MS : SLOW_MS);
  }

  function choiceIn(line) {
    const choice = line.side === "her" && LANGUAGE_CHOICE.exec((line.text || "").trim());
    return choice ? choice[1] : "";
  }

  function begunIn(lines, change) {
    // her first message tells it if she tapped a language to begin; else, of Hindi and Marathi, the one she left
    const hers = lines.find((line) => line.side === "her");
    const tapped = [...document.querySelectorAll("[data-first]")].find((one) => one.dataset.first === hers.text);
    if (tapped) return tapped.dataset.language;
    return change === "hi-IN" ? "mr-IN" : "hi-IN";
  }

  function showLines(lines) {
    // Hindi and Marathi share their letters, so each line is read in the language her chat had then
    const change = lines.map(choiceIn).find(Boolean);
    if (change && !state.last) chatIn(begunIn(lines, change));
    for (const line of lines) {
      if (line.id <= state.last) continue;
      if (choiceIn(line)) chatIn(choiceIn(line));
      const mine = state.outbox.find((item) => item.line === line.id);
      if (mine) dropFromOutbox(mine); // her own message, now read back
      view.log.append(drawLine(line));
      state.last = line.id;
    }
    chatIn(state.replies);
    showWelcome();
    settleChips();
    if (lines.length) showTimes();
    if (lines.length && state.pinned) scrollDown();
  }

  function showTimes() {
    // lines one side sent one after another in the same minute share one time, under the last of them
    let below = "";
    for (let at = view.log.children.length - 1; at >= 0; at -= 1) {
      const line = view.log.children[at];
      const stamp = line.querySelector(".time");
      const here = stamp ? `${line.dataset.side} ${stamp.textContent}` : "";
      if (stamp) stamp.hidden = here === below;
      below = here;
    }
  }

  function showWriting() {
    // from the moment her newest message is with the server until something answers it, for a minute at most
    const newest = state.outbox[state.outbox.length - 1];
    const last = view.log.lastElementChild;
    const unanswered = newest ? newest.status === "sent" : last !== null && last.dataset.side === "her";
    const show = unanswered && state.online && Date.now() < state.quickUntil;
    if (view.writing.hidden !== show) return; // it is as it should be
    view.writing.hidden = !show;
    if (show) say(word("writing"));
    if (show && state.pinned) scrollDown();
  }

  function forgetChat() {
    sheets.closePicture();
    stopRecording(false);
    view.log.replaceChildren();
    state.first = undefined;
    state.last = 0;
    dropDelivered(); // they were in the deleted chat
  }

  function dropDelivered() {
    state.outbox.filter((item) => item.line !== null).forEach(dropFromOutbox);
  }

  function showWelcome() {
    // her first screen shows while her chat is empty, and gives way as soon as she has sent something. It also shows
    // when her chat could not be read at all: she can still choose a language, and what she has comes back with the line
    const unread = state.first === undefined && !state.online;
    const home = (state.first === null || unread) && !view.log.children.length && !state.outbox.length;
    const screen = home ? "welcome" : "chat";
    if (document.body.dataset.view === screen) return;
    if (view.more.open) view.more.close(); // its languages were listed for the other view
    $("loading").hidden = true;
    document.body.dataset.view = screen;
    view.welcome.hidden = !home;
    view.chat.scrollTop = 0;
    view.latest.hidden = true;
    state.pinned = true;
    markLanguage();
    promptText();
  }

  function promptText() {
    const hint = word(view.welcome.hidden ? "type_here" : "greeting");
    view.text.placeholder = hint;
    view.text.setAttribute("aria-label", hint);
  }

  function showAgreed(agreed) {
    state.agreed = Boolean(agreed);
    if (!state.agreed) stopRecording(false);
    view.tools.hidden = !state.agreed || state.take !== null;
  }

  function showReplies(code) {
    const replies = code || "";
    if (replies === state.asked) state.asked = "";
    if (replies === state.replies) return;
    state.replies = replies;
    chatIn(replies);
    markLanguage();
  }

  function showStep(step) {
    state.step = Number.isInteger(step) ? step : 0;
    const firstPhoto = state.agreed && state.step === 1 && !view.log.querySelector('[data-side="her"] .picture'); // not a refused one
    const showTips = firstPhoto && !state.outbox.some((item) => item.kind === "photo");
    if ($("photo-tips").hidden === showTips) {
      $("photo-tips").hidden = !showTips;
      if (state.pinned) scrollDown();
    }
    view.tools.classList.toggle("ask-photo", state.step === 1);
    view.steps.hidden = state.step < 1;
    view.steps.querySelectorAll("[data-step]").forEach((item) => {
      const number = Number(item.dataset.step);
      item.classList.toggle("done", number < state.step);
      if (number === state.step) item.setAttribute("aria-current", "step");
      else item.removeAttribute("aria-current");
    });
    showTop();
  }

  function showOnline(online) {
    state.online = online;
    // If even the first read failed, don't leave a page of loading dots. She can still type and retry.
    if (!online && state.first === undefined) showWelcome();
    showTop();
  }

  function reloadOnce() {
    // her cookie is gone (it lasts 30 days from her last visit): the page brings a new one, once
    try {
      if (sessionStorage.getItem(RELOADED_KEY)) return false;
      sessionStorage.setItem(RELOADED_KEY, "1");
    } catch (error) {
      return false;
    }
    location.reload();
    return true;
  }

  function forgetReload() {
    try {
      sessionStorage.removeItem(RELOADED_KEY);
    } catch (error) {
      // nothing was kept
    }
  }

  function showCookieError() {
    // Keep the Secure cookie requirement. A second 401 after a reload needs her attention,
    // rather than another automatic retry or a form that cannot receive her reply.
    stopRecording(false);
    sheets.closePicture();
    document.querySelectorAll("dialog[open]").forEach((sheet) => sheet.close()); // one left open would cover the button
    document.body.dataset.view = "blocked";
    $("loading").hidden = true;
    view.welcome.hidden = true;
    $("cookie-error").hidden = false;
    $("cookie-retry").focus();
  }

  // ---------- drawing a line ----------

  function drawLine(line) {
    const side = SIDES.includes(line.side) ? line.side : "angatlo";
    const node = make("li", `line line-${side}`);
    node.dataset.side = side;
    node.dataset.tapped = line.tapped || "";
    const bubble = node.appendChild(make("div", "bubble"));
    if (side === "helper") bubble.append(wordInto(make("p", "who"), "helper_name"));
    if (MEDIA.test(line.file || "")) drawFile(line, side, bubble);
    if (line.text) bubble.append(drawWords(line.text, side));
    if (line.buttons && line.buttons.length) bubble.append(drawChips(line.buttons));
    const time = timeOf(line.at);
    if (time) {
      const stamp = node.appendChild(make("p", "time", time));
      stamp.dataset.at = line.at; // so it changes with the page's language
    }
    return node;
  }

  function drawWords(text, side) {
    if (side === "angatlo" && !view.log.querySelector(".line-angatlo .words")) {
      const guide = openingGuide(text);
      if (guide) return guide;
    }
    const words = make("p", "words");
    if (side === "her") { // a choice from the menu or the languages shows as its name
      const command = COMMANDS[text.trim()];
      if (command) return wordInto(words, command);
      const choice = LANGUAGE_CHOICE.exec(text.trim());
      if (choice && nameLanguage(words, choice[1])) return words;
    }
    return write(words, text, side === "angatlo");
  }

  function drawFile(line, side, bubble) {
    const type = line.type || "";
    if (type.startsWith("image/")) {
      bubble.append(drawPicture(line.file, true, side === "angatlo" ? "draft" : "photo_alt"));
      if (side !== "her") bubble.append(link(line.file, "file-link open-full", "open_full"));
    } else if (type.startsWith("audio/")) {
      bubble.append(drawVoice(line.file, "none"));
    } else if (type === "application/pdf") {
      const download = link(line.file, "file-link download", "download_pdf");
      download.removeAttribute("target");
      download.download = "angatlo-label.pdf";
      bubble.append(download);
    }
  }

  function drawPicture(source, opens, description = "photo_alt") {
    const frame = make(opens ? "a" : "div", "picture");
    if (opens) {
      frame.href = source;
      frame.target = "_blank";
      frame.rel = "noopener";
      frame.setAttribute("aria-haspopup", "dialog");
      frame.addEventListener("click", (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        sheets.openPicture(source, description);
      });
    }
    const image = frame.appendChild(make("img"));
    image.loading = "lazy";
    image.decoding = "async";
    image.dataset.wordAlt = description;
    image.alt = word(description);
    image.addEventListener("load", () => {
      if (state.pinned) scrollDown(); // it grew while she was at the end
    }, { once: true });
    image.src = source;
    return frame;
  }

  function drawVoice(source, preload) {
    const audio = make("audio");
    audio.controls = true;
    audio.preload = preload;
    audio.dataset.wordLabel = "voice_note";
    audio.setAttribute("aria-label", word("voice_note"));
    audio.src = source;
    return audio;
  }

  function link(href, className, key) {
    const anchor = wordInto(make("a", className), key);
    anchor.href = href;
    anchor.target = "_blank";
    anchor.rel = "noopener";
    return anchor;
  }

  function drawChips(buttons) {
    const row = make("div", "chips");
    for (const choice of buttons) {
      const chip = row.appendChild(make("button", YES.test(choice.id) ? "chip chip-yes" : "chip", choice.title));
      chip.type = "button";
      chip.dataset.button = choice.id;
      const language = languageOf(choice.title);
      if (language) chip.lang = language;
      chip.addEventListener("click", () => {
        row.querySelectorAll(".chip").forEach((other) => { other.disabled = true; });
        chip.classList.add("chosen");
        send({ kind: "button", button: choice.id, title: choice.title });
      });
    }
    return row;
  }

  function settleChips() {
    // a question takes taps until she answers it: anything of hers after it, sent or on its way. The button she
    // tapped is ticked, by its id, also when she opens her chat again: the same word typed ticks none. A message the
    // server refused for good answers nothing, so the question before it takes taps again
    let tapped = state.outbox.length ? state.outbox[0].button || "" : null; // null while nothing of hers came after it
    const lines = view.log.children;
    for (let at = lines.length - 1; at >= 0; at -= 1) {
      if (lines[at].dataset.side === "her") tapped = lines[at].dataset.tapped;
      else lines[at].querySelectorAll(".chip").forEach((chip) => {
        const chosen = chip.dataset.button === tapped;
        chip.disabled = tapped !== null;
        chip.classList.toggle("chosen", chosen);
        if (chosen) chip.setAttribute("aria-pressed", "true"); // the tick, for a screen reader
        else chip.removeAttribute("aria-pressed");
      });
    }
  }

  function timeOf(at) {
    const when = new Date(at);
    if (!at || Number.isNaN(when.getTime())) return "";
    try {
      return when.toLocaleTimeString(state.language, { hour: "numeric", minute: "2-digit" });
    } catch (error) {
      return when.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    }
  }

  // ---------- her messages out, one at a time ----------

  function send(message) {
    if (message.kind === "photo") $("photo-tips").hidden = true;
    const item = { ...message, id: newId(), status: "waiting", line: null, node: null, preview: "" };
    item.node = drawOutgoing(item);
    state.outbox.push(item);
    view.outbox.append(item.node);
    showWelcome();
    settleChips();
    showWriting();
    scrollDown();
    pump();
  }

  function drawOutgoing(item) {
    const node = make("li", "line line-her");
    node.dataset.side = "her";
    const bubble = node.appendChild(make("div", "bubble"));
    if (item.kind === "text") bubble.append(drawWords(item.text, "her"));
    if (item.kind === "button") bubble.append(drawWords(item.title, "her"));
    if (item.kind === "photo") {
      item.preview = URL.createObjectURL(item.file);
      bubble.append(drawPicture(item.preview, false));
    }
    if (item.kind === "voice") {
      item.preview = URL.createObjectURL(item.blob);
      bubble.append(drawVoice(item.preview, "metadata"));
    }
    node.append(make("div", "status"));
    return node;
  }

  function dropFromOutbox(item) {
    item.node.remove();
    if (item.preview) URL.revokeObjectURL(item.preview);
    state.outbox = state.outbox.filter((other) => other !== item);
  }

  function nextToSend() {
    for (const item of state.outbox) {
      if (item.status === "failed") return null; // the ones after it wait, so her messages stay in order
      if (item.status === "waiting") return item;
    }
    return null;
  }

  async function pump() {
    if (state.sending || state.reading) return; // a read sends when it is done
    const item = nextToSend();
    if (!item) return;
    state.sending = true;
    clearTimeout(state.timer);
    showStatus(item, "sending");
    let failure;
    try {
      failure = await deliver(item);
    } catch (error) {
      failure = { key: "not_sent", again: true }; // no answer: the connection dropped
    }
    state.sending = false;
    state.quickUntil = Date.now() + QUICK_FOR_MS;
    if (failure) refuse(item, failure);
    showWriting();
    if (nextToSend()) pump(); else read();
  }

  async function deliver(item) {
    if (item.kind === "photo" && !item.blob) {
      try {
        item.blob = await shrink(item.file);
      } catch (error) {
        return { key: "not_photo", again: false };
      }
    }
    if (item.kind === "photo" && item.blob.size > LIMITS.photo) return { key: "photo_too_big", again: false };
    if (item.kind === "voice" && item.blob.size > LIMITS.voice) return { key: "voice_failed", again: false };
    const answer = await post(item);
    if (answer.ok) {
      item.line = (await answer.json()).line;
      showStatus(item, "sent");
      if (item.line <= state.last) dropFromOutbox(item); // read back already
      return null;
    }
    if (answer.status === 401) reloadOnce();
    const refusal = await answer.json().catch(() => ({}));
    return failureOf(refusal.error, item.kind);
  }

  function post(item) {
    if (item.kind === "text" || item.kind === "button") {
      const body = item.kind === "text" ? { id: item.id, text: item.text }
        : { id: item.id, button: item.button, title: item.title };
      return fetch(`/chat/${item.kind}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
    }
    return fetch(`/chat/${item.kind}`, {
      method: "POST",
      headers: { "Content-Type": item.blob.type || "application/octet-stream", "X-Angatlo-Message": item.id },
      body: item.blob,
    });
  }

  function failureOf(code, kind) {
    switch (code) {
      case "busy":
      case "too_slow": return { key: "not_sent", again: true }; // her network may do better on another try
      case "limited": return { key: "wait", again: true };
      case "not_yet": return { key: "agree_first", again: false };
      case "too_large": return { key: { text: "too_long", photo: "photo_too_big" }[kind] || "voice_failed", again: false };
      case "not_a_photo": return { key: "not_photo", again: false };
      case "not_a_voice_note": return { key: "voice_failed", again: false };
      case "her_uploads":
      case "full": return { key: "uploads_full", again: false };
      default: return { key: "not_sent", again: !code }; // no refusal of the server's own: worth another try
    }
  }

  function refuse(item, failure) {
    if (item.text !== NEW_CHAT && state.outbox.some((other) => other.text === NEW_CHAT)) {
      dropFromOutbox(item); // it was for the chat she is leaving
      return;
    }
    if (failure.again) {
      showStatus(item, "failed", failure.key);
      say(`${word(failure.key)} ${word("tap_again")}`);
      return;
    }
    // the server will never take this one: it stays in her chat with the reason, out of the next one's way
    state.outbox = state.outbox.filter((other) => other !== item);
    showStatus(item, "dropped", failure.key);
    item.node.dataset.side = "dropped";
    view.log.append(item.node);
    settleChips(); // it answered nothing: the question before it takes taps again
  }

  function showStatus(item, status, key = "") {
    item.status = status;
    item.node.classList.toggle("failed", status === "failed");
    item.node.classList.toggle("dropped", status === "dropped");
    const note = item.node.querySelector(".status");
    note.replaceChildren();
    if (status === "sending") note.append(wordInto(make("span"), "sending"));
    if (status === "dropped") note.append(wordInto(make("span"), key));
    if (status === "failed") {
      const again = note.appendChild(make("button", "again"));
      again.type = "button";
      again.append(wordInto(make("span"), key), wordInto(make("span"), "tap_again"));
      again.addEventListener("click", () => retry(item));
    }
    if (state.pinned) scrollDown(); // her message grew by that line
  }

  function retry(item) {
    if (item.status !== "failed") return;
    showStatus(item, "waiting");
    pump();
  }

  function newId() {
    if (window.crypto && typeof crypto.randomUUID === "function") return crypto.randomUUID();
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  // ---------- photos: drawn the right way up, at most 3072 pixels, as JPEG ----------

  async function shrink(file) {
    const picture = await decode(file);
    try {
      let blob = null;
      for (const side of PHOTO_SIDES) {
        blob = await draw(picture, side);
        if (blob.size <= LIMITS.photo) break; // else smaller; one still too big is refused before it is sent
      }
      return blob;
    } finally {
      if (typeof picture.close === "function") picture.close();
    }
  }

  async function draw(picture, side) {
    const width = picture.naturalWidth || picture.width;
    const height = picture.naturalHeight || picture.height;
    const scale = Math.min(1, side / Math.max(width, height, 1));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", PHOTO_QUALITY));
    canvas.width = 0; // a phone frees the drawing's memory at once
    canvas.height = 0;
    if (!blob) throw new Error("the photo could not be drawn");
    return blob;
  }

  async function decode(file) {
    try {
      return await createImageBitmap(file, { imageOrientation: "from-image" });
    } catch (error) {
      return new Promise((resolve, reject) => { // older browsers: an image, which they turn the right way up
        const url = URL.createObjectURL(file);
        const image = new Image();
        image.onload = () => { URL.revokeObjectURL(url); resolve(image); };
        image.onerror = () => { URL.revokeObjectURL(url); reject(new Error("not a photo")); };
        image.src = url;
      });
    }
  }

  // ---------- voice notes: at most LIMITS.record_seconds, in the phone's own format ----------

  async function record() {
    if (!state.agreed || state.take || state.starting) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      notify("voice_failed");
      return;
    }
    const starting = { cancelled: false };
    state.starting = starting;
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (error) {
      notify(error && (error.name === "NotAllowedError" || error.name === "SecurityError") ? "no_mic" : "voice_failed");
      return;
    } finally {
      state.starting = null;
    }
    if (starting.cancelled) { // she left the page while it started: her mic goes off, and nothing is recorded
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    const type = VOICE_TYPES.find((candidate) => MediaRecorder.isTypeSupported(candidate));
    let recorder;
    try {
      recorder = new MediaRecorder(stream, type ? { mimeType: type } : {});
    } catch (error) {
      stream.getTracks().forEach((track) => track.stop());
      notify("voice_failed");
      return;
    }
    const take = { recorder, stream, chunks: [], keep: false, done: false, ticker: 0, from: Date.now() };
    recorder.addEventListener("dataavailable", (event) => { if (event.data && event.data.size) take.chunks.push(event.data); });
    recorder.addEventListener("stop", () => finishRecording(take));
    try {
      recorder.start();
    } catch (error) {
      stream.getTracks().forEach((track) => track.stop());
      notify("voice_failed");
      return;
    }
    state.take = take;
    showRecording();
    take.endMeter = sheets.levels(stream);
    take.ticker = setInterval(() => (recorded() < LIMITS.record_seconds ? showTimer() : stopRecording(true)), 250);
  }

  function recorded() {
    return state.take ? Math.floor((Date.now() - state.take.from) / 1000) : 0;
  }

  function showTimer() {
    // how long she has spoken, and the longest a voice note can be, where it stops and sends itself
    view.timer.textContent = `${minutes(recorded())} / ${minutes(LIMITS.record_seconds)}`;
  }

  function stopRecording(keep) {
    if (state.starting) state.starting.cancelled = true; // a mic still starting goes off as soon as it starts
    const take = state.take;
    if (!take) return;
    take.keep = keep;
    clearInterval(take.ticker);
    if (take.recorder.state === "inactive") finishRecording(take); else take.recorder.stop();
  }

  function finishRecording(take) {
    if (take.done) return;
    take.done = true;
    clearInterval(take.ticker);
    if (take.endMeter) take.endMeter();
    take.stream.getTracks().forEach((track) => track.stop()); // the phone's mic light goes off
    state.take = null;
    showRecording();
    if (!take.keep) return;
    const blob = new Blob(take.chunks, { type: (take.recorder.mimeType || "audio/webm").split(";")[0] });
    if (!blob.size) {
      notify("voice_failed");
      return;
    }
    send({ kind: "voice", blob });
  }

  function showRecording() {
    const on = state.take !== null;
    const held = view.recording.contains(document.activeElement);
    view.recording.hidden = !on;
    view.write.hidden = on;
    view.tools.hidden = on || !state.agreed;
    if (on) showTimer();
    // the button she used is gone: a keyboard or a screen reader goes on from the one that took its place
    if (on) view.stop.focus({ preventScroll: true });
    else if (held && !view.tools.hidden) view.speak.focus({ preventScroll: true });
  }

  // ---------- small things ----------

  function say(words) {
    // aloud, by a screen reader: the region stays on the page, and is emptied first so the same words count again
    view.spoken.textContent = "";
    setTimeout(() => { view.spoken.textContent = words; }, SAY_MS);
  }

  function notify(key) {
    view.notice.textContent = word(key);
    view.notice.hidden = false;
    say(word(key));
    clearTimeout(state.noticeTimer);
    state.noticeTimer = setTimeout(() => { view.notice.hidden = true; }, NOTICE_MS);
  }

  function nearBottom() {
    return view.chat.scrollHeight - view.chat.scrollTop - view.chat.clientHeight < NEAR_BOTTOM_PX;
  }

  function scrollDown() {
    if (view.welcome.hidden) {
      state.pinned = true;
      view.latest.hidden = true;
      view.chat.scrollTop = view.chat.scrollHeight;
    }
  }

  function showCounter() {
    const used = view.text.value.length;
    view.send.disabled = !view.text.value.trim();
    view.counter.hidden = LIMITS.text - used >= COUNTER_FROM;
    view.counter.textContent = `${used}/${LIMITS.text}`;
  }

  // ---------- her language, and a new chat ----------

  function startIn(button) {
    // a language she tapped: its first message, in its own script, starts her chat in it
    if (view.welcome.hidden) return;
    showReplies(button.dataset.language);
    send({ kind: "text", text: button.dataset.first });
    view.chat.focus({ preventScroll: true }); // the button she tapped is gone from the page
  }

  function changeLanguage(code) {
    // the page's own words change too, or turn to English for a language the page is not written in. In her chat
    // Angatlo then asks her step again in it, and everything she has sent stays (languages.py)
    useLanguage(PAGE.order.includes(code) ? code : ENGLISH);
    if (!chatting() || code === (state.asked || state.replies)) return;
    state.asked = code; // the one she wants now: her chat may still be read in the one before
    send({ kind: "text", text: `/language ${code}` });
  }

  function startAgain() {
    // she said yes: what has not gone yet was for the chat she leaves
    view.fresh.close();
    stopRecording(false);
    state.outbox.filter((item) => item.status !== "sending").forEach(dropFromOutbox);
    state.asked = "";
    send({ kind: "text", text: NEW_CHAT });
  }

  // ---------- what she taps ----------

  view.write.addEventListener("submit", (event) => {
    event.preventDefault();
    const words = view.text.value.trim();
    if (!words) return;
    view.text.value = "";
    showCounter();
    const chosen = LANGUAGE_CHOICE.exec(words);
    if (chosen && chatting()) state.asked = chosen[1]; // typed, it takes the place of the one she chose before
    if (words === NEW_CHAT) view.fresh.showModal(); // typed, it asks her first as well, whichever view shows
    else send({ kind: "text", text: words });
  });
  view.text.addEventListener("input", showCounter);
  view.text.addEventListener("keydown", (event) => {
    // on a laptop, Enter sends and Shift+Enter starts a new line; on a phone, Enter starts a new line
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || !matchMedia("(pointer: fine)").matches) return;
    event.preventDefault();
    view.send.click();
  });
  document.querySelectorAll(".language").forEach((button) => button.addEventListener("click", () => {
    useLanguage(button.dataset.language);
    startIn(button);
  }));
  $("begin").addEventListener("click", () => startIn(document.querySelector(`.language[data-language="${state.language}"]`)));
  $("cookie-retry").addEventListener("click", () => location.reload());
  view.more.querySelectorAll(".row").forEach((button) => button.addEventListener("click", () => {
    view.more.close();
    if (chatting()) changeLanguage(button.dataset.language); else startIn(button);
  }));
  $("new-chat-yes").addEventListener("click", startAgain);
  $("camera").addEventListener("click", () => view.camera.click());
  $("gallery").addEventListener("click", () => view.gallery.click());
  [view.camera, view.gallery].forEach((input) => input.addEventListener("change", () => {
    Array.from(input.files || []).forEach((file) => send({ kind: "photo", file }));
    input.value = ""; // so the same photo can be chosen again
  }));
  $("speak").addEventListener("click", record);
  view.stop.addEventListener("click", () => stopRecording(true));
  $("cancel").addEventListener("click", () => stopRecording(false));
  view.menu.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (button && button.dataset.command) {
      view.menu.close();
      send({ kind: "text", text: button.dataset.command });
    } else if (button && button.dataset.pageLanguage) {
      if (chatting()) view.menu.close(); // her step comes again below, in the language she chose
      changeLanguage(button.dataset.pageLanguage);
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      read();
      return;
    }
    clearTimeout(state.timer);
    stopRecording(false); // a note cut off by another app or the lock screen is not sent half-made
  });
  window.addEventListener("online", read);
  view.latest.addEventListener("click", () => {
    scrollDown();
    view.chat.focus({ preventScroll: true });
  });
  view.chat.addEventListener("scroll", () => {
    if (!view.welcome.hidden) return;
    state.pinned = nearBottom();
    view.latest.hidden = state.pinned;
  }, { passive: true });
  // the camera and mic row, a notice or the phone's keyboard make the chat area smaller
  if ("ResizeObserver" in window) new ResizeObserver(() => { if (state.pinned) scrollDown(); }).observe(view.chat);

  showWords();
  showCounter();
  read();
})();
