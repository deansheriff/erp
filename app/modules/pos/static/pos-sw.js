/* The till's service worker (ADR 0037, stage 15e). It keeps the till page, its catalogue
   and the app's static files so a till can keep selling without the server. It stores
   no sales: the till queues those in IndexedDB and sends them itself. */
"use strict";

var CACHE = "kx-pos-v1";
var TILL = /^\/pos\/till\/[0-9a-f-]{36}$/;
var CATALOGUE = /^\/pos\/till\/[0-9a-f-]{36}\/catalogue\.json$/;

self.addEventListener("install", function () { self.skipWaiting(); });

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (names) {
      return Promise.all(names.filter(function (n) { return n !== CACHE; }).map(function (n) { return caches.delete(n); }));
    }).then(function () { return self.clients.claim(); })
  );
});

// The network first, kept for later; the copy when the network fails.
function networkFirst(request) {
  return fetch(request).then(function (response) {
    if (response.ok && !response.redirected) {
      var copy = response.clone();
      caches.open(CACHE).then(function (cache) { cache.put(request, copy); });
    }
    return response;
  }).catch(function () {
    return caches.open(CACHE).then(function (cache) {
      return cache.match(request, { ignoreSearch: true }).then(function (hit) {
        return hit || Response.error();
      });
    });
  });
}

// Static files are versioned in their URL: the copy first, refreshed in the background.
function cacheFirst(request) {
  return caches.open(CACHE).then(function (cache) {
    return cache.match(request).then(function (hit) {
      var fresh = fetch(request).then(function (response) {
        if (response.ok) cache.put(request, response.clone());
        return response;
      });
      return hit || fresh;
    });
  });
}

self.addEventListener("fetch", function (event) {
  var request = event.request;
  if (request.method !== "GET") return;
  var url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (TILL.test(url.pathname) || CATALOGUE.test(url.pathname)) {
    event.respondWith(networkFirst(request));
  } else if (url.pathname.indexOf("/static/") === 0) {
    event.respondWith(cacheFirst(request));
  }
});
