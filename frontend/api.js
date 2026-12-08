async function trackerRequest(path, { data, ...options } = {}) {
  let response;
  try {
    response = await fetch(path, {
      ...options,
      ...(data === undefined ? {} : {
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      }),
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error("Couldn’t reach Whence. Check that the local server is running.");
  }

  if (response.status === 204) return null;
  const payload = await response.json().catch(() => null);
  if (response.ok && payload !== null) return payload;

  const detail = payload?.detail;
  const message = Array.isArray(detail)
    ? detail.map((item) => item.msg.replace(/^Value error, /, "")).join(" ")
    : detail;
  const error = new Error(message || "Whence couldn’t complete the request. Please try again.");
  error.status = response.status;
  throw error;
}
