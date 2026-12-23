"use strict";

(() => {
  const telegram = window.Telegram?.WebApp || null;
  const form = document.getElementById("download-form");
  const urlInput = document.getElementById("video-url");
  const submitButton = document.getElementById("submit-button");
  const deviceSaveButton = document.getElementById("device-save-button");
  const pasteButton = document.getElementById("paste-button");
  const clearButton = document.getElementById("clear-button");
  const status = document.getElementById("status");
  const selectionSummary = document.getElementById("selection-summary");
  const deviceDownloadApi = document
    .querySelector('meta[name="device-download-api"]')
    ?.content.trim();
  const youtubeHosts = new Set(["youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"]);
  const qualityNames = {
    "360": "360p · Tez va ixcham",
    "480": "480p · Standart sifat",
    "720": "720p · Tavsiya etiladi",
    "1080": "1080p · Yuqori aniqlik",
    max: "Maksimal sifat",
    "50mb": "50 MB gacha",
    audio: "MP3 audio",
  };
  let submitted = false;

  function showStatus(message, kind = "") {
    status.textContent = message;
    status.classList.toggle("error", kind === "error");
    status.classList.toggle("success", kind === "success");
  }

  function parseVideoUrl(value) {
    let url;
    try {
      url = new URL(value.trim());
    } catch {
      return null;
    }

    const host = url.hostname.toLowerCase();
    if (
      !youtubeHosts.has(host) ||
      !["http:", "https:"].includes(url.protocol) ||
      url.username ||
      url.password ||
      url.port
    ) {
      return null;
    }

    const pathParts = url.pathname.split("/").filter(Boolean);
    const hasVideoId = host === "youtu.be"
      ? Boolean(pathParts[0])
      : (url.pathname === "/watch" && Boolean(url.searchParams.get("v"))) ||
        ["shorts", "embed", "live", "v"].includes(pathParts[0]) && Boolean(pathParts[1]);

    return hasVideoId ? url : null;
  }

  function updateUrlControls() {
    const hasValue = Boolean(urlInput.value.trim());
    clearButton.hidden = !hasValue;
    if (!hasValue) {
      urlInput.removeAttribute("aria-invalid");
      if (submitted) showStatus("");
      return;
    }

    if (parseVideoUrl(urlInput.value)) {
      urlInput.removeAttribute("aria-invalid");
      if (submitted) showStatus("YouTube video havolasi tayyor.", "success");
    } else if (submitted) {
      urlInput.setAttribute("aria-invalid", "true");
      showStatus("YouTube video havolasini to‘g‘ri kiriting.", "error");
    }
  }

  function updateQualitySummary() {
    const selected = form.querySelector('input[name="quality"]:checked');
    selectionSummary.textContent = `Tanlangan format: ${qualityNames[selected.value]}`;
  }

  function hapticFeedback() {
    try {
      telegram?.HapticFeedback?.selectionChanged();
    } catch {
      // Haptics are optional and may be unavailable in older Telegram clients.
    }
  }

  async function readClipboard() {
    if (telegram?.readTextFromClipboard) {
      return new Promise((resolve) => telegram.readTextFromClipboard(resolve));
    }
    if (navigator.clipboard?.readText) return navigator.clipboard.readText();
    throw new Error("Clipboard ruxsati mavjud emas.");
  }

  if (telegram) {
    telegram.ready();
    telegram.expand();
    try {
      telegram.setHeaderColor?.("#0c0e18");
      telegram.setBackgroundColor?.("#0c0e18");
    } catch {
      // Color controls are optional across Telegram client versions.
    }
  } else {
    showStatus("So‘rov yuborish uchun Mini App’ni Telegram ichidan oching.", "error");
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submitted = true;
    const parsedUrl = parseVideoUrl(urlInput.value);
    if (!parsedUrl) {
      urlInput.setAttribute("aria-invalid", "true");
      showStatus("Video havolasini tekshiring. YouTube video, Shorts yoki live havolasini kiriting.", "error");
      urlInput.focus();
      return;
    }
    if (!telegram?.sendData) {
      showStatus("So‘rov yuborish uchun Mini App’ni Telegram ichidan oching.", "error");
      return;
    }

    const quality = form.querySelector('input[name="quality"]:checked').value;
    submitButton.disabled = true;
    submitButton.textContent = "Yuborilmoqda...";
    showStatus("So‘rov botga yuborilmoqda...", "success");
    hapticFeedback();
    try {
      telegram.sendData(JSON.stringify({ url: parsedUrl.href, quality }));
    } catch {
      submitButton.disabled = false;
      submitButton.textContent = "Telegram botga yuborish";
      showStatus("So‘rov yuborilmadi. Mini App’ni qayta ochib urinib ko‘ring.", "error");
    }
  });

  deviceSaveButton.addEventListener("click", () => {
    submitted = true;
    const parsedUrl = parseVideoUrl(urlInput.value);
    if (!parsedUrl) {
      urlInput.setAttribute("aria-invalid", "true");
      showStatus("Video havolasini tekshiring. YouTube video, Shorts yoki live havolasini kiriting.", "error");
      urlInput.focus();
      return;
    }
    if (!telegram?.initData) {
      showStatus("Qurilmaga saqlash uchun Mini App’ni Telegram ichidan oching.", "error");
      return;
    }

    let endpoint;
    try {
      const baseUrl = new URL(deviceDownloadApi);
      if (baseUrl.protocol !== "https:") throw new Error("HTTPS kerak");
      endpoint = new URL("download", `${baseUrl.href.replace(/\/+$/, "")}/`);
    } catch {
      showStatus("Qurilmaga saqlash serveri hali sozlanmagan.", "error");
      return;
    }

    const quality = form.querySelector('input[name="quality"]:checked').value;
    const downloadForm = document.createElement("form");
    downloadForm.method = "post";
    downloadForm.action = endpoint.href;
    downloadForm.target = "_blank";
    for (const [name, value] of Object.entries({
      url: parsedUrl.href,
      quality,
      init_data: telegram.initData,
    })) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      input.value = value;
      downloadForm.append(input);
    }
    document.body.append(downloadForm);
    downloadForm.submit();
    downloadForm.remove();
    showStatus("Fayl qurilmaga yuklash uchun tayyorlanmoqda.", "success");
    hapticFeedback();
  });

  urlInput.addEventListener("input", updateUrlControls);
  form.querySelectorAll('input[name="quality"]').forEach((input) => {
    input.addEventListener("change", () => {
      updateQualitySummary();
      hapticFeedback();
    });
  });

  pasteButton.addEventListener("click", async () => {
    try {
      const clipboardText = await readClipboard();
      if (!clipboardText) {
        showStatus("Clipboard bo‘sh.", "error");
        return;
      }
      urlInput.value = clipboardText.trim();
      submitted = true;
      updateUrlControls();
      if (!parseVideoUrl(urlInput.value)) {
        urlInput.setAttribute("aria-invalid", "true");
        showStatus("Clipboard’dagi matn YouTube video havolasi emas.", "error");
      }
      urlInput.focus();
    } catch {
      showStatus("Clipboard’dan o‘qib bo‘lmadi. Havolani qo‘lda joylashtiring.", "error");
    }
  });

  clearButton.addEventListener("click", () => {
    urlInput.value = "";
    submitted = false;
    updateUrlControls();
    urlInput.focus();
  });

  updateQualitySummary();
})();