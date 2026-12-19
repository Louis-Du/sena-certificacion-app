(function () {
  "use strict";

  const form = document.getElementById("auth-form");
  const title = document.getElementById("auth-title");
  const subtitle = document.getElementById("auth-subtitle");
  const usernameInput = document.getElementById("auth-username");
  const passwordInput = document.getElementById("auth-password");
  const confirmField = document.getElementById("auth-confirm-field");
  const confirmInput = document.getElementById("auth-confirm");
  const errorBox = document.getElementById("auth-error");
  const submitButton = document.getElementById("auth-submit");
  const footnote = document.getElementById("auth-footnote");
  const tlsBadge = document.getElementById("auth-tls-badge");
  const tlsText = document.getElementById("auth-tls-text");

  let mode = "login";
  let submitting = false;

  function updateTlsBadge() {
    const secure = window.location.protocol === "https:";
    tlsBadge.classList.toggle("is-insecure", !secure);
    tlsText.textContent = secure
      ? "Conexión cifrada con TLS (HTTPS)"
      : "Conexión sin cifrar (HTTP): use HTTPS para proteger sus credenciales";
  }

  function setError(message) {
    if (!message) {
      errorBox.hidden = true;
      errorBox.textContent = "";
      return;
    }
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  function setMode(nextMode) {
    mode = nextMode === "setup" ? "setup" : "login";
    const isSetup = mode === "setup";
    confirmField.hidden = !isSetup;
    confirmInput.required = isSetup;
    if (isSetup) {
      title.textContent = "Crear cuenta de administrador";
      subtitle.textContent =
        "Es el primer uso en este equipo. Defina el usuario y la contraseña del administrador; la sesión quedará protegida con TLS.";
      submitButton.textContent = "Crear administrador e ingresar";
      passwordInput.autocomplete = "new-password";
      passwordInput.placeholder = "Mínimo 8 caracteres";
      footnote.textContent =
        "La contraseña se almacena con hash Argon2id y la sesión en una cookie HttpOnly + Secure.";
    } else {
      title.textContent = "Acceso de administrador";
      subtitle.textContent =
        "Inicia sesión para cargar, validar y compartir la información de los formularios.";
      submitButton.textContent = "Iniciar sesión";
      passwordInput.autocomplete = "current-password";
      passwordInput.placeholder = "Contraseña";
      footnote.textContent =
        "La sesión se guarda en una cookie segura (HttpOnly + Secure) y el tráfico viaja cifrado con TLS.";
    }
  }

  async function readError(response) {
    try {
      const data = await response.json();
      if (typeof data?.detail === "string") return data.detail;
      if (Array.isArray(data?.detail) && data.detail.length) {
        return data.detail.map((item) => item.msg || String(item)).join(" ");
      }
    } catch (error) {
      // Respuesta sin JSON.
    }
    if (response.status === 429) {
      return "Demasiados intentos fallidos. Espere unos minutos e intente de nuevo.";
    }
    return "No fue posible completar la solicitud.";
  }

  async function loadStatus() {
    try {
      const response = await fetch("/api/auth/status", {
        cache: "no-store",
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error("status");
      const data = await response.json();
      if (data.authenticated) {
        window.location.replace("/");
        return;
      }
      setMode(data.needs_setup ? "setup" : "login");
      if (data.needs_setup) {
        usernameInput.value = "admin";
      }
      usernameInput.focus();
    } catch (error) {
      setMode("login");
      setError("No se pudo consultar el estado del servidor local.");
      usernameInput.focus();
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submitting) return;
    setError("");

    const username = usernameInput.value.trim();
    const password = passwordInput.value;
    if (!username) {
      setError("Ingrese el usuario de administrador.");
      usernameInput.focus();
      return;
    }
    if (!password) {
      setError("Ingrese la contraseña.");
      passwordInput.focus();
      return;
    }
    if (mode === "setup") {
      if (password.length < 8) {
        setError("La contraseña debe tener al menos 8 caracteres.");
        passwordInput.focus();
        return;
      }
      if (password !== confirmInput.value) {
        setError("Las contraseñas no coinciden.");
        confirmInput.focus();
        return;
      }
    }

    submitting = true;
    submitButton.disabled = true;
    const originalLabel = submitButton.textContent;
    submitButton.textContent = mode === "setup" ? "Creando administrador…" : "Verificando…";

    try {
      const endpoint = mode === "setup" ? "/api/auth/setup" : "/api/auth/login";
      const response = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        cache: "no-store",
        body: JSON.stringify({ username, password }),
      });
      if (!response.ok) {
        setError(await readError(response));
        return;
      }
      window.location.replace("/");
    } catch (error) {
      setError("No se pudo conectar con el servidor. Verifique que la aplicación esté activa.");
    } finally {
      submitting = false;
      submitButton.disabled = false;
      submitButton.textContent = originalLabel;
    }
  });

  updateTlsBadge();
  loadStatus();
})();
