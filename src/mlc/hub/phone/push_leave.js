"use strict";

const pushLeave = (() => {
  const FORGET_MS = 3000;
  const SUPPORTED = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const OUTCOME = {
    none: "",
    off: "Alerts are now off for this phone.",
    unknown: "Alerts may still arrive on this phone. Block notifications for this app in the phone settings.",
  };
  let leaving = Promise.resolve();

  function inTime(promise, ms, text) {
    const late = new Promise((_, reject) => { setTimeout(() => reject(new Error(text)), ms); });
    return Promise.race([promise, late]);
  }

  async function unsubscribe() {
    const registration = await navigator.serviceWorker.getRegistration();
    const push = registration && registration.pushManager;
    const subscription = push ? await push.getSubscription() : null;
    if (!subscription) return null;
    if (!(await subscription.unsubscribe()) && (await push.getSubscription())) {
      throw new Error("the browser kept the subscription");
    }
    return subscription;
  }

  function track(work) {
    leaving = Promise.allSettled([leaving, work]);
    return work;
  }

  const leave = () => track(unsubscribe());

  async function forget(tellHub = async () => {}) {
    if (!SUPPORTED) return "none";
    let outcome = "unknown";
    const told = leave().then((subscription) => {
      outcome = subscription ? "off" : "none";
      return subscription && tellHub(subscription);
    });
    await inTime(told, FORGET_MS, "timeout").catch(() => {});
    return outcome;
  }

  const finished = (ms) => inTime(leaving, ms, "the browser is still turning alerts off, try again or reload the app");

  return { SUPPORTED, OUTCOME, inTime, track, leave, forget, finished };
})();
