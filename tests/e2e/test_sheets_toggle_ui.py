def test_sheets_toggle_opens_url_input(page, app_url):
    page.goto(app_url)
    toggle = page.locator("#sheets-toggle-button")
    panel = page.locator("#sheets-search-panel")
    url_input = page.locator("#sheets-url-input")

    assert toggle.get_attribute("aria-expanded") == "false"
    assert "is-open" not in (panel.get_attribute("class") or "")

    toggle.click()
    page.wait_for_function(
        "() => document.querySelector('#sheets-search-panel').classList.contains('is-open')"
    )
    assert toggle.get_attribute("aria-expanded") == "true"
    assert url_input.is_visible()
    box = url_input.bounding_box()
    assert box and box["width"] > 0
    page.wait_for_function(
        "() => document.activeElement && document.activeElement.id === 'sheets-url-input'"
    )

    toggle.click()
    page.wait_for_function(
        "() => !document.querySelector('#sheets-search-panel').classList.contains('is-open')"
    )
    assert toggle.get_attribute("aria-expanded") == "false"
