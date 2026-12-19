/* Guardia de sesión del administrador para la interfaz principal.
 *
 * - Si cualquier llamada a la API responde 401 (sesión vencida o revocada),
 *   se recarga la raíz: el backend sirve login.html sin sesión.
 * - Muestra el usuario administrador en la barra lateral y gestiona "Salir".
 */
(function () {
  "use strict";

  const originalFetch = window.fetch.bind(window);

  window.fetch = function (input, init) {
    const target = typeof input === "string" ? input : (input && input.url) || "";
    return originalFetch(input, init).then((response) => {
      if (
        response.status === 401 &&
        target.includes("/api/") &&
        !target.includes("/api/auth/")
      ) {
        window.location.replace("/");
      }
      return response;
    });
  };

  function bindSessionUi() {
    const usernameEl = document.getElementById("admin-username");
    const logoutButton = document.getElementById("admin-logout");

    if (usernameEl) {
      originalFetch("/api/auth/me", {
        credentials: "same-origin",
        cache: "no-store",
      })
        .then((response) => (response.ok ? response.json() : null))
        .then((data) => {
          if (data && data.username) {
            usernameEl.textContent = data.username;
            usernameEl.title = `Sesión de administrador: ${data.username}`;
          }
        })
        .catch(() => {});
    }

    if (logoutButton) {
      logoutButton.addEventListener("click", async () => {
        logoutButton.disabled = true;
        try {
          await originalFetch("/api/auth/logout", {
            method: "POST",
            credentials: "same-origin",
          });
        } catch (error) {
          // Aunque falle la red, se vuelve a la pantalla de acceso.
        }
        window.location.replace("/");
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindSessionUi);
  } else {
    bindSessionUi();
  }
})();
