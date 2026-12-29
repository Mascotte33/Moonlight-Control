"use strict";

const phonePush = (() => {
  const TIMEOUT_MS = 8000;
  const WORKER_MS = 10_000;
  const FORGET_MS = 3000;
  const SUPPORTED = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const node = (id) => document.getElementById(id);
  let on = false;
  let leaving = Promise.resolve();

  function show(text, { active = on, usable = true } = {}) {
    on = active;
    node("alerts-status").textContent = text;
    node("alerts").textContent = on ? "Turn alerts off" : "Turn alerts on";
    node("alerts").disabled = !usable;
  }

  function keyBytes(key) {
    const text = atob(key.replaceAll("-", "+").replaceAll("_", "/"));
    return Uint8Array.from(text, (char) => char.charCodeAt(0));
  }

  function sameKey(subscription, key) {
    const used = new Uint8Array(subscription.options.applicationServerKey || []);
    return used.length === key.length && used.every((byte, i) => byte === key[i]);
  }

  async function manager() {
    const late = new Promise((_, reject) => {
      setTimeout(() => reject(new Error("the app is not installed correctly")), WORKER_MS);
    });
    return (await Promise.race([navigator.serviceWorker.ready, late])).pushManager;
  }

  async function hub(path, json) {
    const reply = await agentRequest(path, {
      method: json === undefined ? "GET" : "POST",
      json,
      timeoutMs: TIMEOUT_MS,
      read: (r) => (r.status === 204 ? null : r.json()),
    });
    if (reply.status === 404) throw new Error("alerts are not set up on the hub");
    if (reply.status === null) throw new Error(`the hub did not answer (${reply.error})`);
    if (reply.status >= 300) throw new Error(`the hub said ${reply.status}${replyDetail(reply.body)}`);
    return reply.body;
  }

  async function subscribe(push, existing) {
    const key = keyBytes((await hub("/api/push/key")).key);
    let subscription = existing;
    if (subscription && !sameKey(subscription, key)) {
      await subscription.unsubscribe();
      subscription = null;
    }
    subscription ||= await push.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    await hub("/api/push/subscribe", subscription.toJSON());
    show("Alerts are on for this phone.", { active: true });
  }

  async function start() {
    if (!SUPPORTED) {
      show("This browser cannot show alerts. On an iPhone, add the app to the home screen first.", { active: false, usable: false });
      return;
    }
    show("Checking alerts.", { active: false, usable: false });
    await leaving;
    try {
      const push = await manager();
      const existing = await push.getSubscription();
      if (existing && Notification.permission === "granted") await subscribe(push, existing);
      else show("Alerts are off for this phone.", { active: false });
    } catch (error) {
      show(`Alerts may not arrive: ${error.message}.`, { active: false });
    }
  }

  async function turnOn() {
    if ((await Notification.requestPermission()) !== "granted") {
      show("Alerts are blocked. Allow notifications for this app in the phone settings.", { active: false });
      return;
    }
    const push = await manager();
    await subscribe(push, await push.getSubscription());
  }

  async function leave() {
    const registration = await navigator.serviceWorker.getRegistration();
    const push = registration && registration.pushManager;
    const subscription = push ? await push.getSubscription() : null;
    if (!subscription) return null;
    if (!(await subscription.unsubscribe()) && (await push.getSubscription())) {
      throw new Error("the browser kept the subscription");
    }
    return subscription;
  }

  const tellHub = (subscription) => hub("/api/push/unsubscribe", { endpoint: subscription.endpoint });

  async function turnOff() {
    const left = await leave();
    show("Alerts are off for this phone.", { active: false });
    if (!left) return;
    try {
      await tellHub(left);
    } catch (error) {
      show(`This phone is off, but ${error.message}.`, { active: false });
    }
  }

  async function forget({ tell = true } = {}) {
    if (!SUPPORTED) return "none";
    let outcome = "unknown";
    const left = leave().then((subscription) => {
      outcome = subscription ? "off" : "none";
      return subscription;
    });
    leaving = left.catch(() => {});
    const told = left.then((subscription) => (subscription && tell ? tellHub(subscription) : null));
    const late = new Promise((resolve) => { setTimeout(resolve, FORGET_MS); });
    await Promise.race([told.catch(() => {}), late]);
    return outcome;
  }

  node("alerts").addEventListener("click", async () => {
    const wanted = !on;
    node("alerts").disabled = true;
    try {
      await (wanted ? turnOn() : turnOff());
    } catch (error) {
      show(wanted ? `Alerts are not on: ${error.message}.` : `Alerts may still be on: ${error.message}.`, { active: !wanted });
    }
  });

  return { start, forget };
})();
