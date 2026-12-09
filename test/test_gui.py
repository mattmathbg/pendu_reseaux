import os
import sys
import time
import asyncio
import pytest
import customtkinter as ctk
import tkinter as tk
from unittest.mock import MagicMock
from client.gui import HangmanApp, THEME
from client.connection import GameClient
from protocol.message import Message
from server.server import Server, create_server_ssl_context
import threading


class FakeRoot:
    def __init__(self) -> None:
        self.next_after_id = 0
        self.callbacks = {}
        self.cancelled = []

    def after(self, delay: int, callback) -> str:
        self.next_after_id += 1
        after_id = str(self.next_after_id)
        self.callbacks[after_id] = callback
        return after_id

    def after_cancel(self, after_id: str) -> None:
        self.cancelled.append(after_id)
        self.callbacks.pop(after_id, None)


class FakeStringVar:
    def __init__(self) -> None:
        self.value = ""

    def set(self, value: str) -> None:
        self.value = value


def make_app() -> HangmanApp:
    app = HangmanApp.__new__(HangmanApp)
    app.root = FakeRoot()
    app.timer_var = FakeStringVar()
    app._timer_started_at = None
    app._turn_duration = 30.0
    app._timer_after_id = None
    return app


def test_timer_updates_and_stops_with_countdown(monkeypatch):
    now = [100.0]
    monkeypatch.setattr("client.gui.time.monotonic", lambda: now[0])
    app = make_app()

    app._start_timer()
    assert app.timer_var.value == "Temps : 00:30"

    now[0] = 110.0
    app.root.callbacks[app._timer_after_id]()
    assert app.timer_var.value == "Temps : 00:20"

    now[0] = 115.0
    assert app._stop_timer() == "00:15"
    assert app.timer_var.value == "Temps : 00:30"
    assert app._timer_started_at is None
    assert app._timer_after_id is None
    assert app.root.cancelled == ["2"]


def test_timer_formats_durations_over_an_hour():
    assert HangmanApp._format_elapsed(3_661.0) == "61:01"


def test_duel_timer_syncs_and_stops_when_duel_ends(app_instance, monkeypatch):
    start_timer = MagicMock()
    stop_timer = MagicMock()
    monkeypatch.setattr(app_instance, "_start_timer", start_timer)
    monkeypatch.setattr(app_instance, "_stop_timer", stop_timer)
    active_payload = {
        "duel_id": "AMIS",
        "status": "EN_COURS",
        "players": ["Alice", "Bob"],
        "turn": "Alice",
        "masked_word": "_ _ _",
        "errors_left": 6,
        "max_errors": 6,
        "used_letters": [],
        "time_left": 30.0,
    }

    app_instance._show_duel(active_payload)
    assert start_timer.call_count == 1
    start_timer.assert_called_with(30.0)

    app_instance._timer_started_at = 100.0
    app_instance._show_duel({**active_payload, "status": "TERMINE", "turn": None})
    stop_timer.assert_called_once_with()


@pytest.fixture(scope="module")
def shared_tk():
    ctk.set_appearance_mode("dark")
    root = ctk.CTk()
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


@pytest.fixture
def app_instance(shared_tk):
    for child in shared_tk.winfo_children():
        child.destroy()
    app = HangmanApp(shared_tk)
    return app

@pytest.fixture(autouse=True)
def no_modal_dialogs(monkeypatch):
    """Empêche les boîtes de dialogue de bloquer les tests."""
    for name in ("showinfo", "showerror", "showwarning"):
        monkeypatch.setattr(f"client.gui.messagebox.{name}", lambda *a, **k: None)
    monkeypatch.setattr("client.gui.messagebox.askyesno", lambda *a, **k: True)


def test_gui_initialization(app_instance):
    assert len(app_instance.buttons) == 26
    assert app_instance.word_var.get() == "_ _ _ _ _"
    assert "6 / 6" in app_instance.info_var.get()
    assert app_instance.client is not None
    assert app_instance.tabview is not None
    assert app_instance.client.use_tls is True
    assert hasattr(app_instance, "tls_label")
    assert hasattr(app_instance, "category_menu")
    assert app_instance.category_var.get() == "Toutes (Aléatoire)"


def test_update_from_state_in_progress(app_instance):
    resp = Message(
        type="STATE",
        request_id=1,
        session_id="s123",
        payload={
            "masked_word": "_ E _ _ _",
            "errors_left": 5,
            "max_errors": 6,
            "used_letters": ["E", "X"],
            "status": "EN_COURS",
        },
    )
    app_instance.update_from_state(resp)
    assert "E" in app_instance.word_var.get()
    assert app_instance.lives_var.get() == "❤️ 5 / 6"
    assert app_instance.errors_var.get() == "💀 1 / 6"
    assert app_instance.buttons["E"].cget("state") == "disabled"
    assert app_instance.buttons["X"].cget("state") == "disabled"
    assert app_instance.buttons["A"].cget("state") == "normal"
    assert app_instance.new_game_btn.cget("state") == "disabled"
    assert app_instance.new_game_btn.cget("fg_color") == THEME["disabled"]


def test_update_from_state_game_over(app_instance, monkeypatch):
    monkeypatch.setattr("client.gui.messagebox.showinfo", lambda title, msg: None)

    resp = Message(
        type="STATE",
        request_id=2,
        session_id="s123",
        payload={
            "masked_word": "P E N D U",
            "errors_left": 4,
            "max_errors": 6,
            "used_letters": ["P", "E", "N", "D", "U"],
            "status": "GAGNE",
            "secret_word": "PENDU",
        },
    )
    app_instance.update_from_state(resp)
    for btn in app_instance.buttons.values():
        assert btn.cget("state") == "disabled"
    assert app_instance.new_game_btn.cget("state") == "normal"
    assert app_instance.new_game_btn.cget("fg_color") == THEME["key"]


def test_hangman_text_stage(app_instance):
    app_instance._show_hangman(0)
    first = app_instance.hangman_var.get()
    app_instance._show_hangman(6)
    assert app_instance.hangman_var.get() != first


def test_async_queue_and_logging(app_instance):
    app_instance.log_network_event("ENVOI", "test frame 123")
    app_instance._process_gui_queue()
    content = app_instance.log_text.get("1.0", "end")
    assert "test frame 123" in content
    assert "[ENVOI]" in content


def test_clear_logs(app_instance):
    app_instance.log_network_event("INFO", "msg to clear")
    app_instance._process_gui_queue()
    app_instance._clear_logs()
    assert app_instance.log_text.get("1.0", "end").strip() == ""


def test_key_press_handling(app_instance):
    mock_play = MagicMock()
    app_instance.play = mock_play

    event = MagicMock()
    event.char = "k"
    app_instance._on_key_press(event)
    mock_play.assert_not_called()

    app_instance._keys(state="normal")
    app_instance._on_key_press(event)
    mock_play.assert_called_once_with("K")




def test_chat_tab_shows_only_global_chat(app_instance):
    assert not hasattr(app_instance, "room_entry")
    assert not hasattr(app_instance, "chat_scope_seg")
    app_instance._add_chat_line({"player": "Bob", "text": "salut", "scope": "global", "room_id": None})
    app_instance._add_chat_line({"player": "Alice", "text": "dans le salon", "scope": "room", "room_id": "salon1"})
    assert [m["text"] for m in app_instance._visible_messages()] == ["salut"]

    sent_resp = Message(type="CHAT", request_id=1, payload={"player": "Moi", "text": "hello", "scope": "global"})
    app_instance.controller.chat = MagicMock(return_value=sent_resp)
    app_instance.chat_entry.insert(0, "hello")
    app_instance._send_chat_message()
    app_instance.controller.chat.assert_called_once_with("hello", "global")


@pytest.fixture
def real_server():
    """Serveur TCP réel dans un thread séparé, avec sa propre boucle asyncio et TLS."""
    srv = Server(host="127.0.0.1", port=0, use_tls=True)
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    holder = {}

    async def boot():
        ssl_ctx = create_server_ssl_context()
        holder["server"] = await asyncio.start_server(srv.recv, "127.0.0.1", 0, ssl=ssl_ctx)
        holder["port"] = holder["server"].sockets[0].getsockname()[1]
        ready.set()
        await holder["server"].serve_forever()

    def run():
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(boot())
        except asyncio.CancelledError:
            pass

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert ready.wait(timeout=2), "serveur de test non démarré"
    yield holder["port"]
    loop.call_soon_threadsafe(holder["server"].close)
    thread.join(timeout=2)


def test_gui_apply_discovered_server_sets_tls(app_instance):
    assert hasattr(app_instance, "tls_label")
    server_info = {
        "endpoints": [{"host": "192.168.1.100", "family": "IPv4"}],
        "port": 8888,
        "server_name": "Docker TLS",
        "players_count": 1,
        "use_tls": True,
        "display": "Docker TLS [TLS 🔒] — 192.168.1.100:8888",
    }
    app_instance._apply_server(server_info)
    assert app_instance.selected_endpoints == [{"host": "192.168.1.100", "family": "IPv4"}]
    assert app_instance.port_var.get() == "8888"
    assert app_instance.client.use_tls is True


def test_gui_category_selection_in_new_game(app_instance):
    dummy_resp = Message(type="STATE", request_id=1, payload={"masked_word": "_", "status": "EN_COURS", "category": "LES ANIMAUX"})
    mock_new_game = MagicMock(return_value=dummy_resp)
    app_instance.controller.new_game = mock_new_game
    app_instance.client.is_connected = lambda: True
    app_instance.client.session_id = "sess-1"

    app_instance.category_var.set("Animaux")
    assert app_instance._get_selected_category_id() == 19

    app_instance.start_new_game()
    mock_new_game.assert_called_once_with(19)
    assert "ANIMAUX" in app_instance.theme_var.get()


def test_gui_timeout_error_resyncs_and_reenables_new_game(app_instance):
    app_instance.update_from_state(
        Message(
            type="STATE",
            request_id=1,
            payload={"masked_word": "_ _ _", "errors_left": 6, "max_errors": 6, "used_letters": [], "status": "EN_COURS"},
        )
    )
    assert app_instance.new_game_btn.cget("state") == "disabled"
    assert app_instance._timer_started_at is not None

    timeout_resp = Message(
        type="ERROR",
        request_id=2,
        payload={
            "code": "TIMEOUT",
            "message": "Délai dépassé.",
            "masked_word": "_ _ _",
            "errors_left": 6,
            "max_errors": 6,
            "used_letters": [],
            "status": "PERDU",
            "secret_word": "SOL",
        },
    )
    app_instance.controller.guess = MagicMock(return_value=timeout_resp)
    app_instance.play("A")

    assert app_instance._timer_started_at is None
    assert app_instance.new_game_btn.cget("state") == "normal"
    assert app_instance.new_game_btn.cget("fg_color") == THEME["key"]
    for btn in app_instance.buttons.values():
        assert btn.cget("state") == "disabled"


def test_gui_apply_discovered_server_respects_no_tls(app_instance):
    server_info = {
        "endpoints": [{"host": "127.0.0.1", "family": "IPv4"}],
        "port": 8888,
        "server_name": "Serveur Clair",
        "players_count": 0,
        "use_tls": False,
        "display": "Serveur Clair — 127.0.0.1:8888",
    }
    app_instance._apply_server(server_info)
    assert app_instance.client.use_tls is False
    assert app_instance.tls_var.get() is False


def test_gui_login_resumes_duel(app_instance):
    duel_resp = Message(
        type="DUEL",
        request_id=1,
        session_id="sess-1",
        payload={
            "duel_id": "ALPHA",
            "status": "EN_COURS",
            "players": ["Alice", "Bob"],
            "turn": "Alice",
            "masked_word": "_ _ _",
            "errors_left": 6,
            "max_errors": 6,
            "used_letters": [],
        },
    )
    app_instance.pseudo_var.set("Alice")
    app_instance.client.player_name = "Alice"
    app_instance.client.load_session = MagicMock(return_value=True)
    app_instance.controller.resume = MagicMock(return_value=duel_resp)
    app_instance.controller.connect = MagicMock()

    app_instance._login()

    app_instance.controller.connect.assert_not_called()
    assert app_instance._duel_id == "ALPHA"
    assert "ALPHA" in app_instance.room_var.get()


def test_gui_auto_discovery_single_and_multiple_servers(app_instance, monkeypatch):
    login_mock = MagicMock()
    monkeypatch.setattr(app_instance, "_login", login_mock)

    srv1 = {"display": "Srv1 (127.0.0.1:8888)", "endpoints": [{"host": "127.0.0.1"}], "port": 8888, "use_tls": True}
    srv2 = {"display": "Srv2 (127.0.0.1:8889)", "endpoints": [{"host": "127.0.0.1"}], "port": 8889, "use_tls": False}

    # 1 serveur -> sélectionne et connecte directement
    app_instance._on_discovered([srv1])
    assert app_instance.selected_endpoints == [{"host": "127.0.0.1"}]
    assert login_mock.call_count == 1

    # Plusieurs serveurs -> affiche la liste déroulante, puis connecte au choix
    app_instance._on_discovered([srv1, srv2])
    assert set(app_instance.discovered_servers.keys()) == {srv1["display"], srv2["display"]}
    assert login_mock.call_count == 1

    app_instance._on_server_selected(srv2["display"])
    assert app_instance.port_var.get() == "8889"
    assert app_instance.client.use_tls is False
    assert login_mock.call_count == 2


def test_gui_duel_rematch_button_states(app_instance):
    app_instance.client.player_name = "Alice"
    end_payload = {
        "duel_id": "AMIS",
        "status": "TERMINE",
        "players": ["Alice", "Bob"],
        "turn": None,
        "masked_word": "P Y T H O N",
        "errors_left": 6,
        "max_errors": 6,
        "used_letters": [],
        "winner": "Alice",
        "rematch_votes": [],
    }
    app_instance._show_duel(end_payload)
    assert app_instance.rematch_btn.cget("state") == "normal"
    assert app_instance._last_duel_id == "AMIS"

    app_instance._show_duel({**end_payload, "rematch_votes": ["Alice"]})
    assert app_instance.rematch_btn.cget("state") == "disabled"
    assert app_instance.rematch_btn.cget("text") == "En attente..."


def test_gui_quit_game_resets_to_default_and_stays_connected(app_instance):
    app_instance.client.sock = object()
    app_instance.client.session_id = "sess-12345678"
    app_instance.client.player_name = "Alice"
    app_instance._mark_connected()

    app_instance.update_from_state(
        Message(
            type="STATE",
            request_id=1,
            session_id="sess-12345678",
            payload={
                "masked_word": "_ E _ _ _",
                "errors_left": 4,
                "max_errors": 6,
                "used_letters": ["E", "Z"],
                "category": "LES ANIMAUX",
                "status": "EN_COURS",
            },
        )
    )
    assert app_instance.quit_btn.cget("state") == "normal"

    abandon_resp = Message(type="STATE", request_id=2, session_id="sess-12345678", payload={"status": "IDLE"})
    app_instance.controller.abandon_game = MagicMock(return_value=abandon_resp)
    app_instance.controller.quit_game = MagicMock()

    app_instance.quit_game()

    app_instance.controller.abandon_game.assert_called_once_with()
    app_instance.controller.quit_game.assert_not_called()
    assert app_instance.client.is_connected() is True
    assert app_instance.client.session_id == "sess-12345678"
    assert "Connecté à" in app_instance.session_info_label.cget("text")
    assert app_instance.word_var.get() == "_ _ _ _ _"
    assert app_instance.timer_var.get() == "Temps : 00:30"
    assert app_instance.info_var.get() == "Essais restants : 6 / 6"
    assert app_instance.theme_var.get() == "Catégorie : -"
    assert app_instance.lives_var.get() == "❤️ 6 / 6"
    assert app_instance.errors_var.get() == "💀 0 / 6"
    assert app_instance.room_var.get() == "Aucun duel en cours"
    assert app_instance.new_game_btn.cget("state") == "normal"
    assert app_instance.quit_btn.cget("state") == "disabled"
    assert app_instance.rematch_btn.cget("state") == "disabled"
    for btn in app_instance.buttons.values():
        assert btn.cget("state") == "disabled"


def test_gui_quit_game_during_duel_clears_duel_and_stays_connected(app_instance):
    app_instance.client.sock = object()
    app_instance.client.session_id = "sess-duel"
    app_instance.client.player_name = "Alice"
    app_instance._mark_connected()

    app_instance._show_duel(
        {
            "duel_id": "AMIS",
            "status": "EN_ATTENTE",
            "players": ["Alice"],
            "turn": None,
            "masked_word": "_ _ _",
            "errors_left": 6,
            "max_errors": 6,
            "used_letters": [],
        }
    )
    assert app_instance._duel_id == "AMIS"
    assert app_instance.quit_btn.cget("state") == "normal"

    app_instance.controller.abandon_game = MagicMock(
        return_value=Message(type="STATE", request_id=3, session_id="sess-duel", payload={"status": "IDLE"})
    )
    app_instance.quit_game()

    assert app_instance._duel_id is None
    assert app_instance._last_duel_id is None
    assert app_instance.room_var.get() == "Aucun duel en cours"
    assert app_instance.quit_btn.cget("state") == "disabled"
    assert "Connecté à" in app_instance.session_info_label.cget("text")
