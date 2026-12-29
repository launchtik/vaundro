// Remembers the language a visitor picks with the EN / KO button, so vaundro.com/ opens in it next time
// (the script on the English home reads it). localStorage only: no cookie, nothing sent anywhere.
document.addEventListener("click", (e) => {
  const a = e.target.closest(".lang-switch a[hreflang]");
  if (a) try { localStorage.setItem("vaundro-lang", a.getAttribute("hreflang")); } catch (_) {}
});
