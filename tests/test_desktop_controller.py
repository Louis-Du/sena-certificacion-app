"""Controlador de la ventana de escritorio desde otros módulos."""

from __future__ import annotations

import pytest

from app import desktop


@pytest.fixture(autouse=True)
def clean_handlers():
    desktop.unregister_handlers()
    yield
    desktop.unregister_handlers()


def test_without_handlers_all_requests_return_false():
    assert desktop.request_show() is False
    assert desktop.request_quit() is False
    assert desktop.request_eval("window.foo = 1") is False
    # Un script vacío nunca invoca al manejador.
    desktop.register_handlers(show=lambda: True, evaluate=lambda script: True)
    assert desktop.request_eval("") is False


def test_registered_handlers_are_invoked():
    calls: list[object] = []
    desktop.register_handlers(
        show=lambda: calls.append("show") or True,
        quit=lambda: calls.append("quit"),
        evaluate=lambda script: calls.append(("eval", script)) or True,
    )

    assert desktop.request_show() is True
    assert desktop.request_quit() is True
    assert desktop.request_eval("window.open()") is True
    assert calls == ["show", "quit", ("eval", "window.open()")]


def test_handlers_are_converted_to_boolean():
    desktop.register_handlers(
        show=lambda: 0,
        quit=lambda: None,
        evaluate=lambda script: 1,
    )
    assert desktop.request_show() is False
    assert desktop.request_quit() is True
    assert desktop.request_eval("x") is True


def test_handler_exceptions_are_swallowed_and_return_false():
    def exploding(*_args):
        raise RuntimeError("fallo de ventana")

    desktop.register_handlers(
        show=exploding,
        quit=exploding,
        evaluate=exploding,
    )

    assert desktop.request_show() is False
    assert desktop.request_quit() is False
    assert desktop.request_eval("x") is False


def test_unregister_clears_all_handlers():
    desktop.register_handlers(
        show=lambda: True,
        quit=lambda: None,
        evaluate=lambda _script: True,
    )
    desktop.unregister_handlers()

    assert desktop.request_show() is False
    assert desktop.request_quit() is False
    assert desktop.request_eval("x") is False


def test_register_with_missing_optional_handlers_clears_previous_ones():
    desktop.register_handlers(show=lambda: True, quit=lambda: None)
    desktop.register_handlers(show=lambda: False)

    assert desktop.request_show() is False
    assert desktop.request_quit() is False
    assert desktop.request_eval("x") is False
