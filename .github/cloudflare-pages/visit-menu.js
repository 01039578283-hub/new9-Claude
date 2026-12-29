// Progressive disclosure: the server always supplies every navigation link.
(() => {
  const nav = document.querySelector("header.nav-wrap .nav");
  const links = nav?.querySelector(".nav-links");
  if (!links || nav.querySelector(".study-toggle")) return;
  const mobile = window.matchMedia("(max-width: 900px)");
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "study-toggle";
  links.id ||= "study-top-links";
  toggle.setAttribute("aria-controls", links.id);
  function setOpen(value) {
    toggle.setAttribute("aria-expanded", String(value));
    toggle.textContent = value ? "닫기" : "메뉴";
  }
  const close = () => { if (toggle.getAttribute("aria-expanded") === "true") setOpen(false); };
  toggle.addEventListener("click", () => setOpen(toggle.getAttribute("aria-expanded") !== "true"));
  nav.addEventListener("keydown", event => {
    if (event.key === "Escape" && toggle.getAttribute("aria-expanded") === "true") {
      close();
      toggle.focus({preventScroll:true});
    }
  });
  links.addEventListener("click", event => { if (event.target.closest("a")) close(); });
  document.addEventListener("pointerdown", event => { if (!nav.contains(event.target)) close(); });
  document.addEventListener("focusin", event => { if (!nav.contains(event.target)) close(); });
  window.addEventListener("pageshow", close);
  mobile.addEventListener?.("change", close);
  setOpen(false);
  links.before(toggle);
})();
