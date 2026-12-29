(subscription) => {
  const kept = () => localStorage.getItem("fake-push");
  const live = (key) => ({
    options: { applicationServerKey: Uint8Array.from(JSON.parse(key)).buffer },
    endpoint: subscription.endpoint,
    toJSON: () => subscription,
    unsubscribe: async () => { localStorage.removeItem("fake-push"); return true; },
  });
  PushManager.prototype.getSubscription = async () => (kept() ? live(kept()) : null);
  PushManager.prototype.subscribe = async ({ userVisibleOnly, applicationServerKey }) => {
    if (!userVisibleOnly || applicationServerKey.length !== 65) throw new Error("bad options");
    localStorage.setItem("fake-push", JSON.stringify([...applicationServerKey]));
    return live(kept());
  };
}
