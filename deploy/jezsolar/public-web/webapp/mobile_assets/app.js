(() => {
  const nav = document.querySelector(".sidebar nav");
  const loginForm = document.querySelector("#otp")?.form;
  if (!nav && !loginForm) return;

  function button(label, css) {
    const element = document.createElement("button");
    element.type = "button";
    element.className = css;
    element.textContent = label;
    return element;
  }

  if (nav) {
    const menu = button("Меню", "app-menu");
    nav.id ||= "station-navigation";
    menu.setAttribute("aria-controls", nav.id);
    menu.setAttribute("aria-expanded", "false");
    nav.before(menu);
    menu.addEventListener("click", () => {
      menu.setAttribute("aria-expanded", String(menu.getAttribute("aria-expanded") !== "true"));
    });
    nav.addEventListener("keydown", event => {
      if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
        menu.setAttribute("aria-expanded", "false");
        menu.focus();
      }
    });
  }

  const network = document.createElement("p");
  network.className = "app-network";
  network.setAttribute("role", "status");
  network.textContent = "Нет сети. Показания станции не обновляются.";
  document.body.prepend(network);
  function showNetwork() {
    network.hidden = navigator.onLine;
    document.body.classList.toggle("app-offline", !navigator.onLine);
  }
  showNetwork();
  window.addEventListener("offline", showNetwork);
  window.addEventListener("online", showNetwork);

  if (!window.isSecureContext) return;
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", {scope: "/"}).catch(error => {
      console.warn("JezSolar: service worker", error);
    });
  }
  const installed = matchMedia("(display-mode: standalone)");
  const install = button("Установить приложение", "app-install");
  if (nav) nav.append(install);
  else loginForm.after(install);
  function reflectMode() {
    install.hidden = installed.matches || navigator.standalone === true;
  }
  reflectMode();
  installed.addEventListener("change", reflectMode);
  let promptEvent = null;
  window.addEventListener("beforeinstallprompt", event => {
    event.preventDefault();
    promptEvent = event;
  });
  window.addEventListener("appinstalled", () => { promptEvent = null; install.hidden = true; });

  function instructions() {
    const dialog = document.createElement("dialog");
    dialog.className = "app-help";
    dialog.setAttribute("aria-labelledby", "app-help-title");
    const title = document.createElement("h2");
    title.id = "app-help-title";
    title.textContent = "Установить JezSolar";
    const steps = document.createElement("p");
    const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) ||
      (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    if (ios) steps.textContent = "В Safari нажмите «Поделиться» → «На экран „Домой“». Если появится переключатель «Открывать как веб-приложение», включите его и нажмите «Добавить».";
    else if (/Android/i.test(navigator.userAgent)) steps.textContent = "В Chrome откройте меню ⋮ → «Добавить на главный экран» → «Установить».";
    else steps.textContent = "В Chrome или Edge откройте меню браузера и выберите установку приложения. На телефоне откройте этот же адрес в Chrome или Safari.";
    const close = button("Закрыть", "");
    dialog.append(title, steps, close);
    document.body.append(dialog);
    close.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => { dialog.remove(); install.focus(); }, {once: true});
    dialog.showModal();
  }

  install.addEventListener("click", async () => {
    const event = promptEvent;
    promptEvent = null;
    if (!event) return instructions();
    try {
      await event.prompt();
      await event.userChoice;
    } catch {
      instructions();
    }
  });
})();
