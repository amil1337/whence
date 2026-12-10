const form = document.querySelector("#auth-form");
const submit = document.querySelector("#auth-submit");
const stepBack = document.querySelector("#auth-step-back");
const formStatus = document.querySelector("#auth-status");
const modesNav = document.querySelector("#auth-modes");
const stepsNav = document.querySelector("#auth-steps");
const stepItems = [...document.querySelectorAll(".auth-step")];
const titleEl = document.querySelector("#auth-title");
const subtitleEl = document.querySelector("#auth-subtitle");

const credentialsPanel = document.querySelector("#auth-panel-credentials");
const fieldsPanel = document.querySelector("#auth-panel-fields");
const verifyPanel = document.querySelector("#auth-panel-verify");

const emailField = document.querySelector("#auth-email-field");
const emailInput = document.querySelector("#auth-email");
const passwordGroup = document.querySelector("#auth-password-group");
const passwordLabel = document.querySelector("#auth-password-label");
const password = document.querySelector("#auth-password");
const passwordToggle = document.querySelector("#auth-password-toggle");
const passwordHint = document.querySelector("#auth-password-hint");
const targetFieldsGroup = document.querySelector("#auth-target-fields");
const fieldsCount = document.querySelector("#auth-fields-count");
const customFieldsInput = document.querySelector("#auth-custom-fields");
const verifyEmailEl = document.querySelector("#auth-verify-email");
const verifyCodeInput = document.querySelector("#auth-verify-code");
const changeEmailBtn = document.querySelector("#auth-change-email");
const resendCodeBtn = document.querySelector("#auth-resend-code");
const forgotLink = document.querySelector("#auth-forgot-link");
const backLink = document.querySelector("#auth-back-link");
const modeLinks = document.querySelectorAll(".auth-modes a");
const registrationFields = form.querySelectorAll("[data-sign-up-only]");

let pending = false;
let signupStep = 1;
let codeSentForEmail = "";
let resendRemaining = 0;
let resendTimer = null;

function currentResetToken() {
  return new URLSearchParams(window.location.search).get("reset")?.trim() || "";
}

function currentMode() {
  const hash = window.location.hash;
  if (hash === "#sign-up") return "sign-up";
  if (hash === "#forgot-password") return "forgot-password";
  if (hash === "#reset-password" || currentResetToken()) return "reset-password";
  return "sign-in";
}

function normalizedEmail() {
  return emailInput.value.trim().toLowerCase();
}

function selectedTargetFields() {
  const picked = [...targetFieldsGroup.querySelectorAll('[data-target-field][aria-pressed="true"]')]
    .map((button) => button.dataset.targetField);
  const custom = customFieldsInput.value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  return [...picked, ...custom];
}

function updateFieldsCount() {
  const count = selectedTargetFields().length;
  fieldsCount.textContent = count === 0 ? "All fields" : `${count} selected`;
}

function setStatus(message = "", tone = "info") {
  formStatus.textContent = message;
  if (message) formStatus.dataset.tone = tone;
  else delete formStatus.dataset.tone;
}

function updateResendButton() {
  if (resendRemaining > 0) {
    resendCodeBtn.textContent = `Resend in ${resendRemaining}s`;
    resendCodeBtn.disabled = true;
  } else {
    resendCodeBtn.textContent = "Resend code";
    resendCodeBtn.disabled = pending;
  }
}

function startResendCooldown(seconds = 30) {
  if (resendTimer) clearInterval(resendTimer);
  resendRemaining = Math.max(0, Math.floor(seconds));
  updateResendButton();
  if (resendRemaining <= 0) return;
  resendTimer = setInterval(() => {
    resendRemaining = Math.max(0, resendRemaining - 1);
    updateResendButton();
    if (resendRemaining <= 0) {
      clearInterval(resendTimer);
      resendTimer = null;
    }
  }, 1000);
}

function viewMetadata(mode) {
  if (mode === "sign-up") {
    if (signupStep === 1) {
      return {
        pageTitle: "Sign up · Whence",
        heading: "Create your account",
        subtitle: "Enter your details to get started.",
        submitLabel: "Continue",
      };
    }
    if (signupStep === 2) {
      const canReuseCode = codeSentForEmail && codeSentForEmail === normalizedEmail() && resendRemaining > 0;
      return {
        pageTitle: "Choose fields · Whence",
        heading: "Choose your internship fields",
        subtitle: "We'll prioritize matching roles when scanning career pages.",
        submitLabel: canReuseCode ? "Continue to verify" : "Send verification code",
      };
    }
    return {
      pageTitle: "Verify email · Whence",
      heading: "Verify your email",
      subtitle: "Enter the 6-digit code we sent to your inbox to create your account.",
      submitLabel: "Verify & create account",
    };
  }
  if (mode === "forgot-password") {
    return {
      pageTitle: "Reset password · Whence",
      heading: "Reset password",
      subtitle: "We'll email you a link to choose a new password.",
      submitLabel: "Send reset link",
    };
  }
  if (mode === "reset-password") {
    return {
      pageTitle: "New password · Whence",
      heading: "Choose a new password",
      subtitle: "Set a fresh password for your Whence account.",
      submitLabel: "Update password",
    };
  }
  return {
    pageTitle: "Sign in · Whence",
    heading: "Welcome back",
    subtitle: "Sign in to your internship tracker.",
    submitLabel: "Sign in",
  };
}

function updateMode(keepStatus = false) {
  const mode = currentMode();
  const signingUp = mode === "sign-up";
  if (!signingUp) signupStep = 1;
  const step1 = signingUp && signupStep === 1;
  const step2 = signingUp && signupStep === 2;
  const step3 = signingUp && signupStep === 3;
  const forgot = mode === "forgot-password";
  const resetting = mode === "reset-password";
  const recovery = forgot || resetting;
  const hasResetToken = !!currentResetToken();

  const meta = viewMetadata(mode);
  document.title = meta.pageTitle;
  titleEl.textContent = meta.heading;
  subtitleEl.textContent = meta.subtitle;

  modesNav.hidden = recovery || step2 || step3;
  stepsNav.hidden = !signingUp;
  for (const item of stepItems) {
    const stepNum = Number(item.dataset.step);
    item.dataset.state = stepNum < signupStep ? "done" : stepNum === signupStep ? "active" : "upcoming";
  }

  const showCredentials = !step2 && !step3;
  credentialsPanel.hidden = !showCredentials;

  const showEmail = showCredentials && !resetting;
  emailField.hidden = !showEmail;
  emailInput.disabled = !showEmail;
  emailInput.required = showEmail;

  const showPassword = showCredentials && !forgot;
  passwordGroup.hidden = !showPassword;
  password.disabled = !showPassword;
  password.required = showPassword;
  passwordLabel.textContent = resetting ? "New password" : "Password";
  password.autocomplete = signingUp || resetting ? "new-password" : "current-password";
  password.minLength = signingUp || resetting ? 8 : 1;
  password.type = "password";
  passwordToggle.textContent = "Show";
  passwordHint.hidden = !(showPassword && (signingUp || resetting));

  if (showPassword && (signingUp || resetting)) password.setAttribute("aria-describedby", "auth-password-hint");
  else password.removeAttribute("aria-describedby");

  for (const field of registrationFields) {
    field.hidden = !step1;
    for (const input of field.querySelectorAll("input")) input.disabled = !step1;
  }

  fieldsPanel.hidden = !step2;
  customFieldsInput.disabled = !step2;
  if (step2) updateFieldsCount();

  verifyPanel.hidden = !step3;
  verifyCodeInput.disabled = !step3;
  verifyCodeInput.required = step3;
  verifyEmailEl.textContent = emailInput.value.trim();
  changeEmailBtn.disabled = pending;
  updateResendButton();

  stepBack.hidden = !(step2 || step3);
  stepBack.disabled = pending;
  forgotLink.hidden = mode !== "sign-in";
  backLink.hidden = !recovery;

  for (const link of modeLinks) {
    if (link.hash === (signingUp ? "#sign-up" : "#sign-in")) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  }

  submit.textContent = pending ? "Please wait…" : meta.submitLabel;
  submit.classList.toggle("is-loading", pending);
  submit.disabled = pending || (resetting && !hasResetToken);
  if (!keepStatus) {
    if (resetting && !hasResetToken) {
      setStatus("Open the password reset link from your email to continue.", "info");
    } else {
      setStatus("");
    }
  }
}

async function requestVerificationCode() {
  return trackerRequest("/api/auth/signup/request-code", {
    method: "POST",
    data: {
      email: emailInput.value,
      first_name: form.elements.first_name.value,
    },
  });
}

targetFieldsGroup.addEventListener("click", (event) => {
  const button = event.target.closest("[data-target-field]");
  if (!button || pending) return;
  button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true"));
  updateFieldsCount();
});

customFieldsInput.addEventListener("input", updateFieldsCount);

verifyCodeInput.addEventListener("input", () => {
  const cleaned = verifyCodeInput.value.replace(/\D+/g, "").slice(0, 6);
  if (verifyCodeInput.value !== cleaned) verifyCodeInput.value = cleaned;
});

stepBack.addEventListener("click", () => {
  if (pending) return;
  signupStep = Math.max(1, signupStep - 1);
  updateMode();
  const focusTarget = signupStep === 2
    ? targetFieldsGroup.querySelector("button")
    : form.querySelector("input:not(:disabled)");
  focusTarget?.focus({ preventScroll: true });
});

changeEmailBtn.addEventListener("click", () => {
  if (pending) return;
  signupStep = 1;
  updateMode();
  emailInput.focus({ preventScroll: true });
});

resendCodeBtn.addEventListener("click", async () => {
  if (pending || resendRemaining > 0) return;
  pending = true;
  updateMode(true);
  setStatus("");
  try {
    const result = await requestVerificationCode();
    codeSentForEmail = normalizedEmail();
    pending = false;
    startResendCooldown(result?.cooldown_seconds || 30);
    updateMode(true);
    setStatus("A new 6-digit code was sent to your email.", "success");
    verifyCodeInput.focus({ preventScroll: true });
  } catch (error) {
    pending = false;
    updateMode(true);
    setStatus(error.message, "error");
  }
});

passwordToggle.addEventListener("click", () => {
  const reveal = password.type === "password";
  password.type = reveal ? "text" : "password";
  passwordToggle.textContent = reveal ? "Hide" : "Show";
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (pending) return;
  const mode = currentMode();

  if (mode === "sign-up" && signupStep === 1) {
    if (!form.reportValidity()) return;
    signupStep = 2;
    updateMode();
    targetFieldsGroup.querySelector("button")?.focus({ preventScroll: true });
    return;
  }

  if (mode === "sign-up" && signupStep === 2) {
    if (codeSentForEmail && codeSentForEmail === normalizedEmail() && resendRemaining > 0) {
      signupStep = 3;
      updateMode();
      verifyCodeInput.focus({ preventScroll: true });
      return;
    }
    pending = true;
    updateMode(true);
    setStatus("");
    try {
      const result = await requestVerificationCode();
      codeSentForEmail = normalizedEmail();
      verifyCodeInput.value = "";
      pending = false;
      signupStep = 3;
      startResendCooldown(result?.cooldown_seconds || 30);
      updateMode(true);
      setStatus(result?.message || "We sent a 6-digit verification code to your email.", "success");
      verifyCodeInput.focus({ preventScroll: true });
    } catch (error) {
      pending = false;
      updateMode(true);
      setStatus(error.message, "error");
    }
    return;
  }

  if (!form.reportValidity()) return;

  const data = Object.fromEntries(new FormData(form));
  pending = true;
  updateMode(true);
  setStatus("");

  try {
    if (mode === "forgot-password") {
      const result = await trackerRequest("/api/auth/forgot-password", {
        method: "POST",
        data: { email: data.email },
      });
      pending = false;
      updateMode(true);
      setStatus(result?.message || "If an account exists for that email, we sent a password reset link.", "success");
      return;
    }
    if (mode === "reset-password") {
      const result = await trackerRequest("/api/auth/reset-password", {
        method: "POST",
        data: { token: currentResetToken(), password: data.password },
      });
      pending = false;
      password.value = "";
      window.history.replaceState(null, "", "/auth.html#sign-in");
      updateMode(true);
      setStatus(result?.message || "Your password has been updated. Sign in with your new password.", "success");
      emailInput.focus({ preventScroll: true });
      return;
    }
    if (mode === "sign-up") {
      await trackerRequest("/api/auth/signup", {
        method: "POST",
        data: {
          first_name: form.elements.first_name.value,
          last_name: form.elements.last_name.value,
          email: emailInput.value,
          password: password.value,
          target_fields: selectedTargetFields(),
          verification_code: verifyCodeInput.value,
        },
      });
      window.location.replace("/dashboard");
      return;
    }
    await trackerRequest("/api/auth/login", { method: "POST", data });
    window.location.replace("/dashboard");
  } catch (error) {
    pending = false;
    updateMode(true);
    setStatus(error.message, "error");
    if (mode === "sign-up" && signupStep === 3) {
      verifyCodeInput.focus({ preventScroll: true });
    }
  }
});

form.addEventListener("input", () => {
  if (formStatus.dataset.tone === "error") setStatus("");
});

window.addEventListener("hashchange", () => {
  signupStep = 1;
  if (window.location.hash !== "#reset-password" && currentResetToken()) {
    window.history.replaceState(null, "", "/auth.html" + (window.location.hash || "#sign-in"));
  }
  updateMode();
  form.querySelector("input:not(:disabled)")?.focus({ preventScroll: true });
});

updateMode();
passwordToggle.hidden = false;

window.addEventListener("pageshow", (event) => {
  if (event.persisted) window.location.reload();
});
