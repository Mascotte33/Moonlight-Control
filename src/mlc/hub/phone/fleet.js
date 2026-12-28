"use strict";

(() => {
  const node = (id) => document.getElementById(id);

  function cardFor(row) {
    const card = node("card").content.firstElementChild.cloneNode(true);
    card.href = `worker.html?worker=${encodeURIComponent(row.name)}`;
    return card;
  }

  function render(view, nowMs) {
    const problem = view.problem;
    node("hub-status").textContent = problem ? `Problem: ${problem}` : `${view.rows.length} workers`;
    node("hub-status").dataset.problem = String(Boolean(problem));
    const names = view.rows.map((row) => row.name).join("\n");
    if (node("fleet").dataset.names !== names) {
      node("fleet").dataset.names = names;
      node("fleet").replaceChildren(...view.rows.map(cardFor));
    }
    view.rows.forEach((row, i) => fillCard(node("fleet").children[i], row, view, nowMs));
  }

  function showLogin(error) {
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
    refused() {
      phoneToken.forget();
      showLogin("The hub refused this token (401). Check it and enter it again.");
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
    node("forget").disabled = true;
    localStorage.removeItem(phoneToken.KEY);
    await phonePush.forget();
    node("forget").disabled = false;
    phoneToken.forget();
    showLogin("");
  });

  if (phoneToken.present()) showBoard();
  else showLogin("");
})();
