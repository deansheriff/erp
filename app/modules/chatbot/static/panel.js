// The chat bot's panel inside Chatwoot (ADR 0038, 16d). Ported from bott's panel.js.
// - Asks Chatwoot (only at its own origin) which conversation is open.
// - Links itself to a person with a one-time code; keeps the bearer and CSRF tokens in
//   sessionStorage (this tab only; no cookies inside Chatwoot's frame).
// - Loads the conversation's view and sends its forms with those tokens.
(function () {
  "use strict";

  var root = document.querySelector("[data-panel]");
  if (!root) return;
  var chatwootOrigin = root.getAttribute("data-chatwoot-origin") || "";
  var KEY = "kx-chatbot-panel";
  var conversationId = null;
  var contactName = "";
  var link = null; // {nonce, code, expires_at, link_url}
  var timer = null;

  function $(selector, scope) {
    return (scope || root).querySelector(selector);
  }

  function stored() {
    try {
      return JSON.parse(sessionStorage.getItem(KEY) || "null");
    } catch (e) {
      return null;
    }
  }

  function store(value) {
    if (value) sessionStorage.setItem(KEY, JSON.stringify(value));
    else sessionStorage.removeItem(KEY);
  }

  function say(text) {
    var box = $("[data-panel-message]");
    box.textContent = text || "";
    box.classList.toggle("hidden", !text);
  }

  function headers(extra) {
    var session = stored() || {};
    var out = { Authorization: "Bearer " + (session.token || ""), "X-Panel-CSRF": session.csrf || "" };
    Object.keys(extra || {}).forEach(function (k) { out[k] = extra[k]; });
    return out;
  }

  function form(data) {
    var body = new URLSearchParams();
    Object.keys(data).forEach(function (k) { body.append(k, data[k]); });
    return body;
  }

  // ------------------------------------------------------------ linking

  function showLink() {
    $("[data-panel-link]").classList.remove("hidden");
    $("[data-panel-view]").innerHTML = "";
    $("[data-panel-wait]").classList.add("hidden");
    if (!link) newCode();
  }

  function countdown() {
    clearInterval(timer);
    timer = setInterval(function () {
      if (!link) return;
      var left = Math.max(0, Math.round((new Date(link.expires_at) - new Date()) / 1000));
      $("[data-panel-expires]").textContent = left
        ? "Expires in " + Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0")
        : "This code has expired. Ask for a new one.";
    }, 1000);
  }

  function newCode() {
    fetch("/chatbot/panel/api/link", { method: "POST" })
      .then(function (r) { return r.json().then(function (d) { return [r.ok, d]; }); })
      .then(function (pair) {
        if (!pair[0]) return say(pair[1].error || "Couldn't get a code.");
        link = pair[1];
        $("[data-panel-code]").textContent = link.code;
        $("[data-panel-open]").href = link.link_url;
        countdown();
      });
  }

  function claim() {
    if (!link) return;
    fetch("/chatbot/panel/api/claim", { method: "POST", body: form({ nonce: link.nonce }) })
      .then(function (r) { return r.json().then(function (d) { return [r.status, d]; }); })
      .then(function (pair) {
        if (pair[0] === 202) return say("Not confirmed yet. Confirm the code on the link page, then try again.");
        if (pair[0] !== 200) { link = null; say(pair[1].error || "Ask for a new code."); return newCode(); }
        store({ token: pair[1].token, csrf: pair[1].csrf });
        link = null;
        clearInterval(timer);
        say("");
        $("[data-panel-link]").classList.add("hidden");
        load();
      });
  }

  // ------------------------------------------------------------ the conversation

  function show(html) {
    var view = $("[data-panel-view]");
    view.innerHTML = html;
    $("[data-panel-wait]").classList.add("hidden");
  }

  function failed(response) {
    if (response.status === 401) {
      store(null);
      return showLink();
    }
    return response.json().then(function (d) { say(d.error || "Something went wrong."); }, function () {
      say("Something went wrong.");
    });
  }

  function load() {
    if (!stored()) return showLink();
    if (!conversationId) return;
    var url = "/chatbot/panel/api/conversations/" + conversationId + "?contact=" + encodeURIComponent(contactName);
    fetch(url, { headers: headers() }).then(function (r) {
      if (!r.ok) return failed(r);
      return r.text().then(show);
    });
  }

  function post(action, data) {
    return fetch("/chatbot/panel/api/conversations/" + conversationId + "/" + action, {
      method: "POST",
      headers: headers(),
      body: form(data || {}),
    });
  }

  root.addEventListener("submit", function (event) {
    var target = event.target;
    var action = target.getAttribute && target.getAttribute("data-panel-form");
    if (!action) return;
    event.preventDefault();
    var button = event.submitter || target.querySelector("[type=submit]");
    var question = button && button.getAttribute("data-confirm");
    if (question && !window.confirm(question)) return;
    var data = {};
    new FormData(target).forEach(function (value, key) { data[key] = value; });
    post(action, data).then(function (r) {
      if (r.status === 401) return failed(r);
      if (r.headers.get("content-type") && r.headers.get("content-type").indexOf("text/html") === 0) {
        return r.text().then(show);
      }
      return failed(r);
    });
  });

  root.addEventListener("click", function (event) {
    var el = event.target.closest ? event.target.closest("button, a") : null;
    if (!el) return;
    if (el.hasAttribute("data-panel-new")) { link = null; return newCode(); }
    if (el.hasAttribute("data-panel-claim")) return claim();
    if (el.hasAttribute("data-panel-copy") && link) return copy(link.code);
    if (el.hasAttribute("data-panel-copy-draft")) return copy($("[data-panel-draft-text]").value);
    if (el.hasAttribute("data-panel-logout")) {
      fetch("/chatbot/panel/api/logout", { method: "POST", headers: headers() }).then(function () {
        store(null);
        showLink();
      });
      return;
    }
    if (el.hasAttribute("data-panel-draft")) {
      el.disabled = true;
      say("Drafting from the knowledge…");
      post("draft").then(function (r) {
        el.disabled = false;
        if (!r.ok) return failed(r);
        return r.json().then(function (d) { say(""); $("[data-panel-draft-text]").value = d.draft; });
      });
      return;
    }
    var lang = el.getAttribute("data-panel-translate-draft");
    if (lang) return translate($("[data-panel-draft-text]").value, lang, function (text) {
      $("[data-panel-draft-text]").value = text;
    });
    lang = el.getAttribute("data-panel-translate-last");
    if (lang) {
      var last = root.querySelectorAll("[data-last-incoming] [data-text]");
      var text = last.length ? last[last.length - 1].textContent : "";
      return translate(text, lang, function (out) {
        var box = $("[data-panel-translation]");
        box.textContent = out;
        box.classList.remove("hidden");
      });
    }
  });

  function translate(text, target, done) {
    if (!text) return say("There's nothing to translate.");
    post("translate", { text: text, target: target }).then(function (r) {
      if (!r.ok) return failed(r);
      return r.json().then(function (d) { say(""); done(d.translation); });
    });
  }

  function copy(text) {
    if (navigator.clipboard && text) {
      navigator.clipboard.writeText(text).catch(function () {});
    }
  }

  // ------------------------------------------------------------ Chatwoot's context

  window.addEventListener("message", function (event) {
    if (!chatwootOrigin || event.origin !== chatwootOrigin) return;
    var data = event.data;
    if (typeof data === "string") {
      try { data = JSON.parse(data); } catch (e) { return; }
    }
    if (!data || data.event !== "appContext" || !data.data) return;
    var conversation = data.data.conversation || {};
    var id = conversation.display_id || conversation.id;
    if (!id) return;
    conversationId = parseInt(id, 10);
    contactName = (data.data.contact && data.data.contact.name) || "";
    load();
  });

  if (window.parent !== window && chatwootOrigin) {
    window.parent.postMessage("chatwoot-dashboard-app:fetch-info", chatwootOrigin);
  }
  if (!stored()) showLink();
})();
