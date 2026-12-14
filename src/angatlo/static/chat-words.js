/* How the chat page writes words onto itself (chat.js uses it). Each line of a message says which language it is
   in, so that its letters get the room they need and a screen reader its voice; and the three counts of a label
   check are drawn as coloured counts. Everything is text, never markup, and reads the same as it was sent. */
window.AngatloWords = (() => {
  "use strict";

  // each script's letters, by the web's tag for its language; digits and the danda are left out, as scripts share them
  const LETTERS = [
    ["en", /[A-Za-z]/g], ["hi", /[\u0900-\u0963\u0971-\u097f]/g], ["bn", /[\u0980-\u09e3]/g],
    ["pa", /[\u0a01-\u0a5e\u0a70-\u0a75]/g], ["gu", /[\u0a81-\u0ae3]/g], ["or", /[\u0b01-\u0b63\u0b71]/g],
    ["ta", /[\u0b82-\u0bd7]/g], ["te", /[\u0c00-\u0c63]/g], ["kn", /[\u0c80-\u0ce3]/g],
    ["ml", /[\u0d00-\u0d63\u0d7a-\u0d7f]/g],
  ];
  // "Fine: 10. Missing: 3. Not clear: 2." in any language: each a name, its colon, its number and its full stop.
  // Each part has a limit, so looking for them in a long message takes no longer than its length does.
  const COUNTS = new RegExp("([^.,;:\u0964?!\n]{1,60})(:\\s{0,3})(\\d{1,4})([.,;\u0964]?\\s{0,3})".repeat(3));
  const COUNT_KINDS = ["fine", "missing", "unclear"];

  let devanagari = "hi"; // Hindi and Marathi share their letters: her chat's language says which of them she reads

  function chatIn(code) {
    devanagari = code === "mr-IN" ? "mr" : "hi";
  }

  function make(tag, className = "", text = null) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== null) node.textContent = text;
    return node;
  }

  function languageOf(text) {
    // the language most of its letters are in; "" for a number or a photo's name
    let found = "";
    let most = 0;
    for (const [language, letters] of LETTERS) {
      const count = (text.match(letters) || []).length;
      if (count > most) [found, most] = [language, count];
    }
    return found === "hi" ? devanagari : found;
  }

  function write(words, text, counted) {
    // `counted`: it is Angatlo's, so it may be what a check of her label found
    const language = languageOf(text);
    if (language) words.lang = language;
    const counts = counted ? countsIn(text) : null;
    if (!counts) return linesInto(words, text);
    linesInto(words, text.slice(0, counts.index)).append(drawCounts(counts));
    return linesInto(words, text.slice(counts.index + counts[0].length));
  }

  function linesInto(words, text) {
    text.split("\n").forEach((line, at) => {
      if (at) words.append("\n");
      const language = languageOf(line);
      if (!language || language === words.lang) {
        words.append(line);
        return;
      }
      words.appendChild(make("span", "", line)).lang = language;
    });
    return words;
  }

  function openingGuide(text) {
    // Only fold the four numbered instructions. If the translation changes their structure,
    // show the entire message as usual. Consent always stays in its own visible message.
    const sections = text.split(/\n[ \t]*\n/);
    if (sections.length !== 3 || !sections.every(Boolean)) return null;
    const [intro, how, note] = sections;
    const [title, ...steps] = how.split("\n");
    if (!title || steps.length !== 4 || steps.some((line, i) => !line.startsWith(`${i + 1}. `))) return null;
    const box = make("div", "words opening");
    const language = languageOf(text);
    if (language) box.lang = language;
    linesInto(box.appendChild(make("p")), intro);
    const details = box.appendChild(make("details"));
    linesInto(details.appendChild(make("summary")), title.replace(/:$/, ""));
    const list = details.appendChild(make("ol"));
    for (const line of steps) linesInto(list.appendChild(make("li")), line.slice(3));
    linesInto(details.appendChild(make("p")), note);
    return box;
  }

  function countsIn(text) {
    // only when the three add up to the number of things checked, which is named before them
    const found = COUNTS.exec(text);
    if (!found) return null;
    const total = COUNT_KINDS.reduce((sum, kind, at) => sum + Number(found[at * 4 + 3]), 0);
    const numbers = text.slice(0, found.index).match(/\d+/g) || [];
    return numbers.some((number) => Number(number) === total) ? found : null;
  }

  function drawCounts(found) {
    // the signs between them are not shown, and stay for a screen reader (.gap)
    const row = make("span", "counts");
    COUNT_KINDS.forEach((kind, at) => {
      const [name, colon, number, stop] = found.slice(at * 4 + 1, at * 4 + 5);
      const count = row.appendChild(make("span", Number(number) ? `count count-${kind}` : "count"));
      count.append(name, make("span", "gap", colon), make("span", "amount", number), make("span", "gap", stop));
    });
    return row;
  }

  function minutes(seconds) {
    // 7 as "0:07"
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  }

  return Object.freeze({ make, chatIn, languageOf, write, minutes, openingGuide });
})();
