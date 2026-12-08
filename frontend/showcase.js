const landing = document.querySelector(".landing");
const showcase = document.querySelector(".showcase");
const motionPreference = window.matchMedia("(prefers-reduced-motion: reduce)");
const phoneRoles = showcase.querySelector(".phone-overview .mock-roles");
let frame = 0;

const clockOne = showcase.querySelector("#clock-one");
const clockFour = showcase.querySelector("#clock-four");
const topDot = showcase.querySelector(".clock-dot-top");
const bottomDot = showcase.querySelector(".clock-dot-bottom");
const secondNotification = showcase.querySelector(".alert-card--second");
const thirdNotification = showcase.querySelector(".alert-card--third");

const fourthNotification = showcase.querySelector(".alert-card--fourth");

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
  const landingBottom = landing.offsetTop + landing.offsetHeight + parseFloat(getComputedStyle(landing).marginBlockEnd);
  const scrollRange = landingBottom - window.innerHeight;
  const end = scrollRange > 0 ? Math.min(scrollRange, showcase.offsetTop) : showcase.offsetTop;
  const start = end * 0.42;
  const range = end - start;
  const progress = range <= 0
    ? 0
    : Math.min(1, Math.max(0, (window.scrollY - start) / range));
  document.querySelector("header").classList.toggle("has-scrolled", window.scrollY > 12);
  const bounds = showcase.getBoundingClientRect();
  const roleProgress = Math.min(1, Math.max(0, (window.innerHeight - bounds.top) / Math.max(1, window.innerHeight + bounds.height * 0.4)));
  phoneRoles.scrollLeft = motionPreference.matches ? 0 : (phoneRoles.scrollWidth - phoneRoles.clientWidth) * roleProgress;
  updateClock(progress);
  showcase.querySelector(".alert-card").classList.toggle("is-visible", progress > 0.025);
  secondNotification.classList.toggle("is-visible", progress > 0.36);
  thirdNotification.classList.toggle("is-visible", progress > 0.54);
  fourthNotification.classList.toggle("is-visible", progress > 0.72);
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
