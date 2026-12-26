// Kxmeleon ERP browser behaviour. Loaded before Alpine (CSP build), so every component
// is registered with Alpine.data: the CSP build cannot evaluate inline expressions.
(function () {
  "use strict";

  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  function storageGet(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function storageSet(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* ignore */ }
  }

  // ------------------------------------------------------------- theme
  function currentTheme() {
    var explicit = document.documentElement.getAttribute("data-theme");
    if (explicit) return explicit;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  // ------------------------------------------------------------- count-up for KPI tiles
  function countUp(el) {
    var target = parseFloat(el.getAttribute("data-count-to"));
    if (isNaN(target) || reduceMotion.matches || el.dataset.counted) return;
    el.dataset.counted = "1";
    var decimals = parseInt(el.getAttribute("data-decimals") || "0", 10);
    var prefix = el.getAttribute("data-prefix") || "";
    var final = el.textContent;
    var start = performance.now();
    var duration = 600;
    function frame(now) {
      var t = Math.min(1, (now - start) / duration);
      var eased = 1 - Math.pow(1 - t, 3);
      var value = (target * eased).toLocaleString("en-NG", {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
      });
      el.textContent = prefix + value;
      if (t < 1) requestAnimationFrame(frame);
      else el.textContent = final;
    }
    requestAnimationFrame(frame);
  }

  function initCountUps(root) {
    var nodes = (root || document).querySelectorAll("[data-count-to]");
    if (!("IntersectionObserver" in window)) return;
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          countUp(entry.target);
          io.unobserve(entry.target);
        }
      });
    });
    nodes.forEach(function (n) { io.observe(n); });
  }

  // ------------------------------------------------------------- Alpine components
  // ------------------------------------------------------------- the till's offline queue
  // Sales a till makes without the server (ADR 0037, 15e) wait in IndexedDB, keyed by the
  // id the till chose, and are sent one at a time when the server is back. A resend
  // returns the same sale, so sending twice is safe.
  var kxQueue = (function () {
    var NAME = "kx-pos", STORE = "sales";
    function open() {
      return new Promise(function (resolve, reject) {
        if (!window.indexedDB) { reject(new Error("This browser can't keep sales offline.")); return; }
        var req = window.indexedDB.open(NAME, 1);
        req.onupgradeneeded = function () {
          req.result.createObjectStore(STORE, { keyPath: "client_ref" }).createIndex("register", "register_id");
        };
        req.onsuccess = function () { resolve(req.result); };
        req.onerror = function () { reject(req.error); };
      });
    }
    function run(mode, work) {
      return open().then(function (db) {
        return new Promise(function (resolve, reject) {
          var t = db.transaction(STORE, mode);
          var request = work(t.objectStore(STORE));
          t.oncomplete = function () { resolve(request ? request.result : undefined); };
          t.onerror = function () { reject(t.error); };
        });
      });
    }
    function all(register) {
      return run("readonly", function (s) { return s.index("register").getAll(register); }).then(function (rows) {
        return (rows || []).sort(function (a, b) { return a.sold_at < b.sold_at ? -1 : 1; });
      });
    }
    function put(sale) { return run("readwrite", function (s) { s.put(sale); return null; }); }
    function drop(ref) { return run("readwrite", function (s) { s.delete(ref); return null; }); }
    // The till's own reference for a sale, LAG-01-0007, counted per till on this device.
    function nextRef(code) {
      var key = "kx.pos.ref." + code;
      var n = (parseInt(storageGet(key), 10) || 0) + 1;
      storageSet(key, String(n));
      return code + "-" + String(n).padStart(4, "0");
    }
    function sendOne(url, csrf, sale) {
      var body = {};
      Object.keys(sale).forEach(function (k) { if (k !== "register_id" && k !== "receipt") body[k] = sale[k]; });
      return fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify(body),
      }).then(function (r) {
        if (r.status === 401 || r.redirected) return { stop: "Sign in again to send the sales this till kept." };
        return r.json().then(function (data) {
          if (r.ok) return { ok: data };
          var errors = (data && data.errors) || {};
          var text = Object.keys(errors).map(function (k) { return errors[k]; }).join(" ");
          return { stop: text || "The server refused a sale." };
        }, function () { return { stop: "Sign in again to send the sales this till kept." }; });
      }, function () { return { stop: "offline" }; });
    }
    // Send the queue in order, stopping at the first sale that can't go yet.
    function send(url, csrf, register) {
      return all(register).then(function (rows) {
        var sent = [], i = 0;
        function next() {
          if (i >= rows.length) return { sent: sent, left: 0, problem: "" };
          var sale = rows[i];
          return sendOne(url, csrf, sale).then(function (res) {
            if (res.stop) return { sent: sent, left: rows.length - i, problem: res.stop };
            sent.push({ ref: sale.till_ref, number: res.ok.number, held: res.ok.held, late: res.ok.late });
            i += 1;
            return drop(sale.client_ref).then(next);
          });
        }
        return next();
      });
    }
    return { all: all, put: put, drop: drop, nextRef: nextRef, send: send };
  })();

  function registerTillWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/pos/sw.js", { scope: "/pos/" }).catch(function () { /* the till still works online */ });
    }
  }

  // ------------------------------------------------------------- sounds and pop-ups
  // Chat messages (direct messages and mentions) and notifications play a sound on every
  // page, and a pop-up when the tab is in the background. One socket per tab carries the
  // inbox notices; the tabs agree which one plays each (the visible tab first), so a
  // person with three tabs hears it once. The choices are kept in this browser.
  var alerts = (function () {
    var SOUND = "kx-sounds", POPUP = "kx-popups", ASKED = "kx-popups-asked";
    var context = null, socket = null, retry = 1000, started = false, unread = 0, baseTitle = "";

    function soundsOn() { return storageGet(SOUND) !== "off"; }
    function popupsOn() { return storageGet(POPUP) !== "off"; }
    function popupState() {
      if (!("Notification" in window)) return "unsupported";
      return Notification.permission; // "default", "granted" or "denied"
    }

    function audio() {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return null;
      if (!context) context = new Ctx();
      if (context.state === "suspended") context.resume().catch(function () { /* needs a click first */ });
      return context;
    }
    // One note: a sine with a softer overtone, a quick attack and a ringing decay.
    function note(ctx, at, freq, length, peak, overtone, wave) {
      [[1, peak], [overtone, peak * 0.28]].forEach(function (part) {
        if (!part[0]) return;
        var osc = ctx.createOscillator(), gain = ctx.createGain();
        osc.type = wave || "sine";
        osc.frequency.value = freq * part[0];
        gain.gain.setValueAtTime(0.0001, at);
        gain.gain.exponentialRampToValueAtTime(part[1], at + 0.012);
        gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
        osc.connect(gain).connect(ctx.destination);
        osc.start(at);
        osc.stop(at + length + 0.05);
      });
    }
    // Chat: a quick rising "pop-pop" (G5 then C6). Notification: a three-note bell chime
    // (C6, E6, G6) that rings on. Different in rhythm and pitch, so each is recognisable.
    var TONES = {
      chat: function (ctx, t) {
        note(ctx, t, 783.99, 0.16, 0.22, 0, "triangle");
        note(ctx, t + 0.11, 1046.5, 0.24, 0.22, 0, "triangle");
      },
      notification: function (ctx, t) {
        note(ctx, t, 1046.5, 0.9, 0.16, 2.76);
        note(ctx, t + 0.14, 1318.51, 0.9, 0.16, 2.76);
        note(ctx, t + 0.28, 1567.98, 1.3, 0.18, 2.76);
      },
    };
    function play(which) {
      var ctx = audio();
      if (!ctx || ctx.state !== "running") return;
      (TONES[which] || TONES.notification)(ctx, ctx.currentTime + 0.02);
    }

    function askForPopups() {
      if (popupState() !== "default" || !popupsOn() || storageGet(ASKED)) return;
      storageSet(ASKED, "1");
      try { Notification.requestPermission(); } catch (e) { /* old browsers */ }
    }
    // Browsers only start audio, and ask about pop-ups, after the person does something.
    function unlock() {
      audio();
      askForPopups();
    }

    function showPopup(ev) {
      if (!popupsOn() || popupState() !== "granted") return;
      try {
        var pop = new Notification(ev.title || "Kxmeleon", {
          body: ev.context || "",
          tag: ev.id,
          icon: "/static/img/mark.svg",
        });
        pop.onclick = function () {
          window.focus();
          if (ev.link) window.location.href = ev.link;
          pop.close();
        };
      } catch (e) { /* some browsers only allow pop-ups from a service worker */ }
    }

    // The tab that takes the lock for this notice plays it; the others stay quiet. A
    // background tab waits a moment so a visible tab wins.
    function claim(id, then) {
      function run() {
        if (navigator.locks && navigator.locks.request) {
          navigator.locks.request("kx-alert-" + id, { ifAvailable: true }, function (lock) {
            if (!lock) return null;
            then();
            return new Promise(function (done) { setTimeout(done, 5000); });
          });
          return;
        }
        if (storageGet("kx-alert-last") === id) return;
        storageSet("kx-alert-last", id);
        then();
      }
      if (document.hidden) setTimeout(run, 400); else run();
    }

    function markUnread() {
      document.querySelectorAll("[data-kx-unread]").forEach(function (dot) { dot.classList.remove("hidden"); });
      if (!document.hidden) return;
      if (!unread) baseTitle = document.title;
      unread += 1;
      document.title = "(" + unread + ") " + baseTitle;
    }
    document.addEventListener("visibilitychange", function () {
      if (document.hidden || !unread) return;
      document.title = baseTitle;
      unread = 0;
    });

    function handle(ev) {
      if (ev.type !== "notification" || !ev.id) return;
      markUnread();
      var chat = ev.kind === "message";
      // Already looking at that conversation: the message appears, no sound needed.
      var looking = !document.hidden && chat && ev.link && window.location.pathname === ev.link;
      claim(ev.id, function () {
        if (looking) return;
        if (soundsOn()) play(chat ? "chat" : "notification");
        if (document.hidden) showPopup(ev);
      });
    }

    function connect() {
      if (!("WebSocket" in window)) return;
      var scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
      var ws = new WebSocket(scheme + "//" + window.location.host + "/ws/chat");
      socket = ws;
      ws.onopen = function () { retry = 1000; };
      ws.onmessage = function (e) {
        try { handle(JSON.parse(e.data)); } catch (err) { /* ignore a bad notice */ }
      };
      ws.onclose = function (e) {
        socket = null;
        if (e.code === 4401 || e.code === 4403) return; // signed out, or not this site
        setTimeout(connect, retry);
        retry = Math.min(retry * 2, 30000);
      };
    }

    function start() {
      if (started || !document.querySelector("[data-kx-alerts]")) return;
      started = true;
      ["pointerdown", "keydown"].forEach(function (name) {
        document.addEventListener(name, unlock, { passive: true });
      });
      connect();
    }

    return {
      start: start,
      play: function (which) { audio(); play(which); },
      soundsOn: soundsOn,
      popupsOn: popupsOn,
      popupState: popupState,
      setSounds: function (on) { storageSet(SOUND, on ? "on" : "off"); },
      setPopups: function (on) {
        storageSet(POPUP, on ? "on" : "off");
        if (on && popupState() === "default") {
          try { return Notification.requestPermission(); } catch (e) { /* old browsers */ }
        }
        return Promise.resolve(popupState());
      },
    };
  })();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", alerts.start);
  else alerts.start();
  document.addEventListener("htmx:afterSwap", alerts.start);

  document.addEventListener("alpine:init", function () {
    var Alpine = window.Alpine;

    Alpine.data("shell", function () {
      return {
        collapsed: storageGet("kx-sidebar") === "collapsed",
        theme: currentTheme(),
        toggleSidebar: function () {
          this.collapsed = !this.collapsed;
          storageSet("kx-sidebar", this.collapsed ? "collapsed" : "expanded");
        },
        toggleTheme: function () {
          this.theme = this.theme === "dark" ? "light" : "dark";
          document.documentElement.setAttribute("data-theme", this.theme);
          storageSet("kx-theme", this.theme);
        },
        get isDark() { return this.theme === "dark"; },
        get isLight() { return this.theme !== "dark"; },
      };
    });

    // Inbox → Sounds and pop-ups: this browser's choices (see "alerts" above).
    Alpine.data("alertPrefs", function () {
      return {
        sounds: true,
        popups: true,
        state: "default",
        init: function () {
          this.sounds = alerts.soundsOn();
          this.popups = alerts.popupsOn();
          this.state = alerts.popupState();
        },
        toggleSounds: function () {
          this.sounds = !this.sounds;
          alerts.setSounds(this.sounds);
          if (this.sounds) alerts.play("chat");
        },
        togglePopups: function () {
          var self = this;
          this.popups = !this.popups;
          Promise.resolve(alerts.setPopups(this.popups)).then(function () { self.state = alerts.popupState(); });
        },
        playChat: function () { alerts.play("chat"); },
        playNotification: function () { alerts.play("notification"); },
        get blocked() { return this.popups && this.state === "denied"; },
        get unsupported() { return this.state === "unsupported"; },
      };
    });

    // Phones: the Menu sheet over the bottom bar. Going somewhere closes it; the page
    // underneath doesn't scroll while it's open.
    Alpine.data("mobileMenu", function () {
      return {
        open: false,
        init: function () {
          var self = this;
          this.onLeave = function () { self.hide(); };
          document.body.addEventListener("htmx:beforeRequest", this.onLeave);
        },
        destroy: function () {
          document.body.removeEventListener("htmx:beforeRequest", this.onLeave);
          document.documentElement.classList.remove("overflow-hidden");
        },
        toggle: function () { if (this.open) this.hide(); else this.show(); },
        show: function () {
          var self = this;
          this.open = true;
          document.documentElement.classList.add("overflow-hidden");
          this.$nextTick(function () {
            var here = self.$root.querySelector("[role=dialog] [aria-current]");
            if (here && here.scrollIntoView) here.scrollIntoView({ block: "center" });
          });
        },
        hide: function () {
          this.open = false;
          document.documentElement.classList.remove("overflow-hidden");
        },
        get buttonClass() { return this.open ? "bg-iris-tint text-iris-hover" : "text-ink-3"; },
      };
    });

    // A module's sections in the Menu sheet, open for the module you're in.
    Alpine.data("disclosure", function () {
      return {
        open: false,
        init: function () { this.open = this.$root.getAttribute("data-open") === "true"; },
        toggle: function () { this.open = !this.open; },
        get chevronClass() { return this.open ? "inline-flex rotate-180" : "inline-flex"; },
      };
    });

    Alpine.data("menu", function () {
      return {
        open: false,
        toggle: function () { this.open = !this.open; },
        close: function () { this.open = false; },
      };
    });

    Alpine.data("passwordField", function () {
      return {
        shown: false,
        length: 0,
        min: 12,
        init: function () { this.min = parseInt(this.$root.getAttribute("data-min") || "12", 10); },
        toggle: function () { this.shown = !this.shown; },
        update: function (e) { this.length = e.target.value.length; },
        get hidden() { return !this.shown; },
        get inputType() { return this.shown ? "text" : "password"; },
        get toggleLabel() { return this.shown ? "Hide password" : "Show password"; },
        get longEnough() { return this.length >= this.min; },
        get tooShort() { return this.length < this.min; },
        get lengthClass() { return this.longEnough ? "text-success-text" : "text-ink-3"; },
      };
    });

    Alpine.data("recoveryCodes", function () {
      return {
        copied: false,
        saved: false,
        codes: function () { return (this.$root.getAttribute("data-codes") || "").split(",").join("\n"); },
        copy: function () {
          var self = this;
          if (navigator.clipboard) {
            navigator.clipboard.writeText(this.codes()).then(function () {
              self.copied = true;
              setTimeout(function () { self.copied = false; }, 1600);
            });
          }
        },
        download: function () {
          var blob = new Blob(["Kxmeleon recovery codes\n\n" + this.codes() + "\n"], { type: "text/plain" });
          var link = document.createElement("a");
          link.href = URL.createObjectURL(blob);
          link.download = "kxmeleon-recovery-codes.txt";
          link.click();
          setTimeout(function () { URL.revokeObjectURL(link.href); }, 1000);
        },
        toggleSaved: function () { this.saved = !this.saved; },
        get notSaved() { return !this.saved; },
        get notCopied() { return !this.copied; },
      };
    });

    Alpine.data("modal", function () {
      return {
        open: false,
        lastFocus: null,
        init: function () { this.open = this.$root.getAttribute("data-open") === "true"; },
        get closed() { return !this.open; },
        show: function () {
          this.lastFocus = document.activeElement;
          this.open = true;
          var self = this;
          this.$nextTick(function () {
            var first = self.$refs.panel && self.$refs.panel.querySelector("[autofocus], button, input, a[href]");
            if (first) first.focus();
          });
        },
        hide: function () {
          this.open = false;
          if (this.lastFocus) this.lastFocus.focus();
        },
      };
    });

    // POS product form: a scanner types a barcode and presses Enter, which adds it as a
    // chip (a hidden "barcode" field) instead of submitting the form. The server checks
    // every code again.
    Alpine.data("barcodes", function () {
      return {
        add: function () {
          var input = this.$refs.input;
          var code = (input.value || "").trim();
          input.value = "";
          if (!code) return;
          var taken = Array.prototype.some.call(
            this.$refs.list.querySelectorAll("input[name=barcode]"),
            function (el) { return el.value === code; }
          );
          if (taken) return;
          var chip = this.$refs.chip.content.firstElementChild.cloneNode(true);
          chip.querySelector("input").value = code;
          chip.querySelector("[data-code]").textContent = code;
          chip.querySelector("button").setAttribute("aria-label", "Remove " + code);
          this.$refs.list.appendChild(chip);
          input.focus();
        },
        remove: function (event) {
          var chip = event.target.closest("[data-chip]");
          if (chip) chip.remove();
          this.$refs.input.focus();
        },
      };
    });

    // POS till (ADR 0037): the cart lives here until the sale is paid; then the whole sale
    // goes to the server in one request with an id the till chose, so a resend can't
    // record it twice. The server prices everything again; the figures here are a guide.
    Alpine.data("till", function () {
      function naira(value) {
        var n = Math.round(value * 100) / 100;
        return "₦" + n.toLocaleString("en-NG", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      }
      function cents(text) {
        var n = parseFloat(String(text || "").replace(/[^0-9.]/g, ""));
        return isFinite(n) ? Math.round(n * 100) / 100 : 0;
      }
      function newRef() {
        if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
        return "10000000-1000-4000-8000-100000000000".replace(/[018]/g, function (c) {
          return (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16);
        });
      }
      return {
        products: [],
        byId: {},
        vatRate: 0,
        section: "",
        lines: [],
        payments: [],
        customer: null,
        customerOpen: false,
        paying: false,
        tender: null,
        busy: false,
        ref: newRef(),
        searchTimer: null,
        discounts: [],
        supervisorsLoaded: false,
        approving: false,
        approvalFor: null,
        mode: "discount",
        preset: null,
        saleDisc: null,
        redeem: 0,
        loyalty: null,
        groups: {},
        charges: { restaurant: false, service: null, consumption: null },
        orderType: "counter",
        tab: null,
        optionsFor: null,
        choosingTab: false,
        lineSeq: 0,
        offline: !navigator.onLine,
        sending: false,
        queued: 0,
        sendProblem: "",
        offlineDone: null,
        offlineTenders: {},
        zones: [],
        platforms: [],
        init: function () {
          var self = this;
          fetch(this.$root.dataset.catalogue, { credentials: "same-origin" })
            .then(function (r) { return r.json(); })
            .then(function (data) {
              self.products = data.products || [];
              self.vatRate = parseFloat(data.vat_rate) || 0;
              self.discounts = data.discounts || [];
              (data.groups || []).forEach(function (g) { self.groups[g.id] = g; });
              if (data.charges) self.charges = data.charges;
              (data.tenders || []).forEach(function (t) { self.offlineTenders[t.id] = !!t.offline; });
              self.zones = data.zones || [];
              self.platforms = (data.tenders || []).filter(function (t) { return t.kind === "platform"; });
              self.fillChoices();
              self.products.forEach(function (p) { self.byId[p.id] = p; });
              self.$refs.loading.hidden = true;
              self.renderGrid();
              if (self.$root.dataset.openTab) self.loadTab(self.$root.dataset.openTab);
            })
            .catch(function () { self.$refs.loading.textContent = "Couldn't load the products. Reload the page."; });
          this.renderCart();
          window.addEventListener("online", function () { self.showOnline(true); self.sendQueue(); });
          window.addEventListener("offline", function () { self.showOnline(false); });
          registerTillWorker();
          this.showOnline(navigator.onLine);
          this.sendQueue();
          setInterval(function () { if (!self.offline) self.sendQueue(); }, 30000);
        },
        // ---- offline (15e)
        showOnline: function (online) {
          this.offline = !online;
          this.renderStatus();
        },
        renderStatus: function () {
          var label = document.querySelector("[data-online-text]");
          var dot = document.querySelector("[data-online-dot]");
          var n = this.queued, waiting = n + " sale" + (n === 1 ? "" : "s");
          var text = this.offline ? "Offline" + (n ? " \u00b7 " + waiting + " waiting to send" : "")
            : (n ? "Online \u00b7 " + waiting + " to send" : "Online");
          if (label) label.textContent = text;
          if (dot) { dot.classList.toggle("bg-success-text", !this.offline && !n); dot.classList.toggle("bg-warning-text", this.offline || !!n); }
        },
        get queueText() {
          if (this.sendProblem && this.sendProblem !== "offline") return this.sendProblem;
          return this.queued ? this.queued + " sale" + (this.queued === 1 ? "" : "s") + " kept on this till, waiting to send." : "";
        },
        get hasQueue() { return this.queued > 0; },
        countQueue: function () {
          var self = this;
          return kxQueue.all(this.$root.dataset.register).then(function (rows) { self.queued = rows.length; self.renderStatus(); }, function () { /* no IndexedDB */ });
        },
        sendQueue: function () {
          var self = this;
          if (this.sending) return;
          this.sending = true;
          kxQueue.send(this.$root.dataset.offline, this.$root.dataset.csrf, this.$root.dataset.register)
            .then(function (res) {
              self.sending = false;
              self.sendProblem = res.problem;
              if (res.problem === "offline") self.showOnline(false);
              else if (res.sent.length) self.showOnline(true);
              return self.countQueue();
            }, function () { self.sending = false; });
        },
        sendNow: function () { this.sendQueue(); },
        // Why this sale can't be made offline, or "" when it can.
        offlineProblem: function () {
          var self = this;
          if (this.tab) return "Tabs are paid online.";
          if (this.isDelivery || this.isPlatform) return "Delivery and platform orders need the connection.";
          if (this.customer || this.redeem) return "Named customers and points need the connection. Make it a walk-in sale.";
          if (this.saleDisc || this.lines.some(function (l) { return l.override || l.disc; })) return "Discounts need the connection.";
          if (this.payments.some(function (p) { return !self.offlineTenders[p.tender_id]; })) return "Pay with a tender allowed offline.";
          return "";
        },
        queueSale: function () {
          var problem = this.offlineProblem(), self = this;
          if (problem) {
            this.busy = false; this.$refs.completeButton.disabled = false;
            this.$refs.payError.textContent = "You're offline. " + problem;
            return;
          }
          var root = this.$root.dataset, amounts = this.finalAmounts();
          var sale = {
            client_ref: this.ref,
            register_id: root.register,
            till_ref: kxQueue.nextRef(root.code),
            shift_id: root.shift,
            sold_at: new Date().toISOString(),
            order_type: this.orderType === "takeaway" ? "takeaway" : "counter",
            lines: this.lines.map(function (l) {
              return { product_id: l.id, quantity: String(l.qty), price: l.price.toFixed(2),
                modifiers: (l.mods || []).map(function (m) { return m.id; }), note: l.note || "" };
            }),
            service_charge: this.serviceCharge.toFixed(2),
            consumption_tax: this.consumptionTax.toFixed(2),
            payments: this.payments.map(function (p) { return { tender_id: p.tender_id, amount: p.amount.toFixed(2), reference: p.reference }; }),
          };
          var done = {
            ref: sale.till_ref, total: this.total, vat: this.vat, change: this.paid - this.total,
            charges: [["Service charge", this.serviceCharge], ["Consumption tax", this.consumptionTax]],
            lines: this.lines.map(function (l, i) { return { name: l.name + (l.mods && l.mods.length ? " (" + l.mods.map(function (m) { return m.name; }).join(", ") + ")" : ""), qty: l.qty, price: l.price, amount: amounts[i] }; }),
            payments: this.payments.slice(), at: new Date(),
          };
          kxQueue.put(sale).then(function () {
            self.busy = false; self.$refs.completeButton.disabled = false;
            self.paying = false;
            self.offlineDone = done;
            self.renderOfflineReceipt(done);
            self.countQueue();
          }, function () {
            self.busy = false; self.$refs.completeButton.disabled = false;
            self.$refs.payError.textContent = "This browser couldn't keep the sale. Don't give the goods until it's recorded.";
          });
        },
        get offlineChangeText() { return this.offlineDone ? (this.offlineDone.change > 0.004 ? "Change to give " + naira(this.offlineDone.change) : "No change to give") : ""; },
        get offlineRefText() { return this.offlineDone ? this.offlineDone.ref : ""; },
        renderOfflineReceipt: function (d) {
          var paper = this.$refs.offlinePaper, root = this.$root.dataset;
          function row(left, right, bold) {
            var p = document.createElement("p");
            p.className = "flex justify-between gap-2" + (bold ? " font-bold" : "");
            var a = document.createElement("span"); a.textContent = left;
            var b = document.createElement("span"); b.textContent = right;
            p.appendChild(a); p.appendChild(b); return p;
          }
          function text(value, cls) { var p = document.createElement("p"); p.textContent = value; if (cls) p.className = cls; return p; }
          function rule() { var hr = document.createElement("hr"); hr.className = "my-2 border-dashed border-black"; return hr; }
          function money(n) { return (Math.round(n * 100) / 100).toLocaleString("en-NG", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
          paper.textContent = "";
          var head = document.createElement("header"); head.className = "text-center";
          head.appendChild(text(root.business, "font-bold uppercase"));
          if (root.address) head.appendChild(text(root.address));
          if (root.tin) head.appendChild(text("TIN " + root.tin));
          paper.appendChild(head);
          var top = document.createElement("div"); top.className = "mt-3";
          top.appendChild(text(root.branch + " \u00b7 " + root.code));
          top.appendChild(text("Cashier: " + root.cashier));
          top.appendChild(row(d.ref, d.at.toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })));
          top.appendChild(text("OFFLINE SALE", "font-bold"));
          paper.appendChild(top);
          paper.appendChild(rule());
          d.lines.forEach(function (l) {
            paper.appendChild(text(l.name));
            paper.appendChild(row(l.qty + " x " + money(l.price), money(l.amount)));
          });
          paper.appendChild(rule());
          d.charges.forEach(function (c) { if (c[1] > 0.004) paper.appendChild(row(c[0], money(c[1]))); });
          paper.appendChild(row("TOTAL", money(d.total), true));
          paper.appendChild(row("VAT included", money(d.vat)));
          d.payments.forEach(function (p) { paper.appendChild(row(p.name + (p.reference ? " ref " + p.reference : ""), money(p.amount))); });
          if (d.change > 0.004) paper.appendChild(row("Change", money(d.change), true));
          if (root.footer) { paper.appendChild(rule()); paper.appendChild(text(root.footer, "text-center")); }
        },
        newSale: function () { this.offlineDone = null; this.clear(); },
        // ---- products
        visible: function () {
          var text = (this.$refs.search.value || "").trim().toLowerCase();
          var section = this.section;
          return this.products.filter(function (p) {
            if (section && p.section !== section) return false;
            if (!text) return true;
            return p.name.toLowerCase().indexOf(text) >= 0 || p.code.toLowerCase().indexOf(text) >= 0 ||
              p.barcodes.indexOf(text) >= 0;
          });
        },
        renderGrid: function () {
          var grid = this.$refs.grid, tile = this.$refs.tile;
          grid.textContent = "";
          this.visible().forEach(function (p) {
            var el = tile.content.firstElementChild.cloneNode(true);
            el.dataset.product = p.id;
            el.querySelector("[data-name]").textContent = p.name;
            el.querySelector("[data-price]").textContent = naira(parseFloat(p.price));
            var badge = el.querySelector("[data-badge]");
            if (p.available !== "available") {
              badge.className = "kx-badge-" + (p.available === "out_of_stock" ? "warning" : "neutral") + " self-start";
              badge.textContent = p.available === "out_of_stock" ? "Out of stock" : "Unavailable";
              el.disabled = true;
            }
            el.setAttribute("aria-label", "Add " + p.name + ", " + naira(parseFloat(p.price)));
            grid.appendChild(el);
          });
        },
        filter: function () { this.renderGrid(); },
        pickSection: function (event) {
          this.section = event.currentTarget.dataset.section;
          var chips = this.$refs.chips.querySelectorAll("button");
          var chosen = event.currentTarget;
          chips.forEach(function (b) {
            var on = b === chosen;
            b.setAttribute("aria-pressed", on ? "true" : "false");
            b.classList.toggle("bg-iris", on); b.classList.toggle("text-on-iris", on);
            b.classList.toggle("border-iris", on); b.classList.toggle("bg-surface", !on);
            b.classList.toggle("border-line-strong", !on);
          });
          this.renderGrid();
        },
        scan: function () {
          var text = (this.$refs.search.value || "").trim();
          if (!text) return;
          var hit = this.products.filter(function (p) { return p.barcodes.indexOf(text) >= 0; })[0];
          var shown = this.visible();
          if (!hit && shown.length === 1) hit = shown[0];
          if (hit) { this.add(hit); this.$refs.search.value = ""; this.renderGrid(); }
          else this.$refs.saleError.textContent = "No product has the barcode " + text + ".";
        },
        addFromTile: function (event) {
          var p = this.byId[event.currentTarget.dataset.product];
          if (p) this.add(p);
        },
        add: function (p) {
          if (p.available !== "available") {
            this.$refs.saleError.textContent = p.name + " can't be sold now.";
            return;
          }
          if (this.tab) { this.$refs.saleError.textContent = "Add to the tab from the floor, then pay it."; return; }
          this.$refs.saleError.textContent = "";
          if (p.groups && p.groups.length) { this.openOptions(p); return; }
          this.addLine(p, [], "");
        },
        addLine: function (p, mods, note) {
          var key = p.id + "|" + mods.map(function (m) { return m.id; }).join(",") + "|" + note;
          var line = this.lines.filter(function (l) { return l.key === key && !l.locked; })[0];
          var extra = mods.reduce(function (sum, m) { return sum + parseFloat(m.price); }, 0);
          if (line) line.qty += 1;
          else {
            this.lineSeq += 1;
            this.lines.push({
              key: key, seq: String(this.lineSeq), id: p.id, name: p.name, price: parseFloat(p.price) + extra,
              vat: p.vat, qty: 1, mods: mods, note: note,
            });
          }
          this.renderCart();
        },
        // ---- options (modifiers)
        get optionsTitle() { return this.optionsFor ? this.optionsFor.name : ""; },
        openOptions: function (p) {
          var self = this, box = this.$refs.optionGroups;
          this.optionsFor = p;
          box.textContent = "";
          this.$refs.optionNote.value = "";
          this.$refs.optionError.textContent = "";
          p.groups.forEach(function (gid, gi) {
            var g = self.groups[gid];
            if (!g) return;
            var set = document.createElement("fieldset");
            set.dataset.group = gid;
            var legend = document.createElement("legend");
            legend.className = "flex w-full items-center justify-between";
            var name = document.createElement("span"); name.className = "font-h3 text-h3"; name.textContent = g.name;
            var rule = document.createElement("span"); rule.className = "text-xs text-ink-3"; rule.textContent = g.rule;
            legend.appendChild(name); legend.appendChild(rule); set.appendChild(legend);
            var grid = document.createElement("div"); grid.className = "mt-2 grid gap-2 sm:grid-cols-2";
            g.modifiers.forEach(function (m, mi) {
              var label = document.createElement("label");
              label.className = "flex min-h-[56px] cursor-pointer items-center justify-between gap-3 rounded-xl border border-line px-4 has-[:checked]:border-2 has-[:checked]:border-ink";
              var text = document.createElement("span"); text.textContent = m.name;
              if (parseFloat(m.price)) {
                var price = document.createElement("span"); price.className = "ml-1 text-body-sm text-ink-2 tnum";
                price.textContent = "+" + naira(parseFloat(m.price)); text.appendChild(price);
              }
              var input = document.createElement("input");
              input.type = g.max === 1 ? "radio" : "checkbox";
              input.name = "opt-" + gi; input.value = m.id; input.className = "h-5 w-5 accent-iris";
              if (g.max === 1 && g.min === 1 && mi === 0) input.checked = true;
              label.appendChild(text); label.appendChild(input); grid.appendChild(label);
            });
            set.appendChild(grid); box.appendChild(set);
          });
        },
        closeOptions: function () { this.optionsFor = null; },
        addWithOptions: function () {
          var self = this, p = this.optionsFor, mods = [], problem = "";
          this.$refs.optionGroups.querySelectorAll("fieldset[data-group]").forEach(function (set) {
            var g = self.groups[set.dataset.group];
            var picked = Array.prototype.filter.call(set.querySelectorAll("input"), function (i) { return i.checked; });
            if (picked.length < g.min) problem = problem || "Choose " + g.min + " from " + g.name + ".";
            if (picked.length > g.max) problem = problem || "Choose up to " + g.max + " from " + g.name + ".";
            picked.forEach(function (i) {
              var m = g.modifiers.filter(function (x) { return x.id === i.value; })[0];
              if (m) mods.push(m);
            });
          });
          if (problem) { this.$refs.optionError.textContent = problem; return; }
          this.addLine(p, mods, (this.$refs.optionNote.value || "").trim().slice(0, 200));
          this.optionsFor = null;
        },
        // ---- order type and tabs (restaurants)
        get restaurant() { return !!this.charges.restaurant; },
        get noTab() { return !this.tab; },
        pickOrderType: function (event) { this.orderType = event.target.value; this.renderCart(); },
        // ---- delivery and platform orders (15f)
        get hasZones() { return this.zones.length > 0; },
        get hasPlatforms() { return this.platforms.length > 0; },
        get isDelivery() { return this.orderType === "delivery"; },
        get isPlatform() { return this.orderType === "platform"; },
        fillChoices: function () {
          var zone = this.$refs.zone, platform = this.$refs.platform;
          if (zone) {
            zone.textContent = "";
            this.zones.forEach(function (z) {
              var o = document.createElement("option");
              o.value = z.id;
              o.textContent = z.name + " \u00b7 " + naira(parseFloat(z.fee)) + " fee \u00b7 min " + naira(parseFloat(z.minimum));
              zone.appendChild(o);
            });
          }
          if (platform) {
            platform.textContent = "";
            this.platforms.forEach(function (t) {
              var o = document.createElement("option"); o.value = t.id; o.textContent = t.name; platform.appendChild(o);
            });
          }
        },
        get zone() {
          var id = this.$refs.zone ? this.$refs.zone.value : "";
          return this.zones.filter(function (z) { return z.id === id; })[0] || null;
        },
        pickZone: function () { this.renderCart(); },
        get deliveryFee() { return this.isDelivery && this.zone ? parseFloat(this.zone.fee) : 0; },
        get hasFee() { return this.deliveryFee > 0; },
        get feeText() { return naira(this.deliveryFee); },
        // Why a delivery or platform order can't go yet, or "".
        orderProblem: function () {
          if (this.isDelivery) {
            if (!this.zone) return "Choose the delivery zone.";
            if (this.goods < parseFloat(this.zone.minimum)) return "Delivery to " + this.zone.name + " needs an order of at least " + naira(parseFloat(this.zone.minimum)) + ".";
            if ((this.$refs.address.value || "").trim().length < 5) return "Enter the delivery address.";
          }
          if (this.isPlatform && !(this.$refs.platformRef.value || "").trim()) return "Enter the platform's order number.";
          return "";
        },
        get tabLabel() { return this.tab ? "Paying " + this.tab.label + " · #" + this.tab.number : ""; },
        openTabs: function () {
          var self = this, list = this.$refs.tabList;
          if (this.lines.length && !this.tab) { this.$refs.saleError.textContent = "Clear the sale before paying a tab."; return; }
          list.textContent = "Loading tabs…";
          this.choosingTab = true;
          fetch(this.$root.dataset.tabs, { credentials: "same-origin" })
            .then(function (r) { return r.json(); })
            .then(function (d) {
              list.textContent = "";
              (d.tabs || []).forEach(function (t) {
                var b = document.createElement("button");
                b.type = "button";
                b.className = "flex min-h-[64px] w-full items-center justify-between gap-3 rounded-xl border border-line px-4 text-left hover:border-ink";
                var left = document.createElement("span");
                var title = document.createElement("span"); title.className = "block font-h3 text-h3"; title.textContent = t.label + " · #" + t.number;
                var sub = document.createElement("span"); sub.className = "block text-xs text-ink-3"; sub.textContent = t.status + " · " + t.lines.length + " line" + (t.lines.length === 1 ? "" : "s");
                left.appendChild(title); left.appendChild(sub);
                var total = document.createElement("span"); total.className = "font-h3 text-h3 tnum"; total.textContent = naira(parseFloat(t.total));
                b.appendChild(left); b.appendChild(total);
                b.addEventListener("click", function () { self.useTab(t); });
                list.appendChild(b);
              });
              if (!list.children.length) list.textContent = "No open tabs at this branch.";
            })
            .catch(function () { list.textContent = "Couldn't load the tabs."; });
        },
        closeTabs: function () { this.choosingTab = false; },
        // A tab opened from the floor's Pay button arrives as ?tab=<id>.
        loadTab: function (id) {
          var self = this;
          fetch(this.$root.dataset.tabs, { credentials: "same-origin" })
            .then(function (r) { return r.json(); })
            .then(function (d) {
              var t = (d.tabs || []).filter(function (x) { return x.id === id; })[0];
              if (t) self.useTab(t);
              else self.$refs.saleError.textContent = "That tab is closed or has nothing to pay.";
            });
        },
        useTab: function (t) {
          var self = this;
          this.clear();
          this.tab = { id: t.id, label: t.label, number: t.number };
          this.orderType = "dine_in";
          t.lines.forEach(function (l) {
            self.lineSeq += 1;
            self.lines.push({
              key: "tab|" + l.order_line_id, seq: String(self.lineSeq), id: l.product_id,
              name: l.name + (l.modifiers ? " (" + l.modifiers + ")" : ""), price: parseFloat(l.unit),
              vat: (self.byId[l.product_id] || {}).vat || "standard", qty: parseFloat(l.quantity),
              mods: [], note: l.note, orderLineId: l.order_line_id, locked: true,
            });
          });
          this.choosingTab = false;
          this.renderCart();
        },
        leaveTab: function () { this.clear(); },
        // ---- the cart
        lineFor: function (event) {
          var seq = event.currentTarget.closest("[data-line]").dataset.line;
          return this.lines.filter(function (l) { return l.seq === seq; })[0];
        },
        more: function (event) { this.lineFor(event).qty += 1; this.renderCart(); },
        less: function (event) {
          var line = this.lineFor(event);
          if (line.qty > 1) line.qty -= 1; else this.lines.splice(this.lines.indexOf(line), 1);
          this.renderCart();
        },
        drop: function (event) { this.lines.splice(this.lines.indexOf(this.lineFor(event)), 1); this.renderCart(); },
        clear: function () {
          this.lines = []; this.payments = []; this.customer = null; this.ref = newRef();
          this.saleDisc = null; this.redeem = 0; this.loyalty = null;
          if (this.tab) { this.tab = null; this.orderType = "counter"; }
          this.$refs.saleError.textContent = ""; this.renderCart();
        },
        renderCart: function () {
          var list = this.$refs.cart, tpl = this.$refs.line, self = this;
          list.textContent = "";
          this.lines.forEach(function (l) {
            var el = tpl.content.firstElementChild.cloneNode(true);
            el.dataset.line = l.seq;
            el.querySelector("[data-name]").textContent = l.name;
            el.querySelector("[data-amount]").textContent = naira(self.lineAmount(l));
            var tag = [];
            if (l.mods && l.mods.length) tag.push(l.mods.map(function (m) { return m.name; }).join(", "));
            if (l.note) tag.push("Note: " + l.note);
            if (l.override) tag.push("Price " + naira(l.override.price) + " \u00b7 approved");
            if (l.disc) tag.push("\u2212" + (l.disc.basis === "percent" ? l.disc.value + "%" : naira(l.disc.value)) + " \u00b7 approved");
            el.querySelector("[data-tag]").textContent = tag.join(" \u00b7 ");
            el.querySelector("[data-disc]").setAttribute("aria-label", "Discount or price for " + l.name);
            el.querySelector("[data-qty]").textContent = String(l.qty);
            el.querySelector("[data-less]").setAttribute("aria-label", "One fewer " + l.name);
            el.querySelector("[data-more]").setAttribute("aria-label", "One more " + l.name);
            el.querySelector("[data-drop]").setAttribute("aria-label", "Remove " + l.name);
            if (l.locked) {  // a tab's lines change on the tab, not at the till
              ["[data-less]", "[data-more]", "[data-drop]"].forEach(function (sel) { el.querySelector(sel).remove(); });
              el.querySelector("[data-qty]").classList.add("font-medium");
            }
            list.appendChild(el);
          });
          this.$refs.empty.hidden = this.lines.length > 0;
          list.hidden = this.lines.length === 0;
          this.renderPayments();
        },
        lineAmount: function (l) {
          var price = l.override ? l.override.price : l.price;
          var gross = Math.round(l.qty * price * 100) / 100;
          var off = 0;
          if (l.disc) off = l.disc.basis === "percent" ? Math.round(gross * l.disc.value) / 100 : Math.min(l.disc.value, gross);
          return gross - off;
        },
        // Each line after its own discount, then the sale's discount and redeemed points
        // taken off in proportion (the server does the same, to the kobo).
        finalAmounts: function () {
          var self = this;
          var amounts = this.lines.map(function (l) { return self.lineAmount(l); });
          var goods = amounts.reduce(function (a, b) { return a + b; }, 0);
          var off = 0;
          if (this.saleDisc) off = this.saleDisc.basis === "percent" ? Math.round(goods * this.saleDisc.value) / 100 : Math.min(this.saleDisc.value, goods);
          off += Math.min(this.pointsMoney, goods - off);
          if (off > 0 && goods > 0) amounts = amounts.map(function (a) { return a - Math.round(off * a / goods * 100) / 100; });
          return amounts;
        },
        get pointsMoney() { return this.loyalty && this.redeem ? this.redeem * this.loyalty.value : 0; },
        get items() { return this.lines.reduce(function (sum, l) { return sum + Math.round(l.qty * l.price * 100) / 100; }, 0); },
        get goods() { return Math.round(this.finalAmounts().reduce(function (a, b) { return a + b; }, 0) * 100) / 100; },
        // The branch's charges on the goods, as the server works them out (ADR 0037, 15d).
        charge: function (which) {
          var c = this.charges[which];
          if (!c || c.types.indexOf(this.orderType) < 0) return 0;
          return Math.round(this.goods * parseFloat(c.pct)) / 100;
        },
        get serviceCharge() { return this.charge("service"); },
        get consumptionTax() { return this.charge("consumption"); },
        get hasService() { return this.serviceCharge > 0; },
        get hasConsumption() { return this.consumptionTax > 0; },
        get serviceText() { return naira(this.serviceCharge); },
        get consumptionText() { return naira(this.consumptionTax); },
        get serviceLabel() { return this.charges.service ? "Service charge " + this.charges.service.pct.replace(/\.?0+$/, "") + "%" : ""; },
        get consumptionLabel() { return this.charges.consumption ? "Consumption tax " + this.charges.consumption.pct.replace(/\.?0+$/, "") + "%" : ""; },
        get total() { return Math.round((this.goods + this.serviceCharge + this.consumptionTax + this.deliveryFee) * 100) / 100; },
        get vat() {
          var rate = this.vatRate, lines = this.lines;
          var goodsVat = this.finalAmounts().reduce(function (sum, amount, i) {
            if (lines[i].vat !== "standard") return sum;
            return sum + Math.round(amount * rate / (100 + rate) * 100) / 100;
          }, 0);
          return goodsVat + Math.round(this.serviceCharge * rate / (100 + rate) * 100) / 100 +
            Math.round(this.deliveryFee * rate / (100 + rate) * 100) / 100;
        },
        get hasDiscount() { return this.items - this.goods > 0.004; },
        get discountText() { return "(" + naira(this.items - this.goods) + ")"; },
        get earnsPoints() { return !!(this.loyalty && this.loyalty.on && this.customer); },
        get earnsText() { return "Earns " + Math.floor(this.goods / this.loyalty.spend) + " points"; },
        get showLoyalty() { return !!(this.loyalty && this.loyalty.on && this.customer); },
        get loyaltyText() {
          var l = this.loyalty;
          var text = "Loyalty: " + l.points + " points worth " + naira(l.points * l.value);
          if (l.expiry) text += " \u00b7 " + l.expiry.points + " expire on " + l.expiry.on;
          if (this.redeem) text += " \u00b7 using " + this.redeem + " now";
          return text;
        },
        get itemsText() { return naira(this.items); },
        get vatText() { return naira(this.vat); },
        get totalText() { return naira(this.total); },
        get payText() { return "Pay " + naira(this.total); },
        // ---- customer
        get customerLabel() { return this.customer ? this.customer.name : "Walk-in customer"; },
        toggleCustomer: function () {
          this.customerOpen = !this.customerOpen;
          var self = this;
          if (this.customerOpen) this.$nextTick(function () { self.$refs.customerSearch.focus(); });
        },
        walkIn: function () { this.customer = null; this.customerOpen = false; this.loyalty = null; this.redeem = 0; this.renderCart(); },
        setCustomer: function (c) {
          var self = this;
          this.customer = c; this.customerOpen = false; this.loyalty = null; this.redeem = 0;
          fetch("/pos/customers/" + c.id + "/loyalty.json", { credentials: "same-origin" })
            .then(function (r) { return r.json(); })
            .then(function (d) {
              self.loyalty = { on: d.on, points: d.points, value: parseFloat(d.point_value), spend: parseFloat(d.spend_per_point), expiry: d.next_expiry };
              self.renderCart();
            });
        },
        usePoints: function () {
          var n = parseInt(this.$refs.redeem.value, 10) || 0;
          if (n < 0 || n > this.loyalty.points) { this.$refs.saleError.textContent = this.customer.name + " has " + this.loyalty.points + " points."; return; }
          this.redeem = 0;
          if (n * this.loyalty.value > this.goods) { this.$refs.saleError.textContent = "That's worth more than the goods."; this.renderCart(); return; }
          this.redeem = n; this.$refs.saleError.textContent = ""; this.renderCart();
        },
        searchCustomers: function () {
          var self = this, q = this.$refs.customerSearch.value;
          clearTimeout(this.searchTimer);
          this.searchTimer = setTimeout(function () {
            fetch(self.$root.dataset.customers + "?q=" + encodeURIComponent(q), { credentials: "same-origin" })
              .then(function (r) { return r.json(); })
              .then(function (data) { self.showCustomers(data.customers || []); });
          }, 250);
        },
        showCustomers: function (found) {
          var list = this.$refs.customerResults, self = this;
          list.textContent = "";
          found.forEach(function (c) {
            var li = document.createElement("li");
            var b = document.createElement("button");
            b.type = "button";
            b.className = "flex min-h-[44px] w-full items-center justify-between rounded-lg bg-surface px-3 text-left";
            b.textContent = c.name;
            var detail = document.createElement("span");
            detail.className = "text-xs text-ink-3";
            detail.textContent = c.detail || "";
            b.appendChild(detail);
            b.addEventListener("click", function () { self.setCustomer(c); });
            li.appendChild(b);
            list.appendChild(li);
          });
        },
        addCustomer: function () {
          var self = this;
          this.post(this.$root.dataset.customers, {
            name: this.$refs.newName.value, phone: this.$refs.newPhone.value, email: this.$refs.newEmail.value,
          }).then(function (res) {
            if (res.ok) { self.setCustomer(res.data); self.$refs.customerError.textContent = ""; }
            else self.$refs.customerError.textContent = self.message(res.data);
          });
        },
        // ---- a supervisor's approval
        get canOverride() { return !!(this.approvalFor && this.approvalFor.line); },
        get isDiscountMode() { return this.mode === "discount"; },
        get isOverrideMode() { return this.mode === "override"; },
        get approvalTitle() {
          if (!this.approvalFor) return "";
          return this.approvalFor.line ? "Discount or price for " + this.approvalFor.line.name : "Discount on the sale";
        },
        lineDiscount: function (event) { this.openApproval({ line: this.lineFor(event) }); },
        saleDiscount: function () {
          if (!this.lines.length) { this.$refs.saleError.textContent = "Add something to the sale first."; return; }
          this.openApproval({ sale: true });
        },
        openApproval: function (what) {
          var self = this;
          this.approvalFor = what; this.mode = "discount"; this.preset = null;
          this.$refs.modeDiscount.checked = true; this.$refs.basisPercent.checked = true;
          this.$refs.discountValue.value = ""; this.$refs.overrideValue.value = ""; this.$refs.pin.value = "";
          this.$refs.approvalError.textContent = "";
          var scope = what.sale ? "sale" : "line", box = this.$refs.presets;
          box.textContent = "";
          this.discounts.filter(function (d) { return d.scope === scope; }).forEach(function (d) {
            var b = document.createElement("button");
            b.type = "button";
            b.className = "kx-btn-secondary";
            b.textContent = d.name;
            b.setAttribute("aria-pressed", "false");
            b.addEventListener("click", function () {
              self.preset = d;
              box.querySelectorAll("button").forEach(function (x) {
                var on = x === b;
                x.setAttribute("aria-pressed", on ? "true" : "false");
                x.classList.toggle("bg-iris", on); x.classList.toggle("text-on-iris", on);
              });
              self.$refs.discountValue.value = "";
            });
            box.appendChild(b);
          });
          if (!box.children.length) box.textContent = "No presets for this.";
          if (!this.supervisorsLoaded) {
            fetch(this.$root.dataset.supervisors, { credentials: "same-origin" })
              .then(function (r) { return r.json(); })
              .then(function (d) {
                var select = self.$refs.supervisor;
                select.textContent = "";
                (d.supervisors || []).forEach(function (s) {
                  var o = document.createElement("option"); o.value = s.id; o.textContent = s.name; select.appendChild(o);
                });
                if (!select.options.length) {
                  var o = document.createElement("option"); o.value = ""; o.textContent = "No supervisor with a PIN at this branch"; select.appendChild(o);
                }
                self.supervisorsLoaded = true;
              });
          }
          this.approving = true;
        },
        closeApproval: function () { this.approving = false; this.approvalFor = null; },
        pickMode: function (event) { this.mode = event.target.value; },
        clearPreset: function () {
          this.preset = null;
          this.$refs.presets.querySelectorAll("button").forEach(function (x) {
            x.setAttribute("aria-pressed", "false"); x.classList.remove("bg-iris", "text-on-iris");
          });
        },
        pinKey: function (event) {
          var key = event.currentTarget.dataset.pin, input = this.$refs.pin;
          if (key === "clear") input.value = "";
          else if (key === "back") input.value = input.value.slice(0, -1);
          else if (input.value.length < 6) input.value += key;
        },
        approve: function () {
          var self = this, what = this.approvalFor;
          var basis = this.$refs.basisAmount.checked ? "amount" : "percent";
          var kind = what.sale ? "sale_discount" : (this.mode === "override" ? "price_override" : "line_discount");
          var body = {
            kind: kind,
            supervisor_id: this.$refs.supervisor.value,
            pin: this.$refs.pin.value,
            product_id: what.line ? what.line.id : "",
            basis: basis,
            value: kind === "price_override" ? this.$refs.overrideValue.value : this.$refs.discountValue.value,
            preset_id: kind !== "price_override" && this.preset ? this.preset.id : "",
          };
          this.$refs.approveButton.disabled = true;
          this.post(this.$root.dataset.approvals, body).then(function (res) {
            self.$refs.approveButton.disabled = false;
            if (!res.ok) { self.$refs.pin.value = ""; self.$refs.approvalError.textContent = self.message(res.data); return; }
            var id = res.data.approval_id;
            var spec = self.preset && kind !== "price_override"
              ? { id: id, basis: self.preset.basis, value: parseFloat(self.preset.value) }
              : { id: id, basis: basis, value: cents(body.value) };
            if (kind === "sale_discount") self.saleDisc = spec;
            else if (kind === "price_override") what.line.override = { id: id, price: cents(body.value) };
            else what.line.disc = spec;
            self.closeApproval();
            self.renderCart();
          });
        },
        // ---- payment
        openPayment: function () {
          if (!this.lines.length) { this.$refs.saleError.textContent = "Add something to the sale first."; return; }
          var problem = this.orderProblem();
          if (problem) { this.$refs.saleError.textContent = problem; return; }
          if (this.isPlatform) {  // the platform pays: its tender takes the whole total
            var t = this.platforms.filter(function (p) { return p.id === this.$refs.platform.value; }, this)[0];
            this.payments = [{ tender_id: t.id, name: t.name, kind: "platform", amount: this.total, reference: this.$refs.platformRef.value.trim() }];
          }
          this.paying = true;
          var first = this.$refs.tenders.querySelector("[data-tender]");
          if (first && !this.tender) first.click();
          this.renderPayments();
        },
        closePayment: function () { this.paying = false; },
        pickTender: function (event) {
          var el = event.currentTarget;
          this.tender = { id: el.dataset.tender, kind: el.dataset.kind, name: el.dataset.name };
          this.$refs.tenders.querySelectorAll("[data-tender]").forEach(function (b) {
            var on = b === el;
            b.setAttribute("aria-checked", on ? "true" : "false");
            b.classList.toggle("border-2", on); b.classList.toggle("border-iris", on);
            b.classList.toggle("border-line", !on);
          });
          if (!this.$refs.amount.value) this.exact();
          this.$refs.amount.focus();
        },
        press: function (event) {
          var key = event.currentTarget.dataset.key, input = this.$refs.amount;
          input.value = key === "back" ? input.value.slice(0, -1) : input.value + key;
        },
        quickCash: function (event) { this.$refs.amount.value = event.currentTarget.dataset.cash; },
        exact: function () { var due = this.total - this.paid; this.$refs.amount.value = due > 0 ? due.toFixed(2) : ""; },
        get paid() { return this.payments.reduce(function (sum, p) { return sum + p.amount; }, 0); },
        get paidText() { return naira(this.paid); },
        get hasChange() { return this.payments.length > 0 && this.paid > this.total; },
        get changeText() { return "Change to give " + naira(this.paid - this.total) + " (from cash)"; },
        get stillToPay() { return this.payments.length > 0 && this.paid < this.total; },
        get dueText() { return naira(this.total - this.paid) + " still to pay"; },
        addPayment: function () {
          var amount = cents(this.$refs.amount.value);
          var reference = (this.$refs.reference.value || "").trim();
          if (!this.tender) { this.$refs.payError.textContent = "Choose how they're paying."; return false; }
          if (amount <= 0) { this.$refs.payError.textContent = "Enter the amount."; return false; }
          if (this.tender.kind !== "cash" && !reference) {
            this.$refs.payError.textContent = "Enter the " + this.tender.name.toLowerCase() + " reference.";
            return false;
          }
          this.payments.push({ tender_id: this.tender.id, name: this.tender.name, kind: this.tender.kind, amount: amount, reference: reference });
          this.$refs.amount.value = ""; this.$refs.reference.value = ""; this.$refs.payError.textContent = "";
          this.renderPayments();
          return true;
        },
        dropPayment: function (event) {
          var i = parseInt(event.currentTarget.closest("[data-payment]").dataset.payment, 10);
          this.payments.splice(i, 1);
          this.renderPayments();
        },
        renderPayments: function () {
          var list = this.$refs.payments, tpl = this.$refs.payment;
          if (!list) return;
          list.textContent = "";
          this.payments.forEach(function (p, i) {
            var el = tpl.content.firstElementChild.cloneNode(true);
            el.dataset.payment = String(i);
            el.querySelector("[data-text]").textContent = p.name + " " + naira(p.amount) + (p.reference ? " · ref " + p.reference : "");
            el.querySelector("button").setAttribute("aria-label", "Remove " + p.name + " " + naira(p.amount));
            list.appendChild(el);
          });
        },
        complete: function () {
          if (this.busy) return;
          if (this.$refs.amount.value && !this.addPayment()) return;
          if (this.paid < this.total) { this.$refs.payError.textContent = naira(this.total - this.paid) + " is still to pay."; return; }
          var self = this;
          this.busy = true;
          this.$refs.completeButton.disabled = true;
          if (this.offline) { this.queueSale(); return; }
          this.post(this.$root.dataset.sale, {
            client_ref: this.ref,
            customer_id: this.customer ? this.customer.id : "",
            lines: this.lines.map(function (l) {
              return {
                product_id: l.id, quantity: String(l.qty),
                override_approval: l.override ? l.override.id : "", discount_approval: l.disc ? l.disc.id : "",
                modifiers: (l.mods || []).map(function (m) { return m.id; }), note: l.note || "",
                order_line_id: l.orderLineId || "",
              };
            }),
            order_id: this.tab ? this.tab.id : "",
            order_type: this.tab ? "dine_in" : this.orderType,
            zone_id: this.isDelivery && this.zone ? this.zone.id : "",
            delivery_address: this.isDelivery ? this.$refs.address.value : "",
            contact_name: this.isDelivery ? this.$refs.contactName.value : "",
            contact_phone: this.isDelivery ? this.$refs.contactPhone.value : "",
            platform_ref: this.isPlatform ? this.$refs.platformRef.value : "",
            sale_discount_approval: this.saleDisc ? this.saleDisc.id : "",
            redeem_points: this.redeem ? String(this.redeem) : "",
            payments: this.payments.map(function (p) { return { tender_id: p.tender_id, amount: p.amount.toFixed(2), reference: p.reference }; }),
          }).then(function (res) {
            if (res.ok) { window.location.assign(res.data.url); return; }
            if (res.network) { self.showOnline(false); self.queueSale(); return; }
            self.busy = false;
            self.$refs.completeButton.disabled = false;
            self.$refs.payError.textContent = self.message(res.data);
          });
        },
        message: function (data) {
          var errors = (data && data.errors) || {};
          var keys = Object.keys(errors);
          return keys.length ? keys.map(function (k) { return errors[k]; }).join(" ") : "That didn't work. Try again.";
        },
        post: function (url, body) {
          return fetch(url, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": this.$root.dataset.csrf },
            body: JSON.stringify(body),
          }).then(function (r) {
            return r.json().then(function (data) { return { ok: r.ok, data: data }; }, function () { return { ok: false, data: {} }; });
          }, function () { return { ok: false, network: true, data: { errors: { form: "The till can't reach the server. Check the connection." } } }; });
        },
      };
    });

    // Closing a shift (ADR 0037, 15e): the count waits while this till's browser still holds
    // sales it kept offline; it sends them and lets the count go once they're all in.
    Alpine.data("shiftQueue", function () {
      return {
        left: [],
        problem: "",
        sentText: "",
        init: function () {
          var self = this;
          this.refresh().then(function () { if (self.left.length) self.send(); });
        },
        get waiting() { return this.left.length > 0; },
        get waitingTitle() {
          var n = this.left.length;
          return n + " sale" + (n === 1 ? " hasn't" : "s haven't") + " reached the server yet";
        },
        refresh: function () {
          var self = this;
          return kxQueue.all(this.$root.dataset.register).then(function (rows) {
            self.left = rows;
            var list = self.$refs.queueList;
            list.textContent = "";
            rows.forEach(function (r) {
              var li = document.createElement("li");
              li.className = "flex justify-between gap-3 px-4 py-2 text-body-sm";
              var a = document.createElement("span"); a.className = "font-mono"; a.textContent = r.till_ref + " · " + new Date(r.sold_at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
              var b = document.createElement("span"); b.className = "text-ink-3"; b.textContent = "Waiting";
              li.appendChild(a); li.appendChild(b); list.appendChild(li);
            });
            self.$refs.submit.disabled = rows.length > 0;
          }, function () { self.left = []; });
        },
        send: function () {
          var self = this, d = this.$root.dataset;
          return kxQueue.send(d.offline, d.csrf, d.register).then(function (res) {
            self.problem = res.problem === "offline" ? "The till is offline. They send when the connection returns." : res.problem;
            if (res.sent.length) {
              var numbers = res.sent.filter(function (s) { return s.number; }).map(function (s) { return s.number; });
              var held = res.sent.filter(function (s) { return s.held; }).length;
              var late = res.sent.filter(function (s) { return s.late; }).length;
              self.sentText = res.sent.length + " offline sale" + (res.sent.length === 1 ? "" : "s") + " sent" +
                (numbers.length ? ": " + numbers.join(", ") : "") + "." +
                (late ? " " + late + " joined this shift, marked late." : "") +
                (held ? " " + held + " wait for a POS Manager." : "");
            }
            return self.refresh();
          });
        },
      };
    });

    // POS cash count: each row's amount and the total, as the cashier types. The server
    // adds it up again.
    document.addEventListener("input", function (event) {
      var input = event.target;
      if (!input.matches || !input.matches("input[data-note]")) return;
      var form = input.form, total = 0;
      form.querySelectorAll("input[data-note]").forEach(function (el) {
        var note = parseFloat(el.dataset.note);
        var raw = parseFloat(String(el.value || "").replace(/[^0-9.]/g, "")) || 0;
        var amount = note === 1 ? raw : note * Math.floor(raw);
        total += amount;
        var cell = form.querySelector('[data-row-amount="' + el.dataset.note + '"]');
        if (cell) cell.textContent = "₦" + amount.toLocaleString("en-NG", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      });
      var out = form.querySelector("[data-count-total]");
      if (out) out.textContent = "₦" + total.toLocaleString("en-NG", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    });

    // Print buttons (receipts): window.print() without inline script, for the CSP.
    document.addEventListener("click", function (event) {
      var button = event.target.closest && event.target.closest("[data-print]");
      if (button) window.print();
    });

    // The kitchen screen (ADR 0037, 15d): with "Print new tickets" on (kept per device),
    // each ticket that appears in a refresh is copied into the print area and printed.
    // The station's browser needs kiosk printing so the dialog doesn't stop the kitchen.
    (function () {
      var KEY = "kx.kitchen.print";
      var seen = null;
      function ids(board) {
        var text = board && board.getAttribute("data-ticket-ids");
        return text ? text.split(",").filter(Boolean) : [];
      }
      function remember() {
        var board = document.getElementById("kitchen-board");
        if (board) seen = new Set(ids(board));
      }
      function setup() {
        var toggle = document.querySelector("[data-kitchen-print]");
        if (!toggle) return;
        toggle.checked = window.localStorage.getItem(KEY) === "1";
        toggle.addEventListener("change", function () {
          window.localStorage.setItem(KEY, toggle.checked ? "1" : "0");
        });
        remember();
      }
      if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", setup);
      else setup();
      document.addEventListener("htmx:afterSwap", function () {
        var board = document.getElementById("kitchen-board");
        var toggle = document.querySelector("[data-kitchen-print]");
        if (!board || !toggle) return;
        var fresh = ids(board).filter(function (id) { return seen && !seen.has(id); });
        remember();
        var area = document.querySelector("[data-kitchen-ticket]");
        if (!toggle.checked || !area || !fresh.length) return;
        area.replaceChildren();
        fresh.forEach(function (id) {
          var card = board.querySelector('[data-ticket="' + id + '"]');
          if (!card) return;
          var copy = card.cloneNode(true);
          copy.querySelectorAll("form").forEach(function (f) { f.remove(); });
          copy.classList.add("kx-receipt", "kx-receipt-80", "font-mono", "text-black", "bg-white");
          area.appendChild(copy);
        });
        window.print();
      });
    })();

    Alpine.data("toast", function () {
      return {
        visible: true,
        init: function () {
          var self = this;
          var persistent = this.$el.getAttribute("data-persistent") === "true";
          if (!persistent) setTimeout(function () { self.visible = false; }, 6000);
        },
        dismiss: function () { this.visible = false; },
      };
    });

    // Attendance: finds the browser's location for the clock-in form and previews the
    // photo. With data-required="true" (a geofenced branch) the button waits for it.
    Alpine.data("clockIn", function () {
      return {
        state: "idle",
        accuracy: null,
        photoUrl: "",
        required: false,
        init: function () {
          this.required = this.$root.getAttribute("data-required") === "true";
          this.locate();
        },
        locate: function () {
          var self = this;
          if (!navigator.geolocation) { self.state = "unavailable"; return; }
          self.state = "locating";
          navigator.geolocation.getCurrentPosition(function (pos) {
            self.$refs.lat.value = pos.coords.latitude.toFixed(6);
            self.$refs.lng.value = pos.coords.longitude.toFixed(6);
            self.$refs.acc.value = String(Math.round(pos.coords.accuracy));
            self.accuracy = Math.round(pos.coords.accuracy);
            self.state = "found";
          }, function (err) {
            self.state = err && err.code === 1 ? "denied" : "unavailable";
          }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
        },
        pickPhoto: function (e) {
          var self = this;
          var file = e.target.files && e.target.files[0];
          if (!file) { self.photoUrl = ""; return; }
          // The CSP allows data: images, not blob: URLs.
          var reader = new FileReader();
          reader.onload = function () { self.photoUrl = String(reader.result); };
          reader.readAsDataURL(file);
        },
        get locating() { return this.state === "locating" || this.state === "idle"; },
        get found() { return this.state === "found"; },
        get denied() { return this.state === "denied"; },
        get unavailable() { return this.state === "unavailable"; },
        get blocked() { return this.required && this.state !== "found"; },
        get foundText() { return this.accuracy ? "Location found (within " + this.accuracy + " m)" : "Location found"; },
        get hasPhoto() { return this.photoUrl !== ""; },
        get noPhoto() { return this.photoUrl === ""; },
        get photoLabel() { return this.photoUrl ? "Photo ready. Tap to retake" : "Take a photo"; },
      };
    });

    // Sends a form as soon as a file is chosen (e.g. a receipt), so one tap is enough.
    Alpine.data("autoSubmit", function () {
      return {
        send: function () {
          var form = this.$root;
          if (form.requestSubmit) form.requestSubmit();
          else form.submit();
        },
      };
    });

    // The reorder page: each row's cost as its quantity is typed, and what's chosen (20b).
    Alpine.data("reorderTotals", function () {
      function naira(kobo) {
        return "₦" + (kobo / 100).toLocaleString("en-NG", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      }
      return {
        init: function () { this.count(); },
        chooseAll: function () {
          var on = this.$refs.all.checked;
          this.$root.querySelectorAll('input[name^="pick-"]').forEach(function (box) { box.checked = on; });
          this.count();
        },
        count: function () {
          var chosen = 0, total = 0, boxes = 0;
          this.$root.querySelectorAll('input[name^="quantity-"]').forEach(function (el) {
            var row = el.closest("tr");
            var quantity = parseFloat(el.value.replace(/,/g, "")) || 0;
            var cost = Math.round(quantity * parseFloat(el.getAttribute("data-price")) * 100);
            var box = row.querySelector('input[name^="pick-"]');
            row.querySelector("[data-cost]").textContent = naira(cost);
            boxes += 1;
            if (box.checked) { chosen += 1; total += cost; }
          });
          if (!this.$refs.summary) return;
          this.$refs.all.checked = boxes > 0 && chosen === boxes;
          this.$refs.all.indeterminate = chosen > 0 && chosen < boxes;
          this.$refs.summary.textContent = chosen + (chosen === 1 ? " item" : " items") + " chosen" + (chosen ? ", about " + naira(total) : "");
        },
      };
    });

    // Journal line editors: live debit and credit totals, and whether they balance.
    Alpine.data("journalTotals", function () {
      function kobo(root, name) {
        var total = 0;
        root.querySelectorAll('input[name="' + name + '"]').forEach(function (el) {
          var value = parseFloat((el.value || "").replace(/[,\s₦]/g, ""));
          if (!isNaN(value)) total += Math.round(value * 100);
        });
        return total;
      }
      function naira(k) {
        return "₦" + (k / 100).toLocaleString("en-NG", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      }
      return {
        debit: "₦0.00",
        credit: "₦0.00",
        difference: "",
        balanced: false,
        unbalanced: false,
        init: function () { this.recalc(); },
        recalc: function () {
          var d = kobo(this.$root, "debit");
          var c = kobo(this.$root, "credit");
          this.debit = naira(d);
          this.credit = naira(c);
          this.balanced = d === c && d > 0;
          this.unbalanced = d !== c;
          this.difference = d === c ? "" : "Out by " + naira(Math.abs(d - c));
        },
      };
    });

    // Sales document lines (ADR 0024): net per row and VAT at the standard rate, rounded
    // per line to the kobo as the server does. The server's figures are the ones that count.
    Alpine.data("salesTotals", function () {
      function num(el) {
        var value = parseFloat(((el && el.value) || "").replace(/[,\s₦]/g, ""));
        return isNaN(value) ? 0 : value;
      }
      function naira(k) {
        return "₦" + (k / 100).toLocaleString("en-NG", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      }
      return {
        net: "₦0.00",
        vat: "₦0.00",
        total: "₦0.00",
        init: function () { this.recalc(); },
        recalc: function () {
          var rate = parseFloat(this.$root.getAttribute("data-vat-rate") || "0") || 0;
          var net = 0;
          var vat = 0;
          this.$root.querySelectorAll("[data-line]").forEach(function (row) {
            var qtyEl = row.querySelector('input[name="quantity"]');
            var qty = qtyEl && qtyEl.value.trim() === "" ? 1 : num(qtyEl);
            var line = Math.round(qty * num(row.querySelector('input[name="unit_price"]')) * 100);
            var code = row.querySelector('select[name="vat_code"]');
            net += line;
            if (code && code.value === "standard") vat += Math.round((line * rate) / 100);
            var cell = row.querySelector("[data-line-net]");
            if (cell) cell.textContent = line ? naira(line) : "";
          });
          this.net = naira(net);
          this.vat = naira(vat);
          this.total = naira(net + vat);
        },
      };
    });

    Alpine.data("liveClock", function () {
      return {
        time: "",
        timer: null,
        init: function () {
          var self = this;
          var tz = this.$el.getAttribute("data-tz") || undefined;
          self.time = this.$el.textContent.trim();
          function tick() {
            try {
              self.time = new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: tz });
            } catch (e) { /* keep the server's time */ }
          }
          tick();
          self.timer = setInterval(tick, 15000);
        },
        destroy: function () { clearInterval(this.timer); },
      };
    });

    // Chat (ADR 0034). The socket only says what changed; content comes from ordinary
    // routes, which check membership. One fetch of new messages at a time, and messages
    // already on the page are never added twice.
    Alpine.data("chatRoom", function () {
      return {
        socket: null,
        closing: false,
        retry: 1000,
        busy: false,
        again: false,
        fileName: "",
        conversation: "",
        init: function () {
          var self = this;
          this.conversation = this.$el.getAttribute("data-conversation") || "";
          this.scrollDown();
          this.connect();
          this.onSent = function () { self.resetComposer(); self.fetchNew(); };
          document.body.addEventListener("chat-sent", this.onSent);
        },
        destroy: function () {
          this.closing = true;
          document.body.removeEventListener("chat-sent", this.onSent);
          if (this.socket) this.socket.close();
        },
        connect: function () {
          var self = this;
          if (!("WebSocket" in window)) return;
          var scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
          var ws = new WebSocket(scheme + "//" + window.location.host + "/ws/chat");
          this.socket = ws;
          ws.onopen = function () { self.retry = 1000; };
          ws.onmessage = function (e) {
            try { self.handle(JSON.parse(e.data)); } catch (err) { /* ignore a bad notice */ }
          };
          ws.onclose = function (e) {
            if (self.closing) return;
            if (e.code === 4401) { window.location.reload(); return; }  // signed out
            if (e.code === 4403) return;
            setTimeout(function () { if (!self.closing) self.connect(); }, self.retry);
            self.retry = Math.min(self.retry * 2, 30000);
          };
        },
        handle: function (ev) {
          var here = ev.conversation === this.conversation;
          if (ev.type === "message") {
            if (here) this.fetchNew(); else this.refreshList();
          } else if (ev.type === "changed" && here) {
            this.refreshMessage(ev.message);
            this.refresh("/chat/" + this.conversation + "/pins", "chat-pins");
          } else if (ev.type === "read" && here) {
            this.refresh("/chat/" + this.conversation + "/receipt", "chat-receipt");
          } else if (ev.type === "members") {
            if (here) window.location.reload(); else this.refreshList();
          }
        },
        get: function (url) {
          return fetch(url, { headers: { "HX-Request": "true" }, credentials: "same-origin" })
            .then(function (r) { return r.ok ? r.text() : ""; });
        },
        lastId: function () {
          var items = this.$refs.stream ? this.$refs.stream.querySelectorAll("[data-message-id]") : [];
          return items.length ? items[items.length - 1].getAttribute("data-message-id") : "";
        },
        nearBottom: function () {
          var s = this.$refs.stream;
          return !s || s.scrollHeight - s.scrollTop - s.clientHeight < 120;
        },
        scrollDown: function () {
          var s = this.$refs.stream;
          if (s) s.scrollTop = s.scrollHeight;
        },
        fetchNew: function () {
          var self = this;
          if (!this.conversation || !this.$refs.stream) return;
          if (this.busy) { this.again = true; return; }
          this.busy = true;
          var stick = this.nearBottom();
          this.get("/chat/" + this.conversation + "/messages?after=" + this.lastId())
            .then(function (html) { self.append(html, stick); })
            .finally(function () {
              self.busy = false;
              if (self.again) { self.again = false; self.fetchNew(); return; }
              self.refreshList();
              self.refresh("/chat/" + self.conversation + "/receipt", "chat-receipt");
              // An AI agent's status line (ADR 0041 18d): working, waiting for you…
              if (document.getElementById("chat-bot")) self.refresh("/chat/" + self.conversation + "/bot", "chat-bot");
            });
        },
        append: function (html, stick) {
          var stream = this.$refs.stream;
          var tpl = document.createElement("template");
          tpl.innerHTML = html;
          var empty = stream.querySelector("[data-chat-empty]");
          if (empty && tpl.content.querySelector("[data-message-id]")) empty.remove();
          Array.prototype.slice.call(tpl.content.children).forEach(function (node) {
            var id = node.getAttribute("data-message-id");
            if (!id || document.getElementById("msg-" + id)) return;
            stream.appendChild(node);
            if (window.htmx) window.htmx.process(node);
          });
          if (stick) this.scrollDown();
        },
        refreshMessage: function (id) {
          this.get("/chat/" + this.conversation + "/messages/" + id).then(function (html) {
            var old = document.getElementById("msg-" + id);
            if (!old || !html) return;
            var tpl = document.createElement("template");
            tpl.innerHTML = html.trim();
            var node = tpl.content.firstElementChild;
            if (!node) return;
            old.replaceWith(node);
            if (window.htmx) window.htmx.process(node);
          });
        },
        refresh: function (url, targetId) {
          this.get(url).then(function (html) {
            var target = document.getElementById(targetId);
            if (target) {
              target.innerHTML = html;
              if (window.htmx) window.htmx.process(target);
            }
          });
        },
        refreshList: function () {
          this.refresh("/chat/list?current=" + this.conversation, "chat-list");
        },
        resetComposer: function () {
          var form = document.getElementById("chat-composer");
          if (form) form.reset();
          var error = document.getElementById("chat-composer-error");
          if (error) error.innerHTML = "";
          this.fileName = "";
        },
        fileChosen: function (e) {
          var file = e.target.files && e.target.files[0];
          this.fileName = file ? file.name : "";
        },
        sendOnEnter: function (e) {
          if (e.shiftKey || e.isComposing) return;  // Shift+Enter makes a new line
          e.preventDefault();
          var form = document.getElementById("chat-composer");
          if (form && form.requestSubmit) form.requestSubmit();
        },
      };
    });

    // Customer conversations (ADR 0042, 19b). The messages stay at the newest one unless
    // the person has scrolled up to read.
    Alpine.data("threadScroll", function () {
      return {
        stick: true,
        watcher: null,
        init: function () {
          var self = this;
          var root = this.$root;
          this.onLoad = function () { self.settle(); };  // photos grow the page as they load
          root.addEventListener("load", this.onLoad, true);
          this.watcher = new MutationObserver(this.onLoad);
          this.watcher.observe(root, { childList: true });
          this.$nextTick(function () { self.settle(); });
        },
        destroy: function () {
          if (this.watcher) this.watcher.disconnect();
          this.$root.removeEventListener("load", this.onLoad, true);
        },
        settle: function () { if (this.stick) this.$root.scrollTop = this.$root.scrollHeight; },
        moved: function () {
          var r = this.$root;
          this.stick = r.scrollHeight - r.scrollTop - r.clientHeight < 80;
        },
      };
    });

    // Who a chat may be given to: a menu with a filter over names already on the page.
    // Hides the items whose data-name doesn't hold what was typed. Returns how many show.
    function filterNamed(field, list) {
      var q = field.value.trim().toLowerCase();
      var shown = 0;
      list.querySelectorAll("[data-name]").forEach(function (el) {
        var match = q === "" || el.getAttribute("data-name").indexOf(q) !== -1;
        el.classList.toggle("hidden", !match);
        if (match) shown += 1;
      });
      return shown;
    }

    Alpine.data("colleagues", function () {
      return {
        open: false,
        toggle: function () {
          var self = this;
          this.open = !this.open;
          if (this.open) this.$nextTick(function () { if (self.$refs.find) self.$refs.find.focus(); });
        },
        close: function () { this.open = false; },
        filter: function () { filterNamed(this.$refs.find, this.$refs.people); },
      };
    });

    // Conversations settings: which WhatsApp templates staff may send (19c).
    Alpine.data("templateSwitches", function () {
      return {
        nothing: false,
        filter: function () { this.nothing = filterNamed(this.$refs.find, this.$refs.list) === 0; },
        recount: function () {
          if (this.$refs.count) this.$refs.count.textContent = this.$refs.list.querySelectorAll("input:checked").length;
        },
      };
    });

    // WhatsApp's templates after 24 hours: choose one, fill in its blanks with a live
    // preview, send (19c). Each template has its own form, shown when chosen.
    Alpine.data("templatePicker", function () {
      // As the server tidies a blank, so the preview is what the customer gets.
      function tidy(value) {
        return value.replace(/\s+/g, " ").replace(/(^|[\s(])"/g, "$1\u201C").replace(/"/g, "\u201D")
          .replace(/'/g, "\u2019").replace(/[<>]/g, "").trim();
      }
      return {
        chosen: "",
        nothing: false,
        init: function () {
          var id = this.$root.dataset.chosen;
          if (id) this.open(id, true);
        },
        get choosing() { return this.chosen === ""; },
        filter: function () { this.nothing = filterNamed(this.$refs.find, this.$refs.list) === 0; },
        choose: function (e) { this.open(e.currentTarget.dataset.id, false); },
        open: function (id, failed) {
          this.chosen = id;
          this.$root.querySelectorAll("form[data-template]").forEach(function (form) {
            form.classList.toggle("hidden", form.dataset.template !== id);
          });
          var form = this.$root.querySelector('form[data-template="' + id + '"]');
          if (!form) { this.chosen = ""; return; }
          this.show(form);
          var first = (failed && form.querySelector("[aria-invalid]")) || form.querySelector("input[type=text]") || form.querySelector("h3");
          this.$nextTick(function () { first.focus(); });
        },
        back: function () {
          var id = this.chosen;
          this.chosen = "";
          this.$root.querySelectorAll("form[data-template]").forEach(function (form) { form.classList.add("hidden"); });
          var from = this.$root.querySelector('button[data-id="' + id + '"]');
          this.$nextTick(function () { if (from) from.focus(); });
        },
        preview: function (e) { this.show(e.currentTarget); },
        show: function (form) {
          form.querySelectorAll("[data-blank]").forEach(function (el) {
            var field = form.elements[el.dataset.blank];
            el.textContent = (field && tidy(field.value)) || el.dataset.empty;
          });
        },
      };
    });

    // The reply box: a reply to the customer, or a private note for staff. Enter makes a
    // new line; only the button sends.
    Alpine.data("replyBox", function () {
      var on = "border-iris font-semibold text-iris";
      var off = "border-transparent text-ink-2 hover:text-ink";
      return {
        mode: "reply",
        closed: false,
        retry: false,
        fileLabel: "",
        init: function () {
          var d = this.$root.dataset;
          this.mode = d.mode;
          this.retry = d.retry === "1";
          this.readClosed();
          // WhatsApp's 24 hours can run out, or start again, while the chat is open.
          this.onSwap = this.readClosed.bind(this);
          document.body.addEventListener("htmx:oobAfterSwap", this.onSwap);
        },
        destroy: function () { document.body.removeEventListener("htmx:oobAfterSwap", this.onSwap); },
        readClosed: function () {
          var notice = document.getElementById("reply-notice");
          this.closed = !!notice && notice.dataset.closed === "1";
        },
        get isReply() { return this.mode === "reply"; },
        get isNote() { return this.mode === "note"; },
        get blocked() { return this.closed && this.mode === "reply"; },
        get typing() { return !this.blocked; },
        get hasFile() { return this.fileLabel !== ""; },
        get replyTab() { return this.mode === "reply" ? on : off; },
        get noteTab() { return this.mode === "note" ? on : off; },
        get tone() { return this.mode === "note" ? "bg-warning-bg" : ""; },
        get attachClass() { return this.blocked ? "pointer-events-none opacity-50" : ""; },
        get action() {
          if (this.retry) return "Try again";
          return this.mode === "note" ? "Add note" : "Send";
        },
        get placeholder() {
          if (this.mode === "note") return "Write a note only staff can see…";
          return "Write a reply to " + this.$root.dataset.name + "…";
        },
        get hint() {
          if (this.mode === "note") return "Customers never see notes";
          return "Sent as " + this.$root.dataset.sender + " on " + this.$root.dataset.channel;
        },
        toReply: function () { this.mode = "reply"; this.focus(); },
        toNote: function () { this.mode = "note"; this.focus(); },
        focus: function () {
          var self = this;
          this.$nextTick(function () { if (self.$refs.text) self.$refs.text.focus(); });
        },
        fileChosen: function (e) {
          var file = e.target.files && e.target.files[0];
          if (!file) { this.fileLabel = ""; return; }
          var kb = file.size / 1024;
          this.fileLabel = file.name + " · " + (kb < 1024 ? Math.max(1, Math.round(kb)) + " KB" : (kb / 1024).toFixed(1) + " MB");
        },
        removeFile: function () { this.$refs.file.value = ""; this.fileLabel = ""; },
      };
    });

    Alpine.data("copyText", function () {
      return {
        copied: false,
        get notCopied() { return !this.copied; },
        copy: function () {
          var self = this;
          var text = this.$el.getAttribute("data-copy");
          // Or what's in a field now, edits included (an agent's reply, 18f).
          var from = this.$el.getAttribute("data-copy-from");
          var field = from ? document.getElementById(from) : null;
          if (field) { text = field.value; }
          if (navigator.clipboard && text) {
            navigator.clipboard.writeText(text).then(function () {
              self.copied = true;
              setTimeout(function () { self.copied = false; }, 1600);
            });
          }
        },
      };
    });
  });

  // ------------------------------------------------------------- "Go back" buttons
  document.addEventListener("click", function (e) {
    var target = e.target instanceof Element ? e.target.closest("[data-history-back]") : null;
    if (target) {
      e.preventDefault();
      if (window.history.length > 1) window.history.back();
      else window.location.assign("/");
    }
  });

  // ------------------------------------------------------------- keyboard: Ctrl/Cmd+K
  document.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      var search = document.getElementById("global-search");
      if (search) {
        e.preventDefault();
        search.focus();
      }
    }
  });

  // ------------------------------------------------------------- progress bars
  // Inline style attributes are blocked by the CSP; setting styles from script is not.
  function initProgress(root) {
    (root || document).querySelectorAll("[data-progress]").forEach(function (el) {
      var value = Math.max(0, Math.min(100, parseFloat(el.getAttribute("data-progress")) || 0));
      el.style.width = value + "%";
    });
  }

  // ------------------------------------------------------------- HTMX hooks
  // Phones: bring the current section tab into view in its scrolling row.
  function initTabs() {
    var on = document.querySelector("[data-kx-tabs] [aria-current]");
    if (on && on.scrollIntoView) on.scrollIntoView({ block: "nearest", inline: "center" });
  }

  function initAll(root) {
    initCountUps(root);
    initProgress(root);
    initTabs();
  }
  document.addEventListener("DOMContentLoaded", function () { initAll(document); });
  document.addEventListener("htmx:afterSwap", function (e) { initAll(e.target); });
})();
