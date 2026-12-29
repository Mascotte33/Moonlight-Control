"use strict";

(() => {
  const REFUSED = "The hub refused this token (401). Check it and enter it again.";
  const STILL_ON = "Alerts may still arrive on this phone. Block notifications for this app in the phone settings.";
  const node = (id) => document.getElementById(id);

  function cardFor(row) {
    const card = node("card").content.firstElementChild.cloneNode(true);
    card.href = `worker.html?worker=${encodeURIComponent(row.name)}`;
    return card;
  }

  function render(view, nowMs) {
    window.stopAll?.update(view);
    const problem = view.problem;
    node("hub-status").textContent = problem ? `Problem: ${problem}` : `${view.rows.length} workers`;
    node("hub-status").dataset.problem = String(Boolean(problem));
    const names = view.rows.map((row) => row.name).join("\n");
    if (node("fleet").dataset.names !== names) {
      node("fleet").dataset.names = names;
      cardPictures.keep(view.rows.map((row) => row.name));
      node("fleet").replaceChildren(...view.rows.map(cardFor));
    }
    view.rows.forEach((row, i) => {
      const card = node("fleet").children[i];
      const { kind } = fillCard(card, row, view, nowMs);
      const reachable = kind !== "unreachable" && row.status !== "unreachable";
      cardPictures.show(card, row.name, { reachable, running: kind === "running" });
    });
    cardPictures.ask();
  }

  function withStopAll(text) {
    return [window.stopAll?.close(), text].filter(Boolean).join(" ");
  }

  function showLogin(error) {
    cardPictures.clear();
    node("fleet").replaceChildren();
    delete node("fleet").dataset.names;
    node("board").hidden = true;
    node("login").hidden = false;
    node("error").textContent = error;
    node("error").hidden = !error;
  }

  function showBoard() {
    node("login").hidden = true;
    node("error").hidden = true;
    node("board").hidden = false;
    node("hub-status").textContent = "Loading the fleet";
    feed.start();
    phonePush.start();
  }

  const feed = fleetFeed({
    render,
    async refused() {
      phoneToken.forget();
      const refusal = withStopAll(REFUSED);
      showLogin(refusal);
      const alerts = await phonePush.forget({ tell: false });
      if (alerts === "none" || node("login").hidden) return;
      showLogin(`${refusal} ${alerts === "off" ? "Alerts are now off for this phone." : STILL_ON}`);
    },
  });

  node("login").addEventListener("submit", (event) => {
    event.preventDefault();
    const token = node("token").value.trim();
    node("token").value = "";
    if (!phoneToken.usable(token)) {
      showLogin("The token has characters that a token never has. Copy it again.");
      return;
    }
    phoneToken.save(token);
    showBoard();
  });

  node("forget").addEventListener("click", async () => {
    feed.stop();
    cardPictures.clear();
    node("forget").disabled = true;
    localStorage.removeItem(phoneToken.KEY);
    const alerts = await phonePush.forget();
    node("forget").disabled = false;
    phoneToken.forget();
    showLogin(withStopAll(alerts === "unknown" ? STILL_ON : ""));
  });

  if (phoneToken.present()) showBoard();
  else showLogin("");
})();
