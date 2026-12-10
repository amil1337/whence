const guideSteps = Array.from(document.querySelectorAll(".guide-steps li"));
const guideExamples = document.querySelectorAll(".guide-example");
const guideAddress = document.querySelector(".guide-stage .guide-address");
const addresses = ["Picking the right link", "Add company", "Companies", "Found roles & alerts"];

guideSteps.forEach((step, index) => {
  const preview = document.createElement("div");
  preview.className = "guide-window guide-mobile-preview";
  preview.setAttribute("aria-hidden", "true");
  preview.inert = true;

  const address = guideAddress.cloneNode(true);
  address.querySelector("strong").textContent = addresses[index];
  const example = guideExamples[index].cloneNode(true);
  example.hidden = false;

  preview.append(address, example);
  step.append(preview);
});

let currentStepIndex = -1;

function showGuideStep(index) {
  if (index === currentStepIndex && guideSteps[index]?.hasAttribute("aria-current")) return;
  currentStepIndex = index;
  guideSteps.forEach((step, position) => {
    if (position === index) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
    guideExamples[position].hidden = position !== index;
  });
  guideAddress.querySelector("strong").textContent = addresses[index];
}

const guide = document.querySelector(".guide");
const guideStage = guide.querySelector(".guide-stage");
const guideNote = guide.querySelector(".guide-note");
const lastGuideStep = guideSteps.at(-1);
const lastGuideParagraph = lastGuideStep.querySelector("p") || lastGuideStep;
const header = document.querySelector("header");
const desktopQuery = window.matchMedia("(width > 48rem)");

function measureGuide() {
  guide.style.setProperty("--guide-header-height", header.offsetHeight + "px");
  guide.style.setProperty("--guide-stage-height", guideStage.offsetHeight + "px");
  guide.style.setProperty("--guide-note-height", guideNote.offsetHeight + "px");
}

function computeGuideStep() {
  const stageTop = parseFloat(getComputedStyle(guideStage).top) || guideStage.getBoundingClientRect().top;
  const stageHeight = guideStage.offsetHeight;
  const activationY = Math.min(window.innerHeight * 0.55, stageTop + stageHeight * 0.5);

  let active = 0;
  for (let index = 0; index < guideSteps.length; index += 1) {
    if (guideSteps[index].getBoundingClientRect().top <= activationY) {
      active = index;
    }
  }

  if (lastGuideParagraph.getBoundingClientRect().bottom <= stageTop + stageHeight + 2) {
    active = guideSteps.length - 1;
  }

  return active;
}

let frameId = 0;

function syncGuideStep() {
  frameId = 0;
  if (!desktopQuery.matches) return;
  showGuideStep(computeGuideStep());
}

function scheduleGuideSync() {
  if (!desktopQuery.matches || frameId) return;
  frameId = window.requestAnimationFrame(syncGuideStep);
}

function handleLayoutChange() {
  if (!desktopQuery.matches) return;
  measureGuide();
  scheduleGuideSync();
}

function applyViewportMode() {
  if (frameId) {
    window.cancelAnimationFrame(frameId);
    frameId = 0;
  }
  if (desktopQuery.matches) {
    measureGuide();
    showGuideStep(computeGuideStep());
  } else {
    currentStepIndex = -1;
    guideSteps.forEach((step) => step.removeAttribute("aria-current"));
  }
}

const resizeObserver = new ResizeObserver(handleLayoutChange);
resizeObserver.observe(header);
resizeObserver.observe(guideStage);
resizeObserver.observe(guideNote);

window.addEventListener("scroll", scheduleGuideSync, { passive: true });
window.addEventListener("resize", handleLayoutChange, { passive: true });
window.addEventListener("load", handleLayoutChange);
desktopQuery.addEventListener("change", applyViewportMode);

applyViewportMode();
