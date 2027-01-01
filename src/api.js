const BASE_URL = import.meta.env?.VITE_API_URL || "";
const DEFAULT_TIMEOUT_MS = 150_000;

export function errorMessage(detail) {
  // FastAPI sends a string for its own errors and a list for validation errors.
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail) && typeof detail[0]?.msg === "string") return detail[0].msg;
  return "Request failed. Make sure the CodeAtlas backend is running.";
}

async function request(path, options = {}, timeoutMs = DEFAULT_TIMEOUT_MS) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const res = await fetch(`${BASE_URL}${path}`, {
      ...options,
      signal: controller.signal,
    });

    if (!res.ok) {
      const body = await res.json().catch(() => null);
      throw new Error(errorMessage(body?.detail));
    }

    return await res.json();
  } catch (error) {
    if (error?.name === "AbortError") {
      throw new Error("The analysis request timed out. Try a smaller repository.");
    }
    if (error instanceof TypeError) {
      throw new Error("Could not reach the CodeAtlas backend. Make sure it is running.");
    }
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

export async function uploadRepo(file) {
  const formData = new FormData();
  formData.append("file", file);
  return request("/api/upload", {
    method: "POST",
    body: formData,
  });
}

export async function uploadGithubUrl(url) {
  return request("/api/upload/github", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ github_url: url }),
  });
}

export async function getAnalysis(sessionId) {
  return request(`/api/analysis/${encodeURIComponent(sessionId)}`);
}
