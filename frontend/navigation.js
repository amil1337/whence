const navbar = document.querySelector(".navbar");
const menuToggle = navbar.querySelector(".nav-toggle");
const navMenu = document.querySelector("#nav-menu");
const mobileNav = matchMedia("(max-width: 52rem)");

function setMenuOpen(open) {
  menuToggle.setAttribute("aria-expanded", String(open));
  menuToggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
}

menuToggle.addEventListener("click", () => {
  setMenuOpen(menuToggle.getAttribute("aria-expanded") !== "true");
});

navMenu.addEventListener("click", (event) => {
  if (!mobileNav.matches || !event.target.closest("a")) return;
  menuToggle.focus({ preventScroll: true });
  setMenuOpen(false);
});

document.addEventListener("click", (event) => {
  if (!navbar.contains(event.target)) setMenuOpen(false);
});

navbar.addEventListener("focusout", (event) => {
  if (event.relatedTarget && !navbar.contains(event.relatedTarget)) setMenuOpen(false);
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && menuToggle.getAttribute("aria-expanded") === "true") {
    setMenuOpen(false);
    menuToggle.focus();
  }
});

mobileNav.addEventListener("change", () => {
  if (mobileNav.matches && navMenu.contains(document.activeElement)) menuToggle.focus();
  if (!mobileNav.matches && document.activeElement === menuToggle) navMenu.querySelector("a").focus();
  setMenuOpen(false);
});

navbar.dataset.menuReady = "";

window.addEventListener("pageshow", (event) => {
  if (event.persisted) window.location.reload();
});
