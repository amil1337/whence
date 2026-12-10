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

let stableViewportHeight = window.innerHeight;
let lastViewportWidth = window.innerWidth;

function syncViewportHeight() {
  if (window.innerWidth !== lastViewportWidth) {
    lastViewportWidth = window.innerWidth;
    stableViewportHeight = window.innerHeight;
  } else if (window.innerHeight > stableViewportHeight) {
    stableViewportHeight = window.innerHeight;
  }
}

function updateShowcase() {
  frame = 0;
  const scrollY = window.scrollY;
  document.querySelector("header").classList.toggle("has-scrolled", scrollY > 12);

  if (motionPreference.matches) {
    phoneRoles.scrollLeft = 0;
    updateClock(1);
    showcase.querySelector(".alert-card").classList.add("is-visible");
    secondNotification.classList.add("is-visible");
    thirdNotification.classList.add("is-visible");
    fourthNotification.classList.add("is-visible");
    showcase.style.setProperty("--progress", "1");
    return;
  }

  const showcaseTop = showcase.getBoundingClientRect().top + scrollY;
  const start = Math.max(0, showcaseTop - stableViewportHeight * 0.78);
  const end = Math.max(start + 160, showcaseTop - stableViewportHeight * 0.14);
  const progress = Math.min(1, Math.max(0, (scrollY - start) / (end - start)));

  const boundsTop = showcaseTop - scrollY;
  const roleSpan = Math.max(1, stableViewportHeight + showcase.offsetHeight * 0.4);
  const roleProgress = Math.min(1, Math.max(0, (stableViewportHeight - boundsTop) / roleSpan));
  phoneRoles.scrollLeft = (phoneRoles.scrollWidth - phoneRoles.clientWidth) * roleProgress;

  updateClock(progress);
  showcase.querySelector(".alert-card").classList.toggle("is-visible", progress > 0.05);
  secondNotification.classList.toggle("is-visible", progress > 0.34);
  thirdNotification.classList.toggle("is-visible", progress > 0.54);
  fourthNotification.classList.toggle("is-visible", progress > 0.74);
  showcase.style.setProperty("--progress", progress.toFixed(4));
}

function scheduleUpdate() {
  if (!frame) frame = requestAnimationFrame(updateShowcase);
}

window.addEventListener("scroll", scheduleUpdate, { passive: true });
window.addEventListener("resize", () => {
  syncViewportHeight();
  scheduleUpdate();
});
window.addEventListener("pageshow", () => {
  syncViewportHeight();
  scheduleUpdate();
});
motionPreference.addEventListener("change", scheduleUpdate);
document.fonts.ready.then(scheduleUpdate);
updateShowcase();
