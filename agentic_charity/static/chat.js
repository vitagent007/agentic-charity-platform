// The chat works without this file. It only shows the message at once and sends on Enter.
const log = document.getElementById("log"), form = document.getElementById("say"), box = document.getElementById("text");
log.scrollTop = log.scrollHeight;

function bubble(text, kind) {
  const element = document.createElement("div");
  element.className = "msg " + kind;
  element.dir = "auto";
  element.textContent = text;
  log.append(element);
  log.scrollTop = log.scrollHeight;
}

if (form) {
  form.addEventListener("submit", (event) => {
    if (form.dataset.sent) return event.preventDefault();
    form.dataset.sent = "1";
    const button = event.submitter;
    const text = button && button.value && button.name === "text" ? button.value : button && button.name === "skip" ? "Skip" : box.value;
    bubble(text, "me");
    bubble(form.dataset.wait, "bot wait");
    // After the browser has collected the form data, which leaves out disabled controls.
    setTimeout(() => form.querySelectorAll("button, textarea, #text").forEach((e) => { e.disabled = true; }));
  });
  if (box && box.tagName === "TEXTAREA") {
    box.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing && matchMedia("(pointer: fine)").matches) {
        event.preventDefault();
        form.requestSubmit(form.querySelector(".say button"));
      }
    });
  }
}
// Coming back with the browser's Back button must not show a frozen page.
addEventListener("pageshow", (event) => { if (event.persisted) location.reload(); });
