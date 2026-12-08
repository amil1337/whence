const showcase = document.querySelector(".showcase");
const motionPreference = window.matchMedia("(prefers-reduced-motion: reduce)");
let frame = 0;

const clockOne = showcase.querySelector("#clock-one");
const clockFour = showcase.querySelector("#clock-four");
const topDot = showcase.querySelector(".clock-dot-top");
const bottomDot = showcase.querySelector(".clock-dot-bottom");
const secondNotification = showcase.querySelector(".alert-card--second");
const thirdNotification = showcase.querySelector(".alert-card--third");

function updateClock(progress) {
  // Move the baseline and crossbar while keeping the stems and dots the same thickness.
  const height = 85 - 30 * progress;
  const crossbar = 61 - 23 * progress;
  clockOne.setAttribute("d", `M10 8 20 0H29V${height}H20.5V9L10 17Z`);
  clockFour.setAttribute("d",
    `M87.5 0H101.5V${crossbar}H106v7h-4.5V${height}H93V${crossbar + 7}H73v-7Z` +
    `M93 10 81 ${crossbar}H93Z`);
  topDot.setAttribute("cy", 24 - 8 * progress);
  bottomDot.setAttribute("cy", crossbar);
}

function updateShowcase() {
  frame = 0;
  const scrollRange = document.documentElement.scrollHeight - window.innerHeight;
  const end = Math.min(scrollRange, showcase.offsetTop);
  const progress = motionPreference.matches || end <= 0
    ? 1
    : Math.min(1, Math.max(0, window.scrollY / end));
  document.querySelector("header").classList.toggle("has-scrolled", window.scrollY > 12);
  updateClock(progress);
  secondNotification.style.opacity = String(progress * (0.9 + 0.1 * progress));
  thirdNotification.style.opacity = String(progress * (0.75 + 0.25 * progress));
  showcase.style.setProperty("--progress", progress.toFixed(4));
}

function scheduleUpdate() {
  if (!frame) frame = requestAnimationFrame(updateShowcase);
}

window.addEventListener("scroll", scheduleUpdate, { passive: true });
window.addEventListener("resize", scheduleUpdate);
window.addEventListener("pageshow", scheduleUpdate);
motionPreference.addEventListener("change", scheduleUpdate);
document.fonts.ready.then(scheduleUpdate);
updateShowcase();
