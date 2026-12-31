"use strict";

const phonePush = (() => {
  const TIMEOUT_MS = 8000;
  const WORKER_MS = 10_000;
  const BROWSER_MS = 5000;
  const node = (id) => document.getElementById(id);
  let on = false;
  let checks = 0;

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
    await pushLeave.finished(BROWSER_MS);
    const ready = navigator.serviceWorker.ready;
    return (await pushLeave.inTime(ready, WORKER_MS, "the app is not installed correctly")).pushManager;
  }

  const answer = (promise) => pushLeave.inTime(promise, BROWSER_MS, "the browser did not answer");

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

  async function join(push, existing, key, mine) {
    try {
      const subscription = existing || (await push.subscribe({ userVisibleOnly: true, applicationServerKey: key }));
      if (mine === checks) await hub("/api/push/subscribe", subscription.toJSON());
    } finally {
      if (mine !== checks) await pushLeave.leave();
    }
  }

  async function subscribe(push, existing, mine) {
    const key = keyBytes((await hub("/api/push/key")).key);
    if (mine !== checks) return;
    let subscription = existing;
    if (subscription && !sameKey(subscription, key)) {
      await answer(pushLeave.leave());
      if (mine !== checks) return;
      subscription = null;
    }
    await pushLeave.track(join(push, subscription, key, mine));
    if (mine !== checks) return;
    show("Alerts are on for this phone.", { active: true });
  }

  async function start() {
    const mine = ++checks;
    if (!pushLeave.SUPPORTED) {
      show("This browser cannot show alerts. On an iPhone, add the app to the home screen first.", { active: false, usable: false });
      return;
    }
    show("Checking alerts.", { active: false, usable: false });
    try {
      const push = await manager();
      const existing = await answer(push.getSubscription());
      if (mine !== checks) return;
      if (existing && Notification.permission === "granted") await subscribe(push, existing, mine);
      else show("Alerts are off for this phone.", { active: false });
    } catch (error) {
      if (mine === checks) show(`Alerts may not arrive: ${error.message}.`, { active: false });
    }
  }

  async function turnOn() {
    const mine = ++checks;
    if ((await Notification.requestPermission()) !== "granted") {
      show("Alerts are blocked. Allow notifications for this app in the phone settings.", { active: false });
      return;
    }
    const push = await manager();
    await subscribe(push, await answer(push.getSubscription()), mine);
  }

  const tellHub = (subscription) => hub("/api/push/unsubscribe", { endpoint: subscription.endpoint });

  async function turnOff() {
    const mine = ++checks;
    const showOff = (text) => { if (mine === checks) show(text, { active: false }); };
    const leaving = pushLeave.leave();
    const told = leaving.then(async (left) => {
      showOff("Alerts are off for this phone.");
      if (left) await tellHub(left).catch((error) => showOff(`This phone is off, but ${error.message}.`));
    });
    told.catch(() => {});
    await answer(leaving);
    await told;
  }

  function forget({ tell = true } = {}) {
    checks += 1;
    return pushLeave.forget(tell ? tellHub : undefined);
  }

  node("alerts").addEventListener("click", async () => {
    const wanted = !on;
    node("alerts").disabled = true;
    const work = wanted ? turnOn() : turnOff();
    const mine = checks;
    try {
      await work;
    } catch (error) {
      if (mine === checks) show(wanted ? `Alerts are not on: ${error.message}.` : `Alerts may still be on: ${error.message}.`, { active: !wanted });
    }
  });

  return { start, forget };
})();
