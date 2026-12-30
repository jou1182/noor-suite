// Home shell <-> platform frame bridge (002 T035). Closed message list, exact origin check.
// No message performs a state-changing act: the platform can only ask to go home or set its title.
(function () {
  "use strict";
  var frame = document.getElementById("platform-frame");
  if (!frame) { return; }
  var origin = frame.getAttribute("data-origin");
  var heading = document.querySelector(".platform-page h1");
  var ALLOWED = { "noor:go-home": true, "noor:title": true };
  window.addEventListener("message", function (event) {
    if (event.origin !== origin || event.source !== frame.contentWindow) { return; }
    var data = event.data;
    if (!data || typeof data !== "object" || !ALLOWED[data.type]) { return; }
    if (data.type === "noor:go-home") {
      window.location.assign("/");
    } else if (data.type === "noor:title" && typeof data.title === "string" && heading) {
      heading.textContent = data.title.slice(0, 120);
    }
  });
})();
