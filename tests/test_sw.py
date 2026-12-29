from mlc.hub.phone_route import PHONE_DIR

SOURCE = (PHONE_DIR / "sw.js").read_text()


def test_the_shell_is_stored_only_as_a_whole():
    assert SOURCE.count(".addAll(") == 1
    assert ".put(" not in SOURCE


def test_a_new_service_worker_never_takes_over_a_page_that_is_still_loading():
    assert SOURCE.count("skipWaiting") == 1
    assert 'if (event.data === "take-over") self.skipWaiting();' in SOURCE
    scripts = (PHONE_DIR / "worker.html").read_text().split("</head>")[0].split("<script ")
    assert scripts[-1].startswith('src="register.js" defer>')
